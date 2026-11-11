from pathlib import Path

import pytest

from geotech_extract.workspace import Workspace, WorkspaceLockedError


def test_paths(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    assert ws.config_path == tmp_path / "config.toml"
    assert ws.state_path == tmp_path / "state.sqlite"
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
    with ws.lock(), pytest.raises(WorkspaceLockedError), Workspace(tmp_path).lock():
        pass
    with ws.lock():
        pass
