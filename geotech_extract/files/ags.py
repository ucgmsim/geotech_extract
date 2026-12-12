"""The rows of data and the unit of each heading of the groups of an AGS file.

The reader of the package (:func:`geotech_extract.files.ags_parser.load_ags_tables`)
gives a group as a frame with a column ``HEADING`` that says what each row
is, and each unit under its own heading (an AGS file of version 3 writes
``<UNITS>`` in the place of the unit of its first heading, which has none).
:func:`rows_and_units` gives the rows of data of a group as text, with the
unit of each heading; :func:`data_rows` and :func:`location_column` give the
rows of data and the column that names the hole of each row.

Where it sits in a run: the dilatometer and velocity stages read their
groups with :func:`rows_and_units` (through ``dilatometer.ags.read_tests``).
The borehole stage (``borehole.ags_miner``, ``borehole.groundwater``) and the
CPT stage (``grids._ags_grid``) use :func:`data_rows` and
:func:`location_column`.

When you would change it: when the rows or the units of a group are given
wrongly to the stages.

Be careful: the words of :class:`AgsError` are stored, as the reason of the
file in the results of the dilatometer and velocity stages.
"""

import pandas as pd

from geotech_extract.files.ags_parser import NOT_READ, UNITS_AS_WRITTEN

_KINDS_OF_ROW = {"UNIT", "TYPE", "DATA"}
# The heading of the location of a row: that of version 4, then that of
# version 3.
_LOCATION_HEADINGS = ("LOCA_ID", "HOLE_ID")


class AgsError(Exception):
    """Raised when an AGS file cannot be read."""


def rows_and_units(
    frame: pd.DataFrame, group: str
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Give the rows of data of a group and the unit of each of its headings.

    Parameters
    ----------
    frame : pd.DataFrame
        The group as the reader of the package gives it: a column
        ``HEADING`` that says what each row is, and one column a heading.
        A group without a row of headings comes without any column.
    group : str
        The name of the group.

    Returns
    -------
    tuple[list[dict[str, str]], dict[str, str]]
        The rows of data, each cell as written without the white space
        around it, and the stated unit of each heading.

    Raises
    ------
    AgsError
        If the reader could not read the group (its reason, ``NOT_READ``:
        a heading written twice, a row with a value beyond its headings, two
        copies of the group that differ), if the file names the group but
        gives it no row of headings (a file cut just after that line), if
        the group has a row that is neither of units, of types nor of data
        (a continuation line of version 3 that continues no row of data,
        which the reader keeps as it is), or a row of units of version 3
        that the file writes with more or fewer cells than the group has
        headings: the cells of such a group cannot be told to their
        headings.
    """
    if NOT_READ in frame.attrs:
        raise AgsError(frame.attrs[NOT_READ])
    if "HEADING" not in frame.columns:
        # A group that the file names but gives no row of headings, such as
        # a file cut just after that line: the reader gives a frame without
        # any column.
        raise AgsError(f"the group {group} has no row of headings")
    headings = [str(name) for name in frame.columns[1:]]
    kinds = {str(kind) for kind in frame["HEADING"]}
    if kinds - _KINDS_OF_ROW:
        raise AgsError(
            f"the group {group} has rows that are not read: "
            f"{', '.join(sorted(kinds - _KINDS_OF_ROW))}"
        )
    if frame.attrs.get(UNITS_AS_WRITTEN, len(headings)) != len(headings):
        raise AgsError(
            f"the row of units of the group {group} is not as long as its headings"
        )
    stated = frame.loc[frame["HEADING"] == "UNIT", headings]
    written = stated.iloc[0].tolist() if len(stated) else [""] * len(headings)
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


def data_rows(group: pd.DataFrame) -> pd.DataFrame:
    """Give the rows of data of a group.

    Parameters
    ----------
    group : pd.DataFrame
        A group of an AGS file, as read: its column ``HEADING`` says what
        each row is.

    Returns
    -------
    pd.DataFrame
        The rows whose ``HEADING`` is ``DATA``, with every column: those of
        the units and the types are left out by what they are, whether a
        group has both, one or neither.
    """
    return group[group["HEADING"] == "DATA"]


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
