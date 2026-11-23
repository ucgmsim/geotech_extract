"""The PDF borehole miner on a synthetic one-page log."""

from collections.abc import Callable
from pathlib import Path

import pytest

from geotech_extract.borehole import miner
from geotech_extract.parameters import BoreholeParameters
from tests.borehole import synthetic

RECORD = 9


def test_mining_a_pdf_log_fills_the_database(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf")
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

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
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # A record's log under two names, as NZGD has served it over the years.
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / name))
        for name in ("RC_9_1890.pdf", "BH01.pdf")
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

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
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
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
    miner.mine_borehole_log(files[::-1], db, default_parameters)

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
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", synthetic.PDF_REPEATED_READING
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]


def test_the_other_files_of_a_borehole_are_mined_only_if_the_first_give_nothing(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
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
        default_parameters,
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


def test_a_log_split_over_two_files_is_put_together(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        # The deeper page has the first name.
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep01.pdf", only=synthetic.PDF_DEEPER_PAGE
            ),
        ),
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep02.pdf")),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SOIL_LAYERS)] == [
        "SAND",
        "CLAY",
        "GRAVEL",
    ]
    # The report names every file its rows are from, and takes the hammer
    # efficiency that only the first page gives.
    assert synthetic.rows(db, synthetic.SPT_REPORTS) == [
        (
            RECORD,
            RECORD,
            72.0,
            None,
            None,
            None,
            "Borehole_9_Rep01.pdf; Borehole_9_Rep02.pdf",
        )
    ]


def test_two_versions_of_a_log_are_not_put_together(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # The second file gives the same tests a quarter of a metre deeper.
    shifted = (
        (72, 720, "Depth (m)"),
        (72, 600, "1.25"),
        (300, 600, "N = 12"),
        (72, 500, "2.25"),
        (300, 500, "N = 25"),
        (72, 400, "3.25"),
        (300, 400, "N = 30"),
    )
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep01.pdf")),
        (
            RECORD,
            synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep02.pdf", only=shifted),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == [(1.25, 12), (2.25, 25), (3.25, 30)]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        "Borehole_9_Rep02.pdf"
    ]


def test_a_part_between_two_others_is_put_in_its_place(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Raw01.pdf")),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Raw02.pdf", only=synthetic.PDF_MIDDLE_PAGE
            ),
        ),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Raw03.pdf", only=synthetic.PDF_DEEPER_PAGE
            ),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25), (5.0, 18), (8.0, 31), (9.0, 33)]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        "Borehole_9_Raw01.pdf; Borehole_9_Raw02.pdf; Borehole_9_Raw03.pdf"
    ]


def test_parts_whose_depths_cross_by_a_few_centimetres_are_still_parts() -> None:
    # The depth of a soil layer is read from its place on the page, so the
    # last layer of one page can sit just below the first of the next.
    assert miner._apart((0.14, 6.86), (6.82, 12.25))
    assert miner._apart((6.82, 12.25), (0.14, 6.86))
    assert miner._apart((1.0, 3.0), (3.0, 9.0))
    # Two versions of a log, and a single depth inside another file's range.
    assert not miner._apart((1.25, 13.75), (1.5, 15.5))
    assert not miner._apart((9.9, 9.9), (0.09, 9.92))
    assert not miner._apart((12.0, 12.0), (12.0, 12.0))
    assert not miner._apart((0.23, 1.63), (0.7, 3.7))


def efficiency(db: Path) -> float | None:
    """Return the hammer efficiency of the one report in a database."""
    ((_, _, stored, *_),) = synthetic.rows(db, synthetic.SPT_REPORTS)
    return stored


def test_a_percentage_beside_another_ratio_is_not_the_hammer_efficiency(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # Lower on the page than "Hammer efficiency 72%".
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf", synthetic.PDF_OTHER_RATIO)
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert efficiency(db) == 72.0


def test_an_efficiency_of_a_few_percent_is_not_stored(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_OTHER_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert efficiency(db) is None
    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]


def test_a_ratio_that_is_not_the_hammers_does_not_replace_its_efficiency(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf", synthetic.PDF_AREA_RATIO)
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert efficiency(db) == 72.0


def test_a_percentage_in_a_sentence_about_another_ratio_is_not_stored(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_PORE_PRESSURE_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert efficiency(db) is None


def test_an_energy_ratio_in_a_drilling_note_is_the_hammer_efficiency(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_ENERGY_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert efficiency(db) == 85.4


def test_a_split_log_without_any_spt_reading_is_put_together_too(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # Two pages that give only soil descriptions against depth.
    upper = (
        (72, 720, "Depth (m)"),
        (72, 600, "1.0"),
        (450, 600, "Loose SAND"),
        (72, 500, "2.0"),
        (72, 400, "3.0"),
        (450, 400, "Stiff CLAY"),
    )
    lower = (
        (72, 720, "Depth (m)"),
        (72, 600, "8.0"),
        (450, 600, "Dense GRAVEL"),
        (72, 500, "9.0"),
        (72, 400, "10.0"),
    )
    files = [
        (
            RECORD,
            synthetic.write_pdf_log(tmp_path / "Borehole_9_Raw01.pdf", only=upper),
        ),
        (
            RECORD,
            synthetic.write_pdf_log(tmp_path / "Borehole_9_Raw02.pdf", only=lower),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == []
    assert [row[-1] for row in synthetic.rows(db, synthetic.SOIL_LAYERS)] == [
        "SAND",
        "CLAY",
        "GRAVEL",
    ]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        "Borehole_9_Raw01.pdf; Borehole_9_Raw02.pdf"
    ]


def test_a_borehole_whose_parts_cannot_be_joined_keeps_its_largest_part(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One record that goes wrong must not cost the reports of all the others,
    # which are written only after every file has been mined.
    def fail(*_: object) -> None:
        raise ValueError("no objects to join")

    monkeypatch.setattr(miner, "_joined", fail)
    files = [
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep01.pdf", only=synthetic.PDF_DEEPER_PAGE
            ),
        ),
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep02.pdf")),
        (RECORD + 1, synthetic.write_pdf_log(tmp_path / "Borehole_10_Rep01.pdf")),
    ]
    db = create_database(tmp_path / "pdf.db")

    with pytest.warns(UserWarning, match="borehole 9"):
        miner.mine_borehole_log(files, db, default_parameters)

    assert [
        row[:2] + row[-1:] for row in synthetic.rows(db, synthetic.SPT_REPORTS)
    ] == [
        (RECORD, RECORD, "Borehole_9_Rep02.pdf"),
        (RECORD + 1, RECORD + 1, "Borehole_10_Rep01.pdf"),
    ]
