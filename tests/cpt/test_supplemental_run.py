"""Reading the values beside the trace of every CPT record, in worker processes."""

import contextlib
import csv
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import grids, one_pass, record, supplemental, supplemental_run
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.parameters import cpt_parameters
from geotech_extract.result_files import NO_TRACE, NOT_USED, TRACE
from tests.cpt import synthetic
from tests.test_pools import marks_within

HEADER_RECORD, ASSUMED_RECORD, BOREHOLE_RECORD, TWO_FILE_RECORD = 1, 2, 3, 4


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Write three CPT records and a borehole record, with their index.

    The first states a level, a predrill, an area ratio and a reason in the
    lines above its trace. The second gives an assumed level and a collapse.
    The fourth has two files that state different levels.
    """
    source_dir = tmp_path / "source"
    qc = synthetic.cone_resistances(1.0)
    synthetic.write_record(
        source_dir,
        HEADER_RECORD,
        synthetic.trace_csv(
            "qc (MPa)",
            qc,
            preamble=[
                "Water level,-1.2",
                "Predrill,0.5",
                "Alpha Factor,0.81",
                "Remarks,Refusal (AF)",
                "Groundwater at:,7",
            ],
        ),
    )
    synthetic.write_record(
        source_dir,
        ASSUMED_RECORD,
        synthetic.trace_csv(
            "qc (MPa)",
            qc,
            preamble=["Assumed GWL:,2", "SWL,collapsed at 1.7 m", "Water level,0"],
        ),
    )
    synthetic.write_record(
        source_dir,
        BOREHOLE_RECORD,
        synthetic.trace_csv("qc (MPa)", qc, preamble=["Predrill,0.9"]),
    )
    folder = synthetic.write_record(
        source_dir,
        TWO_FILE_RECORD,
        synthetic.trace_csv("qc (MPa)", qc, preamble=["GWL,1.5", "Groundwater at:,7"]),
    )
    (folder / "CPT_4_Raw02.csv").write_text("GWL,1.8\nPredrill,0\n")
    (folder / "CPT_4_Rpt01.pdf").write_bytes(b"%PDF-1.4 not read")
    synthetic.write_index(
        tmp_path / "index.csv",
        {
            HEADER_RECORD: "SCP",
            ASSUMED_RECORD: "SCP",
            BOREHOLE_RECORD: "BH",
            TWO_FILE_RECORD: "SCP",
        },
    )
    return source_dir


_GIVEN = "traces_given.csv"
"""Where ``_run`` puts the rows of the traces it is given, beside the traces."""


def _beside_the_traces_given(
    record_dir: Path, *, trace_dir: Path, **_: object
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Stand in for the reader of a record in the pass: its traces are those given.

    The rows given for the record (in ``_GIVEN``) are its rows of the report
    of the sheets, and the values beside them are read as the pass reads
    them.
    """
    rows = [
        row
        for row in _read(trace_dir.parent / _GIVEN)
        if row["nzgd_id"] == record_dir.name
    ]
    ends = supplemental_run.traces_of_rows(rows).get(record_dir.name, {})
    return rows, supplemental_run.read_record(record_dir, ends)


def _run(
    source: Path,
    out: Path,
    trace_rows: list[tuple[int, str, str, float]],
    read: Callable[..., tuple[list, dict]] = _beside_the_traces_given,
) -> None:
    """Read the values with two workers, given the sheets that gave a trace.

    They are read by the pass that extracts the traces too, each record by
    ``read`` in place of the pass's reader of a record: by default its
    traces are those given, not those of its files.
    """
    out.mkdir()
    pd.DataFrame(
        trace_rows or [(0, "", "", 0.0)],
        columns=pd.Index(["nzgd_id", "file_name", "outcome", "depth_to_m"]),
    ).to_csv(out / _GIVEN, index=False)
    values = out / "values"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(one_pass, "read_both", read)
        one_pass.extract_traces_and_values(
            index_path=source.parent / "index.csv",
            source_dir=source,
            trace_dir=out / "trace",
            failed_dir=out / "failed",
            sheets_path=out / "cpt_sheets.csv",
            values_path=values / "cpt_supplemental_values.csv",
            findings_path=values / "supplemental_findings.csv",
            record_values_path=values / "supplemental_values.csv",
            unread_path=values / "supplemental_unread.csv",
            parameters=cpt_parameters(load_defaults()["parameters"]),
            workers=2,
        )


def _run_alone(
    source: Path, out: Path, trace_rows: list[tuple[int, str, str, float]]
) -> None:
    """Read the values with two workers by their runner alone, given the sheets that gave a trace."""
    sheets = out / "cpt_sheets.csv"
    out.mkdir()
    pd.DataFrame(
        trace_rows or [(0, "", "", 0.0)],
        columns=pd.Index(["nzgd_id", "file_name", "outcome", "depth_to_m"]),
    ).to_csv(sheets, index=False)
    supplemental_run.extract_supplemental_values(
        index_path=source.parent / "index.csv",
        source_dir=source,
        sheets_path=sheets,
        values_path=out / "values" / "cpt_supplemental_values.csv",
        findings_path=out / "values" / "supplemental_findings.csv",
        record_values_path=out / "values" / "supplemental_values.csv",
        unread_path=out / "values" / "supplemental_unread.csv",
        workers=2,
    )


def test_the_values_of_each_sheet_are_written_with_the_columns_the_database_takes(
    source: Path, tmp_path: Path
) -> None:
    _run(source, tmp_path / "out", [])

    rows = _read(tmp_path / "out" / "values" / "cpt_supplemental_values.csv")

    assert list(rows[0]) == list(supplemental_run.VALUE_COLUMNS)
    assert list(supplemental_run.VALUE_COLUMNS[:8]) == [
        "nzgd_id",
        "file_name",
        "sheet_name",
        "termination_reason",
        "ground_water_level",
        "gwl_method",
        "tip_net_area_ratio",
        "predrill_depth",
    ]
    # A row for each sheet of a CPT record that gives a value, in the order
    # of the records and of their files.
    assert [(row["nzgd_id"], row["file_name"]) for row in rows] == [
        ("1", "CPT_1_Raw01.csv"),
        ("2", "CPT_2_Raw01.csv"),
        ("4", "CPT_4_Raw01.csv"),
        ("4", "CPT_4_Raw02.csv"),
    ]
    assert rows[0] == {
        "nzgd_id": "1",
        "file_name": "CPT_1_Raw01.csv",
        "sheet_name": "0",
        "termination_reason": labels.ANCHOR_OR_REACTION,
        "ground_water_level": "1.2",
        "gwl_method": labels.STATED,
        "tip_net_area_ratio": "0.81",
        "predrill_depth": "0.5",
        "assumed_ground_water_level": "",
        "assumed_gwl_method": "",
        "collapse_depth": "",
        "termination_reason_as_written": "Refusal (AF)",
    }


def test_one_record_is_read_into_its_rows_and_its_unread_cells(source: Path) -> None:
    # The work of one worker process, done here in this process.
    record_id = str(TWO_FILE_RECORD)
    read = supplemental_run.read_record(source / record_id, {"CPT_4_Raw02.csv": [0.8]})

    assert sorted(read) == ["findings", "record", "unread", "values"]
    assert [list(row.values())[:3] for row in read["values"]] == [
        [record_id, "CPT_4_Raw01.csv", "0"],
        [record_id, "CPT_4_Raw02.csv", "0"],
    ]
    # Each row holds the columns of its file, in their order.
    assert all(
        list(row) == list(supplemental_run.VALUE_COLUMNS) for row in read["values"]
    )
    assert all(
        list(row) == list(supplemental_run.FINDING_COLUMNS) for row in read["findings"]
    )
    record = read["record"]
    assert list(record) == list(supplemental_run.RECORD_COLUMNS)
    # Two stated levels: the one of the file the trace was read from.
    assert record["nzgd_id"] == record_id
    assert record["groundwater_level"] == 1.8
    assert record["groundwater_level_kind"] == labels.STATED
    assert record["groundwater_level_distinct"] == 2
    assert record["groundwater_level_file"] == "CPT_4_Raw02.csv"
    assert record["predrill_depth"] == 0.0
    assert record["termination_reason_kind"] == ""
    assert read["unread"] == [(record_id, "CPT_4_Raw01.csv[0]", "", "Groundwater at:")]


def test_a_value_that_is_the_depth_of_the_test_is_refused_by_the_trace_of_its_file(
    tmp_path: Path,
) -> None:
    # The level of the logger equals the end of the trace of its file, and
    # the predrill of the other file lies beyond the end of its trace.
    source = tmp_path / "source"
    qc = synthetic.cone_resistances(1.0)
    end = synthetic.depths()[-1]
    folder = synthetic.write_record(
        source, 7, synthetic.trace_csv("qc (MPa)", qc, preamble=[f"Waterlevel:,-{end}"])
    )
    (folder / "CPT_7_Raw02.csv").write_text("Predrill,12.5\nWater level,-1.1\n")
    synthetic.write_index(tmp_path / "index.csv", {7: "SCP"})

    _run(
        source,
        tmp_path / "out",
        [(7, "CPT_7_Raw01.csv", "trace", end), (7, "CPT_7_Raw02.csv", "trace", 9.4)],
    )

    findings = _read(tmp_path / "out" / "values" / "supplemental_findings.csv")
    assert [
        (row["file_name"], row["quantity"], row["value"], row["kind"])
        for row in findings
    ] == [
        ("CPT_7_Raw01.csv", "groundwater_level", "", labels.REFUSED),
        ("CPT_7_Raw02.csv", "predrill_depth", "", labels.REFUSED),
        ("CPT_7_Raw02.csv", "groundwater_level", "1.1", labels.STATED),
    ]
    assert "95% of the end of a trace of its file" in findings[0]["note"]
    (record,) = _read(tmp_path / "out" / "values" / "supplemental_values.csv")
    assert (record["groundwater_level"], record["predrill_depth"]) == ("1.1", "")


def test_an_assumed_level_and_a_collapse_depth_have_columns_of_their_own(
    source: Path, tmp_path: Path
) -> None:
    _run(source, tmp_path / "out", [])

    rows = _read(tmp_path / "out" / "values" / "cpt_supplemental_values.csv")

    assumed = next(row for row in rows if row["nzgd_id"] == str(ASSUMED_RECORD))
    assert (assumed["ground_water_level"], assumed["gwl_method"]) == ("", "")
    assert (assumed["assumed_ground_water_level"], assumed["assumed_gwl_method"]) == (
        "2.0",
        labels.ASSUMED,
    )
    assert assumed["collapse_depth"] == "1.7"


def test_every_finding_is_reported_with_its_place(source: Path, tmp_path: Path) -> None:
    _run(source, tmp_path / "out", [])

    findings = _read(tmp_path / "out" / "values" / "supplemental_findings.csv")

    assert list(findings[0]) == list(supplemental_run.FINDING_COLUMNS)
    of_the_second = [
        (row["quantity"], row["value"], row["kind"], row["label"], row["row"])
        for row in findings
        if row["nzgd_id"] == str(ASSUMED_RECORD)
    ]
    assert of_the_second == [
        (supplemental.GROUNDWATER_LEVEL, "2.0", labels.ASSUMED, "Assumed GWL:", "0"),
        (supplemental.COLLAPSE_DEPTH, "1.7", labels.STATED, "SWL", "1"),
        (supplemental.GROUNDWATER_LEVEL, "", labels.NOT_GIVEN, "SWL", "1"),
        (supplemental.GROUNDWATER_LEVEL, "", labels.NOT_GIVEN, "Water level", "2"),
    ]
    assert {row["nzgd_id"] for row in findings} == {"1", "2", "4"}


def test_the_values_of_a_record_are_chosen_from_all_its_files(
    source: Path, tmp_path: Path
) -> None:
    _run(source, tmp_path / "out", [(TWO_FILE_RECORD, "CPT_4_Raw02.csv", "trace", 0.8)])

    records = _read(tmp_path / "out" / "values" / "supplemental_values.csv")

    assert list(records[0]) == list(supplemental_run.RECORD_COLUMNS)
    # A row for each CPT record that has files, whether or not it gives a value.
    assert [row["nzgd_id"] for row in records] == ["1", "2", "4"]
    two_files = records[2]
    # The level of the file that gave the trace is taken; both are counted.
    assert (
        two_files["groundwater_level"],
        two_files["groundwater_level_kind"],
        two_files["groundwater_level_distinct"],
        two_files["groundwater_level_file"],
    ) == ("1.8", labels.STATED, "2", "CPT_4_Raw02.csv")
    assert two_files["predrill_depth"] == "0.0"
    assumed = records[1]
    assert assumed["groundwater_level"] == ""
    assert assumed["groundwater_level_kind"] == labels.NOT_GIVEN
    assert assumed["assumed_groundwater_level"] == "2.0"
    assert assumed["collapse_depth"] == "1.7"


def test_a_sheet_that_is_no_trace_of_the_run_does_not_decide_the_choice(
    source: Path, tmp_path: Path
) -> None:
    # The sheet of the second file gave no trace: its outcome says so.
    _run(
        source,
        tmp_path / "out",
        [(TWO_FILE_RECORD, "CPT_4_Raw02.csv", "no_table", 0.0)],
    )

    records = _read(tmp_path / "out" / "values" / "supplemental_values.csv")

    assert records[2]["groundwater_level"] == "1.5"


def test_cells_that_were_not_understood_are_counted_with_example_records(
    source: Path, tmp_path: Path
) -> None:
    _run(source, tmp_path / "out", [])

    unread = _read(tmp_path / "out" / "values" / "supplemental_unread.csv")

    assert list(unread[0]) == list(supplemental_run.UNREAD_COLUMNS)
    assert unread == [
        {
            "records": "2",
            "cells": "2",
            "under_label": "",
            "text": "groundwater at:",
            "examples": "1:CPT_1_Raw01.csv[0] 4:CPT_4_Raw01.csv[0]",
        }
    ]


def test_a_file_that_cannot_be_read_is_passed_over(
    source: Path, tmp_path: Path
) -> None:
    (source / str(HEADER_RECORD) / "CPT_1_Raw02.xlsx").write_bytes(b"PK\x03\x04 broken")

    _run(source, tmp_path / "out", [])

    rows = _read(tmp_path / "out" / "values" / "cpt_supplemental_values.csv")
    assert [row["file_name"] for row in rows if row["nzgd_id"] == "1"] == [
        "CPT_1_Raw01.csv"
    ]


def test_the_files_of_a_record_are_read_by_the_reader_it_is_given(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "7"
    folder.mkdir()
    (folder / "CPT_7_Raw01.csv").write_text("Predrill,0.5\n")
    (folder / "CPT_7_Raw02.csv").write_text("Predrill,0.9\n")
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags())
    (folder / "CPT_7_Rpt01.pdf").write_bytes(b"%PDF-1.4 not read")
    read: list[str] = []

    def reader(path: Path) -> list[grids.Sheet]:
        read.append(path.name)
        if path.name == "CPT_7_Raw02.csv":
            raise grids.NotReadError("made_up", "the reader given refused it")
        return grids.read_sheets(path)

    given = supplemental_run.read_record(folder, {}, read_sheets=reader)

    # Each workbook and text file, in order; not the AGS file, nor the PDF.
    assert read == ["CPT_7_Raw01.csv", "CPT_7_Raw02.csv"]
    assert [(row["file_name"], row["predrill_depth"]) for row in given["values"]] == [
        ("CPT_7_Raw01.csv", 0.5)
    ]


def test_the_workbook_of_a_dilatometer_test_is_not_read(tmp_path: Path) -> None:
    # 251353, SCP_251353_388474.xlsx: a CPT record that also holds the
    # workbook of a dilatometer test, laid out as that of the sounding. The
    # hole that collapsed is the dilatometer's.
    folder = tmp_path / "7"
    folder.mkdir()
    told = [
        ["Hole Depth (m)", "Termination Reason", "Remarks Office", "Remarks Field"],
        [4.6, None, "Field water measurement: Hole collapse, depth: 0.3 m", None],
    ]
    for name, readings in (
        ("SCP_7_1.xlsx", ("CPT Data", ["Depth (m)", "qc (MPa)", "fs (MPa)"])),
        ("SCP_7_2.xlsx", ("DMT Data", ["Depth (m)", "P0 (kPa)", "P1 (kPa)"])),
    ):
        workbook = openpyxl.Workbook()
        workbook.active.title = readings[0]
        workbook.active.append(readings[1])
        workbook.active.append([0.2, 1.5, 0.02])
        sheet = workbook.create_sheet("Test Information")
        for row in told:
            sheet.append(row)
        workbook.save(folder / name)

    read = supplemental_run.read_record(folder, {})

    assert [
        (row["file_name"], row["sheet_name"], row["quantity"])
        for row in read["findings"]
    ] == [("SCP_7_1.xlsx", "Test Information", supplemental.COLLAPSE_DEPTH)]
    assert read["unread"] == []


def test_worksheets_of_one_name_once_their_hyphens_are_underscores_give_no_values(
    tmp_path: Path,
) -> None:
    # Their values would come to one sheet, CPT_01, as their traces would.
    folder = tmp_path / "7"
    folder.mkdir()
    workbook = openpyxl.Workbook()
    workbook.active.title = "CPT-01"
    for title, predrill in (("CPT-01", 0.5), ("CPT_01", 0.9), ("CPT_02", 1.2)):
        sheet = workbook[title] if title in workbook else workbook.create_sheet(title)
        sheet.append(["Predrill", predrill])
        sheet.append(["Depth (m)", "qc (MPa)", "fs (MPa)"])
        sheet.append([0.2, 1.5, 0.02])
    workbook.save(folder / "CPT_7_Raw01.xlsx")

    read = supplemental_run.read_record(folder, {})

    assert [(row["sheet_name"], row["predrill_depth"]) for row in read["values"]] == [
        ("CPT_02", 1.2)
    ]


def test_the_ends_of_the_traces_are_read_from_the_report_of_the_sheets(
    tmp_path: Path,
) -> None:
    report = tmp_path / "cpt_sheets.csv"
    report.write_text(
        "nzgd_id,file_name,sheet_name,outcome,depth_to_m\n"
        "1,a.csv,0,trace,9.4\n"
        "1,b.xlsx,CPT_01,trace,0.0\n"
        "1,b.xlsx,CPT_02,no trace,3.1\n"
        "1,b.xlsx,CPT_03,trace,-0.0\n"
        "1,b.xlsx,CPT_04,trace,\n"
        "2,c.ags,0,not used,\n"
        "2,d.csv,0,trace,1e-05\n"
        "3,e.csv,0,trace,\n"
        # A row cut short has no depth at all.
        "4,f.csv,0,trace\n",
        encoding="utf-8",
    )

    ends = supplemental_run._traces(report)

    # Every file that gave a trace, also one whose end is not given; a depth
    # of 0 is an end like any other, written as it was (-0.0 told by its repr).
    assert repr(ends) == repr(
        {
            "1": {"a.csv": [9.4], "b.xlsx": [0.0, -0.0]},
            "2": {"d.csv": [1e-05]},
            "3": {"e.csv": []},
            "4": {"f.csv": []},
        }
    )


def test_the_ends_of_the_traces_of_rows_in_memory_are_those_of_their_report(
    tmp_path: Path,
) -> None:
    def row(record_id: str, file_name: str, outcome: str, depth: object) -> dict:
        made: dict[str, object] = dict.fromkeys(record.REPORT_COLUMNS, "")
        made.update(
            nzgd_id=record_id, file_name=file_name, outcome=outcome, depth_to_m=depth
        )
        return made

    # As the trace reader gives them: a depth a float, or empty.
    rows = [
        row("1", "a.csv", TRACE, 9.4),
        row("1", "b.xlsx", TRACE, 0.0),
        row("1", "b.xlsx", NO_TRACE, ""),
        row("1", "b.xlsx", TRACE, -0.0),
        row("1", "c.xlsx", TRACE, 0.1 + 0.2),
        row("2", "d.ags", NOT_USED, ""),
        row("2", "e.csv", TRACE, 1e-05),
        row("2", "f.csv", TRACE, ""),
        row("3", "g.csv", TRACE, float("nan")),
    ]
    report = tmp_path / "cpt_sheets.csv"
    with report.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=record.REPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    ends = supplemental_run.traces_of_rows(rows)

    # What the report written of them gives, to the bit (a depth of 0 kept).
    assert repr(ends) == repr(supplemental_run._traces(report))
    assert repr(ends) == repr(
        {
            "1": {"a.csv": [9.4], "b.xlsx": [0.0, -0.0], "c.xlsx": [0.1 + 0.2]},
            "2": {"e.csv": [1e-05], "f.csv": []},
            "3": {"g.csv": [float("nan")]},
        }
    )


_MADE_UP_UNREAD = {
    "1": [
        ("1", "a.csv[0]", "Water level", "Dip 1.5 m"),
        ("1", "a.csv[0]", "Water  LEVEL", "dip 2,5 m"),
        ("1", "b.csv[0]", "", "Groundwater at:"),
        ("1", "b.csv[0]", "", "x" * 200),
    ],
    "2": [("2", "a.csv[0]", "", " GROUNDWATER   at: ")],
    "3": [("3", "c.xlsx[CPT_01]", "", "Groundwater at:")],
    "4": [("4", "d.csv[0]", "", "Groundwater at:")],
    "5": [("5", "e.csv[0]", "", "Groundwater at:")],
}


def _made_up_read(record_dir: Path, **_: object) -> tuple[list, dict]:
    """Stand in for the reader of a record: give made-up cells not understood."""
    record_id = record_dir.name
    return [], {
        "values": [],
        "findings": [],
        "record": {"nzgd_id": record_id},
        "unread": _MADE_UP_UNREAD[record_id],
    }


def test_the_cells_not_understood_are_counted_by_kind_records_and_examples(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    for record_id in _MADE_UP_UNREAD:
        (source / record_id).mkdir(parents=True)
    synthetic.write_index(
        tmp_path / "index.csv", dict.fromkeys(map(int, _MADE_UP_UNREAD), "SCP")
    )

    _run(source, tmp_path / "out", [], read=_made_up_read)

    values = tmp_path / "out" / "values"
    assert [row["nzgd_id"] for row in _read(values / "supplemental_values.csv")] == [
        "1",
        "2",
        "3",
        "4",
        "5",
    ]
    # A kind is its label and text compared, with numbers as "#" and cut at
    # 160 characters; the records that hold most come first, then by kind;
    # a record is counted once however many of its cells are of the kind,
    # and named once among the first three examples.
    assert [
        list(row.values()) for row in _read(values / "supplemental_unread.csv")
    ] == [
        ["5", "5", "", "groundwater at:", "1:b.csv[0] 2:a.csv[0] 3:c.xlsx[CPT_01]"],
        ["1", "1", "", "x" * 160, "1:b.csv[0]"],
        ["1", "2", "water level", "dip # m", "1:a.csv[0]"],
    ]


def _read_of(record_id: str, *unread: tuple[str, str, str, str]) -> dict:
    """Make up what the reader of a record gives: a value, a finding, the record."""
    return {
        "values": [{"nzgd_id": record_id, "file_name": "a.csv", "predrill_depth": 0.5}],
        "findings": [{"nzgd_id": record_id, "file_name": "a.csv", "value": 0.5}],
        "record": {"nzgd_id": record_id, "predrill_depth": 0.5},
        "unread": list(unread),
    }


def test_the_values_of_the_records_are_written_in_their_order_with_their_unread_cells(
    tmp_path: Path,
) -> None:
    paths = [tmp_path / name for name in ("values.csv", "findings.csv", "records.csv")]

    with supplemental_run.writing_values(*paths) as writers:
        # Each file takes its name when the block ends.
        assert [path.exists() for path in paths] == [False] * 3
        writers.write(_read_of("1", ("1", "a.csv[0]", "GWL", "dry 2 m")))
        writers.write(_read_of("2", ("2", "a.csv[0]", "gwl", "Dry 3.5 m")))
    writers.write_unread(tmp_path / "unread.csv")

    values, findings, records = (_read(path) for path in paths)
    assert list(values[0]) == list(supplemental_run.VALUE_COLUMNS)
    assert [(row["nzgd_id"], row["predrill_depth"]) for row in values] == [
        ("1", "0.5"),
        ("2", "0.5"),
    ]
    assert list(findings[0]) == list(supplemental_run.FINDING_COLUMNS)
    assert [row["nzgd_id"] for row in findings] == ["1", "2"]
    assert list(records[0]) == list(supplemental_run.RECORD_COLUMNS)
    assert [row["nzgd_id"] for row in records] == ["1", "2"]
    assert _read(tmp_path / "unread.csv") == [
        {
            "records": "2",
            "cells": "2",
            "under_label": "gwl",
            "text": "dry # m",
            "examples": "1:a.csv[0] 2:a.csv[0]",
        }
    ]


def test_the_values_of_records_whose_writing_fails_take_no_name(tmp_path: Path) -> None:
    paths = [tmp_path / name for name in ("values.csv", "findings.csv", "records.csv")]

    with (
        pytest.raises(RuntimeError, match="made up: the run stopped"),
        supplemental_run.writing_values(*paths) as writers,
    ):
        writers.write(_read_of("1"))
        raise RuntimeError("made up: the run stopped")

    assert list(tmp_path.iterdir()) == []


def _mark_the_job(job: tuple[Path, object]) -> dict:
    """Stand in for the reader of a record: leave a mark beside the source."""
    marks = job[0].parent.parent / "marks"
    marks.mkdir(exist_ok=True)
    (marks / job[0].name).write_text("")
    return {"values": [], "findings": [], "record": [], "unread": []}


def test_a_file_of_values_that_cannot_be_opened_stops_before_any_record_is_read(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = tmp_path / "marks"

    @contextlib.contextmanager
    def unopenable(path: Path) -> Generator[None]:
        # As long as a worker would need to read a record, had one begun.
        marks_within(marks, 1.0)
        raise PermissionError(13, "made up: no values here", str(path))
        yield

    monkeypatch.setattr(supplemental_run, "_read_job", _mark_the_job)
    monkeypatch.setattr(supplemental_run, "writing_text", unopenable)

    with pytest.raises(PermissionError, match="made up: no values here"):
        _run_alone(source, tmp_path / "out", [])

    assert marks_within(marks, 0) == []
