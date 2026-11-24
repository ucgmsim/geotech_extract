"""Tests for when two borehole records with the same SPT readings are one borehole."""

import csv
import sqlite3
from pathlib import Path

from geotech_extract.config import load_defaults
from geotech_extract.dedup.data_types import CPT_TABLE_CONFIG, SPT_TABLE_CONFIG
from geotech_extract.dedup.pass1_hash import generate_hash_merge_plan
from geotech_extract.dedup.run import deduplicate
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import (
    add_bh_record,
    add_cpt_record,
    add_cpt_report,
    add_spt_report,
    write_source_db,
)

_SETTINGS = dedup_parameters(load_defaults()["parameters"])
_RULES = _SETTINGS["hash_pass"]["same_borehole"]
_READINGS = [(1.5, 29, None, None), (3.5, 45, None, None), (5.0, 50, None, None)]
# About 5 m and about 2.2 km north of latitude -43.0.
_NEARBY, _FAR = -42.99995, -42.98


def _plan(conn: sqlite3.Connection) -> tuple[list[tuple[int, int]], list[dict]]:
    """Return the merges planned for boreholes and the identical pairs left alone."""
    apply_dedup_schema(conn)
    not_merged: list[dict] = []
    plan = generate_hash_merge_plan(conn, SPT_TABLE_CONFIG, _RULES, not_merged)
    merges = sorted((entry.canonical_nzgd_id, entry.merged_nzgd_id) for entry in plan)
    return merges, not_merged


def test_the_same_borehole_filed_twice_is_merged(fresh_db: sqlite3.Connection) -> None:
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="BH04")
    add_bh_record(fresh_db, 2, lat=_NEARBY, investigation_name="53029.011_BH04")
    add_spt_report(fresh_db, 100, 1, _READINGS)
    add_spt_report(fresh_db, 200, 2, _READINGS)

    merges, not_merged = _plan(fresh_db)

    assert len(merges) == 1
    assert not_merged == []


def test_boreholes_with_the_same_readings_far_apart_are_not_merged(
    fresh_db: sqlite3.Connection,
) -> None:
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="BH04")
    add_bh_record(fresh_db, 2, lat=_FAR, investigation_name="BH04")
    add_spt_report(fresh_db, 100, 1, _READINGS)
    add_spt_report(fresh_db, 200, 2, _READINGS)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    (row,) = not_merged
    assert (row["nzgd_id_a"], row["nzgd_id_b"]) == (1, 2)
    assert (row["report_id_a"], row["report_id_b"]) == (100, 200)
    assert row["reason"] == "farther apart than 1000 m"
    assert 2100 < row["distance_m"] < 2300
    assert row["n_readings"] == 3


def test_boreholes_with_the_same_readings_and_different_names_are_not_merged(
    fresh_db: sqlite3.Connection,
) -> None:
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="10464-BH-04")
    add_bh_record(fresh_db, 2, lat=_NEARBY, investigation_name="10464-BH-05")
    add_spt_report(fresh_db, 100, 1, _READINGS)
    add_spt_report(fresh_db, 200, 2, _READINGS)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    (row,) = not_merged
    assert row["reason"] == "the investigation names are of different boreholes"
    assert row["investigation_name_a"] == "10464-BH-04"
    assert row["investigation_name_b"] == "10464-BH-05"


def test_boreholes_that_share_a_single_reading_are_not_merged(
    fresh_db: sqlite3.Connection,
) -> None:
    add_bh_record(fresh_db, 1, lat=-43.0)
    add_bh_record(fresh_db, 2, lat=_NEARBY)
    add_spt_report(fresh_db, 100, 1, [(14.0, 50, None, None)])
    add_spt_report(fresh_db, 200, 2, [(14.0, 50, None, None)])

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    assert [row["reason"] for row in not_merged] == ["fewer than 2 readings"]


def test_depths_without_any_blow_count_are_not_readings(
    fresh_db: sqlite3.Connection,
) -> None:
    only_depths = [(1.5, None, None, None), (3.0, None, None, None)]
    add_bh_record(fresh_db, 1, lat=-43.0)
    add_bh_record(fresh_db, 2, lat=_NEARBY)
    add_spt_report(fresh_db, 100, 1, only_depths)
    add_spt_report(fresh_db, 200, 2, only_depths)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    (row,) = not_merged
    assert row["reason"] == "fewer than 2 readings"
    assert row["n_readings"] == 0


def test_a_group_is_left_alone_if_two_of_its_boreholes_must_not_be_merged(
    fresh_db: sqlite3.Connection,
) -> None:
    # Record 2 could be either of the others, which are different boreholes.
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="BH01")
    add_bh_record(fresh_db, 2, lat=-43.0)
    add_bh_record(fresh_db, 3, lat=-43.0, investigation_name="BH02")
    for spt_id, record in ((100, 1), (200, 2), (300, 3)):
        add_spt_report(fresh_db, spt_id, record, _READINGS)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    reasons = {
        (row["nzgd_id_a"], row["nzgd_id_b"]): row["reason"] for row in not_merged
    }
    assert reasons == {
        (1, 3): "the investigation names are of different boreholes",
        (1, 2): "in a group with boreholes that are not merged",
        (2, 3): "in a group with boreholes that are not merged",
    }


def test_cpt_records_with_the_same_trace_are_merged_whatever_the_distance(
    fresh_db: sqlite3.Connection,
) -> None:
    trace = [(0.1, 1.0, 0.010, 0.05), (0.2, 1.1, 0.011, 0.06), (0.3, 1.2, 0.012, 0.07)]
    add_cpt_record(fresh_db, 1, lat=-43.0, investigation_name="CPT01")
    add_cpt_record(fresh_db, 2, lat=_FAR, investigation_name="CPT02")
    add_cpt_report(fresh_db, 10, 1, trace)
    add_cpt_report(fresh_db, 20, 2, trace)
    apply_dedup_schema(fresh_db)

    plan = generate_hash_merge_plan(fresh_db, CPT_TABLE_CONFIG)

    assert len(plan) == 1


def test_a_run_lists_the_identical_boreholes_it_did_not_merge(tmp_path: Path) -> None:
    source, target = tmp_path / "source.db", tmp_path / "deduped.db"
    write_source_db(source)
    conn = sqlite3.connect(source)
    add_bh_record(conn, 8, lat=-45.0, investigation_name="BH04")
    add_bh_record(conn, 9, lat=-45.0, investigation_name="BH05")
    add_spt_report(conn, 800, 8, _READINGS)
    add_spt_report(conn, 900, 9, _READINGS)
    conn.commit()
    conn.close()

    deduplicate(source, target, tmp_path, _SETTINGS)

    with (tmp_path / "identical_boreholes_not_merged.csv").open() as file:
        rows = list(csv.DictReader(file))
    assert [(row["nzgd_id_a"], row["nzgd_id_b"], row["reason"]) for row in rows] == [
        ("8", "9", "the investigation names are of different boreholes")
    ]
    deduped = sqlite3.connect(target)
    merged = deduped.execute(
        "SELECT nzgd_id FROM nzgdrecord WHERE merged_into_nzgd_id IS NOT NULL "
        "AND type_id = 2"
    ).fetchall()
    deduped.close()
    # Boreholes 4 and 5 of the source are one borehole; 8 and 9 are not.
    assert len(merged) == 1
    assert merged[0][0] in (4, 5)


def test_a_database_without_reports_has_nothing_to_merge(
    fresh_db: sqlite3.Connection,
) -> None:
    add_bh_record(fresh_db, 1)

    assert _plan(fresh_db) == ([], [])


def test_a_one_reading_report_does_not_keep_duplicates_of_a_long_log_apart(
    fresh_db: sqlite3.Connection,
) -> None:
    # The same borehole filed twice, each time with its log (three readings)
    # and a second report that holds one reading.
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="BH04")
    add_bh_record(fresh_db, 2, lat=_NEARBY, investigation_name="BH04")
    for spt_id, record in ((100, 1), (200, 2)):
        add_spt_report(fresh_db, spt_id, record, _READINGS)
        add_spt_report(fresh_db, spt_id + 1, record, [(14.0, 50, None, None)])

    merges, not_merged = _plan(fresh_db)

    assert len(merges) == 1
    assert not_merged == []


def test_boreholes_that_must_stay_apart_are_not_merged_through_a_third(
    fresh_db: sqlite3.Connection,
) -> None:
    # Record 2 shares one log with BH04 and another with BH05, which share
    # none with each other.
    other_readings = [(2.0, 7, None, None), (4.0, 9, None, None), (6.0, 30, None, None)]
    add_bh_record(fresh_db, 1, lat=-43.0, investigation_name="BH04")
    add_bh_record(fresh_db, 2, lat=-43.0)
    add_bh_record(fresh_db, 3, lat=-43.0, investigation_name="BH05")
    add_spt_report(fresh_db, 100, 1, _READINGS)
    add_spt_report(fresh_db, 200, 2, _READINGS)
    add_spt_report(fresh_db, 201, 2, other_readings)
    add_spt_report(fresh_db, 300, 3, other_readings)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    assert {
        (row["nzgd_id_a"], row["nzgd_id_b"]): row["reason"] for row in not_merged
    } == {
        (1, 2): "in a group with boreholes that are not merged",
        (2, 3): "in a group with boreholes that are not merged",
    }


def test_a_reported_result_without_a_blow_count_is_not_a_reading(
    fresh_db: sqlite3.Connection,
) -> None:
    refusals = [(1.5, None, None, "N=R"), (3.0, None, None, "N=R")]
    add_bh_record(fresh_db, 1, lat=-43.0)
    add_bh_record(fresh_db, 2, lat=_NEARBY)
    add_spt_report(fresh_db, 100, 1, refusals)
    add_spt_report(fresh_db, 200, 2, refusals)

    merges, not_merged = _plan(fresh_db)

    assert merges == []
    assert [row["n_readings"] for row in not_merged] == [0]


def test_the_near_identical_pass_does_not_merge_boreholes_named_apart(
    tmp_path: Path,
) -> None:
    # Two boreholes of one job, 5 m apart, with the same readings: the exact
    # pass leaves them, and the pass for nearly identical records must too,
    # although their names are alike.
    source, target = tmp_path / "source.db", tmp_path / "deduped.db"
    write_source_db(source)
    conn = sqlite3.connect(source)
    add_bh_record(conn, 8, lat=-45.0, investigation_name="10465-BH-01")
    add_bh_record(conn, 9, lat=-44.99995, investigation_name="10465-BH-02")
    add_spt_report(conn, 800, 8, _READINGS)
    add_spt_report(conn, 900, 9, _READINGS)
    conn.commit()
    conn.close()

    deduplicate(source, target, tmp_path, _SETTINGS)

    deduped = sqlite3.connect(target)
    merged = deduped.execute(
        "SELECT nzgd_id FROM nzgdrecord WHERE merged_into_nzgd_id IS NOT NULL "
        "AND nzgd_id IN (8, 9)"
    ).fetchall()
    deduped.close()
    assert merged == []


def test_a_database_built_before_the_end_date_column_is_still_deduplicated(
    tmp_path: Path,
) -> None:
    source, target = tmp_path / "source.db", tmp_path / "deduped.db"
    write_source_db(source)
    conn = sqlite3.connect(source)
    conn.execute("ALTER TABLE nzgdrecord DROP COLUMN investigation_end_date")
    conn.commit()
    conn.close()

    deduplicate(source, target, tmp_path, _SETTINGS)

    deduped = sqlite3.connect(target)
    assert deduped.execute("SELECT COUNT(*) FROM dedup_audit").fetchone()[0] > 0
    deduped.close()
