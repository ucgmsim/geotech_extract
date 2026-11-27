"""Load the velocity profiles of the velocity stage into a database of the new shape."""

import hashlib
import sqlite3
from collections.abc import Collection
from pathlib import Path

import pandas as pd

from geotech_extract.db import shape
from geotech_extract.db.registry import Reading, Registry
from geotech_extract.db.soundings import RecordRefs
from geotech_extract.inputs import InputError, columns_of

_PROFILE_KEY = [
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "header_row",
    "location",
    "test",
]
"""What the stage tells one profile from another by: a column of a sheet has
a column number and a header row, the velocities of a test of an AGS file a
location and a test."""

_OF_A_SHEET = ["file_name", "sheet_name", "column_number", "header_row"]
"""What the registry knows a profile of a sheet by, within its record. An
earlier build gave its ids by exactly these, so they must stay as they are."""

_OF_AN_AGS_FILE = ["file_name", "sheet_name", "location", "test"]
"""What the registry knows a profile of an AGS file by, within its record:
the file, the group of readings, the location and the test."""

OF_A_PROFILE = (
    *_PROFILE_KEY,
    "header",
    "wave_type",
    "depth_kind",
    "readings",
    "decision",
    "sounding_match",
    "source_kind",
    "source_note",
)
"""The columns that are read of the report of velocity columns."""

_READING_COLUMNS = [
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
]


OF_A_READING = (*_PROFILE_KEY, *_READING_COLUMNS)
"""The columns that are read of the file of readings."""

_WHOLE_NUMBERS = ["nzgd_id", "column_number", "header_row"]
"""The columns of the key that hold whole numbers."""


def _with_whole_numbers(rows: pd.DataFrame) -> pd.DataFrame:
    """Write the whole numbers of the key of a profile in one way.

    Parameters
    ----------
    rows : pd.DataFrame
        The rows of a result file, as text.

    Returns
    -------
    pd.DataFrame
        The rows with the record's number, the column number and the
        header row as the text of a whole number (``7`` for ``7.0``), so
        that the two files of the stage meet, and the records, however a
        number was written. An empty cell stays empty: the report has a
        row for a file that could not be read, which has no column.
    """
    rows = rows.copy()
    for column in _WHOLE_NUMBERS:
        rows[column] = [
            str(int(float(number))) if number else "" for number in rows[column]
        ]
    return rows


def _as_text(path: Path, needed: Collection[str]) -> pd.DataFrame:
    """Read a result file with every cell as the text it holds.

    Parameters
    ----------
    path : Path
        A CSV file of the stage.
    needed : Collection[str]
        The columns that are read from it.

    Returns
    -------
    pd.DataFrame
        Its rows, every cell text and an empty cell empty text.

    Raises
    ------
    InputError
        If the file lacks a column that is read.
    """
    columns_of(path, needed, "velocity")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _number(text: str) -> float | None:
    """Give the text of a cell as a number.

    Parameters
    ----------
    text : str
        The cell.

    Returns
    -------
    float or None
        The number; None for an empty cell.
    """
    return float(text) if text else None


def load(
    connection: sqlite3.Connection,
    columns_path: Path,
    readings_path: Path,
    records: RecordRefs,
    registry: Registry,
    build_id: str,
) -> int:
    """Write the velocity profiles of the stage into a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records.
        The caller commits.
    columns_path : Path
        The stage's report of velocity columns. Each row whose decision is
        ``accepted`` is a profile.
    readings_path : Path
        The stage's file of the readings of the accepted profiles.
    records : RecordRefs
        The ``record_id`` of each record and what the registry knows it by.
    registry : Registry
        The registry that numbers the profiles. A profile of a sheet is
        known by its record, file, sheet, column number and header row; one
        of an AGS file by its record, file, group of readings, location and
        test.
    build_id : str
        The id of the build.

    Returns
    -------
    int
        The number of profiles written.

    Raises
    ------
    InputError
        If a file lacks a column that is read (an earlier version of the
        stage wrote it); if an accepted profile is of a record that has no
        row; or if the readings found for a profile are not as many as its
        report row counts, as when the two files are not from the same run.
    """
    report = _with_whole_numbers(_as_text(columns_path, OF_A_PROFILE))
    profiles = report[report["decision"] == "accepted"]
    unknown = sorted({int(n) for n in profiles["nzgd_id"]} - set(records))
    if unknown:
        raise InputError(
            f"velocity profiles exist for records that have no row: {unknown[:20]}"
        )
    readings = {
        key: rows
        for key, rows in _with_whole_numbers(
            _as_text(readings_path, OF_A_READING)
        ).groupby(_PROFILE_KEY, sort=False)
    }
    found, keyed = [], []
    for _, profile in profiles.iterrows():
        key = tuple(profile[name] for name in _PROFILE_KEY)
        measured = readings.get(key)
        count = 0 if measured is None else len(measured)
        if count != int(profile["readings"]):
            raise InputError(
                f"{profile['file_name']} of record {profile['nzgd_id']}: {count} "
                "readings were found for a profile that the report of velocity "
                f"columns gives {profile['readings']}"
            )
        rows = (
            [] if measured is None else measured[_READING_COLUMNS].to_numpy().tolist()
        )
        found.append((profile, rows))
        of_an_ags_file = profile["source_kind"] == shape.AGS_FILE
        keyed.append(
            Reading(
                "velocity_profile",
                records[int(profile["nzgd_id"])][1],
                tuple(
                    str(profile[name])
                    for name in (_OF_AN_AGS_FILE if of_an_ags_file else _OF_A_SHEET)
                ),
                hashlib.sha256(repr(rows).encode()).hexdigest(),
            )
        )
    ids = registry.number(keyed, build_id)
    for profile_id, (profile, rows) in zip(ids, found, strict=True):
        connection.execute(
            "INSERT INTO velocity_profile (velocity_profile_id, record_id, wave_type,"
            " depth_kind, sounding_match, source_file, source_sheet, source_column,"
            " source_location, source_kind, test_comment)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                profile_id,
                records[int(profile["nzgd_id"])][0],
                profile["wave_type"],
                profile["depth_kind"],
                profile["sounding_match"],
                profile["file_name"],
                profile["sheet_name"] or None,
                profile["header"],
                f"{profile['location']}, test {profile['test']}"
                if profile["source_kind"] == shape.AGS_FILE
                else None,
                profile["source_kind"],
                profile["source_note"] or None,
            ),
        )
        connection.executemany(
            "INSERT INTO velocity_reading (velocity_profile_id, reading_number,"
            " top_depth_m, bottom_depth_m, depth_m, velocity_m_per_s,"
            " lower_bound_m_per_s, upper_bound_m_per_s) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (profile_id, place, *(_number(cell) for cell in row))
                for place, row in enumerate(rows, start=1)
            ],
        )
    return len(found)
