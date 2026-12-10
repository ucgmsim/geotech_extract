"""Find the dilatometer table of a sheet and read its readings.

A flat dilatometer test is tabulated in one of three layouts:

- the **two-block** layout of the instrument's older software: the name of
  the sounding in the first row, a block of shear wave velocities on the
  left (in some sheets absent) and the dilatometer block on the right, one
  row of names and one of units;
- the **newer template** of the source: a sheet with one row of names that
  carry their units, and on every row the name of the test and its push;
- the **software output** of the instrument's newer program: the name in the
  first row, a row of names with subscripts and one of units in brackets.

The rows of names are listed here exactly, as the names of the columns of a
CPT trace are: a table whose names are not a listed row is refused, never
read by the place of its columns, so that nothing is stored whose meaning
the sheet does not give.

Of each reading the depth, the readings A, B and C and the corrected
pressures p0, p1 and p2 are taken as numbers. Everything else the table
reports beside a reading (the stresses, the indices, the interpreted soil
properties) is kept as the file writes it, for the file of what is reported.

Where it sits in a run: in the ``dilatometer`` stage, ``run._read_workbook``
calls :func:`read_sheet` for each sheet of a workbook. ``ags.py`` judges a
test of an AGS file with the same :class:`Table` and
:func:`under_what_they_are`, so that the tests of both kinds of file are
judged alike. ``setup.py`` and the ``velocity`` stage use the helpers of this
file, such as :func:`number_of`.

When you would change it: when a workbook tabulates a test under a row of
names, or of units, that is not listed: its sheet is refused as
``header not known`` or ``units not known`` in
``results/dilatometer/dilatometer_sheets.csv``. Add the row to
``_COMBINATIONS`` (see :func:`_listed`), with what each of its columns is.
Why the rows are listed exactly: rule 2 of docs/methods/dilatometer-tests.md.

Be careful: the reasons of a refusal (``HEADER_NOT_KNOWN`` and the words
after it) and the notes of a test are stored words; the ``velocity`` stage
writes ``HEADER_NOT_KNOWN`` too. ``TOLERANCE_KPA`` decides which readings
under each other's headings are stored, and ``setup.py`` checks the
calibrations with it.

The details follow.

Some workbooks have the readings under the headings of the corrected
pressures and the other way round. The values show it: a corrected pressure
p1 is its B reading less the stiffness of the membrane, so that a p1 above
its B in every reading cannot be. Such a test is stored under what its
values are where, so read, they keep the equations of the membrane with one
pair of calibrations through the test, and is refused where they do not
(:func:`under_what_they_are`).
"""

import dataclasses
import itertools
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from geotech_extract.cells import cell_at, text_of

type Grid = Sequence[Sequence[Any]]

TWO_BLOCK = "two-block"
NEWER_TEMPLATE = "newer template"
SOFTWARE_OUTPUT = "software output"

MEASURED_COLUMNS = ("a_kpa", "b_kpa", "c_kpa", "p0_kpa", "p1_kpa", "p2_kpa")
"""The readings and the corrected pressures of a reading, in order."""

REPORTED_COLUMNS = (
    "unit_weight_kn_per_m3",
    "total_vertical_stress_kpa",
    "effective_vertical_stress_kpa",
    "pore_pressure_kpa",
    "material_index_id",
    "horizontal_stress_index_kd",
    "dilatometer_modulus_ed",
    "dilatometer_modulus_ed_unit",
    "pore_pressure_index_ud",
    "k0",
    "ocr",
    "constrained_modulus_m_mpa",
    "undrained_shear_strength_cu_kpa",
    "friction_angle_deg",
    "horizontal_effective_stress_kpa",
    "total_horizontal_stress_kpa",
    "soil_description",
)
"""What a table reports beside a reading, in order. The name of a column
carries its unit where every layout states the same one. The newer template
states none for the dilatometer modulus, so that its unit has a column."""

HEADER_NOT_KNOWN = "header not known"
UNITS_NOT_KNOWN = "units not known"
DEPTH_LESS_THAN_THE_ONE_BEFORE = "a depth is less than the one before"
NO_READING = "no reading"
HEADINGS_CONTRADICTED = (
    "the headings of the readings and corrected pressures are contradicted by "
    "the values"
)

UNDER_EACH_OTHERS_HEADINGS = (
    "the readings and the corrected pressures stand under each other's headings "
    "in the file (as headed, p1 is above B in every reading, and the other way "
    "round they keep the membrane equations with one pair of calibrations): "
    "stored under what they are"
)
C_AND_P2_NOT_TOLD_APART = (
    "C and p2 do not keep the membrane equations the other way round as the "
    "other readings do: not stored"
)

TOLERANCE_KPA = 1.0
"""How far a pressure may lie from what the equations of the membrane give:
the files round their pressures to 1 kPa."""

SHORT_ROW_OF_UNITS = (
    "the row of units is one column short from Ud on: the units are the layout's"
)

# What a column of a table is, beside the measured and the reported columns.
_DEPTH = "depth"
_TEST_NAME = "test_name"
_PUSH = "push"
_DELTA_A = "calibration_a"
_DELTA_B = "calibration_b"

# How far down a sheet the row of names is looked for.
_HEADER_SEARCH_ROWS = 60

# The fewest readings with B and p1 that can show the headings to be wrong.
_FEWEST_TO_CONTRADICT = 3

# The names of the corrected pressures p0 and p1 in the rows of names, folded.
_NAMES_OF_P0 = frozenset({"po", "p0", "p0 (kpa)"})
_NAMES_OF_P1 = frozenset({"p1", "p1 (kpa)"})

_SUBSCRIPTS = str.maketrans("₀₁₂", "012")


def fold(cell: Any) -> str:
    """Give the words of a cell as they are compared with the listed names.

    Parameters
    ----------
    cell : Any
        A cell of a grid, or a listed name.

    Returns
    -------
    str
        The words in lower case, their white space as single spaces and
        their subscript digits as plain ones.
    """
    return text_of(cell).translate(_SUBSCRIPTS).lower()


def folded_row(row: Sequence[Any]) -> tuple[str, ...]:
    """Give a row as it is compared with the listed rows.

    Parameters
    ----------
    row : Sequence[Any]
        The cells of a row.

    Returns
    -------
    tuple[str, ...]
        The folded words of its cells, without the empty cells at its end.
    """
    cells = [fold(cell) for cell in row]
    while cells and not cells[-1]:
        cells.pop()
    return tuple(cells)


def number_of(cell: Any) -> float | None:
    """Give the number a cell holds.

    Parameters
    ----------
    cell : Any
        A cell of a grid.

    Returns
    -------
    float or None
        The number of a cell that holds one, also where it is written as
        text; None for any other cell.
    """
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int | float):
        return float(cell) if math.isfinite(cell) else None
    if isinstance(cell, str):
        try:
            number = float(cell.strip())
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def label(cell: Any) -> str:
    """Give the name a cell holds, written in one way.

    Parameters
    ----------
    cell : Any
        A cell that names a test or a push.

    Returns
    -------
    str
        The words of the cell; a whole number without a decimal (``1`` for
        the number 1 and for 1.0), so that a name is the same text whether
        a workbook holds it as a number or as text. Empty for an empty cell.
    """
    if isinstance(cell, float) and math.isfinite(cell) and cell == int(cell):
        return str(int(cell))
    return text_of(cell)


def _as_written(cell: Any) -> Any:
    """Give a cell as the file writes it.

    Parameters
    ----------
    cell : Any
        A cell of a grid.

    Returns
    -------
    Any
        None for an empty cell; text without the white space around it;
        anything else as it is.
    """
    if isinstance(cell, str):
        return cell.strip() or None
    if cell is None or (isinstance(cell, float) and math.isnan(cell)):
        return None
    return cell


@dataclass(frozen=True)
class Reading:
    """One reading of a dilatometer test.

    Attributes
    ----------
    depth_m : float
        The depth of the reading.
    measured : tuple[float or None, ...]
        The readings A, B and C and the corrected pressures p0, p1 and p2,
        in the order of ``MEASURED_COLUMNS``; None for one the table does
        not give.
    reported : tuple[Any, ...]
        What the table reports beside the reading, in the order of
        ``REPORTED_COLUMNS``, each cell as the file writes it; None for an
        empty cell and for a column the layout does not have.
    """

    depth_m: float
    measured: tuple[float | None, ...]
    reported: tuple[Any, ...]


@dataclass(frozen=True)
class Table:
    """The table of one dilatometer test.

    Attributes
    ----------
    test_name : str
        The name the sheet gives the test: the first row of the two-block
        layout and of the software output, the column ``Test Name`` of the
        newer template. Empty if the sheet gives none.
    push : str
        The push of the test in the newer template; empty in the others.
    readings : tuple[Reading, ...]
        The readings, in the order of the file.
    calibration_a : float or None
        The membrane calibration ΔA where the table itself gives it (the
        software output), as written.
    calibration_b : float or None
        The membrane calibration ΔB, likewise.
    calibration_unit : str
        The unit the table states for them; empty if it gives none.
    refusal : str
        Why the test is not taken; empty if it is.
    notes : tuple[str, ...]
        What the reader remarked of the test.
    """

    test_name: str
    push: str
    readings: tuple[Reading, ...]
    calibration_a: float | None = None
    calibration_b: float | None = None
    calibration_unit: str = ""
    refusal: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Sheet:
    """What a sheet holds of dilatometer tests.

    Attributes
    ----------
    layout : str
        ``TWO_BLOCK``, ``NEWER_TEMPLATE`` or ``SOFTWARE_OUTPUT``; empty for
        a sheet without a table, and for one whose table is refused.
    tests : tuple[Table, ...]
        The tables of its tests: one, or in the newer template one for
        each name and push.
    refusal : str
        Why the table of the sheet is not read (``HEADER_NOT_KNOWN``,
        ``UNITS_NOT_KNOWN``); empty if it is read or there is none.
    notes : tuple[str, ...]
        What the reader remarked of the sheet: the row it refused, as
        written.
    """

    layout: str = ""
    tests: tuple[Table, ...] = ()
    refusal: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Combination:
    """A listed row of names and what its columns are.

    Attributes
    ----------
    layout : str
        The layout the row is of.
    columns : tuple[str, ...]
        What each column is: the depth, a measured or a reported column, the
        name of the test, the push, a calibration; empty for a column that
        is not taken.
    units : Mapping[tuple[str, ...], str]
        The rows of units that may stand under the names, folded, each with
        what is remarked of it; empty for a layout whose names carry their
        units.
    modulus_unit : str or None
        The unit the layout states for the dilatometer modulus.
    """

    layout: str
    columns: tuple[str, ...]
    units: Mapping[tuple[str, ...], str]
    modulus_unit: str | None

    def cell(self, row: Sequence[Any], what: str) -> Any:
        """Give the cell of a row under a column.

        Parameters
        ----------
        row : Sequence[Any]
            The cells of a row of the table.
        what : str
            What the column is.

        Returns
        -------
        Any
            The cell; None if the layout has no such column, or the row
            ends before it.
        """
        place = self._places.get(what)
        return None if place is None else cell_at(row, place)

    @cached_property
    def _places(self) -> dict[str, int]:
        """Give the place of each column, made once for the combination.

        Returns
        -------
        dict[str, int]
            For each column, its place; the first, where a column stands
            twice, as ``tuple.index`` gives it.
        """
        places: dict[str, int] = {}
        for place, what in enumerate(self.columns):
            places.setdefault(what, place)
        return places


_OF_THE_TWO_BLOCK = {
    "Z": _DEPTH,
    "A": "a_kpa",
    "B": "b_kpa",
    "C": "c_kpa",
    "Po": "p0_kpa",
    "P1": "p1_kpa",
    "P2": "p2_kpa",
    "Gamma": "unit_weight_kn_per_m3",
    "Sigma": "total_vertical_stress_kpa",
    "Sigma'": "effective_vertical_stress_kpa",
    "U": "pore_pressure_kpa",
    "Id": "material_index_id",
    "Kd": "horizontal_stress_index_kd",
    "Ed": "dilatometer_modulus_ed",
    "Ud": "pore_pressure_index_ud",
    "Ko": "k0",
    "OCR": "ocr",
    "M": "constrained_modulus_m_mpa",
    "Cu": "undrained_shear_strength_cu_kpa",
    "Phi": "friction_angle_deg",
    "Soil Description": "soil_description",
}
_OF_THE_SOFTWARE_OUTPUT = {
    "Z": _DEPTH,
    "Δ A": _DELTA_A,
    "Δ B": _DELTA_B,
    "A": "a_kpa",
    "B": "b_kpa",
    "C": "c_kpa",
    "γ": "unit_weight_kn_per_m3",
    "σ v": "total_vertical_stress_kpa",
    "σ' v": "effective_vertical_stress_kpa",
    "U₀": "pore_pressure_kpa",
    "P₀": "p0_kpa",
    "P₁": "p1_kpa",
    "P₂": "p2_kpa",
    "Id": "material_index_id",
    "Ed": "dilatometer_modulus_ed",
    "Kd": "horizontal_stress_index_kd",
    "Ud": "pore_pressure_index_ud",
    "M": "constrained_modulus_m_mpa",
    "Su": "undrained_shear_strength_cu_kpa",
    "φ": "friction_angle_deg",
    "K₀": "k0",
    "σ' h": "horizontal_effective_stress_kpa",
    "σ h": "total_horizontal_stress_kpa",
    "OCR": "ocr",
    "Soil description": "soil_description",
}
_OF_THE_NEWER_TEMPLATE = {
    "Depth (m)": _DEPTH,
    "A Reading (kPa)": "a_kpa",
    "B Reading (kPa)": "b_kpa",
    "C Reading (kPa)": "c_kpa",
    "P0 (kPa)": "p0_kpa",
    "P1 (kPa)": "p1_kpa",
    "P2 (kPa)": "p2_kpa",
    "Unit Weight (kN/m3)": "unit_weight_kn_per_m3",
    "Effective Vertical Stress (kPa)": "effective_vertical_stress_kpa",
    "In-situ Pore water Pressure (kPa)": "pore_pressure_kpa",
    "Material Index": "material_index_id",
    "Horizontal Stress Index": "horizontal_stress_index_kd",
    "Dilatometer Modulus": "dilatometer_modulus_ed",
    "Lateral Earth Pressure": "k0",
    "OCR": "ocr",
    "Constrained Modulus (MPa)": "constrained_modulus_m_mpa",
    # The template writes the unit without its opening bracket.
    "Undrained Shear Strength kPa)": "undrained_shear_strength_cu_kpa",
    "Friction Angle (deg)": "friction_angle_deg",
    "Soil Description": "soil_description",
    "Test Name": _TEST_NAME,
    "Push": _PUSH,
}

# The block of shear wave velocities that stands left of the dilatometer
# block, with the empty column between them. It is the velocity stage's.
_VELOCITIES = ("Z", "Vs", "Go", "Rho", "")
_VELOCITY_UNITS = ("(m)", "(m/s)", "(MPa)", "(kg/m^3)", "")

_FULL = (
    *("Z", "A", "B", "C", "Po", "P1", "P2", "Gamma", "Sigma'", "U"),
    *("Id", "Kd", "Ed", "Ud", "Ko", "OCR", "M", "Cu", "Phi", "Soil Description"),
)
_FULL_UNITS = (
    *("(m)", "(kPa)", "(kPa)", "(kPa)", "(kPa)", "(kPa)", "(kPa)"),
    *("(kN/m^3)", "(kPa)", "(kPa)", "", "", "(MPa)"),
    *("", "", "", "(MPa)", "(kPa)", "(deg)"),
)
# The row of units of the workbooks of one programme of tests was not given
# a cell for Ud when that column was added: from there on each unit stands
# one column to the left of its values (their sizes are those of the other
# workbooks: a modulus of tens of MPa, an angle of some 36 degrees).
_FULL_UNITS_ONE_SHORT = (*_FULL_UNITS[:13], "", "", "(MPa)", "(kPa)", "(deg)")
# Without the readings: the corrected pressures alone, and no Ud.
_SHORT = (
    *("Z", "Po", "P1", "Gamma", "Sigma'", "U", "Id", "Kd", "Ed"),
    *("Ko", "OCR", "M", "Cu", "Phi", "Soil Description"),
)
_SHORT_UNITS = (
    *("(m)", "(kPa)", "(kPa)", "(kN/m^3)", "(kPa)", "(kPa)", "", "", "(MPa)"),
    *("", "", "(MPa)", "(kPa)", "(deg)"),
)
# One workbook adds the total stress to that table, a second empty column
# before it, and after it the columns of a liquefaction analysis, which are
# no part of the test and are not taken.
_WITH_AN_ANALYSIS = (
    *("Z", "Po", "P1", "Gamma", "Sigma'", "Sigma", "U", "Id", "Kd", "Ed"),
    *("Ko", "OCR", "M", "Cu", "Phi", "Soil Description"),
    *("CRR (Kd)", "CRR (Ed)", "CSR (0.6g)", "FoS (Kd)", "FoS (Ed)", "CSR (0.35g)"),
    *("VS1", "VS1*", "a(VS1/100)^2", "b(1/(Vs1*-VS1) - (1/VS1*))", "CRR (Vs)"),
    "(ΔP/I)",
)
_WITH_AN_ANALYSIS_UNITS = (
    *("(m)", "(kPa)", "(kPa)", "(kN/m^3)", "(kPa)", "(kPa)", "(kPa)", "", ""),
    *("(MPa)", "", "", "(MPa)", "(kPa)", "(deg)"),
)

_SOFTWARE = (
    *("Z", "Δ A", "Δ B", "A", "B", "C", "γ", "σ' v", "U₀", "P₀", "P₁", "P₂"),
    *("Id", "Ed", "Kd", "Ud", "M", "Su", "φ", "K₀", "σ' h", "OCR"),
    "Soil description",
)
_SOFTWARE_UNITS = (
    *("[m]", "[kPa]", "[kPa]", "[kPa]", "[kPa]", "[kPa]", "[kN/m³]", "[kPa]"),
    *("[kPa]", "[kPa]", "[kPa]", "[kPa]", "", "[MPa]", "", "", "[MPa]", "[kPa]"),
    *("[Deg]", "", "[kPa]"),
)
# The later version of the program adds the total stresses.
_SOFTWARE_WITH_TOTALS = (
    *("Z", "Δ A", "Δ B", "A", "B", "C", "γ", "σ v", "σ' v", "U₀", "P₀", "P₁", "P₂"),
    *("Id", "Ed", "Kd", "Ud", "M", "Su", "φ", "K₀", "σ' h", "σ h", "OCR"),
    "Soil description",
)
_SOFTWARE_WITH_TOTALS_UNITS = (
    *("[m]", "[kPa]", "[kPa]", "[kPa]", "[kPa]", "[kPa]", "[kN/m³]", "[kPa]"),
    *("[kPa]", "[kPa]", "[kPa]", "[kPa]", "[kPa]", "", "[MPa]", "", "", "[MPa]"),
    *("[kPa]", "[Deg]", "", "[kPa]", "[kPa]"),
)

_NEWER = tuple(_OF_THE_NEWER_TEMPLATE)


def _listed(
    layout: str,
    names: Sequence[str],
    meaning: Mapping[str, str],
    units: Mapping[Sequence[str], str],
    modulus_unit: str | None,
    before: Sequence[str] = (),
) -> tuple[tuple[str, ...], _Combination]:
    """Make the entry of a listed row of names.

    Parameters
    ----------
    layout : str
        The layout the row is of.
    names : Sequence[str]
        The names of the dilatometer block, as the files write them.
    meaning : Mapping[str, str]
        What a column under each name is; a name it lacks heads a column
        that is not taken.
    units : Mapping[Sequence[str], str]
        The rows of units that may stand under the whole row, as the files
        write them, each with what is remarked of it.
    modulus_unit : str or None
        The unit the layout states for the dilatometer modulus.
    before : Sequence[str], optional
        The names that stand left of the block, whose columns are not taken.

    Returns
    -------
    tuple[tuple[str, ...], _Combination]
        The folded row, and what its columns are.
    """
    columns = (*("" for _ in before), *(meaning.get(name, "") for name in names))
    return folded_row((*before, *names)), _Combination(
        layout,
        columns,
        {folded_row(row): note for row, note in units.items()},
        modulus_unit,
    )


_COMBINATIONS: dict[tuple[str, ...], _Combination] = dict(
    (
        _listed(
            TWO_BLOCK,
            _FULL,
            _OF_THE_TWO_BLOCK,
            {
                (*_VELOCITY_UNITS, *_FULL_UNITS): "",
                (*_VELOCITY_UNITS, *_FULL_UNITS_ONE_SHORT): SHORT_ROW_OF_UNITS,
            },
            "MPa",
            before=_VELOCITIES,
        ),
        _listed(TWO_BLOCK, _FULL, _OF_THE_TWO_BLOCK, {_FULL_UNITS: ""}, "MPa"),
        _listed(
            TWO_BLOCK,
            _SHORT,
            _OF_THE_TWO_BLOCK,
            {(*_VELOCITY_UNITS, *_SHORT_UNITS): ""},
            "MPa",
            before=_VELOCITIES,
        ),
        _listed(
            TWO_BLOCK,
            _WITH_AN_ANALYSIS,
            _OF_THE_TWO_BLOCK,
            {(*_VELOCITY_UNITS, "", *_WITH_AN_ANALYSIS_UNITS): ""},
            "MPa",
            before=(*_VELOCITIES, ""),
        ),
        _listed(
            SOFTWARE_OUTPUT,
            _SOFTWARE,
            _OF_THE_SOFTWARE_OUTPUT,
            {_SOFTWARE_UNITS: ""},
            "MPa",
        ),
        _listed(
            SOFTWARE_OUTPUT,
            _SOFTWARE_WITH_TOTALS,
            _OF_THE_SOFTWARE_OUTPUT,
            {_SOFTWARE_WITH_TOTALS_UNITS: ""},
            "MPa",
        ),
        _listed(NEWER_TEMPLATE, _NEWER, _OF_THE_NEWER_TEMPLATE, {}, None),
    )
)
"""The rows of names that are read, folded, each with what its columns are."""


def _looks_like_a_table(names: Sequence[str]) -> bool:
    """Say whether a row of names is that of a dilatometer table.

    Parameters
    ----------
    names : Sequence[str]
        The folded cells of a row.

    Returns
    -------
    bool
        True if the row names the three indices of the test (``Id``, ``Kd``
        and ``Ed``), the ``Material Index``, or both corrected pressures p0
        and p1.
    """
    named = set(names)
    return (
        {"id", "kd", "ed"} <= named
        or "material index" in named
        or bool(named & _NAMES_OF_P0 and named & _NAMES_OF_P1)
    )


def counted(count: int, what: str) -> str:
    """Write a count with its noun.

    Parameters
    ----------
    count : int
        How many.
    what : str
        The noun, in the singular.

    Returns
    -------
    str
        ``1 reading``, ``2 readings``.
    """
    return f"{count} {what}" if count == 1 else f"{count} {what}s"


def _p1_of_0(count: int) -> str:
    """Remark on the corrected pressures p1 of 0 that are left empty.

    Parameters
    ----------
    count : int
        In how many readings.

    Returns
    -------
    str
        The remark.
    """
    return f"p1 of 0 in {counted(count, 'reading')}: left empty"


def _one_value(values: Sequence[float]) -> bool:
    """Say whether numbers are one value through a test.

    Parameters
    ----------
    values : Sequence[float]
        What a calibration of the membrane comes to in each reading.

    Returns
    -------
    bool
        True if there is at least one and each lies within ``TOLERANCE_KPA``
        of their median.
    """
    if not values:
        return False
    median = statistics.median(values)
    return all(abs(value - median) <= TOLERANCE_KPA + 1e-9 for value in values)


def under_what_they_are(table: Table) -> Table:
    """Store the readings and corrected pressures of a test under what they are.

    The corrected pressure p1 is the B reading less the stiffness of the
    membrane (ΔB, above 0), so that a p1 above its B reading cannot be.
    Where it is so in every reading of a test, the headings of the file are
    contradicted by its values: some workbooks have the readings under the
    headings of the corrected pressures and the other way round.

    Parameters
    ----------
    table : Table
        The table of a test, its values under the headings of the file and
        in kPa.

    Returns
    -------
    Table
        The table as it is, if it is refused already, if fewer than three
        of its readings have both B and p1, or if p1 is not above B in every
        one of those.

        Otherwise the values are tried the other way round: A with p0, B
        with p1 and C with p2 exchanged, a p1 of 0 left empty as in any
        table. They are stored so, with the remark
        ``UNDER_EACH_OTHERS_HEADINGS``, if B − p1 is then within 1 kPa of
        its median in every reading that has both, and ΔA = (p0 + 0.05 p1)
        / 1.05 − A is within 1 kPa of its median in every reading that has
        the three, at least one having them. C and p2 are exchanged with
        them if p2 − C is then within 1 kPa of that median ΔA in every
        reading that has both; where it is not, or no reading has both and
        one has either, C and p2 are left empty (``C_AND_P2_NOT_TOLD_APART``).
        A reading left with no value is left out and counted.

        If the values do not keep the equations the other way round either,
        the test is refused (``HEADINGS_CONTRADICTED``), its readings as
        headed.
    """
    if table.refusal:
        return table
    as_headed = [reading.measured for reading in table.readings]
    of_b_and_p1 = [
        (b, p1) for _, b, _, _, p1, _ in as_headed if b is not None and p1 is not None
    ]
    if len(of_b_and_p1) < _FEWEST_TO_CONTRADICT or not all(
        p1 > b for b, p1 in of_b_and_p1
    ):
        return table

    no_p1 = 0
    exchanged: list[tuple[float | None, ...]] = []
    for p0, p1, p2, a, b, c in as_headed:
        if p1 == 0:
            p1 = None
            no_p1 += 1
        exchanged.append((a, b, c, p0, p1, p2))
    stiffness = [
        b - p1 for _, b, _, _, p1, _ in exchanged if b is not None and p1 is not None
    ]
    delta_a = [
        (p0 + 0.05 * p1) / 1.05 - a
        for a, _, _, p0, p1, _ in exchanged
        if a is not None and p0 is not None and p1 is not None
    ]
    if not (_one_value(stiffness) and _one_value(delta_a)):
        return dataclasses.replace(table, refusal=HEADINGS_CONTRADICTED)

    notes = [*table.notes, UNDER_EACH_OTHERS_HEADINGS]
    given = statistics.median(delta_a)
    of_c_and_p2 = [
        p2 - c for _, _, c, _, _, p2 in exchanged if c is not None and p2 is not None
    ]
    either = any(c is not None or p2 is not None for _, _, c, _, _, p2 in exchanged)
    told_apart = (
        all(abs(lift - given) <= TOLERANCE_KPA + 1e-9 for lift in of_c_and_p2)
        if of_c_and_p2
        else not either
    )
    if not told_apart:
        exchanged = [(a, b, None, p0, p1, None) for a, b, _, p0, p1, _ in exchanged]
        notes.append(C_AND_P2_NOT_TOLD_APART)
    if no_p1:
        notes.append(_p1_of_0(no_p1))
    readings = tuple(
        dataclasses.replace(reading, measured=values)
        for reading, values in zip(table.readings, exchanged, strict=True)
        if any(value is not None for value in values)
    )
    left_out = len(table.readings) - len(readings)
    if left_out:
        notes.append(f"{counted(left_out, 'reading')} left with no value left out")
    return dataclasses.replace(
        table,
        readings=readings,
        refusal="" if readings else NO_READING,
        notes=tuple(notes),
    )


def _name_above(grid: Grid, header_row: int, depth_column: int) -> str:
    """Find the name a sheet gives its test above the table.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    header_row : int
        The row of names of the table.
    depth_column : int
        The column of depths of the dilatometer block.

    Returns
    -------
    str
        The cell of the first row of the sheet above the depths, if it is
        filled; else the first filled cell of the first row. Empty if the
        table begins in the first row, or the first row is empty.
    """
    if header_row == 0 or not grid:
        return ""
    first = list(grid[0])
    if depth_column < len(first) and label(first[depth_column]):
        return label(first[depth_column])
    return next((label(cell) for cell in first if label(cell)), "")


class Rows:
    """The rows of one test, as they are read one after another.

    The rows of a table of a workbook and those of a test of an AGS file
    are taken in the same way: a cell that holds no number is empty, a 0
    that stands for a reading that was not taken is empty, and a row without
    a reading or a pressure is left out.
    """

    def __init__(self) -> None:
        """Begin with no row."""
        self.readings: list[Reading] = []
        self.text_cells = 0
        self.without_a_pressure = 0
        self.no_c = 0
        self.no_b = 0
        self.no_p1 = 0

    def take(
        self, depth: float, cells: Mapping[str, Any], reported: Sequence[Any]
    ) -> None:
        """Read one row that has a depth.

        Parameters
        ----------
        depth : float
            The depth of the row.
        cells : Mapping[str, Any]
            The cells of its readings and corrected pressures, by the names
            of ``MEASURED_COLUMNS``, as the file holds them.
        reported : Sequence[Any]
            What the file reports beside the reading, in the order of
            ``REPORTED_COLUMNS``.
        """
        values: dict[str, float | None] = {}
        for what in MEASURED_COLUMNS:
            values[what] = number_of(cells.get(what))
            if values[what] is None and text_of(cells.get(what)):
                self.text_cells += 1
        # A 0 in both a reading and its corrected pressure is what the
        # older software and the template write where the reading was not
        # taken; the newer program leaves those cells empty.
        if values["c_kpa"] == 0 and values["p2_kpa"] == 0:
            values["c_kpa"] = values["p2_kpa"] = None
            self.no_c += 1
        if values["b_kpa"] == 0 and values["p1_kpa"] == 0:
            values["b_kpa"] = values["p1_kpa"] = None
            self.no_b += 1
        elif values["p1_kpa"] == 0:
            # A B reading that the software did not correct (it lies too
            # near the A reading): it writes 0 for p1 and no index, also in
            # a table that does not give the B reading itself.
            values["p1_kpa"] = None
            self.no_p1 += 1
        if all(value is None for value in values.values()):
            self.without_a_pressure += 1
            return
        self.readings.append(
            Reading(
                depth, tuple(values[what] for what in MEASURED_COLUMNS), tuple(reported)
            )
        )

    def table(
        self,
        test_name: str,
        push: str,
        calibration_a: float | None = None,
        calibration_b: float | None = None,
        calibration_unit: str = "",
        remarked: Sequence[str] = (),
    ) -> Table:
        """Give the table of the test the rows are of.

        Parameters
        ----------
        test_name : str
            The name of the test.
        push : str
            Its push.
        calibration_a : float or None, optional
            The membrane calibration ΔA that the rows themselves give.
        calibration_b : float or None, optional
            The membrane calibration ΔB, likewise.
        calibration_unit : str, optional
            The unit the file states for them.
        remarked : Sequence[str], optional
            What else was remarked of the test.

        Returns
        -------
        Table
            The readings, in the order of the file, with what was remarked
            and why the test is refused if it is: it has no reading, or one
            of its depths is less than the one before. Two readings at one
            depth are both kept, and counted.
        """
        notes = []
        if self.text_cells:
            notes.append(f"text in {counted(self.text_cells, 'measured cell')}")
        if self.no_c:
            notes.append(f"C and p2 of 0 in {counted(self.no_c, 'reading')}: not taken")
        if self.no_b:
            notes.append(f"B and p1 of 0 in {counted(self.no_b, 'reading')}: not taken")
        if self.no_p1:
            notes.append(_p1_of_0(self.no_p1))
        if self.without_a_pressure:
            notes.append(
                f"{counted(self.without_a_pressure, 'row')} with a depth and no "
                "pressure left out"
            )
        notes.extend(remarked)
        refusal = "" if self.readings else NO_READING
        at_the_same_depth = 0
        for one, other in itertools.pairwise(self.readings):
            if other.depth_m < one.depth_m:
                refusal = DEPTH_LESS_THAN_THE_ONE_BEFORE
                notes.append(f"the depth {other.depth_m:g} m follows {one.depth_m:g} m")
                break
            at_the_same_depth += other.depth_m == one.depth_m
        if at_the_same_depth and not refusal:
            notes.append(
                f"{counted(at_the_same_depth, 'reading')} at the depth of the one before"
            )
        return Table(
            test_name,
            push,
            tuple(self.readings),
            calibration_a,
            calibration_b,
            calibration_unit,
            refusal,
            tuple(notes),
        )


class _RowsOfATable(Rows):
    """The rows of one test of a listed table of a workbook.

    Parameters
    ----------
    combination : _Combination
        What the columns of the table are.
    """

    def __init__(self, combination: _Combination) -> None:
        super().__init__()
        self.combination = combination
        self.calibrations: list[tuple[float | None, float | None]] = []

    def add(self, depth: float, row: Sequence[Any]) -> None:
        """Read one row that has a depth.

        Parameters
        ----------
        depth : float
            The depth of the row.
        row : Sequence[Any]
            Its cells.
        """
        cell = self.combination.cell
        self.calibrations.append(
            (number_of(cell(row, _DELTA_A)), number_of(cell(row, _DELTA_B)))
        )
        reported = []
        for what in REPORTED_COLUMNS:
            if what == "dilatometer_modulus_ed_unit":
                modulus = _as_written(cell(row, "dilatometer_modulus_ed"))
                reported.append(
                    None if modulus is None else self.combination.modulus_unit
                )
            else:
                reported.append(_as_written(cell(row, what)))
        self.take(depth, {what: cell(row, what) for what in MEASURED_COLUMNS}, reported)

    def table_of_the_sheet(self, test_name: str, push: str) -> Table:
        """Give the table of the test the rows are of.

        Parameters
        ----------
        test_name : str
            The name of the test.
        push : str
            Its push.

        Returns
        -------
        Table
            What :meth:`Rows.table` gives, with the calibrations the table
            itself gives where they are one value through the test, and
            with its readings and corrected pressures under what they are
            (:func:`under_what_they_are`).
        """
        calibration_a = calibration_b = None
        unit = ""
        remarked = []
        if _DELTA_A in self.combination.columns:
            given = set(self.calibrations)
            if len(given) == 1:
                ((calibration_a, calibration_b),) = given
                unit = "kPa"
            elif given:
                remarked.append("the calibrations change through the test: not taken")
        return under_what_they_are(
            self.table(test_name, push, calibration_a, calibration_b, unit, remarked)
        )


def read_sheet(grid: Grid) -> Sheet:
    """Read the dilatometer tests of a sheet.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet, row by row.

    Returns
    -------
    Sheet
        The tests of the sheet's table, if one of the first rows is a
        listed row of names with a listed row of units under it. A sheet
        with a row that names the indices of the test and is not listed, or
        whose units are not the listed ones, is refused, with the row as
        written among its notes. A sheet with no such row has no layout.
        A reading is a row under the names with a number in the column of
        depths of the dilatometer block.
    """
    for header_row, row in enumerate(grid[:_HEADER_SEARCH_ROWS]):
        names = folded_row(row)
        combination = _COMBINATIONS.get(names)
        if combination is None:
            if _looks_like_a_table(names):
                written = " | ".join(text_of(cell) for cell in row).rstrip(" |")
                return Sheet(refusal=HEADER_NOT_KNOWN, notes=(f"header: {written}",))
            continue
        return _read_table(grid, header_row, combination)
    return Sheet()


def _read_table(grid: Grid, header_row: int, combination: _Combination) -> Sheet:
    """Read the tests under a listed row of names.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    header_row : int
        The row of names.
    combination : _Combination
        What its columns are.

    Returns
    -------
    Sheet
        The tests, or the refusal of a row of units that is not listed.
    """
    first = header_row + 1
    notes: tuple[str, ...] = ()
    if combination.units:
        under = grid[first] if first < len(grid) else ()
        units = folded_row(under)
        if units not in combination.units:
            written = " | ".join(text_of(cell) for cell in under).rstrip(" |")
            return Sheet(refusal=UNITS_NOT_KNOWN, notes=(f"units: {written}",))
        notes = tuple(filter(None, (combination.units[units],)))
        first += 1
    depth_column = combination.columns.index(_DEPTH)
    names_its_tests = _TEST_NAME in combination.columns
    by_test: dict[tuple[str, str], _RowsOfATable] = {}
    for row in grid[first:]:
        depth = number_of(row[depth_column]) if depth_column < len(row) else None
        if depth is None:
            continue
        test = ("", "")
        if names_its_tests:
            test = (
                label(combination.cell(row, _TEST_NAME)),
                label(combination.cell(row, _PUSH)),
            )
        if test not in by_test:
            by_test[test] = _RowsOfATable(combination)
        by_test[test].add(depth, row)
    if not by_test:
        by_test["", ""] = _RowsOfATable(combination)
    name_above = "" if names_its_tests else _name_above(grid, header_row, depth_column)
    return Sheet(
        combination.layout,
        tuple(
            rows.table_of_the_sheet(test_name or name_above, push)
            for (test_name, push), rows in by_test.items()
        ),
        notes=notes,
    )
