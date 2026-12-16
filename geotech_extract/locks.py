"""A lock on a file that many may hold shared, or one alone.

Two things have such a lock: the folder of a sync, by its file
``<root>/nzgd/state/lock``, and a registry of ids, by the file beside it whose
name ends ``.lock``. A command that writes holds it alone; a command that only
reads holds it shared, beside other readers. A command takes the lock at once,
or is refused with :class:`LockHeldError`, whose words name who holds it: it
never waits. Start at :func:`hold`.

Where it sits in a run: ``gex sync run`` and ``gex sync verify``, with
``--abandon`` too, hold the sync's lock alone for the whole call
(``sync/run.py::run``, ``sync/verify.py::verify``). ``gex extract`` and
``gex index`` hold it shared while they read the mirror or the catalog
(``sync/reading.py::holding_the_mirrors_read``,
``cli.py::_holding_the_catalogs_read``; both use
``sync/reading.py::hold_for_reading``). ``gex build-db`` and
``gex restore-registry`` hold the lock of the registry of ids alone
(``registry_place.holding_the_registry``). The bot holds the sync's lock
shared, under the name ``gex bot copy``, while it copies files to the storage
(``bot/firing.py``); other readers can work, and a ``gex sync run`` given by
hand is refused until the copy ends. ``gex sync status`` only looks, with
:func:`held_alone` and :func:`noted_holders`. The bot also asks :func:`in_use`
before it gives a run: see there. This file calls the
standard library, ``fileio.atomic_path`` and ``times.utc_text``.

When you would change it: rarely. A new command that reads a sync's mirror
needs no change here: it holds the lock shared through :func:`hold`, as
``sync/reading.py`` does. Change this file only when the way a lock is held
must change, such as who may hold it without the right to write.

**This file is delicate.** It decides who may read or change the mirror.
What it guarantees:

- A hold never waits: it is taken at once, or refused.
- Many may hold the lock shared, or one alone, never both at once.
- The lock is let go when its holder's process ends, however it ends. A
  child made by fork shares the hold; this is how ``flock`` works, and no
  test holds it.
- A shared hold needs no right to write, and :func:`held_alone` and
  :func:`noted_holders` write nothing.

The tests that pin the rest are in ``tests/test_locks.py``, among them
``test_noted_holders_reads_the_notes_and_writes_nothing``. How the sync
uses the lock is pinned by ``tests/sync/test_reading.py``,
``tests/sync/test_status.py`` and
``test_a_second_run_while_the_lock_is_held_is_refused`` in
``tests/sync/test_run.py``.

Be careful: the words of a refusal, such as
``the lock <path> cannot be held exclusively now`` and
``a process that left no note``, are quoted by the guides, some as headings
of the recipes ``docs/tasks/recover-a-stopped-sync.md`` and
``docs/tasks/run-a-sync-and-a-build.md``: change the guides with them.
Before you change this file, read "The lock and the sweep" in
``docs/how-the-sync-works.md``, and run the tests named here.

The details follow. The lock is ``fcntl.flock`` on the lock file, taken
without waiting. The kernel releases it when the last open copy of the
holder's descriptor is closed, so also when the holder's process ends,
however it ends. A child
made by fork shares its parent's hold, and the lock is free only once that
child has ended too.

Each holder leaves a note beside the lock, in ``<lock>.holders/``, holding
its own words, its process id and the time it took the lock, so that a
refusal can say who is in the way. A note is written after the lock is taken
and removed before it is released. A process that ends inside its block
leaves its note behind; a refusal passes over the notes of processes that
have ended, and removes them. The notes assume that every holder runs on
this machine: a process id means nothing elsewhere.

A shared hold needs no write access, so that a reader under another
account than the one that owns a sync's folder can hold that sync's lock:
it opens the lock file to read only where it cannot write it, and holds the
lock without a note where it cannot write one. A hold alone needs write
access, as it always did.

:func:`held_alone` looks, for ``gex sync status``: it tells whether one
holds the lock alone at this instant, and who. It opens the lock file for
reading only, holds the lock shared for an instant, without waiting, and
makes, writes and removes nothing, so that an account that may read a sync's
folder but not write in it can ask. :func:`noted_holders` reads the notes
alone, for the readers that hold the lock shared, and writes nothing either.
"""

import errno
import fcntl
import json
import logging
import os
import secrets
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.fileio import atomic_path
from geotech_extract.times import utc_text

_logger = logging.getLogger(__name__)

# Above this a process id cannot be one; os.kill would overflow on it.
_LARGEST_PROCESS_ID = 2**31 - 1


class LockHeldError(RuntimeError):
    """Raised when a lock cannot be taken at once because others hold it."""


class NoLockFileError(OSError):
    """Raised when a shared hold finds no lock file, and this account cannot make one."""


@dataclass(frozen=True)
class Note:
    """What a holder of a lock says of itself, in its note beside the lock.

    Parameters
    ----------
    holder : str
        The holder's words.
    pid : int
        The id of the holder's process.
    since : str
        When it took the lock, in UTC.
    """

    holder: str
    pid: int
    since: str


@contextmanager
def hold(path: Path, *, shared: bool, holder: str) -> Generator[None, None, None]:
    """Hold a lock for the duration of a block, without waiting for it.

    Many may hold the lock shared at once, or one may hold it alone. Two
    holds in one process are two holders, and refuse each other as two
    processes would. The lock is released on leaving the block, also by an
    exception, and when the process ends.

    A shared hold needs no write access: where this account cannot write
    the lock file, it is opened to read only (:func:`_open_to_share`), and
    where it cannot write its note, it holds the lock without one. So a
    reader under another account than the one that owns a sync's folder
    keeps the sync out all the same. A hold alone needs write access.

    Parameters
    ----------
    path : Path
        The lock file. It is made if absent, where this account may; its
        folder must exist. A symbolic link at its name is not followed.
    shared : bool
        True to hold the lock beside other shared holders, False to hold it
        alone.
    holder : str
        Words that tell the user of a refused command who holds the lock,
        such as the command and its workspace. They are written to a note
        beside the lock, so they must hold nothing secret.

    Yields
    ------
    None
        Control, while the lock is held.

    Raises
    ------
    LockHeldError
        If the lock is held in a way that excludes this hold. The message
        names ``path`` and, for each holder whose process is alive, its
        words, its process id and the time it took the lock.
    FileNotFoundError
        If the folder of ``path`` does not exist.
    NoLockFileError
        For a shared hold, if the lock file is not there and this account
        cannot make it. The message says who makes it, and where: not on a
        file system mounted to be read only.
    OSError
        If a symbolic link is at the name of ``path`` (``ELOOP``): nothing is
        opened through it. For a hold alone, also if this account cannot
        write the lock file or its note.
    """
    if shared:
        descriptor = _open_to_share(path)
    else:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666)
    try:
        operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(descriptor, operation | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LockHeldError(_refusal(path, shared=shared)) from error
        note: Path | None = (
            _notes_folder(path) / f"{os.getpid()}-{secrets.token_hex(8)}.json"
        )
        try:
            if shared:
                note = _note_if_it_can_be_written(path, note, holder)
            else:
                _write_note(note, holder)
            _logger.debug("holding %s (%s) for %s", path, _mode(shared), holder)
            yield
        finally:
            # A note left behind must not hide what ended the block.
            try:
                if note is not None:
                    note.unlink(missing_ok=True)
            except OSError as error:
                _logger.warning("could not remove the note %s: %s", note, error)
    finally:
        os.close(descriptor)


def in_use(path: Path) -> bool:
    """Check for a holder, including a reader unable to leave a note.

    Try the lock alone, without waiting, and let it go at once. The bot uses
    this where ``gex sync status`` lists no reader: a reader that cannot
    write a note (an account with no right to write there) is then still
    found. The sync takes its own lock when it runs.

    A command that asks for the lock in that very instant is refused, and
    the words of its refusal then say ``a process that left no note``.

    Parameters
    ----------
    path : Path
        The sync's lock on the local disk.

    Returns
    -------
    bool
        True if a reader or a writer holds it now.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(descriptor)
    return False


def held_alone(path: Path) -> list[Note] | None:
    """Tell, without waiting and without writing, whether one holds a lock alone.

    The lock file is opened for reading only, without following a symbolic
    link at its name, and the lock is asked for shared, without waiting. If
    it is granted, it is let go at once: the lock was free, or held shared
    by readers such as ``gex extract``. If it is refused, a holder has it
    alone. No file and no note is made, and no note is removed: a note of a
    process that has ended is only passed over.

    The lock is held for an instant: a command that asks for it alone in
    that instant is refused, as it would be beside any reader.

    Parameters
    ----------
    path : Path
        The lock file.

    Returns
    -------
    list of Note or None
        None if the lock file is not there, or the lock is not held alone.
        Otherwise the note of each holder whose process is alive (its words,
        its process id and since when it holds the lock), in the order they
        took it; an empty list if the holder left no note.

    Raises
    ------
    OSError
        If the lock file cannot be opened for reading, or a symbolic link is
        at its name (``ELOOP``).
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _holders(_notes_folder(path), remove_dead=False)
        # Granted: closing the file, below, lets it go.
        return None
    finally:
        os.close(descriptor)


def noted_holders(path: Path) -> list[Note] | None:
    """Read the notes of a lock's holders whose process is alive, writing nothing.

    The lock itself is not asked for: where :func:`held_alone` found it not
    held alone, these are the holders that share it, such as ``gex index``
    and ``gex extract``. The notes of processes that have ended are passed
    over and left.

    Parameters
    ----------
    path : Path
        The lock file.

    Returns
    -------
    list of Note or None
        The notes, in the order their holders took the lock; an empty list
        if there are none, or no folder of notes. None if the folder of the
        notes cannot be read.
    """
    folder = _notes_folder(path)
    try:
        os.listdir(folder)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    return _holders(folder, remove_dead=False)


_NO_WRITE_ACCESS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})
"""What opening a file to write answers where this account may not write it:
no permission, or a file system mounted read-only."""


def _open_to_share(path: Path) -> int:
    """Open a lock file to hold it shared, read-only where this account cannot write it.

    A reader under another account than the one that owns a sync's folder
    may read the folder and not write in it. ``flock`` needs only a file
    open for reading, so the lock is held shared all the same, and keeps the
    sync out as any reader does. Only the locks of a sync are held shared.

    Parameters
    ----------
    path : Path
        The lock file. A symbolic link at its name is not followed.

    Returns
    -------
    int
        The open file's descriptor: open to read and write, the file made if
        absent, where this account may; else open to read only.

    Raises
    ------
    NoLockFileError
        If the lock file is not there, and this account cannot make it,
        with other words where the file system is mounted to be read only.
    OSError
        If it cannot be opened, even to read, or a symbolic link is at its
        name (``ELOOP``).
    """
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666)
    except OSError as error:
        if error.errno not in _NO_WRITE_ACCESS:
            raise
        cannot_write = error
    try:
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if cannot_write.errno == errno.EROFS:
            # Not even the owner can make it on this mount.
            raise NoLockFileError(
                f"the lock {path} is not there, and it cannot be made"
                f" ({cannot_write.strerror}): its folder is on a file system mounted"
                " to be read only. The account that owns the folder makes it with"
                " any gex index or gex sync run, where the folder can be written"
            ) from cannot_write
        raise NoLockFileError(
            f"the lock {path} is not there, and this account cannot make it"
            f" ({cannot_write.strerror}): the account that owns its folder makes"
            " it with any gex index or gex sync run there"
        ) from cannot_write


def _note_if_it_can_be_written(lock: Path, note: Path, holder: str) -> Path | None:
    """Write a shared holder's note where this account can, and go on without one where not.

    A reader that may not write beside the lock still holds it; it is then
    named in a refusal as a process that left no note, and ``gex sync
    status`` does not list it. No write access (:data:`_NO_WRITE_ACCESS`) is
    said at debug level only: it is what such a reader meets. Any other
    error, such as a full disk, is said as a warning, and the lock is held
    all the same.

    Parameters
    ----------
    lock : Path
        The lock file, for the words of a warning.
    note : Path
        Where the note goes.
    holder : str
        The holder's words.

    Returns
    -------
    Path or None
        The note, or None if it could not be written.
    """
    try:
        _write_note(note, holder)
    except OSError as error:
        if error.errno in _NO_WRITE_ACCESS:
            _logger.debug("holding %s shared with no note: %s", note.parent, error)
        else:
            # Not what a reader under another account meets: a full disk, or
            # a fault of the disk. The lock is held all the same.
            _logger.warning(
                "the lock %s is held shared without a note, which could not be"
                " written: %s",
                lock,
                error,
            )
        return None
    return note


def _mode(shared: bool) -> str:
    """Name the way a lock is held.

    Parameters
    ----------
    shared : bool
        Whether it is held shared.

    Returns
    -------
    str
        ``"shared"`` or ``"exclusively"``.
    """
    return "shared" if shared else "exclusively"


def _notes_folder(path: Path) -> Path:
    """Find the folder of the holders' notes of a lock.

    Parameters
    ----------
    path : Path
        The lock file.

    Returns
    -------
    Path
        ``<path>.holders`` beside the lock file.
    """
    return path.with_name(f"{path.name}.holders")


def _write_note(note: Path, holder: str) -> None:
    """Write a holder's note, which readers only ever see complete.

    Parameters
    ----------
    note : Path
        Where the note goes; its folder is made if absent.
    holder : str
        The holder's words.
    """
    note.parent.mkdir(exist_ok=True)
    since = utc_text(time.time())
    content = {"holder": holder, "pid": os.getpid(), "since": since}
    # The note's name is this hold's own, so it is written by a rename, which
    # every filesystem has, and not by a hard link.
    with atomic_path(note) as part:
        part.write_text(json.dumps(content), encoding="utf-8")


def _refusal(path: Path, *, shared: bool) -> str:
    """Say why a lock cannot be taken, and who holds it.

    Parameters
    ----------
    path : Path
        The lock file.
    shared : bool
        Whether the refused hold was shared.

    Returns
    -------
    str
        The words of the refusal.
    """
    present = _holders(_notes_folder(path), remove_dead=True)
    if present:
        held_by = "; ".join(
            f"{note.holder} (process {note.pid}, since {note.since})"
            for note in present
        )
    else:
        held_by = "a process that left no note"
    return (
        f"the lock {path} cannot be held {_mode(shared)} now: it is held by {held_by}"
    )


def _holders(folder: Path, *, remove_dead: bool) -> list[Note]:
    """Read the notes of the holders whose process is alive.

    Notes that cannot be read are passed over and left. Those of processes
    that have ended are passed over too; a refusal removes them, if it can,
    and :func:`held_alone`, which writes nothing, leaves them.

    Parameters
    ----------
    folder : Path
        The folder of the notes; it may be absent.
    remove_dead : bool
        True to remove the notes of processes that have ended.

    Returns
    -------
    list of Note
        The notes, in the order their holders took the lock.
    """
    present: list[Note] = []
    for path in sorted(folder.glob("*.json")):
        note = _read_note(path)
        if note is None:
            continue
        if not _process_exists(note.pid):
            if remove_dead:
                # A refusal is not to fail on tidying, such as in a folder of
                # another user.
                with suppress(OSError):
                    path.unlink()
                    _logger.debug("removed %s: process %d has ended", path, note.pid)
            continue
        present.append(note)
    return sorted(present, key=lambda note: (note.since, note.pid, note.holder))


def _read_note(path: Path) -> Note | None:
    """Read a holder's note.

    Parameters
    ----------
    path : Path
        The note.

    Returns
    -------
    Note or None
        The note, or None if it is gone or does not hold a holder's words, a
        process id and a time.
    """
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(content, dict):
        return None
    holder, pid, since = content.get("holder"), content.get("pid"), content.get("since")
    if (
        not isinstance(holder, str)
        or not isinstance(since, str)
        or not isinstance(pid, int)
        or isinstance(pid, bool)
        or not 0 < pid <= _LARGEST_PROCESS_ID
    ):
        return None
    return Note(holder=holder, pid=pid, since=since)


def _process_exists(pid: int) -> bool:
    """Tell whether a process of this id is alive on this machine.

    Parameters
    ----------
    pid : int
        The process id, greater than zero.

    Returns
    -------
    bool
        False only if no process has this id. A process of another user
        counts as alive.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
