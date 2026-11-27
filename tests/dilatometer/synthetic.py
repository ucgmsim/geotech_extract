"""Synthetic source files for the dilatometer tests.

Every name of a person, a firm and an address here is made up.
"""

from collections.abc import Callable, Mapping, Sequence

type Rows = Sequence[Sequence[object]]
# What gives the cells a workbook reader gives for the rows of one sheet.
type GridOf = Callable[[Rows], list[list[object]]]

# The membrane calibrations of the made-up tests, in kPa.
DELTA_A = 15.0
DELTA_B = 40.0

# The readings of a made-up test: depth, A, B, C, p0, p1, p2. The corrected
# pressures follow from the readings and the calibrations above.
READINGS = (
    (0.2, 100, 300, None, 107.75, 260, None),
    (0.4, 150, 400, 20, 155.25, 360, 35),
    (0.6, 200, 520, None, 201.75, 480, None),
)

# What the made-up people of a workbook are called: no result may hold one.
PEOPLE = (
    "Ngaio Fernleaf",
    "Tane Rimu",
    "ngaio@fernleaf.example",
    "Fernleaf Drilling Ltd",
    "12 Kowhai Lane",
)

VELOCITY_HEADER = ("Z", "Vs", "Go", "Rho", None)
VELOCITY_UNITS = ("(m)", "(m/s)", "(MPa)", "(kg/m^3)", None)
FULL_HEADER = (
    "Z",
    "A",
    "B",
    "C",
    "Po",
    "P1",
    "P2",
    "Gamma",
    "Sigma'",
    "U",
    "Id",
    "Kd",
    "Ed",
    "Ud",
    "Ko",
    "OCR",
    "M",
    "Cu",
    "Phi",
    "Soil Description",
)
FULL_UNITS = (
    "(m)",
    "(kPa)",
    "(kPa)",
    "(kPa)",
    "(kPa)",
    "(kPa)",
    "(kPa)",
    "(kN/m^3)",
    "(kPa)",
    "(kPa)",
    None,
    None,
    "(MPa)",
    None,
    None,
    None,
    "(MPa)",
    "(kPa)",
    "(deg)",
    None,
)
# The row of units of some workbooks is one column short from Ud on.
SHIFTED_UNITS = (*FULL_UNITS[:13], None, None, "(MPa)", "(kPa)", "(deg)", None, None)
SHORT_HEADER = (
    "Z",
    "Po",
    "P1",
    "Gamma",
    "Sigma'",
    "U",
    "Id",
    "Kd",
    "Ed",
    "Ko",
    "OCR",
    "M",
    "Cu",
    "Phi",
    "Soil Description",
)
SHORT_UNITS = (
    "(m)",
    "(kPa)",
    "(kPa)",
    "(kN/m^3)",
    "(kPa)",
    "(kPa)",
    None,
    None,
    "(MPa)",
    None,
    None,
    "(MPa)",
    "(kPa)",
    "(deg)",
    None,
)
# What the made-up software reports beside every reading of the two-block
# layout: Gamma, Sigma', U, Id, Kd, Ed, Ud, Ko, OCR, M, Cu, Phi, the soil.
REPORTED = (
    17.5,
    12.0,
    0.0,
    1.8,
    ">99.9",
    6.9,
    None,
    0.9,
    "<0.8",
    14.5,
    22.0,
    None,
    "SILT",
)
REPORTED_SHORT = (*REPORTED[:6], *REPORTED[7:])

NEWER_HEADER = (
    "Depth (m)",
    "A Reading (kPa)",
    "B Reading (kPa)",
    "C Reading (kPa)",
    "P0 (kPa)",
    "P1 (kPa)",
    "P2 (kPa)",
    "Unit Weight (kN/m3)",
    "Effective Vertical Stress (kPa)",
    "In-situ Pore water Pressure (kPa)",
    "Material Index",
    "Horizontal Stress Index",
    "Dilatometer Modulus",
    "Lateral Earth Pressure",
    "OCR",
    "Constrained Modulus (MPa)",
    "Undrained Shear Strength kPa)",
    "Friction Angle (deg)",
    "Soil Description",
    "Test Name",
    "Push",
)
# Unit weight, effective stress, pore pressure, Id, Kd, Ed, K0, OCR, M, cu,
# friction angle, the soil.
NEWER_REPORTED = (17.5, 12.0, 0.0, 1.8, 20.5, 6.9, 0.9, 3.5, 14.5, 22.0, None, "SILT")
SETUP_HEADER = (
    "Predrill (m)",
    "Water Level (m)",
    "Water Level Origin",
    "Diaphragm Thickness (mm)",
    "A Calibration (kPa)",
    "B Calibration (kPa)",
    "Test Name",
    "Push",
)

SOFTWARE_HEADER = (
    "Z",
    "Δ A",
    "Δ B",
    "A",
    "B",
    "C",
    "γ",
    "σ' v",
    "U₀",
    "P₀",
    "P₁",
    "P₂",
    "Id",
    "Ed",
    "Kd",
    "Ud",
    "M",
    "Su",
    "φ",
    "K₀",
    "σ' h",
    "OCR",
    "Soil description",
)
SOFTWARE_UNITS = (
    "[m]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    "[kN/m³]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    "[kPa]",
    None,
    "[MPa]",
    None,
    None,
    "[MPa]",
    "[kPa]",
    "[Deg]",
    None,
    "[kPa]",
    None,
    None,
)
# γ, σ' v, U₀ and then Id, Ed, Kd, Ud, M, Su, φ, K₀, σ' h, OCR, the soil.
SOFTWARE_STRESSES = (17.5, 12.0, 0.0)
SOFTWARE_REPORTED = (1.8, 6.9, 20.5, None, 14.5, 22.0, None, 0.9, 10.8, 3.5, "SILT")


def two_block(
    name: str = "SDMT-01",
    readings: Sequence[Sequence[object]] = READINGS,
    velocity: bool = True,
    units: Sequence[object] = FULL_UNITS,
) -> Rows:
    """Return a sheet in the two-block layout, with or without its velocity block.

    The sounding's name stands in the first row, the header in the fifth,
    the units in the sixth and the readings from the eighth; the velocity
    block holds one reading for every reading of the dilatometer block.
    """
    left_header = VELOCITY_HEADER if velocity else ()
    left_units = VELOCITY_UNITS if velocity else ()
    title = ("Vs", None, None, None, None) if velocity else ()
    rows: list[Sequence[object]] = [
        (name,),
        (),
        (*title, "DMT TEST RESULTS"),
        (),
        (*left_header, *FULL_HEADER),
        (*left_units, *units),
        (),
    ]
    for place, reading in enumerate(readings):
        left = (1.0 + 0.5 * place, 150 + 10 * place, 40.0, 1800.0, None)
        rows.append((*(left if velocity else ()), *reading, *REPORTED))
    return rows


def short_two_block(name: str = "SDMT1") -> Rows:
    """Return a two-block sheet that gives the corrected pressures alone."""
    rows: list[Sequence[object]] = [
        (name,),
        (),
        ("Vs", None, None, None, None, "DMT TEST RESULTS"),
        (),
        (*VELOCITY_HEADER, *SHORT_HEADER),
        (*VELOCITY_UNITS, *SHORT_UNITS),
        (),
    ]
    for place, (depth, _a, _b, _c, p0, p1, _p2) in enumerate(READINGS):
        left = (1.0 + 0.5 * place, 150 + 10 * place, 40.0, 1800.0, None)
        rows.append((*left, depth, p0, p1, *REPORTED_SHORT))
    return rows


def newer_data(
    tests: Sequence[tuple[object, object]] = (("SDMT-01", 1),),
    readings: Sequence[Sequence[object]] = READINGS,
) -> Rows:
    """Return the sheet ``DMT Data`` of the newer template: the readings of each test."""
    rows: list[Sequence[object]] = [NEWER_HEADER]
    for test_name, push in tests:
        rows.extend(
            (*reading, *NEWER_REPORTED, test_name, push) for reading in readings
        )
    return rows


def newer_setup(*tests: Sequence[object]) -> Rows:
    """Return the sheet ``DMT Setup``: for each test its predrill depth, water
    level, origin of the level, the calibrations ΔA and ΔB, its name and push."""
    return (
        SETUP_HEADER,
        *(
            (predrill, level, origin, 0.25, delta_a, delta_b, test_name, push)
            for predrill, level, origin, delta_a, delta_b, test_name, push in tests
        ),
    )


def newer_information(test_name: str = "SDMT-01") -> Rows:
    """Return the sheet ``Test Information`` of the newer template, whose
    every field is one that must not be read."""
    return (
        (
            "Contractor Project ID",
            "Project Name",
            "Location",
            "Contractor",
            "Client",
            "Client Reference",
            "Engineer",
            "Test Name",
            "Start Time",
            "Operator",
            "Hole Depth (m)",
            "Termination Reason",
            "Remarks Office",
            "Remarks Field",
        ),
        (
            "P-77",
            "Kowhai Lane subdivision",
            PEOPLE[4],
            PEOPLE[3],
            PEOPLE[1],
            "C-9",
            PEOPLE[2],
            test_name,
            "2024-05-01 09:00",
            PEOPLE[0],
            10,
            "Target depth",
            f"Water level 1.5 m assumed by {PEOPLE[0]}",
            f"Call {PEOPLE[1]} about the predrill of 2 m",
        ),
    )


def newer_workbook(
    test_name: str = "SDMT-01",
    push: object = 1,
    setup: Sequence[object] = (1.5, 3, "Assumed", DELTA_A, DELTA_B),
    readings: Sequence[Sequence[object]] = READINGS,
) -> Mapping[str, Rows]:
    """Return the sheets of a workbook of the newer template with one test."""
    return {
        "DMT Data": newer_data(((test_name, push),), readings),
        "DMT Setup": newer_setup((*setup, test_name, push)),
        "Test Information": newer_information(test_name),
        "Location Information": (
            ("Test Name", "Lat WGS84 (DD)", "Long WGS84 (DD)"),
            (test_name, -43.5, 172.6),
        ),
    }


def software_output(
    name: str = "DMT-01",
    readings: Sequence[Sequence[object]] = READINGS,
    calibrations: Sequence[tuple[object, object]] | None = None,
) -> Rows:
    """Return a sheet as the instrument's software writes it: the name in the
    first row, the header in the third, the units in the fourth."""
    rows: list[Sequence[object]] = [(name,), (), SOFTWARE_HEADER, SOFTWARE_UNITS]
    for place, (depth, a, b, c, p0, p1, p2) in enumerate(readings):
        delta_a, delta_b = (
            (DELTA_A, DELTA_B) if calibrations is None else calibrations[place]
        )
        rows.append(
            (
                depth,
                delta_a,
                delta_b,
                a,
                b,
                c,
                *SOFTWARE_STRESSES,
                p0,
                p1,
                p2,
                *SOFTWARE_REPORTED,
            )
        )
    return rows


def information(
    code: object = "SDMT-01",
    predrill: object = 0,
    level: object = 1.5,
    comment: object = "Natural Soil",
    unit: object = "m below ground level",
) -> Rows:
    """Return the sheet ``Test Information`` of the two-block layout. Only the
    code of the test, the predrill, the assumed level and the comment may be
    read; the other fields hold made-up people."""
    return (
        ("TABULATED SDMT DATA",),
        (),
        ("SDMT ID Code:", code),
        (),
        ("Project:", f"Kowhai Lane subdivision for {PEOPLE[1]}"),
        ("G.I. Ref:", "GI-12"),
        ("Location:", PEOPLE[4]),
        ("SDMT ID No:", code),
        ("Test Date:", "2014-03-02"),
        ("Latitude", -43.5),
        ("Longitude", 172.6),
        ("Elevation:", 4.2, "m"),
        ("Located By:", PEOPLE[3]),
        ("Operator:", PEOPLE[0]),
        ("Pre-Drill:", predrill, unit),
        ("Assumed GWL:", level, unit),
        ("Max Depth:", 10, unit),
        ("Comments:", comment),
        ("Last Updated:", f"2014-03-09 by {PEOPLE[2]}"),
    )
