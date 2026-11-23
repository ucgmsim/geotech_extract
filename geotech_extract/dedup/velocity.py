"""Keep the velocity profiles of the deduplicated database consistent.

The CPT passes merge records that hold the same sounding and leave the
merged record as a tombstone. A velocity profile belongs to its record, so
it has to follow: it moves to the surviving record, unless that record
already has the same profile. The same profile found twice in one record's
files is kept once.
"""

import sqlite3
from typing import Any

REPORT_COLUMNS = (
    "velocity_id",
    "nzgd_id",
    "wave_type",
    "source_file",
    "source_sheet",
    "action",
    "kept_velocity_id",
    "new_nzgd_id",
)
"""The columns of the report of moved and removed profiles, in order."""

REPORT_FILE_NAME = "velocity_profile_report.csv"
"""The name of that report in the folder of deduplication reports."""


def has_velocity_tables(conn: sqlite3.Connection) -> bool:
    """Say whether a database has the velocity profile tables.

    Parameters
    ----------
    conn : sqlite3.Connection
        The database.

    Returns
    -------
    bool
        False for a database built before velocity profiles were extracted.
    """
    found = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
        "AND name IN ('velocityprofile', 'velocitymeasurements')"
    ).fetchone()[0]
    return found == 2


def record_has_velocity_profile(conn: sqlite3.Connection, nzgd_id: int) -> bool:
    """Say whether a record has a velocity profile.

    Parameters
    ----------
    conn : sqlite3.Connection
        The database.
    nzgd_id : int
        The record.

    Returns
    -------
    bool
        True if the database has velocity tables and a profile of the
        record.
    """
    if not has_velocity_tables(conn):
        return False
    query = "SELECT 1 FROM velocityprofile WHERE nzgd_id = ? LIMIT 1"
    return conn.execute(query, (nzgd_id,)).fetchone() is not None


def consolidate_velocity_profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Move the profiles of merged records and remove repeated profiles.

    Two profiles are the same when they have the same wave, the same kind
    of depth and the same readings in the same order. Of the same profiles
    of one surviving record, one that was the record's own all along is
    kept before one that came from a merged record, and then the one with
    the lowest ``velocity_id``.

    Parameters
    ----------
    conn : sqlite3.Connection
        The deduplicated database, after its merge passes. Changed in place
        and committed.

    Returns
    -------
    list[dict[str, Any]]
        One row, with the keys of ``REPORT_COLUMNS``, for each profile that
        was moved or removed, in the order of ``velocity_id``. ``nzgd_id``
        is the record the profile was extracted for. The action is
        ``moved to merged record``, ``duplicate of merged record's profile``
        or ``duplicate within record``. Empty for a database without
        velocity tables.
    """
    if not has_velocity_tables(conn):
        return []
    merged_into = dict(
        conn.execute(
            "SELECT nzgd_id, merged_into_nzgd_id FROM nzgdrecord "
            "WHERE merged_into_nzgd_id IS NOT NULL"
        )
    )

    def surviving(nzgd_id: int) -> int:
        seen: set[int] = set()
        while nzgd_id in merged_into and nzgd_id not in seen:
            seen.add(nzgd_id)
            nzgd_id = merged_into[nzgd_id]
        return nzgd_id

    readings: dict[int, list[tuple]] = {}
    for velocity_id, *values in conn.execute(
        "SELECT velocity_id, top_depth_m, bottom_depth_m, depth_m, velocity_m_per_s, "
        "lower_bound_m_per_s, upper_bound_m_per_s FROM velocitymeasurements "
        "ORDER BY measurement_id"
    ):
        readings.setdefault(velocity_id, []).append(tuple(values))

    same: dict[tuple, list[dict[str, Any]]] = {}
    for velocity_id, nzgd_id, wave_type, depth_kind, file, sheet in conn.execute(
        "SELECT velocity_id, nzgd_id, wave_type, depth_kind, source_file, "
        "source_sheet FROM velocityprofile ORDER BY velocity_id"
    ):
        owner = surviving(nzgd_id)
        content = (wave_type, depth_kind, tuple(readings.get(velocity_id, ())))
        same.setdefault((owner, content), []).append(
            {
                "velocity_id": velocity_id,
                "nzgd_id": nzgd_id,
                "wave_type": wave_type,
                "source_file": file,
                "source_sheet": sheet,
                "moved": owner != nzgd_id,
                "owner": owner,
            }
        )

    actions = []
    for profiles in same.values():
        kept, *repeats = sorted(
            profiles, key=lambda profile: (profile["moved"], profile["velocity_id"])
        )
        if kept["moved"]:
            conn.execute(
                "UPDATE velocityprofile SET nzgd_id = ? WHERE velocity_id = ?",
                (kept["owner"], kept["velocity_id"]),
            )
            actions.append((kept, "moved to merged record", None, kept["owner"]))
        for repeat in repeats:
            for table in ("velocitymeasurements", "velocityprofile"):
                conn.execute(
                    f"DELETE FROM {table} WHERE velocity_id = ?",
                    (repeat["velocity_id"],),
                )
            within_one_record = not repeat["moved"] and not kept["moved"]
            actions.append(
                (
                    repeat,
                    "duplicate within record"
                    if within_one_record
                    else "duplicate of merged record's profile",
                    kept["velocity_id"],
                    None if within_one_record else repeat["owner"],
                )
            )
    conn.commit()
    return [
        {
            **{key: profile[key] for key in REPORT_COLUMNS[:5]},
            "action": action,
            "kept_velocity_id": kept_velocity_id,
            "new_nzgd_id": new_nzgd_id,
        }
        for profile, action, kept_velocity_id, new_nzgd_id in sorted(
            actions, key=lambda entry: entry[0]["velocity_id"]
        )
    ]
