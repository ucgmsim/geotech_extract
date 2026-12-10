"""Reading a borehole log from the text lines of its PDF pages."""

import pytest

from geotech_extract.borehole import increments, pdf_log
from geotech_extract.borehole.pdf_log import TextLine

# A page drawn at 50 points to the metre with the ground at y = 700: the
# label of a depth stands with its middle on that depth.
GROUND_Y = 700.0
POINTS_PER_METRE = 50.0
LINE_HEIGHT = 8.0


def y_of(depth: float) -> float:
    return GROUND_Y - depth * POINTS_PER_METRE


def label(depth: float, x: float = 100.0, text: str | None = None) -> TextLine:
    """A depth label whose middle stands on its depth."""
    y = y_of(depth)
    shown = f"{depth:g}" if text is None else text
    return TextLine(
        x, y - LINE_HEIGHT / 2, x + 5 * len(shown), y + LINE_HEIGHT / 2, shown, 0
    )


def text_at(depth: float, text: str, x: float = 300.0, block: int = 1) -> TextLine:
    """A line of text whose top stands on a depth."""
    y = y_of(depth)
    return TextLine(x, y - LINE_HEIGHT, x + 5 * len(text), y, text, block)


def labels(*depths: float, x: float = 100.0) -> list[TextLine]:
    return [label(depth, x) for depth in depths]


def depth_scale(lines: list[TextLine]) -> pdf_log.DepthScale | None:
    """Find the scale a page has by itself, as the only page of its file without a heading.

    That is the first of the scales it may have if its labels are too many
    or too even to be a chance, else none.
    """
    scale, _ = pdf_log._scale_of_the_page(0, [pdf_log.depth_scales(lines)], [False])
    return scale


def read_page(number: int, lines: list[TextLine]) -> pdf_log.Page:
    """Read a page against the scale it has by itself."""
    return pdf_log._read_against(number, lines, depth_scale(lines))


def test_the_scale_is_the_line_through_the_depth_labels() -> None:
    scale = depth_scale(labels(1, 2, 3, 4, 5))

    assert scale is not None
    assert scale.depth(y_of(2.5)) == pytest.approx(2.5)
    assert (scale.shallowest, scale.deepest, scale.step) == (1.0, 5.0, 1.0)
    assert scale.labels == 5


def test_a_number_that_is_not_on_the_line_of_the_labels_does_not_move_the_scale() -> (
    None
):
    # A stray "0.0" in the column of the labels 11 to 15 (record 19625): a
    # line fitted through all six puts every depth metres off.
    stray = label(12.6, text="0.0")
    scale = depth_scale([stray, *labels(11, 12, 13, 14, 15)])

    assert scale is not None
    assert scale.depth(y_of(13.0)) == pytest.approx(13.0)
    assert scale.labels == 5


def test_numbers_that_lie_on_no_line_give_no_scale() -> None:
    column = [
        label(place, text=shown)
        for place, shown in ((1, "3"), (2, "1"), (3, "7"), (4, "2"))
    ]

    assert depth_scale(column) is None


def test_two_labels_are_too_few_for_a_scale() -> None:
    assert depth_scale(labels(1, 2)) is None


def test_levels_that_fall_down_the_page_are_not_a_depth_scale() -> None:
    # A column of reduced levels beside the log: 4 at the top, 0 at 4 m.
    levels = [label(depth, text=f"{4 - depth:g}") for depth in (0, 1, 2, 3, 4)]

    assert depth_scale(levels) is None


def test_of_two_columns_the_one_with_more_labels_is_the_scale() -> None:
    # Sample numbers 1, 2, 3 every 1.5 m beside the depth labels.
    samples = [
        label(depth, x=200.0, text=str(n)) for n, depth in enumerate((1.5, 3.0, 4.5), 1)
    ]
    scale = depth_scale([*samples, *labels(1, 2, 3, 4, 5)])

    assert scale is not None
    assert scale.depth(y_of(4.5)) == pytest.approx(4.5)


def test_labels_are_read_with_their_unit_and_from_any_column_alignment() -> None:
    # Right-aligned labels: 9.0 and 10.0 share their right edge only.
    column = [
        TextLine(120 - 5 * len(shown), y_of(depth) - 4, 120, y_of(depth) + 4, shown, 0)
        for depth, shown in ((8, "8.0 m"), (9, "9.0 m"), (10, "10.0 m"), (11, "11.0 m"))
    ]
    scale = depth_scale(column)

    assert scale is not None
    assert scale.depth(y_of(10.5)) == pytest.approx(10.5)


def test_right_aligned_labels_of_one_and_two_figures_make_one_scale() -> None:
    # "7", "8" and "9" are narrower than "10": only their right ends line up.
    column = [
        TextLine(120 - 6 * len(shown), y_of(depth) - 4, 120, y_of(depth) + 4, shown, 0)
        for depth, shown in ((7, "7"), (8, "8"), (9, "9"), (10, "10"))
    ]

    scales = pdf_log.depth_scales(column)

    assert [scale.labels for scale in scales] == [4]
    assert scales[0].depth(y_of(8.5)) == pytest.approx(8.5)


def test_of_two_lines_of_labels_that_fit_alike_the_first_from_the_top_is_taken() -> (
    None
):
    # One column: 1, 2 and 3 lie on one line, and 10, 20 and 30 below them
    # on another. Each line holds three values and misses none of them.
    column = [
        TextLine(100, y_of(depth) - 4, 110, y_of(depth) + 4, shown, 0)
        for depth, shown in (
            (1, "1"),
            (2, "2"),
            (3, "3"),
            (4, "10"),
            (5, "20"),
            (6, "30"),
        )
    ]

    scales = pdf_log.depth_scales(column)

    assert [scale.labels for scale in scales] == [3]
    assert scales[0].depth(y_of(2.5)) == pytest.approx(2.5)


def test_a_scale_covers_one_step_beyond_its_labels_and_nothing_above_ground() -> None:
    scale = depth_scale(labels(1, 2, 3, 4, 5))
    assert scale is not None

    assert scale.covers(0.0)
    assert scale.covers(5.9)
    assert not scale.covers(6.5)
    assert not scale.covers(-0.5)

    deeper = depth_scale(labels(11, 12, 13, 14, 15))
    assert deeper is not None
    assert deeper.covers(10.2)
    assert not deeper.covers(9.5)


def page_of(*lines: TextLine, number: int = 1) -> pdf_log.Page:
    return read_page(number, [*labels(1, 2, 3, 4, 5), *lines])


def test_a_test_stands_at_the_top_of_its_text() -> None:
    # The blows, then the count on the line below them: the test is where
    # the first of its lines begins, not where the count is printed.
    page = page_of(
        text_at(1.5, "2/3//3/3/4/4"),
        text_at(1.5 + LINE_HEIGHT / POINTS_PER_METRE, "N=14"),
    )

    assert [(test.blows, test.depth) for test in page.tests] == [
        (14, pytest.approx(1.5))
    ]


def test_lines_above_a_test_that_are_not_its_blows_are_not_its_top() -> None:
    # Another sample's code in the same block of text (record 9502).
    line = LINE_HEIGHT / POINTS_PER_METRE
    page = page_of(
        text_at(3.0 - line, "FC3.0"),
        text_at(3.0, "1/1//1/1/1/1"),
        text_at(3.0 + line, "N=4"),
    )

    assert [(test.blows, test.depth) for test in page.tests] == [
        (4, pytest.approx(3.0))
    ]


def test_each_count_of_a_block_of_text_is_a_test() -> None:
    line = LINE_HEIGHT / POINTS_PER_METRE
    page = page_of(
        text_at(1.5, "N=14"),
        text_at(1.5 + line, "(2,3/3,3,4,4)"),
        text_at(3.0, "N>50"),
        text_at(3.0 + line, "(20,30 for 50mm)"),
    )

    assert [(test.blows, test.depth) for test in page.tests] == [
        (14, pytest.approx(1.5)),
        (50, pytest.approx(3.0)),
    ]


def test_a_depth_given_with_a_test_is_kept_beside_its_place() -> None:
    page = page_of(text_at(1.6, "N = 13 (S) 1.40m"), text_at(3.0, "N = 20 for 450mm"))

    assert [test.stated_depth for test in page.tests] == [1.4, None]


def test_a_soil_layer_stands_at_the_top_of_its_description() -> None:
    line = LINE_HEIGHT / POINTS_PER_METRE
    page = page_of(
        text_at(2.0, "Silty fine to medium SAND with some gravel,", block=7),
        text_at(2.0 + line, "light brown. Medium dense, moist.", block=7),
        text_at(3.5, "Sandy GRAVEL and SILT", block=8),
    )

    assert [(layer.top, sorted(layer.soil_types)) for layer in page.layers] == [
        (pytest.approx(2.0), ["SAND"]),
        (pytest.approx(3.5), ["GRAVEL", "SILT"]),
    ]


def test_text_outside_the_scale_of_its_page_is_left_out() -> None:
    # A legend under the log and a heading above it (record 11446).
    page = page_of(
        text_at(2.0, "Loose SAND", block=7),
        text_at(7.5, "SAND", block=8),
        text_at(8.0, "N = 30", block=9),
        text_at(-1.0, "CLAY", block=10),
    )

    assert [layer.top for layer in page.layers] == [pytest.approx(2.0)]
    assert page.tests == ()
    assert page.left_out == 3


def test_text_a_little_above_the_ground_is_at_the_ground() -> None:
    page = page_of(text_at(-0.04, "TOPSOIL", block=7))

    assert [layer.top for layer in page.layers] == [0.0]


def test_a_page_without_a_scale_gives_nothing() -> None:
    page = read_page(3, [text_at(2.0, "Loose SAND"), text_at(2.0, "N = 12", x=200)])

    assert (page.number, page.scale, page.tests, page.layers) == (3, None, (), ())


def reading(
    top_of_text: float,
    blows: int = 10,
    lines_above: int = 0,
    lines: int = 2,
    stated_depth: float | None = None,
) -> pdf_log.SptReading:
    """A test whose own lines begin at a depth, in a block of text of some lines."""
    line = LINE_HEIGHT / POINTS_PER_METRE
    top_of_block = top_of_text - lines_above * line
    bottom_of_block = top_of_text + lines * line
    return pdf_log.SptReading(
        blows,
        top_of_text,
        top_of_block,
        (top_of_block + bottom_of_block) / 2,
        stated_depth,
    )


def test_tests_are_moved_as_one_onto_the_half_metres_they_stand_beside() -> None:
    # A template that prints each result 0.16 m below the top of its test.
    tests = [reading(depth + 0.16) for depth in (1.5, 3.0, 4.5, 6.0)]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.5, 3.0, 4.5, 6.0])
    assert "half metres" in how


def test_of_two_places_that_fit_alike_the_top_of_the_text_is_taken() -> None:
    # The text of each test begins its block: the top of its text and the
    # top of its block are one, and each puts every test on a half metre.
    tests = [reading(depth) for depth in (1.5, 3.0, 4.5, 6.0)]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.5, 3.0, 4.5, 6.0])
    assert how.startswith("where each test stands by the top of its text,")


def test_text_set_about_the_middle_of_its_test_is_placed_by_its_middle() -> None:
    # Record 4418: a result of three lines begins higher than one of two,
    # and the middles of both stand 0.235 m below the tops of their tests.
    line = LINE_HEIGHT / POINTS_PER_METRE
    tests = [
        reading(depth + 0.235 - lines * line / 2, lines=lines)
        for depth, lines in ((1.5, 3), (3.0, 2), (4.5, 2), (6.0, 3), (7.5, 2))
    ]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.5, 3.0, 4.5, 6.0, 7.5])
    assert "the middle of its block of text" in how


def test_other_text_above_a_test_in_its_block_does_not_move_it() -> None:
    # Record 9502: codes of other samples above the blows of some tests.
    tests = [
        reading(depth - 0.02, lines_above=above)
        for depth, above in ((1.5, 2), (3.0, 2), (4.5, 0), (6.0, 1))
    ]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.5, 3.0, 4.5, 6.0])
    assert "the top of its text" in how


def test_a_block_that_begins_with_its_test_is_placed_by_its_top() -> None:
    # Record 17431: a word between the blows and the count, so that the
    # lines of the test itself seem to begin at the count.
    line = LINE_HEIGHT / POINTS_PER_METRE
    tests = [
        reading(depth - 0.02 + 4 * line, lines_above=4, lines=1)
        for depth in (3.0, 4.5, 6.0, 7.5)
    ]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([3.0, 4.5, 6.0, 7.5])
    assert "the top of its block of text" in how


def test_a_test_between_the_regular_depths_is_moved_with_the_others() -> None:
    tests = [reading(depth + 0.16) for depth in (1.5, 3.0, 4.5, 5.2, 6.0)]

    depths, _how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.5, 3.0, 4.5, 5.2, 6.0])


def test_depths_that_a_log_prints_beside_its_tests_are_taken() -> None:
    tests = [
        reading(1.61, stated_depth=1.4),
        reading(3.13, stated_depth=2.92),
        reading(4.65),
    ]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.4, 2.92, 4.45])
    assert "prints" in how


def test_a_printed_figure_far_from_where_a_test_stands_is_not_its_depth() -> None:
    # "N = 50 for 0.2m" at 10 m: a penetration, not a depth.
    tests = [reading(depth + 0.1) for depth in (7.5, 9.0)]
    tests.append(reading(10.6, stated_depth=0.2))

    depths, _how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([7.5, 9.0, 10.5])


def test_tests_on_no_regular_depths_are_placed_as_read_off_the_page() -> None:
    tests = [reading(depth) for depth in (1.42, 2.63, 4.07, 5.96, 7.31)]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.4, 2.65, 4.05, 5.95, 7.3])
    assert "as read off the page" in how


def test_two_tests_are_too_few_to_move() -> None:
    depths, how = pdf_log.depths_of_tests([reading(1.66), reading(3.16)])

    assert depths == pytest.approx([1.65, 3.15])
    assert "as read off the page" in how


def test_a_log_without_tests_has_no_depths() -> None:
    assert pdf_log.depths_of_tests([]) == ([], "")


def block_of(depth: float, *texts: str, block: int = 1) -> list[TextLine]:
    """Lines of one block of text, the first beginning at a depth."""
    line = LINE_HEIGHT / POINTS_PER_METRE
    return [
        text_at(depth + place * line, text, block=block)
        for place, text in enumerate(texts)
    ]


def test_a_word_between_the_blows_and_the_count_is_part_of_the_test() -> None:
    # Record 17913: a test with a solid cone.
    page = page_of(
        *block_of(3.0, "1/0/0/0/0/0//", "0/0/0/1/1/1/", "1/2/2/2/3/3", "SOLID", "N=16")
    )

    assert [(test.blows, test.depth) for test in page.tests] == [
        (16, pytest.approx(3.0))
    ]


def test_a_depth_on_another_line_of_a_test_is_its_stated_depth() -> None:
    # Record 14338.
    page = page_of(
        *block_of(
            0.9,
            "SPT N = 15",
            "Depth: 1.00m",
            "Type: Raymond Split Spoon",
            "2, 2 / 4, 3, 4, 4",
            "450mm penetration",
            "SPT N = 6",
            "Depth: 2.00m",
            "1, 1 / 2, 2, 1, 1",
        )
    )

    assert [(test.blows, test.stated_depth) for test in page.tests] == [
        (15, 1.0),
        (6, 2.0),
    ]


@pytest.mark.parametrize(
    ("texts", "stated"),
    [
        (("SPT: 1.5 m", "2,3/4,5,6,7", "N=22"), 1.5),
        (("SPT at 1.5m: 2//3/4/5/6", "N=18"), 1.5),
        (("Solid SPT @3m", "N=18"), 3.0),
        (("1.5m: N=50 for 20mm",), 1.5),
        (("At 1.5 m SPT N = 12",), 1.5),
        (("@1.5m", "2,3/4,5,6,7", "N=22"), 1.5),
    ],
)
def test_the_forms_in_which_a_log_prints_the_depth_of_a_test(
    texts: tuple[str, ...], stated: float
) -> None:
    page = page_of(*block_of(1.6, *texts))

    assert [test.stated_depth for test in page.tests] == [stated]


@pytest.mark.parametrize(
    "texts",
    [
        ("FC@1.4m", "2/2//4/5/4/4", "N=17"),
        ("2/2//4/5/4/4", "N=17", "ATP@1.8m"),
        ("N=17", "SAMPLE: 1.5m,"),
        ("N=17", "0.3m of recovery"),
    ],
)
def test_the_depth_of_another_sample_is_not_the_depth_of_a_test(
    texts: tuple[str, ...],
) -> None:
    page = page_of(*block_of(1.6, *texts))

    assert [test.stated_depth for test in page.tests] == [None]


def test_two_tests_of_one_block_are_not_put_at_one_depth() -> None:
    # Record 14338's layout without its printed depths: the middle of the
    # block would put both tests on one half metre.
    tests = [
        pdf_log.SptReading(10, depth - 0.15, top - 0.15, top + 0.35, None)
        for top, depth in ((1.0, 1.0), (1.0, 2.0), (3.0, 3.0), (3.0, 4.0))
    ]

    depths, _how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.0, 2.0, 3.0, 4.0])


def log_page(first: int, last: int, *lines: TextLine) -> list[TextLine]:
    """The lines of a page of a log that shows the depths from one label to another."""
    return [*labels(*range(first, last + 1)), *lines]


def soil(depth: float, text: str = "Loose SAND") -> TextLine:
    return text_at(depth, text, block=int(depth * 100) + 50)


def count(depth: float, blows: int) -> TextLine:
    return text_at(depth, f"N = {blows}", x=200.0, block=int(depth * 100) + 5000)


def depths_and_blows(read: pdf_log.LogReading) -> list[tuple[float, int]]:
    """The depth and the blow count of each test of a reading, in its order."""
    return [(test.depth, test.blows) for test in read.tests]


def test_pages_whose_depths_go_on_are_one_log() -> None:
    read = pdf_log.read_log(
        [
            log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
            log_page(6, 10, soil(7.0, "Dense GRAVEL"), count(6.0, 14), count(7.5, 15)),
        ]
    )

    assert depths_and_blows(read) == [
        (1.5, 11),
        (3.0, 12),
        (4.5, 13),
        (6.0, 14),
        (7.5, 15),
    ]
    assert [(layer.top, sorted(layer.soil_types)) for layer in read.layers] == [
        (pytest.approx(2.0), ["SAND"]),
        (pytest.approx(7.0), ["GRAVEL"]),
    ]
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, True),
        (2, 1, True),
    ]


def test_pages_whose_depths_start_again_are_another_log() -> None:
    # Record 8785: a report that holds the logs of several boreholes; the
    # record's borehole ends at 5 m, and the report's second log is deeper.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(1, 5, soil(1.0, "Soft CLAY"), count(1.5, 21), count(3.0, 22)),
        log_page(6, 10, soil(8.0, "Stiff CLAY"), count(6.0, 23), count(9.0, 24)),
    ]

    read = pdf_log.read_log(pages, final_depth=5.0)

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12), (4.5, 13)]
    assert [sorted(layer.soil_types) for layer in read.layers] == [["SAND"]]
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, True),
        (2, 2, False),
        (3, 2, False),
    ]
    assert "2 logs" in read.note


def test_a_page_that_shows_the_depths_of_the_page_before_again_goes_on_with_its_log() -> (
    None
):
    # The second sheet of a stretch of depths: the third page shows the
    # depths of the second again, with other tests and descriptions, and
    # the log goes on below them.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(6, 10, soil(6.5, "Dense GRAVEL"), count(6.0, 14), count(7.5, 15)),
        log_page(6, 10, soil(9.2, "Stiff CLAY"), count(9.0, 16)),
        log_page(11, 15, soil(11.0, "Soft SILT"), count(10.5, 17), count(12.0, 18)),
    ]

    read = pdf_log.read_log(pages, final_depth=15.0)

    assert depths_and_blows(read) == [
        (1.5, 11),
        (3.0, 12),
        (4.5, 13),
        (6.0, 14),
        (7.5, 15),
        (9.0, 16),
        (10.5, 17),
        (12.0, 18),
    ]
    assert [(page.log, page.taken) for page in read.pages] == [(1, True)] * 4


def test_a_copy_of_the_last_page_of_a_log_is_another_log() -> None:
    # A copy of the second page after it: the same tests at its depths.
    second = log_page(6, 10, soil(6.5, "Dense GRAVEL"), count(6.0, 14), count(7.5, 15))
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        second,
        second,
    ]

    read = pdf_log.read_log(pages, final_depth=10.0)

    assert [page.log for page in read.pages] == [1, 1, 2]


def test_a_page_of_the_depths_of_a_log_of_one_page_is_another_log() -> None:
    # Two boreholes of one page each, over the same depths.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12)),
        log_page(1, 5, soil(1.0, "Soft CLAY"), count(1.5, 21), count(4.5, 23)),
    ]

    read = pdf_log.read_log(pages, final_depth=5.0)

    assert [page.log for page in read.pages] == [1, 2]


@pytest.mark.parametrize(
    "between",
    [
        # The first page of another log, with its scale and no row read.
        [log_page(1, 5)],
        # A page without a scale.
        [[text_at(2.0, "Notes", block=900)]],
    ],
)
def test_only_the_next_page_shows_the_depths_of_a_page_again(
    between: list[list[TextLine]],
) -> None:
    # Borehole A on pages 1 and 2; after another page, a page of the depths
    # of page 2 again: the second sheet of another log.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(6, 10, soil(6.5, "Dense GRAVEL"), count(6.0, 14), count(7.5, 15)),
        *between,
        log_page(6, 10, soil(7.2, "Stiff CLAY"), count(6.5, 31), count(8.0, 32)),
    ]

    read = pdf_log.read_log(pages, final_depth=10.0)

    assert [page.log for page in read.pages if page.log is not None] == [1, 1, 2]


def test_a_page_of_the_same_depths_whose_rows_stand_among_the_last_pages_is_another_log() -> (
    None
):
    # The next page shows the depths of page 2 again, and its tests stand
    # among page 2's: another series, not the rest of the stretch.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(6, 10, soil(6.5, "Dense GRAVEL"), count(6.0, 14), count(7.5, 15)),
        log_page(6, 10, soil(9.2, "Stiff CLAY"), count(6.5, 31), count(9.0, 32)),
    ]

    read = pdf_log.read_log(pages, final_depth=10.0)

    assert [page.log for page in read.pages] == [1, 1, 2]


def test_of_several_logs_the_one_that_names_the_record_is_taken() -> None:
    name = text_at(-2.0, "BH No: EXA-MPL02-BH002", block=900)
    other = text_at(-2.0, "BH No: EXA-MPL02-BH0021", block=900)
    pages = [
        log_page(1, 5, other, soil(2.0), count(1.5, 11), count(3.0, 12)),
        log_page(1, 5, name, soil(1.0, "Soft CLAY"), count(1.5, 21)),
    ]

    read = pdf_log.read_log(pages, name="EXA-MPL02-BH002", final_depth=5.0)

    assert depths_and_blows(read) == [(1.5, 21)]
    assert "names the record" in read.note


def test_of_several_logs_that_fit_the_largest_is_taken() -> None:
    # Two versions of one log in a file: neither is told apart by a name
    # or by the depth of the borehole.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11)),
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12)),
    ]

    read = pdf_log.read_log(pages, name="BH7", final_depth=5.0)

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12)]
    assert "the largest" in read.note


def test_a_page_that_gives_nothing_does_not_part_a_log() -> None:
    # A plot with a depth axis of its own between the pages of a log.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11)),
        log_page(1, 9),
        log_page(6, 10, count(6.0, 14)),
    ]

    read = pdf_log.read_log(pages)

    assert depths_and_blows(read) == [(1.5, 11), (6.0, 14)]
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, True),
        (2, None, False),
        (3, 1, True),
    ]


def test_a_file_without_a_log_gives_nothing() -> None:
    read = pdf_log.read_log([[text_at(2.0, "Loose SAND")]])

    assert (read.tests, read.layers) == ([], [])
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, None, False)
    ]


def test_descriptions_that_begin_with_their_depths_are_placed_by_them() -> None:
    # Record 37190: the descriptions are a list beside the log, each with
    # the depths of its layer, and do not stand at those depths on the page.
    page = page_of(
        *block_of(
            1.8,
            "0.65m - 0.90m Sandy GRAVEL; light greyish",
            "brown. Dry.",
            "0.90m - 1.15m Grades to sandy SILT; dark brown.",
            "1.15m - 1.30m CORE LOSS.",
            "3.75m - 6.20m Grades to interbedded SAND and GRAVEL; grey.",
            block=7,
        )
    )

    assert [
        (layer.top, layer.bottom, sorted(layer.soil_types)) for layer in page.layers
    ] == [
        (0.65, 0.9, ["GRAVEL"]),
        (0.9, 1.15, ["SILT"]),
        (3.75, 6.2, ["GRAVEL", "SAND"]),
    ]


def test_a_note_with_a_depth_inside_a_description_does_not_part_it() -> None:
    # Record 4167: notes at their depths after the description of a layer.
    page = page_of(
        *block_of(
            2.0,
            "Fine SAND with trace silt, grey, dense.",
            "2.9m- organic fragments.",
            "3.0 to 3.45m- no recovery.",
            block=7,
        )
    )

    assert [
        (layer.top, layer.bottom, sorted(layer.soil_types)) for layer in page.layers
    ] == [(pytest.approx(2.0), None, ["SAND"])]


def test_a_listed_description_outside_the_scale_of_its_page_is_left_out() -> None:
    page = page_of(
        *block_of(1.8, "0.65m - 0.90m Sandy GRAVEL", "12.5m - 13.0m SAND", block=7)
    )

    assert [layer.top for layer in page.layers] == [0.65]
    assert page.left_out == 1


def test_of_several_logs_that_cannot_be_told_apart_none_is_taken() -> None:
    # A report on a site, filed under a record whose name is on no page and
    # whose depth is not known: the largest log may be another borehole's.
    pages = [
        log_page(1, 5, soil(2.0), count(1.5, 11), count(3.0, 12)),
        log_page(
            1, 5, soil(1.0, "Soft CLAY"), count(1.5, 21), count(3.0, 22), count(4.5, 23)
        ),
    ]

    read = pdf_log.read_log(pages, name="BH7")

    assert (read.tests, read.layers) == ([], [])
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, False),
        (2, 2, False),
    ]
    assert "none is taken" in read.note


def test_a_name_is_known_with_other_zeros_and_other_marks_between_its_parts() -> None:
    # Record 5738 is "10347-BH-03" in the index and "10347-BH-3" on its log.
    def names(text: str, name: str) -> bool:
        return pdf_log._names_the_record([text_at(1.0, text)], name)

    assert names("10347-BH-3", "10347-BH-03")
    assert names("Borehole: BH 03", "BH3")
    assert names("BH-3", "BH03")
    assert not names("10347-BH-30", "10347-BH-03")
    assert not names("10347-BH-13", "10347-BH-03")
    assert not names("ABH-3", "BH03")


def numbers_at(*placed: tuple[float, str], x: float = 100.0) -> list[TextLine]:
    """Numbers in one column, each with its middle at a depth of the test page."""
    return [label(depth, x, text=shown) for depth, shown in placed]


def test_a_few_numbers_that_chance_to_lie_on_a_line_are_not_a_scale() -> None:
    # Record 5738, page 4: a table of samples with their depths (10.00,
    # 17.90, 20.90) and soils; three of the depths chance to lie on a line.
    table = [
        *numbers_at((1.0, "10.00"), (2.58, "17.90"), (3.18, "20.90")),
        text_at(1.0, "Fine-medium SAND", block=7),
        text_at(3.18, "SILT", block=8),
    ]

    read = pdf_log.read_log([table])

    assert (read.tests, read.layers) == ([], [])
    assert read.note.startswith("no page has a depth scale")


def test_a_few_labels_at_even_steps_are_a_scale() -> None:
    # A shallow log of one page.
    page = [*labels(0.5, 1.0, 1.5), soil(1.0), count(1.0, 9)]

    read = pdf_log.read_log([page])

    assert depths_and_blows(read) == [(1.0, 9)]


def test_the_last_page_of_a_log_may_have_a_few_uneven_labels() -> None:
    # Records 11408 and 11516: the labels of the last page are the depths
    # of its layers, at the scale of the page before.
    last = [
        *numbers_at((10.0 - 9.5, "10.0"), (12.2 - 9.5, "12.2"), (15.15 - 9.5, "15.15")),
        text_at(11.0 - 9.5, "N = 30", x=200.0, block=5),
    ]
    first = log_page(1, 9, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13))

    read = pdf_log.read_log([first, last])

    assert read.tests[-1].blows == 30
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, True),
        (2, 1, True),
    ]


@pytest.mark.parametrize(
    ("text", "blows"),
    [
        ("N = 42", 42),
        ("N>50", 50),
        ("Nc = 17", 17),
        ("S = 9", 9),
        ("2/3/3/n = 6", 6),
        ("Northing=42", None),
        ("min = 5", None),
        ("Su = 45 kPa", None),
    ],
)
def test_the_forms_of_a_blow_count(text: str, blows: int | None) -> None:
    # Record 20278 prints its counts with a small letter: "2/3/3/n = 6".
    assert pdf_log.blow_count(text) == blows


def test_columns_that_lie_on_one_line_make_one_scale() -> None:
    # Record 32580: a column of whole metres (1.00, 2.00, 3.00) and beside
    # it the depths of the layers (0.25, 0.85, 1.65, 2.85). Neither has five
    # labels and the second is uneven, but the seven are one scale. The
    # depths of the layers are set above their lines, half a line higher
    # than the whole metres, which are set on theirs.
    higher = LINE_HEIGHT / 2 / POINTS_PER_METRE
    page = [
        *labels(1, 2, 3, x=376.0),
        *numbers_at(
            (0.25 - higher, "0.25"),
            (0.85 - higher, "0.85"),
            (1.65 - higher, "1.65"),
            (2.85 - higher, "2.85"),
            x=134.0,
        ),
        soil(0.85, "SILT with trace clay"),
        count(1.0, 3),
    ]

    scale = depth_scale(page)
    read = pdf_log.read_log([page])

    assert scale is not None
    assert scale.labels == 7
    assert (scale.shallowest, scale.deepest) == (0.25, 3.0)
    # The two columns differ by half a line, so a depth is known to that.
    assert depths_and_blows(read) == [(pytest.approx(1.0, abs=0.06), 3)]
    assert [layer.top for layer in read.layers] == [pytest.approx(0.85, abs=0.06)]


def test_a_column_on_another_line_does_not_join_the_scale() -> None:
    # Reduced levels beside the depths (record 32580: 10.39, 9.79, 8.99).
    levels = numbers_at((0.25, "10.39"), (0.85, "9.79"), (1.65, "8.99"), x=114.0)
    samples = [
        label(depth, x=200.0, text=str(n)) for n, depth in enumerate((1.5, 3.0, 4.5), 1)
    ]

    scale = depth_scale([*levels, *samples, *labels(1, 2, 3, 4, 5)])

    assert scale is not None
    assert scale.labels == 5


def test_of_two_scales_drawn_alike_the_one_from_the_ground_is_the_depth() -> None:
    # Record 220561: beside the depths (0.5 to 9.5) a column that counts
    # from another datum (111.0 to 120.5), with one label more.
    depths = [label(depth / 2) for depth in range(1, 20)]
    from_a_datum = [
        label(depth / 2, x=192.0, text=f"{110.5 + depth / 2:.1f}")
        for depth in range(1, 21)
    ]

    scale = depth_scale([*from_a_datum, *depths])

    assert scale is not None
    assert (scale.shallowest, scale.deepest) == (0.5, 9.5)


@pytest.mark.parametrize("depth_labels", [10, 6, 4])
def test_a_depth_column_with_half_the_labels_of_a_datum_column_is_the_depth(
    depth_labels: int,
) -> None:
    # A column of depths beside a column that counts from another datum and
    # has twice as many labels: half the labels is still enough.
    depths = [label(depth / 2) for depth in range(1, depth_labels + 1)]
    from_a_datum = [
        label(depth / 2, x=192.0, text=f"{110.5 + depth / 2:.1f}")
        for depth in range(1, 2 * depth_labels + 1)
    ]

    scale = depth_scale([*from_a_datum, *depths])

    assert scale is not None
    assert (scale.labels, scale.shallowest, scale.deepest) == (
        depth_labels,
        0.5,
        depth_labels / 2,
    )


def test_tests_that_share_a_block_of_text_are_not_placed_by_the_block() -> None:
    # Record 13745: seven results in one block of text; the top of the block
    # would put all seven on one half metre.
    line = LINE_HEIGHT / POINTS_PER_METRE
    shared = [
        pdf_log.SptReading(50, 0.9 + place * 1.17, 0.9, 4.99, None)
        for place in range(7)
    ]
    alone = [reading(9.4), reading(18.4)]

    depths, how = pdf_log.depths_of_tests([*shared, *alone])

    assert len(set(depths)) == 9
    assert "as read off the page" in how
    assert line > 0


def test_a_few_even_labels_are_taken_before_more_uneven_ones() -> None:
    # A column of whole metres and, drawn at another scale beside it, four
    # figures that chance to lie on a line.
    figures = numbers_at(
        (0.3, "0.7"), (1.1, "2.7"), (2.4, "5.95"), (3.9, "9.7"), x=250.0
    )
    page = [*labels(1, 2, 3), *figures, soil(2.0), count(1.0, 3)]

    scale = depth_scale(page)

    assert scale is not None
    assert (scale.shallowest, scale.deepest, scale.even) == (1.0, 3.0, True)
    assert depths_and_blows(pdf_log.read_log([page])) == [(1.0, 3)]


def test_a_column_whose_fitted_line_misses_one_of_its_own_labels_is_still_a_scale() -> (
    None
):
    # Labels a little off their places: the line through two of them holds
    # all, the line fitted to all leaves one more than two points off.
    column = [
        TextLine(
            100, y_of(depth) - 4 + off, 110, y_of(depth) + 4 + off, f"{depth:g}", 0
        )
        for depth, off in ((1, 0.0), (2, 1.9), (3, -1.9), (4, 1.9), (5, 0.0), (9, 0.0))
    ]

    assert depth_scale(column) is not None


def two_label_page(first: float, *lines: TextLine) -> list[TextLine]:
    """A page drawn at 280 points to the metre that labels two whole metres."""
    return [
        TextLine(
            316.0,
            650.0 - 280.0 * place - 4,
            330.0,
            650.0 - 280.0 * place + 4,
            f"{first + place:.1f}",
            0,
        )
        for place in (0, 1)
    ] + list(lines)


def at_280(depth_on_page: float, text: str, block: int) -> TextLine:
    y = 650.0 - 280.0 * depth_on_page
    return TextLine(400.0, y - 8.0, 400.0 + 5 * len(text), y, text, block)


def test_pages_with_two_labels_each_are_read_if_they_are_drawn_alike() -> None:
    # Record 68830: a log drawn so large that a page shows two metres.
    pages = [
        two_label_page(0.0, at_280(0.5, "Firm CLAY", 7)),
        two_label_page(2.0, at_280(0.25, "Stiff SILT", 7), at_280(0.5, "N = 9", 8)),
    ]

    read = pdf_log.read_log(pages)

    assert [(layer.top, sorted(layer.soil_types)) for layer in read.layers] == [
        (pytest.approx(0.5), ["CLAY"]),
        (pytest.approx(2.25), ["SILT"]),
    ]
    assert depths_and_blows(read) == [(2.5, 9)]
    assert [(page.number, page.log, page.taken) for page in read.pages] == [
        (1, 1, True),
        (2, 1, True),
    ]


def test_a_lone_page_with_two_labels_is_not_read() -> None:
    read = pdf_log.read_log(
        [[text_at(1.0, "A letter")], two_label_page(0.0, at_280(0.5, "Firm CLAY", 7))]
    )

    assert read.layers == []
    assert read.note.startswith("no page has a depth scale")


def test_two_columns_of_two_labels_each_are_one_scale_of_four() -> None:
    # Record 32587: the depths of two layers in one column and two marks of
    # five feet in another, on each page of the log.
    def page(
        levels: tuple[float, float],
        marks: tuple[float, float],
        top: float,
        *lines: TextLine,
    ) -> list[TextLine]:
        return [
            *numbers_at(*((depth - top, f"{depth:.2f}") for depth in levels), x=134.0),
            *numbers_at(*((depth - top, f"{depth:.2f}") for depth in marks), x=376.0),
            *lines,
        ]

    pages = [
        page((0.25, 2.30), (1.52, 3.04), 0.0, text_at(1.5, "N = 14", x=200.0, block=5)),
        page(
            (4.46, 5.9),
            (4.56, 6.08),
            4.0,
            text_at(4.6 - 4.0, "N = 38", x=200.0, block=5),
        ),
    ]

    read = pdf_log.read_log(pages)

    assert depths_and_blows(read) == [(1.5, 14), (4.6, 38)]


def heading(text: str = "DEPTH (m)", across: bool = False) -> TextLine:
    """The heading of a column, set up the page as in a narrow column."""
    return TextLine(316.0, 690.0, 324.0, 730.0, text, 99, across)


def test_a_lone_page_with_two_labels_under_a_depth_heading_is_read() -> None:
    # Record 68832: a shallow log of one page, drawn large.
    page = [*two_label_page(0.0, at_280(0.5, "Firm CLAY", 7)), heading()]

    read = pdf_log.read_log([[text_at(1.0, "A letter")], page])

    assert [(layer.top, sorted(layer.soil_types)) for layer in read.layers] == [
        (pytest.approx(0.5), ["CLAY"])
    ]


def test_a_few_numbers_under_a_depth_heading_with_others_off_their_line_are_no_scale() -> (
    None
):
    # Record 5738, page 4: a table of samples under "Depth"; three of its
    # five depths chance to lie on a line.
    table = [
        *numbers_at(
            (1.0, "10.00"),
            (1.5, "17.30"),
            (2.58, "17.90"),
            (2.9, "10.00"),
            (3.18, "20.90"),
        ),
        text_at(1.0, "Fine-medium SAND", block=7),
        TextLine(100.0, 690.0, 140.0, 700.0, "Depth", 98),
    ]

    read = pdf_log.read_log([table])

    assert read.layers == []


def test_text_set_up_the_page_gives_no_rows() -> None:
    # The key of a graphic log, set up the page beside it.
    key = TextLine(500.0, y_of(3.0), 508.0, y_of(2.0), "SAND", 50, False)

    page = read_page(1, [*labels(1, 2, 3, 4, 5), key])

    assert page.layers == ()


def test_a_scale_taken_on_the_word_of_a_heading_must_fit_the_borehole() -> None:
    # Record 63724: two figures under "Depth" that put the rows of the page
    # at 80 m in a borehole of 26 m.
    page = [*two_label_page(79.0, at_280(0.5, "Firm CLAY", 7)), heading()]

    assert pdf_log.read_log([page], final_depth=26.0).layers == []
    assert [
        layer.top for layer in pdf_log.read_log([page], final_depth=80.0).layers
    ] == [pytest.approx(79.5)]


def test_rows_below_the_end_of_the_borehole_are_kept_and_counted() -> None:
    # The final depth of a record can be wrong (record 1856: a log of 15 m
    # in a record that says 8.38 m), so such rows are not left out.
    page = log_page(1, 9, soil(2.0), soil(8.6, "Dense GRAVEL"), count(1.5, 11))

    read = pdf_log.read_log([page], final_depth=6.0)
    unknown = pdf_log.read_log([page])

    assert [layer.top for layer in read.layers] == [
        pytest.approx(2.0),
        pytest.approx(8.6),
    ]
    assert [page.below_the_end for page in read.pages] == [1]
    assert [page.below_the_end for page in unknown.pages] == [None]


# What the independent review found (2026-11-25), each on real files.


@pytest.mark.parametrize(
    ("text", "blows"),
    [
        ("18/19 for 60mm N>=50", 50),
        ("N=>50", 50),
        ("N*=8", 8),
        ("N* = 12", 12),
        ("1/0//3/6/6/6/7N=22", 22),
        ("Nc>=50", 50),
        ("JOB No.: 9", None),
        ("Position: E.9m N.9m (NZTM)", None),
    ],
)
def test_more_forms_of_a_blow_count(text: str, blows: int | None) -> None:
    # Records 109864 and 112029 print every refusal as "N>=50"; none was read.
    assert pdf_log.blow_count(text) == blows


@pytest.mark.parametrize(
    ("text", "as_written"),
    [
        ("N>50", ">50"),
        ("N >= 50", ">= 50"),
        ("N=>50", "=>50"),
        ("N = 50+", "50+"),
        ("N = 25 +", "25 +"),
        ("N=50/75mm", "50/75mm"),
        ("N = 50 for 75 mm", "50 for 75 mm"),
        ("N=50/75", "50/75"),
        ("N=50 Refusal", "50"),
        ("17/33 for 40mm N=50", "50"),
        # A count of 50 or more that comes with no word of refusal is kept.
        ("N=50", None),
        ("N = 14", None),
        # A plus between figures adds increments up.
        ("N = 12 (3+4+5)", None),
        # Blows for 300 mm are a whole main drive, for 450 mm a whole test.
        ("N=50 for 300mm", None),
        ("N = 50 for 450 mm", None),
        ("N=50/300", None),
        # After a count below 50 a figure after a slash can be another thing.
        ("N=20/75", None),
    ],
)
def test_a_count_that_the_log_marks_as_refused(
    text: str, as_written: str | None
) -> None:
    page = page_of(text_at(1.6, text))

    assert [test.refusal_as_written for test in page.tests] == [as_written]


@pytest.mark.parametrize(
    ("text", "blows"),
    [
        # Two increments of the seating drive and four of the main drive,
        # with no total: the blows of the main drive.
        ("N = 1,3,4,5,5,5", 19),
        ("SPT, N=2,1/1,1,1,2", 5),
        ("N=0,0,0,0,1,1", 2),
        # A count, then the increments it is made of.
        ("N=19, 1,3/4,5,5,5", 19),
        # A count, then the length of its drive.
        ("N=50/75", 50),
        # Six figures that cannot be the increments of one test, which is
        # stopped at 50 blows: a main drive of 63 blows, a seating drive of
        # 50. The line does not let the count be known.
        ("N=10, 12, 14, 15, 16, 18", None),
        ("N = 25,25/50,50,50,50", None),
    ],
)
def test_the_increments_of_a_test_after_its_sign_give_its_count(
    text: str, blows: int | None
) -> None:
    assert pdf_log.blow_count(text) == blows


def test_a_refusal_on_another_line_of_its_test_is_read() -> None:
    page = page_of(
        # The count first, then the blows of its test.
        *block_of(1.6, "N=50", "(20,30 for 50mm)", block=1),
        # The blows of the test above its count.
        *block_of(3.1, "20,30 for 50mm", "N=50", block=2),
        # A count, and under it a line that is not of its test.
        *block_of(4.6, "N=12", "Sandy GRAVEL, >50% gravel", block=3),
    )

    assert [(test.blows, test.refusal_as_written) for test in page.tests] == [
        (50, "50"),
        (50, "50"),
        (12, None),
    ]


@pytest.mark.parametrize(
    ("lines", "as_written"),
    [
        # The increments with their lengths, each of 75 mm: a complete drive.
        (("N = 12", "1/75mm, 0/75mm,", "2/75mm, 3/75mm,", "3/75mm, 4/75mm"), None),
        # The same form, stopped short at 50 blows: a refusal.
        (("N = 50", "14/75mm, 14/75mm,", "17/75mm, 23/75mm,", "10/30mm"), "50"),
        # The increments, the last of a whole 75 mm: a complete drive.
        (("N=50 (5,6/", "8,12,15,15", "for 75mm)"), None),
        # Figures that make no drive whose blows are the count: its total
        # among them, or a length the reader takes for blows.
        (("13", "20", "17", "15", "18", "50", "for 75mm", "N=50"), "50"),
        (("N=66", "15,16,22,20,", "8 (for 25 mm)"), "66"),
        # Three increments of 150 mm: a complete drive.
        (("5/15/35", "for 150mm", "N=50"), None),
        # A main drive stopped at 50 blows, 10 mm into its last increment.
        (("27//", "20/25/5", "for 10mm", "N=50"), "50"),
        # A main drive stopped short, at fewer than 50 blows too: no
        # complete N value.
        (("N=44 (9,12/", "13,14,11,6", "for 20mm)"), "44"),
        (("12, 15/ 21, 21 for 30mm", "N=42"), "42"),
        (("N=20", "20 for 75mm"), "20"),
        # A seating drive written by six increments of 25 mm, and a main
        # drive by the same steps that stopped at 150 mm.
        (("2/2/2/2/3/4//", "6/6/7/7/6/3/", "for 25mm", "N=35"), "35"),
        # A seating drive of three, four or five figures is no form the logs
        # have: its drive cannot be read, and a count below 50 is kept.
        (("1/2/3//4/5/6/7", "for 75mm", "N=22"), None),
        (("1/1/2/2//4/5/6/7", "for 75mm", "N=22"), None),
        (("1/1/1/2/2//4/5/6/7", "for 75mm", "N=22"), None),
        # Increments that cannot be read as one drive, under a count below
        # 50: nothing is known against the count.
        (("13/8/29", "for 400mm", "N=37"), None),
        # The seating drive: it says nothing of the main drive.
        (("N = 15", "7 for 150mm//", "2,3,4,6"), None),
        # The line of the next test, whose count is a word.
        (("SPT 7,9,12,10 N = 38", "SPT 3,7,6,11 N = Refusal"), None),
        # A level with a plus is no blows of the test.
        (("N=5", "206+", "1, 1 / 1, 1, 1, 2"), None),
        # A test with no blows was not stopped by the ground.
        (("N=0", "0 for 60mm"), None),
        # A count of 50 whose other line gives a length and no blows.
        (("N=50", "for 0mm"), "50"),
        # A refusal named under a count below 50.
        (("N = 23", "Effective", "Refusal"), None),
        # ... and under a count whose own line gives its blows for 15 mm.
        (("N=25/15", "Refusal"), "25/15"),
        # A refusal named under a count of 50 or more.
        (("N=50", "Refusal"), "50"),
    ],
)
def test_the_other_lines_of_a_test_say_it_was_refused_only_as_its_drive_does(
    lines: tuple[str, ...], as_written: str | None
) -> None:
    page = page_of(*block_of(1.6, *lines, block=1))

    assert [test.refusal_as_written for test in page.tests] == [as_written]


@pytest.mark.parametrize(
    ("lines", "as_written"),
    [
        # The increments of a test, then the total of its main drive with
        # its length over three lines: 50 blows for 160 mm, short of the
        # main drive's 300 mm, whatever figure the count gives.
        (("SS", "3,15,16,29,5", "Refusal,", "50 blows", "for", "160mm", "N=5"), "5"),
        # A total that is not the blows of the main drive's increments.
        (("SS", "3,15,16,29,5", "Refusal,", "40 blows", "for", "160mm", "N=5"), None),
        # The total of a whole main drive.
        (("SS", "3,15,16,29,5", "50 blows", "for", "300mm", "N=5"), None),
        # Six increments and the total of their main drive short of 300 mm,
        # with no refusal named, under a count of 50.
        (("SS", "8,11,14,14,13,9", "50 blows", "for", "275mm", "N=50"), "50"),
        (("SS", "4,10,11,", "21,18,0", "50 blows", "for", "225mm", "N=50"), "50"),
    ],
)
def test_a_total_of_the_main_drive_with_its_length_tells_a_drive_stopped_short(
    lines: tuple[str, ...], as_written: str | None
) -> None:
    page = page_of(*block_of(1.6, *lines, block=1))

    assert [test.refusal_as_written for test in page.tests] == [as_written]


def test_each_test_of_a_log_keeps_its_own_refusal() -> None:
    # Two tests, of which only the second is refused: once their depths are
    # settled and they are put in order, each still comes with what its own
    # lines say.
    read = pdf_log.read_log(
        [
            log_page(
                1,
                5,
                soil(1.0),
                count(1.5, 14),
                text_at(3.0, "N = 50+", x=200.0, block=5300),
            )
        ]
    )

    assert [
        (test.depth, test.blows, test.refusal_as_written) for test in read.tests
    ] == [(1.5, 14, None), (3.0, 50, "50+")]


def test_the_first_mark_of_the_end_of_the_seating_drive_is_the_one_read() -> None:
    # A second "//" follows 12. Read from the first, the blows are 5 for the
    # seating drive and 10, 12, 13 and 15 for a complete main drive of 50:
    # the count is no refusal, despite the length on the last line.
    lines = ["5//", "10,12//", "13,", "15 for 75mm"]

    assert pdf_log._refusal_as_written("N = 50", [], lines) is None


@pytest.mark.parametrize(
    ("lines", "read"),
    [
        # A length after a slash is that of the figure before it.
        (("4/13//", "26/24/", "for 50mm"), ("short", 50, 125.0, 67)),
        # ... also across the end of the seating drive.
        (("30/20//", "for 60mm"), ("no main drive", None, None, 50)),
        # A length in brackets.
        (("15,16,22,20,", "8 (for 25 mm)"), ("short", 50, 175.0, 81)),
        # A length on a line of its own.
        (("10,12/", "8,9,10,11", "75mm"), ("complete", 38, 300.0, 60)),
        # A length with no figure before it is not read.
        (("for 20mm",), None),
    ],
)
def test_a_length_is_never_read_as_blows(
    lines: tuple[str, ...], read: tuple[str, int | None, float | None, int] | None
) -> None:
    drive, blows = pdf_log._drive_of(lines)

    outcomes = {
        increments.COMPLETE: "complete",
        increments.SHORT: "short",
        increments.NO_MAIN_DRIVE: "no main drive",
    }
    assert (
        None
        if drive is None
        else (
            outcomes.get(drive.outcome, drive.outcome),
            drive.main_blows,
            drive.main_penetration_mm,
            blows,
        )
    ) == read


def blows_up_the_page(top: float, bottom: float, text: str = "010000") -> TextLine:
    """The blows of a test set up the page, from the top of the test down."""
    return TextLine(
        178.0, y_of(bottom), 182.0, y_of(top), text, 4000 + int(top * 100), False
    )


def test_blows_set_up_the_page_above_a_count_begin_the_test() -> None:
    # Record 67008: the blows of each increment stand up the page beside
    # the drive, and the count under them, at the foot of the test.
    lines = []
    for depth in (1.5, 3.0, 5.0, 8.0):
        lines.append(blows_up_the_page(depth - 0.12, depth + 0.66))
        lines.append(
            TextLine(
                174.0,
                y_of(depth + 0.79),
                186.0,
                y_of(depth + 0.67),
                "N=0",
                int(depth * 10),
            )
        )

    read = pdf_log.read_log([[*labels(*range(1, 10)), *lines]])

    assert depths_and_blows(read) == [(1.5, 0), (3.0, 0), (5.0, 0), (8.0, 0)]


def test_other_text_set_up_the_page_above_a_count_is_not_its_blows() -> None:
    # A sample code set up the page above a count.
    lines = [
        blows_up_the_page(1.0, 1.4, "UT5"),
        TextLine(174.0, y_of(1.52), 186.0, y_of(1.4), "N=7", 15),
    ]

    page = read_page(1, [*labels(*range(1, 10)), *lines])

    assert [test.depth for test in page.tests] == [pytest.approx(1.4)]


def test_each_test_keeps_the_depth_it_prints() -> None:
    # Record 14798: every test prints its depth, and the text drifts down
    # the page, so that the printed depths lie at no one distance from it.
    tests = [
        reading(depth + drift, stated_depth=depth)
        for depth, drift in (
            (1.0, -0.15),
            (2.0, -0.05),
            (3.0, 0.0),
            (4.0, 0.1),
            (5.0, 0.3),
        )
    ]

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert "prints" in how


def test_a_figure_beside_one_test_places_that_test_only() -> None:
    tests = [reading(depth) for depth in (1.6, 3.0, 4.5, 6.1, 15.2, 16.7, 18.3)]
    tests.insert(4, reading(13.66, stated_depth=12.7))

    depths, how = pdf_log.depths_of_tests(tests)

    assert depths == pytest.approx([1.6, 3.0, 4.5, 6.1, 12.7, 15.2, 16.7, 18.3])
    assert "as read off the page" in how
    assert "prints" in how


def test_a_line_of_other_words_between_the_depth_and_the_count_does_not_part_them() -> (
    None
):
    # Record 37011: a test that sank under the weight of the rods.
    page = page_of(*block_of(1.5, "SPT 1.42 m", "Self Pen.", "0/0/0/0/0/0", "N = 0"))

    assert [(test.blows, test.stated_depth) for test in page.tests] == [(0, 1.42)]
    assert [test.depth for test in page.tests] == [pytest.approx(1.5)]


def test_a_page_that_begins_within_the_last_page_goes_on_with_its_log() -> None:
    # Record 23033: a page of 0 to 25.5 m and then one of 25 to 33.5 m.
    first = [*labels(*range(1, 10)), count(1.5, 11), count(3.0, 12), count(4.5, 13)]
    second = [
        *numbers_at(*((depth - 7.0, f"{depth:g}") for depth in range(8, 17))),
        text_at(10.5 - 7.0, "N = 14", x=200.0, block=7),
    ]

    read = pdf_log.read_log([first, second], final_depth=17.0)

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12), (4.5, 13), (10.5, 14)]
    assert [(page.log, page.taken) for page in read.pages] == [(1, True), (1, True)]


def test_two_labels_close_together_under_a_depth_heading_are_rows_of_a_table() -> None:
    # Record 81176: the log of a well as a table of depths and soils; two
    # figures of a column, one row under the other, were taken for a scale.
    table = [
        TextLine(100.0, 600.0, 112.0, 608.0, "2.0", 0),
        TextLine(100.0, 586.0, 112.0, 594.0, "6.0", 0),
        TextLine(150.0, 600.0, 230.0, 608.0, "BROWN CLAY", 1),
        TextLine(150.0, 586.0, 230.0, 594.0, "WHITE SAND", 2),
        TextLine(100.0, 620.0, 140.0, 628.0, "Depth", 3),
    ]

    assert pdf_log.read_log([table]).layers == []


def test_a_column_a_little_off_the_depths_is_not_another_datum() -> None:
    # Record 176349: nine depth labels, and five figures drawn alike half a
    # metre from them. Only a column far from the depths counts from
    # another datum.
    depths = labels(*range(1, 10))
    others = [
        label(depth, x=192.0, text=f"{depth - 0.56:.2f}") for depth in (1, 3, 5, 7, 9)
    ]

    scale = depth_scale([*others, *depths])

    assert scale is not None
    assert (scale.labels, scale.shallowest, scale.deepest) == (9, 1.0, 9.0)


def test_rows_under_the_end_of_the_borehole_are_left_out() -> None:
    # Record 37008: "EOH @ 15.70 m" and under it, within reach of the last
    # label, the key of the soils.
    page = [
        *labels(*range(1, 7)),
        soil(2.0),
        count(4.5, 13),
        text_at(5.7, "EOH @ 5.70 m", x=300.0, block=70),
        text_at(6.6, "CLAY", x=300.0, block=71),
        text_at(6.75, "SAND", x=300.0, block=72),
        text_at(6.6, "N = 99", x=200.0, block=73),
    ]

    read = read_page(1, page)

    assert [layer.top for layer in read.layers] == [pytest.approx(2.0)]
    assert [test.blows for test in read.tests] == [13]
    assert read.left_out == 3


def test_a_name_with_the_number_of_its_job_before_it_is_known_by_its_end() -> None:
    # Record 11127 is "60249691-1.03 BH01" in the index and "BH01" on its log.
    assert pdf_log._end_of_the_name("60249691-1.03 BH01") == "BH01"
    assert pdf_log._end_of_the_name("60265497-BH02") == "BH02"
    assert pdf_log._end_of_the_name("BH01") is None
    assert pdf_log._end_of_the_name("559/1") is None
    pages = [
        log_page(1, 5, text_at(-2.0, "Borehole No. BH02", block=900), count(1.5, 21)),
        log_page(1, 5, text_at(-2.0, "Borehole No. BH01", block=900), count(1.5, 11)),
    ]

    read = pdf_log.read_log(pages, name="60249691-1.03 BH01")

    assert depths_and_blows(read) == [(1.5, 11)]


def test_of_several_logs_with_the_name_the_largest_is_taken_if_others_lack_it() -> None:
    # Record 5775: the log of its borehole, the log of another, and a plot
    # of counts that names both boreholes.
    name = text_at(-2.0, "10467-BH-01", block=900)
    other = text_at(-2.0, "10467-BH-02", block=900)
    pages = [
        log_page(1, 9, name, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(1, 9, other, soil(1.0, "Soft CLAY"), count(1.5, 21), count(3.0, 22)),
        log_page(1, 9, name, other, count(1.5, 11), count(1.6, 21)),
    ]

    read = pdf_log.read_log(pages, name="10467-BH-01")

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12), (4.5, 13)]
    assert [page.taken for page in read.pages] == [True, False, False]


def test_logs_of_the_same_counts_at_other_depths_are_not_copies() -> None:
    # Record 5974: two boreholes in rock, every count a refusal of 50.
    pages = [
        log_page(1, 9, count(1.5, 50), count(3.0, 50), count(4.5, 50)),
        log_page(1, 9, count(6.0, 50), count(7.5, 50)),
    ]

    read = pdf_log.read_log(pages)

    assert read.tests == []
    assert "none is taken" in read.note


def test_the_note_of_a_log_of_one_test_does_not_speak_of_regular_depths() -> None:
    depths, how = pdf_log.depths_of_tests([reading(1.66)])

    assert depths == pytest.approx([1.65])
    assert "too few tests" in how


def test_the_note_says_when_numbers_on_a_line_were_not_taken_for_a_scale() -> None:
    table = [
        *numbers_at((1.0, "10.00"), (2.58, "17.90"), (3.18, "20.90")),
        text_at(1.0, "Fine-medium SAND", block=7),
    ]

    read = pdf_log.read_log([table])

    assert "a few numbers on a line" in read.note


def test_a_test_at_the_end_of_the_borehole_is_kept() -> None:
    # Record 11976: the borehole ends with a test at 10.5 m, whose text
    # stands, as on every log of its template, some way below its top.
    page = [
        *labels(*range(1, 7)),
        soil(2.0),
        count(1.5 + 0.45, 11),
        count(3.0 + 0.45, 12),
        count(4.5 + 0.45, 13),
        text_at(4.5, "End of borehole at 4.5 m", x=300.0, block=70),
    ]

    read = pdf_log.read_log([page])

    assert [test.blows for test in read.tests] == [11, 12, 13]


def test_a_plot_of_counts_does_not_stand_against_the_log() -> None:
    # Record 5749: the log of the borehole and, pages on, a plot of its
    # counts against depth, both under its name. The plot has no soils.
    name = text_at(-2.0, "10459-BH-01", block=900)
    pages = [
        log_page(1, 9, name, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13)),
        log_page(1, 9, name, count(2.2, 11), count(5.4, 13)),
    ]

    read = pdf_log.read_log(pages, name="10459-BH-01")

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12), (4.5, 13)]
    assert [page.taken for page in read.pages] == [True, False]
    assert "without a soil description" in read.note


def test_a_remark_that_runs_to_the_end_of_the_hole_is_not_its_end() -> None:
    # Record 1881: "cased from 10.5mbgl. to end of hole." beside the log at
    # 10.5 m, with nine metres of the log under it.
    page = [
        *labels(*range(1, 10)),
        text_at(2.5, "2.5mbgl. to end of hole.", x=300.0, block=70),
        soil(4.0),
        count(4.5, 13),
    ]

    read = read_page(1, page)

    assert [layer.top for layer in read.layers] == [pytest.approx(4.0)]
    assert [test.blows for test in read.tests] == [13]


def test_the_last_page_of_a_log_may_have_two_labels_close_together() -> None:
    # Record 11976: the last page shows half a metre of the log under the
    # labels 10.0 and 10.5, which stand a point or two off their places.
    first = log_page(1, 9, soil(2.0), count(1.5, 11), count(3.0, 12), count(4.5, 13))
    last = [
        TextLine(100.0, y_of(1.0) - 4, 115.0, y_of(1.0) + 4, "10.0", 0),
        TextLine(100.0, y_of(1.5) - 4 - 1.6, 115.0, y_of(1.5) + 4 - 1.6, "10.5", 0),
        text_at(1.5, "N = 60", x=200.0, block=5),
    ]

    read = pdf_log.read_log([first, last])

    assert depths_and_blows(read) == [(1.5, 11), (3.0, 12), (4.5, 13), (10.5, 60)]
