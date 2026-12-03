import ast
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from geotech_extract import times
from geotech_extract.times import (
    UTC_FORMAT,
    utc_of,
    utc_of_listed,
    utc_seconds,
    utc_text,
)


def test_a_time_is_written_in_utc_and_read_back() -> None:
    assert UTC_FORMAT == "%Y-%m-%dT%H:%M:%SZ"
    assert utc_text(1_764_000_000.75) == "2025-11-24T16:00:00Z"
    assert utc_seconds("2025-11-24T16:00:00Z") == 1_764_000_000.0
    assert utc_text(utc_seconds("2026-12-01T10:20:30Z")) == "2026-12-01T10:20:30Z"


@pytest.mark.parametrize(
    "text", ["2026-12-01 10:20:30Z", "2026-12-01T10:20:30", "2026-12-01T10:20:30+00:00"]
)
def test_a_time_not_written_so_is_refused(text: str) -> None:
    with pytest.raises(ValueError):
        utc_seconds(text)


@pytest.mark.parametrize(
    ("listed", "written"),
    [
        ("2011-06-01T12:00:00.123+12:00", "2011-06-01T00:00:00Z"),
        ("2024-10-19T17:56:31.1234567Z", "2024-10-19T17:56:31Z"),
        ("2024-10-19T17:56:31.9Z", "2024-10-19T17:56:31Z"),
        ("2024-10-19T17:56:31Z", "2024-10-19T17:56:31Z"),
        ("2024-12-31T23:30:00-01:00", "2025-01-01T00:30:00Z"),
        ("2024-10-19T17:56:31.123456+00:00", "2024-10-19T17:56:31Z"),
    ],
)
def test_a_listed_time_with_an_offset_is_written_in_utc_to_the_second(
    listed: str, written: str
) -> None:
    assert utc_of_listed(listed) == written


@pytest.mark.parametrize(
    ("listed", "written"),
    [
        # What a .NET service gives for a date never set.
        ("0001-01-01T00:00:00Z", "0001-01-01T00:00:00Z"),
        ("0001-01-01T00:00:00.0000000+00:00", "0001-01-01T00:00:00Z"),
        ("0042-06-01T12:00:00-01:00", "0042-06-01T13:00:00Z"),
        ("0999-12-31T23:59:59.9Z", "0999-12-31T23:59:59Z"),
    ],
)
def test_a_listed_time_before_the_year_1000_keeps_four_digits_of_its_year(
    listed: str, written: str
) -> None:
    assert utc_of_listed(listed) == written
    # The store's check of a time in UTC: four digits of the year.
    assert re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", written
    )
    assert utc_seconds(written) < utc_seconds("1000-01-01T00:00:00Z")


@pytest.mark.parametrize(
    ("when", "written"),
    [
        (datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00Z"),
        (datetime(42, 6, 1, 13, 0, 0, 500_000, tzinfo=UTC), "0042-06-01T13:00:00Z"),
        (datetime(999, 12, 31, 23, 59, 59, tzinfo=UTC), "0999-12-31T23:59:59Z"),
    ],
)
def test_a_time_before_the_year_1000_is_written_with_four_digits_of_its_year(
    when: datetime, written: str
) -> None:
    assert utc_text(when.timestamp()) == written
    assert utc_seconds(written) == when.replace(microsecond=0).timestamp()


@pytest.mark.parametrize(
    "listed",
    [
        None,
        "",
        "2020-01-03T04:05:06.789",
        "2020-01-03",
        "yesterday",
        "2020-13-03T04:05Z",
    ],
)
def test_a_listed_time_empty_without_an_offset_or_not_a_time_gives_none(
    listed: str | None,
) -> None:
    assert utc_of_listed(listed) is None


@pytest.mark.parametrize(
    ("when", "written"),
    [
        # The fraction of the second is dropped, not rounded.
        (datetime(2026, 12, 4, 1, 2, 3, 999_999, tzinfo=UTC), "2026-12-04T01:02:03Z"),
        # The year 1 keeps four digits, where strftime would write "1".
        (datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00Z"),
        # Another zone is written in UTC.
        (
            datetime(2026, 12, 4, 9, 30, tzinfo=timezone(timedelta(hours=13))),
            "2026-12-03T20:30:00Z",
        ),
        (
            datetime(2026, 12, 31, 23, 0, tzinfo=timezone(timedelta(hours=-2))),
            "2027-01-01T01:00:00Z",
        ),
    ],
)
def test_a_moment_is_written_in_utc(when: datetime, written: str) -> None:
    assert utc_of(when) == written


@pytest.mark.parametrize(
    "when",
    [
        datetime(2026, 12, 4, 1, 2, 3, 456_789, tzinfo=UTC),
        datetime(1000, 1, 1, tzinfo=UTC),
        datetime(9999, 12, 31, 23, 59, 59, 999_999, tzinfo=UTC),
        datetime(2026, 6, 1, 12, tzinfo=timezone(timedelta(hours=12, minutes=45))),
    ],
)
def test_from_the_year_1000_a_moment_is_written_as_strftime_writes_it(
    when: datetime,
) -> None:
    assert utc_of(when) == when.astimezone(UTC).strftime(UTC_FORMAT)


def test_the_module_reads_no_clock() -> None:
    """The sync's rows (tests/sync/test_rows.py) import it as a module without one."""
    tree = ast.parse(Path(times.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert imported == {"datetime"}
    assert not called & {"now", "utcnow", "today", "time", "monotonic"}
