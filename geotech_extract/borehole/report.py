"""The report a borehole miner makes of one file."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.borehole import results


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
    """The SPT record. A data frame with columns Depth, and N; of a PDF log
    also refusal_as_written, the count as the log writes it where the log
    says that the test was refused."""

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


_TEXT_COLUMNS = (
    "main_as_written",
    "nval_as_written",
    "reported_as_written",
    "increment_blows",
    "increment_penetrations_mm",
    "outcome",
)
_NUMBER_COLUMNS = ("main_drive_penetration_mm", "energy_ratio_percent")


def _tests(report: SPTReport) -> list[results.SptTest]:
    """Gather the tests of a report.

    Parameters
    ----------
    report : SPTReport
        A report of either miner. The PDF miner gives each test a count
        (``N``), and the count as the log writes it where the log says that
        the test was refused (``refusal_as_written``); the AGS miner the
        totals of the file and what it keeps of the test as written.

    Returns
    -------
    list[results.SptTest]
        A row for each test.
    """
    rows = []
    for _, test in report.spt_measurements.iterrows():
        row: dict[str, Any] = dict.fromkeys(results.TEST_COLUMNS)
        row["depth_m"] = results.number(test.get("Depth"))
        row["main"] = results.text(
            test.get("N") if "N" in test else test.get("ISPT_MAIN")
        )
        row["nval"] = results.text(test.get("ISPT_NVAL"))
        row["reported"] = results.text(test.get("ISPT_REP"))
        refused = results.text(test.get("refusal_as_written"))
        if "N" in test and refused is not None:
            # A test that a PDF log says was refused.
            row["main"], row["reported"] = refused, results.REFUSED
        for column in _TEXT_COLUMNS:
            row[column] = results.text(test.get(column))
        for column in _NUMBER_COLUMNS:
            row[column] = results.number(test.get(column))
        blows = results.number(test.get("main_drive_blows"))
        row["main_drive_blows"] = None if blows is None else int(blows)
        rows.append(results.SptTest(**row))
    return rows


def _soil_layers(
    report: SPTReport, keep_layers_without_types: bool
) -> list[results.SoilLayer]:
    """Gather the soil layers of a report.

    Parameters
    ----------
    report : SPTReport
        A report of either miner.
    keep_layers_without_types : bool
        Whether a layer in which no soil type was read is a layer still.

    Returns
    -------
    list[results.SoilLayer]
        A row for each layer; of the soil types only the known ones (see
        :func:`geotech_extract.borehole.results.known_soil_types`).
    """
    rows = []
    for _, layer in report.soil_measurements.iterrows():
        named = layer.get("soil_types")
        named = [] if named is None or isinstance(named, float) else list(named)
        if not named and not keep_layers_without_types:
            continue
        rows.append(
            results.SoilLayer(
                top_depth_m=results.number(layer.get("top_depth")),
                bottom_depth_m=results.number(layer.get("bottom_depth")),
                soil_types=results.known_soil_types(named),
            )
        )
    return rows


def _density_layers(report: SPTReport) -> list[results.DensityLayer]:
    """Gather the stretches of a report that have a term of density.

    Parameters
    ----------
    report : SPTReport
        A report of either miner.

    Returns
    -------
    list[results.DensityLayer]
        A row for each stretch that has a top depth.
    """
    rows = []
    for _, stretch in report.density_measurements.iterrows():
        top = results.number(stretch.get("top_depth_m"))
        if top is None:
            continue
        rows.append(
            results.DensityLayer(
                top_depth_m=top,
                bottom_depth_m=results.number(stretch.get("bottom_depth_m")),
                density_term=results.text(stretch.get("density_description")),
            )
        )
    return rows


def result_of(report: SPTReport, kind: str) -> results.Report:
    """Give the report of a miner as its result holds it.

    What is written is what the miners stored before in their databases:
    of an AGS report the layers in which a soil type was read, of a PDF
    report every layer; of the soil types the known ones; of the terms of
    density those with a top depth.

    Parameters
    ----------
    report : SPTReport
        The report of a miner.
    kind : str
        The kind of file it was read from, from
        ``geotech_extract.borehole.results.KINDS``.

    Returns
    -------
    results.Report
        Its values and its rows, each cell read as the result holds it
        (see :func:`geotech_extract.borehole.results.number` and
        :func:`geotech_extract.borehole.results.text`), and the name of its
        file.
    """
    return results.Report(
        record=int(report.nzgd_id),
        kind=kind,
        source_file=Path(report.source_file).name,
        hammer_efficiency_percent=results.number(report.efficiency),
        measured_gwl_m=results.number(report.extracted_gwl),
        borehole_diameter_mm=results.number(report.extracted_diameter),
        casing_diameter_mm=results.number(report.extracted_casing_diameter),
        tests=tuple(_tests(report)),
        soil_layers=tuple(
            _soil_layers(report, keep_layers_without_types=kind == "PDF")
        ),
        density_layers=tuple(_density_layers(report)),
    )
