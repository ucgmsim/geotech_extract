import contextlib
import dataclasses
import os
import sqlite3
from collections.abc import Generator, Sequence
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.sync import compare as c
from geotech_extract.sync import model
from geotech_extract.sync.compare import compare
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.folder import NO_RECORD
from geotech_extract.sync.model import Action, KnownFile, ListedRecord
from geotech_extract.sync.plan import Limits, findings
from geotech_extract.sync.store import Store, StoreError
from tests.sync.fake_api import file_id
from tests.sync.prepared import (
    LAST_MODIFIED,
    SIZE,
    add_known_file,
    add_known_record,
    add_listing,
    begin_run,
    ended_run,
    hold,
    listed_file,
    listed_record,
    put,
)

TYPES = ("CPT", "SCP")
A = file_id(0xA)
B = file_id(0xB)
C = file_id(0xC)


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


@pytest.fixture
def mirror(tmp_path: Path) -> Path:
    folder = tmp_path / "mirror"
    folder.mkdir()
    return folder


def _fetch(record_id: int, an_id: str, name: str, reason: str) -> Action:
    return Action(
        model.FETCH, record_id, an_id, None, f"mirror/{record_id}/{name}", reason
    )


def _archive(record_id: int, an_id: str | None, relative: str, reason: str) -> Action:
    return Action(model.ARCHIVE, record_id, an_id, f"mirror/{relative}", None, reason)


def _mark(record_id: int, reason: str, an_id: str | None = None) -> Action:
    return Action(model.MARK, record_id, an_id, None, None, reason)


def _rename(record_id: int, an_id: str, old: str, new: str) -> Action:
    return Action(
        model.RENAME,
        record_id,
        an_id,
        f"mirror/{record_id}/{old}",
        f"mirror/{record_id}/{new}",
        c.RENAMED_AT_SOURCE,
    )


def _compare(
    store: Store, run_id: int, mirror: Path, types: Sequence[str] = TYPES
) -> list[Action]:
    return compare(store, run_id, types, mirror)


def _stand(store: Store, mirror: Path, listed: ListedRecord, *file_ids: str) -> None:
    """Hold a record's files in the mirror, then mark some to fetch: they stand."""
    hold(store, listed, mirror=mirror)
    for an_id in file_ids:
        store.mark_to_fetch(listed.record_id, an_id)


def test_every_reason_is_a_distinct_constant() -> None:
    assert len(set(c.REASONS)) == len(c.REASONS) == 17
    for reason in c.REASONS:
        assert reason.strip() == reason
        assert "\t" not in reason
        assert "\n" not in reason
    assert NO_RECORD == 0


def test_differs_from_the_source_comes_after_changed_at_the_source() -> None:
    assert c.DIFFERS_FROM_SOURCE == "differs from the source"
    after = c.REASONS.index(c.CHANGED_AT_SOURCE) + 1
    assert c.REASONS.index(c.DIFFERS_FROM_SOURCE) == after


def test_nothing_to_do_gives_no_actions(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    held = listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b?.xls"))
    other = listed_record(2, record_type="BH")
    add_listing(store, run_id, held, other)
    hold(store, held, other, mirror=mirror, run_id=run_id)
    (mirror / "3").mkdir()  # an empty folder gives no action
    assert _compare(store, run_id, mirror) == []


def test_a_record_not_known_is_marked_new_and_its_files_fetched(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_listing(
        store,
        run_id,
        listed_record(
            1,
            listed_file(B, "b?.xls"),
            listed_file(A, "a.pdf"),
            listed_file(C, "gone.pdf", is_deleted=True),
        ),
        listed_record(2, record_type="BH"),
        listed_record(3),
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(1, A, "a.pdf", c.NEW_FILE),
        _fetch(1, B, "b.xls", c.NEW_FILE),
        _mark(1, c.NEW_RECORD),
        _mark(2, c.NEW_RECORD),
        _mark(3, c.NEW_RECORD),
    ]


def test_files_of_a_type_not_configured_are_never_fetched(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 4, record_type="BH")
    add_listing(
        store,
        run_id,
        listed_record(3, listed_file(A, "a.pdf"), record_type="BH"),
        listed_record(4, listed_file(B, "b.pdf"), record_type="BH"),
    )
    assert _compare(store, run_id, mirror) == [_mark(3, c.NEW_RECORD)]


@pytest.mark.parametrize(
    "change",
    [
        {"Remarks": "another remark"},
        {"ProjectId": 7.0},
        {"HasReportedIssues": 0},
        {"GroundLevel": 0},
    ],
    ids=["text", "a whole number as a float", "a boolean as a number", "null"],
)
def test_a_record_whose_fields_differ_is_marked(
    store: Store, mirror: Path, change: dict[str, Any]
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_listing(store, run_id, listed_record(1, **change))
    assert _compare(store, run_id, mirror) == [_mark(1, c.RECORD_FIELDS_CHANGED)]


def test_the_order_of_the_fields_does_not_matter(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    fields = dict(listed_record(1).fields)
    add_known_record(store, 1, fields=dict(reversed(list(fields.items()))))
    add_listing(store, run_id, listed_record(1))
    assert _compare(store, run_id, mirror) == []


def test_a_record_not_listed_and_listed_again_is_marked(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1, status=model.NOT_LISTED)
    add_listing(store, run_id, listed_record(1, Remarks="changed meanwhile"))
    assert _compare(store, run_id, mirror) == [
        _mark(1, c.RECORD_FIELDS_CHANGED),
        _mark(1, c.RECORD_LISTED_AGAIN),
    ]


def test_a_record_missing_once_and_listed_again_is_only_marked(
    store: Store, mirror: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    listed = listed_record(2, listed_file(A, "a.pdf"))
    hold(store, listed, mirror=mirror)
    store.connection_for_tests.execute(
        "UPDATE record SET first_missed_run = ? WHERE record_id = 2", (missed_in,)
    )
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == [_mark(2, c.RECORD_LISTED_AGAIN)]


def test_a_record_first_missed_is_marked_and_keeps_its_folder(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(5, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(6))
    store.note_miss(run_id, 5, answered=False)
    assert _compare(store, run_id, mirror) == [
        _mark(5, c.RECORD_FIRST_MISSED),
        _mark(6, c.NEW_RECORD),
    ]


def test_a_record_missed_twice_is_no_longer_listed_and_its_folder_archived(
    store: Store, mirror: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    add_known_record(store, 5, first_missed_run=missed_in)
    add_known_file(store, A, 5, listed_name="a.pdf")
    add_known_file(store, B, 5, listed_name="b.pdf")  # held, but not in the folder
    put(mirror, "5/a.pdf")
    put(mirror, "5/extra.txt")
    store.note_miss(run_id, 5, answered=False)
    assert _compare(store, run_id, mirror) == [
        _archive(5, A, "5/a.pdf", c.RECORD_NO_LONGER_LISTED),
        _archive(5, None, "5/extra.txt", c.RECORD_NO_LONGER_LISTED),
        _mark(5, c.HELD_FILE_LOST, B),
        _mark(5, c.RECORD_NO_LONGER_LISTED),
    ]


def test_a_record_missing_that_was_not_asked_for_stops_the_run(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 5)
    with pytest.raises(SyncStop, match="record 5"):
        _compare(store, run_id, mirror)


def test_missing_records_are_those_known_as_listed_that_the_listing_lacks(
    store: Store,
) -> None:
    run_id = begin_run(store)
    for record_id in (1, 2, 4, 9):
        add_known_record(store, record_id)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_listing(store, run_id, listed_record(1), listed_record(4), listed_record(7))
    assert store.missing_from_listing(run_id) == [2, 9]


def test_missing_records_are_read_from_the_runs_own_listing(store: Store) -> None:
    first = begin_run(store)
    for record_id in (5, 1, 3):
        add_known_record(store, record_id)
    add_listing(store, first, listed_record(3))
    assert store.missing_from_listing(first) == [1, 5]
    # Another run's listing counts for nothing; a run with none lacks them all.
    assert store.missing_from_listing(first + 1) == [1, 3, 5]


@pytest.mark.parametrize(
    ("table", "what"),
    [
        ("listed_record", "the listing of run 1"),
        ("listed_file", "the listing of run 1"),
        ("record", "the known records"),
    ],
)
def test_missing_records_of_a_store_that_cannot_be_read_are_refused_in_its_words(
    tmp_path: Path, table: str, what: str
) -> None:
    # As the comparison refused them when it read the whole listing, then the
    # known records: a table of the listing gone, then the records'.
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run_id = begin_run(store)
        add_known_record(store, 2)
        add_listing(store, run_id, listed_record(3))
    with contextlib.closing(sqlite3.connect(path)) as connection:
        connection.execute(f"DROP TABLE {table}")
        connection.commit()

    with Store(path) as store, pytest.raises(StoreError) as raised:
        store.missing_from_listing(run_id)

    assert str(raised.value) == (
        f"cannot read {what} from the sync store {path}: no such table: {table}"
    )


def test_a_record_that_left_the_configured_types_has_its_folder_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    # Record 1 was a CPT and is now listed as a BH; its file B was lost.
    hold(
        store,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        mirror=mirror,
    )
    (mirror / "1" / "b.pdf").unlink()
    # Record 2 is of a type taken out of the configuration.
    add_known_record(store, 2, record_type="SCP")
    put(mirror, "2/x.pdf")
    # Record 3 is of a type not configured, but has no folder.
    add_known_record(store, 3, record_type="BH")
    # Record 4 is new, of a type not configured, and has a folder.
    put(mirror, "4/y.pdf")
    add_listing(
        store,
        run_id,
        listed_record(1, record_type="BH"),
        listed_record(2, record_type="SCP"),
        listed_record(3, record_type="BH"),
        listed_record(4, record_type="BH"),
    )
    assert _compare(store, run_id, mirror, types=("CPT",)) == [
        _archive(1, A, "1/a.pdf", c.RECORD_LEFT_TYPES),
        _mark(1, c.HELD_FILE_LOST, B),
        _mark(1, c.RECORD_FIELDS_CHANGED),
        _archive(2, None, "2/x.pdf", c.RECORD_LEFT_TYPES),
        _archive(4, None, "4/y.pdf", c.UNKNOWN_TO_STORE),
        _mark(4, c.NEW_RECORD),
    ]


HELD_A = KnownFile(
    file_id=A,
    record_id=1,
    listed_name="a.pdf",
    listed_size=SIZE,
    last_modified_on=LAST_MODIFIED,
    listed=True,
    stored_name="a.pdf",
    status=model.HELD,
    bytes=SIZE,
    sha256=None,
    etag=None,
    origin=None,
    held_modified_at=None,
    checked_at=None,
    place="mirror/1/a.pdf",
)
"""A file held in step with its listing, as ``a.pdf`` in record 1's folder."""


@pytest.mark.parametrize(
    ("known", "present", "name", "expected"),
    [
        pytest.param(None, {"a.pdf"}, "a.pdf", [("fetch", c.NEW_FILE)], id="new"),
        pytest.param(
            dataclasses.replace(HELD_A, status=model.TO_FETCH),
            {"a.pdf"},
            "a.pdf",
            [("archive", c.DIFFERS_FROM_SOURCE), ("fetch", c.DIFFERS_FROM_SOURCE)],
            id="a copy that stands",
        ),
        pytest.param(
            dataclasses.replace(HELD_A, status=model.TO_FETCH),
            set(),
            "a.pdf",
            [("fetch", c.STILL_TO_FETCH)],
            id="to fetch, its copy gone",
        ),
        pytest.param(
            dataclasses.replace(
                HELD_A, status=model.TO_FETCH, stored_name=None, place=None
            ),
            {"a.pdf"},
            "a.pdf",
            [("fetch", c.STILL_TO_FETCH)],
            id="to fetch, never placed",
        ),
        pytest.param(
            dataclasses.replace(HELD_A, status=model.ARCHIVED, place=None),
            {"a.pdf"},
            "a.pdf",
            [("fetch", c.LISTED_AGAIN)],
            id="archived",
        ),
        pytest.param(
            dataclasses.replace(HELD_A, status=model.NOT_HELD, place=None),
            set(),
            "a.pdf",
            [("fetch", c.LISTED_AGAIN)],
            id="not held",
        ),
        pytest.param(
            HELD_A, {"b.pdf"}, "a.pdf", [("fetch", c.HELD_FILE_MISSING)], id="missing"
        ),
        pytest.param(
            dataclasses.replace(HELD_A, last_modified_on="2020-01-01T00:00:00"),
            {"a.pdf"},
            "a.pdf",
            [("archive", c.CHANGED_AT_SOURCE), ("fetch", c.CHANGED_AT_SOURCE)],
            id="its time changed",
        ),
        pytest.param(
            dataclasses.replace(HELD_A, listed_size=SIZE + 1),
            {"a.pdf"},
            "a.pdf",
            [("archive", c.CHANGED_AT_SOURCE), ("fetch", c.CHANGED_AT_SOURCE)],
            id="its size changed",
        ),
        pytest.param(
            HELD_A,
            {"a.pdf"},
            "b.pdf",
            [("rename", c.RENAMED_AT_SOURCE)],
            id="renamed",
        ),
        pytest.param(HELD_A, {"a.pdf"}, "a.pdf", [], id="in step"),
    ],
)
def test_the_actions_of_one_listed_file_follow_the_rules_in_their_order(
    known: KnownFile | None,
    present: set[str],
    name: str,
    expected: list[tuple[str, str]],
) -> None:
    listed = listed_file(A, "a.pdf")

    actions = c._file_actions(1, listed, known, present, name)

    assert [(action.kind, action.reason) for action in actions] == expected
    for action in actions:
        assert (action.record_id, action.file_id) == (1, A)
        if action.kind == model.FETCH:
            assert (action.source, action.target) == (None, f"mirror/1/{name}")
        elif action.kind == model.ARCHIVE:
            assert (action.source, action.target) == ("mirror/1/a.pdf", None)
        else:
            assert (action.source, action.target) == (
                "mirror/1/a.pdf",
                "mirror/1/b.pdf",
            )


def test_a_new_file_is_fetched(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
    )
    assert _compare(store, run_id, mirror) == [_fetch(1, B, "b.pdf", c.NEW_FILE)]


def test_a_file_to_fetch_is_fetched_while_it_is_listed(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    for an_id, name in ((A, "a.pdf"), (B, "b.pdf"), (C, "c.pdf")):
        add_known_file(store, an_id, 1, listed_name=name, status=model.TO_FETCH)
    add_listing(
        store,
        run_id,
        listed_record(
            1, listed_file(A, "a.pdf"), listed_file(C, "c.pdf", is_deleted=True)
        ),
    )
    assert _compare(store, run_id, mirror) == [_fetch(1, A, "a.pdf", c.STILL_TO_FETCH)]


def test_a_file_archived_or_not_held_and_listed_again_is_fetched(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_known_file(store, A, 1, listed_name="a.pdf", status=model.ARCHIVED)
    add_known_file(store, B, 1, listed_name="b.pdf", status=model.NOT_HELD)
    add_known_file(store, C, 1, listed_name="c.pdf", status=model.ARCHIVED)
    add_listing(
        store,
        run_id,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(C, "c.pdf", is_deleted=True),
        ),
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(1, A, "a.pdf", c.LISTED_AGAIN),
        _fetch(1, B, "b.pdf", c.LISTED_AGAIN),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"last_modified_on": "2026-11-30T00:00:00"},
        {"last_modified_on": None},
        {"size": 99},
        {"size": None},
    ],
    ids=["time", "time now null", "size", "size now null"],
)
def test_a_held_file_changed_at_the_source_is_archived_and_fetched(
    store: Store, mirror: Path, change: dict[str, Any]
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(1, listed_file(A, "a.pdf", **change)))
    # The copy held leaves the mirror for the archive before the new one
    # comes to the same place.
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(1, A, "a.pdf", c.CHANGED_AT_SOURCE),
    ]


# The forms of LastModifiedOn in the real listing (the round's measurement of 4
# December): a Z with 7, 6, 5, 4 or 3 fraction digits, +12:00 with 3, 2, 1 or
# 0; and the reviewer's +13:00 and +00:00. Each family is one instant.
_ONE_INSTANT = (
    "2024-06-03T00:41:51.2000000Z",
    "2024-06-03T00:41:51.200000Z",
    "2024-06-03T00:41:51.20000Z",
    "2024-06-03T00:41:51.2000Z",
    "2024-06-03T00:41:51.200Z",
    "2024-06-03T12:41:51.200+12:00",
    "2024-06-03T12:41:51.20+12:00",
    "2024-06-03T12:41:51.2+12:00",
    "2024-06-03T13:41:51.2+13:00",
    "2024-06-03T00:41:51.2+00:00",
)
_ONE_WHOLE_SECOND = (
    "2011-06-01T00:00:00.0000000Z",
    "2011-06-01T00:00:00.000000Z",
    "2011-06-01T00:00:00.00000Z",
    "2011-06-01T00:00:00.0000Z",
    "2011-06-01T00:00:00.000Z",
    "2011-06-01T12:00:00.000+12:00",
    "2011-06-01T12:00:00.00+12:00",
    "2011-06-01T12:00:00.0+12:00",
    "2011-06-01T12:00:00+12:00",
)
_SAME_INSTANT = [
    pair
    for family in (_ONE_INSTANT, _ONE_WHOLE_SECOND)
    for other in family[1:]
    for pair in ((family[0], other), (other, family[0]))
]


@pytest.mark.parametrize(("held", "listed"), _SAME_INSTANT)
def test_a_held_file_whose_time_is_the_same_instant_written_otherwise_is_in_step(
    store: Store, mirror: Path, held: str, listed: str
) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(1, listed_file(A, "a.pdf", last_modified_on=held)),
        mirror=mirror,
    )
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf", last_modified_on=listed)),
    )
    assert _compare(store, run_id, mirror) == []


@pytest.mark.parametrize(
    ("held", "listed"),
    [
        ("2024-06-03T00:41:51.2Z", "2024-06-03T00:41:51.3Z"),
        ("2024-06-03T00:41:51.2000000Z", "2024-06-03T00:41:51.2000001Z"),
        ("2024-06-03T12:41:51.2+12:00", "2024-06-03T12:41:51.2+13:00"),
        ("2024-06-03T00:41:51Z", "2024-06-03T00:41:51.2Z"),
        ("2025-01-02T03:04:05.6", "2025-01-02T03:04:05.60"),
        ("2025-01-02T03:04:05.6", "2025-01-02T03:04:05.6Z"),
        ("not a time", "not a time either"),
        ("2024-06-03T00:41:51.2Z", None),
        (None, "2024-06-03T00:41:51.2Z"),
        ("2024-13-03T00:41:51.2Z", "2024-13-03T00:41:51.20Z"),
    ],
    ids=[
        "a tenth of a second",
        "the seventh digit",
        "another offset",
        "a fraction added",
        "no offset",
        "an offset added",
        "not a time",
        "now null",
        "was null",
        "no date",
    ],
)
def test_a_held_file_whose_time_is_another_instant_or_another_text_is_changed(
    store: Store, mirror: Path, held: str | None, listed: str | None
) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(1, listed_file(A, "a.pdf", last_modified_on=held)),
        mirror=mirror,
    )
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf", last_modified_on=listed)),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(1, A, "a.pdf", c.CHANGED_AT_SOURCE),
    ]


@pytest.mark.parametrize(
    "text", ["not a time", "2025-01-02T03:04:05.6", "2024-13-03T00:41:51.2Z", None]
)
def test_a_held_file_whose_time_is_no_instant_and_the_same_text_is_in_step(
    store: Store, mirror: Path, text: str | None
) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf", last_modified_on=text))
    hold(store, listed, mirror=mirror)
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == []


def test_a_held_file_changed_at_the_source_counts_among_the_files_to_archive(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(1, listed_file(A, "a.pdf", size=99)))
    actions = _compare(store, run_id, mirror)
    assert findings(
        actions,
        Limits(max_archived_files=0),
        bytes_to_fetch=0,
        free_bytes=0,
        listed_of_type={},
    ) == [
        "files to archive: 1, more than the limit of 0 (source.sync.max_archived_files)"
    ]


def test_a_held_file_missing_is_fetched(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"))
    hold(store, listed)
    put(mirror, "1/b.pdf")
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == [
        _fetch(1, A, "a.pdf", c.HELD_FILE_MISSING)
    ]


def test_a_symbolic_link_at_a_held_files_place_is_not_the_file(
    store: Store, mirror: Path, tmp_path: Path
) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf"))
    hold(store, listed)
    elsewhere = put(tmp_path, "elsewhere.pdf")
    (mirror / "1").mkdir()
    (mirror / "1" / "a.pdf").symlink_to(elsewhere)
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == [
        _archive(1, None, "1/a.pdf", c.UNKNOWN_TO_STORE),
        _fetch(1, A, "a.pdf", c.HELD_FILE_MISSING),
    ]
    assert elsewhere.read_bytes() == b"made up"


def test_a_held_file_renamed_at_the_source_is_renamed(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "old?.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(1, listed_file(A, "new.pdf")))
    assert _compare(store, run_id, mirror) == [_rename(1, A, "old.pdf", "new.pdf")]


def test_a_held_file_keeps_its_name_against_a_new_file_listed_first(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "log.pdf")), mirror=mirror)
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(B, "LOG.pdf"), listed_file(A, "log.pdf")),
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(1, B, f"LOG.{B[:8]}.pdf", c.NEW_FILE)
    ]


def test_a_held_file_no_longer_listed_is_archived(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        mirror=mirror,
    )
    add_listing(store, run_id, listed_record(1, listed_file(B, "b.pdf")))
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.NO_LONGER_LISTED)
    ]


def test_a_held_file_flagged_deleted_is_archived(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(
        store, run_id, listed_record(1, listed_file(A, "a.pdf", is_deleted=True))
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.FLAGGED_DELETED)
    ]


def test_a_file_in_the_mirror_unknown_to_the_store_is_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf"))
    hold(store, listed, mirror=mirror)
    put(mirror, "1/stray.pdf")
    put(mirror, "1/half.pdf.part")
    add_known_record(store, 3, status=model.NOT_LISTED)
    put(mirror, "3/z.pdf")
    put(mirror, "77/x.pdf")  # no record known by that id, none listed
    put(mirror, "abc/y.pdf")  # not a record's id at all
    put(mirror, "007/q.pdf")  # not the decimal id of a record
    put(mirror, "0/r.pdf")
    put(mirror, "loose.txt")
    (mirror / "88").mkdir()
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == [
        _archive(NO_RECORD, None, "0/r.pdf", c.UNKNOWN_TO_STORE),
        _archive(NO_RECORD, None, "007/q.pdf", c.UNKNOWN_TO_STORE),
        _archive(NO_RECORD, None, "abc/y.pdf", c.UNKNOWN_TO_STORE),
        _archive(NO_RECORD, None, "loose.txt", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/half.pdf.part", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/stray.pdf", c.UNKNOWN_TO_STORE),
        _archive(3, None, "3/z.pdf", c.UNKNOWN_TO_STORE),
        _archive(77, None, "77/x.pdf", c.UNKNOWN_TO_STORE),
    ]


def test_a_symbolic_link_in_the_mirror_is_not_followed(
    store: Store, mirror: Path, tmp_path: Path
) -> None:
    run_id = begin_run(store)
    outside = tmp_path / "outside"
    put(outside, "inside.pdf")
    (mirror / "9").symlink_to(outside, target_is_directory=True)
    put(mirror, "1/a.pdf")
    (mirror / "1" / "link").symlink_to(outside, target_is_directory=True)
    assert _compare(store, run_id, mirror) == [
        _archive(NO_RECORD, None, "9", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/a.pdf", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/link", c.UNKNOWN_TO_STORE),
    ]


def test_a_held_file_of_a_record_known_as_not_listed_in_its_folder_is_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_known_file(store, A, 3, listed_name="a.pdf")
    put(mirror, "3/a.pdf")
    put(mirror, "3/extra.txt")
    assert _compare(store, run_id, mirror) == [
        _archive(3, A, "3/a.pdf", c.RECORD_NO_LONGER_LISTED),
        _archive(3, None, "3/extra.txt", c.UNKNOWN_TO_STORE),
    ]


def test_a_held_file_of_a_record_known_as_not_listed_not_in_its_folder_is_lost(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_known_file(store, A, 3, listed_name="a.pdf")
    put(mirror, "3/other.pdf")
    assert _compare(store, run_id, mirror) == [
        _archive(3, None, "3/other.pdf", c.UNKNOWN_TO_STORE),
        _mark(3, c.HELD_FILE_LOST, A),
    ]


def test_a_held_file_of_a_record_known_as_not_listed_without_a_folder_is_lost(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_known_file(store, A, 3, listed_name="a.pdf")
    add_known_file(store, B, 3, listed_name="b.pdf", status=model.ARCHIVED)
    assert _compare(store, run_id, mirror) == [_mark(3, c.HELD_FILE_LOST, A)]


def test_the_findings_count_a_held_file_lost_of_a_record_known_as_not_listed(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_known_file(store, A, 3, listed_name="a.pdf")
    actions = _compare(store, run_id, mirror)
    assert findings(
        actions, Limits(), bytes_to_fetch=0, free_bytes=0, listed_of_type={}
    ) == [
        (
            "held files lost without a copy (not in the mirror and no longer wanted):"
            " 1, more than the limit of 0"
        )
    ]


def test_a_held_file_changed_and_renamed_is_fetched_under_its_new_name(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "old.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(1, listed_file(A, "new.pdf", size=99)))
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/old.pdf", c.CHANGED_AT_SOURCE),
        _fetch(1, A, "new.pdf", c.CHANGED_AT_SOURCE),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"name": "new.pdf"},
        {"last_modified_on": "2026-11-30T00:00:00"},
        {"name": "new.pdf", "last_modified_on": "2026-11-30T00:00:00"},
    ],
    ids=["renamed", "changed", "both"],
)
def test_a_held_file_missing_is_fetched_once_under_its_name_now(
    store: Store, mirror: Path, change: dict[str, Any]
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "old.pdf")))
    listed = dataclasses.replace(listed_file(A, "old.pdf"), **change)
    add_listing(store, run_id, listed_record(1, listed))
    name = listed.name
    assert _compare(store, run_id, mirror) == [_fetch(1, A, name, c.HELD_FILE_MISSING)]


def test_a_held_file_lost_and_no_longer_wanted_is_marked(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(1, listed_file(B, "b.pdf"), listed_file(A, "a.pdf")),
    )
    add_listing(
        store, run_id, listed_record(1, listed_file(B, "b.pdf", is_deleted=True))
    )
    assert _compare(store, run_id, mirror) == [
        _mark(1, c.HELD_FILE_LOST, A),
        _mark(1, c.HELD_FILE_LOST, B),
    ]


def test_the_first_live_entry_of_an_id_listed_twice_decides(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_listing(
        store,
        run_id,
        listed_record(
            1,
            listed_file(A, "a.pdf", is_deleted=True),
            listed_file(B, "first.pdf"),
            listed_file(A, "a again.pdf"),
            listed_file(B, "second.pdf"),
            listed_file(C, "c.pdf", is_deleted=True),
            listed_file(C, "c again.pdf", is_deleted=True),
        ),
    )
    # A is live by its second entry; C, flagged deleted in both, is not.
    assert _compare(store, run_id, mirror) == [
        _fetch(1, A, "a again.pdf", c.NEW_FILE),
        _fetch(1, B, "first.pdf", c.NEW_FILE),
        _mark(1, c.NEW_RECORD),
    ]


@pytest.mark.parametrize(
    "entries",
    [
        [("a.pdf", True), ("a.pdf", False)],
        [("a.pdf", False), ("a.pdf", True)],
        [("other.pdf", True), ("a.pdf", False), ("third.pdf", True)],
    ],
    ids=["deleted first", "deleted second", "between two deleted"],
)
def test_a_held_file_listed_live_by_any_entry_is_not_taken_out(
    store: Store, mirror: Path, entries: list[tuple[str, bool]]
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    listed = [listed_file(A, name, is_deleted=gone) for name, gone in entries]
    add_listing(store, run_id, listed_record(1, *listed))
    assert _compare(store, run_id, mirror) == []


def test_a_held_file_flagged_deleted_by_every_entry_is_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(
        store,
        run_id,
        listed_record(
            1,
            listed_file(A, "a.pdf", is_deleted=True),
            listed_file(A, "b.pdf", is_deleted=True),
        ),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.FLAGGED_DELETED)
    ]


def test_a_held_file_takes_the_time_and_size_of_its_first_live_entry(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(
        store,
        run_id,
        listed_record(
            1,
            listed_file(A, "a.pdf", is_deleted=True, size=1, last_modified_on="x"),
            listed_file(A, "a.pdf"),
            listed_file(A, "a.pdf", size=2, last_modified_on="y"),
        ),
    )
    assert _compare(store, run_id, mirror) == []


@pytest.mark.parametrize("count", [2, 3, 6])
def test_an_id_listed_live_under_several_names_keeps_the_name_it_is_held_under(
    store: Store, mirror: Path, count: int
) -> None:
    # The form of the 56 file ids of the real listing listed under two names
    # or more, every entry live, in the order the server gave twice.
    names = [f"name {k}.pdf" for k in range(count)]
    listed = listed_record(
        1, listed_file(B, "b.pdf"), *(listed_file(A, name) for name in names)
    )
    hold(store, listed, mirror=mirror)
    assert sorted(path.name for path in (mirror / "1").iterdir()) == [
        "b.pdf",
        "name 0.pdf",
    ]
    run_id = begin_run(store)
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == []


def test_an_unknown_file_at_a_fetch_target_is_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    put(mirror, "1/a.pdf")
    add_listing(store, run_id, listed_record(1, listed_file(A, "a.pdf")))
    assert _compare(store, run_id, mirror) == [
        _archive(1, None, "1/a.pdf", c.UNKNOWN_TO_STORE),
        _fetch(1, A, "a.pdf", c.NEW_FILE),
        _mark(1, c.NEW_RECORD),
    ]


def test_a_file_id_listed_by_two_records_held_by_neither_is_fetched_for_each(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1), listed_record(2), mirror=mirror)
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf")),
        listed_record(2, listed_file(A, "other?.pdf")),
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(1, A, "a.pdf", c.NEW_FILE),
        _fetch(2, A, "other.pdf", c.NEW_FILE),
    ]


def test_a_file_id_listed_by_two_records_held_by_both_gives_nothing_to_do(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    first = listed_record(1, listed_file(A, "a.pdf"))
    second = listed_record(2, listed_file(A, "other?.pdf"))
    hold(store, first, second, mirror=mirror)
    add_listing(store, run_id, first, second)
    assert _compare(store, run_id, mirror) == []


def test_a_file_id_listed_by_two_records_held_by_one_is_fetched_for_the_other(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    first = listed_record(1, listed_file(A, "a.pdf"))
    hold(store, first, listed_record(2), mirror=mirror)
    add_listing(store, run_id, first, listed_record(2, listed_file(A, "a.pdf")))
    assert _compare(store, run_id, mirror) == [_fetch(2, A, "a.pdf", c.NEW_FILE)]


def test_a_file_id_that_leaves_one_records_list_is_archived_there_alone(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    second = listed_record(2, listed_file(A, "a.pdf"))
    hold(store, listed_record(1, listed_file(A, "a.pdf")), second, mirror=mirror)
    add_listing(store, run_id, listed_record(1), second)
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.NO_LONGER_LISTED)
    ]


def test_a_file_id_known_under_another_record_is_a_new_file_of_the_one_listing_it(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(store, listed_record(1, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(
        store, run_id, listed_record(1), listed_record(2, listed_file(A, "a.pdf"))
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.NO_LONGER_LISTED),
        _fetch(2, A, "a.pdf", c.NEW_FILE),
        _mark(2, c.NEW_RECORD),
    ]


def test_the_copies_of_a_file_id_under_two_records_are_compared_apart(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        listed_record(2, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        mirror=mirror,
    )
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf", size=99), listed_file(B, "b.pdf")),
        listed_record(
            2,
            listed_file(A, "renamed.pdf"),
            listed_file(B, "b.pdf", is_deleted=True),
        ),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.CHANGED_AT_SOURCE),
        _fetch(1, A, "a.pdf", c.CHANGED_AT_SOURCE),
        _archive(2, B, "2/b.pdf", c.FLAGGED_DELETED),
        _rename(2, A, "a.pdf", "renamed.pdf"),
    ]


def test_a_folder_inside_a_records_folder_stops_the_run(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    (mirror / "1" / "sub").mkdir(parents=True)
    with pytest.raises(SyncStop, match="mirror/1/sub"):
        _compare(store, run_id, mirror)


@pytest.mark.parametrize("name", ["a\tb.pdf", "a\nb.pdf", "a\rb.pdf", "a b"])
def test_a_name_in_the_mirror_that_a_plan_cannot_hold_stops_the_run(
    store: Store, mirror: Path, name: str
) -> None:
    run_id = begin_run(store)
    put(mirror, f"1/{name}")
    with pytest.raises(SyncStop, match="mirror/1/"):
        _compare(store, run_id, mirror)


def test_a_name_in_the_mirror_that_is_not_utf_8_stops_the_run(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    (mirror / "1").mkdir()
    with open(os.path.join(os.fsencode(mirror / "1"), b"\xffa.pdf"), "wb"):
        pass
    with pytest.raises(SyncStop, match="UTF-8"):
        _compare(store, run_id, mirror)


def test_a_mirror_that_is_not_a_folder_stops_the_run(
    store: Store, tmp_path: Path
) -> None:
    run_id = begin_run(store)
    with pytest.raises(SyncStop, match="not a folder"):
        _compare(store, run_id, tmp_path / "no mirror")


def test_a_held_file_out_of_its_place_stops_the_run(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_known_file(store, A, 1, listed_name="a.pdf", place="mirror/2/a.pdf")
    with pytest.raises(SyncStop, match=f"{A}.*mirror/2/a.pdf"):
        _compare(store, run_id, mirror)
    store.connection_for_tests.execute(
        "UPDATE file SET stored_name = NULL, place = NULL"
    )
    with pytest.raises(SyncStop, match=A):
        _compare(store, run_id, mirror)


def test_two_held_files_at_one_place_stop_the_run(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_known_file(store, A, 1, listed_name="a.pdf")
    add_known_file(store, B, 1, listed_name="b.pdf", stored_name="a.pdf")
    with pytest.raises(SyncStop, match=f"{A} and {B} are both held at mirror/1/a.pdf"):
        _compare(store, run_id, mirror)


def test_an_unstorable_listed_name_is_fetched_under_its_id(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_listing(
        store, run_id, listed_record(12, listed_file(A, "???"), listed_file(B, "b.pdf"))
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(12, A, A, c.NEW_FILE),
        _fetch(12, B, "b.pdf", c.NEW_FILE),
        _mark(12, c.NEW_RECORD),
    ]


def test_a_name_that_cannot_be_given_even_by_its_id_names_its_record(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_listing(store, run_id, listed_record(12, listed_file("????????", "§§")))
    with pytest.raises(UnstorableName, match="record 12"):
        _compare(store, run_id, mirror)


def test_the_order_of_the_actions(store: Store, mirror: Path) -> None:
    run_id = begin_run(store)
    hold(
        store,
        listed_record(
            2,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(C, "c.pdf"),
        ),
        mirror=mirror,
    )
    put(mirror, "2/0 stray.pdf")
    put(mirror, "10/x.pdf")
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(file_id(1), "z.pdf")),
        listed_record(
            2,
            listed_file(file_id(2), "d.pdf"),
            listed_file(A, "renamed.pdf"),
            listed_file(B, "b.pdf", last_modified_on="2026-11-30T00:00:00"),
            Remarks="changed",
        ),
    )
    actions = _compare(store, run_id, mirror)
    assert actions == [
        _fetch(1, file_id(1), "z.pdf", c.NEW_FILE),
        _mark(1, c.NEW_RECORD),
        _archive(2, None, "2/0 stray.pdf", c.UNKNOWN_TO_STORE),
        _archive(2, B, "2/b.pdf", c.CHANGED_AT_SOURCE),
        _archive(2, C, "2/c.pdf", c.NO_LONGER_LISTED),
        _rename(2, A, "a.pdf", "renamed.pdf"),
        _fetch(2, B, "b.pdf", c.CHANGED_AT_SOURCE),
        _fetch(2, file_id(2), "d.pdf", c.NEW_FILE),
        _mark(2, c.RECORD_FIELDS_CHANGED),
        _archive(10, None, "10/x.pdf", c.UNKNOWN_TO_STORE),
    ]


# A copy that stands: a file marked to fetch whose copy is still at its place.


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({}, "a.pdf"),
        ({"last_modified_on": "2026-11-30T00:00:00"}, "a.pdf"),
        ({"size": 99}, "a.pdf"),
        ({"name": "A.pdf"}, "a.pdf"),
        ({"name": "new.pdf"}, "new.pdf"),
        ({"name": "new.pdf", "size": 99}, "new.pdf"),
    ],
    ids=["as it was", "time", "size", "its name but for case", "renamed", "both"],
)
def test_a_copy_that_stands_is_archived_and_its_file_fetched(
    store: Store, mirror: Path, change: dict[str, Any], name: str
) -> None:
    run_id = begin_run(store)
    held = listed_file(B, "b.pdf")
    _stand(store, mirror, listed_record(1, listed_file(A, "a.pdf"), held), A)
    listed = dataclasses.replace(listed_file(A, "a.pdf"), **change)
    add_listing(store, run_id, listed_record(1, listed, held))
    # The copy that stands leaves the mirror for the archive, under its id,
    # before the file the source serves comes to the name it is to have.
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(1, A, name, c.DIFFERS_FROM_SOURCE),
    ]


def test_a_copy_that_stands_keeps_its_name_against_a_new_file_listed_first(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    _stand(store, mirror, listed_record(1, listed_file(A, "log.pdf")), A)
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(B, "LOG.pdf"), listed_file(A, "log.pdf")),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/log.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(1, B, f"LOG.{B[:8]}.pdf", c.NEW_FILE),
        _fetch(1, A, "log.pdf", c.DIFFERS_FROM_SOURCE),
    ]


def test_a_copy_that_stands_and_a_held_file_that_swap_names(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    _stand(
        store,
        mirror,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        A,
    )
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "b.pdf"), listed_file(B, "a.pdf")),
    )
    # Archives first, then renames, then fetches: each name is free when a
    # file comes to it.
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.DIFFERS_FROM_SOURCE),
        _rename(1, B, "b.pdf", "a.pdf"),
        _fetch(1, A, "b.pdf", c.DIFFERS_FROM_SOURCE),
    ]


def test_a_file_to_fetch_whose_place_holds_no_regular_file_is_still_to_fetch(
    store: Store, mirror: Path, tmp_path: Path
) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"))
    _stand(store, mirror, listed, A, B)
    (mirror / "1" / "a.pdf").unlink()
    (mirror / "1" / "b.pdf").unlink()
    elsewhere = put(tmp_path, "elsewhere.pdf")
    (mirror / "1" / "b.pdf").symlink_to(elsewhere)
    add_listing(store, run_id, listed)
    assert _compare(store, run_id, mirror) == [
        _archive(1, None, "1/b.pdf", c.UNKNOWN_TO_STORE),
        _fetch(1, A, "a.pdf", c.STILL_TO_FETCH),
        _fetch(1, B, "b.pdf", c.STILL_TO_FETCH),
    ]
    assert elsewhere.read_bytes() == b"made up"


def test_a_file_to_fetch_whose_copy_is_gone_is_named_like_any_other(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    _stand(store, mirror, listed_record(1, listed_file(A, "log.pdf")), A)
    (mirror / "1" / "log.pdf").unlink()
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(B, "LOG.pdf"), listed_file(A, "log.pdf")),
    )
    assert _compare(store, run_id, mirror) == [
        _fetch(1, B, "LOG.pdf", c.NEW_FILE),
        _fetch(1, A, f"log.{A[:8]}.pdf", c.STILL_TO_FETCH),
    ]


def test_a_file_to_fetch_without_a_place_is_still_to_fetch_whatever_the_folder_holds(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_known_file(store, A, 1, listed_name="a.pdf", status=model.TO_FETCH)
    add_known_file(
        store, B, 1, listed_name="b.pdf", status=model.TO_FETCH, stored_name="b.pdf"
    )
    put(mirror, "1/a.pdf")
    put(mirror, "1/b.pdf")
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, None, "1/a.pdf", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/b.pdf", c.UNKNOWN_TO_STORE),
        _fetch(1, A, "a.pdf", c.STILL_TO_FETCH),
        _fetch(1, B, "b.pdf", c.STILL_TO_FETCH),
    ]


def test_a_copy_that_stands_no_longer_wanted_is_archived_with_its_id(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    files = [listed_file(an_id, f"{an_id[7]}.pdf") for an_id in (A, B, C)]
    _stand(store, mirror, listed_record(1, *files), A, B, C)
    (mirror / "1" / "c.pdf").unlink()  # C's copy is gone: it is never lost
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(B, "b.pdf", is_deleted=True)),
    )
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.NO_LONGER_LISTED),
        _archive(1, B, "1/b.pdf", c.FLAGGED_DELETED),
    ]


def test_a_file_to_fetch_whose_copy_is_gone_and_flagged_deleted_gives_nothing(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    _stand(store, mirror, listed_record(1, listed_file(A, "a.pdf")), A)
    (mirror / "1" / "a.pdf").unlink()
    add_listing(
        store, run_id, listed_record(1, listed_file(A, "a.pdf", is_deleted=True))
    )
    assert _compare(store, run_id, mirror) == []


def test_a_copy_that_stands_of_a_record_listed_again_is_archived_and_fetched(
    store: Store, mirror: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    two = listed_record(2, listed_file(A, "a.pdf"))
    three = listed_record(3, listed_file(A, "a.pdf"))
    _stand(store, mirror, two, A)
    _stand(store, mirror, three, A)
    store.connection_for_tests.execute(
        "UPDATE record SET first_missed_run = ? WHERE record_id = 2", (missed_in,)
    )
    store.connection_for_tests.execute(
        "UPDATE record SET status = ? WHERE record_id = 3", (model.NOT_LISTED,)
    )
    add_listing(store, run_id, two, three)
    assert _compare(store, run_id, mirror) == [
        _archive(2, A, "2/a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(2, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
        _mark(2, c.RECORD_LISTED_AGAIN),
        _archive(3, A, "3/a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(3, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
        _mark(3, c.RECORD_LISTED_AGAIN),
    ]


def test_the_copies_of_a_file_id_under_two_records_stand_apart(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    first = listed_record(1, listed_file(A, "a.pdf"))
    second = listed_record(2, listed_file(A, "a.pdf"))
    _stand(store, mirror, first, A)
    hold(store, second, mirror=mirror)
    add_listing(store, run_id, first, second)
    assert _compare(store, run_id, mirror) == [
        _archive(1, A, "1/a.pdf", c.DIFFERS_FROM_SOURCE),
        _fetch(1, A, "a.pdf", c.DIFFERS_FROM_SOURCE),
    ]


def test_a_copy_that_stands_stays_while_its_record_is_first_missed(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    listed = listed_record(5, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"))
    _stand(store, mirror, listed, A, B)
    (mirror / "5" / "b.pdf").unlink()  # B's copy is gone: nothing either
    put(mirror, "5/extra.txt")
    store.note_miss(run_id, 5, answered=False)
    assert _compare(store, run_id, mirror) == [
        _archive(5, None, "5/extra.txt", c.UNKNOWN_TO_STORE),
        _mark(5, c.RECORD_FIRST_MISSED),
    ]


def test_a_copy_that_stands_leaves_with_its_record_no_longer_listed(
    store: Store, mirror: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    listed = listed_record(5, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"))
    _stand(store, mirror, listed, A, B)
    (mirror / "5" / "b.pdf").unlink()  # B's copy is gone: it is never lost
    store.connection_for_tests.execute(
        "UPDATE record SET first_missed_run = ? WHERE record_id = 5", (missed_in,)
    )
    store.note_miss(run_id, 5, answered=False)
    assert _compare(store, run_id, mirror) == [
        _archive(5, A, "5/a.pdf", c.RECORD_NO_LONGER_LISTED),
        _mark(5, c.RECORD_NO_LONGER_LISTED),
    ]


def test_a_copy_that_stands_leaves_with_its_record_out_of_the_types(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    listed = listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"))
    _stand(store, mirror, listed, A, B)
    (mirror / "1" / "b.pdf").unlink()  # B's copy is gone: it is never lost
    add_listing(store, run_id, listed_record(1, record_type="BH"))
    assert _compare(store, run_id, mirror, types=("CPT",)) == [
        _archive(1, A, "1/a.pdf", c.RECORD_LEFT_TYPES),
        _mark(1, c.RECORD_FIELDS_CHANGED),
    ]


def test_a_copy_that_stands_of_a_record_known_as_not_listed_is_archived(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 3, status=model.NOT_LISTED)
    add_known_file(store, A, 3, listed_name="a.pdf")
    add_known_file(store, B, 3, listed_name="b.pdf")
    store.mark_to_fetch(3, A)
    store.mark_to_fetch(3, B)
    put(mirror, "3/a.pdf")  # B's copy is gone: it is never lost
    put(mirror, "3/extra.txt")
    assert _compare(store, run_id, mirror) == [
        _archive(3, A, "3/a.pdf", c.RECORD_NO_LONGER_LISTED),
        _archive(3, None, "3/extra.txt", c.UNKNOWN_TO_STORE),
    ]


@pytest.mark.parametrize("there", [True, False], ids=["a file there", "none there"])
def test_a_file_to_fetch_with_a_place_out_of_its_record_stops_the_run(
    store: Store, mirror: Path, there: bool
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    add_known_file(
        store,
        A,
        1,
        listed_name="a.pdf",
        status=model.TO_FETCH,
        stored_name="a.pdf",
        place="mirror/2/a.pdf",
    )
    if there:
        put(mirror, "2/a.pdf")
    add_listing(store, run_id, listed_record(1, listed_file(A, "a.pdf")))
    with pytest.raises(SyncStop, match=f"{A}.*mirror/2/a.pdf"):
        _compare(store, run_id, mirror)
    store.connection_for_tests.execute("UPDATE file SET place = 'mirror/1/b.pdf'")
    if there:
        put(mirror, "1/b.pdf")
    with pytest.raises(SyncStop, match=f"{A}.*mirror/1/b.pdf"):
        _compare(store, run_id, mirror)
    store.connection_for_tests.execute(
        "UPDATE file SET stored_name = NULL, place = 'mirror/1/a.pdf'"
    )
    if there:
        put(mirror, "1/a.pdf")
    with pytest.raises(SyncStop, match=f"{A}.*mirror/1/a.pdf"):
        _compare(store, run_id, mirror)


@pytest.mark.parametrize(
    "statuses",
    [
        (model.HELD, model.TO_FETCH),
        (model.TO_FETCH, model.HELD),
        (model.TO_FETCH, model.TO_FETCH),
    ],
    ids=["held, to fetch", "to fetch, held", "both to fetch"],
)
@pytest.mark.parametrize("there", [True, False], ids=["a file there", "none there"])
def test_two_files_with_a_copy_at_one_place_stop_the_run(
    store: Store, mirror: Path, statuses: tuple[str, str], there: bool
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 1)
    for an_id, name, status in zip((A, B), ("a.pdf", "b.pdf"), statuses, strict=True):
        add_known_file(
            store,
            an_id,
            1,
            listed_name=name,
            status=status,
            stored_name="a.pdf",
            place="mirror/1/a.pdf",
        )
    if there:
        put(mirror, "1/a.pdf")
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
    )
    with pytest.raises(SyncStop, match=f"{A}.*{B}.*mirror/1/a.pdf"):
        _compare(store, run_id, mirror)


# A record that answers and is not listed.


def test_a_record_that_answers_unlisted_is_kept_as_known(
    store: Store, mirror: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    five = listed_record(
        5, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"), listed_file(C, "c.pdf")
    )
    _stand(store, mirror, five, C)
    (mirror / "5" / "b.pdf").unlink()  # held, not in the folder: no action
    put(mirror, "5/extra.txt")
    hold(store, listed_record(6, listed_file(A, "a.pdf")), mirror=mirror)
    store.connection_for_tests.execute(
        "UPDATE record SET first_missed_run = ? WHERE record_id = 6", (missed_in,)
    )
    hold(store, listed_record(7, listed_file(A, "a.pdf")), mirror=mirror)
    add_listing(store, run_id, listed_record(8))
    store.note_miss(run_id, 5, answered=True)
    store.note_miss(run_id, 6, answered=True)
    store.note_miss(run_id, 7, answered=False)
    assert compare(store, run_id, TYPES, mirror) == [
        _archive(5, None, "5/extra.txt", c.UNKNOWN_TO_STORE),
        _mark(7, c.RECORD_FIRST_MISSED),
        _mark(8, c.NEW_RECORD),
    ]


def test_a_record_known_unlisted_and_not_asked_for_stops_the_comparison(
    store: Store, mirror: Path
) -> None:
    run_id = begin_run(store)
    add_known_record(store, 5)
    with pytest.raises(SyncStop, match="record 5"):
        compare(store, run_id, TYPES, mirror)


# The comparison changes nothing.


def _tables(store: Store) -> dict[str, list[tuple[Any, ...]]]:
    connection = store.connection_for_tests
    names = [
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
    ]
    return {
        name: sorted(connection.execute(f"SELECT * FROM {name}"), key=repr)
        for name in names
    }


def _folder(mirror: Path) -> dict[str, tuple[int, int, int, int, int, bytes]]:
    state = {}
    for top, folders, files in os.walk(mirror):
        for name in [*folders, *files]:
            path = Path(top) / name
            stat = path.lstat()
            content = path.read_bytes() if path.is_file() else b""
            state[str(path.relative_to(mirror))] = (
                stat.st_ino,
                stat.st_mode,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
                content,
            )
    return state


def test_the_comparison_changes_neither_the_store_nor_the_folder(
    store: Store, mirror: Path, tmp_path: Path
) -> None:
    missed_in = ended_run(store)
    run_id = begin_run(store)
    one = listed_record(
        1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf"), listed_file(C, "c.pdf")
    )
    _stand(store, mirror, one, A, B, C)
    (mirror / "1" / "c.pdf").unlink()
    (mirror / "1" / "c.pdf").symlink_to(put(tmp_path, "elsewhere.pdf"))
    put(mirror, "1/stray.pdf")
    _stand(store, mirror, listed_record(2, listed_file(A, "a.pdf")), A)
    _stand(store, mirror, listed_record(3, listed_file(A, "a.pdf")), A)
    store.connection_for_tests.execute(
        "UPDATE record SET first_missed_run = ? WHERE record_id = 3", (missed_in,)
    )
    _stand(store, mirror, listed_record(4, listed_file(A, "a.pdf")), A)
    store.connection_for_tests.execute(
        "UPDATE record SET status = ? WHERE record_id = 4", (model.NOT_LISTED,)
    )
    put(mirror, "loose.txt")
    add_listing(
        store,
        run_id,
        listed_record(1, listed_file(A, "new.pdf"), listed_file(C, "c.pdf")),
    )
    store.note_miss(run_id, 2, answered=True)
    store.note_miss(run_id, 3, answered=False)
    connection = store.connection_for_tests
    tables, folder, changes = _tables(store), _folder(mirror), connection.total_changes
    actions = compare(store, run_id, TYPES, mirror)
    assert actions == [
        _archive(NO_RECORD, None, "loose.txt", c.UNKNOWN_TO_STORE),
        _archive(1, A, "1/a.pdf", c.DIFFERS_FROM_SOURCE),
        _archive(1, B, "1/b.pdf", c.NO_LONGER_LISTED),
        _archive(1, None, "1/c.pdf", c.UNKNOWN_TO_STORE),
        _archive(1, None, "1/stray.pdf", c.UNKNOWN_TO_STORE),
        _fetch(1, C, "c.pdf", c.STILL_TO_FETCH),
        _fetch(1, A, "new.pdf", c.DIFFERS_FROM_SOURCE),
        _archive(3, A, "3/a.pdf", c.RECORD_NO_LONGER_LISTED),
        _mark(3, c.RECORD_NO_LONGER_LISTED),
        _archive(4, A, "4/a.pdf", c.RECORD_NO_LONGER_LISTED),
    ]
    assert _tables(store) == tables
    assert _folder(mirror) == folder
    assert connection.total_changes == changes
