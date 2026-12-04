import contextlib
import dataclasses
import io
import json
import logging
import re
from collections import Counter
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.credentials import MissingSecretError
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.logs import RedactingFormatter
from geotech_extract.sync import common, model
from geotech_extract.sync import plan as sync_plan
from geotech_extract.sync import run as sync_run
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.listing import parse_record
from geotech_extract.sync.model import Action
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Response
from geotech_extract.workspace import Workspace
from tests.sync import prepared
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    record,
)

TYPES = ("CPT",)
DAY = 24 * 3600


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def _utc(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rows(files: tuple[int, ...] = (2, 2, 2)) -> list[dict[str, Any]]:
    """Records 1 to 3 of a configured type with ``files`` files each, and record
    4 of another type with a file of its own."""
    rows = [
        record(
            number,
            "CPT",
            files=[
                file_entry(file_id(1000 * number + k), f"made-up {number} part {k}.pdf")
                for k in range(count)
            ],
        )
        for number, count in enumerate(files, start=1)
    ]
    rows.append(
        record(
            len(files) + 1,
            "BH",
            files=[file_entry(file_id(999_999), "made-up borehole.pdf")],
        )
    )
    return rows


@dataclass
class Site:
    """A workspace whose source's root is in a test's folder, and a made-up API."""

    workspace: Workspace
    config: RunConfig
    layout: SourceLayout
    fake: FakeNzgd
    time: FakeTime

    def run(self, *, plan_only: bool = True, allow_large_plan: bool = False) -> None:
        sync_run.run(
            self.workspace,
            self.config,
            plan_only=plan_only,
            allow_large_plan=allow_large_plan,
            transport=self.fake,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def runs(self) -> list[tuple[int, str, str]]:
        with Store(self.layout.store) as store:
            return store.connection_for_tests.execute(
                "SELECT run_id, phase, note FROM run ORDER BY run_id"
            ).fetchall()

    def events(self, run_id: int) -> list[str]:
        with Store(self.layout.store) as store:
            return [kind for _, kind, _, _, _ in store.events(run_id)]

    def run_dir(self) -> Path:
        with Store(self.layout.store) as store:
            run_id, started_at = store.connection_for_tests.execute(
                "SELECT run_id, started_at FROM run ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
        return self.layout.run_dir(model.run_name(started_at, run_id))

    def report(self) -> str:
        return (self.run_dir() / "report.txt").read_text(encoding="utf-8")

    def plan(self) -> list[Action]:
        return sync_plan.read_plan(self.run_dir() / "plan.tsv")


def _site(
    tmp_path: Path,
    rows: list[dict[str, Any]],
    *,
    source: str = "nzgd",
    options: dict[str, Any] | None = None,
    key: str = KEY,
) -> Site:
    root = tmp_path / "data"
    root.mkdir()
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    config = RunConfig(
        source=source,
        source_options={"root": str(root), "types": list(TYPES)}
        if options is None
        else options,
        parameters={},
        context={},
    )
    return Site(
        workspace,
        config,
        SourceLayout(root / "nzgd"),
        FakeNzgd(rows, key=key),
        FakeTime(),
    )


def _flat(text: str) -> str:
    """The text with each run of white space, line breaks included, one space."""
    return " ".join(text.split())


def _kinds(actions: list[Action]) -> Counter[tuple[str, str]]:
    return Counter((action.kind, action.reason) for action in actions)


# A plan-only run.


def test_a_first_run_plans_every_record_and_file_and_changes_nothing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows())

    site.run()

    actions = site.plan()
    assert _kinds(actions) == {
        (model.MARK, "new record"): 4,
        (model.FETCH, "new file"): 6,
    }
    with Store(site.layout.store) as store:
        assert store.actions(1) == actions
    report = _flat(site.report())
    assert site.run_dir().name in report
    assert "6 fetch: new file" in report
    assert "4 mark: new record" in report
    assert "max_fetched_files 1000" in report
    assert "Safeguards: none is tripped" in report
    assert "would be stopped" not in report
    assert "NZGD counted 4 records before the listing and 4 after" in report
    assert list(site.layout.mirror.iterdir()) == []
    assert site.runs() == [(1, model.PLANNED, "")]


def test_a_plan_of_1001_files_to_fetch_would_be_stopped(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows((334, 334, 333)))

    site.run()

    assert _kinds(site.plan())[(model.FETCH, "new file")] == 1001
    report = _flat(site.report())
    assert (
        "this plan would be stopped: files to fetch: 1001, more than the limit of"
        " 1000" in report
    )
    assert "none is tripped" not in report
    assert list(site.layout.mirror.iterdir()) == []
    assert site.runs() == [(1, model.PLANNED, "")]


def test_the_limits_of_the_configuration_are_those_applied(tmp_path: Path) -> None:
    site = _site(
        tmp_path,
        _rows(),
        options={
            "root": str(tmp_path / "data"),
            "types": list(TYPES),
            "sync": {"max_fetched_files": 5},
        },
    )

    site.run()

    report = _flat(site.report())
    assert "max_fetched_files 5" in report
    assert "files to fetch: 6, more than the limit of 5" in report


def test_a_store_that_holds_what_is_listed_gives_an_empty_plan(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows())
    site.layout.create()
    with Store(site.layout.store) as store:
        prepared.hold(
            store,
            *(parse_record(row, TYPES) for row in site.fake.records),
            mirror=site.layout.mirror,
        )
    held = sorted(path for path in site.layout.mirror.rglob("*") if path.is_file())

    site.run()

    assert site.plan() == []
    assert "no actions" in site.report()
    assert (
        sorted(path for path in site.layout.mirror.rglob("*") if path.is_file()) == held
    )
    assert site.runs() == [(1, model.PLANNED, "")]


def test_a_file_id_listed_by_two_records_is_fetched_and_counted_for_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = file_id(77)
    rows = [
        record(1, "CPT", files=[file_entry(shared, "made-up a.pdf", FileSize=1000)]),
        record(
            2,
            "CPT",
            files=[
                file_entry(shared, "made-up b.pdf", FileSize=234),
                file_entry(shared, "made-up b again.pdf", FileSize=5000),
            ],
        ),
    ]
    site = _site(tmp_path, rows)
    monkeypatch.setattr(
        "geotech_extract.sync.run.shutil.disk_usage",
        lambda _: SimpleNamespace(free=0),
    )

    site.run()

    assert [
        (action.kind, action.record_id, action.file_id, action.target)
        for action in site.plan()
        if action.kind == model.FETCH
    ] == [
        (model.FETCH, 1, shared, "mirror/1/made-up a.pdf"),
        (model.FETCH, 2, shared, "mirror/2/made-up b.pdf"),
    ]
    # Each record's copy counts, by the record's first entry of the id.
    assert "twice the 1234 bytes it fetches" in _flat(site.report())


def test_a_file_id_listed_deleted_then_live_is_fetched_and_counted_by_its_live_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = file_id(77)
    rows = [
        record(
            1, "CPT", files=[file_entry(file_id(1), "made-up a.pdf", FileSize=1000)]
        ),
        record(
            2,
            "CPT",
            files=[
                file_entry(shared, "made-up b.pdf", FileSize=234, IsDeleted=True),
                file_entry(shared, "made-up b again.pdf", FileSize=5000),
            ],
        ),
    ]
    site = _site(tmp_path, rows)
    monkeypatch.setattr(
        "geotech_extract.sync.run.shutil.disk_usage",
        lambda _: SimpleNamespace(free=0),
    )

    site.run()

    assert [
        (action.kind, action.record_id, action.file_id, action.target)
        for action in site.plan()
        if action.kind == model.FETCH
    ] == [
        (model.FETCH, 1, file_id(1), "mirror/1/made-up a.pdf"),
        (model.FETCH, 2, shared, "mirror/2/made-up b again.pdf"),
    ]
    assert "twice the 6000 bytes it fetches" in _flat(site.report())


def test_a_run_stopped_in_the_listing_is_taken_up_where_it_stopped(
    tmp_path: Path,
) -> None:
    # 120 records: pages after 0, 50, 100 and 120 (empty).
    site = _site(tmp_path, _rows() + [record(n, "BH") for n in range(5, 121)])
    # Request 1 is the count, 2 and 3 the first two pages; the third fails.
    for n in range(4, 14):
        site.fake.fail(n)

    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.run()

    assert site.runs() == [(1, model.LIST, "")]
    assert site.events(1) == ["stopped"]
    asked = len(site.fake.requests)

    site.run()

    again = [
        int(request.query["$filter"].removeprefix("Id gt "))
        for request in site.fake.requests[asked:]
        if request.path == "/Investigation"
    ]
    assert again == [100, 120]
    assert site.fake.pages_asked() == [0, 50, *[100] * 10, 100, 120]
    assert site.runs() == [(1, model.PLANNED, "")]
    assert site.events(1) == ["stopped", "taken up", "listing resumed", "listed"]
    assert _kinds(site.plan()) == {
        (model.MARK, "new record"): 120,
        (model.FETCH, "new file"): 6,
    }
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "stopped in phase list" in log
    report = _flat(site.report())
    assert "stopped: in phase list, FailuresInARow:" in report
    assert "10 failures in a row" in report


def test_a_run_stopped_in_the_comparison_asks_only_the_records_not_yet_asked(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(1, "CPT")])
    site.layout.create()
    with Store(site.layout.store) as store:
        for record_id in (2, 3):
            prepared.add_known_record(store, record_id)
    # 1 count, 2 and 3 pages, 4 count, 5 record 2; record 3 fails ten times.
    for n in range(6, 16):
        site.fake.fail(n)

    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.run()

    assert site.runs() == [(1, model.COMPARE, "")]
    asked = len(site.fake.requests)

    site.run()

    assert [request.path for request in site.fake.requests[asked:]] == [
        "/Investigation/3"
    ]
    assert site.runs() == [(1, model.PLANNED, "")]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {2: False, 3: False}
    assert _kinds(site.plan()) == {
        (model.MARK, "new record"): 1,
        (model.MARK, "record first missed"): 2,
    }


def test_a_run_stopped_in_the_plan_makes_it_again_and_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, _rows())
    real = sync_plan.write_plan

    def full_disk(path: Path, actions: list[Action]) -> None:
        raise OSError("made up: the disk is full")

    monkeypatch.setattr(sync_plan, "write_plan", full_disk)
    with pytest.raises(OSError, match="the disk is full"):
        site.run()
    assert site.runs() == [(1, model.PLAN, "")]
    asked = len(site.fake.requests)
    monkeypatch.setattr(sync_plan, "write_plan", real)

    site.run()

    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.PLANNED, "")]
    assert len(site.plan()) == 10
    assert site.events(1) == ["listed", "stopped", "taken up"]


@pytest.mark.parametrize(("age", "abandoned"), [(DAY, True), (DAY - 1, False)])
def test_an_unfinished_run_is_taken_up_within_a_day_and_abandoned_after(
    tmp_path: Path, age: int, abandoned: bool
) -> None:
    site = _site(tmp_path, _rows())
    site.layout.create()
    with Store(site.layout.store) as store:
        store.begin_run(model.KIND_RUN, "1.2.3", _utc(START - age), types=TYPES)

    site.run()

    if abandoned:
        assert site.runs() == [
            (1, model.STOPPED, "abandoned"),
            (2, model.PLANNED, ""),
        ]
        assert site.events(2)[0] == "abandoned run"
        log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
        assert "was not taken up after 24 hours: ended as abandoned" in log
    else:
        assert site.runs() == [(1, model.PLANNED, "")]
        assert site.events(1)[0] == "taken up"


def _with_types(site: Site, *types: str) -> None:
    site.config = dataclasses.replace(
        site.config, source_options={**site.config.source_options, "types": list(types)}
    )


def test_a_run_unfinished_under_other_types_is_ended_and_a_new_one_begun(
    tmp_path: Path,
) -> None:
    # The reviewer's probe: 60 held records; a run with the wrong types is
    # stopped after its first page, and the next, with the right types, is
    # begun ten minutes later.
    rows = [
        record(n, "CPT", files=[file_entry(file_id(n), f"made-up {n}.pdf")])
        for n in range(1, 61)
    ]
    site = _site(tmp_path, rows)
    site.layout.create()
    with Store(site.layout.store) as store:
        prepared.hold(
            store,
            *(parse_record(row, TYPES) for row in rows),
            mirror=site.layout.mirror,
        )
    _with_types(site, "BH")
    # Request 1 is the count, 2 the first page; the second page fails.
    for n in range(3, 13):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.run()
    assert site.runs() == [(1, model.LIST, "")]
    _with_types(site, *TYPES)
    site.time.now += 600

    site.run()

    assert site.runs() == [
        (1, model.STOPPED, "the configured types changed"),
        (2, model.PLANNED, ""),
    ]
    assert site.events(2)[0] == "types changed"
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "the configured types are now CPT" in log
    assert site.plan() == []
    assert "Safeguards: none is tripped" in _flat(site.report())
    with Store(site.layout.store) as store:
        assert store.connection_for_tests.execute(
            "SELECT types FROM run ORDER BY run_id"
        ).fetchall() == [('["BH"]',), ('["CPT"]',)]


ADOPTION_LEFT = (
    "This store holds an unfinished adoption (gex sync baseline) begun by"
    " geotech_extract 1.2.3; that command has been removed (CHANGELOG.md, under"
    " Removed, says where to find the last version that had it)"
)
"""What an unfinished baseline of a store is, in the words of a refusal (its run
begun by version 1.2.3)."""
ADOPTION_WAYS = (
    "with that version, gex sync baseline --apply carries out its plan, once a"
    " dry run has made it, or goes on with it; or gex sync baseline --abandon"
    " ends it, while its folder has not moved"
)
"""The ways on, with the version that began it."""


def test_a_run_is_refused_while_a_baseline_is_unfinished(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows())
    site.layout.create()
    with Store(site.layout.store) as store:
        baseline = store.begin_run(
            model.KIND_BASELINE, "1.2.3", _utc(START - 60), types=TYPES
        )

    with pytest.raises(
        SyncStop, match=f"baseline {baseline.name} has not ended"
    ) as raised:
        site.run()

    assert str(raised.value) == (
        f"the baseline {baseline.name} has not ended (it is at phase list); a run"
        " waits for it, since both write the plan and, later, the mirror; nothing"
        " was asked. " + ADOPTION_LEFT + ": " + ADOPTION_WAYS
    )
    assert site.fake.requests == []
    assert site.runs() == [(1, model.LIST, "")]
    with hold(site.layout.lock, shared=False, holder="after"):
        pass


@pytest.mark.parametrize("unfinished", [model.KIND_RUN, model.KIND_BASELINE])
def test_a_verify_waits_for_a_run_and_for_a_baseline(
    tmp_path: Path, unfinished: str
) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        other = store.begin_run(unfinished, "1.2.3", _utc(START), types=TYPES)

        with pytest.raises(SyncStop) as raised:
            common.refuse_while_another_waits(store, model.KIND_VERIFY)

    words = str(raised.value)
    assert f"{other.name} has not ended" in words
    assert "a verify waits for it" in words
    assert "nothing was asked" in words


@pytest.mark.parametrize("kind", [model.KIND_RUN, model.KIND_VERIFY])
def test_nothing_waits_for_a_verify(tmp_path: Path, kind: str) -> None:
    with Store(tmp_path / "sync.sqlite") as store:
        store.begin_run(model.KIND_VERIFY, "1.2.3", _utc(START), types=TYPES)

        common.refuse_while_another_waits(store, kind)


# Known records that the listing lacks.

LISTING_OF_NOTHING = {
    1: b"0",
    2: json.dumps({"value": []}).encode(),
    3: b"0",
}
"""An API that counts nothing and lists nothing: requests 1 to 3 of a run."""


def _knowing(site: Site, record_ids: range) -> None:
    """Make the site's store know records as listed, in one transaction."""
    site.layout.create()
    with Store(site.layout.store) as store:
        connection = store.connection_for_tests
        connection.execute("BEGIN")
        for record_id in record_ids:
            prepared.add_known_record(store, record_id)
        connection.execute("COMMIT")


@pytest.mark.parametrize("allow_large_plan", [False, True])
def test_more_records_missing_than_the_limit_stop_the_run_before_any_is_asked(
    tmp_path: Path, allow_large_plan: bool
) -> None:
    # The reviewer's first probe: an API that counts and lists nothing, and
    # a store that knows 1,000 records. With --plan-only the flag changes
    # nothing.
    site = _site(tmp_path, [])
    _knowing(site, range(1, 1001))

    with pytest.raises(SyncStop) as raised:
        site.run(allow_large_plan=allow_large_plan)

    words = _flat(str(raised.value))
    assert "1000 known records are missing from the listing" in words
    assert "more than the limit of 20 (source.sync.max_records_gone)" in words
    assert "none was asked for" in words
    assert "raise source.sync.max_records_gone" in words
    assert "--allow-large-plan" not in words
    assert [request.path for request in site.fake.requests] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert "run 20251124T160000Z-1 is ended" in words
    assert site.runs() == [
        (
            1,
            model.STOPPED,
            (
                "1000 known records were missing from the listing, more than the"
                " limit of 20: the listing is in doubt"
            ),
        )
    ]
    assert site.events(1) == ["listed", "stopped"]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {}


def test_a_run_ended_for_too_many_missing_records_is_followed_by_a_new_listing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [])
    _knowing(site, range(1, 26))
    with pytest.raises(SyncStop, match="25 known records are missing"):
        site.run()
    asked = len(site.fake.requests)
    note = (
        "25 known records were missing from the listing, more than the limit of"
        " 20: the listing is in doubt"
    )
    assert site.runs() == [(1, model.STOPPED, note)]
    site.config = dataclasses.replace(
        site.config,
        source_options={**site.config.source_options, "sync": {"max_records_gone": 25}},
    )

    site.run()

    again = [request.path for request in site.fake.requests[asked:]]
    assert again[:3] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert len(again) == 3 + 25
    assert site.runs() == [(1, model.STOPPED, note), (2, model.PLANNED, "")]
    assert site.events(2)[0] == "new listing"
    assert _kinds(site.plan()) == {(model.MARK, "record first missed"): 25}
    report = _flat(site.report())
    assert (
        "new listing: run 20251124T160000Z-1 was ended as stopped ("
        + note
        + "); this run lists the source again"
    ) in report


def test_as_many_records_missing_as_the_limit_are_asked_for(tmp_path: Path) -> None:
    site = _site(tmp_path, [])
    _knowing(site, range(1, 21))

    site.run()

    assert len(site.fake.requests) == 3 + 20
    assert _kinds(site.plan()) == {(model.MARK, "record first missed"): 20}


@pytest.mark.parametrize("allow_large_plan", [False, True])
def test_missing_records_that_answer_are_kept_and_named_among_the_safeguards(
    tmp_path: Path, allow_large_plan: bool
) -> None:
    # The reviewer's second probe: the known records all still answer. A
    # plan-only run keeps them and names them; the flag changes nothing.
    site = _site(tmp_path, [record(n, "BH") for n in range(1, 6)])
    for n, body in LISTING_OF_NOTHING.items():
        site.fake.answer(n, 200, body=body)
    _knowing(site, range(1, 6))

    site.run(allow_large_plan=allow_large_plan)

    assert [request.path for request in site.fake.requests[3:]] == [
        f"/Investigation/{n}" for n in range(1, 6)
    ]
    assert site.runs() == [(1, model.PLANNED, "")]
    assert site.events(1) == ["listed", *["answers but is not listed"] * 5]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {n: True for n in range(1, 6)}
    assert site.plan() == []
    report = site.report()
    assert (
        "this plan would be stopped: known records missing from the listing that"
        " answer when asked for directly: 5 (1, 2, 3, 4, 5); the listing may be"
        " wrong" in _flat(report)
    )
    flag = "--allow-large-plan was given; with --plan-only it changes nothing.\n"
    assert (flag in report) is allow_large_plan
    (tmp_path / "unflagged").mkdir()
    unflagged = _site(tmp_path / "unflagged", [record(n, "BH") for n in range(1, 6)])
    for n, body in LISTING_OF_NOTHING.items():
        unflagged.fake.answer(n, 200, body=body)
    _knowing(unflagged, range(1, 6))
    unflagged.run()
    assert unflagged.plan() == site.plan()
    assert _times_aside(report.replace(flag, "")) == _times_aside(
        unflagged.report().replace(str(unflagged.run_dir()), str(site.run_dir()))
    )


@pytest.mark.parametrize("status", [401, 403])
def test_a_missing_record_refused_while_the_count_answers_is_kept_and_named(
    tmp_path: Path, status: int
) -> None:
    # The review's sync-data 4: one record missing from the listing that the
    # API refuses when asked for directly, while the key lists and counts;
    # beside it one that answers. Each is named apart, and only the one that
    # answers trips the safeguard of records that answer (fix round 1, R1).
    site = _site(tmp_path, [record(n, "BH") for n in range(1, 3)])
    for n, body in LISTING_OF_NOTHING.items():
        site.fake.answer(n, 200, body=body)
    site.fake.answer(4, status)  # record 1, asked for directly
    _knowing(site, range(1, 3))

    site.run()

    assert [request.path for request in site.fake.requests[3:]] == [
        "/Investigation/1",
        "/Investigation/$count",
        "/Investigation/2",
    ]
    assert site.runs() == [(1, model.PLANNED, "")]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {1: True, 2: True}
        events = [
            (kind, record_id, words)
            for _, kind, record_id, _, words in store.events(1)
            if kind in (common.EVENT_ANSWERS_UNLISTED, common.EVENT_REFUSED_UNLISTED)
        ]
    assert [(kind, record_id) for kind, record_id, _ in events] == [
        (common.EVENT_REFUSED_UNLISTED, 1),
        (common.EVENT_ANSWERS_UNLISTED, 2),
    ]
    assert (
        f"asked for directly it is refused ({status}) while the key is accepted"
        " (the count answers)" in events[0][2]
    )
    assert "refused" not in events[1][2]
    assert site.plan() == []
    report = site.report()
    assert (
        "this plan would be stopped: known records missing from the listing that"
        " answer when asked for directly: 1 (2); the listing may be wrong"
        in _flat(report)
    )
    assert "Records refused but not listed, the key accepted (1):\n  1\n" in report


def _times_aside(text: str) -> str:
    return re.sub(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z", "<time>", text)


def test_an_api_with_no_records_and_a_store_that_knows_none_plans_nothing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [])

    site.run()

    assert [request.path for request in site.fake.requests] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert site.plan() == []
    assert site.runs() == [(1, model.PLANNED, "")]
    report = _flat(site.report())
    assert "NZGD counted 0 records before the listing and 0 after" in report
    assert "this plan would be stopped: no record of type CPT is listed" in report


def test_the_report_counts_the_listed_records_of_each_configured_type(
    tmp_path: Path,
) -> None:
    # The reviewer's probe: a configured type that lists nothing gave a plan
    # of marks, no fetch, and no word.
    site = _site(
        tmp_path,
        _rows(),
        options={"root": str(tmp_path / "data"), "types": ["SCP", "CPT"]},
    )

    site.run()

    report = _flat(site.report())
    assert "Listed records of each configured type: SCP 0, CPT 3." in report
    assert "Safeguards: 1 tripped." in report
    assert "this plan would be stopped: no record of type SCP is listed" in report


def test_a_name_that_cannot_be_stored_is_planned_under_its_id(
    tmp_path: Path,
) -> None:
    # The security review's L3: it no longer stops every run.
    site = _site(tmp_path, [record(1, "CPT", files=[file_entry(file_id(1), "???")])])

    site.run()

    assert site.runs() == [(1, model.PLANNED, "")]
    fetches = [a.target for a in site.plan() if a.kind == model.FETCH]
    assert fetches == [f"mirror/1/{file_id(1)}"]


def test_a_name_that_cannot_be_given_even_by_its_id_stops_the_run(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(1, "CPT", files=[file_entry("????????", "§§")])])

    with pytest.raises(UnstorableName):
        site.run()

    assert site.runs() == [(1, model.COMPARE, "")]
    assert site.events(1) == ["listed", "stopped"]


def test_the_report_names_the_records_no_longer_listed_and_first_missed(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows())
    site.layout.create()
    with Store(site.layout.store) as store:
        prepared.hold(
            store,
            *(parse_record(row, TYPES) for row in site.fake.records),
            mirror=site.layout.mirror,
        )
        before = prepared.ended_run(store)
        prepared.add_known_record(store, 7, first_missed_run=before)
        prepared.add_known_record(store, 8)
        prepared.add_known_record(store, 9)

    site.run()

    report = site.report()
    assert "Records no longer listed (1):\n  7\n" in report
    assert "Records first missed (2):\n  8, 9\n" in report


def test_the_report_says_when_allow_large_plan_was_given(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows())

    site.run(allow_large_plan=True)

    assert "--allow-large-plan was given" in _flat(site.report())
    assert site.runs() == [(1, model.PLANNED, "")]


def test_the_report_does_not_mention_allow_large_plan_unless_given(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows())

    site.run()

    assert "--allow-large-plan" not in site.report()


def test_one_line_on_standard_output_names_the_plan_and_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path, _rows())

    site.run()

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert site.run_dir().name in lines[0]
    assert "10 actions" in lines[0]
    assert str(site.run_dir() / "plan.tsv") in lines[0]
    assert str(site.run_dir() / "report.txt") in lines[0]


@pytest.mark.parametrize("level", [logging.WARNING, logging.ERROR])
def test_the_runs_log_has_its_info_lines_whatever_the_caller_set(
    tmp_path: Path, level: int
) -> None:
    logger = logging.getLogger("geotech_extract.sync")
    before = logger.level
    handlers = list(logger.handlers)
    logger.setLevel(level)
    try:
        site = _site(tmp_path, _rows())
        site.run()
        assert logger.level == level
    finally:
        logger.setLevel(before)

    assert logger.handlers == handlers
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert " INFO geotech_extract.sync.listing: listing the records of NZGD" in log
    assert "wrote a plan of 10 actions" in log
    assert " DEBUG " not in log


def test_the_runs_log_has_no_debug_lines_and_the_callers_debug_stays(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="geotech_extract.sync")
    site = _site(tmp_path, _rows())

    site.run()

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert " DEBUG " not in log
    assert "listing the records of NZGD" in log
    assert any(record.levelno == logging.DEBUG for record in caplog.records)
    assert logging.getLogger("geotech_extract.sync").level == logging.DEBUG


def test_the_run_logs_to_its_folder_and_takes_its_handler_away(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    logger = logging.getLogger("geotech_extract.sync")
    handlers = list(logger.handlers)
    site = _site(tmp_path, _rows())

    site.run()

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "listing the records of NZGD" in log
    assert "wrote a plan of 10 actions" in log
    assert logger.handlers == handlers


# What a run leaves, and how it stops.


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every entry under a folder by its relative path: a file's bytes, or
    None for a folder."""
    return {
        str(path.relative_to(folder)): None if path.is_dir() else path.read_bytes()
        for path in sorted(folder.rglob("*"))
    }


def _known_rows(store_path: Path) -> list[list[tuple[object, ...]]]:
    """Every row of the tables record and file."""
    with Store(store_path) as store:
        connection = store.connection_for_tests
        return [
            connection.execute("SELECT * FROM record ORDER BY record_id").fetchall(),
            connection.execute(
                "SELECT * FROM file ORDER BY record_id, file_id"
            ).fetchall(),
        ]


def test_a_plan_only_run_leaves_the_mirror_and_what_is_known_as_they_were(
    tmp_path: Path,
) -> None:
    rows = _rows()
    site = _site(tmp_path, rows)
    site.layout.create()
    with Store(site.layout.store) as store:
        prepared.hold(
            store,
            *(parse_record(row, TYPES) for row in rows),
            mirror=site.layout.mirror,
        )
        prepared.add_known_record(store, 9)
    prepared.put(site.layout.mirror, "1/stray.pdf")
    prepared.put(site.layout.mirror, "loose.txt", b"made up, loose")
    rows[0]["Remarks"] = "changed at the source"
    rows[1]["Files"][0]["FileSize"] = 99
    del rows[2]["Files"][1]
    before = _tree(site.layout.mirror), _known_rows(site.layout.store)

    site.run()

    assert {action.kind for action in site.plan()} == {
        model.FETCH,
        model.ARCHIVE,
        model.MARK,
    }
    assert (_tree(site.layout.mirror), _known_rows(site.layout.store)) == before


@dataclass
class _Interrupting:
    """An answer whose body is cut short by an interrupt (Ctrl-C)."""

    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)

    def read(self, size: int = -1) -> bytes:
        raise KeyboardInterrupt


def test_an_interrupt_in_the_middle_of_a_page_reaches_the_caller_unchanged(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows() + [record(n, "BH") for n in range(5, 121)])

    class Interrupted(FakeNzgd):
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            answer = super().open(method, url, headers, timeout)
            # Request 1 is the count, 2 the first page; the second page is cut.
            if len(self.requests) == 3:
                return contextlib.nullcontext(_Interrupting())
            return answer

    site.fake = Interrupted(site.fake.records)
    logger = logging.getLogger("geotech_extract.sync")
    handlers, level = list(logger.handlers), logger.level

    with pytest.raises(KeyboardInterrupt) as raised:
        site.run()

    assert type(raised.value) is KeyboardInterrupt
    assert site.runs() == [(1, model.LIST, "")]
    assert site.events(1) == ["stopped"]
    with Store(site.layout.store) as store:
        assert store.listed_count(1) == 50
    assert (logger.handlers, logger.level) == (handlers, level)
    with hold(site.layout.lock, shared=False, holder="after"):
        pass


def test_a_store_error_that_stops_a_run_is_recorded_where_the_store_can_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, _rows())

    def refusing(store: Store, run_id: int, actions: object) -> None:
        raise StoreError("made up: this plan is refused")

    monkeypatch.setattr(Store, "set_actions", refusing)

    with pytest.raises(StoreError, match="made up"):
        site.run()

    assert site.runs() == [(1, model.PLAN, "")]
    with Store(site.layout.store) as store:
        (*_, (_, kind, _, _, words)) = store.events(1)
    assert kind == "stopped"
    assert words == "in phase plan, StoreError: made up: this plan is refused"


def test_a_stop_by_an_unexpected_error_leaves_its_traceback_in_the_runs_log(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows())
    site.fake.fail(2, RuntimeError("made up: the transport broke"))

    with pytest.raises(RuntimeError, match="made up"):
        site.run()

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "Traceback" in log
    assert "RuntimeError: made up: the transport broke" in log
    assert KEY not in log


def test_the_traceback_of_a_stop_stays_off_standard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, _rows())
    site.fake.fail(2, RuntimeError("made up: the transport broke"))
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter("%(levelname)s %(message)s"))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        with pytest.raises(RuntimeError, match="made up"):
            site.run()
    finally:
        root.removeHandler(handler)
        root.setLevel(level)

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "Traceback" in log
    assert "stopped in phase list" in stream.getvalue()
    assert "Traceback" not in stream.getvalue()
    assert KEY not in log + stream.getvalue()


def test_a_stop_noted_outside_a_runs_log_sends_no_traceback_to_standard_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # pytest gives every logger that does not propagate the handlers it gives
    # the root logger; they are taken off, so that the logger's own decide.
    traceback_log = logging.getLogger("geotech_extract.sync.traceback")
    pytests = logging.getLogger().handlers
    own = [handler for handler in traceback_log.handlers if handler not in pytests]
    monkeypatch.setattr(traceback_log, "handlers", own)
    try:
        raise RuntimeError("made up: the transport broke")
    except RuntimeError as error:
        stopped = error
    with Store(tmp_path / "sync.sqlite") as store:
        current = store.begin_run(model.KIND_RUN, "1.2.3", _utc(START), types=TYPES)
        capsys.readouterr()

        common.note_stop(
            store,
            current,
            model.LIST,
            stopped,
            lambda: _utc(START),
            command=model.RUN_COMMAND,
        )

        assert store.events(current.run_id)[-1][1] == common.EVENT_STOPPED
    written = capsys.readouterr()
    assert "Traceback" not in written.err + written.out
    assert "traceback of the stop" not in written.err + written.out


def test_a_listing_short_of_both_counts_ends_the_run_and_the_next_lists_again(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, _rows())
    site.fake.answer(1, 200, body=b"10")
    site.fake.answer(4, 200, body=b"10")

    with pytest.raises(SyncStop, match="the listing is short"):
        site.run()

    (note,) = [note for _, _, note in site.runs()]
    assert "4" in note
    assert "10" in note
    assert "short" in note
    assert [(n, phase) for n, phase, _ in site.runs()] == [(1, model.STOPPED)]

    site.fake = FakeNzgd(site.fake.records)
    site.run()

    assert [(n, phase) for n, phase, _ in site.runs()] == [
        (1, model.STOPPED),
        (2, model.PLANNED),
    ]
    assert site.events(2)[0] == "new listing"


# What a run refuses before it asks anything.


def test_a_second_run_while_the_lock_is_held_is_refused(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows())
    site.layout.create()

    with (
        hold(site.layout.lock, shared=False, holder="another gex sync run"),
        pytest.raises(LockHeldError, match="another gex sync run"),
    ):
        site.run()

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_the_run_holds_the_source_exclusively(tmp_path: Path) -> None:
    site = _site(tmp_path, _rows())
    refused = []

    class Watching(FakeNzgd):
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            try:
                with hold(site.layout.lock, shared=True, holder="a reader"):
                    pass
            except LockHeldError as error:
                refused.append(str(error))
            return super().open(method, url, headers, timeout)

    site.fake = Watching(site.fake.records)

    site.run()

    assert len(refused) == len(site.fake.requests) > 0
    assert f"gex sync run {site.workspace.root}" in refused[0]


def test_no_key_in_the_environment_is_refused_before_anything_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path, _rows())

    with pytest.raises(MissingSecretError, match="NZGD_API_KEY"):
        site.run()

    assert site.fake.requests == []
    assert not site.layout.store.exists()
    with hold(site.layout.lock, shared=False, holder="after"):
        pass


@pytest.mark.parametrize("key", ["Qx7vJw2z k9Rd", "Qx7vJw2z\tk9Rd", "Qx7vJw2zük9Rd"])
def test_a_key_a_header_cannot_carry_stops_before_anything_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv("NZGD_API_KEY", key)
    site = _site(tmp_path, _rows(), key=key)

    with pytest.raises(SyncStop, match="NZGD_API_KEY") as raised:
        site.run()

    assert "cannot be sent in a request header" in str(raised.value)
    assert site.fake.requests == []
    assert not site.layout.store.exists()
    for text in (str(raised.value), repr(raised.value)):
        pieces = {key[start : start + 3] for start in range(len(key) - 2)}
        assert not [piece for piece in pieces if piece in text], text
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize(
    ("source", "options", "words"),
    [
        ("local", None, "nzgd"),
        ("nzgd", {"types": list(TYPES)}, "source.root"),
        ("nzgd", {"root": "data"}, "source.types"),
    ],
)
def test_a_configuration_gex_sync_cannot_use_is_refused_before_anything_is_made(
    tmp_path: Path, source: str, options: dict[str, Any] | None, words: str
) -> None:
    site = _site(tmp_path, _rows(), source=source, options=options)
    site.workspace = Workspace(tmp_path)

    with pytest.raises(ConfigError, match=words):
        site.run()

    assert site.fake.requests == []
    assert list((tmp_path / "data").iterdir()) == []


# The key.


def test_nothing_written_holds_the_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    key = "made-up-key-for-the-test-of-what-is-written-0123456789"
    monkeypatch.setenv("NZGD_API_KEY", key)
    caplog.set_level(logging.DEBUG)
    site = _site(tmp_path, _rows(), key=key)
    site.fake.answer(2, 503)
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop):
        site.run()
    site.run()

    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert site.layout.store in written
    assert (site.run_dir() / "run.log").stat().st_size > 0
    for path in written:
        assert key.encode() not in path.read_bytes(), path
