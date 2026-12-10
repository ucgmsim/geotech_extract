"""Read numbers, depths and levels out of the text of a cell.

Pure functions of text, which the reader of the values beside a CPT trace
(:mod:`geotech_extract.cpt.supplemental`) applies to the cells of a sheet:
a number with its unit, the depth that words state, a level, a collapse,
the kind of level an origin names, and a label written with its value.

Where it sits in a run: in the ``cpt`` stage, the reader of
``supplemental.py`` calls these functions on the cells of each sheet.
``supplemental_choice.choose`` reads the written value of a refused finding
with ``_number``, so this file runs in ``gex curate`` too. This file reads
the words and labels of ``supplemental_labels.py``, and the units of
``names.py``.

When you would change it: when a cell writes a number, a depth or a level
in a form that is not read, as ``supplemental_unread.csv`` of
``results/supplemental_values/`` shows. A new label or word goes into
``supplemental_labels.py`` (docs/tasks/add-a-column-name-or-layout.md).

Be careful: most names here begin with an underscore, but other files use
them since ``supplemental.py`` was split in commit cac6e9b.
``supplemental.py`` imports twelve of them, and ``supplemental_choice.py``
imports ``_number``. A change to one of them changes what those files read.
"""

import math
import re

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.names import conversion_note, length_factor
from geotech_extract.cpt.supplemental_labels import (
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    Label,
)

# No level, no predrill and no collapse is deeper than this.
_DEEPEST_M = 100.0
# No label is longer than this: a colon further into a cell closes none.
_LONGEST_LABEL = 80
# A number alone in a cell, with or without its unit.
_NUMBER_ALONE = re.compile(
    r"^[:=@]?\s*([-+]?\s?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*"
    r"(mm|cm|m|metres?|meters?|mbgl|m\s?bgl|m ?[.,]?b[.,]g[.,]l\.?)?\.?"
    r"(?:\s*(?:bgl|below ground(?: level)?))?$",
    re.IGNORECASE,
)
_UNIT_FACTORS = {unit: length_factor(unit) for unit in ("mm", "cm", "m")}
_CONVERTED = {unit: conversion_note(unit, "m") for unit in ("mm", "cm")}
_SEPARATORS = ":="
_A_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_A_DEPTH = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*(mm|cm|m)?\b")
# A number that follows a label after a space ("GWL 1.93m").
_NUMBER_AFTER_A_SPACE = re.compile(r"\s[-+]?\d")
# The quantities whose label may hold its number after a space.
_NUMBERS = (GROUNDWATER_LEVEL, PREDRILL_DEPTH, CONE_AREA_RATIO, COLLAPSE_DEPTH)


def _number(cell: object) -> tuple[float, str] | None:
    """Read a cell as a number alone, with or without its unit.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    tuple[float, str] or None
        The number, and the unit written with it (``mm``, ``cm``, ``m`` or
        empty); None if the cell holds anything else.
    """
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int | float):
        return (float(cell), "") if math.isfinite(cell) else None
    if not isinstance(cell, str):
        return None
    text = cell.strip()
    try:
        value = float(text)
    except ValueError:
        found = _NUMBER_ALONE.match(text)
        if found is None:
            return None
        value = float(found.group(1).replace(" ", "").replace(",", "."))
        return value, _unit_of(found.group(2))
    return (value, "") if math.isfinite(value) else None


def _unit_of(written: str | None) -> str:
    """Name the unit written with a number.

    Parameters
    ----------
    written : str or None
        The unit as a pattern found it.

    Returns
    -------
    str
        ``mm``, ``cm`` or ``m``; empty for none.
    """
    if not written:
        return ""
    unit = written.lower()
    return unit if unit in ("mm", "cm") else "m"


def _kind_of_an_origin(text: str) -> str | None:
    """Say what the cell of an origin says of its level.

    Parameters
    ----------
    text : str
        The words of the cell, their white space as single spaces.

    Returns
    -------
    str or None
        The kind of level the words name, wherever in the cell they stand:
        estimated, assumed, or measured (also for water that stands at the
        surface). ``not given`` for an origin that is unknown: its level is
        none. Empty for an origin that is not given, which leaves the level
        a stated one. None for words that are not understood, or that say
        the level was not measured.
    """
    words = text.lower()
    if labels.SAYS_ESTIMATED.search(words):
        return labels.ESTIMATED
    if labels.SAYS_ASSUMED.search(words):
        return labels.ASSUMED
    if labels.NEGATED.search(words):
        return None
    if labels.ORIGIN_UNKNOWN.search(words):
        return labels.NOT_GIVEN
    if words in labels.NO_VALUE_WORDS:
        return ""
    if labels.SAYS_MEASURED.search(words) or labels.AT_THE_SURFACE.search(words):
        return labels.MEASURED
    return None


def _one_depth_among(words: str) -> tuple[float, str] | None:
    """Read the one depth that stands among words.

    Parameters
    ----------
    words : str
        Words in the place of a depth, in lower case (``0.2 concrete cut``,
        ``vacuum cleared top 1.5m``).

    Returns
    -------
    tuple[float, str] or None
        The number and the unit written with it, if the words hold one
        number and no other digits; else None.
    """
    if len(_A_NUMBER.findall(words)) != 1:
        return None
    found = _A_DEPTH.search(words)
    if found is None:
        return None
    return float(found.group(1)), _unit_of(found.group(2))


def _label_with_its_value(text: str) -> tuple[Label, str, str] | None:
    """Split a cell that holds a label and its value.

    Parameters
    ----------
    text : str
        The text of a cell, its white space as single spaces.

    Returns
    -------
    tuple[Label, str, str] or None
        What the label says, the label as written and the value as written
        (``GWL: 1.5m``, ``Pre drill depth: 0.70``, ``GWL 1.93m``); None if
        the cell does not begin with a known label that is followed by a
        colon or an equals sign, or by a space and a number.
    """
    head = text[: _LONGEST_LABEL + 1]
    for at, character in enumerate(head):
        if character not in _SEPARATORS:
            continue
        label = labels.LABELS.get(labels.as_listed(text[:at]))
        if label is not None:
            return label, text[:at].strip(), text[at + 1 :].strip(" ;")
    for found in _NUMBER_AFTER_A_SPACE.finditer(head):
        label = labels.LABELS.get(labels.as_listed(text[: found.start()]))
        rest = text[found.start() :].strip()
        if label is not None and label.quantity in _NUMBERS and _number(rest):
            return label, text[: found.start()].strip(), rest
    return None


def _depth_in_words(
    found: re.Match[str], alone: bool, at: int = 1
) -> tuple[float, str] | None:
    """Read the depth a pattern found in words.

    Parameters
    ----------
    found : re.Match[str]
        A match with a group for the number and, after it, one for its
        unit, if it has one.
    alone : bool
        Whether the words stand in the place of a groundwater level, where
        a number without a unit is in metres. Elsewhere such a number is
        read only if it is written with a decimal point (``Collapsed
        1.03``): a whole number may count anything.
    at : int, optional
        Which group of the match is the number.

    Returns
    -------
    tuple[float, str] or None
        The depth in metres, its sign dropped, and a note of its
        conversion; None for a whole number without a unit in a remark,
        and for a depth deeper than any sounding.
    """
    unit = _unit_of(found.group(at + 1))
    if not unit and not alone and "." not in found.group(at):
        return None
    depth = abs(float(found.group(at).replace(" ", ""))) * _UNIT_FACTORS[unit or "m"]
    if depth >= _DEEPEST_M:
        return None
    return depth, _CONVERTED.get(unit, "")


def _collapse_depth(words: str, alone: bool) -> tuple[float, str] | None:
    """Read the depth at which words say a hole collapsed.

    Parameters
    ----------
    words : str
        The words, in lower case.
    alone : bool
        Whether the words stand in the place of a groundwater level.

    Returns
    -------
    tuple[float, str] or None
        The depth in metres and a note of its conversion; None if the
        words give no depth.
    """
    if labels.COLLAPSE_AT_THE_SURFACE.search(words):
        return 0.0, ""
    for pattern in (labels.COLLAPSE_DEPTH_AFTER, labels.COLLAPSE_DEPTH_BEFORE):
        found = pattern.search(words)
        if found is not None:
            return _depth_in_words(found, alone)
    return None


def _level_in_words(words: str, alone: bool) -> tuple[tuple[float, str], str] | None:
    """Read the groundwater level that words state.

    Parameters
    ----------
    words : str
        The words, in lower case.
    alone : bool
        Whether the words stand in the place of a groundwater level: there
        a number may follow the word that says it was measured, with no
        word for the water.

    Returns
    -------
    tuple[tuple[float, str], str] or None
        The level in metres below the ground with a note of its
        conversion, and the sentences that may say how it was got; None if
        the words state none. A number is a level only where it follows
        its word, in the same sentence, and the sentence does not say that
        no level was got.
    """
    # The depth of a collapse is no level, though the hole was dipped.
    for pattern in (
        labels.COLLAPSE_DEPTH_AFTER,
        labels.COLLAPSE_DEPTH_BEFORE,
        labels.COLLAPSE_AT_THE_SURFACE,
    ):
        words = pattern.sub(" ", words)
    sentences = [
        sentence
        for sentence in labels.SENTENCE_END.split(words)
        if labels.NEGATED.search(sentence) is None
    ]
    patterns = labels.LEVEL_IN_WORDS
    if alone:
        patterns = (
            *patterns,
            labels.LEVEL_AFTER_MEASURED,
            labels.LEVEL_BEFORE_THE_WATER,
            labels.LEVEL_WHERE_WATER_WAS_MET,
        )
    for sentence in sentences:
        for pattern in patterns:
            found = pattern.search(sentence)
            if found is None:
                continue
            depth = _depth_in_words(found, alone=False)
            if depth is not None:
                return depth, " ".join(sentences)
    return None
