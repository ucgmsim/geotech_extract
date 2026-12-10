"""Make one borehole of the readings of a record.

A record's borehole is often read twice: from its AGS file and from the
log in its PDF. The two are one hole (in 1,911 of the 2,080 records of the
mirror whose depths of tests differ, a test of the PDF lies within 0.1 m
of one of the AGS file), and each part of the hole is taken whole from one
reading: from the AGS file where it has the part, else from the PDF. After
a merge of records a record also holds the readings of the records merged
into it; they are the same hole, and what one of them has and the others
lack (a groundwater level, the density terms) is not lost.

Where it sits in a run: pass 6 of ``gex curate`` (``run._run_the_passes``)
calls :func:`consolidate`, after the merges of records, so that a record
also holds the readings of the records merged into it. It records each fold
and the :class:`Parts` of each borehole in the state; ``curate/write.py``
then takes each part from the reading that the parts name;
``borehole.spt_source_file`` and ``borehole.soil_source_file`` name the
files of the tests and of the layers.

When you would change it: to take a part of a borehole from another reading
first (:func:`consolidate` orders the readings, :func:`_parts` takes the
first that has each part). Why the AGS reading comes first, and the counts
above: docs/methods/curation.md, rule 5.

Be careful: the rule (``AGS and PDF of one borehole``, or
``same test in a merged record`` for two readings of one kind) and the
typical gap (``typical_gap_m``) are stored in ``merged_test``. A reading
whose tests lie more than ``GAP_LIMIT_M`` from those of the borehole is a
row of ``reports/curation/borehole_readings_apart.csv``
(``APART_COLUMNS``).
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from geotech_extract.curate.picture import Hole, Readings
from geotech_extract.curate.state import BOREHOLE, State
from geotech_extract.db import shape

GAP_LIMIT_M = 0.5
"""Readings whose tests typically lie farther apart than this are listed:
the borehole was read at other depths from one file than from the other."""

APART_COLUMNS = (
    "source_record_id",
    "record_id",
    "investigation_name",
    "borehole_id",
    "tests_from",
    "tests",
    "other_borehole_id",
    "other_file",
    "other_tests",
    "typical_gap_m",
)
"""The columns of the report of readings of one borehole whose tests lie
apart."""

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
    level_from : int or None
        The reading that gives the groundwater level.
    efficiency_from : int or None
        The reading that gives the hammer efficiency.
    diameter_from : int or None
        The reading that gives the diameter of the hole.
    casing_from : int or None
        The reading that gives the diameter of the casing.
    """

    tests_from: int | None
    layers_from: int | None
    density_from: int | None
    level_from: int | None
    efficiency_from: int | None
    diameter_from: int | None
    casing_from: int | None


def typical_gap_m(
    depths: Sequence[float], other_depths: Sequence[float]
) -> float | None:
    """Say how far the tests of two readings of a borehole typically lie apart.

    Parameters
    ----------
    depths : Sequence[float]
        The depths of the tests of one reading.
    other_depths : Sequence[float]
        Those of the other.

    Returns
    -------
    float or None
        The median, over the tests of one reading, of the distance in
        depth to the nearest test of the other, taken both ways and the
        smaller of the two kept (a log that only goes deeper than the
        other has no gap); to the millimetre. None if either has no test.
        One test read at a wrong depth does not move it.
    """
    if not depths or not other_depths:
        return None

    def one_way(these: Sequence[float], those: Sequence[float]) -> float:
        """Give the typical distance from the tests of one to those of the other.

        Parameters
        ----------
        these : Sequence[float]
            The depths gone through.
        those : Sequence[float]
            The depths they are held against.

        Returns
        -------
        float
            The median distance to the nearest.
        """
        return statistics.median(
            min(abs(depth - other) for other in those) for depth in these
        )

    return round(min(one_way(depths, other_depths), one_way(other_depths, depths)), 3)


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
        For each part, the first reading that has it.
    """

    def first(has: str) -> int | None:
        """Give the first reading that has a part.

        Parameters
        ----------
        has : str
            The attribute of a reading that holds the part, or says how
            much of it the reading has.

        Returns
        -------
        int or None
            Its id; None if no reading has the part.
        """
        return next(
            (hole.borehole_id for hole in order if getattr(hole, has) not in (None, 0)),
            None,
        )

    return Parts(
        tests_from=first("tests"),
        layers_from=first("layers"),
        density_from=first("density_layers"),
        level_from=first("measured_gwl_m"),
        efficiency_from=first("hammer_efficiency_percent"),
        diameter_from=first("borehole_diameter_mm"),
        casing_from=first("casing_diameter_mm"),
    )


def consolidate(state: State, readings: Readings, apart: list[dict]) -> None:
    """Make one borehole of the readings that each borehole record holds.

    Parameters
    ----------
    state : State
        What stands; the decisions and the parts of each borehole are
        recorded in it.
    readings : Readings
        Where the tests are read.
    apart : list[dict]
        Gains a row (``APART_COLUMNS``) for each reading whose tests
        typically lie more than ``GAP_LIMIT_M`` from those of the reading
        the tests are taken from.

    Notes
    -----
    A record is one borehole. Its readings (its own, and those that came
    with records merged into it) are taken in this order: an AGS reading
    before a PDF reading; the record's own before one that came by a
    merge; then the order of the source. The first stands and carries the
    id of the borehole; every other is folded into it; each part is taken
    whole from the first reading that has it. How far the tests of a
    folded reading lie from those that are kept is recorded with the
    fold, and listed where it is much: the same hole read at other depths
    (a log that prints a test at the end of its drive), which is worth a
    look at the reader, not a second hole.
    """
    for record in state.records_with(BOREHOLE):
        order = sorted(
            state.holes_of(record.record_id),
            key=lambda hole: (
                hole.kind != _AGS,
                not state.is_own((BOREHOLE, hole.borehole_id)),
            ),
        )
        stands = order[0]
        parts = _parts(order)
        state.parts[stands.borehole_id] = parts
        by_id = {hole.borehole_id: hole for hole in order}
        kept = (
            []
            if parts.tests_from is None
            else [test[0] for test in readings.tests(parts.tests_from)]
        )
        for hole in order[1:]:
            gap = None
            if hole.tests and hole.borehole_id != parts.tests_from:
                gap = typical_gap_m(
                    [test[0] for test in readings.tests(hole.borehole_id)], kept
                )
            if gap is not None and gap > GAP_LIMIT_M:
                apart.append(
                    {
                        "source_record_id": record.number,
                        "record_id": record.record_id,
                        "investigation_name": record.name,
                        "borehole_id": stands.borehole_id,
                        "tests_from": by_id[parts.tests_from].source_file,  # ty: ignore[invalid-argument-type]
                        "tests": len(kept),
                        "other_borehole_id": hole.borehole_id,
                        "other_file": hole.source_file,
                        "other_tests": hole.tests,
                        "typical_gap_m": gap,
                    }
                )
            state.fold(
                (BOREHOLE, hole.borehole_id),
                stands.borehole_id,
                shape.AGS_AND_PDF_OF_ONE_BOREHOLE
                if hole.kind != stands.kind
                else shape.SAME_TEST_IN_A_MERGED_RECORD,
                {"typical_gap_m": gap},
            )
