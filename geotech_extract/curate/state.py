"""Who holds what now, and every decision that curation makes.

The passes of curation decide in turn, each on what the passes before it
left. This is where what they left is kept: which tests stand, under which
record, and what each sheet holds; and what was decided: the tests that
were rejected or folded into another, the records that were merged, the
channels held empty, the values a sounding was given from another sheet.
Nothing here writes a database.

Where it sits in a run: ``run._run_the_passes`` makes one :class:`State`
of the picture (``picture.read``) and gives it to every pass of
``gex curate``. A pass changes it mostly through its methods, such as
:meth:`State.reject`, :meth:`State.fold`, :meth:`State.merge` and
:meth:`State.give`; three attributes are written directly: ``emptied``
(``curate/quality.py``), ``parts`` (``curate/boreholes.py``) and
``conflicts`` (``curate/values.py``). When every pass has ended,
``write.write`` writes what it holds into ``curated.db``, and
``values.standing_rows`` makes the rows of ``value_conflicts.csv`` of its
``conflicts``.

When you would change it: when a pass makes a new kind of decision. Its
table is declared in ``db/shape.py`` and written by ``curate/write.py``.

Be careful: a record is merged once, and never into a record that is
merged or rejected: :meth:`State.merge` raises otherwise, and
``curate/write.py`` refuses a database in which a merged record points at
one that does not stand. The rows of ``value_conflicts.csv`` follow the
order of ``conflicts``. ``tests/curate/test_state.py`` pins the rules of a
merge, of a fold and of a rejection.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from geotech_extract.curate.distance import haversine_m
from geotech_extract.curate.picture import (
    Dilatometer,
    Hole,
    Picture,
    Profile,
    Record,
    Sheet,
    SheetKey,
    dilatometer_order,
    hole_order,
    profile_order,
    sheet_order,
)
from geotech_extract.db import shape

Test = tuple[str, int]
"""A test: its kind (``cpt``, ``borehole``, ``velocity_profile``,
``dilatometer``) and its id."""

CPT, BOREHOLE, PROFILE = shape.CPT, shape.BOREHOLE, shape.VELOCITY_PROFILE
DILATOMETER = shape.DILATOMETER

_ID_OF = {test.kind: test.id_column for test in shape.TESTS}
"""The attribute that holds the id of a test of each kind."""

_ORDER_OF: dict[str, Callable[..., tuple]] = {
    BOREHOLE: hole_order,
    PROFILE: profile_order,
    DILATOMETER: dilatometer_order,
}
"""What a test of each kind that is one object with an id is ordered by."""


@dataclass(frozen=True)
class Folded:
    """A reading that another reading stands for.

    Attributes
    ----------
    into : int
        The id of the test that stands for it.
    rule : str
        Why the two are one test (a rule of ``merged_test``).
    evidence : Mapping[str, object]
        What the rule compared.
    """

    into: int
    rule: str
    evidence: Mapping[str, object]


@dataclass(frozen=True)
class Rejected:
    """A reading left out for a fault of its data.

    Attributes
    ----------
    record_id : int
        The record that held it.
    reason : str
        Why (a reason of ``rejected_test``).
    detail : Mapping[str, object]
        What was found.
    """

    record_id: int
    reason: str
    detail: Mapping[str, object]


@dataclass(frozen=True)
class Merged:
    """A record whose tests another record holds.

    Attributes
    ----------
    into : int
        The record that finally holds its tests.
    rule : str
        The rule by which it was merged (a rule of ``merged_record``).
    distance_m : float or None
        How far apart the record and the one that holds its tests are
        listed; None if one of them has no place.
    evidence : Mapping[str, object]
        What the rule compared.
    """

    into: int
    rule: str
    distance_m: float | None
    evidence: Mapping[str, object]


@dataclass(frozen=True)
class Conflict:
    """A value that sheets state differently, and the one kept: as it was decided.

    Its row of ``value_conflicts.csv`` is made once every pass has ended
    (:func:`geotech_extract.curate.values.standing_rows`), for the sounding
    that stands for its own by then.

    Attributes
    ----------
    record_id : int
        The record that holds the sounding, or the sheets.
    cpt_id : int or None
        The sounding whose sheets state the values; None for the sheets of
        a record, and for a sheet of values.
    column : str
        The column of ``cpt`` the values are of.
    stated : tuple[tuple[object, SheetKey], ...]
        Each value with the sheet that states it (the sheet's own key, or
        that of the sheet it was given the value by), in the order of the
        sheets.
    kept : object
        The value kept; None where none is given.
    why : str
        Why that value is kept, or none given.
    of_sheet : SheetKey or None
        The sheet of values whose own values were chosen among again by
        curation: its row then names the sounding the sheet gives the value
        to. None for every other decision.
    """

    record_id: int
    cpt_id: int | None
    column: str
    stated: tuple[tuple[object, SheetKey], ...]
    kept: object
    why: str
    of_sheet: SheetKey | None = None


class State:
    """What stands and what was decided.

    Parameters
    ----------
    picture : Picture
        The as-extracted database, as curation looks at it.

    Attributes
    ----------
    picture : Picture
        The picture.
    emptied : dict[int, dict[str, tuple[float, int]]]
        For each sounding of which a channel is held empty: the column of
        the channel, the one value it had and how many readings had it.
    rejected : dict[Test, Rejected]
        The tests left out.
    folded : dict[Test, Folded]
        The readings that another stands for.
    merged : dict[int, Merged]
        The records whose tests another record holds.
    rejected_records : dict[int, int]
        The records that are left with nothing, and how many of their
        tests were rejected.
    given : dict[SheetKey, dict[str, tuple[object, SheetKey]]]
        For each sheet that holds a value that is not its own: the column,
        the value and the sheet that gave it.
    parts : dict[int, Any]
        For each borehole that stands: where each of its parts is taken
        from (:class:`geotech_extract.curate.boreholes.Parts`).
    conflicts : list[Conflict]
        Each value that copies of a sounding, or the sheets of a record,
        state differently, with the one kept or none
        (:func:`geotech_extract.curate.values.conflict`), in the order the
        passes decided them.
    """

    def __init__(self, picture: Picture) -> None:
        """Begin with every record holding what was read under it.

        Parameters
        ----------
        picture : Picture
            The as-extracted database, as curation looks at it.
        """
        self.picture = picture
        self.emptied: dict[int, dict[str, tuple[float, int]]] = {}
        self.rejected: dict[Test, Rejected] = {}
        self.folded: dict[Test, Folded] = {}
        self.merged: dict[int, Merged] = {}
        self.rejected_records: dict[int, int] = {}
        self.given: dict[SheetKey, dict[str, tuple[object, SheetKey]]] = {}
        self.parts: dict[int, Any] = {}
        self.conflicts: list[Conflict] = []
        self._sheets: dict[int, list[Sheet]] = {}
        # The kinds of which each test is one object with an id of its own:
        # for each, the tests each record holds.
        self._held: dict[str, dict[int, list[Any]]] = {kind: {} for kind in _ORDER_OF}
        # What each sheet and each test is ordered by, made once.
        self._sheet_order: dict[SheetKey, tuple] = {}
        self._order: dict[Test, tuple] = {}
        self._holder: dict[Test, int] = {}
        self._under: dict[int, set[Test]] = {}
        self._read_under: dict[Test, int] = {}
        self._sounding: dict[int, Sheet] = {}
        self._merged_into: dict[int, list[int]] = {}
        self._folded_into: dict[Test, list[Test]] = {}
        self._sheet_holder: dict[SheetKey, int] = {}
        self._by_key: dict[SheetKey, Sheet] = {}
        for sheet in picture.sheets:
            if sheet.key in self._by_key:
                raise ValueError(
                    f"two sheets have one key, {sheet.key}: one would stand for "
                    "both (two traces of one file and sheet must be told apart)"
                )
            self._by_key[sheet.key] = sheet
            self._sheet_order[sheet.key] = sheet_order(picture.records, sheet)
            self._sheet_holder[sheet.key] = sheet.record_id
            self._sheets.setdefault(sheet.record_id, []).append(sheet)
            if sheet.cpt_id is not None:
                self._begin((CPT, sheet.cpt_id), sheet.record_id)
                self._sounding[sheet.cpt_id] = sheet
        for kind, tests in (
            (BOREHOLE, picture.holes),
            (PROFILE, picture.profiles),
            (DILATOMETER, picture.dilatometers),
        ):
            for test in tests:
                key = (kind, getattr(test, _ID_OF[kind]))
                self._held[kind].setdefault(test.record_id, []).append(test)
                self._order[key] = _ORDER_OF[kind](picture.records, test)
                self._begin(key, test.record_id)

    def _begin(self, test: Test, record_id: int) -> None:
        """Put a test under the record it was read under.

        Parameters
        ----------
        test : Test
            The test.
        record_id : int
            Its record.
        """
        self._holder[test] = record_id
        self._under.setdefault(record_id, set()).add(test)
        self._read_under[test] = record_id

    def distance_m(self, record_id: int, other: int) -> float | None:
        """Give how far apart two records are listed.

        Parameters
        ----------
        record_id : int
            A record.
        other : int
            Another.

        Returns
        -------
        float or None
            The distance in metres; None if one of them has no place.
        """
        one, two = self.picture.records[record_id], self.picture.records[other]
        places = (one.latitude, one.longitude, two.latitude, two.longitude)
        if any(part is None for part in places):
            return None
        return haversine_m(*places)  # ty: ignore[invalid-argument-type]

    def sheets_of(self, record_id: int) -> list[Sheet]:
        """Give the sheets a record holds now.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Sheet]
            Its soundings that stand and its sheets of values that are
            left, in the order of the source.
        """
        return sorted(
            self._sheets.get(record_id, []),
            key=lambda sheet: self._sheet_order[sheet.key],
        )

    def of(self, kind: str, record_id: int) -> list[Any]:
        """Give the tests of a kind with an id of their own that a record holds now.

        Parameters
        ----------
        kind : str
            ``borehole``, ``velocity_profile`` or ``dilatometer``.
        record_id : int
            The record.

        Returns
        -------
        list
            Those that stand, in the order of the source.
        """
        return sorted(
            self._held[kind].get(record_id, []),
            key=lambda test: self._order[kind, getattr(test, _ID_OF[kind])],
        )

    def holes_of(self, record_id: int) -> list[Hole]:
        """Give the readings of boreholes a record holds now.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Hole]
            Those that stand, in the order of the source.
        """
        return self.of(BOREHOLE, record_id)

    def profiles_of(self, record_id: int) -> list[Profile]:
        """Give the velocity profiles a record holds now.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Profile]
            Those that stand, in the order of the source: by file and
            sheet, then by column.
        """
        return self.of(PROFILE, record_id)

    def dilatometers_of(self, record_id: int) -> list[Dilatometer]:
        """Give the dilatometer tests a record holds now.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Dilatometer]
            Those that stand, in the order of the source: by file and
            sheet, then by the name and the push of the test.
        """
        return self.of(DILATOMETER, record_id)

    def sounding(self, cpt_id: int) -> Sheet:
        """Give the sheet of a sounding.

        Parameters
        ----------
        cpt_id : int
            The sounding, standing or not.

        Returns
        -------
        Sheet
            Its sheet.
        """
        return self._sounding[cpt_id]

    def tests_of(self, record_id: int, kind: str) -> list[Test]:
        """Give the standing tests of a kind that a record holds now.

        Parameters
        ----------
        record_id : int
            The record.
        kind : str
            ``cpt``, ``borehole``, ``velocity_profile`` or ``dilatometer``.

        Returns
        -------
        list[Test]
            The tests, in the order of the source.

        Raises
        ------
        ValueError
            If the kind is none of the four.
        """
        if kind == CPT:
            return [
                (CPT, sheet.cpt_id)
                for sheet in self.sheets_of(record_id)
                if sheet.cpt_id is not None
            ]
        if kind in self._held:
            return [
                (kind, getattr(test, _ID_OF[kind])) for test in self.of(kind, record_id)
            ]
        raise ValueError(f"unknown kind {kind!r} of a test")

    def standing(self, test: Test) -> bool:
        """Say whether a test stands.

        Parameters
        ----------
        test : Test
            The test.

        Returns
        -------
        bool
            Whether it is neither rejected nor folded into another.
        """
        return test in self._holder

    def holder(self, test: Test) -> int:
        """Give the record a standing test is under now.

        Parameters
        ----------
        test : Test
            The test.

        Returns
        -------
        int
            The record.

        Raises
        ------
        ValueError
            If the test does not stand.
        """
        if test not in self._holder:
            raise ValueError(f"the test {test} does not stand")
        return self._holder[test]

    def folded_into(self, test: Test) -> list[Test]:
        """Give the tests that a test stands for.

        Parameters
        ----------
        test : Test
            A test that stands.

        Returns
        -------
        list[Test]
            The tests folded into it, also those folded into a test that
            was then folded into it, in the order they were folded.
        """
        return list(self._folded_into.get(test, []))

    def read_under(self, test: Test) -> int:
        """Give the record a test was read under, wherever it is now.

        Parameters
        ----------
        test : Test
            A test, standing or not.

        Returns
        -------
        int
            The record of the file it was read from.
        """
        return self._read_under[test]

    def is_own(self, test: Test) -> bool:
        """Say whether a standing test is under the record it was read under.

        Parameters
        ----------
        test : Test
            The test.

        Returns
        -------
        bool
            False for a test that came to its record by a merge.
        """
        return self.holder(test) == self._read_under[test]

    def survivor(self, record_id: int) -> int:
        """Give the record that finally holds the tests of a record.

        Parameters
        ----------
        record_id : int
            A record.

        Returns
        -------
        int
            The record itself if it is not merged, else the one it was
            merged into, which is never a merged record.
        """
        merged = self.merged.get(record_id)
        return record_id if merged is None else merged.into

    def records_with(self, kind: str) -> list[Record]:
        """Give the records that hold a standing test of a kind.

        Parameters
        ----------
        kind : str
            ``cpt``, ``borehole``, ``velocity_profile`` or ``dilatometer``.

        Returns
        -------
        list[Record]
            The records, in the order of the source. A sheet of values
            alone is no sounding.
        """
        holding = {record for (of, _), record in self._holder.items() if of == kind}
        return [
            record
            for record_id, record in self.picture.records.items()
            if record_id in holding
        ]

    def values_of(self, sheet: Sheet) -> dict[str, object]:
        """Give what a sheet holds now.

        Parameters
        ----------
        sheet : Sheet
            A sheet.

        Returns
        -------
        dict[str, object]
            Its own values, with those it was given in their place.
        """
        held = dict(sheet.values)
        held.update(
            {
                column: value
                for column, (value, _) in self.given.get(sheet.key, {}).items()
            }
        )
        return held

    def labels_of(self, sheet: Sheet) -> dict[str, tuple[str, ...]]:
        """Give the labels of the findings that hold what a sheet holds now.

        Parameters
        ----------
        sheet : Sheet
            A sheet.

        Returns
        -------
        dict[str, tuple[str, ...]]
            Its own labels (``Sheet.labels``), with those of the sheet that
            states a value it was given in the place of that value's.
        """
        held = dict(sheet.labels)
        for column, (_, source) in self.given.get(sheet.key, {}).items():
            held[column] = self._by_key[source].labels.get(column, ())
        return held

    def give(
        self, sheet: Sheet, values: Mapping[str, object], source: SheetKey
    ) -> None:
        """Give a sheet values of another sheet.

        Parameters
        ----------
        sheet : Sheet
            The sheet that takes them.
        values : Mapping[str, object]
            The values, by their columns.
        source : SheetKey
            The sheet they are taken from. If that sheet was itself given
            a value, the sheet that states it is recorded.
        """
        passed_on = self.given.get(source, {})
        self.given.setdefault(sheet.key, {}).update(
            {
                # A sheet that was given the value passes on the name of
                # the sheet that states it.
                column: (value, passed_on[column][1] if column in passed_on else source)
                for column, value in values.items()
            }
        )

    def _let_go(self, test: Test) -> int:
        """Take a standing test from its record.

        Parameters
        ----------
        test : Test
            The test.

        Returns
        -------
        int
            The record that held it.
        """
        record_id = self.holder(test)
        del self._holder[test]
        self._under[record_id].remove(test)
        kind, number = test
        if kind == CPT:
            self._sheets[record_id].remove(self._sounding[number])
            del self._sheet_holder[self._sounding[number].key]
        else:
            held = self._held[kind]
            held[record_id] = [
                test
                for test in held[record_id]
                if getattr(test, _ID_OF[kind]) != number
            ]
        return record_id

    def reject(self, test: Test, reason: str, detail: Mapping[str, object]) -> None:
        """Leave a test out for a fault of its data.

        Parameters
        ----------
        test : Test
            The test, which stands.
        reason : str
            Why.
        detail : Mapping[str, object]
            What was found.

        Raises
        ------
        ValueError
            If the test does not stand, or other tests were folded into
            it (their ids would resolve to a test that is no row).
        """
        if self._folded_into.get(test):
            raise ValueError(
                f"the test {test} has {len(self._folded_into[test])} tests folded "
                "into it and cannot be rejected"
            )
        self.rejected[test] = Rejected(self._let_go(test), reason, detail)

    def fold(
        self, test: Test, into: int, rule: str, evidence: Mapping[str, object]
    ) -> None:
        """Let another test of the same kind stand for a test.

        Parameters
        ----------
        test : Test
            The test, which stands.
        into : int
            The id of the test that stands for it from now on.
        rule : str
            Why the two are one test.
        evidence : Mapping[str, object]
            What the rule compared.

        Raises
        ------
        ValueError
            If either does not stand, or they are one.

        Notes
        -----
        A test that was folded into this one before (a copy within its
        record, when the record is merged afterwards) is from now on
        folded into the same test as this one, for its own reason.
        """
        kind, number = test
        if number == into:
            raise ValueError(f"the test {test} cannot be folded into itself")
        self.holder((kind, into))
        self._let_go(test)
        # What was folded into this test before now points at the test that
        # stands, never at a folded one: every id resolves to a row.
        earlier = self._folded_into.pop(test, [])
        for folded in earlier:
            self.folded[folded] = replace(self.folded[folded], into=into)
        self.folded[test] = Folded(into, rule, evidence)
        self._folded_into.setdefault((kind, into), []).extend([*earlier, test])

    def drop_sheet(self, key: SheetKey) -> None:
        """Take a sheet of values from its record: its values were weighed.

        Parameters
        ----------
        key : SheetKey
            The sheet.

        Raises
        ------
        ValueError
            If the sheet has a trace (a sounding is folded or rejected), or
            no record holds it.
        """
        if key not in self._sheet_holder:
            raise ValueError(f"no record holds a sheet {key}")
        sheet = self._by_key[key]
        if sheet.cpt_id is not None:
            raise ValueError(f"the sheet {key} is a sounding, not only values")
        self._sheets[self._sheet_holder.pop(key)].remove(sheet)

    def reject_record(self, record_id: int, tests_rejected: int) -> None:
        """Leave a record out that every test of it was rejected from.

        Parameters
        ----------
        record_id : int
            The record.
        tests_rejected : int
            How many of its tests were rejected.

        Raises
        ------
        ValueError
            If the record still holds a test or a sheet of values.
        """
        if not self.reject_record_if_empty(record_id, tests_rejected):
            raise ValueError(f"record {record_id} still holds a test or a value")

    def reject_record_if_empty(self, record_id: int, tests_rejected: int) -> bool:
        """Leave a record out if it holds nothing now.

        Parameters
        ----------
        record_id : int
            The record.
        tests_rejected : int
            How many of its tests were rejected.

        Returns
        -------
        bool
            Whether it was left out: False, and nothing done, if it still
            holds a test or a sheet of values.
        """
        if self._sheets.get(record_id) or any(
            held.get(record_id) for held in self._held.values()
        ):
            return False
        self.rejected_records[record_id] = tests_rejected
        return True

    def merge(
        self,
        record_id: int,
        into: int,
        rule: str,
        evidence: Mapping[str, object],
    ) -> None:
        """Give everything a record holds to another record.

        Parameters
        ----------
        record_id : int
            The record that is merged.
        into : int
            The record that holds its tests from now on.
        rule : str
            The rule by which the two hold the same test.
        evidence : Mapping[str, object]
            What the rule compared.

        Notes
        -----
        The distance kept with the merge is that between the record and
        the record that holds its tests. A record merged into this one
        before is from now on merged into the same record as this one,
        and its distance is to that record.

        Raises
        ------
        ValueError
            If either is merged or rejected already, or they are one.
        """
        if record_id == into:
            raise ValueError(f"record {record_id} cannot be merged into itself")
        for record in (record_id, into):
            if record in self.merged:
                raise ValueError(f"record {record} is merged already")
            if record in self.rejected_records:
                raise ValueError(f"record {record} is rejected")
        moved = self._sheets.pop(record_id, [])
        for sheet in moved:
            self._sheet_holder[sheet.key] = into
        self._sheets.setdefault(into, []).extend(moved)
        for held in self._held.values():
            held.setdefault(into, []).extend(held.pop(record_id, []))
        moved_tests = self._under.pop(record_id, set())
        for test in moved_tests:
            self._holder[test] = into
        self._under.setdefault(into, set()).update(moved_tests)
        # A record merged into this one before now points at the survivor,
        # never at a merged record.
        earlier = self._merged_into.pop(record_id, [])
        for record in earlier:
            self.merged[record] = replace(
                self.merged[record], into=into, distance_m=self.distance_m(record, into)
            )
        self.merged[record_id] = Merged(
            into, rule, self.distance_m(record_id, into), evidence
        )
        self._merged_into.setdefault(into, []).extend([*earlier, record_id])
