import dataclasses
import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from geotech_extract.credentials import get_secret
from geotech_extract.sync import model
from geotech_extract.sync.model import (
    Action,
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
        (model.APPLY, model.PLAN),
        (model.APPLY, model.LIST),
        (model.APPLY, model.FETCH),
        (model.CATALOG, model.APPLY),
        (model.CATALOG, model.COMPARE),
    ],
)
def test_a_run_that_reached_apply_is_not_taken_back(
    tmp_path: Path, reached: str, back: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_phase(run.run_id, model.APPLY)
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
        for phase in (model.APPLY, model.APPLY, model.CATALOG, model.CATALOG):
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


@pytest.mark.parametrize("phase", [model.APPLY, model.CATALOG])
def test_a_plan_is_not_replaced_once_carrying_it_out_has_begun(
    tmp_path: Path, phase: str
) -> None:
    actions = [Action(model.MARK, 3, None, None, None, "new record")]
    with Store(tmp_path / "sync.sqlite") as store:
        run = store.begin_run("baseline", "1.2.3", NOW, types=TYPES)
        store.set_actions(run.run_id, actions)
        store.set_phase(run.run_id, model.FETCH)
        store.set_actions(run.run_id, actions * 2)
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


@pytest.mark.parametrize(
    "statement",
    [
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
