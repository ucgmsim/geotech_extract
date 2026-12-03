"""The fingerprint of a trace, groups of joined things, and distances."""

import pytest

from geotech_extract.curate import distance, groups, identical

ROWS = [(0.1, 1.5, 0.01, None), (0.2, 1.6, 0.02, 0.0)]


def test_the_same_rows_have_the_same_fingerprint() -> None:
    again = [tuple(row) for row in ROWS]

    assert identical.compute_trace_hash(ROWS) == identical.compute_trace_hash(again)
    assert len(identical.compute_trace_hash(ROWS)) == 16


@pytest.mark.parametrize(
    "other",
    [
        [(0.1, 1.5, 0.01, None), (0.2, 1.6, 0.02, 0.001)],  # one value
        [(0.1, 1.5, 0.01, 0.0), (0.2, 1.6, 0.02, 0.0)],  # nothing against a zero
        [(0.2, 1.6, 0.02, 0.0), (0.1, 1.5, 0.01, None)],  # the order
        [(0.1, 1.5, 0.01, None)],  # a row less
    ],
)
def test_rows_that_differ_have_another_fingerprint(other: list[tuple]) -> None:
    assert identical.compute_trace_hash(ROWS) != identical.compute_trace_hash(other)


def test_nothing_and_not_a_number_are_one_and_words_are_themselves() -> None:
    assert identical.compute_trace_hash([(1.5, None)]) == (
        identical.compute_trace_hash([(1.5, float("nan"))])
    )
    assert identical.compute_trace_hash([(1.5, "N=50+")]) != (
        identical.compute_trace_hash([(1.5, "N=50")])
    )
    # The count 12 is the number 12, however it is held.
    assert identical.compute_trace_hash([(1.5, 12)]) == (
        identical.compute_trace_hash([(1.5, 12.0)])
    )


def test_things_joined_by_a_chain_are_one_group() -> None:
    of = groups.connected_components_from_edges([(1, 2), (2, 3), (7, 8), (4, 4)])

    assert of[1] == of[2] == of[3]
    assert of[7] == of[8] != of[1]
    assert 4 not in of
    assert groups.connected_components_from_edges([]) == {}


def test_the_distance_between_two_places() -> None:
    # A degree of latitude is about 111.2 km.
    assert distance.haversine_m(-43.0, 172.0, -44.0, 172.0) == pytest.approx(
        111_195, rel=1e-3
    )
    assert distance.haversine_m(-43.5, 172.6, -43.5, 172.6) == 0.0


def test_the_groups_are_numbered_from_1_in_the_order_of_their_least_thing() -> None:
    of = groups.connected_components_from_edges([(9, 8), (3, 4), (7, 1)])

    assert of == {1: 1, 7: 1, 3: 2, 4: 2, 8: 3, 9: 3}
