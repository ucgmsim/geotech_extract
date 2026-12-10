"""Reading the files of a CPT record as grids of cells."""

from pathlib import Path

import openpyxl
import pytest

from geotech_extract.cpt import grids
from tests.cpt import synthetic


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def test_a_delimited_text_file_is_one_sheet(tmp_path: Path) -> None:
    text = synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0))

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", text))

    assert sheet.name == "0"
    assert sheet.grid[0] == ["Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)", "Time (s)"]
    assert len(sheet.grid) == 1 + synthetic.ROWS


def test_decimal_commas_are_read_as_decimal_points(tmp_path: Path) -> None:
    text = "Depth;qc;fs;u2\n" + "".join(
        f"0,{row:02d};1,{row};0,0{row};-0,00{row}\n" for row in range(1, 10)
    )

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", text))

    assert sheet.grid[1] == ["0.01", "1.1", "0.01", "-0.001"]


def test_a_decimal_comma_is_not_read_into_a_file_with_decimal_points(
    tmp_path: Path,
) -> None:
    text = "Depth;qc;fs;note\n" + "".join(
        f"0.{row:02d};1.{row};0.0{row};3,5\n" for row in range(1, 10)
    )

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", text))

    assert sheet.grid[1] == ["0.01", "1.1", "0.01", "3,5"]


def test_columns_of_white_space_are_split_where_the_values_stand(
    tmp_path: Path,
) -> None:
    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_Raw01.txt", synthetic.right_aligned_trace())
    )

    names_row = sheet.grid.index(["depth", "qc", "fs", "u", "t"])
    assert sheet.grid[names_row + 1] == ["(m)", "(MPa)", "(MPa)", "(MPa)", "(s)"]
    assert len(sheet.grid[names_row + 2]) == 5


def test_names_stand_over_their_values_when_the_first_column_has_none(
    tmp_path: Path,
) -> None:
    text = synthetic.right_aligned_trace(unnamed_first_column="row number")

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", text))

    assert ["", "depth", "qc", "fs", "u"] in sheet.grid
    assert ["", "(m)", "(MPa)", "(MPa)", "(MPa)"] in sheet.grid


def test_a_line_of_units_without_one_for_the_depth(tmp_path: Path) -> None:
    lines = [
        "Project: A road of some length",
        "",
        "   Depth      qc      fs      u2       I",
        "           [MPa]   [MPa]   [MPa]     [°]",
        "",
        *[
            f"{0.01 * row:8.2f}{1.0 + row:8.2f}{0.01 * row:8.3f}{-0.002:8.3f}{1.1:8.1f}"
            for row in range(1, 12)
        ],
    ]

    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_Raw01.txt", "\n".join(lines), "cp1252")
    )

    assert sheet.grid[2] == ["Depth", "qc", "fs", "u2", "I"]
    assert sheet.grid[3] == ["", "[MPa]", "[MPa]", "[MPa]", "[°]"]
    assert sheet.grid[4] == []
    assert sheet.grid[5] == ["0.01", "2.00", "0.010", "-0.002", "1.1"]


def test_a_workbook_gives_a_sheet_for_each_worksheet(tmp_path: Path) -> None:
    workbook = openpyxl.Workbook()
    first = workbook.active
    assert first is not None
    first.title = "CPT-01"
    first.append(["Depth (m)", "qc (MPa)"])
    first.append([0.01, 1.5])
    workbook.create_sheet("Notes").append(["Nothing here"])
    path = tmp_path / "CPT_1_Raw01.xlsx"
    workbook.save(path)

    first_sheet, second_sheet = grids.read_sheets(path)

    # The name is written as the supplemental values write it.
    assert (first_sheet.name, second_sheet.name) == ("CPT_01", "Notes")
    assert first_sheet.grid == [["Depth (m)", "qc (MPa)"], [0.01, 1.5]]


def test_worksheets_of_one_name_once_their_hyphens_are_underscores_are_not_read(
    tmp_path: Path,
) -> None:
    workbook = openpyxl.Workbook()
    first = workbook.active
    assert first is not None
    first.title = "CPT-01"
    for title in ("CPT-01", "CPT_01", "CPT-02"):
        sheet = workbook[title] if title in workbook else workbook.create_sheet(title)
        sheet.append(["Depth (m)", "qc (MPa)"])
        sheet.append([0.01, 1.5])
    path = tmp_path / "CPT_1_Raw01.xlsx"
    workbook.save(path)

    sheets = grids.read_sheets(path)

    # One sheet of each name, as the sheets of a CPT record are named.
    assert [sheet.name for sheet in sheets] == ["CPT_01", "CPT_02"]
    assert (sheets[0].grid, sheets[0].refusal) == (
        [],
        (
            "the worksheets 'CPT-01' and 'CPT_01' have one name once hyphens are "
            "underscores: none of them is read"
        ),
    )
    assert (sheets[1].grid, sheets[1].refusal) == (
        [["Depth (m)", "qc (MPa)"], [0.01, 1.5]],
        "",
    )


def test_text_in_a_file_named_as_a_workbook_is_read_as_text(tmp_path: Path) -> None:
    text = synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0))

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.xls", text))

    assert sheet.grid[0][0] == "Depth (m)"


def test_an_ags_file_gives_the_table_of_its_sounding(tmp_path: Path) -> None:
    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", synthetic.cpt_ags())
    )

    depth, qc, fs, u, _time = synthetic.trace_rows()[0]
    assert sheet.name == "0"
    assert sheet.grid[0] == ["Depth", "qc", "fs", "u2"]
    assert sheet.grid[1] == ["m", "MPa", "MPa", "MPa"]
    assert sheet.grid[2] == [str(depth), str(qc), str(fs), str(u)]
    assert len(sheet.grid) == 2 + len(synthetic.trace_rows())


def test_an_ags_file_without_a_pore_pressure_gives_three_columns(
    tmp_path: Path,
) -> None:
    text = synthetic.cpt_ags().replace(',"SCPT_PWP2"', ',"SCPT_COND"')

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_AGS01.ags", text))

    assert sheet.grid[0] == ["Depth", "qc", "fs"]


@pytest.mark.parametrize(
    ("text", "category", "details"),
    [
        (
            synthetic.cpt_ags(("CPT01", "CPT02")),
            "ags_several_soundings",
            "the SCPT table holds the rows of 2 soundings (CPT01, CPT02)",
        ),
        (
            synthetic.cpt_ags().replace("SCPT_FRES", "SCPT_FRIC"),
            "ags_missing_columns",
            "AGS file is missing SCPT_FRES",
        ),
        (
            synthetic.cpt_ags().replace('"GROUP","SCPT"', '"GROUP","SCPG"'),
            "ags_missing_table",
            "AGS file is missing the required SCPT table",
        ),
    ],
)
def test_an_ags_file_that_gives_no_table(
    tmp_path: Path, text: str, category: str, details: str
) -> None:
    with pytest.raises(grids.NotReadError) as raised:
        grids.read_sheets(_write(tmp_path / "CPT_1_AGS01.ags", text))

    assert (raised.value.category, raised.value.details) == (category, details)


def test_a_broken_workbook_is_not_read(tmp_path: Path) -> None:
    path = tmp_path / "CPT_1_Raw01.xlsx"
    path.write_bytes(b"PK\x03\x04 not a workbook")

    with pytest.raises(grids.NotReadError) as raised:
        grids.read_sheets(path)

    assert raised.value.category == "unreadable_file"


def test_the_delimiter_is_the_one_that_gives_the_most_rows_of_numbers(
    tmp_path: Path,
) -> None:
    # A tab-delimited table under a preamble that is full of commas.
    lines = ["Site: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16"] * 3
    lines += ["Depth\tqc\tfs\tu2"]
    lines += [f"0.{row:02d}\t1.{row}\t0.0{row}\t0.001" for row in range(1, 10)]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", "\n".join(lines)))

    assert sheet.grid[3] == ["Depth", "qc", "fs", "u2"]
    assert sheet.grid[4] == ["0.01", "1.1", "0.01", "0.001"]


def test_doubled_line_endings_are_not_blank_lines(tmp_path: Path) -> None:
    text = synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0))
    path = tmp_path / "CPT_1_Raw01.csv"
    path.write_bytes(text.replace("\n", "\r\r\n").encode())

    (sheet,) = grids.read_sheets(path)

    assert len(sheet.grid) == 1 + synthetic.ROWS
    assert sheet.grid[1][0] == str(synthetic.depths()[0])


def test_a_file_split_by_tabs_and_by_spaces_is_split_on_both(tmp_path: Path) -> None:
    # The depth and the cone resistance are set apart by spaces, the rest by tabs.
    lines = ["Depth     qc\tfs\tu2", "[MPa]\t[MPa]\t[MPa]"]
    lines += [f"0.{row:02d}      1.{row:02d}\t0.0{row}\t0.001" for row in range(1, 10)]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", "\n".join(lines)))

    assert sheet.grid[0] == ["Depth", "qc", "fs", "u2"]
    assert sheet.grid[2] == ["0.01", "1.01", "0.01", "0.001"]


def test_one_number_with_a_decimal_point_does_not_keep_decimal_commas(
    tmp_path: Path,
) -> None:
    # A preamble with one number written the other way, as in a coordinate.
    lines = ["Hydrostatic Line:;1.8", "Depth;qc;fs;u2"]
    lines += [f"0,{row:02d};1,{row};0,0{row};-0,00{row}" for row in range(1, 31)]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", "\n".join(lines)))

    assert sheet.grid[2] == ["0.01", "1.1", "0.01", "-0.001"]
    assert sheet.grid[0] == ["Hydrostatic Line:", "1.8"]


def test_decimal_commas_in_the_text_cells_of_a_workbook_are_read(
    tmp_path: Path,
) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["Depth", "qc", "fs", "u2"])
    for row in range(1, 13):
        sheet.append([f"0,{row:02d}", f"1,{row}", f"0,0{row:02d}", 3])
    path = tmp_path / "CPT_1_Raw01.xlsx"
    workbook.save(path)

    (read,) = grids.read_sheets(path)

    assert read.grid[1] == ["0.01", "1.1", "0.001", 3]


def test_rows_that_hold_each_name_beside_its_value_are_read_as_a_table(
    tmp_path: Path,
) -> None:
    # One make of logger writes every row as pairs: D, 0.01, QC, 5.8, ...
    lines = ["$", "HA,1,HB,2,HC,CPTLOG-2.00", "#"]
    lines += [
        f"D,{0.01 * row:.2f},QC,{1.5 + row},FS,{4.3 + row},U,{-1.6 - row},TA,0.89,O,28.5"
        for row in range(12)
    ]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", "\n".join(lines)))

    # The logger's units stand with the names: metres, MPa and kPa.
    assert sheet.grid[3] == ["D (m)", "QC (MPa)", "FS (kPa)", "U (kPa)", "TA", "O"]
    assert sheet.grid[4] == ["0.00", "1.5", "4.3", "-1.6", "0.89", "28.5"]
    assert len(sheet.grid) == 3 + 1 + 12
    assert sheet.notes == (
        (
            "the rows hold each name beside its value: read as a table under a row "
            "of the names"
        ),
    )


def test_a_cell_too_long_to_be_read_makes_the_file_unreadable(tmp_path: Path) -> None:
    text = "Depth,qc,fs,u2\n" + '0.01,1,2,"' + "x" * 140_000 + '"\n'

    with pytest.raises(grids.NotReadError) as raised:
        grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", text))

    assert raised.value.category == "unreadable_file"


def test_an_ags_table_without_rows_gives_no_table(tmp_path: Path) -> None:
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPT_DPTH","SCPT_RES","SCPT_FRES","SCPT_PWP2"',
        "",
    ]

    with pytest.raises(grids.NotReadError) as raised:
        grids.read_sheets(_write(tmp_path / "CPT_1_AGS01.ags", "\r\n".join(lines)))

    assert raised.value.category in {
        "no_ags_data_tables",
        "ags_without_rows",
        "unreadable_file",
    }


def test_a_row_of_pairs_with_more_pairs_than_the_others_is_a_row_of_the_table(
    tmp_path: Path,
) -> None:
    lines = [
        f"D,{0.01 * row:.2f},QC,{1.5 + row},FS,4.3,U,-1.6,TA,0.89" for row in range(12)
    ]
    lines[5] = lines[5] + ",B,3,M,7"

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", "\n".join(lines)))

    assert len(sheet.grid) == 1 + 12
    assert sheet.grid[6] == ["0.05", "6.5", "4.3", "-1.6", "0.89"]


def test_rows_of_words_and_numbers_that_are_not_a_logger_s_are_left_as_they_are(
    tmp_path: Path,
) -> None:
    lines = [
        f"Layer,{row},Thickness,{0.5 * row},Density,{17 + row},Rating,{row}"
        for row in range(12)
    ]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", "\n".join(lines)))

    assert sheet.grid[0][0] == "Layer"
    assert sheet.notes == ()


def test_the_tests_of_an_ags_file_stand_one_after_the_other(tmp_path: Path) -> None:
    # Two tests of one location, their rows sorted by depth: every depth twice.
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPG_TESN","SCPT_DPTH","SCPT_RES","SCPT_FRES","SCPT_PWP2"',
        '"UNIT","","","m","MPa","MPa","MPa"',
        '"TYPE","ID","X","2DP","3DP","4DP","4DP"',
    ]
    for row in range(1, 13):
        for test in ("2", "3"):
            lines.append(
                f'"DATA","CPT01","{test}","{0.02 * row:.2f}","{row}.{test}","0.01","0.001"'
            )

    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", "\r\n".join([*lines, ""]))
    )

    assert [row[1] for row in sheet.grid[2:]] == [
        *(f"{row}.2" for row in range(1, 13)),
        *(f"{row}.3" for row in range(1, 13)),
    ]


def test_an_ags_table_of_units_and_types_alone_gives_a_grid_without_readings(
    tmp_path: Path,
) -> None:
    # It is not refused as a table without rows: what has no reading is
    # refused where a grid is read, as it always was.
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPT_DPTH","SCPT_RES","SCPT_FRES"',
        '"UNIT","","m","MPa","MPa"',
        '"TYPE","ID","2DP","3DP","4DP"',
    ]

    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", "\r\n".join([*lines, ""]))
    )

    assert sheet.grid == [["Depth", "qc", "fs"], ["m", "MPa", "MPa"]]


@pytest.mark.parametrize("units", [True, False])
def test_the_first_row_of_data_of_an_ags_table_without_a_row_of_types_is_read(
    tmp_path: Path, units: bool
) -> None:
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPT_DPTH","SCPT_RES","SCPT_FRES"',
        *(['"UNIT","","m","MPa","MPa"'] if units else []),
    ]
    lines += [
        f'"DATA","CPT01","{0.02 * row:.2f}","{row}.5","0.01"' for row in range(1, 13)
    ]

    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", "\r\n".join([*lines, ""]))
    )

    assert sheet.grid[1] == (["m", "MPa", "MPa"] if units else ["", "", ""])
    assert [row[1] for row in sheet.grid[2:]] == [f"{row}.5" for row in range(1, 13)]


def test_a_header_with_a_word_for_every_column_is_read_in_order(tmp_path: Path) -> None:
    # A compact header over wide columns: its words do not stand over them.
    lines = ["Depth qc fs u2"]
    lines += [
        f"{0.01 * row:14.2f}{1.0 + row:14.2f}{0.01 * row:14.3f}{-0.002:14.3f}"
        for row in range(1, 12)
    ]

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.txt", "\n".join(lines)))

    assert sheet.grid[0] == ["Depth", "qc", "fs", "u2"]


def test_each_of_several_tests_of_an_ags_file_is_put_in_order_of_depth(
    tmp_path: Path,
) -> None:
    # Two tests whose rows the file sorts by depth as text: 10.00 before 2.00.
    lines = [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPG_TESN","SCPT_DPTH","SCPT_RES","SCPT_FRES","SCPT_PWP2"',
        '"UNIT","","","m","MPa","MPa","MPa"',
        '"TYPE","ID","X","2DP","3DP","4DP","4DP"',
    ]
    depths = sorted((f"{2.0 * row:.2f}" for row in range(1, 9)), key=str)
    assert depths[0] == "10.00"
    for depth in depths:
        for test in ("2", "3"):
            lines.append(f'"DATA","CPT01","{test}","{depth}","{test}.5","0.01","0.001"')

    (sheet,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", "\r\n".join([*lines, ""]))
    )

    in_order = [f"{2.0 * row:.2f}" for row in range(1, 9)]
    assert [row[0] for row in sheet.grid[2:]] == [*in_order, *in_order]
    assert [row[1] for row in sheet.grid[2:]] == ["2.5"] * 8 + ["3.5"] * 8


def _logger_file(rows: int = 12) -> str:
    """Build the text of the logger's own file: every value stands with its name."""
    lines = ["$", "HA=1,HB=3,HC=CPTLOG-2.00,HD=24/09/2014,HG=", "RN=,CA=0,CB=0", "#"]
    lines += [
        f"D={0.02 * row:.3f},QC={1.5 + row:.4f},FS={4.3 + row:.1f},"
        f"U={-1.6 - row:.1f},TA=1.49,B=17,%328544{row:04d}"
        for row in range(rows)
    ]
    # The first row of readings holds more than the others.
    lines[4] += ",NA=7.11,NB=128,NC=265"
    return "\r\n".join([*lines, "15:End of test", ""])


def test_values_written_with_their_names_are_read_as_a_table(tmp_path: Path) -> None:
    # The logger's own file writes a row as D=0.020,QC=2.5000,FS=5.3,U=-2.6,...
    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.cpt", _logger_file()))

    assert sheet.grid[1][:3] == ["HA=1", "HB=3", "HC=CPTLOG-2.00"]
    assert sheet.grid[4] == ["D (m)", "QC (MPa)", "FS (kPa)", "U (kPa)", "TA", "B"]
    assert sheet.grid[5] == ["0.000", "1.5000", "4.3", "-1.6", "1.49", "17"]
    assert sheet.grid[16] == ["0.220", "12.5000", "15.3", "-12.6", "1.49", "17"]
    assert sheet.grid[17] == ["15:End of test"]
    assert sheet.notes == (
        (
            "the rows hold each value with its name (D=0.02): read as a table under "
            "a row of the names"
        ),
    )


def test_a_few_values_written_with_their_names_do_not_make_a_table(
    tmp_path: Path,
) -> None:
    text = "Depth,qc,fs,u2\n" + "".join(
        f"0.{row:02d},1.{row},0.0{row},x={row}\n" for row in range(1, 10)
    )

    (sheet,) = grids.read_sheets(_write(tmp_path / "CPT_1_Raw01.csv", text))

    assert sheet.grid[1] == ["0.01", "1.1", "0.01", "x=1"]
    assert sheet.notes == ()


_DISCLAIMERS = (
    synthetic.DISCLAIMER,
    (
        "Original reference: REC 20. This data is a digitisation of information "
        "hosted on the New Zealand  Geotechnical Database."
    ),
    (
        "This AGS4 data is a digitisation of the information hosted on the New "
        "Zealand Geotechnical Database (NZGD) held in graphical logs and\\or raw "
        "files format, and may not be complete"
    ),
)


@pytest.mark.parametrize("disclaimer", _DISCLAIMERS)
def test_an_ags_file_that_nzgd_made_by_digitising_says_so(
    tmp_path: Path, disclaimer: str
) -> None:
    path = _write(tmp_path / "CPT_1_AGS01.ags", synthetic.cpt_ags(remark=disclaimer))

    (sheet,) = grids.read_sheets(path)

    assert sheet.source == grids.DIGITISED
    assert sheet.grid[0] == ["Depth", "qc", "fs", "u2"]


def test_the_source_of_a_sheet_is_given_for_an_ags_file_only(tmp_path: Path) -> None:
    remark = "Data released under the terms of use of the database"
    (provided,) = grids.read_sheets(
        _write(tmp_path / "CPT_1_AGS01.ags", synthetic.cpt_ags(remark=remark))
    )
    (text,) = grids.read_sheets(
        _write(
            tmp_path / "CPT_1_Raw01.csv",
            synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0)),
        )
    )

    assert (provided.source, text.source) == (grids.FROM_AGS, "")
    assert grids.FROM_AGS == "an AGS file"
    assert grids.DIGITISED == (
        "an AGS file that NZGD made by digitising what it hosts: it may not be "
        "complete, or prepared by the original provider"
    )


def test_each_file_is_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["Depth (m)", "qc (MPa)"])
    sheet.append([0.01, 1.5])
    workbook.save(tmp_path / "CPT_1_Raw01.xlsx")
    _write(
        tmp_path / "CPT_1_Raw02.csv",
        synthetic.trace_csv("qc (MPa)", synthetic.cone_resistances(1.0)),
    )
    _write(tmp_path / "CPT_1_AGS01.ags", synthetic.cpt_ags(remark=synthetic.DISCLAIMER))
    read_bytes = Path.read_bytes

    def read_and_remove(path: Path) -> bytes:
        # A second reading of the file would find it gone.
        data = read_bytes(path)
        path.unlink()
        return data

    monkeypatch.setattr(Path, "read_bytes", read_and_remove)

    (from_the_workbook,) = grids.read_sheets(tmp_path / "CPT_1_Raw01.xlsx")
    (from_the_text,) = grids.read_sheets(tmp_path / "CPT_1_Raw02.csv")
    (from_the_ags_file,) = grids.read_sheets(tmp_path / "CPT_1_AGS01.ags")

    assert from_the_workbook.grid == [["Depth (m)", "qc (MPa)"], [0.01, 1.5]]
    assert from_the_text.grid[0][0] == "Depth (m)"
    assert from_the_ags_file.grid[0] == ["Depth", "qc", "fs", "u2"]
    assert from_the_ags_file.source == grids.DIGITISED
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "details"),
    [
        ("CPT_1_AGS01.ags", "FileNotFoundError: [Errno 2] No such file or directory"),
        ("CPT_1_Raw01.csv", "[Errno 2] No such file or directory"),
    ],
)
def test_a_file_that_cannot_be_opened_is_unreadable(
    tmp_path: Path, name: str, details: str
) -> None:
    path = tmp_path / name

    with pytest.raises(grids.NotReadError) as raised:
        grids.read_sheets(path)

    assert raised.value.category == "unreadable_file"
    assert raised.value.details == f"{details}: '{path}'"


def test_in_a_text_file_of_decimal_commas_only_the_numbers_get_points() -> None:
    # Columns set apart by spaces, numbers with decimal commas: a word with a
    # comma that is not a number keeps its comma.
    lines = [
        "Depth  qc,raw  fs  u2",
        *(f"0,{row:02d}  1,{row}  0,0{row}  0,00{row}" for row in range(1, 10)),
    ]

    grid = grids.text_grid("\n".join(lines).encode())

    assert grid[0] == ["Depth", "qc,raw", "fs", "u2"]
    assert grid[1] == ["0.01", "1.1", "0.01", "0.001"]


def test_of_two_delimiters_that_split_a_file_as_well_the_first_listed_is_taken() -> (
    None
):
    # A semicolon and a bar are as common, and neither gives a row of numbers:
    # the semicolon comes first in the list of delimiters.
    grid = grids.text_grid(b"a;b|c\nd;e|f\n")

    assert grid == [["a", "b|c"], ["d", "e|f"]]
