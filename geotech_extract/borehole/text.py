"""What both borehole miners read in text: the hammer's label, its figure, the soil types.

:func:`hammer_label` finds where a text names the efficiency of the SPT
hammer, and :func:`nearest_percentage` the figure that stands nearest it.
:func:`extract_soil_report` reads the soil types that a description names in
capitals, such as ``SAND`` in "Silty SAND".

Where it sits in a run: in the ``spt`` stage, the AGS miner
(``ags_miner._geology``, ``ags_miner._efficiency_in_text``), the PDF miner
(``miner.get_ratio_near``) and ``pdf_log.py`` call these functions.
``results.py`` keeps only the soil types of ``SOIL_TYPES``, which are the
words of the table ``soil_layer_type`` (``SOIL_TYPES`` of ``db/shape.py``).

When you would change it: when a log names the hammer's efficiency in other
words, or writes a soil type beside a sign that is not read. A new soil type
goes into ``db/shape.py``, and the Vs30 settings then need its unit weights
(``soil_unit_weights_kn_per_m3``).

Be careful: the database side loads this file through ``results.py``, so it
imports only ``db/shape.py`` and the standard library.
"""

import re
from collections.abc import Sequence

from geotech_extract.db import shape

# What a log calls the efficiency of its SPT hammer.
LABEL_RE = re.compile(r"\b(ratio|efficien(t|cy)|hammer\s+energy)\b", re.IGNORECASE)
# A label is the hammer's only if one of these words stands near it: "ratio"
# alone is also an area ratio, a friction ratio, a pore pressure ratio or a
# "high ratio of broken faces" in a soil description.
_HAMMER_RE = re.compile(r"energ|enery|hammer|efficien", re.IGNORECASE)
# How far before and after the label, in characters, such a word may stand.
_HAMMER_WORD_WITHIN = (40, 20)
SOIL_TYPES = frozenset(soil.upper() for soil in shape.SOIL_TYPES)
"""The names of the soil types, as a log writes them."""

# A run of capitals that no letter touches.
_LETTER = r"[^\W\d_]"
_IN_CAPITALS = re.compile(rf"(?<!{_LETTER})[A-Z]+(?!{_LETTER})")
# Signs that join a soil type to the word beside it as a space does: a comma,
# stop, colon or semicolon with no space after it ("CLAY,with"), a slash
# ("SILT/CLAY"), a hyphen or dash ("CLAY-SILT", "TOPSOIL- "), an ampersand
# or a plus, an ellipsis, a "<" or ">" (as of markup: "<br>SAND") and the
# character some PDFs put for a space. Any other sign beside a type leaves it unread: a question mark
# (a doubt), an equals sign (the key of a log: "TS=TOPSOIL"), a quote (a
# remark: recovered as "GRAVEL"), a figure.
_JOINING = frozenset(",.;:/&+<>\u2026\x00")
_HYPHENS = frozenset("-\u2010\u2011\u2013\u2014")
_OPENING, _CLOSING = "([{", ")]}"
# The word that a hyphen joins to a type after it.
_WORD_AFTER_A_HYPHEN = re.compile(rf"({_LETTER}+)")
# The rest of a word broken at the end of a line after a hyphen ("SAND-"
# then "STONE"), the space or the end of the line between.
_REST_OF_A_BROKEN_WORD = re.compile(rf"\s+([A-Z]+)(?!{_LETTER})")
# Words before a bracket that give a layer only by reference to the layer
# above or by its kind, so that the bracket gives its material: "As above
# (sandy SILT)", "FILL (silty SAND): ...", "Organic topsoil (clayey SILT)".
_BY_REFERENCE_OR_KIND = re.compile(
    r"\W*(?:as\s+(?:per\s+)?above|similar\s+(?:to\s+)?above|as\s+before"
    r"|(?:organic\s+)?topsoil|fill|made\s+ground)\W*",
    re.IGNORECASE,
)
# Words of doubt or of the recovery of a core: a bracket of a text that has
# them gives no type ("No recovery (dense GRAVEL)", "Recovered as (SAND)").
_DOUBT_OR_RECOVERY = re.compile(
    r"\?|\bpossibl|\bprobabl|\brecover|\bcore\s+loss", re.IGNORECASE
)


def hammer_label(text: str) -> re.Match[str] | None:
    """Find where a text names the efficiency of an SPT hammer.

    Parameters
    ----------
    text : str
        The text of one text object of a PDF page, or of a whole AGS file.

    Returns
    -------
    re.Match[str] | None
        The first label of an efficiency or a ratio that a word near it
        says is the hammer's, or None if the text has none.

    """
    before, after = _HAMMER_WORD_WITHIN
    for label in LABEL_RE.finditer(text):
        near = text[max(0, label.start() - before) : label.end() + after]
        if _HAMMER_RE.search(near):
            return label
    return None


def nearest_percentage(
    matches: Sequence[re.Match[str]], label: re.Match[str]
) -> tuple[float, int] | None:
    """Find the percentage that stands nearest the label of a hammer efficiency.

    Parameters
    ----------
    matches : Sequence[re.Match[str]]
        The percentages found in a text, each with its figure as its first
        group.
    label : re.Match[str]
        The label of the efficiency in the same text (see
        :func:`hammer_label`).

    Returns
    -------
    tuple[float, int] or None
        The figure of the percentage nearest the label, without the spaces
        in it, and how far it stands from the label: the larger of the
        distances between their starts and between their ends (a Hausdorff
        distance between the two spans), in characters. Of equally near
        percentages, the first. None if there is none.
    """
    if not matches:
        return None

    def distance(match: re.Match[str]) -> int:
        return max(
            abs(match.start(0) - label.start(0)), abs(match.end(0) - label.end(0))
        )

    nearest = min(matches, key=distance)
    return float(nearest.group(1).replace(" ", "")), distance(nearest)


def _in_brackets(description: str) -> list[bool]:
    """Tell, for each character of a text, whether it stands in brackets.

    Parameters
    ----------
    description : str
        A text.

    Returns
    -------
    list[bool]
        For each character, whether a bracket opens before it that does not
        close before it; one that never closes holds the rest of the text.
    """
    level, inside = 0, []
    for character in description:
        if character in _CLOSING:
            level = max(0, level - 1)
        inside.append(level > 0)
        if character in _OPENING:
            level += 1
    return inside


def _word_around(description: str, start: int, end: int) -> str:
    """Give the word, between spaces, that a stretch of a text stands in.

    Parameters
    ----------
    description : str
        A text.
    start, end : int
        Where the stretch begins and ends.

    Returns
    -------
    str
        The stretch with the characters before and after it up to a space
        or an end of the text.
    """
    while start > 0 and not description[start - 1].isspace():
        start -= 1
    while end < len(description) and not description[end].isspace():
        end += 1
    return description[start:end]


def _joins(sign: str, *, after: bool) -> bool:
    """Tell a character beside a soil type that leaves it a word of its own.

    Parameters
    ----------
    sign : str
        The character before or after the type; empty at an end of the text.
    after : bool
        Whether it stands after the type.

    Returns
    -------
    bool
        Whether it is a space, an end of the text, a sign that joins words
        (see ``_JOINING`` and ``_HYPHENS``), or a bracket that opens after the
        type or closes before it.
    """
    return (
        not sign
        or sign.isspace()
        or sign in _JOINING
        or sign in _HYPHENS
        or sign in (_OPENING if after else _CLOSING)
    )


def _named_in_brackets(description: str) -> set[str]:
    """Read the soil types of a description that names none outside brackets.

    Parameters
    ----------
    description : str
        A text in which no soil type is read outside brackets.

    Returns
    -------
    set[str]
        The types of each bracket that gives the layer's own material: a
        bracket after words that give the layer only by reference to the
        layer above or by its kind (see ``_BY_REFERENCE_OR_KIND``). None
        where the text speaks of doubt or of recovery (see
        ``_DOUBT_OR_RECOVERY``). A label in brackets ("Organic silt
        (TOPSOIL)", "[TOPSOIL]") is not read, whatever its case: it is as
        often the name of a unit beside the log, or a note, as the layer's
        type.
    """
    if _DOUBT_OR_RECOVERY.search(description):
        return set()
    inside = _in_brackets(description)
    found: set[str] = set()
    place = 0
    while place < len(description):
        if inside[place] or description[place] not in _OPENING:
            place += 1
            continue
        close = next(
            (at for at in range(place + 1, len(description)) if not inside[at]),
            len(description),
        )
        if _BY_REFERENCE_OR_KIND.fullmatch(description[:place]):
            found |= extract_soil_report(description[place + 1 : close])
        place = close + 1
    return found


def extract_soil_report(description: str) -> set[str]:
    """Extract soil types mentioned in a description.

    A log writes the names of its soils in capitals ("Silty SAND"); a name
    in lower case or with only its first letter in capitals is not read. A
    name is read where it stands as a word of its own: between spaces or the
    ends of the text, or joined to the word beside it by a sign that joins
    the words of a description ("SILT/CLAY", "CLAY-SILT", "CLAY,with",
    "<br>SAND", "TOPSOIL(organic silt)", "(soft)SAND"): see ``_JOINING``,
    ``_HYPHENS`` and :func:`_joins`. It is not read where a hyphen
    joins it to a word after it that is no soil type ("SAND-sized": a size,
    not the soil of the layer), nor where it is the first half of a type
    broken at the end of a line ("SAND- STONE"), nor beside any other sign
    ("BASALT?", "TS=TOPSOIL", a quote). In brackets, which hold a note of
    the log (the unit or origin of a layer, the soil a weathered rock is
    recovered as), a name is read only as a word between spaces with
    nothing at its ends but a comma, stop, colon or semicolon ("( SAND )",
    "(dense SAND with silt)"; not "(fine SAND,grey)"). Where the
    description names no soil type outside brackets, a bracket after words
    that give the layer by reference or by its kind ("As above (sandy
    SILT)") is read as well, unless the text speaks of doubt or recovery;
    a label in brackets ("(TOPSOIL)") is not (see
    :func:`_named_in_brackets`).

    Parameters
    ----------
    description : str
        The input text to search for soil types.

    Returns
    -------
    set[str]
        A set of identified soil types from the input.

    """
    inside = _in_brackets(description)
    found = set()
    for name in _IN_CAPITALS.finditer(description):
        soil = name.group()
        if soil not in SOIL_TYPES:
            continue
        start, end = name.span()
        if inside[start]:
            if _word_around(description, start, end).strip(",.;:") == soil:
                found.add(soil)
            continue
        before = description[start - 1] if start else ""
        after = description[end] if end < len(description) else ""
        if not (_joins(before, after=False) and _joins(after, after=True)):
            continue
        if after in _HYPHENS:
            joined = _WORD_AFTER_A_HYPHEN.match(description, end + 1)
            if joined is not None and joined.group() not in SOIL_TYPES:
                continue
            rest = _REST_OF_A_BROKEN_WORD.match(description, end + 1)
            if rest is not None and soil + rest.group(1) in SOIL_TYPES:
                # The first half of a type broken at the end of a line.
                continue
        found.add(soil)
    return found or _named_in_brackets(description)
