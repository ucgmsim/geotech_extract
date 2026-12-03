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
from pathlib import Path

from geotech_extract.sql import connect_read_only
from geotech_extract.sync import model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout

_FINISH = {
    model.KIND_RUN: f"Finish it with {model.RUN_COMMAND} first",
    model.KIND_BASELINE: (
        f"It is {model.BASELINE_GONE}: finish it with that version (its --apply) first"
    ),
}
"""For each kind of run that changes the mirror, how it is finished."""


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
                "SELECT run_id, kind, started_at, phase FROM run"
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
    run_id, kind, started_at, phase = found
    raise SyncStop(
        f"{kind} {model.run_name(started_at, run_id)} of the sync of {layout.root}"
        f" has not ended and is at phase {phase}: its plan is half carried out,"
        f" and the mirror half applied, so its files are not read. {_FINISH[kind]},"
        " then give this command again"
    )
