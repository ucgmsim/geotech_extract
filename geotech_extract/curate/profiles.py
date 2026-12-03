"""Keep each velocity profile once, under the record that stands.

A velocity profile belongs to its record and moves with it when the record
is merged into another. The record that stands may then hold the same
profile twice: its own and the merged record's. The same profile found
twice in one record's files is one profile too.
"""

from geotech_extract.curate import identical
from geotech_extract.curate.picture import Profile
from geotech_extract.curate.state import PROFILE, State
from geotech_extract.db import shape


def _content(profile: Profile) -> tuple:
    """Give what two velocity profiles are the same by.

    Parameters
    ----------
    profile : Profile
        A profile.

    Returns
    -------
    tuple
        Its wave, how it gives its depths, and its readings.
    """
    return (profile.wave_type, profile.depth_kind, profile.readings)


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
    identical.fold_copies(state, PROFILE, _content, shape.SAME_PROFILE_IN_ONE_RECORD)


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
    return identical.same_in_two_records(state, PROFILE, _content)
