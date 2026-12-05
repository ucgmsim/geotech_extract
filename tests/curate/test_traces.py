"""Two traces are compared by their readings, depth for depth."""

import math

import numpy as np

from geotech_extract.curate import traces

NAN = float("nan")


def _trace(depths: list[float], factor: float = 1.0, u: bool = True) -> np.ndarray:
    return np.array(
        [
            (depth, factor * (1.0 + depth), 0.01 * (1.0 + depth), 0.1 * depth if u else NAN)
            for depth in depths
        ]
    )  # fmt: skip


DEPTHS = [0.1 * step for step in range(1, 41)]


def test_a_trace_is_as_far_from_itself_as_nothing() -> None:
    assert traces.trace_score(_trace(DEPTHS), _trace(DEPTHS), 0.05) == 0.0


def test_the_score_grows_with_the_difference() -> None:
    near = traces.trace_score(_trace(DEPTHS), _trace(DEPTHS, 1.01), 0.05)
    far = traces.trace_score(_trace(DEPTHS), _trace(DEPTHS, 1.5), 0.05)

    assert 0 < near < 0.05 < far


def test_a_copy_on_another_grid_of_depths_is_still_near() -> None:
    shifted = [depth + 0.02 for depth in DEPTHS]

    assert traces.trace_score(_trace(DEPTHS), _trace(shifted), 0.05) < 0.05


def test_traces_that_do_not_overlap_cannot_be_scored() -> None:
    deeper = [depth + 10 for depth in DEPTHS]

    assert traces.trace_score(_trace(DEPTHS), _trace(deeper), 0.05) == math.inf


def test_a_trace_of_one_reading_cannot_be_scored() -> None:
    assert traces.trace_score(_trace(DEPTHS[:1]), _trace(DEPTHS), 0.05) == math.inf


def test_a_trace_without_a_finite_depth_cannot_be_scored() -> None:
    nowhere = _trace(DEPTHS)
    nowhere[:, 0] = NAN

    assert traces.trace_score(nowhere, _trace(DEPTHS), 0.05) == math.inf


def test_a_channel_that_one_trace_lacks_is_left_out_of_the_score() -> None:
    assert traces.trace_score(_trace(DEPTHS), _trace(DEPTHS, u=False), 0.05) == 0.0


def test_traces_with_no_channel_in_common_cannot_be_scored() -> None:
    only_qc, only_fs = _trace(DEPTHS), _trace(DEPTHS)
    only_qc[:, 2:] = NAN
    only_fs[:, 1] = NAN
    only_fs[:, 3] = NAN

    assert traces.trace_score(only_qc, only_fs, 0.05) == math.inf


def test_the_best_score_names_the_pair_that_is_nearest() -> None:
    of_one = {1: _trace(DEPTHS, 2.0), 2: _trace(DEPTHS)}
    of_other = {7: _trace(DEPTHS, 1.001), 8: _trace(DEPTHS, 3.0)}

    score, pair = traces.best_trace_score(of_one, of_other, 0.05)

    assert pair == (2, 7)
    assert 0 < score < 0.01


def test_no_pair_can_be_scored() -> None:
    assert traces.best_trace_score({1: _trace(DEPTHS[:1])}, {}, 0.05) == (
        math.inf,
        None,
    )


def test_the_extent_of_a_trace_is_of_its_finite_depths() -> None:
    trace = _trace([0.5, 1.0, 2.5])
    trace[1, 0] = NAN

    assert traces.trace_depth_extent(trace) == (0.5, 2.5)
    assert all(math.isnan(end) for end in traces.trace_depth_extent(trace[:0]))


def test_the_channels_with_data_are_counted() -> None:
    assert traces.channels_with_data(_trace(DEPTHS)) == 3
    assert traces.channels_with_data(_trace(DEPTHS, u=False)) == 2
    assert traces.channels_with_data(_trace(DEPTHS)[:0]) == 0


def test_a_cell_that_is_words_is_no_number() -> None:
    assert math.isnan(traces.coerce_to_float("N=50+"))
    assert math.isnan(traces.coerce_to_float(None))
    assert traces.coerce_to_float("12") == 12.0


def test_the_span_of_a_trace_is_its_finite_depths_apart_or_nothing() -> None:
    with_a_gap = _trace([0.5, NAN, 2.0, 1.0])

    assert traces.trace_span(with_a_gap) == 1.5
    assert traces.trace_span(_trace([1.2])) == 0.0
    assert traces.trace_span(_trace([NAN, NAN])) == 0.0
    assert traces.trace_span(np.empty((0, 4))) == 0.0


def _rounded_copies(
    fs: list[float], other_fs: list[float]
) -> tuple[np.ndarray, np.ndarray]:
    """Two copies of a sounding, the same cone resistance, the sleeve frictions given."""
    depths = DEPTHS[: len(fs)]
    one = np.array([(d, 1.0 + d, f, NAN) for d, f in zip(depths, fs, strict=True)])
    other = np.array(
        [(d, 1.0 + d, f, NAN) for d, f in zip(depths, other_fs, strict=True)]
    )
    return one, other


FINE = [round(0.0123 + 0.0011 * (step % 7), 4) for step in range(40)]
"""A small sleeve friction, written to 0.0001 MPa (a resolution of 0.0011)."""


def test_a_channel_that_differs_only_within_the_rounding_of_one_copy_counts_nothing() -> (
    None
):
    """One export rounds the sleeve friction to 0.01 MPa; every difference is within
    half of that resolution, the coarser of the two."""
    one, other = _rounded_copies(FINE, [round(f, 2) for f in FINE])

    assert traces.trace_score(one, other, 0.05) > 0.05
    assert traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED) == 0.0


def test_a_difference_of_exactly_half_the_resolution_is_rounding() -> None:
    fine = [0.015, 0.025, 0.035] * 13 + [0.045]
    coarse = [0.01, 0.02, 0.03] * 13 + [0.04]

    one, other = _rounded_copies(fine, coarse)

    assert traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED) == 0.0


def test_one_difference_beyond_half_the_resolution_counts_the_channel() -> None:
    coarse = [round(f, 2) for f in FINE]
    coarse[10] += 0.001

    one, other = _rounded_copies(FINE, coarse)

    assert traces.trace_score(
        one, other, 0.05, traces.CPT_ROUNDED
    ) == traces.trace_score(one, other, 0.05)


def test_a_constant_channel_has_no_resolution_and_counts_as_it_did() -> None:
    one, other = _rounded_copies([0.012] * 40, [0.0125] * 40)

    assert (
        traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED)
        == traces.trace_score(one, other, 0.05)
        > 0.0
    )


def test_copies_of_one_resolution_that_differ_by_a_step_differ() -> None:
    coarse = [round(f, 2) for f in FINE]
    other = [
        round(f + (0.01 if at % 5 == 0 else 0.0), 2) for at, f in enumerate(coarse)
    ]

    one, two = _rounded_copies(coarse, other)

    assert (
        traces.trace_score(one, two, 0.05, traces.CPT_ROUNDED)
        == traces.trace_score(one, two, 0.05)
        > 0.05
    )


def test_the_rounding_of_the_cone_resistance_is_never_set_aside() -> None:
    one = np.array(
        [(d, 1.0 + d + 0.004 * (k % 3), 0.02, NAN) for k, d in enumerate(DEPTHS)]
    )
    other = np.array(
        [
            (d, round(1.0 + d + 0.004 * (k % 3), 2), 0.02, NAN)
            for k, d in enumerate(DEPTHS)
        ]
    )

    assert (
        traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED)
        == traces.trace_score(one, other, 0.05)
        > 0.0
    )


def test_a_channel_one_copy_lacks_is_left_out_as_before() -> None:
    assert (
        traces.trace_score(
            _trace(DEPTHS), _trace(DEPTHS, u=False), 0.05, traces.CPT_ROUNDED
        )
        == 0.0
    )


def test_logs_whose_pairs_hold_one_value_in_every_column_cannot_be_scored() -> None:
    """Two refusals at 50 against two: they agree, but on nothing that tells a log."""
    log = np.array([(1.5, 50.0, NAN, NAN), (3.0, 50.0, NAN, NAN)])

    assert traces.paired_score(log, log.copy()) == math.inf


def test_a_column_of_one_value_beside_a_column_of_two_is_scored() -> None:
    log = np.array([(1.5, 50.0, 20.0, NAN), (3.0, 50.0, 30.0, NAN)])

    assert traces.paired_score(log, log.copy()) == 0.0


def test_the_grid_ends_where_the_shorter_trace_ends() -> None:
    """A point beyond the shorter trace's last reading would hold its value and
    take the other's across a gap: two traces equal where both read score 0."""
    depths = [round(1.5 + 0.01 * step, 2) for step in range(274)]
    short = np.array([(d, 1.0 + d, 0.02, NAN) for d in depths])
    long_ = np.array([*short, (6.0, 30.0, 0.5, NAN)])

    assert depths[-1] == 4.23
    assert traces.trace_score(short, long_, 0.05) == 0.0
