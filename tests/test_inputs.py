"""What a step refuses of the files it is handed, and how it reads them."""

from pathlib import Path

import pytest

from geotech_extract.inputs import (
    InputError,
    columns_of,
    read_as_text,
    refusing_a_damaged_file,
)


def _file(folder: Path, text: str) -> Path:
    path = folder / "stage.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_columns_of_a_file_are_given_in_its_order(tmp_path: Path) -> None:
    path = _file(tmp_path, "b,a,c\n1,2,3\n")
    assert columns_of(path, ["a", "b"], "cpt") == ["b", "a", "c"]


def test_a_file_without_a_column_that_is_read_is_refused(tmp_path: Path) -> None:
    path = _file(tmp_path, "a\n1\n")
    with pytest.raises(
        InputError,
        match=r"stage.csv lacks the columns b, c: .* `gex extract --only cpt` again",
    ):
        read_as_text(path, ["a", "b", "c"], "cpt")


def test_every_cell_is_read_as_the_text_it_holds(tmp_path: Path) -> None:
    path = _file(tmp_path, "nzgd_id,name,value\n7,007,2.30\n8,NA,\n")
    rows = read_as_text(path, ["nzgd_id", "name", "value"], "velocity")
    assert rows.to_dict("records") == [
        {"nzgd_id": "7", "name": "007", "value": "2.30"},
        {"nzgd_id": "8", "name": "NA", "value": ""},
    ]


def test_the_columns_of_whole_numbers_are_written_in_one_way(tmp_path: Path) -> None:
    path = _file(tmp_path, "nzgd_id,row,name\n7.0,3,1.0\n8,,x\n")
    rows = read_as_text(path, ["nzgd_id"], "dilatometer", whole=("nzgd_id", "row"))
    assert rows.to_dict("records") == [
        {"nzgd_id": "7", "row": "3", "name": "1.0"},
        {"nzgd_id": "8", "row": "", "name": "x"},
    ]


def test_a_column_of_whole_numbers_that_holds_no_number_is_refused(
    tmp_path: Path,
) -> None:
    path = _file(tmp_path, "nzgd_id\nseven\n")
    with pytest.raises(ValueError, match="could not convert"):
        read_as_text(path, ["nzgd_id"], "spt", whole=("nzgd_id",))


def test_a_record_number_that_is_not_whole_is_refused(tmp_path: Path) -> None:
    # Not read as record 7.
    path = _file(tmp_path, "nzgd_id\n7\n7.5\n")
    with pytest.raises(ValueError, match="not a whole number: '7.5'"):
        read_as_text(path, ["nzgd_id"], "spt", whole=("nzgd_id",))


@pytest.mark.parametrize(
    "error",
    [
        # Of the disk: a folder in the place of the file, no leave to read it.
        IsADirectoryError(21, "Is a directory"),
        PermissionError(13, "Permission denied"),
        # pyarrow's, with no errno, for a file of traces whose bytes were
        # changed, not cut.
        OSError("Couldn't deserialize thrift"),
        # Of the code: in the reading's own arguments, or after it.
        ValueError("a fault of the code"),
        KeyError("nzgd_id"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_an_error_of_the_disk_or_of_the_code_keeps_its_traceback(
    tmp_path: Path, error: Exception
) -> None:
    """Only the errors of a damaged file become one line. An OSError, a
    ValueError or a KeyError, caught too, would word a full disk or a fault
    of the code as a damaged file, and hide where it happened."""
    with (
        pytest.raises(type(error)) as raised,
        refusing_a_damaged_file(tmp_path / "stage.csv", "Run it again."),
    ):
        raise error

    assert raised.value is error
