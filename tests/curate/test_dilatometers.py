"""A dilatometer test is kept once, under the record that stands."""

from geotech_extract.curate import dilatometers
from geotech_extract.curate.state import State
from tests.curate.making import a_dilatometer, a_picture, a_record

A, B = 10_000_001, 10_000_002
# A reading is (depth, A, B, C, p0, p1, p2).
READINGS = (
    (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
    (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
)
OTHER = (READINGS[0], (0.4, 150.0, 421.0, 30.0, 152.0, 381.0, 45.0))


def _ids(state: State, record_id: int) -> list[int]:
    return [test.dilatometer_id for test in state.dilatometers_of(record_id)]


def test_the_same_test_in_two_workbooks_of_one_record_is_one() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            dilatometers=[
                a_dilatometer(5, A, "DMT_1_Raw02.xlsx", READINGS),
                a_dilatometer(9, A, "DMT_1_Raw01.xlsx", READINGS),
            ],
        )
    )

    dilatometers.consolidate(state)

    # The first in the order of the source stands, whatever the ids.
    assert _ids(state, A) == [9]
    folded = state.folded["dilatometer", 5]
    assert (folded.into, folded.rule) == (9, "same dilatometer test in one record")


def test_two_tests_that_differ_in_one_reading_are_two() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            dilatometers=[
                a_dilatometer(1, A, "a.xlsx", READINGS),
                a_dilatometer(2, A, "b.xlsx", OTHER),
            ],
        )
    )

    dilatometers.consolidate(state)

    assert _ids(state, A) == [1, 2]
    assert state.folded == {}


def test_a_test_of_a_merged_record_is_under_the_record_that_stands() -> None:
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            dilatometers=[a_dilatometer(1, B, readings=READINGS)],
        )
    )
    state.merge(B, A, "identical readings", {})

    dilatometers.consolidate(state)

    assert _ids(state, A) == [1]
    assert state.holder(("dilatometer", 1)) == A
    assert state.folded == {}


def test_the_survivors_own_test_stands_over_the_merged_records() -> None:
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            dilatometers=[
                a_dilatometer(1, A, readings=READINGS),
                a_dilatometer(2, B, readings=READINGS),
            ],
        )
    )
    # B stands; what came from A is not its own, though A is first in the source.
    state.merge(A, B, "identical readings", {})

    dilatometers.consolidate(state)

    assert _ids(state, B) == [2]
    assert state.folded["dilatometer", 1].rule == "same test in a merged record"


def test_a_test_of_a_file_of_the_investigation_stands_over_one_of_an_ags_file() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            dilatometers=[
                # The AGS file is first in the order of the source.
                a_dilatometer(1, A, "DMT_1_AGS01.ags", READINGS, "DMTT", "AGS file"),
                a_dilatometer(2, A, "DMT_1_Raw01.xlsx", READINGS),
            ],
        )
    )

    dilatometers.consolidate(state)

    assert _ids(state, A) == [2]
    assert state.folded["dilatometer", 1].into == 2


def test_a_file_of_the_investigation_stands_also_where_it_came_by_a_merge() -> None:
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            dilatometers=[
                a_dilatometer(1, A, "DMT_1_AGS01.ags", READINGS, "DMTT", "AGS file"),
                a_dilatometer(2, B, "DMT_2_Raw01.xlsx", READINGS),
            ],
        )
    )
    state.merge(B, A, "identical readings", {})

    dilatometers.consolidate(state)

    assert _ids(state, A) == [2]
    assert state.folded["dilatometer", 1].rule == "same test in a merged record"


def test_two_pushes_of_one_location_of_an_ags_file_are_two_tests() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            dilatometers=[
                a_dilatometer(
                    1, A, "D.ags", READINGS, "DMTT", "AGS file", "SDMT-211", "1"
                ),
                a_dilatometer(
                    2, A, "D.ags", OTHER, "DMTT", "AGS file", "SDMT-211", "2"
                ),
            ],
        )
    )

    dilatometers.consolidate(state)

    assert _ids(state, A) == [1, 2]
    assert state.folded == {}
