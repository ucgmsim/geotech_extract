"""Making the trace of a sounding from its table."""

import math
from typing import Any

import numpy as np
import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import tables, trace
from geotech_extract.parameters import cpt_parameters

PARAMETERS = cpt_parameters(load_defaults()["parameters"])
RULES = tables.Rules.of(PARAMETERS)
ROWS = 30


def _rows(
    depth: float = 0.02, qc: float = 1.0, fs: float = 0.01, u: float = 0.01
) -> list[list[Any]]:
    """Rows of a sounding in soft ground, a row every 2 cm, in the scales given."""
    return [
        [
            round(depth * row, 6),
            round(qc * (1.0 + 0.1 * row), 6),
            round(fs * (1.0 + 0.1 * row), 6),
            round(u * (0.5 + 0.1 * row), 6),
        ]
        for row in range(1, ROWS + 1)
    ]


def _trace(grid: tables.Grid) -> trace.Trace:
    table = tables.find_table(grid, RULES)
    assert isinstance(table, tables.Table), table
    made = trace.read_trace(grid, table, PARAMETERS)
    assert isinstance(made, trace.Trace), made
    return made


def test_a_trace_in_metres_and_megapascals_is_stored_as_written() -> None:
    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *_rows()])

    assert list(made.data.columns) == ["Depth", "qc", "fs", "u"]
    assert made.data.to_numpy().tolist() == _rows()
    assert (made.stated, made.judged) == ("", "")


def test_stated_units_are_brought_to_metres_and_megapascals() -> None:
    grid = [
        ["Depth [cm]", "qc [MPa]", "fs [kPa]", "u2 [kPa]"],
        *_rows(depth=2.0, fs=10.0, u=10.0),
    ]

    made = _trace(grid)

    assert made.data.to_numpy() == pytest.approx(np.array(_rows()))
    assert made.stated == (
        "Depth [cm] was converted from cm to m"
        "_AND_fs [kPa] was converted from kPa to MPa"
        "_AND_u2 [kPa] was converted from kPa to MPa"
    )
    assert made.judged == ""
    assert made.factors == {"depth": 0.01, "qc": 1.0, "fs": 0.001, "u": 0.001}


def test_units_that_are_not_stated_are_judged() -> None:
    # A count of centimetres, and pressures in kilopascals.
    grid = [["Depth", "qc", "fs", "u2"], *_rows(depth=2.0, qc=1000.0, fs=10.0, u=10.0)]

    made = _trace(grid)

    assert made.data.to_numpy() == pytest.approx(np.array(_rows()))
    assert made.stated == ""
    assert made.judged == (
        "Depth was converted from cm to m"
        "_AND_qc was converted from kPa to MPa"
        "_AND_fs was converted from kPa to MPa"
        "_AND_u was converted from kPa to MPa"
    )
    assert made.factors == {"depth": 0.01, "qc": 0.001, "fs": 0.001, "u": 0.001}


def test_a_column_judged_to_be_in_kilopascals_is_divided_by_1000_to_the_last_bit() -> (
    None
):
    # The stored value is the quotient of the division by 1000, to the last
    # bit: 1234.5 * 0.001 is not quite 1.2345, and approx would not see it.
    rows = _rows(qc=1234.5)

    made = _trace([["Depth (m)", "qc", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.judged == "qc was converted from kPa to MPa"
    assert made.data["qc"].tolist() == [row[1] / 1000 for row in rows]


def test_a_table_without_a_pore_pressure_has_it_empty() -> None:
    grid = [["Depth (m)", "qc (MPa)", "fs (MPa)"], *[row[:3] for row in _rows()]]

    made = _trace(grid)

    assert made.data["u"].isna().all()
    assert made.data["qc"].tolist() == [row[1] for row in _rows()]
    assert "u" not in made.factors


def test_placeholders_for_a_missing_value_are_stored_as_empty() -> None:
    rows = _rows()
    rows[0][2] = -9999
    rows[1][3] = 9999

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert math.isnan(made.data["fs"][0])
    assert math.isnan(made.data["u"][1])
    assert len(made.data) == ROWS
    assert made.judged == ""


def test_depths_written_negative_are_made_positive() -> None:
    rows = [[-row[0], *row[1:]] for row in _rows()]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["Depth"].tolist() == [row[0] for row in _rows()]
    assert "depths were written negative" in made.notes


def test_a_table_that_holds_only_placeholders_gives_no_trace() -> None:
    rows = [[row[0], -9999, row[2], row[3]] for row in _rows()]
    grid = [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows]
    table = tables.find_table(grid, RULES)
    assert isinstance(table, tables.Table)

    assert trace.read_trace(grid, table, PARAMETERS) == (
        "the cone resistance holds too few numbers once the placeholders are taken out"
    )


def test_the_values_are_numbers_whatever_the_cells_are() -> None:
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *[[str(cell) for cell in row] for row in _rows()],
    ]

    made = _trace(grid)

    assert made.data.dtypes.tolist() == [pd.api.types.pandas_dtype("float64")] * 4
    assert made.data.to_numpy().tolist() == _rows()


def test_a_placeholder_written_in_the_unit_of_its_column_is_stored_as_empty() -> None:
    # -9999 MPa, written in a column of kilopascals.
    rows = _rows(fs=10.0, u=10.0)
    rows[0][2] = -9999000
    rows[0][3] = -9999000

    made = _trace([["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (kPa)"], *rows])

    assert math.isnan(made.data["fs"][0])
    assert math.isnan(made.data["u"][0])
    assert made.data["fs"][1] == pytest.approx(_rows()[1][2])
    assert made.judged == ""


def test_a_value_in_kilopascals_written_as_a_placeholder_in_megapascals_is_kept() -> (
    None
):
    # -7.752 is a placeholder of megapascals; in a column of kilopascals it is
    # a pore pressure of -0.007752 MPa.
    rows = _rows(fs=10.0, u=10.0)
    rows[4][3] = -7.752

    made = _trace([["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (kPa)"], *rows])

    assert made.data["u"][4] == pytest.approx(-0.007752)
    assert made.data["u"].notna().all()


def test_a_logger_s_placeholder_written_as_it_is_in_a_column_of_kilopascals() -> None:
    # A logger writes its placeholder as it is, whatever the unit of its column.
    rows = _rows(fs=10.0, u=10.0)
    for row, placeholder in enumerate((-9999, -8888, -7777)):
        rows[row][2] = rows[row][3] = placeholder

    made = _trace([["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (kPa)"], *rows])

    assert made.data[["fs", "u"]][:3].isna().all().all()
    assert made.data[["fs", "u"]][3:].notna().all().all()


@pytest.mark.parametrize(
    ("header", "column", "scale", "written"),
    [
        ("qc (bar)", 1, 10.0, -9999),
        ("qc (bar)", 1, 10.0, 9999),
        ("u2 (psi)", 3, 1 / 0.006894757, -9999),
        ("u2 (kPa)", 3, 1000.0, -777),
        ("u2 (kPa)", 3, 1000.0, -9999.0027),
        ("fs (kPa)", 2, 1000.0, -1944.2234),
    ],
)
def test_a_placeholder_written_as_it_is_is_empty_whatever_unit_its_column_states(
    header: str, column: int, scale: float, written: float
) -> None:
    headers = ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"]
    headers[column] = header
    rows = [[*row[:column], row[column] * scale, *row[column + 1 :]] for row in _rows()]
    rows[0][column] = written

    made = _trace([headers, *rows])

    name = ["Depth", "qc", "fs", "u"][column]
    assert math.isnan(made.data[name][0])
    assert made.data[name][1:].tolist() == pytest.approx(
        [row[column] for row in _rows()[1:]]
    )


@pytest.mark.parametrize("header", ["u2 (MPa)", "u2"])
def test_a_placeholder_of_megapascals_is_empty_where_the_column_is_of_megapascals(
    header: str,
) -> None:
    # -7.752 is a placeholder as a number of megapascals: so in a column that
    # states MPa, or no unit.
    rows = _rows()
    rows[4][3] = -7.752

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", header], *rows])

    assert math.isnan(made.data["u"][4])
    assert made.data["u"].isna().sum() == 1


def test_rows_sorted_as_text_are_put_in_order_of_depth() -> None:
    # A file written from a database that sorted the depths as text:
    # 0.2 ... 1.8, 10, 12, 2, 2.2, ...
    rows = [
        [round(0.2 * row, 1), 1.0 + row, 0.01 * row, 0.001 * row]
        for row in range(1, 61)
    ]
    as_text = sorted(rows, key=lambda row: str(row[0]))
    assert as_text != rows

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *as_text])

    assert made.data.to_numpy().tolist() == rows
    assert any(
        note.startswith("the rows were not in order of depth") for note in made.notes
    )


def test_rows_written_deepest_first_are_put_in_order_of_depth() -> None:
    made = _trace(
        [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *reversed(_rows())]
    )

    assert made.data.to_numpy().tolist() == _rows()


def test_rows_of_one_depth_keep_their_order() -> None:
    # Logged by time: several rows a depth.
    rows = [
        [row[0], row[1] + extra, row[2], row[3]]
        for row in _rows()
        for extra in (0.0, 0.5)
    ]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data.to_numpy().tolist() == rows
    assert made.notes == ()


def test_of_two_pushes_in_one_table_the_longer_is_the_trace() -> None:
    # A first push that was given up, then the sounding: one under the other.
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *_rows()[:10],
        *_rows(qc=2.0),
    ]

    made = _trace(grid)

    assert made.data.to_numpy().tolist() == _rows(qc=2.0)
    assert made.notes == (
        (
            "the table holds 2 soundings, one under the other: the longest is taken "
            "(30 of 40 rows)"
        ),
    )


def test_one_sounding_written_in_two_halves_is_put_together() -> None:
    # A sheet that lists the even centimetres and then the odd ones.
    rows = [
        [round(0.01 * row, 2), 1.0 + 0.01 * row, 0.01, 0.001 * row]
        for row in range(1, 121)
    ]
    written = [*rows[1::2], *rows[0::2]]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *written])

    assert made.data.to_numpy().tolist() == rows
    assert made.notes == ("the rows were not in order of depth (1 steps back)",)


def test_many_soundings_in_one_table_in_no_order_are_not_a_trace() -> None:
    # Six soundings one under the other: too many parts to choose one from.
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *[row for push in range(6) for row in _rows(qc=1.0 + push)],
    ]
    table = tables.find_table(grid, RULES)
    assert isinstance(table, tables.Table)

    assert trace.read_trace(grid, table, PARAMETERS) == (
        "the depths start again and again: the table holds several soundings"
    )


def test_a_push_that_goes_on_under_a_pre_drilled_hole_is_one_sounding() -> None:
    # The sounding is pushed to 0.2 m; then, through a hole drilled deeper, the
    # logger runs from the top again with placeholders for the cone and the
    # sleeve until the cone meets the ground at 0.4 m.
    rows = _rows()
    upper = rows[:10]
    in_the_hole = [[row[0], -9999, -9999, 0.001] for row in rows[:20]]
    lower = rows[20:]
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *upper,
        *in_the_hole,
        *lower,
    ]

    made = _trace(grid)

    # Both pushes, and no row that has neither cone resistance nor sleeve friction.
    assert made.data.to_numpy().tolist() == [*upper, *lower]
    assert made.notes == ()


def test_rows_at_negative_depths_among_positive_ones_are_left_out() -> None:
    above = [[round(-0.1 + 0.02 * row, 2), 0.0, 0.0, 0.0] for row in range(5)]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *above, *_rows()])

    assert made.data.to_numpy().tolist() == _rows()
    assert made.notes == ("5 rows at negative depths were left out",)


def test_rows_of_zeros_under_a_table_are_left_out() -> None:
    # A sheet filled to its last row with rows of zeros.
    padding = [[0.0, 0.0, 0.0, 0.0] for _ in range(50)]

    made = _trace(
        [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *_rows(), *padding]
    )

    assert made.data.to_numpy().tolist() == _rows()
    assert made.notes == ("50 rows of zeros under the table were left out",)


def test_the_notes_of_a_trace_are_in_the_order_of_its_steps() -> None:
    # Rows at negative depths are left out before the rows of zeros under the
    # table, and their notes come in that order.
    above = [[round(-0.1 + 0.02 * row, 2), 0.0, 0.0, 0.0] for row in range(5)]
    padding = [[0.0, 0.0, 0.0, 0.0] for _ in range(50)]

    made = _trace(
        [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *above, *_rows(), *padding]
    )

    assert made.data.to_numpy().tolist() == _rows()
    assert made.notes == (
        "5 rows at negative depths were left out",
        "50 rows of zeros under the table were left out",
    )


def test_a_row_written_twice_is_stored_once() -> None:
    rows = _rows()
    twice = [*rows[:12], rows[11], *rows[12:]]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *twice])

    assert made.data.to_numpy().tolist() == rows
    assert made.notes == ("1 rows that repeat another row were left out",)


def test_a_row_needs_a_cone_resistance_or_a_sleeve_friction() -> None:
    rows = _rows()
    rows[3] = [rows[3][0], None, None, None]
    rows[4] = [rows[4][0], "n/a", None, rows[4][3]]
    rows[5] = [rows[5][0], rows[5][1], None, None]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    # A row with a pore pressure alone is not a reading of the ground.
    assert len(made.data) == ROWS - 2
    assert made.data["Depth"].tolist()[3] == rows[5][0]
    assert math.isnan(made.data["fs"][3])
    assert made.data.index.tolist() == list(range(ROWS - 2))


def test_a_step_too_fine_for_metres_does_not_change_depths_that_are_said_to_be_metres() -> (
    None
):
    # Two millimetres a row: finer than a cone records, but nothing is undone
    # by multiplying them.
    rows = [
        [round(0.002 * row, 3), 1.0 + 0.01 * row, 0.01, 0.001] for row in range(1, 61)
    ]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["Depth"].tolist() == [row[0] for row in rows]
    assert made.judged == ""


def test_a_depth_a_hair_below_zero_is_zero() -> None:
    rows = _rows()
    rows.insert(0, [-0.0001, 0.5, 0.005, 0.001])

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["Depth"].tolist() == [0.0, *(row[0] for row in _rows())]
    assert made.notes == ()


def test_depths_rounded_until_many_rows_share_each_are_not_a_trace() -> None:
    # Depths divided by 100 and rounded: 200 rows at 5 depths.
    rows = [
        [
            round(0.01 * (row // 40), 2),
            1.0 + 0.01 * row,
            0.01 + 0.0001 * row,
            0.001 * row,
        ]
        for row in range(200)
    ]
    grid = [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows]
    table = tables.find_table(grid, RULES)
    assert isinstance(table, tables.Table)

    assert trace.read_trace(grid, table, PARAMETERS) == (
        "the depths repeat: 200 rows at 5 depths"
    )


def test_metres_under_a_header_that_says_millimetres() -> None:
    made = _trace([["Depth mm", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *_rows()])

    assert made.data["Depth"].tolist() == [row[0] for row in _rows()]
    assert made.stated == "Depth mm was converted from mm to m"
    assert made.judged == (
        "Depth was multiplied by 1000: its step is that of depths already in metres"
    )
    assert made.factors["depth"] == 1.0


def test_metres_under_a_header_that_says_centimetres_are_stored_as_written() -> None:
    made = _trace([["Depth (cm)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *_rows()])

    # Not divided by 100 and multiplied by 100 again, which changes them.
    assert made.data["Depth"].tolist() == [row[0] for row in _rows()]


def test_a_count_of_centimetres_under_a_header_that_says_metres() -> None:
    # The header says metres; the depths count centimetres: 1, 2, 3, ...
    rows = [[float(row), *reading[1:]] for row, reading in enumerate(_rows(), start=1)]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["Depth"].tolist() == [round(0.01 * row[0], 2) for row in rows]
    assert made.judged == "Depth was converted from cm to m"


def test_judged_depths_are_the_decimal_numbers_a_reader_expects() -> None:
    rows = [[1983 + row, *reading[1:]] for row, reading in enumerate(_rows())]

    made = _trace([["Depth", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["Depth"].tolist()[0] == 19.83


def _soft_ground(rows: int = 60) -> list[list[Any]]:
    """A sounding in soft clay below the water table, in metres and megapascals."""
    return [
        [
            round(0.1 * row, 2),
            round(0.3 + 0.01 * row, 4),
            round(0.002 + 0.00005 * row, 6),
            round(0.0098 * 0.1 * row + 0.05, 5),
        ]
        for row in range(1, rows + 1)
    ]


def _in_kilopascals(rows: list[list[Any]], *columns: int) -> list[list[Any]]:
    return [
        [value * 1000 if place in columns else value for place, value in enumerate(row)]
        for row in rows
    ]


def test_a_small_sleeve_friction_in_kilopascals_is_known_by_the_friction_ratio() -> (
    None
):
    # 2 to 5 kPa: too small for its size to say that it is not in megapascals,
    # but it would be many times the cone resistance.
    grid = [["Depth", "qc", "fs", "u2"], *_in_kilopascals(_soft_ground(), 2, 3)]

    made = _trace(grid)

    assert made.data.to_numpy() == pytest.approx(np.array(_soft_ground()))
    assert made.judged == (
        "fs was converted from kPa to MPa_AND_u was converted from kPa to MPa"
    )


def test_one_wild_value_does_not_change_the_unit_of_a_column() -> None:
    rows = _soft_ground()
    rows[10][1] = 9000.0
    rows[20][2] = 35.4
    rows[30][3] = 6666.19

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.judged == ""
    assert made.data.to_numpy().tolist() == rows


def test_values_that_cannot_be_in_the_unit_of_their_header_are_converted() -> None:
    # An AGS file that states megapascals over kilopascals.
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *_in_kilopascals(_soft_ground(), 2, 3),
    ]

    made = _trace(grid)

    assert made.data.to_numpy() == pytest.approx(np.array(_soft_ground()))
    assert made.judged == (
        "fs was converted from kPa to MPa_AND_u was converted from kPa to MPa"
    )
    too_large = "but its values are a thousand times too large for that"
    assert made.notes == (
        f"the header gives the sleeve friction in mpa, {too_large}",
        f"the header gives the pore pressure in mpa, {too_large}",
    )


def test_a_pore_pressure_near_zero_is_left_as_it_is() -> None:
    # Above the water table nothing says in which unit a pore pressure is.
    rows = [[row[0], row[1], row[2], 0.0005] for row in _soft_ground()]

    made = _trace([["Depth", "qc", "fs", "u2"], *rows])

    assert made.judged == ""


def test_a_column_with_too_few_readings_to_judge_is_left_as_it_is() -> None:
    rows = _in_kilopascals(_soft_ground(8), 2, 3)

    made = _trace([["Depth", "qc", "fs", "u2"], *rows])

    assert made.judged == ""


def test_a_pore_pressure_too_large_in_some_readings_is_kept_and_put_in_doubt() -> None:
    # Too few readings are impossible for the unit to be judged another, but
    # more than a pore pressure in megapascals should have.
    rows = _soft_ground()
    for row in rows[:6]:
        row[3] = 4.0

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.judged == ""
    assert made.data["u"].tolist() == [row[3] for row in rows]
    (note,) = made.notes
    assert note == (
        "the pore pressure is above what the water column and the cone resistance "
        "allow in 10% of its readings: its unit is in doubt"
    )


def test_a_sleeve_friction_in_kilopascals_that_reads_nothing_for_half_the_sounding() -> (
    None
):
    # In soft ground the sleeve reads next to nothing: more than half of the
    # column is too small to say anything of its unit.
    rows = _in_kilopascals(_soft_ground(), 2)
    for row in rows[:32]:
        row[2] = 0.05

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.judged == "fs was converted from kPa to MPa"
    assert made.data["fs"].tolist()[32:] == pytest.approx(
        [row[2] for row in _soft_ground()[32:]]
    )


def test_a_sleeve_friction_too_large_for_one_unit_and_too_small_for_the_other() -> None:
    # A hand-made sheet of a mechanical cone, whose column named for the
    # sleeve friction holds the difference of two gauge readings.
    rows = [[0.2 * row, 3.0 + 0.1 * row, 1.0 + 0.02 * row] for row in range(1, 31)]

    made = _trace([["Depth (m)", "Cone (MPa)", "Local friction (MPa)"], *rows])

    assert made.judged == ""
    assert made.data["fs"].tolist() == [row[2] for row in rows]
    assert made.notes == (
        (
            "the sleeve friction is too large beside the cone resistance to be in "
            "megapascals, and too small to be in kilopascals: its unit is in doubt"
        ),
    )


def test_a_sleeve_friction_in_kilopascals_that_is_small_in_soft_ground_and_large_in_stiff() -> (
    None
):
    # Next to nothing over the soft half, so that the readings too large for
    # megapascals are, by their median, barely as large as the cone
    # resistance; in the stiff half they are ten times it.
    rows = []
    for row in range(1, 101):
        soft = row <= 55
        qc = 0.8 if soft else 12.0
        fs_kpa = (0.3 if row <= 12 else 0.75) if soft else 120.0
        rows.append([round(0.02 * row, 2), qc, fs_kpa, 0.001])

    made = _trace([["Depth (m)", "qc (MPa)", "fs", "u2 (MPa)"], *rows])

    assert made.judged == "fs was converted from kPa to MPa"
    assert made.data["fs"].max() == pytest.approx(0.12)


def _above_the_water(fs_scale: float) -> list[list[Any]]:
    """A sounding above the water table, its pore pressure a fraction of a kPa.

    The pore pressure is written in kPa; the sleeve friction is multiplied by
    ``fs_scale`` (1000 for kPa).
    """
    return [
        [
            round(0.02 * row, 2),
            round(1.0 + 0.03 * row, 3),
            round(fs_scale * (0.01 + 0.0002 * row), 6),
            round(-0.5 + 0.02 * row, 3),
        ]
        for row in range(1, 61)
    ]


PORE_PRESSURE_AS_THE_FRICTION = (
    "the header gives the pore pressure no unit and the sleeve friction is in "
    "kilopascals: the pore pressure is taken to be in kilopascals too"
)


@pytest.mark.parametrize("fs_header", ["fs", "fs (kPa)"])
def test_a_pore_pressure_without_a_unit_beside_a_friction_in_kilopascals_is_in_kilopascals(
    fs_header: str,
) -> None:
    # A few tenths of a kPa pass the test of size as megapascals; the
    # sleeve friction of the same table, judged or stated, says kPa.
    rows = _above_the_water(1000.0)

    made = _trace([["Depth (m)", "qc (MPa)", fs_header, "U2"], *rows])

    assert made.data["u"].tolist() == pytest.approx([row[3] / 1000 for row in rows])
    assert made.data["fs"].tolist() == pytest.approx([row[2] / 1000 for row in rows])
    assert made.judged.endswith("u was converted from kPa to MPa")
    assert made.factors["u"] == 0.001
    assert PORE_PRESSURE_AS_THE_FRICTION in made.notes


@pytest.mark.parametrize(
    ("headers", "fs_scale"),
    [
        (["Depth (m)", "qc (MPa)", "fs", "U2"], 1.0),
        (["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (MPa)"], 1000.0),
    ],
)
def test_a_pore_pressure_beside_a_friction_in_megapascals_or_with_a_unit_stays(
    headers: list[str], fs_scale: float
) -> None:
    rows = _above_the_water(fs_scale)

    made = _trace([headers, *rows])

    assert made.data["u"].tolist() == [row[3] for row in rows]
    assert "u was converted" not in made.judged
    assert PORE_PRESSURE_AS_THE_FRICTION not in made.notes


@pytest.mark.parametrize(
    ("column", "written"),
    [
        (1, -9876),
        (2, -9876),
        (3, -9876),
        (2, -77770),
        (2, -7777.003),
        (2, -7776.9996),
    ],
)
def test_a_placeholder_of_a_logger_s_own_is_stored_as_empty(
    column: int, written: float
) -> None:
    # -9876 is one logger's placeholder in every column; the others are those
    # of the list written with noise in their last digits, or ten times over.
    rows = _rows()
    rows[0][column] = written

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    name = ["Depth", "qc", "fs", "u"][column]
    assert math.isnan(made.data[name][0])
    assert made.data[name][1:].tolist() == [row[column] for row in _rows()[1:]]


@pytest.mark.parametrize(
    ("header", "column", "scale", "written", "stored"),
    [
        # -9.999 as a 32-bit number: the placeholder in a column of MPa.
        ("fs (MPa)", 2, 1.0, float(np.float32(-9.999)), None),
        ("u2 (MPa)", 3, 1.0, float(np.float32(-8.888)), None),
        ("u2 (kPa)", 3, 1000.0, float(np.float32(-9999.0027)), None),
        # One of the five of MPa, in a column of kPa: a reading, as -9.999 is.
        ("u2 (kPa)", 3, 1000.0, float(np.float32(-9.999)), -0.00999899959564209),
    ],
)
def test_a_placeholder_kept_in_single_precision_is_the_placeholder(
    header: str, column: int, scale: float, written: float, stored: float | None
) -> None:
    # A workbook that keeps its numbers in 32 bits writes -9.999 as
    # -9.99899959564209.
    headers = ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"]
    headers[column] = header
    rows = [[*row[:column], row[column] * scale, *row[column + 1 :]] for row in _rows()]
    rows[0][column] = written

    made = _trace([headers, *rows])

    name = ["Depth", "qc", "fs", "u"][column]
    if stored is None:
        assert math.isnan(made.data[name][0])
    else:
        assert made.data[name][0] == pytest.approx(stored)
    assert made.data[name][1:].tolist() == pytest.approx(
        [row[column] for row in _rows()[1:]]
    )


_TOP = 5


def _with_a_cone_placeholder_at_the_top(
    fs: list[float], u: list[float]
) -> list[list[Any]]:
    """Rows of a sounding whose top rows write the cone's -9999, with these
    frictions and pore pressures."""
    rows = _rows()
    for row in range(_TOP):
        rows[row][1:] = [-9999, fs[row], u[row]]
    return rows


def test_on_a_cone_placeholder_s_row_a_placeholder_s_size_is_a_placeholder() -> None:
    # The logger's "no reading" in each channel's own scale: qc -9999, fs and
    # u2 9.999 MPa. Those rows then hold nothing and are not stored.
    rows = _with_a_cone_placeholder_at_the_top([9.999] * _TOP, [9.999] * _TOP)

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data.to_numpy().tolist() == _rows()[_TOP:]


@pytest.mark.parametrize(
    ("fs", "u"),
    [
        # A friction that varies like the sleeve's readings.
        ([0.011, 0.012, 0.0125, 0.013, 0.0128], [0.001] * _TOP),
        # Zeros written where the cone wrote its placeholder.
        ([0.0] * _TOP, [0.0] * _TOP),
    ],
)
def test_on_a_cone_placeholder_s_row_other_values_are_kept(
    fs: list[float], u: list[float]
) -> None:
    rows = _with_a_cone_placeholder_at_the_top(fs, u)

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data["fs"].tolist()[:_TOP] == fs
    assert made.data["qc"][:_TOP].isna().all()


# -9.876 is not listed, but it is the thousandth of the listed -9876: on a
# cone placeholder's row, its size, of either sign, is a placeholder too.
@pytest.mark.parametrize(
    ("fs", "u"),
    [
        # Both: the rows then hold nothing and are not stored.
        ([-9.876] * _TOP, [-9.876] * _TOP),
        # A friction that varies like the sleeve's readings, and a pore
        # pressure of that size.
        ([0.011, 0.012, 0.0125, 0.013, 0.0128], [-9.876] * _TOP),
    ],
)
def test_on_a_cone_placeholder_s_row_a_negative_placeholder_s_size_is_a_placeholder(
    fs: list[float], u: list[float]
) -> None:
    rows = _with_a_cone_placeholder_at_the_top(fs, u)

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    if fs[0] < 0:
        assert made.data.to_numpy().tolist() == _rows()[_TOP:]
    else:
        assert made.data["fs"].tolist()[:_TOP] == fs
        assert made.data["u"][:_TOP].isna().all()


def test_a_placeholder_s_size_beside_a_cone_resistance_is_a_reading() -> None:
    # 9.999 MPa is a cone resistance of many soundings, and can be a pore
    # pressure.
    rows = _rows()
    rows[0][1:] = [9.999, 0.05, 9.999]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert made.data.iloc[0].tolist() == [rows[0][0], 9.999, 0.05, 9.999]
