"""Who holds what now, and every decision of curation."""

import pytest

from geotech_extract.curate.state import State
from tests.curate.making import a_hole, a_picture, a_profile, a_record, a_sheet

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

    state.merge(B, A, RULE, 12.5, {"fingerprint": "ab"})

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
    assert (state.merged[B].into, state.merged[B].distance_m) == (A, 12.5)
    assert state.survivor(B) == A
    assert [record.record_id for record in state.records_with("cpt")] == [A]
    # A test under the record it was read under is its own; one that came is not.
    assert state.is_own(("cpt", 20_000_001))
    assert not state.is_own(("cpt", 20_000_003))


def test_a_record_merged_into_a_merged_record_points_at_the_survivor() -> None:
    state = _state()
    state.merge(B, A, RULE, 1.0, {})

    state.merge(A, C, "near-identical readings", 2.0, {})

    assert state.merged[A].into == C
    assert state.merged[B].into == C
    assert state.merged[B].rule == RULE
    assert state.survivor(B) == C
    assert state.holder(("cpt", 20_000_003)) == C
    assert not any(merged.into in state.merged for merged in state.merged.values())


def test_a_record_is_merged_once_and_into_a_record_that_stands() -> None:
    state = _state()
    state.merge(B, A, RULE, 1.0, {})

    with pytest.raises(ValueError, match="merged"):
        state.merge(B, C, RULE, 1.0, {})
    with pytest.raises(ValueError, match="merged"):
        state.merge(C, B, RULE, 1.0, {})
    with pytest.raises(ValueError, match="itself"):
        state.merge(C, C, RULE, 0.0, {})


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
        state.merge(B, A, RULE, 1.0, {})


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
