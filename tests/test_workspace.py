import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from geotech_extract.workspace import Workspace, WorkspaceLockedError


def test_paths(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    assert ws.config_path == tmp_path / "config.toml"
    assert not hasattr(ws, "state_path")
    assert ws.files_dir == tmp_path / "files"
    assert ws.results_dir == tmp_path / "results"
    assert ws.databases_dir == tmp_path / "databases"
    assert ws.reports_dir == tmp_path / "reports"
    assert ws.logs_dir == tmp_path / "logs"
    assert ws.lock_path == tmp_path / ".lock"


def test_create_is_idempotent_and_preserves_content(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.create()
    (ws.results_dir / "keep.txt").write_text("x")
    ws.create()
    for directory in (
        ws.files_dir,
        ws.results_dir,
        ws.databases_dir,
        ws.reports_dir,
        ws.logs_dir,
    ):
        assert directory.is_dir()
    assert (ws.results_dir / "keep.txt").read_text() == "x"


def test_lock_is_exclusive_and_released(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.create()
    with ws.lock():
        started = time.monotonic()
        with (
            pytest.raises(WorkspaceLockedError, match=str(tmp_path)),
            Workspace(tmp_path).lock(),
        ):
            pass
        assert time.monotonic() - started < 1.0
    with ws.lock():
        pass


HOLD_THE_LOCK = """
import sys
from pathlib import Path

from geotech_extract.workspace import Workspace

with Workspace(Path(sys.argv[1])).lock():
    print("locked", flush=True)
    sys.stdin.readline()
"""


def test_lock_is_exclusive_across_processes(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.create()
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_THE_LOCK, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(WorkspaceLockedError), ws.lock():
            pass
    finally:
        holder.communicate(input="\n", timeout=10)
    with ws.lock():
        pass


def test_new_workspace_is_closed_to_other_accounts(tmp_path: Path) -> None:
    # Under the usual umask 022 only the mode given to mkdir closes "others",
    # whatever the umask of the person who runs the test.
    before = os.umask(0o022)
    try:
        workspace = Workspace(tmp_path / "new")
        workspace.create()
    finally:
        os.umask(before)
    assert workspace.root.stat().st_mode & 0o777 == 0o750
