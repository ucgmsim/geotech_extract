"""Compare the names of soundings and boreholes by their labels."""

import itertools
import re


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
    tokens = re.findall(r"[a-z]+|\d+", name.lower())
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
    labels = _sounding_labels(name or "")
    other_labels = _sounding_labels(other_name or "")
    shared_letters = labels.keys() & other_labels.keys()
    if not shared_letters:
        return "neutral"
    if any(not labels[letters] & other_labels[letters] for letters in shared_letters):
        return "conflicts"
    return "agrees"
