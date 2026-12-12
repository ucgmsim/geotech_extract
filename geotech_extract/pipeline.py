"""The steps of a build, each bound to a workspace and its configuration.

Each step reads its inputs from the workspace and writes its outputs there,
at the places :class:`Layout` names. The steps run in this order:
:func:`build_index` (``gex index``), :func:`extract` (``gex extract``),
:func:`build_databases` (``gex build-db``), :func:`curate`
(``gex curate``), :func:`vs30` (``gex vs30``, optional), :func:`combine`
(``gex combine``) and :func:`summarise` (``gex summary``).
:func:`extract_chosen_records` tries a change on a few records, and
:func:`restore_registry` makes the registry of ids again. The code that
does the work is imported inside each step: it pulls in large libraries,
and the record index needs the optional geospatial ones, so nothing here is
paid for until a step runs.

Where it sits in a run: each command of a build in
:mod:`geotech_extract.cli` (``gex index`` to ``gex summary``, and
``gex restore-registry``) calls one step here, through ``cli._run_step``,
which holds the locks. ``gex init``, ``gex sync`` and ``gex compare`` call
no step here. A step reads what the step before it wrote; the statements
(:mod:`geotech_extract.statements`) say what the results were made from,
and ``gex build-db`` refuses results that were not made together.

When you would change it: a new result file of a stage is a property of
:class:`Layout`, named in that stage's entry of ``_STAGES``. A new stage is
an entry of ``_STAGES``, a branch of :func:`extract`, and a field of
``db.assemble.Inputs``.

Be careful: the folders that a stage names in ``emptied``, and the files it
names in ``removed``, are deleted each time the stage runs. A new entry in
``needed`` makes ``gex build-db`` refuse every workspace extracted before
it, until the stage runs again. The headings of
``docs/tasks/run-a-sync-and-a-build.md`` quote the first words of the
refusals here: a change to those words changes the page too.
"""

import contextlib
import errno
import json
import math
import re
import shlex
import shutil
from collections.abc import Collection, Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import geotech_extract
from geotech_extract import parameters, provenance, statements
from geotech_extract.config import ConfigError, RunConfig, canonical_json
from geotech_extract.db import shape
from geotech_extract.errors import PipelineError
from geotech_extract.fileio import atomic_path, leftovers_of, sha256_file
from geotech_extract.logs import say
from geotech_extract.registry_place import (
    BUILD_COMMAND,
    RESTORE_COMMAND,
    being_begun,
    checked_registry,
    holding_the_registry,
)
from geotech_extract.result_files import CHOSEN_RECORDS
from geotech_extract.source_places import (
    id_registry,
    path_setting,
    source_catalog,
    source_files_dir,
)
from geotech_extract.sql import connect_read_only
from geotech_extract.sync.layout import SourceLayout, has_root
from geotech_extract.workspace import Workspace

if TYPE_CHECKING:
    import pandas as pd

    from geotech_extract.db import assemble, schema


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
        The files it then removes. With each goes what a run killed while
        it wrote that file left behind: the file under its temporary name
        (``<name>.<16 hex>.part``, :func:`~geotech_extract.fileio.atomic_path`).
    needed : tuple[tuple[str, str], ...]
        The results of the stage that a build needs, in the order a build
        looks for them. Each is a pair: the property of :class:`Layout`,
        and the words that name it when it is missing.
    owed : str
        The command that a build tells you to run when one of the results
        in ``needed`` is missing.
    settings : tuple[str, ...]
        The sections of ``config.parameters`` it is run with, which its
        statement states.
    """

    kind: str
    emptied: tuple[str, ...] = ()
    made: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    needed: tuple[tuple[str, str], ...] = ()
    owed: str = "gex extract <workspace>"
    settings: tuple[str, ...] = ()


_STAGES = (
    # A record gets a file in each folder of traces only if it has something
    # to put there, so what an earlier run wrote must not stay. The report and
    # the files of the values are written when the stage ends, so those of an
    # earlier run must not outlive a run that stops before then.
    _Stage(
        "cpt",
        emptied=("cpt_trace_dir", "failed_cpt_trace_dir", "supplemental_dir"),
        # The report is open under a temporary name from the stage's start: a
        # run killed then leaves that file, which goes with the report. The
        # files of the values left so are in their folder.
        removed=("cpt_sheets",),
        needed=(
            ("cpt_trace_dir", "the CPT traces"),
            ("cpt_sheets", "the report of the CPT sheets"),
            ("supplemental_values", "the CPT supplemental values"),
            ("supplemental_findings", "the findings of the CPT supplemental values"),
        ),
        settings=("cpt",),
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
        owed="gex extract <workspace> --only dilatometer",
    ),
)
"""The kinds of extraction, in the order they run."""
_STAGE = {stage.kind: stage for stage in _STAGES}

EXTRACT_KINDS = tuple(stage.kind for stage in _STAGES)
_BOUNDARY_KEYS = ("district_boundaries", "suburb_boundaries")
# The rasters of the models, by their settings under [context.models], in
# the order of the models: dict.fromkeys keeps each name once, at its first
# place, so the raster of two models is named once. A model added with a
# raster of its own also needs a field of context.rasters.ModelRasters and
# its sampling there (sample_model_columns), or gex index stops.
_MODEL_KEYS = tuple(dict.fromkeys(model.raster for model in shape.MODELS))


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
            The kind of extraction, as ``gex extract --only`` names it, or
            ``index`` (``statements.INDEX``) for ``gex index``.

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
        removed = getattr(layout, name)
        removed.unlink(missing_ok=True)
        # What a run killed while it wrote the file left: the file under its
        # temporary name. A folder of such a name is no leftover, and is
        # passed over; a link of such a name goes, whatever it points to.
        left = re.compile(rf"{re.escape(removed.name)}\.[0-9a-f]{{16}}\.part")
        if removed.parent.is_dir():
            for each in removed.parent.iterdir():
                is_a_folder = each.is_dir() and not each.is_symlink()
                if left.fullmatch(each.name) and not is_a_folder:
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


def _refuse_location_assignments_not_as_asked(
    assignments: Path, new_location_assignments: bool
) -> None:
    """Refuse location assignments that are there when new ones are asked for, or missing when not.

    Parameters
    ----------
    assignments : Path
        The workspace's location assignments.
    new_location_assignments : bool
        Whether new location assignments were asked for.

    Raises
    ------
    PipelineError
        If new ones were asked for and the file is there, or none were asked
        for and it is not.
    """
    if new_location_assignments and assignments.exists():
        raise PipelineError(
            "--new-location-assignments was given, but there are already location "
            f"assignments at {assignments}. Leave the option out to keep them. "
            "Start afresh only if the assignments of the last build are lost "
            "(docs/tasks/run-a-sync-and-a-build.md)."
        )
    if not new_location_assignments and not assignments.exists():
        raise PipelineError(
            f"there are no location assignments at {assignments}. To keep the "
            "assignments of an earlier build, copy its file there. To classify "
            "every record afresh from the boundary files, run `gex index` again "
            "with --new-location-assignments, but only for data that has no build "
            "yet, or if the assignments of the last build are lost "
            "(docs/tasks/run-a-sync-and-a-build.md)."
        )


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
        not built: also where the catalog, the location assignments or the
        index it replaces is damaged. The words say what the run removed
        and began.
    """
    layout = Layout(workspace)
    catalog = source_catalog(workspace, config)
    boundaries = {
        key: path_setting(config.context, key, f"context.{key}", workspace)
        for key in _BOUNDARY_KEYS
    }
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
            **{f"context.{key}": path for key, path in boundaries.items()},
            **{f"context.models.{key}": path for key, path in rasters.items()},
        }
    )

    assignments = layout.location_assignments
    _refuse_location_assignments_not_as_asked(assignments, new_location_assignments)

    import pandas as pd

    from geotech_extract.context.location import LOCATION_COLUMNS
    from geotech_extract.context.rasters import ModelRasters
    from geotech_extract.context.record_index import build_record_index
    from geotech_extract.inputs import InputError

    # Whatever index is there, a making of one has begun: the statement says
    # that it ended.
    layout.statement(statements.INDEX).unlink(missing_ok=True)
    begun = statements.begin_the_index(
        catalog,
        statements.syncs_of_the_catalog(workspace, config),
        boundaries,
        rasters,
    )
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    if new_location_assignments:
        pd.DataFrame(columns=pd.Index(["nzgd_id", *LOCATION_COLUMNS])).to_csv(
            assignments, index=False
        )
    # The assignments exist: they were refused above if not, or just begun.
    try:
        build_record_index(
            catalog,
            layout.location_assignments,
            layout.record_index,
            boundaries["district_boundaries"],
            boundaries["suburb_boundaries"],
            ModelRasters(**rasters),
        )
    except (PipelineError, InputError) as error:
        # What a refusal leaves: the statement is gone, and the assignments
        # begun above hold no record. A damaged catalog, location
        # assignments or record index (InputError) leaves the same.
        said = str(error)
        words = (
            f"{said}{'' if said.endswith('.') else '.'} Any statement of an earlier"
            " record index was removed: run `gex index` again when this is fixed,"
            " before `gex extract`."
        )
        if new_location_assignments:
            words += (
                f" This run began the location assignments at {assignments}, which"
                " hold no record: move that file away before you give `gex index`"
                " again with --new-location-assignments."
            )
        raise PipelineError(words) from error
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
    its settings, and the code. A kind that stops leaves no statement. The
    CPT stage extracts the traces and reads the values beside them in one
    pass, which reads each file of a record once.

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
        refuse, refused before anything is cleared); or if the record index
        changed while a kind ran (it then states nothing), or the store of
        the sync whose mirror the files are cannot be read.
    """
    wanted = _kinds_asked(only)
    layout = Layout(workspace)
    source_dir = source_files_dir(workspace, config)
    parameters_of = _stage_parameters(config)
    _require(layout.record_index, "the record index", "gex index")
    _require_source_files(layout.record_index, source_dir)
    syncs = _check_extraction_source(layout, config, wanted)

    # Each kind runs inside _stating, which first removes the kind's earlier
    # results and what a killed run of it left (_clear), and states what the
    # new results were made from when the kind ends.
    for kind in wanted:
        with _stating(layout, config, syncs, kind):
            _extract_kind(layout, source_dir, kind, parameters_of, workers)


def _check_extraction_source(
    layout: Layout, config: RunConfig, kinds: Collection[str]
) -> list[SourceLayout]:
    """Check the index before clearing any results, even for chosen records.

    These checks run before any stage clears its results. The build would
    refuse the same things hours later. No run of a sync that is read can
    end while the extraction holds its lock, so the state read now is the
    one that each stage states. The statements of the other stages are not
    looked at, because they may be extracted next.

    Parameters
    ----------
    layout : Layout
        The workspace that holds the index.
    config : RunConfig
        Its configuration.
    kinds : Collection of str
        The stages about to run.

    Returns
    -------
    list of SourceLayout
        The sources to name in the statements of a full extraction.

    Raises
    ------
    ConfigError
        If the folder of the source's files cannot be found, or
        ``source.root`` names no folder.
    PipelineError
        If the index has no statement, or its statement is of another index
        (:func:`_the_index_stated`); if a raster is not the one the index
        sampled (:func:`_refuse_a_raster_the_index_did_not_sample`); or if
        a stage read another sync than the index names, or the same sync at
        another run (:func:`_refuse_a_source_the_index_is_not_of`). The
        words say to index and extract again.
    SyncStop
        If the store of a sync whose mirror the files are cannot be read.
    """
    workspace = layout.workspace
    syncs = statements.syncs_of_the_files(workspace, config)
    index = _the_index_stated(layout)
    _refuse_a_raster_the_index_did_not_sample(
        index, _the_rasters_named(workspace, config)
    )
    _refuse_a_source_the_index_is_not_of(
        index, dict.fromkeys(kinds, statements.source_state(syncs))
    )
    return syncs


def _kinds_asked(only: Collection[str] | None) -> list[str]:
    """Give the kinds of extraction asked for, in the order they run.

    Parameters
    ----------
    only : Collection[str] or None
        The kinds asked for, from ``EXTRACT_KINDS``. None or empty asks for
        them all.

    Returns
    -------
    list[str]
        The kinds, in the order of ``EXTRACT_KINDS``.

    Raises
    ------
    ValueError
        If ``only`` names a kind that does not exist.
    """
    wanted = set(only or EXTRACT_KINDS)
    unknown = sorted(wanted - set(EXTRACT_KINDS))
    if unknown:
        raise ValueError(
            f"unknown kind of extraction {unknown[0]!r}; "
            f"expected one of {', '.join(EXTRACT_KINDS)}"
        )
    return [kind for kind in EXTRACT_KINDS if kind in wanted]


def _stage_parameters(config: RunConfig) -> dict[str, Any]:
    """Read the parameters of the kinds of extraction that take some.

    They are read before anything is cleared, so that a parameter that is
    missing or unknown stops the extraction before it removes any result.

    Parameters
    ----------
    config : RunConfig
        The configuration.

    Returns
    -------
    dict[str, Any]
        The parameters of each kind that takes some, by its kind: ``cpt``,
        ``spt`` and ``velocity``. The dilatometer stage takes none.

    Raises
    ------
    ConfigError
        If a parameter is missing or unknown.
    """
    return {
        "cpt": parameters.cpt_parameters(config.parameters),
        "spt": parameters.borehole_parameters(config.parameters),
        "velocity": parameters.velocity_parameters(config.parameters),
    }


def _extract_kind(
    layout: Layout,
    source_dir: Path,
    kind: str,
    parameters_of: Mapping[str, Any],
    workers: int | None,
) -> None:
    """Run one kind of extraction: its stage, with the places of the layout.

    It neither clears what an earlier run left nor states what the results
    were made from: the caller does both (:func:`_stating`).

    Parameters
    ----------
    layout : Layout
        The places of the files: the record index that is read, and where
        the results go.
    source_dir : Path
        The folder of source files, one sub-folder for each record.
    kind : str
        The kind of extraction, one of ``EXTRACT_KINDS``.
    parameters_of : Mapping[str, Any]
        The parameters of each kind, as :func:`_stage_parameters` gives them.
    workers : int or None
        The number of worker processes. None leaves the stage its own
        default.

    Raises
    ------
    ValueError
        If ``kind`` is not one of ``EXTRACT_KINDS``: nothing is run.
    """
    worker_option = {} if workers is None else {"workers": workers}
    if kind == "cpt":
        from geotech_extract.cpt.run import extract_cpt_soundings

        extract_cpt_soundings(
            layout.record_index,
            source_dir,
            layout.cpt_trace_dir,
            layout.failed_cpt_trace_dir,
            layout.cpt_sheets,
            layout.supplemental_values,
            layout.supplemental_findings,
            layout.supplemental_record_values,
            layout.supplemental_unread,
            parameters_of["cpt"],
            **worker_option,
        )

    elif kind == "spt":
        from geotech_extract.borehole.run import mine_boreholes

        mine_boreholes(
            layout.record_index,
            source_dir,
            layout.spt_results_dir,
            layout.spt_ags_log,
            layout.spt_ags_warnings_dir,
            layout.spt_ags_groundwater,
            layout.spt_ags_increments,
            layout.spt_pdf_pages,
            parameters_of["spt"],
            **worker_option,
        )
        layout.spt_results_complete.write_text("the borehole stage ended\n")

    elif kind == "velocity":
        from geotech_extract.velocity.run import extract_velocity_profiles

        extract_velocity_profiles(
            layout.record_index,
            source_dir,
            layout.velocity_columns,
            layout.velocity_measurements,
            parameters_of["velocity"],
            **worker_option,
        )

    elif kind == "dilatometer":
        from geotech_extract.dilatometer import run as dilatometer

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

    else:
        raise ValueError(
            f"no kind of extraction is named {kind!r}: the kinds are"
            f" {', '.join(EXTRACT_KINDS)}"
        )


def extract_chosen_records(
    workspace: Workspace,
    config: RunConfig,
    records: Collection[int],
    to: Path,
    only: Collection[str] | None = None,
    workers: int | None = None,
) -> None:
    """Extract chosen records only, into a folder of their own.

    It is for trying a change of the code on a few records: in minutes,
    where the whole extraction takes hours. ``gex compare`` then compares
    their results with the workspace's. Each stage reads an index of the
    chosen records alone, so a record's results are those of the whole
    extraction only because no stage lets a record's results depend on the
    other records it reads (``tests/test_results_of_each_record.py``).

    The folder is laid out as a workspace (:class:`Layout`), and gets:

    - ``results/record_index.csv.gz``: the rows of the chosen records in the
      workspace's index, each cell as it is written there.
    - The results of each kind of extraction asked for.
    - ``results/chosen_records.json`` (``result_files.CHOSEN_RECORDS``):
      which records and kinds, from which index and code, and when. It is
      written first, with ``ended_at`` null, and again when the last kind
      ends.

    It gets no statement, no database and no ``config.toml``: it is not the
    results of every record, and ``gex build-db`` cannot take it. Nothing of
    the workspace is written.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose index and source files are read.
    config : RunConfig
        Its configuration.
    records : Collection[int]
        The NZGD ids of the chosen records; at least one.
    to : Path
        The folder that the results go into, as ``results/`` in it. It must
        not exist, be empty, or hold nothing but the ``results/`` of an
        earlier extraction of chosen records: everything in it is removed
        first.
    only : Collection[str] or None
        The kinds of extraction to run, from ``EXTRACT_KINDS``. None or
        empty runs them all, in the order of ``EXTRACT_KINDS``.
    workers : int or None
        The number of worker processes for the steps that take one. None
        leaves each step its own default.

    Raises
    ------
    ValueError
        If no record is given, or ``only`` names a kind that does not exist.
    ConfigError
        If a parameter of the extraction is missing or unknown, or
        ``context.models`` is not a table or names a raster that is not
        there.
    PipelineError
        Before anything is written: if ``to`` is the workspace or lies in
        its ``results/``, in the folder of the source files or under
        ``source.root``, or holds one of them or the registry of ids
        (:func:`_refuse_a_place_of_the_source`); if ``to`` holds anything
        that this command did not write
        (:func:`_refuse_a_folder_of_other_files`); if there is no record
        index, or a chosen record is not in it or has no folder of source
        files; or if the index is refused as :func:`extract` refuses it.
        After: if a kind of extraction stops (``ended_at`` stays null).
    """
    kinds = _kinds_asked(only)
    chosen_ids = sorted(set(records))
    if not chosen_ids:
        raise ValueError("no record was chosen to extract")
    layout = Layout(workspace)
    source_dir = source_files_dir(workspace, config)
    parameters_of = _stage_parameters(config)
    _refuse_a_place_of_the_source(workspace, config, source_dir, to)
    _refuse_a_folder_of_other_files(to)
    _require(layout.record_index, "the record index", "gex index")
    rows = _rows_of(layout.record_index, chosen_ids)
    for record in chosen_ids:
        if not (source_dir / str(record)).is_dir():
            raise PipelineError(
                f"record {record} has no folder of source files in {source_dir}:"
                " there is nothing of it to extract"
            )
    # What extract refuses of the index, in the same words.
    _check_extraction_source(layout, config, kinds)

    made = provenance.stamp()
    about: dict[str, Any] = {
        "records": chosen_ids,
        "kinds": kinds,
        "workspace": str(workspace.root.absolute()),
        "record_index_sha256": sha256_file(layout.record_index),
        "package_version": made.package_version,
        "git_commit": made.git_commit,
        "started_at": made.made_at,
        "ended_at": None,
    }
    chosen = Layout(Workspace(to))
    # The file of chosen records comes first, and stays while the rest of an
    # earlier chosen folder is removed: a run that stops at any point leaves
    # a folder that the next run takes. The checks above made sure that
    # results/ is a folder, not a link, and holds nothing but what this
    # command writes.
    chosen.workspace.results_dir.mkdir(parents=True, exist_ok=True)
    _write_chosen_records(chosen, about)
    _empty_a_chosen_folder(chosen)
    rows.to_csv(chosen.record_index, index=False)
    for kind in kinds:
        _clear(chosen, kind)
        _extract_kind(chosen, source_dir, kind, parameters_of, workers)
    about["ended_at"] = provenance.utc_now()
    _write_chosen_records(chosen, about)
    say(
        f"extracted the chosen records {', '.join(str(id) for id in chosen_ids)}"
        f" ({', '.join(kinds)}) into {chosen.workspace.results_dir};"
        f" gex compare {shlex.quote(str(workspace.root))} {shlex.quote(str(to))}"
        " compares them with the workspace's results"
    )


def _refuse_a_place_of_the_source(
    workspace: Workspace, config: RunConfig, source_dir: Path, to: Path
) -> None:
    """Refuse a folder for chosen records that is a place of the workspace or of the source.

    The paths are compared once resolved, so that ``..`` and symbolic
    links do not hide where a folder is.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration: ``source.root``, where it is set.
    source_dir : Path
        The folder of the source files.
    to : Path
        The folder asked for the results of the chosen records.

    Raises
    ------
    PipelineError
        If ``to`` cannot be followed to a folder, for a loop of links. If
        ``to`` is the workspace, or is or lies inside its ``results/``
        (a build would take the results with those of every record), the
        folder of the source files, or the folder ``source.root`` names
        (where only ``gex sync`` writes). Also if the workspace, the folder
        of the source files, the folder ``source.root`` names or the
        registry of ids that ``source.id_registry`` names lies inside
        ``to``: what is in ``to/results`` is removed first.
    """
    try:
        place = to.resolve()
    except (RuntimeError, OSError) as error:
        # Python 3.12 raises RuntimeError for a loop of links; later versions
        # raise OSError with errno ELOOP.
        if isinstance(error, OSError) and error.errno != errno.ELOOP:
            raise
        raise PipelineError(
            f"--to {to} cannot be followed to a folder: a link in it leads back to"
            " itself; give a new or empty folder"
        ) from error
    results = workspace.results_dir
    if place == workspace.root.resolve() or place.is_relative_to(results.resolve()):
        raise PipelineError(
            f"--to {to} is the workspace or is inside its results/ ({results}): the"
            " results of chosen records never go there, where a build would take"
            " them with the results of every record; give a folder elsewhere,"
            " outside the workspace's results/"
        )
    if place.is_relative_to(source_dir.resolve()):
        raise PipelineError(
            f"--to {to} is the folder of the source files or is inside it"
            f" ({source_dir}): the results of chosen records never go there, among"
            " the files that the stages read; give a folder elsewhere"
        )
    # Each place that --to must not hold, as the words name it.
    held = [
        ("the workspace", workspace.root),
        ("the folder of the source files", source_dir),
    ]
    if has_root(config):
        root = (workspace.root / config.source_options["root"]).resolve()
        if place.is_relative_to(root):
            raise PipelineError(
                f"--to {to} is the folder of source.root or is inside it ({root}):"
                " the results of chosen records never go there, where only gex sync"
                " writes; give a folder elsewhere"
            )
        held.append(("the folder of source.root", root))
    if "id_registry" in config.source_options:
        held.append(("the registry of ids", id_registry(workspace, config).resolve()))
    for what, path in held:
        if path.resolve().is_relative_to(place):
            raise PipelineError(
                f"--to {to} is or holds {what} ({path}): gex extract --record first"
                f" removes everything in {to / 'results'}, so it never takes such a"
                " folder; give a folder elsewhere"
            )


def _refuse_a_folder_of_other_files(to: Path) -> None:
    """Refuse a folder for chosen records that holds what this command did not write.

    A folder is taken when it does not exist, is empty, or holds nothing
    but a folder ``results`` with ``results/chosen_records.json`` in it, and
    nothing else directly in ``results/`` than what this command writes
    there (:func:`_names_of_a_chosen_folder`): the results of an earlier
    extraction of chosen records, which are removed and made anew. What is
    deeper in a folder of these names is this command's too. A ``results/``
    that is empty, or holds nothing but ``chosen_records.json`` under its
    temporary name, is taken too: a run killed before that file took its
    name leaves it so.

    Parameters
    ----------
    to : Path
        The folder asked for the results of the chosen records.

    Raises
    ------
    PipelineError
        If ``to`` is not a folder, holds anything else, or its ``results``
        is a symbolic link: a folder is never removed through a link. The
        words name the first name found, in the order of the alphabet, that
        this command did not write.
    """
    if not to.exists() and not to.is_symlink():
        return
    if not to.is_dir():
        raise PipelineError(f"--to {to} is not a folder: give a new or empty folder")
    held = sorted(entry.name for entry in to.iterdir())
    if not held:
        return
    other = [name for name in held if name != "results"]
    if other:
        raise PipelineError(
            f"--to {to} holds {other[0]}, which gex extract --record did not write:"
            " move it out, or give a new or empty folder"
        )
    results = to / "results"
    if results.is_symlink():
        raise PipelineError(
            f"--to {to} holds results/ as a link to another folder, which gex extract"
            " --record never removes: give a new or empty folder"
        )
    left = re.compile(rf"{re.escape(CHOSEN_RECORDS)}\.[0-9a-f]{{16}}\.part")
    if results.is_dir() and all(
        left.fullmatch(entry.name) and not entry.is_dir() for entry in results.iterdir()
    ):
        return
    if not (results / CHOSEN_RECORDS).is_file():
        raise PipelineError(
            f"--to {to} holds a results/ without {CHOSEN_RECORDS}, which gex extract"
            " --record did not write: move it out, or give a new or empty folder"
        )
    written = _names_of_a_chosen_folder(Layout(Workspace(to)))
    # A run killed while it wrote a file left it under its temporary name
    # (:func:`~geotech_extract.fileio.atomic_path`).
    its_own = re.compile(
        rf"(?:{'|'.join(re.escape(name) for name in sorted(written))})"
        r"(?:\.[0-9a-f]{16}\.part)?"
    )
    for name in sorted(entry.name for entry in results.iterdir()):
        if not its_own.fullmatch(name):
            raise PipelineError(
                f"--to {to} holds in results/ something that gex extract --record did"
                f" not write ({name}): move it out, or give a new or empty folder"
            )


def _names_of_a_chosen_folder(chosen: Layout) -> set[str]:
    """Give the names that this command writes directly in a chosen folder's ``results/``.

    They are taken from the places of the stages (:data:`_STAGES`), so a
    stage's new place is among them once it is named there.

    Parameters
    ----------
    chosen : Layout
        The places of the chosen folder's files.

    Returns
    -------
    set[str]
        The first part, under ``results/``, of the record index, of
        ``chosen_records.json`` and of each place of every stage.
    """
    results = chosen.workspace.results_dir
    places = [chosen.record_index, results / CHOSEN_RECORDS]
    for stage in _STAGES:
        named = [*stage.emptied, *stage.made, *stage.removed]
        named += [name for name, _ in stage.needed]
        places += [getattr(chosen, name) for name in named]
    return {place.relative_to(results).parts[0] for place in places}


def _empty_a_chosen_folder(chosen: Layout) -> None:
    """Remove everything in a chosen folder's ``results/`` but ``chosen_records.json``.

    :func:`_refuse_a_folder_of_other_files` made sure that this command
    wrote all of it. A link is removed, never what it points to.

    Parameters
    ----------
    chosen : Layout
        The places of the chosen folder's files.
    """
    for entry in chosen.workspace.results_dir.iterdir():
        if entry.name == CHOSEN_RECORDS:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _rows_of(index: Path, records: Sequence[int]) -> "pd.DataFrame":
    """Give the rows of some records of the record index, each cell as it is written.

    Parameters
    ----------
    index : Path
        The record index.
    records : Sequence[int]
        The NZGD ids of the records.

    Returns
    -------
    pd.DataFrame
        Their rows, in the order of the index, every cell the text of the
        file (an empty cell is empty text).

    Raises
    ------
    PipelineError
        If a record is not in the index; the first such is named.
    InputError
        If the index is empty or damaged
        (:func:`~geotech_extract.inputs.refusing_a_damaged_file`).
    """
    import pandas as pd

    from geotech_extract.files.records import MADE_AGAIN
    from geotech_extract.inputs import refusing_a_damaged_file

    # Every cell as text, as the index is written again for the chosen
    # records: so not through files.records.read_index.
    with refusing_a_damaged_file(index, MADE_AGAIN):
        rows = pd.read_csv(index, dtype=str, keep_default_na=False)
    named = set(rows["nzgd_id"])
    for record in records:
        if str(record) not in named:
            raise PipelineError(
                f"record {record} is not in the record index {index}: a chosen record"
                " is a record of the index"
            )
    return rows[rows["nzgd_id"].isin([str(record) for record in records])]


def _write_chosen_records(chosen: Layout, about: Mapping[str, Any]) -> None:
    """Write the file that says a folder holds the results of chosen records.

    Parameters
    ----------
    chosen : Layout
        The places of the folder's files.
    about : Mapping[str, Any]
        What the file holds (``result_files.CHOSEN_RECORDS``).
    """
    path = chosen.workspace.results_dir / CHOSEN_RECORDS
    with atomic_path(path) as temporary:
        temporary.write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")


@contextlib.contextmanager
def _stating(
    layout: Layout, config: RunConfig, syncs: Sequence[SourceLayout], kind: str
) -> Generator[None]:
    """Clear a kind of extraction, run it, and state what its results were made from if it ends.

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
        The kind of extraction. What an earlier run of it left is cleared
        first (:func:`_clear`), its statement with it.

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
    _clear(layout, kind)
    begun = statements.begin(layout.record_index, syncs)
    yield
    statements.end(
        begun,
        layout.record_index,
        layout.statement(kind),
        kind,
        _settings_of(config, kind),
    )


def _settings_of(config: RunConfig, kind: str) -> dict[str, Any]:
    """Give the settings that a kind of extraction is run with.

    Parameters
    ----------
    config : RunConfig
        The configuration.
    kind : str
        The kind of extraction.

    Returns
    -------
    dict[str, Any]
        Each section of ``config.parameters`` that the kind is run with
        (:attr:`_Stage.settings`), by its name; None for a section that the
        configuration does not hold.
    """
    return {
        section: config.parameters.get(section) for section in _STAGE[kind].settings
    }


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
        The kinds owed.

    Returns
    -------
    str
        ``gex extract <workspace>`` where every kind is owed, else the same
        with an ``--only`` for each, in the order the kinds run.
    """
    owed = set(kinds)
    if owed >= set(EXTRACT_KINDS):
        return "gex extract <workspace>"
    return " ".join(
        [
            "gex extract <workspace>",
            *(f"--only {kind}" for kind in EXTRACT_KINDS if kind in owed),
        ]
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
        order of the models: the raster of two models once. Empty where the
        table names none.

    Raises
    ------
    ConfigError
        If ``context.models`` is not a table, or names a raster that is not
        there.
    """
    models = _models_table(workspace, config, required=False)
    rasters = {
        key: path_setting(models, key, f"context.models.{key}", workspace)
        for key in _MODEL_KEYS
        if key in models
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
    for key, path in rasters.items():
        sampled = of_the_index["rasters"].get(key)
        if sampled is None or sampled.get("sha256") != sha256_file(path):
            raise PipelineError(
                f"the raster of context.models.{key} is not the file that `gex index`"
                " sampled for the record index (their SHA-256 differ): run"
                " `gex index`, then `gex extract`"
            )


def _the_index_stated(layout: Layout) -> dict[str, Any]:
    """Read the statement of the record index, refused where there is none of it.

    Parameters
    ----------
    layout : Layout
        The places of the workspace's files.

    Returns
    -------
    dict[str, Any]
        The statement; its ``record_index_sha256`` is the SHA-256 of the
        index there.

    Raises
    ------
    PipelineError
        If there is no statement of the index there, or it is of another
        index; the words say to index and extract again.
    """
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
    return of_the_index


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
    of_another_sync = []
    for kind, source in sources.items():
        if any(sync["sync"] not in catalog_of for sync in source):
            of_another_sync.append(kind)
    if of_another_sync:
        raise PipelineError(
            "the record index was made from the catalog of another sync than the one"
            f" whose mirror {_stages_named(of_another_sync)} read, or the sync was"
            " moved since: run `gex index`, then `gex extract`"
        )
    of_another_run = []
    for kind, source in sources.items():
        if any(sync["last_run"] != catalog_of[sync["sync"]] for sync in source):
            of_another_run.append(kind)
    if of_another_run:
        raise PipelineError(
            "the record index was made from the catalog of another run of the sync"
            f" than the one whose mirror {_stages_named(of_another_run)} read: run"
            " `gex index`, then `gex extract`"
        )


def _refuse_stages_of_other_sources(
    of_the_index: Mapping[str, Any], of_the_stages: Mapping[str, Mapping[str, Any]]
) -> None:
    """Refuse stages that read another source than the index, or than each other.

    Nothing is written. Only ``gex index`` or ``gex extract`` cures these, so
    they are refused before any cause that extracting some stages again
    cures.

    Each stage is checked against the index first. Then the stages are
    checked against each other twice: by the syncs they read, their
    folders alone; then by the whole source, with the run of each sync.
    Stages that read the same syncs, but before and after a run of the
    sync ended, pass the first check and are refused by the second.

    Parameters
    ----------
    of_the_index : Mapping[str, Any]
        The statement of the index.
    of_the_stages : Mapping[str, Mapping[str, Any]]
        The statement of each stage that has one, by its kind.

    Raises
    ------
    PipelineError
        If a stage read the files of another sync than the index names, or of
        another run of it (:func:`_refuse_a_source_the_index_is_not_of`); or
        if the stages read the files of different syncs, or of different
        states of the source.
    """
    _refuse_a_source_the_index_is_not_of(
        of_the_index, {kind: each["source"] for kind, each in of_the_stages.items()}
    )
    syncs_of_the_stages = {
        tuple(sorted(sync["sync"] for sync in each["source"]))
        for each in of_the_stages.values()
    }
    if len(syncs_of_the_stages) > 1:
        raise PipelineError(
            f"the results of {_stages_named(EXTRACT_KINDS)} were extracted from the"
            " files of different syncs, or of a sync that was moved between them:"
            " run `gex extract <workspace>`"
        )
    if len({canonical_json(each["source"]) for each in of_the_stages.values()}) > 1:
        raise PipelineError(
            f"the results of {_stages_named(EXTRACT_KINDS)} were extracted from"
            " different states of the source files (a run of the sync ended between"
            " them): run `gex extract <workspace>`"
        )


@dataclass(frozen=True)
class _Owed:
    """A cause for which a build is refused, which extracting some stages again cures.

    Parameters
    ----------
    kinds : list[str]
        The kinds of extraction it owes.
    before : str
        The words before the command that cures it, where it is named first.
    after : str
        The words after that command, where it is named first.
    clause : str
        The words that name it after the first.
    """

    kinds: list[str]
    before: str
    after: str
    clause: str


def _owed_without_a_statement(
    layout: Layout, stated: Mapping[str, Mapping[str, Any] | None]
) -> _Owed | None:
    """Give what is owed for the stages that have no statement, if any.

    Parameters
    ----------
    layout : Layout
        Where the workspace's results are.
    stated : Mapping[str, Mapping[str, Any] | None]
        The statement of each stage, by its kind; None where it has none.

    Returns
    -------
    _Owed | None
        What extracting the stages without a statement again cures; None if
        every stage has its statement.
    """
    missing = [kind for kind, each in stated.items() if each is None]
    if not missing:
        return None
    named = _stages_named(missing)
    folder = layout.statement(missing[0]).parent
    return _Owed(
        kinds=missing,
        before=(
            f"there is no statement of what the results of {named} were"
            f" made from, in {folder}: the stage stopped before it ended, or"
            " was run by an earlier version of gex; run `"
        ),
        after="`",
        clause=f"{named}, which have no statement",
    )


def _owed_of_another_index(
    layout: Layout,
    of_the_index: Mapping[str, Any],
    of_the_stages: Mapping[str, Mapping[str, Any]],
) -> _Owed | None:
    """Give what is owed for the stages that read another record index, if any.

    Parameters
    ----------
    layout : Layout
        Where the workspace's results are.
    of_the_index : Mapping[str, Any]
        The statement of the index.
    of_the_stages : Mapping[str, Mapping[str, Any]]
        The statement of each stage that has one, by its kind.

    Returns
    -------
    _Owed | None
        What extracting those stages again cures; None if every stage read
        the record index that is there, by its SHA-256.
    """
    of_another_index = [
        kind
        for kind, each in of_the_stages.items()
        if each["record_index_sha256"] != of_the_index["record_index_sha256"]
    ]
    if not of_another_index:
        return None
    named = _stages_named(of_another_index)
    index = layout.record_index
    return _Owed(
        kinds=of_another_index,
        before=(
            f"the results of {named} were extracted from another record"
            f" index than the one at {index} (it was made again since): run `"
        ),
        after="`",
        clause=(
            f"{named}, extracted from another record index than the one at {index}"
        ),
    )


def _owed_of_other_settings(
    config: RunConfig, of_the_stages: Mapping[str, Mapping[str, Any]]
) -> _Owed | None:
    """Give what is owed for the stages run with other settings than now, if any.

    The settings are named by their keys, never their values.

    Parameters
    ----------
    config : RunConfig
        The configuration now.
    of_the_stages : Mapping[str, Mapping[str, Any]]
        The statement of each stage that has one, by its kind.

    Returns
    -------
    _Owed | None
        What extracting those stages again cures; None if every stage was run
        with the settings of the configuration now.
    """
    changed = {
        kind: statements.changed_settings(
            each["parameters"], _settings_of(config, kind), "parameters"
        )
        for kind, each in of_the_stages.items()
    }
    run_with_others = [kind for kind, names in changed.items() if names]
    if not run_with_others:
        return None
    named = _stages_named(run_with_others)
    were = "were" if len(run_with_others) > 1 else "was"
    settings = ", ".join(sorted({name for each in changed.values() for name in each}))
    return _Owed(
        kinds=run_with_others,
        before=(
            f"{named} {were} run with other settings than those of the"
            f" configuration now ({settings}): run `"
        ),
        after="` to extract with these, or set them back",
        clause=(
            f"{named}, run with other settings than those of the"
            f" configuration now ({settings})"
        ),
    )


def _refuse_owed(owed: Sequence[_Owed]) -> None:
    """Refuse a build for what is owed, with one command that cures it all.

    The first cause is named in words around the command; the others follow
    it, joined by "; and ".

    Parameters
    ----------
    owed : Sequence[_Owed]
        Each cause, in the order it is to be named.

    Raises
    ------
    PipelineError
        If anything is owed.
    """
    if not owed:
        return
    command = _extract_command([kind for each in owed for kind in each.kinds])
    first, *others = owed
    words = f"{first.before}{command}{first.after}"
    if others:
        words += ". The same command extracts again " + "; and ".join(
            each.clause for each in others
        )
    raise PipelineError(words)


def _made_together(
    workspace: Workspace, config: RunConfig, rasters: Mapping[str, Path]
) -> list[str]:
    """Refuse results that were not made together, as their statements say.

    Nothing is written. The checks run in this order, and the first that
    fails refuses the build:

    1. The index has a statement of itself (:func:`_the_index_stated`). It
       has none where an earlier version made it, where ``gex index`` did
       not end, or where the statement is of another index.
    2. Each raster named now is the file, by its SHA-256, that the index
       sampled (:func:`_refuse_a_raster_the_index_did_not_sample`).
    3. Every stage read the source that the index was made from, and the
       same source as the other stages: the files of the same sync, not
       moved since, at the same run of it
       (:func:`_refuse_stages_of_other_sources`). These owe ``gex index``
       or ``gex extract``.
    4. Then every cause that extracting some stages again cures is named
       in one refusal, the first in words and the others after it, with
       one command that cures them all (:func:`_refuse_owed`):

       - a stage has no statement: it did not end, or an earlier version
         ran it (:func:`_owed_without_a_statement`);
       - a stage read another record index than the one there
         (:func:`_owed_of_another_index`);
       - a stage was run with other settings than the configuration's now,
         named by their keys, never their values
         (:func:`_owed_of_other_settings`).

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
    layout = Layout(workspace)
    of_the_index = _the_index_stated(layout)
    _refuse_a_raster_the_index_did_not_sample(of_the_index, rasters)

    stated = {
        kind: statements.read(layout.statement(kind), statements.OF_A_STAGE)
        for kind in EXTRACT_KINDS
    }
    of_the_stages = {kind: each for kind, each in stated.items() if each is not None}
    # What only indexing and extracting again cures comes first.
    _refuse_stages_of_other_sources(of_the_index, of_the_stages)
    # Then what extracting some stages again cures: every cause is named, and
    # one command that cures them all, so that it leads to a build.
    owed: list[_Owed] = []
    without_a_statement = _owed_without_a_statement(layout, stated)
    if without_a_statement is not None:
        owed.append(without_a_statement)
    of_another_index = _owed_of_another_index(layout, of_the_index, of_the_stages)
    if of_another_index is not None:
        owed.append(of_another_index)
    of_other_settings = _owed_of_other_settings(config, of_the_stages)
    if of_other_settings is not None:
        owed.append(of_other_settings)
    _refuse_owed(owed)
    return [
        of_the_index["git_commit"],
        *(each["git_commit"] for each in of_the_stages.values()),
    ]


def _require_the_results(layout: Layout) -> None:
    """Refuse a build where a result it needs is not there.

    Nothing is read or written. The record index is looked for first, then
    what each stage must leave, in the order of the stages.

    Parameters
    ----------
    layout : Layout
        Where the workspace's results are.

    Raises
    ------
    PipelineError
        If a result is not there: the words name the first one missing, and
        the command that makes it (:attr:`_Stage.owed`).
    """
    _require(layout.record_index, "the record index", "gex index")
    for stage in _STAGES:
        for name, what in stage.needed:
            _require(getattr(layout, name), what, stage.owed)


def _build_info(
    layout: Layout, config: RunConfig, stated: Sequence[str]
) -> "schema.BuildInfo":
    """Make the record of a build: its id, its time, its code and what it read.

    The time and the commit are stamped now, so a build calls this only
    once its results and its registry have passed their checks: a refused
    build makes nothing.

    Parameters
    ----------
    layout : Layout
        Where the workspace's results are.
    config : RunConfig
        Its configuration: the name of the source, and the parameters the
        stages were run with.
    stated : Sequence[str]
        The commit each statement names (:func:`_made_together`).

    Returns
    -------
    schema.BuildInfo
        The row of ``build_info``. Its ``git_commit`` is marked
        ``(results not made by this commit)`` where a statement names
        other code.
    """
    from geotech_extract.db import schema

    made = provenance.stamp()
    # Results made by other code are built, as a rebuild after a fix to one
    # stage is; but the build must not then claim to be the commit's alone.
    git_commit = (
        provenance.with_mark(made.git_commit, provenance.OTHER_RESULTS)
        if any(provenance.of_other_code(each, made.git_commit) for each in stated)
        else made.git_commit
    )
    # What the extraction was run with: each section of the parameters that
    # a stage is run with. Curation records its own settings with its run.
    run_with = {}
    for stage in _STAGES:
        for section in stage.settings:
            if section in config.parameters:
                run_with[section] = config.parameters[section]
    return schema.BuildInfo(
        build_id=f"{made.made_at}-{made.git_commit[:7]}",
        package_version=made.package_version,
        git_commit=git_commit,
        built_at=made.made_at,
        catalog=(
            f"{layout.record_index.name} sha256:{sha256_file(layout.record_index)}"
        ),
        settings=canonical_json({"source": config.source, "parameters": run_with}),
    )


def _assemble_as_extracted(
    workspace: Workspace,
    config: RunConfig,
    registry: Path,
    info: "schema.BuildInfo",
    *,
    first_build: bool,
    allow_mass_retirement: bool,
) -> "assemble.Summary":
    """Assemble the as-extracted database, holding the registry of ids.

    A refusal of the assembly becomes one line, which names the command
    that mends it where there is one.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration: the name of the source, and the place of the
        registry.
    registry : Path
        The file of the registry of ids (:func:`checked_registry`).
    info : schema.BuildInfo
        The record of the build (:func:`_build_info`).
    first_build : bool
        Whether this is said to be the first build.
    allow_mass_retirement : bool
        Whether the build may retire more than one in twenty of the ids of a
        kind.

    Returns
    -------
    assemble.Summary
        What the as-extracted database holds.

    Raises
    ------
    PipelineError
        If the registry or the assembly refuses the build, or a result is one
        that a build cannot use. The database and the registry that were
        there stay.
    LockHeldError
        If another command holds the registry.
    """
    from geotech_extract.db import assemble
    from geotech_extract.db.registry import RegistryError
    from geotech_extract.inputs import InputError

    layout = Layout(workspace)
    # The order of the excepts below matters: RegistryDisagreesError is a
    # RegistryError, and MassRetirementError a BuildError, so each comes
    # before the one it is a kind of, which would word it otherwise (a mass
    # retirement would not name the option that lets it through).
    try:
        # A registry of 0 bytes may be one that another command, holding the
        # lock, is beginning: it is judged only under the lock, when the
        # assembly reads it. Any other is judged now, by which files exist.
        if not being_begun(registry):
            assemble.refuse_to_number(layout.as_extracted_db, registry, first_build)
        # The assembly reads the registry first and writes it last.
        with holding_the_registry(workspace, config, registry, BUILD_COMMAND):
            return assemble.build(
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
        # The first words of each message come from db/assemble.py; the
        # commands that mend it are added here. Only where the registry is
        # missing or behind is making it again a remedy. NoRegistryYetError,
        # where there is neither a registry nor a database, is one of them
        # (a RestorableRegistryError), so it is asked about first: this
        # workspace has no database to make the registry from, so the
        # registry is made again in the workspace of the last build, as the
        # recipe says. Only there may the build be the first: that is named
        # last.
        if isinstance(error, assemble.NoRegistryYetError):
            words = f"{error}." + (
                " To make the registry again from the as-extracted database of "
                "the last build: `gex restore-registry <workspace of the last "
                "build>`, the last workspace where `gex build-db` ended with "
                "this registry (not this one, which has no as-extracted "
                "database). Only where no registry was ever made for these "
                "data (the practice workspace, a new set of data, or the first "
                "build of part of NZGD with a new registry of its own, set "
                "under `id_registry` before it; never a copy of the shared "
                "registry): `gex build-db <workspace> --first-build`."
            )
        elif isinstance(error, assemble.RestorableRegistryError):
            words = f"{error}: `gex restore-registry <workspace>`."
        else:
            words = f"{error}."
        raise PipelineError(words) from error
    except assemble.MassRetirementError as error:
        raise PipelineError(
            f"{error}: `gex build-db <workspace> --allow-mass-retirement`."
        ) from error
    except assemble.BuildError as error:
        raise PipelineError(str(error)) from error
    except InputError as error:
        # What the loaders refuse: results written by an earlier version,
        # a result file that is damaged (empty, or not a whole gzip, CSV or
        # parquet file), a result of a record that the index does not hold,
        # a record that the index describes in a way that is not known. Any
        # other error is a fault and keeps its traceback.
        raise PipelineError(f"the databases were not built: {error}") from error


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
    first fails. What a build killed outright left of the two under their
    temporary names (:func:`~geotech_extract.fileio.leftovers_of`) is
    removed once the checks of the results, the rasters and the place of
    the registry have passed, and before the registry is read.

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
        Whether this is the first build that gives ids with the registry of
        ids that the configuration names (at the place
        :func:`~geotech_extract.source_places.id_registry` names): no registry
        was ever made for these data, and this build begins it. Every later
        build needs that registry, and is refused without it: it would give
        every record and reading another id.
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
        Each part says when, in its own Raises:

        - a result is missing (:func:`_require_the_results`), or the
          results were not made together (:func:`_made_together`): no
          database is begun, and nothing is written;
        - the workspace's own registry is there and another is in use, or
          this account cannot write the registry
          (:func:`~geotech_extract.registry_place.checked_registry`);
        - the registry or the assembly refuses the build, a result is one
          that a build cannot use, or the lock of the registry cannot be
          made or opened (:func:`_assemble_as_extracted`).

        The databases and the registry that were there stay.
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
    _require_the_results(layout)

    from geotech_extract.db import site_context
    from geotech_extract.files.records import read_index

    rasters_by_setting = _the_rasters_named(workspace, config)
    rasters_by_model = {
        model.name: rasters_by_setting[model.raster]
        for model in shape.MODELS
        if model.raster in rasters_by_setting
    }
    commits_stated = _made_together(workspace, config, rasters_by_setting)
    # Before the index's hash and the build's record are made: a refused
    # build makes nothing.
    registry = checked_registry(workspace, config, BUILD_COMMAND)
    # What a build killed outright left of its own databases, under their
    # temporary names, goes: nothing else removes it, and on the real data
    # it is gigabytes. The workspace's lock keeps out any other command that
    # writes them.
    for database in (layout.as_extracted_db, layout.site_context_db):
        for path in leftovers_of(database):
            path.unlink(missing_ok=True)

    info = _build_info(layout, config, commits_stated)
    summary = _assemble_as_extracted(
        workspace,
        config,
        registry,
        info,
        first_build=first_build,
        allow_mass_retirement=allow_mass_retirement,
    )
    say(f"{layout.as_extracted_db.name}: {summary}")
    rows = site_context.build(
        layout.site_context_db,
        read_index(layout.record_index, empty_only=True),
        summary.refs,
        rasters_by_model,
        info,
    )
    say(f"{layout.site_context_db.name}: {rows}")
    say(
        f"{registry.resolve()}: the registry of ids that this build numbered "
        f"with, which holds {_ids_in(layout.as_extracted_db)} ids after this build"
    )


def _ids_in(database: Path) -> int:
    """Count the ids of the copy of the registry of ids that a database holds.

    Parameters
    ----------
    database : Path
        A database that a build made. It is opened read-only.

    Returns
    -------
    int
        The rows of its table ``id_registry``: every id that the registry
        held when the build ended.
    """
    connection = connect_read_only(database)
    try:
        (count,) = connection.execute("SELECT count(*) FROM id_registry").fetchone()
    finally:
        connection.close()
    return count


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

    from geotech_extract.curate import run

    try:
        # Curation records when it ran itself: only the code is handed on.
        run.curate(
            layout.as_extracted_db,
            layout.curated_db,
            layout.curation_reports_dir,
            settings,
            geotech_extract.__version__,
            provenance.code_commit(),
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

    from geotech_extract.vs30 import run, store

    site_context = layout.site_context_db if layout.site_context_db.exists() else None
    if site_context is None:
        say(
            f"no site context at {layout.site_context_db}: no record has a modelled "
            "depth of the water"
        )
    made = provenance.stamp()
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
        # count(*) gives one row, of one value.
        estimated = connection.execute(
            "SELECT count(*) FROM vs30_estimate WHERE outcome = 'estimated'"
        ).fetchone()[0]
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
        path, the build whose database it was made from and how many ids it
        holds, and says that the ids of a later build are not in it.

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
    if not layout.as_extracted_db.is_file():
        # Not the words of _require: gex build-db, run here first, would
        # number afresh or lead to --first-build.
        raise PipelineError(
            f"there is no as-extracted database at {layout.as_extracted_db} to "
            "make the registry from. Give the workspace of the last build made "
            f"with this registry: `{RESTORE_COMMAND} <workspace of the last "
            "build>`. Do not run `gex build-db` here first (read The registry "
            "of ids is missing, in docs/tasks/run-a-sync-and-a-build.md)."
        )
    registry = checked_registry(workspace, config, RESTORE_COMMAND)

    from geotech_extract.db import schema
    from geotech_extract.db.registry import Registry

    with holding_the_registry(workspace, config, registry, RESTORE_COMMAND):
        if registry.exists():
            raise PipelineError(
                f"a registry of ids is already at {registry}; a registry is "
                "never written over. If `gex build-db` said that it is behind "
                "the database, read that entry of "
                "docs/tasks/run-a-sync-and-a-build.md first; else there is "
                "nothing to make again"
            )
        registry.parent.mkdir(parents=True, exist_ok=True)
        ids = len(Registry.restore(registry, layout.as_extracted_db).rows())
    build = schema.read_build_info(layout.as_extracted_db).build_id
    say(
        f"{registry.resolve()}: made again from {layout.as_extracted_db.name}, the "
        f"database of build {build}, with its {ids} ids. It lacks the ids of any "
        "later build made with this registry: if there was one, read The registry "
        "of ids is missing, in docs/tasks/run-a-sync-and-a-build.md."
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
