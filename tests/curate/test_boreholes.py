"""The AGS and PDF readings of one record are one borehole."""

import pytest

from geotech_extract.curate import boreholes
from geotech_extract.curate.boreholes import Parts
from geotech_extract.curate.picture import Hole
from geotech_extract.curate.state import State
from tests.curate.making import Traces, a_hole, a_picture, a_record

A, B = 10_000_001, 10_000_002
AGS_TESTS = [(1.5, 12.0, None, None), (3.0, 20.0, None, None), (4.5, 31.0, None, None)]
PDF_TESTS = [(1.5, 12.0, None, None), (3.05, 20.0, None, None), (4.5, 31.0, None, None)]
ELSEWHERE = [(2.2, 9.0, None, None), (3.7, 15.0, None, None), (5.2, 22.0, None, None)]


def _run(holes: list[Hole], tests: dict[int, list[tuple]]) -> tuple[State, list[dict]]:
    state = State(a_picture([a_record(A, name="BH04")], holes=holes))
    not_merged: list[dict] = []
    boreholes.consolidate(state, Traces(tests=tests), not_merged)
    return state, not_merged


def test_an_ags_and_a_pdf_reading_are_one_borehole_under_the_ags_id() -> None:
    state, not_merged = _run(
        [a_hole(2, A, "PDF", tests=3, layers=4), a_hole(1, A, "AGS", tests=3, layers=5, density=2)],
        {1: AGS_TESTS, 2: PDF_TESTS},
    )  # fmt: skip

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    folded = state.folded["borehole", 2]
    assert (folded.into, folded.rule) == (1, "AGS and PDF of one borehole")
    assert folded.evidence == {"typical_gap_m": 0.0}
    assert state.parts[1] == Parts(1, 1, 1, 1, None)
    assert not_merged == []


def test_the_tests_come_from_the_pdf_where_the_ags_has_none() -> None:
    state, _ = _run(
        [a_hole(1, A, "AGS", tests=0, layers=5), a_hole(2, A, "PDF", tests=3, layers=4)],
        {1: [], 2: PDF_TESTS},
    )  # fmt: skip

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    assert state.parts[1] == Parts(tests_from=2, layers_from=1, density_from=None,
                                   level_from=1, efficiency_from=None)  # fmt: skip
    assert state.folded["borehole", 2].evidence == {"typical_gap_m": None}


def test_the_layers_come_from_the_pdf_where_the_ags_has_none() -> None:
    state, _ = _run(
        [a_hole(1, A, "AGS", tests=3, layers=0), a_hole(2, A, "PDF", tests=3, layers=4)],
        {1: AGS_TESTS, 2: PDF_TESTS},
    )  # fmt: skip

    assert state.parts[1].layers_from == 2
    assert state.parts[1].tests_from == 1


def test_the_efficiency_is_the_pdfs_where_the_ags_states_none() -> None:
    state, _ = _run(
        [a_hole(1, A, "AGS"), a_hole(2, A, "PDF", efficiency=72.0)],
        {1: AGS_TESTS, 2: PDF_TESTS},
    )
    assert state.parts[1].efficiency_from == 2

    state, _ = _run(
        [a_hole(1, A, "AGS", efficiency=85.0), a_hole(2, A, "PDF", efficiency=72.0)],
        {1: AGS_TESTS, 2: PDF_TESTS},
    )
    assert state.parts[1].efficiency_from == 1


def test_readings_whose_tests_lie_half_a_metre_apart_stay_two_and_are_listed() -> None:
    state, not_merged = _run(
        [a_hole(1, A, "AGS", tests=3), a_hole(2, A, "PDF", tests=3)],
        {1: AGS_TESTS, 2: ELSEWHERE},
    )

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1, 2]
    assert state.folded == {}
    assert state.parts[1].tests_from == 1
    assert state.parts[2].tests_from == 2
    [row] = not_merged
    assert (row["source_record_id_a"], row["test_id_a"], row["test_id_b"]) == (
        "1",
        1,
        2,
    )
    assert row["reason"].startswith(
        "the tests of the PDF lie 0.70 m from those of the AGS"
    )


def test_the_gap_is_the_typical_distance_to_the_nearest_test() -> None:
    assert boreholes.typical_gap_m([1.5, 3.0, 4.5], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([1.6, 3.0, 4.5], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([2.2, 3.7, 5.2], [1.5, 3.0, 4.5]) == pytest.approx(
        0.7
    )
    # One test read at a wrong depth does not make two boreholes.
    assert boreholes.typical_gap_m([1.5, 3.0, 9.0], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([], [1.5]) is None
    assert boreholes.typical_gap_m([1.5], []) is None


def test_two_pdf_readings_after_a_merge_are_one_with_the_records_own_first() -> None:
    state = State(
        a_picture(
            [a_record(A, name="BH04"), a_record(B, name="BH04")],
            holes=[a_hole(1, A, "PDF", tests=3), a_hole(2, B, "PDF", tests=3, efficiency=72.0)],
        )
    )  # fmt: skip
    # B is the survivor: what came from A is not its own, whatever the order.
    state.merge(A, B, "near-identical readings", 3.0, {})

    boreholes.consolidate(state, Traces(tests={1: AGS_TESTS, 2: PDF_TESTS}), [])

    assert [hole.borehole_id for hole in state.holes_of(B)] == [2]
    folded = state.folded["borehole", 1]
    assert (folded.into, folded.rule) == (2, "same test in a merged record")
    assert state.parts[2] == Parts(2, 2, None, 2, 2)


def test_an_ags_reading_that_came_by_a_merge_stands_before_the_records_own_pdf() -> (
    None
):
    state = State(
        a_picture(
            [a_record(A, name="BH04"), a_record(B, name="BH04")],
            holes=[a_hole(1, A, "PDF", tests=3), a_hole(2, B, "AGS", tests=3)],
        )
    )
    state.merge(B, A, "near-identical readings", 3.0, {})

    boreholes.consolidate(state, Traces(tests={1: PDF_TESTS, 2: AGS_TESTS}), [])

    assert [hole.borehole_id for hole in state.holes_of(A)] == [2]
    assert state.folded["borehole", 1].rule == "AGS and PDF of one borehole"


def test_a_single_reading_stands_as_it_is() -> None:
    state, not_merged = _run(
        [a_hole(1, A, "PDF", tests=3, layers=4, efficiency=72.0)], {1: PDF_TESTS}
    )

    assert state.parts == {1: Parts(1, 1, None, 1, 1)}
    assert (state.folded, not_merged) == ({}, [])


def test_a_reading_with_nothing_names_nothing() -> None:
    state, _ = _run([a_hole(1, A, "AGS", tests=0, layers=0)], {1: []})

    assert state.parts == {1: Parts(None, None, None, 1, None)}
