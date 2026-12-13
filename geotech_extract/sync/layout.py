"""Where a data source's mirror, archive and state live under one root, and whose they are.

The sync keeps everything in one folder, ``<root>/nzgd/``: the mirror, the
archive, staging, and ``state/`` with the store, the catalog, the lock and the
folder of each run. By default, the registry of ids of ``gex build-db`` is in
``state/`` too. :class:`SourceLayout` names each of these places. This file
also checks that those folders belong to the account that runs the sync, and
that no other account can write in them. Start at :class:`SourceLayout`.

Where it sits in a run: nearly every module of the sync, and the steps of
a build that read the mirror or the catalog, find their places through
:class:`SourceLayout` (:func:`source_layout` makes it from the
configuration). ``gex sync run`` and ``gex sync verify`` call
:func:`refuse_others` before they take the lock, and ``cli.py`` runs the
``gex sync`` commands inside :func:`made_private`. This file reads the
configuration, and calls nothing else of the sync but ``sync/errors.py``.

When you would change it: when the sync needs a new folder or file in its
folder.

Be careful: real data lives at these places, and the recipes name them.
Why the folders must be the caller's alone: rule 9 of
``docs/methods/the-syncs-safeguards.md``. The tests are in
``tests/sync/test_layout.py`` and ``tests/sync/test_ownership.py``.

The details follow. A sync writes and deletes files in the source's folder,
``<root>/<name>``. An account that could write in it, or in one of its folders,
could put a symbolic link where the sync is about to write or delete, and have
it write or delete the files of the account that runs the sync elsewhere. So
every ``gex sync`` command first refuses a source's folder that is not the
caller's own, or that its group or others can write (:func:`refuse_others`),
and makes what it makes writable and readable by the caller alone, and readable
by its group (:func:`made_private`: a umask of 027, folders 750 and files 640).

Be careful: the umask does not hold under a folder that has a default access
control list. There Linux gives new files their modes from that list. No code
here looks for one: the guides tell the person who sets the sync up to check.
"""

import os
import pwd
import stat
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.sync.errors import SyncStop
from geotech_extract.workspace import Workspace

UMASK = 0o027
"""The umask of a ``gex sync`` command: what it makes is writable by the caller
alone, and readable by no one but the caller and its group (folders 750, files
640), where no folder has a default access control list."""
_WRITABLE_BY_OTHERS = stat.S_IWGRP | stat.S_IWOTH
"""The bits of a mode that let an account other than the owner write."""


@dataclass(frozen=True)
class SourceLayout:
    """The folders and files of one data source under its own folder.

    Nothing is read or written until ``create`` is called.

    Parameters
    ----------
    root : Path
        The source's folder, ``<source.root>/<source name>``.
    """

    root: Path

    @property
    def mirror(self) -> Path:
        """The folder of mirrored files.

        Returns
        -------
        Path
            ``root / "mirror"``.
        """
        return self.root / "mirror"

    @property
    def archive(self) -> Path:
        """The folder of files that left the mirror, one folder per run.

        Returns
        -------
        Path
            ``root / "archive"``.
        """
        return self.root / "archive"

    @property
    def staging(self) -> Path:
        """The folder where files are put before they join the mirror.

        Returns
        -------
        Path
            ``root / "staging"``.
        """
        return self.root / "staging"

    @property
    def state(self) -> Path:
        """The folder of the source's state.

        Returns
        -------
        Path
            ``root / "state"``.
        """
        return self.root / "state"

    @property
    def store(self) -> Path:
        """The sync store.

        Returns
        -------
        Path
            ``state / "sync.sqlite"``.
        """
        return self.state / "sync.sqlite"

    @property
    def catalog(self) -> Path:
        """The compressed investigation catalog.

        Returns
        -------
        Path
            ``state / "investigation_catalog.csv.gz"``.
        """
        return self.state / "investigation_catalog.csv.gz"

    @property
    def id_registry(self) -> Path:
        """The registry of ids.

        Returns
        -------
        Path
            ``state / "id_registry.db"``.
        """
        return self.state / "id_registry.db"

    @property
    def lock(self) -> Path:
        """The lock of the mirror: shared to read it, exclusive to change it.

        Returns
        -------
        Path
            ``state / "lock"``.
        """
        return self.state / "lock"

    @property
    def id_registry_lock(self) -> Path:
        """The lock of the registry of ids.

        Returns
        -------
        Path
            ``state / "id_registry.lock"``.
        """
        return self.state / "id_registry.lock"

    @property
    def runs(self) -> Path:
        """The folder of the records of runs.

        Returns
        -------
        Path
            ``state / "runs"``.
        """
        return self.state / "runs"

    def run_dir(self, run_name: str) -> Path:
        """Name the folder of one run's records.

        Parameters
        ----------
        run_name : str
            The run's name.

        Returns
        -------
        Path
            ``runs / run_name``.
        """
        return self.runs / run_name

    def archive_dir(self, run_name: str) -> Path:
        """Name the folder of the files that one run took from the mirror.

        Parameters
        ----------
        run_name : str
            The run's name.

        Returns
        -------
        Path
            ``archive / run_name``.
        """
        return self.archive / run_name

    def create(self) -> None:
        """Make the mirror, archive, staging, state and runs folders.

        Folders that exist are left as they are.
        """
        for folder in (
            self.mirror,
            self.archive,
            self.staging,
            self.state,
            self.runs,
        ):
            folder.mkdir(parents=True, exist_ok=True)

    def own_folders(self) -> tuple[Path, ...]:
        """Name the folders that must be the caller's alone: see :func:`refuse_others`.

        Returns
        -------
        tuple[Path, ...]
            The source's folder, ``state/``, ``state/runs/``, ``mirror/``,
            ``archive/`` and ``staging/``.
        """
        return (
            self.root,
            self.state,
            self.runs,
            self.mirror,
            self.archive,
            self.staging,
        )


def _account(uid: int) -> str:
    """Name an account by its id.

    Parameters
    ----------
    uid : int
        The account's id.

    Returns
    -------
    str
        Its name, or its id if it has none on this machine.
    """
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def refuse_others(layout: SourceLayout) -> None:
    """Refuse a source's folder that is not the caller's own, or that others can write.

    Each of the source's folders that is there (:meth:`SourceLayout.own_folders`,
    a symbolic link followed to the folder it names) must be owned by the
    caller (the effective user) and writable neither by its group nor by
    others. Nothing is read or written but their state.

    The folder above the source's folder (the ``root`` of the configuration)
    and the path to it are not looked at: an account that can write there
    can put another folder in the place of the source's. Who can is for the
    person who sets the sync up to check (the README says how).

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.

    Raises
    ------
    SyncStop
        At the first that is not, in one line that names it, its owner and
        its mode, and the mend: ``chmod -R g-w,o-w`` by its owner.
    """
    caller = os.geteuid()
    for folder in layout.own_folders():
        try:
            state = folder.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if state.st_uid == caller and not state.st_mode & _WRITABLE_BY_OTHERS:
            continue
        owner = _account(state.st_uid)
        if state.st_uid != caller:
            wrong = f"is owned by {owner}, not by {_account(caller)}, who runs gex"
            mend = f", and the sync is run as {owner}"
        else:
            wrong = "can be written by its group or by others"
            mend = ""
        raise SyncStop(
            f"the sync's folder {folder} {wrong} (owner {owner}, mode"
            f" {stat.filemode(state.st_mode)}): the source's folders must"
            " belong to the account that runs the sync, and be writable by it"
            " alone, since an account that can write in them could have the"
            " sync write or delete files elsewhere. Nothing was done. Its owner"
            f" fixes it: chmod -R g-w,o-w {folder}{mend}"
        )


@contextmanager
def made_private() -> Generator[None]:
    """Make what a block makes the caller's alone to write: the umask :data:`UMASK`.

    The umask is the process's: it is set for the block and put back after,
    however the block ends.

    Yields
    ------
    None
        Control, under the umask.
    """
    before = os.umask(UMASK)
    try:
        yield
    finally:
        os.umask(before)


def has_root(config: RunConfig) -> bool:
    """Say whether the configuration sets ``source.root``.

    Parameters
    ----------
    config : RunConfig
        The run configuration.

    Returns
    -------
    bool
        True if ``source.root`` is a non-empty string.
    """
    root = config.source_options.get("root")
    return isinstance(root, str) and bool(root)


def source_layout(workspace: Workspace, config: RunConfig) -> SourceLayout:
    """Find the layout of the configured source.

    Parameters
    ----------
    workspace : Workspace
        The workspace; a relative ``source.root`` is taken from its root.
    config : RunConfig
        The run configuration.

    Returns
    -------
    SourceLayout
        The layout under ``<source.root>/<source name>``.

    Raises
    ------
    ConfigError
        If ``source.root`` is not set, or names no existing folder.
    """
    if not has_root(config):
        raise ConfigError(
            f"gex sync needs source.root in {workspace.config_path}; "
            "there is no default"
        )
    root = workspace.root / config.source_options["root"]
    if not root.is_dir():
        raise ConfigError(f"source.root names {root}, which is not a folder")
    return SourceLayout(root / config.source)


def configured_types(config: RunConfig) -> tuple[str, ...]:
    """Read the investigation types that the source is to supply.

    Parameters
    ----------
    config : RunConfig
        The run configuration.

    Returns
    -------
    tuple[str, ...]
        The values of ``source.types``.

    Raises
    ------
    ConfigError
        If ``source.types`` is not set to a list of strings.
    """
    types = config.source_options.get("types")
    if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
        raise ConfigError("source.types must be set to a list of strings")
    return tuple(types)
