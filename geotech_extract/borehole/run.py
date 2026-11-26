"""Run the borehole data extraction code."""

import re
import warnings
from pathlib import Path

import pandas as pd

from geotech_extract.borehole import ags_miner, miner
from geotech_extract.parameters import BoreholeParameters


def ags_file_to_mine(record_id: int, record_dir: Path) -> Path | None:
    """Choose the AGS file that is mined for a record.

    A record's folder can hold a stray copy of another record's AGS file.
    Mining both would put the rows of two boreholes under one report.

    Parameters
    ----------
    record_id : int
        The record's ID.
    record_dir : Path
        The folder of the record's source files.

    Returns
    -------
    Path or None
        Of the AGS files whose names hold the record's ID as a whole number,
        or of all the record's AGS files if none does, the one with the
        shortest name, and of equally short names the first by name. None if
        the record has no AGS file.
    """
    files = [path for path in record_dir.glob("*") if path.suffix.lower() == ".ags"]
    named_for_the_record = [
        path for path in files if re.search(rf"(?<!\d){record_id}(?!\d)", path.name)
    ]
    candidates = named_for_the_record or files
    return min(candidates, key=lambda path: (len(path.name), path.name), default=None)


def pdf_files_to_mine(record_id: int, record_dir: Path) -> list[Path]:
    """Choose the PDF files of a record to mine for its borehole log.

    NZGD renamed every file when it was relaunched, and a record's folder
    usually holds its log twice: under its current name and under the name
    it had before. Mining both stores every reading twice. Where the log
    under a record's current name cannot be read, its other PDF files are
    not earlier copies of it but reports on the whole site, which hold the
    logs of several boreholes: they are not mined in its place.

    Parameters
    ----------
    record_id : int
        The ID of the record.
    record_dir : Path
        The folder that holds the record's files.

    Returns
    -------
    list[Path]
        The PDF files that have the record's current name (letters, the
        record's ID, then ``Raw`` or ``Rep`` and a number), in the order of
        their names, or all the record's PDF files if none has it. Empty if
        the folder does not exist or holds no PDF file.
    """
    if not record_dir.is_dir():
        return []
    files = sorted(
        path for path in record_dir.iterdir() if path.suffix.lower() == ".pdf"
    )
    current_name = re.compile(rf"[a-z]+_{record_id}_(raw|rep)\d+\.pdf", re.IGNORECASE)
    named_for_the_record = [path for path in files if current_name.fullmatch(path.name)]
    return named_for_the_record or files


def mine_boreholes(
    index_path: Path,
    source_dir: Path,
    ags_db_path: Path,
    pdf_db_path: Path,
    ags_log_path: Path,
    ags_warnings_dir: Path,
    ags_groundwater_path: Path,
    ags_increments_path: Path,
    pdf_pages_path: Path,
    parameters: BoreholeParameters,
    results_dir: Path | None = None,
) -> None:
    """Mine the AGS and PDF files of every borehole record in the index.

    One AGS file is mined for a record (see :func:`ags_file_to_mine`) and
    the PDF files that have the record's current name (see
    :func:`pdf_files_to_mine`); one of those supplies the record's PDF
    report. Each AGS file that is left out is named in a warning. The AGS
    files are mined into one database and the PDF files into another.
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
    ags_increments_path : Path
        Path of the CSV report of the SPTs in the AGS files that were read
        from their blows by increment, with what each was given. Its parent
        folder is created.
    pdf_pages_path : Path
        Path of the CSV report of the pages of the PDF files: the depth
        scale of each page, the log it belongs to and whether it was read
        (see :func:`geotech_extract.borehole.miner.write_pages_report`). Its
        parent folder is created.
    parameters : BoreholeParameters
        The record types to mine, the density keywords to look for and the
        bounds of an accepted groundwater level.
    results_dir : Path or None
        The folder of the results of the stage: each report that goes into
        a database is also written there, to a file of its own (see
        :mod:`geotech_extract.borehole.results`). None writes no such files.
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

        pdf_files.extend(
            (nzgd_id, f) for f in pdf_files_to_mine(nzgd_id, source_dir / str(nzgd_id))
        )

        ags_file = ags_file_to_mine(nzgd_id, source_dir / str(nzgd_id))
        if ags_file is None:
            continue
        ags_files.append((nzgd_id, ags_file))
        for left_out in sorted(available_files):
            if left_out.suffix.lower() == ".ags" and left_out != ags_file:
                warnings.warn(
                    f"AGS file not mined: {left_out.name} "
                    f"(record {nzgd_id} is mined from {ags_file.name})",
                    stacklevel=2,
                )

    ags_miner.mine_borehole_log(
        ags_files,
        ags_db_path,
        index_path,
        ags_log_path,
        ags_warnings_dir,
        ags_groundwater_path,
        parameters,
        ags_increments_path,
        results_dir,
    )
    # The depth at which each borehole ends, where the index gives one: it
    # bounds the parts of a log that is split over several PDF files.
    final_depths = (
        dict(
            zip(
                nzgd_index_df["nzgd_id"],
                pd.to_numeric(nzgd_index_df["FinalDepth"], errors="coerce"),
            )
        )
        if "FinalDepth" in nzgd_index_df
        else {}
    )
    # The name of each borehole, where the index gives one: it tells the
    # record's log from the others in a PDF file that holds several.
    names = (
        {
            nzgd_id: str(name)
            for nzgd_id, name in zip(
                nzgd_index_df["nzgd_id"], nzgd_index_df["InvestigationId"]
            )
            if pd.notna(name)
        }
        if "InvestigationId" in nzgd_index_df
        else {}
    )
    miner.mine_borehole_log(
        pdf_files,
        pdf_db_path,
        parameters,
        final_depths,
        names,
        pdf_pages_path,
        results_dir,
    )
