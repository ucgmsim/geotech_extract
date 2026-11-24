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
    footer: Sequence[str] = (),
    depth_header: str = "Depth (m)",
    depth_values: Sequence[float] | None = None,
) -> str:
    """Build the text of a CSV file that holds one CPT trace.

    The file has the four columns of a trace and, unless ``time_column`` is
    False, a fifth with the time of each row. The lines of ``preamble`` come
    before the header row and those of ``footer`` after the trace. The depths
    are those of ``depths()`` unless ``depth_values`` gives others.
    """
    lines = [*preamble, f"{depth_header},{qc_header},fs (MPa),u (MPa),Time (s)"]
    written_depths = depths() if depth_values is None else depth_values
    for row, (depth, qc) in enumerate(zip(written_depths, qc_values, strict=True)):
        fs = round(0.011 + 0.0007 * row, 4)
        u = round(-0.004 + 0.0013 * row, 4)
        lines.append(f"{depth},{qc},{fs},{u},{0.5 * (row + 1)}")
    if not time_column:
        lines = [line.rsplit(",", 1)[0] for line in lines]
    return "\n".join([*lines, *footer]) + "\n"


def trace_rows() -> list[tuple[float, float, float, float, float]]:
    """Return the rows of a trace: depth, cone resistance in MPa, fs, u, time."""
    return [
        (
            depth,
            qc,
            round(0.011 + 0.0007 * row, 4),
            round(-0.004 + 0.0013 * row, 4),
            0.5 * (row + 1),
        )
        for row, (depth, qc) in enumerate(
            zip(depths(), cone_resistances(1.0), strict=True)
        )
    ]


def trace_with_a_row_of_units(delimiter: str = ",") -> str:
    """Build a text file whose header is a row of names over a row of units."""
    lines = [
        delimiter.join(("Depth", "qc", "fs", "u", "t")),
        delimiter.join(("m", "MPa", "MPa", "MPa", "s")),
        *(delimiter.join(str(value) for value in row) for row in trace_rows()),
    ]
    return "\n".join(lines) + "\n"


def right_aligned_trace(unnamed_first_column: str | None = None) -> str:
    """Build a text file of columns nine characters wide, right aligned.

    Every line starts with spaces, as sounding software writes such files.
    With ``unnamed_first_column``, the values have one more column on the
    left than the header has names: ``"row number"`` or ``"time"``.
    """
    names, units = ("depth", "qc", "fs", "u"), ("(m)", "(MPa)", "(MPa)", "(MPa)")
    values = [row[:4] for row in trace_rows()]
    if unnamed_first_column is None:
        rows = [(*names, "t"), (*units, "(s)"), *trace_rows()]
    elif unnamed_first_column == "row number":
        numbered = [(number, *row) for number, row in enumerate(values, start=1)]
        rows = [("", *names), ("", *units), *numbered]
    else:
        timed = [(row[4], *row[:4]) for row in trace_rows()]
        rows = [("", *names), ("", *units), *timed]
    lines = ["Sounding 12", ""]
    lines += ["".join(f"{value!s:>9}" for value in row) for row in rows]
    return "\n".join(lines) + "\n"


def counter_logger_file(delimiter: str = ",", decimal: str = ".") -> str:
    """Build a file as one make of cone logger writes it.

    A preamble of settings, then a table whose ``Depth`` is a count of
    centimetres (1, 2, 3, ...) and whose columns carry no units: ``Qc`` is
    in MPa, ``Fs`` and ``U2`` in kPa. Some of these loggers write decimal
    commas between semicolons.
    """

    def written(value: float) -> str:
        return str(value).replace(".", decimal)

    lines = [
        delimiter.join(cells)
        for cells in (
            ("Location:", ""),
            ("Date:", "12/02/2021 22:36:37"),
            ("Probe Code:", "Mks868"),
            ("P. Qc:", "180500"),
            ("Z. Qc:", "3914", written(21.68), "3909", written(21.65), written(0.03)),
            ("Depth", "Qc", "Fs", "U2", "Rf", "Tilt", "Speed", "Time"),
        )
    ]
    for count, (_depth, qc, fs, u, time) in enumerate(trace_rows(), start=1):
        cells = (
            count,
            qc,
            round(fs * 1000, 1),
            round(u * 1000, 1),
            0.5,
            1.8,
            1.7,
            time,
        )
        lines.append(
            delimiter.join(
                str(cell) if isinstance(cell, int) else written(cell) for cell in cells
            )
        )
    return "\n".join(lines) + "\n"


DISCLAIMER = (
    "This data is a digitisation of information hosted on the New Zealand "
    "Geotechnical Database. The data may not be complete, or prepared, or "
    "uploaded by the original provider. Users should refer to the original "
    "files for all relevant information."
)
"""What NZGD writes in an AGS file that it made of a record's other files."""


def cpt_ags(locations: Sequence[str] = ("CPT01",), remark: str | None = None) -> str:
    """Build the text of an AGS4 file whose SCPT table holds one trace a location.

    Each location has the rows of ``trace_rows``, in MPa. The remark, if
    given, is that of the file's TRAN group.
    """
    lines = []
    if remark is not None:
        lines += [
            '"GROUP","TRAN"',
            '"HEADING","TRAN_ISNO","TRAN_PROD","TRAN_REM"',
            '"UNIT","","",""',
            '"TYPE","X","X","X"',
            f'"DATA","1","A Driller Ltd","{remark}"',
            "",
        ]
    lines += [
        '"GROUP","SCPT"',
        '"HEADING","LOCA_ID","SCPG_TESN","SCPT_DPTH","SCPT_RES","SCPT_FRES","SCPT_PWP2"',
        '"UNIT","","","m","MPa","MPa","MPa"',
        '"TYPE","ID","X","2DP","3DP","4DP","4DP"',
    ]
    for location in locations:
        lines += [
            f'"DATA","{location}","1","{depth}","{qc}","{fs}","{u}"'
            for depth, qc, fs, u, _time in trace_rows()
        ]
    return "\r\n".join([*lines, ""])


def write_record(
    source_dir: Path, record_id: int, text: str, suffix: str = ".csv"
) -> Path:
    """Write one record's folder, holding one text file, and return the folder."""
    folder = source_dir / str(record_id)
    folder.mkdir(parents=True)
    (folder / f"CPT_{record_id}_Raw01{suffix}").write_text(text)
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
