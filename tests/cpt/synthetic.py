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


def _workbook(path: Path, sheets: Mapping[str, Sequence[Sequence[object]]]) -> None:
    """Write a workbook of named sheets, each of the rows given."""
    workbook = openpyxl.Workbook()
    for number, (title, rows) in enumerate(sheets.items()):
        sheet = workbook.active if number == 0 else workbook.create_sheet()
        sheet.title = title
        for row in rows:
            sheet.append(list(row))
    workbook.save(path)


BOREHOLE = 20
"""The record of :func:`write_records_of_every_kind` that is not a CPT."""


def write_records_of_every_kind(source_dir: Path) -> dict[int, str]:
    """Write CPT records of each kind of file the CPT stage reads, and their types.

    Each workbook and text file is read by both its readers: values above a
    trace, a workbook beside a logger's file with decimal commas and a file
    of values alone, a logger's pairs, columns aligned by spaces, a workbook
    that cannot be read, worksheets of one name once their hyphens are
    underscores, the workbook of a dilatometer test, a logger's pairs under
    a header of the workbook's own, a logger's own file. An AGS file gives
    the trace of a record whose other file gives none, and is not used
    beside one that does. A file named for a record known to be unusable is
    read by the reader of the values alone. One record holds only a report,
    one nothing, and one is a borehole's.

    Returns
    -------
    dict[int, str]
        The type of each record, as the index gives it.
    """
    qc = cone_resistances(1.0)
    write_record(
        source_dir,
        1,
        trace_csv(
            "qc (MPa)",
            qc,
            preamble=[
                "Water level,-1.2",
                "Predrill,0.5",
                "Alpha Factor,0.81",
                "Remarks,Refusal (AF)",
                "Groundwater at:,7",
            ],
        ),
    )
    two = write_xlsx_record(
        source_dir, 2, qc, preamble=[("Predrill", 0.9), ("Water level", -2.1)]
    )
    (two / "CPT_2_Raw02.txt").write_text(counter_logger_file(";", ","))
    (two / "CPT_2_Raw03.csv").write_text("GWL,2.4\n")
    three = write_record(
        source_dir,
        3,
        "Predrill,0.4\nTest no,Depth(m),Blows\n"
        + "".join(f"1,{0.1 * row:.1f},{row}\n" for row in range(1, 30)),
    )
    (three / "CPT_3_AGS01.ags").write_text(cpt_ags(remark=DISCLAIMER))
    four = write_record(source_dir, 4, trace_csv("qc (MPa)", qc, preamble=["GWL,1.5"]))
    (four / "CPT_4_Raw02.xlsx").write_bytes(b"PK\x03\x04 broken")
    (four / "CPT_4_AGS01.ags").write_text(cpt_ags())
    (four / "CPT_4_Rpt01.pdf").write_bytes(b"%PDF-1.4 not read")
    (source_dir / "5").mkdir()
    _workbook(
        source_dir / "5" / "CPT_5_Raw01.xlsx",
        {
            title: [
                ("Predrill", predrill),
                ("Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"),
                *((depth, value, 0.02, 0.01) for depth, value in zip(depths(), qc)),
            ]
            for title, predrill in (("CPT-01", 0.5), ("CPT_01", 0.9), ("CPT_02", 1.2))
        },
    )
    (source_dir / "6").mkdir()
    told = [
        ("Hole Depth (m)", "Termination Reason", "Remarks Office", "Remarks Field"),
        (4.6, None, "Field water measurement: Hole collapse, depth: 0.3 m", None),
    ]
    for name, readings in (
        ("SCP_6_1.xlsx", ("CPT Data", ("Depth (m)", "qc (MPa)", "fs (MPa)"))),
        ("SCP_6_2.xlsx", ("DMT Data", ("Depth (m)", "P0 (kPa)", "P1 (kPa)"))),
    ):
        _workbook(
            source_dir / "6" / name,
            {
                readings[0]: [readings[1], (0.2, 1.5, 0.02)],
                "Test Information": told,
            },
        )
    write_record(
        source_dir,
        7,
        "\n".join(
            f"D,{0.01 * row:.2f},QC,{1.5 + row},FS,{4.3 + row},U,{-1.6 - row}"
            for row in range(1, 31)
        ),
    )
    eight = write_record(source_dir, 8, right_aligned_trace(), suffix=".txt")
    (eight / "CPT_8_Raw02.csv").write_text("GWL,1.8\nPredrill,0\n")
    (source_dir / "9").mkdir()
    (source_dir / "9" / "CPT_9_Rpt01.pdf").write_bytes(b"%PDF-1.4 not read")
    (source_dir / "10").mkdir()
    (source_dir / "11").mkdir()
    (source_dir / "11" / "CPT_59414_Raw01.csv").write_text(
        trace_csv("qc (MPa)", qc, preamble=["Predrill,0.7"])
    )
    # A logger's pairs under a header of the workbook's own, in MPa, that
    # the friction ratio of the values bears out.
    (source_dir / "12").mkdir()
    _workbook(
        source_dir / "12" / "CPT_12_Raw01.xlsx",
        {
            "CPT01": [
                ("HA", 1, "HB", 2, "HC", "-"),
                ("#", "H [m]", None, "qc [MPa]", None, "fs [MPa]", None, "u2 [MPa]"),
                *(
                    ("D", round(0.01 * row, 2), "QC", round(1.0 + 0.1 * row, 4))
                    + ("FS", round(0.01 + 0.001 * row, 4), "U", round(0.001 * row, 4))
                    for row in range(30)
                ),
            ]
        },
    )
    # A logger's own file, its values in the cells of their names.
    write_record(
        source_dir,
        13,
        "\r\n".join(
            [
                "$",
                "HA=1,HB=3,HC=CPTLOG-2.00,HD=24/09/2014,HG=",
                "#",
                *(
                    f"D={0.02 * row:.3f},QC={1.5 + row:.4f},FS={4.3 + row:.1f},"
                    f"U={-1.6 - row:.1f},TA=1.49,B=17"
                    for row in range(30)
                ),
                "15:End of test",
                "",
            ]
        ),
        ".cpt",
    )
    write_record(source_dir, BOREHOLE, trace_csv("qc (MPa)", qc))
    return {**dict.fromkeys(range(1, 14), "SCP"), BOREHOLE: "BH"}


UNTIDY = {31: "SCP", 32: "SCP", 33: "SCP"}
"""The records of :func:`write_untidy_records` and their types."""


def write_untidy_records(source_dir: Path) -> dict[int, str]:
    """Write records whose sheets hold what a change in place would plausibly touch.

    Each record gives a trace, read from sheets with: header cells with
    spaces before and after their names, numbers written as text, text
    among numbers, rows shorter than the others, a blank row inside the
    table and blank rows after it, and cells that are empty strings beside
    cells that are missing.
    Record 31 is a workbook, 32 a comma-delimited file and 33 a
    semicolon-delimited one.

    Returns
    -------
    dict[int, str]
        The type of each record, as the index gives it.
    """
    qc = cone_resistances(1.0)
    rows: list[list[object]] = []
    for row, (depth, value) in enumerate(zip(depths(), qc, strict=True)):
        fs = round(0.011 + 0.0007 * row, 4)
        u = round(-0.004 + 0.0013 * row, 4)
        cells: list[object] = [depth, value, fs, u]
        if row % 5 == 1:
            cells = [f" {depth} ", f"{value}", f"{fs} ", u]  # numbers as text
        elif row % 7 == 3:
            cells[1] = "n/a"  # text among numbers
        elif row % 11 == 4:
            cells = cells[:3]  # a row shorter than the others
        elif row % 13 == 5:
            cells[3] = ""  # an empty string beside a missing cell
            cells.append(None)
        elif row % 13 == 6:
            cells[3] = None
        rows.append(cells)
    header = ["  Depth (m)  ", " qc (MPa)", "fs (MPa)   ", "\tu (MPa) "]
    preamble: list[list[object]] = [
        ["Predrill", " 0.5 "],
        ["Water level", "-1.2"],
        ["Remarks", "", None, "x"],
        [],
    ]
    # A blank row inside the table, and blank rows after it.
    table = [*rows[:20], [], *rows[20:], [], [None, ""], []]

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Data"
    for each in (*preamble, header, *table):
        worksheet.append(each)
    (source_dir / "31").mkdir(parents=True)
    workbook.save(source_dir / "31" / "CPT_31_Raw01.xlsx")

    def written(delimiter: str) -> str:
        lines = [
            delimiter.join("" if cell is None else str(cell) for cell in each)
            for each in (*preamble, header, *table)
        ]
        return "\n".join(lines) + "\n"

    write_record(source_dir, 32, written(","))
    write_record(source_dir, 33, written(";"), suffix=".txt")
    return dict(UNTIDY)
