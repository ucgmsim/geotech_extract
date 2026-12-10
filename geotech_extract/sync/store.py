"""The sync's state: one SQLite file that knows a source's records and files.

The store is the file ``state/sync.sqlite``. It remembers, from one call to
the next, what the sync knows of NZGD's records and files and of our copies,
each run with its phase, its listing, its plan and its events, and the
times of recent requests. Every write to it goes through :class:`Store`:
no other code of the sync writes to it. Start at :class:`Store`.

Where it sits in a run: ``sync/run.py::run`` and ``sync/verify.py::verify``
open the store under the sync's lock (and so does ``--abandon``), and hand the
open :class:`Store` to every part of the call: the limiter, the take-up, the
listing, the comparison, the fetch, the apply, the catalog, the reports and the
events. ``gex sync status`` does not use it: it reads the file by plain SQL
(``sync/status.py``). This file calls ``sync/schema.py`` for the tables,
``sync/model.py`` for the rows, and ``credentials.redact``.

When you would change it: to keep something new for a run, or to read the
store in a new way. A new table or column also needs a new schema version
(``MIGRATIONS`` in ``sync/schema.py``), and ``sync/status.py``, which reads
the tables by its own SQL, may need to follow.

**This file is delicate.** What the next call knows comes from here. What it
guarantees:

- Each write is one transaction, committed before the method returns. A
  write that returned survives a crash; one that did not return is not
  there at all.
- At most one run of each kind is unfinished at a time.
- No column holds a link, and the words of every event and note pass
  through ``credentials.redact``: the key is written nowhere.
- A run that has reached ``FETCH`` keeps its plan, and is never set back
  to an earlier phase.

The tests that pin it are in ``tests/sync/test_store.py``, among them
``test_the_store_is_written_safely``,
``test_a_kind_has_one_unfinished_run_at_a_time``,
``test_no_signed_link_or_key_is_written_into_the_store``,
``test_no_column_can_hold_a_link``,
``test_a_plan_is_not_replaced_once_carrying_it_out_has_begun``,
``test_a_run_that_reached_apply_is_not_taken_back`` (some of its cases
begin at ``FETCH``) and
``test_a_settlement_killed_in_its_process_is_there_whole_or_not_at_all``;
and ``test_a_run_killed_anywhere_and_run_again_ends_as_an_untouched_run``
in ``tests/sync/test_run_whole.py``. That ``store.py`` and ``schema.py``
import no clock, call nothing named as one and ask SQLite for no time is
pinned by ``test_the_store_reads_no_clock``.

Be careful: never change a row of a real store by hand. A phase, a status,
a kind of run or a kind of action that the store holds is renamed only with
a new schema version, and a kind of event is never renamed (section 8 of
``docs/how-the-sync-works.md``). Before you change this file, read "The
store" in ``docs/how-the-sync-works.md``, and run
``tests/sync/test_store.py`` and ``tests/sync/test_run_whole.py``.

The details follow. The store keeps what a run needs from the runs before it
and from its own earlier attempts: the records of the source known by their ids
and their files by record and file id, the listing a run has made so far, the
plan of a run, the runs and what happened in them, and the times of recent
requests to the API and the wait it last asked for, so that the rate limit
holds across a restart. It never reads a clock: times are given by the caller,
in UTC as ``YYYY-MM-DDTHH:MM:SSZ``, but for the times of requests, which are
seconds since the epoch.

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

The tables and their columns are described in
:mod:`geotech_extract.sync.schema`. A store of schema version 1 is brought to
this version when it is opened, in one transaction that makes the table
``staged`` and rewrites no row; a store of any other version is refused.

The methods of this module write the runs, events, requests, listings,
misses, plans and the progress of a plan, the files a run has fetched into
staging (:meth:`Store.note_fetched`), and the rows of ``record`` and ``file``
(a check of a file, a file marked to fetch); :meth:`Store.settle` marks a record's
actions done and writes its rows in one transaction, and
:meth:`Store.check_rows` puts rows to the store's checks and keeps none. A
run that has ended takes no more listing, misses, plan, counts, records,
notes of files fetched, settlements or marks of actions done, but events; a
plan is not replaced once one of its actions is done or its run has reached
``FETCH``, a run that has reached ``FETCH`` is not set back to an earlier
phase, and an action done is not marked again.
"""

import json
import logging
import sqlite3
from collections.abc import (
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager, suppress
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from geotech_extract.credentials import redact
from geotech_extract.sql import placeholders
from geotech_extract.sync import model
from geotech_extract.sync.model import (
    Action,
    Fetched,
    KnownFile,
    KnownRecord,
    ListedRecord,
    Run,
)
from geotech_extract.sync.schema import MIGRATIONS, SCHEMA, SCHEMA_VERSION

_log = logging.getLogger(__name__)

_REQUEST_MEMORY = 600.0
"""How long, in seconds, the time of a request is kept."""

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
_KNOWN_FILE_NAMES = tuple(name.strip() for name in _KNOWN_FILE_COLUMNS.split(","))
"""The columns of ``file``, which are also the names of ``KnownFile``'s fields."""
_KNOWN_FILE_FLAGS = ("listed", "is_deleted")
"""The columns of ``file`` that ``KnownFile`` carries as booleans."""
_KNOWN_FILE_KEY = ("record_id", "file_id")
"""The key of ``file``: a file id is unique within a record."""


_UNHOLDABLE = (OverflowError, UnicodeEncodeError)
"""What Python's ``sqlite3`` raises for a value SQLite cannot hold: a whole
number of more than 64 bits, a text that is not UTF-8."""


class StoreError(RuntimeError):
    """Raised when the store cannot be opened, or refuses what it is given."""


class RowRefused(StoreError):  # noqa: N818 - the name the store's checks give it
    """Raised when the store refuses a row put to its checks; its words name the row."""


def _known_file(row: tuple[Any, ...]) -> KnownFile:
    """Make a known file of a row of ``file``.

    Parameters
    ----------
    row : tuple[Any, ...]
        The row's columns, in the order of ``_KNOWN_FILE_COLUMNS``.

    Returns
    -------
    KnownFile
        The file.
    """
    values = dict(zip(_KNOWN_FILE_NAMES, row, strict=True))
    for flag in _KNOWN_FILE_FLAGS:
        values[flag] = bool(values[flag])
    return KnownFile(**values)


def _run(row: tuple[Any, ...]) -> Run:
    """Make a run of a row of ``run``.

    Parameters
    ----------
    row : tuple[Any, ...]
        The row's first columns, those of ``_RUN_COLUMNS``; others after
        them are passed by.

    Returns
    -------
    Run
        The run, named by when it began and its number.
    """
    run_id, kind, phase, started_at, types = row[:5]
    return Run(
        run_id,
        kind,
        model.run_name(started_at, run_id),
        phase,
        started_at,
        tuple(json.loads(types)),
    )


def _fields_json(record_id: int, fields: Mapping[str, object], refusal: str) -> str:
    """Write a record's fields as JSON.

    Parameters
    ----------
    record_id : int
        The record.
    fields : Mapping[str, object]
        Its fields.
    refusal : str
        What the store says, before why, if they cannot be written.

    Returns
    -------
    str
        The fields as one JSON object.

    Raises
    ------
    StoreError
        If they are not a mapping of JSON values.
    """
    try:
        return json.dumps(
            dict(fields),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as error:
        raise StoreError(
            f"{refusal}: the fields of record {record_id} are not JSON: {error}"
        ) from error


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


def _upsert_record(first_seen_run: str, last_seen_run: str) -> str:
    """Give a statement that writes a record in place of its row.

    Parameters
    ----------
    first_seen_run, last_seen_run : str
        What the row's two seen runs become where the record has a row; every
        other column takes the record's value.

    Returns
    -------
    str
        The statement; its values are :func:`_record_values`'s.
    """
    return (
        "INSERT INTO record (record_id, type, fields, created_at, status,"
        " first_seen_run, last_seen_run, first_missed_run)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (record_id) DO UPDATE SET type = excluded.type,"
        " fields = excluded.fields, created_at = excluded.created_at,"
        f" status = excluded.status, first_seen_run = {first_seen_run},"
        f" last_seen_run = {last_seen_run},"
        " first_missed_run = excluded.first_missed_run"
    )


_PUT_RECORD = _upsert_record(
    "coalesce(record.first_seen_run, excluded.first_seen_run)",
    f"CASE WHEN excluded.status = '{model.LISTED}' THEN excluded.last_seen_run"
    " ELSE coalesce(record.last_seen_run, excluded.last_seen_run) END",
)
"""The statement that writes a record as a run knows it, in place of its row: the
seen runs of a record listed the run's, or the row's own first; its values are
:func:`_record_values` with the run. :meth:`Store.check_rows` puts each record to
it."""

_SETTLE_RECORD = _upsert_record("excluded.first_seen_run", "excluded.last_seen_run")
"""The statement that writes a record whole, as given, in place of its row
(:meth:`Store.settle`); its values are :func:`_record_values` without a run."""

_STAGED_COLUMNS = "bytes, sha256, etag, md5_checked, fetched_at"
"""The columns of ``staged`` that a ``Fetched`` carries, in the order of its
fields."""

_PUT_FILE = (
    f"INSERT INTO file ({', '.join(_KNOWN_FILE_NAMES)})"
    f" VALUES ({placeholders(_KNOWN_FILE_NAMES)})"
    f" ON CONFLICT ({', '.join(_KNOWN_FILE_KEY)}) DO UPDATE SET "
    + ", ".join(
        f"{name} = excluded.{name}"
        for name in _KNOWN_FILE_NAMES
        if name not in _KNOWN_FILE_KEY
    )
)
"""The statement that writes a file as known, in place of the row of its record
and file id (:meth:`Store.settle`, :meth:`Store.check_rows`); its values are
:func:`_file_values`."""


def _record_values(
    record: KnownRecord, refusal: str, *, run_id: int | None = None
) -> tuple[Any, ...]:
    """Give the values of :data:`_PUT_RECORD` or :data:`_SETTLE_RECORD` for a record.

    Parameters
    ----------
    record : KnownRecord
        The record.
    refusal : str
        What the store says, before why, if its fields cannot be written.
    run_id : int or None
        The run that writes it, for :data:`_PUT_RECORD`: a record ``LISTED``
        was seen by it, and takes it as both its seen runs. None for
        :data:`_SETTLE_RECORD`: every column as given.

    Returns
    -------
    tuple[Any, ...]
        The values, in the statements' order.

    Raises
    ------
    StoreError
        If its fields are not a mapping of JSON values.
    """
    seen = run_id is not None and record.status == model.LISTED
    return (
        record.record_id,
        record.type,
        _fields_json(record.record_id, record.fields, refusal),
        record.created_at,
        record.status,
        run_id if seen else record.first_seen_run,
        run_id if seen else record.last_seen_run,
        record.first_missed_run,
    )


def _file_values(known: KnownFile) -> tuple[Any, ...]:
    """Give the values of :data:`_PUT_FILE` for a file.

    Parameters
    ----------
    known : KnownFile
        The file.

    Returns
    -------
    tuple[Any, ...]
        Every column ``KnownFile`` carries, in the statement's order.
    """
    return tuple(getattr(known, name) for name in _KNOWN_FILE_NAMES)


def _check_row(
    connection: sqlite3.Connection,
    statement: str,
    values: tuple[Any, ...],
    what: str,
) -> None:
    """Write one row in a transaction that will be rolled back, naming it if refused.

    Parameters
    ----------
    connection : sqlite3.Connection
        The store's connection, in the transaction.
    statement : str
        :data:`_PUT_RECORD`, :data:`_SETTLE_RECORD` or :data:`_PUT_FILE`.
    values : tuple[Any, ...]
        The row's values.
    what : str
        The row, for the words: ``record <id>``, ``file <id> of record <id>``.

    Raises
    ------
    RowRefused
        If SQLite refuses the row, or a value is one it cannot hold.
    """
    try:
        connection.execute(statement, values)
    except sqlite3.Error as error:
        raise RowRefused(f"the store refuses {what}: {_sqlite_says(error)}") from error
    except _UNHOLDABLE as error:
        raise RowRefused(
            f"the store refuses {what}: a value is one SQLite cannot hold ({error})"
        ) from error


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
            of a schema version that is neither this one nor one it brings to
            this one; or if bringing it to this one fails (it is left as it
            was).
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

        A file that is not a sync store, or is a store of a version unknown
        here, is left as it was. A store of an earlier version is brought to
        this one once it is set up, so that the change is written as every
        other change is (:meth:`_migrate`).

        Raises
        ------
        StoreError
            If the file is not a database, or holds tables but not those of
            a sync store, or is a store of a version unknown here; or if it
            cannot be read, written, set up or brought to this version (it,
            or its folder, is not this user's to read and write, or it is
            damaged).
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
            found = self._version()
        elif tables:
            raise StoreError(
                f"{self._path} is not a sync store: it is a database without the "
                "table store_info"
            )
        else:
            with self._transaction(f"cannot make the sync store {self._path}"):
                for statement in SCHEMA:
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO store_info (schema_version) VALUES (?)",
                    (SCHEMA_VERSION,),
                )
            _log.info("made the sync store %s", self._path)
            found = SCHEMA_VERSION
        with self._refusing(f"cannot set up the sync store {self._path}"):
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
        if found != SCHEMA_VERSION:
            self._migrate()

    def _version(self) -> int:
        """Read the store's schema version, refusing one unknown here.

        Returns
        -------
        int
            :data:`SCHEMA_VERSION`, or an earlier version that
            :data:`MIGRATIONS` brings to it.

        Raises
        ------
        StoreError
            If ``store_info`` does not hold one row, or names a version that
            is neither, or cannot be read.
        """
        rows = self._rows("its version", "SELECT schema_version FROM store_info")
        if len(rows) != 1:
            raise StoreError(
                f"{self._path} is not a sync store: its table store_info has "
                f"{len(rows)} rows, not 1"
            )
        ((found,),) = rows
        if found != SCHEMA_VERSION and found not in MIGRATIONS:
            raise StoreError(
                f"{self._path} is a sync store of schema version {found}; this "
                f"version of gex reads and writes schema version {SCHEMA_VERSION}"
            )
        return found

    def _migrate(self) -> None:
        """Bring a store of an earlier schema version to this one, in one transaction.

        The version is read again once the store is held for writing (another
        process may have brought it there first); then the statements of
        :data:`MIGRATIONS` from it on are made, and this version written. Each
        statement makes a table or an index and rewrites no row; a failure,
        or a stop, anywhere in it leaves the store as it was, to be brought
        the next time it is opened.

        Raises
        ------
        StoreError
            If the version read is unknown here, or SQLite refuses a
            statement.
        """
        refusal = (
            f"cannot bring the sync store {self._path} to schema version"
            f" {SCHEMA_VERSION}"
        )
        with self._transaction(refusal) as connection:
            found = self._version()
            if found == SCHEMA_VERSION:
                return
            for version in range(found, SCHEMA_VERSION):
                for statement in MIGRATIONS[version]:
                    connection.execute(statement)
            connection.execute(
                "UPDATE store_info SET schema_version = ?", (SCHEMA_VERSION,)
            )
        _log.info(
            "brought the sync store %s from schema version %s to %s",
            self._path,
            found,
            SCHEMA_VERSION,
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

    def _rows(self, what: str, query: str, parameters: Sequence[Any] = ()) -> list[Any]:
        """Read rows of the store, all of them, in its own words if SQLite refuses.

        Parameters
        ----------
        what : str
            What is read, for the words of a refusal (:meth:`_cannot_read`).
        query : str
            The statement.
        parameters : Sequence[Any]
            Its values.

        Returns
        -------
        list[Any]
            Its rows.

        Raises
        ------
        StoreError
            If SQLite refuses, or a value asked with is one it cannot hold.
        """
        with self._refusing(self._cannot_read(what)) as connection:
            return connection.execute(query, parameters).fetchall()

    def _one(self, what: str, query: str, parameters: Sequence[Any] = ()) -> Any:
        """Read one row of the store, in its own words if SQLite refuses.

        Parameters
        ----------
        what : str
            What is read, for the words of a refusal (:meth:`_cannot_read`).
        query : str
            The statement.
        parameters : Sequence[Any]
            Its values.

        Returns
        -------
        Any
            Its first row; None if it has none.

        Raises
        ------
        StoreError
            If SQLite refuses, or a value asked with is one it cannot hold.
        """
        with self._refusing(self._cannot_read(what)) as connection:
            return connection.execute(query, parameters).fetchone()

    def _run_state(self, run_id: int) -> tuple[str | None, str]:
        """Read when a run ended, and its phase.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        tuple[str or None, str]
            When it ended (None if it has not), and the phase it is at or
            ended in.

        Raises
        ------
        StoreError
            If there is no such run, or the store cannot be read.
        """
        row = self._one(
            f"run {run_id}",
            "SELECT ended_at, phase FROM run WHERE run_id = ?",
            (run_id,),
        )
        if row is None:
            raise StoreError(f"there is no run {run_id}")
        return row

    def _require_unfinished(self, run_id: int) -> str:
        """Refuse a run that has ended.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        str
            The phase it is at.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended.
        """
        ended_at, phase = self._run_state(run_id)
        if ended_at is not None:
            raise StoreError(f"run {run_id} has ended")
        return phase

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
        row = self._one(
            f"the unfinished run of kind {kind!r}",
            f"SELECT {_RUN_COLUMNS} FROM run"
            " WHERE kind = ? AND ended_at IS NULL ORDER BY run_id DESC LIMIT 1",
            (kind,),
        )
        return None if row is None else _run(row)

    def current_phase(self, run: Run) -> str | None:
        """Tell the phase of a run, if it is the unfinished run of its kind.

        Parameters
        ----------
        run : Run
            The run.

        Returns
        -------
        str or None
            The phase it has reached; None if it has ended, or is not the
            unfinished run of its kind.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        unfinished = self.unfinished_run(run.kind)
        if unfinished is None or unfinished.run_id != run.run_id:
            return None
        return unfinished.phase

    def package_version(self, run_id: int) -> str:
        """Read the version of the package that began a run.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        str
            Its ``package_version``, as begun.

        Raises
        ------
        StoreError
            If there is no such run, or the store cannot be read.
        """
        row = self._one(
            f"run {run_id}",
            "SELECT package_version FROM run WHERE run_id = ?",
            (run_id,),
        )
        if row is None:
            raise StoreError(f"there is no run {run_id}")
        return row[0]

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
        row = self._one(
            f"the last ended run of kind {kind!r}",
            f"SELECT {_RUN_COLUMNS}, note FROM run"
            " WHERE kind = ? AND ended_at IS NOT NULL ORDER BY run_id DESC LIMIT 1",
            (kind,),
        )
        if row is None:
            return None
        return _run(row), row[5]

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
            run, or it has ended, or it has reached ``FETCH`` and the phase
            comes before the one it is at (carrying its plan out has begun,
            and is not undone by a phase). The phase is kept.
        """
        if phase not in model.WORKING_PHASES:
            raise StoreError(
                f"{phase!r} is not a phase a run works in; a run ends through end_run"
            )
        refusal = f"cannot set the phase of run {run_id}"
        with self._transaction(refusal) as connection:
            current = self._require_unfinished(run_id)
            order = model.WORKING_PHASES
            carrying_out = current in model.CARRYING_OUT_PHASES
            if carrying_out and order.index(phase) < order.index(current):
                raise StoreError(
                    f"{refusal}: it is at phase {current}, and a run that has"
                    f" reached {model.FETCH} is not taken back to {phase}"
                )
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
        row = self._one(
            f"the counts of run {run_id}",
            "SELECT count_before, count_after FROM run WHERE run_id = ?",
            (run_id,),
        )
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
            self._run_state(run_id)
            connection.execute(
                "INSERT INTO event (run_id, at, kind, record_id, file_id, words)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, now, redact(kind), record_id, file_id, redact(words)),
            )

    def events(
        self, run_id: int, kinds: Collection[str] | None = None
    ) -> list[tuple[str, str, int | None, str | None, str]]:
        """Read the events of a run, or those of some kinds, in the order they were added.

        Parameters
        ----------
        run_id : int
            The run.
        kinds : Collection[str] or None
            The kinds of event read, as they were added; None for every kind.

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
        query, parameters = _of_kinds(run_id, kinds)
        return self._rows(
            f"the events of run {run_id}", f"{query} ORDER BY event_id", parameters
        )

    def last_event(
        self, run_id: int, kinds: Collection[str]
    ) -> tuple[str, str, int | None, str | None, str] | None:
        """Read the event of some kinds that a run added last.

        Parameters
        ----------
        run_id : int
            The run.
        kinds : Collection[str]
            The kinds of event, as they were added.

        Returns
        -------
        tuple[str, str, int or None, str or None, str] or None
            When, its kind, its record, its file and its words; None if the
            run has no event of those kinds.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        query, parameters = _of_kinds(run_id, kinds)
        return self._one(
            f"the events of run {run_id}",
            f"{query} ORDER BY event_id DESC LIMIT 1",
            parameters,
        )

    def stream_events(
        self, run_id: int, *, leaving_out: Collection[str] = ()
    ) -> Iterator[tuple[str, str, int | None, str | None, str]]:
        """Read the events of a run, but those of some kinds, in the order they were added.

        The events are read while they are yielded, so that a run of any
        length is read in little memory. Do not write to the store while
        iterating: collect what is read first, and write after.

        Parameters
        ----------
        run_id : int
            The run.
        leaving_out : Collection[str]
            The kinds of event not read.

        Yields
        ------
        tuple[str, str, int or None, str or None, str]
            For each event: when, its kind, its record, its file and its
            words.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        with self._refusing(self._cannot_read(f"the events of run {run_id}")):
            yield from self._connection.execute(
                "SELECT at, kind, record_id, file_id, words FROM event"
                " WHERE run_id = ? AND kind NOT IN (SELECT value FROM json_each(?))"
                " ORDER BY event_id",
                (run_id, json.dumps(list(leaving_out), ensure_ascii=False)),
            )

    def event_counts(self, run_id: int) -> dict[str, tuple[int, int]]:
        """Count a run's events of each kind: all of them, and what they are about.

        One statement. An event is about a record, a file of a record, or
        neither: two events of a kind about the same record (and the same
        file, or no file) count once in the second count, and the events of
        a kind about neither count as one.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        dict[str, tuple[int, int]]
            For each kind of event the run has: how many events, and how many
            records, or files of a record, they are about, each once.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        return {
            kind: (events, once)
            for kind, events, once in self._rows(
                f"the events of run {run_id}",
                "SELECT kind, count(*), count(DISTINCT coalesce(record_id, '')"
                " || '/' || coalesce(file_id, '')) FROM event WHERE run_id = ?"
                " GROUP BY kind",
                (run_id,),
            )
        }

    def last_kinds_of_files(
        self, run_id: int, kinds: Collection[str]
    ) -> dict[str, int]:
        """Count the files a run's events of some kinds are about, each by its last.

        One statement. A file is a record and a file id; the events of those
        kinds about one file, by the order they were added, give it the kind
        of the last of them, and it counts once, for that kind alone (an
        event without a file id counts so for its record, and events about
        neither, as one).

        Parameters
        ----------
        run_id : int
            The run.
        kinds : Collection[str]
            The kinds of event, as they were added.

        Returns
        -------
        dict[str, int]
            For each of those kinds that some file's last event is of, how
            many files.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        return {
            kind: files
            for kind, files in self._rows(
                f"the events of run {run_id}",
                "SELECT kind, count(*) FROM (SELECT kind, row_number() OVER"
                " (PARTITION BY record_id, file_id ORDER BY event_id DESC) AS latest"
                " FROM event WHERE run_id = ? AND kind IN (SELECT value FROM"
                " json_each(?))) WHERE latest = 1 GROUP BY kind",
                (run_id, json.dumps(list(kinds), ensure_ascii=False)),
            )
        }

    def records_of_events(self, run_id: int, kinds: Collection[str]) -> int:
        """Count the records a run's events of some kinds are about, each once.

        Parameters
        ----------
        run_id : int
            The run.
        kinds : Collection[str]
            The kinds of event, as they were added.

        Returns
        -------
        int
            How many records, each once, events of any of those kinds are
            about.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        (count,) = self._one(
            f"the events of run {run_id}",
            "SELECT count(DISTINCT record_id) FROM event WHERE run_id = ?"
            " AND kind IN (SELECT value FROM json_each(?))",
            (run_id, json.dumps(list(kinds), ensure_ascii=False)),
        )
        return count

    def has_event(
        self, run_id: int, kind: str, *, record_id: int | None = None
    ) -> bool:
        """Tell whether a run has an event of a kind, about a record if one is named.

        Parameters
        ----------
        run_id : int
            The run.
        kind : str
            The kind of event, as it was added.
        record_id : int or None
            The record the event must be about; None for any event of the
            kind, about a record or not.

        Returns
        -------
        bool
            True if the run has one.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        query = "SELECT 1 FROM event WHERE run_id = ? AND kind = ?"
        parameters: tuple[object, ...] = (run_id, kind)
        if record_id is not None:
            query += " AND record_id = ?"
            parameters += (record_id,)
        (found,) = self._one(
            f"the events of run {run_id}", f"SELECT EXISTS ({query})", parameters
        )
        return bool(found)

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
        return [
            at
            for (at,) in self._rows(
                "the requests",
                "SELECT at FROM request WHERE at >= ? ORDER BY at",
                (since,),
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
        row = self._one("the hold-off", "SELECT not_before FROM hold_off WHERE one = 1")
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
                fields = _fields_json(record.record_id, record.fields, refusal)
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
        (last,) = self._one(
            f"the listing of run {run_id}",
            "SELECT coalesce(max(record_id), 0) FROM listed_record WHERE run_id = ?",
            (run_id,),
        )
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
        (count,) = self._one(
            f"the listing of run {run_id}",
            "SELECT count(*) FROM listed_record WHERE run_id = ?",
            (run_id,),
        )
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
        return dict(
            self._rows(
                f"the listing of run {run_id}",
                "SELECT type, count(*) FROM listed_record WHERE run_id = ?"
                " GROUP BY type ORDER BY type",
                (run_id,),
            )
        )

    def missing_from_listing(self, run_id: int) -> list[int]:
        """Find the records known as listed that a run's listing lacks.

        The listing's ids are read, and its files looked at, then the known
        records' ids and statuses: no record's fields are read. A store that
        cannot be read is refused at the first table that fails, the
        listing's before the records', in the words of
        :meth:`listed_records` and :meth:`known_records`.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        list[int]
            Their ids, ascending.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        listing = f"the listing of run {run_id}"
        listed = {
            record_id
            for (record_id,) in self._rows(
                listing,
                "SELECT record_id FROM listed_record WHERE run_id = ?",
                (run_id,),
            )
        }
        self._rows(
            listing,
            f"SELECT record_id, {_LISTED_FILE_COLUMNS} FROM listed_file"
            " WHERE run_id = ? ORDER BY record_id, position LIMIT 1",
            (run_id,),
        )
        return [
            record_id
            for record_id, status in self._rows(
                "the known records",
                "SELECT record_id, status FROM record ORDER BY record_id",
            )
            if status == model.LISTED and record_id not in listed
        ]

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
                # The columns after the record's id are in the order of the
                # fields; the last is the flag.
                listed.append(model.ListedFile(*pending[1:-1], bool(pending[-1])))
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
        for record_id, record_type, fields, *rest in self._connection.execute(
            f"SELECT {_KNOWN_RECORD_COLUMNS} FROM record ORDER BY record_id"
        ):
            yield KnownRecord(record_id, record_type, json.loads(fields), *rest)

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
        for row in rows:
            yield _known_file(row)

    def check_rows(
        self,
        run_id: int,
        records: Iterable[KnownRecord],
        files: Iterable[KnownFile],
    ) -> None:
        """Put rows of ``record`` and ``file`` to the store's checks, keeping none.

        Each record is written by :data:`_PUT_RECORD` for the run (its seen
        runs the run's, or the row's own), then again as :meth:`settle`
        writes it (its seen runs as given), and the files by
        :data:`_PUT_FILE`, the records first, in one transaction that is
        always rolled back: the store is left as it was, whether they pass
        or not. Rows that pass are rows those statements take, in that order
        on the store as it is, and rows :meth:`settle` takes, a record with
        its files.

        Parameters
        ----------
        run_id : int
            The run that would write them.
        records : Iterable[KnownRecord]
            The records, read once.
        files : Iterable[KnownFile]
            The files, read once.

        Raises
        ------
        RowRefused
            At the first row the store refuses (a value its column refuses, a
            record's fields that are not JSON, a value SQLite cannot hold, a
            file of a record not known, a run that is not there), naming the
            record, or the file and its record, and why.
        StoreError
            If there is no such run, or it has ended, or the store cannot be
            written (it is held by another, or cannot be written by this
            user).
        """
        refusal = f"cannot check the rows of run {run_id}"
        connection = self._connection
        with self._refusing(refusal):
            connection.execute("BEGIN IMMEDIATE")
        try:
            self._require_unfinished(run_id)
            for record in records:
                what = f"record {record.record_id}"
                refused = f"the store refuses {what}"
                try:
                    values = _record_values(record, refused, run_id=run_id)
                    row = _record_values(record, refused)
                except StoreError as error:
                    raise RowRefused(str(error)) from error
                # As the run would write it on the store as it is, then as
                # settle writes it: the second takes the first's place.
                _check_row(connection, _PUT_RECORD, values, what)
                _check_row(connection, _SETTLE_RECORD, row, what)
            for known in files:
                what = f"file {known.file_id} of record {known.record_id}"
                _check_row(connection, _PUT_FILE, _file_values(known), what)
        finally:
            # A rollback that fails leaves nothing committed either.
            with suppress(sqlite3.Error):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")

    def _update_file(
        self,
        refusal: str,
        record_id: int,
        file_id: str,
        assignments: str,
        values: tuple[Any, ...],
    ) -> None:
        """Change columns of one file of a record, in one transaction.

        Parameters
        ----------
        refusal : str
            What the store says, before why, if it cannot.
        record_id : int
            The record whose file it is.
        file_id : str
            The file.
        assignments : str
            The ``SET`` clause's assignments, each value a ``?``.
        values : tuple[Any, ...]
            Their values, in order.

        Raises
        ------
        StoreError
            If the store does not know the file under the record, or a value
            is one its column refuses.
        """
        with self._transaction(refusal) as connection:
            changed = connection.execute(
                f"UPDATE file SET {assignments} WHERE record_id = ? AND file_id = ?",
                (*values, record_id, file_id),
            ).rowcount
            if changed != 1:
                raise StoreError(
                    f"{refusal}: there is no file {file_id} of record {record_id}"
                )

    def note_miss(
        self,
        run_id: int,
        record_id: int,
        answered: bool,
        *,
        event: tuple[str, str, str] | None = None,
    ) -> None:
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
        event : tuple[str, str, str] or None
            An event about the record, its kind, words and time (in UTC), to
            add in the same transaction: the miss and the event are kept
            together or not at all.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or the run has already
            noted the record, or the event's time is not written in UTC.
            Nothing is kept.
        """
        refusal = f"cannot note that run {run_id} missed record {record_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "INSERT INTO miss (run_id, record_id, answered) VALUES (?, ?, ?)",
                (run_id, record_id, answered),
            )
            if event is not None:
                kind, words, now = event
                connection.execute(
                    "INSERT INTO event (run_id, at, kind, record_id, file_id, words)"
                    " VALUES (?, ?, ?, ?, NULL, ?)",
                    (run_id, now, redact(kind), record_id, redact(words)),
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
        return {
            record_id: bool(answered)
            for record_id, answered in self._rows(
                f"the misses of run {run_id}",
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
            If there is no such run, or it has ended, or it is at phase
            ``FETCH`` or later (carrying out its plan has begun: the plan is
            final), or an action of the plan it has is done, or an action is
            not of a known kind. The plan the run had is kept.
        """
        refusal = f"cannot set the plan of run {run_id}"
        with self._transaction(refusal) as connection:
            phase = self._require_unfinished(run_id)
            if phase in model.CARRYING_OUT_PHASES:
                raise StoreError(
                    f"{refusal}: it is at phase {phase}; a plan is not replaced"
                    " once carrying it out has begun"
                )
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
        return [
            Action(*row)
            for row in self._rows(
                f"the plan of run {run_id}",
                "SELECT kind, record_id, file_id, source, target, reason"
                " FROM action WHERE run_id = ? ORDER BY seq",
                (run_id,),
            )
        ]

    def pending_actions(self, run_id: int) -> list[tuple[int, Action]]:
        """Read the actions of a run's plan that are not done.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        list[tuple[int, Action]]
            Each action not done, with its place in the plan (from 1), in
            order.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        return [
            (seq, Action(*rest))
            for seq, *rest in self._rows(
                f"the plan of run {run_id}",
                "SELECT seq, kind, record_id, file_id, source, target, reason"
                " FROM action WHERE run_id = ? AND done_at IS NULL ORDER BY seq",
                (run_id,),
            )
        ]

    def plan(self, run_id: int) -> list[tuple[int, Action, bool]]:
        """Read a run's plan, each action with whether it is done.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        list[tuple[int, Action, bool]]
            Each action with its place in the plan (from 1) and whether it
            is done, in order: what :meth:`actions` and
            :meth:`pending_actions` give, in one read.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        return [
            (seq, Action(*rest), bool(done))
            for seq, *rest, done in self._rows(
                f"the plan of run {run_id}",
                "SELECT seq, kind, record_id, file_id, source, target, reason,"
                " done_at IS NOT NULL FROM action WHERE run_id = ? ORDER BY seq",
                (run_id,),
            )
        ]

    def pending_count(self, run_id: int) -> int:
        """Count the actions of a run's plan that are not done.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        int
            How many.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        (count,) = self._one(
            f"the plan of run {run_id}",
            "SELECT count(*) FROM action WHERE run_id = ? AND done_at IS NULL",
            (run_id,),
        )
        return count

    def mark_actions_done(self, run_id: int, seqs: Sequence[int], now: str) -> None:
        """Record that actions of a run's plan were carried out, all or none.

        Parameters
        ----------
        run_id : int
            The run.
        seqs : Sequence[int]
            The actions' places in the plan.
        now : str
            The time, in UTC.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or an action is not in
            its plan, or is done already (also when named twice), or the time
            is not written in UTC. None is marked.
        """
        refusal = f"cannot mark actions of run {run_id} done"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            _mark_done(connection, run_id, seqs, now, refusal)

    def settle(
        self,
        run_id: int,
        seqs: Sequence[int],
        now: str,
        *,
        record: KnownRecord | None = None,
        files: Sequence[KnownFile] = (),
    ) -> None:
        """Mark a record's actions done and write its rows, in one transaction.

        The actions are marked as :meth:`mark_actions_done` marks them; then
        the record is written whole, as given, in place of its row: every
        column as :data:`_PUT_RECORD` writes one, but ``first_seen_run`` and
        ``last_seen_run`` as the record carries them (:meth:`seen_by` sets
        those of the records a run listed); then the files, by
        :data:`_PUT_FILE`. A stop anywhere before it returns, a
        kill among them, leaves none of it: the marks and the rows come
        together or not at all.

        Parameters
        ----------
        run_id : int
            The run.
        seqs : Sequence[int]
            The places in its plan of the actions carried out.
        now : str
            The time, in UTC.
        record : KnownRecord or None
            The record's row; None to write none (a record neither listed nor
            known).
        files : Sequence[KnownFile]
            The rows of its files.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or an action is not in
            its plan or is done already (also when named twice), or the time
            is not written in UTC, or the record's fields are not JSON, or a
            value is one its column refuses, or a file's record is not known.
            Nothing is marked or written.
        """
        refusal = f"cannot settle actions of run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            _mark_done(connection, run_id, seqs, now, refusal)
            if record is not None:
                connection.execute(_SETTLE_RECORD, _record_values(record, refusal))
            connection.executemany(_PUT_FILE, (_file_values(known) for known in files))

    def seen_by(self, run_id: int) -> int:
        """Record that a run's listing gave the known records it gave.

        For every known record of the run's listing, ``last_seen_run``
        becomes the run, and ``first_seen_run`` too where it is NULL; nothing
        else of the row changes. One statement: no read is open while it
        writes.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        int
            How many records it changed; a record already so is not written
            again.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended.
        """
        refusal = f"cannot record the records run {run_id} saw"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            return connection.execute(
                "UPDATE record SET last_seen_run = :run,"
                " first_seen_run = coalesce(first_seen_run, :run)"
                " WHERE record_id IN"
                " (SELECT record_id FROM listed_record WHERE run_id = :run)"
                " AND (last_seen_run IS NOT :run OR first_seen_run IS NULL)",
                {"run": run_id},
            ).rowcount

    # The files a run fetched.

    def note_fetched(
        self, run_id: int, record_id: int, file_id: str, fetched: Fetched
    ) -> None:
        """Note a file a run has fetched whole into staging, in place of any note.

        Parameters
        ----------
        run_id : int
            The run.
        record_id : int
            The record whose file it is; the store need not know it yet.
        file_id : str
            The file.
        fetched : Fetched
            What was fetched.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or a value is one its
            column refuses. The note it had is kept.
        """
        refusal = (
            f"cannot note file {file_id} of record {record_id} fetched by run {run_id}"
        )
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            connection.execute(
                f"INSERT INTO staged (run_id, record_id, file_id, {_STAGED_COLUMNS})"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (run_id, record_id, file_id) DO UPDATE SET"
                " bytes = excluded.bytes, sha256 = excluded.sha256,"
                " etag = excluded.etag, md5_checked = excluded.md5_checked,"
                " fetched_at = excluded.fetched_at",
                (
                    run_id,
                    record_id,
                    file_id,
                    fetched.bytes,
                    fetched.sha256,
                    fetched.etag,
                    fetched.md5_checked,
                    fetched.at,
                ),
            )

    def forget_fetched(self, run_id: int, record_id: int, file_id: str) -> None:
        """Forget that a run fetched a file, if it noted it.

        Parameters
        ----------
        run_id : int
            The run.
        record_id : int
            The record whose file it is.
        file_id : str
            The file.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended.
        """
        refusal = f"cannot forget file {file_id} of record {record_id} fetched by run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            connection.execute(
                "DELETE FROM staged WHERE run_id = ? AND record_id = ? AND file_id = ?",
                (run_id, record_id, file_id),
            )

    def fetched(self, run_id: int) -> dict[tuple[int, str], Fetched]:
        """Read the files a run has noted as fetched, ended or not.

        Parameters
        ----------
        run_id : int
            The run.

        Returns
        -------
        dict[tuple[int, str], Fetched]
            By record and file id, in that order, what was fetched.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        rows = self._rows(
            f"the files run {run_id} fetched",
            f"SELECT record_id, file_id, {_STAGED_COLUMNS} FROM staged"
            " WHERE run_id = ? ORDER BY record_id, file_id",
            (run_id,),
        )
        return {
            (record_id, file_id): Fetched(length, sha256, etag, bool(md5_checked), at)
            for record_id, file_id, length, sha256, etag, md5_checked, at in rows
        }

    # What verify checks.

    def note_check(
        self, record_id: int, file_id: str, *, at: str, etag: str | None
    ) -> None:
        """Record when our copy of a file was checked against the file store.

        Parameters
        ----------
        record_id : int
            The record whose copy it is.
        file_id : str
            The file.
        at : str
            When it was checked, in UTC: its ``checked_at``.
        etag : str or None
            The ETag of the blob our copy was found equal to, written in
            place of the one the row has; None leaves the row's as it is (an
            upload passed by).

        Raises
        ------
        StoreError
            If the store does not know the file under the record, or a value
            is one its column refuses.
        """
        self._update_file(
            f"cannot note the check of file {file_id} of record {record_id}",
            record_id,
            file_id,
            "checked_at = ?, etag = coalesce(?, etag)",
            (at, etag),
        )

    def mark_to_fetch(self, record_id: int, file_id: str) -> None:
        """Mark a file of a record to be fetched, its copy standing where it is.

        Its status becomes ``TO_FETCH``; every other column stays, so that
        the next run's plan finds the copy at ``place`` and archives it.

        Parameters
        ----------
        record_id : int
            The record whose file it is.
        file_id : str
            The file.

        Raises
        ------
        StoreError
            If the store does not know the file under the record.
        """
        self._update_file(
            f"cannot mark file {file_id} of record {record_id} to fetch",
            record_id,
            file_id,
            "status = ?",
            (model.TO_FETCH,),
        )

    def records_to_check(
        self, types: Collection[str], *, after: int, uploads: bool, limit: int
    ) -> list[int]:
        """Find the records that hold a file to be checked against the file store.

        One statement, read whole before it returns.

        Parameters
        ----------
        types : Collection[str]
            The types of record to look at.
        after : int
            The id the records found are above.
        uploads : bool
            Whether a file passed by as an upload (``checked_at`` set,
            ``etag`` NULL) is to be checked too.
        limit : int
            How many records at most; none if it is 0 or less.

        Returns
        -------
        list[int]
            The ids above ``after``, ascending, of records ``LISTED``, of a
            type in ``types``, with a file ``HELD`` whose ``checked_at`` is
            NULL or, with ``uploads``, whose ``etag`` is NULL.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        if limit <= 0:
            return []
        return [
            record_id
            for (record_id,) in self._rows(
                "the records to check",
                "SELECT record_id FROM record WHERE record_id > ? AND status = ?"
                " AND type IN (SELECT value FROM json_each(?))"
                " AND EXISTS (SELECT 1 FROM file"
                " WHERE file.record_id = record.record_id AND file.status = ?"
                " AND (file.checked_at IS NULL OR (? AND file.etag IS NULL)))"
                " ORDER BY record_id LIMIT ?",
                (
                    after,
                    model.LISTED,
                    json.dumps(list(types), ensure_ascii=False),
                    model.HELD,
                    uploads,
                    limit,
                ),
            )
        ]

    def last_record_of(self, run_id: int, kind: str) -> int | None:
        """Find the highest record a run's events of a kind are about.

        Parameters
        ----------
        run_id : int
            The run.
        kind : str
            The kind of event, as it was added.

        Returns
        -------
        int or None
            The highest ``record_id`` of those events; None if none is about
            a record.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        (last,) = self._one(
            f"the events of run {run_id}",
            "SELECT max(record_id) FROM event WHERE run_id = ? AND kind = ?",
            (run_id, kind),
        )
        return last

    # The listings of runs that have ended.

    def clear_listings(self, keep: int) -> int:
        """Delete the listings of every run that has ended, but one.

        The rows of ``listed_file`` and ``listed_record`` of every ended run
        but ``keep`` go, in one transaction of two statements; those of an
        unfinished run stay, and so does every other row of those runs. The
        file does not shrink (no ``VACUUM``): its freed pages take the next
        listing.

        Parameters
        ----------
        keep : int
            The run whose listing stays (the last one, which the next run
            compares nothing with but a report may read).

        Returns
        -------
        int
            How many listed records went, their files with them.

        Raises
        ------
        StoreError
            If the store cannot be written.
        """
        ended = "SELECT run_id FROM run WHERE ended_at IS NOT NULL AND run_id != ?"
        with self._transaction("cannot clear the listings of ended runs") as connection:
            connection.execute(
                f"DELETE FROM listed_file WHERE run_id IN ({ended})", (keep,)
            )
            return connection.execute(
                f"DELETE FROM listed_record WHERE run_id IN ({ended})", (keep,)
            ).rowcount


def _of_kinds(
    run_id: int, kinds: Collection[str] | None
) -> tuple[str, tuple[object, ...]]:
    """Give the statement that reads a run's events, of some kinds if named.

    Parameters
    ----------
    run_id : int
        The run.
    kinds : Collection[str] or None
        The kinds of event read, as they were added; None for every kind.

    Returns
    -------
    tuple[str, tuple[object, ...]]
        The statement, without its order, and its values.
    """
    query = "SELECT at, kind, record_id, file_id, words FROM event WHERE run_id = ?"
    if kinds is None:
        return query, (run_id,)
    return (
        f"{query} AND kind IN (SELECT value FROM json_each(?))",
        (run_id, json.dumps(list(kinds), ensure_ascii=False)),
    )


def _mark_done(
    connection: sqlite3.Connection,
    run_id: int,
    seqs: Sequence[int],
    now: str,
    refusal: str,
) -> None:
    """Mark actions of a run's plan done, in the transaction under way.

    Parameters
    ----------
    connection : sqlite3.Connection
        The store's connection, in a transaction.
    run_id : int
        The run, unfinished.
    seqs : Sequence[int]
        The actions' places in the plan.
    now : str
        The time, in UTC.
    refusal : str
        What the store says, before why, if one cannot be marked.

    Raises
    ------
    StoreError
        If an action is not in the plan, or is done already (also when named
        twice). What was marked before it is the transaction's to undo.
    """
    for seq in seqs:
        changed = connection.execute(
            "UPDATE action SET done_at = ?"
            " WHERE run_id = ? AND seq = ? AND done_at IS NULL",
            (now, run_id, seq),
        ).rowcount
        if changed == 1:
            continue
        there = connection.execute(
            "SELECT 1 FROM action WHERE run_id = ? AND seq = ?",
            (run_id, seq),
        ).fetchone()
        if there is None:
            raise StoreError(f"{refusal}: run {run_id} has no action {seq}")
        raise StoreError(f"{refusal}: action {seq} of run {run_id} is done already")
