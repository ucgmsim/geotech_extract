from pathlib import Path
from typing import NoReturn

import pytest

from geotech_extract import locks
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
