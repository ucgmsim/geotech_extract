"""Reading the cells of spreadsheet and text files."""

from pathlib import Path

import pytest

from geotech_extract.files import sheets
from tests.velocity import synthetic


def test_a_workbook_gives_the_cells_of_each_sheet(tmp_path: Path) -> None:
    path = synthetic.write_workbook(
        tmp_path / "book.xlsx",
        {"CPT Data": [["Depth (m)", "qc"], [0.02, 5.5]], "Seismic": synthetic.SEISMIC},
    )

    grids = sheets.read_grids(path)

    assert list(grids) == ["CPT Data", "Seismic"]
    assert grids["CPT Data"] == [["Depth (m)", "qc"], [0.02, 5.5]]
    assert grids["Seismic"][0] == ["Depth (m)", "Vs (m/s)"]
    assert grids["Seismic"][2] == [1.5, 180]


def test_the_format_is_taken_from_the_content_not_the_name(tmp_path: Path) -> None:
    workbook = synthetic.write_workbook(tmp_path / "old.xls", {"S": synthetic.SEISMIC})
    text = synthetic.write_text(tmp_path / "text.xls", synthetic.SEISMIC, "\t")

    assert sheets.read_grids(workbook)["S"][1] == [1, 150]
    assert sheets.read_grids(text) == {
        "": [["Depth (m)", "Vs (m/s)"], ["1", "150"], ["1.5", "180"], ["2", "210"]]
    }


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_a_text_file_is_split_on_its_commonest_delimiter(
    tmp_path: Path, delimiter: str
) -> None:
    rows = [["Site: 4, north", "", ""], ["Depth (m)", "Vs (m/s)", "x"], [1, 150, 2]]
    if delimiter == ",":
        rows[0] = ["Site 4", "", ""]
    path = synthetic.write_text(tmp_path / "data.csv", rows, delimiter)

    grid = sheets.read_grids(path)[""]

    assert grid[1] == ["Depth (m)", "Vs (m/s)", "x"]
    assert grid[2] == ["1", "150", "2"]


def test_quoted_cells_and_other_encodings_are_read(tmp_path: Path) -> None:
    path = tmp_path / "data.txt"
    path.write_bytes(
        '"Depth, m","Vs (m/s)","\xb5 strain"\r\n1,150,3\r\n'.encode("cp1252")
    )

    assert sheets.read_grids(path)[""] == [
        ["Depth, m", "Vs (m/s)", "µ strain"],
        ["1", "150", "3"],
    ]


def test_an_empty_file_has_one_empty_grid(tmp_path: Path) -> None:
    path = tmp_path / "empty.csv"
    path.write_bytes(b"")

    assert sheets.read_grids(path) == {"": []}


def test_a_file_that_cannot_be_opened_as_what_it_is_says_so(tmp_path: Path) -> None:
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"PK\x03\x04 this is not a workbook")
    old_format = tmp_path / "broken.xls"
    old_format.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 nor is this")

    for path in (broken, old_format, tmp_path / "missing.xlsx"):
        with pytest.raises(sheets.UnreadableFileError, match=path.name):
            sheets.read_grids(path)


def test_text_that_cannot_be_split_into_cells_says_so(tmp_path: Path) -> None:
    # One cell longer than the reader of delimited text allows.
    path = tmp_path / "long.txt"
    path.write_text("Depth (m),Vs (m/s)\n1," + "9" * 200_000 + "\n")

    with pytest.raises(sheets.UnreadableFileError, match=r"long\.txt: Error: field"):
        sheets.read_grids(path)


@pytest.mark.parametrize(
    "start",
    [
        b"\x09\x00\x04\x00",
        b"\x09\x02\x06\x00",
        b"\x09\x04\x06\x00",
        b"\x09\x08\x08\x00",
        b"\x09\x08\x10\x00",
    ],
)
def test_a_workbook_stream_without_its_container_is_a_workbook(
    start: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sounding software of the 1990s writes the stream of an old workbook
    # (BIFF2 to BIFF8) bare; the files are named ".xls" and are not text.
    path = tmp_path / "CPT_1_Raw01.xls"
    path.write_bytes(start + b"\x00\x04\x00\x01chater")
    engines = []

    def read_excel(*_args: object, engine: str, **kwargs: object) -> dict:
        engines.append(engine)
        # The reader of old workbooks writes its warnings to the output
        # unless it is given somewhere else to write them.
        options = kwargs["engine_kwargs"]
        assert isinstance(options, dict)
        assert "logfile" in options
        return {}

    monkeypatch.setattr(sheets.pd, "read_excel", read_excel)

    assert sheets.is_workbook(path.read_bytes())
    assert sheets.read_grids(path) == {}
    assert engines == ["xlrd"]


def test_text_that_starts_with_a_tab_is_not_a_workbook() -> None:
    assert not sheets.is_workbook(b"\x09Depth\x09qc\x09fs")


def test_the_text_of_a_file_is_utf_8_else_windows_1252() -> None:
    assert sheets.decoded("﻿Depth µ".encode()) == "Depth µ"
    assert sheets.decoded("Depth µ".encode("cp1252")) == "Depth µ"
    assert sheets.decoded(b"a\x81b") == "a�b"


def test_the_content_given_is_read_and_the_file_is_not(tmp_path: Path) -> None:
    workbook = synthetic.write_workbook(
        tmp_path / "book.xlsx", {"S": synthetic.SEISMIC}
    )
    data = workbook.read_bytes()
    workbook.unlink()

    assert sheets.read_grids(workbook, data)["S"][1] == [1, 150]
    assert sheets.read_grids(tmp_path / "text.csv", b"1;150\n") == {"": [["1", "150"]]}
