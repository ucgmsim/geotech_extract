"""Find the table of a sounding in the cells of a sheet.

A sheet is a grid of cells: a worksheet, a text file, or the table of one
sounding in an AGS file. The table of a sounding is found by its header: a
row whose cells are exactly the names of the depth, the cone resistance and
the sleeve friction (see :mod:`geotech_extract.cpt.names`). Which column is
which is decided by those names alone; the numbers decide only where the
table begins and ends and whether a named column holds anything.

Where it sits in a run: ``record._read_sheet`` calls :func:`find_table` for
each sheet, after ``grids.in_the_units_its_values_bear_out``, and gives the
table it finds to ``trace.read_trace``. This file reads each cell of a
header with ``names.read_cell``.

When you would change it: when a sheet holds a table whose header names a
listed combination, but the table is still not read (a header in another
place or form). A new name of a column needs no change here: see
docs/tasks/add-a-column-name-or-layout.md.

Be careful: the reasons why a sheet gives no table are stored words, in
``results/cpt_sheets.csv``. A change to how the columns are chosen moves the
columns of other sheets too: compare the results before and after.
"""

import math
import numbers
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Self

import numpy as np

from geotech_extract.cells import cell_at, holds_something
from geotech_extract.cpt import names
from geotech_extract.cpt.names import HeaderCell
from geotech_extract.parameters import CptParameters

Grid = Sequence[Sequence[Any]]
"""The cells of a sheet, row by row. The rows need not be of one length."""

NO_NAMES = "no row names two of the depth, the cone resistance and the sleeve friction"
NO_DATA = "no rows of numbers under the header"
UNLISTED = "this combination of names has not been seen before"
SAME_DEPTH = "the depths do not change from row to row"
OTHER_COLUMNS = "two rows of names over the table give the {} different columns"

_REQUIRED = ("depth", "qc", "fs")
_WORDS = {
    "depth": "depth",
    "qc": "cone resistance",
    "fs": "sleeve friction",
    "u": "pore pressure",
}
# A header may name a column in a row above its names row: "Depth" over an
# empty cell of the row that holds "qc", "fs" and "u2".
_ROWS_ABOVE = 2
# Between the names and the data there may be rows of units and blank rows.
_ROWS_BETWEEN = 6
# A table goes on after a break of at most this many rows that are not data
# (a row of averages, a blank row and the header written again for a new
# page), if its depths go on within this many of their usual steps.
_ROWS_OF_A_BREAK = 6
_STEPS_OVER_A_BREAK = 10
# After a longer break the depths must go on by a step for each row of the
# break, to within this many steps (commit 5221da0).
_A_STEP_OR_SO = 1.01
# Where _ROWS_ABOVE, _ROWS_BETWEEN, _ROWS_OF_A_BREAK and _STEPS_OVER_A_BREAK
# come from: they came with the reading of tables by names (commit 6851766),
# which was compared with the extraction before it on the 3,270 records of
# the reference sample. Commit 12dd4fd made _ROWS_BETWEEN 6, where it was 4.
# They were set by hand; no study of each value is recorded.


@dataclass(frozen=True)
class Rules:
    """What decides whether a sheet holds the table of a sounding.

    Attributes
    ----------
    names : names.Lexicon
        The names of the columns, each with its quantity.
    combinations : tuple[tuple[str, str, str, str], ...]
        The names that have been seen together in a header, for the depth,
        the cone resistance, the sleeve friction and the pore pressure (or
        an empty text), in order of preference.
    take_unlisted : bool
        Whether a table is taken whose names are not a listed combination.
    min_numbers : int
        A column must hold more numbers than this to be taken.
    """

    names: names.Lexicon
    combinations: tuple[tuple[str, str, str, str], ...]
    take_unlisted: bool
    min_numbers: int

    @classmethod
    def of(cls, parameters: CptParameters) -> Self:
        """Take the rules from the parameters of the CPT extraction.

        Parameters
        ----------
        parameters : CptParameters
            The parameters.

        Returns
        -------
        Self
            The rules.
        """
        combinations = tuple(
            (
                names.as_listed(depth),
                names.as_listed(qc),
                names.as_listed(fs),
                names.as_listed(u),
            )
            for depth, qc, fs, u in parameters.column_name_combinations
        )
        return cls(
            names=names.lexicon(combinations),
            combinations=combinations,
            take_unlisted=parameters.take_unlisted_column_name_combinations,
            min_numbers=parameters.min_num_data_points_per_column,
        )


@dataclass(frozen=True)
class Column:
    """A column of a table and what its header says of it.

    Attributes
    ----------
    quantity : str
        ``depth``, ``qc``, ``fs`` or ``u``.
    index : int
        The place of the column in the grid, from 0.
    name : str
        The name it was known by, as it is listed.
    header : str
        The cell that names it, as written.
    unit : str or None
        The unit stated for it, in the cell that names it or in a row of
        units; None if none is stated.
    factor : float or None
        What brings a value in that unit to metres or megapascals.
    """

    quantity: str
    index: int
    name: str
    header: str
    unit: str | None
    factor: float | None


@dataclass(frozen=True)
class Table:
    """The table of a sounding.

    Attributes
    ----------
    names_row : int
        The row of the grid that names the columns, from 0.
    header_rows : tuple[int, ...]
        The rows that the names and the units were read from.
    data_rows : tuple[int, ...]
        The rows that hold a depth, in the order of the grid.
    columns : Mapping[str, Column]
        The column of the depth, the cone resistance and the sleeve
        friction, and of the pore pressure if the table has one.
    listed : bool
        Whether the names of the columns are a listed combination.
    notes : tuple[str, ...]
        What else the report of the sheets should say of the table.
    """

    names_row: int
    header_rows: tuple[int, ...]
    data_rows: tuple[int, ...]
    columns: Mapping[str, Column]
    listed: bool
    notes: tuple[str, ...]


@dataclass(frozen=True)
class NoTable:
    """Why a sheet gives no table of a sounding.

    Attributes
    ----------
    reason : str
        Why.
    names_row : int or None
        The row that came nearest to a header, if any names a quantity.
    header : tuple[Any, ...]
        The cells of that row that hold something, as written.
    """

    reason: str
    names_row: int | None
    header: tuple[Any, ...]


def number(cell: object) -> float | None:
    """Read a cell as a number.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    float or None
        The number the cell holds, as a number or as text; None if it holds
        none, or one that is not finite.
    """
    if isinstance(cell, bool):
        return None
    if isinstance(cell, numbers.Real):
        value = float(cell)
    elif isinstance(cell, str):
        try:
            value = float(cell)
        except ValueError:
            return None
    else:
        return None
    return value if math.isfinite(value) else None


def written(row: Sequence[Any]) -> tuple[Any, ...]:
    """Give the cells of a row that hold something.

    Parameters
    ----------
    row : Sequence[Any]
        A row of a grid.

    Returns
    -------
    tuple[Any, ...]
        Those cells, as written.
    """
    return tuple(cell for cell in row if holds_something(cell))


def find_table(grid: Grid, rules: Rules) -> Table | NoTable:
    """Find the table of a sounding in a sheet.

    A row that names two or more of the depth, the cone resistance and the
    sleeve friction may be a header. The rows directly above and below it
    belong to the header too. Such rows are tried from the top of the sheet,
    and the first that has a table under it is taken.

    Several such rows may stand together. Then each is tried, and the one
    with the longest table under it is the header. But another row may give
    a table as long, and put one of the quantities in another column. Then
    it is not known which column holds that quantity, and the sheet gives no
    table.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    rules : Rules
        The names of the columns and what to do with them.

    Returns
    -------
    Table or NoTable
        The table, or why the sheet gives none: the reason of the first
        header tried, if the sheet has one.
    """
    parsed, candidates = _header_rows(grid, rules)
    headers = set(candidates)
    failures: list[NoTable] = []
    tried: set[int] = set()
    for index in candidates:
        if index in tried:
            continue
        last = index
        while last + 1 in headers:
            last += 1
        tried.update(range(index, last + 1))
        found = _best_table_of_a_group(
            grid, parsed, index, last, headers, rules, failures
        )
        if found is not None:
            return found
    if failures:
        return failures[0]
    return _no_names(grid, parsed)


def _header_rows(
    grid: Grid, rules: Rules
) -> tuple[dict[int, list[HeaderCell]], list[int]]:
    """Read the rows of a sheet as header cells, and find the rows that may be a header.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    rules : Rules
        The names of the columns.

    Returns
    -------
    tuple[dict[int, list[HeaderCell]], list[int]]
        What each cell says as a header cell, by row, for each row that holds
        some text. And the rows that name two or more of the depth, the cone
        resistance and the sleeve friction, from the top.
    """
    # What each text says as a header cell. A sheet repeats the same texts
    # many times, so each text is read once (a cell that is not text is
    # read as the empty text).
    read: dict[str, HeaderCell] = {}
    parsed: dict[int, list[HeaderCell]] = {}
    candidates: list[int] = []
    for index, row in enumerate(grid):
        if not any(isinstance(cell, str) and cell.strip() for cell in row):
            continue
        cells = []
        for cell in row:
            key = cell if isinstance(cell, str) else ""
            if key not in read:
                read[key] = names.read_cell(key, rules.names)
            cells.append(read[key])
        parsed[index] = cells
        if len(_quantities(cells) & set(_REQUIRED)) >= 2:
            candidates.append(index)
    return parsed, candidates


def _best_table_of_a_group(
    grid: Grid,
    parsed: Mapping[int, Sequence[HeaderCell]],
    first: int,
    last: int,
    headers: set[int],
    rules: Rules,
    failures: list[NoTable],
) -> Table | NoTable | None:
    """Try each row of a group of header rows as the names row, and take the best table.

    Each of the rows of names that stand together is tried as the names row.
    The one with the longest table under it is the header, because a sheet
    may hold part of its table again beside it, under a header of its own.
    Of rows with tables as long, the one that names the most quantities
    wins, and of those the upper one. This is allowed only if they give each
    quantity the same column. Two such rows are found over a logger's rows of
    pairs: the file's own header, and the row of names built over the values
    moved together.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    parsed : Mapping[int, Sequence[HeaderCell]]
        What each cell says as a header cell, by row.
    first, last : int
        The first and the last row of the group.
    headers : set[int]
        Every row of the sheet that may be a header.
    rules : Rules
        The names of the columns and what to do with them.
    failures : list[NoTable]
        Why each row tried gave no table is added to it, in the order tried.

    Returns
    -------
    Table or NoTable or None
        The best table. Or why it is not taken: another row with a table as
        long gives one of its quantities another column. Or None, where no
        row of the group has a table under it.
    """
    in_order = sorted(
        range(first, last + 1),
        key=lambda row: (-len(_quantities(parsed[row])), row),
    )
    best: Table | None = None
    found_tables: list[Table] = []
    for names_row in in_order:
        found = _table_under(grid, parsed, names_row, last, headers, rules)
        if isinstance(found, NoTable):
            failures.append(found)
            continue
        found_tables.append(found)
        if best is None or len(found.data_rows) > len(best.data_rows):
            best = found
    if best is None:
        return None
    moved = _moved_quantity(best, found_tables)
    if moved is not None:
        return NoTable(
            other_columns(moved),
            best.names_row,
            written(grid[best.names_row]),
        )
    return best


def _no_names(grid: Grid, parsed: Mapping[int, Sequence[HeaderCell]]) -> NoTable:
    """Say that a sheet has no header, and show the row nearest to one.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    parsed : Mapping[int, Sequence[HeaderCell]]
        What each cell says as a header cell, by row, from the top (as
        :func:`_header_rows` gives it).

    Returns
    -------
    NoTable
        The reason ``NO_NAMES``, with the row that names the most quantities,
        and of those the upper one; or with no row, where no row names one.
    """
    nearest = None
    most = 0
    for row, cells in parsed.items():
        count = len(_quantities(cells))
        # The rows come from the top, so a row that names only as many
        # quantities as one above it does not replace it.
        if count > most:
            nearest = row
            most = count
    header = () if nearest is None else written(grid[nearest])
    return NoTable(NO_NAMES, nearest, header)


def other_columns(quantity: str) -> str:
    """Say that two rows of names over a table give a quantity different columns.

    Parameters
    ----------
    quantity : str
        ``depth``, ``qc``, ``fs`` or ``u``.

    Returns
    -------
    str
        The reason a sheet gives no table.
    """
    return OTHER_COLUMNS.format(_WORDS[quantity])


def _moved_quantity(best: Table, found: Sequence[Table]) -> str | None:
    """Say which quantity another header over as long a table gives another column.

    Parameters
    ----------
    best : Table
        The table chosen of those under rows of names that stand together.
    found : Sequence[Table]
        The tables under each of those rows.

    Returns
    -------
    str or None
        The first quantity, in the order of the chosen table's columns, that
        a table as long as the chosen one reads from another column; None if
        every such table reads each of its quantities from the same column.
    """
    for other in found:
        if len(other.data_rows) != len(best.data_rows):
            continue
        for quantity, column in best.columns.items():
            if (
                quantity in other.columns
                and other.columns[quantity].index != column.index
            ):
                return quantity
    return None


def _quantities(cells: Sequence[HeaderCell]) -> set[str]:
    """Give the quantities that the cells of a row name.

    Parameters
    ----------
    cells : Sequence[HeaderCell]
        The cells of a row, as read.

    Returns
    -------
    set[str]
        The quantities.
    """
    return {cell.quantity for cell in cells if cell.quantity is not None}


def _table_under(
    grid: Grid,
    parsed: Mapping[int, Sequence[HeaderCell]],
    names_row: int,
    last_header_row: int,
    headers: set[int],
    rules: Rules,
) -> Table | NoTable:
    """Read the table under a row of names.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    parsed : Mapping[int, Sequence[HeaderCell]]
        What the cells of each row that holds text say.
    names_row : int
        The row of names.
    last_header_row : int
        The last of the rows of names that stand together with it.
    headers : set[int]
        Every row of the sheet that could be a row of names.
    rules : Rules
        The names of the columns and what to do with them.

    Returns
    -------
    Table or NoTable
        The table, or why there is none under this row.
    """
    refusal_header = written(grid[names_row])
    named, header_rows = _named_columns(parsed, names_row)
    missing = [q for q in _REQUIRED if q not in _quantities(list(named.values()))]
    if missing:
        reason = "the header names no " + " and no ".join(_WORDS[q] for q in missing)
        return NoTable(reason, names_row, refusal_header)
    depth_columns = [index for index, cell in named.items() if cell.quantity == "depth"]
    below = _units_below(
        grid, parsed, names_row, last_header_row, headers, depth_columns
    )
    if below.first_data_row is None:
        return NoTable(NO_DATA, names_row, refusal_header)
    header_rows += below.unit_rows
    data_rows, breaks, left_below = _scan_data_rows(
        grid, below.first_data_row, depth_columns
    )
    usable, too_few, depth_does_not_change = _usable_columns(
        grid, named, data_rows, below, rules.min_numbers
    )
    chosen = _chosen_columns(usable, depth_does_not_change, rules)
    if isinstance(chosen, str):
        return NoTable(chosen, names_row, refusal_header)
    columns, listed = chosen
    notes = [
        f"the column {cell.text!r} holds too few numbers"
        for cell in too_few
        if cell.quantity not in columns
    ]
    if not listed:
        notes.append(UNLISTED)
    if breaks == 1:
        notes.append("the table goes on after 1 break")
    elif breaks > 1:
        notes.append(f"the table goes on after {breaks} breaks")
    if left_below:
        notes.append(
            f"{left_below} rows of numbers below the end of the table were not taken"
        )
    return Table(
        names_row,
        tuple(sorted(header_rows)),
        tuple(data_rows),
        columns,
        listed,
        tuple(notes),
    )


def _named_columns(
    parsed: Mapping[int, Sequence[HeaderCell]], names_row: int
) -> tuple[dict[int, HeaderCell], list[int]]:
    """Read the names of the columns from a row of names and the rows above it.

    A cell of a row above names its column where the row of names holds
    nothing there and no column yet has its quantity: "Depth" over an empty
    cell of the row that holds "qc", "fs" and "u2". A number in the row of
    names is not text: it leaves the cell above free to name. A column that
    a row nearer the names has named is not named again by a farther row.
    The rows above are read upwards, at most ``_ROWS_ABOVE`` of them, up to
    the first that holds no text.

    Parameters
    ----------
    parsed : Mapping[int, Sequence[HeaderCell]]
        What the cells of each row that holds text say.
    names_row : int
        The row of names.

    Returns
    -------
    tuple[dict[int, HeaderCell], list[int]]
        The cell that names each column, by the place of the column: those
        of the row of names from the left, then those of the rows above,
        the nearest row first; and the row of names with each row above
        that names a column, upwards.
    """
    cells = parsed[names_row]
    named = {index: cell for index, cell in enumerate(cells) if cell.quantity}
    header_rows = [names_row]
    for above in range(names_row - 1, names_row - 1 - _ROWS_ABOVE, -1):
        if above < 0 or above not in parsed:
            break
        gave = False
        for index, cell in enumerate(parsed[above]):
            taken = index in named or (index < len(cells) and cells[index].text)
            if (
                cell.quantity
                and not taken
                and cell.quantity not in _quantities(list(named.values()))
            ):
                named[index] = cell
                gave = True
        if gave:
            header_rows.append(above)
    return named, header_rows


class _UnitsBelow(NamedTuple):
    """What the rows under a row of names say, down to the first row of data.

    Attributes
    ----------
    first_data_row : int or None
        The first row that holds a depth, even one that could be a row of
        names (the depth is looked for before the row is taken for names);
        None if none stands near enough under the names, or if a row that
        could be a row of names, below those that stand together, comes
        before any depth.
    unit_of_column : dict[int, HeaderCell]
        For a column, the first cell under the names in it that states a
        unit alone.
    unit_of_quantity : dict[str, HeaderCell]
        For a quantity, the first cell under the names that names it with a
        unit, in whichever column.
    unit_rows : list[int]
        The rows that state a unit, downwards.
    """

    first_data_row: int | None
    unit_of_column: dict[int, HeaderCell]
    unit_of_quantity: dict[str, HeaderCell]
    unit_rows: list[int]


def _units_below(
    grid: Grid,
    parsed: Mapping[int, Sequence[HeaderCell]],
    names_row: int,
    last_header_row: int,
    headers: set[int],
    depth_columns: Sequence[int],
) -> _UnitsBelow:
    """Read the rows under a row of names, down to the first row of data.

    The first row that holds a depth is the first row of data. At most
    ``_ROWS_BETWEEN`` rows may stand between it and the names (rows of
    units, blank rows and others), and none of them may be a row that could
    be a row of names, below those that stand together with this one. A
    cell of those rows that states a unit alone gives the unit of its
    column; one that names a quantity and states a unit gives the unit of
    that quantity.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    parsed : Mapping[int, Sequence[HeaderCell]]
        What the cells of each row that holds text say.
    names_row : int
        The row of names.
    last_header_row : int
        The last of the rows of names that stand together with it.
    headers : set[int]
        Every row of the sheet that could be a row of names.
    depth_columns : Sequence[int]
        The columns named for the depth.

    Returns
    -------
    _UnitsBelow
        The first row of data, if there is one, and the units stated above
        it, with the rows that state them.
    """
    unit_of_column: dict[int, HeaderCell] = {}
    unit_of_quantity: dict[str, HeaderCell] = {}
    unit_rows: list[int] = []
    first = None
    for below in range(names_row + 1, min(len(grid), names_row + 2 + _ROWS_BETWEEN)):
        if _depth_in(grid[below], depth_columns) is not None:
            first = below
            break
        if below in headers and below > last_header_row:
            break
        gave = False
        for index, cell in enumerate(parsed.get(below, ())):
            if cell.unit is None:
                continue
            gave = True
            if cell.quantity is None:
                unit_of_column.setdefault(index, cell)
            else:
                # A cell that names a quantity and a unit says the unit of
                # that quantity, in whichever column the names row has it.
                unit_of_quantity.setdefault(cell.quantity, cell)
        if gave:
            unit_rows.append(below)
    return _UnitsBelow(first, unit_of_column, unit_of_quantity, unit_rows)


def _depth_in(row: Sequence[Any], depth_columns: Sequence[int]) -> float | None:
    """Give the depth of a row.

    Parameters
    ----------
    row : Sequence[Any]
        A row of the grid.
    depth_columns : Sequence[int]
        The columns named for the depth.

    Returns
    -------
    float or None
        The number in the first of those columns, in their order, that holds
        one; None if none does.
    """
    found = (number(cell_at(row, index)) for index in depth_columns)
    return next((depth for depth in found if depth is not None), None)


class _DataRows(NamedTuple):
    """The rows of a table, and what stands among and below them.

    Attributes
    ----------
    rows : list[int]
        The rows taken, in the order of the grid.
    breaks : int
        How many breaks the table goes on after.
    left_below : int
        How many rows with a depth stand below the end of the table, not
        taken.
    """

    rows: list[int]
    breaks: int
    left_below: int


def _scan_data_rows(grid: Grid, first: int, depth_columns: Sequence[int]) -> _DataRows:
    """Take the rows of a table, from its first row of data down.

    A row with a depth (see :func:`_depth_in`) is taken while the table goes
    on, whether or not its depth rises. A row without a depth ends the table
    if it is blank or if a column named for the depth holds something in it
    (words, or any other cell that is not empty, a number that is not finite
    among them); any other is passed over, and the table goes on.

    After its end, each row without a depth lengthens the break, and the
    next row with a depth goes on from the last depth taken (after a row of
    averages, a blank row, the header written again for a new page) where:

    - the break is of at most ``_ROWS_OF_A_BREAK`` rows, and the depth lies
      at or beyond the last, by at most ``_STEPS_OVER_A_BREAK`` steps or a
      quarter of a metre, whichever is more (at the last depth itself where
      the table has no step); or
    - the depth lies beyond the last by a step for each row of the break and
      one more, to within ``_A_STEP_OR_SO`` steps: those rows were emptied
      in place and stand for the depths they held.

    A step is the median of the rises of the depth from row to row of the
    rows taken so far, a break's included; a table whose depth has not
    risen has none. Where the depth goes on, the row is taken and the break
    counted. Where it does not, the table is over: that row and every row
    with a depth below it are left below.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    first : int
        The first row of data.
    depth_columns : Sequence[int]
        The columns named for the depth.

    Returns
    -------
    _DataRows
        The rows taken, the breaks and the rows left below.
    """
    data_rows: list[int] = []
    steps: list[float] = []
    last: float | None = None
    breaks = 0
    left_below = 0
    # How many rows that are not data have passed since the table ended;
    # None while the table goes on, and for good once it cannot go on.
    since_the_end: int | None = None
    over = False
    for index in range(first, len(grid)):
        row = grid[index]
        depth = _depth_in(row, depth_columns)
        if depth is None:
            if since_the_end is not None:
                since_the_end += 1
            elif not written(row) or any(
                holds_something(cell_at(row, column)) for column in depth_columns
            ):
                since_the_end = 1
            continue
        if since_the_end is not None:
            step = float(np.median(steps)) if steps else 0.0
            gap = depth - last if last is not None else -1.0
            # At least a quarter of a metre, in the unit of the sheet: set by
            # hand in commit 6851766; no study is recorded.
            reach = max(_STEPS_OVER_A_BREAK * step, 0.25) if steps else 0.0
            stood_for = (since_the_end + 1) * step
            goes_on = not over and (
                (since_the_end <= _ROWS_OF_A_BREAK and 0 <= gap <= reach)
                or (step > 0 and abs(gap - stood_for) <= _A_STEP_OR_SO * step)
            )
            if not goes_on:
                over = True
                left_below += 1
                continue
            since_the_end = None
            breaks += 1
        if last is not None and depth > last:
            steps.append(depth - last)
        last = depth
        data_rows.append(index)
    return _DataRows(data_rows, breaks, left_below)


def _usable_columns(
    grid: Grid,
    named: Mapping[int, HeaderCell],
    data_rows: Sequence[int],
    below: _UnitsBelow,
    min_numbers: int,
) -> tuple[list[Column], list[HeaderCell], bool]:
    """Tell the named columns that hold enough numbers from those that do not.

    A column must hold more than ``min_numbers`` numbers on the rows of the
    table. A depth must hold more than that many different numbers: a depth
    is a column that changes, and one that holds the same number on every
    row is something else with a name like a depth's.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    named : Mapping[int, HeaderCell]
        The cell that names each column, by the place of the column.
    data_rows : Sequence[int]
        The rows of the table.
    below : _UnitsBelow
        What the rows under the names say.
    min_numbers : int
        The most numbers that are too few.

    Returns
    -------
    tuple[list[Column], list[HeaderCell], bool]
        The columns that hold enough, from the left, each with the unit
        stated for it; the cells that name the others, from the left; and
        whether one of the others holds more than ``min_numbers`` numbers,
        too few of them different.
    """
    usable: list[Column] = []
    too_few: list[HeaderCell] = []
    depth_does_not_change = False
    for index, cell in sorted(named.items()):
        held = [number(cell_at(grid[row], index)) for row in data_rows]
        numbers_held = [value for value in held if value is not None]
        enough = len(set(numbers_held) if cell.quantity == "depth" else numbers_held)
        if enough > min_numbers:
            usable.append(_column(index, cell, below))
        else:
            too_few.append(cell)
            depth_does_not_change = (
                depth_does_not_change or len(numbers_held) > min_numbers
            )
    return usable, too_few, depth_does_not_change


def _column(index: int, cell: HeaderCell, below: _UnitsBelow) -> Column:
    """Make a named column of a table, with the unit stated for it.

    The unit is the one in the cell that names the column; else the first
    stated with the column's quantity under the names; else the first
    stated alone under the names in the column, if it is a unit of the
    quantity's kind (a length or a pressure); else none.

    Parameters
    ----------
    index : int
        The place of the column in the grid.
    cell : HeaderCell
        The cell that names it.
    below : _UnitsBelow
        What the rows under the names say.

    Returns
    -------
    Column
        The column.
    """
    stated = cell if cell.unit else below.unit_of_quantity.get(cell.quantity or "")
    if stated is None:
        below_it = below.unit_of_column.get(index)
        if (
            below_it is not None
            and names.kind_of(below_it.unit) == names.KIND_OF[cell.quantity or ""]
        ):
            stated = below_it
    return Column(
        cell.quantity or "",
        index,
        cell.name or "",
        cell.text,
        None if stated is None else stated.unit,
        None if stated is None else stated.factor,
    )


def _chosen_columns(
    usable: Sequence[Column], depth_does_not_change: bool, rules: Rules
) -> tuple[dict[str, Column], bool] | str:
    """Choose the column of each quantity of a table.

    The columns are those of the first listed combination of names that the
    table holds; where none fits, a column is chosen for each quantity one
    by one, and the table is taken only if the depth, the cone resistance
    and the sleeve friction each have one and the rules take names that
    have not been seen together.

    Parameters
    ----------
    usable : Sequence[Column]
        The named columns that hold enough numbers, from the left.
    depth_does_not_change : bool
        Whether a named column that does not hold enough numbers holds more
        than the least, too few of them different.
    rules : Rules
        The names of the columns and what to do with them.

    Returns
    -------
    tuple[dict[str, Column], bool] or str
        The column of each quantity, and whether their names are a listed
        combination; or why the table is not taken.
    """
    chosen = _listed_columns(usable, rules)
    if chosen is not None:
        return chosen, True
    chosen = _columns_one_by_one(usable, rules)
    missing = [q for q in _REQUIRED if q not in chosen]
    if missing:
        reason = f"the column of the {_WORDS[missing[0]]} holds too few numbers"
        if missing[0] == "depth" and depth_does_not_change:
            reason = SAME_DEPTH
        return reason
    if not rules.take_unlisted:
        together = ", ".join(repr(column.name) for column in chosen.values())
        return f"the names {together} have not been seen together in a header"
    return chosen, False


def _listed_columns(usable: Sequence[Column], rules: Rules) -> dict[str, Column] | None:
    """Choose the columns of the first listed combination that the table holds.

    The combinations are tried in the order of the list, and the first that
    fits is taken. A combination fits if each of its names is the name of a
    column; of several columns with one name, the leftmost is taken. Two
    more rules decide whether it fits:

    - A combination without a pore pressure (its fourth name ``""``) fits
      only a table that has no column of a pore pressure.
    - The depth taken is the column of a depth nearest the cone
      resistance. The combination fits only if that column has its name for
      the depth. So, of a count of centimetres and a depth in metres both
      named ``Depth``, the one beside the readings is taken.

    Parameters
    ----------
    usable : Sequence[Column]
        The named columns that hold numbers, from the left.
    rules : Rules
        The combinations of names.

    Returns
    -------
    dict[str, Column] or None
        The column of each quantity, by the first combination that fits;
        None if no combination fits.
    """
    by_name: dict[str, Column] = {}
    for column in usable:
        by_name.setdefault(column.name, column)
    has_a_pore_pressure = any(column.quantity == "u" for column in usable)
    depths = [column for column in usable if column.quantity == "depth"]
    for combination in rules.combinations:
        wanted = [name for name in combination if name]
        if not all(name in by_name for name in wanted):
            continue
        if not combination[3] and has_a_pore_pressure:
            continue
        # Where two tables stand side by side, the depth of a table is the
        # one nearest its cone resistance.
        qc = by_name[combination[1]]
        nearest = min(depths, key=lambda c: (abs(c.index - qc.index), c.index))
        if nearest.name != combination[0]:
            continue
        chosen = {by_name[name].quantity: by_name[name] for name in wanted}
        chosen["depth"] = nearest
        return chosen
    return None


def _columns_one_by_one(usable: Sequence[Column], rules: Rules) -> dict[str, Column]:
    """Choose a column for each quantity where no listed combination fits.

    Parameters
    ----------
    usable : Sequence[Column]
        The named columns that hold numbers.
    rules : Rules
        The combinations of names, whose order is the order of preference.

    Returns
    -------
    dict[str, Column]
        For each quantity that has a column, the one whose name comes first
        in the combinations, and of those the leftmost; in the order depth,
        cone resistance, sleeve friction, pore pressure.
    """
    place: dict[str, int] = {}
    for combination in rules.combinations:
        for name in combination:
            place.setdefault(name, len(place))
    best: dict[str, Column] = {}
    for column in sorted(usable, key=lambda c: (place[c.name], c.index)):
        best.setdefault(column.quantity, column)
    return {q: best[q] for q in names.QUANTITIES if q in best}
