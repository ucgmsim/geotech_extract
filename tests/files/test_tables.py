"""Writing a CSV file of results that holds the rows of many records."""

import ast
import datetime
from pathlib import Path

import numpy as np
import pytest

import geotech_extract
from geotech_extract.files import tables

COLUMNS = ("nzgd_id", "as_it_came", "decimal", "whole", "text", "flag")
ONE = {
    "nzgd_id": 1,
    "as_it_came": 12,
    "decimal": 12,
    "whole": 3.0,
    "text": "01",
    "flag": True,
}
TWO = {
    "nzgd_id": 2,
    "as_it_came": None,
    "decimal": 12.5,
    "whole": None,
    "text": 7,
    "flag": None,
}
THREE = {
    "nzgd_id": 3,
    "as_it_came": 2.5,
    "decimal": "not given",
    "whole": np.int64(4),
    "text": float("nan"),
    "flag": False,
}


def _lines(tmp_path: Path, name: str, rows: list[dict]) -> list[str]:
    path = tmp_path / name / "table.csv"
    tables.write_rows(
        path, rows, COLUMNS, whole_numbers=["whole"], decimals=["decimal"]
    )
    return path.read_text().splitlines()


def test_a_record_s_row_is_written_alone_as_beside_other_rows(tmp_path: Path) -> None:
    together = _lines(tmp_path, "together", [ONE, TWO, THREE])

    for place, row in enumerate([ONE, TWO, THREE], start=1):
        alone = _lines(tmp_path, f"alone_{place}", [row])
        assert alone == [together[0], together[place]]


def test_each_value_is_written_as_it_came_unless_its_column_is_stated(
    tmp_path: Path,
) -> None:
    assert _lines(tmp_path, "rows", [ONE, TWO, THREE]) == [
        "nzgd_id,as_it_came,decimal,whole,text,flag",
        "1,12,12.0,3,01,True",
        "2,,12.5,,7,",
        "3,2.5,not given,4,,False",
    ]


@pytest.mark.parametrize(
    "value",
    [datetime.datetime(2020, 3, 2), np.float32(0.1)],
    ids=["a date", "a float32"],
)
@pytest.mark.parametrize(
    "other",
    [datetime.datetime(2020, 3, 2, 10, 30), "12.50", None, 12.5],
    ids=[
        "beside a date with a time",
        "beside a text",
        "beside nothing",
        "beside a decimal",
    ],
)
def test_a_cell_of_a_column_of_decimals_is_written_alone_as_beside_any_other(
    tmp_path: Path, value: object, other: object
) -> None:
    """pandas never chooses the type of a column of decimals from all its rows."""

    def written(name: str, values: list[object]) -> str:
        path = tmp_path / name / "table.csv"
        rows = [{"nzgd_id": place, "value": each} for place, each in enumerate(values)]
        tables.write_rows(path, rows, ("nzgd_id", "value"), decimals=["value"])
        return path.read_text().splitlines()[1]

    assert written("beside", [value, other]) == written("alone", [value])


def test_a_date_and_a_float32_in_a_column_of_decimals_are_written_as_their_text(
    tmp_path: Path,
) -> None:
    path = tmp_path / "table.csv"
    rows = [
        {"nzgd_id": 1, "value": datetime.datetime(2020, 3, 2)},
        {"nzgd_id": 2, "value": np.float32(0.1)},
    ]

    tables.write_rows(path, rows, ("nzgd_id", "value"), decimals=["value"])

    assert path.read_text().splitlines()[1:] == ["1,2020-03-02 00:00:00", "2,0.1"]


def test_a_file_without_rows_has_its_header(tmp_path: Path) -> None:
    assert _lines(tmp_path, "none", []) == [",".join(COLUMNS)]


def test_a_column_of_whole_numbers_refuses_a_decimal_with_a_part_after_the_point(
    tmp_path: Path,
) -> None:
    with pytest.raises(TypeError):
        _lines(tmp_path, "broken", [ONE | {"whole": 2.5}])


LETS_PANDAS_WRITE = {
    "files/tables.py": "write_rows, which states the type of each column",
    "context/record_index.py": (
        "the record index and the location assignments, over the whole catalog"
    ),
    "summary.py": "the summary of a build, over the whole database",
    "pipeline.py": (
        "an empty file of location assignments, and the rows of chosen records"
        " of the index, each cell the text it had"
    ),
}
"""The files of the package that let pandas write a CSV file, and what they write."""


def test_only_the_files_listed_let_pandas_write_a_csv_file() -> None:
    """pandas would guess each column's type from all its rows.

    A file of many records is written by :func:`tables.write_rows`, or row
    by row with the ``csv`` module, each cell from its own value. A file
    that calls ``to_csv`` and is not in ``LETS_PANDAS_WRITE`` fails here.
    """
    package = Path(geotech_extract.__file__).parent
    found = []
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "to_csv"
            ):
                found.append(path.relative_to(package).as_posix())

    assert sorted(set(found) - set(LETS_PANDAS_WRITE)) == []
    assert sorted(set(LETS_PANDAS_WRITE) - set(found)) == []
