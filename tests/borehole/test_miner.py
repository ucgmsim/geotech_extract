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


def spt_rows(db: Path) -> list[tuple[float, int]]:
    return [(row[1], row[2]) for row in synthetic.rows(db, synthetic.SPT_MEASUREMENTS)]


def test_two_copies_of_a_log_give_its_readings_once(
    tmp_path: Path, create_database: Callable[[Path], Path]
) -> None:
    # A record's log under two names, as NZGD has served it over the years.
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / name))
        for name in ("RC_9_1890.pdf", "BH01.pdf")
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SOIL_LAYERS)] == [
        "SAND",
        "CLAY",
    ]
    # The report says which file its rows are from: the first by name.
    assert [row[-1] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        "BH01.pdf"
    ]


def test_the_log_with_the_most_readings_gives_a_records_report(
    tmp_path: Path, create_database: Callable[[Path], Path]
) -> None:
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep01.pdf")),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep02.pdf", synthetic.PDF_THIRD_READING
            ),
        ),
        (RECORD + 1, synthetic.write_pdf_log(tmp_path / "Borehole_10_Rep01.pdf")),
    ]
    db = create_database(tmp_path / "pdf.db")

    # Whatever order the files are given in.
    miner.mine_borehole_log(files[::-1], db)

    assert synthetic.rows(db, synthetic.SPT_MEASUREMENTS) == [
        (RECORD, 1.0, 12, None, None),
        (RECORD, 2.0, 25, None, None),
        (RECORD, 3.0, 30, None, None),
        (RECORD + 1, 1.0, 12, None, None),
        (RECORD + 1, 2.0, 25, None, None),
    ]
    assert [
        row[:2] + row[-1:] for row in synthetic.rows(db, synthetic.SPT_REPORTS)
    ] == [
        (RECORD, RECORD, "Borehole_9_Rep02.pdf"),
        (RECORD + 1, RECORD + 1, "Borehole_10_Rep01.pdf"),
    ]


def test_a_reading_printed_twice_in_a_log_is_stored_once(
    tmp_path: Path, create_database: Callable[[Path], Path]
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", synthetic.PDF_REPEATED_READING
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]


def test_the_other_files_of_a_borehole_are_mined_only_if_the_first_give_nothing(
    tmp_path: Path, create_database: Callable[[Path], Path]
) -> None:
    # Record 9: its first-choice file has a page without any reading.
    empty = synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep01.pdf", only=())
    spare_of_9 = synthetic.write_pdf_log(
        tmp_path / "BH9.pdf", synthetic.PDF_THIRD_READING
    )
    # Record 10: its first-choice file has the log, so its spare is left alone.
    log_of_10 = synthetic.write_pdf_log(tmp_path / "Borehole_10_Rep01.pdf")
    spare_of_10 = synthetic.write_pdf_log(
        tmp_path / "BH10.pdf", synthetic.PDF_THIRD_READING
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(
        [(RECORD, empty), (RECORD + 1, log_of_10)],
        db,
        [(RECORD, spare_of_9), (RECORD + 1, spare_of_10)],
    )

    assert [
        row[:2] + row[-1:] for row in synthetic.rows(db, synthetic.SPT_REPORTS)
    ] == [
        (RECORD, RECORD, "BH9.pdf"),
        (RECORD + 1, RECORD + 1, "Borehole_10_Rep01.pdf"),
    ]
    assert [row[:3] for row in synthetic.rows(db, synthetic.SPT_MEASUREMENTS)] == [
        (RECORD, 1.0, 12),
        (RECORD, 2.0, 25),
        (RECORD, 3.0, 30),
        (RECORD + 1, 1.0, 12),
        (RECORD + 1, 2.0, 25),
    ]
