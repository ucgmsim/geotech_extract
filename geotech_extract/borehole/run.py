"""Run the borehole stage: choose the files of each borehole record, and mine them.

The records whose type is listed in ``record_types`` of
``[parameters.borehole]`` are mined. Of each record, one AGS file is mined
(:func:`ags_file_to_mine`), and every PDF file (:func:`pdf_files_to_mine`).
The AGS files that are left out are counted in a warning. The record index gives
the name of each borehole and the depth at which it ends: the PDF miner uses
them to tell the record's log from others, and to bound the parts of a log
split over several files.

Where it sits in a run: ``gex extract`` (``pipeline.extract``) calls
:func:`mine_boreholes` for the ``spt`` stage. It calls
``ags_miner.mine_borehole_log`` with the AGS files, then
``miner.mine_borehole_log`` with the PDF files. Each writes its results
under ``results/spt/``.

When you would change it: to change which files of a record are mined. How
a file is read is in ``ags_miner.py``, ``miner.py`` and ``pdf_log.py``.
Why one AGS file is mined for a record: rule 1 of
docs/methods/boreholes-from-ags-files.md.
"""

import re
import warnings
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from geotech_extract.borehole import ags_miner, miner
from geotech_extract.files import suffixes
from geotech_extract.files.records import read_index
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
    return _ags_file_of(record_id, list(record_dir.glob("*")))


def _ags_file_of(record_id: int, entries: Sequence[Path]) -> Path | None:
    """Choose the AGS file of a record among the entries of its folder.

    Parameters
    ----------
    record_id : int
        The record's ID.
    entries : Sequence[Path]
        The entries of the record's folder.

    Returns
    -------
    Path or None
        The file :func:`ags_file_to_mine` gives.
    """
    files = [path for path in entries if path.suffix.lower() == suffixes.AGS]
    named_for_the_record = [
        path for path in files if re.search(rf"(?<!\d){record_id}(?!\d)", path.name)
    ]
    candidates = named_for_the_record or files
    return min(candidates, key=lambda path: (len(path.name), path.name), default=None)


def pdf_files_to_mine(record_dir: Path) -> list[Path]:
    """Choose the PDF files of a record to mine for its borehole log.

    Every PDF file of the record is a candidate. The form of a file's name
    tells nothing of what it holds: NZGD names some files in the form the
    old site gave them (letters, the record's ID, then ``Raw`` or ``Rep``
    and a number) and others as they were uploaded, so the parts of one log
    can stand under names of both forms. It is assumed that the folder
    holds each file NZGD lists for the record once, under NZGD's name, as
    ``gex sync`` keeps a mirror. Where a folder holds a report twice under
    two names, both are mined, and the rule for the same log twice decides.

    What is stored is left to the reader of the logs, which can tell logs
    apart only within one file (see
    :func:`geotech_extract.borehole.pdf_log.read_log`): of the logs of a
    file it takes the only one with soil descriptions (a plot or a table of
    counts has none), else the only one that prints the borehole's name,
    else the only one that fits the depth at which the borehole ends, else
    the largest of those left if they alone print the name or if the others
    are copies of it, and else none. A file that
    holds one log is taken whatever borehole it belongs to: nothing checks
    the name or the depth of a single log. Of the reports of several files
    (see :func:`geotech_extract.borehole.miner.reports_to_store`) the
    largest is stored, and another is added to it only if its depths lie
    above or below it, as a further part of a log split over several files;
    a copy of the log, another version of it or another log over the same
    depths is left out.

    Parameters
    ----------
    record_dir : Path
        The folder that holds the record's files.

    Returns
    -------
    list[Path]
        The record's PDF files, in the order of their names. Empty if the
        folder does not exist or holds no PDF file.
    """
    return _pdf_files_of(_entries(record_dir))


def _entries(record_dir: Path) -> list[Path]:
    """List the entries of a record's folder, in order; none if it is no folder."""
    return sorted(record_dir.iterdir()) if record_dir.is_dir() else []


def _pdf_files_of(entries: Sequence[Path]) -> list[Path]:
    """Give the PDF files among the entries of a record's folder, in order."""
    return sorted(path for path in entries if path.suffix.lower() == suffixes.PDF)


def mine_boreholes(
    record_index: Path,
    source_dir: Path,
    results_dir: Path,
    ags_log: Path,
    warnings_dir: Path,
    groundwater: Path,
    increments: Path,
    pdf_pages: Path,
    parameters: BoreholeParameters,
    workers: int | None = None,
) -> None:
    """Mine the AGS and PDF files of every borehole record in the index.

    One AGS file is mined for a record (see :func:`ags_file_to_mine`) and
    every PDF file of the record (see :func:`pdf_files_to_mine`, which says
    what the reader of the logs can and cannot tell apart); the record's
    PDF report is the largest report of those files, with the further parts
    of a log split over several files joined to it. The AGS files that are
    left out are counted in a warning. Each report is written to a file of its
    own in the folder of the results, and nothing else holds what was
    mined: the databases are built from those files.

    Parameters
    ----------
    record_index : Path
        The record index file. Records whose ``TypeDisplay`` is one of
        ``parameters.record_types`` are mined.
    source_dir : Path
        The folder of source files, with one sub-folder per record named by
        the record's ``nzgd_id``.
    results_dir : Path
        The folder of the results of the stage: the report that an AGS file
        gives for a record and the report that its PDF files give are each
        written there, to a file of its own (see
        :mod:`geotech_extract.borehole.results`).
    ags_log : Path
        Path of the CSV log of location-ID matching in the AGS files. Its
        parent folder is created.
    warnings_dir : Path
        The folder that receives the extraction status CSV of the AGS files.
        It is created.
    groundwater : Path
        Path of the CSV report of the water readings in the AGS files: every
        reading of each mined borehole and whether it was adopted as the
        borehole's groundwater depth. Its parent folder is created.
    increments : Path
        Path of the CSV report of the SPTs in the AGS files that were read
        from their blows by increment, with what each was given. Its parent
        folder is created.
    pdf_pages : Path
        Path of the CSV report of the pages of the PDF files: the depth
        scale of each page, the log it belongs to and whether it was read
        (see :func:`geotech_extract.borehole.miner.write_pages_report`). Its
        parent folder is created.
    parameters : BoreholeParameters
        The record types to mine, the density keywords to look for and the
        bounds of an accepted groundwater level.
    workers : int or None, optional
        The number of worker processes of each miner. None leaves each its
        own: the pool's default for the AGS files, one for each processor
        for the PDF files.
    """
    whole_index = read_index(record_index, empty_only=False)

    nzgd_index_df = whole_index[
        whole_index["TypeDisplay"].isin(list(parameters.record_types))
    ]
    # The name of each borehole as the AGS miner matches it to the locations
    # of a file: without the spaces around it.
    investigations = ags_miner.investigation_names(whole_index)

    pdf_files = []
    ags_files = []

    for nzgd_id in nzgd_index_df["nzgd_id"]:
        # The folder is listed once for both kinds of file.
        available_files = _entries(source_dir / str(nzgd_id))

        pdf_files.extend((nzgd_id, f) for f in _pdf_files_of(available_files))

        ags_file = _ags_file_of(nzgd_id, available_files)
        if ags_file is None:
            continue
        ags_files.append((nzgd_id, ags_file, investigations.get(nzgd_id)))
        # The files left out are counted, so that none is left out unseen.
        # The warning goes to the screen and the log: a file's name can hold
        # a person's name or an address, so it names none.
        left_out = [
            entry
            for entry in available_files
            if entry.suffix.lower() == suffixes.AGS and entry != ags_file
        ]
        if left_out:
            warnings.warn(
                f"record {nzgd_id}: AGS files of the record that are not mined, "
                f"since a record is mined from one alone: {len(left_out)}; the "
                "extraction status, all_spt_ags_extraction_status.csv, names the "
                "one that is",
                stacklevel=2,
            )

    ags_miner.mine_borehole_log(
        ags_files,
        results_dir,
        ags_log,
        warnings_dir,
        groundwater,
        parameters,
        increments,
        workers=workers,
    )
    # The depth at which each borehole ends, where the index gives one: it
    # bounds the parts of a log that is split over several PDF files. A depth
    # that is not a number or not above zero is none.
    final_depths = (
        {
            nzgd_id: depth
            for nzgd_id, depth in dict(
                zip(
                    nzgd_index_df["nzgd_id"],
                    pd.to_numeric(nzgd_index_df["FinalDepth"], errors="coerce"),
                    strict=True,
                )
            ).items()
            if depth > 0
        }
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
        results_dir,
        parameters,
        final_depths,
        names,
        pdf_pages,
        workers=workers,
    )
