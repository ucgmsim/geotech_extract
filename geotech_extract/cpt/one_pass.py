"""Extract the CPT traces and read the values beside them in one pass over the records.

Reading a workbook or a text file into sheets is most of the work of the
trace stage (:mod:`geotech_extract.cpt.run`) and of the stage of the values
beside the trace (:mod:`geotech_extract.cpt.supplemental_run`). Where both
are run together, each file of a record is read once and its sheets given to
both readers, which write what each writes when it is run alone.
"""

from pathlib import Path
from typing import Any

from geotech_extract.cpt import grids, record, supplemental_run
from geotech_extract.parameters import CptParameters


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


def read_both(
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
        and what :func:`geotech_extract.cpt.supplemental_run.read_record`
        gives of its values, told the files its trace was read from and
        where each of their traces ends.
    """
    read_once = _ReadOnce()
    rows = record.process_one_record(
        record_dir, parameters, trace_dir, failed_dir, read_sheets=read_once
    )
    ends = supplemental_run.traces_of_rows(rows).get(record_dir.name, {})
    return rows, supplemental_run.read_record(record_dir, ends, read_sheets=read_once)
