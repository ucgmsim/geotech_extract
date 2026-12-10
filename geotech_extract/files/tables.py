"""Write a CSV file of results that holds the rows of many records.

A stage of ``gex extract`` writes some of its results as one CSV file for
all the records of a run. :func:`write_rows` writes each cell of such a file
from its own value alone, so that the text of a record's row does not change
with the other records that a run reads. The stage names its columns of
whole numbers and its columns of decimals; every other value is written as
it came.

Where it sits in a run: three stages of ``gex extract`` call
:func:`write_rows`. The ``spt`` stage writes its four files of AGS files
with it (``borehole/ags_miner.py``), the ``velocity`` stage its two files
(``velocity/run.py``), and the ``dilatometer`` stage its five files
(``dilatometer/run.py``). It calls pandas, and ``fileio.atomic_path`` so
that a file takes its name only when it is whole.

When you would change it: when you add a column to one of these files
(the details below say how to choose its kind), or when a stage writes a
new file of many records: write it with :func:`write_rows`, not with
pandas' own ``to_csv``.

Be careful: these files are stored results. A change to how a value is
written changes them, so it needs a person's decision and an entry in
CHANGELOG.md (rule 8 of AGENTS.md). ``tests/files/test_tables.py`` holds,
on made-up rows, that a row is written the same alone as beside other rows.
It also fails when a module of the package calls ``to_csv`` and is not in
its list ``LETS_PANDAS_WRITE``.

The details follow. pandas, left to itself, gives each column of a table
one type, which it chooses from every value in the column. A column that
holds the whole number 12 in the row of one record, and nothing in the row
of another, is then a column of decimals, and 12 is written ``12.0``;
without the other record, it is written ``12``. So the text of a record's
row would change with the other records that a run reads.

:func:`write_rows` never lets pandas choose a column's type from its
values. Each value is written as it came: a whole number as a whole
number, a decimal as a decimal, a text as it is, and nothing as an empty
cell. A stage can name a column in ``whole_numbers`` (12.0 is written 12):
the column is then made a column of whole numbers on purpose. Or it can
name it in ``decimals`` (12 is written 12.0). Each stage names its columns
so that a run over all the records writes the same text as before.

When you add a column to such a file, choose one of three:

- A measured number (a depth, a pressure, a velocity): put it in the
  decimals.
- A count, or a place in a file: put it in the whole numbers.
- A text, or a cell as the source file writes it: name it nowhere.

A new column changes what is stored: it needs a person's decision and an
entry in CHANGELOG.md (rule 8 of AGENTS.md).

Some files of many records are written row by row with the ``csv``
module, not by this module: ``cpt_sheets.csv`` and the four files of
``supplemental_values/`` (``geotech_extract/cpt/run.py`` and
``geotech_extract/cpt/supplemental_record.py``), and ``spt/pdf_pages.csv``
(``geotech_extract/borehole/miner.py``). There too each cell is made from
its own value alone.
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

    Notes
    -----
    A value written as it came, in a column of decimals or in a column
    named nowhere, is written as Python writes it with ``str``, whatever the
    other rows hold: a datetime as ``2020-03-02 00:00:00`` (with its time of
    day, also at midnight), a ``datetime.date`` as ``2020-03-02``, and a
    ``numpy.float32`` as the shortest text that gives it back (``0.1``).
    """
    frame = pd.DataFrame(list(rows), columns=pd.Index(columns), dtype=object)
    for column in whole_numbers:
        frame[column] = frame[column].astype("Int64")
    for column in decimals:
        # A Series of dtype object: pandas does not choose the column's type
        # from all its rows, as it does for a plain list.
        frame[column] = pd.Series(
            [_as_decimal(value) for value in frame[column]],
            index=frame.index,
            dtype=object,
        )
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
