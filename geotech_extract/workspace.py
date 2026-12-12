"""A workspace: the folder of one configuration, its results and databases, and its lock.

A workspace holds ``config.toml`` and the folders that ``gex init`` makes:
``files``, ``results``, ``databases``, ``reports`` and ``logs``. Each
property of :class:`Workspace` names one of them; ``pipeline.Layout`` names
the files inside them. Nothing is read or written until a method is called.

Where it sits in a run: every command of ``gex`` but ``gex compare`` makes
a :class:`Workspace` of the folder it is given (:mod:`geotech_extract.cli`).
``gex init`` calls :meth:`Workspace.create`, and every step of a build
holds :meth:`Workspace.lock` while it runs (``cli._run_step``).

Be careful: three locks keep commands apart, and this module holds only the
first. The workspace's ``.lock`` lets one step of a build run in a workspace
at a time. The sync's lock, ``state/lock`` in the folder of the source
(``sync.layout.SourceLayout.lock``), is held shared by ``gex index`` and
``gex extract`` while they read the mirror or its catalog, and alone by
``gex sync run`` and ``gex sync verify``. The lock of the registry of ids,
the file beside the registry with the suffix ``.lock``
(``registry_place.registry_lock``), is held alone by ``gex build-db`` and
``gex restore-registry``. ``tests/test_workspace.py`` tests the workspace's
lock.
"""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import filelock


class WorkspaceLockedError(RuntimeError):
    """Raised when another run already holds a workspace's lock."""


@dataclass(frozen=True)
class Workspace:
    """A directory holding one project's configuration, state and outputs.

    Nothing is read or written until a method is called.

    Parameters
    ----------
    root : Path
        The workspace directory.
    """

    root: Path

    @property
    def config_path(self) -> Path:
        """The run configuration file.

        Returns
        -------
        Path
            ``root / "config.toml"``.
        """
        return self.root / "config.toml"

    @property
    def files_dir(self) -> Path:
        """The workspace's own folder of source files, one folder for each record.

        It is read only where the configuration sets neither
        ``source.files_dir`` nor ``source.root``
        (``source_places.source_files_dir``). With ``source.root`` set, the
        files are read from the sync's mirror, and the folder that
        ``gex init`` makes here stays empty.

        Returns
        -------
        Path
            ``root / "files"``.
        """
        return self.root / "files"

    @property
    def results_dir(self) -> Path:
        """The folder of the results of ``gex index`` and ``gex extract``.

        It holds the record index, the results of each stage and their
        statements. ``gex build-db`` builds the databases from them, so they
        are kept: they are not a cache.

        Returns
        -------
        Path
            ``root / "results"``.
        """
        return self.root / "results"

    @property
    def databases_dir(self) -> Path:
        """The directory of built databases.

        Returns
        -------
        Path
            ``root / "databases"``.
        """
        return self.root / "databases"

    @property
    def reports_dir(self) -> Path:
        """The folder of the reports of curation and of the summary.

        ``gex curate`` writes its reports into ``reports/curation``, and
        ``gex summary`` writes ``reports/record_summary.csv``.

        Returns
        -------
        Path
            ``root / "reports"``.
        """
        return self.root / "reports"

    @property
    def logs_dir(self) -> Path:
        """The directory of log files.

        Returns
        -------
        Path
            ``root / "logs"``.
        """
        return self.root / "logs"

    @property
    def lock_path(self) -> Path:
        """The file used as the exclusive run lock.

        Returns
        -------
        Path
            ``root / ".lock"``.
        """
        return self.root / ".lock"

    def create(self) -> None:
        """Create the workspace directory and its sub-directories.

        Directories that already exist, and everything in them, are left as
        they are. A new workspace can be read by its owner and its group only
        (mode 750, or tighter under the caller's umask), because its results
        hold personal data. A workspace that exists keeps its mode.
        """
        # The root is made first, so that it is closed to other accounts.
        self.root.mkdir(mode=0o750, parents=True, exist_ok=True)
        for directory in (
            self.files_dir,
            self.results_dir,
            self.databases_dir,
            self.reports_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def lock(self) -> Generator[None, None, None]:
        """Hold the workspace's exclusive run lock for the duration of a block.

        The lock is taken without waiting.

        Yields
        ------
        None
            Control, while the lock is held.

        Raises
        ------
        WorkspaceLockedError
            If another run already holds the lock.
        """
        lock = filelock.FileLock(self.lock_path, timeout=0)
        try:
            lock.acquire()
        except filelock.Timeout as error:
            raise WorkspaceLockedError(
                f"workspace {self.root} is in use by another run"
            ) from error
        try:
            yield
        finally:
            lock.release()
