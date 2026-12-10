"""Extracting the traces of one record."""

import dataclasses
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import grids, record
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


NOT_A_SOUNDING = "Test no,Depth(m),Blows\n" + "".join(
    f"1,{0.1 * row:.1f},{row}\n" for row in range(1, 30)
)


def test_every_workbook_and_text_file_of_a_record_gives_its_trace(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_Raw02.txt").write_text(synthetic.trace_csv("qc (MPa)", QC))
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
        "source_note",
        "investigation_number",
    ]
    # The files in the order of their names.
    assert traces.groupby("investigation_number")["file_name"].first().tolist() == [
        "CPT_7_Raw01.csv",
        "CPT_7_Raw02.txt",
    ]
    assert traces["sheet_name"].unique().tolist() == ["0"]
    assert len(traces) == 2 * synthetic.ROWS
    assert traces["qc"].tolist()[: synthetic.ROWS] == QC
    # A trace of a workbook or a text file needs no word on where it is from.
    assert traces["source_note"].unique().tolist() == [""]
    assert not (tmp_path / "failed" / "7.parquet").exists()
    assert [(row["outcome"], row["source_note"]) for row in report] == [
        ("trace", ""),
        ("trace", ""),
    ]


def test_an_ags_file_is_not_used_where_another_file_gives_a_trace(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_AGS01.ags").write_text(
        synthetic.cpt_ags(remark=synthetic.DISCLAIMER)
    )

    text_row, ags_row = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["file_name"].unique().tolist() == ["CPT_7_Raw01.csv"]
    assert len(traces) == synthetic.ROWS
    assert text_row["outcome"] == "trace"
    assert (ags_row["file_name"], ags_row["outcome"], ags_row["reason"]) == (
        "CPT_7_AGS01.ags",
        "not used",
        (
            "another file of the record gives a trace: an AGS file is read only "
            "where none does"
        ),
    )
    # A file that was not needed is not one that failed.
    assert not (tmp_path / "failed" / "7.parquet").exists()


def test_an_ags_file_gives_the_trace_where_no_other_file_does(tmp_path: Path) -> None:
    folder = synthetic.write_record(tmp_path / "source", 7, NOT_A_SOUNDING)
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags(remark="Final"))

    text_row, ags_row = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["file_name"].unique().tolist() == ["CPT_7_AGS01.ags"]
    assert traces["source_note"].unique().tolist() == ["from an AGS file"]
    assert traces["investigation_number"].unique().tolist() == [0]
    assert (text_row["outcome"], ags_row["outcome"]) == ("no trace", "trace")
    assert ags_row["source_note"] == "from an AGS file"
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["file_name"].tolist() == ["CPT_7_Raw01.csv"]


def test_a_trace_of_an_ags_file_that_nzgd_digitised_is_marked(tmp_path: Path) -> None:
    beside_a_file = synthetic.write_record(tmp_path / "source", 7, NOT_A_SOUNDING)
    alone = tmp_path / "source" / "8"
    alone.mkdir()
    (alone / "CPT_8_Rep01.pdf").write_bytes(b"%PDF")
    for folder in (beside_a_file, alone):
        (folder / f"CPT_{folder.name}_AGS01.ags").write_text(
            synthetic.cpt_ags(remark=synthetic.DISCLAIMER)
        )

    _, of_a_file = _process(beside_a_file, tmp_path)
    (of_a_plot,) = _process(alone, tmp_path)

    digitised = (
        "from an AGS file that NZGD made by digitising what it hosts: it may not "
        "be complete, or prepared by the original provider"
    )
    assert of_a_file["source_note"] == digitised
    # With no file of readings in the record, the readings may be those of a
    # plot in a report.
    assert of_a_plot["source_note"] == (
        f"{digitised}; the record holds no other file of readings, so that "
        "these may have been read off a plot"
    )
    traces = pd.read_parquet(tmp_path / "trace" / "8.parquet")
    assert traces["source_note"].unique().tolist() == [of_a_plot["source_note"]]


def test_an_ags_file_that_gives_no_trace_is_reported_where_it_is_read(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_record(tmp_path / "source", 7, NOT_A_SOUNDING)
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags(("CPT01", "CPT02")))

    report = _process(folder, tmp_path)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["no_table", "ags_several_soundings"]
    assert [row["outcome"] for row in report] == ["no trace", "no trace"]
    assert not (tmp_path / "trace" / "7.parquet").exists()


def test_the_own_file_of_a_logger_gives_its_trace(tmp_path: Path) -> None:
    lines = ["$", "HA=1,HB=3,HC=CPTLOG-2.00,HD=24/09/2014,HG=", "#"]
    lines += [
        f"D={0.02 * row:.3f},QC={1.5 + row:.4f},FS={4.3 + row:.1f},"
        f"U={-1.6 - row:.1f},TA=1.49,B=17,%328544{row:04d}"
        for row in range(30)
    ]
    folder = synthetic.write_record(
        tmp_path / "source", 7, "\r\n".join([*lines, "15:End of test", ""]), ".cpt"
    )

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["file_name"].unique().tolist() == ["CPT_7_Raw01.cpt"]
    assert traces["Depth"].tolist()[:3] == [0.0, 0.02, 0.04]
    assert traces["qc"].tolist()[:2] == [1.5, 2.5]
    # The logger writes the sleeve friction and the pore pressure in kPa.
    assert traces["fs"].tolist()[:2] == pytest.approx([0.0043, 0.0053])
    assert traces["u"].tolist()[:2] == pytest.approx([-0.0016, -0.0026])
    assert row["outcome"] == "trace"
    # Each value stands in the cell of its name: the columns are the file's.
    assert (row["header_rows"], row["first_data_row"]) == ("", "")
    assert (
        row["depth_column"],
        row["qc_column"],
        row["fs_column"],
        row["u_column"],
    ) == (1, 2, 3, 4)


_OWN_HEADER = ["#", "H [m]", None, "qc [MPa]", None, "fs [MPa]", None, "u2 [MPa]"]


def _logger_workbook(
    tmp_path: Path,
    friction: list[float],
    rows_between: int = 0,
    header: list[str | None] = _OWN_HEADER,
    cone: list[float] | None = None,
) -> Path:
    """A workbook of a logger's rows of pairs (D, 0.01, QC, 1.0, ...) with a
    header of its own over the values, in the workbook's columns, that gives
    the sleeve friction and the pore pressure in MPa where the logger's own
    files are read in kPa. Rows of the logger's preamble may stand between."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "CPT01"
    sheet.append(["HA", 1, "HB", 2, "HC", "-"])
    sheet.append([*header, None, "Incl. [°]", None, "Temp [°C]"])
    for _ in range(rows_between):
        sheet.append(["CA", 0, "CB", 0])
    for row, fs in enumerate(friction):
        qc = round(1.0 + 0.1 * row, 4) if cone is None else cone[row]
        sheet.append(
            ["D", round(0.01 * row, 2), "QC", qc]
            + ["FS", fs, "U", round(0.001 * row, 4)]
            + ["TA", 0.5, "O", 12.0 + 0.1 * row]
        )
    folder = tmp_path / "source" / "7"
    folder.mkdir(parents=True)
    workbook.save(folder / "CPT_7_Raw01.xlsx")
    return folder


# Friction ratios of about 1 % as the header states MPa (and 0.001 % as the
# logger's kPa); of about 1 % as the logger's kPa (and 1,000 % as MPa); and of
# 50 % as MPa and 0.05 % as kPa, which no soil gives.
_IN_MEGAPASCALS = [round(0.01 + 0.001 * row, 4) for row in range(30)]
_IN_KILOPASCALS = [round(10.0 + 1.0 * row, 2) for row in range(30)]
_IN_NEITHER = [round(0.5 * (1.0 + 0.1 * row), 4) for row in range(30)]
HEADER_BORNE_OUT = (
    "the workbook's own header gives the units of the logger's pairs, and the "
    "friction ratio of their values bears them out: the pairs are read in those "
    "units"
)


@pytest.mark.parametrize("rows_between", [0, 2])
def test_a_logger_s_pairs_are_read_in_the_units_of_a_header_the_values_bear_out(
    tmp_path: Path, rows_between: int
) -> None:
    folder = _logger_workbook(tmp_path, _IN_MEGAPASCALS, rows_between)

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert (row["sheet_name"], row["outcome"]) == ("CPT01", "trace")
    # The depth is the pairs' D, the sleeve friction and the pore pressure in
    # the header's MPa.
    assert traces["Depth"].tolist()[:3] == [0.0, 0.01, 0.02]
    assert traces["fs"].tolist() == pytest.approx(_IN_MEGAPASCALS)
    assert traces["u"].tolist()[:3] == pytest.approx([0.0, 0.001, 0.002])
    assert (row["fs_unit_stated"], row["u_unit_stated"]) == ("mpa", "mpa")
    assert HEADER_BORNE_OUT in row["notes"]


def test_a_logger_s_pairs_are_read_in_the_logger_s_units_where_the_values_bear_them_out(
    tmp_path: Path,
) -> None:
    folder = _logger_workbook(tmp_path, _IN_KILOPASCALS)

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["fs"].tolist() == pytest.approx([fs / 1000 for fs in _IN_KILOPASCALS])
    assert traces["u"].tolist()[:3] == pytest.approx([0.0, 0.000001, 0.000002])
    assert (row["fs_unit_stated"], row["u_unit_stated"]) == ("kpa", "kpa")
    assert HEADER_BORNE_OUT not in row["notes"]


def test_a_logger_s_pairs_whose_values_bear_out_neither_unit_give_no_trace(
    tmp_path: Path,
) -> None:
    folder = _logger_workbook(tmp_path, _IN_NEITHER)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        (
            "the workbook's own header gives the sleeve friction of the logger's "
            "pairs in mpa, where the logger writes it in kpa, and the friction "
            "ratio of its values bears out neither"
        ),
    )
    assert not (tmp_path / "trace" / "7.parquet").exists()


def test_a_logger_s_frictions_kept_as_a_placeholder_in_32_bits_give_no_ratio(
    tmp_path: Path,
) -> None:
    # Three in five of the frictions are the listed -9.999 kept in 32 bits.
    single = float(np.float32(-9.999))
    friction = [
        single if row % 5 < 3 else fs for row, fs in enumerate(_IN_MEGAPASCALS * 2)
    ]
    folder = _logger_workbook(tmp_path, friction)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["fs_unit_stated"]) == ("trace", "mpa")
    assert HEADER_BORNE_OUT in row["notes"]


@pytest.mark.parametrize("rows_between", [0, 2])
def test_a_logger_s_pairs_under_a_header_that_names_other_quantities_give_no_trace(
    tmp_path: Path, rows_between: int
) -> None:
    # The workbook's own header names the sleeve friction over the cone
    # resistance's values, and the cone resistance over the friction's.
    swapped = ["#", "H [m]", None, "fs [MPa]", None, "qc [MPa]", None, "u2 [MPa]"]
    folder = _logger_workbook(tmp_path, _IN_MEGAPASCALS, rows_between, swapped)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "two rows of names over the table give the cone resistance different columns",
    )
    assert not (tmp_path / "trace" / "7.parquet").exists()
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["no_table"]


@pytest.mark.parametrize("rows_between", [0, 2])
def test_a_logger_s_pairs_under_a_header_of_the_logger_s_units_are_read_in_them(
    tmp_path: Path, rows_between: int
) -> None:
    agreeing = ["#", "H [m]", None, "qc [MPa]", None, "fs [kPa]", None, "u2 [kPa]"]
    folder = _logger_workbook(tmp_path, _IN_KILOPASCALS, rows_between, agreeing)

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["fs"].tolist() == pytest.approx([fs / 1000 for fs in _IN_KILOPASCALS])
    assert (row["fs_unit_stated"], row["u_unit_stated"]) == ("kpa", "kpa")
    assert HEADER_BORNE_OUT not in row["notes"]


def test_a_logger_s_pairs_with_too_few_rows_for_a_ratio_give_no_trace(
    tmp_path: Path,
) -> None:
    # Only 8 rows have a cone resistance above 0.2 MPa.
    cone = [0.15] * 22 + [1.0 + 0.1 * row for row in range(8)]
    folder = _logger_workbook(tmp_path, _IN_MEGAPASCALS, cone=cone)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        (
            "the workbook's own header gives the sleeve friction of the logger's "
            "pairs in mpa, where the logger writes it in kpa, and fewer than 10 of "
            "its rows give a friction ratio (a cone resistance above 0.2 MPa)"
        ),
    )


def test_where_one_unit_gives_too_few_rows_for_a_ratio_the_reason_says_so(
    tmp_path: Path,
) -> None:
    # The header gives the cone resistance in kPa: in that unit no row has a
    # cone resistance above 0.2 MPa. In the logger's MPa all 30 rows have one,
    # and the friction ratio bears out neither unit. The reason is that of the
    # unit with the fewer rows.
    in_kilopascals = [
        "#",
        "H [m]",
        None,
        "qc [kPa]",
        None,
        "fs [MPa]",
        None,
        "u2 [MPa]",
    ]
    folder = _logger_workbook(tmp_path, _IN_NEITHER, header=in_kilopascals)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        (
            "the workbook's own header gives the sleeve friction of the logger's "
            "pairs in mpa, where the logger writes it in kpa, and fewer than 10 of "
            "its rows give a friction ratio (a cone resistance above 0.2 MPa)"
        ),
    )


def test_of_two_pairs_under_names_of_other_quantities_the_first_is_named(
    tmp_path: Path,
) -> None:
    # Over the values of the logger's D and QC, the workbook's own header
    # names the pore pressure and the sleeve friction. Each of those two also
    # stands over its own pair, further right. The reason names the quantity
    # of the first pair from the left.
    moved = ["#", "u2 [MPa]", None, "fs [MPa]", None, "fs [MPa]", None, "u2 [MPa]"]
    folder = _logger_workbook(tmp_path, _IN_MEGAPASCALS, header=moved)

    (row,) = _process(folder, tmp_path)

    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "two rows of names over the table give the pore pressure different columns",
    )


def test_worksheets_of_one_name_once_their_hyphens_are_underscores_give_no_trace(
    tmp_path: Path,
) -> None:
    # Two soundings of one workbook would be stored as one sheet, CPT_01.
    workbook = openpyxl.Workbook()
    first = workbook.active
    assert first is not None
    first.title = "CPT-01"
    for title, scale in (("CPT-01", 1.0), ("CPT_01", 3.0), ("CPT_02", 2.0)):
        sheet = workbook[title] if title in workbook else workbook.create_sheet(title)
        sheet.append(["Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"])
        for depth, qc in zip(
            synthetic.depths(), synthetic.cone_resistances(scale), strict=True
        ):
            sheet.append([depth, qc, 0.02, 0.01])
    folder = tmp_path / "source" / "7"
    folder.mkdir(parents=True)
    workbook.save(folder / "CPT_7_Raw01.xlsx")

    report = _process(folder, tmp_path)

    # A row of the report for each name a sheet is stored by, as the build
    # needs: the sheets of that name give no trace, and the others theirs.
    assert [(row["sheet_name"], row["outcome"], row["reason"]) for row in report] == [
        (
            "CPT_01",
            "no trace",
            (
                "the worksheets 'CPT-01' and 'CPT_01' have one name once hyphens "
                "are underscores: none of them is read"
            ),
        ),
        ("CPT_02", "trace", ""),
    ]
    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["sheet_name"].unique().tolist() == ["CPT_02"]
    assert traces["qc"].tolist() == synthetic.cone_resistances(2.0)
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed[["sheet_name", "category"]].to_dict("records") == [
        {"sheet_name": "CPT_01", "category": "same_sheet_name"}
    ]


def _above_the_water_csv() -> str:
    """A sounding above the water table: fs in kPa, its unit judged; u2 a few
    tenths of a kPa, no unit stated."""
    lines = ["Depth (m),qc (MPa),fs,U2"]
    lines += [
        f"{0.02 * row:.2f},{1.0 + 0.03 * row:.3f},{10 + 0.2 * row:.1f},"
        f"{-0.5 + 0.02 * row:.3f}"
        for row in range(1, 61)
    ]
    return "\n".join(lines) + "\n"


def test_a_pore_pressure_without_a_unit_of_a_text_file_follows_the_friction(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_record(tmp_path / "source", 7, _above_the_water_csv())

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["u"].tolist()[:2] == pytest.approx([-0.00048, -0.00046])
    assert row["u_factor"] == 0.001
    assert "the pore pressure is taken to be in kilopascals too" in row["notes"]


def test_a_pore_pressure_without_a_unit_of_an_ags_file_stays_as_it_is(
    tmp_path: Path,
) -> None:
    # An AGS file states each unit in a row of its own; where it leaves those
    # of the sleeve friction and the pore pressure blank, nothing tells them.
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPT_DPTH","SCPT_RES","SCPT_FRES","SCPT_PWP2"',
        '"UNIT","","m","MPa","",""',
        '"TYPE","ID","2DP","3DP","1DP","3DP"',
    ]
    lines += [
        f'"DATA","CPT01","{0.02 * row:.2f}","{1.0 + 0.03 * row:.3f}",'
        f'"{10 + 0.2 * row:.1f}","{-0.5 + 0.02 * row:.3f}"'
        for row in range(1, 61)
    ]
    folder = synthetic.write_record(
        tmp_path / "source", 7, "\r\n".join([*lines, ""]), ".ags"
    )

    (row,) = _process(folder, tmp_path)

    traces = pd.read_parquet(tmp_path / "trace" / "7.parquet")
    assert traces["u"].tolist()[:2] == pytest.approx([-0.48, -0.46])
    assert traces["fs"].tolist()[0] == pytest.approx(0.0102)
    assert row["u_factor"] == 1.0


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
            "details": "no data files (the record may hold reports as PDF files)",
        }
    ]
    assert not (tmp_path / "trace" / "7.parquet").exists()
    assert (row["outcome"], row["reason"]) == (
        "no trace",
        "no data files (the record may hold reports as PDF files)",
    )


def test_a_trace_whose_writing_fails_leaves_no_file_of_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk or a stop part way through the writing leaves no trace cut short.

    A build would take such a file as the record's trace and fail on it.
    """
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    writes = pd.DataFrame.to_parquet

    def cut_short(frame: pd.DataFrame, path: Path) -> None:
        writes(frame, path)
        path.write_bytes(path.read_bytes()[:20])
        raise OSError(28, "made up: no space left on the device")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", cut_short)

    with pytest.raises(OSError, match="no space left"):
        _process(folder, tmp_path)

    assert list((tmp_path / "trace").iterdir()) == []


def test_a_file_that_cannot_be_read_does_not_stop_the_others(tmp_path: Path) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_Raw02.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags(("CPT01", "CPT02")))

    report = _process(folder, tmp_path)

    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["unreadable_file"]
    assert failed["failed_extraction_index"].tolist() == [0]
    assert [row["outcome"] for row in report] == ["trace", "no trace", "not used"]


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
    of_ags = tmp_path / "source" / "8"
    of_ags.mkdir()
    (of_ags / "CPT_8_AGS01.ags").write_text(synthetic.cpt_ags())

    (text_row,) = _process(folder, tmp_path)
    (ags_row,) = _process(of_ags, tmp_path)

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


def test_the_files_of_a_record_are_read_by_the_reader_it_is_given(
    tmp_path: Path,
) -> None:
    folder = synthetic.write_record(
        tmp_path / "source", 7, synthetic.trace_csv("qc (MPa)", QC)
    )
    (folder / "CPT_7_Raw02.txt").write_text(synthetic.trace_csv("qc (MPa)", QC))
    (folder / "CPT_7_AGS01.ags").write_text(synthetic.cpt_ags())
    of_ags = tmp_path / "source" / "8"
    of_ags.mkdir()
    (of_ags / "CPT_8_AGS01.ags").write_text(synthetic.cpt_ags())
    read: list[str] = []

    def reader(path: Path) -> list[grids.Sheet]:
        read.append(path.name)
        if path.name == "CPT_7_Raw02.txt":
            raise grids.NotReadError("made_up", "the reader given refused it")
        return grids.read_sheets(path)

    rows = [
        row
        for each in (folder, of_ags)
        for row in record.process_one_record(
            each,
            PARAMETERS,
            tmp_path / "trace",
            tmp_path / "failed",
            read_sheets=reader,
        )
    ]

    # Each file that the reading of a record reads, in its order, and no
    # other: an AGS file is not read where another file gives a trace.
    assert read == ["CPT_7_Raw01.csv", "CPT_7_Raw02.txt", "CPT_8_AGS01.ags"]
    assert [(row["file_name"], row["outcome"], row["reason"]) for row in rows] == [
        ("CPT_7_Raw01.csv", "trace", ""),
        ("CPT_7_Raw02.txt", "no trace", "the reader given refused it"),
        ("CPT_7_AGS01.ags", "not used", record._AGS_NOT_NEEDED),
        ("CPT_8_AGS01.ags", "trace", ""),
    ]
    failed = pd.read_parquet(tmp_path / "failed" / "7.parquet")
    assert failed["category"].tolist() == ["made_up"]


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


def test_the_files_of_a_record_are_listed_in_natural_order(tmp_path: Path) -> None:
    for name in ("b10.xlsx", "b2.xlsx", "a.ags"):
        (tmp_path / name).write_text("x")
    (tmp_path / "folder").mkdir()

    assert record.record_files(tmp_path) == [
        tmp_path / "a.ags",
        tmp_path / "b2.xlsx",
        tmp_path / "b10.xlsx",
    ]
