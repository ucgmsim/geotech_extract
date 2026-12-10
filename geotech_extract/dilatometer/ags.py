"""Read the dilatometer tests of an AGS file.

An AGS file gives the tests of a flat dilatometer in the groups ``DMTG`` (a
row for each test) and ``DMTT`` (a row for each reading). Two sets of
headings are in use: that of the format, which names the location, the test
and the depth ``LOCA_ID``, ``DMTG_TESN`` and ``DMTT_DPTH``; and that of the
source's own export, which names them ``PointID``, ``ItemKey`` and
``Depth`` and adds a group ``DMTP`` of what was worked out for each reading.

Of these groups only the listed headings are read: the depth, the readings
and the corrected pressures, the shear wave velocity, what the file reports
beside a reading, and of a test its water level, its predrill depth and its
membrane calibrations. The other headings of a test name the crew and hold
remarks, and are not read.

The units decide what is stored, so each is kept with its heading, as the
file states it (:mod:`geotech_extract.files.ags`).

Where it sits in a run: in the ``dilatometer`` stage, ``run._read_ags`` calls
:func:`read_tests`, then :func:`judged` for each test, for the AGS file of a
record whose workbooks give no test. The ``velocity`` stage reads the shear
wave velocities of the tests (``DMTT_SWV``) with :func:`read_tests` too
(``velocity/run.py``). This file reads the groups with
``files.ags_parser.load_ags_tables``, and judges a test with the helpers of
``layouts.py`` and ``setup.py``.

When you would change it: when an AGS file writes a dilatometer test under
headings, or in units, that are not listed. Why: rule 5 (the units) and
rule 7 (when an AGS file is read) of docs/methods/dilatometer-tests.md.

Be careful: a change to :func:`read_tests` changes the ``velocity`` stage
too. The notes of a test, such as ``HOLD_AS_KPA`` and ``P1_ABOVE_B``, are
stored words.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import Finding
from geotech_extract.dilatometer import setup
from geotech_extract.dilatometer.layouts import (
    HEADINGS_CONTRADICTED,
    MEASURED_COLUMNS,
    REPORTED_COLUMNS,
    UNDER_EACH_OTHERS_HEADINGS,
    UNITS_NOT_KNOWN,
    Reading,
    Rows,
    Table,
    counted,
    number_of,
    under_what_they_are,
)
from geotech_extract.files.ags import AgsError, rows_and_units
from geotech_extract.files.ags_parser import load_ags_tables

TESTS_GROUP = "DMTG"
READINGS_GROUP = "DMTT"
REPORTED_GROUP = "DMTP"

READINGS = ("DMTT_PTA", "DMTT_PTB", "DMTT_PTC")
"""The headings of the readings A, B and C."""

PRESSURES = ("DMTT_APTA", "DMTT_APTB", "DMTT_APTC")
"""The headings of the corrected pressures p0, p1 and p2."""

VELOCITY = "DMTT_SWV"
"""The heading of the shear wave velocity of a seismic dilatometer."""

WATER_LEVEL = "DMTG_WAT"
WATER_LEVEL_ORIGIN = "DMTG_WATA"
PREDRILL = "DMTG_PDRL"
CALIBRATION_A = "DMTG_BCVA"
CALIBRATION_B = "DMTG_BCVB"

REPORTED = {
    "DMTT_EGAM": ("unit_weight_kn_per_m3", "kN/m3"),
    "DMTT_ISPP": ("pore_pressure_kpa", "kPa"),
    "DMTT_EEFS": ("effective_vertical_stress_kpa", "kPa"),
    "DMTP_EGAM": ("unit_weight_kn_per_m3", "kN/m3"),
    "DMTP_ISPP": ("pore_pressure_kpa", "kPa"),
    "DMTP_EEFS": ("effective_vertical_stress_kpa", "kPa"),
    "DMTP_DMID": ("material_index_id", ""),
    "DMTP_DKD": ("horizontal_stress_index_kd", ""),
    "DMTP_DED": ("dilatometer_modulus_ed", "MPa"),
    "DMTP_DUD": ("pore_pressure_index_ud", ""),
    "DMTP_DKO": ("k0", ""),
    "DMTP_DOCR": ("ocr", ""),
    "DMTP_DVDM": ("constrained_modulus_m_mpa", "MPa"),
    "DMTP_DSU": ("undrained_shear_strength_cu_kpa", "kPa"),
    "DMTP_DPHI": ("friction_angle_deg", "deg"),
    "DMTP_DSD": ("soil_description", ""),
}
"""For each heading of what a file reports beside a reading: the column of
the file of what is reported that it is written to, and the unit it must
state to be. The heading of the total vertical stress (``DMTT_ETVS``,
``DMTP_ETVS``) is not among them: where it is filled it holds what the
other values of its row make the effective stress."""

HOLD_AS_KPA = "the readings are headed bar and give p1 from B only as kPa: kept"
CONVERTED_FROM_BAR = "the readings were converted from bar to kPa"
NOT_BORNE_OUT = (
    "the readings are headed bar and give p1 from B neither as kPa nor as bar: "
    "A, B and C not stored"
)
CANNOT_BE_CHECKED = (
    "the readings are headed bar, which nothing of the test can be checked "
    "against: A, B and C not stored"
)

P1_ABOVE_B = (
    "p1 stands above B in every reading that holds both (B in kPa as settled, "
    "or as headed): p1 is B less the corrections of the membrane, so the test "
    "is not stored"
)

_KEYS = (("LOCA_ID", "DMTG_TESN", "DMTT_DPTH"), ("PointID", "ItemKey", "Depth"))
_DEPTH_WITHOUT_A_UNIT = "Depth"
_OF_A_READING = (
    *READINGS,
    *PRESSURES,
    VELOCITY,
    *(heading for heading in REPORTED if heading.startswith(READINGS_GROUP)),
)
_OF_A_TEST = (PREDRILL, WATER_LEVEL, WATER_LEVEL_ORIGIN, CALIBRATION_A, CALIBRATION_B)
_WORKED_OUT = tuple(heading for heading in REPORTED if heading.startswith("DMTP"))


class HeadingsError(AgsError):
    """Raised when a dilatometer group of an AGS file is not a listed one."""


@dataclass(frozen=True)
class AgsTest:
    """One dilatometer test of an AGS file, as the file gives it.

    Attributes
    ----------
    location : str
        The location of the test (``LOCA_ID`` or ``PointID``).
    test : str
        What the file calls the test at that location (``DMTG_TESN`` or
        ``ItemKey``): a number, or a name such as ``1 VS``.
    depth_heading : str
        The heading of the depth of a reading: ``DMTT_DPTH`` or ``Depth``.
    rows : tuple[Mapping[str, str], ...]
        The rows of the test in the group of readings, in the order of the
        file: the cell under each listed heading the file has, as written,
        with the cells of the row of the same depth in the group of what
        was worked out, if the file has one.
    units : Mapping[str, str]
        The unit the file states for each listed heading it has, also for
        those of the test; empty where it states none.
    setup : Mapping[str, str]
        The cells of the test's row in the group of tests under the listed
        headings the file has: the predrill depth, the water level and its
        origin, the membrane calibrations. Empty if the group has no row
        for the test.
    """

    location: str
    test: str
    depth_heading: str
    rows: tuple[Mapping[str, str], ...]
    units: Mapping[str, str]
    setup: Mapping[str, str]


def _depth_key(cell: str) -> float | str:
    """Give what the rows of one depth are matched by.

    Parameters
    ----------
    cell : str
        The depth of a row, as written.

    Returns
    -------
    float or str
        The number it holds, so that ``0.2`` and ``0.20`` are one depth;
        the text itself where it holds none.
    """
    number = number_of(cell)
    return cell if number is None else number


def _not_the_listed(group: str, units: Mapping[str, str]) -> HeadingsError:
    """Make the refusal of a group whose headings are not the listed ones.

    Parameters
    ----------
    group : str
        The group.
    units : Mapping[str, str]
        Its headings, each with its unit.

    Returns
    -------
    HeadingsError
        The error, which names the group and its headings.
    """
    return HeadingsError(
        f"the headings of the group {group} are not the listed ones: {', '.join(units)}"
    )


def read_tests(path: Path) -> list[AgsTest]:
    """Read the dilatometer tests of an AGS file.

    Parameters
    ----------
    path : Path
        An AGS file.

    Returns
    -------
    list[AgsTest]
        The tests of the group of readings, in the order the file first
        names each, with the row of each in the group of tests. Empty for a
        file without the group of readings.

    Raises
    ------
    HeadingsError
        If the group of readings has neither set of headings for the
        location, the test and the depth, or lacks a heading of the
        readings or the corrected pressures, or another group does not name
        the location and the test as it does.
    AgsError
        If the file cannot be read, or a group has rows whose cells cannot
        be told to their headings.
    """
    try:
        tables = load_ags_tables(path)
    except Exception as error:
        raise AgsError(f"{type(error).__name__}: {error}") from error
    if READINGS_GROUP not in tables:
        return []
    readings, units = rows_and_units(tables[READINGS_GROUP], READINGS_GROUP)
    keys = next((keys for keys in _KEYS if set(keys) <= units.keys()), None)
    lacking = [heading for heading in (*READINGS, *PRESSURES) if heading not in units]
    if keys is None or lacking:
        raise _not_the_listed(READINGS_GROUP, units)
    location_heading, test_heading, depth_heading = keys
    stated = {
        heading: units[heading]
        for heading in (depth_heading, *_OF_A_READING)
        if heading in units
    }

    setups: dict[tuple[str, str], dict[str, str]] = {}
    if TESTS_GROUP in tables:
        rows, units_of_a_test = rows_and_units(tables[TESTS_GROUP], TESTS_GROUP)
        if not {location_heading, test_heading} <= units_of_a_test.keys():
            raise _not_the_listed(TESTS_GROUP, units_of_a_test)
        of_a_test = [heading for heading in _OF_A_TEST if heading in units_of_a_test]
        stated |= {heading: units_of_a_test[heading] for heading in of_a_test}
        for row in rows:
            setups.setdefault(
                (row[location_heading], row[test_heading]),
                {heading: row[heading] for heading in of_a_test},
            )

    worked_out: dict[tuple[str, str, float | str], dict[str, str] | None] = {}
    if REPORTED_GROUP in tables:
        rows, units_worked_out = rows_and_units(tables[REPORTED_GROUP], REPORTED_GROUP)
        if not set(keys) <= units_worked_out.keys():
            raise _not_the_listed(REPORTED_GROUP, units_worked_out)
        of_a_row = [heading for heading in _WORKED_OUT if heading in units_worked_out]
        stated |= {heading: units_worked_out[heading] for heading in of_a_row}
        for row in rows:
            key = (
                row[location_heading],
                row[test_heading],
                _depth_key(row[depth_heading]),
            )
            # Two rows of one depth cannot be told to their readings.
            worked_out[key] = (
                None
                if key in worked_out
                else {heading: row[heading] for heading in of_a_row}
            )

    of_a_reading = [heading for heading in _OF_A_READING if heading in units]
    by_test: dict[tuple[str, str], list[Mapping[str, str]]] = {}
    for row in readings:
        test = (row[location_heading], row[test_heading])
        cells = {heading: row[heading] for heading in (depth_heading, *of_a_reading)}
        cells |= worked_out.get((*test, _depth_key(row[depth_heading]))) or {}
        by_test.setdefault(test, []).append(cells)
    return [
        AgsTest(
            location,
            test,
            depth_heading,
            tuple(rows),
            stated,
            setups.get((location, test), {}),
        )
        for (location, test), rows in by_test.items()
    ]


@dataclass(frozen=True)
class Judged:
    """What the stage makes of one test of an AGS file.

    Attributes
    ----------
    table : Table
        The test as the table of a workbook is given: its name the
        location, its push the test, its readings in kPa, the calibrations
        as written with the unit the file states for them, what was
        remarked, and why the test is refused if it is.
    findings : tuple[Finding, ...]
        The predrill depth and the water level of the test, each under its
        heading.
    velocities : int
        How many rows of the test hold a shear wave velocity.
    """

    table: Table
    findings: tuple[Finding, ...]
    velocities: int


def headed(unit: str) -> str:
    """Say how a heading is headed.

    Parameters
    ----------
    unit : str
        The unit the file states for the heading.

    Returns
    -------
    str
        The unit; ``with no unit`` where the file states none.
    """
    return unit or "with no unit"


def depths_in_metres(test: AgsTest) -> bool:
    """Say whether the depths of the readings of a test are in metres.

    Parameters
    ----------
    test : AgsTest
        A test of an AGS file.

    Returns
    -------
    bool
        True if the heading of the depth states ``m``, and for the heading
        ``Depth`` of the source's own export, which states no unit and is
        in metres.
    """
    unit = test.units.get(test.depth_heading, "")
    return unit.lower() == "m" or (
        not unit and test.depth_heading == _DEPTH_WITHOUT_A_UNIT
    )


def _in_metres(finding: Finding | None, unit: str) -> Finding | None:
    """Refuse a depth whose heading is not in metres.

    Parameters
    ----------
    finding : Finding or None
        A depth found under a heading of the group of tests.
    unit : str
        The unit the file states for that heading.

    Returns
    -------
    Finding or None
        The finding; a refusal in its place if it has a value and the unit
        is not ``m``.
    """
    if finding is None or finding.value is None or unit.lower() == "m":
        return finding
    return setup.refused_for_its_unit(finding, unit)


def _findings(test: AgsTest) -> tuple[Finding, ...]:
    """Give the values that stand beside a test in the group of tests.

    Parameters
    ----------
    test : AgsTest
        A test of an AGS file.

    Returns
    -------
    tuple[Finding, ...]
        The predrill depth, and the water level sorted by its origin as
        that of a workbook is: without an origin it is stated, and a 0 is a
        level only where the origin says that it was measured. The place of
        a finding is not that of a cell: an AGS file has no sheet.
    """
    place = (0, 0)
    found = [
        _in_metres(
            setup.depth_finding(
                labels.PREDRILL_DEPTH,
                labels.STATED,
                PREDRILL,
                test.setup.get(PREDRILL),
                place,
            ),
            test.units.get(PREDRILL, ""),
        ),
        _in_metres(
            setup.level_finding(
                test.setup.get(WATER_LEVEL),
                test.setup.get(WATER_LEVEL_ORIGIN),
                place,
                WATER_LEVEL,
            ),
            test.units.get(WATER_LEVEL, ""),
        ),
    ]
    return tuple(finding for finding in found if finding is not None)


def _reported(
    row: Mapping[str, str], units: Mapping[str, str], not_taken: Sequence[str]
) -> tuple[str | None, ...]:
    """Give what a file reports beside one reading.

    Parameters
    ----------
    row : Mapping[str, str]
        The cells of the row, by their headings.
    units : Mapping[str, str]
        The stated unit of each heading.
    not_taken : Sequence[str]
        The headings that are not in the unit of their column.

    Returns
    -------
    tuple[str or None, ...]
        The cells in the order of ``REPORTED_COLUMNS``, as written; None
        for an empty cell and for a column the file does not have. The
        unit of the dilatometer modulus stands beside a modulus.
    """
    cells: dict[str, str | None] = dict.fromkeys(REPORTED_COLUMNS)
    for heading, (column, _) in REPORTED.items():
        if heading in not_taken or not row.get(heading):
            continue
        cells[column] = row[heading]
        if column == "dilatometer_modulus_ed":
            cells["dilatometer_modulus_ed_unit"] = units[heading]
    return tuple(cells.values())


def _scaled(readings: Sequence[Reading], factor: float | None) -> tuple[Reading, ...]:
    """Give readings with their A, B and C in another unit, or without them.

    Parameters
    ----------
    readings : Sequence[Reading]
        The readings of a test.
    factor : float or None
        What one of the unit of A, B and C is in kPa; None to leave them
        empty.

    Returns
    -------
    tuple[Reading, ...]
        The readings, their corrected pressures as they were.
    """
    return tuple(
        dataclasses.replace(
            reading,
            measured=(
                *(
                    None
                    if value is None or factor is None
                    else setup.scaled(value, factor)
                    for value in reading.measured[:3]
                ),
                *reading.measured[3:],
            ),
        )
        for reading in readings
    )


def _in_kpa(
    test: AgsTest, readings: Sequence[Reading], calibration_b: float | None
) -> tuple[tuple[Reading, ...], str]:
    """Give the readings of a test with A, B and C in kPa, where the file shows the unit.

    The corrected pressures of an AGS file are in kPa. Its readings are
    headed kPa or bar, and some files head them bar and hold kPa. The
    corrected pressure p1 is the B reading less the calibration ΔB, so that
    a test with its calibration says which unit its readings hold.

    Parameters
    ----------
    test : AgsTest
        A test of an AGS file.
    readings : Sequence[Reading]
        Its readings, A, B and C as the file holds them.
    calibration_b : float or None
        The membrane calibration ΔB of the test, as written.

    Returns
    -------
    tuple[tuple[Reading, ...], str]
        The readings and what is remarked, the unit of a heading whose
        column holds no value not counted. Readings headed kPa are kept.
        Readings headed bar are kept or converted where p1 = B − ΔB holds
        within 1 kPa in every reading under exactly one of kPa and bar,
        whichever of the two the calibration is in. Otherwise, and under
        any other heading, A, B and C are left empty, with the reason.
    """
    if all(value is None for reading in readings for value in reading.measured[:3]):
        return tuple(readings), ""
    # The unit of a heading whose column holds no value says nothing of the
    # readings, as for the corrected pressures.
    stated = {
        test.units[heading].lower()
        for heading in READINGS
        if any(row[heading] for row in test.rows)
    }
    if stated == {"kpa"}:
        return tuple(readings), ""
    if stated != {"bar"}:
        units = " and ".join(sorted(headed(unit) for unit in stated))
        return _scaled(readings, None), (
            f"the readings are headed {units}: A, B and C not stored"
        )
    # The calibration may be in either unit, whatever the readings are in.
    holding, checked = setup.units_that_hold(
        readings,
        calibration_b,
        setup.KPA_OF.values(),
        lambda factor, b: [
            (_scaled(readings, factor), setup.scaled(b, of_the_calibration))
            for of_the_calibration in setup.KPA_OF.values()
        ],
    )
    if len(holding) != 1:
        told = NOT_BORNE_OUT if checked else CANNOT_BE_CHECKED
        return _scaled(readings, None), told
    (factor,) = holding
    if factor == 1.0:
        return tuple(readings), HOLD_AS_KPA
    return _scaled(readings, factor), CONVERTED_FROM_BAR


def _p1_above_b(
    as_headed: Sequence[Reading], in_kpa: Sequence[Reading], unit_of_b: str
) -> bool:
    """Say whether p1 stands above B in every reading of a test, B in kPa.

    Parameters
    ----------
    as_headed : Sequence[Reading]
        The readings as the file holds them.
    in_kpa : Sequence[Reading]
        The same readings once their unit is settled (see :func:`_in_kpa`):
        A, B and C in kPa, or left empty where their unit is not borne out.
    unit_of_b : str
        The unit the file states for B.

    Returns
    -------
    bool
        Whether a reading has both B and p1 and p1 is above B in every
        reading that has both (one is enough: it cannot be): B as settled,
        or, where it was left empty,
        as headed in the unit its heading states (kPa, or bar of 100 kPa);
        a B of another unit is not compared.
    """
    of_the_heading = setup.KPA_OF.get(unit_of_b.strip().lower())
    pairs = []
    for headed_reading, settled_reading in zip(as_headed, in_kpa, strict=True):
        b, p1 = settled_reading.measured[1], settled_reading.measured[4]
        if b is None and of_the_heading is not None:
            written = headed_reading.measured[1]
            b = None if written is None else written * of_the_heading
        if b is not None and p1 is not None:
            pairs.append((b, p1))
    return bool(pairs) and all(p1 > b for b, p1 in pairs)


def judged(test: AgsTest) -> Judged:
    """Judge one test of an AGS file as the table of a workbook is judged.

    Parameters
    ----------
    test : AgsTest
        A test of an AGS file.

    Returns
    -------
    Judged
        The test with its readings in kPa. It is refused where its depths
        are not in metres (the heading ``Depth`` of the source's export
        states no unit and is in metres) or its corrected pressures are not
        headed kPa, where it has no row with a reading or a pressure (a
        test of shear wave velocities alone), and where one of its depths
        is less than the one before. A 0 that stands for a reading that was
        not taken is left empty, as in a workbook. Readings and corrected
        pressures that stand under each other's headings are looked for
        first, in the values as the file holds them, and stored under what
        they are, as in a workbook; the test is refused for its units where
        the headings of the readings, under which its corrected pressures
        then stand, are not of kPa. Otherwise the readings are put in kPa,
        and then looked at so. What the file reports
        beside a reading is taken where its heading states the unit of its
        column.
    """
    units = test.units
    velocities = sum(number_of(row.get(VELOCITY)) is not None for row in test.rows)

    def refused(told: str) -> Judged:
        """Refuse the test for its units.

        Parameters
        ----------
        told : str
            Which unit is not a listed one.

        Returns
        -------
        Judged
            The refusal.
        """
        table = Table(
            test.location, test.test, (), refusal=UNITS_NOT_KNOWN, notes=(told,)
        )
        return Judged(table, (), velocities)

    if not depths_in_metres(test):
        return refused(
            f"units: the depths are headed {headed(units.get(test.depth_heading, ''))}"
        )
    for heading in PRESSURES:
        if units[heading].lower() != "kpa" and any(row[heading] for row in test.rows):
            return refused(
                f"units: the corrected pressures are headed {headed(units[heading])}"
            )

    not_taken = [
        heading
        for heading, (_, unit) in REPORTED.items()
        if heading in units
        and units[heading].lower() != unit.lower()
        and any(row.get(heading) for row in test.rows)
    ]
    remarked = [
        f"{heading} is headed {headed(units[heading])}: not taken"
        for heading in not_taken
    ]
    rows = Rows()
    without_a_depth = 0
    for row in test.rows:
        depth = number_of(row[test.depth_heading])
        if depth is None:
            without_a_depth += 1
            continue
        measured = (row[heading] for heading in (*READINGS, *PRESSURES))
        rows.take(
            depth,
            dict(zip(MEASURED_COLUMNS, measured, strict=True)),
            _reported(row, units, not_taken),
        )
    if without_a_depth:
        remarked.append(f"{counted(without_a_depth, 'row')} without a depth left out")

    calibration_b = number_of(test.setup.get(CALIBRATION_B))
    stated = sorted({units.get(CALIBRATION_A, ""), units.get(CALIBRATION_B, "")})
    table = rows.table(
        test.location,
        test.test,
        number_of(test.setup.get(CALIBRATION_A)),
        calibration_b,
        stated[0] if len(stated) == 1 else " and ".join(map(headed, stated)),
        remarked,
    )
    if table.refusal:
        return Judged(table, (), velocities)
    # Readings and corrected pressures under each other's headings are looked
    # for first, in the values as the file holds them: the check of the
    # readings' unit by the calibration cannot hold for values that stand in
    # each other's place, and would leave the readings empty.
    as_they_stand = under_what_they_are(table)
    if UNDER_EACH_OTHERS_HEADINGS in as_they_stand.notes:
        headed_otherwise = sorted(
            {
                headed(units[heading])
                for heading in READINGS
                if units[heading].lower() != "kpa"
                and any(row[heading] for row in test.rows)
            }
        )
        if headed_otherwise:
            return refused(
                "units: the corrected pressures, under the headings of the "
                f"readings, are headed {' and '.join(headed_otherwise)}"
            )
        settled = as_they_stand
    else:
        readings, told = _in_kpa(test, table.readings, calibration_b)
        settled = under_what_they_are(
            dataclasses.replace(
                table,
                readings=readings,
                notes=(*table.notes, *([told] if told else [])),
            )
        )
        if (
            not settled.refusal
            and UNDER_EACH_OTHERS_HEADINGS not in settled.notes
            and _p1_above_b(table.readings, readings, units[READINGS[1]])
        ):
            # p1 is B less the corrections of the membrane: above B in every
            # reading, the values contradict their headings in a way no
            # exchange that the values bear out explains.
            return Judged(
                dataclasses.replace(
                    table,
                    readings=(),
                    refusal=HEADINGS_CONTRADICTED,
                    notes=(*settled.notes, P1_ABOVE_B),
                ),
                (),
                velocities,
            )
    if settled.refusal:
        return Judged(settled, (), velocities)
    readings = tuple(
        reading
        for reading in settled.readings
        if any(value is not None for value in reading.measured)
    )
    notes = settled.notes
    if not readings:
        return Judged(
            dataclasses.replace(
                table, readings=(), refusal=UNITS_NOT_KNOWN, notes=notes
            ),
            (),
            velocities,
        )
    # Counted against the readings as they were settled: a reading that the
    # exchange left with no value is counted there, for that reason.
    left_out = len(settled.readings) - len(readings)
    if left_out:
        notes = (
            *notes,
            f"{counted(left_out, 'reading')} with A, B or C alone left out",
        )
    return Judged(
        dataclasses.replace(table, readings=readings, notes=notes),
        _findings(test),
        velocities,
    )
