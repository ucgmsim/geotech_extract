"""Find which commit of the package is running, and the time, for a database to record.

A build is run from a checkout of the repository or from a copy of one
commit made by ``git archive``. The copy has no history to ask, so the
repository has a file, ``.git_archival.txt``, into which ``git archive``
writes the commit it copies.
"""

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import geotech_extract
from geotech_extract.times import utc_of

UNKNOWN = "unknown"
"""What is recorded where the commit cannot be found."""

_ARCHIVE_FILE = ".git_archival.txt"
_NOT_FILLED_IN = "$Format"


def _archived(root: Path) -> str | None:
    """Read the commit that ``git archive`` wrote into a copy.

    Parameters
    ----------
    root : Path
        The folder that holds the package.

    Returns
    -------
    str or None
        The commit; None where the folder has no such file, or has it as
        the repository holds it, with nothing filled in (a checkout).
    """
    try:
        lines = (root / _ARCHIVE_FILE).read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        name, _, value = line.partition(":")
        if name.strip() == "node":
            commit = value.strip()
            return commit if commit and not commit.startswith(_NOT_FILLED_IN) else None
    return None


def code_commit(root: Path | None = None) -> str:
    """Give the commit of the code that is running.

    Parameters
    ----------
    root : Path, optional
        The folder that holds the package. The folder of this copy of the
        package if not given.

    Returns
    -------
    str
        The full hash of the commit: the one ``git archive`` wrote into
        the folder, else the one the folder is checked out at.
        ``"unknown"`` where neither is to be had, and where the folder is
        not the top of its repository (an installed package inside a
        repository of something else must not be given that one's commit).
    """
    root = (Path(__file__).parents[1] if root is None else root).resolve()
    archived = _archived(root)
    if archived is not None:
        return archived
    try:
        asked = subprocess.run(
            ["git", "rev-parse", "--show-toplevel", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            cwd=root,
        )
    except OSError:
        return UNKNOWN
    answer = asked.stdout.splitlines()
    if asked.returncode != 0 or len(answer) != 2:
        return UNKNOWN
    top, commit = answer
    return commit.strip() if Path(top).resolve() == root else UNKNOWN


def utc_now() -> str:
    """Read the clock: the time now, in UTC.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped.
    """
    return utc_of(datetime.now(UTC))


class Stamp(NamedTuple):
    """When, and by which code, a step makes what it writes.

    Attributes
    ----------
    made_at : str
        The time, in UTC (``YYYY-MM-DDTHH:MM:SSZ``).
    package_version : str
        The version of the package.
    git_commit : str
        The commit of the code (:func:`code_commit`).
    """

    made_at: str
    package_version: str
    git_commit: str


def stamp() -> Stamp:
    """Stamp what a step makes now: the time, and the version and commit of the code.

    Returns
    -------
    Stamp
        The time now, then the version of the package, then the commit of
        the code that is running.
    """
    return Stamp(utc_now(), geotech_extract.__version__, code_commit())
