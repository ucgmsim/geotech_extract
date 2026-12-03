"""Run the CPT trace extraction over the records of a source."""

import csv
import functools
import os
from pathlib import Path

import pandas as pd
from natsort import natsorted
from tqdm import tqdm

from geotech_extract.cpt import record
from geotech_extract.fileio import writing_text
from geotech_extract.parameters import CptParameters
from geotech_extract.pools import worker_pool


def extract_traces(
    index_path: Path,
    source_dir: Path,
    trace_dir: Path,
    failed_dir: Path,
    sheets_path: Path,
    parameters: CptParameters,
    workers: int | None = None,
) -> None:
    """Extract the CPT traces of every CPT record that has source files.

    Parameters
    ----------
    index_path : Path
        The record index; its ``Type`` column says which records are CPTs
        (``SCP``).
    source_dir : Path
        The folder of source files, one sub-folder for each record, named
        with the record's number.
    trace_dir : Path
        The folder for the traces: a file for each record that has one.
    failed_dir : Path
        The folder for what gave no trace: a file for each record that has
        a sheet without one.
    sheets_path : Path
        Where to write the report of the sheets: a row for each sheet read,
        which says how it was read or why it gave no trace.
    parameters : CptParameters
        The parameters of the extraction.
    workers : int, optional
        How many processes to run; one for each processor if not given.
    """
    index = pd.read_csv(index_path)
    cpt_ids = {
        str(record_id) for record_id in index.loc[index["Type"] == "SCP", "nzgd_id"]
    }
    record_dirs = natsorted(
        path for path in source_dir.glob("*") if path.is_dir() and path.name in cpt_ids
    )
    process = functools.partial(
        record.process_one_record,
        parameters=parameters,
        trace_dir=trace_dir,
        failed_dir=failed_dir,
    )
    sheets_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        worker_pool(os.cpu_count() if workers is None else workers) as pool,
        writing_text(sheets_path) as report,
    ):
        writer = csv.DictWriter(report, fieldnames=record.REPORT_COLUMNS)
        writer.writeheader()
        for rows in tqdm(pool.imap(process, record_dirs), total=len(record_dirs)):
            writer.writerows(rows)
