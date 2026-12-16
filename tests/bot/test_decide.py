"""The table of the bot: what it does with what it sees, row by row.

Every status here is the status of the package. Where a state can be made,
it is made by real runs on the made-up NZGD of ``tests/sync/`` (the folders
of ``tests/sync/states.py``) and read by ``status.read_status``. Where it
cannot (a holder of the lock, a wait, a state the package does not have),
the test starts from a real status and changes the keys that its row is
about, so that every other key is as the package gives it.
"""

import copy
from collections.abc import Callable
from typing import Any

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


def before(status: dict[str, Any], **given: Any) -> Decision:
    """Ask ``before_a_run`` with plenty of disk, no memory and no run given."""
    arguments: dict[str, Any] = {
        "memory": Memory(),
        "limits": LIMITS,
        "now": NOW,
        "free_bytes": PLENTY,
        "runs_given": 0,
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
    real: dict[str, dict[str, Any]], mark: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Callable[[], Decision]]:
    """Every case of the rows before a run, as a call that gives its decision."""
    done = real["done"]
    cases: dict[str, Callable[[], Decision]] = {}

    def case(name: str, status: dict[str, Any], **given: Any) -> None:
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
    case("last_done_never", real["interrupted-in-fetch"])
    cases["last_done_never"] = lambda: before(
        mark(change(real["interrupted-in-fetch"], last_done__ended_at=None))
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
    case(
        "after:takes_it_up_wait",
        fetch,
        1,
        change(stopped_again(fetch), nzgd_wait_until=wait),
    )
    cases["after:takes_it_up_wait_memory"] = lambda: after(
        mark(fetch), 1, mark(stopped_again(fetch)), memory=Memory(wait_until=wait)
    )
    held = change(fetch, readers=None)
    case("after:unchanged_holder", fetch, 1, held, unchanged_in_a_row=1)
    case("after:unchanged_working", fetch, 1, change(working(done), run=fetch["run"]))
    case("after:unchanged_holder_last_try", fetch, 1, held, unchanged_in_a_row=6)
    case("after:unchanged_holder_before_last", fetch, 1, held, unchanged_in_a_row=5)
    case("after:unchanged_holder_three", fetch, 1, held, unchanged_in_a_row=3)
    cases["after:unchanged_holder_three_limit"] = lambda: after(
        mark(fetch),
        1,
        mark(held),
        limits=Limits(tries_for_a_holder=3),
        unchanged_in_a_row=3,
    )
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


def test_a_sync_that_never_ended_as_done_does_not_fire_the_age_row(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = before_cases(real, same)["last_done_never"]()
    assert decision.act is Act.GIVE_A_RUN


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


def test_after_a_wait_that_nzgd_asked_for_ends_quietly_and_names_it(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in ("after:takes_it_up_wait", "after:takes_it_up_wait_memory"):
        decision = cases[name]()
        assert decision.act is Act.END_QUIETLY, name
        assert utc_text(NOW + 2 * HOUR) in decision.why, name


def test_after_a_failed_run_that_changed_nothing_and_a_holder_shows_try_later(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in (
        "after:unchanged_holder",
        "after:unchanged_working",
        "after:unchanged_holder_before_last",
        "after:unchanged_holder_half",
    ):
        decision = cases[name]()
        assert decision.act is Act.TRY_LATER, name
        assert decision.read is None, name


def test_the_try_for_a_holder_that_reaches_the_limit_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    cases = after_cases(real, same)
    for name in (
        "after:unchanged_holder_last_try",
        "after:unchanged_holder_three_limit",
    ):
        decision = cases[name]()
        assert decision.act is Act.NEEDS_A_PERSON, name
        assert decision.read == "docs/the-bot.md#the-lock-stays-held", name
    # With the default limit of 6, the third try is not yet the last.
    assert cases["after:unchanged_holder_three"]().act is Act.TRY_LATER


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


def test_after_a_state_that_no_row_has_is_needs_a_person(
    real: dict[str, dict[str, Any]],
) -> None:
    decision = after_cases(real, same)["after:ends_it_exit1"]()
    assert decision.act is Act.NEEDS_A_PERSON
    assert decision.read == "docs/the-bot.md#the-bot-does-not-know-what-it-sees"


def test_a_run_that_changed_nothing_is_not_taken_for_a_stop_that_ends_quietly(
    real: dict[str, dict[str, Any]],
) -> None:
    """A refused run must not hide behind the state of an earlier stop."""
    cases = after_cases(real, same)
    assert cases["after:unchanged_no_holder"]().act is Act.NEEDS_A_PERSON
    assert cases["after:unchanged_holder"]().act is Act.TRY_LATER
    assert cases["after:takes_it_up"]().act is Act.END_QUIETLY
