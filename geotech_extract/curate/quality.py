"""Reject a flat trace, and hold a flat pore pressure empty.

A sounding varies with depth in every channel. A depth, a cone resistance
or a sleeve friction that has one value in every reading is a trace that
was not read rightly, and the sounding is rejected. A pore pressure with
one value was not measured (a cone without that sensor, written as zeros):
the channel is held empty and the sounding stands. This comes before every
other pass, so that a flat trace is never the one that stands for a
sounding nor compared with another.

Where it sits in a run: ``run.curate`` calls :func:`check` before the
passes read the database, and pass 1 of ``run._run_the_passes`` calls
:func:`apply`. It finds the flat columns of every sounding with one query
of ``as_extracted.db`` (:func:`constant_columns`), and records its
decisions in the state (``State.reject``, ``State.emptied``). The later
passes read a channel held empty as empty (``picture.Readings``).

When you would change it: to judge other columns, or with another least
count of values, change the settings
``[parameters.curation.quality_filter]`` (in
``geotech_extract/resources/defaults.toml``), not this file. Why the rule is
so: docs/methods/curation.md, rule 2.

Be careful: only the pore pressure (``u2_mpa``) may be held empty.
``emptied_if_constant`` may name another column, but ``curate/write.py``
then refuses the database (``_CHANNEL_OF``). The reason of a rejected
sounding, ``constant column``, is stored in ``rejected_test.reason``.
"""

import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from geotech_extract.curate.picture import TRACE_COLUMNS
from geotech_extract.curate.state import CPT, State
from geotech_extract.db import shape


def _columns(names: Sequence[str]) -> list[str]:
    """Give the columns of the readings that settings name.

    Parameters
    ----------
    names : Sequence[str]
        The names of the settings.

    Returns
    -------
    list[str]
        The columns, in the same order.

    Raises
    ------
    ValueError
        If a name is of no column of the readings.
    """
    columns = list(names)
    unknown = [column for column in columns if column not in TRACE_COLUMNS]
    if unknown:
        raise ValueError(
            f"parameters.curation.quality_filter names {unknown}, which the "
            f"readings of a sounding do not have: {', '.join(TRACE_COLUMNS)}"
        )
    return columns


def check(settings: Mapping[str, Any]) -> None:
    """Check the settings of the quality filter before anything is read.

    Parameters
    ----------
    settings : Mapping[str, Any]
        The settings of the quality filter.

    Raises
    ------
    ValueError
        If ``constant_columns`` or ``emptied_if_constant`` names a column
        that the readings of a sounding do not have.
    """
    _columns(
        [
            *settings.get("constant_columns", []),
            *settings.get("emptied_if_constant", []),
        ]
    )


def constant_columns(
    connection: sqlite3.Connection, columns: Sequence[str], min_rows: int
) -> dict[int, tuple[int, dict[str, tuple[float, int]]]]:
    """Find the soundings of which a column has one value in every reading.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the as-extracted database.
    columns : Sequence[str]
        The columns of the readings to look at.
    min_rows : int
        The fewest readings with a value in a column for it to be judged.

    Returns
    -------
    dict[int, tuple[int, dict[str, tuple[float, int]]]]
        For each such sounding: how many readings it has; and each column
        with one value, that value, and how many readings have it. A
        column that is empty throughout, or has fewer values than
        ``min_rows``, is not among them.
    """
    if not columns:
        return {}
    counted = ", ".join(
        f"count({column}), count(DISTINCT {column}), min({column})"
        for column in columns
    )
    flat = " OR ".join(
        f"(count({column}) >= :least AND count(DISTINCT {column}) = 1)"
        for column in columns
    )
    found: dict[int, tuple[int, dict[str, tuple[float, int]]]] = {}
    for cpt_id, readings, *counts in connection.execute(
        f"SELECT cpt_id, count(*), {counted} FROM cpt_reading GROUP BY cpt_id"
        f" HAVING {flat}",
        {"least": min_rows},
    ):
        for place, column in enumerate(columns):
            values, distinct, value = counts[3 * place : 3 * place + 3]
            if values >= min_rows and distinct == 1:
                found.setdefault(cpt_id, (readings, {}))[1][column] = (value, values)
    return found


def _of(
    flat: Mapping[str, tuple[float, int]], columns: Sequence[str]
) -> dict[str, tuple[float, int]]:
    """Give the columns with one value that are among some columns.

    Parameters
    ----------
    flat : Mapping[str, tuple[float, int]]
        The columns of a sounding with one value (:func:`constant_columns`).
    columns : Sequence[str]
        The columns asked for.

    Returns
    -------
    dict[str, tuple[float, int]]
        Those of them with one value, in the order of ``columns``.
    """
    return {column: flat[column] for column in columns if column in flat}


def apply(
    state: State, connection: sqlite3.Connection, settings: Mapping[str, Any]
) -> None:
    """Reject the flat traces and hold the flat pore pressures empty.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    connection : sqlite3.Connection
        A connection to the as-extracted database.
    settings : Mapping[str, Any]
        The settings of the quality filter: ``constant_columns`` and
        ``emptied_if_constant`` (columns of ``cpt_reading``), and
        ``min_non_null_rows``.

    Raises
    ------
    ValueError
        If the settings name a column that the readings do not have.
    """
    to_reject = _columns(settings.get("constant_columns", []))
    to_empty = _columns(settings.get("emptied_if_constant", []))
    min_rows = settings.get("min_non_null_rows", 3)
    # One pass over the readings finds both.
    found = sorted(
        constant_columns(
            connection, list(dict.fromkeys([*to_reject, *to_empty])), min_rows
        ).items()
    )
    held_a_rejected: dict[int, int] = {}
    for cpt_id, (readings, of_any) in found:
        flat = _of(of_any, to_reject)
        if not flat:
            continue
        record_id = state.holder((CPT, cpt_id))
        detail = {column: value for column, (value, _) in flat.items()}
        state.reject(
            (CPT, cpt_id), shape.CONSTANT_COLUMN, {**detail, "readings": readings}
        )
        held_a_rejected[record_id] = held_a_rejected.get(record_id, 0) + 1
    for record_id, rejected in held_a_rejected.items():
        state.reject_record_if_empty(record_id, rejected)
    # After the rejections: a sounding that is gone has no channel to empty.
    for cpt_id, (_, of_any) in found:
        flat = _of(of_any, to_empty)
        if flat and state.standing((CPT, cpt_id)):
            state.emptied[cpt_id] = flat
