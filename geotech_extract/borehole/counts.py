"""One count for a standard penetration test, and whether the ground stopped it.

A file can say the result of a test in up to four ways: the blows of the
main drive (``ISPT_MAIN``), the N value (``ISPT_NVAL``), words
(``ISPT_REP``), and the blows of each increment. They do not always agree,
mostly in how a refusal is written: as 50, 51 or 60, as ``N=50+``, as the
blows "for 45 mm". :func:`reconcile` gives the one count a reader can use
without knowing the file's habits, and says where the ground stopped a
test that has none.

The rule was settled on a survey of every test of every AGS file of the
mirror (58,734 tests), and its two open cases by the author of the package
on 26 November 2026: a total of 50 or more with nothing else to go on is the
count the file gives, and where the two totals differ without a sign of
refusal the blows of the main drive hold. Rule 6 of
docs/methods/boreholes-from-ags-files.md gives the evidence.

Where it sits in a run: ``gex build-db`` calls :func:`reconcile` for every
test that has a depth, of every borehole result, of an AGS file or of a PDF
log (``db/boreholes.py``): its count and refusal are the ``n_value`` and the
``refusal`` of the table ``spt_test``. In the ``spt`` stage, the AGS miner
calls it too, to compare tests as the database will; the AGS miner and
``pdf_log.py`` call :func:`says_refused`. This file reads the drives of
``increments.py``.

When you would change it: when a file writes a refusal or a count in words
that are not read, or a rule of the count is decided otherwise.

Be careful: a change here changes what the next ``gex build-db`` stores, even
from results extracted before. ``_A_LENGTH`` and ``_A_REFUSAL_NAMED`` of
``pdf_log.py`` copy parts of ``_SAYS_REFUSED``: change them together. The
database side imports this file (``tests/db/test_layers.py`` allows it), so
it must not import a miner.
"""

import itertools
import math
import re
from dataclasses import dataclass

from geotech_extract.borehole import increments
from geotech_extract.cells import holds_something
from geotech_extract.db import shape

# _A_LENGTH and _A_REFUSAL_NAMED in geotech_extract/borehole/pdf_log.py copy
# parts of this pattern, for the other lines of a test in a PDF log: change
# them together, or a new word of refusal is read in one place and missed in
# the other.
_SAYS_REFUSED = re.compile(
    r"refus|\bref\b|=\s*r\b|^\s*r\s*$"
    r"|bounc|\d\s*\+(?!\s*\d)|[>≥]\s*=?\s*\d(?!\d*(?:\.\d+)?\s*%)"
    r"|(?:for|/)\s*(?!(?:300|450)\s*mm)\d+\s*mm",
    re.IGNORECASE,
)
"""Words that tell a test the ground stopped: a refusal by name (``refus``,
``ref``, ``R`` after an equals sign or alone) or a word of bouncing; a count
"or more" (a plus after a figure, not one between two figures, which adds
increments up; a sign "more than" before a figure that is no percentage,
as of a hammer's energy: a ">" before no figure is none); and blows given
for a length in millimetres that is not the 300 mm of a whole main drive
nor the 450 mm of a whole test."""
_DENIED = re.compile(
    r"\b(?:no|not|non)[\s-]*(?:refus\w*|ref\b|bounc\w*)", re.IGNORECASE
)
"""A word of refusal or of bouncing that "no", "not" or "non" denies,
standing directly before it with spaces, a hyphen or nothing between ("no
refusal", "not  bouncing", "non-refusal", "nonrefusal", "no ref"): it
tells no refusal. A denial after the word ("refusal not reached") or
parted from it by another sign ("no. refusal") is not read as one."""

_INCREMENTS_REPORTED = re.compile(
    r"\s*(?P<blows>\d+(?:\s*[/,]+\s*\d+)*)\s*,?"
    r"\s*(?:N\s*[=-]\s*(?P<n_value>\d+)\s*)?"
    r"(?:\(\s*rods?\s+weight\s*\)\s*)?",
    re.IGNORECASE,
)
"""A reported result that gives a test by the blows of its increments, and
nothing else: figures parted by slashes and commas (``2/3//4/5/6/7,``,
``2,3,4,5,6,7``), then perhaps the N value they come to (``N=22``,
``N-22``) and a note that the sampler went under the weight of the rods."""
_THE_END_OF_THE_SEATING_DRIVE = "//"
"""What parts the seating drive from the main drive in a reported result
(``2/3//4/5/6/7``, ``1//2/3/4/5``)."""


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
        Whether they name a refusal or a bouncing (one that "no", "not" or
        "non" denies, standing directly before it, does not count: see
        ``_DENIED``), give a count "or more" (a plus after it, or a sign
        "more than" before it, not before a percentage), or give blows for
        a length in millimetres that is not the 300 mm of a whole main
        drive nor the 450 mm of a whole test: the words :func:`reconcile`
        takes for a refusal.
    """
    return _SAYS_REFUSED.search(_DENIED.sub(" ", text)) is not None


def _reported_n_value(reported: object) -> int | None:
    """Read the N value from a reported result that gives the increments.

    Parameters
    ----------
    reported : object
        What the file reports in words.

    Returns
    -------
    int or None
        The blows of the main drive, where the result is wholly the blows of
        the test's increments in a form the files are seen to use: six
        figures with two slashes after the second (two of seating and four
        of the main drive, each read as of 75 mm, as six increments without
        penetrations are: see
        :func:`geotech_extract.borehole.increments.read_drive`); five with
        two slashes after the first (a seating drive of 150 mm in one figure
        and four); or six without two slashes whose stated N value is that
        of the last four. An N value it states must be theirs. None for any
        other result, and for a test that the ground stopped at 50 blows
        (``increments.BLOWS_OF_A_REFUSAL``): in its seating drive, or before
        its last increment, nothing being driven after (``25/25//0/0/0/0``,
        ``2/3//25/25/0/0``). Such a test has no N value; the text does not
        show where the drive stopped, so it is no refusal either unless its
        words tell one.
    """
    if not isinstance(reported, str):
        return None
    form = _INCREMENTS_REPORTED.fullmatch(reported)
    if form is None:
        return None
    blows = [int(figure) for figure in re.findall(r"\d+", form["blows"])]
    partings = re.split(r"\d+", form["blows"])[1:-1]
    seating_ends = [
        place
        for place, parting in enumerate(partings, start=1)
        if _THE_END_OF_THE_SEATING_DRIVE in parting
    ]
    stated = None if form["n_value"] is None else int(form["n_value"])
    if len(blows) == 6 and (
        seating_ends == [2] or (not seating_ends and stated is not None)
    ):
        seating, drive = 2, increments.read_drive(blows, ())
    elif len(blows) == 5 and seating_ends == [1]:
        seating, drive = 1, increments.read_drive(blows, (150, 75, 75, 75, 75))
    else:
        return None
    if drive is None or drive.n_value is None:
        return None
    if stated is not None and stated != drive.n_value:
        return None
    if sum(blows[:seating]) >= increments.BLOWS_OF_A_REFUSAL:
        return None
    so_far = list(itertools.accumulate(blows))
    stopped = next(
        (
            place
            for place, total in enumerate(so_far)
            if total >= increments.BLOWS_OF_A_REFUSAL
        ),
        len(blows),
    )
    if stopped < len(blows) - 1 and not any(blows[stopped + 1 :]):
        return None
    return drive.n_value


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
        Whether the words of any of them tell a refusal (see
        :func:`says_refused`). A number is not words.
    """
    for cell in written:
        if cell is None or isinstance(cell, int | float):
            continue
        if says_refused(str(cell)):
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

        - A main drive whose file's words give 50 or more beside fewer
          blows (``increments.COUNT_NOT_TOLD``) has no N value and no
          refusal: the file does not let the count be known.
        - A main drive that stopped short has no N value (also where its
          row does not tell its blows, ``increments.SHORT_NOT_TOLD``). It
          was refused in the main drive if its blows or a total reach 50,
          or the words tell a refusal; otherwise nothing says why it
          stopped.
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
          where the file gives no blows. Where the miner holds neither
          (the file gives none, or one the miner does not take), the N
          value of a reported result that is wholly the blows of the
          test's increments (see :func:`_reported_n_value`); none for a
          result of any other form.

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

    if outcome == increments.COUNT_NOT_TOLD:
        return Count(None, None)
    if outcome in (increments.SHORT, increments.SHORT_NOT_TOLD):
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
    if not (holds_something(main) or holds_something(nval)):
        return Count(_reported_n_value(reported), None)
    return Count(total, None)
