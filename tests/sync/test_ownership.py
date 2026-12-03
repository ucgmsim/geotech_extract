"""The source's folder is the caller's own: refused otherwise; what is made is private.

Every ``gex sync`` command refuses, before its lock and in one line, a
source's folder (``<root>/nzgd`` and its ``state/``, ``state/runs/``,
``mirror/``, ``archive/``, ``staging/``) that another account owns or that
its group or others can write; it makes what it makes under a umask of 027;
and it follows no symbolic link at its log, its lock or its run's folder.
The test session's umask is 022 (``tests/conftest.py``), so that the folders
a test makes by hand pass the check.
"""

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from geotech_extract import times
from geotech_extract.cli import app
from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.sync import adopt, common, model
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import (
    UMASK,
    SourceLayout,
    made_private,
    refuse_others,
)
from geotech_extract.sync.store import Store
from geotech_extract.workspace import Workspace
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    record,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def _source(tmp_path: Path) -> tuple[Workspace, RunConfig, SourceLayout]:
    root = tmp_path / "data"
    root.mkdir()
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    config = RunConfig(
        source="nzgd",
        source_options={"root": str(root), "types": ["CPT"]},
        parameters={},
        context={},
    )
    layout = SourceLayout(root / "nzgd")
    layout.create()
    Store(layout.store).close()
    return workspace, config, layout


def _commands(
    workspace: Workspace, config: RunConfig, held: Path
) -> dict[str, Callable[[], Any]]:
    """Each ``gex sync`` command, as the library gives it, asking nothing."""
    fake = FakeNzgd([])
    time = FakeTime()
    return {
        "run": lambda: sync_run.run(
            workspace,
            config,
            plan_only=True,
            allow_large_plan=False,
            transport=fake,
            clock=time.clock,
            sleep=time.sleep,
        ),
        "run --abandon": lambda: sync_run.run(
            workspace, config, plan_only=False, allow_large_plan=False, abandon=True
        ),
        "verify": lambda: sync_verify.verify(
            workspace, config, records=None, replace_uploads=False, transport=fake
        ),
        "verify --abandon": lambda: sync_verify.abandon(
            workspace, config, others=False
        ),
        "baseline": lambda: adopt.baseline(
            workspace,
            config,
            mirror=held,
            other_names=None,
            earlier_catalog=None,
            apply=False,
            transport=fake,
            clock=time.clock,
            sleep=time.sleep,
        ),
        "baseline --apply": lambda: adopt.baseline(
            workspace,
            config,
            mirror=held,
            other_names=None,
            earlier_catalog=None,
            apply=True,
            transport=fake,
        ),
        "baseline --abandon": lambda: adopt.abandon(workspace, config),
    }


COMMANDS = [
    "run",
    "run --abandon",
    "verify",
    "verify --abandon",
    "baseline",
    "baseline --apply",
    "baseline --abandon",
]


def _folder(layout: SourceLayout, which: str) -> Path:
    return {
        "nzgd": layout.root,
        "state": layout.state,
        "runs": layout.runs,
        "mirror": layout.mirror,
        "archive": layout.archive,
        "staging": layout.staging,
    }[which]


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    "which", ["nzgd", "state", "runs", "mirror", "archive", "staging"]
)
@pytest.mark.parametrize("bits", [stat.S_IWGRP, stat.S_IWOTH])
def test_a_folder_others_can_write_refuses_every_command_before_its_lock(
    tmp_path: Path, command: str, which: str, bits: int
) -> None:
    workspace, config, layout = _source(tmp_path)
    held = tmp_path / "held"
    held.mkdir()
    folder = _folder(layout, which)
    folder.chmod(stat.S_IMODE(folder.stat().st_mode) | bits)
    before = sorted(path.name for path in layout.state.iterdir())

    with pytest.raises(SyncStop) as raised:
        _commands(workspace, config, held)[command]()

    words = str(raised.value)
    assert "\n" not in words
    assert (
        f"the sync's folder {folder} can be written by its group or by others" in words
    )
    assert f"mode {stat.filemode(folder.stat().st_mode)}" in words
    assert f"chmod -R g-w,o-w {folder}" in words
    assert "Nothing was done" in words
    # Refused before the lock: no lock file was made, nothing was written.
    assert sorted(path.name for path in layout.state.iterdir()) == before
    assert not layout.lock.exists()


def test_a_folder_of_another_account_is_refused_naming_its_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, layout = _source(tmp_path)
    mine = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: mine + 1)

    with pytest.raises(SyncStop) as raised:
        refuse_others(layout)

    words = str(raised.value)
    assert f"the sync's folder {layout.root} is owned by" in words
    assert "who runs gex" in words
    assert f"chmod -R g-w,o-w {layout.root}, and the sync is run as" in words


def test_the_folders_of_the_caller_alone_pass(tmp_path: Path) -> None:
    _, _, layout = _source(tmp_path)
    (layout.root.parent).chmod(0o777)  # the root itself is not the source's folder

    refuse_others(layout)


def test_a_source_not_yet_made_passes(tmp_path: Path) -> None:
    refuse_others(SourceLayout(tmp_path / "none" / "nzgd"))


def test_made_private_sets_the_umask_and_puts_it_back(tmp_path: Path) -> None:
    before = os.umask(0o022)
    os.umask(before)

    with made_private():
        (tmp_path / "folder").mkdir()
        (tmp_path / "file").write_text("made up", encoding="utf-8")
        inside = os.umask(UMASK)
        os.umask(inside)

    assert inside == 0o027
    assert stat.S_IMODE((tmp_path / "folder").stat().st_mode) == 0o750
    assert stat.S_IMODE((tmp_path / "file").stat().st_mode) == 0o640
    after = os.umask(0o022)
    os.umask(after)
    assert after == before


def _modes(top: Path) -> dict[str, int]:
    return {
        path.relative_to(top).as_posix(): stat.S_IMODE(path.lstat().st_mode)
        for path in [top, *top.rglob("*")]
    }


def test_the_commands_make_what_they_make_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    (workspace.root / "data").mkdir()
    workspace.config_path.write_text(
        '[source]\nname = "nzgd"\nroot = "data"\ntypes = ["CPT"]\n', encoding="utf-8"
    )
    fake = FakeNzgd([record(1, "CPT", files=[file_entry(file_id(1), "made-up.pdf")])])
    monkeypatch.setattr(common, "default_transport", lambda: fake)
    before = os.umask(0o022)
    os.umask(before)

    result = runner.invoke(app, ["sync", "run", str(workspace.root), "--plan-only"])

    assert result.exit_code == 0, result.output
    modes = _modes(workspace.root / "data" / "nzgd")
    folders = {
        name
        for name, _ in modes.items()
        if (workspace.root / "data" / "nzgd" / name).is_dir()
    }
    assert {"state", "state/runs", "mirror", "archive", "staging"} <= folders
    for name, mode in modes.items():
        expected = 0o750 if name in folders else 0o640
        assert mode == expected, (name, oct(mode))
    assert "state/lock" in modes
    assert any(name.endswith("/run.log") for name in modes)
    after = os.umask(0o022)
    os.umask(after)
    assert after == before


# No symbolic link is followed at a run's log, its folder, or the lock.


def _first_run_name() -> str:
    return model.run_name(times.utc_text(START), 1)


def _plan_only(workspace: Workspace, config: RunConfig) -> None:
    time = FakeTime()
    sync_run.run(
        workspace,
        config,
        plan_only=True,
        allow_large_plan=False,
        transport=FakeNzgd([]),
        clock=time.clock,
        sleep=time.sleep,
    )


def test_a_run_log_that_is_a_link_is_not_written_through(tmp_path: Path) -> None:
    workspace, config, layout = _source(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("the user's own\n", encoding="utf-8")
    folder = layout.run_dir(_first_run_name())
    folder.mkdir()
    (folder / "run.log").symlink_to(outside)

    with pytest.raises(SyncStop, match="symbolic link"):
        _plan_only(workspace, config)

    assert outside.read_text(encoding="utf-8") == "the user's own\n"


def test_a_run_folder_that_is_a_link_is_refused(tmp_path: Path) -> None:
    workspace, config, layout = _source(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    layout.run_dir(_first_run_name()).symlink_to(outside)

    with pytest.raises(SyncStop, match="symbolic link"):
        _plan_only(workspace, config)

    assert list(outside.iterdir()) == []


def test_a_verify_folder_that_is_a_link_is_refused(tmp_path: Path) -> None:
    workspace, config, layout = _source(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    layout.run_dir(_first_run_name()).symlink_to(outside)

    with pytest.raises(SyncStop, match="symbolic link"):
        sync_verify.verify(
            workspace,
            config,
            records=None,
            replace_uploads=False,
            transport=FakeNzgd([]),
            clock=FakeTime().clock,
        )

    assert list(outside.iterdir()) == []


def test_abandon_does_not_write_through_a_run_folder_that_is_a_link(
    tmp_path: Path,
) -> None:
    workspace, config, layout = _source(tmp_path)
    with Store(layout.store) as store:
        run = store.begin_run(
            model.KIND_RUN, "1.2.3", times.utc_text(START), types=("CPT",)
        )
    outside = tmp_path / "outside"
    outside.mkdir()
    layout.run_dir(run.name).symlink_to(outside)

    with pytest.raises(SyncStop, match="symbolic link"):
        sync_run.run(
            workspace, config, plan_only=False, allow_large_plan=False, abandon=True
        )

    assert list(outside.iterdir()) == []
    with Store(layout.store) as store:
        assert store.unfinished_run(model.KIND_RUN) is not None


def test_a_lock_that_is_a_link_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "outside.txt"
    target.write_text("the user's own\n", encoding="utf-8")
    lock = tmp_path / "lock"
    lock.symlink_to(target)

    with pytest.raises(OSError), hold(lock, shared=False, holder="made up"):
        pytest.fail("the lock was taken through a link")

    assert target.read_text(encoding="utf-8") == "the user's own\n"
