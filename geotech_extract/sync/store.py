"""The sync's state: one SQLite file that knows a source's records and files.

The store keeps what a run needs from the runs before it and from its own
earlier attempts: the records and files of the source known by their ids,
the listing a run has made so far, the plan of a run, the runs and what
happened in them, and the times of recent requests to the API and the wait
it last asked for, so that the rate limit holds across a restart. It never reads a clock: times are given
by the caller, in UTC as ``YYYY-MM-DDTHH:MM:SSZ``, but for the times of
requests, which are seconds since the epoch.

Every method that writes commits before it returns, in one transaction. What
SQLite refuses, a read or a write, and a value it cannot hold (a whole number
of more than 64 bits, a text that is not UTF-8) are a :class:`StoreError` in
the store's own words, which say when the file or its folder cannot be
written or read by this user, or the file is damaged. The
file has a write-ahead log and is written with ``synchronous=FULL``, so a
write that returned survives a crash and one that did not is not there at
all. Foreign keys are enforced. No column holds a link, and the free text of
an event and of a run's note is passed through
:func:`geotech_extract.credentials.redact` before it is written. At most one
run of a kind is unfinished at a time.

The tables. Each column's type is checked by the table; a time is a UTC
time as above unless it says *as listed* (then it is the source's own text);
a flag is 0 or 1; "-> t" is a foreign key to table ``t``.

``store_info``, one row:

- ``schema_version`` INTEGER: the version of these tables
  (:data:`SCHEMA_VERSION`).

``run``, one row a run:

- ``run_id`` INTEGER, key: its number, never given to another run.
- ``kind`` TEXT: what sort of run: ``run``, ``baseline`` or ``verify``
  (``model.RUN_KINDS``). At most one run of a kind has no ``ended_at`` (a
  unique index).
- ``package_version`` TEXT: the version of the package that began it.
- ``started_at`` TEXT: when it began.
- ``ended_at`` TEXT or NULL: when it ended; NULL while it is unfinished.
- ``phase`` TEXT: the phase it has reached, of ``model.PHASES``; one of
  ``model.ENDING_PHASES`` exactly when ``ended_at`` is set.
- ``count_before``, ``count_after`` INTEGER or NULL: how many records the
  source said it had before and after the run's listing.
- ``note`` TEXT: what the run ended with, redacted; empty if nothing.
- ``types`` TEXT: the types of record whose files the run keeps, as
  configured when it began: a JSON list of texts, sorted, each once.

``event``, one row a thing that happened in a run, in the order added:

- ``event_id`` INTEGER, key: the order in which events were added.
- ``run_id`` INTEGER -> run.
- ``at`` TEXT: when.
- ``kind`` TEXT: what sort of event, redacted.
- ``record_id`` INTEGER or NULL: the record it is about.
- ``file_id`` TEXT or NULL: the file it is about.
- ``words`` TEXT: what happened, redacted.

``request``, one row a request to the API:

- ``at`` REAL: when it was made, in seconds since the epoch. A request more
  than 600 s older than the latest one added is forgotten.

``hold_off``, no row or one:

- ``one`` INTEGER, key: 1.
- ``not_before`` REAL: no request is made to the API before this time, in
  seconds since the epoch: the wait the API asked for (a 429), kept so that
  a process that starts after a stop waits too.

``listed_record``, one row a record that a run's listing gave, key
(``run_id``, ``record_id``):

- ``run_id`` INTEGER -> run.
- ``record_id`` INTEGER: the source's id of the record.
- ``type`` TEXT: its type.
- ``fields`` TEXT: its 26 catalog fields as listed, as one JSON object
  (the source's id under ``Id``).

``listed_file``, one row an entry of a listed record's list of files, key
(``run_id``, ``record_id``, ``position``); (``run_id``, ``record_id``) ->
listed_record. One ``file_id`` may stand twice in a record's list:

- ``position`` INTEGER: the entry's place in the record's list, from 0.
- ``file_id`` TEXT: the file's id.
- ``entry_id`` TEXT or NULL: the id of the entry itself.
- ``name`` TEXT: the file's name, as listed.
- ``original_name`` TEXT or NULL: the name it was uploaded under, as listed.
- ``size`` INTEGER or NULL: its length in bytes, as listed.
- ``created_on``, ``last_modified_on`` TEXT or NULL: as listed.
- ``is_deleted`` flag: whether the source flags it deleted.

``record``, one row a record the store knows:

- ``record_id`` INTEGER, key: the source's id of the record.
- ``type`` TEXT: its type, as last listed.
- ``fields`` TEXT: its 26 catalog fields as last listed, one JSON object.
- ``created_at`` TEXT or NULL: its ``CreatedOn`` as a UTC time; NULL if
  the source gives none.
- ``status`` TEXT: ``listed`` or ``not listed`` (``model.RECORD_STATUSES``).
- ``first_seen_run``, ``last_seen_run`` INTEGER or NULL -> run: the first
  and the last run whose listing gave it; NULL if none did (a record known
  only from an older catalog).
- ``first_missed_run`` INTEGER or NULL -> run: the run whose listing first
  lacked it since it was last listed; NULL if none has.

``file``, one row a file the store knows, and our copy of it:

- ``file_id`` TEXT, key: the file's id.
- ``record_id`` INTEGER -> record: the record that lists it.
- ``listed_name`` TEXT: its name, as last listed.
- ``original_name`` TEXT or NULL: the name it was uploaded under, as last
  listed.
- ``listed_size`` INTEGER or NULL: its length in bytes, as last listed.
- ``created_on``, ``last_modified_on`` TEXT or NULL: as last listed.
- ``is_deleted`` flag: whether the source flagged it deleted when last
  listed.
- ``listed`` flag: whether the last listing gave it.
- ``stored_name`` TEXT or NULL: the name of our copy in its record's folder.
- ``status`` TEXT: ``held``, ``to fetch``, ``archived`` or ``not held``
  (``model.FILE_STATUSES``).
- ``bytes`` INTEGER or NULL: the length of our copy.
- ``sha256`` TEXT or NULL: the SHA-256 of our copy, 64 small hexadecimal
  digits.
- ``etag`` TEXT or NULL: the ETag the file store gave with our copy.
- ``fetched_at`` TEXT or NULL: when we fetched our copy; NULL for a copy
  we did not fetch ourselves.
- ``origin`` TEXT or NULL: where our copy came from (``crawler 2024``,
  ``test copy``, ``production``, ...).
- ``held_modified_at`` TEXT or NULL: the modification time of our copy.
- ``checked_at`` TEXT or NULL: when our copy's length (and MD5, where the
  file store gives one) was last checked against the file store's.
- ``place`` TEXT or NULL: where our copy is, relative to the source's folder
  (``mirror/<record>/<stored name>``, ``archive/<run>/<record>/<name>``).

``miss``, one row a known record that a run's listing lacked, key
(``run_id``, ``record_id``):

- ``run_id`` INTEGER -> run.
- ``record_id`` INTEGER: the record, which the store may not know yet.
- ``answered`` flag: whether the source still answered when the record was
  asked for directly.

``action``, one row a line of a run's plan, key (``run_id``, ``seq``):

- ``run_id`` INTEGER -> run.
- ``seq`` INTEGER: the line's place in the plan, from 1.
- ``kind`` TEXT: ``fetch``, ``rename``, ``archive`` or ``mark``
  (``model.ACTION_KINDS``).
- ``record_id`` INTEGER: the record it is about.
- ``file_id`` TEXT or NULL: the file it is about.
- ``source``, ``target`` TEXT or NULL: the paths it takes a file from and
  puts it at, relative to the source's folder.
- ``reason`` TEXT: why it is planned.
- ``done_at`` TEXT or NULL: when the action was carried out; NULL until it
  is. Applying a plan sets it, so that an interrupted apply resumes at the
  first action not done; a plan is written with every one NULL.

The methods of this module write the runs, events, requests, listings,
misses and plans. A run that has ended takes no more listing, misses, plan
or counts, but events; a plan of which an action is done is not replaced.
The rows of ``record`` and ``file`` are written by the baseline and by
applying a plan; tests write them through :attr:`Store.connection_for_tests`.
"""

import json
import logging
import sqlite3
from collections.abc import Collection, Generator, Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from types import TracebackType
from typing import Self

from geotech_extract.credentials import redact
from geotech_extract.sync import model
from geotech_extract.sync.model import (
    Action,
    KnownFile,
    KnownRecord,
    ListedRecord,
    Run,
)

_log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
"""The version of the store's tables. A store of another version is refused."""

_REQUEST_MEMORY = 600.0
"""How long, in seconds, the time of a request is kept."""

_UTC_GLOB = (
    "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'"
)


def _column(name: str, sql_type: str, check: str, *, null: bool) -> str:
    """Declare a column that holds only what a check allows.

    Parameters
    ----------
    name : str
        The column's name.
    sql_type : str
        Its declared type.
    check : str
        What a value must meet.
    null : bool
        Whether it may be NULL.

    Returns
    -------
    str
        The column's declaration.
    """
    if null:
        return f"{name} {sql_type} CHECK ({name} IS NULL OR ({check}))"
    return f"{name} {sql_type} NOT NULL CHECK ({check})"


def _text(name: str, *, null: bool = False, empty: bool = False) -> str:
    """Declare a column of text.

    Parameters
    ----------
    name : str
        The column's name.
    null : bool
        Whether it may be NULL.
    empty : bool
        Whether it may be empty.

    Returns
    -------
    str
        The column's declaration.
    """
    check = f"typeof({name}) = 'text'"
    if not empty:
        check += f" AND length({name}) > 0"
    return _column(name, "TEXT", check, null=null)


def _integer(name: str, *, null: bool = False, least: int | None = None) -> str:
    """Declare a column of whole numbers.

    Parameters
    ----------
    name : str
        The column's name.
    null : bool
        Whether it may be NULL.
    least : int or None
        The smallest value it may hold, if any.

    Returns
    -------
    str
        The column's declaration.
    """
    check = f"typeof({name}) = 'integer'"
    if least is not None:
        check += f" AND {name} >= {least}"
    return _column(name, "INTEGER", check, null=null)


def _utc(name: str, *, null: bool = False) -> str:
    """Declare a column of times written in UTC.

    Parameters
    ----------
    name : str
        The column's name.
    null : bool
        Whether it may be NULL.

    Returns
    -------
    str
        The column's declaration.
    """
    check = f"typeof({name}) = 'text' AND {name} GLOB {_UTC_GLOB}"
    return _column(name, "TEXT", check, null=null)


def _json(name: str, json_type: str | None = None) -> str:
    """Declare a column of JSON text.

    Parameters
    ----------
    name : str
        The column's name.
    json_type : str or None
        The kind of JSON value it must hold (``array``, ``object``, ...), as
        SQLite's ``json_type`` names it; None for any.

    Returns
    -------
    str
        The column's declaration.
    """
    check = f"typeof({name}) = 'text' AND json_valid({name})"
    if json_type is not None:
        check += f" AND json_type({name}) = '{json_type}'"
    return _column(name, "TEXT", check, null=False)


def _flag(name: str) -> str:
    """Declare a column of 0 and 1.

    Parameters
    ----------
    name : str
        The column's name.

    Returns
    -------
    str
        The column's declaration.
    """
    return _column(name, "INTEGER", f"{name} IN (0, 1)", null=False)


def _words(words: Sequence[str]) -> str:
    """Write words as a list of SQL text.

    Parameters
    ----------
    words : Sequence[str]
        The words; none holds a quote.

    Returns
    -------
    str
        ``('a', 'b', ...)``.
    """
    return "(" + ", ".join(f"'{word}'" for word in words) + ")"


def _one_of(name: str, words: Sequence[str]) -> str:
    """Declare a column that holds one of a few words.

    Parameters
    ----------
    name : str
        The column's name.
    words : Sequence[str]
        The words it may hold.

    Returns
    -------
    str
        The column's declaration.
    """
    return _column(name, "TEXT", f"{name} IN {_words(words)}", null=False)


_SHA256 = _column(
    "sha256",
    "TEXT",
    "typeof(sha256) = 'text' AND length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*'",
    null=True,
)

_SCHEMA = (
    f"""CREATE TABLE store_info (
    {_integer("schema_version")}
)""",
    f"""CREATE TABLE run (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    {_one_of("kind", model.RUN_KINDS)},
    {_text("package_version")},
    {_utc("started_at")},
    {_utc("ended_at", null=True)},
    {_one_of("phase", model.PHASES)},
    {_integer("count_before", null=True, least=0)},
    {_integer("count_after", null=True, least=0)},
    {_text("note", empty=True)},
    {_json("types", "array")},
    CHECK ((ended_at IS NULL) = (phase IN {_words(model.WORKING_PHASES)}))
)""",
    "CREATE UNIQUE INDEX run_unfinished_of_kind ON run (kind) WHERE ended_at IS NULL",
    f"""CREATE TABLE event (
    event_id INTEGER PRIMARY KEY,
    {_integer("run_id")} REFERENCES run (run_id),
    {_utc("at")},
    {_text("kind")},
    {_integer("record_id", null=True)},
    {_text("file_id", null=True)},
    {_text("words", empty=True)}
)""",
    "CREATE INDEX event_of_run ON event (run_id)",
    """CREATE TABLE request (
    at REAL NOT NULL CHECK (typeof(at) = 'real')
)""",
    "CREATE INDEX request_at ON request (at)",
    """CREATE TABLE hold_off (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    not_before REAL NOT NULL CHECK (typeof(not_before) = 'real')
)""",
    f"""CREATE TABLE listed_record (
    {_integer("run_id")} REFERENCES run (run_id),
    {_integer("record_id", least=1)},
    {_text("type")},
    {_json("fields")},
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID""",
    f"""CREATE TABLE listed_file (
    {_integer("run_id")},
    {_integer("record_id")},
    {_integer("position", least=0)},
    {_text("file_id")},
    {_text("entry_id", null=True)},
    {_text("name", empty=True)},
    {_text("original_name", null=True, empty=True)},
    {_integer("size", null=True)},
    {_text("created_on", null=True, empty=True)},
    {_text("last_modified_on", null=True, empty=True)},
    {_flag("is_deleted")},
    PRIMARY KEY (run_id, record_id, position),
    FOREIGN KEY (run_id, record_id) REFERENCES listed_record (run_id, record_id)
) WITHOUT ROWID""",
    f"""CREATE TABLE record (
    {_integer("record_id", least=1)},
    {_text("type")},
    {_json("fields")},
    {_utc("created_at", null=True)},
    {_one_of("status", model.RECORD_STATUSES)},
    {_integer("first_seen_run", null=True)} REFERENCES run (run_id),
    {_integer("last_seen_run", null=True)} REFERENCES run (run_id),
    {_integer("first_missed_run", null=True)} REFERENCES run (run_id),
    PRIMARY KEY (record_id)
) WITHOUT ROWID""",
    f"""CREATE TABLE file (
    {_text("file_id")},
    {_integer("record_id")} REFERENCES record (record_id),
    {_text("listed_name", empty=True)},
    {_text("original_name", null=True, empty=True)},
    {_integer("listed_size", null=True)},
    {_text("created_on", null=True, empty=True)},
    {_text("last_modified_on", null=True, empty=True)},
    {_flag("is_deleted")},
    {_flag("listed")},
    {_text("stored_name", null=True)},
    {_one_of("status", model.FILE_STATUSES)},
    {_integer("bytes", null=True, least=0)},
    {_SHA256},
    {_text("etag", null=True)},
    {_utc("fetched_at", null=True)},
    {_text("origin", null=True)},
    {_utc("held_modified_at", null=True)},
    {_utc("checked_at", null=True)},
    {_text("place", null=True)},
    PRIMARY KEY (file_id)
) WITHOUT ROWID""",
    "CREATE INDEX file_of_record ON file (record_id)",
    f"""CREATE TABLE miss (
    {_integer("run_id")} REFERENCES run (run_id),
    {_integer("record_id")},
    {_flag("answered")},
    PRIMARY KEY (run_id, record_id)
) WITHOUT ROWID""",
    f"""CREATE TABLE action (
    {_integer("run_id")} REFERENCES run (run_id),
    {_integer("seq", least=1)},
    {_one_of("kind", model.ACTION_KINDS)},
    {_integer("record_id")},
    {_text("file_id", null=True)},
    {_text("source", null=True)},
    {_text("target", null=True)},
    {_text("reason")},
    {_utc("done_at", null=True)},
    PRIMARY KEY (run_id, seq)
) WITHOUT ROWID""",
)

_LISTED_FILE_COLUMNS = (
    "file_id, entry_id, name, original_name, size, created_on, last_modified_on,"
    " is_deleted"
)
_KNOWN_RECORD_COLUMNS = (
    "record_id, type, fields, status, first_missed_run, created_at,"
    " first_seen_run, last_seen_run"
)
"""The columns of ``record``, in the order of ``KnownRecord``'s fields."""
_KNOWN_FILE_COLUMNS = (
    "file_id, record_id, listed_name, listed_size, last_modified_on, listed,"
    " stored_name, status, bytes, sha256, etag, origin, held_modified_at,"
    " checked_at, place, original_name, created_on, is_deleted, fetched_at"
)
"""The columns of ``file``, in the order of ``KnownFile``'s fields."""
_RUN_COLUMNS = "run_id, kind, phase, started_at, types"
"""The columns of ``run`` that :func:`_run` reads."""


_UNHOLDABLE = (OverflowError, UnicodeEncodeError)
"""What Python's ``sqlite3`` raises for a value SQLite cannot hold: a whole
number of more than 64 bits, a text that is not UTF-8."""


class StoreError(RuntimeError):
    """Raised when the store cannot be opened, or refuses what it is given."""


def _sqlite_says(error: sqlite3.Error) -> str:
    """Give SQLite's words for a failure, with what they mean for the store.

    Parameters
    ----------
    error : sqlite3.Error
        What SQLite, or Python's ``sqlite3``, raised.

    Returns
    -------
    str
        Its words, and, for a file that cannot be written, opened or read
        whole, what that means.
    """
    name = getattr(error, "sqlite_errorname", None) or ""
    if name.startswith("SQLITE_READONLY"):
        return f"{error} (the file, or its folder, cannot be written by this user)"
    if name in ("SQLITE_CANTOPEN", "SQLITE_PERM", "SQLITE_AUTH"):
        return (
            f"{error} (the file or its folder is missing, or cannot be read or"
            " written by this user)"
        )
    if name == "SQLITE_CORRUPT":
        return f"{error} (the store is damaged)"
    return str(error)


class Store:
    """The sync's state, in one SQLite file.

    Parameters
    ----------
    path : Path
        The file. If it is absent, it is made with its tables; its folder
        must exist.
    """

    def __init__(self, path: Path) -> None:
        """Open the store, making it if it is absent.

        Parameters
        ----------
        path : Path
            The file.

        Raises
        ------
        StoreError
            If the file cannot be opened, is not a sync store, or is a store
            of another schema version.
        """
        self._path = path
        try:
            connection = sqlite3.connect(path, isolation_level=None)
        except sqlite3.Error as error:
            raise StoreError(
                f"cannot open the sync store {path}: {_sqlite_says(error)}"
            ) from error
        self._connection = connection
        try:
            self._open()
        except BaseException:
            connection.close()
            raise

    def _open(self) -> None:
        """Make the tables of a new store, or check those of an existing one.

        A file that is not a sync store is left as it was.

        Raises
        ------
        StoreError
            If the file is not a database, or holds tables but not those of
            a sync store, or is a store of another schema version; or if it
            cannot be read, written or set up (it, or its folder, is not this
            user's to read and write, or it is damaged).
        """
        connection = self._connection
        try:
            tables = {
                name
                for (name,) in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorname", None) == "SQLITE_NOTADB":
                raise StoreError(
                    f"{self._path} is not a sync store: {error}"
                ) from error
            raise StoreError(
                f"cannot open the sync store {self._path}: {_sqlite_says(error)}"
            ) from error
        if "store_info" in tables:
            self._check_version()
        elif tables:
            raise StoreError(
                f"{self._path} is not a sync store: it is a database without the "
                "table store_info"
            )
        else:
            with self._transaction(f"cannot make the sync store {self._path}"):
                for statement in _SCHEMA:
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO store_info (schema_version) VALUES (?)",
                    (SCHEMA_VERSION,),
                )
            _log.info("made the sync store %s", self._path)
        with self._refusing(f"cannot set up the sync store {self._path}"):
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")

    def _check_version(self) -> None:
        """Refuse a store of another schema version.

        Raises
        ------
        StoreError
            If ``store_info`` does not hold one row, or names another
            version, or cannot be read.
        """
        with self._refusing(self._cannot_read("its version")) as connection:
            rows = connection.execute(
                "SELECT schema_version FROM store_info"
            ).fetchall()
        if len(rows) != 1:
            raise StoreError(
                f"{self._path} is not a sync store: its table store_info has "
                f"{len(rows)} rows, not 1"
            )
        ((found,),) = rows
        if found != SCHEMA_VERSION:
            raise StoreError(
                f"{self._path} is a sync store of schema version {found}; this "
                f"version of gex reads and writes schema version {SCHEMA_VERSION}"
            )

    @contextmanager
    def _transaction(self, refusal: str) -> Generator[sqlite3.Connection]:
        """Write in one transaction, committed at the end or not at all.

        Parameters
        ----------
        refusal : str
            What the store says, before SQLite's own words, if SQLite
            refuses the write.

        Yields
        ------
        sqlite3.Connection
            The connection, in the transaction.

        Raises
        ------
        StoreError
            If SQLite refuses the write, or a value of it is one SQLite
            cannot hold. Nothing of it is kept.
        """
        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException as error:
            # A rollback that fails leaves nothing committed either; what
            # stopped the write is what is said.
            with suppress(sqlite3.Error):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            if isinstance(error, sqlite3.Error):
                raise StoreError(f"{refusal}: {_sqlite_says(error)}") from error
            if isinstance(error, _UNHOLDABLE):
                raise StoreError(
                    f"{refusal}: a value is one SQLite cannot hold ({error})"
                ) from error
            raise

    @contextmanager
    def _refusing(self, refusal: str) -> Generator[sqlite3.Connection]:
        """Read, or set up, in the store's own words if SQLite refuses.

        Parameters
        ----------
        refusal : str
            What the store says, before SQLite's own words, if SQLite
            refuses.

        Yields
        ------
        sqlite3.Connection
            The connection.

        Raises
        ------
        StoreError
            If SQLite refuses, or a value asked with is one SQLite cannot
            hold.
        """
        try:
            yield self._connection
        except sqlite3.Error as error:
            raise StoreError(f"{refusal}: {_sqlite_says(error)}") from error
        except _UNHOLDABLE as error:
            raise StoreError(
                f"{refusal}: it was asked with a value SQLite cannot hold ({error})"
            ) from error

    def _cannot_read(self, what: str) -> str:
        """Say that something of the store cannot be read.

        Parameters
        ----------
        what : str
            What.

        Returns
        -------
        str
            ``cannot read <what> from the sync store <path>``.
        """
        return f"cannot read {what} from the sync store {self._path}"

    def _ended_at(self, run_id: int) -> str | None:
        """Read when a run ended.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        str or None
            When it ended; None if it has not.

        Raises
        ------
        StoreError
            If there is no such run, or the store cannot be read.
        """
        with self._refusing(self._cannot_read(f"run {run_id}")) as connection:
            row = connection.execute(
                "SELECT ended_at FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            raise StoreError(f"there is no run {run_id}")
        return row[0]

    def _require_unfinished(self, run_id: int) -> None:
        """Refuse a run that has ended.

        Parameters
        ----------
        run_id : int
            The run.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended.
        """
        if self._ended_at(run_id) is not None:
            raise StoreError(f"run {run_id} has ended")

    @property
    def connection_for_tests(self) -> sqlite3.Connection:
        """Give the store's open connection, for tests to write rows with.

        It is in autocommit mode: a statement outside ``BEGIN`` ...
        ``COMMIT`` commits on its own. Foreign keys are enforced.

        Returns
        -------
        sqlite3.Connection
            The connection.
        """
        return self._connection

    def close(self) -> None:
        """Close the store."""
        self._connection.close()

    def __enter__(self) -> Self:
        """Use the store in a ``with`` block, which closes it at the end.

        Returns
        -------
        Store
            The store.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the store at the end of a ``with`` block.

        Parameters
        ----------
        exc_type : type[BaseException] or None
            The type of the exception that ended the block, if any.
        exc : BaseException or None
            The exception, if any.
        traceback : TracebackType or None
            Its traceback, if any.
        """
        self.close()

    # Runs.

    def begin_run(
        self,
        kind: str,
        package_version: str,
        now: str,
        *,
        types: Collection[str],
    ) -> Run:
        """Begin a run, in phase ``LIST``.

        Parameters
        ----------
        kind : str
            What sort of run it is, one of ``model.RUN_KINDS``.
        package_version : str
            The version of the package that runs it.
        now : str
            The time, in UTC.
        types : Collection[str]
            The types of record whose files it keeps, as configured; they
            are written sorted, each once.

        Returns
        -------
        Run
            The run.

        Raises
        ------
        StoreError
            If the kind is not one of ``model.RUN_KINDS``, a run of the kind
            has not ended, the time is not written in UTC, or a type is not
            a text. Nothing is written.
        """
        refusal = f"cannot begin a run of kind {kind!r}"
        if not all(isinstance(each, str) for each in types):
            raise StoreError(f"{refusal}: its types must be texts")
        kept = tuple(sorted(set(types)))
        with self._transaction(refusal) as connection:
            unfinished = self.unfinished_run(kind)
            if unfinished is not None:
                raise StoreError(
                    f"run {unfinished.run_id} of kind {kind!r} has not ended; "
                    "take it up or end it before another is begun"
                )
            (run_id,) = connection.execute(
                "INSERT INTO run (kind, package_version, started_at, phase, note,"
                " types) VALUES (?, ?, ?, ?, '', ?) RETURNING run_id",
                (
                    kind,
                    package_version,
                    now,
                    model.LIST,
                    json.dumps(kept, ensure_ascii=False, separators=(",", ":")),
                ),
            ).fetchone()
        return Run(run_id, kind, model.run_name(now, run_id), model.LIST, now, kept)

    def unfinished_run(self, kind: str) -> Run | None:
        """Find the run of a kind that has not ended.

        Parameters
        ----------
        kind : str
            The kind of run.

        Returns
        -------
        Run or None
            The run, at the phase it reached; None if every run of the kind
            has ended.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the unfinished run of kind {kind!r}")
        with self._refusing(refusal) as connection:
            row = connection.execute(
                f"SELECT {_RUN_COLUMNS} FROM run"
                " WHERE kind = ? AND ended_at IS NULL ORDER BY run_id DESC LIMIT 1",
                (kind,),
            ).fetchone()
        if row is None:
            return None
        run_id, found_kind, phase, started_at, types = row
        return Run(
            run_id,
            found_kind,
            model.run_name(started_at, run_id),
            phase,
            started_at,
            tuple(json.loads(types)),
        )

    def last_ended_run(self, kind: str) -> tuple[Run, str] | None:
        """Find the run of a kind that ended last.

        Parameters
        ----------
        kind : str
            The kind of run.

        Returns
        -------
        tuple[Run, str] or None
            The run of the highest number among those of the kind that have
            ended, at the phase it ended in, and its note; None if none has
            ended.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the last ended run of kind {kind!r}")
        with self._refusing(refusal) as connection:
            row = connection.execute(
                f"SELECT {_RUN_COLUMNS}, note FROM run"
                " WHERE kind = ? AND ended_at IS NOT NULL ORDER BY run_id DESC LIMIT 1",
                (kind,),
            ).fetchone()
        if row is None:
            return None
        run_id, found_kind, phase, started_at, types, note = row
        run = Run(
            run_id,
            found_kind,
            model.run_name(started_at, run_id),
            phase,
            started_at,
            tuple(json.loads(types)),
        )
        return run, note

    def set_phase(self, run_id: int, phase: str) -> None:
        """Record the phase an unfinished run has reached.

        Parameters
        ----------
        run_id : int
            The run.
        phase : str
            One of ``model.WORKING_PHASES``.

        Raises
        ------
        StoreError
            If the phase is not one a run works in, or there is no such
            run, or it has ended.
        """
        if phase not in model.WORKING_PHASES:
            raise StoreError(
                f"{phase!r} is not a phase a run works in; a run ends through end_run"
            )
        with self._transaction(f"cannot set the phase of run {run_id}") as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "UPDATE run SET phase = ? WHERE run_id = ?", (phase, run_id)
            )

    def end_run(self, run_id: int, phase: str, now: str, note: str = "") -> None:
        """End a run.

        Parameters
        ----------
        run_id : int
            The run.
        phase : str
            How it ended, one of ``model.ENDING_PHASES``.
        now : str
            The time, in UTC.
        note : str
            What it ended with, if anything; redacted before it is written.

        Raises
        ------
        StoreError
            If the phase is not one a run ends in, the time is not written
            in UTC, or there is no such run, or it has ended.
        """
        if phase not in model.ENDING_PHASES:
            raise StoreError(f"{phase!r} is not a phase a run ends in")
        with self._transaction(f"cannot end run {run_id}") as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "UPDATE run SET phase = ?, ended_at = ?, note = ? WHERE run_id = ?",
                (phase, now, redact(note), run_id),
            )

    def set_counts(
        self, run_id: int, *, before: int | None = None, after: int | None = None
    ) -> None:
        """Record how many records the source said it had.

        Parameters
        ----------
        run_id : int
            The run.
        before : int or None
            The count before the listing; None leaves it as it is.
        after : int or None
            The count after the listing; None leaves it as it is.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended.
        """
        with self._transaction(f"cannot set the counts of run {run_id}") as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "UPDATE run SET count_before = coalesce(?, count_before),"
                " count_after = coalesce(?, count_after) WHERE run_id = ?",
                (before, after, run_id),
            )

    def counts(self, run_id: int) -> tuple[int | None, int | None]:
        """Read how many records the source said it had.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        tuple[int or None, int or None]
            The counts before and after the listing; None where not yet set.

        Raises
        ------
        StoreError
            If there is no such run, or the store cannot be read.
        """
        refusal = self._cannot_read(f"the counts of run {run_id}")
        with self._refusing(refusal) as connection:
            row = connection.execute(
                "SELECT count_before, count_after FROM run WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise StoreError(f"there is no run {run_id}")
        return row[0], row[1]

    # Events.

    def add_event(
        self,
        run_id: int,
        kind: str,
        words: str,
        *,
        record_id: int | None = None,
        file_id: str | None = None,
        now: str,
    ) -> None:
        """Record something that happened in a run, ended or not.

        Parameters
        ----------
        run_id : int
            The run.
        kind : str
            What sort of event it is; redacted before it is written.
        words : str
            What happened; redacted before it is written.
        record_id : int or None
            The record it is about, if any.
        file_id : str or None
            The file it is about, if any.
        now : str
            The time, in UTC.

        Raises
        ------
        StoreError
            If there is no such run, or the time is not written in UTC.
        """
        with self._transaction(f"cannot add an event to run {run_id}") as connection:
            self._ended_at(run_id)
            connection.execute(
                "INSERT INTO event (run_id, at, kind, record_id, file_id, words)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, now, redact(kind), record_id, file_id, redact(words)),
            )

    def events(self, run_id: int) -> list[tuple[str, str, int | None, str | None, str]]:
        """Read the events of a run, in the order they were added.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        list[tuple[str, str, int or None, str or None, str]]
            For each event: when, its kind, its record, its file and its
            words.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the events of run {run_id}")
        with self._refusing(refusal) as connection:
            return connection.execute(
                "SELECT at, kind, record_id, file_id, words FROM event"
                " WHERE run_id = ? ORDER BY event_id",
                (run_id,),
            ).fetchall()

    # The limiter's memory.

    def add_request(self, at: float) -> None:
        """Record a request to the API, and forget those older than 600 s.

        It is committed before this returns, so that a process that starts
        after a crash still counts it.

        Parameters
        ----------
        at : float
            When the request is made, in seconds since the epoch.

        Raises
        ------
        StoreError
            If the time is not a number.
        """
        with self._transaction("cannot record a request") as connection:
            connection.execute("INSERT INTO request (at) VALUES (?)", (at,))
            connection.execute(
                "DELETE FROM request WHERE at < ?", (at - _REQUEST_MEMORY,)
            )

    def request_times(self, since: float) -> list[float]:
        """Read the times of the requests made since a time.

        Parameters
        ----------
        since : float
            The time, in seconds since the epoch.

        Returns
        -------
        list[float]
            The times of the requests made at or after ``since``, earliest
            first.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read("the requests")) as connection:
            return [
                at
                for (at,) in connection.execute(
                    "SELECT at FROM request WHERE at >= ? ORDER BY at", (since,)
                )
            ]

    def set_not_before(self, at: float) -> None:
        """Record that no request is to be made to the API before a time.

        It takes the place of the time recorded before, and is committed
        before this returns.

        Parameters
        ----------
        at : float
            The time, in seconds since the epoch.

        Raises
        ------
        StoreError
            If the time is not a number.
        """
        with self._transaction("cannot record the hold-off of the API") as connection:
            connection.execute(
                "INSERT INTO hold_off (one, not_before) VALUES (1, ?)"
                " ON CONFLICT (one) DO UPDATE SET not_before = excluded.not_before",
                (float(at),),
            )

    def not_before(self) -> float | None:
        """Read the time before which no request is to be made to the API.

        Returns
        -------
        float or None
            The time last recorded, in seconds since the epoch; None if none
            was.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read("the hold-off")) as connection:
            row = connection.execute(
                "SELECT not_before FROM hold_off WHERE one = 1"
            ).fetchone()
        return None if row is None else row[0]

    # A listing in progress.

    def add_listed_page(self, run_id: int, records: Sequence[ListedRecord]) -> None:
        """Add a page of records to a run's listing, whole or not at all.

        Parameters
        ----------
        run_id : int
            The run.
        records : Sequence[ListedRecord]
            The records of the page, with their files.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or a record of the page
            is already in the run's listing (or twice in the page), or its
            fields cannot be written as JSON. Nothing of the page is kept.
        """
        refusal = f"cannot add a page to the listing of run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            for record in records:
                already = connection.execute(
                    "SELECT 1 FROM listed_record WHERE run_id = ? AND record_id = ?",
                    (run_id, record.record_id),
                ).fetchone()
                if already is not None:
                    raise StoreError(
                        f"{refusal}: record {record.record_id} is already in it"
                    )
                try:
                    fields = json.dumps(
                        dict(record.fields),
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    )
                except (TypeError, ValueError) as error:
                    raise StoreError(
                        f"{refusal}: the fields of record {record.record_id} are "
                        f"not JSON: {error}"
                    ) from error
                connection.execute(
                    "INSERT INTO listed_record (run_id, record_id, type, fields)"
                    " VALUES (?, ?, ?, ?)",
                    (run_id, record.record_id, record.type, fields),
                )
                connection.executemany(
                    "INSERT INTO listed_file (run_id, record_id, position,"
                    f" {_LISTED_FILE_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
                    " ?, ?)",
                    [
                        (
                            run_id,
                            record.record_id,
                            position,
                            listed.file_id,
                            listed.entry_id,
                            listed.name,
                            listed.original_name,
                            listed.size,
                            listed.created_on,
                            listed.last_modified_on,
                            listed.is_deleted,
                        )
                        for position, listed in enumerate(record.files)
                    ],
                )

    def last_listed_id(self, run_id: int) -> int:
        """Find the highest record id in a run's listing.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        int
            The id; 0 if the listing has no record.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the listing of run {run_id}")
        with self._refusing(refusal) as connection:
            (last,) = connection.execute(
                "SELECT coalesce(max(record_id), 0) FROM listed_record"
                " WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return last

    def listed_count(self, run_id: int) -> int:
        """Count the records in a run's listing.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        int
            How many records it has.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the listing of run {run_id}")
        with self._refusing(refusal) as connection:
            (count,) = connection.execute(
                "SELECT count(*) FROM listed_record WHERE run_id = ?", (run_id,)
            ).fetchone()
        return count

    def listed_of_type(self, run_id: int) -> dict[str, int]:
        """Count the records in a run's listing by type.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        dict[str, int]
            For each type the listing gave, by type, how many records it
            gave of it.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the listing of run {run_id}")
        with self._refusing(refusal) as connection:
            return dict(
                connection.execute(
                    "SELECT type, count(*) FROM listed_record WHERE run_id = ?"
                    " GROUP BY type ORDER BY type",
                    (run_id,),
                ).fetchall()
            )

    def listed_records(self, run_id: int) -> Iterator[ListedRecord]:
        """Read a run's listing, record by record.

        The records are read while they are yielded. Do not write to the
        tables ``listed_record`` and ``listed_file`` while iterating: SQLite
        leaves undefined what a read that is open then sees. Collect what is
        read first, and write after.

        Parameters
        ----------
        run_id : int
            The run.

        Yields
        ------
        ListedRecord
            Each record, by id, with its files in the order listed.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read(f"the listing of run {run_id}")):
            yield from self._listed_records(run_id)

    def _listed_records(self, run_id: int) -> Iterator[ListedRecord]:
        """Read a run's listing, record by record, as SQLite gives it.

        Parameters
        ----------
        run_id : int
            The run.

        Yields
        ------
        ListedRecord
            Each record, by id, with its files in the order listed.
        """
        records = self._connection.execute(
            "SELECT record_id, type, fields FROM listed_record WHERE run_id = ?"
            " ORDER BY record_id",
            (run_id,),
        )
        files = self._connection.execute(
            f"SELECT record_id, {_LISTED_FILE_COLUMNS} FROM listed_file"
            " WHERE run_id = ? ORDER BY record_id, position",
            (run_id,),
        )
        pending = next(files, None)
        for record_id, record_type, fields in records:
            listed = []
            while pending is not None and pending[0] == record_id:
                (
                    _,
                    file_id,
                    entry_id,
                    name,
                    original_name,
                    size,
                    created_on,
                    last_modified_on,
                    is_deleted,
                ) = pending
                listed.append(
                    model.ListedFile(
                        file_id,
                        entry_id,
                        name,
                        original_name,
                        size,
                        created_on,
                        last_modified_on,
                        bool(is_deleted),
                    )
                )
                pending = next(files, None)
            yield ListedRecord(
                record_id, record_type, json.loads(fields), tuple(listed)
            )

    # What is known.

    def known_records(self) -> Iterator[KnownRecord]:
        """Read the records the store knows.

        The records are read while they are yielded. Do not write to the
        table ``record`` while iterating: SQLite leaves undefined what a read
        that is open then sees. Collect what is read first, and write after.

        Yields
        ------
        KnownRecord
            Each record, by id, with every column of its row.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read("the known records")):
            yield from self._known_records()

    def _known_records(self) -> Iterator[KnownRecord]:
        """Read the records the store knows, as SQLite gives them.

        Yields
        ------
        KnownRecord
            Each record, by id, with every column of its row.
        """
        for (
            record_id,
            record_type,
            fields,
            status,
            first_missed_run,
            created_at,
            first_seen_run,
            last_seen_run,
        ) in self._connection.execute(
            f"SELECT {_KNOWN_RECORD_COLUMNS} FROM record ORDER BY record_id"
        ):
            yield KnownRecord(
                record_id=record_id,
                type=record_type,
                fields=json.loads(fields),
                status=status,
                first_missed_run=first_missed_run,
                created_at=created_at,
                first_seen_run=first_seen_run,
                last_seen_run=last_seen_run,
            )

    def known_files(self, record_id: int | None = None) -> Iterator[KnownFile]:
        """Read the files the store knows.

        The files are read while they are yielded. Do not write to the table
        ``file`` while iterating: SQLite leaves undefined what a read that is
        open then sees. Collect what is read first, and write after.

        Parameters
        ----------
        record_id : int or None
            The record whose files to read; None for every record's.

        Yields
        ------
        KnownFile
            Each file, by record and then by file id, with every column of
            its row.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read("the known files")):
            yield from self._known_files(record_id)

    def _known_files(self, record_id: int | None) -> Iterator[KnownFile]:
        """Read the files the store knows, as SQLite gives them.

        Parameters
        ----------
        record_id : int or None
            The record whose files to read; None for every record's.

        Yields
        ------
        KnownFile
            Each file, by record and then by file id, with every column of
            its row.
        """
        if record_id is None:
            rows = self._connection.execute(
                f"SELECT {_KNOWN_FILE_COLUMNS} FROM file ORDER BY record_id, file_id"
            )
        else:
            rows = self._connection.execute(
                f"SELECT {_KNOWN_FILE_COLUMNS} FROM file WHERE record_id = ?"
                " ORDER BY file_id",
                (record_id,),
            )
        for (
            file_id,
            of_record,
            listed_name,
            listed_size,
            last_modified_on,
            listed,
            stored_name,
            status,
            length,
            sha256,
            etag,
            origin,
            held_modified_at,
            checked_at,
            place,
            original_name,
            created_on,
            is_deleted,
            fetched_at,
        ) in rows:
            yield KnownFile(
                file_id=file_id,
                record_id=of_record,
                listed_name=listed_name,
                listed_size=listed_size,
                last_modified_on=last_modified_on,
                listed=bool(listed),
                stored_name=stored_name,
                status=status,
                bytes=length,
                sha256=sha256,
                etag=etag,
                origin=origin,
                held_modified_at=held_modified_at,
                checked_at=checked_at,
                place=place,
                original_name=original_name,
                created_on=created_on,
                is_deleted=bool(is_deleted),
                fetched_at=fetched_at,
            )

    def note_miss(self, run_id: int, record_id: int, answered: bool) -> None:
        """Note that a run's listing lacked a record, and how it was asked.

        Parameters
        ----------
        run_id : int
            The run.
        record_id : int
            The record that its listing lacked; the store need not know it.
        answered : bool
            Whether the source still answered when the record was asked for
            directly.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or the run has already
            noted the record.
        """
        refusal = f"cannot note that run {run_id} missed record {record_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "INSERT INTO miss (run_id, record_id, answered) VALUES (?, ?, ?)",
                (run_id, record_id, answered),
            )

    def misses(self, run_id: int) -> dict[int, bool]:
        """Read the records that a run's listing lacked and the run noted.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        dict[int, bool]
            For each such record, by id: whether the source still answered
            when it was asked for directly.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the misses of run {run_id}")
        with self._refusing(refusal) as connection:
            return {
                record_id: bool(answered)
                for record_id, answered in connection.execute(
                    "SELECT record_id, answered FROM miss WHERE run_id = ?"
                    " ORDER BY record_id",
                    (run_id,),
                )
            }

    # The plan.

    def set_actions(self, run_id: int, actions: Sequence[Action]) -> None:
        """Make a run's plan, in place of any it had.

        Parameters
        ----------
        run_id : int
            The run.
        actions : Sequence[Action]
            The plan's actions, in order. None is yet done: ``done_at`` is
            NULL.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or an action of the
            plan it has is done, or an action is not of a known kind. The
            plan the run had is kept.
        """
        refusal = f"cannot set the plan of run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            done = connection.execute(
                "SELECT seq FROM action WHERE run_id = ? AND done_at IS NOT NULL"
                " ORDER BY seq LIMIT 1",
                (run_id,),
            ).fetchone()
            if done is not None:
                raise StoreError(
                    f"{refusal}: action {done[0]} of its plan is done, and a plan"
                    " being carried out is not replaced"
                )
            connection.execute("DELETE FROM action WHERE run_id = ?", (run_id,))
            connection.executemany(
                "INSERT INTO action (run_id, seq, kind, record_id, file_id, source,"
                " target, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        seq,
                        action.kind,
                        action.record_id,
                        action.file_id,
                        action.source,
                        action.target,
                        action.reason,
                    )
                    for seq, action in enumerate(actions, start=1)
                ],
            )

    def actions(self, run_id: int) -> list[Action]:
        """Read a run's plan.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        list[Action]
            The plan's actions, in order.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        refusal = self._cannot_read(f"the plan of run {run_id}")
        with self._refusing(refusal) as connection:
            return [
                Action(*row)
                for row in connection.execute(
                    "SELECT kind, record_id, file_id, source, target, reason"
                    " FROM action WHERE run_id = ? ORDER BY seq",
                    (run_id,),
                )
            ]
