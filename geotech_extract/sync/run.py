"""``gex sync run``: list the source, and plan.

:func:`run` brings together the pieces of a run of the sync. This version
makes the plan only (``--plan-only``): it changes nothing in the mirror.
Its sibling, ``gex sync baseline``, which plans the adoption of a folder of
files held before the sync, is :func:`geotech_extract.sync.adopt.baseline`;
what the two share is in :mod:`geotech_extract.sync.common`.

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
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

import geotech_extract
from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sync import common, compare, model, plan, times
from geotech_extract.sync.client import NzgdApi
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.listing import list_all
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import Transport
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

ABANDONED_AFTER = 24 * 3600.0
"""How long after it began, in seconds, an unfinished run is no longer taken up."""
EVENT_ABANDONED = "abandoned run"
"""The kind of the event of a run begun after another was ended as abandoned."""
EVENT_TYPES_CHANGED = "types changed"
"""The kind of the event of a run begun after another, of other types, was ended."""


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
    common.check_source(workspace, config)
    if not plan_only:
        raise SyncStop("this version makes the plan only; give --plan-only")
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    layout.create()
    with hold(
        layout.lock, shared=False, holder=f"{common.RUN_COMMAND} {workspace.root}"
    ):
        key = common.read_key()
        with Store(layout.store) as store:
            api = common.make_client(store, key, transport, clock, sleep)
            waiting = store.unfinished_run(model.KIND_BASELINE)
            if waiting is not None:
                raise SyncStop(
                    f"the baseline {waiting.name} has not ended (it is at phase"
                    f" {waiting.phase}); a run waits for it, since both write the"
                    " plan and, later, the mirror; nothing was asked."
                    f" {common.BASELINE_COMMAND} --apply carries out its plan, once"
                    f" a dry run has made it, or goes on with it; or"
                    f" {common.BASELINE_COMMAND} --abandon ends it, while its folder"
                    " has not moved"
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
            with common.run_log(run_dir / common.LOG_FILE):
                if ended is not None:
                    _log.warning("%s", ended)
                _log.info(
                    "run %s of %s, at phase %s, by gex %s",
                    current.name,
                    common.SOURCE,
                    current.phase,
                    geotech_extract.__version__,
                )
                actions = planning.carry_out()
    say(
        f"run {current.name}: a plan of {common.counted(len(actions), 'action')} in"
        f" {run_dir / common.PLAN_FILE}; the report is {run_dir / common.REPORT_FILE}"
    )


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
    if unfinished is not None and unfinished.phase not in common.TAKEN_UP_PHASES:
        raise SyncStop(
            f"run {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}, which this version does not carry out; it is"
            " left as it is"
        )
    if unfinished is None:
        return (
            common.begin_run(store, model.KIND_RUN, times.utc_text(now), wanted),
            None,
        )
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
            f"kept the files of the types {common.named_types(unfinished.types)}, and was"
            f" ended: the configured types are now {common.named_types(wanted)}"
        )
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, kept the"
            f" files of the types {common.named_types(unfinished.types)}; the configured types"
            f" are now {common.named_types(wanted)}: it is ended, and a new run begun"
        )
    else:
        store.add_event(
            unfinished.run_id,
            common.EVENT_TAKEN_UP,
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
            common.note_stop(
                self.store, self.run, phase, error, self.now, command=common.RUN_COMMAND
            )
            raise
        _log.info(
            "run %s planned %s", self.run.name, common.counted(len(actions), "action")
        )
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
        listed_of_type = common.listed_of_type(self.store, run_id, self.types)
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
        common.write_plan_and_report(self.layout.run_dir(self.run.name), actions, text)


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
    lines = common.wrapped(
        f"gex sync run, plan only: run {current.name} of {common.SOURCE}, begun"
        f" {current.started_at}. Nothing in the mirror was changed."
    )
    lines += [""]
    lines += common.count_lines(store, run_id, listed_of_type)
    lines += ["", f"The plan ({common.PLAN_FILE} beside this report):"]
    lines += [f"  {line}" for line in plan.summary(actions)]
    lines += [""]
    if found:
        lines += common.wrapped(
            f"Safeguards: {len(found)} tripped. A run that carries out its plan"
            " stops at such a plan unless it is given --allow-large-plan; a"
            " plan-only run does not."
        )
        for finding in found:
            lines += common.wrapped(f"this plan would be stopped: {finding}", "  ")
    else:
        lines += ["Safeguards: none is tripped."]
    lines += common.wrapped(
        f"Limits (source.sync): max_archived_files {limits.max_archived_files},"
        f" max_records_gone {limits.max_records_gone}, max_fetched_files"
        f" {limits.max_fetched_files}.",
        "  ",
    )
    if allow_large_plan:
        lines += common.wrapped(
            "--allow-large-plan was given; with --plan-only it changes nothing."
        )
    lines += [""]
    lines += common.wrapped(
        "Known records that the listing lacked and that NZGD did not give when"
        " asked for: those lacked by a run before too are no longer listed (a"
        " run that carries out its plan takes their folders to the archive);"
        " the others are first missed."
    )
    for title, reason in (
        ("Records no longer listed", compare.RECORD_NO_LONGER_LISTED),
        ("Records first missed", compare.RECORD_FIRST_MISSED),
    ):
        lines += common.id_lines(
            title,
            [
                action.record_id
                for action in actions
                if action.kind == model.MARK and action.reason == reason
            ],
        )
    lines += common.event_lines(store, run_id)
    lines += ["", f"The run's log is {common.LOG_FILE} beside this report."]
    return "\n".join(lines) + "\n"
