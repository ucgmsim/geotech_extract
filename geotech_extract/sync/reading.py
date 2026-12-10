"""A step that reads a sync's mirror: the locks it holds, and the runs it waits for.

A step of a build that reads the source's files (``gex extract``) must not
read a mirror a sync is changing. Whose mirror a folder is, is told two ways,
side by side:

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
"""

import contextlib
import sqlite3
from collections.abc import Callable, Generator
from pathlib import Path
from typing import NoReturn

from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.source_places import reads_the_mirror, source_files_dir
from geotech_extract.sql import connect_read_only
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


def refuse_half_applied(layout: SourceLayout) -> None:
    """Refuse a step while a run of a sync is unfinished at ``APPLY`` or ``CATALOG``.

    The store is opened read-only: a root with no store is let through, and
    a store is never made nor migrated.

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
        began it); or if the store cannot be read.
    """
    if not layout.store.is_file():
        return
    try:
        with contextlib.closing(connect_read_only(layout.store, timeout=5)) as store:
            found = store.execute(
                "SELECT run_id, kind, started_at, phase, package_version FROM run"
                " WHERE ended_at IS NULL AND kind IN (?, ?) AND phase IN (?, ?)"
                " ORDER BY run_id",
                (model.KIND_RUN, model.KIND_BASELINE, *model.APPLYING_PHASES),
            ).fetchone()
    except sqlite3.Error as error:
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
