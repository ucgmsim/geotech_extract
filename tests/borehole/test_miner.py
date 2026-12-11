"""The PDF borehole miner on a synthetic one-page log."""

import os
import warnings
from pathlib import Path

import pandas as pd
import pytest
from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser

from geotech_extract.borehole import miner
from geotech_extract.parameters import BoreholeParameters
from tests.borehole import synthetic

RECORD = 9


def test_mining_a_pdf_log_writes_its_result(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf")
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert synthetic.spt_reports(results_dir, "PDF") == [
        (RECORD, 72.0, None, None, None, "log.pdf")
    ]
    assert synthetic.spt_tests(results_dir, "PDF") == [
        (RECORD, 1.0, 12, None, None),
        (RECORD, 2.0, 25, None, None),
    ]
    assert synthetic.soil_layers(results_dir, "PDF") == [
        (RECORD, pytest.approx(1.0), None, "SAND"),
        (RECORD, pytest.approx(3.0), None, "CLAY"),
    ]
    assert synthetic.density_layers(results_dir, "PDF") == []


def spt_rows(results_dir: Path) -> list[tuple[float, int]]:
    return [(row[1], row[2]) for row in synthetic.spt_tests(results_dir, "PDF")]


def test_two_copies_of_a_log_give_its_readings_once(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A record's log under two names, as NZGD has served it over the years.
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / name))
        for name in ("RC_9_1890.pdf", "BH01.pdf")
    ]
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.soil_layers(results_dir, "PDF")] == [
        "SAND",
        "CLAY",
    ]
    # The report says which file its rows are from: the first by name.
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        "BH01.pdf"
    ]


def test_the_log_with_the_most_readings_gives_a_records_report(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    # Whatever order the files are given in.
    miner.mine_borehole_log(files[::-1], results_dir, default_parameters)

    assert synthetic.spt_tests(results_dir, "PDF") == [
        (RECORD, 1.0, 12, None, None),
        (RECORD, 2.0, 25, None, None),
        (RECORD, 3.0, 30, None, None),
        (RECORD + 1, 1.0, 12, None, None),
        (RECORD + 1, 2.0, 25, None, None),
    ]
    assert [(row[0], row[-1]) for row in synthetic.spt_reports(results_dir, "PDF")] == [
        (RECORD, "Borehole_9_Rep02.pdf"),
        (RECORD + 1, "Borehole_10_Rep01.pdf"),
    ]


def test_of_two_logs_of_one_size_the_first_by_name_counts_its_numbers_as_numbers(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Two logs that NZGD names by the numbers the old site gave its
    # documents; the old site put 58079 before 301833 (record 47834: the
    # logs of BH 1 and BH 2, of a record named for both).
    other_counts = tuple(
        (x, y, text.replace("12", "13").replace("25", "26"))
        for x, y, text in synthetic.PDF_LOG_WITHOUT_HAMMER
    )
    files = [
        (
            RECORD,
            synthetic.write_pdf_log(tmp_path / "RC_9_301833.pdf", only=other_counts),
        ),
        (
            RECORD,
            synthetic.write_pdf_log(
                tmp_path / "RC_9_58079.pdf", only=synthetic.PDF_LOG_WITHOUT_HAMMER
            ),
        ),
    ]
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        "RC_9_58079.pdf"
    ]


def test_a_reading_printed_twice_in_a_log_is_stored_once(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", synthetic.PDF_REPEATED_READING
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]


def test_a_reading_printed_twice_is_refused_if_one_of_its_printings_says_so(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The count at 1.0 m printed again beside the log, with the length its
    # blows were given for.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", ((380, 594, "N = 12 for 50mm"),)
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)], results_dir, default_parameters, workers=1
    )

    assert synthetic.spt_tests(results_dir, "PDF") == [
        (RECORD, 1.0, "12 for 50mm", None, "refused"),
        (RECORD, 2.0, 25, None, None),
    ]


def test_a_log_split_over_two_files_is_put_together(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]
    assert [row[-1] for row in synthetic.soil_layers(results_dir, "PDF")] == [
        "SAND",
        "CLAY",
        "GRAVEL",
    ]
    # The report names every file its rows are from, and takes the hammer
    # efficiency that only the first page gives.
    assert synthetic.spt_reports(results_dir, "PDF") == [
        (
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
    default_parameters: BoreholeParameters,
) -> None:
    # The index says the borehole ends at 3.5 m: the readings at 8 m and 9 m
    # are from another document, such as a report on the whole site.
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(
        _split_log(tmp_path), results_dir, default_parameters, {RECORD: 3.5}
    )

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        "Borehole_9_Rep01.pdf"
    ]


@pytest.mark.parametrize("final_depth", [9.0, 8.0, float("nan"), None])
def test_a_part_within_the_depth_of_the_borehole_is_put_in(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    final_depth: float | None,
) -> None:
    # A final depth half a metre short of the part still allows it, and a
    # borehole without a final depth has its parts put together as before.
    results_dir = tmp_path / "records"
    final_depths = {} if final_depth is None else {RECORD: final_depth - 0.5}

    miner.mine_borehole_log(
        _split_log(tmp_path), results_dir, default_parameters, final_depths
    )

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]


def test_a_joined_log_takes_the_hammer_efficiency_of_the_part_that_gives_it(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]
    assert efficiency(results_dir) == 87.5


def test_a_page_with_nothing_but_the_hammer_efficiency_gives_it_to_the_log(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert synthetic.spt_reports(results_dir, "PDF") == [
        (
            RECORD,
            87.5,
            None,
            None,
            None,
            "Borehole_9_Raw01.pdf; Borehole_9_Raw02.pdf",
        )
    ]


def _warnings_about_files_not_stored(
    files: list[tuple[int, Path]], results_dir: Path, parameters: BoreholeParameters
) -> list[str]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        miner.mine_borehole_log(files, results_dir, parameters)
    return [
        str(warning.message)
        for warning in caught
        if "not stored" in str(warning.message)
    ]


def test_a_file_left_out_with_readings_of_its_own_is_counted_in_a_warning(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    messages = _warnings_about_files_not_stored(files, results_dir, default_parameters)

    # A file's name can hold a person's name, and the warning goes to the
    # screen and the log: it names the record, and counts the files.
    assert messages == [
        (
            "record 9: PDF logs of the record that are not stored, though each "
            "holds readings or soil layers that its stored report does not: 1; "
            "the report of the pages, pdf_pages.csv, names its PDF files"
        )
    ]


def test_a_file_whose_readings_are_all_in_the_report_is_left_out_without_a_warning(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    assert (
        _warnings_about_files_not_stored(files, results_dir, default_parameters) == []
    )


def test_a_copy_of_the_log_is_left_out_without_a_warning(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    files = [
        (RECORD, synthetic.write_pdf_log(tmp_path / name))
        for name in ("Borehole_9_Rep01.pdf", "Borehole_9_Rep02.pdf")
    ]
    results_dir = tmp_path / "records"

    assert (
        _warnings_about_files_not_stored(files, results_dir, default_parameters) == []
    )


def test_a_soil_layer_printed_twice_in_a_file_is_stored_once(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", synthetic.PDF_REPEATED_SOIL
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert [row[-1] for row in synthetic.soil_layers(results_dir, "PDF")] == [
        "SAND",
        "CLAY",
    ]


def test_a_borehole_whose_reports_cannot_be_compared_keeps_its_largest(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    with pytest.warns(UserWarning, match="borehole 9.*its largest report is kept"):
        miner.mine_borehole_log(files, results_dir, default_parameters)

    assert [row[0] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        RECORD,
        RECORD + 1,
    ]


def test_two_versions_of_a_log_are_not_put_together(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.5, 12), (2.5, 25), (3.5, 30)]
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        "Borehole_9_Rep02.pdf"
    ]


def test_a_part_between_two_others_is_put_in_its_place(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == [
        (1.0, 12),
        (2.0, 25),
        (5.0, 18),
        (8.0, 31),
        (9.0, 33),
    ]
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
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


def efficiency(results_dir: Path) -> float | None:
    """Return the hammer efficiency of the one report among the results."""
    ((_, stored, *_),) = synthetic.spt_reports(results_dir, "PDF")
    return stored


def test_a_percentage_beside_another_ratio_is_not_the_hammer_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Lower on the page than "Hammer efficiency 72%".
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf", synthetic.PDF_OTHER_RATIO)
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert efficiency(results_dir) == 72.0


def test_an_efficiency_of_a_few_percent_is_not_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_OTHER_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert efficiency(results_dir) is None
    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]


def test_a_ratio_that_is_not_the_hammers_does_not_replace_its_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf", synthetic.PDF_AREA_RATIO)
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert efficiency(results_dir) == 72.0


def test_a_percentage_in_a_sentence_about_another_ratio_is_not_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_PORE_PRESSURE_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert efficiency(results_dir) is None


def test_an_energy_ratio_in_a_drilling_note_is_the_hammer_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        synthetic.PDF_ENERGY_RATIO,
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert efficiency(results_dir) == 85.4


def test_a_split_log_without_any_spt_reading_is_put_together_too(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    miner.mine_borehole_log(files, results_dir, default_parameters)

    assert spt_rows(results_dir) == []
    assert [row[-1] for row in synthetic.soil_layers(results_dir, "PDF")] == [
        "SAND",
        "CLAY",
        "GRAVEL",
    ]
    assert [row[-1] for row in synthetic.spt_reports(results_dir, "PDF")] == [
        "Borehole_9_Raw01.pdf; Borehole_9_Raw02.pdf"
    ]


def test_a_borehole_whose_parts_cannot_be_joined_keeps_its_largest_part(
    tmp_path: Path,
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
    results_dir = tmp_path / "records"

    with pytest.warns(UserWarning, match="borehole 9"):
        miner.mine_borehole_log(files, results_dir, default_parameters)

    assert [(row[0], row[-1]) for row in synthetic.spt_reports(results_dir, "PDF")] == [
        (RECORD, "Borehole_9_Rep02.pdf"),
        (RECORD + 1, "Borehole_10_Rep01.pdf"),
    ]


def soil_rows(results_dir: Path) -> list[tuple[float, float | None, str]]:
    return [row[1:] for row in synthetic.soil_layers(results_dir, "PDF")]


def test_of_two_logs_in_a_file_the_one_named_for_the_borehole_is_mined(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A report on a site, filed under each of its boreholes: the old miner
    # stored the readings of every log under each.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "Borehole_9_Rep01.pdf",
        more_texts=synthetic.PDF_BOREHOLE_NAME,
        more_pages=[synthetic.PDF_OTHER_BOREHOLE_PAGE],
    )
    results_dir = tmp_path / "records"
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)],
        results_dir,
        default_parameters,
        names={RECORD: "BH2"},
        pages_report_path=report,
    )

    assert spt_rows(results_dir) == [(1.0, 40), (2.0, 41), (3.0, 42)]
    assert [row[-1] for row in soil_rows(results_dir)] == ["CLAY"]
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


def _hammer(figure: str, height: int = 720) -> tuple[tuple[int, int, str], ...]:
    """The line of a page that gives the hammer efficiency."""
    return ((300, height, f"Hammer efficiency {figure}"),)


def _mine_one_file(
    tmp_path: Path, parameters: BoreholeParameters, pages: list, name: str | None
) -> Path:
    """Mine a file of the given pages for the record, named as given; give the results."""
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "report.pdf", only=pages[0], more_pages=pages[1:]
    )
    results_dir = tmp_path / "records"
    miner.mine_borehole_log(
        [(RECORD, pdf_file)],
        results_dir,
        parameters,
        names={} if name is None else {RECORD: name},
    )
    return results_dir


def _efficiencies(results_dir: Path) -> list[float | None]:
    return [row[1] for row in synthetic.spt_reports(results_dir, "PDF")]


_LOG_OF_BH1 = (*synthetic.PDF_LOG_WITHOUT_HAMMER, *synthetic.PDF_BOREHOLE_NAME)
# A page that belongs to no log: a cover or a page of notes.
_COVER = ((72, 720, "Depth (m)"),)


def test_a_log_takes_no_hammer_efficiency_from_another_log_of_its_file(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Records 59139 to 59143, 128009, 237978: the last figure of the file was
    # taken, from whichever page it stood on.
    pages = [
        (*_LOG_OF_BH1, *_hammer("72%")),
        (*synthetic.PDF_OTHER_BOREHOLE_PAGE, *_hammer("64%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, "BH1")

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert _efficiencies(results_dir) == [72.0]


def test_a_log_that_gives_no_efficiency_takes_none_from_another_log(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [(*_LOG_OF_BH1, *_hammer("72%")), synthetic.PDF_OTHER_BOREHOLE_PAGE]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, "BH2")

    assert spt_rows(results_dir) == [(1.0, 40), (2.0, 41), (3.0, 42)]
    assert _efficiencies(results_dir) == [None]


def test_a_log_without_its_own_efficiency_takes_that_of_a_page_of_no_log(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Records 5977 to 6004: a page of the report that belongs to no log
    # gives the figure of the whole job.
    pages = [
        (*_COVER, *_hammer("87.5%")),
        _LOG_OF_BH1,
        (*synthetic.PDF_OTHER_BOREHOLE_PAGE, *_hammer("64%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, "BH1")

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert _efficiencies(results_dir) == [87.5]


def test_a_file_whose_logs_are_all_refused_gives_no_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Records 57589, 132914, 233684: the figure of a log that is not the
    # record's was stored as a report of an efficiency alone. Not even the
    # figure of a cover is taken.
    pages = [
        (*_COVER, *_hammer("87.5%")),
        (*_LOG_OF_BH1, *_hammer("72%")),
        (*synthetic.PDF_OTHER_BOREHOLE_PAGE, *_hammer("64%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert synthetic.spt_reports(results_dir, "PDF") == []


def test_a_logs_own_efficiency_comes_before_that_of_a_later_page_of_no_log(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Record 178442: its log gives 91.0, as its AGS file does; a later page
    # of notes gives 88.0.
    pages = [
        (*synthetic.PDF_LOG_WITHOUT_HAMMER, *_hammer("72%")),
        (*_COVER, *_hammer("88%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [72.0]


def test_a_file_of_one_log_that_gives_no_efficiency_keeps_that_of_its_cover(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [(*_COVER, *_hammer("87.5%")), synthetic.PDF_LOG_WITHOUT_HAMMER]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [87.5]


def test_of_two_figures_on_a_logs_own_pages_the_one_a_page_of_no_log_gives_is_taken(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Records 250740 and 250883: on some pages of their log the figure near
    # the label is misread from a comment beside it; the one a page of no
    # log gives too is the log's, and the AGS file's.
    pages = [
        (*_COVER, *_hammer("72%")),
        (*synthetic.PDF_LOG_WITHOUT_HAMMER, *_hammer("72%")),
        (*synthetic.PDF_DEEPER_PAGE, *_hammer("58%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25), (8.0, 31), (9.0, 33)]
    assert _efficiencies(results_dir) == [72.0]


def test_of_two_figures_on_a_logs_own_pages_and_a_third_on_a_cover_the_covers_is_taken(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [
        (*_COVER, *_hammer("80%")),
        (*synthetic.PDF_LOG_WITHOUT_HAMMER, *_hammer("72%")),
        (*synthetic.PDF_DEEPER_PAGE, *_hammer("58%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [80.0]


def test_of_two_figures_on_a_logs_own_pages_both_on_a_cover_the_last_is_taken(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [
        (*_COVER, *_hammer("72%", 700), *_hammer("58%", 650)),
        (*synthetic.PDF_LOG_WITHOUT_HAMMER, *_hammer("72%")),
        (*synthetic.PDF_DEEPER_PAGE, *_hammer("58%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [58.0]


def test_of_two_figures_on_a_logs_own_pages_and_no_cover_the_last_is_taken(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [
        (*synthetic.PDF_LOG_WITHOUT_HAMMER, *_hammer("72%")),
        (*synthetic.PDF_DEEPER_PAGE, *_hammer("58%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [58.0]


def test_pages_of_no_log_that_disagree_give_a_file_of_several_logs_no_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Record 59145: its log gives none; pages of no log (one of them a page
    # of another borehole's log on which nothing was read) give 50% and 75%,
    # the figures of two hammers.
    pages = [
        _LOG_OF_BH1,
        synthetic.PDF_OTHER_BOREHOLE_PAGE,
        (*_COVER, *_hammer("50%")),
        (*_COVER, *_hammer("75%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, "BH1")

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert _efficiencies(results_dir) == [None]


def test_pages_of_no_log_that_disagree_still_give_a_file_of_one_log_the_last(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pages = [
        synthetic.PDF_LOG_WITHOUT_HAMMER,
        (*_COVER, *_hammer("50%")),
        (*_COVER, *_hammer("75%")),
    ]

    results_dir = _mine_one_file(tmp_path, default_parameters, pages, None)

    assert _efficiencies(results_dir) == [75.0]


def test_a_layer_whose_description_gives_its_depths_is_stored_with_both(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", only=synthetic.PDF_LISTED_DESCRIPTIONS
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert soil_rows(results_dir) == [(0.2, 1.6, "SAND"), (1.6, 2.9, "CLAY")]


def test_text_under_the_log_is_not_mined(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A legend at the foot of the page, far below the last depth label
    # (record 11446: its soil words were stored as layers under the hole).
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf",
        more_texts=[(450, 150, "SAND"), (450, 130, "GRAVEL"), (300, 140, "N = 99")],
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in soil_rows(results_dir)] == ["SAND", "CLAY"]


def test_a_stray_number_among_the_depth_labels_does_not_move_the_depths(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Record 19625: a "0.0" in the column of the labels. A line fitted
    # through every number of the column put each depth metres off.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "log.pdf", more_texts=[(72, 450, "0.0")]
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]


def test_a_file_that_gives_nothing_is_in_the_report_of_the_pages_and_has_no_result(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Two different logs and nothing to tell which is the record's.
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "Borehole_9_Rep01.pdf",
        only=synthetic.PDF_LOG_WITHOUT_HAMMER,
        more_pages=[synthetic.PDF_OTHER_BOREHOLE_PAGE],
    )
    results_dir = tmp_path / "records"
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)], results_dir, default_parameters, pages_report_path=report
    )

    assert synthetic.spt_reports(results_dir, "PDF") == []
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
    default_parameters: BoreholeParameters,
) -> None:
    pdf_file = synthetic.write_pdf_log(
        tmp_path / "letter.pdf", only=[(72, 700, "Dear Sir"), (72, 680, "Loose SAND")]
    )
    results_dir = tmp_path / "records"
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, pdf_file)], results_dir, default_parameters, pages_report_path=report
    )

    assert synthetic.spt_reports(results_dir, "PDF") == []
    pages = pd.read_csv(report)
    assert pages[["nzgd_id", "file", "in_the_report"]].values.tolist() == [
        [RECORD, "letter.pdf", False]
    ]
    assert pages["note"][0] == "no page has a depth scale"


def test_a_log_whose_font_lacks_its_endobj_is_read(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Record 181666: the objects of the fonts end without "endobj". Read on
    # into the next object, a font is lost, every character has no width
    # and no line of text is left on the page.
    pdf_file = synthetic.write_pdf_log(tmp_path / "log.pdf")
    whole = pdf_file.read_bytes()
    font_ends = b"/BaseFont /Helvetica >>\nendobj\n"
    assert whole.count(font_ends) == 1
    # Blanks in place of the word keep every object where the table of
    # cross references says it is.
    pdf_file.write_bytes(
        whole.replace(font_ends, font_ends.replace(b"endobj", b" " * 6))
    )
    results_dir = tmp_path / "records"

    miner.mine_borehole_log([(RECORD, pdf_file)], results_dir, default_parameters)

    assert spt_rows(results_dir) == [(1.0, 12), (2.0, 25)]
    assert [row[-1] for row in synthetic.soil_layers(results_dir, "PDF")] == [
        "SAND",
        "CLAY",
    ]


def _pdf_with_object_headers_in_its_values(path: Path) -> Path:
    """Write a well-formed PDF whose values hold the words of an object's header.

    The words ``12 0 obj`` stand in a literal string, a hex string, a
    comment, an array and the text of the page.
    """
    content = b"BT /F1 12 Tf 72 700 Td (12 0 obj) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R"
            b" /Resources << /Font << /F1 3 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n%bendstream" % (len(content), content),
        (
            b"<< /Title (12 0 obj) /Subject <31322030206f626a>\n"
            b"% 12 0 obj\n"
            b"/Keywords [(the header of an object:) 12 0 obj] >>"
        ),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    cross_reference_offset = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        pdf += b"%010d 00000 n \n" % offset
    trailer = b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\n" % (len(objects) + 1)
    pdf += trailer + b"startxref\n%d\n%%%%EOF\n" % cross_reference_offset
    path.write_bytes(bytes(pdf))
    return path


def _objects_and_text(
    path: Path, parser: type[PDFParser]
) -> tuple[list[str], list[str]]:
    with path.open("rb") as file:
        document = PDFDocument(parser(file))
        objects = [repr(document.getobj(number)) for number in range(1, 7)]
        objects.append(repr(document.info))
        manager = PDFResourceManager()
        device = PDFPageAggregator(manager, laparams=LAParams(detect_vertical=True))
        interpreter = PDFPageInterpreter(manager, device)
        text = []
        for page in PDFPage.create_pages(document):
            interpreter.process_page(page)
            text.extend(
                line.text
                for line in miner.text_lines(miner._blocks(device.get_result()._objs))
            )
    return objects, text


def test_a_well_formed_file_is_parsed_as_pdfminer_parses_it(tmp_path: Path) -> None:
    pdf_file = _pdf_with_object_headers_in_its_values(tmp_path / "log.pdf")

    objects, text = _objects_and_text(pdf_file, miner._ParserOfUnendedObjects)

    assert (objects, text) == _objects_and_text(pdf_file, PDFParser)
    assert "12 0 obj" in "".join(text)
    assert "12 0 obj" in objects[-1]


def test_a_file_that_cannot_be_read_is_in_the_report_of_the_pages(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    broken = tmp_path / "Borehole_9_Rep01.pdf"
    broken.write_bytes(b"this is not a PDF file")
    results_dir = tmp_path / "records"
    report = tmp_path / "pdf_pages.csv"

    miner.mine_borehole_log(
        [(RECORD, broken)], results_dir, default_parameters, pages_report_path=report
    )

    assert synthetic.spt_reports(results_dir, "PDF") == []
    pages = pd.read_csv(report)
    assert pages[["nzgd_id", "file", "in_the_report"]].values.tolist() == [
        [RECORD, "Borehole_9_Rep01.pdf", False]
    ]
    assert pages["note"][0].startswith("the file could not be read")


def test_a_file_that_forbids_reading_its_text_is_named_without_its_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    default_parameters: BoreholeParameters,
) -> None:
    """The note goes into a report that others read: it does not say where
    the files lie on the machine that read them."""
    log = synthetic.write_pdf_log(tmp_path / "Borehole_9_Rep01.pdf")

    class Forbidding(miner.PDFDocument):
        def __init__(self, parser: miner.PDFParser) -> None:
            super().__init__(parser)
            self.is_extractable = False

    monkeypatch.setattr(miner, "PDFDocument", Forbidding)

    with pytest.warns(UserWarning) as warned:
        report = miner.process_borehole_no_exceptions(
            (RECORD, log, None, None),
            default_parameters.hammer_efficiency_bounds_percent,
        )

    assert report.note == (
        "the file could not be read: "
        "Text extraction not allowed in Borehole_9_Rep01.pdf"
    )
    # The line printed names the record and the kind of file, not the file:
    # its name can hold a person's name or an address.
    (printed,) = [str(warning.message) for warning in warned]
    assert printed == (
        f"record {RECORD}: a PDF log could not be read (Text extraction not"
        " allowed in the file); the report of the pages, pdf_pages.csv, names"
        " the file"
    )


@pytest.mark.parametrize(
    "name",
    [
        "Borehole_9_Rep01.pdf",
        'a quote\'s "log".pdf',
        "back\\slash.pdf",
        "a\ttab.pdf",
        os.fsdecode(b"not-utf-8-\xff.pdf"),
    ],
)
def test_an_error_that_gives_the_path_of_the_file_is_noted_with_its_name_only(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    name: str,
) -> None:
    """The system's own errors give the whole path of the file they failed on.

    They write it as Python writes text, with escapes for a quote, a
    backslash, a tab or a byte that is not UTF-8: the line printed gives
    the error's own words without the file, whatever its name.
    """
    missing = tmp_path / name

    with pytest.warns(UserWarning) as warned:
        report = miner.process_borehole_no_exceptions(
            (RECORD, missing, None, None),
            default_parameters.hammer_efficiency_bounds_percent,
        )

    assert report.note.startswith("the file could not be read: ")
    if name == "Borehole_9_Rep01.pdf":
        assert name in report.note
        assert str(tmp_path) not in report.note
    (printed,) = [str(warning.message) for warning in warned]
    assert printed == (
        f"record {RECORD}: a PDF log could not be read (No such file or"
        " directory); the report of the pages, pdf_pages.csv, names the file"
    )
