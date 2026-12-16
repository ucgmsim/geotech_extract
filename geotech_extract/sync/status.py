"""``gex sync status``: how the sync stands, read without NZGD or the key.

:func:`read_status` reads the sync's store and the lock of its data folder
and says, in one dict, how the sync stands: the last run, its phase, whether
it ended, stopped or was interrupted and why, what the next ``gex sync run``
will do with it (and whether it carries out a plan that
``--allow-large-plan`` let through), where its report is, and the configured
types beside those of the last run that ended as done. ``gex sync status``
prints that dict as JSON (``--json``, for a program that reads it) or as the
lines of :func:`status_lines` (for a person). The README's section "How the
sync stands" lists every key.

It sits beside the sync and never changes the store or its log, never
waits, asks NZGD nothing and reads no key. It holds the source's lock shared
for an instant, without waiting, to learn whether a command holds it alone
(``locks.held_alone``). It opens the store read-only by plain SQL, never
through ``store.Store``, which makes a missing store and brings an old one
to this version: ``immutable``, so that nothing beside the store is read or
made, but where a command cut off left a log with changes in it; then SQLite
must read the log, and, where the caller may write, it writes the log's
index, ``sync.sqlite-shm``, as any reader does. The steps that read a
sync's mirror or catalog open the store by the same function
(``sql.connect_writing_nothing``). So an account that may read the data
folder but not write in it can ask.

Change this file when the sync gains a phase, a kind of run or a class of
stop: what the next run does with each must then be said here, and
``tests/sync/test_status.py`` checks it against what the next run really
does. Be careful that :data:`GOT_PAST_BY_ITSELF` holds only stops the next
run gets past with no person: a program trusts it to decide whether to wake
one.
"""

import contextlib
import json
import os
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract.config import RunConfig
from geotech_extract.fileio import sha256_file
from geotech_extract.locks import Note, held_alone, noted_holders
from geotech_extract.sql import cannot_be_read_without_writing, connect_writing_nothing
from geotech_extract.statements import last_run_that_moved
from geotech_extract.sync import common, model, take_up
from geotech_extract.sync.backoff import MOST_FAILURES
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import (
    SourceLayout,
    _account,
    configured_types,
    source_layout,
)
from geotech_extract.sync.listing import EVENT_LISTED
from geotech_extract.sync.schema import MIGRATIONS, SCHEMA_VERSION
from geotech_extract.times import utc_seconds, utc_text
from geotech_extract.workspace import Workspace

FORMAT = 1
"""The version of the JSON's keys. It changes when a key is taken away or
changes its meaning; a key added does not change it."""

STATES = (
    "no_run_yet",
    "working",
    "done",
    "planned",
    "ended_stopped",
    "waits_for_a_person",
    "next_run_takes_it_up",
    "next_run_ends_it",
    "half_applied",
)
"""How the sync can stand: the values of the key ``state``."""

NEXT_ACTIONS = (
    "begin_a_new_run",
    "take_it_up",
    "end_it_and_begin_a_new_run",
    "finish_it",
    "wait",
    "none",
)
"""What the next ``gex sync run`` does: the values of the key ``next_action``."""

RUNS_NOT_DONE_IN_A_ROW = 3
"""When ``runs_since_last_done`` is this many or more and no person is needed,
the line ``Do:`` says so. A stop that the next run gets past by itself (a
listing short, NZGD's request to slow down) may come back each night: one
by one, such runs need no person, but so many in a row do. The README's
rules for a program name the same number."""

KEYS = (
    "format",
    "data_folder",
    "practice",
    "state",
    "needs_a_person",
    "working_now",
    "held_by",
    "readers",
    "next_action",
    "next",
    "run",
    "run.name",
    "run.kind",
    "run.phase",
    "run.started_at",
    "run.ended_at",
    "run.ended_as",
    "run.note",
    "run.types",
    "run.stopped_by",
    "run.stop_words",
    "run.stopped_at",
    "run.take_up_until",
    "run.report",
    "run.plan",
    "run.log",
    "run.listed_of_type",
    "run.safeguards_let_through",
    "runs_since_last_done",
    "configured_types",
    "last_done",
    "last_done.name",
    "last_done.ended_at",
    "last_done.types",
    "last_done.listed_of_type",
    "configured_not_in_last_done",
    "in_last_done_not_configured",
    "unfinished_verify",
    "unfinished_verify.name",
    "unfinished_verify.started_at",
    "unfinished_verify.types",
    "unfinished_verify.stopped_by",
    "unfinished_verify.stop_words",
    "unfinished_verify.stopped_at",
    "nzgd_wait_until",
    "nzgd_wait_unknown",
    "mirror",
    "mirror.last_run_that_moved",
    "mirror.catalog_sha256",
)
"""Every key of the JSON, in its order; a key of an object inside it comes
after a dot (``run.name``). :func:`read_status` gives them all, in every
state, and the README's table lists them."""

ERROR_KINDS = (
    "older_schema",
    "newer_schema",
    "not_a_sync_store",
    "left_by_a_command_cut_off",
    "other",
)
"""Why the state cannot be read, for a program: the values of ``error.kind``
in the JSON of a failure (:func:`error_status`). ``older_schema``: the store
is of an earlier schema version, which the next ``gex sync run`` brings on;
``newer_schema``: of a later one, which this version of gex does not know;
``not_a_sync_store``: the file is a database but not a sync store;
``left_by_a_command_cut_off``: a command cut off left changes beside the
store, which this account cannot read without writing; ``other``: anything
else, the configuration among it."""

# Each stop is classified by the name of its class, as ``common.note_stop``
# stores it in the run's event ``in phase <phase>, <Class>[: <words>]``.
# The test ``test_every_stop_the_sync_defines_is_classified_once`` fails
# when sync/errors.py, or any module of the sync, defines a stop that is in
# neither tuple: a new class must be decided here. A name in neither tuple
# (an error of the disk, a fault of the code) waits for a person.
GOT_PAST_BY_ITSELF = (
    # Ctrl-C. The run is left at its phase, and the next run takes it up.
    "KeyboardInterrupt",
    # A terminal closed or the machine shut down: gex turns SIGTERM and SIGHUP
    # into SystemExit (cli.py), and the next run takes the run up.
    "SystemExit",
    # The network gave no answer: the next run asks again.
    "TransportError",
    # The tenth failure in a row of NZGD or its file store: the stop is noted
    # at its record, and the next run passes that record by (sync/stops.py).
    "FailuresInARow",
)
"""The stops the next ``gex sync run`` gets past with no person."""

WAITS_FOR_A_PERSON = (
    # Most stops: a safeguard of the plan, a folder that is not as it can be,
    # a request that cannot be sent. Two are told by their words and got past
    # by themselves (_told_by_its_words): NZGD's request to slow down, and a
    # file where a record's folder goes in staging, which the next call's
    # sweep removes.
    "SyncStop",
    # NZGD answered what the sync was not built for: its API changed, and a
    # person adapts the code.
    "UnexpectedAnswer",
    # The listing lacks more known records than max_records_gone: the run is
    # ended, and if the records truly left NZGD, every next run stops the
    # same way until a person raises the limit. A listing that is short (it
    # gave fewer records than NZGD counted) is told by its words, and got
    # past by itself: the next run lists again (_told_by_its_words).
    "ListingInDoubt",
    # A listed file that cannot be given a name in its folder: every next
    # run stops at it until the code changes.
    "UnstorableName",
    # NZGD refuses the key (client.Refused): a person sets a key that works.
    "Refused",
    # The plan cannot be carried out safely (apply.ApplyStop): a person
    # mends the folder of the mirror that the words name.
    "ApplyStop",
    # The store cannot be read or written (store.StoreError, RowRefused): a
    # full disk, the permissions, a damaged file.
    "StoreError",
    "RowRefused",
)
"""The stops that wait for a person before the next ``gex sync run``."""

_DANGEROUS_OPTIONS = (
    "--allow-large-plan",
    "--abandon",
    "--first-build",
    "--allow-mass-retirement",
)
"""Options that carry out or end a run or a build. Status never shows one
from a stop's words (:func:`_first_sentence`): there they come before what
they do, which only the report says. Its own words name two, in one case
only: where the run carries out a plan that ``--allow-large-plan`` let
through, ``Let through:`` names that option, and ``Do:`` names ``--abandon``
with what it does, while the run can still be ended (:func:`_let_through_do`)."""

_SWEPT_BY_THE_NEXT_CALL = "the sweep at the start of the next call removes it"
"""The end of the words of a stop at a file where a record's folder goes in
staging (``fetch._folder_or_none``)."""

_LISTING_SHORT = "the listing is short: "
"""The start of the words of a listing that gave fewer records than NZGD
counted (``listing.list_all``)."""

_LONG_WAIT = re.compile(r": 429; the API asks this client to wait (\d+) s,")
"""The words of a stop at a 429 that asks for more than an hour, and the
seconds NZGD asked for (``NzgdApi._rate_limited``)."""

_LONG_WAIT_STATE = (
    " At the run's last stop NZGD asked for a wait of more than an hour: the"
    " line Do: says when the next run may be given."
)
"""The end of the line ``State:`` after such a stop of a run (:func:`_long_wait`)."""

_VERIFY_WAIT_STATE = (
    " At the last stop of verify {name} NZGD asked for a wait of more than an"
    " hour: the line Do: says when the next run or verify may be given."
)
"""The end of the line ``State:`` after such a stop of a verify that has not
ended (:func:`_long_wait`); ``{name}`` is the verify's name."""

_RECOVER = "docs/tasks/recover-a-stopped-sync.md"
"""The recipe a person reads when a run stopped."""

_PHRASES = {
    "KeyboardInterrupt": "interrupted from the keyboard (Ctrl-C)",
    "TransportError": "no answer from the network",
    "FailuresInARow": f"NZGD or the network failed {MOST_FAILURES} times in a row",
    "UnexpectedAnswer": "NZGD gave an answer the sync was not built for",
    "Refused": "NZGD refuses the key",
    "ListingInDoubt": "the listing is in doubt",
    "UnstorableName": "a name that cannot be stored",
    "ApplyStop": "the plan cannot be carried out safely",
    "StoreError": "the sync's store refused a change",
    "RowRefused": "the sync's store refused a row",
}
"""What stopped a run, by the class of its stop, in words for a person: the
start of the line ``Why:``. ``SystemExit`` is a signal; a ``SyncStop`` says
itself what stopped the run; a class not here is "an error (<class>)"."""


def read_status(
    workspace: Workspace, config: RunConfig, *, now: float
) -> dict[str, Any]:
    """Say how the sync of a workspace stands, changing nothing of it.

    The rule of ``state``, ``needs_a_person`` and ``next_action``, in order:

    1. A ``gex sync`` command holds the lock alone: ``working``; the store
       is not read, since that command is writing it.
    2. No store: ``no_run_yet``; nothing is opened.
    3. An adoption of an earlier version (a run of kind ``baseline``) has
       not ended: ``waits_for_a_person``, and no run can go on.
    4. A run is unfinished at ``apply`` or ``catalog``: ``half_applied``,
       and the next run finishes it.
    5. A run is unfinished before that. If the next run ends it and begins
       a new one (:func:`_next_for_unfinished`): ``next_run_ends_it``.
       Otherwise the next run takes it up: ``next_run_takes_it_up`` or
       ``waits_for_a_person``, by its last stop.
    6. Nothing is unfinished: the last run ended as ``done``, ``planned`` or
       ``stopped`` (``ended_stopped``); the next run begins a new one.

    ``needs_a_person`` is false for ``no_run_yet``, ``working``, ``done``,
    ``planned`` and ``next_run_ends_it``, and follows the last stop
    otherwise (:func:`_got_past_by_itself`). :func:`_decide` decides the
    three together, once, and the words follow from them.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    now : float
        The time, in seconds since the epoch: a run waiting before its fetch
        is taken up only within ``take_up.HOURS`` (24) hours of its start.

    Returns
    -------
    dict[str, Any]
        Every key of the README's table, in its order; null (None) where a
        key does not apply. ``run``, ``last_done`` and ``unfinished_verify``
        are always objects, their values null when there is no such run.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or ``source.types``
        is not set as it must be.
    SyncStop
        If the store cannot be read, is not a sync store, or is of another
        schema version than this one; or if it can be read only by writing
        beside it (a log left by a command cut off), which could not be done
        here. Nothing is changed.
    OSError
        If the lock file cannot be opened for reading, or is a symbolic link.
    """
    status = status_or_error(workspace, config, now=now)
    if "error" in status:
        raise SyncStop(status["error"]["words"])
    return status


def status_or_error(
    workspace: Workspace, config: RunConfig, *, now: float
) -> dict[str, Any]:
    """Say how the sync stands, or why it cannot be told, as :func:`read_status` does.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    dict[str, Any]
        The status, as :func:`read_status` gives it; or, if the store cannot
        be read, is not a sync store, or is of another schema version, the
        object of :func:`error_status`, whose words :func:`read_status`
        raises.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or ``source.types``
        is not set as it must be.
    OSError
        If the lock file cannot be opened for reading, or is a symbolic link.
    """
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    configured = sorted(set(configured_types(config)))
    status = _blank(layout, configured)
    # The lock first: a first run holds it before it has made the store.
    holders = held_alone(layout.lock)
    if holders is not None:
        return _working(_blank(layout, configured), holders)
    # Readers such as gex extract share the lock: they change no state, but
    # a gex sync run given now is refused until they end.
    status["readers"] = _named(noted_holders(layout.lock))
    if not layout.store.is_file():
        status["runs_since_last_done"] = 0
        _set(status, "no_run_yet", "begin_a_new_run", False)
        return status
    adoption, by_itself = None, True
    try:
        # timeout=0: a store that is busy is not waited for.
        with contextlib.closing(
            connect_writing_nothing(layout.store, timeout=0)
        ) as store:
            refused = _refusal(store, layout.store.resolve())
            if refused is None:
                adoption, by_itself = _read_store(store, layout, status)
                status["mirror"]["last_run_that_moved"] = last_run_that_moved(store)
    except sqlite3.Error as error:
        refused = _cannot_read(layout, error)
    # A command that began while the store was read may have changed it under
    # the read, or brought it to this schema version: then what was read is
    # not trusted, and it is working.
    holders = held_alone(layout.lock)
    if holders is not None:
        return _working(_blank(layout, configured), holders)
    if refused is not None:
        return error_status(*refused)
    if layout.catalog.is_file():
        status["mirror"]["catalog_sha256"] = sha256_file(layout.catalog)
    _decide(status, adoption, by_itself, now)
    return status


def error_status(kind: str, words: str) -> dict[str, Any]:
    """Give the JSON of a status that cannot be read: its kind and its one line.

    Parameters
    ----------
    kind : str
        One of :data:`ERROR_KINDS`.
    words : str
        Why, in words for a person: those ``gex sync status`` prints after
        ``Error:``.

    Returns
    -------
    dict[str, Any]
        ``{"format": FORMAT, "error": {"kind": kind, "words": words}}``, the
        words on one line.
    """
    return {
        "format": FORMAT,
        "error": {"kind": kind, "words": " ".join(words.split("\n"))},
    }


def _working(status: dict[str, Any], holders: list[Note]) -> dict[str, Any]:
    """Say that a ``gex sync`` command holds the lock alone: the store is not read.

    Parameters
    ----------
    status : dict[str, Any]
        The status as :func:`_blank` makes it; set in place.
    holders : list[Note]
        The notes of the holders of the lock, as ``locks.held_alone`` gives
        them.

    Returns
    -------
    dict[str, Any]
        The status, its state ``working``.
    """
    status["working_now"] = True
    status["held_by"] = _named(holders)
    status["readers"] = []
    _set(status, "working", "wait", False)
    return status


def _named(notes: list[Note] | None) -> list[dict[str, Any]] | None:
    """Name the holders of the lock, each by its command, process and time.

    Parameters
    ----------
    notes : list[Note] or None
        Their notes; None where the notes cannot be read.

    Returns
    -------
    list[dict[str, Any]] or None
        For each, ``command`` (:func:`_command`), ``pid`` and ``since``;
        None for None.
    """
    if notes is None:
        return None
    named = []
    for note in notes:
        named.append(
            {"command": _command(note.holder), "pid": note.pid, "since": note.since}
        )
    return named


def _command(holder: str) -> str:
    """Name the command that holds the lock, without its options or workspace.

    A holder's words are the command line, such as ``gex sync run --abandon
    <workspace>``; an option there may be one that ends a run, which status
    never shows.

    Parameters
    ----------
    holder : str
        The holder's words, from its note.

    Returns
    -------
    str
        For words that begin ``gex sync``, the first three (``gex sync
        run``); for others that begin ``gex``, the first two (``gex
        extract``); otherwise the words before the first that begins with
        ``-`` or holds a ``/``.
    """
    words = holder.split()
    if words[:2] == ["gex", "sync"]:
        return " ".join(words[:3])
    if words[:1] == ["gex"]:
        return " ".join(words[:2])
    named = []
    for word in words:
        if word.startswith("-") or "/" in word:
            break
        named.append(word)
    return " ".join(named)


def _blank(layout: SourceLayout, configured: list[str]) -> dict[str, Any]:
    """Make the status with every key, as if no run had been read.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    configured : list[str]
        The configured types, sorted, each once.

    Returns
    -------
    dict[str, Any]
        Every key of the JSON, in the order of the README's table.
    """
    return {
        "format": FORMAT,
        "data_folder": str(layout.root.resolve()),
        "practice": os.path.lexists(layout.root / common.PRACTICE_MARKER),
        "state": None,
        "needs_a_person": None,
        "working_now": False,
        "held_by": None,
        "readers": None,
        "next_action": None,
        "next": None,
        "run": {
            "name": None,
            "kind": None,
            "phase": None,
            "started_at": None,
            "ended_at": None,
            "ended_as": None,
            "note": None,
            "types": None,
            "stopped_by": None,
            "stop_words": None,
            "stopped_at": None,
            "take_up_until": None,
            "report": None,
            "plan": None,
            "log": None,
            "listed_of_type": None,
            "safeguards_let_through": None,
        },
        "runs_since_last_done": None,
        "configured_types": configured,
        "last_done": {
            "name": None,
            "ended_at": None,
            "types": None,
            "listed_of_type": None,
        },
        "configured_not_in_last_done": None,
        "in_last_done_not_configured": None,
        "unfinished_verify": {
            "name": None,
            "started_at": None,
            "types": None,
            "stopped_by": None,
            "stop_words": None,
            "stopped_at": None,
        },
        "nzgd_wait_until": None,
        "nzgd_wait_unknown": False,
        "mirror": {"last_run_that_moved": None, "catalog_sha256": None},
    }


def _cannot_read(layout: SourceLayout, error: sqlite3.Error) -> tuple[str, str]:
    """Say why the store cannot be read, and what to do.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    error : sqlite3.Error
        What SQLite said.

    Returns
    -------
    tuple[str, str]
        The kind of the refusal (:data:`ERROR_KINDS`) and its words.
    """
    store, state = layout.store.resolve(), layout.state.resolve()
    if cannot_be_read_without_writing(layout.store, error):
        # Another account is named only where it is not the caller's own: the
        # owner may also be refused, by a folder it may not write in, or by a
        # journal that a store open read-only cannot take in.
        caller, owner = os.geteuid(), layout.state.stat().st_uid
        by, run_as = "", ""
        if caller != owner:
            by = (
                f": gex sync status runs as {_account(caller)}, and the folder is"
                f" owned by {_account(owner)}"
            )
            run_as = f", run as {_account(owner)},"
        return "left_by_a_command_cut_off", (
            f"the sync's store {store} cannot be read without writing"
            f" ({error}): a command that was cut off left changes beside it,"
            f" which SQLite can take in only by writing in {state}, and here it"
            f" could not{by}. The next gex sync run{run_as} takes the changes in,"
            " and then gex sync status can read the store. Nothing was changed"
        )
    return "other", (
        f"the sync's store {store} cannot be read ({error}), so how the"
        " sync stands cannot be told. Nothing was changed"
    )


def _refusal(store: sqlite3.Connection, path: Path) -> tuple[str, str] | None:
    """Refuse a store that is not a sync store of this schema version.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    path : Path
        Its file, for the words.

    Returns
    -------
    tuple[str, str] or None
        None for a sync store of this schema version. Otherwise the kind of
        the refusal (:data:`ERROR_KINDS`) and its words: it has no table
        ``store_info``, or its version is not this one's. An earlier version
        is not brought to this one: only a ``gex sync run`` (or ``verify``)
        does that.
    """
    tables = {name for (name,) in store.execute("SELECT name FROM sqlite_master")}
    if "store_info" not in tables:
        words = f"{path} is not a sync store: it has no table store_info"
        return "not_a_sync_store", words
    versions = store.execute("SELECT schema_version FROM store_info").fetchall()
    found = versions[0][0] if len(versions) == 1 else None
    if found == SCHEMA_VERSION:
        return None
    if found in MIGRATIONS:
        return "older_schema", (
            f"the sync's store {path} is of schema version {found}; this version"
            f" of gex reads schema version {SCHEMA_VERSION}. The next gex sync run"
            " brings it there, one way (copy it aside first if an earlier"
            " version of gex must still open it); gex sync status changes no"
            " store. Nothing was changed"
        )
    newer = isinstance(found, int) and found > SCHEMA_VERSION
    kind = "newer_schema" if newer else "other"
    return kind, (
        f"the sync's store {path} is of schema version {found}, which this"
        f" version of gex does not know (it reads schema version"
        f" {SCHEMA_VERSION}): use the version of gex that wrote it. Nothing was"
        " changed"
    )


_RUN_COLUMNS = (
    "run_id",
    "kind",
    "package_version",
    "started_at",
    "ended_at",
    "phase",
    "note",
    "types",
)
"""The columns of the table ``run`` that status reads."""


def _run_row(
    store: sqlite3.Connection, where: str, *values: Any
) -> dict[str, Any] | None:
    """Read the run of the highest number that meets a condition.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    where : str
        The condition, in SQL, with ``?`` for each value.
    *values : Any
        The values of the condition.

    Returns
    -------
    dict[str, Any] or None
        The run's columns by name, its ``types`` read from JSON into a
        tuple, and its ``name``; None if no run meets the condition.
    """
    columns = ", ".join(_RUN_COLUMNS)
    row = store.execute(
        f"SELECT {columns} FROM run WHERE {where} ORDER BY run_id DESC LIMIT 1",
        values,
    ).fetchone()
    if row is None:
        return None
    found: dict[str, Any] = dict(zip(_RUN_COLUMNS, row, strict=True))
    found["types"] = tuple(json.loads(found["types"]))
    found["name"] = model.run_name(found["started_at"], found["run_id"])
    return found


def _read_store(
    store: sqlite3.Connection, layout: SourceLayout, status: dict[str, Any]
) -> tuple[str | None, bool]:
    """Fill the status with what the store says of its runs.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    layout : SourceLayout
        The source's folders.
    status : dict[str, Any]
        The status, filled in place.

    Returns
    -------
    tuple[str or None, bool]
        The words of ``model.adoption_left`` if a run of kind ``baseline``
        has not ended (an adoption begun by an earlier version), else None;
        and whether the next run gets past the last stop of the run shown
        with no person (:func:`_got_past_by_itself`; true if there is none).

    Raises
    ------
    sqlite3.Error
        If it cannot be read.
    """
    kind_run = model.KIND_RUN
    unfinished = _run_row(store, "kind = ? AND ended_at IS NULL", kind_run)
    ended = _run_row(store, "kind = ? AND ended_at IS NOT NULL", kind_run)
    done = _run_row(store, "kind = ? AND phase = ?", kind_run, model.DONE)
    run = unfinished if unfinished is not None else ended
    by_itself = True
    if run is not None:
        by_itself = _fill_run(store, layout, status["run"], run)
    if done is not None:
        status["last_done"] = {
            "name": done["name"],
            "ended_at": done["ended_at"],
            "types": list(done["types"]),
            "listed_of_type": _listed_of_type(store, done["run_id"], done["types"]),
        }
        configured = set(status["configured_types"])
        status["configured_not_in_last_done"] = sorted(configured - set(done["types"]))
        status["in_last_done_not_configured"] = sorted(set(done["types"]) - configured)
    # Every run of kind run after the last done, or all of them if none is.
    after = 0 if done is None else done["run_id"]
    (count,) = store.execute(
        "SELECT count(*) FROM run WHERE kind = ? AND run_id > ?", (kind_run, after)
    ).fetchone()
    status["runs_since_last_done"] = count
    verify = _run_row(store, "kind = ? AND ended_at IS NULL", model.KIND_VERIFY)
    if verify is not None:
        # The stop that ended its last call, as for a run: none if a call
        # took the verify up after it (a verify waits between two calls).
        stopped_by, words, stopped_at = _last_stop(store, verify["run_id"])
        status["unfinished_verify"] = {
            "name": verify["name"],
            "started_at": verify["started_at"],
            "types": list(verify["types"]),
            "stopped_by": stopped_by,
            "stop_words": _first_sentence(words) or None,
            "stopped_at": stopped_at,
        }
    done_at = None if done is None else done["ended_at"]
    status["nzgd_wait_until"], status["nzgd_wait_unknown"] = _nzgd_wait(store, done_at)
    baseline = _run_row(store, "kind = ? AND ended_at IS NULL", model.KIND_BASELINE)
    if baseline is None:
        return None, by_itself
    return model.adoption_left(baseline["package_version"]), by_itself


def _fill_run(
    store: sqlite3.Connection,
    layout: SourceLayout,
    shown: dict[str, Any],
    run: Mapping[str, Any],
) -> bool:
    """Fill the status's ``run`` with a run, its last stop and its files.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    layout : SourceLayout
        The source's folders.
    shown : dict[str, Any]
        The status's ``run``, filled in place.
    run : Mapping[str, Any]
        The run's columns, as :func:`_run_row` gives them.

    Returns
    -------
    bool
        Whether the next run gets past the run's last stop with no person,
        told from the stop's words whole (:func:`_got_past_by_itself`).
    """
    ended = run["ended_at"] is not None
    shown["name"] = run["name"]
    shown["kind"] = run["kind"]
    shown["phase"] = run["phase"]
    shown["started_at"] = run["started_at"]
    shown["ended_at"] = run["ended_at"]
    shown["ended_as"] = run["phase"] if ended else None
    shown["note"] = run["note"] or None
    shown["types"] = list(run["types"])
    stopped_by, words, stopped_at = _last_stop(store, run["run_id"])
    if stopped_by is not None:
        shown["stopped_by"] = stopped_by
        shown["stop_words"] = _first_sentence(words) or None
        shown["stopped_at"] = stopped_at
    if not ended and run["phase"] not in model.CARRYING_OUT_PHASES:
        as_begun = model.Run(
            run_id=run["run_id"],
            kind=run["kind"],
            name=run["name"],
            phase=run["phase"],
            started_at=run["started_at"],
            types=run["types"],
        )
        shown["take_up_until"] = take_up.deadline(as_begun)
    folder = layout.run_dir(run["name"]).resolve()
    for key, file in (
        ("report", common.REPORT_FILE),
        ("plan", common.PLAN_FILE),
        ("log", common.LOG_FILE),
    ):
        if (folder / file).is_file():
            shown[key] = str(folder / file)
    if _has_event(store, run["run_id"], EVENT_LISTED):
        shown["listed_of_type"] = _listed_of_type(store, run["run_id"], run["types"])
    if not ended and run["phase"] in model.CARRYING_OUT_PHASES:
        # Its plan is final: the next run carries it out as it stands.
        shown["safeguards_let_through"] = _let_through(store, run["run_id"]) or None
    return _got_past_by_itself(stopped_by, words)


def _last_stop(
    store: sqlite3.Connection, run_id: int
) -> tuple[str | None, str, str | None]:
    """Read the stop that ended a run's last call, if it noted one.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    run_id : int
        The run.

    Returns
    -------
    tuple[str or None, str, str or None]
        The name of the stop's class, its words whole (empty if it had
        none) and when it stopped, from the run's last event of kind
        ``stopped``; ``(None, "", None)`` if the run was taken up or ended by
        hand after that event, or has none: its last call was cut off with
        no word (a crash, a kill, a power cut), or a person ended it.
    """
    last = store.execute(
        "SELECT at, kind, words FROM event WHERE run_id = ? AND kind IN (?, ?, ?)"
        " ORDER BY event_id DESC LIMIT 1",
        (
            run_id,
            common.EVENT_STOPPED,
            common.EVENT_TAKEN_UP,
            common.ABANDONED_BY_HAND,
        ),
    ).fetchone()
    if last is None or last[1] != common.EVENT_STOPPED:
        return None, "", None
    at, _, words = last
    stopped_by, said = _stop_parts(words)
    return stopped_by, said, at


def _stop_parts(words: str) -> tuple[str, str]:
    """Split the words of an event of kind ``stopped`` into the stop's class and words.

    Parameters
    ----------
    words : str
        The event's words, as ``common.note_stop`` writes them: ``in phase
        <phase>, <Class>`` and, if the stop said any, ``: <words>``.

    Returns
    -------
    tuple[str, str]
        The name of the stop's class, and its words whole (empty if it had
        none).
    """
    _, _, after_phase = words.partition(", ")
    stopped_by, _, said = after_phase.partition(": ")
    return stopped_by, said


def _nzgd_wait(
    store: sqlite3.Connection, done_at: str | None
) -> tuple[str | None, bool]:
    """Find the end of the latest wait of more than an hour that NZGD asked for.

    It reads every stop since the last run that ended as done, of runs and
    of verifies, ended or not: also a stop after which a call took the run
    up, the next run ended it, or a person ended it by hand. None of these
    ended as done, and a wait holds from the time NZGD asked for it,
    whatever happened to the run since. So the end is kept in the three
    cases in which the lines for a person name the wait no longer
    (:func:`_long_wait`). A run that ended as done after a stop asked NZGD
    and was answered: the older stop's wait no longer tells anything, and
    is left out. So a wait whose end no clock can show is cleared by such a
    run too. No clock is read: the end is given also when it has passed.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    done_at : str or None
        When the last run of kind ``run`` that ended as done ended, in UTC
        (``last_done.ended_at``). A verify can stop later in that same second,
        so keep ties. Read every stop if no run ended as done.

    Returns
    -------
    tuple[str or None, bool]
        The latest end of such a wait, in UTC, each counted from its stop
        (:func:`_asked_at`), or None if no stop asked for such a wait, or no
        clock can show the end of any; and True if no clock can show the end
        of one of these waits.

    Raises
    ------
    sqlite3.Error
        If it cannot be read.
    """
    # Times are kept as YYYY-MM-DDTHH:MM:SSZ, so later text is a later time.
    rows = store.execute(
        "SELECT at, words FROM event WHERE kind = ? AND (? IS NULL OR at >= ?)"
        " ORDER BY event_id",
        (common.EVENT_STOPPED, done_at, done_at),
    ).fetchall()
    ends, unknown = [], False
    for at, words in rows:
        stopped_by, said = _stop_parts(words)
        stop = {
            "stopped_by": stopped_by,
            "stop_words": _first_sentence(said),
            "stopped_at": at,
        }
        # verify=None also for a verify's stop: only the end of its wait is
        # kept here, and the name that _Wait keeps is not read.
        wait = _asked_at(stop, verify=None)
        if wait is None:
            continue
        if wait.until is None:
            unknown = True
        else:
            ends.append(wait.until)
    latest = max(ends, key=utc_seconds) if ends else None
    return latest, unknown


def _first_sentence(words: str) -> str:
    """Give the first sentence of a stop's words, without an option that ends a run.

    A stop at the plan names, after its first sentence, the options that
    would carry the plan out or end the run (:data:`_DANGEROUS_OPTIONS`):
    status never shows them from a stop's words, in its lines or its JSON.
    The report gives the words whole, with what each option does. (Status
    names two of them in words of its own, in one case only: see
    :data:`_DANGEROUS_OPTIONS`.)

    Parameters
    ----------
    words : str
        The stop's words, whole.

    Returns
    -------
    str
        The words up to the first ``". "``, cut before any such option,
        without a full stop at the end; empty if there are none.
    """
    first, _, _ = words.partition(". ")
    for option in _DANGEROUS_OPTIONS:
        if option in first:
            first = first[: first.index(option)].rstrip(" ,;:(")
    return first.rstrip(".")


def _has_event(store: sqlite3.Connection, run_id: int, kind: str) -> bool:
    """Tell whether a run has an event of a kind.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    run_id : int
        The run.
    kind : str
        The kind of event.

    Returns
    -------
    bool
        True if it has one.
    """
    found = store.execute(
        "SELECT 1 FROM event WHERE run_id = ? AND kind = ? LIMIT 1", (run_id, kind)
    ).fetchone()
    return found is not None


def _let_through(store: sqlite3.Connection, run_id: int) -> list[str]:
    """Read the safeguards that ``--allow-large-plan`` let through for a run's plan.

    ``sync/run.py::_Running._through_the_safeguards`` notes one event of kind
    ``common.EVENT_LET_THROUGH`` for each safeguard, its words the finding.
    A run whose plan was let through more than once (the apply's check of
    the plan refused it the first time) has each finding more than once.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    run_id : int
        The run.

    Returns
    -------
    list[str]
        The words of each safeguard, once, in the order they were noted;
        empty if none was let through.
    """
    rows = store.execute(
        "SELECT words FROM event WHERE run_id = ? AND kind = ? ORDER BY event_id",
        (run_id, common.EVENT_LET_THROUGH),
    ).fetchall()
    return list(dict.fromkeys(words for (words,) in rows))


def _listed_of_type(
    store: sqlite3.Connection, run_id: int, types: tuple[str, ...]
) -> dict[str, int]:
    """Count the records of each of a run's types that its listing gave.

    The query is that of ``Store.listed_of_type``, repeated here because a
    ``Store`` is never opened by status.

    Parameters
    ----------
    store : sqlite3.Connection
        The store, open read-only.
    run_id : int
        The run, whose listing reached its end.
    types : tuple[str, ...]
        The types the run kept.

    Returns
    -------
    dict[str, int]
        For each of those types, in order, how many records the listing
        gave of it (0 for none).
    """
    listed = dict(
        store.execute(
            "SELECT type, count(*) FROM listed_record WHERE run_id = ?"
            " GROUP BY type ORDER BY type",
            (run_id,),
        ).fetchall()
    )
    counts = {}
    for record_type in types:
        counts[record_type] = listed.get(record_type, 0)
    return counts


def _got_past_by_itself(stopped_by: str | None, words: str) -> bool:
    """Tell whether the next run gets past a run's last stop with no person.

    Parameters
    ----------
    stopped_by : str or None
        The name of the stop's class; None if the run's last call noted no
        stop.
    words : str
        The stop's words, whole.

    Returns
    -------
    bool
        True if its last call noted no stop (it was cut off, or a person
        ended it by hand), or the stop's class is in
        :data:`GOT_PAST_BY_ITSELF`, or it is one of the stops told by their
        words (:func:`_told_by_its_words`); False for any other class, a
        class unknown here among them.
    """
    if stopped_by is None:
        return True
    if stopped_by in GOT_PAST_BY_ITSELF:
        return True
    return _told_by_its_words(stopped_by, words)


def _told_by_its_words(stopped_by: str, words: str) -> bool:
    """Tell a stop of a class that waits for a person, but that the next run gets past.

    Three stops, of classes that most often wait for a person, are got past
    by the next run with no person, and are told by their words; each test
    that makes one on the fake fails when the sync's words change:

    - NZGD's request to slow down, a ``SyncStop`` (:func:`_is_a_slow_down`).
    - A file or a link where the folder of a record goes in staging, a
      ``SyncStop`` (``fetch._folder_or_none``): the sweep at the start of the
      next call removes it. One in place of staging itself waits for a
      person.
    - A listing that is short, a ``ListingInDoubt`` (``listing.list_all``):
      the run is ended, and the next lists again. One that lacks more known
      records than ``max_records_gone`` waits for a person.

    Parameters
    ----------
    stopped_by : str
        The name of the stop's class.
    words : str
        The stop's words, whole.

    Returns
    -------
    bool
        True if the stop is one of the three.
    """
    if stopped_by == "SyncStop":
        return _is_a_slow_down(words) or _SWEPT_BY_THE_NEXT_CALL in words
    if stopped_by == "ListingInDoubt":
        return words.startswith(_LISTING_SHORT)
    return False


def _is_a_slow_down(words: str) -> bool:
    """Tell whether a stop's words are those of NZGD's request to slow down.

    The client stops at the third 429 of a run, or at one that asks for more
    than an hour, with a ``SyncStop`` whose words are ``GET <request>: 429;
    ...`` (``NzgdApi._rate_limited``). The wait NZGD asked for is kept in the
    store, so the next run waits it out (an hour at most) and goes on. It is
    one of the stops told by their words (:func:`_told_by_its_words`). Where
    NZGD asked for more than an hour, the next run can still go on with no
    person, but not before the rest of that wait has passed: the lines for a
    person say when (:func:`_long_wait`).

    Parameters
    ----------
    words : str
        The words of a ``SyncStop``.

    Returns
    -------
    bool
        True if they are those of a 429.
    """
    request, _, rest = words.partition(": ")
    return request.startswith("GET ") and rest.startswith("429; ")


def _decide(
    status: dict[str, Any], adoption: str | None, by_itself: bool, now: float
) -> None:
    """Decide the state, what the next run does, and whether a person must look.

    The three are decided here together, once, and :func:`_set` derives the
    words from them, so that they cannot disagree (rules 3 to 6 of
    :func:`read_status`).

    Parameters
    ----------
    status : dict[str, Any]
        The status, its runs read; set in place.
    adoption : str or None
        The words of an adoption that has not ended, if any.
    by_itself : bool
        Whether the next run gets past the run's last stop with no person.
    now : float
        The time, in seconds since the epoch.
    """
    run = status["run"]
    if adoption is not None:
        _set(status, "waits_for_a_person", "none", True, adoption=adoption)
        return
    if run["name"] is None:
        _set(status, "no_run_yet", "begin_a_new_run", False)
        return
    if run["ended_at"] is not None:
        if run["ended_as"] == model.DONE:
            _set(status, "done", "begin_a_new_run", False)
        elif run["ended_as"] == model.PLANNED:
            _set(status, "planned", "begin_a_new_run", False)
        else:
            _set(status, "ended_stopped", "begin_a_new_run", not by_itself)
        return
    if run["phase"] in model.APPLYING_PHASES:
        _set(status, "half_applied", "finish_it", not by_itself)
        return
    action = _next_for_unfinished(run, status["configured_types"], now)
    if action == "end_it_and_begin_a_new_run":
        # The old stop no longer matters: the run is ended, and the new run
        # meets every safeguard again.
        _set(status, "next_run_ends_it", action, False)
    elif by_itself:
        _set(status, "next_run_takes_it_up", action, False)
    else:
        _set(status, "waits_for_a_person", action, True)


def _next_for_unfinished(
    run: Mapping[str, Any], configured: list[str], now: float
) -> str:
    """Say what the next run does with a run unfinished before its apply.

    It is the rule of ``take_up.current_run``: from its fetch on, a run is
    taken up whatever its age and its types; before it, only if it began
    less than ``take_up.HOURS`` (24) hours before ``now`` and keeps the
    configured types.

    Parameters
    ----------
    run : Mapping[str, Any]
        The status's ``run``.
    configured : list[str]
        The configured types, sorted, each once (as a run keeps them).
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    str
        ``take_it_up`` or ``end_it_and_begin_a_new_run``.
    """
    if run["phase"] in model.CARRYING_OUT_PHASES:
        return "take_it_up"
    late = now >= utc_seconds(run["take_up_until"])
    if late or run["types"] != configured:
        return "end_it_and_begin_a_new_run"
    return "take_it_up"


def _set(
    status: dict[str, Any],
    state: str,
    action: str,
    needs_a_person: bool,
    *,
    adoption: str | None = None,
) -> None:
    """Set ``state``, ``next_action`` and ``needs_a_person``, and the words of ``next``.

    Parameters
    ----------
    status : dict[str, Any]
        The status; set in place.
    state : str
        One of :data:`STATES`.
    action : str
        One of :data:`NEXT_ACTIONS`.
    needs_a_person : bool
        Whether a person must look before the next run can get on.
    adoption : str or None
        The words of an adoption that has not ended, for ``none``.
    """
    status["state"] = state
    status["next_action"] = action
    status["needs_a_person"] = needs_a_person
    status["next"] = _next_words(status, adoption)


def _next_words(status: Mapping[str, Any], adoption: str | None) -> str:
    """Say what the next ``gex sync run`` does, in words for a person.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status, its state, next action and ``needs_a_person`` set.
    adoption : str or None
        The words of an adoption that has not ended, for ``none``.

    Returns
    -------
    str
        A sentence, without its full stop.
    """
    run = status["run"]
    action = status["next_action"]
    command = model.RUN_COMMAND
    again = "; it stopped there before, and stops the same way until a person fixes the cause"
    if action == "begin_a_new_run":
        return f"the next {command} begins a new run, which lists NZGD from the start"
    if action == "wait":
        return "wait until the command ends, then ask gex sync status again"
    if action == "none":
        return f"the next {command} is refused, and so is every other: {adoption}"
    if action == "finish_it":
        words = (
            f"the next {command} takes run {run['name']} up at its phase"
            f" {run['phase']} and tries to finish it; it needs no key and asks"
            " NZGD nothing"
        )
        return words + again if status["needs_a_person"] else words
    if action == "take_it_up" and run["take_up_until"] is None:
        words = (
            f"the next {command} takes run {run['name']} up at its phase"
            f" {run['phase']}, whatever its age, with the types it began with"
        )
        return words + again if status["needs_a_person"] else words
    if action == "take_it_up":
        words = (
            f"the next {command} takes run {run['name']} up at its phase"
            f" {run['phase']}, if it is given before {run['take_up_until']}"
            f" ({take_up.HOURS} hours after the run began) and the configured"
            " types stay as they are; else it ends the run and begins a new one"
        )
        return words + again if status["needs_a_person"] else words
    if run["types"] != status["configured_types"]:
        why = "it kept other types than those configured now"
    else:
        why = f"it began {take_up.HOURS} hours ago or more"
    return (
        f"the next {command} ends run {run['name']} ({why}) and begins a new"
        " run, which lists NZGD from the start"
    )


def status_lines(status: Mapping[str, Any]) -> list[str]:
    """Say how the sync stands in lines for a person, from what :func:`read_status` gives.

    Each line begins with what it is about: ``Data folder:``, ``State:``,
    ``Readers:``, ``Run:``, ``Why:``, ``Let through:``, ``Types:`` (with the
    lines under it, indented), ``Next:``, ``Do:``, ``Report:``, ``Plan:``,
    ``Log:`` and ``Read:``. A line that has nothing to say is left out. On a
    practice data folder (``practice``), a line after ``Data folder:`` says
    so, and names the practice command. ``Why:`` gives the stop's first
    sentence only, without an option that carries out or ends a run. Only
    where the run carries out a plan that ``--allow-large-plan`` let through
    (``run.safeguards_let_through``) do the lines name options: ``Let
    through:`` names that one, and ``Do:`` names ``--abandon`` while the run
    can still be ended. ``Read:`` is there where a person must look, where a
    plan was let through, and where NZGD asked for a wait of more than an
    hour (:func:`_long_wait`): at the run's last stop or, where no run has
    begun since, at the last stop of a verify that has not ended. ``State:``
    and ``Do:`` then say so, and ``Do:`` names the time the wait ends.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    list[str]
        The lines, without their newlines.
    """
    run = status["run"]
    lines = [f"Data folder: {status['data_folder']}"]
    if status["practice"]:
        lines.append(
            "This is a practice data folder: the steps that ask NZGD run with"
            " python -m tests.sync.practice run."
        )
    # NZGD's long wait is worked out once: State:, Do: and Read: tell of it.
    wait = _long_wait(status)
    state = _state_words(status, wait)
    if wait is not None and wait.verify is not None:
        state += _VERIFY_WAIT_STATE.format(name=wait.verify)
    lines.append(f"State: {state}")
    if status["readers"]:
        lines.append(
            f"Readers: {_holders_words(status['readers'])}. They read the mirror"
            f" or the catalog: a {model.RUN_COMMAND} given now is refused until"
            " they end."
        )
    elif status["readers"] is None:
        lines.append(
            f"Readers: not known: their notes cannot be read here. A"
            f" {model.RUN_COMMAND} given now is refused while a gex index or a"
            " gex extract reads the mirror or the catalog."
        )
    if run["name"] is not None:
        lines.append(f"Run: {_run_words(run)}")
    why = _why(status)
    if why is not None:
        lines.append(f"Why: {why}")
    let_through = run["safeguards_let_through"]
    if let_through:
        lines.append(
            f"Let through: --allow-large-plan let the plan of run {run['name']}"
            f" through {common.counted(len(let_through), 'safeguard')}:"
            f" {'; '.join(let_through)}."
        )
    if status["state"] != "working":
        lines += _type_lines(status)
    lines.append(f"Next: {status['next']}.")
    lines.append(f"Do: {_do(status, wait)}{_runs_not_done(status)}")
    for key, title in (("report", "Report"), ("plan", "Plan"), ("log", "Log")):
        if run[key] is not None:
            lines.append(f"{title}: {run[key]}")
    if status["needs_a_person"] or let_through or wait is not None:
        lines.append(f"Read: {_RECOVER}")
    return lines


@dataclass(frozen=True)
class _Wait:
    """A wait of more than an hour that NZGD asked for at a stop.

    Attributes
    ----------
    seconds : int
        The seconds NZGD asked for.
    until : str or None
        The time they end, in UTC, counted from the stop; None where no
        clock can show it (the client reads up to 20 digits of seconds).
    stopped_at : str
        When the run or the verify stopped, in UTC.
    verify : str or None
        The name of the verify that stopped; None where a run stopped.
    """

    seconds: int
    until: str | None
    stopped_at: str
    verify: str | None


def _long_wait(status: Mapping[str, Any]) -> _Wait | None:
    """Give the wait of more than an hour that NZGD asked for and that still counts.

    The client stops at a 429 that asks for more than an hour, and the store
    holds back for an hour only (``NzgdApi._rate_limited``). The next run
    gets past that stop with no person, so the wait does not make
    ``needs_a_person`` true; but a command given after one hour would ask
    NZGD before the wait has passed. So the lines for a person say when the
    next command may be given: :func:`status_lines` works the wait out once,
    and gives it to :func:`_state_words` and :func:`_do`.

    Two stops can hold such a wait:

    - The last stop of a run that has not ended and waits for the next run
      (``next_run_takes_it_up``, ``next_run_ends_it``).
    - The last stop of a verify that has not ended, in the states where
      every run has ended or none has begun (``no_run_yet``, ``done``,
      ``planned``, ``ended_stopped``). No run waits for a verify, so a
      ``gex sync run`` could be given before the wait has passed. Once a
      run has begun after the verify stopped, the verify's wait is not
      given: where that run asked NZGD, how it went tells more than the
      older stop. (A run that has not ended began after the verify's last
      call: a verify is refused while a run has not ended.)

    Each wait is read from one stop alone: the one that ended the last
    call (:func:`_last_stop`). So a later call that asked NZGD nothing
    hides a wait that still holds: a command given too early and cut off
    (Ctrl-C, a kill) while the store held back, be it the next call of the
    same run or verify, or a run begun after the verify stopped. An end by
    hand hides it too. The README names these limits under "What status
    cannot see", and the report keeps every stop in its list of events.

    A program reads the key ``nzgd_wait_until`` instead (:func:`_nzgd_wait`):
    it is read from every stop since the last run that ended as done, and
    keeps the wait in each of these cases until a run ends as done.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    _Wait or None
        The wait; None if neither stop is such a stop, or the state is
        another (a command works now, a run is half applied or waits for a
        person, an adoption has not ended).
    """
    run, state = status["run"], status["state"]
    if state in ("next_run_takes_it_up", "next_run_ends_it"):
        return _asked_at(run, verify=None)
    if state not in ("no_run_yet", "done", "planned", "ended_stopped"):
        return None
    verify = status["unfinished_verify"]
    wait = _asked_at(verify, verify=verify["name"])
    if wait is None or run["started_at"] is None:
        return wait
    if utc_seconds(run["started_at"]) > utc_seconds(wait.stopped_at):
        return None
    return wait


def _asked_at(stopped: Mapping[str, Any], *, verify: str | None) -> _Wait | None:
    """Read a wait of more than an hour from the last stop of a run or a verify.

    Parameters
    ----------
    stopped : Mapping[str, Any]
        The status's ``run`` or ``unfinished_verify``: its keys
        ``stopped_by``, ``stop_words`` and ``stopped_at``.
    verify : str or None
        The verify's name, or None for a run.

    Returns
    -------
    _Wait or None
        The wait, if the stop's words are those of a 429 that asked for
        more than an hour (:data:`_LONG_WAIT`); else None.
    """
    if stopped["stopped_by"] != "SyncStop":
        return None
    found = _LONG_WAIT.search(stopped["stop_words"] or "")
    if found is None:
        return None
    seconds = int(found.group(1))
    try:
        until = utc_text(utc_seconds(stopped["stopped_at"]) + seconds)
    except (ValueError, OverflowError, OSError):
        until = None
    return _Wait(seconds, until, stopped["stopped_at"], verify)


def _do(status: Mapping[str, Any], wait: _Wait | None) -> str:
    """Say what the person does now, in the line ``Do:``.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.
    wait : _Wait or None
        NZGD's long wait that still counts, as :func:`_long_wait` gives it.

    Returns
    -------
    str
        A sentence, with its full stop; then, where the run carries out a
        plan that ``--allow-large-plan`` let through, those of
        :func:`_let_through_do`.
    """
    state = status["state"]
    command = model.RUN_COMMAND
    if state == "working":
        return "nothing: wait until that command ends, then ask gex sync status again."
    if status["next_action"] == "none":
        return (
            "finish the adoption with the version of gex that began it; the page"
            " under Read: says how."
        )
    let_through = _let_through_do(status)
    if status["needs_a_person"] and state == "half_applied":
        return (
            f"read the report, fix what its stop names, then give {command}, which"
            " finishes the run; until then gex index and gex extract are refused."
            " The page under Read: says how, stop by stop."
        ) + let_through
    if status["needs_a_person"]:
        words = (
            f"read the report, fix what its stop names, then give {command};"
            " the page under Read: says how, stop by stop."
        ) + let_through
        if wait is not None:
            # A verify's: a run that waits for a person has no such wait.
            after = _after_the_wait(wait)
            words += f" {after[0].upper()}{after[1:]}"
        return words
    if state == "half_applied":
        return (
            f"give {command} soon: it finishes the run, with no key, and gex index"
            " and gex extract are refused until it has."
        ) + let_through
    if wait is not None:
        first = _after_the_wait(wait)
        if let_through:
            first += " Read the plan (the file under Plan:) before you give it."
            return first + let_through
        if wait.verify is not None:
            return first
        return first + _then(status, wait)
    if state == "next_run_takes_it_up" and let_through:
        first = f"read the plan (the file under Plan:) before you give {command}."
        return first + let_through
    if state == "next_run_takes_it_up":
        return f"give {command} when you choose: it goes on with the run by itself."
    if state == "next_run_ends_it":
        return f"give {command} when you choose: it ends this run and begins a new one."
    return f"nothing is needed; give {command} when you want the next sync."


def _after_the_wait(wait: _Wait) -> str:
    """Say, in ``Do:``, that the next command is given only after NZGD's long wait.

    Parameters
    ----------
    wait : _Wait
        The wait, as :func:`_long_wait` gives it.

    Returns
    -------
    str
        A sentence, with its full stop: it names the time the wait ends, or,
        where no clock can show that time, the stop the wait is counted
        from. After a stop of a verify it names both commands, since the
        wait holds for each.
    """
    run, verify = model.RUN_COMMAND, model.VERIFY_COMMAND
    if wait.verify is not None:
        stopped = f"verify {wait.verify} stopped ({wait.stopped_at})"
        if wait.until is None:
            return (
                f"give {run} or {verify} only after the wait of {wait.seconds} s"
                " that NZGD asked for has passed, counted from the time"
                f" {stopped}: by itself the next command holds back for an hour"
                " at most."
            )
        return (
            f"give {run} or {verify} only after {wait.until}: NZGD asked for a"
            f" wait of {wait.seconds} s when {stopped}, and by itself the next"
            " command holds back for an hour at most."
        )
    if wait.until is None:
        return (
            f"give {run} only after the wait under Why: has passed, counted"
            f" from the time the run stopped ({wait.stopped_at}): by itself the"
            " next run holds back for an hour at most."
        )
    return (
        f"give {run} only after {wait.until}: NZGD asked for a wait of"
        f" {wait.seconds} s when the run stopped ({wait.stopped_at}), and by"
        " itself the next run holds back for an hour at most."
    )


def _then(status: Mapping[str, Any], wait: _Wait) -> str:
    """Say, at the end of ``Do:``, what a run given after NZGD's long wait does.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status, its state ``next_run_takes_it_up`` or ``next_run_ends_it``.
    wait : _Wait
        The wait, asked at the run's last stop, as :func:`_long_wait` gives it.

    Returns
    -------
    str
        A sentence, with a space before it and its full stop. Where the run
        can be taken up only for a time (``run.take_up_until``), it names
        that time.
    """
    if status["state"] == "next_run_ends_it":
        return " It then ends this run and begins a new one."
    deadline = status["run"]["take_up_until"]
    if deadline is None:
        return " It then goes on with the run by itself."
    if _too_late_to_take_up(status, wait):
        return (
            " It then ends this run and begins a new one, since the run can be"
            f" taken up only before {deadline}."
        )
    return f" It then goes on with the run by itself, if it is given before {deadline}."


def _too_late_to_take_up(status: Mapping[str, Any], wait: _Wait) -> bool:
    """Tell whether NZGD's long wait ends when the run can no longer be taken up.

    A run stopped before its fetch is taken up only by a run given before
    ``run.take_up_until`` (:func:`_next_for_unfinished`). ``state`` says what
    a run given now would do: ``next_run_takes_it_up``. But no run should be
    given before the wait ends, and where the wait ends at that time or
    later, the run given then ends this run and begins a new one. The lines
    for a person say so. Both times are in the status: no clock is read.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.
    wait : _Wait
        The wait, as :func:`_long_wait` gives it.

    Returns
    -------
    bool
        True if the state is ``next_run_takes_it_up``, the run can be taken
        up only for a time, and the wait ends at that time or later (also
        where no clock can show the end of the wait).
    """
    deadline = status["run"]["take_up_until"]
    if status["state"] != "next_run_takes_it_up" or deadline is None:
        return False
    until = wait.until
    return until is None or utc_seconds(until) >= utc_seconds(deadline)


def _let_through_do(status: Mapping[str, Any]) -> str:
    """Say, at the end of ``Do:``, that the run carries out a plan let through.

    From its fetch on, a run's plan is final: the next ``gex sync run``
    carries it out with the types the run began with, whatever ``types``
    says now (``take_up.current_run``). Before its apply, nothing of the
    mirror has been moved, and ``--abandon`` ends the run
    (``sync/run.py::_abandon``); from its apply on, the run can only be
    finished.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    str
        Sentences, with a space before them, where the run carries out a
        plan that ``--allow-large-plan`` let through
        (``run.safeguards_let_through``); else nothing.
    """
    run = status["run"]
    if not run["safeguards_let_through"]:
        return ""
    if run["phase"] in model.APPLYING_PHASES:
        return (
            " It carries out a plan that --allow-large-plan let through, and has"
            " begun to move files: the run can no longer be ended, only finished."
        )
    return (
        f" The next {model.RUN_COMMAND} carries this run's plan out as it stands,"
        f" with the types the run began with ({common.named_types(run['types'])}),"
        " whatever types in config.toml says now. If the plan is not right, give"
        f" {take_up.ABANDON_COMMAND} first: it ends the run, and nothing in the"
        " mirror has been moved yet; the page under Read: says how."
    )


def _runs_not_done(status: Mapping[str, Any]) -> str:
    """Say, after ``Do:``, that many runs in a row have not ended as done.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    str
        A sentence, with a space before it, where no person is needed and
        ``runs_since_last_done`` is :data:`RUNS_NOT_DONE_IN_A_ROW` or more;
        else nothing.
    """
    count = status["runs_since_last_done"]
    if status["needs_a_person"] or count is None or count < RUNS_NOT_DONE_IN_A_ROW:
        return ""
    return (
        f" But {count} runs in a row have not ended as done: if that goes on, a"
        " person should read their reports."
    )


def _holders_words(holders: list[dict[str, Any]]) -> str:
    """Name holders of the lock in words: each command, its process and time.

    Parameters
    ----------
    holders : list[dict[str, Any]]
        The holders, as ``held_by`` and ``readers`` give them.

    Returns
    -------
    str
        ``<command> (process <pid>, since <time>)``, joined by ``; ``.
    """
    named = []
    for holder in holders:
        named.append(
            f"{holder['command']} (process {holder['pid']}, since {holder['since']})"
        )
    return "; ".join(named)


def _state_words(status: Mapping[str, Any], wait: _Wait | None) -> str:
    """Say the state in plain words.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.
    wait : _Wait or None
        NZGD's long wait that still counts, as :func:`_long_wait` gives it.

    Returns
    -------
    str
        A sentence.
    """
    state = status["state"]
    run = status["run"]
    if state == "no_run_yet":
        return f"no run of {model.RUN_COMMAND} has begun here yet."
    if state == "working":
        named = _holders_words(status["held_by"]) or "a process that left no note"
        return f"a gex sync command works on this data folder now: {named}."
    if state == "done":
        return "the last run ended as done."
    if state == "planned":
        return "the last run ended as planned: it made its plan and changed nothing."
    if state == "ended_stopped":
        words = f"the last run was ended as stopped ({run['note']})."
        if status["needs_a_person"]:
            words += " A person should look before the next run."
        return words
    long_wait = wait is not None
    if state == "next_run_takes_it_up" and run["safeguards_let_through"]:
        return (
            f"run {run['name']} stopped, and the next {model.RUN_COMMAND} goes on"
            " with it by itself: it carries out the plan that --allow-large-plan"
            " let through, so a person should check that plan first."
        ) + (_LONG_WAIT_STATE if long_wait else "")
    if wait is not None and _too_late_to_take_up(status, wait):
        return (
            f"run {run['name']} stopped, and a {model.RUN_COMMAND} given once"
            " NZGD's wait has passed ends it and begins a new run, which meets"
            " every safeguard again."
        ) + _LONG_WAIT_STATE
    if state == "next_run_takes_it_up" and long_wait:
        return (
            f"run {run['name']} stopped, and the next {model.RUN_COMMAND} goes on"
            " with it by itself."
        ) + _LONG_WAIT_STATE
    if state == "next_run_takes_it_up":
        return (
            f"run {run['name']} stopped, and the next {model.RUN_COMMAND} goes on"
            " with it by itself: no person is needed."
        )
    if state == "next_run_ends_it" and long_wait:
        return (
            f"run {run['name']} has not ended, and the next {model.RUN_COMMAND}"
            " ends it and begins a new run, which meets every safeguard again."
        ) + _LONG_WAIT_STATE
    if state == "next_run_ends_it":
        return (
            f"run {run['name']} has not ended, and the next {model.RUN_COMMAND}"
            " ends it and begins a new run: no person is needed, and the new"
            " run meets every safeguard again."
        )
    if state == "half_applied":
        words = (
            f"run {run['name']} stopped in its {run['phase']}: its plan is half"
            " carried out, and the mirror half applied, so gex index and gex"
            " extract are refused until it is finished."
        )
        if status["needs_a_person"]:
            words += (
                " A person must look first: the next run cannot get past its"
                " stop without one."
            )
        return words
    if run["name"] is None or status["next_action"] == "none":
        return (
            "an adoption begun by an earlier version of the package (gex sync"
            " baseline) has not ended: it waits for a person."
        )
    return (
        f"run {run['name']} stopped, and waits for a person: the next run"
        " cannot get past its stop without one."
    )


def _run_words(run: Mapping[str, Any]) -> str:
    """Name a run, when it began, and its phase or how it ended.

    Parameters
    ----------
    run : Mapping[str, Any]
        The status's ``run``.

    Returns
    -------
    str
        The words after ``Run:``.
    """
    words = f"{run['name']}, begun {run['started_at']}"
    if run["ended_at"] is None:
        return f"{words}, at phase {run['phase']}."
    return f"{words}, ended {run['ended_at']} as {run['ended_as']}."


def _why(status: Mapping[str, Any]) -> str | None:
    """Say why a run stopped, in its first sentence only.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    str or None
        The class of the stop and the first sentence of its words, without an
        option that carries out or ends a run; or that the run was cut off,
        or ended by hand; None for a run that did not stop.
    """
    run = status["run"]
    state = status["state"]
    if state in ("no_run_yet", "working", "done", "planned") or run["name"] is None:
        return None
    if run["stopped_by"] is None:
        if run["ended_at"] is not None:
            return f"it was ended: {run['note']}."
        return (
            "it was cut off (a crash, a kill or a power cut) before it could note"
            " why; the next run takes it up where it was."
        )
    # The first sentence only (:func:`_first_sentence`): the report, whose
    # path follows, gives the words whole.
    words = run["stop_words"] or ""
    stopped_by = run["stopped_by"]
    if stopped_by == "SystemExit":
        return f"ended by a signal ({words})." if words else "ended by a signal."
    if stopped_by == "SyncStop" and words:
        return f"{words}."
    phrase = _PHRASES.get(stopped_by, f"an error ({stopped_by})")
    return f"{phrase}: {words}." if words else f"{phrase}."


def _type_lines(status: Mapping[str, Any]) -> list[str]:
    """Say the configured types beside those of the last run done, and the counts.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    list[str]
        The line ``Types: ...``, then, indented, the types on one side only,
        the records listed of each type by the run and by the last run done,
        and, where a type of the run had no record listed, that this is
        almost always a typo.
    """
    run = status["run"]
    done = status["last_done"]
    configured = common.named_types(status["configured_types"])
    if done["name"] is None:
        lines = [f"Types: configured now {configured}; no run has ended as done yet."]
    else:
        kept = common.named_types(done["types"])
        first = (
            f"Types: configured now {configured}; the last run that ended as done,"
            f" {done['name']}, kept {kept}."
        )
        lines = [first]
        only_now = status["configured_not_in_last_done"]
        only_then = status["in_last_done_not_configured"]
        if only_now or only_then:
            lines.append(
                f"  Configured now but not kept by that run:"
                f" {common.named_types(only_now)}. Kept by that run but not"
                f" configured now: {common.named_types(only_then)}."
            )
    counts = []
    if run["listed_of_type"] is not None and run["name"] != done["name"]:
        counts.append(f"by run {run['name']}, {_counts(run['listed_of_type'])}")
    if done["listed_of_type"] is not None:
        counts.append(f"by run {done['name']}, {_counts(done['listed_of_type'])}")
    if counts:
        lines.append(f"  Records listed of each type: {'; '.join(counts)}.")
    if run["listed_of_type"] is not None and 0 in run["listed_of_type"].values():
        lines.append(
            "  A type with no record listed is almost always a typo in types, in"
            " config.toml."
        )
    return lines


def _counts(listed: Mapping[str, int]) -> str:
    """Write the records listed of each type.

    Parameters
    ----------
    listed : Mapping[str, int]
        The count of each type.

    Returns
    -------
    str
        ``DMT 1, RC 2, SCP 4``.
    """
    return ", ".join(f"{name} {count}" for name, count in listed.items())
