"""The CPT stage's runner: the traces and the values beside them, in one pass over the records.

Reading a workbook or a text file into sheets is most of the work of the
reader of the traces (:mod:`geotech_extract.cpt.record`) and of the reader of
the values beside them (:mod:`geotech_extract.cpt.supplemental_record`): each
file of a record is read once and its sheets given to both readers. The
records are read in worker processes, one record a task, and what each gives
is written in the order of the records.

Where it sits in a run: ``gex extract`` (``pipeline.extract``) calls
:func:`extract_cpt_soundings` for the ``cpt`` stage. It lists the CPT records
(type ``SCP`` in the record index) with :func:`cpt_record_dirs`. For each
record, :func:`record_soundings` calls ``record.process_one_record``, then
``supplemental_record.ends_of_traces`` and ``supplemental_record.read_record``.
This file writes ``results/cpt_sheets.csv``, three files of
``results/supplemental_values/`` through ``supplemental_record.writing_values``,
and last the file of the cells not understood, by ``write_unread``;
``record.py`` writes the traces.

When you would change it: to add a file of results to the stage. A new rule
of reading goes into the readers, not here.

Be careful: the two readers share the sheets of a file, so neither may
change a sheet it is given (``tests/cpt/test_run.py`` checks it).
"""

import csv
import functools
import os
from pathlib import Path
from typing import Any

from natsort import natsorted

from geotech_extract.cpt import grids, record, supplemental_record
from geotech_extract.fileio import writing_text
from geotech_extract.files.records import read_index
from geotech_extract.parameters import CptParameters
from geotech_extract.pools import imap_with_progress


class _ReadOnce:
    """Read each file of one record into sheets once, and give them as often as asked.

    The sheets given are the very ones read: no reader changes the sheets
    it is given. A file whose reading raised raises that error again each
    time it is asked for, so that each reader meets it as it would have met
    it reading the file itself.
    """

    def __init__(self) -> None:
        """Start with no file read."""
        self._sheets: dict[Path, list[grids.Sheet]] = {}
        self._errors: dict[Path, Exception] = {}

    def clear(self) -> None:
        """Forget every file read and every error kept.

        A kept error holds its traceback, whose frames hold this memo: until
        it is emptied the memo and the sheets of the record are a cycle that
        waits for the collector.
        """
        self._sheets.clear()
        self._errors.clear()

    def __call__(self, path: Path) -> list[grids.Sheet]:
        """Give the sheets of a file, as :func:`grids.read_sheets` gives them.

        Parameters
        ----------
        path : Path
            A file of the record.

        Returns
        -------
        list[grids.Sheet]
            Its sheets, read the first time they are asked for.
        """
        if path in self._errors:
            raise self._errors[path]
        if path not in self._sheets:
            try:
                self._sheets[path] = grids.read_sheets(path)
            except Exception as error:
                self._errors[path] = error
                raise
        return self._sheets[path]


def record_soundings(
    record_dir: Path,
    parameters: CptParameters,
    trace_dir: Path,
    failed_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract the traces of a record and read the values beside them: the task of a worker process.

    Each file of the record is read once (:class:`_ReadOnce`), for the trace
    reader first and then for the reader of the values. A file the trace
    reader did not read (an AGS file, or a file of a record known to be
    unusable, or one after an error that stopped it) is read by the reader
    of the values itself, if it reads it.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's files, named with its number.
    parameters : CptParameters
        The parameters of the extraction.
    trace_dir : Path
        The folder for the record's traces
        (:func:`geotech_extract.cpt.record.process_one_record`).
    failed_dir : Path
        The folder for what gave no trace.

    Returns
    -------
    tuple[list[dict[str, Any]], dict[str, Any]]
        The rows of the report of the sheets for the record, as
        :func:`geotech_extract.cpt.record.process_one_record` gives them,
        and what :func:`geotech_extract.cpt.supplemental_record.read_record`
        gives of its values, told the files its trace was read from and
        where each of their traces ends.
    """
    read_once = _ReadOnce()
    try:
        rows = record.process_one_record(
            record_dir, parameters, trace_dir, failed_dir, read_sheets=read_once
        )
        ends = supplemental_record.ends_of_traces(rows)
        return rows, supplemental_record.read_record(
            record_dir, ends, read_sheets=read_once
        )
    finally:
        read_once.clear()


def cpt_record_dirs(index_path: Path, source_dir: Path) -> list[Path]:
    """List the folders of the CPT records of a source.

    Parameters
    ----------
    index_path : Path
        The record index; its ``Type`` column says which records are CPTs
        (``SCP``).
    source_dir : Path
        The folder of source files, one sub-folder for each record, named
        with the record's number.

    Returns
    -------
    list[Path]
        The folder of each CPT record that has one, in natural order of
        their names.
    """
    index = read_index(index_path, empty_only=False, in_chunks=True)
    cpt_ids = {
        str(record_id) for record_id in index.loc[index["Type"] == "SCP", "nzgd_id"]
    }
    return natsorted(
        path for path in source_dir.glob("*") if path.is_dir() and path.name in cpt_ids
    )


def extract_cpt_soundings(
    index_path: Path,
    source_dir: Path,
    trace_dir: Path,
    failed_dir: Path,
    sheets_path: Path,
    values_path: Path,
    findings_path: Path,
    record_values_path: Path,
    unread_path: Path,
    parameters: CptParameters,
    workers: int | None = None,
) -> None:
    """Extract the CPT traces and read the values beside them, in one pass over the records.

    Every CPT record that has source files is read once
    (:func:`record_soundings`), and the files of its traces, the report of
    the sheets and the files of the values written. The report of the
    sheets and the three files of the values are open, under temporary
    names, before any record is read, and take their names when every record
    has been read; the report of the cells not understood is written after
    them.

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
    values_path : Path
        Where to write the values of each sheet, with
        :data:`~geotech_extract.cpt.supplemental_record.VALUE_COLUMNS`.
    findings_path : Path
        Where to write every finding.
    record_values_path : Path
        Where to write the values chosen for each record from the findings
        of all its files.
    unread_path : Path
        Where to write the cells that hold a word of the values and were not
        understood, counted.
    parameters : CptParameters
        The parameters of the extraction.
    workers : int, optional
        How many processes to run; one for each processor if not given.
    """
    record_dirs = cpt_record_dirs(index_path, source_dir)
    read = functools.partial(
        record_soundings,
        parameters=parameters,
        trace_dir=trace_dir,
        failed_dir=failed_dir,
    )
    for path in (
        sheets_path,
        values_path,
        findings_path,
        record_values_path,
        unread_path,
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
    with (
        imap_with_progress(
            read,
            record_dirs,
            processes=os.cpu_count() if workers is None else workers,
            stage="cpt",
        ) as results,
        writing_text(sheets_path) as report,
        supplemental_record.writing_values(
            values_path, findings_path, record_values_path
        ) as values,
    ):
        sheets = csv.DictWriter(report, fieldnames=record.REPORT_COLUMNS)
        sheets.writeheader()
        for rows, of_values in results:
            sheets.writerows(rows)
            values.write(of_values)
    values.write_unread(unread_path)
