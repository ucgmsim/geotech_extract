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
SAME_DEPTH = "the depths do not change from row to row"

# A depth this little below zero is the surface.
_A_HAIR = 0.005
# A table of at most this many parts whose depths each go down from the top
# may hold several soundings; of more parts, it is one sounding out of order.
_MOST_SOUNDINGS_IN_A_TABLE = 5
# The parts are soundings of their own if, put in order of depth together,
# more than this share of the rows stand at a depth another part had, or
# the step between the depths falls below this share of the step of a part.
_MOST_DEPTHS_MET_AGAIN = 0.1
_CLOSER_STEP = 0.6
# Depths that are met by more rows than this each, on average, have been
# rounded: a sounding logged by time has two to four rows a depth.
_MOST_ROWS_A_DEPTH = 10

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


def _too_large_for_megapascals(
    quantity: str, data: pd.DataFrame, rules: Mapping[str, Any]
) -> float | None:
    """Say how much of a column cannot be in megapascals.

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
    float or None
        The share of the readings that are too large: for the cone
        resistance, above what a cone can measure; for the sleeve friction,
        more than a share of the cone resistance that no friction ratio
        reaches; for the pore pressure, above the water column to the
        surface, a margin and an excess that goes with the cone resistance.
        None where too few readings can be judged.
    """
    depth, qc = data["Depth"].to_numpy(), data["qc"].to_numpy()
    values = data[COLUMN_OF[quantity]].to_numpy()
    if quantity == "qc":
        use = np.isfinite(values)
        too_large = values[use] > rules["max_plausible_qc_mpa"]
    elif quantity == "fs":
        use = np.isfinite(values) & (qc > rules["min_qc_for_friction_ratio_mpa"])
        too_large = values[use] / qc[use] > rules["max_friction_ratio"]
    else:
        use = np.isfinite(values) & (qc > 0)
        bound = (
            depth[use] * rules["water_mpa_per_m"]
            + rules["pore_pressure_margin_mpa"]
            + rules["pore_pressure_per_qc"]
            * np.minimum(qc[use], rules["pore_pressure_qc_cap_mpa"])
        )
        too_large = np.abs(values[use]) > bound
    if use.sum() < rules["min_rows"]:
        return None
    return float(np.mean(too_large))


def _in_megapascals(
    data: pd.DataFrame, table: Table, rules: Mapping[str, Any]
) -> tuple[pd.DataFrame, list[str], list[str], dict[str, float]]:
    """Bring the pressures that are in kilopascals to megapascals.

    Parameters
    ----------
    data : pd.DataFrame
        The trace, its depths in metres and its pressures as their header
        states them, or taken to be in megapascals.
    table : Table
        The table, for the columns it has and the units they state.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).

    Returns
    -------
    tuple[pd.DataFrame, list[str], list[str], dict[str, float]]
        The trace; the conversions made; notes for the report, where a
        header's unit is overruled or a unit is in doubt; and what each
        converted column was multiplied by.
    """
    data = data.copy()
    judged: list[str] = []
    notes: list[str] = []
    factors: dict[str, float] = {}

    def convert(quantity: str) -> None:
        name = COLUMN_OF[quantity]
        unit = table.columns[quantity].unit
        if unit is not None:
            notes.append(
                f"the header gives the {_ALL_WORDS[quantity]} in {unit}, but its "
                "values are a thousand times too large for that"
            )
        data[name] = data[name] / 1000.0
        factors[quantity] = 0.001
        judged.append(f"{name} was converted from kPa to MPa")

    # Cone resistance: by its size.
    held = data["qc"].dropna().to_numpy()
    beyond = _too_large_for_megapascals("qc", data, rules)
    if beyond is not None and (
        np.mean(held > rules["qc_kpa_threshold"])
        > rules["max_share_above_qc_kpa_threshold"]
        or beyond > rules["max_share_above_plausible_qc"]
    ):
        convert("qc")

    # Sleeve friction: by its ratio to the cone resistance. Where much of it
    # is too large for megapascals, it is in kilopascals if those readings
    # would then be a friction ratio; if they would be too small for one, the
    # column is something else and is left as it is.
    share = _too_large_for_megapascals("fs", data, rules)
    if share is not None and share > rules["max_share_above_friction_ratio"]:
        qc, fs = data["qc"].to_numpy(), data["fs"].to_numpy()
        use = np.isfinite(fs) & (qc > rules["min_qc_for_friction_ratio_mpa"])
        ratios = fs[use] / qc[use]
        ratios = ratios[ratios > rules["max_friction_ratio"]]
        if np.median(ratios) >= rules["least_friction_ratio_of_kpa"]:
            convert("fs")
        else:
            notes.append(
                "the sleeve friction is too large beside the cone resistance to be "
                "in megapascals, and too small to be in kilopascals: its unit is "
                "in doubt"
            )
    elif share is not None and share > rules["share_above_friction_ratio_in_doubt"]:
        notes.append(
            "the sleeve friction is more than a friction ratio allows in "
            f"{share:.0%} of its readings: its unit is in doubt"
        )

    # Pore pressure: by the water column and the cone resistance.
    if "u" in table.columns:
        share = _too_large_for_megapascals("u", data, rules)
        if share is not None and share > rules["max_share_above_pore_pressure_bound"]:
            convert("u")
            share = _too_large_for_megapascals("u", data, rules)
        if (
            share is not None
            and share > rules["share_above_pore_pressure_bound_in_doubt"]
        ):
            notes.append(
                "the pore pressure is above what the water column and the cone "
                f"resistance allow in {share:.0%} of its readings: its unit is in doubt"
            )
    return data, judged, notes, factors


def _one_sounding_in_order(data: pd.DataFrame) -> tuple[pd.DataFrame, str | None]:
    """Put the rows of a trace in order of depth.

    Files written from a database have their depths sorted as text (0.2, 10,
    12, 2, ...) or in no order; some sheets are written deepest first. Those
    are put in order. A table of a few parts whose depths each go down from
    the top is another thing: several pushes, one under the other.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table, in its order.

    Returns
    -------
    tuple[pd.DataFrame, str | None]
        The rows in order of depth, rows of one depth in the order of the
        table; or, of a table that holds several soundings, the rows of the
        longest. With a note if the rows were not in order.
    """
    depths = data["Depth"].to_numpy()
    back = np.flatnonzero(np.diff(depths) < 0)
    if len(back) == 0:
        return data, None
    ordered = data.sort_values("Depth", kind="stable").reset_index(drop=True)
    in_order = f"the rows were not in order of depth ({len(back)} steps back)"
    runs = np.split(np.arange(len(depths)), back + 1)
    if len(runs) > _MOST_SOUNDINGS_IN_A_TABLE:
        return ordered, in_order
    # Parts of one sounding fit together: put in order, no depth is met
    # twice and the step is that of each part. Parts that are soundings of
    # their own meet the same depths again, or stand between each other's.
    sorted_depths = ordered["Depth"].to_numpy()
    met_again = int((np.diff(sorted_depths) == 0).sum()) - int(
        (np.diff(depths) == 0).sum()
    )
    in_parts = np.concatenate([np.diff(depths[run]) for run in runs])
    in_parts, together = in_parts[in_parts > 0], np.diff(sorted_depths)
    together = together[together > 0]
    closer = (
        len(in_parts) > 0
        and len(together) > 0
        and np.median(together) < _CLOSER_STEP * np.median(in_parts)
    )
    if met_again <= _MOST_DEPTHS_MET_AGAIN * len(depths) and not closer:
        return ordered, in_order
    longest = max(runs, key=len)
    note = (
        f"the table holds {len(runs)} soundings, one under the other: the longest "
        f"is taken ({len(longest)} of {len(depths)} rows)"
    )
    return data.iloc[longest].reset_index(drop=True), note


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
        once the placeholders are taken out, or its depths do not change or
        are met by too many rows each.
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
    factors = {quantity: 1.0 for quantity in table.columns}

    # Depths written negative are depths; a few negative ones before the
    # others are readings taken above the ground.
    negative = data["Depth"] < 0
    if negative.sum() > (data["Depth"] != 0).sum() / 2:
        data["Depth"] = data["Depth"].abs()
        notes.append(NEGATIVE_DEPTHS)
    elif negative.any():
        data.loc[negative & (data["Depth"] > -_A_HAIR), "Depth"] = 0.0
        above = data["Depth"] < 0
        if above.any():
            data = data[~above].reset_index(drop=True)
            notes.append(
                f"{int(above.sum())} rows above the ground (negative depths) were left out"
            )

    stated: list[str] = []
    for quantity in _MEASURED:
        column = table.columns.get(quantity)
        if column is None or column.unit is None or column.factor in (None, 1.0):
            continue
        name = COLUMN_OF[quantity]
        data[name] = _scaled(data[name], column.factor)
        factors[quantity] = column.factor
        unit = _WRITTEN.get(column.unit, column.unit)
        stated.append(f"{column.header} was converted from {unit} to MPa")

    # A placeholder may be written in the unit of its column: -9999 MPa as
    # -9999000 in a column of kilopascals.
    measured = [COLUMN_OF[quantity] for quantity in _MEASURED]
    data[measured] = data[measured].where(~data[measured].isin(placeholders))
    data = data[data[measured].notna().any(axis=1)]
    # A sheet filled to its last row with one row says that row once.
    repeats = data.duplicated()
    if repeats.any():
        data = data[~repeats]
        notes.append(f"{int(repeats.sum())} rows that repeat another row were left out")
    data, note = _one_sounding_in_order(data.reset_index(drop=True))
    if note is not None:
        notes.append(note)

    # The depths: the unit their header states, then what their step says,
    # stated or not (a count of centimetres stands under headers that say
    # metres).
    judged: list[str] = []
    depth_column = table.columns["depth"]
    stated_factor = depth_column.factor if depth_column.unit is not None else None
    as_stated = data["Depth"]
    if stated_factor not in (None, 1.0):
        as_stated = _scaled(data["Depth"], stated_factor)
        unit = _WRITTEN.get(depth_column.unit or "", depth_column.unit)
        stated.insert(0, f"{depth_column.header} was converted from {unit} to m")
    scale = depth_scale.depth_factor(as_stated, parameters.depth_scale)
    if stated_factor is not None and math.isclose(scale * stated_factor, 1.0):
        # The step says that the depths were in metres all along: they are
        # stored as written, not divided and multiplied back.
        if scale != 1.0:
            judged.append(f"Depth {depth_scale.NOTES[scale]}")
    else:
        data["Depth"] = as_stated
        factors["depth"] = 1.0 if stated_factor is None else stated_factor
        if scale != 1.0 and (stated_factor is not None or scale < 1.0):
            data["Depth"] = _scaled(as_stated, scale)
            factors["depth"] *= scale
            judged.append(f"Depth {depth_scale.NOTES[scale]}")

    # Readings can be placed only by depths that change, and not by depths
    # rounded until many rows share each.
    different = data["Depth"].nunique()
    if different == 1:
        return SAME_DEPTH
    if different <= parameters.min_num_data_points_per_column:
        return f"the table holds only {different} depths"
    if len(data) > _MOST_ROWS_A_DEPTH * different:
        return f"the depths repeat: {len(data)} rows at {different} depths"
    for quantity, words in _WORDS.items():
        held = data[COLUMN_OF[quantity]].count()
        if held <= parameters.min_num_data_points_per_column:
            return (
                f"the {words} holds too few numbers once the placeholders are taken out"
            )

    data, converted, doubts, by = _in_megapascals(
        data, table, parameters.unit_judgement
    )
    judged.extend(converted)
    notes.extend(doubts)
    for quantity, factor in by.items():
        factors[quantity] *= factor
    return Trace(
        data, "_AND_".join(stated), "_AND_".join(judged), factors, tuple(notes)
    )
