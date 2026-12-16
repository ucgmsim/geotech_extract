"""The table of the bot: what it does with what it sees, row by row.

Every status here is the status of the package. Where a state can be made,
it is made by real runs on the made-up NZGD of ``tests/sync/`` (the folders
of ``tests/sync/states.py``) and read by ``status.read_status``. Where it
cannot (a holder of the lock, a wait, a state the package does not have),
the test starts from a real status and changes the keys that its row is
about, so that every other key is as the package gives it.
"""

import copy
import dataclasses
from collections.abc import Callable
from typing import Any, cast

import pytest

from geotech_extract.bot import decide
from geotech_extract.bot.decide import Act, Decision
from geotech_extract.bot.memory import Memory
from geotech_extract.bot.settings import Limits
from geotech_extract.sync import status as sync_status
from geotech_extract.times import utc_seconds, utc_text
from tests.sync import states
from tests.sync.fake_api import START

HOUR = 3600.0
DAY = 24 * HOUR
GB = 1024**3
LIMITS = Limits()
PLENTY = 500 * GB
MARKER = "MARKER-free-text-of-the-status"


@pytest.fixture(scope="module")
def real(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    """The status of each state that real runs can make, read at an hour after START."""
    found = {}
    for state in states.STATES:
        folder = tmp_path_factory.mktemp(state)
        workspace, config = states.build(folder, state, now=START)
        found[state] = sync_status.read_status(workspace, config, now=START + HOUR)
    folder = tmp_path_factory.mktemp("no-run-yet")
    workspace, config = states.make_workspace(folder, states.TYPES)
    found["no_run_yet"] = sync_status.read_status(workspace, config, now=START + HOUR)
    return found


NOW = START + HOUR


def change(status: dict[str, Any], **keys: Any) -> dict[str, Any]:
    """Copy a status and set keys; ``run__phase`` sets ``run.phase``."""
    made = copy.deepcopy(status)
    for name, value in keys.items():
        *outer, last = name.split("__")
        target = made
        for part in outer:
            target = target[part]
        target[last] = value
    return made


def without(status: dict[str, Any], key: str) -> dict[str, Any]:
    """Copy a status without one key."""
    return {name: value for name, value in status.items() if name != key}


def before(status: dict[str, Any], **given: Any) -> Decision:
    """Ask ``before_a_run`` with plenty of disk and no memory."""
    arguments: dict[str, Any] = {
        "memory": Memory(),
        "limits": LIMITS,
        "now": NOW,
        "free_bytes": PLENTY,
    }
    arguments.update(given)
    return decide.before_a_run(status, **arguments)


def same(status: dict[str, Any]) -> dict[str, Any]:
    """Give the status as it is."""
    return status


def marked(status: dict[str, Any]) -> dict[str, Any]:
    """Put the marker into every key that holds free text of the status."""
    made = copy.deepcopy(status)
    made["next"] = MARKER
    made["data_folder"] = MARKER
    for key in ("run", "unfinished_verify"):
        if isinstance(made.get(key), dict):
            made[key]["stop_words"] = MARKER
    if isinstance(made.get("error"), dict):
        made["error"]["words"] = MARKER
    if made.get("held_by"):
        made["held_by"][0]["command"] = MARKER
    return made


HOLDER = {"command": "gex sync run", "pid": 4242, "since": "2025-11-24T16:30:00Z"}
READER = {"command": "gex extract", "pid": 4243, "since": "2025-11-24T16:30:00Z"}


def working(done: dict[str, Any]) -> dict[str, Any]:
    """A status as a command that holds the lock alone gives it."""
    return change(
        done,
        state="working",
        needs_a_person=False,
        working_now=True,
        held_by=[HOLDER],
        next_action="wait",
        run={key: None for key in done["run"]},
        runs_since_last_done=None,
        last_done={key: None for key in done["last_done"]},
        unfinished_verify={key: None for key in done["unfinished_verify"]},
    )


def in_state(done: dict[str, Any], state: str, action: str) -> dict[str, Any]:
    """A status of the state ``done`` with another state and next action."""
    return change(done, state=state, next_action=action)


GIVEN = {
    "done": ("done", "begin_a_new_run"),
    "planned": ("planned", "begin_a_new_run"),
    "ended_stopped": ("ended_stopped", "begin_a_new_run"),
    "next_run_takes_it_up": ("next_run_takes_it_up", "take_it_up"),
    "next_run_ends_it": ("next_run_ends_it", "end_it_and_begin_a_new_run"),
}
"""The states that need no person and no holder: each gives a run."""


def before_cases(
    real: dict[str, dict[str, Any]],
    mark: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    one_run_allowed: bool = False,
) -> dict[str, Callable[[], Decision]]:
    """Every case of the rows before a run, as a call that gives its decision.

    With ``one_run_allowed``, the memory of each case holds the mark that
    ``gex bot resume`` sets.
    """
    done = real["done"]
    cases: dict[str, Callable[[], Decision]] = {}

    def case(name: str, status: dict[str, Any], **given: Any) -> None:
        if one_run_allowed:
            kept = given.get("memory", Memory())
            given["memory"] = dataclasses.replace(kept, one_run_allowed=True)
        cases[name] = lambda: before(mark(status), **given)

    for kind in sync_status.ERROR_KINDS:
        case(f"error:{kind}", sync_status.error_status(kind, "words"))
    case("format", change(done, format=2))
    case("key_missing", {key: v for key, v in done.items() if key != "state"})
    case(
        "key_missing_in_last_done",
        change(done, last_done={"name": None}),
    )
    case("time_unreadable", change(done, last_done__ended_at="yesterday"))
    case("unknown_state", change(done, state="paused"))
    case("unknown_action", change(done, next_action="hurry"))
    case("no_run_yet", real["no_run_yet"])
    case("needs_a_person:waits", real["stopped-at-plan"])
    case("needs_a_person:done", change(done, needs_a_person=True))
    case("runs_not_done", change(done, runs_since_last_done=LIMITS.runs_not_done))
    case(
        "runs_not_done_less",
        change(done, runs_since_last_done=LIMITS.runs_not_done - 1),
    )
    ended = utc_seconds(done["last_done"]["ended_at"])
    old = LIMITS.days_without_a_done_run * DAY
    case("last_done_old", done, now=ended + old + 1)
    case("last_done_not_old", done, now=ended + old - 1)
    never = change(
        real["interrupted-in-fetch"],
        last_done={key: None for key in done["last_done"]},
        configured_not_in_last_done=None,
        in_last_done_not_configured=None,
        runs_since_last_done=1,
    )
    started = utc_seconds(never["run"]["started_at"])
    case("never_done_old", never, now=started + old + 1)
    case("never_done_not_old", never, now=started + old - 1)
    case(
        "never_done_no_start",
        change(never, run__started_at=None),
        now=started + 99 * old,
    )
    limit = LIMITS.free_gb_before_a_run * GB
    case("disk_low", done, free_bytes=limit - 1)
    case("disk_just_enough", done, free_bytes=limit)
    case("wait_unknown", change(done, nzgd_wait_unknown=True))
    later = utc_text(NOW + 2 * HOUR)
    case("wait_status", change(done, nzgd_wait_until=later))
    case("wait_memory", done, memory=Memory(wait_until=later))
    case(
        "wait_later_of_two",
        change(done, nzgd_wait_until=utc_text(NOW + HOUR)),
        memory=Memory(wait_until=later),
    )
    past = utc_text(NOW - HOUR)
    case(
        "wait_passed",
        change(done, nzgd_wait_until=past),
        memory=Memory(wait_until=past),
    )
    case("holder:working", working(done))
    case("holder:readers", change(done, readers=[READER]))
    case("holder:readers_null", change(done, readers=None))
    case("half_applied", real["interrupted-in-apply"])
    for state, (name, action) in GIVEN.items():
        base = real["interrupted-in-fetch"] if state == "next_run_takes_it_up" else done
        case(f"give:{state}", in_state(base, name, action))
    case("unknown_fall", change(real["stopped-at-plan"], needs_a_person=False))
    case("wait_and_holder", change(done, readers=None, nzgd_wait_until=later))
    case("person_and_wait", change(done, needs_a_person=True, nzgd_wait_until=later))
    case("person_and_holder", change(done, needs_a_person=True, readers=None))
    case("disk_and_wait", change(done, nzgd_wait_until=later), free_bytes=0)
    case(
        "unknown_and_wait", change(done, nzgd_wait_unknown=True, nzgd_wait_until=later)
    )
    case("half_and_holder", change(real["interrupted-in-apply"], readers=None))
    for name, keys in (
        ("runs", {"runs_since_last_done": LIMITS.runs_not_done}),
        ("old", {}),
    ):
        far = {"now": ended + old + 1} if name == "old" else {}
        case(f"{name}_and_wait", change(done, nzgd_wait_until=later, **keys), **far)
        case(f"{name}_and_holder", change(done, readers=None, **keys), **far)
    case("wait_key_missing", without(done, "nzgd_wait_until"))
    case("wait_number", change(done, nzgd_wait_until=12345))
    case("wait_text", change(done, nzgd_wait_until="soon"))
    case("wait_unknown_missing", without(done, "nzgd_wait_unknown"))
    case("wait_unknown_not_bool", change(done, nzgd_wait_unknown="yes"))
    case("memory_text", done, memory=Memory(wait_until="not a time"))
    case("memory_number", done, memory=Memory(wait_until=cast(Any, 12345)))
    return cases


def after(
    before_status: dict[str, Any],
    exit_status: int,
    after_status: dict[str, Any],
    **given: Any,
) -> Decision:
    """Ask ``after_a_run`` with a first run given and a first try."""
    arguments: dict[str, Any] = {
        "memory": Memory(),
        "limits": LIMITS,
        "now": NOW,
        "runs_given": 1,
        "unchanged_in_a_row": 1,
    }
    arguments.update(given)
    return decide.after_a_run(before_status, exit_status, after_status, **arguments)


def stopped_again(status: dict[str, Any]) -> dict[str, Any]:
    """The same run, stopped once more, a minute later."""
    return change(status, run__stopped_at=utc_text(NOW + 60))


def after_cases(
    real: dict[str, dict[str, Any]], mark: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Callable[[], Decision]]:
    """Every case of the rows after a run, as a call that gives its decision."""
    done = real["done"]
    fetch = real["interrupted-in-fetch"]
    apply = real["interrupted-in-apply"]
    cases: dict[str, Callable[[], Decision]] = {}

    def case(
        name: str,
        before_status: dict[str, Any],
        exit_status: int,
        after_status: dict[str, Any],
        **given: Any,
    ) -> None:
        cases[name] = lambda: after(
            mark(before_status), exit_status, mark(after_status), **given
        )

    for kind in sync_status.ERROR_KINDS:
        case(f"after:error:{kind}", fetch, 1, sync_status.error_status(kind, "words"))
    case("after:format", fetch, 0, change(done, format=2))
    case("after:key_missing", fetch, 0, {k: v for k, v in done.items() if k != "run"})
    case("after:before_key_missing", {"format": 1}, 1, fetch)
    case("after:unknown_state", fetch, 1, change(fetch, state="paused"))
    case("after:unknown_action", fetch, 1, change(fetch, next_action="hurry"))
    case("after:done", fetch, 0, done)
    case("after:half_applied_first", apply, 1, stopped_again(apply), runs_given=1)
    case("after:half_applied_again", apply, 1, stopped_again(apply), runs_given=2)
    case("after:half_applied_exit0", apply, 0, stopped_again(apply), runs_given=1)
    case("after:takes_it_up", fetch, 1, stopped_again(fetch))
    case("after:takes_it_up_exit0", fetch, 0, stopped_again(fetch))
    wait = utc_text(NOW + 2 * HOUR)
    after_fetch = stopped_again(fetch)
    case("after:wait_status", fetch, 1, change(after_fetch, nzgd_wait_until=wait))
    case("after:wait_memory", fetch, 1, after_fetch, memory=Memory(wait_until=wait))
    case("after:wait_unknown", fetch, 1, change(after_fetch, nzgd_wait_unknown=True))
    case(
        "after:wait_and_unknown",
        fetch,
        1,
        change(after_fetch, nzgd_wait_unknown=True, nzgd_wait_until=wait),
    )
    case(
        "after:runs",
        fetch,
        1,
        change(after_fetch, runs_since_last_done=LIMITS.runs_not_done),
    )
    case(
        "after:runs_and_wait",
        fetch,
        1,
        change(
            after_fetch, runs_since_last_done=LIMITS.runs_not_done, nzgd_wait_until=wait
        ),
    )
    ended = utc_seconds(done["last_done"]["ended_at"])
    old = LIMITS.days_without_a_done_run * DAY
    case("after:old", fetch, 1, after_fetch, now=ended + old + 1)
    case(
        "after:old_and_wait",
        fetch,
        1,
        change(after_fetch, nzgd_wait_until=wait),
        now=ended + old + 1,
    )
    case(
        "after:half_with_runs",
        apply,
        1,
        change(
            stopped_again(apply),
            runs_since_last_done=LIMITS.runs_not_done,
            nzgd_wait_until=wait,
        ),
    )
    case("after:half_and_holder", apply, 1, change(stopped_again(apply), readers=None))
    case("after:wait_key_missing", fetch, 1, without(after_fetch, "nzgd_wait_until"))
    case("after:wait_number", fetch, 1, change(after_fetch, nzgd_wait_until=12345))
    case("after:wait_text", fetch, 0, change(after_fetch, nzgd_wait_until="soon"))
    case(
        "after:wait_unknown_missing",
        fetch,
        1,
        without(after_fetch, "nzgd_wait_unknown"),
    )
    case(
        "after:wait_unknown_not_bool",
        fetch,
        1,
        change(after_fetch, nzgd_wait_unknown=1),
    )
    case(
        "after:memory_text",
        fetch,
        1,
        after_fetch,
        memory=Memory(wait_until="not a time"),
    )
    case(
        "after:memory_number",
        fetch,
        1,
        after_fetch,
        memory=Memory(wait_until=cast(Any, 12345)),
    )
    held = change(fetch, readers=None)
    case("after:unchanged_holder", fetch, 1, held, unchanged_in_a_row=1)
    case("after:working_first", fetch, 1, working(done))
    case("after:working_third", fetch, 1, working(done), unchanged_in_a_row=3)
    case("after:working_exit0", fetch, 0, working(done))
    case("after:done_exit1", fetch, 1, done)
    case("after:unchanged_holder_two", fetch, 1, held, unchanged_in_a_row=2)
    case("after:unchanged_holder_three", fetch, 1, held, unchanged_in_a_row=3)
    case("after:unchanged_no_holder", fetch, 1, fetch)
    case("after:unchanged_no_holder_done", done, 1, done)
    case("after:unchanged_no_holder_half", apply, 1, apply, runs_given=1)
    case("after:unchanged_holder_half", apply, 1, change(apply, readers=[READER]))
    case("after:needs_a_person", fetch, 1, real["stopped-at-plan"])
    case("after:planned_exit0", fetch, 0, in_state(done, "planned", "begin_a_new_run"))
    case("after:waits_exit0", fetch, 0, real["stopped-at-plan"])
    case(
        "after:ends_it_exit1",
        fetch,
        1,
        in_state(done, "next_run_ends_it", "end_it_and_begin_a_new_run"),
    )
    return cases


def all_cases(
    real: dict[str, dict[str, Any]], mark: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Callable[[], Decision]]:
    """Every case of every row, before and after a run."""
    return before_cases(real, mark) | after_cases(real, mark)


def test_error(real: dict[str, dict[str, Any]]) -> None:
    cases = before_cases(real, same)
    for kind in sync_status.ERROR_KINDS:
        decision = cases[f"error:{kind}"]()
        assert decision.act is Act.NEEDS_A_PERSON
        assert decision.read == "docs/the-bot.md#the-status-cannot-be-read"


def test_a_status_that_cannot_be_read_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    for name in (
        "format",
        "key_missing",
        "key_missing_in_last_done",
        "time_unreadable",
    ):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#the-status-cannot-be-read", name


@pytest.mark.parametrize("name", ["unknown_state", "unknown_action", "unknown_fall"])
def test_a_state_or_action_not_known_is_needs_a_person(
    real: dict[str, dict[str, Any]], name: str
) -> None:
    decision = before_cases(real, same)[name]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


def test_no_run_yet(real: dict[str, dict[str, Any]]) -> None:
    decision = before_cases(real, same)["no_run_yet"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-first-run-is-a-persons"


@pytest.mark.parametrize("name", ["needs_a_person:waits", "needs_a_person:done"])
def test_needs_a_person_true(real: dict[str, dict[str, Any]], name: str) -> None:
    decision = before_cases(real, same)[name]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-sync-needs-a-person"


def test_runs_since_last_done_reach_the_limit(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    decision = cases["runs_not_done"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#too-many-runs-did-not-end"
    assert cases["runs_not_done_less"]().act is Act.GIVE_A_RUN


def test_last_done_older_than_the_limit(real: dict[str, dict[str, Any]]) -> None:
    cases = before_cases(real, same)
    decision = cases["last_done_old"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#no-done-run-for-too-long"
    assert cases["last_done_not_old"]().act is Act.GIVE_A_RUN


def test_free_disk_below_the_limit(real: dict[str, dict[str, Any]]) -> None:
    cases = before_cases(real, same)
    decision = cases["disk_low"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-disk-is-nearly-full"
    assert cases["disk_just_enough"]().act is Act.GIVE_A_RUN


def test_a_wait_with_no_end(real: dict[str, dict[str, Any]]) -> None:
    decision = before_cases(real, same)["wait_unknown"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#nzgd-asked-for-a-wait-that-has-no-end"


def test_the_later_wait_after_now_is_wait_for_nzgd(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    for name in ("wait_status", "wait_memory", "wait_later_of_two"):
        decision = cases[name]()
        assert decision.act is Act.WAIT_FOR_NZGD, name
        assert decision.read is None
        assert utc_text(NOW + 2 * HOUR) in decision.why, name


@pytest.mark.parametrize(
    "name", ["holder:working", "holder:readers", "holder:readers_null"]
)
def test_a_holder_shows(real: dict[str, dict[str, Any]], name: str) -> None:
    decision = before_cases(real, same)[name]()
    assert decision.act is Act.TRY_LATER
    assert decision.read is None


def test_half_applied_is_a_run_that_finishes_the_apply(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = before_cases(real, same)["half_applied"]()
    assert decision.act is Act.GIVE_A_RUN
    assert decision.read is None


@pytest.mark.parametrize("state", sorted(GIVEN))
def test_states_that_give_a_run(real: dict[str, dict[str, Any]], state: str) -> None:
    decision = before_cases(real, same)[f"give:{state}"]()
    assert decision.act is Act.GIVE_A_RUN
    assert decision.read is None


def test_a_wait_remembered_holds_when_status_shows_it_no_longer(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = before_cases(real, same)["wait_memory"]()
    assert real["done"]["nzgd_wait_until"] is None
    assert decision.act is Act.WAIT_FOR_NZGD


def test_a_wait_that_has_passed_lets_the_run_through(
    real: dict[str, dict[str, Any]],
) -> None:
    assert before_cases(real, same)["wait_passed"]().act is Act.GIVE_A_RUN
    past = utc_text(NOW - HOUR)
    found = change(real["done"], nzgd_wait_until=past)
    assert decide.wait_to_remember(found, Memory(wait_until=past), now=NOW) is None


def test_a_wait_is_not_needs_a_person(real: dict[str, dict[str, Any]]) -> None:
    cases = before_cases(real, same)
    for name in ("wait_status", "wait_memory", "wait_later_of_two"):
        assert cases[name]().act is not Act.NEEDS_A_PERSON


def test_wait_to_remember_gives_the_later_time(
    real: dict[str, dict[str, Any]],
) -> None:
    sooner, later = utc_text(NOW + HOUR), utc_text(NOW + 2 * HOUR)
    done = real["done"]
    assert decide.wait_to_remember(done, Memory(), now=NOW) is None
    found = change(done, nzgd_wait_until=sooner)
    assert decide.wait_to_remember(found, Memory(), now=NOW) == sooner
    assert decide.wait_to_remember(found, Memory(wait_until=later), now=NOW) == later
    assert decide.wait_to_remember(done, Memory(wait_until=later), now=NOW) == later
    # The later of two times in the past or the future, whichever the source.
    far = "2026-12-31T23:59:59Z"
    near = "2026-02-01T00:00:00Z"
    found = change(done, nzgd_wait_until=near)
    assert decide.wait_to_remember(found, Memory(wait_until=far), now=0.0) == far
    assert decide.wait_to_remember(found, Memory(), now=utc_seconds(far)) is None


def test_a_person_is_needed_before_a_wait_or_a_holder_is_looked_at(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    assert cases["person_and_wait"]().act is Act.NEEDS_A_PERSON
    assert cases["person_and_holder"]().act is Act.NEEDS_A_PERSON
    assert cases["disk_and_wait"]().act is Act.NEEDS_A_PERSON
    assert cases["wait_unknown"]().act is Act.NEEDS_A_PERSON


def test_a_wait_is_looked_at_before_a_holder(real: dict[str, dict[str, Any]]) -> None:
    assert before_cases(real, same)["wait_and_holder"]().act is Act.WAIT_FOR_NZGD


def test_every_state_and_action_of_the_package_is_known() -> None:
    assert decide.KNOWN_STATES == frozenset(sync_status.STATES)
    assert decide.KNOWN_ACTIONS == frozenset(sync_status.NEXT_ACTIONS)
    assert decide.KNOWN_ERROR_KINDS == frozenset(sync_status.ERROR_KINDS)


def test_the_module_holds_the_gigabyte_of_its_rule() -> None:
    assert decide.GB == 1024**3


def test_every_decision_has_a_why_and_a_read_only_for_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    for name, ask in all_cases(real, same).items():
        decision = ask()
        assert decision.why.strip(), name
        assert decision.why.endswith("."), name
        if decision.act is Act.NEEDS_A_PERSON:
            assert decision.read in decide.READS, name
        else:
            assert decision.read is None, name


def test_no_decision_repeats_the_free_text_of_the_status(
    real: dict[str, dict[str, Any]],
) -> None:
    for name, ask in all_cases(real, marked).items():
        assert MARKER not in ask().why, name


def test_after_an_error_status(real: dict[str, dict[str, Any]]) -> None:
    cases = after_cases(real, same)
    for kind in sync_status.ERROR_KINDS:
        decision = cases[f"after:error:{kind}"]()
        assert decision.act is Act.NEEDS_A_PERSON
        assert decision.read == "docs/the-bot.md#the-status-cannot-be-read"
    for name in ("after:format", "after:key_missing", "after:before_key_missing"):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#the-status-cannot-be-read", name


@pytest.mark.parametrize("name", ["after:unknown_state", "after:unknown_action"])
def test_after_a_state_not_known(real: dict[str, dict[str, Any]], name: str) -> None:
    decision = after_cases(real, same)[name]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


def test_after_exit_0_and_done(real: dict[str, dict[str, Any]]) -> None:
    decision = after_cases(real, same)["after:done"]()
    assert decision.act is Act.GO_ON
    assert decision.read is None


def test_after_half_applied_the_first_run_gives_one_more(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in ("after:half_applied_first", "after:half_applied_exit0"):
        decision = cases[name]()
        assert decision.act is Act.GIVE_A_RUN, name
        assert decision.read is None, name


def test_after_half_applied_again_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = after_cases(real, same)["after:half_applied_again"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-apply-does-not-finish"


def test_after_next_run_takes_it_up_ends_quietly(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in ("after:takes_it_up", "after:takes_it_up_exit0"):
        decision = cases[name]()
        assert decision.act is Act.END_QUIETLY, name
        assert decision.read is None, name


def test_after_a_failed_run_that_changed_nothing_and_a_holder_shows_try_later(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in (
        "after:unchanged_holder",
        "after:working_first",
        "after:unchanged_holder_two",
        "after:unchanged_holder_half",
    ):
        decision = cases[name]()
        assert decision.act is Act.TRY_LATER, name
        assert decision.read is None, name


def test_three_refused_runs_in_a_row_with_a_holder_wake_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    assert cases["after:unchanged_holder_two"]().act is Act.TRY_LATER
    for name in ("after:unchanged_holder_three", "after:working_third"):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#the-lock-stays-held", name


def test_after_a_failed_run_that_changed_nothing_and_no_holder_shows(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in (
        "after:unchanged_no_holder",
        "after:unchanged_no_holder_done",
        "after:unchanged_no_holder_half",
    ):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#a-run-was-refused-before-it-began", (
            name
        )


def test_after_a_stop_that_waits_for_a_person(real: dict[str, dict[str, Any]]) -> None:
    cases = after_cases(real, same)
    for name in ("after:needs_a_person", "after:waits_exit0"):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#the-sync-needs-a-person", name


def test_after_exit_0_and_a_state_other_than_done(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = after_cases(real, same)["after:planned_exit0"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


def test_after_a_run_that_leaves_next_run_ends_it_is_a_person_with_its_own_page(
    real: dict[str, dict[str, Any]],
) -> None:
    """A run of the bot that is old and did not end: a person, never a quiet end."""
    cases = after_cases(real, same)
    decision = cases["after:ends_it_exit1"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == (
        "docs/the-bot.md#the-run-is-more-than-a-day-old-and-did-not-end"
    )
    assert "next_run_ends_it" in decision.why
    fetch, done = real["interrupted-in-fetch"], real["done"]
    ends = in_state(done, "next_run_ends_it", "end_it_and_begin_a_new_run")
    for code in (0, 1):
        found = after(fetch, code, ends)
        assert found.read == decision.read, code


def test_the_row_of_next_run_ends_it_comes_after_the_rows_that_ask_first(
    real: dict[str, dict[str, Any]],
) -> None:
    """A wait that holds, a count or an age that is over: those rows decide first."""
    fetch, done = real["interrupted-in-fetch"], real["done"]
    ends = in_state(done, "next_run_ends_it", "end_it_and_begin_a_new_run")
    wait = utc_text(NOW + 2 * HOUR)
    assert after(fetch, 1, change(ends, nzgd_wait_until=wait)).act is (
        Act.WAIT_FOR_NZGD
    )
    many = change(ends, runs_since_last_done=LIMITS.runs_not_done)
    assert after(fetch, 1, many).read == ("docs/the-bot.md#too-many-runs-did-not-end")
    assert after(fetch, 1, change(ends, needs_a_person=True)).read == (
        "docs/the-bot.md#the-sync-needs-a-person"
    )


def test_a_run_that_changed_nothing_is_not_taken_for_a_stop_that_ends_quietly(
    real: dict[str, dict[str, Any]],
) -> None:
    """A refused run must not hide behind the state of an earlier stop."""
    cases = after_cases(real, same)
    assert cases["after:unchanged_no_holder"]().act is Act.NEEDS_A_PERSON
    assert cases["after:unchanged_holder"]().act is Act.TRY_LATER
    assert cases["after:takes_it_up"]().act is Act.END_QUIETLY


def test_a_run_refused_for_a_lock_taken_between_status_and_run_is_try_later(
    real: dict[str, dict[str, Any]],
) -> None:
    """The status after is ``working``, with every ``run`` key null."""
    found = working(real["done"])
    assert found["run"]["name"] is None
    decision = after_cases(real, same)["after:working_first"]()
    assert decision.act is Act.TRY_LATER
    assert decision.read is None


def test_exit_0_and_the_state_working_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = after_cases(real, same)["after:working_exit0"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


def test_go_on_needs_exit_status_0(real: dict[str, dict[str, Any]]) -> None:
    """GO_ON leads to a build: exit 1 with a changed run in state done is a person."""
    cases = after_cases(real, same)
    assert cases["after:done"]().act is Act.GO_ON
    decision = cases["after:done_exit1"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


STATUS_UNREADABLE = "docs/the-bot.md#the-status-cannot-be-read"


@pytest.mark.parametrize("prefix", ["", "after:"])
@pytest.mark.parametrize(
    "name",
    [
        "wait_key_missing",
        "wait_number",
        "wait_unknown_missing",
        "wait_unknown_not_bool",
    ],
)
def test_a_wait_key_that_is_missing_or_wrong_is_needs_a_person(
    real: dict[str, dict[str, Any]], prefix: str, name: str
) -> None:
    decision = all_cases(real, same)[prefix + name]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == STATUS_UNREADABLE


def test_a_wait_text_that_is_not_a_time_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = all_cases(real, same)
    for name in ("wait_text", "after:wait_text"):
        assert cases[name]().read == STATUS_UNREADABLE, name


@pytest.mark.parametrize("prefix", ["", "after:"])
@pytest.mark.parametrize("name", ["memory_text", "memory_number"])
def test_a_wait_of_the_memory_that_cannot_be_read_is_needs_a_person(
    real: dict[str, dict[str, Any]], prefix: str, name: str
) -> None:
    decision = all_cases(real, same)[prefix + name]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bots-memory-cannot-be-read"


def test_wait_to_remember_gives_back_the_memory_where_it_cannot_read_a_time(
    real: dict[str, dict[str, Any]],
) -> None:
    done = real["done"]
    assert decide.wait_to_remember(done, Memory(wait_until="bad"), now=NOW) == "bad"
    found = change(done, nzgd_wait_until=12345)
    assert decide.wait_to_remember(found, Memory(), now=NOW) is None
    later = utc_text(NOW + HOUR)
    assert decide.wait_to_remember(found, Memory(wait_until=later), now=NOW) == later
    assert decide.wait_to_remember({}, Memory(), now=NOW) is None


def test_the_age_of_a_sync_that_never_ended_as_done_is_that_of_its_run(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    decision = cases["never_done_old"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#no-done-run-for-too-long"
    assert cases["never_done_not_old"]().act is Act.GIVE_A_RUN
    assert cases["never_done_no_start"]().act is Act.GIVE_A_RUN


def test_a_person_wins_over_a_wait_or_a_holder(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = before_cases(real, same)
    for name in (
        "unknown_and_wait",
        "runs_and_wait",
        "runs_and_holder",
        "old_and_wait",
        "old_and_holder",
    ):
        assert cases[name]().act is Act.NEEDS_A_PERSON, name


def test_a_holder_wins_over_half_applied(real: dict[str, dict[str, Any]]) -> None:
    assert before_cases(real, same)["half_and_holder"]().act is Act.TRY_LATER


def test_after_a_run_the_rules_that_wake_a_person_or_hold_for_a_wait_are_read(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    slugs = {
        "after:runs": "too-many-runs-did-not-end",
        "after:old": "no-done-run-for-too-long",
        "after:wait_unknown": "nzgd-asked-for-a-wait-that-has-no-end",
        "after:wait_and_unknown": "nzgd-asked-for-a-wait-that-has-no-end",
        "after:runs_and_wait": "too-many-runs-did-not-end",
        "after:old_and_wait": "no-done-run-for-too-long",
    }
    for name, slug in slugs.items():
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == f"docs/the-bot.md#{slug}", name
    for name in ("after:wait_status", "after:wait_memory"):
        decision = cases[name]()
        assert decision.act is Act.WAIT_FOR_NZGD, name
        assert utc_text(NOW + 2 * HOUR) in decision.why, name


def test_after_a_run_finishing_a_half_applied_run_comes_before_those_rules(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    assert cases["after:half_with_runs"]().act is Act.GIVE_A_RUN
    assert cases["after:half_and_holder"]().act is Act.GIVE_A_RUN


def test_the_words_for_an_unchanged_status_say_what_the_status_shows(
    real: dict[str, dict[str, Any]],
) -> None:
    why = after_cases(real, same)["after:unchanged_no_holder"]().why
    assert "changed nothing that the status shows" in why
    assert "refused before it began" not in why


def test_no_function_raises_for_any_dict_or_memory(
    real: dict[str, dict[str, Any]],
) -> None:
    done = real["done"]
    wrong = {key: 12345 for key in done}
    nested = {
        key: ({k: 12345 for k in value} if isinstance(value, dict) else 12345)
        for key, value in done.items()
    }
    nested["format"] = 1
    odd = [{}, wrong, nested, {"format": 1}, change(done, run=None, last_done=[])]
    memories = [
        Memory(),
        Memory(wait_until="not a time"),
        Memory(wait_until=cast(Any, 12345)),
    ]
    for status in odd:
        for memory in memories:
            found = decide.before_a_run(
                status, memory=memory, limits=LIMITS, now=NOW, free_bytes=PLENTY
            )
            assert isinstance(found, Decision)
            for other in odd:
                for code in (0, 1):
                    found = decide.after_a_run(
                        other,
                        code,
                        status,
                        memory=memory,
                        limits=LIMITS,
                        now=NOW,
                        runs_given=1,
                        unchanged_in_a_row=1,
                    )
                    assert isinstance(found, Decision)
            decide.wait_to_remember(status, memory, now=NOW)


# ---- gex bot resume lets ONE run past the rows of count and age -------------

COUNT_AND_AGE = (
    "docs/the-bot.md#too-many-runs-did-not-end",
    "docs/the-bot.md#no-done-run-for-too-long",
)


def test_with_the_mark_every_row_but_count_and_age_decides_as_without_it(
    real: dict[str, dict[str, Any]],
) -> None:
    without_mark = before_cases(real, same)
    with_mark = before_cases(real, same, one_run_allowed=True)
    assert without_mark.keys() == with_mark.keys()
    for name, ask in without_mark.items():
        plain = ask()
        if plain.read in COUNT_AND_AGE:
            continue
        assert with_mark[name]() == plain, name


def test_with_the_mark_the_rows_of_count_and_age_give_what_the_next_row_gives(
    real: dict[str, dict[str, Any]],
) -> None:
    without_mark = before_cases(real, same)
    with_mark = before_cases(real, same, one_run_allowed=True)
    stopped = [
        name for name, ask in without_mark.items() if ask().read in COUNT_AND_AGE
    ]
    assert {
        "runs_not_done",
        "last_done_old",
        "never_done_old",
        "runs_and_wait",
        "runs_and_holder",
        "old_and_wait",
        "old_and_holder",
    } <= set(stopped)
    expected = {
        "runs_not_done": Act.GIVE_A_RUN,
        "last_done_old": Act.GIVE_A_RUN,
        "never_done_old": Act.GIVE_A_RUN,
        "runs_and_wait": Act.WAIT_FOR_NZGD,
        # The case sets its own clock far on, so its wait has passed.
        "old_and_wait": Act.GIVE_A_RUN,
        "runs_and_holder": Act.TRY_LATER,
        "old_and_holder": Act.TRY_LATER,
    }
    for name in stopped:
        assert with_mark[name]().act is expected[name], name


def test_with_the_mark_the_disk_the_wait_and_the_person_still_hold(
    real: dict[str, dict[str, Any]],
) -> None:
    done = real["done"]
    allowed = Memory(one_run_allowed=True)
    many = change(done, runs_since_last_done=LIMITS.runs_not_done)
    low = before(many, memory=allowed, free_bytes=0)
    assert low.read == "docs/the-bot.md#the-disk-is-nearly-full"
    unknown = before(change(many, nzgd_wait_unknown=True), memory=allowed)
    assert unknown.read == "docs/the-bot.md#nzgd-asked-for-a-wait-that-has-no-end"
    person = before(change(many, needs_a_person=True), memory=allowed)
    assert person.read == "docs/the-bot.md#the-sync-needs-a-person"
    remembered = Memory(one_run_allowed=True, wait_until=utc_text(NOW + HOUR))
    assert before(many, memory=remembered).act is Act.WAIT_FOR_NZGD


def test_the_rows_after_a_run_do_not_read_the_mark(
    real: dict[str, dict[str, Any]],
) -> None:
    """A run that was let through and did not end meets the rows after a run."""
    fetch = real["interrupted-in-fetch"]
    many = change(stopped_again(fetch), runs_since_last_done=LIMITS.runs_not_done)
    allowed = Memory(one_run_allowed=True)
    assert after(fetch, 1, many, memory=allowed) == after(fetch, 1, many)
    assert after(fetch, 1, many, memory=allowed).read == (
        "docs/the-bot.md#too-many-runs-did-not-end"
    )
