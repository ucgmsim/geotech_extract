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


def test_rows_without_a_measurement_are_left_out() -> None:
    rows = _rows()
    rows[3] = [rows[3][0], None, None, None]
    rows[4] = [rows[4][0], "n/a", None, rows[4][3]]

    made = _trace([["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *rows])

    assert len(made.data) == ROWS - 1
    assert made.data["Depth"].tolist()[3] == rows[4][0]
    assert math.isnan(made.data["qc"][3])
    assert made.data.index.tolist() == list(range(ROWS - 1))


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


def test_a_table_whose_depths_start_again_is_not_one_trace() -> None:
    grid = [["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"], *_rows(), *_rows(qc=2.0)]
    table = tables.find_table(grid, RULES)
    assert isinstance(table, tables.Table)

    assert trace.read_trace(grid, table, PARAMETERS) == (
        "the depths start again: the table holds more than one sounding"
    )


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
