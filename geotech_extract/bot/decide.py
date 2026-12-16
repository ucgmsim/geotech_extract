"""What the bot does with the status of the sync: one table, in pure functions.

The bot reads ``gex sync status --json``, gives ``gex sync run``, reads the
status again, and decides what to do next. This module is that decision. Its
functions take the status (a dict) and a few numbers, and give a
:class:`Decision`. They start no command, read no file and no clock: the
caller gives the time (``now``) and the free disk (``free_bytes``). So every
row of the table below is one test, in ``tests/bot/test_decide.py``.

The rule that holds the whole table: where no row fits what the bot sees,
the answer is ``NEEDS_A_PERSON``. The bot never guesses.

The rows before a run (:func:`before_a_run`), in the order in which they
are tried. The first row that fits decides::

    1. "error" in the status, or its format is not 1   NEEDS_A_PERSON
    2. a key that a row reads is missing or not a value NEEDS_A_PERSON
    3. state or next_action is not a known one          NEEDS_A_PERSON
    4. state is no_run_yet                              NEEDS_A_PERSON
    5. needs_a_person is true                           NEEDS_A_PERSON
    6. runs_since_last_done >= limits.runs_not_done     NEEDS_A_PERSON
    7. last_done.ended_at is older than
       limits.days_without_a_done_run                   NEEDS_A_PERSON
    8. free_bytes < limits.free_gb_before_a_run GB      NEEDS_A_PERSON
    9. nzgd_wait_unknown is true                        NEEDS_A_PERSON
   10. the later of nzgd_wait_until and memory.wait_until
       is after now                                     WAIT_FOR_NZGD
   11. working_now, or readers not empty, or readers
       null                                             TRY_LATER
   12. state is half_applied (needs_a_person is false)  GIVE_A_RUN
   13. state is done, planned, ended_stopped,
       next_run_takes_it_up or next_run_ends_it         GIVE_A_RUN
   14. anything else                                    NEEDS_A_PERSON

The rows after a run (:func:`after_a_run`), tried in this order too.
``before`` is the status before the run, ``after`` the status after it::

    A1. after is an error, or its format is not 1, or
        a key that a row reads is missing               NEEDS_A_PERSON
    A2. state or next_action of after is not known      NEEDS_A_PERSON
    A3. exit status is not 0, and run.name, run.phase
        and run.stopped_at are as before, and no holder
        shows                                           NEEDS_A_PERSON
    A4. the same, a holder shows, and unchanged_in_a_row
        has reached REFUSED_RUNS_IN_A_ROW               NEEDS_A_PERSON
    A5. the same, a holder shows, and unchanged_in_a_row
        is below REFUSED_RUNS_IN_A_ROW                  TRY_LATER
    A6. needs_a_person is true                          NEEDS_A_PERSON
    A7. exit status 0 and state done                    GO_ON
    A8. state half_applied, runs_given is 1             GIVE_A_RUN
    A9. state half_applied, runs_given is 2 or more     NEEDS_A_PERSON
   A10. state next_run_takes_it_up                      END_QUIETLY
   A11. exit status 0 and a state other than done       NEEDS_A_PERSON
   A12. anything else                                   NEEDS_A_PERSON

Rows A3 to A5 come before the others on purpose. A run that exits with a
status other than 0 and changes nothing was refused before it began (the
lock was held, no key was set). Its status may still read
``next_run_takes_it_up`` or ``half_applied`` from an earlier stop. If the
others came first, the bot would end quietly, or give a run again, where it
must wait or ask for a person.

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
        "the-first-run-is-a-persons",
        "too-many-runs-did-not-end",
        "no-done-run-for-too-long",
        "the-disk-is-nearly-full",
        "nzgd-asked-for-a-wait-that-has-no-end",
        "a-run-was-refused-before-it-began",
        "another-command-holds-the-lock-each-week",
        "the-lock-stays-held",
        "the-apply-does-not-finish",
        "the-bot-does-not-know-what-it-sees",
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
        True if ``format`` is not 1 or the key ``error`` is there.
    """
    return status.get("format") != 1 or "error" in status


def _key(where: Mapping[str, Any], name: str) -> Any:
    """Give a key of a mapping.

    Parameters
    ----------
    where : Mapping[str, Any]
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
    """Read a time of the status, in seconds.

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
    except (TypeError, ValueError, OverflowError) as error:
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
    wait_unknown : bool
        The key ``nzgd_wait_unknown``.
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
    wait_unknown: bool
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
    run = _key(status, "run")
    return _Seen(
        state=_key(status, "state"),
        next_action=_key(status, "next_action"),
        needs_a_person=_flag(_key(status, "needs_a_person")),
        working_now=_flag(_key(status, "working_now")),
        readers=readers,
        runs_since_last_done=runs,
        last_done_ended_at=_time(_key(_key(status, "last_done"), "ended_at")),
        wait_unknown=_flag(_key(status, "nzgd_wait_unknown")),
        run_as=(
            _key(run, "name"),
            _key(run, "phase"),
            _key(run, "stopped_at"),
        ),
    )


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


def _unknown(seen: _Seen) -> Decision:
    """Say that the bot does not know what it sees.

    Parameters
    ----------
    seen : _Seen
        The keys. A state or an action that is not known is not named: it
        is free text.

    Returns
    -------
    Decision
        ``NEEDS_A_PERSON``.
    """
    state = (
        seen.state if _is_known(seen.state, KNOWN_STATES) else "one it does not know"
    )
    action = (
        seen.next_action
        if _is_known(seen.next_action, KNOWN_ACTIONS)
        else "one it does not know"
    )
    return _needs(
        "the-bot-does-not-know-what-it-sees",
        f"The bot does not know what it sees: the state is {state} and the next "
        f"action is {action}.",
    )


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
        after ``now``. Times are compared as seconds, never as text.

    Raises
    ------
    ValueError
        If one of the times is not UTC text.
    """
    ends = [
        utc_seconds(text)
        for text in (status.get("nzgd_wait_until"), memory.wait_until)
        if text is not None
    ]
    if not ends or max(ends) <= now:
        return None
    return utc_text(max(ends))


def before_a_run(
    status: Mapping[str, Any],
    *,
    memory: Memory,
    limits: Limits,
    now: float,
    free_bytes: int,
    runs_given: int,
) -> Decision:
    """Decide what to do with the status read before a run.

    Parameters
    ----------
    status : Mapping[str, Any]
        The JSON of ``gex sync status``.
    memory : Memory
        What the bot remembers; its ``wait_until`` counts.
    limits : Limits
        The limits.
    now : float
        The time now, in seconds since the epoch.
    free_bytes : int
        The free disk, in bytes.
    runs_given : int
        How many runs this firing has given. No row before a run reads it.

    Returns
    -------
    Decision
        What to do. See the table in the module's docstring.
    """
    del runs_given
    # 1. "error" in the status, or its format is not 1: a person.
    if _cannot_be_read(status):
        return _needs(
            "the-status-cannot-be-read",
            "The status is an error, or is not of the format that the bot reads.",
        )
    # 2. A key that a row reads is missing or not a value: a person.
    try:
        seen = _look(status)
        wait = wait_to_remember(status, memory, now=now)
    except (_UnreadableError, ValueError, OverflowError):
        return _needs(
            "the-status-cannot-be-read",
            "A key of the status, or a time kept in memory, is missing or cannot be read.",
        )
    # 3. State or next_action is not a known one: a person.
    if not (
        _is_known(seen.state, KNOWN_STATES)
        and _is_known(seen.next_action, KNOWN_ACTIONS)
    ):
        return _unknown(seen)
    # 4. State is no_run_yet: the first run is a person's.
    if seen.state == "no_run_yet":
        return _needs(
            "the-first-run-is-a-persons",
            "No run was ever given, and the first run is a person's.",
        )
    # 5. needs_a_person is true, whatever the state: a person.
    if seen.needs_a_person:
        return _needs(
            "the-sync-needs-a-person",
            f"The sync needs a person: its state is {seen.state}.",
        )
    # 6. runs_since_last_done >= limits.runs_not_done: a person.
    if (
        seen.runs_since_last_done is not None
        and seen.runs_since_last_done >= limits.runs_not_done
    ):
        return _needs(
            "too-many-runs-did-not-end",
            f"{seen.runs_since_last_done} runs in a row did not end as done; "
            f"the limit is {limits.runs_not_done}.",
        )
    # 7. last_done.ended_at older than limits.days_without_a_done_run: a person.
    if (
        seen.last_done_ended_at is not None
        and now - seen.last_done_ended_at > limits.days_without_a_done_run * 86400
    ):
        return _needs(
            "no-done-run-for-too-long",
            f"The last run that ended as done ended at "
            f"{utc_text(seen.last_done_ended_at)}, more than "
            f"{limits.days_without_a_done_run} days ago.",
        )
    # 8. free_bytes < limits.free_gb_before_a_run GB: a person.
    if free_bytes < limits.free_gb_before_a_run * GB:
        return _needs(
            "the-disk-is-nearly-full",
            f"The free disk is below {limits.free_gb_before_a_run} GB.",
        )
    # 9. nzgd_wait_unknown is true: a person.
    if seen.wait_unknown:
        return _needs(
            "nzgd-asked-for-a-wait-that-has-no-end",
            "NZGD asked for a wait whose end a clock cannot show.",
        )
    # 10. The later of nzgd_wait_until and memory.wait_until is after now: wait.
    if wait is not None:
        return Decision(
            Act.WAIT_FOR_NZGD,
            f"NZGD asked for a wait that ends at {wait}; the bot gives no run before.",
        )
    # 11. working_now, or readers not empty, or readers null: try later.
    if seen.holder_shows:
        return Decision(
            Act.TRY_LATER, "A command holds the lock, or may hold it: try again later."
        )
    # 12. half_applied (needs_a_person is false): a run finishes the apply.
    if seen.state == "half_applied":
        return Decision(
            Act.GIVE_A_RUN, "The last run is half applied; a run finishes it."
        )
    # 13. done, planned, ended_stopped, next_run_takes_it_up, next_run_ends_it: a run.
    if seen.state in (
        "done",
        "planned",
        "ended_stopped",
        "next_run_takes_it_up",
        "next_run_ends_it",
    ):
        return Decision(Act.GIVE_A_RUN, f"The state is {seen.state}: give a run.")
    # 14. Anything else: a person.
    return _unknown(seen)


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

    Parameters
    ----------
    before : Mapping[str, Any]
        The status read before the run. Only its ``run.name``,
        ``run.phase`` and ``run.stopped_at`` are read, and only where the run
        exited with a status other than 0.
    exit_status : int
        The exit status of the run.
    after : Mapping[str, Any]
        The status read after the run.
    memory : Memory
        What the bot remembers; its ``wait_until`` is named where a run
        ends quietly.
    limits : Limits
        The limits. Nothing is read from them here: ``tries_for_a_holder`` belongs to the
        loop that waits before a run.
    now : float
        The time now, in seconds since the epoch.
    runs_given : int
        How many runs this firing has given, this one included.
    unchanged_in_a_row : int
        How many runs in a row, this one included, exited with a status other
        than 0 and changed nothing of the status.

    Returns
    -------
    Decision
        What to do. See the table in the module's docstring.
    """
    # A1. The status after is an error, or of a format that is not read: a person.
    if _cannot_be_read(after):
        return _needs(
            "the-status-cannot-be-read",
            "The status after the run is an error, or is not of the format "
            "that the bot reads.",
        )
    try:
        seen = _look(after)
    except _UnreadableError:
        return _needs(
            "the-status-cannot-be-read",
            "A key of the status after the run is missing or cannot be read.",
        )
    # A2. State or next_action of after is not a known one: a person.
    if not (
        _is_known(seen.state, KNOWN_STATES)
        and _is_known(seen.next_action, KNOWN_ACTIONS)
    ):
        return _unknown(seen)
    if exit_status != 0:
        try:
            unchanged = _look(before).run_as == seen.run_as
        except _UnreadableError:
            return _needs(
                "the-status-cannot-be-read",
                "A key of the status before the run is missing or cannot be read.",
            )
        if unchanged:
            return _refused(exit_status, seen, unchanged_in_a_row)
    # A6. needs_a_person is true after the run: a person.
    if seen.needs_a_person:
        return _needs(
            "the-sync-needs-a-person",
            f"The sync needs a person: its state is {seen.state}.",
        )
    # A7. Exit status 0 and state done: go on.
    if exit_status == 0 and seen.state == "done":
        return Decision(Act.GO_ON, "The run ended as done.")
    if seen.state == "half_applied":
        # A8. half_applied and the first run of this firing: one more run now.
        if runs_given == 1:
            return Decision(
                Act.GIVE_A_RUN, "The run left a half applied run; one more run now."
            )
        # A9. half_applied again, after the second run: a person.
        return _needs(
            "the-apply-does-not-finish",
            f"The state is half_applied after {runs_given} runs.",
        )
    # A10. next_run_takes_it_up: end quietly; the next firing goes on.
    if seen.state == "next_run_takes_it_up":
        wait = wait_to_remember(after, memory, now=now)
        if wait is None:
            return Decision(
                Act.END_QUIETLY, "The run stopped where the next run takes it up."
            )
        return Decision(
            Act.END_QUIETLY,
            f"The run stopped where the next run takes it up; NZGD asked for a "
            f"wait that ends at {wait}.",
        )
    # A11. Exit status 0 and a state other than done: a person.
    # A12. Anything else: a person.
    return _unknown_after(exit_status, seen)


def _refused(exit_status: int, seen: _Seen, unchanged_in_a_row: int) -> Decision:
    """Decide after a run that exited with a status other than 0 and changed nothing.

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
        # A3. The same, and no holder shows: a person.
        return _needs(
            "a-run-was-refused-before-it-began",
            f"The run exited with status {exit_status} and changed nothing, and "
            "no holder of the lock shows: it was refused before it began.",
        )
    if unchanged_in_a_row >= REFUSED_RUNS_IN_A_ROW:
        # A4. The same, a holder shows, and the count has reached the limit: a person.
        return _needs(
            "the-lock-stays-held",
            f"The run was refused {unchanged_in_a_row} times in a row while a "
            f"holder of the lock showed; the limit is {REFUSED_RUNS_IN_A_ROW}.",
        )
    # A5. The same, a holder shows, and the count is below the limit: try later.
    return Decision(
        Act.TRY_LATER,
        f"The run exited with status {exit_status} and changed nothing, and a "
        f"holder of the lock shows: refused {unchanged_in_a_row} of "
        f"{REFUSED_RUNS_IN_A_ROW} times.",
    )


def _unknown_after(exit_status: int, seen: _Seen) -> Decision:
    """Say that the bot does not know what a run left.

    Parameters
    ----------
    exit_status : int
        The exit status of the run.
    seen : _Seen
        The status after the run.

    Returns
    -------
    Decision
        ``NEEDS_A_PERSON``, naming the state, the next action and the exit
        status.
    """
    return _needs(
        "the-bot-does-not-know-what-it-sees",
        f"The bot does not know what it sees: the run exited with status "
        f"{exit_status}, the state is {seen.state} and the next action is "
        f"{seen.next_action}.",
    )
