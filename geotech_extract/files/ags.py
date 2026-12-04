"""The rows of data and the unit of each heading of the groups of an AGS file.

The reader of the package (:func:`geotech_extract.files.ags_parser.load_ags_tables`)
gives a group as a frame with a column ``HEADING`` that says what each row
is. An AGS file of version 3 writes ``<UNITS>`` in the place of the unit of
its first heading, and that reader gives its row of units one place to the
left, so the units of such a file are read from the file itself.
"""

import csv
from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd

_KINDS_OF_ROW = {"UNIT", "TYPE", "DATA"}
_MARK_OF_UNITS = "<UNITS>"
# The heading of the location of a row: that of version 4, then that of
# version 3.
_LOCATION_HEADINGS = ("LOCA_ID", "HOLE_ID")


class AgsError(Exception):
    """Raised when an AGS file cannot be read."""


def units_of_ags_3(path: Path) -> dict[str, list[str]] | None:
    """Read the rows of units of an AGS file of version 3.

    Parameters
    ----------
    path : Path
        An AGS file.

    Returns
    -------
    dict[str, list[str]] or None
        For each group its row of units as the file writes it, the mark
        ``<UNITS>`` in the place of the first heading. None for a file that
        is not of version 3 (no group is named with ``**``).

    Raises
    ------
    AgsError
        If a row of the file cannot be read (a field longer than the reader
        of rows takes).
    """
    lines = path.read_bytes().decode("latin-1").splitlines()
    units: dict[str, list[str]] = {}
    group = None
    try:
        for row in csv.reader(lines):
            first = row[0].strip() if row else ""
            if first.startswith("**"):
                group = first.lstrip("*")
            elif first == _MARK_OF_UNITS and group is not None and group not in units:
                units[group] = [cell.strip() for cell in row]
    except csv.Error as error:
        raise AgsError(f"{type(error).__name__}: {error}") from error
    return units if group is not None else None


def rows_and_units(
    frame: pd.DataFrame, group: str, of_ags_3: Mapping[str, Sequence[str]] | None
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Give the rows of data of a group and the unit of each of its headings.

    Parameters
    ----------
    frame : pd.DataFrame
        The group as the reader of the package gives it: a column
        ``HEADING`` that says what each row is, and one column a heading.
    group : str
        The name of the group.
    of_ags_3 : Mapping[str, Sequence[str]] or None
        The rows of units of a file of version 3; None for another file.

    Returns
    -------
    tuple[list[dict[str, str]], dict[str, str]]
        The rows of data, each cell as written without the white space
        around it, and the stated unit of each heading.

    Raises
    ------
    AgsError
        If the group has a row that is neither of units, of types nor of
        data (a continuation line of version 3 that continues no row of
        data, which the reader keeps as it is), or a row of units that is
        not as long as its headings: the cells of such a group cannot be
        told to their headings.
    """
    headings = [str(name) for name in frame.columns[1:]]
    kinds = {str(kind) for kind in frame["HEADING"]}
    if kinds - _KINDS_OF_ROW:
        raise AgsError(
            f"the group {group} has rows that are not read: "
            f"{', '.join(sorted(kinds - _KINDS_OF_ROW))}"
        )
    if of_ags_3 is None:
        stated = frame.loc[frame["HEADING"] == "UNIT", headings]
        written = stated.iloc[0].tolist() if len(stated) else [""] * len(headings)
    else:
        written = list(of_ags_3.get(group, [""] * len(headings)))
        if len(written) != len(headings):
            raise AgsError(
                f"the row of units of the group {group} is not as long as its headings"
            )
        # The mark stands where the unit of the first heading would.
        written[0] = ""
    units = {
        heading: str(unit).strip()
        for heading, unit in zip(headings, written, strict=True)
    }
    data = frame.loc[frame["HEADING"] == "DATA", headings]
    rows = [
        {
            heading: str(cell).strip()
            for heading, cell in zip(headings, row, strict=True)
        }
        for row in data.to_numpy().tolist()
    ]
    return rows, units


def location_column(group: pd.DataFrame) -> str | None:
    """Name the column of a group that holds the location of each row.

    Parameters
    ----------
    group : pd.DataFrame
        A group of an AGS file, as read.

    Returns
    -------
    str or None
        ``LOCA_ID`` if the group has that column, else ``HOLE_ID`` if it has
        that one, else None.
    """
    return next((name for name in _LOCATION_HEADINGS if name in group.columns), None)
