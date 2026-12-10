"""Read a standard penetration test from its blows by increment.

An AGS file can give a test as the blows counted over each increment of
penetration (``ISPT_INC1`` to ``ISPT_INC6``, with the penetrations in
``ISPT_PEN1`` to ``ISPT_PEN6``) without the totals ``ISPT_MAIN`` and
``ISPT_NVAL``. The sampler is first driven 150 mm to seat it, and then 300 mm:
the main drive, whose blows are the N value. Most logs count in increments of
75 mm (two of seating, four of the main drive), some in increments of 150 mm.

Some files give totals that are not blows, as their own increments show:
the number of increments driven (2 of seating and 4 of the main drive,
whatever the blows), the length of each drive in millimetres, or the blows
of the first half of the main drive alone. :func:`counts_increments`,
:func:`are_lengths` and :func:`is_half_of_the_main_drive` tell these. Many
more give 0 as the blows of the main drive of a test that was refused: the
ground stopped the sampler, nearly always in the seating drive, so that no
main drive was driven. :func:`is_zero_for_a_refusal` tells those from the 0
of a sampler that sank.

Where it sits in a run: in the ``spt`` stage, the AGS miner reads the
increments of each test with :func:`read_drive` and the functions above
(``ags_miner._with_counts_from_increments``), and writes each test that it
read from its increments to ``results/spt/ags_spt_increments.csv``.
``pdf_log.py`` reads with :func:`read_drive` the blows by increment that a
PDF log writes. ``counts.reconcile`` reads what the increments say, in
``gex build-db`` too.

When you would change it: when a file writes its increments in a layout that
is not read (:func:`in_their_places`), or gives totals that are not blows in
another way. Why the rules are as they are: rules 4 and 5 of
docs/methods/boreholes-from-ags-files.md.

Be careful: what the increments say (``COMPLETE`` and the words after it)
and why a test was read from them (``NO_TOTALS`` and the words after it) are
stored words, in ``ags_spt_increments.csv``; the first are also in the
results of the stage, where ``counts.reconcile`` reads them back. The
database side loads this file through ``counts.py``, so it imports only the
standard library.
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

# What a test's blows by increment say.
COMPLETE = "complete main drive: its blows are the N value"
SHORT = "main drive stopped short: its blows are not an N value"
SHORT_NOT_TOLD = (
    "main drive stopped short: the row does not tell its blows and its length"
)
NO_MAIN_DRIVE = "stopped before the main drive: no blows of one"
NO_INCREMENTS = "not read: the test has no increments"
STOPPED_AT_50 = "not read: the words say the main drive was stopped at 50 blows"
COUNT_NOT_TOLD = "not read: the words give 50 or more, the increments fewer"

# Why a test was read from its increments.
NO_TOTALS = "the file gives no totals"
MAIN_COUNTS_INCREMENTS = "ISPT_MAIN of the file counts increments, not blows"
MAIN_IS_A_LENGTH = "ISPT_MAIN of the file is a length, not blows"
MAIN_IS_HALF = "ISPT_MAIN of the file is the blows of half the main drive"
MAIN_IS_ZERO_FOR_A_REFUSAL = "ISPT_MAIN of the file is 0 for a test that was refused"

# A test of a borehole as its file gives it: ``ISPT_SEAT``, ``ISPT_MAIN`` and
# the blows of its increments, with what its increments say (see
# :func:`read_drive`).
type Totals = tuple[object, object, Sequence[object], Drive | None]

# The columns of the report of the tests read from their increments.
REPORT_COLUMNS = (
    "nzgd_id",
    "AGS_file_name",
    "depth_m",
    "reason",
    "ISPT_MAIN_in_file",
    "ISPT_NVAL_in_file",
    "increment_blows",
    "increment_penetrations_mm",
    "main_drive_blows",
    "main_drive_penetration_mm",
    "n_value",
    "outcome",
)

DECIMALS = ("depth_m", "main_drive_penetration_mm")
"""The columns of the report that are written as decimals, ``12.0`` for a
whole number (see :mod:`geotech_extract.files.tables`). Each other value is
written as it came: the counts of blows as whole numbers, the texts as
they were read."""

SEATING_DRIVE_MM = 150.0
"""The length of the seating drive, in millimetres."""
MAIN_DRIVE_MM = 300.0
"""The length of a whole main drive, in millimetres."""
WHOLE_TEST_MM = SEATING_DRIVE_MM + MAIN_DRIVE_MM
"""The length of a whole test, its seating drive and its main drive, in millimetres."""
USUAL_INCREMENT_MM = 75.0
"""The penetration of an increment where a test of six increments gives none."""
# The length of the seating drive as some files write it in ``ISPT_SEAT``.
_SEATING_DRIVE_AS_A_TOTAL = 150.0
# Penetrations are written to the millimetre.
_TOLERANCE_MM = 1.0
# Blow counts that are the penetration of an increment, in millimetres: a
# test is stopped at 50 blows or so, and never has 75 in every increment.
_PENETRATIONS_NOT_BLOWS = (75.0, 150.0)
BLOWS_OF_A_REFUSAL = 50
"""A test is stopped when this many blows have not driven the sampler home."""
# Where a test gives no penetrations to say how far an increment went, more
# blows than a refusal in one increment are not blows (75, 75, 75, 25:
# penetrations in the columns of the blows).
_MOST_BLOWS_IN_AN_INCREMENT = float(BLOWS_OF_A_REFUSAL)
# A test has six increments at most, two of them of the seating drive: totals
# that count increments are no larger.
_INCREMENTS_OF_A_TEST = 6.0
_INCREMENTS_OF_THE_SEATING_DRIVE = 2.0
# A borehole's totals count increments if they are the number of increments
# given, and not the blows of the main drive, in this share of its tests, and
# in this many.
_SHARE_OF_TESTS_THAT_DIFFER = 0.5
_FEWEST_TESTS_THAT_DIFFER = 2
# The N value of a refusal is written as its blows or a little more: an N
# value from here on is that of a refusal.
_N_VALUE_OF_A_REFUSAL = float(BLOWS_OF_A_REFUSAL)
# A test is not given up for fewer blows than this: a seating drive that
# ends after fewer, with no main drive, is cells that are wrong (penetrations
# that are a copy of the blows), not a refusal.
_FEWEST_BLOWS_THAT_STOP_A_TEST = 10.0
# How a file writes "so many or more" as the result of a refusal: the figure
# and a plus, alone ("50+", "60+") or after an equals sign ("N=50+",
# "N* = 50+", "Nc = 50+"). A plus before another figure is a sum.
_OR_MORE = re.compile(r"(?:^|=)\s*(\d+)\s*\+(?!\s*\d)")


@dataclass(frozen=True)
class Drive:
    """What a test's increments say.

    Attributes
    ----------
    main_blows : int or None
        The blows of the main drive, as far as it went; None if there was
        no main drive or the increments cannot be read.
    main_penetration_mm : float or None
        How far the main drive went, in millimetres; None likewise.
    n_value : int or None
        The N value: the blows of the main drive if it went the whole
        300 mm, else None.
    outcome : str
        ``COMPLETE``, ``SHORT``, ``NO_MAIN_DRIVE``, or ``not read:`` and
        the reason (``NO_INCREMENTS`` for a test without increments whose
        total is not blows); ``SHORT_NOT_TOLD`` for a main drive stopped
        short whose row does not tell its blows and its length
        (:func:`short_by_a_stated_length`).
    """

    main_blows: int | None
    main_penetration_mm: float | None
    n_value: int | None
    outcome: str


def _not_read(reason: str) -> Drive:
    return Drive(None, None, None, f"not read: {reason}")


def _numbers(cells: Sequence[object]) -> list[float | None] | None:
    """Read the cells of a test's increments.

    Parameters
    ----------
    cells : Sequence[object]
        The cells as the file gives them.

    Returns
    -------
    list[float | None] or None
        For each cell its number, or None if it is empty. None for the
        whole if a cell holds anything but a number of zero or more.
    """
    numbers: list[float | None] = []
    for cell in cells:
        if cell is None or str(cell).strip() in ("", "nan", "<NA>", "None"):
            numbers.append(None)
            continue
        try:
            number = float(str(cell))
        except ValueError:
            return None
        if not math.isfinite(number) or number < 0:
            return None
        numbers.append(number)
    return numbers


def read_drive(blows: Sequence[object], penetrations: Sequence[object]) -> Drive | None:
    """Read a test from its blows by increment.

    The seating drive is the first 150 mm of penetration and the main drive
    the next 300 mm, so the increments may be of 75 mm or of 150 mm. Some
    files give blows by 150 mm in the first, third and fifth columns and
    leave the others empty. Their penetrations are by 75 mm in all six
    columns, each figure then going over its own column and the next, or by
    150 mm in the columns of the figures; where there are none, three
    figures are taken to have gone 150 mm each.

    Parameters
    ----------
    blows : Sequence[object]
        The blows of each increment, in order (``ISPT_INC1`` and on); an
        increment that was not driven is empty.
    penetrations : Sequence[object]
        The penetration of each increment in millimetres (``ISPT_PEN1`` and
        on). A test of six increments that gives none is taken to have
        gone 75 mm in each, and one of three figures by 150 mm (see above)
        150 mm in each. Penetrations that repeat the blows of all six
        increments and do not make a seating drive are none.

    Returns
    -------
    Drive or None
        What the increments say; None if the test has no increments. The
        blows of a main drive that was stopped short are a count over less
        than 300 mm, not an N value; a test stopped in the seating drive
        has no main drive at all.
    """
    counts, lengths = _numbers(blows), _numbers(penetrations)
    if counts is not None and all(count is None for count in counts):
        return None
    if counts is None or lengths is None:
        return _not_read("a value is not a number")
    usual_increment_mm, increments_of_a_test = USUAL_INCREMENT_MM, 6
    if _is_by_150_mm_in_every_other_column(counts):
        # Penetrations by 75 mm in all six columns belong to the figures
        # two by two. Where the second column is empty they are by 150 mm
        # in the columns of the figures, and a neighbouring column filled
        # for an increment that was not driven is no part of a figure.
        by_75_mm = lengths[1] is not None
        lengths = [
            (length or 0) + (after or 0) if by_75_mm and after is not None else length
            for length, after in zip(lengths[::2], lengths[1::2], strict=True)
        ]
        counts = counts[::2]
        usual_increment_mm, increments_of_a_test = 2 * USUAL_INCREMENT_MM, 3
    driven = next(
        (place for place, count in enumerate(counts) if count is None), len(counts)
    )
    if any(count is not None for count in counts[driven:]):
        return _not_read("increments are missing before the last")
    given = [count for count in counts[:driven] if count is not None]
    if driven >= 2 and all(count in _PENETRATIONS_NOT_BLOWS for count in given):
        return _not_read("blows and penetrations are in each other's place")
    went = lengths[:driven] + [None] * (driven - len(lengths[:driven]))
    if (
        driven == increments_of_a_test
        and went == counts[:driven]
        and sum(given) < SEATING_DRIVE_MM
    ):
        # Every increment was driven, yet the penetrations do not make even
        # a seating drive and repeat the blows figure for figure: a copy of
        # the blows, which says nothing of how far the sampler went.
        went = [None] * driven
    if driven == increments_of_a_test and all(length is None for length in went):
        if max(given) > _MOST_BLOWS_IN_AN_INCREMENT:
            return _not_read("more than 50 blows in an increment")
        went = [usual_increment_mm] * driven
    known = [length for length in went if length is not None]
    if len(known) < driven:
        return _not_read("penetrations are not given")

    seated_after, total = None, 0.0
    for place, length in enumerate(known, start=1):
        total += length
        if abs(total - SEATING_DRIVE_MM) <= _TOLERANCE_MM:
            seated_after = place
            break
        if total > SEATING_DRIVE_MM:
            return _not_read("the increments do not make a seating drive of 150 mm")
    main_penetration = 0.0 if seated_after is None else sum(known[seated_after:])
    if seated_after is None or main_penetration == 0:
        return Drive(None, None, None, NO_MAIN_DRIVE)
    if main_penetration > MAIN_DRIVE_MM + _TOLERANCE_MM:
        return _not_read("the main drive is longer than 300 mm")
    main_blows = round(sum(given[seated_after:]))
    if abs(main_penetration - MAIN_DRIVE_MM) <= _TOLERANCE_MM:
        return Drive(main_blows, main_penetration, main_blows, COMPLETE)
    return Drive(main_blows, main_penetration, None, SHORT)


def in_their_places(
    blows: Sequence[object], penetrations: Sequence[object]
) -> tuple[Sequence[object], Sequence[object], bool]:
    """Put the blows and the penetrations of a test back where each belongs.

    Some files give the penetration of each increment in the columns of the
    blows and the blows in the columns of the penetrations. They are told by
    what stands where the blows should: 75 or 150 in every increment but the
    last, which may be shorter, and nothing or zero for the increments that
    were not driven; or figures that together make the 450 mm of a whole
    test, however they are divided (105 and 45 for the seating drive; 450
    under one blow), one of them more than a sampler takes in blows. No
    sampler takes 75 blows in an increment (a test is stopped at 50), so
    these are lengths; and what stands in the other columns are figures
    that blows can be.

    Parameters
    ----------
    blows : Sequence[object]
        The cells of the columns of the blows (``ISPT_INC1`` and on).
    penetrations : Sequence[object]
        The cells of the columns of the penetrations (``ISPT_PEN1`` and on).

    Returns
    -------
    tuple[Sequence[object], Sequence[object], bool]
        The blows, the penetrations, and whether they were exchanged. They
        are returned as given unless the columns of the blows hold lengths
        and those of the penetrations hold blows.
    """
    as_given = (blows, penetrations, False)
    lengths, counts = _numbers(blows), _numbers(penetrations)
    if lengths is None or counts is None:
        return as_given
    driven = [length for length in lengths if length]
    figures = [count for count in counts if count is not None]
    if not driven or not figures or max(figures) > _MOST_BLOWS_IN_AN_INCREMENT:
        return as_given
    by_75_or_150_mm = (
        len(driven) >= 2
        and all(length in _PENETRATIONS_NOT_BLOWS for length in driven[:-1])
        and driven[-1] <= max(_PENETRATIONS_NOT_BLOWS)
    )
    a_whole_test = (
        abs(sum(driven) - WHOLE_TEST_MM) <= _TOLERANCE_MM
        and max(driven) > _MOST_BLOWS_IN_AN_INCREMENT
    )
    if not (by_75_or_150_mm or a_whole_test):
        return as_given
    return penetrations, blows, True


def exchanged_by_the_totals(
    seat: object,
    main: object,
    n_value: object,
    blows: Sequence[object],
    penetrations: Sequence[object],
) -> bool:
    """Tell blows and lengths in each other's place by the file's totals.

    A file that writes the lengths of the increments where the blows should
    stand may give a test whose lengths are not 75 or 150 in every
    increment (60 and then five of 75; 0, 25 and then four of 75), which
    :func:`in_their_places` does not tell from blows. Its totals do: the
    seating blows (``ISPT_SEAT``) and the blows of the main drive
    (``ISPT_MAIN``) are those of the first two and of the last four cells of
    the columns of the penetrations.

    Parameters
    ----------
    seat, main, n_value : object
        The test's ``ISPT_SEAT``, ``ISPT_MAIN`` and ``ISPT_NVAL``, as the
        file gives them.
    blows : Sequence[object]
        The cells of the columns of the blows (``ISPT_INC1`` and on).
    penetrations : Sequence[object]
        The cells of the columns of the penetrations (``ISPT_PEN1`` and on).

    Returns
    -------
    bool
        Whether ``ISPT_SEAT`` and ``ISPT_MAIN`` are given and are the sums
        of the first two and of the last four cells of the columns of the
        penetrations; none of ``ISPT_SEAT``, ``ISPT_MAIN`` and
        ``ISPT_NVAL`` is the sum of the same cells of the columns of the
        blows; those cells, read as lengths, make no more than the 450 mm of
        a whole test; and the cells of the columns of the penetrations are
        not 75 or 150 in every increment (lengths, which totals written as
        lengths add up to). Whether the borehole's other tests are
        written so is for the caller to ask.
    """
    lengths, counts = _numbers(blows), _numbers(penetrations)
    if lengths is None or counts is None or len(lengths) != 6 or len(counts) != 6:
        return False
    if all(length is None for length in lengths) or all(c is None for c in counts):
        return False
    # Figures of 75 or 150 in every increment where the blows would stand are
    # lengths (see :func:`in_their_places`): the blows are where they belong.
    if all(count in _PENETRATIONS_NOT_BLOWS for count in counts if count is not None):
        return False
    seating, total, n_count = _number(seat), _number(main), _number(n_value)
    if seating is None or total is None:
        return False

    def split(cells: list[float | None]) -> tuple[float, float]:
        return sum(cell or 0 for cell in cells[:2]), sum(
            cell or 0 for cell in cells[2:]
        )

    if split(counts) != (seating, total):
        return False
    first_two, last_four = split(lengths)
    if first_two == seating or last_four in (total, n_count):
        return False
    return first_two + last_four <= WHOLE_TEST_MM + _TOLERANCE_MM


def _is_by_150_mm_in_every_other_column(counts: Sequence[float | None]) -> bool:
    """Tell blows given by 150 mm in the first, third and fifth columns.

    Parameters
    ----------
    counts : Sequence[float | None]
        The blows of a test's six columns, None where a column is empty.

    Returns
    -------
    bool
        Whether the second, fourth and sixth columns are empty and the
        first and third are not: a seating drive and at least the first
        half of a main drive, each in one figure.
    """
    return (
        len(counts) == 6
        and all(count is None for count in counts[1::2])
        and counts[0] is not None
        and counts[2] is not None
    )


def _number(cell: object) -> float | None:
    """Read a total; None if the cell is empty or not a number."""
    numbers = _numbers([cell])
    return None if numbers is None else numbers[0]


def counts_increments(tests: Sequence[Totals]) -> bool:
    """Tell a borehole whose totals count increments, not blows.

    Some files give 2 as the blows of every seating drive and 4 as the
    blows of every main drive (3 or fewer where it was stopped short), or 6
    for the whole test: the number of increments driven. Their blows are in
    the increments.

    Parameters
    ----------
    tests : Sequence[Totals]
        For each test of the borehole its ``ISPT_SEAT``, its ``ISPT_MAIN``,
        the blows of its increments and what its increments say.

    Returns
    -------
    bool
        Whether every total of the borehole could be a number of increments
        (no ``ISPT_MAIN`` above 6, no ``ISPT_SEAT`` above 2, none that is
        not a number), and in at least half of the tests whose increments
        give the blows of the main drive, and in at least two,
        ``ISPT_MAIN`` is not those blows but the number of increments given
        (all of them, or all but the two of the seating drive). One total
        that differs from its increments is a slip; larger totals that
        differ are left, as there are files whose increments are wrong and
        whose totals are right; a total that is the first half of the main
        drive is another fault (see :func:`is_half_of_the_main_drive`).
    """
    count_increments = with_blows = 0
    for seat, main, blows, drive in tests:
        if _numbers([seat, main]) is None:
            return False
        seat_total, main_total = _number(seat), _number(main)
        if (seat_total or 0) > _INCREMENTS_OF_THE_SEATING_DRIVE:
            return False
        if main_total is None:
            continue
        if main_total > _INCREMENTS_OF_A_TEST:
            return False
        if drive is None or drive.main_blows is None:
            continue
        with_blows += 1
        given = sum(count is not None for count in _numbers(blows) or ())
        count_increments += (
            main_total != drive.main_blows
            and main_total in (given, given - _INCREMENTS_OF_THE_SEATING_DRIVE)
            and not is_half_of_the_main_drive(main, blows)
        )
    return (
        count_increments >= _FEWEST_TESTS_THAT_DIFFER
        and count_increments >= _SHARE_OF_TESTS_THAT_DIFFER * with_blows
    )


def are_lengths(seats: Sequence[object]) -> bool:
    """Tell a borehole whose totals are lengths in millimetres, not blows.

    Some files give the length of the seating drive (150) as its blows and
    the length of the main drive (300, less where it was stopped short) as
    the blows of the main drive.

    Parameters
    ----------
    seats : Sequence[object]
        The ``ISPT_SEAT`` of each test of the borehole.

    Returns
    -------
    bool
        Whether the borehole has tests and the ``ISPT_SEAT`` of every one
        is 150: no seating drive takes 150 blows, as a test is stopped at
        about 50, and one such figure among blows is a slip.
    """
    return bool(seats) and all(
        _number(seat) == _SEATING_DRIVE_AS_A_TOTAL for seat in seats
    )


def is_half_of_the_main_drive(main: object, blows: Sequence[object]) -> bool:
    """Tell a total that is the blows of the first half of the main drive.

    Files that give the blows by 150 mm in the first, third and fifth
    columns give ``ISPT_MAIN`` as the blows of the first 150 mm of the main
    drive, without those of the second.

    Parameters
    ----------
    main : object
        The test's ``ISPT_MAIN``, as the file gives it.
    blows : Sequence[object]
        The blows of the test's increments (``ISPT_INC1`` and on).

    Returns
    -------
    bool
        Whether the blows are given by 150 mm in every other column, the
        second half of the main drive has blows, and the total is the
        blows of the first half. A total that differs from blows given in
        columns side by side is left: it may be the increments that are
        wrong.
    """
    counts, total = _numbers(blows), _number(main)
    if counts is None or not _is_by_150_mm_in_every_other_column(counts):
        return False
    return total == counts[2] and bool(counts[4])


def complete_as_the_file_states(
    seat: object,
    main: object,
    n_value: object,
    main_penetration: object,
    reported: object,
    blows: Sequence[object],
    penetrations: Sequence[object],
    exchanged: bool,
    drive: Drive | None,
) -> Drive | None:
    """Read a main drive read as stopped short that its file gives as complete.

    Some files that write the lengths of the increments in the columns of
    the blows (see :func:`in_their_places`) give a whole test in one of two
    forms that the reading by the first 150 mm of penetration takes as a
    main drive stopped short:

    - The blows of the main drive in two figures, one for each 150 mm, in
      the third and fourth increments, the fifth and sixth empty, under
      75 mm in all six columns of the lengths: a template that tells no
      increment's own length. Read by it, the main drive stopped at 150 mm.
    - A first increment of 0 blows given 0 mm, then five increments of
      75 mm. The file's seating drive is the first two increments and its
      main drive the last four, 300 mm; read by the first 150 mm of
      penetration, the third increment is seating and the main drive went
      225 mm.

    In both, the file's own cells say the main drive was complete: a main
    drive of 300 mm (``ISPT_NPEN``), seating blows that are those of the
    first two increments (``ISPT_SEAT``), two totals (``ISPT_MAIN`` and
    ``ISPT_NVAL``) that agree, are the blows of the form's main drive and
    are fewer than a refusal's 50, and a reported result (``ISPT_REP``)
    that is that count alone or nothing.

    Parameters
    ----------
    seat, main, n_value, main_penetration, reported : object
        The test's ``ISPT_SEAT``, ``ISPT_MAIN``, ``ISPT_NVAL``,
        ``ISPT_NPEN`` and ``ISPT_REP``, as the file gives them.
    blows, penetrations : Sequence[object]
        The cells of the test's increments, each in its place.
    exchanged : bool
        Whether the file writes the two in each other's columns.
    drive : Drive or None
        What the increments say (see :func:`read_drive`).

    Returns
    -------
    Drive or None
        The complete main drive of 300 mm, its blows the N value, where the
        test is of one of the two forms and its file says all of the above;
        else None. Any other form is not so read: a test stopped at 50
        blows, whose 300 mm may be a template too, nor one of other figures
        or other words.
    """
    if not exchanged or drive is None or drive.outcome != SHORT:
        return None
    lengths, counts = _numbers(penetrations), _numbers(blows)
    if lengths is None or counts is None or len(lengths) != 6 or len(counts) != 6:
        return None
    usual = USUAL_INCREMENT_MM
    if lengths == [usual] * 6 and None not in counts[:4] and counts[4:] == [None] * 2:
        main_drive = counts[2:4]
    elif lengths == [0.0] + [usual] * 5 and None not in counts and counts[0] == 0:
        main_drive = counts[2:]
    else:
        return None
    total = _number(main)
    if (
        total is None
        or total != _number(n_value)
        or total != sum(count or 0 for count in main_drive)
        or total >= BLOWS_OF_A_REFUSAL
    ):
        return None
    if _number(main_penetration) != MAIN_DRIVE_MM:
        return None
    if _number(seat) != sum(count or 0 for count in counts[:2]):
        return None
    if _numbers([reported]) not in ([None], [total]):
        return None
    return Drive(round(total), MAIN_DRIVE_MM, round(total), COMPLETE)


_STATED_LENGTH = re.compile(r"(?:for|/)\s*(\d+(?:\.\d+)?)\s*mm", re.IGNORECASE)
"""A length in millimetres that a reported result gives blows for ("6 for
20mm", "12,17,21 for 65mm", "100 for 380 mm")."""


def _gives_lengths_of_its_own(lengths: Sequence[float | None]) -> bool:
    """Say whether a test gives lengths of its own increments.

    Parameters
    ----------
    lengths : Sequence[float | None]
        The penetrations of the test's increments, None where a column is
        empty.

    Returns
    -------
    bool
        Whether two figures or more stand among them. None, or one figure
        that a template writes in every column, tells no increment's own
        length.
    """
    return len({length for length in lengths if length is not None}) > 1


def short_by_a_stated_length(
    reported: object,
    blows: Sequence[object],
    penetrations: Sequence[object],
    drive: Drive | None,
) -> Drive | None:
    """Read a main drive read as complete that its reported result says stopped short.

    A test of six increments that gives no lengths of its own (none, or one
    figure in all six columns) is read as a complete main drive. Its
    reported result may give a length that says otherwise:

    - a length short of an increment, above 0 and below 75 mm ("6 for
      20mm"): the last increment went that length;
    - a length short of a whole test, above 300 and below 450 mm ("100 for
      380 mm"): the test went that length, and its main drive that less the
      150 mm of the seating drive;
    - a length that the file also writes in the last cell of the blows
      ("12,17,21 for 65mm" beside a sixth cell of 65): that cell is no
      blows, and the increment before it went that length (the test, where
      it is short of a whole test).

    Where the length stands in the last cell and one of the first two
    readings fits too, the cell may be the last increment's blows or a
    length: the last figures the reported result lists before the length
    tell which. Where they are the main drive's cells to the last (the
    count given for the length may repeat it), the cell is blows
    ("8,12,15,15 for 15mm"); where they are its cells to the one before, it
    is a length ("12,17,21 for 65mm"). Where they are neither (a count after
    the cells that no cell holds, "12,17,21,8 for 65mm", or too few
    figures), the main drive stopped short and its blows and length are not
    told.

    Parameters
    ----------
    reported : object
        The test's reported result (``ISPT_REP``), as the file gives it.
    blows, penetrations : Sequence[object]
        The cells of the test's increments, each in its place.
    drive : Drive or None
        What the increments say (see :func:`read_drive`).

    Returns
    -------
    Drive or None
        The main drive stopped short, with its blows and its length as the
        row gives them and no N value (``SHORT_NOT_TOLD``, without them,
        where the row does not tell them); None for any other test.
    """
    if drive is None or drive.outcome != COMPLETE or drive.main_blows is None:
        return None
    counts, lengths = _numbers(blows), _numbers(penetrations)
    if counts is None or lengths is None or len(counts) != 6 or None in counts:
        return None
    if _gives_lengths_of_its_own(lengths):
        return None
    stated = [float(length) for length in _STATED_LENGTH.findall(str(reported))]
    usual, last = USUAL_INCREMENT_MM, counts[-1] or 0
    short_of_an_increment = [length for length in stated if 0 < length < usual]
    short_of_a_test = [x for x in stated if MAIN_DRIVE_MM < x < WHOLE_TEST_MM]
    in_the_last_cell = last > 0 and last in stated
    if in_the_last_cell and (short_of_an_increment or short_of_a_test):
        # The last cell may be the last increment's blows or a length: the
        # figures the reported result lists for the main drive tell which.
        listed = _listed_before(reported, last)
        main_drive = [count or 0 for count in counts[2:]]
        # The count given for the length may repeat the last cell.
        as_blows = _ends_with(listed, main_drive) or _ends_with(
            listed, [*main_drive, main_drive[-1]]
        )
        if not as_blows:
            if not _ends_with(listed, main_drive[:-1]):
                return Drive(None, None, None, SHORT_NOT_TOLD)
            return _with_a_length_in_the_last_cell(drive.main_blows, last)
    elif in_the_last_cell:
        return _with_a_length_in_the_last_cell(drive.main_blows, last)
    if short_of_an_increment:
        went = MAIN_DRIVE_MM - usual + short_of_an_increment[0]
        return Drive(drive.main_blows, went, None, SHORT)
    if short_of_a_test:
        went = short_of_a_test[0] - SEATING_DRIVE_MM
        return Drive(drive.main_blows, went, None, SHORT)
    return None


_FIGURE = re.compile(r"\d+(?:\.\d+)?")


def _listed_before(reported: object, length: float) -> list[float]:
    """Give the figures a reported result lists before a length it states.

    Parameters
    ----------
    reported : object
        The test's reported result (``ISPT_REP``), as the file gives it.
    length : float
        A length in millimetres the result gives blows for.

    Returns
    -------
    list[float]
        The figures before the first place the result states that length
        ("for 65mm"), in order, any other stated length left out; every
        figure of the result where it does not state it.
    """
    text = str(reported)
    stated = next(
        (
            match
            for match in _STATED_LENGTH.finditer(text)
            if float(match.group(1)) == length
        ),
        None,
    )
    before = text if stated is None else text[: stated.start()]
    return [
        float(figure) for figure in _FIGURE.findall(_STATED_LENGTH.sub(" ", before))
    ]


def _ends_with(figures: Sequence[float], cells: Sequence[float]) -> bool:
    """Say whether the figures end with the cells, one after another."""
    return 0 < len(cells) <= len(figures) and list(
        figures[len(figures) - len(cells) :]
    ) == list(cells)


def _with_a_length_in_the_last_cell(main_blows: int, length: float) -> Drive:
    """Give the main drive stopped short whose last cell of blows is a length.

    The blows are those before it; the increment before it went that length,
    or the test, where the length is short of a whole test.
    """
    went = (
        length - SEATING_DRIVE_MM
        if MAIN_DRIVE_MM < length < WHOLE_TEST_MM
        else 2 * USUAL_INCREMENT_MM + length
    )
    return Drive(round(main_blows - length), went, None, SHORT)


_ABOVE = re.compile(r">\s*=?\s*(\d+)(?!\d*(?:\.\d+)?\s*%)")
"""A count "more than" a figure ("N > 50", "N>50"), not a percentage."""


def stopped_at_50(
    reported: object, penetrations: Sequence[object], drive: Drive | None
) -> Drive | None:
    """Read a main drive of 50 blows read as complete that its words say was stopped.

    A test that gives no lengths of its own (none, or one figure in all six
    columns) is read as a complete main drive. Where its blows are exactly
    50 and its reported result puts the count above 50 with a ">" ("N >
    50"), the test was stopped at 50 blows, short of 300 mm, and how far
    the main drive went is not given. A "+" ("N=50+") or other words do not
    say so.

    Parameters
    ----------
    reported : object
        The test's reported result (``ISPT_REP``), as the file gives it.
    penetrations : Sequence[object]
        The cells of the lengths of the test's increments, in their place.
    drive : Drive or None
        What the increments say (see :func:`read_drive`).

    Returns
    -------
    Drive or None
        ``STOPPED_AT_50``, a main drive not read, for such a test: no N
        value, and the words tell the refusal; None for any other test.
    """
    if (
        drive is None
        or drive.outcome != COMPLETE
        or drive.main_blows != BLOWS_OF_A_REFUSAL
    ):
        return None
    lengths = _numbers(penetrations)
    if lengths is None or _gives_lengths_of_its_own(lengths):
        return None
    if not any(
        int(figure) >= BLOWS_OF_A_REFUSAL for figure in _ABOVE.findall(str(reported))
    ):
        return None
    return Drive(None, None, None, STOPPED_AT_50)


_BOUNCING = re.compile(r"bounc", re.IGNORECASE)
"""A word of bouncing ("bouncing", "bounced")."""


def count_not_told(
    reported: object, blows: Sequence[object], drive: Drive | None
) -> Drive | None:
    """Tell a main drive read as complete whose words give another count.

    A test of six increments read as a complete main drive of fewer than 50
    blows, whose reported result gives 50 or more ("N > 50", "N=50+") or
    names a bouncing, contradicts itself: the file does not let the count
    be known.

    Parameters
    ----------
    reported : object
        The test's reported result (``ISPT_REP``), as the file gives it.
    blows : Sequence[object]
        The cells of the blows of the test's increments, in their place.
    drive : Drive or None
        What the increments say (see :func:`read_drive`).

    Returns
    -------
    Drive or None
        ``COUNT_NOT_TOLD``, a main drive not read, for such a test: no N
        value and no refusal; None for any other test.
    """
    if (
        drive is None
        or drive.outcome != COMPLETE
        or drive.main_blows is None
        or drive.main_blows >= BLOWS_OF_A_REFUSAL
    ):
        return None
    counts = _numbers(blows)
    if counts is None or len(counts) != 6 or None in counts:
        return None
    words = str(reported)
    fifty_or_more = any(
        int(figure) >= BLOWS_OF_A_REFUSAL for figure in _ABOVE.findall(words)
    ) or _says_a_refusal(words)
    if not (fifty_or_more or _BOUNCING.search(words)):
        return None
    return Drive(None, None, None, COUNT_NOT_TOLD)


def _says_a_refusal(cell: object) -> bool:
    """Tell a cell that gives the result of a test as 50 or more ("N=50+")."""
    return any(
        float(figure) >= _N_VALUE_OF_A_REFUSAL
        for figure in _OR_MORE.findall(str(cell).strip())
    )


def is_zero_for_a_refusal(
    main: object,
    n_value: object,
    reported: object,
    blows: Sequence[object],
    drive: Drive | None,
) -> bool:
    """Tell a total of 0 that stands for the main drive of a refusal.

    A test is refused where the ground stops the sampler, nearly always in
    the seating drive, so that no main drive is driven. Many files give the
    ``ISPT_MAIN`` of such a test as 0. That is not the 0 of a sampler that
    sank through its main drive without a blow, which is very soft ground.

    Parameters
    ----------
    main : object
        The test's ``ISPT_MAIN``, as the file gives it.
    n_value : object
        The test's ``ISPT_NVAL``, as the file gives it.
    reported : object
        The test's reported result (``ISPT_REP``), as the file gives it.
    blows : Sequence[object]
        The blows of the test's increments (``ISPT_INC1`` and on).
    drive : Drive or None
        What the increments say, with their penetrations (see
        :func:`read_drive`).

    Returns
    -------
    bool
        Whether the total is 0, the increments do not show a main drive
        that took no blows, and the file says that the test was refused.
        It says so by an N value of 50 or more; where it gives no N value,
        by a reported result of 50 or more (``N=50+``), or by increments
        that show no main drive and at least ten blows, none of more than
        50 in an increment. Where the file gives a lower N value the 0 is
        left: such rows have blows and penetrations in each other's place,
        and their increments cannot be trusted to show a refusal. A 0 that
        nothing in the row tells about is left too.
    """
    if _number(main) != 0:
        return False
    if drive is not None and drive.main_blows == 0:
        return False
    given = _number(n_value)
    if given is not None:
        return given >= _N_VALUE_OF_A_REFUSAL
    if _says_a_refusal(n_value) or _says_a_refusal(reported):
        return True
    if drive is None or drive.outcome != NO_MAIN_DRIVE:
        return False
    counts = [count or 0 for count in _numbers(blows) or ()]
    return (
        sum(counts) >= _FEWEST_BLOWS_THAT_STOP_A_TEST
        and max(counts) <= _MOST_BLOWS_IN_AN_INCREMENT
    )
