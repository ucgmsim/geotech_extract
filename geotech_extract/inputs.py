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
``Error:``.

Be careful: :func:`read_as_text` keeps each cell as the text it holds
("0", "2.30", "007", "NA"), where pandas would make a number of it or
nothing; only the columns of whole numbers that it is given are written
again, as whole numbers. ``tests/test_inputs.py`` pins both.
:func:`refuse_lacking_columns` holds the words of every refusal of a result
file that lacks a column. The README ("Earlier versions") quotes them, and
tests compare the whole line: change them in all three places together.
"""

from collections.abc import Collection, Sequence
from pathlib import Path

import pandas as pd

from geotech_extract.cells import whole_number_text


class InputError(ValueError):
    """Raised when a file handed to a step is not one that it can use."""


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
        the stage wrote it.
    """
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
        If the file lacks a column that is read.
    ValueError
        If a column of ``whole`` holds text that is no number, or a number
        that is not whole.
    """
    columns_of(path, needed, kind)
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    for column in whole:
        rows[column] = [whole_number_text(number) for number in rows[column]]
    return rows
