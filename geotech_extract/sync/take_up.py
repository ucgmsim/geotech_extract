"""Which run a call of ``gex sync run`` goes on with, and what it refuses before.

**Taking up** (:func:`current_run`). The run of kind ``run`` that has not
ended is taken up at its phase, with an event that says so: at ``LIST``,
``COMPARE`` or ``PLAN`` if it began less than ``model.TAKEN_UP_WITHIN`` (24
hours) ago and keeps the files of the types configured now (a run records its
types when it begins), else it is ended as stopped, with the note
``abandoned`` or ``the configured types changed``, and a new run begun, with
an event that says why; at ``FETCH``, ``APPLY`` or ``CATALOG``
(``model.CARRYING_OUT_PHASES``) whatever its age, with its own types (its
plan is final), the event :data:`EVENT_TYPES_DIFFER` and a warning saying so
if the configured types are others.

**Refused before anything is asked** (:func:`refuse`): ``--plan-only`` for a
run whose plan is being carried out; and ``--allow-large-plan`` without
``--plan-only`` but by a call that takes up a run waiting at ``PLAN`` that
would be taken up (begun less than 24 hours ago, under the configured
types): the flag carries out only a plan an earlier call wrote, which a
person can have read (the ruling of task 8's review). Given when no run
waits, or one waits at ``LIST`` or ``COMPARE``, or at ``PLAN`` but too old or
of other types, it is refused with no key read, nothing asked and nothing
written, the run left as it is. Taking up a run at ``FETCH`` or later it
changes nothing: that run's plan was let through already. With
``--plan-only`` it changes nothing either.
"""

import geotech_extract
from geotech_extract import times
from geotech_extract.sync import common, model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.model import Run
from geotech_extract.sync.store import Store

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
ABANDON_COMMAND = f"{common.RUN_COMMAND} --abandon"
"""The command that ends a run whose plan is not yet being moved into the mirror."""
HOURS = round(ABANDONED_AFTER / 3600)
"""``ABANDONED_AFTER`` in hours, for the words said to a person."""


def deadline(run: Run) -> str:
    """Tell until when a run waiting at its plan is taken up, and the flag with it.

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
    """Say what the next run does with a run left unfinished at a phase, by this rule.

    Parameters
    ----------
    phase : str
        The phase.

    Returns
    -------
    str
        The words, for a report.
    """
    words = f"The next {common.RUN_COMMAND} takes it up there"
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
    """Refuse a call before anything is asked: see the module's docstring.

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
    if plan_only and unfinished is not None and final:
        way = f"{common.RUN_COMMAND} without --plan-only takes it up"
        if unfinished.phase not in model.APPLYING_PHASES:
            way += f", or {ABANDON_COMMAND} ends it"
        raise SyncStop(
            f"run {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}: its plan is final and is being carried out, so"
            f" --plan-only makes none; {way}. Nothing was asked, and the run is"
            " left as it is"
        )
    if plan_only or not allow_large_plan or final:
        return
    found = None
    if unfinished is None:
        found = f"no run of {common.RUN_COMMAND} waits at its plan"
    elif unfinished.phase != model.PLAN:
        found = (
            f"run {unfinished.name} is at phase {unfinished.phase}: it has written no"
            " plan yet"
        )
    elif _late(unfinished, now):
        found = (
            f"run {unfinished.name} waits at its plan, but began at"
            f" {unfinished.started_at}, {HOURS} hours ago or more: the next"
            f" {common.RUN_COMMAND} ends it and lists again"
        )
    elif unfinished.types != types:
        found = (
            f"run {unfinished.name} waits at its plan, but kept the files of the"
            f" types {common.named_types(unfinished.types)}; the configured types are"
            f" now {common.named_types(types)}: the next {common.RUN_COMMAND} ends it"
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
    """Take up the run not ended, or begin one.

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
    if unfinished is None:
        return common.begin_run(store, model.KIND_RUN, at, types), None
    late = _late(unfinished, now)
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
