import ast
import dataclasses
import hashlib
import os
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.sync import apply, folder, model, rows
from geotech_extract.sync import compare as c
from geotech_extract.sync.apply import archive_place
from geotech_extract.sync.model import (
    Action,
    Fetched,
    KnownFile,
    KnownRecord,
    ListedFile,
    ListedRecord,
    Run,
)
from geotech_extract.sync.rows import after
from geotech_extract.sync.store import Store
from geotech_extract.times import utc_of_listed
from tests.sync.fake_api import file_id
from tests.sync.prepared import NOW, PACKAGE_VERSION, listed_file, listed_record

A = file_id(0xA)
B = file_id(0xB)
C = file_id(0xC)
D = file_id(0xD)

STARTED = "2026-12-02T10:00:00Z"
RUN = Run(9, model.KIND_RUN, model.run_name(STARTED, 9), model.APPLY, STARTED, ("CPT",))
"""The run whose rows are worked out; it keeps the files of CPT records."""
EARLIER = 4
"""An earlier run, which saw the records known and first missed some."""
AT = "2026-12-02T10:05:00Z"
FETCHED = Fetched(bytes=4321, sha256="b" * 64, etag='"0x8DD2"', md5_checked=True, at=AT)
"""A file the run fetched."""
OTHER_FETCHED = Fetched(
    bytes=99, sha256="c" * 64, etag='"0x8DD3"', md5_checked=False, at=AT
)
NO_COPY: dict[str, Any] = {
    "stored_name": None,
    "place": None,
    "bytes": None,
    "sha256": None,
    "etag": None,
    "fetched_at": None,
    "origin": None,
    "held_modified_at": None,
    "checked_at": None,
}
"""The columns of a row without a copy, each empty."""
CHANGED = {"size": 5555, "last_modified_on": "2026-11-30T01:02:03.4"}
"""A listed file's size and time changed at the source."""


def _known(listed: ListedRecord, **changes: object) -> KnownRecord:
    """The record as an earlier run knew it from the same listing."""
    record = KnownRecord(
        record_id=listed.record_id,
        type=listed.type,
        fields=dict(listed.fields),
        status=model.LISTED,
        first_missed_run=None,
        created_at=utc_of_listed(str(listed.fields["CreatedOn"])),
        first_seen_run=2,
        last_seen_run=EARLIER,
    )
    return dataclasses.replace(record, **changes)


def _held(record_id: int, entry: ListedFile, name: str, **changes: object) -> KnownFile:
    """A file held under ``name`` from an earlier run, every column of its copy set."""
    row = KnownFile(
        file_id=entry.file_id,
        record_id=record_id,
        listed_name=entry.name,
        listed_size=entry.size,
        last_modified_on=entry.last_modified_on,
        listed=True,
        stored_name=name,
        status=model.HELD,
        bytes=1000,
        sha256="a" * 64,
        etag='"0x1"',
        origin="crawler 2024",
        held_modified_at="2024-09-01T01:02:03Z",
        checked_at="2025-03-04T05:06:07Z",
        place=f"mirror/{record_id}/{name}",
        original_name=entry.original_name,
        created_on=entry.created_on,
        is_deleted=entry.is_deleted,
        fetched_at="2024-09-02T01:02:03Z",
    )
    return dataclasses.replace(row, **changes)


def _stands(record_id: int, entry: ListedFile, name: str) -> KnownFile:
    """A file marked to fetch whose copy stands under ``name``."""
    return _held(record_id, entry, name, status=model.TO_FETCH)


def _no_copy(row: KnownFile, status: str, **changes: object) -> KnownFile:
    return dataclasses.replace(row, status=status, **NO_COPY, **changes)


def _to_fetch(record_id: int, entry: ListedFile) -> KnownFile:
    """A listed file without a copy, every listed column from ``entry``."""
    return KnownFile(
        file_id=entry.file_id,
        record_id=record_id,
        listed_name=entry.name,
        listed_size=entry.size,
        last_modified_on=entry.last_modified_on,
        listed=True,
        stored_name=None,
        status=model.TO_FETCH,
        bytes=None,
        sha256=None,
        etag=None,
        origin=None,
        held_modified_at=None,
        checked_at=None,
        place=None,
        original_name=entry.original_name,
        created_on=entry.created_on,
        is_deleted=entry.is_deleted,
        fetched_at=None,
    )


def _as_listed(row: KnownFile, entry: ListedFile, **changes: object) -> KnownFile:
    """A row with the listed columns of ``entry``, then ``changes``."""
    listed = dataclasses.replace(
        row,
        listed_name=entry.name,
        original_name=entry.original_name,
        listed_size=entry.size,
        created_on=entry.created_on,
        last_modified_on=entry.last_modified_on,
        is_deleted=entry.is_deleted,
        listed=True,
    )
    return dataclasses.replace(listed, **changes)


def _fetched_at(row: KnownFile, name: str, got: Fetched = FETCHED) -> KnownFile:
    """A row held at ``name`` with the copy the run fetched."""
    return dataclasses.replace(
        row,
        status=model.HELD,
        stored_name=name,
        place=f"mirror/{row.record_id}/{name}",
        bytes=got.bytes,
        sha256=got.sha256,
        etag=got.etag,
        fetched_at=got.at,
        held_modified_at=got.at,
        checked_at=got.at,
        origin="production",
    )


def _fetch(record_id: int, an_id: str, name: str, reason: str) -> Action:
    return Action(
        model.FETCH, record_id, an_id, None, f"mirror/{record_id}/{name}", reason
    )


def _archive(record_id: int, an_id: str | None, name: str, reason: str) -> Action:
    return Action(
        model.ARCHIVE, record_id, an_id, f"mirror/{record_id}/{name}", None, reason
    )


def _rename(record_id: int, an_id: str, old: str, new: str) -> Action:
    return Action(
        model.RENAME,
        record_id,
        an_id,
        f"mirror/{record_id}/{old}",
        f"mirror/{record_id}/{new}",
        c.RENAMED_AT_SOURCE,
    )


def _mark(record_id: int, reason: str, an_id: str | None = None) -> Action:
    return Action(model.MARK, record_id, an_id, None, None, reason)


def _done(*actions: Action) -> list[tuple[Action, bool]]:
    return [(action, True) for action in actions]


def _held_back(*actions: Action) -> list[tuple[Action, bool]]:
    return [(action, False) for action in actions]


def _settled(
    listed: ListedRecord | None,
    known: KnownRecord | None,
    files: Sequence[KnownFile],
    actions: Sequence[tuple[Action, bool]] = (),
    fetched: Mapping[str, Fetched] | None = None,
    *,
    run: Run = RUN,
    answered: bool = False,
) -> tuple[KnownRecord, list[KnownFile]]:
    """Work out the rows, and check that given them it gives them again."""
    got = after(run, listed, known, files, actions, fetched or {}, answered=answered)
    again = after(
        run, listed, got[0], got[1], actions, fetched or {}, answered=answered
    )
    assert again == got
    return got


# The record.


def test_a_listed_record_is_known_as_listed_with_its_listing() -> None:
    listed = listed_record(
        3, record_type="SCP", Remarks="new", CreatedOn="2020-01-03T04:05:06.789+13:00"
    )
    known = _known(
        listed_record(3, Remarks="old"),
        status=model.NOT_LISTED,
        first_missed_run=EARLIER,
        created_at="1999-01-01T00:00:00Z",
    )
    assert _settled(listed, known, [], _done(_mark(3, c.RECORD_LISTED_AGAIN))) == (
        KnownRecord(
            record_id=3,
            type="SCP",
            fields=dict(listed.fields),
            status=model.LISTED,
            first_missed_run=None,
            created_at="2020-01-02T15:05:06Z",
            first_seen_run=2,
            last_seen_run=EARLIER,
        ),
        [],
    )


def test_a_new_record_has_no_runs_seen_and_a_creation_without_offset_is_none() -> None:
    listed = listed_record(3, CreatedOn="2020-01-03T04:05:06.789")  # no offset
    assert _settled(listed, None, [], _done(_mark(3, c.NEW_RECORD))) == (
        KnownRecord(
            record_id=3,
            type="CPT",
            fields=dict(listed.fields),
            status=model.LISTED,
            first_missed_run=None,
            created_at=None,
            first_seen_run=None,
            last_seen_run=None,
        ),
        [],
    )


def test_a_record_first_missed_is_as_it_was_but_the_run_that_missed_it() -> None:
    known = _known(listed_record(3), created_at="2020-01-02T15:05:06Z")
    got = _settled(None, known, [], _done(_mark(3, c.RECORD_FIRST_MISSED)))
    assert got == (dataclasses.replace(known, first_missed_run=RUN.run_id), [])


def test_a_record_no_longer_listed_is_as_it_was_but_not_listed() -> None:
    known = _known(listed_record(3), first_missed_run=EARLIER)
    got = _settled(None, known, [], _done(_mark(3, c.RECORD_NO_LONGER_LISTED)))
    assert got == (dataclasses.replace(known, status=model.NOT_LISTED), [])


def test_a_record_known_as_not_listed_and_not_listed_is_as_it_was() -> None:
    known = _known(listed_record(3), status=model.NOT_LISTED, first_missed_run=2)
    unknown = _archive(3, None, "stray.txt", c.UNKNOWN_TO_STORE)
    assert _settled(None, known, [], _done(unknown)) == (known, [])


def test_a_record_that_answered_is_as_it_was() -> None:
    known = _known(listed_record(3), first_missed_run=EARLIER)
    unknown = _archive(3, None, "stray.txt", c.UNKNOWN_TO_STORE)
    assert _settled(None, known, [], _done(unknown), answered=True) == (known, [])


def test_a_record_whose_mark_was_settled_before_is_as_it_was() -> None:
    # Its MARK done in an earlier call and not given again: nothing says it moves.
    known = _known(listed_record(3), first_missed_run=RUN.run_id)
    assert _settled(None, known, []) == (known, [])


# The files of a listed record of the run's types: listed, not flagged deleted.


def test_a_listed_file_takes_the_listed_columns_of_its_first_entry() -> None:
    # The name cleans to the one held: the comparison plans nothing.
    first = listed_file(A, "a?.pdf", original_name="up.pdf")
    second = listed_file(A, "second name.pdf", size=88)
    listed = listed_record(3, first, second)
    old = listed_file(A, "a.pdf", created_on="2001-01-01T00:00:00")
    held = _held(3, old, "a.pdf")
    got = _settled(listed, _known(listed), [held])
    assert got == (_known(listed), [_as_listed(held, first)])


def test_a_held_file_whose_fetch_is_held_back_keeps_its_listed_size_and_time() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", original_name="again.pdf", **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _held_back(
        _archive(3, A, "a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(3, A, "a.pdf", c.CHANGED_AT_SOURCE),
    )
    got = _settled(listed, _known(listed), [held], actions)
    expected = _as_listed(
        held, new, listed_size=old.size, last_modified_on=old.last_modified_on
    )
    assert got == (_known(listed), [expected])


def test_a_held_file_missing_whose_fetch_is_held_back_keeps_its_listed_size_and_time() -> (
    None
):
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _held_back(_fetch(3, A, "a.pdf", c.HELD_FILE_MISSING))
    got = _settled(listed, _known(listed), [held], actions)
    expected = _as_listed(
        held, new, listed_size=old.size, last_modified_on=old.last_modified_on
    )
    assert got == (_known(listed), [expected])


def test_a_held_file_changed_at_the_source_and_fetched_is_held_with_the_new_copy() -> (
    None
):
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a b.pdf", **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _done(
        _archive(3, A, "a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(3, A, "a b.pdf", c.CHANGED_AT_SOURCE),
    )
    got = _settled(listed, _known(listed), [held], actions, {A: FETCHED})
    assert got == (_known(listed), [_fetched_at(_as_listed(held, new), "a b.pdf")])


def test_a_new_file_fetched_is_held_at_its_target() -> None:
    entry = listed_file(A, "a?.pdf")
    listed = listed_record(3, entry)
    actions = _done(_fetch(3, A, "a.pdf", c.NEW_FILE))
    got = _settled(listed, None, [], actions, {A: FETCHED, B: OTHER_FETCHED})
    record = dataclasses.replace(
        _known(listed), first_seen_run=None, last_seen_run=None
    )
    assert got == (record, [_fetched_at(_to_fetch(3, entry), "a.pdf")])


def test_a_file_archived_and_listed_again_fetched_is_held() -> None:
    entry = listed_file(A, "a.pdf")
    listed = listed_record(3, entry)
    archived = _held(
        3,
        entry,
        "a.pdf",
        status=model.ARCHIVED,
        place="archive/x/3/a.pdf",
        listed=False,
    )
    archived = dataclasses.replace(archived, stored_name=None)
    actions = _done(_fetch(3, A, "a.pdf", c.LISTED_AGAIN))
    got = _settled(listed, _known(listed), [archived], actions, {A: FETCHED})
    assert got == (_known(listed), [_fetched_at(_as_listed(archived, entry), "a.pdf")])


def test_a_copy_that_stands_archived_and_fetched_is_held_with_the_new_copy() -> None:
    entry = listed_file(A, "a.pdf")
    listed = listed_record(3, entry)
    stands = _stands(3, entry, "a.pdf")
    actions = _done(
        _archive(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
    )
    got = _settled(listed, _known(listed), [stands], actions, {A: FETCHED})
    assert got == (_known(listed), [_fetched_at(stands, "a.pdf")])


def test_a_held_file_renamed_takes_its_targets_name_and_keeps_its_copy() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "b.pdf")
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _done(_rename(3, A, "a.pdf", "b.pdf"))
    got = _settled(listed, _known(listed), [held], actions)
    expected = _as_listed(held, new, stored_name="b.pdf", place="mirror/3/b.pdf")
    assert got == (_known(listed), [expected])


def test_a_held_file_whose_rename_is_held_back_keeps_its_name() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "b.pdf")
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _held_back(_rename(3, A, "a.pdf", "b.pdf"))
    got = _settled(listed, _known(listed), [held], actions)
    assert got == (_known(listed), [_as_listed(held, new)])


def test_a_file_whose_copy_was_archived_and_whose_fetch_is_held_back_is_to_fetch() -> (
    None
):
    # The archive found made by the engine (a stop fell after it), its fetch
    # not had: the copy is gone, and the listed columns are those listed.
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = [
        (_archive(3, A, "a.pdf", c.CHANGED_AT_SOURCE), True),
        (_fetch(3, A, "a.pdf", c.CHANGED_AT_SOURCE), False),
    ]
    got = _settled(listed, _known(listed), [held], actions)
    assert got == (_known(listed), [_no_copy(_as_listed(held, new), model.TO_FETCH)])


def test_a_copy_that_stands_archived_and_its_fetch_held_back_is_to_fetch() -> None:
    entry = listed_file(A, "a.pdf")
    listed = listed_record(3, entry)
    stands = _stands(3, entry, "a.pdf")
    actions = [
        (_archive(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE), True),
        (_fetch(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE), False),
    ]
    got = _settled(listed, _known(listed), [stands], actions)
    assert got == (_known(listed), [_no_copy(stands, model.TO_FETCH)])


def test_a_new_file_not_fetched_is_to_fetch() -> None:
    entry = listed_file(A, "a.pdf", size=None, last_modified_on=None)
    listed = listed_record(3, entry)
    actions = _held_back(_fetch(3, A, "a.pdf", c.NEW_FILE))
    got = _settled(listed, _known(listed), [], actions, {A: FETCHED})
    assert got == (_known(listed), [_to_fetch(3, entry)])


@pytest.mark.parametrize("status", [model.ARCHIVED, model.NOT_HELD])
def test_a_file_archived_or_not_held_and_listed_again_is_to_fetch(status: str) -> None:
    old = listed_file(A, "a.pdf", is_deleted=True)
    new = listed_file(A, "b.pdf", **CHANGED)
    listed = listed_record(3, new)
    row = _held(3, old, "a.pdf", status=status, listed=False)
    if status == model.ARCHIVED:
        row = dataclasses.replace(row, stored_name=None, place="archive/x/3/a.pdf")
    else:
        row = _no_copy(row, status)
    actions = _held_back(_fetch(3, A, "b.pdf", c.LISTED_AGAIN))
    got = _settled(listed, _known(listed), [row], actions)
    assert got == (_known(listed), [_no_copy(_as_listed(row, new), model.TO_FETCH)])


def test_a_file_to_fetch_whose_place_holds_no_copy_loses_its_stale_place() -> None:
    entry = listed_file(A, "a.pdf")
    listed = listed_record(3, entry)
    stale = _stands(3, entry, "a.pdf")  # the comparison found no copy there
    actions = _held_back(_fetch(3, A, "a.pdf", c.STILL_TO_FETCH))
    got = _settled(listed, _known(listed), [stale], actions)
    assert got == (_known(listed), [_no_copy(stale, model.TO_FETCH)])


def test_a_file_marked_to_fetch_after_the_plan_keeps_its_copys_row() -> None:
    # Phase FETCH found the held copy not the blob and marked it (mark_to_fetch:
    # every column kept), after the plan, which names it nowhere: its copy
    # stands, and the next run archives it under its id and fetches it.
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a?.pdf", original_name="again.pdf")
    listed = listed_record(3, new)
    marked = _stands(3, old, "a.pdf")
    got = _settled(listed, _known(listed), [marked], [])
    assert got == (_known(listed), [_as_listed(marked, new)])


def test_a_file_marked_after_the_plan_keeps_its_row_beside_moves_of_other_files() -> (
    None
):
    a, b, c_entry = (
        listed_file(A, "a.pdf"),
        listed_file(B, "b.pdf"),
        listed_file(C, "c.pdf"),
    )
    listed = listed_record(3, a, b, c_entry)
    marked = _stands(3, a, "a.pdf")
    held = _held(3, listed_file(B, "old b.pdf"), "old b.pdf")
    actions = _done(
        _rename(3, B, "old b.pdf", "b.pdf"),
        _fetch(3, C, "c.pdf", c.NEW_FILE),
        _archive(3, None, "stray.txt", c.UNKNOWN_TO_STORE),
    )
    got = _settled(listed, _known(listed), [marked, held], actions, {C: FETCHED})
    assert got == (
        _known(listed),
        [
            marked,
            _as_listed(held, b, stored_name="b.pdf", place="mirror/3/b.pdf"),
            _fetched_at(_to_fetch(3, c_entry), "c.pdf"),
        ],
    )


def test_a_copy_that_stands_whose_archive_is_held_back_stays_as_it_was() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "b.pdf", **CHANGED)
    listed = listed_record(3, new)
    stands = _stands(3, old, "a.pdf")
    actions = _held_back(
        _archive(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(3, A, "b.pdf", c.DIFFERS_FROM_SOURCE),
    )
    got = _settled(listed, _known(listed), [stands], actions)
    assert got == (_known(listed), [_as_listed(stands, new)])


def test_a_file_to_fetch_without_a_place_not_fetched_is_as_it_was() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", **CHANGED)
    listed = listed_record(3, new)
    row = _to_fetch(3, old)
    actions = _held_back(_fetch(3, A, "a.pdf", c.STILL_TO_FETCH))
    got = _settled(listed, _known(listed), [row], actions)
    assert got == (_known(listed), [_to_fetch(3, new)])


def test_a_held_file_missing_whose_name_another_file_took_by_a_rename_is_to_fetch() -> (
    None
):
    # A's copy is missing and its name changed; B is renamed onto A's old name
    # and A's fetch is held back. Left at its place, A would stand with B's
    # copy, and the next comparison would stop at two copies at one place.
    a_old, a_new = listed_file(A, "d e.txt"), listed_file(A, "b.pdf")
    b_old, b_new = listed_file(B, "c.xls"), listed_file(B, "d e.txt")
    listed = listed_record(3, a_new, b_new)
    missing, held = _held(3, a_old, "d e.txt"), _held(3, b_old, "c.xls")
    actions = [
        (_rename(3, B, "c.xls", "d e.txt"), True),
        (_fetch(3, A, "b.pdf", c.HELD_FILE_MISSING), False),
    ]
    got = _settled(listed, _known(listed), [missing, held], actions)
    assert got == (
        _known(listed),
        [
            _no_copy(_as_listed(missing, a_new), model.TO_FETCH),
            _as_listed(held, b_new, stored_name="d e.txt", place="mirror/3/d e.txt"),
        ],
    )


def test_a_held_file_missing_whose_name_a_file_fetched_took_is_to_fetch() -> None:
    a_old, a_new = listed_file(A, "a.pdf"), listed_file(A, "b.pdf", **CHANGED)
    b = listed_file(B, "a.pdf")
    listed = listed_record(3, b, a_new)
    missing = _held(3, a_old, "a.pdf")
    actions = [
        (_fetch(3, A, "b.pdf", c.HELD_FILE_MISSING), False),
        (_fetch(3, B, "a.pdf", c.NEW_FILE), True),
    ]
    got = _settled(listed, _known(listed), [missing], actions, {B: FETCHED})
    assert got == (
        _known(listed),
        [
            _no_copy(_as_listed(missing, a_new), model.TO_FETCH),
            _fetched_at(_to_fetch(3, b), "a.pdf"),
        ],
    )


# The files of a listed record of the run's types: flagged deleted, or no
# longer listed.


def test_a_held_file_flagged_deleted_and_archived_is_archived_with_its_copy() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", is_deleted=True, **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    actions = _done(_archive(3, A, "a.pdf", c.FLAGGED_DELETED))
    got = _settled(listed, _known(listed), [held], actions)
    expected = _as_listed(
        held,
        new,
        status=model.ARCHIVED,
        place=f"archive/{RUN.name}/3/a.pdf",
        stored_name=None,
    )
    assert got == (_known(listed), [expected])


def test_a_held_file_no_longer_listed_and_archived_is_archived_with_its_copy() -> None:
    old = listed_file(A, "a.pdf")
    listed = listed_record(3)
    held = _held(3, old, "a.pdf")
    actions = _done(_archive(3, A, "a.pdf", c.NO_LONGER_LISTED))
    got = _settled(listed, _known(listed), [held], actions)
    expected = dataclasses.replace(
        held,
        listed=False,
        status=model.ARCHIVED,
        place=archive_place(RUN, "mirror/3/a.pdf"),
        stored_name=None,
    )
    assert got == (_known(listed), [expected])


def test_a_copy_that_stands_no_longer_listed_and_archived_is_archived() -> None:
    old = listed_file(A, "a.pdf")
    listed = listed_record(3)
    stands = _stands(3, old, "a.pdf")
    actions = _done(_archive(3, A, "a.pdf", c.NO_LONGER_LISTED))
    got = _settled(listed, _known(listed), [stands], actions)
    expected = dataclasses.replace(
        stands,
        listed=False,
        status=model.ARCHIVED,
        place=f"archive/{RUN.name}/3/a.pdf",
        stored_name=None,
    )
    assert got == (_known(listed), [expected])


def test_a_held_file_lost_is_not_held() -> None:
    old = listed_file(A, "a.pdf")
    deleted = listed_file(B, "b.pdf", is_deleted=True)
    listed = listed_record(3, deleted)
    lost = _held(3, old, "a.pdf")
    lost_deleted = _held(3, listed_file(B, "b.pdf"), "b.pdf")
    actions = _done(_mark(3, c.HELD_FILE_LOST, A), _mark(3, c.HELD_FILE_LOST, B))
    got = _settled(listed, _known(listed), [lost_deleted, lost], actions)
    assert got == (
        _known(listed),
        [
            _no_copy(lost, model.NOT_HELD, listed=False),
            _no_copy(_as_listed(lost_deleted, deleted), model.NOT_HELD),
        ],
    )


def test_a_file_to_fetch_no_longer_listed_or_flagged_deleted_is_not_held() -> None:
    deleted = listed_file(B, "b.pdf", is_deleted=True)
    listed = listed_record(3, deleted)
    stale = _stands(3, listed_file(A, "a.pdf"), "a.pdf")  # no copy there
    never = _to_fetch(3, listed_file(B, "b.pdf"))
    got = _settled(listed, _known(listed), [stale, never])
    assert got == (
        _known(listed),
        [
            _no_copy(stale, model.NOT_HELD, listed=False),
            _no_copy(_as_listed(never, deleted), model.NOT_HELD),
        ],
    )


def test_a_copy_that_stands_whose_archive_is_held_back_is_as_it_was_when_leaving() -> (
    None
):
    deleted = listed_file(B, "b.pdf", is_deleted=True)
    listed = listed_record(3, deleted)
    gone = _stands(3, listed_file(A, "a.pdf"), "a.pdf")
    flagged = _stands(3, listed_file(B, "b.pdf"), "b.pdf")
    actions = _held_back(
        _archive(3, A, "a.pdf", c.NO_LONGER_LISTED),
        _archive(3, B, "b.pdf", c.FLAGGED_DELETED),
    )
    got = _settled(listed, _known(listed), [gone, flagged], actions)
    assert got == (
        _known(listed),
        [dataclasses.replace(gone, listed=False), _as_listed(flagged, deleted)],
    )


def test_a_file_flagged_deleted_without_a_row_gets_none() -> None:
    listed = listed_record(3, listed_file(A, "a.pdf", is_deleted=True))
    assert _settled(listed, _known(listed), []) == (_known(listed), [])


def test_a_file_leaving_without_a_copy_or_with_its_archive_held_back_is_as_it_was() -> (
    None
):
    deleted = listed_file(C, "c.pdf", is_deleted=True, **CHANGED)
    listed = listed_record(3, deleted)
    archived = dataclasses.replace(
        _held(3, listed_file(A, "a.pdf"), "a.pdf", status=model.ARCHIVED),
        stored_name=None,
        place="archive/x/3/a.pdf",
    )
    not_held = _no_copy(_held(3, listed_file(B, "b.pdf"), "b.pdf"), model.NOT_HELD)
    held = _held(3, listed_file(C, "c.pdf"), "c.pdf")
    actions = _held_back(_archive(3, C, "c.pdf", c.FLAGGED_DELETED))
    got = _settled(listed, _known(listed), [archived, not_held, held], actions)
    assert got == (
        _known(listed),
        [
            dataclasses.replace(archived, listed=False),
            dataclasses.replace(not_held, listed=False),
            _as_listed(held, deleted),
        ],
    )


# The files of a record that leaves, or is out of the run's types.


def test_the_files_of_a_record_no_longer_listed_leave_with_it() -> None:
    known = _known(listed_record(3), first_missed_run=EARLIER)
    held = _held(3, listed_file(A, "a.pdf"), "a.pdf")
    lost = _held(3, listed_file(B, "b.pdf"), "b.pdf")
    never = _to_fetch(3, listed_file(C, "c.pdf"))
    archived = dataclasses.replace(
        _held(3, listed_file(D, "d.pdf"), "d.pdf", status=model.ARCHIVED),
        stored_name=None,
        place="archive/x/3/d.pdf",
    )
    actions = _done(
        _archive(3, A, "a.pdf", c.RECORD_NO_LONGER_LISTED),
        _archive(3, None, "stray.txt", c.RECORD_NO_LONGER_LISTED),
        _mark(3, c.HELD_FILE_LOST, B),
        _mark(3, c.RECORD_NO_LONGER_LISTED),
    )
    got = _settled(None, known, [held, lost, never, archived], actions)
    assert got == (
        dataclasses.replace(known, status=model.NOT_LISTED),
        [
            dataclasses.replace(
                held,
                listed=False,
                status=model.ARCHIVED,
                stored_name=None,
                place=f"archive/{RUN.name}/3/a.pdf",
            ),
            _no_copy(lost, model.NOT_HELD, listed=False),
            _no_copy(never, model.NOT_HELD, listed=False),
            dataclasses.replace(archived, listed=False),
        ],
    )


def test_the_files_of_a_record_known_as_not_listed_leave_with_it() -> None:
    known = _known(listed_record(3), status=model.NOT_LISTED, first_missed_run=2)
    held = _held(3, listed_file(A, "a.pdf"), "a.pdf", listed=False)
    stands = _stands(3, listed_file(B, "b.pdf"), "b.pdf")
    stale = _stands(3, listed_file(C, "c.pdf"), "c.pdf")
    actions = _done(
        _archive(3, A, "a.pdf", c.RECORD_NO_LONGER_LISTED),
        _archive(3, B, "b.pdf", c.RECORD_NO_LONGER_LISTED),
    )
    got = _settled(None, known, [held, stands, stale], actions)
    archived = {"status": model.ARCHIVED, "stored_name": None, "listed": False}
    assert got == (
        known,
        [
            dataclasses.replace(held, place=f"archive/{RUN.name}/3/a.pdf", **archived),
            dataclasses.replace(
                stands, place=f"archive/{RUN.name}/3/b.pdf", **archived
            ),
            _no_copy(stale, model.NOT_HELD, listed=False),
        ],
    )


def test_the_files_of_a_record_out_of_the_runs_types_leave_and_are_not_listed() -> None:
    entry = listed_file(A, "a.pdf")
    listed = listed_record(3, entry, listed_file(B, "b.pdf"), record_type="BH")
    known = _known(listed_record(3, record_type="CPT"))
    held = _held(3, entry, "a.pdf")
    never = _to_fetch(3, listed_file(B, "b.pdf"))
    actions = _done(_archive(3, A, "a.pdf", c.RECORD_LEFT_TYPES))
    got = _settled(listed, known, [held, never], actions)
    assert got == (
        dataclasses.replace(known, type="BH", fields=dict(listed.fields)),
        [
            dataclasses.replace(
                held,
                listed=False,
                status=model.ARCHIVED,
                stored_name=None,
                place=f"archive/{RUN.name}/3/a.pdf",
            ),
            _no_copy(never, model.NOT_HELD, listed=False),
        ],
    )


def test_a_new_record_out_of_the_runs_types_has_no_files() -> None:
    listed = listed_record(3, listed_file(A, "a.pdf"), record_type="BH")
    actions = _done(
        _mark(3, c.NEW_RECORD), _archive(3, None, "a.pdf", c.UNKNOWN_TO_STORE)
    )
    record = dataclasses.replace(
        _known(listed), first_seen_run=None, last_seen_run=None
    )
    assert _settled(listed, None, [], actions) == (record, [])


def test_the_files_of_a_record_first_missed_are_as_they_were() -> None:
    known = _known(listed_record(3))
    held = _held(3, listed_file(A, "a.pdf"), "a.pdf")
    stale = _stands(3, listed_file(B, "b.pdf"), "b.pdf")
    never = _to_fetch(3, listed_file(C, "c.pdf"))
    actions = _done(
        _archive(3, None, "stray.txt", c.UNKNOWN_TO_STORE),
        _mark(3, c.RECORD_FIRST_MISSED),
    )
    got = _settled(None, known, [held, stale, never], actions)
    assert got == (
        dataclasses.replace(known, first_missed_run=RUN.run_id),
        [held, stale, never],
    )


def test_the_files_of_a_record_that_answered_are_as_they_were() -> None:
    known = _known(listed_record(3))
    held = _held(3, listed_file(A, "a.pdf"), "a.pdf")
    never = _to_fetch(3, listed_file(C, "c.pdf"))
    got = _settled(None, known, [never, held], answered=True)
    assert got == (known, [held, never])


# Cases that a source's listing can give.


def test_a_file_changed_at_the_source_fetched_and_not_fetched() -> None:
    old = listed_file(A, "a.pdf")
    new = listed_file(A, "a.pdf", original_name="v2.pdf", **CHANGED)
    listed = listed_record(3, new)
    held = _held(3, old, "a.pdf")
    plan = [
        _archive(3, A, "a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(3, A, "a.pdf", c.CHANGED_AT_SOURCE),
    ]
    fetched = _settled(listed, _known(listed), [held], _done(*plan), {A: FETCHED})
    not_fetched = _settled(listed, _known(listed), [held], _held_back(*plan))
    assert fetched == (
        _known(listed),
        [
            dataclasses.replace(
                held,
                original_name="v2.pdf",
                listed_size=5555,
                last_modified_on="2026-11-30T01:02:03.4",
                bytes=4321,
                sha256="b" * 64,
                etag='"0x8DD2"',
                fetched_at=AT,
                held_modified_at=AT,
                checked_at=AT,
                origin="production",
            )
        ],
    )
    assert not_fetched == (
        _known(listed),
        [dataclasses.replace(held, original_name="v2.pdf")],
    )


def test_a_record_that_leaves_and_comes_back() -> None:
    a, b, c_entry = (
        listed_file(A, "a.pdf"),
        listed_file(B, "b.pdf"),
        listed_file(C, "c.pdf"),
    )
    listed = listed_record(3, a, b, c_entry)
    known = _known(listed)
    files = [_held(3, a, "a.pdf"), _held(3, b, "b.pdf"), _to_fetch(3, c_entry)]
    first = Run(
        10, model.KIND_RUN, model.run_name(STARTED, 10), model.APPLY, STARTED, ("CPT",)
    )
    second = dataclasses.replace(first, run_id=11, name=model.run_name(STARTED, 11))
    third = dataclasses.replace(first, run_id=12, name=model.run_name(STARTED, 12))

    missed = _settled(
        None, known, files, _done(_mark(3, c.RECORD_FIRST_MISSED)), run=first
    )
    assert missed == (dataclasses.replace(known, first_missed_run=10), files)

    gone = _settled(
        None,
        missed[0],
        missed[1],
        _done(
            _archive(3, A, "a.pdf", c.RECORD_NO_LONGER_LISTED),
            _mark(3, c.HELD_FILE_LOST, B),
            _mark(3, c.RECORD_NO_LONGER_LISTED),
        ),
        run=second,
    )
    archived = dataclasses.replace(
        files[0],
        listed=False,
        status=model.ARCHIVED,
        stored_name=None,
        place=f"archive/{second.name}/3/a.pdf",
    )
    assert gone == (
        dataclasses.replace(known, first_missed_run=10, status=model.NOT_LISTED),
        [
            archived,
            _no_copy(files[1], model.NOT_HELD, listed=False),
            _no_copy(files[2], model.NOT_HELD, listed=False),
        ],
    )

    back = _settled(
        listed,
        gone[0],
        gone[1],
        _done(_mark(3, c.RECORD_LISTED_AGAIN))
        + _held_back(
            _fetch(3, A, "a.pdf", c.LISTED_AGAIN),
            _fetch(3, B, "b.pdf", c.LISTED_AGAIN),
            _fetch(3, C, "c.pdf", c.LISTED_AGAIN),
        ),
        run=third,
    )
    assert back == (
        known,
        [_to_fetch(3, a), _to_fetch(3, b), _to_fetch(3, c_entry)],
    )


def test_a_file_id_listed_twice_is_one_row_of_its_first_entry() -> None:
    first = listed_file(A, "first.pdf")
    listed = listed_record(3, first, listed_file(A, "second.pdf"))
    actions = _done(_fetch(3, A, "first.pdf", c.NEW_FILE))
    got = _settled(listed, _known(listed), [], actions, {A: FETCHED})
    assert got == (_known(listed), [_fetched_at(_to_fetch(3, first), "first.pdf")])


def test_an_id_listed_deleted_then_live_is_one_row_of_its_first_live_entry() -> None:
    deleted = listed_file(A, "first.pdf", is_deleted=True, size=1)
    live = listed_file(A, "second.pdf")
    listed = listed_record(3, deleted, live, listed_file(A, "third.pdf", size=2))
    actions = _done(_fetch(3, A, "second.pdf", c.NEW_FILE))
    got = _settled(listed, _known(listed), [], actions, {A: FETCHED})
    assert got == (_known(listed), [_fetched_at(_to_fetch(3, live), "second.pdf")])


def test_a_held_file_listed_deleted_then_live_stays_held_with_its_live_entry() -> None:
    entry = listed_file(A, "a.pdf")
    held = _held(3, entry, "a.pdf")
    listed = listed_record(3, listed_file(A, "a.pdf", is_deleted=True), entry)
    assert _settled(listed, _known(listed), [held]) == (_known(listed), [held])


def test_two_ids_with_one_name_are_two_rows_each_at_its_targets_name() -> None:
    first, second = listed_file(A, "log.pdf"), listed_file(B, "LOG.pdf")
    listed = listed_record(3, second, first)
    actions = _done(
        _fetch(3, A, "log.0000000a.pdf", c.NEW_FILE),
        _fetch(3, B, "LOG.pdf", c.NEW_FILE),
    )
    got = _settled(listed, _known(listed), [], actions, {A: FETCHED, B: OTHER_FETCHED})
    assert got == (
        _known(listed),
        [
            _fetched_at(_to_fetch(3, first), "log.0000000a.pdf"),
            _fetched_at(_to_fetch(3, second), "LOG.pdf", OTHER_FETCHED),
        ],
    )


def test_one_id_under_two_records_is_settled_for_each_apart() -> None:
    entry = listed_file(A, "a.pdf")
    three, four = listed_record(3, entry), listed_record(4, entry)
    held = _held(4, entry, "a.pdf")
    got_three = _settled(
        three, _known(three), [], _done(_fetch(3, A, "a.pdf", c.NEW_FILE)), {A: FETCHED}
    )
    got_four = _settled(four, _known(four), [held], [], {A: OTHER_FETCHED})
    assert got_three == (_known(three), [_fetched_at(_to_fetch(3, entry), "a.pdf")])
    assert got_four == (_known(four), [held])


def test_the_files_come_by_file_id_and_the_inputs_are_left_as_they_were() -> None:
    entries = [
        listed_file(C, "c.pdf"),
        listed_file(A, "a.pdf"),
        listed_file(B, "b.pdf"),
    ]
    listed = listed_record(3, *entries)
    files = [_held(3, entries[2], "b.pdf"), _held(3, entries[0], "c.pdf")]
    given = list(files)
    actions = _held_back(_fetch(3, A, "a.pdf", c.NEW_FILE))
    _, got = _settled(listed, _known(listed), files, actions)
    assert [row.file_id for row in got] == [A, B, C]
    assert files == given


# What it refuses.


def test_neither_listed_nor_known_is_refused() -> None:
    with pytest.raises(ValueError, match="neither listed nor known"):
        after(RUN, None, None, [], [], {})


@pytest.mark.parametrize("what", ["known", "file", "action"])
def test_a_row_or_an_action_of_another_record_is_refused(what: str) -> None:
    listed = listed_record(3, listed_file(A, "a.pdf"))
    known = _known(listed_record(4)) if what == "known" else _known(listed)
    files = [_held(4, listed_file(A, "a.pdf"), "a.pdf")] if what == "file" else []
    actions = _done(_mark(4, c.NEW_RECORD)) if what == "action" else []
    with pytest.raises(ValueError, match="record 4"):
        after(RUN, listed, known, files, actions, {})


def test_two_rows_of_one_file_are_refused() -> None:
    listed = listed_record(3)
    row = _held(3, listed_file(A, "a.pdf"), "a.pdf")
    with pytest.raises(ValueError, match=f"file {A}"):
        after(RUN, listed, _known(listed), [row, row], [], {})


def test_two_actions_of_one_kind_for_one_file_are_refused() -> None:
    listed = listed_record(3, listed_file(A, "a.pdf"))
    actions = _held_back(
        _fetch(3, A, "a.pdf", c.NEW_FILE), _fetch(3, A, "b.pdf", c.NEW_FILE)
    )
    with pytest.raises(ValueError, match=f"file {A}"):
        after(RUN, listed, None, [], actions, {})


def test_a_mark_not_carried_out_is_refused() -> None:
    known = _known(listed_record(3))
    with pytest.raises(ValueError, match="MARK"):
        after(RUN, None, known, [], _held_back(_mark(3, c.RECORD_FIRST_MISSED)), {})


def test_a_fetch_carried_out_without_its_file_fetched_is_refused() -> None:
    listed = listed_record(3, listed_file(A, "a.pdf"))
    actions = _done(_fetch(3, A, "a.pdf", c.NEW_FILE))
    with pytest.raises(ValueError, match=f"file {A}"):
        after(RUN, listed, None, [], actions, {B: FETCHED})


@pytest.mark.parametrize("target", ["mirror/4/a.pdf", "mirror/3/x/a.pdf", "mirror/3/"])
def test_a_target_out_of_its_records_folder_is_refused(target: str) -> None:
    listed = listed_record(3, listed_file(A, "a.pdf"))
    fetch = Action(model.FETCH, 3, A, None, target, c.NEW_FILE)
    with pytest.raises(ValueError, match="not a place in the folder of record 3"):
        after(RUN, listed, None, [], _done(fetch), {A: FETCHED})


@pytest.mark.parametrize("case", ["listed", "first missed", "gone", "not listed"])
def test_answered_is_refused_for_a_record_the_comparison_would_not_keep(
    case: str,
) -> None:
    listed = listed_record(3) if case == "listed" else None
    status = model.NOT_LISTED if case == "not listed" else model.LISTED
    known = _known(listed_record(3), status=status)
    reason = {"first missed": c.RECORD_FIRST_MISSED, "gone": c.RECORD_NO_LONGER_LISTED}
    actions = _done(_mark(3, reason[case])) if case in reason else []
    with pytest.raises(ValueError, match="answered"):
        after(RUN, listed, known, [], actions, {}, answered=True)


def test_the_module_reads_no_store_folder_or_clock() -> None:
    tree = ast.parse(Path(rows.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert imported <= {
        "collections.abc",
        "dataclasses",
        "geotech_extract.sync",
        "geotech_extract.sync.apply",
        "geotech_extract.sync.compare",
        "geotech_extract.sync.model",
        "geotech_extract.times",
    }


# At scale: random sites, carried through runs. Each run's plan is carried out
# as the engine would (a fetch not had holds back the archive of its id and
# what waits on that name: apply.held_back), by hand in the folder; the rows
# are worked out, written with Store.settle, and the same listing is compared
# again: it must plan exactly what was not carried out, and stop at nothing.

POOL_IDS = tuple(file_id(number) for number in range(1, 9))
POOL_NAMES = (
    "a.pdf",
    "A.pdf",
    "a?.pdf",
    "b.pdf",
    "c.xls",
    "log.pdf",
    "LOG.pdf",
    "d e.txt",
)
POOL_SIZES = (100, 200, None)
POOL_TIMES = ("2025-01-02T03:04:05.6", "2025-06-07T08:09:10.1", None)
RECORD_IDS = range(1, 7)
RECORD_TYPES = ("CPT", "CPT", "SCP", "BH")
RUN_TYPES = (("CPT",), ("CPT", "SCP"))
SITES = 300
"""How many random sites the suite carries through runs."""
RUNS = 4
"""How many runs each site is carried through."""


def _random_entry(rng: random.Random) -> ListedFile:
    return listed_file(
        rng.choice(POOL_IDS),
        rng.choice(POOL_NAMES),
        size=rng.choice(POOL_SIZES),
        last_modified_on=rng.choice(POOL_TIMES),
        is_deleted=rng.random() < 0.1,
    )


def _next_files(
    rng: random.Random, files: Sequence[ListedFile]
) -> tuple[ListedFile, ...]:
    """Change a record's list of files as a source might between two runs."""
    out = list(files)
    for _ in range(rng.randrange(4)):
        kind = rng.randrange(8)
        if kind <= 1 or not out:
            out.insert(rng.randrange(len(out) + 1), _random_entry(rng))
            continue
        at = rng.randrange(len(out))
        if kind == 2:
            del out[at]
        elif kind == 3:  # a name changed
            out[at] = dataclasses.replace(out[at], name=rng.choice(POOL_NAMES))
        elif kind == 4:  # changed at the source
            out[at] = dataclasses.replace(
                out[at],
                size=rng.choice(POOL_SIZES),
                last_modified_on=rng.choice(POOL_TIMES),
            )
        elif kind == 5:
            out[at] = dataclasses.replace(out[at], is_deleted=not out[at].is_deleted)
        elif kind == 6:  # the id listed again, under another name
            out.append(dataclasses.replace(out[at], name=rng.choice(POOL_NAMES)))
        else:
            rng.shuffle(out)
    return tuple(out)


def _copy_fetched(content: bytes) -> Fetched:
    return Fetched(
        bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        etag=f'"0x{hashlib.md5(content).hexdigest()[:8].upper()}"',
        md5_checked=True,
        at=NOW,
    )


def _still(action: Action) -> Action:
    """An action not carried out, as the next comparison gives it again.

    A file to fetch that was not fetched is still to fetch (a held file
    missing too, once another file has taken its name). An entry without an
    id goes to the archive whatever the reason, which follows the record's
    row: an entry a stop left in the folder of a record gone, or of a new
    record out of the types, is archived as unknown to the store, or as of a
    record that left the types, once the record's MARK is settled.
    """
    if action.kind == model.FETCH and action.reason in (
        c.NEW_FILE,
        c.LISTED_AGAIN,
        c.HELD_FILE_MISSING,
    ):
        return dataclasses.replace(action, reason=c.STILL_TO_FETCH)
    if action.kind == model.ARCHIVE and action.file_id is None:
        return dataclasses.replace(action, reason=c.UNKNOWN_TO_STORE)
    return action


class _Site:
    """A store and a source's folder, carried through runs at random."""

    def __init__(self, root: Path, seed: int) -> None:
        self.rng = random.Random(seed)
        self.root = root
        self.mirror = root / "mirror"
        self.mirror.mkdir(parents=True)
        self.store = Store(root / "sync.sqlite")
        # Speed alone: the tests of the store pin what synchronous=FULL keeps.
        self.store.connection_for_tests.execute("PRAGMA synchronous = OFF")
        self.catalog: dict[int, ListedRecord] = {}
        self.counts: dict[str, int] = {}
        self.last: tuple[
            list[tuple[int, Action]],
            set[int],
            set[int],
            dict[tuple[int, str], KnownFile],
        ] = ([], set(), set(), {})

    def count(self, what: str, by: int = 1) -> None:
        self.counts[what] = self.counts.get(what, 0) + by

    def listing(self) -> list[ListedRecord]:
        """List records: new, changed, of another type, missed, or back."""
        rng = self.rng
        listed = []
        for record_id in RECORD_IDS:
            old = self.catalog.get(record_id)
            if old is None:
                if rng.random() < 0.4:
                    continue
                entries = [_random_entry(rng) for _ in range(rng.randrange(5))]
                new = listed_record(
                    record_id, *entries, record_type=rng.choice(RECORD_TYPES)
                )
            elif rng.random() < 0.2:
                continue
            else:
                record_type = old.type
                if rng.random() < 0.1:
                    record_type = rng.choice(RECORD_TYPES)
                fields = dict(old.fields)
                if rng.random() < 0.1:
                    fields["Remarks"] = f"remark {rng.randrange(1000)}"
                new = ListedRecord(
                    record_id, record_type, fields, _next_files(rng, old.files)
                )
            self.catalog[record_id] = new
            listed.append(new)
        return listed

    def put(self, relative: str, content: bytes = b"made up") -> None:
        path = folder.resolve(self.root, relative)
        if not os.path.lexists(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def disturb(self) -> None:
        """Change the folder and the store as people, verify and FETCH do."""
        rng = self.rng
        for row in list(self.store.known_files()):
            if row.status != model.HELD:
                continue
            path = folder.resolve(self.root, row.place or "")
            draw = rng.random()
            if draw < 0.05:  # missing, or lost
                path.unlink(missing_ok=True)
            elif draw < 0.10:  # differs from its blob: its copy stands
                self.store.mark_to_fetch(row.record_id, row.file_id)
            elif draw < 0.13:  # marked, and its copy gone since
                self.store.mark_to_fetch(row.record_id, row.file_id)
                path.unlink(missing_ok=True)
        if rng.random() < 0.2:
            record_id = rng.choice([*RECORD_IDS, 9])
            name = rng.choice(("a.pdf", "A.pdf", "b.pdf", "log.pdf", "stray.txt"))
            self.put(f"mirror/{record_id}/{name}", b"unknown")
        if rng.random() < 0.05:
            self.put("mirror/loose.txt")
        if rng.random() < 0.05:
            self.put("mirror/abc/x.txt")
        if rng.random() < 0.05:
            link = self.mirror / str(rng.choice(RECORD_IDS)) / "b.pdf"
            if not os.path.lexists(link):
                link.parent.mkdir(exist_ok=True)
                link.symlink_to("nowhere")

    def carry_out(
        self, run: Run, plan: Sequence[tuple[int, Action]], carried: set[int]
    ) -> dict[int, bytes]:
        """Make the moves carried out by hand, archives first; give what was fetched."""
        moves = [(seq, a) for seq, a in plan if seq in carried and a.kind != model.MARK]
        for _, action in moves:
            if action.kind == model.ARCHIVE:
                source = folder.resolve(self.root, action.source or "")
                to = folder.resolve(self.root, archive_place(run, action.source or ""))
                to.parent.mkdir(parents=True, exist_ok=True)
                assert not os.path.lexists(to)
                os.rename(source, to)
        aside = []
        for seq, action in moves:
            if action.kind == model.RENAME:
                source = folder.resolve(self.root, action.source or "")
                parked = source.with_name(f"{source.name}.{seq}.aside")
                os.rename(source, parked)
                aside.append((parked, folder.resolve(self.root, action.target or "")))
        for parked, target in aside:
            assert not os.path.lexists(target)
            os.rename(parked, target)
        contents = {}
        for seq, action in moves:
            if action.kind == model.FETCH:
                contents[seq] = f"run {run.run_id}: {action.file_id}".encode()
                target = folder.resolve(self.root, action.target or "")
                assert not os.path.lexists(target)
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(contents[seq])
        return contents

    def settle(
        self,
        run: Run,
        listed: Mapping[int, ListedRecord],
        plan: Sequence[tuple[int, Action]],
        carried: set[int],
        fetched: set[int],
        settled: set[int],
    ) -> None:
        """Work out the rows of the records settled, check them settled twice, write them."""
        known = {record.record_id: record for record in self.store.known_records()}
        files: dict[int, list[KnownFile]] = {}
        for row in self.store.known_files():
            files.setdefault(row.record_id, []).append(row)
        misses = self.store.misses(run.run_id)
        of_record: dict[int, list[tuple[int, Action]]] = {}
        for seq, action in plan:
            of_record.setdefault(action.record_id, []).append((seq, action))
        for record_id in sorted({*listed, *known, *of_record} & settled):
            mine = of_record.get(record_id, [])
            seqs = [seq for seq, _ in mine if seq in carried]
            if record_id not in listed and record_id not in known:
                if seqs:
                    self.store.settle(run.run_id, seqs, NOW)
                continue
            actions = [(action, seq in carried) for seq, action in mine]
            got = {
                action.file_id or "": _copy_fetched(
                    f"run {run.run_id}: {action.file_id}".encode()
                )
                for seq, action in mine
                if seq in fetched
            }
            answered = misses.get(record_id, False)
            given = (listed.get(record_id), known.get(record_id))
            record, rows_now = after(
                run, *given, files.get(record_id, []), actions, got, answered=answered
            )
            again = after(
                run, given[0], record, rows_now, actions, got, answered=answered
            )
            assert again == (record, rows_now)
            self.store.settle(run.run_id, seqs, NOW, record=record, files=rows_now)

    def check_folder(
        self,
        run: Run,
        plan: Sequence[tuple[int, Action]],
        carried: set[int],
        contents: Mapping[int, bytes],
    ) -> None:
        """Every entry of the mirror is one row's copy, or waits for its archive.

        And every fetch carried out left its row held at its target, with the
        hash of what is there; every file archived by the run is in the
        archive where its row says.
        """
        waiting = {
            a.source
            for seq, a in plan
            if seq not in carried and a.kind == model.ARCHIVE
        }
        loose, folders = folder.scan(self.mirror)
        assert {f"mirror/{name}" for name in loose} <= waiting
        at: dict[str, list[KnownFile]] = {}
        rows_now = {
            (row.record_id, row.file_id): row for row in self.store.known_files()
        }
        for row in rows_now.values():
            if row.place is not None and row.status in (model.HELD, model.TO_FETCH):
                at.setdefault(row.place, []).append(row)
            if row.status == model.ARCHIVED and (row.place or "").startswith(
                f"archive/{run.name}/"
            ):
                assert folder.resolve(self.root, row.place or "").is_file()
        for name, entries in folders.items():
            for entry in entries:
                place = f"mirror/{name}/{entry.name}"
                copies = len(at.get(place, []))
                assert copies <= 1
                assert place in waiting or (entry.regular and copies == 1)
        actions = dict(plan)
        for seq, content in contents.items():
            action = actions[seq]
            row = rows_now[action.record_id, action.file_id or ""]
            assert (row.status, row.place) == (model.HELD, action.target)
            assert row.sha256 == hashlib.sha256(content).hexdigest()
            assert folder.resolve(self.root, row.place or "").read_bytes() == content

    def mark_after_the_plan(
        self, plan: Sequence[tuple[int, Action]]
    ) -> dict[tuple[int, str], KnownFile]:
        """Mark held files to fetch as phase FETCH does, after the plan is made.

        Of each record with a fetch, a share of the held files that no action
        names (phase FETCH checks those never checked; the rows do not read
        ``checked_at``, so any is taken here): ``Store.mark_to_fetch``, every
        other column kept, the copy left where it is.

        Returns
        -------
        dict[tuple[int, str], KnownFile]
            Each file marked, by record and id, its row as marked.
        """
        named = {(a.record_id, a.file_id) for _, a in plan if a.file_id is not None}
        fetching = {a.record_id for _, a in plan if a.kind == model.FETCH}
        share = self.rng.choice((0.0, 0.3, 1.0))
        marked = {}
        for row in list(self.store.known_files()):
            if (
                row.status == model.HELD
                and row.record_id in fetching
                and (row.record_id, row.file_id) not in named
                and self.rng.random() < share
            ):
                self.store.mark_to_fetch(row.record_id, row.file_id)
                key = (row.record_id, row.file_id)
                marked[key] = dataclasses.replace(row, status=model.TO_FETCH)
        return marked

    def check_marked(self, marked: Mapping[tuple[int, str], KnownFile]) -> None:
        """Each file marked after the plan is still to fetch, its copy's row kept."""
        copy = ("status", "stored_name", "place", "bytes", "sha256", "etag")
        copy += ("fetched_at", "origin", "held_modified_at", "checked_at")
        rows_now = {(r.record_id, r.file_id): r for r in self.store.known_files()}
        for key, row in marked.items():
            now = rows_now[key]
            assert [getattr(now, name) for name in copy] == [
                getattr(row, name) for name in copy
            ]
            assert folder.resolve(self.root, now.place or "").is_file()

    def run_once(self, *, found_made: bool = False) -> tuple[list[Action], set[int]]:
        """One run: list, disturb, compare, carry out in part, settle, compare again.

        The plan is carried out as the engine would: a fetch not had holds
        back the archive of its id and what waits on that name
        (``apply.held_back``). Now and then the engine stops at a record:
        the records before it are done and settled, those after it untouched,
        and of the record itself a part closed as the engine's order closes
        it (a move with what frees its target; a file's archive with its
        fetch); a record whose moves were not reached is not settled at all.
        With ``found_made``, an archive held back for its fetch may be found
        made (a stop fell after it): it is carried out, its fetch is not.

        Returns
        -------
        tuple[list[Action], set[int]]
            The second plan, and the records whose rows were written.
        """
        rng = self.rng
        types = rng.choice(RUN_TYPES)
        run = self.store.begin_run(model.KIND_RUN, PACKAGE_VERSION, NOW, types=types)
        listing = self.listing()
        self.store.add_listed_page(run.run_id, listing)
        listed = {record.record_id: record for record in listing}
        for known in list(self.store.known_records()):
            if known.status == model.LISTED and known.record_id not in listed:
                self.store.note_miss(run.run_id, known.record_id, rng.random() < 0.2)
        self.disturb()
        first = c.compare(self.store, run.run_id, types, self.mirror)
        self.store.set_actions(run.run_id, first)
        plan = self.store.pending_actions(run.run_id)
        marked = self.mark_after_the_plan(plan)
        share = rng.choice((0.0, 0.5, 0.9, 1.0))
        fetched = {
            seq for seq, a in plan if a.kind == model.FETCH and rng.random() < share
        }
        made: set[int] = set()
        if found_made:
            held = apply.held_back(plan, fetched)
            made = {
                seq
                for seq, a in plan
                if seq in held
                and a.kind == model.ARCHIVE
                and _fetch_seq(plan, a) not in fetched
                and rng.random() < 0.5
            }
        rest = [(seq, a) for seq, a in plan if seq not in made]
        carried = {seq for seq, _ in plan} - apply.held_back(rest, fetched)
        settled = {a.record_id for _, a in plan} | set(listed)
        settled |= {record.record_id for record in self.store.known_records()}
        if rng.random() < 0.3:
            carried, settled = _stop(rng, plan, carried)
        contents = self.carry_out(run, plan, carried)
        self.settle(run, listed, plan, carried, fetched, settled)
        self.store.seen_by(run.run_id)
        self.check_marked(marked)
        self.check_folder(run, plan, carried, contents)
        second = c.compare(self.store, run.run_id, types, self.mirror)
        self.store.end_run(run.run_id, model.DONE, NOW)
        for _, action in plan:
            self.count(f"{action.kind}: {action.reason}")
        self.count("carried out", len(carried))
        self.count("held back", len(plan) - len(carried))
        self.count("found made", len(made))
        self.count("marked after the plan", len(marked))
        self.last = (plan, carried, made, marked)
        return second, settled


def _fetch_seq(plan: Sequence[tuple[int, Action]], archive: Action) -> int | None:
    """The seq of the FETCH of an archive's file, if the plan has one."""
    for seq, action in plan:
        if (
            action.kind == model.FETCH
            and action.record_id == archive.record_id
            and action.file_id == archive.file_id
        ):
            return seq
    return None


def _stop(
    rng: random.Random, plan: Sequence[tuple[int, Action]], carried: set[int]
) -> tuple[set[int], set[int]]:
    """Cut the engine's work at a record, as a stop would.

    Returns
    -------
    tuple[set[int], set[int]]
        The seqs carried out, and the records settled: those with a move
        carried out up to the record the stop fell in.
    """
    actions = dict(plan)
    moved = sorted(
        {a.record_id for seq, a in plan if seq in carried and a.kind != model.MARK}
    )
    if not moved:  # a stop before anything: nothing is settled
        return set(), set()
    at = rng.choice(moved)
    part = {
        seq
        for seq in carried
        if actions[seq].record_id == at
        and actions[seq].kind != model.MARK
        and rng.random() < 0.5
    }
    frees = {a.source: seq for seq, a in plan if a.source is not None}
    pair: dict[int, int] = {}
    for seq, a in plan:
        if a.kind == model.ARCHIVE and a.file_id is not None:
            fetch = _fetch_seq(plan, a)
            if fetch is not None:
                pair[seq], pair[fetch] = fetch, seq
    changed = True
    while changed:
        changed = False
        for seq in sorted(part):
            needs = [frees.get(actions[seq].target or ""), pair.get(seq)]
            if any(other is not None and other not in part for other in needs):
                part.discard(seq)
                changed = True
    # Only the engine's records are settled before a stop: those with a move
    # carried out, up to the one the stop fell in (if it moved anything).
    settled = {record_id for record_id in moved if record_id < at}
    if part:
        settled.add(at)
    kept = {
        seq
        for seq in carried
        if actions[seq].record_id in settled
        and (
            actions[seq].record_id != at
            or seq in part
            or actions[seq].kind == model.MARK
        )
    }
    return kept, settled


def _mark_of(record_id: int, reason: str) -> Action:
    return Action(model.MARK, record_id, None, None, None, reason)


def _missed_and_settled(
    plan: Sequence[tuple[int, Action]], carried: set[int]
) -> set[int]:
    """The records first missed whose MARK is carried out: missed again, they go."""
    return {
        a.record_id
        for seq, a in plan
        if seq in carried and a.kind == model.MARK and a.reason == c.RECORD_FIRST_MISSED
    }


def _check_missed_again(second: Sequence[Action], missed: set[int]) -> None:
    for record_id in missed:
        again = [a for a in second if a.record_id == record_id]
        assert _mark_of(record_id, c.RECORD_NO_LONGER_LISTED) in again
        assert {a.reason for a in again} <= {
            c.RECORD_NO_LONGER_LISTED,
            c.HELD_FILE_LOST,
        }


def _differs(marked: Mapping[tuple[int, str], KnownFile]) -> list[Action]:
    """What the next comparison plans for files marked after the plan: the pair it
    gives a copy that stands, its archive under its id and its fetch."""
    pairs = []
    for (record_id, an_id), row in marked.items():
        reason = c.DIFFERS_FROM_SOURCE
        pairs.append(Action(model.ARCHIVE, record_id, an_id, row.place, None, reason))
        pairs.append(Action(model.FETCH, record_id, an_id, None, row.place, reason))
    return pairs


def _run_and_check(site: _Site) -> None:
    """Carry a site through one run; the next comparison plans exactly what is left.

    What is left: the actions not carried out, and for each file marked after
    the plan, the archive of its copy under its id and its fetch.
    """
    second, _ = site.run_once()
    plan, carried, _, marked = site.last
    missed = _missed_and_settled(plan, carried)
    left = sorted(
        [
            *(
                _still(a)
                for seq, a in plan
                if seq not in carried and a.record_id not in missed
            ),
            *_differs(marked),
        ],
        key=model.action_key,
    )
    again = sorted(
        (_still(a) for a in second if a.record_id not in missed),
        key=model.action_key,
    )
    assert again == left
    _check_missed_again(second, missed)


@pytest.mark.parametrize("seed", range(SITES))
def test_the_next_comparison_plans_again_exactly_what_was_not_carried_out(
    tmp_path: Path, seed: int
) -> None:
    site = _Site(tmp_path / "nzgd", seed)
    try:
        for _ in range(RUNS):
            _run_and_check(site)
    finally:
        site.store.close()


def _for_its_file(action: Action) -> tuple[str, int, str, str]:
    """An action by kind, record, file (or source) and reason, a fetch as still to fetch."""
    reason = c.STILL_TO_FETCH if action.kind == model.FETCH else _still(action).reason
    return (
        action.kind,
        action.record_id,
        action.file_id or action.source or "",
        reason,
    )


def _run_found_made_and_check(site: _Site) -> None:
    """As :func:`_run_and_check`, an archive held back for its fetch found made.

    The file is then to fetch without a copy: the next comparison fetches it
    as still to fetch, perhaps under another name (its old name is no
    longer taken), and may rename a held file to the name it now has. What
    is checked: no stop, every action not carried out planned again for its
    file, and nothing else but renames.
    """
    second, _ = site.run_once(found_made=True)
    plan, carried, made, marked = site.last
    missed = _missed_and_settled(plan, carried)
    left = Counter(
        _for_its_file(a)
        for seq, a in plan
        if seq not in carried and a.record_id not in missed
    )
    left.update(_for_its_file(a) for a in _differs(marked))
    again = Counter(_for_its_file(a) for a in second if a.record_id not in missed)
    assert left - again == Counter()
    extra = again - left
    assert {kind for kind, *_ in extra} <= {model.RENAME}
    if not made:
        assert extra == Counter()
    site.count("renamed again", sum(extra.values()))
    _check_missed_again(second, missed)


@pytest.mark.parametrize("seed", range(SITES // 3))
def test_an_archive_found_made_without_its_fetch_leaves_rows_the_next_run_takes(
    tmp_path: Path, seed: int
) -> None:
    site = _Site(tmp_path / "nzgd", seed + SITES)
    try:
        for _ in range(RUNS):
            _run_found_made_and_check(site)
    finally:
        site.store.close()
