"""Small pieces of SQLite that the steps share.

A database that a step only reads is opened read-only, by the URI of its
real path, so that the step cannot write to it whatever it runs: the build
reads the registry, the curation the as-extracted database, the readers and
the Vs30 step a build's databases, the sync its store. A database is
attached read-only in the same way. Those that only read the sync's store
open it so that they write nothing beside it either
(:func:`connect_writing_nothing`), so that an account that may not write in
the sync's folder can read it.

This module imports nothing of the package, so that the sync and the readers
can use it without the shape of the databases.

Be careful: this is one of the delicate files of the sync
(docs/how-the-sync-works.md). :func:`connect_writing_nothing` mostly opens
the store as a file that does not change, which takes no lock: that is safe
only because each caller holds the sync's lock shared, or, as
``gex sync status`` does, looks at the lock before and after it reads.
``tests/test_sql.py`` pins that a database opened read-only is not written.
"""

import contextlib
import sqlite3
from collections.abc import Sized
from pathlib import Path


def read_only_uri(path: Path) -> str:
    """Give the URI that opens a database read-only.

    Parameters
    ----------
    path : Path
        The database.

    Returns
    -------
    str
        The ``file:`` URI of its real path (a symbolic link resolved), with
        ``mode=ro``: for :func:`connect_read_only` and for ``ATTACH``, which
        takes a URI where the connection was opened by one.
    """
    return f"{path.resolve().as_uri()}?mode=ro"


def connect_read_only(path: Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    """Open a database that the caller only reads.

    Parameters
    ----------
    path : Path
        The database.
    timeout : float, default 5.0
        How many seconds a statement waits for a lock that another holds
        (SQLite's own default unless given).

    Returns
    -------
    sqlite3.Connection
        A connection that cannot write; the caller closes it.

    Raises
    ------
    sqlite3.OperationalError
        If the file cannot be opened (it is not there: a read-only open
        makes nothing).
    """
    return sqlite3.connect(read_only_uri(path), uri=True, timeout=timeout)


def connect_writing_nothing(path: Path, *, timeout: float) -> sqlite3.Connection:
    """Open a database read-only, and write nothing beside it, where SQLite can.

    This is how the sync's store is opened by those that only read it:
    ``gex sync status``, and the steps that read a sync's mirror or catalog
    (``sync.reading.refuse_half_applied``, ``statements``). The store keeps
    a log of its latest changes beside it (``sync.sqlite-wal``) while a
    command has it open; the command writes them into the store and removes
    the log when it closes it. So a store with no log, or an empty one,
    holds every change, and is opened ``immutable``: nothing beside it is
    read or made, and it opens in a folder this account may not write in.
    A log with changes in it, or a journal (``sync.sqlite-journal``), was
    left by a command cut off (:func:`left_by_a_command_cut_off`): SQLite
    must read it too, and to do so it may need to write beside the store.

    ``immutable`` tells SQLite that the file does not change while it is
    open, so it takes no lock on it. The caller must know that no command
    writes it meanwhile: the steps hold the sync's lock shared, which keeps
    every ``gex sync`` command out, and ``gex sync status`` looks at the
    lock before and after it reads.

    Parameters
    ----------
    path : Path
        The database.
    timeout : float
        How many seconds a statement waits for a lock that another holds,
        where the database is not opened ``immutable``.

    Returns
    -------
    sqlite3.Connection
        A connection that cannot write; the caller closes it.

    Raises
    ------
    sqlite3.Error
        If the file cannot be opened.
    """
    uri = read_only_uri(path)
    if not left_by_a_command_cut_off(path):
        uri += "&immutable=1"
    return sqlite3.connect(uri, uri=True, timeout=timeout)


def left_by_a_command_cut_off(path: Path) -> bool:
    """Tell whether a log or a journal with something in it is beside a database.

    Parameters
    ----------
    path : Path
        The database.

    Returns
    -------
    bool
        True if ``<database>-wal`` or ``<database>-journal`` holds a byte
        (:func:`beside_with_changes`).
    """
    return beside_with_changes(path) is not None


def beside_with_changes(path: Path) -> Path | None:
    """Give the log or the journal with something in it that is beside a database.

    Parameters
    ----------
    path : Path
        The database.

    Returns
    -------
    Path or None
        ``<database>-wal``, or else ``<database>-journal``, beside the real
        path of the database, if it holds a byte; None if neither does.
    """
    real = path.resolve()
    for suffix in ("-wal", "-journal"):
        beside = real.with_name(real.name + suffix)
        with contextlib.suppress(FileNotFoundError):
            if beside.stat().st_size > 0:
                return beside
    return None


def cannot_be_read_without_writing(path: Path, error: sqlite3.Error) -> bool:
    """Tell whether a database could not be read because SQLite had to write beside it.

    That is so where a command cut off left a log or a journal with changes
    in it (:func:`left_by_a_command_cut_off`), which SQLite can take in only
    by writing in the folder of the database, and SQLite then could not.

    Parameters
    ----------
    path : Path
        The database.
    error : sqlite3.Error
        What SQLite said when it was opened or read.

    Returns
    -------
    bool
        True if SQLite said that it could not write or open a file, and a
        command cut off left something beside the database.
    """
    name = getattr(error, "sqlite_errorname", "") or ""
    needs_writing = name.startswith("SQLITE_READONLY") or name == "SQLITE_CANTOPEN"
    return needs_writing and left_by_a_command_cut_off(path)


def placeholders(values: Sized) -> str:
    """Give the placeholders of a statement's values.

    Parameters
    ----------
    values : Sized
        The values, or the names of the columns that take them.

    Returns
    -------
    str
        One ``?`` for each, separated by a comma and a space.
    """
    return ", ".join("?" * len(values))
