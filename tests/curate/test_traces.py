"""Two traces are compared by their readings, depth for depth."""

import math

import numpy as np

from geotech_extract.curate import traces
from tests.curate.making import written_finer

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


FINE = written_finer(0.01)
"""A small sleeve friction, 0.005 to 0.105 MPa, written to 0.0004 MPa."""


def test_a_channel_that_differs_only_within_the_rounding_of_one_copy_counts_nothing() -> (
    None
):
    """One export rounds the sleeve friction to 0.01 MPa; every difference is within
    half of that resolution, the coarser of the two."""
    one, other = _rounded_copies(FINE, [round(f, 2) for f in FINE])

    assert traces.trace_score(one, other, 0.05) > 0.05
    assert traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED) == 0.0


def test_a_difference_of_exactly_half_the_resolution_is_rounding() -> None:
    fine = [round(0.015 + 0.01 * (k % 10), 3) for k in range(39)] + [0.02]
    coarse = [round(0.01 + 0.01 * (k % 10), 2) for k in range(39)] + [0.02]

    one, other = _rounded_copies(fine, coarse)

    assert traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED) == 0.0


def test_one_difference_beyond_half_the_resolution_counts_the_channel() -> None:
    coarse = [round(f, 2) for f in FINE]
    # 0.0052 MPa written as 0.00 rather than 0.01: 0.0002 beyond half a step.
    coarse[10] = round(coarse[10] - 0.01, 2)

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


def test_a_channel_of_ten_values_on_a_grid_has_that_resolution() -> None:
    assert traces.resolution(np.array([0.01 * k for k in range(1, 11)])) == 0.01


def test_a_channel_of_fewer_than_ten_values_has_no_resolution() -> None:
    """Nine values do not show a step of writing."""
    assert math.isnan(traces.resolution(np.array([0.01 * k for k in range(1, 10)])))


def test_a_channel_with_a_value_off_the_grid_of_its_step_has_no_resolution() -> None:
    values = np.array([0.01 * k for k in range(1, 10)] + [0.153])

    assert math.isnan(traces.resolution(values))


def test_a_sparse_channel_is_no_rounding() -> None:
    """A sleeve friction that is 0 or 0.2 MPa steps by 0.2 MPa: the other copy's
    0.05 to 0.10 MPa is not within its rounding, and the channel counts."""
    depths = np.round(np.arange(1.0, 6.0, 0.01), 2)
    qc = 2.0 + np.sin(depths)
    empty = np.full(depths.size, NAN)
    sparse = np.where((depths * 100).astype(int) % 97 == 0, 0.2, 0.0)
    one = np.column_stack([depths, qc, sparse, empty])
    other = np.column_stack(
        [depths, qc, 0.05 + 0.05 * np.abs(np.sin(3 * depths)), empty]
    )

    assert (
        traces.trace_score(one, other, 0.05, traces.CPT_ROUNDED)
        == traces.trace_score(one, other, 0.05)
        > 0.05
    )


def test_copies_of_which_one_rounds_to_hundredths_stay_alike() -> None:
    """The form of the copies the rule joins on the data: one written to 0.0001 MPa,
    the other the same rounded to 0.01 MPa, the sleeve friction and the pore
    pressure both small."""
    depths = np.round(np.arange(0.01, 5.0, 0.01), 2)
    fs = np.round(0.01 + 0.022 * depths + 0.006 * np.sin(9 * depths), 4)
    u2 = np.round(0.03 * depths + 0.01 * np.sin(5 * depths), 4)
    fine = np.column_stack([depths, 1.0 + depths, fs, u2])
    coarse = np.column_stack([depths, 1.0 + depths, np.round(fs, 2), np.round(u2, 2)])

    assert traces.trace_score(fine, coarse, 0.05) > 0.05
    assert traces.trace_score(fine, coarse, 0.05, traces.CPT_ROUNDED) == 0.0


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


def test_a_channel_counts_its_difference_over_the_mean_size_of_both_traces() -> None:
    """A channel of 1 against one of 3: a difference of 2 over a mean size of 2,
    whichever trace is first."""
    ones = np.array([(depth, 1.0) for depth in DEPTHS])
    threes = np.array([(depth, 3.0) for depth in DEPTHS])

    assert traces.trace_score(ones, threes, 0.05) == 1.0
    assert traces.trace_score(threes, ones, 0.05) == 1.0
