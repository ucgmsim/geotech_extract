"""The four commands for people: ``gex bot run``, ``status``, ``resume`` and ``tell``.

A whole firing is tested in ``test_firing.py``. Here ``firing.fire`` and
``RealCommands`` are made up where a whole firing is not the point, and no
test starts a child.
"""

import dataclasses
import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from geotech_extract import locks
from geotech_extract.bot import commands as bot_commands
from geotech_extract.bot import firing, memory, tell
from geotech_extract.bot import settings as bot_settings
from geotech_extract.bot.memory import Firing, Memory, Note, Pending, Resumed, Version
from geotech_extract.cli import app
from tests.bot.test_tell import ADDRESS, BEGAN, ROW_1, ROW_3, Opener

ROOT = Path(__file__).resolve().parents[2]
SECRET = "made-up-secret-key-1234"
KEY_LINE = f"NZGD_API_KEY={SECRET}\n"
runner = CliRunner()

TOML = """\
sync_workspace = "/made/up/workspace"
builds = "/made/up/builds"
last_build_by_hand = "/made/up/last"
registry_copies = "/made/up/copies"
"""

NOTE = Note(
    at="2026-12-17T08:00:00Z",
    reason="the upload of a version failed 2 times",
    state="done",
    words="Error: made-up refusal\nError: a second line",
    read="docs/the-bot.md#the-upload-failed-twice",
)
FULL = Memory(
    wait_until="2026-12-18T00:00:00Z",
    firings_held=2,
    firings_waiting=3,
    last_version=Version(
        "2026-12-01_gex-1.0.0", Path("/made/up/b1"), "2026-12-01T10:00:00Z"
    ),
    not_yet_up=Pending(Path("/made/up/b2"), "2026-12-17_gex-1.0.0", 1),
    latest_behind=Pending(Path("/made/up/b1"), "2026-12-01_gex-1.0.0", 1),
    unfinished_build="/made/up/b3",
    last_firing=Firing(
        "2026-12-17T08:00:00Z", "2026-12-17T08:05:00Z", "needs_a_person: x", 1
    ),
    resumed=Resumed("an-account", "2026-12-10T09:00:00Z"),
)


WATCHED: list[str] = []
"""Paths that no test may open: the audit hook below refuses any ``open`` of them."""
OPENED: list[str] = []
"""Each open of a watched path, noted before the hook refuses it: a command that
catches the refusal is still caught by a test that asks this list."""


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if event == "open" and WATCHED and str(arguments[0]) in WATCHED:
        OPENED.append(str(arguments[0]))
        raise AssertionError(f"the file {arguments[0]} was opened, and must not be")


sys.addaudithook(_audit)


class _NoChild:
    """What a command of people must never start."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("this command starts no child and no firing")


@pytest.fixture(autouse=True)
def _no_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "Popen", _NoChild)
    monkeypatch.delenv("SUDO_USER", raising=False)


@pytest.fixture
def toml(tmp_path: Path) -> Path:
    folder = tmp_path / "bot"
    folder.mkdir()
    path = folder / "bot.toml"
    path.write_text(TOML)
    return path


def with_key_file(toml: Path, text: str = KEY_LINE) -> Path:
    path = toml.parent / "secret" / "nzgd.env"
    path.parent.mkdir()
    path.write_text(text)
    return path


def snapshot(folder: Path) -> dict[str, tuple[int, bytes]]:
    return {
        str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name != "nzgd.env"
    }


# ---- gex bot run -----------------------------------------------------------


def test_run_takes_the_key_out_of_the_environment_first(
    toml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    real_load = bot_settings.load

    def load(path: Path) -> Any:
        seen["at_load"] = os.environ.get("NZGD_API_KEY")
        return real_load(path)

    class FakeCommands:
        def __init__(self, settings: Any, *, key: str | None, log: Path) -> None:
            seen["key"], seen["log"] = key, log

        def stop(self, signum: int) -> None:
            pass

    def fire(settings: Any, commands: Any) -> int:
        seen["at_fire"] = os.environ.get("NZGD_API_KEY", "unset")
        seen["fired_with"] = commands
        return 0

    monkeypatch.setattr(bot_settings, "load", load)
    monkeypatch.setattr(bot_commands, "RealCommands", FakeCommands)
    monkeypatch.setattr(firing, "fire", fire)
    result = runner.invoke(app, ["bot", "run", str(toml)], env={"NZGD_API_KEY": SECRET})
    assert result.exit_code == 0, result.output
    assert seen["at_load"] is None
    assert seen["at_fire"] == "unset"
    assert seen["key"] == SECRET
    assert isinstance(seen["fired_with"], FakeCommands)
    assert SECRET not in result.output


def test_run_ends_with_the_firings_status(
    toml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs: list[Path] = []

    class FakeCommands:
        def __init__(self, settings: Any, *, key: str | None, log: Path) -> None:
            logs.append(log)

        def stop(self, signum: int) -> None:
            pass

    monkeypatch.setattr(bot_commands, "RealCommands", FakeCommands)
    for status in (0, 1, 143):
        monkeypatch.setattr(firing, "fire", lambda settings, commands, s=status: s)
        assert runner.invoke(app, ["bot", "run", str(toml)]).exit_code == status
    folder = toml.parent / "log"
    assert folder.is_dir()
    for log in logs:
        assert log.parent == folder
        assert re.fullmatch(r"\d{8}T\d{6}Z\.log", log.name)


def test_run_takes_no_option() -> None:
    result = runner.invoke(app, ["bot", "run", "x.toml", "--first-build"])
    assert result.exit_code == 2


# ---- gex bot status --------------------------------------------------------


def test_status_writes_nothing_and_shows_no_value_of_the_key(toml: Path) -> None:
    key_file = with_key_file(toml)
    memory.write(toml.parent, FULL)
    memory.ask_for_a_person(toml.parent, NOTE)
    before = snapshot(toml.parent)
    WATCHED.append(str(key_file))
    OPENED.clear()
    try:
        plain = runner.invoke(app, ["bot", "status", str(toml)])
        as_json = runner.invoke(app, ["bot", "status", str(toml), "--json"])
    finally:
        WATCHED.clear()
    assert plain.exit_code == 0 and as_json.exit_code == 0, (
        plain.output + as_json.output
    )
    assert plain.exception is None and as_json.exception is None
    assert OPENED == []
    assert snapshot(toml.parent) == before
    assert key_file.read_text() == KEY_LINE
    for result in (plain, as_json):
        assert SECRET not in result.output and "NZGD_API_KEY=" not in result.output
    assert "set" in plain.output
    assert json.loads(as_json.stdout)["key_file"] == "set"


def test_status_says_what_it_finds_of_the_key_file(toml: Path) -> None:
    def key_file() -> str:
        result = runner.invoke(app, ["bot", "status", str(toml), "--json"])
        return json.loads(result.stdout)["key_file"]

    assert key_file() == "not set"
    secret = with_key_file(toml, "NZGD_API_KEY=")
    assert key_file() == "not set"
    secret.write_text("NZGD_API_KEY=\n")
    assert key_file() == "not set"
    secret.write_text(KEY_LINE)
    assert key_file() == "set"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read any file")
def test_status_says_a_file_of_mode_000_is_not_for_you_to_read(toml: Path) -> None:
    secret = with_key_file(toml)
    secret.chmod(0)
    try:
        result = runner.invoke(app, ["bot", "status", str(toml), "--json"])
    finally:
        secret.chmod(0o600)
    assert json.loads(result.stdout)["key_file"] == "not for you to read"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may look into any folder")
def test_status_says_a_folder_that_cannot_be_looked_into_is_not_for_you_to_read(
    toml: Path,
) -> None:
    with_key_file(toml)
    folder = toml.parent / "secret"
    folder.chmod(0)
    try:
        result = runner.invoke(app, ["bot", "status", str(toml), "--json"])
    finally:
        folder.chmod(0o700)
    assert json.loads(result.stdout)["key_file"] == "not for you to read"


def test_status_for_a_bot_that_waits_for_a_person(toml: Path) -> None:
    memory.write(toml.parent, FULL)
    memory.ask_for_a_person(toml.parent, NOTE)
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "waits for a person: yes" in out.lower()
    for text in (
        NOTE.reason,
        "done",
        "Error: made-up refusal",
        "docs/the-bot.md#the-upload-failed-twice",
        "2026-12-17T08:05:00Z",
        "2026-12-01_gex-1.0.0",
        "2026-12-18T00:00:00Z",
        "an-account",
    ):
        assert text in out, text


def test_status_for_a_bot_that_does_not_wait(toml: Path) -> None:
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "waits for a person: no" in out.lower()
    assert "Error" not in out


STATUS_KEYS = (
    "format",
    "waits_for_a_person",
    "note",
    "last_firing",
    "last_version",
    "not_yet_up",
    "latest_behind",
    "wait_until",
    "firings_held",
    "firings_waiting",
    "resumed",
    "storage_copy",
    "one_run_allowed",
    "key_file",
    "slack_address",
)


def _readme_keys() -> set[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index("### The bot: `gex bot`")
    section = re.split(r"\n#{2,3} ", text[start + 5 :], maxsplit=1)[0]
    marker = section.index("The keys of `gex bot status --json`")
    return set(re.findall(r"^- `([a-z_]+)`", section[marker:], re.MULTILINE))


def test_status_json_holds_every_key_the_readme_lists(toml: Path) -> None:
    empty = json.loads(
        runner.invoke(app, ["bot", "status", str(toml), "--json"]).stdout
    )
    memory.write(toml.parent, FULL)
    memory.ask_for_a_person(toml.parent, NOTE)
    full = json.loads(runner.invoke(app, ["bot", "status", str(toml), "--json"]).stdout)
    assert set(empty) == set(full) == set(STATUS_KEYS) == _readme_keys()
    assert empty["format"] == 1 and empty["waits_for_a_person"] is False
    assert empty["note"] is None and empty["last_firing"] is None
    assert full["waits_for_a_person"] is True
    assert full["note"]["reason"] == NOTE.reason
    assert full["last_version"]["name"] == "2026-12-01_gex-1.0.0"
    assert full["not_yet_up"]["tries"] == 1
    assert full["firings_held"] == 2 and full["wait_until"] == FULL.wait_until


def test_status_shows_the_storage_copy_only_where_the_settings_keep_one(
    toml: Path,
) -> None:
    def shown() -> dict[str, Any]:
        return json.loads(
            runner.invoke(app, ["bot", "status", str(toml), "--json"]).stdout
        )

    assert shown()["storage_copy"] is None
    toml.write_text(
        TOML
        + '[storage]\nversions = "r:v"\nmirror_copy = "r:c"\n'
        + 'mirror_copy_through = "20261201T000000Z-3"\n'
    )
    assert shown()["storage_copy"] == {"through": "20261201T000000Z-3", "tries": 0}
    memory.write(
        toml.parent,
        Memory(storage_copy_through="20261208T000000Z-4", storage_copy_tries=1),
    )
    assert shown()["storage_copy"] == {"through": "20261208T000000Z-4", "tries": 1}
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "20261208T000000Z-4" in out


# ---- gex bot resume --------------------------------------------------------


def _no_firing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(firing, "fire", _NoChild)
    monkeypatch.setattr(bot_commands, "RealCommands", _NoChild)


def test_resume_removes_the_note_and_gives_no_run(
    toml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_firing(monkeypatch)
    with_key_file(toml)
    memory.write(toml.parent, FULL)
    memory.ask_for_a_person(toml.parent, NOTE)
    result = runner.invoke(app, ["bot", "resume", str(toml)])
    assert result.exit_code == 0, result.output
    assert memory.needs_a_person(toml.parent) is None
    kept = memory.read(toml.parent)
    assert kept.firings_waiting == 0 and kept.firings_held == 0
    assert (
        kept.last_firing == FULL.last_firing and kept.last_version == FULL.last_version
    )
    assert len(result.stdout.strip().splitlines()) == 2
    assert "next firing" in result.stdout
    assert SECRET not in result.output


def test_resume_writes_the_memory_before_it_takes_the_note_away(
    toml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory.write(toml.parent, FULL)
    memory.ask_for_a_person(toml.parent, NOTE)

    def broken(folder: Path, kept: Memory) -> None:
        raise OSError("made up: the disk is full")

    monkeypatch.setattr(memory, "write", broken)
    result = runner.invoke(app, ["bot", "resume", str(toml)])
    assert result.exit_code != 0
    assert memory.needs_a_person(toml.parent) is not None


def test_resume_that_cannot_remove_the_note_ends_with_one_line_and_status_1(
    toml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory.ask_for_a_person(toml.parent, NOTE)

    def broken(folder: Path) -> bool:
        raise PermissionError(13, "made up: no right", str(folder))

    monkeypatch.setattr(memory, "resume", broken)
    result = runner.invoke(app, ["bot", "resume", str(toml)])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    lines = result.stderr.splitlines()
    assert len(lines) == 1 and lines[0].startswith("Error:")
    assert "NEEDS_A_PERSON" in lines[0] and "by hand" in lines[0]
    assert memory.read(toml.parent).resumed is not None
    assert memory.needs_a_person(toml.parent) is not None


def test_resume_with_no_note_writes_nothing(toml: Path) -> None:
    memory.write(toml.parent, FULL)
    before = snapshot(toml.parent)
    result = runner.invoke(app, ["bot", "resume", str(toml)])
    assert result.exit_code == 0, result.output
    assert len(result.stdout.strip().splitlines()) == 1
    assert "no note" in result.stdout.lower()
    after = {k: v for k, v in snapshot(toml.parent).items() if not k.startswith("lock")}
    assert after == {k: v for k, v in before.items() if not k.startswith("lock")}


def test_resume_notes_who_and_when(toml: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    memory.ask_for_a_person(toml.parent, NOTE)
    monkeypatch.setattr(getpass, "getuser", lambda: "the-account")
    assert runner.invoke(app, ["bot", "resume", str(toml)]).exit_code == 0
    resumed = memory.read(toml.parent).resumed
    assert resumed is not None and resumed.by == "the-account"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", resumed.at)
    memory.ask_for_a_person(toml.parent, NOTE)
    result = runner.invoke(
        app, ["bot", "resume", str(toml)], env={"SUDO_USER": "the-person"}
    )
    assert result.exit_code == 0
    again = memory.read(toml.parent).resumed
    assert again is not None and again.by == "the-person"


def test_resume_is_refused_while_a_firing_works(toml: Path) -> None:
    memory.ask_for_a_person(toml.parent, NOTE)
    with locks.hold(toml.parent / "lock", shared=False, holder="a firing"):
        result = runner.invoke(app, ["bot", "resume", str(toml)])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error:") and len(result.stderr.splitlines()) == 1
    assert memory.needs_a_person(toml.parent) is not None


def test_resume_lets_one_run_past_the_stops_by_count_and_by_age(toml: Path) -> None:
    memory.ask_for_a_person(toml.parent, NOTE)
    assert memory.read(toml.parent).one_run_allowed is False
    assert runner.invoke(app, ["bot", "resume", str(toml)]).exit_code == 0
    assert memory.read(toml.parent).one_run_allowed is True
    shown = json.loads(
        runner.invoke(app, ["bot", "status", str(toml), "--json"]).stdout
    )
    assert shown["one_run_allowed"] is True
    plain = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "let past the stops by count and by age: yes" in plain
    memory.write(toml.parent, Memory())
    plain = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "let past the stops by count and by age: no" in plain


def test_resume_with_no_note_does_not_set_the_mark(toml: Path) -> None:
    assert runner.invoke(app, ["bot", "resume", str(toml)]).exit_code == 0
    assert memory.read(toml.parent).one_run_allowed is False


def test_status_says_tried_once_and_tried_n_times(toml: Path) -> None:
    owed = Pending(Path("/made/up/b2"), "2026-12-17_gex-1.0.0", 1)
    memory.write(toml.parent, Memory(not_yet_up=owed))
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "tried once and failed." in out and "1 times" not in out
    memory.write(
        toml.parent,
        Memory(not_yet_up=dataclasses.replace(owed, tries=2), latest_behind=owed),
    )
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "tried 2 times and failed." in out and "tried once and failed." in out
    memory.write(toml.parent, Memory(not_yet_up=dataclasses.replace(owed, tries=0)))
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "no try has failed yet" in out


def test_status_says_what_the_last_firing_did_in_plain_words(toml: Path) -> None:
    memory.write(toml.parent, FULL)
    out = runner.invoke(app, ["bot", "status", str(toml)]).stdout
    assert "It did: a person is needed: x" in out
    assert "needs_a_person: x" not in out
    shown = json.loads(
        runner.invoke(app, ["bot", "status", str(toml), "--json"]).stdout
    )
    assert shown["last_firing"]["did"] == "needs_a_person: x"


# ---- every command ---------------------------------------------------------


@pytest.mark.parametrize("command", ["run", "status", "resume"])
def test_a_bad_bot_toml_ends_with_one_line_and_status_1(
    command: str, tmp_path: Path
) -> None:
    missing = tmp_path / "bot.toml"
    result = runner.invoke(app, ["bot", command, str(missing)])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error:") and len(result.stderr.splitlines()) == 1
    missing.write_text("this is = not [valid")
    result = runner.invoke(app, ["bot", command, str(missing)])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error:") and len(result.stderr.splitlines()) == 1
    missing.write_text(TOML + "surprise = 1\n")
    result = runner.invoke(app, ["bot", command, str(missing)])
    assert result.exit_code == 1 and "surprise" in result.stderr


@pytest.mark.parametrize("command", ["status", "resume"])
def test_a_memory_that_cannot_be_read_ends_with_one_line_and_status_1(
    command: str, toml: Path
) -> None:
    (toml.parent / "state.json").write_text("not json")
    memory.ask_for_a_person(toml.parent, NOTE)
    result = runner.invoke(app, ["bot", command, str(toml)])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error:") and len(result.stderr.splitlines()) == 1
    assert memory.needs_a_person(toml.parent) is not None


# ---- the Slack address in gex bot status -------------------------------------


def with_slack_file(toml: Path, text: str = ADDRESS + "\n") -> Path:
    path = toml.parent / "secret" / "slack_webhook"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    return path


def slack_address(toml: Path) -> str:
    result = runner.invoke(app, ["bot", "status", str(toml), "--json"])
    return json.loads(result.stdout)["slack_address"]


def test_status_says_what_it_finds_of_the_slack_address_and_never_opens_it(
    toml: Path,
) -> None:
    assert slack_address(toml) == "not set"
    secret = with_slack_file(toml, "")
    assert slack_address(toml) == "not set"
    secret.write_text(ADDRESS + "\n")
    WATCHED.append(str(secret))
    OPENED.clear()
    try:
        assert slack_address(toml) == "set"
        plain = runner.invoke(app, ["bot", "status", str(toml)])
    finally:
        WATCHED.clear()
    assert OPENED == []
    assert "The Slack address secret/slack_webhook: set." in plain.stdout
    assert plain.stdout.splitlines()[-1].startswith("The Slack address")
    assert ADDRESS not in plain.output and "AbCdEf0123" not in plain.output


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read any file")
def test_status_says_a_slack_file_of_mode_000_is_not_for_you_to_read(
    toml: Path,
) -> None:
    secret = with_slack_file(toml)
    secret.chmod(0)
    try:
        assert slack_address(toml) == "not for you to read"
    finally:
        secret.chmod(0o600)


# ---- gex bot tell ------------------------------------------------------------


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> Opener:
    """The opener of the posting is a fake, and no sleep waits."""
    fake = Opener(200)
    monkeypatch.setattr(tell, "make_opener", lambda: fake)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    for name in ("SERVICE_RESULT", "NZGD_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return fake


def a_firing_ended_now(
    toml: Path, did: str = "no build is due: nothing changed", status: int = 0
) -> None:
    ended = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60))
    memory.write(toml.parent, Memory(last_firing=Firing(BEGAN, ended, did, status)))


def posted(opener: Opener) -> str:
    (request,) = opener.requests
    return json.loads(request.data)["text"]  # ty: ignore[invalid-argument-type]


def test_tell_posts_all_is_well(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml)
    result = runner.invoke(
        app, ["bot", "tell", str(toml)], env={"SERVICE_RESULT": "success"}
    )
    assert result.exit_code == 0, result.output
    assert posted(opener).startswith("All is well. ")
    assert ADDRESS not in result.output and len(result.output.splitlines()) == 1


def test_tell_takes_the_key_out_of_the_environment_first(
    toml: Path, opener: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_slack_file(toml)
    seen: dict[str, Any] = {}
    real = tell.run

    def run(*args: Any, **kwargs: Any) -> Any:
        seen["key"] = os.environ.get("NZGD_API_KEY", "unset")
        return real(*args, **kwargs)

    monkeypatch.setattr(tell, "run", run)
    result = runner.invoke(
        app, ["bot", "tell", str(toml)], env={"NZGD_API_KEY": SECRET}
    )
    assert result.exit_code == 0 and seen["key"] == "unset"
    assert SECRET not in result.output


def test_tell_reads_the_service_result_of_systemd(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    result = runner.invoke(
        app, ["bot", "tell", str(toml)], env={"SERVICE_RESULT": "exit-code"}
    )
    assert result.exit_code == 0
    assert posted(opener) == ROW_3


def test_tell_with_nothing_to_tell_posts_nothing(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0 and opener.requests == []
    assert len(result.output.splitlines()) == 1


def test_tell_with_a_note_posts_the_reason_and_not_the_words(
    toml: Path, opener: Opener
) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml, "needs_a_person: x", 1)
    memory.ask_for_a_person(toml.parent, NOTE)
    assert runner.invoke(app, ["bot", "tell", str(toml)]).exit_code == 0
    text = posted(opener)
    assert text.startswith(
        "The bot needs a person: the upload of a version failed 2 times"
    )
    assert "made-up refusal" not in text
    assert text.endswith("docs/the-bot.md#the-upload-failed-twice|What to do>")


def test_tell_writes_no_file_takes_no_lock_and_starts_no_child(
    toml: Path, opener: Opener
) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml)
    memory.ask_for_a_person(toml.parent, NOTE)
    before = snapshot(toml.parent)
    with locks.hold(toml.parent / "lock", shared=False, holder="a firing"):
        result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0 and len(opener.requests) == 1
    after = {k: v for k, v in snapshot(toml.parent).items() if k != "lock"}
    assert after == {k: v for k, v in before.items() if k != "lock"}


def test_tell_without_an_address_posts_nothing_and_ends_with_0(
    toml: Path, opener: Opener
) -> None:
    a_firing_ended_now(toml)
    result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0 and opener.requests == []
    assert "slack_webhook" in result.output and len(result.output.splitlines()) == 1


def test_tell_test_posts_the_test_message(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 0, result.output
    assert posted(opener) == (
        "A test message from the bot of geotech_extract: the messages work."
    )


def test_tell_test_fails_with_status_1_and_one_line(toml: Path, opener: Opener) -> None:
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 1 and opener.requests == []
    assert result.stderr.startswith("Error:") and len(result.stderr.splitlines()) == 1
    with_slack_file(toml)
    opener.script = [404]
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error:") and "404" in result.stderr
    assert ADDRESS not in result.output


def test_tell_ends_with_0_when_slack_refuses(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml)
    opener.script = [urllib.error.URLError(f"made up {ADDRESS}")]
    result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0
    assert len(opener.requests) == 3
    assert result.stderr.startswith("Error:") and "URLError" in result.stderr
    assert ADDRESS not in result.output and "AbCdEf0123" not in result.output


def test_tell_says_row_1_for_a_memory_or_settings_that_cannot_be_read(
    toml: Path, opener: Opener
) -> None:
    with_slack_file(toml)
    (toml.parent / "state.json").write_text("not json")
    assert runner.invoke(app, ["bot", "tell", str(toml)]).exit_code == 0
    assert posted(opener) == ROW_1
    toml.write_text("surprise = 1\n")
    opener.requests.clear()
    assert runner.invoke(app, ["bot", "tell", str(toml)]).exit_code == 0
    assert posted(opener) == ROW_1


def test_tell_ends_with_0_whatever_goes_wrong_inside(
    toml: Path, opener: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"made up, with {ADDRESS} in it")

    monkeypatch.setattr(tell, "choose", broken)
    result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0
    assert "RuntimeError" in result.output and ADDRESS not in result.output
    assert runner.invoke(app, ["bot", "tell", str(toml), "--test"]).exit_code == 0
    monkeypatch.setattr(tell, "send", broken)
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 1 and ADDRESS not in result.output


@pytest.mark.parametrize("failure", [BrokenPipeError, ValueError, OSError])
def test_tell_ends_with_0_when_standard_output_is_closed(
    toml: Path,
    opener: Opener,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[Exception],
) -> None:
    with_slack_file(toml)
    a_firing_ended_now(toml)

    def closed(*args: Any, **kwargs: Any) -> None:
        raise failure("made up: the stream is closed")

    monkeypatch.setattr("geotech_extract.cli.say", closed)
    monkeypatch.setattr("geotech_extract.cli.typer.echo", closed)
    result = runner.invoke(app, ["bot", "tell", str(toml)])
    assert result.exit_code == 0 and len(opener.requests) == 1


def test_tell_takes_no_lock_that_stops_a_firing(toml: Path, opener: Opener) -> None:
    with_slack_file(toml)
    assert runner.invoke(app, ["bot", "tell", str(toml)]).exit_code == 0
    with locks.hold(toml.parent / "lock", shared=False, holder="gex bot run"):
        pass


def test_tell_never_opens_a_file_it_does_not_need(toml: Path, opener: Opener) -> None:
    key_file = with_key_file(toml)
    with_slack_file(toml)
    WATCHED.append(str(key_file))
    OPENED.clear()
    try:
        assert runner.invoke(app, ["bot", "tell", str(toml)]).exit_code == 0
    finally:
        WATCHED.clear()
    assert OPENED == []


def test_tell_test_names_the_people_of_the_file_slack_mention(
    toml: Path, opener: Opener
) -> None:
    with_slack_file(toml)
    (toml.parent / "slack_mention").write_text("# made up\nU0123ABCD\n")
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 0, result.output
    assert posted(opener) == (
        f"{tell.TEST_TEXT} When the bot needs a person, its message names <@U0123ABCD>."
    )
    (toml.parent / "slack_mention").write_text("a word\n")
    opener.requests.clear()
    result = runner.invoke(app, ["bot", "tell", str(toml), "--test"])
    assert result.exit_code == 1 and opener.requests == []
    assert result.stderr.startswith("Error:")
