"""Choose which of the records that hold one test stands for them."""

from collections.abc import Collection, Mapping, Sequence

from geotech_extract.curate.picture import Readings, Record, source_order
from geotech_extract.curate.state import CPT, State, Test
from geotech_extract.db import shape


def readings_of(test: Test, readings: Readings) -> int:
    """Count the readings of a test.

    Parameters
    ----------
    test : Test
        A sounding or a reading of a borehole.
    readings : Readings
        Where the readings are read.

    Returns
    -------
    int
        The readings of the trace, or the SPT tests of the reading.
    """
    kind, number = test
    if kind == CPT:
        return int(readings.trace(number).shape[0])
    return len(readings.tests(number))


def choose(
    records: Sequence[Record],
    matched: Mapping[int, Collection[Test]],
    state: State,
    readings: Readings,
    completeness: Mapping[int, tuple[int, float]] | None = None,
) -> Record:
    """Choose the record that stands for a group of records.

    Parameters
    ----------
    records : Sequence[Record]
        The records of the group.
    matched : Mapping[int, Collection[Test]]
        For each record, by its id: its tests that are the same as a test
        of another record of the group.
    state : State
        What each record holds.
    readings : Readings
        Where the readings are read.
    completeness : Mapping[int, tuple[int, float]] or None, optional
        For each record: the most channels with a value in any of its
        traces, and its widest span of depth. Where given, these come
        before the count of readings, so that the most complete copy
        stands.

    Returns
    -------
    Record
        The first of the records by: where ``completeness`` is given,
        the most channels and the widest span (so that the copy that
        stands covers the others, and no sounding is left twice); then a
        matched sounding that is not from an AGS file (a record all of
        whose matched soundings are from AGS files stands only among its
        like); then the most readings in tests that are not matched (what
        a record has beyond the copy); then the most columns of its row
        that are not empty; then the order of the source.
    """

    def merit(record: Record) -> tuple:
        """Give what a record is ordered by, the best first.

        Parameters
        ----------
        record : Record
            A record of the group.

        Returns
        -------
        tuple
            The parts of the rule above, each so that less is better.
        """
        its = set(matched.get(record.record_id, ()))
        soundings = [state.sounding(number) for kind, number in its if kind == CPT]
        only_from_ags = bool(soundings) and all(
            sheet.trace_origin != shape.FILE_OF_THE_INVESTIGATION for sheet in soundings
        )
        channels, span = (completeness or {}).get(record.record_id, (0, 0.0))
        kinds = {kind for kind, _ in its} or {CPT}
        beyond = sum(
            readings_of(test, readings)
            for kind in kinds
            for test in state.tests_of(record.record_id, kind)
            if test not in its
        )
        return (
            -channels,
            -span,
            only_from_ags,
            -beyond,
            -record.filled,
            source_order(record),
        )

    return min(records, key=merit)
