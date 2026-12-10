"""Read the files of a CPT record as grids of cells.

Every kind of file becomes the same thing: sheets, each a grid of cells. A
workbook gives a sheet for each worksheet, a text file one sheet, and an AGS
file the table of its sounding with a header of the usual names. One reading
of tables (:mod:`geotech_extract.cpt.tables`) then serves them all.

Where it sits in a run: ``run.py`` reads each file of a record once with
:func:`read_sheets`, and gives its sheets both to the traces
(``record.py``) and to the supplemental values
(``supplemental_record.py``). ``record._read_sheet`` gives each sheet to
:func:`in_the_units_its_values_bear_out` before it looks for a table.

When you would change it: for a new kind of file, or a logger that writes
its rows in a new form.

Be careful: the supplemental values of a sounding are joined to its trace
on the name of the sheet, and ``ONLY_SHEET`` is that name for a text file
and an AGS file. The categories of ``NotReadError`` are stored, in the
files of ``results/failed_cpt_trace/``.
"""

import csv
import io
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from python_ags4 import AGS4

from geotech_extract.cells import cell_at
from geotech_extract.cpt import names
from geotech_extract.cpt.tables import number, other_columns
from geotech_extract.files import sheets, suffixes
from geotech_extract.files.ags import data_rows, location_column
from geotech_extract.sounding_names import stored_sheet_name

# The files read as sheets: a logger's own file (".cpt") is text too.
SHEET_SUFFIXES = suffixes.WORKBOOK | suffixes.TEXT | {".cpt"}

PAIRS = (
    "the rows hold each name beside its value: read as a table under a row of the names"
)
NAMED_VALUES = (
    "the rows hold each value with its name (D=0.02): read as a table under a row "
    "of the names"
)

# Where a sheet is from, if it is from an AGS file. NZGD made most of the AGS
# files of its records itself, of the other files of the record, and says so
# in them.
FROM_AGS = "an AGS file"
DIGITISED = (
    "an AGS file that NZGD made by digitising what it hosts: it may not be "
    "complete, or prepared by the original provider"
)
_SAYS_IT_IS_DIGITISED = re.compile(
    r"digitisation\s+of\s+(?:the\s+)?information\s+hosted\s+on\s+the\s+"
    r"New\s+Zealand\s+Geotechnical\s+Database",
    re.IGNORECASE,
)
# A value written with its name, as that logger's own file writes it.
_NAMED_VALUE = re.compile(r"^\s*([A-Za-z]+)\s*=\s*(\S+)\s*$")

# Rows of pairs are a table if a row holds this many pairs and this many rows
# hold the same names. Set by hand in commit 444e01b; no study is recorded.
_FEWEST_PAIRS = 3
_FEWEST_ROWS_OF_PAIRS = 10
# The names of that logger are codes of a letter or two (D, QC, FS, U, TA).
# Codes of at most three letters since commit f208afa.
_LONGEST_NAME_OF_A_PAIR = 3
# The units in which that logger writes the values of a trace: none stands
# in its files, and a small pore pressure in kilopascals cannot be told
# from one in megapascals. Given in commit f208afa, after three sheets
# whose small pore pressure in kilopascals was read as megapascals.
_UNITS_OF_THE_PAIRS = {"D": "m", "QC": "MPa", "FS": "kPa", "U": "kPa"}
# Where a header of the file's own gives the sleeve friction of the pairs
# another unit, the values decide: a unit is borne out if the median ratio of
# the friction to the cone resistance, over the rows whose cone resistance is
# above this many MPa, lies in this band. It holds the friction ratio of any
# soil, and is 150 times wide: it never holds both of two units 1,000 times
# apart. Set by hand in commit 0bdd82e, for six workbooks of one form; no
# study is recorded.
_LEAST_QC_FOR_A_RATIO = 0.2
_FRICTION_RATIOS_OF_A_SOIL = (0.001, 0.15)
# A unit is borne out only by the median of at least this many such rows: a
# few rows say nothing of a sounding. Set by hand in commit c858f43, where
# one row had decided; no study is recorded.
_FEWEST_ROWS_FOR_A_RATIO = 10
HEADER_BORNE_OUT = (
    "the workbook's own header gives the units of the logger's pairs, and the "
    "friction ratio of their values bears them out: the pairs are read in those "
    "units"
)
# Decimal commas are read as such if the numbers written with one are this
# many times those written with a decimal point: a file writes its numbers
# one way, but a preamble may hold a coordinate written the other. Set by
# hand in commit 444e01b; no study is recorded.
_COMMAS_TO_POINTS = 10

# The name given to the one sheet of a text file and of an AGS file. The
# supplemental values of a sounding are joined to its trace on this name.
ONLY_SHEET = "0"

_DECIMAL_COMMA = re.compile(r"^\s*[-+]?\d+,\d+\s*$")
_DECIMAL_POINT = re.compile(r"^\s*[-+]?\d*\.\d+\s*$")
_WORD = re.compile(r"\S+")
# A line with this many numbers is a line of a table.
_NUMBERS_OF_A_TABLE_LINE = 3
# How many lines of a table are looked at to find where its columns stand.
# Both set by hand in commit c7da437; no study is recorded.
_LINES_FOR_THE_COLUMNS = 500
# The columns of the SCPT table of an AGS file that make a trace, with the
# names they are given in the header of the grid.
_AGS_COLUMNS = (
    ("SCPT_DPTH", "Depth"),
    ("SCPT_RES", "qc"),
    ("SCPT_FRES", "fs"),
    ("SCPT_PWP2", "u2"),
)
_AGS_REQUIRED = ("SCPT_DPTH", "SCPT_RES", "SCPT_FRES")
_AGS_ROWS_BEFORE_THE_DATA = 2
_AGS_TEST_COLUMN = "SCPG_TESN"


# These words are stored: a change of them changes a result file. The
# category and the details go to the files of results/failed_cpt_trace/, the
# details also to the reason of results/cpt_sheets.csv (cpt/record.py).
class NotReadError(Exception):
    """Raised when a file gives no sheets.

    Parameters
    ----------
    category : str
        A short name for the kind of failure.
    details : str
        What is wrong with the file.
    """

    def __init__(self, category: str, details: str) -> None:
        """Keep the kind of failure and what is wrong with the file."""
        super().__init__(f"{category}: {details}")
        self.category = category
        self.details = details


@dataclass(frozen=True)
class Sheet:
    """A sheet of a file.

    Attributes
    ----------
    name : str
        The name of the worksheet, with its hyphens as underscores;
        ``ONLY_SHEET`` for a text file and an AGS file.
    grid : list[list[Any]]
        Its cells, row by row.
    notes : tuple[str, ...]
        What the report of the sheets should say of how the grid was made:
        ``PAIRS`` or ``NAMED_VALUES`` for a table made of rows that hold the
        names, and nothing else (the reader of a trace tells such a table by
        its notes).
    source : str
        ``FROM_AGS`` or ``DIGITISED`` for the sheet of an AGS file; empty
        for a sheet of a workbook or of a text file.
    refusal : str
        Why the sheet is not read, its grid then empty: two or more
        worksheets of its workbook have its name once their hyphens are
        underscores. Empty for a sheet that is read.
    pairs : Pairs or None
        For a table made of rows that hold the names, where its values
        stand in the file; None for any other sheet.
    """

    name: str
    grid: list[list[Any]]
    notes: tuple[str, ...] = ()
    source: str = ""
    refusal: str = ""
    pairs: "Pairs | None" = None


@dataclass(frozen=True)
class Pairs:
    """Where the values of a table made of rows that hold the names stand.

    Attributes
    ----------
    header_row : int
        The row of the sheet's grid that holds the names put in above the
        values, each with the unit that logger writes it in.
    value_columns : tuple[int, ...]
        For each name, from the left, the column of the file that holds its
        values: that of the cell after the name, or of the cell that holds
        both. The rows of the grid above the header row are the file's.
    """

    header_row: int
    value_columns: tuple[int, ...]


def read_sheets(path: Path) -> list[Sheet]:
    """Read a file of a CPT record as sheets.

    What a file holds is decided from its first bytes where its name may be
    wrong: delimited text is often saved with the extension of a workbook.

    Parameters
    ----------
    path : Path
        A workbook, a text file or an AGS file.

    Returns
    -------
    list[Sheet]
        The sheets of the file, in its order. Of the worksheets of a
        workbook that have one name once their hyphens are underscores
        (``CPT-01`` and ``CPT_01``), none is read: a sheet of that name
        stands in the place of the first, with the reason and no cells.

    Raises
    ------
    NotReadError
        If the file cannot be read as what it is, or is an AGS file without
        the table of one sounding.
    """
    if path.suffix.lower() == suffixes.AGS:
        try:
            data = path.read_bytes()
        except OSError as error:
            # The words are those that the reader of AGS files gave when it
            # opened the file itself, before this code read the bytes.
            details = f"{type(error).__name__}: {error}"
            raise NotReadError("unreadable_file", details) from error
        grid = _ags_grid(data)
        said = _SAYS_IT_IS_DIGITISED.search(data.decode("latin-1"))
        return [Sheet(ONLY_SHEET, grid, source=DIGITISED if said else FROM_AGS)]
    try:
        data = path.read_bytes()
    except OSError as error:
        raise NotReadError("unreadable_file", str(error)) from error
    if not sheets.is_workbook(data):
        try:
            return [_sheet(ONLY_SHEET, text_grid(data))]
        except csv.Error as error:
            raise NotReadError("unreadable_file", f"{path.name}: {error}") from error
    try:
        grids = sheets.read_grids(path, data)
    except sheets.UnreadableFileError as error:
        raise NotReadError("unreadable_file", str(error)) from error
    # The sheets of a CPT record are known by their stored names: two
    # worksheets of one such name would be one sheet.
    named: dict[str, list[str]] = {}
    for name in grids:
        named.setdefault(stored_sheet_name(name), []).append(name)
    read = []
    for stored, written in named.items():
        if len(written) == 1:
            read.append(_sheet(stored, _with_decimal_points(grids[written[0]])))
        else:
            read.append(Sheet(stored, [], refusal=_one_name(written)))
    return read


def _one_name(written: list[str]) -> str:
    """Say why worksheets that have one name once stored are not read.

    Parameters
    ----------
    written : list[str]
        The names of the worksheets, as their workbook has them.

    Returns
    -------
    str
        The reason, with the names.
    """
    quoted = [repr(name) for name in written]
    listed = f"{', '.join(quoted[:-1])} and {quoted[-1]}"
    return (
        f"the worksheets {listed} have one name once hyphens are underscores: "
        "none of them is read"
    )


def _sheet(name: str, grid: list[list[Any]]) -> Sheet:
    """Make a sheet of a grid, as a table if its rows are pairs.

    Parameters
    ----------
    name : str
        The name of the sheet.
    grid : list[list[Any]]
        Its cells.

    Returns
    -------
    Sheet
        The sheet. Where the rows of the grid hold each name beside its
        value, or each value with its name, the sheet has a row of the names
        and the values under them.
    """
    made = _table_of_pairs(grid)
    if made is not None:
        table, header_row, count = made
        columns = tuple(2 * place + 1 for place in range(count))
        return Sheet(name, table, (PAIRS,), pairs=Pairs(header_row, columns))
    made = _table_of_pairs(grid, [_names_apart(row) for row in grid])
    if made is not None:
        table, header_row, count = made
        columns = tuple(range(count))
        return Sheet(name, table, (NAMED_VALUES,), pairs=Pairs(header_row, columns))
    return Sheet(name, grid)


def in_the_units_its_values_bear_out(
    sheet: Sheet, lexicon: names.Lexicon, placeholders: set[float]
) -> tuple[list[list[Any]], tuple[str, ...], tuple[str, str] | None]:
    """Give the grid of a sheet of pairs in the units that its values confirm.

    A sheet of pairs is one whose rows hold each name of a logger beside
    its value, such as ``D, 0.01, QC, 5.8, FS, 1, U, -2.1``, or each value
    with its name (``QC=1.58``). :func:`read_sheets` puts a row of the names
    above the values, each with the unit that the logger writes it in.

    The file may also have a header of its own, anywhere above the pairs,
    over the cells of their values. Then one of three cases holds:

    - The header names another quantity over a pair than the pair's name.
      The sheet is refused, as two rows of names that give a quantity
      different columns.
    - The header names the pairs' quantities, and gives the sleeve friction
      the logger's unit or no unit. The pairs are read in the logger's
      units, as without the header.
    - The header gives the sleeve friction another unit. The values decide
      between the two units. The pairs are read in the units of the file's
      header if the friction ratio confirms them, and in the logger's units
      if it confirms those. The ratio must be taken on enough rows.

    Parameters
    ----------
    sheet : Sheet
        A sheet.
    lexicon : names.Lexicon
        The names of the quantities.
    placeholders : set[float]
        The values that stand for no reading, which give no ratio.

    Returns
    -------
    tuple[list[list[Any]], tuple[str, ...], tuple[str, str] | None]
        Three things. First, the grid to read. It is the sheet's own grid,
        or, where a header of the file's own stands over the pairs, a grid
        without that header. Where the values confirm the header's units,
        that grid has the header's names and units over the values. Second,
        the notes for the report: ``HEADER_BORNE_OUT`` where the pairs are
        read in the file's units, else none. Third, where the sheet is not
        read, the kind of failure and why; else None.
    """
    pairs = sheet.pairs
    if pairs is None:
        return sheet.grid, (), None
    grid = sheet.grid
    built = grid[pairs.header_row]
    logger = _logger_names(built, pairs, lexicon)
    found = _own_header(grid, pairs, logger, lexicon)
    if found is None:
        return grid, (), None
    row, own = found
    moved = _another_quantity(own, logger)
    if moved is not None:
        return grid, (), ("no_table", other_columns(moved))
    without_it = [*grid[:row], [], *grid[row + 1 :]]
    place_of = {cell.quantity: place for place, cell in logger.items()}
    if "qc" not in place_of or "fs" not in place_of:
        return without_it, (), None
    qc, fs = place_of["qc"], place_of["fs"]
    stated = own.get(fs)
    if stated is None or stated.unit is None or stated.factor == logger[fs].factor:
        return without_it, (), None

    values = grid[pairs.header_row + 1 :]
    by_the_header, rows_of_the_header = _borne_out(
        values,
        (qc, fs),
        (_factor(own, logger, qc, True), _factor(own, logger, fs, True)),
        placeholders,
    )
    by_the_logger, rows_of_the_logger = _borne_out(
        values,
        (qc, fs),
        (_factor(own, logger, qc, False), _factor(own, logger, fs, False)),
        placeholders,
    )
    if by_the_header == by_the_logger:
        why = _why_neither_unit(
            stated,
            logger[fs],
            by_the_header,
            min(rows_of_the_header, rows_of_the_logger),
        )
        return grid, (), ("no_trace", why)
    if by_the_logger:
        return without_it, (), None
    without_it[pairs.header_row] = _with_the_units_of_the_file(built, own)
    return without_it, (HEADER_BORNE_OUT,), None


def _logger_names(
    built: list[Any], pairs: Pairs, lexicon: names.Lexicon
) -> dict[int, names.HeaderCell]:
    """Read the names put in above the values of a logger's pairs.

    Parameters
    ----------
    built : list[Any]
        The row of the names put in above the values.
    pairs : Pairs
        Where the values of the pairs stand.
    lexicon : names.Lexicon
        The names of the quantities.

    Returns
    -------
    dict[int, names.HeaderCell]
        What each name says, by its place from the left, for the names that
        name a quantity.
    """
    logger = {}
    for place in range(min(len(built), len(pairs.value_columns))):
        cell = names.read_cell(built[place], lexicon)
        if cell.quantity:
            logger[place] = cell
    return logger


def _factor(
    own: dict[int, names.HeaderCell],
    logger: dict[int, names.HeaderCell],
    place: int,
    of_the_header: bool,
) -> float:
    """Give the factor of the unit of a pair, as the file's header or the logger gives it.

    Parameters
    ----------
    own : dict[int, names.HeaderCell]
        What the header of the file's own names over the values, by place.
    logger : dict[int, names.HeaderCell]
        What the names put in above the values name, by place.
    place : int
        The place of the pair.
    of_the_header : bool
        True for the unit of the file's header, where it states one; False
        for the unit of the logger.

    Returns
    -------
    float
        What brings a value in that unit to megapascals; 1.0 where the unit
        has no factor.
    """
    cell = own.get(place) if of_the_header else None
    if cell is not None and cell.unit is not None:
        return cell.factor or 1.0
    return logger[place].factor or 1.0


def _borne_out(
    values: list[list[Any]],
    places: tuple[int, int],
    factors: tuple[float, float],
    placeholders: set[float],
) -> tuple[bool, int]:
    """Say whether the friction ratio of the values bears out two units.

    Parameters
    ----------
    values : list[list[Any]]
        The rows of the values of the pairs.
    places : tuple[int, int]
        The columns of the cone resistance and of the sleeve friction.
    factors : tuple[float, float]
        The factors of their units.
    placeholders : set[float]
        The values that stand for no reading, which give no ratio.

    Returns
    -------
    tuple[bool, int]
        Whether the median ratio of the friction to the cone resistance,
        over the rows whose cone resistance is above
        ``_LEAST_QC_FOR_A_RATIO`` MPa, lies in ``_FRICTION_RATIOS_OF_A_SOIL``;
        False where fewer than ``_FEWEST_ROWS_FOR_A_RATIO`` rows give a
        ratio. And how many rows give one.
    """
    qc, fs = places
    qc_factor, fs_factor = factors
    ratios = []
    for cells in values:
        read = [number(cell_at(cells, p)) for p in (qc, fs)]
        if None in read or any(value in placeholders for value in read):
            continue
        cone, friction = read[0] * qc_factor, read[1] * fs_factor
        if cone > _LEAST_QC_FOR_A_RATIO:
            ratios.append(friction / cone)
    least, most = _FRICTION_RATIOS_OF_A_SOIL
    if len(ratios) < _FEWEST_ROWS_FOR_A_RATIO:
        return False, len(ratios)
    return least <= float(np.median(ratios)) <= most, len(ratios)


def _why_neither_unit(
    stated: names.HeaderCell,
    logger_fs: names.HeaderCell,
    both: bool,
    fewest_rows: int,
) -> str:
    """Say why a sheet of pairs is not read where the values bear out both units or neither.

    Parameters
    ----------
    stated : names.HeaderCell
        The cell of the file's header over the sleeve friction.
    logger_fs : names.HeaderCell
        The name put in above the sleeve friction for the logger.
    both : bool
        Whether the values bear out both units; else they bear out neither.
    fewest_rows : int
        The fewer of the rows that gave a ratio in the two units.

    Returns
    -------
    str
        The reason, as the report of the sheets stores it.
    """
    stand = (
        "the workbook's own header gives the sleeve friction of the logger's "
        f"pairs in {stated.unit}, where the logger writes it in "
        f"{logger_fs.unit}, and "
    )
    if both:
        why = "the friction ratio of its values bears out both"
    elif fewest_rows < _FEWEST_ROWS_FOR_A_RATIO:
        why = (
            f"fewer than {_FEWEST_ROWS_FOR_A_RATIO} of its rows give a friction "
            f"ratio (a cone resistance above {_LEAST_QC_FOR_A_RATIO} MPa)"
        )
    else:
        why = "the friction ratio of its values bears out neither"
    return stand + why


def _with_the_units_of_the_file(
    built: list[Any], own: dict[int, names.HeaderCell]
) -> list[Any]:
    """Give the row of the logger's names with the file's header cells over the values.

    Parameters
    ----------
    built : list[Any]
        The row of the names put in above the values.
    own : dict[int, names.HeaderCell]
        What the header of the file's own names over the values, by place.

    Returns
    -------
    list[Any]
        A copy of the row, with each cell of the file's header that states a
        unit in the place of the logger's name.
    """
    header = list(built)
    for place, cell in own.items():
        if cell.unit is not None:
            header[place] = cell.text
    return header


def _another_quantity(
    own: dict[int, names.HeaderCell], logger: dict[int, names.HeaderCell]
) -> str | None:
    """Say which quantity a header of the file's own puts over another pair.

    Parameters
    ----------
    own : dict[int, names.HeaderCell]
        What the header of the file's own names over the values, by place.
    logger : dict[int, names.HeaderCell]
        What the names put in above the values name, by place.

    Returns
    -------
    str or None
        None where the header names over each value the quantity of its
        pair; else the first quantity, of the depth, the cone resistance,
        the sleeve friction and the pore pressure, that the two put over
        different values, or, if none, the first that the header names
        over the value of a pair of another.
    """
    # The places where the header names another quantity than the logger.
    differ = []
    for place, cell in own.items():
        if cell.quantity != logger[place].quantity:
            differ.append(place)
    if not differ:
        return None
    own_place = {cell.quantity: place for place, cell in own.items()}
    logger_place = {cell.quantity: place for place, cell in logger.items()}
    for quantity in names.QUANTITIES:
        if quantity in own_place and own_place[quantity] != logger_place.get(quantity):
            return quantity
    return str(own[differ[0]].quantity)


def _own_header(
    grid: list[list[Any]],
    pairs: Pairs,
    logger: dict[int, names.HeaderCell],
    lexicon: names.Lexicon,
) -> tuple[int, dict[int, names.HeaderCell]] | None:
    """Find a header of the file's own over the values of a table of pairs.

    Parameters
    ----------
    grid : list[list[Any]]
        The cells of the sheet.
    pairs : Pairs
        Where the values of the pairs stand.
    logger : dict[int, names.HeaderCell]
        The names put in above the values that name a quantity, by place.
    lexicon : names.Lexicon
        The names of the quantities.

    Returns
    -------
    tuple[int, dict[int, names.HeaderCell]] or None
        The nearest row above the pairs whose cells over the values of two
        or more of those names each name a quantity, with what those cells
        say, by place; None if there is none.
    """
    for row in range(pairs.header_row - 1, -1, -1):
        cells = grid[row]
        own = {}
        for place in logger:
            cell = cell_at(cells, pairs.value_columns[place])
            if isinstance(cell, str):
                read = names.read_cell(cell, lexicon)
                if read.quantity:
                    own[place] = read
        if len(own) >= 2:
            return row, own
    return None


def _names_apart(row: list[Any]) -> list[Any]:
    """Put the names of a row of named values in cells of their own.

    Parameters
    ----------
    row : list[Any]
        The cells of a row.

    Returns
    -------
    list[Any]
        For each cell from the first that holds a value with its name
        (``QC=1.58``), the name and then the value, up to the first cell
        that holds anything else.
    """
    apart: list[Any] = []
    for cell in row:
        found = _NAMED_VALUE.match(cell) if isinstance(cell, str) else None
        if found is None:
            break
        apart += [found.group(1), found.group(2)]
    return apart


def _table_of_pairs(
    grid: list[list[Any]], apart: list[list[Any]] | None = None
) -> tuple[list[list[Any]], int, int] | None:
    """Make a table of rows that hold each name beside its value.

    One make of logger writes a row as ``D, 0.01, QC, 5.8, FS, 1, U, -2.1``:
    the names are not above the columns but in every row.

    Parameters
    ----------
    grid : list[list[Any]]
        The cells of a sheet.
    apart : list[list[Any]], optional
        The rows of the grid with each name and its value in cells of their
        own, where the grid holds them in one cell; the grid itself if not
        given.

    Returns
    -------
    tuple[list[list[Any]], int, int] or None
        The grid with a row of the names put in above the first such row,
        each with the unit that logger writes it in, and each such row made
        the row of its values; the row of the names; and how many names it
        holds. None if the grid has too few such rows of the same names.
    """

    def names_of(row: list[Any]) -> tuple[str, ...]:
        # The names of the pairs of a row, from the left, up to the first
        # cell that is not a pair. It reads no name of _table_of_pairs.
        found = []
        for place in range(0, len(row) - 1, 2):
            label, value = row[place], row[place + 1]
            if not isinstance(label, str) or number(value) is None:
                break
            label = label.strip()
            if not label.isalpha() or len(label) > _LONGEST_NAME_OF_A_PAIR:
                break
            found.append(label)
        return tuple(found)

    pairs = grid if apart is None else apart
    names_by_row = [names_of(row) for row in pairs]
    counted = Counter(
        pair_names for pair_names in names_by_row if len(pair_names) >= _FEWEST_PAIRS
    )
    if not counted:
        return None
    pair_names, row_count = counted.most_common(1)[0]
    if row_count < _FEWEST_ROWS_OF_PAIRS:
        return None
    header = [
        f"{name} ({_UNITS_OF_THE_PAIRS[name]})" if name in _UNITS_OF_THE_PAIRS else name
        for name in pair_names
    ]
    table: list[list[Any]] = []
    header_row = None
    for row, of_pairs, found in zip(grid, pairs, names_by_row, strict=True):
        # A row with more pairs than the others is a row of the table too.
        if found[: len(pair_names)] != pair_names:
            table.append(row)
            continue
        if header_row is None:
            header_row = len(table)
            table.append(header)
        table.append([of_pairs[2 * place + 1] for place in range(len(pair_names))])
    if header_row is None:
        return None
    return table, header_row, len(pair_names)


def _rows_and_numbers_of_a_table(grid: list[list[Any]]) -> tuple[int, int]:
    """Count the rows of a table in a grid, and the numbers in them.

    Parameters
    ----------
    grid : list[list[Any]]
        A grid of text cells.

    Returns
    -------
    tuple[int, int]
        How many rows hold three numbers or more, and how many numbers
        those rows hold.
    """
    counts = [sum(number(cell) is not None for cell in row) for row in grid]
    counts = [count for count in counts if count >= _NUMBERS_OF_A_TABLE_LINE]
    return len(counts), sum(counts)


def _decimal_commas_are_the_rule(cells: Iterable[Any]) -> bool:
    """Say whether a file writes its numbers with decimal commas.

    Parameters
    ----------
    cells : Iterable[Any]
        The cells or the words of a file.

    Returns
    -------
    bool
        True if numbers with a decimal comma are many times those with a
        decimal point.
    """
    commas = points = 0
    for cell in cells:
        if not isinstance(cell, str):
            continue
        if _DECIMAL_COMMA.match(cell):
            commas += 1
        elif _DECIMAL_POINT.match(cell):
            points += 1
    return commas > 0 and commas >= _COMMAS_TO_POINTS * points


def _with_decimal_points(grid: list[list[Any]]) -> list[list[Any]]:
    """Write the decimal commas of a grid as decimal points.

    Parameters
    ----------
    grid : list[list[Any]]
        The cells of a sheet.

    Returns
    -------
    list[list[Any]]
        The grid, with the comma of each text cell that is a number with a
        decimal comma made a point; unchanged unless the grid writes its
        numbers with decimal commas.
    """
    if not _decimal_commas_are_the_rule(cell for row in grid for cell in row):
        return grid
    return [
        [
            cell.replace(",", ".")
            if isinstance(cell, str) and _DECIMAL_COMMA.match(cell)
            else cell
            for cell in row
        ]
        for row in grid
    ]


def _split_on_white_space(lines: list[str]) -> list[list[str]]:
    """Split lines whose columns are set apart by spaces.

    The columns are found on the lines of the table, where every column has
    a value. A line with as many words as the table has columns has a word
    for each. The words of any other line are put in the column they stand
    over: a line of names or of units may lack a word for a column, and the
    values may have a column that the names do not.

    Parameters
    ----------
    lines : list[str]
        The lines of a text file.

    Returns
    -------
    list[list[str]]
        The cells of each line. Words that stand over one column are one
        cell.
    """
    # Each word of each line, with the place where it starts and where it
    # ends. Tabs are widened to their stops, so that words stand where a
    # reader sees them.
    words: list[list[tuple[int, int, str]]] = []
    for line in lines:
        found = []
        for match in _WORD.finditer(line.expandtabs()):
            found.append((match.start(), match.end(), match.group()))
        words.append(found)
    every_word = []
    for line in words:
        for _, _, word in line:
            every_word.append(word)
    if _decimal_commas_are_the_rule(every_word):
        for line in words:
            for place, (start, end, word) in enumerate(line):
                if _DECIMAL_COMMA.match(word):
                    line[place] = (start, end, word.replace(",", "."))

    def of_the_table(line: list[tuple[int, int, str]]) -> bool:
        # Whether a line holds enough numbers to be a line of the table. It
        # reads no name of _split_on_white_space.
        held = sum(number(word) is not None for _, _, word in line)
        return held >= _NUMBERS_OF_A_TABLE_LINE

    table_lines = [line for line in words if of_the_table(line)]
    if not table_lines:
        return [[word for _, _, word in line] for line in words]
    # The commonest number of words on a line of the table.
    width, _ = Counter(len(line) for line in table_lines).most_common(1)[0]
    whole = [line for line in table_lines if len(line) == width]
    whole = whole[:_LINES_FOR_THE_COLUMNS]
    # Each column runs from the first start to the last end of its words on
    # those lines.
    spans = []
    for place in range(width):
        left = min(line[place][0] for line in whole)
        right = max(line[place][1] for line in whole)
        spans.append((left, right))

    def column_under(start: int, end: int) -> int:
        # The column that a word from start to end stands over. It reads
        # spans and width from _split_on_white_space.
        def how_well(place: int) -> tuple[int, float]:
            # How much the word overlaps a column, then how near their
            # middles are. It reads start and end from column_under.
            left, right = spans[place]
            overlap = max(0, min(end, right) - max(start, left))
            apart = abs((start + end) / 2 - (left + right) / 2)
            return overlap, -apart

        return max(range(width), key=how_well)

    grid = []
    for line in words:
        if not line:
            grid.append([])
        elif len(line) == width:
            # A word for every column: a line of the table, or a line of
            # names that need not stand over their columns.
            grid.append([word for _, _, word in line])
        else:
            cells = [""] * width
            for start, end, word in line:
                place = column_under(start, end)
                cells[place] = f"{cells[place]} {word}".strip()
            grid.append(cells)
    return grid


def text_grid(data: bytes) -> list[list[Any]]:
    """Split the text of a file into rows of cells.

    Parameters
    ----------
    data : bytes
        The content of a text file.

    Returns
    -------
    list[list[Any]]
        The cells of each line, as text. The file is split on white space
        or on a comma, a semicolon, a tab or a bar: whichever gives the most
        rows of numbers and then the most numbers in them, and of those a
        delimiter before white space, and the commonest delimiter before
        another. Of delimiters that give as much and are as common, the
        first of ``sheets.DELIMITERS`` is taken. Decimal commas are made
        decimal points.
    """
    text = sheets.decoded(data)
    # A line ending written twice over ("\r\r\n") is one line ending, not a
    # blank line after every line.
    lines = text.replace("\r\r\n", "\n").splitlines()
    sample = text[: sheets.DELIMITER_SAMPLE_CHARACTERS]
    # (rows of a table, numbers in them, how common the delimiter is) for
    # each way to split the file; white space is the least preferred of
    # those that give as much.
    ways: list[tuple[tuple[int, int, int], list[list[Any]]]] = []
    spaced = _split_on_white_space(lines)
    ways.append(((*_rows_and_numbers_of_a_table(spaced), -1), spaced))
    for delimiter in sheets.DELIMITERS:
        if delimiter not in sample:
            continue
        delimited = [list(row) for row in csv.reader(lines, delimiter=delimiter)]
        if delimiter != ",":
            delimited = _with_decimal_points(delimited)
        found = _rows_and_numbers_of_a_table(delimited)
        ways.append(((*found, sample.count(delimiter)), delimited))
    # The first way that gives the most, by the three numbers in turn.
    best_score, best_grid = ways[0]
    for score, grid in ways[1:]:
        if score > best_score:
            best_score, best_grid = score, grid
    return best_grid


def _ags_grid(data: bytes) -> list[list[Any]]:
    """Read the table of the sounding of an AGS file.

    Parameters
    ----------
    data : bytes
        The content of an AGS file.

    Returns
    -------
    list[list[Any]]
        A row of names (``Depth``, ``qc``, ``fs`` and, if the file has the
        pore pressure at the shoulder, ``u2``), a row of the units the file
        states (empty where it states none), and the rows of data of the
        SCPT table.

    Raises
    ------
    NotReadError
        If the file cannot be read, has no SCPT table with a depth, a cone
        resistance and a sleeve friction, or holds several soundings.
    """
    try:
        # The reader is given the lines of text it reads when it opens the
        # file itself: UTF-8, a replacement character for each byte that is
        # not, and any line ending.
        with io.TextIOWrapper(
            io.BytesIO(data), encoding="utf-8", errors="replace"
        ) as text:
            tables, _ = AGS4.AGS4_to_dataframe(text)
    except UnboundLocalError as error:
        details = "AGS file contains duplicate headers"
        raise NotReadError("ags_duplicate_headers", details) from error
    except Exception as error:
        details = f"{type(error).__name__}: {error}"
        raise NotReadError("unreadable_file", details) from error
    if len(tables) == 0:
        details = "no data tables found in the AGS file"
        raise NotReadError("no_ags_data_tables", details)
    if "SCPT" not in tables:
        details = "AGS file is missing the required SCPT table"
        raise NotReadError("ags_missing_table", details)
    table = tables["SCPT"]
    for required in _AGS_REQUIRED:
        if required not in table.columns:
            details = f"AGS file is missing {required}"
            raise NotReadError("ags_missing_columns", details)
    # A count of rows, not of kinds: a table of fewer rows than the two that
    # stand above the readings (units and types) is refused as having no
    # rows, whatever its one row is, a row of data included. The rows of a
    # longer table are told by what each is, of units, of types or of data.
    if len(table) < _AGS_ROWS_BEFORE_THE_DATA:
        details = "the SCPT table of the AGS file has no rows"
        raise NotReadError("ags_without_rows", details)
    rows = data_rows(table)
    stated = table[table["HEADING"] == "UNIT"]
    column = location_column(table)
    if column is not None:
        locations = sorted({str(location) for location in rows[column]})
        if len(locations) > 1:
            details = (
                f"the SCPT table holds the rows of {len(locations)} "
                f"soundings ({', '.join(locations[:6])})"
            )
            raise NotReadError("ags_several_soundings", details)
    if _AGS_TEST_COLUMN in rows.columns:
        # Several tests of one location stand one after the other, so that
        # they are told apart as soundings.
        tests = list(dict.fromkeys(rows[_AGS_TEST_COLUMN]))
        if len(tests) > 1:
            # Within a test the rows are put in order of depth: a file
            # sorted as text would make several parts of each test.
            place = rows[_AGS_TEST_COLUMN].map(tests.index).to_numpy()
            depths = [number(depth) for depth in rows["SCPT_DPTH"]]
            deep = [math.inf if depth is None else depth for depth in depths]
            rows = rows.iloc[np.lexsort((deep, place))]
    columns = [(ags, name) for ags, name in _AGS_COLUMNS if ags in table.columns]
    taken = [ags for ags, _ in columns]
    return [
        [name for _, name in columns],
        [str(stated[ags].iloc[0]) if len(stated) else "" for ags in taken],
        *rows[taken].to_numpy(dtype=object).tolist(),
    ]
