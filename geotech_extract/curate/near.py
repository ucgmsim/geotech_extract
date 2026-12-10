"""Merge the records at one place whose readings are near-identical.

After the records with identical readings are merged, copies remain that
differ a little: another export of one sounding, a log typed twice. Two
records are taken for one investigation if they are listed near each
other, their days and names do not speak against it, and a test of each
agrees with one of the other within the tolerance over nearly all of the
shorter of the two.

Where it sits in a run: passes 4 and 5 of ``gex curate``
(``run._run_the_passes``) call :func:`merge` for the soundings, then for
the boreholes, each time after ``identical.merge``. It finds the pairs of
records listed within the radius of each other, says how alike each pair is
(:func:`features`: ``traces.best_trace_score`` for soundings,
``traces.best_paired_score`` for logs of SPT tests), and merges each group
of records that match through ``identical.apply``.

When you would change it: the limits of a match are settings, under
``[parameters.curation.near_identical]`` (``spatial_radius_m``,
``date_window_days``, ``name_similarity_min``, ``trace_score_max``,
``containment_frac``). Why the pass is as it is: docs/methods/curation.md,
rule 3.

Be careful: the likeness of each pair that matched (the keys that
:func:`features` gives) is stored in the ``evidence`` of ``merged_record``
(rule ``near-identical readings``) and, for each sounding folded in the
merge, of ``merged_test`` (rule ``same test in a merged record``). The
report ``reports/curation/near_identical_calibration_<kind>.csv`` gives
the same keys as columns: ``run._LIKENESS`` must name each of them, or the
report cannot be written.
"""

import datetime as dt
import functools
import math
import random
from collections import defaultdict
from collections.abc import Mapping
from itertools import combinations
from typing import Any

import numpy as np
from rapidfuzz import fuzz
from sklearn.neighbors import BallTree

from geotech_extract.curate import identical
from geotech_extract.curate.distance import EARTH_RADIUS_M, haversine_m
from geotech_extract.curate.groups import connected_components_from_edges
from geotech_extract.curate.picture import Readings, Record
from geotech_extract.curate.state import BOREHOLE, CPT, State, Test
from geotech_extract.curate.traces import (
    CPT_ROUNDED,
    best_paired_score,
    best_trace_score,
    channels_with_data,
    trace_depth_extent,
    trace_span,
)
from geotech_extract.db import shape
from geotech_extract.sounding_names import sounding_relation

_EARLIEST_YEAR = 1900
"""A day before this year is a placeholder, not a day."""

_SHARE_OF_PAIRS_SAMPLED = 0.5
"""The share of the pairs that did not match that are kept for calibration,
until there are as many as asked for."""

_RECORDS_KEPT = 1000
"""How many records keep their tests as arrays in memory while the pairs are
compared."""


def _days_apart(day: str | None, other: str | None) -> float | None:
    """Count the days between the ends of two investigations.

    Parameters
    ----------
    day : str or None
        The day one investigation ended, as ``YYYY-MM-DD``.
    other : str or None
        The day the other ended.

    Returns
    -------
    float or None
        The number of days between them; None if either is missing, is
        not a day or is a placeholder, so that it says nothing.
    """
    try:
        one = dt.date.fromisoformat(str(day)[:10])
        two = dt.date.fromisoformat(str(other)[:10])
    except ValueError:
        return None
    if min(one.year, two.year) < _EARLIEST_YEAR:
        return None
    return float(abs((one - two).days))


def features(
    one: Record,
    other: Record,
    traces: Mapping[int, np.ndarray],
    other_traces: Mapping[int, np.ndarray],
    step: float,
    kind: str,
) -> tuple[dict[str, float | None], tuple[int, int] | None]:
    """Say how alike two records are.

    Parameters
    ----------
    one : Record
        A record with a place.
    other : Record
        Another.
    traces : Mapping[int, np.ndarray]
        The tests of the first, by their ids, each with its depth in
        column 0.
    other_traces : Mapping[int, np.ndarray]
        The tests of the other.
    step : float
        The step of the grid of depths on which two soundings are compared.
    kind : str
        ``cpt`` or ``borehole``: the kind of the tests. Soundings are
        compared as traces on a grid, where a sleeve friction or a pore
        pressure that differs only by the rounding of one copy counts
        nothing (:func:`geotech_extract.curate.traces.trace_score` with
        ``traces.CPT_ROUNDED``); the logs of SPT tests of boreholes are
        compared test against test by depth
        (:func:`geotech_extract.curate.traces.paired_score`).

    Returns
    -------
    tuple[dict[str, float | None], tuple[int, int] | None]
        Their likeness: ``spatial_m`` (how far apart they are listed),
        ``date_days`` and ``name_sim`` (None where one of the two gives
        none), ``trace_score`` of the two tests that are nearest each
        other, ``max_depth_diff_m`` between the deepest test of each, and
        ``overlap_containment`` (the share of the shorter of the two
        nearest tests that lies within the depths of the other). Then the
        ids of those two tests; None if no two can be compared.
    """
    if kind == BOREHOLE:
        score, best = best_paired_score(dict(traces), dict(other_traces))
    else:
        score, best = best_trace_score(
            dict(traces), dict(other_traces), step, CPT_ROUNDED
        )
    depth_difference = None
    deepest = [
        [trace[:, 0].max() for trace in of.values() if trace.shape[0] > 0]
        for of in (traces, other_traces)
    ]
    if deepest[0] and deepest[1]:
        depth_difference = float(abs(max(deepest[0]) - max(deepest[1])))
    containment = 0.0
    if best is not None:
        low, high = trace_depth_extent(traces[best[0]])
        other_low, other_high = trace_depth_extent(other_traces[best[1]])
        if math.isfinite(low) and math.isfinite(other_low):
            shorter = min(high - low, other_high - other_low)
            overlap = max(0.0, min(high, other_high) - max(low, other_low))
            containment = 1.0 if shorter == 0 else overlap / shorter
    named = one.name is not None and other.name is not None
    return (
        {
            "spatial_m": haversine_m(
                one.latitude,  # ty: ignore[invalid-argument-type]
                one.longitude,  # ty: ignore[invalid-argument-type]
                other.latitude,  # ty: ignore[invalid-argument-type]
                other.longitude,  # ty: ignore[invalid-argument-type]
            ),
            "date_days": _days_apart(one.day, other.day),
            "name_sim": (
                float(fuzz.token_set_ratio(one.name, other.name)) if named else None
            ),
            "max_depth_diff_m": depth_difference,
            "trace_score": score,
            "overlap_containment": containment,
        },
        best,
    )


def is_a_match(
    likeness: Mapping[str, float | None], thresholds: Mapping[str, float]
) -> bool:
    """Say whether two records are alike enough to be one investigation.

    Parameters
    ----------
    likeness : Mapping[str, float | None]
        What :func:`features` gives.
    thresholds : Mapping[str, float]
        The settings of the pass: ``spatial_radius_m``,
        ``date_window_days``, ``name_similarity_min``, ``trace_score_max``
        and ``containment_frac``.

    Returns
    -------
    bool
        Whether every part agrees: nearer than the radius; days, where
        both give one, less than the window apart; names, where both give
        one, more alike than the least; a trace score below the most; and
        at least the share of containment. A day or a name that is not
        given says nothing.
    """
    days, names = likeness["date_days"], likeness["name_sim"]
    return not (
        likeness["spatial_m"] >= thresholds["spatial_radius_m"]  # ty: ignore[unsupported-operator]
        or (days is not None and days >= thresholds["date_window_days"])
        or (names is not None and names <= thresholds["name_similarity_min"])
        or likeness["trace_score"] >= thresholds["trace_score_max"]  # ty: ignore[unsupported-operator]
        or likeness["overlap_containment"] < thresholds["containment_frac"]  # ty: ignore[unsupported-operator]
    )


def _near_each_other(
    records: list[Record], radius_m: float
) -> list[tuple[Record, Record]]:
    """Find the pairs of records listed within a radius of each other.

    Parameters
    ----------
    records : list[Record]
        The records, in the order of the source.
    radius_m : float
        The radius in metres.

    Returns
    -------
    list[tuple[Record, Record]]
        Each pair once, the earlier record first, in the order of the
        source.
    """
    if len(records) < 2:
        return []
    places = np.radians([[record.latitude, record.longitude] for record in records])
    tree = BallTree(places, metric="haversine")
    pairs = []
    for at, near_it in enumerate(
        tree.query_radius(places, r=radius_m / EARTH_RADIUS_M)
    ):
        pairs.extend((at, int(other)) for other in near_it if int(other) > at)
    return [(records[one], records[other]) for one, other in sorted(pairs)]


def merge(
    state: State,
    readings: Readings,
    kind: str,
    thresholds: Mapping[str, Any],
    calibration: dict[str, list] | None = None,
    seed: int = 0,
) -> None:
    """Merge the records whose tests of a kind are near-identical.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    readings : Readings
        Where the readings are read.
    kind : str
        ``cpt`` or ``borehole``.
    thresholds : Mapping[str, Any]
        The settings of the pass (see :func:`is_a_match`), with
        ``trace_resample_step_m`` and, for calibration,
        ``random_pair_sample_size``.
    calibration : dict[str, list] or None, optional
        If given, gains ``positive`` (the likeness of each pair that
        matched) and ``negative`` (that of a sample of those that did
        not).
    seed : int, optional
        The seed of that sample.

    Notes
    -----
    The records that match, directly or through others, are merged into
    the one with the most complete test (the most channels, then the
    widest span of depth), the nearest copy first. A matched sounding of
    a merged record is folded only if its depths lie within those of the
    sounding it matches; one that reaches beyond moves to the survivor as
    a sounding of its own. Borehole records whose names are of different
    boreholes are never matched, and a group of borehole records joined by
    matches is left alone whole where any two of them are named as
    different boreholes, whether or not those two match. A record without
    a place is near nothing and takes no part.
    """
    # A record without a place is near nothing.
    records = [
        record
        for record in state.records_with(kind)
        if record.latitude is not None and record.longitude is not None
    ]
    step = thresholds["trace_resample_step_m"]

    def traces_of(record: Record) -> dict[int, np.ndarray]:
        """Give the tests a record holds, as arrays.

        Parameters
        ----------
        record : Record
            A record.

        Returns
        -------
        dict[int, np.ndarray]
            Its standing tests of the kind that have a reading, by id.
        """
        found = {
            number: readings.trace(number)
            if kind == CPT
            else readings.test_array(number)
            for _, number in state.tests_of(record.record_id, kind)
        }
        return {number: trace for number, trace in found.items() if trace.shape[0]}

    sample = random.Random(seed)
    wanted = thresholds.get("random_pair_sample_size", 5000)
    positive: list[dict] = []
    negative: list[dict] = []
    # Each pair of tests with the record of its first test, as they are
    # when the pairs are found: a group is merged after the ones before it.
    pairs: list[tuple[int, tuple[Test, Test]]] = []
    evidence: dict[frozenset, Mapping[str, object]] = {}
    edges: list[tuple[int, int]] = []
    score_between: dict[frozenset, float] = {}
    # Nothing a record holds changes while the pairs are compared, so the
    # arrays of a record in several pairs are made once.
    held_in_pairs = functools.lru_cache(maxsize=_RECORDS_KEPT)(traces_of)
    for one, other in _near_each_other(records, thresholds["spatial_radius_m"]):
        likeness, best = features(
            one,
            other,
            held_in_pairs(one),
            held_in_pairs(other),
            step,
            kind,
        )
        if (
            best is not None
            and is_a_match(likeness, thresholds)
            and not (
                kind == BOREHOLE
                and sounding_relation(one.name, other.name) == "conflicts"
            )
        ):
            pair = ((kind, best[0]), (kind, best[1]))
            pairs.append((one.record_id, pair))
            evidence[frozenset(pair)] = likeness
            edges.append((one.record_id, other.record_id))
            score_between[frozenset((one.record_id, other.record_id))] = float(
                likeness["trace_score"]  # ty: ignore[invalid-argument-type]
            )
            positive.append(likeness)
        elif len(negative) < wanted and sample.random() < _SHARE_OF_PAIRS_SAMPLED:
            negative.append(likeness)
    # The merges below change what records hold.
    held_in_pairs.cache_clear()
    if calibration is not None:
        calibration["positive"], calibration["negative"] = positive, negative
    group_of = connected_components_from_edges(edges)
    groups: dict[int, list[Record]] = defaultdict(list)
    for record in records:
        if record.record_id in group_of:
            groups[group_of[record.record_id]].append(record)
    # The two records of a pair are in one group: the pair joins them.
    pairs_of: dict[int, list[tuple[Test, Test]]] = defaultdict(list)
    for record_id, pair in pairs:
        pairs_of[group_of[record_id]].append(pair)
    for group_id, group in groups.items():
        if kind == BOREHOLE and any(
            sounding_relation(one.name, other.name) == "conflicts"
            for one, other in combinations(group, 2)
        ):
            # A record that could be either of two boreholes is neither, as
            # the pass of identical readings decides: the group is left alone.
            continue
        completeness = {}
        for record in group:
            traces = traces_of(record)
            completeness[record.record_id] = (
                max(
                    (channels_with_data(trace) for trace in traces.values()), default=0
                ),
                max((trace_span(trace) for trace in traces.values()), default=0.0),
            )
        identical.apply(
            state,
            readings,
            kind,
            group,
            pairs_of[group_id],
            shape.NEAR_IDENTICAL_READINGS,
            evidence,
            completeness=completeness,
            contained_only=True,
            # The nearest copy of the survivor first.
            order=lambda stands, record: score_between.get(
                frozenset((stands.record_id, record.record_id)), math.inf
            ),
        )
