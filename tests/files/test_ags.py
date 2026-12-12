"""The rows, the units and the location column of the groups of an AGS file."""

import csv
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.files import ags, ags_parser
from geotech_extract.files.ags_parser import load_ags_tables

AGS_4 = (
    '"GROUP","LOCA"\r\n'
    '"HEADING","LOCA_ID","LOCA_FDEP"\r\n'
    '"UNIT","","m"\r\n'
    '"TYPE","ID","2DP"\r\n'
    '"DATA"," BH1 ","12.50"\r\n'
    '"DATA","BH2","8.00"\r\n'
)

AGS_3 = (
    '"**HOLE"\r\n'
    '"*HOLE_ID","*HOLE_TYPE","*HOLE_FDEP"\r\n'
    '"<UNITS>","","m"\r\n'
    '"BH1","CP","12.50"\r\n'
)


def test_the_rows_and_units_of_a_group_of_version_4(tmp_path: Path) -> None:
    path = tmp_path / "file.ags"
    path.write_text(AGS_4)
    tables = load_ags_tables(path)

    rows, units = ags.rows_and_units(tables["LOCA"], "LOCA")

    assert rows == [
        {"LOCA_ID": "BH1", "LOCA_FDEP": "12.50"},
        {"LOCA_ID": "BH2", "LOCA_FDEP": "8.00"},
    ]
    assert units == {"LOCA_ID": "", "LOCA_FDEP": "m"}


def test_the_units_of_a_group_of_version_3_stand_under_their_own_headings(
    tmp_path: Path,
) -> None:
    # The mark <UNITS> stands in the place of the unit of the first heading.
    path = tmp_path / "file.ags"
    path.write_text(AGS_3)

    group = load_ags_tables(path)["HOLE"]

    assert group.iloc[0].tolist() == ["UNIT", "", "", "m"]


def test_the_rows_and_units_of_a_group_of_version_3(tmp_path: Path) -> None:
    path = tmp_path / "file.ags"
    path.write_text(AGS_3)
    tables = load_ags_tables(path)

    rows, units = ags.rows_and_units(tables["HOLE"], "HOLE")

    assert rows == [{"HOLE_ID": "BH1", "HOLE_TYPE": "CP", "HOLE_FDEP": "12.50"}]
    assert units == {"HOLE_ID": "", "HOLE_TYPE": "", "HOLE_FDEP": "m"}


def test_a_group_with_rows_of_another_kind_is_an_error() -> None:
    frame = pd.DataFrame({"HEADING": ["UNIT", "CONT"], "LOCA_ID": ["", "x"]})

    with pytest.raises(ags.AgsError, match="rows that are not read: CONT"):
        ags.rows_and_units(frame, "LOCA")


@pytest.mark.parametrize(
    "units", ['"<UNITS>",""', '"<UNITS>","","m",""'], ids=["shorter", "longer"]
)
def test_a_row_of_units_of_version_3_of_another_length_is_an_error(
    tmp_path: Path, units: str
) -> None:
    # As the file writes it: its cells could not be told to their headings.
    path = tmp_path / "file.ags"
    path.write_text(AGS_3.replace('"<UNITS>","","m"', units))
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError,
        match="^the row of units of the group HOLE is not as long as its headings$",
    ):
        ags.rows_and_units(tables["HOLE"], "HOLE")


def test_a_row_of_units_of_version_3_as_long_as_its_headings_ends_as_it_may(
    tmp_path: Path,
) -> None:
    # Its last cells empty, as most such rows of the source are.
    path = tmp_path / "file.ags"
    path.write_text(AGS_3.replace('"<UNITS>","","m"', '"<UNITS>","",""'))
    tables = load_ags_tables(path)

    _rows, units = ags.rows_and_units(tables["HOLE"], "HOLE")

    assert units == {"HOLE_ID": "", "HOLE_TYPE": "", "HOLE_FDEP": ""}


def test_a_group_without_a_row_of_units_has_no_units() -> None:
    frame = pd.DataFrame({"HEADING": ["DATA"], "HOLE_ID": ["BH1"]})

    assert ags.rows_and_units(frame, "HOLE") == ([{"HOLE_ID": "BH1"}], {"HOLE_ID": ""})


def test_a_field_too_long_for_the_reader_of_rows_makes_a_file_of_version_3_unreadable(
    tmp_path: Path,
) -> None:
    path = tmp_path / "file.ags"
    path.write_text('"**HOLE"\r\n"' + "9" * 200_000 + '"\r\n')

    with pytest.raises(csv.Error, match="field larger than field limit"):
        load_ags_tables(path)


@pytest.mark.parametrize(
    "kinds",
    [
        ["UNIT", "TYPE", "DATA", "DATA"],
        ["UNIT", "DATA", "DATA"],
        ["DATA", "TYPE", "DATA"],
        ["DATA", "DATA"],
        ["UNIT", "TYPE", "DATA", "CONT", "DATA"],
    ],
)
def test_the_rows_of_data_of_a_group_are_told_by_what_they_are(
    kinds: list[str],
) -> None:
    cells = [f"cell {place}" for place in range(len(kinds))]
    group = pd.DataFrame({"HEADING": kinds, "LOCA_ID": cells})

    rows = ags.data_rows(group)

    assert rows["LOCA_ID"].tolist() == [
        cell for cell, kind in zip(cells, kinds, strict=True) if kind == "DATA"
    ]
    assert list(rows.columns) == ["HEADING", "LOCA_ID"]


@pytest.mark.parametrize(
    ("columns", "expected"),
    [
        (["HEADING", "LOCA_ID", "HOLE_ID"], "LOCA_ID"),
        (["HEADING", "HOLE_ID", "LOCA_ID"], "LOCA_ID"),
        (["HEADING", "HOLE_ID"], "HOLE_ID"),
        (["HEADING", "SCPT_DPTH"], None),
    ],
)
def test_the_location_column_is_loca_id_else_hole_id(
    columns: list[str], expected: str | None
) -> None:
    assert ags.location_column(pd.DataFrame(columns=pd.Index(columns))) == expected


@pytest.mark.parametrize(
    ("row", "length", "fitted"),
    [
        (["DATA", "a"], 4, ["DATA", "a", "", ""]),
        (["DATA", "a", "b", "c"], 2, ["DATA", "a"]),
        (["DATA", "a"], 2, ["DATA", "a"]),
        ([], 2, ["", ""]),
        (["a"], 0, []),
    ],
)
def test_a_row_of_the_tolerant_reader_is_fitted_to_its_headings(
    row: list[str], length: int, fitted: list[str]
) -> None:
    assert ags_parser._fit(row, length) == fitted


def test_a_group_of_version_3_without_a_row_of_types_is_given_an_empty_one(
    tmp_path: Path,
) -> None:
    # A row shorter than the headings is filled, one longer whose cells
    # beyond them are blank cut, and the group that follows a group without
    # rows is read.
    path = tmp_path / "file.ags"
    path.write_text(
        '"**PROJ"\r\n"*PROJ_ID"\r\n'
        + AGS_3.replace('"BH1","CP","12.50"', '"BH1","CP"\r\n"BH2","CP","9.0"," "')
    )

    tables = load_ags_tables(path)

    assert list(tables) == ["HOLE"]
    assert tables["HOLE"].to_numpy().tolist() == [
        ["UNIT", "", "", "m"],
        ["TYPE", "", "", ""],
        ["DATA", "BH1", "CP", ""],
        ["DATA", "BH2", "CP", "9.0"],
    ]


def test_a_group_without_a_row_of_headings_is_an_error(tmp_path: Path) -> None:
    # A file cut just after the line that names a group: the reader gives
    # the group as a frame without any column. It is an error of the file,
    # not of the code, and the other groups of the file are read.
    path = tmp_path / "file.ags"
    path.write_text(AGS_4 + '\r\n"GROUP","DMTT"\r\n')
    tables = load_ags_tables(path)
    assert list(tables["DMTT"].columns) == []

    with pytest.raises(ags.AgsError, match="^the group DMTT has no row of headings$"):
        ags.rows_and_units(tables["DMTT"], "DMTT")
    assert len(ags.rows_and_units(tables["LOCA"], "LOCA")[0]) == 2


def test_a_group_with_a_heading_written_twice_is_not_read(tmp_path: Path) -> None:
    # The cells of such a group cannot be told to their headings: reading it
    # is an error of its own, and the other groups of the file are read.
    path = tmp_path / "file.ags"
    path.write_text(
        '"**GEOL"\r\n"*HOLE_ID","*GEOL_TOP","*GEOL_REM","*GEOL_REM"\r\n'
        '"<UNITS>","m","",""\r\n"BH1","1.00","a","b"\r\n' + AGS_3
    )
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError, match="^the heading GEOL_REM is written twice in the group GEOL$"
    ):
        ags.rows_and_units(tables["GEOL"], "GEOL")
    assert ags.rows_and_units(tables["HOLE"], "HOLE")[0] == [
        {"HOLE_ID": "BH1", "HOLE_TYPE": "CP", "HOLE_FDEP": "12.50"}
    ]


def test_of_two_headings_written_twice_the_first_is_named(tmp_path: Path) -> None:
    # GEOL_REM and GEOL_TOP are each written twice; GEOL_REM is written again first.
    path = tmp_path / "file.ags"
    path.write_text(
        '"**GEOL"\r\n"*HOLE_ID","*GEOL_REM","*GEOL_TOP","*GEOL_REM","*GEOL_TOP"\r\n'
        '"<UNITS>","","m","","m"\r\n"BH1","a","1.00","b","2.00"\r\n' + AGS_3
    )
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError, match="^the heading GEOL_REM is written twice in the group GEOL$"
    ):
        ags.rows_and_units(tables["GEOL"], "GEOL")


@pytest.mark.parametrize(
    "rows",
    ['"BH1","CP","12.50","x"', '"BH1","CP","12.50"\r\n"<CONT>","","","","x"'],
    ids=["a row of data", "a continuation line"],
)
def test_a_group_with_a_value_beyond_its_headings_is_not_read(
    tmp_path: Path, rows: str
) -> None:
    # A cell too many anywhere in a row would put every later cell under the
    # wrong heading: the group's cells cannot be told to their headings.
    path = tmp_path / "file.ags"
    path.write_text(AGS_3.replace('"BH1","CP","12.50"', rows))
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError, match="^a row of the group HOLE has more cells than its headings$"
    ):
        ags.rows_and_units(tables["HOLE"], "HOLE")


def test_a_group_written_twice_with_the_same_headings_holds_the_rows_of_both(
    tmp_path: Path,
) -> None:
    # The later copy leaves a unit blank over a column it does not fill, as
    # the files of the mirror that write a group twice do: the unit of the
    # copy that holds the values stands.
    second = AGS_3.replace('"<UNITS>","","m"', '"<UNITS>","",""').replace(
        '"BH1","CP","12.50"', '"BH1","",""\r\n"BH1","",""'
    )
    path = tmp_path / "file.ags"
    path.write_text(AGS_3 + second)
    tables = load_ags_tables(path)

    rows, units = ags.rows_and_units(tables["HOLE"], "HOLE")

    assert rows == [
        {"HOLE_ID": "BH1", "HOLE_TYPE": "CP", "HOLE_FDEP": "12.50"},
        {"HOLE_ID": "BH1", "HOLE_TYPE": "", "HOLE_FDEP": ""},
        {"HOLE_ID": "BH1", "HOLE_TYPE": "", "HOLE_FDEP": ""},
    ]
    assert units == {"HOLE_ID": "", "HOLE_TYPE": "", "HOLE_FDEP": "m"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            '"*HOLE_ID","*HOLE_TYPE","*HOLE_FDEP"',
            '"*HOLE_ID","*HOLE_FDEP","*HOLE_TYPE"',
        ),
        ('"<UNITS>","","m"', '"<UNITS>","","ft"'),
    ],
    ids=["other headings", "another unit over a filled column"],
)
def test_a_group_written_twice_otherwise_is_not_read(
    tmp_path: Path, old: str, new: str
) -> None:
    path = tmp_path / "file.ags"
    path.write_text(AGS_3 + AGS_3.replace(old, new))
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError,
        match="^the group HOLE is written twice with other headings or units$",
    ):
        ags.rows_and_units(tables["HOLE"], "HOLE")


def test_a_continuation_line_of_the_later_copy_of_a_group_is_kept(
    tmp_path: Path,
) -> None:
    # The later copy gives a continuation line before any row of data: it is
    # kept, as in a group written once, and the group is then not read.
    second = AGS_3.replace('"BH1","CP","12.50"', '"<CONT>","","x"\r\n"BH2","CP","9.00"')
    path = tmp_path / "file.ags"
    path.write_text(AGS_3 + second)
    tables = load_ags_tables(path)

    assert tables["HOLE"].to_numpy().tolist() == [
        ["UNIT", "", "", "m"],
        ["TYPE", "", "", ""],
        ["DATA", "BH1", "CP", "12.50"],
        ["CONT", "", "", "x"],
        ["DATA", "BH2", "CP", "9.00"],
    ]
    with pytest.raises(
        ags.AgsError, match="^the group HOLE has rows that are not read: CONT$"
    ):
        ags.rows_and_units(tables["HOLE"], "HOLE")


def test_a_row_that_both_copies_of_a_group_write_alike_is_kept_once(
    tmp_path: Path,
) -> None:
    # The later copy repeats the earlier's row and adds one of its own.
    path = tmp_path / "file.ags"
    path.write_text(
        AGS_3
        + AGS_3.replace('"BH1","CP","12.50"', '"BH1","CP","12.50"\r\n"BH2","CP","9.00"')
    )
    tables = load_ags_tables(path)

    rows, _units = ags.rows_and_units(tables["HOLE"], "HOLE")

    assert rows == [
        {"HOLE_ID": "BH1", "HOLE_TYPE": "CP", "HOLE_FDEP": "12.50"},
        {"HOLE_ID": "BH2", "HOLE_TYPE": "CP", "HOLE_FDEP": "9.00"},
    ]


def test_a_group_with_a_row_split_otherwise_at_its_quotes_is_not_read(
    tmp_path: Path,
) -> None:
    # A bare quote in a description: the csv module splits the cell at the
    # comma inside it, the cells so pushed past the headings are blank, and
    # the description would be read cut, the rest under the next heading. As
    # the file writes the row, cells parted by '","', it has no such cell.
    path = tmp_path / "file.ags"
    path.write_text(
        '"**GEOL"\r\n"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC","*GEOL_LEG"\r\n'
        '"<UNITS>","m","m","",""\r\n'
        '"BH1","1.00","2.00","Dense "grey" SAND, with GRAVEL","",""\r\n' + AGS_3
    )
    tables = load_ags_tables(path)

    with pytest.raises(
        ags.AgsError,
        match="^a row of the group GEOL is split otherwise at its commas than at "
        "its quotes$",
    ):
        ags.rows_and_units(tables["GEOL"], "GEOL")
    assert ags.rows_and_units(tables["HOLE"], "HOLE")[0][0]["HOLE_ID"] == "BH1"


@pytest.mark.parametrize(
    ("text", "group", "first_row"),
    [
        (
            (
                '"GROUP","ISPT"\r\n"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"\r\n'
                '"UNIT","","m",""\r\n"TYPE","ID","2DP","X"\r\n'
                '"DATA","BH01",1.50,"12"\r\n'
            ),
            "ISPT",
            {"LOCA_ID": "BH01", "ISPT_TOP": "1.50", "ISPT_NVAL": "12"},
        ),
        (
            (
                '"**ISPT"\r\n"*HOLE_ID","*ISPT_TOP","*ISPT_NVAL","*ISPT_REP"\r\n'
                '"<UNITS>","m","",""\r\n"BH01",1.50,"12","12"\r\n'
            ),
            "ISPT",
            {
                "HOLE_ID": "BH01",
                "ISPT_TOP": "1.50",
                "ISPT_NVAL": "12",
                "ISPT_REP": "12",
            },
        ),
        (
            (
                '"**GEOL"\r\n"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC"\r\n'
                '"<UNITS>","m","m",""\r\n'
                '"BH1","0.00","3.00","Dense SAND (""loose"",""wet"")"\r\n'
            ),
            "GEOL",
            {
                "HOLE_ID": "BH1",
                "GEOL_TOP": "0.00",
                "GEOL_BASE": "3.00",
                "GEOL_DESC": 'Dense SAND ("loose","wet")',
            },
        ),
    ],
    ids=[
        "a number out of quotes, version 4",
        "a number out of quotes, version 3",
        "an escaped quote-comma-quote",
    ],
)
def test_a_row_that_a_strict_csv_reading_takes_is_read(
    tmp_path: Path, text: str, group: str, first_row: dict[str, str]
) -> None:
    # Its split at '","' differs from the csv module's, which reads it rightly:
    # a cell out of quotes, or quotes doubled as the format writes a quote.
    path = tmp_path / "file.ags"
    path.write_text(text)

    rows, _units = ags.rows_and_units(load_ags_tables(path)[group], group)

    assert rows[0] == first_row


def test_a_continuation_line_of_version_3_is_joined_to_the_row_it_continues(
    tmp_path: Path,
) -> None:
    # The mark stands in the place of the first heading, and each cell
    # continues the cell of its heading in the row above, even inside a
    # word; a second continuation line continues the same row.
    path = tmp_path / "file.ags"
    path.write_text(
        '"**GEOL"\r\n'
        '"*HOLE_ID","*GEOL_TOP","*GEOL_DESC","*GEOL_LEG"\r\n'
        '"<UNITS>","m","",""\r\n'
        '"BH1","0.10","Firm brown SIL",""\r\n'
        '"<CONT>","","T with some CONC",""\r\n'
        '"<CONT>","","RETE","101"\r\n'
        '"BH1","1.50","Loose SAND","102"\r\n'
    )

    group = load_ags_tables(path)["GEOL"]

    assert group["HEADING"].tolist() == ["UNIT", "TYPE", "DATA", "DATA"]
    assert group.iloc[2:].to_numpy().tolist() == [
        ["DATA", "BH1", "0.10", "Firm brown SILT with some CONCRETE", "101"],
        ["DATA", "BH1", "1.50", "Loose SAND", "102"],
    ]


def test_a_continuation_line_that_continues_no_row_is_kept_as_it_is(
    tmp_path: Path,
) -> None:
    path = tmp_path / "file.ags"
    path.write_text(
        AGS_3.replace('"<UNITS>","","m"\r\n', '"<UNITS>","","m"\r\n"<CONT>","x"\r\n')
    )

    group = load_ags_tables(path)["HOLE"]

    assert group["HEADING"].tolist() == ["UNIT", "TYPE", "CONT", "DATA"]
    assert group.iloc[3].tolist() == ["DATA", "BH1", "CP", "12.50"]


@pytest.mark.parametrize("content", [AGS_4, AGS_3, AGS_3.replace("12.50", "1\xe9")])
def test_the_tables_of_content_already_read_are_those_of_the_file(
    tmp_path: Path, content: str
) -> None:
    path = tmp_path / "file.ags"
    path.write_bytes(content.encode("latin-1"))

    from_the_file = load_ags_tables(path)
    data = path.read_bytes()
    path.unlink()
    given = load_ags_tables(path, data)

    assert list(given) == list(from_the_file)
    for group, table in from_the_file.items():
        pd.testing.assert_frame_equal(given[group], table)
