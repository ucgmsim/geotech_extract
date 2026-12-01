"""The comparison of a run's listing with what the store knows and the mirror holds.

:func:`compare` reads a run's listing, the records and files the store
knows, the misses the run noted, and the names in the mirror, and gives the
actions that would bring the mirror and the store to what the listing says.
It changes nothing: it only reads the store and the mirror's folders. Each
action has one of the reasons below, and no other text is a reason.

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
- a known record whose listed type is not one of the configured types, and
  whose folder holds entries: an ARCHIVE of each, :data:`RECORD_LEFT_TYPES`
  (whether the record's type changed or the configuration did);
- a record known as not listed that the listing does not list, with held
  files (left by the baseline, or by a plan applied in part): an ARCHIVE of
  each held file in its folder, with its id, :data:`RECORD_NO_LONGER_LISTED`,
  and no MARK of the record, which is known as not listed already.

For the files of a listed record of a configured type, one entry an id (the
first; it also gives the deleted flag):

- an id not known, not flagged deleted: a FETCH, :data:`NEW_FILE`;
- a known file to fetch, listed and not flagged deleted: a FETCH,
  :data:`STILL_TO_FETCH`;
- a known file archived or not held, listed and not flagged deleted: a
  FETCH, :data:`LISTED_AGAIN`;
- a held file, listed and not flagged deleted, not in the folder: a FETCH,
  :data:`HELD_FILE_MISSING`, under the name it is to have now; else, if its
  ``LastModifiedOn`` or listed size changed: a FETCH,
  :data:`CHANGED_AT_SOURCE`, under the name it is to have now, and, if that
  is not the name it has, an ARCHIVE of the copy held, with the same
  reason; else, if the name it is to have is not the one it has: a RENAME,
  :data:`RENAMED_AT_SOURCE`;
- a held file whose id is no longer listed: an ARCHIVE,
  :data:`NO_LONGER_LISTED`; one now flagged deleted: an ARCHIVE,
  :data:`FLAGGED_DELETED`.

A held file that the plan would take out of the mirror (no longer listed,
flagged deleted, of a record no longer listed, known as not listed, or that
left the configured types) but that is not in its folder was lost without a
copy: a MARK with the file's id, :data:`HELD_FILE_LOST`. It is the only MARK
with a file id.

Every other entry of the mirror is an ARCHIVE, :data:`UNKNOWN_TO_STORE`:
an entry of a folder of the mirror that is not a regular file at the place
of a file the store knows as held there, and every entry directly in the
mirror. A symbolic link is not followed: it is an entry like a file. An
empty folder gives nothing. A file is in its folder when a regular file is
at its place.

Paths are relative to the source's folder: ``mirror/<record>/<name>``. A
FETCH has a target, a RENAME a source and a target, an ARCHIVE a source
(where in the archive it goes is decided when the plan is applied), a MARK
neither. An ARCHIVE of a file the store knows as held at that place has the
file's id. The record of an entry that is no record's (an entry directly in
the mirror, or in a folder not named by a record's id in decimal, such as
``abc`` or ``007``) is :data:`NO_RECORD`. The actions come ordered by
record, kind (``model.ACTION_KINDS``), target or source, reason and file.

The comparison stops with :class:`~geotech_extract.sync.client.SyncStop`
when it meets what it was not built for: a record known as listed that the
listing lacks and that still answers when asked for directly, or that the
run did not ask for; a file id that the listing gives to two records, or
that is known under another record than the one listing it; a held file
that the store does not have at ``mirror/<record>/<stored name>``, or two
held files at one place; a mirror that is not a folder, a folder inside a
folder of the mirror, or a name in the mirror that a plan cannot hold (not
UTF-8, or with a tab or a line break). A listed name that cannot be stored
raises :class:`~geotech_extract.sync.names.UnstorableName`.
"""

import hashlib
import json
import logging
import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.sync import model
from geotech_extract.sync.client import SyncStop
from geotech_extract.sync.model import Action, KnownFile, ListedFile, ListedRecord
from geotech_extract.sync.names import UnstorableName, stored_names
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

NO_RECORD = 0
"""The record of an action on an entry of the mirror that is no record's.

Record ids are 1 or more; 0 stands for an entry directly in the mirror, or
in a folder whose name is not a record's id in decimal.
"""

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
"""A known file marked to fetch."""
LISTED_AGAIN = "listed again"
"""A known file archived or not held that is listed."""
CHANGED_AT_SOURCE = "changed at the source"
"""A held file whose listed time or size changed."""
HELD_FILE_MISSING = "held file missing"
"""A held file, still listed, that is not in its folder."""
RENAMED_AT_SOURCE = "renamed at the source"
"""A held file whose stored name is no longer the one it is to have."""
NO_LONGER_LISTED = "no longer listed"
"""A held file whose id its record no longer lists."""
FLAGGED_DELETED = "flagged deleted"
"""A held file that the listing flags deleted."""
HELD_FILE_LOST = "held file lost"
"""A held file that is to leave the mirror but is not in its folder."""
UNKNOWN_TO_STORE = "unknown to the store"
"""An entry of the mirror that the store does not know as held there."""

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
    HELD_FILE_MISSING,
    RENAMED_AT_SOURCE,
    NO_LONGER_LISTED,
    FLAGGED_DELETED,
    HELD_FILE_LOST,
    UNKNOWN_TO_STORE,
)
"""Every reason an action may have, records' first."""

_KIND_ORDER = {kind: position for position, kind in enumerate(model.ACTION_KINDS)}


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


@dataclass(frozen=True, slots=True)
class _Entry:
    """An entry of a folder of the mirror.

    Attributes
    ----------
    name : str
        Its name.
    regular : bool
        Whether it is a regular file (a symbolic link is not followed).
    """

    name: str
    regular: bool


def _fields_digest(fields: Mapping[str, object]) -> bytes:
    """Digest a record's fields as JSON values.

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


def _record_of(name: str) -> int:
    """Tell the record a folder of the mirror is named by.

    Parameters
    ----------
    name : str
        The folder's name.

    Returns
    -------
    int
        The record's id, if the name is an id of 1 or more in decimal
        (ASCII digits, no leading zero); else :data:`NO_RECORD`.
    """
    if name.isascii() and name.isdigit() and not name.startswith("0"):
        return int(name)
    return NO_RECORD


def _check_name(relative: str) -> None:
    """Stop at a name of the mirror that a plan cannot hold.

    Parameters
    ----------
    relative : str
        The entry's path, relative to the source's folder.

    Raises
    ------
    SyncStop
        If the path is not UTF-8 (a name of undecodable bytes), or holds a
        tab or a line break.
    """
    try:
        relative.encode("utf-8")
    except UnicodeEncodeError:
        raise SyncStop(
            f"the mirror holds {relative!r}, whose name is not UTF-8: a plan cannot"
            " hold it"
        ) from None
    if "\t" in relative or relative.splitlines() != [relative]:
        raise SyncStop(
            f"the mirror holds {relative!r}, whose name has a tab or a line break:"
            " a plan cannot hold it"
        )


def _scan(mirror: Path) -> tuple[list[str], dict[str, list[_Entry]]]:
    """Read the names in the mirror, once.

    Parameters
    ----------
    mirror : Path
        The mirror's folder.

    Returns
    -------
    tuple[list[str], dict[str, list[_Entry]]]
        The names of the entries directly in the mirror that are not
        folders, and, for each folder, by name, its entries.

    Raises
    ------
    SyncStop
        If the mirror is not a folder, a folder of it holds a folder, or a
        name cannot be held by a plan.
    """
    if not mirror.is_dir():
        raise SyncStop(f"the mirror {mirror} is not a folder")
    loose: list[str] = []
    folders: dict[str, list[_Entry]] = {}
    with os.scandir(mirror) as entries:
        for entry in entries:
            _check_name(f"mirror/{entry.name}")
            if not entry.is_dir(follow_symlinks=False):
                loose.append(entry.name)
                continue
            inside: list[_Entry] = []
            with os.scandir(entry.path) as inner_entries:
                for inner in inner_entries:
                    relative = f"mirror/{entry.name}/{inner.name}"
                    _check_name(relative)
                    if inner.is_dir(follow_symlinks=False):
                        raise SyncStop(
                            f"the mirror holds a folder inside a folder, {relative}:"
                            " the sync was not built for that"
                        )
                    inside.append(
                        _Entry(inner.name, inner.is_file(follow_symlinks=False))
                    )
            folders[entry.name] = inside
    return loose, folders


def missing_records(store: Store, run_id: int) -> list[int]:
    """Find the records known as listed that a run's listing lacks.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.

    Returns
    -------
    list[int]
        Their ids, ascending.
    """
    listed = {record.record_id for record in store.listed_records(run_id)}
    return [
        known.record_id
        for known in store.known_records()
        if known.status == model.LISTED and known.record_id not in listed
    ]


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
        self, store: Store, run_id: int, types: Collection[str], mirror: Path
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
            store has a held file elsewhere than in its record's folder, or
            two at one place.
        """
        self._store = store
        self._run_id = run_id
        self._types = types
        self._loose, self._folders = _scan(mirror)
        self._known = {
            known.record_id: _Known(
                known.status,
                known.first_missed_run,
                _fields_digest(known.fields),
            )
            for known in store.known_records()
        }
        self._files: dict[str, KnownFile] = {}
        self._held_of: dict[int, list[KnownFile]] = {}
        self._held_at: dict[tuple[int, str], KnownFile] = {}
        for known in store.known_files():
            self._files[known.file_id] = known
            if known.status == model.HELD:
                self._add_held(known)
        self._misses = store.misses(run_id)
        self._owners: dict[str, int] = {}
        self._listed: set[int] = set()
        self._actions: list[Action] = []

    def _add_held(self, known: KnownFile) -> None:
        """Note a held file, and where it is.

        Parameters
        ----------
        known : KnownFile
            The file, held.

        Raises
        ------
        SyncStop
            If it is not at ``mirror/<record>/<stored name>``, or another
            held file is at that place.
        """
        name = known.stored_name
        if name is None or known.place != f"mirror/{known.record_id}/{name}":
            raise SyncStop(
                f"file {known.file_id} is held, but the store has it at"
                f" {known.place!r} under the name {name!r}, not at"
                f" mirror/{known.record_id}/<its stored name>"
            )
        other = self._held_at.setdefault((known.record_id, name), known)
        if other is not known:
            raise SyncStop(
                f"files {other.file_id} and {known.file_id} are both held at"
                f" {known.place}"
            )
        self._held_of.setdefault(known.record_id, []).append(known)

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
        self._actions.sort(
            key=lambda action: (
                action.record_id,
                _KIND_ORDER[action.kind],
                action.target or action.source or "",
                action.reason,
                action.file_id or "",
            )
        )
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

    def _entries(self, record_id: int) -> list[_Entry]:
        """Give the entries of a record's folder.

        Parameters
        ----------
        record_id : int
            The record.

        Returns
        -------
        list[_Entry]
            The entries of ``mirror/<record>``; none if there is no such
            folder.
        """
        return self._folders.get(str(record_id), [])

    def _held_there(self, record_id: int, entry: _Entry) -> KnownFile | None:
        """Find the held file an entry of a record's folder is.

        Parameters
        ----------
        record_id : int
            The record whose folder holds the entry.
        entry : _Entry
            The entry.

        Returns
        -------
        KnownFile or None
            The file the store knows as held at the entry's place, if the
            entry is a regular file; else None.
        """
        if not entry.regular:
            return None
        return self._held_at.get((record_id, entry.name))

    def _archive_entries(
        self,
        record_id: int,
        folder: str,
        entries: Sequence[_Entry],
        reason: str,
        *,
        unknown_only: bool = False,
    ) -> None:
        """Archive the entries of a folder of the mirror.

        Parameters
        ----------
        record_id : int
            The record the actions are of.
        folder : str
            The folder's name.
        entries : Sequence[_Entry]
            Its entries.
        reason : str
            Why they go.
        unknown_only : bool
            Whether to leave the entries the store knows as held there.
        """
        for entry in entries:
            held = self._held_there(record_id, entry)
            if unknown_only and held is not None:
                continue
            self._add(
                model.ARCHIVE,
                record_id,
                reason,
                file_id=None if held is None else held.file_id,
                source=f"mirror/{folder}/{entry.name}",
            )

    def _take_out(
        self, known: KnownFile, present: Collection[str], reason: str
    ) -> None:
        """Plan a held file out of the mirror, or mark it lost if it is not there.

        Parameters
        ----------
        known : KnownFile
            The held file.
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
        else:
            self._add(
                model.MARK, known.record_id, HELD_FILE_LOST, file_id=known.file_id
            )

    def _take_out_lost(self, record_id: int, present: Collection[str]) -> None:
        """Mark the held files of a record that are not in its folder as lost.

        Parameters
        ----------
        record_id : int
            The record, whose folder goes.
        present : Collection[str]
            The names of the regular files of its folder.
        """
        for known in self._held_of.get(record_id, []):
            if known.stored_name not in present:
                self._add(model.MARK, record_id, HELD_FILE_LOST, file_id=known.file_id)

    def _own(self, file_id: str, record_id: int) -> None:
        """Note that a listed record gives a file id, and check it gives it alone.

        Parameters
        ----------
        file_id : str
            The listed file's id.
        record_id : int
            The record that lists it.

        Raises
        ------
        SyncStop
            If another listed record gives the id, or the store knows it
            under another record.
        """
        owner = self._owners.setdefault(file_id, record_id)
        if owner != record_id:
            raise SyncStop(
                f"file {file_id} is listed by records {owner} and {record_id}"
            )
        known = self._files.get(file_id)
        if known is not None and known.record_id != record_id:
            raise SyncStop(
                f"file {file_id} is listed by record {record_id} but known under"
                f" record {known.record_id}"
            )

    def _compare_listed(self, listed: ListedRecord) -> None:
        """Compare a listed record, and its folder, with what is known.

        Parameters
        ----------
        listed : ListedRecord
            The record, as listed.

        Raises
        ------
        SyncStop
            If one of its file ids is given by another listed record or
            known under another record.
        UnstorableName
            If the name of one of its files cannot be stored.
        """
        record_id = listed.record_id
        known = self._known.get(record_id)
        if known is None:
            self._add(model.MARK, record_id, NEW_RECORD)
        else:
            if _fields_digest(listed.fields) != known.fields:
                self._add(model.MARK, record_id, RECORD_FIELDS_CHANGED)
            if known.status == model.NOT_LISTED or known.first_missed_run is not None:
                self._add(model.MARK, record_id, RECORD_LISTED_AGAIN)
        for listed_file in listed.files:
            self._own(listed_file.file_id, record_id)
        entries = self._entries(record_id)
        if listed.type in self._types:
            self._compare_files(listed, entries)
        elif known is not None:
            self._archive_entries(record_id, str(record_id), entries, RECORD_LEFT_TYPES)
            self._take_out_lost(record_id, {e.name for e in entries if e.regular})
        else:
            self._archive_entries(record_id, str(record_id), entries, UNKNOWN_TO_STORE)

    def _compare_files(self, listed: ListedRecord, entries: Sequence[_Entry]) -> None:
        """Compare the files of a listed record of a configured type.

        Parameters
        ----------
        listed : ListedRecord
            The record, as listed.
        entries : Sequence[_Entry]
            The entries of its folder.

        Raises
        ------
        UnstorableName
            If the name of one of its files cannot be stored.
        """
        record_id = listed.record_id
        present = {entry.name for entry in entries if entry.regular}
        first: dict[str, ListedFile] = {}
        for listed_file in listed.files:
            first.setdefault(listed_file.file_id, listed_file)
        held = self._held_of.get(record_id, [])
        taken = {
            known.file_id: known.stored_name
            for known in held
            if known.stored_name is not None
        }
        try:
            names = stored_names(
                [entry for entry in first.values() if not entry.is_deleted], taken
            )
        except UnstorableName as error:
            raise UnstorableName(f"record {record_id}: {error}") from error
        for file_id, listed_file in first.items():
            known = self._files.get(file_id)
            if listed_file.is_deleted:
                if known is not None and known.status == model.HELD:
                    self._take_out(known, present, FLAGGED_DELETED)
                continue
            name = names[file_id]
            target = f"mirror/{record_id}/{name}"
            if known is None:
                reason = NEW_FILE
            elif known.status == model.TO_FETCH:
                reason = STILL_TO_FETCH
            elif known.status != model.HELD:
                reason = LISTED_AGAIN
            elif known.stored_name not in present:
                reason = HELD_FILE_MISSING
            elif (
                listed_file.last_modified_on != known.last_modified_on
                or listed_file.size != known.listed_size
            ):
                reason = CHANGED_AT_SOURCE
                if name != known.stored_name:
                    self._add(
                        model.ARCHIVE,
                        record_id,
                        CHANGED_AT_SOURCE,
                        file_id=file_id,
                        source=known.place,
                    )
            else:
                if name != known.stored_name:
                    self._add(
                        model.RENAME,
                        record_id,
                        RENAMED_AT_SOURCE,
                        file_id=file_id,
                        source=known.place,
                        target=target,
                    )
                continue
            self._add(model.FETCH, record_id, reason, file_id=file_id, target=target)
        for known in held:
            if known.file_id not in first:
                self._take_out(known, present, NO_LONGER_LISTED)
        self._archive_entries(
            record_id, str(record_id), entries, UNKNOWN_TO_STORE, unknown_only=True
        )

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
            If the run did not ask for it directly, or it answered when
            asked.
        """
        answered = self._misses.get(record_id)
        if answered is None:
            raise SyncStop(
                f"record {record_id} is known as listed and the listing lacks it,"
                " but the run did not ask for it directly"
            )
        if answered:
            raise SyncStop(
                f"record {record_id} is known as listed and the listing lacks it,"
                " yet it answers when asked for directly: the listing cannot be"
                " trusted"
            )
        entries = self._entries(record_id)
        if known.first_missed_run is None:
            self._add(model.MARK, record_id, RECORD_FIRST_MISSED)
            self._archive_entries(
                record_id, str(record_id), entries, UNKNOWN_TO_STORE, unknown_only=True
            )
            return
        self._add(model.MARK, record_id, RECORD_NO_LONGER_LISTED)
        self._archive_entries(
            record_id, str(record_id), entries, RECORD_NO_LONGER_LISTED
        )
        self._take_out_lost(record_id, {e.name for e in entries if e.regular})

    def _compare_not_listed(self, record_id: int) -> None:
        """Take the held files of a record known as not listed out of the mirror.

        The listing does not list the record either. Each held file in its
        folder is archived, :data:`RECORD_NO_LONGER_LISTED`; each one not
        there is marked lost. The folder's other entries are the sweep's.

        Parameters
        ----------
        record_id : int
            The record, known as not listed.
        """
        held = self._held_of.get(record_id, [])
        if not held:
            return
        present = {entry.name for entry in self._entries(record_id) if entry.regular}
        for known in held:
            self._take_out(known, present, RECORD_NO_LONGER_LISTED)

    def _sweep(self) -> None:
        """Archive what the mirror holds that no record listed or known as listed has.

        The held files of a record known as not listed are left to
        :meth:`_compare_not_listed`.
        """
        for folder, entries in self._folders.items():
            record_id = _record_of(folder)
            known = self._known.get(record_id)
            if record_id in self._listed or (
                known is not None and known.status == model.LISTED
            ):
                continue
            self._archive_entries(
                record_id, folder, entries, UNKNOWN_TO_STORE, unknown_only=True
            )
        for name in self._loose:
            self._add(
                model.ARCHIVE, NO_RECORD, UNKNOWN_TO_STORE, source=f"mirror/{name}"
            )


def compare(
    store: Store, run_id: int, types: Collection[str], mirror: Path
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
