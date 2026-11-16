"""The PDF borehole miner on a synthetic one-page log."""

from collections.abc import Callable
from pathlib import Path

import pytest

from geotech_extract.borehole import miner
from tests.borehole import synthetic

RECORD = 9


def test_mining_a_pdf_log_fills_the_database(
    tmp_path: Path, create_database: Callable[[Path], Path]
) -> None:
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf")
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db)

    assert synthetic.rows(db, synthetic.SPT_REPORTS) == [
        (RECORD, RECORD, 72.0, None, None, None, "log.pdf")
    ]
    assert synthetic.rows(db, synthetic.SPT_MEASUREMENTS) == [
        (RECORD, 1.0, 12, None, None),
        (RECORD, 2.0, 25, None, None),
    ]
    assert synthetic.rows(db, synthetic.SOIL_LAYERS) == [
        (RECORD, pytest.approx(1.0), None, "SAND"),
        (RECORD, pytest.approx(3.0), None, "CLAY"),
    ]
    assert synthetic.rows(db, synthetic.DENSITY_LAYERS) == []
