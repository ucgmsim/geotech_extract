"""Make the trace of a sounding from its table.

The cells of the table's columns become numbers in metres and megapascals.
A unit that the header states is applied. Relations that hold for any soil
then say whether the values are in the unit they are taken to be in: the
step between the depths, the size of the cone resistance, the friction ratio
and the pore pressure a water column can give.

Where it sits in a run: ``record._read_sheet`` calls :func:`read_trace` with
the table that ``tables.find_table`` found in a sheet. It asks
``depth_scale.depth_factor`` what multiplies the depths to give metres. The
trace it gives is stored in ``results/cpt_trace/``, and what it judged and
noted goes to the report of the sheets.

When you would change it: when a sheet gives a table, but its trace is
wrong or refused (a placeholder that is not known, a unit judged wrongly).

Be careful: most thresholds of the judgements are settings, in
``resources/defaults.toml`` (``depth_scale``, ``unit_judgement`` and the
placeholders). Five are constants of this file, each with a comment that
says where it comes from: ``_A_HAIR``, ``_MOST_DEPTHS_MET_AGAIN``,
``_MOST_SOUNDINGS_IN_A_TABLE``, ``_MOST_ROWS_A_DEPTH`` and the ``rel_tol``
of ``_scaled``. ``_PLACEHOLDERS_OF_MEGAPASCALS`` must follow the list of
placeholders. Any change here changes stored traces and stored words:
compare the results before and after.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from geotech_extract.cells import cell_at
from geotech_extract.cpt import depth_scale, names
from geotech_extract.cpt.tables import SAME_DEPTH, Column, Grid, Table, number
from geotech_extract.parameters import CptParameters

COLUMN_OF = {"depth": "Depth", "qc": "qc", "fs": "fs", "u": "u"}
"""The column of a trace that holds each quantity."""

NEGATIVE_DEPTHS = "depths were written negative"
STARTS_AGAIN = "the depths start again and again: the table holds several soundings"
NO_READINGS = "no row holds a cone resistance or a sleeve friction"
PORE_PRESSURE_AS_THE_FRICTION = (
    "the header gives the pore pressure no unit and the sleeve friction is in "
    "kilopascals: the pore pressure is taken to be in kilopascals too"
)

# A depth this little below zero is the surface. It is in the unit of the
# sheet, before any conversion: the depths are compared with it as written.
# Set by hand in commit 444e01b; no study is recorded.
_A_HAIR = 0.005
# The parts of a table are soundings of their own if, put in order of depth
# together, more than this share of the rows stand at a depth that another
# part had. Of at most this many such soundings the longest is taken; a
# table of more is not read. The share was set by hand in commit c7da437.
# The count came in commit 444e01b, where a table of more parts was read as
# one sounding out of order; commit f208afa refused such a table again,
# after records 5447, 24174 and 22456 had each stored two soundings as one.
# No study of the values is recorded.
_MOST_DEPTHS_MET_AGAIN = 0.1
_MOST_SOUNDINGS_IN_A_TABLE = 5
# Depths that are met by more rows than this each, on average, have been
# rounded: a sounding logged by time has two to four rows a depth. The rule
# came in commit 444e01b, against AGS files whose depths were divided by 100,
# with 10 rows; commit f208afa set it to 6. Both set by hand; no study is
# recorded.
_MOST_ROWS_A_DEPTH = 6

_MEASURED = ("qc", "fs", "u")
# The placeholders of the packaged list that are placeholders only as numbers
# of megapascals. Written as they are in a column whose header states another
# unit, they are readings: -7.752 kPa is a pore pressure, also where a user
# lists one again. Every other value of the list, and any other a user adds, is
# a placeholder as written in every column. The list is
# known_missing_value_placeholders in resources/defaults.toml: a value added
# there that is a placeholder only in megapascals must be added here too.
_PLACEHOLDERS_OF_MEGAPASCALS = frozenset({-9.999, -8.888, -7.7777, -7.777, -7.752})
_WORDS = {"qc": "cone resistance", "fs": "sleeve friction"}
_ALL_WORDS = {**_WORDS, "u": "pore pressure"}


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


def with_single_precision(values: Iterable[float]) -> set[float]:
    """Give each value together with its 32-bit form.

    Some workbooks keep their numbers in 32 bits, so that a placeholder
    must also be matched in that form.

    Parameters
    ----------
    values : Iterable[float]
        The values.

    Returns
    -------
    set[float]
        Each value and the 32-bit number nearest it: a workbook that keeps
        its numbers in 32 bits writes -9.999 as -9.99899959564209.
    """
    forms = set()
    for value in values:
        forms.add(float(value))
        forms.add(float(np.float32(value)))
    return forms


# Hinted Any: the union pd.Series | float and a type variable of the two fail ty.
def _scaled(values: Any, factor: float) -> Any:
    """Multiply values by a factor, dividing where the factor is one over a whole.

    Parameters
    ----------
    values : pd.Series or float
        The values of a column, or one value.
    factor : float
        What brings them to metres or megapascals.

    Returns
    -------
    pd.Series or float
        The values in metres or megapascals, a column for a column and a
        number for a number. A factor like 0.001 is applied as a division
        by 1000, which gives the decimal number a reader expects where a
        multiplication does not.
    """
    inverse = 1.0 / factor
    # rel_tol is tight: it allows for the rounding error of the division
    # 1.0 / factor only. So the inverse of 0.001 is taken as 1000, and that
    # of 0.3048 (feet) is not a whole number. Set by hand in commit c7da437;
    # no study is recorded.
    if inverse > 1.0 and math.isclose(inverse, round(inverse), rel_tol=1e-12):
        return values / round(inverse)
    return values * factor


def _stated_factor(column: Column) -> float:
    """Give the factor of the unit that a column's header states.

    Parameters
    ----------
    column : Column
        A column of the table.

    Returns
    -------
    float
        What brings a value in the unit the header states to metres or
        megapascals; 1.0 where the header states no unit.
    """
    if column.unit is not None and column.factor is not None:
        return column.factor
    return 1.0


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


@dataclass(frozen=True)
class _InMegapascals:
    """The trace with its pressures in megapascals, and what was judged on the way.

    The three steps of :func:`_in_megapascals` add to the lists and to the
    mapping, and change the columns of ``data``, as they judge each pressure.

    Attributes
    ----------
    data : pd.DataFrame
        The trace.
    judged : list[str]
        The conversions made, in the order cone resistance, sleeve friction,
        pore pressure.
    notes : list[str]
        Notes for the report, where a header's unit is overruled or a unit
        is in doubt.
    factors : dict[str, float]
        What each converted column was multiplied by.
    """

    data: pd.DataFrame
    judged: list[str]
    notes: list[str]
    factors: dict[str, float]


def _divide_by_1000(found: _InMegapascals, table: Table, quantity: str) -> None:
    """Bring a column of pressures from kilopascals to megapascals.

    The column of ``found.data`` is divided by 1000. ``found.judged`` gets
    the note of the conversion and ``found.factors`` the factor 0.001. Where
    the header states a unit, ``found.notes`` first gets a note that the
    values overrule it.

    Parameters
    ----------
    found : _InMegapascals
        The trace and what was judged so far. It is changed in place.
    table : Table
        The table, for the unit that the column's header states.
    quantity : str
        ``qc``, ``fs`` or ``u``.
    """
    name = COLUMN_OF[quantity]
    unit = table.columns[quantity].unit
    if unit is not None:
        found.notes.append(
            f"the header gives the {_ALL_WORDS[quantity]} in {unit}, but its "
            "values are a thousand times too large for that"
        )
    found.data[name] = found.data[name] / 1000.0
    found.factors[quantity] = 0.001
    found.judged.append(f"{name} {names.conversion_note('kpa', 'MPa')}")


def _in_kilopascals(found: _InMegapascals, table: Table, quantity: str) -> bool:
    """Say whether a column is in kilopascals, by its header or by its values.

    Parameters
    ----------
    found : _InMegapascals
        The trace and what was judged so far.
    table : Table
        The table, for the unit that the column's header states.
    quantity : str
        ``qc``, ``fs`` or ``u``.

    Returns
    -------
    bool
        True if the unit its header states, or the division by 1000 judged
        so far, makes the factor of the column 0.001.
    """
    stated = _stated_factor(table.columns[quantity])
    return math.isclose(stated * found.factors.get(quantity, 1.0), 0.001)


def _judge_the_cone_resistance(
    found: _InMegapascals, table: Table, rules: Mapping[str, Any]
) -> None:
    """Bring the cone resistance to megapascals where its size says kilopascals.

    Parameters
    ----------
    found : _InMegapascals
        The trace and what was judged so far. It is changed in place.
    table : Table
        The table, for the unit that the column's header states.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).
    """
    held = found.data["qc"].dropna().to_numpy()
    beyond = _too_large_for_megapascals("qc", found.data, rules)
    if beyond is not None and (
        np.mean(held > rules["qc_kpa_threshold"])
        > rules["max_share_above_qc_kpa_threshold"]
        or beyond > rules["max_share_above_plausible_qc"]
    ):
        _divide_by_1000(found, table, "qc")


def _judge_the_sleeve_friction(
    found: _InMegapascals, table: Table, rules: Mapping[str, Any]
) -> None:
    """Bring the sleeve friction to megapascals where its ratio to the cone says kilopascals.

    Where much of it is too large for megapascals, it is in kilopascals if
    those readings would then be a friction ratio, or if the column is
    beyond what any sleeve can measure. If neither, the column is something
    else and is left as it is, with a note that its unit is in doubt.

    Parameters
    ----------
    found : _InMegapascals
        The trace, its cone resistance in megapascals, and what was judged
        so far. It is changed in place.
    table : Table
        The table, for the unit that the column's header states.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).
    """
    data = found.data
    share = _too_large_for_megapascals("fs", data, rules)
    if share is not None and share > rules["max_share_above_friction_ratio"]:
        qc, fs = data["qc"].to_numpy(), data["fs"].to_numpy()
        use = np.isfinite(fs) & (qc > rules["min_qc_for_friction_ratio_mpa"])
        ratios = fs[use] / qc[use]
        ratios = ratios[ratios > rules["max_friction_ratio"]]
        in_megapascals = fs[np.isfinite(fs)]
        if (
            np.median(ratios) >= rules["least_friction_ratio_of_kpa"]
            or np.percentile(in_megapascals, 95) > rules["max_plausible_fs_mpa"]
        ):
            _divide_by_1000(found, table, "fs")
        else:
            found.notes.append(
                "the sleeve friction is too large beside the cone resistance to be "
                "in megapascals, and too small to be in kilopascals: its unit is "
                "in doubt"
            )
    elif share is not None and share > rules["share_above_friction_ratio_in_doubt"]:
        found.notes.append(
            "the sleeve friction is more than a friction ratio allows in "
            f"{share:.0%} of its readings: its unit is in doubt"
        )


def _judge_the_pore_pressure(
    found: _InMegapascals,
    table: Table,
    rules: Mapping[str, Any],
    of_an_ags_file: bool,
) -> None:
    """Bring the pore pressure to megapascals where the water column says kilopascals.

    Parameters
    ----------
    found : _InMegapascals
        The trace, its cone resistance and sleeve friction judged, and what
        was judged so far. It is changed in place.
    table : Table
        The table, which has a column of the pore pressure.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).
    of_an_ags_file : bool
        Whether the table is of an AGS file (see :func:`_in_megapascals`).
    """
    share = _too_large_for_megapascals("u", found.data, rules)
    if share is not None and share > rules["max_share_above_pore_pressure_bound"]:
        _divide_by_1000(found, table, "u")
        share = _too_large_for_megapascals("u", found.data, rules)
    elif (
        not of_an_ags_file
        and table.columns["u"].unit is None
        and _in_kilopascals(found, table, "fs")
    ):
        # A pore pressure of a few kPa, above the water table, passes the
        # test of size as megapascals. Where its header states no unit,
        # the sleeve friction of the same table, in kPa by its header or
        # by its values, gives it its unit.
        _divide_by_1000(found, table, "u")
        found.notes.append(PORE_PRESSURE_AS_THE_FRICTION)
        share = _too_large_for_megapascals("u", found.data, rules)
    if share is not None and share > rules["share_above_pore_pressure_bound_in_doubt"]:
        found.notes.append(
            "the pore pressure is above what the water column and the cone "
            f"resistance allow in {share:.0%} of its readings: its unit is in doubt"
        )


def _in_megapascals(
    data: pd.DataFrame,
    table: Table,
    rules: Mapping[str, Any],
    of_an_ags_file: bool = False,
) -> _InMegapascals:
    """Bring the pressures that are in kilopascals to megapascals.

    The cone resistance is judged first, by its size. Then the sleeve
    friction, by its ratio to the cone resistance. Then the pore pressure,
    by the water column and the cone resistance.

    Parameters
    ----------
    data : pd.DataFrame
        The trace, its depths in metres and its pressures as their header
        states them, or taken to be in megapascals.
    table : Table
        The table, for the columns it has and the units they state.
    rules : Mapping[str, Any]
        The thresholds (``parameters.cpt.unit_judgement``).
    of_an_ags_file : bool, optional
        Whether the table is of an AGS file: such a file states the unit of
        each column in a row of its own, and a pore pressure whose unit it
        leaves blank is not given the unit of the sleeve friction.

    Returns
    -------
    _InMegapascals
        A copy of the trace in megapascals; the conversions made; notes for
        the report, where a header's unit is overruled or a unit is in
        doubt; and what each converted column was multiplied by.
    """
    found = _InMegapascals(data.copy(), judged=[], notes=[], factors={})
    _judge_the_cone_resistance(found, table, rules)
    _judge_the_sleeve_friction(found, table, rules)
    if "u" in table.columns:
        _judge_the_pore_pressure(found, table, rules, of_an_ags_file)
    return found


def _without_rows_of_zeros_under_it(data: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Leave out the rows of zeros that fill a sheet under its table.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table, in its order.

    Returns
    -------
    tuple[pd.DataFrame, int]
        The rows without those at the end of the table that stand at depth
        zero with no reading but zero, and how many those were. A table
        that begins with such rows keeps them: nothing stands above them.
    """
    of_zeros = (data["Depth"] == 0) & (data[["qc", "fs", "u"]].fillna(0) == 0).all(
        axis=1
    )
    below = len(data)
    while below > 0 and of_zeros.iloc[below - 1]:
        below -= 1
    if below == 0:
        return data, 0
    return data.iloc[:below], len(data) - below


def _one_sounding_in_order(
    data: pd.DataFrame,
) -> tuple[pd.DataFrame | None, str | None]:
    """Put the rows of a trace in order of depth.

    Files written from a database have their depths sorted as text (0.2, 10,
    12, 2, ...) or in no order; some sheets are written deepest first, or in
    two halves. Those are put in order. A table whose parts meet the same
    depths again is another thing: several soundings, one under the other.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table, in its order.

    Returns
    -------
    tuple[pd.DataFrame | None, str | None]
        The rows in order of depth, rows of one depth in the order of the
        table, with a note if they were not in order. Of a table of a few
        soundings, the rows of the longest, with a note. Of a table of many
        soundings in no order, None and why.
    """
    depths = data["Depth"].to_numpy()
    back = np.flatnonzero(np.diff(depths) < 0)
    if len(back) == 0:
        return data, None
    ordered = data.sort_values("Depth", kind="stable").reset_index(drop=True)
    # Parts of one sounding fit together: put in order, no depth is met
    # twice. Soundings of their own meet the same depths again.
    met_again = int((np.diff(ordered["Depth"].to_numpy()) == 0).sum()) - int(
        (np.diff(depths) == 0).sum()
    )
    if met_again <= _MOST_DEPTHS_MET_AGAIN * len(depths):
        return ordered, f"the rows were not in order of depth ({len(back)} steps back)"
    runs = np.split(np.arange(len(depths)), back + 1)
    if len(runs) > _MOST_SOUNDINGS_IN_A_TABLE:
        return None, STARTS_AGAIN
    longest = max(runs, key=len)
    note = (
        f"the table holds {len(runs)} soundings, one under the other: the longest "
        f"is taken ({len(longest)} of {len(depths)} rows)"
    )
    return data.iloc[longest].reset_index(drop=True), note


@dataclass(frozen=True)
class _DepthsInMetres:
    """The depths of a trace in metres, and how they were brought there.

    Attributes
    ----------
    depths : pd.Series or None
        The depths in metres, or None where they are stored as written.
    factor : float
        What brought them to metres.
    stated_note : str or None
        The note of the conversion that the header states, if any.
    judged_note : str or None
        The note of the conversion that the step says, if any.
    """

    depths: pd.Series | None
    factor: float
    stated_note: str | None
    judged_note: str | None


def _depths_in_metres(
    depths: pd.Series, depth_column: Column, thresholds: Mapping[str, Any]
) -> _DepthsInMetres:
    """Bring the depths of a trace to metres.

    The depths are in the unit their header states, then in the unit their
    step says, stated or not: a count of centimetres stands under headers
    that say metres.

    Parameters
    ----------
    depths : pd.Series
        The depths as written.
    depth_column : Column
        The column of the depths, with the unit its header states.
    thresholds : Mapping[str, Any]
        The thresholds for judging the depth scale (see
        :func:`geotech_extract.cpt.depth_scale.depth_factor`).

    Returns
    -------
    _DepthsInMetres
        The depths in metres, the factor, and the notes. Where the step says
        that depths whose header states another unit were in metres all
        along, they are stored as written, not divided and multiplied back.
        Depths are multiplied only to undo what a header made of them.
    """
    stated_factor = depth_column.factor if depth_column.unit is not None else None
    as_stated = depths
    stated_note = None
    if stated_factor not in (None, 1.0):
        as_stated = _scaled(depths, stated_factor)
        stated_note = (
            f"{depth_column.header} {names.conversion_note(depth_column.unit, 'm')}"
        )
    scale = depth_scale.depth_factor(as_stated, thresholds)
    judged = f"Depth {depth_scale.NOTES[scale]}" if scale != 1.0 else None
    if stated_factor is not None and math.isclose(scale * stated_factor, 1.0):
        # The step says that the depths were in metres all along.
        return _DepthsInMetres(None, 1.0, stated_note, judged)
    factor = 1.0 if stated_factor is None else stated_factor
    if scale < 1.0:
        return _DepthsInMetres(
            _scaled(as_stated, scale), factor * scale, stated_note, judged
        )
    return _DepthsInMetres(as_stated, factor, stated_note, None)


def _too_little(data: pd.DataFrame, fewest: int) -> str | None:
    """Say why a trace is too little to keep, if it is.

    Readings can be placed only by depths that change, and not by depths
    rounded until many rows share each.

    Parameters
    ----------
    data : pd.DataFrame
        The trace, its depths in metres.
    fewest : int
        A column must hold more numbers than this.

    Returns
    -------
    str or None
        Why the trace is not kept: its depths do not change, are too few,
        or are each met by too many rows, or its cone resistance or its
        sleeve friction holds too few numbers; None if it is kept.
    """
    different = data["Depth"].nunique()
    if different == 1:
        return SAME_DEPTH
    if different <= fewest:
        return f"the table holds only {different} depths"
    if len(data) > _MOST_ROWS_A_DEPTH * different:
        return f"the depths repeat: {len(data)} rows at {different} depths"
    for quantity, words in _WORDS.items():
        held = data[COLUMN_OF[quantity]].count()
        if held <= fewest:
            return (
                f"the {words} holds too few numbers once the placeholders are taken out"
            )
    return None


def _rows_without_placeholders(
    grid: Grid, table: Table, listed: Sequence[float]
) -> pd.DataFrame:
    """Read the rows of a table as numbers, with its placeholders made empty.

    The rules of the placeholders are those of :func:`read_trace`.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    table : Table
        The table of the sounding found in it.
    listed : Sequence[float]
        The placeholders of the settings.

    Returns
    -------
    pd.DataFrame
        The columns ``Depth``, ``qc``, ``fs`` and ``u``, as written, a row
        for each row of the table that has a depth, in the order of the
        table. A cell that is empty, not a number or a placeholder is NaN.
    """
    placeholders = with_single_precision(listed)
    of_megapascals = with_single_precision(_PLACEHOLDERS_OF_MEGAPASCALS)

    def as_written(quantity: str) -> set[float]:
        # The placeholders matched as written in a column. It reads table,
        # placeholders and of_megapascals from _rows_without_placeholders.
        column = table.columns.get(quantity)
        if (
            quantity in _MEASURED
            and column is not None
            and _stated_factor(column) != 1.0
        ):
            return placeholders - of_megapascals
        return placeholders

    written_placeholders = {quantity: as_written(quantity) for quantity in COLUMN_OF}

    def value(row: int, quantity: str) -> float:
        # The number of a cell, or NaN where it is empty or a placeholder. It
        # reads grid, table and written_placeholders from
        # _rows_without_placeholders.
        column = table.columns.get(quantity)
        if column is None:
            return math.nan
        read = number(cell_at(grid[row], column.index))
        if read is None or read in written_placeholders[quantity]:
            return math.nan
        return read

    # On a row whose cone resistance is a placeholder, a sleeve friction or a
    # pore pressure of the size of a placeholder or of its thousandth, either
    # sign, is the logger's "no reading" in that channel's own scale (-9999
    # beside 9.999 MPa). Beside a reading of the cone it may be a reading.
    listed_and_thousandths = [*listed, *(v / 1000 for v in listed)]
    sizes = {abs(form) for form in with_single_precision(listed_and_thousandths)}

    def a_placeholder_of_the_cone(row: int) -> bool:
        # Whether the cone resistance of a row is a placeholder. It reads
        # grid, table, written_placeholders and placeholders from
        # _rows_without_placeholders.
        column = table.columns["qc"]
        read = number(cell_at(grid[row], column.index))
        if read is None:
            return False
        if read in written_placeholders["qc"]:
            return True
        factor = _stated_factor(column)
        if factor == 1.0:
            return False
        return _scaled(read, factor) in placeholders

    rows = []
    for row in table.data_rows:
        depth = value(row, "depth")
        qc = value(row, "qc")
        fs = value(row, "fs")
        u = value(row, "u")
        if math.isnan(depth):
            continue
        if a_placeholder_of_the_cone(row):
            if abs(fs) in sizes:
                fs = math.nan
            if abs(u) in sizes:
                u = math.nan
        rows.append([depth, qc, fs, u])
    return pd.DataFrame(rows, columns=list(COLUMN_OF.values()), dtype=float)


def _with_negative_depths_mended(
    data: pd.DataFrame,
) -> tuple[pd.DataFrame, str | None]:
    """Make depths written negative positive, or leave out a few negative rows.

    Depths written negative are depths. A few negative ones among the others
    are not: readings above the ground, or a zero set late.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table, as written. Its column ``Depth`` may be changed
        in place.

    Returns
    -------
    tuple[pd.DataFrame, str | None]
        The rows: with every depth made positive where most depths that are
        not zero are negative; else with a depth just below zero (less than
        ``_A_HAIR``) made zero, and the rows still at a negative depth left
        out. And the note for the report, if a depth was changed or a row
        left out; else None.
    """
    negative = data["Depth"] < 0
    if negative.sum() > (data["Depth"] != 0).sum() / 2:
        data["Depth"] = data["Depth"].abs()
        return data, NEGATIVE_DEPTHS
    if negative.any():
        data.loc[negative & (data["Depth"] > -_A_HAIR), "Depth"] = 0.0
        above = data["Depth"] < 0
        if above.any():
            data = data[~above].reset_index(drop=True)
            return data, f"{int(above.sum())} rows at negative depths were left out"
    return data, None


def _with_stated_units(
    data: pd.DataFrame, table: Table
) -> tuple[pd.DataFrame, list[str], dict[str, float]]:
    """Bring each pressure to megapascals by the unit that its header states.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table. Its columns of pressures are changed in place.
    table : Table
        The table, for the units its columns state.

    Returns
    -------
    tuple[pd.DataFrame, list[str], dict[str, float]]
        The rows; the note of each conversion made, in the order cone
        resistance, sleeve friction, pore pressure; and, for each quantity
        that has a column, the factor its values were multiplied by (1.0
        where none).
    """
    factors = {quantity: 1.0 for quantity in table.columns}
    stated: list[str] = []
    for quantity in _MEASURED:
        column = table.columns.get(quantity)
        # _stated_factor covers a column with no unit too: the unit is asked
        # here so that the type checker knows it is text in the note below.
        if column is None or column.unit is None:
            continue
        factor = _stated_factor(column)
        if factor == 1.0:
            continue
        name = COLUMN_OF[quantity]
        data[name] = _scaled(data[name], factor)
        factors[quantity] = factor
        stated.append(f"{column.header} {names.conversion_note(column.unit, 'MPa')}")
    return data, stated, factors


def _readings_of_the_ground(
    data: pd.DataFrame, listed: Sequence[float]
) -> pd.DataFrame:
    """Keep the rows that are readings of the ground, their placeholders made empty.

    Parameters
    ----------
    data : pd.DataFrame
        The rows of a table, its pressures in megapascals where a header
        states their unit.
    listed : Sequence[float]
        The placeholders of the settings.

    Returns
    -------
    pd.DataFrame
        The rows that have a cone resistance or a sleeve friction once a
        pressure that is a placeholder in megapascals is made empty.
    """
    placeholders = with_single_precision(listed)
    # A placeholder may be written in the unit of its column: -9999 MPa as
    # -9999000 in a column of kilopascals.
    measured = [COLUMN_OF[quantity] for quantity in _MEASURED]
    data[measured] = data[measured].where(~data[measured].isin(placeholders))
    # A row is a reading of the ground if it has a cone resistance or a
    # sleeve friction: a pore pressure alone is logged in a pre-drilled hole.
    return data[data[["qc", "fs"]].notna().any(axis=1)].reset_index(drop=True)


def _tidied(data: pd.DataFrame) -> tuple[pd.DataFrame, list[str]] | str:
    """Leave out rows of zeros and repeats, and put the rows in order of depth.

    Parameters
    ----------
    data : pd.DataFrame
        The readings of a table, in its order.

    Returns
    -------
    tuple[pd.DataFrame, list[str]] or str
        The rows and the notes for the report: without the rows of zeros
        under the table, in order of depth (see
        :func:`_one_sounding_in_order`), and with each row that repeats
        another left out. Or why there is no trace: the table holds too
        many soundings.
    """
    notes: list[str] = []
    data, zeros = _without_rows_of_zeros_under_it(data)
    if zeros:
        notes.append(f"{zeros} rows of zeros under the table were left out")
    in_order, note = _one_sounding_in_order(data)
    if in_order is None:
        return note or STARTS_AGAIN
    data = in_order
    if note is not None:
        notes.append(note)
    # A row written twice says its reading once.
    repeats = data.duplicated()
    if repeats.any():
        data = data[~repeats].reset_index(drop=True)
        notes.append(f"{int(repeats.sum())} rows that repeat another row were left out")
    return data, notes


def read_trace(
    grid: Grid,
    table: Table,
    parameters: CptParameters,
    of_an_ags_file: bool = False,
) -> Trace | str:
    """Make the trace of a table: its readings in metres and megapascals.

    A value that is a placeholder becomes empty:

    - A value is matched with the placeholders as written. A pressure is
      matched again once the unit its header states is applied.
    - In a column whose header states a unit other than MPa, the
      placeholders that are placeholders only as numbers of MPa are not
      matched as written.
    - Each placeholder is matched also in its 32-bit form, as a workbook
      that keeps its numbers in 32 bits writes it.
    - On a row whose cone resistance is a placeholder, a sleeve friction or
      a pore pressure of the size of a placeholder, or of its thousandth, is
      a placeholder too.

    Parameters
    ----------
    grid : Grid
        The cells of the sheet.
    table : Table
        The table of the sounding found in it.
    parameters : CptParameters
        The settings of the stage. These are used: the placeholders of a
        missing value, the fewest numbers a column must hold, and the
        thresholds that judge the unit of the depths and of the pressures.
    of_an_ags_file : bool, optional
        Whether the table is of an AGS file, whose rows of units alone say
        the units of its columns (see :func:`_in_megapascals`).

    Returns
    -------
    Trace or str
        The trace; or why there is none: too little is left of the table
        once the placeholders are taken out, or its depths do not change or
        are met by too many rows each.
    """
    listed = parameters.known_missing_value_placeholders
    data = _rows_without_placeholders(grid, table, listed)
    data, negative_note = _with_negative_depths_mended(data)
    notes = [] if negative_note is None else [negative_note]
    data, stated, factors = _with_stated_units(data, table)
    data = _readings_of_the_ground(data, listed)
    if data.empty:
        return NO_READINGS
    tidied = _tidied(data)
    if isinstance(tidied, str):
        return tidied
    data, tidy_notes = tidied
    notes.extend(tidy_notes)

    in_metres = _depths_in_metres(
        data["Depth"], table.columns["depth"], parameters.depth_scale
    )
    factors["depth"] = in_metres.factor
    if in_metres.depths is not None:
        data["Depth"] = in_metres.depths
    if in_metres.stated_note is not None:
        stated.insert(0, in_metres.stated_note)
    judged = [] if in_metres.judged_note is None else [in_metres.judged_note]

    too_little = _too_little(data, parameters.min_num_data_points_per_column)
    if too_little is not None:
        return too_little

    in_megapascals = _in_megapascals(
        data, table, parameters.unit_judgement, of_an_ags_file
    )
    judged.extend(in_megapascals.judged)
    notes.extend(in_megapascals.notes)
    for quantity, factor in in_megapascals.factors.items():
        factors[quantity] *= factor
    return Trace(
        in_megapascals.data,
        "_AND_".join(stated),
        "_AND_".join(judged),
        factors,
        tuple(notes),
    )
