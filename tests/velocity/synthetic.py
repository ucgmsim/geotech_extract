"""Synthetic source files for the velocity profile tests."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import openpyxl

type Rows = Sequence[Sequence[object]]

# A seismic sheet as a sounding contractor exports it: three readings.
SEISMIC = (("Depth (m)", "Vs (m/s)"), (1, 150), (1.5, 180), (2, 210))


def seismic(first_velocity: float) -> Rows:
    """Return a seismic sheet whose first reading has the given velocity."""
    return (SEISMIC[0], (1, first_velocity), *SEISMIC[2:])


def cpt_sheet_with_an_estimate(rows: int = 60) -> Rows:
    """Return a CPT data sheet with a correlation's Vs on every 2 cm row."""
    body = [(round(0.02 * (row + 1), 2), 5.0, 120 + row) for row in range(rows)]
    return (("Depth (m)", "qc (MPa)", "Vs (m/s)"), *body)


def write_workbook(path: Path, sheets: Mapping[str, Rows]) -> Path:
    """Write an Excel workbook (in the xlsx format, whatever the file's name)."""
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(list(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        workbook.save(handle)
    return path


def write_text(path: Path, rows: Rows, delimiter: str = ",") -> Path:
    """Write rows as delimited text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [delimiter.join(str(cell) for cell in row) for row in rows]
    path.write_text("\n".join(lines) + "\n")
    return path
