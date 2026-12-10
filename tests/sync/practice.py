"""``python -m tests.sync.practice``: a made-up sync, to practise the recipes of the sync.

A person who has never run the sync practises here what the recipes ask of
them: "Run a sync and a build", Part 1, and "Recover a stopped sync". They
give the real commands, on made-up data, before they touch the real data
folder. Two commands, both given in the folder of the repository:

- ``make FOLDER --state STATE`` makes, in a new or empty folder, the
  workspace ``FOLDER/workspace`` and the data folder ``FOLDER/data/nzgd``, by
  real runs of the sync on the made-up NZGD of the tests, in one of the
  states of :data:`STATES` (``tests/sync/states.py`` says what each is). The
  data folder holds the marker ``practice-folder.txt``, written before the
  first run: ``gex sync run`` and ``gex sync verify`` never read the API key
  for it (``geotech_extract/sync/common.py::read_key``).
- ``run FOLDER`` gives the next run of the sync on such a folder, as
  ``gex sync run`` would, but against the made-up NZGD (``states.go_on``):
  the step of a recipe that asks NZGD. It takes ``--plan-only`` and
  ``--allow-large-plan``, as ``gex sync run`` does. It refuses a folder that
  ``make`` did not make, so that it never runs on real data.

The steps that ask NZGD nothing are given with the real commands on the
practice folder: ``gex sync status``, ``gex sync run --abandon``, and
``gex sync run`` for a run that stopped in its apply.

Nothing here asks NZGD anything. Every request goes to the made-up NZGD,
which this module hands to the sync as its transport. Each run sets the
made-up key of the tests in ``NZGD_API_KEY`` for its length, in place of
any other (``states.run_once``), so a real key never reaches a practice run.

The files of the made-up mirror are made-up bytes, which no step of a build
can read, so no build runs on a practice data folder. To practise a build,
use the practice workspace, ``python -m tests.synthetic_workspace``.
"""

import argparse
import contextlib
import io
import os
import stat
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from geotech_extract.cli import _SYNC_FAILURES
from geotech_extract.config import RunConfig, load_config
from geotech_extract.credentials import redact
from geotech_extract.logs import configure_logging
from geotech_extract.sync import common
from geotech_extract.sync.layout import made_private, source_layout
from geotech_extract.workspace import Workspace
from tests.sync import states

STATES = ("done", "stopped-at-plan", "interrupted-in-fetch", "interrupted-in-apply")
"""The states ``make`` makes, each by real runs (``tests/sync/states.py``):

- ``done``: one run, ended as done.
- ``stopped-at-plan``: a run done, then a run whose ``types`` hold the typo
  ``SPC`` for ``SCP``, which stops at its plan for two safeguards.
- ``interrupted-in-fetch``: a run done, then a run interrupted (Ctrl-C) at
  the first file it fetched.
- ``interrupted-in-apply``: a run done, then a run interrupted as its apply
  began. ``gex sync run`` itself finishes it, with no key: a run half
  applied asks NZGD nothing.
"""

REPOSITORY = Path(__file__).resolve().parents[2]
"""The folder of the repository: a practice sync is never made inside it."""

_DATA_FOLDER_PARTS = ("mirror", "archive", "staging", "state")
"""The folders of a data folder of the sync (``geotech_extract/sync/layout.py``)."""

_INSTEAD = "a new folder of your own, such as ~/gex-practice-sync"
"""What a refusal of ``make`` asks for instead: the pages' own folder."""

_NO_FOLDER = (
    'no folder was given. If you wrote "$PRACTICE_SYNC", the name PRACTICE_SYNC'
    " is perhaps not set in this terminal: give its line again, as the recipe"
    " shows"
)
"""Why an empty word is refused: it is what the shell gives for
``"$PRACTICE_SYNC"`` when the name is not set, and as a path it would be the
folder of the repository."""


def parser() -> argparse.ArgumentParser:
    """Give the parser of the words of ``python -m tests.sync.practice``."""
    command = argparse.ArgumentParser(
        prog="python -m tests.sync.practice",
        description=(
            "Practise the sync on made-up data: make a practice sync in a"
            " chosen state, then give the steps that ask NZGD against the"
            " made-up NZGD of the tests. Nothing is asked of NZGD."
        ),
    )
    commands = command.add_subparsers(dest="command", required=True)
    make_command = commands.add_parser(
        "make",
        help="make a practice sync, its workspace and its data folder",
        description=(
            "Make a practice sync in a new or empty folder: its workspace,"
            " FOLDER/workspace, and its data folder, FOLDER/data/nzgd, marked"
            " as practice, by real runs on the made-up NZGD."
        ),
    )
    make_command.add_argument(
        "folder", help="a new or empty folder; the practice sync goes into it"
    )
    make_command.add_argument(
        "--state",
        required=True,
        choices=STATES,
        help="how the sync stands when it is made",
    )
    run_command = commands.add_parser(
        "run",
        help="give the next gex sync run, against the made-up NZGD",
        description=(
            "Give the next run of the sync on a practice sync that make made, as"
            " gex sync run does, but against the made-up NZGD of the tests."
        ),
    )
    run_command.add_argument("folder", help="the folder that make made")
    run_command.add_argument(
        "--plan-only",
        action="store_true",
        help="stop once the plan and its report are written, as gex sync run does",
    )
    run_command.add_argument(
        "--allow-large-plan",
        action="store_true",
        help=(
            "carry out the plan that a safeguard stopped, as gex sync run does:"
            " it fetches, archives and renames every file the plan names"
        ),
    )
    return command


def make(folder: Path, state: str) -> str:
    """Make a practice sync in a new or empty folder, and say where it is.

    The folder's runs are real runs of the sync on the made-up NZGD
    (``states.build``), the last at the time of this call. What they print
    is not shown: their reports and logs, in the data folder, keep it.

    Parameters
    ----------
    folder : Path
        A new or empty folder, given whole.
    state : str
        One of :data:`STATES`.

    Returns
    -------
    str
        The line that says what was made, and the command to give next.
    """
    workspace = folder / "workspace"
    data = folder / "data" / common.SOURCE
    with made_private():
        folder.mkdir(parents=True, exist_ok=True)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            states.build(folder, state, now=time.time(), practice=True)
    return (
        f"Made a practice sync in {folder}, state {state}: the workspace"
        f" {workspace} and the data folder {data} (marked as practice: gex sync"
        f" never reads the API key for it). Next: gex sync status {workspace}"
    )


def go_on(
    workspace: Workspace,
    config: RunConfig,
    *,
    plan_only: bool,
    allow_large_plan: bool,
) -> None:
    """Give the next run of the sync on a practice sync, against the made-up NZGD.

    The run is the one ``gex sync run`` would give, with the same options,
    and prints its line as that command does. Only give it what
    :func:`made_here` gave: the configuration whose root was checked.

    Parameters
    ----------
    workspace : Workspace
        The workspace of the practice sync.
    config : RunConfig
        Its configuration, as :func:`made_here` read it.
    plan_only : bool
        Stop once the plan is written.
    allow_large_plan : bool
        Carry out the plan that a safeguard stopped.
    """
    states.go_on(
        workspace,
        config,
        now=time.time(),
        plan_only=plan_only,
        allow_large_plan=allow_large_plan,
    )


def not_made_here(folder: Path) -> str:
    """Give the words that refuse a folder that ``make`` did not make.

    Parameters
    ----------
    folder : Path
        The folder given, whole.

    Returns
    -------
    str
        The words of the refusal.
    """
    return (
        f"{folder} is not a practice folder made by python -m tests.sync.practice"
        " make (there is no data/nzgd/practice-folder.txt, or its config.toml"
        " names another root): this command never runs on real data"
    )


def made_here(folder: Path) -> tuple[Workspace, RunConfig] | None:
    """Give the workspace and the configuration of a practice sync that ``make`` made.

    A folder is one when its marker, ``data/nzgd/practice-folder.txt``, is
    the file ``make`` wrote (a file itself, not a link, holding
    ``states.PRACTICE_TEXT``), and its workspace's ``config.toml`` names
    that data folder as the source's. So this command never runs on real
    data: there it would plan against the made-up NZGD, and take every file
    of the mirror to the archive. ``config.toml`` is read once: the run is
    given the configuration whose root was checked here.

    Parameters
    ----------
    folder : Path
        The folder given, whole.

    Returns
    -------
    tuple of Workspace and RunConfig, or None
        Its workspace and configuration; None if it is not a practice sync
        that ``make`` made.

    Raises
    ------
    ConfigError
        If the marker is there, but the workspace's configuration is missing
        or names no source folder.
    """
    marker = folder / "data" / common.SOURCE / common.PRACTICE_MARKER
    if not _is_the_marker(marker):
        return None
    workspace = Workspace(folder / "workspace")
    config = load_config(workspace.config_path)
    if source_layout(workspace, config).root.resolve() != marker.parent.resolve():
        return None
    return workspace, config


def _is_the_marker(marker: Path) -> bool:
    """Tell whether a file is the marker that ``make`` wrote.

    Parameters
    ----------
    marker : Path
        Where the marker is.

    Returns
    -------
    bool
        True if a file is there, not a link or a folder, and it holds
        ``states.PRACTICE_TEXT``; False otherwise, also if it cannot be
        read.
    """
    try:
        if not stat.S_ISREG(os.lstat(marker).st_mode):
            return False
        return marker.read_text(encoding="utf-8") == states.PRACTICE_TEXT
    except (OSError, UnicodeDecodeError):
        return False


def _holds_a_data_folder(folder: Path) -> bool:
    """Tell whether a folder is a data folder of a sync: it holds a store or a marker.

    Parameters
    ----------
    folder : Path
        The folder to look in.

    Returns
    -------
    bool
        True if it holds ``state/sync.sqlite`` or ``practice-folder.txt``,
        in any form.
    """
    return os.path.lexists(folder / "state" / "sync.sqlite") or os.path.lexists(
        folder / common.PRACTICE_MARKER
    )


def _inside_a_sync_or_the_repository(folder: Path) -> str | None:
    """Say why ``make`` must not write in a folder, if it must not.

    ``make`` refuses a folder inside a data folder of a sync (nothing but
    ``gex sync`` writes there), inside a practice sync, or inside the
    repository, where its made-up files would land in the repository. Each
    folder above the given one is looked at, after the links on the way are
    followed. The given one itself is not: if it is one of them, it is not
    empty, and :func:`_new_or_empty` says so.

    Parameters
    ----------
    folder : Path
        The folder given, whole.

    Returns
    -------
    str or None
        The words of the refusal; None for a folder outside all of them.
    """
    # realpath, unlike Path.resolve, does not raise on a loop of links: the
    # mkdir of make then fails in one line.
    resolved = Path(os.path.realpath(folder))
    for above in resolved.parents:
        if _holds_a_data_folder(above):
            data = above
        elif above.name in _DATA_FOLDER_PARTS and _holds_a_data_folder(above.parent):
            data = above.parent
        else:
            data = None
        if data is not None:
            return (
                f"{folder} is inside {data}, the data folder of a sync: nothing but"
                f" gex sync writes in a data folder. Make the practice sync in"
                f" {_INSTEAD}"
            )
        if os.path.lexists(above / "data" / common.SOURCE / common.PRACTICE_MARKER):
            return (
                f"{folder} is inside {above}, a practice sync: a practice sync is"
                f" not made inside another. Make it in {_INSTEAD}"
            )
    if REPOSITORY in resolved.parents:
        return (
            f"{folder} is inside the repository, {REPOSITORY}: a practice sync is"
            " made outside it, so that its made-up files never land in the"
            f" repository. Make it in {_INSTEAD}"
        )
    return None


def _new_or_empty(folder: Path) -> str | None:
    """Say why ``make`` cannot make a practice sync in a folder, if it cannot.

    Parameters
    ----------
    folder : Path
        The folder given, whole.

    Returns
    -------
    str or None
        The words of the refusal; None for a new or empty folder.
    """
    if folder.is_file():
        return (
            f"{folder} is a file, not a folder: a practice sync is made in a new"
            " or empty folder"
        )
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        return (
            f"{folder} is not empty: a practice sync is made in a new or empty"
            " folder, and nothing is written over"
        )
    return None


def _error(words: str) -> int:
    """Print one line ``Error: <words>`` on standard error, as gex does; give 1."""
    print(" ".join(redact(f"Error: {words}").splitlines()), file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Make a practice sync, or give the next run on one.

    Parameters
    ----------
    argv : Sequence[str] or None
        The words after the module; None reads those of the command line.

    Returns
    -------
    int
        0 when the practice sync was made, or its run ended or stopped at
        nothing; 1 when the folder was refused, or the run stopped, after
        one line ``Error: ...`` on standard error, as ``gex sync run`` ends.
    """
    words = parser().parse_args(argv)
    if not words.folder.strip():
        return _error(_NO_FOLDER)
    folder = Path(words.folder).expanduser().absolute()
    try:
        if words.command == "make":
            refusal = _inside_a_sync_or_the_repository(folder) or _new_or_empty(folder)
            if refusal is not None:
                return _error(refusal)
            print(make(folder, words.state))
            return 0
        found = made_here(folder)
        if found is None:
            return _error(not_made_here(folder))
        # The run's log lines go to standard error, as those of gex sync run do.
        configure_logging()
        go_on(
            *found,
            plan_only=words.plan_only,
            allow_large_plan=words.allow_large_plan,
        )
    except _SYNC_FAILURES as error:
        # What ends a gex sync command with one line ends this one so too.
        return _error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
