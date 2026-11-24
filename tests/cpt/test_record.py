"""Extracting the traces of one record."""

import dataclasses
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import record
from geotech_extract.parameters import CptParameters, cpt_parameters
from tests.cpt import synthetic

PARAMETERS = cpt_parameters(load_defaults()["parameters"])
QC = synthetic.cone_resistances(1.0)


def _process(
    folder: Path, tmp_path: Path, parameters: CptParameters = PARAMETERS
) -> list[dict]:
    return record.process_one_record(
        folder, parameters, tmp_path / "trace", tmp_path / "failed"
    )


def test_every_data_file_of_a_record_gives_its_trace(tmp_path: Path) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags())
    (folder / "CPT_7_Rep01.pdf").write_bytes(b"%PDF")

    report = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert list(traces.columns) == [
        "Depth",
        "qc",
        "fs",
        "u",
        "file_name",
        "sheet_name",
        "explicit_unit_conversions",
        "inferred_unit_conversions",
        "investigation_number",
    ]
    # Spreadsheets and text first, then AGS, each in the order of its name.
    assert traces.groupby("investigation_number")["file_name"].first().tolist() == [
        "CPT_7_Raw01.csv",
        "CPT_7_AGS01.ags",
    ]
    assert traces["sheet_name"].unique().tolist() == ["0"]
    assert len(traces) == 2 * synthetic.ROWS
    assert traces["qc"].tolist()[: synthetic.ROWS] == QC
    assert not (tmp_path / "failed" / "7.parquet").exists()
    assert [row["outcome"] for row in report] == ["trace", "trace"]


def test_the_report_says_how_a_sheet_was_read(tmp_path: Path) -> None:
    text = synthetic.trace_csv(
        "qc (kPa)", synthetic.cone_resistances(1000.0), preamble=["Site,A road", ""]
    )
    folder = synthetic.write_record(tmp_path / "source", 7, text)

    (row,) = _process(folder, tmp_path)

    assert set(row) == set(record.REPORT_COLUMNS)
    assert {
        key: row[key]
        for key in (
            "nzgd_id",
            "file_name",
            "sheet_name",
            "outcome",
            "reason",
            "combination",
            "combination_listed",
            "header_rows",
            "first_data_row",
            "rows",
            "depth_column",
            "depth_header",
            "qc_column",
            "qc_header",
            "qc_unit_stated",
            "qc_factor",
            "u_header",
            "stated_conversions",
            "judged_conversions",
        )
    } == {
        "nzgd_id": "7",
        "file_name": "CPT_7_Raw01.csv",
        "sheet_name": "0",
        "outcome": "trace",
        "reason": "",
        "combination": "depth | qc | fs | u",
        "combination_listed": True,
        # Rows and columns are counted from 1, as a spreadsheet shows them.
        "header_rows": "3",
        "first_data_row": 4,
        "rows": synthetic.ROWS,
        "depth_column": 1,
        "depth_header": "Depth (m)",
        "qc_column": 2,
        "qc_header": "qc (kPa)",
        "qc_unit_stated": "kpa",
        "qc_factor": 0.001,
        "u_header": "u (MPa)",
        "stated_conversions": "qc (kPa) was converted from kPa to MPa",
        "judged_conversions": "",
    }
    assert row["depth_from_m"] == synthetic.depths()[0]
    assert row["depth_to_m"] == synthetic.depths()[-1]


def test_a_sheet_that_is_not_a_sounding_is_reported_with_its_header(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_xlsx_record(tmp_path / "source", 7, QC, sheet="CPT-01")
    path = folder / "CPT_7_Raw01.xlsx"
    workbook = openpyxl.load_workbook(path)
    notes = workbook.create_sheet("DPSH-Test")
    notes.append(["Test no", "Depth(m)", "Blows"])
    for blows in range(1, 9):
        notes.append([1, 0.1 * blows, blows])
    workbook.save(path)

    report = _process(folder, tmp_path)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed.to_dict("records") == [
        {
            "record_name": "7",
            "file_name": "CPT_7_Raw01.xlsx",
            "sheet_name": "DPSH_Test",
            "category": "no_table",
            "details": (
                "no row names two of the depth, the cone resistance and the "
                "sleeve friction"
            ),
            "failed_extraction_index": 0,
        }
    ]
    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["sheet_name"].unique().tolist() == ["CPT_01"]
    assert [(row["sheet_name"], row["outcome"]) for row in report] == [
        ("CPT_01", "trace"),
        ("DPSH_Test", "no trace"),
    ]
    assert report[1]["header"] == "Test no | Depth(m) | Blows"
    assert report[1]["reason"] == failed["details"][0]


def test_a_record_without_a_data_file(tmp_path: Path) -> None:
    folder = tmp_path / "source" / "7"
    folder.mkdir(parents=True)
    (folder / "CPT_7_Rep01.pdf").write_bytes(b"%PDF")

    (row,) = _process(folder, tmp_path)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed[["record_name", "category", "details"]].to_dict("records") == [
        {
            "record_name": "7",
            "category": "no_data_files",
            "details": "no data files (may contain pdf and cpt)",
        }
    ]
    assert not (tmp_path / "trace" / "7.parquet").exists()
    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "no data files (may contain pdf and cpt)",
    )


def test_a_file_that_cannot_be_read_does_not_stop_the_others(tmp_path: Path) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_Raw02.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags(("CPT01", "CPT02")))

    report = _process(folder, tmp_path)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["unreadable_file", "ags_several_soundings"]
    assert failed["failed_extraction_index"].tolist() == [0, 1]
    assert [row["outcome"] for row in report] == ["trace", "no trace", "no trace"]


def test_a_record_known_to_be_unusable_is_left_alone(tmp_path: Path) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    parameters = dataclasses.replace(
        PARAMETERS,
        known_special_cases={"CPT_7": "corrupt_file - its columns are mixed"},
    )

    (row,) = _process(folder, tmp_path, parameters)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed[["category", "details"]].to_dict("records") == [
        {"category": "corrupt_file", "details": "its columns are mixed"}
    ]
    assert row["reason"] == "its columns are mixed"


def test_a_combination_of_names_not_seen_before_is_refused(tmp_path: Path) -> None:
    text = synthetic.trace_csv("Cone (MPa)", QC, depth_header="H [m]")
    folder = synthetic.write_record(tmp_path / "source", 7, text)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "the names 'h', 'cone', 'fs', 'u' have not been seen together in a header",
    )
    # The header is given, so that a combination that is right can be listed.
    assert row["header"] == "H [m] | Cone (MPa) | fs (MPa) | u (MPa) | Time (s)"
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["no_table"]


def test_a_combination_of_names_not_seen_before_can_be_taken_and_marked(
    tmp_path: Path,
) -> None:
    text = synthetic.trace_csv("Cone (MPa)", QC, depth_header="H [m]")
    folder = synthetic.write_record(tmp_path / "source", 7, text)
    taking = dataclasses.replace(
        PARAMETERS, take_unlisted_column_name_combinations=True
    )

    (row,) = _process(folder, tmp_path, taking)

    assert (row["outcome"], row["combination"], row["combination_listed"]) == (
        "trace",
        "h | cone | fs | u",
        False,
    )
    assert row["notes"] == "this combination of names has not been seen before"


def test_the_report_gives_the_header_of_a_trace_too(tmp_path: Path) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags())

    text_row, ags_row = _process(folder, tmp_path)

    # Every cell of the names row, so that a column that was not taken shows.
    assert text_row["header"] == "Depth (m) | qc (MPa) | fs (MPa) | u (MPa) | Time (s)"
    # The rows of an AGS file's table are not rows of the file.
    assert (ags_row["header_rows"], ags_row["first_data_row"]) == ("", "")
    assert ags_row["rows"] == synthetic.ROWS


def test_a_record_that_cannot_be_read_does_not_stop_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )

    def fail(*_args: object) -> None:
        raise RuntimeError("something no one foresaw")

    monkeypatch.setattr(record.grids, "read_sheets", fail)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "RuntimeError: something no one foresaw",
    )
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["error"]


def test_the_report_gives_no_row_numbers_for_rows_of_pairs(tmp_path: Path) -> None:
    lines = [
        f"D,{0.01 * row:.2f},QC,{1.5 + row},FS,{4.3 + row},U,{-1.6 - row}"
        for row in range(1, 31)
    ]
    folder = synthetic.write_record(tmp_path / "source", 7, "\n".join(lines))

    (row,) = _process(folder, tmp_path)

    assert row["outcome"] == "trace"
    # The table was made of the rows; its rows and columns are not the file's.
    assert (row["header_rows"], row["first_data_row"]) == ("", "")
    assert (
        row["depth_column"],
        row["qc_column"],
        row["fs_column"],
        row["u_column"],
    ) == (2, 4, 6, 8)
    assert (row["fs_unit_stated"], row["u_unit_stated"]) == ("kpa", "kpa")
