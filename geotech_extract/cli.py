"""The ``gex`` command: its commands and options, and how a refusal is printed.

Each command of ``gex`` is a function here that reads its options and calls
the code that does the work: a step of a build in
:mod:`geotech_extract.pipeline` (``gex index`` to ``gex summary``, and
``gex restore-registry``), the sync in :mod:`geotech_extract.sync`
(``gex sync run``, ``verify`` and ``status``), or
:mod:`geotech_extract.compare_outputs` (``gex compare``). ``gex init``
makes the workspace itself, with
:meth:`~geotech_extract.workspace.Workspace.create`. A command that is
refused prints one line that begins ``Error:``, and ends with the exit
status 1 (2 for ``gex compare``). Only the refusal of ``gex build-db`` for
stages to extract again has more lines: each further cause has a line, and
the command is on the last line.

Where it sits in a run: :func:`run` is where every command starts: the
command ``gex`` and ``python -m geotech_extract`` call it. A command of a
build goes through :func:`_run_step`, which reads the configuration, holds
the locks, and turns a refusal into its words after ``Error:``. A command of the sync goes
through :func:`_sync_command` or :func:`_sync_errors`.

When you would change it: to add a command or an option. A new option also
goes into the README and into the recipe under ``docs/tasks/`` that uses
it: ``tests/test_docs.py`` checks that the README names every command and
option.

Be careful: the words of a refusal are printed through
``credentials.redact``, and :func:`run` installs a hook that redacts a
traceback; Typer's own way of showing an error is switched off, as it can
print values that hold a secret. A step of a build, or a command of the
sync, prints a refusal for the errors of :data:`_STEP_FAILURES` or
of :data:`_SYNC_FAILURES`. An error of the disk or of SQLite in a step of a
build is left out on purpose and keeps its traceback: the section on a
``Traceback`` of ``docs/tasks/run-a-sync-and-a-build.md`` depends on it.
"""

import contextlib
import dataclasses
import enum
import functools
import getpass
import json
import os
import re
import shlex
import signal
import sqlite3
import sys
import time
import traceback
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType, TracebackType
from typing import Annotated, Any, NoReturn

import typer

import geotech_extract
from geotech_extract import compare_outputs, pipeline, statements
from geotech_extract.bot import commands as bot_commands
from geotech_extract.bot import firing as bot_firing
from geotech_extract.bot import memory as bot_memory
from geotech_extract.bot import settings as bot_settings
from geotech_extract.bot import tell as bot_tell
from geotech_extract.bot import words as bot_words
from geotech_extract.config import ConfigError, RunConfig, load_config, load_defaults
from geotech_extract.credentials import MissingSecretError, redact
from geotech_extract.errors import PipelineError
from geotech_extract.fileio import atomic_path
from geotech_extract.inputs import InputError
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.logs import configure_logging, say
from geotech_extract.parameters import vs30_parameters
from geotech_extract.sync import reading
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import status as sync_status
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.common import KEY_VARIABLE
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import made_private
from geotech_extract.sync.store import StoreError
from geotech_extract.sync.transport import TransportError
from geotech_extract.times import utc_text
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


ExtractKind = enum.StrEnum(
    "ExtractKind",
    {kind: kind for kind in pipeline.EXTRACT_KINDS},
)
"""The kinds of extraction that ``gex extract --only`` accepts: those of
:data:`pipeline.EXTRACT_KINDS`, in their order."""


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
"""The errors that end a ``gex sync`` command with one line ``Error: ...`` and
no traceback: a stop of the sync (a name that cannot be stored among them), a
fault of the configuration, a lock that another command holds, an API key that
is not set, and an error of the sync's store, of the network, of the disk
(``OSError``) or of SQLite."""

_STEP_FAILURES = (
    ConfigError,
    WorkspaceLockedError,
    LockHeldError,
    PipelineError,
    InputError,
    SyncStop,
)
"""The errors that end a command of a build (:func:`_run_step`) with one line
``Error: ...`` and no traceback: a fault of the configuration; a lock that
another command holds, of the workspace, of the sync or of the registry of
ids; a refusal of the step (``PipelineError``); a file that the step cannot
use, such as one that is damaged (``InputError``, which ``gex build-db``
words as a refusal of its own); and a sync whose mirror or catalog the step
reads, when a run of it stopped while it moved files, or its store cannot be
read (``SyncStop``). An error of the disk (``OSError``) or of
SQLite in a step is left out on purpose, unlike in :data:`_SYNC_FAILURES`: it
keeps its traceback, so that a full disk shows where it happened."""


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


@contextlib.contextmanager
def _sync_command(workspace: Path) -> Generator[tuple[Workspace, RunConfig]]:
    """Begin a ``gex sync`` command: its workspace and configuration, its guards.

    The block runs in :func:`_sync_errors` and with what it makes private to
    its user (``made_private``), from before the configuration is read.

    Parameters
    ----------
    workspace : Path
        The workspace directory.

    Yields
    ------
    tuple[Workspace, RunConfig]
        The workspace and its configuration.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...`` on standard error, if
        the configuration is missing or cannot be used, or the block raised
        one of :data:`_SYNC_FAILURES`.
    """
    target = Workspace(workspace)
    with _sync_errors(), made_private():
        yield target, load_config(target.config_path)


@contextlib.contextmanager
def _holding_the_catalogs_read(
    workspace: Workspace, config: RunConfig, *, holder: str
) -> Generator[None]:
    """Hold, for a block, the lock of every sync whose catalog ``gex index`` reads.

    The syncs are those of :func:`statements.syncs_of_the_catalog`. Each
    one's lock is held shared, so that no ``gex sync`` command writes the
    catalog meanwhile; then the step is refused while a run of it is half
    applied (:func:`~geotech_extract.sync.reading.refuse_half_applied`), as
    an extraction is: its catalog is then old. A catalog elsewhere is not
    locked.

    Parameters
    ----------
    workspace : Workspace
        The workspace of the step.
    config : RunConfig
        Its configuration, which names the catalog.
    holder : str
        The words a refused ``gex sync`` command is told the holder by.

    Yields
    ------
    None
        Control, while the locks are held.

    Raises
    ------
    typer.Exit
        With status 1, after one line, where a sync's lock cannot be made
        or opened.
    ConfigError
        If ``source.root`` names no folder.
    LockHeldError
        If a ``gex sync`` command holds a lock alone.
    SyncStop
        If a run of a sync read is half applied, or its store cannot be read.
    """
    with reading.hold_for_reading(
        statements.syncs_of_the_catalog(workspace, config),
        holder=holder,
        cannot_hold=_fail,
    ):
        yield


def _run_step(
    workspace: Path,
    step: Callable[[Workspace, RunConfig], None],
    *,
    reads_source: bool = False,
    reads_catalog: bool = False,
    source_holder: str | None = None,
) -> None:
    """Run one pipeline step on a workspace, holding the workspace's lock.

    Every command of a build runs its step here: this function reads the
    configuration, holds the locks, calls the step, and turns a refusal into
    ``Error: ...`` with its words as they are given (the refusal of a build
    may have several lines). A command whose step takes options of its own
    binds them with ``functools.partial``, so that every step is called the
    same way.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    step : Callable[[Workspace, RunConfig], None]
        The step, called with the workspace and its configuration.
    reads_source : bool
        True if the step reads the source's files: when they are a sync's
        mirror, the mirror under ``source.root``
        (:func:`source_places.reads_the_mirror`) or a folder named ``mirror``
        beside a ``state/lock`` (:func:`~geotech_extract.sync.reading.sync_of`),
        that sync's lock is held shared around the step, so that a sync
        cannot move files under it, and the step is refused while a run of
        that sync is half applied
        (:func:`~geotech_extract.sync.reading.refuse_half_applied`). Files
        elsewhere are not locked
        (:func:`~geotech_extract.sync.reading.holding_the_mirrors_read`).
    reads_catalog : bool
        True if the step reads the source's catalog of records (``gex
        index``): where it is a sync's, under the same gate
        (:func:`_holding_the_catalogs_read`).
    source_holder : str or None
        The words by which the note of the sync's lock names the step, with
        ``reads_source``; ``gex extract WORKSPACE`` if None.

    Raises
    ------
    typer.Exit
        With status 1, after printing its refusal (one line, but for the
        build's refusal of stages to extract again, see the module), if the
        configuration is missing or invalid, the folder of the source's
        files cannot be found, another run holds the workspace, the source
        or its registry of ids, the source's state folder or lock cannot be
        made or opened, a run of the sync read is half applied, or the step
        cannot do its work.
    """
    target = Workspace(workspace)
    try:
        config = load_config(target.config_path)
        # gex extract reads a sync's mirror, and gex index its catalog: each
        # holds that sync's lock, shared, so that no gex sync command moves
        # the files under it. A lock that cannot be made or opened ends the
        # command with one line (cannot_hold=_fail). The other steps hold no
        # lock of a sync: gex build-db, curate, combine and the rest read the
        # results of the workspace, not the mirror, and the statements of
        # those results say which state of the source they were made from.
        # gex build-db and gex restore-registry hold the lock of the registry
        # of ids themselves (registry_place.holding_the_registry).
        sync_locks: contextlib.AbstractContextManager[None]
        if reads_source:
            sync_locks = reading.holding_the_mirrors_read(
                target,
                config,
                holder=source_holder or f"gex extract {workspace}",
                cannot_hold=_fail,
            )
        elif reads_catalog:
            sync_locks = _holding_the_catalogs_read(
                target, config, holder=f"gex index {workspace}"
            )
        else:
            sync_locks = contextlib.nullcontext()
        with target.lock(), sync_locks:
            step(target, config)
    except _STEP_FAILURES as error:
        typer.echo(redact(f"Error: {error}"), err=True)
        raise typer.Exit(code=1) from error


@app.command(help="Build the record index from the data source's catalog of records.")
def index(
    workspace: WorkspaceArgument,
    new_location_assignments: Annotated[
        bool,
        typer.Option(
            "--new-location-assignments",
            help="Begin this workspace's location assignments: give every record "
            "its place names anew from the boundary files. Only for data that "
            "has no build yet, or if the location assignments of the last build "
            "are lost: otherwise copy location_assignments.csv.gz of the last "
            "build into the workspace.",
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
        reads_catalog=True,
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
    record: Annotated[
        list[int] | None,
        typer.Option(
            "--record",
            min=1,
            help="Extract only this record, by its NZGD id, into the folder --to "
            "names. May be given more than once.",
        ),
    ] = None,
    to: Annotated[
        Path | None,
        typer.Option(
            "--to",
            help="The folder the results of the chosen records go into, as results/ "
            "in it, laid out as a workspace's; never the workspace's own results/. "
            "Everything in its results/ is removed first. Needed with --record.",
        ),
    ] = None,
) -> None:
    """Extract data from the source files of every record in the index, or of chosen records.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    only : list[ExtractKind] or None
        The kinds of extraction to run; all of them if none is given.
    workers : int or None
        The number of worker processes; each step's own default if not
        given.
    record : list[int] or None
        The chosen records, by their NZGD ids: only they are extracted,
        into ``to`` (:func:`pipeline.extract_chosen_records`). Every record
        of the index if none is given.
    to : Path or None
        The folder of the chosen records' results; given with ``record``
        only.

    Raises
    ------
    typer.BadParameter
        If ``record`` is given without ``to``, or ``to`` without
        ``record``; nothing is read.
    """
    kinds = [kind.value for kind in only or []]
    holder = None
    if not record and to is None:
        step = functools.partial(pipeline.extract, only=kinds, workers=workers)
    elif record and to is not None:
        step = functools.partial(
            pipeline.extract_chosen_records,
            records=record,
            to=to,
            only=kinds,
            workers=workers,
        )
        # The note of the sync's lock says that this one takes minutes.
        chosen = " ".join(f"--record {each}" for each in record)
        holder = (
            f"gex extract {shlex.quote(str(workspace))} {chosen}"
            f" --to {shlex.quote(str(to))}"
        )
    else:
        raise typer.BadParameter(
            "--record and --to go together: --record names the records to extract,"
            " and --to the folder their results go into"
        )
    _run_step(workspace, step, reads_source=True, source_holder=holder)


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
            help="Begin a new registry of ids, at the place that the "
            "configuration names. Give it only where no registry was ever made "
            "for these data: the practice workspace, a new set of data, or the "
            "first build of part of NZGD with a new registry of its own, set "
            "under id_registry before it (never a copy of the shared registry). "
            "Every later build needs that registry and is refused without it. "
            "Never give it only because a build said that no registry is there: "
            "the registry may be lost, or the configuration may name the wrong "
            "place.",
        ),
    ] = False,
    allow_mass_retirement: Annotated[
        bool,
        typer.Option(
            "--allow-mass-retirement",
            help="Let the build retire more than one in twenty of the ids of a "
            "kind that the last build held: the tests it does not find leave its "
            "databases. It is refused otherwise, because so many readings gone at "
            "once mean extraction results that are not whole. It is right only "
            "when those tests have truly left the source.",
        ),
    ] = False,
) -> None:
    """Build the as-extracted database and the site context.

    Parameters
    ----------
    workspace : Path
        The workspace directory.
    first_build : bool
        Whether this is the first build that gives ids with the registry of
        ids that the configuration names, which begins that registry.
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


@app.command(
    "compare",
    help="Compare two folders of results (or folders that hold results/), or two "
    "databases, and say what differs. It writes nothing, and needs no right to "
    "write in their folders. Two folders: for each kind of result, the files that "
    "differ and those on one side only, the records whose results differ, and the "
    "first values that changed. Left out: the times, commit and version in the "
    "statements. A .gz file is compared decompressed. A folder that holds "
    "chosen_records.json is compared for its records and kinds only: the "
    "statements, the record index, the files of no record and those of other "
    "records are left out, and the rows of a CSV file are compared as read, so a "
    "change of line ends alone is not seen there. Two databases: the schema, the "
    "tables, and for each table that differs, the keys of the rows only in A, only "
    "in B and changed, and the columns changed. Left out: the columns that say "
    "when and by which build a row was made. When both hold the table "
    "id_registry, a line counts the ids of A that B does not keep. Exit status "
    "0 if they are equal, 1 if they differ, 2 if they cannot be compared: what it "
    "cannot read or did not compare is never equal.",
)
def compare_command(
    before: Annotated[
        str,
        typer.Argument(
            help="A: the results before, a folder that holds them, or a database."
        ),
    ],
    after: Annotated[
        str,
        typer.Argument(
            help="B: the results after, a folder that holds them, or a database."
        ),
    ],
    no_values: Annotated[
        bool,
        typer.Option(
            "--no-values",
            help="Print no value taken from a file or a database: only counts, "
            "record ids and other ids, the names of result files, of tables and of "
            "columns. A column of a CSV file is named only if the package writes "
            "that name, else by its place; a column that one side only has is "
            "counted. A key that holds anything but whole numbers is not shown. Give it "
            "whenever what is printed will leave the computer or be read by an "
            "assistant: a value can be a file name or a sheet name, which can hold "
            "a person's name.",
        ),
    ] = False,
    ids_only: Annotated[
        bool,
        typer.Option(
            "--ids-only",
            help="For two databases of builds, such as their as_extracted.db: "
            "compare only the table id_registry of each, and print one line, ids of A "
            "that B does not keep: <n> of <n>. Exit status 0 if B keeps every id of "
            "A, 1 if not, 2 if a database has no such table.",
        ),
    ] = False,
) -> None:
    """Compare two folders of results, or two databases, and say what differs.

    Parameters
    ----------
    before : str
        A: a folder of results, a folder that holds ``results/``, or a
        database. Text, and not a path: an empty text would be read as the
        folder one stands in.
    after : str
        B: the same, to compare with A.
    no_values : bool
        Print no value taken from a file or a database.
    ids_only : bool
        Compare only whether B keeps every id of A: two databases only.

    Raises
    ------
    typer.Exit
        With status 0 if the two are equal, 1 if they differ, and 2, after
        one line ``Error: ...`` on standard error, if they cannot be
        compared. Status 2 and not 1, which the other commands give for an
        error: so a script can tell "they differ" from "they cannot be
        compared", as with ``diff``.
    """
    for side, text in (("BEFORE", before), ("AFTER", after)):
        if not text:
            typer.echo(
                f"Error: {side} is empty: give two folders or two databases (a shell"
                " variable that is not set is empty)",
                err=True,
            )
            raise typer.Exit(code=2)
    try:
        equal, lines = compare_outputs.compare(
            Path(before), Path(after), values=not no_values, ids_only=ids_only
        )
    except (compare_outputs.CompareError, OSError) as error:
        typer.echo(" ".join(redact(f"Error: {error}").splitlines()), err=True)
        raise typer.Exit(code=2) from error
    for line in lines:
        say(line)
    raise typer.Exit(code=0 if equal else 1)


sync_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Keep a mirror of the data source's files equal to what the source lists. "
    "gex sync run lists the source, compares the listing with what is held, plans, "
    "and carries the plan out: it fetches what is listed and not held, takes to "
    "the archive what left or changed, renames what was renamed, and writes the "
    "catalog and a report; with --plan-only it stops at the plan. gex sync "
    "verify checks held files never checked against NZGD's file store, and "
    "marks those that differ for the next run.",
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
    "its apply or its catalog needs none. On a practice data folder, which holds "
    "practice-folder.txt, the key is never read: the command is refused where it "
    "would read it.",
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
            "still answer when asked for directly (kept as known). It is right "
            "only once a person has read every action of the plan, in its "
            "plan.tsv. A run with more known records missing from the listing "
            "than max_records_gone ends before any is asked for, and this flag "
            "does not let it through (Recover a stopped sync, in docs/tasks/, "
            "says what to do). With --plan-only the flag changes nothing.",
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
    with _sync_command(workspace) as (target, config):
        sync_run.run(
            target,
            config,
            plan_only=plan_only,
            allow_large_plan=allow_large_plan,
            abandon=abandon,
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
    "while a gex sync run, or an adoption begun by an earlier version, has not "
    "ended; a run does not wait for it. "
    "The API key is read from NZGD_API_KEY. On a practice data folder, which "
    "holds practice-folder.txt, the key is never read: the command is refused "
    "where it would read it.",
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
    with _sync_command(workspace) as (target, config):
        if abandon:
            others = records is not None or replace_uploads
            sync_verify.abandon(target, config, others=others)
            return
        sync_verify.verify(
            target, config, records=records, replace_uploads=replace_uploads
        )


@sync_app.command(
    "status",
    short_help="Say how the sync stands and what the next run will do; asks NZGD nothing.",
    help="Say how the sync stands, without asking NZGD anything and without the "
    "key: the last run, its phase, whether it ended, stopped or was interrupted "
    "and why, what the next gex sync run will do, where its report is, and the "
    "configured types beside those of the last run that ended as done. With "
    "--json, one JSON object for a program. Exit status 0 when the state was "
    "read, whatever it is; 1 when it cannot be read.",
)
def sync_status_command(
    workspace: WorkspaceArgument,
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Print one JSON object, and nothing else, for a program: the "
            "README's section on gex sync status lists its keys.",
        ),
    ] = False,
) -> None:
    """Say how the sync stands: no key, no request to NZGD, no change to the store.

    Parameters
    ----------
    workspace : Path
        The workspace directory; its configuration names the source.
    as_json : bool
        Print the status as one JSON object in place of lines for a person.

    Raises
    ------
    typer.Exit
        With status 1, if the configuration is missing or cannot be used, or
        the store cannot be read, is of another schema version, or could be
        read only by writing beside it: after one line ``Error: ...`` on
        standard error (see :func:`_sync_errors`), or, with ``--json``, one
        JSON object on standard output, ``{"format": 1, "error": {"kind":
        ..., "words": ...}}`` (``sync_status.ERROR_KINDS``). Any state read,
        a run that stopped among them, exits with status 0.
    """
    target = Workspace(workspace)
    with _sync_errors(), made_private():
        try:
            config = load_config(target.config_path)
            status = sync_status.status_or_error(target, config, now=time.time())
        except _SYNC_FAILURES as error:
            if not as_json:
                raise
            status = sync_status.error_status("other", str(error))
        if "error" in status:
            words = redact(status["error"]["words"])
            if not as_json:
                raise SyncStop(words)
            status["error"]["words"] = words
            say(json.dumps(status, indent=1))
            raise typer.Exit(code=1)
        if as_json:
            say(json.dumps(status, indent=1))
            return
        for line in sync_status.status_lines(status):
            say(line)


bot_app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="The bot: a program that a timer starts once a week. It runs the sync, "
    "and builds and puts up a new version of the databases when one is due. When "
    "it cannot go on safely it writes a note and stops until a person gives gex "
    "bot resume. gex bot run is the bot's one firing, gex bot status says how the "
    "bot stands, and gex bot resume takes the note away once a person has looked.",
    pretty_exceptions_enable=False,
)
app.add_typer(bot_app, name="bot")

BOT_TOML = "bot.toml"
"""The name of the bot's settings file."""

BotTomlArgument = Annotated[
    Path,
    typer.Argument(
        help=f"The settings file of the bot, {BOT_TOML}, which lies in the bot's "
        "own folder."
    ),
]

BOT_KEY_FILE = Path("secret") / "nzgd.env"
"""Where the bot's unit keeps the API key, under the bot's folder."""


def _bot_settings(bot_toml: Path) -> bot_settings.BotSettings:
    """Read ``bot.toml``, or end the command with one line and status 1.

    Parameters
    ----------
    bot_toml : Path
        The settings file.

    Returns
    -------
    bot_settings.BotSettings
        The settings.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...``, if the file cannot be
        used.
    """
    try:
        return bot_settings.load(bot_toml)
    except ConfigError as error:
        _fail(error)


def _bot_memory(
    settings: bot_settings.BotSettings,
) -> tuple[bot_memory.Memory, bot_memory.Note | None]:
    """Read the memory and the note of the bot, or end with one line and status 1.

    Parameters
    ----------
    settings : bot_settings.BotSettings
        The settings of the bot.

    Returns
    -------
    tuple[bot_memory.Memory, bot_memory.Note or None]
        The memory, and the note if there is one.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...``, if either cannot be read.
    """
    try:
        return (
            bot_memory.read(settings.folder),
            bot_memory.needs_a_person(settings.folder),
        )
    except bot_memory.BotMemoryError as error:
        _fail(error)


@bot_app.command(
    "run",
    short_help="Do one firing of the bot: the sync, and a build when one is due.",
    help="Do one firing of the bot, as the timer does. It holds the bot's lock "
    "(a firing that works now makes this one end quietly with status 0), reads "
    "what the bot remembers, and asks gex sync status. It gives gex sync run when "
    "the rules say so, and after a run that ended as done, builds and puts up a "
    "new version of the databases if one is due. It takes the API key from the "
    "environment variable NZGD_API_KEY before anything else, and gives it to the "
    "sync run only. It never gives --first-build, --allow-mass-retirement, "
    "--allow-large-plan or --abandon. When it cannot go on safely it writes the "
    "note NEEDS_A_PERSON in the bot's folder and ends with status 1; it starts "
    "nothing again until a person gives gex bot resume. Exit status 0 when the "
    "firing ended well or quietly, 1 when a person is needed or the settings or "
    "the memory cannot be read, 143 when the bot was told to stop. The log of the "
    "firing is log/<its start>.log in the bot's folder.",
)
def bot_run_command(bot_toml: BotTomlArgument) -> None:
    """Do one firing of the bot.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot.

    Raises
    ------
    typer.Exit
        With the exit status of the firing: 0, 1 or 143; with status 1 and
        one line ``Error: ...`` if ``bot.toml`` cannot be used.
    """
    # The first act: no child may ever inherit the key by chance.
    key = bot_commands.take_the_key(os.environ)
    settings = _bot_settings(bot_toml)
    log_folder = settings.folder / "log"
    log_folder.mkdir(exist_ok=True)
    began = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    real = bot_commands.RealCommands(settings, key=key, log=log_folder / f"{began}.log")
    with bot_commands.handling_signals(real):
        status = bot_firing.fire(settings, real)
    raise typer.Exit(code=status)


def _bot_secret_file(path: Path, shortest: int) -> str:
    """Say whether a secret file of the bot is there, without opening it.

    Parameters
    ----------
    path : Path
        The file.
    shortest : int
        The size of a file that holds no secret yet: the file is "set" only
        if it is larger.

    Returns
    -------
    str
        ``not for you to read`` if this account may not look at the file or
        read it; ``not set`` if it is not there or is no larger than
        ``shortest``; else ``set``. The file is never opened.
    """
    try:
        size = path.stat().st_size
    except (FileNotFoundError, NotADirectoryError):
        return "not set"
    except OSError:
        return "not for you to read"
    if not os.access(path, os.R_OK):
        return "not for you to read"
    return "set" if size > shortest else "not set"


def _bot_key_file(folder: Path) -> str:
    """Say whether the key file is there, without opening it.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    str
        ``set``, ``not set`` or ``not for you to read``, as
        :func:`_bot_secret_file` says. A file is not set if it is no larger
        than the name of the variable, ``=`` and one line end.
    """
    return _bot_secret_file(folder / BOT_KEY_FILE, len(f"{KEY_VARIABLE}=") + 1)


def _bot_slack_file(folder: Path) -> str:
    """Say whether the file of the Slack address is there, without opening it.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    str
        ``set``, ``not set`` or ``not for you to read``, as
        :func:`_bot_secret_file` says. A file is not set if it is no larger
        than the start that every Slack address has.
    """
    return _bot_secret_file(folder / bot_tell.ADDRESS_FILE, len(bot_tell.ADDRESS_START))


def _bot_shown(
    settings: bot_settings.BotSettings,
    kept: bot_memory.Memory,
    note: bot_memory.Note | None,
) -> dict[str, Any]:
    """Give what ``gex bot status --json`` prints.

    Parameters
    ----------
    settings : bot_settings.BotSettings
        The settings of the bot.
    kept : bot_memory.Memory
        What the bot remembers.
    note : bot_memory.Note or None
        The note, if there is one.

    Returns
    -------
    dict[str, Any]
        One object with the keys that the README lists. A thing that is not
        there is None.
    """

    plain = bot_memory.plain

    return {
        "format": 1,
        "waits_for_a_person": note is not None,
        "note": plain(note),
        "last_firing": plain(kept.last_firing),
        "last_version": plain(kept.last_version),
        "not_yet_up": plain(kept.not_yet_up),
        "latest_behind": plain(kept.latest_behind),
        "wait_until": kept.wait_until,
        "firings_held": kept.firings_held,
        "firings_waiting": kept.firings_waiting,
        "resumed": plain(kept.resumed),
        "storage_copy": (
            None
            if settings.storage is None or settings.storage.mirror_copy is None
            else {
                "through": kept.storage_copy_through
                or settings.storage.mirror_copy_through,
                "tries": kept.storage_copy_tries,
            }
        ),
        "one_run_allowed": kept.one_run_allowed,
        "key_file": _bot_key_file(settings.folder),
        "slack_address": _bot_slack_file(settings.folder),
    }


def _bot_tries(tries: int) -> str:
    """Say how many tries failed, in plain words.

    Parameters
    ----------
    tries : int
        The failed tries.

    Returns
    -------
    str
        For example ``tried once and failed``.
    """
    if tries == 0:
        return "no try has failed yet"
    if tries == 1:
        return "tried once and failed"
    return f"tried {tries} times and failed"


def _bot_lines(shown: dict[str, Any], toml: Path) -> list[str]:
    """Write what ``gex bot status`` says, for a person.

    Parameters
    ----------
    shown : dict[str, Any]
        What :func:`_bot_shown` gave.
    toml : Path
        The settings file, for the line that says what to give next.

    Returns
    -------
    list[str]
        The lines.
    """
    lines = []
    note = shown["note"]
    if note is None:
        lines.append("Waits for a person: no.")
    else:
        lines.append(
            f"Waits for a person: yes, since {note['at']}; "
            f"{shown['firings_waiting']} firings have passed since."
        )
        lines.append(f"  Why: {note['reason']}")
        lines.append(f"  State of the sync: {note['state'] or 'not read'}")
        lines.extend(
            f"  The package said: {line}" for line in note["words"].splitlines()
        )
        lines.append(f"  Read: {note['read'] or 'nothing is named'}")
        lines.append(f"  When you have looked: gex bot resume {toml}")
    last = shown["last_firing"]
    if last is None:
        lines.append("Last firing: none yet.")
    else:
        lines.append(
            f"Last firing: began {last['began']}, ended {last['ended']}, "
            f"exit status {last['exit_status']}."
        )
        lines.append(f"  It did: {bot_words.plain_did(last['did'])}")
    up = shown["last_version"]
    if up is None:
        lines.append("Last version that is up: none yet.")
    else:
        lines.append(
            f"Last version that is up: {up['name']}, since {up['uploaded_at']}, "
            f"built in {up['workspace']}."
        )
    for key, what in (
        ("not_yet_up", "A version that is not yet up"),
        ("latest_behind", "A latest that is behind"),
    ):
        owed = shown[key]
        if owed is not None:
            lines.append(f"{what}: {owed['name']}, {_bot_tries(owed['tries'])}.")
    if shown["wait_until"] is not None:
        lines.append(f"A wait that NZGD asked for ends: {shown['wait_until']}.")
    lines.append(
        f"Firings in a row that another command held the lock: {shown['firings_held']}."
    )
    copy = shown["storage_copy"]
    if copy is not None:
        lines.append(
            f"The storage copy of the mirror holds the moves up to the run "
            f"{copy['through']}; failed tries in a row: {copy['tries']}."
        )
    resumed = shown["resumed"]
    if resumed is not None:
        lines.append(f"Last gex bot resume: by {resumed['by']}, at {resumed['at']}.")
    lines.append(
        "The next run is let past the stops by count and by age: "
        f"{'yes' if shown['one_run_allowed'] else 'no'}."
    )
    lines.append(f"The key file {BOT_KEY_FILE}: {shown['key_file']}.")
    lines.append(
        f"The Slack address {bot_tell.ADDRESS_FILE}: {shown['slack_address']}."
    )
    return lines


@bot_app.command(
    "status",
    short_help="Say how the bot stands; writes nothing and needs no key.",
    help="Say how the bot stands: whether it waits for a person, and why (the "
    "note's reason, the state of the sync, the words the package said, and the "
    "page to read); the last firing; the last version that is up; a version that "
    "is not yet up or a latest that is behind; a wait that NZGD asked for; how "
    "many firings in a row another command held the lock; who gave the last gex "
    "bot resume; whether the next run is let past the stops by count and by age; "
    "and whether the key file of the bot and the file of its Slack address are set. "
    "It writes nothing, "
    "starts no child, never opens the key file and never shows the key. With "
    "--json, one JSON object for a program. Exit status 0 when the settings and "
    "the memory were read, whatever they say; 1 when they cannot be read.",
)
def bot_status_command(
    bot_toml: BotTomlArgument,
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Print one JSON object, and nothing else, for a program: the "
            "README's section on gex bot lists its keys.",
        ),
    ] = False,
) -> None:
    """Say how the bot stands: no key, no child, nothing written.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot.
    as_json : bool
        Print the status as one JSON object in place of lines for a person.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...``, if the settings or the
        memory cannot be read.
    """
    settings = _bot_settings(bot_toml)
    kept, note = _bot_memory(settings)
    shown = _bot_shown(settings, kept, note)
    if as_json:
        say(json.dumps(shown, indent=1))
        return
    for line in _bot_lines(shown, bot_toml):
        say(line)


@bot_app.command(
    "resume",
    short_help="Take away the note of the bot, once a person has looked.",
    help="Take away the note NEEDS_A_PERSON, so that the next firing goes on. "
    "Give it only after you have read the note, found the cause and mended it: "
    "the bot never mends anything. It notes who gave it (the account named in "
    "SUDO_USER, else the account's own name) and when, sets the counts of "
    "waiting and held firings to 0, and lets the next run that the bot gives go "
    "past the stops by count and by age, once. It gives no run and starts no child. It holds "
    "the bot's lock while it works: while a firing works, it is refused with "
    "status 1. Where no note is there, it says so and writes nothing.",
)
def bot_resume_command(bot_toml: BotTomlArgument) -> None:
    """Take away the note, and say who did and when.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot.

    Raises
    ------
    typer.Exit
        With status 1, after one line ``Error: ...``, if the settings or the
        memory cannot be read, a firing holds the bot's lock, or the note
        cannot be removed (the memory is then written already).
    """
    settings = _bot_settings(bot_toml)
    try:
        with hold(settings.folder / "lock", shared=False, holder="gex bot resume"):
            kept, note = _bot_memory(settings)
            if note is None:
                say("There is no note NEEDS_A_PERSON: nothing to take away.")
                return
            who = os.environ.get("SUDO_USER") or getpass.getuser()
            # The memory first, the note second: a failure or a kill between
            # the two leaves the note in place, and a person can give this
            # command again.
            bot_memory.write(
                settings.folder,
                dataclasses.replace(
                    kept,
                    resumed=bot_memory.Resumed(who, utc_text(time.time())),
                    firings_waiting=0,
                    firings_held=0,
                    one_run_allowed=True,
                ),
            )
            try:
                bot_memory.resume(settings.folder)
            except OSError as error:
                _fail(
                    bot_memory.BotMemoryError(
                        "The memory is written, but the note NEEDS_A_PERSON could "
                        f"not be removed ({type(error).__name__}). Remove it by hand "
                        "as the bot, then the next firing goes on."
                    )
                )
    except LockHeldError as error:
        _fail(error)
    say("The note NEEDS_A_PERSON is gone.")
    say(
        "The next firing goes on: the timer starts it, or start the bot's "
        "service by hand with systemctl start."
    )


def _tell_say(line: str) -> None:
    """Say a line of ``gex bot tell``, and never fail if the stream is closed.

    A line that begins ``Error:`` goes to standard error, any other to
    standard output. If the stream is broken, the line is lost: the command
    must still end with the status that it chose.

    Parameters
    ----------
    line : str
        The line, already free of secrets.
    """
    with contextlib.suppress(Exception):
        if line.startswith("Error:"):
            typer.echo(redact(line), err=True)
        else:
            say(line)


@bot_app.command(
    "tell",
    short_help="Post one message in Slack about the last firing.",
    help="Post one message to the team's Slack channel about how the last firing "
    "ended: all is well, a new version is up, the bot needs a person, the bot "
    "was told to stop, it left something for its next start, or it could not "
    "read its memory. The timer's service starts it after each firing "
    "(ExecStopPost); it reads SERVICE_RESULT, which systemd gives it. The "
    "address of the channel is the one line of secret/slack_webhook in the "
    "bot's folder; it is never shown. It starts no child, takes no lock and "
    "writes no file. Without --test it always ends with status 0 (one line says "
    "what went wrong), so that the result of the service stays what the firing "
    "gave. With --test it posts a test message, and ends with status 1 if Slack "
    "did not take it or there is no address.",
)
def bot_tell_command(
    bot_toml: BotTomlArgument,
    test: Annotated[
        bool,
        typer.Option(
            "--test",
            help="Post a test message in place of the message of the last "
            "firing, and end with status 1 if it could not be posted.",
        ),
    ] = False,
) -> None:
    """Post one message in Slack about the last firing.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot.
    test : bool
        Post the test message; end with status 1 if it cannot be posted.

    Raises
    ------
    typer.Exit
        With status 0 whatever goes wrong, unless ``test`` is given: then
        with status 1 if the message could not be posted.
    """
    # The first act, as in gex bot run: nothing may hold the key by chance.
    bot_commands.take_the_key(os.environ)
    try:
        status, line = bot_tell.run(
            bot_toml, test=test, environ=os.environ, now=time.time()
        )
    except Exception as error:  # noqa: BLE001 - the status must stay what it is
        status = 1 if test else 0
        line = f"Error: the message could not be posted ({type(error).__name__})."
    _tell_say(line)
    raise typer.Exit(code=status)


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


# python -m geotech_extract.cli runs gex, as python -m geotech_extract does.
if __name__ == "__main__":
    run()
