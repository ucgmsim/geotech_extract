import logging

import pytest

from geotech_extract.sync.backoff import LONGEST_BACKOFF, MOST_FAILURES, FailureRow
from geotech_extract.sync.errors import FailuresInARow

_log = logging.getLogger("tests.sync.test_backoff")


def _row() -> tuple[FailureRow, list[float]]:
    slept: list[float] = []
    return FailureRow(slept.append, _log), slept


def test_a_failure_waits_two_to_the_failures_in_a_row_at_most_300_s() -> None:
    row, slept = _row()

    for _ in range(MOST_FAILURES - 1):
        row.failed(lambda failures: f"{failures}")
        row.wait("made up")

    assert slept == [2, 4, 8, 16, 32, 64, 128, 256, 300]
    assert LONGEST_BACKOFF == 300.0


def test_the_tenth_failure_in_a_row_stops_in_the_callers_words() -> None:
    row, slept = _row()
    for _ in range(MOST_FAILURES - 1):
        row.failed(lambda failures: f"{failures}")

    with pytest.raises(FailuresInARow) as raised:
        row.failed(lambda failures: f"made up; {failures} failures in a row")

    assert str(raised.value) == "made up; 10 failures in a row"
    assert slept == []


def test_an_answer_ends_the_row() -> None:
    row, slept = _row()
    for _ in range(3):
        row.failed(lambda failures: f"{failures}")
    row.end()

    row.failed(lambda failures: f"{failures}")
    row.wait("made up")

    assert row.failures == 1
    assert slept == [2]


def test_each_wait_is_said_in_the_callers_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    row, _ = _row()
    row.failed(lambda failures: f"{failures}")

    row.wait("GET made.up/path: 503")

    assert [(r.name, r.levelno, r.getMessage()) for r in caplog.records] == [
        (
            "tests.sync.test_backoff",
            logging.WARNING,
            "GET made.up/path: 503; asking again in 2 s (failure 1 in a row)",
        )
    ]
