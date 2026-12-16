"""The commands the bot gives: who gets the key, the log, and stopping."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.bot import commands
from geotech_extract.bot.settings import BotSettings, Limits

KEY = "made-up-key"
ROOT = Path(__file__).resolve().parents[2]

FAKE_GEX = """
import json, os, signal, sys, time

args = sys.argv[1:]
record = os.environ.get("FAKE_RECORD")
if record:
    with open(record, "a") as handle:
        handle.write(json.dumps({
            "args": args,
            "names": sorted(os.environ),
            "key": os.environ.get("NZGD_API_KEY"),
        }) + "\\n")
if args[:2] == ["sync", "status"]:
    mode = os.environ.get("FAKE_STATUS", "ok")
    if mode == "ok":
        print(json.dumps({"format": 1, "state": "idle"}))
    elif mode == "error":
        print(json.dumps({"format": 1, "error": {"kind": "other", "words": "x"}}))
        sys.exit(1)
    else:
        print("this is not json, secret words")
    print("to standard error", file=sys.stderr)
    sys.exit(0)
if args and args[0] == "slow":
    def on_term(signum, frame):
        with open(args[1], "w") as handle:
            handle.write(str(signum))
        sys.exit(7)
    signal.signal(signal.SIGTERM, on_term)
    open(args[2], "w").close()
    time.sleep(30)
    sys.exit(0)
if args and args[0] == "noisy":
    print("Error: not in the first child", file=sys.stderr)
    print("WARNING a library names secret_name.pdf", file=sys.stderr)
    print("Error: the refusal", file=sys.stderr)
    if len(args) > 1:
        print("Traceback (most recent call last):", file=sys.stderr)
        print('  File "x.py", line 3, in <module>', file=sys.stderr)
        print("    open('secret_name.pdf')", file=sys.stderr)
        print("geotech_extract.config.ConfigError: names secret_name.pdf", file=sys.stderr)
        print("WARNING after the traceback", file=sys.stderr)
    sys.exit(1)
print("out line", args)
print("err line", args, file=sys.stderr)
sys.exit(3 if "fail" in args else 0)
"""


@pytest.fixture
def fake(tmp_path: Path) -> Path:
    script = tmp_path / "fake_gex.py"
    script.write_text(FAKE_GEX)
    return script


@pytest.fixture
def settings(tmp_path: Path) -> BotSettings:
    return BotSettings(
        folder=tmp_path / "bot",
        sync_workspace=tmp_path / "sync",
        builds=tmp_path / "builds",
        last_build_by_hand=tmp_path / "hand",
        registry_copies=tmp_path / "copies",
        limits=Limits(),
        storage=None,
    )


@pytest.fixture
def record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "record.jsonl"
    monkeypatch.setenv("FAKE_RECORD", str(path))
    return path


def make(
    settings: BotSettings, fake: Path, tmp_path: Path, key: str | None = KEY
) -> commands.RealCommands:
    log = tmp_path / "logs" / "firing.log"
    log.parent.mkdir(exist_ok=True)
    return commands.RealCommands(
        settings, key=key, log=log, gex=[sys.executable, str(fake)]
    )


def lines(record: Path) -> list[dict]:
    return [json.loads(line) for line in record.read_text().splitlines()]


def test_only_the_sync_run_is_given_the_key(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.sync_run() == 0
    assert bot.step("index", tmp_path / "w") == 0
    assert bot.output("--version") == (0, "out line ['--version']\n")
    assert bot.outside(sys.executable, str(fake), "x")[0] == 0
    got = lines(record)
    assert got[0]["args"] == ["sync", "run", str(settings.sync_workspace)]
    assert got[0]["key"] == KEY
    assert [entry["key"] for entry in got[1:]] == [None, None, None]
    assert all("NZGD_API_KEY" not in entry["names"] for entry in got[1:])


def test_no_step_is_given_the_key_on_a_second_try(
    settings: BotSettings,
    fake: Path,
    tmp_path: Path,
    record: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("nzgd_api_key", "other-made-up-key")
    monkeypatch.setenv("NZGD_API_KEY", "third-made-up-key")
    bot = make(settings, fake, tmp_path)
    for _ in range(2):
        bot.sync_run()
        bot.step("extract", tmp_path / "w")
    got = lines(record)
    assert [entry["key"] for entry in got] == [KEY, None, KEY, None]
    for entry in got:
        assert [n for n in entry["names"] if n.upper() == "NZGD_API_KEY"] == (
            ["NZGD_API_KEY"] if entry["key"] else []
        )


def test_the_sync_run_without_a_key_gets_none(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path, key=None)
    bot.sync_run()
    assert lines(record)[0]["key"] is None


def test_the_key_is_not_in_the_repr(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert KEY not in repr(bot)
    assert bot._key == KEY
    assert KEY not in "".join(str(v) for v in vars(bot).values() if v is not bot._key)


def test_take_the_key_leaves_none_in_the_environment() -> None:
    environ = {"NZGD_API_KEY": KEY, "PATH": "/bin"}
    assert commands.take_the_key(environ) == KEY
    assert environ == {"PATH": "/bin"}
    assert commands.take_the_key(environ) is None


def test_take_the_key_removes_the_key_under_every_letter_case() -> None:
    """``provenance`` starts ``git`` with the bot's own environment."""
    environ = {
        "NZGD_API_KEY": KEY,
        "nzgd_api_key": "second",
        "Nzgd_Api_Key": "third",
        "PATH": "/bin",
    }
    assert commands.take_the_key(environ) == KEY
    assert environ == {"PATH": "/bin"}
    only_lower = {"nzgd_api_key": "second", "PATH": "/bin"}
    assert commands.take_the_key(only_lower) is None
    assert only_lower == {"PATH": "/bin"}


def test_a_step_outside_the_list_is_refused(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    for name in ("sync", "compare", "bogus", ""):
        with pytest.raises(ValueError):
            bot.step(name, tmp_path)
    assert not record.exists()
    for name in commands.STEPS:
        assert bot.step(name, tmp_path) == 0


def test_each_dangerous_option_is_refused(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert len(commands.REFUSED_OPTIONS) == 4
    for option in commands.REFUSED_OPTIONS:
        for given in (option, option + "=1"):
            with pytest.raises(ValueError):
                bot.step("build-db", tmp_path, "--fine", given)
    assert not record.exists()
    assert bot.step("build-db", tmp_path, "--fine-option") == 0


def test_the_log_gets_each_childs_lines(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    bot.step("index", tmp_path / "w", "--x")
    code, text = bot.output("compare", "a")
    assert code == 0
    assert text == "out line ['compare', 'a']\n"
    bot.outside("no-such-program-here", "q")
    log = (tmp_path / "logs" / "firing.log").read_text()
    assert log.count("--- ") >= 3
    assert f"index {tmp_path / 'w'} --x ---" in log
    assert "out line ['index'" in log
    assert "err line ['index'" in log
    assert "out line ['compare', 'a']" in log
    assert "err line ['compare', 'a']" in log
    assert "no-such-program-here" in log
    assert KEY not in log


def test_a_program_that_is_not_there_gives_127(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.outside("no-such-program-here") == (127, "")


def test_status_gives_the_json_of_the_child(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.status() == {"format": 1, "state": "idle"}
    entry = lines(record)[0]
    assert entry["args"] == ["sync", "status", str(settings.sync_workspace), "--json"]
    assert entry["key"] is None
    assert "to standard error" in (tmp_path / "logs" / "firing.log").read_text()


def test_status_gives_the_error_object_when_the_child_exits_1(
    settings: BotSettings, fake: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_STATUS", "error")
    got = make(settings, fake, tmp_path).status()
    assert got["error"]["kind"] == "other"


def test_status_that_is_not_json_says_so_without_the_output(
    settings: BotSettings, fake: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_STATUS", "text")
    got = make(settings, fake, tmp_path).status()
    assert got["format"] is None
    assert got["error"]["kind"] == "not_json"
    assert "secret words" not in got["error"]["words"]
    assert got["error"]["words"]


def test_free_bytes_and_now(settings: BotSettings, fake: Path, tmp_path: Path) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.free_bytes(tmp_path) > 0
    assert abs(bot.now() - time.time()) < 5


def test_sleep_returns_at_once_when_told_to_stop(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    bot.stop(signal.SIGTERM)
    assert bot.told_to_stop is True
    start = time.monotonic()
    bot.sleep(10)
    assert time.monotonic() - start < 1


def test_sleep_returns_early_when_told_to_stop_while_it_sleeps(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.told_to_stop is False
    timer = threading.Timer(0.2, bot.stop, args=(signal.SIGTERM,))
    timer.start()
    start = time.monotonic()
    bot.sleep(10)
    timer.join()
    assert time.monotonic() - start < 3
    bot.sleep(0)


def test_a_sigterm_reaches_the_child_and_the_bot_waits_for_it(
    settings: BotSettings, fake: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen"
    started = tmp_path / "started"
    bot = make(settings, fake, tmp_path)
    result: list[int] = []
    before = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGINT)}
    # `slow` is the first argument: `step` would refuse it, so use `output`.
    thread = threading.Thread(
        target=lambda: result.append(bot.output("slow", str(seen), str(started))[0])
    )
    try:
        with commands.handling_signals(bot):
            thread.start()
            deadline = time.monotonic() + 20
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert started.exists()
            os.kill(os.getpid(), signal.SIGTERM)
            thread.join(20)
    finally:
        thread.join(1)
    assert result == [7]
    assert seen.read_text() == str(int(signal.SIGTERM))
    assert bot.told_to_stop is True
    for number, handler in before.items():
        assert signal.getsignal(number) == handler


def test_handling_signals_keeps_an_ignored_signal_ignored(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    old_hup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    old_term = signal.getsignal(signal.SIGTERM)
    try:
        with commands.handling_signals(bot):
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) != old_term
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) == old_term
    finally:
        signal.signal(signal.SIGHUP, old_hup)


def test_a_call_after_a_stop_starts_no_child(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    bot.stop(signal.SIGTERM)
    code = 128 + int(signal.SIGTERM)
    assert bot.sync_run() == code
    assert bot.step("index", tmp_path) == code
    assert bot.output("compare", "a") == (code, "")
    assert bot.outside(sys.executable, "-c", "pass") == (code, "")
    got = bot.status()
    assert got["format"] is None
    assert got["error"]["kind"] == "told_to_stop"
    assert not record.exists()
    assert (tmp_path / "logs" / "firing.log").read_text().count("told to stop") == 5


def test_a_stop_while_a_child_is_being_started_reaches_the_child(
    settings: BotSettings,
    fake: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = make(settings, fake, tmp_path)
    real = subprocess.Popen
    made: list[subprocess.Popen] = []

    def popen_then_stop(*args: Any, **kwargs: Any) -> subprocess.Popen:
        child = real(*args, **kwargs)
        made.append(child)
        bot.stop(signal.SIGTERM)  # the child is not yet stored by the bot
        return child

    monkeypatch.setattr(commands.subprocess, "Popen", popen_then_stop)
    seen = tmp_path / "seen"
    started = tmp_path / "started"
    try:
        result = bot.output("slow", str(seen), str(started))
    finally:
        for child in made:
            if child.poll() is None:
                child.kill()
                child.wait()
    # The child may get the signal before it sets its handler: then SIGTERM
    # ends it (-15). Either way it did not run to the end (30 seconds).
    assert result[0] in (7, -int(signal.SIGTERM))
    if result[0] == 7:
        assert seen.read_text() == str(int(signal.SIGTERM))


def test_a_child_is_killed_and_waited_for_when_the_wait_is_interrupted(
    settings: BotSettings,
    fake: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = make(settings, fake, tmp_path)
    made: list[subprocess.Popen] = []

    class Interrupted(subprocess.Popen):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

        def communicate(self, *args: Any, **kwargs: Any) -> Any:
            raise KeyboardInterrupt

    monkeypatch.setattr(commands.subprocess, "Popen", Interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            bot.output("slow", str(tmp_path / "s"), str(tmp_path / "t"))
        assert made[0].returncode is not None
    finally:
        for child in made:
            if child.poll() is None:
                child.kill()
                child.wait()


def test_output_refuses_each_dangerous_option_and_each_step_name(
    settings: BotSettings, fake: Path, tmp_path: Path, record: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    for option in commands.REFUSED_OPTIONS:
        for given in (option, option + "=1"):
            with pytest.raises(ValueError):
                bot.output("compare", "a", given)
    for name in commands.STEPS:
        with pytest.raises(ValueError):
            bot.output(name, str(tmp_path))
    assert not record.exists()
    assert bot.outside(sys.executable, "-c", "pass", commands.REFUSED_OPTIONS[0]) == (
        0,
        "",
    )


def test_sleep_ends_within_a_slice_of_a_stop(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    bot.stop(signal.SIGTERM)
    start = time.monotonic()
    bot.sleep(5)
    assert time.monotonic() - start < 0.3
    other = make(settings, fake, tmp_path)
    timer = threading.Timer(0.3, other.stop, args=(signal.SIGTERM,))
    timer.start()
    start = time.monotonic()
    other.sleep(5)
    timer.join()
    assert time.monotonic() - start < 0.3 + 0.5


def test_the_handlers_are_put_back_when_the_block_raises(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    before = {n: signal.getsignal(n) for n in commands._SIGNALS}
    with pytest.raises(RuntimeError), commands.handling_signals(bot):
        raise RuntimeError
    assert {n: signal.getsignal(n) for n in commands._SIGNALS} == before


def test_the_bots_code_names_no_dangerous_option() -> None:
    folder = ROOT / "geotech_extract" / "bot"
    for option in commands.REFUSED_OPTIONS:
        for path in sorted(folder.rglob("*.py")):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if option in line:
                    assert path.name == "commands.py", (path.name, number)
        in_commands = [
            line
            for line in (folder / "commands.py").read_text().splitlines()
            if option in line
        ]
        assert len(in_commands) == 1
    # ... and only on the lines of the constant.
    text = (folder / "commands.py").read_text()
    start = text.index("\nREFUSED_OPTIONS")
    end = text.index(")", start)
    block = text[start:end]
    for option in commands.REFUSED_OPTIONS:
        assert option in block


def test_no_errors_are_given_when_no_child_ran(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.errors_of_last_child() == ()


def test_only_the_error_lines_of_the_last_child_are_given(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.output("noisy")[0] == 1
    assert bot.errors_of_last_child() == (
        "Error: not in the first child",
        "Error: the refusal",
    )
    assert bot.step("index", tmp_path / "w") == 0
    assert bot.errors_of_last_child() == ()
    assert bot.output("noisy")[0] == 1
    assert len(bot.errors_of_last_child()) == 2


def test_a_traceback_is_given_as_its_class_only(
    settings: BotSettings, fake: Path, tmp_path: Path
) -> None:
    bot = make(settings, fake, tmp_path)
    assert bot.output("noisy", "tb")[0] == 1
    assert bot.errors_of_last_child() == (
        "Error: not in the first child",
        "Error: the refusal",
        "a Traceback: see the log (geotech_extract.config.ConfigError)",
    )
    assert "secret_name" not in "".join(bot.errors_of_last_child())


def test_a_traceback_with_no_class_line_is_given_without_a_class(
    settings: BotSettings, tmp_path: Path
) -> None:
    script = tmp_path / "tb.py"
    script.write_text(
        "import sys\n"
        "print('Traceback (most recent call last):', file=sys.stderr)\n"
        "print('  File \"x\", line 1', file=sys.stderr)\n"
        "sys.exit(1)\n"
    )
    bot = make(settings, script, tmp_path)
    bot.step("index", tmp_path / "w")
    assert bot.errors_of_last_child() == ("a Traceback: see the log",)


def _said(text: str) -> tuple[str, ...]:
    return commands.errors_in(text)


@pytest.mark.parametrize(
    "text",
    [
        # A message of two lines that ends in a file's name.
        (
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1\n'
            "ValueError: could not read\n"
            "CPT_4.xlsx\n"
        ),
        # A continuation line of the message, with a capital letter and a class's ending.
        (
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1\n'
            "ValueError: could not read\n"
            "SampleError\n"
        ),
        # A note line after a traceback that has no class line of its own.
        (
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1\n'
            "CPT_4.xlsx: while reading\n"
        ),
        # A progress bar after the traceback.
        (
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1\n'
            "cpt: 100%|####| 4/4\n"
        ),
    ],
)
def test_a_file_name_is_never_the_class_of_a_traceback(
    tmp_path: Path, text: str
) -> None:
    (said,) = _said(text)
    assert "CPT_4" not in said
    assert "cpt" not in said
    assert said in (
        "a Traceback: see the log",
        "a Traceback: see the log (ValueError)",
    )


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("ValueError: x", "ValueError"),
        ("geotech_extract.config.ConfigError: x", "geotech_extract.config.ConfigError"),
        ("sqlite3.OperationalError: x", "sqlite3.OperationalError"),
        ("KeyboardInterrupt", "KeyboardInterrupt"),
        (
            "geotech_extract.errors.PipelineError: x",
            "geotech_extract.errors.PipelineError",
        ),
        ("SystemExit: 1", "SystemExit"),
        (
            "geotech_extract.sync.errors.SyncStop: x",
            "geotech_extract.sync.errors.SyncStop",
        ),
        ("RuntimeWarning: x", "RuntimeWarning"),
        ("Sample", None),
        ("SAMPLE.PDF", None),
        ("Sample.Report", None),
        ("CPT_4.xlsx: x", None),
        ("some words here", None),
    ],
)
def test_the_class_is_read_from_the_first_line_in_column_0(
    tmp_path: Path, line: str, name: str | None
) -> None:
    (said,) = _said(f"Traceback (most recent call last):\n  File x\n{line}\n")
    assert said == "a Traceback: see the log" + (f" ({name})" if name else "")
