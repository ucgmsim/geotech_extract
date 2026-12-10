"""The CPT stage, run on synthetic records: its pass over the files and its runner."""

import contextlib
import csv
import dataclasses
import gc
import logging
import weakref
from collections import Counter
from collections.abc import Generator
from pathlib import Path
from typing import Any, TextIO

import pandas as pd
import pytest

from geotech_extract import fileio
from geotech_extract.config import load_defaults
from geotech_extract.cpt import grids, record, run, supplemental_record
from geotech_extract.parameters import CptParameters, cpt_parameters
from tests.cpt import synthetic
from tests.test_pools import marks_within

PARAMETERS = cpt_parameters(load_defaults()["parameters"])


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Write CPT records of every kind of file the stage reads, and their index.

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
    """Read a record as the two readers do apart, each reading its files itself.

    The ends of the traces are read back from a report of the sheets written
    of the rows the trace reader gives, parsed here, not by the code tested.
    """
    rows = record.process_one_record(
        record_dir, PARAMETERS, out / "trace", out / "failed"
    )
    report = out / "cpt_sheets.csv"
    with report.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=record.REPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    ends: dict[str, list[float]] = {}
    with report.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["outcome"] == record.TRACE:
                ends.setdefault(row["file_name"], []).append(float(row["depth_to_m"]))
    return rows, supplemental_record.read_record(record_dir, ends)


def _record_soundings(record_dir: Path, out: Path) -> tuple[list[dict], dict[str, Any]]:
    return run.record_soundings(record_dir, PARAMETERS, out / "trace", out / "failed")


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
    read_once = run._ReadOnce()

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


def test_the_memo_of_a_record_is_gone_when_record_soundings_returns_without_a_collection(
    records: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memos: list[weakref.ref[run._ReadOnce]] = []
    usual_init = run._ReadOnce.__init__

    def keeping_track(self: run._ReadOnce) -> None:
        usual_init(self)
        memos.append(weakref.ref(self))

    monkeypatch.setattr(run._ReadOnce, "__init__", keeping_track)
    # Record 4 holds a workbook that cannot be read: its error is kept, with
    # its traceback, which holds the memo.
    unreadable = next(each for each in records if each.name == "4")
    plain = next(each for each in records if each.name == "1")

    gc.collect()
    gc.disable()
    try:
        for record_dir in (plain, unreadable):
            _record_soundings(record_dir, tmp_path / record_dir.name)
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
        both = _record_soundings(record_dir, once)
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
        _record_soundings(record_dir, tmp_path / "once")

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
        ends = supplemental_record.ends_of_traces(rows)
        supplemental_record.read_record(record_dir, ends, read_sheets=keep)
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
        ends = supplemental_record.ends_of_traces(rows)
        supplemental_record.read_record(record_dir, ends, read_sheets=keep)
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
        once = _record_soundings(record_dir, tmp_path / "once")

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


def _extract_soundings(source: Path, out: Path) -> None:
    run.extract_cpt_soundings(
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


def test_the_pass_writes_the_files_of_the_traces_and_of_the_values(
    source: Path, tmp_path: Path
) -> None:
    _extract_soundings(source, tmp_path / "once")

    written = _files(tmp_path / "once")
    # Every file of the traces and of the values, those of the records in
    # their order; not the borehole's.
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

    monkeypatch.setattr(run, "record_soundings", _mark_the_record)
    monkeypatch.setattr(run, "writing_text", opening)
    monkeypatch.setattr(supplemental_record, "writing_text", opening)

    with pytest.raises(PermissionError, match="made up: not opened"):
        _extract_soundings(source, out)

    assert marks_within(out / "trace", 0) == []
    # What was opened before it is gone with it.
    assert [path for path in out.rglob("*") if path.is_file()] == []


STANDARD_COLUMNS = [
    "Depth",
    "qc",
    "fs",
    "u",
    "file_name",
    "sheet_name",
    "explicit_unit_conversions",
    "inferred_unit_conversions",
    "source_note",
    "investigation_number",
]
KPA_RECORD, MPA_RECORD, BOREHOLE_RECORD = 1, 2, 3
KPA_SPIKE_ROW, MPA_SPIKE_ROW = 7, 11


@dataclasses.dataclass(frozen=True)
class Inputs:
    """Where the synthetic record index and source files are."""

    index_path: Path
    source_dir: Path


@pytest.fixture
def inputs(tmp_path: Path) -> Inputs:
    """Write two CPT records, a borehole record and their index.

    The first record gives its cone resistance in kPa and says so in the
    column header. The second gives it in MPa. Each holds the spike value
    once.
    """
    source_dir = tmp_path / "source"
    synthetic.write_record(
        source_dir,
        KPA_RECORD,
        synthetic.trace_csv(
            "qc (kPa)", synthetic.cone_resistances(1000.0, KPA_SPIKE_ROW)
        ),
    )
    synthetic.write_record(
        source_dir,
        MPA_RECORD,
        synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0, MPA_SPIKE_ROW)),
    )
    synthetic.write_record(
        source_dir,
        BOREHOLE_RECORD,
        synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0)),
    )
    index_path = tmp_path / "index.csv"
    synthetic.write_index(
        index_path, {KPA_RECORD: "SCP", MPA_RECORD: "SCP", BOREHOLE_RECORD: "BH"}
    )
    return Inputs(index_path, source_dir)


def extract(
    inputs: Inputs, out: Path, parameters: CptParameters
) -> dict[int, pd.DataFrame]:
    """Extract the traces with two workers and read them back by record.

    They are extracted by the pass that also reads the values beside them.
    """
    values = out / "values"
    run.extract_cpt_soundings(
        index_path=inputs.index_path,
        source_dir=inputs.source_dir,
        trace_dir=out / "trace",
        failed_dir=out / "failed",
        sheets_path=out / "reports" / "cpt_sheets.csv",
        values_path=values / "cpt_supplemental_values.csv",
        findings_path=values / "supplemental_findings.csv",
        record_values_path=values / "supplemental_values.csv",
        unread_path=values / "supplemental_unread.csv",
        parameters=parameters,
        workers=2,
    )
    return {
        int(path.stem): pd.read_parquet(path)
        for path in sorted((out / "trace").iterdir())
    }


def test_the_cpt_stage_returns_one_trace_per_cpt_record(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    traces = extract(inputs, tmp_path / "out", defaults)

    assert sorted(traces) == [KPA_RECORD, MPA_RECORD]
    assert list((tmp_path / "out" / "failed").iterdir()) == []
    for record_id, trace in traces.items():
        assert list(trace.columns) == STANDARD_COLUMNS
        assert trace["Depth"].tolist() == synthetic.depths()
        assert set(trace["file_name"]) == {f"CPT_{record_id}_Raw01.csv"}
    assert set(traces[KPA_RECORD]["explicit_unit_conversions"]) == {
        "qc (kPa) was converted from kPa to MPa"
    }


def test_the_cpt_stage_writes_the_report_of_the_sheets(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    extract(inputs, tmp_path / "out", defaults)

    report = pd.read_csv(
        tmp_path / "out" / "reports" / "cpt_sheets.csv", keep_default_na=False
    )
    assert list(report.columns) == list(record.REPORT_COLUMNS)
    # A row for each sheet of the CPT records, in the order of the records.
    assert report[["nzgd_id", "file_name", "outcome", "qc_unit_stated"]].to_dict(
        "records"
    ) == [
        {
            "nzgd_id": KPA_RECORD,
            "file_name": "CPT_1_Raw01.csv",
            "outcome": "trace",
            "qc_unit_stated": "kpa",
        },
        {
            "nzgd_id": MPA_RECORD,
            "file_name": "CPT_2_Raw01.csv",
            "outcome": "trace",
            "qc_unit_stated": "mpa",
        },
    ]


def test_worker_processes_use_the_parameters_they_are_given(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    with_spike = dataclasses.replace(
        defaults,
        known_missing_value_placeholders=(
            *defaults.known_missing_value_placeholders,
            synthetic.SPIKE,
        ),
    )

    usual = extract(inputs, tmp_path / "usual", defaults)
    changed = extract(inputs, tmp_path / "changed", with_spike)

    # A placeholder is not a measurement, so it is stored as an empty value,
    # not as the number that stood for "no measurement". Nothing else changes:
    # one wild value does not say in which unit a column is.
    assert usual[MPA_RECORD].loc[MPA_SPIKE_ROW, "qc"] == synthetic.SPIKE
    assert pd.isna(changed[MPA_RECORD].loc[MPA_SPIKE_ROW, "qc"])
    pd.testing.assert_frame_equal(
        changed[MPA_RECORD].drop(index=MPA_SPIKE_ROW),
        usual[MPA_RECORD].drop(index=MPA_SPIKE_ROW),
    )
    assert set(usual[MPA_RECORD]["inferred_unit_conversions"]) == {""}
    # A value added to the list is a placeholder as written, whatever unit its
    # column states: the same in a column that states kilopascals.
    assert usual[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"] == pytest.approx(
        synthetic.SPIKE / 1000
    )
    assert pd.isna(changed[KPA_RECORD].loc[KPA_SPIKE_ROW, "qc"])


def test_a_folder_that_is_not_of_a_record_is_passed_over(
    inputs: Inputs, defaults: CptParameters, tmp_path: Path
) -> None:
    (inputs.source_dir / "notes").mkdir()
    (inputs.source_dir / "readme.txt").write_text("not a record")

    traces = extract(inputs, tmp_path / "out", defaults)

    assert sorted(traces) == [KPA_RECORD, MPA_RECORD]


def test_the_folders_of_the_cpt_records_are_listed_in_natural_order(
    tmp_path: Path,
) -> None:
    index = tmp_path / "index.csv"
    pd.DataFrame(
        {"nzgd_id": [10, 2, 3, 4], "Type": ["SCP", "SCP", "BH", "SCP"]}
    ).to_csv(index, index=False)
    source = tmp_path / "source"
    source.mkdir()
    for name in ("10", "2", "3"):
        (source / name).mkdir()
    # A file named as a record is not its folder; record 4 has none.
    (source / "4").write_text("x")

    assert run.cpt_record_dirs(index, source) == [source / "2", source / "10"]
