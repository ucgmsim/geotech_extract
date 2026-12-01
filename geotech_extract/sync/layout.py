"""Where a data source's mirror, archive and state live under one root."""

from dataclasses import dataclass
from pathlib import Path

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.workspace import Workspace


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
