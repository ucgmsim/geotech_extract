"""Read the files of a CPT record as grids of cells.

Every kind of file becomes the same thing: sheets, each a grid of cells. A
workbook gives a sheet for each worksheet, a text file one sheet, and an AGS
file the table of its sounding with a header of the usual names. One reading
of tables (:mod:`geotech_extract.cpt.tables`) then serves them all.
"""

import csv
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from python_ags4 import AGS4

from geotech_extract.cpt.tables import number
from geotech_extract.velocity import sheets

WORKBOOK_SUFFIXES = frozenset({".xls", ".xlsx", ".xlsm"})
TEXT_SUFFIXES = frozenset({".csv", ".txt"})
AGS_SUFFIXES = frozenset({".ags"})

# The name given to the one sheet of a text file and of an AGS file. The
# supplemental values of a sounding are joined to its trace on this name.
ONLY_SHEET = "0"

_DELIMITERS = (",", ";", "\t", "|")
# How much of a text file is looked at to choose its delimiter.
_DELIMITER_SAMPLE_CHARACTERS = 20_000
_DECIMAL_COMMA = re.compile(r"^\s*[-+]?\d+,\d+\s*$")
_DECIMAL_POINT = re.compile(r"^\s*[-+]?\d*\.\d+\s*$")
_WORD = re.compile(r"\S+")
# A line with this many numbers is a line of a table.
_NUMBERS_OF_A_TABLE_LINE = 3
# How many lines of a table are looked at to find where its columns stand.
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
_AGS_LOCATION_COLUMNS = ("LOCA_ID", "HOLE_ID")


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
    """

    name: str
    grid: list[list[Any]]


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
        The sheets of the file, in its order.

    Raises
    ------
    NotReadError
        If the file cannot be read as what it is, or is an AGS file without
        the table of one sounding.
    """
    if path.suffix.lower() in AGS_SUFFIXES:
        return [Sheet(ONLY_SHEET, _ags_grid(path))]
    try:
        data = path.read_bytes()
    except OSError as error:
        raise NotReadError("unreadable_file", str(error)) from error
    if not sheets.is_workbook(data):
        return [Sheet(ONLY_SHEET, text_grid(data))]
    try:
        grids = sheets.read_grids(path)
    except sheets.UnreadableFileError as error:
        raise NotReadError("unreadable_file", str(error)) from error
    return [Sheet(name.replace("-", "_"), grid) for name, grid in grids.items()]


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


def _with_decimal_points(grid: list[list[str]]) -> list[list[str]]:
    """Write the decimal commas of a grid as decimal points.

    Parameters
    ----------
    grid : list[list[str]]
        A grid of text cells.

    Returns
    -------
    list[list[str]]
        The grid, with the comma of each cell that is a number with a
        decimal comma made a point; unchanged if any cell is a number with a
        decimal point, since a file writes its numbers one way.
    """
    cells = [cell for row in grid for cell in row]
    if not any(_DECIMAL_COMMA.match(cell) for cell in cells):
        return grid
    if any(_DECIMAL_POINT.match(cell) for cell in cells):
        return grid
    return [
        [cell.replace(",", ".") if _DECIMAL_COMMA.match(cell) else cell for cell in row]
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
    # Tabs are widened to their stops, so that words stand where a reader
    # sees them.
    words = [
        [
            (match.start(), match.end(), match.group())
            for match in _WORD.finditer(line.expandtabs())
        ]
        for line in lines
    ]
    plain = [[word for _, _, word in line] for line in words]
    if any(_DECIMAL_COMMA.match(word) for line in plain for word in line) and not any(
        _DECIMAL_POINT.match(word) for line in plain for word in line
    ):
        words = [
            [
                (
                    start,
                    end,
                    word.replace(",", ".") if _DECIMAL_COMMA.match(word) else word,
                )
                for start, end, word in line
            ]
            for line in words
        ]

    def of_the_table(line: list[tuple[int, int, str]]) -> bool:
        held = sum(number(word) is not None for _, _, word in line)
        return held >= _NUMBERS_OF_A_TABLE_LINE

    table_lines = [line for line in words if of_the_table(line)]
    if not table_lines:
        return [[word for _, _, word in line] for line in words]
    width = Counter(len(line) for line in table_lines).most_common(1)[0][0]
    whole = [line for line in table_lines if len(line) == width]
    whole = whole[:_LINES_FOR_THE_COLUMNS]
    spans = [
        (min(line[place][0] for line in whole), max(line[place][1] for line in whole))
        for place in range(width)
    ]

    def column_under(start: int, end: int) -> int:
        def how_well(place: int) -> tuple[int, float]:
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
            # A word for every column: a line of the table, or of names.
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
        another. Decimal commas are made decimal points.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    # A line ending written twice over ("\r\r\n") is one line ending, not a
    # blank line after every line.
    lines = text.replace("\r\r\n", "\n").splitlines()
    sample = text[:_DELIMITER_SAMPLE_CHARACTERS]
    # (rows of a table, numbers in them, how common the delimiter is) for
    # each way to split the file; white space is the least preferred of
    # those that give as much.
    ways: list[tuple[tuple[int, int, int], list[list[Any]]]] = []
    spaced = _split_on_white_space(lines)
    ways.append(((*_rows_and_numbers_of_a_table(spaced), -1), spaced))
    for delimiter in _DELIMITERS:
        if delimiter not in sample:
            continue
        delimited = [list(row) for row in csv.reader(lines, delimiter=delimiter)]
        if delimiter != ",":
            delimited = _with_decimal_points(delimited)
        found = _rows_and_numbers_of_a_table(delimited)
        ways.append(((*found, sample.count(delimiter)), delimited))
    return max(ways, key=lambda way: way[0])[1]


def _ags_grid(path: Path) -> list[list[Any]]:
    """Read the table of the sounding of an AGS file.

    Parameters
    ----------
    path : Path
        An AGS file.

    Returns
    -------
    list[list[Any]]
        A row of names (``Depth``, ``qc``, ``fs`` and, if the file has the
        pore pressure at the shoulder, ``u2``), a row of the units the file
        states, and the rows of the SCPT table.

    Raises
    ------
    NotReadError
        If the file cannot be read, has no SCPT table with a depth, a cone
        resistance and a sleeve friction, or holds several soundings.
    """
    try:
        tables, _ = AGS4.AGS4_to_dataframe(path)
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
    # The first two rows of a table are its units and its types.
    rows = table.iloc[2:]
    location_column = next(
        (name for name in _AGS_LOCATION_COLUMNS if name in table.columns), None
    )
    if location_column is not None:
        locations = sorted({str(location) for location in rows[location_column]})
        if len(locations) > 1:
            details = (
                f"the SCPT table holds the rows of {len(locations)} "
                f"soundings ({', '.join(locations[:6])})"
            )
            raise NotReadError("ags_several_soundings", details)
    columns = [(ags, name) for ags, name in _AGS_COLUMNS if ags in table.columns]
    taken = [ags for ags, _ in columns]
    return [
        [name for _, name in columns],
        [str(table[ags].iloc[0]) for ags in taken],
        *rows[taken].to_numpy(dtype=object).tolist(),
    ]
