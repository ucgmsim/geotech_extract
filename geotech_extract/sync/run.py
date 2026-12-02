"""``gex sync run``: list the source, plan, and carry the plan out.

:func:`run` brings together the pieces of a run of the sync: the listing,
the comparison, the plan, the fetch (:mod:`~geotech_extract.sync.fetch`),
the apply (:mod:`~geotech_extract.sync.apply_run`), the catalog and the
reports (:mod:`~geotech_extract.sync.report`). Its sibling, ``gex sync
baseline``, which adopts a folder of files held before the sync, is
:func:`geotech_extract.sync.adopt.baseline`; what the two share is in
:mod:`geotech_extract.sync.common`.

Before anything is asked, the configuration is checked (the source must be
``nzgd``, with ``source.root`` and ``source.types``); the source's folders
are made if absent; the source's lock is held exclusively for the whole
call; and the store is opened. A run is refused while a baseline has not
ended: both write the plan and the mirror.

**Taking up.** The run of kind ``run`` that has not ended is taken up at
its phase, with an event that says so: at ``LIST``, ``COMPARE`` or
``PLAN`` if it began less than 24 hours ago and keeps the files of the
types configured now (a run records its types when it begins), else it is
ended as stopped, with the note ``abandoned`` or ``the configured types
changed``, and a new run begun, with an event that says why; at ``FETCH``,
``APPLY`` or ``CATALOG`` whatever its age, with its own types (its plan is
final), the event :data:`EVENT_TYPES_DIFFER` and a warning saying so if the
configured types are others, and ``--plan-only`` refused.

The API key is read from ``NZGD_API_KEY`` (refused if a request header
cannot carry it) before a run is begun or taken up, and only if the phase to
go on from is before ``APPLY``: a run at ``APPLY`` or ``CATALOG`` asks
nothing. Without ``--plan-only``, once the run is known, staging is swept
(:func:`~geotech_extract.sync.fetch.sweep`): all but its staged copies go.

**The phases**, each of which a run taken up goes on from:

1. ``LIST``: every record of the source with its files
   (:func:`~geotech_extract.sync.listing.list_all`); a listing that stopped
   goes on after the last record it stored.
2. ``COMPARE``: each known record that the listing lacks is asked for
   directly and the answer noted, unless the run noted it before. If more
   are missing than ``source.sync.max_records_gone``, the run stops before
   any is asked, unless ``--allow-large-plan`` is given. One that still
   answers stops it at once, unless ``--allow-large-plan`` is given: it is
   then kept as known, with the event ``common.EVENT_ANSWERS_UNLISTED``. A
   stop here leaves the listing in doubt, and the run is ended (see below).
   Then the listing is compared with the store and the mirror
   (:func:`~geotech_extract.sync.compare.compare`).
3. ``PLAN``: the plan is stored, and written to ``plan.tsv`` beside
   ``report.txt``, the report of the plan
   (:func:`~geotech_extract.sync.report.plan_report`), in the run's folder.
   With ``--plan-only`` the run ends as
   :data:`~geotech_extract.sync.model.PLANNED`. Else a plan that trips a
   safeguard (``plan.findings``) stops the run, naming them and the
   report, unless ``--allow-large-plan`` lets it through (the event
   ``common.EVENT_LET_THROUGH``, one a safeguard); and so does a plan the
   engine would refuse (``apply.check_plan``), before anything is
   downloaded. A run taken up here makes its plan again.
4. ``FETCH``: the files to fetch are put into staging
   (:func:`~geotech_extract.sync.fetch.fetch_all`), and the look before the
   apply is made (:func:`~geotech_extract.sync.apply_run.look`).
5. ``APPLY``: the plan is carried out
   (:func:`~geotech_extract.sync.apply_run.apply_run`).
6. ``CATALOG``: the catalog of the records the store knows is written
   (:func:`~geotech_extract.sync.catalog.write_catalog`); the run ends as
   :data:`~geotech_extract.sync.model.DONE`; the listings of the runs ended
   before it are cleared (``Store.clear_listings``); and the report of the
   run (:func:`~geotech_extract.sync.report.run_report`) is written. Files
   not fetched and records held back do not fail the command: the next run
   plans them again, and the report and the one line say how many.

While the run works, the records of level INFO and above of the loggers of
``geotech_extract.sync`` go to ``run.log`` in the run's folder, redacted,
whatever level the caller set. A run that stops is left unfinished at its
phase, for the next run to take up; an event of kind ``stopped`` records
why, where the store can still be written; the report of the run, stopped,
takes the place of the report (a failure to write it is logged); and the
exception goes on to the caller. A run whose listing is in doubt
(:class:`~geotech_extract.sync.errors.ListingInDoubt`) is ended as stopped
instead, its note saying why; the next run lists the source again, with an
event of kind ``new listing`` that names the run ended and why.

**Abandoning** (``--abandon``, alone): the unfinished run of kind ``run``
that has not reached ``APPLY`` is ended as stopped, its note and its event
:data:`ABANDONED_BY_HAND`, under the source's lock, with no key read and no
request. The next run begins anew, and its sweep empties staging. A run at
``APPLY`` or ``CATALOG`` is half carried out: finished, not abandoned.
"""

import dataclasses
import logging
import shutil
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

import geotech_extract
from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sync import (
    apply,
    apply_run,
    catalog,
    common,
    compare,
    fetch,
    model,
    plan,
    report,
    times,
)
from geotech_extract.sync.blobs import Blobs
from geotech_extract.sync.client import NzgdApi
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.listing import list_all
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Transport
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

ABANDONED_AFTER = 24 * 3600.0
"""How long after it began, in seconds, a run unfinished before its plan is final
is no longer taken up."""
EVENT_ABANDONED = "abandoned run"
"""The kind of the event of a run begun after another was ended as abandoned."""
EVENT_TYPES_CHANGED = "types changed"
"""The kind of the event of a run begun after another, of other types, was ended."""
EVENT_TYPES_DIFFER = "types differ"
"""The kind of the event of a run taken up at or after ``FETCH`` under other
configured types than its own."""
ABANDONED_BY_HAND = "abandoned by hand"
"""The note, and the kind of the event, of a run ended by ``--abandon``."""
ABANDON_COMMAND = f"{common.RUN_COMMAND} --abandon"
"""The command that ends a run whose plan is not yet being carried out."""
_CARRYING_OUT = (model.FETCH, model.APPLY, model.CATALOG)
"""The phases of a run whose plan is final: taken up whatever its age."""
_ASKING_NOTHING = (model.APPLY, model.CATALOG)
"""The phases from which a run makes no request: no key is read."""
_NOTHING_TO_ABANDON = (
    f"no run is unfinished: --abandon ends the run of {common.RUN_COMMAND} that"
    " has not ended, and none waits; nothing was changed"
)


def run(
    workspace: Workspace,
    config: RunConfig,
    *,
    plan_only: bool,
    allow_large_plan: bool,
    abandon: bool = False,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """List the source, compare, plan, and carry the plan out; or abandon a run.

    The steps are those of the module's docstring. One line on standard
    output names the run and, for a plan-only run, the number of actions,
    the plan and the report; for a run done, the files fetched, archived and
    renamed, what was not done, and the report.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    plan_only : bool
        Stop once the plan is written: nothing in the mirror, the archive
        or staging is changed.
    allow_large_plan : bool
        Let a plan through its safeguards; let the asking for more known
        records missing from the listing than ``max_records_gone`` through;
        and keep a missing record that still answers as known. A plan-only
        run is not stopped by the plan's safeguards; its report says that it
        was given.
    abandon : bool
        End the unfinished run, alone (see the module's docstring).
    transport : Transport or None
        What sends the requests, to the API and to the file store; the
        standard library's HTTPS client if None.
    clock : Callable[[], float]
        The time, in seconds since the epoch: for the run's times and the
        rate limit.
    sleep : Callable[[float], None]
        Sleeps a number of seconds: for the rate limit and the clients' waits.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        If the key holds a character a request header cannot carry, before
        anything is asked and no run is begun (the words hold nothing of the
        key); if a baseline has not ended, or ``--plan-only`` is given for a
        run whose plan is final, before anything is asked; with ``abandon``,
        if another flag is given, no run is unfinished or it is at ``APPLY``
        or ``CATALOG`` (nothing is changed); or if the run must stop (the
        API refuses the key or answers what is not expected, the listing is
        short, more known records are missing from it than
        ``max_records_gone`` without ``allow_large_plan``, one that is
        missing still answers without it, the comparison meets what it was
        not built for, the plan trips a safeguard without it, the engine
        refuses the plan, staging or the folder is not as it can be, the
        client stops).
    LockHeldError
        If another holds the source's lock. Nothing is asked.
    MissingSecretError
        If ``NZGD_API_KEY`` is not set and a request must be made. Nothing
        is asked, and no run begun or taken up.
    StoreError
        If the store cannot be opened or refuses a write.
    OSError
        If a file cannot be written, moved or read.
    """
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    if abandon:
        _abandon(workspace, layout, clock, others=plan_only or allow_large_plan)
        return
    layout.create()
    with hold(
        layout.lock, shared=False, holder=f"{common.RUN_COMMAND} {workspace.root}"
    ):
        # Without a store a run is begun, at LIST: the key is read first, so
        # that nothing is made without it.
        key = None if layout.store.is_file() else common.read_key()
        with Store(layout.store) as store:
            common.refuse_while_another_waits(store, model.KIND_RUN)
            unfinished = store.unfinished_run(model.KIND_RUN)
            _refuse_plan_only(unfinished, plan_only=plan_only)
            if key is None and (
                unfinished is None or unfinished.phase not in _ASKING_NOTHING
            ):
                key = common.read_key()
            current, warning = _current_run(store, clock, types, unfinished)
            carrier = transport if transport is not None else common.default_transport()
            running = _Running(
                api=None
                if key is None
                else common.make_client(store, key, carrier, clock, sleep),
                blobs=Blobs(carrier, sleep=sleep),
                store=store,
                run=current,
                layout=layout,
                types=types,
                limits=limits,
                plan_only=plan_only,
                allow_large_plan=allow_large_plan,
                now=lambda: times.utc_text(clock()),
            )
            run_dir = layout.run_dir(current.name)
            run_dir.mkdir(exist_ok=True)
            with common.run_log(run_dir / common.LOG_FILE):
                if warning is not None:
                    _log.warning("%s", warning)
                _log.info(
                    "run %s of %s, at phase %s, by gex %s",
                    current.name,
                    common.SOURCE,
                    current.phase,
                    geotech_extract.__version__,
                )
                line = running.carry_out()
    say(line)


def _refuse_plan_only(unfinished: Run | None, *, plan_only: bool) -> None:
    """Refuse ``--plan-only`` for a run whose plan is final.

    Parameters
    ----------
    unfinished : Run or None
        The run of kind ``run`` not ended, if any.
    plan_only : bool
        Whether ``--plan-only`` was given.

    Raises
    ------
    SyncStop
        If it was, and the run is at ``FETCH``, ``APPLY`` or ``CATALOG``.
        The run is left as it is.
    """
    if not plan_only or unfinished is None or unfinished.phase not in _CARRYING_OUT:
        return
    way = f"{common.RUN_COMMAND} without --plan-only takes it up"
    if unfinished.phase == model.FETCH:
        way += f", or {ABANDON_COMMAND} ends it"
    raise SyncStop(
        f"run {unfinished.name} has not ended and is at phase {unfinished.phase}:"
        f" its plan is final and is being carried out, so --plan-only makes none;"
        f" {way}. Nothing was asked or changed"
    )


def _current_run(
    store: Store,
    clock: Callable[[], float],
    types: Collection[str],
    unfinished: Run | None,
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
    unfinished : Run or None
        The run of kind ``run`` not ended, if any.

    Returns
    -------
    tuple[Run, str or None]
        The run not ended, if it is at ``FETCH`` or later, or it began less
        than 24 hours ago and keeps the files of the configured types; else
        a new run, after the one not ended (if any) is ended as stopped,
        abandoned or for its types. And a warning for the run's log, that a
        run was ended or is taken up under other configured types; None if
        there is none. A new run begun after a run ended as stopped has an
        event of kind ``new listing`` that names it and its note.

    Raises
    ------
    StoreError
        If the store refuses a write.
    """
    now = clock()
    wanted = tuple(sorted(set(types)))
    if unfinished is None:
        return (
            common.begin_run(store, model.KIND_RUN, times.utc_text(now), wanted),
            None,
        )
    late = now - times.utc_seconds(unfinished.started_at) >= ABANDONED_AFTER
    carrying_out = unfinished.phase in _CARRYING_OUT
    if carrying_out or (not late and unfinished.types == wanted):
        store.add_event(
            unfinished.run_id,
            common.EVENT_TAKEN_UP,
            f"at phase {unfinished.phase}",
            now=times.utc_text(now),
        )
        if unfinished.types == wanted:
            return unfinished, None
        words = (
            f"it keeps the files of the types {common.named_types(unfinished.types)},"
            " as when it began, since its plan is final: the configured types are"
            f" now {common.named_types(wanted)}, which the next run keeps"
        )
        store.add_event(
            unfinished.run_id, EVENT_TYPES_DIFFER, words, now=times.utc_text(now)
        )
        return unfinished, (
            f"run {unfinished.name}, begun at {unfinished.started_at}, is taken up"
            f" at phase {unfinished.phase}; {words}"
        )
    if late:
        note, kind = "abandoned", EVENT_ABANDONED
        words = "was ended as abandoned"
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, was not"
            " taken up after 24 hours: ended as abandoned"
        )
    else:
        note, kind = "the configured types changed", EVENT_TYPES_CHANGED
        words = (
            f"kept the files of the types {common.named_types(unfinished.types)},"
            " and was ended: the configured types are now"
            f" {common.named_types(wanted)}"
        )
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, kept the"
            f" files of the types {common.named_types(unfinished.types)}; the"
            f" configured types are now {common.named_types(wanted)}: it is ended,"
            " and a new run begun"
        )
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


def _abandon(
    workspace: Workspace,
    layout: SourceLayout,
    clock: Callable[[], float],
    *,
    others: bool,
) -> None:
    """End the unfinished run whose plan is not yet being carried out.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    layout : SourceLayout
        The source's folders.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    others : bool
        Whether another flag was given beside ``--abandon``.

    Raises
    ------
    SyncStop
        If another flag was given, no store is there (nothing is made), no
        run is unfinished, or it is at ``APPLY`` or ``CATALOG``. Nothing is
        changed.
    LockHeldError
        If another holds the source's lock.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    if others:
        raise SyncStop(
            "--abandon is given alone: it ends the unfinished run, and"
            " --plan-only and --allow-large-plan are for a run that goes on;"
            " nothing was changed"
        )
    if not layout.store.is_file():
        raise SyncStop(_NOTHING_TO_ABANDON)
    with (
        hold(layout.lock, shared=False, holder=f"{ABANDON_COMMAND} {workspace.root}"),
        Store(layout.store) as store,
    ):
        unfinished = store.unfinished_run(model.KIND_RUN)
        if unfinished is None:
            raise SyncStop(_NOTHING_TO_ABANDON)
        name, phase = unfinished.name, unfinished.phase
        if phase in _ASKING_NOTHING:
            raise SyncStop(
                f"run {name} is at phase {phase}: its plan is half carried out,"
                f" and is finished, not abandoned; {common.RUN_COMMAND} takes it"
                " up. Nothing was changed"
            )
        now = times.utc_text(clock())
        store.end_run(unfinished.run_id, model.STOPPED, now, note=ABANDONED_BY_HAND)
        words = (
            f"the run was abandoned by {ABANDON_COMMAND} at phase {phase}: it is"
            f" ended as stopped, and nothing was moved; the next"
            f" {common.RUN_COMMAND} begins a new run, which lists the source again"
            " and empties staging"
        )
        store.add_event(unfinished.run_id, ABANDONED_BY_HAND, words, now=now)
        run_dir = layout.run_dir(name)
        if run_dir.is_dir():
            with common.run_log(run_dir / common.LOG_FILE):
                _log.info("run %s: %s", name, words)
                report.write_stopped(store, unfinished, layout, stopped=words)
    say(
        f"run {name} abandoned at phase {phase}: it is ended as stopped, and"
        f" nothing was moved; the next {common.RUN_COMMAND} begins a new run,"
        " which lists the source again"
    )


@dataclass
class _Running:
    """A run of the sync on its way through its phases.

    Attributes
    ----------
    api : NzgdApi or None
        The API; None for a run at ``APPLY`` or ``CATALOG``, which asks
        nothing.
    blobs : Blobs
        The file store.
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
    plan_only : bool
        Whether ``--plan-only`` was given.
    allow_large_plan : bool
        Whether ``--allow-large-plan`` was given.
    now : Callable[[], str]
        The time, in UTC.
    """

    api: NzgdApi | None
    blobs: Blobs
    store: Store
    run: Run
    layout: SourceLayout
    types: tuple[str, ...]
    limits: plan.Limits
    plan_only: bool
    allow_large_plan: bool
    now: Callable[[], str]

    def client(self) -> NzgdApi:
        """Give the API, for a phase that asks it.

        Returns
        -------
        NzgdApi
            The API.

        Raises
        ------
        SyncStop
            If there is none: the key is read for every phase before
            ``APPLY``, so this is a fault of the code.
        """
        if self.api is None:
            raise SyncStop(f"run {self.run.name} must ask the API, and has no key")
        return self.api

    def carry_out(self) -> str:
        """Go through the phases from the run's own, to its end.

        Returns
        -------
        str
            The one line that says what was done.

        Raises
        ------
        BaseException
            Whatever stops the run: it is left unfinished at its phase (or
            ended as stopped, if its listing is in doubt), an event of kind
            ``stopped`` says why, where the store can still be written, and
            its report says so.
        """
        run_id = self.run.run_id
        phase = self.run.phase
        try:
            if not self.plan_only:
                fetch.sweep(self.store, self.run, self.layout)
            if phase == model.LIST:
                list_all(self.client(), self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            if phase == model.COMPARE:
                self._ask_for_the_missing()
            if phase in (model.COMPARE, model.PLAN):
                actions = compare.compare(
                    self.store,
                    run_id,
                    self.types,
                    self.layout.mirror,
                    keep_answering=self.allow_large_plan,
                )
                if phase == model.COMPARE:
                    self.store.set_phase(run_id, model.PLAN)
                    phase = model.PLAN
                found = self._plan(actions)
                if self.plan_only:
                    self.store.end_run(run_id, model.PLANNED, self.now())
                    return report.planned_line(self.layout, self.run, len(actions))
                self._through_the_safeguards(found)
                apply.check_plan(self.store, self.run, self.layout)
                self.store.set_phase(run_id, model.FETCH)
                phase = model.FETCH
            if phase == model.FETCH:
                fetch.fetch_all(
                    self.client(),
                    self.blobs,
                    self.store,
                    self.run,
                    self.layout,
                    self.now,
                )
                apply_run.look(self.store, self.run, self.layout, self.now)
                self.store.set_phase(run_id, model.APPLY)
                phase = model.APPLY
            if phase == model.APPLY:
                apply_run.apply_run(self.store, self.run, self.layout, self.now)
                self.store.set_phase(run_id, model.CATALOG)
                phase = model.CATALOG
            catalog.write_catalog(self.store, self.layout.catalog)
            self.store.end_run(run_id, model.DONE, self.now())
        except BaseException as error:
            common.note_stop(
                self.store, self.run, phase, error, self.now, command=common.RUN_COMMAND
            )
            detail = str(error)
            report.write_stopped(
                self.store,
                dataclasses.replace(self.run, phase=phase),
                self.layout,
                stopped=type(error).__name__ + (f": {detail}" if detail else ""),
            )
            raise
        try:
            self.store.clear_listings(keep=run_id)
        except StoreError as failure:
            _log.warning(
                "the listings of the runs before cannot be cleared: %s; the end of"
                " the next run clears them",
                failure,
            )
        return report.write_done(self.store, self.run, self.layout)

    def _ask_for_the_missing(self) -> None:
        """Ask for each known record the listing lacks, unless the run did.

        Raises
        ------
        ListingInDoubt
            Before any is asked, if more are missing than
            ``max_records_gone`` and ``--allow-large-plan`` was not given; or,
            without it, at the first that answers, which is noted. Either way
            the listing is in doubt: the run is ended, and the next lists
            again.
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
            answered = self.client().record_exists(record_id)
            self.store.note_miss(run_id, record_id, answered)
            _log.info(
                "record %d is not in the listing; asked for, it %s",
                record_id,
                "answered" if answered else "did not answer",
            )
            if answered and not self.allow_large_plan:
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
            if answered:
                self.store.add_event(
                    run_id,
                    common.EVENT_ANSWERS_UNLISTED,
                    "known as listed, it is not in the listing, yet answers when"
                    " asked for directly: it is kept as known, its files as they"
                    " are, since --allow-large-plan was given",
                    record_id=record_id,
                    now=self.now(),
                )

    def _plan(self, actions: Sequence[Action]) -> list[str]:
        """Store the plan, and write it and its report to the run's folder.

        Parameters
        ----------
        actions : Sequence[Action]
            The plan.

        Returns
        -------
        list[str]
            The safeguards it trips (``plan.findings``).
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
        text = report.plan_report(
            self.store,
            self.run,
            actions,
            self.limits,
            found,
            listed_of_type=listed_of_type,
            allow_large_plan=self.allow_large_plan,
        )
        common.write_plan_and_report(self.layout.run_dir(self.run.name), actions, text)
        return found

    def _through_the_safeguards(self, found: Sequence[str]) -> None:
        """Stop at a plan that trips a safeguard, unless told to let it through.

        Parameters
        ----------
        found : Sequence[str]
            The safeguards the plan trips.

        Raises
        ------
        SyncStop
            If it trips one and ``--allow-large-plan`` was not given: the
            words name each and the report. The run stays at ``PLAN``.
        """
        if not found:
            return
        if not self.allow_large_plan:
            run_dir = self.layout.run_dir(self.run.name)
            raise SyncStop(
                f"run {self.run.name} stops at its plan, which trips"
                f" {common.counted(len(found), 'safeguard')}: {'; '.join(found)}."
                f" Nothing was fetched or moved. Read the plan,"
                f" {run_dir / common.PLAN_FILE}, and its report,"
                f" {run_dir / common.REPORT_FILE}; to carry it out, give"
                f" --allow-large-plan to the next {common.RUN_COMMAND}, which takes"
                " the run up and plans again from the same listing"
            )
        for finding in found:
            _log.warning("a safeguard let through by --allow-large-plan: %s", finding)
            self.store.add_event(
                self.run.run_id, common.EVENT_LET_THROUGH, finding, now=self.now()
            )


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
