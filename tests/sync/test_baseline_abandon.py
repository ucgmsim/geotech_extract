"""``gex sync baseline --abandon``: a baseline ended without being applied.

Each test brings a baseline to a state, by a dry run against the made-up API
or an apply stopped where a person could stop it, and abandons it there, or
is refused.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.locks import LockHeldError, hold
from geotech_extract.sync import adopt, common, model
from geotech_extract.sync import baseline as b
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.store import Store
from tests.sync.fake_api import KEY, record
from tests.sync.test_baseline_apply import (
    _apply,
    _Crash,
    _crash_at_call,
    _crash_at_move,
    _planned,
    _refused_rename,
)
from tests.sync.test_baseline_run import (
    Site,
    _earlier,
    _every_outcome,
    _put,
    _site,
    _snapshot,
)

ABANDONED_NOTE = "abandoned by gex sync baseline --abandon at phase"
"""How the note of a baseline abandoned begins."""


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The key, for the dry runs and runs: --abandon reads none."""
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def _no_key_no_request_no_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the key away, and make a request or a read of an input stop the test."""
    monkeypatch.delenv("NZGD_API_KEY")

    def refused(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("--abandon must not ask, read an input or scan")

    monkeypatch.setattr(common, "default_transport", refused)
    monkeypatch.setattr(b, "read_other_names", refused)
    monkeypatch.setattr(b, "read_earlier_catalog", refused)
    monkeypatch.setattr(adopt, "scan", refused)
    monkeypatch.setattr(b, "scan", refused)


def _abandoned(
    site: Site,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    phase: str,
) -> None:
    """Abandon the first baseline, at ``phase``, and check how it ended."""
    before = _snapshot(site.held)
    asked = len(site.fake.requests)
    capsys.readouterr()
    with monkeypatch.context() as patched:
        _no_key_no_request_no_input(patched)

        site.abandon()

    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"baseline {site.run_dir().name} abandoned at phase {phase}")
    assert "nothing was moved" in line
    assert site.fake.requests[asked:] == []
    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    ((run_id, kind, ended_as, note, ended_at), *_) = site.runs()
    assert (run_id, kind, ended_as) == (1, model.KIND_BASELINE, model.STOPPED)
    assert note == f"{ABANDONED_NOTE} {phase}"
    assert ended_at is not None
    (kind, words) = site.events()[-1]
    assert kind == adopt.EVENT_ABANDONED
    assert "gex sync baseline --abandon" in words
    with Store(site.layout.store) as store:
        assert store.unfinished_run(model.KIND_BASELINE) is None
        assert list(store.known_records()) == []
        assert list(store.known_files()) == []


def _then_a_new_dry_run_lists_again(site: Site) -> None:
    asked = len(site.fake.requests)

    site.baseline()

    assert site.fake.requests[asked:]
    assert [request.path for request in site.fake.requests[asked:]][:2] == [
        "/Investigation/$count",
        "/Investigation",
    ]
    baselines = [row for row in site.runs() if row[1] == model.KIND_BASELINE]
    assert baselines[-1][0] > 1
    assert baselines[-1][2] == model.PLAN
    new_listing = [
        words
        for kind, words in site.events(baselines[-1][0])
        if kind == common.EVENT_NEW_LISTING
    ]
    assert len(new_listing) == 1
    assert ABANDONED_NOTE in new_listing[0]


# The states it ends.


def test_a_baseline_at_its_plan_is_abandoned_and_a_run_then_plans(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    with pytest.raises(SyncStop, match="has not ended"):
        site.run()

    _abandoned(site, monkeypatch, capsys, model.PLAN)

    site.run()
    assert site.runs()[1][1:3] == (model.KIND_RUN, model.PLANNED)
    _then_a_new_dry_run_lists_again(site)


def test_a_baseline_stopped_in_its_listing_is_abandoned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = _site(tmp_path, [record(n, "CPT") for n in range(1, 121)])
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()
    assert site.runs()[0][2] == model.LIST

    _abandoned(site, monkeypatch, capsys, model.LIST)

    _then_a_new_dry_run_lists_again(site)


@pytest.mark.parametrize("why", ["a lacking record answers", "too many are lacking"])
def test_a_baseline_stopped_by_the_earlier_catalog_is_abandoned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    why: str,
) -> None:
    site = _every_outcome(tmp_path)
    if why == "a lacking record answers":
        site.fake.answer(
            5,
            200,
            {"Content-Type": "application/json"},
            json.dumps({"Id": 5}).encode(),
        )
    else:
        site.earlier = _earlier(
            tmp_path / "earlier many.csv.gz",
            published=(1, 2, *range(101, 122)),
            not_listed=(4,),
        )

    with pytest.raises(SyncStop) as raised:
        site.baseline()

    words = str(raised.value)
    assert "gex sync baseline --abandon" in words
    assert site.runs()[0][2] == model.COMPARE

    _abandoned(site, monkeypatch, capsys, model.COMPARE)


@pytest.mark.parametrize("folder", ["as the plan has it", "changed after the plan"])
def test_a_baseline_whose_apply_stopped_before_the_move_is_abandoned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    folder: str,
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    if folder == "changed after the plan":
        _put(site.held, "2/added later.pdf", b"added after the plan")
        with pytest.raises(SyncStop, match="put the folder back") as raised:
            _apply(site)
        assert "or abandon the baseline with --abandon and make a new dry run" in str(
            raised.value
        )

    _abandoned(site, monkeypatch, capsys, model.APPLY)

    _then_a_new_dry_run_lists_again(site)


# The states it refuses.


def _refused(site: Site, monkeypatch: pytest.MonkeyPatch, words: str) -> SyncStop:
    """Abandon, and be refused with ``words``; nothing of the store changes."""
    runs, events = site.runs(), site.events()
    with monkeypatch.context() as patched:
        _no_key_no_request_no_input(patched)
        with pytest.raises(SyncStop, match=words) as raised:
            site.abandon()
    assert len(str(raised.value).splitlines()) == 1
    assert site.runs() == runs
    assert site.events() == events
    return raised.value


@pytest.mark.parametrize(
    "stop",
    [
        pytest.param(_crash_at_call(os, "rename", 1, after=True), id="moved"),
        pytest.param(_crash_at_move(1, linked=False), id="moved and noted"),
        pytest.param(_crash_at_call(adopt, "write_catalog", 1), id="at catalog"),
    ],
)
def test_a_baseline_whose_folder_has_moved_is_not_abandoned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: Any
) -> None:
    site = _planned(tmp_path)
    with monkeypatch.context() as patched:
        stop(patched)
        with pytest.raises(_Crash):
            _apply(site)
    assert not site.held.exists()

    stopped = _refused(site, monkeypatch, "--apply takes it up")

    assert "nothing was changed" in str(stopped)
    _apply(site)
    assert site.runs()[0][2] == model.DONE


class _Killed(BaseException):
    """A made-up kill: what no part of the apply catches as an error of its own."""


def _killed_before_the_move_is_noted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kill an apply between the folder's rename and the event that records it."""
    real = Store.add_event

    def killing(
        store: Store, run_id: int, kind: str, *args: Any, **kwargs: Any
    ) -> None:
        if kind == adopt.EVENT_FOLDER_MOVED:
            raise _Killed
        real(store, run_id, kind, *args, **kwargs)

    monkeypatch.setattr(Store, "add_event", killing)


def test_a_folder_moved_unnoted_whose_old_path_is_made_again_is_not_abandoned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    with monkeypatch.context() as patched:
        _killed_before_the_move_is_noted(patched)
        with pytest.raises(_Killed):
            _apply(site)
    assert not site.held.exists()
    assert adopt.EVENT_FOLDER_MOVED not in site.kinds_of_events()
    moved_in = sorted(entry.name for entry in site.layout.mirror.iterdir())
    assert moved_in
    site.held.mkdir()

    stopped = _refused(site, monkeypatch, "--apply takes it up")

    assert f"may have moved into the mirror {site.layout.mirror}" in str(stopped)
    assert site.runs()[0][2] == model.APPLY
    assert sorted(entry.name for entry in site.layout.mirror.iterdir()) == moved_in
    with pytest.raises(SyncStop, match="is not the plan of baseline") as raised:
        _apply(site)
    assert "--abandon" not in str(raised.value)
    assert "move elsewhere what has the folder's name now" in str(raised.value)
    assert site.runs()[0][2] == model.APPLY

    site.held.rmdir()
    _apply(site)

    assert site.runs()[0][2] == model.DONE


def test_a_baseline_at_apply_with_an_action_done_is_not_abandoned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    with Store(site.layout.store) as store:
        store.mark_actions_done(1, [1], "2026-12-02T00:00:00Z")

    _refused(site, monkeypatch, "--apply takes it up")


def test_a_baseline_at_apply_without_its_inputs_is_not_abandoned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    with Store(site.layout.store) as store:
        store.connection_for_tests.execute(
            "DELETE FROM event WHERE kind IN (?, ?)",
            (adopt.EVENT_INPUTS, adopt.EVENT_INPUTS_CHANGED),
        )

    _refused(site, monkeypatch, "--apply takes it up")


def test_without_a_store_abandon_is_refused_and_makes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)

    with monkeypatch.context() as patched:
        _no_key_no_request_no_input(patched)
        with pytest.raises(SyncStop, match="no baseline is unfinished"):
            site.abandon()

    assert list((tmp_path / "data").iterdir()) == []


@pytest.mark.parametrize("before", ["abandoned", "applied", "none begun"])
def test_without_an_unfinished_baseline_abandon_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    if before == "none begun":
        site = _every_outcome(tmp_path)
        site.layout.create()
        Store(site.layout.store).close()
    else:
        site = _planned(tmp_path)
        if before == "abandoned":
            site.abandon()
        else:
            _apply(site)

    stopped = _refused(site, monkeypatch, "no baseline is unfinished")

    assert "nothing was changed" in str(stopped)


def test_abandon_while_the_lock_is_held_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()

    with (
        hold(site.layout.lock, shared=False, holder="another gex sync run"),
        pytest.raises(LockHeldError, match="another gex sync run"),
    ):
        site.abandon()

    assert site.runs()[0][2] == model.PLAN


# The words that name it.


def test_the_refusal_of_a_run_names_both_ways_on(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()

    with pytest.raises(SyncStop) as raised:
        site.run()

    words = str(raised.value)
    assert "gex sync baseline --apply" in words
    assert "gex sync baseline --abandon" in words


def test_the_refusal_of_an_apply_after_an_answer_names_abandon(tmp_path: Path) -> None:
    site = _planned(tmp_path)
    with Store(site.layout.store) as store:
        store.note_miss(1, 99, True)

    with pytest.raises(SyncStop, match="record 99") as raised:
        _apply(site)

    assert "gex sync baseline --abandon" in str(raised.value)
