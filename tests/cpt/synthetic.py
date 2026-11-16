"""Synthetic CPT source files for the tests of the CPT entry functions."""

from collections.abc import Mapping, Sequence
from pathlib import Path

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
    qc_header: str, qc_values: Sequence[float], preamble: Sequence[str] = ()
) -> str:
    """Build the text of a CSV file that holds one CPT trace.

    The fifth column is there because the loader reads a CSV file only if its
    header row has more than four cells.
    """
    lines = [*preamble, f"Depth (m),{qc_header},fs (MPa),u (MPa),Time (s)"]
    for row, (depth, qc) in enumerate(zip(depths(), qc_values, strict=True)):
        fs = round(0.011 + 0.0007 * row, 4)
        u = round(-0.004 + 0.0013 * row, 4)
        lines.append(f"{depth},{qc},{fs},{u},{0.5 * (row + 1)}")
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
