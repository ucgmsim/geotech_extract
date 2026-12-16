"""Put a version of the databases on the group's storage.

A version goes into a new folder, named by its date and the release of the
package, for example ``2027-01-09_gex-1.0.0``. The folder is never touched
again. Beside the dated folders stands one folder, ``latest``, that is made
equal to the newest version, so that one share link always gives the newest.
``latest`` is the only place on the storage where the bot writes over
anything. The bot never deletes on the storage: no call of this module is
``sync``, ``delete``, ``purge``, ``move``, ``rmdir`` or ``rmdirs``.

The outside program ``rclone`` does the copying; the bot starts it through
:class:`~geotech_extract.bot.commands.Commands`.

When you would change it: a new kind of file in a version is a name in
``ALLOWED_FILES`` (``settings.py``), and a line in :func:`write_the_note`.
A new call of ``rclone`` must go through :func:`_target`, which is the one
place that builds the place where the bot writes.
"""

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from geotech_extract.bot.commands import Commands
from geotech_extract.bot.settings import ALLOWED_FILES, Storage
from geotech_extract.fileio import sha256_file, writing_text

LATEST = "latest"
"""The name of the folder that is equal to the newest version."""

NOTE = "README.txt"
SUMS = "SHA256SUMS.txt"
FACT_KEYS = (
    "built_on",
    "version",
    "commit",
    "sync_run",
    "counts",
    "compared_with",
    "compare_lines",
)
INSTALL_LINE = 'pip install "git+https://github.com/ucgmsim/geotech_extract@v{version}"'
"""The line of the README of the package for people who only read a database."""


FILE_WORDS = {
    "curated.db": "the data to use: one row for each physical test. "
    "Use it together with site_context.db.",
    "site_context.db": "the place names and the model values of each record. "
    "Use it together with curated.db.",
    "combined.db": "curated.db and site_context.db in one file.",
    "combined_with_vs30.db": "curated.db, site_context.db and the Vs30 estimates "
    "in one file.",
    "vs30_estimates.db": "Vs30 estimates of the group, made from the tests. "
    "They are NOT part of the published database.",
}
"""What the note says of each file. Its keys are the names of ``ALLOWED_FILES``."""


class UploadError(Exception):
    """A step of the upload failed. The words say which step and the status."""


def name_of(built_on: str, version: str) -> str:
    """Give the name of a version.

    Parameters
    ----------
    built_on : str
        The date of the build, as ``YYYY-MM-DD``.
    version : str
        The release of the package, digits and dots, for example ``1.0.1``.

    Returns
    -------
    str
        For example ``2027-01-09_gex-1.0.0``.

    Raises
    ------
    ValueError
        If the date or the release has another form.
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", built_on):
        raise ValueError(f"The date {built_on!r} is not of the form YYYY-MM-DD.")
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        raise ValueError(f"The release {version!r} is not digits and dots.")
    return f"{built_on}_gex-{version}"


def stage(workspace: Path, name: str, files: Sequence[str]) -> Path:
    """Make the folder that goes up, with hard links to the databases.

    Parameters
    ----------
    workspace : Path
        The workspace of the build. Its ``databases`` folder holds the files.
    name : str
        The name of the version.
    files : Sequence[str]
        The databases that go up. Each must be in ``ALLOWED_FILES``.

    Returns
    -------
    Path
        The folder ``<workspace>/upload/<name>``.

    Raises
    ------
    UploadError
        If a name may not go up, a file is missing, or the folder is there.
    """
    for file in files:
        if file not in ALLOWED_FILES:
            raise UploadError(f"The file {file} may not be uploaded.")
        if not (workspace / "databases" / file).is_file():
            raise UploadError(f"The file {file} is not in the databases folder.")
    folder = workspace / "upload" / name
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        raise UploadError(
            f"The folder to upload for {name} is there already."
        ) from None
    for file in files:
        os.link(workspace / "databases" / file, folder / file)
    return folder


def write_the_note(folder: Path, *, name: str, facts: Mapping[str, Any]) -> list[Path]:
    """Write ``README.txt`` and ``SHA256SUMS.txt`` into the folder to upload.

    Parameters
    ----------
    folder : Path
        The staged folder. It holds the databases already.
    name : str
        The name of the version.
    facts : Mapping[str, Any]
        Exactly these keys: ``built_on``, ``version``, ``commit``,
        ``sync_run``, ``counts`` (table name to number of rows),
        ``compared_with`` (the version before, or None) and
        ``compare_lines`` (a list of lines).

    Returns
    -------
    list[Path]
        The two files, the note first.

    Raises
    ------
    ValueError
        If a key is missing or unknown.
    """
    if set(facts) != set(FACT_KEYS):
        missing = sorted(set(FACT_KEYS) - set(facts))
        unknown = sorted(set(facts) - set(FACT_KEYS))
        raise ValueError(f"The facts miss {missing} and have unknown {unknown}.")
    note = folder / NOTE
    present = [file for file in FILE_WORDS if (folder / file).is_file()]
    with writing_text(note) as handle:
        handle.write(_note_text(name, facts, present))
    sums = folder / SUMS
    lines = [
        f"{sha256_file(path)}  {path.name}"
        for path in sorted(folder.iterdir())
        if path.is_file() and path.name != SUMS
    ]
    with writing_text(sums) as handle:
        handle.write("\n".join(lines) + "\n")
    return [note, sums]


def _note_text(name: str, facts: Mapping[str, Any], present: Sequence[str]) -> str:
    """Make the text of ``README.txt`` from the facts.

    Parameters
    ----------
    name : str
        The name of the version.
    facts : Mapping[str, Any]
        The facts, as in :func:`write_the_note`.
    present : Sequence[str]
        The databases that are in the folder, in the order of the note.

    Returns
    -------
    str
        The text.
    """
    counts = [f"- {table}: {rows}" for table, rows in facts["counts"].items()]
    if facts["compared_with"] is None:
        compared = ["There is no earlier version, so there is nothing to compare."]
    else:
        compared = [
            f"Compared with the version before, {facts['compared_with']}:",
            *[f"- {line}" for line in facts["compare_lines"]],
        ]
    lines = [
        f"Version {name}",
        "",
        "This folder is one version of the databases of the geotechnical tests",
        "of NZGD. It is never changed after it is put here.",
        "",
        "The files here:",
        *[f"- {file}: {FILE_WORDS[file]}" for file in present],
        "",
        f"Built on: {facts['built_on']}",
        f"Release of the package geotech_extract: {facts['version']}",
        f"Commit: {facts['commit']}",
        f"Run of the sync it was built from: {facts['sync_run']}",
        "",
        "Number of rows in each table:",
        *counts,
        "",
        *compared,
        "",
        "How to read these databases: install this release of the package.",
        "It needs Python 3.12 or newer, and git.",
        "",
        INSTALL_LINE.format(version=facts["version"]),
        "",
        (
            "Then read the part 'Reading the databases' of the package's README: "
            "it shows how to open the databases and what each function gives."
        ),
        (
            "Each database describes itself in its tables data_dictionary, "
            "vocabulary and build_info."
        ),
        "",
        f"The file {SUMS} holds the SHA-256 of each other file here.",
        "Check them with: sha256sum --check SHA256SUMS.txt",
        "",
        "When you write up work, name this version, never `latest`.",
        "The folder `latest` is a copy of the newest version, and it changes.",
        "",
    ]
    return "\n".join(lines)


def _target(storage: Storage, name: str) -> str:
    """Build the place on the storage where the bot writes. The only builder.

    Parameters
    ----------
    storage : Storage
        The storage.
    name : str
        The name of a version, or ``LATEST``.

    Returns
    -------
    str
        ``<versions>/<name>``, with one ``/`` between.

    Raises
    ------
    ValueError
        If the name is empty or holds ``/``, ``\\``, ``..`` or white space.
    """
    if not name or re.search(r"[/\\\s]|\.\.", name):
        raise ValueError(f"The name {name!r} may not be the name of a folder.")
    return f"{storage.versions.rstrip('/')}/{name}"


def _rclone(
    storage: Storage, commands: Commands, step: str, *arguments: str
) -> tuple[int, str]:
    """Start ``rclone`` and raise if it does not end well.

    Parameters
    ----------
    storage : Storage
        The storage: the program and its configuration.
    commands : Commands
        How the bot starts a program.
    step : str
        What the call does, in words, for the message.
    *arguments : str
        The command of ``rclone`` and its arguments.

    Returns
    -------
    tuple[int, str]
        The exit status (always 0) and the standard output.

    Raises
    ------
    UploadError
        If ``rclone`` ends with a status other than 0.
    """
    config = ["--config", str(storage.rclone_config)] if storage.rclone_config else []
    status, output = commands.outside(storage.rclone, *config, *arguments)
    if status != 0:
        raise UploadError(
            f"The step '{step}' failed: rclone ended with status {status}."
        )
    return status, output


def put_up(staged: Path, name: str, storage: Storage, commands: Commands) -> None:
    """Copy a staged folder into a new dated folder, and check it.

    Parameters
    ----------
    staged : Path
        The folder to upload. Nothing else goes up.
    name : str
        The name of the version. It may not be ``latest``.
    storage : Storage
        The storage.
    commands : Commands
        How the bot starts ``rclone``.

    Raises
    ------
    ValueError
        If the name is not a name for a version.
    UploadError
        If the versions cannot be listed, the version is there already, or
        the copy or the check fails. Nothing later is then called.
    """
    if name == LATEST:
        raise ValueError("A version may not be named latest.")
    target = _target(storage, name)
    _, listed = _rclone(
        storage,
        commands,
        "list the versions",
        "lsf",
        "--max-depth",
        "1",
        storage.versions.rstrip("/") + "/",
    )
    if f"{name}/" in listed.splitlines():
        raise UploadError(f"The version {name} is there already; nothing was written.")
    _rclone(storage, commands, "copy the version", "copy", str(staged), target)
    _rclone(storage, commands, "check the version", "check", str(staged), target)


def bring_latest(name: str, storage: Storage, commands: Commands) -> None:
    """Make ``latest`` equal to a version that is on the storage.

    It adds and writes over, and never deletes. The note is copied last, so
    that the note of ``latest`` names a version only when its files are
    there. A file in ``latest`` that the version does not hold makes the
    check fail, and a person must look.

    Parameters
    ----------
    name : str
        The name of the version. It may not be ``latest``.
    storage : Storage
        The storage.
    commands : Commands
        How the bot starts ``rclone``.

    Raises
    ------
    ValueError
        If the name is not a name for a version.
    UploadError
        If a step fails. The steps after it are not called.
    """
    if name == LATEST:
        raise ValueError("A version may not be named latest.")
    source = _target(storage, name)
    latest = _target(storage, LATEST)
    _rclone(
        storage,
        commands,
        "copy the version into latest",
        "copy",
        "--exclude",
        NOTE,
        source,
        latest,
    )
    _rclone(
        storage,
        commands,
        "copy the note into latest",
        "copyto",
        f"{source}/{NOTE}",
        f"{latest}/{NOTE}",
    )
    _rclone(storage, commands, "check latest", "check", source, latest)
