import contextlib
import http.client
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

import geotech_extract
from geotech_extract import cli, locks, logs, pipeline
from geotech_extract.cli import app
from geotech_extract.config import ConfigError, load_config
from geotech_extract.credentials import MissingSecretError, get_secret
from geotech_extract.db.registry import Registry
from geotech_extract.pipeline import Layout
from geotech_extract.sync import adopt, common
from geotech_extract.sync import model as sync_model
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import TransportError, UrllibTransport
from geotech_extract.workspace import Workspace, WorkspaceLockedError
from tests.sync.fake_api import KEY, FakeNzgd, FakeTime, file_entry, file_id, record
from tests.sync.fake_blobs import FakeBlobs, FakeSite
from tests.test_pipeline import _with_the_results_in_place

runner = CliRunner()
SECRET = "s3cr3t-value-0123456789"
RUN = "from geotech_extract.cli import run; run()"


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == geotech_extract.__version__


def test_help_lists_init() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "init" in result.output


def test_the_help_lists_the_commands_of_a_build_in_their_order() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    registered = {
        command.name or command.callback.__name__  # ty: ignore[missing-attribute]
        for command in app.registered_commands
    }
    # A command begins a line of the list; what it does follows it.
    listed = [
        words[1]
        for words in (line.split() for line in result.output.splitlines())
        if len(words) > 2 and words[1] in registered
    ]
    assert listed == [
        "init",
        "index",
        "extract",
        "build-db",
        "curate",
        "vs30",
        "combine",
        "summary",
        "restore-registry",
    ]
    assert sorted(listed) == sorted(registered)
    assert "dedup" not in result.output


def test_dedup_is_no_command() -> None:
    result = runner.invoke(app, ["dedup", "somewhere"])

    assert result.exit_code == 2
    assert "No such command" in result.output


def test_init_creates_a_usable_workspace(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    result = runner.invoke(app, ["init", str(ws.root)])
    assert result.exit_code == 0
    for directory in (
        ws.files_dir,
        ws.results_dir,
        ws.databases_dir,
        ws.reports_dir,
        ws.logs_dir,
    ):
        assert directory.is_dir()
    assert load_config(ws.config_path).source == "local"
    assert "NZGD_API_KEY" in ws.config_path.read_text()


def test_init_source_option(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    assert runner.invoke(app, ["init", str(ws.root), "--source", "nzgd"]).exit_code == 0
    assert load_config(ws.config_path).source == "nzgd"


def test_init_never_modifies_an_existing_config(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.create()
    original = b'[source]\r\nname = "nzgd"\r\n# hand-written\r\n'
    ws.config_path.write_bytes(original)
    result = runner.invoke(app, ["init", str(ws.root), "--source", "local"])
    assert result.exit_code == 0
    assert "Kept the existing configuration" in result.output
    assert ws.config_path.read_bytes() == original


def test_init_rejects_a_source_name_that_would_break_the_file(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    result = runner.invoke(app, ["init", str(ws.root), "--source", 'bad"name'])
    assert result.exit_code != 0
    assert not ws.config_path.exists()


def test_typer_never_renders_exceptions_itself() -> None:
    assert app.pretty_exceptions_enable is False


def test_uncaught_exception_text_is_redacted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")
    try:
        raise RuntimeError(f"request failed with key {secret}")
    except RuntimeError as error:
        cli._redacting_excepthook(type(error), error, error.__traceback__)
    err = capsys.readouterr().err
    assert secret not in err
    assert "RuntimeError: request failed with key ***" in err
    assert "Traceback" in err


def test_sigterm_becomes_a_normal_exit() -> None:
    with pytest.raises(SystemExit) as raised:
        cli._exit_on_sigterm(signal.SIGTERM, None)
    assert raised.value.code == 128 + signal.SIGTERM


def test_run_installs_the_safeguards_and_runs_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["gex", "--version"])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    previous = signal.getsignal(signal.SIGTERM)
    hangup = signal.getsignal(signal.SIGHUP)
    try:
        with pytest.raises(SystemExit) as raised:
            cli.run()
        assert raised.value.code == 0
        assert capsys.readouterr().out.strip() == geotech_extract.__version__
        assert sys.excepthook is cli._redacting_excepthook
        assert signal.getsignal(signal.SIGTERM) is cli._exit_on_sigterm
        # A terminal closed (SIGHUP) ends a command as SIGTERM does.
        assert signal.getsignal(signal.SIGHUP) is cli._exit_on_sigterm
        assert len(logs._installed_handlers) == 1
    finally:
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGHUP, hangup)


def test_an_uncaught_exception_in_a_command_is_redacted_end_to_end(
    tmp_path: Path,
) -> None:
    not_a_directory = tmp_path / "ws?sv=1&sig=AbCdEf123456"
    not_a_directory.write_text("a file where a directory is expected")
    done = subprocess.run(
        [sys.executable, "-c", RUN, "init", str(not_a_directory)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "AbCdEf123456" not in done.stderr
    assert "sig=***" in done.stderr
    assert "Traceback" in done.stderr


SLOW_WRITE = """
import signal
import sys
import time
from pathlib import Path

from geotech_extract import cli
from geotech_extract.fileio import atomic_path

signal.signal(getattr(signal, sys.argv[2]), cli._exit_on_sigterm)
with atomic_path(Path(sys.argv[1])) as temporary_path:
    temporary_path.write_bytes(b"partial")
    print("writing", flush=True)
    time.sleep(60)
"""


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_sigterm_during_a_write_leaves_no_temporary_file(
    tmp_path: Path, name: str
) -> None:
    number = getattr(signal, name)
    writer = subprocess.Popen(
        [sys.executable, "-c", SLOW_WRITE, str(tmp_path / "out.bin"), name],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert writer.stdout is not None
    assert writer.stdout.readline().strip() == "writing"
    writer.send_signal(number)
    assert writer.wait(timeout=10) == 128 + number
    assert list(tmp_path.iterdir()) == []


def test_run_leaves_an_ignored_hangup_and_termination_ignored(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # What nohup does: the signal is ignored before the command starts, and
    # must stay ignored.
    monkeypatch.setattr(sys, "argv", ["gex", "--version"])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    before = {
        number: signal.getsignal(number) for number in (signal.SIGHUP, signal.SIGTERM)
    }
    try:
        for number in before:
            signal.signal(number, signal.SIG_IGN)
        with pytest.raises(SystemExit):
            cli.run()
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_IGN
        capsys.readouterr()
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


REPOSITORY = Path(__file__).resolve().parents[1]
"""The repository's root: the folder a child process runs in, so that it finds
``tests``."""

_HELD_UP = """
def held_up(folder):
    (folder / "MARKER").write_text("held up")
    for _ in range(600):
        if (folder / "RELEASE").exists():
            return
        time.sleep(0.05)
"""
"""What a child process does at the point a signal is sent: it says so, then
waits until the parent lets it go on."""

HANGUP_SYNC_RUN = (
    """
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from geotech_extract import cli
from geotech_extract.sync import run as sync_run
from tests.sync import test_run_whole as whole
from tests.sync.fake_blobs import HOST
"""
    + _HELD_UP
    + """
folder = Path(sys.argv[1])
site = whole._site(folder)
whole._first_listing(site)
site.workspace.config_path.write_text(
    '[source]\\nname = "nzgd"\\nroot = "' + str(site.layout.root.parent)
    + '"\\ntypes = ["CPT"]\\n',
    encoding="utf-8",
)
inner, gets = site.transport, []


class Holding:
    def open(self, method, url, headers, timeout):
        if method == "GET" and urlsplit(url).netloc == HOST:
            gets.append(url)
            if len(gets) == 3:
                held_up(folder)
        return inner.open(method, url, headers, timeout)


real = sync_run.run


def patched(*args, **kwargs):
    kwargs.update(transport=Holding(), clock=site.time.clock, sleep=site.time.sleep)
    return real(*args, **kwargs)


sync_run.run = patched
sys.argv = ["gex", "sync", "run", str(site.workspace.root)]
cli.run()
"""
)
"""A child process: ``gex sync run`` through ``cli.run`` on the made-up site,
held up in its third download."""

HANGUP_INIT = (
    """
import sys
import time
from pathlib import Path

from geotech_extract import cli
from geotech_extract.workspace import Workspace
"""
    + _HELD_UP
    + """
folder = Path(sys.argv[1])
real = Workspace.create


def slow(self):
    held_up(folder)
    real(self)


Workspace.create = slow
sys.argv = ["gex", "init", str(folder / "ws")]
cli.run()
"""
)
"""A child process: ``gex init`` through ``cli.run``, held up before it makes
the workspace."""


def _ignore_hangups() -> None:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def _hung_up(folder: Path, script: str, *, ignored: bool) -> int:
    """Run a child, send it SIGHUP where it is held up, and give its exit status.

    With ``ignored``, SIGHUP is ignored before the command starts, as ``nohup``
    leaves it, and the child is let go on after the signal.
    """
    folder.mkdir(exist_ok=True)
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(folder)],
        cwd=REPOSITORY,
        env={**os.environ, "NZGD_API_KEY": KEY},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=_ignore_hangups if ignored else None,  # noqa: PLW1509
    )
    for _ in range(1200):
        if (folder / "MARKER").exists() or child.poll() is not None:
            break
        time.sleep(0.05)
    assert (folder / "MARKER").exists(), child.communicate()[1][-2000:]
    child.send_signal(signal.SIGHUP)
    if ignored:
        time.sleep(0.3)
        (folder / "RELEASE").write_text("go on", encoding="utf-8")
    _, err = child.communicate(timeout=120)
    assert "Traceback" not in err, err[-2000:]
    return child.returncode


@pytest.mark.parametrize("ignored", [True, False], ids=["under nohup", "not ignored"])
def test_a_hangup_ignored_before_a_sync_run_starts_stays_ignored(
    tmp_path: Path, ignored: bool
) -> None:
    status = _hung_up(tmp_path, HANGUP_SYNC_RUN, ignored=ignored)

    layout = SourceLayout(tmp_path / "data" / "nzgd")
    with Store(layout.store) as store:
        ((run_id, phase, started_at),) = store.connection_for_tests.execute(
            "SELECT run_id, phase, started_at FROM run"
        ).fetchall()
    report = " ".join(
        (
            layout.run_dir(f"{started_at.replace('-', '').replace(':', '')}-{run_id}")
            / "report.txt"
        )
        .read_text(encoding="utf-8")
        .split()
    )
    if ignored:
        assert status == 0
        assert phase == "done"
        assert "ended as done" in report
    else:
        assert status == 128 + signal.SIGHUP
        assert phase == "fetch"
        assert f"stopped in phase fetch: SystemExit: {128 + signal.SIGHUP}" in report


@pytest.mark.parametrize("ignored", [True, False], ids=["under nohup", "not ignored"])
def test_a_hangup_ignored_before_any_gex_command_starts_stays_ignored(
    tmp_path: Path, ignored: bool
) -> None:
    status = _hung_up(tmp_path, HANGUP_INIT, ignored=ignored)

    if ignored:
        assert status == 0
        assert Workspace(tmp_path / "ws").config_path.exists()
    else:
        assert status == 128 + signal.SIGHUP
        assert not Workspace(tmp_path / "ws").config_path.exists()


def ready_workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    assert runner.invoke(app, ["init", str(ws.root)]).exit_code == 0
    return ws


@pytest.mark.parametrize(
    ("arguments", "step", "options"),
    [
        (["index"], "build_index", {"new_location_assignments": False}),
        (
            ["index", "--new-location-assignments"],
            "build_index",
            {"new_location_assignments": True},
        ),
        (["extract"], "extract", {"only": [], "workers": None}),
        (
            ["extract", "--only", "spt", "--only", "cpt-traces", "--workers", "3"],
            "extract",
            {"only": ["spt", "cpt-traces"], "workers": 3},
        ),
        (
            ["extract", "--only", "velocity"],
            "extract",
            {"only": ["velocity"], "workers": None},
        ),
        (
            ["extract", "--only", "dilatometer", "--workers", "2"],
            "extract",
            {"only": ["dilatometer"], "workers": 2},
        ),
        (
            ["build-db"],
            "build_databases",
            {"first_build": False, "allow_mass_retirement": False},
        ),
        (
            ["build-db", "--first-build", "--allow-mass-retirement"],
            "build_databases",
            {"first_build": True, "allow_mass_retirement": True},
        ),
        (["curate"], "curate", {}),
        (["vs30"], "vs30", {}),
        (["combine"], "combine", {"output": None, "with_vs30": False}),
        (
            ["combine", "--output", "elsewhere/one.db"],
            "combine",
            {"output": Path("elsewhere/one.db"), "with_vs30": False},
        ),
        (["combine", "--with-vs30"], "combine", {"output": None, "with_vs30": True}),
        (["summary"], "summarise", {}),
        (["restore-registry"], "restore_registry", {}),
    ],
)
def test_each_command_runs_its_step_on_the_locked_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
    step: str,
    options: dict[str, object],
) -> None:
    ws = ready_workspace(tmp_path)
    calls = []

    def fake_step(workspace: Workspace, config: object, **given: object) -> None:
        with pytest.raises(WorkspaceLockedError), workspace.lock():
            pass
        calls.append((workspace, config, given))

    monkeypatch.setattr(pipeline, step, fake_step)

    result = runner.invoke(app, [arguments[0], str(ws.root), *arguments[1:]])

    assert result.exit_code == 0, result.output
    assert calls == [(ws, load_config(ws.config_path), options)]


def test_extract_refuses_an_unknown_kind(tmp_path: Path) -> None:
    ws = ready_workspace(tmp_path)

    result = runner.invoke(app, ["extract", str(ws.root), "--only", "spc"])

    assert result.exit_code == 2
    assert "spc" in result.output


def test_a_step_that_cannot_run_exits_with_one_line(tmp_path: Path) -> None:
    ws = ready_workspace(tmp_path)

    result = runner.invoke(app, ["build-db", str(ws.root)])

    assert result.exit_code == 1
    assert result.output.startswith("Error: the record index not found at ")
    assert "Traceback" not in result.output


def test_a_command_without_a_configuration_exits_with_one_line(
    tmp_path: Path,
) -> None:
    result = runner.invoke(app, ["extract", str(tmp_path / "nowhere")])

    assert result.exit_code == 1
    assert result.output.startswith("Error: configuration file not found")


def test_a_command_refuses_a_workspace_that_is_in_use(tmp_path: Path) -> None:
    ws = ready_workspace(tmp_path)

    with ws.lock():
        result = runner.invoke(app, ["summary", str(ws.root)])

    assert result.exit_code == 1
    assert "is in use by another run" in result.output


def _workspace_with_a_source_root(
    tmp_path: Path, *lines: str, mirror: bool = True
) -> tuple[Workspace, SourceLayout]:
    """A workspace whose source is under a root, with the source's mirror if asked.

    Parameters
    ----------
    tmp_path : Path
        The folder of the test.
    *lines : str
        Further lines of ``[source]``.
    mirror : bool
        Whether to make the source's mirror.

    Returns
    -------
    tuple of Workspace and SourceLayout
        The workspace and the source's layout.
    """
    ws = ready_workspace(tmp_path)
    (ws.root / "data").mkdir()
    with ws.config_path.open("a", encoding="utf-8") as config_file:
        config_file.write("\n".join(['root = "data"', *lines, ""]))
    layout = source_layout(ws, load_config(ws.config_path))
    if mirror:
        layout.mirror.mkdir(parents=True)
    return ws, layout


def test_extract_is_refused_while_the_source_is_held_exclusively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path)
    layout.state.mkdir(parents=True)
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    with locks.hold(layout.lock, shared=False, holder="gex sync somewhere"):
        result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 1
    assert result.output.startswith("Error: ")
    assert "gex sync somewhere" in result.output
    assert "Traceback" not in result.output
    assert not ran


def test_extract_holds_the_source_shared_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path)
    seen = []

    def fake_extract(workspace: Workspace, config: object, **given: object) -> None:
        with locks.hold(layout.lock, shared=True, holder="another reader"):
            seen.append("shared is allowed")
        with (
            pytest.raises(locks.LockHeldError),
            locks.hold(layout.lock, shared=False, holder="a writer"),
        ):
            pass
        seen.append("exclusive is refused")

    monkeypatch.setattr(pipeline, "extract", fake_extract)

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert seen == ["shared is allowed", "exclusive is refused"]
    with locks.hold(layout.lock, shared=False, holder="after"):
        pass


def test_extract_without_a_source_root_takes_no_source_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = ready_workspace(tmp_path)
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: None)

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert not any(ws.root.rglob("lock*"))


def test_extract_of_files_elsewhere_takes_no_source_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root is set, but the files read are not the root's mirror."""
    ws, layout = _workspace_with_a_source_root(tmp_path, 'files_dir = "elsewhere"')
    (ws.root / "elsewhere").mkdir()
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert ran == [1]
    assert not layout.state.exists()
    # Nor is it held off by a sync.
    layout.state.mkdir()
    with locks.hold(layout.lock, shared=False, holder="gex sync somewhere"):
        result = runner.invoke(app, ["extract", str(ws.root)])
    assert result.exit_code == 0, result.output
    assert ran == [1, 1]


def test_extract_of_the_mirror_named_in_files_dir_holds_the_source_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mirror named by its own path is the mirror all the same."""
    mirror = tmp_path / "ws" / "data" / "local" / "mirror"
    ws, layout = _workspace_with_a_source_root(tmp_path, f'files_dir = "{mirror}"')
    layout.state.mkdir()
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    with locks.hold(layout.lock, shared=False, holder="gex sync somewhere"):
        result = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(result)
    assert "gex sync somewhere" in result.output
    assert not ran


@pytest.mark.parametrize("mirror", [True, False])
@pytest.mark.parametrize(
    ("arguments", "step"),
    [
        (["build-db"], "build_databases"),
        (["curate"], "curate"),
        (["index"], "build_index"),
    ],
)
def test_a_step_that_reads_no_source_files_takes_no_source_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
    step: str,
    mirror: bool,
) -> None:
    """It runs while a sync holds the source, and needs no mirror."""
    ws, layout = _workspace_with_a_source_root(tmp_path, mirror=mirror)
    layout.state.mkdir(parents=True)
    ran = []
    monkeypatch.setattr(pipeline, step, lambda *args, **kwargs: ran.append(1))

    with locks.hold(layout.lock, shared=False, holder="gex sync somewhere"):
        result = runner.invoke(app, [arguments[0], str(ws.root), *arguments[1:]])

    assert result.exit_code == 0, result.output
    assert ran == [1]


def test_build_db_refuses_to_pass_by_the_workspace_s_registry_in_one_line(
    tmp_path: Path,
) -> None:
    """The workspace kept its registry; it now numbers with the source's."""
    ws, layout = _workspace_with_a_source_root(tmp_path)
    _with_the_results_in_place(ws)
    own = ws.root / "state" / "id_registry.db"
    Registry(own).commit()
    kept = own.read_bytes()

    result = runner.invoke(app, ["build-db", str(ws.root), "--first-build"])

    _assert_one_line(result)
    assert f"a registry of ids is at {own}, in this workspace" in result.output
    assert f"with the registry at {layout.id_registry}" in result.output
    assert own.read_bytes() == kept
    assert not layout.state.exists()
    assert not Layout(ws).as_extracted_db.exists()


@pytest.mark.parametrize("first_build", [[], ["--first-build"]])
def test_build_db_refuses_a_registry_named_that_is_a_folder_in_one_line(
    tmp_path: Path, first_build: list[str]
) -> None:
    ws = ready_workspace(tmp_path)
    with ws.config_path.open("a", encoding="utf-8") as config_file:
        config_file.write('id_registry = "results"\n')
    _with_the_results_in_place(ws)

    result = runner.invoke(app, ["build-db", str(ws.root), *first_build])

    _assert_one_line(result)
    assert result.output == (
        f"Error: source.id_registry names {ws.root / 'results'}, which is a "
        "folder, not a registry of ids\n"
    )
    assert "a registry of ids is at" not in result.output
    # No lock beside the folder: only the workspace's own run lock.
    assert list(ws.root.rglob("*lock*")) == [ws.lock_path]
    assert not Layout(ws).as_extracted_db.exists()


def test_extract_without_the_mirror_under_the_root_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path, mirror=False)
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    result = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(result)
    assert f"there is no mirror of the source at {layout.mirror}" in result.output
    assert not ran
    assert not layout.state.exists()


# gex sync.


def test_the_help_lists_sync() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert any(line.split()[1:2] == ["sync"] for line in result.output.splitlines())


def test_gex_sync_help_lists_run() -> None:
    result = runner.invoke(app, ["sync", "--help"])

    assert result.exit_code == 0, result.output
    assert any(line.split()[1:2] == ["run"] for line in result.output.splitlines())


def _sync_workspace(tmp_path: Path, *, root: bool = True) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.create()
    lines = ["[source]", 'name = "nzgd"', 'types = ["CPT"]']
    if root:
        (ws.root / "data").mkdir()
        lines.append('root = "data"')
    ws.config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ws


def test_gex_sync_run_plan_only_writes_the_plan_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])

    assert result.exit_code == 0, result.output
    assert len(result.stdout.splitlines()) == 1
    assert "2 actions" in result.stdout
    assert "plan.tsv" in result.stdout
    assert "report.txt" in result.stdout
    assert fake.requests
    assert not any((ws.root / "data" / "nzgd" / "mirror").iterdir())


def test_gex_sync_run_without_a_source_root_exits_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path, root=False)
    fake = FakeNzgd([])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])

    assert result.exit_code == 1
    assert result.output.startswith("Error: ")
    assert "source.root" in result.output
    assert len(result.output.splitlines()) == 1
    assert fake.requests == []


def test_gex_sync_run_with_a_key_a_header_cannot_carry_exits_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", "Qx7vJw2z k9Rd")

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])

    assert result.exit_code == 1
    assert result.output.startswith("Error: ")
    assert "NZGD_API_KEY" in result.output
    assert len(result.output.splitlines()) == 1
    assert "Traceback" not in result.output
    assert "Qx7v" not in result.output
    assert "k9Rd" not in result.output
    assert fake.requests == []


def _made_up_site(monkeypatch: pytest.MonkeyPatch) -> FakeSite:
    """The made-up API and file store as the commands' transport: record 1 with
    two files, the blob of the second gone."""
    files = FakeBlobs(FakeTime())
    fake = FakeNzgd(
        [
            record(
                1,
                "CPT",
                files=[
                    file_entry(file_id(1), "made-up.pdf", FileSize=7),
                    file_entry(file_id(2), "made-up gone.pdf", FileSize=7),
                ],
            )
        ],
        blobs=files,
    )
    files.put(1, file_id(1), b"made up")
    site = FakeSite(fake, files)
    monkeypatch.setattr(common, "default_transport", lambda: site)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    return site


def test_gex_sync_run_carries_out_its_plan_and_says_so_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    site = _made_up_site(monkeypatch)

    result = runner.invoke(app, ["sync", "run", str(ws.root)])

    # A file not fetched does not fail the command: the next run fetches it.
    assert result.exit_code == 0, result.output
    (line,) = result.stdout.splitlines()
    assert ": 1 file fetched, 0 archived, 0 renamed;" in line
    assert "not done, for the next run: 1 file not fetched;" in line
    assert line.endswith("report.txt")
    mirror = ws.root / "data" / "nzgd" / "mirror"
    assert (mirror / "1" / "made-up.pdf").read_bytes() == b"made up"
    assert site.blobs.requests


def test_gex_sync_run_abandon_ends_the_run_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    layout = SourceLayout(ws.root / "data" / "nzgd")
    layout.create()
    with Store(layout.store) as store:
        store.begin_run("run", "1.2.3", "2026-12-01T10:20:30Z", types=["CPT"])
    monkeypatch.delenv("NZGD_API_KEY", raising=False)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--abandon"])

    assert result.exit_code == 0, result.output
    (line,) = result.stdout.splitlines()
    assert "abandoned at phase list" in line
    with Store(layout.store) as store:
        assert store.unfinished_run("run") is None


def test_gex_sync_run_abandon_with_plan_only_is_refused_in_one_line(
    tmp_path: Path,
) -> None:
    ws = _sync_workspace(tmp_path)

    result = runner.invoke(
        app, ["sync", "run", str(ws.root), "--abandon", "--plan-only"]
    )

    _assert_one_line(result)
    assert "--abandon is given alone" in result.output


class _Unconnected(urllib.request.HTTPSHandler):
    """Makes a request as in a run, up to the connection, which it never makes."""

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        class Connection(http.client.HTTPSConnection):
            def connect(self) -> None:
                raise AssertionError("a test makes no connection")

        return self.do_open(Connection, req)


@pytest.mark.parametrize("plan_only", [True, False])
def test_gex_sync_run_with_a_proxy_that_cannot_be_read_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plan_only: bool
) -> None:
    # The standard library refuses the proxy's address before anything is
    # sent: a request that cannot be sent, which the API's client stops at.
    ws = _sync_workspace(tmp_path)
    for name in ("HTTPS_PROXY", "NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("https_proxy", "http://madeup.test:notaport")
    monkeypatch.setattr(
        common, "default_transport", lambda: UrllibTransport(handlers=[_Unconnected()])
    )
    monkeypatch.setenv("NZGD_API_KEY", KEY)

    result = runner.invoke(
        app, ["sync", "run", str(ws.root), *(["--plan-only"] if plan_only else [])]
    )

    _assert_one_line(result)
    assert "the request cannot be sent" in result.output
    assert KEY not in result.output
    assert "?" not in result.output


@pytest.mark.parametrize(
    "error",
    [
        ConfigError,
        locks.LockHeldError,
        MissingSecretError,
        SyncStop,
        StoreError,
        UnstorableName,
        TransportError,
        OSError,
        PermissionError,
        sqlite3.OperationalError,
    ],
)
def test_gex_sync_run_ends_a_stop_with_one_redacted_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    ws = _sync_workspace(tmp_path)
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")

    def stopping(*args: object, **kwargs: object) -> None:
        raise error(f"made up, with {secret} in it")

    monkeypatch.setattr(sync_run, "run", stopping)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])

    assert result.exit_code == 1
    assert result.output == "Error: made up, with *** in it\n"


def test_gex_sync_run_passes_its_options_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    calls = []

    def recording(workspace: Workspace, config: object, **given: object) -> None:
        calls.append((workspace, config, given))

    monkeypatch.setattr(sync_run, "run", recording)

    result = runner.invoke(
        app, ["sync", "run", str(ws.root), "--plan-only", "--allow-large-plan"]
    )
    again = runner.invoke(app, ["sync", "run", str(ws.root), "--abandon"])

    assert result.exit_code == 0, result.output
    assert again.exit_code == 0, again.output
    assert calls == [
        (
            ws,
            load_config(ws.config_path),
            {"plan_only": True, "allow_large_plan": True, "abandon": False},
        ),
        (
            ws,
            load_config(ws.config_path),
            {"plan_only": False, "allow_large_plan": False, "abandon": True},
        ),
    ]


def test_an_error_of_several_lines_ends_a_sync_command_on_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)

    def stopping(*args: object, **kwargs: object) -> None:
        raise OSError("made up\nover two lines")

    monkeypatch.setattr(sync_run, "run", stopping)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])

    assert result.exit_code == 1
    assert result.output == "Error: made up over two lines\n"


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
def test_the_sync_handler_lets_an_interrupt_and_an_exit_through(
    error: type[BaseException],
) -> None:
    with pytest.raises(error), cli._sync_errors():
        raise error()


needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads and writes whatever the permissions say"
)


def _assert_one_line(result: Result) -> None:
    """A command that ended with one line Error: ... and status 1, raising nothing."""
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit), result.exception
    lines = result.output.splitlines()
    assert len(lines) == 1, lines
    assert lines[0].startswith("Error: ")
    assert "Traceback" not in result.output


def _run_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ws: Workspace) -> Result:
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    return runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])


@needs_permissions
def test_gex_sync_run_on_a_root_it_cannot_write_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    root = ws.root / "data"
    root.chmod(0o555)
    try:
        result = _run_sync(tmp_path, monkeypatch, ws)
    finally:
        root.chmod(0o755)

    _assert_one_line(result)
    assert "Permission denied" in result.output


def test_gex_sync_run_where_the_sources_folder_is_a_file_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    (ws.root / "data" / "nzgd").write_text("a file where a folder is expected")

    _assert_one_line(_run_sync(tmp_path, monkeypatch, ws))


def test_gex_sync_run_on_a_damaged_store_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    layout = SourceLayout(ws.root / "data" / "nzgd")
    layout.create()
    Store(layout.store).close()
    content = bytearray(layout.store.read_bytes())
    content[4096:] = b"\xff" * (len(content) - 4096)
    layout.store.write_bytes(bytes(content))

    result = _run_sync(tmp_path, monkeypatch, ws)

    _assert_one_line(result)
    assert "damaged" in result.output


@needs_permissions
def test_gex_sync_run_on_a_mirror_it_cannot_read_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    layout = SourceLayout(ws.root / "data" / "nzgd")
    layout.create()
    layout.mirror.chmod(0o000)
    try:
        result = _run_sync(tmp_path, monkeypatch, ws)
    finally:
        layout.mirror.chmod(0o755)

    _assert_one_line(result)
    assert "Permission denied" in result.output


def test_extract_where_the_sources_folder_is_a_file_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path, mirror=False)
    layout.root.write_text("a file where a folder is expected")
    ran: list[int] = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    result = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(result)
    assert not ran


@needs_permissions
def test_extract_where_the_source_lock_cannot_be_made_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mirror is there, but its state folder cannot be made."""
    ws, layout = _workspace_with_a_source_root(tmp_path)
    ran: list[int] = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))
    layout.root.chmod(0o555)
    try:
        result = runner.invoke(app, ["extract", str(ws.root)])
    finally:
        layout.root.chmod(0o755)

    _assert_one_line(result)
    assert "Permission denied" in result.output
    assert not ran


def _help(*arguments: str) -> str:
    """The help of a command, its lines and boxes flattened into words."""
    result = runner.invoke(app, [*arguments, "--help"])
    assert result.exit_code == 0, result.output
    return " ".join(result.output.replace("│", " ").split())


def test_the_help_of_allow_large_plan_names_every_safeguard() -> None:
    words = _help("sync", "run")

    for safeguard in (
        "more files to archive than max_archived_files",
        "more records no longer listed than max_records_gone",
        "a record with files in the mirror that left the configured types",
        "a configured type of which no record is listed",
        "a held file lost without a copy",
        "more files to fetch than max_fetched_files",
        "less room on the disk than twice the bytes to fetch",
        "more known records missing from the listing than max_records_gone",
    ):
        assert safeguard in words, safeguard


def test_the_help_of_gex_sync_says_what_a_run_does() -> None:
    words = _help("sync")

    assert "gex sync run lists the source" in words
    assert "fetches what is listed and not held" in words
    assert "takes to the archive what left" in words
    assert "gex sync baseline" in words
    assert "This version" not in words


def test_the_help_of_gex_sync_run_names_its_flags() -> None:
    words = _help("sync", "run")

    for flag in ("--plan-only", "--allow-large-plan", "--abandon"):
        assert flag in words
    assert "This version" not in words
    assert "Carry out the plan an earlier gex sync run wrote" in words
    assert "within 24 hours of the run's start" in words
    assert "known records missing from the listing that still answer" in words
    assert "until its apply" in words
    assert "only when a request must be made" not in words


def test_gex_sync_run_with_the_flag_and_no_run_waiting_is_refused_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    site = _made_up_site(monkeypatch)

    result = runner.invoke(app, ["sync", "run", str(ws.root), "--allow-large-plan"])

    _assert_one_line(result)
    assert "no run of gex sync run waits" in result.output
    assert site.nzgd.requests == []
    assert not (ws.root / "data" / "nzgd").exists()


# gex sync baseline.


def test_gex_sync_help_lists_baseline() -> None:
    result = runner.invoke(app, ["sync", "--help"])

    assert result.exit_code == 0, result.output
    assert any(line.split()[1:2] == ["baseline"] for line in result.output.splitlines())


def test_the_help_of_gex_sync_baseline_says_what_the_dry_run_and_the_apply_do() -> None:
    words = _help("sync", "baseline")

    assert "dry run" in words
    assert "changes nothing" in words
    assert "--mirror" in words
    assert "--other-names" in words
    assert "--earlier-catalog" in words
    assert "With --apply, carry out the plan the dry run made" in words
    assert "--apply makes none" in words


def test_gex_sync_baseline_needs_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    called: list[object] = []
    monkeypatch.setattr(adopt, "baseline", lambda *a, **k: called.append(k))

    result = runner.invoke(app, ["sync", "baseline", str(ws.root)])

    assert result.exit_code == 2
    assert "--mirror" in result.output
    assert called == []


def test_gex_sync_baseline_passes_its_options_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    calls = []

    def recording(workspace: Workspace, config: object, **given: object) -> None:
        calls.append((workspace, config, given))

    monkeypatch.setattr(adopt, "baseline", recording)
    held, names, catalog = (
        tmp_path / "held",
        tmp_path / "names.tsv",
        tmp_path / "catalog.csv.gz",
    )

    first = runner.invoke(
        app, ["sync", "baseline", str(ws.root), "--mirror", str(held)]
    )
    second = runner.invoke(
        app,
        [
            "sync",
            "baseline",
            str(ws.root),
            "--mirror",
            str(held),
            "--other-names",
            str(names),
            "--earlier-catalog",
            str(catalog),
            "--apply",
        ],
    )

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    config = load_config(ws.config_path)
    assert calls == [
        (
            ws,
            config,
            {
                "mirror": held,
                "other_names": None,
                "earlier_catalog": None,
                "apply": False,
            },
        ),
        (
            ws,
            config,
            {
                "mirror": held,
                "other_names": names,
                "earlier_catalog": catalog,
                "apply": True,
            },
        ),
    ]


@pytest.mark.parametrize(
    "error",
    [
        ConfigError,
        locks.LockHeldError,
        MissingSecretError,
        SyncStop,
        StoreError,
        UnstorableName,
        TransportError,
        OSError,
        PermissionError,
        sqlite3.OperationalError,
    ],
)
def test_gex_sync_baseline_ends_a_stop_with_one_redacted_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    ws = _sync_workspace(tmp_path)
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")

    def stopping(*args: object, **kwargs: object) -> None:
        raise error(f"made up, with {secret} in it")

    monkeypatch.setattr(adopt, "baseline", stopping)

    result = runner.invoke(
        app, ["sync", "baseline", str(ws.root), "--mirror", str(tmp_path)]
    )

    assert result.exit_code == 1
    assert result.output == "Error: made up, with *** in it\n"


def _held_folder(tmp_path: Path) -> tuple[Path, Path]:
    """A folder holding record 1's file under an old name, and the file of
    other names that gives that name."""
    held = tmp_path / "held"
    (held / "1").mkdir(parents=True)
    (held / "1" / "old name.pdf").write_bytes(b"made up")
    names = tmp_path / "names.tsv"
    names.write_text(
        f"record\tfile_id\tname\n1\t{file_id(1)}\told name.pdf\n", encoding="utf-8"
    )
    return held, names


def test_gex_sync_baseline_makes_a_dry_run_and_names_its_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    held, names = _held_folder(tmp_path)

    result = runner.invoke(
        app,
        [
            "sync",
            "baseline",
            str(ws.root),
            "--mirror",
            str(held),
            "--other-names",
            str(names),
        ],
    )

    assert result.exit_code == 0, result.output
    assert len(result.stdout.splitlines()) == 1
    assert "a plan of 1 move" in result.stdout
    assert "plan.tsv" in result.stdout
    assert "report.txt" in result.stdout
    assert fake.requests
    assert (held / "1" / "old name.pdf").read_bytes() == b"made up"
    assert not any((ws.root / "data" / "nzgd" / "mirror").iterdir())


def test_gex_sync_baseline_apply_without_a_dry_run_exits_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    held, _ = _held_folder(tmp_path)

    result = runner.invoke(
        app, ["sync", "baseline", str(ws.root), "--mirror", str(held), "--apply"]
    )

    _assert_one_line(result)
    assert "no baseline waits to be applied" in result.output
    assert fake.requests == []
    assert not (ws.root / "data" / "nzgd").exists()


def test_gex_sync_baseline_apply_after_a_dry_run_adopts_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    held, names = _held_folder(tmp_path)
    given = ["--mirror", str(held), "--other-names", str(names)]
    dry = runner.invoke(app, ["sync", "baseline", str(ws.root), *given])
    assert dry.exit_code == 0, dry.output
    asked = len(fake.requests)
    monkeypatch.delenv("NZGD_API_KEY")

    result = runner.invoke(app, ["sync", "baseline", str(ws.root), *given, "--apply"])

    assert result.exit_code == 0, result.output
    assert len(result.stdout.splitlines()) == 1
    assert "applied: 1 file moved (1 renamed, 0 to the archive)" in result.stdout
    assert "1 file hashed" in result.stdout
    assert "the catalog of 1 record" in result.stdout
    assert fake.requests[asked:] == []
    mirror = ws.root / "data" / "nzgd" / "mirror"
    assert (mirror / "1" / "made-up.pdf").read_bytes() == b"made up"
    assert not held.exists()
    assert (
        ws.root / "data" / "nzgd" / "state" / "investigation_catalog.csv.gz"
    ).exists()


def test_gex_sync_baseline_after_the_apply_says_it_was_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    held, names = _held_folder(tmp_path)
    given = ["sync", "baseline", str(ws.root), "--mirror", str(held)]
    given += ["--other-names", str(names)]
    assert runner.invoke(app, given).exit_code == 0
    assert runner.invoke(app, [*given, "--apply"]).exit_code == 0
    asked = len(fake.requests)

    for line in (given, [*given, "--apply"]):
        result = runner.invoke(app, line)

        _assert_one_line(result)
        assert "already applied" in result.output
        assert "not a folder" not in result.output
    assert fake.requests[asked:] == []


def test_gex_sync_baseline_abandon_needs_no_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    abandoned: list[tuple[object, ...]] = []
    baselines: list[object] = []
    monkeypatch.setattr(adopt, "abandon", lambda *a, **k: abandoned.append((*a, k)))
    monkeypatch.setattr(adopt, "baseline", lambda *a, **k: baselines.append(k))

    result = runner.invoke(app, ["sync", "baseline", str(ws.root), "--abandon"])

    assert result.exit_code == 0, result.output
    assert abandoned == [(ws, load_config(ws.config_path), {})]
    assert baselines == []


def test_gex_sync_baseline_abandon_with_apply_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    called: list[object] = []
    monkeypatch.setattr(adopt, "abandon", lambda *a, **k: called.append(k))
    monkeypatch.setattr(adopt, "baseline", lambda *a, **k: called.append(k))

    result = runner.invoke(
        app,
        ["sync", "baseline", str(ws.root), "--mirror", str(tmp_path), "--abandon"]
        + ["--apply"],
    )

    assert result.exit_code == 2
    words = " ".join(result.output.replace("│", " ").split())
    assert "--abandon and --apply" in words
    assert called == []


def test_gex_sync_baseline_abandon_ends_a_stop_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)

    result = runner.invoke(app, ["sync", "baseline", str(ws.root), "--abandon"])

    _assert_one_line(result)
    assert "no baseline is unfinished" in result.output
    assert not (ws.root / "data" / "nzgd").exists()


def test_the_help_of_gex_sync_baseline_names_abandon() -> None:
    words = _help("sync", "baseline")

    assert "--abandon" in words
    assert "End the baseline that has not ended" in words


def test_gex_sync_baseline_abandon_after_a_dry_run_lets_a_run_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    held, names = _held_folder(tmp_path)
    given = ["--mirror", str(held), "--other-names", str(names)]
    assert runner.invoke(app, ["sync", "baseline", str(ws.root), *given]).exit_code == 0
    refused = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])
    _assert_one_line(refused)
    assert "gex sync baseline --abandon" in refused.output
    asked = len(fake.requests)
    monkeypatch.delenv("NZGD_API_KEY")

    result = runner.invoke(app, ["sync", "baseline", str(ws.root), "--abandon"])

    assert result.exit_code == 0, result.output
    assert len(result.stdout.splitlines()) == 1
    assert "abandoned at phase plan" in result.stdout
    assert fake.requests[asked:] == []
    assert (held / "1" / "old name.pdf").read_bytes() == b"made up"
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    run = runner.invoke(app, ["sync", "run", str(ws.root), "--plan-only"])
    assert run.exit_code == 0, run.output
    dry = runner.invoke(app, ["sync", "baseline", str(ws.root), *given])
    assert dry.exit_code == 0, dry.output
    assert "baseline " in dry.stdout


def test_gex_sync_baseline_with_a_mirror_in_the_sources_folder_exits_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    fake = FakeNzgd([])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    inside = ws.root / "data" / "nzgd" / "old"
    inside.mkdir(parents=True)

    result = runner.invoke(
        app, ["sync", "baseline", str(ws.root), "--mirror", str(inside)]
    )

    _assert_one_line(result)
    assert "source's folder" in result.output
    assert fake.requests == []


# gex sync verify.


def test_gex_sync_help_lists_verify() -> None:
    result = runner.invoke(app, ["sync", "--help"])

    assert result.exit_code == 0, result.output
    assert any(line.split()[1:2] == ["verify"] for line in result.output.splitlines())


def test_the_help_of_gex_sync_verify_says_what_it_does() -> None:
    words = _help("sync", "verify")

    assert "never checked against its blob in NZGD's file store" in words
    assert "A file that differs is only marked" in words
    assert "Nothing in the mirror, the archive or staging/ is changed" in words
    assert "goes on after the last record checked" in words
    assert "stops a verify once: the next call passes it by" in words
    assert "It is refused while a gex sync run or baseline has not ended" in words
    assert "waits for" not in words
    assert "from where the pass stands" in words
    for flag in ("--records", "--replace-uploads"):
        assert flag in words
    assert "gex sync verify checks" in _help("sync")


@pytest.mark.parametrize("records", ["0", "-1"])
def test_gex_sync_verify_with_records_below_1_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: str
) -> None:
    ws = _sync_workspace(tmp_path)
    called: list[object] = []
    monkeypatch.setattr(sync_verify, "verify", lambda *a, **k: called.append(k))

    result = runner.invoke(app, ["sync", "verify", str(ws.root), "--records", records])

    assert result.exit_code == 2
    assert "--records" in result.output
    assert called == []


def test_gex_sync_verify_passes_its_options_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    calls = []

    def recording(workspace: Workspace, config: object, **given: object) -> None:
        calls.append((workspace, config, given))

    monkeypatch.setattr(sync_verify, "verify", recording)

    first = runner.invoke(app, ["sync", "verify", str(ws.root)])
    second = runner.invoke(
        app, ["sync", "verify", str(ws.root), "--records", "5", "--replace-uploads"]
    )

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    config = load_config(ws.config_path)
    assert calls == [
        (ws, config, {"records": None, "replace_uploads": False}),
        (ws, config, {"records": 5, "replace_uploads": True}),
    ]


def test_gex_sync_verify_checks_the_held_files_and_says_so_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    site = _made_up_site(monkeypatch)
    assert runner.invoke(app, ["sync", "run", str(ws.root)]).exit_code == 0
    layout = SourceLayout(ws.root / "data" / "nzgd")
    with Store(layout.store) as store:
        store.connection_for_tests.execute(
            "UPDATE file SET checked_at = NULL, etag = NULL"
        )
    asked = len(site.blobs.requests)

    result = runner.invoke(app, ["sync", "verify", str(ws.root)])

    assert result.exit_code == 0, result.output
    (line,) = result.stdout.splitlines()
    assert line.startswith("verify ")
    assert "ended as done: 1 record checked, 1 held file: 1 the same" in line
    assert line.endswith("report.txt")
    assert [request.method for request in site.blobs.requests[asked:]] == ["HEAD"]


def test_gex_sync_verify_abandon_is_given_alone_and_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    site = _made_up_site(monkeypatch)
    monkeypatch.delenv("NZGD_API_KEY")

    beside = runner.invoke(
        app, ["sync", "verify", str(ws.root), "--abandon", "--records", "2"]
    )
    alone = runner.invoke(app, ["sync", "verify", str(ws.root), "--abandon"])

    _assert_one_line(beside)
    assert "--abandon is given alone" in beside.output
    _assert_one_line(alone)
    assert "no verify is unfinished" in alone.output
    assert site.nzgd.requests == []
    assert "--abandon" in _help("sync", "verify")


def test_gex_sync_verify_without_a_store_ends_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _sync_workspace(tmp_path)
    site = _made_up_site(monkeypatch)

    result = runner.invoke(app, ["sync", "verify", str(ws.root)])

    _assert_one_line(result)
    assert "nothing to verify" in result.output
    assert site.nzgd.requests == []
    assert not (ws.root / "data" / "nzgd").exists()


# A sync's mirror is known by its folder (the security review's M4), and is
# not read half applied (the branch review's M-9).


def _a_sync_s_folder(top: Path) -> SourceLayout:
    """A sync's folder elsewhere: its mirror, and its state with a lock."""
    layout = SourceLayout(top / "nzgd")
    layout.create()
    layout.lock.touch()
    return layout


@pytest.mark.parametrize(
    "lines",
    [
        [],  # no root: files_dir alone names the mirror
        ['root = "data"'],  # a root that is not the mirror's
    ],
    ids=["no root", "another root"],
)
def test_extract_of_a_sync_s_mirror_known_by_its_folder_holds_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lines: list[str]
) -> None:
    ws = ready_workspace(tmp_path)
    (ws.root / "data").mkdir()
    sync = _a_sync_s_folder(tmp_path / "elsewhere")
    with ws.config_path.open("a", encoding="utf-8") as config_file:
        config_file.write("\n".join([f'files_dir = "{sync.mirror}"', *lines, ""]))
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    with locks.hold(sync.lock, shared=False, holder="gex sync somewhere"):
        refused = runner.invoke(app, ["extract", str(ws.root)])
    held = []

    def fake_extract(workspace: Workspace, config: object, **given: object) -> None:
        with (
            pytest.raises(locks.LockHeldError),
            locks.hold(sync.lock, shared=False, holder="a writer"),
        ):
            pass
        held.append(1)

    monkeypatch.setattr(pipeline, "extract", fake_extract)
    allowed = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(refused)
    assert "gex sync somewhere" in refused.output
    assert not ran
    assert allowed.exit_code == 0, allowed.output
    assert held == [1]


def test_extract_of_a_sync_s_mirror_by_a_link_holds_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = ready_workspace(tmp_path)
    sync = _a_sync_s_folder(tmp_path / "elsewhere")
    (tmp_path / "files").symlink_to(sync.mirror)
    with ws.config_path.open("a", encoding="utf-8") as config_file:
        config_file.write(f'files_dir = "{tmp_path / "files"}"\n')
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: None)

    with locks.hold(sync.lock, shared=False, holder="gex sync somewhere"):
        result = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(result)
    assert "gex sync somewhere" in result.output


def test_extract_of_a_folder_named_mirror_without_a_lock_beside_takes_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = ready_workspace(tmp_path)
    mirror = tmp_path / "elsewhere" / "mirror"
    mirror.mkdir(parents=True)
    with ws.config_path.open("a", encoding="utf-8") as config_file:
        config_file.write(f'files_dir = "{mirror}"\n')
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: None)

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "elsewhere" / "state").exists()


def _run_at(layout: SourceLayout, kind: str, phase: str | None) -> str:
    """A run of a kind in the sync's store, at a phase, or ended as done (None)."""
    with Store(layout.store) as store:
        run = store.begin_run(kind, "1.2.3", "2026-12-01T00:00:00Z", types=("CPT",))
        if phase is None:
            store.end_run(run.run_id, sync_model.DONE, "2026-12-01T01:00:00Z")
        else:
            for each in sync_model.WORKING_PHASES[1:]:
                store.set_phase(run.run_id, each)
                if each == phase:
                    break
    return run.name


@pytest.mark.parametrize(
    ("kind", "phase", "way"),
    [
        (sync_model.KIND_RUN, sync_model.APPLY, "gex sync run"),
        (sync_model.KIND_RUN, sync_model.CATALOG, "gex sync run"),
        (sync_model.KIND_BASELINE, sync_model.APPLY, "gex sync baseline"),
        (sync_model.KIND_BASELINE, sync_model.CATALOG, "gex sync baseline"),
    ],
)
@pytest.mark.parametrize("by", ["root", "folder"])
def test_extract_is_refused_while_a_run_of_the_source_is_half_applied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    phase: str,
    way: str,
    by: str,
) -> None:
    if by == "root":
        ws, layout = _workspace_with_a_source_root(tmp_path)
        layout.create()
    else:
        ws = ready_workspace(tmp_path)
        layout = _a_sync_s_folder(tmp_path / "elsewhere")
        with ws.config_path.open("a", encoding="utf-8") as config_file:
            config_file.write(f'files_dir = "{layout.mirror}"\n')
    name = _run_at(layout, kind, phase)
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    result = runner.invoke(app, ["extract", str(ws.root)])

    _assert_one_line(result)
    assert f"{kind} {name}" in result.output
    assert f"at phase {phase}" in result.output
    assert way in result.output
    assert not ran


@pytest.mark.parametrize(
    ("kind", "phase"),
    [
        (sync_model.KIND_RUN, sync_model.PLAN),
        (sync_model.KIND_RUN, sync_model.FETCH),
        (sync_model.KIND_RUN, None),
        (sync_model.KIND_BASELINE, sync_model.PLAN),
        (sync_model.KIND_VERIFY, sync_model.FETCH),
    ],
)
def test_extract_is_allowed_while_no_run_is_half_applied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    phase: str | None,
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path)
    layout.create()
    _run_at(layout, kind, phase)
    ran = []
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: ran.append(1))

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert ran == [1]


def test_the_store_is_only_read_and_never_made_by_an_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, layout = _workspace_with_a_source_root(tmp_path)
    monkeypatch.setattr(pipeline, "extract", lambda *args, **kwargs: None)

    result = runner.invoke(app, ["extract", str(ws.root)])

    assert result.exit_code == 0, result.output
    assert not layout.store.exists()
    # A store of version 1 stays of version 1.
    with Store(layout.store) as store:
        store.connection_for_tests.execute("DROP TABLE staged")
        store.connection_for_tests.execute("UPDATE store_info SET schema_version = 1")
    result = runner.invoke(app, ["extract", str(ws.root)])
    assert result.exit_code == 0, result.output
    with contextlib.closing(sqlite3.connect(layout.store)) as connection:
        (version,) = connection.execute(
            "SELECT schema_version FROM store_info"
        ).fetchone()
    assert version == 1


def test_the_help_of_gex_vs30_says_what_the_limits_on_a_profile_withhold() -> None:
    """The design's paragraph in substance: why, how to raise them, what then."""
    words = _help("vs30")

    assert "Estimate Vs30 for each CPT sounding" in words
    assert "not eligible" in words
    assert "starts below max_profile_start_m (3 m by default)" in words
    assert "a gap wider than max_profile_gap_m (5 m by default)" in words
    assert "within the depth it averages to" in words
    assert "held from the surface down to it" in words
    assert "halfway to its neighbours" in words
    assert "under [parameters.vs30] in config.toml (inf for no limit)" in words
    assert "less reliable" in words
    assert "profile_top_m and largest_gap_m" in words
    # The list of commands keeps the one sentence.
    listed = _help()
    assert "Estimate Vs30 for each CPT sounding" in listed
    assert "max_profile_start_m" not in listed
