"""Data structures used in borehole SPT extraction."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.constants import SOIL_TYPE_TO_ID

# What a log calls the efficiency of its SPT hammer.
LABEL_RE = re.compile(r"\b(ratio|efficien(t|cy)|hammer\s+energy)\b", re.IGNORECASE)
# A label is the hammer's only if one of these words stands near it: "ratio"
# alone is also an area ratio, a friction ratio, a pore pressure ratio or a
# "high ratio of broken faces" in a soil description.
_HAMMER_RE = re.compile(r"energ|enery|hammer|efficien", re.IGNORECASE)
# How far before and after the label, in characters, such a word may stand.
_HAMMER_WORD_WITHIN = (40, 20)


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
    soil_types = set(SOIL_TYPE_TO_ID.keys())

    return soil_types & {word.strip(",.;:") for word in description.split()}


@dataclass
class TextObject:
    """Represents a text object with positional and textual data.

    Attributes
    ----------
    y0 : float
        The lower y-coordinate of the text object.
    y1 : float
        The upper y-coordinate of the text object.
    x0 : float
        The left x-coordinate of the text object.
    x1 : float
        The right x-coordinate of the text object.
    text : str
        The textual content of the object.

    """

    y0: float
    y1: float
    x0: float
    x1: float
    text: str

    @property
    def yc(self) -> float:
        """float: The vertical centre coordinate."""
        return (self.y1 + self.y0) / 2

    @property
    def xc(self) -> float:
        """float: The horizontal centre coordinate."""
        return (self.x1 + self.x0) / 2


@dataclass
class SPTReport:
    """Represents an SPT report extracted from a borehole log."""

    borehole_id: int
    """The borehole ID number for this report."""

    nzgd_id: int
    """The NZGD D number for this report."""

    efficiency: float | None
    """The hammer efficiency ratio."""

    extracted_gwl: float | None
    """The depth to groundwater (m) adopted for the borehole, if any."""

    extracted_diameter: float | None
    """The extracted borehole diameter (mm)."""

    extracted_casing_diameter: float | None
    """The extracted casing diameter (mm)."""

    source_file: Path
    """The path to the report."""

    spt_measurements: pd.DataFrame
    """The SPT record. A data frame with columns Depth, and N."""

    soil_measurements: pd.DataFrame
    """The SPT soil measurements. A dataframe with columns 'top_depth', 'bottom_depth' (optional), and 'soil_types'"""

    density_measurements: pd.DataFrame
    """Depth-specific density measurements from GEOL table. A dataframe with columns 
    'top_depth_m', 'bottom_depth_m', and 'density_description'. All rows have depth associations."""

    page_notes: tuple[Any, ...] = ()
    """For a report read from a PDF file: what became of each page of the
    file (:class:`geotech_extract.borehole.pdf_log.PageNote`)."""

    note: str = ""
    """For a report read from a PDF file: which log was taken where the file
    holds several, and how the depths of the tests were settled."""
