"""Read the values that stand beside a dilatometer test in its workbook.

Two sheets of details are read, each by its exact labels:

- the information sheet of the two-block layout (headed ``TABULATED SDMT
  DATA``): the code of the test, its predrill depth, the groundwater level
  the investigator assumed, and the line of comments, which says whether the
  ground was improved;
- the sheet ``DMT Setup`` of the newer template: for each test its predrill
  depth, its water level with the origin of that level, and the membrane
  calibrations.

Nothing else of these workbooks is read. Their other fields name the people
who did the work (the operator, the engineer, the client), and the sheet
``Test Information`` of the newer template holds nothing but such fields.

Where it sits in a run: in the ``dilatometer`` stage, ``run._read_workbook``
calls :func:`read_information`, and :func:`read_setup` where that finds
nothing, on each sheet that has no table and is not refused.
``run._add_test`` calls :func:`calibrations_borne_out` and :func:`remarks`
for each test taken.
``ags.py`` makes the findings of a test of an AGS file with
:func:`depth_finding` and :func:`level_finding`, and checks its units with
:func:`units_that_hold`.

When you would change it: when a sheet of details writes its labels, or the
origin of a level, in words that are not read (``_SETUP``,
``_KIND_OF_AN_ORIGIN`` and the labels of :func:`read_information`). Why only
named cells are read: rule 8 of docs/methods/dilatometer-tests.md.

Be careful: do not read the other fields: they name people. The notes
(``HOLD_AS_BAR`` and the words after it) are stored words. Some notes are
taken from ``cpt/supplemental.py``, so a change to one of them changes the
findings of the ``cpt`` stage too.

The details follow. A level is sorted as the reader of the values beside a
CPT trace sorts one (:mod:`geotech_extract.cpt.supplemental`), with its
kinds and its notes: a level is measured, assumed or estimated where the
sheet says so; a 0 is a level only where the sheet says it was measured;
beside a hole that collapsed the depth is that of the collapse, and a 0
there means that no depth was got.
"""

import dataclasses
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from geotech_extract.cells import cell_at, text_of
from geotech_extract.cpt import supplemental
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import Finding
from geotech_extract.dilatometer.layouts import (
    TOLERANCE_KPA,
    Grid,
    Reading,
    counted,
    fold,
    folded_row,
    label,
    number_of,
)

HOLD_AS_BAR = (
    "the calibrations are headed kPa and give p1 from B only as bar: converted to kPa"
)
HOLD_AS_KPA = "the calibrations are headed bar and give p1 from B only as kPa: kept"
CONVERTED_FROM_BAR = "the calibrations were converted from bar to kPa"
NOT_BORNE_OUT = "the calibrations do not give p1 from B in kPa or in bar: not stored"
CANNOT_BE_CHECKED = (
    "the unit of the calibrations cannot be checked against the readings: not stored"
)
NO_UNIT_HOLD_AS_KPA = (
    "the calibrations have no stated unit and give p1 from B only as kPa: kept"
)
NO_UNIT_HOLD_AS_BAR = (
    "the calibrations have no stated unit and give p1 from B only as bar: "
    "converted to kPa"
)
NOT_A_NUMBER = "is not a number"

_INFORMATION_TITLE = "tabulated sdmt data"
_UNIT_OF_A_DEPTH = "m below ground level"
_SETUP = (
    "Predrill (m)",
    "Water Level (m)",
    "Water Level Origin",
    "Diaphragm Thickness (mm)",
    "A Calibration (kPa)",
    "B Calibration (kPa)",
    "Test Name",
    "Push",
)
_SETUP_NAMES = folded_row(_SETUP)

# What the origin of a level says of it. A hole that collapsed and an origin
# that is unknown give no level.
_KIND_OF_AN_ORIGIN = {
    "": labels.STATED,
    "assumed": labels.ASSUMED,
    "estimated": labels.ESTIMATED,
    "measured": labels.MEASURED,
    "measured after testing": labels.MEASURED,
}
_COLLAPSED = "hole collapse"
_UNKNOWN = "unknown"

KPA_OF = {"kpa": 1.0, "bar": 100.0}
"""The units of pressure that are read in a dilatometer file, by name in lower
case, each with how many kPa one of it is."""


@dataclass(frozen=True)
class Details:
    """What a sheet of details says of one test.

    Attributes
    ----------
    test_name : str
        The name the sheet gives the test it is of.
    push : str
        The push of that test; empty where the sheet gives none.
    findings : tuple[Finding, ...]
        The predrill depth, the groundwater level or the depth of a
        collapse, each with the cell of its label, and the word that there
        is none where the sheet says so.
    calibration_a : float or None
        The membrane calibration ΔA, as written.
    calibration_b : float or None
        The membrane calibration ΔB, as written.
    calibration_unit : str
        The unit the sheet states for them; empty if it gives none.
    comment : str or None
        The comment the sheet gives about the test.
    """

    test_name: str
    push: str
    findings: tuple[Finding, ...]
    calibration_a: float | None = None
    calibration_b: float | None = None
    calibration_unit: str = ""
    comment: str | None = None


def depth_finding(
    quantity: str, kind: str, written_label: str, cell: Any, place: tuple[int, int]
) -> Finding | None:
    """Make the finding of a depth under a label.

    Parameters
    ----------
    quantity : str
        ``PREDRILL_DEPTH``, ``COLLAPSE_DEPTH`` or ``GROUNDWATER_LEVEL``.
    kind : str
        The kind of figure the sheet says it is.
    written_label : str
        The label as written.
    cell : Any
        The cell of the value.
    place : tuple[int, int]
        The row and the column of the label.

    Returns
    -------
    Finding or None
        The depth; a refusal for a cell that holds words, and for a
        negative number; None for an empty cell.
    """
    written = text_of(cell)
    if not written:
        return None
    number = number_of(cell)
    if number is None:
        return Finding(
            quantity, None, labels.REFUSED, written_label, written, *place, NOT_A_NUMBER
        )
    if number < 0:
        return Finding(
            quantity,
            None,
            labels.REFUSED,
            written_label,
            written,
            *place,
            supplemental.NEGATIVE_DEPTH,
        )
    return Finding(quantity, number, kind, written_label, written, *place)


def read_information(grid: Grid) -> Details | None:
    """Read the information sheet of the two-block layout.

    Parameters
    ----------
    grid : Grid
        The cells of a sheet.

    Returns
    -------
    Details or None
        The code of the test (``SDMT ID Code:``), its predrill depth
        (``Pre-Drill:``), the level the investigator assumed (``Assumed
        GWL:``; a 0 is no level) and the comment (``Comments:``), each
        from the cell beside its label in the first column. A depth whose
        unit is not ``m below ground level`` is refused. None for a sheet
        that is not headed ``TABULATED SDMT DATA``.
    """
    if not grid or not grid[0] or fold(grid[0][0]) != _INFORMATION_TITLE:
        return None
    test_name = ""
    comment = None
    findings: list[Finding] = []
    for place, row in enumerate(grid):
        if not row:
            continue
        written_label = text_of(row[0])
        name = written_label.lower()
        beside = cell_at(row, 1)
        if name == "sdmt id code:":
            test_name = label(beside)
        elif name == "comments:":
            comment = text_of(beside) if isinstance(beside, str) else None
            comment = comment or None
        elif name in {"pre-drill:", "assumed gwl:"}:
            level = name == "assumed gwl:"
            finding = depth_finding(
                labels.GROUNDWATER_LEVEL if level else labels.PREDRILL_DEPTH,
                labels.ASSUMED if level else labels.STATED,
                written_label,
                beside,
                (place, 0),
            )
            if finding is None:
                continue
            unit = text_of(cell_at(row, 2))
            if finding.value is not None and unit.lower() != _UNIT_OF_A_DEPTH:
                finding = refused_for_its_unit(finding, unit)
            elif level and finding.value == 0:
                finding = dataclasses.replace(
                    finding,
                    value=None,
                    kind=labels.NOT_GIVEN,
                    note=supplemental.ZERO_NOT_MEASURED,
                )
            findings.append(finding)
    return Details(test_name, "", tuple(findings), comment=comment)


def looks_like_a_setup(grid: Grid) -> bool:
    """Say whether a sheet is one of the setup of dilatometer tests.

    Parameters
    ----------
    grid : Grid
        The cells of a sheet.

    Returns
    -------
    bool
        True if its first row names a membrane calibration: such a sheet
        that :func:`read_setup` does not read has names that are not the
        listed ones, which is reported.
    """
    return bool(grid) and any("calibration" in fold(cell) for cell in grid[0])


def level_finding(
    cell: Any,
    origin_cell: Any,
    place: tuple[int, int],
    written_label: str = _SETUP[1],
) -> Finding | None:
    """Make the finding of the water level of a test that gives its origin.

    Parameters
    ----------
    cell : Any
        The cell of the level.
    origin_cell : Any
        The cell of its origin; empty where the file gives none.
    place : tuple[int, int]
        The row and the column of the label of the level.
    written_label : str, optional
        The label of the level as written: that of the setup sheet, or the
        heading of an AGS file.

    Returns
    -------
    Finding or None
        The level with the kind its origin gives it; the depth of the
        collapse beside a hole that collapsed; the word that there is no
        level for an origin that is unknown, for a collapse without a
        depth, and for a 0 that the sheet does not say was measured; a
        refusal for an origin that is not understood. None for an empty
        cell whose origin gives no word either.
    """
    origin = text_of(origin_cell)
    written = text_of(cell)

    def none(why: str, kind: str = labels.NOT_GIVEN) -> Finding:
        """Make the finding that the test has no level.

        Parameters
        ----------
        why : str
            Why there is none.
        kind : str, optional
            ``NOT_GIVEN``, or ``REFUSED`` for a level that is not taken.

        Returns
        -------
        Finding
            The finding, without a value.
        """
        return Finding(
            labels.GROUNDWATER_LEVEL, None, kind, written_label, written, *place, why
        )

    if origin.lower() == _UNKNOWN:
        # The field then holds the depth of the hole, not a level.
        return none(supplemental.ORIGIN_UNKNOWN)
    collapsed = origin.lower() == _COLLAPSED
    quantity = labels.COLLAPSE_DEPTH if collapsed else labels.GROUNDWATER_LEVEL
    kind = labels.STATED if collapsed else _KIND_OF_AN_ORIGIN.get(origin.lower())
    finding = depth_finding(quantity, kind or "", written_label, cell, place)
    if collapsed and (finding is None or finding.value == 0):
        return none(supplemental.COLLAPSED)
    if finding is None or finding.value is None:
        return finding
    if kind is None:
        return none(f"{supplemental.ORIGIN_NOT_UNDERSTOOD}: {origin}", labels.REFUSED)
    if finding.value == 0 and kind != labels.MEASURED:
        return none(supplemental.ZERO_OF_A_PROGRAM)
    return dataclasses.replace(finding, note=f"origin: {origin}" if origin else "")


def read_setup(grid: Grid) -> tuple[Details, ...] | None:
    """Read the sheet ``DMT Setup`` of the newer template.

    Parameters
    ----------
    grid : Grid
        The cells of a sheet.

    Returns
    -------
    tuple[Details, ...] or None
        For each row that names a test: its predrill depth, its water
        level sorted by its origin, and its calibrations, which the sheet
        heads kPa. None for a sheet whose first row is not the listed row
        of names.
    """
    if not grid or folded_row(grid[0]) != _SETUP_NAMES:
        return None
    tests = []
    for row in grid[1:]:
        test_name, push = label(cell_at(row, 6)), label(cell_at(row, 7))
        if not test_name and not push:
            continue
        findings = (
            depth_finding(
                labels.PREDRILL_DEPTH, labels.STATED, _SETUP[0], cell_at(row, 0), (0, 0)
            ),
            level_finding(cell_at(row, 1), cell_at(row, 2), (0, 1)),
        )
        tests.append(
            Details(
                test_name,
                push,
                tuple(finding for finding in findings if finding is not None),
                number_of(cell_at(row, 4)),
                number_of(cell_at(row, 5)),
                "kPa",
            )
        )
    return tuple(tests)


def scaled(value: float, factor: float) -> float:
    """Convert a value of a file to another unit.

    Parameters
    ----------
    value : float
        The value as the file holds it.
    factor : float
        What one of its unit is in the other.

    Returns
    -------
    float
        The value in the other unit, to the digits the file gives: 0.07
        bar is 7 kPa, not 7.000000000000001.
    """
    return float(Decimal(repr(value)) * Decimal(repr(factor)))


def gives_p1(readings: Sequence[Reading], calibration_b_kpa: float) -> bool | None:
    """Say whether a calibration ΔB gives the corrected pressure p1 from B.

    Parameters
    ----------
    readings : Sequence[Reading]
        The readings of a test.
    calibration_b_kpa : float
        The calibration, in kPa.

    Returns
    -------
    bool or None
        Whether p1 = B − ΔB holds within 1 kPa in every reading that has
        both; None if no reading has both.
    """
    pairs = [
        (reading.measured[1], reading.measured[4])
        for reading in readings
        if reading.measured[1] is not None and reading.measured[4] is not None
    ]
    if not pairs:
        return None
    return all(abs(p1 - (b - calibration_b_kpa)) <= TOLERANCE_KPA for b, p1 in pairs)


def units_that_hold(
    readings: Sequence[Reading],
    calibration_b: float | None,
    factors: Iterable[float],
    tried: Callable[[float, float], Iterable[tuple[Sequence[Reading], float]]],
) -> tuple[list[float], bool]:
    """Find the units in which a test's readings bear its calibration out.

    Parameters
    ----------
    readings : Sequence[Reading]
        The readings of the test, as written.
    calibration_b : float or None
        Its calibration ΔB, as written.
    factors : Iterable[float]
        The factors to kPa of the units in question.
    tried : Callable[[float, float], Iterable[tuple[Sequence[Reading], float]]]
        For a factor and ΔB as written, the readings and the ΔB in kPa to
        try under it.

    Returns
    -------
    tuple[list[float], bool]
        The factors under which p1 = B − ΔB holds within 1 kPa in every
        reading that has both (:func:`gives_p1`) in one of their tries, and
        whether the readings could tell: they have a reading with both B
        and p1, the calibration is given, and no unit holds. Nothing holds
        and nothing could be told without a calibration.
    """
    if calibration_b is None:
        return [], False
    holding = [
        factor
        for factor in factors
        if any(
            gives_p1(tried_readings, b)
            for tried_readings, b in tried(factor, calibration_b)
        )
    ]
    return holding, gives_p1(readings, 0.0) is not None and not holding


def refused_for_its_unit(finding: Finding, unit: str) -> Finding:
    """Refuse a depth whose unit is not known.

    Parameters
    ----------
    finding : Finding
        A depth that has a value.
    unit : str
        The unit the file states for it.

    Returns
    -------
    Finding
        The finding without its value, refused, its note naming the unit.
    """
    return dataclasses.replace(
        finding,
        value=None,
        kind=labels.REFUSED,
        note=f"its unit is not known: {unit or 'none'}",
    )


def calibrations_borne_out(
    calibration_a: float | None,
    calibration_b: float | None,
    unit: str,
    readings: Sequence[Reading],
) -> tuple[float | None, float | None, str]:
    """Give the membrane calibrations of a test in kPa, if its readings bear them out.

    The files do not always state the unit the calibrations are in: some
    workbooks head them kPa and hold bar. The corrected pressure p1 is the
    B reading less ΔB, so that the readings of the test say which it is.

    Parameters
    ----------
    calibration_a : float or None
        ΔA as written.
    calibration_b : float or None
        ΔB as written.
    unit : str
        The unit the file states for them: ``kPa`` or ``bar``; empty if it
        states none.
    readings : Sequence[Reading]
        The readings of the test.

    Returns
    -------
    tuple[float or None, float or None, str]
        ΔA and ΔB in kPa, and what is remarked. They are kept where p1 =
        B − ΔB holds within 1 kPa in every reading under exactly one of
        kPa and bar, whichever the file states or if it states none, with
        a note where that is not kPa as stated. They are not stored, with
        the reason, where the file states another unit, where no reading
        has both B and p1 or both units hold, and where neither holds.
        Nothing for a test without both calibrations.
    """
    if calibration_a is None or calibration_b is None:
        return None, None, ""
    stated = KPA_OF.get(unit.lower())
    if stated is None and unit:
        return None, None, f"the calibrations are headed {unit}: not stored"
    holding, checked = units_that_hold(
        readings,
        calibration_b,
        KPA_OF.values(),
        lambda factor, b: [(readings, scaled(b, factor))],
    )
    if len(holding) != 1:
        return None, None, NOT_BORNE_OUT if checked else CANNOT_BE_CHECKED
    (factor,) = holding
    if stated is None:
        note = NO_UNIT_HOLD_AS_KPA if factor == 1.0 else NO_UNIT_HOLD_AS_BAR
    elif factor == stated:
        note = "" if factor == 1.0 else CONVERTED_FROM_BAR
    else:
        note = HOLD_AS_BAR if factor > stated else HOLD_AS_KPA
    return scaled(calibration_a, factor), scaled(calibration_b, factor), note


def remarks(
    readings: Sequence[Reading],
    calibration_a_kpa: float | None,
    calibration_b_kpa: float | None,
) -> tuple[str, ...]:
    """Remark on the readings of a test that do not follow from one another.

    Nothing is changed by these remarks: they are for whoever reads the
    report.

    Parameters
    ----------
    readings : Sequence[Reading]
        The readings of the test.
    calibration_a_kpa : float or None
        The membrane calibration ΔA of the test, in kPa.
    calibration_b_kpa : float or None
        The membrane calibration ΔB, in kPa.

    Returns
    -------
    tuple[str, ...]
        In how many readings B is not above A; p1 is not above p0; p1 is
        above B (in some or too few readings to show the headings wrong:
        see :func:`geotech_extract.dilatometer.layouts.under_what_they_are`);
        and, where the test has its calibrations, p1 is not B − ΔB or p0 is
        not 1.05 (A + ΔA) − 0.05 (B − ΔB) within 1 kPa.
    """
    b_low = p1_low = p1_high = unlike = 0
    for reading in readings:
        a, b, _, p0, p1, _ = reading.measured
        b_low += a is not None and b is not None and b <= a
        p1_low += p0 is not None and p1 is not None and p1 <= p0
        p1_high += b is not None and p1 is not None and p1 > b
        if calibration_a_kpa is None or calibration_b_kpa is None:
            continue
        if b is None or p1 is None:
            continue
        follows = abs(p1 - (b - calibration_b_kpa)) <= TOLERANCE_KPA
        if a is not None and p0 is not None:
            given = 1.05 * (a + calibration_a_kpa) - 0.05 * (b - calibration_b_kpa)
            follows = follows and abs(p0 - given) <= TOLERANCE_KPA
        unlike += not follows
    told = []
    if b_low:
        told.append(f"B not above A in {counted(b_low, 'reading')}")
    if p1_low:
        told.append(f"p1 not above p0 in {counted(p1_low, 'reading')}")
    if p1_high:
        told.append(f"p1 above B in {counted(p1_high, 'reading')}")
    if unlike:
        told.append(
            "p0 or p1 does not follow from A, B and the calibrations within 1 kPa "
            f"in {counted(unlike, 'reading')}"
        )
    return tuple(told)
