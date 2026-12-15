"""Find which code of the package is running, and the time, for a database to record.

A build is run from a checkout of the repository, from a copy of one
commit made by ``git archive``, or from an installed release. The copy has
no history to ask, so the repository has a file, ``.git_archival.txt``,
into which ``git archive`` writes the commit it copies. An installed
release has no git to ask: it is named by its release, the letter ``v``
and its version (``v1.0.0``), which is the name of the release's tag in
the repository, and a tag names a commit. A checkout is never given a
release, whatever its version says: there the version is fixed when the
environment is installed, and can be out of date. So in a database built
by an installed release, ``package_version`` is exact and ``git_commit``
holds ``v`` and that version; in a database built from a checkout,
``git_commit`` is the exact one and ``package_version`` is not.

Where it sits in a run: :mod:`geotech_extract.pipeline` (``gex build-db``,
``gex curate``, ``gex vs30``), :mod:`geotech_extract.statements` (the
statement of each step of ``gex index`` and ``gex extract``), and
:mod:`geotech_extract.curate.run` for the time. It asks ``git`` when it
runs in a checkout, reads ``.git_archival.txt`` in a copy, and reads the
version of the package in an installed release.

When you would change it: when a stored commit needs another mark, as each
of the two marks was added in its time, because the commit alone was taken
for the code that made a database (CHANGELOG.md). The data dictionary says
what each mark means.

Be careful: what it gives is stored. The commit (or ``v`` and the
version of a release), with the mark
``UNCOMMITTED`` where the checkout had changes, goes into
``build_info.git_commit``, ``curation_run.git_commit``,
``vs30_run.git_commit`` and the ``git_commit`` of each statement. The build
adds ``OTHER_RESULTS`` to its own where its results were made by other
code. So do not change the words of the marks. The id of a build
(:func:`build_id`) is stored too, in ``build_info.build_id`` and in the
registry of ids, which reads the later of two builds from their ids as
text: keep the time first in it. It ends with the first seven characters of
a hash, or with the whole of ``v`` and a version.
``tests/test_provenance.py`` pins each case, and that the data dictionary
says what the mark of a checkout with changes means.
"""

import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import geotech_extract
from geotech_extract.times import utc_of

UNKNOWN = "unknown"
"""What is recorded where the commit cannot be found."""
UNCOMMITTED = "uncommitted changes"
"""The mark of a commit whose checkout had changes not committed, in brackets
after it: the code that ran is not that commit's."""
OTHER_RESULTS = "results not made by this commit"
"""The mark of the commit of a build some of whose results (the record index,
a result of the extraction) were made by another commit, or by a checkout
with changes."""


def of_other_code(stated: str, building: str) -> bool:
    """Tell whether a step's results were made by other code than a build's commit.

    Parameters
    ----------
    stated : str
        The commit the step stated (:func:`code_commit`).
    building : str
        The commit of the build (:func:`code_commit`).

    Returns
    -------
    bool
        True if the step's commit is another than the build's, or its
        checkout had changes: what ran then is not known to be any commit's.
        The build's own changes are its own mark.
    """
    return stated.endswith(f"({UNCOMMITTED})") or (
        _hash_of(stated) != _hash_of(building)
    )


def _hash_of(commit: str) -> str:
    """Give the hash of a commit, without the marks in brackets after it.

    Parameters
    ----------
    commit : str
        The commit, as :func:`code_commit` gives it, perhaps with marks
        (``<hash> (<mark>)``).

    Returns
    -------
    str
        The text before the first space: the hash alone, or ``v`` and the
        version of a release.
    """
    return commit.split(" ")[0]


def with_mark(commit: str, mark: str) -> str:
    """Put a mark after a commit, in its brackets if it has some.

    Parameters
    ----------
    commit : str
        The commit, as :func:`code_commit` gives it.
    mark : str
        The mark.

    Returns
    -------
    str
        ``<commit> (<mark>)``, or ``<commit> (<its mark>; <mark>)``.
    """
    if commit.endswith(")"):
        return f"{commit[:-1]}; {mark})"
    return f"{commit} ({mark})"


_ARCHIVE_FILE = ".git_archival.txt"
# In a checkout, .git_archival.txt holds the text "$Format:%H$" as the
# repository has it. ``git archive`` fills it in with the commit (the file is
# marked export-subst in .gitattributes). So a value that still begins with
# "$Format" was never filled in: the folder is a checkout, not a copy.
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


def _is_release(version: str) -> bool:
    """Tell whether a version is a release's.

    Parameters
    ----------
    version : str
        The version of the package.

    Returns
    -------
    bool
        True if it has no ``.dev`` and no ``+`` (a development version, or
        one with a local part), and is not ``0.0.0``, which the version tool
        writes where it finds no tag. A pre-release such as ``1.0.0rc1`` is
        a release.
    """
    return ".dev" not in version and "+" not in version and version != "0.0.0"


def _installed_release(root: Path) -> str:
    """Name the code of a folder that no checkout of the package holds.

    Parameters
    ----------
    root : Path
        The folder that holds the package.

    Returns
    -------
    str
        ``v`` and the version, if this copy is an installed release: the
        version is a release's, and the folder holds no ``pyproject.toml``
        (a folder of installed packages has none; a checkout or an unpacked
        source has one). Else ``"unknown"``.
    """
    version = geotech_extract.__version__
    if _is_release(version) and not (root / "pyproject.toml").exists():
        return f"v{version}"
    return UNKNOWN


def code_commit(root: Path | None = None) -> str:
    """Give the commit of the code that is running, or its release.

    Parameters
    ----------
    root : Path, optional
        The folder that holds the package. The folder of this copy of the
        package if not given.

    Returns
    -------
    str
        The full hash of the commit: the one ``git archive`` wrote into
        the folder, else the one the folder is checked out at, followed by
        `` (uncommitted changes)`` where a file that git tracks differs from
        that commit's, staged or not (a file it does not track is no
        change). A checkout is never given a release, whatever its
        version says. Where the folder is no checkout (git says nothing, or
        the folder is not the top of its repository: an installed package
        inside a repository of something else must not be given that one's
        commit), ``v`` and the version if this copy is an installed release
        (``v1.0.0``, the name of the release's tag), else ``"unknown"``.
        ``"unknown"`` also where the folder is a checkout whose changes
        cannot be asked for.
    """
    root = (Path(__file__).parents[1] if root is None else root).resolve()
    archived = _archived(root)
    if archived is not None:
        return archived
    top_and_commit = _git(root, "rev-parse", "--show-toplevel", "HEAD")
    if top_and_commit is None or len(top_and_commit.splitlines()) != 2:
        return _installed_release(root)
    top, commit = top_and_commit.splitlines()
    if Path(top).resolve() != root:
        return _installed_release(root)
    # Asked without the optional locks: the checkout's index is not written.
    changes = _git(
        root, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no"
    )
    if changes is None:
        return UNKNOWN
    return f"{commit.strip()} ({UNCOMMITTED})" if changes.strip() else commit.strip()


def _git(root: Path, *arguments: str) -> str | None:
    """Ask git a question about the checkout a folder is in.

    Parameters
    ----------
    root : Path
        The folder to ask in.
    *arguments : str
        The arguments of ``git``.

    Returns
    -------
    str or None
        What git wrote, or None where git is not to be had or failed.
    """
    try:
        asked = subprocess.run(
            ["git", *arguments],
            capture_output=True,
            text=True,
            check=False,
            cwd=root,
        )
    except OSError:
        return None
    return asked.stdout if asked.returncode == 0 else None


def now() -> datetime:
    """Read the clock: the time now, in UTC, with its fraction of a second.

    Returns
    -------
    datetime
        The time now, in UTC.
    """
    return datetime.now(UTC)


def utc_now() -> str:
    """Read the clock: the time now, in UTC, to the second.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped.
    """
    return utc_of(now())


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


def stamp(at: datetime | None = None) -> Stamp:
    """Stamp what a step makes: the time, and the version and commit of the code.

    Parameters
    ----------
    at : datetime, optional
        A reading of the clock (:func:`now`), where the caller needs the
        same reading for something else, as a build does for its id. The
        clock is read now if it is not given.

    Returns
    -------
    Stamp
        The time, then the version of the package, then the commit of the
        code that is running.
    """
    made_at = utc_now() if at is None else utc_of(at)
    return Stamp(made_at, geotech_extract.__version__, code_commit())


def _is_release_name(commit: str) -> bool:
    """Tell whether a commit, as :func:`code_commit` gives it, is a release's name.

    Parameters
    ----------
    commit : str
        The commit, perhaps with marks.

    Returns
    -------
    bool
        True for ``v`` and a version. A hash never begins with ``v``: it
        has only the characters 0 to 9 and a to f.
    """
    return commit.startswith("v")


def build_id(at: datetime, commit: str) -> str:
    """Make the id of a build from the time it is stamped at and the commit of its code.

    Two builds must not share an id: the reader and ``gex combine`` take two
    databases with one build id for the databases of one build. The time to
    the second and the commit do not keep two builds apart: builds in two
    workspaces can be stamped in the same second with the same code. So the
    id also holds the microseconds of the time and a random number.

    Parameters
    ----------
    at : datetime
        The reading of the clock that the build is stamped with
        (:func:`now`). A build takes it once its results and its registry
        have passed their checks, before it writes a database.
    commit : str
        The commit of the code (:func:`code_commit`).

    Returns
    -------
    str
        ``<time>-<microseconds><random>-<commit>``: the time in UTC to the
        second (``YYYY-MM-DDTHH:MM:SSZ``), the six digits of its
        microseconds, eight random hexadecimal digits, and the first seven
        characters of the commit, such as
        ``2026-12-13T01:02:03Z-123456a1b2c3d4-2864cb9``. For a release the
        last part is the whole of ``v`` and the version, such as
        ``2026-12-22T03:15:00Z-123456a1b2c3d4-v1.10.12``. Ids sort as text
        in the order of their times, by the second and then by the
        microseconds, which the registry of ids relies on. An id of the
        older form, ``<time>-<commit>``, sorts among them by its second.
        The random digits tell apart two builds stamped in the same
        microsecond with the same commit, but for one chance in
        4,294,967,296; they say nothing of which came first.
    """
    named = _hash_of(commit) if _is_release_name(commit) else commit[:7]
    return f"{utc_of(at)}-{at.microsecond:06d}{secrets.token_hex(4)}-{named}"
