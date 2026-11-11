"""The directory layout of a workspace and its exclusive run lock."""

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
    def state_path(self) -> Path:
        """The sync state store.

        Returns
        -------
        Path
            ``root / "state.sqlite"``.
        """
        return self.root / "state.sqlite"

    @property
    def files_dir(self) -> Path:
        """The directory of downloaded source files.

        Returns
        -------
        Path
            ``root / "files"``.
        """
        return self.root / "files"

    @property
    def results_dir(self) -> Path:
        """The directory of cached extraction results.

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
        """The directory of run reports.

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
        they are.
        """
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
