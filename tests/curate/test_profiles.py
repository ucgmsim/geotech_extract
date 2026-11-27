"""A velocity profile is kept once, under the record that stands."""

from geotech_extract.curate import profiles
from geotech_extract.curate.state import State
from tests.curate.making import a_picture, a_profile, a_record

A, B = 10_000_001, 10_000_002
READINGS = ((1.5, 180.0), (2.5, 210.0))


def test_a_profile_of_a_merged_record_is_under_the_survivor() -> None:
    state = State(a_picture([a_record(A), a_record(B)], profiles=[a_profile(1, B)]))
    state.merge(B, A, "identical readings", {})

    profiles.consolidate(state)

    assert [profile.velocity_profile_id for profile in state.profiles_of(A)] == [1]
    assert state.folded == {}


def test_the_same_profile_twice_in_a_record_is_kept_once() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            profiles=[
                a_profile(5, A, "VsVp_1_Raw02.xlsx", READINGS),
                a_profile(9, A, "VsVp_1_Raw01.xlsx", READINGS),
            ],
        )
    )

    profiles.consolidate(state)

    # The first in the order of the source stands, whatever the ids.
    assert [profile.velocity_profile_id for profile in state.profiles_of(A)] == [9]
    folded = state.folded["velocity_profile", 5]
    assert (folded.into, folded.rule) == (9, "same profile in one record")


def test_the_survivors_own_profile_stands_over_the_merged_records() -> None:
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            profiles=[a_profile(1, A, readings=READINGS), a_profile(2, B, readings=READINGS)],
        )
    )  # fmt: skip
    # B stands; what came from A is not its own, though A is first in the source.
    state.merge(A, B, "identical readings", {})

    profiles.consolidate(state)

    assert [profile.velocity_profile_id for profile in state.profiles_of(B)] == [2]
    assert state.folded["velocity_profile", 1].rule == "same test in a merged record"


def test_profiles_that_differ_in_one_reading_are_two() -> None:
    state = State(
        a_picture(
            [a_record(A)],
            profiles=[
                a_profile(1, A, "a.xlsx", READINGS),
                a_profile(2, A, "b.xlsx", ((1.5, 180.0), (2.5, 211.0))),
            ],
        )
    )

    profiles.consolidate(state)

    assert len(state.profiles_of(A)) == 2
    assert state.folded == {}


def test_a_profile_of_a_file_of_the_investigation_stands_over_one_of_an_ags_file() -> (
    None
):
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            profiles=[
                # A's own profile is of its AGS file; B's is of a workbook.
                a_profile(1, A, "SDMT_1_AGS01.ags", READINGS, "DMTT", "DMTT_SWV", "AGS file"),
                a_profile(2, B, "SDMT_2_Raw01.xlsx", READINGS),
            ],
        )
    )  # fmt: skip
    state.merge(B, A, "identical readings", {})

    profiles.consolidate(state)

    assert [profile.velocity_profile_id for profile in state.profiles_of(A)] == [2]
    assert state.folded["velocity_profile", 1].into == 2


def test_the_same_profile_under_two_records_is_told_and_nothing_is_merged() -> None:
    state = State(
        a_picture(
            [a_record(A, name="XH03"), a_record(B, name="XH14", latitude=None)],
            profiles=[
                a_profile(1, A, "a.xlsx", READINGS),
                a_profile(2, B, "b.xlsx", READINGS),
                # The same depths and another velocity: another profile.
                a_profile(3, B, "b.xlsx", ((1.5, 180.0), (2.5, 215.0)), column="Vs 2"),
            ],
        )
    )

    profiles.consolidate(state)
    told = profiles.same_in_two_records(state)

    assert (state.folded, state.merged) == ({}, {})
    assert told == [
        {
            "kind": "velocity_profile",
            "source_record_id_a": "1",
            "source_record_id_b": "2",
            "record_id_a": A,
            "record_id_b": B,
            "test_id_a": 1,
            "test_id_b": 2,
            "investigation_name_a": "XH03",
            "investigation_name_b": "XH14",
            # The second record has no place.
            "distance_m": None,
            "n_readings": 2,
            "reason": "records are not merged for this kind of test",
        }
    ]
