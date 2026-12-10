"""Load the soundings of the CPT stage into a database of the new shape.

Each sheet (or file without sheets) that gave a trace is one reading of a
sounding: a row of ``cpt`` with its readings, how the trace was read, and
the values its own sheet gives beside it. A sheet that gave only values is
no sounding; its values are findings (:mod:`geotech_extract.db.findings`).

Where it sits in a run: ``gex build-db`` calls :func:`load` after
``records.load`` (``assemble.build``). It reads the stage's traces (one
file a record), its report of the sheets and its file of the values of
each sheet, and has the registry number every trace at once, so that a
trace under a new file name is told from one that stands beside its copy.
Curation, the Vs30 step and ``db/findings.py`` call :func:`as_stored` to
meet a sheet's name as the trace extraction stores it.

When you would change it: when the CPT stage writes a new column of a
trace, of the report of the sheets, or of the values of a sheet.

Be careful: a trace is known by its record, its file and its sheet as
stored (a hyphen is an underscore), and carried across a rename by
:func:`fingerprint` (docs/methods/the-ids.md, rules 4 and 5). A change of
either changes which id a trace keeps. ``tests/db/test_soundings.py`` pins
what the fingerprint is of, and that a sheet named with a hyphen meets its
values. A note of where a trace is from that :func:`_origin` does not know
stops the load. A file of traces that lacks a column of ``_OF_A_TRACE``, and
a file with a row for each sheet that lacks ``nzgd_id``, ``file_name``,
``sheet_name`` or another column read here, is refused in one line that says
to run ``gex extract --only cpt`` again. A column that this module comes to
read goes into those lists, and the CPT stage must write it in every file.
"""

import hashlib
import math
import sqlite3
from collections.abc import Collection, Hashable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from geotech_extract.cells import whole_number_text
from geotech_extract.db import schema, shape
from geotech_extract.db.records import RecordRefs, record_of
from geotech_extract.db.registry import Reading, Registry
from geotech_extract.inputs import (
    InputError,
    columns_of,
    refuse_lacking_columns,
    refusing_a_damaged_file,
    run_again,
)
from geotech_extract.result_files import TRACE
from geotech_extract.sounding_names import stored_sheet_name

_TRACE_COLUMNS = ["Depth", "qc", "fs", "u"]
_OF_A_TRACE = (*_TRACE_COLUMNS, "file_name", "sheet_name", "source_note")
"""The columns that are read of the stage's files of traces. The stage writes
each in every file (``geotech_extract/cpt/record.py``), a pore pressure that
a sheet does not give as an empty column."""
_KEY_OF_A_SHEET = ("nzgd_id", "file_name", "sheet_name")
"""The columns that name the sheet of a row, in the stage's files that have a
row for each sheet."""
_VALUE_COLUMNS = {
    "measured_gwl_m": "ground_water_level",
    "measured_gwl_kind": "gwl_method",
    "assumed_gwl_m": "assumed_ground_water_level",
    "assumed_gwl_kind": "assumed_gwl_method",
    "collapse_depth_m": "collapse_depth",
    "predrill_depth_m": "predrill_depth",
    "cone_area_ratio": "tip_net_area_ratio",
    "termination_class": "termination_reason",
    "termination_as_written": "termination_reason_as_written",
}
"""The columns of ``cpt`` that hold the values beside a trace, and the
columns of the stage's file of the values of each sheet that give them."""

_SOURCE_COLUMNS = {
    "depth_header_as_written": "depth_header",
    "depth_unit_stated": "depth_unit_stated",
    "depth_factor": "depth_factor",
    "qc_header_as_written": "qc_header",
    "qc_unit_stated": "qc_unit_stated",
    "qc_factor": "qc_factor",
    "fs_header_as_written": "fs_header",
    "fs_unit_stated": "fs_unit_stated",
    "fs_factor": "fs_factor",
    "u2_header_as_written": "u_header",
    "u2_unit_stated": "u_unit_stated",
    "u2_factor": "u_factor",
    "stated_conversions": "stated_conversions",
    "judged_conversions": "judged_conversions",
    "reader_marks": "notes",
}
"""The columns of ``cpt_trace_source`` and the columns of the stage's report
of the sheets that give them."""

OF_THE_REPORT_OF_SHEETS = (*_KEY_OF_A_SHEET, "outcome", *_SOURCE_COLUMNS.values())
"""The columns that are read of the stage's report of the sheets."""
OF_THE_VALUES_OF_SHEETS = (*_KEY_OF_A_SHEET, *_VALUE_COLUMNS.values())
"""The columns that are read of the stage's file of the values of each sheet."""


def fingerprint(trace: pd.DataFrame) -> str:
    """Make the fingerprint of a trace: of its readings and nothing else.

    Parameters
    ----------
    trace : pd.DataFrame
        The rows of one trace, with the columns ``Depth``, ``qc``, ``fs``
        and ``u``.

    Returns
    -------
    str
        A digest that two traces share if and only if they hold the same
        readings in the same order, whatever file and sheet they are from.
    """
    readings = np.ascontiguousarray(trace[_TRACE_COLUMNS].to_numpy(dtype="<f8"))
    return hashlib.sha256(readings.tobytes()).hexdigest()


def as_stored(sheet_name: object) -> str:
    """Write the name of a sheet as the trace extraction stores it.

    Parameters
    ----------
    sheet_name : object
        The name of a sheet, as a workbook has it or as a result file
        does; missing for a file without sheets.

    Returns
    -------
    str
        The name with every hyphen as an underscore (the trace extraction
        writes ``CPT-01`` as ``CPT_01``); empty for a file without sheets.
    """
    if sheet_name is None or (isinstance(sheet_name, float) and math.isnan(sheet_name)):
        return ""
    return stored_sheet_name(str(sheet_name))


def _given(value: object) -> Any:
    """Give a cell of a result file, or None for an empty one.

    Parameters
    ----------
    value : object
        A cell read by pandas.

    Returns
    -------
    Any
        None for a missing value and for empty text; a number as a Python
        number; anything else as it is.
    """
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, np.generic):
        return value.item()
    return value


def _by_sheet(
    path: Path, needed: Collection[str], kind: str
) -> dict[tuple[int, str, str], pd.Series]:
    """Read a result file that has a row for each sheet.

    Parameters
    ----------
    path : Path
        A CSV file with a row for each sheet.
    needed : Collection[str]
        The columns the file must have: :data:`OF_THE_REPORT_OF_SHEETS` or
        :data:`OF_THE_VALUES_OF_SHEETS`, which ``assemble.build`` also asks
        of it before a database is begun. Each begins with ``nzgd_id``,
        ``file_name`` and ``sheet_name``, which are read of every row.
    kind : str
        The kind of extraction that writes the file.

    Returns
    -------
    dict[tuple[int, str, str], pd.Series]
        The row of each sheet, by the record's number, the file and the
        name of the sheet as the trace extraction stores it.

    Raises
    ------
    InputError
        If the file lacks a column it must have (an earlier version of
        the extraction wrote it), is damaged, or two rows come to one
        sheet: the values of one would be given to the sounding of the
        other.
    """
    columns = columns_of(path, needed, kind)
    rows: dict[tuple[int, str, str], pd.Series] = {}
    # The names of files and sheets are text, whatever they look like: a
    # sheet may be named "01", "1e3" or "NA".
    with refusing_a_damaged_file(path, run_again(kind)):
        table = pd.read_csv(
            path,
            low_memory=False,
            dtype={"nzgd_id": str, "file_name": str, "sheet_name": str},
            keep_default_na=False,
            na_values={
                column: [""]
                for column in columns
                if column not in ("nzgd_id", "file_name", "sheet_name")
            },
        )
    for _, row in table.iterrows():
        key = (
            int(whole_number_text(row["nzgd_id"])),
            row["file_name"],
            as_stored(row["sheet_name"]),
        )
        if key in rows:
            raise InputError(
                f"{path.name} has two rows that come to sheet {key[2]!r} of "
                f"{key[1]} of record {key[0]}"
            )
        rows[key] = row
    return rows


def _origin(note: object) -> str:
    """Say what kind of file a trace was read from.

    Parameters
    ----------
    note : object
        The note the trace extraction gives a trace of an AGS file; empty
        for a trace of any other file.

    Returns
    -------
    str
        One of the words of ``cpt.trace_origin``.

    Raises
    ------
    ValueError
        If the note is one this function does not know.
    """
    text = _given(note)
    if text is None:
        return shape.FILE_OF_THE_INVESTIGATION
    if "digitis" in text and "AGS" in text:
        return shape.AGS_FILE_DIGITISED
    if text.removeprefix("from ") == "an AGS file":
        return shape.AGS_FILE
    raise InputError(f"unknown note of where a trace is from: {text!r}")


def refuse_a_file_of_traces_that_lacks_a_column(
    path: Path, columns: Collection[str]
) -> None:
    """Refuse a file of traces that lacks a column of ``_OF_A_TRACE``.

    :func:`_traces` calls this for every file as it reads it, and
    ``assemble.refuse_first_results_of_an_earlier_version`` for the first
    file, before a database is begun.

    Parameters
    ----------
    path : Path
        A file of traces of the stage.
    columns : Collection[str]
        The columns it has.

    Raises
    ------
    InputError
        If it lacks a column of ``_OF_A_TRACE``: an earlier version of the
        stage wrote it.
    """
    refuse_lacking_columns(
        f"{path.parent.name}/{path.name}", columns, _OF_A_TRACE, "cpt"
    )


def _traces(trace_dir: Path) -> Iterator[tuple[int, str, str, pd.DataFrame]]:
    """Go through the traces of the stage, in the order of their records.

    Parameters
    ----------
    trace_dir : Path
        The folder of the stage's files of traces, one for each record.

    Yields
    ------
    tuple[int, str, str, pd.DataFrame]
        The record's number, the file, the sheet as stored and the rows of
        each trace: within a record in the order of file and sheet.

    Raises
    ------
    InputError
        If a file lacks a column of ``_OF_A_TRACE``: an earlier version of
        the stage wrote it; or it is not a whole parquet file.
    """
    for path in sorted(trace_dir.glob("*.parquet"), key=lambda found: int(found.stem)):
        with refusing_a_damaged_file(path, run_again("cpt")):
            rows = pd.read_parquet(path)
        refuse_a_file_of_traces_that_lacks_a_column(path, rows.columns)
        groups: dict[tuple[Hashable, ...], pd.DataFrame] = {
            (str(file), as_stored(sheet)): trace
            for (file, sheet), trace in rows.groupby(  # ty: ignore[not-iterable]
                ["file_name", "sheet_name"], sort=False, dropna=False
            )
        }
        for file, sheet in sorted(groups):
            yield int(path.stem), str(file), str(sheet), groups[(file, sheet)]


def load(
    connection: sqlite3.Connection,
    trace_dir: Path,
    sheets_path: Path,
    sheet_values_path: Path,
    records: RecordRefs,
    registry: Registry,
    build_id: str,
) -> dict[tuple[int, str, str], int]:
    """Write the soundings of the CPT stage into a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records.
        The caller commits.
    trace_dir : Path
        The folder of the stage's files of traces, one for each record.
    sheets_path : Path
        The stage's report of the sheets: how each trace was read.
    sheet_values_path : Path
        The stage's file of the values that each sheet gives beside its
        trace.
    records : RecordRefs
        The ``record_id`` of each record and what the registry knows it by.
    registry : Registry
        The registry that numbers the readings.
    build_id : str
        The id of the build.

    Returns
    -------
    dict[tuple[int, str, str], int]
        The ``cpt_id`` of each trace, by the record's number, the file and
        the sheet as the trace extraction stores it.

    Raises
    ------
    KeyError
        If a trace is of a record that ``records`` does not hold.
    ValueError
        If a trace carries a note of its origin that is not known.
    """
    # The registry is given every trace at once, so that it can tell a
    # trace under a new file name from one that stands beside its copy.
    keys, readings = [], []
    for number, file, sheet, trace in _traces(trace_dir):
        known_by = record_of(records, number, "a trace").known_by
        keys.append((number, file, sheet))
        readings.append(
            Reading(shape.CPT, known_by, (file, sheet, ""), fingerprint(trace))
        )
    ids = dict(zip(keys, registry.number(readings, build_id), strict=True))

    sheets = {
        key: row
        for key, row in _by_sheet(sheets_path, OF_THE_REPORT_OF_SHEETS, "cpt").items()
        if _given(row.get("outcome")) == TRACE
    }
    values = _by_sheet(sheet_values_path, OF_THE_VALUES_OF_SHEETS, "cpt")
    for number, file, sheet, trace in _traces(trace_dir):
        cpt_id = ids[(number, file, sheet)]
        trace = trace[trace["Depth"].notna()]
        depths = trace["Depth"].to_numpy(dtype=float)
        of_sheet = values.get((number, file, sheet))
        beside = {
            column: None if of_sheet is None else _given(of_sheet.get(source))
            for column, source in _VALUE_COLUMNS.items()
        }
        connection.execute(
            schema.insert_sql(
                "cpt",
                (
                    "cpt_id",
                    "record_id",
                    "source_file",
                    "source_sheet",
                    "trace_origin",
                    "min_depth_m",
                    "max_depth_m",
                    "reading_count",
                    *beside,
                ),
            ),
            (
                cpt_id,
                records[number].record_id,
                file,
                sheet or None,
                _origin(trace["source_note"].iloc[0] if len(trace) else None),
                float(depths.min()) if len(depths) else None,
                float(depths.max()) if len(depths) else None,
                len(depths),
                *beside.values(),
            ),
        )
        measured = (
            trace[_TRACE_COLUMNS]
            .astype(object)
            .where(trace[_TRACE_COLUMNS].notna(), None)
        )
        connection.executemany(
            schema.insert_sql("cpt_reading"),
            (
                (cpt_id, place, *reading)
                for place, reading in enumerate(
                    measured.itertuples(index=False, name=None), start=1
                )
            ),
        )
        read_as = sheets.get((number, file, sheet))
        source = {
            column: None if read_as is None else _given(read_as.get(from_column))
            for column, from_column in _SOURCE_COLUMNS.items()
        }
        connection.execute(
            schema.insert_sql("cpt_trace_source", ("cpt_id", *source)),
            (cpt_id, *source.values()),
        )
    return ids
