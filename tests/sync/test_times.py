import pytest

from geotech_extract.sync.times import UTC_FORMAT, utc_of_listed, utc_seconds, utc_text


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
