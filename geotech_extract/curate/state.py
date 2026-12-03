"""Who holds what now, and every decision that curation makes.

The passes of curation decide in turn, each on what the passes before it
left. This is where what they left is kept: which tests stand, under which
record, and what each sheet holds; and what was decided: the tests that
were rejected or folded into another, the records that were merged, the
channels held empty, the values a sounding was given from another sheet.
Nothing here writes a database.
"""

from collections.abc import Mapping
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
    natural,
    source_order,
)
from geotech_extract.db import shape

Test = tuple[str, int]
"""A test: its kind (``cpt``, ``borehole``, ``velocity_profile``,
``dilatometer``) and its id."""

CPT, BOREHOLE, PROFILE = shape.CPT, shape.BOREHOLE, shape.VELOCITY_PROFILE
DILATOMETER = shape.DILATOMETER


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
        self._sheets: dict[int, list[Sheet]] = {}
        self._holes: dict[int, list[Hole]] = {}
        self._profiles: dict[int, list[Profile]] = {}
        self._dilatometers: dict[int, list[Dilatometer]] = {}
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
            self._sheet_holder[sheet.key] = sheet.record_id
            self._sheets.setdefault(sheet.record_id, []).append(sheet)
            if sheet.cpt_id is not None:
                self._begin((CPT, sheet.cpt_id), sheet.record_id)
                self._sounding[sheet.cpt_id] = sheet
        for hole in picture.holes:
            self._holes.setdefault(hole.record_id, []).append(hole)
            self._begin((BOREHOLE, hole.borehole_id), hole.record_id)
        for profile in picture.profiles:
            self._profiles.setdefault(profile.record_id, []).append(profile)
            self._begin((PROFILE, profile.velocity_profile_id), profile.record_id)
        for test in picture.dilatometers:
            self._dilatometers.setdefault(test.record_id, []).append(test)
            self._begin((DILATOMETER, test.dilatometer_id), test.record_id)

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

    def _order(self, record_id: int, file: str, sheet: str | None = "") -> tuple:
        """Give what a file or sheet of a record is ordered by.

        Parameters
        ----------
        record_id : int
            The record it was read under.
        file : str
            The file.
        sheet : str or None, optional
            The sheet.

        Returns
        -------
        tuple
            Its place in the order of the source.
        """
        return source_order(self.picture.records[record_id], file, sheet)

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
            key=lambda sheet: self._order(
                sheet.record_id, sheet.source_file, sheet.source_sheet
            ),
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
        return sorted(
            self._holes.get(record_id, []),
            key=lambda hole: self._order(hole.record_id, hole.source_file),
        )

    def profiles_of(self, record_id: int) -> list[Profile]:
        """Give the velocity profiles a record holds now.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Profile]
            Those that stand, in the order of the source.
        """
        return sorted(
            self._profiles.get(record_id, []),
            key=lambda profile: (
                self._order(
                    profile.record_id, profile.source_file, profile.source_sheet
                ),
                natural(profile.source_column or ""),
            ),
        )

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
        return sorted(
            self._dilatometers.get(record_id, []),
            key=lambda test: (
                self._order(test.record_id, test.source_file, test.source_sheet),
                natural(test.test_name or ""),
                natural(test.push or ""),
            ),
        )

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
        if kind == BOREHOLE:
            return [(BOREHOLE, hole.borehole_id) for hole in self.holes_of(record_id)]
        if kind == PROFILE:
            return [
                (PROFILE, profile.velocity_profile_id)
                for profile in self.profiles_of(record_id)
            ]
        if kind == DILATOMETER:
            return [
                (DILATOMETER, test.dilatometer_id)
                for test in self.dilatometers_of(record_id)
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
        elif kind == BOREHOLE:
            self._holes[record_id] = [
                hole for hole in self._holes[record_id] if hole.borehole_id != number
            ]
        elif kind == PROFILE:
            self._profiles[record_id] = [
                profile
                for profile in self._profiles[record_id]
                if profile.velocity_profile_id != number
            ]
        else:
            self._dilatometers[record_id] = [
                test
                for test in self._dilatometers[record_id]
                if test.dilatometer_id != number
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
        if (
            self._sheets.get(record_id)
            or self._holes.get(record_id)
            or self._profiles.get(record_id)
            or self._dilatometers.get(record_id)
        ):
            raise ValueError(f"record {record_id} still holds a test or a value")
        self.rejected_records[record_id] = tests_rejected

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
        self._holes.setdefault(into, []).extend(self._holes.pop(record_id, []))
        self._profiles.setdefault(into, []).extend(self._profiles.pop(record_id, []))
        self._dilatometers.setdefault(into, []).extend(
            self._dilatometers.pop(record_id, [])
        )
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
