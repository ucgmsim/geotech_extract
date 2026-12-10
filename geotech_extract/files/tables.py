"""Write a CSV file of results that holds the rows of many records.

pandas, left to itself, gives each column of a table one type, which it
guesses from every value in the column. A column that holds the whole
number 12 in the row of one record, and nothing in the row of another, is
then a column of decimals, and 12 is written ``12.0``; without the other
record, it is written ``12``. So the text of a record's row would change
with the other records that a run reads.

:func:`write_rows` guesses nothing. Each value is written as it came: a
whole number as a whole number, a decimal as a decimal, a text as it is,
and nothing as an empty cell. The stage that writes a file can state a
column otherwise, by its name: a column of whole numbers, or a column of
decimals, in which a whole number is written as a decimal (``12.0``). Each
stage states its columns so that a run over all the records writes what it
wrote before this module.

When you add a column to such a file, think about how its values come:
- A column whose values can be whole numbers in one record and decimals or
  nothing in another, and which you want written as decimals, goes into
  the decimals the stage states.
- A column of counts, or of places in a file, goes into its whole numbers.
- Any other column is written as each value came.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from numbers import Integral
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.fileio import atomic_path


def write_rows(
    path: Path,
    rows: Iterable[Mapping[str, Any]],
    columns: Sequence[str],
    *,
    whole_numbers: Collection[str] = (),
    decimals: Collection[str] = (),
) -> None:
    """Write rows to a CSV file, the text of each cell made from its own value alone.

    Parameters
    ----------
    path : Path
        The CSV file to write. Its folder is made. The file is written
        under a temporary name and takes its name when it is whole
        (:func:`~geotech_extract.fileio.atomic_path`).
    rows : Iterable[Mapping[str, Any]]
        The rows, each a dictionary by the names of the columns. A column
        that a row does not have is empty in it.
    columns : Sequence[str]
        The columns of the file, in order. With no row, the file has this
        header alone.
    whole_numbers : Collection[str], optional
        The columns of whole numbers: each value is written as a whole
        number (``12``), and nothing as an empty cell. A value with a part
        after the point is refused (``TypeError``).
    decimals : Collection[str], optional
        The columns of decimals: a whole number is written as a decimal
        (``12.0``); any other value as it came.
    """
    frame = pd.DataFrame(list(rows), columns=pd.Index(columns), dtype=object)
    for column in whole_numbers:
        frame[column] = frame[column].astype("Int64")
    for column in decimals:
        frame[column] = [_as_decimal(value) for value in frame[column]]
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(path) as temporary:
        frame.to_csv(temporary, index=False)


def _as_decimal(value: Any) -> Any:
    """Make a whole number a decimal; give any other value as it is.

    Parameters
    ----------
    value : Any
        A value of a cell.

    Returns
    -------
    Any
        ``12.0`` for ``12``. True and False are not numbers here, and stay
        as they are.
    """
    if isinstance(value, Integral) and not isinstance(value, bool):
        return float(value)
    return value
