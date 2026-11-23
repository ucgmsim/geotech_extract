"""Tests for the date window of the pass that merges nearly identical records."""

import sqlite3

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.dedup.data_types import CPT_TABLE_CONFIG
from geotech_extract.dedup.pass2_fuzzy import generate_fuzzy_merge_plan
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import add_cpt_record, add_cpt_report

_THRESHOLDS = dedup_parameters(load_defaults()["parameters"])["fuzzy_pass"]
_DEPTHS = [0.1, 0.2, 0.3, 0.4]
_TRACE = [(d, 1.0 + 0.1 * d, 0.01 + 0.001 * d, 0.0) for d in _DEPTHS]
_NEARLY_THE_SAME = [(d, 1.001 + 0.1 * d, 0.0101 + 0.001 * d, 0.0) for d in _DEPTHS]


def _merges(
    conn: sqlite3.Connection,
    ended: tuple[str | None, str | None],
    uploaded: tuple[str | None, str | None] = (None, None),
) -> int:
    """Count the merges planned for two nearly identical soundings at one place."""
    add_cpt_record(conn, 1, -41.0, 174.0, "Site A CPT1", uploaded[0], ended[0])
    add_cpt_record(conn, 2, -41.0, 174.0001, "Site A CPT1", uploaded[1], ended[1])
    add_cpt_report(conn, 10, 1, _TRACE)
    add_cpt_report(conn, 20, 2, _NEARLY_THE_SAME)
    apply_dedup_schema(conn)
    return len(generate_fuzzy_merge_plan(conn, CPT_TABLE_CONFIG, _THRESHOLDS))


def test_soundings_that_ended_months_apart_are_not_merged(
    fresh_db: sqlite3.Connection,
) -> None:
    # Uploaded on one day, but made 200 days apart: a sounding repeated at
    # the same place, not a duplicate.
    uploaded = ("2015-06-01T12:00:00.0000000Z", "2015-06-01T12:00:00.0000000Z")

    assert _merges(fresh_db, ("2014-01-10", "2014-07-29"), uploaded) == 0


def test_a_sounding_uploaded_again_much_later_is_still_a_duplicate(
    fresh_db: sqlite3.Connection,
) -> None:
    # The window is on the date of the investigation, not of the upload.
    uploaded = ("2014-02-01", "2019-08-20")

    assert _merges(fresh_db, ("2014-01-10", "2014-01-12"), uploaded) == 1


@pytest.mark.parametrize(
    "ended",
    [
        (None, "2014-01-10"),
        ("0001-01-01", "2014-01-10"),
        ("not a date", "2014-01-10"),
        (None, None),
    ],
)
def test_a_missing_or_placeholder_end_date_says_nothing(
    fresh_db: sqlite3.Connection, ended: tuple[str | None, str | None]
) -> None:
    assert _merges(fresh_db, ended) == 1


def test_an_end_date_with_a_time_of_day_is_read(fresh_db: sqlite3.Connection) -> None:
    ended = ("2014-01-10T12:00:00+13:00", "2014-07-29T12:00:00+12:00")

    assert _merges(fresh_db, ended) == 0
