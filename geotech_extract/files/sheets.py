"""Read the cells of spreadsheet and text files as grids.

:func:`read_grids` gives the rows of cells of each sheet of a workbook, or
the cells of a delimited text file as one grid. What a file holds is decided
from its first bytes, not from its name (:func:`is_workbook`): source files
include workbooks in the newer format named ``.xls`` and delimited text
saved with a spreadsheet extension.

Where it sits in a run: three stages of ``gex extract`` call
:func:`read_grids`: the CPT stage for a workbook (``grids.read_sheets``),
the velocity stage (``velocity.run.record_profiles``) and the dilatometer
stage (``dilatometer.run.record_tests``). The CPT stage reads a text file
itself (``grids.text_grid``), with :func:`decoded` and ``DELIMITERS`` from
here.

When you would change it: when a workbook or a text file is read wrongly,
or a new kind of file comes (docs/changing-the-code.md, section 6).

Be careful: the words of :class:`UnreadableFileError` are stored, as the
reason of the file in the results of those three stages. A change here can
change the results of all three: run the tests of ``tests/files`` and of
each stage, then compare their results.
"""

import csv
import io
import os
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.files import suffixes

SUFFIXES = suffixes.WORKBOOK | suffixes.TEXT
"""The file extensions, in lower case, of the files that are read."""

_ZIP_START = b"PK\x03\x04"
_OLE_START = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# The stream of an old workbook (BIFF2 to BIFF8) written without the container
# that usually holds it: the record that begins a workbook, and its length.
_BARE_STREAM_STARTS = (
    b"\x09\x00\x04\x00",
    b"\x09\x02\x06\x00",
    b"\x09\x04\x06\x00",
    b"\x09\x08\x08\x00",
    b"\x09\x08\x10\x00",
)
DELIMITERS = (",", ";", "\t", "|")
"""What the cells of a line of delimited text may be set apart by."""
DELIMITER_SAMPLE_CHARACTERS = 20_000
"""How much of a text file is looked at to choose its delimiter."""


# These words are stored: a change of them changes a result file. They are
# the reason of a file of the dilatometer and velocity stages, and, through
# NotReadError (cpt/grids.py), of a CPT file in results/failed_cpt_trace/ and
# results/cpt_sheets.csv.
class UnreadableFileError(Exception):
    """Raised when a file cannot be read as the kind of file it is."""


def decoded(data: bytes) -> str:
    """Give the text of a file.

    Parameters
    ----------
    data : bytes
        The content of a text file.

    Returns
    -------
    str
        The content read as UTF-8, without a mark of the byte order at
        its start; if it is not UTF-8, read as Windows-1252, with a
        replacement character for each byte that has no character there.
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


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
    text = decoded(data)
    sample = text[:DELIMITER_SAMPLE_CHARACTERS]
    delimiter = max(DELIMITERS, key=sample.count)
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


def is_workbook(data: bytes) -> bool:
    """Say whether the content of a file is a workbook.

    Parameters
    ----------
    data : bytes
        The content of a file, or its first bytes.

    Returns
    -------
    bool
        True if it starts as a workbook does, in the newer format, the
        older, or the older without its container; a file with the
        extension of a workbook is often delimited text.
    """
    return data.startswith((_ZIP_START, _OLE_START, *_BARE_STREAM_STARTS))


def read_grids(path: Path, data: bytes | None = None) -> dict[str, list[list[Any]]]:
    """Read the cells of every sheet of a file.

    Parameters
    ----------
    path : Path
        A workbook or a delimited text file.
    data : bytes, optional
        The content of the file, where the caller has read it; the file
        is read if it is not given. The file is read once either way.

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
    if data is None:
        try:
            data = path.read_bytes()
        except OSError as error:
            raise UnreadableFileError(f"{path.name}: {error}") from error
    if not is_workbook(data):
        return _read_text(path, data)
    engine = "openpyxl" if data.startswith(_ZIP_START) else "xlrd"
    try:
        with open(os.devnull, "w", encoding="utf-8") as nowhere:
            # The reader of old workbooks prints what it finds odd in a file.
            options: dict[str, Any] = {"logfile": nowhere} if engine == "xlrd" else {}
            # pandas takes engine_kwargs but leaves it out of its overloads.
            frames = pd.read_excel(  # ty: ignore[no-matching-overload]
                io.BytesIO(data),
                sheet_name=None,
                header=None,
                engine=engine,
                engine_kwargs=options,
            )
    except Exception as error:
        # The libraries raise many kinds of error for a damaged workbook.
        message = f"{path.name}: {type(error).__name__}: {error}"
        raise UnreadableFileError(message) from error
    return {
        str(name): frame.to_numpy(dtype=object).tolist()
        for name, frame in frames.items()
    }
