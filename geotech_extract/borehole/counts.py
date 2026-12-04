"""One count for a standard penetration test, and whether the ground stopped it.

A file can say the result of a test in up to four ways: the blows of the
main drive (``ISPT_MAIN``), the N value (``ISPT_NVAL``), words
(``ISPT_REP``), and the blows of each increment. They do not always agree,
mostly in how a refusal is written: as 50, 51 or 60, as ``N=50+``, as the
blows "for 45 mm". :func:`reconcile` gives the one count a reader can use
without knowing the file's habits, and says where the ground stopped a
test that has none.

The rule was settled on a survey of every test of every AGS file of the
mirror (58,734 tests), and its two open cases by the user on 2026-11-26: a
total of 50 or more with nothing else to go on is the count the file gives,
and where the two totals differ without a sign of refusal the blows of the
main drive hold.
"""

import math
import re
from dataclasses import dataclass

from geotech_extract.borehole import increments
from geotech_extract.db import shape

_SAYS_REFUSED = re.compile(
    r"refus|\bref\b|=\s*r\b|^\s*r\s*$|bounc|\d\s*\+(?!\s*\d)|>|≥"
    r"|(?:for|/)\s*(?!(?:300|450)\s*mm)\d+\s*mm",
    re.IGNORECASE,
)
"""Words that tell a test the ground stopped: a refusal by name, a count
"or more" (a plus after a figure, not one between two figures, which adds
increments up), and blows given for a length in millimetres that is not the
300 mm of a whole main drive nor the 450 mm of a whole test."""


@dataclass(frozen=True)
class Count:
    """What a test comes to.

    Attributes
    ----------
    n_value : int or None
        The blows of a complete main drive of 300 mm; None if the main
        drive was not completed or the file does not let it be known.
    refusal : str or None
        Where the ground stopped the test (``in the seating drive``, ``in
        the main drive``), or ``reported`` where the file says the test
        was refused and not where; None for a test that was completed, and
        where the file does not say.
    """

    n_value: int | None
    refusal: str | None


def _whole(value: object) -> int | None:
    """Read a count.

    Parameters
    ----------
    value : object
        A total as the miner holds it: a number, the text of one, or
        nothing.

    Returns
    -------
    int or None
        The count; None if there is none or it is not a whole number of
        zero or more.
    """
    if value is None:
        return None
    try:
        number = float(str(value))
    except ValueError:
        return None
    if not math.isfinite(number) or number < 0 or number != int(number):
        return None
    return int(number)


def says_refused(text: str) -> bool:
    """Say whether words tell that the ground stopped a test.

    Parameters
    ----------
    text : str
        Words of a file about a test.

    Returns
    -------
    bool
        Whether they name a refusal, give a count "or more", or give blows
        for a length in millimetres that is not the 300 mm of a whole main
        drive nor the 450 mm of a whole test: the words :func:`reconcile`
        takes for a refusal.
    """
    return _SAYS_REFUSED.search(text) is not None


def _says_refused(*written: object) -> bool:
    """Say whether the words of a file tell a refusal.

    Parameters
    ----------
    *written : object
        Cells of the file: what it reports in words, and a total that is
        no plain count.

    Returns
    -------
    bool
        Whether any of them names a refusal, gives a count "or more", or
        gives blows for a length in millimetres.
    """
    for cell in written:
        if cell is None or isinstance(cell, int | float):
            continue
        if _SAYS_REFUSED.search(str(cell)):
            return True
    return False


def reconcile(
    main: object,
    nval: object,
    reported: object,
    outcome: str | None,
    main_drive_blows: object,
) -> Count:
    """Give the count of a test and where it was refused.

    Parameters
    ----------
    main : object
        The blows of the main drive as the miner stores them: those of the
        file, or of its increments where the file's are not blows.
    nval : object
        The N value of the file.
    reported : object
        What the file reports in words.
    outcome : str or None
        What the increments say (the outcomes of
        :mod:`geotech_extract.borehole.increments`); None for a test
        without increments.
    main_drive_blows : object
        The blows the increments give for the main drive, as far as it
        went.

    Returns
    -------
    Count
        In this order:

        - A main drive that stopped short has no N value. It was refused
          in the main drive if its blows or a total reach 50, or the
          words tell a refusal; otherwise nothing says why it stopped.
        - A test that stopped in the seating drive has no N value and was
          refused there, unless the file gives a total below 50 and no
          word of refusal: the increments and the total then do not tell
          one story.
        - A complete main drive gives its blows where a total agrees with
          them or the file has no total; otherwise the total holds (some
          files have wrong increments and right totals).
        - Without increments that can be read: a refusal that the words
          tell (those of the report, or a total that is words), and not
          where; otherwise the blows of the main drive, or the N value
          where the file gives no blows.

        Wherever a total is taken, blows of 0 beside a positive N value
        give way to the N value.
    """
    main_count, n_count = _whole(main), _whole(nval)
    drive_blows = _whole(main_drive_blows)
    highest = max(
        (count for count in (main_count, n_count) if count is not None), default=None
    )
    words = _says_refused(
        reported,
        None if n_count is not None else nval,
        None if main_count is not None else main,
    )
    total = main_count if main_count is not None else n_count
    if main_count == 0 and n_count:
        # No blows beside a positive N value: a slip of the file, not a count.
        total = n_count

    if outcome == increments.SHORT:
        stopped_by_the_ground = (
            words
            or (
                drive_blows is not None and drive_blows >= increments.BLOWS_OF_A_REFUSAL
            )
            or (highest is not None and highest >= increments.BLOWS_OF_A_REFUSAL)
        )
        return Count(None, shape.IN_THE_MAIN_DRIVE if stopped_by_the_ground else None)
    if outcome == increments.NO_MAIN_DRIVE:
        if (
            highest is not None
            and highest < increments.BLOWS_OF_A_REFUSAL
            and not words
        ):
            return Count(None, None)
        return Count(None, shape.IN_THE_SEATING_DRIVE)
    if outcome == increments.COMPLETE and drive_blows is not None:
        if total is None or drive_blows in (main_count, n_count):
            return Count(drive_blows, None)
        return Count(total, None)
    if words:
        return Count(None, shape.REPORTED)
    return Count(total, None)
