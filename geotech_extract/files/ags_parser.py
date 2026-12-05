from __future__ import annotations

import csv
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
    """Load AGS tables into pandas DataFrames.

    Attempts to use the official `AGS4.AGS4_to_dataframe` implementation first.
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
    its headings) is given without rows, and why under ``NOT_READ`` in its
    ``attrs``; the other groups of the file are read.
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
    detected_encoding = _detect_encoding(filepath, data)
    tables: dict[str, pd.DataFrame] = {}

    current_group: str | None = None
    current_headings: list[str] = []
    current_rows: list[list[str]] = []
    collecting_headings = False
    # Whether the group's headings are of version 3 (each marked ``*``): the
    # first cell of each of its rows is then the cell of its first heading,
    # or a mark such as ``<CONT>`` in its place; in a group of version 4 it
    # says what the row is.
    marks_in_place = False
    # The cells of the group's row of units as the file writes it.
    units_as_written: int | None = None
    # Whether a row of data of the group has a value beyond its headings.
    too_long = False

    def flush_group() -> None:
        nonlocal current_group, current_headings, current_rows, collecting_headings
        nonlocal marks_in_place, units_as_written, too_long
        # A group is kept if it has a name, headings and rows.
        if current_group and current_headings and any(row for row in current_rows):
            # Insert placeholder TYPE row if it is missing so downstream logic
            # that slices off UNIT/TYPE continues to operate.
            if not any(row[0] == "TYPE" for row in current_rows):
                current_rows.insert(1, ["TYPE"] + [""] * len(current_headings))

            columns = ["HEADING"] + current_headings
            twice = next(
                (
                    heading
                    for place, heading in enumerate(current_headings)
                    if heading in current_headings[:place]
                ),
                None,
            )
            if twice is not None:
                tables[current_group] = _not_read(
                    f"the heading {twice} is written twice in the group {current_group}"
                )
            elif too_long:
                tables[current_group] = _not_read(
                    f"a row of the group {current_group} has more cells than "
                    "its headings"
                )
            else:
                normalized_rows = [_fit(row, len(columns)) for row in current_rows]
                tables[current_group] = pd.DataFrame(normalized_rows, columns=columns)
                if units_as_written is not None:
                    tables[current_group].attrs[UNITS_AS_WRITTEN] = units_as_written

        current_group = None
        current_headings = []
        current_rows = []
        collecting_headings = False
        marks_in_place = False
        units_as_written = None
        too_long = False

    def start(group: str) -> None:
        nonlocal current_group, collecting_headings
        flush_group()
        current_group = group
        collecting_headings = True

    with (
        filepath.open(encoding=detected_encoding, errors="replace", newline="")
        if data is None
        else io.TextIOWrapper(
            io.BytesIO(data), encoding=detected_encoding, errors="replace", newline=""
        )
    ) as handle:
        reader = csv.reader(handle)
        for raw_row in reader:
            row = _strip_trailing_blanks(raw_row)
            if not row:
                continue

            first_cell = row[0].strip()

            # Handle both **GROUP and GROUP formats
            if first_cell.startswith("**"):
                start(first_cell.lstrip("*"))
                continue

            # Handle GROUP format (without asterisks) - common in CSV files
            if first_cell == "GROUP" and len(row) > 1:
                start(row[1].strip())
                continue

            # Handle HEADING format (without asterisks) - common in CSV files
            if first_cell == "HEADING" and collecting_headings:
                # Skip the first cell (HEADING) and collect the rest as column names
                cleaned = [cell.strip() for cell in row[1:] if cell and cell.strip()]
                current_headings.extend(cleaned)
                marks_in_place = False
                continue

            if first_cell.startswith("*") and collecting_headings:
                cleaned = [
                    cell.lstrip("*").strip() for cell in row if cell and cell.strip()
                ]
                current_headings.extend(cleaned)
                marks_in_place = True
                continue

            collecting_headings = False

            if current_group is None or not current_headings:
                logger.debug(
                    "Encountered data row before headings in %s: %s",
                    filepath,
                    row,
                )
                continue

            heading, values = _extract_row_heading_and_values(row, marks_in_place)
            if heading in ("DATA", "CONT") and any(
                cell.strip() for cell in values[len(current_headings) :]
            ):
                # A cell too many anywhere in the row would put every later
                # cell under the heading on its left; blank cells at its end
                # are cut.
                too_long = True
            values = _fit(values, len(current_headings))
            if heading == "CONT" and current_rows and current_rows[-1][0] == "DATA":
                # A continuation line of version 3 goes on with the cells of
                # the row above, each of its cells under the heading whose
                # cell it continues; the text is joined as it is written,
                # since a line may break inside a word.
                continued = current_rows[-1]
                continued[1:] = [
                    kept + more
                    for kept, more in zip(continued[1:], values, strict=True)
                ]
                continue
            if (
                heading == "UNIT"
                and marks_in_place
                and not any(kept[0] == "UNIT" for kept in current_rows)
            ):
                # Counted before the empty cells at its end are dropped.
                units_as_written = len(raw_row)
            current_rows.append([heading] + values)

    flush_group()

    return tables


def _not_read(reason: str) -> pd.DataFrame:
    """Give a group that cannot be read: no rows, and why (``NOT_READ``)."""
    group = pd.DataFrame(columns=pd.Index(["HEADING"]))
    group.attrs[NOT_READ] = reason
    return group


def _extract_row_heading_and_values(
    row: list[str], marks_in_place: bool
) -> tuple[str, list[str]]:
    first_cell = row[0].strip()
    if first_cell.startswith("<") and first_cell.endswith(">"):
        tag = first_cell.strip("<>").strip().upper()
        tag = tag.removesuffix("S")
        tag = {"UNIT": "UNIT", "TYPE": "TYPE", "DATA": "DATA"}.get(tag, tag)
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
    trimmed = list(row)
    while trimmed and trimmed[-1] == "":
        trimmed.pop()
    return trimmed


def _detect_encoding(filepath: Path, data: bytes | None = None) -> str:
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
