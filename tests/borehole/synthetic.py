"""Synthetic borehole source files, and readers of the results they give."""

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.borehole import results

# An AGS4 file that logs two boreholes, BH01 and BH02. Which of them is mined
# depends on the InvestigationId that the record index gives for the record.
_TWO_BOREHOLE_AGS_LINES = (
    '"GROUP","ISPT"',
    (
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL","ISPT_REP","ISPT_MAIN",'
        '"ISPT_ERAT","ISPT_WAT"'
    ),
    '"UNIT","","m","","","","%","m"',
    '"TYPE","ID","2DP","0DP","X","0DP","0DP","2DP"',
    '"DATA","BH01","1.50","12","2,3/3,3,3,3","12","72","2.50"',
    '"DATA","BH01","3.00","25","4,5/6,6,6,7","25","72","2.50"',
    '"DATA","BH02","4.50","31","5,6/7,8,8,8","31","68","3.50"',
    "",
    '"GROUP","GEOL"',
    '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
    '"UNIT","","m","m",""',
    '"TYPE","ID","2DP","2DP","X"',
    '"DATA","BH01","0.00","2.00","Loose silty SAND"',
    '"DATA","BH01","2.00","5.00","Very dense sandy GRAVEL"',
    '"DATA","BH02","0.00","6.00","Stiff CLAY"',
    "",
    '"GROUP","HDIA"',
    '"HEADING","LOCA_ID","HDIA_DPTH","HDIA_DIAM"',
    '"UNIT","","m","mm"',
    '"TYPE","ID","2DP","0DP"',
    '"DATA","BH01","5.00","100"',
    '"DATA","BH02","6.00","150"',
    "",
    '"GROUP","CDIA"',
    '"HEADING","LOCA_ID","CDIA_DPTH","CDIA_DIAM"',
    '"UNIT","","m","mm"',
    '"TYPE","ID","2DP","0DP"',
    '"DATA","BH01","5.00","125"',
    '"DATA","BH02","6.00","175"',
    "",
)

# An AGS4 file that logs the boreholes BH01 (10 m deep) and BH02 (12 m deep)
# with the water readings of both. The two water groups come last.
_WATER_AGS_LINES = (
    '"GROUP","LOCA"',
    '"HEADING","LOCA_ID","LOCA_FDEP"',
    '"UNIT","","m"',
    '"TYPE","ID","2DP"',
    '"DATA","BH01","10.00"',
    '"DATA","BH02","12.00"',
    "",
    '"GROUP","ISPT"',
    (
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL","ISPT_REP","ISPT_MAIN",'
        '"ISPT_ERAT","ISPT_WAT"'
    ),
    '"UNIT","","m","","","","%","m"',
    '"TYPE","ID","2DP","0DP","X","0DP","0DP","2DP"',
    '"DATA","BH01","1.50","12","2,3/3,3,3,3","12","72",""',
    '"DATA","BH01","3.00","25","4,5/6,6,6,7","25","72","75.00"',
    '"DATA","BH02","4.50","31","5,6/7,8,8,8","31","68",""',
    "",
    '"GROUP","GEOL"',
    '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
    '"UNIT","","m","m",""',
    '"TYPE","ID","2DP","2DP","X"',
    '"DATA","BH01","0.00","2.00","Loose silty SAND"',
    '"DATA","BH01","2.00","5.00","Very dense sandy GRAVEL"',
    '"DATA","BH02","0.00","6.00","Stiff CLAY"',
    "",
    '"GROUP","WSTG"',
    '"HEADING","LOCA_ID","WSTG_DPTH","WSTG_DTIM","WSTG_REM"',
    '"UNIT","","m","yyyy-mm-ddThh:mm",""',
    '"TYPE","ID","2DP","DT","X"',
    '"DATA","BH01","3.20","2020-03-02T09:00","Waterlevel"',
    '"DATA","BH01","0.00","",""',
    '"DATA","BH02","0.80","2020-03-01T08:00",""',
    "",
    '"GROUP","PTIM"',
    '"HEADING","LOCA_ID","PTIM_DTIM","PTIM_DPTH","PTIM_WAT","PTIM_REM"',
    '"UNIT","","yyyy-mm-ddThh:mm","m","m",""',
    '"TYPE","ID","DT","2DP","2DP","X"',
    '"DATA","BH01","2020-03-01T17:00","6.00","4.10","End of shift"',
    '"DATA","BH01","2020-03-02T08:00","6.00","dry",""',
    '"DATA","BH01","3/03/2020 8:00:00 a.m.","10.00","2.60","Start of shift"',
    "",
)

# A file in the older AGS format: groups and headings marked with asterisks,
# the borehole named in HOLE_ID, and the date and the time of day of a
# drilling-progress row in two columns.
_OLD_FORMAT_AGS_LINES = (
    '"**HOLE"',
    '"*HOLE_ID","*HOLE_FDEP"',
    '"<UNITS>","m"',
    '"BH301","30.5"',
    "",
    '"**GEOL"',
    '"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC"',
    '"<UNITS>","m","m",""',
    '"BH301","0.00","2.00","Loose silty SAND"',
    "",
    '"**ISPT"',
    '"*HOLE_ID","*ISPT_TOP","*ISPT_NVAL","*ISPT_REP","*ISPT_MAIN"',
    '"<UNITS>","m","","",""',
    '"BH301","1.50","12","2,3/3,3,3,3","12"',
    "",
    '"**PTIM"',
    '"*HOLE_ID","*PTIM_DATE","*PTIM_TIME","*PTIM_DEP","*PTIM_WAT","*PTIM_REM"',
    '"<UNITS>","dd/mm/yyyy","hhmm","m","m",""',
    '"BH301","18/07/2024","1600","","2.1",""',
    '"BH301","19/07/2024","0945","","2.25",""',
    '"BH301","22/07/2024","0938","","0.9",""',
    "",
)

# The text of a one-page PDF borehole log, as (x, y, text) in PDF points with
# the origin at the bottom left: a depth column, two SPT values, two soil
# descriptions and the hammer efficiency. The log is drawn at 100 points to
# the metre. The middle of a depth label stands on its depth, and the top of
# the text of a test or of a description on its own: half the height of the
# type, 6 points, below the baseline of a label of the same depth.
_PDF_LOG_TEXTS = (
    (72, 720, "Depth (m)"),
    (300, 720, "Hammer efficiency 72%"),
    (72, 600, "1.0"),
    (300, 594, "N = 12"),
    (450, 594, "Loose SAND"),
    (72, 500, "2.0"),
    (300, 494, "N = 25"),
    (72, 400, "3.0"),
    (450, 394, "Stiff CLAY"),
)


# The log without the line that gives the hammer efficiency.
PDF_LOG_WITHOUT_HAMMER = tuple(
    text for text in _PDF_LOG_TEXTS if "Hammer" not in text[2]
)


# An AGS4 file that logs BH01 with its SPTs by increment. Three tests have no
# totals: one driven the whole way (2,2 then 3,4,4,5), one whose main drive
# was stopped after 225 mm (11,14 then 15,17,20) and one stopped in the
# seating drive (8, then 50 for 70 mm). The last has its N value, 30.
_INCREMENTS_AGS_LINES = (
    '"GROUP","ISPT"',
    (
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL","ISPT_REP","ISPT_MAIN",'
        '"ISPT_INC1","ISPT_INC2","ISPT_INC3","ISPT_INC4","ISPT_INC5","ISPT_INC6",'
        '"ISPT_PEN1","ISPT_PEN2","ISPT_PEN3","ISPT_PEN4","ISPT_PEN5","ISPT_PEN6"'
    ),
    '"UNIT","","m","","","","","","","","","","mm","mm","mm","mm","mm","mm"',
    (
        '"TYPE","ID","2DP","0DP","X","0DP","0DP","0DP","0DP","0DP","0DP","0DP",'
        '"0DP","0DP","0DP","0DP","0DP","0DP"'
    ),
    '"DATA","BH01","1.50","","","","2","2","3","4","4","5","75","75","75","75","75","75"',
    '"DATA","BH01","3.00","","","","11","14","15","17","20","","75","75","75","75","75",""',
    (
        '"DATA","BH01","4.50","","N=50+ (8,50 for 70mm)","","8","50","","","","",'
        '"75","70","","","",""'
    ),
    '"DATA","BH01","6.00","30","","","3","4","6","7","8","9","75","75","75","75","75","75"',
    "",
    '"GROUP","GEOL"',
    '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
    '"UNIT","","m","m",""',
    '"TYPE","ID","2DP","2DP","X"',
    '"DATA","BH01","0.00","7.00","Dense sandy GRAVEL"',
    "",
)


def write_increments_ags(path: Path, with_the_test_that_has_its_n: bool = True) -> Path:
    """Write the AGS4 file that logs BH01 with its SPTs by increment.

    Without ``with_the_test_that_has_its_n`` no test of the file has a
    total: neither ``ISPT_NVAL`` nor ``ISPT_MAIN``.
    """
    lines = [
        line
        for line in _INCREMENTS_AGS_LINES
        if with_the_test_that_has_its_n or '"6.00","30"' not in line
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(lines).encode("ascii"))
    return path


def write_spt_ags(
    path: Path,
    tests: Sequence[Sequence[str]],
    energy_ratios: Sequence[str] | None = None,
) -> Path:
    """Write an AGS4 file that logs BH01 with the given SPTs.

    Each test is its depth, ``ISPT_SEAT``, ``ISPT_MAIN``, ``ISPT_NVAL`` and
    ``ISPT_REP``, then its six ``ISPT_INC`` and its six ``ISPT_PEN``. With
    ``energy_ratios`` the file has an ``ISPT_ERAT`` column too, which holds
    the figure given for each test.
    """
    columns = (
        "ISPT_TOP",
        "ISPT_SEAT",
        "ISPT_MAIN",
        "ISPT_NVAL",
        "ISPT_REP",
        *(f"ISPT_INC{place}" for place in range(1, 7)),
        *(f"ISPT_PEN{place}" for place in range(1, 7)),
    )
    if energy_ratios is not None:
        columns = (*columns, "ISPT_ERAT")
        tests = [
            (*test, ratio) for test, ratio in zip(tests, energy_ratios, strict=True)
        ]
    others = len(columns) - 1
    lines = [
        '"GROUP","ISPT"',
        ",".join(f'"{cell}"' for cell in ("HEADING", "LOCA_ID", *columns)),
        ",".join(f'"{cell}"' for cell in ("UNIT", "", "m", *[""] * others)),
        ",".join(f'"{cell}"' for cell in ("TYPE", "ID", "2DP", *["X"] * others)),
        *(",".join(f'"{cell}"' for cell in ("DATA", "BH01", *test)) for test in tests),
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(lines).encode("ascii"))
    return path


def write_two_borehole_ags(
    path: Path, names: tuple[str, str] = ("BH01", "BH02")
) -> Path:
    """Write the AGS4 file that logs the boreholes BH01 and BH02, or of other names."""
    lines = [
        line.replace('"BH01"', f'"{names[0]}"').replace('"BH02"', f'"{names[1]}"')
        for line in _TWO_BOREHOLE_AGS_LINES
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(lines).encode("ascii"))
    return path


def write_water_ags(path: Path) -> Path:
    """Write the AGS4 file that logs BH01 and BH02 with their water readings.

    BH01 has two water strikes (3.20 m on 2 March 2020 and a zero), three
    readings with its drilling progress (4.10 m on 1 March, "dry" on
    2 March, 2.60 m on 3 March) and 75.00 m against one SPT. BH02 has one
    water strike, 0.80 m.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(_WATER_AGS_LINES).encode("ascii"))
    return path


def write_old_format_ags(path: Path) -> Path:
    """Write an older-format AGS file that logs BH301, 30.5 m deep.

    Its drilling progress has three water depths: 2.1 m on 18 July 2024,
    2.25 m on 19 July and 0.9 m on 22 July.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(_OLD_FORMAT_AGS_LINES).encode("ascii"))
    return path


# The text of the next page of that log when the log is split over two files:
# SPT values 31 at 8.0 m and 33 at 9.0 m, and GRAVEL at 8.0 m.
PDF_DEEPER_PAGE = (
    (72, 720, "Depth (m)"),
    (72, 600, "8.0"),
    (300, 594, "N = 31"),
    (450, 594, "Dense GRAVEL"),
    (72, 500, "9.0"),
    (300, 494, "N = 33"),
    (72, 400, "10.0"),
)
# The text of a page between those two: one SPT value, 18 at 5.0 m.
PDF_MIDDLE_PAGE = (
    (72, 720, "Depth (m)"),
    (72, 600, "4.0"),
    (72, 500, "5.0"),
    (300, 494, "N = 18"),
    (72, 400, "6.0"),
)
# More text for the log: another ratio and its percentage, near the foot of
# the page. It is not the hammer's efficiency.
PDF_OTHER_RATIO = ((72, 300, "Recovery ratio"), (300, 300, "4%"))
# More text for the log: the area ratio of a sampler, above the hammer's
# line, so read after it. Its figure could be an efficiency but is not one.
PDF_AREA_RATIO = ((72, 760, "Area Ratio"), (300, 760, "23.2%"))
# More text for the log: a sentence of a laboratory report.
PDF_PORE_PRESSURE_RATIO = (
    (72, 300, "Maximum pore pressure ratio equal to 98% of the stress"),
)
# More text for the log: the hammer's efficiency as a drilling note gives it.
PDF_ENERGY_RATIO = ((72, 300, "Auto Trip Hammer 393 used (energy ratio 85.4%)"),)
# More text for the log: the soil description at 1.0 m printed a second time.
PDF_REPEATED_SOIL = ((450, 604, "Loose SAND"),)
# The text of a page that gives the hammer efficiency and nothing else.
PDF_HAMMER_PAGE = ((72, 720, "Depth (m)"), (300, 720, "Hammer efficiency 87.5%"))
# The page of another borehole's log in the same file: SPT values 40 at
# 1.0 m, 41 at 2.0 m and 42 at 3.0 m, and CLAY at 2.0 m, under its name.
PDF_OTHER_BOREHOLE_PAGE = (
    (72, 720, "Depth (m)"),
    (300, 740, "Borehole BH2"),
    (72, 600, "1.0"),
    (300, 594, "N = 40"),
    (72, 500, "2.0"),
    (300, 494, "N = 41"),
    (450, 494, "Soft CLAY"),
    (72, 400, "3.0"),
    (300, 394, "N = 42"),
)
# More text for the log: the name of its borehole.
PDF_BOREHOLE_NAME = ((300, 740, "Borehole BH1"),)
# A page whose descriptions are a list, each with the depths of its layer.
PDF_LISTED_DESCRIPTIONS = (
    (72, 720, "Depth (m)"),
    (72, 600, "1.0"),
    (72, 500, "2.0"),
    (72, 400, "3.0"),
    (350, 650, "0.20m - 1.60m Loose SAND"),
    (350, 636, "1.60m - 2.90m Stiff CLAY"),
)
# More text for the log: a third SPT value, at 3.0 m.
PDF_THIRD_READING = ((300, 394, "N = 30"),)
# More text for the log: the SPT value at 1.0 m printed a second time.
PDF_REPEATED_READING = ((380, 594, "N = 12"),)


def write_pdf_log(
    path: Path,
    more_texts: Sequence[tuple[int, int, str]] = (),
    only: Sequence[tuple[int, int, str]] | None = None,
    more_pages: Sequence[Sequence[tuple[int, int, str]]] = (),
) -> Path:
    """Write a PDF borehole log with selectable text.

    The log has SPT values 12 at 1.0 m and 25 at 2.0 m, SAND at 1.0 m and
    CLAY at 3.0 m; ``more_texts`` adds text as (x, y, text) in PDF points,
    ``only`` replaces the log's own text, and each of ``more_pages`` is the
    text of a further page.
    """
    escaped = str.maketrans({"(": r"\(", ")": r"\)"})
    pages = [(*(_PDF_LOG_TEXTS if only is None else only), *more_texts), *more_pages]
    contents = [
        "".join(
            f"BT /F1 12 Tf {x} {y} Td ({text.translate(escaped)}) Tj ET\n"
            for x, y, text in texts
        ).encode("ascii")
        for texts in pages
    ]
    # Objects 1 to 3 are the catalog, the page tree and the font; each page
    # is then a page object followed by its content.
    kids = b" ".join(b"%d 0 R" % (4 + 2 * number) for number in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%b] /Count %d >>" % (kids, len(pages)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for number, content in enumerate(contents):
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
            b" /Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * number)
        )
        objects.append(
            b"<< /Length %d >>\nstream\n%bendstream" % (len(content), content)
        )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    cross_reference_offset = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        pdf += b"%010d 00000 n \n" % offset
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        cross_reference_offset,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(pdf))
    return path


def write_index(path: Path, rows: list[dict[str, Any]]) -> Path:
    """Write a record index holding the given rows."""
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _total(text: str | None) -> float | str | None:
    """Give a total of a test as a number where its text is one.

    A result holds the totals as text, as the miner does; a test reads ``12``
    and not ``"12"``. Words such as ``"N=R"`` stay as they are.
    """
    if text is None or not re.fullmatch(r"-?\d+(\.\d+)?", text):
        return text
    number = float(text)
    return int(number) if number == int(number) else number


def _nothing_first(*cells: Any) -> tuple[Any, ...]:
    """Make a key that orders rows by their cells, an empty cell before any other."""
    return tuple((cell is not None, cell) for cell in cells)


def spt_reports(folder: Path, kind: str) -> list[tuple[Any, ...]]:
    """Return what the results of one kind of file say of each borehole as a whole.

    A row for each result, in the order of the records: the record, the
    hammer efficiency, the groundwater depth, the diameters of the borehole
    and of its casing, and the name of the source file.
    """
    return [
        (
            result.record,
            result.hammer_efficiency_percent,
            result.measured_gwl_m,
            result.borehole_diameter_mm,
            result.casing_diameter_mm,
            result.source_file,
        )
        for result in results.read(folder, kind)
    ]


def spt_tests(folder: Path, kind: str) -> list[tuple[Any, ...]]:
    """Return the tests of the results of one kind of file.

    A row for each test, in the order of the records and the depths: the
    record, the depth, and the three totals (see :func:`_total`).
    """
    rows = [
        (
            result.record,
            test["depth_m"],
            _total(test["main"]),
            _total(test["nval"]),
            _total(test["reported"]),
        )
        for result in results.read(folder, kind)
        for _, test in result.tests.iterrows()
    ]
    return sorted(rows, key=lambda row: _nothing_first(row[0], row[1]))


def soil_layers(folder: Path, kind: str) -> list[tuple[Any, ...]]:
    """Return the soil types of the layers of the results of one kind of file.

    A row for each soil type of each layer, in the order of the records, the
    tops of the layers and the names of the types: the record, the top and
    the bottom of the layer, and the type.
    """
    rows = [
        (result.record, layer["top_depth_m"], layer["bottom_depth_m"], soil_type)
        for result in results.read(folder, kind)
        for _, layer in result.soil_layers.iterrows()
        for soil_type in layer["soil_types"]
    ]
    return sorted(rows, key=lambda row: _nothing_first(row[0], row[1], row[3]))


def density_layers(folder: Path, kind: str) -> list[tuple[Any, ...]]:
    """Return the stretches with a term of density of the results of one kind.

    A row for each stretch, in the order of the records, the tops and the
    terms: the record, the top and the bottom of the stretch, and the term.
    """
    rows = [
        (
            result.record,
            stretch["top_depth_m"],
            stretch["bottom_depth_m"],
            stretch["density_term"],
        )
        for result in results.read(folder, kind)
        for _, stretch in result.density_layers.iterrows()
    ]
    return sorted(rows, key=lambda row: _nothing_first(row[0], row[1], row[3]))
