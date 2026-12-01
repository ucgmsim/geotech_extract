"""Safe file writes and moves, and file hashing.

A name that must not be replaced is given its file by a hard link
(``os.link``), which fails if the name exists, also when it appeared a
moment before; a rename would replace it without a word. The old name is
removed only after the link has been made. Both names are therefore on one
filesystem, and that filesystem must support hard links (those of Linux and
macOS do); across filesystems the link fails with ``OSError``.
"""

import errno
import hashlib
import os
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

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
