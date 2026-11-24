"""The PDF borehole miner on a synthetic one-page log."""

import warnings
from collections.abc import Callable
from pathlib import Path

import pandas as pd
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


def _split_log(tmp_path: Path) -> list[tuple[int, Path]]:
    """Write a log to 3 m and a page of readings at 8 m and 9 m, as two files."""
    return [
        (RECORD, synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep01.pdf")),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep02.pdf", only=synthetic.PDF_DEEPER_PAGE
            ),
        ),
    ]


def test_a_file_that_starts_below_the_end_of_the_borehole_is_not_a_part_of_its_log(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # The index says the borehole ends at 3.5 m: the readings at 8 m and 9 m
    # are from another document, such as a report on the whole site.
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(_split_log(tmp_path), db, default_parameters, {RECORD: 3.5})

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        "Borehole_9_Rep01.pdf"
    ]


@pytest.mark.parametrize("final_depth", [9.0, 8.0, float("nan"), None])
def test_a_part_within_the_depth_of_the_borehole_is_put_in(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
    final_depth: float | None,
) -> None:
    # A final depth half a metre short of the part still allows it, and a
    # borehole without a final depth has its parts put together as before.
    db = create_database(tmp_path / "pdf.db")
    final_depths = {} if final_depth is None else {RECORD: final_depth - 0.5}

    miner.mine_borehole_log(_split_log(tmp_path), db, default_parameters, final_depths)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]


def test_a_joined_log_takes_the_hammer_efficiency_of_the_part_that_gives_it(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        # The larger part, which supplies the report, says nothing of the hammer.
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep01.pdf",
                only=synthetic.PDF_LOG_WITHOUT_HAMMER,
            ),
        ),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Rep02.pdf",
                ((300, 720, "Hammer efficiency 87.5%"),),
                only=synthetic.PDF_DEEPER_PAGE,
            ),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]
    assert efficiency(db) == 87.5


def test_a_page_with_nothing_but_the_hammer_efficiency_gives_it_to_the_log(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Raw01.pdf",
                only=synthetic.PDF_LOG_WITHOUT_HAMMER,
            ),
        ),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "Borehole_9_Raw02.pdf", only=synthetic.PDF_HAMMER_PAGE
            ),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log(files, db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]
    assert synthetic.rows(db, synthetic.SPT_REPORTS) == [
        (
            RECORD,
            RECORD,
            87.5,
            None,
            None,
            None,
            "Borehole_9_Raw01.pdf; Borehole_9_Raw02.pdf",
        )
    ]


def _warnings_about_files_not_stored(
    files: list[tuple[int, Path]], db: Path, parameters: BoreholeParameters
) -> list[str]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        miner.mine_borehole_log(files, db, parameters)
    return [
        str(warning.message)
        for warning in caught
        if "not stored" in str(warning.message)
    ]


def test_a_file_left_out_with_readings_of_its_own_is_named_in_a_warning(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # Another version of the log, or another borehole's: its readings are a
    # quarter of a metre deeper, and it has one more, so it is the one stored.
    other_log = (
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
            synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep02.pdf", only=other_log),
        ),
    ]
    db = create_database(tmp_path / "pdf.db")

    messages = _warnings_about_files_not_stored(files, db, default_parameters)

    assert messages == [
        (
            "PDF file not stored: Borehole_9_Rep01.pdf holds readings or soil "
            "layers that the report of borehole 9, from Borehole_9_Rep02.pdf, "
            "does not"
        )
    ]


def test_a_file_whose_readings_are_all_in_the_report_is_left_out_without_a_warning(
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
    ]
    db = create_database(tmp_path / "pdf.db")

    assert _warnings_about_files_not_stored(files, db, default_parameters) == []


def test_a_copy_of_the_log_is_left_out_without_a_warning(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / name))
        for name in ("Borehole_9_Rep01.pdf", "Borehole_9_Rep02.pdf")
    ]
    db = create_database(tmp_path / "pdf.db")

    assert _warnings_about_files_not_stored(files, db, default_parameters) == []


def test_a_soil_layer_printed_twice_in_a_file_is_stored_once(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", synthetic.PDF_REPEATED_SOIL
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert [row[-1] for row in synthetic.rows(db, synthetic.SOIL_LAYERS)] == [
        "SAND",
        "CLAY",
    ]


def test_a_borehole_whose_reports_cannot_be_compared_keeps_its_largest(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The reports are written only after every file is mined: a fault in
    # choosing among the files of one borehole must not cost the others.
    def fail(depths: object, other: object) -> bool:
        raise ValueError("depths that cannot be compared")

    monkeypatch.setattr(miner, "_apart", fail)
    files = [
        *_split_log(tmp_path),
        (RECORD + 1, synthetic.write_pdf_log(tmp_path / "Borehole_10_Rep01.pdf")),
    ]
    db = create_database(tmp_path / "pdf.db")

    with pytest.warns(UserWarning, match="borehole 9.*its largest report is kept"):
        miner.mine_borehole_log(files, db, default_parameters)

    assert [row[:2] for row in synthetic.rows(db, synthetic.SPT_REPORTS)] == [
        (RECORD, RECORD),
        (RECORD + 1, RECORD + 1),
    ]


def test_two_versions_of_a_log_are_not_put_together(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # The second file gives the same tests half a metre deeper.
    shifted = (
        (72, 720, "Depth (m)"),
        (72, 600, "1.0"),
        (300, 544, "N = 12"),
        (72, 500, "2.0"),
        (300, 444, "N = 25"),
        (72, 400, "3.0"),
        (300, 344, "N = 30"),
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

    assert spt_rows(db) == [(1.5, 12), (2.5, 25), (3.5, 30)]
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


def soil_rows(db: Path) -> list[tuple[float, float | None, str]]:
    return [row[1:] for row in synthetic.rows(db, synthetic.SOIL_LAYERS)]


def test_of_two_logs_in_a_file_the_one_named_for_the_borehole_is_mined(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # A report on a site, filed under each of its boreholes: the old miner
    # stored the readings of every log under each.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "Borehole_9_Rep01.pdf",
        more_texts=synthetic.PDF_BOREHOLE_NAME,
        more_pages=[synthetic.PDF_OTHER_BOREHOLE_PAGE],
    )
    db = create_database(tmp_path / "pdf.db")
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)],
        db,
        default_parameters,
        names={RECORD: "BH2"},
        pages_report_path=report,
    )

    assert spt_rows(db) == [(1.0, 40), (2.0, 41), (3.0, 42)]
    assert [row[-1] for row in soil_rows(db)] == ["CLAY"]
    pages = pd.read_csv(report)
    assert list(pages.columns) == list(miner.PAGES_REPORT_COLUMNS)
    assert pages[
        ["nzgd_id", "file", "in_the_report", "page", "log", "taken"]
    ].values.tolist() == [
        [RECORD, "Borehole_9_Rep01.pdf", True, 1, 1, False],
        [RECORD, "Borehole_9_Rep01.pdf", True, 2, 2, True],
    ]
    assert pages[
        ["depth_labels", "spt_results", "soil_descriptions"]
    ].values.tolist() == [
        [3, 2, 2],
        [3, 3, 1],
    ]
    assert "names the record's borehole" in pages["note"][0]


def test_a_layer_whose_description_gives_its_depths_is_stored_with_both(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", only=synthetic.PDF_LISTED_DESCRIPTIONS
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert soil_rows(db) == [(0.2, 1.6, "SAND"), (1.6, 2.9, "CLAY")]


def test_text_under_the_log_is_not_mined(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # A legend at the foot of the page, far below the last depth label
    # (record 11446: its soil words were stored as layers under the hole).
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        more_texts=[(450, 150, "SAND"), (450, 130, "GRAVEL"), (300, 140, "N = 99")],
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in soil_rows(db)] == ["SAND", "CLAY"]


def test_a_stray_number_among_the_depth_labels_does_not_move_the_depths(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # Record 19625: a "0.0" in the column of the labels. A line fitted
    # through every number of the column put each depth metres off.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", more_texts=[(72, 450, "0.0")]
    )
    db = create_database(tmp_path / "pdf.db")

    miner.mine_borehole_log([(RECORD, pdf_file)], db, default_parameters)

    assert spt_rows(db) == [(1.0, 12), (2.0, 25)]


def test_a_file_that_gives_nothing_is_in_the_report_of_the_pages_and_not_the_database(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # Two different logs and nothing to tell which is the record's.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "Borehole_9_Rep01.pdf",
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
        more_pages=[synthetic.PDF_OTHER_BOREHOLE_PAGE],
    )
    db = create_database(tmp_path / "pdf.db")
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)], db, default_parameters, pages_report_path=report
    )

    assert synthetic.rows(db, synthetic.SPT_REPORTS) == []
    pages = pd.read_csv(report)
    assert pages[
        ["nzgd_id", "in_the_report", "page", "log", "taken"]
    ].values.tolist() == [
        [RECORD, False, 1, 1, False],
        [RECORD, False, 2, 2, False],
    ]
    assert "none is taken" in pages["note"][0]


def test_a_file_without_a_log_is_in_the_report_of_the_pages(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "letter.pdf", only=[(72, 700, "Dear Sir"), (72, 680, "Loose SAND")]
    )
    db = create_database(tmp_path / "pdf.db")
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)], db, default_parameters, pages_report_path=report
    )

    assert synthetic.rows(db, synthetic.SPT_REPORTS) == []
    pages = pd.read_csv(report)
    assert pages[["nzgd_id", "file", "in_the_report"]].values.tolist() == [
        [RECORD, "letter.pdf", False]
    ]
    assert pages["note"][0] == "no page has a depth scale"


def test_a_file_that_cannot_be_read_is_in_the_report_of_the_pages(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    broken = tmp_path / "Borehole_9_Rep01.pdf"
    broken.write_bytes(b"this is not a PDF file")
    db = create_database(tmp_path / "pdf.db")
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, broken)], db, default_parameters, pages_report_path=report
    )

    assert synthetic.rows(db, synthetic.SPT_REPORTS) == []
    pages = pd.read_csv(report)
    assert pages[["nzgd_id", "file", "in_the_report"]].values.tolist() == [
        [RECORD, "Borehole_9_Rep01.pdf", False]
    ]
    assert pages["note"][0].startswith("the file could not be read")
