"""Put a version of the databases on the group's storage.

A version goes into a new folder, named by its date and the release of the
package, for example ``2027-01-09_gex-1.0.0``. The folder is never touched
again. Beside the dated folders stands one folder, ``latest``, that is made
equal to the newest version, so that one share link always gives the newest.
``latest`` is the only place on the storage where the bot writes over a
version. The bot never deletes on the storage: no call of this module is
``sync``, ``delete``, ``purge``, ``move``, ``moveto``, ``rmdir`` or ``rmdirs``.

A second job is the storage copy of the sync's mirror and archive
(:func:`copy_what_runs_moved`). After a run of the sync, the files that the
runs since the last copy fetched, renamed or archived are added to a copy
on the storage. The copy only grows: it is everything the group ever had,
not an exact mirror. It never goes into the folder of the versions.

The outside program ``rclone`` does the copying; the bot starts it through
:class:`~geotech_extract.bot.commands.Commands`. Every ``rclone copy`` that
the bot gives has ``--checksum``: without it, rclone passes over a file of the
same size and time on the target, and a file damaged so would never be mended.

When you would change it: a new kind of file in a version is a name in
``ALLOWED_FILES`` (``settings.py``), and a line in :func:`write_the_note`.
A new call of ``rclone`` must go through :func:`_target` (every place under
the folder of the versions) or :func:`_copy_target` (the place of the storage
copy): they are the only builders of a place where the bot writes.
"""

import contextlib
import os
import re
import secrets
import shutil
import sqlite3
import stat
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from geotech_extract.bot.commands import Commands
from geotech_extract.bot.settings import ALLOWED_FILES, RUN_NAME, Storage
from geotech_extract.fileio import sha256_file, writing_text
from geotech_extract.sql import connect_writing_nothing
from geotech_extract.sync import model
from geotech_extract.sync.apply import MANIFEST, archive_place
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout

LATEST = "latest"
"""The name of the folder that is equal to the newest version."""

NAME_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_gex-[0-9]+(\.[0-9]+)*")
"""The one form of the name of a version, as :func:`name_of` builds it."""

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


class VersionIsThereError(UploadError):
    """A folder of the version's name is on the storage, and the bot did not make it.

    The bot wrote nothing into it. It is a different case from a failed try:
    a person must look at the folder.
    """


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
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", built_on):
        raise ValueError(f"The date {built_on!r} is not of the form YYYY-MM-DD.")
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        raise ValueError(f"The release {version!r} is not digits and dots.")
    name = f"{built_on}_gex-{version}"
    _check_name(name)
    return name


def _check_name(name: str) -> None:
    """Refuse a name that is not of the form of a version's name.

    Parameters
    ----------
    name : str
        The name to check.

    Raises
    ------
    ValueError
        If the name does not match ``NAME_FORM`` exactly. The name
        ``latest`` has another form too: no caller's string can stand for it.
    """
    if not NAME_FORM.fullmatch(name):
        raise ValueError(f"The name {name!r} is not of the form 2027-01-09_gex-1.0.0.")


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
    _check_name(name)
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
    try:
        for file in files:
            os.link(workspace / "databases" / file, folder / file)
    except OSError:
        shutil.rmtree(folder)
        raise UploadError(
            f"A file of the version {name} could not be linked; the staged folder was removed."
        ) from None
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
    with writing_text(sums) as handle:
        handle.write(_sums(folder, present))
    return [note, sums]


def _sums(folder: Path, files: Sequence[str]) -> str:
    """Give the SHA-256 lines for the databases and the note.

    Parameters
    ----------
    folder : Path
        The staged folder.
    files : sequence of str
        The names of its databases.

    Returns
    -------
    str
        The text of the sums file.
    """
    return "".join(
        f"{sha256_file(folder / name)}  {name}\n" for name in sorted([*files, NOTE])
    )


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
        before = f"Compared with the version before, {facts['compared_with']}:"
        if facts["compare_lines"]:
            compared = [before, *[f"- {line}" for line in facts["compare_lines"]]]
        else:
            compared = [f"{before} nothing differs in the comparison's counts."]
    lines = [
        f"This is version {name} of the databases of the geotechnical tests of NZGD.",
        "A folder named by a date is never changed once it is whole.",
        (
            "The folder `latest` holds a copy of the newest version, and it changes "
            "when a newer version comes: if you read this in `latest`, this note "
            "still names the version that the files are."
        ),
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
        "The package and its README: https://github.com/ucgmsim/geotech_extract",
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


def _join(storage: Storage, folder: str) -> str:
    """Join the folder of the versions and one folder name with one ``/``.

    Parameters
    ----------
    storage : Storage
        The storage.
    folder : str
        A name that the caller has already checked.

    Returns
    -------
    str
        ``<versions>/<folder>``.
    """
    return f"{storage.versions.rstrip('/')}/{folder}"


def _target(storage: Storage, name: str) -> str:
    """Build the place of a version on the storage. The only builder of it.

    Parameters
    ----------
    storage : Storage
        The storage.
    name : str
        The name of a version.

    Returns
    -------
    str
        ``<versions>/<name>``, with one ``/`` between.

    Raises
    ------
    ValueError
        If the name is not of the form that :func:`name_of` builds.
    """
    _check_name(name)
    return _join(storage, name)


def _latest_target(storage: Storage) -> str:
    """Build the place of ``latest``: no string of a caller can stand for it.

    Parameters
    ----------
    storage : Storage
        The storage.

    Returns
    -------
    str
        ``<versions>/latest``.
    """
    return _join(storage, LATEST)


def _rclone(
    storage: Storage, commands: Commands, step: str, *arguments: str, after: str = ""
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
    after : str
        Words that end the message of a failure, after a semicolon.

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
        words = f"The step '{step}' failed: rclone ended with status {status}"
        raise UploadError(f"{words}; {after}." if after else f"{words}.")
    return status, output


def check_staged(staged: Path, storage: Storage, *, check_bytes: bool = False) -> None:
    """Check that the staged folder holds what can go up, and nothing else.

    The folder must hold exactly the databases that the settings name, the
    note and the file of sums. Each must be a file, never a link. Do this
    before every upload. On a later firing, after an upload failed, also
    check the bytes: read the databases again and compare their SHA-256 sums
    with the file of sums, which was written when the build passed its checks.

    Parameters
    ----------
    staged : Path
        The folder to upload.
    storage : Storage
        The settings that name the files to publish.
    check_bytes : bool
        If True, compare the databases with the file of sums.

    Raises
    ------
    UploadError
        If a file is missing, extra, a link or changed.
    """
    try:
        if staged.is_symlink() or not staged.is_dir():
            raise UploadError("The staged folder is missing or is a link.")
        entries = list(staged.iterdir())
        expected = {*storage.files, NOTE, SUMS}
        if (
            not storage.files
            or not set(storage.files) <= set(ALLOWED_FILES)
            or {e.name for e in entries} != expected
            or any(e.is_symlink() or not e.is_file() for e in entries)
        ):
            raise UploadError("The staged files differ from the list for this version.")
        if (
            check_bytes
            and (staged / SUMS).read_bytes() != _sums(staged, storage.files).encode()
        ):
            raise UploadError("The staged files no longer match their SHA-256 sums.")
    except OSError as error:
        raise UploadError(
            f"The staged files cannot be checked ({type(error).__name__})."
        ) from None


def check_dated(staged: Path, name: str, storage: Storage, commands: Commands) -> None:
    """Check a dated version before a later firing copies it into latest.

    Do this when an earlier firing put the dated version up and then failed
    to bring ``latest`` up to date. First check the staged folder, with its
    bytes, as :func:`check_staged` does. Then ask rclone to compare the
    staged folder with the dated folder on the storage.

    Parameters
    ----------
    staged : Path
        The staged folder of the version.
    name : str
        The dated name of the version.
    storage : Storage
        The storage.
    commands : Commands
        How the bot starts rclone.

    Raises
    ------
    UploadError
        If the staged files have changed, or the dated folder on the storage
        differs from them.
    """
    source = _target(storage, name)
    check_staged(staged, storage, check_bytes=True)
    _rclone(storage, commands, "check the saved version", "check", str(staged), source)


def refuse_if_there(name: str, storage: Storage, commands: Commands) -> None:
    """Refuse a version whose dated folder is on the storage already.

    This is the one look "is the folder there". It writes nothing. A name that
    differs only in capitals counts as the same folder.

    Parameters
    ----------
    name : str
        The name of the version, of the form that :func:`name_of` builds.
    storage : Storage
        The storage.
    commands : Commands
        How the bot starts ``rclone``.

    Raises
    ------
    ValueError
        If the name is not of the form of a version's name.
    VersionIsThereError
        If the folder is listed. Nothing was written.
    UploadError
        If the versions cannot be listed.
    """
    _check_name(name)
    _, listed = _rclone(
        storage,
        commands,
        "list the versions",
        "lsf",
        "--max-depth",
        "1",
        storage.versions.rstrip("/") + "/",
    )
    # Some storages show a name with its capitals but treat both spellings as one.
    if f"{name}/".casefold() in listed.casefold().splitlines():
        raise VersionIsThereError(
            f"The version {name} is there already on the storage, maybe half "
            "copied by an earlier run that failed; nothing was written. "
            "A person must look at that folder."
        )


def put_up(
    staged: Path,
    name: str,
    storage: Storage,
    commands: Commands,
    *,
    resume: bool = False,
) -> None:
    """Copy a staged folder into a dated folder, and check it.

    A dated folder is written until its first whole check, and never after.
    Without ``resume``, the versions are listed first (:func:`refuse_if_there`)
    and a folder that is there is refused. ``resume`` is for the one version
    that the caller knows it began to write: it makes no look, and the folder
    that is there is filled and checked again. The copy compares by hash, so
    a file of the same size and time but other bytes is written again.

    Parameters
    ----------
    staged : Path
        The folder to upload. Nothing else goes up.
    name : str
        The name of the version, of the form that :func:`name_of` builds.
    storage : Storage
        The storage.
    commands : Commands
        How the bot starts ``rclone``.
    resume : bool
        If True, the look is not made and a folder that is there is not refused.

    Raises
    ------
    ValueError
        If the name is not of the form of a version's name.
    VersionIsThereError
        If ``resume`` is False and the folder is there. Nothing was written.
    UploadError
        If the staged folder is wrong, the versions cannot be listed, or the
        copy or the check fails. Nothing later is then called.
    """
    target = _target(storage, name)
    check_staged(staged, storage)
    if not resume:
        refuse_if_there(name, storage, commands)
    stays = "the dated folder stays on the storage as it is, and the next try can go on with it"
    _rclone(
        storage,
        commands,
        "copy the version",
        "copy",
        "--checksum",
        str(staged),
        target,
        after=stays,
    )
    _rclone(
        storage,
        commands,
        "check the version",
        "check",
        str(staged),
        target,
        after=stays,
    )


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
    source = _target(storage, name)
    latest = _latest_target(storage)
    _rclone(
        storage,
        commands,
        "copy the version into latest",
        "copy",
        "--checksum",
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
        "--checksum",
        f"{source}/{NOTE}",
        f"{latest}/{NOTE}",
    )
    _rclone(storage, commands, "check latest", "check", source, latest)


def runs_to_copy(sync_folder: Path, *, after: str, through: str) -> list[str]:
    """Find the runs between two known marks in the sync's store.

    Both marks must be runs that ended as done, and ``through`` must be
    the last such run. The runs between them are read whatever phase they
    ended in. A run that ended as stopped (ended by hand, or
    by the next run) may have made moves before it ended. Its files must
    reach the storage copy too. ``what_runs_moved`` reads only the moves
    that were made. The store is read without writing beside it, so the
    caller holds the sync's lock shared (the firing does), or gives this
    function while no ``gex sync`` command runs (a person does).

    Parameters
    ----------
    sync_folder : Path
        The sync's folder.
    after : str
        The last run already copied. A run that ended as done.
    through : str
        The last run to copy, included. The last run that ended as done.

    Returns
    -------
    list of str
        Every run of the kind run after ``after``, up to ``through``, in
        order of their ids, even when two began in the same second.

    Raises
    ------
    UploadError
        If the store cannot be read or either mark does not fit it.
    """
    try:
        with contextlib.closing(
            connect_writing_nothing(SourceLayout(sync_folder).store, timeout=5)
        ) as store:
            found = [
                (number, model.run_name(start, number), phase)
                for number, start, phase in store.execute(
                    "SELECT run_id, started_at, phase FROM run WHERE kind = ?"
                    " ORDER BY run_id",
                    (model.KIND_RUN,),
                )
            ]
    except (sqlite3.Error, OSError) as error:
        raise UploadError(
            f"The runs could not be read ({type(error).__name__})."
        ) from None
    done = [name for _, name, phase in found if phase == model.DONE]
    if after not in done or through != done[-1]:
        raise UploadError(
            "The copy mark or the last run does not match the sync's store."
        )
    names = [name for _, name, _ in found]
    return names[names.index(after) + 1 : names.index(through) + 1]


def _places_of_the_moves(sync_folder: Path, runs: Sequence[str]) -> set[str]:
    """Read the store and work out the places that the made moves of the runs name.

    The only reader of the moves, for ``what_runs_moved`` and
    ``places_not_there``. Read only the actions that have a ``done_at``. In
    each run, take away the old places before adding the new ones. Check the
    form of each place. Look at no file. The store is read without writing
    beside it, so the caller holds the sync's lock shared (the firing does),
    or gives this function while no ``gex sync`` command runs (a person does).

    Parameters
    ----------
    sync_folder : Path
        The sync's folder.
    runs : sequence of str
        The runs in order, as returned by ``runs_to_copy``.

    Returns
    -------
    set of str
        The places, relative to the sync's folder.

    Raises
    ------
    UploadError
        If the store cannot be read or a move is incomplete or has a bad
        place. Its words hold no path.
    """
    layout = SourceLayout(sync_folder)
    places: set[str] = set()
    try:
        with contextlib.closing(
            connect_writing_nothing(layout.store, timeout=5)
        ) as store:
            for name in runs:
                if not RUN_NAME.fullmatch(name):
                    raise UploadError("The name of a run cannot be read.")
                number = int(name.rsplit("-", 1)[1])
                run = model.Run(number, model.KIND_RUN, name, model.DONE, "", ())
                added: set[str] = set()
                moves = store.execute(
                    "SELECT kind, source, target FROM action WHERE run_id = ? AND done_at IS NOT NULL",
                    (number,),
                )
                for kind, source, target in moves:
                    if kind == model.MARK:
                        continue
                    if kind in (model.ARCHIVE, model.RENAME):
                        if not source:
                            raise UploadError(f"A move of run {name} has no source.")
                        places.discard(source)
                    if kind == model.ARCHIVE:
                        added.add(archive_place(run, source))
                        added.add(f"archive/{name}/{MANIFEST}")
                    elif kind in (model.FETCH, model.RENAME) and target:
                        added.add(target)
                    else:
                        raise UploadError(f"A move of run {name} cannot be read.")
                if any("\n" in place or "\r" in place for place in added):
                    raise UploadError(f"A place of run {name} holds a line break.")
                places.update(added)
        for place in places:
            parts = place.split("/")
            if parts[0] not in ("mirror", "archive") or any(
                p in ("", ".", "..") for p in parts
            ):
                raise UploadError("A move names a place outside the mirror or archive.")
    except (sqlite3.Error, OSError, SyncStop, ValueError, OverflowError) as error:
        raise UploadError(
            f"The moves could not be checked ({type(error).__name__})."
        ) from None
    return places


def _is_a_regular_file(path: Path) -> bool:
    """Tell whether a path is a regular file and not a link.

    Parameters
    ----------
    path : Path
        The path to look at.

    Returns
    -------
    bool
        True for a regular file; False for a link or a path that is not there.
    """
    return path.is_file() and not path.is_symlink()


def what_runs_moved(sync_folder: Path, runs: Sequence[str]) -> list[str]:
    """Name the files that the runs moved, read from the sync's store.

    Read only the actions that have a ``done_at``: a move that was never
    made is left out, also in a run that ended as stopped. For each
    archive, add the manifest of the run. In each run, take away the old
    places before adding the new ones. So both ends of a swap are kept, and
    the new file is kept when a fetch writes over an old one. A later move
    can explain why an earlier file is gone. Any other file that is missing
    or is a link stops the copy.

    Parameters
    ----------
    sync_folder : Path
        The sync's folder.
    runs : sequence of str
        The runs in order, as returned by ``runs_to_copy``.

    Returns
    -------
    list of str
        The places to copy, each once.

    Raises
    ------
    UploadError
        If the store or a file cannot be read, or a move is incomplete.
    """
    places = _places_of_the_moves(sync_folder, runs)
    try:
        for place in places:
            if not _is_a_regular_file(sync_folder / place):
                raise UploadError(
                    "A file due for the storage copy is missing or is a link."
                )
    except OSError as error:
        raise UploadError(
            f"The moves could not be checked ({type(error).__name__})."
        ) from None
    return sorted(places)


def places_not_there(sync_folder: Path, runs: Sequence[str]) -> list[str]:
    """Name the places of the moves that are not a regular file now.

    For a person who mends a copy that stopped, when ``what_runs_moved``
    said that a file is missing or is a link. It reads the same moves,
    the manifests of archives among them, and gives back the places that
    are missing or are a link. It reads the store only and writes nothing.

    The bot never calls this function. Its result holds names of files, and
    no error, line, memory or note of the bot may hold them. Read the result
    on the screen and paste it nowhere.

    Parameters
    ----------
    sync_folder : Path
        The sync's folder.
    runs : sequence of str
        The runs in order, as returned by ``runs_to_copy``.

    Returns
    -------
    list of str
        The places that are not a regular file, sorted, each once. Empty
        when every file is there.

    Raises
    ------
    UploadError
        If the store cannot be read or a move cannot be read. A missing
        file is not an error: it is listed.
    """
    places = _places_of_the_moves(sync_folder, runs)
    try:
        return sorted(p for p in places if not _is_a_regular_file(sync_folder / p))
    except OSError as error:
        raise UploadError(
            f"The moves could not be checked ({type(error).__name__})."
        ) from None


def _copy_target(storage: Storage) -> str:
    """Build the place of the storage copy. The only builder of it.

    Parameters
    ----------
    storage : Storage
        The storage.

    Returns
    -------
    str
        ``storage.mirror_copy``, with no ``/`` at its end.

    Raises
    ------
    UploadError
        If the storage keeps no copy.
    """
    if storage.mirror_copy is None:
        raise UploadError("The storage keeps no copy of the mirror.")
    return storage.mirror_copy.rstrip("/")


_LIST_PREFIX = "copy-list-"
_LIST_SUFFIX = ".txt"
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_LIST_NAME = re.compile(
    re.escape(_LIST_PREFIX)
    + "[0-9]{8}T[0-9]{6}Z"  # the form of _STAMP_FORMAT
    + "-[0-9a-f]{16}"  # secrets.token_hex(8)
    + re.escape(_LIST_SUFFIX)
)
"""The one form of the name of a list, as :func:`_a_list_name` builds it."""


def _a_list_name() -> str:
    """Make the name of a new list: the time and random letters.

    Returns
    -------
    str
        ``copy-list-<UTC time>-<16 letters and digits>.txt``.
    """
    stamp = datetime.now(UTC).strftime(_STAMP_FORMAT)
    return f"{_LIST_PREFIX}{stamp}-{secrets.token_hex(8)}{_LIST_SUFFIX}"


def _remove_stale_lists(folder: Path) -> None:
    """Remove the lists that a firing cut off left in the folder.

    Only a regular file whose whole name has the form of :func:`_a_list_name`
    (``_LIST_NAME``) is removed. A folder, a symbolic link (it is never
    followed) and every other name stay. The bot's lock is held, so no other firing uses a list.

    Parameters
    ----------
    folder : Path
        The folder of the lists.

    Raises
    ------
    OSError
        If the folder cannot be read or a list cannot be removed.
    """
    if not folder.is_dir():
        return
    for entry in folder.iterdir():
        if not _LIST_NAME.fullmatch(entry.name):
            continue
        if stat.S_ISREG(entry.lstat().st_mode):
            entry.unlink()


def _write_the_list(places: Sequence[str], path: Path) -> None:
    """Write the places, one a line, into a new file that only its owner reads.

    Parameters
    ----------
    places : Sequence[str]
        The places.
    path : Path
        The new file. It is never written over: it must not be there.
    """
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write("\n".join(places) + "\n")


def copy_what_runs_moved(
    sync_folder: Path,
    places: Sequence[str],
    storage: Storage,
    commands: Commands,
    *,
    list_folder: Path,
) -> None:
    """Add some files of the mirror and the archive to the storage copy, and check them.

    It adds and writes over, and never deletes or renames on the storage.
    The list of places is a file in ``list_folder`` that only its owner can
    read, and it is removed when the calls end, also when one fails or
    raises. A list that an earlier firing left (a kill can leave one) is
    removed first. The names of the files go into no error. When both calls
    have passed, every place is looked at once more: a file that changed
    place while the copy ran is an error. The copy counts as failed, and the
    next firing tries it again.

    Parameters
    ----------
    sync_folder : Path
        The sync's folder: the places are relative to it.
    places : Sequence[str]
        The places to copy. With none, nothing is copied.
    storage : Storage
        The storage. Its ``mirror_copy`` is the target.
    commands : Commands
        How the bot starts ``rclone``.
    list_folder : Path
        The folder where the list of places is written.

    Raises
    ------
    UploadError
        If the storage keeps no copy, the copy or the check fails (the check
        is not called after a copy that failed), a file is not there after
        the calls, or a file of the disk cannot be read or written (the
        words give the class of the error only).
    """
    try:
        _remove_stale_lists(list_folder)
    except OSError as error:
        raise UploadError(
            f"A list of an earlier copy could not be removed: {type(error).__name__}."
        ) from None
    if not places:
        return
    target = _copy_target(storage)
    listed = list_folder / _a_list_name()
    try:
        _write_the_list(places, listed)
        _rclone(
            storage,
            commands,
            "copy the files of the runs",
            "copy",
            "--checksum",
            "--files-from-raw",
            str(listed),
            "--no-traverse",
            str(sync_folder),
            target,
        )
        _rclone(
            storage,
            commands,
            "check the files of the runs",
            "check",
            "--files-from-raw",
            str(listed),
            str(sync_folder),
            target,
        )
        if not all((sync_folder / place).is_file() for place in places):
            raise UploadError(
                "A file changed place while the copy ran. The copy is tried again."
            )
    except OSError as error:
        raise UploadError(
            f"The copy could not be made: {type(error).__name__}."
        ) from None
    finally:
        with contextlib.suppress(OSError):
            listed.unlink()
