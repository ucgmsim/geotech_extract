"""Extract the traces of one CPT record.

Every sheet of every workbook and text file of the record is read as a grid,
the table of a sounding is looked for in it, and its trace is made. An AGS
file is read only where none of those gives a trace: NZGD made most of the
AGS files itself, of the other files of the record, and such a copy may hold
rounded depths, or a pore pressure of zero where the file it was made of has
one. What became of each sheet goes to the report of the sheets: which rows
were the header, which column was taken for which quantity and on what name,
the units, where a trace of an AGS file is from, or why the sheet gave no
trace.

Where it sits in a run: in the ``cpt`` stage of ``gex extract``,
``run.record_soundings`` calls :func:`process_one_record` for each record.
For each sheet, ``_read_sheet`` calls
``grids.in_the_units_its_values_bear_out``, then ``tables.find_table``, then
``trace.read_trace``. The traces go to
``results/cpt_trace/<NZGD id>.parquet``, and what gave no trace to
``results/failed_cpt_trace/``. The rows of the report of the sheets go back
to ``run.py``, which writes them to ``results/cpt_sheets.csv``.
``supplemental_record.py`` lists the files of a record with
:func:`record_files` too.

When you would change it: to change which files of a record are read, and
in which order (such as the rule for an AGS file), or what a row of the
report of the sheets holds. A record whose files are known to be unusable is
listed in ``known_special_cases`` of the settings, not here.

Be careful: the reasons and notes of the report of the sheets, such as
``_AGS_NOT_NEEDED`` and ``_NO_OTHER_FILE``, and the categories of
``results/failed_cpt_trace/`` are stored words.
``gex build-db`` reads each file of ``results/cpt_trace/`` as a whole trace,
so the file takes its name only when it is whole
(``tests/cpt/test_record.py`` checks it).
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
from natsort import natsorted

from geotech_extract.cpt import grids, tables, trace
from geotech_extract.cpt.names import QUANTITIES
from geotech_extract.fileio import atomic_path
from geotech_extract.files import suffixes
from geotech_extract.parameters import CptParameters
from geotech_extract.result_files import NO_TRACE, NOT_USED, TRACE

REPORT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "outcome",
    "reason",
    "combination",
    "combination_listed",
    "header_rows",
    "first_data_row",
    "rows",
    "depth_from_m",
    "depth_to_m",
    *(
        f"{quantity}_{what}"
        for quantity in QUANTITIES
        for what in ("column", "header", "unit_stated", "factor")
    ),
    "stated_conversions",
    "judged_conversions",
    "notes",
    "source_note",
    "header",
)
"""The columns of the report of the sheets."""

_NO_FILES = ("no_files", "no files in the record directory")
_NO_DATA_FILES = (
    "no_data_files",
    "no data files (the record may hold reports as PDF files)",
)
# The failure of the worksheets of a workbook that have one name once
# stored (see :func:`geotech_extract.cpt.grids.read_sheets`).
SAME_SHEET_NAME = "same_sheet_name"
_AGS_NOT_NEEDED = (
    "another file of the record gives a trace: an AGS file is read only where none does"
)
# NZGD digitised some records that hold no file of readings: the readings of
# such an AGS file lie on straight lines between points, as those read off
# the plot of a report do.
_NO_OTHER_FILE = (
    "the record holds no other file of readings, so that these may have been "
    "read off a plot"
)


@dataclass(frozen=True)
class SheetResult:
    """What became of a sheet, or of a file or a record that gave no sheet.

    Attributes
    ----------
    file_name : str or None
        The file; None where the record has no data file.
    sheet_name : str or None
        The sheet; None likewise.
    made : trace.Trace or None
        The trace, if the sheet gave one.
    category : str
        A short name for why there is no trace; empty if there is one.
    report : dict[str, Any]
        The row of the report of the sheets.
    """

    file_name: str | None
    sheet_name: str | None
    made: trace.Trace | None
    category: str
    report: dict[str, Any]


def _report_row(
    record_name: str, file_name: str | None, sheet_name: str | None
) -> dict:
    """Start a row of the report of the sheets.

    Parameters
    ----------
    record_name : str
        The name of the record's folder.
    file_name : str or None
        The file, if the row is of a file or a sheet.
    sheet_name : str or None
        The sheet, if the row is of a sheet.

    Returns
    -------
    dict
        A row with every column of the report, empty but for these three.
    """
    row: dict[str, Any] = dict.fromkeys(REPORT_COLUMNS, "")
    row.update(
        nzgd_id=record_name, file_name=file_name or "", sheet_name=sheet_name or ""
    )
    return row


def _cells(row: tuple[Any, ...]) -> str:
    """Write the cells of a row for the report.

    Parameters
    ----------
    row : tuple[Any, ...]
        The cells of a row that hold something.

    Returns
    -------
    str
        The cells, each with its white space made single spaces, with bars
        between them.
    """
    return " | ".join(" ".join(str(cell).split()) for cell in row)


def _failure(
    record_name: str,
    file_name: str | None,
    sheet_name: str | None,
    category: str,
    details: str,
    header: tuple[Any, ...] = (),
) -> SheetResult:
    """Make the result of something that gave no trace.

    Parameters
    ----------
    record_name : str
        The name of the record's folder.
    file_name : str or None
        The file, if there is one.
    sheet_name : str or None
        The sheet, if there is one.
    category : str
        A short name for the kind of failure.
    details : str
        Why there is no trace.
    header : tuple[Any, ...], optional
        The cells of the row that came nearest to a header.

    Returns
    -------
    SheetResult
        The result, with its row of the report.
    """
    row = _report_row(record_name, file_name, sheet_name)
    row.update(outcome=NO_TRACE, reason=details, header=_cells(header))
    return SheetResult(file_name, sheet_name, None, category, row)


def _read_sheet(
    record_name: str,
    file_name: str,
    sheet: grids.Sheet,
    rules: tables.Rules,
    parameters: CptParameters,
) -> SheetResult:
    """Look for the trace of a sounding in a sheet.

    Parameters
    ----------
    record_name : str
        The name of the record's folder.
    file_name : str
        The file the sheet is of.
    sheet : grids.Sheet
        The sheet.
    rules : tables.Rules
        The names of the columns and what to do with them.
    parameters : CptParameters
        The parameters of the extraction.

    Returns
    -------
    SheetResult
        The trace with its row of the report, or why there is none.
    """
    if sheet.refusal:
        return _failure(
            record_name, file_name, sheet.name, SAME_SHEET_NAME, sheet.refusal
        )
    placeholders = trace.with_single_precision(
        parameters.known_missing_value_placeholders
    )
    grid, units_notes, refusal = grids.in_the_units_its_values_bear_out(
        sheet, rules.names, placeholders
    )
    if refusal is not None:
        return _failure(record_name, file_name, sheet.name, *refusal)
    table = tables.find_table(grid, rules)
    if isinstance(table, tables.NoTable):
        return _failure(
            record_name, file_name, sheet.name, "no_table", table.reason, table.header
        )
    header = tables.written(grid[table.names_row])
    made = trace.read_trace(grid, table, parameters, of_an_ags_file=bool(sheet.source))
    if isinstance(made, str):
        return _failure(record_name, file_name, sheet.name, "no_trace", made, header)
    # The rows of an AGS file's table (a sheet with a source) are not rows of
    # the file, nor are those of a table made of rows that hold the names (a
    # sheet with notes).
    of_pairs = grids.PAIRS in sheet.notes
    of_the_file = not sheet.source and not sheet.notes
    source_note = f"from {sheet.source}" if sheet.source else ""
    row = _report_row(record_name, file_name, sheet.name)
    row.update(
        outcome=TRACE,
        combination=" | ".join(column.name for column in table.columns.values()),
        combination_listed=table.listed,
        # Rows and columns are counted from 1, as a spreadsheet shows them.
        header_rows=(
            ";".join(str(index + 1) for index in table.header_rows)
            if of_the_file
            else ""
        ),
        first_data_row=table.data_rows[0] + 1 if of_the_file else "",
        rows=len(made.data),
        depth_from_m=float(made.data["Depth"].min()),
        depth_to_m=float(made.data["Depth"].max()),
        stated_conversions=made.stated,
        judged_conversions=made.judged,
        notes="; ".join((*sheet.notes, *units_notes, *table.notes, *made.notes)),
        source_note=source_note,
        header=_cells(header),
    )
    for quantity, column in table.columns.items():
        # In a row of pairs the value stands after its name.
        row[f"{quantity}_column"] = (
            2 * column.index + 2 if of_pairs else column.index + 1
        )
        row[f"{quantity}_header"] = column.header
        row[f"{quantity}_unit_stated"] = column.unit or ""
        row[f"{quantity}_factor"] = made.factors[quantity]
    return SheetResult(file_name, sheet.name, made, "", row)


def record_files(record_dir: Path) -> list[Path]:
    """List the files of a record's folder.

    Parameters
    ----------
    record_dir : Path
        The folder of a record.

    Returns
    -------
    list[Path]
        Its files (not the folders in it), in the natural order of their
        names.
    """
    return natsorted(path for path in record_dir.glob("*") if path.is_file())


def read_record(
    record_dir: Path,
    parameters: CptParameters,
    read_sheets: Callable[[Path], list[grids.Sheet]] | None = None,
) -> list[SheetResult]:
    """Read every sheet of the data files of a record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's files.
    parameters : CptParameters
        The parameters of the extraction.
    read_sheets : Callable[[Path], list[grids.Sheet]], optional
        What reads a file as sheets, as
        :func:`geotech_extract.cpt.grids.read_sheets` does (and raises as
        it does); that function if not given.

    Returns
    -------
    list[SheetResult]
        What became of each sheet: those of the workbooks and text files
        first, then those of the AGS files, the files of each kind in the
        order of their names. A file that cannot be read, or a record
        without a data file, gives one result that says so. Where a
        workbook or a text file gives a trace, an AGS file is not read, and
        its result says so.
    """
    record_name = record_dir.name
    files = record_files(record_dir)
    sheet_files = [
        path for path in files if path.suffix.lower() in grids.SHEET_SUFFIXES
    ]
    ags_files = [path for path in files if path.suffix.lower() == suffixes.AGS]
    if not sheet_files and not ags_files:
        category, details = _NO_DATA_FILES if files else _NO_FILES
        return [_failure(record_name, None, None, category, details)]

    rules = tables.Rules.of(parameters)
    results: list[SheetResult] = []
    for path in sheet_files:
        results.extend(_read_file(record_name, path, rules, parameters, read_sheets))
    if any(result.made is not None for result in results):
        for path in ags_files:
            row = _report_row(record_name, path.name, grids.ONLY_SHEET)
            row.update(outcome=NOT_USED, reason=_AGS_NOT_NEEDED)
            results.append(SheetResult(path.name, grids.ONLY_SHEET, None, "", row))
        return results
    for path in ags_files:
        for result in _read_file(record_name, path, rules, parameters, read_sheets):
            # A trace that NZGD digitised, of a record that holds no workbook
            # and no text file, may have been read off a plot.
            if not sheet_files and result.report["source_note"] == (
                f"from {grids.DIGITISED}"
            ):
                result.report["source_note"] += f"; {_NO_OTHER_FILE}"
            results.append(result)
    return results


def _read_file(
    record_name: str,
    path: Path,
    rules: tables.Rules,
    parameters: CptParameters,
    read_sheets: Callable[[Path], list[grids.Sheet]] | None = None,
) -> list[SheetResult]:
    """Read every sheet of a data file of a record.

    Parameters
    ----------
    record_name : str
        The name of the record's folder.
    path : Path
        A workbook, a text file or an AGS file.
    rules : tables.Rules
        The names of the columns and what to do with them.
    parameters : CptParameters
        The parameters of the extraction.
    read_sheets : Callable[[Path], list[grids.Sheet]], optional
        What reads the file as sheets; :func:`grids.read_sheets` if not
        given.

    Returns
    -------
    list[SheetResult]
        What became of each sheet of the file; one result that says why,
        if the file is known to be unusable or cannot be read.
    """
    # Files are named for their record: "CPT_123_Raw01.xls" is of "CPT_123".
    named_for = "_".join(path.name.split("_")[:2])
    if named_for in parameters.known_special_cases:
        category, _, details = parameters.known_special_cases[named_for].partition("-")
        return [
            _failure(
                record_name,
                path.name,
                grids.ONLY_SHEET,
                category.strip(),
                details.strip(),
            )
        ]
    try:
        sheets = (read_sheets or grids.read_sheets)(path)
    except grids.NotReadError as error:
        return [
            _failure(
                record_name, path.name, grids.ONLY_SHEET, error.category, error.details
            )
        ]
    return [
        _read_sheet(record_name, path.name, sheet, rules, parameters)
        for sheet in sheets
    ]


def process_one_record(
    record_dir: Path,
    parameters: CptParameters,
    trace_dir: Path,
    failed_dir: Path,
    read_sheets: Callable[[Path], list[grids.Sheet]] | None = None,
) -> list[dict[str, Any]]:
    """Extract the traces of a record and write them.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's files.
    parameters : CptParameters
        The parameters of the extraction.
    trace_dir : Path
        The folder for the record's traces: one file named after the record,
        if it has a trace, with the rows of every trace, the file and the
        sheet each is from and, for a trace of an AGS file, a note of where
        that file is from. It takes its name only when it is whole.
    failed_dir : Path
        The folder for what gave no trace: one file named after the record,
        if any of its sheets gave none. An AGS file that was not needed is
        not among them.
    read_sheets : Callable[[Path], list[grids.Sheet]], optional
        What reads a file as sheets, as :func:`read_record` takes it.

    Returns
    -------
    list[dict[str, Any]]
        The rows of the report of the sheets for this record.
    """
    try:
        results = read_record(record_dir, parameters, read_sheets)
    except Exception as error:  # noqa: BLE001 — one record must not stop the rest
        # A file that no one foresaw is reported as what gave no trace.
        details = f"{type(error).__name__}: {error}"
        results = [_failure(record_dir.name, None, None, "error", details)]
    traces = []
    failures = []
    for result in results:
        if result.report["outcome"] == NOT_USED:
            continue
        if result.made is None:
            failures.append(
                {
                    "record_name": record_dir.name,
                    "file_name": result.file_name,
                    "sheet_name": result.sheet_name,
                    "category": result.category,
                    "details": result.report["reason"],
                    "failed_extraction_index": len(failures),
                }
            )
            continue
        traces.append(
            result.made.data.assign(
                file_name=result.file_name,
                sheet_name=result.sheet_name,
                explicit_unit_conversions=result.made.stated,
                inferred_unit_conversions=result.made.judged,
                source_note=result.report["source_note"],
                investigation_number=len(traces),
            )
        )
    trace_dir.mkdir(exist_ok=True, parents=True)
    failed_dir.mkdir(exist_ok=True, parents=True)
    if traces:
        # A build reads every file of the folder as a whole trace: one cut
        # short by a full disk or a stop must not take the record's name.
        with atomic_path(trace_dir / f"{record_dir.name}.parquet") as temporary:
            pd.concat(traces, ignore_index=True).to_parquet(temporary)
    if failures:
        pd.DataFrame(failures).to_parquet(failed_dir / f"{record_dir.name}.parquet")
    return [result.report for result in results]
