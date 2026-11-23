"""Velocity profiles in the deduplicated database."""

import csv
import sqlite3
from pathlib import Path

from geotech_extract.config import load_defaults
from geotech_extract.dedup import velocity
from geotech_extract.dedup.run import deduplicate
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import _make_fresh_db, add_cpt_record, add_cpt_report

_SETTINGS = dedup_parameters(load_defaults()["parameters"])
_VELOCITY_TABLES = """
CREATE TABLE velocityprofile (
    velocity_id INTEGER NOT NULL PRIMARY KEY,
    nzgd_id INTEGER NOT NULL REFERENCES nzgdrecord (nzgd_id),
    wave_type TEXT NOT NULL,
    depth_kind TEXT NOT NULL,
    sounding_match TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_sheet TEXT,
    source_column TEXT NOT NULL
);
CREATE TABLE velocitymeasurements (
    measurement_id INTEGER NOT NULL PRIMARY KEY,
    velocity_id INTEGER NOT NULL REFERENCES velocityprofile (velocity_id),
    top_depth_m REAL,
    bottom_depth_m REAL,
    depth_m REAL,
    velocity_m_per_s REAL NOT NULL,
    lower_bound_m_per_s REAL,
    upper_bound_m_per_s REAL
);
"""
READINGS = ((1.0, 150.0), (1.5, 180.0), (2.0, 210.0))
OTHER_READINGS = ((1.0, 150.0), (1.5, 180.0), (2.0, 215.0))
GOOD_TRACE = [(0.1, 1.0, 0.010, 0.05), (0.2, 1.1, 0.011, 0.06), (0.3, 1.2, 0.012, 0.07)]
# A trace whose cone resistance never changes: the quality filter discards it.
CONSTANT_TRACE = [
    (0.1, 2.0, 0.010, 0.05),
    (0.2, 2.0, 0.011, 0.06),
    (0.3, 2.0, 0.012, 0.07),
]


def database(path: Path, records: tuple[int, ...]) -> sqlite3.Connection:
    """Make a database of CPT records with empty velocity tables."""
    conn = _make_fresh_db(path)
    conn.executescript(_VELOCITY_TABLES)
    conn.execute("ALTER TABLE nzgdrecord ADD COLUMN merged_into_nzgd_id INTEGER")
    for nzgd_id in records:
        add_cpt_record(conn, nzgd_id=nzgd_id)
    return conn


def add_profile(
    conn: sqlite3.Connection,
    velocity_id: int,
    nzgd_id: int,
    readings: tuple[tuple[float, float], ...] = READINGS,
    wave_type: str = "S",
    source_file: str = "SCPT_Raw01.xlsx",
) -> None:
    conn.execute(
        "INSERT INTO velocityprofile VALUES (?, ?, ?, 'point', 'only', ?, 'Seismic', "
        "'Vs (m/s)')",
        (velocity_id, nzgd_id, wave_type, source_file),
    )
    conn.executemany(
        "INSERT INTO velocitymeasurements (velocity_id, depth_m, velocity_m_per_s) "
        "VALUES (?, ?, ?)",
        [(velocity_id, depth, value) for depth, value in readings],
    )


def profiles(conn: sqlite3.Connection) -> list[tuple[int, int]]:
    return conn.execute(
        "SELECT velocity_id, nzgd_id FROM velocityprofile ORDER BY velocity_id"
    ).fetchall()


def measured(conn: sqlite3.Connection) -> list[int]:
    query = "SELECT DISTINCT velocity_id FROM velocitymeasurements ORDER BY 1"
    return [row[0] for row in conn.execute(query)]


def test_the_same_profile_twice_in_a_record_is_kept_once(tmp_path: Path) -> None:
    conn = database(tmp_path / "db", (1,))
    add_profile(conn, 1, 1, source_file="SCPT_1_Raw01.xls")
    add_profile(conn, 2, 1, source_file="SCPT_1_Raw02.csv")
    add_profile(conn, 3, 1, OTHER_READINGS)
    add_profile(conn, 4, 1, tuple((d, 10 * v) for d, v in READINGS), wave_type="P")
    add_profile(conn, 5, 1, tuple((d, 10 * v) for d, v in READINGS), wave_type="P")

    actions = velocity.consolidate_velocity_profiles(conn)

    assert profiles(conn) == [(1, 1), (3, 1), (4, 1)]
    assert measured(conn) == [1, 3, 4]
    assert actions == [
        {
            "velocity_id": 2,
            "nzgd_id": 1,
            "wave_type": "S",
            "source_file": "SCPT_1_Raw02.csv",
            "source_sheet": "Seismic",
            "action": "duplicate within record",
            "kept_velocity_id": 1,
            "new_nzgd_id": None,
        },
        {
            "velocity_id": 5,
            "nzgd_id": 1,
            "wave_type": "P",
            "source_file": "SCPT_Raw01.xlsx",
            "source_sheet": "Seismic",
            "action": "duplicate within record",
            "kept_velocity_id": 4,
            "new_nzgd_id": None,
        },
    ]


def test_a_merged_records_profiles_follow_it_to_the_surviving_record(
    tmp_path: Path,
) -> None:
    conn = database(tmp_path / "db", (1, 2, 3, 4))
    # Record 2 was merged into 1, record 3 into 2, and record 4 stands alone.
    conn.execute("UPDATE nzgdrecord SET merged_into_nzgd_id = 1 WHERE nzgd_id = 2")
    conn.execute("UPDATE nzgdrecord SET merged_into_nzgd_id = 2 WHERE nzgd_id = 3")
    add_profile(conn, 1, 2)  # the same as the surviving record's own
    add_profile(conn, 2, 1)
    add_profile(conn, 3, 2, OTHER_READINGS)
    add_profile(conn, 4, 3, tuple((d, 10 * v) for d, v in READINGS), wave_type="P")
    add_profile(conn, 5, 4)

    actions = velocity.consolidate_velocity_profiles(conn)

    assert profiles(conn) == [(2, 1), (3, 1), (4, 1), (5, 4)]
    assert measured(conn) == [2, 3, 4, 5]
    assert [
        (
            a["velocity_id"],
            a["nzgd_id"],
            a["action"],
            a["kept_velocity_id"],
            a["new_nzgd_id"],
        )
        for a in actions
    ] == [
        (1, 2, "duplicate of merged record's profile", 2, 1),
        (3, 2, "moved to merged record", None, 1),
        (4, 3, "moved to merged record", None, 1),
    ]


def test_two_merged_records_with_the_same_profile_leave_one(tmp_path: Path) -> None:
    conn = database(tmp_path / "db", (1, 2, 3))
    conn.execute("UPDATE nzgdrecord SET merged_into_nzgd_id = 1 WHERE nzgd_id > 1")
    add_profile(conn, 1, 2)
    add_profile(conn, 2, 3)

    actions = velocity.consolidate_velocity_profiles(conn)

    assert profiles(conn) == [(1, 1)]
    assert [
        (a["velocity_id"], a["action"], a["kept_velocity_id"]) for a in actions
    ] == [
        (1, "moved to merged record", None),
        (2, "duplicate of merged record's profile", 1),
    ]


def test_a_database_without_velocity_tables_is_left_alone(tmp_path: Path) -> None:
    conn = _make_fresh_db(tmp_path / "db")

    assert velocity.consolidate_velocity_profiles(conn) == []


def run_dedup(tmp_path: Path, source: sqlite3.Connection) -> sqlite3.Connection:
    source.commit()
    source.close()
    (tmp_path / "reports").mkdir()
    deduplicate(
        tmp_path / "source.db",
        tmp_path / "deduped.db",
        tmp_path / "reports",
        _SETTINGS,
        skip_spt=True,
    )
    return sqlite3.connect(tmp_path / "deduped.db")


def test_a_dedup_run_moves_and_reports_the_profiles_of_merged_records(
    tmp_path: Path,
) -> None:
    source = database(tmp_path / "source.db", (1, 2))
    source.execute("ALTER TABLE nzgdrecord DROP COLUMN merged_into_nzgd_id")
    # Two records hold the same CPT trace and the same velocity profile.
    add_cpt_report(source, 10, 1, GOOD_TRACE)
    add_cpt_report(source, 20, 2, GOOD_TRACE)
    add_profile(source, 1, 1)
    add_profile(source, 2, 2)
    add_profile(source, 3, 2, OTHER_READINGS)

    out = run_dedup(tmp_path, source)

    merged = out.execute(
        "SELECT nzgd_id, merged_into_nzgd_id FROM nzgdrecord"
    ).fetchall()
    assert sorted(merged) == [(1, None), (2, 1)]
    assert profiles(out) == [(1, 1), (3, 1)]
    with (tmp_path / "reports" / "velocity_profile_report.csv").open() as handle:
        report = list(csv.DictReader(handle))
    assert [
        (row["velocity_id"], row["action"], row["new_nzgd_id"]) for row in report
    ] == [
        ("2", "duplicate of merged record's profile", "1"),
        ("3", "moved to merged record", "1"),
    ]
    assert list(report[0]) == list(velocity.REPORT_COLUMNS)
    assert not (tmp_path / "reports" / "dedup_failures.csv").exists()


def test_a_record_left_with_only_a_velocity_profile_is_not_deleted(
    tmp_path: Path,
) -> None:
    source = database(tmp_path / "source.db", (1, 2, 3))
    source.execute("ALTER TABLE nzgdrecord DROP COLUMN merged_into_nzgd_id")
    add_cpt_report(source, 10, 1, GOOD_TRACE)
    # The only CPT report of records 2 and 3 fails the quality filter, and
    # record 2 has a velocity profile.
    add_cpt_report(source, 20, 2, CONSTANT_TRACE)
    add_cpt_report(source, 30, 3, CONSTANT_TRACE)
    add_profile(source, 1, 2)

    out = run_dedup(tmp_path, source)

    records = [
        row[0] for row in out.execute("SELECT nzgd_id FROM nzgdrecord ORDER BY 1")
    ]
    assert records == [1, 2]
    assert profiles(out) == [(1, 2)]
    assert [row[0] for row in out.execute("SELECT cpt_id FROM cptreport")] == [10]
    assert not list((tmp_path / "reports").glob("*failures*"))
    report = (tmp_path / "reports" / "velocity_profile_report.csv").read_text()
    assert report.splitlines() == [",".join(velocity.REPORT_COLUMNS)]
