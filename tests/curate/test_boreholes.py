"""The AGS and PDF readings of one record are one borehole."""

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
    apart: list[dict] = []
    boreholes.consolidate(state, Traces(tests=tests), apart)
    return state, apart


def test_an_ags_and_a_pdf_reading_are_one_borehole_under_the_ags_id() -> None:
    state, apart = _run(
        [a_hole(2, A, "PDF", tests=3, layers=4), a_hole(1, A, "AGS", tests=3, layers=5, density=2)],
        {1: AGS_TESTS, 2: PDF_TESTS},
    )  # fmt: skip

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    folded = state.folded["borehole", 2]
    assert (folded.into, folded.rule) == (1, "AGS and PDF of one borehole")
    assert folded.evidence == {"typical_gap_m": 0.0}
    assert state.parts[1] == Parts(
        tests_from=1, layers_from=1, density_from=1, level_from=None,
        efficiency_from=None, diameter_from=None, casing_from=None,
    )  # fmt: skip
    assert apart == []


def test_the_tests_come_from_the_pdf_where_the_ags_has_none() -> None:
    state, _ = _run(
        [a_hole(1, A, "AGS", tests=0, layers=5), a_hole(2, A, "PDF", tests=3, layers=4)],
        {1: [], 2: PDF_TESTS},
    )  # fmt: skip

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    assert (state.parts[1].tests_from, state.parts[1].layers_from) == (2, 1)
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


def test_readings_whose_tests_lie_apart_are_one_borehole_all_the_same_and_are_listed() -> (
    None
):
    """A record is one borehole: the PDF of the trial's 36 such records is the same
    hole read at shifted depths, not another hole."""
    state, apart = _run(
        [a_hole(1, A, "AGS", tests=3), a_hole(2, A, "PDF", tests=3)],
        {1: AGS_TESTS, 2: ELSEWHERE},
    )

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    assert state.folded["borehole", 2].evidence == {"typical_gap_m": 0.7}
    assert state.parts[1].tests_from == 1
    assert apart == [
        {
            "source_record_id": "1",
            "record_id": A,
            "investigation_name": "BH04",
            "borehole_id": 1,
            "tests_from": "Borehole_1.ags",
            "tests": 3,
            "other_borehole_id": 2,
            "other_file": "Borehole_1.pdf",
            "other_tests": 3,
            "typical_gap_m": 0.7,
        }
    ]


def test_the_gap_is_the_typical_distance_to_the_nearest_test() -> None:
    assert boreholes.typical_gap_m([1.5, 3.0, 4.5], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([1.6, 3.0, 4.5], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([2.2, 3.7, 5.2], [1.5, 3.0, 4.5]) == 0.7
    # One test read at a wrong depth does not make a gap.
    assert boreholes.typical_gap_m([1.5, 3.0, 9.0], [1.5, 3.0, 4.5]) == 0.0
    assert boreholes.typical_gap_m([], [1.5]) is None
    assert boreholes.typical_gap_m([1.5], []) is None


def test_a_reading_that_only_goes_deeper_than_the_other_has_no_gap() -> None:
    """The smaller of the two directions: three tests that the longer log also has."""
    deep = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.5, 9.5, 10.5]

    assert boreholes.typical_gap_m(deep, [8.48, 9.48, 10.48]) == 0.02
    assert boreholes.typical_gap_m([8.48, 9.48, 10.48], deep) == 0.02


def test_a_gap_of_half_a_metre_is_not_over_half_a_metre() -> None:
    """1.1 less 0.6 is 0.5000000000000001 in floating point."""
    state, apart = _run(
        [a_hole(1, A, "AGS", tests=3), a_hole(2, A, "PDF", tests=3)],
        {1: [(0.6, 5.0, None, None), (2.1, 6.0, None, None), (3.6, 7.0, None, None)],
         2: [(1.1, 5.0, None, None), (2.6, 6.0, None, None), (4.1, 7.0, None, None)]},
    )  # fmt: skip

    assert state.folded["borehole", 2].evidence == {"typical_gap_m": 0.5}
    assert apart == []


def test_the_level_and_each_diameter_come_from_the_first_reading_that_has_one() -> None:
    """Found by the review: the first AGS reading was taken, with a level or without."""
    state = State(
        a_picture(
            [a_record(A, name="BH04"), a_record(B, name="BH04")],
            holes=[
                a_hole(1, A, "AGS", casing=100.0),
                a_hole(2, B, "AGS", level=1.2, diameter=96.0, casing=114.0, density=7),
                a_hole(3, A, "PDF"),
            ],
        )
    )
    state.merge(B, A, "identical readings", {})

    boreholes.consolidate(
        state, Traces(tests={1: AGS_TESTS, 2: AGS_TESTS, 3: PDF_TESTS}), []
    )

    assert [hole.borehole_id for hole in state.holes_of(A)] == [1]
    assert state.parts[1] == Parts(
        tests_from=1, layers_from=1, density_from=2, level_from=2,
        efficiency_from=None, diameter_from=2, casing_from=1,
    )  # fmt: skip
    assert state.folded["borehole", 2].rule == "same test in a merged record"
    assert state.folded["borehole", 3].rule == "AGS and PDF of one borehole"


def test_two_pdf_readings_after_a_merge_are_one_with_the_records_own_first() -> None:
    state = State(
        a_picture(
            [a_record(A, name="BH04"), a_record(B, name="BH04")],
            holes=[a_hole(1, A, "PDF", tests=3), a_hole(2, B, "PDF", tests=3, efficiency=72.0)],
        )
    )  # fmt: skip
    # B is the survivor: what came from A is not its own, whatever the order.
    state.merge(A, B, "near-identical readings", {})

    boreholes.consolidate(state, Traces(tests={1: AGS_TESTS, 2: PDF_TESTS}), [])

    assert [hole.borehole_id for hole in state.holes_of(B)] == [2]
    folded = state.folded["borehole", 1]
    assert (folded.into, folded.rule) == (2, "same test in a merged record")
    assert (state.parts[2].tests_from, state.parts[2].efficiency_from) == (2, 2)


def test_an_ags_reading_that_came_by_a_merge_stands_before_the_records_own_pdf() -> (
    None
):
    state = State(
        a_picture(
            [a_record(A, name="BH04"), a_record(B, name="BH04")],
            holes=[a_hole(1, A, "PDF", tests=3), a_hole(2, B, "AGS", tests=3)],
        )
    )
    state.merge(B, A, "near-identical readings", {})

    boreholes.consolidate(state, Traces(tests={1: PDF_TESTS, 2: AGS_TESTS}), [])

    assert [hole.borehole_id for hole in state.holes_of(A)] == [2]
    assert state.folded["borehole", 1].rule == "AGS and PDF of one borehole"


def test_a_single_reading_stands_as_it_is() -> None:
    state, apart = _run(
        [a_hole(1, A, "PDF", tests=3, layers=4, efficiency=72.0)], {1: PDF_TESTS}
    )

    assert state.parts == {1: Parts(1, 1, None, None, 1, None, None)}
    assert (state.folded, apart) == ({}, [])


def test_a_reading_with_nothing_names_nothing() -> None:
    state, _ = _run([a_hole(1, A, "AGS", tests=0, layers=0)], {1: []})

    assert state.parts == {1: Parts(None, None, None, None, None, None, None)}
