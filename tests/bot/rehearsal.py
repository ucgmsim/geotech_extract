"""``python -m tests.bot.rehearsal``: a made-up bot, to practise the page of the bot.

A person who looks after the bot practises here what ``docs/the-bot.md``
asks of them, with the real commands, before they touch the real bot. Two
commands, both given in the folder of the repository:

- ``make FOLDER`` makes, in a new or empty folder, a made-up bot: the made-up
  NZGD, the sync's folder and the last build of ``tests/bot/site.py`` (the
  sync's folder is ``FOLDER/data/nzgd``, marked as practice); the bot's folder
  ``FOLDER/bot/`` with a ``bot.toml`` and the marker ``practice-folder.txt``;
  and ``FOLDER/storage/``, which stands for the group's storage, with the
  folder of the versions in it. The program of ``[storage]`` is the made-up
  ``rclone`` of ``tests/bot/fake_rclone.py``. In this ``bot.toml`` the limit
  ``days_between_builds`` is 1, so that a build can be seen on the day of the
  rehearsal.
- ``run FOLDER/bot/bot.toml`` gives ONE firing (``firing.fire``) on such a
  folder, and ends with the firing's exit status. With ``--nzgd-changed`` the
  made-up NZGD has one more record and one changed file; with
  ``--nzgd-broken`` it has lost most of its records, so that the sync stops at
  a safeguard of its plan and the bot asks for a person. It refuses, with
  status 2, a ``bot.toml`` whose folder does not hold the marker that ``make``
  wrote, so that it never runs on real data.

Everything is real but the network of the sync: the steps of a build,
``gex sync status`` and the made-up ``rclone`` run as child processes, through
``RealCommands``. Only ``gex sync run`` is given in this process, on the
made-up NZGD, with the made-up key of the tests set for its length
(``states.run_once``). The real key is never read.

The clock is the real one, for the run, the status and the firing. The code
check is the real one too (``build.check_the_code``, with real ``git`` and
``uv`` on the clone that runs), given once at the start of ``run``. If the
clone stands clean at a release's tag, with the lock file's libraries (the
case on the server), the rehearsal uses the real answers, commit and version.
If not (a developer's checkout), it prints one line that says so, and answers
the check itself for this firing: ``git`` and ``uv`` say what a clean release
says, and each ``gex`` child is given the commit of ``HEAD`` and the digits of
the version. The made-up NZGD lives in memory, so each ``run`` makes it anew
from the files of ``FOLDER/made-up``. After a ``run`` with ``--nzgd-changed``
it stays changed: the file ``FOLDER/bot/practice-nzgd-changed.txt`` says so.
"""

import argparse
import contextlib
import io
import os
import re
import stat
import sys
import time
import unittest.mock
from collections.abc import Sequence
from pathlib import Path

import geotech_extract
from geotech_extract import provenance
from geotech_extract.bot import build, commands, firing
from geotech_extract.bot import settings as bot_settings
from geotech_extract.bot.commands import RealCommands
from geotech_extract.cli import _SYNC_FAILURES
from geotech_extract.config import ConfigError
from geotech_extract.credentials import redact
from geotech_extract.sync.layout import made_private
from geotech_extract.times import utc_text
from tests.bot import site
from tests.sync import practice, states

REPOSITORY = Path(__file__).resolve().parents[2]
"""The folder of the repository: the bot's clone in a rehearsal."""

MARKER = "practice-folder.txt"
"""The marker of the bot's folder, as the marker of the sync's data folder."""
MARKER_TEXT = (
    "This bot folder was made by python -m tests.bot.rehearsal. Its data is made up."
    " Its run command refuses any other folder.\n"
)
CHANGED = "practice-nzgd-changed.txt"
"""The file that says that the made-up NZGD was changed by an earlier ``run``."""
VERSIONS = "made-up:versions"
"""The remote of the made-up storage, in ``[storage]``."""
PROGRAM = "fake-rclone"
"""The made-up ``rclone``, in the bot's folder."""

_NO_FOLDER = (
    "no folder was given. If you wrote a name such as $REHEARSAL, it is perhaps"
    " not set in this terminal"
)
_WRAPPER = (
    "import sys\n"
    "from geotech_extract import provenance\n"
    "import geotech_extract\n"
    "commit, geotech_extract.__version__ = sys.argv[1:3]\n"
    "del sys.argv[1:3]\n"
    "provenance.code_commit = lambda root=None: commit\n"
    "from geotech_extract.cli import run\n"
    "run()\n"
)
"""What each ``gex`` child runs: ``gex``, with the commit and version of the made-up release."""
_COMMIT = re.compile(r"[0-9a-f]{40}")


def parser() -> argparse.ArgumentParser:
    """Give the parser of the words of ``python -m tests.bot.rehearsal``."""
    command = argparse.ArgumentParser(
        prog="python -m tests.bot.rehearsal",
        description=(
            "Practise the bot on made-up data: make a made-up bot, then give"
            " one firing on it. Nothing is asked of NZGD."
        ),
    )
    commands_ = command.add_subparsers(dest="command", required=True)
    make_command = commands_.add_parser(
        "make",
        help="make a made-up bot, its sync, its last build and its storage",
        description=(
            "Make a made-up bot in a new or empty folder: FOLDER/bot (with"
            " bot.toml), FOLDER/storage, and the made-up sync and last build."
        ),
    )
    make_command.add_argument(
        "folder", help="a new or empty folder; the made-up bot goes into it"
    )
    run_command = commands_.add_parser(
        "run",
        help="give one firing of the bot, against the made-up NZGD",
        description=(
            "Give one firing of the bot on a folder that make made, against the"
            " made-up NZGD of the tests. It ends with the firing's exit status."
        ),
    )
    run_command.add_argument("bot_toml", help="FOLDER/bot/bot.toml of a made-up bot")
    how = run_command.add_mutually_exclusive_group()
    how.add_argument(
        "--nzgd-changed",
        action="store_true",
        help="the made-up NZGD has one more record and one changed file",
    )
    how.add_argument(
        "--nzgd-broken",
        action="store_true",
        help=(
            "the made-up NZGD has lost most of its records: the sync stops at a"
            " safeguard of its plan, and the bot asks for a person"
        ),
    )
    return command


def _bot_toml(folder: Path, program: Path) -> str:
    """Write the ``bot.toml`` of a made-up bot, with full paths.

    Parameters
    ----------
    folder : Path
        The folder of the rehearsal.
    program : Path
        The made-up ``rclone``.

    Returns
    -------
    str
        The text of the file.
    """

    def text(path: Path | str) -> str:
        return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'

    return "\n".join(
        [
            "# The settings of a made-up bot, made by python -m tests.bot.rehearsal.",
            "# Every path is a full path in the folder of the rehearsal.",
            "",
            f"sync_workspace = {text(folder / 'workspace')}",
            f"builds = {text(folder / 'builds')}",
            f"last_build_by_hand = {text(folder / 'builds' / 'last')}",
            f"registry_copies = {text(folder / 'registry_copies')}",
            "",
            "[limits]",
            "# One day, not 28: a person can then see a build on the day of the",
            "# rehearsal. The real bot has 28.",
            "days_between_builds = 1",
            "# The made-up data is small: 1 GB of free disk is enough, where the",
            "# real bot wants 20 and 40, and no computer of a person is asked for more.",
            "free_gb_before_a_run = 1",
            "free_gb_before_a_build = 1",
            "",
            "[storage]",
            "# The made-up rclone: a folder of this computer stands for the storage.",
            f"rclone = {text(program)}",
            f"versions = {text(VERSIONS)}",
            "",
        ]
    )


def make(folder: Path) -> str:
    """Make a made-up bot in a new or empty folder, and say where it is.

    Parameters
    ----------
    folder : Path
        A new or empty folder, whole.

    Returns
    -------
    str
        What was made, and the commands to give next.
    """
    printed = io.StringIO()
    with made_private(), contextlib.redirect_stdout(printed):
        folder.mkdir(parents=True, exist_ok=True)
        states.mark_as_practice(folder)
        site.make(folder, time.time())
    bot = folder / "bot"
    bot.mkdir()
    (folder / "storage" / "versions").mkdir(parents=True)
    program = bot / PROGRAM
    program.write_text(
        f"#!{sys.executable}\n"
        f"import sys\nsys.path.insert(0, {str(REPOSITORY)!r})\n"
        "from tests.bot import fake_rclone\nfake_rclone.main()\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    (bot / "bot.toml").write_text(_bot_toml(folder, program), encoding="utf-8")
    (bot / MARKER).write_text(MARKER_TEXT, encoding="utf-8")
    return (
        f"A made-up bot is in {folder}:\n"
        f"  its settings:  {bot / 'bot.toml'}\n"
        f"  its storage:   {folder / 'storage' / 'versions'}\n"
        "Nothing here is real. Give one firing with:\n"
        f"  python -m tests.bot.rehearsal run {bot / 'bot.toml'}"
    )


def made_here(bot_toml: Path) -> Path | None:
    """Give the folder of a rehearsal that ``make`` made, from its ``bot.toml``.

    The folder is one when the folder of ``bot.toml`` holds the marker that
    ``make`` wrote (a file itself, not a link, with the words of
    :data:`MARKER_TEXT`), and the sync of ``bot.toml`` is the practice sync
    of that rehearsal (``tests/sync/practice.py::made_here``), and its ``[storage]`` names the
    made-up ``rclone`` that ``make`` wrote and the made-up remote. So this
    command never runs on real data.

    Parameters
    ----------
    bot_toml : Path
        The settings file, whole.

    Returns
    -------
    Path or None
        The folder of the rehearsal; None if it is not one that ``make`` made.
    """
    marker = bot_toml.parent / MARKER
    try:
        if not stat.S_ISREG(os.lstat(marker).st_mode):
            return None
        if marker.read_text(encoding="utf-8") != MARKER_TEXT:
            return None
        folder = bot_toml.parent.parent
        if practice.made_here(folder) is None:
            return None
        loaded = bot_settings.load(bot_toml)
    except (OSError, UnicodeDecodeError, ConfigError):
        return None
    expected = (
        (loaded.sync_workspace, "workspace"),
        (loaded.builds, "builds"),
        (loaded.last_build_by_hand, "builds/last"),
        (loaded.registry_copies, "registry_copies"),
    )
    for actual, relative in expected:
        if (
            actual != folder / relative
            or actual.resolve() != folder.resolve() / relative
        ):
            return None
    # The storage must be the made-up one that ``make`` wrote: never a real rclone.
    storage = loaded.storage
    if storage is None or storage.versions != VERSIONS:
        return None
    if storage.mirror_copy is not None or storage.rclone_config is not None:
        return None
    if (
        Path(storage.rclone) != folder / "bot" / PROGRAM
        or Path(storage.rclone).is_symlink()
    ):
        return None
    return folder


def not_made_here(bot_toml: Path) -> str:
    """Give the words that refuse a ``bot.toml`` that ``make`` did not make.

    Parameters
    ----------
    bot_toml : Path
        The settings file, whole.

    Returns
    -------
    str
        The words of the refusal.
    """
    return (
        f"{bot_toml} is not the settings of a made-up bot made by python -m"
        f" tests.bot.rehearsal make (its folder has no {MARKER} that make wrote):"
        " this command never runs on real data"
    )


def _release_version() -> str:
    """Give the version that the made-up release says: the digits of the real one."""
    found = re.match(r"[0-9]+(\.[0-9]+)*", geotech_extract.__version__)
    return found.group(0) if found else "0.0.1"


def _release_commit() -> str:
    """Give the commit that the made-up release says it was built from."""
    found = provenance.code_commit().split(" ")[0]
    return found if _COMMIT.fullmatch(found) else "0" * 40


class Rehearsed(RealCommands):
    """The real commands of the bot, but ``gex sync run`` is given on the made-up NZGD.

    With ``disguise``, each ``gex`` child believes it is a release's commit,
    and ``git`` and ``uv`` are asked of nobody: the clone is taken for a
    clean release. Without it, every program is a real child. The made-up
    ``rclone`` is a real child in both cases. The clock is the real one.

    Parameters
    ----------
    settings : BotSettings
        The settings of the made-up bot.
    the_site : site.Site
        The made-up site, with the made-up NZGD as this run wants it.
    log : Path
        The log file of the firing.
    disguise : tuple[str, str] or None
        The commit and the version that the made-up release says it has, or
        None for the real code.
    """

    def __init__(
        self,
        settings: bot_settings.BotSettings,
        the_site: site.Site,
        log: Path,
        disguise: tuple[str, str] | None = None,
    ) -> None:
        gex = None
        if disguise is not None:
            gex = [sys.executable, "-c", _WRAPPER, *disguise]
        super().__init__(settings, key=None, log=log, gex=gex)
        self._the_site = the_site
        self._disguise = disguise

    def sync_run(self) -> int:
        """Give ``gex sync run`` on the made-up NZGD, in this process.

        Returns
        -------
        int
            0 when the run ended as done, 1 when it stopped with an error that
            ``gex sync run`` reports in one line, 128 plus the signal when the
            bot was told to stop.
        """
        self._mark = self._log.stat().st_size if self._log.exists() else 0
        with self._log.open("a", encoding="utf-8") as log:
            log.write(
                f"--- {utc_text(self.now())} gex sync run"
                " (on the made-up NZGD, in this process) ---\n"
            )
            if self._told:
                log.write("The bot is told to stop: no command is started.\n")
                return 128 + self._signum
            self._the_site.time.now = self.now()
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    states.run_once(
                        self._the_site.sync,
                        self._the_site.config,
                        self._the_site.fake,
                        self._the_site.time,
                    )
            except _SYNC_FAILURES as error:
                log.write(" ".join(redact(f"Error: {error}").splitlines()) + "\n")
                return 1
        return 0

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        """Answer ``git`` and ``uv`` as a clean release does if disguised; else start it.

        Parameters
        ----------
        program : str
            The program.
        *arguments : str
            Its arguments.

        Returns
        -------
        tuple[int, str]
            The exit status and the standard output.
        """
        if self._disguise is not None:
            if program == "git" and "status" in arguments:
                return 0, ""
            if program == "git" and "describe" in arguments:
                return 0, f"v{self._disguise[1]}\n"
            if program == "uv":
                return 0, ""
        return super().outside(program, *arguments)


def _the_made_up_nzgd(folder: Path, changed: bool, broken: bool) -> site.Site:
    """Make the made-up NZGD anew, as this firing sees it.

    Parameters
    ----------
    folder : Path
        The folder of the rehearsal.
    changed : bool
        One more record and one changed file.
    broken : bool
        Most records lost.

    Returns
    -------
    site.Site
        The site: its workspace and configuration, and the made-up NZGD.
    """
    fake, clock = site.made_up_nzgd(folder, time.time())
    the_site = site.Site(folder, fake, clock)
    kept = folder / "bot" / CHANGED
    if changed or kept.exists():
        the_site.change(time.time())
        kept.write_text("The made-up NZGD has changed since make.\n", encoding="utf-8")
    if broken:
        del fake.nzgd.records[1:]
    return the_site


def fire(bot_toml: Path, folder: Path, *, changed: bool, broken: bool) -> int:
    """Give one firing of the bot on the made-up site, and give its exit status.

    Parameters
    ----------
    bot_toml : Path
        The settings file, whole.
    folder : Path
        The folder of the rehearsal.
    changed : bool
        The made-up NZGD has changed.
    broken : bool
        The made-up NZGD has lost most of its records.

    Returns
    -------
    int
        The exit status of the firing.
    """
    loaded = bot_settings.load(bot_toml)
    the_site = _the_made_up_nzgd(folder, changed, broken)
    log_folder = loaded.folder / "log"
    log_folder.mkdir(exist_ok=True)
    began = utc_text(time.time()).replace(":", "").replace("-", "")
    log = log_folder / f"{began}.log"
    log.touch()
    real, disguised = commands_for(loaded, the_site, log)
    environment = {"FAKE_RCLONE_ROOT": str(folder / "storage")}
    commit = _release_commit()
    with contextlib.ExitStack() as stack:
        stack.enter_context(unittest.mock.patch.dict(os.environ, environment))
        if disguised:
            stack.enter_context(
                unittest.mock.patch.object(
                    provenance, "code_commit", lambda root=None: commit
                )
            )
        stack.enter_context(commands.handling_signals(real))
        return firing.fire(loaded, real, clone=REPOSITORY)


def commands_for(
    loaded: bot_settings.BotSettings, the_site: site.Site, log: Path
) -> tuple[Rehearsed, bool]:
    """Give the commands of a firing, after the real check of the code, given once.

    Parameters
    ----------
    loaded : BotSettings
        The settings of the made-up bot.
    the_site : site.Site
        The made-up site.
    log : Path
        The log file of the firing.

    Returns
    -------
    tuple[Rehearsed, bool]
        The commands, and whether they are disguised. If the real check
        passes, they are not. If it fails, one line says so on standard
        output, and they answer the check of the code themselves.
    """
    why = build.check_the_code(RealCommands(loaded, key=None, log=log), REPOSITORY)
    if why is None:
        return Rehearsed(loaded, the_site, log), False
    print(
        f"The real check of the code failed ({why}): the rehearsal answers the"
        " check of the code itself for this firing."
    )
    disguise = (_release_commit(), _release_version())
    return Rehearsed(loaded, the_site, log, disguise), True


def _error(words: str, status: int = 1) -> int:
    """Print one line ``Error: <words>`` on standard error, as gex does; give status."""
    print(" ".join(redact(f"Error: {words}").splitlines()), file=sys.stderr)
    return status


def main(argv: Sequence[str] | None = None) -> int:
    """Make a made-up bot, or give one firing on one.

    Parameters
    ----------
    argv : Sequence[str] or None
        The words after the module; None reads those of the command line.

    Returns
    -------
    int
        For ``make``: 0 when the made-up bot was made, 1 when the folder was
        refused. For ``run``: the exit status of the firing (0, 1 or 143), or
        2 when ``bot.toml`` is not one that ``make`` made.
    """
    words = parser().parse_args(argv)
    given = words.folder if words.command == "make" else words.bot_toml
    if not given.strip():
        return _error(_NO_FOLDER)
    path = Path(given).expanduser().absolute()
    if words.command == "make":
        refusal = practice._inside_a_sync_or_the_repository(
            path
        ) or practice._new_or_empty(path)
        if refusal is not None:
            return _error(refusal)
        print(make(path))
        return 0
    folder = made_here(path)
    if folder is None:
        return _error(not_made_here(path), status=2)
    status = fire(path, folder, changed=words.nzgd_changed, broken=words.nzgd_broken)
    print(f"The firing ended with exit status {status}. See: gex bot status {path}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
