"""``gex sync status``: how the sync stands, read on folders made by real runs.

Each sync folder is made by ``tests/sync/states.py``: real calls of
``gex sync run`` on the made-up NZGD of ``tests/sync/``, with a made-up clock
and the made-up key. Status is then read on a copy, and, where a test says
what the next run does, the next run is given and the store read back. No
test asks the network anything or reads a real key.
"""

import contextlib
import importlib
import inspect
import json
import os
import pkgutil
import pwd
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest.mock
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import geotech_extract.sync as sync_package
from geotech_extract import locks, statements
from geotech_extract.cli import app
from geotech_extract.config import RunConfig, load_config
from geotech_extract.credentials import MissingSecretError
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.sync import (
    apply,
    apply_run,
    client,
    common,
    errors,
    fetch,
    model,
    status,
    take_up,
)
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.store import Store
from geotech_extract.times import utc_seconds, utc_text
from geotech_extract.workspace import Workspace
from tests.sync import states
from tests.sync.breaking import Breaking
from tests.sync.fake_api import (
    KEY,
    START,
    CutOffTime,
    FakeNzgd,
    FakeTime,
    make_api,
)

NOW = START
"""When the last run of each state began."""
HOUR = 3600.0
README = Path(__file__).resolve().parents[2] / "README.md"
runner = CliRunner()

KEYS = (
    "format",
    "data_folder",
    "practice",
    "state",
    "needs_a_person",
    "working_now",
    "held_by",
    "readers",
    "next_action",
    "next",
    "run",
    "run.name",
    "run.kind",
    "run.phase",
    "run.started_at",
    "run.ended_at",
    "run.ended_as",
    "run.note",
    "run.types",
    "run.stopped_by",
    "run.stop_words",
    "run.stopped_at",
    "run.take_up_until",
    "run.report",
    "run.plan",
    "run.log",
    "run.listed_of_type",
    "run.safeguards_let_through",
    "runs_since_last_done",
    "configured_types",
    "last_done",
    "last_done.name",
    "last_done.ended_at",
    "last_done.types",
    "last_done.listed_of_type",
    "configured_not_in_last_done",
    "in_last_done_not_configured",
    "unfinished_verify",
    "unfinished_verify.name",
    "unfinished_verify.started_at",
    "unfinished_verify.types",
    "unfinished_verify.stopped_by",
    "unfinished_verify.stop_words",
    "unfinished_verify.stopped_at",
    "nzgd_wait_until",
    "nzgd_wait_unknown",
    "mirror",
    "mirror.last_run_that_moved",
    "mirror.catalog_sha256",
)
"""Every key of the JSON, a key of an object inside it after a dot."""
_OBJECTS = ("run", "last_done", "unfinished_verify", "mirror")
"""The keys whose value is an object of keys of its own."""
DANGEROUS = (
    "--allow-large-plan",
    "--abandon",
    "--first-build",
    "--allow-mass-retirement",
)
"""The options that carry out or end a run (or a build). Status never shows one
from a stop's words; its own words name two, where a plan was let through."""

needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="a folder's permissions do not bind root"
)


# Sync folders: made once each, copied for each test.


@pytest.fixture(scope="module")
def templates(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """A folder in each state of ``states.STATES``, made once for the module."""
    made = {}
    for state in states.STATES:
        folder = tmp_path_factory.mktemp(state)
        states.build(folder, state, now=NOW)
        made[state] = folder
    return made


@pytest.fixture
def copy(
    templates: dict[str, Path], tmp_path: Path
) -> Callable[[str], tuple[Workspace, RunConfig]]:
    """Copy a state's folder into the test's own, and give its workspace."""
    made: list[Path] = []

    def copied(state: str) -> tuple[Workspace, RunConfig]:
        folder = tmp_path / f"{state}-{len(made)}"
        shutil.copytree(templates[state], folder)
        made.append(folder)
        return _workspace(folder)

    return copied


def _workspace(folder: Path) -> tuple[Workspace, RunConfig]:
    workspace = Workspace(folder / "workspace")
    return workspace, load_config(workspace.config_path)


def _layout(workspace: Workspace, config: RunConfig) -> SourceLayout:
    return source_layout(workspace, config)


def _read(
    workspace: Workspace, config: RunConfig, *, now: float = NOW + HOUR
) -> dict[str, Any]:
    return status.read_status(workspace, config, now=now)


def _with_types(config: RunConfig, types: tuple[str, ...]) -> RunConfig:
    options = {**config.source_options, "types": list(types)}
    return RunConfig(config.source, options, config.parameters, config.context)


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every name under a folder, with the bytes of each file (None for a folder)."""
    found: dict[str, bytes | None] = {}
    for each in sorted(folder.rglob("*")):
        name = each.relative_to(folder).as_posix()
        found[name] = None if each.is_dir() else each.read_bytes()
    return found


def _runs(layout: SourceLayout) -> dict[int, tuple[str, str]]:
    """Each run of kind run, by number: its phase, and its note."""
    with Store(layout.store) as store:
        rows = store.connection_for_tests.execute(
            "SELECT run_id, phase, note FROM run WHERE kind = 'run' ORDER BY run_id"
        ).fetchall()
    return {run_id: (phase, note) for run_id, phase, note in rows}


def _taken_up(layout: SourceLayout, run_id: int) -> int:
    with Store(layout.store) as store:
        return [kind for _, kind, _, _, _ in store.events(run_id)].count("taken up")


def _keys(found: dict[str, Any]) -> list[str]:
    keys = []
    for key, value in found.items():
        keys.append(key)
        if key in _OBJECTS:
            keys += [f"{key}.{inner}" for inner in value]
    return keys


@contextlib.contextmanager
def _read_only(folder: Path) -> Generator[None]:
    """Take the write permission off every file and folder under a folder, and
    the folder itself, for a block; put the modes back after."""
    modes = {each: each.stat().st_mode for each in [folder, *folder.rglob("*")]}
    for each, mode in modes.items():
        each.chmod(mode & ~0o222)
    try:
        yield
    finally:
        for each, mode in modes.items():
            each.chmod(mode)


def _stopped_by_a_site(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    breaking: Callable[[Breaking], None],
) -> tuple[Workspace, RunConfig]:
    """A run done, then a run an hour later on a site broken as ``breaking`` says."""
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    site = Breaking(states.now_site(clock))
    breaking(site)
    with pytest.raises(SyncStop):
        states.run_once(workspace, config, site, clock)
    return workspace, config


# Each state, and what the next run does.


def test_no_store_is_no_run_yet_and_nothing_is_made(tmp_path: Path) -> None:
    workspace, config = states.make_workspace(tmp_path, states.TYPES)
    before = _tree(tmp_path / "data")

    found = _read(workspace, config)

    assert _tree(tmp_path / "data") == before == {}
    assert found["state"] == "no_run_yet"
    assert found["next_action"] == "begin_a_new_run"
    assert found["needs_a_person"] is False
    assert (found["working_now"], found["held_by"]) == (False, None)
    assert found["run"]["name"] is None
    assert found["last_done"]["name"] is None
    assert found["runs_since_last_done"] == 0
    assert found["configured_types"] == ["DMT", "RC", "SCP"]
    assert found["configured_not_in_last_done"] is None
    # Paths are given whole, wherever the workspace was named from.
    root = _layout(workspace, config).root
    assert ".." in str(root)
    assert found["data_folder"] == str(root.resolve())


def test_a_run_done_is_done_with_the_types_beside_it(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)

    found = _read(workspace, config)

    assert (found["state"], found["next_action"]) == ("done", "begin_a_new_run")
    assert found["needs_a_person"] is False
    run = found["run"]
    assert run["name"] == found["last_done"]["name"] == model.run_name(utc_text(NOW), 1)
    assert (run["kind"], run["phase"], run["ended_as"]) == ("run", "done", "done")
    assert run["types"] == ["DMT", "RC", "SCP"]
    assert run["stopped_by"] is run["take_up_until"] is None
    folder = layout.run_dir(run["name"]).resolve()
    assert found["data_folder"] == str(layout.root.resolve())
    assert run["report"] == str(folder / "report.txt")
    assert run["plan"] == str(folder / "plan.tsv")
    assert run["log"] == str(folder / "run.log")
    counts = {"DMT": 1, "RC": 2, "SCP": 4}
    assert run["listed_of_type"] == found["last_done"]["listed_of_type"] == counts
    assert found["configured_not_in_last_done"] == []
    assert found["in_last_done_not_configured"] == []
    assert found["runs_since_last_done"] == 0
    lines = status.status_lines(found)
    assert "State: the last run ended as done." in lines
    assert (
        f"Types: configured now DMT, RC, SCP; the last run that ended as done,"
        f" {run['name']}, kept DMT, RC, SCP." in lines
    )
    assert f"Report: {folder / 'report.txt'}" in lines
    assert not any(line.startswith(("Why:", "Read:")) for line in lines)
    assert (
        "Do: nothing is needed; give gex sync run when you want the next sync." in lines
    )


def test_a_typo_in_types_waits_for_a_person_and_shows_the_type_with_no_record(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")

    found = _read(workspace, config)

    assert found["state"] == "waits_for_a_person"
    assert found["needs_a_person"] is True
    assert found["next_action"] == "take_it_up"
    run = found["run"]
    assert (run["phase"], run["ended_as"], run["stopped_by"]) == (
        "plan",
        None,
        "SyncStop",
    )
    # The stop's first sentence: the rest, which names the options that would
    # carry the plan out or end the run, is in the report.
    assert run["stop_words"] == (
        f"run {run['name']} stops at its plan, which trips 2 safeguards: records"
        " with files in the mirror that left the configured types: 4, more than"
        " the limit of 0; no record of type SPC is listed"
    )
    assert run["take_up_until"] == utc_text(NOW + model.TAKEN_UP_WITHIN)
    assert run["listed_of_type"] == {"DMT": 1, "RC": 2, "SPC": 0}
    assert found["last_done"]["listed_of_type"] == {"DMT": 1, "RC": 2, "SCP": 4}
    assert found["configured_types"] == ["DMT", "RC", "SPC"]
    assert found["configured_not_in_last_done"] == ["SPC"]
    assert found["in_last_done_not_configured"] == ["SCP"]
    assert found["runs_since_last_done"] == 1
    lines = status.status_lines(found)
    (why,) = [line for line in lines if line.startswith("Why:")]
    assert why == (
        f"Why: run {run['name']} stops at its plan, which trips 2"
        " safeguards: records with files in the mirror that left the configured"
        " types: 4, more than the limit of 0; no record of type SPC is listed."
    )
    text = "\n".join(lines)
    assert "SPC 0" in text
    assert "SCP 4" in text
    assert (
        "A type with no record listed is almost always a typo in types, in"
        " config.toml." in text
    )
    assert "Read: docs/tasks/recover-a-stopped-sync.md" in lines
    assert (
        "Do: read the report, fix what its stop names, then give gex sync run;"
        " the page under Read: says how, stop by stop." in lines
    )


def test_a_run_interrupted_in_its_fetch_is_taken_up_by_itself(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("interrupted-in-fetch")

    found = _read(workspace, config)

    assert found["state"] == "next_run_takes_it_up"
    assert found["needs_a_person"] is False
    assert found["next_action"] == "take_it_up"
    run = found["run"]
    assert (run["phase"], run["stopped_by"]) == ("fetch", "KeyboardInterrupt")
    assert run["stop_words"] == "made up: interrupted at the first file fetched"
    # From its fetch on, a run is taken up whatever its age.
    assert run["take_up_until"] is None
    assert _read(workspace, config, now=NOW + 30 * 24 * HOUR)["next_action"] == (
        "take_it_up"
    )


def test_ten_failures_in_a_row_are_taken_up_by_the_next_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    def down(site: Breaking) -> None:
        site.down = "500"

    workspace, config = _stopped_by_a_site(copy, down)
    layout = _layout(workspace, config)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "next_run_takes_it_up"
    assert found["needs_a_person"] is False
    assert found["next_action"] == "take_it_up"
    assert found["run"]["stopped_by"] == "FailuresInARow"
    assert "10 failures in a row" in found["run"]["stop_words"]
    states.go_on(workspace, config, now=NOW + 2 * HOUR)
    assert _runs(layout) == {1: ("done", ""), 2: ("done", "")}
    assert _taken_up(layout, 2) == 1


def test_the_key_refused_waits_for_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    def refusing(site: Breaking) -> None:
        site.key_refused = True

    workspace, config = _stopped_by_a_site(copy, refusing)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "waits_for_a_person"
    assert found["needs_a_person"] is True
    assert found["next_action"] == "take_it_up"
    assert (found["run"]["phase"], found["run"]["stopped_by"]) == ("list", "Refused")
    # Its listing never reached its end: no count of it is given.
    assert found["run"]["listed_of_type"] is None


def test_a_run_interrupted_in_its_apply_is_half_applied(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("interrupted-in-apply")

    found = _read(workspace, config)

    assert found["state"] == "half_applied"
    assert found["needs_a_person"] is False
    assert found["next_action"] == "finish_it"
    assert (found["run"]["phase"], found["run"]["stopped_by"]) == (
        "apply",
        "KeyboardInterrupt",
    )
    assert found["run"]["take_up_until"] is None


# A plan let through by --allow-large-plan, and the run stopped before its end.

LET_THROUGH = [
    (
        "records with files in the mirror that left the configured types: 4,"
        " more than the limit of 0"
    ),
    "no record of type SPC is listed",
]
"""The safeguards the plan under the typo trips, in the words of their events."""


def _let_through_then_stopped(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    where: Any,
    name: str,
    stop: BaseException,
) -> tuple[Workspace, RunConfig]:
    """The run under the typo, its plan let through by --allow-large-plan an hour
    after it began, as a person might, then stopped by ``stop`` in place of
    ``where.name``."""
    workspace, config = copy("stopped-at-plan")
    clock = FakeTime(NOW + HOUR)
    with (
        unittest.mock.patch.object(where, name, side_effect=stop),
        pytest.raises(type(stop)),
    ):
        states.run_once(
            workspace, config, states.now_site(clock), clock, allow_large_plan=True
        )
    return workspace, config


def _let_through_lines(name: str) -> tuple[str, str]:
    """The line ``Let through:`` of run ``name``, and the end of ``Do:`` from its fetch."""
    let = (
        f"Let through: --allow-large-plan let the plan of run {name} through 2"
        f" safeguards: {LET_THROUGH[0]}; {LET_THROUGH[1]}."
    )
    do_end = (
        " The next gex sync run carries this run's plan out as it stands, with"
        " the types the run began with (DMT, RC, SPC), whatever types in"
        " config.toml says now. If the plan is not right, give gex sync run"
        " --abandon first: it ends the run, and nothing in the mirror has been"
        " moved yet; the page under Read: says how."
    )
    return let, do_end


@pytest.mark.parametrize("types", [states.MISTYPED, states.TYPES])
def test_a_plan_let_through_and_stopped_in_its_fetch_is_named_with_the_way_to_end_it(
    copy: Callable[[str], tuple[Workspace, RunConfig]], types: tuple[str, ...]
) -> None:
    # As in the trial: a typo in types, the option given all the same, and
    # the run stopped in its fetch; then, maybe, the typo mended.
    workspace, config = _let_through_then_stopped(
        copy, fetch, "fetch_all", KeyboardInterrupt("made up: Ctrl-C in the fetch")
    )
    config = _with_types(config, types)
    layout = _layout(workspace, config)
    mirror = _tree(layout.mirror)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == (
        "next_run_takes_it_up",
        "take_it_up",
    )
    assert found["needs_a_person"] is False
    run = found["run"]
    assert (run["phase"], run["types"]) == ("fetch", ["DMT", "RC", "SPC"])
    assert not _agreement(found)
    lines = status.status_lines(found)
    name = run["name"]
    let, do_end = _let_through_lines(name)
    assert lines[1] == (
        f"State: run {name} stopped, and the next gex sync run goes on with it by"
        " itself: it carries out the plan that --allow-large-plan let through, so"
        " a person should check that plan first."
    )
    assert lines[lines.index(let) - 1].startswith("Why: ")
    assert (
        "Do: read the plan (the file under Plan:) before you give gex sync run."
        + do_end
    ) in lines
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"
    assert "no person is needed" not in "\n".join(lines)
    assert run["safeguards_let_through"] == LET_THROUGH
    # What it says is what the runs do. --abandon ends the run, and moves
    # nothing; or the next run carries the plan out, whatever types says.
    folder = workspace.root.parent
    copied = folder.with_name(f"{folder.name}-carried-out")
    shutil.copytree(folder, copied)
    clock = FakeTime(NOW + 2 * HOUR)
    states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)
    assert _runs(layout)[2] == ("stopped", "abandoned by hand")
    assert _tree(layout.mirror) == mirror
    workspace, config = _workspace(copied)
    states.go_on(workspace, _with_types(config, types), now=NOW + 2 * HOUR)
    layout = _layout(workspace, config)
    assert _runs(layout)[2] == ("done", "")
    archived = _tree(layout.archive_dir(name))
    files = [each for each, data in archived.items() if data is not None]
    assert len(files) == 7 + 1  # the seven files of the CPT records, and the manifest
    held = [each for each, data in _tree(layout.mirror).items() if data is not None]
    assert not any(each.split("/")[0] in ("1", "2", "3", "4") for each in held)


def test_a_plan_let_through_is_named_where_a_person_is_needed_too(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _let_through_then_stopped(
        copy, fetch, "fetch_all", SyncStop("made up: a stop in the fetch")
    )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["needs_a_person"]) == ("waits_for_a_person", True)
    lines = status.status_lines(found)
    let, do_end = _let_through_lines(found["run"]["name"])
    assert let in lines
    assert (
        "Do: read the report, fix what its stop names, then give gex sync run;"
        " the page under Read: says how, stop by stop." + do_end
    ) in lines
    assert lines.count("Read: docs/tasks/recover-a-stopped-sync.md") == 1
    assert found["run"]["safeguards_let_through"] == LET_THROUGH


def test_a_plan_let_through_and_half_carried_out_names_no_way_to_end_it(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _let_through_then_stopped(
        copy, apply_run, "apply_run", KeyboardInterrupt("made up: Ctrl-C")
    )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == ("half_applied", "finish_it")
    lines = status.status_lines(found)
    let, _ = _let_through_lines(found["run"]["name"])
    assert let in lines
    assert (
        "Do: give gex sync run soon: it finishes the run, with no key, and gex"
        " index and gex extract are refused until it has. It carries out a plan"
        " that --allow-large-plan let through, and has begun to move files: the"
        " run can no longer be ended, only finished."
    ) in lines
    assert "--abandon" not in "\n".join(lines)
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"
    assert found["run"]["safeguards_let_through"] == LET_THROUGH
    # It is so: --abandon is refused at the apply.
    clock = FakeTime(NOW + 2 * HOUR)
    with pytest.raises(SyncStop, match="is finished, not abandoned"):
        states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)


def test_a_plan_let_through_in_a_run_now_done_is_not_named(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")
    states.go_on(workspace, config, now=NOW + HOUR, allow_large_plan=True)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "done"
    shown = json.dumps(found) + "\n".join(status.status_lines(found))
    for option in DANGEROUS:
        assert option not in shown
    assert "Let through:" not in shown
    assert "Read:" not in shown
    assert found["run"]["safeguards_let_through"] is None


def test_a_plan_let_through_in_a_run_since_abandoned_is_not_named_for_the_next_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # The run whose plan was let through is abandoned. The next run, with the
    # typo mended, stops in its own fetch: its plan tripped no safeguard, and
    # the events of the run before are not its own.
    workspace, config = _let_through_then_stopped(
        copy, fetch, "fetch_all", KeyboardInterrupt("made up: Ctrl-C in the fetch")
    )
    clock = FakeTime(NOW + 2 * HOUR)
    states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)
    config = _with_types(config, states.TYPES)
    clock = FakeTime(NOW + 3 * HOUR)
    with (
        unittest.mock.patch.object(
            fetch, "fetch_all", side_effect=KeyboardInterrupt("made up: Ctrl-C again")
        ),
        pytest.raises(KeyboardInterrupt),
    ):
        states.run_once(workspace, config, states.now_site(clock), clock)

    found = _read(workspace, config, now=NOW + 4 * HOUR)

    run = found["run"]
    assert (run["phase"], run["types"]) == ("fetch", ["DMT", "RC", "SCP"])
    assert _runs(_layout(workspace, config))[2] == ("stopped", "abandoned by hand")
    assert run["safeguards_let_through"] is None
    shown = json.dumps(found) + "\n".join(status.status_lines(found))
    for option in DANGEROUS:
        assert option not in shown
    assert "Let through:" not in shown


def test_gex_sync_status_names_a_plan_let_through_in_its_text_and_its_json(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, _ = _let_through_then_stopped(
        copy, fetch, "fetch_all", KeyboardInterrupt("made up: Ctrl-C in the fetch")
    )

    text = runner.invoke(app, ["sync", "status", str(workspace.root)])
    given = runner.invoke(app, ["sync", "status", str(workspace.root), "--json"])

    assert text.exit_code == given.exit_code == 0, text.output + given.output
    found = json.loads(given.stdout)
    assert found["state"] == "next_run_takes_it_up"
    let, do_end = _let_through_lines(found["run"]["name"])
    lines = text.stdout.splitlines()
    assert let in lines
    assert any(line.startswith("Do: ") and line.endswith(do_end) for line in lines)
    assert found["run"]["safeguards_let_through"] == LET_THROUGH


_PRINTED_BEFORE = {
    "interrupted-in-fetch": """\
Data folder: <root>/data/nzgd
State: run <start>-2 stopped, and the next gex sync run goes on with it by itself: no person is needed.
Run: <start>-2, begun <time>, at phase fetch.
Why: interrupted from the keyboard (Ctrl-C): made up: interrupted at the first file fetched.
Types: configured now DMT, RC, SCP; the last run that ended as done, <start>-1, kept DMT, RC, SCP.
  Records listed of each type: by run <start>-2, DMT 1, RC 2, SCP 5; by run <start>-1, DMT 1, RC 2, SCP 4.
Next: the next gex sync run takes run <start>-2 up at its phase fetch, whatever its age, with the types it began with.
Do: give gex sync run when you choose: it goes on with the run by itself.
Report: <root>/data/nzgd/state/runs/<start>-2/report.txt
Plan: <root>/data/nzgd/state/runs/<start>-2/plan.tsv
Log: <root>/data/nzgd/state/runs/<start>-2/run.log
""",
    "interrupted-in-apply": """\
Data folder: <root>/data/nzgd
State: run <start>-2 stopped in its apply: its plan is half carried out, and the mirror half applied, so gex index and gex extract are refused until it is finished.
Run: <start>-2, begun <time>, at phase apply.
Why: interrupted from the keyboard (Ctrl-C): made up: interrupted as the apply began.
Types: configured now DMT, RC, SCP; the last run that ended as done, <start>-1, kept DMT, RC, SCP.
  Records listed of each type: by run <start>-2, DMT 1, RC 2, SCP 5; by run <start>-1, DMT 1, RC 2, SCP 4.
Next: the next gex sync run takes run <start>-2 up at its phase apply and tries to finish it; it needs no key and asks NZGD nothing.
Do: give gex sync run soon: it finishes the run, with no key, and gex index and gex extract are refused until it has.
Report: <root>/data/nzgd/state/runs/<start>-2/report.txt
Plan: <root>/data/nzgd/state/runs/<start>-2/plan.tsv
Log: <root>/data/nzgd/state/runs/<start>-2/run.log
""",
    "a stop in the fetch": """\
Data folder: <root>/data/nzgd
State: run <start>-2 stopped, and waits for a person: the next run cannot get past its stop without one.
Run: <start>-2, begun <time>, at phase fetch.
Why: made up: a stop in the fetch.
Types: configured now DMT, RC, SCP; the last run that ended as done, <start>-1, kept DMT, RC, SCP.
  Records listed of each type: by run <start>-2, DMT 1, RC 2, SCP 5; by run <start>-1, DMT 1, RC 2, SCP 4.
Next: the next gex sync run takes run <start>-2 up at its phase fetch, whatever its age, with the types it began with; it stopped there before, and stops the same way until a person fixes the cause.
Do: read the report, fix what its stop names, then give gex sync run; the page under Read: says how, stop by stop.
Report: <root>/data/nzgd/state/runs/<start>-2/report.txt
Plan: <root>/data/nzgd/state/runs/<start>-2/plan.tsv
Log: <root>/data/nzgd/state/runs/<start>-2/run.log
Read: docs/tasks/recover-a-stopped-sync.md
""",
    "a plan let through, now done": """\
Data folder: <root>/data/nzgd
State: the last run ended as done.
Run: <start>-2, begun <time>, ended <time> as done.
Types: configured now DMT, RC, SPC; the last run that ended as done, <start>-2, kept DMT, RC, SPC.
  Records listed of each type: by run <start>-2, DMT 1, RC 2, SPC 0.
  A type with no record listed is almost always a typo in types, in config.toml.
Next: the next gex sync run begins a new run, which lists NZGD from the start.
Do: nothing is needed; give gex sync run when you want the next sync.
Report: <root>/data/nzgd/state/runs/<start>-2/report.txt
Plan: <root>/data/nzgd/state/runs/<start>-2/plan.tsv
Log: <root>/data/nzgd/state/runs/<start>-2/run.log
""",
}
"""What status printed, before a plan let through was named, in states where it
could have been named: a run with no plan let through prints the same still."""


@pytest.mark.parametrize("label", list(_PRINTED_BEFORE))
def test_a_run_with_no_plan_let_through_prints_what_it_printed_before(
    copy: Callable[[str], tuple[Workspace, RunConfig]], label: str
) -> None:
    if label == "a stop in the fetch":
        workspace, config = copy("done")
        clock = FakeTime(NOW + HOUR)
        with (
            unittest.mock.patch.object(
                fetch, "fetch_all", side_effect=SyncStop("made up: a stop in the fetch")
            ),
            pytest.raises(SyncStop),
        ):
            states.run_once(workspace, config, states.now_site(clock), clock)
    elif label == "a plan let through, now done":
        workspace, config = copy("stopped-at-plan")
        states.go_on(workspace, config, now=NOW + HOUR, allow_large_plan=True)
    else:
        workspace, config = copy(label)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    printed = "\n".join(status.status_lines(found)) + "\n"
    root = str(Path(found["data_folder"]).parents[1])
    assert _without_times(printed, root) == _PRINTED_BEFORE[label]
    assert found["run"]["safeguards_let_through"] is None


def test_a_command_that_holds_the_lock_alone_is_working_and_status_does_not_wait(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    holder = f"gex sync run --abandon {workspace.root}"

    with hold(layout.lock, shared=False, holder=holder):
        began = time.monotonic()
        found = _read(workspace, config)
        took = time.monotonic() - began

    assert took < 5
    assert (found["state"], found["next_action"]) == ("working", "wait")
    assert found["needs_a_person"] is False
    assert found["working_now"] is True
    # The store, which the command is writing, is not read.
    assert found["run"]["name"] is found["runs_since_last_done"] is None
    # The holder is named by its command, without its options or workspace.
    (held_by,) = found["held_by"]
    assert held_by == {
        "command": "gex sync run",
        "pid": os.getpid(),
        "since": held_by["since"],
    }
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", held_by["since"])
    lines = status.status_lines(found)
    assert lines[1] == (
        f"State: a gex sync command works on this data folder now: gex sync run"
        f" (process {os.getpid()}, since {held_by['since']})."
    )
    # A reader such as gex extract holds the lock shared: no sync command works.
    with hold(layout.lock, shared=True, holder="gex extract /made/up/workspace"):
        found = _read(workspace, config)
    assert (found["state"], found["working_now"], found["held_by"]) == (
        "done",
        False,
        None,
    )


@pytest.mark.parametrize("fails", [False, True], ids=["read", "read-fails"])
def test_a_command_that_takes_the_lock_while_the_store_is_read_is_working(
    copy: Callable[[str], tuple[Workspace, RunConfig]], fails: bool
) -> None:
    # The lock is free when status looks, and a run takes it as the store is
    # read: what was read, or the error the read met, is not trusted.
    workspace, config = copy("stopped-at-plan")
    layout = _layout(workspace, config)
    read_store = status._read_store

    with contextlib.ExitStack() as later:

        def a_run_begins(*arguments: Any) -> tuple[str | None, bool]:
            later.enter_context(hold(layout.lock, shared=False, holder="gex sync run"))
            if fails:
                raise sqlite3.OperationalError(
                    "made up: database disk image is malformed"
                )
            return read_store(*arguments)

        with unittest.mock.patch.object(
            status, "_read_store", side_effect=a_run_begins
        ):
            found = _read(workspace, config)

    assert (found["state"], found["next_action"]) == ("working", "wait")
    assert found["held_by"][0]["command"] == "gex sync run"
    assert found["run"]["name"] is None
    assert _keys(found) == list(KEYS)


def test_a_first_run_that_holds_the_lock_before_it_made_the_store_is_working(
    tmp_path: Path,
) -> None:
    workspace, config = states.make_workspace(tmp_path, states.TYPES)
    layout = _layout(workspace, config)
    layout.state.mkdir(parents=True)

    with hold(layout.lock, shared=False, holder="gex sync run"):
        found = _read(workspace, config)

    assert (found["state"], found["next_action"]) == ("working", "wait")
    assert not layout.store.exists()


def test_the_keys_of_the_json_are_those_the_module_names() -> None:
    assert status.KEYS == KEYS


def test_a_run_at_its_plan_24_hours_old_is_ended_by_the_next_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")
    layout = _layout(workspace, config)
    late = NOW + model.TAKEN_UP_WITHIN

    assert _read(workspace, config, now=late - 1)["next_action"] == "take_it_up"
    found = _read(workspace, config, now=late)

    assert found["next_action"] == "end_it_and_begin_a_new_run"
    # The old stop is moot: the new run's safeguards stand, and they stop it
    # again below, the cause being left as it was.
    assert (found["state"], found["needs_a_person"]) == ("next_run_ends_it", False)
    assert "began 24 hours ago or more" in found["next"]
    assert take_up.HOURS == 24
    text = "\n".join(status.status_lines(found))
    for option in DANGEROUS:
        assert option not in text
    with pytest.raises(SyncStop, match="stops at its plan"):
        states.go_on(workspace, config, now=late)
    assert _runs(layout) == {
        1: ("done", ""),
        2: ("stopped", "abandoned"),
        3: ("plan", ""),
    }
    assert _read(workspace, config, now=late)["runs_since_last_done"] == 2


def test_a_run_interrupted_in_its_listing_read_25_hours_later_is_ended_by_the_next_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    with (
        unittest.mock.patch.object(sync_run, "list_all", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        states.go_on(workspace, config, now=NOW + HOUR)
    later = NOW + 26 * HOUR

    found = _read(workspace, config, now=later)

    assert found["run"]["phase"] == "list"
    assert (found["state"], found["next_action"]) == (
        "next_run_ends_it",
        "end_it_and_begin_a_new_run",
    )
    assert found["needs_a_person"] is False
    state = status.status_lines(found)[1]
    assert "ends it and begins a new run" in state
    assert "by itself" not in state
    states.go_on(workspace, config, now=later)
    assert _runs(layout) == {
        1: ("done", ""),
        2: ("stopped", "abandoned"),
        3: ("done", ""),
    }


def test_a_run_stopped_at_its_plan_whose_types_were_mended_is_ended_by_the_next_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")
    layout = _layout(workspace, config)
    mended = _with_types(config, states.TYPES)

    found = _read(workspace, mended)

    assert (found["state"], found["next_action"]) == (
        "next_run_ends_it",
        "end_it_and_begin_a_new_run",
    )
    assert found["needs_a_person"] is False
    assert "kept other types than those configured now" in found["next"]
    assert "cannot get past" not in "\n".join(status.status_lines(found))
    states.go_on(workspace, mended, now=NOW + HOUR)
    assert _runs(layout) == {
        1: ("done", ""),
        2: ("stopped", "the configured types changed"),
        3: ("done", ""),
    }


def _agreement(found: dict[str, Any]) -> list[str]:
    """Say where the state, ``needs_a_person`` or the words disagree with ``next_action``."""
    action = found["next_action"]
    state = found["state"]
    text = "\n".join(status.status_lines(found))
    words = status.status_lines(found)[1]
    problems = []
    expected = {
        "begin_a_new_run": ("no_run_yet", "done", "planned", "ended_stopped"),
        "take_it_up": ("next_run_takes_it_up", "waits_for_a_person"),
        "end_it_and_begin_a_new_run": ("next_run_ends_it",),
        "finish_it": ("half_applied",),
        "wait": ("working",),
        "none": ("waits_for_a_person",),
    }
    if state not in expected[action]:
        problems.append(f"state {state} beside {action}")
    if action == "end_it_and_begin_a_new_run":
        if found["needs_a_person"]:
            problems.append("a person is needed where the next run ends the run")
        if "by itself" in text or "cannot get past" in text:
            problems.append(f"words that say otherwise: {words}")
    if state == "next_run_takes_it_up" and (
        found["needs_a_person"] or "by itself" not in words
    ):
        problems.append(f"taken up by itself, but: {words}")
    if state == "waits_for_a_person" and not found["needs_a_person"]:
        problems.append("waits for a person, but needs none")
    if "cannot get past" in text and not found["needs_a_person"]:
        problems.append("cannot get past, but needs no person")
    if "by itself" in words and found["needs_a_person"]:
        problems.append("by itself, but needs a person")
    return problems


def _stopped_on_the_fake(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> list[tuple[str, Workspace, RunConfig]]:
    """Make, on copies of the run done, a run stopped by each kind of stop."""
    made = []

    def site_broken(how: str) -> Callable[[Breaking], None]:
        def breaking(site: Breaking) -> None:
            site.down = how

        return breaking

    for how in ("429 10", "500", "unsendable"):
        workspace, config = _stopped_by_a_site(copy, site_broken(how))
        made.append((how, workspace, config))

    def refusing(site: Breaking) -> None:
        site.key_refused = True

    workspace, config = _stopped_by_a_site(copy, refusing)
    made.append(("key refused", workspace, config))
    patched = (
        ("Ctrl-C in the listing", sync_run, "list_all", KeyboardInterrupt()),
        ("a signal in the fetch", fetch, "fetch_all", SystemExit(143)),
        ("apply stop", apply_run, "apply_run", apply.ApplyStop("made up")),
    )
    for label, where, name, stop in patched:
        workspace, config = copy("done")
        with (
            unittest.mock.patch.object(where, name, side_effect=stop),
            pytest.raises(type(stop)),
        ):
            states.go_on(workspace, config, now=NOW + HOUR)
        made.append((label, workspace, config))
    return made


def test_the_state_its_words_and_needs_a_person_follow_the_next_action(
    templates: dict[str, Path],
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    tmp_path: Path,
) -> None:
    situations = []
    for state in states.STATES:
        situations.append((state, *_workspace(templates[state])))
    situations += _stopped_on_the_fake(copy)
    problems = []
    for label, workspace, config in situations:
        for types in (states.TYPES, states.MISTYPED):
            for hours in (2, 26):
                found = _read(
                    workspace, _with_types(config, types), now=NOW + hours * HOUR
                )
                for problem in _agreement(found):
                    problems.append(f"{label}, {types}, {hours} h: {problem}")
    for state in status.STATES:
        for problem in _agreement(_in_state(state, copy, tmp_path / state)):
            problems.append(f"{state}: {problem}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    ("state", "types", "hours", "expected"),
    [
        ("done", states.TYPES, 1, "begin_a_new_run"),
        ("stopped-at-plan", states.MISTYPED, 1, "take_it_up"),
        ("stopped-at-plan", states.TYPES, 1, "end_it_and_begin_a_new_run"),
        ("stopped-at-plan", states.MISTYPED, 25, "end_it_and_begin_a_new_run"),
        ("interrupted-in-fetch", states.TYPES, 1, "take_it_up"),
        ("interrupted-in-fetch", states.TYPES, 25, "take_it_up"),
        ("interrupted-in-fetch", states.MISTYPED, 1, "take_it_up"),
        ("interrupted-in-apply", states.TYPES, 1, "finish_it"),
        ("interrupted-in-apply", states.MISTYPED, 25, "finish_it"),
    ],
)
def test_status_says_what_the_next_run_does(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    state: str,
    types: tuple[str, ...],
    hours: int,
    expected: str,
) -> None:
    workspace, config = copy(state)
    config = _with_types(config, types)
    layout = _layout(workspace, config)
    now = NOW + hours * HOUR
    before = _runs(layout)
    last = max(before)
    taken_up = _taken_up(layout, last)

    said = _read(workspace, config, now=now)["next_action"]
    with contextlib.suppress(SyncStop):
        states.go_on(workspace, config, now=now)

    after = _runs(layout)
    begun = sorted(set(after) - set(before))
    was = before[last][0]
    if was in model.ENDING_PHASES:
        done = "begin_a_new_run" if begun else "nothing"
    elif begun and after[last][0] == model.STOPPED:
        done = "end_it_and_begin_a_new_run"
    elif not begun and _taken_up(layout, last) == taken_up + 1:
        finished = after[last][0] == model.DONE
        if was in model.APPLYING_PHASES and finished:
            done = "finish_it"
        else:
            done = "take_it_up"
    else:
        done = f"something else: {before} became {after}"
    assert said == done == expected


def test_an_unfinished_adoption_waits_for_a_person_and_no_run_goes_on(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    with Store(_layout(workspace, config).store) as store:
        store.begin_run(
            model.KIND_BASELINE, "1.2.3", utc_text(NOW + HOUR), types=states.TYPES
        )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == ("waits_for_a_person", "none")
    assert found["needs_a_person"] is True
    assert model.adoption_left("1.2.3") in found["next"]
    lines = status.status_lines(found)
    assert lines[1].startswith("State: an adoption begun by an earlier version")
    with pytest.raises(SyncStop, match="the baseline .* has not ended"):
        states.go_on(workspace, config, now=NOW + 2 * HOUR)


def test_an_unfinished_verify_is_named_and_changes_no_state(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    with Store(_layout(workspace, config).store) as store:
        verify = store.begin_run(
            model.KIND_VERIFY, "1.2.3", utc_text(NOW + HOUR), types=states.TYPES
        )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "done"
    assert found["unfinished_verify"] == {
        "name": verify.name,
        "started_at": utc_text(NOW + HOUR),
        "types": ["DMT", "RC", "SCP"],
        "stopped_by": None,
        "stop_words": None,
        "stopped_at": None,
    }
    # A verify that waits between two calls changes no line for a person.
    lines = status.status_lines(found)
    assert lines[1] == "State: the last run ended as done."
    assert _do(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in lines)


def test_a_run_ended_as_planned_is_planned(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    states.go_on(workspace, config, now=NOW + HOUR, plan_only=True)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == ("planned", "begin_a_new_run")
    assert found["needs_a_person"] is False
    assert found["run"]["ended_as"] == "planned"
    assert found["runs_since_last_done"] == 1


# Each class of stop, met on a real run, and what the next run makes of it.


def test_every_stop_the_sync_defines_is_classified_once() -> None:
    defined = {
        name
        for name, value in vars(errors).items()
        if inspect.isclass(value)
        and issubclass(value, BaseException)
        and value.__module__ == errors.__name__
    }
    stops = {SyncStop, *_subclasses(SyncStop)}
    named = defined | {each.__name__ for each in stops}

    assert defined == {
        "SyncStop",
        "UnexpectedAnswer",
        "FailuresInARow",
        "ListingInDoubt",
        "UnstorableName",
    }
    assert {"Refused", "ApplyStop"} <= named
    for name in named:
        assert (name in status.GOT_PAST_BY_ITSELF) != (
            name in status.WAITS_FOR_A_PERSON
        ), name
    assert not set(status.GOT_PAST_BY_ITSELF) & set(status.WAITS_FOR_A_PERSON)


def test_every_class_status_names_is_one_python_or_the_sync_defines() -> None:
    defined = {"KeyboardInterrupt", "SystemExit"}
    for module in pkgutil.iter_modules(sync_package.__path__):
        imported = importlib.import_module(f"{sync_package.__name__}.{module.name}")
        for name, value in vars(imported).items():
            if (
                inspect.isclass(value)
                and issubclass(value, BaseException)
                and value.__module__ == imported.__name__
            ):
                defined.add(name)

    named = {*status.GOT_PAST_BY_ITSELF, *status.WAITS_FOR_A_PERSON, *status._PHRASES}
    assert named - defined == set()


def _subclasses(kind: type) -> set[type]:
    found = set()
    for each in kind.__subclasses__():
        found |= {each, *_subclasses(each)}
    return found


def _slowed_down(how: str) -> Callable[[Breaking], None]:
    def breaking(site: Breaking) -> None:
        site.down = how

    return breaking


@pytest.mark.parametrize(
    ("breaking", "stopped_by", "words", "by_itself"),
    [
        (_slowed_down("429 10"), "SyncStop", "slow down 3 times", True),
        (_slowed_down("429 7200"), "SyncStop", "wait 7200 s", True),
        (_slowed_down("no answer"), "FailuresInARow", "failures in a row", True),
        (_slowed_down("unsendable"), "SyncStop", "cannot be sent", False),
    ],
    ids=["slow-down", "long-wait", "no-answer", "unsendable"],
)
def test_a_stop_of_the_site_is_got_past_by_the_next_run_or_waits_for_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    breaking: Callable[[Breaking], None],
    stopped_by: str,
    words: str,
    by_itself: bool,
) -> None:
    workspace, config = _stopped_by_a_site(copy, breaking)
    layout = _layout(workspace, config)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["run"]["phase"] == "fetch"
    assert found["run"]["stopped_by"] == stopped_by
    assert words in found["run"]["stop_words"]
    assert found["needs_a_person"] is not by_itself
    assert found["state"] == (
        "next_run_takes_it_up" if by_itself else "waits_for_a_person"
    )
    if by_itself:
        # On the site as it is now, the next run takes it up and ends it, its
        # wait for the slow-down kept in the store and waited out by itself.
        states.go_on(workspace, config, now=NOW + 2 * HOUR)
        assert _runs(layout) == {1: ("done", ""), 2: ("done", "")}


# NZGD asked for a wait of more than an hour. The store holds back for an hour
# only, so the lines for a person say when the next run may be given. The keys
# a program reads stay as they are.

LONG_WAIT = (
    " At the run's last stop NZGD asked for a wait of more than an hour: the"
    " line Do: says when the next run may be given."
)
"""The end of ``State:`` after such a stop."""


def _do(found: dict[str, Any]) -> str:
    """The line ``Do:`` of a status."""
    (do,) = [line for line in status.status_lines(found) if line.startswith("Do: ")]
    return do


def test_a_wait_of_more_than_an_hour_is_shown_with_the_time_it_ends(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))

    # An hour after the stop the store holds back no longer, but NZGD asked
    # for two hours.
    found = _read(workspace, config, now=NOW + 2 * HOUR)

    # The next run can go on with no person: the keys of a program stay.
    assert (found["state"], found["next_action"], found["needs_a_person"]) == (
        "next_run_takes_it_up",
        "take_it_up",
        False,
    )
    assert _keys(found) == list(KEYS)
    run = found["run"]
    assert run["stopped_at"] == utc_text(NOW + HOUR)
    lines = status.status_lines(found)
    assert lines[1] == (
        f"State: run {run['name']} stopped, and the next gex sync run goes on"
        " with it by itself." + LONG_WAIT
    )
    assert _do(found) == (
        f"Do: give gex sync run only after {utc_text(NOW + 3 * HOUR)}: NZGD asked"
        f" for a wait of 7200 s when the run stopped ({utc_text(NOW + HOUR)}),"
        " and by itself the next run holds back for an hour at most. It then"
        " goes on with the run by itself."
    )
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"
    text = "\n".join(lines)
    assert "when you choose" not in text
    assert "no person is needed" not in text
    # "An hour" in these words is the longest wait the client keeps.
    assert client._LONGEST_RETRY_AFTER == HOUR


def test_a_slow_down_of_an_hour_or_less_keeps_its_lines(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 10"))

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    lines = status.status_lines(found)
    assert lines[1] == (
        f"State: run {found['run']['name']} stopped, and the next gex sync run"
        " goes on with it by itself: no person is needed."
    )
    assert _do(found) == (
        "Do: give gex sync run when you choose: it goes on with the run by itself."
    )
    assert not any(line.startswith("Read:") for line in lines)


def test_a_wait_of_more_than_an_hour_is_shown_where_the_next_run_begins_a_new_one(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # NZGD asks for two days at the first request of a run, in its listing.
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.answer(1, 429, {"Retry-After": "172800"})
    with pytest.raises(SyncStop, match="to wait 172800 s"):
        states.run_once(workspace, config, site, clock)

    # An hour on, a run given now would still take the run up. But no run may
    # be given before NZGD's wait ends, and by then the run can no longer be
    # taken up: the lines say what a run given after the wait does.
    early = _read(workspace, config, now=NOW + 2 * HOUR)
    assert (early["state"], early["next_action"], early["needs_a_person"]) == (
        "next_run_takes_it_up",
        "take_it_up",
        False,
    )
    name = early["run"]["name"]
    assert early["run"]["take_up_until"] == utc_text(NOW + 25 * HOUR)
    early_lines = status.status_lines(early)
    assert early_lines[1] == (
        f"State: run {name} stopped, and a gex sync run given once NZGD's wait"
        " has passed ends it and begins a new run, which meets every safeguard"
        " again." + LONG_WAIT
    )
    assert _do(early) == (
        f"Do: give gex sync run only after {utc_text(NOW + 49 * HOUR)}: NZGD asked"
        f" for a wait of 172800 s when the run stopped ({utc_text(NOW + HOUR)}),"
        " and by itself the next run holds back for an hour at most. It then"
        " ends this run and begins a new one, since the run can be taken up only"
        f" before {utc_text(NOW + 25 * HOUR)}."
    )
    assert "goes on with" not in early_lines[1] + _do(early)

    # A run stopped before its fetch is ended by a run given 24 hours after
    # it began, or later: a day on, a day of NZGD's wait is still to come.
    found = _read(workspace, config, now=NOW + 26 * HOUR)

    assert (found["state"], found["next_action"], found["needs_a_person"]) == (
        "next_run_ends_it",
        "end_it_and_begin_a_new_run",
        False,
    )
    run = found["run"]
    lines = status.status_lines(found)
    assert lines[1] == (
        f"State: run {run['name']} has not ended, and the next gex sync run ends"
        " it and begins a new run, which meets every safeguard again." + LONG_WAIT
    )
    assert _do(found) == (
        f"Do: give gex sync run only after {utc_text(NOW + 49 * HOUR)}: NZGD asked"
        f" for a wait of 172800 s when the run stopped ({run['stopped_at']}),"
        " and by itself the next run holds back for an hour at most. It then"
        " ends this run and begins a new one."
    )
    assert run["stopped_at"] == utc_text(NOW + HOUR)
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"
    assert "no person is needed" not in "\n".join(lines)


@pytest.mark.parametrize(
    ("seconds", "taken_up"),
    [(7200, True), (24 * 3600 - 1, True), (24 * 3600, False)],
    ids=["two-hours", "a-second-before-the-day", "the-day"],
)
def test_a_wait_in_a_listing_says_whether_the_run_can_still_be_taken_up_after_it(
    copy: Callable[[str], tuple[Workspace, RunConfig]], seconds: int, taken_up: bool
) -> None:
    # A run stopped before its fetch is taken up only if the next run is given
    # less than 24 hours after it began. NZGD's wait is counted from the stop:
    # here the run stops at its first request, the second it began.
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.answer(1, 429, {"Retry-After": str(seconds)})
    with pytest.raises(SyncStop, match=f"to wait {seconds} s"):
        states.run_once(workspace, config, site, clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "next_run_takes_it_up"
    run = found["run"]
    assert (run["started_at"], run["stopped_at"]) == (
        utc_text(NOW + HOUR),
        utc_text(NOW + HOUR),
    )
    assert run["take_up_until"] == utc_text(NOW + 25 * HOUR)
    first = (
        f"Do: give gex sync run only after {utc_text(NOW + HOUR + seconds)}: NZGD"
        f" asked for a wait of {seconds} s when the run stopped"
        f" ({utc_text(NOW + HOUR)}), and by itself the next run holds back for an"
        " hour at most."
    )
    state = status.status_lines(found)[1]
    if taken_up:
        assert _do(found) == (
            first + " It then goes on with the run by itself, if it is given"
            f" before {utc_text(NOW + 25 * HOUR)}."
        )
        assert state == (
            f"State: run {run['name']} stopped, and the next gex sync run goes on"
            " with it by itself." + LONG_WAIT
        )
    else:
        assert _do(found) == (
            first + " It then ends this run and begins a new one, since the run"
            f" can be taken up only before {utc_text(NOW + 25 * HOUR)}."
        )
        assert "ends it and begins a new run" in state
    # What a run given at the end of the wait does is what the lines said.
    after = _read(workspace, config, now=NOW + HOUR + seconds)
    assert after["next_action"] == (
        "take_it_up" if taken_up else "end_it_and_begin_a_new_run"
    )


# NZGD asked a verify for a wait of more than an hour. No run waits for a
# verify, so a run could be given once the store holds back no longer. The
# lines for a person say when the next run or verify may be given, and the
# keys give the verify's last stop as they give a run's.

VERIFY_WAIT = (
    " At the last stop of verify {} NZGD asked for a wait of more than an hour:"
    " the line Do: says when the next run or verify may be given."
)
"""The end of ``State:`` after such a stop of a verify, without its name."""


def _verify_stopped(
    layout: SourceLayout, folder: Path, *, at: float, seconds: str = "7200"
) -> str:
    """Begin a verify at a time, and note that NZGD's request to wait
    ``seconds`` stopped it then, as ``gex sync verify`` notes a stop; give
    its name.

    The stop is made by the client itself, so that its words are the client's.
    """
    fake = FakeNzgd([])
    fake.answer(1, 429, {"Retry-After": seconds})
    with (
        Store(folder / "the-store-of-the-stop.sqlite") as another,
        pytest.raises(SyncStop, match=f"to wait {seconds} s") as stopped,
    ):
        make_api(fake, another, FakeTime(at)).count()
    with Store(layout.store) as store:
        verify = store.begin_run(
            model.KIND_VERIFY, "1.2.3", utc_text(at), types=states.TYPES
        )
        common.note_stop(
            store,
            verify,
            model.FETCH,
            stopped.value,
            lambda: utc_text(at),
            command=model.VERIFY_COMMAND,
        )
    return verify.name


def _after_the_verify(name: str, *, stopped: float, seconds: int = 7200) -> str:
    """The sentence of ``Do:`` that names the end of a verify's long wait."""
    return (
        f"ive gex sync run or gex sync verify only after"
        f" {utc_text(stopped + seconds)}: NZGD asked for a wait of {seconds} s"
        f" when verify {name} stopped ({utc_text(stopped)}), and by itself the"
        " next command holds back for an hour at most."
    )


def test_a_wait_asked_of_a_verify_is_shown_with_the_time_it_ends(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    workspace, config = copy("done")
    name = _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + HOUR)

    # An hour after the stop the store holds back no longer, but NZGD asked
    # for two hours.
    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    # The keys of the run stay: the last run ended as done.
    assert (found["state"], found["next_action"], found["needs_a_person"]) == (
        "done",
        "begin_a_new_run",
        False,
    )
    assert found["run"]["stop_words"] is None
    assert _keys(found) == list(KEYS)
    assert found["unfinished_verify"] == {
        "name": name,
        "started_at": utc_text(NOW + HOUR),
        "types": ["DMT", "RC", "SCP"],
        "stopped_by": "SyncStop",
        "stop_words": (
            "GET api.nzgd.org.nz/v1/Investigation/$count: 429; the API asks this"
            " client to wait 7200 s, more than the 3600 s it waits"
        ),
        "stopped_at": utc_text(NOW + HOUR),
    }
    lines = status.status_lines(found)
    assert lines[1] == "State: the last run ended as done." + VERIFY_WAIT.format(name)
    assert _do(found) == "Do: g" + _after_the_verify(name, stopped=NOW + HOUR)
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"
    assert "nothing is needed" not in "\n".join(lines)


def test_a_wait_asked_of_a_verify_is_not_shown_once_a_run_has_begun_since(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    workspace, config = copy("done")
    name = _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + HOUR)
    # A run given after the stop asks NZGD, which answers: it ends as done.
    # How that run went says more than the older stop of the verify.
    states.go_on(workspace, config, now=NOW + 4 * HOUR)

    found = _read(workspace, config, now=NOW + 5 * HOUR)

    assert found["state"] == "done"
    assert found["run"]["started_at"] == utc_text(NOW + 4 * HOUR)
    # The keys still give the verify's last stop: no call has taken it up.
    verify = found["unfinished_verify"]
    assert (verify["name"], verify["stopped_at"]) == (name, utc_text(NOW + HOUR))
    assert "wait 7200 s" in verify["stop_words"]
    lines = status.status_lines(found)
    assert lines[1] == "State: the last run ended as done."
    assert _do(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in lines)


def test_a_wait_asked_of_a_verify_is_shown_where_the_last_run_needs_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # A run ended since its listing was in doubt: a person must look. A
    # verify given after it was then asked to wait.
    workspace, config = copy("done")
    strict = RunConfig(
        config.source,
        {**config.source_options, "sync": {"max_records_gone": 0}},
        config.parameters,
        config.context,
    )
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.records = [row for row in site.nzgd.records if row["Id"] != 6]
    with pytest.raises(errors.ListingInDoubt):
        states.run_once(workspace, strict, site, clock)
    name = _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + 2 * HOUR)

    found = _read(workspace, config, now=NOW + 3 * HOUR + 1)

    assert (found["state"], found["needs_a_person"]) == ("ended_stopped", True)
    lines = status.status_lines(found)
    assert lines[1].endswith(
        "A person should look before the next run." + VERIFY_WAIT.format(name)
    )
    assert _do(found) == (
        "Do: read the report, fix what its stop names, then give gex sync run;"
        " the page under Read: says how, stop by stop. G"
        + _after_the_verify(name, stopped=NOW + 2 * HOUR)
    )


def test_a_wait_asked_of_a_verify_too_long_for_a_clock_is_shown_without_a_time(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    seconds = "9" * 20
    workspace, config = copy("done")
    name = _verify_stopped(
        _layout(workspace, config), tmp_path, at=NOW + HOUR, seconds=seconds
    )

    found = _read(workspace, config, now=NOW + 3 * HOUR)

    lines = status.status_lines(found)
    assert lines[1].endswith(VERIFY_WAIT.format(name))
    assert _do(found) == (
        "Do: give gex sync run or gex sync verify only after the wait of"
        f" {seconds} s that NZGD asked for has passed, counted from the time"
        f" verify {name} stopped ({utc_text(NOW + HOUR)}): by itself the next"
        " command holds back for an hour at most."
    )


def test_a_wait_asked_of_a_verify_is_shown_where_a_run_began_the_second_it_stopped(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # The times are kept to the second: where a run began the second the
    # verify stopped, the store cannot say which came first. The wait is
    # shown, since a wait shown too long does less harm than one hidden.
    workspace, config = copy("done")
    states.go_on(workspace, config, now=NOW + 4 * HOUR)
    name = _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + 4 * HOUR)

    found = _read(workspace, config, now=NOW + 5 * HOUR + 1)

    assert found["run"]["started_at"] == utc_text(NOW + 4 * HOUR)
    assert found["unfinished_verify"]["stopped_at"] == utc_text(NOW + 4 * HOUR)
    lines = status.status_lines(found)
    assert lines[1] == "State: the last run ended as done." + VERIFY_WAIT.format(name)
    assert _do(found) == "Do: g" + _after_the_verify(name, stopped=NOW + 4 * HOUR)


def test_a_verify_stopped_by_a_slow_down_of_an_hour_or_less_keeps_the_lines(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # The third 429 of a call, each asking for ten seconds: the store holds
    # the whole wait back, so the lines need say nothing.
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    fake = FakeNzgd([])
    for request in (1, 2, 3):
        fake.answer(request, 429, {"Retry-After": "10"})
    with (
        Store(tmp_path / "the-store-of-the-stop.sqlite") as another,
        pytest.raises(SyncStop, match="slow down 3 times") as stopped,
    ):
        make_api(fake, another, clock).count()
    with Store(_layout(workspace, config).store) as store:
        verify = store.begin_run(
            model.KIND_VERIFY, "1.2.3", utc_text(NOW + HOUR), types=states.TYPES
        )
        common.note_stop(
            store,
            verify,
            model.FETCH,
            stopped.value,
            lambda: utc_text(clock.now),
            command=model.VERIFY_COMMAND,
        )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    # The keys give the stop, as they give a run's.
    assert found["unfinished_verify"]["stopped_by"] == "SyncStop"
    assert found["unfinished_verify"]["stop_words"].endswith(
        "429; the API has asked this client to slow down 3 times"
    )
    lines = status.status_lines(found)
    assert lines[1] == "State: the last run ended as done."
    assert _do(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in lines)


@pytest.mark.parametrize(
    ("template", "state"),
    [
        ("stopped-at-plan", "waits_for_a_person"),
        ("interrupted-in-apply", "half_applied"),
    ],
)
def test_a_wait_asked_of_a_verify_is_not_shown_while_a_run_has_not_ended(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    tmp_path: Path,
    template: str,
    state: str,
) -> None:
    # A verify is refused while a run has not ended, so its last call came
    # before that run began. Here the store says otherwise, as a clock set
    # back could leave it: the lines of the run stay as they are, since the
    # run began after the verify's last call whatever the times say.
    workspace, config = copy(template)
    before = status.status_lines(_read(workspace, config, now=NOW + 3 * HOUR))
    _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + 2 * HOUR)

    found = _read(workspace, config, now=NOW + 3 * HOUR)

    assert found["state"] == state
    assert utc_seconds(found["run"]["started_at"]) < NOW + 2 * HOUR
    assert "wait 7200 s" in found["unfinished_verify"]["stop_words"]
    assert status.status_lines(found) == before


def test_a_wait_too_long_for_a_clock_in_a_listing_says_that_a_new_run_begins(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # No clock can show the end of this wait: it ends after the time until
    # which the run stopped in its listing can be taken up.
    seconds = "9" * 20
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.answer(1, 429, {"Retry-After": seconds})
    with pytest.raises(SyncStop, match=f"to wait {seconds} s"):
        states.run_once(workspace, config, site, clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "next_run_takes_it_up"
    assert "ends it and begins a new run" in status.status_lines(found)[1]
    assert _do(found) == (
        "Do: give gex sync run only after the wait under Why: has passed, counted"
        f" from the time the run stopped ({utc_text(NOW + HOUR)}): by itself the"
        " next run holds back for an hour at most. It then ends this run and"
        " begins a new one, since the run can be taken up only before"
        f" {utc_text(NOW + 25 * HOUR)}."
    )


def test_a_wait_too_long_for_a_clock_is_shown_without_a_time(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # The longest number of seconds the client reads: no clock shows its end.
    seconds = "9" * 20
    workspace, config = _stopped_by_a_site(copy, _slowed_down(f"429 {seconds}"))

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    lines = status.status_lines(found)
    assert f"wait {seconds} s" in next(
        line for line in lines if line.startswith("Why: ")
    )
    assert lines[1].endswith(LONG_WAIT)
    assert _do(found) == (
        "Do: give gex sync run only after the wait under Why: has passed, counted"
        f" from the time the run stopped ({utc_text(NOW + HOUR)}): by itself the"
        " next run holds back for an hour at most. It then goes on with the run"
        " by itself."
    )


def test_a_wait_of_more_than_an_hour_is_shown_beside_a_plan_let_through(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # The plan under the typo fetches no file, so its fetch asks NZGD nothing.
    # The stop is made by the client itself, so that its words are the
    # client's, and given in place of the fetch.
    fake = FakeNzgd([])
    fake.answer(1, 429, {"Retry-After": "7200"})
    with (
        Store(tmp_path / "another-store.sqlite") as another,
        pytest.raises(SyncStop, match="to wait 7200 s") as stopped,
    ):
        make_api(fake, another, FakeTime(NOW + HOUR)).count()
    workspace, config = _let_through_then_stopped(
        copy, fetch, "fetch_all", stopped.value
    )

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["needs_a_person"]) == (
        "next_run_takes_it_up",
        False,
    )
    run = found["run"]
    assert run["safeguards_let_through"] == LET_THROUGH
    lines = status.status_lines(found)
    _, do_end = _let_through_lines(run["name"])
    assert lines[1] == (
        f"State: run {run['name']} stopped, and the next gex sync run goes on"
        " with it by itself: it carries out the plan that --allow-large-plan let"
        " through, so a person should check that plan first." + LONG_WAIT
    )
    assert _do(found) == (
        f"Do: give gex sync run only after {utc_text(NOW + 3 * HOUR)}: NZGD asked"
        f" for a wait of 7200 s when the run stopped ({run['stopped_at']}), and"
        " by itself the next run holds back for an hour at most. Read the plan"
        " (the file under Plan:) before you give it." + do_end
    )
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"


# What status no longer tells of such a wait. It reads the wait from one stop
# alone: the last of the run, or of the verify, that has not ended. So a
# later stop, or an end by hand, takes the wait out of what status says,
# while the wait that NZGD asked for still holds. The README says so under
# "What status cannot see", and these tests hold what it says. The report
# keeps every stop, with its time and the seconds, in its list of events.


def _report_with_the_stop(report: str) -> str:
    """A report as one line, checked to hold a stop by a wait of 7200 s."""
    flat = " ".join(Path(report).read_text(encoding="utf-8").split())
    assert "the API asks this client to wait 7200 s, more than" in flat
    return flat


def test_a_run_given_too_early_and_cut_off_while_it_holds_back_hides_the_wait(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
    # A minute after the stop a person gives the run again, and cuts it off
    # (Ctrl-C) while it holds back: it has asked NZGD nothing.
    cut = CutOffTime(NOW + HOUR + 60)
    site = Breaking(states.now_site(cut))
    with pytest.raises(KeyboardInterrupt):
        states.run_once(workspace, config, site, cut)
    assert (cut.sleeps, site.requests) == ([3540.0], [])

    # The store holds back no longer, but NZGD asked for two hours.
    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    # The stop of the call cut off is now the run's last, and has no words.
    run = found["run"]
    assert (found["state"], found["needs_a_person"]) == (
        "next_run_takes_it_up",
        False,
    )
    assert (run["stopped_by"], run["stop_words"], run["stopped_at"]) == (
        "KeyboardInterrupt",
        None,
        utc_text(NOW + HOUR + 60),
    )
    lines = status.status_lines(found)
    assert lines[1] == (
        f"State: run {run['name']} stopped, and the next gex sync run goes on"
        " with it by itself: no person is needed."
    )
    assert _do(found) == (
        "Do: give gex sync run when you choose: it goes on with the run by itself."
    )
    assert not any(line.startswith("Read:") for line in lines)
    # The report still gives the stop that NZGD's wait is counted from.
    assert (
        f"{utc_text(NOW + HOUR)} stopped: in phase fetch, SyncStop:"
        in _report_with_the_stop(run["report"])
    )


def test_a_run_taken_up_too_early_and_killed_while_it_holds_back_hides_the_wait(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
    # A kill leaves no stop: the call noted that it took the run up, and
    # nothing after.
    with Store(_layout(workspace, config).store) as store:
        store.add_event(2, "taken up", "at phase fetch", now=utc_text(NOW + HOUR + 60))

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    run = found["run"]
    assert (found["state"], found["needs_a_person"]) == (
        "next_run_takes_it_up",
        False,
    )
    assert (run["stopped_by"], run["stop_words"], run["stopped_at"]) == (
        None,
        None,
        None,
    )
    lines = status.status_lines(found)
    assert _do(found) == (
        "Do: give gex sync run when you choose: it goes on with the run by itself."
    )
    assert not any(line.startswith("Read:") for line in lines)
    assert (
        f"{utc_text(NOW + HOUR)} stopped: in phase fetch, SyncStop:"
        in _report_with_the_stop(run["report"])
    )


def test_a_run_ended_by_hand_after_a_long_wait_hides_the_wait(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
    clock = FakeTime(NOW + HOUR + 60)
    states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    run = found["run"]
    assert (found["state"], found["needs_a_person"]) == ("ended_stopped", False)
    assert (run["note"], run["stopped_by"], run["stop_words"]) == (
        "abandoned by hand",
        None,
        None,
    )
    lines = status.status_lines(found)
    assert _do(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in lines)
    assert (
        f"{utc_text(NOW + HOUR)} stopped: in phase fetch, SyncStop:"
        in _report_with_the_stop(run["report"])
    )


# The key nzgd_wait_until, for a program. It reads every stop since the last
# run that ended as done, not the last one alone, so it keeps the wait in each
# case above where the lines for a person name it no longer. A run that ended
# as done after a stop asked NZGD and was answered: it clears the stop.


def _a_run_stops_at_a_wait(
    workspace: Workspace, config: RunConfig, *, at: float, seconds: int = 7200
) -> None:
    """Give a run at a time on a site that asks it to wait ``seconds``: it stops then."""
    clock = FakeTime(at)
    site = Breaking(states.now_site(clock))
    site.down = f"429 {seconds}"
    with pytest.raises(SyncStop, match=f"to wait {seconds} s"):
        states.run_once(workspace, config, site, clock)


def _wait_key(found: dict[str, Any]) -> tuple[str | None, bool]:
    """The keys ``nzgd_wait_until`` and ``nzgd_wait_unknown`` of a status."""
    return found["nzgd_wait_until"], found["nzgd_wait_unknown"]


def test_the_wait_key_is_the_stop_plus_its_seconds(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["run"]["stopped_at"] == utc_text(NOW + HOUR)
    assert _wait_key(found) == (utc_text(NOW + HOUR + 7200), False)
    # The key reads no clock: once the wait has passed, it still gives its end.
    later = _read(workspace, config, now=NOW + 5 * HOUR)
    assert _wait_key(later) == (utc_text(NOW + HOUR + 7200), False)


def test_the_wait_key_keeps_a_wait_that_a_cut_off_command_hid(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # NZGD asks the run to wait three hours.
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 10800"))
    # A minute after the stop a person gives the run again, and cuts it off
    # (Ctrl-C) while it holds back: it has asked NZGD nothing.
    cut = CutOffTime(NOW + HOUR + 60)
    site = Breaking(states.now_site(cut))
    with pytest.raises(KeyboardInterrupt):
        states.run_once(workspace, config, site, cut)
    assert (cut.sleeps, site.requests) == ([3540.0], [])

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    # The lines for a person name no wait: the run's last stop is the Ctrl-C.
    assert found["run"]["stopped_by"] == "KeyboardInterrupt"
    assert _do(found) == (
        "Do: give gex sync run when you choose: it goes on with the run by itself."
    )
    assert not any(line.startswith("Read:") for line in status.status_lines(found))
    # The key still gives the end of the wait.
    assert _wait_key(found) == (utc_text(NOW + 4 * HOUR), False)


def test_a_verifys_wait_is_kept_while_no_run_ended_as_done_after_it(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # The verify stops after the last run that ended as done.
    workspace, config = copy("done")
    done_at = _read(workspace, config)["last_done"]["ended_at"]
    name = _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + HOUR)
    assert utc_seconds(done_at) < NOW + HOUR
    # A run is given before the verify's wait of two hours has passed, and is
    # cut off (Ctrl-C) in its listing: it does not end as done.
    with (
        unittest.mock.patch.object(sync_run, "list_all", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        states.go_on(workspace, config, now=NOW + 2 * HOUR)

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    # The lines for a person name no wait: a run began after the verify
    # stopped, and its last stop is the Ctrl-C.
    assert found["state"] == "next_run_takes_it_up"
    assert found["last_done"]["ended_at"] == done_at
    assert found["unfinished_verify"]["name"] == name
    assert found["run"]["stopped_by"] == "KeyboardInterrupt"
    assert not any(line.startswith("Read:") for line in status.status_lines(found))
    # The key still gives the end of the verify's wait.
    assert _wait_key(found) == (utc_text(NOW + 3 * HOUR), False)


@pytest.mark.parametrize("kind", ["run", "verify"])
def test_the_wait_key_leaves_out_a_stop_before_the_last_run_that_ended_as_done(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path, kind: str
) -> None:
    # A run, or a verify, stops at NZGD's wait of two hours.
    if kind == "run":
        workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
    else:
        workspace, config = copy("done")
        _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + HOUR)
    before = _read(workspace, config, now=NOW + 2 * HOUR)
    assert _wait_key(before) == (utc_text(NOW + 3 * HOUR), False)
    # A run given after the wait asks NZGD, is answered, and ends as done.
    states.go_on(workspace, config, now=NOW + 4 * HOUR)

    found = _read(workspace, config, now=NOW + 4 * HOUR + 1)

    assert found["state"] == "done"
    assert found["last_done"]["ended_at"] == utc_text(NOW + 4 * HOUR)
    assert _wait_key(found) == (None, False)


def test_an_unknown_wait_is_cleared_by_a_run_that_ends_as_done(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # NZGD asks for the most seconds the client reads: no clock shows the end.
    seconds = "9" * 20
    workspace, config = _stopped_by_a_site(copy, _slowed_down(f"429 {seconds}"))
    before = _read(workspace, config, now=NOW + 2 * HOUR)
    assert _wait_key(before) == (None, True)
    # A person finds out from NZGD what is wrong, then gives a run, which
    # takes the stopped run up and ends as done.
    states.go_on(workspace, config, now=NOW + 3 * HOUR)

    found = _read(workspace, config, now=NOW + 3 * HOUR + 1)

    assert found["state"] == "done"
    assert found["last_done"]["name"] == before["run"]["name"]
    assert _wait_key(found) == (None, False)


@pytest.mark.parametrize("kind", ["run", "verify"])
def test_the_wait_key_keeps_a_wait_after_an_end_by_hand(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path, kind: str
) -> None:
    if kind == "run":
        workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
        clock = FakeTime(NOW + HOUR + 60)
        states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)
    else:
        workspace, config = copy("done")
        _verify_stopped(_layout(workspace, config), tmp_path, at=NOW + HOUR)
        clock = FakeTime(NOW + HOUR + 60)
        sync_verify.abandon(workspace, config, others=False, clock=clock.clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    # The lines for a person name no wait: the run or the verify keeps no stop.
    assert found["unfinished_verify"]["name"] is None
    lines = status.status_lines(found)
    assert _do(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in lines)
    # The key still gives the end of the wait.
    assert _wait_key(found) == (utc_text(NOW + 3 * HOUR), False)


@pytest.mark.parametrize(
    ("verify_seconds", "latest"),
    [(172800, NOW + HOUR + 172800), (3700, NOW + 4 * HOUR)],
    ids=["the-earlier-stop-ends-later", "the-later-stop-ends-later"],
)
def test_the_wait_key_is_the_latest_of_two_waits(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    tmp_path: Path,
    verify_seconds: int,
    latest: float,
) -> None:
    # A verify stops at a wait, then a run begun after it stops at a wait of
    # two hours. The key is the end that comes last, whichever stop came last.
    workspace, config = copy("done")
    _verify_stopped(
        _layout(workspace, config),
        tmp_path,
        at=NOW + HOUR,
        seconds=str(verify_seconds),
    )
    _a_run_stops_at_a_wait(workspace, config, at=NOW + 2 * HOUR)

    found = _read(workspace, config, now=NOW + 2 * HOUR + 1)

    assert found["run"]["stopped_at"] == utc_text(NOW + 2 * HOUR)
    assert found["unfinished_verify"]["stopped_at"] == utc_text(NOW + HOUR)
    assert _wait_key(found) == (utc_text(latest), False)


def test_the_wait_key_is_unknown_where_no_clock_can_show_the_end(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    # NZGD asks a verify for the most seconds the client reads.
    workspace, config = copy("done")
    _verify_stopped(
        _layout(workspace, config), tmp_path, at=NOW + HOUR, seconds="9" * 20
    )

    alone = _read(workspace, config, now=NOW + 2 * HOUR)

    assert _wait_key(alone) == (None, True)
    # A run begun since stops at a wait whose end a clock can show: the key
    # gives that end, and still says that the end of a wait is not known.
    _a_run_stops_at_a_wait(workspace, config, at=NOW + 2 * HOUR)
    both = _read(workspace, config, now=NOW + 2 * HOUR + 1)
    assert _wait_key(both) == (utc_text(NOW + 4 * HOUR), True)


def test_the_wait_key_is_null_with_no_such_stop(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    none = _read(*states.make_workspace(tmp_path / "none", states.TYPES))
    done = _read(*copy("done"))
    # A 429 that asks for an hour or less: the third stops the run, and the
    # store holds the whole wait back.
    slowed = _read(*_stopped_by_a_site(copy, _slowed_down("429 10")))

    assert none["state"] == "no_run_yet"
    assert done["state"] == "done"
    assert "slow down 3 times" in slowed["run"]["stop_words"]
    for found in (none, done, slowed):
        assert _wait_key(found) == (None, False)


def test_the_wait_key_is_null_while_a_command_works(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = _stopped_by_a_site(copy, _slowed_down("429 7200"))
    lock = _layout(workspace, config).lock

    with hold(lock, shared=False, holder=f"gex sync run {workspace.root}"):
        working = _read(workspace, config, now=NOW + 2 * HOUR)

    assert working["state"] == "working"
    assert _wait_key(working) == (None, False)
    # Once the command has ended, the store is read, and the key gives the wait.
    after = _read(workspace, config, now=NOW + 2 * HOUR)
    assert _wait_key(after) == (utc_text(NOW + 3 * HOUR), False)


def test_an_answer_not_expected_waits_for_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.answer(1, 302)
    with pytest.raises(errors.UnexpectedAnswer):
        states.run_once(workspace, config, site, clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["needs_a_person"]) == ("waits_for_a_person", True)
    assert found["run"]["stopped_by"] == "UnexpectedAnswer"


@pytest.mark.parametrize(
    ("where", "stop", "state", "by_itself"),
    [
        (fetch, SystemExit(143), "next_run_takes_it_up", True),
        (
            apply_run,
            apply.ApplyStop("made up: a folder to mend"),
            "half_applied",
            False,
        ),
        (apply_run, SystemExit(129), "half_applied", True),
        (fetch, KeyboardInterrupt(), "next_run_takes_it_up", True),
    ],
    ids=["terminated-in-fetch", "apply-stop", "hung-up-in-apply", "ctrl-c"],
)
def test_a_stop_in_the_fetch_or_the_apply_is_classified_by_its_class(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    where: object,
    stop: BaseException,
    state: str,
    by_itself: bool,
) -> None:
    workspace, config = copy("done")
    name = "fetch_all" if where is fetch else "apply_run"
    with (
        unittest.mock.patch.object(where, name, side_effect=stop),
        pytest.raises(type(stop)),
    ):
        states.go_on(workspace, config, now=NOW + HOUR)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == state
    assert found["needs_a_person"] is not by_itself
    assert found["run"]["stopped_by"] == type(stop).__name__
    lines = status.status_lines(found)
    (why,) = [line for line in lines if line.startswith("Why:")]
    phrase: dict[str, str] = {
        "SystemExit": f"Why: ended by a signal ({stop}).",
        "ApplyStop": "Why: the plan cannot be carried out safely: made up: a"
        " folder to mend.",
        "KeyboardInterrupt": "Why: interrupted from the keyboard (Ctrl-C).",
    }
    assert why == phrase[type(stop).__name__]
    if state == "half_applied":
        assert found["next_action"] == "finish_it"
        person = "A person must look first" in lines[1]
        assert person is not by_itself
        # Next says what the next run does, and, where a person must look,
        # that it stopped there before.
        assert found["next"].startswith(
            f"the next gex sync run takes run {found['run']['name']} up at its"
            " phase apply and tries to finish it"
        )
        again = (
            "it stopped there before, and stops the same way until a person fixes"
            " the cause" in found["next"]
        )
        assert again is not by_itself
        do = (
            "Do: read the report, fix what its stop names, then give gex sync run,"
            " which finishes the run; until then gex index and gex extract are"
            " refused. The page under Read: says how, stop by stop."
        )
        assert (do in lines) is not by_itself


def test_a_run_ended_in_doubt_is_ended_stopped_and_waits_for_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    strict = RunConfig(
        config.source,
        {**config.source_options, "sync": {"max_records_gone": 0}},
        config.parameters,
        config.context,
    )
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    site.nzgd.records = [row for row in site.nzgd.records if row["Id"] != 6]
    with pytest.raises(errors.ListingInDoubt):
        states.run_once(workspace, strict, site, clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == (
        "ended_stopped",
        "begin_a_new_run",
    )
    assert found["needs_a_person"] is True
    assert found["run"]["stopped_by"] == "ListingInDoubt"
    assert "the listing is in doubt" in found["run"]["note"]
    lines = status.status_lines(found)
    assert lines[1].endswith("A person should look before the next run.")


def test_a_run_whose_listing_is_short_is_ended_stopped_and_needs_no_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    clock = FakeTime(NOW + HOUR)
    site = states.now_site(clock)
    # The two counts of the listing, before and after it, say more records
    # than it gave.
    site.nzgd.answer(1, 200, body=b"10")
    site.nzgd.answer(4, 200, body=b"10")
    with pytest.raises(errors.ListingInDoubt, match="the listing is short"):
        states.run_once(workspace, config, site, clock)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == (
        "ended_stopped",
        "begin_a_new_run",
    )
    assert found["needs_a_person"] is False
    assert found["run"]["stopped_by"] == "ListingInDoubt"
    assert found["run"]["note"].startswith("the listing is short")
    # The next run lists again, and gets on.
    states.go_on(workspace, config, now=NOW + 2 * HOUR)
    assert _runs(layout)[3] == ("done", "")


def test_a_listing_short_three_nights_running_is_told_in_do_while_no_person_is_needed(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # A listing short for good: each night's run ends as stopped by itself.
    assert status.RUNS_NOT_DONE_IN_A_ROW == 3
    workspace, config = copy("done")
    told = "runs in a row have not ended as done"
    for night in (1, 2, 3):
        clock = FakeTime(NOW + night * 24 * HOUR)
        site = states.now_site(clock)
        site.nzgd.answer(1, 200, body=b"10")
        site.nzgd.answer(4, 200, body=b"10")
        with pytest.raises(errors.ListingInDoubt, match="the listing is short"):
            states.run_once(workspace, config, site, clock)

        found = _read(workspace, config, now=NOW + night * 24 * HOUR + HOUR)

        assert (
            found["state"],
            found["needs_a_person"],
            found["runs_since_last_done"],
        ) == ("ended_stopped", False, night)
        (do,) = [line for line in status.status_lines(found) if line.startswith("Do: ")]
        assert (told in do) is (night == 3)

    assert do == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
        " But 3 runs in a row have not ended as done: if that goes on, a person"
        " should read their reports."
    )
    assert _keys(found) == list(KEYS)

    # The fourth night the key is refused: a person is needed, and Do: says
    # what the person does, without the sentence.
    clock = FakeTime(NOW + 4 * 24 * HOUR)
    site = Breaking(states.now_site(clock))
    site.key_refused = True
    with pytest.raises(SyncStop):
        states.run_once(workspace, config, site, clock)

    found = _read(workspace, config, now=NOW + 4 * 24 * HOUR + HOUR)

    assert (
        found["state"],
        found["needs_a_person"],
        found["runs_since_last_done"],
    ) == ("waits_for_a_person", True, 4)
    (do,) = [line for line in status.status_lines(found) if line.startswith("Do: ")]
    assert told not in do


def test_runs_given_with_plan_only_count_among_the_runs_not_done(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    for night in (1, 2, 3):
        states.go_on(workspace, config, now=NOW + night * 24 * HOUR, plan_only=True)

    found = _read(workspace, config, now=NOW + 3 * 24 * HOUR + HOUR)

    assert (found["state"], found["runs_since_last_done"]) == ("planned", 3)
    (do,) = [line for line in status.status_lines(found) if line.startswith("Do: ")]
    assert "But 3 runs in a row have not ended as done" in do
    # As the README's row says.
    words = " ".join(README.read_text(encoding="utf-8").split())
    assert (
        "A run given with `--plan-only` counts too, so a person who gives several"
        " plans in a row sees the sentence that `Do:` then adds, and may pass over"
        " it."
    ) in words


def test_the_readme_names_the_runs_in_a_row_after_which_do_tells() -> None:
    words = " ".join(README.read_text(encoding="utf-8").split())
    changes = " ".join((README.parent / "CHANGELOG.md").read_text("utf-8").split())

    assert (
        f"Where no person is needed but {status.RUNS_NOT_DONE_IN_A_ROW} runs or more"
        " in a row have not ended as done (`runs_since_last_done`), `Do:` adds so"
    ) in words
    assert (
        f"where no person is needed but {status.RUNS_NOT_DONE_IN_A_ROW} runs or more"
        " in a row have not ended as done"
    ) in changes


RUN_RECIPE = README.parent / "docs" / "tasks" / "run-a-sync-and-a-build.md"
"""The run recipe, whose step 2 gives the rules for a program as the README does."""


def _rules_for_a_program(page: Path) -> str:
    """The rules for a program that runs the sync, as a page gives them."""
    words = " ".join(page.read_text(encoding="utf-8").split())
    first = "- It wakes a person when `gex sync status` exits with 1"
    last = "for a refusal and for a crash alike."
    start = words.index(first)
    assert words.count(first) == 1
    return words[start : words.index(last, start) + len(last)]


def test_the_rules_for_a_program_are_the_same_in_the_readme_and_the_run_recipe() -> (
    None
):
    rules = _rules_for_a_program(README)

    assert _rules_for_a_program(RUN_RECIPE) == rules
    # First: with an error, the JSON holds none of the keys the other rules read.
    assert rules.startswith(
        "- It wakes a person when `gex sync status` exits with 1: its JSON then"
        " holds `error`, and none of the keys that the rules below read. For"
        " `older_schema` it may first give one `gex sync run`, which brings the"
        " store to this version of gex."
    )
    # The number that Do: tells after is the one a program wakes a person at.
    assert (
        f"It wakes a person when `runs_since_last_done` reaches"
        f" {status.RUNS_NOT_DONE_IN_A_ROW}, or when `last_done.ended_at` is older"
    ) in rules
    # A run that stops at its fetch each night is the same run, taken up: the
    # count does not grow, and only the age tells, so the time is a must.
    assert (
        "Those who run the program must choose that time, such as three times the"
        " time between two runs: a run that stops at its fetch each night is taken"
        " up as the same run, so `runs_since_last_done` does not grow, and only the"
        " age of `last_done.ended_at` tells."
    ) in rules
    assert (
        f"A run given with `--plan-only` counts among the"
        f" {status.RUNS_NOT_DONE_IN_A_ROW} too: where a person gave several plans in"
        " a row, the person woken may pass over it."
    ) in rules
    # A run refused while another command holds the lock is tried again: a
    # reader may begin between status and the run.
    assert (
        "leaves `run.name`, `run.phase` and `run.stopped_at` as they were, it reads"
        " status once more. If status shows a holder (`working_now` is `true`, or"
        " `readers` is not empty or is `null`, which counts as a reader that may be"
        " there), it tries again later; if no holder shows, or the same happens"
        " three times in a row, it wakes a person."
    ) in rules
    words = " ".join(README.read_text(encoding="utf-8").split())
    assert "Status cannot tell a stop that passes from one that lasts." in words
    assert (
        "A run that stops at its fetch each night is taken up as the same run, so"
        " `runs_since_last_done` does not grow: for it, only the age of"
        " `last_done.ended_at` tells."
    ) in words


def _planting(where: str) -> Callable[..., Any]:
    """Wrap ``fetch.fetch_all``: plant a file in staging, then fetch.

    ``where`` is ``"record"``, for a file where the folder of record 8 (the
    record new since the run done) goes, or ``"staging"``, for a file in
    place of staging itself.
    """
    fetch_all = fetch.fetch_all

    def planting(
        api: Any, blobs: Any, store: Any, run: Any, layout: Any, now: Any
    ) -> Any:
        if where == "record":
            layout.staging.mkdir(parents=True, exist_ok=True)
            (layout.staging / "8").write_text("made up")
        else:
            shutil.rmtree(layout.staging, ignore_errors=True)
            layout.staging.write_text("made up")
        return fetch_all(api, blobs, store, run, layout, now)

    return planting


def test_a_file_where_a_record_folder_goes_in_staging_is_got_past_by_itself(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    with (
        unittest.mock.patch.object(fetch, "fetch_all", side_effect=_planting("record")),
        pytest.raises(
            SyncStop, match="the sweep at the start of the next call removes it"
        ),
    ):
        states.go_on(workspace, config, now=NOW + HOUR)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["needs_a_person"]) == ("next_run_takes_it_up", False)
    assert found["run"]["phase"] == "fetch"
    states.go_on(workspace, config, now=NOW + 2 * HOUR)
    assert _runs(layout)[2] == ("done", "")


def test_a_file_in_place_of_staging_waits_for_a_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    with (
        unittest.mock.patch.object(
            fetch, "fetch_all", side_effect=_planting("staging")
        ),
        pytest.raises(SyncStop, match="until a person fixes it"),
    ):
        states.go_on(workspace, config, now=NOW + HOUR)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["needs_a_person"]) == ("waits_for_a_person", True)
    # The next run cannot get past it until a person mends it: it is refused
    # before it begins, where it makes the source's folders.
    with pytest.raises(FileExistsError):
        states.go_on(workspace, config, now=NOW + 2 * HOUR)
    assert _read(workspace, config, now=NOW + 2 * HOUR)["state"] == "waits_for_a_person"
    layout.staging.unlink()
    states.go_on(workspace, config, now=NOW + 3 * HOUR)
    assert _runs(layout)[2] == ("done", "")


def test_the_records_listed_of_each_type_are_those_the_sync_counts(
    templates: dict[str, Path],
) -> None:
    compared = 0
    for state in states.STATES:
        workspace, config = _workspace(templates[state])
        found = _read(workspace, config)
        with Store(_layout(workspace, config).store) as store:
            for run in (found["run"], found["last_done"]):
                if run["listed_of_type"] is None:
                    continue
                run_id = int(run["name"].rsplit("-", 1)[1])
                counted = common.listed_of_type(store, run_id, run["types"])
                assert run["listed_of_type"] == counted, state
                compared += 1
    assert compared >= len(states.STATES)


@pytest.mark.parametrize("refusal", ["others-may-write", "no-key"])
def test_a_run_refused_before_it_begins_leaves_status_as_it_was(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    monkeypatch: pytest.MonkeyPatch,
    refusal: str,
) -> None:
    # What status cannot see: a gex sync run refused before it begins writes
    # nothing to the store, so a program must also treat a run that exits
    # non-zero and leaves run.name, run.phase and run.stopped_at as they
    # were as one that needs a person.
    workspace, config = copy("stopped-at-plan")
    layout = _layout(workspace, config)
    later = NOW + HOUR
    before = _read(workspace, config, now=later)
    monkeypatch.delenv(common.KEY_VARIABLE, raising=False)
    if refusal == "others-may-write":
        monkeypatch.setenv(common.KEY_VARIABLE, KEY)
        layout.root.chmod(0o770)
    clock = FakeTime(later)
    refused = SyncStop if refusal == "others-may-write" else MissingSecretError
    words = "chmod -R g-w,o-w" if refusal == "others-may-write" else common.KEY_VARIABLE

    with pytest.raises(refused, match=words):
        sync_run.run(
            workspace,
            config,
            plan_only=False,
            allow_large_plan=False,
            transport=states.now_site(clock),
            clock=clock.clock,
            sleep=clock.sleep,
        )

    after = _read(workspace, config, now=later)
    shown = ("name", "phase", "stopped_at", "stop_words")
    assert [after["run"][key] for key in shown] == [before["run"][key] for key in shown]
    assert after == before
    layout.root.chmod(0o700)


def test_a_run_abandoned_by_hand_is_ended_stopped_and_needs_no_person(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")
    clock = FakeTime(NOW + HOUR)
    states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert (found["state"], found["next_action"]) == (
        "ended_stopped",
        "begin_a_new_run",
    )
    assert found["needs_a_person"] is False
    assert found["run"]["note"] == "abandoned by hand"
    assert found["run"]["stopped_by"] is None


def test_a_run_cut_off_after_it_was_taken_up_is_taken_up_by_itself(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # The run stopped for a person at its plan; the person mended nothing and
    # it was taken up, then cut off (a kill) with no word: its last call
    # noted no stop, so the stop at the plan is no longer the last.
    workspace, config = copy("stopped-at-plan")
    layout = _layout(workspace, config)
    with Store(layout.store) as store:
        store.add_event(2, "taken up", "at phase plan", now=utc_text(NOW + HOUR))

    found = _read(workspace, config, now=NOW + 2 * HOUR)

    assert found["state"] == "next_run_takes_it_up"
    assert found["needs_a_person"] is False
    assert found["run"]["stopped_by"] is None
    (why,) = [line for line in status.status_lines(found) if line.startswith("Why:")]
    assert "cut off" in why


@pytest.mark.parametrize(
    ("stopped_by", "words", "why"),
    [
        ("KeyboardInterrupt", "", "interrupted from the keyboard (Ctrl-C)."),
        ("SystemExit", "143", "ended by a signal (143)."),
        ("TransportError", "made up", "no answer from the network: made up."),
        (
            "FailuresInARow",
            "made up",
            "NZGD or the network failed 10 times in a row: made up.",
        ),
        (
            "UnexpectedAnswer",
            "made up",
            "NZGD gave an answer the sync was not built for: made up.",
        ),
        ("Refused", "made up", "NZGD refuses the key: made up."),
        ("ListingInDoubt", "made up", "the listing is in doubt: made up."),
        ("UnstorableName", "made up", "a name that cannot be stored: made up."),
        (
            "ApplyStop",
            "made up",
            "the plan cannot be carried out safely: made up.",
        ),
        ("StoreError", "made up", "the sync's store refused a change: made up."),
        ("RowRefused", "made up", "the sync's store refused a row: made up."),
        ("SyncStop", "made up. Then more", "made up."),
        ("OSError", "made up", "an error (OSError): made up."),
        ("OSError", "", "an error (OSError)."),
    ],
)
def test_why_says_in_plain_words_what_stopped_the_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    stopped_by: str,
    words: str,
    why: str,
) -> None:
    workspace, config = copy("stopped-at-plan")
    stop = (
        f"in phase plan, {stopped_by}: {words}"
        if words
        else f"in phase plan, {stopped_by}"
    )
    with Store(_layout(workspace, config).store) as store:
        store.add_event(2, "stopped", stop, now=utc_text(NOW + HOUR))

    found = _read(workspace, config)

    assert found["run"]["stopped_by"] == stopped_by
    assert f"Why: {why}" in status.status_lines(found)


@pytest.mark.parametrize("state", status.STATES)
def test_do_says_what_a_person_does_and_read_is_there_only_when_one_must(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path, state: str
) -> None:
    found = _in_state(state, copy, tmp_path)

    lines = status.status_lines(found)
    (do,) = [line for line in lines if line.startswith("Do: ")]
    reads = [line for line in lines if line.startswith("Read: ")]
    assert len(reads) == found["needs_a_person"]
    assert lines.index(do) == lines.index(f"Next: {found['next']}.") + 1
    if found["needs_a_person"]:
        assert "the page under Read:" in do
    else:
        assert "Read:" not in do


# Status reads and never writes.


def test_status_never_makes_migrates_or_writes_the_store(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    for state in states.STATES:
        workspace, config = copy(state)
        folder = workspace.root.parent
        before = _tree(folder)

        _read(workspace, config)
        for extra in ([], ["--json"]):
            result = runner.invoke(app, ["sync", "status", str(workspace.root), *extra])
            assert result.exit_code == 0, result.output

        assert _tree(folder) == before, state

    # A store of an earlier schema version is not brought on, nor one of a
    # later version touched: each is refused in one line, or, under --json,
    # in one JSON object that names the kind of the refusal.
    for version, words, kind in (
        (1, "next gex sync run brings it", "older_schema"),
        (99, "does not know", "newer_schema"),
    ):
        workspace, config = copy("done")
        _set_version(_layout(workspace, config).store, version)
        before = _tree(workspace.root.parent)

        result = runner.invoke(app, ["sync", "status", str(workspace.root)])

        assert result.exit_code == 1
        assert result.stdout == ""
        (line,) = result.stderr.splitlines()
        assert line.startswith("Error: the sync's store ")
        assert f"schema version {version}" in line
        assert words in line
        assert _error_of(workspace) == (kind, line.removeprefix("Error: "))
        assert _tree(workspace.root.parent) == before


def _error_of(workspace: Workspace | Path) -> tuple[str, str]:
    """Run ``gex sync status --json`` that fails: the kind and words of its error."""
    root = workspace.root if isinstance(workspace, Workspace) else workspace
    result = runner.invoke(app, ["sync", "status", str(root), "--json"])
    assert result.exit_code == 1
    assert result.stderr == ""
    found = json.loads(result.stdout)
    assert list(found) == ["format", "error"]
    assert found["format"] == status.FORMAT
    assert list(found["error"]) == ["kind", "words"]
    assert found["error"]["kind"] in status.ERROR_KINDS
    (words,) = found["error"]["words"].splitlines()
    # Paths are given whole, as in the status itself.
    assert "/../" not in words
    return found["error"]["kind"], words


def _set_version(store: Path, version: int) -> None:
    """Write another schema version into a store, as an earlier or later gex would."""
    with contextlib.closing(sqlite3.connect(store)) as connection, connection:
        connection.execute("UPDATE store_info SET schema_version = ?", (version,))


@pytest.mark.parametrize(
    ("made", "words"),
    [
        (b"made up: not a database\n" * 200, "cannot be read (file is not a database)"),
        (None, "is not a sync store: it has no table store_info"),
    ],
    ids=["not-a-database", "not-a-sync-store"],
)
def test_a_file_that_is_not_a_sync_store_is_refused_in_one_line(
    tmp_path: Path, made: bytes | None, words: str
) -> None:
    workspace, config = states.make_workspace(tmp_path, states.TYPES)
    store = _layout(workspace, config).store
    store.parent.mkdir(parents=True)
    if made is None:
        with contextlib.closing(sqlite3.connect(store)) as connection, connection:
            connection.execute("CREATE TABLE made_up (n INTEGER)")
    else:
        store.write_bytes(made)
    before = _tree(tmp_path)

    result = runner.invoke(app, ["sync", "status", str(workspace.root)])

    assert result.exit_code == 1
    (line,) = result.stderr.splitlines()
    assert words in line
    kind = "other" if made else "not_a_sync_store"
    assert _error_of(workspace) == (kind, line.removeprefix("Error: "))
    assert _tree(tmp_path) == before


def test_a_store_with_no_run_yet_is_no_run_yet(tmp_path: Path) -> None:
    # A store a refused command made, before any run began.
    workspace, config = states.make_workspace(tmp_path, states.TYPES)
    layout = _layout(workspace, config)
    layout.state.mkdir(parents=True)
    Store(layout.store).close()

    found = _read(workspace, config)

    assert (found["state"], found["next_action"]) == ("no_run_yet", "begin_a_new_run")
    assert found["run"]["name"] is found["last_done"]["name"] is None
    assert found["runs_since_last_done"] == 0
    assert found["configured_not_in_last_done"] is None


def test_a_stop_that_names_an_option_in_its_first_sentence_shows_none(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("stopped-at-plan")
    for option in DANGEROUS:
        with Store(_layout(workspace, config).store) as store:
            store.add_event(
                2,
                "stopped",
                f"in phase plan, SyncStop: made up: give gex sync run {option} to go"
                " on. Then more",
                now=utc_text(NOW + HOUR),
            )

        found = _read(workspace, config)

        assert found["run"]["stop_words"] == "made up: give gex sync run"
        shown = json.dumps(found) + "\n".join(status.status_lines(found))
        for each in DANGEROUS:
            assert each not in shown


def test_status_reads_a_folder_it_cannot_write_as_one_it_can(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    for state in states.STATES:
        workspace, config = copy(state)
        folder = workspace.root.parent
        before = _tree(folder)
        writable = _read(workspace, config)

        with _read_only(folder):
            unwritable = _read(workspace, config)
            result = runner.invoke(app, ["sync", "status", str(workspace.root)])
            assert result.exit_code == 0, result.output

        assert unwritable == writable, state
        assert _tree(folder) == before, state


CUT_OFF = """
import os
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("PRAGMA wal_autocheckpoint = 0")
connection.execute("UPDATE run SET note = 'written by a command cut off'")
os._exit(0)
"""
"""A command that writes the store and is cut off before it closes it: the
write is in the store's log (``sync.sqlite-wal``), not yet in the store."""


@needs_permissions
def test_a_log_left_by_a_command_cut_off_is_read_or_refused_in_one_line(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    store = _layout(workspace, config).store
    subprocess.run([sys.executable, "-I", "-c", CUT_OFF, str(store)], check=True)
    log = store.with_name("sync.sqlite-wal")
    index = store.with_name("sync.sqlite-shm")
    assert log.stat().st_size > 0
    folder = workspace.root.parent
    names = set(_tree(folder))

    # Read through the log, where the caller can write and where it cannot.
    # Where it can, SQLite may write the log's index (sync.sqlite-shm); the
    # store and the log are left byte for byte as they were.
    held = (store.read_bytes(), log.read_bytes())
    assert _read(workspace, config)["run"]["note"] == "written by a command cut off"
    assert (store.read_bytes(), log.read_bytes()) == held
    with _read_only(folder):
        found = _read(workspace, config)
    assert found["run"]["note"] == "written by a command cut off"
    assert set(_tree(folder)) == names
    # As the README says.
    assert (
        "Where the index is there, status reads the log through it, whether the"
        " caller may write in `state/` or not."
    ) in " ".join(README.read_text(encoding="utf-8").split())

    # Without the log's index, a reader must write one beside the store.
    index.unlink()
    before = _tree(folder)
    with _read_only(folder):
        result = runner.invoke(app, ["sync", "status", str(workspace.root)])
    assert result.exit_code == 1
    (line,) = result.stderr.splitlines()
    owner = pwd.getpwuid(os.getuid()).pw_name
    assert line.startswith(f"Error: the sync's store {store.resolve()} cannot be read")
    # The caller owns the folder: no other account is named.
    assert line.endswith(
        f"which SQLite can take in only by writing in {store.resolve().parent}, and"
        " here it could not. The next gex sync run takes the changes in, and then"
        " gex sync status can read the store. Nothing was changed"
    )
    assert "run as" not in line
    with _read_only(folder):
        assert _error_of(workspace) == (
            "left_by_a_command_cut_off",
            line.removeprefix("Error: "),
        )
    # Given by another account, the words name the folder's owner.
    with (
        _read_only(folder),
        unittest.mock.patch.object(
            status.os, "geteuid", return_value=_an_account_not(os.getuid())
        ),
    ):
        _, words = _error_of(workspace)
    other = pwd.getpwuid(_an_account_not(os.getuid())).pw_name
    assert words.endswith(
        f"and here it could not: gex sync status runs as {other}, and the folder is"
        f" owned by {owner}. The next gex sync run, run as {owner}, takes the"
        " changes in, and then gex sync status can read the store. Nothing was"
        " changed"
    )
    assert _tree(folder) == before


def _an_account_not(uid: int) -> int:
    """The id of an account of this machine other than ``uid``."""
    return next(user.pw_uid for user in pwd.getpwall() if user.pw_uid != uid)


# The JSON, the README, and the command.


def _in_state(
    state: str, copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> dict[str, Any]:
    """Read status in a state of ``status.STATES``, made by real runs."""
    if state == "no_run_yet":
        workspace, config = states.make_workspace(tmp_path / "none", states.TYPES)
        return _read(workspace, config)
    built = {
        "done": "done",
        "waits_for_a_person": "stopped-at-plan",
        "next_run_ends_it": "stopped-at-plan",
        "next_run_takes_it_up": "interrupted-in-fetch",
        "half_applied": "interrupted-in-apply",
        "working": "done",
        "planned": "done",
        "ended_stopped": "stopped-at-plan",
    }
    workspace, config = copy(built[state])
    clock = FakeTime(NOW + HOUR)
    if state == "next_run_ends_it":
        # The typo in types mended: the next run ends the run at its plan.
        config = _with_types(config, states.TYPES)
    if state == "planned":
        states.go_on(workspace, config, now=NOW + HOUR, plan_only=True)
    if state == "ended_stopped":
        states.run_once(workspace, config, states.now_site(clock), clock, abandon=True)
    if state == "working":
        lock = _layout(workspace, config).lock
        with hold(
            lock, shared=False, holder=f"gex sync run --abandon {workspace.root}"
        ):
            return _read(workspace, config)
    return _read(workspace, config)


@pytest.mark.parametrize("state", status.STATES)
def test_the_json_has_every_key_in_every_state(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path, state: str
) -> None:
    found = _in_state(state, copy, tmp_path)

    assert found["state"] == state
    assert found["format"] == status.FORMAT
    assert found["next_action"] in status.NEXT_ACTIONS
    assert _keys(found) == list(KEYS)
    assert json.loads(json.dumps(found)) == found


@pytest.mark.parametrize("state", status.STATES)
def test_status_names_no_option_that_carries_out_or_ends_a_run(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path, state: str
) -> None:
    found = _in_state(state, copy, tmp_path)

    shown = json.dumps(found) + "\n".join(status.status_lines(found))
    for option in DANGEROUS:
        assert option not in shown


def test_the_readme_lists_every_key_of_the_json() -> None:
    text = README.read_text(encoding="utf-8")
    start = text.index("### How the sync stands: `gex sync status`")
    end = re.compile(r"^##+ ", flags=re.MULTILINE).search(text, start + 1)
    assert end is not None
    section = text[start : end.start()]
    listed = re.findall(r"^\| `([\w.]+)` \|", section, flags=re.MULTILINE)

    assert listed == list(status.KEYS)
    for state in status.STATES:
        assert f"`{state}`" in section, state
    for action in status.NEXT_ACTIONS:
        assert f"`{action}`" in section, action


def test_gex_sync_status_exits_0_on_a_read_and_1_on_a_failure(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    workspace, _ = copy("stopped-at-plan")

    result = runner.invoke(app, ["sync", "status", str(workspace.root), "--json"])

    assert result.exit_code == 0, result.output
    found = json.loads(result.stdout)
    # The command reads the clock: the made-up run began a year before, so
    # the next run ends it.
    assert found["state"] == "next_run_ends_it"
    assert _keys(found) == list(KEYS)
    result = runner.invoke(app, ["sync", "status", str(workspace.root)])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0].startswith("Data folder: ")
    assert lines[1].startswith("State: ")
    for start in (
        "Run: ",
        "Why: ",
        "Types: ",
        "Next: ",
        "Do: ",
        "Report: ",
        "Plan: ",
        "Log: ",
    ):
        assert any(line.startswith(start) for line in lines), start

    nothing = runner.invoke(app, ["sync", "status", str(tmp_path / "nowhere")])
    assert nothing.exit_code == 1
    (line,) = nothing.stderr.splitlines()
    assert line.startswith("Error: configuration file not found")
    assert _error_of(tmp_path / "nowhere") == ("other", line.removeprefix("Error: "))


def test_the_readme_lists_every_kind_of_error_of_the_json() -> None:
    text = README.read_text(encoding="utf-8")
    start = text.index("### How the sync stands: `gex sync status`")
    end = re.compile(r"^##+ ", flags=re.MULTILINE).search(text, start + 1)
    section = text[start : end.start() if end else len(text)]

    assert status.ERROR_KINDS == (
        "older_schema",
        "newer_schema",
        "not_a_sync_store",
        "left_by_a_command_cut_off",
        "other",
    )
    for kind in status.ERROR_KINDS:
        assert f"`{kind}`" in section, kind
    words = " ".join(section.split())
    assert (
        "may add a value of `state`, of `next_action` or of the `kind` of `error`"
        in words
    )
    assert "treats a value it does not know as one that needs a person" in words


def test_the_help_of_gex_sync_status_says_what_it_reads_and_its_exit_status() -> None:
    result = runner.invoke(app, ["sync", "status", "--help"])

    assert result.exit_code == 0
    words = " ".join(result.output.replace("│", " ").split())
    assert "without asking NZGD anything and without the key" in words
    assert "Exit status 0 when the state was read, whatever it is" in words
    assert "--json" in words
    for option in DANGEROUS:
        assert option not in words
    # Status holds the lock shared for an instant, and SQLite may write the
    # log's index: no word says that it takes no lock or only reads.
    listed = runner.invoke(app, ["sync", "--help"])
    short = " ".join(listed.output.replace("│", " ").split())
    assert "the next run will do; asks NZGD nothing" in short
    for claim in ("reads only", "read only", "no lock", "writes nothing"):
        assert claim not in words + short


def _without_times(text: str, root: str) -> str:
    """Put words in place of the times and of the data folder, to compare outputs."""
    text = text.replace(root, "<root>")
    text = re.sub(r"\d{8}T\d{6}Z", "<start>", text)
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "<time>", text)


def test_the_readme_shows_what_status_prints_for_a_run_stopped_at_its_plan(
    templates: dict[str, Path],
) -> None:
    text = README.read_text(encoding="utf-8")
    start = text.index("For a run that stopped at its plan, it prints this")
    start = text.index("```text\n", start) + len("```text\n")
    shown = text[start : text.index("```\n", start)]
    workspace, config = _workspace(templates["stopped-at-plan"])
    found = _read(workspace, config)

    printed = "\n".join(status.status_lines(found)) + "\n"

    root = str(Path(found["data_folder"]).parent)
    assert _without_times(shown, "/srv/geotech_data") == _without_times(printed, root)


# Readers of the mirror, and what a build would read.


HOLDER = """
import sys
from pathlib import Path

from geotech_extract.locks import hold

with hold(Path(sys.argv[1]), shared=True, holder=sys.argv[2]):
    print("held", flush=True)
    sys.stdin.read()
"""
"""Hold a lock shared, as gex index or gex extract does, until stdin closes."""


@contextlib.contextmanager
def _held_shared(lock: Path, holder: str) -> Generator[subprocess.Popen]:
    """Hold a lock shared in another process for a block."""
    child = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(lock), holder],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "held\n"
        yield child
    finally:
        if child.poll() is None:
            assert child.stdin is not None
            child.stdin.close()
        child.wait(timeout=60)


def test_a_command_that_reads_the_mirror_is_a_reader_and_a_dead_one_is_not(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    lock = _layout(workspace, config).lock
    assert _read(workspace, config)["readers"] == []
    # A reader killed: its note stays, and is passed over.
    with _held_shared(lock, f"gex index {workspace.root}") as dead:
        dead.kill()
    (dead_note,) = locks._notes_folder(lock).glob("*.json")
    left = dead_note.read_bytes()

    with _held_shared(lock, f"gex extract {workspace.root}") as reader:
        found = _read(workspace, config)
        # Status writes nothing: the dead reader's note stays where it is.
        assert dead_note.read_bytes() == left
        # A gex sync run given now is refused, as the line says.
        clock = FakeTime(NOW + HOUR)
        with pytest.raises(LockHeldError):
            states.run_once(workspace, config, states.now_site(clock), clock)

    (seen,) = found["readers"]
    assert seen == {"command": "gex extract", "pid": reader.pid, "since": seen["since"]}
    assert (found["state"], found["working_now"], found["held_by"]) == (
        "done",
        False,
        None,
    )
    assert f"Readers: gex extract (process {reader.pid}, since {seen['since']})." in (
        line := "\n".join(status.status_lines(found))
    )
    assert (
        "They read the mirror or the catalog: a gex sync run given now is refused"
        " until they end." in line
    )
    assert _read(workspace, config)["readers"] == []


@needs_permissions
def test_readers_are_null_where_the_notes_cannot_be_read(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    lock = _layout(workspace, config).lock
    with _held_shared(lock, f"gex extract {workspace.root}"):
        notes = locks._notes_folder(lock)
        notes.chmod(0o000)
        try:
            found = _read(workspace, config)
        finally:
            notes.chmod(0o700)

    assert found["readers"] is None
    # The text says that they are not known, and what a reader does.
    (line,) = [
        line for line in status.status_lines(found) if line.startswith("Readers:")
    ]
    assert line == (
        "Readers: not known: their notes cannot be read here. A gex sync run given"
        " now is refused while a gex index or a gex extract reads the mirror or"
        " the catalog."
    )


@needs_permissions
def test_a_reader_whose_note_cannot_be_read_is_not_listed(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # As the README says: so an empty list does not promise that a run given
    # now is not refused.
    workspace, config = copy("done")
    lock = _layout(workspace, config).lock
    with _held_shared(lock, f"gex extract {workspace.root}"):
        (note,) = locks._notes_folder(lock).glob("*.json")
        note.chmod(0o000)
        try:
            found = _read(workspace, config)
        finally:
            note.chmod(0o600)

    assert found["readers"] == []
    words = " ".join(README.read_text(encoding="utf-8").split())
    assert (
        "A reader whose note cannot be read, or is not yet written, is not listed:"
        " so an empty list does not promise that a `gex sync run` given now is not"
        " refused."
    ) in words


@needs_permissions
def test_a_reader_that_could_not_write_a_note_is_not_listed(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    # As for a reader under an account that may read the sync's folder and
    # not write in it: it holds the lock shared with no note.
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    with (
        _read_only(layout.state),
        _held_shared(layout.lock, f"gex extract {workspace.root}"),
    ):
        assert list(locks._notes_folder(layout.lock).glob("*.json")) == []
        found = _read(workspace, config)

    assert found["readers"] == []
    assert found["working_now"] is False
    words = " ".join(README.read_text(encoding="utf-8").split())
    assert (
        "Nor is a reader that could not write a note, such as one under an account"
        " that may read the folder and not write in it."
    ) in words


def _as_gex_index_states(workspace: Workspace, config: RunConfig) -> dict[str, Any]:
    """What gex index would state now of the sync: its catalog and last run."""
    layout = _layout(workspace, config)
    stated = statements.begin_the_index(
        layout.catalog, statements.syncs_of_the_catalog(workspace, config), {}, {}
    )
    (source,) = stated["source"]
    return {
        "last_run_that_moved": source["last_run"],
        "catalog_sha256": stated["catalog"]["sha256"],
    }


def test_mirror_is_what_gex_index_would_state_in_every_made_up_state(
    templates: dict[str, Path],
    copy: Callable[[str], tuple[Workspace, RunConfig]],
    tmp_path: Path,
) -> None:
    for state in states.STATES:
        workspace, config = _workspace(templates[state])
        found = _read(workspace, config)
        assert found["mirror"] == _as_gex_index_states(workspace, config), state
        assert found["mirror"]["last_run_that_moved"] is not None
    # Where the store is not read, both are null.
    for state in ("working", "no_run_yet"):
        found = _in_state(state, copy, tmp_path / state)
        assert found["mirror"] == {
            "last_run_that_moved": None,
            "catalog_sha256": None,
        }, state


def test_a_run_that_moved_a_file_is_the_last_run_that_moved(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    before = _read(workspace, config)["mirror"]

    states.go_on(workspace, config, now=NOW + HOUR)

    after = _read(workspace, config)["mirror"]
    assert after["last_run_that_moved"] != before["last_run_that_moved"]
    assert after["last_run_that_moved"]["run_id"] == 2
    assert after["catalog_sha256"] != before["catalog_sha256"]
    assert after == _as_gex_index_states(workspace, config)


def test_a_run_that_changed_only_the_details_of_a_record_changes_the_catalog_only(
    copy: Callable[[str], tuple[Workspace, RunConfig]],
) -> None:
    workspace, config = copy("done")
    layout = _layout(workspace, config)
    before = _read(workspace, config)["mirror"]
    clock = FakeTime(NOW + HOUR)
    site = states.before_site(clock)
    site.nzgd.records[0]["Remarks"] = "made up: changed"

    states.run_once(workspace, config, site, clock)

    assert _runs(layout)[2] == ("done", "")
    after = _read(workspace, config)["mirror"]
    assert after["last_run_that_moved"] == before["last_run_that_moved"]
    assert after["catalog_sha256"] != before["catalog_sha256"]
    assert after == _as_gex_index_states(workspace, config)


@pytest.mark.parametrize(
    ("holder", "command"),
    [
        ("gex sync run /made/up/workspace", "gex sync run"),
        ("gex sync run --abandon made-up-workspace", "gex sync run"),
        ("gex sync verify made-up-workspace", "gex sync verify"),
        ("gex extract made-up-workspace", "gex extract"),
        ("gex index /made/up/workspace", "gex index"),
        ("made-up --option /a/path", "made-up"),
    ],
)
def test_a_holder_is_named_by_its_command_alone(holder: str, command: str) -> None:
    assert status._command(holder) == command


def test_verify_wait_in_same_second_as_last_done_is_kept(
    copy: Callable[[str], tuple[Workspace, RunConfig]], tmp_path: Path
) -> None:
    workspace, config = copy("done")
    at = utc_seconds(_read(workspace, config)["last_done"]["ended_at"])
    _verify_stopped(_layout(workspace, config), tmp_path, at=at + 0.2)
    assert _wait_key(_read(workspace, config)) == (utc_text(at + 7200), False)
