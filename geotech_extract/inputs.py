"""What a step refuses of the files it is handed.

A build reads the record index and the result files of the stages. A file
that it cannot use (written by an earlier version, cut short, of a record
that the index does not hold) is refused with :class:`InputError`, which
says what to run again; the commands print it as one line. Any other
error is a fault of the code and keeps its traceback.
"""

from collections.abc import Collection
from pathlib import Path

import pandas as pd


class InputError(ValueError):
    """Raised when a file handed to a step is not one that it can use."""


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
    lacking = sorted(set(needed) - set(columns))
    if lacking:
        raise InputError(
            f"{path.name} lacks the columns {', '.join(lacking)}: it was written "
            f"by an earlier version of gex. Run `gex extract --only {kind}` again."
        )
    return columns
