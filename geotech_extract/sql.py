"""Small pieces of SQLite that the steps share.

A database that a step only reads is opened read-only, by the URI of its
real path, so that the step cannot write to it whatever it runs: the build
reads the registry, the curation the as-extracted database, the readers and
the Vs30 step a build's databases, the sync its store. A database is
attached read-only in the same way.

This module imports nothing of the package, so that the sync and the readers
can use it without the shape of the databases.
"""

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
