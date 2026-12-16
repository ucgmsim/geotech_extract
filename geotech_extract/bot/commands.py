"""The commands the bot gives, and the one rule about the API key.

Every command that the bot gives to the world goes through this module: a
``gex`` command, ``rclone``, ``git``, the clock, the free disk and the
sleep. The bot's logic asks :class:`Commands`; only :class:`RealCommands`
starts child processes. A test gives the logic another form of it.

The rule: only the sync run gets the API key of NZGD. The steps of a build
read files that anyone can upload to NZGD, with libraries for PDF and
spreadsheets. So every child has an environment without the key, and only
:meth:`RealCommands.sync_run` adds it. This guards against a leak by chance
(a step that logs its environment, a crash report). It is NOT a wall against
code that a harmful source file might make a step run: that code runs as the
bot's account, which can read the key file. The steps cannot be given the
options in ``REFUSED_OPTIONS``: a person gives those, never the bot.

When you would change it: a new step of a build is a name in ``STEPS``.
A new kind of command is a new method of :class:`Commands` and of
:class:`RealCommands`. Do not let any other method add the key.
"""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Generator, MutableMapping, Sequence
from pathlib import Path
from types import FrameType
from typing import Any, Protocol

from geotech_extract.bot.settings import BotSettings
from geotech_extract.sync.common import KEY_VARIABLE
from geotech_extract.times import utc_text

STEPS = (
    "init",
    "index",
    "extract",
    "build-db",
    "curate",
    "summary",
    "vs30",
    "combine",
)
"""The ``gex`` commands that the bot may give as a step of a build."""

REFUSED_OPTIONS = (
    "--allow-large-plan",
    "--abandon",
    "--first-build",
    "--allow-mass-retirement",
)
"""Options that only a person may give. :meth:`RealCommands.step` refuses them."""

_NOT_THERE = 127
_TRACEBACK = "Traceback (most recent call last):"
# The name of a source file must never be taken for a class, and a file has
# the form of a dotted name (``CPT_4.xlsx``, ``Sample``). So a class is
# accepted only if its last part ends as the names of Python's exceptions do.
_ENDS_AS_AN_EXCEPTION = re.compile(
    r"[A-Z][A-Za-z0-9_]*(?:Error|Exception|Interrupt|Exit|Stop|Warning)"
)
_CLASS_LINE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?::|$)"
)
_SLICE = 0.2
"""The longest wait, in seconds, between two looks at the flag of a stop."""
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def take_the_key(environ: MutableMapping[str, str]) -> str | None:
    """Remove the API key from a mapping of the environment, and give it.

    ``gex bot run`` calls this on ``os.environ`` as its first act, so that
    no later child can inherit the key by chance. A name that differs from
    the variable's only by letter case is removed too, so that no child that
    starts with this environment (``git`` of ``provenance``, for one) finds
    the key under it.

    Parameters
    ----------
    environ : MutableMapping[str, str]
        The environment. It loses the variable of the key, under every
        letter case.

    Returns
    -------
    str or None
        The value of the exact name ``NZGD_API_KEY``, or None if it was not
        set under that name.
    """
    key = environ.pop(KEY_VARIABLE, None)
    for name in [name for name in environ if name.upper() == KEY_VARIABLE]:
        del environ[name]
    return key


def errors_in(text: str) -> tuple[str, ...]:
    """Pick from the log of one child the words that are safe to tell.

    A log can hold the warning of a library with the name of a source file,
    so nothing but the package's own refusals is taken from it.

    Parameters
    ----------
    text : str
        The log of one child.

    Returns
    -------
    tuple[str, ...]
        Each line that begins ``Error:``, in order. If a line begins with
        ``Traceback (most recent call last):``, one more item, ``a
        Traceback: see the log (<class>)``, where ``<class>`` is the name
        before the first ``:`` of the first line in column 0 after the last
        header, if that is a dotted Python name whose last part ends with
        ``Error``, ``Exception``, ``Interrupt``, ``Exit``, ``Stop`` or
        ``Warning`` (``ValueError``). Otherwise the item is ``a
        Traceback: see the log``, with no class.
    """
    lines = text.splitlines()
    found = [line for line in lines if line.startswith("Error:")]
    starts = [
        number for number, line in enumerate(lines) if line.startswith(_TRACEBACK)
    ]
    if starts:
        # Only the first line in column 0 after the header can be the
        # exception line; a later line may be a note or a file's name.
        name = None
        for line in lines[starts[-1] + 1 :]:
            if line[:1] in ("", " ", "\t"):
                continue
            match = _CLASS_LINE.match(line)
            if match and _ENDS_AS_AN_EXCEPTION.fullmatch(
                match.group(1).rsplit(".", 1)[-1]
            ):
                name = match.group(1)
            break
        found.append(
            f"a Traceback: see the log ({name})" if name else "a Traceback: see the log"
        )
    return tuple(found)


class Commands(Protocol):
    """What the bot's logic may ask of the world."""

    @property
    def told_to_stop(self) -> bool:
        """Whether the bot was told to stop (SIGTERM, SIGINT or SIGHUP).

        Returns
        -------
        bool
            True once told.
        """
        ...

    def status(self) -> dict[str, Any]:
        """Give the status of the sync, as ``gex sync status --json`` prints it.

        Returns
        -------
        dict[str, Any]
            The JSON object.
        """
        ...

    def sync_run(self) -> int:
        """Run ``gex sync run``, the only command that gets the key.

        Returns
        -------
        int
            The exit status.
        """
        ...

    def step(self, name: str, workspace: Path, *options: str) -> int:
        """Run one step of a build.

        Parameters
        ----------
        name : str
            A name in ``STEPS``.
        workspace : Path
            The workspace of the build.
        *options : str
            Options for the step.

        Returns
        -------
        int
            The exit status.
        """
        ...

    def output(self, name: str, *arguments: str) -> tuple[int, str]:
        """Run a ``gex`` command.

        Parameters
        ----------
        name : str
            The command, for example ``compare``.
        *arguments : str
            Its arguments.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output.
        """
        ...

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        """Run another program.

        Parameters
        ----------
        program : str
            The program, for example ``rclone``.
        *arguments : str
            Its arguments.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output.
        """
        ...

    def errors_of_last_child(self) -> tuple[str, ...]:
        """Give the words of the last child that may be told to people.

        Returns
        -------
        tuple[str, ...]
            See :func:`errors_in`. Empty if no child ran.
        """
        ...

    def free_bytes(self, folder: Path) -> int:
        """Give the free bytes of the disk that holds a folder.

        Parameters
        ----------
        folder : Path
            A folder on the disk.

        Returns
        -------
        int
            The free bytes.
        """
        ...

    def now(self) -> float:
        """Give the time, in seconds since the epoch.

        Returns
        -------
        float
            The time.
        """
        ...

    def sleep(self, seconds: float) -> None:
        """Wait; return early if the bot is told to stop.

        Parameters
        ----------
        seconds : float
            How long to wait.
        """
        ...


class RealCommands:
    """The commands, started as child processes with no shell.

    Parameters
    ----------
    settings : BotSettings
        The settings of the bot; the workspace of the sync is read from it.
    key : str or None
        The API key. Only :meth:`sync_run` gives it to a child.
    log : Path
        The log file of the firing. Its folder must exist.
    gex : Sequence[str] or None
        The start of every ``gex`` command line. None means this Python
        with ``-m geotech_extract``. A test gives its own script.
    """

    def __init__(
        self,
        settings: BotSettings,
        *,
        key: str | None,
        log: Path,
        gex: Sequence[str] | None = None,
    ) -> None:
        """Keep the settings, the key, the log and the start of a gex line.

        Parameters
        ----------
        settings : BotSettings
            The settings of the bot; the workspace of the sync is read from it.
        key : str or None
            The API key. Only :meth:`sync_run` gives it to a child.
        log : Path
            The log file of the firing. Its folder must exist. Each child adds
            its lines to it.
        gex : Sequence[str] or None
            The start of every ``gex`` command line. None means this Python
            with ``-m geotech_extract``. A test gives its own script.
        """
        self._settings = settings
        self._key = key
        self._log = log
        self._gex = (
            list(gex) if gex is not None else [sys.executable, "-m", "geotech_extract"]
        )
        # No lock and no Event: ``stop`` runs inside a signal handler, in the
        # main thread, and a lock that the interrupted code holds would never
        # be freed. Plain attributes are set and read in one step each.
        self._child: subprocess.Popen[str] | None = None
        self._mark: int | None = None
        self._told = False
        self._signum = 0

    def __repr__(self) -> str:
        """Show the class and the log; never the key.

        Returns
        -------
        str
            The text.
        """
        return f"RealCommands(log={str(self._log)!r})"

    @property
    def told_to_stop(self) -> bool:
        """Whether :meth:`stop` was called.

        Returns
        -------
        bool
            True once told.
        """
        return self._told

    def stop(self, signum: int) -> None:
        """Note that the bot is told to stop, and pass the signal to the child.

        A waiting call goes on waiting for its child and gives its exit
        status as usual: the bot never leaves a child behind.

        Parameters
        ----------
        signum : int
            The signal that came.
        """
        # This may run inside a signal handler. Each line is safe there:
        # it takes no lock and waits for nothing. Setting an attribute is one
        # step. ``send_signal`` only does a non-blocking poll and one
        # ``kill`` call; a child that has ended gives ProcessLookupError.
        # Order matters: first the number, then the flag, then the child is
        # read. ``_start`` stores the child and then reads the flag, so one
        # of the two always sees the other.
        self._signum = signum
        self._told = True
        child = self._child
        if child is not None:
            with contextlib.suppress(ProcessLookupError):
                child.send_signal(signum)

    def status(self) -> dict[str, Any]:
        """Give the status of the sync, read by a child without the key.

        Returns
        -------
        dict[str, Any]
            The JSON object that ``gex sync status --json`` prints, also
            when it exits with 1 (the object then holds ``error``). If the
            output is not one JSON object: an object whose ``error`` has
            the kind ``not_json``.
        """
        argv = self._gex_line(
            "sync", "status", str(self._settings.sync_workspace), "--json"
        )
        code, text = self._start(argv, with_key=False, capture=True)
        if self._told and code == 128 + self._signum and not text:
            return {
                "format": None,
                "error": {
                    "kind": "told_to_stop",
                    "words": "The bot was told to stop, so it did not ask.",
                },
            }
        try:
            found = json.loads(text)
        except ValueError:
            words = "The output of gex sync status was not JSON."
        else:
            if isinstance(found, dict):
                return found
            words = "The output of gex sync status was JSON, but not one object."
        return {"format": None, "error": {"kind": "not_json", "words": words}}

    def sync_run(self) -> int:
        """Run ``gex sync run`` on the sync's workspace, with the key.

        Returns
        -------
        int
            The exit status.
        """
        argv = self._gex_line("sync", "run", str(self._settings.sync_workspace))
        return self._start(argv, with_key=True, capture=False)[0]

    def step(self, name: str, workspace: Path, *options: str) -> int:
        """Run one step of a build, with no key.

        Parameters
        ----------
        name : str
            A name in ``STEPS``.
        workspace : Path
            The workspace of the build.
        *options : str
            Options for the step.

        Returns
        -------
        int
            The exit status.

        Raises
        ------
        ValueError
            If ``name`` is not in ``STEPS``, or an option is one of
            ``REFUSED_OPTIONS`` (also as ``option=value``). Nothing is
            started then.
        """
        if name not in STEPS:
            raise ValueError(f"The bot may not give the step {name!r}.")
        argv = self._gex_line(name, str(workspace), *options)
        return self._start(argv, with_key=False, capture=False)[0]

    def output(self, name: str, *arguments: str) -> tuple[int, str]:
        """Run a ``gex`` command with no key, and give its standard output.

        Parameters
        ----------
        name : str
            The command, for example ``compare`` or ``--version``.
        *arguments : str
            Its arguments.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output.
        """
        if name in STEPS:
            raise ValueError(f"A step is given through step(), not output(): {name!r}.")
        argv = self._gex_line(name, *arguments)
        return self._start(argv, with_key=False, capture=True)

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        """Run another program, found on ``PATH``, with no key.

        Parameters
        ----------
        program : str
            The program, for example ``rclone``.
        *arguments : str
            Its arguments.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output. A program that is not
            there gives 127 and an empty text.
        """
        return self._start([program, *arguments], with_key=False, capture=True)

    def errors_of_last_child(self) -> tuple[str, ...]:
        """Give the refusals of the last child, read from the log.

        The read begins where the header line of that child begins.

        Returns
        -------
        tuple[str, ...]
            See :func:`errors_in`. Empty if no child ran.
        """
        if self._mark is None:
            return ()
        with self._log.open("rb") as log:
            log.seek(self._mark)
            text = log.read().decode("utf-8", errors="replace")
        return errors_in(text)

    def free_bytes(self, folder: Path) -> int:
        """Give the free bytes of the disk that holds a folder.

        Parameters
        ----------
        folder : Path
            A folder on the disk.

        Returns
        -------
        int
            The free bytes.
        """
        return shutil.disk_usage(folder).free

    def now(self) -> float:
        """Give the time, in seconds since the epoch.

        Returns
        -------
        float
            The time.
        """
        return time.time()

    def sleep(self, seconds: float) -> None:
        """Wait ``seconds``; return at once, or early, if told to stop.

        Parameters
        ----------
        seconds : float
            How long to wait.
        """
        end = time.monotonic() + seconds
        while not self._told:
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, _SLICE))

    def _gex_line(self, *arguments: str) -> list[str]:
        """Make a ``gex`` command line; every one passes here.

        Parameters
        ----------
        *arguments : str
            What follows the start of the line.

        Returns
        -------
        list[str]
            The command line.

        Raises
        ------
        ValueError
            If an argument is one of ``REFUSED_OPTIONS``, also as
            ``option=value``. No door lets such an option reach ``gex``.
        """
        for argument in arguments:
            if argument.split("=", 1)[0] in REFUSED_OPTIONS:
                raise ValueError(f"The bot may not give the option {argument!r}.")
        return [*self._gex, *arguments]

    def _environment(self, with_key: bool) -> dict[str, str]:
        """Copy the environment without any API key, and add it if asked.

        Parameters
        ----------
        with_key : bool
            Add the key (if there is one).

        Returns
        -------
        dict[str, str]
            The environment for one child.
        """
        env = {
            name: value
            for name, value in os.environ.items()
            if name.upper() != KEY_VARIABLE
        }
        if with_key and self._key is not None:
            env[KEY_VARIABLE] = self._key
        return env

    def _start(
        self, argv: list[str], *, with_key: bool, capture: bool
    ) -> tuple[int, str]:
        """Start a child, wait for it and log it.

        Parameters
        ----------
        argv : list[str]
            The command line.
        with_key : bool
            Give the child the key.
        capture : bool
            Keep the standard output. If not, it goes to the log only.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output (empty if not kept).
        """
        env = self._environment(with_key)
        self._mark = self._log.stat().st_size if self._log.exists() else 0
        with self._log.open("a", encoding="utf-8") as log:
            log.write(f"--- {utc_text(self.now())} {' '.join(argv)} ---\n")
            log.flush()
            if self._told:
                log.write("The bot is told to stop: no command is started.\n")
                return 128 + self._signum, ""
            try:
                child = subprocess.Popen(
                    argv,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE if capture else log,
                    stderr=log,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except FileNotFoundError:
                log.write(f"The program {argv[0]!r} is not there.\n")
                return _NOT_THERE, ""
            self._child = child
            try:
                # A stop that came before the child was stored did not reach
                # it. Look at the flag once more, now that it is stored.
                if self._told:
                    with contextlib.suppress(ProcessLookupError):
                        child.send_signal(self._signum)
                text, _ = child.communicate()
            except BaseException:
                child.kill()
                child.wait()
                raise
            finally:
                self._child = None
            text = text or ""
            if capture:
                log.write(text)
        return child.returncode, text


@contextlib.contextmanager
def handling_signals(commands: RealCommands) -> Generator[None]:
    """Make SIGTERM, SIGINT and SIGHUP call ``commands.stop``.

    A signal that was ignored when the block began stays ignored. On
    leaving, the handlers that were there before are put back. Call it in
    the main thread: Python sets handlers there only.

    Parameters
    ----------
    commands : RealCommands
        The commands to tell.

    Yields
    ------
    None
        Nothing; the handlers are in place inside the block.
    """

    def handler(signum: int, frame: FrameType | None) -> None:
        """Tell the commands which signal came.

        Parameters
        ----------
        signum : int
            The signal.
        frame : FrameType or None
            Not used.
        """
        commands.stop(signum)

    before = {number: signal.getsignal(number) for number in _SIGNALS}
    try:
        for number, old in before.items():
            if old != signal.SIG_IGN:
                signal.signal(number, handler)
        yield
    finally:
        for number, old in before.items():
            signal.signal(number, old)
