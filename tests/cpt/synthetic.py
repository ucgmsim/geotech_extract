"""Synthetic CPT source files for the tests of the CPT entry functions."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import openpyxl

ROWS = 40
# A cone resistance far above the rest of a trace. No packaged default lists
# it as a missing-value placeholder.
SPIKE = 1234.5


def depths() -> list[float]:
    """Return the depth of each row, in metres."""
    return [round(0.02 * (row + 1), 2) for row in range(ROWS)]


def cone_resistances(scale: float, spike_row: int | None = None) -> list[float]:
    """Return the cone resistance of each row, as it is written to a file."""
    values = [round(scale * (1.25 + 0.11 * row), 3) for row in range(ROWS)]
    if spike_row is not None:
        values[spike_row] = SPIKE
    return values


def trace_csv(
    qc_header: str,
    qc_values: Sequence[float],
    preamble: Sequence[str] = (),
    time_column: bool = True,
) -> str:
    """Build the text of a CSV file that holds one CPT trace.

    The file has the four columns of a trace and, unless ``time_column`` is
    False, a fifth with the time of each row.
    """
    lines = [*preamble, f"Depth (m),{qc_header},fs (MPa),u (MPa),Time (s)"]
    for row, (depth, qc) in enumerate(zip(depths(), qc_values, strict=True)):
        fs = round(0.011 + 0.0007 * row, 4)
        u = round(-0.004 + 0.0013 * row, 4)
        lines.append(f"{depth},{qc},{fs},{u},{0.5 * (row + 1)}")
    if not time_column:
        lines = [line.rsplit(",", 1)[0] for line in lines]
    return "\n".join(lines) + "\n"


def write_record(source_dir: Path, record_id: int, text: str) -> Path:
    """Write one record's folder, holding one CSV file, and return the folder."""
    folder = source_dir / str(record_id)
    folder.mkdir(parents=True)
    (folder / f"CPT_{record_id}_Raw01.csv").write_text(text)
    return folder


def write_index(index_path: Path, record_types: Mapping[int, str]) -> None:
    """Write a record index that gives the type of each record."""
    rows = [f"{record_id},{kind}" for record_id, kind in record_types.items()]
    index_path.write_text("\n".join(["nzgd_id,Type", *rows]) + "\n")


def write_xlsx_record(
    source_dir: Path,
    record_id: int,
    qc_values: Sequence[float],
    preamble: Sequence[Sequence[object]] = (),
    sheet: str = "Data",
) -> Path:
    """Write one record's folder, holding one spreadsheet, and return the folder.

    The sheet has the preamble rows, a header row and one trace.
    """
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = sheet
    for row in preamble:
        worksheet.append(list(row))
    worksheet.append(["Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"])
    for row, (depth, qc) in enumerate(zip(depths(), qc_values, strict=True)):
        worksheet.append(
            [depth, qc, round(0.011 + 0.0007 * row, 4), round(-0.004 + 0.0013 * row, 4)]
        )
    folder = source_dir / str(record_id)
    folder.mkdir(parents=True)
    workbook.save(folder / f"CPT_{record_id}_Raw01.xlsx")
    return folder
