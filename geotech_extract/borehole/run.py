"""Run the borehole data extraction code."""

from pathlib import Path

import pandas as pd

from geotech_extract.borehole import ags_miner, miner
from geotech_extract.parameters import BoreholeParameters


def mine_boreholes(
    index_path: Path,
    source_dir: Path,
    ags_db_path: Path,
    pdf_db_path: Path,
    ags_log_path: Path,
    ags_warnings_dir: Path,
    ags_groundwater_path: Path,
    parameters: BoreholeParameters,
) -> None:
    """Mine the AGS and PDF files of every borehole record in the index.

    The AGS files are mined into one database and the PDF files into another.
    Both databases must already exist and hold the support tables; this
    function does not create them.

    Parameters
    ----------
    index_path : Path
        The record index file. Records whose ``TypeDisplay`` is one of
        ``parameters.record_types`` are mined.
    source_dir : Path
        The folder of source files, with one sub-folder per record named by
        the record's ``nzgd_id``.
    ags_db_path : Path
        The SQLite database that receives what is mined from AGS files.
    pdf_db_path : Path
        The SQLite database that receives what is mined from PDF files.
    ags_log_path : Path
        Path of the CSV log of location-ID matching in the AGS files. Its
        parent folder is created.
    ags_warnings_dir : Path
        The folder that receives the extraction status CSV of the AGS files.
        It is created.
    ags_groundwater_path : Path
        Path of the CSV report of the water readings in the AGS files: every
        reading of each mined borehole and whether it was adopted as the
        borehole's groundwater depth. Its parent folder is created.
    parameters : BoreholeParameters
        The record types to mine, the density keywords to look for and the
        bounds of an accepted groundwater level.
    """
    nzgd_index_df = pd.read_csv(
        index_path, low_memory=False
    )  # low_memory=False prevents warnings about columns of mixed data types

    nzgd_index_df = nzgd_index_df[
        nzgd_index_df["TypeDisplay"].isin(list(parameters.record_types))
    ]

    pdf_files = []
    ags_files = []

    for nzgd_id in nzgd_index_df["nzgd_id"]:
        available_files = list((source_dir / str(nzgd_id)).glob("*"))

        for f in available_files:
            if f.suffix.lower() == ".pdf":
                pdf_files.append((nzgd_id, f))
            elif f.suffix.lower() == ".ags":
                ags_files.append((nzgd_id, f))

    ags_miner.mine_borehole_log(
        ags_files,
        ags_db_path,
        index_path,
        ags_log_path,
        ags_warnings_dir,
        ags_groundwater_path,
        parameters,
    )
    miner.mine_borehole_log(pdf_files, pdf_db_path)
