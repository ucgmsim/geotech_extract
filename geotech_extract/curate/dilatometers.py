"""Keep each dilatometer test once, under the record that stands.

A dilatometer test belongs to its record and moves with it when the record
is merged into another. The record that stands may then hold the same test
twice: its own and the merged record's. The same test found twice in one
record's files is one test too. No record is merged because its dilatometer
tests are those of another, and no test is left out for its data.
"""

from collections import defaultdict

from geotech_extract.curate import identical
from geotech_extract.curate.picture import Dilatometer
from geotech_extract.curate.state import DILATOMETER, State
from geotech_extract.db import shape


def consolidate(state: State) -> None:
    """Fold the copies of each dilatometer test of each record into one.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.

    Notes
    -----
    Two tests a record holds are the same if they have the same readings:
    the depth, the readings A, B and C and the corrected pressures p0, p1
    and p2, reading for reading. Of copies, one read from a file of the
    investigation stands before one read from an AGS file, then the
    record's own before one that came by a merge, then the first in the
    order of the source.
    """
    for record in state.records_with(DILATOMETER):
        same: dict[tuple, list[Dilatometer]] = defaultdict(list)
        for test in state.dilatometers_of(record.record_id):
            same[test.readings].append(test)
        for copies in same.values():
            own = {
                test.dilatometer_id: state.is_own((DILATOMETER, test.dilatometer_id))
                for test in copies
            }
            stands, *others = sorted(
                copies,
                key=lambda test: (
                    test.source_kind != shape.FILE_OF_THE_INVESTIGATION,
                    not own[test.dilatometer_id],
                ),
            )
            for test in others:
                both_its_own = own[test.dilatometer_id] and own[stands.dilatometer_id]
                state.fold(
                    (DILATOMETER, test.dilatometer_id),
                    stands.dilatometer_id,
                    shape.SAME_DILATOMETER_TEST_IN_ONE_RECORD
                    if both_its_own
                    else shape.SAME_TEST_IN_A_MERGED_RECORD,
                    {},
                )


def same_in_two_records(state: State) -> list[dict]:
    """Tell of the dilatometer tests that two records hold with the same readings.

    Parameters
    ----------
    state : State
        What stands, once the copies within each record are folded.

    Returns
    -------
    list[dict]
        A row of the report of what is the same and not merged
        (``identical.NOT_MERGED_COLUMNS``) for each pair of standing tests
        of two records with the same readings: the depth, the readings A,
        B and C and the corrected pressures, reading for reading. Both
        tests stand.
    """
    return identical.same_in_two_records(
        state,
        DILATOMETER,
        (
            (record.record_id, test.dilatometer_id, test.readings, len(test.readings))
            for record in state.records_with(DILATOMETER)
            for test in state.dilatometers_of(record.record_id)
        ),
    )
