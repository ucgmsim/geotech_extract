"""Tests for reading an SPT from its blows by increment."""

import pytest

from geotech_extract.borehole import increments
from geotech_extract.borehole.increments import Drive

_EMPTY = ""


def _six(*values: object) -> list[object]:
    """Pad the values of a test's increments to the six of an AGS file."""
    return [*values, *[_EMPTY] * (6 - len(values))]


@pytest.mark.parametrize(
    ("blows", "penetrations", "expected"),
    [
        # Six increments of 75 mm: two of seating, four of the main drive.
        (
            _six("2", "2", "3", "4", "4", "5"),
            _six(*["75"] * 6),
            Drive(16, 300.0, 16, increments.COMPLETE),
        ),
        # Six increments without their penetrations are 75 mm each.
        (
            _six("1", "1", "1", "1", "2", "1"),
            _six(),
            Drive(5, 300.0, 5, increments.COMPLETE),
        ),
        # Three increments of 150 mm: the seating, then the main drive in two.
        (
            _six("11", "5", "4"),
            _six("150", "150", "150"),
            Drive(9, 300.0, 9, increments.COMPLETE),
        ),
        # The main drive was stopped after three increments of four.
        (
            _six("11", "14", "15", "17", "20"),
            _six(*["75"] * 5),
            Drive(52, 225.0, None, increments.SHORT),
        ),
        # The last increment of the main drive went 40 mm.
        (
            _six("5", "9", "13", "15", "15", "7"),
            _six("75", "75", "75", "75", "75", "40"),
            Drive(50, 265.0, None, increments.SHORT),
        ),
        # Stopped in the seating drive, or at its end: there is no main drive.
        (
            _six("8", "50"),
            _six("75", "70"),
            Drive(None, None, None, increments.NO_MAIN_DRIVE),
        ),
        (_six("50"), _six("60"), Drive(None, None, None, increments.NO_MAIN_DRIVE)),
        (
            _six("23", "34"),
            _six("75", "75"),
            Drive(None, None, None, increments.NO_MAIN_DRIVE),
        ),
        (_six("31"), _six("150"), Drive(None, None, None, increments.NO_MAIN_DRIVE)),
    ],
)
def test_a_test_is_read_from_its_increments(
    blows: list[object], penetrations: list[object], expected: Drive
) -> None:
    assert increments.read_drive(blows, penetrations) == expected


@pytest.mark.parametrize(
    ("blows", "penetrations", "why"),
    [
        # Blows in the fifth and sixth increments only.
        (
            ["", "", "", "", "35", "25"],
            _six(),
            "increments are missing before the last",
        ),
        # Penetrations in the columns of the blows.
        (_six(*["75"] * 6), _six(), "blows and penetrations are in each other's place"),
        (
            _six(*["75"] * 6),
            _six("1", "1", "0", "1", "1", "2"),
            "blows and penetrations are in each other's place",
        ),
        # Fewer than six increments, and nothing says how far each went.
        (_six("7", "12", "15", "19", "16"), _six(), "penetrations are not given"),
        (_six("4", "2", "10"), _six(), "penetrations are not given"),
        (
            _six("7", "12", "15", "19"),
            _six("75", "75"),
            "penetrations are not given",
        ),
        # The first two increments do not make a seating drive of 150 mm.
        (
            _six("5", "8", "12", "14"),
            _six("75", "40", "75", "75"),
            "the increments do not make a seating drive of 150 mm",
        ),
        # More than 300 mm after the seating drive.
        (
            _six("5", "8", "12", "14", "16", "8"),
            _six("75", "75", "75", "75", "75", "200"),
            "the main drive is longer than 300 mm",
        ),
        (_six("5", "many"), _six("75", "75"), "a value is not a number"),
        (_six("5", "-3"), _six("75", "75"), "a value is not a number"),
    ],
)
def test_a_test_that_cannot_be_read_says_why(
    blows: list[object], penetrations: list[object], why: str
) -> None:
    assert increments.read_drive(blows, penetrations) == Drive(
        None, None, None, f"not read: {why}"
    )


@pytest.mark.parametrize("empty", ["", None, float("nan")])
def test_a_test_without_increments_is_not_one(empty: object) -> None:
    assert increments.read_drive([empty] * 6, [empty] * 6) is None


@pytest.mark.parametrize(
    "blows",
    [
        # Penetrations in the columns of the blows: 75, 75, 75 and a last 25.
        _six("75", "75", "75", "25", "0", "0"),
        _six("2", "3", "4", "60", "5", "6"),
    ],
)
def test_more_blows_in_an_increment_than_a_test_allows_are_not_blows(
    blows: list[object],
) -> None:
    # A test is stopped at about 50 blows. Without penetrations to say
    # otherwise, a larger number in one increment is not a count of blows.
    assert increments.read_drive(blows, _six()) == Drive(
        None, None, None, "not read: more than 50 blows in an increment"
    )


def test_many_blows_over_a_short_penetration_are_blows() -> None:
    # A refusal: 60 blows for 20 mm, with its penetration given.
    drive = increments.read_drive(_six("10", "12", "60"), _six("75", "75", "20"))

    assert drive == Drive(60, 20.0, None, increments.SHORT)
