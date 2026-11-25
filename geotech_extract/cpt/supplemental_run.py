"""Run the reading of the values beside the trace over the records of a source.

Every sheet of every file of a CPT record is read
(:mod:`geotech_extract.cpt.supplemental`). Four files are written: the
values of each sheet, which the database takes; every finding; the values
chosen for each record from the findings of all its files; and the cells
that hold a word of the values and were not understood.
"""

import csv
import logging
import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
from natsort import natsorted
from tqdm import tqdm

from geotech_extract.cpt import grids, supplemental
from geotech_extract.cpt.supplemental import (
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    TERMINATION_REASON,
    Choice,
    Finding,
)
from geotech_extract.pools import worker_pool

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

FINDING_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "quantity",
    "value",
    "kind",
    "label",
    "written",
    "row",
    "column",
    "note",
)
"""The columns of the report of every finding."""

RECORD_COLUMNS = (
    "nzgd_id",
    *(
        f"{value}{part}"
        for value in supplemental.VALUES
        for part in ("", "_kind", "_distinct", "_file", "_written")
    ),
)
"""The columns of the values chosen for each record."""

UNREAD_COLUMNS = ("records", "cells", "under_label", "text", "examples")
"""The columns of the report of the cells that were not understood."""

# The outcome of a sheet in the report of the CPT stage that gave a trace.
_TRACE = "trace"
# The files that are read: an AGS file gives only its table of readings.
_SUFFIXES = grids.WORKBOOK_SUFFIXES | grids.TEXT_SUFFIXES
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
        of all its files, with ``RECORD_COLUMNS``.
    unread_path : Path
        Where to write the cells that hold a word of the values and were not
        understood, counted, with ``UNREAD_COLUMNS``.
    workers : int, optional
        How many processes to run; one for each processor if not given.
    """
    index = pd.read_csv(index_path)
    cpt_ids = {
        str(record_id) for record_id in index.loc[index["Type"] == "SCP", "nzgd_id"]
    }
    of_the_trace = _traces(sheets_path)
    jobs = [
        (path, of_the_trace.get(path.name, {}))
        for path in natsorted(
            path
            for path in source_dir.glob("*")
            if path.is_dir() and path.name in cpt_ids
        )
    ]
    for path in (values_path, findings_path, record_values_path, unread_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    cells: Counter[tuple[str, str]] = Counter()
    records: dict[tuple[str, str], list[str]] = {}
    examples: dict[tuple[str, str], list[str]] = {}
    with (
        worker_pool(os.cpu_count() if workers is None else workers) as pool,
        values_path.open("w", newline="", encoding="utf-8") as values_file,
        findings_path.open("w", newline="", encoding="utf-8") as findings_file,
        record_values_path.open("w", newline="", encoding="utf-8") as records_file,
    ):
        values = csv.writer(values_file)
        findings = csv.writer(findings_file)
        of_records = csv.writer(records_file)
        values.writerow(VALUE_COLUMNS)
        findings.writerow(FINDING_COLUMNS)
        of_records.writerow(RECORD_COLUMNS)
        for read in tqdm(pool.imap(_read_job, jobs, chunksize=8), total=len(jobs)):
            values.writerows(read["values"])
            findings.writerows(read["findings"])
            of_records.writerow(read["record"])
            for record_id, where, label, text in read["unread"]:
                key = (_counted(label), _counted(text))
                cells[key] += 1
                if record_id not in records.setdefault(key, []):
                    records[key].append(record_id)
                    if len(examples.setdefault(key, [])) < _EXAMPLES:
                        examples[key].append(f"{record_id}:{where}")
    with unread_path.open("w", newline="", encoding="utf-8") as unread_file:
        unread = csv.writer(unread_file)
        unread.writerow(UNREAD_COLUMNS)
        for key in sorted(cells, key=lambda key: (-len(records[key]), key)):
            unread.writerow(
                [len(records[key]), cells[key], *key, " ".join(examples[key])]
            )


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
    files: dict[str, dict[str, list[float]]] = {}
    with sheets_path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["outcome"] == _TRACE:
                ends = files.setdefault(row["nzgd_id"], {}).setdefault(
                    row["file_name"], []
                )
                if row.get("depth_to_m"):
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
    return _A_NUMBER.sub("#", " ".join(text.lower().split()))[:_LONGEST_COUNTED]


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
    record_dir: Path, traces: Mapping[str, Sequence[float]]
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

    Returns
    -------
    dict[str, Any]
        ``values``: a row of ``VALUE_COLUMNS`` for each sheet that gives a
        value; ``findings``: a row of ``FINDING_COLUMNS`` for each finding;
        ``record``: the row of ``RECORD_COLUMNS`` of the record; ``unread``:
        for each cell that was not understood the record, the file with its
        sheet, the label and the text. A file that cannot be read gives
        nothing: the CPT stage reports it. Nor does the workbook of another
        kind of test (a dilatometer's).
    """
    record_id = record_dir.name
    values: list[list[Any]] = []
    findings: list[list[Any]] = []
    unread: list[tuple[str, str, str, str]] = []
    of_files: dict[str, list[Finding]] = {}
    for path in natsorted(path for path in record_dir.glob("*") if path.is_file()):
        if path.suffix.lower() not in _SUFFIXES:
            continue
        try:
            sheets = grids.read_sheets(path)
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
                [
                    record_id,
                    path.name,
                    sheet.name,
                    found.quantity,
                    "" if found.value is None else found.value,
                    found.kind,
                    found.label,
                    found.written,
                    found.row,
                    found.column,
                    found.note,
                ]
                for found in reading.findings
            )
            unread.extend(
                (record_id, f"{path.name}[{sheet.name}]", cell.label, cell.text)
                for cell in reading.unread
            )
            of_sheet = _sheet_row(supplemental.choose({path.name: reading.findings}))
            if any(cell != "" for cell in of_sheet):
                values.append([record_id, path.name, sheet.name, *of_sheet])
    chosen = supplemental.choose(of_files, set(traces))
    return {
        "values": values,
        "findings": findings,
        "record": [record_id, *_record_row(chosen)],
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


def _sheet_row(chosen: Mapping[str, Choice | None]) -> list[float | str]:
    """Write the values chosen among the findings of one sheet.

    Parameters
    ----------
    chosen : Mapping[str, Choice or None]
        What :func:`geotech_extract.cpt.supplemental.choose` gave for the
        findings of the sheet.

    Returns
    -------
    list[float or str]
        The cells of ``VALUE_COLUMNS`` after the name of the sheet. The
        groundwater level holds only a level that was measured, derived or
        stated; an assumed or estimated level has columns of its own.
    """
    reason = chosen[TERMINATION_REASON]
    return [
        "" if reason is None else reason.kind,
        _value(chosen[GROUNDWATER_LEVEL]),
        _kind(chosen[GROUNDWATER_LEVEL]),
        _value(chosen[CONE_AREA_RATIO]),
        _value(chosen[PREDRILL_DEPTH]),
        _value(chosen[ASSUMED_GROUNDWATER_LEVEL]),
        _kind(chosen[ASSUMED_GROUNDWATER_LEVEL]),
        _value(chosen[COLLAPSE_DEPTH]),
        "" if reason is None else reason.written,
    ]


def _record_row(chosen: Mapping[str, Choice | None]) -> list[float | int | str]:
    """Write the values chosen for a record.

    Parameters
    ----------
    chosen : Mapping[str, Choice or None]
        What :func:`geotech_extract.cpt.supplemental.choose` gave for the
        findings of all the files of the record.

    Returns
    -------
    list[float or int or str]
        The cells of ``RECORD_COLUMNS`` after the number of the record: of
        each value the value, its kind, the count of distinct values, the
        file and the value as written.
    """
    row: list[float | int | str] = []
    for value in supplemental.VALUES:
        choice = chosen[value]
        if choice is None:
            row += ["", "", "", "", ""]
        else:
            row += [
                _value(choice),
                choice.kind,
                choice.distinct,
                choice.file,
                choice.written,
            ]
    return row
