"""Who holds what now, and every decision of curation."""

from dataclasses import replace
from typing import Any

import pytest

from geotech_extract.curate.picture import Picture
from geotech_extract.curate.state import State
from geotech_extract.db import shape
from tests.curate.making import (
    a_dilatometer,
    a_hole,
    a_picture,
    a_profile,
    a_record,
    a_sheet,
)

A, B, C = 10_000_001, 10_000_002, 10_000_003
RULE = "identical readings"


def _state() -> State:
    """Records A and B with a sounding and a sheet of values each; C a borehole."""
    return State(
        a_picture(
            [a_record(A), a_record(B), a_record(C)],
            [
                a_sheet(
                    A, "CPT_1_Raw01.xlsx", "Data", 20_000_001, predrill_depth_m=1.2
                ),
                a_sheet(A, "CPT_1_Raw01.xlsx", "Header", measured_gwl_m=1.7),
                a_sheet(B, "CPT_2_Raw01.xlsx", "Data", 20_000_002),
                a_sheet(B, "CPT_2_Raw02.xlsx", "Data", 20_000_003),
                a_sheet(B, "CPT_2_Raw02.xlsx", "Header", measured_gwl_m=2.0),
            ],
            [a_hole(30_000_001, C, "AGS"), a_hole(30_000_002, C, "PDF")],
            [a_profile(40_000_001, B)],
        )
    )


def test_at_first_every_record_holds_what_was_read_under_it() -> None:
    state = _state()

    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [20_000_001, None]
    assert [hole.borehole_id for hole in state.holes_of(C)] == [30_000_001, 30_000_002]
    assert [profile.velocity_profile_id for profile in state.profiles_of(B)] == [
        40_000_001
    ]
    assert state.holder(("cpt", 20_000_003)) == B
    assert [record.record_id for record in state.records_with("cpt")] == [A, B]
    assert [record.record_id for record in state.records_with("borehole")] == [C]
    assert [record.record_id for record in state.records_with("velocity_profile")] == [
        B
    ]
    assert state.survivor(A) == A


def test_a_merge_moves_every_standing_test_to_the_survivor() -> None:
    state = _state()
    state.fold(("cpt", 20_000_002), 20_000_001, "same test in a merged record", {})

    state.merge(B, A, RULE, {"fingerprint": "ab"})

    assert [sheet.key for sheet in state.sheets_of(A)] == [
        (A, "CPT_1_Raw01.xlsx", "Data"),
        (A, "CPT_1_Raw01.xlsx", "Header"),
        (B, "CPT_2_Raw02.xlsx", "Data"),
        (B, "CPT_2_Raw02.xlsx", "Header"),
    ]
    assert state.sheets_of(B) == []
    assert state.profiles_of(B) == []
    assert [profile.velocity_profile_id for profile in state.profiles_of(A)] == [
        40_000_001
    ]
    assert state.holder(("cpt", 20_000_003)) == A
    assert state.holder(("velocity_profile", 40_000_001)) == A
    assert (state.merged[B].into, state.merged[B].distance_m) == (A, 0.0)
    assert state.survivor(B) == A
    assert [record.record_id for record in state.records_with("cpt")] == [A]
    # A test under the record it was read under is its own; one that came is not.
    assert state.is_own(("cpt", 20_000_001))
    assert not state.is_own(("cpt", 20_000_003))


def test_a_record_merged_twice_moves_only_what_still_stands() -> None:
    state = _state()
    state.merge(B, A, RULE, {})
    state.fold(("cpt", 20_000_003), 20_000_001, "same test in a merged record", {})

    state.merge(A, C, RULE, {})

    assert state.holder(("cpt", 20_000_001)) == C
    assert state.holder(("cpt", 20_000_002)) == C
    assert state.holder(("velocity_profile", 40_000_001)) == C
    assert state.holder(("borehole", 30_000_001)) == C
    assert not state.standing(("cpt", 20_000_003))
    assert [record.record_id for record in state.records_with("cpt")] == [C]
    assert state.tests_of(C, "cpt") == [("cpt", 20_000_001), ("cpt", 20_000_002)]


def test_a_record_merged_into_a_merged_record_points_at_the_survivor() -> None:
    state = _state()
    state.merge(B, A, RULE, {})

    state.merge(A, C, "near-identical readings", {})

    assert state.merged[A].into == C
    assert state.merged[B].into == C
    assert state.merged[B].rule == RULE
    assert state.survivor(B) == C
    assert state.holder(("cpt", 20_000_003)) == C
    assert not any(merged.into in state.merged for merged in state.merged.values())


def test_a_record_is_merged_once_and_into_a_record_that_stands() -> None:
    state = _state()
    state.merge(B, A, RULE, {})

    with pytest.raises(ValueError, match="merged"):
        state.merge(B, C, RULE, {})
    with pytest.raises(ValueError, match="merged"):
        state.merge(C, B, RULE, {})
    with pytest.raises(ValueError, match="itself"):
        state.merge(C, C, RULE, {})


def test_a_folded_test_stands_no_longer() -> None:
    state = _state()

    state.fold(("cpt", 20_000_003), 20_000_002, "same sounding in one record", {"m": 1})

    assert [sheet.cpt_id for sheet in state.sheets_of(B)] == [20_000_002, None]
    assert not state.standing(("cpt", 20_000_003))
    assert state.folded["cpt", 20_000_003].into == 20_000_002
    with pytest.raises(ValueError, match="does not stand"):
        state.holder(("cpt", 20_000_003))


def test_a_test_folded_into_a_test_that_is_folded_later_points_at_the_one_that_stands() -> (
    None
):
    """Found on the whole mirror: a copy within a record, whose record is then merged.

    Every id must resolve to a row: never to a test that is itself folded.
    """
    state = _state()
    state.fold(("cpt", 20_000_003), 20_000_002, "same sounding in one record", {"m": 1})

    state.fold(("cpt", 20_000_002), 20_000_001, "same test in a merged record", {})

    earlier = state.folded["cpt", 20_000_003]
    assert earlier.into == 20_000_001
    # Why it was folded is as it was.
    assert (earlier.rule, earlier.evidence) == ("same sounding in one record", {"m": 1})
    assert state.folded["cpt", 20_000_002].into == 20_000_001
    assert all(state.standing(("cpt", folded.into)) for folded in state.folded.values())


def test_folding_into_or_from_a_test_that_does_not_stand_raises() -> None:
    state = _state()
    state.fold(("cpt", 20_000_003), 20_000_002, "same sounding in one record", {})

    with pytest.raises(ValueError, match="does not stand"):
        state.fold(("cpt", 20_000_001), 20_000_003, "same sounding in one record", {})
    with pytest.raises(ValueError, match="does not stand"):
        state.fold(("cpt", 20_000_003), 20_000_002, "same sounding in one record", {})
    with pytest.raises(ValueError, match="itself"):
        state.fold(("cpt", 20_000_001), 20_000_001, "same sounding in one record", {})


def test_a_rejected_test_stands_no_longer_and_keeps_its_record() -> None:
    state = _state()

    state.reject(("cpt", 20_000_001), "constant column", {"qc_mpa": 0.0})

    assert not state.standing(("cpt", 20_000_001))
    assert state.rejected["cpt", 20_000_001].record_id == A
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [None]
    assert state.records_with("cpt") == [state.picture.records[B]]


def test_a_rejected_record_holds_nothing_and_is_no_survivor() -> None:
    state = _state()
    state.reject(("cpt", 20_000_001), "constant column", {})
    # A record that still holds a sheet of values is not left with nothing.
    with pytest.raises(ValueError, match="holds"):
        state.reject_record(A, 1)
    state.drop_sheet((A, "CPT_1_Raw01.xlsx", "Header"))

    state.reject_record(A, 1)

    assert state.rejected_records == {A: 1}
    assert state.sheets_of(A) == []
    with pytest.raises(ValueError, match="rejected"):
        state.merge(B, A, RULE, {})


def test_a_record_that_still_holds_a_test_is_not_rejected() -> None:
    state = _state()

    with pytest.raises(ValueError, match="holds"):
        state.reject_record(A, 0)


def test_a_sheet_of_values_can_be_dropped_and_a_sounding_cannot() -> None:
    state = _state()

    state.drop_sheet((A, "CPT_1_Raw01.xlsx", "Header"))

    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [20_000_001]
    with pytest.raises(ValueError, match="sounding"):
        state.drop_sheet((A, "CPT_1_Raw01.xlsx", "Data"))


def test_a_sheet_holds_its_own_values_and_what_it_is_given() -> None:
    state = _state()
    [sounding, header] = state.sheets_of(A)

    state.give(
        sounding, {"measured_gwl_m": 1.7, "measured_gwl_kind": "measured"}, header.key
    )

    assert state.values_of(sounding)["measured_gwl_m"] == 1.7
    assert state.values_of(sounding)["predrill_depth_m"] == 1.2
    assert state.values_of(header)["measured_gwl_kind"] is None
    assert state.given[sounding.key] == {
        "measured_gwl_m": (1.7, header.key),
        "measured_gwl_kind": ("measured", header.key),
    }
    # The sheet itself is as it was read.
    assert sounding.values["measured_gwl_m"] is None


def _places() -> State:
    """Three records about 11 m and 1.1 km north of the first, and one without a place."""
    return State(
        a_picture(
            [
                a_record(A),
                a_record(B, latitude=-43.4999),
                a_record(C, latitude=-43.49),
                a_record(10_000_004, latitude=None, longitude=None),
            ],
            [a_sheet(A, "a.csv", None, 1), a_sheet(B, "b.csv", None, 2)],
        )
    )


def test_the_distance_of_a_merge_is_to_the_record_that_finally_holds_its_tests() -> (
    None
):
    state = _places()
    state.merge(B, A, RULE, {})
    assert state.merged[B].distance_m == pytest.approx(11.1, abs=0.2)

    state.merge(A, C, RULE, {})

    # B points at C now, and its distance is the one to C.
    assert state.merged[B].into == C
    assert state.merged[B].distance_m == pytest.approx(1100.8, abs=5)
    assert state.merged[A].distance_m == pytest.approx(1111.9, abs=5)


def test_a_record_without_a_place_is_merged_with_no_distance() -> None:
    state = _places()

    state.merge(10_000_004, A, RULE, {})

    assert state.merged[10_000_004].distance_m is None


def test_a_test_that_others_were_folded_into_cannot_be_rejected() -> None:
    """Their ids would resolve to a test that is no row."""
    state = _state()
    state.fold(("cpt", 20_000_003), 20_000_002, "same sounding in one record", {})

    with pytest.raises(ValueError, match="folded into"):
        state.reject(("cpt", 20_000_002), "constant column", {})


def test_two_sheets_with_one_key_are_refused() -> None:
    """As two traces of one file and sheet would be: one would stand for both."""
    with pytest.raises(ValueError, match="two sheets"):
        State(
            a_picture(
                [a_record(A)],
                [a_sheet(A, "a.ags", None, 1), a_sheet(A, "a.ags", None, 2)],
            )
        )


def test_a_value_passed_on_names_the_sheet_that_states_it() -> None:
    state = _state()
    [sounding, header] = state.sheets_of(A)
    [other, *_] = state.sheets_of(B)
    state.give(sounding, {"measured_gwl_m": 1.7}, header.key)

    # The sounding holds the level now and passes it on: the header states it.
    state.give(other, {"measured_gwl_m": 1.7}, sounding.key)

    assert state.given[other.key] == {"measured_gwl_m": (1.7, header.key)}
    # What a sheet states itself is its own.
    state.give(other, {"predrill_depth_m": 1.2}, sounding.key)
    assert state.given[other.key]["predrill_depth_m"] == (1.2, sounding.key)


def test_the_profiles_of_a_sheet_are_in_the_order_of_their_columns_whatever_the_ids() -> (
    None
):
    state = State(
        a_picture(
            [a_record(A)],
            profiles=[
                a_profile(7, A, "s.xlsx", column="Vs 2"),
                a_profile(9, A, "s.xlsx", column="Vs 1"),
            ],
        )
    )

    assert [profile.velocity_profile_id for profile in state.profiles_of(A)] == [9, 7]


def _with_dilatometer_tests() -> State:
    """Record A with two dilatometer tests of one file, record B with one."""
    return State(
        a_picture(
            [a_record(A), a_record(B)],
            dilatometers=[
                a_dilatometer(
                    50_000_003, A, "D.ags", sheet="DMTT", name="S1", push="2"
                ),
                a_dilatometer(
                    50_000_002, A, "D.ags", sheet="DMTT", name="S1", push="1"
                ),
                a_dilatometer(50_000_001, B, "d.xlsx"),
            ],
        )
    )


def test_a_record_holds_its_dilatometer_tests_in_the_order_of_their_pushes() -> None:
    state = _with_dilatometer_tests()

    assert state.tests_of(A, "dilatometer") == [
        ("dilatometer", 50_000_002),
        ("dilatometer", 50_000_003),
    ]
    assert [record.record_id for record in state.records_with("dilatometer")] == [A, B]
    assert state.holder(("dilatometer", 50_000_001)) == B


def test_a_merge_moves_the_dilatometer_tests_to_the_survivor() -> None:
    state = _with_dilatometer_tests()

    state.merge(B, A, RULE, {})

    assert [test.dilatometer_id for test in state.dilatometers_of(A)] == [
        50_000_002,
        50_000_003,
        50_000_001,
    ]
    assert state.dilatometers_of(B) == []
    assert state.holder(("dilatometer", 50_000_001)) == A
    assert not state.is_own(("dilatometer", 50_000_001))


def test_a_folded_dilatometer_test_stands_no_longer() -> None:
    state = _with_dilatometer_tests()

    state.fold(("dilatometer", 50_000_003), 50_000_002, "same test", {})

    assert [test.dilatometer_id for test in state.dilatometers_of(A)] == [50_000_002]
    assert not state.standing(("dilatometer", 50_000_003))
    # The other kinds of test of the record are as they were.
    assert state.profiles_of(A) == []


def test_a_record_that_holds_a_dilatometer_test_is_not_rejected() -> None:
    state = _with_dilatometer_tests()

    with pytest.raises(ValueError, match="holds"):
        state.reject_record(B, 0)


def test_the_tests_of_a_kind_that_is_not_known_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown kind 'pressuremeter'"):
        _state().tests_of(A, "pressuremeter")


def test_a_record_is_left_out_only_if_it_holds_nothing() -> None:
    state = _state()
    state.reject(("cpt", 20_000_001), "constant column", {})

    assert not state.reject_record_if_empty(A, 1)
    assert state.rejected_records == {}
    state.drop_sheet((A, "CPT_1_Raw01.xlsx", "Header"))
    assert state.reject_record_if_empty(A, 1)
    assert state.rejected_records == {A: 1}
    assert not state.reject_record_if_empty(C, 0)


_MADE = {
    "borehole": lambda number, record, file: replace(
        a_hole(number, record), source_file=file
    ),
    "velocity_profile": lambda number, record, file: a_profile(number, record, file),
    "dilatometer": lambda number, record, file: a_dilatometer(number, record, file),
}


def _picture_of(kind: str, tests: list[Any]) -> Picture:
    """Records A and B, and the tests of one kind."""
    records = [a_record(A), a_record(B)]
    if kind == "borehole":
        return a_picture(records, holes=tests)
    if kind == "velocity_profile":
        return a_picture(records, profiles=tests)
    return a_picture(records, dilatometers=tests)


@pytest.mark.parametrize("kind", list(_MADE))
def test_a_record_holds_its_standing_tests_of_each_kind_in_the_order_of_the_source(
    kind: str,
) -> None:
    """Whatever the ids: by file, naturally (Raw2, Raw9, Raw10); a merged record's after."""
    made = _MADE[kind]
    tests: list[Any] = [
        made(3, A, "X_Raw10.xlsx"),
        made(1, A, "X_Raw9.xlsx"),
        made(2, A, "X_Raw2.xlsx"),
        made(4, B, "Y.xlsx"),
    ]
    state = State(_picture_of(kind, tests))
    id_column = shape.kind_of_test(kind).id_column

    def ids(record: int) -> list[int]:
        return [getattr(test, id_column) for test in state.of(kind, record)]

    assert ids(A) == [2, 1, 3]
    state.fold((kind, 1), 2, "same test in a merged record", {})
    state.merge(B, A, RULE, {})

    assert ids(A) == [2, 3, 4]
    assert ids(B) == []
    assert state.tests_of(A, kind) == [(kind, 2), (kind, 3), (kind, 4)]
