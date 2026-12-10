"""A step that reads a sync's mirror: the locks it holds, and the runs it waits for.

``gex extract`` reads the files of the mirror, and ``gex index`` reads the
sync's catalog. No ``gex sync`` command may change them meanwhile. So the
step holds the sync's lock shared for its whole length, and is refused
while a run of the sync is half applied. Start at
:func:`holding_the_mirrors_read`.

Where it sits in a run: ``cli.py::_run_step`` holds
:func:`holding_the_mirrors_read` around ``gex extract``;
``cli.py::_holding_the_catalogs_read`` calls :func:`refuse_half_applied`
for ``gex index``; the statements of a build (``statements.py``) use
:func:`syncs_read` and :func:`cut_off_words`. This file calls
``locks.hold``, ``source_places`` and ``sql.connect_writing_nothing``.

When you would change it: when how a step holds a sync must change. A new
step that reads the mirror needs no change here: ``cli.py::_run_step``
holds the locks for a step given ``reads_source``.

Be careful: ``cli.py::_holding_the_catalogs_read`` copies the loop of
:func:`holding_the_mirrors_read` for the catalog: a change to how a step
holds a sync goes into both (a comment in ``cli.py`` says so). The tests
are in ``tests/sync/test_reading.py``, and
``test_extract_is_refused_while_a_run_of_the_source_is_half_applied`` in
``tests/test_cli.py``.

The details follow. A step of a build that reads the source's files
(``gex extract``) must not read a mirror a sync is changing. Whose mirror a
folder is, is told two ways, side by side:

- by ``source.root`` (``source_places.reads_the_mirror``): the files are the
  mirror under the root;
- by the folder itself (:func:`sync_of`): the folder read, resolved, is named
  ``mirror`` and has a ``state/lock`` beside it, whatever ``root``, the
  source's name and ``files_dir`` say.

The step holds the lock of each such sync shared for its whole length, so
that no ``gex sync`` command runs meanwhile; and it is refused, in one line,
while a run of kind ``run`` or ``baseline`` of that sync is unfinished at
``APPLY`` or ``CATALOG`` (:func:`refuse_half_applied`): the mirror is then
half applied (a record's old copy archived and its new one not yet moved
in) and its catalog old, until the run is finished (a baseline, by the
earlier version that began it: this one has no ``gex sync baseline``). The
store is only read for that: never made, nor brought to this version's
schema.

A reader under another account than the one that owns the sync's folder
may read the folder and not write in it. Such a reader holds the lock
shared all the same (``locks.hold`` needs no write access for that), and
reads the store without writing beside it (``sql.connect_writing_nothing``).
"""

import contextlib
import os
import sqlite3
from collections.abc import Callable, Generator
from pathlib import Path
from typing import NoReturn

from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.source_places import reads_the_mirror, source_files_dir
from geotech_extract.sql import cannot_be_read_without_writing, connect_writing_nothing
from geotech_extract.sync import model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.workspace import Workspace


def sync_of(files: Path) -> SourceLayout | None:
    """Tell whether a folder of files is a sync's mirror, by the folder itself.

    Parameters
    ----------
    files : Path
        The folder a step reads.

    Returns
    -------
    SourceLayout or None
        The sync's folders, if the folder, resolved, is named ``mirror`` and
        a ``state/lock`` is beside it; else None.
    """
    found = files.resolve()
    layout = SourceLayout(found.parent)
    if found.name == "mirror" and layout.lock.exists():
        return layout
    return None


def syncs_read(files: Path, by_root: SourceLayout | None) -> list[SourceLayout]:
    """Name the syncs whose mirror a step that reads a folder of files reads.

    Parameters
    ----------
    files : Path
        The folder the step reads.
    by_root : SourceLayout or None
        The source's folders under ``source.root``, if the folder is its
        mirror by that rule (``source_places.reads_the_mirror``); else None.

    Returns
    -------
    list[SourceLayout]
        That one, if any, then the sync the folder itself names
        (:func:`sync_of`) if it is another (their locks compared once
        resolved): each sync once.
    """
    found = [] if by_root is None else [by_root]
    by_folder = sync_of(files)
    if by_folder is not None and all(
        by_folder.lock.resolve() != each.lock.resolve() for each in found
    ):
        found.append(by_folder)
    return found


def cut_off_words(store: Path, error: sqlite3.Error) -> str:
    """Say that a step cannot read a sync's store without writing, and what mends it.

    For a store that ``sql.cannot_be_read_without_writing`` says so of: a
    command cut off left changes beside it. Where this account cannot write
    in the store's folder, as a reader under another account than the
    owner's cannot, the words say so, and who runs the sync. Where it can,
    the changes are in a journal that a store opened read-only cannot take
    in, and the words say that.

    Parameters
    ----------
    store : Path
        The sync's store.
    error : sqlite3.Error
        What SQLite said.

    Returns
    -------
    str
        One line: the store, what SQLite said, why it could not be read, and
        that the next ``gex sync run`` takes the changes in.
    """
    real = store.resolve()
    if os.access(real.parent, os.W_OK):
        why, who = "a step that only reads the store does not write", ""
    else:
        why = "this account cannot write there"
        who = ", given by the account that owns the folder,"
    return (
        f"the sync's store {real} cannot be read without writing ({error}): a"
        " command that was cut off left changes beside it, which SQLite can take"
        f" in only by writing in {real.parent}, and {why}. The next"
        f" {model.RUN_COMMAND}{who} takes the changes in; then give this command"
        " again"
    )


def refuse_half_applied(layout: SourceLayout) -> None:
    """Refuse a step while a run of a sync is unfinished at ``APPLY`` or ``CATALOG``.

    The store is opened read-only, and nothing is written beside it
    (``sql.connect_writing_nothing``): a root with no store is let through,
    a store is never made nor migrated, and a folder this account cannot
    write in is read. The caller holds the sync's lock shared.

    Parameters
    ----------
    layout : SourceLayout
        The sync's folders.

    Raises
    ------
    SyncStop
        In one line, if a run of kind ``run`` or ``baseline`` is unfinished
        at ``APPLY`` or ``CATALOG``, naming it, its phase and what finishes
        it (``gex sync run``, or, for a baseline, the earlier version that
        began it); or if the store cannot be read: where a command cut off
        left changes beside it that this account cannot take in, the words
        of :func:`cut_off_words`.
    """
    if not layout.store.is_file():
        return
    try:
        # The caller holds the sync's lock shared, so no gex sync command
        # writes the store while it is read: it may be read as a file that
        # does not change, and nothing is written beside it.
        with contextlib.closing(
            connect_writing_nothing(layout.store, timeout=5)
        ) as store:
            found = store.execute(
                "SELECT run_id, kind, started_at, phase, package_version FROM run"
                " WHERE ended_at IS NULL AND kind IN (?, ?) AND phase IN (?, ?)"
                " ORDER BY run_id",
                (model.KIND_RUN, model.KIND_BASELINE, *model.APPLYING_PHASES),
            ).fetchone()
    except sqlite3.Error as error:
        if cannot_be_read_without_writing(layout.store, error):
            raise SyncStop(cut_off_words(layout.store, error)) from None
        raise SyncStop(
            f"the sync's store {layout.store} cannot be read ({error}), so whether"
            " its mirror is half applied cannot be told: the files are not read"
        ) from None
    if found is None:
        return
    run_id, kind, started_at, phase, version = found
    if kind == model.KIND_RUN:
        finish = f"Finish it with {model.RUN_COMMAND} first"
    else:
        finish = (
            f"{model.adoption_left(version)}: finish it with gex sync baseline"
            " --apply of that version first"
        )
    raise SyncStop(
        f"{kind} {model.run_name(started_at, run_id)} of the sync of {layout.root}"
        f" has not ended and is at phase {phase}: its plan is half carried out,"
        f" and the mirror half applied, so its files are not read. {finish},"
        " then give this command again"
    )


@contextlib.contextmanager
def holding_the_mirrors_read(
    workspace: Workspace,
    config: RunConfig,
    *,
    holder: str,
    cannot_hold: Callable[[OSError], NoReturn],
) -> Generator[None]:
    """Hold, for a block, the lock of every sync whose mirror a step reads.

    The syncs are those of :func:`syncs_read`: the mirror under
    ``source.root`` (``source_places.reads_the_mirror``) and the folder of
    the files itself (:func:`sync_of`). Each one's state folder is made if
    absent and its lock held shared, so that no ``gex sync`` command moves
    files meanwhile; then the step is refused while a run of it is half
    applied (:func:`refuse_half_applied`). Files elsewhere are not locked.

    Parameters
    ----------
    workspace : Workspace
        The workspace of the step.
    config : RunConfig
        Its configuration, which names the source's files.
    holder : str
        The words a refused ``gex sync`` command is told the holder by.
    cannot_hold : Callable[[OSError], NoReturn]
        What ends the command where a sync's state folder or lock cannot be
        made or opened; it is handed the error, and must raise.

    Yields
    ------
    None
        Control, while the locks are held.

    Raises
    ------
    ConfigError
        If the folder of the source's files cannot be found, or
        ``source.root`` names no folder.
    LockHeldError
        If a ``gex sync`` command holds a lock alone.
    SyncStop
        If a run of a sync read is half applied, or its store cannot be read.
    """
    # The same lines are statements.syncs_of_the_files, which names these
    # syncs in a step's statement: a change here goes there too, or a
    # statement names other syncs than those locked (tests/sync/test_reading.py
    # checks that the two agree).
    by_root = (
        source_layout(workspace, config)
        if reads_the_mirror(workspace, config)
        else None
    )
    files = source_files_dir(workspace, config)
    with contextlib.ExitStack() as stack:
        for layout in syncs_read(files, by_root):
            try:
                layout.state.mkdir(parents=True, exist_ok=True)
                stack.enter_context(hold(layout.lock, shared=True, holder=holder))
            except OSError as error:
                cannot_hold(error)
            refuse_half_applied(layout)
        yield
