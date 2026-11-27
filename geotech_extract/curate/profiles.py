"""Keep each velocity profile once, under the record that stands.

A velocity profile belongs to its record and moves with it when the record
is merged into another. The record that stands may then hold the same
profile twice: its own and the merged record's. The same profile found
twice in one record's files is one profile too.
"""

from collections import defaultdict

from geotech_extract.curate import identical
from geotech_extract.curate.picture import Profile
from geotech_extract.curate.state import PROFILE, State
from geotech_extract.db import shape


def consolidate(state: State) -> None:
    """Fold the copies of each velocity profile of each record into one.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.

    Notes
    -----
    Two profiles a record holds are the same if they are of the same
    wave, give their depths in the same way and have the same readings.
    Of copies, one read from a file of the investigation stands before
    one read from an AGS file, then the record's own before one that came
    by a merge, then the first in the order of the source.
    """
    for record in state.records_with(PROFILE):
        same: dict[tuple, list[Profile]] = defaultdict(list)
        for profile in state.profiles_of(record.record_id):
            same[(profile.wave_type, profile.depth_kind, profile.readings)].append(
                profile
            )
        for copies in same.values():
            own = {
                profile.velocity_profile_id: state.is_own(
                    (PROFILE, profile.velocity_profile_id)
                )
                for profile in copies
            }
            stands, *others = sorted(
                copies,
                key=lambda profile: (
                    profile.source_kind != shape.FILE_OF_THE_INVESTIGATION,
                    not own[profile.velocity_profile_id],
                ),
            )
            for profile in others:
                both_its_own = (
                    own[profile.velocity_profile_id] and own[stands.velocity_profile_id]
                )
                state.fold(
                    (PROFILE, profile.velocity_profile_id),
                    stands.velocity_profile_id,
                    shape.SAME_PROFILE_IN_ONE_RECORD
                    if both_its_own
                    else shape.SAME_TEST_IN_A_MERGED_RECORD,
                    {},
                )


def same_in_two_records(state: State) -> list[dict]:
    """Tell of the velocity profiles that two records hold with the same readings.

    Parameters
    ----------
    state : State
        What stands, once the copies within each record are folded.

    Returns
    -------
    list[dict]
        A row of the report of what is the same and not merged
        (``identical.NOT_MERGED_COLUMNS``) for each pair of standing
        profiles of two records that are of the same wave, give their
        depths in the same way and have the same readings. Both profiles
        stand.
    """
    return identical.same_in_two_records(
        state,
        PROFILE,
        (
            (
                record.record_id,
                profile.velocity_profile_id,
                (profile.wave_type, profile.depth_kind, profile.readings),
                len(profile.readings),
            )
            for record in state.records_with(PROFILE)
            for profile in state.profiles_of(record.record_id)
        ),
    )
