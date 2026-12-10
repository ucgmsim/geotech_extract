"""Groundwater depth of a borehole from the water readings in its AGS file.

An AGS file can hold several readings of the depth to water in a borehole:
water strikes (``WSTG_DPTH``), the water depths noted with the drilling
progress (``PTIM_WAT``, ``PTIM_WAT1``, ``PTIM_WAT2``), the water depth at
the time of each SPT (``ISPT_WAT``) and the readings of a standpipe
installed afterwards (``MOND_RDNG``). The functions here read them for one
borehole, set aside
those that cannot be a water depth and adopt one of the rest. Every reading
is kept, with the decision made about it, for a report.

No groundwater model takes part in the choice, so that the adopted depths
can be compared with a model afterwards.

Where it sits in a run: in the ``spt`` stage, ``ags_miner.process_borehole``
calls :func:`groundwater_level` for each borehole, with the bounds
``min_allowed_gwl`` and ``max_allowed_gwl`` of ``[parameters.borehole]``.
:func:`choose_level` sets readings aside and adopts one.
``ags_miner.mine_borehole_log`` writes every reading to
``results/spt/ags_groundwater_readings.csv``, and ``gex build-db`` makes a
finding of each (``db/findings.py``).

When you would change it: when a file writes a water depth under a group or
heading not in ``_SOURCES``, or its time in a form that :func:`parse_time`
does not read, or the rule of :func:`choose_level` is decided otherwise.
Why the rule is as it is: rule 9 of docs/methods/boreholes-from-ags-files.md.

Be careful: the words of a reading that is set aside
(``_rejection_reason``) and of the reason it was adopted
(``adoption_basis``) are stored, as the notes of the borehole's findings in
the table ``finding``.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd

from geotech_extract.files.ags import data_rows, location_column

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

DECIMALS = ("depth_m", "hole_depth_m", "usable_spread_m")
"""The columns of the report that are written as decimals, ``12.0`` for a
whole number (see :mod:`geotech_extract.files.tables`). The count of usable
readings is written as a whole number. Each other value is written as it
came: the texts as they were read."""

# Where readings are found: the group, then its columns of the water depth,
# of the time of the reading and of the remark, and last the kind of row
# that counts (a column and the value it must hold), if only some rows do.
# Readings keep this order. The time is in the first of the listed sets of
# columns that is not empty: older files give the date and the time of day
# in two columns.
_PROGRESS_TIME = (("PTIM_DTIM",), ("PTIM_DATE", "PTIM_TIME"))
_SOURCES = (
    ("WSTG", "WSTG_DPTH", (("WSTG_DTIM",),), "WSTG_REM", None),
    ("PTIM", "PTIM_WAT", _PROGRESS_TIME, "PTIM_REM", None),
    # Some files note the water depth at the start and at the end of a shift.
    ("PTIM", "PTIM_WAT1", _PROGRESS_TIME, "PTIM_REM", None),
    ("PTIM", "PTIM_WAT2", _PROGRESS_TIME, "PTIM_REM", None),
    ("ISPT", "ISPT_WAT", (), None, None),
    # A reading of an installed standpipe; WDEP is the code for a water depth.
    ("MOND", "MOND_RDNG", (("MOND_DTIM",),), "MOND_REM", ("MOND_TYPE", "WDEP")),
)
# The sources that are readings of a standpipe installed after drilling.
_STANDPIPE_SOURCES = frozenset({"MOND_RDNG"})
_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)")

# The columns that show how deep a borehole went. Older files name the hole
# in a HOLE group and the depth drilled in PTIM_DEP.
_DEPTH_COLUMNS = (
    ("LOCA", "LOCA_FDEP"),
    ("HOLE", "HOLE_FDEP"),
    ("HDPH", "HDPH_BASE"),
    ("GEOL", "GEOL_BASE"),
    ("ISPT", "ISPT_TOP"),
    ("PTIM", "PTIM_DPTH"),
    ("PTIM", "PTIM_DEP"),
)

# A day-first date, alone or with a time of day: "8:05", "8:05:30", either
# with "am" or "pm", or the digits alone ("0805", "080530").
_SLASH_DATE = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})"
    r"(?:\s+(\d{1,2}):?(\d{2})(?::?(\d{2}))?(?:\s*([ap])\.?m\.?)?)?",
    re.IGNORECASE,
)

# The latest year taken as "no date": spreadsheets and databases write the
# first day of 1900 for an empty date.
_LAST_PLACEHOLDER_YEAR = 1900


@dataclass(frozen=True)
class Reading:
    """One reading of the depth to water, as the file gives it.

    Parameters
    ----------
    source : str
        The column the depth is from: ``WSTG_DPTH``, ``PTIM_WAT``,
        ``PTIM_WAT1``, ``PTIM_WAT2``, ``ISPT_WAT`` or ``MOND_RDNG``.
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
    time of day on the 24-hour clock (with or without colons) or with ``am``
    or ``pm``. A time zone offset is dropped, so every time is taken as
    local. A date in 1900 or earlier is what software writes for an empty
    date, so it is not taken as a time.

    Parameters
    ----------
    text : str
        The text of a time cell.

    Returns
    -------
    datetime or None
        The time, or None if the text is empty, is not a time in one of the
        two forms, or is a placeholder date.
    """
    time = _iso_time(text.strip()) or _slash_time(text.strip())
    if time is None or time.year <= _LAST_PLACEHOLDER_YEAR:
        return None
    return time


def _iso_time(text: str) -> datetime | None:
    """Read an ISO 8601 date or date and time, dropping any offset."""
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        return None


def _slash_time(text: str) -> datetime | None:
    """Read a day-first date written with slashes, with or without a time."""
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


def _number(cell: Any) -> float | None:
    """Return the number a cell holds in plain decimal form, or None.

    The cell is read as :func:`_cell` gives its text: a missing cell holds
    no number.
    """
    text = _cell(cell)
    return float(text) if _NUMBER.fullmatch(text) else None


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
        A group of an AGS file as parsed, with its column ``HEADING``.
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
    rows = data_rows(table)
    column = location_column(rows)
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
        Each non-empty cell of ``WSTG_DPTH``, then of ``PTIM_WAT``,
        ``PTIM_WAT1`` and ``PTIM_WAT2``, then of ``ISPT_WAT``, then of
        ``MOND_RDNG`` in rows whose ``MOND_TYPE`` is ``WDEP`` (a water
        depth read in a standpipe) and whose unit, if one is given, is
        metres, in the order of the file, for the rows that
        :func:`own_rows` keeps. The time of a reading is the text of its
        row's ``WSTG_DTIM`` or ``PTIM_DTIM``; where that is empty or absent
        in a drilling-progress row, its ``PTIM_DATE`` and ``PTIM_TIME``
        joined by a space.
    """
    readings = []
    for group, depth_column, time_columns, remark_column, kind in _SOURCES:
        table = tables.get(group)
        if table is None or depth_column not in table:
            continue
        if kind is not None and kind[0] not in table:
            continue
        for row in own_rows(table, named_ids, matched_id).to_dict("records"):
            raw_value = _cell(row[depth_column])
            if not raw_value:
                continue
            if kind is not None and _cell(row[kind[0]]).upper() != kind[1]:
                continue
            # A standpipe reading in a unit other than metres is not a depth.
            if _cell(row.get(f"{group}_UNIT")).lower() not in ("", "m"):
                continue
            times = (
                " ".join(filter(None, (_cell(row.get(name)) for name in names)))
                for names in time_columns
            )
            raw_time = next(filter(None, times), "")
            readings.append(
                Reading(
                    depth_column, raw_value, raw_time, _cell(row.get(remark_column))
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
        depth (``LOCA_FDEP``, or ``HOLE_FDEP`` in older files), the bases of
        its hole sections and soil layers, the tops of its SPTs and the
        hole depths of its drilling progress (``PTIM_DPTH``, or ``PTIM_DEP``
        in older files). None if the file holds none of these.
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
    made during drilling, the earliest one that has a time is adopted, the
    shallowest of those that share that time. If none has a time, the
    shallowest is adopted. The first reading drilled is the least disturbed
    by casing, drilling fluid and deeper drilling. The readings of a
    standpipe are considered, by the same rule, only when drilling left no
    usable reading: a standpipe is read later, and the files date some
    standpipe readings before the hole was drilled.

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

    # A standpipe is read after drilling, so its readings are considered only
    # when drilling left no usable reading.
    during_drilling = [row for row in usable if row["source"] not in _STANDPIPE_SOURCES]
    candidates = during_drilling or usable
    dated = [row for row in candidates if row["time"] is not None]
    if len(candidates) == 1:
        adopted = candidates[0]
        basis = (
            "only usable reading"
            if len(usable) == 1
            else "only reading made during drilling"
        )
    elif dated:
        # Times in one format and of one length sort as text.
        adopted = min(dated, key=lambda row: (row["time"], row["depth_m"]))
        basis = "earliest dated"
    else:
        adopted = min(candidates, key=lambda row: row["depth_m"])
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
