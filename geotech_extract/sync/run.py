"""``gex sync run`` and ``gex sync baseline``: list the source, and plan.

:func:`run` brings together the pieces of a run of the sync. This version
makes the plan only (``--plan-only``): it changes nothing in the mirror.
:func:`baseline`, its sibling, plans the adoption of a folder of files
held before the sync (see below); this version makes its dry run only.

Before anything is asked, the configuration is checked (the source must be
``nzgd``, with ``source.root`` and ``source.types``); the source's folders
are made if absent; the source's lock is held exclusively for the whole run;
the API key is read from the environment variable ``NZGD_API_KEY`` (and
refused if a request header cannot carry it); and the store is opened. A
run is refused while a baseline has not ended: both write the plan and,
later, the mirror. Then the run of kind ``run`` that has not ended is taken
up at its phase if it began less than 24 hours ago and keeps the files of
the types configured now (a run records its types when it begins). Otherwise it
is ended as :data:`~geotech_extract.sync.model.STOPPED`, with the note
``abandoned`` if it began earlier or ``the configured types changed``, and a
new run is begun, with an event that says why.

The phases, each of which a run taken up goes on from:

1. ``LIST``: every record of the source with its files
   (:func:`~geotech_extract.sync.listing.list_all`); a listing that stopped
   goes on after the last record it stored.
2. ``COMPARE``: each known record that the listing lacks is asked for
   directly and the answer noted, unless the run noted it before. If more
   are missing than ``source.sync.max_records_gone``, the run stops before
   any is asked, unless ``--allow-large-plan`` is given; the first that
   still answers stops it at once. Either way the listing is in doubt, and
   the run is ended (see below). Then the listing is compared with the
   store and the mirror (:func:`~geotech_extract.sync.compare.compare`).
3. ``PLAN``: the plan is stored, and written to ``plan.tsv`` beside
   ``report.txt``, a report for a person, in the run's folder; the run ends
   as :data:`~geotech_extract.sync.model.PLANNED`. A run taken up here makes
   its plan again.

While the run works, the records of level INFO and above of the loggers of
``geotech_extract.sync`` go to ``run.log`` in the run's folder, redacted,
whatever level the caller set; a run ended to begin another is said there
too. The listing logs how far it has come every 100 pages. A run that
stops is left unfinished at its phase, so that the next run takes it up; an
event of kind ``stopped`` records why, where the store can still be written,
and the exception goes on to the caller. A run whose listing is in doubt
(:class:`~geotech_extract.sync.errors.ListingInDoubt`: the stops of the
comparison above) is ended as stopped instead, its note saying why, since
taking it up cannot help; the next run lists the source again, with an event
of kind ``new listing`` that names the run ended and why.

**The baseline** (``gex sync baseline``) adopts a folder of files held
before the sync (one sub-folder a record), once, for a store that knows no
record yet. Its dry run changes nothing in the folder, nor in the mirror,
the store's records or its files: it writes only in ``state/`` (and makes
the source's folders, empty, if they are absent). In order:

1. The configuration is checked as for a run. The folder must be a folder,
   given by its own path (not by a symbolic link: ``--apply`` moves it),
   outside the source's folder (not it, not in it, not holding it), on the
   filesystem of the source's folder (the baseline moves files by renames);
   each optional file given must be a file; both are read, and the
   folder's names too (:func:`~geotech_extract.sync.folder.scan`), so that
   what the sync was not built for stops it before anything is asked or
   made.
2. The source's folders are made if absent, its lock is held exclusively,
   and the store is opened. A store that knows a record, or a run of kind
   ``run`` that has not ended, refuses the baseline.
3. The baseline that has not ended is taken up whatever its age, at
   ``LIST``, ``COMPARE`` or ``PLAN``: its listing is dear, and is asked for
   once. One of other types than those configured stops the command (it is
   left as it is). Else a baseline is begun, with an event of kind
   ``inputs`` that names the folder and the two files and counts what was
   read; a later dry run given other inputs is noted by an event of kind
   ``inputs changed``.
4. ``LIST``, as in a run. Then each record of the earlier catalog that is
   ``Published`` there and that the listing lacks is asked for directly
   and the answer noted, unless it was before; if more are lacking than
   ``source.sync.max_records_gone`` none is asked (a baseline has no
   ``--allow-large-plan``), and one that still answers stops the command.
   Either way the baseline is left as it is, for a person to look.
5. The folder is matched to the listing
   (:func:`~geotech_extract.sync.baseline.match`); the plan is stored and
   written to ``plan.tsv`` beside ``report.txt``, and the baseline is left
   unfinished at ``PLAN``, so that a second dry run asks nothing and
   ``--apply`` can follow.

The API key is read only when a request must be made: a dry run whose
listing is complete and whose lacking records are all noted needs none.
When a listing is to be made or gone on with, it is read before the
baseline is begun or taken up, so that without it (or with one a request
header cannot carry) no baseline is begun and one at ``LIST`` is left as it
is, as a run refuses; a record to ask for at a later phase reads it then.
"""

import csv
import logging
import os
import shutil
import textwrap
import time
import zlib
from collections import Counter
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import geotech_extract
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.credentials import get_secret, redact
from geotech_extract.fileio import atomic_path
from geotech_extract.locks import hold
from geotech_extract.logs import RedactingFormatter, say
from geotech_extract.sync import baseline as matching
from geotech_extract.sync import compare, model, plan, times
from geotech_extract.sync.apply import archive_place
from geotech_extract.sync.client import (
    Limiter,
    NzgdApi,
    Transport,
    UrllibTransport,
    sendable_key,
)
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.folder import scan
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.listing import EVENT_LISTED, list_all
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

SOURCE = "nzgd"
"""The one source ``gex sync`` knows."""
KEY_VARIABLE = "NZGD_API_KEY"
"""The environment variable that holds the API key."""
ABANDONED_AFTER = 24 * 3600.0
"""How long after it began, in seconds, an unfinished run is no longer taken up."""
PLAN_FILE = "plan.tsv"
"""The name of a run's plan, in the run's folder."""
REPORT_FILE = "report.txt"
"""The name of a run's report, in the run's folder."""
LOG_FILE = "run.log"
"""The name of a run's log, in the run's folder."""

EVENT_STOPPED = "stopped"
"""The kind of the event of a run that stopped before it ended."""
EVENT_TAKEN_UP = "taken up"
"""The kind of the event of a run taken up after a stop."""
EVENT_ABANDONED = "abandoned run"
"""The kind of the event of a run begun after another was ended as abandoned."""
EVENT_NEW_LISTING = "new listing"
"""The kind of the event of a run begun after the run before was ended as stopped."""
EVENT_TYPES_CHANGED = "types changed"
"""The kind of the event of a run begun after another, of other types, was ended."""
EVENT_INPUTS = "inputs"
"""The kind of the event that names what a baseline was begun with."""
EVENT_INPUTS_CHANGED = "inputs changed"
"""The kind of the event of a baseline taken up with other inputs than the last."""
SHOWN_LINES = 20
"""How many lines of each kind and reason of a baseline's plan its report shows."""

_RUN = "gex sync run"
"""The command of a run of kind ``run``."""
_BASELINE = "gex sync baseline"
"""The command of a run of kind ``baseline``."""
_TAKEN_UP_PHASES = (model.LIST, model.COMPARE, model.PLAN)
"""The phases at which this version takes up a run, or a baseline."""
_LOGGER = "geotech_extract.sync"
"""The logger whose records go to a run's log."""
_traceback_log = logging.getLogger(f"{_LOGGER}.traceback")
_traceback_log.propagate = False
"""The logger of a stop's traceback: to the run's log alone, not to standard error."""
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_WIDTH = 79
"""The longest line of a report, but for a path or a word longer than it."""
_SEEN = "; seen: "
"""What stands between the inputs a baseline was given and what it read of them."""
_FROM_THE_SOURCE = "NZGD"
"""Where a file to fetch comes from, in a baseline's report."""


def _transport() -> Transport:
    """Make the transport of a run: the standard library's HTTPS client.

    Returns
    -------
    Transport
        A new :class:`~geotech_extract.sync.client.UrllibTransport`.
    """
    return UrllibTransport()


def _check_source(workspace: Workspace, config: RunConfig) -> None:
    """Refuse a configuration whose source ``gex sync`` does not know.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``.
    """
    if config.source != SOURCE:
        raise ConfigError(
            f"gex sync knows only the source {SOURCE!r}; the configuration of"
            f" {workspace.root} names {config.source!r}"
        )


def _key() -> str:
    """Read the API key from the environment.

    Returns
    -------
    str
        The key, which a request header can carry.

    Raises
    ------
    MissingSecretError
        If ``NZGD_API_KEY`` is not set.
    SyncStop
        If the key holds a character a request header cannot carry. The
        words hold nothing of the key, and no error is chained.
    """
    key = get_secret(KEY_VARIABLE)
    if not sendable_key(key):
        raise SyncStop(
            f"the environment variable {KEY_VARIABLE} holds a character that"
            " cannot be sent in a request header (only visible ASCII"
            " characters can); nothing was asked"
        )
    return key


def _client(
    store: Store,
    key: str,
    transport: Transport | None,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> NzgdApi:
    """Make the client of the API, its rate counted in the store.

    Parameters
    ----------
    store : Store
        The sync's store.
    key : str
        The API key, as :func:`_key` gives it.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch, for the rate limit.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.

    Returns
    -------
    NzgdApi
        The client.
    """
    return NzgdApi(
        transport if transport is not None else _transport(),
        key,
        Limiter(store, clock=clock, sleep=sleep),
        sleep=sleep,
    )


def run(
    workspace: Workspace,
    config: RunConfig,
    *,
    plan_only: bool,
    allow_large_plan: bool,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """List the source, compare it with the store and the mirror, and plan.

    The steps are those of the module's docstring. Nothing in the mirror is
    changed. One line on standard output names the run, the number of
    actions, the plan and the report.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    plan_only : bool
        Stop once the plan is written. This version does nothing else, and
        does nothing at all without it.
    allow_large_plan : bool
        Let a plan through its safeguards. A plan-only run is not stopped
        by them; the report says that it was given.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch: for the run's times and the
        rate limit.
    sleep : Callable[[float], None]
        Sleeps a number of seconds: for the rate limit and the client's
        waits.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        Without ``plan_only``, before anything is asked or made; if the key
        holds a character a request header cannot carry, before anything is
        asked and no run is begun (the words hold nothing of the key); if a
        baseline has not ended, or the run not ended is at a phase this
        version does not carry out, before anything is asked; or if the run
        must stop (the API refuses the key or answers what is not expected,
        the listing is short, more known records are missing from it than
        ``max_records_gone`` without ``allow_large_plan``, one that is
        missing still answers, the comparison meets what it was not built
        for).
    LockHeldError
        If another holds the source's lock. Nothing is asked.
    MissingSecretError
        If ``NZGD_API_KEY`` is not set. Nothing is asked, and no run begun.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    _check_source(workspace, config)
    if not plan_only:
        raise SyncStop("this version makes the plan only; give --plan-only")
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    layout.create()
    with hold(layout.lock, shared=False, holder=f"{_RUN} {workspace.root}"):
        key = _key()
        with Store(layout.store) as store:
            api = _client(store, key, transport, clock, sleep)
            waiting = store.unfinished_run(model.KIND_BASELINE)
            if waiting is not None:
                raise SyncStop(
                    f"the baseline {waiting.name} has not ended; a run waits for"
                    " it, since both write the plan and, later, the mirror; nothing"
                    " was asked"
                )
            current, ended = _current_run(store, clock, types)
            planning = _Planning(
                api=api,
                store=store,
                run=current,
                layout=layout,
                types=types,
                limits=limits,
                allow_large_plan=allow_large_plan,
                now=lambda: times.utc_text(clock()),
            )
            run_dir = layout.run_dir(current.name)
            run_dir.mkdir(exist_ok=True)
            with _run_log(run_dir / LOG_FILE):
                if ended is not None:
                    _log.warning("%s", ended)
                _log.info(
                    "run %s of %s, at phase %s, by gex %s",
                    current.name,
                    SOURCE,
                    current.phase,
                    geotech_extract.__version__,
                )
                actions = planning.carry_out()
    say(
        f"run {current.name}: a plan of {_counted(len(actions), 'action')} in"
        f" {run_dir / PLAN_FILE}; the report is {run_dir / REPORT_FILE}"
    )


def baseline(
    workspace: Workspace,
    config: RunConfig,
    *,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
    apply: bool,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Plan the adoption of a folder of files held before the sync: the dry run.

    The steps are those of the module's docstring. Nothing in the folder or
    the mirror is changed, nor the store's records and files. One line on
    standard output names the baseline, the number of files its plan moves,
    the plan and the report.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    mirror : Path
        The folder to adopt: one folder a record, named by its id.
    other_names : Path or None
        A file of other names that files were held under
        (:func:`~geotech_extract.sync.baseline.read_other_names`), if any.
    earlier_catalog : Path or None
        An earlier catalog of records
        (:func:`~geotech_extract.sync.baseline.read_earlier_catalog`), if
        any: it gives the records the source no longer lists.
    apply : bool
        Carry the plan out. This version does not: it refuses.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        With ``apply``, before anything is read, asked or made. Before
        anything is asked or made: if the folder is given by a symbolic
        link, is not a folder, is in the source's folder or holds it, or is
        on another filesystem; if a file
        given is not there or cannot be read; if the folder holds what the
        sync was not built for. Before anything is asked: if the store knows
        a record, a run of kind ``run`` has not ended, or the baseline not
        ended is at a phase a dry run does not carry out or keeps other
        types than those configured; or, if a listing is to be made or gone
        on with, if the key holds a character a request header cannot carry
        (no baseline is begun, and one at ``LIST`` is left as it is; the
        words hold nothing of the key). And if the baseline must stop: the API
        refuses the key or answers what is not expected, the listing is
        short (the baseline is then ended, and the next lists again), more
        records of the earlier catalog are lacking than
        ``max_records_gone``, one that is lacking still answers, the
        matching meets what it was not built for, or the key, read to ask
        for a record, holds a character a request header cannot carry.
    LockHeldError
        If another holds the source's lock. Nothing is asked.
    MissingSecretError
        If a request must be made and ``NZGD_API_KEY`` is not set. Nothing
        is asked. When a listing is to be made or gone on with, no baseline
        is begun and one at ``LIST`` is left as it is; when a record is to
        be asked for at a later phase, the baseline is left at its phase,
        with an event of kind ``stopped``.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    _check_source(workspace, config)
    if apply:
        raise SyncStop(
            "applying is not built yet: this version makes the dry run only;"
            " give no --apply"
        )
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    inputs = _read_inputs(layout, mirror, other_names, earlier_catalog)
    layout.create()
    with (
        hold(layout.lock, shared=False, holder=f"{_BASELINE} {workspace.root}"),
        Store(layout.store) as store,
    ):
        known = _a_known_record(store)
        if known is not None:
            raise SyncStop(
                f"the store {layout.store} knows record {known}: a baseline is for"
                " a store that knows nothing; nothing was asked"
            )
        running = store.unfinished_run(model.KIND_RUN)
        if running is not None:
            raise SyncStop(
                f"run {running.name} has not ended; a baseline waits for it, since"
                " both write the plan and, later, the mirror; nothing was asked"
            )
        unfinished = _baseline_to_take_up(store, types)
        # A listing to make or to go on with needs the key: without one,
        # nothing is begun and a baseline at LIST is left as it is.
        key = _key() if unfinished is None or unfinished.phase == model.LIST else None
        current = _current_baseline(store, clock, types, inputs, unfinished)
        run_dir = layout.run_dir(current.name)
        run_dir.mkdir(exist_ok=True)
        baselining = _Baselining(
            store=store,
            run=current,
            layout=layout,
            types=types,
            limits=limits,
            inputs=inputs,
            key=key,
            transport=transport,
            clock=clock,
            sleep=sleep,
        )
        with _run_log(run_dir / LOG_FILE):
            _log.info(
                "baseline %s of %s, at phase %s, by gex %s; %s",
                current.name,
                SOURCE,
                current.phase,
                geotech_extract.__version__,
                inputs.words(),
            )
            matched = baselining.carry_out()
    say(
        f"baseline {current.name}, a dry run: a plan of"
        f" {_counted(_moves(matched.actions), 'move')} in {run_dir / PLAN_FILE};"
        f" the report is {run_dir / REPORT_FILE}"
    )


def _counted(count: int, noun: str, plural: str | None = None) -> str:
    """Count things in words.

    Parameters
    ----------
    count : int
        How many.
    noun : str
        What, one of them (``action``).
    plural : str or None
        What, more than one (``entries``); the noun and ``s`` if None.

    Returns
    -------
    str
        ``1 action``, ``2 actions``, ``0 actions``, ...
    """
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {plural if plural is not None else noun + 's'}"


def _current_run(
    store: Store, clock: Callable[[], float], types: Collection[str]
) -> tuple[Run, str | None]:
    """Take up the run not ended, or begin one.

    Parameters
    ----------
    store : Store
        The sync's store.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    types : Collection[str]
        The configured types of record.

    Returns
    -------
    tuple[Run, str or None]
        The run not ended, if it began less than 24 hours ago and keeps the
        files of the configured types; else a new run, after the one not
        ended (if any) is ended as stopped, abandoned or for its types. And
        the warning that says so, for the new run's log; None if no run was
        ended. A new run begun after a run ended as stopped has an event of
        kind ``new listing`` that names it and its note.

    Raises
    ------
    SyncStop
        If the run not ended is at a phase this version does not carry out.
        It is left as it is.
    StoreError
        If the store refuses a write.
    """
    now = clock()
    wanted = tuple(sorted(set(types)))
    unfinished = store.unfinished_run(model.KIND_RUN)
    if unfinished is not None and unfinished.phase not in _TAKEN_UP_PHASES:
        raise SyncStop(
            f"run {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}, which this version does not carry out; it is"
            " left as it is"
        )
    if unfinished is None:
        before = store.last_ended_run(model.KIND_RUN)
        begun = store.begin_run(
            model.KIND_RUN,
            geotech_extract.__version__,
            times.utc_text(now),
            types=wanted,
        )
        if before is not None and before[0].phase == model.STOPPED:
            ended, note = before
            store.add_event(
                begun.run_id,
                EVENT_NEW_LISTING,
                f"run {ended.name} was ended as stopped ({note}); this run lists"
                " the source again",
                now=times.utc_text(now),
            )
        return begun, None
    if now - times.utc_seconds(unfinished.started_at) >= ABANDONED_AFTER:
        note, kind = "abandoned", EVENT_ABANDONED
        words = "was ended as abandoned"
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, was not"
            " taken up after 24 hours: ended as abandoned"
        )
    elif unfinished.types != wanted:
        note, kind = "the configured types changed", EVENT_TYPES_CHANGED
        words = (
            f"kept the files of the types {_listed(unfinished.types)}, and was"
            f" ended: the configured types are now {_listed(wanted)}"
        )
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, kept the"
            f" files of the types {_listed(unfinished.types)}; the configured types"
            f" are now {_listed(wanted)}: it is ended, and a new run begun"
        )
    else:
        store.add_event(
            unfinished.run_id,
            EVENT_TAKEN_UP,
            f"at phase {unfinished.phase}",
            now=times.utc_text(now),
        )
        return unfinished, None
    store.end_run(unfinished.run_id, model.STOPPED, times.utc_text(now), note=note)
    current = store.begin_run(
        model.KIND_RUN, geotech_extract.__version__, times.utc_text(now), types=wanted
    )
    store.add_event(
        current.run_id,
        kind,
        f"run {unfinished.name}, begun at {unfinished.started_at} and left"
        f" unfinished at phase {unfinished.phase}, {words}",
        now=times.utc_text(now),
    )
    return current, warning


def _listed(types: Collection[str]) -> str:
    """Name types of record for a person.

    Parameters
    ----------
    types : Collection[str]
        The types.

    Returns
    -------
    str
        ``CPT, SCP``; ``none`` if there are none.
    """
    return ", ".join(types) if types else "none"


@contextmanager
def _run_log(path: Path) -> Generator[None]:
    """Send the records of the sync's loggers to a run's log for a block.

    The log takes the records of level INFO and above, whatever the caller
    set: the logger ``geotech_extract.sync`` is set to INFO for the block if
    it lets less through, and its level is put back after.

    Parameters
    ----------
    path : Path
        The run's log; added to if it is there.

    Yields
    ------
    None
        Control, while the records go to the log.
    """
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(logging.INFO)
    formatter = RedactingFormatter(_LOG_FORMAT, datefmt=times.UTC_FORMAT)
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    logger = logging.getLogger(_LOGGER)
    level = logger.level
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    _traceback_log.addHandler(handler)
    try:
        yield
    finally:
        _traceback_log.removeHandler(handler)
        logger.removeHandler(handler)
        logger.setLevel(level)
        handler.close()


@dataclass
class _Planning:
    """A run of the sync on its way to a plan.

    Attributes
    ----------
    api : NzgdApi
        The API.
    store : Store
        The sync's store.
    run : Run
        The run, as begun or taken up.
    layout : SourceLayout
        The source's folders.
    types : tuple[str, ...]
        The configured types of record.
    limits : plan.Limits
        The limits of the plan's safeguards.
    allow_large_plan : bool
        Whether ``--allow-large-plan`` was given.
    now : Callable[[], str]
        The time, in UTC.
    """

    api: NzgdApi
    store: Store
    run: Run
    layout: SourceLayout
    types: tuple[str, ...]
    limits: plan.Limits
    allow_large_plan: bool
    now: Callable[[], str]

    def carry_out(self) -> list[Action]:
        """Go through the phases from the run's own, to its plan.

        Returns
        -------
        list[Action]
            The plan.

        Raises
        ------
        BaseException
            Whatever stops the run: it is left unfinished at its phase (or
            ended as stopped, if its listing is in doubt), and an event of
            kind ``stopped`` says why, where the store can still be written.
        """
        run_id = self.run.run_id
        phase = self.run.phase
        try:
            if phase == model.LIST:
                list_all(self.api, self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            if phase == model.COMPARE:
                self._ask_for_the_missing()
            actions = compare.compare(
                self.store, run_id, self.types, self.layout.mirror
            )
            if phase == model.COMPARE:
                self.store.set_phase(run_id, model.PLAN)
                phase = model.PLAN
            self._plan(actions)
            self.store.end_run(run_id, model.PLANNED, self.now())
        except BaseException as error:
            _stopped(self.store, self.run, phase, error, self.now, command=_RUN)
            raise
        _log.info("run %s planned %s", self.run.name, _counted(len(actions), "action"))
        return actions

    def _ask_for_the_missing(self) -> None:
        """Ask for each known record the listing lacks, unless the run did.

        Raises
        ------
        ListingInDoubt
            Before any is asked, if more are missing than
            ``max_records_gone`` and ``--allow-large-plan`` was not given; or
            at the first that answers, which is noted. Either way the
            listing is in doubt: the run is ended, and the next lists again.
        """
        run_id = self.run.run_id
        name = self.run.name
        missing = compare.missing_records(self.store, run_id)
        limit = self.limits.max_records_gone
        if len(missing) > limit and not self.allow_large_plan:
            raise ListingInDoubt(
                f"{len(missing)} known records are missing from the listing, more"
                f" than the limit of {limit} (source.sync.max_records_gone); none"
                f" was asked for. The listing may be wrong: run {name} is ended."
                " Look at it, and give --allow-large-plan to the next gex sync"
                " run, which lists the source again and asks for them all",
                note=(
                    f"{len(missing)} known records were missing from the listing,"
                    f" more than the limit of {limit}: the listing is in doubt"
                ),
            )
        noted = self.store.misses(run_id)
        for record_id in missing:
            if record_id in noted:
                continue
            answered = self.api.record_exists(record_id)
            self.store.note_miss(run_id, record_id, answered)
            _log.info(
                "record %d is not in the listing; asked for, it %s",
                record_id,
                "answered" if answered else "did not answer",
            )
            if answered:
                raise ListingInDoubt(
                    f"record {record_id} is known as listed and the listing lacks"
                    " it, yet it answers when asked for directly: the listing"
                    f" cannot be trusted. Run {name} is ended; the next gex sync"
                    " run lists the source again",
                    note=(
                        f"record {record_id} answered when asked for directly:"
                        " the listing is in doubt"
                    ),
                )

    def _plan(self, actions: Sequence[Action]) -> None:
        """Store the plan, and write it and the report to the run's folder.

        Parameters
        ----------
        actions : Sequence[Action]
            The plan.
        """
        run_id = self.run.run_id
        self.store.set_actions(run_id, actions)
        listed_of_type = _listed_of_type(self.store, run_id, self.types)
        found = plan.findings(
            actions,
            self.limits,
            bytes_to_fetch=_bytes_to_fetch(self.store, run_id, actions),
            free_bytes=shutil.disk_usage(self.layout.root).free,
            listed_of_type=listed_of_type,
        )
        text = _report(
            self.store,
            self.run,
            actions,
            self.limits,
            found,
            listed_of_type=listed_of_type,
            allow_large_plan=self.allow_large_plan,
        )
        _write_plan_and_report(self.layout.run_dir(self.run.name), actions, text)


def _stopped(
    store: Store,
    current: Run,
    phase: str,
    error: BaseException,
    now: Callable[[], str],
    *,
    command: str,
) -> None:
    """Record why a run stopped, where the store can still be written.

    A run whose listing is in doubt (:class:`ListingInDoubt`) is ended as
    :data:`~geotech_extract.sync.model.STOPPED`, its note saying why, so
    that the next lists again; any other is left unfinished at its phase,
    for the next to take up. The traceback goes to the run's log alone.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The run, of kind ``run`` or ``baseline``.
    phase : str
        The phase it is at.
    error : BaseException
        What stopped it.
    now : Callable[[], str]
        The time, in UTC.
    command : str
        The command that takes it up, or lists again (``gex sync run``).
    """
    detail = str(error)
    words = f"in phase {phase}, {type(error).__name__}" + (
        f": {detail}" if detail else ""
    )
    in_doubt = isinstance(error, ListingInDoubt)
    _log.warning(
        "run %s stopped %s; %s",
        current.name,
        words,
        f"it is ended, since its listing is in doubt, and the next {command}"
        " lists the source again"
        if in_doubt
        else f"it is left unfinished, and the next {command} takes it up",
    )
    # The traceback goes to the run's log alone: this logger does not
    # propagate, so standard error keeps the one line above.
    _traceback_log.error("traceback of the stop", exc_info=error)
    try:
        store.add_event(current.run_id, EVENT_STOPPED, words, now=now())
        if in_doubt:
            store.end_run(current.run_id, model.STOPPED, now(), note=error.note)
    except StoreError as failure:
        _log.warning("the stop could not be recorded: %s", failure)


def _listed_of_type(
    store: Store, run_id: int, types: Collection[str]
) -> dict[str, int]:
    """Count a run's listed records of each configured type.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    types : Collection[str]
        The configured types, in order.

    Returns
    -------
    dict[str, int]
        For each configured type, in order and once, how many records the
        listing gave of it (0 for none).
    """
    listed = store.listed_of_type(run_id)
    return {
        record_type: listed.get(record_type, 0) for record_type in dict.fromkeys(types)
    }


def _write_plan_and_report(
    folder: Path, actions: Sequence[Action], report: str
) -> None:
    """Write a plan and its report into a run's folder, each whole or not at all.

    Parameters
    ----------
    folder : Path
        The run's folder.
    actions : Sequence[Action]
        The plan, written to :data:`PLAN_FILE` in place of any there.
    report : str
        The report, written redacted to :data:`REPORT_FILE` in place of any
        there.
    """
    plan.write_plan(folder / PLAN_FILE, actions)
    with atomic_path(folder / REPORT_FILE) as temporary:
        temporary.write_text(redact(report), encoding="utf-8")


def _bytes_to_fetch(store: Store, run_id: int, actions: Sequence[Action]) -> int:
    """Add up the listed sizes of the files a plan fetches.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run whose listing gives the sizes.
    actions : Sequence[Action]
        The plan.

    Returns
    -------
    int
        The sum of the sizes, by each file's first entry in its record's
        list (a file id that two records list is fetched for each, and
        counts for each); a size the listing does not give counts 0.
    """
    fetched = {
        (action.record_id, action.file_id)
        for action in actions
        if action.kind == model.FETCH
    }
    sizes: dict[tuple[int, str], int] = {}
    for listed in store.listed_records(run_id):
        for entry in listed.files:
            key = (listed.record_id, entry.file_id)
            if key in fetched:
                sizes.setdefault(key, entry.size or 0)
    return sum(sizes.values())


def _wrapped(text: str, indent: str = "") -> list[str]:
    """Break a paragraph into the lines of a report.

    Parameters
    ----------
    text : str
        The paragraph.
    indent : str
        What each line begins with. An indented paragraph is an item of a
        list: its lines after the first are indented two spaces more.

    Returns
    -------
    list[str]
        Its lines.
    """
    return textwrap.wrap(
        text,
        width=_WIDTH,
        initial_indent=indent,
        subsequent_indent=indent + "  " if indent else "",
        break_long_words=False,
        break_on_hyphens=False,
    )


def _ids(title: str, record_ids: Collection[int]) -> list[str]:
    """List records under a title.

    Parameters
    ----------
    title : str
        What they are.
    record_ids : Collection[int]
        Their ids, in order.

    Returns
    -------
    list[str]
        ``<title>: none.``, or ``<title> (<count>):`` and the ids.
    """
    if not record_ids:
        return [f"{title}: none."]
    return [
        f"{title} ({len(record_ids)}):",
        *_wrapped(", ".join(str(record_id) for record_id in record_ids), "  "),
    ]


def _report(
    store: Store,
    current: Run,
    actions: Sequence[Action],
    limits: plan.Limits,
    found: Sequence[str],
    *,
    listed_of_type: Mapping[str, int],
    allow_large_plan: bool,
) -> str:
    """Write the report of a plan-only run, for a person to read.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The run.
    actions : Sequence[Action]
        Its plan.
    limits : plan.Limits
        The limits of the safeguards.
    found : Sequence[str]
        The safeguards the plan trips (``plan.findings``).
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.
    allow_large_plan : bool
        Whether ``--allow-large-plan`` was given.

    Returns
    -------
    str
        The report: the run, the counts (of each configured type too), the
        plan's summary, the safeguards, the records no longer listed and
        first missed, and the run's events.
    """
    run_id = current.run_id
    before, after = store.counts(run_id)
    lines = _wrapped(
        f"gex sync run, plan only: run {current.name} of {SOURCE}, begun"
        f" {current.started_at}. Nothing in the mirror was changed."
    )
    lines += [""]
    lines += _wrapped(
        f"NZGD counted {before} records before the listing and {after} after"
        f" it; the listing gave {store.listed_count(run_id)}."
    )
    lines += _wrapped(
        "Listed records of each configured type: "
        + (
            ", ".join(f"{name} {count}" for name, count in listed_of_type.items())
            or "none is configured"
        )
        + "."
    )
    lines += ["", f"The plan ({PLAN_FILE} beside this report):"]
    lines += [f"  {line}" for line in plan.summary(actions)]
    lines += [""]
    if found:
        lines += _wrapped(
            f"Safeguards: {len(found)} tripped. A run that carries out its plan"
            " stops at such a plan unless it is given --allow-large-plan; a"
            " plan-only run does not."
        )
        for finding in found:
            lines += _wrapped(f"this plan would be stopped: {finding}", "  ")
    else:
        lines += ["Safeguards: none is tripped."]
    lines += _wrapped(
        f"Limits (source.sync): max_archived_files {limits.max_archived_files},"
        f" max_records_gone {limits.max_records_gone}, max_fetched_files"
        f" {limits.max_fetched_files}.",
        "  ",
    )
    if allow_large_plan:
        lines += _wrapped(
            "--allow-large-plan was given; with --plan-only it changes nothing."
        )
    lines += [""]
    lines += _wrapped(
        "Known records that the listing lacked and that NZGD did not give when"
        " asked for: those lacked by a run before too are no longer listed (a"
        " run that carries out its plan takes their folders to the archive);"
        " the others are first missed."
    )
    for title, reason in (
        ("Records no longer listed", compare.RECORD_NO_LONGER_LISTED),
        ("Records first missed", compare.RECORD_FIRST_MISSED),
    ):
        lines += _ids(
            title,
            [
                action.record_id
                for action in actions
                if action.kind == model.MARK and action.reason == reason
            ],
        )
    lines += _events(store, run_id)
    lines += ["", f"The run's log is {LOG_FILE} beside this report."]
    return "\n".join(lines) + "\n"


def _events(store: Store, run_id: int) -> list[str]:
    """List a run's events, for its report.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.

    Returns
    -------
    list[str]
        An empty line, then ``Events (<count>):`` and one item an event (its
        time, kind, record and file, and words), or ``Events: none.``
    """
    events = store.events(run_id)
    lines = ["", f"Events ({len(events)}):" if events else "Events: none."]
    for at, kind, record_id, file_id, words in events:
        about = ", ".join(
            part
            for part in (
                f"record {record_id}" if record_id is not None else "",
                f"file {file_id}" if file_id is not None else "",
            )
            if part
        )
        lines += _wrapped(f"{at} {kind}{f' ({about})' if about else ''}: {words}", "  ")
    return lines


# The baseline.


@dataclass(frozen=True)
class _Inputs:
    """What a baseline is given, checked and read.

    Attributes
    ----------
    mirror : Path
        The folder to adopt, its path resolved.
    other_names_path : Path or None
        The file of other names, its path resolved; None if none was given.
    earlier_catalog_path : Path or None
        The earlier catalog, its path resolved; None if none was given.
    other_names : dict[tuple[int, str], list[str]]
        The other names, by record and file id; empty if none were given.
    earlier : dict[int, dict[str, object]]
        The earlier catalog's rows, by record id; empty if none was given.
    entries : int
        How many entries the folder held when it was read.
    """

    mirror: Path
    other_names_path: Path | None
    earlier_catalog_path: Path | None
    other_names: dict[tuple[int, str], list[str]]
    earlier: dict[int, dict[str, object]]
    entries: int

    def given(self) -> str:
        """Name the inputs.

        Returns
        -------
        str
            ``the folder: <path>; other names: <path or none>; the earlier
            catalog: <path or none>``.
        """
        return (
            f"the folder: {self.mirror}; other names:"
            f" {self.other_names_path or 'none'}; the earlier catalog:"
            f" {self.earlier_catalog_path or 'none'}"
        )

    def words(self) -> str:
        """Name the inputs, and count what was read of them.

        Returns
        -------
        str
            :meth:`given`, then ``; seen: `` and the counts of the folder's
            entries, the other names and the earlier catalog's records.
        """
        names = sum(len(given) for given in self.other_names.values())
        return (
            f"{self.given()}{_SEEN}"
            f"{_counted(self.entries, 'entry', 'entries')} in the folder,"
            f" {_counted(names, 'other name')},"
            f" {_counted(len(self.earlier), 'record')} in the earlier catalog"
        )


def _device(path: Path) -> int:
    """Tell the device a path is on.

    Parameters
    ----------
    path : Path
        A path that exists.

    Returns
    -------
    int
        Its ``st_dev``, symbolic links followed.
    """
    return os.stat(path).st_dev


def _read[T](reader: Callable[[Path], T], path: Path, what: str) -> T:
    """Read one of a baseline's files, a failure to read it a stop.

    Parameters
    ----------
    reader : Callable[[Path], T]
        What reads it.
    path : Path
        The file.
    what : str
        What it is, for the words of a stop.

    Returns
    -------
    T
        What the reader gives.

    Raises
    ------
    SyncStop
        If the reader stops, or the file is not of the encoding or the form
        it reads (not UTF-8, not gzip, a CSV it cannot parse).
    """
    try:
        return reader(path)
    except (ValueError, csv.Error, EOFError, zlib.error) as error:
        raise SyncStop(f"{what} {path} cannot be read: {error}") from None


def _read_inputs(
    layout: SourceLayout,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
) -> _Inputs:
    """Check a baseline's inputs, and read them.

    Nothing is made, and nothing but the inputs is read.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders (they need not exist yet).
    mirror : Path
        The folder to adopt.
    other_names : Path or None
        The file of other names, if any.
    earlier_catalog : Path or None
        The earlier catalog, if any.

    Returns
    -------
    _Inputs
        What was given, read.

    Raises
    ------
    SyncStop
        If the folder is given by a symbolic link (by ``lstat`` of the path
        as given), is not a folder, is the source's folder, is in it or
        holds it, or is on another filesystem than it; if a file given is
        not a file or cannot be read; or if the folder holds what the sync
        was not built for (:func:`~geotech_extract.sync.folder.scan`).
    """
    if mirror.is_symlink():
        raise SyncStop(
            f"--mirror names {mirror}, a symbolic link: give the folder itself."
            " --apply moves that folder, and a link to it would be left pointing"
            " at nothing"
        )
    if not mirror.is_dir():
        raise SyncStop(f"--mirror names {mirror}, which is not a folder")
    folder = mirror.resolve()
    source = layout.root.resolve()
    if folder.is_relative_to(source):
        raise SyncStop(
            f"the folder to adopt, {folder}, is the source's folder {source} or is"
            " in it: a baseline adopts a folder from outside it, which --apply"
            " moves in"
        )
    if source.is_relative_to(folder):
        raise SyncStop(
            f"the folder to adopt, {folder}, holds the source's folder {source}:"
            " a baseline adopts a folder of records' folders from outside it"
        )
    beside = layout.root if layout.root.exists() else layout.root.parent
    if _device(folder) != _device(beside):
        raise SyncStop(
            f"the folder to adopt, {folder}, is not on the filesystem of the"
            f" source's folder {layout.root}: a baseline moves files by renames,"
            " which cannot cross filesystems"
        )
    for option, path in (
        ("--other-names", other_names),
        ("--earlier-catalog", earlier_catalog),
    ):
        if path is not None and not path.is_file():
            raise SyncStop(f"{option} names {path}, which is not a file")
    names_path = None if other_names is None else other_names.resolve()
    catalog_path = None if earlier_catalog is None else earlier_catalog.resolve()
    names = (
        {}
        if names_path is None
        else _read(matching.read_other_names, names_path, "the file of other names")
    )
    earlier = (
        {}
        if catalog_path is None
        else _read(matching.read_earlier_catalog, catalog_path, "the earlier catalog")
    )
    loose, folders = scan(folder)
    return _Inputs(
        mirror=folder,
        other_names_path=names_path,
        earlier_catalog_path=catalog_path,
        other_names=names,
        earlier=earlier,
        entries=len(loose) + sum(len(entries) for entries in folders.values()),
    )


def _a_known_record(store: Store) -> int | None:
    """Find a record the store knows, if it knows one.

    Parameters
    ----------
    store : Store
        The sync's store.

    Returns
    -------
    int or None
        The id of the first record it knows; None if it knows none.
    """
    for known in store.known_records():
        return known.record_id
    return None


def _last_inputs(store: Store, run_id: int) -> str | None:
    """Find the inputs a baseline was last given, as its events name them.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The baseline.

    Returns
    -------
    str or None
        The words of its last event of kind :data:`EVENT_INPUTS` or
        :data:`EVENT_INPUTS_CHANGED`, before :data:`_SEEN`; None if it has
        none.
    """
    last = None
    for _, kind, _, _, words in store.events(run_id):
        if kind in (EVENT_INPUTS, EVENT_INPUTS_CHANGED):
            last = words.rsplit(_SEEN, 1)[0]
    return last


def _baseline_to_take_up(store: Store, types: Collection[str]) -> Run | None:
    """Find the baseline not ended, and check that a dry run can take it up.

    Parameters
    ----------
    store : Store
        The sync's store.
    types : Collection[str]
        The configured types of record.

    Returns
    -------
    Run or None
        The baseline not ended, whatever its age; None if every baseline
        has ended.

    Raises
    ------
    SyncStop
        If the baseline not ended is at a phase a dry run does not carry
        out, or keeps the files of other types than those configured. It is
        left as it is.
    """
    wanted = tuple(sorted(set(types)))
    unfinished = store.unfinished_run(model.KIND_BASELINE)
    if unfinished is None:
        return None
    if unfinished.phase not in _TAKEN_UP_PHASES:
        raise SyncStop(
            f"the baseline {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}, which a dry run does not carry out; it is left"
            " as it is"
        )
    if unfinished.types != wanted:
        raise SyncStop(
            f"the baseline {unfinished.name}, begun at {unfinished.started_at},"
            f" keeps the files of the types {_listed(unfinished.types)}; the"
            f" configured types are {_listed(wanted)}. It is left as it is, since"
            " its listing is kept: configure its types again to take it up;"
            " nothing was asked"
        )
    return unfinished


def _current_baseline(
    store: Store,
    clock: Callable[[], float],
    types: Collection[str],
    inputs: _Inputs,
    unfinished: Run | None,
) -> Run:
    """Take up the baseline not ended, or begin one.

    Parameters
    ----------
    store : Store
        The sync's store.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    types : Collection[str]
        The configured types of record.
    inputs : _Inputs
        What this dry run was given.
    unfinished : Run or None
        The baseline not ended, as :func:`_baseline_to_take_up` found it;
        None to begin one.

    Returns
    -------
    Run
        The baseline not ended, with an event of kind ``taken up`` (and one
        of kind ``inputs changed`` if it is given other inputs than it was
        last); else a new baseline, with an event of kind ``inputs`` (after
        one of kind ``new listing`` if the baseline before was ended as
        stopped).

    Raises
    ------
    StoreError
        If the store refuses a write.
    """
    now = times.utc_text(clock())
    if unfinished is None:
        before = store.last_ended_run(model.KIND_BASELINE)
        begun = store.begin_run(
            model.KIND_BASELINE,
            geotech_extract.__version__,
            now,
            types=tuple(sorted(set(types))),
        )
        if before is not None and before[0].phase == model.STOPPED:
            ended, note = before
            store.add_event(
                begun.run_id,
                EVENT_NEW_LISTING,
                f"baseline {ended.name} was ended as stopped ({note}); this"
                " baseline lists the source again",
                now=now,
            )
        store.add_event(begun.run_id, EVENT_INPUTS, inputs.words(), now=now)
        return begun
    store.add_event(
        unfinished.run_id, EVENT_TAKEN_UP, f"at phase {unfinished.phase}", now=now
    )
    if _last_inputs(store, unfinished.run_id) != redact(inputs.given()):
        store.add_event(
            unfinished.run_id, EVENT_INPUTS_CHANGED, inputs.words(), now=now
        )
    return unfinished


def _moves(actions: Sequence[Action]) -> int:
    """Count the files a plan moves.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan.

    Returns
    -------
    int
        How many of its actions are renames or archives.
    """
    return sum(action.kind in (model.RENAME, model.ARCHIVE) for action in actions)


@dataclass
class _Baselining:
    """A baseline on its way to its plan: the dry run.

    Attributes
    ----------
    store : Store
        The sync's store.
    run : Run
        The baseline, as begun or taken up.
    layout : SourceLayout
        The source's folders.
    types : tuple[str, ...]
        The configured types of record.
    limits : plan.Limits
        The limits of the safeguards; ``max_records_gone`` bounds the
        records of the earlier catalog that are asked for.
    inputs : _Inputs
        What the dry run was given.
    key : str or None
        The API key, if it was read before the baseline was begun or taken
        up; else it is read when a request must first be made.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    """

    store: Store
    run: Run
    layout: SourceLayout
    types: tuple[str, ...]
    limits: plan.Limits
    inputs: _Inputs
    key: str | None
    transport: Transport | None
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    _api: NzgdApi | None = field(default=None, init=False)

    def now(self) -> str:
        """Tell the time.

        Returns
        -------
        str
            The time, in UTC.
        """
        return times.utc_text(self.clock())

    def api(self) -> NzgdApi:
        """Give the client, reading the key the first time it is needed.

        Returns
        -------
        NzgdApi
            The client, with the key it was given, or else the key read now.

        Raises
        ------
        MissingSecretError
            If the key must be read and ``NZGD_API_KEY`` is not set.
        SyncStop
            If the key must be read and holds a character a request header
            cannot carry.
        """
        if self._api is None:
            key = self.key if self.key is not None else _key()
            self._api = _client(self.store, key, self.transport, self.clock, self.sleep)
        return self._api

    def carry_out(self) -> matching.Matched:
        """Go through the phases from the baseline's own, to its plan.

        Returns
        -------
        Matched
            What the matching found.

        Raises
        ------
        BaseException
            Whatever stops the baseline: it is left unfinished at its phase
            (or ended as stopped, if its listing is in doubt), and an event
            of kind ``stopped`` says why, where the store can still be
            written.
        """
        run_id = self.run.run_id
        phase = self.run.phase
        try:
            if phase == model.LIST:
                list_all(self.api(), self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            gone = self._ask_for_the_lacking()
            matched = matching.match(
                self.store,
                run_id,
                self.types,
                self.inputs.mirror,
                other_names=self.inputs.other_names,
                earlier=self.inputs.earlier,
                gone=gone,
            )
            self._plan(matched)
            if phase != model.PLAN:
                self.store.set_phase(run_id, model.PLAN)
                phase = model.PLAN
        except BaseException as error:
            _stopped(self.store, self.run, phase, error, self.now, command=_BASELINE)
            raise
        _log.info(
            "baseline %s planned %s and %s",
            self.run.name,
            _counted(_moves(matched.actions), "move"),
            _counted(
                sum(action.kind == model.FETCH for action in matched.actions),
                "file to fetch",
                "files to fetch",
            ),
        )
        return matched

    def _ask_for_the_lacking(self) -> list[int]:
        """Ask for each Published record of the earlier catalog the listing lacks.

        A record whose answer the baseline noted before is not asked again.

        Returns
        -------
        list[int]
            Those records, ascending: each was asked for, and did not
            answer.

        Raises
        ------
        SyncStop
            Before any is asked, if more are lacking than
            ``max_records_gone``; or at the first that answers (now or when
            it was asked before). Either way the baseline is left as it is,
            for a person to look.
        """
        run_id = self.run.run_id
        name = self.run.name
        earlier = self.inputs.earlier
        listed = {record.record_id for record in self.store.listed_records(run_id)}
        lacking = [
            record_id
            for record_id in sorted(earlier)
            if record_id not in listed
            and earlier[record_id].get("State") == matching.PUBLISHED
        ]
        limit = self.limits.max_records_gone
        if len(lacking) > limit:
            raise SyncStop(
                f"{len(lacking)} records are Published in the earlier catalog and"
                f" lacking from the listing of baseline {name}, more than the limit"
                f" of {limit} (source.sync.max_records_gone); none was asked for. A"
                " baseline has no --allow-large-plan: look at the listing, and"
                " raise source.sync.max_records_gone for them all to be asked for."
                " The baseline is left as it is"
            )
        noted = self.store.misses(run_id)
        for record_id in lacking:
            answered = noted.get(record_id)
            if answered is None:
                answered = self.api().record_exists(record_id)
                self.store.note_miss(run_id, record_id, answered)
                _log.info(
                    "record %d of the earlier catalog is not in the listing; asked"
                    " for, it %s",
                    record_id,
                    "answered" if answered else "did not answer",
                )
            if answered:
                raise SyncStop(
                    f"record {record_id} is Published in the earlier catalog and"
                    f" the listing of baseline {name} lacks it, yet it answers when"
                    " asked for directly: the listing lacks a record that NZGD"
                    " gives. A person must look; the baseline is left as it is"
                )
        return lacking

    def _plan(self, matched: matching.Matched) -> None:
        """Store the plan, and write it and the report to the baseline's folder.

        Parameters
        ----------
        matched : Matched
            What the matching found.
        """
        run_id = self.run.run_id
        self.store.set_actions(run_id, matched.actions)
        text = _baseline_report(
            self.store,
            self.run,
            matched,
            self.inputs,
            self.layout,
            listed_of_type=_listed_of_type(self.store, run_id, self.types),
            now=self.clock(),
        )
        _write_plan_and_report(
            self.layout.run_dir(self.run.name), matched.actions, text
        )


def _age(seconds: float) -> str:
    """Say how long ago something was, in words.

    Parameters
    ----------
    seconds : float
        How long ago, in seconds.

    Returns
    -------
    str
        ``2 days 3 hours``, ``5 hours 1 minute``, ``12 minutes``.
    """
    minutes = max(0, int(seconds // 60))
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{_counted(days, 'day')} {_counted(hours, 'hour')}"
    if hours:
        return f"{_counted(hours, 'hour')} {_counted(minutes, 'minute')}"
    return _counted(minutes, "minute")


def _bytes(count: int) -> str:
    """Write a number of bytes for a person.

    Parameters
    ----------
    count : int
        How many.

    Returns
    -------
    str
        ``4936 bytes``; with the megabytes or gigabytes after, from a
        million.
    """
    if count >= 10**9:
        return f"{count} bytes ({count / 10**9:.1f} GB)"
    if count >= 10**6:
        return f"{count} bytes ({count / 10**6:.1f} MB)"
    return f"{count} bytes"


def _listed_at(store: Store, run_id: int) -> str | None:
    """Tell when a run's listing was made.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.

    Returns
    -------
    str or None
        The time of its last event of kind ``listed``, in UTC; None if it
        has none.
    """
    listed = [at for at, kind, _, _, _ in store.events(run_id) if kind == EVENT_LISTED]
    return listed[-1] if listed else None


def _by_kind_and_reason(
    actions: Sequence[Action],
) -> list[tuple[tuple[str, str], list[Action]]]:
    """Group a baseline's plan by kind and reason.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan, in order.

    Returns
    -------
    list[tuple[tuple[str, str], list[Action]]]
        Each kind and reason with its actions in the plan's order: kinds in
        the order of ``model.ACTION_KINDS``; an archive's reasons in the
        order of the table's lines, any other alphabetically.
    """
    order = {reason: place for place, reason in enumerate(matching.ARCHIVE_REASONS)}
    kinds = {kind: place for place, kind in enumerate(model.ACTION_KINDS)}
    groups: dict[tuple[str, str], list[Action]] = {}
    for action in actions:
        groups.setdefault((action.kind, action.reason), []).append(action)
    return sorted(
        groups.items(),
        key=lambda item: (
            kinds.get(item[0][0], len(kinds)),
            order.get(item[0][1], len(order)),
            item[0][1],
        ),
    )


def _baseline_report(
    store: Store,
    current: Run,
    matched: matching.Matched,
    inputs: _Inputs,
    layout: SourceLayout,
    *,
    listed_of_type: Mapping[str, int],
    now: float,
) -> str:
    """Write the report of a baseline's dry run, for the person who decides on it.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The baseline.
    matched : Matched
        What the matching found.
    inputs : _Inputs
        What the dry run was given.
    layout : SourceLayout
        The source's folders.
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.
    now : float
        The time of the dry run, in seconds since the epoch.

    Returns
    -------
    str
        The report: the baseline and the age of its listing; its inputs;
        the counts of records; the table, with its total; the records no
        longer listed whose folder holds files; the first lines of each
        kind and reason of the plan, as ``from → to``; what it costs on disk
        and what is left to fetch; the events; and, last, that nothing was
        changed.
    """
    run_id = current.run_id
    before, after = store.counts(run_id)
    lines = _wrapped(
        f"gex sync baseline, a dry run: run {current.name} of {SOURCE}, begun"
        f" {current.started_at}."
    )
    listed_at = _listed_at(store, run_id)
    lines += _wrapped(
        "When its listing was made is not recorded."
        if listed_at is None
        else f"Its listing was made at {listed_at},"
        f" {_age(now - times.utc_seconds(listed_at))} before this dry run"
        f" ({times.utc_text(now)})."
    )
    table = dict(matched.table)
    total = sum(table.values())
    to_fetch = table[matching.TO_FETCH]
    entries = total - to_fetch
    lines += [""]
    lines += _wrapped(
        f"The folder: {inputs.mirror}, {_counted(entries, 'entry', 'entries')}."
    )
    names = inputs.other_names
    lines += _wrapped(
        "Other names: none given."
        if inputs.other_names_path is None
        else f"Other names: {inputs.other_names_path},"
        f" {_counted(sum(len(given) for given in names.values()), 'name')} of"
        f" {_counted(len(names), 'file')}."
    )
    published = sum(
        row.get("State") == matching.PUBLISHED for row in inputs.earlier.values()
    )
    lines += _wrapped(
        "The earlier catalog: none given."
        if inputs.earlier_catalog_path is None
        else f"The earlier catalog: {inputs.earlier_catalog_path},"
        f" {_counted(len(inputs.earlier), 'record')}, {published} of them"
        " Published there."
    )
    lines += [""]
    lines += _wrapped(
        f"NZGD counted {before} records before the listing and {after} after"
        f" it; the listing gave {store.listed_count(run_id)}."
    )
    lines += _wrapped(
        "Listed records of each configured type: "
        + (
            ", ".join(f"{name} {count}" for name, count in listed_of_type.items())
            or "none is configured"
        )
        + "."
    )
    statuses = Counter(record.status for record in matched.records)
    lines += _wrapped(
        f"Records as they will be known: {statuses[model.LISTED]} listed,"
        f" {statuses[model.NOT_LISTED]} no longer listed (those of the earlier"
        " catalog that the listing lacks: not Published there, or not given by"
        " NZGD when asked for)."
    )
    width = len(str(total))
    lines += ["", "What adopting the folder would do, a line for each outcome:"]
    lines += [f"  {count:>{width}}  {label}" for label, count in matched.table]
    in_all = (
        f"in all: {_counted(entries, 'entry', 'entries')} of the folder and"
        f" {_counted(to_fetch, 'file')} to fetch"
    )
    lines += [f"  {total:>{width}}  {in_all}", ""]
    lines += _ids(
        "Records no longer listed whose folder holds files",
        sorted(
            {
                action.record_id
                for action in matched.actions
                if action.kind == model.ARCHIVE
                and action.reason == matching.RECORD_NOT_LISTED
            }
        ),
    )
    lines += [""]
    groups = _by_kind_and_reason(matched.actions)
    lines += _wrapped(
        f"The plan ({PLAN_FILE} beside this report), by kind and reason, with"
        f" the first {SHOWN_LINES} lines of each:"
        if groups
        else f"The plan ({PLAN_FILE} beside this report): no actions."
    )
    for (kind, reason), group in groups:
        shown = f", the first {SHOWN_LINES}" if len(group) > SHOWN_LINES else ""
        lines += [f"{kind}: {reason} ({len(group)}{shown}):"]
        for action in group[:SHOWN_LINES]:
            source = action.source or _FROM_THE_SOURCE
            target = (
                archive_place(current, source)
                if action.kind == model.ARCHIVE
                else action.target
            )
            lines += [f"  {source} → {target}"]
    renamed = sum(action.kind == model.RENAME for action in matched.actions)
    archived = sum(action.kind == model.ARCHIVE for action in matched.actions)
    lines += [""]
    lines += _wrapped(
        "On disk: nothing more is needed."
        f" {_counted(renamed + archived, 'file')} would be moved ({renamed}"
        f" renamed, {archived} to the archive), and the folder itself would"
        f" become {layout.mirror}, each by a rename on one filesystem: no file"
        " is copied."
    )
    fetched = [known for known in matched.files if known.status == model.TO_FETCH]
    unsized = sum(known.listed_size is None for known in fetched)
    lines += _wrapped(
        f"To fetch afterwards: {_counted(len(fetched), 'file')},"
        f" {_bytes(sum(known.listed_size or 0 for known in fetched))} as listed"
        + (f" ({unsized} of them without a listed size)" if unsized else "")
        + "; the first gex sync run after the baseline fetches them."
    )
    lines += _events(store, run_id)
    lines += ["", f"The run's log is {LOG_FILE} beside this report."]
    lines += ["Nothing was changed. --apply carries this plan out (not built yet)."]
    return "\n".join(lines) + "\n"
