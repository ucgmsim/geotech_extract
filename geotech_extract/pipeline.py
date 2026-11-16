"""The pipeline's steps, bound to a workspace and its configuration.

Each step reads its inputs from the workspace and writes its outputs there,
at the places `Layout` names. The code that does the work is imported inside
each step: it pulls in large libraries, and the record index needs the
optional geospatial ones, so nothing here is paid for until a step runs.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import parameters
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.fileio import atomic_path
from geotech_extract.workspace import Workspace

EXTRACT_KINDS = ("cpt-traces", "cpt-supplemental", "spt")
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
    def supplemental_candidates(self) -> Path:
        """Every candidate CPT supplemental value found in the source files.

        Returns
        -------
        Path
            ``results/supplemental_values/all_potential_cpt_supplemental_values.csv``.
        """
        return (
            self.workspace.results_dir
            / "supplemental_values"
            / "all_potential_cpt_supplemental_values.csv"
        )

    @property
    def supplemental_values(self) -> Path:
        """The supplemental values chosen for each CPT.

        Returns
        -------
        Path
            ``results/supplemental_values/cpt_supplemental_values.csv``.
        """
        return (
            self.workspace.results_dir
            / "supplemental_values"
            / "cpt_supplemental_values.csv"
        )

    @property
    def spt_ags_db(self) -> Path:
        """The database of borehole data mined from AGS files.

        Returns
        -------
        Path
            ``results/spt/ags.db``.
        """
        return self.workspace.results_dir / "spt" / "ags.db"

    @property
    def spt_pdf_db(self) -> Path:
        """The database of borehole data mined from PDF files.

        Returns
        -------
        Path
            ``results/spt/pdf.db``.
        """
        return self.workspace.results_dir / "spt" / "pdf.db"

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
    def main_db(self) -> Path:
        """The database assembled from the extraction results.

        Returns
        -------
        Path
            ``databases/main.db``.
        """
        return self.workspace.databases_dir / "main.db"

    @property
    def deduped_db(self) -> Path:
        """The deduplicated copy of the main database.

        Returns
        -------
        Path
            ``databases/main_deduped.db``.
        """
        return self.workspace.databases_dir / "main_deduped.db"

    @property
    def metadata_summary(self) -> Path:
        """The one-row-per-record summary of the deduplicated database.

        Returns
        -------
        Path
            ``reports/metadata_summary.csv``.
        """
        return self.workspace.reports_dir / "metadata_summary.csv"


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
        ``source.files_dir`` from the configuration if it is set, otherwise
        the workspace's own ``files`` folder.

    Raises
    ------
    ConfigError
        If ``source.files_dir`` is set to something other than a non-empty
        string.
    """
    if "files_dir" not in config.source_options:
        return workspace.files_dir
    return _path_setting(
        config.source_options, "files_dir", "source.files_dir", workspace
    )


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


def build_index(workspace: Workspace, config: RunConfig) -> None:
    """Build the record index from the data source's catalog of records.

    Each record gets its location names, carried forward from the
    workspace's location assignments or classified from the boundary files,
    and the model values at its coordinates.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration. ``source.investigation_catalog``,
        ``context.district_boundaries``, ``context.suburb_boundaries`` and
        the four ``context.models`` rasters must be set.

    Raises
    ------
    ConfigError
        If a required setting is absent.
    PipelineError
        If the index is not built.
    """
    layout = Layout(workspace)
    catalog = _path_setting(
        config.source_options,
        "investigation_catalog",
        "source.investigation_catalog",
        workspace,
    )
    boundaries = [
        _path_setting(config.context, key, f"context.{key}", workspace)
        for key in ("district_boundaries", "suburb_boundaries")
    ]
    models = config.context.get("models")
    if not isinstance(models, Mapping):
        raise ConfigError(f"context.models must be a table in {workspace.config_path}")
    rasters = {
        key: _path_setting(models, key, f"context.models.{key}", workspace)
        for key in _MODEL_KEYS
    }

    import pandas as pd

    from geotech_extract.context.location import LOCATION_COLUMNS
    from geotech_extract.context.rasters import ModelRasters
    from geotech_extract.context.record_index import build_record_index

    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    if not layout.location_assignments.exists():
        # The first build in a workspace has nothing to carry forward, so
        # every record is classified from the boundary files.
        pd.DataFrame(columns=pd.Index(["nzgd_id", *LOCATION_COLUMNS])).to_csv(
            layout.location_assignments, index=False
        )
    exit_code = build_record_index(
        catalog,
        layout.location_assignments,
        layout.record_index,
        boundaries[0],
        boundaries[1],
        ModelRasters(**rasters),
    )
    if exit_code != 0:
        raise PipelineError("the record index was not built")


def extract(
    workspace: Workspace,
    config: RunConfig,
    only: Collection[str] | None = None,
    workers: int | None = None,
) -> None:
    """Extract data from the source files of every record in the index.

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
        If there is no record index.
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
    supplemental = parameters.supplemental_parameters(config.parameters)
    borehole = parameters.borehole_parameters(config.parameters)
    _require(layout.record_index, "the record index", "gex index")
    worker_option = {} if workers is None else {"workers": workers}

    if "cpt-traces" in wanted:
        from geotech_extract.cpt.run import extract_traces

        extract_traces(
            layout.record_index,
            source_dir,
            layout.cpt_trace_dir,
            layout.failed_cpt_trace_dir,
            cpt,
            **worker_option,
        )

    if "cpt-supplemental" in wanted:
        from geotech_extract.cpt.supplemental_filter import filter_supplemental_values
        from geotech_extract.cpt.supplemental_search import search_supplemental_values

        search_supplemental_values(
            layout.record_index,
            source_dir,
            layout.supplemental_candidates,
            cpt,
            **worker_option,
        )
        filter_supplemental_values(
            layout.supplemental_candidates, layout.supplemental_values, supplemental
        )

    if "spt" in wanted:
        import pandas as pd

        from geotech_extract.borehole.run import mine_boreholes
        from geotech_extract.db.create import create_database

        # The miners write into databases that already hold the support
        # tables, so both are made afresh before mining starts.
        index = pd.read_csv(layout.record_index)
        layout.spt_ags_db.parent.mkdir(parents=True, exist_ok=True)
        for database in (layout.spt_pdf_db, layout.spt_ags_db):
            database.unlink(missing_ok=True)
            create_database(database, index)
        mine_boreholes(
            layout.record_index,
            source_dir,
            layout.spt_ags_db,
            layout.spt_pdf_db,
            layout.spt_ags_log,
            layout.spt_ags_warnings_dir,
            borehole,
        )


def build_database(workspace: Workspace, config: RunConfig) -> None:
    """Assemble the main database from the extraction results.

    The database is built under a temporary name and takes its place only
    when it is complete, so an existing database is replaced whole or not
    at all.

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
        If an extraction result the database needs is missing.
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.cpt_trace_dir, "the CPT traces", "gex extract")
    _require(layout.supplemental_values, "the CPT supplemental values", "gex extract")
    _require(layout.spt_ags_db, "the borehole data mined from AGS files", "gex extract")
    _require(layout.spt_pdf_db, "the borehole data mined from PDF files", "gex extract")

    import pandas as pd

    from geotech_extract.db.create import create_database
    from geotech_extract.db.load_cpt import load_cpt
    from geotech_extract.db.load_records import load_records
    from geotech_extract.db.load_spt import load_spt

    index = pd.read_csv(layout.record_index)
    layout.main_db.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(layout.main_db) as database:
        create_database(database, index)
        load_cpt(
            database,
            layout.record_index,
            layout.cpt_trace_dir,
            layout.supplemental_values,
        )
        load_spt(database, layout.spt_ags_db, layout.spt_pdf_db)
        load_records(database, layout.record_index)


def deduplicate(
    workspace: Workspace,
    config: RunConfig,
    *,
    skip_cpt: bool = False,
    skip_spt: bool = False,
    skip_quality_filter: bool = False,
) -> None:
    """Write a deduplicated copy of the main database, with its reports.

    The main database is not modified. The copy is built under a temporary
    name and takes its place only when it is complete.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.
    skip_cpt : bool
        Leave CPT records as they are.
    skip_spt : bool
        Leave borehole records as they are.
    skip_quality_filter : bool
        Do not discard reports that hold a single constant value.

    Raises
    ------
    ConfigError
        If the deduplication parameters are missing.
    PipelineError
        If there is no main database, or the deduplication fails.
    """
    layout = Layout(workspace)
    settings = parameters.dedup_parameters(config.parameters)
    _require(layout.main_db, "the main database", "gex build-db")

    from geotech_extract.dedup.run import DedupError
    from geotech_extract.dedup.run import deduplicate as run_dedup

    workspace.reports_dir.mkdir(parents=True, exist_ok=True)
    try:
        with atomic_path(layout.deduped_db) as target:
            run_dedup(
                layout.main_db,
                target,
                workspace.reports_dir,
                settings,
                skip_cpt=skip_cpt,
                skip_spt=skip_spt,
                skip_quality_filter=skip_quality_filter,
            )
    except DedupError as error:
        raise PipelineError(str(error)) from error


def summarise(workspace: Workspace, config: RunConfig) -> None:
    """Write the one-row-per-record summary of the deduplicated database.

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
        If there is no deduplicated database or no record index.
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.deduped_db, "the deduplicated database", "gex dedup")

    from geotech_extract.dedup.summary import write_metadata_summary

    workspace.reports_dir.mkdir(parents=True, exist_ok=True)
    write_metadata_summary(
        layout.deduped_db, layout.record_index, layout.metadata_summary
    )
