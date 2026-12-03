"""Stores prepared for the sync's tests: a listing, and known records and files.

These helpers write rows of the tables ``record`` and ``file`` with plain SQL
through ``connection_for_tests``, setting only the columns a test needs (or,
every column, by the store's own statements: :func:`put_records` and
:func:`put_files`), and a run's listing through ``add_listed_page``.

- :func:`listed_file` and :func:`listed_record` make a file and a record as
  a listing gives them; a record's fields are the 26 of the catalog, as
  :func:`tests.sync.fake_api.record` makes them and
  :func:`~geotech_extract.sync.listing.parse_record` reads them.
- :func:`begin_run` begins a run of kind ``run``; :func:`ended_run` begins
  and ends one, for a record's ``first_missed_run`` to point at.
- :func:`add_listing` adds records to a run's listing, as one page.
- :func:`add_known_record` and :func:`add_known_file` write one row of
  ``record`` or ``file``; a held file's stored name and place default to
  its listed name in its record's folder.
- :func:`hold` writes records and their files as known and held, as a run
  that fetched them would leave them, and, given the mirror, writes each
  file there under its stored name.
- :func:`put` writes a file into the mirror at a path relative to it.
- :func:`put_records` and :func:`put_files` write known records and files,
  every column, by the statements the store puts rows to (``_PUT_RECORD``,
  ``_PUT_FILE``): they were ``Store.put_records`` and ``Store.put_files``,
  which only the adoption of ``gex sync baseline`` called.
"""

import dataclasses
import json
from collections.abc import Iterable, Sequence
from pathlib import Path

from geotech_extract.sync import model
from geotech_extract.sync.listing import parse_record
from geotech_extract.sync.model import KnownFile, KnownRecord, ListedFile, ListedRecord
from geotech_extract.sync.names import stored_names
from geotech_extract.sync.store import (
    _PUT_FILE,
    _PUT_RECORD,
    Store,
    _file_values,
    _record_values,
)
from tests.sync.fake_api import record

NOW = "2026-12-01T10:20:30Z"
"""The time the helpers begin and end runs at."""
PACKAGE_VERSION = "1.2.3"
"""The package version the helpers' runs are begun with."""
TYPES = ("CPT",)
"""The types the helpers' runs are begun with unless a test says otherwise."""
LAST_MODIFIED = "2025-01-02T03:04:05.6"
"""A listed file's ``LastModifiedOn`` unless a test says otherwise."""
SIZE = 1234
"""A listed file's size unless a test says otherwise."""
CONTENT = b"made up"
"""What :func:`hold` and :func:`put` write into a file."""


def listed_file(file_id: str, name: str, **changes: object) -> ListedFile:
    """A file as listed; ``changes`` replace its fields (``is_deleted=True``)."""
    listed = ListedFile(
        file_id=file_id,
        entry_id=None,
        name=name,
        original_name=f"original {name}",
        size=SIZE,
        created_on="2024-11-22T01:02:03.45",
        last_modified_on=LAST_MODIFIED,
        is_deleted=False,
    )
    return dataclasses.replace(listed, **changes)


def listed_record(
    record_id: int,
    *files: ListedFile,
    record_type: str = "CPT",
    **changes: object,
) -> ListedRecord:
    """A record as listed, with ``files``; ``changes`` replace catalog fields."""
    fields = parse_record(record(record_id, record_type, (), **changes), ()).fields
    return ListedRecord(record_id, record_type, fields, files)


def begin_run(store: Store, types: Sequence[str] = TYPES) -> int:
    """Begin a run of kind ``run`` of ``types`` and give its id."""
    return store.begin_run(model.KIND_RUN, PACKAGE_VERSION, NOW, types=types).run_id


def ended_run(store: Store) -> int:
    """Begin a run of kind ``run`` and end it as done; give its id."""
    run_id = begin_run(store)
    store.end_run(run_id, model.DONE, NOW)
    return run_id


def add_listing(store: Store, run_id: int, *records: ListedRecord) -> None:
    """Add records to a run's listing, as one page."""
    store.add_listed_page(run_id, records)


def add_known_record(
    store: Store,
    record_id: int,
    *,
    record_type: str = "CPT",
    fields: object = None,
    status: str = model.LISTED,
    first_missed_run: int | None = None,
    seen_run: int | None = None,
) -> None:
    """Write a row of ``record``.

    ``fields`` default to those :func:`listed_record` gives the record and its
    type; ``seen_run`` is its first and last run seen.
    """
    if fields is None:
        fields = listed_record(record_id, record_type=record_type).fields
    store.connection_for_tests.execute(
        "INSERT INTO record (record_id, type, fields, status, first_seen_run,"
        " last_seen_run, first_missed_run) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            record_id,
            record_type,
            json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
            status,
            seen_run,
            seen_run,
            first_missed_run,
        ),
    )


def add_known_file(
    store: Store,
    file_id: str,
    record_id: int,
    *,
    listed_name: str,
    listed_size: int | None = SIZE,
    last_modified_on: str | None = LAST_MODIFIED,
    listed: bool = True,
    is_deleted: bool = False,
    status: str = model.HELD,
    stored_name: str | None = None,
    place: str | None = None,
) -> None:
    """Write a row of ``file``.

    A held file's ``stored_name`` defaults to ``listed_name`` and its
    ``place`` to ``mirror/<record>/<stored name>``; for another status both
    default to None.
    """
    if status == model.HELD:
        if stored_name is None:
            stored_name = listed_name
        if place is None:
            place = f"mirror/{record_id}/{stored_name}"
    store.connection_for_tests.execute(
        "INSERT INTO file (file_id, record_id, listed_name, listed_size,"
        " last_modified_on, is_deleted, listed, stored_name, status, place)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            file_id,
            record_id,
            listed_name,
            listed_size,
            last_modified_on,
            is_deleted,
            listed,
            stored_name,
            status,
            place,
        ),
    )


def hold(
    store: Store,
    *records: ListedRecord,
    mirror: Path | None = None,
    run_id: int | None = None,
) -> None:
    """Know records as listed, and their files as held under their stored names.

    Each record is known as ``LISTED`` with its type and fields; each of its
    files (one entry an id, the first; none flagged deleted) as held, with
    its listed name, size and time, under the name ``stored_names`` gives it.
    With ``mirror``, each file is written at ``mirror/<record>/<stored
    name>``. ``run_id`` is the records' first and last run seen.
    """
    for listed in records:
        add_known_record(
            store,
            listed.record_id,
            record_type=listed.type,
            fields=dict(listed.fields),
            seen_run=run_id,
        )
        first: dict[str, ListedFile] = {}
        for entry in listed.files:
            first.setdefault(entry.file_id, entry)
        kept = [entry for entry in first.values() if not entry.is_deleted]
        for file_id, name in stored_names(kept, {}).items():
            entry = first[file_id]
            add_known_file(
                store,
                file_id,
                listed.record_id,
                listed_name=entry.name,
                listed_size=entry.size,
                last_modified_on=entry.last_modified_on,
                stored_name=name,
            )
            if mirror is not None:
                put(mirror, f"{listed.record_id}/{name}")


def put(mirror: Path, relative: str, content: bytes = CONTENT) -> Path:
    """Write a file into the mirror, making its folder; give its path."""
    path = mirror / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def put_records(store: Store, run_id: int, records: Iterable[KnownRecord]) -> None:
    """Write records as a run knows them, in place of their rows, in one transaction.

    By the store's statement for it, ``_PUT_RECORD``: every column, the seen
    runs of a record listed the run's (or the row's own first). What SQLite
    refuses is a ``StoreError``, and nothing is kept.
    """
    refusal = f"cannot put records for run {run_id}"
    with store._transaction(refusal) as connection:
        connection.executemany(
            _PUT_RECORD,
            [_record_values(record, refusal, run_id=run_id) for record in records],
        )


def put_files(store: Store, files: Iterable[KnownFile]) -> None:
    """Write files as known, in place of their rows, in one transaction.

    By the store's statement for it, ``_PUT_FILE``: every column. What
    SQLite refuses is a ``StoreError``, and nothing is kept.
    """
    with store._transaction("cannot put files") as connection:
        connection.executemany(_PUT_FILE, [_file_values(known) for known in files])
