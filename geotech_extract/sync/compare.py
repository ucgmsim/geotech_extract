"""The comparison of a run's listing with what the store knows and the mirror holds.

This file decides what a run must do. It compares what NZGD lists now
with what the store knew before and what is in the mirror, and gives the
actions that bring the mirror up to date: files to fetch, to rename and to
take to the archive, and records to mark. Each action has one reason, such
as ``new file`` or ``renamed at the source``. It reads, and changes
nothing.

Where it sits in a run: at the end of phase ``COMPARE``, and again for a run
taken up at ``PLAN``, ``_Running.carry_out`` in ``sync/run.py`` calls
:func:`compare`. The actions it gives are the plan, which ``_Running._plan``
stores and ``sync/plan.py`` checks and writes. ``sync/rows.py``, the plan's
summary and the report use its reasons. It reads the store and the names in
the mirror (``folder.scan``), and asks ``names.stored_names`` for the name each
file is to have.

When you would change it: when NZGD can change a record or a file in a way
that a plan must act on and does not yet. A new reason goes into
:data:`REASONS`, into ``sync/rows.py`` (which must write the rows that make
the next comparison plan nothing more), and into the list "The reasons in a
plan" of ``docs/tasks/recover-a-stopped-sync.md``.

Be careful: the reasons are stored, in the store, in ``plan.tsv`` and in
the archive's ``manifest.tsv``, and the recipe explains each one: never
rename one (section 8 of ``docs/how-the-sync-works.md``). The same listing,
mirror and store must always give the same plan, for
``--allow-large-plan`` makes the plan again and compares. The tests are in
``tests/sync/test_compare.py``.

The details follow. :func:`compare` reads a run's listing, the records and
files the store knows, the misses the run noted, and the names in the mirror,
and gives the actions that would bring the mirror and the store to what the
listing says. It changes nothing: it only reads the store and the mirror's
folders. Each action has one of the reasons below, and no other text is a
reason.

For records:

- a record not known: a MARK, :data:`NEW_RECORD`;
- a known record whose listed fields differ, compared as JSON values (``1``
  and ``1.0``, ``true`` and ``1`` differ; the order of the keys does not
  matter): a MARK, :data:`RECORD_FIELDS_CHANGED`;
- a record known as not listed, or with a first miss, that is listed again:
  a MARK, :data:`RECORD_LISTED_AGAIN`;
- a record known as listed that the listing lacks and that did not answer
  when asked for directly: a MARK, :data:`RECORD_FIRST_MISSED`, if no run
  before had missed it (its ``first_missed_run`` is not set); else a MARK,
  :data:`RECORD_NO_LONGER_LISTED`, and an ARCHIVE of each entry of its
  folder with the same reason;
- a record known as listed that the listing lacks and that answered when
  asked for directly: no action, and its files are kept; the entries of
  its folder that the store does not know are archived,
  :data:`UNKNOWN_TO_STORE`, as for a listed record (``gex sync run`` keeps
  such a record, and its plan's safeguards name it);
- a known record whose listed type is not one of the configured types, and
  whose folder holds entries: an ARCHIVE of each, :data:`RECORD_LEFT_TYPES`
  (whether the record's type changed or the configuration did);
- a record known as not listed that the listing does not list, with held
  files or copies that stand (left by the baseline, or by a plan applied in
  part): an ARCHIVE of each in its folder, with its id,
  :data:`RECORD_NO_LONGER_LISTED`, and no MARK of the record, which is known
  as not listed already.

For the files of a listed record of a configured type, one entry an id
(``model.entries_by_id``: its first entry not flagged deleted, which makes
the id live, else its first, flagged deleted; it gives the name, the time
and the size), each compared with what is known of that id under that
record alone (a file id that two records list is two files, each with its
own copy in its own record's folder):

- an id not known, not flagged deleted: a FETCH, :data:`NEW_FILE`;
- a copy that stands (below), listed and not flagged deleted: an ARCHIVE of
  its place and a FETCH under the name it is to have now, both
  :data:`DIFFERS_FROM_SOURCE`, whatever its listed name, time and size
  (where the name stays, the FETCH's target is the ARCHIVE's source);
- any other known file to fetch, listed and not flagged deleted: a FETCH,
  :data:`STILL_TO_FETCH`;
- a known file archived or not held, listed and not flagged deleted: a
  FETCH, :data:`LISTED_AGAIN`;
- a held file, listed and not flagged deleted, not in the folder: a FETCH,
  :data:`HELD_FILE_MISSING`, under the name it is to have now; else, if its
  ``LastModifiedOn`` (:func:`same_time`) or listed size changed: an ARCHIVE
  of the copy held
  and a FETCH under the name it is to have now, both
  :data:`CHANGED_AT_SOURCE`, whether or not the name stays (where it stays,
  the FETCH's target is the ARCHIVE's source: a plan is applied archives
  first); else, if the name it is to have is not the one it has: a RENAME,
  :data:`RENAMED_AT_SOURCE`;
- a held file, or a copy that stands, whose id is no longer listed: an
  ARCHIVE, :data:`NO_LONGER_LISTED`; one now flagged deleted: an ARCHIVE,
  :data:`FLAGGED_DELETED`.

A copy that stands is the copy of a file to fetch whose ``place`` is set
(``gex sync verify``, or a run that finds a held file is not the file the
source serves, marks it to fetch and leaves its copy where it is): its
``place`` is ``mirror/<record>/<stored name>`` and a regular file is there.
It is as a held file in every rule here (its entry is not unknown to the
store; its name is kept by the rule of names, as a held file's is; a rule
that takes a held file out of the mirror archives it, with its id and that
rule's reason) but for two: listed and not flagged deleted, it is archived
and fetched, :data:`DIFFERS_FROM_SOURCE`; and it is never lost. A file to
fetch with a place where no regular file is, is a file to fetch like any
other: :data:`STILL_TO_FETCH` while listed, nothing once no longer listed
or flagged deleted, and its name is not kept.

A held file that the plan would take out of the mirror (no longer listed,
flagged deleted, of a record no longer listed, known as not listed, or that
left the configured types) but that is not in its folder was lost without a
copy: a MARK with the file's id, :data:`HELD_FILE_LOST`. It is the only MARK
with a file id. A file to fetch is never lost.

Every other entry of the mirror is an ARCHIVE, :data:`UNKNOWN_TO_STORE`:
an entry of a folder of the mirror that is not a regular file at the place
of a file the store knows as held there, or as to fetch with its copy
standing there, and every entry directly in the mirror. A symbolic link is
not followed: it is an entry like a file. An empty folder gives nothing. A
file is in its folder when a regular file is at its place.

Paths are relative to the source's folder: ``mirror/<record>/<name>``. A
FETCH has a target, a RENAME a source and a target, an ARCHIVE a source
(where in the archive it goes is decided when the plan is applied), a MARK
neither. An ARCHIVE of the copy of a file the store knows at that place
(held, or to fetch with its copy standing) has the file's id. The record
of an entry that is no record's (an entry directly in the mirror, or in a
folder not named by a record's id in decimal, such as ``abc`` or ``007``)
is :data:`~geotech_extract.sync.folder.NO_RECORD`. The
actions come ordered by record, kind (``model.ACTION_KINDS``), target or
source, reason and file. The mirror is read by
:func:`~geotech_extract.sync.folder.scan`.

The comparison stops with :class:`~geotech_extract.sync.errors.SyncStop`
when it meets what it was not built for: a record known as listed that the
listing lacks and that the run did not ask for directly; a held file, or a file to fetch whose ``place`` is set, that the
store does not have at ``mirror/<record>/<stored name>``, or two such files
at one place (whether or not a regular file is there); a mirror that is
not a folder, a folder inside a folder of the mirror, or a name in the
mirror that a plan cannot hold (not UTF-8, or with a tab or a line break).
A listed name the rule of names cannot store is stored under the file's id
(``names.stored_names``); one that cannot be named even so raises
:class:`~geotech_extract.sync.errors.UnstorableName`.
"""

import hashlib
import json
import logging
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from geotech_extract.sync import folder, model
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.folder import Entry
from geotech_extract.sync.model import Action, KnownFile, ListedFile, ListedRecord
from geotech_extract.sync.names import stored_names
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

NEW_RECORD = "new record"
"""A record the store does not know."""
RECORD_FIELDS_CHANGED = "record fields changed"
"""A known record whose listed fields differ from those known."""
RECORD_LISTED_AGAIN = "record listed again"
"""A record known as not listed, or missed by a run before, that is listed."""
RECORD_FIRST_MISSED = "record first missed"
"""A record known as listed that the listing lacks for the first time."""
RECORD_NO_LONGER_LISTED = "record no longer listed"
"""A record that the listing lacks a second time; its folder goes."""
RECORD_LEFT_TYPES = "record left the configured types"
"""A known record of a type not configured whose folder holds entries."""
NEW_FILE = "new file"
"""A listed file the store does not know."""
STILL_TO_FETCH = "still to fetch"
"""A known file to fetch, listed, whose copy does not stand (none, or none at its
place)."""
LISTED_AGAIN = "listed again"
"""A known file archived or not held that is listed."""
CHANGED_AT_SOURCE = "changed at the source"
"""A held file whose listed time or size changed."""
DIFFERS_FROM_SOURCE = "differs from the source"
"""A file to fetch whose copy stands: it is not the file the source serves."""
HELD_FILE_MISSING = "held file missing"
"""A held file, still listed, that is not in its folder."""
RENAMED_AT_SOURCE = "renamed at the source"
"""A held file whose stored name is no longer the one it is to have."""
NO_LONGER_LISTED = "no longer listed"
"""A held file, or a copy that stands, whose id its record no longer lists."""
FLAGGED_DELETED = "flagged deleted"
"""A held file, or a copy that stands, that the listing flags deleted."""
HELD_FILE_LOST = "held file lost"
"""A held file that is to leave the mirror but is not in its folder."""
UNKNOWN_TO_STORE = "unknown to the store"
"""An entry of the mirror that the store does not know as held there, nor as the
copy that stands there of a file to fetch."""

REASONS = (
    NEW_RECORD,
    RECORD_FIELDS_CHANGED,
    RECORD_LISTED_AGAIN,
    RECORD_FIRST_MISSED,
    RECORD_NO_LONGER_LISTED,
    RECORD_LEFT_TYPES,
    NEW_FILE,
    STILL_TO_FETCH,
    LISTED_AGAIN,
    CHANGED_AT_SOURCE,
    DIFFERS_FROM_SOURCE,
    HELD_FILE_MISSING,
    RENAMED_AT_SOURCE,
    NO_LONGER_LISTED,
    FLAGGED_DELETED,
    HELD_FILE_LOST,
    UNKNOWN_TO_STORE,
)
"""Every reason an action may have, records' first."""


@dataclass(frozen=True, slots=True)
class _Known:
    """What the comparison needs of a known record.

    Attributes
    ----------
    status : str
        ``LISTED`` or ``NOT_LISTED``.
    first_missed_run : int or None
        The run that first missed it, if any.
    fields : bytes
        The SHA-256 of its fields as canonical JSON (a digest, so that a
        quarter of a million records' fields need not be held).
    """

    status: str
    first_missed_run: int | None
    fields: bytes


_LISTED_TIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]+))?(Z|[+-][0-9]{2}:[0-9]{2})"
)
"""A time as NZGD lists one: a date and a time to the second, a fraction of any
number of digits or none, and ``Z`` or an offset."""


def _instant(text: str | None) -> tuple[datetime, str] | None:
    """Read a listed time as the instant it names, to every digit it gives.

    Parameters
    ----------
    text : str or None
        The time as listed.

    Returns
    -------
    tuple[datetime, str] or None
        The time to the whole second, with its offset, and the digits of
        its fraction without their trailing zeros (``.2``, ``.200`` and
        ``.2000000`` are one fraction; ``.2000001`` is another); None if the
        text is None, or not a time so written (one without an offset, of
        another form, or of a date or time that is none).
    """
    found = None if text is None else _LISTED_TIME.fullmatch(text)
    if found is None:
        return None
    whole, fraction, offset = found.groups()
    try:
        when = datetime.fromisoformat(whole + offset)
    except ValueError:
        return None
    return when, (fraction or "").rstrip("0")


def same_time(listed: str | None, known: str | None) -> bool:
    """Tell whether a file's ``LastModifiedOn`` as listed is the time known of it.

    Two times written with ``Z`` or an offset are the same if they name one
    instant, to every digit either gives:
    ``2024-10-17T11:49:08.2+13:00`` and ``2024-10-16T22:49:08.2000000Z``
    are, whichever of its forms NZGD writes. Any other text (a time without
    an offset among them), and a time missing, is the same only as the same
    text: what it names is not known, so it is not guessed at, and a text
    that changes is a change, as it always was.

    Parameters
    ----------
    listed : str or None
        The time as the run's listing gives it.
    known : str or None
        The time the store has of the file, as an earlier listing gave it.

    Returns
    -------
    bool
        Whether they are the same.
    """
    listed_instant, known_instant = _instant(listed), _instant(known)
    if listed_instant is None or known_instant is None:
        return listed == known
    return listed_instant == known_instant


def fields_digest(fields: Mapping[str, object]) -> bytes:
    """Digest a record's fields as JSON values: the one test of whether they changed.

    The comparison marks a record whose digest changed, and the apply
    (``apply_run``) writes a record whose digest is not the store's: the two
    agree, so that a field that changes only as JSON (``7`` to ``7.0``) is
    written once and planned no more.

    Parameters
    ----------
    fields : Mapping[str, object]
        The fields, as JSON gives them.

    Returns
    -------
    bytes
        The SHA-256 of their canonical JSON: keys sorted, so that their
        order does not matter, and each value as JSON writes it, so that
        ``1`` and ``1.0``, or ``true`` and ``1``, differ.
    """
    text = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).digest()


def _has_copy(known: KnownFile) -> bool:
    """Tell whether the store has a copy of a known file at a place.

    Parameters
    ----------
    known : KnownFile
        The file.

    Returns
    -------
    bool
        True for a held file, and for a file to fetch whose ``place`` is
        set (a copy that stands, if a regular file is there).
    """
    return known.status == model.HELD or (
        known.status == model.TO_FETCH and known.place is not None
    )


def _stands(known: KnownFile, present: Collection[str]) -> bool:
    """Tell whether a known file is a copy that stands.

    Parameters
    ----------
    known : KnownFile
        The file, of a record whose regular files are ``present``; if it
        has a copy at a place, the place is ``mirror/<record>/<stored
        name>`` (the comparison stops at any other).
    present : Collection[str]
        The names of the regular files of its record's folder.

    Returns
    -------
    bool
        True for a file to fetch whose ``place`` is set and a regular file
        there.
    """
    return (
        known.status == model.TO_FETCH
        and known.place is not None
        and known.stored_name in present
    )


def _file_actions(
    record_id: int,
    listed: ListedFile,
    known: KnownFile | None,
    present: Collection[str],
    name: str,
) -> list[Action]:
    """Give the actions of a listed file not flagged deleted, by the rules of the module.

    Parameters
    ----------
    record_id : int
        Its record, listed, of a configured type.
    listed : ListedFile
        The file, the entry that stands for it in its record's list.
    known : KnownFile or None
        What the store knows of its id under the record, if anything.
    present : Collection[str]
        The names of the regular files of the record's folder.
    name : str
        The name it is to have in the folder.

    Returns
    -------
    list[Action]
        A FETCH of a file not known (:data:`NEW_FILE`); an ARCHIVE of a copy
        that stands and a FETCH (:data:`DIFFERS_FROM_SOURCE`); a FETCH of
        another file to fetch (:data:`STILL_TO_FETCH`), of a file archived or
        not held (:data:`LISTED_AGAIN`), of a held file not in the folder
        (:data:`HELD_FILE_MISSING`); an ARCHIVE of a held file whose listed
        time or size changed and a FETCH (:data:`CHANGED_AT_SOURCE`); else,
        for a held file in step, a RENAME if the name it is to have is not
        its own (:data:`RENAMED_AT_SOURCE`), or nothing.
    """
    file_id = listed.file_id
    target = folder.place(record_id, name)
    if known is None:
        return [Action(model.FETCH, record_id, file_id, None, target, NEW_FILE)]
    if _stands(known, present):
        reason = DIFFERS_FROM_SOURCE
    elif known.status == model.TO_FETCH:
        reason = STILL_TO_FETCH
    elif known.status != model.HELD:
        reason = LISTED_AGAIN
    elif known.stored_name not in present:
        reason = HELD_FILE_MISSING
    elif (
        not same_time(listed.last_modified_on, known.last_modified_on)
        or listed.size != known.listed_size
    ):
        reason = CHANGED_AT_SOURCE
    elif name != known.stored_name:
        return [
            Action(
                model.RENAME, record_id, file_id, known.place, target, RENAMED_AT_SOURCE
            )
        ]
    else:
        return []
    fetch = Action(model.FETCH, record_id, file_id, None, target, reason)
    if reason in (DIFFERS_FROM_SOURCE, CHANGED_AT_SOURCE):
        archive = Action(model.ARCHIVE, record_id, file_id, known.place, None, reason)
        return [archive, fetch]
    return [fetch]


class _Comparison:
    """One comparison: what it read, and the actions it has found so far.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run whose listing is compared.
    types : Collection[str]
        The configured types of record.
    mirror : Path
        The mirror's folder.
    """

    def __init__(
        self,
        store: Store,
        run_id: int,
        types: Collection[str],
        mirror: Path,
    ) -> None:
        """Read the mirror's names, the known records and files, and the misses.

        Parameters
        ----------
        store : Store
            The sync's store.
        run_id : int
            The run whose listing is compared.
        types : Collection[str]
            The configured types of record.
        mirror : Path
            The mirror's folder.

        Raises
        ------
        SyncStop
            If the mirror holds what the sync was not built for, or the
            store has a copy of a file (held, or to fetch with a place)
            elsewhere than in its record's folder, or two at one place.
        """
        self._store = store
        self._run_id = run_id
        self._types = types
        self._loose, self._folders = folder.scan(mirror)
        self._known = {
            known.record_id: _Known(
                known.status,
                known.first_missed_run,
                fields_digest(known.fields),
            )
            for known in store.known_records()
        }
        self._files: dict[tuple[int, str], KnownFile] = {}
        self._copies_of: dict[int, list[KnownFile]] = {}
        self._copy_at: dict[tuple[int, str], KnownFile] = {}
        for known in store.known_files():
            self._files[known.record_id, known.file_id] = known
            if _has_copy(known):
                self._add_copy(known)
        self._misses = store.misses(run_id)
        self._listed: set[int] = set()
        self._actions: list[Action] = []

    def _add_copy(self, known: KnownFile) -> None:
        """Note a file the store has a copy of at a place, and where it is.

        Parameters
        ----------
        known : KnownFile
            The file, held or to fetch with a place.

        Raises
        ------
        SyncStop
            If the place is not ``mirror/<record>/<stored name>``, or another
            file's copy is at that place.
        """
        name = known.stored_name
        if name is None or known.place != folder.place(known.record_id, name):
            raise SyncStop(
                f"file {known.file_id} is {known.status}, but the store has its"
                f" copy at {known.place!r} under the name {name!r}, not at"
                f" mirror/{known.record_id}/<its stored name>"
            )
        other = self._copy_at.setdefault((known.record_id, name), known)
        if other is not known:
            if other.status == known.status == model.HELD:
                words = f"are both held at {known.place}"
            else:
                words = (
                    f"({other.status}, {known.status}) both have their copy at"
                    f" {known.place}"
                )
            raise SyncStop(f"files {other.file_id} and {known.file_id} {words}")
        self._copies_of.setdefault(known.record_id, []).append(known)

    def run(self) -> list[Action]:
        """Compare, and give the actions in order.

        Returns
        -------
        list[Action]
            The actions, ordered by record, kind, target or source, reason
            and file.

        Raises
        ------
        SyncStop
            If the comparison meets what it was not built for.
        UnstorableName
            If a listed name cannot be stored.
        """
        for listed in self._store.listed_records(self._run_id):
            self._listed.add(listed.record_id)
            self._compare_listed(listed)
        for record_id, known in self._known.items():
            if record_id in self._listed:
                continue
            if known.status == model.LISTED:
                self._compare_missing(record_id, known)
            else:
                self._compare_not_listed(record_id)
        self._sweep()
        self._actions.sort(key=model.action_key)
        _log.info(
            "compared %d listed records with %d known: %d actions",
            len(self._listed),
            len(self._known),
            len(self._actions),
        )
        return self._actions

    def _add(
        self,
        kind: str,
        record_id: int,
        reason: str,
        *,
        file_id: str | None = None,
        source: str | None = None,
        target: str | None = None,
    ) -> None:
        """Add an action.

        Parameters
        ----------
        kind : str
            Its kind.
        record_id : int
            Its record.
        reason : str
            Its reason, one of :data:`REASONS`.
        file_id : str or None
            Its file, if any.
        source : str or None
            The path it takes a file from, if any.
        target : str or None
            The path it puts a file at, if any.
        """
        self._actions.append(Action(kind, record_id, file_id, source, target, reason))

    def _entries(self, record_id: int) -> list[Entry]:
        """Give the entries of a record's folder.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[Entry]
            The entries of ``mirror/<record>``; none if there is no such
            folder.
        """
        return self._folders.get(str(record_id), [])

    def _present(self, record_id: int) -> set[str]:
        """Give the names of the regular files of a record's folder.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        set[str]
            The names of the regular files of ``mirror/<record>``.
        """
        return {entry.name for entry in self._entries(record_id) if entry.regular}

    def _copy_there(self, record_id: int, entry: Entry) -> KnownFile | None:
        """Find the file whose copy an entry of a record's folder is.

        Parameters
        ----------
        record_id : int
            The record whose folder holds the entry.
        entry : Entry
            The entry.

        Returns
        -------
        KnownFile or None
            The file the store knows as held at the entry's place, or as to
            fetch with its copy standing there, if the entry is a regular
            file; else None.
        """
        if not entry.regular:
            return None
        return self._copy_at.get((record_id, entry.name))

    def _archive_entries(
        self,
        record_id: int,
        reason: str,
        *,
        folder_name: str | None = None,
        unknown_only: bool = False,
    ) -> None:
        """Archive the entries of a folder of the mirror.

        Parameters
        ----------
        record_id : int
            The record the actions are of.
        reason : str
            Why they go.
        folder_name : str or None
            The folder's name; the record's id in decimal if None.
        unknown_only : bool
            Whether to leave the entries that are the copies of files the
            store knows there (held, or to fetch and standing).
        """
        if folder_name is None:
            folder_name = str(record_id)
        for entry in self._folders.get(folder_name, []):
            copy = self._copy_there(record_id, entry)
            if unknown_only and copy is not None:
                continue
            self._add(
                model.ARCHIVE,
                record_id,
                reason,
                file_id=None if copy is None else copy.file_id,
                source=folder.place(folder_name, entry.name),
            )

    def _take_out(
        self, known: KnownFile, present: Collection[str], reason: str
    ) -> None:
        """Plan a file's copy out of the mirror, or mark it lost if it is not there.

        A copy in its folder (held, or one that stands) is archived with the
        file's id. A held file not there is marked lost; a file to fetch
        whose copy is not there gives nothing: it is never lost.

        Parameters
        ----------
        known : KnownFile
            The file, held or to fetch with a place.
        present : Collection[str]
            The names of the regular files of its record's folder.
        reason : str
            Why it goes.
        """
        if known.stored_name in present:
            self._add(
                model.ARCHIVE,
                known.record_id,
                reason,
                file_id=known.file_id,
                source=known.place,
            )
        elif known.status == model.HELD:
            self._mark_lost(known)

    def _mark_lost(self, known: KnownFile) -> None:
        """Mark a held file lost: it is to leave the mirror, and is not in its folder.

        Parameters
        ----------
        known : KnownFile
            The file.
        """
        self._add(model.MARK, known.record_id, HELD_FILE_LOST, file_id=known.file_id)

    def _take_out_lost(self, record_id: int) -> None:
        """Mark the held files of a record that are not in its folder as lost.

        A file to fetch whose copy is not in its folder is never lost.

        Parameters
        ----------
        record_id : int
            The record, whose folder goes.
        """
        present = self._present(record_id)
        for known in self._copies_of.get(record_id, []):
            if known.status == model.HELD and known.stored_name not in present:
                self._mark_lost(known)

    def _compare_listed(self, listed: ListedRecord) -> None:
        """Compare a listed record, and its folder, with what is known.

        Parameters
        ----------
        listed : ListedRecord
            The record, as listed.

        Raises
        ------
        UnstorableName
            If the name of one of its files cannot be stored.
        """
        record_id = listed.record_id
        known = self._known.get(record_id)
        if known is None:
            self._add(model.MARK, record_id, NEW_RECORD)
        else:
            if fields_digest(listed.fields) != known.fields:
                self._add(model.MARK, record_id, RECORD_FIELDS_CHANGED)
            if known.status == model.NOT_LISTED or known.first_missed_run is not None:
                self._add(model.MARK, record_id, RECORD_LISTED_AGAIN)
        if listed.type in self._types:
            self._compare_files(listed)
        elif known is not None:
            self._archive_entries(record_id, RECORD_LEFT_TYPES)
            self._take_out_lost(record_id)
        else:
            self._archive_entries(record_id, UNKNOWN_TO_STORE)

    def _compare_files(self, listed: ListedRecord) -> None:
        """Compare the files of a listed record of a configured type, and its folder.

        Parameters
        ----------
        listed : ListedRecord
            The record, as listed.

        Raises
        ------
        UnstorableName
            If the name of one of its files cannot be stored.
        """
        record_id = listed.record_id
        present = self._present(record_id)
        first = model.entries_by_id(listed.files)
        copies = self._copies_of.get(record_id, [])
        taken = {
            known.file_id: known.stored_name
            for known in copies
            if known.stored_name is not None
            and (known.status == model.HELD or _stands(known, present))
        }
        try:
            names = stored_names(
                [entry for entry in first.values() if not entry.is_deleted],
                taken,
                unstorable_by_id=True,
            )
        except UnstorableName as error:
            raise UnstorableName(f"record {record_id}: {error}") from error
        for file_id, listed_file in first.items():
            known = self._files.get((record_id, file_id))
            if listed_file.is_deleted:
                if known is not None and _has_copy(known):
                    self._take_out(known, present, FLAGGED_DELETED)
                continue
            self._actions += _file_actions(
                record_id, listed_file, known, present, names[file_id]
            )
        for known in copies:
            if known.file_id not in first:
                self._take_out(known, present, NO_LONGER_LISTED)
        self._archive_entries(record_id, UNKNOWN_TO_STORE, unknown_only=True)

    def _compare_missing(self, record_id: int, known: _Known) -> None:
        """Compare a record known as listed that the listing lacks.

        Parameters
        ----------
        record_id : int
            The record.
        known : _Known
            What is known of it.

        Raises
        ------
        SyncStop
            If the run did not ask for it directly.
        """
        answered = self._misses.get(record_id)
        if answered is None:
            raise SyncStop(
                f"record {record_id} is known as listed and the listing lacks it,"
                " but the run did not ask for it directly"
            )
        if answered or known.first_missed_run is None:
            if not answered:
                self._add(model.MARK, record_id, RECORD_FIRST_MISSED)
            self._archive_entries(record_id, UNKNOWN_TO_STORE, unknown_only=True)
            return
        self._add(model.MARK, record_id, RECORD_NO_LONGER_LISTED)
        self._archive_entries(record_id, RECORD_NO_LONGER_LISTED)
        self._take_out_lost(record_id)

    def _compare_not_listed(self, record_id: int) -> None:
        """Take the copies of a record known as not listed out of the mirror.

        The listing does not list the record either. Each held file, and
        each copy that stands, in its folder is archived with its id,
        :data:`RECORD_NO_LONGER_LISTED`; each held file not there is marked
        lost. The folder's other entries are the sweep's.

        Parameters
        ----------
        record_id : int
            The record, known as not listed.
        """
        copies = self._copies_of.get(record_id, [])
        if not copies:
            return
        present = self._present(record_id)
        for known in copies:
            self._take_out(known, present, RECORD_NO_LONGER_LISTED)

    def _sweep(self) -> None:
        """Archive what the mirror holds that no record listed or known as listed has.

        The held files and the copies that stand of a record known as not
        listed are left to :meth:`_compare_not_listed`.
        """
        for folder_name in self._folders:
            record_id = folder.record_of(folder_name)
            known = self._known.get(record_id)
            if record_id in self._listed or (
                known is not None and known.status == model.LISTED
            ):
                continue
            self._archive_entries(
                record_id, UNKNOWN_TO_STORE, folder_name=folder_name, unknown_only=True
            )
        for name in self._loose:
            self._add(
                model.ARCHIVE,
                folder.NO_RECORD,
                UNKNOWN_TO_STORE,
                source=f"mirror/{name}",
            )


def compare(
    store: Store,
    run_id: int,
    types: Collection[str],
    mirror: Path,
) -> list[Action]:
    """Compare a run's listing with what the store knows and the mirror holds.

    It reads the store's tables once each and the mirror's folders once, and
    changes nothing.

    Parameters
    ----------
    store : Store
        The sync's store, with the run's listing and misses.
    run_id : int
        The run.
    types : Collection[str]
        The configured types of record; the files of no other are fetched.
    mirror : Path
        The mirror's folder, ``<root>/<source>/mirror``.

    Returns
    -------
    list[Action]
        The actions the module's docstring describes, ordered by record,
        kind, target or source, reason and file.

    Raises
    ------
    SyncStop
        If the comparison meets what it was not built for (see the module's
        docstring).
    UnstorableName
        If a listed name cannot be stored; its words name the record and
        the file.
    """
    return _Comparison(store, run_id, types, mirror).run()
