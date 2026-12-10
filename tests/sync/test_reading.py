from pathlib import Path
from typing import NoReturn

import pytest

from geotech_extract import locks, statements
from geotech_extract.config import RunConfig, load_defaults
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.reading import holding_the_mirrors_read
from geotech_extract.workspace import Workspace


class _RefusedError(Exception):
    pass


def _cannot_hold(error: OSError) -> NoReturn:
    raise _RefusedError(error)


def _rooted(tmp_path: Path) -> tuple[Workspace, RunConfig, SourceLayout]:
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    config = RunConfig(
        source="nzgd",
        source_options={"root": str(tmp_path / "data")},
        parameters=load_defaults()["parameters"],
        context={},
    )
    return workspace, config, SourceLayout(tmp_path / "data" / "nzgd")


def test_the_lock_of_the_mirror_read_is_held_shared_for_the_block(
    tmp_path: Path,
) -> None:
    workspace, config, layout = _rooted(tmp_path)
    layout.mirror.mkdir(parents=True)

    with holding_the_mirrors_read(
        workspace, config, holder="a reader", cannot_hold=_cannot_hold
    ):
        assert layout.state.is_dir()
        with locks.hold(layout.lock, shared=True, holder="another reader"):
            pass
        with (
            pytest.raises(locks.LockHeldError, match="a reader"),
            locks.hold(layout.lock, shared=False, holder="a writer"),
        ):
            pass

    with locks.hold(layout.lock, shared=False, holder="after"):
        pass


def test_a_lock_that_cannot_be_made_is_handed_to_the_caller(tmp_path: Path) -> None:
    workspace, config, layout = _rooted(tmp_path)
    layout.mirror.mkdir(parents=True)
    layout.state.write_text("not a folder")
    entered = []

    with (
        pytest.raises(_RefusedError) as raised,
        holding_the_mirrors_read(
            workspace, config, holder="a reader", cannot_hold=_cannot_hold
        ),
    ):
        entered.append(1)

    assert isinstance(raised.value.args[0], OSError)
    assert not entered


def test_files_that_are_no_mirror_take_no_lock(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    config = RunConfig(
        source="local",
        source_options={},
        parameters=load_defaults()["parameters"],
        context={},
    )

    with holding_the_mirrors_read(
        workspace, config, holder="a reader", cannot_hold=_cannot_hold
    ):
        pass

    assert sorted(path.name for path in tmp_path.iterdir()) == ["ws"]


def _a_sync(root: Path, *, locked: bool = True) -> SourceLayout:
    """Make a sync's folders: a mirror, with a lock beside it if locked."""
    layout = SourceLayout(root)
    layout.mirror.mkdir(parents=True)
    if locked:
        layout.state.mkdir()
        layout.lock.touch()
    return layout


def _held(layout: SourceLayout) -> bool:
    """Tell whether another holds a sync's lock: it cannot be held alone."""
    if not layout.state.is_dir():
        return False
    try:
        with locks.hold(layout.lock, shared=False, holder="a writer"):
            return False
    except locks.LockHeldError:
        return True


@pytest.mark.parametrize(
    ("root", "files"),
    [
        ("set", "the root's mirror"),
        ("set, its sync never locked yet", "the root's mirror"),
        ("set", "the root's mirror by another path"),
        ("set", "another sync's mirror"),
        ("set", "a plain folder"),
        ("not set", "another sync's mirror"),
        ("not set", "a folder named mirror with no lock beside it"),
        ("not set", "a plain folder"),
        ("not set", "the workspace's own"),
    ],
)
def test_the_syncs_a_statement_names_are_those_whose_locks_are_held(
    tmp_path: Path, root: str, files: str
) -> None:
    """A step's statement names the syncs whose locks the step holds.

    ``statements.syncs_of_the_files`` names the syncs that a statement says
    the step read; ``holding_the_mirrors_read`` holds their locks while the
    step reads. Each works the syncs out by its own lines, so they must agree.
    """
    by_root = _a_sync(tmp_path / "data" / "nzgd", locked=root == "set")
    other = _a_sync(tmp_path / "elsewhere" / "nzgd")
    (tmp_path / "plain").mkdir()
    (tmp_path / "no lock" / "mirror").mkdir(parents=True)
    (tmp_path / "another path").symlink_to(tmp_path / "data")
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    options = {} if root == "not set" else {"root": str(tmp_path / "data")}
    named_files = {
        "the root's mirror by another path": tmp_path / "another path/nzgd/mirror",
        "another sync's mirror": other.mirror,
        "a plain folder": tmp_path / "plain",
        "a folder named mirror with no lock beside it": tmp_path / "no lock/mirror",
    }
    if files in named_files:
        options["files_dir"] = str(named_files[files])
    config = RunConfig(
        source="local" if root == "not set" else "nzgd",
        source_options=options,
        parameters=load_defaults()["parameters"],
        context={},
    )

    named = statements.syncs_of_the_files(workspace, config)
    with holding_the_mirrors_read(
        workspace, config, holder="a reader", cannot_hold=_cannot_hold
    ):
        held = [layout for layout in (by_root, other) if _held(layout)]

    assert sorted(str(layout.lock.resolve()) for layout in named) == sorted(
        str(layout.lock.resolve()) for layout in held
    )
    # Each sync once: one where the files are a sync's mirror, else none.
    a_mirror = files in (
        "the root's mirror",
        "the root's mirror by another path",
        "another sync's mirror",
    )
    assert len(named) == len(held) == (1 if a_mirror else 0)
