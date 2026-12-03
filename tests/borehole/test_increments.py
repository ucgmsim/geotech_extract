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
        # Blows by 150 mm in the first, third and fifth columns, each over
        # the penetrations of its own column and the next.
        (
            ["4", "", "6", "", "10", ""],
            _six(*["75"] * 6),
            Drive(16, 300.0, 16, increments.COMPLETE),
        ),
        (
            ["10", "", "16", "", "11", ""],
            ["150", "", "150", "", "150", ""],
            Drive(27, 300.0, 27, increments.COMPLETE),
        ),
        # The second half of the main drive went 100 mm.
        (
            ["13", "", "32", "", "18", ""],
            _six("75", "75", "75", "75", "100"),
            Drive(50, 250.0, None, increments.SHORT),
        ),
        # Three figures without their penetrations are of 150 mm each.
        (
            ["5", "", "7", "", "9", ""],
            _six(),
            Drive(16, 300.0, 16, increments.COMPLETE),
        ),
        # Penetrations in the first and third columns are those of the
        # figures in them: a fourth column filled for an increment that was
        # not driven adds nothing to the third.
        (
            _six("33", "", "50"),
            _six("150", "", "125", "150"),
            Drive(50, 125.0, None, increments.SHORT),
        ),
        # Stopped in the first half of the main drive.
        (
            _six("29", "", "50"),
            _six("75", "75", "110"),
            Drive(50, 110.0, None, increments.SHORT),
        ),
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
        # The seating and the first half of the main drive, in the first and
        # third columns, and nothing to say how far the half went.
        (_six("5", "", "7"), _six(), "penetrations are not given"),
        # A gap that is not the gap of blows by 150 mm.
        (
            ["5", "", "11", "14", "12", "23"],
            _six(*["75"] * 6),
            "increments are missing before the last",
        ),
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


def _totals(
    seat: str, main: str, blows: list[object], penetrations: list[object]
) -> increments.Totals:
    """A test of a borehole: its two totals, its blows and what its increments say."""
    return seat, main, blows, increments.read_drive(blows, penetrations)


def _test(seat: str, main: str, *blows: str) -> increments.Totals:
    """A test of a borehole: its two totals, its blows and penetrations of 75 mm."""
    return _totals(seat, main, _six(*blows), _six(*["75"] * len(blows)))


def test_totals_that_are_numbers_of_increments_are_not_blows() -> None:
    # Two increments of seating and four of the main drive, whatever the
    # blows; three where the main drive was stopped in its last increment.
    tests = [
        _test("2", "4", "1", "1", "2", "2", "1", "2"),
        _test("2", "4", "3", "6", "7", "12", "8", "7"),
        _test("2", "3", "8", "10", "16", "18", "16"),
        _test("2", "4", "1", "1", "1", "1", "1", "1"),
    ]

    assert increments.counts_increments(tests)


def test_a_total_of_every_increment_of_a_test_is_not_blows() -> None:
    # No seating total, and 6 for the main drive: the increments of the test.
    tests = [
        _test("", "6", "3", "4", "4", "7", "10", "11"),
        _test("", "6", "6", "8", "4", "5", "5", "4"),
        _test("", "6", "0", "0", "0", "0", "0", "0"),
    ]

    assert increments.counts_increments(tests)


@pytest.mark.parametrize(
    "tests",
    [
        # Soft ground: few blows, and they are the blows of the increments.
        [
            _test("2", "4", "1", "1", "1", "1", "1", "1"),
            _test("1", "3", "1", "0", "1", "1", "0", "1"),
            _test("2", "2", "1", "1", "0", "1", "0", "1"),
        ],
        # One test whose total is not the sum of its increments: a slip.
        [
            _test("2", "4", "1", "1", "1", "1", "1", "2"),
            _test("1", "3", "1", "0", "1", "1", "0", "1"),
            _test("2", "2", "1", "1", "0", "1", "0", "1"),
        ],
        # Totals that differ from the increments in two tests of five.
        [
            _test("2", "4", "1", "1", "1", "1", "1", "2"),
            _test("2", "4", "1", "1", "2", "1", "1", "2"),
            _test("1", "3", "1", "0", "1", "1", "0", "1"),
            _test("2", "2", "1", "1", "0", "1", "0", "1"),
            _test("2", "4", "1", "1", "1", "1", "1", "1"),
        ],
        # Totals too large to be numbers of increments: the increments are
        # wrong here (the fourth a copy of the third), not the totals.
        [
            _test("8", "20", "3", "5", "5", "5", "5", "4"),
            _test("4", "14", "2", "2", "2", "2", "4", "5"),
            _test("5", "22", "2", "3", "5", "5", "6", "5"),
        ],
        # Soft ground whose increments are wrong: small totals that differ
        # from the increments, and are not the number of them either.
        [
            _test("2", "3", "1", "1", "1", "1", "1", "1"),
            _test("1", "2", "1", "0", "1", "1", "1", "0"),
            _test("2", "5", "1", "1", "1", "1", "1", "1"),
        ],
        # Soft ground by 150 mm, where the total is the first half of the
        # main drive: another fault, and the borehole's other totals stand.
        [
            _totals("1", "2", ["1", "", "2", "", "3", ""], _six(*["75"] * 6)),
            _totals("2", "2", ["2", "", "2", "", "1", ""], _six(*["75"] * 6)),
            _totals("2", "4", ["2", "", "4", "", "2", ""], _six(*["75"] * 6)),
        ],
        # A seating total too large to be a number of increments.
        [
            _test("3", "4", "1", "2", "2", "2", "1", "2"),
            _test("3", "4", "2", "1", "3", "1", "1", "2"),
        ],
        # Totals that are not numbers, and a borehole without totals.
        [
            _test("2", "R", "1", "2", "2", "2", "1", "2"),
            _test("2", "4", "2", "1", "3", "1", "1", "2"),
            _test("2", "4", "2", "1", "3", "3", "1", "2"),
        ],
        [
            _test("", "", "1", "2", "2", "2", "1", "2"),
            _test("", "", "2", "1", "3", "1", "1", "2"),
        ],
        [],
    ],
)
def test_totals_that_may_be_blows_are_left(tests: list[increments.Totals]) -> None:
    assert not increments.counts_increments(tests)


def test_a_total_that_is_the_first_half_of_the_main_drive_is_told() -> None:
    by_150_mm = ["4", "", "6", "", "10", ""]

    assert increments.is_half_of_the_main_drive("6", by_150_mm)
    # The blows of both halves are the total.
    assert not increments.is_half_of_the_main_drive("16", by_150_mm)
    assert not increments.is_half_of_the_main_drive("", by_150_mm)
    assert not increments.is_half_of_the_main_drive("R", by_150_mm)


@pytest.mark.parametrize(
    ("main", "blows"),
    [
        # The second half had no blows: the first half is the total.
        ("6", ["4", "", "6", "", "0", ""]),
        # The main drive was stopped in its first half.
        ("50", _six("29", "", "50")),
        # Blows in columns side by side are not the blows by 150 mm that
        # these files give: a total that differs from them is left.
        ("3", _six("2", "2", "3", "4", "4", "5")),
        ("7", _six("2", "3", "7", "9")),
        ("7", _six("5", "7", "9")),
        ("8", _six("8", "50")),
        ("8", _six()),
        ("8", ["many", "", "8", "", "4", ""]),
    ],
)
def test_a_total_that_is_not_the_first_half_of_two_is_left(
    main: object, blows: list[object]
) -> None:
    assert not increments.is_half_of_the_main_drive(main, blows)


def test_seating_totals_of_150_are_lengths() -> None:
    # The length of the seating drive in millimetres, in every test.
    assert increments.are_lengths(["150", "150", "150"])
    assert increments.are_lengths(["150"])


@pytest.mark.parametrize(
    "seats",
    [
        # Blows; one test of 150 among blows (a slip); no seating totals.
        ["4", "12", "9"],
        ["150", "12", "9"],
        ["150", "", "150"],
        ["", ""],
        [],
    ],
)
def test_seating_totals_that_may_be_blows_are_not_lengths(seats: list[object]) -> None:
    assert not increments.are_lengths(seats)


_ALL_75 = ["75"] * 6


@pytest.mark.parametrize(
    ("n_value", "reported", "blows", "penetrations"),
    [
        # 20 blows took the sampler 70 mm, and it went no further.
        ("", "", _six("20"), ["70", "", "0", "0", "", ""]),
        # The seating drive took 50 blows, and nothing was driven after it.
        ("", "", ["20", "30", "0", "0", "0", "0"], ["75", "75", "0", "0", "0", "0"]),
        # Ten blows that did not move the sampler stop a test.
        ("", "", _six("10"), _six("0")),
        # The file gives the N value of a refusal beside the 0 ...
        ("50", "", ["35", "0", "0", "0", "0", "0"], ["50", "0", "0", "0", "0", "0"]),
        # ... where the increments cannot be read ...
        ("50", "", _six("8", "42"), ["", "", "", "", "150", ""]),
        # ... where they show no blows at all ...
        ("51", "", ["0", "0", "0", "0", "0", "0"], ["51", "0", "0", "0", "0", "0"]),
        # ... where the test has no increments ...
        ("51", "", _six(), _six()),
        # ... and where they show that it was the main drive that was
        # stopped: its blows are not 0.
        ("50", "", _six("5", "6", "50"), _six("75", "75", "40")),
        # The N value is written as text.
        ("60+", "", _six(), _six()),
        # Only the reported result says it: no blows were written down.
        ("", "(/0mm) N* = 50+", _six(), ["0", "", "0", "0", "", ""]),
        ("", "50 for 75mm  N=50+", _six("25", "25"), _six()),
        ("", "50+", _six(), _six()),
    ],
)
def test_a_zero_for_a_test_that_was_refused_is_told(
    n_value: str, reported: str, blows: list[object], penetrations: list[object]
) -> None:
    drive = increments.read_drive(blows, penetrations)

    assert increments.is_zero_for_a_refusal("0", n_value, reported, blows, drive)


@pytest.mark.parametrize(
    ("n_value", "reported", "blows", "penetrations"),
    [
        # A main drive that took no blows: the sampler sank.
        ("0", "", ["1", "0", "0", "0", "0", "0"], _ALL_75),
        ("", "", ["0", "0", "0", "0", "0", "0"], _ALL_75),
        # The increments show such a main drive, whatever the file says
        # beside it.
        ("50", "", ["0", "0", "0", "0", "0", "0"], _ALL_75),
        ("", "N=50+", ["0", "0", "0", "0", "0", "0"], _ALL_75),
        # The file gives the N value of soft ground: the sampler sank 450 mm
        # under one blow, written with blows and penetrations in each
        # other's place.
        ("0", "", ["450", "0", "0", "0", "0", "0"], ["1", "0", "0", "0", "0", "0"]),
        ("1", "", ["75", "375", "0", "0", "0", "0"], ["1", "1", "0", "0", "0", "0"]),
        # The same cells without an N value: more than 50 blows in an
        # increment are not blows.
        ("", "", ["450", "0", "0", "0", "0", "0"], ["1", "0", "0", "0", "0", "0"]),
        ("", "", ["75", "375", "0", "0", "0", "0"], ["1", "1", "0", "0", "0", "0"]),
        # Three blows do not stop a test: the penetrations of this file are
        # a copy of its blows.
        ("", "", ["1", "2", "0", "0", "0", "0"], ["1", "2", "0", "0", "0", "0"]),
        ("", "", _six("9"), _six("40")),
        # An N value under 50 is not that of a refusal.
        ("49", "", _six("26"), _six("60")),
        # Many blows, but nothing says how far they took the sampler.
        ("", "", _six("25", "25"), _six()),
        # Nothing but zeros.
        ("", "", ["0"] * 6, ["0"] * 6),
        # Neither increments, nor an N value, nor a reported result to tell
        # by.
        ("", "", _six(), ["0", "", "0", "0", "", ""]),
        # A 50 in the reported result that is not "50 or more".
        ("", "[ISPT_REP],50)", _six(), _six()),
        ("", "N = 30+", _six(), _six()),
        ("", "50+3 blows", _six(), _six()),
    ],
)
def test_a_zero_that_may_be_the_blows_of_a_main_drive_is_left(
    n_value: str, reported: str, blows: list[object], penetrations: list[object]
) -> None:
    drive = increments.read_drive(blows, penetrations)

    assert not increments.is_zero_for_a_refusal("0", n_value, reported, blows, drive)


@pytest.mark.parametrize("main", ["12", "", None])
def test_a_total_that_is_not_zero_is_not_the_zero_of_a_refusal(main: object) -> None:
    drive = increments.read_drive(_six("26"), _six("60"))

    assert not increments.is_zero_for_a_refusal(main, "50", "N=50+", _six("26"), drive)


def test_blows_and_penetrations_in_each_others_columns_are_put_back() -> None:
    blows, penetrations, exchanged = increments.in_their_places(
        _six(*["75"] * 6), _six("2", "1", "1", "1", "1", "1")
    )

    assert exchanged
    assert increments.read_drive(blows, penetrations) == Drive(
        4, 300.0, 4, increments.COMPLETE
    )


def test_a_short_last_penetration_does_not_hide_that_the_columns_are_exchanged() -> (
    None
):
    # 75 mm five times and then 50 mm, with the blows where the penetrations
    # belong: a main drive stopped at 275 mm, not a test of 74 mm.
    blows, penetrations, exchanged = increments.in_their_places(
        _six("75", "75", "75", "75", "75", "50"),
        _six("11", "13", "15", "15", "16", "4"),
    )

    assert exchanged
    assert increments.read_drive(blows, penetrations) == Drive(
        50, 275.0, None, increments.SHORT
    )


def test_zeros_for_the_increments_not_driven_do_not_hide_the_exchange() -> None:
    blows, penetrations, exchanged = increments.in_their_places(
        _six("75", "75", "0", "0", "0", "0"), _six("24", "26")
    )

    assert exchanged
    assert increments.read_drive(blows, penetrations) == Drive(
        None, None, None, increments.NO_MAIN_DRIVE
    )


def test_lengths_that_make_a_whole_test_are_lengths_however_they_are_divided() -> None:
    # 28265 at 9.0 m: the seating drive as 105 and 45 mm, the blows where the
    # penetrations belong, and both totals 3.
    blows, penetrations, exchanged = increments.in_their_places(
        _six("105", "45", "75", "75", "75", "75"), _six("0", "1", "0", "1", "1", "1")
    )

    assert exchanged
    assert increments.read_drive(blows, penetrations) == Drive(
        3, 300.0, 3, increments.COMPLETE
    )


def test_a_sampler_that_sank_the_whole_test_under_one_blow_is_not_a_test_of_450_blows() -> (
    None
):
    # 14815 at 7.0 m: 450 mm under the first blow, both totals 0. What the
    # increments say cannot be read as a seating and a main drive, and the
    # totals are left to say it.
    blows, penetrations, exchanged = increments.in_their_places(
        _six("450", "0", "0", "0", "0", "0"), _six("1", "0", "0", "0", "0", "0")
    )

    assert exchanged
    assert increments.read_drive(blows, penetrations) == Drive(
        None,
        None,
        None,
        "not read: the increments do not make a seating drive of 150 mm",
    )


def test_penetrations_that_are_a_copy_of_the_blows_are_not_penetrations() -> None:
    # 156655: six increments were driven, and the columns of the penetrations
    # repeat the blows (20 mm in all, which no six increments can be). The
    # test is read as one that gives no penetrations: 75 mm each.
    figures = _six("2", "3", "3", "4", "3", "5")

    assert increments.read_drive(figures, list(figures)) == Drive(
        15, 300.0, 15, increments.COMPLETE
    )


def test_fifty_blows_for_fifty_millimetres_is_not_a_copy() -> None:
    """One increment whose blows equal its penetration is a real refusal."""
    assert increments.read_drive(_six("50"), _six("50")) == Drive(
        None, None, None, increments.NO_MAIN_DRIVE
    )


@pytest.mark.parametrize(
    ("blows", "penetrations"),
    [
        # Lengths that do not make a whole test, and are not by 75 or 150.
        (_six("105", "45", "75", "75", "75", "7"), _six("0", "1", "0", "1", "1", "1")),
        # 450 in all, but none above 50: they can be blows.
        (_six("50", "50", "50", "50", "50", "50", "50", "50", "50"), _six("1", "1")),
        # 450 in all, but what stands in the other columns cannot be blows.
        (_six("105", "45", "300"), _six("75", "75", "300")),
        # Blows in their own columns.
        (_six("2", "2", "3", "4", "4", "5"), _six(*["75"] * 6)),
        # A test of two increments that was refused.
        (_six("8", "50"), _six("75", "70")),
        # Nothing where the blows would be: there is nothing to put back.
        (_six(*["75"] * 6), _six()),
        # What stands in the other columns cannot be blows either.
        (_six(*["75"] * 6), _six("300", "150")),
        # One figure alone says too little.
        (_six("75"), _six("20")),
        # A cell that is no number.
        (_six("75", "75", "x"), _six("20", "30")),
    ],
)
def test_increments_that_are_not_exchanged_are_left_as_they_are(
    blows: list[str], penetrations: list[str]
) -> None:
    assert increments.in_their_places(blows, penetrations) == (
        blows,
        penetrations,
        False,
    )
