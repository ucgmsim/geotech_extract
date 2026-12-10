"""``gex sync run``: list NZGD, make a plan, and carry the plan out.

This module does one *call* of ``gex sync run``: one command, from its start
to its end. A *run* of the sync is the whole work, from the listing to the
catalog, and it can take several calls: a run that stops is left unfinished,
and the next call takes it up. ``geotech_extract/cli.py::sync_run_command``
calls :func:`run`. :func:`run` makes the checks that come before the phases
(the numbered list in its docstring gives them in their order), and chooses
the run to go on with (:mod:`~geotech_extract.sync.take_up`); then
:meth:`_Running.carry_out` goes through the phases. The other parts of a run
have modules of their own: the listing, the comparison, the plan, the fetch
(:mod:`~geotech_extract.sync.fetch`), the apply
(:mod:`~geotech_extract.sync.apply_run`), the catalog and the reports
(:mod:`~geotech_extract.sync.report`). What a run shares with ``gex sync
verify`` is in :mod:`geotech_extract.sync.common`.

When you would change it: to add a step to a run, or to change what a call
checks before it begins.

Be careful: the order of the checks in :func:`run`
and of the steps in :meth:`_Running.carry_out` keeps the sync safe, and
comments say why at each step. The words of every
:class:`~geotech_extract.sync.errors.SyncStop` raised here are stored, in
``report.txt`` and in the store's events, and ``sync/status.py`` reads some of
them back: do not change them. Run ``tests/sync`` whole after a change (it
takes over ten minutes). The recipe ``docs/tasks/recover-a-stopped-sync.md``
says what a person does with each stop. The guide
``docs/how-the-sync-works.md`` tells the story of a run and of a call, step by
step; read it before you change this file.

**The phases**, in order. A run taken up goes on from the phase it stopped
in.

1. ``LIST`` asks NZGD for every record of the source with its files
   (:func:`~geotech_extract.sync.listing.list_all`). A listing that stopped
   goes on after the last record it stored.
2. ``COMPARE`` asks NZGD for each known record that the listing lacks, and
   notes the answer, unless the run noted it before. If more are missing
   than ``source.sync.max_records_gone``, none is asked: the listing is in
   doubt, and the run is ended (see "A stop" below). A missing record that
   still answers is kept as known, with the event
   ``common.EVENT_ANSWERS_UNLISTED``, and the plan's safeguards name it. A
   missing record that the API refuses (401, 403) while it answers the
   count is kept as known too: the record is refused, not the key
   (``NzgdApi.record_exists``). It gets the event
   ``common.EVENT_REFUSED_UNLISTED`` and trips no safeguard; the reports
   name it apart. Each event is noted with the record's miss, in one
   transaction. Then the listing is compared with the store and the mirror
   (:func:`~geotech_extract.sync.compare.compare`).
3. ``PLAN`` asks nothing. The plan is stored, and written to ``plan.tsv`` in
   the run's folder, beside ``report.txt``, the report of the plan
   (:func:`~geotech_extract.sync.report.plan_report`). A run taken up at
   this phase makes its plan again. With ``--plan-only`` the run ends here,
   as :data:`~geotech_extract.sync.model.PLANNED`. Otherwise the plan is
   checked against the safeguards, and a plan that trips one stops the run.
   The safeguards it trips (the code calls them *findings*) are those of
   ``plan.findings``, and the known records missing from the listing that
   answer. The words of the stop name them, the plan and its report, the
   time until which ``--allow-large-plan`` is taken, and the options
   ``--abandon`` and ``--plan-only``. ``--allow-large-plan`` works only when
   the call takes up a run at ``PLAN``, and only if the plan made again
   equals the plan that an earlier call wrote: ``plan.tsv`` and the store's
   plan, action for action. Each safeguard let through gets the event
   ``common.EVENT_LET_THROUGH``. If the plan made again is another plan, it
   is written in place of the old one, and the run stops again. Then a plan
   that the engine would refuse (``apply.check_plan``) stops the run before
   anything is downloaded. The *engine* is the code that moves files into
   the mirror and the archive (``sync/apply.py``).
4. ``FETCH`` asks NZGD and its file store. At every call, before a file is
   fetched, the run stops unless the mirror, the archive and staging are on
   one filesystem and the caller can write in each
   (:func:`~geotech_extract.sync.apply_run.refuse_unfit_folders`). If it
   stops there, nothing more is fetched, and nothing is moved. The files to
   fetch are downloaded into staging
   (:func:`~geotech_extract.sync.fetch.fetch_all`).
   Then the look before the apply is made
   (:func:`~geotech_extract.sync.apply_run.look`). The look checks the
   folders again first, because they may change while a long fetch runs.
5. ``APPLY`` asks nothing. The plan is carried out: the files are moved
   into the mirror and the archive
   (:func:`~geotech_extract.sync.apply_run.apply_run`).
6. ``CATALOG`` asks nothing. The catalog of the records that the store
   knows is written (:func:`~geotech_extract.sync.catalog.write_catalog`),
   then the report of the run done
   (:func:`~geotech_extract.sync.report.run_report`). Then the run ends as
   :data:`~geotech_extract.sync.model.DONE`, and the listings of the runs
   ended before it are cleared (``Store.clear_listings``; a failure is only
   logged). Files not fetched and records held back do not make the command
   fail: the next run plans them again, and the report and the one line say
   how many.

**The report and the log:**

- The report is written as that of a run under way at the start of every
  call but a plan-only one, and at the start of ``FETCH``, ``APPLY`` and
  ``CATALOG``. So a run cut off (a crash, a kill) leaves a report that says
  it was under way, also while it lists and plans. The report of its plan
  says that it is under way at ``PLAN``, not ``plan only``.
- While the run works, the records of level INFO and above of the loggers
  of ``geotech_extract.sync`` go to ``run.log`` in the run's folder,
  redacted (the API key never shows), whatever level the caller set.

**A stop:**

- A stop before ``APPLY`` has changed nothing in the mirror. A stop in
  ``APPLY`` or ``CATALOG`` leaves the run half applied, and only a later
  call of ``gex sync run`` can finish it.
- A run that stops is left unfinished at its phase, for the next call to
  take up. An event of kind ``stopped`` records why, where the store can
  still be written. The report of the run, stopped, takes the place of the
  report (a failure to write it is logged). The exception goes on to the
  caller.
- A run whose listing is in doubt
  (:class:`~geotech_extract.sync.errors.ListingInDoubt`) is ended as stopped
  instead, and its note says why. The next call begins a new run that lists
  the source again, with an event of kind ``new listing`` that names the run
  ended and why.

**Abandoning** (``--abandon``, given alone): the unfinished run of kind
``run`` that has not reached ``APPLY`` is ended as stopped. Its note and its
event are :data:`~geotech_extract.sync.common.ABANDONED_BY_HAND`. This is done
under the source's lock, with no key read and no request. The next call
begins a new run, and its sweep empties staging. A run at ``APPLY`` or
``CATALOG`` is half carried out: it is finished, not abandoned.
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
_RECOVER = "docs/tasks/recover-a-stopped-sync.md"
"""The recipe that a stop at a plan sends a person to, by its sections."""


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
    """Do one call of ``gex sync run``: take up or begin a run, or abandon one.

    ``cli.py::sync_run_command`` calls it. The phases are those of the
    module's docstring. One line on standard output names the run and, for
    a plan-only run, the number of actions, the plan and the report; for a
    run done, the files fetched, archived and renamed, what was not done,
    and the report.

    The order of the steps keeps the sync safe; do not change it without
    reading this:

    1. The configuration is checked first (the source must be ``nzgd``, with
       ``source.root`` and ``source.types``), and the owner and permissions
       of the source's folders, before any folder is made.
    2. ``--abandon`` is done apart (:func:`_abandon`): it reads no key and
       asks nothing.
    3. ``--allow-large-plan`` without ``--plan-only``, with no store, is
       refused before the source's folders are made, so that the refused
       call makes nothing
       (``test_the_flag_on_an_empty_root_is_refused_and_makes_nothing``).
       Then the source's folders are made, if they are not there.
    4. The source's lock is held alone (exclusively) for the rest of the
       call.
    5. With no store, the key is read before the store is made: a first
       call with no key begins no run. Then the store is opened.
    6. A call is refused while a baseline has not ended, because both write
       the plan and the mirror. A *baseline* is a run of kind ``baseline``:
       the adoption, once, of a folder of files held before the sync, made
       by ``gex sync baseline`` of an earlier version
       (``model.KIND_BASELINE``). Then ``take_up.refuse`` refuses
       ``--plan-only`` and ``--allow-large-plan`` where they do not fit, by
       the rule of :mod:`~geotech_extract.sync.take_up`. Both refusals come
       before ``take_up.current_run``. A refused call asks nothing, reads no
       key, and begins, takes up or ends no run. It may make the source's
       missing folders, and bring an older store to this version's schema.
    7. The clock is read once, for both ``take_up.refuse`` and
       ``take_up.current_run``. If it were read twice, a call given
       ``--allow-large-plan`` a second before the deadline could pass the
       refusal, then be found too late by the take-up, and list NZGD again
       (``test_a_call_given_the_flag_at_the_deadline_reads_the_clock_once``).
    8. With a store, the key is read from ``NZGD_API_KEY`` after the
       refusals, and only for a run that goes on from a phase before
       ``APPLY``: a run at ``APPLY`` or ``CATALOG`` asks nothing. In step 5
       and here, a key that a request header cannot carry is refused.
    9. The run is taken up or begun, and :meth:`_Running.carry_out` goes
       through its phases, while the sync's log records go to its
       ``run.log``. Without ``--plan-only`` it first sweeps staging
       (:func:`~geotech_extract.sync.fetch.sweep`): all goes but the run's
       own staged copies.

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
        module's docstring and :mod:`~geotech_extract.sync.take_up`). For a
        run at ``FETCH`` or later it changes nothing; else, without
        ``plan_only``, it is refused. With ``plan_only`` it changes nothing
        but a line of the report.
    abandon : bool
        End the unfinished run, alone (see the module's docstring).
    transport : Transport or None
        What sends the requests, to the API and to the file store; the
        standard library's HTTPS client if None. It is passed in so that the
        tests can give a fake NZGD.
    clock : Callable[[], float]
        A function that gives the time, in seconds since the epoch: for the
        run's times and the rate limit. It is passed in so that the tests can
        set the time ("Functions passed as arguments" in
        ``docs/changing-the-code.md``).
    sleep : Callable[[float], None]
        A function that sleeps a number of seconds: for the rate limit and
        the clients' waits. It is passed in so that the tests need not wait.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        In each of these cases:

        - before anything is asked, and no run is begun: the key holds a
          character that a request header cannot carry (the words hold
          nothing of the key);
        - before anything is asked: a baseline has not ended;
          ``--plan-only`` is given for a run whose plan is final; or
          ``--allow-large-plan`` is given without ``--plan-only``, no run
          waits at its plan that this call would take up, and none is past
          its plan;
        - with ``abandon``, and no run is changed: another flag is given,
          no run is unfinished, or the run is at ``APPLY`` or ``CATALOG``;
        - the run must stop: the API refuses the key or answers what is not
          expected; the listing is short; more known records are missing
          from it than ``max_records_gone``; the comparison meets what it
          was not built for; the plan trips a safeguard, or is not the plan
          written before though the flag is given, or the engine (the code
          that moves files, ``sync/apply.py``) refuses it; staging or the
          folder is not as it can be; the client stops.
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
    # Step 1 of the docstring: checks that make nothing.
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    refuse_others(layout)
    types = configured_types(config)
    wanted = tuple(sorted(set(types)))
    limits = plan.limits_of(config)
    # Step 2: --abandon takes its own way, with no key and no request.
    if abandon:
        _abandon(workspace, layout, clock, others=plan_only or allow_large_plan)
        return
    command = f"{model.RUN_COMMAND} {workspace.root}"
    # Step 3: with no store, no run can wait at its plan. The flag is refused
    # here, before layout.create(), so that the refused call makes no folder.
    flag = allow_large_plan and not plan_only
    if flag and not layout.store.is_file():
        raise SyncStop(
            take_up.refusal(f"no run of {model.RUN_COMMAND} waits at its plan", command)
        )
    layout.create()
    # Step 4: the lock is held alone to the end of the call. Another command
    # that takes the source's lock is refused meanwhile.
    with hold(layout.lock, shared=False, holder=command):
        # Without a store a run is begun, at LIST: the key is read first, so
        # that nothing is made without it.
        key = None if layout.store.is_file() else common.read_key(layout, transport)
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
                key = common.read_key(layout, transport)
            current, warning = take_up.current_run(store, now, wanted, unfinished)
            carrier = transport if transport is not None else common.default_transport()
            running = _Running(
                # No key is read for a run at APPLY or CATALOG (step 8): it asks
                # nothing, so it gets no client of the API.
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
    """End by hand the unfinished run that has not reached ``APPLY`` (``--abandon``).

    The run is ended as stopped, with the note ``abandoned by hand``. Nothing
    is asked, no key is read and no file is moved. The next call begins a new
    run, which lists NZGD again. Do not mix it up with the note
    ``abandoned``, which the next call writes on a run begun 24 hours or
    more before that has not reached ``FETCH`` (``take_up.current_run``).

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
        ``APPLY`` or ``CATALOG``. No run is changed.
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
    """A run of the sync on its way through its phases, in one call.

    :func:`run` makes it once it knows the run, and calls
    :meth:`carry_out`.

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
        A function that gives the time, in UTC, as text: call it,
        ``self.now()``, to get the time. It is made from the clock that
        :func:`run` is given, so that the tests can set the time.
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
        """Go through the phases, from the phase the run is at, to its end.

        Each ``if phase == ...`` block below is one phase. At its end each
        block sets the next phase, in the store and in the local ``phase``,
        so the next block runs too. In one call, the phases follow one
        another until the run ends or stops. ``self.run.phase`` keeps the
        phase that the call began at; the local ``phase`` says where the run
        is now, and a stop is noted at it.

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
        # Where the run is now; it moves on with the run. self.run.phase stays
        # the phase that the call began at.
        phase = self.run.phase
        try:
            # Empty staging of all but this run's own staged copies, and write
            # the report as under way, so that a call cut off leaves a report
            # that says so. A plan-only call changes nothing in staging.
            if not self.plan_only:
                fetch.sweep(self.store, self.run, self.layout)
                self._under_way(phase)
            # LIST asks NZGD for every record and its files. A stop here leaves
            # the run at LIST. The next call, if it takes the run up (within 24
            # hours of its start, under the same types: take_up.py), goes on
            # after the last record stored.
            if phase == model.LIST:
                list_all(self.client(), self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            # COMPARE asks NZGD for each known record that the listing lacks.
            # Too many missing ends the run (ListingInDoubt). A stop here
            # leaves the run at COMPARE. The next call, if it takes the run up
            # (as for LIST), asks only the records not yet asked.
            if phase == model.COMPARE:
                self._ask_for_the_missing()
            # The end of COMPARE, then PLAN; they ask nothing. The listing is
            # compared with the store and the mirror, and the plan is stored
            # and written. A run taken up at PLAN makes its plan again here,
            # from the same listing. A stop in the comparison leaves the run at
            # the phase it was at; a stop after it leaves it at PLAN. Nothing
            # has been fetched or moved.
            if phase in (model.COMPARE, model.PLAN):
                actions = compare.compare(
                    self.store, run_id, self.types, self.layout.mirror
                )
                # Read the plan that an earlier call wrote BEFORE self._plan()
                # writes the new one over plan.tsv and the store's plan:
                # --allow-large-plan compares the two.
                written = self._plan_written() if phase == model.PLAN else None
                if phase == model.COMPARE:
                    self.store.set_phase(run_id, model.PLAN)
                    phase = model.PLAN
                found = self._plan(actions)
                if self.plan_only:
                    self.store.end_run(run_id, model.PLANNED, self.now())
                    return report.planned_line(self.layout, self.run, len(actions))
                # read: whether the plan made again is the plan that an
                # earlier call wrote, which a person could read. Only then
                # may --allow-large-plan let it through.
                self._through_the_safeguards(found, read=written == list(actions))
                # The engine (sync/apply.py, which moves the files) looks at
                # the plan as it would before its first move. A plan it
                # would refuse stops the run here, at PLAN, before any
                # download.
                apply.check_plan(self.store, self.run, self.layout)
                self.store.set_phase(run_id, model.FETCH)
                phase = model.FETCH
                self._under_way(phase)
            # FETCH asks NZGD and its file store. It checks the folders,
            # downloads the files to fetch into staging, and looks at the plan
            # once more. A stop here leaves the run at FETCH: what is in
            # staging is kept, and the next call fetches only the rest.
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
            # APPLY moves the files into the mirror and the archive; it asks
            # nothing. From here the run can no longer be abandoned. A stop
            # here leaves the run half applied, and the next call finishes it.
            if phase == model.APPLY:
                apply_run.apply_run(self.store, self.run, self.layout, self.now)
                self.store.set_phase(run_id, model.CATALOG)
                phase = model.CATALOG
                self._under_way(phase)
            # CATALOG writes the catalog and the report of the run done, then
            # ends the run as done; it asks nothing.
            catalog.write_catalog(self.store, self.layout.catalog)
            # The report of the run done is written before the run ends, so
            # that a run done never keeps another: a stop between the two
            # leaves it at CATALOG, to be written again.
            line = report.write_done(self.store, self.run, self.layout)
            self.store.end_run(run_id, model.DONE, self.now())
        # BaseException, not Exception: Ctrl-C (KeyboardInterrupt) and the
        # signals that gex turns into SystemExit stop a run too, and they must
        # get their event and their report. The error is always raised again.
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
            The safeguards it trips, one line each (the code calls them
            findings, ``found``): the known records missing from the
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
        """Stop at a tripped safeguard; with the flag, at a plan not written before.

        ``--allow-large-plan`` lets a plan through only if the plan made
        again equals the plan that an earlier call wrote: that is the plan a
        person could read. With the flag, another plan stops the run even if
        it trips no safeguard. Each safeguard that the flag lets through gets
        an event and a line of the run's log.

        Parameters
        ----------
        found : Sequence[str]
            The safeguards the plan trips, one line each.
        read : bool
            Whether the plan made again equals the plan that an earlier call
            of the run wrote (in ``plan.tsv`` and in the store).

        Raises
        ------
        SyncStop
            Without ``--allow-large-plan``, if the plan trips a safeguard;
            with it, if the plan is not the one written before (it is written
            now in its place). The run stays at ``PLAN``. The words name the
            plan, its report, the time until which the flag is taken, and
            the other ways on. Those of the first say, in this order, what the
            safeguards found, what to read and the two settings to check, the
            other ways on, and last the flag, with the one case it is right
            for.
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

        def ways(page: str) -> str:
            """Name the other ways on, --abandon with the case it is right for.

            So that --abandon does not read as the easy way out. The words are
            short sentences, the last without its full stop: the caller ends it.

            Parameters
            ----------
            page : str
                How the words name the recover recipe.

            Returns
            -------
            str
                The words.
            """
            return (
                f"{take_up.ABANDON_COMMAND} drops the run, and the next run lists"
                " the source again. It is right when the listing may be wrong (the"
                f" box at the top of {page}). Once types is fixed it is not needed:"
                f" the next {model.RUN_COMMAND} ends this run itself."
                f" {model.RUN_COMMAND} --plan-only would end the run as planned,"
                " and --allow-large-plan would no longer be taken"
            )

        trips = f"{common.counted(len(found), 'safeguard')}: {'; '.join(found)}"
        if self.allow_large_plan and not read:
            raise SyncStop(
                f"run {self.run.name}: the plan made again from its listing is not"
                " the plan written before (the folder or the store changed since,"
                " or no plan was written): it is written now in its place, with"
                f" its report, and nothing was fetched or moved"
                + (f"; it trips {trips}" if found else "")
                + f". Read {where}; to carry it out, give {flag} again."
                f" {ways(_RECOVER)}."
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
            # What was found, what to read, the two settings that most often
            # make a plan large, and last the flag with its one case: with a
            # typo in types, the flag would archive every file of a type.
            raise SyncStop(
                f"run {self.run.name} stops at its plan, which trips {trips}."
                f" Nothing was fetched or moved. Read {where}, with section 2 of"
                f" {_RECOVER}. Check types in config.toml against the lines under"
                " Types: of gex sync status (section 1, step 4 of that page): a"
                " typo there makes the plan archive every file of a type. Check"
                " root in config.toml: the line Data folder: of gex sync status"
                " must show the folder of the real mirror. If either is wrong, fix"
                " it, and do not carry this plan out. Other ways on:"
                f" {ways('that page')}. Only if every action of the plan is right,"
                f" give {flag}: it takes the run up, makes the plan again from the"
                " same listing, and carries it out only if it is this plan"
                " (section 3 of that page)."
            )


def _answering(record_ids: Sequence[int]) -> str:
    """Name the known records missing from the listing that answer: a safeguard tripped.

    Parameters
    ----------
    record_ids : Sequence[int]
        Their ids, ascending.

    Returns
    -------
    str
        The line of the safeguard: how many, the first ids, and that the
        listing may be wrong.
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
