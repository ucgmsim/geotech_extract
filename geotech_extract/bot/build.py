"""When a build is due, the build itself, and the checks of its result.

The bot builds the databases anew when a sync changed the mirror, and about
once a month. This module follows, step for step, the recipe
``docs/tasks/run-a-sync-and-a-build.md``: step 8 (the new workspace), steps 9
to 14 (the steps of the build), the five checks of "How to check the
result", and step 15 (the dated copy of the registry of ids). The README's
paragraph on ``gex sync status`` says how a program tells that a build is
due; :func:`is_due` is that rule.

The bot gives no option at all to ``gex build-db``, and none to any other
step but ``--with-vs30`` to the second ``combine``. A build that fails a
check is never put up for the team: :func:`check_the_build` says so in
:attr:`Checked.good`.

This module starts no program by itself: it asks a
:class:`~geotech_extract.bot.commands.Commands`. It reads no clock; the
caller gives the time and the date.

When you would change it: a new step of the build, or a new check, follows a
change of the recipe. Change the recipe and this module together.
"""

import contextlib
import json
import os
import re
import shutil
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from geotech_extract import read
from geotech_extract.bot import words
from geotech_extract.bot.commands import Commands
from geotech_extract.bot.settings import BotSettings, Limits
from geotech_extract.config import ConfigError, RunConfig, load_config
from geotech_extract.db import schema
from geotech_extract.sql import read_only_uri
from geotech_extract.sync.layout import source_layout
from geotech_extract.times import utc_seconds
from geotech_extract.workspace import Workspace

TABLES = ("record", "cpt", "borehole", "velocity_profile", "dilatometer")
"""The tables whose rows are counted in check 3 of the recipe."""

MAX_COMPARE_LINES = 40
"""The most lines of ``gex compare`` that :class:`Checked` keeps."""

_DAY = 24 * 3600.0
_AS_EXTRACTED = "as_extracted.db"
_CURATED = "curated.db"
_SITE_CONTEXT = "site_context.db"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_MEND = "a person must mend the configuration of the last build"
_TAG = re.compile(r"v[0-9]+(\.[0-9]+)*")
_IDS_LINE = re.compile(r"^ids of A that B does not keep: (\d+) of (\d+)$", re.MULTILINE)


class BuildError(Exception):
    """A file that a build needs is missing, or cannot be used.

    The message is one plain sentence. The firing turns it into a note for
    a person.
    """


@dataclass(frozen=True)
class Checked:
    """What the checks of a build found.

    Attributes
    ----------
    good : bool
        True if every check passed.
    why : str or None
        One plain sentence: the check that failed, with counts. None if
        ``good``.
    facts : dict[str, Any]
        For the note of a version: ``counts`` (each of the five tables to its
        number of rows in the new build) and ``compare_lines`` (the lines of
        ``gex compare --no-values`` of the last ``curated.db`` against the
        new one). Empty if a check failed before they were known.
    """

    good: bool
    why: str | None
    facts: dict[str, Any] = field(default_factory=dict)


def _statements(last: Path) -> tuple[Any, str]:
    """Read ``index.json`` of the last build.

    Parameters
    ----------
    last : Path
        The workspace of the last build.

    Returns
    -------
    tuple[Any, str]
        The ``last_run`` of the first entry of ``source``, and the
        ``sha256`` of ``catalog``.

    Raises
    ------
    BuildError
        If the file is missing, cannot be read, or lacks those two values.
    """
    path = last / "results" / "statements" / "index.json"
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found["source"][0]["last_run"], found["catalog"]["sha256"]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        raise BuildError(
            f"the statement {path.name} of the last build is missing or cannot be"
            " read, so the bot cannot tell whether the mirror has changed since"
            " that build"
        ) from None


def is_due(
    status: Mapping[str, Any],
    last: Path,
    *,
    last_uploaded_at: str | None,
    limits: Limits,
    now: float,
) -> tuple[bool, str]:
    """Tell whether a build is due, and say why or why not.

    Both must hold. First, the mirror changed since the last build: its
    ``last_run_that_moved`` is not the ``last_run`` that ``index.json`` of
    the last build holds, or its ``catalog_sha256`` is not the ``sha256`` of
    that file's ``catalog`` (the README's rule). Second, nothing was put up
    yet, or the last upload is at least ``limits.days_between_builds`` days
    old.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status of the sync (``gex sync status --json``).
    last : Path
        The workspace of the last build.
    last_uploaded_at : str or None
        When the last version went up (UTC, as the memory keeps it), or
        None if none did.
    limits : Limits
        The limits.
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    tuple[bool, str]
        Whether a build is due, and one plain sentence that says why.

    Raises
    ------
    BuildError
        If the statement of the last build cannot be read, or the status
        has no ``mirror`` or a ``mirror`` that it did not read (a key is
        None), or ``last_uploaded_at`` is not a time.
    """
    ran, catalog = _statements(last)
    try:
        mirror = status["mirror"]
        moved, sha = mirror["last_run_that_moved"], mirror["catalog_sha256"]
    except (KeyError, TypeError):
        raise BuildError("the status of the sync has no mirror part") from None
    if moved is None or sha is None:
        # The states ``working`` and ``no_run_yet`` give no reading of the mirror.
        raise BuildError(
            "the status of the sync did not read the mirror, so the bot does not"
            " judge a build from it"
        )
    runs_differ = moved != ran
    catalog_differs = sha != catalog
    changed = runs_differ or catalog_differs
    days = None
    if last_uploaded_at is not None:
        try:
            days = int((now - utc_seconds(last_uploaded_at)) // _DAY)
        except ValueError:
            raise BuildError(
                "the time of the last upload in the bot's memory is not a time"
            ) from None
    waited = days is None or days >= limits.days_between_builds
    if not changed:
        return False, "no build is due: the mirror has not changed since the last build"
    what = _what_changed(moved, ran, catalog_differs)
    if not waited:
        return False, (
            f"no build is due yet: {what}, but the last upload was {days} days ago"
            f" and builds wait {limits.days_between_builds} days"
        )
    return True, f"a build is due: {what}"


def _what_changed(moved: Any, ran: Any, catalog_differs: bool) -> str:
    """Say in a few words how the mirror differs from the last build's.

    Parameters
    ----------
    moved : Any
        The last run that moved a file now.
    ran : Any
        The last run that moved a file, as the last build read it.
    catalog_differs : bool
        Whether the catalog differs.

    Returns
    -------
    str
        A phrase with run ids and no path.
    """
    parts = []
    if moved != ran:
        now = moved.get("run_id") if isinstance(moved, dict) else None
        then = ran.get("run_id") if isinstance(ran, dict) else None
        parts.append(
            f"the last run that moved a file is now run {now}, and the last build"
            f" read run {then}"
        )
    if catalog_differs:
        parts.append("the catalog is not the one the last build read")
    return " and ".join(parts)


def check_the_code(commands: Commands, clone: Path) -> str | None:
    """Check that the bot's own code is a release with its lock file's libraries.

    In this order, the first that fails gives its sentence: the clone has no
    change that is not committed; it is at a tag ``v<version>``; ``gex
    --version`` prints that version; and the environment is the lock file's.

    Parameters
    ----------
    commands : Commands
        Gives ``git`` and ``uv`` (``outside``) and ``gex --version``.
    clone : Path
        The clone that the bot runs from.

    Returns
    -------
    str or None
        None if all four checks passed; else one sentence that says which
        failed.
    """
    code, text = commands.outside("git", "-C", str(clone), "status", "--porcelain")
    if code != 0 or text.strip():
        return "the bot's code is not a clean checkout: git shows a change or fails"
    code, text = commands.outside(
        "git", "-C", str(clone), "describe", "--tags", "--exact-match"
    )
    tag = text.strip()
    if code != 0 or not _TAG.fullmatch(tag):
        return "the bot's code is not at a release tag of the form v1.2.3"
    code, text = commands.output("--version")
    if code != 0 or text.splitlines() != [tag[1:]]:
        return f"gex does not print the version {tag[1:]} of the tag {tag}"
    code, _ = commands.outside(
        "uv",
        "--directory",
        str(clone),
        "sync",
        "--check",
        "--frozen",
        "--all-extras",
        "--dev",
    )
    if code != 0:
        return "the libraries installed are not those of the lock file"
    return None


def new_workspace(
    settings: BotSettings, last: Path, commands: Commands, *, today: str
) -> Path:
    """Make the workspace of a new build (step 8 of the recipe).

    The folder is ``<builds>/<today>``, or with the letter ``b``, ``c``, ...
    added if that folder is there. The ``config.toml`` and the
    ``location_assignments.csv.gz`` of the last build are copied into it,
    then ``gex init`` is given. Nothing is written in ``last``.

    Parameters
    ----------
    settings : BotSettings
        The settings; ``builds`` is the folder of the builds.
    last : Path
        The workspace of the last build.
    commands : Commands
        Gives ``gex init``.
    today : str
        The date, ``YYYY-MM-DD``.

    Returns
    -------
    Path
        The new workspace.

    Raises
    ------
    BuildError
        If a file of ``last`` is missing, no free name is left for the day,
        or ``gex init`` ends with another status than 0.
    """
    names = ("config.toml", "location_assignments.csv.gz")
    for name in names:
        if not (last / name).is_file():
            raise BuildError(f"the last build has no {name}, so a new one cannot begin")
    for letter in ("", *"bcdefghijklmnopqrstuvwxyz"):
        workspace = settings.builds / f"{today}{letter}"
        if not workspace.exists():
            break
    else:
        raise BuildError(f"every name of the day {today} is taken in the builds folder")
    workspace.mkdir(parents=True)
    for name in names:
        shutil.copy(last / name, workspace / name)
    code = commands.step("init", workspace)
    if code != 0:
        raise BuildError(f"gex init of the new workspace ended with status {code}")
    _check_the_configuration(settings, workspace)
    return workspace


def _load(workspace: Path, *, new: bool) -> tuple[Workspace, RunConfig]:
    """Read the configuration of a workspace with the package's own loader.

    Parameters
    ----------
    workspace : Path
        The workspace.
    new : bool
        True for the new workspace: a configuration that cannot be read is
        then the last build's, and the sentence says a person must mend it.

    Returns
    -------
    tuple[Workspace, RunConfig]
        The workspace and its configuration.

    Raises
    ------
    BuildError
        If the configuration cannot be read.
    """
    place = Workspace(workspace)
    try:
        return place, load_config(place.config_path)
    except ConfigError as error:
        if new:
            raise BuildError(
                f"the configuration of the new workspace cannot be read ({error}):"
                f" {_MEND}"
            ) from None
        raise BuildError(
            f"the configuration of the sync's workspace cannot be read ({error})"
        ) from None


def _check_the_configuration(settings: BotSettings, workspace: Path) -> None:
    """Check the new configuration against the sync's (steps 8 and 11 of the recipe).

    The bot numbers with the registry of the sync's folder and with no
    other, so the new workspace must have the sync's source name and root,
    and must not set ``id_registry``, ``files_dir`` or
    ``investigation_catalog``; the sync's own configuration must not set
    ``id_registry``. A copy of the shared registry would
    keep every old id, and check 4 could not see it.

    Parameters
    ----------
    settings : BotSettings
        The settings; ``sync_workspace`` is the sync's workspace.
    workspace : Path
        The new workspace, after ``gex init``.

    Raises
    ------
    BuildError
        If the two source names differ, or the two roots are not the same
        folder, or the new configuration sets one of the three settings, or the
        sync's configuration sets ``id_registry``. The new folder stays as it
        is.
    """
    new_place, new = _load(workspace, new=True)
    sync_place, sync = _load(settings.sync_workspace, new=False)
    if "id_registry" in sync.source_options:
        raise BuildError(
            "the sync's own configuration sets source.id_registry: the bot builds"
            " from the sync's folder, so a person must look at it"
        )
    if new.source != sync.source:
        raise BuildError(
            f"source.name of the new configuration differs from the sync's: {_MEND}"
        )
    try:
        new_root = source_layout(new_place, new).root.resolve()
        sync_root = source_layout(sync_place, sync).root.resolve()
    except ConfigError as error:
        raise BuildError(f"source.root cannot be used ({error}): {_MEND}") from None
    if new_root != sync_root:
        raise BuildError(
            "source.root of the new workspace leads to another folder than the"
            f" sync's, as a relative path is read from the new workspace: {_MEND}"
        )
    for setting in ("id_registry", "files_dir", "investigation_catalog"):
        if setting in new.source_options:
            raise BuildError(
                f"the new configuration sets source.{setting}, but the bot builds"
                f" from the sync's own folder only: {_MEND}"
            )


def registry_of(settings: BotSettings) -> Path:
    """Find the registry of ids of the sync's folder.

    It is found by the layout of that folder (``source_layout``), never by a
    setting of the configuration. Nothing is read: the registry need not
    exist.

    Parameters
    ----------
    settings : BotSettings
        The settings; ``sync_workspace`` is the sync's workspace.

    Returns
    -------
    Path
        ``<root>/<source name>/state/id_registry.db`` of the sync.

    Raises
    ------
    BuildError
        If the sync's configuration cannot be read or its root is no folder.
    """
    place, config = _load(settings.sync_workspace, new=False)
    try:
        return source_layout(place, config).id_registry
    except ConfigError as error:
        raise BuildError(f"the registry of the sync cannot be found: {error}") from None


def build(workspace: Path, commands: Commands, files: Sequence[str]) -> str | None:
    """Give the steps of a build, in the recipe's order (steps 9 to 14).

    The steps are ``index``, ``extract``, ``build-db``, ``curate``,
    ``summary`` and ``vs30``; then ``combine`` if ``combined.db`` is among
    ``files``, and ``combine`` with ``--with-vs30`` if
    ``combined_with_vs30.db`` is. No other option is given to any step.

    Parameters
    ----------
    workspace : Path
        The new workspace.
    commands : Commands
        Gives the steps.
    files : Sequence[str]
        The databases that the build is to make.

    Returns
    -------
    str or None
        None if every step ended with status 0. Else the first line says
        which step ended with which status; the lines after it are the
        package's own refusals, made safe for a note.
    """
    plan: list[tuple[str, tuple[str, ...]]] = [
        (name, ())
        for name in ("index", "extract", "build-db", "curate", "summary", "vs30")
    ]
    if "combined.db" in files:
        plan.append(("combine", ()))
    if "combined_with_vs30.db" in files:
        plan.append(("combine", ("--with-vs30",)))
    for name, options in plan:
        code = commands.step(name, workspace, *options)
        if code != 0:
            said = words.safe("\n".join(commands.errors_of_last_child()))
            first = f"the step {name} ended with status {code}"
            return f"{first}\n{said}" if said else first
    return None


def _fail(why: str) -> Checked:
    """Make the result of a check that failed.

    Parameters
    ----------
    why : str
        The sentence.

    Returns
    -------
    Checked
        Not good, with that sentence.
    """
    return Checked(False, why)


def _count_rows(databases: Path) -> dict[str, int]:
    """Count the rows of the five tables, as check 3 of the recipe does.

    Parameters
    ----------
    databases : Path
        The folder of a build's databases.

    Returns
    -------
    dict[str, int]
        The number of rows of each table.
    """
    connection = read.open_database(databases / _CURATED, databases / _SITE_CONTEXT)
    with contextlib.closing(connection):
        return {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in TABLES
        }


def _quick_check(path: Path) -> list[Any]:
    """Run ``PRAGMA quick_check`` on a connection that cannot write.

    Parameters
    ----------
    path : Path
        A database.

    Returns
    -------
    list[Any]
        The rows that SQLite answered.
    """
    connection = sqlite3.connect(read_only_uri(path), uri=True)
    with contextlib.closing(connection):
        return connection.execute("PRAGMA quick_check").fetchall()


def check_the_build(
    workspace: Path,
    last: Path,
    commands: Commands,
    *,
    clone_commit: str,
    files: Sequence[str],
) -> Checked:
    """Check a new build, as the recipe says. The first check that fails ends it.

    The order: every file of ``files`` and ``as_extracted.db`` is there;
    each has ``build_info.git_commit`` equal to ``clone_commit``; the new
    ``as_extracted.db`` keeps every id of the last one; each file of
    ``files`` passes ``PRAGMA quick_check``; no table has fewer rows than in
    the last build by more than 1 in 100; and ``gex compare --no-values`` of
    the two ``curated.db`` ran to its end.

    Parameters
    ----------
    workspace : Path
        The new workspace.
    last : Path
        The workspace of the last build.
    commands : Commands
        Gives ``gex compare``.
    clone_commit : str
        The commit of the bot's code, whole, as ``build_info`` writes it.
    files : Sequence[str]
        The databases that the build was to make.

    Returns
    -------
    Checked
        Good, with the counts and the lines of the comparison; or not
        good, with one sentence that says which check failed.

    Raises
    ------
    ValueError
        If ``clone_commit`` is not 40 characters of ``0-9a-f``: two builds
        that both say ``unknown``, or a release's name, must never pass as
        equal.
    """
    if not _COMMIT.fullmatch(clone_commit):
        raise ValueError(
            "clone_commit must be a whole commit: 40 characters of 0-9 and a-f"
        )
    new, old = workspace / "databases", last / "databases"
    names = [*files, _AS_EXTRACTED]
    # Check 2 of the recipe: the databases are there.
    missing = [name for name in names if not (new / name).is_file()]
    if missing:
        return _fail(f"the database {missing[0]} is not there")
    # The code of the build: each database names the bot's commit, whole.
    for name in names:
        try:
            commit = schema.read_build_info(new / name).git_commit
        except (ValueError, sqlite3.Error):
            return _fail(f"the database {name} does not say how it was built")
        if commit != clone_commit:
            return _fail(f"the database {name} was not built by the bot's commit")
    # Check 4 of the recipe: the new build kept every id of the last build.
    code, text = commands.output(
        "compare",
        str(old / _AS_EXTRACTED),
        str(new / _AS_EXTRACTED),
        "--ids-only",
        "--no-values",
    )
    found = _IDS_LINE.search(text)
    if found is None:
        return _fail(
            "the line about the ids was not found in the output of gex compare,"
            f" which ended with status {code}"
        )
    if int(found.group(1)) != 0:
        return _fail(
            f"the new build does not keep {found.group(1)} of {found.group(2)}"
            " ids of the last build"
        )
    if code != 0:
        return _fail(f"gex compare of the ids ended with status {code}")
    # Check 5 of the recipe: each database is sound.
    for name in files:
        try:
            answer = _quick_check(new / name)
        except sqlite3.Error:
            return _fail(f"the database {name} could not be checked: it is damaged")
        if answer != [("ok",)]:
            return _fail(f"the database {name} fails PRAGMA quick_check: it is damaged")
    # Check 3 of the recipe: the counts of rows are close to the last build's.
    try:
        counts, before = _count_rows(new), _count_rows(old)
    except (read.ReadError, sqlite3.Error):
        return _fail("the rows of the tables could not be counted")
    for table in TABLES:
        if (before[table] - counts[table]) * 100 > before[table]:
            return _fail(
                f"the table {table} has {counts[table]} rows, down from"
                f" {before[table]}: a fall of more than 1 in 100"
            )
    # What the recipe asks a person to read: the comparison of the curated databases.
    code, text = commands.output(
        "compare", str(old / _CURATED), str(new / _CURATED), "--no-values"
    )
    if code not in (0, 1):
        return _fail(f"gex compare of curated.db ended with status {code}")
    lines = [words.safe(line) for line in text.splitlines() if line.strip()]
    facts = {"counts": counts, "compare_lines": lines[:MAX_COMPARE_LINES]}
    return Checked(True, None, facts)


def keep_a_copy_of_the_registry(
    settings: BotSettings, registry: Path, *, today: str
) -> Path:
    """Keep a dated copy of the registry of ids that nobody can change (step 15).

    The copy is made with SQLite's backup, from a connection that cannot
    write, and then made read-only. A copy of that name is never written
    over.

    Parameters
    ----------
    settings : BotSettings
        The settings; ``registry_copies`` is the folder of the copies.
    registry : Path
        The registry of ids that the build numbered with.
    today : str
        The date, ``YYYY-MM-DD``.

    Returns
    -------
    Path
        ``<registry_copies>/id_registry_<today>.db``.

    Raises
    ------
    BuildError
        If a copy of that name is there already (it is left as it is), the
        registry cannot be read, or the copy cannot be put in its place.
    """
    target = settings.registry_copies / f"id_registry_{today}.db"
    if target.exists():
        raise BuildError(f"a copy of the registry named {target.name} is there already")
    settings.registry_copies.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    try:
        source = sqlite3.connect(read_only_uri(registry), uri=True)
        with contextlib.closing(source):
            copy = sqlite3.connect(partial)
            with contextlib.closing(copy):
                source.backup(copy)
    except sqlite3.Error as error:
        partial.unlink(missing_ok=True)
        raise BuildError(f"the registry of ids cannot be copied: {error}") from None
    partial.chmod(0o444)
    try:
        # A link fails if the name is taken, where a rename would write over it.
        os.link(partial, target)
    except FileExistsError:
        raise BuildError(
            f"a copy of the registry named {target.name} is there already"
        ) from None
    except OSError as error:
        raise BuildError(
            f"the copy of the registry {target.name} cannot be kept: {error}"
        ) from None
    finally:
        partial.unlink(missing_ok=True)
    return target
