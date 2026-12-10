"""Safe file writes and moves, a name's own state, empty folders, and file hashing.

A file that the package writes takes its name only when it is whole:
:func:`atomic_path` (and :func:`writing_text`, for text) has it written under
a temporary name that ends in ``.part``, puts it on the disk, and only then
renames it. :func:`move_new` moves a file to a name that must not exist yet.
:func:`sha256_file` gives the hash that the statements and the databases
record of a file.

Where it sits in a run: nearly every step that writes a file calls
:func:`atomic_path`, from ``gex extract`` to ``gex vs30`` and the sync. Only
the sync calls :func:`move_new`.

Be careful: this is one of the delicate files of the sync
(docs/how-the-sync-works.md). Every move in the mirror is made by
:func:`move_new`, which refuses a name that exists, so that no file of the
mirror is written over without a copy in the archive.
``tests/test_fileio.py`` pins each rule.

The details follow. A name that must not be replaced is given its file by a
hard link (``os.link``), which fails if the name exists, also when it
appeared a moment before; a rename would replace it without a word. The old
name is removed only after the link has been made. Both names are therefore
on one filesystem, and that filesystem must support hard links (those of
Linux and macOS do); across filesystems the link fails with ``OSError``.
"""

import errno
import hashlib
import os
import re
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

_CHUNK_BYTES = 1 << 20

# What a filesystem that cannot flush a folder answers to the attempt.
_NO_FOLDER_FLUSH = frozenset({errno.EINVAL, errno.ENOTSUP})

# Whether os.link must be left to follow a symbolic link: only where the
# platform cannot be asked not to. Linux's link(2) never follows one, but
# that is the platform's way, not a promise of os.link's default.
_LINK_FOLLOWS = os.link not in os.supports_follow_symlinks


@contextmanager
def atomic_path(
    final_path: Path, *, overwrite: bool = True
) -> Generator[Path, None, None]:
    """Write a file so that readers only ever see it complete.

    The caller writes to the yielded temporary path. On a clean exit the
    temporary file is flushed to disk and given the name ``final_path``, and
    then the folder is flushed to disk so that the new name is kept. If the
    block raises, the temporary file is removed and any existing
    ``final_path`` is left untouched.

    Parameters
    ----------
    final_path : Path
        Where the finished file must end up.
    overwrite : bool, default True
        Whether a file already at ``final_path`` is replaced. If False, a
        file at ``final_path`` when the block ends, including one that
        appeared while it ran, is left as it is and the written file is
        removed.

    Yields
    ------
    Path
        A temporary path in the same directory as ``final_path``, whose name
        ends with ``.part``.

    Raises
    ------
    FileNotFoundError
        If the block exits cleanly without having written the temporary file.
    FileExistsError
        If ``overwrite`` is False and a file is at ``final_path`` when the
        block ends.
    """
    temporary_path = final_path.with_name(
        f"{final_path.name}.{secrets.token_hex(8)}.part"
    )
    try:
        yield temporary_path
        with temporary_path.open("rb+") as written:
            os.fsync(written.fileno())
        if overwrite:
            os.replace(temporary_path, final_path)
        else:
            os.link(temporary_path, final_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    flush_folder(final_path.parent)


def leftovers_of(final: Path) -> list[Path]:
    """Find what a run that was killed left beside a file it writes.

    A run killed outright (``kill -9``, a power cut) cleans nothing up: the
    file it was writing stays under its temporary name. ``gex build-db``
    and ``gex curate`` remove, when they start, what is left so of their own
    files.

    Parameters
    ----------
    final : Path
        The database or a report.

    Returns
    -------
    list[Path]
        The files of its folder named as a run names what it writes before
        it puts it in place (``<name>.<16 hex>.part``, as :func:`atomic_path`
        names it, and such a file's own ``.<16 hex>.part`` and the journal
        of a database written so) or what it keeps aside while it does
        (``<name>.<16 hex>.old``): nothing else. The hex is in lower case,
        as :mod:`secrets` writes it. A folder of such a name is passed over.
        A symbolic link of such a name to a file is listed as a file: it is
        the link that its caller removes, never what it points to.
    """
    if not final.parent.is_dir():
        return []
    pattern = re.compile(
        rf"{re.escape(final.name)}\.[0-9a-f]{{16}}\."
        r"(?:old|part(?:\.[0-9a-f]{16}\.part)?(?:-journal)?)"
    )
    return [
        path
        for path in final.parent.iterdir()
        if path.is_file() and pattern.fullmatch(path.name)
    ]


@contextmanager
def writing_text(final_path: Path) -> Generator[TextIO, None, None]:
    """Write a text file so that readers only ever see it complete.

    The file is written through :func:`atomic_path`: it takes its name only
    when the block ends without an error, and a block that fails leaves the
    file that was there, or none.

    Parameters
    ----------
    final_path : Path
        Where the finished file must end up; its folder exists.

    Yields
    ------
    TextIO
        The temporary file, opened to write text in UTF-8 with line ends as
        written (``newline=""``, as the ``csv`` module wants), closed when
        the block ends.
    """
    with (
        atomic_path(final_path) as temporary,
        temporary.open("w", newline="", encoding="utf-8") as stream,
    ):
        yield stream


def lstat_or_none(path: Path) -> os.stat_result | None:
    """Read a name's own state, a symbolic link not followed.

    Parameters
    ----------
    path : Path
        The name.

    Returns
    -------
    os.stat_result or None
        Its state; None if nothing has that name (``FileNotFoundError``, or
        ``NotADirectoryError`` for a name under a file).

    Raises
    ------
    OSError
        If the state cannot be read for another reason.
    """
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def remove_if_empty(folder: Path) -> bool:
    """Remove a folder if it holds nothing.

    The folder is looked into, and removed only if it showed no entry. Its
    parent is not flushed: a caller that needs the removal kept flushes it.

    Parameters
    ----------
    folder : Path
        The folder.

    Returns
    -------
    bool
        True if it was removed; False if it holds an entry.

    Raises
    ------
    OSError
        As ``os.scandir`` and ``os.rmdir`` raise it: if the folder is not
        there, is no folder, cannot be read, or gained an entry between the
        look and the removal.
    """
    with os.scandir(folder) as entries:
        if next(entries, None) is not None:
            return False
    os.rmdir(folder)
    return True


def move_new(source: Path, target: Path) -> None:
    """Move a file to a name that must not yet exist.

    The file is linked at ``target`` and the target's folder flushed to disk
    before ``source`` is removed and its folder flushed, so that a crash at
    any moment leaves the file under at least one of its names. No folder is
    made. A symbolic link is moved as the link it is, not followed, where the
    platform can be asked so (Linux and macOS can).

    Parameters
    ----------
    source : Path
        The file to move.
    target : Path
        Its new name, in a folder that exists on the same filesystem.

    Raises
    ------
    FileExistsError
        If something is at ``target``; nothing is changed.
    FileNotFoundError
        If ``source`` or the folder of ``target`` does not exist; nothing is
        changed.
    OSError
        If the two are on different filesystems, or the filesystem has no
        hard links, or a step fails otherwise. If a step after the link
        fails, the file is left under both names.
    """
    os.link(source, target, follow_symlinks=_LINK_FOLLOWS)
    flush_folder(target.parent)
    os.unlink(source)
    flush_folder(source.parent)


def flush_folder(folder: Path) -> None:
    """Flush a folder's list of names to disk.

    A file that was made, renamed or removed is kept so only once its folder
    has been flushed. Some filesystems, such as some network and virtual
    ones, have no flush of a folder and refuse it with ``EINVAL`` or
    ``ENOTSUP``; that refusal is ignored, since on such a filesystem
    there is nothing more to be done, and every write of the package would
    otherwise fail there.

    Parameters
    ----------
    folder : Path
        The folder to flush.

    Raises
    ------
    OSError
        If the folder cannot be opened, or its flush fails for any other
        reason than that the filesystem has no such operation.
    """
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    except OSError as error:
        if error.errno not in _NO_FOLDER_FLUSH:
            raise
    finally:
        os.close(descriptor)


def sha256_file(path: Path) -> str:
    """Compute the SHA-256 digest of a file without loading it whole.

    Parameters
    ----------
    path : Path
        The file to hash.

    Returns
    -------
    str
        The digest as lowercase hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()
