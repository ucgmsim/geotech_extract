"""Make one sounding of the copies of a sounding within a record.

A record often holds one sounding several times: in a workbook and in its
text export, in the logger's file and in a cleaned copy. The sheets of a
record are put into clusters of copies; of each cluster one sounding
stands, the others that it covers are folded into it, and it takes its
values from the sheets of its cluster.

Where it sits in a run: pass 3 of ``gex curate`` (``run._run_the_passes``)
calls :func:`consolidate`. It takes the sounding each sheet of values is
weighed with from ``ties.weighed_with``, compares two traces by their
fingerprints (``picture.Readings.fingerprint``) and by
``traces.trace_score``, has ``values.of_the_cluster`` choose the values of
the sounding that stands, and records each fold in the state. Pass 7 puts
the soundings into clusters again with :func:`clusters`, and
``curate/identical.py`` uses :func:`lies_within`.

When you would change it: to fold other copies, or fewer. Which traces
match is set by ``trace_score_max`` and ``trace_resample_step_m`` under
``[parameters.curation.near_identical]``; why a copy is folded as it is:
docs/methods/curation.md, rule 3.

Be careful: how a folded sounding is like the one that stands
(``IDENTICAL`` or ``NEAR_IDENTICAL``) is stored, under ``match`` in the
``evidence`` of its row of ``merged_test``, with the rule
``same sounding in one record``.
"""

import math
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

from geotech_extract.curate import ties, values
from geotech_extract.curate.picture import Readings, Sheet, SheetKey
from geotech_extract.curate.state import CPT, State
from geotech_extract.curate.traces import (
    CPT_ROUNDED,
    channels_with_data,
    trace_score,
    trace_span,
)
from geotech_extract.db import shape

IDENTICAL = "identical"
NEAR_IDENTICAL = "near-identical"
"""How a folded sounding is like the one that stands for it: the same
readings, or readings that agree within the tolerance."""

DEPTH_NOISE_M = 1e-9
"""Two depths this close are one: the noise of a depth worked out in floating
point (7.53 against 7.52999999999999), far below the spacing of readings."""


def lies_within(extent: tuple[float, float], other: tuple[float, float]) -> bool:
    """Say whether the depths of one trace lie within those of another.

    Parameters
    ----------
    extent : tuple[float, float]
        The least and the greatest depth of one trace
        (:func:`geotech_extract.curate.traces.trace_depth_extent`): both
        finite, or both not-a-number for a trace without depths.
    other : tuple[float, float]
        Those of the other trace.

    Returns
    -------
    bool
        True for a trace without depths, as it has no depth to lose. Else
        whether its least depth is no shallower than the other's and its
        greatest no deeper, to ``DEPTH_NOISE_M``; never where the other has
        no depths.
    """
    (low, high), (other_low, other_high) = extent, other
    if not (math.isfinite(low) and math.isfinite(high)):
        return True
    # A comparison with not-a-number is False: so a trace never lies within
    # one without depths.
    return other_low - DEPTH_NOISE_M <= low and high <= other_high + DEPTH_NOISE_M


def match(
    one: Sheet,
    other: Sheet,
    readings: Readings,
    score_max: float,
    step: float,
    apart: bool = False,
) -> str | None:
    """Say whether two soundings are copies of one, and how alike they are.

    Parameters
    ----------
    one : Sheet
        A sheet with a trace.
    other : Sheet
        Another.
    readings : Readings
        Where their traces are read.
    score_max : float
        The score below which two traces are near-identical.
    step : float
        The step of the grid of depths on which two traces are compared.
    apart : bool, optional
        Whether the two traces are known to share no depth
        (:func:`_apart`), so that their score need not be worked out: it
        is infinite.

    Returns
    -------
    str or None
        ``identical`` if they have the same readings, ``near-identical``
        if their :func:`geotech_extract.curate.traces.trace_score` (where
        a sleeve friction or a pore pressure that differs only by the
        rounding of one copy counts nothing, ``traces.CPT_ROUNDED``) is
        below ``score_max``, else None.
    """
    if one.cpt_id is None or other.cpt_id is None:
        return None
    if readings.fingerprint(one.cpt_id) == readings.fingerprint(other.cpt_id):
        return IDENTICAL
    if apart:
        return None
    score = trace_score(
        readings.trace(one.cpt_id),
        readings.trace(other.cpt_id),
        step,
        CPT_ROUNDED,
    )
    if not math.isnan(score) and score < score_max:
        return NEAR_IDENTICAL
    return None


def _apart(extent: tuple[float, float], other_extent: tuple[float, float]) -> bool:
    """Say whether two traces share no depth, as their score judges it.

    Parameters
    ----------
    extent : tuple[float, float]
        The least and the greatest depth of one trace
        (:func:`geotech_extract.curate.traces.trace_depth_extent`).
    other_extent : tuple[float, float]
        Those of the other.

    Returns
    -------
    bool
        Whether both are known and the shallower of the two greatest
        depths is no deeper than the deeper of the two least: then
        :func:`geotech_extract.curate.traces.trace_score` is infinite.
    """
    (low, high), (other_low, other_high) = extent, other_extent
    if not all(math.isfinite(depth) for depth in (low, high, other_low, other_high)):
        return False
    return min(high, other_high) <= max(low, other_low)


def clusters(
    sheets: Sequence[Sheet],
    readings: Readings,
    score_max: float,
    step: float,
    weighed_with: Mapping[SheetKey, Sheet],
) -> list[list[Sheet]]:
    """Put the sheets of one record into clusters of copies.

    Parameters
    ----------
    sheets : Sequence[Sheet]
        The sheets a record holds, in the order of the source.
    readings : Readings
        Where the traces are read.
    score_max : float
        The score below which two traces are near-identical.
    step : float
        The step of the grid of depths on which two traces are compared.
    weighed_with : Mapping[SheetKey, Sheet]
        The sounding each sheet of values is weighed with
        (:func:`geotech_extract.curate.ties.weighed_with`).

    Returns
    -------
    list[list[Sheet]]
        The clusters, each in the order of the source. Soundings that
        match (:func:`match`), directly or through others, are one
        cluster. A sheet of values joins the cluster of the sounding it is
        weighed with, where that is among ``sheets``: the sounding of its
        file that its name ties it to, else the first of that file that
        stands. The sheets of values of a file that are weighed with no
        sounding among ``sheets`` (tied to one the quality filter rejected,
        of a file whose soundings were all rejected, or of a file without a
        sounding) are a cluster of their own.
    """
    traced = [sheet for sheet in sheets if sheet.cpt_id is not None]
    group = {sheet.key: sheet.key for sheet in traced}

    def top(key: tuple) -> tuple:
        """Give the sheet that names the group of a sheet.

        Parameters
        ----------
        key : tuple
            The key of a sheet with a trace.

        Returns
        -------
        tuple
            The key of the sheet that its whole group is known by.
        """
        while group[key] != key:
            group[key] = group[group[key]]
            key = group[key]
        return key

    extents: dict[tuple, tuple[float, float]] = {}

    def extent(sheet: Sheet) -> tuple[float, float]:
        """Give the least and the greatest depth of a sheet's trace.

        Parameters
        ----------
        sheet : Sheet
            A sheet with a trace.

        Returns
        -------
        tuple[float, float]
            The two depths, worked out once for each sheet.
        """
        if sheet.key not in extents:
            extents[sheet.key] = _extent(sheet, readings)
        return extents[sheet.key]

    for one, other in combinations(traced, 2):
        if top(one.key) != top(other.key) and match(
            one,
            other,
            readings,
            score_max,
            step,
            apart=_apart(extent(one), extent(other)),
        ):
            group[top(other.key)] = top(one.key)
    found: dict[tuple, list[Sheet]] = {}
    for sheet in sheets:
        if sheet.cpt_id is not None:
            cluster = top(sheet.key)
        elif sheet.key in weighed_with and weighed_with[sheet.key].key in group:
            cluster = top(weighed_with[sheet.key].key)
        else:
            cluster = ("values of", sheet.source_file)
        found.setdefault(cluster, []).append(sheet)
    return list(found.values())


def standing(cluster: Sequence[Sheet], readings: Readings) -> Sheet:
    """Choose the sheet of a cluster that stands for it.

    Parameters
    ----------
    cluster : Sequence[Sheet]
        The sheets of a cluster, in the order of the source.
    readings : Readings
        Where the traces are read.

    Returns
    -------
    Sheet
        Among the sheets with a trace (all of them if none has one): the
        one with the most channels that hold a value, so that a copy with
        its pore pressure stands over one without; then the widest span
        of depth; then the first in the order of the source.
    """
    traced = [sheet for sheet in cluster if sheet.cpt_id is not None]
    if not traced:
        return cluster[0]

    def merit(sheet: Sheet) -> tuple[int, float]:
        """Give what a sounding is preferred by.

        Parameters
        ----------
        sheet : Sheet
            A sheet with a trace.

        Returns
        -------
        tuple[int, float]
            Its channels that hold a value, and its span of depth.
        """
        trace = readings.trace(sheet.cpt_id)  # ty: ignore[invalid-argument-type]
        return (channels_with_data(trace), trace_span(trace))

    # max keeps the first of those that are equal.
    return max(traced, key=merit)


def _extent(sheet: Sheet, readings: Readings) -> tuple[float, float]:
    """Give the least and greatest depth of a sheet's trace.

    Parameters
    ----------
    sheet : Sheet
        A sheet.
    readings : Readings
        Where the traces are read.

    Returns
    -------
    tuple[float, float]
        The two depths; not-a-number twice for a sheet without a trace.
    """
    if sheet.cpt_id is None:
        return math.nan, math.nan
    return readings.extent(CPT, sheet.cpt_id)


def consolidate(state: State, readings: Readings, settings: Mapping[str, Any]) -> None:
    """Fold the copies of each sounding of each record into one.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    readings : Readings
        Where the traces are read.
    settings : Mapping[str, Any]
        The settings of curation: ``near_identical.trace_score_max`` and
        ``near_identical.trace_resample_step_m`` are used.

    Notes
    -----
    Of each cluster of two sheets or more, a sounding is folded into the
    one that stands where it matches that one itself (:func:`match`) and
    its depths lie within those of that one (:func:`lies_within`). One
    that reaches beyond stays a sounding of its own (one copy has the pore
    pressure, the other goes deeper: neither is lost), and so does one that
    is in the cluster only for matching another copy: a fold drops a trace,
    and the copy that joins the two may hold only the part where they
    agree. A sheet of values of the cluster is weighed and dropped. The sheet that stands
    takes its values from the sheets of its cluster
    (:func:`geotech_extract.curate.values.of_the_cluster`) before they are
    folded.
    """
    score_max = settings["near_identical"]["trace_score_max"]
    step = settings["near_identical"]["trace_resample_step_m"]
    weighed_with = ties.weighed_with(state)
    for record in list(state.picture.records.values()):
        sheets = state.sheets_of(record.record_id)
        if len(sheets) < 2:
            continue
        for cluster in clusters(sheets, readings, score_max, step, weighed_with):
            if len(cluster) < 2:
                continue
            stands = standing(cluster, readings)
            stands_extent = _extent(stands, readings)
            covered = []
            likeness: dict[tuple, str] = {}
            for sheet in cluster:
                if sheet is stands:
                    continue
                if not lies_within(_extent(sheet, readings), stands_extent):
                    continue
                if sheet.cpt_id is not None:
                    # A copy that matches only another copy of the cluster stands.
                    found = match(stands, sheet, readings, score_max, step)
                    if found is None:
                        continue
                    likeness[sheet.key] = found
                covered.append(sheet)
            if not covered:
                continue
            values.of_the_cluster(
                state,
                stands,
                [stands, *covered],
                None if stands.cpt_id is None else readings.trace(stands.cpt_id),
            )
            for sheet in covered:
                if sheet.cpt_id is None:
                    state.drop_sheet(sheet.key)
                    continue
                state.fold(
                    (CPT, sheet.cpt_id),
                    stands.cpt_id,  # ty: ignore[invalid-argument-type]
                    shape.SAME_SOUNDING_IN_ONE_RECORD,
                    {"match": likeness[sheet.key]},
                )
