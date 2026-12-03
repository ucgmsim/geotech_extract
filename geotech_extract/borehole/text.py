"""What both borehole miners read in text: the hammer's label, its figure, the soil types."""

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


def extract_soil_report(description: str) -> set[str]:
    """Extract soil types mentioned in a description.

    Parameters
    ----------
    description : str
        The input text to search for soil types.

    Returns
    -------
    set[str]
        A set of identified soil types from the input.

    """
    return {word.strip(",.;:") for word in description.split()} & SOIL_TYPES
