"""What the bot does with the status of the sync: one table, in pure functions.

The bot reads ``gex sync status --json``, gives ``gex sync run``, reads the
status again, and decides what to do next. This module is that decision. Its
functions take the status (a dict) and a few numbers, and give a
:class:`Decision`. They start no command, read no file and no clock: the
caller gives the time (``now``) and the free disk (``free_bytes``). They
raise nothing, for any dict and any :class:`Memory`. So every row of the
table below is one test, in ``tests/bot/test_decide.py``.

The rule that holds the whole table: where no row fits what the bot sees,
the answer is ``NEEDS_A_PERSON``. The bot never guesses.

The rows before a run (:func:`before_a_run`), in the order in which they
are tried. The first row that fits decides::

     1. "error" in the status, or its format is not 1   NEEDS_A_PERSON
     2. a key that a row reads is missing or not a
        value (the two wait keys among them)            NEEDS_A_PERSON
     3. memory.wait_until is not a time                 NEEDS_A_PERSON
     4. state or next_action is not a known one        NEEDS_A_PERSON
     5. state is no_run_yet                             NEEDS_A_PERSON
     6. needs_a_person is true                          NEEDS_A_PERSON
     7. runs_since_last_done >= limits.runs_not_done    NEEDS_A_PERSON
        (passed over while memory.one_run_allowed)
     8. the last run that ended as done (else, if none
        did, the run that has not ended) began or ended
        more than limits.days_without_a_done_run days
        ago                                             NEEDS_A_PERSON
        (passed over while memory.one_run_allowed)
     9. free_bytes < limits.free_gb_before_a_run GB     NEEDS_A_PERSON
    10. nzgd_wait_unknown is true                       NEEDS_A_PERSON
    11. the later of nzgd_wait_until and
        memory.wait_until is after now                  WAIT_FOR_NZGD
    12. working_now, or readers not empty, or readers
        null                                            TRY_LATER
    13. state is half_applied (needs_a_person is false) GIVE_A_RUN
    14. state is done, planned, ended_stopped,
        next_run_takes_it_up or next_run_ends_it        GIVE_A_RUN
    15. anything else                                   NEEDS_A_PERSON

The rows after a run (:func:`after_a_run`), tried in this order too.
``before`` is the status before the run, ``after`` the status after it. Every
row reads ``after``, but the two that name ``before``::

     A1. after is an error, or its format is not 1      NEEDS_A_PERSON
     A2. a key of after that a row reads is missing or
         not a value (the two wait keys among them)     NEEDS_A_PERSON
     A3. memory.wait_until is not a time                NEEDS_A_PERSON
     A4. state or next_action of after is not known     NEEDS_A_PERSON
     A5. exit status is not 0, and the state is working
         or run.name, run.phase and run.stopped_at are
         as in before, and no holder shows              NEEDS_A_PERSON
     A6. the same, a holder shows, and unchanged_in_a_row
         has reached REFUSED_RUNS_IN_A_ROW              NEEDS_A_PERSON
     A7. the same, a holder shows, and unchanged_in_a_row
         is below REFUSED_RUNS_IN_A_ROW                 TRY_LATER
     A8. needs_a_person is true                         NEEDS_A_PERSON
     A9. exit status 0 and state done                   GO_ON
    A10. state half_applied, runs_given is 1            GIVE_A_RUN
    A11. state half_applied, runs_given is not 1        NEEDS_A_PERSON
    A12. runs_since_last_done >= limits.runs_not_done   NEEDS_A_PERSON
    A13. the age of the last done run, as row 8         NEEDS_A_PERSON
    A14. nzgd_wait_unknown is true                      NEEDS_A_PERSON
    A15. the later of nzgd_wait_until and
         memory.wait_until is after now                 WAIT_FOR_NZGD
    A16. state next_run_takes_it_up                     END_QUIETLY
    A17. state next_run_ends_it                         NEEDS_A_PERSON
    A18. anything else (exit status 0 and a state
         other than done, among them)                   NEEDS_A_PERSON

Rows A5 to A7 come before the others on purpose. A run that exits with a
status other than 0 and changes nothing that the status shows was stopped
before it did anything (the lock was held, no key was set). Its status may
still read ``next_run_takes_it_up`` or ``half_applied`` from an earlier stop.
If the others came first, the bot would end quietly, or give a run again,
where it must wait or ask for a person. The state ``working`` after such a
run means that another command took the lock between the bot's status and
its run: the package then gives every ``run`` key as null, so ``before`` is
not compared. A run that exited with status 0 and left the state ``working``
fits no row: a person.

Rows 7 and 8 are the only rows that ``memory.one_run_allowed`` changes.
``gex bot resume`` sets it, because a person looks seldom and nearly every stop
is then older than the limit of days: the next run is let past these two rows,
once. The firing sets it False right before it gives that run. Every other
row holds as before, the wait rows and the disk above all, and the rows after
a run do not read it: a run that was let through and did not end meets them.

Row A17: a run of the bot that leaves the state ``next_run_ends_it`` was
unfinished and old when the status was read again (it began 24 hours ago or
more, before its fetch), or it kept other types than those configured now.
The sync says that no person is needed, but the bot's own run should not have
left it, so a person is asked.

Row A10 is in front of A12 to A15 on purpose: finishing a half applied run
asks NZGD nothing, and it frees the readers of the mirror.

A holder shows when ``working_now`` is true, or ``readers`` is a list that
is not empty, or ``readers`` is null (a reader that may be there).

Every ``NEEDS_A_PERSON`` has a ``read``: the page and heading that a person
reads first. The headings are listed in :data:`READS`. A ``why`` holds names
of states and actions, counts, times and an exit status, never free text of
the status (a stop's words, a path): that text can name a file.

When you would change it: a new state or next action of the sync is a new
member of ``KNOWN_STATES`` or ``KNOWN_ACTIONS`` and a new row here; the test
``test_every_state_and_action_of_the_package_is_known`` fails until both
are done. A new reason to ask for a person is a new entry in :data:`READS`
and a new heading in ``docs/the-bot.md``.
"""

import enum
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from geotech_extract.bot.memory import Memory
from geotech_extract.bot.settings import Limits
from geotech_extract.times import utc_seconds, utc_text

REFUSED_RUNS_IN_A_ROW = 3
"""Refused runs in a row, with a holder shown, that wake a person."""
# The README's rule: "or the same happens three times in a row, it wakes a person".

GB = 1024**3
"""The number of bytes of a gigabyte, for the limit of free disk."""

DAY = 86400
"""The number of seconds of a day."""

KNOWN_STATES = frozenset(
    {
        "no_run_yet",
        "working",
        "done",
        "planned",
        "ended_stopped",
        "waits_for_a_person",
        "next_run_takes_it_up",
        "next_run_ends_it",
        "half_applied",
    }
)
"""The values of ``state`` that the table has a row for."""

KNOWN_ACTIONS = frozenset(
    {
        "begin_a_new_run",
        "take_it_up",
        "end_it_and_begin_a_new_run",
        "finish_it",
        "wait",
        "none",
    }
)
"""The values of ``next_action`` that the table has a row for."""

KNOWN_ERROR_KINDS = frozenset(
    {
        "older_schema",
        "newer_schema",
        "not_a_sync_store",
        "left_by_a_command_cut_off",
        "other",
    }
)
"""The values of ``error.kind`` that the table has a row for."""

_PAGE = "docs/the-bot.md#"

READS = tuple(
    _PAGE + slug
    for slug in (
        "the-sync-needs-a-person",
        "the-status-cannot-be-read",
        "the-bots-memory-cannot-be-read",
        "the-first-run-is-a-persons",
        "too-many-runs-did-not-end",
        "no-done-run-for-too-long",
        "the-disk-is-nearly-full",
        "nzgd-asked-for-a-wait-that-has-no-end",
        "a-run-was-refused-before-it-began",
        "another-command-holds-the-lock-each-week",  # the firing gives it, not this module
        "the-lock-stays-held",
        "the-apply-does-not-finish",
        "the-bot-does-not-know-what-it-sees",
        "the-run-is-more-than-a-day-old-and-did-not-end",
    )
)
"""Every ``read`` that a decision can give: the page and a heading of it."""


class Act(enum.StrEnum):
    """What the bot does next."""

    GIVE_A_RUN = "give_a_run"
    TRY_LATER = "try_later"
    END_QUIETLY = "end_quietly"
    WAIT_FOR_NZGD = "wait_for_nzgd"
    GO_ON = "go_on"
    NEEDS_A_PERSON = "needs_a_person"


@dataclass(frozen=True)
class Decision:
    """What to do, and why.

    Attributes
    ----------
    act : Act
        What the bot does next.
    why : str
        One sentence. It holds names of states and actions, counts, times and
        names of runs, and never free text of the status.
    read : str or None
        The page and heading to read. It is set for ``NEEDS_A_PERSON`` only.
    """

    act: Act
    why: str
    read: str | None = None


class _UnreadableError(Exception):
    """A key that a row reads is missing, or holds what it should not."""


def _needs(slug: str, why: str) -> Decision:
    """Make the decision that a person is needed.

    Parameters
    ----------
    slug : str
        The heading of ``docs/the-bot.md`` to read.
    why : str
        One sentence.

    Returns
    -------
    Decision
        ``NEEDS_A_PERSON``, to read ``docs/the-bot.md#<slug>``.
    """
    return Decision(Act.NEEDS_A_PERSON, why, _PAGE + slug)


def _cannot_be_read(status: Mapping[str, Any]) -> bool:
    """Say whether the status is an error or of a format that is not read.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    bool
        True if ``format`` is not the number 1 or the key ``error`` is there.
    """
    found = status.get("format")
    return isinstance(found, bool) or found != 1 or "error" in status


def _key(where: Any, name: str) -> Any:
    """Give a key of a mapping.

    Parameters
    ----------
    where : Any
        The status, or an object in it.
    name : str
        The key.

    Returns
    -------
    Any
        Its value.

    Raises
    ------
    _UnreadableError
        If ``where`` is not a mapping, or has no such key.
    """
    if not isinstance(where, Mapping) or name not in where:
        raise _UnreadableError(name)
    return where[name]


def _flag(value: Any) -> bool:
    """Check that a value is a bool.

    Parameters
    ----------
    value : Any
        The value.

    Returns
    -------
    bool
        The value.

    Raises
    ------
    _UnreadableError
        If it is not a bool.
    """
    if not isinstance(value, bool):
        raise _UnreadableError("a flag")
    return value


def _time(value: Any) -> float | None:
    """Read a time, in seconds.

    Parameters
    ----------
    value : Any
        UTC text, or None.

    Returns
    -------
    float or None
        The seconds; None if the value is None.

    Raises
    ------
    _UnreadableError
        If the value is not UTC text.
    """
    if value is None:
        return None
    try:
        return utc_seconds(value)
    except (TypeError, ValueError, OverflowError, OSError) as error:
        raise _UnreadableError("a time") from error


@dataclass(frozen=True)
class _Seen:
    """The keys that the rows read, checked.

    Attributes
    ----------
    state : Any
        The state, as the status gives it.
    next_action : Any
        The next action, as the status gives it.
    needs_a_person : bool
        The key of that name.
    working_now : bool
        The key of that name.
    readers : list or None
        The key of that name.
    runs_since_last_done : int or None
        The key of that name.
    last_done_ended_at : float or None
        When the last run that ended as done ended, in seconds.
    run_started_at : float or None
        When the run that has not ended began, in seconds.
    wait_unknown : bool
        The key ``nzgd_wait_unknown``.
    wait_until : float or None
        The key ``nzgd_wait_until``, in seconds.
    run_as : tuple
        ``run.name``, ``run.phase`` and ``run.stopped_at``.
    """

    state: Any
    next_action: Any
    needs_a_person: bool
    working_now: bool
    readers: list[Any] | None
    runs_since_last_done: int | None
    last_done_ended_at: float | None
    run_started_at: float | None
    wait_unknown: bool
    wait_until: float | None
    run_as: tuple[Any, Any, Any]

    @property
    def holder_shows(self) -> bool:
        """Say whether a holder of the lock shows.

        Returns
        -------
        bool
            True if a command holds the lock alone, or a reader is listed,
            or the readers are not known.
        """
        return self.working_now or self.readers is None or len(self.readers) > 0


def _run_as(status: Mapping[str, Any]) -> tuple[Any, Any, Any]:
    """Read ``run.name``, ``run.phase`` and ``run.stopped_at``.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.

    Returns
    -------
    tuple
        The three values.

    Raises
    ------
    _UnreadableError
        If one of the keys is missing.
    """
    run = _key(status, "run")
    return (_key(run, "name"), _key(run, "phase"), _key(run, "stopped_at"))


def _look(status: Mapping[str, Any]) -> _Seen:
    """Read and check the keys that the rows read.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status; not an error.

    Returns
    -------
    _Seen
        The keys.

    Raises
    ------
    _UnreadableError
        If a key is missing or holds what it should not.
    """
    readers = _key(status, "readers")
    runs = _key(status, "runs_since_last_done")
    if readers is not None and not isinstance(readers, list):
        raise _UnreadableError("readers")
    if runs is not None and (isinstance(runs, bool) or not isinstance(runs, int)):
        raise _UnreadableError("runs_since_last_done")
    return _Seen(
        state=_key(status, "state"),
        next_action=_key(status, "next_action"),
        needs_a_person=_flag(_key(status, "needs_a_person")),
        working_now=_flag(_key(status, "working_now")),
        readers=readers,
        runs_since_last_done=runs,
        last_done_ended_at=_time(_key(_key(status, "last_done"), "ended_at")),
        run_started_at=_time(_key(_key(status, "run"), "started_at")),
        wait_unknown=_flag(_key(status, "nzgd_wait_unknown")),
        wait_until=_time(_key(status, "nzgd_wait_until")),
        run_as=_run_as(status),
    )


def _memory_end(memory: Memory) -> float | None:
    """Read the wait that the bot remembers, in seconds.

    Parameters
    ----------
    memory : Memory
        What the bot remembers.

    Returns
    -------
    float or None
        The end of the wait; None if there is none.

    Raises
    ------
    _UnreadableError
        If ``memory.wait_until`` is not UTC text.
    """
    return _time(memory.wait_until)


def _is_known(value: Any, known: frozenset[str]) -> bool:
    """Say whether a value is one of the known names.

    Parameters
    ----------
    value : Any
        What the status holds.
    known : frozenset[str]
        The known names.

    Returns
    -------
    bool
        True if the value is a text in ``known``.
    """
    return isinstance(value, str) and value in known


def _knows(seen: _Seen) -> bool:
    """Say whether the state and the next action are known ones.

    Parameters
    ----------
    seen : _Seen
        The keys.

    Returns
    -------
    bool
        True if both are known.
    """
    return _is_known(seen.state, KNOWN_STATES) and _is_known(
        seen.next_action, KNOWN_ACTIONS
    )


def _unknown(seen: _Seen, exit_status: int | None = None) -> Decision:
    """Say that the bot does not know what it sees.

    Parameters
    ----------
    seen : _Seen
        The keys. A state or an action that is not known is not named: it
        is free text.
    exit_status : int, optional
        The exit status of the run, named where there was a run.

    Returns
    -------
    Decision
        ``NEEDS_A_PERSON``.
    """
    unknown = "one it does not know"
    state = seen.state if _is_known(seen.state, KNOWN_STATES) else unknown
    action = seen.next_action if _is_known(seen.next_action, KNOWN_ACTIONS) else unknown
    ran = "" if exit_status is None else f"the run exited with status {exit_status}, "
    return _needs(
        "the-bot-does-not-know-what-it-sees",
        f"The bot does not know what it sees: {ran}the state is {state} and the "
        f"next action is {action}.",
    )


def _later(ends: list[float | None], now: float) -> str | None:
    """Give the latest of some ends of a wait, if it is after now.

    Parameters
    ----------
    ends : list[float or None]
        The ends, in seconds.
    now : float
        The time now, in seconds.

    Returns
    -------
    str or None
        The latest end in UTC text, or None if there is none after ``now``.
    """
    known = [end for end in ends if end is not None]
    if not known or max(known) <= now:
        return None
    return utc_text(max(known))


def wait_to_remember(
    status: Mapping[str, Any], memory: Memory, *, now: float
) -> str | None:
    """Give the wait that the bot keeps in mind: the later end of the two it has.

    The two are the end of a wait that the status shows (``nzgd_wait_until``)
    and the one that the bot remembers (``memory.wait_until``). The caller
    stores the result in the memory before it gives any command, so that a
    status that shows the wait no longer cannot hide it.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status; it may lack ``nzgd_wait_until``.
    memory : Memory
        What the bot remembers.
    now : float
        The time now, in seconds since the epoch.

    Returns
    -------
    str or None
        The later end, in UTC text, or None if there is none or it is not
        after ``now``. Times are compared as seconds, never as text. Where a
        time cannot be read, ``memory.wait_until`` as it is: the caller then
        stores nothing new, and the next :func:`before_a_run` asks for a
        person.
    """
    try:
        ends = [_time(status.get("nzgd_wait_until")), _memory_end(memory)]
    except _UnreadableError:
        return memory.wait_until
    return _later(ends, now)


def _count_and_age(seen: _Seen, limits: Limits, now: float) -> Decision | None:
    """Apply the rows of too many runs and of no done run for too long.

    Parameters
    ----------
    seen : _Seen
        The keys.
    limits : Limits
        The limits.
    now : float
        The time now, in seconds.

    Returns
    -------
    Decision or None
        ``NEEDS_A_PERSON`` if a row fits, else None.
    """
    if (
        seen.runs_since_last_done is not None
        and seen.runs_since_last_done >= limits.runs_not_done
    ):
        return _needs(
            "too-many-runs-did-not-end",
            f"{seen.runs_since_last_done} runs in a row did not end as done; "
            f"the limit is {limits.runs_not_done}.",
        )
    longest = limits.days_without_a_done_run * DAY
    if seen.last_done_ended_at is not None:
        if now - seen.last_done_ended_at > longest:
            return _needs(
                "no-done-run-for-too-long",
                f"The last run that ended as done ended at "
                f"{utc_text(seen.last_done_ended_at)}, more than "
                f"{limits.days_without_a_done_run} days ago.",
            )
    elif seen.run_started_at is not None and now - seen.run_started_at > longest:
        return _needs(
            "no-done-run-for-too-long",
            f"No run ever ended as done, and the run that has not ended began at "
            f"{utc_text(seen.run_started_at)}, more than "
            f"{limits.days_without_a_done_run} days ago.",
        )
    return None


def _wait_rows(seen: _Seen, memory_end: float | None, now: float) -> Decision | None:
    """Apply the rows of a wait with no end and of a wait that has not passed.

    Parameters
    ----------
    seen : _Seen
        The keys.
    memory_end : float or None
        The end of the wait that the bot remembers, in seconds.
    now : float
        The time now, in seconds.

    Returns
    -------
    Decision or None
        ``NEEDS_A_PERSON`` or ``WAIT_FOR_NZGD`` if a row fits, else None.
    """
    if seen.wait_unknown:
        return _needs(
            "nzgd-asked-for-a-wait-that-has-no-end",
            "NZGD asked for a wait whose end a clock cannot show.",
        )
    wait = _later([seen.wait_until, memory_end], now)
    if wait is not None:
        return Decision(
            Act.WAIT_FOR_NZGD,
            f"NZGD asked for a wait that ends at {wait}; the bot gives no run before.",
        )
    return None


def _read_or_person(
    status: Mapping[str, Any], memory: Memory, where: str
) -> tuple[_Seen, float | None] | Decision:
    """Do the rows that read the status and the memory: errors, keys, times.

    Parameters
    ----------
    status : Mapping[str, Any]
        The status.
    memory : Memory
        What the bot remembers.
    where : str
        ``"The status"`` or ``"The status after the run"``, for the words.

    Returns
    -------
    tuple[_Seen, float or None] or Decision
        The checked keys and the end of the remembered wait; or
        ``NEEDS_A_PERSON``.
    """
    if _cannot_be_read(status):
        return _needs(
            "the-status-cannot-be-read",
            f"{where} is an error, or is not of the format that the bot reads.",
        )
    try:
        seen = _look(status)
    except _UnreadableError:
        return _needs(
            "the-status-cannot-be-read",
            f"A key of the status ({where.lower()}) is missing or cannot be read.",
        )
    try:
        memory_end = _memory_end(memory)
    except _UnreadableError:
        return _needs(
            "the-bots-memory-cannot-be-read",
            "The wait that the bot remembers is not a time that it can read.",
        )
    return seen, memory_end


def before_a_run(
    status: Mapping[str, Any],
    *,
    memory: Memory,
    limits: Limits,
    now: float,
    free_bytes: int,
) -> Decision:
    """Decide what to do with the status read before a run.

    Parameters
    ----------
    status : Mapping[str, Any]
        The JSON of ``gex sync status``.
    memory : Memory
        What the bot remembers; its ``wait_until`` counts, and so does
        ``one_run_allowed``, which passes rows 7 and 8 over.
    limits : Limits
        The limits.
    now : float
        The time now, in seconds since the epoch.
    free_bytes : int
        The free disk, in bytes.

    Returns
    -------
    Decision
        What to do. See the table in the module's docstring. No input makes
        it raise.
    """
    # 1-3. An error, a key that is missing or wrong, a remembered time not read.
    found = _read_or_person(status, memory, "The status")
    if isinstance(found, Decision):
        return found
    seen, memory_end = found
    # 4. State or next_action is not a known one: a person.
    if not _knows(seen):
        return _unknown(seen)
    # 5. State is no_run_yet: the first run is a person's.
    if seen.state == "no_run_yet":
        return _needs(
            "the-first-run-is-a-persons",
            "No run was ever given, and the first run is a person's.",
        )
    # 6. needs_a_person is true, whatever the state: a person.
    if seen.needs_a_person:
        return _needs(
            "the-sync-needs-a-person",
            f"The sync needs a person: its state is {seen.state}.",
        )
    # 7-8. Too many runs did not end, or no done run for too long: a person.
    # While the mark of ``gex bot resume`` is set, these two rows are passed over.
    if not memory.one_run_allowed and (
        (decision := _count_and_age(seen, limits, now)) is not None
    ):
        return decision
    # 9. free_bytes < limits.free_gb_before_a_run GB: a person.
    if free_bytes < limits.free_gb_before_a_run * GB:
        return _needs(
            "the-disk-is-nearly-full",
            f"The free disk is below {limits.free_gb_before_a_run} GB.",
        )
    # 10-11. A wait with no end: a person. A wait that has not passed: wait.
    if (decision := _wait_rows(seen, memory_end, now)) is not None:
        return decision
    # 12. working_now, or readers not empty, or readers null: try later.
    if seen.holder_shows:
        return Decision(
            Act.TRY_LATER, "A command holds the lock, or may hold it: try again later."
        )
    # 13. half_applied (needs_a_person is false): a run finishes the apply.
    if seen.state == "half_applied":
        return Decision(
            Act.GIVE_A_RUN, "The last run is half applied; a run finishes it."
        )
    # 14. done, planned, ended_stopped, next_run_takes_it_up, next_run_ends_it: a run.
    if seen.state in (
        "done",
        "planned",
        "ended_stopped",
        "next_run_takes_it_up",
        "next_run_ends_it",
    ):
        return Decision(Act.GIVE_A_RUN, f"The state is {seen.state}: give a run.")
    # 15. Anything else: a person.
    return _unknown(seen)


def _refused(exit_status: int, seen: _Seen, unchanged_in_a_row: int) -> Decision:
    """Decide after a run that exited with a status other than 0 and did nothing.

    Parameters
    ----------
    exit_status : int
        The exit status of the run.
    seen : _Seen
        The status after the run.
    unchanged_in_a_row : int
        How many such runs in a row, this one included.

    Returns
    -------
    Decision
        Try later, or a person.
    """
    if not seen.holder_shows:
        # A5. The same, and no holder shows: a person.
        return _needs(
            "a-run-was-refused-before-it-began",
            f"The run exited with status {exit_status} and changed nothing that "
            "the status shows, and no holder of the lock shows.",
        )
    if unchanged_in_a_row >= REFUSED_RUNS_IN_A_ROW:
        # A6. The same, a holder shows, and the count has reached the limit: a person.
        return _needs(
            "the-lock-stays-held",
            f"The run was refused {unchanged_in_a_row} times in a row while a "
            f"holder of the lock showed; the limit is {REFUSED_RUNS_IN_A_ROW}.",
        )
    # A7. The same, a holder shows, and the count is below the limit: try later.
    return Decision(
        Act.TRY_LATER,
        f"The run exited with status {exit_status} and changed nothing that the "
        f"status shows, and a holder of the lock shows: refused "
        f"{unchanged_in_a_row} of {REFUSED_RUNS_IN_A_ROW} times.",
    )


def after_a_run(
    before: Mapping[str, Any],
    exit_status: int,
    after: Mapping[str, Any],
    *,
    memory: Memory,
    limits: Limits,
    now: float,
    runs_given: int,
    unchanged_in_a_row: int,
) -> Decision:
    """Decide what to do with the status read after a ``gex sync run``.

    ``limits.tries_for_a_holder`` is not read here: it belongs to the loop
    that waits before a run.

    Parameters
    ----------
    before : Mapping[str, Any]
        The status read before the run. Only its ``run.name``,
        ``run.phase`` and ``run.stopped_at`` are read, and only where the run
        exited with a status other than 0 and the state after is not
        ``working``.
    exit_status : int
        The exit status of the run.
    after : Mapping[str, Any]
        The status read after the run.
    memory : Memory
        What the bot remembers; its ``wait_until`` counts.
    limits : Limits
        The limits ``runs_not_done`` and ``days_without_a_done_run``.
    now : float
        The time now, in seconds since the epoch.
    runs_given : int
        How many runs this firing has given, this one included. A half
        applied run after the first is one that a person must look at.
    unchanged_in_a_row : int
        How many runs in a row, this one included, exited with a status other
        than 0 and changed nothing that the status shows.

    Returns
    -------
    Decision
        What to do. See the table in the module's docstring. No input makes
        it raise.
    """
    # A1-A3. An error, a key that is missing or wrong, a remembered time not read.
    found = _read_or_person(after, memory, "The status after the run")
    if isinstance(found, Decision):
        return found
    seen, memory_end = found
    # A4. State or next_action of after is not a known one: a person.
    if not _knows(seen):
        return _unknown(seen)
    # A5-A7. Exit status other than 0 and nothing changed (or the lock was taken).
    if exit_status != 0:
        try:
            unchanged = seen.working_now or _run_as(before) == seen.run_as
        except _UnreadableError:
            return _needs(
                "the-status-cannot-be-read",
                "A key of the status before the run is missing or cannot be read.",
            )
        if unchanged:
            return _refused(exit_status, seen, unchanged_in_a_row)
    # A8. needs_a_person is true after the run: a person.
    if seen.needs_a_person:
        return _needs(
            "the-sync-needs-a-person",
            f"The sync needs a person: its state is {seen.state}.",
        )
    # A9. Exit status 0 and state done: go on.
    if exit_status == 0 and seen.state == "done":
        return Decision(Act.GO_ON, "The run ended as done.")
    if seen.state == "half_applied":
        # A10. half_applied after the first run of this firing: one more run now.
        if runs_given == 1:
            return Decision(
                Act.GIVE_A_RUN, "The run left a half applied run; one more run now."
            )
        # A11. half_applied after any other count of runs: a person.
        return _needs(
            "the-apply-does-not-finish",
            f"The state is half_applied after {runs_given} runs.",
        )
    # A12-A13. Too many runs did not end, or no done run for too long: a person.
    if (decision := _count_and_age(seen, limits, now)) is not None:
        return decision
    # A14-A15. A wait with no end: a person. A wait that has not passed: wait.
    if (decision := _wait_rows(seen, memory_end, now)) is not None:
        return decision
    # A16. next_run_takes_it_up: end quietly; the next firing goes on.
    if seen.state == "next_run_takes_it_up":
        return Decision(
            Act.END_QUIETLY, "The run stopped where the next run takes it up."
        )
    # A17. next_run_ends_it: the bot's own run is old and did not end: a person.
    if seen.state == "next_run_ends_it":
        return _needs(
            "the-run-is-more-than-a-day-old-and-did-not-end",
            "The run did not end, and the state is next_run_ends_it: the run "
            "began 24 hours ago or more and is before its fetch, or it kept "
            "other types than those configured now.",
        )
    # A18. Anything else, exit status 0 and a state other than done among it: a person.
    return _unknown(seen, exit_status)
