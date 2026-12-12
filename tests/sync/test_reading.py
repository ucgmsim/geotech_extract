import contextlib
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

import pytest
from typer.testing import CliRunner

from geotech_extract import locks, statements
from geotech_extract.cli import app
from geotech_extract.config import RunConfig, load_config, load_defaults
from geotech_extract.errors import PipelineError
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.reading import holding_the_mirrors_read, refuse_half_applied
from geotech_extract.workspace import Workspace
from tests.permissions import needs_permissions, read_only, tree
from tests.sync import states
from tests.sync.fake_api import START

runner = CliRunner()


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
    step reads. Check the locks themselves against the list.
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


# A reader under another account: the store read where it cannot be written.
# The folder is made read-only for the test's own account (tests/permissions.py).


@pytest.fixture(scope="module")
def done_once(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A sync folder whose one run ended as done (``tests/sync/states.py``)."""
    folder = tmp_path_factory.mktemp("done")
    states.build(folder, "done", now=START)
    return folder


@pytest.fixture
def done(done_once: Path, tmp_path: Path) -> tuple[Workspace, SourceLayout]:
    """A copy of that folder for the test, its workspace and the sync's folders."""
    folder = tmp_path / "copy"
    shutil.copytree(done_once, folder)
    workspace = Workspace(folder / "workspace")
    config = load_config(workspace.config_path)
    return workspace, source_layout(workspace, config)


def _last_run_that_moved_as_written(layout: SourceLayout) -> dict | None:
    """The last run that moved a file, read from the store as it is on the disk."""
    uri = f"file:{layout.store}?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as store:
        return statements.last_run_that_moved(store)


def test_a_reader_makes_nothing_beside_the_store_it_reads(
    done: tuple[Workspace, SourceLayout],
) -> None:
    _, layout = done
    assert sorted(path.name for path in layout.state.glob("sync.sqlite*")) == [
        "sync.sqlite"
    ]
    expected = _last_run_that_moved_as_written(layout)
    assert expected is not None
    before = tree(layout.root)

    refuse_half_applied(layout)
    found = statements.source_state([layout])

    assert found == [{"sync": str(layout.root.resolve()), "last_run": expected}]
    assert tree(layout.root) == before


@needs_permissions
def test_a_reader_reads_the_store_of_a_folder_it_cannot_write(
    done: tuple[Workspace, SourceLayout],
) -> None:
    _, layout = done
    expected = _last_run_that_moved_as_written(layout)
    before = tree(layout.root)

    with read_only(layout.root):
        refuse_half_applied(layout)
        found = statements.source_state([layout])
        assert tree(layout.root) == before

    assert found == [{"sync": str(layout.root.resolve()), "last_run": expected}]


CUT_OFF_AT_APPLY = """
import os
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("PRAGMA wal_autocheckpoint = 0")
connection.execute("UPDATE run SET ended_at = NULL, phase = 'apply'")
os._exit(0)
"""
"""A command that writes the store and is cut off before it closes it: the run
done is back at its apply, in the store's log (``sync.sqlite-wal``) only."""


@needs_permissions
def test_a_log_left_by_a_command_cut_off_is_read_or_refused_in_one_line(
    done: tuple[Workspace, SourceLayout],
) -> None:
    workspace, layout = done
    subprocess.run(
        [sys.executable, "-I", "-c", CUT_OFF_AT_APPLY, str(layout.store)], check=True
    )
    log = layout.store.with_name("sync.sqlite-wal")
    index = layout.store.with_name("sync.sqlite-shm")
    assert log.stat().st_size > 0
    half_applied = "has not ended and is at phase apply"

    # Where the log's index is there, the log is read through it, whether the
    # reader may write in state/ or not: the run is seen at its apply.
    with pytest.raises(SyncStop, match=half_applied):
        refuse_half_applied(layout)
    with read_only(layout.root), pytest.raises(SyncStop, match=half_applied):
        refuse_half_applied(layout)

    # Without it, a reader must write one beside the store, and here cannot.
    index.unlink()
    before = tree(layout.root)
    store, folder = layout.store.resolve(), layout.state.resolve()
    with read_only(layout.root):
        with pytest.raises(SyncStop) as refused:
            refuse_half_applied(layout)
        with pytest.raises(PipelineError) as not_stated:
            statements.source_state([layout])
        result = runner.invoke(app, ["index", str(workspace.root)])
    assert tree(layout.root) == before

    words = str(refused.value)
    assert words.startswith(
        f"the sync's store {store} cannot be read without writing ("
    )
    assert words.endswith(
        "): a command that was cut off left changes beside it, which SQLite can take"
        f" in only by writing in {folder}, and this account cannot write there. The"
        " next gex sync run, given by the account that owns the folder, takes the"
        " changes in; then give this command again"
    )
    assert str(not_stated.value) == words
    assert result.exit_code == 1
    assert result.stderr == f"Error: {words}\n"


CUT_OFF_IN_A_TRANSACTION = """
import os
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("PRAGMA cache_size = 1")
connection.execute("BEGIN")
connection.execute("UPDATE run SET ended_at = NULL, phase = 'apply'")
connection.execute("CREATE TABLE padding(x)")
connection.executemany(
    "INSERT INTO padding VALUES (?)", [("y" * 3000,) for _ in range(300)]
)
os._exit(0)
"""
"""A command that writes a store kept with a rollback journal, and is cut off
in the middle of a transaction: the journal it leaves must be rolled back."""


def test_a_journal_left_by_a_command_cut_off_is_refused_in_words_true_here(
    done: tuple[Workspace, SourceLayout],
) -> None:
    # This account may write in state/: the words do not say that it cannot.
    _, layout = done
    with contextlib.closing(sqlite3.connect(layout.store)) as store:
        store.execute("PRAGMA journal_mode = DELETE")
    subprocess.run(
        [sys.executable, "-I", "-c", CUT_OFF_IN_A_TRANSACTION, str(layout.store)],
        check=True,
    )
    assert layout.store.with_name("sync.sqlite-journal").stat().st_size > 0
    before = tree(layout.root)
    with pytest.raises(SyncStop) as refused:
        refuse_half_applied(layout)
    with pytest.raises(PipelineError) as not_stated:
        statements.source_state([layout])
    assert tree(layout.root) == before

    store, folder = layout.store.resolve(), layout.state.resolve()
    words = str(refused.value)
    assert words.startswith(
        f"the sync's store {store} cannot be read without writing ("
    )
    assert words.endswith(
        "): a command that was cut off left changes beside it, which SQLite can take"
        f" in only by writing in {folder}, and a step that only reads the store"
        " does not write. The next gex sync run takes the changes in; then give"
        " this command again"
    )
    assert str(not_stated.value) == words


def test_all_shared_locks_are_released_when_the_second_source_is_refused(
    tmp_path: Path,
) -> None:
    from geotech_extract.sync import reading

    first = _a_sync(tmp_path / "one" / "nzgd")
    second = _a_sync(tmp_path / "two" / "nzgd")
    with (
        locks.hold(second.lock, shared=False, holder="writer"),
        pytest.raises(locks.LockHeldError),
        reading.hold_for_reading(
            [first, second], holder="reader", cannot_hold=_cannot_hold
        ),
    ):
        pytest.fail("A writer holds the second source")
    assert not _held(first)
