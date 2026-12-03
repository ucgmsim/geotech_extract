"""The ``gex`` command."""

import contextlib
import enum
import functools
import re
import signal
import sqlite3
import sys
import traceback
from collections.abc import Callable, Generator
from pathlib import Path
from types import FrameType, TracebackType
from typing import Annotated, NoReturn

import typer

import geotech_extract
from geotech_extract import pipeline
from geotech_extract.config import ConfigError, RunConfig, load_config, load_defaults
from geotech_extract.credentials import MissingSecretError, redact
from geotech_extract.fileio import atomic_path
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.logs import configure_logging
from geotech_extract.parameters import vs30_parameters
from geotech_extract.sync import adopt, reading
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import made_private, source_layout
from geotech_extract.sync.store import StoreError
from geotech_extract.sync.transport import TransportError
from geotech_extract.workspace import Workspace, WorkspaceLockedError

_SUMMARY = "Extract, standardise and curate geotechnical investigation data."
_SOURCE_NAME = re.compile(r"[A-Za-z0-9_.-]+")
_STARTER_CONFIG = """\
# geotech_extract run configuration.
#
# Secrets never go in this file. The NZGD source reads its API key from the
# NZGD_API_KEY environment variable.

[source]
name = "{source}"
"""

# Typer's own exception rendering can print local variables, which may hold
# a secret, so it is switched off; `run` installs a redacting hook instead.
app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help=_SUMMARY,
    pretty_exceptions_enable=False,
)


def _print_version(requested: bool) -> None:
    """Print the package version and stop, if the option was given.

    Parameters
    ----------
    requested : bool
        Whether ``--version`` was passed.

    Raises
    ------
    typer.Exit
        After printing the version.
    """
    if requested:
        typer.echo(geotech_extract.__version__)
        raise typer.Exit


def _check_source_name(source: str) -> str:
    """Refuse a data source name that could not be written to a TOML file.

    Parameters
    ----------
    source : str
        The name given on the command line.

    Returns
    -------
    str
        The name, unchanged.

    Raises
    ------
    typer.BadParameter
        If the name has characters other than letters, digits, ``_``, ``.``
        and ``-``.
    """
    if not _SOURCE_NAME.fullmatch(source):
        raise typer.BadParameter(
            "a source name may only contain letters, digits, '_', '.' and '-'"
        )
    return source


@app.callback(help=_SUMMARY)
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Handle the options that apply to every sub-command.

    Parameters
    ----------
    version : bool
        Print the package version and exit.
    """


@app.command(
    help="Create a workspace directory and, if it has none, a starter configuration."
)
def init(
    workspace: Annotated[
        Path, typer.Argument(help="The workspace directory to create or complete.")
    ],
    source: Annotated[
        str,
        typer.Option(
            "--source",
            callback=_check_source_name,
            help="The data source to name in a new configuration file.",
        ),
    ] = "local",
) -> None:
    """Create a workspace directory and, if it has none, a starter configuration.

    An existing configuration file is never modified.

    Parameters
    ----------
    workspace : Path
        The workspace directory to create or complete.
    source : str
        The data source to name in a new configuration file.
    """
    target = Workspace(workspace)
    target.create()
    if target.config_path.exists():
        typer.echo(f"Kept the existing configuration at {target.config_path}")
        return
    with atomic_path(target.config_path) as temporary_path:
        temporary_path.write_text(
            _STARTER_CONFIG.format(source=source), encoding="utf-8"
        )
    typer.echo(f"Wrote a starter configuration to {target.config_path}")


class ExtractKind(enum.StrEnum):
    """The kinds of extraction that ``gex extract --only`` accepts."""

    cpt_traces = "cpt-traces"
    cpt_supplemental = "cpt-supplemental"
    spt = "spt"
    velocity = "velocity"
    dilatometer = "dilatometer"


WorkspaceArgument = Annotated[
    Path, typer.Argument(help="The workspace directory, as made by `gex init`.")
]


def _fail(error: BaseException) -> NoReturn:
    """End a command with one redacted line on standard error, and status 1.

    Parameters
    ----------
    error : BaseException
        What stopped the command; its words, on one line, follow ``Error:``.

    Raises
    ------
    typer.Exit
        Always, with status 1.
    """
    text = " ".join(redact(f"Error: {error}").splitlines())
    typer.echo(text, err=True)
    raise typer.Exit(code=1) from error


_SYNC_FAILURES = (
    ConfigError,
    LockHeldError,
    MissingSecretError,
    SyncStop,
    StoreError,
    TransportError,
    OSError,
    sqlite3.Error,
)
"""What ends a ``gex sync`` command with one line: a stop of the sync (an
unstorable name among them), the configuration, the lock, the key, the store,
the network, the filesystem or SQLite."""


@contextlib.contextmanager
def _sync_errors() -> Generator[None]:
    """End a ``gex sync`` command that cannot go on with one redacted line.

    Every ``gex sync`` command runs in this block. ``KeyboardInterrupt`` and
    ``SystemExit`` pass through it.

    Yields
    ------
    None
        Control, for the command's work.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...`` on standard error, if
        the work raised one of :data:`_SYNC_FAILURES`.
    """
    try:
        yield
    except _SYNC_FAILURES as error:
        _fail(error)


def _run_step(
    workspace: Path,
    step: Callable[[Workspace, RunConfig], None],
    *,
    reads_source: bool = False,
) -> None:
    """Run one pipeline step on a workspace, holding the workspace's lock.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    step : Callable[[Workspace, RunConfig], None]
        The step, called with the workspace and its configuration.
    reads_source : bool
        True if the step reads the source's files: when they are a sync's
        mirror, the mirror under ``source.root``
        (:func:`pipeline.reads_the_mirror`) or a folder named ``mirror``
        beside a ``state/lock`` (:func:`~geotech_extract.sync.reading.sync_of`),
        that sync's lock is held shared around the step, so that a sync
        cannot move files under it, and the step is refused while a run of
        that sync is half applied
        (:func:`~geotech_extract.sync.reading.refuse_half_applied`). Files
        elsewhere are not locked.

    Raises
    ------
    typer.Exit
        With status 1, after printing a one-line message, if the
        configuration is missing or invalid, the folder of the source's
        files cannot be found, another run holds the workspace, the source
        or its registry of ids, the source's state folder or lock cannot be
        made or opened, a run of the sync read is half applied, or the step
        cannot do its work.
    """
    target = Workspace(workspace)
    try:
        config = load_config(target.config_path)
        with target.lock(), contextlib.ExitStack() as stack:
            if reads_source:
                by_root = (
                    source_layout(target, config)
                    if pipeline.reads_the_mirror(target, config)
                    else None
                )
                files = pipeline.source_files_dir(target, config)
                for layout in reading.syncs_read(files, by_root):
                    try:
                        layout.state.mkdir(parents=True, exist_ok=True)
                        stack.enter_context(
                            hold(
                                layout.lock,
                                shared=True,
                                holder=f"gex extract {workspace}",
                            )
                        )
                    except OSError as error:
                        _fail(error)
                    reading.refuse_half_applied(layout)
            step(target, config)
    except (
        ConfigError,
        WorkspaceLockedError,
        LockHeldError,
        pipeline.PipelineError,
        SyncStop,
    ) as error:
        typer.echo(redact(f"Error: {error}"), err=True)
        raise typer.Exit(code=1) from error


@app.command(help="Build the record index from the data source's catalog of records.")
def index(
    workspace: WorkspaceArgument,
    new_location_assignments: Annotated[
        bool,
        typer.Option(
            "--new-location-assignments",
            help="Start this workspace's location assignments, classifying every "
            "record from the boundary files. Needed for the first build in a "
            "workspace that was not given the assignments of an earlier one.",
        ),
    ] = False,
) -> None:
    """Build the record index from the data source's catalog of records.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    new_location_assignments : bool
        Start the workspace's location assignments afresh.
    """
    _run_step(
        workspace,
        functools.partial(
            pipeline.build_index, new_location_assignments=new_location_assignments
        ),
    )


@app.command(
    help="Extract CPT traces, CPT supplemental values, borehole data, "
    "velocity profiles and dilatometer tests from the source files."
)
def extract(
    workspace: WorkspaceArgument,
    only: Annotated[
        list[ExtractKind] | None,
        typer.Option(
            "--only",
            help="Run only this kind of extraction. May be given more than once.",
        ),
    ] = None,
    workers: Annotated[
        int | None,
        typer.Option(
            "--workers",
            min=1,
            help="The number of worker processes. Each step has its own default.",
        ),
    ] = None,
) -> None:
    """Extract data from the source files of every record in the index.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    only : list[ExtractKind] or None
        The kinds of extraction to run; all of them if none is given.
    workers : int or None
        The number of worker processes; each step's own default if not
        given.
    """
    _run_step(
        workspace,
        functools.partial(
            pipeline.extract,
            only=[kind.value for kind in only or []],
            workers=workers,
        ),
        reads_source=True,
    )


@app.command(
    "build-db",
    help="Build the as-extracted database and the site context from the "
    "extraction results.",
)
def build_db(
    workspace: WorkspaceArgument,
    first_build: Annotated[
        bool,
        typer.Option(
            "--first-build",
            help="Say that no build has given ids yet: this one begins the "
            "registry of ids. Every later build needs the registry of the build "
            "before it and is refused without it.",
        ),
    ] = False,
    allow_mass_retirement: Annotated[
        bool,
        typer.Option(
            "--allow-mass-retirement",
            help="Let the build retire more than one in twenty of the ids of a "
            "kind that the last build held. It is refused otherwise, because so "
            "many readings gone at once mean extraction results that are not "
            "whole.",
        ),
    ] = False,
) -> None:
    """Build the as-extracted database and the site context.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    first_build : bool
        Whether this is the first build ever, which begins the registry of
        ids.
    allow_mass_retirement : bool
        Whether the build may retire a large share of the ids of a kind.
    """
    _run_step(
        workspace,
        functools.partial(
            pipeline.build_databases,
            first_build=first_build,
            allow_mass_retirement=allow_mass_retirement,
        ),
    )


@app.command(
    help="Make the curated database, with one row for each physical test, from "
    "the as-extracted one."
)
def curate(workspace: WorkspaceArgument) -> None:
    """Make the curated database from the as-extracted one.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    """
    _run_step(workspace, pipeline.curate)


# The package's own defaults of the step, which its help states.
_VS30_DEFAULTS = vs30_parameters(load_defaults()["parameters"])


@app.command(
    short_help="Estimate Vs30 for each CPT sounding and each borehole with SPT tests "
    "of the curated database, by published correlations, into a file of their own.",
    help="Estimate Vs30 for each CPT sounding and each borehole with SPT tests of "
    "the curated database, by published correlations, into a file of their own."
    "\n\n"
    "An estimate whose profile starts below max_profile_start_m "
    f"({_VS30_DEFAULTS.max_profile_start_m:g} m by default) or has a gap wider "
    f"than max_profile_gap_m ({_VS30_DEFAULTS.max_profile_gap_m:g} m by default) "
    "within the depth it averages to is not eligible: "
    "the first reading's velocity is held from the surface down to it, and each "
    "reading's halfway to its neighbours, so it would rest on an assumption over "
    "several metres. To compute such estimates all the same, raise the two "
    "settings under \\[parameters.vs30] in config.toml (inf for no limit). They "
    "will be less reliable; each carries profile_top_m and largest_gap_m so that "
    "it can be told apart.",
)
def vs30(workspace: WorkspaceArgument) -> None:
    """Estimate the Vs30 of the curated database's soundings and boreholes.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    """
    _run_step(workspace, pipeline.vs30)


@app.command(
    help="Put the curated database and the site context into one file, for handing "
    "on; with --with-vs30, the Vs30 estimates of `gex vs30` too."
)
def combine(
    workspace: WorkspaceArgument,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            help="Where the combined file goes; databases/combined.db of the "
            "workspace if not given (databases/combined_with_vs30.db with "
            "--with-vs30). A file that is there is not written over.",
        ),
    ] = None,
    with_vs30: Annotated[
        bool,
        typer.Option(
            "--with-vs30",
            help="Put the Vs30 estimates (databases/vs30_estimates.db, made by "
            "`gex vs30`) in the file too. They are not part of the published "
            "database: the file is databases/combined_with_vs30.db, and a "
            "--output named combined.db is refused.",
        ),
    ] = False,
) -> None:
    """Put the curated database and the site context into one file.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    output : Path or None
        Where the combined file goes; the workspace's own place for it if
        not given.
    with_vs30 : bool
        Put the Vs30 estimates in the file too.
    """
    _run_step(
        workspace,
        functools.partial(pipeline.combine, output=output, with_vs30=with_vs30),
    )


@app.command(help="Write the summary: one row for each record of the record index.")
def summary(workspace: WorkspaceArgument) -> None:
    """Write the summary of the build.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    """
    _run_step(workspace, pipeline.summarise)


@app.command(
    "restore-registry",
    help="Make the registry of ids again from the as-extracted database, where "
    "it was lost or the database was brought from elsewhere.",
)
def restore_registry(workspace: WorkspaceArgument) -> None:
    """Make the registry of ids again from the as-extracted database.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    """
    _run_step(workspace, pipeline.restore_registry)


sync_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Keep a mirror of the data source's files equal to what the source lists. "
    "gex sync run lists the source, compares the listing with what is held, plans, "
    "and carries the plan out: it fetches what is listed and not held, takes to "
    "the archive what left or changed, renames what was renamed, and writes the "
    "catalog and a report; with --plan-only it stops at the plan. gex sync "
    "baseline adopts, once, a folder of files held before the sync as the mirror "
    "(a dry run, then --apply). gex sync verify checks held files never checked "
    "against NZGD's file store, and marks those that differ for the next run.",
    pretty_exceptions_enable=False,
)
app.add_typer(sync_app, name="sync")


@sync_app.command(
    "run",
    short_help="Bring the mirror to what NZGD lists: list, plan, fetch, apply.",
    help="List every record of NZGD with its files, compare the listing with the "
    "sync's store and the mirror, write a plan and its report into state/runs/ "
    "under the source's root, and carry the plan out: fetch each file to fetch "
    "into staging/, move it into the mirror, take what left or changed to "
    "archive/<run>/, rename what NZGD renamed, record every move in the store, "
    "and write the catalog and the run's report. A run that stops is taken up "
    "by the next where it stopped. Files that could not be fetched do not fail "
    "the command: the report names them, and the next run fetches them. The API "
    "key is read from NZGD_API_KEY by a run until its apply: a run taken up at "
    "its apply or its catalog needs none.",
)
def sync_run_command(
    workspace: WorkspaceArgument,
    plan_only: Annotated[
        bool,
        typer.Option(
            "--plan-only",
            help="Stop once the plan and its report are written: nothing in the "
            "mirror, the archive or staging is changed. Refused for a run whose "
            "plan is being carried out.",
        ),
    ] = False,
    allow_large_plan: Annotated[
        bool,
        typer.Option(
            "--allow-large-plan",
            help="Carry out the plan an earlier gex sync run wrote and stopped "
            "at for its safeguards, within 24 hours of the run's start: the run "
            "is taken up, its plan made again from the same listing, and carried "
            "out only if it is the plan written before (else the new plan is "
            "written and the run stops again). Given when no run waits at its "
            "plan, it is refused and nothing is asked. The safeguards: more "
            "files to archive than max_archived_files, more records no longer "
            "listed than max_records_gone, a record with files in the mirror "
            "that left the configured types, a configured type of which no "
            "record is listed, a held file lost without a copy, more files to "
            "fetch than max_fetched_files, less room on the disk than twice the "
            "bytes to fetch, and known records missing from the listing that "
            "still answer when asked for directly (kept as known). And more "
            "known records missing from the listing than max_records_gone end "
            "the run before any is asked for: raise max_records_gone to have "
            "them asked. With --plan-only the flag changes nothing.",
        ),
    ] = False,
    abandon: Annotated[
        bool,
        typer.Option(
            "--abandon",
            help="End the run that has not ended, when its plan no longer fits "
            "the folder: one that stopped before its plan began to be carried "
            "out (before phase apply). It is ended as stopped; no key is read, "
            "no request made and nothing moved. The next run begins anew, "
            "lists again, and empties staging/. Given alone.",
        ),
    ] = False,
) -> None:
    """List the source, compare it with what is held, plan, and carry the plan out.

    Parameters
    ----------
    workspace : Path
        The workspace directory; its configuration names the source.
    plan_only : bool
        Stop once the plan and the report are written.
    allow_large_plan : bool
        Carry out the plan an earlier call wrote and stopped at.
    abandon : bool
        End the unfinished run, alone.

    Raises
    ------
    typer.Exit
        With status 1, after printing a one-line message, if the
        configuration is missing or cannot be used, the source is held by
        another, the key is needed and not set, the run stops or is not
        abandoned, or the store, the network or the filesystem fails (see
        :func:`_sync_errors`).
    """
    target = Workspace(workspace)
    with _sync_errors(), made_private():
        config = load_config(target.config_path)
        sync_run.run(
            target,
            config,
            plan_only=plan_only,
            allow_large_plan=allow_large_plan,
            abandon=abandon,
        )


@sync_app.command(
    "baseline",
    short_help="Adopt a folder of files held before the sync: plan, then --apply.",
    help="Adopt, once, a folder of files held before the sync as the mirror. "
    "Without --apply, a dry run: list every record of NZGD with its files (or "
    "take up the listing a dry run made before), match each file of the folder "
    "to a listed file, and write a plan and a report into state/runs/ under the "
    "source's root. The plan renames each kept file to the name NZGD lists, "
    "takes every other file to the archive, and names the files to fetch; the "
    "dry run changes nothing in the folder or the mirror. With --apply, carry "
    "out the plan the dry run made: the folder becomes the source's mirror by "
    "one rename, the plan's renames and archives are made, every file held is "
    "recorded and hashed in the store, and the catalog of records is written "
    "into state/. An apply that stops is taken up by the next. Only for a sync "
    "store that knows no record yet. The API key is read from NZGD_API_KEY, and "
    "only when a request must be made: --apply makes none. With --abandon, end "
    "the baseline unapplied while its folder has not moved.",
)
def sync_baseline_command(
    ctx: typer.Context,
    workspace: WorkspaceArgument,
    mirror: Annotated[
        Path | None,
        typer.Option(
            "--mirror",
            help="The folder of files held before the sync: a folder for each "
            "record, named by its id. It must be outside the source's folder "
            "and on its filesystem. Needed, but with --abandon.",
        ),
    ] = None,
    other_names: Annotated[
        Path | None,
        typer.Option(
            "--other-names",
            help="A file of other names the files were held under: UTF-8, "
            "tab-separated, its header record, file_id, name, then a line a "
            "name.",
        ),
    ] = None,
    earlier_catalog: Annotated[
        Path | None,
        typer.Option(
            "--earlier-catalog",
            help="An earlier catalog of records, as gex sync baseline --apply "
            "writes one to state/investigation_catalog.csv.gz: gzipped CSV, its "
            "header the 26 fields of the catalog, Id first, one row a record. It "
            "gives the records NZGD no longer lists. Those Published there that "
            "the listing lacks are asked for one by one.",
        ),
    ] = None,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Carry out the plan the last dry run made, given the same "
            "--mirror, --other-names and --earlier-catalog; or go on with an "
            "apply that stopped. The plan is made again from them first, and "
            "an apply whose plan comes out other is refused before anything "
            "moves. It makes no request.",
        ),
    ] = False,
    abandon: Annotated[
        bool,
        typer.Option(
            "--abandon",
            help="End the baseline that has not ended, unapplied: one whose dry "
            "run has stopped or made its plan, or whose apply stopped before "
            "the folder moved, the mirror still empty. It is ended as stopped; "
            "nothing is moved, no key "
            "is read and no request made. A dry run then begins a new baseline, "
            "which lists again, and gex sync run is no longer held back by it. "
            "Once the folder has moved, --apply takes the baseline up instead.",
        ),
    ] = False,
) -> None:
    """Plan the adoption of a folder of files held before the sync, or carry it out.

    Parameters
    ----------
    ctx : typer.Context
        The command's context, which refuses options that do not go together.
    workspace : Path
        The workspace directory; its configuration names the source.
    mirror : Path or None
        The folder of files held before the sync; needed but with
        ``abandon``.
    other_names : Path or None
        A file of other names the files were held under, if any.
    earlier_catalog : Path or None
        An earlier catalog of records, if any.
    apply : bool
        Carry out the plan the dry run made, or go on with it.
    abandon : bool
        End the baseline that has not ended, unapplied
        (:func:`~geotech_extract.sync.adopt.abandon`); the folder and the
        files, if given, are not read.

    Raises
    ------
    click.UsageError
        With status 2, before anything is read, if ``--mirror`` is not given
        without ``--abandon``, or ``--abandon`` is given with ``--apply``.
    typer.Exit
        With status 1, after printing a one-line message, if the
        configuration is missing or cannot be used, the folder or a file
        cannot be used, the source is held by another, the key is needed and
        not set, the baseline stops or is not abandoned, or the store, the
        network or the filesystem fails (see :func:`_sync_errors`).
    """
    target = Workspace(workspace)
    if abandon:
        if apply:
            ctx.fail(
                "--abandon and --apply cannot be given together: --abandon ends"
                " the baseline unapplied, and --apply carries out its plan"
            )
        with _sync_errors(), made_private():
            adopt.abandon(target, load_config(target.config_path))
        return
    if mirror is None:
        ctx.fail(
            "Missing option '--mirror': the folder to adopt is needed, but with"
            " --abandon"
        )
    with _sync_errors(), made_private():
        config = load_config(target.config_path)
        adopt.baseline(
            target,
            config,
            mirror=mirror,
            other_names=other_names,
            earlier_catalog=earlier_catalog,
            apply=apply,
        )


@sync_app.command(
    "verify",
    short_help="Check held files never checked against NZGD's file store.",
    help="Check each held file never checked against its blob in NZGD's file "
    "store: one pass, in order of id, over the listed records of the configured "
    "types that hold such a file, one request to the API a record for its links "
    "and a HEAD a file (its length, and its MD5 where the file store gives one). "
    "A file that differs is only marked: the next gex sync run takes its copy to "
    "the archive and fetches it anew. A PDF of the listed size whose blob is of "
    "another length is the report as it was uploaded, and is passed by. Nothing "
    "in the mirror, the archive or staging/ is changed. All of NZGD is some 33 "
    "hours of requests: a verify can be stopped anywhere, and the next gex sync "
    "verify takes it up, whatever its age, and goes on after the last record "
    "checked; but not under other types than its own: from a workspace of "
    "others it is refused, and --abandon ends it. A record whose requests fail "
    "for good stops a verify once: the next call passes it by. It is refused "
    "while a gex sync run or baseline has not ended; a run does not wait for it. "
    "The API key is read from NZGD_API_KEY.",
)
def sync_verify_command(
    workspace: WorkspaceArgument,
    records: Annotated[
        int | None,
        typer.Option(
            "--records",
            min=1,
            help="End this call once N records were asked for: the verify "
            "stays unfinished, and the next call goes on after the last.",
        ),
    ] = None,
    replace_uploads: Annotated[
        bool,
        typer.Option(
            "--replace-uploads",
            help="Mark to fetch each upload as it was, as a file that differs, "
            "so that the next gex sync run replaces it with NZGD's own; the "
            "records of those passed by before are asked for again, from where "
            "the pass stands (a verify taken up with it reaches the uploads "
            "passed by before it only in the next pass).",
        ),
    ] = False,
    abandon: Annotated[
        bool,
        typer.Option(
            "--abandon",
            help="End the verify that has not ended, as stopped, whatever its "
            "types: no key is read and no request made, and what it marked to "
            "fetch stays marked. The next gex sync verify begins a new pass. "
            "Given alone.",
        ),
    ] = False,
) -> None:
    """Check held files never checked against their blobs; mark those that differ.

    Parameters
    ----------
    workspace : Path
        The workspace directory; its configuration names the source.
    records : int or None
        End the call once this many records were asked for; None for all.
    replace_uploads : bool
        Mark each upload as it was to fetch, as a file that differs.
    abandon : bool
        End the verify that has not ended, alone
        (:func:`~geotech_extract.sync.verify.abandon`).

    Raises
    ------
    click.BadParameter
        With status 2, before anything is read, if ``--records`` is below 1.
    typer.Exit
        With status 1, after printing a one-line message, if the
        configuration is missing or cannot be used, there is no store, a run
        or a baseline has not ended, the verify not ended is of other types,
        the source is held by another, the key is not set, the verify stops
        or is not abandoned, or the store, the network or the filesystem
        fails (see :func:`_sync_errors`).
    """
    target = Workspace(workspace)
    with _sync_errors(), made_private():
        config = load_config(target.config_path)
        if abandon:
            others = records is not None or replace_uploads
            sync_verify.abandon(target, config, others=others)
            return
        sync_verify.verify(
            target, config, records=records, replace_uploads=replace_uploads
        )


def _redacting_excepthook(
    exc_type: type[BaseException],
    exc: BaseException,
    exc_traceback: TracebackType | None,
) -> None:
    """Print an uncaught exception to stderr with secrets removed.

    Parameters
    ----------
    exc_type : type[BaseException]
        The exception's class.
    exc : BaseException
        The exception.
    exc_traceback : TracebackType or None
        Its traceback.
    """
    text = "".join(traceback.format_exception(exc_type, exc, exc_traceback))
    sys.stderr.write(redact(text))


def _exit_on_sigterm(signum: int, frame: FrameType | None) -> None:
    """Turn a termination signal into a normal interpreter exit.

    Exiting through ``SystemExit`` lets ``finally`` blocks and context
    managers run, so temporary files are removed and locks are released.

    Parameters
    ----------
    signum : int
        The signal number.
    frame : FrameType or None
        The interrupted stack frame; unused.

    Raises
    ------
    SystemExit
        Always, with the conventional exit status ``128 + signum``.
    """
    raise SystemExit(128 + signum)


def run() -> None:
    """Run the ``gex`` command with its process-wide safeguards in place.

    This is the console entry point. It routes log output and warnings
    through the redacting formatter, prints any uncaught exception with
    secrets removed, and makes a termination signal (SIGTERM, and SIGHUP: a
    terminal closed) exit cleanly; a signal ignored when the command starts
    (``nohup`` ignores SIGHUP) stays ignored.
    """
    configure_logging()
    sys.excepthook = _redacting_excepthook
    # A terminal closed (SIGHUP) ends a command as SIGTERM does, so that a
    # run of the sync records its stop; but what the caller had ignored stays
    # ignored, so that a command run under nohup outlives its terminal.
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, _exit_on_sigterm)
    # Calling the underlying Click command, not `app()`, keeps Typer from
    # replacing the exception hook installed above.
    typer.main.get_command(app)()
