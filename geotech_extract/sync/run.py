"""``gex sync run``: list the source, compare it with what is held, and plan.

:func:`run` brings together the pieces of a run of the sync. This version
makes the plan only (``--plan-only``): it changes nothing in the mirror.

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
"""

import logging
import shutil
import textwrap
import time
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import geotech_extract
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.credentials import get_secret, redact
from geotech_extract.fileio import atomic_path
from geotech_extract.locks import hold
from geotech_extract.logs import RedactingFormatter, say
from geotech_extract.sync import compare, model, plan, times
from geotech_extract.sync.client import (
    Limiter,
    NzgdApi,
    Transport,
    UrllibTransport,
    sendable_key,
)
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.listing import list_all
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

_TAKEN_UP_PHASES = (model.LIST, model.COMPARE, model.PLAN)
"""The phases at which this version takes up a run."""
_LOGGER = "geotech_extract.sync"
_traceback_log = logging.getLogger(f"{_LOGGER}.traceback")
_traceback_log.propagate = False
"""The logger whose records go to a run's log."""
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_WIDTH = 79
"""The longest line of a report, but for a path or a word longer than it."""


def _transport() -> Transport:
    """Make the transport of a run: the standard library's HTTPS client.

    Returns
    -------
    Transport
        A new :class:`~geotech_extract.sync.client.UrllibTransport`.
    """
    return UrllibTransport()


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
    if config.source != SOURCE:
        raise ConfigError(
            f"gex sync knows only the source {SOURCE!r}; the configuration of"
            f" {workspace.root} names {config.source!r}"
        )
    if not plan_only:
        raise SyncStop("this version makes the plan only; give --plan-only")
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    layout.create()
    with hold(layout.lock, shared=False, holder=f"gex sync run {workspace.root}"):
        key = get_secret(KEY_VARIABLE)
        if not sendable_key(key):
            # The words hold nothing of the key, and no error is chained.
            raise SyncStop(
                f"the environment variable {KEY_VARIABLE} holds a character that"
                " cannot be sent in a request header (only visible ASCII"
                " characters can); nothing was asked"
            )
        with Store(layout.store) as store:
            api = NzgdApi(
                transport if transport is not None else _transport(),
                key,
                Limiter(store, clock=clock, sleep=sleep),
                sleep=sleep,
            )
            baseline = store.unfinished_run(model.KIND_BASELINE)
            if baseline is not None:
                raise SyncStop(
                    f"the baseline {baseline.name} has not ended; a run waits for"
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
        f"run {current.name}: a plan of {_actions(len(actions))} in"
        f" {run_dir / PLAN_FILE}; the report is {run_dir / REPORT_FILE}"
    )


def _actions(count: int) -> str:
    """Count actions in words.

    Parameters
    ----------
    count : int
        How many.

    Returns
    -------
    str
        ``1 action``, ``2 actions``, ...
    """
    return f"{count} action" if count == 1 else f"{count} actions"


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
            self._stopped(phase, error)
            raise
        _log.info("run %s planned %s", self.run.name, _actions(len(actions)))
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
        listed = self.store.listed_of_type(run_id)
        listed_of_type = {
            record_type: listed.get(record_type, 0)
            for record_type in dict.fromkeys(self.types)
        }
        found = plan.findings(
            actions,
            self.limits,
            bytes_to_fetch=_bytes_to_fetch(self.store, run_id, actions),
            free_bytes=shutil.disk_usage(self.layout.root).free,
            listed_of_type=listed_of_type,
        )
        folder = self.layout.run_dir(self.run.name)
        plan.write_plan(folder / PLAN_FILE, actions)
        text = _report(
            self.store,
            self.run,
            actions,
            self.limits,
            found,
            listed_of_type=listed_of_type,
            allow_large_plan=self.allow_large_plan,
        )
        with atomic_path(folder / REPORT_FILE) as temporary:
            temporary.write_text(redact(text), encoding="utf-8")

    def _stopped(self, phase: str, error: BaseException) -> None:
        """Record why the run stopped, where the store can still be written.

        A run whose listing is in doubt (:class:`ListingInDoubt`) is ended as
        :data:`~geotech_extract.sync.model.STOPPED`, its note saying why, so
        that the next run lists again; any other is left unfinished at its
        phase, for the next run to take up.

        Parameters
        ----------
        phase : str
            The phase the run is at.
        error : BaseException
            What stopped it.
        """
        detail = str(error)
        words = f"in phase {phase}, {type(error).__name__}" + (
            f": {detail}" if detail else ""
        )
        in_doubt = isinstance(error, ListingInDoubt)
        _log.warning(
            "run %s stopped %s; %s",
            self.run.name,
            words,
            "it is ended, since its listing is in doubt, and the next gex sync run"
            " lists the source again"
            if in_doubt
            else "it is left unfinished, and the next gex sync run takes it up",
        )
        # The traceback goes to the run's log alone: this logger does not
        # propagate, so standard error keeps the one line above.
        _traceback_log.error("traceback of the stop", exc_info=error)
        try:
            self.store.add_event(self.run.run_id, EVENT_STOPPED, words, now=self.now())
            if in_doubt:
                self.store.end_run(
                    self.run.run_id, model.STOPPED, self.now(), note=error.note
                )
        except StoreError as failure:
            _log.warning("the stop could not be recorded: %s", failure)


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
    events = store.events(run_id)
    lines += ["", f"Events ({len(events)}):" if events else "Events: none."]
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
    lines += ["", f"The run's log is {LOG_FILE} beside this report."]
    return "\n".join(lines) + "\n"
