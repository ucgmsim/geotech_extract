"""Compare two traces by their readings, depth for depth."""

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

U2_LEAST_SIZE_MPA = 0.5
"""The least size a sounding's pore pressure is measured against, in MPa.

The difference of a channel is weighed against the mean size of its values.
Where the pore pressure is near zero (a dry sounding, 0.01 to 0.08 MPa), a
difference of rounding alone (an export to 0.005 MPa) made the score of two
copies of one sounding pass the limit. So the pore pressure is weighed
against this size where its own is smaller: with the limit of 0.05 that
curation is packaged with, a pore pressure whose root mean square difference
is below 25 kPa does not keep two copies apart by itself, and one of 25 kPa
or more still does (a copy in another unit, a thousand times the other; a
copy off by 40 kPa and more). Chosen on the copies of the source whose pore
pressures alone kept them apart: an export that rounds a pore pressure of
30 to 80 kPa to 5 kPa (2.7 kPa apart, beside a sleeve friction scoring up to
0.044) is one sounding, and a pore pressure 1.4 times the other's (26 kPa
apart) is not, for a size from 0.49 to 0.52 MPa."""

CPT_LEAST_SIZES = {3: U2_LEAST_SIZE_MPA}
"""The least sizes of the channels of a sounding's trace, by column: its pore
pressure (``u2_mpa``, the fourth column of ``picture.TRACE_COLUMNS``)."""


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
    least_sizes: Mapping[int, float] | None = None,
) -> float:
    """Say how far two traces are from each other where their depths overlap.

    Both are brought onto one grid of depths over the range they share.
    Each channel is taken by itself: its empty values are left out before
    it is interpolated, and a point of the grid that falls in a gap of
    either trace is left out of the comparison, so that the straight line
    across a gap is not counted as a difference. The root mean square
    difference of a channel is divided by the mean size of its values in
    both traces, or by the least size given for the channel where that is
    larger (at least 1e-6), so that channels of different sizes weigh
    alike, and the channels are added up.

    Parameters
    ----------
    a : np.ndarray
        A trace: depth in column 0, then one column for each channel.
    b : np.ndarray
        The other trace, with the same columns.
    step : float
        The step of the grid, in the unit of the depths.
    least_sizes : Mapping[int, float] or None, optional
        The least size of a channel, by its column: of a sounding,
        ``CPT_LEAST_SIZES``. None for none.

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
        denom = max(
            (np.abs(ai[valid]).mean() + np.abs(bi[valid]).mean()) / 2.0,
            (least_sizes or {}).get(ch, 0.0),
            1e-6,
        )
        rmse = float(np.sqrt(np.mean((ai[valid] - bi[valid]) ** 2)))
        total += rmse / denom
        n_channels_used += 1
    if n_channels_used == 0:
        return math.inf
    return total


def best_trace_score(
    traces_a: dict[int, np.ndarray],
    traces_b: dict[int, np.ndarray],
    step: float,
    least_sizes: Mapping[int, float] | None = None,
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
    least_sizes : Mapping[int, float] or None, optional
        The least size of a channel, by its column (:func:`trace_score`).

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
            s = trace_score(ta, tb, step, least_sizes)
            if s < best_score:
                best_score = s
                best_pair = (ra, rb)
    return best_score, best_pair
