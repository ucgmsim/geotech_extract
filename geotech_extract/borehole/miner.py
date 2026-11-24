"""Borehole Report Processor
--------------------------

This script is a command-line interface tool for processing borehole PDF reports
to extract Standard Penetration Test (SPT) values and associated soil classifications.
It consolidates the extracted data into a structured format, which is saved as a
Parquet file for further analysis.

Features
--------
- Extracts depth, SPT values, and soil classifications from borehole PDF reports.
- Supports bulk processing of multiple reports in a directory.
- Outputs consolidated data in a Parquet format for efficient storage and retrieval.

Usage
-----
Run the script from the command line with the required arguments. Example usage:

    python miner.py /path/to/reports /path/to/output.parquet

Positional Arguments
---------------------
report_directory : Path
    Path to the directory containing borehole PDF reports.
output_path : Path
    Path to save the consolidated output as a Parquet file.

Dependencies
------------
- Python >= 3.8
- pdfminer.six
- pandas
- numpy
- typer
- tqdm

Notes
-----
- Ensure that the input PDF reports are formatted in a way that the script can parse.
- The script attempts to extract data robustly but may fail for non-standard or
  corrupted reports.
- Warnings are emitted for reports that cannot be processed, but execution will
  continue for other reports.

"""

import dataclasses
import functools
import json
import multiprocessing
import os
import re
import sqlite3
import warnings
from collections.abc import Generator, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any

import numpy as np
import numpy.typing as npt
import pandas as pd
import tqdm
import typer
from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTFigure, LTTextBoxHorizontal, LTTextBoxVertical
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage, PDFTextExtractionNotAllowed
from pdfminer.pdfparser import PDFParser

from geotech_extract.borehole.utils import (
    SPTReport,
    TextObject,
    extract_soil_report,
    hammer_label,
)
from geotech_extract.parameters import BoreholeParameters

# Initialize Typer app
app = typer.Typer()

# Configure warnings
warnings.simplefilter("error", np.exceptions.RankWarning)


def extract_spt_value(text: str) -> int | None:
    """Extract the SPT (Standard Penetration Test) value from text.

    Parameters
    ----------
    text : str
        The input text containing the SPT value.

    Returns
    -------
    Optional[int]
        The extracted SPT value, or None if not found.

    """
    # Searches for "N" as a whole word (e.g., not part of another word
    # like "Nail"), followed by "=" or ">", and a number, allowing
    # spaces between. If no match is found, tries the same pattern with "S".
    # Valid match: "N = 42", "N>50", "S = 42", or "S>50"
    # Invalid match: "Northing=42", "NN = 50", or "South=42"
    if match := re.search(r"\bNc?\s*(=|\>)\s*(\d+)", text):
        return int(match.group(2))
    if match := re.search(r"\bSc?\s*(=|\>)\s*(\d+)", text):
        return int(match.group(2))
    return None


def extract_pdf_text_objects(lt_objs: list[Any]) -> Generator[TextObject, None, None]:
    """Recursively extract text objects from PDF layout elements.

    Parameters
    ----------
    lt_objs : list[Any]
        A list of PDF layout objects.

    Yields
    ------
    TextObject
        Extracted text objects with positional and text data.

    """
    for obj in lt_objs:
        if isinstance(obj, (LTTextBoxHorizontal, LTTextBoxVertical)):
            yield TextObject(
                y0=obj.y0,
                y1=obj.y1,
                x0=obj.x0,
                x1=obj.x1,
                text=obj.get_text(),
            )
        elif isinstance(obj, LTFigure):
            yield from extract_pdf_text_objects(obj._objs)


def is_valid_depth_measurement(text: str, max_depth_cutoff: float = 60) -> bool:
    """Check if a given string represents a valid depth measurement.

    A valid depth measurement is a number that is between 0 and 60m.
    The 60m cutoff heuristic is a generous assumption on the deepest
    reasonable depths observed in borehole PDFs.

    Parameters
    ----------
    text : str
        The string to check.
    max_depth_cutoff : float, optional
        Use an alternative maximum depth cutoff value. Default is 60m.

    Returns
    -------
    bool
        True if the string is a valid number, otherwise False.

    """
    try:
        x = float(text.strip(" \nm"))

        return 0 <= x <= max_depth_cutoff
    except ValueError:
        return False


def process_borehole(
    report: Path,
    borehole_id: int,
    efficiency_bounds: tuple[float, float],
) -> SPTReport:
    """Process a borehole report to extract SPT values and soil types.

    Parameters
    ----------
    report : Path
        The path to the borehole report PDF.
    borehole_id : int
        The borehole ID to use instead of extracting from filename.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.

    Returns
    -------
    SPTReport
        The extracted SPT report.

    Raises
    ------
    PDFTextExtractionNotAllowed
        If text extraction is not permitted for the PDF.
    ValueError
        If depth column or SPT values are missing.

    """
    text_objects = []
    with report.open("rb") as file:
        parser = PDFParser(file)
        document = PDFDocument(parser)

        if not document.is_extractable:
            raise PDFTextExtractionNotAllowed(
                f"Text extraction not allowed in {report}",
            )

        rsrcmgr = PDFResourceManager()
        laparams = LAParams(detect_vertical=True)
        device = PDFPageAggregator(rsrcmgr, laparams=laparams)
        interpreter = PDFPageInterpreter(rsrcmgr, device)

        for page in PDFPage.create_pages(document):
            interpreter.process_page(page)
            layout = device.get_result()
            page_text_objects = sorted(
                extract_pdf_text_objects(layout._objs),
                key=lambda obj: (obj.y0, obj.x0),
            )
            text_objects.append(page_text_objects)

    return _analyze_text_objects(text_objects, report, borehole_id, efficiency_bounds)


def invalid_scale(scale: list[float]) -> bool:
    """Detect if a depth scale is invalid.

    A depth scale is a list of depth values extracted from the PDF.
    The depth scale is considered invalid if it is not strictly
    increasing and non-negative, i.e.

        scale[i] > scale[i - 1] and
        scale[0] >= 0.

    Parameters
    ----------
    scale : list[float]
        The list of depth values to check.


    Returns
    -------
    bool
        True if the depth scale is strictly increasing.

    """
    return all(scale[i] > scale[i - 1] for i in range(1, len(scale))) and scale[0] >= 0


def extract_depth_scale(
    depth_node: TextObject,
    nodes: list[TextObject],
    eps_max: float = 5,
    max_iterations: int = 10,
) -> npt.NDArray[np.float64]:
    """Extracts the depth scaling parameters for a given depth column by iteratively
    refining the search space to identify valid depth values.

    Parameters
    ----------
    depth_node : TextObject
        The text object representing the depth column, with `x0`, `x1`, and `yc`
        attributes specifying its bounding box and centre.
    nodes : list[TextObject]
        A list of text objects containing potential depth values, typically all
        the text nodes on a page.
    eps_max : float, optional
        The maximum allowed horizontal deviation from the centre of the `depth_node`
        during the search for valid depth values. Default is 5.
    max_iterations : int, optional
        The maximum number of iterations to perform when refining the search space.
        Default is 10.

    Returns
    -------
    npt.NDArray[np.float64]
        A 1D array of two values `[m, c]` representing the depth scale equation:
        `depth = m * y + c`, where `y` is the PDF y-coordinate of the text object.

    Raises
    ------
    ValueError
        If the function fails to converge to a valid set of depth values within the
        specified number of iterations.

    Notes
    -----
    This function identifies text objects aligned horizontally with the depth column,
    refines the search bounds using binary search to filter valid depth values, and
    computes a linear fit.

    The data_extraction for extraction is illustrated below:


          +-------------------------+         ^
          |    Depth   Col 1  Col 2 |         | y-axis
          |                         |         |
          |       100         -1    |         |
          |                         |         |
          |             150         |         |
          |                         |         |
          |       200               |         |
          +-------------------------+         v
    <-------- eps_max ---------->  (Initial bounds include everything)
      <------ eps_1 ------>         (Bounds narrowed, some invalid values excluded)
             <eps_2>               (Bounds too narrow, missing valid values)
         <--- eps_3 -->      (Final valid bounds after adjustment)

    The diagram illustrates:
    - `eps_max` starts as the widest range.
    - Iterative refinement adjusts the bounds (`eps_1`, `eps_2`, `eps_3`) using binary search.
    - Extra numbers (e.g., `-1` and `150` in `Col 2`) are excluded from the depth column.

    If the search bounds accidentally shrink too far (as in `eps_1` ->
    `eps_2`), the algorithm expands the bounds again to include valid
    depth values. A successful result is achieved when the data_extraction
    converges to the smallest possible epsilon that collects a valid
    depth scale.

    """
    eps_max += (depth_node.x1 - depth_node.x0) / 2
    eps_low = 0.0
    eps_high = eps_max
    eps = eps_max / 2
    params: npt.NDArray[np.float64] | None = None
    for _ in range(max_iterations):
        depth_values = [
            obj
            for obj in nodes
            if (not (depth_node.x1 < obj.xc - eps or obj.xc + eps < depth_node.x0))
            and is_valid_depth_measurement(obj.text)
        ]
        if len(depth_values) < 2:
            # Not enough depth values found, widen the search space for depth values.
            eps_low = eps
            eps = (eps_high + eps_low) / 2
            continue
        scale = [float(obj.text.strip(" \nm")) for obj in depth_values]
        if invalid_scale(scale):
            # The depth scale doesn't make sense: this likely means we have
            # included values in our depth that are not part of the depth
            # column. Narrow the search to filter them out.

            eps_high = eps
            eps = (eps_high + eps_low) / 2
            continue

        params = np.polyfit(
            [node.yc for node in depth_values],
            scale,
            1,
        )
    if isinstance(params, np.ndarray):
        return params
    raise ValueError("Failed to converge to a valid depth column")


# RATIO_RE allows a single optional space after the decimal point to catch cases like "89. 9%" from NZGD ID 215925
RATIO_RE = re.compile(r"(\d{1,3}(?:\.\s?\d+)?)\s*%")


def get_ratio_near(node: TextObject, page: list[TextObject]) -> float | None:
    """Extract the hammer's energy ratio from the given node or nearby.

    Parameters
    ----------
    node : TextObject
        The reference node.
    page : list[TextObject]
        The page of text objects to search.


    Returns
    -------
    Optional[float]
        The percentage nearest the node's label of a hammer efficiency (see
        :func:`geotech_extract.borehole.utils.hammer_label`), or the first
        percentage in the label's row when the node has none. None if the
        node has no such label or no percentage is found.

    """
    label = hammer_label(node.text)
    if label is None:
        return None
    if efficiencies := list(re.finditer(RATIO_RE, node.text)):
        label_start = label.start(0)
        label_end = label.end(0)
        return float(
            min(
                efficiencies,
                # Hausdorff distance between label spans to find the
                # one that is most likely to be the hammer energy
                # efficiency ratio.
                key=lambda m: max(
                    abs(m.start(0) - label_start),
                    abs(m.end(0) - label_end),
                ),
            )
            .group(1)
            # strip any spaces in the number to handle cases like "89. 9%" from NZGD ID 215925
            .replace(" ", ""),
        )

    efficiency_nodes = [
        other for other in page if not (node.y1 < other.y0 or other.y1 < node.y0)
    ]
    for efficiency_node in efficiency_nodes:
        if efficiency := re.search(RATIO_RE, efficiency_node.text):
            # strip any spaces in the number to handle cases like "89. 9%" from NZGD ID 215925
            return float(efficiency.group(1).replace(" ", ""))

    return None


def _analyze_text_objects(
    text_objects: list[list[TextObject]],
    report: Path,
    borehole_id: int,
    efficiency_bounds: tuple[float, float],
) -> SPTReport:
    """Analyse extracted text objects to extract borehole data.

    Parameters
    ----------
    text_objects : list[list[TextObject]]
        A list of pages containing lists of TextObjects.
    report : Path
        The path to the borehole report.

    Returns
    -------
    pd.DataFrame
        A DataFrame with borehole data.

    Raises
    ------
    ValueError
        If depth column or SPT values are not found.

    """
    spt_values, extracted_soil_depths, soil_types = [], [], []

    try:
        depth_node = next(
            node
            for page in text_objects
            for node in page
            # Matches "depth" or "length" (case-insensitive),
            # optionally followed by "(m)" with or without spaces in
            # between.
            if re.match(r"(depth|length)\s*(\(m\))?", node.text.lower())
        )
    except StopIteration as exc:
        raise ValueError(f"Depth column not found in {report}") from exc

    # The figure taken is the percentage nearest the label, or the first in
    # the label's row, so a log can give figures that are not the hammer's.
    # Only a label that is about the hammer counts, only a figure within the
    # bounds is kept, and a label that gives none does not undo one found
    # before it.
    hammer_efficiency = None
    for page in text_objects:
        for node in page:
            candidate = get_ratio_near(node, page)
            if (
                candidate is not None
                and efficiency_bounds[0] <= candidate <= efficiency_bounds[1]
            ):
                hammer_efficiency = candidate

    for page in text_objects:
        try:
            m, c = extract_depth_scale(depth_node, page)
        except ValueError:
            continue
        for node in sorted(page, key=lambda n: n.yc, reverse=True):
            depth = m * node.yc + c
            if soil_report := extract_soil_report(node.text):
                extracted_soil_depths.append(depth)
                soil_types.append(soil_report)

        for node in page:
            depth = m * node.yc + c
            depth = round(depth / 0.25) * 0.25

            n = extract_spt_value(node.text)
            if n is not None:
                spt_values.append(
                    {
                        "Depth": round(depth, 2),
                        "N": n,
                    },
                )
    # Create SPT DataFrame, handling empty case
    if not spt_values:
        warnings.warn(
            f"No SPT values found in {report}, creating empty SPT measurements"
        )
        df = pd.DataFrame(columns=["Depth", "N"])
    else:
        df = pd.DataFrame(spt_values)
        min_depth = df["Depth"].min()
        max_depth = df["Depth"].max()
        if min_depth < 0 or max_depth > 70:
            raise ValueError(
                f"Invalid depth calculation detected (minimum depth = {min_depth}, max depth = {max_depth}).",
            )
    soil_measurements = pd.DataFrame(
        {"top_depth": extracted_soil_depths, "soil_types": soil_types},
    )

    # Check if any meaningful data was extracted
    has_spt_data = not df.empty
    has_soil_data = not soil_measurements.empty
    has_efficiency = hammer_efficiency is not None

    if not (has_spt_data or has_soil_data or has_efficiency):
        raise ValueError(
            f"No meaningful data extracted from {report}: no SPT measurements, soil measurements, or efficiency found"
        )

    return SPTReport(
        borehole_id=borehole_id,
        nzgd_id=borehole_id,
        efficiency=hammer_efficiency,
        extracted_gwl=None,
        extracted_diameter=None,
        extracted_casing_diameter=None,
        source_file=report,
        spt_measurements=df,
        soil_measurements=soil_measurements,
        density_measurements=pd.DataFrame(
            columns=[
                "top_depth_m",
                "bottom_depth_m",
                "density_description",
            ]
        ),
    )


def process_borehole_no_exceptions(
    borehole_file_tuple: tuple[int, Path],
    efficiency_bounds: tuple[float, float],
) -> SPTReport | None:
    """Process a borehole report while suppressing exceptions.

    Parameters
    ----------
    borehole_file_tuple : tuple[int, Path]
        A tuple containing (borehole_id, file_path).

    Returns
    -------
    Optional[SPTReport]
        A SPTReport with borehole data, or None if an exception occurs.

    """
    borehole_id, report = borehole_file_tuple
    try:
        return process_borehole(report, borehole_id, efficiency_bounds)
    except Exception as e:
        warnings.warn(f"Failed to data_extraction {report}: {e}")
        return None


def _without_repeated_rows(report: SPTReport) -> SPTReport:
    """Drop the rows of a report that repeat an earlier row of it.

    A log may print a reading twice, in its column and again in a summary.
    An SPT at one depth with one blow count is one test, and a soil layer at
    one depth with one description is one layer.

    Parameters
    ----------
    report : SPTReport
        The report mined from one file.

    Returns
    -------
    SPTReport
        The report with each distinct SPT reading and each distinct soil
        layer once, in their first order.
    """
    soil = report.soil_measurements
    if not soil.empty:
        hashable = soil.apply(
            lambda column: column.map(
                lambda cell: (
                    tuple(sorted(cell))
                    if isinstance(cell, (list, set, tuple))
                    else cell
                )
            )
        )
        soil = soil[~hashable.duplicated()].reset_index(drop=True)
    return dataclasses.replace(
        report,
        spt_measurements=report.spt_measurements.drop_duplicates(ignore_index=True),
        soil_measurements=soil,
    )


def reports_to_store(
    reports: Iterable[SPTReport],
    final_depths: Mapping[int, float] | None = None,
) -> list[SPTReport]:
    """Choose the report to store for each borehole.

    A borehole has one report in the database. Storing the rows of all its
    files under it doubles the readings when the files are copies of one
    log, and mixes logs when they are versions of one log or logs of
    different boreholes. So one file supplies the report, and another file
    adds to it only when it is a further part of the same log: a log may be
    split over several files, each with its own range of depths.

    Parameters
    ----------
    reports : Iterable[SPTReport]
        The reports mined, one for each file.
    final_depths : Mapping[int, float] or None
        The depth at which each borehole ends, in metres, by borehole ID,
        for the boreholes that have one. A file whose depths start below
        the end of its borehole is not a part of its log.

    Returns
    -------
    list[SPTReport]
        One report for each borehole, in the order of the borehole IDs. It
        is the borehole's report with the most SPT readings, then with the
        most soil layers, then with the first file name, each without its
        repeated rows. The borehole's other reports are then taken in the
        same order, and one is added to it if its depths lie above or below
        those of every report taken so far. A report put together from
        several files has the rows of its parts, part after part in the
        order of their depths, the other values of its first-chosen file,
        and all the file names as its source file. A report without a
        hammer efficiency takes that of another part, or of a file of the
        borehole that gives nothing else. Each file left out that holds a
        reading or a soil layer the report does not is named in a warning.
    """
    by_borehole: dict[int, list[SPTReport]] = {}
    for report in reports:
        by_borehole.setdefault(report.borehole_id, []).append(report)
    return [
        _one_report_whatever_happens(
            by_borehole[borehole_id], (final_depths or {}).get(borehole_id)
        )
        for borehole_id in sorted(by_borehole)
    ]


def _one_report_whatever_happens(
    reports: list[SPTReport], final_depth: float | None
) -> SPTReport:
    """Make the one report of a borehole, and never fail.

    The reports are written only after every file has been mined (over an
    hour for the whole source), so a fault in choosing among the files of
    one borehole must not stop the others.

    Parameters
    ----------
    reports : list[SPTReport]
        The reports of one borehole, one for each file. There is at least
        one.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if it is known.

    Returns
    -------
    SPTReport
        What :func:`_one_report` gives; if that fails, the report with the
        most SPT readings as it was mined, with a warning.
    """
    try:
        return _one_report(list(map(_without_repeated_rows, reports)), final_depth)
    except Exception as error:
        largest = max(reports, key=lambda report: len(report.spt_measurements))
        warnings.warn(
            f"Could not choose among the PDF files of borehole "
            f"{largest.borehole_id}; its largest report is kept: {error}"
        )
        return largest


# A part of a log may start this far below the depth at which the index
# says its borehole ends: final depths are rounded, and the depth of a soil
# layer is read from its place on the page.
_PART_MAY_START_BELOW_THE_END_BY_M = 0.5


def _one_report(reports: list[SPTReport], final_depth: float | None) -> SPTReport:
    """Make the one report of a borehole from the reports of its files.

    Parameters
    ----------
    reports : list[SPTReport]
        The reports of one borehole, one for each file, without repeated
        rows. There is at least one.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if it is known.

    Returns
    -------
    SPTReport
        The largest report, with the reports that are further parts of the
        same log added to it (see :func:`reports_to_store`): those whose
        depths are apart from the depths of every part already taken, and
        do not start below the end of the borehole. If the parts cannot be
        joined, the largest report alone, with a warning.
    """
    largest_first = sorted(
        reports,
        key=lambda report: (
            -len(report.spt_measurements),
            -len(report.soil_measurements),
            report.source_file.name,
        ),
    )
    first = largest_first[0]
    depths_of_first = _depth_range(first)
    parts = [] if depths_of_first is None else [(depths_of_first, first)]
    ends_at = (
        final_depth + _PART_MAY_START_BELOW_THE_END_BY_M
        if final_depth is not None and final_depth > 0
        else float("inf")
    )
    for report in largest_first[1:] if parts else []:
        depths = _depth_range(report)
        if (
            depths is not None
            and depths[0] <= ends_at
            and all(_apart(depths, taken) for taken, _ in parts)
        ):
            parts.append((depths, report))
    stored, members = first, [first]
    if len(parts) > 1:
        in_depth_order = [
            report for _depths, report in sorted(parts, key=lambda p: p[0])
        ]
        try:
            stored = _without_repeated_rows(_joined(first, in_depth_order))
            members = in_depth_order
        except Exception as error:
            # The reports are written only after every file has been mined,
            # so a borehole that cannot be put together must not stop the
            # others.
            warnings.warn(
                f"Could not put together the parts of the log of borehole "
                f"{first.borehole_id}; its largest part is kept: {error}"
            )
    if pd.isna(stored.efficiency):
        stored = _with_the_efficiency_of_another_file(stored, members, largest_first)
    used = set(stored.source_file.name.split("; "))
    for report in largest_first:
        if report.source_file.name not in used and _rows(report) - _rows(stored):
            warnings.warn(
                f"PDF file not stored: {report.source_file.name} holds readings "
                f"or soil layers that the report of borehole {first.borehole_id}, "
                f"from {stored.source_file.name}, does not"
            )
    return stored


def _with_the_efficiency_of_another_file(
    stored: SPTReport, members: list[SPTReport], reports: list[SPTReport]
) -> SPTReport:
    """Give a report the hammer efficiency that another file of its borehole has.

    Parameters
    ----------
    stored : SPTReport
        The report of a borehole, without a hammer efficiency.
    members : list[SPTReport]
        The reports of the files it is put together from.
    reports : list[SPTReport]
        The reports of all the files of the borehole, the largest first.

    Returns
    -------
    SPTReport
        The report with the efficiency of the first of its parts that has
        one; or else of the first file of the borehole that gives nothing
        but an efficiency (a page of notes to the log), whose name is then
        added to the source file. Unchanged if neither has one.
    """
    for member in members:
        if pd.notna(member.efficiency):
            return dataclasses.replace(stored, efficiency=member.efficiency)
    for report in reports:
        if pd.notna(report.efficiency) and not any(_size(report)):
            names = {*stored.source_file.name.split("; "), report.source_file.name}
            return dataclasses.replace(
                stored,
                efficiency=report.efficiency,
                source_file=Path("; ".join(sorted(names))),
            )
    return stored


def _rows(report: SPTReport) -> set[tuple[Any, ...]]:
    """List what a report holds, to compare it with another report.

    Parameters
    ----------
    report : SPTReport
        A report.

    Returns
    -------
    set[tuple[Any, ...]]
        Its SPT readings, each as its depth and blow count, and its soil
        layers, each as its top depth to the nearest 0.1 m and its soil
        types: the depth of a layer is read from its place on the page, so
        two copies of a log can differ in it by a little.
    """
    spt = report.spt_measurements
    soil = report.soil_measurements
    return {
        ("spt", float(depth), float(blows))
        for depth, blows in zip(spt.get("Depth", ()), spt.get("N", ()))
        if pd.notna(depth) and pd.notna(blows)
    } | {
        ("soil", round(float(top), 1), tuple(sorted(map(str, types))))
        for top, types in zip(soil.get("top_depth", ()), soil.get("soil_types", ()))
        if pd.notna(top)
    }


def _joined(first: SPTReport, in_depth_order: list[SPTReport]) -> SPTReport:
    """Join the parts of a log into one report.

    Parameters
    ----------
    first : SPTReport
        The part whose other values (the hammer efficiency among them) the
        report takes.
    in_depth_order : list[SPTReport]
        All the parts, ``first`` among them, in the order of their depths.

    Returns
    -------
    SPTReport
        A report with the rows of the parts in that order, and all their
        file names as its source file.
    """
    return dataclasses.replace(
        first,
        # The name of a path made of several file names is all of them.
        source_file=Path(
            "; ".join(sorted(part.source_file.name for part in in_depth_order))
        ),
        spt_measurements=_rows_of(
            [part.spt_measurements for part in in_depth_order], first.spt_measurements
        ),
        soil_measurements=_rows_of(
            [part.soil_measurements for part in in_depth_order],
            first.soil_measurements,
        ),
    )


def _rows_of(tables: list[pd.DataFrame], if_none: pd.DataFrame) -> pd.DataFrame:
    """Put the rows of the tables of several parts into one table.

    Parameters
    ----------
    tables : list[pd.DataFrame]
        The table of each part, in the order of the parts.
    if_none : pd.DataFrame
        The table to give when no part has a row: a log can be all soil
        descriptions and no SPT reading, or the other way round.

    Returns
    -------
    pd.DataFrame
        The rows of the tables that have any, in order; or ``if_none``.
    """
    with_rows = [table for table in tables if not table.empty]
    return pd.concat(with_rows, ignore_index=True) if with_rows else if_none


# The depth of a soil layer is read from its place on the page, so the last
# layer of one page of a log and the first of the next can cross by a few
# centimetres. Of all the pairs of files of one borehole in the source data,
# the parts of split logs cross by 0.04 m at most; the next smallest overlap,
# 0.93 m, is of two versions of a log.
_PARTS_MAY_CROSS_BY_M = 0.1


def _apart(depths: tuple[float, float], other: tuple[float, float]) -> bool:
    """Say whether two ranges of depths belong to different parts of a log.

    Parameters
    ----------
    depths : tuple[float, float]
        The least and the greatest depth of one report.
    other : tuple[float, float]
        The least and the greatest depth of another.

    Returns
    -------
    bool
        True if one range lies above the other or below it, crossing it by
        no more than a few centimetres. False if they overlap further, or
        one lies within the other.
    """
    above = depths[0] < other[0] and depths[1] <= other[0] + _PARTS_MAY_CROSS_BY_M
    below = depths[1] > other[1] and depths[0] >= other[1] - _PARTS_MAY_CROSS_BY_M
    return above or below


def _depth_range(report: SPTReport) -> tuple[float, float] | None:
    """Find the range of depths a report covers.

    Parameters
    ----------
    report : SPTReport
        A report.

    Returns
    -------
    tuple[float, float] or None
        The least and the greatest of the depths of its SPT readings and of
        the tops of its soil layers; None if it has no depth.
    """
    depths = [
        float(depth)
        for frame, column in (
            (report.spt_measurements, "Depth"),
            (report.soil_measurements, "top_depth"),
        )
        if column in frame
        for depth in frame[column]
        if pd.notna(depth)
    ]
    return (min(depths), max(depths)) if depths else None


def _size(report: SPTReport) -> tuple[int, int]:
    """Say how much a report holds.

    Parameters
    ----------
    report : SPTReport
        A report.

    Returns
    -------
    tuple[int, int]
        Its number of SPT readings, then its number of soil layers.
    """
    return len(report.spt_measurements), len(report.soil_measurements)


def serialize_reports(reports: list[SPTReport], conn: sqlite3.Connection):
    cursor = conn.cursor()

    # Insert SPTReports
    report_data = [
        (
            report.borehole_id,
            report.borehole_id,
            report.efficiency,
            report.extracted_gwl,
            report.source_file.name,
        )
        for report in reports
    ]
    cursor.executemany(
        """
        INSERT OR REPLACE INTO sptreport (spt_id, nzgd_id, efficiency, extracted_gwl_m, source_file)
        VALUES (?, ?, ?, ?, ?)
    """,
        report_data,
    )

    cursor.execute("SELECT id, value FROM SoilTypes")
    soil_type_id_map = {
        value: soil_type_id for soil_type_id, value in cursor.fetchall()
    }

    # Insert DensityMeasurements (depth-specific from GEOL)
    # Note: PDF extraction doesn't extract density data, so this will be empty
    density_data = []
    for report in reports:
        for _, row in report.density_measurements.iterrows():
            top_depth = row.get("top_depth_m")
            bottom_depth = row.get("bottom_depth_m")
            density_keyword = row.get("density_description")

            # Store density keyword directly as text (no normalization)
            density_keyword_str = None
            if density_keyword and pd.notna(density_keyword):
                density_keyword_str = str(density_keyword).strip()

            # Ensure top_depth is not None (required field)
            if top_depth is None or pd.isna(top_depth):
                continue  # Skip rows without depth

            density_data.append(
                (
                    report.borehole_id,
                    float(top_depth),
                    float(bottom_depth)
                    if bottom_depth is not None and pd.notna(bottom_depth)
                    else None,
                    density_keyword_str,
                )
            )

    if density_data:
        cursor.executemany(
            """
            INSERT INTO densitymeasurements 
            (spt_id, top_depth_m, bottom_depth_m, density_keyword)
            VALUES (?, ?, ?, ?)
        """,
            density_data,
        )

    # Insert SPTMeasurements and SPTMeasurementSoilTypes
    for report in reports:
        # Only insert SPT measurements if the DataFrame is not empty
        if not report.spt_measurements.empty:
            for _, row in report.spt_measurements.iterrows():
                # Handle NaN/None values by converting to None for SQLite
                depth = row["Depth"] if pd.notna(row["Depth"]) else None
                n_value = row["N"] if pd.notna(row["N"]) else None
                cursor.execute(
                    """
                    INSERT INTO sptmeasurements (spt_id, depth_m, ISPT_MAIN)
                    VALUES (?, ?, ?)
                """,
                    (report.borehole_id, depth, n_value),
                )
        # Only process soil measurements if the DataFrame is not empty
        if not report.soil_measurements.empty:
            for _, row in report.soil_measurements.iterrows():
                # Handle NaN/None values for top_depth and bottom_depth
                top_depth = row["top_depth"] if pd.notna(row["top_depth"]) else None
                bottom_depth = None
                if "bottom_depth" in row:
                    bottom_depth = (
                        row["bottom_depth"] if pd.notna(row["bottom_depth"]) else None
                    )
                cursor.execute(
                    """
                                   INSERT INTO soilmeasurements (spt_id, top_depth_m, bottom_depth_m)
                                   VALUES (?, ?, ?)
                               """,
                    (report.borehole_id, top_depth, bottom_depth),
                )
                measurement_id = cursor.lastrowid
                for soil_type in row["soil_types"]:
                    if soil_type in soil_type_id_map:
                        cursor.execute(
                            """ INSERT INTO soilmeasurementsoiltype
                                       VALUES (?, ?)
                            """,
                            (measurement_id, soil_type_id_map[soil_type]),
                        )


@app.command(
    help="Mine an individual borehole PDF and output a JSON file.",
    name="single",
)
def mine_individual_borehole(
    borehole_pdf: Annotated[
        Path,
        typer.Argument(
            help="Path to borehole PDF file to read.",
            exists=True,
            readable=True,
            dir_okay=False,
        ),
    ],
    output_path: Annotated[
        Path,
        typer.Argument(
            help="Path to save the output (as a JSON file).",
            writable=True,
            dir_okay=False,
        ),
    ],
):
    """Extract SPT readings from a single borehole log file.

    Parameters
    ----------
    borehole_pdf : Path
        Path to the borehole log PDF file.
    output_path : Path
        Path to the output file (a JSON file).

    """
    spt_report = process_borehole(borehole_pdf)
    with open(output_path, "w") as output:
        json.dump(
            {
                "Borehole Id": spt_report.borehole_id,
                "Borehole File": str(spt_report.source_file),
                "Efficiency": spt_report.efficiency,
                "Measurements": spt_report.spt_measurements.sort_values(
                    by="Depth",
                ).to_dict("records"),
            },
            output,
            indent=4,
        )


def _mine_files(
    file_tuples: Sequence[tuple[int, Path]],
    efficiency_bounds: tuple[float, float],
) -> list[SPTReport]:
    """Mine PDF files in worker processes.

    Parameters
    ----------
    file_tuples : Sequence[tuple[int, Path]]
        Tuples of borehole ID and path to a borehole log PDF file.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.

    Returns
    -------
    list[SPTReport]
        The report of each file that could be mined, in the order given.
    """
    if not file_tuples:
        return []
    with multiprocessing.Pool(processes=os.cpu_count()) as pool:
        return [
            report
            for report in tqdm.tqdm(
                pool.imap(
                    functools.partial(
                        process_borehole_no_exceptions,
                        efficiency_bounds=efficiency_bounds,
                    ),
                    file_tuples,
                ),
                total=len(file_tuples),
            )
            if report is not None
        ]


def mine_borehole_log(
    input_file_tuples: Sequence[tuple[int, Path]],
    output_path: Path,
    parameters: BoreholeParameters,
    final_depths: Mapping[int, float] | None = None,
) -> None:
    """Extract and consolidate borehole log data from a directory of reports.

    Parameters
    ----------
    input_file_tuples : Sequence[tuple[int, Path]]
        Tuples of borehole ID and path to the borehole log PDF files. Of the
        files of one borehole, one supplies its report (see
        :func:`reports_to_store`).
    output_path : Path
        Path to the database to add the reports to.
    parameters : BoreholeParameters
        The borehole mining parameters; their hammer efficiency bounds are
        used.
    final_depths : Mapping[int, float] or None
        The depth at which each borehole ends, in metres, by borehole ID,
        for the boreholes that have one (see :func:`reports_to_store`).

    """
    bounds = parameters.hammer_efficiency_bounds_percent
    reports = reports_to_store(_mine_files(input_file_tuples, bounds), final_depths)
    with sqlite3.connect(output_path) as db:
        serialize_reports(reports, db)


if __name__ == "__main__":
    app()
