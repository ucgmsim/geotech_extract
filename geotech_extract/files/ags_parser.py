"""Read an AGS file into its groups, for the stages that read AGS files.

An AGS file holds groups (``ISPT``, ``GEOL``, ``LOCA`` and others), each
with its headings and its rows. :func:`load_ags_tables` gives each group as
a pandas DataFrame: a column ``HEADING`` that says what each row is
(``UNIT``, ``TYPE`` or ``DATA``), then one column for each heading. It tries
the standard reader (python_ags4) first. Where that one gives nothing or
fails, it reads the file with the tolerant reader of this module
(:func:`_parse_nonstandard_ags`), which reads files of AGS 4, of AGS 3, and
AGS-like files without the ``GROUP`` or ``HEADING`` rows.

Where it sits in a run: the borehole stage
(:mod:`geotech_extract.borehole.ags_miner`) calls it, and so do the
dilatometer and velocity stages, through
:mod:`geotech_extract.dilatometer.ags`. :mod:`geotech_extract.files.ags`
reads the groups that it gives (the keys ``NOT_READ`` and
``UNITS_AS_WRITTEN`` below). The CPT stage does not call it: it reads the
table of a sounding with python_ags4 itself
(:func:`geotech_extract.cpt.grids._ags_grid`).

When you would change it: when a whole AGS file, or its groups, rows or
cells, are read wrongly. Not when a heading is not known: this module knows
no heading names. A heading is taught in the stage that reads it (for the
borehole stage, see the map at the top of
:mod:`geotech_extract.borehole.ags_miner`).

Be careful: three stages read through this module, so a change here can
change the results of all three. Keep the standard reader first. Run the
tests of ``tests/files``, ``tests/borehole``, ``tests/dilatometer`` and
``tests/velocity``, then extract the three stages and compare their results.
The logger keeps the name it had before the module moved, so its lines keep
their name too.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import logging
from collections.abc import Iterable
from pathlib import Path

import chardet
import pandas as pd
from python_ags4 import AGS4
from python_ags4.AGS4 import AGS4Error

# The name its log lines have always carried, from before the module moved.
logger = logging.getLogger("geotech_extract.borehole.ags_parser")

UNITS_AS_WRITTEN = "units_as_written"
"""The key, in the ``attrs`` of a group of version 3 that has a row of units,
of the number of cells of that row as the file writes it, its mark and its
empty cells at the end included: the reader fits the row to the headings,
and only this number tells whether its cells were as many."""

NOT_READ = "not_read"
"""The key, in the ``attrs`` of a group that the tolerant reader cannot read,
of why: its cells cannot be told to their headings. Such a group is given
without rows; reading it is an error
(:func:`geotech_extract.files.ags.rows_and_units`), and the stages that read
the groups themselves leave it out with a warning that says why."""


def load_ags_tables(
    filepath: Path, data: bytes | None = None
) -> dict[str, pd.DataFrame]:
    """Read the groups of an AGS file, each as a pandas DataFrame.

    The name of the function says "tables": each table is a group of the
    file, keyed by the name of the group. It tries the official
    `AGS4.AGS4_to_dataframe` implementation first.
    If that returns empty results (common when GROUP headers are missing) or
    raises an error, a more tolerant parser is used that can handle AGS-like
    files that omit the ``GROUP``/``HEADING`` rows, such as
    ``Borehole_127920_AGS01.ags``. That parser reads the files of AGS 3,
    whose continuation lines (``<CONT>``) it joins to the row of data each
    continues: a cell of such a line is added, as written, to the end of the
    cell of the same heading in that row. A continuation line below no row
    of data is kept as a row of its own, ``CONT``.

    ``data``, the content of the file where the caller has read it, is
    decoded as each parser decodes the file it opens; the file is then not
    read again. ``filepath`` names the file in the log either way.

    A group whose cells that parser cannot tell to their headings (a heading
    written twice, a row of data or a continuation line with a value beyond
    its headings, a row that a bare quote inside a cell splits at the wrong
    commas) is given without rows, and why under ``NOT_READ`` in its
    ``attrs``; the other groups of the file are read. A group that the file
    writes twice is one group with the rows of both copies where their
    headings and units agree (see :func:`_as_one`), and one that is not read
    where they do not.
    """

    try:
        if data is None:
            tables, _headings = AGS4.AGS4_to_dataframe(
                filepath, encoding="utf-8", rename_duplicate_headers=True
            )
        else:
            # The decoding python_ags4 gives a file it opens itself.
            with io.TextIOWrapper(
                io.BytesIO(data), encoding="utf-8", errors="replace"
            ) as handle:
                tables, _headings = AGS4.AGS4_to_dataframe(
                    handle, encoding="utf-8", rename_duplicate_headers=True
                )
        if tables:
            return tables
    except AGS4Error as exc:
        logger.debug("Standard AGS4 parsing failed for %s: %s", filepath, exc)
    except Exception as exc:  # pragma: no cover - defensive
        # Don't log warning here - will only warn if fallback parser also fails
        logger.debug("Unexpected error parsing %s with python_ags4: %s", filepath, exc)

    # Try fallback parser
    try:
        parsed = _parse_nonstandard_ags(filepath, data)
        if parsed:
            return parsed
    except Exception as exc:
        # Only warn if fallback parser also fails
        logger.warning(
            "Both standard and fallback parsers failed for %s: %s", filepath, exc
        )
        raise

    # If fallback parser returned empty tables, warn
    logger.warning(
        "Standard parser failed and fallback parser returned empty tables for %s",
        filepath,
    )
    return parsed


def _parse_nonstandard_ags(
    filepath: Path, data: bytes | None = None
) -> dict[str, pd.DataFrame]:
    """Read an AGS file with the tolerant reader, line by line.

    Each line of the file is one of three kinds: a line that starts a group
    (``**ISPT`` or ``"GROUP","ISPT"``), a line of headings (``*ISPT_TOP``
    or ``"HEADING",...``), or a row (of units, of types, of data, or a
    continuation line of AGS 3). The group being read (a
    :class:`_GroupBeingRead`) is kept until the next group starts or the
    file ends; :func:`_finish_group` then gives it as a frame, or as a group
    that is not read (see :func:`load_ags_tables`).

    Parameters
    ----------
    filepath : Path
        The file, read if ``data`` is None, and named in the log.
    data : bytes or None
        The content of the file, where the caller has read it.

    Returns
    -------
    dict[str, pd.DataFrame]
        Each group by its name, as :func:`load_ags_tables` gives it; empty
        if the file holds no group with headings and rows.
    """
    detected_encoding = _detect_encoding(filepath, data)
    tables: dict[str, pd.DataFrame] = {}
    # Nothing is read before the first group starts.
    group = _GroupBeingRead()

    with (
        filepath.open(encoding=detected_encoding, errors="replace", newline="")
        if data is None
        else io.TextIOWrapper(
            io.BytesIO(data), encoding=detected_encoding, errors="replace", newline=""
        )
    ) as handle:
        lines = handle.readlines()
    reader = csv.reader(lines)
    taken = 0
    for raw_row in reader:
        # The lines this row took: a quoted cell may hold a line break.
        written = "".join(lines[taken : reader.line_num])
        taken = reader.line_num
        row = _strip_trailing_blanks(raw_row)
        if not row:
            continue
        otherwise = _split_otherwise(written, row)

        first_cell = row[0].strip()

        # Handle both **GROUP and GROUP formats
        if first_cell.startswith("**"):
            _finish_group(group, tables)
            group = _GroupBeingRead(
                name=first_cell.lstrip("*"), collecting_headings=True
            )
            continue

        # Handle GROUP format (without asterisks) - common in CSV files
        if first_cell == "GROUP" and len(row) > 1:
            _finish_group(group, tables)
            group = _GroupBeingRead(name=row[1].strip(), collecting_headings=True)
            continue

        # Handle HEADING format (without asterisks) - common in CSV files
        if first_cell == "HEADING" and group.collecting_headings:
            # Skip the first cell (HEADING) and collect the rest as column names
            cleaned = [cell.strip() for cell in row[1:] if cell and cell.strip()]
            group.headings.extend(cleaned)
            group.marks_in_place = False
            group.split_otherwise = group.split_otherwise or otherwise
            continue

        if first_cell.startswith("*") and group.collecting_headings:
            cleaned = [
                cell.lstrip("*").strip() for cell in row if cell and cell.strip()
            ]
            group.headings.extend(cleaned)
            group.marks_in_place = True
            group.split_otherwise = group.split_otherwise or otherwise
            continue

        group.collecting_headings = False

        if group.name is None or not group.headings:
            logger.debug(
                "Encountered data row before headings in %s: %s",
                filepath,
                row,
            )
            continue

        group.split_otherwise = group.split_otherwise or otherwise
        heading, values = _extract_row_heading_and_values(row, group.marks_in_place)
        if heading in ("DATA", "CONT") and any(
            cell.strip() for cell in values[len(group.headings) :]
        ):
            # A cell too many anywhere in the row would put every later
            # cell under the heading on its left; blank cells at its end
            # are cut.
            group.too_long = True
        values = _fit(values, len(group.headings))
        if heading == "CONT" and group.rows and group.rows[-1][0] == "DATA":
            # A continuation line of version 3 goes on with the cells of
            # the row above, each of its cells under the heading whose
            # cell it continues; the text is joined as it is written,
            # since a line may break inside a word.
            continued = group.rows[-1]
            continued[1:] = [
                kept + more for kept, more in zip(continued[1:], values, strict=True)
            ]
            continue
        if (
            heading == "UNIT"
            and group.marks_in_place
            and not any(kept[0] == "UNIT" for kept in group.rows)
        ):
            # Counted before the empty cells at its end are dropped.
            group.units_as_written = len(raw_row)
        group.rows.append([heading] + values)

    _finish_group(group, tables)

    return tables


@dataclasses.dataclass
class _GroupBeingRead:
    """A group of an AGS file as the tolerant reader reads it, line by line.

    See :func:`_parse_nonstandard_ags`; :func:`_finish_group` puts it into
    the groups of the file once the next group starts or the file ends.
    """

    name: str | None = None
    """The name of the group, such as ``ISPT``; None before the first group."""

    headings: list[str] = dataclasses.field(default_factory=list)
    """The headings of the group, in their order."""

    rows: list[list[str]] = dataclasses.field(default_factory=list)
    """Its rows: the kind of each row (``UNIT``, ``TYPE``, ``DATA``), then its
    cells, one under each heading."""

    collecting_headings: bool = False
    """Whether a line of headings may still come: until the first row."""

    marks_in_place: bool = False
    """Whether the group's headings are of version 3 (each marked ``*``): the
    first cell of each of its rows is then the cell of its first heading,
    or a mark such as ``<CONT>`` in its place; in a group of version 4 it
    says what the row is."""

    units_as_written: int | None = None
    """The cells of the group's row of units as the file writes it."""

    too_long: bool = False
    """Whether a row of data of the group has a value beyond its headings."""

    split_otherwise: bool = False
    """Whether a row of the group is split otherwise at its commas than at its
    quotes (a bare quote inside a cell)."""


def _finish_group(group: _GroupBeingRead, tables: dict[str, pd.DataFrame]) -> None:
    """Put a group that has been read into the groups of the file.

    Parameters
    ----------
    group : _GroupBeingRead
        The group, read whole. A row of types is added to its rows if it
        has none.
    tables : dict[str, pd.DataFrame]
        The groups of the file read so far, by their names; changed in
        place.

    Notes
    -----
    A group is kept only if it has a name, headings and rows. It is given
    as a group that is not read (see :func:`load_ags_tables`) if it writes a
    heading twice, if a row has more cells than its headings, or if a row
    is split otherwise at its commas than at its quotes. A group whose name
    is already among ``tables`` is made one with the earlier copy (see
    :func:`_as_one`).
    """
    # A group is kept if it has a name, headings and rows.
    if not (group.name and group.headings and any(row for row in group.rows)):
        return
    # Insert placeholder TYPE row if it is missing so downstream logic
    # that slices off UNIT/TYPE continues to operate.
    if not any(row[0] == "TYPE" for row in group.rows):
        group.rows.insert(1, ["TYPE"] + [""] * len(group.headings))

    columns = ["HEADING"] + group.headings
    # The first heading that the group writes a second time, if any.
    twice = None
    for place, heading in enumerate(group.headings):
        if heading in group.headings[:place]:
            twice = heading
            break
    if twice is not None:
        frame = _not_read(
            f"the heading {twice} is written twice in the group {group.name}"
        )
    elif group.too_long:
        frame = _not_read(
            f"a row of the group {group.name} has more cells than its headings"
        )
    elif group.split_otherwise:
        frame = _not_read(
            f"a row of the group {group.name} is split otherwise at its "
            "commas than at its quotes"
        )
    else:
        normalized_rows = [_fit(row, len(columns)) for row in group.rows]
        frame = pd.DataFrame(normalized_rows, columns=columns)
        if group.units_as_written is not None:
            frame.attrs[UNITS_AS_WRITTEN] = group.units_as_written
    earlier = tables.get(group.name)
    tables[group.name] = (
        frame if earlier is None else _as_one(earlier, frame, group.name)
    )


def _split_otherwise(written: str, cells: list[str]) -> bool:
    """Say whether a bare quote inside a cell splits a row at the wrong commas.

    Parameters
    ----------
    written : str
        The row as the file writes it.
    cells : list[str]
        Its cells as the csv module splits it, without the blank ones at
        its end.

    Returns
    -------
    bool
        Whether the row stands in quotes from end to end (a comma at its
        end aside), a strict reading of the csv format rejects it (a quote
        inside a quoted cell that is not doubled), and, split at ``","`` as
        the format writes its cells, it has another number of cells (blank
        ones at its end aside): the csv module then split the cell at the
        commas inside it. A cell out of quotes, or a quote doubled as the
        format writes one, is read rightly and is not so told.
    """
    quoted = written.strip().rstrip(",")
    if len(quoted) < 2 or not (quoted.startswith('"') and quoted.endswith('"')):
        return False
    try:
        for _row in csv.reader(io.StringIO(written, newline=""), strict=True):
            pass
    except csv.Error:
        at_quotes = _strip_trailing_blanks(quoted[1:-1].split('","'))
        return len(at_quotes) != len(cells)
    return False


def _not_read(reason: str) -> pd.DataFrame:
    """Give a group that cannot be read: no rows, and why (``NOT_READ``)."""
    group = pd.DataFrame(columns=pd.Index(["HEADING"]))
    group.attrs[NOT_READ] = reason
    return group


def _as_one(earlier: pd.DataFrame, later: pd.DataFrame, name: str) -> pd.DataFrame:
    """Give the two copies of a group that a file writes twice as one group.

    Parameters
    ----------
    earlier, later : pd.DataFrame
        The copies, in the order of the file.
    name : str
        The name of the group.

    Returns
    -------
    pd.DataFrame
        The rows of both, the earlier's first, where their headings are the
        same and, for each heading, they state the same unit or one of them
        holds no value under it: the unit of the copy that holds values
        stands (the earlier's where neither does). A row of data that both
        copies write alike, cell for cell, is kept once. A group that is not read
        (``NOT_READ``) where either copy is not, and where the copies differ
        otherwise.
    """
    for copy in (earlier, later):
        if NOT_READ in copy.attrs:
            return copy
    not_one = _not_read(
        f"the group {name} is written twice with other headings or units"
    )
    if list(earlier.columns) != list(later.columns):
        return not_one
    units = []
    for heading in earlier.columns[1:]:
        unit, other = _unit_of(earlier, heading), _unit_of(later, heading)
        holds = _holds_a_value(earlier, heading)
        other_holds = _holds_a_value(later, heading)
        if unit != other and holds and other_holds:
            return not_one
        units.append(other if other_holds and not holds else unit)
    # A row that both copies write alike is one row.
    written_before = {
        tuple(row) for row in earlier[earlier["HEADING"] == "DATA"].to_numpy().tolist()
    }
    # The rows of the later copy that are added: its continuation lines, and
    # its rows of data that the earlier copy does not write.
    is_added = []
    for kind, row in zip(later["HEADING"], later.to_numpy().tolist(), strict=True):
        is_added.append(
            kind == "CONT" or (kind == "DATA" and tuple(row) not in written_before)
        )
    added = later[is_added]
    parts = []
    if any((copy["HEADING"] == "UNIT").any() for copy in (earlier, later)):
        parts.append(pd.DataFrame([["UNIT", *units]], columns=earlier.columns))
    parts.append(earlier[earlier["HEADING"] != "UNIT"])
    parts.append(added)
    together = pd.concat(parts, ignore_index=True)
    # A row of units of version 3 not as long as the headings, in either copy,
    # makes the group one whose units cannot be told to their headings.
    as_written = [
        copy.attrs[UNITS_AS_WRITTEN]
        for copy in (earlier, later)
        if UNITS_AS_WRITTEN in copy.attrs
    ]
    if as_written:
        together.attrs[UNITS_AS_WRITTEN] = next(
            (cells for cells in as_written if cells != len(units)), as_written[0]
        )
    return together


def _unit_of(group: pd.DataFrame, heading: str) -> str:
    """Give the unit a copy of a group states for a heading, empty if none."""
    stated = group.loc[group["HEADING"] == "UNIT", heading]
    return str(stated.iloc[0]).strip() if len(stated) else ""


def _holds_a_value(group: pd.DataFrame, heading: str) -> bool:
    """Say whether a row of data of a copy of a group has a value under a heading."""
    cells = group.loc[group["HEADING"] == "DATA", heading]
    return bool((cells.astype(str).str.strip() != "").any())


def _extract_row_heading_and_values(
    row: list[str], marks_in_place: bool
) -> tuple[str, list[str]]:
    """Say what kind of row a row of a group is, and give its cells.

    Parameters
    ----------
    row : list[str]
        The cells of the row as the csv module splits it.
    marks_in_place : bool
        Whether the group's headings are of AGS 3 (each marked ``*``).

    Returns
    -------
    tuple[str, list[str]]
        The kind of the row and its cells under the headings. A row of AGS
        3 may begin with a mark such as ``<UNITS>`` or ``<CONT>``: the kind
        is the mark in capitals without its brackets and without an ``S``
        at its end (``UNIT``, ``CONT``); in a group whose headings are of
        AGS 3 the mark stands in the place of the cell of the first
        heading, which is then empty. A row of AGS 4 begins with its kind
        (``HEADING``, ``UNIT``, ``TYPE`` or ``DATA``). Any other row is a
        row of data, all its cells under the headings.
    """
    first_cell = row[0].strip()
    if first_cell.startswith("<") and first_cell.endswith(">"):
        tag = first_cell.strip("<>").strip().upper()
        tag = tag.removesuffix("S")
        # In a group of version 3 a mark such as <UNITS> stands in the place
        # of the cell of the first heading, which it leaves empty.
        return tag, [""] + row[1:] if marks_in_place else row[1:]

    # Handle standard AGS format where first cell is HEADING/UNIT/TYPE/DATA
    if first_cell in ("HEADING", "UNIT", "TYPE", "DATA"):
        return first_cell, row[1:]

    return "DATA", row


def _fit(row: list[str], length: int) -> list[str]:
    """Give a row so many cells: empty ones added at its end, or the last cut off."""
    return (row + [""] * length)[:length]


def _strip_trailing_blanks(row: Iterable[str]) -> list[str]:
    """Give the cells of a row without the empty ones at its end."""
    trimmed = list(row)
    while trimmed and trimmed[-1] == "":
        trimmed.pop()
    return trimmed


def _detect_encoding(filepath: Path, data: bytes | None = None) -> str:
    """Guess the encoding of an AGS file with chardet; UTF-8 if it cannot tell.

    The file is read only where ``data`` is None; a file that cannot be read
    is UTF-8 here, and the tolerant reader then fails on it.
    """
    if data is not None:
        raw = data
    else:
        try:
            raw = filepath.read_bytes()
        except OSError:
            logger.debug("Failed to read bytes for encoding detection: %s", filepath)
            return "utf-8"

    detection = chardet.detect(raw)
    encoding = detection.get("encoding") or "utf-8"
    return encoding
