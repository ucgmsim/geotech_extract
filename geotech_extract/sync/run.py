"""``gex sync run``: list the source, plan, and carry the plan out.

:func:`run` brings together the pieces of a run of the sync: which run a call
goes on with (:mod:`~geotech_extract.sync.take_up`), the listing, the
comparison, the plan, the fetch (:mod:`~geotech_extract.sync.fetch`), the
apply (:mod:`~geotech_extract.sync.apply_run`), the catalog and the reports
(:mod:`~geotech_extract.sync.report`). What it shares with ``gex sync
verify`` is in :mod:`geotech_extract.sync.common`.

Before anything is asked, the configuration is checked (the source must be
``nzgd``, with ``source.root`` and ``source.types``); the source's folders
are made if absent; the source's lock is held exclusively for the whole
call; and the store is opened. A run is refused while a baseline has not
ended: both write the plan and the mirror. The run is then taken up or begun,
and ``--plan-only`` or ``--allow-large-plan`` refused where they do not fit,
by the rule of :mod:`~geotech_extract.sync.take_up` (a refusal asks nothing
and reads no key).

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
   are missing than ``source.sync.max_records_gone``, none is asked: the
   listing is in doubt, and the run is ended (see below). One that still
   answers is kept as known, with the event ``common.EVENT_ANSWERS_UNLISTED``,
   and the plan's safeguards name it. One the API refuses (401, 403) while it
   answers the count (``NzgdApi.record_exists``: the record refused, not the
   key) is kept as known too, with the event
   ``common.EVENT_REFUSED_UNLISTED``, and trips no safeguard: the reports name
   it apart. Each event is noted with the record's miss, in one transaction.
   Then the listing is compared with the store and the mirror
   (:func:`~geotech_extract.sync.compare.compare`).
3. ``PLAN``: the plan is stored, and written to ``plan.tsv`` beside
   ``report.txt``, the report of the plan
   (:func:`~geotech_extract.sync.report.plan_report`), in the run's folder.
   With ``--plan-only`` the run ends as
   :data:`~geotech_extract.sync.model.PLANNED`. Else a plan that trips a
   safeguard (``plan.findings``, and the known records missing from the
   listing that answer) stops the run, its words naming them, the plan and
   its report, until when ``--allow-large-plan`` is taken, ``--abandon`` and
   ``--plan-only``. ``--allow-large-plan`` (honoured only taking up a run at
   ``PLAN``) lets through the plan made again only if it is the plan an
   earlier call wrote (``plan.tsv`` and the store's, action for action), each
   safeguard with the event ``common.EVENT_LET_THROUGH``; another plan is
   written in its place and stops the run again. Then a plan the engine would
   refuse (``apply.check_plan``) stops the run before anything is
   downloaded. A run taken up here makes its plan again.
4. ``FETCH``: at every call, before a file is fetched, the run stops,
   nothing fetched or moved, unless the mirror, the archive and staging are
   on one filesystem and the caller can write in each
   (:func:`~geotech_extract.sync.apply_run.refuse_unfit_folders`); the files
   to fetch are put into staging
   (:func:`~geotech_extract.sync.fetch.fetch_all`), and the look before the
   apply is made (:func:`~geotech_extract.sync.apply_run.look`), which looks
   at the folders again first (they may change while a long fetch runs).
5. ``APPLY``: the plan is carried out
   (:func:`~geotech_extract.sync.apply_run.apply_run`).
6. ``CATALOG``: the catalog of the records the store knows is written
   (:func:`~geotech_extract.sync.catalog.write_catalog`), and the report of
   the run done (:func:`~geotech_extract.sync.report.run_report`); then the
   run ends as :data:`~geotech_extract.sync.model.DONE`, and the listings of
   the runs ended before it are cleared (``Store.clear_listings``; a failure
   is logged). Files not fetched and records held back do not fail the
   command: the next run plans them again, and the report and the one line
   say how many.

At the start of every call but a plan-only one, and of ``FETCH``, ``APPLY``
and ``CATALOG``, the report is written as that of a run under way, which a
run cut off (a crash, a kill) leaves, while it lists and plans too; the
report of its plan says it is under way at ``PLAN``, not plan only. While
the run works, the records of level INFO and above of the loggers of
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
:data:`~geotech_extract.sync.common.ABANDONED_BY_HAND`, under the source's lock, with no key read and no
request. The next run begins anew, and its sweep empties staging. A run at
``APPLY`` or ``CATALOG`` is half carried out: finished, not abandoned.
"""

import dataclasses
import logging
import shutil
import time
from collections.abc import Callable, Sequence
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
    take_up,
)
from geotech_extract.sync.blobs import Blobs
from geotech_extract.sync.client import NzgdApi, RecordRefused
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.layout import (
    SourceLayout,
    configured_types,
    refuse_others,
    source_layout,
)
from geotech_extract.sync.listing import list_all
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.take_up import ABANDON_COMMAND
from geotech_extract.sync.transport import Transport
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

_NOTHING_TO_ABANDON = (
    f"no run is unfinished: --abandon ends the run of {model.RUN_COMMAND} that"
    " has not ended, and none waits; no run was changed"
)
_SHOWN_IDS = 10
"""How many ids of records the finding of the records that answer names."""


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
        Carry out the plan an earlier call wrote and stopped at for its
        safeguards: honoured only taking up a run at ``PLAN`` (see the
        module's docstring and :mod:`~geotech_extract.sync.take_up`);
        refused otherwise without ``plan_only``, with which it changes
        nothing but a line of the report.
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
        key); if a baseline has not ended, ``--plan-only`` is given for a run
        whose plan is final, or ``--allow-large-plan`` for no run waiting at
        its plan, before anything is asked; with ``abandon``, if another flag
        is given, no run is unfinished or it is at ``APPLY`` or ``CATALOG``
        (nothing is changed); or if the run must stop (the API refuses the
        key or answers what is not expected, the listing is short, more
        known records are missing from it than ``max_records_gone``, the
        comparison meets what it was not built for, the plan trips a
        safeguard, is not the plan written before though the flag is given,
        or the engine refuses it, staging or the folder is not as it can be,
        the client stops).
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
    refuse_others(layout)
    types = configured_types(config)
    wanted = tuple(sorted(set(types)))
    limits = plan.limits_of(config)
    if abandon:
        _abandon(workspace, layout, clock, others=plan_only or allow_large_plan)
        return
    command = f"{model.RUN_COMMAND} {workspace.root}"
    flag = allow_large_plan and not plan_only
    if flag and not layout.store.is_file():
        raise SyncStop(
            take_up.refusal(f"no run of {model.RUN_COMMAND} waits at its plan", command)
        )
    layout.create()
    with hold(layout.lock, shared=False, holder=command):
        # Without a store a run is begun, at LIST: the key is read first, so
        # that nothing is made without it.
        key = None if layout.store.is_file() else common.read_key()
        with Store(layout.store) as store:
            common.refuse_while_another_waits(store, model.KIND_RUN)
            unfinished = store.unfinished_run(model.KIND_RUN)
            # One reading of the clock for both: a call given the flag that
            # the refusal lets through is never then found too late, and lists.
            now = clock()
            take_up.refuse(
                unfinished,
                plan_only=plan_only,
                allow_large_plan=allow_large_plan,
                now=now,
                types=wanted,
                command=command,
            )
            if key is None and (
                unfinished is None or unfinished.phase not in model.APPLYING_PHASES
            ):
                key = common.read_key()
            current, warning = take_up.current_run(store, now, wanted, unfinished)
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
                now=common.clock_text(clock),
            )
            run_dir = common.run_folder(layout, current.name)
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
        run is unfinished (the words name a baseline that waits, and that
        the earlier version that began it must end it), or it is at
        ``APPLY`` or ``CATALOG``. Nothing is changed.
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
            waiting = store.unfinished_run(model.KIND_BASELINE)
            if waiting is not None:
                left = model.adoption_left(store.package_version(waiting.run_id))
                raise SyncStop(
                    f"no run of {model.RUN_COMMAND} is unfinished; the baseline"
                    f" {waiting.name} has not ended (it is at phase {waiting.phase})."
                    f" {left}: with that version, gex sync baseline --abandon ends"
                    " it, while its folder has not moved. No run was changed"
                )
            raise SyncStop(_NOTHING_TO_ABANDON)
        name, phase = unfinished.name, unfinished.phase
        if phase in model.APPLYING_PHASES:
            raise SyncStop(
                f"run {name} is at phase {phase}: its plan is half carried out,"
                f" and is finished, not abandoned; {model.RUN_COMMAND} takes it"
                " up. The run is left as it is"
            )
        words = (
            f"the run was abandoned by {ABANDON_COMMAND} at phase {phase}: it is"
            f" ended as stopped, and nothing was moved; the next"
            f" {model.RUN_COMMAND} begins a new run, which lists the source again"
            " and empties staging"
        )
        common.abandon_run(
            store,
            layout,
            unfinished,
            words,
            clock,
            log=_log,
            write_stopped=report.write_stopped,
        )
    say(
        f"run {name} abandoned at phase {phase}: it is ended as stopped, and"
        f" nothing was moved; the next {model.RUN_COMMAND} begins a new run,"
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
                self._under_way(phase)
            if phase == model.LIST:
                list_all(self.client(), self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            if phase == model.COMPARE:
                self._ask_for_the_missing()
            if phase in (model.COMPARE, model.PLAN):
                actions = compare.compare(
                    self.store, run_id, self.types, self.layout.mirror
                )
                written = self._plan_written() if phase == model.PLAN else None
                if phase == model.COMPARE:
                    self.store.set_phase(run_id, model.PLAN)
                    phase = model.PLAN
                found = self._plan(actions)
                if self.plan_only:
                    self.store.end_run(run_id, model.PLANNED, self.now())
                    return report.planned_line(self.layout, self.run, len(actions))
                self._through_the_safeguards(found, read=written == list(actions))
                apply.check_plan(self.store, self.run, self.layout)
                self.store.set_phase(run_id, model.FETCH)
                phase = model.FETCH
                self._under_way(phase)
            if phase == model.FETCH:
                apply_run.refuse_unfit_folders(self.layout, self.run)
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
                self._under_way(phase)
            if phase == model.APPLY:
                apply_run.apply_run(self.store, self.run, self.layout, self.now)
                self.store.set_phase(run_id, model.CATALOG)
                phase = model.CATALOG
                self._under_way(phase)
            catalog.write_catalog(self.store, self.layout.catalog)
            # The report of the run done is written before the run ends, so
            # that a run done never keeps another: a stop between the two
            # leaves it at CATALOG, to be written again.
            line = report.write_done(self.store, self.run, self.layout)
            self.store.end_run(run_id, model.DONE, self.now())
        except BaseException as error:
            if phase == model.CATALOG and common.run_ended(self.store, self.run):
                raise  # Ended as done, its report written: no stop to note.
            common.note_stop(
                self.store, self.run, phase, error, self.now, command=model.RUN_COMMAND
            )
            report.write_stopped(
                self.store,
                dataclasses.replace(self.run, phase=phase),
                self.layout,
                stopped=common.stop_words(error),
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
        return line

    def _under_way(self, phase: str) -> None:
        """Write the report of the run as under way at a phase.

        Parameters
        ----------
        phase : str
            The phase it begins.
        """
        current = dataclasses.replace(self.run, phase=phase)
        report.write_under_way(self.store, current, self.layout)

    def _plan_written(self) -> list[Action] | None:
        """Read the plan an earlier call of the run stored and wrote.

        Returns
        -------
        list[Action] or None
            The store's plan, if ``plan.tsv`` in the run's folder reads back
            as it, action for action; None if no plan was written, or the
            file is another.
        """
        stored = self.store.actions(self.run.run_id)
        path = self.layout.run_dir(self.run.name) / common.PLAN_FILE
        try:
            written = plan.read_plan(path)
        except (OSError, ValueError):
            return None
        return stored if written == stored else None

    def _ask_for_the_missing(self) -> None:
        """Ask for each known record the listing lacks, unless the run did.

        One that answers is noted, and kept as known: the plan's safeguards
        name it. One the API refuses while the key is accepted
        (``client.RecordRefused``) is noted, and kept as known, with an event
        of its own kind (``common.EVENT_REFUSED_UNLISTED``), noted with its
        miss: it trips no safeguard.

        Raises
        ------
        ListingInDoubt
            Before any is asked, if more are missing than
            ``max_records_gone``: the listing is in doubt, the run is ended,
            and the next lists again.
        """
        run_id = self.run.run_id
        name = self.run.name
        missing = self.store.missing_from_listing(run_id)
        limit = self.limits.max_records_gone
        if len(missing) > limit:
            raise ListingInDoubt(
                f"{len(missing)} known records are missing from the listing, more"
                f" than the limit of {limit} (source.sync.max_records_gone); none"
                f" was asked for. The listing may be wrong: run {name} is ended."
                " Look at it; if that many records have truly left NZGD, raise"
                " source.sync.max_records_gone for the next gex sync run, which"
                " lists the source again and asks for them all",
                note=(
                    f"{len(missing)} known records were missing from the listing,"
                    f" more than the limit of {limit}: the listing is in doubt"
                ),
            )
        noted = self.store.misses(run_id)
        for record_id in missing:
            if record_id in noted:
                continue
            refused = None
            try:
                answered = self.client().record_exists(record_id)
            except RecordRefused as refusal:
                answered, refused = True, refusal.status
            event = None
            said = "answered" if answered else "did not answer"
            if refused is not None:
                said = f"was refused ({refused}) while the key is accepted"
                words = (
                    "known as listed, it is not in the listing, and asked for"
                    f" directly it is refused ({refused}) while the key is accepted"
                    " (the count answers): it is kept as known, its files as they"
                    " are, and the reports name it; it trips no safeguard"
                )
                event = (common.EVENT_REFUSED_UNLISTED, words, self.now())
            elif answered:
                words = (
                    "known as listed, it is not in the listing, yet answers when"
                    " asked for directly: it is kept as known, its files as they"
                    " are, and the plan's safeguards name it"
                )
                event = (common.EVENT_ANSWERS_UNLISTED, words, self.now())
            self.store.note_miss(run_id, record_id, answered, event=event)
            _log.info(
                "record %d is not in the listing; asked for, it %s", record_id, said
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
            The safeguards it trips: the known records missing from the
            listing that answer (not those refused while the key is
            accepted: ``common.unlisted``), if any, then ``plan.findings``.
        """
        run_id = self.run.run_id
        self.store.set_actions(run_id, actions)
        listed_of_type = common.listed_of_type(self.store, run_id, self.types)
        answering, _ = common.unlisted(self.store, run_id)
        found = [_answering(answering)] if answering else []
        found += plan.findings(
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
            plan_only=self.plan_only,
        )
        common.write_plan_and_report(self.layout.run_dir(self.run.name), actions, text)
        return found

    def _through_the_safeguards(self, found: Sequence[str], *, read: bool) -> None:
        """Stop at a plan that trips a safeguard, or that the flag is given for unread.

        Parameters
        ----------
        found : Sequence[str]
            The safeguards the plan trips.
        read : bool
            Whether the plan is the one an earlier call of the run wrote.

        Raises
        ------
        SyncStop
            Without ``--allow-large-plan``, if the plan trips a safeguard;
            with it, if the plan is not the one written before (it is written
            now in its place). The run stays at ``PLAN``; the words name the
            plan, its report, until when the flag is taken, and the ways on.
        """
        run_dir = self.layout.run_dir(self.run.name)
        where = (
            f"the plan, {run_dir / common.PLAN_FILE}, and its report,"
            f" {run_dir / common.REPORT_FILE}"
        )
        flag = (
            f"{model.RUN_COMMAND} --allow-large-plan until"
            f" {take_up.deadline(self.run)} ({take_up.HOURS} hours after the run"
            " began)"
        )
        ways = (
            f"{take_up.ABANDON_COMMAND} drops the run; {model.RUN_COMMAND}"
            " --plan-only would end it as planned, and the flag would no longer be"
            " taken"
        )
        trips = f"{common.counted(len(found), 'safeguard')}: {'; '.join(found)}"
        if self.allow_large_plan and not read:
            raise SyncStop(
                f"run {self.run.name}: the plan made again from its listing is not"
                " the plan written before (the folder or the store changed since,"
                " or no plan was written): it is written now in its place, with"
                f" its report, and nothing was fetched or moved"
                + (f"; it trips {trips}" if found else "")
                + f". Read {where}; to carry it out, give {flag} again. {ways}"
            )
        if self.allow_large_plan:
            for finding in found:
                _log.warning(
                    "a safeguard let through by --allow-large-plan: %s", finding
                )
                self.store.add_event(
                    self.run.run_id, common.EVENT_LET_THROUGH, finding, now=self.now()
                )
            return
        if found:
            raise SyncStop(
                f"run {self.run.name} stops at its plan, which trips {trips}."
                f" Nothing was fetched or moved. Read {where}; to carry it out,"
                f" give {flag}: it takes the run up, makes the plan again from the"
                f" same listing, and carries it out only if it is this plan. {ways}"
            )


def _answering(record_ids: Sequence[int]) -> str:
    """Name the known records missing from the listing that answer, as a finding.

    Parameters
    ----------
    record_ids : Sequence[int]
        Their ids, ascending.

    Returns
    -------
    str
        The finding: how many, the first ids, and that the listing may be
        wrong.
    """
    shown = ", ".join(str(record_id) for record_id in record_ids[:_SHOWN_IDS])
    if len(record_ids) > _SHOWN_IDS:
        shown += f", and {len(record_ids) - _SHOWN_IDS} more"
    return (
        "known records missing from the listing that answer when asked for"
        f" directly: {len(record_ids)} ({shown}); the listing may be wrong: they"
        " are kept as known, their files as they are"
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
        The sum of the sizes, by the entry that stands for each file's id in
        its record's list (``model.entries_by_id``; a file id that two
        records list is fetched for each, and counts for each); a size the
        listing does not give counts 0.
    """
    fetched = {
        (action.record_id, action.file_id)
        for action in actions
        if action.kind == model.FETCH
    }
    sizes: dict[tuple[int, str], int] = {}
    # The size the listing gives a file is read the same way, by hand, in
    # fetch._Phase.listed_size: a change to the rule goes into both.
    for listed in store.listed_records(run_id):
        for file_id, entry in model.entries_by_id(listed.files).items():
            key = (listed.record_id, file_id)
            if key in fetched:
                sizes[key] = entry.size or 0
    return sum(sizes.values())
