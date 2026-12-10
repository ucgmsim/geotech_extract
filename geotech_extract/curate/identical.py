"""Merge the records that hold identical readings.

Two records with a sounding of exactly the same readings are one
investigation uploaded twice, wherever they are listed. Two borehole
records with the same SPT tests are one borehole only if nothing says they
are two: the boreholes of one site can come out of their files with the
same tests, and a log can be filed a second time far away.

Where it sits in a run: passes 4 and 5 of ``gex curate``
(``run._run_the_passes``) call :func:`merge` for the soundings, then for
the boreholes, each time before ``near.merge``. A sounding is known by the
fingerprint of its readings (``picture.Readings.fingerprint``), a log of
SPT tests by :func:`compute_trace_hash`. Each group of records that share a
test is merged by :func:`apply`, which ``curate/near.py`` calls too: it asks
``survivor.choose`` which record stands, has ``values.fill_from`` give the
sounding that stands what a copy states and it lacks, and records each fold
and each merge in the state. :func:`fold_copies` and
:func:`same_in_two_records` serve ``curate/profiles.py`` and
``curate/dilatometers.py``.

When you would change it: to merge borehole records within another
distance or on fewer readings, change ``max_distance_m`` or
``min_readings`` under ``[parameters.curation.identical.same_borehole]``.
Why each rule is so: docs/methods/curation.md, rules 3 and 4.

Be careful: why two records with the same readings are not merged is
stored, in words, in the column ``reason`` of
``reports/curation/not_merged.csv`` (``NOT_MERGED_COLUMNS``). The
fingerprint, and the ``folded_copies`` that show a pair, are stored in the
``evidence`` of ``merged_record`` and ``merged_test``.
``tests/curate/test_small_pieces.py``
pins what :func:`compute_trace_hash` takes for equal: nothing and
not-a-number are one, the count 12 is the number 12.0, and words are
compared as written (``N=50+`` is not ``N=50``).
"""

import hashlib
import math
import operator
import struct
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from itertools import combinations
from typing import Any

from geotech_extract.curate import survivor, values
from geotech_extract.curate.groups import connected_components_from_edges
from geotech_extract.curate.picture import Readings, Record
from geotech_extract.curate.soundings import lies_within
from geotech_extract.curate.state import BOREHOLE, CPT, State, Test
from geotech_extract.db import shape
from geotech_extract.sounding_names import sounding_relation

# Fixed 8-byte sentinel for NULL/NaN values. Distinct from any IEEE 754 double
# representation by construction (the leading 4 bytes are zero, the trailing
# 4 are ASCII 'NaN_').
_NULL_SENTINEL = b"\x00\x00\x00\x00NaN_"

# Type discriminator bytes — prefixed before each encoded value so that a
# string representation of a number never collides with the numeric encoding,
# and NULL/NaN never collides with either.
_TYPE_NULL = b"\x00"
_TYPE_NUMERIC = b"\x01"
_TYPE_STRING = b"\x02"


def _encode_value(v: object) -> bytes:
    """Write a value so that nothing, a number and words never look alike.

    Parameters
    ----------
    v : object
        A value of a row.

    Returns
    -------
    bytes
        A byte that says which of the three it is, then the value.
    """
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return _TYPE_NULL + _NULL_SENTINEL
    if isinstance(v, (int, float)) and math.isfinite(float(v)):
        return _TYPE_NUMERIC + struct.pack("<d", float(v))
    encoded = str(v).encode("utf-8")
    return _TYPE_STRING + struct.pack("<I", len(encoded)) + encoded


def compute_trace_hash(rows: Iterable[Sequence[object]]) -> bytes:
    """Make the fingerprint of the rows of a trace.

    Parameters
    ----------
    rows : Iterable[Sequence[object]]
        The rows in the order they are to be compared in (by depth), each
        with its values in one order of columns. A value is a number,
        nothing, or words (a blow count reported as ``N=50+``).

    Returns
    -------
    bytes
        A digest of 16 bytes. Two traces share it only if they have the
        same rows in the same order: nothing and not-a-number are one;
        numbers are compared as doubles, unrounded (so the count 12 is
        the number 12.0); words are compared as written, and never equal
        a number.
    """
    h = hashlib.blake2b(digest_size=16)
    for row in rows:
        for v in row:
            h.update(_encode_value(v))
    return h.digest()


NOT_MERGED_COLUMNS = (
    "kind",
    "source_record_id_a",
    "source_record_id_b",
    "record_id_a",
    "record_id_b",
    "test_id_a",
    "test_id_b",
    "investigation_name_a",
    "investigation_name_b",
    "distance_m",
    "n_readings",
    "reason",
)
"""The columns of the report of readings that are the same and not merged."""

_IN_A_GROUP_NOT_MERGED = "in a group with boreholes that are not merged"
NOT_MERGED_FOR_THIS_KIND = "records are not merged for this kind of test"

Pair = tuple[Test, Test]


def fold_copies(
    state: State, kind: str, content_of: Callable[[Any], Hashable], in_one_record: str
) -> None:
    """Fold the copies of each test of a kind that a record holds into one.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    kind : str
        The kind of the tests: ``velocity_profile`` or ``dilatometer``, a
        test of which has an id, ``source_kind`` and ``readings``.
    content_of : Callable[[Any], Hashable]
        What two tests of the kind are the same by.
    in_one_record : str
        The rule of ``merged_test`` by which two tests that a record read
        itself are one.

    Notes
    -----
    Of copies, one read from a file of the investigation stands before one
    read from an AGS file, then the record's own before one that came by a
    merge, then the first in the order of the source. A copy is folded by
    ``in_one_record`` if both it and the test that stands are the record's
    own, else as the same test in a merged record.
    """
    number = operator.attrgetter(shape.kind_of_test(kind).id_column)
    for record in state.records_with(kind):
        same: dict[Hashable, list[Any]] = defaultdict(list)
        for test in state.of(kind, record.record_id):
            same[content_of(test)].append(test)
        for copies in same.values():
            own = {number(test): state.is_own((kind, number(test))) for test in copies}
            stands, *others = sorted(
                copies,
                key=lambda test: (
                    test.source_kind != shape.FILE_OF_THE_INVESTIGATION,
                    not own[number(test)],
                ),
            )
            for test in others:
                both_its_own = own[number(test)] and own[number(stands)]
                state.fold(
                    (kind, number(test)),
                    number(stands),
                    in_one_record
                    if both_its_own
                    else shape.SAME_TEST_IN_A_MERGED_RECORD,
                    {},
                )


def same_in_two_records(
    state: State, kind: str, content_of: Callable[[Any], Hashable]
) -> list[dict]:
    """Tell of the tests of a kind that two records hold with the same readings.

    Records are merged for the soundings and the boreholes they share, not
    for their velocity profiles or dilatometer tests. Where two records
    hold the same profile or test, both stand, and the report of what is
    the same and not merged says so: who counts the tests of the database
    counts such a one twice.

    Parameters
    ----------
    state : State
        What stands, once the copies within each record are folded.
    kind : str
        The kind of the tests: ``velocity_profile`` or ``dilatometer``, a
        test of which has an id and ``readings``.
    content_of : Callable[[Any], Hashable]
        What two tests of the kind are the same by.

    Returns
    -------
    list[dict]
        A row (``NOT_MERGED_COLUMNS``) for each pair of standing tests of
        two records that are the same.
    """
    number = operator.attrgetter(shape.kind_of_test(kind).id_column)
    same: dict[Hashable, list[tuple[int, int, int]]] = defaultdict(list)
    for record in state.records_with(kind):
        for test in state.of(kind, record.record_id):
            same[content_of(test)].append(
                (record.record_id, number(test), len(test.readings))
            )
    rows = []
    for alike in same.values():
        for (one, test_id, count), (other, other_id, _) in combinations(alike, 2):
            if one == other:
                continue
            rows.append(
                _not_merged_row(
                    state,
                    kind,
                    (one, test_id),
                    (other, other_id),
                    count,
                    NOT_MERGED_FOR_THIS_KIND,
                )
            )
    return rows


def _not_merged_row(
    state: State,
    kind: str,
    one: tuple[int, int],
    other: tuple[int, int],
    count: int,
    reason: str,
) -> dict:
    """Make a row of the report of readings that are the same and not merged.

    Parameters
    ----------
    state : State
        What stands, for the records.
    kind : str
        The kind of the two tests.
    one : tuple[int, int]
        A record and its test.
    other : tuple[int, int]
        The other record and its test.
    count : int
        The number of readings of the first test.
    reason : str
        Why the two are not merged.

    Returns
    -------
    dict
        The row, by ``NOT_MERGED_COLUMNS``: the distance between the two
        records to the decimetre (None if one of them has no place).
    """
    records = state.picture.records
    (record_id, test_id), (other_record_id, other_test_id) = one, other
    apart = state.distance_m(record_id, other_record_id)
    return {
        "kind": kind,
        "source_record_id_a": records[record_id].number,
        "source_record_id_b": records[other_record_id].number,
        "record_id_a": record_id,
        "record_id_b": other_record_id,
        "test_id_a": test_id,
        "test_id_b": other_test_id,
        "investigation_name_a": records[record_id].name,
        "investigation_name_b": records[other_record_id].name,
        "distance_m": None if apart is None else round(apart, 1),
        "n_readings": count,
        "reason": reason,
    }


_NO_PLACE = "one of the two has no place"


def why_not_the_same_borehole(
    distance_m: float | None,
    name: str | None,
    other_name: str | None,
    rules: Mapping[str, Any],
) -> str | None:
    """Say why two borehole records cannot be one borehole, whatever they hold.

    Parameters
    ----------
    distance_m : float or None
        The distance between the two records, in metres; None if one of
        them has no place, so that it cannot be said they are near.
    name : str or None
        The investigation name of one record.
    other_name : str or None
        The investigation name of the other record.
    rules : Mapping[str, Any]
        The ``same_borehole`` settings; ``max_distance_m`` is used.

    Returns
    -------
    str or None
        The reason, or None if nothing says they are two boreholes.
    """
    if distance_m is None:
        return _NO_PLACE
    if distance_m > rules["max_distance_m"]:
        return f"farther apart than {rules['max_distance_m']:g} m"
    if sounding_relation(name, other_name) == "conflicts":
        return "the investigation names are of different boreholes"
    return None


def _n_readings(rows: Sequence[tuple]) -> int:
    """Count the distinct tests of a reading that are readings.

    Parameters
    ----------
    rows : Sequence[tuple]
        The tests of a reading of a borehole
        (:meth:`geotech_extract.curate.picture.Readings.tests`).

    Returns
    -------
    int
        The count of the tests that hold a number beside the depth, or that
        were refused (a refused test is a reading at its depth, compared by
        what the file writes of it: ``50+`` and ``50+``, never ``50+`` and a
        count of 50). A result reported in words that is not a refusal
        (``N=R`` of a test the reader did not take for refused) is not a
        reading: two logs that share nothing but such words are not shown
        to be one log.
    """
    return len(
        {
            row
            for row in rows
            if row[4] is not None
            or any(
                value is not None and not isinstance(value, str) for value in row[1:4]
            )
        }
    )


def apply(
    state: State,
    readings: Readings,
    kind: str,
    group: Sequence[Record],
    pairs: Sequence[Pair],
    rule: str,
    evidence: Mapping[frozenset, Mapping[str, object]],
    completeness: Mapping[int, tuple[int, float]] | None = None,
    contained_only: bool = False,
    order: Callable[[Record, Record], Any] | None = None,
) -> Record:
    """Merge a group of records that hold the same test into one of them.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    readings : Readings
        Where the readings are read.
    kind : str
        ``cpt`` or ``borehole``: the kind of test the group was found by.
    group : Sequence[Record]
        The records, in the order of the source.
    pairs : Sequence[Pair]
        The pairs of tests of different records of the group that are the
        same test.
    rule : str
        The rule by which they are the same (a rule of ``merged_record``).
    evidence : Mapping[frozenset, Mapping[str, object]]
        What the rule compared, for each pair (by the set of its two
        tests).
    completeness : Mapping[int, tuple[int, float]] or None, optional
        Passed to :func:`geotech_extract.curate.survivor.choose`.
    contained_only : bool, optional
        Whether a matched sounding is folded only if its depths lie within
        those of the sounding it is folded into
        (:func:`geotech_extract.curate.soundings.lies_within`, as within a
        record); one that reaches beyond then moves to the survivor as a
        sounding of its own, so that no depth is lost.
    order : Callable[[Record, Record], Any] or None, optional
        What the other records are merged in the order of, given the
        survivor and a record; the order of the source if not given.

    Returns
    -------
    Record
        The record that stands.

    Notes
    -----
    A sounding of a merged record is folded into the sounding of the
    survivor that it is the same as, which first takes what the copy
    states and it does not (and keeps what it states itself). The survivor's sounding may be one
    that came to it from a record merged just before (A and B share one
    trace, B and C another: C's copy is folded into B's, which is under A
    by then). What a merged record holds beyond that moves to the
    survivor.

    The readings of a borehole are not folded here: all of them move to
    the survivor, and the borehole of the record is made of them
    afterwards (:mod:`geotech_extract.curate.boreholes`), each part from
    the reading that has it.
    """
    matched: dict[int, set[Test]] = defaultdict(set)
    partners: dict[Test, list[Test]] = defaultdict(list)
    for one, other in pairs:
        partners[one].append(other)
        partners[other].append(one)
        matched[state.holder(one)].add(one)
        matched[state.holder(other)].add(other)
    stands = survivor.choose(group, matched, state, readings, completeness)
    others = [record for record in group if record.record_id != stands.record_id]
    if order is not None:
        others.sort(key=lambda record: order(stands, record))
    for record in others:
        # The pair the record is merged for: one with a test that is under
        # the survivor if there is one, else the first it is in.
        because: Pair | None = None
        direct = False
        for test in state.tests_of(record.record_id, kind):
            under_the_survivor = [
                partner
                for partner in partners.get(test, [])
                if state.standing(partner) and state.holder(partner) == stands.record_id
            ]
            if under_the_survivor and not direct:
                because, direct = (test, under_the_survivor[0]), True
            elif because is None and partners.get(test):
                because = (test, partners[test][0])
            if kind != CPT or not under_the_survivor:
                continue
            into = under_the_survivor[0]
            if contained_only and not lies_within(
                readings.extent(*test), readings.extent(*into)
            ):
                continue
            # What the copy's sheet states and the standing one's does not
            # is not dropped with the copy.
            values.fill_from(state, state.sounding(into[1]), state.sounding(test[1]))
            state.fold(
                test,
                into[1],
                shape.SAME_TEST_IN_A_MERGED_RECORD,
                evidence.get(frozenset((test, into)), {}),
            )
        state.merge(
            record.record_id,
            stands.record_id,
            rule,
            {
                "matched_record_id": (
                    stands.record_id
                    if because is None
                    else state.read_under(because[1])
                ),
                **({} if because is None else evidence.get(frozenset(because), {})),
            },
        )
    return stands


def _of_one_borehole(
    state: State,
    pairs: list[tuple[int, Test, int, Test]],
    n_readings: Mapping[Test, int],
    rules: Mapping[str, Any],
    not_merged: list[dict],
) -> list[tuple[int, Test, int, Test]]:
    """Keep the pairs of identical readings whose two records are one borehole.

    Parameters
    ----------
    state : State
        What stands, for the records.
    pairs : list[tuple[int, Test, int, Test]]
        The pairs of readings with the same tests, each as a record and
        its reading, and the other record and its reading.
    n_readings : Mapping[Test, int]
        The number of readings of each reading.
    rules : Mapping[str, Any]
        The ``same_borehole`` settings.
    not_merged : list[dict]
        Gains a row (``NOT_MERGED_COLUMNS``) for each pair that is left
        out.

    Returns
    -------
    list[tuple[int, Test, int, Test]]
        The pairs to merge. Two records are merged if nothing says they
        are two boreholes (:func:`why_not_the_same_borehole`) and one of
        the readings they share has ``min_readings`` readings or more. A
        group of records joined by such merges is left out whole if any
        two of its records are two boreholes, whether or not those two
        share a reading: a record that could be either of two boreholes
        is neither.
    """
    records = state.picture.records

    def two_boreholes(one: int, other: int) -> str | None:
        """Say why two records are two boreholes.

        Parameters
        ----------
        one : int
            A record.
        other : int
            Another.

        Returns
        -------
        str or None
            The reason, or None.
        """
        return why_not_the_same_borehole(
            state.distance_m(one, other), records[one].name, records[other].name, rules
        )

    most_readings: dict[tuple[int, int], int] = defaultdict(int)
    for one, test, other, _ in pairs:
        both = (min(one, other), max(one, other))
        most_readings[both] = max(most_readings[both], n_readings[test])
    reason_of = {
        both: two_boreholes(*both)
        or (
            None
            if readings >= rules["min_readings"]
            else f"fewer than {rules['min_readings']} readings"
        )
        for both, readings in most_readings.items()
    }
    group_of = connected_components_from_edges(
        both for both, reason in reason_of.items() if reason is None
    )
    members: dict[int, list[int]] = defaultdict(list)
    for record_id, group in group_of.items():
        members[group].append(record_id)
    left_alone = {
        group
        for group, record_ids in members.items()
        if any(two_boreholes(one, other) for one, other in combinations(record_ids, 2))
    }
    kept = []
    for pair in pairs:
        one, test, other, other_test = pair
        reason = reason_of[(min(one, other), max(one, other))]
        if reason is None and group_of[one] in left_alone:
            reason = _IN_A_GROUP_NOT_MERGED
        if reason is None:
            kept.append(pair)
            continue
        not_merged.append(
            _not_merged_row(
                state,
                BOREHOLE,
                (one, test[1]),
                (other, other_test[1]),
                n_readings[test],
                reason,
            )
        )
    return kept


def merge(
    state: State,
    readings: Readings,
    kind: str,
    same_borehole: Mapping[str, Any] | None = None,
    not_merged: list[dict] | None = None,
) -> None:
    """Merge the records that hold a test with identical readings.

    Parameters
    ----------
    state : State
        What stands; the decisions are recorded in it.
    readings : Readings
        Where the readings are read.
    kind : str
        ``cpt`` or ``borehole``.
    same_borehole : Mapping[str, Any] or None, optional
        For boreholes, the ``same_borehole`` settings: two records with
        the same reading are then merged only if nothing says they are
        two boreholes. None merges every pair of records with the same
        test, as is done for soundings.
    not_merged : list[dict] or None, optional
        Gains a row (``NOT_MERGED_COLUMNS``) for each pair with the same
        reading that is not merged.

    Notes
    -----
    A copy of a sounding that its record folded into another of its
    soundings (``state.folded_into``) is fingerprinted too, for the
    sounding that stands for it: whether two records hold one sounding
    does not depend on what else one of them holds. The evidence of such a
    pair names the copies (``folded_copies``). A matched sounding is folded
    only into one whose depths hold its own (which the same readings
    always do); one that reaches beyond moves to the survivor as a sounding
    of its own. The readings of a borehole are not folded before this
    pass.
    """
    holders: dict[bytes, list[tuple[int, Test]]] = defaultdict(list)
    copies: dict[bytes, list[tuple[int, Test, int]]] = defaultdict(list)
    n_readings: dict[Test, int] = {}
    for record in state.records_with(kind):
        for test in state.tests_of(record.record_id, kind):
            if kind == CPT:
                print_of = readings.fingerprint(test[1])
                for _, copy in state.folded_into(test):
                    copies[readings.fingerprint(copy)].append(
                        (record.record_id, test, copy)
                    )
            else:
                rows = readings.tests(test[1])
                if not rows:
                    continue
                # What the file writes of each test: the refusal is no cell.
                print_of = compute_trace_hash(row[:4] for row in rows)
                n_readings[test] = _n_readings(rows)
            holders[print_of].append((record.record_id, test))
    pairs: list[tuple[int, Test, int, Test]] = []
    shared: dict[frozenset, Mapping[str, object]] = {}
    for print_of, members in holders.items():
        if len({record_id for record_id, _ in members}) < 2:
            continue
        for (one, test), (other, other_test) in combinations(members, 2):
            if one != other:
                pairs.append((one, test, other, other_test))
                shared[frozenset((test, other_test))] = {"fingerprint": print_of.hex()}
    # The pairs that only a folded copy shows, after those of the soundings
    # that stand.
    for print_of, through in copies.items():
        alike = [(one, test, None) for one, test in holders.get(print_of, [])]
        for (one, test, copy), (other, other_test, other_copy) in combinations(
            [*alike, *through], 2
        ):
            both = frozenset((test, other_test))
            if one == other or both in shared:
                continue
            pairs.append((one, test, other, other_test))
            shared[both] = {
                "fingerprint": print_of.hex(),
                "folded_copies": sorted(
                    number for number in (copy, other_copy) if number is not None
                ),
            }
    if kind == BOREHOLE and same_borehole is not None:
        pairs = _of_one_borehole(
            state,
            pairs,
            n_readings,
            same_borehole,
            [] if not_merged is None else not_merged,
        )
    group_of = connected_components_from_edges(
        (one, other) for one, _, other, _ in pairs
    )
    groups: dict[int, list[Record]] = defaultdict(list)
    for record_id, record in state.picture.records.items():
        if record_id in group_of:
            groups[group_of[record_id]].append(record)
    # The two records of a pair are in one group: the pair joins them.
    pairs_of: dict[int, list[Pair]] = defaultdict(list)
    for one, test, _, other_test in pairs:
        pairs_of[group_of[one]].append((test, other_test))
    for group_id, group in groups.items():
        apply(
            state,
            readings,
            kind,
            group,
            pairs_of[group_id],
            shape.IDENTICAL_READINGS,
            shared,
            # A sounding matched through a folded copy may reach beyond the
            # one it is folded into; the same readings never do.
            contained_only=kind == CPT,
        )
