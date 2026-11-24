"""Read a standard penetration test from its blows by increment.

An AGS file can give a test as the blows counted over each increment of
penetration (``ISPT_INC1`` to ``ISPT_INC6``, with the penetrations in
``ISPT_PEN1`` to ``ISPT_PEN6``) without the totals ``ISPT_MAIN`` and
``ISPT_NVAL``. The sampler is first driven 150 mm to seat it, and then 300 mm:
the main drive, whose blows are the N value. Most logs count in increments of
75 mm (two of seating, four of the main drive), some in increments of 150 mm.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

# What became of a test that has blows by increment.
COMPLETE = "N from a complete main drive"
SHORT = "main drive stopped short: its blows stored without N"
NO_MAIN_DRIVE = "stopped before the main drive: nothing stored"

# The columns of the report of the tests read from their increments.
REPORT_COLUMNS = (
    "nzgd_id",
    "AGS_file_name",
    "depth_m",
    "increment_blows",
    "increment_penetrations_mm",
    "main_drive_blows",
    "main_drive_penetration_mm",
    "n_value",
    "outcome",
)

_SEATING_DRIVE_MM = 150.0
_MAIN_DRIVE_MM = 300.0
# The penetration of an increment where a test of six increments gives none.
_USUAL_INCREMENT_MM = 75.0
# Penetrations are written to the millimetre.
_TOLERANCE_MM = 1.0
# Blow counts that are the penetration of an increment, in millimetres: a
# test is stopped at 50 blows or so, and never has 75 in every increment.
_PENETRATIONS_NOT_BLOWS = (75.0, 150.0)
# A test is stopped at about 50 blows. Where a test gives no penetrations to
# say how far an increment went, more blows than that in one increment are
# not blows (75, 75, 75, 25: penetrations in the columns of the blows).
_MOST_BLOWS_IN_AN_INCREMENT = 50.0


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
        the reason.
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
    the next 300 mm, so the increments may be of 75 mm or of 150 mm.

    Parameters
    ----------
    blows : Sequence[object]
        The blows of each increment, in order (``ISPT_INC1`` and on); an
        increment that was not driven is empty.
    penetrations : Sequence[object]
        The penetration of each increment in millimetres (``ISPT_PEN1`` and
        on). A test of six increments that gives none is taken to have
        gone 75 mm in each.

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
    driven = next(
        (place for place, count in enumerate(counts) if count is None), len(counts)
    )
    if any(count is not None for count in counts[driven:]):
        return _not_read("increments are missing before the last")
    given = [count for count in counts[:driven] if count is not None]
    if driven >= 2 and all(count in _PENETRATIONS_NOT_BLOWS for count in given):
        return _not_read("blows and penetrations are in each other's place")
    went = lengths[:driven] + [None] * (driven - len(lengths[:driven]))
    if driven == 6 and all(length is None for length in went):
        if max(given) > _MOST_BLOWS_IN_AN_INCREMENT:
            return _not_read("more than 50 blows in an increment")
        went = [_USUAL_INCREMENT_MM] * driven
    known = [length for length in went if length is not None]
    if len(known) < driven:
        return _not_read("penetrations are not given")

    seated_after, total = None, 0.0
    for place, length in enumerate(known, start=1):
        total += length
        if abs(total - _SEATING_DRIVE_MM) <= _TOLERANCE_MM:
            seated_after = place
            break
        if total > _SEATING_DRIVE_MM:
            return _not_read("the increments do not make a seating drive of 150 mm")
    main_penetration = 0.0 if seated_after is None else sum(known[seated_after:])
    if seated_after is None or main_penetration == 0:
        return Drive(None, None, None, NO_MAIN_DRIVE)
    if main_penetration > _MAIN_DRIVE_MM + _TOLERANCE_MM:
        return _not_read("the main drive is longer than 300 mm")
    main_blows = round(sum(given[seated_after:]))
    if abs(main_penetration - _MAIN_DRIVE_MM) <= _TOLERANCE_MM:
        return Drive(main_blows, main_penetration, main_blows, COMPLETE)
    return Drive(main_blows, main_penetration, None, SHORT)
