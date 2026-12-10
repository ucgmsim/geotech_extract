"""The tables of the sync's store, and the statements that make them.

This file says what each table and column of the store
``state/sync.sqlite`` holds, and gives the SQL that makes them. Each column
checks its own values: for example, a phase, a status or a kind must be one
of the words of ``sync/model.py``.

Where it sits in a run: :class:`~geotech_extract.sync.store.Store` makes the
tables when it opens a new store, and brings an older store to this version.
``gex sync status`` (``sync/status.py``) reads :data:`SCHEMA_VERSION` and
:data:`MIGRATIONS` to say what to do with a store of another version. This
file calls only ``sync/model.py``, for the words that a column may hold.

When you would change it: to add a table or a column. Then raise
:data:`SCHEMA_VERSION`, and add to :data:`MIGRATIONS` the statements that
bring a store of the version before up to it.

Be careful: real stores already hold rows of these tables. A change of a
table, or of the words that a column may hold (a phase, a status, a kind),
needs a new schema version (section 8 of ``docs/how-the-sync-works.md``).
The tests of the versions are in ``tests/sync/test_store.py``. Read "The
store" in ``docs/how-the-sync-works.md`` before you change this file.

The details follow. :class:`~geotech_extract.sync.store.Store` makes them in a
new store (:data:`SCHEMA`), brings a store of an earlier version to this one
(:data:`MIGRATIONS`), and refuses a store of any other version
(:data:`SCHEMA_VERSION`). Version 2 is version 1 and the table ``staged``.

The tables. Each column's type is checked by the table; a time is a UTC
time, ``YYYY-MM-DDTHH:MM:SSZ``, unless it says *as listed* (then it is the
source's own text); a flag is 0 or 1; "-> t" is a foreign key to table
``t``.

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

``file``, one row a file the store knows of a record, and our copy of it,
key (``record_id``, ``file_id``). A file id is unique within a record, not
across records: a file id that two records list is two rows, each with its
own copy in its own record's folder:

- ``file_id`` TEXT: the file's id.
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
- ``etag`` TEXT or NULL: the ETag the file store gave with our copy, or
  with the blob our copy was last checked equal to; NULL for a copy never
  checked, or passed by as an upload.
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
- ``kind`` TEXT: ``archive``, ``rename``, ``fetch`` or ``mark``
  (``model.ACTION_KINDS``).
- ``record_id`` INTEGER: the record it is about.
- ``file_id`` TEXT or NULL: the file it is about.
- ``source``, ``target`` TEXT or NULL: the paths it takes a file from and
  puts it at, relative to the source's folder.
- ``reason`` TEXT: why it is planned.
- ``done_at`` TEXT or NULL: when the action was carried out; NULL until it
  is. Applying a plan sets it, so that an interrupted apply resumes at the
  first action not done; a plan is written with every one NULL.

``staged``, one row a file a run has fetched whole into staging and noted,
key (``run_id``, ``record_id``, ``file_id``). The rows of an ended run stay
(what it fetched; nothing reads them after):

- ``run_id`` INTEGER -> run.
- ``record_id`` INTEGER: the record whose file it is; the store need not
  know it yet.
- ``file_id`` TEXT: the file's id.
- ``bytes`` INTEGER: the length of the copy fetched, 0 or more.
- ``sha256`` TEXT: its SHA-256, 64 small hexadecimal digits.
- ``etag`` TEXT: the ETag the file store gave with it.
- ``md5_checked`` flag: whether its MD5 was checked against one the file
  store gave.
- ``fetched_at`` TEXT: when it was fetched.
"""

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from geotech_extract.sync import model

SCHEMA_VERSION = 2
"""The version of the store's tables. A store of version 1 is brought to it
(:data:`MIGRATIONS`); a store of any other version is refused."""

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


def _sha256(*, null: bool) -> str:
    """Declare the column ``sha256``: 64 small hexadecimal digits.

    Parameters
    ----------
    null : bool
        Whether it may be NULL.

    Returns
    -------
    str
        The column's declaration.
    """
    return _column(
        "sha256",
        "TEXT",
        "typeof(sha256) = 'text' AND length(sha256) = 64"
        " AND NOT sha256 GLOB '*[^0-9a-f]*'",
        null=null,
    )


_STAGED = f"""CREATE TABLE staged (
    {_integer("run_id")} REFERENCES run (run_id),
    {_integer("record_id")},
    {_text("file_id")},
    {_integer("bytes", least=0)},
    {_sha256(null=False)},
    {_text("etag")},
    {_flag("md5_checked")},
    {_utc("fetched_at")},
    PRIMARY KEY (run_id, record_id, file_id)
) WITHOUT ROWID"""
"""The statement that makes the table ``staged``, new in version 2."""

SCHEMA = (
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
    {_sha256(null=True)},
    {_text("etag", null=True)},
    {_utc("fetched_at", null=True)},
    {_text("origin", null=True)},
    {_utc("held_modified_at", null=True)},
    {_utc("checked_at", null=True)},
    {_text("place", null=True)},
    PRIMARY KEY (record_id, file_id)
) WITHOUT ROWID""",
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
    _STAGED,
)
"""The statements that make a new store's tables and indexes, in order."""

MIGRATIONS: Mapping[int, tuple[str, ...]] = MappingProxyType({1: (_STAGED,)})
"""By schema version, the statements that bring a store of that version to the
next. The store makes those of its version and of each later one, then writes
:data:`SCHEMA_VERSION`, in one transaction. Each makes a table or an index and
rewrites no row, so that bringing a large store is short. A version that is
neither a key nor :data:`SCHEMA_VERSION` is unknown, and refused."""
