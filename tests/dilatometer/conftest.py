"""What the tests of the dilatometer stage share."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from geotech_extract.velocity import sheets
from tests.dilatometer.synthetic import GridOf
from tests.velocity.synthetic import write_workbook


@pytest.fixture
def grid_of(tmp_path: Path) -> GridOf:
    """Give the cells a workbook reader gives for the rows of one sheet."""

    def read(rows: Sequence[Sequence[object]]) -> list[list[object]]:
        path = write_workbook(tmp_path / "book.xlsx", {"Sheet": rows})
        return sheets.read_grids(path)["Sheet"]

    return read
