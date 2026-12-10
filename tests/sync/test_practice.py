"""The practice data folder: the real commands never read the key for it.

A practice data folder is a made-up sync, made by real runs on the made-up
NZGD of ``tests/sync/`` (``tests/sync/states.py``), and marked by the file
``practice-folder.txt`` beside its ``state/``. ``gex sync run`` and
``gex sync verify`` are refused on it where they would read the key, before
any run is begun or taken up: no request can reach NZGD. The commands that
ask NZGD nothing (``gex sync status``, ``gex sync run --abandon``) work on it
as on real data.

Every test here sets ``NZGD_API_KEY`` to a made-up key, and gives the
commands a transport that fails at any request: no test asks the network
anything or reads a real key.
"""

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, closing
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.sync import common
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.transport import Response
from geotech_extract.workspace import Workspace
from tests.sync import states
from tests.sync.fake_api import START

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
