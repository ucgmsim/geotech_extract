"""What the PDF miner stores of the reports of a borehole's files, and how it writes it.

Each test gives the stage's own :func:`miner.mine_borehole_log` the reports
of some files, as :func:`miner._report_of` makes them from what was read of
each file, in place of reading files, and reads what the stage wrote: the
result of each borehole, the report of the pages and the warnings.
"""

import json
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.borehole import miner, pdf_log, results
from geotech_extract.parameters import BoreholeParameters

RECORD = 9


def _mined(
    name: str,
    tests: Sequence[tuple[float, int] | tuple[float, int, str | None]] = (),
    layers: Sequence[pdf_log.SoilLayer] = (),
    efficiency: float | None = None,
    record: int = RECORD,
    pages: Sequence[pdf_log.PageNote] = (),
    note: str = "",
) -> Any:
    """The report of one file of a record, as the miner makes it from what it read.

    A test is its depth and its blow count, then its refusal as the log
    writes it where it has one.
    """
    reading = pdf_log.LogReading(
        [pdf_log.PdfTest(*test) for test in tests], list(layers), list(pages), note
    )
    return miner._report_of(
        Path("/mirror") / str(record) / name, record, efficiency, reading
    )


def _layer(top: float, *types: str, bottom: float | None = None) -> pdf_log.SoilLayer:
    return pdf_log.SoilLayer(top, frozenset(types), bottom)


class Stored:
    """What the stage wrote of the reports it was given."""

    def __init__(self, folder: Path, caught: list[warnings.WarningMessage]) -> None:
        self.texts = {
            int(path.stem): path.read_text(encoding="utf-8")
            for path in sorted(
                (folder / "results" / "pdf").glob("*.json"),
                key=lambda path: int(path.stem),
            )
        }
        self.results = {record: json.loads(text) for record, text in self.texts.items()}
        pages = folder / "pages.csv"
        # As bytes: the report's lines end as the csv module ends them.
        self.pages = pages.read_bytes().decode("utf-8") if pages.exists() else None
        self.warnings = [str(warning.message) for warning in caught]

    def tests(self, record: int = RECORD) -> list[tuple[Any, ...]]:
        return [
            (test["depth_m"], test["main"], test["reported"])
            for test in self.results[record]["tests"]
        ]

    def layers(self, record: int = RECORD) -> list[tuple[Any, ...]]:
        return [
            (layer["top_depth_m"], layer["bottom_depth_m"], layer["soil_types"])
            for layer in self.results[record]["soil_layers"]
        ]

    def source(self, record: int = RECORD) -> str:
        return self.results[record]["source_file"]

    def efficiency(self, record: int = RECORD) -> float | None:
        return self.results[record]["hammer_efficiency_percent"]


Store = Callable[..., Stored]


@pytest.fixture
def store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    default_parameters: BoreholeParameters,
) -> Store:
    """Run the stage on the reports given, and give what it wrote."""

    def run(*mined: Any, final_depths: dict[int, float] | None = None) -> Stored:
        monkeypatch.setattr(
            miner, "_mine_files", lambda *_args, **_options: list(mined)
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            miner.mine_borehole_log(
                [],
                tmp_path / "results",
                default_parameters,
                final_depths,
                None,
                tmp_path / "pages.csv",
            )
        return Stored(tmp_path, caught)

    return run


def test_the_result_of_a_report_is_written_as_it_was(store: Store) -> None:
    stored = store(
        _mined(
            "Borehole_9_Rep01\u00e9.pdf",
            tests=[(1.5, 12), (3.0, 50, " 50 for 75mm "), (4.5, 7, "")],
            layers=[
                _layer(0.0, "SAND", "CLAY", bottom=1.2),
                _layer(-0.0, "SAND", "CLAY", bottom=1.2),
                _layer(1.2),
                _layer(2.5, "NOT A SOIL TYPE", "GRAVEL"),
            ],
            efficiency=87.5,
        )
    )

    # Every byte: a letter that is not ASCII written as it is, not as an
    # escape (the file's name), the order of the keys, how a number is written, a refusal's
    # words as the log writes them, a word that is no soil type left out, the
    # types of a layer in alphabetical order, a layer without a type kept.
    assert stored.texts[RECORD] == json.dumps(
        {
            "record": 9,
            "kind": "PDF",
            "source_file": "Borehole_9_Rep01\u00e9.pdf",
            "hammer_efficiency_percent": 87.5,
            "measured_gwl_m": None,
            "borehole_diameter_mm": None,
            "casing_diameter_mm": None,
            "tests": [
                {
                    "depth_m": depth,
                    "main": main,
                    "nval": None,
                    "reported": reported,
                    "main_as_written": None,
                    "nval_as_written": None,
                    "reported_as_written": None,
                    "increment_blows": None,
                    "increment_penetrations_mm": None,
                    "main_drive_blows": None,
                    "main_drive_penetration_mm": None,
                    "outcome": None,
                    "energy_ratio_percent": None,
                }
                for depth, main, reported in (
                    (1.5, "12", None),
                    (3.0, "50 for 75mm", "refused"),
                    (4.5, "7", None),
                )
            ],
            "soil_layers": [
                {
                    "top_depth_m": 0.0,
                    "bottom_depth_m": 1.2,
                    "soil_types": ["CLAY", "SAND"],
                },
                {"top_depth_m": 1.2, "bottom_depth_m": None, "soil_types": []},
                {"top_depth_m": 2.5, "bottom_depth_m": None, "soil_types": ["GRAVEL"]},
            ],
            "density_layers": [],
        },
        ensure_ascii=False,
    )


def test_a_report_read_without_refusals_has_none(store: Store) -> None:
    # A test that the log does not say was refused has no refusal.
    stored = store(_mined("log.pdf", tests=[(1.0, 5), (2.0, 6)]))

    assert stored.tests() == [(1.0, "5", None), (2.0, "6", None)]


def test_a_reading_printed_twice_in_a_file_is_one_test_in_its_first_place(
    store: Store,
) -> None:
    stored = store(
        _mined("log.pdf", tests=[(2.0, 25), (1.0, 12), (2.0, 25), (1.0, 13), (1.0, 12)])
    )

    # One blow count at one depth is one test; another count at that depth
    # is another test.
    assert stored.tests() == [(2.0, "25", None), (1.0, "12", None), (1.0, "13", None)]


def test_a_test_printed_twice_takes_the_first_refusal_of_its_printings(
    store: Store,
) -> None:
    stored = store(
        _mined(
            "log.pdf",
            tests=[
                (1.0, 12),
                (2.0, 25, ""),
                (1.0, 12),
                (2.0, 25, "25 for 10mm"),
                (2.0, 25),
                (3.0, 30),
            ],
        )
    )

    # The first printing that writes a refusal at all gives it: an empty one
    # stands for none, however a later printing writes it.
    assert stored.tests() == [
        (1.0, "12", None),
        (2.0, "25", None),
        (3.0, "30", None),
    ]


def test_a_later_printing_that_writes_a_refusal_refuses_the_test(store: Store) -> None:
    stored = store(
        _mined(
            "log.pdf",
            tests=[(1.0, 12), (1.0, 12, "12 for 50mm"), (1.0, 12, "12 for 40mm")],
        )
    )

    assert stored.tests() == [(1.0, "12 for 50mm", "refused")]


def test_a_soil_layer_printed_twice_in_a_file_is_one_layer(store: Store) -> None:
    stored = store(
        _mined(
            "log.pdf",
            layers=[
                _layer(1.0, "SAND", "CLAY"),
                _layer(1.0, "CLAY", "SAND"),
                _layer(1.0, "CLAY", "SAND", bottom=2.0),
                _layer(1.0, "CLAY"),
                _layer(1.05, "CLAY"),
                _layer(1.0, "CLAY"),
            ],
        )
    )

    # A layer is its top, its bottom and its soil types, whatever their order.
    assert stored.layers() == [
        (1.0, None, ["CLAY", "SAND"]),
        (1.0, 2.0, ["CLAY", "SAND"]),
        (1.0, None, ["CLAY"]),
        (1.05, None, ["CLAY"]),
    ]


def test_the_size_of_a_report_is_counted_without_its_repeated_rows(
    store: Store,
) -> None:
    # The first by name has as many readings once its repeats are dropped.
    stored = store(
        _mined("b.pdf", tests=[(1.0, 12), (1.0, 12), (2.0, 25)]),
        _mined("a.pdf", tests=[(1.0, 13), (2.0, 26)]),
    )

    assert stored.source() == "a.pdf"
    assert stored.tests() == [(1.0, "13", None), (2.0, "26", None)]


def test_of_reports_of_as_many_readings_the_one_with_more_layers_is_stored(
    store: Store,
) -> None:
    stored = store(
        _mined("a.pdf", tests=[(1.0, 12)], layers=[_layer(0.5, "SAND")]),
        _mined("b.pdf", tests=[(1.0, 13)], layers=[_layer(0.5, "SAND"), _layer(1.5)]),
    )

    assert stored.source() == "b.pdf"


def test_the_parts_of_a_log_are_joined_in_the_order_of_their_depths(
    store: Store,
) -> None:
    stored = store(
        # The largest part, which gives the other values of the report.
        _mined(
            "Rep02.pdf",
            tests=[(1.0, 12), (2.0, 25), (2.5, 27), (3.0, 30)],
            layers=[_layer(0.5, "SAND"), _layer(2.95, "CLAY")],
            efficiency=72.0,
        ),
        _mined(
            "Rep01.pdf",
            tests=[(3.0, 30, "30 for 100mm"), (4.0, 31)],
            layers=[_layer(2.95, "CLAY"), _layer(3.5, "GRAVEL")],
            efficiency=90.0,
        ),
    )

    # A test and a layer that both parts give are one; the refusal of the
    # second part's printing of the test refuses it.
    assert stored.source() == "Rep01.pdf; Rep02.pdf"
    assert stored.efficiency() == 72.0
    assert stored.tests() == [
        (1.0, "12", None),
        (2.0, "25", None),
        (2.5, "27", None),
        (3.0, "30 for 100mm", "refused"),
        (4.0, "31", None),
    ]
    assert stored.layers() == [
        (0.5, None, ["SAND"]),
        (2.95, None, ["CLAY"]),
        (3.5, None, ["GRAVEL"]),
    ]
    assert stored.warnings == []


def test_a_part_with_only_layers_is_joined_by_the_tops_of_its_layers(
    store: Store,
) -> None:
    stored = store(
        _mined("Rep01.pdf", tests=[(1.0, 12), (2.0, 25)]),
        _mined("Rep02.pdf", layers=[_layer(5.0, "SAND"), _layer(8.0, "CLAY")]),
    )

    assert stored.source() == "Rep01.pdf; Rep02.pdf"
    assert stored.tests() == [(1.0, "12", None), (2.0, "25", None)]
    assert stored.layers() == [(5.0, None, ["SAND"]), (8.0, None, ["CLAY"])]


def test_a_joined_report_takes_the_efficiency_of_its_first_part_by_depth_that_has_one(
    store: Store,
) -> None:
    stored = store(
        _mined("Rep01.pdf", tests=[(4.0, 31), (5.0, 32), (6.0, 33)]),
        _mined("Rep02.pdf", tests=[(8.0, 40)], efficiency=90.0),
        _mined("Rep03.pdf", tests=[(1.0, 12)], efficiency=80.0),
    )

    assert stored.source() == "Rep01.pdf; Rep02.pdf; Rep03.pdf"
    assert stored.efficiency() == 80.0
    assert [depth for depth, _, _ in stored.tests()] == [1.0, 4.0, 5.0, 6.0, 8.0]


def test_a_file_that_gives_only_an_efficiency_gives_it_and_its_name(
    store: Store,
) -> None:
    stored = store(
        _mined("z_log.pdf", tests=[(1.0, 12)]),
        _mined("a_notes.pdf", efficiency=85.0),
        _mined("b_notes.pdf", efficiency=95.0),
    )

    assert stored.source() == "a_notes.pdf; z_log.pdf"
    assert stored.efficiency() == 85.0


def test_a_file_that_gives_nothing_is_not_stored_and_is_in_the_report_of_the_pages(
    store: Store,
) -> None:
    page = pdf_log.PageNote(1, 5, 0.0, 4.0, None, False, 0, 0, 2, None)
    stored = store(
        _mined("log.pdf", tests=[(1.0, 12)], pages=[page], note="the only log"),
        _mined("letter.pdf", note="no page has a depth scale"),
        _mined("other.pdf", record=RECORD + 1, pages=[page], note="none is taken"),
    )

    assert list(stored.results) == [RECORD]
    assert stored.pages == (
        "nzgd_id,file,in_the_report,page,depth_labels,shallowest_label_m,"
        "deepest_label_m,log,taken,spt_results,soil_descriptions,left_out,"
        "below_the_end,note\r\n"
        "9,letter.pdf,False,,,,,,,,,,,no page has a depth scale\r\n"
        "9,log.pdf,True,1,5,0.0,4.0,,False,0,0,2,,the only log\r\n"
        "10,other.pdf,False,1,5,0.0,4.0,,False,0,0,2,,none is taken\r\n"
    )


def test_a_file_left_out_is_counted_where_it_holds_a_row_the_report_does_not(
    store: Store,
) -> None:
    stored = store(
        _mined(
            "a.pdf",
            tests=[(1.0, 12), (2.0, 25), (3.0, 30)],
            layers=[_layer(1.0, "SAND", "CLAY")],
        ),
        # Its layer stands 0.04 m lower: the same layer, read from its place.
        _mined(
            "b.pdf", tests=[(1.0, 12), (2.0, 25)], layers=[_layer(1.04, "CLAY", "SAND")]
        ),
        _mined("c.pdf", tests=[(1.0, 12), (2.0, 25)], layers=[_layer(1.0, "CLAY")]),
        _mined("d.pdf", tests=[(2.0, 26)]),
    )

    assert stored.source() == "a.pdf"
    assert stored.warnings == [
        (
            "record 9: PDF logs of the record that are not stored, though each "
            "holds readings or soil layers that its stored report does not: 2; "
            "the report of the pages, pdf_pages.csv, names its PDF files"
        )
    ]


def test_a_borehole_that_cannot_be_chosen_for_keeps_its_largest_report_as_mined(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(depths: object, other: object) -> bool:
        raise ValueError("depths that cannot be compared")

    monkeypatch.setattr(miner, "_apart", fail)
    stored = store(
        # First among the files, with more layers but fewer tests.
        _mined(
            "a.pdf",
            tests=[(1.0, 12), (2.0, 13)],
            layers=[_layer(0.0, "CLAY"), _layer(1.0, "SAND"), _layer(2.0, "SILT")],
        ),
        # Second, with the most tests (one repeated, kept as mined).
        _mined(
            "b.pdf",
            tests=[(5.0, 30), (5.0, 30), (6.0, 31)],
            layers=[_layer(5.0, "GRAVEL")],
        ),
        _mined("c.pdf", tests=[(1.0, 12)], record=RECORD + 1),
    )

    # The report with the most tests, though it comes second and has the
    # fewest layers, with its repeated rows.
    assert stored.source() == "b.pdf"
    assert stored.tests() == [
        (5.0, "30", None),
        (5.0, "30", None),
        (6.0, "31", None),
    ]
    assert stored.layers() == [(5.0, None, ["GRAVEL"])]
    assert stored.tests(RECORD + 1) == [(1.0, "12", None)]
    assert stored.warnings == [
        (
            "Could not choose among the PDF files of borehole 9; its largest "
            "report is kept: depths that cannot be compared"
        )
    ]


def test_a_part_that_starts_below_the_end_of_the_borehole_is_left_out(
    store: Store,
) -> None:
    mined = (
        _mined("Rep01.pdf", tests=[(1.0, 12), (2.0, 25), (3.0, 30)]),
        _mined("Rep02.pdf", tests=[(4.0, 31), (5.0, 32)]),
    )

    assert store(*mined, final_depths={RECORD: 3.5}).source() == "Rep01.pdf; Rep02.pdf"
    assert store(*mined, final_depths={RECORD: 3.49}).source() == "Rep01.pdf"
    assert store(*mined, final_depths={RECORD: 0.0}).source() == "Rep01.pdf; Rep02.pdf"


def test_the_reports_of_a_record_are_told_from_those_of_another(store: Store) -> None:
    stored = store(
        _mined("a.pdf", tests=[(1.0, 12)], record=12),
        _mined("a.pdf", tests=[(1.0, 13)], record=3),
        _mined("b.pdf", tests=[(1.0, 14), (2.0, 15)], record=12),
    )

    assert [result["record"] for result in stored.results.values()] == [3, 12]
    assert stored.source(3) == "a.pdf"
    assert stored.tests(3) == [(1.0, "13", None)]
    assert stored.source(12) == "b.pdf"


def test_a_test_at_a_depth_of_minus_zero_is_one_with_the_test_at_zero(
    store: Store,
) -> None:
    stored = store(
        _mined(
            "log.pdf",
            tests=[(0.0, 5), (-0.0, 5, "5 for 10mm"), (-0.0, 6)],
        )
    )

    # The test keeps the depth of its first printing and the refusal of the
    # other; a test at -0.0 alone keeps its depth as it was read.
    assert stored.tests() == [(0.0, "5 for 10mm", "refused"), (0.0, "6", None)]
    assert [test["depth_m"] for test in stored.results[RECORD]["tests"]] == [0.0, 0.0]
    assert '"depth_m": 0.0, "main": "5 for 10mm"' in stored.texts[RECORD]
    assert '"depth_m": -0.0, "main": "6"' in stored.texts[RECORD]


def test_tests_printed_twice_without_a_depth_are_one_test_without_a_refusal(
    store: Store,
) -> None:
    nan = float("nan")
    stored = store(
        _mined(
            "log.pdf",
            tests=[(nan, 7, "7 for 20mm"), (nan, 7), (nan, 8), (1.0, 7)],
        )
    )

    # Tests without a depth are one where their counts are; none of them
    # takes a refusal, whatever its printings write.
    assert stored.tests() == [(None, "7", None), (None, "8", None), (1.0, "7", None)]


def test_a_layer_that_two_parts_give_is_one_whether_its_bottom_is_missing_alike(
    store: Store,
) -> None:
    stored = store(
        # Of this part no layer has a bottom; of the other, one has.
        _mined("Rep01.pdf", layers=[_layer(0.0, "SAND"), _layer(5.0, "CLAY")]),
        _mined(
            "Rep02.pdf", layers=[_layer(5.0, "CLAY"), _layer(6.0, "SILT", bottom=7.0)]
        ),
    )

    assert stored.source() == "Rep01.pdf; Rep02.pdf"
    assert stored.layers() == [
        (0.0, None, ["SAND"]),
        (5.0, None, ["CLAY"]),
        (6.0, 7.0, ["SILT"]),
    ]


@pytest.mark.parametrize(
    ("value", "missing"),
    [(None, True), (float("nan"), True), (0.0, False), ("", False), (12, False)],
)
def test_a_value_is_missing_where_it_is_none_or_not_a_number(
    value: object, missing: bool
) -> None:
    assert miner._missing(value) is missing


def test_rows_that_have_one_key_are_kept_once_in_their_first_order() -> None:
    rows = [
        (1.0, "a"),
        (-0.0, "b"),
        (1.0, "c"),
        (0.0, "d"),
        (None, "e"),
        (float("nan"), "f"),
    ]

    kept = miner._each_once(rows, lambda row: (row[0],))

    # Depths equal as numbers are one; a missing depth is one with another.
    assert kept == [(1.0, "a"), (-0.0, "b"), (None, "e")]


def test_a_report_without_its_repeated_rows() -> None:
    report = miner.PdfReport(
        record=RECORD,
        file_name="log.pdf",
        efficiency=None,
        tests=(
            pdf_log.PdfTest(1.0, 12),
            pdf_log.PdfTest(2.0, 25, ""),
            pdf_log.PdfTest(1.0, 12, "12 for 50mm"),
            pdf_log.PdfTest(2.0, 25, "25 for 10mm"),
        ),
        layers=(_layer(1.0, "SAND", "CLAY"), _layer(1.0, "CLAY", "SAND")),
    )

    once = miner._without_repeated_rows(report)

    assert once.tests == (
        pdf_log.PdfTest(1.0, 12, "12 for 50mm"),
        pdf_log.PdfTest(2.0, 25, ""),
    )
    assert once.layers == (_layer(1.0, "SAND", "CLAY"),)
    assert (once.record, once.file_name) == (RECORD, "log.pdf")


def test_the_result_of_a_pdf_report_holds_its_counts_and_refusals() -> None:
    report = miner.PdfReport(
        record=RECORD,
        file_name="a.pdf; b.pdf",
        efficiency=80.0,
        tests=(pdf_log.PdfTest(1.5, 12), pdf_log.PdfTest(3.0, 50, " 50 for 75mm ")),
        layers=(_layer(0.0, "SAND", "NOT A SOIL TYPE", bottom=1.0),),
    )

    result = miner._result_of(report)

    assert (result.record, result.kind, result.source_file) == (
        RECORD,
        "PDF",
        "a.pdf; b.pdf",
    )
    assert result.hammer_efficiency_percent == 80.0
    assert result.tests == (
        results.SptTest(1.5, "12"),
        results.SptTest(3.0, "50 for 75mm", reported=results.REFUSED),
    )
    assert result.soil_layers == (results.SoilLayer(0.0, 1.0, ("SAND",)),)
    assert result.density_layers == ()
