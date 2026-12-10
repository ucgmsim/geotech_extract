"""Compare the names of soundings and boreholes; write the stored name of a sheet.

A name such as ``SCPT-01`` or ``BH04`` is read as labels: letters, then a
number. :func:`sounding_relation` says whether two names are of the same
sounding. :func:`sheet_relation` is stricter, and says whether a sheet of a
workbook, or a location of an AGS file, is of the sounding that its record's
investigation names.

Where it sits in a run: in ``gex extract``, the velocity and dilatometer
stages (``velocity.run``, ``dilatometer.run``) tie each profile and test to
the record's sounding with it. In ``gex curate``, ``curate.identical`` and
``curate.near`` keep apart two records whose names conflict. The CPT stage
(``cpt.grids``) and ``gex build-db`` (``db.soundings``) write the name of a
sheet with :func:`stored_sheet_name`.

When you would change it: when the source files hold a form of a name that
these rules read wrongly.

Be careful: the words of a match (``matched``, ``only``, ``unmatched``) are
stored in the databases. ``curate.identical`` and ``curate.near`` compare
the answer of :func:`sounding_relation` with the word ``"conflicts"`` as
written: keep the words ``agrees``, ``conflicts`` and ``neutral``.
``tests/test_sounding_names.py`` pins both sets of words and each rule.
"""

import itertools
import re
from collections.abc import Iterable

AGREES, CONFLICTS, NEUTRAL = "agrees", "conflicts", "neutral"
"""What one name says of the sounding another names (see :func:`sounding_relation`)."""
MATCHED, ONLY, UNMATCHED = "matched", "only", "unmatched"
SOUNDING_MATCHES = (MATCHED, ONLY, UNMATCHED)
"""How a profile or a test that is taken is known to be of its record's
sounding (see :func:`sounding_match`), as the databases store it."""

_TOKEN = re.compile(r"[a-z]+|\d+")
# What may stand between two numbers of one label, and between its last
# number and its suffix.
_JOINERS = frozenset({"_", "-"})
# A sheet named with a number alone. One or two digits may as well be the
# place of the sheet in its workbook as the number of a sounding, and say
# nothing.
_BARE_NUMBER = re.compile(r"\s*(\d{3,})[_-]?([a-z])?\s*")

type _Identity = tuple[tuple[int, ...], str]
"""What tells one sounding of a label from another: its numbers and suffix."""


def _sounding_labels(name: str) -> dict[str, set[str]]:
    """Find the labels of soundings in a name.

    Parameters
    ----------
    name : str
        The name of a sheet or of an investigation.

    Returns
    -------
    dict[str, set[str]]
        For each run of letters that is followed by a number, in lower
        case, the numbers that follow it, without leading zeros: ``SCPT-01``
        gives ``{"scpt": {"1"}}``.
    """
    tokens = _TOKEN.findall(name.lower())
    labels: dict[str, set[str]] = {}
    for letters, number in itertools.pairwise(tokens):
        if letters.isalpha() and number.isdigit():
            labels.setdefault(letters, set()).add(str(int(number)))
    return labels


def sounding_relation(name: str | None, other_name: str | None) -> str:
    """Say whether two names are of the same sounding or borehole.

    The names are compared by their labels: letters followed by a number,
    such as ``SCPT-01``, ``sCPT1``, ``SCPT7006`` or ``BH04``. A name is that
    of a sheet of a workbook or of an investigation.

    Parameters
    ----------
    name : str or None
        One name.
    other_name : str or None
        The other name.

    Returns
    -------
    str
        ``conflicts`` if some letters of a label are in both names but with
        no number in common, as in ``SCPT7006_Seismic Data`` and
        ``SCPT7007``, ``BH04`` and ``BH05``, or ``AU22-DC-SCPT002`` and
        ``AU22-DC-SCPT001`` (which share a project code): the names are of
        different soundings. ``agrees`` if the names share label letters and
        every shared one has a number in common, as ``SCPT-01`` and
        ``sCPT1`` do. ``neutral`` if the names have no label letters in
        common, or one of them is missing.
    """
    return _compared(_sounding_labels(name or ""), _sounding_labels(other_name or ""))


def _compared[T](labels: dict[str, set[T]], other_labels: dict[str, set[T]]) -> str:
    """Say what the labels of two names say of their soundings.

    Parameters
    ----------
    labels : dict[str, set[T]]
        The labels of one name: for each run of letters, what tells one of
        its soundings from another.
    other_labels : dict[str, set[T]]
        The labels of the other name, of the same kind.

    Returns
    -------
    str
        ``NEUTRAL`` if the names share no letters of a label; ``CONFLICTS``
        if, for some letters they share, they have nothing in common;
        ``AGREES`` otherwise.
    """
    shared_letters = labels.keys() & other_labels.keys()
    if not shared_letters:
        return NEUTRAL
    if any(not labels[letters] & other_labels[letters] for letters in shared_letters):
        return CONFLICTS
    return AGREES


def _whole_labels(name: str) -> dict[str, set[_Identity]]:
    """Find the labels of soundings in a name, each with all its numbers.

    Parameters
    ----------
    name : str
        The name of a sheet or of an investigation.

    Returns
    -------
    dict[str, set[_Identity]]
        For each run of letters that is followed by a number, in lower
        case, what follows it: the number, every further number joined to
        the one before by ``_`` or ``-`` alone, and the suffix. The suffix
        is one letter that follows the last number directly or after ``_``
        or ``-``, is not part of a longer run of letters and is not itself
        followed by a number; it is empty if there is none. Numbers are
        without leading zeros: ``SDMT18_101A`` gives
        ``{"sdmt": {((18, 101), "a")}}``.
    """
    text = name.lower()
    found = list(_TOKEN.finditer(text))
    tokens = [match.group() for match in found]
    # What stands between each token and the next.
    gaps = [text[one.end() : other.start()] for one, other in itertools.pairwise(found)]
    # Padded, so that the two places after the last token can be asked about.
    is_number = [*(token.isdigit() for token in tokens), False, False]

    labels: dict[str, set[_Identity]] = {}
    place = 0
    while place < len(tokens) - 1:
        if not tokens[place].isalpha() or not is_number[place + 1]:
            place += 1
            continue
        last = place + 1
        numbers = [int(tokens[last])]
        while is_number[last + 1] and gaps[last] in _JOINERS:
            last += 1
            numbers.append(int(tokens[last]))
        suffix = ""
        if (
            last + 1 < len(tokens)
            and tokens[last + 1].isalpha()
            and len(tokens[last + 1]) == 1
            and gaps[last] in {"", *_JOINERS}
            and not is_number[last + 2]
        ):
            suffix = tokens[last + 1]
        labels.setdefault(tokens[place], set()).add((tuple(numbers), suffix))
        place = last + 1
    return labels


def sheet_relation(sheet_name: str | None, investigation_name: str | None) -> str:
    """Say whether a sheet is of the sounding its record's investigation names.

    The rule is stricter than :func:`sounding_relation`: a label is taken
    with all its numbers and its suffix, so that ``SDMT18_103`` is not the
    sounding ``SDMT18_101A``, nor ``SDMT-211`` the sounding ``sDMT211A``. It
    is for matching a sheet of a workbook, or a location of an AGS file, to
    the investigation of the record it was filed under.

    Parameters
    ----------
    sheet_name : str or None
        The name of the sheet, or of the location within a file.
    investigation_name : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    str
        ``agrees``, ``conflicts`` or ``neutral``, as
        :func:`sounding_relation` gives them, with the whole of a label
        compared: its letters, every number joined by ``_`` or ``-``, and a
        one-letter suffix. A sheet named with nothing but a number of three
        or more digits and at most a one-letter suffix (``1047``,
        ``1079b``) is compared with the numbers and suffixes of the
        investigation's labels whatever their letters: it ``agrees`` if one
        of them is the same, ``conflicts`` if the investigation has labels
        and none is, and is ``neutral`` if the investigation has no label.
        A sheet named with a shorter number alone (``2``) is ``neutral``.
    """
    investigation_labels = _whole_labels(investigation_name or "")
    bare_number = _BARE_NUMBER.fullmatch((sheet_name or "").lower())
    if bare_number is not None:
        if not investigation_labels:
            return NEUTRAL
        identity = ((int(bare_number[1]),), bare_number[2] or "")
        if any(identity in found for found in investigation_labels.values()):
            return AGREES
        return CONFLICTS
    return _compared(_whole_labels(sheet_name or ""), investigation_labels)


def sounding_match(
    names: Iterable[str | None], investigation_name: str | None, *, alone: bool
) -> str | None:
    """Say how a profile or a test is known to be of its record's sounding.

    Parameters
    ----------
    names : Iterable[str or None]
        The names that may say whose it is, in the order they are asked: the
        name of its sheet or of its location in a file, then any other its
        file gives it.
    investigation_name : str or None
        The name the index gives the record's investigation.
    alone : bool
        Whether no other of its file is taken, by its stage's count.

    Returns
    -------
    str or None
        None, for another sounding's, if the first name that says anything
        conflicts with the investigation's (see :func:`sheet_relation`);
        ``MATCHED`` if it agrees; where no name says anything, ``ONLY`` if
        it is alone and ``UNMATCHED`` if not.
    """
    for name in names:
        relation = sheet_relation(name, investigation_name)
        if relation == CONFLICTS:
            return None
        if relation == AGREES:
            return MATCHED
    return ONLY if alone else UNMATCHED


def stored_sheet_name(name: str) -> str:
    """Write the name of a worksheet as the sheets of a CPT record are named.

    Parameters
    ----------
    name : str
        The name of a worksheet, as its workbook has it.

    Returns
    -------
    str
        The name with every hyphen as an underscore: ``CPT-01`` is
        ``CPT_01``.
    """
    return name.replace("-", "_")
