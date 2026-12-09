"""Extracting the traces of CPT records and reading the values beside them in one pass."""

import csv
import logging
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import grids, one_pass, record, supplemental_run
from geotech_extract.parameters import cpt_parameters
from tests.cpt import synthetic

PARAMETERS = cpt_parameters(load_defaults()["parameters"])


@pytest.fixture
def records(tmp_path: Path) -> list[Path]:
    """Write CPT records of every kind of file both stages read; give their folders."""
    source_dir = tmp_path / "source"
    types = synthetic.write_records_of_every_kind(source_dir)
    return [source_dir / str(number) for number, kind in types.items() if kind == "SCP"]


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
