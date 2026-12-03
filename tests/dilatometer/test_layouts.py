"""Reading the dilatometer table of a sheet in each of its layouts."""

from collections.abc import Sequence

import pytest

from geotech_extract.dilatometer import layouts
from tests.dilatometer import synthetic


def measured(test: layouts.Table) -> list[tuple[float | None, ...]]:
    return [(reading.depth_m, *reading.measured) for reading in test.readings]


def reported(reading: layouts.Reading) -> dict[str, object]:
    return dict(zip(layouts.REPORTED_COLUMNS, reading.reported, strict=True))


def swapped(row: Sequence[object], one: int, other: int) -> list[object]:
    cells = list(row)
    cells[one], cells[other] = cells[other], cells[one]
    return cells


def test_the_two_block_layout_is_read(grid_of: synthetic.GridOf) -> None:
    sheet = layouts.read_sheet(grid_of(synthetic.two_block("SDMT-01")))

    assert sheet.layout == layouts.TWO_BLOCK
    assert sheet.refusal == ""
    (test,) = sheet.tests
    assert (test.test_name, test.push, test.refusal) == ("SDMT-01", "", "")
    # The depths are those of the dilatometer block, not of the velocities.
    assert measured(test) == [
        (0.2, 100.0, 300.0, None, 107.75, 260.0, None),
        (0.4, 150.0, 400.0, 20.0, 155.25, 360.0, 35.0),
        (0.6, 200.0, 520.0, None, 201.75, 480.0, None),
    ]
    assert (test.calibration_a, test.calibration_b) == (None, None)


def test_what_the_file_reports_beside_a_reading_is_kept_as_written(
    grid_of: synthetic.GridOf,
) -> None:
    (test,) = layouts.read_sheet(grid_of(synthetic.two_block())).tests

    assert reported(test.readings[0]) == {
        "unit_weight_kn_per_m3": 17.5,
        "total_vertical_stress_kpa": None,
        "effective_vertical_stress_kpa": 12,
        "pore_pressure_kpa": 0,
        "material_index_id": 1.8,
        "horizontal_stress_index_kd": ">99.9",
        "dilatometer_modulus_ed": 6.9,
        "dilatometer_modulus_ed_unit": "MPa",
        "pore_pressure_index_ud": None,
        "k0": 0.9,
        "ocr": "<0.8",
        "constrained_modulus_m_mpa": 14.5,
        "undrained_shear_strength_cu_kpa": 22,
        "friction_angle_deg": None,
        "horizontal_effective_stress_kpa": None,
        "total_horizontal_stress_kpa": None,
        "soil_description": "SILT",
    }


def test_the_dilatometer_block_alone_is_read(grid_of: synthetic.GridOf) -> None:
    sheet = layouts.read_sheet(grid_of(synthetic.two_block("DMT-01", velocity=False)))

    assert sheet.layout == layouts.TWO_BLOCK
    (test,) = sheet.tests
    assert test.test_name == "DMT-01"
    assert measured(test)[1] == (0.4, 150.0, 400.0, 20.0, 155.25, 360.0, 35.0)


def test_a_table_without_the_readings_gives_the_corrected_pressures(
    grid_of: synthetic.GridOf,
) -> None:
    sheet = layouts.read_sheet(grid_of(synthetic.short_two_block("SDMT1")))

    assert sheet.layout == layouts.TWO_BLOCK
    (test,) = sheet.tests
    assert measured(test) == [
        (0.2, None, None, None, 107.75, 260.0, None),
        (0.4, None, None, None, 155.25, 360.0, None),
        (0.6, None, None, None, 201.75, 480.0, None),
    ]
    assert reported(test.readings[0])["pore_pressure_index_ud"] is None
    assert reported(test.readings[0])["k0"] == 0.9


def test_the_newer_template_is_read_test_by_test(grid_of: synthetic.GridOf) -> None:
    rows = synthetic.newer_data((("SDMT-04", 1), ("SDMT-04", "2")))

    sheet = layouts.read_sheet(grid_of(rows))

    assert sheet.layout == layouts.NEWER_TEMPLATE
    first, second = sheet.tests
    # A push is the same text whether the workbook holds a number or text.
    assert (first.test_name, first.push) == ("SDMT-04", "1")
    assert (second.test_name, second.push) == ("SDMT-04", "2")
    assert measured(first) == measured(second)
    assert measured(first)[0] == (0.2, 100.0, 300.0, None, 107.75, 260.0, None)
    told = reported(first.readings[0])
    assert told["dilatometer_modulus_ed"] == 6.9
    # The template gives the dilatometer modulus no unit.
    assert told["dilatometer_modulus_ed_unit"] is None
    assert told["horizontal_stress_index_kd"] == 20.5
    assert told["soil_description"] == "SILT"


def test_rows_without_a_depth_under_a_table_are_not_readings(
    grid_of: synthetic.GridOf,
) -> None:
    rows = [*synthetic.newer_data(), (), (*[None] * 14, "1.6-2.6", 29.8)]

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert len(test.readings) == 3


def test_the_software_output_is_read_with_its_calibrations(
    grid_of: synthetic.GridOf,
) -> None:
    sheet = layouts.read_sheet(grid_of(synthetic.software_output("DMT-01")))

    assert sheet.layout == layouts.SOFTWARE_OUTPUT
    (test,) = sheet.tests
    assert (test.test_name, test.push) == ("DMT-01", "")
    assert measured(test)[1] == (0.4, 150.0, 400.0, 20.0, 155.25, 360.0, 35.0)
    assert (test.calibration_a, test.calibration_b, test.calibration_unit) == (
        15.0,
        40.0,
        "kPa",
    )
    told = reported(test.readings[0])
    assert told["horizontal_effective_stress_kpa"] == 10.8
    assert told["horizontal_stress_index_kd"] == 20.5
    assert told["dilatometer_modulus_ed_unit"] == "MPa"


def test_calibrations_that_change_through_a_test_are_not_its_calibrations(
    grid_of: synthetic.GridOf,
) -> None:
    rows = synthetic.software_output(calibrations=((15, 40), (15, 40), (16, 40)))

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert (test.calibration_a, test.calibration_b) == (None, None)
    assert any("calibration" in note for note in test.notes)


@pytest.mark.parametrize("change", ["moved", "added", "missing"])
def test_a_header_that_is_not_listed_is_refused(
    grid_of: synthetic.GridOf, change: str
) -> None:
    rows = [list(row) for row in synthetic.two_block()]
    if change == "moved":
        # B before A.
        rows[4] = swapped(rows[4], 6, 7)
    elif change == "added":
        rows[4] = [*rows[4], "CRR"]
    else:
        del rows[4][8]

    sheet = layouts.read_sheet(grid_of(rows))

    assert sheet.layout == ""
    assert sheet.tests == ()
    assert sheet.refusal == layouts.HEADER_NOT_KNOWN
    # The report says what the header is.
    assert any("Kd" in note for note in sheet.notes)


def test_units_that_are_not_the_layouts_are_refused(grid_of: synthetic.GridOf) -> None:
    rows = [list(row) for row in synthetic.two_block()]
    rows[5][6] = "(bar)"

    sheet = layouts.read_sheet(grid_of(rows))

    assert sheet.tests == ()
    assert sheet.refusal == layouts.UNITS_NOT_KNOWN
    assert any("(bar)" in note for note in sheet.notes)


def test_the_row_of_units_that_is_one_column_short_is_known(
    grid_of: synthetic.GridOf,
) -> None:
    rows = synthetic.two_block(units=synthetic.SHIFTED_UNITS)

    sheet = layouts.read_sheet(grid_of(rows))

    assert sheet.refusal == ""
    assert len(sheet.tests[0].readings) == 3
    assert any("units" in note for note in sheet.notes)


def test_text_in_a_measured_cell_is_left_empty_and_counted(
    grid_of: synthetic.GridOf,
) -> None:
    readings = (
        (0.2, "<0.8", 300, "-", 107.75, 260, None),
        # The reader of workbooks gives "n/a" as an empty cell.
        (0.4, 150, "void", "n/a", 155.25, 360, 35),
        (0.6, "200", 520, None, 201.75, 480, None),
    )

    (test,) = layouts.read_sheet(grid_of(synthetic.two_block(readings=readings))).tests

    assert measured(test) == [
        (0.2, None, 300.0, None, 107.75, 260.0, None),
        (0.4, 150.0, None, None, 155.25, 360.0, 35.0),
        # A number that is written as text is a number.
        (0.6, 200.0, 520.0, None, 201.75, 480.0, None),
    ]
    assert "text in 3 measured cells" in test.notes


def test_a_reading_without_a_pressure_is_left_out(grid_of: synthetic.GridOf) -> None:
    readings = (
        synthetic.READINGS[0],
        (0.4, None, None, None, None, None, None),
        synthetic.READINGS[2],
    )

    (test,) = layouts.read_sheet(grid_of(synthetic.two_block(readings=readings))).tests

    assert [reading.depth_m for reading in test.readings] == [0.2, 0.6]
    assert "1 row with a depth and no pressure left out" in test.notes


def test_a_zero_that_stands_for_a_reading_not_taken_is_left_empty(
    grid_of: synthetic.GridOf,
) -> None:
    readings = (
        # C and p2 of 0: the closing pressure was not read.
        (0.2, 100, 300, 0, 107.75, 260, 0),
        # B and p1 of 0: the membrane was not expanded.
        (0.4, 150, 0, 0, 155.25, 0, 0),
        # A p1 of 0 beside a B reading: the software did not correct it.
        (0.6, 200, 215, 37, 201.75, 0, 50),
        # A corrected pressure that comes to 0 is a value.
        (0.8, 210, 530, -15, 211.5, 490, 0),
    )

    (test,) = layouts.read_sheet(grid_of(synthetic.two_block(readings=readings))).tests

    assert measured(test) == [
        (0.2, 100.0, 300.0, None, 107.75, 260.0, None),
        (0.4, 150.0, None, None, 155.25, None, None),
        (0.6, 200.0, 215.0, 37.0, 201.75, None, 50.0),
        (0.8, 210.0, 530.0, -15.0, 211.5, 490.0, 0.0),
    ]
    assert "C and p2 of 0 in 2 readings: not taken" in test.notes
    assert "B and p1 of 0 in 1 reading: not taken" in test.notes
    assert "p1 of 0 in 1 reading: left empty" in test.notes


def test_a_p1_of_0_in_a_table_without_the_readings_is_left_empty(
    grid_of: synthetic.GridOf,
) -> None:
    # The short table has no B reading beside the p1 that the software did
    # not work out.
    rows = [list(row) for row in synthetic.short_two_block()]
    rows[8][7] = 0

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert measured(test) == [
        (0.2, None, None, None, 107.75, 260.0, None),
        (0.4, None, None, None, 155.25, None, None),
        (0.6, None, None, None, 201.75, 480.0, None),
    ]
    assert "p1 of 0 in 1 reading: left empty" in test.notes


# A fourth made-up reading, with the calibrations of the others.
FOUR_READINGS = (*synthetic.READINGS, (0.8, 250, 600, None, 250.25, 560, None))


@pytest.mark.parametrize("layout", [layouts.NEWER_TEMPLATE, layouts.TWO_BLOCK])
def test_readings_and_pressures_under_each_other_s_headings_are_stored_as_what_they_are(
    grid_of: synthetic.GridOf, layout: str
) -> None:
    # As headed, p1 is above B in every reading, which cannot be: the
    # corrected pressure is the reading less the stiffness of the membrane.
    readings = synthetic.under_each_other_s_headings(synthetic.READINGS)
    rows = (
        synthetic.newer_data(readings=readings)
        if layout == layouts.NEWER_TEMPLATE
        else synthetic.two_block(readings=readings)
    )

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert test.refusal == ""
    assert measured(test) == [
        (0.2, 100.0, 300.0, None, 107.75, 260.0, None),
        (0.4, 150.0, 400.0, 20.0, 155.25, 360.0, 35.0),
        (0.6, 200.0, 520.0, None, 201.75, 480.0, None),
    ]
    assert layouts.UNDER_EACH_OTHERS_HEADINGS in test.notes


def test_a_placeholder_of_a_test_stored_the_other_way_round_is_left_empty(
    grid_of: synthetic.GridOf,
) -> None:
    readings = [list(row) for row in FOUR_READINGS]
    # The software did not work out the p1 of the second reading.
    readings[1][5] = 0
    rows = synthetic.newer_data(
        readings=synthetic.under_each_other_s_headings(readings)
    )

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert test.refusal == ""
    assert measured(test)[1] == (0.4, 150.0, 400.0, 20.0, 155.25, None, 35.0)
    assert layouts.UNDER_EACH_OTHERS_HEADINGS in test.notes
    assert "p1 of 0 in 1 reading: left empty" in test.notes


def test_headings_that_the_values_contradict_either_way_refuse_the_test(
    grid_of: synthetic.GridOf,
) -> None:
    # p1 above B in every reading, and the other way round B less p1 is not
    # one stiffness of a membrane through the test.
    readings = (
        (0.2, 100, 300, None, 107.75, 310, None),
        (0.4, 150, 400, None, 155.25, 450, None),
        (0.6, 200, 520, None, 201.75, 700, None),
    )

    (test,) = layouts.read_sheet(grid_of(synthetic.newer_data(readings=readings))).tests

    assert test.refusal == layouts.HEADINGS_CONTRADICTED
    assert len(test.readings) == 3


def test_a_p0_that_does_not_follow_the_other_way_round_refuses_the_test(
    grid_of: synthetic.GridOf,
) -> None:
    readings = [
        list(row) for row in synthetic.under_each_other_s_headings(FOUR_READINGS)
    ]
    # What stands for the A reading of the third reading is 30 kPa out.
    readings[2][4] = 230

    (test,) = layouts.read_sheet(grid_of(synthetic.newer_data(readings=readings))).tests

    assert test.refusal == layouts.HEADINGS_CONTRADICTED


def test_c_and_p2_that_cannot_be_told_apart_the_other_way_round_are_left_empty(
    grid_of: synthetic.GridOf,
) -> None:
    readings = [
        list(row) for row in synthetic.under_each_other_s_headings(FOUR_READINGS)
    ]
    # C and p2 of the second reading stand under their own headings: read
    # the other way round, p2 is below C, which the membrane does not do.
    readings[1][3], readings[1][6] = 20, 35

    (test,) = layouts.read_sheet(grid_of(synthetic.newer_data(readings=readings))).tests

    assert test.refusal == ""
    assert measured(test)[1] == (0.4, 150.0, 400.0, None, 155.25, 360.0, None)
    assert layouts.UNDER_EACH_OTHERS_HEADINGS in test.notes
    assert layouts.C_AND_P2_NOT_TOLD_APART in test.notes


@pytest.mark.parametrize("contradicted", [1, 2])
def test_p1_above_b_in_too_few_readings_leaves_the_test_as_headed(
    grid_of: synthetic.GridOf, contradicted: int
) -> None:
    # Two readings in all: too few to say that the headings are wrong. Or
    # four of which one has p1 above B: not every reading.
    readings = (
        synthetic.under_each_other_s_headings(synthetic.READINGS[:2])
        if contradicted == 2
        else (*FOUR_READINGS[:3], (0.8, 250, 600, None, 250.25, 610, None))
    )

    (test,) = layouts.read_sheet(grid_of(synthetic.newer_data(readings=readings))).tests

    assert test.refusal == ""
    assert layouts.UNDER_EACH_OTHERS_HEADINGS not in test.notes
    assert [reading[1:] for reading in measured(test)] == [
        tuple(layouts.number_of(cell) for cell in reading[1:]) for reading in readings
    ]


def test_a_row_that_names_the_corrected_pressures_and_is_not_listed_is_refused(
    grid_of: synthetic.GridOf,
) -> None:
    # A table of the readings and pressures without the indices of the test.
    rows = (
        ("SDMT-01",),
        ("Z", "A", "B", "C", "Po", "P1", "P2"),
        ("(m)", "(kPa)", "(kPa)", "(kPa)", "(kPa)", "(kPa)", "(kPa)"),
        *synthetic.READINGS,
    )

    sheet = layouts.read_sheet(grid_of(rows))

    assert sheet.tests == ()
    assert sheet.refusal == layouts.HEADER_NOT_KNOWN
    assert any("P1" in note for note in sheet.notes)


def _at_depths(depths: tuple[float, ...]) -> list[tuple[object, ...]]:
    return [
        (depth, *reading[1:])
        for depth, reading in zip(depths, synthetic.READINGS, strict=True)
    ]


def test_a_depth_less_than_the_one_before_refuses_the_test(
    grid_of: synthetic.GridOf,
) -> None:
    rows = synthetic.two_block(readings=_at_depths((0.2, 0.6, 0.4)))

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert test.refusal == layouts.DEPTH_LESS_THAN_THE_ONE_BEFORE
    assert "the depth 0.4 m follows 0.6 m" in test.notes


def test_two_readings_at_one_depth_are_both_kept_and_counted(
    grid_of: synthetic.GridOf,
) -> None:
    # A reading taken again at the depth of the one before, as an operator
    # does at the end of a test.
    rows = synthetic.two_block(readings=_at_depths((0.2, 0.4, 0.4)))

    (test,) = layouts.read_sheet(grid_of(rows)).tests

    assert test.refusal == ""
    assert [reading.depth_m for reading in test.readings] == [0.2, 0.4, 0.4]
    assert [reading.measured[0] for reading in test.readings] == [100, 150, 200]
    assert "1 reading at the depth of the one before" in test.notes


def test_a_table_without_a_reading_is_refused(grid_of: synthetic.GridOf) -> None:
    sheet = layouts.read_sheet(grid_of(synthetic.two_block(readings=())))

    (test,) = sheet.tests
    assert test.refusal == layouts.NO_READING


@pytest.mark.parametrize(
    "rows",
    [
        (("Depth (m)", "Vs (m/s)"), (1, 150), (1.5, 180)),
        synthetic.information(),
        synthetic.newer_setup((0, 3, "Assumed", 15, 40, "SDMT-01", 1)),
        (),
    ],
)
def test_a_sheet_without_a_dilatometer_table_has_no_layout(
    grid_of: synthetic.GridOf, rows: synthetic.Rows
) -> None:
    sheet = layouts.read_sheet(grid_of(rows) if rows else [])

    assert (sheet.layout, sheet.tests, sheet.refusal) == ("", (), "")


def test_a_cell_is_read_under_the_first_column_of_its_name() -> None:
    combination = layouts._Combination(
        "made up", ("depth_m", "", "a_kpa", "a_kpa"), {}, None
    )

    assert combination.cell([0.2, "x", 100, 200], "a_kpa") == 100
    # A row that ends before the column, and a column the layout has not.
    assert combination.cell([0.2, "x"], "a_kpa") is None
    assert combination.cell([0.2, "x", 100], "b_kpa") is None
