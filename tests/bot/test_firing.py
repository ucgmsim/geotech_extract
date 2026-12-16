"""Whole firings of the bot, on the made-up site, with the made-up rclone.

Each test gives ``firing.fire`` the commands of ``tests/bot/helpers.py``:
the real sync on the made-up NZGD, the real steps of a build in this
process, and the made-up rclone as a real child. The clock is made up, and
``sleep`` moves it without waiting. A site that holds a changed mirror after
a done run is made once for the module and copied for each test.
"""

import contextlib
import dataclasses
import json
import re
import shutil
import unittest.mock
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from geotech_extract import locks
from geotech_extract.bot import decide, firing, memory, upload
from geotech_extract.bot.memory import Firing, Memory, Note, Pending, Version
from geotech_extract.bot.settings import BotSettings
from geotech_extract.sync import apply_run
from geotech_extract.sync.layout import source_layout
from geotech_extract.times import utc_text
from tests.bot import site
from tests.bot.helpers import (
    CLONE,
    DESCRIBE,
    STATUS,
    Fired,
    clean_commit,
    made_up_storage,
    settings_in,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

FILES = ("curated.db", "site_context.db", "vs30_estimates.db")
DAY = 24 * 3600.0
START = site.DAY_AFTER + 6 * 3600.0
"""The clock of a firing: six hours after the sync run that the module's site holds."""
TODAY = utc_text(START)[:10]
NAME = f"{TODAY}_gex-1.0.0"
OLD_NAME = "2025-10-01_gex-1.0.0"


@pytest.fixture(scope="module", autouse=True)
def _a_clean_commit() -> Generator[None]:
    with clean_commit():
        yield


@pytest.fixture(scope="module")
def changed(
    made_site: site.Site, tmp_path_factory: pytest.TempPathFactory
) -> site.Site:
    """A site whose NZGD gained a record and whose sync run ended as done after it."""
    copied = made_site.copy(tmp_path_factory.mktemp("changed") / "site")
    copied.change(site.DAY_AFTER)
    assert copied.run_once(site.DAY_AFTER) == 0
    return copied


@dataclass
class Bench:
    """What a test of a firing holds: the site, the settings, the commands, the storage."""

    site: site.Site
    settings: BotSettings
    commands: Fired
    world: Path

    @property
    def folder(self) -> Path:
        return self.settings.folder

    def fire(self) -> int:
        return firing.fire(self.settings, self.commands, clone=CLONE)

    def memory(self) -> Memory:
        return memory.read(self.folder)

    def note(self) -> Note | None:
        return memory.needs_a_person(self.folder)

    def remember(self, **changes: Any) -> None:
        memory.write(self.folder, dataclasses.replace(self.memory(), **changes))

    def versions(self) -> Path:
        return self.world / "versions"

    def no_storage(self) -> None:
        self.settings = dataclasses.replace(self.settings, storage=None)

    def fail_rclone_call(self, number: int) -> None:
        (self.world / "fail").write_text(str(number))

    def rclone_calls(self) -> int:
        path = self.world / "calls.jsonl"
        return len(path.read_text().splitlines()) if path.exists() else 0


def make_bench(
    source: site.Site,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    **commands: Any,
) -> Bench:
    copied = source.copy(tmp_path / "site")
    world = tmp_path / "world"
    monkeypatch.setenv("FAKE_RCLONE_ROOT", str(world))
    settings = settings_in(copied.folder, copied.last_build.root, copied.sync.root)
    settings.folder.mkdir()
    storage = made_up_storage(world, tmp_path / "rclone", FILES)
    settings = dataclasses.replace(settings, storage=storage)
    fired = Fired(
        the_site=copied, sync_workspace=copied.sync.root, clock=START, **commands
    )
    return Bench(copied, settings, fired, world)


@pytest.fixture
def bench(changed: site.Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    """A firing on a site with a changed mirror, a storage, and a clean clone."""
    return make_bench(changed, tmp_path, monkeypatch)


@pytest.fixture
def quiet(
    made_site: site.Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Bench:
    """A firing on a site whose NZGD has not changed since the last build."""
    return make_bench(made_site, tmp_path, monkeypatch)


def last_firing(bench: Bench) -> Firing:
    found = bench.memory().last_firing
    assert found is not None
    return found


def old_version(bench: Bench, days_ago: float) -> Version:
    return Version(
        OLD_NAME, bench.site.last_build.root, utc_text(START - days_ago * DAY)
    )


def written_files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_a_quiet_week_gives_a_run_and_no_build(quiet: Bench) -> None:
    assert quiet.fire() == 0
    assert quiet.commands.kinds() == ["status", "sync_run", "status"]
    assert quiet.commands.steps == []
    assert quiet.note() is None
    last = quiet.memory().last_firing
    assert last is not None and last.exit_status == 0
    assert "no build is due" in last.did
    assert not (quiet.settings.builds / TODAY).exists()


def test_a_changed_mirror_after_28_days_gives_a_version_and_latest(
    bench: Bench,
) -> None:
    bench.remember(last_version=old_version(bench, 30))
    assert bench.fire() == 0
    dated = bench.versions() / NAME
    assert written_files(dated) == sorted([*FILES, "README.txt", "SHA256SUMS.txt"])
    latest = bench.versions() / "latest"
    for name in written_files(dated):
        assert (latest / name).read_bytes() == (dated / name).read_bytes()
    kept = bench.memory()
    workspace = bench.settings.builds / TODAY
    assert kept.last_version is not None
    assert kept.last_version.name == NAME
    assert kept.last_version.workspace == workspace
    assert kept.not_yet_up is None and kept.latest_behind is None
    assert kept.unfinished_build is None
    assert (bench.settings.registry_copies / f"id_registry_{TODAY}.db").is_file()
    note_text = (dated / "README.txt").read_text()
    assert NAME in note_text and OLD_NAME in note_text


def test_a_changed_mirror_before_28_days_gives_no_build(bench: Bench) -> None:
    bench.remember(last_version=old_version(bench, 5))
    assert bench.fire() == 0
    assert bench.commands.steps == []
    assert "no build is due yet" in last_firing(bench).did
    assert not (bench.settings.builds / TODAY).exists()


def test_with_no_storage_a_version_is_built_and_nothing_goes_up(bench: Bench) -> None:
    bench.no_storage()
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.last_version is not None and kept.last_version.name == NAME
    assert (bench.settings.builds / TODAY / "databases" / "curated.db").is_file()
    outside = {call[1] for call in bench.commands.calls if call[0] == "outside"}
    assert outside <= {"git", "uv"}
    assert "no storage" in last_firing(bench).did
    assert bench.rclone_calls() == 0


def _break_the_types(bench: Bench) -> None:
    config = bench.site.sync.config_path
    config.write_text(config.read_text().replace('"SCP"', '"SPC"'))


def test_a_stop_at_a_safeguard_needs_a_person_and_stays_so(quiet: Bench) -> None:
    quiet.site.change(site.DAY_AFTER)
    _break_the_types(quiet)
    assert quiet.fire() == 1
    note = quiet.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-sync-needs-a-person"
    assert last_firing(quiet).exit_status == 1
    quiet.commands.calls.clear()
    assert quiet.fire() == 1
    assert quiet.commands.calls == []
    assert quiet.memory().firings_waiting == 1


def test_resume_lets_the_next_firing_run(quiet: Bench) -> None:
    memory.ask_for_a_person(
        quiet.folder, Note("2025-11-25T00:00:00Z", "made up", None, "", None)
    )
    assert quiet.fire() == 1
    assert quiet.commands.calls == []
    assert memory.resume(quiet.folder)
    assert quiet.fire() == 0
    assert "sync_run" in quiet.commands.kinds()


def _hold_the_sync(bench: Bench) -> Any:
    layout = source_layout(bench.site.sync, bench.site.config)
    return locks.hold(layout.lock, shared=False, holder="a made-up command")


def test_a_holder_is_waited_for_and_the_third_firing_in_a_row_needs_a_person(
    quiet: Bench,
) -> None:
    limits = quiet.settings.limits
    with _hold_the_sync(quiet):
        assert quiet.fire() == 0
        assert (
            quiet.commands.calls.count(
                ("sleep", str(limits.minutes_between_tries * 60))
            )
            == limits.tries_for_a_holder - 1
        )
        assert "sync_run" not in quiet.commands.kinds()
        assert quiet.memory().firings_held == 1
        assert quiet.fire() == 0
        assert quiet.memory().firings_held == 2
        assert quiet.fire() == 1
    note = quiet.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#another-command-holds-the-lock-each-week"
    assert "sync_run" not in quiet.commands.kinds()


def test_a_run_given_sets_the_count_of_held_firings_back(quiet: Bench) -> None:
    quiet.remember(firings_held=2)
    assert quiet.fire() == 0
    assert quiet.memory().firings_held == 0


def test_a_wait_nzgd_asked_for_gives_no_command(quiet: Bench) -> None:
    end = utc_text(START + 3600.0)
    quiet.remember(wait_until=end)
    assert quiet.fire() == 0
    assert quiet.commands.kinds() == ["status"]
    assert last_firing(quiet).did.startswith("wait_for_nzgd")
    assert quiet.memory().wait_until == end
    quiet.commands.clock = START + 2 * 3600.0
    quiet.commands.calls.clear()
    assert quiet.fire() == 0
    assert "sync_run" in quiet.commands.kinds()
    assert quiet.memory().wait_until is None


def test_the_wait_is_written_to_the_memory_before_a_run_is_given(quiet: Bench) -> None:
    quiet.remember(wait_until=utc_text(START - 60.0))
    seen: list[str | None] = []
    quiet.commands.on_sync_run = lambda: seen.append(quiet.memory().wait_until)
    assert quiet.fire() == 0
    assert seen == [None]


def test_a_half_applied_run_is_finished_before_any_build(
    made_site: site.Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = make_bench(made_site, tmp_path, monkeypatch)
    bench.site.change(site.DAY_AFTER)
    interrupted = KeyboardInterrupt("made up")
    with (
        unittest.mock.patch.object(apply_run, "apply_run", side_effect=interrupted),
        pytest.raises(KeyboardInterrupt),
    ):
        bench.site.run_once(site.DAY_AFTER)
    states: list[str] = []
    bench.commands.edit_status = lambda found: states.append(found["state"])
    assert bench.fire() == 0
    assert states[0] == "half_applied" and states[-1] == "done"
    kinds = bench.commands.kinds()
    first_step = kinds.index("step")
    assert kinds.index("sync_run") < first_step
    assert (bench.versions() / NAME).is_dir()


def test_a_failed_upload_is_taken_up_by_the_next_firing(bench: Bench) -> None:
    bench.fail_rclone_call(1)
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.not_yet_up == Pending(bench.settings.builds / TODAY, NAME, 1)
    assert kept.last_version is None
    assert not (bench.versions() / NAME).exists()
    bench.commands.clock += DAY
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.not_yet_up is None and kept.latest_behind is None
    assert kept.last_version is not None and kept.last_version.name == NAME
    dated, latest = bench.versions() / NAME, bench.versions() / "latest"
    assert written_files(dated) == written_files(latest)
    assert written_files(dated) == sorted([*FILES, "README.txt", "SHA256SUMS.txt"])
    assert sorted(p.name for p in bench.settings.builds.iterdir()) == [TODAY, "last"]


def test_an_upload_that_fails_twice_needs_a_person(bench: Bench) -> None:
    bench.fail_rclone_call(1)
    assert bench.fire() == 0
    bench.fail_rclone_call(bench.rclone_calls() + 1)
    bench.commands.clock += DAY
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-upload-failed-twice"
    assert bench.memory().not_yet_up == Pending(bench.settings.builds / TODAY, NAME, 2)


def test_latest_that_fails_twice_needs_a_person_and_the_version_stays_up(
    bench: Bench,
) -> None:
    # put_up makes 3 calls (lsf, copy, check); bring_latest's first is the 4th.
    bench.fail_rclone_call(4)
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.last_version is not None and kept.last_version.name == NAME
    assert kept.latest_behind == Pending(bench.settings.builds / TODAY, NAME, 1)
    bench.fail_rclone_call(bench.rclone_calls() + 1)
    bench.commands.clock += DAY
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#latest-could-not-be-brought-up"
    kept = bench.memory()
    assert kept.last_version is not None and kept.last_version.name == NAME
    assert kept.not_yet_up is None
    assert (bench.versions() / NAME / "curated.db").is_file()


def test_a_failed_step_writes_the_note_with_the_packages_words_and_marks_the_folder(
    bench: Bench,
) -> None:
    bench.commands.dry = True
    bench.commands.fail = {
        "extract": "WARNING mirror/1/Smith.pdf\nError: made-up refusal\n"
    }
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.reason == "the step extract ended with status 3"
    assert note.words == "Error: made-up refusal"
    assert note.read == "docs/the-bot.md#a-step-of-the-build-failed"
    folder = bench.settings.builds / TODAY
    assert (folder / "NOT_TO_BE_USED.txt").is_file()
    assert bench.memory().unfinished_build is None
    assert bench.rclone_calls() == 0


def test_a_failed_check_uploads_nothing_and_marks_the_folder(bench: Bench) -> None:
    bench.commands.dry = True
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert "is not there" in note.reason
    assert note.read == "docs/the-bot.md#the-build-failed-a-check"
    marked = (bench.settings.builds / TODAY / "NOT_TO_BE_USED.txt").read_text()
    assert note.reason in marked
    assert bench.memory().unfinished_build is None
    assert bench.rclone_calls() == 0
    assert not bench.settings.registry_copies.exists()


def test_a_clone_that_is_not_a_release_builds_nothing(bench: Bench) -> None:
    bench.commands.outside_answers[STATUS] = (0, " M a_file.py\n")
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-bots-code-is-not-a-release"
    assert bench.commands.steps == []
    assert not (bench.settings.builds / TODAY).exists()


def test_a_clone_at_no_tag_builds_nothing(bench: Bench) -> None:
    bench.commands.outside_answers[DESCRIBE] = (128, "")
    assert bench.fire() == 1
    assert bench.commands.steps == []


def test_a_last_build_of_another_root_builds_nothing(
    bench: Bench, tmp_path: Path
) -> None:
    last = tmp_path / "other_last"
    shutil.copytree(bench.site.last_build.root, last)
    config = last / "config.toml"
    config.write_text(
        config.read_text().replace('root = "../../data"', 'root = "../elsewhere"')
    )
    bench.settings = dataclasses.replace(bench.settings, last_build_by_hand=last)
    bench.commands.dry = True
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-new-workspace-is-not-right"
    assert bench.memory().unfinished_build is None
    assert [name for name, _ in bench.commands.steps] == ["init"]


def test_too_little_room_builds_nothing(bench: Bench) -> None:
    bench.commands.free_for = {bench.settings.builds: 1}
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-disk-is-nearly-full"
    assert bench.commands.steps == []


def test_a_build_cut_off_is_marked_and_a_new_one_begun(bench: Bench) -> None:
    cut = bench.settings.builds / "2025-11-20"
    cut.mkdir(parents=True)
    (cut / "half.txt").write_text("made up")
    bench.remember(unfinished_build=str(cut))
    assert bench.fire() == 0
    assert (cut / "NOT_TO_BE_USED.txt").is_file()
    assert (cut / "half.txt").is_file()
    assert not (bench.settings.builds / TODAY / "NOT_TO_BE_USED.txt").exists()
    kept = bench.memory()
    assert kept.unfinished_build is None
    assert kept.last_version is not None and kept.last_version.name == NAME


def test_a_second_firing_at_once_ends_quietly(
    quiet: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    with locks.hold(quiet.folder / "lock", shared=False, holder="another firing"):
        assert quiet.fire() == 0
    assert quiet.commands.calls == []
    assert not (quiet.folder / "state.json").exists()
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 1 and "lock" in out


def test_told_to_stop_during_the_sync_ends_with_143_and_writes_no_note(
    quiet: Bench,
) -> None:
    quiet.commands.stop_at = 2
    assert quiet.fire() == 143
    assert quiet.commands.kinds() == ["status", "sync_run"]
    assert quiet.note() is None
    last = quiet.memory().last_firing
    assert last is not None and last.exit_status == 143


def test_told_to_stop_during_a_build_writes_no_note_and_counts_no_try(
    bench: Bench,
) -> None:
    bench.commands.stop_after_step = "extract"
    assert bench.fire() == 143
    assert bench.note() is None
    kept = bench.memory()
    workspace = bench.settings.builds / TODAY
    assert kept.unfinished_build == str(workspace)
    assert kept.not_yet_up is None and kept.last_version is None
    assert not (workspace / "NOT_TO_BE_USED.txt").exists()
    assert bench.rclone_calls() == 0


def test_told_to_stop_during_an_upload_counts_no_try(bench: Bench) -> None:
    bench.commands.stop_after_rclone = 2
    assert bench.fire() == 143
    assert bench.note() is None
    kept = bench.memory()
    assert kept.not_yet_up == Pending(bench.settings.builds / TODAY, NAME, 0)
    assert kept.unfinished_build is None


def test_the_exit_status_is_1_while_a_person_is_needed(quiet: Bench) -> None:
    memory.ask_for_a_person(
        quiet.folder, Note("2025-11-25T00:00:00Z", "made up", None, "", None)
    )
    assert quiet.fire() == 1
    assert quiet.fire() == 1
    assert quiet.memory().firings_waiting == 2
    assert quiet.commands.calls == []


def test_a_memory_that_cannot_be_read_gives_no_command(
    quiet: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    (quiet.folder / "state.json").write_text("this is not json")
    assert quiet.fire() == 1
    assert quiet.commands.calls == []
    assert (quiet.folder / "state.json").read_text() == "this is not json"
    assert quiet.note() is None
    err = capsys.readouterr().err
    assert err.startswith("Error:") and len(err.splitlines()) == 1


def test_every_read_is_a_known_slug() -> None:
    source = Path(firing.__file__).read_text()
    asked = set(re.findall(r'_person\(\s*"([a-z0-9-]+)"', source))
    assert asked
    known = {*decide.READS, *firing.READS}
    for slug in asked:
        assert f"docs/the-bot.md#{slug}" in known, slug
    # Every slug of READS is asked for somewhere, and no address is written out.
    assert {a.removeprefix("docs/the-bot.md#") for a in firing.READS} == asked


def test_no_line_of_a_firing_holds_free_text_of_the_status(
    quiet: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    def mark(found: dict[str, Any]) -> None:
        found["next"] = "MARKER-NEXT"
        if isinstance(found.get("run"), dict):
            found["run"]["stop_words"] = "MARKER-STOP"

    quiet.site.change(site.DAY_AFTER)
    _break_the_types(quiet)
    quiet.commands.edit_status = mark
    assert quiet.fire() == 1
    note_text = (quiet.folder / "NEEDS_A_PERSON").read_text()
    state_text = (quiet.folder / "state.json").read_text()
    out = capsys.readouterr()
    for text in (note_text, state_text, out.out, out.err):
        assert "MARKER" not in text
    assert json.loads(note_text)["reason"]


class _Refusing:
    """Makes each sync run of a firing meet a holder of the sync's lock, until a sleep."""

    def __init__(self, bench: Bench) -> None:
        self.stack = contextlib.ExitStack()
        layout = source_layout(bench.site.sync, bench.site.config)
        self.lock = layout.lock
        self.bench = bench
        bench.commands.on_sync_run = self.take
        bench.commands.on_sleep = self.stack.close

    def take(self) -> None:
        self.stack.enter_context(
            locks.hold(self.lock, shared=False, holder="a made-up command")
        )


def test_a_refused_run_then_a_status_that_needs_a_person_gives_no_second_run(
    quiet: Bench,
) -> None:
    _Refusing(quiet)

    def edit(found: dict[str, Any]) -> None:
        if "sleep" in quiet.commands.kinds():
            found["needs_a_person"] = True

    quiet.commands.edit_status = edit
    assert quiet.fire() == 1
    assert quiet.commands.kinds().count("sync_run") == 1
    note = quiet.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-sync-needs-a-person"


def test_a_refused_run_then_a_wait_that_has_not_passed_gives_no_second_run(
    quiet: Bench,
) -> None:
    _Refusing(quiet)

    def edit(found: dict[str, Any]) -> None:
        if "sleep" in quiet.commands.kinds():
            found["nzgd_wait_until"] = utc_text(quiet.commands.clock + 7200.0)

    quiet.commands.edit_status = edit
    assert quiet.fire() == 0
    assert quiet.commands.kinds().count("sync_run") == 1
    assert last_firing(quiet).did.startswith("wait_for_nzgd")


def test_a_refused_run_then_the_holder_gone_gives_the_second_run(quiet: Bench) -> None:
    refusing = _Refusing(quiet)
    given: list[int] = []

    def once() -> None:
        if not given:
            refusing.take()
        given.append(1)

    quiet.commands.on_sync_run = once
    assert quiet.fire() == 0
    assert quiet.commands.kinds().count("sync_run") == 2
    assert quiet.commands.kinds().count("status") >= 4
    first_sleep = quiet.commands.kinds().index("sleep")
    assert quiet.commands.kinds()[first_sleep + 1] == "status"


def test_runs_refused_in_a_row_wake_a_person_across_the_return_to_the_top(
    quiet: Bench,
) -> None:
    _Refusing(quiet)
    assert quiet.fire() == 1
    assert quiet.commands.kinds().count("sync_run") == 3
    note = quiet.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-lock-stays-held"


def test_a_registry_copy_that_fails_leaves_a_good_build_unmarked(bench: Bench) -> None:
    copies = bench.settings.registry_copies
    copies.mkdir()
    (copies / f"id_registry_{TODAY}.db").write_text("made up")
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-registrys-copy-could-not-be-made"
    assert "good" in note.reason
    folder = bench.settings.builds / TODAY
    assert not (folder / "NOT_TO_BE_USED.txt").exists()
    assert bench.memory().unfinished_build is None
    memory.resume(bench.folder)
    bench.commands.clock += DAY
    assert bench.fire() == 0
    assert not (folder / "NOT_TO_BE_USED.txt").exists()


def test_a_version_that_cannot_be_staged_is_a_person_and_sets_no_pending_upload(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*arguments: Any) -> Any:
        raise upload.UploadError("made up: no staging")

    monkeypatch.setattr(upload, "stage", refuse)
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-version-could-not-be-staged"
    assert bench.memory().not_yet_up is None
    assert bench.rclone_calls() == 0


def _no_marks(bench: Bench) -> None:
    assert not list(bench.settings.builds.rglob("NOT_TO_BE_USED.txt"))


def _stopped_cleanly(bench: Bench) -> None:
    assert bench.note() is None
    assert last_firing(bench).exit_status == 143
    _no_marks(bench)


KILLED = {
    "status": lambda call: call == ("status",),
    "check_the_code": lambda call: call[:2] == ("outside", "uv"),
    "new_workspace": lambda call: call[:2] == ("step", "init"),
    "check_the_build": lambda call: (
        call[:2] == ("output", "compare") and "--ids-only" not in call
    ),
}


@pytest.mark.parametrize("place", sorted(KILLED))
def test_a_stop_during_a_call_of_the_build_is_no_failure(
    bench: Bench, place: str
) -> None:
    bench.commands.kill_when = KILLED[place]
    assert bench.fire() == 143
    _stopped_cleanly(bench)
    kept = bench.memory()
    assert kept.not_yet_up is None and kept.latest_behind is None
    assert kept.last_version is None
    assert bench.rclone_calls() == 0


def _is_rclone(call: tuple[str, ...], word: str) -> bool:
    return call[0] == "outside" and call[2:3] == (word,) and "--exclude" not in call


def test_a_stop_during_the_upload_of_a_version_taken_up_again_counts_no_try(
    bench: Bench,
) -> None:
    bench.fail_rclone_call(1)
    assert bench.fire() == 0
    owed = Pending(bench.settings.builds / TODAY, NAME, 1)
    assert bench.memory().not_yet_up == owed
    bench.commands.kill_when = lambda call: _is_rclone(call, "copy")
    bench.commands.clock += DAY
    assert bench.fire() == 143
    _stopped_cleanly(bench)
    assert bench.memory().not_yet_up == owed


def test_a_stop_while_latest_is_brought_up_counts_no_try(bench: Bench) -> None:
    bench.fail_rclone_call(4)
    assert bench.fire() == 0
    owed = Pending(bench.settings.builds / TODAY, NAME, 1)
    assert bench.memory().latest_behind == owed
    bench.commands.kill_when = lambda call: call[0] == "outside" and "--exclude" in call
    bench.commands.clock += DAY
    assert bench.fire() == 143
    _stopped_cleanly(bench)
    kept = bench.memory()
    assert kept.latest_behind == owed
    assert kept.last_version is not None and kept.last_version.name == NAME


def test_a_first_upload_never_writes_into_a_dated_folder_that_is_there(
    bench: Bench,
) -> None:
    dated = bench.versions() / NAME
    dated.mkdir(parents=True)
    (dated / "curated.db").write_bytes(b"other bytes")
    (dated / "other.txt").write_bytes(b"more")
    before = {p.name: p.read_bytes() for p in dated.iterdir()}
    assert bench.fire() == 0
    assert {p.name: p.read_bytes() for p in dated.iterdir()} == before
    assert bench.memory().not_yet_up == Pending(bench.settings.builds / TODAY, NAME, 1)


def test_an_upload_cut_off_at_its_copy_is_finished_by_the_next_firing(
    bench: Bench,
) -> None:
    bench.commands.stop_after_rclone = 2
    assert bench.fire() == 143
    assert bench.memory().not_yet_up == Pending(bench.settings.builds / TODAY, NAME, 0)
    bench.commands.stop_after_rclone = None
    bench.commands.told_to_stop = False
    bench.commands.clock += DAY
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.last_version is not None and kept.last_version.name == NAME
    assert kept.not_yet_up is None and kept.latest_behind is None
    dated, latest = bench.versions() / NAME, bench.versions() / "latest"
    assert written_files(dated) == written_files(latest)


def test_the_firing_gives_at_most_four_runs_and_then_needs_a_person(
    quiet: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    again = decide.Decision(decide.Act.GIVE_A_RUN, "made up: again")
    asked: list[int] = []

    def always_again(*args: Any, **kwargs: Any) -> decide.Decision:
        asked.append(1)
        if len(asked) > 10:
            raise AssertionError(
                "the firing asked after a run more than 10 times: "
                "the limit of runs in one firing is gone"
            )
        return again

    monkeypatch.setattr(decide, "after_a_run", always_again)
    assert quiet.fire() == 1
    assert quiet.commands.kinds().count("sync_run") == 4
    note = quiet.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-firing-gave-too-many-runs"


def test_a_folder_of_the_builds_that_is_not_there_is_a_person(bench: Bench) -> None:
    bench.settings = dataclasses.replace(
        bench.settings, builds=bench.site.folder / "no-builds"
    )
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-folder-of-the-builds-is-not-there"
    assert bench.commands.steps == []
    assert not (bench.site.folder / "no-builds").exists()


def test_a_refused_new_workspace_is_marked_not_to_be_used(
    bench: Bench, tmp_path: Path
) -> None:
    last = tmp_path / "other_last"
    shutil.copytree(bench.site.last_build.root, last)
    config = last / "config.toml"
    config.write_text(
        config.read_text().replace('root = "../../data"', 'root = "../elsewhere"')
    )
    bench.settings = dataclasses.replace(bench.settings, last_build_by_hand=last)
    bench.commands.dry = True
    assert bench.fire() == 1
    assert (bench.settings.builds / TODAY / "NOT_TO_BE_USED.txt").is_file()


def test_a_new_workspace_that_failed_at_init_is_marked(bench: Bench) -> None:
    bench.commands.fail = {"init": "Error: made up\n"}
    assert bench.fire() == 1
    assert (bench.settings.builds / TODAY / "NOT_TO_BE_USED.txt").is_file()


def test_a_refusal_before_any_folder_is_made_marks_nothing(
    bench: Bench, tmp_path: Path
) -> None:
    last = tmp_path / "empty_last"
    last.mkdir()
    (last / "results" / "statements").mkdir(parents=True)
    shutil.copy(
        bench.site.last_build.root / "results" / "statements" / "index.json",
        last / "results" / "statements" / "index.json",
    )
    bench.settings = dataclasses.replace(bench.settings, last_build_by_hand=last)
    before = sorted(p.name for p in bench.settings.builds.iterdir())
    assert bench.fire() == 1
    assert sorted(p.name for p in bench.settings.builds.iterdir()) == before


# ---- the storage copy of the mirror and the archive ------------------------


def with_a_copy(bench: Bench, through: str = "20200101T000000Z-1") -> None:
    """Let the settings keep a copy; the copy holds the moves up to ``through``."""
    storage = bench.settings.storage
    assert storage is not None
    bench.settings = dataclasses.replace(
        bench.settings,
        storage=dataclasses.replace(
            storage, mirror_copy="made-up:copy", mirror_copy_through=through
        ),
    )


def the_runs(bench: Bench) -> list[str]:
    runs = source_layout(bench.site.sync, bench.site.config).runs
    return sorted(p.name for p in runs.iterdir())


def the_copy(bench: Bench) -> dict[str, bytes]:
    folder = bench.world / "copy"
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def is_a_copy_call(call: tuple[str, ...]) -> bool:
    return call[0] == "outside" and "--files-from-raw" in call


def test_a_done_run_that_moved_files_brings_the_storage_copy_up(bench: Bench) -> None:
    with_a_copy(bench)
    assert bench.fire() == 0
    got = the_copy(bench)
    assert any(place.startswith(f"mirror/{site.NEW_RECORD}/") for place in got)
    assert any(place.startswith("archive/") for place in got)
    root = source_layout(bench.site.sync, bench.site.config).root
    assert all((root / place).read_bytes() == data for place, data in got.items())
    kept = bench.memory()
    assert kept.storage_copy_through == the_runs(bench)[-1]
    assert kept.storage_copy_tries == 0
    # The copy comes before every step of the build, and no list is left behind.
    kinds = bench.commands.calls
    first_copy = next(n for n, call in enumerate(kinds) if is_a_copy_call(call))
    assert first_copy < kinds.index(next(c for c in kinds if c[0] == "step"))
    assert not [p for p in bench.folder.iterdir() if p.name.startswith("copy-list")]


def test_with_no_mirror_copy_set_nothing_is_copied(bench: Bench) -> None:
    assert bench.fire() == 0
    assert not (bench.world / "copy").exists()
    assert not [c for c in bench.commands.calls if is_a_copy_call(c)]
    kept = bench.memory()
    assert kept.storage_copy_through is None and kept.storage_copy_tries == 0
    assert "storage copy" not in last_firing(bench).did


def test_a_copy_that_fails_once_does_not_hold_the_build_back(bench: Bench) -> None:
    with_a_copy(bench)
    bench.remember(last_version=old_version(bench, 30))
    bench.fail_rclone_call(1)
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.storage_copy_tries == 1 and kept.storage_copy_through is None
    assert kept.last_version is not None and kept.last_version.name == NAME
    assert (bench.versions() / NAME).is_dir()
    assert bench.note() is None
    did = last_firing(bench).did
    assert "copy" in did and "again" in did
    assert re.search(r"[a-z0-9]\. The storage copy of the mirror failed: ", did)
    assert did.endswith(".")
    assert not (bench.world / "copy").exists()
    bench.commands.clock += DAY
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.storage_copy_tries == 0
    assert kept.storage_copy_through == the_runs(bench)[-1]
    got = the_copy(bench)
    first, second = the_runs(bench)[0], the_runs(bench)[1]
    assert first < second
    root = source_layout(bench.site.sync, bench.site.config).root
    layout_runs = root / "state" / "runs"
    for run in (first, second):
        moved = upload.what_runs_moved(root, [run])
        assert moved and set(moved) <= set(got), (layout_runs / run).name


def test_a_copy_that_fails_twice_needs_a_person(bench: Bench) -> None:
    with_a_copy(bench)
    bench.remember(storage_copy_tries=1)
    bench.fail_rclone_call(1)
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == ("docs/the-bot.md#the-storage-copy-of-the-mirror-failed-twice")
    assert bench.memory().storage_copy_tries == 2
    assert bench.commands.steps == []
    assert not (bench.versions() / NAME).exists()


def test_told_to_stop_during_the_copy_writes_no_note_and_counts_no_try(
    bench: Bench,
) -> None:
    with_a_copy(bench)
    bench.remember(storage_copy_tries=1)
    bench.commands.kill_when = lambda call: is_a_copy_call(call) and call[2] == "copy"
    assert bench.fire() == 143
    _stopped_cleanly(bench)
    kept = bench.memory()
    assert kept.storage_copy_tries == 1 and kept.storage_copy_through is None


def test_the_copy_starts_after_the_mark_that_the_memory_keeps(bench: Bench) -> None:
    with_a_copy(bench)
    first = the_runs(bench)[0]
    bench.remember(storage_copy_through=first)
    assert bench.fire() == 0
    runs = the_runs(bench)
    root = source_layout(bench.site.sync, bench.site.config).root
    wanted = upload.what_runs_moved(root, runs[runs.index(first) + 1 :])
    everything = upload.what_runs_moved(root, runs)
    assert wanted and set(wanted) < set(everything)
    lists = [
        json.loads(line)
        for line in (bench.world / "lists.jsonl").read_text().splitlines()
    ]
    assert len(lists) == 2 and lists[0]["names"] == wanted == lists[1]["names"]
    assert bench.memory().storage_copy_through == runs[-1]


def test_the_copy_comes_before_the_take_up_of_a_version_that_is_not_yet_up(
    bench: Bench,
) -> None:
    with_a_copy(bench)
    gone = Pending(bench.settings.builds / "no-such-build", NAME, 0)
    bench.remember(not_yet_up=gone)
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.not_yet_up == dataclasses.replace(gone, tries=1)
    assert kept.storage_copy_through == the_runs(bench)[-1]
    assert any(place.startswith("mirror/") for place in the_copy(bench))
    assert "upload of a version failed" in last_firing(bench).did


def test_a_status_with_no_last_done_run_is_a_failed_try_and_the_second_asks(
    bench: Bench,
) -> None:
    with_a_copy(bench)

    def no_run(found: dict[str, Any]) -> None:
        found["last_done"]["name"] = None

    bench.commands.edit_status = no_run
    assert bench.fire() == 0
    kept = bench.memory()
    assert kept.storage_copy_tries == 1 and kept.storage_copy_through is None
    assert "no last run that ended as done" in last_firing(bench).did
    assert not (bench.world / "copy").exists()
    bench.commands.clock += DAY
    assert bench.fire() == 1
    note = bench.note()
    assert note is not None
    assert note.read == "docs/the-bot.md#the-storage-copy-of-the-mirror-failed-twice"
