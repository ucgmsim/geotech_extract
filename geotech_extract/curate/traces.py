"""Compare two traces by their readings, depth for depth.

Two copies of one sounding, or of one log of SPT tests, need not hold
exactly the same readings: one may be an export that rounds, or a log typed
twice.
:func:`trace_score` brings two traces onto one grid of depths and adds up,
channel by channel, the root mean square difference divided by the mean
size of the channel: 0 for two traces that agree. :func:`paired_score` does
the same for two logs of SPT tests, test against test, paired by depth
within ``SPT_PAIRING_M``.

Where it sits in a run: ``curate/soundings.py`` (the copies within a record,
pass 3) and ``curate/near.py`` (records with near-identical readings, passes
4 and 5) hold the score against the setting ``trace_score_max``.
``curate/picture.py`` takes ``coerce_to_float`` and ``trace_depth_extent``
from here. This file calls nothing else of the package.

When you would change it: when two copies that should match do not, or two
tests that are not one match. Read docs/methods/curation.md first: its rule
3 and its list "Tried and not kept" say why the rule on rounding
(``CPT_ROUNDED``) and the pairing of SPT tests are as they are.

Be careful: the score of a merge of near-identical readings is stored, as
``trace_score`` in the ``evidence`` of ``merged_record`` and
``merged_test``, and in the reports
``reports/curation/near_identical_calibration_<kind>.csv``.
"""

import math
from collections.abc import Collection
from typing import Any

import numpy as np

CPT_ROUNDED = (2, 3)
"""The channels of a sounding's trace that an export may round, by column:
the sleeve friction and the pore pressure (``fs_mpa`` and ``u2_mpa``, the third
and fourth columns of ``picture.TRACE_COLUMNS``); never the cone resistance.

Where one copy of a sounding is an export that rounds these (to 0.01 MPa),
a small sleeve friction or pore pressure differs by its rounding alone by as
much as the cone resistance of another sounding: such a channel counts
nothing (:func:`trace_score`)."""

_SAME_TO = 1e-6
"""The part by which a difference may pass half a resolution and still be one
of rounding: the noise of a number worked out in floating point (0.015 less
0.01 is 0.005000000000000001)."""

_RESOLUTION_DECIMALS = 6
"""The values of a channel are counted in millionths of their unit when its
resolution is found (:func:`resolution`)."""

_RESOLUTION_VALUES_MIN = 10
"""The fewest distinct values of a channel that tell its resolution: fewer
values do not show a step of writing. A sleeve friction that is 0 or 0.2 MPa
steps by 0.2 MPa, and no export rounds to that."""


def resolution(values: np.ndarray) -> float:
    """Give the resolution of a channel of a trace.

    Parameters
    ----------
    values : np.ndarray
        The values of the channel, empty ones as not-a-number.

    Returns
    -------
    float
        The smallest step between two of its distinct values, each counted
        in whole millionths (``_RESOLUTION_DECIMALS``): 0.01 for a channel
        written to 0.01 MPa wherever two of its values are a step apart.
        Not-a-number, no resolution, for a channel with fewer than
        ``_RESOLUTION_VALUES_MIN`` distinct values, or with a value that is
        not a whole number of that step: such a step is no rounding. In
        millionths a value is a whole number of steps exactly; a step
        worked out in floating point would miss a value a million steps
        up by more than a millionth of a step.
    """
    scale = 10**_RESOLUTION_DECIMALS
    distinct = np.unique(np.round(values[np.isfinite(values)] * scale).astype(np.int64))
    if distinct.size < _RESOLUTION_VALUES_MIN:
        return math.nan
    step = int(np.diff(distinct).min())
    if np.any(distinct % step):
        return math.nan
    return step / scale


def coerce_to_float(v: Any) -> float:
    """Read a cell as a number.

    Parameters
    ----------
    v : Any
        A cell of a database: a number, text, or nothing.

    Returns
    -------
    float
        The number; not-a-number for nothing and for text that is none
        (``N=50+``).
    """
    if v is None:
        return math.nan
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def trace_depth_extent(arr: np.ndarray) -> tuple[float, float]:
    """Give the least and the greatest depth of a trace.

    Parameters
    ----------
    arr : np.ndarray
        A trace: depth in column 0, then one column for each channel.

    Returns
    -------
    tuple[float, float]
        The least and the greatest of its finite depths; not-a-number
        twice if the trace is empty or has no finite depth.
    """
    if arr.shape[0] == 0:
        return math.nan, math.nan
    depths = arr[:, 0]
    finite = depths[np.isfinite(depths)]
    if finite.size == 0:
        return math.nan, math.nan
    return float(finite.min()), float(finite.max())


def trace_span(arr: np.ndarray) -> float:
    """Give how far in depth a trace reaches.

    Parameters
    ----------
    arr : np.ndarray
        A trace: depth in column 0, then one column for each channel.

    Returns
    -------
    float
        Its greatest finite depth less its least (:func:`trace_depth_extent`);
        0 for a trace without a finite depth.
    """
    low, high = trace_depth_extent(arr)
    return high - low if math.isfinite(low) and math.isfinite(high) else 0.0


def channels_with_data(arr: np.ndarray) -> int:
    """Count the channels of a trace that hold a value.

    Two copies of a sounding are compared on the channels both hold, so a
    copy whose pore pressure is empty matches one that has it. The copy to
    keep is the one with more channels.

    Parameters
    ----------
    arr : np.ndarray
        A trace: depth in column 0, then one column for each channel.

    Returns
    -------
    int
        The number of columns after the first with a finite value.
    """
    if arr.shape[0] == 0:
        return 0
    return int(np.isfinite(arr[:, 1:]).any(axis=0).sum())


def trace_score(
    a: np.ndarray,
    b: np.ndarray,
    step: float,
    rounded: Collection[int] = (),
) -> float:
    """Say how far two traces are from each other where their depths overlap.

    Both are brought onto one grid of depths over the range they share, from
    the deeper of their first depths by the step to the shallower of their
    last, never beyond it.
    Each channel is taken by itself: its empty values are left out before
    it is interpolated, and a point of the grid that falls in a gap of
    either trace is left out of the comparison, so that the straight line
    across a gap is not counted as a difference. The root mean square
    difference of a channel is divided by the mean size of its values in
    both traces (at least 1e-6), so that channels of different sizes weigh
    alike, and the channels are added up. A channel of ``rounded`` counts 0
    where every difference between the two traces at the points of the
    grid where both hold it is at most half the coarser of the two traces'
    resolutions (:func:`resolution`, to one part in a million): one copy
    rounds what the other writes finer. A channel either trace has no
    resolution for (fewer than ten distinct values, or values off the grid
    of their step) counts as any other.

    Parameters
    ----------
    a : np.ndarray
        A trace: depth in column 0, then one column for each channel.
    b : np.ndarray
        The other trace, with the same columns.
    step : float
        The step of the grid, in the unit of the depths.
    rounded : Collection[int], optional
        The columns of the channels whose differences of rounding count
        nothing: of a sounding, ``CPT_ROUNDED``. None by default.

    Returns
    -------
    float
        The sum over the channels; 0 for two traces that agree. Infinite
        if either has fewer than two readings with a depth, the ranges of
        depth do not overlap, or no channel has two values in each.
    """
    if a.shape[0] < 2 or b.shape[0] < 2:
        return math.inf
    a_dfinite_mask = np.isfinite(a[:, 0])
    b_dfinite_mask = np.isfinite(b[:, 0])
    a_depth_finite = a[a_dfinite_mask]
    b_depth_finite = b[b_dfinite_mask]
    if a_depth_finite.shape[0] < 2 or b_depth_finite.shape[0] < 2:
        return math.inf
    lo = max(a_depth_finite[:, 0].min(), b_depth_finite[:, 0].min())
    hi = min(a_depth_finite[:, 0].max(), b_depth_finite[:, 0].max())
    if hi <= lo:
        return math.inf
    grid = np.arange(lo, hi + step / 2, step)
    # Within the depths both traces reach: a point beyond the shorter one
    # would hold its last value against the other's line across a gap.
    grid = grid[grid <= hi + _SAME_TO * step]
    if grid.size < 2:
        return math.inf
    a_dfinite = a[a_dfinite_mask, 0]
    b_dfinite = b[b_dfinite_mask, 0]
    total = 0.0
    n_channels_used = 0
    for ch in range(1, a.shape[1]):
        fa = a_dfinite_mask & np.isfinite(a[:, ch])
        fb = b_dfinite_mask & np.isfinite(b[:, ch])
        if fa.sum() < 2 or fb.sum() < 2:
            continue
        ai = np.interp(grid, a[fa, 0], a[fa, ch])
        bi = np.interp(grid, b[fb, 0], b[fb, ch])
        # Validity indicators: 1.0 where the channel was finite in source, 0.0
        # where it was NaN. Interp on these tells us how much of the value at
        # each grid point came from a real measurement (vs. bridging a NaN gap).
        ind_a = np.interp(grid, a_dfinite, fa[a_dfinite_mask].astype(float))
        ind_b = np.interp(grid, b_dfinite, fb[b_dfinite_mask].astype(float))
        valid = (ind_a >= 0.999) & (ind_b >= 0.999)
        if valid.sum() < 2:
            continue
        n_channels_used += 1
        if ch in rounded:
            steps = (resolution(a[fa, ch]), resolution(b[fb, ch]))
            if all(map(math.isfinite, steps)) and np.abs(
                ai[valid] - bi[valid]
            ).max() <= max(steps) / 2 * (1 + _SAME_TO):
                continue
        total += _scaled_rmse(ai[valid], bi[valid])
    if n_channels_used == 0:
        return math.inf
    return total


def _scaled_rmse(values: np.ndarray, other_values: np.ndarray) -> float:
    """Measure how far two sets of values of a channel are apart, for their size.

    Parameters
    ----------
    values : np.ndarray
        The values of a channel of one test.
    other_values : np.ndarray
        Those of the other test, at the same places.

    Returns
    -------
    float
        The root mean square difference of the two, divided by the mean size
        of their values (the mean of the two means of their sizes, at least
        1e-6), so that channels of different sizes weigh alike.
    """
    size = max(
        (np.abs(values).mean() + np.abs(other_values).mean()) / 2.0,
        1e-6,
    )
    return float(np.sqrt(np.mean((values - other_values) ** 2))) / size


SPT_PAIRING_M = 0.25
"""Two SPT tests of two logs are one test where their depths are no farther
apart than this, in metres. The tests of a log stand 1 m or more apart, and
the logs of one borehole filed twice in the source write every test 0.1 or
0.2 m apart: a test pairs with the one test of the other log at its depth,
never with the next."""

_PAIRED_TO = 1e-9
"""Depths this much beyond the pairing distance still pair: the noise of a
depth worked out in floating point."""


def paired_score(a: np.ndarray, b: np.ndarray) -> float:
    """Say how far two logs of SPT tests are from each other, test against test.

    The tests are paired by depth, one to one, the nearest first, within
    ``SPT_PAIRING_M``; nothing is interpolated between tests. Every test of
    either log that holds a number and lies in the depths both logs reach
    (each widened by the pairing distance) must have its partner, and
    there must be at least two pairs. For each column of numbers, over
    the pairs where both tests hold one (at least two), the root mean
    square difference is divided by the mean size of the values (at least
    1e-6), and the columns are added up. Where in every such column the
    pairs of both logs hold one and the same value (a refusal at 50 at
    two depths, a count of 0 at two), they agree on nothing that tells
    one log from another hole beside it: no score is given.

    Parameters
    ----------
    a : np.ndarray
        The tests of one log: depth in column 0, then one column for each
        number of a test (:meth:`geotech_extract.curate.picture.Readings.test_array`).
    b : np.ndarray
        Those of the other, with the same columns.

    Returns
    -------
    float
        The sum over the columns; 0 for two logs that agree. Infinite if
        either log has fewer than two tests with a depth, a test of the
        shared depths has no partner, fewer than two tests pair, no
        column has two pairs that both hold a number, or every such
        column holds one value only.
    """
    a = a[np.isfinite(a[:, 0])]
    b = b[np.isfinite(b[:, 0])]
    if a.shape[0] < 2 or b.shape[0] < 2:
        return math.inf
    lo = max(a[:, 0].min(), b[:, 0].min()) - SPT_PAIRING_M
    hi = min(a[:, 0].max(), b[:, 0].max()) + SPT_PAIRING_M
    in_a = [
        at
        for at in range(a.shape[0])
        if lo <= a[at, 0] <= hi and np.isfinite(a[at, 1:]).any()
    ]
    in_b = [
        at
        for at in range(b.shape[0])
        if lo <= b[at, 0] <= hi and np.isfinite(b[at, 1:]).any()
    ]
    nearest = sorted(
        (abs(a[i, 0] - b[j, 0]), i, j)
        for i in in_a
        for j in in_b
        if abs(a[i, 0] - b[j, 0]) <= SPT_PAIRING_M + _PAIRED_TO
    )
    taken_a: set[int] = set()
    taken_b: set[int] = set()
    pairs = []
    for _, i, j in nearest:
        if i not in taken_a and j not in taken_b:
            taken_a.add(i)
            taken_b.add(j)
            pairs.append((i, j))
    if len(pairs) < 2 or len(taken_a) < len(in_a) or len(taken_b) < len(in_b):
        return math.inf
    total = 0.0
    columns_used = 0
    one_value = True
    for column in range(1, a.shape[1]):
        va = a[[i for i, _ in pairs], column]
        vb = b[[j for _, j in pairs], column]
        both = np.isfinite(va) & np.isfinite(vb)
        if both.sum() < 2:
            continue
        one_value &= bool(np.unique(np.concatenate([va[both], vb[both]])).size == 1)
        total += _scaled_rmse(va[both], vb[both])
        columns_used += 1
    return math.inf if not columns_used or one_value else total


def best_paired_score(
    tests_a: dict[int, np.ndarray], tests_b: dict[int, np.ndarray]
) -> tuple[float, tuple[int, int] | None]:
    """Find the two logs, one of each set, whose tests are nearest each other.

    Parameters
    ----------
    tests_a : dict[int, np.ndarray]
        The logs of one record, by their ids.
    tests_b : dict[int, np.ndarray]
        The logs of another.

    Returns
    -------
    tuple[float, tuple[int, int] | None]
        The lowest :func:`paired_score` of a pair, and the ids of that
        pair; infinite and None if no two can be paired.
    """
    best_score = math.inf
    best_pair: tuple[int, int] | None = None
    for ra, ta in tests_a.items():
        for rb, tb in tests_b.items():
            s = paired_score(ta, tb)
            if s < best_score:
                best_score = s
                best_pair = (ra, rb)
    return best_score, best_pair


def best_trace_score(
    traces_a: dict[int, np.ndarray],
    traces_b: dict[int, np.ndarray],
    step: float,
    rounded: Collection[int] = (),
) -> tuple[float, tuple[int, int] | None]:
    """Find the two traces, one of each set, that are nearest each other.

    Parameters
    ----------
    traces_a : dict[int, np.ndarray]
        The traces of one record, by their ids.
    traces_b : dict[int, np.ndarray]
        The traces of another.
    step : float
        The step of the grid on which two traces are compared.
    rounded : Collection[int], optional
        The columns of the channels whose differences of rounding count
        nothing (:func:`trace_score`).

    Returns
    -------
    tuple[float, tuple[int, int] | None]
        The lowest :func:`trace_score` of a pair, and the ids of that
        pair; infinite and None if no pair can be scored.
    """
    best_score = math.inf
    best_pair: tuple[int, int] | None = None
    for ra, ta in traces_a.items():
        for rb, tb in traces_b.items():
            s = trace_score(ta, tb, step, rounded)
            if s < best_score:
                best_score = s
                best_pair = (ra, rb)
    return best_score, best_pair
