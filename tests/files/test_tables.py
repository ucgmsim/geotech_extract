"""Writing a CSV file of results that holds the rows of many records."""

import ast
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


def test_a_file_without_rows_has_its_header(tmp_path: Path) -> None:
    assert _lines(tmp_path, "none", []) == [",".join(COLUMNS)]


def test_a_column_of_whole_numbers_refuses_a_decimal_with_a_part_after_the_point(
    tmp_path: Path,
) -> None:
    with pytest.raises(TypeError):
        _lines(tmp_path, "broken", [ONE | {"whole": 2.5}])


STAGES = ("cpt", "borehole", "velocity", "dilatometer")
"""The packages of the stages of ``gex extract``."""


def test_the_stages_write_their_csv_files_with_write_rows_or_row_by_row() -> None:
    """No stage lets pandas write a CSV file: pandas would guess each column's type.

    A file of many records is written by :func:`tables.write_rows`, or row
    by row with the ``csv`` module, each cell from its own value.
    """
    package = Path(geotech_extract.__file__).parent
    found = []
    for stage in STAGES:
        for path in sorted((package / stage).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "to_csv"
                ):
                    found.append(f"{path.relative_to(package)}:{node.lineno}")

    assert found == []
