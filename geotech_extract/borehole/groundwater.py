"""Groundwater depth of a borehole from the water readings in its AGS file.

An AGS file can hold several readings of the depth to water in a borehole:
water strikes (``WSTG_DPTH``), the water depth noted with the drilling
progress (``PTIM_WAT``) and the water depth at the time of each SPT
(``ISPT_WAT``). The functions here read them for one borehole, set aside
those that cannot be a water depth and adopt one of the rest. Every reading
is kept, with the decision made about it, for a report.

No groundwater model takes part in the choice, so that the adopted depths
can be compared with a model afterwards.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd

REPORT_COLUMNS = (
    "nzgd_id",
    "AGS_file_name",
    "source",
    "raw_value",
    "raw_time",
    "remark",
    "depth_m",
    "time",
    "hole_depth_m",
    "usable",
    "rejection_reason",
    "adopted",
    "adoption_basis",
    "usable_readings",
    "usable_spread_m",
)
"""The columns of the report of readings, in order. The first two name the
file a reading is from; :func:`choose_level` makes the rest."""

# Where readings are found: the group, then its columns of the water depth,
# of the time of the reading and of the remark. Readings keep this order.
_SOURCES = (
    ("WSTG", "WSTG_DPTH", "WSTG_DTIM", "WSTG_REM"),
    ("PTIM", "PTIM_WAT", "PTIM_DTIM", "PTIM_REM"),
    ("ISPT", "ISPT_WAT", None, None),
)

# The columns that show how deep a borehole went.
_DEPTH_COLUMNS = (
    ("LOCA", "LOCA_FDEP"),
    ("HDPH", "HDPH_BASE"),
    ("GEOL", "GEOL_BASE"),
    ("ISPT", "ISPT_TOP"),
    ("PTIM", "PTIM_DPTH"),
)

# A day-first date, alone or with a time of day that may carry "am" or "pm".
_SLASH_DATE = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})"
    r"(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([ap])\.?m\.?)?)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Reading:
    """One reading of the depth to water, as the file gives it.

    Parameters
    ----------
    source : str
        The column the depth is from: ``WSTG_DPTH``, ``PTIM_WAT`` or
        ``ISPT_WAT``.
    raw_value : str
        The text of the depth cell, without surrounding spaces.
    raw_time : str
        The text of the time cell of the same row, empty if there is none.
    remark : str
        The remark of the same row, empty if there is none.
    """

    source: str
    raw_value: str
    raw_time: str
    remark: str


@dataclass(frozen=True)
class GroundwaterLevel:
    """The groundwater depth adopted for a borehole and how it was chosen.

    Parameters
    ----------
    adopted_m : float or None
        The adopted depth to water in metres, or None if no reading is
        usable.
    rows : list[dict[str, Any]]
        One row per reading, in reading order, with the columns of
        ``REPORT_COLUMNS`` from ``source`` on.
    """

    adopted_m: float | None
    rows: list[dict[str, Any]]


def parse_time(text: str) -> datetime | None:
    """Read the time of a reading.

    Two forms are understood: ISO 8601 (a date, or a date and a time of
    day), and a day-first date written with slashes, alone or followed by a
    time of day on the 24-hour clock or with ``am`` or ``pm``. A time zone
    offset is dropped, so every time is taken as local.

    Parameters
    ----------
    text : str
        The text of a time cell.

    Returns
    -------
    datetime or None
        The time, or None if the text is empty or is not a time in one of
        the two forms.
    """
    text = text.strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        pass
    match = _SLASH_DATE.fullmatch(text)
    if match is None:
        return None
    day, month, year, hour, minute, second, half_of_day = match.groups()
    hours = int(hour or 0)
    if half_of_day:
        if not 1 <= hours <= 12:
            return None
        hours = hours % 12 + (12 if half_of_day.lower() == "p" else 0)
    try:
        return datetime(
            int(year), int(month), int(day), hours, int(minute or 0), int(second or 0)
        )
    except ValueError:
        return None


def _cell(value: Any) -> str:
    """Return a cell as text without surrounding spaces; a missing cell is empty."""
    return "" if pd.isna(value) else str(value).strip()


def _number(text: str) -> float | None:
    """Return the finite number a text holds, or None."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def own_rows(
    table: pd.DataFrame, named_ids: Sequence[str], matched_id: str | None
) -> pd.DataFrame:
    """Return the data rows of a group that belong to the record's borehole.

    A file can log several boreholes. The borehole of the record is the one
    matched to it when the file's SPT and soil rows name several, and the
    one they name when they name a single borehole. A row belongs to it
    when its ``LOCA_ID`` (``HOLE_ID`` in older files) equals it, ignoring
    case and surrounding spaces.

    Parameters
    ----------
    table : pd.DataFrame
        A group of an AGS file as parsed, its first two rows being the units
        and the types.
    named_ids : Sequence[str]
        The boreholes that the file's SPT and soil rows name.
    matched_id : str or None
        The one of several boreholes that was matched to the record, or
        None.

    Returns
    -------
    pd.DataFrame
        The data rows of the record's borehole. Every data row if the group
        has no location column. No row if the file names several boreholes
        and none was matched. If the file names no borehole, the data rows
        of a group that holds a single location, and no row of a group that
        holds several.
    """
    rows = table.iloc[2:]
    column = next((name for name in ("LOCA_ID", "HOLE_ID") if name in rows), None)
    if column is None:
        return rows
    locations = rows[column].map(_cell).str.upper()
    if not named_ids:
        return rows if locations[locations != ""].nunique() <= 1 else rows.iloc[0:0]
    own = matched_id if len(named_ids) > 1 else named_ids[0]
    if own is None:
        return rows.iloc[0:0]
    return rows[locations == own.strip().upper()]


def read_readings(
    tables: Mapping[str, pd.DataFrame],
    named_ids: Sequence[str],
    matched_id: str | None,
) -> list[Reading]:
    """Collect the water depth readings of the record's borehole.

    Parameters
    ----------
    tables : Mapping[str, pd.DataFrame]
        The groups of an AGS file as parsed.
    named_ids : Sequence[str]
        The boreholes that the file's SPT and soil rows name.
    matched_id : str or None
        The one of several boreholes that was matched to the record, or
        None.

    Returns
    -------
    list[Reading]
        Each non-empty cell of ``WSTG_DPTH``, then of ``PTIM_WAT``, then of
        ``ISPT_WAT``, in the order of the file, for the rows that
        :func:`own_rows` keeps.
    """
    readings = []
    for group, depth_column, time_column, remark_column in _SOURCES:
        table = tables.get(group)
        if table is None or depth_column not in table:
            continue
        for row in own_rows(table, named_ids, matched_id).to_dict("records"):
            raw_value = _cell(row[depth_column])
            if raw_value:
                readings.append(
                    Reading(
                        depth_column,
                        raw_value,
                        _cell(row.get(time_column)),
                        _cell(row.get(remark_column)),
                    )
                )
    return readings


def borehole_depth(
    tables: Mapping[str, pd.DataFrame],
    named_ids: Sequence[str],
    matched_id: str | None,
) -> float | None:
    """Return the greatest depth the record's borehole is known to reach.

    Parameters
    ----------
    tables : Mapping[str, pd.DataFrame]
        The groups of an AGS file as parsed.
    named_ids : Sequence[str]
        The boreholes that the file's SPT and soil rows name.
    matched_id : str or None
        The one of several boreholes that was matched to the record, or
        None.

    Returns
    -------
    float or None
        The largest positive number, in metres, among the borehole's final
        depth, the bases of its hole sections and soil layers, the tops of
        its SPTs and the hole depths of its drilling progress. None if the
        file holds none of these.
    """
    depths = []
    for group, column in _DEPTH_COLUMNS:
        table = tables.get(group)
        if table is None or column not in table:
            continue
        for value in own_rows(table, named_ids, matched_id)[column]:
            depth = _number(_cell(value))
            if depth is not None and depth > 0:
                depths.append(depth)
    return max(depths, default=None)


def _rejection_reason(
    depth: float | None,
    hole_depth_m: float | None,
    min_allowed: float,
    max_allowed: float,
) -> str | None:
    """Say why a reading cannot be a water depth, or return None if it can."""
    if depth is None:
        return "not a number"
    if depth < 0:
        return "negative"
    if depth == 0:
        return "zero"
    if not min_allowed <= depth <= max_allowed:
        return "outside the allowed bounds"
    if hole_depth_m is not None and depth > hole_depth_m:
        return "deeper than the borehole"
    return None


def choose_level(
    readings: Sequence[Reading],
    hole_depth_m: float | None,
    min_allowed: float,
    max_allowed: float,
) -> GroundwaterLevel:
    """Adopt one of a borehole's readings as its groundwater depth.

    A reading is usable unless, in this order, it is not a number, is
    negative, is zero (which files use as a placeholder), is outside the
    allowed bounds or is deeper than the borehole. Among the usable readings
    the earliest one that has a time is adopted, the shallowest of those
    that share that time. If none has a time, the shallowest is adopted.
    The first reading drilled is the least disturbed by casing, drilling
    fluid and deeper drilling.

    Parameters
    ----------
    readings : Sequence[Reading]
        The readings of one borehole, in reading order.
    hole_depth_m : float or None
        The greatest depth the borehole is known to reach. None skips the
        check against it.
    min_allowed : float
        The smallest depth, in metres, accepted as a real value.
    max_allowed : float
        The largest depth, in metres, accepted as a real value.

    Returns
    -------
    GroundwaterLevel
        The adopted depth, and one row per reading that gives its depth and
        time as read, whether it is usable or why not, whether it was
        adopted and on what basis, how many of the borehole's readings are
        usable and the difference between the deepest and the shallowest of
        those.
    """
    rows: list[dict[str, Any]] = []
    for reading in readings:
        depth = _number(reading.raw_value)
        time = parse_time(reading.raw_time)
        reason = _rejection_reason(depth, hole_depth_m, min_allowed, max_allowed)
        rows.append(
            {
                "source": reading.source,
                "raw_value": reading.raw_value,
                "raw_time": reading.raw_time,
                "remark": reading.remark,
                "depth_m": depth,
                "time": time.isoformat(timespec="seconds") if time else None,
                "hole_depth_m": hole_depth_m,
                "usable": reason is None,
                "rejection_reason": reason,
                "adopted": False,
                "adoption_basis": None,
                "usable_readings": 0,
                "usable_spread_m": None,
            }
        )
    usable = [row for row in rows if row["usable"]]
    if not usable:
        return GroundwaterLevel(None, rows)

    dated = [row for row in usable if row["time"] is not None]
    if len(usable) == 1:
        adopted, basis = usable[0], "only usable reading"
    elif dated:
        # Times in one format and of one length sort as text.
        adopted = min(dated, key=lambda row: (row["time"], row["depth_m"]))
        basis = "earliest dated"
    else:
        adopted = min(usable, key=lambda row: row["depth_m"])
        basis = "shallowest, none dated"
    adopted["adopted"] = True
    adopted["adoption_basis"] = basis

    usable_depths = [row["depth_m"] for row in usable]
    spread = round(max(usable_depths) - min(usable_depths), 3)
    for row in rows:
        row["usable_readings"] = len(usable)
        row["usable_spread_m"] = spread
    return GroundwaterLevel(adopted["depth_m"], rows)


def groundwater_level(
    tables: Mapping[str, pd.DataFrame],
    named_ids: Sequence[str],
    matched_id: str | None,
    min_allowed: float,
    max_allowed: float,
) -> GroundwaterLevel:
    """Read a file's water readings for the record's borehole and adopt one.

    Parameters
    ----------
    tables : Mapping[str, pd.DataFrame]
        The groups of an AGS file as parsed.
    named_ids : Sequence[str]
        The boreholes that the file's SPT and soil rows name.
    matched_id : str or None
        The one of several boreholes that was matched to the record, or
        None.
    min_allowed : float
        The smallest depth, in metres, accepted as a real value.
    max_allowed : float
        The largest depth, in metres, accepted as a real value.

    Returns
    -------
    GroundwaterLevel
        What :func:`choose_level` makes of the readings that
        :func:`read_readings` finds, checked against the depth that
        :func:`borehole_depth` gives.
    """
    return choose_level(
        read_readings(tables, named_ids, matched_id),
        borehole_depth(tables, named_ids, matched_id),
        min_allowed,
        max_allowed,
    )
