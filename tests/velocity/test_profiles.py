"""Finding the velocity columns of a sheet and telling measurements from estimates."""

from collections.abc import Iterable, Sequence

import pytest

from geotech_extract.parameters import VelocityParameters
from geotech_extract.velocity import profiles
from geotech_extract.velocity.profiles import (
    Reading,
    VelocityColumn,
    comment,
    velocity_columns,
)

PARAMETERS = VelocityParameters(
    min_reading_spacing_m=0.1,
    s_wave_bounds_m_per_s=(10.0, 5000.0),
    p_wave_bounds_m_per_s=(100.0, 10000.0),
)
NAN = float("nan")


def find(grid: Sequence[Sequence[object]]) -> list[VelocityColumn]:
    return velocity_columns(grid, PARAMETERS)


def point(depth: float, velocity: float) -> Reading:
    return Reading(None, None, depth, velocity, None, None)


def test_a_stacked_header_with_depth_intervals_gives_an_interval_profile() -> None:
    grid = [
        [NAN, NAN, "vs", "ρ", "G"],
        ["depth from", "depth to", "velocity", "density", "dyn shear mod"],
        ["[m] GL", "[m] GL", "[m/s]", "[t/m3]", "[MPa]"],
        [NAN, NAN, NAN, NAN, NAN],
        [0, 0.5, 57, 1.79, 5.8],
        [0.5, 1, 62, 1.79, 6.9],
        [1, 1.5, 83.5, 1.70, 8.1],
    ]

    (column,) = find(grid)

    assert column.header == "vs | velocity | [m/s]"
    assert column.wave_type == "S"
    assert column.depth_kind == "interval"
    assert column.depth_headers == ("depth from | [m] GL", "depth to | [m] GL")
    assert column.readings == (
        Reading(0.0, 0.5, None, 57.0, None, None),
        Reading(0.5, 1.0, None, 62.0, None, None),
        Reading(1.0, 1.5, None, 83.5, None, None),
    )
    assert column.values == 3
    assert column.out_of_bounds == 0
    assert column.median_spacing_m == 0.5
    assert column.rejection_reason is None
    assert column.accepted


def test_an_average_with_bounds_gives_one_profile_that_carries_them() -> None:
    header = [
        "Depth (m)",
        "Vs Average(m/s)",
        "Vs Lower Bound (m/s)",
        "Vs Upper Bound (m/s)",
        "Test Name",
        "Bulk Density (kg/m3)",
        "G0 Average (MPa)",
        "Push",
    ]
    grid = [
        header,
        [1, 192, 189, 193, "SCPT-01", 1906.7, 70.3, 1],
        [1.5, 203, 192, 211, "SCPT-01", 2059.1, 84.9, 1],
        [2, 220, 220, "n/a", "SCPT-01", 2078.7, 100.6, 1],
    ]

    (column,) = find(grid)

    assert column.header == "Vs Average(m/s)"
    assert column.depth_kind == "point"
    assert column.depth_headers == ("Depth (m)",)
    assert column.readings == (
        Reading(None, None, 1.0, 192.0, 189.0, 193.0),
        Reading(None, None, 1.5, 203.0, 192.0, 211.0),
        Reading(None, None, 2.0, 220.0, 220.0, None),
    )


def test_a_plain_depth_and_vs_table_gives_a_point_profile() -> None:
    grid = [
        [
            "Depth (m)",
            "Vs (m/s)",
            "Bulk Density (kg/m3)",
            "G0 (MPa)",
            "ITEM",
            "PointID",
        ],
        ["1", "406", "1936.7", "319.2", "1", "SCPT-03"],
        ["1.5", "249", "2037.4", "126.3", "1", "SCPT-03"],
    ]

    (column,) = find(grid)

    assert column.readings == (point(1.0, 406.0), point(1.5, 249.0))
    assert column.accepted


def test_a_header_under_a_title_with_z_for_depth_is_found() -> None:
    grid = [
        ["sCPT-1007", NAN, NAN, NAN, NAN, NAN],
        [NAN] * 6,
        ["Z", "Vs", "Repeatability", "Var Coefficient", "ρ", "G₀"],
        ["[m]", "[m/s]", NAN, "[%]", "[kg/m³]", "[MPa]"],
        [1.0, 1140, "good", 2.0, 1800, 2339],
        [1.5, 132, "good", 1.0, 1800, 31],
        [2.0, 151, "fair", 4.0, 1750, 40],
    ]

    (column,) = find(grid)

    assert column.header == "Vs | [m/s]"
    assert column.depth_headers == ("Z | [m]",)
    assert [reading.velocity_m_per_s for reading in column.readings] == [
        1140.0,
        132.0,
        151.0,
    ]


def test_shear_and_pressure_wave_columns_give_a_profile_each() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vp (m/s)"],
        [1, 150, 1480],
        [2, 180, NAN],
        [3, 210, 1620],
    ]

    shear, pressure = find(grid)

    assert (shear.wave_type, pressure.wave_type) == ("S", "P")
    assert shear.readings == (point(1.0, 150.0), point(2.0, 180.0), point(3.0, 210.0))
    assert pressure.readings == (point(1.0, 1480.0), point(3.0, 1620.0))
    assert pressure.values == 2
    assert pressure.accepted


@pytest.mark.parametrize(
    "header",
    [
        "Shear wave velocity (m/s)",
        "Shear_Wave_Velocity",
        "ShearWaveVelocity",
        "S-wave velocity [m/s]",
        "SWV",
        "SCPT_SWV",
        "V s (m/s)",
    ],
)
def test_the_ways_a_shear_wave_column_is_named(header: str) -> None:
    (column,) = find([["Depth", header], [1, 150], [2, 180]])

    assert column.wave_type == "S"


@pytest.mark.parametrize(
    "header",
    ["Vp", "P-wave velocity (m/s)", "Compression wave velocity", "PWV", "SCPT_PWV"],
)
def test_the_ways_a_pressure_wave_column_is_named(header: str) -> None:
    (column,) = find([["Depth", header], [1, 1500], [2, 1600]])

    assert column.wave_type == "P"


@pytest.mark.parametrize(
    "header",
    [
        "Velocity (mm/s)",
        "Velocity_mm_s",
        "Vs (cm/s)",
        "Vs30 (m/s)",
        "Vs Source Offset (m)",
        "Vs Source Type",
        "Undrained_Shear_Strength_1",
        "Small_Strain_Shear_Modulus_1",
        "Shear Left (v)",
        "Compression (v)",
        "G0 (MPa)",
        "Shear wave arrival time (ms)",
        "Vp/Vs ratio",
        "Velocity",
        "1000vs Silicon",
        "100Vp",
    ],
)
def test_a_column_that_is_not_a_wave_velocity_is_left_alone(header: str) -> None:
    assert find([["Depth (m)", header], [1, 150], [2, 180], [3, 200]]) == []


@pytest.mark.parametrize(
    "header",
    [
        "Vs Repeatability (m/s)",
        "Vs Var Coeff (%)",
        "Vs Var. Coeff. (m/s)",
        "Vs Var Coefficient (m/s)",
    ],
)
def test_how_well_a_velocity_repeats_is_not_a_velocity(header: str) -> None:
    assert find([["Depth (m)", header], [1, 150], [2, 180], [3, 200]]) == []


def test_a_repeatability_column_is_not_a_velocity() -> None:
    # A seismic dilatometer sheet: beside the velocity, the values of the
    # repeated shots where there were any, and their spread.
    grid = [
        ["Z", "Vs", "Go", "Rho", "Vs Repeatability", "Var Coeff."],
        ["[m]", "[m/s]", "[MPa]", "[kg/m3]", "[m/s]", "[%]"],
        [1.0, 150, 40, 1800, "151,149", 0.9],
        [1.5, 180, 58, 1800, 44, 0.4],
        [2.0, 210, 79, 1800, 45, 0.2],
    ]

    (column,) = find(grid)

    assert column.column_index == 1
    assert [reading.velocity_m_per_s for reading in column.readings] == [150, 180, 210]


def test_a_value_on_every_cpt_row_is_an_estimate() -> None:
    rows = [[round(0.02 * step, 2), 5.0, 120 + step] for step in range(1, 400)]
    grid = [["Depth (m)", "qc (MPa)", "Vs (m/s)"], *rows]

    (column,) = find(grid)

    assert column.values == 399
    assert column.median_spacing_m == pytest.approx(0.02)
    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"
    assert not column.accepted


@pytest.mark.parametrize(
    "stack",
    [
        ("Shear_Wave_Velocity_1", "Vs 1", "m/s"),
        ("Vs 4", "m/s"),
        ("Shear_Wave_Velocity_Extrapolated", "Vs Extrap", "m/s"),
        ("Vs from correlation (m/s)",),
        ("Estimated Vs (m/s)",),
    ],
)
def test_a_column_named_as_an_estimate_is_not_a_measurement(
    stack: tuple[str, ...],
) -> None:
    header: list[list[object]] = [
        ["Depth" if row == 0 else NAN, cell] for row, cell in enumerate(stack)
    ]
    grid = [*header, [1, 150], [2, 180], [3, 200]]

    (column,) = find(grid)

    assert column.rejection_reason == "named as an estimate"


def test_velocities_without_a_depth_column_are_rejected() -> None:
    (column,) = find([["Test", "Vs (m/s)"], ["a", 150], ["b", 180]])

    assert column.depth_kind is None
    assert column.readings == ()
    assert column.values == 2
    assert column.rejection_reason == "no depth column"


def test_one_reading_is_not_a_profile() -> None:
    (column,) = find([["Depth (m)", "Vs (m/s)"], [1, 150], [NAN, 180]])

    assert column.values == 2
    assert column.readings == (point(1.0, 150.0),)
    assert column.rejection_reason == "fewer than two readings"


def test_velocities_outside_the_bounds_are_dropped_and_counted() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vp (m/s)"],
        [1, 0, 1500],
        [2, 180, 99],
        [3, 99999, 1600],
        [4, 210, 1700],
    ]

    shear, pressure = find(grid)

    assert shear.readings == (point(2.0, 180.0), point(4.0, 210.0))
    assert (shear.values, shear.out_of_bounds) == (4, 2)
    assert pressure.readings == (
        point(1.0, 1500.0),
        point(3.0, 1600.0),
        point(4.0, 1700.0),
    )
    assert pressure.out_of_bounds == 1


def test_the_bounds_are_the_ones_given() -> None:
    narrow = VelocityParameters(0.1, (100.0, 200.0), (100.0, 10000.0))
    grid = [["Depth (m)", "Vs (m/s)"], [1, 90], [2, 150], [3, 180], [4, 250]]

    (column,) = velocity_columns(grid, narrow)

    assert column.readings == (point(2.0, 150.0), point(3.0, 180.0))


def test_the_spacing_that_marks_an_estimate_is_the_one_given() -> None:
    strict = VelocityParameters(0.75, (10.0, 5000.0), (100.0, 10000.0))
    grid = [["Depth (m)", "Vs (m/s)"], [1, 150], [1.5, 180], [2, 200]]

    (column,) = velocity_columns(grid, strict)

    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_text_and_blank_cells_among_the_values_are_skipped() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)"],
        [1, 150],
        [2, "no signal"],
        [NAN, NAN],
        [3, None],
        [4, " 200 "],
        ["end of test", 999],
    ]

    (column,) = find(grid)

    assert column.readings == (point(1.0, 150.0), point(4.0, 200.0))
    assert column.values == 3


def test_an_empty_template_column_is_not_reported() -> None:
    grid = [
        ["Depth", "Shear_Wave_Velocity", "Shear_Wave_Velocity_Extrapolated"],
        ["Depth", "Vs", "Vs Extrap"],
        ["m", "m/s", "m/s"],
        [0.02, NAN, NAN],
        [0.04, NAN, NAN],
    ]

    assert find(grid) == []


def test_a_header_below_a_preamble_is_found() -> None:
    preamble = [[f"note {row}", NAN, NAN] for row in range(20)]
    grid = [*preamble, ["Top (m)", "Base (m)", "Vs (m/s)"], [0, 1, 150], [1, 2, 180]]

    (column,) = find(grid)

    assert column.depth_kind == "interval"
    assert column.depth_headers == ("Top (m)", "Base (m)")
    assert column.readings == (
        Reading(0.0, 1.0, None, 150.0, None, None),
        Reading(1.0, 2.0, None, 180.0, None, None),
    )


def test_a_velocity_word_far_down_a_sheet_is_not_a_header() -> None:
    rows = [[row, 150] for row in range(1, 120)]
    grid = [["Depth (m)", "qc"], *rows, ["Depth (m)", "Vs (m/s)"], [1, 150], [2, 180]]

    assert find(grid) == []


def test_ragged_rows_and_an_empty_grid_are_read() -> None:
    grid = [["Depth (m)", "Vs (m/s)"], [1], [], [2, 180], [3, 200, "extra"]]

    (column,) = find(grid)

    assert column.readings == (point(2.0, 180.0), point(3.0, 200.0))
    assert find([]) == []


def test_readings_all_at_one_depth_are_not_a_profile() -> None:
    (column,) = find([["Depth (m)", "Vs (m/s)"], [1, 150], [1, 180]])

    assert column.median_spacing_m == 0.0
    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_the_depth_column_is_the_one_nearest_the_velocity() -> None:
    # A CPT trace on the left and a seismic table on the right share a header row.
    trace = [(round(0.01 * row, 2), 5.0, 0.05) for row in range(1, 9)]
    seismic = [(0.5, 150), (1.0, 180), (1.5, 210)]
    grid: list[list[object]] = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", NAN, "Depth (m)", "Vs (m/s)"]
    ]
    for row, left in enumerate(trace):
        right = seismic[row] if row < len(seismic) else (NAN, NAN)
        grid.append([*left, NAN, *right])

    (column,) = find(grid)

    assert column.readings == (point(0.5, 150.0), point(1.0, 180.0), point(1.5, 210.0))
    assert column.accepted


@pytest.mark.parametrize(
    "others",
    [
        ("Distance from source (m)", "Depth to water (m)"),
        ("Start Time", "End Time"),
        ("From station", "To station"),
    ],
)
def test_columns_that_only_sound_like_an_interval_are_not_depths(
    others: tuple[str, str],
) -> None:
    grid = [
        [others[0], others[1], "Depth (m)", "Vs (m/s)"],
        [9, 8, 1, 150],
        [9, 8, 2, 180],
    ]

    (column,) = find(grid)

    assert column.depth_kind == "point"
    assert column.depth_headers == ("Depth (m)",)
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))


def test_a_depth_of_something_else_is_not_the_readings_depth() -> None:
    grid = [
        ["Predrill depth (m)", "Depth (m)", "Vs (m/s)"],
        [0.4, 1, 150],
        [0.4, 2, 180],
    ]

    (column,) = find(grid)

    assert column.depth_headers == ("Depth (m)",)
    assert (
        find([["Predrill depth (m)", "Vs (m/s)"], [0.4, 150], [0.8, 180]])[
            0
        ].rejection_reason
        == "no depth column"
    )


def test_an_interval_needs_its_top_and_bottom_side_by_side() -> None:
    # A table of soil layers on the left, and readings with one depth each.
    grid = [
        ["From (m)", "To (m)", "Soil", "Depth (m)", "Vs (m/s)"],
        [0, 3, "SAND", 1, 150],
        [3, 9, "SILT", 2, 180],
    ]

    (column,) = find(grid)

    assert column.depth_kind == "point"
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))
    apart = find([["From (m)", "Vs (m/s)", "To (m)"], [0, 150, 1], [1, 180, 2]])
    assert apart[0].rejection_reason == "no depth column"


def test_a_profile_ends_where_its_depths_stop_increasing() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)"],
        [1, 150],
        [2, 180],
        [3, 210],
        ["Depth (m)", "Vs (m/s)"],
        [1, 151],
        [2, 181],
    ]

    first, second = find(grid)

    assert (first.header_row, second.header_row) == (0, 4)
    assert first.readings == (point(1.0, 150.0), point(2.0, 180.0), point(3.0, 210.0))
    assert (first.values, first.ignored_below) == (3, 2)
    assert second.readings == (point(1.0, 151.0), point(2.0, 181.0))
    assert (second.values, second.ignored_below) == (2, 0)


def test_one_depth_repeated_down_a_sheet_is_not_a_profile() -> None:
    # A sheet of recorded signals has the test depth on every row.
    rows = [[0.96, 150 + row] for row in range(50)]
    rows += [[1.96, 150 + row] for row in range(50)]
    grid = [["Test Depth (m)", "Vs (m/s)"], *rows]

    (column,) = find(grid)

    assert len(column.readings) == 100
    assert column.median_spacing_m == 0.0
    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_a_reading_repeated_at_one_depth_does_not_end_the_profile() -> None:
    grid = [["Depth (m)", "Vs (m/s)"], [1, 150], [1, 152], [1.5, 180], [2, 210]]

    (column,) = find(grid)

    assert [reading.depth_m for reading in column.readings] == [1.0, 1.0, 1.5, 2.0]
    assert column.ignored_below == 0
    assert column.median_spacing_m == 0.5
    assert column.accepted


def test_each_velocity_column_takes_the_bounds_beside_it() -> None:
    grid = [
        [
            "Depth (m)",
            "Vs (m/s)",
            "Vs lower",
            "Vs upper",
            "Vs (m/s)",
            "Vs lower",
            "Vs upper",
        ],
        [1, 110, 105, 115, 410, 400, 420],
        [2, 120, 115, 125, 420, 410, 430],
    ]

    first, second = find(grid)

    assert first.readings[0] == Reading(None, None, 1.0, 110.0, 105.0, 115.0)
    assert second.readings[0] == Reading(None, None, 1.0, 410.0, 400.0, 420.0)
    assert second.readings[1] == Reading(None, None, 2.0, 420.0, 410.0, 430.0)


@pytest.mark.parametrize(
    "header",
    [
        "Shear wave path length (m)",
        "S-wave frequency (Hz)",
        "Shear Wave Left (mV)",
        "P-wave amplitude",
        "Shear wave",
    ],
)
def test_a_wave_named_in_words_needs_to_be_called_a_velocity(header: str) -> None:
    assert find([["Depth (m)", header], [1, 150], [2, 180], [3, 200]]) == []


@pytest.mark.parametrize(
    ("header", "wave_type"),
    [
        ("Shear Velocity (m/s)", "S"),
        ("Shear wave (m/s)", "S"),
        ("Pressure wave velocity (m/s)", "P"),
        ("Compression velocity (m/s)", "P"),
        ("Compressional wave velocity", "P"),
    ],
)
def test_more_ways_a_wave_velocity_is_named(header: str, wave_type: str) -> None:
    (column,) = find([["Depth (m)", header], [1, 1500], [2, 1600]])

    assert column.wave_type == wave_type


CROSSHOLE_HEADER = [
    ["Source Data"],
    [
        "Depth",
        "S-R1 p-wave",
        "S-R2 p-wave",
        "S-R1 s-wave",
        "S-R2 s-wave",
        "S1 Run #",
        "# of rods",
        "Hit direction",
        "t, S-R1 p-wave",
        "t, S-R1 s-wave",
    ],
    ["(m)", "(m/s)", "(m/s)", "(m/s)", "(m/s)", NAN, NAN, "(up or down)", "(s)", "(s)"],
]


def test_a_crosshole_test_gives_a_profile_for_each_path_and_wave() -> None:
    # Readings every 20 cm between boreholes: closer than a seismic CPT's,
    # but measured, and with no cone trace beside them.
    rows = [
        [round(0.6 + 0.2 * n, 1), 300 + 60 * n, 400 + 30 * n, 115 + n, 155 - n]
        + [5 + n, 2, "down", 0.005, 0.013]
        for n in range(8)
    ]
    rows[3][2] = NAN  # the second path has no pressure wave reading at one depth

    columns = find([*CROSSHOLE_HEADER, *rows])

    assert [(column.header, column.wave_type) for column in columns] == [
        ("S-R1 p-wave | (m/s)", "P"),
        ("S-R2 p-wave | (m/s)", "P"),
        ("S-R1 s-wave | (m/s)", "S"),
        ("S-R2 s-wave | (m/s)", "S"),
    ]
    assert {column.depth_headers for column in columns} == {("Depth | (m)",)}
    assert [len(column.readings) for column in columns] == [8, 7, 8, 8]
    assert all(column.accepted for column in columns)
    assert columns[0].median_spacing_m == pytest.approx(0.2)
    assert columns[3].readings[0] == point(0.6, 155.0)


def cone_trace(
    step_m: float, rows: int, velocity_on: range
) -> Sequence[Sequence[object]]:
    """Build a sheet with a cone trace and a shear wave velocity on some rows."""
    body = [
        [
            round(step_m * (row + 1), 2),
            5.0,
            0.05,
            150 + row if row in velocity_on else NAN,
        ]
        for row in range(rows)
    ]
    return [["Depth (m)", "qc (MPa)", "fs (MPa)", "Vs (m/s)"], *body]


def test_a_velocity_on_every_row_of_a_cone_trace_is_an_estimate() -> None:
    # A mechanical cone records every 20 cm, which is no closer than a
    # crosshole test: what marks the estimate is the trace it sits on.
    (column,) = find(cone_trace(0.2, 40, range(40)))

    assert column.median_spacing_m == pytest.approx(0.2)
    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"
    (most,) = find(cone_trace(0.1, 40, range(0, 40, 2)))
    assert most.median_spacing_m == pytest.approx(0.2)
    assert most.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_a_few_readings_beside_a_cone_trace_are_measurements() -> None:
    (column,) = find(cone_trace(0.02, 300, range(49, 300, 50)))

    assert [reading.depth_m for reading in column.readings] == [
        1.0,
        2.0,
        3.0,
        4.0,
        5.0,
        6.0,
    ]
    assert column.accepted
    # A short table is not a trace to speak of.
    assert find(cone_trace(0.5, 6, range(6)))[0].accepted


def test_depths_written_as_negative_numbers_are_depths_below_ground() -> None:
    # A downhole test in a borehole, logged to 112.5 m with depths as -1, -1.5, ...
    grid = [
        ["Borehole 2 (Channel 1)", NAN, NAN, NAN],
        ["depth from", "depth to", "average", "Vs"],
        ["[m] GL", "[m] GL", NAN, "[m/s]"],
        [-1, -1.5, 1.25, 76.4],
        [-1.5, -2, 1.75, 151.0],
        [-2, -2.5, 2.25, 208.3],
        [-112, -112.5, 112.25, 1332.7],
    ]

    (column,) = find(grid)

    assert column.readings == (
        Reading(1.0, 1.5, None, 76.4, None, None),
        Reading(1.5, 2.0, None, 151.0, None, None),
        Reading(2.0, 2.5, None, 208.3, None, None),
        Reading(112.0, 112.5, None, 1332.7, None, None),
    )
    assert column.depths_negated
    assert (column.values, column.ignored_below) == (4, 0)
    assert column.median_spacing_m == 0.5
    assert column.accepted


def test_a_profile_listed_from_the_bottom_up_is_read_whole() -> None:
    grid = [["Depth (m)", "Vs (m/s)"], [10, 300], [9.5, 280], [9, 250], [8.5, 240]]

    (column,) = find(grid)

    assert [reading.depth_m for reading in column.readings] == [10.0, 9.5, 9.0, 8.5]
    assert not column.depths_negated
    assert column.median_spacing_m == 0.5
    assert column.accepted


def test_a_table_ends_where_its_depths_turn_back() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)"],
        [10, 300],
        [9.5, 280],
        [9, 250],
        [9.5, 281],
        [10, 301],
    ]

    (column,) = find(grid)

    assert [reading.depth_m for reading in column.readings] == [10.0, 9.5, 9.0]
    assert column.ignored_below == 2


@pytest.mark.parametrize(
    "header", ["Vp/Vs", "Vs/Vp", "Vp / Vs", "Vs (kPa)", "VS (kPa)", "Vs [MPa]"]
)
def test_a_symbol_in_a_ratio_or_with_a_stress_unit_is_not_a_velocity(
    header: str,
) -> None:
    assert find([["Depth (m)", header], [1, 12.8], [2, 13.5], [3, 15.0]]) == []


@pytest.mark.parametrize(
    "cone_headers",
    [
        ("Cone (MPa)", "Friction (kPa)"),
        ("q_c (MPa)", "f_s (MPa)"),
        ("qt", "Sleeve friction"),
    ],
)
def test_a_cone_trace_is_known_by_other_names_too(
    cone_headers: tuple[str, str],
) -> None:
    body = [[round(0.2 * (row + 1), 1), 5.0, 0.05, 150 + row] for row in range(40)]

    (column,) = find([["Depth (m)", *cone_headers, "Vs (m/s)"], *body])

    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_widely_spaced_readings_beside_averaged_cone_values_are_measurements() -> None:
    # Cone resistance averaged over each seismic interval, one row per reading.
    body = [
        [round(0.5 * (row + 1), 1), 5.0 + row, 0.05, 150 + row] for row in range(20)
    ]

    (column,) = find([["Depth (m)", "qc (MPa)", "fs (MPa)", "Vs (m/s)"], *body])

    assert column.median_spacing_m == 0.5
    assert column.accepted


def test_headers_are_met_row_by_row_from_the_left() -> None:
    grid = [
        [NAN, NAN, "Depth (m)", "Vp (m/s)"],
        [NAN, NAN, 1, 1500],
        ["Depth (m)", "Vs (m/s)", 2, 1600],
        [1, 150, 3, 1700],
        [2, 180, NAN, NAN],
    ]

    columns = find(grid)

    assert [(c.header_row, c.column_index, c.wave_type) for c in columns] == [
        (0, 3, "P"),
        (2, 1, "S"),
    ]
    assert columns[0].readings == (
        point(1.0, 1500.0),
        point(2.0, 1600.0),
        point(3.0, 1700.0),
    )
    assert columns[1].readings == (point(1.0, 150.0), point(2.0, 180.0))


def test_the_cells_of_a_velocity_header_do_not_begin_another() -> None:
    grid = [
        ["Depth", "Shear wave velocity"],
        [NAN, "Vs"],
        ["(m)", "(m/s)"],
        [1, 150],
        [2, 180],
    ]

    (column,) = find(grid)

    assert (column.header_row, column.column_index) == (0, 1)
    assert column.header == "Shear wave velocity | Vs | (m/s)"
    assert column.depth_headers == ("Depth | (m)",)
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))


def test_every_cell_of_a_stacked_velocity_header_is_taken_not_just_the_first_two() -> (
    None
):
    # The third cell, "Vs (m/s)", could begin a header of its own.
    grid = [
        ["Depth", "Shear wave"],
        [NAN, "velocity"],
        ["(m)", "Vs (m/s)"],
        [1, 150],
        [2, 180],
    ]

    (column,) = find(grid)

    assert (column.header_row, column.column_index) == (0, 1)
    assert column.header == "Shear wave | velocity | Vs (m/s)"
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))


def test_the_cells_of_a_bound_header_do_not_begin_a_velocity_header() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vs lower"],
        [NAN, NAN, "Vs (m/s)"],
        [1, 150, 140],
        [2, 180, 170],
    ]

    (column,) = find(grid)

    assert (column.header_row, column.column_index) == (0, 1)
    assert column.readings == (
        Reading(None, None, 1.0, 150.0, 140.0, None),
        Reading(None, None, 2.0, 180.0, 170.0, None),
    )


def test_the_cells_of_a_header_that_names_no_velocity_may_begin_one() -> None:
    grid = [
        [NAN, "Source offset"],
        ["Depth (m)", "Vs (m/s)"],
        [1, 150],
        [2, 180],
    ]

    (column,) = find(grid)

    assert (column.header_row, column.column_index) == (1, 1)
    assert column.header == "Vs (m/s)"
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))
    assert column.accepted


def test_a_header_begins_in_a_cell_of_at_most_sixty_characters() -> None:
    def grid(first: str, second: str | float = NAN) -> list[list[object]]:
        return [["Depth (m)", first], [NAN, second], [1, 150], [2, 180]]

    sixty = "Vs (m/s) " + "a" * 51
    assert [column.header for column in find(grid(sixty))] == [sixty]
    assert find(grid(sixty + "a")) == []
    # A long cell stacked under the first is part of the header.
    (column,) = find(grid("Vs", sixty + "a"))
    assert column.header == f"Vs | {sixty}a"


def test_a_header_is_looked_for_in_the_first_hundred_rows() -> None:
    def grid(rows_above: int) -> list[list[object]]:
        above: list[list[object]] = [[NAN, NAN] for _ in range(rows_above)]
        return [*above, ["Depth (m)", "Vs (m/s)"], [1, 150], [2, 180]]

    (column,) = find(grid(99))
    assert column.header_row == 99
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0))
    assert find(grid(100)) == []


def test_a_header_stacked_over_two_rows_takes_depths_and_bounds_from_both() -> None:
    grid = [
        [NAN, "Vs", "Vs", NAN],
        ["Depth (m)", "(m/s)", "lower", "Vs upper"],
        [1, 150, 140, 160],
        [2, 180, 170, 190],
    ]

    (column,) = find(grid)

    assert (column.header_row, column.header) == (0, "Vs | (m/s)")
    assert column.depth_headers == ("Depth (m)",)
    assert column.readings == (
        Reading(None, None, 1.0, 150.0, 140.0, 160.0),
        Reading(None, None, 2.0, 180.0, 170.0, 190.0),
    )


def test_the_rows_under_a_velocity_header_are_not_its_band() -> None:
    # The depth is named in the row under the velocity's header, which is
    # already a reading of the velocity: it is not a header of the band.
    grid = [[NAN, "Vs (m/s)"], ["Depth (m)", 150], [1, 180], [2, 210]]

    (column,) = find(grid)

    assert column.depth_kind is None
    assert (column.values, column.readings) == (3, ())
    assert column.rejection_reason == "no depth column"


def test_a_bound_between_two_velocities_of_a_wave_goes_to_the_one_it_follows() -> None:
    grid = [
        ["Depth (m)", "Vs min", "Vs (m/s)", "Vs max", "Vs (m/s)"],
        [1, 140, 150, 160, 410],
        [2, 170, 180, 190, 420],
    ]

    first, second = find(grid)

    assert first.column_index == 2
    assert first.readings == (
        Reading(None, None, 1.0, 150.0, 140.0, 160.0),
        Reading(None, None, 2.0, 180.0, 170.0, 190.0),
    )
    assert second.column_index == 4
    assert second.readings == (point(1.0, 410.0), point(2.0, 420.0))


def test_the_one_velocity_of_a_wave_takes_every_bound_of_the_wave() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vp (m/s)", "Vs lower", "Vp upper", "Vs upper"],
        [1, 150, 1500, 140, 1600, 160],
        [2, 180, 1550, 170, 1650, 190],
    ]

    shear, pressure = find(grid)

    assert shear.readings == (
        Reading(None, None, 1.0, 150.0, 140.0, 160.0),
        Reading(None, None, 2.0, 180.0, 170.0, 190.0),
    )
    assert pressure.readings == (
        Reading(None, None, 1.0, 1500.0, None, 1600.0),
        Reading(None, None, 2.0, 1550.0, None, 1650.0),
    )


def test_point_depths_of_zero_and_below_are_turned_with_their_bounds_kept() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vs lower", "Vs upper"],
        [0, 150, 140, 160],
        [-0.5, 180, 170, 190],
        [-1, 210, 200, 220],
    ]

    (column,) = find(grid)

    assert column.depths_negated
    assert column.readings == (
        Reading(None, None, 0.0, 150.0, 140.0, 160.0),
        Reading(None, None, 0.5, 180.0, 170.0, 190.0),
        Reading(None, None, 1.0, 210.0, 200.0, 220.0),
    )
    assert column.median_spacing_m == 0.5
    assert column.accepted


def test_depths_all_at_zero_or_some_above_it_are_not_turned() -> None:
    (at_zero,) = find([["Depth (m)", "Vs (m/s)"], [0, 150], [0, 180]])
    (across,) = find([["Depth (m)", "Vs (m/s)"], [-1, 150], [1, 180], [2, 200]])

    assert not at_zero.depths_negated
    assert at_zero.readings == (point(0.0, 150.0), point(0.0, 180.0))
    assert not across.depths_negated
    assert across.readings == (point(-1.0, 150.0), point(1.0, 180.0), point(2.0, 200.0))
    # The spacing is of the depths as they are, not of their sizes.
    assert across.median_spacing_m == 1.5


def test_a_depth_of_zero_written_negative_is_turned_to_plain_zero() -> None:
    (column,) = find([["Depth (m)", "Vs (m/s)"], ["-0.0", 150], [-1, 180], [-2, 200]])

    assert column.depths_negated
    depths = [reading.depth_m for reading in column.readings]
    # ``==`` does not tell -0.0 from 0.0, ``repr`` does.
    assert [repr(depth) for depth in depths] == ["0.0", "1.0", "2.0"]


def test_one_reading_written_negative_is_turned_too() -> None:
    (column,) = find([["Depth (m)", "Vs (m/s)"], [-1, 150]])

    assert column.depths_negated
    assert column.readings == (point(1.0, 150.0),)
    assert column.rejection_reason == "fewer than two readings"


def test_only_the_depths_of_the_readings_kept_say_if_they_are_negative() -> None:
    # Above ground only where the velocity is out of bounds, and after the
    # depths have turned back.
    grid = [
        ["Depth (m)", "Vs (m/s)"],
        [1, 99999],
        [-1, 150],
        [-2, 180],
        [-3, 200],
        [5, 210],
    ]

    (column,) = find(grid)

    assert column.depths_negated
    assert column.readings == (point(1.0, 150.0), point(2.0, 180.0), point(3.0, 200.0))
    assert (column.values, column.out_of_bounds, column.ignored_below) == (4, 1, 1)


def test_the_pressure_wave_has_bounds_of_its_own_above_the_shear_waves() -> None:
    (column,) = find([["Depth (m)", "Vp (m/s)"], [1, 1500], [2, 6000], [3, 1700]])

    assert column.wave_type == "P"
    assert column.readings == (
        point(1.0, 1500.0),
        point(2.0, 6000.0),
        point(3.0, 1700.0),
    )
    assert column.out_of_bounds == 0


def test_a_bound_column_after_two_bound_columns_is_walked_over_to_its_velocity() -> (
    None
):
    grid = [
        ["Depth (m)", "Vs (m/s)", "Vs lower", "Vs min", "Vs upper", "Vs (m/s)"],
        [1, 150, 140, 141, 160, 400],
        [2, 180, 170, 171, 190, 420],
    ]

    first, second = find(grid)

    def bounds(column: VelocityColumn) -> list[tuple[float | None, float | None]]:
        return [(r.lower_bound_m_per_s, r.upper_bound_m_per_s) for r in column.readings]

    # Both bounds, over the one between them, go to the velocity they follow.
    assert first.column_index == 1
    assert bounds(first) == [(140.0, 160.0), (170.0, 190.0)]
    assert bounds(second) == [(None, None), (None, None)]


def test_a_cone_trace_named_in_the_second_row_of_the_header_counts() -> None:
    body = [[round(0.2 * (row + 1), 1), 5.0, 150 + row] for row in range(40)]
    grid = [["Depth", NAN, "Vs"], ["(m)", "qc (MPa)", "(m/s)"], *body]

    (column,) = find(grid)

    assert column.median_spacing_m == pytest.approx(0.2)
    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_a_velocity_column_named_for_the_cone_is_not_a_cone_trace() -> None:
    body = [[round(0.2 * (row + 1), 1), 150 + row, 160 + row] for row in range(40)]
    grid = [["Depth (m)", "Vs (m/s)", "Vs cone (m/s)"], *body]

    columns = find(grid)

    assert [column.column_index for column in columns] == [1, 2]
    assert all(column.accepted for column in columns)


def test_a_velocity_of_the_other_wave_beside_a_column_is_not_a_cone_trace() -> None:
    body = [[round(0.2 * (row + 1), 1), 150 + row, 1500 + row] for row in range(12)]
    grid = [["Depth (m)", "Vs (m/s)", "Vp cone (m/s)"], *body]

    (shear, _) = find(grid)

    assert shear.wave_type == "S"
    assert shear.accepted


def test_a_cone_header_is_known_by_its_beginning_not_by_a_word_inside_it() -> None:
    body = [[round(0.2 * (row + 1), 1), 5.0, 150 + row] for row in range(12)]
    grid = [["Depth (m)", "Corrected qt (MPa)", "Vs (m/s)"], *body]

    (column,) = find(grid)

    assert column.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_the_rows_of_a_cone_trace_are_counted_from_under_the_header() -> None:
    def grid(rows: int) -> list[list[object]]:
        body: list[list[object]] = [
            [round(0.2 * (row + 1), 1), 5.0, 150 + row] for row in range(rows)
        ]
        return [["Depth", "qc", "Vs"], ["(m)", 5.0, "(m/s)"], *body]

    # Nine rows under the header are too few for a trace, with the cone
    # value beside the header's second row or without it.
    assert find(grid(9))[0].accepted
    assert (
        find(grid(10))[0].rejection_reason
        == "a value on nearly every CPT row: an estimate"
    )


def test_readings_as_far_apart_as_the_spacing_given_are_a_profile() -> None:
    wide = VelocityParameters(0.5, (10.0, 5000.0), (100.0, 10000.0))

    (apart,) = velocity_columns(
        [["Depth (m)", "Vs (m/s)"], [1, 150], [1.5, 180], [2, 200]], wide
    )
    (closer,) = velocity_columns(
        [["Depth (m)", "Vs (m/s)"], [1, 150], [1.25, 180], [1.5, 200]], wide
    )

    assert apart.accepted
    assert closer.rejection_reason == "a value on nearly every CPT row: an estimate"


def test_the_reasons_a_column_is_not_a_profile_come_in_their_order() -> None:
    body = [[round(0.02 * (row + 1), 2), 5.0, 150 + row] for row in range(40)]

    (no_depth,) = find([["Test", "Estimated Vs (m/s)"], ["a", 150], ["b", 180]])
    (one,) = find([["Depth (m)", "Estimated Vs (m/s)"], [1, 150], [NAN, 180]])
    (named,) = find([["Depth (m)", "qc (MPa)", "Estimated Vs (m/s)"], *body])

    assert no_depth.rejection_reason == "no depth column"
    assert one.rejection_reason == "fewer than two readings"
    assert named.rejection_reason == "named as an estimate"


def test_a_column_whose_values_are_all_out_of_bounds_is_reported() -> None:
    (column,) = find([["Depth (m)", "Vs (m/s)"], [1, 0], [2, 99999]])

    assert (column.values, column.out_of_bounds, column.readings) == (2, 2, ())
    assert column.rejection_reason == "fewer than two readings"


def test_the_comment_of_a_sheet_is_the_text_beside_its_comments_label() -> None:
    grid = [
        ["TABULATED CROSS-HOLE VELOCITY DATA", NAN, NAN],
        ["Project:", "Ground Improvement Trials", NAN],
        ["Comments:", NAN, "S to R1: Across improvements;\n S to R2:  Between."],
        ["comment:", "a later one"],
    ]

    assert comment(grid) == "S to R1: Across improvements; S to R2: Between."


@pytest.mark.parametrize(
    "label", ["Comments:", "Comment:", " comments : ", "COMMENTS:"]
)
def test_the_comments_label_may_be_written_several_ways(label: str) -> None:
    assert comment([[NAN, label, "Unimproved ground."]]) == "Unimproved ground."


@pytest.mark.parametrize(
    "grid",
    [
        [],
        # Nothing beside the label.
        [["Comments:", NAN, NAN], ["Remarks:", "below it"]],
        # A column header of a CPT sheet, not a label: it has no colon.
        [["Depth (m)", "Remarks", "Inclination (deg)"], ["Comments", "Vs (m/s)"]],
        # A number beside the label is not a comment.
        [["Comments:", 12.5]],
        # Text that only holds the word.
        [["See comments: below", "not this"]],
    ],
)
def test_a_sheet_without_a_comment_has_none(grid: list[list[object]]) -> None:
    assert comment(grid) is None


def test_a_profile_is_read_down_to_where_its_depths_turn_back() -> None:
    rows = [
        (1.0, 150.0, "a"),
        (None, 160.0, "b"),
        (1.5, 5000.0, "c"),
        (2.0, 170.0, "d"),
        (1.0, 180.0, "e"),
        (3.0, 190.0, "f"),
    ]

    kept, values, out_of_bounds, ignored_below = profiles._down_to_the_turn(
        rows, 50.0, 1000.0
    )

    # A row without a depth counts but is not kept; 5000 m/s is out of
    # bounds; at 1.0 m the depths turn back, and the rest is not this profile.
    assert kept == [(1.0, 150.0, "a"), (2.0, 170.0, "d")]
    assert (values, out_of_bounds, ignored_below) == (4, 1, 2)


def test_depths_that_fall_read_down_to_where_they_rise() -> None:
    rows = [(-1.0, 150.0, 1), (-2.0, 160.0, 2), (-2.0, 170.0, 3), (-1.5, 180.0, 4)]

    kept, values, _, ignored_below = profiles._down_to_the_turn(rows, 50.0, 1000.0)

    assert [payload for _, _, payload in kept] == [1, 2, 3]
    assert (values, ignored_below) == (3, 1)


def under(
    grid: Sequence[Sequence[object]],
    rows: range,
    column: int,
    header: str,
    wave_type: str = "S",
) -> VelocityColumn | None:
    return profiles._column_under(grid, rows, column, header, wave_type, PARAMETERS)


def test_a_column_under_a_header_is_read_from_the_row_under_its_band() -> None:
    grid = [
        ["Seismic test", NAN, NAN],
        [NAN, "Vs", NAN],
        ["Depth (m)", "(m/s)", "Vs upper"],
        [1, 150, 160],
        [2, 180, 190],
    ]

    column = under(grid, range(1, 3), 1, "Vs | (m/s)")

    assert column is not None
    assert (column.header_row, column.column_index) == (1, 1)
    assert (column.header, column.wave_type) == ("Vs | (m/s)", "S")
    assert column.depth_headers == ("Depth (m)",)
    assert column.readings == (
        Reading(None, None, 1.0, 150.0, None, 160.0),
        Reading(None, None, 2.0, 180.0, None, 190.0),
    )
    assert column.accepted
    # A band of one row: the depth's name is a row of the column's readings.
    only_the_top = under(grid, range(1, 2), 1, "Vs")
    assert only_the_top is not None
    assert only_the_top.rejection_reason == "no depth column"
    assert only_the_top.values == 2


def test_a_column_under_a_header_is_judged_by_the_header_and_wave_given() -> None:
    estimate = [["Depth (m)", "Vs 1"], [1, 150], [2, 180], [3, 90]]
    pressure = [["Depth (m)", "Vp (m/s)"], [1, 150], [2, 180], [3, 90], [4, 6000]]

    named = under(estimate, range(1), 1, "Vs 1")
    waves = under(pressure, range(1), 1, "Vp (m/s)", "P")

    assert named is not None
    assert named.header == "Vs 1"
    assert named.rejection_reason == "named as an estimate"
    # The bounds are the pressure wave's: 90 m/s is below them, 6000 within.
    assert waves is not None
    assert waves.wave_type == "P"
    assert waves.readings == (
        point(1.0, 150.0),
        point(2.0, 180.0),
        point(4.0, 6000.0),
    )
    assert waves.out_of_bounds == 1


def test_a_column_under_a_header_without_a_number_is_none() -> None:
    grid = [["Depth (m)", "Vs (m/s)"], [1, NAN], [2, "n/a"], [3, None]]

    assert under(grid, range(1), 1, "Vs (m/s)") is None


def test_a_column_under_a_header_turns_depths_written_negative() -> None:
    grid = [["Top (m)", "Base (m)", "Vs (m/s)"], [0, -1, 150], [-1, -2, 180]]

    column = under(grid, range(1), 2, "Vs (m/s)")

    assert column is not None
    assert column.depth_headers == ("Top (m)", "Base (m)")
    assert column.depths_negated
    assert column.readings == (
        Reading(0.0, 1.0, None, 150.0, None, None),
        Reading(1.0, 2.0, None, 180.0, None, None),
    )


@pytest.mark.parametrize(
    ("depths", "negated"),
    [
        ([-1.0, -2.0], True),
        ([0.0, -0.5], True),
        ([0.0, 0.0], False),
        ([-1.0, 0.5], False),
        ([1.0, 2.0], False),
        ([], False),
    ],
)
def test_depths_written_negative_are_those_none_above_and_one_below_zero(
    depths: list[float], negated: bool
) -> None:
    readings = [point(-depth, 150.0 + depth) for depth in depths]

    turned, made = profiles._made_positive(readings, depths)

    assert turned is negated
    if not negated:
        assert made == readings


def test_readings_written_negative_are_made_positive_whole() -> None:
    readings = [
        Reading(-1.0, -1.5, None, 150.0, 140.0, 160.0),
        Reading(None, None, -2.0, 180.0, None, 190.0),
        Reading(0.0, None, None, 200.0, None, None),
    ]

    negated, made = profiles._made_positive(readings, [-1.0, -2.0, 0.0])

    assert negated
    assert made == [
        Reading(1.0, 1.5, None, 150.0, 140.0, 160.0),
        Reading(None, None, 2.0, 180.0, None, 190.0),
        Reading(0.0, None, None, 200.0, None, None),
    ]


def test_a_depth_of_minus_zero_or_a_single_reading_is_turned_like_the_rest() -> None:
    zero = [point(-0.0, 150.0), point(-1.0, 180.0)]
    single = [point(-1.0, 150.0)]

    negated, made = profiles._made_positive(zero, [-0.0, -1.0])
    alone, made_alone = profiles._made_positive(single, [-1.0])

    assert negated
    # ``==`` does not tell -0.0 from 0.0, ``repr`` does.
    assert [repr(reading.depth_m) for reading in made] == ["0.0", "1.0"]
    assert alone
    assert made_alone == [point(1.0, 150.0)]


def band_and_trace(
    trace_rows: int, velocity_rows: int, headers: Iterable[object]
) -> list[list[object]]:
    """A row of headers over a depth, a cone value and a velocity on some rows."""
    body: list[list[object]] = [
        [0.2 * (row + 1), 5.0, 150 + row if row < velocity_rows else NAN]
        for row in range(trace_rows)
    ]
    return [list(headers), *body]


def test_a_velocity_on_most_rows_of_a_cone_column_of_the_band_lies_on_a_trace() -> None:
    headers = {0: "Depth (m)", 1: "qc (MPa)", 2: "Vs (m/s)"}
    grid = band_and_trace(10, 5, headers.values())

    assert profiles._on_a_cone_trace_in_band(grid, 1, 2, headers, {2})
    # Short of half the trace's rows, or of ten rows of a trace.
    assert not profiles._on_a_cone_trace_in_band(
        band_and_trace(10, 4, headers.values()), 1, 2, headers, {2}
    )
    assert not profiles._on_a_cone_trace_in_band(grid, 2, 2, headers, {2})


def test_a_column_of_velocities_or_not_named_for_the_cone_is_not_a_trace() -> None:
    grid = band_and_trace(10, 10, ["Depth (m)", "qc (MPa)", "Vs (m/s)"])

    assert not profiles._on_a_cone_trace_in_band(
        grid, 1, 2, {0: "Depth (m)", 1: "qc (MPa)", 2: "Vs (m/s)"}, {1, 2}
    )
    assert not profiles._on_a_cone_trace_in_band(
        grid, 1, 2, {0: "Depth (m)", 1: "Density", 2: "Vs (m/s)"}, {2}
    )


def test_any_cone_column_of_the_band_that_is_a_trace_will_do() -> None:
    # A sleeve friction column with too few values, then cone resistance.
    grid: list[list[object]] = [["Depth (m)", "fs (MPa)", "qc (MPa)", "Vs (m/s)"]]
    grid += [[0.2 * (row + 1), 0.05 if row < 5 else NAN, 5.0, 150] for row in range(12)]
    headers = {0: "Depth (m)", 1: "fs (MPa)", 2: "qc (MPa)", 3: "Vs (m/s)"}

    assert profiles._on_a_cone_trace_in_band(grid, 1, 3, headers, {3})
    assert not profiles._on_a_cone_trace_in_band(grid, 1, 3, headers, {2, 3})


def test_the_bound_of_a_velocity_is_of_the_wave_the_band_is_said_to_name() -> None:
    headers = {0: "Depth", 1: "Vs", 2: "Vp lower", 3: "Vs upper", 4: "Depth min"}
    waves = {column: profiles._wave_type(text) for column, text in headers.items()}
    lower, upper = profiles._LOWER_BOUND, profiles._UPPER_BOUND

    assert waves == {0: None, 1: "S", 2: "P", 3: "S", 4: None}
    assert profiles._bound_column(headers, waves, "S", upper, 1) == 3
    # The lower bound is of the pressure wave, and a depth's is of no wave.
    assert profiles._bound_column(headers, waves, "S", lower, 1) is None
    assert profiles._bound_column(headers, waves, "P", lower, 2) is None


def test_a_bound_goes_to_the_velocity_it_follows_and_else_to_the_one_after() -> None:
    headers = {
        0: "Vs lower",
        1: "Vs",
        2: "Vs upper",
        3: "Vs lower",
        4: "Vs",
        5: "Vs upper",
    }
    waves: dict[int, str | None] = dict.fromkeys(headers, "S")
    lower, upper = profiles._LOWER_BOUND, profiles._UPPER_BOUND

    assert profiles._bound_column(headers, waves, "S", lower, 1) == 0
    assert profiles._bound_column(headers, waves, "S", upper, 1) == 2
    # The lower bound at 3 follows the velocity at 1, over the bound at 2.
    assert profiles._bound_column(headers, waves, "S", lower, 4) is None
    assert profiles._bound_column(headers, waves, "S", upper, 4) == 5
