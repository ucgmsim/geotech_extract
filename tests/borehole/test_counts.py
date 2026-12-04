"""One count for an SPT test, and whether the ground stopped it.

The cases are those of the survey of every AGS test of the mirror (58,734
tests); each example is a real test, named by its record.
"""

import pytest

from geotech_extract.borehole import increments
from geotech_extract.borehole.counts import Count, reconcile

SEATING = "in the seating drive"
MAIN_DRIVE = "in the main drive"
REPORTED = "reported"


def test_a_complete_main_drive_that_agrees_with_the_totals_is_the_n_value() -> None:
    # 6103 at 4.50 m: 2,2/4,4,5,6 and N = 19.
    assert reconcile(19, 19, "2/2//4/4/5/6, N = 19", increments.COMPLETE, 19) == Count(
        19, None
    )


def test_a_complete_main_drive_without_totals_is_the_n_value() -> None:
    assert reconcile(None, None, None, increments.COMPLETE, 16) == Count(16, None)


def test_a_complete_main_drive_holds_against_an_n_value_written_as_a_cap() -> None:
    # 29733 at 16.00 m: 65 blows in 300 mm, the N value written as 51.
    assert reconcile(65, 51, "51", increments.COMPLETE, 65) == Count(65, None)


def test_a_complete_main_drive_that_agrees_with_the_n_value_of_the_file() -> None:
    # The main total is not the blows; the N value and the increments are.
    assert reconcile(4, 11, None, increments.COMPLETE, 11) == Count(11, None)


def test_the_totals_hold_against_increments_that_no_total_agrees_with() -> None:
    # 9263 at 3 m: both totals 8, the increments make 9. Some files have
    # wrong increments and right totals, so the totals are taken.
    assert reconcile(8, 8, "N=9  (2,2/ 1,2,3,3)", increments.COMPLETE, 9) == Count(
        8, None
    )


def test_a_main_drive_stopped_short_at_50_blows_was_refused() -> None:
    # 6146 at 10.50 m: 20,18,12 for 75,75,65 mm.
    assert reconcile(50, 50, None, increments.SHORT, 50) == Count(None, MAIN_DRIVE)


def test_a_main_drive_stopped_short_whose_total_is_50_was_refused() -> None:
    # 12230 at 15.00 m: 12,30,8, fifty blows with the seating drive.
    assert reconcile(8, 50, "50", increments.SHORT, 8) == Count(None, MAIN_DRIVE)


def test_a_main_drive_stopped_short_that_the_words_call_refused() -> None:
    # 9275 at 10.5 m: 47 blows, "N=50+ (2,5/ 8,10,15,14 for 65mm)".
    assert reconcile(
        47, None, "N=50+  (2,5/ 8,10,15,14 for 65mm)", increments.SHORT, 47
    ) == Count(None, MAIN_DRIVE)


def test_a_main_drive_stopped_short_with_no_sign_of_refusal_says_nothing() -> None:
    # 9421 at 10.5 m: 7 blows, a last penetration written as 7. Its blows
    # are no N value, and nothing says the ground stopped it.
    assert reconcile(7, None, "N=7  (2,2/ 1,1,2,3)", increments.SHORT, 7) == Count(
        None, None
    )


def test_a_test_stopped_in_the_seating_drive_was_refused() -> None:
    # 11276 at 15 m: 22,28 for 75,75 mm, the N value written as 50.
    assert reconcile(None, 50, None, increments.NO_MAIN_DRIVE, None) == Count(
        None, SEATING
    )
    # 20080 at 12.16 m: 34,26 for 75,40 mm and no total.
    assert reconcile(None, None, None, increments.NO_MAIN_DRIVE, None) == Count(
        None, SEATING
    )
    # 10335 at 18 m: "N=50+ (19,31)".
    assert reconcile(
        None, None, "N=50+  (19,31)", increments.NO_MAIN_DRIVE, None
    ) == Count(None, SEATING)


def test_a_seating_drive_beside_a_total_below_50_says_nothing() -> None:
    # 25375 at 10.00 m: 10,20 for 75,75 mm, the N value written as 30. The
    # increments and the total do not tell one story.
    assert reconcile(None, 30, "30", increments.NO_MAIN_DRIVE, None) == Count(
        None, None
    )


def test_without_increments_the_total_is_the_n_value() -> None:
    # 5955 at 1.50 m.
    assert reconcile(None, 14, "3/3//3/4/3/4,", None, None) == Count(14, None)
    assert reconcile(17, 17, "17", None, None) == Count(17, None)


def test_increments_that_are_not_read_leave_the_total() -> None:
    assert reconcile(
        14, 14, ", 14,    N*=14", "not read: penetrations are not given", None
    ) == Count(14, None)


@pytest.mark.parametrize(
    "reported",
    [
        "7/11//12/14/17/7,for 45mm,",
        "N=50+",
        "50+",
        "11,16,13,13,11,(for 20mm),N>50",
        "(18,25/5mm) N* = R",
        "50 bouncing for 135mm",
        "Refusal",
    ],
)
def test_without_increments_the_words_tell_a_refusal(reported: str) -> None:
    assert reconcile(None, 50, reported, None, None) == Count(None, REPORTED)


@pytest.mark.parametrize(
    "reported",
    [
        "N=18 (3+4+5+6)",  # a sum of the increments, not a count "or more"
        "25 blows for 300mm",  # a whole main drive
        "N=22/300mm",
        "8,9/10,11,12,13 for 450 mm",  # a whole test
    ],
)
def test_words_that_only_look_like_a_refusal_are_none(reported: str) -> None:
    count = int(reported.replace("N=", "").split()[0].split("/")[0].split(",")[0])
    total = {18: 18, 25: 25, 22: 22, 8: 46}[count]

    assert reconcile(total, total, reported, None, None) == Count(total, None)


@pytest.mark.parametrize(
    "reported",
    [
        "N=22, no refusal",
        "N=22 (not refused)",
        "N=22 (ER > 80%)",
        "N=22, hammer energy >= 75 %",
        # A denial directly before a word of refusal or of bouncing, with
        # spaces, a hyphen or nothing between.
        "N=22, no bouncing",
        "N=22, not bouncing",
        "N=22, no ref",
        "N=22 (non-ref)",
        "N=22, no  refusal",
        "N=22, no-refusal",
        "N=22, nonrefusal",
        # A ">" before no figure.
        "N=22 >>",
    ],
)
def test_words_that_deny_a_refusal_or_compare_a_percentage_are_none(
    reported: str,
) -> None:
    # A refusal named only to say there was none, and a sign "more than"
    # before a percentage, not before a count.
    assert reconcile(22, 22, reported, None, None) == Count(22, None)


@pytest.mark.parametrize(
    "reported",
    [
        "50/45mm",
        "50 for 45 mm",
        "N>50",
        "N = >50",
        "> 50",
        "N = R",
        "bouncing",
        "50 +",
        "refusal, N>50",
        "no recovery, refused",
        "no recovery, bouncing",
        "N=22 refusal not reached",  # the denial after the word is not read
    ],
)
def test_each_way_of_writing_a_refusal_is_one(reported: str) -> None:
    assert reconcile(12, 12, reported, None, None) == Count(None, REPORTED)


@pytest.mark.parametrize("main", ["50+", "R", "refusal"])
def test_a_main_total_that_is_words_tells_a_refusal(main: str) -> None:
    assert reconcile(main, None, None, None, None) == Count(None, REPORTED)


@pytest.mark.parametrize("total", ["-3", "12.5", "nan", "inf", "twelve"])
def test_a_total_that_is_no_whole_count_is_no_n_value(total: str) -> None:
    assert reconcile(total, None, None, None, None) == Count(None, None)
    assert reconcile(total, 14, None, None, None) == Count(14, None)


def test_a_main_total_of_zero_beside_a_positive_n_value_is_a_slip() -> None:
    # 142031 at 9.00 m: ISPT_MAIN 0, ISPT_NVAL 10, "(2,4,6) N* = 10".
    assert reconcile(0, 10, "(2,4,6) N* = 10", None, None) == Count(10, None)


def test_a_main_total_of_zero_alone_is_a_sampler_that_sank() -> None:
    assert reconcile(0, None, None, None, None) == Count(0, None)
    assert reconcile(0, 0, "0", None, None) == Count(0, None)


def test_a_seating_drive_beside_a_total_below_50_and_words_of_refusal_was_refused() -> (
    None
):
    assert reconcile(None, 36, "36 for 70 mm", increments.NO_MAIN_DRIVE, None) == Count(
        None, SEATING
    )


def test_an_n_value_written_with_a_plus_is_a_refusal() -> None:
    assert reconcile(None, "50+", None, None, None) == Count(None, REPORTED)


def test_a_total_of_50_or_more_with_nothing_else_is_the_n_value() -> None:
    # The user's decision of 2026-11-26. 5956 at 17.00 m; 12230 at 18.00 m.
    assert reconcile(None, 50, "7/8//11/,12/13/14,", None, None) == Count(50, None)
    assert reconcile(54, 54, "54", None, None) == Count(54, None)


def test_the_main_total_holds_where_the_two_totals_differ() -> None:
    # The user's decision of 2026-11-26. 6187 at 8.00 m; 8683 at 18.00 m.
    assert reconcile(53, 50, "50", None, None) == Count(53, None)
    assert reconcile(30, 40, "40", None, None) == Count(30, None)


@pytest.mark.parametrize(
    ("reported", "n_value"),
    [
        ("2/3//4/5/6/7,", 22),
        ("2/3//,4/5/6/7,", 22),
        ("2/3/4,5/6/7,N=22", 22),
        ("2,3,4,5,6,7 N=22", 22),
        ("2/3//4/5,/6/7, N = 22", 22),
        ("1//2/3/4/5 N-14", 14),
        ("0//1/1/2/2 N=6 (rod weight)", 6),
        # Without the two slashes after the seating drive, an N value that
        # the result states and that is that of the last four of six.
        ("2/3/4/5/6/7 N=22", 22),
        ("0/0/0,0/0/0,N=0", 0),  # a sampler that sank
        # Blows of 50 that end in the last increment are a complete drive.
        ("2/3//4/5/6/50", 65),
    ],
)
def test_without_a_total_a_reported_result_of_six_increments_is_the_n_value(
    reported: str, n_value: int
) -> None:
    # The blows of two increments of seating (or of a seating drive in one
    # figure) and of four of the main drive, each of 75 mm, as six
    # increments without penetrations are read; an N value it states must
    # be theirs.
    assert reconcile(None, None, reported, None, None) == Count(n_value, None)
    assert reconcile("", float("nan"), reported, None, None) == Count(n_value, None)


@pytest.mark.parametrize(
    "reported",
    [
        "2/3//4/5/6/7,N=21",  # the N value stated is not the increments'
        "3/4/5/6/7",  # five increments, the seating drive not told
        "2/3//4/5/6",
        "N=22",  # no increments
        "2/3//4/5/6/7 (driven twice)",
        "2/3//4/5/6/60",  # more blows in an increment than a refusal
        "see the remarks",
        # Six or five figures that nothing tells are increments: pairs of
        # blows and millimetres, figures without the mark of the seating
        # drive or with it in the wrong place, and no N value stated.
        "5/40,6/45,7/50",
        "2/3/4/5/6/7",
        "2//3/4/5/6/7",
        "1,2,3,4,5",
        "1,2,3,4,5 N=14",
        # A test stopped at 50 blows: in its seating drive, or before its
        # last increment with nothing driven after.
        "25/25//0/0/0/0",
        "50/0//0/0/0/0",
        "50//0/0/0/0",
        "2/3//25/25/0/0",
        "2/3//50/0/0/0",
        "20/20//10/0/0/0",
    ],
)
def test_without_a_total_a_reported_result_of_another_form_gives_no_n_value(
    reported: str,
) -> None:
    assert reconcile(None, None, reported, None, None) == Count(None, None)


def test_a_reported_result_does_not_stand_against_a_total() -> None:
    assert reconcile(None, 14, "2/3//4/5/6/7,", None, None) == Count(14, None)
    assert reconcile("12.5", None, "2/3//4/5/6/7,", None, None) == Count(None, None)


def test_a_count_from_a_pdf_is_the_n_value() -> None:
    assert reconcile(23, None, None, None, None) == Count(23, None)


def test_a_test_with_nothing_has_nothing() -> None:
    assert reconcile(None, None, None, None, None) == Count(None, None)
    assert reconcile("", float("nan"), "", None, float("nan")) == Count(None, None)


def test_totals_read_from_a_file_as_text_or_as_numbers_are_the_same() -> None:
    assert reconcile("17", "17.0", None, None, None) == Count(17, None)
    assert reconcile(17.0, None, None, increments.COMPLETE, 17.0) == Count(17, None)
