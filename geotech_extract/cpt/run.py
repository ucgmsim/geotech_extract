"""Extract CPT data arrays from NZGD source files."""

import functools
import multiprocessing as mp
import os
from pathlib import Path

import pandas as pd
from natsort import natsorted
from tqdm import tqdm

from geotech_extract.cpt import workflow
from geotech_extract.parameters import CptParameters


def extract_traces(
    index_path: Path,
    source_dir: Path,
    trace_dir: Path,
    failed_dir: Path,
    parameters: CptParameters,
    workers: int | None = None,
) -> None:
    """Extract the CPT data arrays of every CPT record that has source files.

    The CPT records are those the index gives the type ``SCP``. Each one with
    a folder in ``source_dir`` is processed in a worker process, in the
    natural sort order of the folder names.

    Parameters
    ----------
    index_path : Path
        The record index, a CSV file with the columns ``nzgd_id`` and ``Type``.
    source_dir : Path
        The folder of source files, holding one folder per record that is
        named with the record's ID.
    trace_dir : Path
        The folder to write the extracted data to, one parquet file per
        record. It is created when the first record is written.
    failed_dir : Path
        The folder to write information about failed extractions to, one
        parquet file per record. It is created when the first record is
        written.
    parameters : CptParameters
        The CPT extraction parameters, which every worker process is given.
    workers : int or None, optional
        The number of worker processes. None means one per CPU.

    Returns
    -------
    None

    Raises
    ------
    ValueError
        If something in ``source_dir`` has a name that is not an integer.
    """
    nzgd_index_df = pd.read_csv(str(index_path))

    cpt_nzgd_ids = set(
        nzgd_index_df[nzgd_index_df["Type"] == "SCP"]["nzgd_id"].tolist()
    )

    # A particularly challenging CPT to extract due to it having conflicting headers
    # cpt_nzgd_ids = [218101]

    downloaded_nzgd_paths = natsorted(list(source_dir.glob("*")))

    cpt_paths = [
        path for path in downloaded_nzgd_paths if int(path.name) in cpt_nzgd_ids
    ]

    num_workers = os.cpu_count() if workers is None else workers

    # Discard each return value as it arrives; process_one_record returns None.
    with mp.Pool(processes=num_workers) as pool:
        for _ in tqdm(
            pool.imap(
                functools.partial(
                    workflow.process_one_record,
                    parameters=parameters,
                    trace_dir=trace_dir,
                    failed_dir=failed_dir,
                ),
                cpt_paths,
            ),
            total=len(cpt_paths),
        ):
            pass
