"""What a step refuses of the files it is handed.

A build reads the record index and the result files of the stages. A file
that it cannot use (written by an earlier version, cut short, of a record
that the index does not hold) is refused with :class:`InputError`, whose
words say what is wrong, and some what to run again. Any other
error is a fault of the code and keeps its traceback.

In ``gex build-db`` the loaders of ``db/`` check the columns of a CSV result
file with :func:`columns_of`; those of the findings, the velocity profiles
and the dilatometer tests read its cells with :func:`read_as_text`.
``borehole.results`` raises :class:`InputError` too, and
``pipeline.build_databases`` turns it into the refusal
``the databases were not built: ...``, which the command prints after
``Error:``. A file that is damaged (of 0 bytes, cut short, or not of its
format) is refused as it is read, in the block of
:func:`refusing_a_damaged_file`, by every step that reads it: the record
index also by ``gex index``, ``gex extract`` and ``gex summary``, whose
refusal ``cli._STEP_FAILURES`` prints as one line.

Be careful: :func:`read_as_text` keeps each cell as the text it holds
("0", "2.30", "007", "NA"), where pandas would make a number of it or
nothing; only the columns of whole numbers that it is given are written
again, as whole numbers. ``tests/test_inputs.py`` pins both.
:func:`refuse_lacking_columns` holds the words of every refusal of a result
file that lacks a column. The README ("Earlier versions") quotes them, and
tests compare the whole line: change them in all three places together.
:data:`_WHAT_IS_WRONG` holds what the refusal of a damaged file says is
wrong; ``tests/test_end_to_end.py`` compares the whole line.
"""

import contextlib
import gzip
import zlib
from collections.abc import Collection, Generator, Sequence
from pathlib import Path

import pandas as pd
from pyarrow import ArrowInvalid

from geotech_extract.cells import whole_number_text


class InputError(ValueError):
    """Raised when a file handed to a step is not one that it can use."""


def run_again(kind: str) -> str:
    """Say what writes the results of a stage again.

    Parameters
    ----------
    kind : str
        The stage, as ``gex extract --only`` names it.

    Returns
    -------
    str
        The sentence that ends a refusal of one of its results.
    """
    return f"Run `gex extract --only {kind}` again."


_CUT_SHORT = "it is cut short or damaged."
_WHAT_IS_WRONG: dict[type[Exception], str] = {
    pd.errors.EmptyDataError: f"is empty: {_CUT_SHORT}",
    EOFError: f"is not a whole gzip file: {_CUT_SHORT}",
    gzip.BadGzipFile: f"is not a whole gzip file: {_CUT_SHORT}",
    zlib.error: f"is not a whole gzip file: {_CUT_SHORT}",
    pd.errors.ParserError: f"is not a whole CSV file: {_CUT_SHORT}",
    UnicodeDecodeError: "holds bytes that are not text (UTF-8): it is damaged.",
    ArrowInvalid: f"is not a whole parquet file: {_CUT_SHORT}",
}
"""The errors that reading a damaged file gives, and what the line says is
wrong with the file. gzip gives ``EOFError`` for a file cut short."""


@contextlib.contextmanager
def refusing_a_damaged_file(path: Path, what_to_do: str) -> Generator[None]:
    """Refuse in one line a file that the block cannot read because it is damaged.

    A file of 0 bytes, cut short, or not of its format makes pandas, gzip or
    pyarrow raise an error that names no file, and Click shows a gzip file
    cut short only as "Aborted.". In the block, such an error becomes an
    :class:`InputError` that names the file by its folder and its name, says
    what is wrong, and ends with what to do. Put only the reading of the
    file in the block, so that an error of the code keeps its traceback. An
    error of the disk (``OSError``) passes through.

    Be careful: an error in the reading's own arguments can be of these
    classes too (pyarrow gives ``ArrowInvalid`` for a column that the file
    lacks; a wrong compression gives ``BadGzipFile``), and is then worded as
    damage. Give the reader no column, filter or compression that a file
    may not match. ``tests/test_inputs.py`` fails if ``OSError``,
    ``ValueError`` or ``KeyError`` is caught too.

    Parameters
    ----------
    path : Path
        The file that the block reads.
    what_to_do : str
        What the person is to do, as one or more sentences.

    Yields
    ------
    None
        Control, for the reading of the file.

    Raises
    ------
    InputError
        If the file is empty, is not a whole gzip, CSV or parquet file, or
        holds bytes that are not text.
    """
    try:
        yield
    except tuple(_WHAT_IS_WRONG) as error:
        wrong = next(
            words for kind, words in _WHAT_IS_WRONG.items() if isinstance(error, kind)
        )
        raise InputError(
            f"{path.parent.name}/{path.name} {wrong} {what_to_do}"
        ) from error


def refuse_lacking_columns(
    name: str, columns: Collection[str], needed: Collection[str], kind: str
) -> None:
    """Refuse a result file that lacks a column that a step reads.

    Parameters
    ----------
    name : str
        The name of the file, as the message gives it.
    columns : Collection[str]
        The columns the file has.
    needed : Collection[str]
        The columns that the step reads.
    kind : str
        The kind of extraction that writes the file, as ``gex extract
        --only`` names it.

    Raises
    ------
    InputError
        If the file lacks a column that is read: an earlier version of
        the stage wrote it.
    """
    lacking = sorted(set(needed) - set(columns))
    if lacking:
        raise InputError(
            f"{name} lacks the columns {', '.join(lacking)}: it was written "
            f"by an earlier version of gex. Run `gex extract --only {kind}` again."
        )


def columns_of(path: Path, needed: Collection[str], kind: str) -> list[str]:
    """Read the names of the columns of a result file, and refuse it if one is missing.

    Parameters
    ----------
    path : Path
        A CSV file that a stage wrote.
    needed : Collection[str]
        The columns that the step reads.
    kind : str
        The kind of extraction that writes the file, as ``gex extract
        --only`` names it.

    Returns
    -------
    list[str]
        The columns the file has, in its order.

    Raises
    ------
    InputError
        If the file lacks a column that is read: an earlier version of
        the stage wrote it; or it is empty or damaged
        (:func:`refusing_a_damaged_file`).
    """
    with refusing_a_damaged_file(path, run_again(kind)):
        columns = list(pd.read_csv(path, nrows=0).columns)
    refuse_lacking_columns(path.name, columns, needed, kind)
    return columns


def read_as_text(
    path: Path, needed: Collection[str], kind: str, *, whole: Sequence[str] = ()
) -> pd.DataFrame:
    """Read a result file with every cell as the text it holds.

    Parameters
    ----------
    path : Path
        A CSV file that a stage wrote.
    needed : Collection[str]
        The columns that the step reads.
    kind : str
        The kind of extraction that writes the file, as ``gex extract
        --only`` names it.
    whole : Sequence[str], optional
        The columns that hold whole numbers, such as the record's number.
        Each is written as the text of a whole number (``7`` for ``7.0``),
        so that the files of a stage meet, and the records, however a
        number was written; an empty cell stays empty.

    Returns
    -------
    pd.DataFrame
        Its rows, every cell text and an empty cell empty text: what a
        file writes ("0", "2.30", a name such as "007" or "NA") is then
        kept as it is written, where pandas would make numbers of it
        ("0.0", "2.3") or nothing.

    Raises
    ------
    InputError
        If the file lacks a column that is read, or is damaged
        (:func:`refusing_a_damaged_file`).
    ValueError
        If a column of ``whole`` holds text that is no number, or a number
        that is not whole.
    """
    columns_of(path, needed, kind)
    with refusing_a_damaged_file(path, run_again(kind)):
        rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    for column in whole:
        rows[column] = [whole_number_text(number) for number in rows[column]]
    return rows
