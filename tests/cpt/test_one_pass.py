"""Extracting the traces of CPT records and reading the values beside them in one pass."""

import contextlib
import csv
import gc
import logging
import weakref
from collections import Counter
from collections.abc import Generator
from pathlib import Path
from typing import Any, TextIO

import pytest

from geotech_extract import fileio
from geotech_extract.config import load_defaults
from geotech_extract.cpt import grids, one_pass, record, run, supplemental_run
from geotech_extract.parameters import cpt_parameters
from tests.cpt import synthetic
from tests.test_pools import marks_within

PARAMETERS = cpt_parameters(load_defaults()["parameters"])


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Write CPT records of every kind of file both stages read, and their index.

    The index is ``index.csv`` beside the folder of the records.
    """
    source_dir = tmp_path / "source"
    synthetic.write_index(
        tmp_path / "index.csv", synthetic.write_records_of_every_kind(source_dir)
    )
    return source_dir


@pytest.fixture
def records(source: Path) -> list[Path]:
    """Give the folders of the CPT records of the source, in order."""
    return run.cpt_record_dirs(source.parent / "index.csv", source)


def _read_apart(record_dir: Path, out: Path) -> tuple[list[dict], dict[str, Any]]:
    """Read a record as the two stages do, each reading its files itself.

    The ends of the traces are read back from the report of the sheets as
    the trace stage writes it.
    """
    rows = record.process_one_record(
        record_dir, PARAMETERS, out / "trace", out / "failed"
    )
    report = out / "cpt_sheets.csv"
    with report.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=record.REPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    ends = supplemental_run._traces(report).get(record_dir.name, {})
    return rows, supplemental_run.read_record(record_dir, ends)


def _read_both(record_dir: Path, out: Path) -> tuple[list[dict], dict[str, Any]]:
    return one_pass.read_both(record_dir, PARAMETERS, out / "trace", out / "failed")


def _same_files(one: Path, other: Path) -> None:
    names = sorted(path.name for path in one.iterdir())
    assert names == sorted(path.name for path in other.iterdir())
    for name in names:
        assert (one / name).read_bytes() == (other / name).read_bytes(), name


def test_a_file_is_read_once_and_its_sheets_or_its_error_given_each_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, bad = tmp_path / "CPT_1_Raw01.csv", tmp_path / "CPT_1_Raw02.xlsx"
    good.write_text(synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0)))
    bad.write_bytes(b"PK\x03\x04 broken")
    usual = grids.read_sheets
    asked: Counter[str] = Counter()

    def counted(path: Path) -> list[grids.Sheet]:
        asked[path.name] += 1
        return usual(path)

    monkeypatch.setattr(grids, "read_sheets", counted)
    read_once = one_pass._ReadOnce()

    first = read_once(good)
    raised = []
    for _ in range(2):
        with pytest.raises(grids.NotReadError) as error:
            read_once(bad)
        raised.append(error.value)

    # The very sheets, and the very error, again.
    assert read_once(good) is first
    assert repr(first) == repr(usual(good))
    assert raised[0] is raised[1]
    assert raised[0].category == "unreadable_file"
    assert asked == {good.name: 1, bad.name: 1}


def test_the_memo_of_a_record_is_gone_when_read_both_returns_without_a_collection(
    records: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memos: list[weakref.ref[one_pass._ReadOnce]] = []
    usual_init = one_pass._ReadOnce.__init__

    def keeping_track(self: one_pass._ReadOnce) -> None:
        usual_init(self)
        memos.append(weakref.ref(self))

    monkeypatch.setattr(one_pass._ReadOnce, "__init__", keeping_track)
    # Record 4 holds a workbook that cannot be read: its error is kept, with
    # its traceback, which holds the memo.
    unreadable = next(each for each in records if each.name == "4")
    plain = next(each for each in records if each.name == "1")

    gc.collect()
    gc.disable()
    try:
        for record_dir in (plain, unreadable):
            _read_both(record_dir, tmp_path / record_dir.name)
        # No cycle is left to wait for the collector.
        alive = [memo() is not None for memo in memos]
    finally:
        gc.enable()

    assert alive == [False, False]


def test_a_record_read_once_gives_what_the_two_readers_give_apart(
    records: list[Path], tmp_path: Path
) -> None:
    apart, once = tmp_path / "apart", tmp_path / "once"
    apart.mkdir()

    values = 0
    for record_dir in records:
        both = _read_both(record_dir, once)
        assert repr(both) == repr(_read_apart(record_dir, apart)), record_dir.name
        values += len(both[1]["values"])

    _same_files(apart / "trace", once / "trace")
    _same_files(apart / "failed", once / "failed")
    # Not a comparison of nothing: the records give traces, sheets without
    # one, and values.
    assert (len(list((once / "trace").iterdir())), values) == (9, 9)
    assert len(list((once / "failed").iterdir())) == 9


def test_each_file_of_a_record_is_read_once_for_both_readers(
    records: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: Counter[str] = Counter()
    usual = grids.read_sheets

    def counted(path: Path) -> list[grids.Sheet]:
        read[f"{path.parent.name}/{path.name}"] += 1
        return usual(path)

    monkeypatch.setattr(grids, "read_sheets", counted)
    (tmp_path / "apart").mkdir()
    for record_dir in records:
        _read_apart(record_dir, tmp_path / "apart")
    apart = dict(read)
    read.clear()

    for record_dir in records:
        _read_both(record_dir, tmp_path / "once")

    # Apart, each reader reads its files itself: the workbooks and text files
    # twice; an AGS file only the trace reader reads, where no other file of
    # the record gives a trace; a file of a record known to be unusable only
    # the reader of the values.
    assert apart == {
        "1/CPT_1_Raw01.csv": 2,
        "2/CPT_2_Raw01.xlsx": 2,
        "2/CPT_2_Raw02.txt": 2,
        "2/CPT_2_Raw03.csv": 2,
        "3/CPT_3_Raw01.csv": 2,
        "3/CPT_3_AGS01.ags": 1,
        "4/CPT_4_Raw01.csv": 2,
        "4/CPT_4_Raw02.xlsx": 2,
        "5/CPT_5_Raw01.xlsx": 2,
        "6/SCP_6_1.xlsx": 2,
        "6/SCP_6_2.xlsx": 2,
        "7/CPT_7_Raw01.csv": 2,
        "8/CPT_8_Raw01.txt": 2,
        "8/CPT_8_Raw02.csv": 2,
        "11/CPT_59414_Raw01.csv": 1,
        "12/CPT_12_Raw01.xlsx": 2,
        "13/CPT_13_Raw01.cpt": 2,
    }
    assert dict(read) == dict.fromkeys(apart, 1)


def test_the_sheets_given_to_the_readers_are_not_changed_by_them(
    records: list[Path], tmp_path: Path
) -> None:
    given: dict[Path, list[grids.Sheet]] = {}

    def keep(path: Path) -> list[grids.Sheet]:
        if path not in given:
            given[path] = grids.read_sheets(path)
        return given[path]

    def as_read_afresh() -> None:
        for path, sheets in given.items():
            assert repr(sheets) == repr(grids.read_sheets(path)), path.name

    for record_dir in records:
        rows = record.process_one_record(
            record_dir,
            PARAMETERS,
            tmp_path / "trace",
            tmp_path / "failed",
            read_sheets=keep,
        )
        as_read_afresh()
        ends = supplemental_run.traces_of_rows(rows).get(record_dir.name, {})
        supplemental_run.read_record(record_dir, ends, read_sheets=keep)
        as_read_afresh()
    # The sheets of every workbook and text file the readers read but the one
    # that cannot be read, and of the AGS file the trace reader read.
    assert len(given) == 16


def test_the_sheets_of_untidy_files_are_not_changed_by_the_readers(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "source"
    synthetic.write_index(
        tmp_path / "index.csv", synthetic.write_untidy_records(source_dir)
    )
    given: dict[Path, list[grids.Sheet]] = {}

    def keep(path: Path) -> list[grids.Sheet]:
        if path not in given:
            given[path] = grids.read_sheets(path)
        return given[path]

    traces = 0
    for record_dir in run.cpt_record_dirs(tmp_path / "index.csv", source_dir):
        rows = record.process_one_record(
            record_dir,
            PARAMETERS,
            tmp_path / "trace",
            tmp_path / "failed",
            read_sheets=keep,
        )
        ends = supplemental_run.traces_of_rows(rows).get(record_dir.name, {})
        supplemental_run.read_record(record_dir, ends, read_sheets=keep)
        traces += sum(row["outcome"] == record.TRACE for row in rows)
    for path, sheets in given.items():
        assert repr(sheets) == repr(grids.read_sheets(path)), path.name

    # The sheets passed through the readers' whole path: each gave a trace,
    # whose header is read though its names have spaces round them.
    assert (len(given), traces) == (3, 3)


def test_a_file_whose_reading_fails_unforeseen_fails_once_for_both_readers(
    records: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    usual = grids.read_sheets
    asked: Counter[str] = Counter()

    def failing(path: Path) -> list[grids.Sheet]:
        asked[path.name] += 1
        if path.name == "CPT_2_Raw02.txt":
            raise RuntimeError("made up: no one foresaw this")
        return usual(path)

    monkeypatch.setattr(grids, "read_sheets", failing)
    record_dir = next(each for each in records if each.name == "2")
    (tmp_path / "apart").mkdir()
    with caplog.at_level(logging.WARNING):
        apart = _read_apart(record_dir, tmp_path / "apart")
    warned_apart = [entry.getMessage() for entry in caplog.records]
    caplog.clear()
    asked.clear()

    with caplog.at_level(logging.WARNING):
        once = _read_both(record_dir, tmp_path / "once")

    # The trace reader stops at the error and reports it for the record; the
    # reader of the values passes over the file and says so, and reads the
    # file before it as the trace reader read it, and the file after it,
    # which the trace reader never reached.
    assert [(row["outcome"], row["reason"]) for row in once[0]] == [
        ("no trace", "RuntimeError: made up: no one foresaw this")
    ]
    assert [row["file_name"] for row in once[1]["values"]] == [
        "CPT_2_Raw01.xlsx",
        "CPT_2_Raw03.csv",
    ]
    assert repr(once) == repr(apart)
    _same_files(tmp_path / "apart" / "failed", tmp_path / "once" / "failed")
    assert [entry.getMessage() for entry in caplog.records] == warned_apart
    assert len(warned_apart) == 1
    assert asked == {"CPT_2_Raw01.xlsx": 1, "CPT_2_Raw02.txt": 1, "CPT_2_Raw03.csv": 1}


_VALUES = (
    "cpt_supplemental_values.csv",
    "supplemental_findings.csv",
    "supplemental_values.csv",
    "supplemental_unread.csv",
)


def _extract_apart(source: Path, out: Path) -> None:
    """Run the two CPT stages one after the other, as they run alone."""
    run.extract_traces(
        source.parent / "index.csv",
        source,
        out / "trace",
        out / "failed",
        out / "cpt_sheets.csv",
        PARAMETERS,
        workers=2,
    )
    supplemental_run.extract_supplemental_values(
        source.parent / "index.csv",
        source,
        out / "cpt_sheets.csv",
        *(out / "values" / name for name in _VALUES),
        workers=2,
    )


def _extract_both(source: Path, out: Path) -> None:
    one_pass.extract_traces_and_values(
        source.parent / "index.csv",
        source,
        out / "trace",
        out / "failed",
        out / "cpt_sheets.csv",
        *(out / "values" / name for name in _VALUES),
        PARAMETERS,
        workers=2,
    )


def _files(folder: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_one_pass_writes_the_files_the_two_stages_write(
    source: Path, tmp_path: Path
) -> None:
    _extract_apart(source, tmp_path / "apart")

    _extract_both(source, tmp_path / "once")

    written = _files(tmp_path / "once")
    assert written == _files(tmp_path / "apart")
    # Every file of both, those of the records in their order; not the
    # borehole's.
    assert sorted(written) == sorted(
        [
            "cpt_sheets.csv",
            *(f"trace/{number}.parquet" for number in (1, 2, 3, 4, 5, 7, 8, 12, 13)),
            *(f"failed/{number}.parquet" for number in (2, 3, 4, 5, 6, 8, 9, 10, 11)),
            *(f"values/{name}" for name in _VALUES),
        ]
    )
    report = (tmp_path / "once" / "cpt_sheets.csv").read_text(encoding="utf-8")
    assert [line.split(",")[0] for line in report.splitlines()[1:]] == [
        "1", "2", "2", "2", "3", "3", "4", "4", "4", "5", "5",
        "6", "6", "6", "6", "7", "8", "8", "9", "10", "11", "12", "13",
    ]  # fmt: skip


def _mark_the_record(record_dir: Path, *, trace_dir: Path, **_: object) -> tuple:
    """Stand in for the reader of a record: leave a mark where traces go."""
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / f"{record_dir.name}.mark").write_text("")
    return [], {"values": [], "findings": [], "record": {}, "unread": []}


@pytest.mark.parametrize("unopenable", ["cpt_sheets.csv", *_VALUES[:3]])
def test_a_file_that_cannot_be_opened_stops_the_pass_before_any_record_is_read(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unopenable: str
) -> None:
    out = tmp_path / "out"
    usual = fileio.writing_text

    @contextlib.contextmanager
    def opening(path: Path) -> Generator[TextIO]:
        if path.name == unopenable:
            # As long as a worker would need to read a record, had one begun.
            marks_within(out / "trace", 1.0)
            raise PermissionError(13, "made up: not opened", str(path))
        with usual(path) as stream:
            yield stream

    monkeypatch.setattr(one_pass, "read_both", _mark_the_record)
    monkeypatch.setattr(one_pass, "writing_text", opening)
    monkeypatch.setattr(supplemental_run, "writing_text", opening)

    with pytest.raises(PermissionError, match="made up: not opened"):
        _extract_both(source, out)

    assert marks_within(out / "trace", 0) == []
    # What was opened before it is gone with it.
    assert [path for path in out.rglob("*") if path.is_file()] == []
