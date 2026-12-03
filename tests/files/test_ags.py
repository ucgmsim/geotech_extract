"""The rows, the units and the location column of the groups of an AGS file."""

from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.files import ags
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
    tables, _ = load_ags_tables(path)

    assert ags.units_of_ags_3(path) is None
    rows, units = ags.rows_and_units(tables["LOCA"], "LOCA", None)

    assert rows == [
        {"LOCA_ID": "BH1", "LOCA_FDEP": "12.50"},
        {"LOCA_ID": "BH2", "LOCA_FDEP": "8.00"},
    ]
    assert units == {"LOCA_ID": "", "LOCA_FDEP": "m"}


def test_the_units_of_a_file_of_version_3_are_read_from_the_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "file.ags"
    path.write_text(AGS_3)
    tables, _ = load_ags_tables(path)

    of_ags_3 = ags.units_of_ags_3(path)
    rows, units = ags.rows_and_units(tables["HOLE"], "HOLE", of_ags_3)

    assert of_ags_3 == {"HOLE": ["<UNITS>", "", "m"]}
    assert rows == [{"HOLE_ID": "BH1", "HOLE_TYPE": "CP", "HOLE_FDEP": "12.50"}]
    assert units == {"HOLE_ID": "", "HOLE_TYPE": "", "HOLE_FDEP": "m"}


def test_a_group_with_rows_of_another_kind_is_an_error() -> None:
    frame = pd.DataFrame({"HEADING": ["UNIT", "CONT"], "LOCA_ID": ["", "x"]})

    with pytest.raises(ags.AgsError, match="rows that are not read: CONT"):
        ags.rows_and_units(frame, "LOCA", None)


def test_a_row_of_units_of_version_3_of_another_length_is_an_error() -> None:
    frame = pd.DataFrame({"HEADING": ["DATA"], "HOLE_ID": ["BH1"]})

    with pytest.raises(ags.AgsError, match="row of units of the group HOLE"):
        ags.rows_and_units(frame, "HOLE", {"HOLE": ["<UNITS>", "", "m"]})


def test_a_field_too_long_for_the_reader_of_rows_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "file.ags"
    path.write_text('"**HOLE"\r\n"' + "9" * 200_000 + '"\r\n')

    with pytest.raises(ags.AgsError, match="Error: field"):
        ags.units_of_ags_3(path)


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
