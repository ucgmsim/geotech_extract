import gzip
import os
from collections.abc import Collection, Generator, Mapping, Sequence
from pathlib import Path

import pytest

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.sync import baseline as b
from geotech_extract.sync import compare, model
from geotech_extract.sync.baseline import (
    Matched,
    match,
    read_earlier_catalog,
    read_other_names,
)
from geotech_extract.sync.catalog import write_catalog
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.folder import NO_RECORD, Entry
from geotech_extract.sync.model import Action, KnownFile, KnownRecord, ListedRecord
from geotech_extract.sync.store import Store
from tests.sync.fake_api import file_id
from tests.sync.prepared import (
    LAST_MODIFIED,
    add_known_record,
    add_listing,
    begin_run,
    listed_file,
    listed_record,
)

TYPES = ("CPT", "SCP")
A = file_id(0xA)
B = file_id(0xB)
C = file_id(0xC)
D = file_id(0xD)
OLD = 1_600_000_000_000_000_000
"""A modification time, in nanoseconds since the epoch (2020-09-13T12:26:40Z)."""
NEW = 1_700_000_000_000_000_000
"""A later one (2023-11-14T22:13:20Z)."""
ARCHIVE_REASONS = (
    "second copy of a file id",
    "one file for two file ids",
    "empty copy of a file that is not empty",
    "not listed for its record",
    "record no longer listed",
    "record in no catalog",
)
"""The reasons of an ARCHIVE, in the order of the table's lines."""


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


@pytest.fixture
def held(tmp_path: Path) -> Path:
    folder = tmp_path / "held"
    folder.mkdir()
    return folder


def _put(
    folder: Path, relative: str, content: bytes = b"made up", *, modified: int = OLD
) -> Path:
    path = folder / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, ns=(modified, modified))
    return path


def _match(
    store: Store,
    folder: Path,
    *records: ListedRecord,
    other_names: Mapping[tuple[int, str], Sequence[str]] | None = None,
    earlier: Mapping[int, Mapping[str, object]] | None = None,
    gone: Collection[int] = (),
    types: Sequence[str] = TYPES,
) -> Matched:
    run_id = begin_run(store, types)
    add_listing(store, run_id, *records)
    return match(
        store,
        run_id,
        types,
        folder,
        other_names=other_names or {},
        earlier=earlier or {},
        gone=gone,
    )


def _archive(record_id: int, an_id: str | None, relative: str, reason: str) -> Action:
    return Action(model.ARCHIVE, record_id, an_id, f"mirror/{relative}", None, reason)


def _rename(record_id: int, an_id: str, old: str, new: str) -> Action:
    return Action(
        model.RENAME,
        record_id,
        an_id,
        f"mirror/{record_id}/{old}",
        f"mirror/{record_id}/{new}",
        b.ADOPTED,
    )


def _fetch(record_id: int, an_id: str, name: str) -> Action:
    return Action(
        model.FETCH, record_id, an_id, None, f"mirror/{record_id}/{name}", b.NEVER_HELD
    )


def _files(matched: Matched) -> list[tuple[str, str, str | None]]:
    return [(known.file_id, known.status, known.place) for known in matched.files]


def _files_of_records(matched: Matched) -> list[tuple[int, str, str, str | None]]:
    return [
        (known.record_id, known.file_id, known.status, known.place)
        for known in matched.files
    ]


def _held(record_id: int, an_id: str, name: str) -> tuple[str, str, str]:
    return (an_id, model.HELD, f"mirror/{record_id}/{name}")


def _to_fetch(an_id: str) -> tuple[str, str, None]:
    return (an_id, model.TO_FETCH, None)


def _table(
    *,
    stays: int = 0,
    renamed: int = 0,
    in_place: int = 0,
    fetch: int = 0,
    archived: Mapping[str, int] | None = None,
) -> list[tuple[str, int]]:
    archived = archived or {}
    assert set(archived) <= set(ARCHIVE_REASONS)
    return [
        ("stays under the listed name", stays),
        ("renamed to the listed name", renamed),
        ("renamed in place of an archived copy", in_place),
        *((reason, archived.get(reason, 0)) for reason in ARCHIVE_REASONS),
        ("to fetch", fetch),
    ]


def _entries(folder: Path) -> int:
    count = 0
    for entry in folder.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            count += len(list(entry.iterdir()))
        else:
            count += 1
    return count


def _assert_totals(matched: Matched, folder: Path) -> None:
    to_fetch = sum(known.status == model.TO_FETCH for known in matched.files)
    assert sum(count for _, count in matched.table) == _entries(folder) + to_fetch


def _earlier_row(record_id: int, **changes: str | None) -> dict[str, object]:
    row: dict[str, object] = {}
    for field, value in listed_record(record_id).fields.items():
        row[field] = None if value is None else str(value)
    row.update(changes)
    return row


def test_the_reasons_are_the_briefs_and_one_is_compares() -> None:
    assert b.SECOND_COPY == "second copy of a file id"
    assert b.ONE_FILE_TWO_IDS == "one file for two file ids"
    assert b.EMPTY_COPY == "empty copy of a file that is not empty"
    assert b.NOT_LISTED_FOR_RECORD == "not listed for its record"
    assert b.RECORD_NOT_LISTED == "record no longer listed"
    assert b.RECORD_NOT_LISTED == compare.RECORD_NO_LONGER_LISTED
    assert b.RECORD_IN_NO_CATALOG == "record in no catalog"
    assert b.ADOPTED == "adopted under the listed name"
    assert b.NEVER_HELD == "listed and not held"


def test_a_held_file_and_a_file_to_fetch_are_known_with_every_column(
    store: Store, held: Path
) -> None:
    created = "2011-06-01T12:00:00.123+12:00"
    _put(held, "1/a.pdf", b"12345", modified=NEW + 500_000_000)
    listed = listed_record(
        1,
        listed_file(A, "a.pdf"),
        listed_file(B, "b?.xls", size=None, original_name=None),
        CreatedOn=created,
    )
    matched = _match(store, held, listed)
    assert matched.files == [
        KnownFile(
            file_id=A,
            record_id=1,
            listed_name="a.pdf",
            listed_size=1234,
            last_modified_on=LAST_MODIFIED,
            listed=True,
            stored_name="a.pdf",
            status=model.HELD,
            bytes=5,
            sha256=None,
            etag=None,
            origin=None,
            held_modified_at="2023-11-14T22:13:20Z",
            checked_at=None,
            place="mirror/1/a.pdf",
            original_name="original a.pdf",
            created_on="2024-11-22T01:02:03.45",
            is_deleted=False,
            fetched_at=None,
        ),
        KnownFile(
            file_id=B,
            record_id=1,
            listed_name="b?.xls",
            listed_size=None,
            last_modified_on=LAST_MODIFIED,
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
            original_name=None,
            created_on="2024-11-22T01:02:03.45",
            is_deleted=False,
            fetched_at=None,
        ),
    ]
    assert matched.records == [
        KnownRecord(
            record_id=1,
            type="CPT",
            fields=listed.fields,
            status=model.LISTED,
            first_missed_run=None,
            created_at="2011-06-01T00:00:00Z",
        )
    ]
    assert matched.actions == [_fetch(1, B, "b.xls")]
    assert matched.table == _table(stays=1, fetch=1)
    _assert_totals(matched, held)


def test_a_listed_record_without_an_offset_to_its_created_on_has_no_created_at(
    store: Store, held: Path
) -> None:
    matched = _match(store, held, listed_record(1))
    assert [record.created_at for record in matched.records] == [None]


def test_files_under_their_listed_names_stay_and_nothing_is_done(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf")
    _put(held, "1/b.xls")
    _put(held, "2/c.pdf")
    (held / "3").mkdir()  # an empty folder of a listed record gives nothing
    (held / "4").mkdir()  # nor of a record in no catalog
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b?.xls")),
        listed_record(2, listed_file(C, "c.pdf"), record_type="SCP"),
        listed_record(3),
    )
    assert matched.actions == []
    assert _files(matched) == [
        _held(1, A, "a.pdf"),
        _held(1, B, "b.xls"),
        _held(2, C, "c.pdf"),
    ]
    assert [(r.record_id, r.type, r.status) for r in matched.records] == [
        (1, "CPT", model.LISTED),
        (2, "SCP", model.LISTED),
        (3, "CPT", model.LISTED),
    ]
    assert matched.table == _table(stays=3)
    _assert_totals(matched, held)


def test_a_file_under_another_name_for_its_id_is_adopted_by_a_rename(
    store: Store, held: Path
) -> None:
    _put(held, "1/Old A.pdf")
    _put(held, "1/oldB.xls")
    _put(held, "1/c.pdf")
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.xls"),
            listed_file(C, "c.pdf"),
        ),
        other_names={
            (1, A): ["???", "Old A.pdf"],  # a name that cleans to nothing is ignored
            (1, B): ["old?B.xls"],  # an other name is cleaned
            (1, C): ["c.pdf"],  # an other name equal to the listed one is one name
            (2, D): ["Old A.pdf"],  # another record's names are not this one's
        },
    )
    assert matched.actions == [
        _rename(1, A, "Old A.pdf", "a.pdf"),
        _rename(1, B, "oldB.xls", "b.xls"),
    ]
    assert _files(matched) == [
        _held(1, A, "a.pdf"),
        _held(1, B, "b.xls"),
        _held(1, C, "c.pdf"),
    ]
    assert matched.table == _table(stays=1, renamed=2)
    _assert_totals(matched, held)


def test_a_file_held_nowhere_is_to_fetch_under_the_name_it_will_have(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b?.pdf")),
        listed_record(2, listed_file(C, "c.pdf")),  # no folder at all
    )
    assert matched.actions == [_fetch(1, B, "b.pdf"), _fetch(2, C, "c.pdf")]
    assert _files(matched) == [_held(1, A, "a.pdf"), _to_fetch(B), _to_fetch(C)]
    assert matched.table == _table(stays=1, fetch=2)
    _assert_totals(matched, held)


def test_every_other_entry_of_a_listed_records_folder_is_not_listed_for_it(
    store: Store, held: Path
) -> None:
    _put(held, "1/older report.pdf")
    _put(held, "1/gone.pdf")  # answers only to an id flagged deleted
    _put(held, "1/a.pdf")
    _put(held, "elsewhere.pdf")
    os.symlink(held / "elsewhere.pdf", held / "1" / "b.pdf")  # never a candidate
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(C, "gone.pdf", is_deleted=True),
        ),
    )
    assert matched.actions == [
        _archive(NO_RECORD, None, "elsewhere.pdf", b.RECORD_IN_NO_CATALOG),
        _archive(1, None, "1/b.pdf", b.NOT_LISTED_FOR_RECORD),
        _archive(1, None, "1/gone.pdf", b.NOT_LISTED_FOR_RECORD),
        _archive(1, None, "1/older report.pdf", b.NOT_LISTED_FOR_RECORD),
        _fetch(1, B, "b.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf"), _to_fetch(B)]
    assert matched.table == _table(
        stays=1,
        fetch=1,
        archived={b.NOT_LISTED_FOR_RECORD: 3, b.RECORD_IN_NO_CATALOG: 1},
    )
    _assert_totals(matched, held)


def test_one_file_for_two_file_ids_is_kept_for_neither(
    store: Store, held: Path
) -> None:
    # a.pdf is A's by its listed name and B's by another name
    _put(held, "1/a.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        other_names={(1, B): ["a.pdf"]},
    )
    assert matched.actions == [
        _archive(1, None, "1/a.pdf", b.ONE_FILE_TWO_IDS),
        _fetch(1, A, "a.pdf"),
        _fetch(1, B, "b.pdf"),
    ]
    assert _files(matched) == [_to_fetch(A), _to_fetch(B)]
    assert matched.table == _table(fetch=2, archived={b.ONE_FILE_TWO_IDS: 1})
    _assert_totals(matched, held)


def test_an_id_whose_shared_file_goes_keeps_a_copy_left_to_it_alone(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf", b"shared")
    _put(held, "1/b.pdf", b"B alone")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        other_names={(1, B): ["a.pdf"]},
    )
    assert matched.actions == [
        _archive(1, None, "1/a.pdf", b.ONE_FILE_TWO_IDS),
        _fetch(1, A, "a.pdf"),
    ]
    assert _files(matched) == [_to_fetch(A), _held(1, B, "b.pdf")]
    assert matched.table == _table(stays=1, fetch=1, archived={b.ONE_FILE_TWO_IDS: 1})
    _assert_totals(matched, held)


def test_three_ids_and_two_files_that_pairwise_share_names(
    store: Store, held: Path
) -> None:
    # a.pdf answers to A and B, c.pdf to B and C: all three are fetched
    _put(held, "1/a.pdf")
    _put(held, "1/c.pdf")
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(C, "c.pdf"),
        ),
        other_names={(1, B): ["a.pdf", "c.pdf"]},
    )
    assert matched.actions == [
        _archive(1, None, "1/a.pdf", b.ONE_FILE_TWO_IDS),
        _archive(1, None, "1/c.pdf", b.ONE_FILE_TWO_IDS),
        _fetch(1, A, "a.pdf"),
        _fetch(1, B, "b.pdf"),
        _fetch(1, C, "c.pdf"),
    ]
    assert _files(matched) == [_to_fetch(A), _to_fetch(B), _to_fetch(C)]
    assert matched.table == _table(fetch=3, archived={b.ONE_FILE_TWO_IDS: 2})
    _assert_totals(matched, held)


def test_of_two_copies_of_other_sizes_the_newest_is_kept_in_place_of_the_other(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf", b"crawler's", modified=OLD)
    _put(held, "1/test copy a.pdf", b"the API's copy", modified=NEW)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        other_names={(1, A): ["test copy a.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/a.pdf", b.SECOND_COPY),
        _rename(1, A, "test copy a.pdf", "a.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    (known,) = matched.files
    assert known.bytes == len(b"the API's copy")
    assert known.held_modified_at == "2023-11-14T22:13:20Z"
    assert matched.table == _table(in_place=1, archived={b.SECOND_COPY: 1})
    _assert_totals(matched, held)


def test_of_two_copies_of_one_size_the_newer_is_kept_in_place_of_the_older(
    store: Store, held: Path
) -> None:
    # The crawler's copy under the listed name and a later download under
    # another: one size is not one content, so the later download is kept.
    _put(held, "1/a.pdf", b"same size 1", modified=OLD)
    _put(held, "1/test copy a.pdf", b"same size 2", modified=NEW)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        other_names={(1, A): ["test copy a.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/a.pdf", b.SECOND_COPY),
        _rename(1, A, "test copy a.pdf", "a.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    (known,) = matched.files
    assert known.held_modified_at == "2023-11-14T22:13:20Z"
    assert matched.table == _table(in_place=1, archived={b.SECOND_COPY: 1})
    _assert_totals(matched, held)


def test_of_copies_as_new_as_each_other_the_one_under_the_stored_name_is_kept(
    store: Store, held: Path
) -> None:
    _put(held, "1/b.pdf", b"one size", modified=NEW)
    _put(held, "1/a old.pdf", b"another size", modified=NEW)  # its name sorts first
    _put(held, "1/z.pdf", b"same", modified=OLD)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "b.pdf")),
        other_names={(1, A): ["a old.pdf", "z.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/a old.pdf", b.SECOND_COPY),
        _archive(1, A, "1/z.pdf", b.SECOND_COPY),
    ]
    assert _files(matched) == [_held(1, A, "b.pdf")]
    assert matched.table == _table(stays=1, archived={b.SECOND_COPY: 2})
    _assert_totals(matched, held)


def test_of_copies_as_new_as_each_other_none_under_the_stored_name_by_name(
    store: Store, held: Path
) -> None:
    _put(held, "1/y.pdf", b"one size", modified=NEW)
    _put(held, "1/x.pdf", b"another size", modified=NEW)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        other_names={(1, A): ["y.pdf", "x.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/y.pdf", b.SECOND_COPY),
        _rename(1, A, "x.pdf", "a.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    assert matched.table == _table(renamed=1, archived={b.SECOND_COPY: 1})
    _assert_totals(matched, held)


def test_an_id_listed_under_two_names_with_a_copy_under_each_keeps_one(
    store: Store, held: Path
) -> None:
    # as new as each other: the copy under the stored name (the first entry's)
    _put(held, "1/a.pdf", b"one", modified=OLD)
    _put(held, "1/second name.pdf", b"other", modified=OLD)
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(A, "second name?.pdf"),
        ),
    )
    assert matched.actions == [
        _archive(1, A, "1/second name.pdf", b.SECOND_COPY),
        _fetch(1, B, "b.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf"), _to_fetch(B)]
    assert [known.listed_name for known in matched.files] == ["a.pdf", "b.pdf"]
    assert matched.table == _table(stays=1, fetch=1, archived={b.SECOND_COPY: 1})
    _assert_totals(matched, held)


def test_an_id_listed_twice_whose_newer_copy_is_under_its_second_name(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf", b"one", modified=OLD)
    _put(held, "1/second name.pdf", b"other", modified=NEW)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(A, "second name.pdf")),
    )
    assert matched.actions == [
        _archive(1, A, "1/a.pdf", b.SECOND_COPY),
        _rename(1, A, "second name.pdf", "a.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    assert matched.table == _table(in_place=1, archived={b.SECOND_COPY: 1})
    _assert_totals(matched, held)


def test_an_id_held_only_under_its_second_listed_name_is_kept_and_renamed(
    store: Store, held: Path
) -> None:
    _put(held, "1/second name.pdf")
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(A, "second name?.pdf"),
            listed_file(A, "???"),  # a later name that cleans to nothing: ignored
        ),
    )
    assert matched.actions == [_rename(1, A, "second name.pdf", "a.pdf")]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    assert [known.stored_name for known in matched.files] == ["a.pdf"]
    assert matched.table == _table(renamed=1)
    _assert_totals(matched, held)


def test_of_three_copies_of_one_file_id_one_is_kept(store: Store, held: Path) -> None:
    _put(held, "1/a.pdf", b"crawler's", modified=OLD)
    _put(held, "1/one.pdf", b"first download", modified=NEW + 1)
    _put(held, "1/two.pdf", b"second", modified=NEW)
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        other_names={(1, A): ["two.pdf", "one.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/a.pdf", b.SECOND_COPY),
        _archive(1, A, "1/two.pdf", b.SECOND_COPY),
        _rename(1, A, "one.pdf", "a.pdf"),
    ]
    assert _files(matched) == [_held(1, A, "a.pdf")]
    assert matched.table == _table(in_place=1, archived={b.SECOND_COPY: 2})
    _assert_totals(matched, held)


def test_an_empty_copy_of_a_file_that_is_not_empty_is_set_aside(
    store: Store, held: Path
) -> None:
    # A: the empty copy is the newest, yet the other is kept
    _put(held, "1/a.pdf", b"", modified=NEW)
    _put(held, "1/old a.pdf", b"the report", modified=OLD)
    # B: only an empty copy, so B is fetched
    _put(held, "1/b.pdf", b"")
    # C: listed as empty, so its empty copy is its copy
    _put(held, "1/c.pdf", b"")
    # D: listed without a size, which is unknown: its empty copy is kept
    _put(held, "1/d.pdf", b"")
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf", size=10),
            listed_file(B, "b.pdf", size=1),
            listed_file(C, "c.pdf", size=0),
            listed_file(D, "d.pdf", size=None),
        ),
        other_names={(1, A): ["old a.pdf"]},
    )
    assert matched.actions == [
        _archive(1, A, "1/a.pdf", b.EMPTY_COPY),
        _archive(1, B, "1/b.pdf", b.EMPTY_COPY),
        _rename(1, A, "old a.pdf", "a.pdf"),
        _fetch(1, B, "b.pdf"),
    ]
    assert _files(matched) == [
        _held(1, A, "a.pdf"),
        _to_fetch(B),
        _held(1, C, "c.pdf"),
        _held(1, D, "d.pdf"),
    ]
    assert [known.bytes for known in matched.files] == [10, None, 0, 0]
    assert matched.table == _table(
        stays=2, in_place=1, fetch=1, archived={b.EMPTY_COPY: 2}
    )
    _assert_totals(matched, held)


def test_two_ids_whose_names_clean_alike_held_under_other_names(
    store: Store, held: Path
) -> None:
    _put(held, "1/first old.pdf")
    _put(held, "1/second old.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "log?.pdf"), listed_file(B, "log.pdf")),
        other_names={(1, A): ["first old.pdf"], (1, B): ["second old.pdf"]},
    )
    assert matched.actions == [
        _rename(1, B, "second old.pdf", "log.0000000b.pdf"),
        _rename(1, A, "first old.pdf", "log.pdf"),
    ]
    assert _files(matched) == [
        _held(1, A, "log.pdf"),
        _held(1, B, "log.0000000b.pdf"),
    ]
    assert [known.stored_name for known in matched.files] == [
        "log.pdf",
        "log.0000000b.pdf",
    ]
    assert matched.table == _table(renamed=2)
    _assert_totals(matched, held)


def test_a_file_to_fetch_is_named_after_the_kept_files_have_theirs(
    store: Store, held: Path
) -> None:
    # A and B are one name but for case. Log.pdf is B's (a candidate's name is
    # the cleaned name as it is, case and all) and keeps its name, though A is
    # listed first; A, to fetch, gets its id in its name.
    _put(held, "1/Log.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "log.pdf"), listed_file(B, "Log.pdf")),
    )
    assert matched.actions == [_fetch(1, A, "log.0000000a.pdf")]
    assert _files(matched) == [_to_fetch(A), _held(1, B, "Log.pdf")]
    assert matched.table == _table(stays=1, fetch=1)


def test_a_record_of_the_earlier_catalog_the_listing_lacks_is_known_not_listed(
    store: Store, held: Path
) -> None:
    _put(held, "5/r.pdf")
    _put(held, "6/s.pdf")
    _put(held, "6/t.xls")
    _put(held, "8/a.pdf")
    os.symlink(held / "6" / "s.pdf", held / "6" / "link")
    earlier = {
        5: _earlier_row(5, CreatedOn="2011-06-01T12:00:00.123+12:00"),
        6: _earlier_row(6, State="Withdrawn", Type="BH", Remarks=None),
        7: _earlier_row(7, State="Draft"),  # no folder
        8: _earlier_row(8, Remarks="the earlier catalog's"),  # listed
    }
    listed = listed_record(8, listed_file(A, "a.pdf"))
    matched = _match(store, held, listed, earlier=earlier, gone=[5, 99])
    assert matched.actions == [
        _archive(5, None, "5/r.pdf", b.RECORD_NOT_LISTED),
        _archive(6, None, "6/link", b.RECORD_NOT_LISTED),
        _archive(6, None, "6/s.pdf", b.RECORD_NOT_LISTED),
        _archive(6, None, "6/t.xls", b.RECORD_NOT_LISTED),
    ]
    assert matched.records == [
        KnownRecord(
            5, "CPT", earlier[5], model.NOT_LISTED, None, "2011-06-01T00:00:00Z"
        ),
        KnownRecord(6, "BH", earlier[6], model.NOT_LISTED, None, None),
        KnownRecord(7, "CPT", earlier[7], model.NOT_LISTED, None, None),
        KnownRecord(8, "CPT", listed.fields, model.LISTED, None, None),
    ]
    assert _files(matched) == [_held(8, A, "a.pdf")]
    assert matched.table == _table(stays=1, archived={b.RECORD_NOT_LISTED: 4})
    _assert_totals(matched, held)


def test_a_published_record_of_the_earlier_catalog_not_found_gone_stops(
    store: Store, held: Path
) -> None:
    with pytest.raises(SyncStop, match="record 5"):
        _match(store, held, earlier={5: _earlier_row(5)}, gone=[6])


def test_a_listed_record_of_a_type_not_configured_is_known_and_has_no_files(
    store: Store, held: Path
) -> None:
    (held / "3").mkdir()
    matched = _match(store, held, listed_record(3, record_type="BH"))
    assert matched.actions == []
    assert matched.files == []
    assert [(r.record_id, r.type, r.status) for r in matched.records] == [
        (3, "BH", model.LISTED)
    ]
    assert matched.table == _table()


def test_a_folder_with_an_entry_of_a_record_of_a_type_not_configured_stops(
    store: Store, held: Path
) -> None:
    _put(held, "3/x.pdf")
    with pytest.raises(SyncStop, match=r"record 3.*mirror/3/x\.pdf"):
        _match(store, held, listed_record(3, record_type="BH"))


def test_folders_of_no_record_and_files_directly_in_the_folder_go(
    store: Store, held: Path
) -> None:
    _put(held, "99/a.pdf")
    _put(held, "abc/b.pdf")
    _put(held, "007/c.pdf")
    _put(held, "loose.txt")
    os.symlink(held / "loose.txt", held / "99" / "link")
    os.symlink(held / "99", held / "folder link")  # not followed: an entry
    matched = _match(store, held, listed_record(1))
    assert matched.actions == [
        _archive(NO_RECORD, None, "007/c.pdf", b.RECORD_IN_NO_CATALOG),
        _archive(NO_RECORD, None, "abc/b.pdf", b.RECORD_IN_NO_CATALOG),
        _archive(NO_RECORD, None, "folder link", b.RECORD_IN_NO_CATALOG),
        _archive(NO_RECORD, None, "loose.txt", b.RECORD_IN_NO_CATALOG),
        _archive(99, None, "99/a.pdf", b.RECORD_IN_NO_CATALOG),
        _archive(99, None, "99/link", b.RECORD_IN_NO_CATALOG),
    ]
    assert matched.files == []
    assert matched.table == _table(archived={b.RECORD_IN_NO_CATALOG: 6})
    _assert_totals(matched, held)


def test_a_folder_inside_a_records_folder_stops(store: Store, held: Path) -> None:
    _put(held, "1/inner/a.pdf")
    with pytest.raises(SyncStop, match="folder inside a folder"):
        _match(store, held, listed_record(1, listed_file(A, "a.pdf")))


def test_a_name_with_a_tab_stops(store: Store, held: Path) -> None:
    _put(held, "1/a\tb.pdf")
    with pytest.raises(SyncStop, match="tab or a line break"):
        _match(store, held, listed_record(1, listed_file(A, "a.pdf")))


@pytest.mark.parametrize(
    ("make", "words"),
    [
        (lambda path: None, "went while the folder was read"),
        (lambda path: path.mkdir(parents=True), "no longer a regular file"),
    ],
)
def test_a_candidate_changed_since_the_folder_was_scanned_stops(
    store: Store,
    held: Path,
    monkeypatch: pytest.MonkeyPatch,
    make: object,
    words: str,
) -> None:
    assert callable(make)
    make(held / "1" / "a.pdf")
    seen = ([], {"1": [Entry("a.pdf", regular=True)]})
    monkeypatch.setattr(b, "scan", lambda folder: seen)
    with pytest.raises(SyncStop, match=rf"1/a\.pdf of .* {words}"):
        _match(store, held, listed_record(1, listed_file(A, "a.pdf")))


def test_a_record_of_the_earlier_catalog_without_a_type_stops(
    store: Store, held: Path
) -> None:
    row = _earlier_row(5, State="Withdrawn", Type=None)
    with pytest.raises(SyncStop, match="record 5 of the earlier catalog has no Type"):
        _match(store, held, earlier={5: row})


def test_a_file_id_listed_by_two_records_with_a_copy_in_each_is_kept_for_each(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf")
    _put(held, "2/old other.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        listed_record(2, listed_file(A, "other.pdf")),
        other_names={(2, A): ["old other.pdf"]},
    )
    assert matched.actions == [_rename(2, A, "old other.pdf", "other.pdf")]
    assert _files_of_records(matched) == [
        (1, *_held(1, A, "a.pdf")),
        (2, *_held(2, A, "other.pdf")),
    ]
    assert matched.table == _table(stays=1, renamed=1)
    _assert_totals(matched, held)


def test_a_file_id_listed_by_two_records_with_a_copy_in_one_is_fetched_for_the_other(
    store: Store, held: Path
) -> None:
    _put(held, "2/b.pdf")
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf")),
        listed_record(2, listed_file(A, "b.pdf")),
        other_names={(1, A): ["b.pdf"]},  # a name of record 1's copy, not 2's
    )
    assert matched.actions == [_fetch(1, A, "a.pdf")]
    assert _files_of_records(matched) == [
        (1, *_to_fetch(A)),
        (2, *_held(2, A, "b.pdf")),
    ]
    assert matched.table == _table(stays=1, fetch=1)
    _assert_totals(matched, held)


def test_a_listed_name_that_cannot_be_stored_names_the_record(
    store: Store, held: Path
) -> None:
    with pytest.raises(UnstorableName, match=f"record 1: file {A}"):
        _match(store, held, listed_record(1, listed_file(A, "???")))


def test_the_folder_is_only_read(store: Store, held: Path) -> None:
    _put(held, "1/a.pdf", b"", modified=NEW)
    _put(held, "1/old a.pdf", modified=OLD)
    _put(held, "1/one.pdf")
    _put(held, "9/x.pdf")
    _put(held, "loose.txt")

    def snapshot() -> list[tuple[str, bytes, int]]:
        return sorted(
            (str(path.relative_to(held)), path.read_bytes(), path.stat().st_mtime_ns)
            for path in held.rglob("*")
            if path.is_file()
        )

    before = snapshot()
    matched = _match(
        store,
        held,
        listed_record(1, listed_file(A, "a.pdf"), listed_file(B, "b.pdf")),
        other_names={(1, A): ["old a.pdf"], (1, B): ["one.pdf"]},
    )
    assert matched.actions  # there was something to do, and nothing was done
    assert snapshot() == before


def test_a_folder_with_every_outcome_gives_a_table_that_adds_up(
    store: Store, held: Path
) -> None:
    _put(held, "1/a.pdf")  # stays
    _put(held, "1/old b.pdf")  # renamed
    _put(held, "1/c.pdf", b"crawler's", modified=OLD)  # second copy
    _put(held, "1/new c.pdf", b"the API's copy", modified=NEW)  # renamed in place
    _put(held, "1/d.pdf", b"")  # empty copy
    _put(held, "1/e.pdf")  # one file for two ids (E and F)
    _put(held, "1/report v1.pdf")  # not listed for its record
    _put(held, "4/x.pdf")  # record no longer listed
    _put(held, "77/y.pdf")  # record in no catalog
    _put(held, "loose.txt")  # directly in the folder
    e_id, f_id = file_id(0xE), file_id(0xF)
    matched = _match(
        store,
        held,
        listed_record(
            1,
            listed_file(A, "a.pdf"),
            listed_file(B, "b.pdf"),
            listed_file(C, "c.pdf"),
            listed_file(D, "d.pdf"),
            listed_file(e_id, "e.pdf"),
            listed_file(f_id, "f.pdf"),
        ),
        listed_record(2, listed_file(file_id(0x10), "g.pdf")),
        other_names={
            (1, B): ["old b.pdf"],
            (1, C): ["new c.pdf"],
            (1, f_id): ["e.pdf"],
        },
        earlier={4: _earlier_row(4, State="Withdrawn")},
    )
    assert matched.table == _table(
        stays=1,
        renamed=1,
        in_place=1,
        fetch=4,
        archived={
            b.SECOND_COPY: 1,
            b.ONE_FILE_TWO_IDS: 1,
            b.EMPTY_COPY: 1,
            b.NOT_LISTED_FOR_RECORD: 1,
            b.RECORD_NOT_LISTED: 1,
            b.RECORD_IN_NO_CATALOG: 2,
        },
    )
    _assert_totals(matched, held)
    key = [
        (action.record_id, model.ACTION_KINDS.index(action.kind))
        for action in matched.actions
    ]
    assert key == sorted(key)


def _write_other_names(path: Path, lines: Sequence[str]) -> Path:
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def test_other_names_are_read_by_record_and_file_id(tmp_path: Path) -> None:
    names = {
        (1, A): ["a b.pdf", 'c, "d".pdf'],
        (12, B): ["x.pdf"],
        (12, C): ["ü.pdf"],
    }
    lines = ["record\tfile_id\tname"]
    for (record_id, an_id), given in names.items():
        lines.extend(f"{record_id}\t{an_id}\t{name}" for name in given)
    lines.append(f"1\t{A}\ta b.pdf")  # a line twice is fine
    path = _write_other_names(tmp_path / "other_names.tsv", lines)
    assert read_other_names(path) == names


@pytest.mark.parametrize(
    ("lines", "line"),
    [
        ([], 1),
        ([f"1\t{A}\ta.pdf"], 1),
        (["record\tfile\tname"], 1),
        (["record\tfile_id\tname", f"1\t{A}"], 2),
        (["record\tfile_id\tname", f"1\t{A}\ta.pdf", f"2\t{B}\tb.pdf\tc"], 3),
        (["record\tfile_id\tname", f"x\t{A}\ta.pdf"], 2),
        (["record\tfile_id\tname", f"1.0\t{A}\ta.pdf"], 2),
        (["record\tfile_id\tname", f"-1\t{A}\ta.pdf"], 2),
        (["record\tfile_id\tname", ""], 2),
    ],
)
def test_other_names_not_as_written_stop_at_the_line(
    tmp_path: Path, lines: Sequence[str], line: int
) -> None:
    path = _write_other_names(tmp_path / "other_names.tsv", lines)
    with pytest.raises(SyncStop, match=rf"line {line}\b"):
        read_other_names(path)


def test_an_earlier_catalog_is_read_back_as_write_catalog_wrote_it(
    store: Store, tmp_path: Path
) -> None:
    fields = {
        **listed_record(7).fields,
        "Remarks": None,
        "HasReportedIssues": True,
        "FinalDepth": 12.5,
        "LocationDescription": 'a, "b"\nc',
    }
    add_known_record(store, 7, fields=fields)
    add_known_record(store, 3, status=model.NOT_LISTED)
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    earlier = read_earlier_catalog(path)
    assert list(earlier) == [3, 7]
    row = earlier[7]
    assert list(row) == list(CATALOG_FIELDS)
    assert row["Id"] == "7"
    assert row["State"] == "Published"
    assert row["Remarks"] is None
    assert row["GroundLevel"] is None
    assert row["HasReportedIssues"] == "True"
    assert row["HasGroundImprovementConducted"] == "False"
    assert row["FinalDepth"] == "12.5"
    assert row["EpsgCode"] == "2193"
    assert row["ProjectId"] == "7"
    assert row["LocationDescription"] == 'a, "b"\nc'
    assert row["CreatedOn"] == "2020-01-03T04:05:06.789"
    assert all(value is None or isinstance(value, str) for value in row.values())
    assert earlier[3]["State"] == "no_longer_in_nzgd"


def test_a_record_from_the_earlier_catalog_keeps_its_values_as_texts(
    store: Store, tmp_path: Path, held: Path
) -> None:
    with Store(tmp_path / "old.sqlite") as old:
        add_known_record(old, 4, fields={**listed_record(4).fields, "Remarks": None})
        write_catalog(old, tmp_path / "catalog.csv.gz")
    earlier = read_earlier_catalog(tmp_path / "catalog.csv.gz")
    matched = _match(store, held, earlier=earlier, gone=[4])
    (known,) = matched.records
    assert known.status == model.NOT_LISTED
    assert known.fields == earlier[4]
    assert known.fields["EpsgCode"] == "2193"
    assert known.fields["Remarks"] is None


def _write_catalog_text(path: Path, rows: Sequence[Sequence[str]]) -> Path:
    with gzip.open(path, "wt", encoding="utf-8", newline="") as file:
        file.writelines(",".join(row) + "\n" for row in rows)
    return path


@pytest.mark.parametrize(
    ("rows", "words"),
    [
        ([], "line 1"),
        ([["Id", "State"]], "line 1"),
        ([[*CATALOG_FIELDS, "Extra"]], "line 1"),
        ([list(CATALOG_FIELDS), ["1"] * 25], "line 2"),
        ([list(CATALOG_FIELDS), ["1"] * 26, ["x"] * 26], "line 3"),
        ([list(CATALOG_FIELDS), ["0"] * 26], "line 2"),
        ([list(CATALOG_FIELDS), ["1"] * 26, ["1"] * 26], "line 3"),
    ],
)
def test_an_earlier_catalog_not_as_write_catalog_writes_it_stops(
    tmp_path: Path, rows: Sequence[Sequence[str]], words: str
) -> None:
    path = _write_catalog_text(tmp_path / "catalog.csv.gz", rows)
    with pytest.raises(SyncStop, match=rf"{words}\b"):
        read_earlier_catalog(path)
