"""The sync's state: one SQLite file that knows a source's records and files.

The store keeps what a run needs from the runs before it and from its own
earlier attempts: the records of the source known by their ids and their
files by record and file id, the listing a run has made so far, the plan
of a run, the runs and what happened in them, and the times of recent
requests to the API and the wait it last asked for, so that the rate limit
holds across a restart. It never reads a clock: times are given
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

The tables and their columns are described in
:mod:`geotech_extract.sync.schema`.

The methods of this module write the runs, events, requests, listings,
misses, plans and the progress of a plan, and the rows of ``record`` and
``file`` (:meth:`Store.put_records`, :meth:`Store.put_files`, a file's hash);
:meth:`Store.check_rows` puts such rows to the store's checks and keeps none.
A run that has ended takes no more listing, misses, plan, counts, records
or marks of actions done, but events; a plan is not replaced once one of its
actions is done or its run has reached ``APPLY``, a run that has reached
``APPLY`` is not set back to an earlier phase, and an action done is not
marked again.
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
from geotech_extract.sync import model
from geotech_extract.sync.model import (
    Action,
    KnownFile,
    KnownRecord,
    ListedRecord,
    Run,
)
from geotech_extract.sync.schema import SCHEMA, SCHEMA_VERSION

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
_KNOWN_FILE_KEY = ("record_id", "file_id")
"""The key of ``file``: a file id is unique within a record."""
_PAGE = 1000
"""How many files :meth:`Store.files_without_hash` reads at a time."""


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
    (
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
    ) = row
    return KnownFile(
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


_PUT_RECORD = (
    "INSERT INTO record (record_id, type, fields, created_at, status,"
    " first_seen_run, last_seen_run, first_missed_run)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    " ON CONFLICT (record_id) DO UPDATE SET type = excluded.type,"
    " fields = excluded.fields, created_at = excluded.created_at,"
    " status = excluded.status,"
    " first_seen_run = coalesce(record.first_seen_run,"
    " excluded.first_seen_run),"
    f" last_seen_run = CASE WHEN excluded.status = '{model.LISTED}'"
    " THEN excluded.last_seen_run"
    " ELSE coalesce(record.last_seen_run, excluded.last_seen_run) END,"
    " first_missed_run = excluded.first_missed_run"
)
"""The statement that writes a record as a run knows it, in place of its row
(:meth:`Store.put_records`); its values are :func:`_record_values`."""

_PUT_FILE = (
    f"INSERT INTO file ({', '.join(_KNOWN_FILE_NAMES)})"
    f" VALUES ({', '.join('?' for _ in _KNOWN_FILE_NAMES)})"
    f" ON CONFLICT ({', '.join(_KNOWN_FILE_KEY)}) DO UPDATE SET "
    + ", ".join(
        f"{name} = excluded.{name}"
        for name in _KNOWN_FILE_NAMES
        if name not in _KNOWN_FILE_KEY
    )
)
"""The statement that writes a file as known, in place of the row of its record
and file id (:meth:`Store.put_files`); its values are :func:`_file_values`."""


def _record_values(run_id: int, record: KnownRecord, refusal: str) -> tuple[Any, ...]:
    """Give the values of :data:`_PUT_RECORD` for a record.

    Parameters
    ----------
    run_id : int
        The run that writes it: a record ``LISTED`` was seen by it.
    record : KnownRecord
        The record.
    refusal : str
        What the store says, before why, if its fields cannot be written.

    Returns
    -------
    tuple[Any, ...]
        The values, in the statement's order.

    Raises
    ------
    StoreError
        If its fields are not a mapping of JSON values.
    """
    listed = record.status == model.LISTED
    return (
        record.record_id,
        record.type,
        _fields_json(record.record_id, record.fields, refusal),
        record.created_at,
        record.status,
        run_id if listed else record.first_seen_run,
        run_id if listed else record.last_seen_run,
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
        :data:`_PUT_RECORD` or :data:`_PUT_FILE`.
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
                for statement in SCHEMA:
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
            run, or it has ended, or it has reached ``APPLY`` and the phase
            comes before the one it is at (carrying its plan out has begun,
            and is not undone by a phase). The phase is kept.
        """
        if phase not in model.WORKING_PHASES:
            raise StoreError(
                f"{phase!r} is not a phase a run works in; a run ends through end_run"
            )
        refusal = f"cannot set the phase of run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            (current,) = connection.execute(
                "SELECT phase FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
            order = model.WORKING_PHASES
            if order.index(current) >= order.index(model.APPLY) and order.index(
                phase
            ) < order.index(current):
                raise StoreError(
                    f"{refusal}: it is at phase {current}, and a run that has"
                    f" reached {model.APPLY} is not taken back to {phase}"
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
        refusal = self._cannot_read(f"the events of run {run_id}")
        with self._refusing(refusal) as connection:
            (found,) = connection.execute(
                f"SELECT EXISTS ({query})", parameters
            ).fetchone()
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
        for row in rows:
            yield _known_file(row)

    def put_records(self, run_id: int, records: Iterable[KnownRecord]) -> None:
        """Write records as a run knows them, in place of the rows they had.

        Every column ``KnownRecord`` carries is written, but the runs that
        saw a record. A record ``LISTED`` was seen by this run: its
        ``last_seen_run`` becomes ``run_id``, and its ``first_seen_run`` stays
        the row's own if it has one, else becomes ``run_id``. A record ``NOT
        LISTED`` keeps the row's own runs where it has them, else takes those
        it carries (none, for a record known only from an older catalog).

        Parameters
        ----------
        run_id : int
            The run that writes them.
        records : Iterable[KnownRecord]
            The records, read once; each once.

        Raises
        ------
        StoreError
            If there is no such run, or it has ended, or a record's fields
            are not JSON, or a value is one its column refuses. None of the
            records is kept.
        """
        refusal = f"cannot put records for run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            connection.executemany(
                _PUT_RECORD,
                (_record_values(run_id, record, refusal) for record in records),
            )

    def put_files(self, files: Iterable[KnownFile]) -> None:
        """Write files as known, in place of the rows they had.

        A file is known by its record and its file id: a file takes the
        place of the row of its record and file id, and leaves the row of
        the same file id under another record as it is.

        Parameters
        ----------
        files : Iterable[KnownFile]
            The files, read once; each once. Every column ``KnownFile``
            carries is written.

        Raises
        ------
        StoreError
            If a file's record is not known, or a value is one its column
            refuses. None of the files is kept.
        """
        with self._transaction("cannot put files") as connection:
            connection.executemany(_PUT_FILE, (_file_values(known) for known in files))

    def check_rows(
        self,
        run_id: int,
        records: Iterable[KnownRecord],
        files: Iterable[KnownFile],
    ) -> None:
        """Put rows of ``record`` and ``file`` to the store's checks, keeping none.

        The rows are written as :meth:`put_records` and :meth:`put_files`
        write them, by the same statements, the records first, in one
        transaction that is always rolled back: the store is left as it was,
        whether they pass or not. Rows that pass are rows those two methods
        take, called in that order on the store as it is.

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
                try:
                    values = _record_values(run_id, record, f"the store refuses {what}")
                except StoreError as error:
                    raise RowRefused(str(error)) from error
                _check_row(connection, _PUT_RECORD, values, what)
            for known in files:
                what = f"file {known.file_id} of record {known.record_id}"
                _check_row(connection, _PUT_FILE, _file_values(known), what)
        finally:
            # A rollback that fails leaves nothing committed either.
            with suppress(sqlite3.Error):
                if connection.in_transaction:
                    connection.execute("ROLLBACK")

    def set_file_hash(
        self, record_id: int, file_id: str, *, bytes: int, sha256: str
    ) -> None:
        """Record the length and the SHA-256 of our copy of a file of a record.

        Parameters
        ----------
        record_id : int
            The record whose copy it is.
        file_id : str
            The file.
        bytes : int
            The length of our copy.
        sha256 : str
            Its SHA-256, 64 small hexadecimal digits.

        Raises
        ------
        StoreError
            If the store does not know the file under the record, or a value
            is one its column refuses.
        """
        refusal = f"cannot set the hash of file {file_id} of record {record_id}"
        with self._transaction(refusal) as connection:
            changed = connection.execute(
                "UPDATE file SET bytes = ?, sha256 = ?"
                " WHERE record_id = ? AND file_id = ?",
                (bytes, sha256, record_id, file_id),
            ).rowcount
            if changed != 1:
                raise StoreError(
                    f"{refusal}: there is no file {file_id} of record {record_id}"
                )

    def files_without_hash(self) -> Iterator[KnownFile]:
        """Read the held files whose copy has no SHA-256 recorded.

        They are read a page at a time, each page whole before it is
        yielded, so that :meth:`set_file_hash` may be called while
        iterating: no read is open between two files.

        Yields
        ------
        KnownFile
            Each file ``HELD`` whose ``sha256`` is NULL, by record and then by
            file id.

        Raises
        ------
        StoreError
            If the store cannot be read.
        """
        after: tuple[int, str] = (0, "")
        while True:
            with self._refusing(
                self._cannot_read("the files without a hash")
            ) as connection:
                rows = connection.execute(
                    f"SELECT {_KNOWN_FILE_COLUMNS} FROM file WHERE status = ?"
                    " AND sha256 IS NULL AND (record_id, file_id) > (?, ?)"
                    " ORDER BY record_id, file_id LIMIT ?",
                    (model.HELD, *after, _PAGE),
                ).fetchall()
            if not rows:
                return
            for row in rows:
                yield _known_file(row)
            last = rows[-1]
            after = (last[1], last[0])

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
            If there is no such run, or it has ended, or it is at phase
            ``APPLY`` or later (carrying out its plan has begun), or an action
            of the plan it has is done, or an action is not of a known kind.
            The plan the run had is kept.
        """
        refusal = f"cannot set the plan of run {run_id}"
        with self._transaction(refusal) as connection:
            self._require_unfinished(run_id)
            (phase,) = connection.execute(
                "SELECT phase FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
            if phase in (model.APPLY, model.CATALOG):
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
        refusal = self._cannot_read(f"the plan of run {run_id}")
        with self._refusing(refusal) as connection:
            return [
                (seq, Action(*rest))
                for seq, *rest in connection.execute(
                    "SELECT seq, kind, record_id, file_id, source, target, reason"
                    " FROM action WHERE run_id = ? AND done_at IS NULL ORDER BY seq",
                    (run_id,),
                )
            ]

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
                raise StoreError(
                    f"{refusal}: action {seq} of run {run_id} is done already"
                )
