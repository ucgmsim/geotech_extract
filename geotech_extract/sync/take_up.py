"""Which run a call of ``gex sync run`` goes on with, and what it refuses before.

A *call* is one ``gex sync run`` command, from its start to its end. One run
can take several calls: a run that stops is left unfinished, and the next
call takes it up (goes on with it, from its phase) or ends it and begins a
new run. This module holds that rule (:func:`current_run`), and the
refusals that come before anything is asked (:func:`refuse`).

Where it sits in a run: ``sync/run.py::run`` calls :func:`refuse`, then
:func:`current_run`, under the source's lock, before any phase. The reports
(``sync/report.py``) print :func:`what_next`, and ``gex sync status``
(``sync/status.py``) uses :func:`deadline`. This file calls the store
(``store.Store``) to end, begin and note runs, and ``common.begin_run``.

When you would change it: when the rule of taking up must change, such as
the 24 hours (``model.TAKEN_UP_WITHIN``) or which runs a call goes on with.
Then change the two other places named below too, and the guides that tell
the rule.

**The rule of taking up** (:func:`current_run`). For the unfinished run of
kind ``run`` there are three cases:

1. It is at ``LIST``, ``COMPARE`` or ``PLAN``, it began less than 24 hours
   ago (``model.TAKEN_UP_WITHIN``), and it keeps the files of the types
   configured now (a run records its types when it begins): it is taken up
   at its phase, with an event that says so.
2. It is at ``LIST``, ``COMPARE`` or ``PLAN``, and it began 24 hours ago or
   more, or the configured types are now others: it is ended as stopped,
   with the note ``abandoned`` or ``the configured types changed``. A new
   run is begun, with an event that names the run ended and says why. Why
   24 hours: a listing older than a day may no longer describe NZGD, so a
   plan made from it is not carried out, and the new run lists again.
3. It is at ``FETCH``, ``APPLY`` or ``CATALOG``
   (``model.CARRYING_OUT_PHASES``): it is taken up whatever its age, with
   its own types, because its plan is final and is being carried out. If
   the configured types are others, the event :data:`EVENT_TYPES_DIFFER`
   and a warning say so.

The note ``abandoned`` of case 2 is not ``abandoned by hand``. The next call
writes ``abandoned`` on a run left too long; ``gex sync run --abandon``
writes ``abandoned by hand`` (``sync/run.py::_abandon``).

**Refused before anything is asked** (:func:`refuse`). A refused call asks
nothing, reads no key, and begins, takes up or ends no run. It may make the
source's missing folders, and bring an older store to this version's schema.

- ``--plan-only`` is refused for a run whose plan is being carried out
  (at ``FETCH`` or later).
- ``--allow-large-plan`` without ``--plan-only`` is refused unless the call
  takes up a run that waits at ``PLAN`` (case 1 above), or the run is at
  ``FETCH`` or later (case 3). The flag carries out only a plan that an
  earlier call wrote, so that the plan carried out is one that a person
  could read first. So it is refused when no run waits, when the run waits
  at ``LIST`` or ``COMPARE``, and when it waits at ``PLAN`` but too old or
  of other types (case 2).
- When the call takes up a run at ``FETCH`` or later, the flag changes
  nothing: that run's plan was let through already. With ``--plan-only``
  the flag changes nothing either.

**This file is delicate.** What it guarantees:

- A run before ``FETCH`` is taken up only by a call that begins less than
  24 hours after the run began, and under the types the run began with.
  So a plan reaches ``FETCH`` only in a call that begins less than 24 hours
  after the run's start, with the same types.
- A run from ``FETCH`` on is always taken up, never ended by this rule: a
  plan that is being carried out is finished, not made again.
- A refused call asks nothing, reads no key, and begins, takes up or ends
  no run.

The rule is repeated in two places, which must change with it:
``sync/status.py::_next_for_unfinished`` tells by the same rule what the
next run will do, and :func:`what_next` gives the rule in the words that
the reports print (``sync/report.py``).

The tests that pin it: in ``tests/sync/test_run.py``,
``test_an_unfinished_run_is_taken_up_within_a_day_and_abandoned_after`` and
``test_a_run_unfinished_under_other_types_is_ended_and_a_new_one_begun``; in
``tests/sync/test_run_whole.py``,
``test_a_run_at_fetch_is_taken_up_whatever_its_age``,
``test_a_run_at_its_plan_24_hours_old_is_ended_and_a_new_one_lists_again``
and the tests whose names begin ``test_the_flag_``; in
``tests/sync/test_status.py``, ``test_status_says_what_the_next_run_does``,
which checks that ``gex sync status`` and the run agree. Before you change
this file, read section 3 of ``docs/how-the-sync-works.md`` (the rule and
why) and ``docs/tasks/recover-a-stopped-sync.md`` (what a person is told
to do in each case), and after it run ``tests/sync`` whole (it takes over ten
minutes).
"""

import geotech_extract
from geotech_extract import times
from geotech_extract.sync import common, model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.model import Run
from geotech_extract.sync.store import Store

# ABANDONED_AFTER and model.TAKEN_UP_WITHIN are the same 24 hours, in seconds;
# HOURS is that time in hours, for messages. The next call writes the event
# "abandoned run" and the note "abandoned" on a run left too long; they are not
# "abandoned by hand" (--abandon, common.ABANDONED_BY_HAND).
ABANDONED_AFTER = model.TAKEN_UP_WITHIN
"""How long after it began, in seconds, a run unfinished before its plan is final
is no longer taken up."""
EVENT_ABANDONED = "abandoned run"
"""The kind of the event of a run begun after another was ended as abandoned."""
EVENT_TYPES_CHANGED = "types changed"
"""The kind of the event of a run begun after another, of other types, was ended."""
EVENT_TYPES_DIFFER = "types differ"
"""The kind of the event of a run taken up at or after ``FETCH`` under other
configured types than its own."""
ABANDON_COMMAND = f"{model.RUN_COMMAND} --abandon"
"""The command that ends a run whose plan is not yet being moved into the mirror."""
HOURS = round(ABANDONED_AFTER / 3600)
"""``ABANDONED_AFTER`` in hours, for the words said to a person."""


def deadline(run: Run) -> str:
    """Give the time until which a run that waits at its plan is taken up.

    Until that time, ``--allow-large-plan`` can be given for the run, too.

    Parameters
    ----------
    run : Run
        The run.

    Returns
    -------
    str
        Its start and :data:`ABANDONED_AFTER`, in UTC.
    """
    return times.utc_text(times.utc_seconds(run.started_at) + ABANDONED_AFTER)


def what_next(phase: str) -> str:
    """Say what the next call does with a run left unfinished at a phase, by this rule.

    The reports print these words (``sync/report.py``). They give the rule of
    the module's docstring: keep them in step with it.

    Parameters
    ----------
    phase : str
        The phase.

    Returns
    -------
    str
        The words, for a report.
    """
    words = f"The next {model.RUN_COMMAND} takes it up there"
    if phase in model.CARRYING_OUT_PHASES:
        words += ", whatever its age"
    else:
        words += (
            f" if it began less than {HOURS} hours before and the"
            " configured types are its own; else it ends it, and begins a new"
            " run"
        )
    if phase not in model.APPLYING_PHASES:
        words += f" ({ABANDON_COMMAND} ends it instead)"
    return f"{words}."


def _late(run: Run, now: float) -> bool:
    """Tell whether a run began :data:`ABANDONED_AFTER` or more before now.

    Parameters
    ----------
    run : Run
        The run.
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    bool
        True if it did.
    """
    return now - times.utc_seconds(run.started_at) >= ABANDONED_AFTER


def refuse(
    unfinished: Run | None,
    *,
    plan_only: bool,
    allow_large_plan: bool,
    now: float,
    types: tuple[str, ...],
    command: str,
) -> None:
    """Refuse ``--plan-only`` or ``--allow-large-plan`` where it does not fit the run.

    It is called before anything is asked; the module's docstring gives the
    rule.

    Parameters
    ----------
    unfinished : Run or None
        The run of kind ``run`` not ended, if any.
    plan_only : bool
        Whether ``--plan-only`` was given.
    allow_large_plan : bool
        Whether ``--allow-large-plan`` was given.
    now : float
        The time, in seconds since the epoch.
    types : tuple[str, ...]
        The configured types of record, sorted, each once.
    command : str
        The command without the flag (``gex sync run <workspace>``), for the
        words of a refusal.

    Raises
    ------
    SyncStop
        If ``--plan-only`` is given for a run at ``FETCH`` or later, or
        ``--allow-large-plan`` without ``--plan-only`` and no run waits at
        ``PLAN`` that this call would take up. The run is left as it is.
    """
    final = unfinished is not None and unfinished.phase in model.CARRYING_OUT_PHASES
    # final is already False when unfinished is None. The test of None is
    # repeated so that the type checker knows that unfinished is a Run below.
    if plan_only and unfinished is not None and final:
        way = f"{model.RUN_COMMAND} without --plan-only takes it up"
        if unfinished.phase not in model.APPLYING_PHASES:
            way += f", or {ABANDON_COMMAND} ends it"
        raise SyncStop(
            f"run {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}: its plan is final and is being carried out, so"
            f" --plan-only makes none; {way}. Nothing was asked, and the run is"
            " left as it is"
        )
    # Below, only the flag without --plan-only, for a run whose plan is not
    # final, is checked. In every other case there is nothing to refuse: with
    # --plan-only, or for a run whose plan is final, the flag changes nothing.
    if plan_only or not allow_large_plan or final:
        return
    found = None
    if unfinished is None:
        found = f"no run of {model.RUN_COMMAND} waits at its plan"
    elif unfinished.phase != model.PLAN:
        found = (
            f"run {unfinished.name} is at phase {unfinished.phase}: it has written no"
            " plan yet"
        )
    elif _late(unfinished, now):
        found = (
            f"run {unfinished.name} waits at its plan, but began at"
            f" {unfinished.started_at}, {HOURS} hours ago or more: the next"
            f" {model.RUN_COMMAND} ends it and lists again"
        )
    elif unfinished.types != types:
        found = (
            f"run {unfinished.name} waits at its plan, but kept the files of the"
            f" types {common.named_types(unfinished.types)}; the configured types are"
            f" now {common.named_types(types)}: the next {model.RUN_COMMAND} ends it"
            " and lists again"
        )
    if found is not None:
        raise SyncStop(refusal(found, command))


def refusal(found: str, command: str) -> str:
    """Say why ``--allow-large-plan`` is refused, and what to do.

    Parameters
    ----------
    found : str
        What was found in its place: no run waiting, or the run and why it is
        not one the flag is taken for.
    command : str
        The command without the flag (``gex sync run <workspace>``).

    Returns
    -------
    str
        The words of the refusal.
    """
    return (
        "--allow-large-plan carries out the plan an earlier gex sync run wrote and"
        f" stopped at for its safeguards, within {HOURS} hours of that run's start;"
        f" {found}. Run {command} without it: it lists the source (or takes the run"
        " up), writes the plan and stops at its safeguards; read the plan, then"
        f" give the flag, until {HOURS} hours after the run began. Nothing was asked,"
        " and no run was changed"
    )


def current_run(
    store: Store, now: float, types: tuple[str, ...], unfinished: Run | None
) -> tuple[Run, str | None]:
    """Take up the unfinished run, or end it and begin a new one; with none, begin one.

    The three cases are those of the module's docstring.

    Parameters
    ----------
    store : Store
        The sync's store.
    now : float
        The time, in seconds since the epoch.
    types : tuple[str, ...]
        The configured types of record, sorted, each once.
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
    at = times.utc_text(now)
    # No run is unfinished: begin one.
    if unfinished is None:
        return common.begin_run(store, model.KIND_RUN, at, types), None
    late = _late(unfinished, now)
    # Case 3 or case 1 of the module's docstring: take the run up.
    if unfinished.phase in model.CARRYING_OUT_PHASES or (
        not late and unfinished.types == types
    ):
        store.add_event(
            unfinished.run_id,
            common.EVENT_TAKEN_UP,
            f"at phase {unfinished.phase}",
            now=at,
        )
        if unfinished.types == types:
            return unfinished, None
        words = (
            f"it keeps the files of the types {common.named_types(unfinished.types)},"
            " as when it began, since its plan is final: the configured types are"
            f" now {common.named_types(types)}, which the next run keeps"
        )
        store.add_event(unfinished.run_id, EVENT_TYPES_DIFFER, words, now=at)
        return unfinished, (
            f"run {unfinished.name}, begun at {unfinished.started_at}, is taken up"
            f" at phase {unfinished.phase}; {words}"
        )
    # Case 2: end the run, and begin a new one.
    if late:
        note, kind = "abandoned", EVENT_ABANDONED
        words = "was ended as abandoned"
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, was not"
            f" taken up after {HOURS} hours: ended as abandoned"
        )
    else:
        note, kind = "the configured types changed", EVENT_TYPES_CHANGED
        words = (
            f"kept the files of the types {common.named_types(unfinished.types)},"
            " and was ended: the configured types are now"
            f" {common.named_types(types)}"
        )
        warning = (
            f"run {unfinished.name}, begun at {unfinished.started_at}, kept the"
            f" files of the types {common.named_types(unfinished.types)}; the"
            f" configured types are now {common.named_types(types)}: it is ended,"
            " and a new run begun"
        )
    store.end_run(unfinished.run_id, model.STOPPED, at, note=note)
    # store.begin_run, not common.begin_run: common.begin_run would add the
    # event "new listing" about the run just ended. This new run gets its own
    # event below instead, which names the run ended and says why.
    current = store.begin_run(
        model.KIND_RUN, geotech_extract.__version__, at, types=types
    )
    store.add_event(
        current.run_id,
        kind,
        f"run {unfinished.name}, begun at {unfinished.started_at} and left"
        f" unfinished at phase {unfinished.phase}, {words}",
        now=at,
    )
    return current, warning
