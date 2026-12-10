"""Load the velocity profiles of the velocity stage into a database of the new shape.

Each column of velocities that the stage accepted (its ``decision`` is
``accepted``) is one profile: a row of ``velocity_profile``, with its
readings in ``velocity_reading`` in the order of the stage's file. A profile
of a sheet is known by its file, sheet, column number and header row; one
of an AGS file by its file, group of readings, location and test.

Where it sits in a run: ``gex build-db`` calls :func:`load` after the
boreholes (``assemble.build``). Before a database is begun,
``db/assemble.py`` refuses a file of the stage that lacks a column of
``OF_A_PROFILE`` or ``OF_A_READING`` (an earlier version of the stage wrote
it).

When you would change it: when the velocity stage writes a new column of a
profile or of a reading.

Be careful: an earlier build gave the ids of the profiles of a sheet by
``_OF_A_SHEET``, so those keys must stay as they are. A profile is carried
across a rename by a SHA-256 of its readings (docs/methods/the-ids.md,
rules 4 and 5). The tests of this file are in ``tests/db/test_records.py``;
one of them holds that a profile of a sheet keeps its key and the digest
of its readings.
"""

import hashlib
import sqlite3
from pathlib import Path

from geotech_extract.cells import number_of_text
from geotech_extract.db import schema, shape
from geotech_extract.db.records import RecordRefs
from geotech_extract.db.registry import Reading, Registry
from geotech_extract.inputs import InputError, read_as_text
from geotech_extract.result_files import ACCEPTED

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

_INSERT_PROFILE = schema.insert_sql("velocity_profile")
_INSERT_READING = schema.insert_sql("velocity_reading")

_WHOLE_NUMBERS = ["nzgd_id", "column_number", "header_row"]
"""The columns of the key that hold whole numbers."""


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
    report = read_as_text(columns_path, OF_A_PROFILE, "velocity", whole=_WHOLE_NUMBERS)
    profiles = report[report["decision"] == ACCEPTED]
    unknown = sorted({int(n) for n in profiles["nzgd_id"]} - set(records))
    if unknown:
        raise InputError(
            f"velocity profiles exist for records that have no row: {unknown[:20]}"
        )
    readings = {
        key: rows
        for key, rows in read_as_text(
            readings_path, OF_A_READING, "velocity", whole=_WHOLE_NUMBERS
        ).groupby(_PROFILE_KEY, sort=False)
    }
    found, keyed = [], []
    for profile in profiles.to_dict("records"):
        key = tuple(profile[name] for name in _PROFILE_KEY)
        measured = readings.get(key)
        count = 0 if measured is None else len(measured)
        if count != int(profile["readings"]):
            raise InputError(
                f"{profile['file_name']} of record {profile['nzgd_id']}: {count} "
                "readings were found for a profile that the report of velocity "
                f"columns gives {profile['readings']}. {columns_path.name} and "
                f"{readings_path.name} are not of one run: run `gex extract --only "
                "velocity` again."
            )
        rows = (
            [] if measured is None else measured[_READING_COLUMNS].to_numpy().tolist()
        )
        found.append((profile, rows))
        of_an_ags_file = profile["source_kind"] == shape.AGS_FILE
        keyed.append(
            Reading(
                shape.VELOCITY_PROFILE,
                records[int(profile["nzgd_id"])].known_by,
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
            _INSERT_PROFILE,
            (
                profile_id,
                records[int(profile["nzgd_id"])].record_id,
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
            _INSERT_READING,
            [
                (profile_id, place, *(number_of_text(cell) for cell in row))
                for place, row in enumerate(rows, start=1)
            ],
        )
    return len(found)
