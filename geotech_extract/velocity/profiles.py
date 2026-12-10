"""Find the wave velocity columns of a sheet and tell measurements from estimates.

A seismic CPT measures the shear wave velocity (and sometimes the pressure
wave velocity) of the ground at intervals of about half a metre. Source files
give those readings in many layouts, and many more files hold a velocity
*estimated* from the CPT by a correlation, with a value on every row of the
CPT trace. The functions here find every velocity column of a sheet from its
header, read its values with their depths, and decide whether it is a
measured profile.

Where it sits in a run: in the ``velocity`` stage, ``run.record_profiles``
calls :func:`velocity_columns` and :func:`comment` for each sheet of a
spreadsheet, and ``run._ags_profiles`` makes a profile of the velocities of
an AGS file with :func:`profile_of_rows`. The limits are the settings of
``[parameters.velocity]`` (``min_reading_spacing_m`` and the bounds of each
wave).

When you would change it: when a sheet heads a velocity or a depth column
with words that are not read, or an estimate is taken for a measurement.
Why each rule is as it is: rules 1 to 4 and 6 of
docs/methods/velocity-profiles.md.

Be careful: the reasons of a rejection (``_rejection_reason``) are stored
words, in ``results/velocity/velocity_columns.csv``. The wave type (``S`` or
``P``) and the kind of depth (``interval`` or ``point``) of a profile go into
the database.
"""

import dataclasses
import itertools
import math
import numbers
import re
import statistics
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from geotech_extract.cells import cell_at, text_of
from geotech_extract.parameters import VelocityParameters

type Grid = Sequence[Sequence[Any]]
"""The cells of one sheet, row by row. Rows may differ in length."""

# How far down a sheet a header may be.
_HEADER_SEARCH_ROWS = 100
# The label of a sheet's comment line. The colon is part of it: "Comments"
# and "Remarks" without one are column headers in the sheets of CPTs.
_COMMENT_LABEL = re.compile(r"\s*comments?\s*:\s*", re.IGNORECASE)
# A header is a text cell and the text cells stacked directly under it, as in
# "vs" over "velocity" over "[m/s]": at most this many cells in all.
_HEADER_STACK_ROWS = 4
_LONGEST_HEADER_CELL = 60

_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
# A wave is named by its symbol, which means its velocity, or in words, which
# also name its arrival time, its path and its recorded signal.
_SYMBOLS = {
    "S": re.compile(
        r"(?<![a-z0-9])v\s?s(?![a-z0-9])|(?<![a-z0-9])swv(?![a-z])", re.IGNORECASE
    ),
    "P": re.compile(
        r"(?<![a-z0-9])v\s?p(?![a-z0-9])|(?<![a-z0-9])pwv(?![a-z])", re.IGNORECASE
    ),
}
_WORDS = {
    "S": re.compile(r"shear[\s_-]*(wave|veloc)|(?<![a-z])s[\s-]?wave", re.IGNORECASE),
    "P": re.compile(
        r"(compression(al)?|pressure|primary)[\s_-]*(wave|veloc)|(?<![a-z])p[\s-]?wave",
        re.IGNORECASE,
    ),
}
_CALLED_A_VELOCITY = re.compile(r"veloc|m\s*/\s*s", re.IGNORECASE)
# A header that names a wave but is not its velocity in metres per second:
# the cone's push speed, a derived quantity, a detail of the test set-up, or
# how well the velocity repeats from one shot to the next.
_NOT_A_VELOCITY = re.compile(
    r"mm\s*/\s*s|cm\s*/\s*s|mm_s|cm_s|modul|strength|source|offset|densit|time"
    r"|ratio|v\s?[ps]\s*/\s*v\s?[ps]|kpa|mpa|\(v\)|volt"
    r"|repeatab|var\.?\s*coeff",
    re.IGNORECASE,
)
_ESTIMATE = re.compile(
    r"(velocity|v\s?s|v\s?p|swv|pwv)[\s_]*\d|extrap|correl|estimat|predict",
    re.IGNORECASE,
)
# A column of a cone trace: cone resistance or sleeve friction.
_CONE_TRACE = re.compile(
    r"(?<![a-z])q_?[ct](?![a-z])|(?<![a-z])f_?s(?![a-z])|(?<![a-z])cone(?![a-z])"
    r"|tip[\s_-]*resistance|friction|sleeve",
    re.IGNORECASE,
)
# A table with at least this many rows of a cone trace holds a CPT, and a
# velocity on at least this share of those rows was worked out from it,
# provided its readings are no further apart than a cone's rows can be (a
# mechanical cone records every 20 cm). Readings further apart than that
# beside cone values are measurements with the cone values averaged to them.
_ROWS_OF_A_CONE_TRACE = 10
_MOST_OF_A_CONE_TRACE = 0.5
_WIDEST_CONE_SPACING_M = 0.3
_LOWER_BOUND = re.compile(r"lower|\bmin\b|minimum", re.IGNORECASE)
_UPPER_BOUND = re.compile(r"upper|\bmax\b|maximum", re.IGNORECASE)
# The only words the header of a depth column may hold. A header with any
# other word ("depth to water", "predrill depth", "start time") is the depth
# or the extent of something else.
_DEPTH_VOCABULARY = frozenset(
    {
        "depth", "z", "m", "gl", "bgl", "below", "ground", "level", "surface",
        "existing", "test", "geophone", "tip", "mid", "midpoint", "point", "of",
        "the", "interval", "layer", "from", "to", "top", "base", "bottom", "start",
        "end", "upper", "lower",
    }
)  # fmt: skip
_TOP_WORDS = frozenset({"from", "top", "start", "upper"})
_BOTTOM_WORDS = frozenset({"to", "base", "bottom", "end", "lower"})


@dataclass(frozen=True)
class Reading:
    """One velocity reading of a profile.

    Parameters
    ----------
    top_depth_m : float or None
        The top of the interval the velocity is for, in an interval profile.
    bottom_depth_m : float or None
        The bottom of that interval, in an interval profile.
    depth_m : float or None
        The depth the source gives for the reading, in a point profile.
    velocity_m_per_s : float
        The wave velocity.
    lower_bound_m_per_s : float or None
        The lower bound the source gives for the velocity, if any.
    upper_bound_m_per_s : float or None
        The upper bound the source gives for the velocity, if any.
    """

    top_depth_m: float | None
    bottom_depth_m: float | None
    depth_m: float | None
    velocity_m_per_s: float
    lower_bound_m_per_s: float | None
    upper_bound_m_per_s: float | None


@dataclass(frozen=True)
class VelocityColumn:
    """A velocity column found in a sheet, and what was decided about it.

    Parameters
    ----------
    header_row : int
        The row of the first cell of the column's header, counted from zero.
    column_index : int
        The position of the column in its sheet, counted from zero.
    header : str
        The cells of the column's header, top to bottom, joined by `` | ``.
    wave_type : str
        ``S`` for a shear wave, ``P`` for a pressure wave.
    depth_kind : str or None
        ``interval`` if each reading has a top and a bottom depth, ``point``
        if it has one depth, None if the sheet gives no depth for the column.
    depth_headers : tuple[str, ...]
        The headers of the depth columns used: top then bottom, or the one.
    depths_negated : bool
        Whether the sheet gives its depths as negative numbers (metres
        relative to ground level, downwards), which are stored as positive
        depths below ground.
    readings : tuple[Reading, ...]
        The readings that have a depth and a velocity within the bounds for
        the wave, in the order of the sheet.
    values : int
        How many numeric cells the column has from its header down to where
        its depths turn back.
    out_of_bounds : int
        How many of those are outside the bounds for the wave.
    ignored_below : int
        How many numeric cells the column has below that point. They belong
        to something else, such as another table lower in the sheet.
    median_spacing_m : float or None
        The median distance, up or down, between one reading and the next,
        or None if there are fewer than two readings. Readings recorded
        again and again at one depth, as a signal is, have a spacing of
        zero.
    rejection_reason : str or None
        Why the column is not a measured profile, or None if it is one.
    """

    header_row: int
    column_index: int
    header: str
    wave_type: str
    depth_kind: str | None
    depth_headers: tuple[str, ...]
    depths_negated: bool
    readings: tuple[Reading, ...]
    values: int
    out_of_bounds: int
    ignored_below: int
    median_spacing_m: float | None
    rejection_reason: str | None

    @property
    def accepted(self) -> bool:
        """Whether the column is a measured profile.

        Returns
        -------
        bool
            True if nothing rejects it.
        """
        return self.rejection_reason is None


def _number(cell: Any) -> float | None:
    """Return the number a cell holds.

    Parameters
    ----------
    cell : Any
        The value of a cell.

    Returns
    -------
    float or None
        The finite number the cell holds, as a number or as text in plain
        decimal or exponent form; None for anything else.
    """
    if isinstance(cell, bool):
        return None
    if isinstance(cell, numbers.Real):
        return float(cell) if math.isfinite(cell) else None
    if isinstance(cell, str) and _NUMBER.fullmatch(cell.strip()):
        return float(cell)
    return None


def _positive(depth: float | None) -> float | None:
    """Turn a depth written as a negative number into a depth below ground.

    Parameters
    ----------
    depth : float or None
        A depth of zero or less, or None.

    Returns
    -------
    float or None
        Its size, or None.
    """
    return None if depth is None else abs(depth)


def _made_positive(
    readings: list[Reading], depths: Sequence[float]
) -> tuple[bool, list[Reading]]:
    """Turn depths written as negative numbers into depths below ground.

    Parameters
    ----------
    readings : list[Reading]
        The readings of a column, in the order of the sheet.
    depths : Sequence[float]
        The depth of each reading: its one depth, or the top of its
        interval.

    Returns
    -------
    tuple[bool, list[Reading]]
        Whether the depths are written as negative numbers, which they are
        when none is above zero and one is below it; and the readings, with
        each of their depths made its size if so, as they are if not.
    """
    # Depths written as negative numbers are metres below ground.
    negated = bool(depths) and max(depths) <= 0 > min(depths)
    if negated:
        readings = [
            dataclasses.replace(
                reading,
                top_depth_m=_positive(reading.top_depth_m),
                bottom_depth_m=_positive(reading.bottom_depth_m),
                depth_m=_positive(reading.depth_m),
            )
            for reading in readings
        ]
    return negated, readings


def _is_header_text(cell: Any) -> bool:
    """Say whether a cell could be part of a header.

    Parameters
    ----------
    cell : Any
        The value of a cell.

    Returns
    -------
    bool
        True if the cell holds text that is not a number.
    """
    return bool(text_of(cell)) and _number(cell) is None


def _header_stack(grid: Grid, row: int, column: int) -> list[str]:
    """Return a header cell and the text cells stacked directly under it.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    row : int
        The row of the header's first cell.
    column : int
        The column of the header.

    Returns
    -------
    list[str]
        The text of the cells from ``row`` down to the first cell that is
        empty or a number, at most four of them.
    """
    stack = []
    while (
        row < len(grid)
        and len(stack) < _HEADER_STACK_ROWS
        and _is_header_text(cell_at(grid[row], column))
    ):
        stack.append(text_of(cell_at(grid[row], column)))
        row += 1
    return stack


def _wave_type(header: str) -> str | None:
    """Say which wave's velocity a header names.

    Parameters
    ----------
    header : str
        The joined text of a column's header.

    Returns
    -------
    str or None
        ``S`` or ``P`` if the header gives the wave's symbol, or names the
        wave in words and calls the column a velocity or gives metres per
        second as its unit. None if it names neither wave, or names
        something that is not a velocity in metres per second.
    """
    if _NOT_A_VELOCITY.search(header):
        return None
    called_a_velocity = _CALLED_A_VELOCITY.search(header) is not None
    for wave_type in ("S", "P"):
        if _SYMBOLS[wave_type].search(header):
            return wave_type
        if called_a_velocity and _WORDS[wave_type].search(header):
            return wave_type
    return None


def _band_headers(grid: Grid, rows: range) -> dict[int, str]:
    """Return the header of every column over the rows of a header band.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    rows : range
        The rows that hold the header.

    Returns
    -------
    dict[int, str]
        For each column, the text of its cells in those rows joined by
        `` | ``; empty if it has none.
    """
    width = max(len(grid[row]) for row in rows)
    headers = {}
    for column in range(width):
        cells = [text_of(cell_at(grid[row], column)) for row in rows]
        headers[column] = " | ".join(cell for cell in cells if cell)
    return headers


def _depth_role(header: str) -> str | None:
    """Say what kind of depth a header names.

    Parameters
    ----------
    header : str
        The joined text of a column's header.

    Returns
    -------
    str or None
        ``top`` or ``bottom`` for an end of a depth interval, ``depth`` for
        a single depth, or None if the header holds a word that a depth
        header does not have, or names no depth and no length in metres.
    """
    words = set(re.findall(r"[a-z]+", header.lower()))
    if not words or not words <= _DEPTH_VOCABULARY:
        return None
    named_as_depth = bool(words & {"depth", "z"})
    if not named_as_depth and "m" not in words:
        return None
    if words & _TOP_WORDS:
        return "top"
    if words & _BOTTOM_WORDS:
        return "bottom"
    return "depth" if named_as_depth else None


def _depth_columns(
    headers: dict[int, str], column: int, taken: set[int]
) -> tuple[str, list[int]]:
    """Find the depth columns of a velocity column in its header band.

    Parameters
    ----------
    headers : dict[int, str]
        The header of every column of the band.
    column : int
        The velocity column.
    taken : set[int]
        The columns that hold velocities, which are never depths.

    Returns
    -------
    tuple[str, list[int]]
        ``interval`` with the columns of the top and of the bottom of an
        interval, which stand side by side, or ``point`` with one column
        headed as a depth: whichever is nearest the velocity column, the
        interval if they are equally near. An empty kind and no column if
        the band has no depth column.
    """
    roles = {
        other: _depth_role(text)
        for other, text in headers.items()
        if other not in taken
    }
    candidates: list[tuple[int, int, int, str, list[int]]] = []
    for other, role in roles.items():
        if role == "top" and roles.get(other + 1) == "bottom":
            distance = min(abs(other - column), abs(other + 1 - column))
            candidates.append((distance, 0, other, "interval", [other, other + 1]))
        elif role == "depth":
            candidates.append((abs(other - column), 1, other, "point", [other]))
    if not candidates:
        return "", []
    _distance, _order, _first, depth_kind, columns = min(candidates)
    return depth_kind, columns


def _median_spacing(depths: Sequence[float]) -> float | None:
    """Return the median distance between one reading and the next.

    Parameters
    ----------
    depths : Sequence[float]
        The depth of each reading in the order of the sheet: its one depth,
        or the top of its interval.

    Returns
    -------
    float or None
        The median distance between the depths of neighbouring readings,
        whichever way the depths run, or None if there are fewer than two
        readings.
    """
    if len(depths) < 2:
        return None
    return statistics.median(
        abs(later - earlier) for earlier, later in itertools.pairwise(depths)
    )


def _on_a_cone_trace(grid: Grid, first_row: int, column: int, cone_at: int) -> bool:
    """Say whether a velocity column has a value on most rows of a cone trace.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    first_row : int
        The first row under the header band.
    column : int
        The velocity column.
    cone_at : int
        A column of the same table that holds a cone trace.

    Returns
    -------
    bool
        True if the trace has at least ten values and the velocity column
        has a number on at least half of the rows that hold one.
    """
    trace_rows = with_a_velocity = 0
    for row in range(first_row, len(grid)):
        if _number(cell_at(grid[row], cone_at)) is not None:
            trace_rows += 1
            with_a_velocity += _number(cell_at(grid[row], column)) is not None
    return (
        trace_rows >= _ROWS_OF_A_CONE_TRACE
        and with_a_velocity >= _MOST_OF_A_CONE_TRACE * trace_rows
    )


def _on_a_cone_trace_in_band(
    grid: Grid, first_row: int, column: int, headers: dict[int, str], taken: set[int]
) -> bool:
    """Say whether a velocity column lies on a cone trace beside it.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    first_row : int
        The first row under the header band.
    column : int
        The velocity column.
    headers : dict[int, str]
        The header of every column of the band.
    taken : set[int]
        The columns that hold velocities, which are never a cone trace.

    Returns
    -------
    bool
        True if a column of the band headed as cone resistance or sleeve
        friction, and not among ``taken``, is a cone trace on most of whose
        rows the velocity column has a number, as :func:`_on_a_cone_trace`
        judges it.
    """
    return any(
        _on_a_cone_trace(grid, first_row, column, other)
        for other, text in headers.items()
        if other not in taken and _CONE_TRACE.search(text)
    )


def _rejection_reason(
    header: str,
    depth_kind: str,
    spacing: float | None,
    on_a_cone_trace: bool,
    parameters: VelocityParameters,
) -> str | None:
    """Say why a column is not a measured profile.

    Parameters
    ----------
    header : str
        The joined text of the column's header.
    depth_kind : str
        ``interval``, ``point``, or empty if the column has no depth.
    spacing : float or None
        The median spacing of the column's readings.
    on_a_cone_trace : bool
        Whether the column has a value on most rows of a cone trace.
    parameters : VelocityParameters
        The spacing below which a column is an estimate.

    Returns
    -------
    str or None
        The first reason that applies, or None if the column is a measured
        profile.
    """
    if not depth_kind:
        return "no depth column"
    if spacing is None:
        return "fewer than two readings"
    if _ESTIMATE.search(header):
        return "named as an estimate"
    if spacing < parameters.min_reading_spacing_m or (
        on_a_cone_trace and spacing < _WIDEST_CONE_SPACING_M
    ):
        return "a value on nearly every CPT row: an estimate"
    return None


def _bound_column(
    headers: dict[int, str],
    waves: dict[int, str | None],
    wave_type: str,
    pattern: re.Pattern[str],
    column: int,
) -> int | None:
    """Find the lower or the upper bound column of one velocity column.

    Parameters
    ----------
    headers : dict[int, str]
        The header of every column of the band.
    waves : dict[int, str or None]
        The wave each of those headers names, as :func:`_wave_type` gives
        it.
    wave_type : str
        The wave of the velocity column.
    pattern : re.Pattern[str]
        What marks a header as the lower, or as the upper, bound.
    column : int
        The velocity column whose bound is wanted.

    Returns
    -------
    int or None
        The column of the bound, or None. Where a band has one velocity
        column of the wave, every bound of the wave is its. Where it has
        several, a bound belongs to the velocity column it follows with
        nothing but bounds between them, and otherwise to the one it comes
        before in the same way.
    """
    of_the_wave = sorted(other for other, wave in waves.items() if wave == wave_type)
    bounds = {
        other
        for other in of_the_wave
        if _LOWER_BOUND.search(headers[other]) or _UPPER_BOUND.search(headers[other])
    }
    mains = [other for other in of_the_wave if other not in bounds]
    for bound in sorted(bounds):
        if not pattern.search(headers[bound]):
            continue
        owners = mains[:1] if len(mains) == 1 else []
        for step in (-1, 1):
            # Walk over the bounds that stand between this one and a velocity.
            other = bound + step
            while other in bounds:
                other += step
            if other in mains:
                owners.append(other)
        if owners[:1] == [column]:
            return bound
    return None


def comment(grid: Grid) -> str | None:
    """Return the comment a sheet gives about its test.

    The block of details at the top of a sheet may hold a line labelled
    ``Comments:`` with the comment in a cell to its right. The workbooks of
    crosshole tests say there what the paths between their boreholes cross
    (``S to R1: Across improvements; S to R2: Between improvements.``),
    which decides what a velocity measured along them is a velocity of.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.

    Returns
    -------
    str or None
        The words, with single spaces, of the first cell that holds words to
        the right of a cell that reads ``Comments:`` or ``Comment:``, among
        the first rows of the sheet. None if no such line has words beside
        its label.
    """
    for row in grid[:_HEADER_SEARCH_ROWS]:
        for index, cell in enumerate(row):
            if not (isinstance(cell, str) and _COMMENT_LABEL.fullmatch(cell)):
                continue
            for beside in row[index + 1 :]:
                if (
                    isinstance(beside, str)
                    and text_of(beside)
                    and _number(beside) is None
                ):
                    return text_of(beside)
    return None


def _rows_of_a_column(
    grid: Grid, first_row: int, column: int, depth_at: Sequence[int]
) -> Iterator[tuple[float | None, float, tuple[int, list[float | None]]]]:
    """Give the rows of a velocity column that hold a velocity.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    first_row : int
        The first row under the column's header.
    column : int
        The column of the velocities.
    depth_at : Sequence[int]
        The columns of its depths, the first the depth (or the top of an
        interval).

    Yields
    ------
    tuple[float | None, float, tuple[int, list[float | None]]]
        For each row that holds a velocity, in order: its depth (None if a
        column of depths is empty in it), its velocity, and the row with its
        depths.
    """
    for data_row in range(first_row, len(grid)):
        velocity = _number(cell_at(grid[data_row], column))
        if velocity is None:
            continue
        depths = [_number(cell_at(grid[data_row], at)) for at in depth_at]
        first_depth = None if not depths or None in depths else depths[0]
        yield first_depth, velocity, (data_row, depths)


def _down_to_the_turn[T](
    rows: Iterable[tuple[float | None, float, T]], low: float, high: float
) -> tuple[list[tuple[float, float, T]], int, int, int]:
    """Read the velocities of a profile down to where its depths turn back.

    Parameters
    ----------
    rows : Iterable[tuple[float | None, float, T]]
        The depth (None where a row gives none), the velocity and whatever
        else of each row that holds a velocity, in order.
    low, high : float
        The bounds of a usable velocity.

    Returns
    -------
    tuple[list[tuple[float, float, T]], int, int, int]
        The rows kept: those with a depth and a velocity within the bounds,
        before the depths turned back. Then how many velocities came before
        the turn, how many of those were out of bounds, and how many came
        after it: once a depth steps against the direction of the first
        step, the table has ended, and what follows is not of this profile.
    """
    kept: list[tuple[float, float, T]] = []
    values = out_of_bounds = ignored_below = 0
    previous: float | None = None
    direction = 0.0
    for depth, velocity, payload in rows:
        step = 0.0 if depth is None or previous is None else depth - previous
        if ignored_below or step * direction < 0:
            # The depths have turned back: the table has ended.
            ignored_below += 1
            continue
        if depth is not None:
            previous = depth
            direction = direction or step
        values += 1
        if not low <= velocity <= high:
            out_of_bounds += 1
            continue
        if depth is None:
            continue
        kept.append((depth, velocity, payload))
    return kept, values, out_of_bounds, ignored_below


def velocity_columns(
    grid: Grid, parameters: VelocityParameters
) -> list[VelocityColumn]:
    """Find the velocity columns of a sheet and judge each one.

    A column is a velocity column when its header names a shear wave or a
    pressure wave and does not give a unit of millimetres or centimetres per
    second (the cone's push speed) or name another quantity. A wave named
    in words must also be called a velocity or have metres per second as its
    unit. The header is the naming cell and the text cells stacked under it.
    Columns that give a lower or an upper bound supply the bounds of the
    velocity column they stand beside. The depths are read from the nearest
    depth columns among the same header rows: a top and a bottom side by
    side, or one depth. A column headed as the depth of something else is
    not a depth column.

    A column's readings end where its depths turn back (go up after going
    down, or down after going up): what lies below is another table. Depths
    may run downwards or upwards. Depths written as negative numbers are
    metres below ground level and are stored as positive depths.

    A column is a measured profile unless, in this order: the sheet gives it
    no depth; it has fewer than two readings; its header numbers the
    quantity or calls it extrapolated, correlated, estimated or predicted;
    or it has a value on nearly every row of a CPT, which marks an estimate
    worked out from the CPT. That is so when its readings are closer
    together than any seismic test's, or when its table holds a cone trace
    (cone resistance or sleeve friction), it has a value on at least half
    of that trace's rows and its readings are no further apart than a
    cone's rows can be.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    parameters : VelocityParameters
        The bounds of a usable velocity for each wave, and the reading
        spacing below which a column is an estimate.

    Returns
    -------
    list[VelocityColumn]
        The main velocity columns that hold at least one numeric value, in
        the order their headers are met, top to bottom and left to right.
    """
    found = []
    in_a_header: set[tuple[int, int]] = set()
    for row in range(min(len(grid), _HEADER_SEARCH_ROWS)):
        for column in range(len(grid[row])):
            cell = cell_at(grid[row], column)
            if (row, column) in in_a_header or not _is_header_text(cell):
                continue
            if len(text_of(cell)) > _LONGEST_HEADER_CELL:
                continue
            stack = _header_stack(grid, row, column)
            header = " | ".join(stack)
            wave_type = _wave_type(header)
            if wave_type is None:
                continue
            in_a_header.update((row + below, column) for below in range(len(stack)))
            if _LOWER_BOUND.search(header) or _UPPER_BOUND.search(header):
                continue
            velocity_column = _column_under(
                grid,
                range(row, row + len(stack)),
                column,
                header,
                wave_type,
                parameters,
            )
            if velocity_column is not None:
                found.append(velocity_column)
    return found


def _column_under(
    grid: Grid,
    band: range,
    column: int,
    header: str,
    wave_type: str,
    parameters: VelocityParameters,
) -> VelocityColumn | None:
    """Read the velocity column under a header and judge it.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    band : range
        The rows of the column's header. Its depth columns, its bounds and
        any cone trace beside it are found by their headers over these
        rows, and its readings begin in the row under them.
    column : int
        The velocity column.
    header : str
        The cells of its header, top to bottom, joined by `` | ``.
    wave_type : str
        ``S`` or ``P``: the wave its header names.
    parameters : VelocityParameters
        The bounds of a usable velocity for each wave, and the reading
        spacing below which a column is an estimate.

    Returns
    -------
    VelocityColumn or None
        The column, its readings and the decision made about it, as
        :func:`velocity_columns` describes them; None if it holds no
        numeric value down to where its depths turn back.
    """
    bounds = {
        "S": parameters.s_wave_bounds_m_per_s,
        "P": parameters.p_wave_bounds_m_per_s,
    }
    headers = _band_headers(grid, band)
    waves = {other: _wave_type(text) for other, text in headers.items()}
    velocity_like = {other for other, wave in waves.items() if wave}
    depth_kind, depth_at = _depth_columns(headers, column, velocity_like)
    lower_at = _bound_column(headers, waves, wave_type, _LOWER_BOUND, column)
    upper_at = _bound_column(headers, waves, wave_type, _UPPER_BOUND, column)
    low, high = bounds[wave_type]
    kept, values, out_of_bounds, ignored_below = _down_to_the_turn(
        _rows_of_a_column(grid, band.stop, column, depth_at), low, high
    )
    reading_depths = [first_depth for first_depth, _, _ in kept]
    readings = [
        Reading(
            top_depth_m=first_depth if depth_kind == "interval" else None,
            bottom_depth_m=depths[1] if depth_kind == "interval" else None,
            depth_m=first_depth if depth_kind == "point" else None,
            velocity_m_per_s=velocity,
            lower_bound_m_per_s=None
            if lower_at is None
            else _number(cell_at(grid[data_row], lower_at)),
            upper_bound_m_per_s=None
            if upper_at is None
            else _number(cell_at(grid[data_row], upper_at)),
        )
        for first_depth, velocity, (data_row, depths) in kept
    ]
    if not values:
        return None
    depths_negated, readings = _made_positive(readings, reading_depths)
    spacing = _median_spacing(reading_depths)
    return VelocityColumn(
        header_row=band.start,
        column_index=column,
        header=header,
        wave_type=wave_type,
        depth_kind=depth_kind or None,
        depth_headers=tuple(headers[at] for at in depth_at),
        depths_negated=depths_negated,
        readings=tuple(readings),
        values=values,
        out_of_bounds=out_of_bounds,
        ignored_below=ignored_below,
        median_spacing_m=spacing,
        rejection_reason=_rejection_reason(
            header,
            depth_kind,
            spacing,
            _on_a_cone_trace_in_band(grid, band.stop, column, headers, velocity_like),
            parameters,
        ),
    )


NO_SHEET = -1
"""The header row and the column of a profile that was not read from a
sheet (the velocities of a test of an AGS file)."""


def profile_of_rows(
    header: str,
    depth_header: str,
    rows: Sequence[tuple[float | None, float]],
    parameters: VelocityParameters,
) -> VelocityColumn:
    """Judge shear wave velocities that a file gives row by row, outside a sheet.

    The velocities are judged as a shear wave column of a sheet with one
    column of depths is: by the same bounds, with the same end where the
    depths turn back, and with the same reasons for not being a measured
    profile.

    Parameters
    ----------
    header : str
        What the file calls the velocities.
    depth_header : str
        What it calls their depths.
    rows : Sequence[tuple[float or None, float]]
        The depth and the velocity of each row that has a velocity, in the
        order of the file. The depth is None where the row gives none.
    parameters : VelocityParameters
        The bounds of a usable shear wave velocity, and the reading spacing
        below which the velocities are an estimate.

    Returns
    -------
    VelocityColumn
        The profile, a point profile of the shear wave. Its header row and
        its column are ``NO_SHEET``.
    """
    low, high = parameters.s_wave_bounds_m_per_s
    kept, values, out_of_bounds, ignored_below = _down_to_the_turn(
        ((depth, velocity, None) for depth, velocity in rows), low, high
    )
    readings = [
        Reading(None, None, depth, velocity, None, None) for depth, velocity, _ in kept
    ]
    spacing = _median_spacing(
        [reading.depth_m for reading in readings if reading.depth_m is not None]
    )
    return VelocityColumn(
        header_row=NO_SHEET,
        column_index=NO_SHEET,
        header=header,
        wave_type="S",
        depth_kind="point",
        depth_headers=(depth_header,),
        depths_negated=False,
        readings=tuple(readings),
        values=values,
        out_of_bounds=out_of_bounds,
        ignored_below=ignored_below,
        median_spacing_m=spacing,
        rejection_reason=_rejection_reason(header, "point", spacing, False, parameters),
    )
