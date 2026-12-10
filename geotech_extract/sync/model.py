"""What a sync knows of a source: records and files, listed and known, and its runs.

A *listed* record or file is one as a run's listing gave it; a *known* one
is what the store holds of it after the runs before. The words that a
status, a kind of action, a kind of run or a phase can be are the constants
below; the store's tables refuse any other.

Where it sits in a run: nearly every module of the sync reads its
constants and passes its records (:class:`Action`, :class:`Run`,
:class:`KnownFile` and the others) from one to another; the store
(``sync/store.py``) reads and writes them, and ``sync/schema.py`` makes
its tables accept only these words. ``statements.py`` reads it too. It
calls nothing of the package.

When you would change it: when the sync needs a new phase, status or kind,
or one of its classes needs a new field. A new word also needs a new schema
version (``sync/schema.py``).

Be careful: these words are stored in every store, and ``gex sync status``
reads them back: a word is renamed only with a new schema version (section
8 of ``docs/how-the-sync-works.md``). :data:`TAKEN_UP_WITHIN`, the 24 hours of
the rule of taking up, is here; ``sync/take_up.py`` says the rule.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

LISTED = "listed"
"""A known record that the last listing gave."""
NOT_LISTED = "not listed"
"""A known record that the source no longer lists."""
RECORD_STATUSES = (LISTED, NOT_LISTED)

HELD = "held"
"""A known file of which our copy is in the mirror."""
TO_FETCH = "to fetch"
"""A known file to be fetched: we hold no copy of it, or not the one listed."""
ARCHIVED = "archived"
"""A known file of which our copy went to the archive."""
NOT_HELD = "not held"
"""A known file of which we hold no copy and fetch none."""
FILE_STATUSES = (HELD, TO_FETCH, ARCHIVED, NOT_HELD)

FETCH = "fetch"
"""An action that fetches a file; also the phase of a run that fetches."""
RENAME = "rename"
"""An action that gives a held file another name."""
ARCHIVE = "archive"
"""An action that moves a file from the mirror to the archive."""
MARK = "mark"
"""An action that changes what the store knows of a record, and no file."""
ACTION_KINDS = (ARCHIVE, RENAME, FETCH, MARK)
KIND_ORDER = {kind: place for place, kind in enumerate(ACTION_KINDS)}
"""Each kind of action's place in :data:`ACTION_KINDS`: their order in a plan."""

LIST = "list"
"""The phase of a run that lists the source."""
COMPARE = "compare"
"""The phase of a run that compares the listing with what is known."""
PLAN = "plan"
"""The phase of a run that writes its plan."""
APPLY = "apply"
"""The phase of a run that applies its plan to the mirror."""
CATALOG = "catalog"
"""The phase of a run that writes the catalog of records."""
PLANNED = "planned"
"""A run that ended with its plan made, as it was asked to."""
DONE = "done"
"""A run that did all it was asked to."""
STOPPED = "stopped"
"""A run that stopped before it was done."""
WORKING_PHASES = (LIST, COMPARE, PLAN, FETCH, APPLY, CATALOG)
"""The phases of a run under way, in their order."""
ENDING_PHASES = (PLANNED, DONE, STOPPED)
"""The phases a run ends in."""
PHASES = WORKING_PHASES + ENDING_PHASES
CARRYING_OUT_PHASES = (FETCH, APPLY, CATALOG)
"""The phases of a run whose plan is final and being carried out: it is not taken
back to an earlier phase, and an unfinished one is taken up whatever its age."""
APPLYING_PHASES = (APPLY, CATALOG)
"""The phases of a run whose plan is being moved into the mirror: it asks nothing
more of the source, and is finished, never abandoned."""
TAKEN_UP_WITHIN = 24 * 3600.0
"""How long after it began, in seconds, a run unfinished before its plan is final
is taken up; after that it is ended, and a new run lists again."""

KIND_RUN = "run"
"""A run that brings the mirror to what the source lists (``gex sync run``)."""
KIND_BASELINE = "baseline"
"""The run that brought a mirror made before the sync into the store, once: an
adoption, made by ``gex sync baseline`` of an earlier version, which this one no
longer has. A store may hold one: ended, it is read as any run; unfinished, the
commands that waited for it refuse, in the words of :func:`adoption_left`."""
KIND_VERIFY = "verify"
"""A run that checks held files against the file store (``gex sync verify``)."""
RUN_KINDS = (KIND_RUN, KIND_BASELINE, KIND_VERIFY)
RUN_COMMAND = "gex sync run"
"""The command of a run of kind ``run``."""
VERIFY_COMMAND = "gex sync verify"
"""The command of a run of kind ``verify``."""


@dataclass(frozen=True)
class ListedFile:
    """A file as a listing gave it.

    Attributes
    ----------
    file_id : str
        The file's id (a GUID). A record may list one id twice, under two
        names, and two records may list one id.
    entry_id : str or None
        The id of the entry that lists the file, if it has one.
    name : str
        The file's name as listed.
    original_name : str or None
        The name the file was uploaded under, as listed.
    size : int or None
        The file's length in bytes, as listed.
    created_on : str or None
        When the source says the file was created, as listed.
    last_modified_on : str or None
        When the source says the file was last changed, as listed.
    is_deleted : bool
        Whether the source flags the file as deleted.
    """

    file_id: str
    entry_id: str | None
    name: str
    original_name: str | None
    size: int | None
    created_on: str | None
    last_modified_on: str | None
    is_deleted: bool


@dataclass(frozen=True)
class ListedRecord:
    """A record as a listing gave it.

    Attributes
    ----------
    record_id : int
        The source's id of the record.
    type : str
        The record's type (``CPT``, ``BH``, ...).
    fields : Mapping[str, object]
        The record's 26 catalog fields as listed (texts, numbers, booleans
        and nulls), its id under ``Id``.
    files : tuple[ListedFile, ...]
        Its files, in the order listed.
    """

    record_id: int
    type: str
    fields: Mapping[str, object]
    files: tuple[ListedFile, ...]


@dataclass(frozen=True)
class KnownRecord:
    """What the store knows of a record.

    Attributes
    ----------
    record_id : int
        The source's id of the record.
    type : str
        The record's type, as last listed.
    fields : Mapping[str, object]
        The record's 26 catalog fields, as last listed.
    status : str
        ``LISTED`` or ``NOT_LISTED``.
    first_missed_run : int or None
        The run whose listing first lacked the record since it was last
        listed; None if no listing has lacked it since.
    created_at : str or None
        Its ``CreatedOn``, in UTC; None if the source gives none.
    first_seen_run, last_seen_run : int or None
        The first and the last run whose listing gave it; None if none did
        (a record known only from an older catalog).
    """

    record_id: int
    type: str
    fields: Mapping[str, object]
    status: str
    first_missed_run: int | None
    created_at: str | None = None
    first_seen_run: int | None = None
    last_seen_run: int | None = None


@dataclass(frozen=True)
class KnownFile:
    """What the store knows of a file of a record, and of our copy of it.

    A known file is known by its record and its file id: a file id that two
    records list is two known files, each with its own copy.

    Attributes
    ----------
    file_id : str
        The file's id, unique within its record.
    record_id : int
        The record that lists it.
    listed_name : str
        Its name, as last listed.
    listed_size : int or None
        Its length in bytes, as last listed.
    last_modified_on : str or None
        When the source says it was last changed, as last listed.
    listed : bool
        Whether the last listing gave it.
    stored_name : str or None
        The name of our copy in its record's folder; None if we hold none.
    status : str
        ``HELD``, ``TO_FETCH``, ``ARCHIVED`` or ``NOT_HELD``.
    bytes : int or None
        The length of our copy.
    sha256 : str or None
        The SHA-256 of our copy, in small hexadecimal digits.
    etag : str or None
        The ETag the file store gave with our copy, or with the blob our copy
        was last checked equal to; None for a copy never checked, or passed
        by as an upload.
    origin : str or None
        Where our copy came from (``crawler 2024``, ``test copy``,
        ``production``, ...).
    held_modified_at : str or None
        The modification time of our copy, in UTC.
    checked_at : str or None
        When our copy's length (and MD5, where the file store gives one) was
        last checked against the file store's, in UTC.
    place : str or None
        Where our copy is, relative to the source's folder.
    original_name : str or None
        The name it was uploaded under, as last listed.
    created_on : str or None
        When the source says it was created, as last listed.
    is_deleted : bool
        Whether the source flagged it deleted when last listed.
    fetched_at : str or None
        When we fetched our copy, in UTC; None for a copy we did not fetch
        ourselves.
    """

    file_id: str
    record_id: int
    listed_name: str
    listed_size: int | None
    last_modified_on: str | None
    listed: bool
    stored_name: str | None
    status: str
    bytes: int | None
    sha256: str | None
    etag: str | None
    origin: str | None
    held_modified_at: str | None
    checked_at: str | None
    place: str | None
    original_name: str | None = None
    created_on: str | None = None
    is_deleted: bool = False
    fetched_at: str | None = None


@dataclass(frozen=True)
class Fetched:
    """A file a run has fetched whole into staging, as the run noted it.

    Attributes
    ----------
    bytes : int
        The length of the copy fetched.
    sha256 : str
        Its SHA-256, 64 small hexadecimal digits.
    etag : str
        The ETag the file store gave with it.
    md5_checked : bool
        Whether its MD5 was checked against one the file store gave (a PDF
        has none).
    at : str
        When it was fetched, in UTC.
    """

    bytes: int
    sha256: str
    etag: str
    md5_checked: bool
    at: str


@dataclass(frozen=True)
class Action:
    """One line of a run's plan.

    Attributes
    ----------
    kind : str
        ``FETCH``, ``RENAME``, ``ARCHIVE`` or ``MARK``.
    record_id : int
        The record it is about.
    file_id : str or None
        The file it is about; None for an action on the record.
    source : str or None
        The path it takes a file from, relative to the source's folder.
    target : str or None
        The path it puts a file at, relative to the source's folder.
    reason : str
        Why it is planned.
    """

    kind: str
    record_id: int
    file_id: str | None
    source: str | None
    target: str | None
    reason: str


@dataclass(frozen=True)
class Run:
    """A run of the sync, as it was begun.

    Attributes
    ----------
    run_id : int
        The run's number, never given to another run.
    kind : str
        What sort of run it is, one of ``RUN_KINDS``.
    name : str
        ``<started, as YYYYMMDDTHHMMSSZ>-<run_id>``: the name of its
        folders.
    phase : str
        The phase it has reached.
    started_at : str
        When it began, in UTC.
    types : tuple[str, ...]
        The types of record whose files it keeps, as configured when it
        began: sorted, each once.
    """

    run_id: int
    kind: str
    name: str
    phase: str
    started_at: str
    types: tuple[str, ...]


def adoption_left(version: str) -> str:
    """Say what a run of kind ``baseline`` not ended is, in the words of a refusal.

    Only the version of the package that began it can finish or abandon it.

    Parameters
    ----------
    version : str
        The version that began it, as its run's row records it
        (``package_version``).

    Returns
    -------
    str
        ``This store holds an unfinished adoption (gex sync baseline) begun
        by geotech_extract <version>; that command has been removed
        (CHANGELOG.md, under Removed, says where to find the last version
        that had it)``.
    """
    return (
        "This store holds an unfinished adoption (gex sync baseline) begun by"
        f" geotech_extract {version}; that command has been removed (CHANGELOG.md,"
        " under Removed, says where to find the last version that had it)"
    )


def entries_by_id(files: Iterable[ListedFile]) -> dict[str, ListedFile]:
    """Give the entry that stands for each file id of a record's list.

    A record may list one id in two entries or more. The id is live if any
    of its entries is not flagged deleted: its first such entry stands for
    it, and gives its name, size, times and flag. An id whose every entry is
    flagged deleted is flagged deleted, and its first entry stands for it.
    Where every entry of an id is live, its first stands, as it always did.

    Parameters
    ----------
    files : Iterable[ListedFile]
        A record's files, in the order listed.

    Returns
    -------
    dict[str, ListedFile]
        Each id's entry, by id, in the order those entries are listed.
    """
    standing: dict[str, tuple[int, ListedFile]] = {}
    for position, entry in enumerate(files):
        found = standing.get(entry.file_id)
        if found is None or (found[1].is_deleted and not entry.is_deleted):
            standing[entry.file_id] = (position, entry)
    ordered = sorted(standing.items(), key=lambda item: item[1][0])
    return {file_id: entry for file_id, (_, entry) in ordered}


def action_key(action: Action) -> tuple[int, int, str, str, str]:
    """Give the key that puts an action in its place in a plan.

    Parameters
    ----------
    action : Action
        The action.

    Returns
    -------
    tuple[int, int, str, str, str]
        Its record; its kind's place in :data:`ACTION_KINDS`; its target, else
        its source, else ``""``; its reason; its file's id, else ``""``.

    Raises
    ------
    KeyError
        If its kind is not one of :data:`ACTION_KINDS`.
    """
    return (
        action.record_id,
        KIND_ORDER[action.kind],
        action.target or action.source or "",
        action.reason,
        action.file_id or "",
    )


def run_name(started_at: str, run_id: int) -> str:
    """Name a run by the time it began and its number.

    Parameters
    ----------
    started_at : str
        When it began, ``YYYY-MM-DDTHH:MM:SSZ``.
    run_id : int
        Its number.

    Returns
    -------
    str
        ``YYYYMMDDTHHMMSSZ-<run_id>``.
    """
    return f"{started_at.replace('-', '').replace(':', '')}-{run_id}"
