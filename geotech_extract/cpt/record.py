"""Extract the traces of one CPT record.

Every sheet of every data file of the record is read as a grid, the table of
a sounding is looked for in it, and its trace is made. What became of each
sheet goes to the report of the sheets: which rows were the header, which
column was taken for which quantity and on what name, the units, or why the
sheet gave no trace.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
from natsort import natsorted

from geotech_extract.cpt import grids, tables, trace
from geotech_extract.cpt.names import QUANTITIES
from geotech_extract.parameters import CptParameters

TRACE = "trace"
NO_TRACE = "no trace"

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
    "header",
)
"""The columns of the report of the sheets."""

_NO_FILES = ("no_files", "no files in the record directory")
_NO_DATA_FILES = ("no_data_files", "no data files (may contain pdf and cpt)")
_SHEET_SUFFIXES = grids.WORKBOOK_SUFFIXES | grids.TEXT_SUFFIXES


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
    table = tables.find_table(sheet.grid, rules)
    if isinstance(table, tables.NoTable):
        return _failure(
            record_name, file_name, sheet.name, "no_table", table.reason, table.header
        )
    header = tables.written(sheet.grid[table.names_row])
    made = trace.read_trace(sheet.grid, table, parameters)
    if isinstance(made, str):
        return _failure(record_name, file_name, sheet.name, "no_trace", made, header)
    # The rows of an AGS file's table are not rows of the file, nor are
    # those of a table made of rows of pairs.
    of_pairs = grids.PAIRS in sheet.notes
    of_the_file = (
        Path(file_name).suffix.lower() not in grids.AGS_SUFFIXES and not of_pairs
    )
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
        notes="; ".join((*sheet.notes, *table.notes, *made.notes)),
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


def read_record(record_dir: Path, parameters: CptParameters) -> list[SheetResult]:
    """Read every sheet of the data files of a record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's files.
    parameters : CptParameters
        The parameters of the extraction.

    Returns
    -------
    list[SheetResult]
        What became of each sheet: those of the workbooks and text files
        first, then those of the AGS files, the files of each kind in the
        order of their names. A file that cannot be read, or a record
        without a data file, gives one result that says so.
    """
    record_name = record_dir.name
    files = natsorted(path for path in record_dir.glob("*") if path.is_file())
    data_files = [
        *(path for path in files if path.suffix.lower() in _SHEET_SUFFIXES),
        *(path for path in files if path.suffix.lower() in grids.AGS_SUFFIXES),
    ]
    if not data_files:
        category, details = _NO_DATA_FILES if files else _NO_FILES
        return [_failure(record_name, None, None, category, details)]

    rules = tables.Rules.of(parameters)
    results = []
    for path in data_files:
        # Files are named for their record: "CPT_123_Raw01.xls" is of "CPT_123".
        named_for = "_".join(path.name.split("_")[:2])
        if named_for in parameters.known_special_cases:
            category, _, details = parameters.known_special_cases[named_for].partition(
                "-"
            )
            results.append(
                _failure(
                    record_name,
                    path.name,
                    grids.ONLY_SHEET,
                    category.strip(),
                    details.strip(),
                )
            )
            continue
        try:
            sheets = grids.read_sheets(path)
        except grids.NotReadError as error:
            results.append(
                _failure(
                    record_name,
                    path.name,
                    grids.ONLY_SHEET,
                    error.category,
                    error.details,
                )
            )
            continue
        results.extend(
            _read_sheet(record_name, path.name, sheet, rules, parameters)
            for sheet in sheets
        )
    return results


def process_one_record(
    record_dir: Path,
    parameters: CptParameters,
    trace_dir: Path,
    failed_dir: Path,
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
        if it has a trace, with the rows of every trace and the file and
        the sheet each is from.
    failed_dir : Path
        The folder for what gave no trace: one file named after the record,
        if any of its sheets gave none.

    Returns
    -------
    list[dict[str, Any]]
        The rows of the report of the sheets for this record.
    """
    try:
        results = read_record(record_dir, parameters)
    except Exception as error:  # noqa: BLE001 — one record must not stop the rest
        # A file that no one foresaw is reported as what gave no trace.
        details = f"{type(error).__name__}: {error}"
        results = [_failure(record_dir.name, None, None, "error", details)]
    traces = []
    failures = []
    for result in results:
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
                investigation_number=len(traces),
            )
        )
    trace_dir.mkdir(exist_ok=True, parents=True)
    failed_dir.mkdir(exist_ok=True, parents=True)
    if traces:
        pd.concat(traces, ignore_index=True).to_parquet(
            trace_dir / f"{record_dir.name}.parquet"
        )
    if failures:
        pd.DataFrame(failures).to_parquet(failed_dir / f"{record_dir.name}.parquet")
    return [result.report for result in results]
