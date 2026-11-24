"""Make the trace of a sounding from its table.

The cells of the table's columns become numbers in metres and megapascals.
A unit that the header states is applied. Relations that hold for any soil
then say whether the values are in the unit they are taken to be in: the
step between the depths, the size of the cone resistance, the friction ratio
and the pore pressure a water column can give.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from geotech_extract.cpt import depth_scale
from geotech_extract.cpt.tables import Grid, Table, number
from geotech_extract.parameters import CptParameters

COLUMN_OF = {"depth": "Depth", "qc": "qc", "fs": "fs", "u": "u"}
"""The column of a trace that holds each quantity."""

NEGATIVE_DEPTHS = "depths were written negative"
STARTS_AGAIN = "the depths start again: the table holds more than one sounding"
SAME_DEPTH = "the depths do not change from row to row"

# Rows out of order are put in order of depth: files written from a database
# have their depths sorted as text (0.2, 10, 12, 2, ...) or in no order. If
# more than this share of the rows then stand at a depth that another part of
# the table already had, the table is two soundings, one under the other.
_MOST_DEPTHS_MET_AGAIN = 0.1

_MEASURED = ("qc", "fs", "u")
_WORDS = {"qc": "cone resistance", "fs": "sleeve friction"}
_ALL_WORDS = {**_WORDS, "u": "pore pressure"}
# How a unit is written in the notes of a trace.
_WRITTEN = {
    "mpa": "MPa",
    "kpa": "kPa",
    "pa": "Pa",
    "mn/m2": "MN/m2",
    "kn/m2": "kN/m2",
    "n/mm2": "N/mm2",
}


@dataclass(frozen=True)
class Trace:
    """The trace of a sounding.

    Attributes
    ----------
    data : pd.DataFrame
        The columns ``Depth`` in metres and ``qc``, ``fs`` and ``u`` in
        megapascals, a row for each depth of the table that has a
        measurement, in order of depth; rows of one depth in the order of
        the table.
    stated : str
        The conversions made because the header states a unit, joined with
        ``_AND_``.
    judged : str
        The conversions made because the values say that they are not in
        metres or megapascals, joined likewise.
    factors : Mapping[str, float]
        For each quantity that has a column, what its values were multiplied
        by.
    notes : tuple[str, ...]
        What else the report of the sheets should say of the trace.
    """

    data: pd.DataFrame
    stated: str
    judged: str
    factors: Mapping[str, float]
    notes: tuple[str, ...]


def _scaled(values: pd.Series, factor: float) -> pd.Series:
    """Multiply values by a factor, dividing where the factor is one over a whole.

    Parameters
    ----------
    values : pd.Series
        The values.
    factor : float
        What brings them to metres or megapascals.

    Returns
    -------
    pd.Series
        The values in metres or megapascals. A factor like 0.001 is applied
        as a division by 1000, which gives the decimal number a reader
        expects where a multiplication does not.
    """
    inverse = 1.0 / factor
    if inverse > 1.0 and math.isclose(inverse, round(inverse), rel_tol=1e-12):
        return values / round(inverse)
    return values * factor


def _is_in_kilopascals(
    quantity: str, data: pd.DataFrame, rules: Mapping[str, Any]
) -> bool:
    """Judge whether a column taken to be in megapascals is in kilopascals.

    The judgement rests on what holds for any soil, and on the whole column:
    a single wild value decides nothing.

    Parameters
    ----------
    quantity : str
        ``qc``, ``fs`` or ``u``.
    data : pd.DataFrame
        The trace, its depths in metres. To judge the sleeve friction and
        the pore pressure, its cone resistance must be in megapascals.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).

    Returns
    -------
    bool
        For the cone resistance: True if most of it is above what a cone
        resistance in megapascals can be, or more than a few of its readings
        above what a cone can measure. For the sleeve friction: True if its median
        ratio to the cone resistance is above what a friction ratio can be.
        For the pore pressure: True if more than a share of its readings is
        above the water column to the surface, a margin and an excess that
        goes with the cone resistance. False where too few readings can be
        judged.
    """
    qc = data["qc"].to_numpy()
    values = data[COLUMN_OF[quantity]].to_numpy()
    if quantity == "qc":
        held = values[np.isfinite(values)]
        if len(held) < rules["min_rows"]:
            return False
        above = np.mean(held > rules["qc_kpa_threshold"])
        beyond = np.mean(held > rules["max_plausible_qc_mpa"])
        return bool(
            above > rules["max_share_above_qc_kpa_threshold"]
            or beyond > rules["max_share_above_plausible_qc"]
        )
    if quantity == "fs":
        use = (qc > rules["min_qc_for_friction_ratio_mpa"]) & (values > 0)
        if use.sum() < rules["min_rows"]:
            return False
        return bool(np.median(values[use] / qc[use]) > rules["max_friction_ratio"])
    share = _share_above_the_pore_pressure_bound(data, rules)
    return share is not None and share > rules["max_share_above_pore_pressure_bound"]


def _share_above_the_pore_pressure_bound(
    data: pd.DataFrame, rules: Mapping[str, Any]
) -> float | None:
    """Say how much of a pore pressure is more than a pore pressure can be.

    Parameters
    ----------
    data : pd.DataFrame
        The trace, in metres and megapascals.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).

    Returns
    -------
    float or None
        The share of the readings above the water column to the surface, a
        margin and an excess that goes with the cone resistance; None where
        too few readings can be judged.
    """
    depth, qc, u = (data[name].to_numpy() for name in ("Depth", "qc", "u"))
    use = np.isfinite(u) & (qc > 0)
    if use.sum() < rules["min_rows"]:
        return None
    bound = (
        depth[use] * rules["water_mpa_per_m"]
        + rules["pore_pressure_margin_mpa"]
        + rules["pore_pressure_per_qc"]
        * np.minimum(qc[use], rules["pore_pressure_qc_cap_mpa"])
    )
    return float(np.mean(np.abs(u[use]) > bound))


def read_trace(grid: Grid, table: Table, parameters: CptParameters) -> Trace | str:
    """Make the trace of a table.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    table : Table
        The table of the sounding found in it.
    parameters : CptParameters
        The parameters; their placeholders for a missing value, their fewest
        numbers a column must hold and their thresholds for judging the
        depth scale and the units of the pressures are used.

    Returns
    -------
    Trace or str
        The trace; or why there is none: too little is left of the table
        once the placeholders are taken out, its depths do not change, or
        they start again.
    """
    placeholders = {
        float(value) for value in parameters.known_missing_value_placeholders
    }

    def value(row: int, quantity: str) -> float:
        column = table.columns.get(quantity)
        if column is None or column.index >= len(grid[row]):
            return math.nan
        read = number(grid[row][column.index])
        return math.nan if read is None or read in placeholders else read

    rows = []
    for row in table.data_rows:
        values = [value(row, quantity) for quantity in COLUMN_OF]
        if not math.isnan(values[0]):
            rows.append(values)
    data = pd.DataFrame(rows, columns=list(COLUMN_OF.values()), dtype=float)

    notes: list[str] = []
    if (data["Depth"] < 0).any():
        data["Depth"] = data["Depth"].abs()
        notes.append(NEGATIVE_DEPTHS)

    factors = {quantity: 1.0 for quantity in table.columns}
    stated: list[str] = []
    for quantity, column in table.columns.items():
        if column.factor is None or column.factor == 1.0 or column.unit is None:
            continue
        name = COLUMN_OF[quantity]
        data[name] = _scaled(data[name], column.factor)
        factors[quantity] = column.factor
        target = "m" if quantity == "depth" else "MPa"
        unit = _WRITTEN.get(column.unit, column.unit)
        stated.append(f"{column.header} was converted from {unit} to {target}")

    # A placeholder may be written in the unit of its column: -9999 MPa as
    # -9999000 in a column of kilopascals.
    measured = [COLUMN_OF[quantity] for quantity in _MEASURED]
    data[measured] = data[measured].where(~data[measured].isin(placeholders))
    data = data[data[measured].notna().any(axis=1)].reset_index(drop=True)
    # Readings can be placed only by depths that change.
    different = data["Depth"].nunique()
    if different == 1:
        return SAME_DEPTH
    if different <= parameters.min_num_data_points_per_column:
        return f"the table holds only {different} depths"
    for quantity, words in _WORDS.items():
        held = data[COLUMN_OF[quantity]].count()
        if held <= parameters.min_num_data_points_per_column:
            return (
                f"the {words} holds too few numbers once the placeholders are taken out"
            )

    judged: list[str] = []
    thresholds = parameters.infer_wrong_units_thresholds
    factor = depth_scale.depth_factor(data["Depth"], thresholds)
    if factor != 1.0:
        data["Depth"] = data["Depth"] * factor
        factors["depth"] *= factor
        judged.append(f"Depth {depth_scale.NOTES[factor]}")
    for quantity in _MEASURED:
        if quantity not in table.columns:
            continue
        if not _is_in_kilopascals(quantity, data, parameters.unit_judgement):
            continue
        name = COLUMN_OF[quantity]
        column = table.columns[quantity]
        if column.unit is not None:
            notes.append(
                f"the header gives the {_ALL_WORDS[quantity]} in {column.unit}, but "
                "its values are a thousand times too large for that"
            )
        data[name] = data[name] / 1000.0
        factors[quantity] *= 0.001
        judged.append(f"{name} was converted from kPa to MPa")

    if "u" in table.columns:
        doubtful = _share_above_the_pore_pressure_bound(data, parameters.unit_judgement)
        in_doubt = parameters.unit_judgement["share_above_pore_pressure_bound_in_doubt"]
        if doubtful is not None and doubtful > in_doubt:
            notes.append(
                "the pore pressure is above what the water column and the cone "
                f"resistance allow in {doubtful:.0%} of its readings: its unit is in doubt"
            )

    depths = data["Depth"].to_numpy()
    steps_back = int((np.diff(depths) < 0).sum())
    if steps_back:
        repeated_before = int((np.diff(depths) == 0).sum())
        data = data.sort_values("Depth", kind="stable").reset_index(drop=True)
        repeated = int((np.diff(data["Depth"].to_numpy()) == 0).sum())
        if repeated - repeated_before > _MOST_DEPTHS_MET_AGAIN * len(data):
            return STARTS_AGAIN
        notes.append(f"the rows were not in order of depth ({steps_back} steps back)")
    return Trace(
        data, "_AND_".join(stated), "_AND_".join(judged), factors, tuple(notes)
    )
