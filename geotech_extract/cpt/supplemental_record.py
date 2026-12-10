"""Read the values beside the trace in the files of CPT records, and write them.

Every sheet of every workbook and text file of a CPT record is read
(:mod:`geotech_extract.cpt.supplemental`); an AGS file and the workbook of
another kind of test are not. Four files are written: the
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

Where it sits in a run: in the ``cpt`` stage, ``run.record_soundings`` calls
:func:`ends_of_traces` on the rows of the report of the sheets, then
:func:`read_record` with the sheets that the trace reader read.
:func:`read_record` calls ``supplemental.read_sheet`` for each sheet and
``supplemental_choice.choose``. ``run.extract_cpt_soundings`` opens three of
the files with :func:`writing_values` and writes each record in turn. The
file of the cells not understood is written last, by
``ValueWriters.write_unread``.
``gex build-db`` reads the values of each sheet and the findings.

When you would change it: to add a column or a file of the values. A new
label goes into ``supplemental_labels.py``
(docs/tasks/add-a-column-name-or-layout.md).

Be careful: the columns (``VALUE_COLUMNS``, ``RECORD_COLUMNS``,
``UNREAD_COLUMNS``) are those of stored files, and ``gex build-db`` reads
the values of each sheet by their names. The values are read after the
traces: the reader needs the depth at which each trace of a file ends, to
refuse a level or a predrill depth that is the depth of the test.
"""

import contextlib
import csv
import logging
import re
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from geotech_extract.cells import compared
from geotech_extract.cpt import grids, supplemental
from geotech_extract.cpt.record import record_files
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


def ends_of_traces(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[float]]:
    """Give the files of a record that gave a trace, each with where its traces end.

    Parameters
    ----------
    rows : Iterable[Mapping[str, Any]]
        The rows of the report of the sheets for one record: as
        :func:`geotech_extract.cpt.record.process_one_record` gives them,
        or read back from the report as text. Each row of a trace must give
        the depth at which the trace ends, as a number or the text of one:
        an empty or missing depth raises an error. The depth of any other
        row is not read.

    Returns
    -------
    dict[str, list[float]]
        The name of each file that gave a trace, in the order of the rows,
        with the depths in metres at which its traces end (a depth of 0
        among them).
    """
    files: dict[str, list[float]] = {}
    for row in rows:
        if row["outcome"] == TRACE:
            files.setdefault(row["file_name"], []).append(float(row["depth_to_m"]))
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
