"""Small rules that turn a cell or a value into text, a number or nothing.

The package reads two kinds of cell, each by rules of its own:

- a cell of a grid, a sheet of a workbook or a text file of a source as a
  reader finds it: :func:`holds_something`, :func:`text_of` and
  :func:`cell_at`, and the text of a cell as it is compared with a list of
  names or labels, :func:`compared`;
- a cell of a file that the package wrote itself, or of the record index:
  :func:`given`, :func:`strict_number`, :func:`number_of_text` and
  :func:`whole_number_text`. A value there that is no number where one
  should be is a fault: the three that read a number raise on it, where
  :func:`given` only says whether the cell is empty.

The readers keep other rules where theirs differ from these at the margin
(in what is empty, in which text is a number, in how a whole number is
written), and keep those beside the reader.
"""

import math
from collections.abc import Sequence
from typing import Any

import pandas as pd


def holds_something(cell: object) -> bool:
    """Say whether a cell of a grid holds anything.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    bool
        False for None, for a float that is not a number and for text that
        is only white space; True for anything else (``pd.NA`` included).
    """
    if cell is None:
        return False
    if isinstance(cell, float):
        return not math.isnan(cell)
    if isinstance(cell, str):
        return bool(cell.strip())
    return True


def text_of(cell: Any) -> str:
    """Give the words of a cell of a grid.

    Parameters
    ----------
    cell : Any
        A cell of a grid.

    Returns
    -------
    str
        What the cell holds as text, without the white space around it and
        with the white space inside it as single spaces; empty for None and
        for a float that is not a number.
    """
    if cell is None or (isinstance(cell, float) and math.isnan(cell)):
        return ""
    return " ".join(str(cell).split())


def compared(text: str) -> str:
    """Give text as it is compared with names and labels.

    Parameters
    ----------
    text : str
        The text of a cell.

    Returns
    -------
    str
        The text in lower case, without the white space around it and with
        the white space inside it as single spaces.
    """
    return " ".join(text.lower().split())


def cell_at(row: Sequence[Any], column: int) -> Any:
    """Give a cell of a row that may be shorter than its table.

    Parameters
    ----------
    row : Sequence[Any]
        The cells of a row.
    column : int
        The column.

    Returns
    -------
    Any
        The cell; None if the row ends before the column.
    """
    return row[column] if column < len(row) else None


def given(value: object) -> Any:
    """Give a cell of a result file or of the index, or None for an empty one.

    Parameters
    ----------
    value : object
        A cell read by pandas.

    Returns
    -------
    Any
        None for None, ``pd.NA``, a float that is not a number and text
        that is empty or only white space; text without the white space
        around it; anything with an ``item`` (a scalar of numpy) as the
        Python value it holds; anything else as it is.
    """
    if value is None or value is pd.NA:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str):
        return value.strip() or None
    return value.item() if hasattr(value, "item") else value  # ty: ignore[call-non-callable]


def strict_number(value: object) -> float | None:
    """Give a cell of a result file or of the index as a number.

    Parameters
    ----------
    value : object
        A cell read by pandas.

    Returns
    -------
    float or None
        The number; None for a cell that :func:`given` finds empty.

    Raises
    ------
    ValueError
        If the cell holds text that is no number.
    """
    cell = given(value)
    return None if cell is None else float(cell)


def number_of_text(text: str) -> float | None:
    """Give the text of a cell, read as text, as a number.

    Parameters
    ----------
    text : str
        The cell, as a result file read with every cell as text gives it.

    Returns
    -------
    float or None
        The number; None for empty text.

    Raises
    ------
    ValueError
        If the text is no number (white space alone included).
    """
    return float(text) if text else None


def whole_number_text(text: str) -> str:
    """Write the text of a whole number in one way.

    Parameters
    ----------
    text : str
        The cell, as a result file read with every cell as text gives it.

    Returns
    -------
    str
        The text of the whole number (``7`` for ``7`` and ``7.0``); empty
        for empty text.

    Raises
    ------
    ValueError
        If the text is no number, or a number that is not whole (``7.5``,
        ``inf``): it is not cut to a whole number, which could be another
        record's.
    """
    if not text:
        return ""
    number = float(text)
    if not number.is_integer():
        raise ValueError(f"not a whole number: {text!r}")
    return str(int(number))
