"""The pipeline's steps, bound to a workspace and its configuration.

Each step reads its inputs from the workspace and writes its outputs there,
at the places `Layout` names. The code that does the work is imported inside
each step: it pulls in large libraries, and the record index needs the
optional geospatial ones, so nothing here is paid for until a step runs.
"""

import contextlib
import dataclasses
import functools
import math
import re
import shutil
from collections.abc import Collection, Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import parameters, statements
from geotech_extract.config import ConfigError, RunConfig, canonical_json
from geotech_extract.errors import PipelineError
from geotech_extract.logs import say
from geotech_extract.registry_place import (
    being_begun,
    checked_registry,
    holding_the_registry,
)
from geotech_extract.source_places import (
    path_setting,
    source_catalog,
    source_files_dir,
)
from geotech_extract.sql import connect_read_only
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.workspace import Workspace


@dataclass(frozen=True)
class _Stage:
    """A kind of extraction: what it clears before it runs, and what a build needs of it.

    Each output is named by its property of :class:`Layout`.

    Parameters
    ----------
    kind : str
        The kind, as ``gex extract --only`` names it.
    emptied : tuple[str, ...]
        The folders it removes, and everything in them, before it runs.
    made : tuple[str, ...]
        The folders it then makes anew, which are there also where it puts
        nothing into them.
    removed : tuple[str, ...]
        The files it then removes.
    needed : tuple[tuple[str, str], ...]
        What a build needs of it, each with the words that a build refused
        without it names it by, in the order a build looks for them.
    owed : str
        The command that a build refused without them is told to run.
    left_part_written : tuple[str, ...]
        The files written through a temporary name (``<name>.<16 hex>.part``,
        :func:`~geotech_extract.fileio.atomic_path`) whose temporary file a
        run killed while it wrote them leaves: removed with the files.
    settings : tuple[str, ...]
        The sections of ``config.parameters`` it is run with, which its
        statement states.
    read : tuple[str, ...]
        The results of an earlier stage that it reads, which its statement
        states by their SHA-256.
    """

    kind: str
    emptied: tuple[str, ...] = ()
    made: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    needed: tuple[tuple[str, str], ...] = ()
    owed: str = "gex extract"
    left_part_written: tuple[str, ...] = ()
    settings: tuple[str, ...] = ()
    read: tuple[str, ...] = ()


_STAGES = (
    # A record gets a file in each folder only if it has something to put
    # there, so what an earlier run wrote must not stay. The report is
    # written when the stage ends, so that of an earlier run must not
    # outlive a run that stops before then.
    _Stage(
        "cpt-traces",
        emptied=("cpt_trace_dir", "failed_cpt_trace_dir"),
        removed=("cpt_sheets",),
        # The report is open under a temporary name from the stage's start: a
        # run killed then leaves that file.
        left_part_written=("cpt_sheets",),
        needed=(
            ("cpt_trace_dir", "the CPT traces"),
            ("cpt_sheets", "the report of the CPT sheets"),
        ),
        settings=("cpt",),
    ),
    _Stage(
        "cpt-supplemental",
        emptied=("supplemental_dir",),
        needed=(
            ("supplemental_values", "the CPT supplemental values"),
            ("supplemental_findings", "the findings of the CPT supplemental values"),
        ),
        # The choice among the files of a record takes the files its trace
        # was read from, and where each trace ends.
        read=("cpt_sheets",),
    ),
    # A record gets a result only if a file of it gives a report, so what an
    # earlier run wrote must not stay; the folder is there also where no file
    # gives a report. The reports are written when mining ends, so those of
    # an earlier run must not outlive a run that stops before then.
    _Stage(
        "spt",
        emptied=("spt_ags_warnings_dir", "spt_results_dir"),
        made=("spt_results_dir",),
        removed=(
            "spt_ags_log",
            "spt_ags_groundwater",
            "spt_ags_increments",
            "spt_pdf_pages",
        ),
        needed=(
            ("spt_results_dir", "the borehole results"),
            (
                "spt_results_complete",
                (
                    "the mark that the borehole stage ended (without it the "
                    "borehole results are not whole)"
                ),
            ),
            ("spt_ags_groundwater", "the report of water readings"),
        ),
        settings=("borehole",),
    ),
    # Both files are written when the search ends, so those of an earlier run
    # must not outlive a run that stops before then.
    _Stage(
        "velocity",
        removed=("velocity_columns", "velocity_measurements"),
        needed=(
            ("velocity_columns", "the report of velocity columns"),
            ("velocity_measurements", "the velocity readings"),
        ),
        settings=("velocity",),
    ),
    # The files are written when the search ends, so those of an earlier run
    # must not outlive a run that stops before then. A workspace extracted
    # before there was a dilatometer stage has every result but these: it is
    # told the one kind of extraction that is owed.
    _Stage(
        "dilatometer",
        removed=(
            "dilatometer_tests",
            "dilatometer_readings",
            "dilatometer_findings",
            "dilatometer_as_reported",
            "dilatometer_sheets",
        ),
        needed=(
            ("dilatometer_tests", "the dilatometer tests"),
            ("dilatometer_readings", "the readings of the dilatometer tests"),
            ("dilatometer_findings", "the findings of the dilatometer tests"),
        ),
        owed="gex extract --only dilatometer",
    ),
)
"""The kinds of extraction, in the order they run."""
_STAGE = {stage.kind: stage for stage in _STAGES}

EXTRACT_KINDS = tuple(stage.kind for stage in _STAGES)
_CPT_PASS = ("cpt-traces", "cpt-supplemental")
"""The kinds that run in one pass where both are wanted, in the order they state."""
_BOUNDARY_KEYS = ("district_boundaries", "suburb_boundaries")
_MODEL_KEYS = (
    "westerhoff_2018_gwl",
    "nlm_2025_gwd",
    "nlm_2025_gw_std",
    "foster_2019_vs30",
)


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

        The choice is the reader's, for the record as a whole, made before
        curation: no predrill depth is judged by a sounding's trace there.
        It can give a predrill depth that the database holds for no
        sounding of the record, and one value where the database gives
        each sounding its own. Nothing reads it afterwards; the values to
        use are those of the database, by sounding.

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

    def statement(self, stage: str) -> Path:
        """Where a step states what its results were made from, when it ends.

        Parameters
        ----------
        stage : str
            The kind of extraction, as ``gex extract --only`` names it.

        Returns
        -------
        Path
            ``results/statements/<stage>.json``: there only if the step
            ended (:mod:`geotech_extract.statements`).
        """
        return self.workspace.results_dir / "statements" / f"{stage}.json"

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


def _clear(layout: Layout, kind: str) -> None:
    """Clear what an earlier run of a kind of extraction left, before it runs.

    Parameters
    ----------
    layout : Layout
        The places of the workspace's files.
    kind : str
        The kind of extraction: its statement is removed first, then its
        folders are emptied (:func:`_empty_folder`) and made anew, and its
        files removed, with what a killed run left of their writing, as
        :data:`_STAGES` declares.
    """
    stage = _STAGE[kind]
    # A stage that has begun has not ended, whatever of it is there.
    layout.statement(kind).unlink(missing_ok=True)
    for name in stage.emptied:
        _empty_folder(getattr(layout, name))
    for name in stage.made:
        getattr(layout, name).mkdir(parents=True)
    for name in stage.removed:
        getattr(layout, name).unlink(missing_ok=True)
    for name in stage.left_part_written:
        written = getattr(layout, name)
        left = re.compile(rf"{re.escape(written.name)}\.[0-9a-f]{{16}}\.part")
        if written.parent.is_dir():
            for each in written.parent.iterdir():
                if left.fullmatch(each.name):
                    each.unlink()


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

    When it ends, it states beside the index what it was made from
    (:meth:`Layout.statement` of ``index``): the catalog by its SHA-256 and,
    where it is a sync's, the sync's last run that moved a file; each boundary
    file, with the files of its name, and each raster, by its SHA-256; the
    SHA-256 of the index it wrote, and the code. The statement is removed
    once nothing more is refused, before the index is made.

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
        path_setting(config.context, key, f"context.{key}", workspace)
        for key in _BOUNDARY_KEYS
    ]
    models = _models_table(workspace, config, required=True)
    rasters = {
        key: path_setting(models, key, f"context.models.{key}", workspace)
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

    # Whatever index is there, a making of one has begun: the statement says
    # that it ended.
    layout.statement(statements.INDEX).unlink(missing_ok=True)
    begun = statements.begin_the_index(
        catalog,
        statements.syncs_of_the_catalog(workspace, config),
        dict(zip(_BOUNDARY_KEYS, boundaries, strict=True)),
        rasters,
    )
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
    statements.end_the_index(
        begun, layout.record_index, layout.statement(statements.INDEX)
    )


def extract(
    workspace: Workspace,
    config: RunConfig,
    only: Collection[str] | None = None,
    workers: int | None = None,
) -> None:
    """Extract data from the source files of every record in the index.

    Each kind of extraction replaces whatever an earlier run of that kind
    left in the workspace. When it ends it states what its results were
    made from (:meth:`Layout.statement`, :mod:`geotech_extract.statements`):
    the record index, the state of the source where it is a sync's mirror,
    its settings, the code, and the results of an earlier kind it read. A
    kind that stops leaves no statement. The two CPT kinds, wanted together,
    run in one pass that reads each file once (:func:`_stating_the_cpt_pass`):
    both are cleared and begin together, and each states what it would state
    run alone when the pass ends; a pass that stops leaves neither statement.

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
        If a parameter the extraction needs is missing or unknown, or
        ``context.models`` is not a table or names a raster that is not
        there (as a build refuses it).
    PipelineError
        If there is no record index, no record of the index has a folder of
        source files, the index has no statement of its own, a raster that
        ``[context.models]`` names is not the one it sampled
        (:func:`_refuse_a_raster_the_index_did_not_sample`), or it was made
        from the catalog of another sync than the one whose mirror the files
        are, or of that sync moved, or before a run of it that moved a file
        (:func:`_refuse_a_source_the_index_is_not_of`: what a build would
        refuse, refused before anything is cleared), or the supplemental
        values are asked for and the CPT traces of the workspace have not
        been extracted; or if the record index changed while a kind ran (it
        then states nothing), or the store of the sync whose mirror the
        files are cannot be read.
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
    syncs = statements.syncs_of_the_files(workspace, config)
    # What the build would refuse of the index, hours later, before any kind
    # clears anything: no run of a sync read can end while the extraction
    # holds its lock, so the state read now is the one each kind states. The
    # statements of the other kinds are not looked at: they may come next.
    of_the_index, _ = _the_index_stated(layout)
    _refuse_a_raster_the_index_did_not_sample(
        of_the_index, _the_rasters_named(workspace, config)
    )
    _refuse_a_source_the_index_is_not_of(
        of_the_index,
        dict.fromkeys(
            (kind for kind in EXTRACT_KINDS if kind in wanted),
            statements.source_state(syncs),
        ),
    )
    stating = functools.partial(_stating, layout, config, syncs)

    # Both CPT kinds read every workbook and text file of a CPT record: run
    # together, they read each once.
    cpt_pass = set(_CPT_PASS) <= wanted
    if cpt_pass:
        from geotech_extract.cpt.one_pass import extract_traces_and_values

        for kind in _CPT_PASS:
            _clear(layout, kind)
        with _stating_the_cpt_pass(layout, config, syncs):
            extract_traces_and_values(
                layout.record_index,
                source_dir,
                layout.cpt_trace_dir,
                layout.failed_cpt_trace_dir,
                layout.cpt_sheets,
                layout.supplemental_values,
                layout.supplemental_findings,
                layout.supplemental_record_values,
                layout.supplemental_unread,
                cpt,
                **worker_option,
            )

    if "cpt-traces" in wanted and not cpt_pass:
        from geotech_extract.cpt.run import extract_traces

        _clear(layout, "cpt-traces")
        with stating("cpt-traces"):
            extract_traces(
                layout.record_index,
                source_dir,
                layout.cpt_trace_dir,
                layout.failed_cpt_trace_dir,
                layout.cpt_sheets,
                cpt,
                **worker_option,
            )

    if "cpt-supplemental" in wanted and not cpt_pass:
        from geotech_extract.cpt.supplemental_run import extract_supplemental_values

        # The choice among the files of a record takes the files its trace
        # was read from, which the CPT stage of this run reports.
        _require(
            layout.cpt_sheets,
            "the report of the CPT sheets",
            "gex extract --only cpt-traces",
        )
        _clear(layout, "cpt-supplemental")
        with stating("cpt-supplemental"):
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

        _clear(layout, "spt")
        with stating("spt"):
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
                **worker_option,
            )
            layout.spt_results_complete.write_text("the borehole stage ended\n")

    if "velocity" in wanted:
        from geotech_extract.velocity.run import extract_velocity_profiles

        _clear(layout, "velocity")
        with stating("velocity"):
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

        _clear(layout, "dilatometer")
        with stating("dilatometer"):
            dilatometer.extract_dilatometer_tests(
                layout.record_index,
                source_dir,
                layout.dilatometer_tests,
                layout.dilatometer_readings,
                layout.dilatometer_findings,
                layout.dilatometer_as_reported,
                layout.dilatometer_sheets,
                **worker_option,
            )


@contextlib.contextmanager
def _stating(
    layout: Layout, config: RunConfig, syncs: Sequence[SourceLayout], kind: str
) -> Generator[None]:
    """Run a kind of extraction, and state what its results were made from if it ends.

    Parameters
    ----------
    layout : Layout
        The places of the workspace's files.
    config : RunConfig
        The configuration it is run with.
    syncs : Sequence[SourceLayout]
        The syncs whose mirror the source files are
        (:func:`~geotech_extract.statements.syncs_of_the_files`).
    kind : str
        The kind of extraction; its statement was removed when it was
        cleared (:func:`_clear`).

    Yields
    ------
    None
        Control, for the work of the kind. Where it raises, nothing is
        stated.

    Raises
    ------
    PipelineError
        If the record index is another file when the kind ends than when it
        began, or the store of a sync cannot be read.
    """
    stage = _STAGE[kind]
    begun = statements.begin(
        layout.record_index,
        syncs,
        {name: getattr(layout, name) for name in stage.read},
    )
    yield
    statements.end(
        begun,
        layout.record_index,
        layout.statement(kind),
        kind,
        {section: config.parameters[section] for section in stage.settings},
    )


@contextlib.contextmanager
def _stating_the_cpt_pass(
    layout: Layout, config: RunConfig, syncs: Sequence[SourceLayout]
) -> Generator[None]:
    """Run the two CPT kinds in one pass, and state of each what its results were made from if it ends.

    Both begin when the pass begins, and each states, when the pass ends,
    what :func:`_stating` states of it run alone but for the times: the
    supplemental values state the SHA-256 of the report of the CPT sheets
    that the pass wrote, taken once the report has its name.

    Parameters
    ----------
    layout : Layout
        The places of the workspace's files.
    config : RunConfig
        The configuration it is run with.
    syncs : Sequence[SourceLayout]
        The syncs whose mirror the source files are
        (:func:`~geotech_extract.statements.syncs_of_the_files`).

    Yields
    ------
    None
        Control, for the work of the pass. Where it raises, neither kind
        states anything.

    Raises
    ------
    PipelineError
        If the record index is another file when the pass ends than when it
        began (neither kind then states anything), or the store of a sync
        cannot be read.
    """
    from geotech_extract.fileio import sha256_file

    begun = statements.begin(layout.record_index, syncs, {})
    yield
    for kind in _CPT_PASS:
        stage = _STAGE[kind]
        # What a kind reads of the other was made in the pass, and is whole.
        read = {
            f"{name}_sha256": sha256_file(getattr(layout, name)) for name in stage.read
        }
        statements.end(
            dataclasses.replace(begun, read=read),
            layout.record_index,
            layout.statement(kind),
            kind,
            {section: config.parameters[section] for section in stage.settings},
        )


def _stages_named(kinds: Collection[str]) -> str:
    """Name kinds of extraction in a message.

    Parameters
    ----------
    kinds : Collection[str]
        The kinds, in their order.

    Returns
    -------
    str
        ``the stage <kind>``, or ``the stages <kind>, <kind>, ...``.
    """
    return f"the stage{'s' if len(kinds) > 1 else ''} {', '.join(kinds)}"


def _extract_command(kinds: Collection[str]) -> str:
    """Give the command that extracts kinds of extraction again.

    Parameters
    ----------
    kinds : Collection[str]
        The kinds owed. The supplemental values are owed with the CPT
        traces: they are made from the report of the traces.

    Returns
    -------
    str
        ``gex extract`` where every kind is owed, else ``gex extract`` with
        an ``--only`` for each, in the order the kinds run.
    """
    owed = {*kinds, *(("cpt-supplemental",) if "cpt-traces" in kinds else ())}
    if owed >= set(EXTRACT_KINDS):
        return "gex extract"
    return " ".join(
        ["gex extract", *(f"--only {kind}" for kind in EXTRACT_KINDS if kind in owed)]
    )


def _the_rasters_named(workspace: Workspace, config: RunConfig) -> dict[str, Path]:
    """Find the rasters that ``[context.models]`` names, refused where one is not there.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.

    Returns
    -------
    dict[str, Path]
        Each raster named, by its setting under ``[context.models]``, in the
        order of the models: the raster of two models once. None where the
        table names none.

    Raises
    ------
    ConfigError
        If ``context.models`` is not a table, or names a raster that is not
        there.
    """
    from geotech_extract.db import shape

    models = _models_table(workspace, config, required=False)
    rasters = {
        model.raster: path_setting(
            models, model.raster, f"context.models.{model.raster}", workspace
        )
        for model in shape.MODELS
        if model.raster in models
    }
    _require_inputs({f"context.models.{key}": path for key, path in rasters.items()})
    return rasters


def _refuse_a_raster_the_index_did_not_sample(
    of_the_index: Mapping[str, Any], rasters: Mapping[str, Path]
) -> None:
    """Refuse a raster named now that is not, by its SHA-256, the one the index sampled.

    A file moved is the same file; the raster of two models is named once.

    Parameters
    ----------
    of_the_index : Mapping[str, Any]
        The statement of the index.
    rasters : Mapping[str, Path]
        Each raster named now, by its setting under ``[context.models]``.

    Raises
    ------
    PipelineError
        If one is another file than the index sampled, or one the index did
        not sample; the words say to index and extract again.
    """
    from geotech_extract.fileio import sha256_file

    for key, path in rasters.items():
        sampled = of_the_index["rasters"].get(key)
        if sampled is None or sampled.get("sha256") != sha256_file(path):
            raise PipelineError(
                f"the raster of context.models.{key} is not the file that `gex index`"
                " sampled for the record index (their SHA-256 differ): run"
                " `gex index`, then `gex extract`"
            )


def _the_index_stated(layout: Layout) -> tuple[dict[str, Any], str]:
    """Read the statement of the record index, refused where there is none of it.

    Parameters
    ----------
    layout : Layout
        The places of the workspace's files.

    Returns
    -------
    tuple[dict[str, Any], str]
        The statement, and the SHA-256 of the index it is of.

    Raises
    ------
    PipelineError
        If there is no statement of the index there, or it is of another
        index; the words say to index and extract again.
    """
    from geotech_extract.fileio import sha256_file

    index_sha256 = sha256_file(layout.record_index)
    of_the_index = statements.read(
        layout.statement(statements.INDEX), statements.OF_THE_INDEX
    )
    if of_the_index is None or of_the_index["record_index_sha256"] != index_sha256:
        raise PipelineError(
            f"there is no statement of what the record index at {layout.record_index}"
            f" was made from, in {layout.statement(statements.INDEX)}: it was made by"
            " an earlier version of gex, or `gex index` did not end, or the statement"
            " there is of another index (one copied in or restored); run"
            " `gex index`, then `gex extract`"
        )
    return of_the_index, index_sha256


def _refuse_a_source_the_index_is_not_of(
    of_the_index: Mapping[str, Any], sources: Mapping[str, list[dict[str, Any]]]
) -> None:
    """Refuse stages that read the files of another source than the index's catalog.

    Where the index was made from a sync's catalog, every sync whose mirror
    a stage read must be one the index names (by its folder, resolved), at
    the same run: a sync moved, or another named, since the index was made
    is refused whether or not a run of it ended between, as the catalog is
    not known to be the one of the mirror read. A stage of a plain folder
    is not compared, nor is any stage where the catalog is no sync's.

    Parameters
    ----------
    of_the_index : Mapping[str, Any]
        The statement of the index.
    sources : Mapping[str, list[dict[str, Any]]]
        The state of the source each stage read (or will read), by its kind.

    Raises
    ------
    PipelineError
        If a stage read the mirror of another sync than the index names, or
        of the same at another run; the words say to index and extract
        again.
    """
    catalog_of = {each["sync"]: each["last_run"] for each in of_the_index["source"]}
    if not catalog_of:
        return
    of_another_sync = [
        kind
        for kind, source in sources.items()
        if any(sync["sync"] not in catalog_of for sync in source)
    ]
    if of_another_sync:
        raise PipelineError(
            "the record index was made from the catalog of another sync than the one"
            f" whose mirror {_stages_named(of_another_sync)} read, or the sync was"
            " moved since: run `gex index`, then `gex extract`"
        )
    of_another_run = [
        kind
        for kind, source in sources.items()
        if any(sync["last_run"] != catalog_of[sync["sync"]] for sync in source)
    ]
    if of_another_run:
        raise PipelineError(
            "the record index was made from the catalog of another run of the sync"
            f" than the one whose mirror {_stages_named(of_another_run)} read: run"
            " `gex index`, then `gex extract`"
        )


def _made_together(
    workspace: Workspace, config: RunConfig, rasters: Mapping[str, Path]
) -> list[str]:
    """Refuse results that were not made together, as their statements say.

    Nothing is written. Each refusal names what is owed, in this order. The
    index has no statement of itself (made by an earlier version, a
    ``gex index`` that did not end, or a statement of another index); a
    raster named now is not the file, by its SHA-256, that the index
    sampled. A stage read the files of another sync than the one whose
    catalog the index was made from, or of a sync moved since, or of
    another run of it (:func:`_refuse_a_source_the_index_is_not_of`), or
    the files of another sync than another stage, or of another state of
    the source: these owe ``gex index`` or ``gex extract``. Then, together,
    every stage-level cause, the first in words and the others after it,
    with one command that cures them all: a stage has no statement (it did
    not end, or an earlier version ran it); it read another record index
    than the one there; the supplemental values read another report of the
    CPT sheets than the one there; a stage was run with other settings than
    the configuration's now (named by their keys, never their values).

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration now.
    rasters : Mapping[str, Path]
        The raster of each model named now, by its setting under
        ``[context.models]``.

    Returns
    -------
    list[str]
        The commit each statement names, the index's first.

    Raises
    ------
    PipelineError
        If the results were not made together.
    """
    from geotech_extract.fileio import sha256_file

    layout = Layout(workspace)
    of_the_index, index_sha256 = _the_index_stated(layout)
    _refuse_a_raster_the_index_did_not_sample(of_the_index, rasters)

    stated = {
        kind: statements.read(layout.statement(kind), statements.OF_A_STAGE)
        for kind in EXTRACT_KINDS
    }
    of_the_stages = {kind: each for kind, each in stated.items() if each is not None}
    # What only indexing and extracting again cures comes first.
    _refuse_a_source_the_index_is_not_of(
        of_the_index, {kind: each["source"] for kind, each in of_the_stages.items()}
    )
    if (
        len(
            {
                canonical_json(sorted(sync["sync"] for sync in each["source"]))
                for each in of_the_stages.values()
            }
        )
        > 1
    ):
        raise PipelineError(
            f"the results of {_stages_named(EXTRACT_KINDS)} were extracted from the"
            " files of different syncs, or of a sync that was moved between them:"
            " run `gex extract`"
        )
    if len({canonical_json(each["source"]) for each in of_the_stages.values()}) > 1:
        raise PipelineError(
            f"the results of {_stages_named(EXTRACT_KINDS)} were extracted from"
            " different states of the source files (a run of the sync ended between"
            " them): run `gex extract`"
        )
    # Then what extracting some stages again cures: every cause is named, and
    # one command that cures them all, so that it leads to a build.
    # Each cause: the kinds it owes; the words before the command and after
    # it, where it is the first; the words that name it after the first.
    owed: list[tuple[list[str], str, str, str]] = []
    missing = [kind for kind, each in stated.items() if each is None]
    if missing:
        named = _stages_named(missing)
        folder = layout.statement(missing[0]).parent
        owed.append(
            (
                missing,
                (
                    f"there is no statement of what the results of {named} were"
                    f" made from, in {folder}: the stage stopped before it ended, or"
                    " was run by an earlier version of gex; run `"
                ),
                "`",
                f"{named}, which have no statement",
            )
        )
    of_another_index = [
        kind
        for kind, each in of_the_stages.items()
        if each["record_index_sha256"] != index_sha256
    ]
    if of_another_index:
        named = _stages_named(of_another_index)
        index = layout.record_index
        owed.append(
            (
                of_another_index,
                (
                    f"the results of {named} were extracted from another record"
                    f" index than the one at {index} (it was made again since): run `"
                ),
                "`",
                f"{named}, extracted from another record index than the one at {index}",
            )
        )
    # The supplemental values read where each trace ends, and which files
    # gave one: of another report, they may hold a value the rules refuse.
    supplemental = of_the_stages.get("cpt-supplemental")
    report = layout.cpt_sheets
    if supplemental is not None and supplemental.get(
        "cpt_sheets_sha256"
    ) != sha256_file(report):
        owed.append(
            (
                ["cpt-supplemental"],
                (
                    "the CPT supplemental values were made from another report of"
                    f" the CPT sheets than the one at {report} (the CPT traces were"
                    " extracted again since): run `"
                ),
                "`",
                (
                    "the CPT supplemental values, made from another report of the"
                    f" CPT sheets than the one at {report}"
                ),
            )
        )
    changed = {
        kind: statements.changed_settings(
            each["parameters"],
            {
                section: config.parameters.get(section)
                for section in _STAGE[kind].settings
            },
            "parameters",
        )
        for kind, each in of_the_stages.items()
    }
    run_with_others = [kind for kind, names in changed.items() if names]
    if run_with_others:
        named = _stages_named(run_with_others)
        were = "were" if len(run_with_others) > 1 else "was"
        settings = ", ".join(
            sorted({name for each in changed.values() for name in each})
        )
        owed.append(
            (
                run_with_others,
                (
                    f"{named} {were} run with other settings than those of the"
                    f" configuration now ({settings}): run `"
                ),
                "` to extract with these, or set them back",
                (
                    f"{named}, run with other settings than those of the"
                    f" configuration now ({settings})"
                ),
            )
        )
    if owed:
        command = _extract_command([kind for kinds, *_ in owed for kind in kinds])
        (_, before, after, _), *others = owed
        raise PipelineError(
            f"{before}{command}{after}"
            + (
                ". The same command extracts again "
                + "; and ".join(clause for *_, clause in others)
                if others
                else ""
            )
        )
    return [
        of_the_index["git_commit"],
        *(each["git_commit"] for each in of_the_stages.values()),
    ]


def build_databases(
    workspace: Workspace,
    config: RunConfig,
    *,
    first_build: bool = False,
    allow_mass_retirement: bool = False,
) -> None:
    """Assemble the as-extracted database and the site context from the results.

    The results must have been made together: of the record index that is
    there, of one state of the source, with the settings of the
    configuration and from the rasters it names, as the statements of the
    index and of the stages say (:func:`_made_together`). Results made by
    other code than the build's commit are built, and ``build_info.git_commit``
    says so (``(results not made by this commit)``).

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
        Its configuration: the name of the source, the parameters that the
        databases record as the settings of their build (those each stage
        was run with, or the build is refused), under ``context.models`` the
        rasters that the record index was sampled from (by their SHA-256, or
        the build is refused; a model whose raster is not named there is not
        in the site context), and the place of the registry of ids
        (:func:`~geotech_extract.source_places.id_registry`). The registry is
        held alone, by its lock
        (:func:`~geotech_extract.registry_place.registry_lock`), from before
        its rows are read until it is written. What needs no lock to be refused
        (no registry without ``first_build``, one with it, a folder or a file
        that is not a registry at its place, the workspace's own registry
        passed by) is refused before the lock is made.
    first_build : bool, optional
        Whether this is the first build ever, which begins the registry of ids.
        Every later build needs the registry of the build before it (at the
        place :func:`~geotech_extract.source_places.id_registry` names), and is
        refused without it: it would give every record and reading another id.
        Every build, a first one or not, is refused while the workspace's own
        registry (``state/id_registry.db``) is there and another is in use: the
        ids of the one would be passed by for those of the other.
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
        the borehole stage did not end; if the results were not made
        together, as their statements say (:func:`_made_together`: the
        words name what is owed); in either case no database is begun and
        nothing is written. If the build
        cannot number its readings as the builds before it did (there is
        no registry of ids and this is not said to be the first build, a
        registry is there and it is, the workspace's own is there and
        another is in use, or the registry is behind the database or
        disagrees with it, which names no command); if the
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
    for stage in _STAGES:
        for name, what in stage.needed:
            _require(getattr(layout, name), what, stage.owed)

    from geotech_extract import provenance
    from geotech_extract.db import assemble, schema, shape, site_context
    from geotech_extract.db.registry import RegistryError
    from geotech_extract.fileio import sha256_file
    from geotech_extract.files.records import read_index
    from geotech_extract.inputs import InputError
    from geotech_extract.provenance import stamp

    named = _the_rasters_named(workspace, config)
    rasters = {
        model.name: named[model.raster]
        for model in shape.MODELS
        if model.raster in named
    }
    stated = _made_together(workspace, config, named)
    # Before the index's hash and the build's record are made: a refused
    # build makes nothing.
    registry = checked_registry(workspace, config)

    made = stamp()
    # Results made by other code are built, as a rebuild after a fix to one
    # stage is; but the build must not then claim to be the commit's alone.
    git_commit = (
        provenance.with_mark(made.git_commit, provenance.OTHER_RESULTS)
        if any(provenance.of_other_code(each, made.git_commit) for each in stated)
        else made.git_commit
    )
    info = schema.BuildInfo(
        build_id=f"{made.made_at}-{made.git_commit[:7]}",
        package_version=made.package_version,
        git_commit=git_commit,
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
        if not being_begun(registry):
            assemble.refuse_to_number(layout.as_extracted_db, registry, first_build)
        # The assembly reads the registry first and writes it last.
        with holding_the_registry(workspace, config, registry, "gex build-db"):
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
    except assemble.RegistryDisagreesError as error:
        # No command mends it: none is named.
        raise PipelineError(str(error)) from error
    except RegistryError as error:
        # Only where there is neither a registry nor a database may the
        # build be the first; only where the registry is missing or behind
        # is making it again a remedy.
        first = (
            " For the first build ever: `gex build-db --first-build`."
            if isinstance(error, assemble.NoRegistryYetError)
            else ""
        )
        restore = (
            " To make the registry again from the as-extracted database of the "
            "last build: `gex restore-registry`."
            if isinstance(error, assemble.RestorableRegistryError)
            else ""
        )
        raise PipelineError(f"{error}.{first}{restore}") from error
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
        (:func:`~geotech_extract.source_places.id_registry`). The registry is
        held alone, by its lock
        (:func:`~geotech_extract.registry_place.registry_lock`), from before
        its rows are looked for until it is written; what is at its place is
        looked at before the lock too (a folder, or a file that is not a
        registry, is refused). One line names the registry made, by its full
        path.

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
    registry = checked_registry(workspace, config)

    from geotech_extract.db.registry import Registry

    with holding_the_registry(workspace, config, registry, "gex restore-registry"):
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
        (another role, another build, another version of the shape), or the
        index is not the one the databases were built from
        (``build_info.catalog``). No summary is written.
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
