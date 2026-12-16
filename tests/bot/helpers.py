"""What the tests of the bot share: the commands of the bot on a made-up site.

``InProcess`` gives the real steps of a build through typer's ``CliRunner``,
in this process, on the made-up site of ``tests/bot/site.py``. A test
scripts what ``git``, ``uv`` and ``gex --version`` say, and can make a named
step fail. ``tests/bot/test_build.py`` and ``tests/bot/test_firing.py`` build
on it.
"""

import contextlib
import json
import subprocess
import sys
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from geotech_extract import provenance
from geotech_extract.bot.commands import REFUSED_OPTIONS, STEPS, errors_in
from geotech_extract.bot.settings import BotSettings, Limits, Storage
from geotech_extract.cli import app
from geotech_extract.sync.status import status_or_error
from geotech_extract.times import utc_text
from tests.bot import site

FILES = (
    "curated.db",
    "site_context.db",
    "vs30_estimates.db",
    "combined.db",
    "combined_with_vs30.db",
)
TODAY = "2026-12-17"
CLONE = Path("/made/up/clone")
STATUS = ("git", "-C", str(CLONE), "status", "--porcelain")
DESCRIBE = ("git", "-C", str(CLONE), "describe", "--tags", "--exact-match")
SYNC_CHECK = (
    "uv",
    "--directory",
    str(CLONE),
    "sync",
    "--check",
    "--frozen",
    "--all-extras",
    "--dev",
)
LAST_UPLOAD = utc_text(site.FIRST_RUN)
LIMITS = Limits()
COMMIT = "5" * 40
"""The commit that the builds of this module say they were made by."""


@dataclass
class InProcess:
    """The commands of the bot: the real steps, in this process, on a made-up site.

    Attributes
    ----------
    dry : bool
        Record a step and give 0, and run nothing.
    fail : dict[str, str]
        Steps that fail, each with the text it printed. They run nothing.
    outside_answers : dict[tuple[str, ...], tuple[int, str]]
        What ``outside`` answers to a line. Every line of a good clone is there.
    version : tuple[int, str]
        What ``gex --version`` answers.
    scripted : Callable or None
        Called first by ``output`` with the name and arguments; an answer
        (not None) is used instead of running the command.
    sync_workspace : Path or None
        The workspace of the made-up sync, for ``status``.
    """

    dry: bool = False
    fail: dict[str, str] = field(default_factory=dict)
    outside_answers: dict[tuple[str, ...], tuple[int, str]] = field(
        default_factory=lambda: {
            STATUS: (0, ""),
            DESCRIBE: (0, "v1.0.0\n"),
            SYNC_CHECK: (0, ""),
        }
    )
    version: tuple[int, str] = (0, "1.0.0\n")
    scripted: Callable[..., tuple[int, str] | None] | None = None
    sync_workspace: Path | None = None
    steps: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    outside_calls: list[tuple[str, ...]] = field(default_factory=list)
    _text: str = ""
    told_to_stop: bool = False

    def status(self) -> dict[str, Any]:
        assert self.sync_workspace is not None
        result = CliRunner().invoke(
            app, ["sync", "status", str(self.sync_workspace), "--json"]
        )

        return json.loads(result.stdout)

    def sync_run(self) -> int:
        raise AssertionError("no test starts a real sync through the commands")

    def step(self, name: str, workspace: Path, *options: str) -> int:
        assert name in STEPS
        assert not set(REFUSED_OPTIONS) & set(options)
        self.steps.append((name, options))
        if name in self.fail:
            self._text = self.fail[name]
            return 3
        if self.dry:
            self._text = ""
            return 0
        result = CliRunner().invoke(app, [name, str(workspace), *options])
        self._text = result.output
        return result.exit_code

    def output(self, name: str, *arguments: str) -> tuple[int, str]:
        if name == "--version":
            return self.version
        if self.scripted is not None:
            answer = self.scripted(name, *arguments)
            if answer is not None:
                return answer
        result = CliRunner().invoke(app, [name, *arguments])
        return result.exit_code, result.stdout

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        line = (program, *arguments)
        self.outside_calls.append(line)
        return self.outside_answers.get(line, (127, ""))

    def errors_of_last_child(self) -> tuple[str, ...]:
        return errors_in(self._text)

    def free_bytes(self, folder: Path) -> int:
        return 10**12

    def now(self) -> float:
        return site.DAY_AFTER

    def sleep(self, seconds: float) -> None:
        pass


def settings_in(folder: Path, last: Path, sync: Path | None = None) -> BotSettings:
    return BotSettings(
        folder=folder / "bot",
        sync_workspace=sync or folder / "workspace",
        builds=folder / "builds",
        last_build_by_hand=last,
        registry_copies=folder / "copies",
        limits=LIMITS,
        storage=None,
    )


@contextlib.contextmanager
def clean_commit() -> Generator[None]:
    """Let every build in the block be made by the one clean commit ``COMMIT``.

    The tree of a test run may hold changes that are not committed, and then
    the databases would not all name the same commit. In the bot's own clone
    the check of the code has made sure that the tree is clean.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(provenance, "code_commit", lambda root=None: COMMIT)
        yield


@dataclass
class Fired(InProcess):
    """The commands of whole firings on a made-up site, with a clock of their own.

    ``sync_run`` gives a run of the sync on the made-up NZGD at the clock's
    time; ``status`` reads the made-up sync in this process; ``sleep`` moves
    the clock and waits for nothing. Every call that can start a child is
    written to ``calls``. A program that is not ``git`` or ``uv`` (the made-up
    ``rclone``) is started as a real child.

    Attributes
    ----------
    the_site : site.Site or None
        The made-up site.
    clock : float
        The time now.
    calls : list[tuple[str, ...]]
        Each call: its kind (``status``, ``sync_run``, ``step``, ``output``,
        ``outside``, ``sleep``) and what it was given.
    stop_at : int or None
        After this call (counted from 1, a sleep too) the bot is told to stop.
    stop_after_step : str or None
        After this step of a build the bot is told to stop.
    stop_after_rclone : int or None
        After this call of the made-up ``rclone`` (from 1) the bot is told to stop.
    kill_when : Callable or None
        Called with each call as it begins. Where it says True, the bot is told
        to stop during that call: the call does not run and gives what a child
        that a signal ended gives (status 143, or the error object of
        ``RealCommands.status``). Every later call gives it too.
    free_for : dict[Path, int]
        The free bytes of the disk of a folder; a folder that is not here has plenty.
    edit_status : Callable or None
        Called with each status read, which it may change.
    on_sync_run : Callable or None
        Called when a sync run is given, before it begins.
    on_sleep : Callable or None
        Called when the bot sleeps, before the clock moves.
    """

    the_site: site.Site | None = None
    clock: float = site.DAY_AFTER
    calls: list[tuple[str, ...]] = field(default_factory=list)
    stop_at: int | None = None
    stop_after_step: str | None = None
    stop_after_rclone: int | None = None
    kill_when: Callable[[tuple[str, ...]], bool] | None = None
    free_for: dict[Path, int] = field(default_factory=dict)
    edit_status: Callable[[dict[str, Any]], None] | None = None
    on_sync_run: Callable[[], None] | None = None
    on_sleep: Callable[[], None] | None = None
    _rclone_calls: int = 0

    def _call(self, *call: str) -> None:
        self.calls.append(call)
        if self.kill_when is not None and self.kill_when(call):
            self.told_to_stop = True

    def _after(self) -> None:
        if self.stop_at is not None and len(self.calls) >= self.stop_at:
            self.told_to_stop = True

    def kinds(self) -> list[str]:
        """The kinds of the calls so far, in order."""
        return [call[0] for call in self.calls]

    def status(self) -> dict[str, Any]:
        assert self.the_site is not None
        self._call("status")
        self._text = ""
        if self.told_to_stop:
            return {
                "format": None,
                "error": {
                    "kind": "told_to_stop",
                    "words": "The bot was told to stop, so it did not ask.",
                },
            }
        found = status_or_error(
            self.the_site.sync, self.the_site.config, now=self.clock
        )
        if self.edit_status is not None:
            self.edit_status(found)
        self._after()
        return found

    def sync_run(self) -> int:
        assert self.the_site is not None
        self._call("sync_run")
        self._text = ""
        if self.on_sync_run is not None:
            self.on_sync_run()
        code = 128 + 15 if self.told_to_stop else self.the_site.run_once(self.clock)
        self._after()
        return code

    def step(self, name: str, workspace: Path, *options: str) -> int:
        self._call("step", name, *options)
        if self.told_to_stop:
            self._text = ""
            return 128 + 15
        code = super().step(name, workspace, *options)
        if name == self.stop_after_step:
            self.told_to_stop = True
        self._after()
        return code

    def output(self, name: str, *arguments: str) -> tuple[int, str]:
        self._call("output", name, *arguments)
        if self.told_to_stop:
            return 128 + 15, ""
        answer = super().output(name, *arguments)
        self._after()
        return answer

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        self._call("outside", program, *arguments)
        if self.told_to_stop:
            return 128 + 15, ""
        if program in ("git", "uv"):
            answer = super().outside(program, *arguments)
        else:
            self._rclone_calls += 1
            done = subprocess.run(
                [program, *arguments], capture_output=True, text=True, check=False
            )
            answer = done.returncode, done.stdout
            if self.stop_after_rclone == self._rclone_calls:
                self.told_to_stop = True
        self._after()
        return answer

    def free_bytes(self, folder: Path) -> int:
        return self.free_for.get(folder, 10**12)

    def now(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self._call("sleep", str(seconds))
        if self.on_sleep is not None:
            self.on_sleep()
        self.clock += seconds
        self._after()


def made_up_storage(world: Path, program: Path, files: tuple[str, ...]) -> Storage:
    """Make the made-up ``rclone`` that works on ``world``, and a storage that names it.

    Parameters
    ----------
    world : Path
        The folder that stands for the storage (it holds ``versions/``). The
        test sets ``FAKE_RCLONE_ROOT`` to it.
    program : Path
        Where the executable file of the made-up ``rclone`` is written.
    files : tuple[str, ...]
        The databases that go up.

    Returns
    -------
    Storage
        The storage.
    """
    root = Path(__file__).resolve().parents[2]
    (world / "versions").mkdir(parents=True, exist_ok=True)
    program.write_text(
        f"#!{sys.executable}\n"
        f"import sys\nsys.path.insert(0, {str(root)!r})\n"
        "from tests.bot import fake_rclone\nfake_rclone.main()\n"
    )
    program.chmod(0o755)
    return Storage(
        rclone=str(program),
        rclone_config=None,
        versions="made-up:versions",
        files=files,
    )
