"""Run the reading of the values beside the trace over the records of a source.

Every sheet of every file of a CPT record is read
(:mod:`geotech_extract.cpt.supplemental`). Four files are written: the
values of each sheet, which the database takes; every finding; the values
chosen for each record from the findings of all its files; and the cells
that hold a word of the values and were not understood.

The values chosen for a record are the reader's choice for the record as a
whole, made before curation: no predrill depth is judged by a sounding's
trace there. Curation judges a sounding's predrill depth by its trace and
gives a sheet of values to the sounding its name ties it to: the database
can hold another predrill depth than the record's, and gives each sounding
of a record its own values.
Nothing reads the file of the records afterwards; the values to use are
those of the database, by sounding.
"""

import contextlib
import csv
import logging
import os
import re
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from geotech_extract.cells import compared
from geotech_extract.cpt import grids, supplemental
from geotech_extract.cpt.record import record_files
from geotech_extract.cpt.run import cpt_record_dirs
from geotech_extract.cpt.supplemental import (
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    TERMINATION_REASON,
    Finding,
)
from geotech_extract.cpt.supplemental_choice import Choice, choose
from geotech_extract.fileio import writing_text
from geotech_extract.pools import imap_with_progress
from geotech_extract.result_files import FINDING_COLUMNS, TRACE

_LOG = logging.getLogger(__name__)

VALUE_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "termination_reason",
    "ground_water_level",
    "gwl_method",
    "tip_net_area_ratio",
    "predrill_depth",
    "assumed_ground_water_level",
    "assumed_gwl_method",
    "collapse_depth",
    "termination_reason_as_written",
)
"""The columns of the values of each sheet."""

# The columns of each value of a record: its value, kind, count of
# distinct values, file and value as written.
_RECORD_PARTS = ("", "_kind", "_distinct", "_file", "_written")
RECORD_COLUMNS = (
    "nzgd_id",
    *(f"{value}{part}" for value in supplemental.VALUES for part in _RECORD_PARTS),
)
"""The columns of the values chosen for each record."""

UNREAD_COLUMNS = ("records", "cells", "under_label", "text", "examples")
"""The columns of the report of the cells that were not understood."""

# How many records are named as examples of a cell that was not understood.
_EXAMPLES = 3
# The cells that were not understood are counted with their numbers as "#".
_A_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_LONGEST_COUNTED = 160


def extract_supplemental_values(
    index_path: Path,
    source_dir: Path,
    sheets_path: Path,
    values_path: Path,
    findings_path: Path,
    record_values_path: Path,
    unread_path: Path,
    workers: int | None = None,
) -> None:
    """Read the values beside the trace of every CPT record that has source files.

    Parameters
    ----------
    index_path : Path
        The record index; its ``Type`` column says which records are CPTs
        (``SCP``).
    source_dir : Path
        The folder of source files, one sub-folder for each record, named
        with the record's number.
    sheets_path : Path
        The report of the sheets of the CPT stage of the same run: it says
        from which files the trace of each record was read.
    values_path : Path
        Where to write the values of each sheet: a row for each sheet that
        gives one, with ``VALUE_COLUMNS``.
    findings_path : Path
        Where to write every finding, with ``FINDING_COLUMNS``.
    record_values_path : Path
        Where to write the values chosen for each record from the findings
        of all its files, with ``RECORD_COLUMNS``: the reader's choice for
        the record as a whole, before curation (see the module's notes).
    unread_path : Path
        Where to write the cells that hold a word of the values and were not
        understood, counted, with ``UNREAD_COLUMNS``.
    workers : int, optional
        How many processes to run; one for each processor if not given.
    """
    record_dirs = cpt_record_dirs(index_path, source_dir)
    of_the_trace = _traces(sheets_path)
    jobs = [(path, of_the_trace.get(path.name, {})) for path in record_dirs]
    for path in (values_path, findings_path, record_values_path, unread_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with (
        imap_with_progress(
            _read_job,
            jobs,
            processes=os.cpu_count() if workers is None else workers,
            chunksize=8,
        ) as reads,
        writing_values(values_path, findings_path, record_values_path) as writers,
    ):
        for read in reads:
            writers.write(read)
    writers.write_unread(unread_path)


@contextlib.contextmanager
def writing_values(
    values_path: Path, findings_path: Path, record_values_path: Path
) -> Generator["ValueWriters"]:
    """Open the files of the values of the records, to write them in order.

    Parameters
    ----------
    values_path : Path
        Where to write the values of each sheet, with ``VALUE_COLUMNS``.
    findings_path : Path
        Where to write every finding, with ``FINDING_COLUMNS``.
    record_values_path : Path
        Where to write the values chosen for each record, with
        ``RECORD_COLUMNS``.

    Yields
    ------
    ValueWriters
        The writers, each file's header written. The files are written
        through :func:`~geotech_extract.fileio.writing_text`, opened in this
        order: each takes its name when the block ends without an error,
        and a block that fails leaves none of them.
    """
    with (
        writing_text(values_path) as values_file,
        writing_text(findings_path) as findings_file,
        writing_text(record_values_path) as records_file,
    ):
        yield ValueWriters(values_file, findings_file, records_file)


class ValueWriters:
    """Write what was read of each record, and count the cells not understood.

    Parameters
    ----------
    values_file : TextIO
        The file of the values of each sheet, open to write.
    findings_file : TextIO
        The file of every finding, open to write.
    records_file : TextIO
        The file of the values chosen for each record, open to write.
    """

    def __init__(
        self, values_file: TextIO, findings_file: TextIO, records_file: TextIO
    ) -> None:
        """Write the header of each file."""
        self._values = csv.DictWriter(values_file, fieldnames=VALUE_COLUMNS)
        self._findings = csv.DictWriter(findings_file, fieldnames=FINDING_COLUMNS)
        self._of_records = csv.DictWriter(records_file, fieldnames=RECORD_COLUMNS)
        self._values.writeheader()
        self._findings.writeheader()
        self._of_records.writeheader()
        self._unread: dict[tuple[str, str], _Unread] = {}

    def write(self, read: Mapping[str, Any]) -> None:
        """Write what was read of a record, after the record before it.

        Parameters
        ----------
        read : Mapping[str, Any]
            What :func:`read_record` gives of the record. The records come
            in order, each once.
        """
        self._values.writerows(read["values"])
        self._findings.writerows(read["findings"])
        self._of_records.writerow(read["record"])
        for record_id, where, label, text in read["unread"]:
            counted = self._unread.setdefault(
                (_counted(label), _counted(text)), _Unread()
            )
            counted.cells += 1
            # The records come in order, each once: a record met again
            # is the last one counted.
            if counted.last != record_id:
                counted.last = record_id
                counted.records += 1
                if len(counted.examples) < _EXAMPLES:
                    counted.examples.append(f"{record_id}:{where}")

    def write_unread(self, unread_path: Path) -> None:
        """Write the cells not understood of the records written, counted.

        Parameters
        ----------
        unread_path : Path
            Where to write them, with ``UNREAD_COLUMNS``: a row for each
            kind of cell, those that most records hold first.
        """
        unread = self._unread
        with writing_text(unread_path) as unread_file:
            writer = csv.writer(unread_file)
            writer.writerow(UNREAD_COLUMNS)
            for key in sorted(unread, key=lambda key: (-unread[key].records, key)):
                counted = unread[key]
                writer.writerow(
                    [counted.records, counted.cells, *key, " ".join(counted.examples)]
                )


@dataclass
class _Unread:
    """How often one kind of cell was not understood.

    Attributes
    ----------
    cells : int
        The cells of that kind.
    records : int
        The records that hold one.
    last : str or None
        The last record counted.
    examples : list[str]
        The first records that hold one, each with its file and sheet.
    """

    cells: int = 0
    records: int = 0
    last: str | None = None
    examples: list[str] = field(default_factory=list)


def _traces(sheets_path: Path) -> dict[str, dict[str, list[float]]]:
    """Read from which files the trace of each record was read.

    Parameters
    ----------
    sheets_path : Path
        The report of the sheets of the CPT stage.

    Returns
    -------
    dict[str, dict[str, list[float]]]
        For each record that has a trace, the names of the files that gave
        one, each with the depths in metres at which its traces end.
    """
    with sheets_path.open(newline="", encoding="utf-8") as stream:
        return traces_of_rows(csv.DictReader(stream))


def traces_of_rows(
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, list[float]]]:
    """Give from which files the trace of each record was read, from rows of its report.

    Parameters
    ----------
    rows : Iterable[Mapping[str, Any]]
        Rows of the report of the sheets of the CPT stage: as its reader of
        a record gives them (a depth a float, or empty), or as they are read
        back from its file (every cell text, a cell that a row cut short
        lacks None). Either gives the same depths, to the bit.

    Returns
    -------
    dict[str, dict[str, list[float]]]
        For each record that has a trace, the names of the files that gave
        one, each with the depths in metres at which its traces end (a depth
        of 0 among them).
    """
    files: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        if row["outcome"] == TRACE:
            ends = files.setdefault(row["nzgd_id"], {}).setdefault(row["file_name"], [])
            # Only an empty cell is no depth: a depth of 0 is not empty text.
            if row.get("depth_to_m") not in ("", None):
                ends.append(float(row["depth_to_m"]))
    return files


def _counted(text: str) -> str:
    """Write a cell as it is counted among those that were not understood.

    Parameters
    ----------
    text : str
        A cell, or a label, as written.

    Returns
    -------
    str
        The text in lower case, its white space as single spaces and its
        numbers as ``#``, so that cells that differ only in a depth are
        counted together.
    """
    return _A_NUMBER.sub("#", compared(text))[:_LONGEST_COUNTED]


def _read_job(job: tuple[Path, Mapping[str, Sequence[float]]]) -> dict[str, Any]:
    """Read one record: the task of a worker process.

    Parameters
    ----------
    job : tuple[Path, Mapping[str, Sequence[float]]]
        The folder of the record, and the files its trace was read from
        with the depths at which their traces end.

    Returns
    -------
    dict[str, Any]
        What :func:`read_record` gives.
    """
    return read_record(job[0], job[1])


def read_record(
    record_dir: Path,
    traces: Mapping[str, Sequence[float]],
    read_sheets: Callable[[Path], list[grids.Sheet]] | None = None,
) -> dict[str, Any]:
    """Read the values beside the trace in every sheet of a record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record, named with its number.
    traces : Mapping[str, Sequence[float]]
        The names of the files the trace of the record was read from, each
        with the depths in metres at which its traces end: a value of a
        file that is the depth of its test is refused.
    read_sheets : Callable[[Path], list[grids.Sheet]], optional
        What reads a file as sheets, as
        :func:`geotech_extract.cpt.grids.read_sheets` does (and raises as
        it does); that function if not given.

    Returns
    -------
    dict[str, Any]
        ``values``: a row of ``VALUE_COLUMNS`` for each sheet that gives a
        value; ``findings``: a row of ``FINDING_COLUMNS`` for each finding
        (see :func:`geotech_extract.cpt.supplemental.finding_row`);
        ``record``: the row of ``RECORD_COLUMNS`` of the record (each row
        a mapping of its columns to its cells); ``unread``:
        for each cell that was not understood the record, the file with its
        sheet, the label and the text. A file that cannot be read gives
        nothing: the CPT stage reports it. Nor does the workbook of another
        kind of test (a dilatometer's).
    """
    record_id = record_dir.name
    values: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    unread: list[tuple[str, str, str, str]] = []
    of_files: dict[str, list[Finding]] = {}
    for path in record_files(record_dir):
        # An AGS file gives only its table of readings.
        if path.suffix.lower() not in grids.SHEET_SUFFIXES:
            continue
        try:
            sheets = (read_sheets or grids.read_sheets)(path)
        except grids.NotReadError:
            continue
        except Exception as error:  # noqa: BLE001 - one file must not stop the rest
            _LOG.warning("%s was not read: %s: %s", path, type(error).__name__, error)
            continue
        if supplemental.of_another_test(sheet.name for sheet in sheets):
            continue
        of_file = of_files.setdefault(path.name, [])
        for sheet in sheets:
            reading = supplemental.read_sheet(sheet, traces.get(path.name, ()))
            of_file.extend(reading.findings)
            findings.extend(
                supplemental.finding_row(record_id, path.name, sheet.name, found)
                for found in reading.findings
            )
            unread.extend(
                (record_id, f"{path.name}[{sheet.name}]", cell.label, cell.text)
                for cell in reading.unread
            )
            of_sheet = _sheet_row(choose({path.name: reading.findings}))
            if any(cell != "" for cell in of_sheet.values()):
                values.append(
                    {
                        "nzgd_id": record_id,
                        "file_name": path.name,
                        "sheet_name": sheet.name,
                        **of_sheet,
                    }
                )
    chosen = choose(of_files, set(traces))
    return {
        "values": values,
        "findings": findings,
        "record": {"nzgd_id": record_id, **_record_row(chosen)},
        "unread": unread,
    }


def _value(choice: Choice | None) -> float | str:
    """Write the value of a choice.

    Parameters
    ----------
    choice : Choice or None
        What was chosen for a value, if anything.

    Returns
    -------
    float or str
        The value; empty for no choice and for a choice without a value.
    """
    return "" if choice is None or choice.value is None else choice.value


def _kind(choice: Choice | None) -> str:
    """Write the kind of a choice that has a value.

    Parameters
    ----------
    choice : Choice or None
        What was chosen for a value, if anything.

    Returns
    -------
    str
        The kind; empty for no choice and for a choice without a value.
    """
    return "" if choice is None or choice.value is None else choice.kind


def _sheet_row(chosen: Mapping[str, Choice | None]) -> dict[str, float | str]:
    """Write the values chosen among the findings of one sheet.

    Parameters
    ----------
    chosen : Mapping[str, Choice or None]
        What :func:`geotech_extract.cpt.supplemental_choice.choose` gave for the
        findings of the sheet.

    Returns
    -------
    dict[str, float or str]
        The cells of ``VALUE_COLUMNS`` after the name of the sheet, by
        column. The groundwater level holds only a level that was measured,
        derived or stated; an assumed or estimated level has columns of its
        own.
    """
    reason = chosen[TERMINATION_REASON]
    return {
        "termination_reason": "" if reason is None else reason.kind,
        "ground_water_level": _value(chosen[GROUNDWATER_LEVEL]),
        "gwl_method": _kind(chosen[GROUNDWATER_LEVEL]),
        "tip_net_area_ratio": _value(chosen[CONE_AREA_RATIO]),
        "predrill_depth": _value(chosen[PREDRILL_DEPTH]),
        "assumed_ground_water_level": _value(chosen[ASSUMED_GROUNDWATER_LEVEL]),
        "assumed_gwl_method": _kind(chosen[ASSUMED_GROUNDWATER_LEVEL]),
        "collapse_depth": _value(chosen[COLLAPSE_DEPTH]),
        "termination_reason_as_written": "" if reason is None else reason.written,
    }


def _record_row(chosen: Mapping[str, Choice | None]) -> dict[str, float | int | str]:
    """Write the values chosen for a record.

    Parameters
    ----------
    chosen : Mapping[str, Choice or None]
        What :func:`geotech_extract.cpt.supplemental_choice.choose` gave for the
        findings of all the files of the record.

    Returns
    -------
    dict[str, float or int or str]
        The cells of ``RECORD_COLUMNS`` after the number of the record, by
        column: of each value the value, its kind, the count of distinct
        values, the file and the value as written.
    """
    row: dict[str, float | int | str] = {}
    for value in supplemental.VALUES:
        choice = chosen[value]
        cells = (
            ("", "", "", "", "")
            if choice is None
            else (
                _value(choice),
                choice.kind,
                choice.distinct,
                choice.file,
                choice.written,
            )
        )
        for part, cell in zip(_RECORD_PARTS, cells, strict=True):
            row[f"{value}{part}"] = cell
    return row
