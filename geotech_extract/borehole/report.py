"""The report a borehole miner makes of one file."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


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
