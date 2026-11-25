"""Choose the values beside a CPT trace among the reports of one record.

A record has a report for each sheet that gave a trace or a value, and each
report holds what its own sheet states. Where several reports are brought
together (those of one sounding, those of one record), the value that stands
for them is chosen as the reader of the values chooses among the findings of
a record (:func:`geotech_extract.cpt.supplemental.choose`): the better kind
first (a measured level before a stated one), then the report that has the
trace, then the value most reports hold. An assumed or estimated level has
columns of its own and is never chosen as the groundwater level.

None of this can be done in a database built before the values were read by
their labels (``earlier_version``). Its kinds of level have other names and
mean other things (it holds an assumed level as the groundwater level, and
the depth of a collapse as a level), so that a choice among its reports
would be made on names that do not mean what the choice takes them to mean.
Such a database is refused (``refuse_earlier_version``) by the deduplication
and by the summary before either does any work.
"""

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract.cpt import supplemental
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import Finding


@dataclass(frozen=True)
class _Group:
    """The columns of a report that hold one value.

    Attributes
    ----------
    chosen_as : str
        The value of ``supplemental.VALUES`` that the columns are chosen as.
    quantity : str
        The quantity of its findings.
    value : str
        The column of the value; of a reason, of its class.
    method : str or None
        The column of the kind of the value, if it has one.
    written : str or None
        The column of the value as written, if it has one.
    kinds : tuple[str, ...]
        The kinds the value may be of; the last is taken for a value whose
        kind the database does not give.
    never : tuple[str, ...]
        The kinds a value of these columns is never of. A value that the
        database names so is not a value of these columns: it is not
        chosen and not counted.
    """

    chosen_as: str
    quantity: str
    value: str
    method: str | None = None
    written: str | None = None
    kinds: tuple[str, ...] = (labels.STATED,)
    never: tuple[str, ...] = ()

    @property
    def columns(self) -> tuple[str, ...]:
        """The columns of the group.

        Returns
        -------
        tuple[str, ...]
            The column of the value, and those of its kind and its words.
        """
        return tuple(
            column for column in (self.value, self.method, self.written) if column
        )


_GROUPS = (
    _Group(
        supplemental.GROUNDWATER_LEVEL,
        supplemental.GROUNDWATER_LEVEL,
        "extracted_gwl_m",
        "gwl_method_id",
        kinds=labels.LEVEL_KINDS,
        # No reader writes an assumed or estimated level here. One that
        # stands here all the same is not carried on as a groundwater level.
        never=labels.ASSUMED_KINDS,
    ),
    _Group(
        supplemental.ASSUMED_GROUNDWATER_LEVEL,
        supplemental.GROUNDWATER_LEVEL,
        "assumed_gwl_m",
        "assumed_gwl_method_id",
        kinds=labels.ASSUMED_KINDS,
    ),
    _Group(
        supplemental.COLLAPSE_DEPTH, supplemental.COLLAPSE_DEPTH, "collapse_depth_m"
    ),
    _Group(
        supplemental.CONE_AREA_RATIO, supplemental.CONE_AREA_RATIO, "tip_net_area_ratio"
    ),
    _Group(
        supplemental.PREDRILL_DEPTH, supplemental.PREDRILL_DEPTH, "predrill_depth_m"
    ),
    _Group(
        supplemental.TERMINATION_REASON,
        supplemental.TERMINATION_REASON,
        "termination_reason_id",
        written="termination_reason_as_written",
    ),
)

COLUMNS = tuple(column for group in _GROUPS for column in group.columns)
"""The columns of a CPT report that hold the values beside its trace."""

VALUE_COLUMNS = tuple(group.value for group in _GROUPS)
"""Of each value beside a trace, the column that holds the value itself."""

_KEPT_SINCE_THE_LABELS = (
    "assumed_gwl_m",
    "assumed_gwl_method_id",
    "collapse_depth_m",
    "termination_reason_as_written",
)
"""The columns that a database has only if the values were read by their labels."""

_KINDS_OF_LEVEL = "cptgroundwaterlevelmethod"
"""The table of a database that names the kinds of groundwater level."""


class EarlierDatabaseError(ValueError):
    """Raised for a database that an earlier version of gex built."""


@dataclass(frozen=True)
class Names:
    """The names a database gives the kinds of level and the classes of reason.

    Attributes
    ----------
    methods : Mapping[int, str]
        For each number of ``cptgroundwaterlevelmethod``, its kind.
    reasons : Mapping[int, str]
        For each number of ``terminationreason``, its class.
    """

    methods: Mapping[int, str]
    reasons: Mapping[int, str]


@dataclass(frozen=True)
class Chosen:
    """The value chosen among several reports.

    Attributes
    ----------
    values : dict[str, Any]
        The columns of the value with what the chosen report holds in them:
        a level with its method, a reason with its words.
    source_id : int
        The report the value is from.
    distinct : int
        How many distinct values the reports that could have been chosen
        hold.
    candidates : list[tuple[Any, int]]
        The value of each report that holds one, with the report. A level
        that was passed over (one named assumed in the column of
        groundwater levels) is not among them.
    """

    values: dict[str, Any]
    source_id: int
    distinct: int
    candidates: list[tuple[Any, int]]


def names_in(conn: sqlite3.Connection) -> Names:
    """Read the names of the kinds of level and the classes of reason.

    Parameters
    ----------
    conn : sqlite3.Connection
        A database.

    Returns
    -------
    Names
        The names its lookup tables give; none for a table it lacks.
    """
    tables = {
        name
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }

    return Names(
        *(
            dict(conn.execute(f"SELECT id, value FROM {table}"))
            if table in tables
            else {}
            for table in ("cptgroundwaterlevelmethod", "terminationreason")
        )
    )


def earlier_version(conn: sqlite3.Connection, table: str = "cptreport") -> str | None:
    """Say why a database is one built before the values were read by their labels.

    Parameters
    ----------
    conn : sqlite3.Connection
        A database.
    table : str
        Its table of CPT reports.

    Returns
    -------
    str or None
        None for a database of this version. For another, what shows it: its
        table of reports lacks a column of the assumed level, the collapse
        depth or the reason as written, or its table of the kinds of level
        names no stated level, or it has no such table (a database made by
        hand: every database that is built has one).
    """
    present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    absent = [column for column in _KEPT_SINCE_THE_LABELS if column not in present]
    if absent:
        return f"its table {table} has no column {', '.join(absent)}"
    if not conn.execute(f"PRAGMA table_info({_KINDS_OF_LEVEL})").fetchall():
        return f"it has no table {_KINDS_OF_LEVEL}"
    if labels.STATED not in names_in(conn).methods.values():
        return f"its table {_KINDS_OF_LEVEL} names no stated level"
    return None


def refuse_earlier_version(db_path: Path, deduplicated: bool = False) -> None:
    """Refuse a database that an earlier version of gex built.

    Parameters
    ----------
    db_path : Path
        The database. It is opened read-only and is not changed.
    deduplicated : bool
        Whether it is the deduplicated copy of a database, which is made
        again by `gex dedup` once that database has been built again.

    Raises
    ------
    EarlierDatabaseError
        If the database is of an earlier version (``earlier_version``). The
        message names the database, says what shows it and which commands
        build it again.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        why = earlier_version(conn)
    finally:
        conn.close()
    if why is not None:
        again = "`gex build-db` and `gex dedup`" if deduplicated else "`gex build-db`"
        raise EarlierDatabaseError(
            f"{db_path} was built by an earlier version of gex ({why}). Run "
            f"`gex extract --only cpt-supplemental` again, then {again}."
        )


def columns_in(conn: sqlite3.Connection, table: str) -> tuple[str, ...]:
    """Say which of the columns of the values a table of reports has.

    Parameters
    ----------
    conn : sqlite3.Connection
        A database.
    table : str
        Its table of CPT reports.

    Returns
    -------
    tuple[str, ...]
        Those of ``COLUMNS`` that the table has: a database built before
        the assumed level, the collapse depth and the reason as written
        were kept lacks their columns.
    """
    present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    return tuple(column for column in COLUMNS if column in present)


def choose_among(
    reports: Sequence[Mapping[str, Any]], names: Names
) -> dict[str, Chosen]:
    """Choose each value beside the trace among the reports of a record.

    Parameters
    ----------
    reports : Sequence[Mapping[str, Any]]
        The reports, in the order of their numbers: of each its number
        (``_id``), whether it has a trace (``has_cpt_data``) and those of
        ``COLUMNS`` it has.
    names : Names
        The names the database gives the kinds of level and the classes of
        reason.

    Returns
    -------
    dict[str, Chosen]
        For each value that a report holds, by the column of the value
        (``VALUE_COLUMNS``), what was chosen. A level whose kind the
        database does not name is a stated one, or an assumed one in the
        column of assumed levels. A level in the column of groundwater
        levels that the database names assumed or estimated is passed
        over: it is not chosen, and is not among the candidates.
    """
    by_id = {str(report["_id"]): report for report in reports}
    findings: dict[str, list[Finding]] = {key: [] for key in by_id}
    held: dict[str, list[tuple[Any, int]]] = {group.value: [] for group in _GROUPS}
    for key, report in by_id.items():
        for group in _GROUPS:
            if not _holds(group, report, names):
                continue
            findings[key].append(_finding(group, report, names))
            held[group.value].append((report[group.value], report["_id"]))
    with_trace = [key for key, report in by_id.items() if report.get("has_cpt_data")]
    choices = supplemental.choose(findings, with_trace)
    chosen: dict[str, Chosen] = {}
    for group in _GROUPS:
        choice = choices[group.chosen_as]
        candidates = held[group.value]
        if choice is None or not candidates:
            continue
        source = by_id[choice.file]
        chosen[group.value] = Chosen(
            {column: source.get(column) for column in group.columns},
            source["_id"],
            choice.distinct,
            candidates,
        )
    return chosen


def _holds(group: _Group, report: Mapping[str, Any], names: Names) -> bool:
    """Say whether a report holds a value of a group of columns.

    Parameters
    ----------
    group : _Group
        The columns of the value.
    report : Mapping[str, Any]
        The report.
    names : Names
        The names the database gives the kinds of level and the classes of
        reason.

    Returns
    -------
    bool
        False for a report whose column of the value is empty, and for one
        whose value the database names a kind that a value of these columns
        is never of.
    """
    if report.get(group.value) is None:
        return False
    return names.methods.get(report.get(group.method or ""), "") not in group.never


def _finding(group: _Group, report: Mapping[str, Any], names: Names) -> Finding:
    """Make the finding that a report's value is.

    Parameters
    ----------
    group : _Group
        The columns of the value.
    report : Mapping[str, Any]
        The report, which holds the value.
    names : Names
        The names the database gives the kinds of level and the classes of
        reason.

    Returns
    -------
    Finding
        The value with its kind, as the reader would have found it.
    """
    value = report[group.value]
    if group.quantity == supplemental.TERMINATION_REASON:
        reason = names.reasons.get(value, str(value))
        written = report.get(group.written or "") or reason
        return Finding(group.quantity, None, reason, "", written, 0, 0)
    kind = names.methods.get(report.get(group.method or ""), "")
    if kind not in group.kinds:
        kind = group.kinds[-1]
    return Finding(group.quantity, float(value), kind, "", str(value), 0, 0)
