import pytest

from geotech_extract.sync.times import UTC_FORMAT, utc_seconds, utc_text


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
