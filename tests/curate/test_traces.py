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
