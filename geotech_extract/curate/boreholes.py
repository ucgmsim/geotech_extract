"""Make one borehole of the readings of a record.

A record's borehole is often read twice: from its AGS file and from the
log in its PDF. The two are one hole (in 1,911 of the 2,080 records of the
mirror whose depths of tests differ, a test of the PDF lies within 0.1 m
of one of the AGS file), and each part of the hole is taken whole from one
reading: from the AGS file where it has the part, else from the PDF. After
a merge of records a record can also hold two readings of one kind; they
are one hole too.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from geotech_extract.curate.picture import Hole, Readings
from geotech_extract.curate.state import BOREHOLE, State
from geotech_extract.db import shape

GAP_LIMIT_M = 0.5
"""Readings whose tests typically lie farther apart than this are not one
borehole read twice: they are left as two, and listed."""

_AGS = "AGS"


@dataclass(frozen=True)
class Parts:
    """The readings that the parts of a borehole are taken from.

    Attributes
    ----------
    tests_from : int or None
        The reading that gives the SPT tests; None if none has any.
    layers_from : int or None
        The reading that gives the soil layers.
    density_from : int or None
        The reading that gives the density terms.
    level_from : int
        The reading that gives the groundwater level and the diameters.
    efficiency_from : int or None
        The reading that gives the hammer efficiency.
    """

    tests_from: int | None
    layers_from: int | None
    density_from: int | None
    level_from: int
    efficiency_from: int | None


def typical_gap_m(
    depths: Sequence[float], other_depths: Sequence[float]
) -> float | None:
    """Say how far the tests of one reading typically lie from those of another.

    Parameters
    ----------
    depths : Sequence[float]
        The depths of the tests of one reading.
    other_depths : Sequence[float]
        Those of the other.

    Returns
    -------
    float or None
        The median, over the tests of the first, of the distance in depth
        to the nearest test of the other; None if either has none. One
        test read at a wrong depth does not move it.
    """
    if not depths or not other_depths:
        return None
    return statistics.median(
        min(abs(depth - other) for other in other_depths) for depth in depths
    )


def _parts(order: Sequence[Hole]) -> Parts:
    """Say which reading gives each part of a borehole.

    Parameters
    ----------
    order : Sequence[Hole]
        The readings that are one borehole, the one that stands first and
        the others in the order of preference.

    Returns
    -------
    Parts
        For the tests, the layers, the density terms and the efficiency:
        the first reading that has the part. The level and the diameters
        are those of the first AGS reading, else of the reading that
        stands.
    """

    def first(has: str) -> int | None:
        """Give the first reading that has a part.

        Parameters
        ----------
        has : str
            The attribute of a reading that says how much of the part it
            has.

        Returns
        -------
        int or None
            Its id; None if no reading has the part.
        """
        return next((hole.borehole_id for hole in order if getattr(hole, has)), None)

    return Parts(
        tests_from=first("tests"),
        layers_from=first("layers"),
        density_from=first("density_layers"),
        level_from=next(
            (hole.borehole_id for hole in order if hole.kind == _AGS),
            order[0].borehole_id,
        ),
        efficiency_from=next(
            (
                hole.borehole_id
                for hole in order
                if hole.hammer_efficiency_percent is not None
            ),
            None,
        ),
    )


def consolidate(state: State, readings: Readings, not_merged: list[dict]) -> None:
    """Fold the readings of each borehole record into one borehole.

    Parameters
    ----------
    state : State
        What stands; the decisions and the parts of each borehole are
        recorded in it.
    readings : Readings
        Where the tests are read.
    not_merged : list[dict]
        Gains a row (the columns of
        ``geotech_extract.curate.identical.NOT_MERGED_COLUMNS``) for each
        PDF reading that is left a borehole of its own.

    Notes
    -----
    The readings of a record are taken in this order: an AGS reading
    before a PDF reading; the record's own before one that came by a
    merge; then the order of the source. The first stands and carries the
    id of the borehole. Where it is an AGS reading with tests and the
    tests of a PDF reading typically lie more than ``GAP_LIMIT_M`` from
    its tests, nothing of the record is folded. Else every other reading
    is folded into the first.
    """
    for record in state.records_with(BOREHOLE):
        holes = state.holes_of(record.record_id)
        order = sorted(
            holes,
            key=lambda hole: (
                hole.kind != _AGS,
                not state.is_own((BOREHOLE, hole.borehole_id)),
            ),
        )
        stands = order[0]
        depths = {
            hole.borehole_id: [test[0] for test in readings.tests(hole.borehole_id)]
            for hole in order
            if hole.tests
        }
        gaps = {
            hole.borehole_id: (
                typical_gap_m(depths[hole.borehole_id], depths[stands.borehole_id])
                if hole.borehole_id in depths and stands.borehole_id in depths
                else None
            )
            for hole in order[1:]
        }
        apart = [
            hole
            for hole in order[1:]
            if stands.kind == _AGS
            and hole.kind != _AGS
            and (gaps[hole.borehole_id] or 0.0) > GAP_LIMIT_M
        ]
        if apart:
            for hole in order:
                state.parts[hole.borehole_id] = _parts([hole])
            not_merged.extend(
                {
                    "kind": BOREHOLE,
                    "source_record_id_a": record.number,
                    "source_record_id_b": record.number,
                    "record_id_a": record.record_id,
                    "record_id_b": record.record_id,
                    "test_id_a": stands.borehole_id,
                    "test_id_b": hole.borehole_id,
                    "investigation_name_a": record.name,
                    "investigation_name_b": record.name,
                    "distance_m": 0.0,
                    "n_readings": hole.tests,
                    "reason": (
                        f"the tests of the PDF lie {gaps[hole.borehole_id]:.2f} m "
                        "from those of the AGS file: two boreholes, or one read "
                        "wrongly"
                    ),
                }
                for hole in apart
            )
            continue
        state.parts[stands.borehole_id] = _parts(order)
        for hole in order[1:]:
            state.fold(
                (BOREHOLE, hole.borehole_id),
                stands.borehole_id,
                shape.AGS_AND_PDF_OF_ONE_BOREHOLE
                if hole.kind != stands.kind
                else shape.SAME_TEST_IN_A_MERGED_RECORD,
                {"typical_gap_m": gaps[hole.borehole_id]},
            )
