"""The registry of ids at its place: what may be there, and its lock.

A build numbers its records and readings with the registry of the build
before it, wherever the configuration puts it
(:func:`~geotech_extract.source_places.id_registry`), and any registry may be
reached by the builds of other workspaces. So what is at its place is looked
at before its lock is made and again under the lock, and the registry is held
alone, by one rule, while it is read and written.

Where it sits in a run: ``gex build-db`` (``pipeline.build_databases``) and
``gex restore-registry`` (``pipeline.restore_registry``) call
:func:`checked_registry` before any work and then hold the registry with
:func:`holding_the_registry`. It finds the place with ``source_places`` and
holds the lock with ``locks.hold``.

When you would change it: when a guide that a refusal names
(``A_WORKSPACE_OF_YOUR_OWN``, ``RUN_A_SYNC_AND_A_BUILD``) moves, or a
refusal must say more of what to do.

Be careful: these refusals protect the registry of ids, which gives the ids
that researchers cite (AGENTS.md, rule 3). A command that
:func:`checked_registry` refuses makes nothing, not even the lock.
``tests/test_pipeline.py`` pins each refusal, and that a registry has one
lock however its path is written.
"""

import contextlib
import os
import sqlite3
from collections.abc import Generator
from pathlib import Path

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.errors import PipelineError
from geotech_extract.locks import hold
from geotech_extract.source_places import id_registry, own_registry
from geotech_extract.sql import connect_read_only
from geotech_extract.sync.layout import has_root
from geotech_extract.workspace import Workspace


def registry_lock(registry: Path) -> Path:
    """Name the lock of a registry of ids: the file beside it, of its name with ``.lock``.

    The registry is resolved first, so every spelling of one registry names
    one lock. For the source's registry under ``source.root`` this is the
    sync layout's ``id_registry_lock``.

    Parameters
    ----------
    registry : Path
        The registry; it need not exist.

    Returns
    -------
    Path
        The resolved registry with the suffix ``.lock`` in place of its own.
    """
    return registry.resolve().with_suffix(".lock")


def _named_by(config: RunConfig) -> str:
    """Say what puts the registry of ids where it is, for the words of a refusal.

    Parameters
    ----------
    config : RunConfig
        The configuration.

    Returns
    -------
    str
        Words that the registry's path follows.
    """
    if "id_registry" in config.source_options:
        return "source.id_registry names"
    if has_root(config):
        return "source.root puts the registry of ids at"
    return "the workspace keeps its registry of ids at"


def being_begun(registry: Path) -> bool:
    """Tell whether a registry's file is empty, as in the first instant of its making.

    Parameters
    ----------
    registry : Path
        The place of the registry.

    Returns
    -------
    bool
        True if a file of 0 bytes is there. Before the lock such a file is
        not judged: it may be a registry that another command, holding the
        lock, is beginning.
    """
    try:
        return registry.is_file() and registry.stat().st_size == 0
    except OSError:
        return False


def _refuse_what_is_not_a_registry(
    registry: Path, config: RunConfig, *, under_the_lock: bool
) -> None:
    """Refuse a place of the registry that holds something else than a registry.

    Only the kind of what is there is looked at: a file there is opened
    read-only and without waiting, its rows are not read, and nothing is
    written. Before the lock this refuses what no lock would mend, so that
    no lock is made beside it.

    Parameters
    ----------
    registry : Path
        The place of the registry.
    config : RunConfig
        The configuration that names it, for the words.
    under_the_lock : bool
        Whether the registry's lock is held. Before it, a file of 0 bytes is
        let through (:func:`being_begun`); under it, such a file is not a
        registry.

    Raises
    ------
    ConfigError
        If a folder is there, or a file that is no SQLite database with the
        table ``id_registry``. Nothing there, or a database that cannot be
        read now (busy, or with a journal to roll back), is let through: the
        build reads it under the lock.
    """
    if not registry.exists() or (not under_the_lock and being_begun(registry)):
        return
    words = f"{_named_by(config)} {registry}, which is"
    if registry.is_dir():
        raise ConfigError(f"{words} a folder, not a registry of ids")
    found = None
    if registry.is_file():
        try:
            with contextlib.closing(
                connect_read_only(registry, timeout=0)
            ) as connection:
                found = connection.execute(
                    "SELECT 1 FROM sqlite_master"
                    " WHERE type = 'table' AND name = 'id_registry'"
                ).fetchone()
        except sqlite3.OperationalError:
            return
        except sqlite3.DatabaseError:
            found = None
    if found is None:
        raise ConfigError(f"{words} not a registry of ids")


def _refuse_to_pass_by_the_own_registry(workspace: Workspace, registry: Path) -> None:
    """Refuse a build that would number with a registry beside the workspace's own.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    registry : Path
        The registry the build numbers with.

    Raises
    ------
    PipelineError
        If the workspace's own registry is there and is not ``registry``,
        whether or not a registry is at ``registry``: the ids of the one
        would be passed by for those of the other.
    """
    own = own_registry(workspace)
    if own.exists() and own.resolve() != registry.resolve():
        raise PipelineError(
            f"a registry of ids is at {own}, in this workspace, but its builds now "
            f"number with the registry at {registry}: move the workspace's "
            "registry there if none is there and its ids are to go on, or out of "
            "the workspace's state/ if the one there is the one to number with"
        )


A_WORKSPACE_OF_YOUR_OWN = "docs/tasks/a-workspace-of-your-own.md"
"""The recipe for a build on data this account may read and not write: in a
workspace of its own, with a copy of the registry of ids."""

BUILD_COMMAND = "gex build-db"
"""The command that builds the databases and numbers with the registry."""

RESTORE_COMMAND = "gex restore-registry"
"""The command that makes a registry again from a build's database."""

RUN_A_SYNC_AND_A_BUILD = "docs/tasks/run-a-sync-and-a-build.md"
"""The recipe of the account that runs the sync and the shared builds: its
entry ``Permission denied`` under ``<root>/nzgd/state`` is for an account
that should own the folders and cannot write them."""


def _is_shared(workspace: Workspace, config: RunConfig, registry: Path) -> bool:
    """Tell whether the registry of ids is the shared one, not the workspace's own.

    The shared registry is the one under ``source.root``, or one that
    ``source.id_registry`` names outside this workspace: other workspaces
    number with it too.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.
    registry : Path
        The place of the registry.

    Returns
    -------
    bool
        True for the shared registry.
    """
    if "id_registry" in config.source_options:
        return not registry.resolve().is_relative_to(workspace.root.resolve())
    return has_root(config)


def _what_this_account_cannot_write(registry: Path) -> str | None:
    """Find the first of a registry, its folder, its lock and its notes that this account cannot write.

    Parameters
    ----------
    registry : Path
        The place of the registry.

    Returns
    -------
    str or None
        Words that say which, and name it, to follow the registry's path in a
        refusal; None if this account can write every one of them that is
        there.
    """
    lock = registry_lock(registry)
    notes = lock.with_name(f"{lock.name}.holders")
    folder = registry.resolve().parent
    for path, which in (
        (registry, "which this account cannot write"),
        (folder, f"and this account cannot write its folder, {folder}"),
        (lock, f"and this account cannot write its lock, {lock}"),
        (
            notes,
            f"and this account cannot write the folder of its lock's notes, {notes}",
        ),
    ):
        if path.exists() and not os.access(path, os.W_OK):
            return which
    return None


def _refuse_what_this_account_cannot_write(
    workspace: Workspace, config: RunConfig, registry: Path, command: str
) -> None:
    """Refuse a registry of ids that this account cannot write, before any work.

    A build reads the registry first and writes it last, under its lock, so
    a registry that cannot be written would end a build of many minutes in a
    traceback. A researcher whose ``root`` is the data folder of another
    account may read the registry there and not write it. Only what is there
    is looked at: the registry, its folder, its lock and the folder of the
    lock's notes. A folder that is not there yet is made with the lock, and
    a missing registry is refused by the build in its own words.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration, which names the registry.
    registry : Path
        The place of the registry.
    command : str
        The command that writes it, ``gex build-db`` or ``gex
        restore-registry`` (:data:`BUILD_COMMAND`, :data:`RESTORE_COMMAND`),
        for the words.

    Raises
    ------
    PipelineError
        If this account cannot write one of these. The words name it, and
        the way out. For the shared registry (:func:`_is_shared`): a build
        in a workspace of one's own numbers with a copy
        (:data:`A_WORKSPACE_OF_YOUR_OWN`), which ``gex restore-registry``
        does not make; and the account that runs the shared builds must own
        the registry (:data:`RUN_A_SYNC_AND_A_BUILD`). For a workspace's own
        registry: the command is run as the account that owns it.
    """
    which = _what_this_account_cannot_write(registry)
    if which is None:
        return
    words = (
        f"{_named_by(config)} {registry}, {which}. {command} writes the registry"
        " and its lock"
    )
    if not _is_shared(workspace, config, registry):
        raise PipelineError(f"{words}: run it as the account that owns them")
    if command == BUILD_COMMAND:
        words += (
            ". To build in a workspace of your own on the shared data, number"
            " with a copy of the registry: name a file of your workspace with"
            " id_registry in config.toml, and copy the registry there, as"
            f" {A_WORKSPACE_OF_YOUR_OWN} says"
        )
    raise PipelineError(
        f"{words}. If this account runs the shared builds, it must own the"
        " registry: see the entry Permission denied under <root>/nzgd/state in"
        f" {RUN_A_SYNC_AND_A_BUILD}"
    )


def checked_registry(workspace: Workspace, config: RunConfig, command: str) -> Path:
    """Locate the registry of ids, refusing at once what no lock would mend.

    What is refused here is refused before the lock's file and folder are
    made, so that a refused command makes nothing; and before any work, so
    that a registry this account cannot write
    (:func:`_refuse_what_this_account_cannot_write`) does not end a build of
    many minutes.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration, which names the place of the registry
        (:func:`id_registry`).
    command : str
        The command that will write the registry, :data:`BUILD_COMMAND` or
        :data:`RESTORE_COMMAND`, for the words of a refusal.

    Returns
    -------
    Path
        The place of the registry; it need not exist.

    Raises
    ------
    ConfigError
        If the place cannot be found, or holds a folder or a file that is
        not a registry (:func:`_refuse_what_is_not_a_registry`, before the
        lock).
    PipelineError
        If the workspace's own registry is there and another is in use
        (:func:`_refuse_to_pass_by_the_own_registry`); or if this account
        cannot write the registry, its folder or its lock
        (:func:`_refuse_what_this_account_cannot_write`).
    """
    registry = id_registry(workspace, config)
    _refuse_what_is_not_a_registry(registry, config, under_the_lock=False)
    _refuse_to_pass_by_the_own_registry(workspace, registry)
    _refuse_what_this_account_cannot_write(workspace, config, registry, command)
    return registry


@contextlib.contextmanager
def holding_the_registry(
    workspace: Workspace, config: RunConfig, registry: Path, command: str
) -> Generator[None]:
    """Hold a registry of ids alone for a block, and look at its place again.

    Any registry may be reached by the builds of other workspaces (the
    source's under ``source.root``, one named in ``source.id_registry``,
    a workspace's own named by another), so every one is held, by one rule:
    its lock is :func:`registry_lock`, whose folder is made if absent. Once
    the lock is held, what is at the registry's place is looked at again
    (:func:`_refuse_what_is_not_a_registry`, under the lock): another
    command may have put something there before the lock was had.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration, which names the registry, for the words.
    registry : Path
        The registry the block reads and writes.
    command : str
        The command, which a refused one is told with the workspace.

    Yields
    ------
    None
        Control, while the lock is held.

    Raises
    ------
    LockHeldError
        If another holds the registry's lock; its words name the holder.
    PipelineError
        If the lock's folder or the lock cannot be made or opened.
    ConfigError
        If, under the lock, a folder or a file that is not a registry is at
        its place.
    """
    lock = registry_lock(registry)
    with contextlib.ExitStack() as stack:
        try:
            lock.parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(
                hold(lock, shared=False, holder=f"{command} {workspace.root}")
            )
        except OSError as error:
            raise PipelineError(
                f"the lock of the registry of ids, {lock}, cannot be held: {error}"
            ) from error
        _refuse_what_is_not_a_registry(registry, config, under_the_lock=True)
        yield
