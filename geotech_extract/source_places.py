"""Where a workspace's source is: its files, its catalog, and the registry of ids.

Each is named by the workspace's configuration (its table ``[source]``), or
put under ``source.root`` where the sync keeps the source, or else kept by
the workspace itself. Nothing is read here but whether a folder is there.

``gex index`` finds the catalog with it, ``gex extract`` the source files,
and ``gex build-db`` and ``gex restore-registry`` the registry of ids
(through ``registry_place``). The places under the root come from
``sync.layout``. Be careful: the place of the registry of ids decides which
ids a build gives (AGENTS.md, rule 3; docs/tasks/a-workspace-of-your-own.md).
``tests/test_pipeline.py`` pins the places.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.sync.layout import has_root, source_layout
from geotech_extract.workspace import Workspace


def path_setting(
    table: Mapping[str, Any], key: str, dotted: str, workspace: Workspace
) -> Path:
    """Read a required path from the configuration.

    Parameters
    ----------
    table : Mapping[str, Any]
        The configuration table that should hold the path.
    key : str
        The path's key in ``table``.
    dotted : str
        The dotted name of the setting, used in the error message.
    workspace : Workspace
        The workspace; a relative path is taken from its root.

    Returns
    -------
    Path
        The path.

    Raises
    ------
    ConfigError
        If the key is absent or its value is not a non-empty string.
    """
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{dotted} must be set to a path in {workspace.config_path}")
    return workspace.root / value


def source_files_dir(workspace: Workspace, config: RunConfig) -> Path:
    """Locate the source files, one sub-folder per record.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.

    Returns
    -------
    Path
        ``source.files_dir`` from the configuration if it is set; otherwise
        the source's mirror, ``<source.root>/<source name>/mirror``, if
        ``source.root`` is set; otherwise the workspace's own ``files``
        folder.

    Raises
    ------
    ConfigError
        If ``source.files_dir`` is set to something other than a non-empty
        string, ``source.root`` is set and names no folder, or the folder
        of the files does not exist.
    """
    if "files_dir" in config.source_options:
        source_dir = path_setting(
            config.source_options, "files_dir", "source.files_dir", workspace
        )
        if not source_dir.is_dir():
            raise ConfigError(
                f"source.files_dir names {source_dir}, which is not a folder"
            )
        return source_dir
    if has_root(config):
        mirror = source_layout(workspace, config).mirror
        if not mirror.is_dir():
            raise ConfigError(
                f"there is no mirror of the source at {mirror}, where source.root "
                "puts it: `gex sync` makes it, or name the folder of the files in "
                "source.files_dir"
            )
        return mirror
    if not workspace.files_dir.is_dir():
        raise ConfigError(
            f"the workspace has no folder of source files at "
            f"{workspace.files_dir}; create it or set source.files_dir"
        )
    return workspace.files_dir


def source_catalog(workspace: Workspace, config: RunConfig) -> Path:
    """Locate the data source's catalog of records, which the index is built from.

    Nothing is read: the catalog need not exist.

    Parameters
    ----------
    workspace : Workspace
        The workspace; a relative path is taken from its root.
    config : RunConfig
        Its configuration.

    Returns
    -------
    Path
        ``source.investigation_catalog`` if it is set; otherwise the catalog
        that the sync writes, ``<source.root>/<source name>/state/
        investigation_catalog.csv.gz``, if ``source.root`` is set.

    Raises
    ------
    ConfigError
        If neither is set, ``source.investigation_catalog`` is set to
        something other than a non-empty string, or ``source.root`` is used
        and names no folder.
    """
    if "investigation_catalog" not in config.source_options and has_root(config):
        return source_layout(workspace, config).catalog
    return path_setting(
        config.source_options,
        "investigation_catalog",
        "source.investigation_catalog",
        workspace,
    )


def id_registry(workspace: Workspace, config: RunConfig) -> Path:
    """Locate the registry of the ids given to records and readings.

    Nothing is read: the registry need not exist.

    Parameters
    ----------
    workspace : Workspace
        The workspace; a relative path is taken from its root.
    config : RunConfig
        Its configuration.

    Returns
    -------
    Path
        ``source.id_registry`` if it is set; otherwise the source's own,
        ``<source.root>/<source name>/state/id_registry.db``, shared by
        every build of the source, if ``source.root`` is set; otherwise the
        workspace's own, ``state/id_registry.db``.

    Raises
    ------
    ConfigError
        If ``source.id_registry`` is set to something other than a
        non-empty string, or ``source.root`` is used and names no folder.
    """
    if "id_registry" in config.source_options:
        return path_setting(
            config.source_options, "id_registry", "source.id_registry", workspace
        )
    if has_root(config):
        return source_layout(workspace, config).id_registry
    return own_registry(workspace)


def own_registry(workspace: Workspace) -> Path:
    """Name the workspace's own registry of ids, which it keeps without a root.

    Parameters
    ----------
    workspace : Workspace
        The workspace.

    Returns
    -------
    Path
        ``state/id_registry.db`` of the workspace.
    """
    return workspace.root / "state" / "id_registry.db"


def reads_the_mirror(workspace: Workspace, config: RunConfig) -> bool:
    """Tell whether the source files of a workspace are the mirror under the root.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.

    Returns
    -------
    bool
        True if ``source.root`` is set and the folder that
        :func:`source_files_dir` names is the source's mirror, the two
        paths compared once resolved (so ``source.files_dir`` naming the
        mirror by another path counts); False if ``source.root`` is not set.

    Raises
    ------
    ConfigError
        If ``source.root`` is set and the folder of the files cannot be
        found, or ``source.root`` names no folder.
    """
    if not has_root(config):
        return False
    files = source_files_dir(workspace, config)
    return files.resolve() == source_layout(workspace, config).mirror.resolve()
