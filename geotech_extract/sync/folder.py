"""The source's folder: what the mirror holds, and the paths a plan names.

A plan names each file by a short path inside the sync's folder, such as
``mirror/<record>/<name>``. This file makes those paths, turns them into
real paths (and refuses any path that would lead out of the folder), and
reads the names in the mirror once for the comparison. Each record's files
are in a folder named by the record's id.

Where it sits in a run: the comparison (``sync/compare.py``) calls
:func:`scan` and :func:`place`; the fetch, the apply (``sync/apply.py``,
``sync/apply_run.py``, ``sync/backing.py``), the check of a held file, the
plan and ``sync/rows.py`` use :func:`resolve`, :func:`staged_place` and the
other names here. It calls nothing of the sync but ``sync/errors.py``.

When you would change it: when the mirror must hold something that the
sync was not built for, or a plan must name a new kind of place.

Be careful: the words of the refusals of :func:`scan` are headings of the
recipe ``docs/tasks/recover-a-stopped-sync.md``, such as
``the mirror holds <name>, whose name is not UTF-8``. The tests are in
``tests/sync/test_folder.py``.

The details follow. A plan names a file by its path relative to the source's
folder, with ``/`` between the parts: ``mirror/<record>/<name>``
(:func:`place`, and its inverse :func:`stored_name_of`), ``archive/<run>/...``,
``staging/<record>/<name>`` (:func:`staged_place`, where a file fetched for a
place of the mirror waits). :func:`resolve` turns such a path into one under
the source's folder, and refuses any other.

:func:`scan` reads the names in the mirror once, and stops at what the sync
was not built for: a mirror that is not a folder, a folder inside a folder
of the mirror, or a name that a plan cannot hold (not UTF-8, or with a tab
or a line break; :func:`one_field`). A symbolic link is not followed: it is
an entry like a file. A folder of the mirror named by a record's id in
decimal is that record's (:func:`record_of`); any other entry is
:data:`NO_RECORD`'s.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.sync.errors import SyncStop

NO_RECORD = 0
"""The record of an action on an entry of the mirror that is no record's.

Record ids are 1 or more; 0 stands for an entry directly in the mirror, or
in a folder whose name is not a record's id in decimal.
"""

TOP_FOLDERS = ("mirror", "archive", "staging")
"""The folders of the source's folder that a plan's paths may be in."""


@dataclass(frozen=True, slots=True)
class Entry:
    """An entry of a folder of the mirror.

    Attributes
    ----------
    name : str
        Its name.
    regular : bool
        Whether it is a regular file (a symbolic link is not followed).
    """

    name: str
    regular: bool


def place(folder: int | str, name: str) -> str:
    """Give the place of a file in a folder of the mirror, as a plan names it.

    Parameters
    ----------
    folder : int or str
        The folder that holds it: a record's id, or the name of a folder.
    name : str
        Its name in that folder.

    Returns
    -------
    str
        ``mirror/<folder>/<name>``.
    """
    return f"mirror/{folder}/{name}"


def stored_name_of(record_id: int, target: str | None) -> str:
    """Give the name a place of the mirror gives a file in its record's folder.

    The inverse of :func:`place`, for a record.

    Parameters
    ----------
    record_id : int
        The record.
    target : str or None
        The target of a FETCH or RENAME of one of its files.

    Returns
    -------
    str
        Its last part.

    Raises
    ------
    ValueError
        If it is not ``mirror/<record>/<name>``.
    """
    prefix = f"mirror/{record_id}/"
    name = "" if target is None else target.removeprefix(prefix)
    if target is None or not target.startswith(prefix) or not name or "/" in name:
        raise ValueError(
            f"{target!r} is not a place in the folder of record {record_id}"
        )
    return name


def staged_place(target: str) -> str:
    """Give the place in staging of a file fetched for a place of the mirror.

    Parameters
    ----------
    target : str
        Its place in the mirror, ``mirror/<record>/<name>``.

    Returns
    -------
    str
        ``staging/<record>/<name>``.

    Raises
    ------
    SyncStop
        If the place is not that of a file in a record's folder of the
        mirror: three parts, the first ``mirror``, the second a record's id
        in decimal (:func:`record_of`), the last not empty, ``.`` or ``..``,
        and no NUL.
    """
    parts = target.split("/")
    if (
        len(parts) != 3
        or parts[0] != "mirror"
        or record_of(parts[1]) == NO_RECORD
        or parts[2] in ("", ".", "..")
        or "\0" in target
    ):
        raise SyncStop(
            f"{target!r} is not a place of a record's file in the mirror: no fetched"
            " file is staged for it"
        )
    return "/".join(["staging", *parts[1:]])


def resolve(root: Path, relative: str) -> Path:
    """Find the path under the source's folder that a plan's path names.

    The check is of the words alone: nothing is read.

    Parameters
    ----------
    root : Path
        The source's folder, ``<source.root>/<source>``.
    relative : str
        The path, as a plan names it: parts separated by ``/``, the first
        ``mirror``, ``archive`` or ``staging``.

    Returns
    -------
    Path
        ``root`` joined with the parts.

    Raises
    ------
    SyncStop
        If the path is empty, absolute, holds a NUL, a part that is empty,
        ``.`` or ``..``, does not begin with one of the three folders, or
        names one of them alone: it would leave the source's folder, or is
        not under one of the three.
    """
    parts = relative.split("/")
    why = None
    if "\0" in relative:
        why = "it holds a NUL"
    elif relative.startswith("/"):
        why = "it is absolute"
    elif any(part in ("", ".", "..") for part in parts):
        why = "a part of it is empty, '.' or '..'"
    elif parts[0] not in TOP_FOLDERS or len(parts) < 2:
        why = "it is not under mirror/, archive/ or staging/"
    if why is not None:
        raise SyncStop(
            f"the path {relative!r} is not one of the source's folder: {why}"
        )
    return root.joinpath(*parts)


def record_of(name: str) -> int:
    """Tell the record a folder of the mirror is named by.

    Parameters
    ----------
    name : str
        The folder's name.

    Returns
    -------
    int
        The record's id, if the name is an id of 1 or more in decimal
        (ASCII digits, no leading zero); else :data:`NO_RECORD`.
    """
    if name.isascii() and name.isdigit() and not name.startswith("0"):
        return int(name)
    return NO_RECORD


def one_field(text: str) -> bool:
    """Tell whether a text can stand as one field of a line of a plan.

    Parameters
    ----------
    text : str
        The text.

    Returns
    -------
    bool
        False if it holds a tab or a line break (any that ``str.splitlines``
        breaks at), or is empty.
    """
    return "\t" not in text and text.splitlines() == [text]


def check_name(relative: str) -> None:
    """Stop at a name of the mirror that a plan cannot hold.

    Parameters
    ----------
    relative : str
        The entry's path, relative to the source's folder.

    Raises
    ------
    SyncStop
        If the path is not UTF-8 (a name of undecodable bytes), or holds a
        tab or a line break.
    """
    try:
        relative.encode("utf-8")
    except UnicodeEncodeError:
        raise SyncStop(
            f"the mirror holds {relative!r}, whose name is not UTF-8: a plan cannot"
            " hold it"
        ) from None
    if not one_field(relative):
        raise SyncStop(
            f"the mirror holds {relative!r}, whose name has a tab or a line break:"
            " a plan cannot hold it"
        )


def scan(mirror: Path) -> tuple[list[str], dict[str, list[Entry]]]:
    """Read the names in the mirror, once.

    Parameters
    ----------
    mirror : Path
        The mirror's folder.

    Returns
    -------
    tuple[list[str], dict[str, list[Entry]]]
        The names of the entries directly in the mirror that are not
        folders, and, for each folder, by name, its entries.

    Raises
    ------
    SyncStop
        If the mirror is not a folder, a folder of it holds a folder, or a
        name cannot be held by a plan.
    """
    if not mirror.is_dir():
        raise SyncStop(f"the mirror {mirror} is not a folder")
    loose: list[str] = []
    folders: dict[str, list[Entry]] = {}
    with os.scandir(mirror) as entries:
        for entry in entries:
            check_name(f"mirror/{entry.name}")
            if not entry.is_dir(follow_symlinks=False):
                loose.append(entry.name)
                continue
            inside: list[Entry] = []
            with os.scandir(entry.path) as inner_entries:
                for inner in inner_entries:
                    relative = f"mirror/{entry.name}/{inner.name}"
                    check_name(relative)
                    if inner.is_dir(follow_symlinks=False):
                        raise SyncStop(
                            f"the mirror holds a folder inside a folder, {relative}:"
                            " the sync was not built for that"
                        )
                    inside.append(
                        Entry(inner.name, inner.is_file(follow_symlinks=False))
                    )
            folders[entry.name] = inside
    return loose, folders
