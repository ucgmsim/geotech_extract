"""Reading a borehole log from the text lines of its PDF pages.

A log page is a drawing: the depth of a test or of a soil layer is where it
stands on the page, against the labels of the depth scale. Nothing here
reads a PDF file; the functions work on lines of text with their places.

Where it sits in a run: the PDF miner of the borehole stage
(:mod:`geotech_extract.borehole.miner`) reads each page of a PDF file with
pdfminer, gives its lines of text as :class:`TextLine`, and calls
:func:`read_log`. That function finds the depth scale of each page
(:func:`depth_scales`, :func:`_scale_of_the_page`), reads the tests and the
soil descriptions of the page against it (:func:`_read_against`), puts the
pages into logs, takes the record's log (:func:`_log_of_the_record`) and
settles the depths of its tests (:func:`depths_of_tests`).

When you would change it: when a log writes a count, a refusal, a depth or
the end of the borehole in a form that is not read. Each form is one
pattern:

- a blow count: ``_COUNT``; the blows of six increments after it:
  ``_INCREMENTS`` (both read by :func:`blow_count`);
- a refusal on the line of the count: ``_OR_MORE``, ``_FOR_A_LENGTH`` and
  ``_LENGTH_WITHOUT_A_UNIT`` after its figure; on the other lines of the
  test: ``_A_LENGTH`` and ``_A_REFUSAL_NAMED``, which copy parts of
  ``_SAYS_REFUSED`` in :mod:`geotech_extract.borehole.counts` (change them
  together);
- the blows of a test on its other lines: ``_BLOWS``, ``_PART_OF_A_DRIVE``,
  ``_A_TOTAL`` and ``_BLOWS_UP_THE_PAGE``;
- the depth of a test: ``_DEPTH_BESIDE_THE_COUNT``, ``_DEPTH_OF_THE_TEST``
  and ``_DEPTH_ALONE``; the other words of a test: ``_WORDS_OF_A_TEST``;
- the end of the borehole: ``_END_OF_THE_BOREHOLE``;
- a depth label: ``_LABEL``; the heading of a depth column:
  ``_DEPTH_HEADING``;
- a description that begins with the depths of its layer: ``_LISTED``;
- the soil types of a description:
  :func:`geotech_extract.borehole.text.extract_soil_report`.

Write the test first: :func:`blow_count` takes one line of text, and the
tests of ``tests/borehole/test_pdf_log.py`` build pages of made-up lines
(its helpers ``labels`` and ``text_at``).

Be careful:

- A tidier pattern changes which lines match. The look-behind at the start
  of ``_COUNT`` keeps "min = 5" from being read as a count.
- ``_SIGN_OF_A_COUNT`` repeats the letters and signs of ``_COUNT``, to end
  the lines read for a refusal at the line of the next test: teach a new
  form of a count to both.
- The tolerances, the constants in points and in metres, move the depths of
  many tests at once. They were set when this reader was written (commit
  2509b52), and the reader as a whole was measured against the 6,542
  boreholes that have an AGS file beside their PDF log (see the entry "The
  reading of PDF borehole logs is reworked" of ``CHANGELOG.md``). Where a
  comment says "Set by hand", the value is a judgement: no study of that
  value alone is recorded.
- The ``how`` and ``why`` texts of :func:`depths_of_tests`,
  :func:`_settled_by_their_places`, :func:`_log_of_the_record` and
  :func:`_why_no_log` are stored, in the column ``note`` of
  ``results/spt/pdf_pages.csv``: a change of their words changes a result
  file.
"""

import dataclasses
import itertools
import re
import statistics
from collections.abc import Iterator, Sequence
from typing import NamedTuple

from geotech_extract.borehole.counts import says_refused
from geotech_extract.borehole.increments import (
    BLOWS_OF_A_REFUSAL,
    COMPLETE,
    MAIN_DRIVE_MM,
    NO_MAIN_DRIVE,
    SEATING_DRIVE_MM,
    SHORT,
    USUAL_INCREMENT_MM,
    Drive,
    read_drive,
)
from geotech_extract.borehole.text import extract_soil_report


@dataclasses.dataclass(frozen=True)
class TextLine:
    """A line of text on a PDF page, with its place in PDF points.

    The origin of a page is its bottom left corner, so ``y1`` is the top of
    the line.
    """

    x0: float
    """The left edge of the line."""

    y0: float
    """The bottom edge of the line."""

    x1: float
    """The right edge of the line."""

    y1: float
    """The top edge of the line."""

    text: str
    """The text of the line."""

    block: int
    """The number, on its page, of the block of text the line belongs to."""

    across: bool = True
    """Whether the text reads across the page. Text set up the page (the
    heading of a narrow column, the key of a graphic log) gives no label and
    no row; it is kept for the headings it holds."""

    @property
    def middle(self) -> float:
        """float: The height of the middle of the line on the page."""
        return (self.y0 + self.y1) / 2


@dataclasses.dataclass(frozen=True)
class DepthScale:
    """The depth scale of one page of a log: depth = slope x height + depth_at_foot."""

    slope: float
    """Metres of depth per point up the page; negative, since depth grows downwards."""

    depth_at_foot: float
    """The depth, in metres, at the height zero of the page."""

    labels: int
    """How many different depth labels lie on the line of the scale."""

    shallowest: float
    """The smallest depth label on the line, in metres."""

    deepest: float
    """The greatest depth label on the line, in metres."""

    step: float
    """The usual step between one label and the next, in metres."""

    widest_step: float
    """The greatest step between one label and the next, in metres."""

    even: bool
    """Whether every label is one same step from the next."""

    whole: bool
    """Whether every number of the columns of the labels is a label."""

    def depth(self, height: float) -> float:
        """Give the depth at a height on the page.

        Parameters
        ----------
        height : float
            A height on the page, in points from its foot.

        Returns
        -------
        float
            The depth there, in metres.
        """
        return self.slope * height + self.depth_at_foot

    def covers(self, depth: float) -> bool:
        """Say whether a depth belongs to the part of the log this page shows.

        Parameters
        ----------
        depth : float
            A depth, in metres, read from a place on the page.

        Returns
        -------
        bool
            True if the depth is no further above the first label or below
            the last than the labels are apart at the most, and not above
            the ground; text may begin a little above the line it belongs
            to. Text further out is the heading, a legend or a footer.
        """
        return (
            max(self.shallowest - self.widest_step, 0.0) - _TEXT_ABOVE_ITS_LINE_M
            <= depth
            <= self.deepest + self.widest_step
        )


# A depth label: a number, with or without its unit.
_LABEL = re.compile(r"\s*(\d{1,3}(?:\.\d{1,3})?)\s*m?\s*")
# How far apart, in points, the edges or the middles of two labels of one
# column may stand. Set by hand.
_SAME_COLUMN_PT = 2.5
# How far, in points, a label may stand from the line of the scale. Set by
# hand.
_ON_THE_LINE_PT = 2.0
# Two labels closer than this, in points, do not fix a line between them.
# Set by hand.
_LABELS_APART_PT = 5.0
# The least number of different labels on a line that make a scale. Set by
# hand.
_FEWEST_LABELS = 3
# A column of this many numbers is a scale if a page beside it is drawn alike.
# Set by hand.
_FEWEST_LABELS_WITH_SUPPORT = 2
# A line is tried through a label and each of this many labels below it.
# Set by hand.
_LABELS_TRIED_BELOW = 12
# A column drawn like the depths whose numbers are greater by this, in
# metres, or more counts from another datum; one nearer is other depths. Set
# by hand.
_ANOTHER_DATUM_M = 5.0
# A scale of this many labels or more is not a chance. Set by hand.
_LABELS_OF_A_SURE_SCALE = 5
# Two scales whose slopes differ by no more than this share are drawn alike.
# Set by hand.
_SAME_SLOPE = 0.02
# The labels of one column may be set this far, in points, above or below
# the line of another column of the same scale (about half a line of text).
# Set by hand.
_COLUMNS_SET_APART_PT = 5.0
# Steps between labels that differ by no more than this, in metres, are
# the same step. Set by hand.
_SAME_STEP_M = 0.011
# Text may begin this far, in metres, above the line it belongs to: a
# description of the soil at the ground begins a little above the ground.
# Set by hand.
_TEXT_ABOVE_ITS_LINE_M = 0.1


def depth_scales(lines: Sequence[TextLine]) -> list[DepthScale]:
    """Find the depth scales that the numbers of a page may make.

    Parameters
    ----------
    lines : Sequence[TextLine]
        The lines of text of one page.

    Returns
    -------
    list[DepthScale]
        The scales, the likeliest first; empty if the page has none. The
        numbers are taken column by column: in each column, those on the
        line through two of its numbers that holds the most, with the depth
        growing down the page; a number of the column that is off its line
        (a sample number, a stray figure) takes no part. Columns drawn on
        one line are one scale (see :func:`_drawn_with`), and each scale is
        the least-squares fit to its labels. A scale that is not a chance
        (see :func:`_is_not_a_chance`) comes before one that may be, and then
        the one with more labels. But of scales drawn alike, with at least
        half the labels of the first, one whose depths are less by five
        metres or more comes first: the other counts from another datum.
    """
    numbers = [
        (line, float(match.group(1)))
        for line in lines
        if line.across and (match := _LABEL.fullmatch(line.text))
    ]
    of_columns: list[list[tuple[float, float]]] = []
    with_strays: list[list[tuple[float, float]]] = []
    # The labels of a scale may line up by their left ends, their middles or
    # their right ends: the numbers are put into columns each way, in that
    # order.
    by_left_ends = [(line.x0, line.middle, value) for line, value in numbers]
    by_middles = [
        ((line.x0 + line.x1) / 2, line.middle, value) for line, value in numbers
    ]
    by_right_ends = [(line.x1, line.middle, value) for line, value in numbers]
    for placed in (by_left_ends, by_middles, by_right_ends):
        for column in _columns(placed):
            found = _labels_on_one_line(column)
            if found is not None and found.labels not in of_columns:
                of_columns.append(found.labels)
                if len(found.labels) < len(column):
                    with_strays.append(found.labels)
    scales: list[DepthScale] = []
    for column in of_columns:
        scale = _scale_of(_drawn_with(column, of_columns), with_strays)
        if scale not in scales:
            scales.append(scale)
    scales.sort(key=lambda scale: (_is_not_a_chance(scale), scale.labels), reverse=True)
    if not scales:
        return []
    best = scales[0]
    # A log may carry a second column that counts from another datum (a
    # level, or a depth below a mark above the ground): it is drawn like the
    # depths, and has greater numbers. So a scale drawn like the best one,
    # with at least half its labels, as sure, and with numbers less by
    # _ANOTHER_DATUM_M or more, may be the depths below the ground.
    may_be_from_the_ground = [best]
    for scale in scales[1:]:
        if (
            _are_drawn_alike(scale, best)
            and 2 * scale.labels >= best.labels
            and _is_not_a_chance(scale) >= _is_not_a_chance(best)
            and best.depth(0.0) - scale.depth(0.0) >= _ANOTHER_DATUM_M
        ):
            may_be_from_the_ground.append(scale)
    # Of those, the one that begins shallowest, then the one with more labels.
    from_the_ground = min(
        may_be_from_the_ground, key=lambda scale: (scale.shallowest, -scale.labels)
    )
    return [
        from_the_ground,
        *(scale for scale in scales if scale is not from_the_ground),
    ]


def _are_drawn_alike(scale: DepthScale, other: DepthScale) -> bool:
    """Say whether two scales are drawn at one size.

    Parameters
    ----------
    scale : DepthScale
        A scale.
    other : DepthScale
        Another scale.

    Returns
    -------
    bool
        True if their slopes differ by no more than a fiftieth; or if the
        labels of the first stand so close together that, drawn at the size
        of the other, its first and its last label would stand no more than
        twice the miss allowed to a label from where they do (the slope
        through two labels half a metre apart is known to a twentieth at
        best).
    """
    span = scale.deepest - scale.shallowest
    return (
        abs(scale.slope - other.slope) <= _SAME_SLOPE * abs(other.slope)
        or abs(span / abs(scale.slope) - span / abs(other.slope)) <= 2 * _ON_THE_LINE_PT
    )


def _drawn_with(
    column: list[tuple[float, float]], of_columns: list[list[tuple[float, float]]]
) -> set[tuple[float, float]]:
    """Gather the labels of the columns that are drawn on the line of one column.

    Parameters
    ----------
    column : list[tuple[float, float]]
        The labels of one column that lie on one line, each as its height
        and its depth.
    of_columns : list[list[tuple[float, float]]]
        The same for every column of the page.

    Returns
    -------
    set[tuple[float, float]]
        The labels of the column and of every other column whose labels all
        lie on the least-squares line of the column, once the other column
        is moved up or down as a whole by a few points: a log may label
        whole metres in one column, set on their lines, and the depths of
        its layers in another, set above theirs.
    """
    slope, depth_at_foot = _least_squares(column)
    together = set(column)
    for other in of_columns:
        misses = [
            (depth_at_foot + slope * height - depth) / slope for height, depth in other
        ]
        set_apart = statistics.median(misses)
        if abs(set_apart) <= _COLUMNS_SET_APART_PT and all(
            abs(miss - set_apart) <= _ON_THE_LINE_PT for miss in misses
        ):
            together.update(other)
    return together


def _scale_of(
    labels: set[tuple[float, float]], with_strays: list[list[tuple[float, float]]]
) -> DepthScale:
    """Make the scale through labels.

    Parameters
    ----------
    labels : set[tuple[float, float]]
        Labels, each as its height and its depth, of two depths or more.
    with_strays : list[list[tuple[float, float]]]
        The labels of each column of the page that holds a number off the
        line of its labels.

    Returns
    -------
    DepthScale
        The least-squares line through the labels, with what the labels
        say of it.
    """
    slope, depth_at_foot = _least_squares(sorted(labels))
    depths = sorted({depth for _height, depth in labels})
    steps = [b - a for a, b in itertools.pairwise(depths)]
    return DepthScale(
        slope=slope,
        depth_at_foot=depth_at_foot,
        labels=len(depths),
        shallowest=depths[0],
        deepest=depths[-1],
        step=statistics.median(steps),
        widest_step=max(steps),
        even=max(steps) - min(steps) <= _SAME_STEP_M,
        whole=not any(labels.issuperset(column) for column in with_strays),
    )


def _is_not_a_chance(scale: DepthScale) -> bool:
    """Say whether the labels of a scale are too many or too even to be a chance.

    Parameters
    ----------
    scale : DepthScale
        A scale found on a page.

    Returns
    -------
    bool
        True for a scale of five labels or more, or of three or more at
        even steps. A few numbers of a table can chance to lie on a line.
    """
    return scale.labels >= _LABELS_OF_A_SURE_SCALE or (
        scale.even and scale.labels >= _FEWEST_LABELS
    )


def _columns(
    numbers: list[tuple[float, float, float]],
) -> list[list[tuple[float, float]]]:
    """Put the numbers of a page into columns.

    Parameters
    ----------
    numbers : list[tuple[float, float, float]]
        Each number as its place across the page, its height and its value.

    Returns
    -------
    list[list[tuple[float, float]]]
        The columns of two numbers or more, each number as its height and
        its value, from the top of the page down. A number belongs to the
        column of the number nearest to it across the page if it stands
        within a few points of it.
    """
    columns: list[list[tuple[float, float, float]]] = []
    for number in sorted(numbers):
        if columns and number[0] - columns[-1][-1][0] <= _SAME_COLUMN_PT:
            columns[-1].append(number)
        else:
            columns.append([number])
    return [
        sorted(((height, value) for _across, height, value in column), reverse=True)
        for column in columns
        if len(column) >= _FEWEST_LABELS_WITH_SUPPORT
    ]


class _LabelsOnALine(NamedTuple):
    """The numbers of a column that lie on one line (see :func:`_labels_on_one_line`)."""

    quality: tuple[int, float]
    """How good the line is: the number of different values on it, then the
    greatest distance of one of them from the line, in points, made negative.
    The better line compares greater."""

    labels: list[tuple[float, float]]
    """The numbers on the line, each as its height and its value."""


def _labels_on_one_line(
    column: list[tuple[float, float]],
) -> _LabelsOnALine | None:
    """Find the numbers of a column that lie on one line of depth against height.

    Parameters
    ----------
    column : list[tuple[float, float]]
        The numbers of a column, each as its height and its value, from the
        top of the page down.

    Returns
    -------
    _LabelsOnALine or None
        The numbers on the line that holds the most different values, among
        the lines through two numbers of the column on which the value grows
        down the page; with them, how good the line is: the number of
        different values on it, then the greatest distance of one of them
        from the line, in points, made negative. None if no line holds
        three different values; but a column of two numbers in all, the
        lower the greater, gives its two (a page may show so little of a
        log that it has two labels, and such a scale counts only with the
        support of a page beside it).
    """
    if len(column) == _FEWEST_LABELS_WITH_SUPPORT:
        (height, value), (other_height, other_value) = column
        if height - other_height >= _LABELS_APART_PT and other_value > value:
            return _LabelsOnALine((_FEWEST_LABELS_WITH_SUPPORT, 0.0), list(column))
        return None
    best: _LabelsOnALine | None = None
    for first, (height, value) in enumerate(column):
        for other_height, other_value in column[
            first + 1 : first + 1 + _LABELS_TRIED_BELOW
        ]:
            if height - other_height < _LABELS_APART_PT or other_value <= value:
                continue
            slope = (value - other_value) / (height - other_height)
            depth_at_foot = value - slope * height
            misses = [
                (abs((slope * h + depth_at_foot - v) / slope), (h, v))
                for h, v in column
            ]
            on_the_line = [number for miss, number in misses if miss <= _ON_THE_LINE_PT]
            different = len({v for _h, v in on_the_line})
            if different < _FEWEST_LABELS:
                continue
            quality = (
                different,
                -max(miss for miss, _ in misses if miss <= _ON_THE_LINE_PT),
            )
            if best is None or quality > best.quality:
                best = _LabelsOnALine(quality, on_the_line)
    return best


def _least_squares(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Fit a straight line to points.

    Parameters
    ----------
    points : list[tuple[float, float]]
        Each point as its height and its depth; at least two heights differ.

    Returns
    -------
    tuple[float, float]
        The slope and the depth at height zero of the line that fits the
        points best.
    """
    count = len(points)
    mean_height = sum(height for height, _ in points) / count
    mean_depth = sum(depth for _, depth in points) / count
    slope = sum(
        (height - mean_height) * (depth - mean_depth) for height, depth in points
    ) / sum((height - mean_height) ** 2 for height, _ in points)
    return slope, mean_depth - slope * mean_height


@dataclasses.dataclass(frozen=True)
class SptReading:
    """An SPT result printed on a log page.

    Where the test is cannot be read from one place of its text on every
    log: one template sets the top of the text at the top of the test,
    another the middle of the text at the middle of the test, and a block of
    text can hold other things above the test. So three places are kept
    (see :func:`depths_of_tests`).
    """

    blows: int
    """The blow count printed for the test."""

    depth: float
    """The depth, in metres, at which the lines of the test itself begin."""

    top_of_block: float
    """The depth, in metres, at which the block of text of the test begins."""

    middle_of_block: float
    """The depth, in metres, of the middle of the block of text of the test."""

    stated_depth: float | None
    """The depth, in metres, that the text of the test itself gives, if any."""

    refusal_as_written: str | None = None
    """The count as the log writes it, if the log says that the test was
    refused (see :func:`_refusal_as_written`); None if it does not."""


@dataclasses.dataclass(frozen=True)
class SoilLayer:
    """A soil description printed on a log page."""

    top: float
    """The depth, in metres, of the top of the layer: where the description
    begins on its page, or the depth the description itself begins with."""

    soil_types: frozenset[str]
    """The soil types the description names."""

    bottom: float | None = None
    """The depth, in metres, of the bottom of the layer, if the description gives it."""


@dataclasses.dataclass(frozen=True)
class Page:
    """What one page of a PDF file gives of a borehole log."""

    number: int
    """The number of the page in its file, from one."""

    scale: DepthScale | None
    """The depth scale of the page; None if it has none, and then it gives nothing."""

    tests: tuple[SptReading, ...]
    """The SPT results within the scale, in order of depth."""

    layers: tuple[SoilLayer, ...]
    """The soil descriptions within the scale, in order of depth."""

    left_out: int
    """How many SPT results and soil descriptions stand outside the scale."""


def _read_against(
    number: int, lines: Sequence[TextLine], scale: DepthScale | None
) -> Page:
    """Read the SPT results and the soil descriptions of a page against a scale.

    Parameters
    ----------
    number : int
        The number of the page in its file, from one.
    lines : Sequence[TextLine]
        The lines of text of the page.
    scale : DepthScale or None
        The depth scale of the page, if it has one.

    Returns
    -------
    Page
        What the page gives; nothing without a scale. Each blow count is an
        SPT result, at the depth
        where the text of its test begins: the line of the count, or the
        first of the lines of blows that stand directly above it in its
        block of text when the block gives the blows before the count. Each
        block of text that names a soil type is a soil description, at the
        depth where the block begins; a block that is a list of descriptions,
        each beginning with the depths of its layer, gives one description
        for each, at those depths. A result or a description that the
        scale of the page does not cover (see :meth:`DepthScale.covers`) is
        left out and counted, and so is one that stands under the line
        that tells the end of the borehole; one a little above the ground
        is put at the ground. Where the blows of a test are set up the
        page directly above its count, the test begins where they begin.
    """
    if scale is None:
        return Page(number, None, (), (), 0)
    blocks: dict[int, list[TextLine]] = {}
    for line in lines:
        if line.across:
            blocks.setdefault(line.block, []).append(line)
    blows_up_the_page = [
        line
        for line in lines
        if not line.across and _BLOWS_UP_THE_PAGE.fullmatch("".join(line.text.split()))
    ]
    end = _end_of_the_borehole(lines, scale)

    def is_of_the_log(depth: float, under_the_end: float) -> bool:
        return scale.covers(depth) and (end is None or depth <= end + under_the_end)

    tests: list[SptReading] = []
    layers: list[SoilLayer] = []
    left_out = 0
    for block in blocks.values():
        from_the_top = sorted(block, key=lambda line: -line.y1)
        for first, blows, stated_depth, refusal_as_written in _tests_of(from_the_top):
            # The blows of a test may stand up the page beside its drive,
            # with the count under them: the test begins where they begin.
            above = _directly_above(first, blows_up_the_page)
            begins = first.y1 if above is None else above.y1
            top_of_block = max(from_the_top[0].y1, begins)
            depth = scale.depth(begins)
            if is_of_the_log(depth, _TEST_UNDER_THE_END_M):
                tests.append(
                    SptReading(
                        blows,
                        max(depth, 0.0),
                        scale.depth(top_of_block),
                        scale.depth((top_of_block + from_the_top[-1].y0) / 2),
                        stated_depth,
                        refusal_as_written,
                    )
                )
            else:
                left_out += 1
        for height, depths, text in _descriptions_of(from_the_top):
            soil_types = frozenset(extract_soil_report(text))
            if not soil_types:
                continue
            top, bottom = depths or (scale.depth(height), None)
            if is_of_the_log(top, _UNDER_THE_END_M):
                layers.append(SoilLayer(max(top, 0.0), soil_types, bottom))
            else:
                left_out += 1
    return Page(
        number,
        scale,
        tuple(sorted(tests, key=lambda test: test.depth)),
        tuple(sorted(layers, key=lambda layer: layer.top)),
        left_out,
    )


# The blows of a test set up the page: a run of figures, "010000".
_BLOWS_UP_THE_PAGE = re.compile(r"[\d/,]{2,}")
# Blows set up the page stand no further than this, in points, above the
# line of their count. Set by hand.
_BLOWS_ABOVE_THEIR_COUNT_PT = 6.0
# Where a log says that its borehole ends, with the depth after the words:
# "EOH @ 15.70 m", "End of borehole at 15.65mbgl", "End of hole (15mbgl)".
# "Cased from 10.5 m to end of hole" is a remark, not the end.
_END_OF_THE_BOREHOLE = re.compile(
    r"(?:(?<!to\s)\bend\s+of\s+(?:bore\s*hole|hole|log|drilling)\b|\bEO[HB]\b"
    r"|\b(?:bore\s*hole|hole)\s+terminated\b|\bterminated\b)"
    r"[^\d]{0,20}(\d{1,3}(?:\.\d{1,2})?)\s*m",
    re.IGNORECASE,
)
# The words of the end of a borehole stand within this, in metres, of the
# depth they give; and a description may begin this far under them. The
# text of a test stands up to some 0.6 m below the top of the test, so a
# test at the end of the borehole may stand further under them. All three
# set by hand.
_END_STANDS_WITHIN_M = 1.0
_UNDER_THE_END_M = 0.3
_TEST_UNDER_THE_END_M = 0.75


def _directly_above(line: TextLine, others: Sequence[TextLine]) -> TextLine | None:
    """Find the text that stands directly above a line.

    Parameters
    ----------
    line : TextLine
        A line of text.
    others : Sequence[TextLine]
        Other text of the page.

    Returns
    -------
    TextLine or None
        Of the others that stand over the line and end no more than a few
        points above it, the nearest; None if there is none.
    """
    over = [
        other
        for other in others
        if other.x0 < line.x1
        and other.x1 > line.x0
        and -_ON_THE_LINE_PT <= other.y0 - line.y1 <= _BLOWS_ABOVE_THEIR_COUNT_PT
    ]
    return min(over, key=lambda other: other.y0 - line.y1, default=None)


def _end_of_the_borehole(lines: Sequence[TextLine], scale: DepthScale) -> float | None:
    """Find the depth at which a page says its borehole ends.

    Parameters
    ----------
    lines : Sequence[TextLine]
        The lines of text of the page.
    scale : DepthScale
        The depth scale of the page.

    Returns
    -------
    float or None
        The depth at which the deepest line that tells the end of the
        borehole stands ("EOH @ 15.70 m"), if the line gives the depth of
        the end after its words and stands within a metre of it; a note of
        the end elsewhere on the page does not count. None if the page has
        no such line.
        What stands under the end is a key or a footer.
    """
    ends = []
    for line in lines:
        told = _END_OF_THE_BOREHOLE.search(line.text) if line.across else None
        if told is None:
            continue
        stands_at = scale.depth(line.y1)
        if (
            scale.covers(stands_at)
            and abs(float(told.group(1)) - stands_at) <= _END_STANDS_WITHIN_M
        ):
            ends.append(stands_at)
    return max(ends, default=None)


# A blow count: "N = 42", "N>50", "N>=50", "N*=8", "n = 6", and the same
# with "Nc", "S" or "Sc" (a test with a solid cone). No letter may stand
# before the letter of the count, so that "min = 5" is not a count; a
# figure may ("1/0//3/6/6/6/7N=22").
_COUNT = re.compile(
    r"(?<![A-Za-z])(?:[Nn]c?|Sc?)\*?\s*(?P<sign>>=|=>|=|>)\s*(?P<blows>\d+)"
)
# The blows of the six increments of a test after the sign of its count,
# with no total: "N = 1,3/4,5,5,5", two of the seating drive and four of
# the main drive.
_INCREMENTS = re.compile(r"\d+(?:\s*[,/]\s*\d+){5}(?![\d.]|\s*[,/=+]\s*\d)")
# What a log may write right after the figure of a count to say that the
# drive stopped short: a plus, "or more" ("50+"; a plus before another
# figure adds increments up), or the length the blows were given for
# ("50/75mm", "50 for 75 mm", and "50/75" without its unit).
_OR_MORE = re.compile(r"\s*\+(?!\s*\d)")
_FOR_A_LENGTH = re.compile(r"\s*(?:/|for)\s*\d+\s*mm", re.IGNORECASE)
# "N=50/75" gives the blows for 75 mm where the count is that of a refusal,
# 50 or more; after a smaller count the figure after the slash can be
# another thing. A length of the whole main drive is no refusal.
_LENGTH_WITHOUT_A_UNIT = re.compile(r"\s*/\s*(\d+)(?![\d.]|\s*(?:mm|cm|m)\b)")
# A line that holds blows and nothing else: "2/3//3/3/4/4", "(20,30 for
# 50mm)", "450mm".
_BLOWS = re.compile(r"(?=.*\d)(?:[\d\s/,()+.\-]|for|mm)+")
# The sign of a count, with or without its figure: on another line of a
# test, the line of the next test ("N = Refusal", whose count is a word).
_SIGN_OF_A_COUNT = re.compile(r"(?<![A-Za-z])(?:[Nn]c?|Sc?)\*?\s*(?:>=|=>|=|>)")
# Of the words that tell a refusal (see counts.says_refused), those another
# line of a test may give: blows for a length in millimetres that is not the
# 300 mm of a main drive nor the 450 mm of a whole test, and the refusal
# named. A plus or a sign "more than" there is not of the test's count.
# The two copy parts of _SAYS_REFUSED in geotech_extract/borehole/counts.py:
# change them together, or a new word of refusal is read in one place and
# missed in the other.
_A_LENGTH = re.compile(r"(?:for|/)\s*(?!(?:300|450)\s*mm)\d+\s*mm", re.IGNORECASE)
_A_REFUSAL_NAMED = re.compile(r"refus|\bref\b|bounc", re.IGNORECASE)
# The total of a drive with its length: "50 blows for 160mm".
_A_TOTAL = re.compile(
    r"(?P<blows>\d+)\s*blows?\s*for\s*(?P<length>\d+)\s*mm", re.IGNORECASE
)
# Of the lines of a test's blows: a length in millimetres ("for 20mm",
# "/15mm", "(for 25 mm)", "160mm"), never blows; the two slashes that end
# the seating drive ("27//"); and a figure of blows.
_PART_OF_A_DRIVE = re.compile(
    r"(?:(?:\(\s*)?for\s*|/\s*)?(?P<length>\d+)\s*mm|(?P<seated>//)|(?P<blows>\d+)",
    re.IGNORECASE,
)
# The logs write a seating drive before "//" as one figure (its whole 150
# mm), two (75 mm each) or six (25 mm each); another number gives a drive
# that cannot be read (commit fe3e56e).
_FIGURES_OF_A_SEATING_DRIVE = (1, 2, 6)
# A line of words that belong to a test: "SOLID", "SPT", "450mm penetration",
# "Self Pen." (a test that sank under the weight of the rods).
# The code of another sample ("FC@1.4m", "PSD4.3") is not such a line.
_WORDS_OF_A_TEST = re.compile(
    r"(?:\b(?:solid|cone|spt|ss|sc|s|c|n|split|spoon|sampler|raymond|type|for|mm"
    r"|blows|pen|penetration|seating|refusal|effective|self|weight|own|rods?"
    r"|hammer)\b|[\d\s/,()+.\-:;=*])+",
    re.IGNORECASE,
)
# A figure in metres: "1.40m", not "450mm".
_METRES = r"(?<![\d.])(\d{1,3}(?:\.\d{1,2})?)\s*m\b"
# The depth of a test on the line of its count: "N = 13 (S) 1.40m",
# "1.5m: N=50 for 20mm".
_DEPTH_BESIDE_THE_COUNT = re.compile(_METRES)
# The depth of a test on another of its lines: "Depth: 1.00m", "SPT at
# 3.0m", "Solid SPT @3m", or the figure alone, "@1.5m". A figure after the
# code of another sample ("FC@1.4m") is the depth of that sample.
_DEPTH_OF_THE_TEST = re.compile(
    r"(?:(?:solid\s+)?spt(?:_?s[cs])?\s*(?:\([sc]\))?\s*(?:at|@|:)?|depth\s*:?|at|@)\s*"
    + _METRES,
    re.IGNORECASE,
)
_DEPTH_ALONE = re.compile(r"@?\s*" + _METRES)


def blow_count(text: str) -> int | None:
    """Read the blow count of an SPT from a line of text.

    Parameters
    ----------
    text : str
        A line of text of a log.

    Returns
    -------
    int or None
        The number after ``N =``, ``N >`` or ``N >=`` (or ``n``, ``N*``,
        ``Nc``, ``S``, ``Sc``), or None if the line has no such count.
        Where ``N =`` is followed by the blows of six increments
        and no total, the blows of the main drive that they give, read as
        those of an AGS file are (see
        :func:`geotech_extract.borehole.increments.read_drive`: the last
        four, each of 75 mm); and None where six such figures cannot be the
        increments of one test, which the ground stops at 50 blows (a
        seating drive of 50 blows or more, a main drive of more than 50):
        the line does not let the count be known.
    """
    match = _COUNT.search(text)
    if match is None:
        return None
    listed = _INCREMENTS.match(text, match.start("blows"))
    if match["sign"] == "=" and listed is not None:
        figures = [int(figure) for figure in re.findall(r"\d+", listed.group())]
        drive = read_drive(figures, ())
        if (
            drive is None
            or drive.n_value is None
            or sum(figures[:2]) >= BLOWS_OF_A_REFUSAL
            or drive.n_value > BLOWS_OF_A_REFUSAL
        ):
            return None
        return drive.n_value
    return int(match["blows"])


def _refusal_as_written(
    count_line: str, above: Sequence[str] = (), under: Sequence[str] = ()
) -> str | None:
    """Read whether the lines of a test say that the test was refused.

    Parameters
    ----------
    count_line : str
        The line of the test's count.
    above : Sequence[str]
        The other lines of the test above its count that the reader ties to
        it: the lines of blows, of its depth or of words of a test directly
        above a count given last, up to a line with the sign of another
        count.
    under : Sequence[str]
        The same directly under a count given first.

    Returns
    -------
    str or None
        The count as the line writes it, from a ``>`` before its figure to
        what follows the figure (``>50``, ``50+``, ``50/75mm``, ``50 for 75
        mm``, ``50/75``), if the test was refused. The test was refused if
        one of these holds, tried in this order:

        1. the count is 50 or more and the figure after a slash, without a
           unit, is less than the 300 mm of a main drive;
        2. the line of its count says so in the words that tell a refusal
           in an AGS file (see
           :func:`geotech_extract.borehole.counts.says_refused`);
        3. the test's lines give the total of its main drive short of
           300 mm (see :func:`_the_total_of_the_main_drive_is_short`);
        4. the test's other lines say so (see
           :func:`_the_other_lines_tell_a_refusal`).

        None otherwise: a count of 50 or more without such words is kept as
        written.
    """
    match = _COUNT.search(count_line)
    if match is None:
        return None
    after = count_line[match.end() :]
    # The first of these marks that follows the count: a plus or "or more",
    # a length with its unit, or a length without one.
    mark = None
    for pattern in (_OR_MORE, _FOR_A_LENGTH, _LENGTH_WITHOUT_A_UNIT):
        mark = pattern.match(after)
        if mark is not None:
            break
    # The line of the count gives its blows for a length short of the main
    # drive, without a unit ("N=25/15").
    short_on_its_line = (
        mark is not None
        and mark.re is _LENGTH_WITHOUT_A_UNIT
        and int(mark[1]) < MAIN_DRIVE_MM
    )
    stopped_short = short_on_its_line and int(match["blows"]) >= BLOWS_OF_A_REFUSAL
    # The lines of the test in their order down the page, the count's line
    # from after its figure.
    in_order = [*above, after, *under]
    if not (
        stopped_short
        or says_refused(count_line)
        or _the_total_of_the_main_drive_is_short(in_order)
        or _the_other_lines_tell_a_refusal(
            blow_count(count_line) or 0, short_on_its_line, in_order, [*above, *under]
        )
    ):
        return None
    start = match.start("sign") if ">" in match["sign"] else match.start("blows")
    return count_line[start : match.end() + (0 if mark is None else mark.end())]


def _the_other_lines_tell_a_refusal(
    count: int, short_on_its_line: bool, in_order: Sequence[str], others: Sequence[str]
) -> bool:
    """Say whether the lines of a test other than its count's tell that it was refused.

    Parameters
    ----------
    count : int
        The test's count.
    short_on_its_line : bool
        Whether the line of the count gives its blows for a length short of
        the main drive, without a unit (``N=25/15``).
    in_order : Sequence[str]
        The lines of the test that the reader ties to it, the count's line
        given from after its figure, in their order down the page.
    others : Sequence[str]
        The same without the count's line.

    Returns
    -------
    bool
        Of the words that tell a refusal (see
        :func:`geotech_extract.borehole.counts.says_refused`), another line
        gives two, read in this order:

        1. Blows for a length in millimetres, on a line that is not the
           seating drive's (one that ends ``//`` says nothing of the main
           drive): the test's blows by increment (see :func:`_drive_of`)
           are read as those of an AGS file are. Its count is kept where
           they make a whole main drive whose blows are the count, where
           the count and the blows are 0 (a test with no blows was not
           stopped by the ground), and where they cannot be read as one
           drive and the count is below the 50 blows that stop a test; a
           drive they show stopped short, or stopped before its main drive,
           is no complete N value, whatever its blows, and the test is told
           refused (the result of a PDF log has no other way to say it).
        2. A refusal named: the test is told refused if its count reaches
           50, or the line of its count gives a short length.
    """
    said = [line for line in others if says_refused(line)]
    lengths = [
        line
        for line in said
        if _A_LENGTH.search(line) and not line.rstrip().endswith("//")
    ]
    if lengths:
        drive, blows = _drive_of(in_order)
        if (
            drive is not None
            and drive.outcome == COMPLETE
            and drive.main_blows == count
        ) or (blows == count == 0):
            return False
        if blows > 0 and drive is not None and drive.outcome in (SHORT, NO_MAIN_DRIVE):
            return True
        # Increments that cannot be read as one drive.
        if count >= BLOWS_OF_A_REFUSAL:
            return True
    named = any(_A_REFUSAL_NAMED.search(line) for line in said)
    return named and (count >= BLOWS_OF_A_REFUSAL or short_on_its_line)


def _the_total_of_the_main_drive_is_short(in_order: Sequence[str]) -> bool:
    """Say whether a test's lines give the total of its main drive, short of 300 mm.

    Parameters
    ----------
    in_order : Sequence[str]
        The lines of the test that the reader ties to it, in their order
        down the page.

    Returns
    -------
    bool
        True if the lines give a total of blows with its length, ``50
        blows for 160mm`` (on one line or over several), whose blows are
        those of the main drive that the test's other figures give by
        increment (see :func:`_drive_of`) and whose length is less than the
        300 mm of a main drive: the main drive stopped short, whatever
        figure the count gives.
    """
    spans = []
    start = 0
    for line in in_order:
        spans.append((start, start + len(line)))
        start += len(line) + 1
    total = _A_TOTAL.search(" ".join(in_order))
    if total is None or int(total["length"]) >= MAIN_DRIVE_MM:
        return False
    drive, _blows = _drive_of(
        [
            line
            for line, (begins, ends) in zip(in_order, spans, strict=True)
            if not (total.start() <= begins and ends <= total.end())
        ]
    )
    return (
        drive is not None
        and drive.main_blows is not None
        and drive.main_blows == int(total["blows"]) > 0
    )


@dataclasses.dataclass
class _Figure:
    """A figure of blows on the lines of a test (see :func:`_drive_of`)."""

    blows: int
    """The blows."""

    length: int | None = None
    """The length in millimetres written after it, if any."""

    ends_the_seating_drive: bool = False
    """Whether ``//`` follows it, which ends the seating drive."""


def _drive_of(lines: Sequence[str]) -> tuple[Drive | None, int]:
    """Read the drive that the blows by increment of a test's lines make.

    Parameters
    ----------
    lines : Sequence[str]
        The lines of a test, in their order down the page; only those that
        hold blows and nothing else are read.

    Returns
    -------
    tuple[Drive | None, int]
        What the increments say, read as those of an AGS file are (see
        :func:`geotech_extract.borehole.increments.read_drive`), and the
        blows of all of them. Each figure is an increment of 75 mm, or of
        the length written after it (``6 for 20mm``, ``25/15mm``, ``8 (for
        25 mm)``, or on the next line, ``160mm``); a length is never blows,
        and one that comes after another or with no figure before it is not
        read. A single
        figure before ``//`` is the whole seating drive of 150 mm; two or
        six figures before ``//`` share the 150 mm of the seating drive,
        and each figure of the main drive is an increment of the same
        length (six figures, 25 mm each); without ``//``, three figures in
        all are increments of 150 mm. None and 0 for lines without a
        figure of blows; None and their blows for another number of
        figures before ``//``, a form the logs do not have.
    """
    of_blows = " ".join(line for line in lines if _BLOWS.fullmatch(line.strip()))
    found: list[_Figure] = []
    for part in _PART_OF_A_DRIVE.finditer(of_blows):
        if part["blows"] is not None:
            found.append(_Figure(int(part["blows"])))
        elif not found:
            continue
        elif part["seated"] is not None:
            found[-1].ends_the_seating_drive = True
        elif found[-1].length is None:
            # A length is that of the figure before it, on its line or the
            # line above; one that has its own, or no figure before it, is
            # not read.
            found[-1].length = int(part["length"])
    if not found:
        return None, 0
    # The place of the figure that ends the seating drive, if one does.
    seated_at = None
    for place, figure in enumerate(found):
        if figure.ends_the_seating_drive:
            seated_at = place
            break
    blows = [figure.blows for figure in found]
    if seated_at is not None and seated_at + 1 not in _FIGURES_OF_A_SEATING_DRIVE:
        return None, sum(blows)
    # The length of each figure that has none written after it.
    if seated_at is not None and seated_at > 0:
        # Two or six figures share the seating drive.
        step = SEATING_DRIVE_MM / (seated_at + 1)
    elif seated_at is None and len(found) == 3:
        # Three figures without "//": each is a drive of 150 mm.
        step = SEATING_DRIVE_MM
    else:
        step = USUAL_INCREMENT_MM
    lengths = []
    for place, figure in enumerate(found):
        if figure.length is not None:
            lengths.append(figure.length)
        elif seated_at == 0 and place == 0:
            # One figure before "//" is the whole seating drive.
            lengths.append(SEATING_DRIVE_MM)
        else:
            lengths.append(step)
    return read_drive(blows, lengths), sum(blows)


def _depth_on_another_line(text: str) -> float | None:
    """Read the depth of a test from a line of its text other than its count's.

    Parameters
    ----------
    text : str
        A line of text, without the blanks around it.

    Returns
    -------
    float or None
        The figure in metres that the line gives after ``Depth``, ``SPT``,
        ``at`` or ``@`` at its start, or that is all the line holds; None if
        the line gives no depth in one of those forms.
    """
    match = _DEPTH_OF_THE_TEST.match(text) or _DEPTH_ALONE.fullmatch(text)
    return float(match.group(1)) if match else None


class _TestInABlock(NamedTuple):
    """An SPT result found in a block of text (see :func:`_tests_of`)."""

    first_line: TextLine
    """The first of the lines of the test."""

    blows: int
    """The blow count."""

    stated_depth: float | None
    """The depth that the lines of the test give, if they give one."""

    refusal_as_written: str | None
    """The count as the line writes it, if the test was refused."""


def _tests_of(
    from_the_top: list[TextLine],
) -> Iterator[_TestInABlock]:
    """Find the SPT results in one block of text.

    Parameters
    ----------
    from_the_top : list[TextLine]
        The lines of the block, the highest on the page first.

    Yields
    ------
    _TestInABlock
        For each line with a blow count: the first of the lines of its
        test, the count, the depth that the lines of
        the test give, if they give one, and the count as the line writes
        it if the test was refused (see :func:`_refusal_as_written`). Where
        the first line of the block
        that belongs to a test is a count, the lines of each test are those
        from its count down to the next count. Otherwise the block gives
        each count last, and the lines of a test are its count and the
        lines directly above it that hold blows, a depth of the test or
        words of a test. Whether the test was refused is read from the line
        of its count and from those of its other lines that hold blows, a
        depth of the test or words of a test and stand directly above or
        under the count.
    """
    texts = [line.text.strip() for line in from_the_top]
    counts = [blow_count(text) for text in texts]
    depths = [
        None if count is not None else _depth_on_another_line(text)
        for text, count in zip(texts, counts)
    ]
    of_a_test = [
        count is not None
        or depth is not None
        or _BLOWS.fullmatch(text) is not None
        or _WORDS_OF_A_TEST.fullmatch(text) is not None
        for text, count, depth in zip(texts, counts, depths)
    ]
    with_a_count = [place for place, count in enumerate(counts) if count is not None]
    if not with_a_count:
        return
    count_comes_first = of_a_test.index(True) == with_a_count[0]
    for number, place in enumerate(with_a_count):
        if count_comes_first:
            first = place
            end = (
                with_a_count[number + 1]
                if number + 1 < len(with_a_count)
                else len(texts)
            )
        else:
            first = place
            floor = with_a_count[number - 1] if number else -1
            while first - 1 > floor and of_a_test[first - 1]:
                first -= 1
            end = place + 1
        beside_the_count = _DEPTH_BESIDE_THE_COUNT.search(texts[place])
        stated = (
            float(beside_the_count.group(1))
            if beside_the_count
            else next((depth for depth in depths[first:end] if depth is not None), None)
        )
        count = counts[place]
        assert count is not None
        # The lines read for a refusal end at the line of another test.
        above = place
        while above > first and not _SIGN_OF_A_COUNT.search(texts[above - 1]):
            above -= 1
        under = place + 1
        while (
            under < end
            and of_a_test[under]
            and not _SIGN_OF_A_COUNT.search(texts[under])
        ):
            under += 1
        yield _TestInABlock(
            first_line=from_the_top[first],
            blows=count,
            stated_depth=stated,
            refusal_as_written=_refusal_as_written(
                texts[place], texts[above:place], texts[place + 1 : under]
            ),
        )


# A description that begins with the depths of its layer: "0.65m - 0.90m
# Sandy GRAVEL".
_LISTED = re.compile(
    r"(\d{1,3}(?:\.\d{1,2})?)\s*m\s*[-\u2013]\s*(\d{1,3}(?:\.\d{1,2})?)\s*m\b"
)


def _descriptions_of(
    from_the_top: list[TextLine],
) -> Iterator[tuple[float, tuple[float, float] | None, str]]:
    """Find the descriptions in one block of text.

    Parameters
    ----------
    from_the_top : list[TextLine]
        The lines of the block, the highest on the page first.

    Yields
    ------
    tuple[float, tuple[float, float] | None, str]
        For each description: the height on the page at which it begins, the
        depths of the top and the bottom of its layer if it begins with
        them, and its text. A block whose first line begins with the depths
        of a layer is a list: each line that begins so starts a description.
        Any other block is one description; a note with a depth further
        down it ("2.9m- organic fragments") does not part it, since the text
        after such a note may be the description of the layer again.
    """
    ranges = [_layer_depths(line.text) for line in from_the_top]
    if ranges[0] is None:
        yield from_the_top[0].y1, None, " ".join(line.text for line in from_the_top)
        return
    starts = [place for place, depths in enumerate(ranges) if depths is not None]
    for place, end in zip(starts, [*starts[1:], len(from_the_top)]):
        yield (
            from_the_top[place].y1,
            ranges[place],
            " ".join(line.text for line in from_the_top[place:end]),
        )


def _layer_depths(text: str) -> tuple[float, float] | None:
    """Read the depths of a layer from the start of a line.

    Parameters
    ----------
    text : str
        A line of text.

    Returns
    -------
    tuple[float, float] or None
        The two depths in metres that the line begins with, joined by a
        dash, if the second is the greater; otherwise None.
    """
    match = _LISTED.match(text.strip())
    if match is None:
        return None
    top, bottom = float(match.group(1)), float(match.group(2))
    return (top, bottom) if bottom > top else None


# Most boreholes are tested at regular depths that are whole half metres
# (1.5, 3.0, 4.5 m ...): of the boreholes whose AGS file gives the depths,
# three in four, and in those 98 of 100 tests.
_REGULAR_DEPTHS_M = 0.5
# How far, in metres, a test may stand from a half metre and count as on it,
# once the tests of its log are moved as one. Set by hand.
_ON_A_REGULAR_DEPTH_M = 0.03
# The least number of tests on half metres, and the least share of the tests
# of a log, for the log to be moved onto them. A borehole tested at other
# regular depths (1.2, 2.7, 4.2 m ...) can have a few tests that seem to
# stand on half metres; one tested on half metres has nearly all there.
# Both set by hand.
_FEWEST_TESTS_ON_REGULAR_DEPTHS = 3
_SHARE_ON_REGULAR_DEPTHS = 0.8
# The offsets tried, in metres, are this far apart. Set by hand.
_OFFSET_STEP_M = 0.005
# A depth printed beside a test further than this, in metres, from where the
# test stands is another figure (a penetration). Set by hand.
_STATED_DEPTH_WITHIN_M = 1.0
# A log prints the depths of its tests if at least half its tests have one,
# and these lie one same distance from where the tests stand: within this
# of the usual distance, in metres, for this share of them. One figure in
# metres beside one test is not the log's way of giving depths. Both set by
# hand.
_PRINTED_DEPTHS_AGREE_M = 0.1
_SHARE_OF_PRINTED_DEPTHS_THAT_AGREE = 0.8
# Depths read off a page are given to this, in metres. Set by hand.
_READ_TO_M = 0.05


@dataclasses.dataclass(frozen=True)
class _Place:
    """A place of the text of a test that a log may set against the test."""

    name: str
    """What the place is, in words."""

    attribute: str
    """The attribute of :class:`SptReading` that holds it."""

    offsets: tuple[float, float]
    """The least and the greatest distance, in metres, it may stand below the top of its test."""

    usual_offset: float
    """The distance, in metres, at which a log sets it if it sets it on purpose."""


# The top of the text at the top of the test, or the middle of the text at
# the middle of the test's 0.45 m. Each range is one half metre wide, so
# that only one offset in it puts a test on a half metre.
_PLACES = (
    _Place("the top of its text", "depth", (-0.25, 0.25), 0.0),
    _Place("the top of its block of text", "top_of_block", (-0.25, 0.25), 0.0),
    _Place("the middle of its block of text", "middle_of_block", (0.0, 0.5), 0.225),
)


def depths_of_tests(tests: Sequence[SptReading]) -> tuple[list[float], str]:
    """Settle the depth of each SPT of one log.

    A page gives where the text of a test stands, not where the test is:
    the text may begin above the top of the test or below it, by a distance
    that is the same down a log and differs between templates.

    Parameters
    ----------
    tests : Sequence[SptReading]
        The tests of one log.

    Returns
    -------
    tuple[list[float], str]
        The depth of the top of each test, in metres, in the order given,
        and how the depths were settled, in words. A test keeps the depth
        that the log prints beside it. A test without one is moved by the
        distance that the printed depths lie from where their tests stand,
        if at least half the tests have a printed depth and these lie one
        same distance from where the tests stand. Otherwise the tests are
        moved as one so that the most of them stand on whole half metres,
        from the place of their text that puts the most there (see
        ``_PLACES``), if that is three tests or more and most of the log's;
        a place of the block of text is not tried where two tests share a
        block.
        Otherwise each depth is where the lines of the test begin, as read
        off the page.
    """
    if not tests:
        return [], ""
    printed = [_is_stated(test) for test in tests]
    if all(printed):
        return (
            [test.stated_depth for test in tests],
            "the depths that the log prints beside its tests",
        )
    by_their_places, how = _settled_by_their_places(tests)
    if not any(printed):
        return by_their_places, how
    distances = [
        test.depth - test.stated_depth for test, has in zip(tests, printed) if has
    ]
    usual = statistics.median(distances)
    if 2 * len(distances) >= len(tests) and sum(
        abs(distance - usual) <= _PRINTED_DEPTHS_AGREE_M for distance in distances
    ) >= _SHARE_OF_PRINTED_DEPTHS_THAT_AGREE * len(distances):
        by_their_places = [_read(test.depth - usual) for test in tests]
        how = (
            f"where the test stands, less the {usual:.2f} m that the printed "
            "depths lie from where their tests stand"
        )
    return (
        [
            test.stated_depth if has else depth
            for test, has, depth in zip(tests, printed, by_their_places)
        ],
        f"the depth that the log prints beside a test; for a test without one, {how}",
    )


class _Fit(NamedTuple):
    """How well one place of the text of a log's tests moves them onto half metres.

    Two fits compare as their fields in this order: the better fit puts
    more tests on half metres, then gives more different depths, then has
    an offset nearer the usual one.
    """

    on: int
    """How many tests then stand on a whole half metre."""

    different: int
    """How many different depths the tests then have."""

    closeness: float
    """The distance of the offset from the usual offset of the place, made negative."""


class _Settling(NamedTuple):
    """The best way found so far to move the tests of a log onto half metres."""

    fit: _Fit
    """How well it fits."""

    place: _Place
    """The place of the text of a test that is moved."""

    offset: float
    """The distance, in metres, taken off where each test stands."""

    depths: list[float]
    """The depth of each test, so moved."""


def _settled_by_their_places(tests: Sequence[SptReading]) -> tuple[list[float], str]:
    """Settle the depths of the tests of a log from where their text stands.

    Parameters
    ----------
    tests : Sequence[SptReading]
        The tests of one log, at least one.

    Returns
    -------
    tuple[list[float], str]
        The depth of each test and how the depths were settled, in words:
        moved as one onto whole half metres, or as read off the page (see
        :func:`depths_of_tests`).
    """
    best: _Settling | None = None
    for place in _PLACES:
        places = [getattr(test, place.attribute) for test in tests]
        if len(set(places)) < len(places):
            # Tests that share a block of text share its top and its middle.
            continue
        on, offset = _offset_onto_regular_depths(places, place.offsets)
        depths = [_on_a_regular_depth(stands_at - offset) for stands_at in places]
        fit = _Fit(on, len(set(depths)), -abs(offset - place.usual_offset))
        if best is None or fit > best.fit:
            best = _Settling(fit, place, offset, depths)
    if best is not None:
        if best.fit.on >= max(
            _FEWEST_TESTS_ON_REGULAR_DEPTHS, _SHARE_ON_REGULAR_DEPTHS * len(tests)
        ):
            how = (
                f"where each test stands by {best.place.name}, less {best.offset:.2f} m, "
                f"which puts {best.fit.on} of {len(tests)} tests on whole half metres"
            )
            return best.depths, how
    why = (
        "too few tests to move as one"
        if len(tests) < _FEWEST_TESTS_ON_REGULAR_DEPTHS
        else "the tests are on no regular depths"
    )
    as_read = f"where each test stands, as read off the page ({why})"
    return [_read(test.depth) for test in tests], as_read


def _is_stated(test: SptReading) -> bool:
    """Say whether the depth printed beside a test is its depth.

    Parameters
    ----------
    test : SptReading
        A test.

    Returns
    -------
    bool
        True if the text of the test gives a depth and it is near where the
        test stands.
    """
    return (
        test.stated_depth is not None
        and abs(test.depth - test.stated_depth) <= _STATED_DEPTH_WITHIN_M
    )


def _offset_onto_regular_depths(
    places: list[float], offsets: tuple[float, float]
) -> tuple[int, float]:
    """Find the one distance that moves the most places onto whole half metres.

    Parameters
    ----------
    places : list[float]
        Where the tests of a log stand, in metres.
    offsets : tuple[float, float]
        The least and the greatest distance to try, in metres.

    Returns
    -------
    tuple[int, float]
        How many places stand on a half metre once the distance is taken
        off them, and the distance: the middle one of the distances of those
        places from their half metres.
    """
    best: tuple[int, float] = (0, 0.0)
    first = round(offsets[0] / _OFFSET_STEP_M) + 1
    last = round(offsets[1] / _OFFSET_STEP_M)
    for step in range(first, last + 1):
        offset = step * _OFFSET_STEP_M
        misses = [
            place - offset - _nearest(place - offset, _REGULAR_DEPTHS_M)
            for place in places
        ]
        on = [miss for miss in misses if abs(miss) <= _ON_A_REGULAR_DEPTH_M]
        if len(on) > best[0]:
            best = (len(on), offset + statistics.median(on))
    return best


def _nearest(value: float, step: float) -> float:
    """Give the multiple of a step nearest a value.

    Parameters
    ----------
    value : float
        A value.
    step : float
        The step.

    Returns
    -------
    float
        The whole multiple of the step that is nearest the value.
    """
    return round(value / step) * step


def _on_a_regular_depth(depth: float) -> float:
    """Put a moved depth on its half metre if it stands beside one.

    Parameters
    ----------
    depth : float
        Where a test stands once the offset of its log is taken off, in
        metres.

    Returns
    -------
    float
        The nearest whole half metre if the depth is within the reading
        precision of it; otherwise the depth to that precision. Never above
        the ground.
    """
    regular = _nearest(depth, _REGULAR_DEPTHS_M)
    return max(regular if abs(depth - regular) <= _READ_TO_M else _read(depth), 0.0)


def _read(depth: float) -> float:
    """Give a depth read off a page to the precision of such a reading.

    Parameters
    ----------
    depth : float
        A depth, in metres.

    Returns
    -------
    float
        The depth to the nearest 0.05 m, and never above the ground.
    """
    return max(round(_nearest(depth, _READ_TO_M), 2), 0.0)


@dataclasses.dataclass(frozen=True)
class PageNote:
    """What became of one page of a PDF file, for the report of the pages."""

    number: int
    """The number of the page in its file, from one."""

    labels: int | None
    """How many depth labels make its scale; None if it has no scale."""

    shallowest: float | None
    """The smallest depth label of its scale, in metres."""

    deepest: float | None
    """The greatest depth label of its scale, in metres."""

    log: int | None
    """The number of the log it belongs to, from one; None if it gives nothing."""

    taken: bool
    """Whether its tests and soil descriptions are in what the file gives."""

    tests: int
    """How many SPT results stand within its scale."""

    layers: int
    """How many soil descriptions stand within its scale."""

    left_out: int
    """How many SPT results and soil descriptions stand outside its scale."""

    below_the_end: int | None = None
    """How many of its SPT results and soil descriptions stand more than a
    metre below the depth at which the record says the borehole ends; None
    if that depth is not known. They are kept: the record may be wrong."""


class PdfTest(NamedTuple):
    """An SPT result of a PDF log, as :func:`read_log` gives it."""

    depth: float
    """The depth of the top of the test, in metres."""

    blows: int
    """Its blow count."""

    refusal_as_written: str | None = None
    """The count as the log writes it if the log says that the test was
    refused, else None (see :attr:`SptReading.refusal_as_written`)."""


@dataclasses.dataclass(frozen=True)
class LogReading:
    """What a PDF file gives of the borehole log of a record."""

    tests: list[PdfTest]
    """The SPT results of the log (see :class:`PdfTest`)."""

    layers: list[SoilLayer]
    """The soil descriptions of the log, in order of depth."""

    pages: list[PageNote]
    """What became of each page of the file."""

    note: str
    """Which log was taken where the file holds several, and how the depths of the tests were settled."""


# A log may show rows this far, in metres, below the depth at which the
# record says its borehole ends: final depths are rounded, and a depth is
# read from a place on the page. Set by hand.
_BELOW_THE_END_M = 1.0
# A test of a copy of a log stands within this, in metres, of where it
# stands in the log. Set by hand.
_COPIES_STAND_WITHIN_M = 0.5
# A name shorter than this is too common on a page to tell logs apart. Set
# by hand.
_SHORTEST_NAME = 3


def read_log(
    pages: Sequence[Sequence[TextLine]],
    name: str | None = None,
    final_depth: float | None = None,
) -> LogReading:
    """Read the borehole log of a record from the pages of one PDF file.

    Parameters
    ----------
    pages : Sequence[Sequence[TextLine]]
        The lines of text of each page of the file, in the order of the
        pages.
    name : str or None
        The name of the record's borehole, if it has one.
    final_depth : float or None
        The depth at which the record's borehole ends, in metres, if it is
        known.

    Returns
    -------
    LogReading
        The tests and the soil descriptions of one log, read in these
        steps, in the order of the code:

        1. A page is read against its depth scale (see :func:`_pages_read`);
           a scale of fewer than five labels counts only if its labels are
           three or more at even steps, or it is drawn like a scale of the
           page before or after (see :func:`_scale_of_the_page`).
        2. The pages that give a test or a description are put into logs
           (see :func:`_logs_of`): a page goes on with the log of the page before it if its depth
           labels begin in the lower half of that page's or deeper and end
           deeper than they do, or if it is another sheet of the depths of
           that page (see :func:`_shows_its_depths_again`), and begins
           another log if they start again.
        3. Of several logs the one taken is the only one with soil
           descriptions (a plot or a table of counts has none; where some
           logs have descriptions, the others take no further part); or
           else the only one with the record's name on a page (see
           :func:`_pages_that_name_the_record`); or else the
           only one that fits the depth of the borehole (no row more than a
           metre below its end, and pages that reach its end); or else the
           largest of those that are left, by its tests and then its
           descriptions, if they alone carry the record's name or the
           others are copies of it. If they are other logs, none is taken
           and the file gives nothing: the largest may be the log of
           another borehole.
        4. The depths of the tests are settled together (see
           :func:`depths_of_tests`). A test that the log says was refused
           comes with its count as the log writes it (see
           :func:`_refusal_as_written`).
        5. The top of a description read from its place on the page is
           given to the nearest 0.05 m.
    """
    may_be = [depth_scales(lines) for lines in pages]
    read = _pages_read(pages, may_be, final_depth)
    logs = _logs_of(read)
    named = _pages_that_name_the_record(read, pages, name)
    with_soils = [
        place for place, log in enumerate(logs) if any(page.layers for page in log)
    ]
    taken, why = _log_of_the_record(logs, named, final_depth, with_soils)
    if not logs:
        why = _why_no_log(read, may_be)
    of_the_log = logs[taken] if logs and taken is not None else []
    tests = [test for page in of_the_log for test in page.tests]
    depths, how = depths_of_tests(tests)
    in_order = sorted(zip(depths, tests), key=lambda pair: (pair[0], pair[1].blows))
    log_of_page = {
        page.number: number for number, log in enumerate(logs, start=1) for page in log
    }
    return LogReading(
        tests=[
            PdfTest(depth, test.blows, test.refusal_as_written)
            for depth, test in in_order
        ],
        layers=[
            layer
            if layer.bottom is not None
            else SoilLayer(_read(layer.top), layer.soil_types)
            for page in of_the_log
            for layer in page.layers
        ],
        pages=[_page_note(page, of_the_log, log_of_page, final_depth) for page in read],
        note="; ".join(part for part in (why, how) if part),
    )


def _pages_read(
    pages: Sequence[Sequence[TextLine]],
    may_be: list[list[DepthScale]],
    final_depth: float | None,
) -> list[Page]:
    """Read each page of a file against its depth scale.

    Parameters
    ----------
    pages : Sequence[Sequence[TextLine]]
        The lines of text of each page of the file, in the order of the
        pages.
    may_be : list[list[DepthScale]]
        The scales that the numbers of each page may make, the likeliest
        first (see :func:`depth_scales`).
    final_depth : float or None
        The depth at which the record's borehole ends, in metres, if it is
        known.

    Returns
    -------
    list[Page]
        What each page gives, read against the scale of
        :func:`_scale_of_the_page`. A page whose scale nothing but a depth
        heading speaks for gives nothing where its rows would stand below
        the end of the borehole.
    """
    headed = [any(_DEPTH_HEADING.match(line.text) for line in lines) for lines in pages]
    read = []
    for number, lines in enumerate(pages, start=1):
        scale, on_the_word_of_a_heading = _scale_of_the_page(number - 1, may_be, headed)
        page = _read_against(number, lines, scale)
        if (
            on_the_word_of_a_heading
            and final_depth is not None
            and final_depth > 0
            and not _fits([page], final_depth, reaches_the_end=False)
        ):
            # Nothing but a heading says these few numbers are depths, and
            # they put rows below the end of the borehole.
            page = _read_against(number, lines, None)
        read.append(page)
    return read


def _logs_of(read: list[Page]) -> list[list[Page]]:
    """Put the pages of a file that give a test or a description into logs.

    Parameters
    ----------
    read : list[Page]
        What each page of the file gives, in the order of the pages.

    Returns
    -------
    list[list[Page]]
        The logs, each as its pages. A page goes on with the log of the page
        before it if :func:`_goes_on` or :func:`_shows_its_depths_again`
        says so, and begins another log otherwise.
    """
    logs: list[list[Page]] = []
    for page in read:
        if page.scale is None or not (page.tests or page.layers):
            continue
        of_the_last_page = logs[-1][-1].scale if logs else None
        if of_the_last_page is not None and (
            _goes_on(page.scale, of_the_last_page)
            or _shows_its_depths_again(page, logs[-1])
        ):
            logs[-1].append(page)
        else:
            logs.append([page])
    return logs


def _pages_that_name_the_record(
    read: list[Page], pages: Sequence[Sequence[TextLine]], name: str | None
) -> set[int]:
    """Give the numbers of the pages that print the name of the record's borehole.

    Parameters
    ----------
    read : list[Page]
        What each page of the file gives, in the order of the pages.
    pages : Sequence[Sequence[TextLine]]
        The lines of text of each page.
    name : str or None
        The name of the record's borehole, if it has one.

    Returns
    -------
    set[int]
        The pages that print the whole name; if none does, those that print
        its end without the number of the job before it (see
        :func:`_end_of_the_name`).
    """
    # A log may print its borehole's name without the number of the job
    # that the record puts before it: the end of the name is tried only
    # where no page prints the whole name.
    for known_as in (name, _end_of_the_name(name)):
        named = {
            page.number
            for page, lines in zip(read, pages)
            if _names_the_record(lines, known_as)
        }
        if named:
            return named
    return set()


def _why_no_log(read: list[Page], may_be: list[list[DepthScale]]) -> str:
    """Say why a file gives no log, in the words of the report of the pages.

    Parameters
    ----------
    read : list[Page]
        What each page of the file gives.
    may_be : list[list[DepthScale]]
        The scales that the numbers of each page may make.

    Returns
    -------
    str
        Why, as stored in the note of ``results/spt/pdf_pages.csv``.
    """
    if any(page.scale is not None for page in read):
        return "no page with a depth scale holds a test or a soil description"
    if any(may_be):
        return (
            "no page has a depth scale (a few numbers on a line were not taken for one)"
        )
    return "no page has a depth scale"


def _page_note(
    page: Page,
    of_the_log: list[Page],
    log_of_page: dict[int, int],
    final_depth: float | None,
) -> PageNote:
    """Say what became of one page of a file, for the report of the pages.

    Parameters
    ----------
    page : Page
        What the page gives.
    of_the_log : list[Page]
        The pages of the log that was taken; empty if none was.
    log_of_page : dict[int, int]
        The number of the log of each page that belongs to one, by the
        number of the page.
    final_depth : float or None
        The depth at which the record's borehole ends, in metres, if it is
        known.

    Returns
    -------
    PageNote
        The page's row of the report.
    """
    # How many of the page's tests and descriptions stand more than
    # _BELOW_THE_END_M below the end of the borehole; None where the end is
    # not known.
    below_the_end = None
    if final_depth is not None and final_depth > 0:
        test_depths = [test.depth for test in page.tests]
        layer_tops = [layer.top for layer in page.layers]
        below_the_end = sum(
            depth > final_depth + _BELOW_THE_END_M for depth in test_depths + layer_tops
        )
    return PageNote(
        number=page.number,
        labels=page.scale.labels if page.scale else None,
        shallowest=page.scale.shallowest if page.scale else None,
        deepest=page.scale.deepest if page.scale else None,
        log=log_of_page.get(page.number),
        taken=any(page is of_the_log_page for of_the_log_page in of_the_log),
        tests=len(page.tests),
        layers=len(page.layers),
        left_out=page.left_out,
        below_the_end=below_the_end,
    )


def _goes_on(scale: DepthScale, of_the_last_page: DepthScale) -> bool:
    """Say whether a page goes on with the log of the page before it.

    Parameters
    ----------
    scale : DepthScale
        The depth scale of the page.
    of_the_last_page : DepthScale
        The depth scale of the page before it in the log.

    Returns
    -------
    bool
        True if the labels of the page begin in the lower half of those of
        the page before, or deeper, and end deeper than they do: a page may
        repeat the last labels of the page before it. False if the labels
        start again, which is another log.
    """
    half_way = (of_the_last_page.shallowest + of_the_last_page.deepest) / 2
    return scale.shallowest > half_way and scale.deepest > of_the_last_page.deepest


# The first description of the second sheet of a stretch of depths may
# begin a little above the last description of the first: of the mirror's
# second sheets, by 0.29 m at most (the one other log so joined, by 0.95 m).
# Set in commit 4ab408e.
_SHEETS_CROSS_BY_M = 0.3


def _shows_its_depths_again(page: Page, log: list[Page]) -> bool:
    """Say whether a page goes on with a log on another sheet of its last depths.

    A log may print the tests and the descriptions of one stretch of depths
    over two sheets, each with the labels of that stretch.

    Parameters
    ----------
    page : Page
        A page with a depth scale.
    log : list[Page]
        The pages of the log so far.

    Returns
    -------
    bool
        True if the page is the next page of the file after the last page
        of the log, its labels begin and end where those of that page do,
        the log came down to that page from a page above it, its rows lie
        below that page's (its tests below the deepest test there, its
        descriptions from no more than ``_SHEETS_CROSS_BY_M`` above the
        last description there), no test of the page is a test of that
        page (with its blow count, within half a metre) and the two pages
        do not name the same soils in the same order. The depths at which a
        log begins, shown again, begin another log (another borehole, or a
        copy), and so does a page whose rows are those of the last page or
        stand among them, and a page after another page (the first page of
        another log, with its scale and no row read).
    """
    last = log[-1]
    if (
        page.scale is None
        or last.scale is None
        or len(log) < 2
        or page.number != last.number + 1
    ):
        return False
    shared_test = any(
        other.blows == test.blows
        and abs(other.depth - test.depth) <= _COPIES_STAND_WITHIN_M
        for test in page.tests
        for other in last.tests
    )
    tests_below = not (page.tests and last.tests) or min(
        test.depth for test in page.tests
    ) > max(test.depth for test in last.tests)
    layers_below = (
        not (page.layers and last.layers)
        or min(layer.top for layer in page.layers)
        >= max(layer.top for layer in last.layers) - _SHEETS_CROSS_BY_M
    )
    soils = [layer.soil_types for layer in page.layers]
    return (
        page.scale.shallowest == last.scale.shallowest
        and page.scale.deepest == last.scale.deepest
        and tests_below
        and layers_below
        and not shared_test
        and not (soils and soils == [layer.soil_types for layer in last.layers])
    )


def _end_of_the_name(name: str | None) -> str | None:
    """Give the name of a borehole without the number of its job before it.

    Parameters
    ----------
    name : str or None
        The name of the record's borehole, if it has one.

    Returns
    -------
    str or None
        What the name holds from its last run of letters on ("BH01" of
        "60249691-1.03 BH01"), if numbers stand before it and it is long
        enough to tell logs apart; otherwise None.
    """
    pieces = re.findall(r"[A-Za-z]+|\d+", name or "")
    letters = [place for place, piece in enumerate(pieces) if piece.isalpha()]
    if not letters or letters[-1] == 0:
        return None
    end = "".join(pieces[letters[-1] :])
    return end if len(end) >= _SHORTEST_NAME else None


def _at_the_size_of(scale: DepthScale, other: DepthScale) -> DepthScale:
    """Give a scale of two labels the size of the scale that speaks for it.

    Parameters
    ----------
    scale : DepthScale
        The scale of a page.
    other : DepthScale
        A scale of the page before or after, drawn like it.

    Returns
    -------
    DepthScale
        The scale itself if it has three labels or more, or if the other
        has no more labels than it. Otherwise a scale with the slope of the
        other through the middle of its two labels: two labels a point or
        two off their places give a poor slope.
    """
    if scale.labels > _FEWEST_LABELS_WITH_SUPPORT or other.labels <= scale.labels:
        return scale
    middle_depth = (scale.shallowest + scale.deepest) / 2
    middle_height = (middle_depth - scale.depth_at_foot) / scale.slope
    return dataclasses.replace(
        scale,
        slope=other.slope,
        depth_at_foot=middle_depth - other.slope * middle_height,
    )


# Two labels that nothing but a heading speaks for are a scale only if they
# stand this far apart, in points. Set by hand.
_TWO_LABELS_APART_PT = 100.0
# The heading of a depth column: "Depth", "DEPTH (m)", "Length".
_DEPTH_HEADING = re.compile(r"\s*(?:depth|length)\b", re.IGNORECASE)


def _scale_of_the_page(
    place: int, may_be: list[list[DepthScale]], headed: list[bool]
) -> tuple[DepthScale | None, bool]:
    """Choose the depth scale of a page of a file.

    Parameters
    ----------
    place : int
        The place of the page among the pages of the file, from zero.
    may_be : list[list[DepthScale]]
        The scales that the numbers of each page of the file may make, the
        likeliest first (see :func:`depth_scales`).
    headed : list[bool]
        Whether each page of the file has a heading that begins with
        "Depth" or "Length".

    Returns
    -------
    tuple[DepthScale | None, bool]
        The scale, and whether nothing but a heading speaks for it. The
        scale is the first scale of the page if it is not a chance.
        Otherwise the first of its scales that is drawn like a scale of the
        page before it or after it: the last page of a log may have a few
        uneven labels, the depths of its layers, and a log drawn large may
        have two labels to a page. Otherwise, on a page with a depth
        heading, the first of its scales whose columns hold no number off
        its line (a shallow log of one page), and whose labels, if they are
        two, stand far apart (two figures one row under the other are rows
        of a table); :func:`read_log` then
        keeps it only if it puts no row below the end of the borehole.
        Otherwise None, for a few numbers of a table can chance to lie on a
        line.
    """
    scales = may_be[place]
    if not scales:
        return None, False
    if _is_not_a_chance(scales[0]):
        return scales[0], False
    beside: list[DepthScale] = []
    for other in (place - 1, place + 1):
        if 0 <= other < len(may_be) and may_be[other]:
            sure = _is_not_a_chance(may_be[other][0])
            beside.extend(may_be[other][:1] if sure else may_be[other])
    for scale in scales:
        alike = [other for other in beside if _are_drawn_alike(scale, other)]
        if alike:
            return _at_the_size_of(scale, alike[0]), False
    if not headed[place]:
        return None, False
    # On a page with a depth heading: the first scale with no number off its
    # line whose labels, if they are two, stand far apart.
    for scale in scales:
        if scale.whole and (
            scale.labels > _FEWEST_LABELS_WITH_SUPPORT
            or (scale.deepest - scale.shallowest) / abs(scale.slope)
            >= _TWO_LABELS_APART_PT
        ):
            return scale, True
    return None, False


def _names_the_record(lines: Sequence[TextLine], name: str | None) -> bool:
    """Say whether a page prints the name of the record's borehole.

    Parameters
    ----------
    lines : Sequence[TextLine]
        The lines of text of the page.
    name : str or None
        The name of the record's borehole, if it has one.

    Returns
    -------
    bool
        True if a line holds the name as a whole word: its runs of letters
        and its numbers in order, whatever the case of the letters, the
        zeros before a number ("BH-3" for "BH03") and the blanks, hyphens,
        underscores, slashes or points between them. False for no name or
        one too short to tell logs apart.
    """
    pieces = re.findall(r"[A-Za-z]+|\d+", name or "")
    if sum(map(len, pieces)) < _SHORTEST_NAME:
        return False
    whole_name = re.compile(
        r"(?<![A-Za-z0-9])"
        + r"[\s\-_/.]*".join(
            f"0*{int(piece)}" if piece.isdigit() else re.escape(piece)
            for piece in pieces
        )
        + r"(?![A-Za-z0-9])",
        re.IGNORECASE,
    )
    return any(whole_name.search(line.text) for line in lines)


def _log_of_the_record(
    logs: list[list[Page]],
    named: set[int],
    final_depth: float | None,
    with_soils: list[int],
) -> tuple[int | None, str]:
    """Choose the record's log among the logs of a file.

    Parameters
    ----------
    logs : list[list[Page]]
        The logs of the file, each as its pages.
    named : set[int]
        The numbers of the pages that print the name of the record's
        borehole.
    final_depth : float or None
        The depth at which the record's borehole ends, in metres, if it is
        known.
    with_soils : list[int]
        The places of the logs that hold a soil description. If there are
        any, the others take no part: counts against depth without a soil
        are a plot or a table of results, not a log.

    Returns
    -------
    tuple[int | None, str]
        The place of the chosen log among the logs, and why it was chosen,
        in words; the first place and no words for a file with one log or
        none. Where neither the name nor the depth leaves one log, the
        largest of those left is chosen if they all carry the name and other
        logs of the file do not (a log and a plot of one borehole), or if
        the others are copies of it or of a part of it; if they are other
        logs, none is chosen (None), for the largest may be the log of
        another borehole.
    """
    if len(logs) < 2:
        return 0, ""
    several = f"the file holds {len(logs)} logs"
    left = with_soils or list(range(len(logs)))
    if len(left) < len(logs):
        several = (
            f"{several}, {len(logs) - len(left)} of them without a soil description "
            "(a plot or a table of counts)"
        )
    if len(left) == 1:
        return left[
            0
        ], f"{several}; the one taken is the only one with soil descriptions"
    with_the_name = [
        place for place in left if any(page.number in named for page in logs[place])
    ]
    if len(with_the_name) == 1:
        return with_the_name[0], f"{several}; the one taken names the record's borehole"
    # The name tells logs apart only if some logs lack it.
    told_by_name = 1 < len(with_the_name) < len(left)
    left = with_the_name or left
    if final_depth is not None and final_depth > 0:
        fitting = [place for place in left if _fits(logs[place], final_depth)]
        if len(fitting) == 1:
            return (
                fitting[0],
                f"{several}; the one taken is the one that fits the depth of the borehole",
            )
        left = fitting or left
    largest = max(
        left,
        key=lambda place: (
            sum(len(page.tests) for page in logs[place]),
            sum(len(page.layers) for page in logs[place]),
            -place,
        ),
    )
    if told_by_name:
        of_the_name = (
            f"{several}; the one taken is the largest of the {len(left)} that name "
            "the record's borehole"
        )
        return largest, of_the_name
    if all(_is_a_copy(logs[place], logs[largest]) for place in left):
        copies = (
            f"{several}; the one taken is the largest of the {len(left)} copies of "
            "one log that could be the record's"
        )
        return largest, copies
    none = (
        f"{several}; none is taken, for {len(left)} different logs could be the "
        "record's and neither its name nor its depth tells which"
    )
    return None, none


def _is_a_copy(log: list[Page], other: list[Page]) -> bool:
    """Say whether a log is a copy of another log or of a part of it.

    Parameters
    ----------
    log : list[Page]
        The pages of a log.
    other : list[Page]
        The pages of a log that is at least as large.

    Returns
    -------
    bool
        True if every test of the log is a test of the other, with its
        blow count and within half a metre of where it stands; and, for a
        log without a test, if its descriptions name the same soils in the
        same order as the other's.
    """
    tests = [test for page in log for test in page.tests]
    left = [test for page in other for test in page.tests]
    for test in tests:
        same = min(
            (
                candidate
                for candidate in left
                if candidate.blows == test.blows
                and abs(candidate.depth - test.depth) <= _COPIES_STAND_WITHIN_M
            ),
            key=lambda candidate: abs(candidate.depth - test.depth),
            default=None,
        )
        if same is None:
            return False
        left.remove(same)
    if tests:
        return True
    return [layer.soil_types for page in log for layer in page.layers] == [
        layer.soil_types for page in other for layer in page.layers
    ]


def _fits(log: list[Page], final_depth: float, reaches_the_end: bool = True) -> bool:
    """Say whether a log could be of a borehole that ends at a depth.

    Parameters
    ----------
    log : list[Page]
        The pages of the log.
    final_depth : float
        The depth at which the borehole ends, in metres.
    reaches_the_end : bool
        Whether the last page must reach the end of the borehole too.

    Returns
    -------
    bool
        True if no test or description of the log stands more than a metre
        below the end, and, if asked, its last page reaches the end.
    """
    deepest_row = max(
        [test.depth for page in log for test in page.tests]
        + [layer.top for page in log for layer in page.layers],
        default=0.0,
    )
    last_scale = log[-1].scale
    return deepest_row <= final_depth + _BELOW_THE_END_M and (
        not reaches_the_end
        or (
            last_scale is not None
            and last_scale.deepest + last_scale.widest_step >= final_depth
        )
    )
