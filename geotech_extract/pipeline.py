"""The pipeline's steps, bound to a workspace and its configuration.

Each step reads its inputs from the workspace and writes its outputs there,
at the places `Layout` names. The code that does the work is imported inside
each step: it pulls in large libraries, and the record index needs the
optional geospatial ones, so nothing here is paid for until a step runs.
"""

import contextlib
import math
import shutil
import sqlite3
from collections.abc import Collection, Generator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import parameters
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sql import connect_read_only
from geotech_extract.sync.layout import has_root, source_layout
from geotech_extract.workspace import Workspace

EXTRACT_KINDS = ("cpt-traces", "cpt-supplemental", "spt", "velocity", "dilatometer")
_MODEL_KEYS = (
    "westerhoff_2018_gwl",
    "nlm_2025_gwd",
    "nlm_2025_gw_std",
    "foster_2019_vs30",
)


class PipelineError(RuntimeError):
    """Raised when a step cannot run or does not finish its work."""


@dataclass(frozen=True)
class Layout:
    """Where the pipeline keeps its files in a workspace.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    """

    workspace: Workspace

    @property
    def record_index(self) -> Path:
        """The index of records: one row per record, with its metadata.

        Returns
        -------
        Path
            ``results/record_index.csv.gz``.
        """
        return self.workspace.results_dir / "record_index.csv.gz"

    @property
    def location_assignments(self) -> Path:
        """The location names assigned to each record so far.

        This is state, not a result: assignments are carried forward from
        one index build to the next.

        Returns
        -------
        Path
            ``location_assignments.csv.gz`` in the workspace root.
        """
        return self.workspace.root / "location_assignments.csv.gz"

    @property
    def cpt_trace_dir(self) -> Path:
        """The folder of extracted CPT traces, one file per record.

        Returns
        -------
        Path
            ``results/cpt_trace``.
        """
        return self.workspace.results_dir / "cpt_trace"

    @property
    def failed_cpt_trace_dir(self) -> Path:
        """The folder describing failed CPT extractions, one file per record.

        Returns
        -------
        Path
            ``results/failed_cpt_trace``.
        """
        return self.workspace.results_dir / "failed_cpt_trace"

    @property
    def cpt_sheets(self) -> Path:
        """The report of the sheets of the CPT records.

        Returns
        -------
        Path
            ``results/cpt_sheets.csv``: a row for each sheet read, which
            says how its trace was read or why it gave none.
        """
        return self.workspace.results_dir / "cpt_sheets.csv"

    @property
    def supplemental_dir(self) -> Path:
        """The folder of the values beside the CPT traces, and their reports.

        Returns
        -------
        Path
            ``results/supplemental_values``.
        """
        return self.workspace.results_dir / "supplemental_values"

    @property
    def supplemental_values(self) -> Path:
        """The values beside the trace of each sheet, which the database takes.

        Returns
        -------
        Path
            ``results/supplemental_values/cpt_supplemental_values.csv``: a
            row for each sheet of a CPT record that gives a value.
        """
        return self.supplemental_dir / "cpt_supplemental_values.csv"

    @property
    def supplemental_findings(self) -> Path:
        """The report of every value found beside the CPT traces.

        Returns
        -------
        Path
            ``results/supplemental_values/supplemental_findings.csv``: a row
            for each finding, with its file, sheet, cell, label and kind.
        """
        return self.supplemental_dir / "supplemental_findings.csv"

    @property
    def supplemental_record_values(self) -> Path:
        """The values chosen for each CPT record from all its files.

        Returns
        -------
        Path
            ``results/supplemental_values/supplemental_values.csv``: a row
            for each record, with the kind of each value and the count of
            distinct values its files hold.
        """
        return self.supplemental_dir / "supplemental_values.csv"

    @property
    def supplemental_unread(self) -> Path:
        """The report of cells that may hold a value and were not understood.

        Returns
        -------
        Path
            ``results/supplemental_values/supplemental_unread.csv``: the
            cells with a word of the values under no known label, counted,
            with example records.
        """
        return self.supplemental_dir / "supplemental_unread.csv"

    @property
    def spt_results_dir(self) -> Path:
        """The folder of the borehole results, one file for each report of a record.

        Returns
        -------
        Path
            ``results/spt/records``.
        """
        return self.workspace.results_dir / "spt" / "records"

    @property
    def spt_results_complete(self) -> Path:
        """The mark that the borehole stage ended, so its results are whole.

        Returns
        -------
        Path
            ``results/spt/records/complete``. The stage writes its results
            miner by miner; one that stops partway leaves the results of
            the miners that ended and not this mark.
        """
        return self.spt_results_dir / "complete"

    @property
    def spt_ags_log(self) -> Path:
        """The log of the AGS mining.

        Returns
        -------
        Path
            ``results/spt/ags_log.csv``.
        """
        return self.workspace.results_dir / "spt" / "ags_log.csv"

    @property
    def spt_ags_warnings_dir(self) -> Path:
        """The folder of AGS mining warnings.

        Returns
        -------
        Path
            ``results/spt/ags_warnings``.
        """
        return self.workspace.results_dir / "spt" / "ags_warnings"

    @property
    def spt_ags_groundwater(self) -> Path:
        """Where the report of water readings in AGS borehole files is kept.

        Returns
        -------
        Path
            ``results/spt/ags_groundwater_readings.csv``.
        """
        return self.workspace.results_dir / "spt" / "ags_groundwater_readings.csv"

    @property
    def spt_ags_increments(self) -> Path:
        """Where the report of SPTs read from their blows by increment is kept.

        Returns
        -------
        Path
            ``results/spt/ags_spt_increments.csv``.
        """
        return self.workspace.results_dir / "spt" / "ags_spt_increments.csv"

    @property
    def spt_pdf_pages(self) -> Path:
        """Where the report of the pages of the PDF borehole logs is kept.

        Returns
        -------
        Path
            ``results/spt/pdf_pages.csv``.
        """
        return self.workspace.results_dir / "spt" / "pdf_pages.csv"

    @property
    def velocity_columns(self) -> Path:
        """The report of the velocity columns found in records' spreadsheets.

        Returns
        -------
        Path
            ``results/velocity/velocity_columns.csv``.
        """
        return self.workspace.results_dir / "velocity" / "velocity_columns.csv"

    @property
    def velocity_measurements(self) -> Path:
        """The readings of the measured velocity profiles.

        Returns
        -------
        Path
            ``results/velocity/velocity_measurements.csv``.
        """
        return self.workspace.results_dir / "velocity" / "velocity_measurements.csv"

    @property
    def dilatometer_tests(self) -> Path:
        """The dilatometer tests found in the workbooks of the records.

        Returns
        -------
        Path
            ``results/dilatometer/dilatometer_tests.csv``.
        """
        return self.workspace.results_dir / "dilatometer" / "dilatometer_tests.csv"

    @property
    def dilatometer_readings(self) -> Path:
        """The readings of the dilatometer tests.

        Returns
        -------
        Path
            ``results/dilatometer/dilatometer_readings.csv``.
        """
        return self.workspace.results_dir / "dilatometer" / "dilatometer_readings.csv"

    @property
    def dilatometer_findings(self) -> Path:
        """The values found beside the dilatometer tests.

        Returns
        -------
        Path
            ``results/dilatometer/dilatometer_findings.csv``.
        """
        return self.workspace.results_dir / "dilatometer" / "dilatometer_findings.csv"

    @property
    def dilatometer_as_reported(self) -> Path:
        """What the tables of the dilatometer tests report beside each reading.

        No database is built from this file.

        Returns
        -------
        Path
            ``results/dilatometer/dilatometer_as_reported.csv``.
        """
        return (
            self.workspace.results_dir / "dilatometer" / "dilatometer_as_reported.csv"
        )

    @property
    def dilatometer_sheets(self) -> Path:
        """The report of the sheets searched for dilatometer tests.

        Returns
        -------
        Path
            ``results/dilatometer/dilatometer_sheets.csv``.
        """
        return self.workspace.results_dir / "dilatometer" / "dilatometer_sheets.csv"

    @property
    def as_extracted_db(self) -> Path:
        """The database of the new shape that holds every reading of every file.

        Returns
        -------
        Path
            ``databases/as_extracted.db``.
        """
        return self.workspace.databases_dir / "as_extracted.db"

    @property
    def site_context_db(self) -> Path:
        """The database of the place names and model values of each record.

        Returns
        -------
        Path
            ``databases/site_context.db``.
        """
        return self.workspace.databases_dir / "site_context.db"

    @property
    def combined_db(self) -> Path:
        """The curated database and the site context in one file.

        Returns
        -------
        Path
            ``databases/combined.db``.
        """
        return self.workspace.databases_dir / "combined.db"

    @property
    def combined_with_vs30_db(self) -> Path:
        """The combined file with the Vs30 estimates in it.

        Returns
        -------
        Path
            ``databases/combined_with_vs30.db``.
        """
        return self.workspace.databases_dir / "combined_with_vs30.db"

    @property
    def curated_db(self) -> Path:
        """The database of the new shape with one row for each physical test.

        Returns
        -------
        Path
            ``databases/curated.db``.
        """
        return self.workspace.databases_dir / "curated.db"

    @property
    def vs30_estimates_db(self) -> Path:
        """The file of the Vs30 estimates of the curated database's tests.

        Returns
        -------
        Path
            ``databases/vs30_estimates.db``.
        """
        return self.workspace.databases_dir / "vs30_estimates.db"

    @property
    def curation_reports_dir(self) -> Path:
        """The folder of the reports of curation.

        Returns
        -------
        Path
            ``reports/curation``.
        """
        return self.workspace.reports_dir / "curation"

    @property
    def record_summary(self) -> Path:
        """The summary of a build: one row for each record of the index.

        Returns
        -------
        Path
            ``reports/record_summary.csv``.
        """
        return self.workspace.reports_dir / "record_summary.csv"


def _path_setting(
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


def _models_table(
    workspace: Workspace, config: RunConfig, *, required: bool
) -> Mapping[str, Any]:
    """Read the table of the model rasters, ``context.models``.

    Parameters
    ----------
    workspace : Workspace
        The workspace, whose configuration file the error names.
    config : RunConfig
        Its configuration.
    required : bool
        Whether the table must be there; if not, its absence is an empty
        table.

    Returns
    -------
    Mapping[str, Any]
        The table.

    Raises
    ------
    ConfigError
        If the table is there and is not a table, or is required and absent.
    """
    models = config.context.get("models", None if required else {})
    if not isinstance(models, Mapping):
        raise ConfigError(f"context.models must be a table in {workspace.config_path}")
    return models


def _require_inputs(inputs: Mapping[str, Path]) -> None:
    """Refuse to continue if a file named in the configuration is absent.

    Parameters
    ----------
    inputs : Mapping[str, Path]
        The path each setting names, by the setting's dotted name.

    Raises
    ------
    ConfigError
        If one of the paths does not exist; the first such setting is named.
    """
    for dotted, path in inputs.items():
        if not path.exists():
            raise ConfigError(f"{dotted} names {path}, which does not exist")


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
        source_dir = _path_setting(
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
    return _path_setting(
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
        return _path_setting(
            config.source_options, "id_registry", "source.id_registry", workspace
        )
    if has_root(config):
        return source_layout(workspace, config).id_registry
    return _own_registry(workspace)


def _own_registry(workspace: Workspace) -> Path:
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


def _being_begun(registry: Path) -> bool:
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
        let through (:func:`_being_begun`); under it, such a file is not a
        registry.

    Raises
    ------
    ConfigError
        If a folder is there, or a file that is no SQLite database with the
        table ``id_registry``. Nothing there, or a database that cannot be
        read now (busy, or with a journal to roll back), is let through: the
        build reads it under the lock.
    """
    if not registry.exists() or (not under_the_lock and _being_begun(registry)):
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
    own = _own_registry(workspace)
    if own.exists() and own.resolve() != registry.resolve():
        raise PipelineError(
            f"a registry of ids is at {own}, in this workspace, but its builds now "
            f"number with the registry at {registry}: move the workspace's "
            "registry there if none is there and its ids are to go on, or out of "
            "the workspace's state/ if the one there is the one to number with"
        )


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


def _checked_registry(workspace: Workspace, config: RunConfig) -> Path:
    """Locate the registry of ids, refusing at once what no lock would mend.

    What is refused here is refused before the lock's file and folder are
    made, so that a refused command makes nothing.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration, which names the place of the registry
        (:func:`id_registry`).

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
        (:func:`_refuse_to_pass_by_the_own_registry`).
    """
    registry = id_registry(workspace, config)
    _refuse_what_is_not_a_registry(registry, config, under_the_lock=False)
    _refuse_to_pass_by_the_own_registry(workspace, registry)
    return registry


@contextlib.contextmanager
def _holding_the_registry(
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


def _require_source_files(index_path: Path, source_dir: Path) -> None:
    """Refuse to extract when the source folder holds no record of the index.

    Without this a mistaken source folder would give an extraction that
    finishes at once, with nothing extracted and nothing said.

    Parameters
    ----------
    index_path : Path
        The record index.
    source_dir : Path
        The folder of source files, one sub-folder per record, named by the
        record's ID.

    Raises
    ------
    PipelineError
        If no record of the index has a sub-folder in ``source_dir``.
    """
    from geotech_extract.files.records import read_index

    record_ids = read_index(index_path, empty_only=False)["nzgd_id"]
    folders = {entry.name for entry in source_dir.iterdir()}
    if not any(str(record_id) in folders for record_id in record_ids):
        raise PipelineError(
            f"no record of the index has a folder of source files in {source_dir}"
        )


def _empty_folder(folder: Path) -> None:
    """Remove a folder of results and everything in it, if it exists.

    A step that writes one file per record calls this first, so that its
    folder never mixes the results of two runs.

    Parameters
    ----------
    folder : Path
        The folder to remove.
    """
    if folder.exists():
        shutil.rmtree(folder)


def _require(path: Path, what: str, made_by: str) -> None:
    """Refuse to continue without an input that an earlier step makes.

    Parameters
    ----------
    path : Path
        The input.
    what : str
        What the input is, for the error message.
    made_by : str
        The command that makes it.

    Raises
    ------
    PipelineError
        If ``path`` does not exist.
    """
    if not path.exists():
        raise PipelineError(f"{what} not found at {path}; run `{made_by}` first")


def build_index(
    workspace: Workspace, config: RunConfig, *, new_location_assignments: bool = False
) -> None:
    """Build the record index from the data source's catalog of records.

    Each record gets its location names, carried forward from the
    workspace's location assignments or classified from the boundary files,
    and the model values at its coordinates.

    A record keeps the location names it was first given, so where the
    assignments come from is never decided silently: a workspace without
    assignments is refused unless ``new_location_assignments`` asks for them
    to be started, and that request is refused when assignments exist.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration. ``source.investigation_catalog`` (or
        ``source.root``, under which the sync writes the catalog; see
        :func:`source_catalog`), ``context.district_boundaries``,
        ``context.suburb_boundaries`` and the four ``context.models``
        rasters must be set.
    new_location_assignments : bool
        Start the workspace's location assignments, classifying every record
        from the boundary files.

    Raises
    ------
    ConfigError
        If a required setting is absent, or names a file that does not
        exist, or the catalog is not where ``source.root`` puts it.
    PipelineError
        If the workspace has no location assignments and none were asked
        for, if new ones were asked for and it has some, or if the index is
        not built.
    """
    layout = Layout(workspace)
    catalog = source_catalog(workspace, config)
    boundaries = [
        _path_setting(config.context, key, f"context.{key}", workspace)
        for key in ("district_boundaries", "suburb_boundaries")
    ]
    models = _models_table(workspace, config, required=True)
    rasters = {
        key: _path_setting(models, key, f"context.models.{key}", workspace)
        for key in _MODEL_KEYS
    }
    if "investigation_catalog" not in config.source_options and not catalog.exists():
        # The catalog is the one the sync writes under the root: no setting
        # names it, so the words of `_require_inputs` would mislead.
        raise ConfigError(
            f"there is no catalog of the source at {catalog}, where source.root "
            "puts it: `gex sync` writes it, or name a catalog in "
            "source.investigation_catalog"
        )
    _require_inputs(
        {
            "source.investigation_catalog": catalog,
            "context.district_boundaries": boundaries[0],
            "context.suburb_boundaries": boundaries[1],
            **{f"context.models.{key}": path for key, path in rasters.items()},
        }
    )

    assignments = layout.location_assignments
    if new_location_assignments and assignments.exists():
        raise PipelineError(
            "--new-location-assignments was given, but there are already location "
            f"assignments at {assignments}. Leave the option out to keep them, or "
            "move that file away to start afresh."
        )
    if not new_location_assignments and not assignments.exists():
        raise PipelineError(
            f"there are no location assignments at {assignments}. To keep the "
            "assignments of an earlier build, copy its file there. To classify "
            "every record afresh from the boundary files, run `gex index` again "
            "with --new-location-assignments."
        )

    import pandas as pd

    from geotech_extract.context.location import LOCATION_COLUMNS
    from geotech_extract.context.rasters import ModelRasters
    from geotech_extract.context.record_index import build_record_index

    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    if new_location_assignments:
        pd.DataFrame(columns=pd.Index(["nzgd_id", *LOCATION_COLUMNS])).to_csv(
            assignments, index=False
        )
    # The assignments exist: they were refused above if not, or just begun.
    build_record_index(
        catalog,
        layout.location_assignments,
        layout.record_index,
        boundaries[0],
        boundaries[1],
        ModelRasters(**rasters),
    )


def extract(
    workspace: Workspace,
    config: RunConfig,
    only: Collection[str] | None = None,
    workers: int | None = None,
) -> None:
    """Extract data from the source files of every record in the index.

    Each kind of extraction replaces whatever an earlier run of that kind
    left in the workspace.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.
    only : Collection[str] or None
        The kinds of extraction to run, from ``EXTRACT_KINDS``. None or
        empty runs them all. They always run in the order of
        ``EXTRACT_KINDS``.
    workers : int or None
        The number of worker processes for the steps that take one. None
        leaves each step its own default.

    Raises
    ------
    ValueError
        If ``only`` names a kind that does not exist.
    ConfigError
        If a parameter the extraction needs is missing or unknown.
    PipelineError
        If there is no record index, no record of the index has a folder of
        source files, or the supplemental values are asked for and the CPT
        traces of the workspace have not been extracted.
    """
    wanted = set(only or EXTRACT_KINDS)
    unknown = sorted(wanted - set(EXTRACT_KINDS))
    if unknown:
        raise ValueError(
            f"unknown kind of extraction {unknown[0]!r}; "
            f"expected one of {', '.join(EXTRACT_KINDS)}"
        )
    layout = Layout(workspace)
    source_dir = source_files_dir(workspace, config)
    cpt = parameters.cpt_parameters(config.parameters)
    borehole = parameters.borehole_parameters(config.parameters)
    velocity = parameters.velocity_parameters(config.parameters)
    _require(layout.record_index, "the record index", "gex index")
    _require_source_files(layout.record_index, source_dir)
    worker_option = {} if workers is None else {"workers": workers}

    if "cpt-traces" in wanted:
        from geotech_extract.cpt.run import extract_traces

        # A record gets a file in each folder only if it has something to
        # put there, so what an earlier run wrote must not stay.
        _empty_folder(layout.cpt_trace_dir)
        _empty_folder(layout.failed_cpt_trace_dir)
        extract_traces(
            layout.record_index,
            source_dir,
            layout.cpt_trace_dir,
            layout.failed_cpt_trace_dir,
            layout.cpt_sheets,
            cpt,
            **worker_option,
        )

    if "cpt-supplemental" in wanted:
        from geotech_extract.cpt.supplemental_run import extract_supplemental_values

        # The choice among the files of a record takes the files its trace
        # was read from, which the CPT stage of this run reports.
        _require(
            layout.cpt_sheets,
            "the report of the CPT sheets",
            "gex extract --only cpt-traces",
        )
        _empty_folder(layout.supplemental_dir)
        extract_supplemental_values(
            layout.record_index,
            source_dir,
            layout.cpt_sheets,
            layout.supplemental_values,
            layout.supplemental_findings,
            layout.supplemental_record_values,
            layout.supplemental_unread,
            **worker_option,
        )

    if "spt" in wanted:
        from geotech_extract.borehole.run import mine_boreholes

        _empty_folder(layout.spt_ags_warnings_dir)
        # A record gets a result only if a file of it gives a report, so
        # what an earlier run wrote must not stay.
        _empty_folder(layout.spt_results_dir)
        # The folder is there also where no file gives a report.
        layout.spt_results_dir.mkdir(parents=True)
        # The reports are written when mining ends, so those of an earlier
        # run must not outlive a run that stops before then.
        for report in (
            layout.spt_ags_log,
            layout.spt_ags_groundwater,
            layout.spt_ags_increments,
            layout.spt_pdf_pages,
        ):
            report.unlink(missing_ok=True)
        mine_boreholes(
            layout.record_index,
            source_dir,
            layout.spt_results_dir,
            layout.spt_ags_log,
            layout.spt_ags_warnings_dir,
            layout.spt_ags_groundwater,
            layout.spt_ags_increments,
            layout.spt_pdf_pages,
            borehole,
        )
        layout.spt_results_complete.write_text("the borehole stage ended\n")

    if "velocity" in wanted:
        from geotech_extract.velocity.run import extract_velocity_profiles

        # Both files are written when the search ends, so those of an
        # earlier run must not outlive a run that stops before then.
        for output in (layout.velocity_columns, layout.velocity_measurements):
            output.unlink(missing_ok=True)
        extract_velocity_profiles(
            layout.record_index,
            source_dir,
            layout.velocity_columns,
            layout.velocity_measurements,
            velocity,
            **worker_option,
        )

    if "dilatometer" in wanted:
        from geotech_extract.dilatometer import run as dilatometer

        outputs = (
            layout.dilatometer_tests,
            layout.dilatometer_readings,
            layout.dilatometer_findings,
            layout.dilatometer_as_reported,
            layout.dilatometer_sheets,
        )
        # The files are written when the search ends, so those of an
        # earlier run must not outlive a run that stops before then.
        for output in outputs:
            output.unlink(missing_ok=True)
        dilatometer.extract_dilatometer_tests(
            layout.record_index, source_dir, *outputs, **worker_option
        )


def build_databases(
    workspace: Workspace,
    config: RunConfig,
    *,
    first_build: bool = False,
    allow_mass_retirement: bool = False,
) -> None:
    """Assemble the as-extracted database and the site context from the results.

    The as-extracted database holds every reading of every file, before
    curation. It is built under a temporary name and takes its place only
    when it is complete, so a build that fails leaves it and the registry
    of ids as they were. The site context (the place names and the model
    values of the same records, from the record index) is built after it,
    in the same way and with the same build id; it is not begun if the
    first fails.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration: the name of the source, the parameters that
        the databases record as the settings of their build, under
        ``context.models`` the rasters that the record index was sampled
        from (a model whose raster is not named there is not in the site
        context), and the place of the registry of ids
        (:func:`id_registry`). The registry is held alone, by its lock
        (:func:`registry_lock`), from before its rows are read until it is
        written. What needs no lock to be refused (no registry without
        ``first_build``, one with it, a folder or a file that is not a
        registry at its place, the workspace's own registry passed by) is
        refused before the lock is made.
    first_build : bool, optional
        Whether this is the first build ever, which begins the registry of
        ids. Every later build needs the registry of the build before it
        (at the place :func:`id_registry` names), and is refused without
        it: it would give every record and reading another id. Every build,
        a first one or not, is refused while the workspace's own registry
        (``state/id_registry.db``) is there and another is in use: the ids
        of the one would be passed by for those of the other.
    allow_mass_retirement : bool, optional
        Whether the build may retire more than one in twenty of the ids
        of a kind that the last build held. It is refused otherwise: so
        many readings gone at once mean results that are not whole, or a
        change in what a reading is known by.

    Raises
    ------
    PipelineError
        If an extraction result the database needs is missing (for the
        results of the dilatometer stage, which an earlier version of the
        extraction did not write, the error names the kind to extract), or
        the borehole stage did not end (no database is begun); if the build
        cannot number its readings as the builds before it did (there is
        no registry of ids and this is not said to be the first build, a
        registry is there and it is, the workspace's own is there and
        another is in use, or the registry is behind the database); if the
        build would retire more ids than is allowed; or if the database
        that was built does not hold to its shape; or if a result is one
        that a build cannot use (written by an earlier version of the
        extraction, or of a record that the index does not hold); or if
        the lock of the registry cannot be made or opened. The databases
        and the registry that were there stay.
    ConfigError
        If ``context.models`` is not a table, or names a raster that is
        not there, or the place of the registry cannot be found or holds a
        folder or a file that is not a registry. No database is begun, and
        nothing is written.
    LockHeldError
        If another command holds the registry: its words name it. Nothing
        is written.
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.cpt_trace_dir, "the CPT traces", "gex extract")
    _require(layout.cpt_sheets, "the report of the CPT sheets", "gex extract")
    _require(layout.supplemental_values, "the CPT supplemental values", "gex extract")
    _require(
        layout.supplemental_findings,
        "the findings of the CPT supplemental values",
        "gex extract",
    )
    _require(layout.spt_results_dir, "the borehole results", "gex extract")
    _require(
        layout.spt_results_complete,
        "the mark that the borehole stage ended (without it the borehole "
        "results are not whole)",
        "gex extract",
    )
    _require(layout.spt_ags_groundwater, "the report of water readings", "gex extract")
    _require(layout.velocity_columns, "the report of velocity columns", "gex extract")
    _require(layout.velocity_measurements, "the velocity readings", "gex extract")
    # A workspace extracted before there was a dilatometer stage has every
    # result but these: it is told the one kind of extraction that is owed.
    for path, what in (
        (layout.dilatometer_tests, "the dilatometer tests"),
        (layout.dilatometer_readings, "the readings of the dilatometer tests"),
        (layout.dilatometer_findings, "the findings of the dilatometer tests"),
    ):
        _require(path, what, "gex extract --only dilatometer")

    from geotech_extract.config import canonical_json
    from geotech_extract.db import assemble, schema, shape, site_context
    from geotech_extract.db.registry import RegistryError
    from geotech_extract.fileio import sha256_file
    from geotech_extract.files.records import read_index
    from geotech_extract.inputs import InputError
    from geotech_extract.provenance import stamp

    models = _models_table(workspace, config, required=False)
    rasters = {
        model.name: _path_setting(
            models, model.raster, f"context.models.{model.raster}", workspace
        )
        for model in shape.MODELS
        if model.raster in models
    }
    _require_inputs(
        {
            f"context.models.{model.raster}": rasters[model.name]
            for model in shape.MODELS
            if model.name in rasters
        }
    )
    # Before the index's hash and the build's record are made: a refused
    # build makes nothing.
    registry = _checked_registry(workspace, config)

    made = stamp()
    info = schema.BuildInfo(
        build_id=f"{made.made_at}-{made.git_commit[:7]}",
        package_version=made.package_version,
        git_commit=made.git_commit,
        built_at=made.made_at,
        catalog=(
            f"{layout.record_index.name} sha256:{sha256_file(layout.record_index)}"
        ),
        # What the extraction was run with: curation records its own
        # settings with its run.
        settings=canonical_json(
            {
                "source": config.source,
                "parameters": {
                    stage: config.parameters[stage]
                    for stage in ("cpt", "borehole", "velocity")
                    if stage in config.parameters
                },
            }
        ),
    )
    try:
        if not _being_begun(registry):
            assemble.refuse_to_number(layout.as_extracted_db, registry, first_build)
        # The assembly reads the registry first and writes it last.
        with _holding_the_registry(workspace, config, registry, "gex build-db"):
            summary = assemble.build(
                layout.as_extracted_db,
                registry,
                assemble.Inputs(
                    record_index=layout.record_index,
                    trace_dir=layout.cpt_trace_dir,
                    cpt_sheets=layout.cpt_sheets,
                    sheet_values=layout.supplemental_values,
                    findings=layout.supplemental_findings,
                    borehole_results=layout.spt_results_dir,
                    groundwater_readings=layout.spt_ags_groundwater,
                    velocity_columns=layout.velocity_columns,
                    velocity_readings=layout.velocity_measurements,
                    dilatometer_tests=layout.dilatometer_tests,
                    dilatometer_readings=layout.dilatometer_readings,
                    dilatometer_findings=layout.dilatometer_findings,
                ),
                info,
                config.source,
                first_build=first_build,
                most_retired_share=(
                    None if allow_mass_retirement else assemble.MOST_RETIRED_SHARE
                ),
            )
    except RegistryError as error:
        raise PipelineError(
            f"{error}. For the first build ever: `gex build-db --first-build`. To "
            "make the registry again from the as-extracted database of the last "
            "build: `gex restore-registry`."
        ) from error
    except assemble.MassRetirementError as error:
        raise PipelineError(
            f"{error}: `gex build-db --allow-mass-retirement`."
        ) from error
    except assemble.BuildError as error:
        raise PipelineError(str(error)) from error
    except InputError as error:
        # What the loaders refuse: results written by an earlier version
        # or cut short, a result of a record that the index does not
        # hold, a record that the index describes in a way that is not
        # known. Any other error is a fault and keeps its traceback.
        raise PipelineError(f"the databases were not built: {error}") from error
    say(f"{layout.as_extracted_db.name}: {summary}")
    rows = site_context.build(
        layout.site_context_db,
        read_index(layout.record_index, empty_only=True),
        summary.refs,
        rasters,
        info,
    )
    say(f"{layout.site_context_db.name}: {rows}")


def curate(workspace: Workspace, config: RunConfig) -> None:
    """Make the curated database of the new shape from the as-extracted one.

    The curated database has one row for each physical test: the copies of
    a sounding are folded into one, records that hold the same test are
    merged, a flat trace is left out, and what was merged or left out is
    recorded with the reason. The as-extracted database is not changed.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration; ``parameters.curation`` holds the settings of
        curation.

    Raises
    ------
    PipelineError
        If the as-extracted database is missing.
    ConfigError
        If the settings of curation are missing.
    """
    layout = Layout(workspace)
    settings = parameters.curation_parameters(config.parameters)
    _require(
        layout.as_extracted_db,
        "the as-extracted database",
        "gex build-db",
    )

    import geotech_extract
    from geotech_extract.curate import run
    from geotech_extract.provenance import code_commit

    try:
        # Curation records when it ran itself: only the code is handed on.
        run.curate(
            layout.as_extracted_db,
            layout.curated_db,
            layout.curation_reports_dir,
            settings,
            geotech_extract.__version__,
            code_commit(),
        )
    except run.CurationError as error:
        raise PipelineError(str(error)) from error


def vs30(workspace: Workspace, config: RunConfig) -> None:
    """Estimate the Vs30 of the curated database's soundings and boreholes.

    Every sounding and every borehole with an SPT test is estimated by each
    combination of a correlation and a method of Vs30, and the estimates go
    to a file of their own, ``databases/vs30_estimates.db``, which takes the
    place of an older one only when it is whole. The model's depth of the
    water at each record is read from the site context; without it, a line
    says so and no record has one. The curated database and the site context
    are only read.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration; ``parameters.vs30`` holds the settings of the
        estimates, which the file records.

    Raises
    ------
    PipelineError
        If the curated database is missing, or the estimates cannot be made
        (``vs30.store.Vs30Error``): a database that is not of this package
        and this version, a site context of another build, or a test that
        cannot be estimated. The file that was there stays.
    ConfigError
        If the settings of the estimates are missing or wrong.
    """
    layout = Layout(workspace)
    settings = parameters.vs30_parameters(config.parameters)
    _require(layout.curated_db, "the curated database", "gex curate")

    from geotech_extract.config import canonical_json
    from geotech_extract.provenance import stamp
    from geotech_extract.vs30 import run, store

    site_context = layout.site_context_db if layout.site_context_db.exists() else None
    if site_context is None:
        say(
            f"no site context at {layout.site_context_db}: no record has a modelled "
            "depth of the water"
        )
    made = stamp()
    run_info = store.RunInfo(
        made_at=made.made_at,
        package_version=made.package_version,
        git_commit=made.git_commit,
        settings=canonical_json(_no_limit_as_none(config.parameters["vs30"])),
    )
    try:
        rows = run.run(
            layout.curated_db,
            site_context,
            layout.vs30_estimates_db,
            settings,
            run_info=run_info,
        )
    except store.Vs30Error as error:
        raise PipelineError(str(error)) from error
    connection = connect_read_only(layout.vs30_estimates_db)
    try:
        ((estimated,),) = connection.execute(
            "SELECT count(*) FROM vs30_estimate WHERE outcome = 'estimated'"
        ).fetchall()
    finally:
        connection.close()
    say(
        f"{layout.vs30_estimates_db.name}: {rows['vs30_input']} tests; "
        f"{rows['vs30_estimate']} rows of vs30_estimate, one for each correlation "
        f"and Vs30 method of each test, {estimated} of them with an estimate"
    )


def _no_limit_as_none(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Give the settings of the Vs30 step as they are recorded.

    JSON has no infinity: a limit on a profile set to ``inf`` (no limit) is
    recorded as null, as the columns of ``vs30_run`` record it.

    Parameters
    ----------
    settings : Mapping[str, Any]
        The ``[parameters.vs30]`` table.

    Returns
    -------
    dict[str, Any]
        The table, each value of ``inf`` made None.
    """
    return {
        key: None if isinstance(value, float) and math.isinf(value) else value
        for key, value in settings.items()
    }


def combine(
    workspace: Workspace,
    config: RunConfig,
    *,
    output: Path | None = None,
    with_vs30: bool = False,
) -> None:
    """Put the curated database and the site context into one file.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration; unused, and taken so that every step has the
        same signature.
    output : Path or None, optional
        Where the combined file goes; ``databases/combined.db`` of the
        workspace if not given, or ``databases/combined_with_vs30.db``
        with the Vs30 estimates. A combined file is made new: one that is
        there is not written over.
    with_vs30 : bool, optional
        Put the Vs30 estimates (``databases/vs30_estimates.db``, made by
        ``gex vs30``) in the file too. They are not part of the published
        database, so such a file never goes out under the name of the
        combined file, ``combined.db``, wherever it is; and a file without
        them never under the name ``combined_with_vs30.db``.

    Raises
    ------
    PipelineError
        If the estimates are asked for and ``output`` is named
        ``combined.db``, or they are not and it is named
        ``combined_with_vs30.db``; if the curated database, the site
        context or the estimates asked for are missing; if they are not of
        one build, or the estimates were made from another curation of the
        build than the curated database as it is (``gex vs30`` makes them
        again); or if a combined file is already there. Nothing is written.
    """
    layout = Layout(workspace)
    if with_vs30 and output is not None and output.name == layout.combined_db.name:
        raise PipelineError(
            f"{output} is named as the combined file without the Vs30 estimates, "
            f"{layout.combined_db.name}; a file with them must not go out under "
            "that name: give another with --output, or leave it out for "
            f"{layout.combined_with_vs30_db.name}"
        )
    if (
        not with_vs30
        and output is not None
        and output.name == layout.combined_with_vs30_db.name
    ):
        raise PipelineError(
            f"{output} is named as the combined file with the Vs30 estimates, "
            f"{layout.combined_with_vs30_db.name}; a file without them must not go "
            "out under that name: give another with --output, or leave it out for "
            f"{layout.combined_db.name}"
        )
    _require(layout.curated_db, "the curated database", "gex curate")
    _require(layout.site_context_db, "the site context", "gex build-db")
    if with_vs30:
        _require(layout.vs30_estimates_db, "the Vs30 estimates", "gex vs30")

    from geotech_extract.curate import combine as combining

    if output is not None:
        target = output
    elif with_vs30:
        target = layout.combined_with_vs30_db
    else:
        target = layout.combined_db
    try:
        rows = combining.combine(
            layout.curated_db,
            [layout.site_context_db],
            target,
            vs30_estimates=layout.vs30_estimates_db if with_vs30 else None,
        )
    except combining.CombineError as error:
        raise PipelineError(str(error)) from error
    say(f"{target.name}: {sum(rows.values())} rows")


def restore_registry(workspace: Workspace, config: RunConfig) -> None:
    """Make the registry of ids again from the as-extracted database.

    Every build needs the registry of the build before it. The
    as-extracted database holds a copy of it, from which a registry that
    was lost, or the registry of a database brought from elsewhere, is
    made again.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration, which names the place of the registry
        (:func:`id_registry`). The registry is held alone, by its lock
        (:func:`registry_lock`), from before its rows are looked for until
        it is written; what is at its place is looked at before the lock
        too (a folder, or a file that is not a registry, is refused). One
        line names the registry made, by its full path.

    Raises
    ------
    PipelineError
        If there is no as-extracted database, or a registry is already
        there: a registry is never written over; if the workspace's own
        registry (``state/id_registry.db``) is there and another is in use,
        as :func:`build_databases` refuses it, before the lock; or if the
        lock of the registry cannot be made or opened.
    ConfigError
        If the place of the registry cannot be found, or holds a folder or
        a file that is not a registry. Nothing is written.
    LockHeldError
        If another command holds the registry: its words name it. Nothing
        is written.
    """
    layout = Layout(workspace)
    _require(layout.as_extracted_db, "the as-extracted database", "gex build-db")
    registry = _checked_registry(workspace, config)

    from geotech_extract.db.registry import Registry

    with _holding_the_registry(workspace, config, registry, "gex restore-registry"):
        if registry.exists():
            raise PipelineError(
                f"a registry of ids is already at {registry}; a registry is "
                "never written over. Move it away first if the one of the "
                "as-extracted database is to take its place"
            )
        registry.parent.mkdir(parents=True, exist_ok=True)
        Registry.restore(registry, layout.as_extracted_db)
    say(f"{registry.resolve()}: made again from {layout.as_extracted_db.name}")


def summarise(workspace: Workspace, config: RunConfig) -> None:
    """Write the summary of the build: one row for each record of the index.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration; unused, and taken so that every step has the
        same signature.

    Raises
    ------
    PipelineError
        If the record index, the curated database or the site context is
        missing, or the databases are not what the summary is made of
        (another role, another build, another version of the shape). No
        summary is written.
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.curated_db, "the curated database", "gex curate")
    _require(layout.site_context_db, "the site context", "gex build-db")

    from geotech_extract import summary

    try:
        rows = summary.write_summary(
            layout.curated_db,
            layout.site_context_db,
            layout.record_index,
            layout.record_summary,
        )
    except summary.SummaryError as error:
        raise PipelineError(str(error)) from error
    say(f"{layout.record_summary.name}: {rows} records")
