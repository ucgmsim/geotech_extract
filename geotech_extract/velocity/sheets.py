"""Read the cells of spreadsheet and text files as grids.

What a file holds is decided from its first bytes, not from its name: source
files include workbooks in the newer format named ``.xls`` and delimited text
saved with a spreadsheet extension.
"""

import csv
from pathlib import Path
from typing import Any

import pandas as pd

SUFFIXES = frozenset({".xls", ".xlsx", ".xlsm", ".csv", ".txt"})
"""The file extensions, in lower case, of the files that are read."""

_ZIP_START = b"PK\x03\x04"
_OLE_START = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_DELIMITERS = (",", ";", "\t", "|")
# How much of a text file is looked at to choose its delimiter.
_DELIMITER_SAMPLE_CHARACTERS = 20_000


class UnreadableFileError(Exception):
    """Raised when a file cannot be read as the kind of file it is."""


def _text_grid(data: bytes) -> list[list[Any]]:
    """Split delimited text into rows of cells.

    Parameters
    ----------
    data : bytes
        The content of a text file.

    Returns
    -------
    list[list[Any]]
        The cells of each line, as text. The delimiter is whichever of the
        comma, the semicolon, the tab and the bar is commonest near the
        start of the file.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    sample = text[:_DELIMITER_SAMPLE_CHARACTERS]
    delimiter = max(_DELIMITERS, key=sample.count)
    return [list(row) for row in csv.reader(text.splitlines(), delimiter=delimiter)]


def _read_text(path: Path, data: bytes) -> dict[str, list[list[Any]]]:
    """Read a file's content as one grid of delimited text.

    Parameters
    ----------
    path : Path
        The file, for the error message.
    data : bytes
        Its content.

    Returns
    -------
    dict[str, list[list[Any]]]
        The grid, under the empty name.

    Raises
    ------
    UnreadableFileError
        If the text cannot be split into cells, as when one cell is longer
        than the reader allows.
    """
    try:
        return {"": _text_grid(data)}
    except csv.Error as error:
        message = f"{path.name}: {type(error).__name__}: {error}"
        raise UnreadableFileError(message) from error


def read_grids(path: Path) -> dict[str, list[list[Any]]]:
    """Read the cells of every sheet of a file.

    Parameters
    ----------
    path : Path
        A workbook or a delimited text file.

    Returns
    -------
    dict[str, list[list[Any]]]
        The rows of cells of each sheet, by sheet name, for a workbook in
        the older or the newer Excel format. For any other content, one grid
        named with the empty string that holds the file's lines split into
        text cells.

    Raises
    ------
    UnreadableFileError
        If the file cannot be opened, starts like a workbook but cannot be
        read as one, or holds text that cannot be split into cells.
    """
    try:
        data = path.read_bytes()
    except OSError as error:
        raise UnreadableFileError(f"{path.name}: {error}") from error
    if data.startswith(_ZIP_START):
        engine = "openpyxl"
    elif data.startswith(_OLE_START):
        engine = "xlrd"
    else:
        return _read_text(path, data)
    try:
        frames = pd.read_excel(path, sheet_name=None, header=None, engine=engine)
    except Exception as error:
        # The libraries raise many kinds of error for a damaged workbook.
        message = f"{path.name}: {type(error).__name__}: {error}"
        raise UnreadableFileError(message) from error
    return {
        str(name): frame.to_numpy(dtype=object).tolist()
        for name, frame in frames.items()
    }
