"""Reading the values that stand beside a dilatometer test in its workbook."""

import pytest

from geotech_extract.cpt import supplemental
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import Finding
from geotech_extract.dilatometer import layouts, setup
from tests.dilatometer import synthetic


def information_of(grid: list[list[object]]) -> setup.Details:
    """Read a sheet that is an information sheet."""
    details = setup.read_information(grid)
    assert details is not None
    return details


def setup_of(grid: list[list[object]]) -> tuple[setup.Details, ...]:
    """Read a sheet that is a setup sheet."""
    tests = setup.read_setup(grid)
    assert tests is not None
    return tests


def level_of(
    grid_of: synthetic.GridOf, level: object, origin: object
) -> Finding | None:
    """Give what a setup sheet says of the water of its one test."""
    rows = synthetic.newer_setup((None, level, origin, 15, 40, "SDMT-01", 1))
    (details,) = setup_of(grid_of(rows))
    return details.findings[0] if details.findings else None


def test_the_information_sheet_gives_the_predrill_the_assumed_level_and_the_comment(
    grid_of: synthetic.GridOf,
) -> None:
    details = information_of(grid_of(synthetic.information("SDMT-01")))

    assert (details.test_name, details.push) == ("SDMT-01", "")
    assert details.findings == (
        Finding(labels.PREDRILL_DEPTH, 0.0, labels.STATED, "Pre-Drill:", "0", 14, 0),
        Finding(
            labels.GROUNDWATER_LEVEL, 1.5, labels.ASSUMED, "Assumed GWL:", "1.5", 15, 0
        ),
    )
    assert details.comment == "Natural Soil"
    assert (details.calibration_a, details.calibration_b) == (None, None)


def test_an_assumed_level_of_0_is_no_level(grid_of: synthetic.GridOf) -> None:
    details = information_of(grid_of(synthetic.information(level=0)))

    assert details.findings[1] == Finding(
        labels.GROUNDWATER_LEVEL,
        None,
        labels.NOT_GIVEN,
        "Assumed GWL:",
        "0",
        15,
        0,
        supplemental.ZERO_NOT_MEASURED,
    )


def test_a_depth_in_a_unit_that_is_not_the_sheets_is_refused(
    grid_of: synthetic.GridOf,
) -> None:
    details = information_of(grid_of(synthetic.information(unit="ft")))

    assert [(finding.value, finding.kind) for finding in details.findings] == [
        (None, labels.REFUSED),
        (None, labels.REFUSED),
    ]
    assert all("ft" in finding.note for finding in details.findings)


def test_what_an_information_sheet_leaves_empty_is_not_found(
    grid_of: synthetic.GridOf,
) -> None:
    rows = synthetic.information(predrill=None, level=None, comment=None)

    details = information_of(grid_of(rows))

    assert details.findings == ()
    assert details.comment is None


@pytest.mark.parametrize(
    "rows",
    [
        synthetic.newer_information(),
        synthetic.newer_setup((0, 3, "Assumed", 15, 40, "SDMT-01", 1)),
        synthetic.two_block(),
        (),
    ],
)
def test_a_sheet_that_is_not_the_information_sheet_is_not_read_as_one(
    grid_of: synthetic.GridOf, rows: synthetic.Rows
) -> None:
    assert setup.read_information(grid_of(rows) if rows else []) is None


def test_the_setup_sheet_gives_each_test_its_values(grid_of: synthetic.GridOf) -> None:
    rows = synthetic.newer_setup(
        (1.5, 3, "Assumed", 15, 40, "SDMT-01", 1),
        (None, 1.6, "Measured after testing", None, None, "SDMT-01", "2"),
    )

    first, second = setup_of(grid_of(rows))

    assert (first.test_name, first.push) == ("SDMT-01", "1")
    assert first.findings == (
        Finding(labels.PREDRILL_DEPTH, 1.5, labels.STATED, "Predrill (m)", "1.5", 0, 0),
        Finding(
            labels.GROUNDWATER_LEVEL,
            3.0,
            labels.ASSUMED,
            "Water Level (m)",
            "3",
            0,
            1,
            "origin: Assumed",
        ),
    )
    assert (first.calibration_a, first.calibration_b, first.calibration_unit) == (
        15.0,
        40.0,
        "kPa",
    )
    assert (second.test_name, second.push) == ("SDMT-01", "2")
    assert second.findings == (
        Finding(
            labels.GROUNDWATER_LEVEL,
            1.6,
            labels.MEASURED,
            "Water Level (m)",
            "1.6",
            0,
            1,
            "origin: Measured after testing",
        ),
    )
    assert (second.calibration_a, second.calibration_b) == (None, None)


@pytest.mark.parametrize(
    ("level", "origin", "quantity", "value", "kind", "note"),
    [
        (
            2,
            "Assumed",
            labels.GROUNDWATER_LEVEL,
            2.0,
            labels.ASSUMED,
            "origin: Assumed",
        ),
        (
            2,
            "Estimated",
            labels.GROUNDWATER_LEVEL,
            2.0,
            labels.ESTIMATED,
            "origin: Estimated",
        ),
        (
            1.2,
            "Measured",
            labels.GROUNDWATER_LEVEL,
            1.2,
            labels.MEASURED,
            "origin: Measured",
        ),
        # A level of 0 is one only where the sheet says it was measured.
        (
            0,
            "Measured after testing",
            labels.GROUNDWATER_LEVEL,
            0.0,
            labels.MEASURED,
            "origin: Measured after testing",
        ),
        (
            0,
            "Assumed",
            labels.GROUNDWATER_LEVEL,
            None,
            labels.NOT_GIVEN,
            supplemental.ZERO_OF_A_PROGRAM,
        ),
        # The depth beside a hole that collapsed is that of the collapse.
        (
            0.3,
            "Hole collapse",
            labels.COLLAPSE_DEPTH,
            0.3,
            labels.STATED,
            "origin: Hole collapse",
        ),
        # A 0 there is what the field holds where no depth was got.
        (
            0,
            "Hole collapse",
            labels.GROUNDWATER_LEVEL,
            None,
            labels.NOT_GIVEN,
            supplemental.COLLAPSED,
        ),
        (
            None,
            "Unknown",
            labels.GROUNDWATER_LEVEL,
            None,
            labels.NOT_GIVEN,
            supplemental.ORIGIN_UNKNOWN,
        ),
        (
            4.5,
            "Unknown",
            labels.GROUNDWATER_LEVEL,
            None,
            labels.NOT_GIVEN,
            supplemental.ORIGIN_UNKNOWN,
        ),
        (2, None, labels.GROUNDWATER_LEVEL, 2.0, labels.STATED, ""),
        (
            2,
            "Told by the neighbour",
            labels.GROUNDWATER_LEVEL,
            None,
            labels.REFUSED,
            f"{supplemental.ORIGIN_NOT_UNDERSTOOD}: Told by the neighbour",
        ),
    ],
)
def test_what_the_origin_of_a_level_makes_of_it(
    grid_of: synthetic.GridOf,
    level: float | None,
    origin: str | None,
    quantity: str,
    value: float | None,
    kind: str,
    note: str,
) -> None:
    finding = level_of(grid_of, level, origin)

    assert finding is not None
    assert (finding.quantity, finding.value, finding.kind, finding.note) == (
        quantity,
        value,
        kind,
        note,
    )
    assert finding.label == "Water Level (m)"


def test_a_setup_without_a_level_finds_none(grid_of: synthetic.GridOf) -> None:
    assert level_of(grid_of, None, "Assumed") is None
    assert level_of(grid_of, None, None) is None


def test_a_negative_predrill_is_refused(grid_of: synthetic.GridOf) -> None:
    rows = synthetic.newer_setup((-2, None, None, 15, 40, "SDMT-01", 1))

    (details,) = setup_of(grid_of(rows))

    assert details.findings == (
        Finding(
            labels.PREDRILL_DEPTH,
            None,
            labels.REFUSED,
            "Predrill (m)",
            "-2",
            0,
            0,
            supplemental.NEGATIVE_DEPTH,
        ),
    )


def test_a_setup_sheet_whose_names_are_not_the_listed_ones_is_not_read(
    grid_of: synthetic.GridOf,
) -> None:
    rows = [
        list(row) for row in synthetic.newer_setup((0, 3, "Assumed", 15, 40, "T", 1))
    ]
    rows[0][1], rows[0][2] = rows[0][2], rows[0][1]

    assert setup.read_setup(grid_of(rows)) is None
    assert setup.looks_like_a_setup(grid_of(rows))
    assert not setup.looks_like_a_setup(grid_of(synthetic.newer_information()))


def test_no_personal_field_is_read(grid_of: synthetic.GridOf) -> None:
    told = repr(setup.read_information(grid_of(synthetic.information())))

    assert "Natural Soil" in told
    assert not [person for person in synthetic.PEOPLE if person in told]
    # The information sheet of the newer template holds nothing that is read.
    newer = grid_of(synthetic.newer_information())
    assert setup.read_information(newer) is None
    assert setup.read_setup(newer) is None
    assert layouts.read_sheet(newer) == layouts.Sheet()


READINGS = tuple(
    layouts.Reading(depth, (a, b, c, p0, p1, p2), ())
    for depth, a, b, c, p0, p1, p2 in synthetic.READINGS
)


def test_calibrations_that_give_p1_from_b_are_kept() -> None:
    assert setup.calibrations_borne_out(15.0, 40.0, "kPa", READINGS) == (15.0, 40.0, "")


def test_calibrations_headed_kpa_that_hold_as_bar_are_converted() -> None:
    assert setup.calibrations_borne_out(0.15, 0.4, "kPa", READINGS) == (
        15.0,
        40.0,
        setup.HOLD_AS_BAR,
    )


def test_calibrations_headed_bar_are_converted() -> None:
    assert setup.calibrations_borne_out(0.15, 0.4, "bar", READINGS) == (
        15.0,
        40.0,
        setup.CONVERTED_FROM_BAR,
    )


def test_calibrations_headed_bar_that_hold_as_kpa_are_kept() -> None:
    assert setup.calibrations_borne_out(15.0, 40.0, "bar", READINGS) == (
        15.0,
        40.0,
        setup.HOLD_AS_KPA,
    )


def test_calibrations_that_do_not_give_p1_from_b_are_not_stored() -> None:
    assert setup.calibrations_borne_out(15.0, 55.0, "kPa", READINGS) == (
        None,
        None,
        setup.NOT_BORNE_OUT,
    )


def test_calibrations_that_cannot_be_checked_are_not_stored() -> None:
    without_b = tuple(
        layouts.Reading(reading.depth_m, (None, None, None, 100.0, 200.0, None), ())
        for reading in READINGS
    )

    assert setup.calibrations_borne_out(15.0, 40.0, "kPa", without_b) == (
        None,
        None,
        setup.CANNOT_BE_CHECKED,
    )
    # A calibration of 0 holds in either unit, which leaves the other's open.
    same = tuple(
        layouts.Reading(reading.depth_m, (100.0, 300.0, None, 110.0, 300.0, None), ())
        for reading in READINGS
    )
    assert setup.calibrations_borne_out(0.15, 0.0, "kPa", same) == (
        None,
        None,
        setup.CANNOT_BE_CHECKED,
    )


def test_a_test_without_stated_calibrations_has_none() -> None:
    assert setup.calibrations_borne_out(None, None, "", READINGS) == (None, None, "")


def test_calibrations_with_no_stated_unit_are_judged_by_the_readings() -> None:
    assert setup.calibrations_borne_out(15.0, 40.0, "", READINGS) == (
        15.0,
        40.0,
        setup.NO_UNIT_HOLD_AS_KPA,
    )
    assert setup.calibrations_borne_out(0.15, 0.4, "", READINGS) == (
        15.0,
        40.0,
        setup.NO_UNIT_HOLD_AS_BAR,
    )
    assert setup.calibrations_borne_out(15.0, 55.0, "", READINGS) == (
        None,
        None,
        setup.NOT_BORNE_OUT,
    )


def test_calibrations_in_a_unit_that_is_not_known_are_not_stored() -> None:
    assert setup.calibrations_borne_out(15.0, 40.0, "psi", READINGS) == (
        None,
        None,
        "the calibrations are headed psi: not stored",
    )


def test_the_readings_that_do_not_follow_from_one_another_are_counted() -> None:
    readings = (
        # B not above A; p1 not above p0.
        layouts.Reading(0.2, (300.0, 290.0, None, 320.0, 250.0, None), ()),
        # p0 is not what A, B and the calibrations give (107.75).
        layouts.Reading(0.4, (100.0, 300.0, None, 140.0, 260.0, None), ()),
        READINGS[2],
    )

    assert setup.remarks(readings, 15.0, 40.0) == (
        "B not above A in 1 reading",
        "p1 not above p0 in 1 reading",
        (
            "p0 or p1 does not follow from A, B and the calibrations within 1 kPa "
            "in 2 readings"
        ),
    )
    assert setup.remarks(READINGS, 15.0, 40.0) == ()
    # Without calibrations only the readings are compared with one another.
    assert setup.remarks(readings, None, None) == (
        "B not above A in 1 reading",
        "p1 not above p0 in 1 reading",
    )


def test_a_p1_above_its_b_reading_is_counted() -> None:
    readings = (
        # p1 above B, which the membrane does not do.
        layouts.Reading(0.2, (100.0, 300.0, None, 107.75, 310.0, None), ()),
        READINGS[1],
        READINGS[2],
    )

    assert setup.remarks(readings, None, None) == ("p1 above B in 1 reading",)


def _held(readings: list[layouts.Reading], calibration_b: float | None) -> tuple:
    """Try the calibration as written in kPa and in bar, as a workbook does."""
    return setup.units_that_hold(
        readings,
        calibration_b,
        (1.0, 100.0),
        lambda factor, b: [(readings, setup.scaled(b, factor))],
    )


def test_the_units_that_hold_are_those_in_which_p1_is_b_less_the_calibration() -> None:
    # B 300 and p1 260: a ΔB of 40 kPa, or of 0.40 bar.
    readings = [layouts.Reading(0.2, (100.0, 300.0, None, 107.75, 260.0, None), ())]

    assert _held(readings, 40.0) == ([1.0], False)
    assert _held(readings, 0.40) == ([100.0], False)
    # Neither unit holds, and the readings could tell.
    assert _held(readings, 7.0) == ([], True)


def test_whether_a_unit_holds_cannot_be_told_without_both_b_and_p1() -> None:
    without_p1 = [layouts.Reading(0.2, (100.0, 300.0, None, 107.75, None, None), ())]
    readings = [layouts.Reading(0.2, (100.0, 300.0, None, 107.75, 260.0, None), ())]

    assert _held(without_p1, 40.0) == ([], False)
    assert _held(readings, None) == ([], False)


@pytest.mark.parametrize(("unit", "named"), [("ft", "ft"), ("", "none")])
def test_a_depth_of_an_unknown_unit_is_refused_with_the_unit_named(
    unit: str, named: str
) -> None:
    depth = Finding("predrill_depth", 1.5, labels.STATED, "Pre-Drill:", "1.5", 3, 0)

    refused = setup.refused_for_its_unit(depth, unit)

    assert refused == Finding(
        "predrill_depth",
        None,
        labels.REFUSED,
        "Pre-Drill:",
        "1.5",
        3,
        0,
        f"its unit is not known: {named}",
    )
