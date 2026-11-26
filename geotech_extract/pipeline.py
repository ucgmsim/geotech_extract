"""The pipeline's steps, bound to a workspace and its configuration.

Each step reads its inputs from the workspace and writes its outputs there,
at the places `Layout` names. The code that does the work is imported inside
each step: it pulls in large libraries, and the record index needs the
optional geospatial ones, so nothing here is paid for until a step runs.
"""

import logging
import secrets
import shutil
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import parameters
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.fileio import atomic_path
from geotech_extract.workspace import Workspace

_LOG = logging.getLogger(__name__)

EXTRACT_KINDS = ("cpt-traces", "cpt-supplemental", "spt", "velocity")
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
    def curated_db(self) -> Path:
        """The database of the new shape with one row for each physical test.

        Returns
        -------
        Path
            ``databases/curated.db``.
        """
        return self.workspace.databases_dir / "curated.db"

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
    def id_registry(self) -> Path:
        """The registry of the ids given to records and readings.

        Returns
        -------
        Path
            ``state/id_registry.db``.
        """
        return self.workspace.root / "state" / "id_registry.db"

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
    def dedup_reports_dir(self) -> Path:
        """The folder of reports written by the latest deduplication.

        Returns
        -------
        Path
            ``reports/dedup``.
        """
        return self.workspace.reports_dir / "dedup"

    @property
    def record_summary(self) -> Path:
        """The summary of a build: one row for each record of the index.

        Returns
        -------
        Path
            ``reports/record_summary.csv``.
        """
        return self.workspace.reports_dir / "record_summary.csv"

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
        ``source.files_dir`` from the configuration if it is set, otherwise
        the workspace's own ``files`` folder.

    Raises
    ------
    ConfigError
        If ``source.files_dir`` is set to something other than a non-empty
        string, or the folder it names, or the workspace's own ``files``
        folder when it is not set, does not exist.
    """
    if "files_dir" not in config.source_options:
        if not workspace.files_dir.is_dir():
            raise ConfigError(
                f"the workspace has no folder of source files at "
                f"{workspace.files_dir}; create it or set source.files_dir"
            )
        return workspace.files_dir
    source_dir = _path_setting(
        config.source_options, "files_dir", "source.files_dir", workspace
    )
    if not source_dir.is_dir():
        raise ConfigError(f"source.files_dir names {source_dir}, which is not a folder")
    return source_dir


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
    import pandas as pd

    record_ids = pd.read_csv(index_path, low_memory=False)["nzgd_id"]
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
        Its configuration. ``source.investigation_catalog``,
        ``context.district_boundaries``, ``context.suburb_boundaries`` and
        the four ``context.models`` rasters must be set.
    new_location_assignments : bool
        Start the workspace's location assignments, classifying every record
        from the boundary files.

    Raises
    ------
    ConfigError
        If a required setting is absent, or names a file that does not exist.
    PipelineError
        If the workspace has no location assignments and none were asked
        for, if new ones were asked for and it has some, or if the index is
        not built.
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
            layout.spt_ags_db,
            layout.spt_pdf_db,
            layout.spt_ags_log,
            layout.spt_ags_warnings_dir,
            layout.spt_ags_groundwater,
            layout.spt_ags_increments,
            layout.spt_pdf_pages,
            borehole,
            layout.spt_results_dir,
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
        If an extraction result the database needs is missing, or the CPT
        supplemental values were written by an earlier version of gex. The
        database is not begun.
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.cpt_trace_dir, "the CPT traces", "gex extract")
    _require(layout.supplemental_values, "the CPT supplemental values", "gex extract")
    _require(layout.spt_ags_db, "the borehole data mined from AGS files", "gex extract")
    _require(layout.spt_pdf_db, "the borehole data mined from PDF files", "gex extract")
    _require(layout.velocity_columns, "the report of velocity columns", "gex extract")
    _require(layout.velocity_measurements, "the velocity readings", "gex extract")

    import pandas as pd

    from geotech_extract.db.cpt_ids import EarlierVersionError, read_supplemental_values
    from geotech_extract.db.create import create_database
    from geotech_extract.db.load_cpt import load_cpt
    from geotech_extract.db.load_records import load_records
    from geotech_extract.db.load_spt import load_spt
    from geotech_extract.db.load_velocity import load_velocity

    # A workspace extracted by an earlier version is told so here, and not
    # by a missing column once the traces have been read.
    try:
        read_supplemental_values(layout.supplemental_values)
    except EarlierVersionError as error:
        raise PipelineError(str(error)) from error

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
        load_velocity(
            database,
            layout.record_index,
            layout.velocity_columns,
            layout.velocity_measurements,
        )
        load_records(database, layout.record_index)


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
        the databases record as the settings of their build, and under
        ``context.models`` the rasters that the record index was sampled
        from. A model whose raster is not named there is not in the site
        context.
    first_build : bool, optional
        Whether this is the first build ever, which begins the registry of
        ids. Every later build needs the registry of the build before it
        (``state/id_registry.db``), and is refused without it: it would
        give every record and reading another id.
    allow_mass_retirement : bool, optional
        Whether the build may retire more than one in twenty of the ids
        of a kind that the last build held. It is refused otherwise: so
        many readings gone at once mean results that are not whole, or a
        change in what a reading is known by.

    Raises
    ------
    PipelineError
        If an extraction result the database needs is missing, or the
        borehole stage did not end (no database is begun); if the build
        cannot number its readings as the builds before it did (there is
        no registry of ids and this is not said to be the first build, a
        registry is there and it is, or the registry is behind the
        database); if the build would retire more ids than is allowed; or
        if the database that was built does not hold to its shape. The
        databases and the registry that were there stay.
    ConfigError
        If ``context.models`` is not a table, or names a raster that is
        not there. No database is begun.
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

    from datetime import UTC, datetime

    import geotech_extract
    from geotech_extract.config import canonical_json
    from geotech_extract.db import assemble, schema, shape, site_context
    from geotech_extract.db.registry import RegistryError
    from geotech_extract.fileio import sha256_file
    from geotech_extract.provenance import code_commit

    models = config.context.get("models", {})
    if not isinstance(models, Mapping):
        raise ConfigError(f"context.models must be a table in {workspace.config_path}")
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

    built_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    commit = code_commit()
    info = schema.BuildInfo(
        build_id=f"{built_at}-{commit[:7]}",
        package_version=geotech_extract.__version__,
        git_commit=commit,
        built_at=built_at,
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
        summary = assemble.build(
            layout.as_extracted_db,
            layout.id_registry,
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
    print(f"{layout.as_extracted_db.name}: {summary}", flush=True)
    rows = site_context.build(
        layout.site_context_db,
        assemble.read_index(layout.record_index),
        summary.refs,
        rasters,
        info,
    )
    print(f"{layout.site_context_db.name}: {rows}", flush=True)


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


def combine(
    workspace: Workspace, config: RunConfig, *, output: Path | None = None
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
        workspace if not given. A combined file is made new: one that is
        there is not written over.

    Raises
    ------
    PipelineError
        If the curated database or the site context is missing, the two
        are not of one build, or a combined file is already there.
        Nothing is written.
    """
    layout = Layout(workspace)
    _require(layout.curated_db, "the curated database", "gex curate")
    _require(layout.site_context_db, "the site context", "gex build-db")

    from geotech_extract.curate import combine as combining

    target = layout.combined_db if output is None else output
    try:
        rows = combining.combine(layout.curated_db, [layout.site_context_db], target)
    except combining.CombineError as error:
        raise PipelineError(str(error)) from error
    print(f"{target.name}: {sum(rows.values())} rows", flush=True)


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
        Its configuration; unused, and taken so that every step has the
        same signature.

    Raises
    ------
    PipelineError
        If there is no as-extracted database, or a registry is already
        there: a registry is never written over.
    """
    layout = Layout(workspace)
    _require(layout.as_extracted_db, "the as-extracted database", "gex build-db")
    if layout.id_registry.exists():
        raise PipelineError(
            f"a registry of ids is already at {layout.id_registry}; a registry is "
            "never written over. Move it away first if the one of the "
            "as-extracted database is to take its place"
        )

    from geotech_extract.db.registry import Registry

    layout.id_registry.parent.mkdir(parents=True, exist_ok=True)
    Registry.restore(layout.id_registry, layout.as_extracted_db)
    print(
        f"{layout.id_registry.name}: made again from {layout.as_extracted_db.name}",
        flush=True,
    )


def deduplicate(
    workspace: Workspace,
    config: RunConfig,
    *,
    skip_cpt: bool = False,
    skip_spt: bool = False,
    skip_quality_filter: bool = False,
) -> None:
    """Write a deduplicated copy of the main database, with its reports.

    The main database is not modified. The copy and its reports are built
    under temporary names and take their places only when they are complete,
    replacing those of an earlier run.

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
        If there is no main database, the main database was built by an
        earlier version of gex (no copy of it is begun), or the
        deduplication fails.
    """
    layout = Layout(workspace)
    settings = parameters.dedup_parameters(config.parameters)
    _require(layout.main_db, "the main database", "gex build-db")

    from geotech_extract.dedup.run import DedupError
    from geotech_extract.dedup.run import deduplicate as run_dedup
    from geotech_extract.dedup.supplemental_choice import EarlierDatabaseError

    # The reports are written to a folder of their own, which takes its
    # place with the database, so the two always come from the same run.
    reports = layout.dedup_reports_dir
    new_reports = reports.with_name(f"{reports.name}.{secrets.token_hex(8)}.part")
    new_reports.mkdir(parents=True)
    try:
        with atomic_path(layout.deduped_db) as target:
            run_dedup(
                layout.main_db,
                target,
                new_reports,
                settings,
                skip_cpt=skip_cpt,
                skip_spt=skip_spt,
                skip_quality_filter=skip_quality_filter,
            )
        _empty_folder(reports)
        new_reports.rename(reports)
    except (DedupError, EarlierDatabaseError) as error:
        raise PipelineError(str(error)) from error
    finally:
        _empty_folder(new_reports)
    _LOG.info(
        "The deduplicated database is %s and its reports are in %s",
        layout.deduped_db,
        reports,
    )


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
    print(f"{layout.record_summary.name}: {rows} records", flush=True)


def summarise_old_shape(workspace: Workspace, config: RunConfig) -> None:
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
        If there is no deduplicated database or no record index, or the
        deduplicated database was built by an earlier version of gex (no
        summary is written).
    """
    layout = Layout(workspace)
    _require(layout.record_index, "the record index", "gex index")
    _require(layout.deduped_db, "the deduplicated database", "gex dedup")

    from geotech_extract.dedup.summary import write_metadata_summary
    from geotech_extract.dedup.supplemental_choice import EarlierDatabaseError

    workspace.reports_dir.mkdir(parents=True, exist_ok=True)
    try:
        write_metadata_summary(
            layout.deduped_db, layout.record_index, layout.metadata_summary
        )
    except EarlierDatabaseError as error:
        raise PipelineError(str(error)) from error
