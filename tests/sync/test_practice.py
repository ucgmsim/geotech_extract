"""The practice data folder, and ``python -m tests.sync.practice``.

A practice data folder is a made-up sync, made by real runs on the made-up
NZGD of ``tests/sync/`` (``tests/sync/states.py``), and marked by the file
``practice-folder.txt`` beside its ``state/``. ``gex sync run`` and
``gex sync verify`` are refused on it where they would read the key, before
any run is begun or taken up: no request can reach NZGD. The commands that
ask NZGD nothing (``gex sync status``, ``gex sync run --abandon``) work on it
as on real data. The practice command (``tests/sync/practice.py``) makes such
a folder in a chosen state, and gives the steps that ask NZGD on it, against
the made-up NZGD.

Every test here sets ``NZGD_API_KEY`` to a made-up key, and gives the
commands a transport that fails at any request: no test asks the network
anything or reads a real key.
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import unittest.mock
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, closing
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.sync import common
from geotech_extract.sync import run as sync_run
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.transport import KEY_HEADER, Response
from geotech_extract.workspace import Workspace
from tests.sync import practice, states
from tests.sync.fake_api import KEY, START
from tests.sync.fake_blobs import FakeSite
from tests.test_docs import (
    _SHELL_LANGUAGES,
    PRACTISE_THE_SYNC,
    RECOVER_RECIPE,
    ROOT,
    Block,
    _command_lines,
    _gex_words,
    _practice_words,
    _printed_together,
    _prose,
    _section_blocks,
)

NOW = START
"""When the last run of each practice folder of the tests began."""
HOUR = 3600.0
MADE_UP_KEY = "made-up-key-that-is-not-the-fake-one"
"""A key set in the environment, as a person's real key would be. The fake
NZGD of the tests refuses it."""

runner = CliRunner()


class NoNetwork:
    """A transport that fails at any request, and counts them."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        self.requests.append((method, url))
        raise AssertionError(f"a request was made: {method} {url}")


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> NoNetwork:
    """Make every ``gex`` command send its requests to :class:`NoNetwork`,
    with a made-up key set."""
    transport = NoNetwork()
    monkeypatch.setattr(common, "default_transport", lambda: transport)
    monkeypatch.setenv(common.KEY_VARIABLE, MADE_UP_KEY)
    return transport


def _layout(folder: Path) -> SourceLayout:
    workspace = Workspace(folder / "workspace")
    return source_layout(workspace, load_config(workspace.config_path))


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every name under a folder, with the bytes of each file (None for a folder)."""
    found: dict[str, bytes | None] = {}
    for each in sorted(folder.rglob("*")):
        name = each.relative_to(folder).as_posix()
        found[name] = None if each.is_dir() else each.read_bytes()
    return found


def _rows(store: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every table of a store, read without writing a byte."""
    if not store.exists():
        return {}
    uri = f"file:{store}?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        tables = [
            name
            for (name,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        found = {}
        for table in tables:
            rows = con.execute(f"SELECT * FROM {table}").fetchall()
            # A table may have no rowid to order by: the rows are sorted here.
            found[table] = sorted(rows, key=repr)
        return found


def _one_line(result: Result) -> str:
    """The one line of a command that ended with ``Error: ...`` and status 1."""
    assert result.exit_code == 1, result.output
    (line,) = result.output.splitlines()
    assert line.startswith("Error: "), line
    assert "Traceback" not in result.output
    return line


def _refusal(layout: SourceLayout) -> str:
    """The line of a gex sync command refused on a practice data folder."""
    return (
        f"Error: {layout.root} is a practice data folder (it holds"
        " practice-folder.txt): gex sync never reads NZGD_API_KEY for it, so"
        " nothing is asked of NZGD. Practise this step with the practice"
        " command, from the repository: python -m tests.sync.practice run <the"
        " practice folder>. Nothing was asked, and no run was changed"
    )


def _with_a_store(folder: Path) -> None:
    states.build(folder, "done", now=NOW, practice=True)


def _with_no_store(folder: Path) -> None:
    """A practice folder whose make stopped before its first run made the store."""
    states.make_workspace(folder, states.TYPES)
    states.mark_as_practice(folder)


@pytest.mark.parametrize(
    ("make", "command"),
    [
        pytest.param(_with_a_store, "run", id="sync run, with a store"),
        pytest.param(_with_no_store, "run", id="sync run, with no store"),
        pytest.param(_with_a_store, "verify", id="sync verify"),
    ],
)
def test_a_practice_folder_is_never_given_the_key(
    tmp_path: Path,
    no_network: NoNetwork,
    make: Callable[[Path], None],
    command: str,
) -> None:
    make(tmp_path)
    layout = _layout(tmp_path)
    data = tmp_path / "data"
    before, rows = _tree(data), _rows(layout.store)

    result = runner.invoke(app, ["sync", command, str(tmp_path / "workspace")])

    assert _one_line(result) == _refusal(layout)
    assert no_network.requests == []
    assert _rows(layout.store) == rows
    after = _tree(data)
    if rows:
        assert after == before
    else:
        # What every gex sync run makes before it reads anything: the empty
        # folders of the sync, and its lock. No store is made.
        made = {
            "nzgd/archive": None,
            "nzgd/mirror": None,
            "nzgd/staging": None,
            "nzgd/state": None,
            "nzgd/state/lock": b"",
            "nzgd/state/lock.holders": None,
            "nzgd/state/runs": None,
        }
        assert after == {**before, **made}
        assert not layout.store.exists()


def test_abandon_on_a_practice_folder_needs_no_key(
    tmp_path: Path, no_network: NoNetwork, monkeypatch: pytest.MonkeyPatch
) -> None:
    states.build(tmp_path, "stopped-at-plan", now=NOW, practice=True)
    layout = _layout(tmp_path)
    marker = layout.root / common.PRACTICE_MARKER
    monkeypatch.delenv(common.KEY_VARIABLE)
    workspace = str(tmp_path / "workspace")

    result = runner.invoke(app, ["sync", "run", workspace, "--abandon"])

    assert result.exit_code == 0, result.output
    assert result.stdout.endswith(
        "abandoned at phase plan: it is ended as stopped, and nothing was moved;"
        " the next gex sync run begins a new run, which lists the source again\n"
    )
    assert no_network.requests == []
    assert marker.read_text(encoding="utf-8") == states.PRACTICE_TEXT
    status = runner.invoke(app, ["sync", "status", workspace])
    assert status.exit_code == 0, status.output
    assert "State: the last run was ended as stopped (abandoned by hand)." in (
        status.stdout.splitlines()
    )


# The practice command: python -m tests.sync.practice.


def _make(
    folder: Path, state: str, capsys: pytest.CaptureFixture[str]
) -> tuple[Workspace, SourceLayout]:
    """Make a practice folder with the practice command, as a person does."""
    assert practice.main(["make", str(folder), "--state", state]) == 0
    assert capsys.readouterr().out == (
        f"Made a practice sync in {folder}, state {state}: the workspace"
        f" {folder / 'workspace'} and the data folder {folder / 'data' / 'nzgd'}"
        " (marked as practice: gex sync never reads the API key for it). Next:"
        f" gex sync status {folder / 'workspace'}\n"
    )
    return Workspace(folder / "workspace"), _layout(folder)


def _runs(layout: SourceLayout) -> list[tuple[str, str]]:
    """Each run of kind run, in order: its phase, and its note."""
    uri = f"file:{layout.store}?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        rows = con.execute(
            "SELECT phase, note FROM run WHERE kind = 'run' ORDER BY run_id"
        ).fetchall()
    return [(phase, note or "") for phase, note in rows]


def _status(workspace: Workspace) -> tuple[dict[str, Any], list[str]]:
    """What gex sync status says of a workspace: its JSON, and its lines."""
    as_json = runner.invoke(app, ["sync", "status", str(workspace.root), "--json"])
    assert as_json.exit_code == 0, as_json.output
    as_lines = runner.invoke(app, ["sync", "status", str(workspace.root)])
    assert as_lines.exit_code == 0, as_lines.output
    return json.loads(as_json.stdout), as_lines.stdout.splitlines()


PRACTICE_LINE = (
    "This is a practice data folder: the steps that ask NZGD run with"
    " python -m tests.sync.practice run."
)
"""The line of gex sync status for a practice data folder."""


def test_the_practice_run_goes_on_through_the_fake(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, "interrupted-in-fetch", capsys)
    assert _status(workspace)[0]["state"] == "next_run_takes_it_up"

    assert practice.main(["run", str(folder)]) == 0

    printed = capsys.readouterr().out
    name = _status(workspace)[0]["run"]["name"]
    assert printed == (
        f"run {name}: 2 files fetched, 1 archived, 0 renamed; the report is"
        f" {layout.run_dir(name) / 'report.txt'}\n"
    )
    assert _runs(layout) == [("done", ""), ("done", "")]
    found, lines = _status(workspace)
    assert (found["state"], found["practice"]) == ("done", True)
    assert PRACTICE_LINE in lines
    assert (layout.mirror / "8").is_dir()
    assert no_network.requests == []
    marker = layout.root / common.PRACTICE_MARKER
    assert marker.read_text(encoding="utf-8") == states.PRACTICE_TEXT


def test_the_typo_state_is_the_recipe_example(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, "stopped-at-plan", capsys)
    found = _status(workspace)[0]
    name = found["run"]["name"]
    plan = (layout.run_dir(name) / "plan.tsv").read_text(encoding="utf-8")

    assert practice.main(["run", str(folder)]) == 1

    error = capsys.readouterr().err.splitlines()[-1]
    assert error.startswith(f"Error: run {name} stops at its plan, which trips 2")
    for words in (
        "records with files in the mirror that left the configured types",
        "no record of type SPC is listed",
    ):
        assert words in error
        assert words in found["run"]["stop_words"]
    assert found["configured_types"] == ["DMT", "RC", "SPC"]
    # Section 5 of the recipe: seven files of the four CPT records to archive.
    archived = [line for line in plan.splitlines() if "\tarchive\t" in line]
    assert len(archived) == 7
    assert all(line.endswith("\trecord left the configured types") for line in archived)
    assert _runs(layout) == [("done", ""), ("plan", "")]
    assert no_network.requests == []


def test_a_practice_run_with_types_mended_ends_the_waiting_run_and_ends_done(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, "stopped-at-plan", capsys)
    config = workspace.config_path.read_text(encoding="utf-8")
    workspace.config_path.write_text(config.replace('"SPC"', '"SCP"'), "utf-8")

    assert practice.main(["run", str(folder), "--plan-only"]) == 0
    assert practice.main(["run", str(folder)]) == 0

    assert _runs(layout) == [
        ("done", ""),
        ("stopped", "the configured types changed"),
        ("planned", ""),
        ("done", ""),
    ]
    assert no_network.requests == []


def _another_root(folder: Path) -> Path:
    """A practice folder whose config.toml names another sync's data folder."""
    other = folder.parent / "other"
    states.build(other, "done", now=NOW)
    practice_folder = folder
    states.build(practice_folder, "done", now=NOW, practice=True)
    config = practice_folder / "workspace" / "config.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('"../data"', f'"{other / "data"}"'), "utf-8")
    return other


def _no_marker(folder: Path) -> Path:
    states.build(folder, "done", now=NOW)
    return folder


def _marker_with_other_words(folder: Path) -> Path:
    states.build(folder, "done", now=NOW, practice=True)
    marker = folder / "data" / "nzgd" / common.PRACTICE_MARKER
    marker.write_text("made up by hand\n", encoding="utf-8")
    return folder


def _marker_a_folder(folder: Path) -> Path:
    states.build(folder, "done", now=NOW)
    (folder / "data" / "nzgd" / common.PRACTICE_MARKER).mkdir()
    return folder


def _marker_a_link(folder: Path) -> Path:
    states.build(folder, "done", now=NOW)
    made = states.mark_as_practice(folder.parent / "elsewhere")
    (folder / "data" / "nzgd" / common.PRACTICE_MARKER).symlink_to(made)
    return folder


def _an_empty_folder(folder: Path) -> Path:
    folder.mkdir()
    return folder


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(_no_marker, id="no marker"),
        pytest.param(_another_root, id="a marker, but another root"),
        pytest.param(_marker_with_other_words, id="a marker of other words"),
        pytest.param(_marker_a_folder, id="a marker that is a folder"),
        pytest.param(_marker_a_link, id="a marker that is a link"),
        pytest.param(_an_empty_folder, id="an empty folder"),
    ],
)
def test_the_practice_command_refuses_a_folder_it_did_not_make(
    tmp_path: Path,
    no_network: NoNetwork,
    capsys: pytest.CaptureFixture[str],
    make: Callable[[Path], Path],
) -> None:
    folder = tmp_path / "practice"
    looked_at = make(folder)
    before = _tree(tmp_path)

    with unittest.mock.patch.object(sync_run, "run") as run:
        assert practice.main(["run", str(folder), "--allow-large-plan"]) == 1

    assert capsys.readouterr().err == (
        f"Error: {folder} is not a practice folder made by python -m"
        " tests.sync.practice make (there is no data/nzgd/practice-folder.txt, or"
        " its config.toml names another root): this command never runs on real"
        " data\n"
    )
    assert not run.called
    assert _tree(tmp_path) == before
    assert looked_at.exists()
    assert no_network.requests == []


def _a_sync(tmp_path: Path) -> Path:
    """A made-up sync that is not for practice; give its data folder."""
    states.build(tmp_path / "sync", "done", now=NOW)
    return tmp_path / "sync" / "data" / "nzgd"


def _a_practice_sync(tmp_path: Path) -> Path:
    """A practice sync; give its folder."""
    states.build(tmp_path / "practice", "done", now=NOW, practice=True)
    return tmp_path / "practice"


def _in_a_data_folder(folder: Path, data: Path) -> str:
    return (
        f"Error: {folder} is inside {data.resolve()}, the data folder of a sync:"
        " nothing but gex sync writes in a data folder. Make the practice sync in"
        " a new folder of your own, such as ~/gex-practice-sync\n"
    )


def _in_a_practice_sync(folder: Path, top: Path) -> str:
    return (
        f"Error: {folder} is inside {top.resolve()}, a practice sync: a practice"
        " sync is not made inside another. Make it in a new folder of your own,"
        " such as ~/gex-practice-sync\n"
    )


def _in_the_repository(folder: Path) -> str:
    return (
        f"Error: {folder} is inside the repository, {ROOT}: a practice sync is"
        " made outside it, so that its made-up files never land in the"
        " repository. Make it in a new folder of your own, such as"
        " ~/gex-practice-sync\n"
    )


def _the_mirror_of_a_sync(tmp_path: Path) -> tuple[Path, str]:
    data = _a_sync(tmp_path)
    folder = data / "mirror" / "new"
    return folder, _in_a_data_folder(folder, data)


def _the_top_of_a_data_folder(tmp_path: Path) -> tuple[Path, str]:
    data = _a_sync(tmp_path)
    return data / "new", _in_a_data_folder(data / "new", data)


def _the_state_of_a_sync(tmp_path: Path) -> tuple[Path, str]:
    data = _a_sync(tmp_path)
    folder = data / "state" / "runs" / "new"
    return folder, _in_a_data_folder(folder, data)


def _the_archive_of_a_practice_sync(tmp_path: Path) -> tuple[Path, str]:
    data = _a_practice_sync(tmp_path) / "data" / "nzgd"
    folder = data / "archive" / "new"
    return folder, _in_a_data_folder(folder, data)


def _the_workspace_of_a_practice_sync(tmp_path: Path) -> tuple[Path, str]:
    top = _a_practice_sync(tmp_path)
    folder = top / "workspace" / "new"
    return folder, _in_a_practice_sync(folder, top)


def _a_link_into_a_mirror(tmp_path: Path) -> tuple[Path, str]:
    data = _a_sync(tmp_path)
    (tmp_path / "link").symlink_to(data / "mirror")
    folder = tmp_path / "link" / "new"
    return folder, _in_a_data_folder(folder, data)


def _the_repository(tmp_path: Path) -> tuple[Path, str]:
    folder = ROOT / "made-up-practice-sync-never-made"
    return folder, _in_the_repository(folder)


@pytest.mark.parametrize(
    "where",
    [
        pytest.param(_the_mirror_of_a_sync, id="the mirror of a sync"),
        pytest.param(_the_top_of_a_data_folder, id="the top of a data folder"),
        pytest.param(_the_state_of_a_sync, id="the state of a sync"),
        pytest.param(_the_archive_of_a_practice_sync, id="a practice data folder"),
        pytest.param(_the_workspace_of_a_practice_sync, id="a practice sync"),
        pytest.param(_a_link_into_a_mirror, id="a link into a mirror"),
        pytest.param(_the_repository, id="the repository"),
    ],
)
def test_make_refuses_a_folder_inside_a_data_folder_a_practice_sync_or_the_repository(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    where: Callable[[Path], tuple[Path, str]],
) -> None:
    folder, words = where(tmp_path)
    before = _tree(tmp_path)
    existed = folder.exists()

    # Were the refusal missing, nothing would be made all the same.
    with unittest.mock.patch.object(practice, "make") as make:
        assert practice.main(["make", str(folder), "--state", "done"]) == 1

    assert capsys.readouterr().err == words
    assert not make.called
    assert _tree(tmp_path) == before
    assert folder.exists() == existed


def _not_empty(folder: Path) -> str:
    """The line of make on a folder that holds something: what the pages promise."""
    return (
        f"Error: {folder} is not empty: a practice sync is made in a new or empty"
        " folder, and nothing is written over\n"
    )


@pytest.mark.parametrize(
    "given",
    [
        pytest.param(_a_practice_sync, id="a practice sync"),
        pytest.param(_a_sync, id="a data folder of a sync"),
        pytest.param(lambda _: ROOT, id="the repository"),
    ],
)
def test_make_on_a_sync_a_data_folder_or_the_repository_itself_says_it_is_not_empty(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    given: Callable[[Path], Path],
) -> None:
    """No refusal says that a folder is inside itself: the folder given is not empty."""
    folder = given(tmp_path)
    before, names = _tree(tmp_path), sorted(os.listdir(folder))

    with unittest.mock.patch.object(practice, "make") as make:
        assert practice.main(["make", str(folder), "--state", "done"]) == 1

    assert capsys.readouterr().err == _not_empty(folder)
    assert not make.called
    assert _tree(tmp_path) == before
    assert sorted(os.listdir(folder)) == names


def test_make_in_an_empty_folder_that_is_none_of_them_makes_it(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()

    _, layout = _make(folder, "done", capsys)

    assert _runs(layout) == [("done", "")]


def _make_lines(recipe: Path, heading: str) -> list[list[str]]:
    """The words of each line python -m tests.sync.practice make of a section."""
    return [
        found[1]
        for block in _section_blocks(recipe, heading)
        if block.language in _SHELL_LANGUAGES
        for _, command in _command_lines(block)
        if (found := _practice_words(command)) is not None and found[1][0] == "make"
    ]


@pytest.mark.parametrize(
    ("recipe", "heading"),
    [
        *PRACTISE_THE_SYNC.items(),
        (RECOVER_RECIPE, "5. Example: a typo in `types`"),
    ],
    ids=lambda found: found.name if isinstance(found, Path) else found,
)
def test_a_second_make_on_the_folder_of_the_pages_says_it_is_not_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_network: NoNetwork,
    capsys: pytest.CaptureFixture[str],
    recipe: Path,
    heading: str,
) -> None:
    """The pages tell a reader whose folder is there from an earlier try that make refuses.

    The words are those of a folder that is not empty, which Getting started
    and the pages describe.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    (words,) = _make_lines(recipe, heading)
    words = [os.path.expanduser(word) for word in words]
    folder = tmp_path / "gex-practice-sync"
    assert words[1] == str(folder)
    assert practice.main(words) == 0
    capsys.readouterr()
    before = _tree(tmp_path)

    assert practice.main(words) == 1

    assert capsys.readouterr().err == _not_empty(folder)
    assert _tree(tmp_path) == before
    prose = " ".join(_prose(recipe).split())
    assert "is there from an earlier try" in prose or "from another try" in prose


def test_make_through_a_loop_of_links_ends_in_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "one").symlink_to(tmp_path / "two")
    (tmp_path / "two").symlink_to(tmp_path / "one")
    folder = tmp_path / "one" / "new"
    before = sorted(os.listdir(tmp_path))

    assert practice.main(["make", str(folder), "--state", "done"]) == 1

    (line,) = capsys.readouterr().err.splitlines()
    assert line.startswith("Error: ")
    assert "Too many levels of symbolic links" in line
    assert sorted(os.listdir(tmp_path)) == before


def test_make_refuses_a_relative_folder_given_in_the_repository(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    folder = ROOT / "gex-practice-sync"
    assert not folder.exists()

    # Were the refusal missing, nothing would be made in the repository.
    with unittest.mock.patch.object(practice, "make") as make:
        assert practice.main(["make", "gex-practice-sync", "--state", "done"]) == 1

    assert capsys.readouterr().err == _in_the_repository(folder)
    assert not make.called
    assert not folder.exists()


def test_the_practice_run_uses_the_configuration_it_checked(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    """The run is given the configuration whose root was checked, read once.

    Were config.toml read again for the run, a change between the check and
    the run would send the run to another data folder.
    """
    folder = tmp_path / "practice"
    _make(folder, "done", capsys)
    other = _a_sync(tmp_path)
    elsewhere = tmp_path / "elsewhere.toml"
    config = (folder / "workspace" / "config.toml").read_text(encoding="utf-8")
    elsewhere.write_text(
        config.replace('"../data"', f'"{other.parent}"'), encoding="utf-8"
    )
    loaded: list[Path] = []
    real_load = practice.load_config

    def load_then_change(path: Path) -> Any:
        loaded.append(path)
        return real_load(path if len(loaded) == 1 else elsewhere)

    before = _tree(other)

    with unittest.mock.patch.object(practice, "load_config", load_then_change):
        assert practice.main(["run", str(folder)]) == 0

    assert loaded == [folder / "workspace" / "config.toml"]
    assert _tree(other) == before
    assert _runs(_layout(folder)) == [("done", ""), ("done", "")]
    assert no_network.requests == []


def test_the_practice_command_makes_its_folder_only_in_a_new_or_empty_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "notes.txt").write_text("my notes\n", encoding="utf-8")
    a_file = tmp_path / "a-file"
    a_file.write_text("", encoding="utf-8")

    assert practice.main(["make", str(taken), "--state", "done"]) == 1
    assert capsys.readouterr().err == (
        f"Error: {taken} is not empty: a practice sync is made in a new or empty"
        " folder, and nothing is written over\n"
    )
    assert practice.main(["make", str(a_file), "--state", "done"]) == 1
    assert capsys.readouterr().err == (
        f"Error: {a_file} is a file, not a folder: a practice sync is made in a"
        " new or empty folder\n"
    )
    for command in (["make", " ", "--state", "done"], ["run", ""]):
        assert practice.main(command) == 1
        assert capsys.readouterr().err == (
            'Error: no folder was given. If you wrote "$PRACTICE_SYNC", the name'
            " PRACTICE_SYNC is perhaps not set in this terminal: give its line"
            " again, as the recipe shows\n"
        )
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a-file", "taken"]
    assert [path.name for path in taken.iterdir()] == ["notes.txt"]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert practice.main(["make", str(empty), "--state", "done"]) == 0


def test_a_make_that_stops_leaves_the_marker(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "practice"
    interrupted = KeyboardInterrupt("made up: interrupted in the first listing")

    with (
        unittest.mock.patch.object(sync_run, "list_all", side_effect=interrupted),
        pytest.raises(KeyboardInterrupt),
    ):
        practice.main(["make", str(folder), "--state", "done"])

    layout = _layout(folder)
    marker = layout.root / common.PRACTICE_MARKER
    assert marker.read_text(encoding="utf-8") == states.PRACTICE_TEXT
    assert _runs(layout) == [("list", "")]
    workspace = str(folder / "workspace")
    result = runner.invoke(app, ["sync", "run", workspace])
    assert _one_line(result) == _refusal(layout)
    assert no_network.requests == []
    found = json.loads(
        runner.invoke(app, ["sync", "status", workspace, "--json"]).stdout
    )
    assert (found["practice"], found["state"]) == (True, "next_run_takes_it_up")


def test_a_real_key_in_the_environment_never_reaches_a_practice_run(
    tmp_path: Path,
    no_network: NoNetwork,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sites: list[FakeSite] = []
    made_up_site = states._site

    def recorded(*arguments: Any) -> FakeSite:
        site = made_up_site(*arguments)
        sites.append(site)
        return site

    monkeypatch.setattr(states, "_site", recorded)
    folder = tmp_path / "practice"

    _make(folder, "done", capsys)
    assert practice.main(["run", str(folder)]) == 0

    asked = [request for site in sites for request in site.nzgd.requests]
    assert len(sites) == 2
    assert asked
    assert {request.headers[KEY_HEADER] for request in asked} == {KEY}
    # The key of this process is as it was.
    assert os.environ[common.KEY_VARIABLE] == MADE_UP_KEY
    assert no_network.requests == []
    assert _runs(_layout(folder)) == [("done", ""), ("done", "")]


@pytest.mark.parametrize(
    ("state", "said"),
    [
        ("done", "done"),
        ("stopped-at-plan", "waits_for_a_person"),
        ("interrupted-in-fetch", "next_run_takes_it_up"),
        ("interrupted-in-apply", "half_applied"),
    ],
)
def test_each_state_is_what_gex_sync_status_says(
    tmp_path: Path,
    no_network: NoNetwork,
    capsys: pytest.CaptureFixture[str],
    state: str,
    said: str,
) -> None:
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, state, capsys)
    # The same folder without its marker: a sync like any other.
    plain = tmp_path / "plain"
    shutil.copytree(folder, plain)
    (plain / "data" / "nzgd" / common.PRACTICE_MARKER).unlink()

    found, lines = _status(workspace)
    found_plain, lines_plain = _status(Workspace(plain / "workspace"))

    assert set(practice.STATES) <= set(states.STATES)
    assert (found["state"], found["practice"]) == (said, True)
    assert found_plain["practice"] is False
    assert lines[:2] == [f"Data folder: {layout.root.resolve()}", PRACTICE_LINE]
    assert PRACTICE_LINE not in lines_plain
    root, plain_root = str(folder), str(plain)
    assert json.dumps({**found, "practice": False}) == json.dumps(found_plain).replace(
        plain_root, root
    )
    assert [line for line in lines if line != PRACTICE_LINE] == [
        line.replace(plain_root, root) for line in lines_plain
    ]
    assert no_network.requests == []


def test_the_real_command_finishes_a_run_interrupted_in_its_apply_with_no_key(
    tmp_path: Path,
    no_network: NoNetwork,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run half applied is finished by gex sync run itself: it asks NZGD nothing.

    So the practice of the page on a stop in the apply gives the real
    command, with no key, on the practice folder.
    """
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, "interrupted-in-apply", capsys)
    found = _status(workspace)[0]
    assert (found["state"], found["practice"]) == ("half_applied", True)
    marker = layout.root / common.PRACTICE_MARKER
    monkeypatch.delenv(common.KEY_VARIABLE)

    result = runner.invoke(app, ["sync", "run", str(workspace.root)])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1].startswith(f"run {found['run']['name']}: ")
    assert no_network.requests == []
    assert _runs(layout) == [("done", ""), ("done", "")]
    assert _status(workspace)[0]["state"] == "done"
    assert marker.read_text(encoding="utf-8") == states.PRACTICE_TEXT


# The pages: what they show on a practice sync is what the commands print.


_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(\S*)")
"""A line of the shell that gives a name a value, such as ``SYNC=~/gex-practice-sync``."""
_NAME_GIVEN = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
"""A name that the shell puts a value in place of, such as ``$SYNC``."""


def _no_network_for_a_program(home: Path) -> dict[str, str]:
    """The environment of a practice command run as a program by a test.

    The home folder is the test's. The key is made up. Every proxy is a
    port of this computer where nothing answers, so that a request over
    HTTPS, were one made, would fail at once and never leave the computer.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.lower().endswith("_proxy")
    }
    nowhere = "http://127.0.0.1:9"
    return {
        **environment,
        "HOME": str(home),
        common.KEY_VARIABLE: MADE_UP_KEY,
        "http_proxy": nowhere,
        "https_proxy": nowhere,
        "HTTP_PROXY": nowhere,
        "HTTPS_PROXY": nowhere,
    }


def _walk(
    recipe: Path, heading: str, home: Path, no_network: NoNetwork
) -> tuple[list[str], list[str]]:
    """Give the commands of one section of a page, as a reader does.

    A line such as ``SYNC=~/gex-practice-sync`` gives a name its value, as
    the shell does. A line ``python -m tests.sync.practice ...`` runs as a
    program, in the folder of the repository, as a reader runs it. A line
    ``gex ...`` runs in this process, whose transport fails at any request.
    A ``text`` block after a command shows what it printed: its lines must
    be whole lines of what it printed, together (``...`` stands for any
    text); a block that begins ``Error:`` shows a command that ends with
    status 1. Every other command must end with status 0.

    Returns
    -------
    tuple of list of str
        Each command given, and each problem found. A text block that
        follows no command is a problem.
    """
    given: dict[str, str] = {}
    environment = _no_network_for_a_program(home)

    def as_the_shell_reads(word: str, line: int) -> str:
        def value(name: re.Match) -> str:
            assert name.group(1) in given, f"line {line}: nothing above gives {name[0]}"
            return given[name.group(1)]

        return os.path.expanduser(_NAME_GIVEN.sub(value, word))

    given_commands: list[str] = []
    problems: list[str] = []
    last: tuple[int, str, int, str] | None = None
    checked = 0
    for block in _section_blocks(recipe, heading):
        if block.language in _SHELL_LANGUAGES:
            for line, command in _command_lines(block):
                assignment = _ASSIGNMENT.fullmatch(command.strip())
                if assignment is not None:
                    # What a command printed stays shown after a name is given.
                    name, value = assignment.groups()
                    given[name] = as_the_shell_reads(value, line)
                    continue
                if last is not None and last[2] != 0:
                    problems.append(f"line {last[0]}: {last[1]} ended with {last[2]}")
                last = None
                to_practise = _practice_words(command)
                to_gex = _gex_words(command)
                if to_practise is not None:
                    module, words = to_practise
                    assert module == practice.__name__, command
                    finished = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            module,
                            *(as_the_shell_reads(word, line) for word in words),
                        ],
                        cwd=ROOT,
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=300,
                    )
                    printed = finished.stdout + finished.stderr
                    last = (line, command, finished.returncode, printed)
                elif to_gex is not None:
                    words = [as_the_shell_reads(word, line) for word in to_gex]
                    result = runner.invoke(app, words)
                    last = (line, command, result.exit_code, result.output)
                else:
                    problems.append(f"line {line}: a test cannot give {command}")
                    continue
                given_commands.append(command)
        elif block.language == "text" and last is not None:
            line, command, status, printed = last
            expected = 1 if block.text.startswith("Error:") else 0
            if status != expected:
                problems.append(f"line {line}: {command} ended with {status}")
            if not _printed_together(block.text, printed):
                problems.append(
                    f"line {block.line}: {command} does not print\n{block.text}"
                    f"It printed:\n{printed}"
                )
            last = None
            checked += 1
    if last is not None and last[2] != 0:
        problems.append(f"line {last[0]}: {last[1]} ended with {last[2]}")
    assert no_network.requests == []
    texts = [
        block for block in _section_blocks(recipe, heading) if block.language == "text"
    ]
    if checked != len(texts):
        problems.append(f"{checked} of the {len(texts)} text blocks follow a command")
    return given_commands, problems


@pytest.mark.parametrize(
    ("recipe", "heading"),
    PRACTISE_THE_SYNC.items(),
    ids=lambda found: found.name if isinstance(found, Path) else found,
)
def test_the_practice_steps_of_a_recipe_of_the_sync_print_what_the_page_shows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_network: NoNetwork,
    recipe: Path,
    heading: str,
) -> None:
    """The practice section of each recipe of the sync runs, and shows what it prints.

    A folder of the test takes the place of the home folder, ``~``. See
    ``_walk``: the page's practice command runs as a program, in the folder
    of the repository, and each ``gex`` command in this process, with no
    network. This is the pages' protection against rot.
    """
    monkeypatch.setenv("HOME", str(tmp_path))

    commands, problems = _walk(recipe, heading, tmp_path, no_network)

    assert not problems, "\n".join(problems)
    assert any(command.startswith("gex sync status") for command in commands)
    assert any(command.startswith("gex sync run") for command in commands)
    made = [command for command in commands if " make " in command]
    assert len(made) == 1
    assert sum(" run " in command for command in commands) >= 1


def _without_times(text: str) -> str:
    """Put words in place of the names of runs and of the times, to compare outputs."""
    text = re.sub(r"\d{8}T\d{6}Z", "<start>", text)
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "<time>", text)


def _blocks_of_section_5() -> list[Block]:
    """The fenced blocks of section 5 of the page on a stopped sync, the example."""
    return _section_blocks(RECOVER_RECIPE, "5. Example: a typo in `types`")


def test_section_5_of_the_recover_recipe_is_what_the_practice_sync_prints(
    tmp_path: Path, no_network: NoNetwork, capsys: pytest.CaptureFixture[str]
) -> None:
    """Section 5, played on a practice sync in the state stopped-at-plan, prints what it shows.

    The names of the runs and the times differ; they are put aside.
    """
    blocks = _blocks_of_section_5()
    play, stop, types, mended, state, abandon, abandoned, *runs = blocks
    (_, made), *given = _command_lines(play)
    assert _practice_words(made) == (
        practice.__name__,
        ["make", "~/gex-practice-sync", "--state", "stopped-at-plan"],
    )
    # The names that the steps below use, as Practise first gives them.
    assert [command for _, command in given] == [
        "PRACTICE_SYNC=~/gex-practice-sync",
        "SYNC=~/gex-practice-sync/workspace",
    ]
    before_the_make = " ".join(
        _prose(RECOVER_RECIPE).split("\n")[: play.line - 1][-12:]
    ).split()
    assert (
        "If you made this state in Practise first, go on with that folder: you need"
        " not make it again."
    ) in " ".join(before_the_make)
    assert [block.language for block in (stop, types, state, abandoned)] == ["text"] * 4
    assert (mended.language, abandon.language) == ("toml", "bash")
    assert [block.text for block in runs] == [
        'gex sync run "$SYNC" --plan-only\n',
        'gex sync run "$SYNC"\n',
    ]
    folder = tmp_path / "practice"
    workspace, layout = _make(folder, "stopped-at-plan", capsys)
    prose = " ".join(_prose(RECOVER_RECIPE).split())
    assert "play this example" in prose

    # The run, given again, stops with the message shown (shortened).
    assert practice.main(["run", str(folder)]) == 1
    error = _without_times(capsys.readouterr().err)
    assert _without_times(" ".join(stop.text.split())) in " ".join(error.split())
    # The lines under Types:.
    found, lines = _status(workspace)
    assert _printed_together(
        _without_times(types.text), _without_times("\n".join(lines))
    )
    # The plan: seven lines archive the files of the four CPT records.
    plan = Path(found["run"]["plan"]).read_text(encoding="utf-8").splitlines()
    archived = [line for line in plan if "\tarchive\t" in line]
    assert len(archived) == 7
    assert {line.split("\t")[2] for line in archived} == {"1", "2", "3", "4"}
    assert "Seven lines are `archive`" in prose
    # The typo mended, as shown.
    config = workspace.config_path.read_text(encoding="utf-8").splitlines()
    (at,) = [number for number, line in enumerate(config) if line.startswith("types")]
    config[at] = mended.text.strip()
    workspace.config_path.write_text("\n".join(config) + "\n", encoding="utf-8")
    lines = _status(workspace)[1]
    assert _printed_together(
        _without_times(state.text), _without_times("\n".join(lines))
    )
    # Ended by hand, with no key.
    (line,) = [command for _, command in _command_lines(abandon)]
    words = [
        str(workspace.root) if word == "$SYNC" else word
        for word in _gex_words(line) or []
    ]
    with unittest.mock.patch.dict(os.environ, clear=False) as environment:
        environment.pop(common.KEY_VARIABLE)
        result = runner.invoke(app, words)
    assert result.exit_code == 0, result.output
    assert _printed_together(
        _without_times(abandoned.text), _without_times(result.output)
    )
    said = "State: the last run was ended as stopped (abandoned by hand)."
    assert f"`{said}`" in prose
    assert said in _status(workspace)[1]
    # With the practice command in place of the network: a plan, then the run.
    assert practice.main(["run", str(folder), "--plan-only"]) == 0
    assert practice.main(["run", str(folder)]) == 0
    found = _status(workspace)[0]
    assert found["state"] == "done"
    assert found["configured_not_in_last_done"] == []
    # The files of the CPT records stayed in the mirror.
    assert all((layout.mirror / record).is_dir() for record in ("1", "2", "3", "4"))
    assert no_network.requests == []
