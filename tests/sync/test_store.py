import dataclasses
import json
import logging
import os
import pickle
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.credentials import get_secret
from geotech_extract.sync import model, schema
from geotech_extract.sync import store as store_module
from geotech_extract.sync.model import (
    Action,
    Fetched,
    KnownFile,
    KnownRecord,
    ListedFile,
    ListedRecord,
    Run,
)
from geotech_extract.sync.store import SCHEMA_VERSION, RowRefused, Store, StoreError

NOW = "2026-12-01T10:20:30Z"
LATER = "2026-12-01T11:00:00Z"
FILE_A = "11111111-1111-1111-1111-111111111111"
FILE_B = "22222222-2222-2222-2222-222222222222"
FILE_C = "33333333-3333-3333-3333-333333333333"
TYPES = ("CPT",)


def _fields(record_id: int, **changes: object) -> dict[str, object]:
    """Some of a record's listed fields, of every kind of JSON value."""
    fields: dict[str, object] = {
        "Id": record_id,
        "State": "Published",
        "Type": "CPT",
        "Latitude": -43.5,
        "FinalDepth": 12.0,
        "EpsgCode": 2193,
        "HasReportedIssues": False,
        "HasGroundImprovementConducted": True,
        "Remarks": None,
        "LocationDescription": 'a street, a town "north", Ōtautahi',
    }
    fields.update(changes)
    return fields


def _listed_file(file_id: str, name: str, **changes: object) -> ListedFile:
    listed = ListedFile(
        file_id=file_id,
        entry_id=f"entry of {name}",
        name=name,
        original_name=f"original {name}",
        size=1234,
        created_on="2024-11-22T01:02:03.45",
        last_modified_on="2025-01-02T03:04:05",
        is_deleted=False,
    )
    return dataclasses.replace(listed, **changes)


def _record(record_id: int, *files: ListedFile, kind: str = "CPT") -> ListedRecord:
    return ListedRecord(record_id, kind, _fields(record_id, Type=kind), files)


def _add_known_record(
    store: Store, record_id: int, run_id: int, status: str = model.LISTED
) -> None:
    store.connection_for_tests.execute(
        "INSERT INTO record (record_id, type, fields, status, first_seen_run,"
        " last_seen_run) VALUES (?, 'CPT', ?, ?, ?, ?)",
        (record_id, json.dumps(_fields(record_id)), status, run_id, run_id),
    )


def _tables(path: Path) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    finally:
        connection.close()


def test_the_tables_are_made_once_and_found_again(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"

    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
    made = _tables(path)
    with Store(path) as store:
        found = store.unfinished_run("run")

    assert found == run
    assert _tables(path) == made
    assert {
        "store_info",
        "run",
        "event",
        "request",
        "listed_record",
        "listed_file",
        "record",
        "file",
        "miss",
        "action",
        "staged",
    } <= made


def test_the_store_is_written_safely(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        connection = store.connection_for_tests
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA synchronous").fetchone() == (2,)
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)


def test_a_store_of_another_schema_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    connection = sqlite3.connect(path)
    with connection:
        connection.execute(
            "UPDATE store_info SET schema_version = ?", (SCHEMA_VERSION + 1,)
        )
    connection.close()

    with pytest.raises(StoreError, match=f"schema version {SCHEMA_VERSION + 1}"):
        Store(path)


def test_a_store_that_does_not_say_its_version_once_is_refused(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DELETE FROM store_info")
    connection.close()

    with pytest.raises(StoreError, match="store_info has 0 rows"):
        Store(path)


def test_a_database_that_is_not_a_store_is_refused_and_left_alone(
    tmp_path: Path,
) -> None:
    path = tmp_path / "other.db"
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("CREATE TABLE id_registry (id INTEGER)")
    connection.close()

    with pytest.raises(StoreError, match="not a sync store"):
        Store(path)

    assert _tables(path) == {"id_registry"}
    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    connection.close()


def test_a_file_that_is_not_a_database_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    path.write_bytes(b"this is no database, just some text of some length " * 20)

    with pytest.raises(StoreError, match="not a sync store"):
        Store(path)


def test_a_store_in_a_missing_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match="cannot open"):
        Store(tmp_path / "missing" / "sync.sqlite")


def test_a_run_is_begun_found_unfinished_and_ended(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)

        assert run == Run(
            run_id=1,
            kind="run",
            name="20261201T102030Z-1",
            phase=model.LIST,
            started_at=NOW,
            types=TYPES,
        )
        assert store.unfinished_run("run") == run
        assert store.unfinished_run("baseline") is None

        store.set_phase(run.run_id, model.COMPARE)
        found = store.unfinished_run("run")
        assert found is not None
        assert found.phase == model.COMPARE

        store.end_run(run.run_id, model.PLANNED, LATER, note="a plan made")
        assert store.unfinished_run("run") is None

        later = store.begin_run("run", "1.2.3", LATER, types=TYPES)
        assert later.run_id == 2
        assert later.name == "20261201T110000Z-2"

    connection = sqlite3.connect(path)
    row = connection.execute(
        "SELECT package_version, started_at, ended_at, phase, note FROM run"
        " WHERE run_id = 1"
    ).fetchone()
    connection.close()
    assert row == ("1.2.3", NOW, LATER, model.PLANNED, "a plan made")


def test_a_kind_has_one_unfinished_run_at_a_time(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)

        with pytest.raises(StoreError, match="run 1 of kind 'run' has not ended"):
            store.begin_run("run", "1.2.3", LATER, types=TYPES)
        baseline = store.begin_run("baseline", "1.2.3", LATER, types=TYPES)

        assert store.unfinished_run("run") == run
        assert store.unfinished_run("baseline") == baseline


def test_the_kinds_of_run_are_three() -> None:
    assert model.RUN_KINDS == ("run", "baseline", "verify")
    assert (model.KIND_RUN, model.KIND_BASELINE, model.KIND_VERIFY) == model.RUN_KINDS


def test_a_run_of_an_unknown_kind_is_refused_and_nothing_written(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        for kind in model.RUN_KINDS:
            store.begin_run(kind, "1.2.3", NOW, types=TYPES)

        with pytest.raises(StoreError, match="cannot begin a run of kind 'resting'"):
            store.begin_run("resting", "1.2.3", LATER, types=TYPES)

        assert store.unfinished_run("resting") is None
        assert store.connection_for_tests.execute(
            "SELECT count(*) FROM run"
        ).fetchone() == (3,)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda store: store.set_phase(1, model.DONE), "ends through end_run"),
        (lambda store: store.set_phase(1, "resting"), "'resting' is not a phase"),
        (lambda store: store.end_run(1, model.COMPARE, LATER), "not a phase a run"),
        (lambda store: store.set_phase(7, model.COMPARE), "there is no run 7"),
        (lambda store: store.end_run(7, model.DONE, LATER), "there is no run 7"),
        (lambda store: store.end_run(1, model.DONE, "1 December"), "CHECK"),
        (
            lambda store: store.begin_run("baseline", "1.2.3", "today", types=TYPES),
            "CHECK",
        ),
    ],
)
def test_a_phase_or_time_out_of_place_is_refused(
    tmp_path: Path, change: Callable[[Store], object], words: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        store.begin_run("run", "1.2.3", NOW, types=TYPES)

        with pytest.raises(StoreError, match=words):
            change(store)

        assert store.unfinished_run("run") == Run(
            1, "run", "20261201T102030Z-1", model.LIST, NOW, TYPES
        )
        assert store.unfinished_run("baseline") is None


@pytest.mark.parametrize(
    ("reached", "back"),
    [
        (model.FETCH, model.PLAN),
        (model.FETCH, model.COMPARE),
        (model.FETCH, model.LIST),
        (model.APPLY, model.PLAN),
        (model.APPLY, model.LIST),
        (model.APPLY, model.FETCH),
        (model.CATALOG, model.APPLY),
        (model.CATALOG, model.FETCH),
        (model.CATALOG, model.COMPARE),
    ],
)
def test_a_run_that_reached_apply_is_not_taken_back(
    tmp_path: Path, reached: str, back: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_phase(run.run_id, model.FETCH)
        store.set_phase(run.run_id, reached)

        with pytest.raises(StoreError, match=f"at phase {reached}.* not taken back"):
            store.set_phase(run.run_id, back)

        unfinished = store.unfinished_run("baseline")
        assert unfinished is not None
        assert unfinished.phase == reached


def test_a_run_goes_on_from_apply_and_may_be_set_to_its_own_phase(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_phase(run.run_id, model.PLAN)
        store.set_phase(run.run_id, model.COMPARE)
        for phase in (
            model.FETCH,
            model.FETCH,
            model.APPLY,
            model.APPLY,
            model.CATALOG,
            model.CATALOG,
        ):
            store.set_phase(run.run_id, phase)

        unfinished = store.unfinished_run("baseline")
        assert unfinished is not None
        assert unfinished.phase == model.CATALOG


def test_a_run_that_has_ended_stays_ended(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.end_run(run.run_id, model.STOPPED, LATER)

        with pytest.raises(StoreError, match="run 1 has ended"):
            store.set_phase(run.run_id, model.COMPARE)
        with pytest.raises(StoreError, match="run 1 has ended"):
            store.end_run(run.run_id, model.DONE, LATER)


def test_the_last_run_of_a_kind_that_ended_is_found_with_its_note(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        assert store.last_ended_run("run") is None
        first = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.end_run(first.run_id, model.PLANNED, NOW)
        second = store.begin_run("run", "1.2.3", LATER, types=TYPES)
        store.end_run(second.run_id, model.STOPPED, LATER, note="why it ended")
        store.begin_run("run", "1.2.3", LATER, types=TYPES)
        store.begin_run("baseline", "1.2.3", LATER, types=TYPES)

        assert store.last_ended_run("run") == (
            Run(2, "run", "20261201T110000Z-2", model.STOPPED, LATER, TYPES),
            "why it ended",
        )
        assert store.last_ended_run("baseline") is None


def test_a_run_records_its_types_sorted_and_once_each(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=["SCP", "CPT", "SCP"])
        assert run.types == ("CPT", "SCP")
        none = store.begin_run("baseline", "1.2.3", NOW, types=[])
        assert none.types == ()

    with Store(path) as store:
        assert store.unfinished_run("run") == run
        assert store.unfinished_run("baseline") == none
        assert store.connection_for_tests.execute(
            "SELECT types FROM run ORDER BY run_id"
        ).fetchall() == [('["CPT","SCP"]',), ("[]",)]


def test_a_run_of_a_type_that_is_not_a_text_is_refused(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        with pytest.raises(StoreError, match="types"):
            store.begin_run("run", "1.2.3", NOW, types=["CPT", 5])  # ty: ignore[invalid-argument-type]

        assert store.unfinished_run("run") is None


def _end(store: Store, run_id: int) -> None:
    store.end_run(run_id, model.PLANNED, LATER)


@pytest.mark.parametrize(
    "write",
    [
        lambda store, run_id: store.add_listed_page(run_id, [_record(3)]),
        lambda store, run_id: store.note_miss(run_id, 3, answered=False),
        lambda store, run_id: store.set_actions(run_id, []),
        lambda store, run_id: store.set_counts(run_id, before=1),
    ],
    ids=["a page", "a miss", "a plan", "the counts"],
)
def test_a_run_that_has_ended_takes_no_listing_miss_plan_or_count(
    tmp_path: Path, write: Callable[[Store, int], object]
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.set_counts(run.run_id, before=7)
        _end(store, run.run_id)
        connection = store.connection_for_tests
        before = [
            connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("run", "listed_record", "miss", "action")
        ]

        with pytest.raises(StoreError, match="run 1 has ended"):
            write(store, run.run_id)

        after = [
            connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("run", "listed_record", "miss", "action")
        ]
        assert after == before


def test_the_current_phase_is_that_of_the_unfinished_run_of_its_kind(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        first = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=TYPES)
        assert store.current_phase(first) == model.LIST
        store.set_phase(first.run_id, model.APPLY)
        assert store.current_phase(first) == model.APPLY
        verify = store.begin_run(model.KIND_VERIFY, "1.2.3", NOW, types=TYPES)
        assert store.current_phase(verify) == model.LIST
        store.end_run(first.run_id, model.DONE, LATER)
        assert store.current_phase(first) is None
        second = store.begin_run(model.KIND_RUN, "1.2.3", LATER, types=TYPES)
        assert store.current_phase(first) is None
        assert store.current_phase(second) == model.LIST
        # A run of another kind, of the same number, is not the unfinished one.
        assert (
            store.current_phase(dataclasses.replace(verify, kind=model.KIND_RUN))
            is None
        )


def test_an_event_may_be_added_to_a_run_that_has_ended(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        _end(store, run.run_id)

        store.add_event(run.run_id, "noted", "after the end", now=LATER)

        assert store.events(run.run_id) == [
            (LATER, "noted", None, None, "after the end")
        ]


def test_the_counts_are_set_one_at_a_time_and_kept(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        assert store.counts(run.run_id) == (None, None)

        store.set_counts(run.run_id, before=120)
        assert store.counts(run.run_id) == (120, None)
        store.set_counts(run.run_id, after=121)

    with Store(path) as store:
        assert store.counts(run.run_id) == (120, 121)
        store.set_counts(run.run_id)
        assert store.counts(run.run_id) == (120, 121)
        with pytest.raises(StoreError, match="there is no run 7"):
            store.counts(7)
        with pytest.raises(StoreError, match="there is no run 7"):
            store.set_counts(7, before=1)


def test_a_page_is_added_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    page_1 = [
        _record(3, _listed_file(FILE_A, "a.pdf"), _listed_file(FILE_B, "b.xls")),
        _record(
            5,
            _listed_file(
                FILE_C,
                "c.ags",
                entry_id=None,
                original_name=None,
                size=None,
                created_on=None,
                last_modified_on=None,
                is_deleted=True,
            ),
            kind="BH",
        ),
    ]
    page_2 = [_record(8), _record(4, kind="SCPT")]

    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        assert store.last_listed_id(run.run_id) == 0
        assert store.listed_count(run.run_id) == 0

        store.add_listed_page(run.run_id, page_1)

        assert list(store.listed_records(run.run_id)) == page_1
        assert store.last_listed_id(run.run_id) == 5
        assert store.listed_count(run.run_id) == 2

    with Store(path) as store:
        store.add_listed_page(run.run_id, page_2)

        read = list(store.listed_records(run.run_id))
        assert read == [page_1[0], page_2[1], page_1[1], page_2[0]]
        assert store.last_listed_id(run.run_id) == 8
        assert store.listed_count(run.run_id) == 4
        assert list(store.listed_records(other.run_id)) == []
        assert store.listed_count(other.run_id) == 0


def test_the_listing_is_counted_by_type(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        assert store.listed_of_type(run.run_id) == {}

        store.add_listed_page(
            run.run_id, [_record(3), _record(4, kind="BH"), _record(5)]
        )

        assert store.listed_of_type(run.run_id) == {"BH": 1, "CPT": 2}
        assert store.listed_of_type(7) == {}


def test_the_fields_are_kept_as_listed(tmp_path: Path) -> None:
    listed = _record(3)

    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(run.run_id, [listed])
        (read,) = store.listed_records(run.run_id)

    # json.dumps tells True from 1 and 12.0 from 12, which == does not.
    assert json.dumps(read.fields) == json.dumps(listed.fields)


def test_a_file_id_listed_twice_in_a_record_is_kept_as_listed(
    tmp_path: Path,
) -> None:
    listed = _record(
        3,
        _listed_file(FILE_A, "a.pdf"),
        _listed_file(FILE_B, "b.pdf"),
        _listed_file(FILE_A, "a copy.pdf", entry_id="another entry"),
    )

    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(run.run_id, [listed])

        assert list(store.listed_records(run.run_id)) == [listed]


@pytest.mark.parametrize(
    "page",
    [
        [_record(7, _listed_file(FILE_B, "b.pdf")), _record(3), _record(9)],
        [_record(7, _listed_file(FILE_B, "b.pdf")), _record(7)],
        [
            _record(7, _listed_file(FILE_B, "b.pdf")),
            ListedRecord(8, "CPT", {"Id": 8, "FinalDepth": float("nan")}, ()),
        ],
    ],
    ids=["listed in an earlier page", "listed twice in the page", "not JSON"],
)
def test_a_page_that_cannot_be_kept_whole_is_not_kept_at_all(
    tmp_path: Path, page: list[ListedRecord]
) -> None:
    first = _record(3, _listed_file(FILE_A, "a.pdf"))
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(run.run_id, [first])

        with pytest.raises(StoreError, match="record [378]"):
            store.add_listed_page(run.run_id, page)

        assert list(store.listed_records(run.run_id)) == [first]
        assert store.listed_count(run.run_id) == 1
        assert store.last_listed_id(run.run_id) == 3
        assert store.connection_for_tests.execute(
            "SELECT count(*) FROM listed_file"
        ).fetchone() == (1,)


def test_a_page_of_no_run_is_refused(tmp_path: Path) -> None:
    with (
        Store(tmp_path / "sync.sqlite") as store,
        pytest.raises(StoreError, match="there is no run 7"),
    ):
        store.add_listed_page(7, [_record(3)])


def test_requests_are_remembered_across_a_reopening_and_forgotten_after_600_s(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        store.add_request(1000.0)
        store.add_request(1200.5)
        # Committed: another connection sees them before the store closes.
        other = sqlite3.connect(path)
        assert other.execute("SELECT count(*) FROM request").fetchone() == (2,)
        other.close()

    with Store(path) as store:
        assert store.request_times(0.0) == [1000.0, 1200.5]
        assert store.request_times(1200.5) == [1200.5]
        assert store.request_times(1300.0) == []

        store.add_request(1600.0)
        assert store.request_times(0.0) == [1000.0, 1200.5, 1600.0]
        store.add_request(1600.5)
        assert store.request_times(0.0) == [1200.5, 1600.0, 1600.5]


def test_the_hold_off_is_kept_across_a_reopening(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        assert store.not_before() is None
        store.set_not_before(2000.5)
        store.set_not_before(1500.0)
        assert store.not_before() == 1500.0

    with Store(path) as store:
        assert store.not_before() == 1500.0
        assert store.connection_for_tests.execute(
            "SELECT count(*) FROM hold_off"
        ).fetchone() == (1,)
        with pytest.raises(StoreError, match="hold-off"):
            store.set_not_before(float("nan"))
        assert store.not_before() == 1500.0


def test_actions_are_set_read_back_in_order_and_replaced(tmp_path: Path) -> None:
    actions = [
        Action(model.RENAME, 5, FILE_B, "mirror/5/b.pdf", "mirror/5/c.pdf", "renamed"),
        Action(model.MARK, 3, None, None, None, "new record"),
        Action(model.FETCH, 3, FILE_A, None, "mirror/3/a.pdf", "new file"),
        Action(model.ARCHIVE, 3, FILE_C, "mirror/3/x.pdf", None, "no longer listed"),
    ]
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_actions(other.run_id, actions[:1])

        store.set_actions(run.run_id, actions)
    with Store(path) as store:
        assert store.actions(run.run_id) == actions
        connection = store.connection_for_tests
        assert connection.execute("SELECT DISTINCT done_at FROM action").fetchall() == [
            (None,)
        ]
        store.set_actions(run.run_id, actions[2:])
        assert store.actions(run.run_id) == actions[2:]
        store.set_actions(run.run_id, [])
        assert store.actions(run.run_id) == []
        assert store.actions(other.run_id) == actions[:1]


def test_a_plan_of_which_an_action_is_done_is_not_replaced(tmp_path: Path) -> None:
    actions = [
        Action(model.MARK, 3, None, None, None, "new record"),
        Action(model.FETCH, 3, FILE_A, None, "mirror/3/a.pdf", "new file"),
    ]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.set_actions(run.run_id, actions)
        connection = store.connection_for_tests
        # When an action was carried out is kept beside it, unread by actions().
        connection.execute("UPDATE action SET done_at = ? WHERE seq = 2", (LATER,))
        assert store.actions(run.run_id) == actions

        with pytest.raises(StoreError, match="action 2 of its plan is done"):
            store.set_actions(run.run_id, actions[:1])

        assert store.actions(run.run_id) == actions
        assert connection.execute(
            "SELECT seq, done_at FROM action ORDER BY seq"
        ).fetchall() == [(1, None), (2, LATER)]


@pytest.mark.parametrize("phase", [model.FETCH, model.APPLY, model.CATALOG])
def test_a_plan_is_not_replaced_once_carrying_it_out_has_begun(
    tmp_path: Path, phase: str
) -> None:
    actions = [Action(model.MARK, 3, None, None, None, "new record")]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_actions(run.run_id, actions)
        store.set_phase(run.run_id, model.PLAN)
        store.set_actions(run.run_id, actions * 2)
        if phase != model.FETCH:
            store.set_phase(run.run_id, model.FETCH)
        store.set_phase(run.run_id, phase)

        with pytest.raises(StoreError, match=f"it is at phase {phase}"):
            store.set_actions(run.run_id, actions)

        assert store.actions(run.run_id) == actions * 2


def test_a_plan_with_an_unknown_kind_of_action_is_not_kept(tmp_path: Path) -> None:
    kept = [Action(model.MARK, 3, None, None, None, "new record")]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.set_actions(run.run_id, kept)

        with pytest.raises(StoreError, match="CHECK"):
            store.set_actions(
                run.run_id,
                [
                    Action(model.FETCH, 3, FILE_A, None, "mirror/3/a.pdf", "new file"),
                    Action("delete", 3, FILE_A, "mirror/3/a.pdf", None, "gone"),
                ],
            )

        assert store.actions(run.run_id) == kept
        with pytest.raises(StoreError, match="there is no run 7"):
            store.set_actions(7, kept)


def test_a_miss_is_noted_and_read(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        _add_known_record(store, 3, run.run_id)
        _add_known_record(store, 5, run.run_id)

        store.note_miss(run.run_id, 5, True)
        store.note_miss(run.run_id, 3, answered=False)

    with Store(path) as store:
        assert store.misses(run.run_id) == {3: False, 5: True}
        assert list(store.misses(run.run_id)) == [3, 5]
        assert store.misses(other.run_id) == {}

        with pytest.raises(StoreError, match="record 3"):
            store.note_miss(run.run_id, 3, answered=True)
        with pytest.raises(StoreError, match="there is no run 7"):
            store.note_miss(7, 3, answered=False)
        assert store.misses(run.run_id) == {3: False, 5: True}


def test_a_miss_of_a_record_the_store_does_not_know_is_noted(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)

        store.note_miss(run.run_id, 9, answered=False)

        assert store.misses(run.run_id) == {9: False}
        assert list(store.known_records()) == []


def test_an_event_is_added_and_read(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.add_event(
            run.run_id, "fetched", "a.pdf fetched", record_id=3, file_id=FILE_A, now=NOW
        )
        store.add_event(other.run_id, "listed", "elsewhere", now=NOW)
        store.add_event(run.run_id, "listed", "the listing ended", now=LATER)

    with Store(path) as store:
        assert store.events(run.run_id) == [
            (NOW, "fetched", 3, FILE_A, "a.pdf fetched"),
            (LATER, "listed", None, None, "the listing ended"),
        ]
        with pytest.raises(StoreError, match="there is no run 7"):
            store.add_event(7, "listed", "nowhere", now=NOW)


def test_has_event_tells_whether_a_run_has_an_event_of_a_kind(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.add_event(
            run.run_id, "fetched", "a.pdf fetched", record_id=3, file_id=FILE_A, now=NOW
        )
        store.add_event(other.run_id, "listed", "elsewhere", now=NOW)

        assert store.has_event(run.run_id, "fetched")
        assert store.has_event(run.run_id, "fetched", record_id=3)
        assert not store.has_event(run.run_id, "fetched", record_id=4)
        assert not store.has_event(run.run_id, "listed")
        assert store.has_event(other.run_id, "listed")
        assert not store.has_event(other.run_id, "listed", record_id=3)
        assert not store.has_event(7, "fetched")


def test_no_signed_link_or_key_is_written_into_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEX_TEST_STORE_SECRET", "madeupstorekey")
    key = get_secret("GEX_TEST_STORE_SECRET")
    link = "https://example.invalid/c/a.pdf?sv=1&sig=MADEUPSIG"
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_event(run.run_id, f"refused {key}", f"GET {link} gave 403", now=NOW)
        store.end_run(run.run_id, model.STOPPED, LATER, note=f"{link} with {key}")

        ((_, kind, _, _, words),) = store.events(run.run_id)
        assert kind == "refused ***"
        assert words == "GET https://example.invalid/c/a.pdf?sv=1&sig=*** gave 403"

    written = b"".join(
        each.read_bytes() for each in tmp_path.iterdir() if each.is_file()
    )
    assert b"MADEUPSIG" not in written
    assert key.encode() not in written


def test_known_records_and_files_are_read_from_their_tables(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        connection = store.connection_for_tests
        _add_known_record(store, 5, run.run_id, status=model.NOT_LISTED)
        _add_known_record(store, 3, run.run_id)
        connection.execute(
            "UPDATE record SET first_missed_run = ? WHERE record_id = 5", (run.run_id,)
        )
        connection.execute(
            "INSERT INTO file (file_id, record_id, listed_name, listed_size,"
            " last_modified_on, is_deleted, listed, stored_name, status, bytes,"
            " sha256, etag, origin, held_modified_at, checked_at, place)"
            " VALUES (?, 3, 'a.pdf', 1234, '2025-01-02T03:04:05', 0, 1, 'a.pdf',"
            " ?, 1234, ?, '\"0x8D\"', 'test copy', ?, ?, 'mirror/3/a.pdf')",
            (FILE_B, model.HELD, "ab" * 32, NOW, LATER),
        )
        connection.execute(
            "INSERT INTO file (file_id, record_id, listed_name, is_deleted, listed,"
            " status) VALUES (?, 5, 'b.pdf', 1, 0, ?), (?, 3, 'c.pdf', 0, 1, ?)",
            (FILE_C, model.NOT_HELD, FILE_A, model.TO_FETCH),
        )

        records = list(store.known_records())
        files = list(store.known_files())
        files_of_3 = list(store.known_files(3))

    assert records == [
        KnownRecord(
            3,
            "CPT",
            _fields(3),
            model.LISTED,
            None,
            first_seen_run=run.run_id,
            last_seen_run=run.run_id,
        ),
        KnownRecord(
            5,
            "CPT",
            _fields(5),
            model.NOT_LISTED,
            run.run_id,
            first_seen_run=run.run_id,
            last_seen_run=run.run_id,
        ),
    ]
    held = KnownFile(
        file_id=FILE_B,
        record_id=3,
        listed_name="a.pdf",
        listed_size=1234,
        last_modified_on="2025-01-02T03:04:05",
        listed=True,
        stored_name="a.pdf",
        status=model.HELD,
        bytes=1234,
        sha256="ab" * 32,
        etag='"0x8D"',
        origin="test copy",
        held_modified_at=NOW,
        checked_at=LATER,
        place="mirror/3/a.pdf",
    )
    to_fetch = _bare_file(FILE_A, 3, "c.pdf", listed=True, status=model.TO_FETCH)
    not_held = dataclasses.replace(
        _bare_file(FILE_C, 5, "b.pdf", listed=False, status=model.NOT_HELD),
        is_deleted=True,
    )
    assert files == [to_fetch, held, not_held]
    assert files_of_3 == [to_fetch, held]


def _bare_file(
    file_id: str, record_id: int, name: str, *, listed: bool, status: str
) -> KnownFile:
    """A known file of which nothing more is known, built as before the
    columns original_name, created_on, is_deleted and fetched_at were read."""
    return KnownFile(
        file_id,
        record_id,
        name,
        None,
        None,
        listed,
        None,
        status,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )


def _columns(store: Store, table: str) -> set[str]:
    return {
        row[1]
        for row in store.connection_for_tests.execute(f"PRAGMA table_info({table})")
    }


def _names(columns: str) -> tuple[str, ...]:
    return tuple(name.strip() for name in columns.split(","))


def _fields_of(kind: Any) -> tuple[str, ...]:
    return tuple(field.name for field in dataclasses.fields(kind))


def test_the_columns_the_store_reads_a_row_by_are_its_dataclasss_fields_in_order() -> (
    None
):
    # The rows of record, file, listed_file and staged are made into their
    # dataclasses by the order of these columns: a column out of place would
    # shuffle values silently.
    assert _names(store_module._KNOWN_FILE_COLUMNS) == _fields_of(KnownFile)
    assert store_module._KNOWN_FILE_NAMES == _fields_of(KnownFile)
    assert _names(store_module._KNOWN_RECORD_COLUMNS) == _fields_of(KnownRecord)
    assert _names(store_module._LISTED_FILE_COLUMNS) == _fields_of(ListedFile)
    staged, fetched = _names(store_module._STAGED_COLUMNS), _fields_of(Fetched)
    assert staged[:-1] == fetched[:-1]
    assert (staged[-1], fetched[-1]) == ("fetched_at", "at")
    flags = {
        field.name
        for field in dataclasses.fields(KnownFile)
        if field.type is bool or field.type == "bool"
    }
    assert set(store_module._KNOWN_FILE_FLAGS) == flags
    assert dataclasses.fields(ListedFile)[-1].name == "is_deleted"


def test_known_records_and_files_carry_every_column_of_their_tables(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        assert {field.name for field in dataclasses.fields(KnownRecord)} == _columns(
            store, "record"
        )
        assert {field.name for field in dataclasses.fields(KnownFile)} == _columns(
            store, "file"
        )
        first = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.end_run(first.run_id, model.DONE, NOW)
        last = store.begin_run("run", "1.2.3", LATER, types=TYPES)
        connection = store.connection_for_tests
        connection.execute(
            "INSERT INTO record (record_id, type, fields, created_at, status,"
            " first_seen_run, last_seen_run) VALUES (3, 'CPT', ?, ?, ?, ?, ?)",
            (json.dumps(_fields(3)), NOW, model.LISTED, first.run_id, last.run_id),
        )
        connection.execute(
            "INSERT INTO file (file_id, record_id, listed_name, original_name,"
            " created_on, is_deleted, listed, status, fetched_at) VALUES"
            " (?, 3, 'a.pdf', 'original a.pdf', '2024-11-22T01:02:03.45', 1, 1,"
            " ?, ?)",
            (FILE_A, model.ARCHIVED, LATER),
        )

        (known,) = store.known_records()
        (held,) = store.known_files()

    assert known == KnownRecord(
        record_id=3,
        type="CPT",
        fields=_fields(3),
        status=model.LISTED,
        first_missed_run=None,
        created_at=NOW,
        first_seen_run=first.run_id,
        last_seen_run=last.run_id,
    )
    assert (held.original_name, held.created_on, held.is_deleted, held.fetched_at) == (
        "original a.pdf",
        "2024-11-22T01:02:03.45",
        True,
        LATER,
    )
    bare = _bare_file(FILE_A, 3, "a.pdf", listed=True, status=model.HELD)
    assert (bare.original_name, bare.created_on, bare.is_deleted, bare.fetched_at) == (
        None,
        None,
        False,
        None,
    )
    bare_record = KnownRecord(3, "CPT", {}, model.LISTED, None)
    assert (
        bare_record.created_at,
        bare_record.first_seen_run,
        bare_record.last_seen_run,
    ) == (None, None, None)


_RECORD_ROW = "INSERT INTO record (record_id, type, fields, status) VALUES "
_FILE_ROW = (
    "INSERT INTO file (file_id, record_id, listed_name, is_deleted, listed, status"
)
_ACTION_ROW = (
    "INSERT INTO action (run_id, seq, kind, record_id, reason, done_at) VALUES "
)
_STAGED_ROW = (
    "INSERT INTO staged (run_id, record_id, file_id, bytes, sha256, etag,"
    " md5_checked, fetched_at) VALUES "
)
_HASH = "ab" * 32


@pytest.mark.parametrize(
    "statement",
    [
        _STAGED_ROW + f"(1, 3, 'f', -1, '{_HASH}', 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1.5, '{_HASH}', 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, '{_HASH.upper()}', 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, NULL, 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, '{_HASH}', '', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, '{_HASH}', NULL, 1, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, '{_HASH}', 'e', 2, '{NOW}')",
        _STAGED_ROW + f"(1, 3, 'f', 1, '{_HASH}', 'e', 1, '1 Dec')",
        _STAGED_ROW + f"(1, 3, '', 1, '{_HASH}', 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(1, 'three', 'f', 1, '{_HASH}', 'e', 1, '{NOW}')",
        _STAGED_ROW + f"(7, 3, 'f', 1, '{_HASH}', 'e', 1, '{NOW}')",
        _RECORD_ROW + "(4, 'CPT', '{}', 'gone')",
        _RECORD_ROW + "(4, 'CPT', 'not json', 'listed')",
        _FILE_ROW + ") VALUES ('f', 3, 'a.pdf', 0, 1, 'lost')",
        _FILE_ROW + ", sha256) VALUES ('f', 3, 'a.pdf', 0, 1, 'held', 'ABC')",
        _FILE_ROW + ", fetched_at) VALUES ('f', 3, 'a.pdf', 0, 1, 'held', '1 Dec')",
        _FILE_ROW + ") VALUES ('f', 4, 'a.pdf', 0, 1, 'held')",
        "UPDATE run SET phase = 'resting'",
        "UPDATE run SET kind = 'resting'",
        "UPDATE run SET types = 'CPT'",
        "UPDATE run SET types = '{\"CPT\": 1}'",
        "UPDATE run SET types = NULL",
        _ACTION_ROW + "(1, 1, 'mark', 3, 'new record', '1 Dec')",
    ],
    ids=[
        "staged length below 0",
        "staged length not whole",
        "staged hash",
        "staged hash missing",
        "staged etag empty",
        "staged etag missing",
        "staged flag",
        "staged time",
        "staged file id empty",
        "staged record a text",
        "staged of no run",
        "record status",
        "record fields",
        "file status",
        "file hash",
        "file time",
        "file of no record",
        "run phase",
        "run kind",
        "run types not json",
        "run types not a list",
        "run types null",
        "action done",
    ],
)
def test_the_tables_refuse_what_they_cannot_hold(
    tmp_path: Path, statement: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        _add_known_record(store, 3, run.run_id)

        with pytest.raises(sqlite3.IntegrityError):
            store.connection_for_tests.execute(statement)


def test_no_column_can_hold_a_link(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    connection = sqlite3.connect(path)
    tables = [
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    ]
    columns = {
        (table, row[1])
        for table in tables
        for row in connection.execute(f"PRAGMA table_info({table})")
    }
    connection.close()

    assert len(columns) > 40
    for table, column in columns:
        for word in ("uri", "url", "link", "sas"):
            assert word not in column.lower(), (table, column)
            assert word not in table.lower(), table


# The rows of record and file, and the progress of a plan.


def _known_record(record_id: int, **changes: object) -> KnownRecord:
    known = KnownRecord(
        record_id=record_id,
        type="CPT",
        fields=_fields(record_id),
        status=model.LISTED,
        first_missed_run=None,
        created_at=NOW,
    )
    return dataclasses.replace(known, **changes)


def _known_file(file_id: str, record_id: int, **changes: object) -> KnownFile:
    """A held file with every column set."""
    known = KnownFile(
        file_id=file_id,
        record_id=record_id,
        listed_name="a.pdf",
        listed_size=1234,
        last_modified_on="2025-01-02T03:04:05",
        listed=True,
        stored_name="a.pdf",
        status=model.HELD,
        bytes=1234,
        sha256="ab" * 32,
        etag='"0x8D"',
        origin="test copy",
        held_modified_at=NOW,
        checked_at=LATER,
        place=f"mirror/{record_id}/a.pdf",
        original_name="original a.pdf",
        created_on="2024-11-22T01:02:03.45",
        is_deleted=False,
        fetched_at=LATER,
    )
    return dataclasses.replace(known, **changes)


def test_records_are_put_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        missed = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        listed = _known_record(5, first_seen_run=None, last_seen_run=None)
        gone = _known_record(
            3,
            type="BH",
            fields=_fields(3, Type="BH", Remarks="left"),
            status=model.NOT_LISTED,
            first_missed_run=missed.run_id,
            created_at=None,
        )

        store.put_records(run.run_id, iter([listed, gone]))

    with Store(path) as store:
        assert list(store.known_records()) == [
            gone,
            dataclasses.replace(
                listed, first_seen_run=run.run_id, last_seen_run=run.run_id
            ),
        ]


def test_a_record_put_again_is_replaced_and_keeps_its_first_run(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        first = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(first.run_id, [_known_record(5), _known_record(7)])
        store.end_run(first.run_id, model.DONE, NOW)
        second = store.begin_run("run", "1.2.3", LATER, types=TYPES)

        store.put_records(
            second.run_id,
            [
                _known_record(
                    5, fields=_fields(5, Remarks="changed"), created_at=LATER
                ),
                _known_record(
                    7,
                    status=model.NOT_LISTED,
                    first_missed_run=second.run_id,
                    first_seen_run=None,
                    last_seen_run=None,
                ),
            ],
        )

        assert list(store.known_records()) == [
            _known_record(
                5,
                fields=_fields(5, Remarks="changed"),
                created_at=LATER,
                first_seen_run=first.run_id,
                last_seen_run=second.run_id,
            ),
            # Not listed: the runs that saw it stay as they were.
            _known_record(
                7,
                status=model.NOT_LISTED,
                first_missed_run=second.run_id,
                first_seen_run=first.run_id,
                last_seen_run=first.run_id,
            ),
        ]


def test_a_record_known_only_from_an_older_catalog_was_seen_by_no_run(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        older = _known_record(3, status=model.NOT_LISTED)

        store.put_records(run.run_id, [older])
        store.put_records(run.run_id, [older])

        assert list(store.known_records()) == [older]
        assert (older.first_seen_run, older.last_seen_run) == (None, None)


def test_a_record_seen_before_by_no_run_is_first_seen_when_listed(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3, status=model.NOT_LISTED)])

        store.put_records(run.run_id, [_known_record(3)])

        ((_, first, last),) = store.connection_for_tests.execute(
            "SELECT record_id, first_seen_run, last_seen_run FROM record"
        ).fetchall()
        assert (first, last) == (run.run_id, run.run_id)


@pytest.mark.parametrize(
    "records",
    [
        [_known_record(5), _known_record(6, fields={"Remarks": float("nan")})],
        [_known_record(5), _known_record(6, status="gone")],
        [_known_record(5), _known_record(6, created_at="1 Dec")],
        [_known_record(5), _known_record(6, first_missed_run=99)],
    ],
    ids=["fields not JSON", "status", "time", "run that is not there"],
)
def test_records_that_cannot_all_be_kept_are_not_kept_at_all(
    tmp_path: Path, records: list[KnownRecord]
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)

        with pytest.raises(StoreError, match="cannot put records"):
            store.put_records(run.run_id, records)

        assert list(store.known_records()) == []


def test_records_are_not_put_for_a_run_that_has_ended_or_is_not_there(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        _end(store, run.run_id)

        with pytest.raises(StoreError, match="run 1 has ended"):
            store.put_records(run.run_id, [_known_record(5)])
        with pytest.raises(StoreError, match="there is no run 7"):
            store.put_records(7, [_known_record(5)])

        assert list(store.known_records()) == []


def test_files_are_put_read_back_and_replaced(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    held = _known_file(FILE_B, 3)
    to_fetch = _bare_file(FILE_A, 3, "c.pdf", listed=True, status=model.TO_FETCH)
    not_held = dataclasses.replace(
        _bare_file(FILE_C, 5, "b.pdf", listed=False, status=model.NOT_HELD),
        is_deleted=True,
    )
    with Store(path) as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])

        store.put_files(iter([held, to_fetch, not_held]))

    with Store(path) as store:
        assert list(store.known_files()) == [to_fetch, held, not_held]
        archived = dataclasses.replace(
            held,
            status=model.ARCHIVED,
            stored_name=None,
            place="archive/20261201T102030Z-1/3/a.pdf",
            listed=False,
        )
        store.put_files([archived])
        assert list(store.known_files(3)) == [to_fetch, archived]


@pytest.mark.parametrize(
    "bad",
    [
        _known_file(FILE_C, 9),
        _known_file(FILE_C, 3, status="lost"),
        _known_file(FILE_C, 3, sha256="ABC"),
        _known_file(FILE_C, 3, fetched_at="1 Dec"),
    ],
    ids=["record not known", "status", "hash", "time"],
)
def test_files_that_cannot_all_be_kept_are_not_kept_at_all(
    tmp_path: Path, bad: KnownFile
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3)])

        with pytest.raises(StoreError, match="cannot put files"):
            store.put_files([_known_file(FILE_A, 3), bad])

        assert list(store.known_files()) == []


def test_a_file_hash_is_set(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3)])
        store.put_files([_known_file(FILE_A, 3, bytes=None, sha256=None)])

        store.set_file_hash(3, FILE_A, bytes=7, sha256="cd" * 32)

        (known,) = store.known_files()
        assert (known.bytes, known.sha256) == (7, "cd" * 32)
        with pytest.raises(StoreError, match=f"there is no file {FILE_B} of record 3"):
            store.set_file_hash(3, FILE_B, bytes=7, sha256="cd" * 32)
        with pytest.raises(StoreError, match=f"there is no file {FILE_A} of record 5"):
            store.set_file_hash(5, FILE_A, bytes=7, sha256="cd" * 32)
        with pytest.raises(StoreError, match="cannot set the hash"):
            store.set_file_hash(3, FILE_A, bytes=7, sha256="not a hash")
        with pytest.raises(StoreError, match="cannot set the hash"):
            store.set_file_hash(3, FILE_A, bytes=-1, sha256="cd" * 32)
        (known,) = store.known_files()
        assert (known.bytes, known.sha256) == (7, "cd" * 32)


def test_the_held_files_without_a_hash_are_read_by_record(tmp_path: Path) -> None:
    ids = [f"{n}0000000-0000-0000-0000-000000000000" for n in range(1, 7)]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files(
            [
                _known_file(ids[0], 5, sha256=None),
                _known_file(ids[1], 3, sha256=None),
                _known_file(ids[2], 3),
                _known_file(ids[3], 3, sha256=None, status=model.TO_FETCH),
                _known_file(ids[4], 3, sha256=None, status=model.ARCHIVED),
                _known_file(ids[5], 3, sha256=None),
            ]
        )

        assert [known.file_id for known in store.files_without_hash()] == [
            ids[1],
            ids[5],
            ids[0],
        ]


def test_the_files_without_a_hash_may_be_hashed_while_they_are_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("geotech_extract.sync.store._PAGE", 2)
    ids = [f"{n}0000000-0000-0000-0000-000000000000" for n in range(1, 8)]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files(
            [
                _known_file(file_id, 3 + 2 * (n % 2), sha256=None)
                for n, file_id in enumerate(ids)
            ]
        )
        read = []

        for known in store.files_without_hash():
            read.append(known.file_id)
            store.set_file_hash(
                known.record_id, known.file_id, bytes=1, sha256="ef" * 32
            )

        assert sorted(read) == sorted(ids)
        assert len(read) == len(ids)
        assert list(store.files_without_hash()) == []


def _of_record_5(file_id: str, **changes: object) -> KnownFile:
    """A held file of record 5, under another name than ``_known_file`` gives."""
    return _known_file(
        file_id,
        5,
        listed_name="b.pdf",
        stored_name="b.pdf",
        place="mirror/5/b.pdf",
        **changes,
    )


def test_one_file_id_under_two_records_is_two_files_kept_and_hashed_apart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    of_3 = _known_file(FILE_A, 3, bytes=None, sha256=None)
    of_5 = _of_record_5(FILE_A, bytes=None, sha256=None)
    with Store(path) as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])

        store.put_files([of_5, of_3])

    with Store(path) as store:
        assert list(store.known_files()) == [of_3, of_5]
        assert list(store.known_files(5)) == [of_5]
        assert list(store.files_without_hash()) == [of_3, of_5]

        store.set_file_hash(5, FILE_A, bytes=9, sha256="cd" * 32)

        assert list(store.known_files()) == [
            of_3,
            dataclasses.replace(of_5, bytes=9, sha256="cd" * 32),
        ]
        assert list(store.files_without_hash()) == [of_3]

        store.set_file_hash(3, FILE_A, bytes=7, sha256="ef" * 32)

        assert list(store.known_files()) == [
            dataclasses.replace(of_3, bytes=7, sha256="ef" * 32),
            dataclasses.replace(of_5, bytes=9, sha256="cd" * 32),
        ]


def test_a_file_put_again_for_its_record_replaces_that_row_alone(
    tmp_path: Path,
) -> None:
    of_3 = _known_file(FILE_A, 3)
    of_5 = _of_record_5(FILE_A)
    again = dataclasses.replace(
        of_3, status=model.TO_FETCH, stored_name=None, place=None, listed_size=99
    )
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files([of_3, of_5])

        store.put_files([again])

        assert list(store.known_files()) == [again, of_5]


def test_the_files_without_a_hash_of_ids_under_two_records_are_read_by_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("geotech_extract.sync.store._PAGE", 2)
    ids = [f"{n}0000000-0000-0000-0000-000000000000" for n in range(1, 6)]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files(
            [_known_file(file_id, 3, sha256=None) for file_id in ids]
            + [_of_record_5(file_id, sha256=None) for file_id in ids]
        )
        read = []

        for known in store.files_without_hash():
            read.append((known.record_id, known.file_id))
            store.set_file_hash(
                known.record_id, known.file_id, bytes=1, sha256="ef" * 32
            )

        assert read == [(3, file_id) for file_id in ids] + [
            (5, file_id) for file_id in ids
        ]
        assert list(store.files_without_hash()) == []


def _plan(store: Store, run_id: int) -> list[Action]:
    actions = [
        Action(model.ARCHIVE, 3, FILE_C, "mirror/3/x.pdf", None, "no longer listed"),
        Action(model.RENAME, 3, FILE_B, "mirror/3/b.pdf", "mirror/3/x.pdf", "renamed"),
        Action(model.FETCH, 3, FILE_A, None, "mirror/3/a.pdf", "new file"),
        Action(model.MARK, 3, None, None, None, "new record"),
    ]
    store.set_actions(run_id, actions)
    return actions


def test_actions_are_marked_done_and_no_longer_pending(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        actions = _plan(store, run.run_id)
        _plan(store, other.run_id)
        assert store.pending_actions(run.run_id) == list(enumerate(actions, start=1))

        store.mark_actions_done(run.run_id, [2, 1], LATER)

    with Store(path) as store:
        assert store.pending_actions(run.run_id) == [(3, actions[2]), (4, actions[3])]
        assert store.actions(run.run_id) == actions
        assert len(store.pending_actions(other.run_id)) == 4
        assert store.connection_for_tests.execute(
            "SELECT seq, done_at FROM action WHERE run_id = ? ORDER BY seq",
            (run.run_id,),
        ).fetchall() == [(1, LATER), (2, LATER), (3, None), (4, None)]
        store.mark_actions_done(run.run_id, [], LATER)
        assert len(store.pending_actions(run.run_id)) == 2


def test_the_plan_is_read_with_whether_each_action_is_done(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=TYPES)
        other = store.begin_run(model.KIND_VERIFY, "1.2.3", NOW, types=TYPES)
        assert store.plan(run.run_id) == []
        assert store.pending_count(run.run_id) == 0
        actions = _plan(store, run.run_id)
        _plan(store, other.run_id)

        store.mark_actions_done(run.run_id, [3, 1], LATER)

        plan = store.plan(run.run_id)
        assert plan == [
            (seq, action, seq in (1, 3)) for seq, action in enumerate(actions, 1)
        ]
        assert [action for _, action, _ in plan] == store.actions(run.run_id)
        assert [(seq, a) for seq, a, done in plan if not done] == (
            store.pending_actions(run.run_id)
        )
        assert store.pending_count(run.run_id) == 2
        assert store.pending_count(other.run_id) == 4


@pytest.mark.parametrize(
    ("seqs", "now", "words"),
    [
        ([2, 9], LATER, "run 1 has no action 9"),
        ([2, 1], LATER, "action 1 of run 1 is done already"),
        ([2, 2], LATER, "action 2 of run 1 is done already"),
        ([2], "1 Dec", "cannot mark"),
    ],
    ids=["not in the plan", "done already", "twice", "time"],
)
def test_actions_that_cannot_all_be_marked_are_not_marked_at_all(
    tmp_path: Path, seqs: list[int], now: str, words: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        _plan(store, run.run_id)
        store.mark_actions_done(run.run_id, [1], LATER)

        with pytest.raises(StoreError, match=words):
            store.mark_actions_done(run.run_id, seqs, now)

        assert [seq for seq, _ in store.pending_actions(run.run_id)] == [2, 3, 4]


def test_actions_of_a_run_that_has_ended_are_not_marked(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        _plan(store, run.run_id)
        _end(store, run.run_id)

        with pytest.raises(StoreError, match="run 1 has ended"):
            store.mark_actions_done(run.run_id, [1], LATER)
        with pytest.raises(StoreError, match="there is no run 7"):
            store.mark_actions_done(7, [1], LATER)

        assert len(store.pending_actions(run.run_id)) == 4


# Rows put to the store's checks and not kept.


def _every_table(store: Store) -> dict[str, list[tuple[object, ...]]]:
    """Every row of every table of the store, the table's order aside."""
    connection = store.connection_for_tests
    tables = [
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
    ]
    assert {"record", "file", "run", "event", "action"} <= set(tables)
    return {
        table: sorted(connection.execute(f"SELECT * FROM {table}"), key=repr)
        for table in tables
    }


def _a_store(path: Path, *, holding: bool) -> tuple[Store, int]:
    """A store with an unfinished baseline; ``holding``: rows in every table
    the sync writes, a run ended before it among them."""
    store = Store(path)
    if holding:
        before = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(
            before.run_id, [_record(3, _listed_file(FILE_A, "a.pdf"))]
        )
        store.note_miss(before.run_id, 8, False)
        store.set_counts(before.run_id, before=1, after=1)
        store.put_records(before.run_id, [_known_record(3), _known_record(4)])
        store.put_files([_known_file(FILE_A, 3), _known_file(FILE_B, 4)])
        _plan(store, before.run_id)
        store.mark_actions_done(before.run_id, [1], LATER)
        store.add_event(before.run_id, "made up", "an event", now=NOW)
        store.add_request(1_700_000_000.5)
        store.set_not_before(1_700_000_300.5)
        _end(store, before.run_id)
    run = store.begin_run("baseline", "1.2.3", LATER, types=TYPES)
    return store, run.run_id


ROWS_THAT_PASS = (
    [
        _known_record(3, fields=_fields(3, Remarks="changed")),
        _known_record(5, status=model.NOT_LISTED, created_at=None),
        _known_record(6, created_at="0001-01-01T00:00:00Z"),
    ],
    [
        _known_file(FILE_A, 3, sha256=None),
        _known_file(FILE_C, 6),
        _bare_file(FILE_B, 6, "b.pdf", listed=True, status=model.TO_FETCH),
    ],
)
"""Records and files the store takes: record 3 is known already, if the store
holds rows; record 6 was created in the year 1."""


@pytest.mark.parametrize("holding", [False, True], ids=["empty", "holding rows"])
def test_rows_the_store_takes_pass_its_checks_and_nothing_is_kept(
    tmp_path: Path, holding: bool
) -> None:
    store, run_id = _a_store(tmp_path / "sync.sqlite", holding=holding)
    with store:
        before = _every_table(store)
        records, files = ROWS_THAT_PASS

        store.check_rows(run_id, iter(records), iter(files))

        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before
        # The rows that passed are the rows put_records and put_files keep.
        store.put_records(run_id, records)
        store.put_files(files)
        assert len(list(store.known_files())) == (4 if holding else 3)


_REFUSED = [
    (
        [_known_record(5), _known_record(6, created_at="1-01-01T00:00:00Z")],
        [],
        "record 6: CHECK constraint failed: created_at",
    ),
    (
        [_known_record(5), _known_record(6, fields={"Remarks": float("nan")})],
        [],
        "record 6: the fields of record 6 are not JSON",
    ),
    (
        [_known_record(5), _known_record(6, status="gone")],
        [],
        "record 6: CHECK constraint failed: status",
    ),
    (
        [_known_record(5), _known_record(6, first_missed_run=99)],
        [],
        "record 6: FOREIGN KEY constraint failed",
    ),
    (
        [_known_record(5), _known_record(6, type="")],
        [],
        "record 6: CHECK constraint failed: type",
    ),
    (
        [_known_record(5)],
        [_known_file(FILE_A, 5), _known_file(FILE_B, 9)],
        f"file {FILE_B} of record 9: FOREIGN KEY constraint failed",
    ),
    (
        [_known_record(5)],
        [_known_file(FILE_A, 5), _known_file(FILE_B, 5, held_modified_at="1 Dec")],
        f"file {FILE_B} of record 5: CHECK constraint failed: held_modified_at",
    ),
    (
        [_known_record(5)],
        [_known_file(FILE_A, 5), _known_file(FILE_B, 5, sha256="AB" * 32)],
        f"file {FILE_B} of record 5: CHECK constraint failed: sha256",
    ),
    (
        [_known_record(5)],
        [_known_file(FILE_A, 5), _known_file(FILE_B, 5, bytes=2**70)],
        f"file {FILE_B} of record 5: a value is one SQLite cannot hold",
    ),
    (
        [_known_record(5), _known_record(6, created_at="1 Dec")],
        [_known_file(FILE_B, 9)],
        "record 6: CHECK constraint failed: created_at",
    ),
]


@pytest.mark.parametrize("holding", [False, True], ids=["empty", "holding rows"])
@pytest.mark.parametrize(
    ("records", "files", "words"),
    _REFUSED,
    ids=[
        "a time of the year 1 unpadded",
        "fields not JSON",
        "status",
        "run that is not there",
        "type",
        "file of a record not known",
        "file's time",
        "hash",
        "a value SQLite cannot hold",
        "the first refused is named",
    ],
)
def test_rows_the_store_refuses_are_named_and_nothing_is_kept(
    tmp_path: Path,
    holding: bool,
    records: list[KnownRecord],
    files: list[KnownFile],
    words: str,
) -> None:
    store, run_id = _a_store(tmp_path / "sync.sqlite", holding=holding)
    with store:
        before = _every_table(store)

        with pytest.raises(RowRefused) as raised:
            store.check_rows(run_id, records, files)

        assert str(raised.value).startswith(f"the store refuses {words}")
        assert len(str(raised.value).splitlines()) == 1
        assert isinstance(raised.value, StoreError)
        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before
        # put_records and put_files, as the apply calls them, refuse them too.
        with pytest.raises(StoreError):
            store.put_records(run_id, records)
            store.put_files(files)


def test_rows_are_not_checked_for_a_run_that_has_ended_or_is_not_there(
    tmp_path: Path,
) -> None:
    store, run_id = _a_store(tmp_path / "sync.sqlite", holding=True)
    with store:
        _end(store, run_id)
        before = _every_table(store)

        for run, words in ((run_id, f"run {run_id} has ended"), (7, "no run 7")):
            with pytest.raises(StoreError, match=words) as raised:
                store.check_rows(run, [_known_record(5)], [])

            assert not isinstance(raised.value, RowRefused)
        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before


def test_rows_checked_while_another_holds_the_store_are_a_store_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    store, run_id = _a_store(path, holding=False)
    other = sqlite3.connect(path, isolation_level=None, timeout=0)
    with store:
        store.connection_for_tests.execute("PRAGMA busy_timeout = 0")
        other.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(StoreError, match="cannot check the rows") as raised:
                store.check_rows(run_id, [_known_record(5)], [])
        finally:
            other.execute("ROLLBACK")
            other.close()

        assert not isinstance(raised.value, RowRefused)
        assert not store.connection_for_tests.in_transaction


@pytest.mark.parametrize("holding", [False, True], ids=["empty", "holding rows"])
def test_rows_that_pass_the_checks_are_rows_settle_takes(
    tmp_path: Path, holding: bool
) -> None:
    store, run_id = _a_store(tmp_path / "sync.sqlite", holding=holding)
    records, files = ROWS_THAT_PASS
    with store:
        store.check_rows(run_id, records, files)

        for record in records:
            store.settle(
                run_id,
                [],
                LATER,
                record=record,
                files=[known for known in files if known.record_id == record.record_id],
            )

        known = {record.record_id: record for record in store.known_records()}
        assert [known[record.record_id] for record in records] == records
        held = {(each.record_id, each.file_id): each for each in store.known_files()}
        assert [held[each.record_id, each.file_id] for each in files] == files


@pytest.mark.parametrize(
    ("record", "words"),
    [
        (_known_record(6, first_seen_run=99), "record 6"),
        (_known_record(6, last_seen_run=99), "record 6"),
        (_known_record(3, status=model.NOT_LISTED, last_seen_run=99), "record 3"),
        (_known_record(3, status=model.NOT_LISTED, first_seen_run=99), "record 3"),
    ],
    ids=[
        "listed, first seen by no run",
        "listed, last seen by no run",
        "known, last seen by no run",
        "known, first seen by no run",
    ],
)
def test_seen_runs_settle_refuses_are_refused_by_the_checks_though_put_records_takes_them(
    tmp_path: Path, record: KnownRecord, words: str
) -> None:
    store, run_id = _a_store(tmp_path / "sync.sqlite", holding=True)
    with store:
        before = _every_table(store)

        with pytest.raises(RowRefused) as raised:
            store.check_rows(run_id, [record], [])

        assert str(raised.value) == (
            f"the store refuses {words}: FOREIGN KEY constraint failed"
        )
        assert _every_table(store) == before
        with pytest.raises(StoreError, match="FOREIGN KEY constraint failed"):
            store.settle(run_id, [], LATER, record=record)
        assert _every_table(store) == before
        # put_records writes the seen runs of the run, or keeps the row's own.
        store.put_records(run_id, [record])


# What SQLite refuses leaves the store in words of its own.

needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads and writes whatever the permissions say"
)


@needs_permissions
def test_a_store_in_a_folder_that_cannot_be_written_says_so(tmp_path: Path) -> None:
    folder = tmp_path / "state"
    folder.mkdir()
    path = folder / "sync.sqlite"
    Store(path).close()
    folder.chmod(0o555)
    try:
        with pytest.raises(StoreError) as raised:
            Store(path)
    finally:
        folder.chmod(0o755)

    assert "not a sync store" not in str(raised.value)
    assert "cannot be written" in str(raised.value)
    assert str(path) in str(raised.value)


@needs_permissions
def test_a_store_file_that_cannot_be_written_says_so(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    path.chmod(0o444)
    try:
        with (
            Store(path) as store,
            pytest.raises(StoreError, match="cannot be written") as raised,
        ):
            store.begin_run("run", "1.2.3", NOW, types=TYPES)
    finally:
        path.chmod(0o644)

    assert "readonly" in str(raised.value)


@needs_permissions
def test_a_store_file_that_cannot_be_read_says_so(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    path.chmod(0o000)
    try:
        with pytest.raises(StoreError) as raised:
            Store(path)
    finally:
        path.chmod(0o644)

    assert "not a sync store" not in str(raised.value)
    assert "cannot be read" in str(raised.value)


def test_a_damaged_store_says_so(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    Store(path).close()
    content = bytearray(path.read_bytes())
    # Page 1 holds the schema; the pages after it, the tables' rows.
    content[4096:] = b"\xff" * (len(content) - 4096)
    path.write_bytes(bytes(content))

    with pytest.raises(StoreError, match="damaged") as raised:
        Store(path)

    assert "not a sync store" not in str(raised.value)
    assert isinstance(raised.value.__cause__, sqlite3.DatabaseError)


READS = {
    "unfinished_run": lambda store: store.unfinished_run("run"),
    "counts": lambda store: store.counts(1),
    "events": lambda store: store.events(1),
    "has_event": lambda store: store.has_event(1, "listed"),
    "request_times": lambda store: store.request_times(0.0),
    "not_before": lambda store: store.not_before(),
    "last_listed_id": lambda store: store.last_listed_id(1),
    "listed_count": lambda store: store.listed_count(1),
    "listed_of_type": lambda store: store.listed_of_type(1),
    "listed_records": lambda store: list(store.listed_records(1)),
    "known_records": lambda store: list(store.known_records()),
    "known_files": lambda store: list(store.known_files()),
    "known_files of a record": lambda store: list(store.known_files(3)),
    "misses": lambda store: store.misses(1),
    "actions": lambda store: store.actions(1),
    "pending_actions": lambda store: store.pending_actions(1),
    "files_without_hash": lambda store: list(store.files_without_hash()),
    "fetched": lambda store: store.fetched(1),
    "records_to_check": lambda store: store.records_to_check(
        TYPES, after=0, uploads=False, limit=10
    ),
    "last_record_of": lambda store: store.last_record_of(1, "listed"),
}


@pytest.mark.parametrize("read", READS.values(), ids=READS.keys())
def test_a_read_sqlite_refuses_is_a_store_error(
    tmp_path: Path, read: Callable[[Store], object]
) -> None:
    store = Store(tmp_path / "sync.sqlite")
    store.connection_for_tests.close()

    with pytest.raises(StoreError, match="cannot read") as raised:
        read(store)

    assert isinstance(raised.value.__cause__, sqlite3.Error)


def test_a_write_sqlite_refuses_is_a_store_error(tmp_path: Path) -> None:
    store = Store(tmp_path / "sync.sqlite")
    store.connection_for_tests.close()

    with pytest.raises(StoreError, match="cannot record a request") as raised:
        store.add_request(1000.0)

    assert isinstance(raised.value.__cause__, sqlite3.Error)


_TOO_LARGE = 2**63
_NOT_UTF_8 = "a lone \udcff surrogate"
UNHOLDABLE = {
    "an event's record": lambda store: store.add_event(
        1, "k", "w", record_id=_TOO_LARGE, now=NOW
    ),
    "an event's words": lambda store: store.add_event(1, "k", _NOT_UTF_8, now=NOW),
    "a miss": lambda store: store.note_miss(1, _TOO_LARGE, answered=False),
    "a plan": lambda store: store.set_actions(
        1, [Action(model.MARK, 3, None, None, None, _NOT_UTF_8)]
    ),
    "a page's record": lambda store: store.add_listed_page(1, [_record(_TOO_LARGE)]),
    "a page's fields": lambda store: store.add_listed_page(
        1, [ListedRecord(3, "CPT", _fields(3, Remarks=_NOT_UTF_8), ())]
    ),
    "a run's kind": lambda store: store.unfinished_run(_NOT_UTF_8),
    "a run's counts": lambda store: store.counts(_TOO_LARGE),
    "a record's files": lambda store: list(store.known_files(_TOO_LARGE)),
    "a record put": lambda store: store.put_records(1, [_known_record(_TOO_LARGE)]),
    "a file put": lambda store: store.put_files([_known_file(_NOT_UTF_8, 3)]),
    "a hash": lambda store: store.set_file_hash(3, _NOT_UTF_8, bytes=1, sha256="ab"),
    "a mark": lambda store: store.mark_actions_done(1, [_TOO_LARGE], NOW),
    "a note's record": lambda store: store.note_fetched(1, _TOO_LARGE, FILE_A, FETCHED),
    "a note's etag": lambda store: store.note_fetched(
        1, 3, FILE_A, dataclasses.replace(FETCHED, etag=_NOT_UTF_8)
    ),
    "a note forgotten": lambda store: store.forget_fetched(1, 3, _NOT_UTF_8),
    "a settled mark": lambda store: store.settle(1, [_TOO_LARGE], NOW),
    "a settled record": lambda store: store.settle(
        1, [], NOW, record=_known_record(_TOO_LARGE)
    ),
    "a settled file": lambda store: store.settle(
        1, [], NOW, files=[_known_file(_NOT_UTF_8, 3)]
    ),
    "a sighting": lambda store: store.seen_by(_TOO_LARGE),
    "a check": lambda store: store.note_check(3, _NOT_UTF_8, at=NOW, etag=None),
    "a mark to fetch": lambda store: store.mark_to_fetch(_TOO_LARGE, FILE_A),
    "the records to check": lambda store: store.records_to_check(
        TYPES, after=_TOO_LARGE, uploads=False, limit=10
    ),
    "the last record": lambda store: store.last_record_of(1, _NOT_UTF_8),
    "listings cleared": lambda store: store.clear_listings(_TOO_LARGE),
}


@pytest.mark.parametrize("use", UNHOLDABLE.values(), ids=UNHOLDABLE.keys())
def test_a_value_sqlite_cannot_hold_is_a_store_error_and_nothing_is_kept(
    tmp_path: Path, use: Callable[[Store], object]
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        store.begin_run("run", "1.2.3", NOW, types=TYPES)

        with pytest.raises(StoreError, match="cannot hold") as raised:
            use(store)

        assert isinstance(raised.value.__cause__, (OverflowError, UnicodeEncodeError))
        assert store.events(1) == []
        assert store.misses(1) == {}
        assert store.actions(1) == []
        assert store.listed_count(1) == 0
        store.add_event(1, "k", "the store goes on", now=NOW)
        assert len(store.events(1)) == 1


# What a run fetched, the rows that settle a record, and what verify reads.

FETCHED = Fetched(
    bytes=1234, sha256="cd" * 32, etag='"0x8DC"', md5_checked=True, at=LATER
)
CHECKED = "2026-12-02T09:00:00Z"


def test_a_fetched_file_is_noted_read_back_and_replaced(tmp_path: Path) -> None:
    path = tmp_path / "sync.sqlite"
    empty = dataclasses.replace(FETCHED, bytes=0, md5_checked=False)
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("verify", "1.2.3", NOW, types=TYPES)
        assert store.fetched(run.run_id) == {}

        store.note_fetched(run.run_id, 5, FILE_A, FETCHED)
        store.note_fetched(run.run_id, 3, FILE_A, empty)
        store.note_fetched(other.run_id, 3, FILE_B, FETCHED)

    with Store(path) as store:
        fetched = store.fetched(run.run_id)
        assert fetched == {(3, FILE_A): empty, (5, FILE_A): FETCHED}
        assert fetched[5, FILE_A].md5_checked is True
        assert fetched[3, FILE_A].md5_checked is False
        assert list(fetched) == [(3, FILE_A), (5, FILE_A)]
        assert store.connection_for_tests.execute(
            "SELECT run_id, record_id, file_id, bytes, sha256, etag, md5_checked,"
            " fetched_at FROM staged WHERE run_id = ? ORDER BY record_id",
            (run.run_id,),
        ).fetchall() == [
            (run.run_id, 3, FILE_A, 0, "cd" * 32, '"0x8DC"', 0, LATER),
            (run.run_id, 5, FILE_A, 1234, "cd" * 32, '"0x8DC"', 1, LATER),
        ]

        again = Fetched(
            bytes=9, sha256="ef" * 32, etag='"0x9"', md5_checked=False, at=NOW
        )
        store.note_fetched(run.run_id, 5, FILE_A, again)

        assert store.fetched(run.run_id) == {(3, FILE_A): empty, (5, FILE_A): again}
        assert store.fetched(other.run_id) == {(3, FILE_B): FETCHED}
        assert store.fetched(7) == {}


@pytest.mark.parametrize(
    ("run_id", "fetched", "words"),
    [
        (1, dataclasses.replace(FETCHED, sha256="AB" * 32), "CHECK .*sha256"),
        (1, dataclasses.replace(FETCHED, bytes=-1), "CHECK .*bytes"),
        (1, dataclasses.replace(FETCHED, etag=""), "CHECK .*etag"),
        (1, dataclasses.replace(FETCHED, at="1 Dec"), "CHECK .*fetched_at"),
        (7, FETCHED, "there is no run 7"),
    ],
    ids=["hash", "length", "etag", "time", "no run"],
)
def test_a_note_the_store_refuses_leaves_the_one_it_had(
    tmp_path: Path, run_id: int, fetched: Fetched, words: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.note_fetched(run.run_id, 3, FILE_A, FETCHED)

        with pytest.raises(StoreError, match=words):
            store.note_fetched(run_id, 3, FILE_A, fetched)

        assert store.fetched(run.run_id) == {(3, FILE_A): FETCHED}


def test_a_note_is_forgotten_and_forgetting_one_not_there_is_no_fault(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("verify", "1.2.3", NOW, types=TYPES)
        store.note_fetched(run.run_id, 3, FILE_A, FETCHED)
        store.note_fetched(run.run_id, 3, FILE_B, FETCHED)
        store.note_fetched(run.run_id, 5, FILE_A, FETCHED)
        store.note_fetched(other.run_id, 3, FILE_A, FETCHED)

        store.forget_fetched(run.run_id, 3, FILE_A)

        assert store.fetched(run.run_id) == {(3, FILE_B): FETCHED, (5, FILE_A): FETCHED}
        assert store.fetched(other.run_id) == {(3, FILE_A): FETCHED}
        store.forget_fetched(run.run_id, 3, FILE_A)
        store.forget_fetched(run.run_id, 4, FILE_B)
        assert store.fetched(run.run_id) == {(3, FILE_B): FETCHED, (5, FILE_A): FETCHED}


_ENDED_WRITES = {
    "a note": lambda store, run_id: store.note_fetched(run_id, 3, FILE_B, FETCHED),
    "a note forgotten": lambda store, run_id: store.forget_fetched(run_id, 3, FILE_A),
    "a settlement of marks": lambda store, run_id: store.settle(run_id, [1], LATER),
    "a settlement of rows": lambda store, run_id: store.settle(
        run_id, [], LATER, record=_known_record(3), files=[_known_file(FILE_A, 3)]
    ),
    "a sighting": lambda store, run_id: store.seen_by(run_id),
}


@pytest.mark.parametrize("write", _ENDED_WRITES.values(), ids=_ENDED_WRITES.keys())
def test_a_run_that_has_ended_takes_no_note_settlement_or_sighting(
    tmp_path: Path, write: Callable[[Store, int], object]
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(run.run_id, [_record(3, _listed_file(FILE_A, "a.pdf"))])
        store.put_records(run.run_id, [_known_record(3, status=model.NOT_LISTED)])
        _plan(store, run.run_id)
        store.note_fetched(run.run_id, 3, FILE_A, FETCHED)
        _end(store, run.run_id)
        before = _every_table(store)

        with pytest.raises(StoreError, match="run 1 has ended"):
            write(store, run.run_id)
        with pytest.raises(StoreError, match="there is no run 7"):
            write(store, 7)

        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before


def _settling(path: Path) -> tuple[Store, int, int]:
    """A store that knows record 3 from an ended run, with its file ``FILE_C``,
    and an unfinished run with a plan of four actions on record 3."""
    store = Store(path)
    earlier = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
    store.put_records(earlier.run_id, [_known_record(3)])
    store.put_files([_known_file(FILE_C, 3)])
    store.end_run(earlier.run_id, model.DONE, NOW)
    run = store.begin_run("run", "1.2.3", LATER, types=TYPES)
    _plan(store, run.run_id)
    return store, earlier.run_id, run.run_id


def _pending(store: Store, run_id: int) -> list[int]:
    return [seq for seq, _ in store.pending_actions(run_id)]


def test_a_settlement_marks_its_actions_and_writes_its_rows_as_given(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    store, earlier, run_id = _settling(path)
    # Its seen runs as given (none), where put_records would keep the row's own.
    record = _known_record(3, fields=_fields(3, Remarks="changed"))
    fetched = _known_file(FILE_A, 3, origin="production", etag='"0x9"')
    to_fetch = _bare_file(FILE_B, 3, "b.pdf", listed=True, status=model.TO_FETCH)
    with store:
        store.settle(run_id, [1, 3], LATER, record=record, files=[fetched, to_fetch])

    with Store(path) as store:
        assert _pending(store, run_id) == [2, 4]
        assert store.connection_for_tests.execute(
            "SELECT seq, done_at FROM action WHERE run_id = ? AND done_at IS NOT NULL"
            " ORDER BY seq",
            (run_id,),
        ).fetchall() == [(1, LATER), (3, LATER)]
        assert list(store.known_records()) == [record]
        assert list(store.known_files()) == [fetched, to_fetch, _known_file(FILE_C, 3)]

        seen = dataclasses.replace(record, first_seen_run=earlier, last_seen_run=run_id)
        new = _known_record(
            9, status=model.NOT_LISTED, first_missed_run=run_id, last_seen_run=earlier
        )
        store.settle(run_id, [2], LATER, record=seen)
        store.settle(run_id, [], LATER, record=new, files=[_known_file(FILE_A, 9)])

        assert list(store.known_records()) == [seen, new]
        assert list(store.known_files(9)) == [_known_file(FILE_A, 9)]
        assert _pending(store, run_id) == [4]


def test_a_settlement_of_actions_alone_marks_them_and_writes_no_row(
    tmp_path: Path,
) -> None:
    store, _, run_id = _settling(tmp_path / "sync.sqlite")
    with store:
        before = _every_table(store)

        store.settle(run_id, [4, 2], LATER)

        assert _pending(store, run_id) == [1, 3]
        after = _every_table(store)
        assert {table: rows for table, rows in after.items() if table != "action"} == {
            table: rows for table, rows in before.items() if table != "action"
        }


@pytest.mark.parametrize(
    ("seqs", "now", "words"),
    [
        ([2, 9], LATER, "run 2 has no action 9"),
        ([2, 1], LATER, "action 1 of run 2 is done already"),
        ([2, 2], LATER, "action 2 of run 2 is done already"),
        ([2], "1 Dec", "cannot settle"),
    ],
    ids=["not in the plan", "done already", "twice", "time"],
)
def test_a_settlement_whose_actions_cannot_all_be_marked_writes_nothing(
    tmp_path: Path, seqs: list[int], now: str, words: str
) -> None:
    store, _, run_id = _settling(tmp_path / "sync.sqlite")
    with store:
        store.settle(run_id, [1], LATER)
        before = _every_table(store)

        with pytest.raises(StoreError, match=words):
            store.settle(
                run_id,
                seqs,
                now,
                record=_known_record(5),
                files=[_known_file(FILE_A, 5)],
            )

        assert _every_table(store) == before


def test_a_settlement_refused_at_its_last_file_leaves_no_mark_record_or_file(
    tmp_path: Path,
) -> None:
    store, _, run_id = _settling(tmp_path / "sync.sqlite")
    with store:
        before = _every_table(store)

        with pytest.raises(StoreError, match="cannot settle.*FOREIGN KEY"):
            store.settle(
                run_id,
                [1, 2, 3, 4],
                LATER,
                record=_known_record(5),
                files=[_known_file(FILE_A, 5), _known_file(FILE_B, 9)],
            )

        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before


class _Killed(BaseException):
    """A stop that no handler of the store catches, as a kill would be."""


@pytest.mark.parametrize("at", ["_record_values", "_file_values"])
def test_a_settlement_stopped_between_its_statements_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    store, _, run_id = _settling(tmp_path / "sync.sqlite")
    record = _known_record(5)
    files = [_known_file(FILE_A, 5)]

    def stop(*_: object) -> None:
        raise _Killed

    with store:
        before = _every_table(store)
        monkeypatch.setattr(f"geotech_extract.sync.store.{at}", stop)

        with pytest.raises(_Killed):
            store.settle(run_id, [1, 2], LATER, record=record, files=files)

        monkeypatch.undo()
        assert not store.connection_for_tests.in_transaction
        assert _every_table(store) == before
        store.settle(run_id, [1, 2], LATER, record=record, files=files)
        assert _pending(store, run_id) == [3, 4]
        assert list(store.known_files(5)) == files


_KILLED_IN_A_SETTLEMENT = """
import os
import pickle
import signal
import sys
from pathlib import Path

from geotech_extract.sync import store as store_module

path, name, nth, arguments = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
real = getattr(store_module, name)
calls = []


def killing(*args, **kwargs):
    calls.append(name)
    if len(calls) == nth:
        os.kill(os.getpid(), signal.SIGKILL)
    return real(*args, **kwargs)


setattr(store_module, name, killing)
run_id, seqs, now, record, files = pickle.loads(Path(arguments).read_bytes())
with store_module.Store(Path(path)) as store:
    store.settle(run_id, seqs, now, record=record, files=files)
"""
"""A process that settles a record and is killed (SIGKILL) at the n-th call of a
function of the store's module: after the marks (the record's values), after the
record (a file's values)."""


@pytest.mark.parametrize(
    ("name", "nth", "killed"),
    [
        ("_record_values", 1, True),
        ("_file_values", 1, True),
        ("_file_values", 2, True),
        ("_file_values", 3, False),
    ],
    ids=["after the marks", "after the record", "after a file", "not killed"],
)
def test_a_settlement_killed_in_its_process_is_there_whole_or_not_at_all(
    tmp_path: Path, name: str, nth: int, killed: bool
) -> None:
    path = tmp_path / "sync.sqlite"
    store, _, run_id = _settling(path)
    record = _known_record(5)
    files = [_known_file(FILE_A, 5), _known_file(FILE_B, 5)]
    with store:
        before = _every_table(store)
    arguments = tmp_path / "settle.pickle"
    arguments.write_bytes(pickle.dumps((run_id, [1, 2], LATER, record, files)))

    child = subprocess.run(
        [
            sys.executable,
            "-c",
            _KILLED_IN_A_SETTLEMENT,
            str(path),
            name,
            str(nth),
            str(arguments),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert child.returncode == (-signal.SIGKILL if killed else 0), child.stderr
    with Store(path) as store:
        if killed:
            assert _every_table(store) == before
            store.settle(run_id, [1, 2], LATER, record=record, files=files)
        assert _pending(store, run_id) == [3, 4]
        assert list(store.known_records())[-1] == record
        assert list(store.known_files(5)) == files


def test_seen_by_sets_the_runs_that_saw_the_known_records_of_its_listing(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        earlier = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(earlier.run_id, [_known_record(3), _known_record(4)])
        store.put_records(earlier.run_id, [_known_record(5, status=model.NOT_LISTED)])
        store.end_run(earlier.run_id, model.DONE, NOW)
        run = store.begin_run("run", "1.2.3", LATER, types=TYPES)
        other = store.begin_run("verify", "1.2.3", LATER, types=TYPES)
        store.add_listed_page(run.run_id, [_record(3), _record(5), _record(6)])
        store.add_listed_page(other.run_id, [_record(4)])

        assert store.seen_by(run.run_id) == 2

        assert store.connection_for_tests.execute(
            "SELECT record_id, status, first_seen_run, last_seen_run FROM record"
            " ORDER BY record_id"
        ).fetchall() == [
            (3, model.LISTED, earlier.run_id, run.run_id),
            (4, model.LISTED, earlier.run_id, earlier.run_id),
            (5, model.NOT_LISTED, run.run_id, run.run_id),
        ]
        assert store.seen_by(run.run_id) == 0
        assert len(list(store.known_records())) == 3


def test_a_check_is_noted_with_the_etag_given_or_the_one_the_file_had(
    tmp_path: Path,
) -> None:
    checked = _known_file(FILE_A, 3)
    never = _known_file(FILE_B, 3, etag=None, checked_at=None)
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files([checked, never, _of_record_5(FILE_A)])

        store.note_check(3, FILE_A, at=CHECKED, etag=None)
        store.note_check(3, FILE_B, at=CHECKED, etag='"0x9"')

        assert list(store.known_files()) == [
            dataclasses.replace(checked, checked_at=CHECKED),
            dataclasses.replace(never, checked_at=CHECKED, etag='"0x9"'),
            _of_record_5(FILE_A),
        ]
        with pytest.raises(StoreError, match=f"there is no file {FILE_C} of record 3"):
            store.note_check(3, FILE_C, at=CHECKED, etag=None)
        with pytest.raises(StoreError, match="cannot note the check"):
            store.note_check(3, FILE_A, at="1 Dec", etag=None)
        with pytest.raises(StoreError, match="cannot note the check"):
            store.note_check(3, FILE_A, at=LATER, etag="")
        assert [known.checked_at for known in store.known_files(3)] == [CHECKED] * 2


def test_a_file_marked_to_fetch_keeps_its_copy(tmp_path: Path) -> None:
    held = _known_file(FILE_A, 3)
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, [_known_record(3), _known_record(5)])
        store.put_files([held, _of_record_5(FILE_A)])

        store.mark_to_fetch(3, FILE_A)

        (marked, other) = store.known_files()
        assert marked == dataclasses.replace(held, status=model.TO_FETCH)
        assert (marked.place, marked.bytes, marked.sha256) == (
            "mirror/3/a.pdf",
            1234,
            "ab" * 32,
        )
        assert other == _of_record_5(FILE_A)
        with pytest.raises(StoreError, match=f"there is no file {FILE_B} of record 3"):
            store.mark_to_fetch(3, FILE_B)
        with pytest.raises(StoreError, match=f"there is no file {FILE_A} of record 4"):
            store.mark_to_fetch(4, FILE_A)


def test_the_records_to_check_are_listed_of_the_types_with_a_held_file_never_checked(
    tmp_path: Path,
) -> None:
    never = {"checked_at": None, "etag": None}
    upload = {"checked_at": LATER, "etag": None}
    ids = [f"{n}0000000-0000-0000-0000-000000000000" for n in range(1, 10)]
    records = [
        _known_record(3),
        _known_record(4),
        _known_record(5),
        _known_record(6, type="BH"),
        _known_record(7, status=model.NOT_LISTED),
        _known_record(8),
        _known_record(9, type="SCPT"),
        _known_record(10),
        _known_record(11),
    ]
    files = [
        _known_file(ids[0], 3, **never),
        _known_file(ids[1], 4),
        _known_file(ids[2], 5, **upload),
        _known_file(ids[3], 6, **never),
        _known_file(ids[4], 7, **never),
        _known_file(ids[5], 8, status=model.TO_FETCH, **never),
        _known_file(ids[6], 8, status=model.ARCHIVED, **never),
        _known_file(ids[7], 9, **never),
        _known_file(ids[0], 10),
        _known_file(ids[8], 10, **never),
    ]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.put_records(run.run_id, records)
        store.put_files(files)

        def check(*types: str, after: int = 0, uploads: bool = False, limit: int = 100):
            return store.records_to_check(
                types, after=after, uploads=uploads, limit=limit
            )

        assert check("CPT") == [3, 10]
        assert check("CPT", uploads=True) == [3, 5, 10]
        assert check("CPT", "SCPT") == [3, 9, 10]
        assert check("BH", "CPT", "SCPT", uploads=True) == [3, 5, 6, 9, 10]
        assert check("CPT", after=3) == [10]
        assert check("CPT", after=3, uploads=True, limit=1) == [5]
        assert check("CPT", limit=1) == [3]
        assert check("CPT", after=10) == []
        assert check("CPT", limit=0) == []
        # SQLite reads a LIMIT below 0 as none at all.
        assert check("CPT", limit=-1) == []
        assert check() == []


def test_the_last_record_of_a_kind_of_event_is_the_highest_id(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("verify", "1.2.3", NOW, types=TYPES)
        other = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        for record_id in (5, 12, 3):
            store.add_event(
                run.run_id, "record checked", "", record_id=record_id, now=NOW
            )
        store.add_event(run.run_id, "record checked", "no record", now=NOW)
        store.add_event(run.run_id, "fetched", "", record_id=40, now=NOW)
        store.add_event(other.run_id, "record checked", "", record_id=99, now=NOW)

        assert store.last_record_of(run.run_id, "record checked") == 12
        assert store.last_record_of(run.run_id, "fetched") == 40
        assert store.last_record_of(run.run_id, "listed") is None
        assert store.last_record_of(other.run_id, "fetched") is None
        assert store.last_record_of(7, "record checked") is None


def _events_to_count(store: Store) -> tuple[int, int]:
    run = store.begin_run("verify", "1.2.3", NOW, types=TYPES)
    other = store.begin_run("run", "1.2.3", NOW, types=TYPES)
    for record_id, file_id in [(1, "a"), (1, "a"), (1, "b"), (2, "a"), (2, None)]:
        store.add_event(
            run.run_id,
            "blob not had",
            "",
            record_id=record_id,
            file_id=file_id,
            now=NOW,
        )
    for record_id in (1, 2, 2):
        store.add_event(run.run_id, "record checked", "", record_id=record_id, now=NOW)
    store.add_event(run.run_id, "taken up", "", now=NOW)
    store.add_event(run.run_id, "taken up", "again", now=NOW)
    store.add_event(other.run_id, "record checked", "", record_id=9, now=NOW)
    return run.run_id, other.run_id


def test_event_counts_count_each_record_and_file_once(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run_id, other_id = _events_to_count(store)

        assert store.event_counts(run_id) == {
            "blob not had": (5, 4),
            "record checked": (3, 2),
            "taken up": (2, 1),
        }
        assert store.event_counts(other_id) == {"record checked": (1, 1)}
        assert store.event_counts(7) == {}


def test_records_of_events_count_each_record_once_over_kinds(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run_id, other_id = _events_to_count(store)

        assert store.records_of_events(run_id, ["blob not had", "record checked"]) == 2
        assert store.records_of_events(run_id, ["taken up"]) == 0
        assert store.records_of_events(run_id, []) == 0
        assert store.records_of_events(other_id, ["record checked"]) == 1


def test_stream_events_yields_all_but_some_kinds_in_order(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run_id, _ = _events_to_count(store)

        streamed = store.stream_events(run_id, leaving_out=["blob not had"])
        assert iter(streamed) is streamed
        kinds = [(kind, record_id, words) for _, kind, record_id, _, words in streamed]
        assert kinds == [
            ("record checked", 1, ""),
            ("record checked", 2, ""),
            ("record checked", 2, ""),
            ("taken up", None, ""),
            ("taken up", None, "again"),
        ]
        assert list(store.stream_events(run_id)) == store.events(run_id)


def test_events_of_some_kinds_are_those_of_all_of_those_kinds_in_order(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run_id, other_id = _events_to_count(store)
        every = store.events(run_id)

        for kinds in (["taken up"], ["record checked", "taken up"], [], ["none"]):
            assert store.events(run_id, kinds) == [
                event for event in every if event[1] in kinds
            ]
        assert store.events(run_id, None) == every
        assert store.events(other_id, ["taken up"]) == []


def test_the_last_event_of_some_kinds_is_the_one_added_last(tmp_path: Path) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run_id, other_id = _events_to_count(store)

        assert store.last_event(run_id, ["taken up"]) == (
            NOW,
            "taken up",
            None,
            None,
            "again",
        )
        assert store.last_event(run_id, ["blob not had", "record checked"]) == (
            NOW,
            "record checked",
            2,
            None,
            "",
        )
        assert store.last_event(run_id, ["none"]) is None
        assert store.last_event(run_id, []) is None
        assert store.last_event(other_id, ["taken up"]) is None


def _listed_by_run(store: Store) -> dict[str, list[tuple[int, int]]]:
    connection = store.connection_for_tests
    return {
        table: connection.execute(
            f"SELECT run_id, count(*) FROM {table} GROUP BY run_id ORDER BY run_id"
        ).fetchall()
        for table in ("listed_record", "listed_file")
    }


def test_the_listings_of_ended_runs_are_cleared_but_the_one_kept_and_an_unfinished_one(
    tmp_path: Path,
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        first = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.add_listed_page(
            first.run_id,
            [_record(3, _listed_file(FILE_A, "a.pdf")), _record(4)],
        )
        store.put_records(first.run_id, [_known_record(3)])
        store.note_miss(first.run_id, 8, answered=False)
        _plan(store, first.run_id)
        store.note_fetched(first.run_id, 3, FILE_A, FETCHED)
        _end(store, first.run_id)
        kept = store.begin_run("run", "1.2.3", LATER, types=TYPES)
        store.add_listed_page(
            kept.run_id,
            [_record(3, _listed_file(FILE_A, "a.pdf"), _listed_file(FILE_B, "b.pdf"))],
        )
        _end(store, kept.run_id)
        unfinished = store.begin_run("baseline", "1.2.3", LATER, types=TYPES)
        store.add_listed_page(
            unfinished.run_id, [_record(5, _listed_file(FILE_C, "c"))]
        )
        listing_of_kept = list(store.listed_records(kept.run_id))
        listing_of_unfinished = list(store.listed_records(unfinished.run_id))
        others = {
            table: rows
            for table, rows in _every_table(store).items()
            if not table.startswith("listed_")
        }

        assert store.clear_listings(keep=kept.run_id) == 2

        assert _listed_by_run(store) == {
            "listed_record": [(kept.run_id, 1), (unfinished.run_id, 1)],
            "listed_file": [(kept.run_id, 2), (unfinished.run_id, 1)],
        }
        assert list(store.listed_records(first.run_id)) == []
        assert list(store.listed_records(kept.run_id)) == listing_of_kept
        assert list(store.listed_records(unfinished.run_id)) == listing_of_unfinished
        assert {
            table: rows
            for table, rows in _every_table(store).items()
            if not table.startswith("listed_")
        } == others
        assert store.clear_listings(keep=kept.run_id) == 0

        _end(store, unfinished.run_id)
        assert store.clear_listings(keep=unfinished.run_id) == 1
        assert _listed_by_run(store) == {
            "listed_record": [(unfinished.run_id, 1)],
            "listed_file": [(unfinished.run_id, 1)],
        }


# The schema's versions.


def _version_1_store(path: Path, *, version: int = 1) -> None:
    """A store made by version 1's own statements, as gex before version 2 left
    one, with a row in every table; ``version``: the version it says it is of."""
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("BEGIN")
        for statement in _VERSION_1_SCHEMA:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO store_info (schema_version) VALUES (?)", (version,)
        )
        connection.execute("COMMIT")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO run (kind, package_version, started_at, ended_at, phase,"
            " count_before, count_after, note, types) VALUES ('run', '1.2.3', ?, ?,"
            " 'done', 3, 4, 'a note', '[\"CPT\"]')",
            (NOW, LATER),
        )
        connection.execute(
            "INSERT INTO run (kind, package_version, started_at, phase, note, types)"
            " VALUES ('run', '1.2.3', ?, 'plan', '', '[\"CPT\"]')",
            (LATER,),
        )
        connection.execute(
            "INSERT INTO event (run_id, at, kind, record_id, file_id, words)"
            " VALUES (1, ?, 'listed', 3, ?, 'some words')",
            (NOW, FILE_A),
        )
        connection.execute("INSERT INTO request (at) VALUES (1700000000.5)")
        connection.execute(
            "INSERT INTO hold_off (one, not_before) VALUES (1, 1700000300.5)"
        )
        connection.execute(
            "INSERT INTO listed_record (run_id, record_id, type, fields)"
            " VALUES (1, 3, 'CPT', ?)",
            (json.dumps(_fields(3)),),
        )
        connection.execute(
            "INSERT INTO listed_file (run_id, record_id, position, file_id, entry_id,"
            " name, original_name, size, created_on, last_modified_on, is_deleted)"
            " VALUES (1, 3, 0, ?, 'an entry', 'a.pdf', 'original a.pdf', 1234,"
            " '2024-11-22T01:02:03.45', '2025-01-02T03:04:05', 0)",
            (FILE_A,),
        )
        connection.execute(
            "INSERT INTO record (record_id, type, fields, created_at, status,"
            " first_seen_run, last_seen_run, first_missed_run)"
            " VALUES (3, 'CPT', ?, ?, 'listed', 1, 1, NULL)",
            (json.dumps(_fields(3)), NOW),
        )
        connection.execute(
            "INSERT INTO file (file_id, record_id, listed_name, original_name,"
            " listed_size, created_on, last_modified_on, is_deleted, listed,"
            " stored_name, status, bytes, sha256, etag, fetched_at, origin,"
            " held_modified_at, checked_at, place) VALUES (?, 3, 'a.pdf',"
            " 'original a.pdf', 1234, '2024-11-22T01:02:03.45', '2025-01-02T03:04:05',"
            " 0, 1, 'a.pdf', 'held', 1234, ?, '\"0x8D\"', ?, 'production', ?, ?,"
            " 'mirror/3/a.pdf')",
            (FILE_A, "ab" * 32, NOW, NOW, LATER),
        )
        connection.execute(
            "INSERT INTO miss (run_id, record_id, answered) VALUES (1, 8, 1)"
        )
        connection.execute(
            "INSERT INTO action (run_id, seq, kind, record_id, file_id, source, target,"
            " reason, done_at) VALUES (2, 1, 'fetch', 3, ?, NULL, 'mirror/3/b.pdf',"
            " 'new file', NULL)",
            (FILE_B,),
        )
        connection.execute("COMMIT")
    finally:
        connection.close()


def _rows_of(path: Path) -> dict[str, list[tuple[object, ...]]]:
    """Every row of every table of a store, read by a connection of its own."""
    connection = sqlite3.connect(path)
    try:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        return {
            table: sorted(connection.execute(f"SELECT * FROM {table}"), key=repr)
            for (table,) in tables
        }
    finally:
        connection.close()


def _statements_of(path: Path) -> list[tuple[str, str, str]]:
    """What made each table and index of a store: its kind, name and statement."""
    connection = sqlite3.connect(path)
    try:
        return connection.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY name"
        ).fetchall()
    finally:
        connection.close()


def test_schema_version_2_is_version_1_and_the_table_staged() -> None:
    assert SCHEMA_VERSION == schema.SCHEMA_VERSION == 2
    assert set(schema.MIGRATIONS) == set(range(1, SCHEMA_VERSION))
    (staged,) = schema.MIGRATIONS[1]
    assert staged.startswith("CREATE TABLE staged (")
    assert schema.SCHEMA == (*_VERSION_1_SCHEMA, staged)


def test_a_store_of_version_1_is_brought_to_version_2_with_every_row_kept(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "sync.sqlite"
    _version_1_store(path)
    rows = _rows_of(path)
    statements = _statements_of(path)
    assert set(rows) == {
        "store_info",
        "run",
        "sqlite_sequence",
        "event",
        "request",
        "hold_off",
        "listed_record",
        "listed_file",
        "record",
        "file",
        "miss",
        "action",
    }
    assert all(rows.values())
    made = tmp_path / "made.sqlite"
    Store(made).close()

    with (
        caplog.at_level(logging.INFO, logger="geotech_extract.sync.store"),
        Store(path) as store,
    ):
        connection = store.connection_for_tests
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA synchronous").fetchone() == (2,)
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert store.fetched(2) == {}
        store.note_fetched(2, 3, FILE_B, FETCHED)
        assert store.fetched(2) == {(3, FILE_B): FETCHED}
        store.forget_fetched(2, 3, FILE_B)

    assert [
        each.getMessage()
        for each in caplog.records
        if "schema version" in each.getMessage()
    ] == [f"brought the sync store {path} from schema version 1 to 2"]
    assert _rows_of(path) == {**rows, "store_info": [(2,)], "staged": []}
    # No table was made again; the table staged is as a new store has it.
    assert [each for each in _statements_of(path) if each[1] != "staged"] == statements
    assert _statements_of(path) == _statements_of(made)


def _cut_off_by_sqlite() -> dict[int, object]:
    return {1: (*schema.MIGRATIONS[1], "INSERT INTO no_such_table VALUES (1)")}


def _cut_off_by_a_stop() -> dict[int, object]:
    def statements() -> Iterator[str]:
        yield from schema.MIGRATIONS[1]
        raise _Killed

    return {1: statements()}


@pytest.mark.parametrize(
    ("cut_off", "raised", "words"),
    [
        (
            _cut_off_by_sqlite,
            StoreError,
            "cannot bring the sync store .* to schema version 2: no such table",
        ),
        (_cut_off_by_a_stop, _Killed, None),
    ],
    ids=["refused by SQLite", "stopped"],
)
def test_a_migration_cut_off_leaves_a_sound_store_of_version_1_that_migrates_next_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut_off: Callable[[], dict[int, object]],
    raised: type[BaseException],
    words: str | None,
) -> None:
    path = tmp_path / "sync.sqlite"
    _version_1_store(path)
    rows = _rows_of(path)
    statements = _statements_of(path)
    monkeypatch.setattr("geotech_extract.sync.store.MIGRATIONS", cut_off())

    with pytest.raises(raised, match=words):
        Store(path)

    monkeypatch.undo()
    assert _rows_of(path) == rows
    assert _statements_of(path) == statements
    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
    with Store(path) as store:
        assert store.fetched(2) == {}
    assert _rows_of(path) == {**rows, "store_info": [(2,)], "staged": []}


def test_a_store_another_brought_to_version_2_first_is_not_brought_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "sync.sqlite"
    _version_1_store(path)
    read = Store._version
    found: list[int] = []

    def read_then_another_brings_it(store: Store) -> int:
        version = read(store)
        if not found:
            # Another process takes the store between this one's first read of
            # its version and the transaction that would bring it.
            other = sqlite3.connect(path, isolation_level=None)
            other.execute("BEGIN IMMEDIATE")
            for statement in schema.MIGRATIONS[1]:
                other.execute(statement)
            other.execute("UPDATE store_info SET schema_version = 2")
            other.execute(
                "INSERT INTO staged (run_id, record_id, file_id, bytes, sha256, etag,"
                " md5_checked, fetched_at) VALUES (2, 3, ?, 1234, ?, '\"0x8DC\"', 1, ?)",
                (FILE_B, "cd" * 32, LATER),
            )
            other.execute("COMMIT")
            other.close()
        found.append(version)
        return version

    monkeypatch.setattr(Store, "_version", read_then_another_brings_it)

    with (
        caplog.at_level(logging.INFO, logger="geotech_extract.sync.store"),
        Store(path) as store,
    ):
        assert store.fetched(2) == {(3, FILE_B): FETCHED}

    assert found == [1, 2]
    assert not [
        each for each in caplog.records if "schema version" in each.getMessage()
    ]


def test_a_store_of_version_2_is_opened_as_it_is_and_nothing_is_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "sync.sqlite"
    with Store(path) as store:
        run = store.begin_run("run", "1.2.3", NOW, types=TYPES)
        store.note_fetched(run.run_id, 3, FILE_A, FETCHED)
    rows = _rows_of(path)
    statements = _statements_of(path)
    watcher = sqlite3.connect(path)
    try:
        (version_before,) = watcher.execute("PRAGMA data_version").fetchone()

        with (
            caplog.at_level(logging.DEBUG, logger="geotech_extract.sync.store"),
            Store(path) as store,
        ):
            assert store.fetched(run.run_id) == {(3, FILE_A): FETCHED}

        (version_after,) = watcher.execute("PRAGMA data_version").fetchone()
    finally:
        watcher.close()
    # Another connection's commit changes data_version: none was made.
    assert version_after == version_before
    assert not [
        each for each in caplog.records if "schema version" in each.getMessage()
    ]
    assert _rows_of(path) == rows
    assert _statements_of(path) == statements


@pytest.mark.parametrize("version", [0, 3, 4, -1])
def test_a_store_of_a_version_this_gex_does_not_know_is_refused_and_left_as_it_was(
    tmp_path: Path, version: int
) -> None:
    path = tmp_path / "sync.sqlite"
    _version_1_store(path, version=version)
    rows = _rows_of(path)
    statements = _statements_of(path)

    with pytest.raises(
        StoreError, match=f"is a sync store of schema version {version};"
    ):
        Store(path)

    assert _rows_of(path) == rows
    assert _statements_of(path) == statements


# The statements that made a store of schema version 1, as schema.SCHEMA gave them
# before version 2, kept as text: a store made by them is one gex left before
# version 2, whatever the schema becomes.
_VERSION_1_SCHEMA = (
    """CREATE TABLE store_info (
    schema_version INTEGER NOT NULL CHECK (typeof(schema_version) = 'integer')
)""",
    """CREATE TABLE run (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('run', 'baseline', 'verify')),
    package_version TEXT NOT NULL CHECK (typeof(package_version) = 'text' AND length(package_version) > 0),
    started_at TEXT NOT NULL CHECK (typeof(started_at) = 'text' AND started_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    ended_at TEXT CHECK (ended_at IS NULL OR (typeof(ended_at) = 'text' AND ended_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    phase TEXT NOT NULL CHECK (phase IN ('list', 'compare', 'plan', 'fetch', 'apply', 'catalog', 'planned', 'done', 'stopped')),
    count_before INTEGER CHECK (count_before IS NULL OR (typeof(count_before) = 'integer' AND count_before >= 0)),
    count_after INTEGER CHECK (count_after IS NULL OR (typeof(count_after) = 'integer' AND count_after >= 0)),
    note TEXT NOT NULL CHECK (typeof(note) = 'text'),
    types TEXT NOT NULL CHECK (typeof(types) = 'text' AND json_valid(types) AND json_type(types) = 'array'),
    CHECK ((ended_at IS NULL) = (phase IN ('list', 'compare', 'plan', 'fetch', 'apply', 'catalog')))
)""",
    "CREATE UNIQUE INDEX run_unfinished_of_kind ON run (kind) WHERE ended_at IS NULL",
    """CREATE TABLE event (
    event_id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    at TEXT NOT NULL CHECK (typeof(at) = 'text' AND at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
    kind TEXT NOT NULL CHECK (typeof(kind) = 'text' AND length(kind) > 0),
    record_id INTEGER CHECK (record_id IS NULL OR (typeof(record_id) = 'integer')),
    file_id TEXT CHECK (file_id IS NULL OR (typeof(file_id) = 'text' AND length(file_id) > 0)),
    words TEXT NOT NULL CHECK (typeof(words) = 'text')
)""",
    "CREATE INDEX event_of_run ON event (run_id)",
    """CREATE TABLE request (
    at REAL NOT NULL CHECK (typeof(at) = 'real')
)""",
    "CREATE INDEX request_at ON request (at)",
    """CREATE TABLE hold_off (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    not_before REAL NOT NULL CHECK (typeof(not_before) = 'real')
)""",
    """CREATE TABLE listed_record (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer' AND record_id >= 1),
    type TEXT NOT NULL CHECK (typeof(type) = 'text' AND length(type) > 0),
    fields TEXT NOT NULL CHECK (typeof(fields) = 'text' AND json_valid(fields)),
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID""",
    """CREATE TABLE listed_file (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer'),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    position INTEGER NOT NULL CHECK (typeof(position) = 'integer' AND position >= 0),
    file_id TEXT NOT NULL CHECK (typeof(file_id) = 'text' AND length(file_id) > 0),
    entry_id TEXT CHECK (entry_id IS NULL OR (typeof(entry_id) = 'text' AND length(entry_id) > 0)),
    name TEXT NOT NULL CHECK (typeof(name) = 'text'),
    original_name TEXT CHECK (original_name IS NULL OR (typeof(original_name) = 'text')),
    size INTEGER CHECK (size IS NULL OR (typeof(size) = 'integer')),
    created_on TEXT CHECK (created_on IS NULL OR (typeof(created_on) = 'text')),
    last_modified_on TEXT CHECK (last_modified_on IS NULL OR (typeof(last_modified_on) = 'text')),
    is_deleted INTEGER NOT NULL CHECK (is_deleted IN (0, 1)),
    PRIMARY KEY (run_id, record_id, position),
    FOREIGN KEY (run_id, record_id) REFERENCES listed_record (run_id, record_id)
) WITHOUT ROWID""",
    """CREATE TABLE record (
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer' AND record_id >= 1),
    type TEXT NOT NULL CHECK (typeof(type) = 'text' AND length(type) > 0),
    fields TEXT NOT NULL CHECK (typeof(fields) = 'text' AND json_valid(fields)),
    created_at TEXT CHECK (created_at IS NULL OR (typeof(created_at) = 'text' AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    status TEXT NOT NULL CHECK (status IN ('listed', 'not listed')),
    first_seen_run INTEGER CHECK (first_seen_run IS NULL OR (typeof(first_seen_run) = 'integer')) REFERENCES run (run_id),
    last_seen_run INTEGER CHECK (last_seen_run IS NULL OR (typeof(last_seen_run) = 'integer')) REFERENCES run (run_id),
    first_missed_run INTEGER CHECK (first_missed_run IS NULL OR (typeof(first_missed_run) = 'integer')) REFERENCES run (run_id),
    PRIMARY KEY (record_id)
) WITHOUT ROWID""",
    """CREATE TABLE file (
    file_id TEXT NOT NULL CHECK (typeof(file_id) = 'text' AND length(file_id) > 0),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer') REFERENCES record (record_id),
    listed_name TEXT NOT NULL CHECK (typeof(listed_name) = 'text'),
    original_name TEXT CHECK (original_name IS NULL OR (typeof(original_name) = 'text')),
    listed_size INTEGER CHECK (listed_size IS NULL OR (typeof(listed_size) = 'integer')),
    created_on TEXT CHECK (created_on IS NULL OR (typeof(created_on) = 'text')),
    last_modified_on TEXT CHECK (last_modified_on IS NULL OR (typeof(last_modified_on) = 'text')),
    is_deleted INTEGER NOT NULL CHECK (is_deleted IN (0, 1)),
    listed INTEGER NOT NULL CHECK (listed IN (0, 1)),
    stored_name TEXT CHECK (stored_name IS NULL OR (typeof(stored_name) = 'text' AND length(stored_name) > 0)),
    status TEXT NOT NULL CHECK (status IN ('held', 'to fetch', 'archived', 'not held')),
    bytes INTEGER CHECK (bytes IS NULL OR (typeof(bytes) = 'integer' AND bytes >= 0)),
    sha256 TEXT CHECK (sha256 IS NULL OR (typeof(sha256) = 'text' AND length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*')),
    etag TEXT CHECK (etag IS NULL OR (typeof(etag) = 'text' AND length(etag) > 0)),
    fetched_at TEXT CHECK (fetched_at IS NULL OR (typeof(fetched_at) = 'text' AND fetched_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    origin TEXT CHECK (origin IS NULL OR (typeof(origin) = 'text' AND length(origin) > 0)),
    held_modified_at TEXT CHECK (held_modified_at IS NULL OR (typeof(held_modified_at) = 'text' AND held_modified_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    checked_at TEXT CHECK (checked_at IS NULL OR (typeof(checked_at) = 'text' AND checked_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    place TEXT CHECK (place IS NULL OR (typeof(place) = 'text' AND length(place) > 0)),
    PRIMARY KEY (record_id, file_id)
) WITHOUT ROWID""",
    """CREATE TABLE miss (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    answered INTEGER NOT NULL CHECK (answered IN (0, 1)),
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID""",
    """CREATE TABLE action (
    run_id INTEGER NOT NULL CHECK (typeof(run_id) = 'integer') REFERENCES run (run_id),
    seq INTEGER NOT NULL CHECK (typeof(seq) = 'integer' AND seq >= 1),
    kind TEXT NOT NULL CHECK (kind IN ('archive', 'rename', 'fetch', 'mark')),
    record_id INTEGER NOT NULL CHECK (typeof(record_id) = 'integer'),
    file_id TEXT CHECK (file_id IS NULL OR (typeof(file_id) = 'text' AND length(file_id) > 0)),
    source TEXT CHECK (source IS NULL OR (typeof(source) = 'text' AND length(source) > 0)),
    target TEXT CHECK (target IS NULL OR (typeof(target) = 'text' AND length(target) > 0)),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(reason) > 0),
    done_at TEXT CHECK (done_at IS NULL OR (typeof(done_at) = 'text' AND done_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')),
    PRIMARY KEY (run_id, seq)
) WITHOUT ROWID""",
)
