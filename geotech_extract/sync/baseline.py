"""The baseline's matching of a held folder of files to a run's listing.

The mirror was built up before the sync by three downloaders under three
habits of naming. :func:`match` decides, once, for every entry of such a
folder (one sub-folder a record) whether it is our copy of a listed file and
under which name it is to stand, a second copy, or something the source no
longer lists; and which listed files are to be fetched. It is pure: it reads
the run's listing from the store once and the folder's names once (and the
size and modification time of each candidate below, by one ``os.lstat``; no
file is opened), and gives actions and the rows of ``record`` and ``file`` as
they will be once the actions are carried out. It changes nothing.

The rules, in the order they are applied:

1. **A listed record of a configured type.** Its file ids are one row an
   id, from its first entry, less those whose first entry is flagged
   deleted: such an id gets no row and no action, and a file that would
   answer only to it is as any other entry. A file id's *candidates* are
   the regular files of the record's folder (not a link, not a folder)
   named, exactly, by the cleaned name
   (:func:`~geotech_extract.sync.names.cleaned`) of any entry of the id in
   the record's list (its first, and any later one: a source may list an id
   twice, under two names), or by the cleaned form of one of the id's other
   names (``other_names``). A later listed name or an other name that
   cleans to nothing storable is ignored (no held file can have it); a
   first listed name that does stops the matching.

   a. A file that is a candidate of two file ids or more is kept for none:
      an ARCHIVE, :data:`ONE_FILE_TWO_IDS`, without a file id.
   b. Of the candidates left to one id, a file of 0 bytes is set aside if
      the listed size is above 0 (a listed size of None is unknown: nothing
      is set aside): an ARCHIVE, :data:`EMPTY_COPY`, with the id.
   c. Of the rest, the newest by modification time (``st_mtime_ns``) is
      kept, whatever the sizes (one size is not one content: a later
      download is kept over an older copy); of two as new, the one named by
      the cleaned name of the id's first entry; then the one with the
      smaller name. The others: an ARCHIVE each, :data:`SECOND_COPY`, with
      the id.
   d. The kept files are named by
      :func:`~geotech_extract.sync.names.stored_names`, given the names they
      have as taken. A kept file is ``HELD`` at
      ``mirror/<record>/<stored name>``, with a RENAME, :data:`ADOPTED`, if
      its name is another. An id with no candidate left is ``TO_FETCH``,
      with a FETCH, :data:`NEVER_HELD`, to the place its stored name gives.
   e. Every other entry of the folder: an ARCHIVE, :data:`NOT_LISTED_FOR_RECORD`.

2. **A listed record of a type not configured** is known as listed, and no
   file of it is known; if its folder holds an entry, the matching stops
   (no downloader fetched such files).
3. **A record of the earlier catalog that the listing lacks** is known as
   not listed, with the earlier catalog's fields and type, if its ``State``
   there is not ``Published`` or the caller found it gone; else the
   matching stops (the caller must ask the source for it first). Every
   entry of its folder: an ARCHIVE, :data:`RECORD_NOT_LISTED`.
4. **Every entry of any other folder**, and every entry directly in the
   folder: an ARCHIVE, :data:`RECORD_IN_NO_CATALOG`, its record the
   folder's number if the name is one
   (:func:`~geotech_extract.sync.folder.record_of`), else
   :data:`~geotech_extract.sync.folder.NO_RECORD`.

A symbolic link is an entry like a file, never followed and never a
candidate. An empty folder gives nothing. A folder inside a folder, or a
name that a plan cannot hold, stops the matching
(:func:`~geotech_extract.sync.folder.scan`), as does a file id that two
listed records give. A listed name that cannot be stored raises
:class:`~geotech_extract.sync.errors.UnstorableName`.

The paths of the actions are written as they will be once the folder is the
mirror: ``mirror/<record>/<name>``, and ``mirror/<name>`` for an entry
directly in the folder. The actions come ordered as
:func:`~geotech_extract.sync.compare.compare` orders its own: by record,
kind (``model.ACTION_KINDS``), target or source, reason and file.

:func:`read_other_names` and :func:`read_earlier_catalog` read the two
optional inputs from their files.
"""

import csv
import gzip
import logging
import os
import stat
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.sync import model
from geotech_extract.sync.compare import RECORD_NO_LONGER_LISTED
from geotech_extract.sync.errors import SyncStop, UnstorableName
from geotech_extract.sync.folder import NO_RECORD, Entry, place, record_of, scan
from geotech_extract.sync.listing import CATALOG_FIELDS
from geotech_extract.sync.model import (
    Action,
    KnownFile,
    KnownRecord,
    ListedFile,
    ListedRecord,
)
from geotech_extract.sync.names import cleaned, stored_names
from geotech_extract.sync.store import Store
from geotech_extract.sync.times import utc_of_listed, utc_text

_log = logging.getLogger(__name__)

SECOND_COPY = "second copy of a file id"
"""A copy of a file id that is not the one kept."""
ONE_FILE_TWO_IDS = "one file for two file ids"
"""A file that answers to two file ids or more, kept for none."""
EMPTY_COPY = "empty copy of a file that is not empty"
"""A copy of 0 bytes of a file whose listed size is above 0."""
NOT_LISTED_FOR_RECORD = "not listed for its record"
"""An entry of a listed record's folder that answers to none of its files."""
RECORD_NOT_LISTED = RECORD_NO_LONGER_LISTED
"""An entry of the folder of a record of the earlier catalog that is not listed.

The same text as the comparison's reason for a record no longer listed.
"""
RECORD_IN_NO_CATALOG = "record in no catalog"
"""An entry of a folder of no listed record and no record of the earlier catalog."""
ADOPTED = "adopted under the listed name"
"""A RENAME of a kept copy to the name it is to have."""
NEVER_HELD = "listed and not held"
"""A FETCH of a listed file of which no copy is kept."""

ARCHIVE_REASONS = (
    SECOND_COPY,
    ONE_FILE_TWO_IDS,
    EMPTY_COPY,
    NOT_LISTED_FOR_RECORD,
    RECORD_NOT_LISTED,
    RECORD_IN_NO_CATALOG,
)
"""The reasons of an ARCHIVE, in the order of the table's lines."""

STAYS = "stays under the listed name"
"""The table's line of the kept files that keep the names they have."""
RENAMED = "renamed to the listed name"
"""The table's line of the RENAMEs onto a name no file archived had."""
RENAMED_IN_PLACE = "renamed in place of an archived copy"
"""The table's line of the RENAMEs onto the name of a file archived."""
TO_FETCH = "to fetch"
"""The table's line of the listed files to fetch."""

PUBLISHED = "Published"
"""The ``State`` of a record the source shows."""

OTHER_NAMES_HEADER = ("record", "file_id", "name")
"""The header of a file of other names, tab-separated."""

_KIND_ORDER = {kind: position for position, kind in enumerate(model.ACTION_KINDS)}


@dataclass(frozen=True)
class Matched:
    """What the matching found.

    Attributes
    ----------
    actions : list[Action]
        The actions that bring the folder to the listing, ordered as the
        comparison orders its own.
    records : list[KnownRecord]
        Every record, as it will be known, by id.
    files : list[KnownFile]
        Every listed file of a listed record of a configured type, not
        flagged deleted, as it will be known (``HELD`` or ``TO_FETCH``), by
        record and in listed order.
    table : list[tuple[str, int]]
        The summary: one line a kind of outcome, with its count; the counts
        add up to the folder's entries and the files to fetch.
    """

    actions: list[Action]
    records: list[KnownRecord]
    files: list[KnownFile]
    table: list[tuple[str, int]]


@dataclass(frozen=True, slots=True)
class _Copy:
    """A candidate: a regular file of a record's folder.

    Attributes
    ----------
    name : str
        Its name.
    size : int
        Its length in bytes.
    modified_ns : int
        Its modification time, in nanoseconds since the epoch.
    """

    name: str
    size: int
    modified_ns: int


def _created_at(fields: Mapping[str, object]) -> str | None:
    """Give a record's ``CreatedOn`` in UTC.

    Parameters
    ----------
    fields : Mapping[str, object]
        The record's fields.

    Returns
    -------
    str or None
        ``YYYY-MM-DDTHH:MM:SSZ``; None if the field is not a time with an
        offset.
    """
    created = fields.get("CreatedOn")
    return utc_of_listed(created) if isinstance(created, str) else None


class _Matching:
    """One matching: what it read, and what it has found so far.

    Parameters
    ----------
    store : Store
        The sync's store, with the run's listing.
    run_id : int
        The run whose listing is matched.
    types : Collection[str]
        The configured types of record.
    folder : Path
        The folder to adopt, one sub-folder a record.
    other_names : Mapping[tuple[int, str], Sequence[str]]
        Other names of a file, by record and file id.
    earlier : Mapping[int, Mapping[str, object]]
        An earlier catalog's rows, by record id.
    gone : Collection[int]
        The records of the earlier catalog that the listing lacks and that
        do not answer.
    """

    def __init__(
        self,
        store: Store,
        run_id: int,
        types: Collection[str],
        folder: Path,
        *,
        other_names: Mapping[tuple[int, str], Sequence[str]],
        earlier: Mapping[int, Mapping[str, object]],
        gone: Collection[int],
    ) -> None:
        """Read the folder's names, and keep what the matching is given.

        Parameters
        ----------
        store : Store
            The sync's store, with the run's listing.
        run_id : int
            The run whose listing is matched.
        types : Collection[str]
            The configured types of record.
        folder : Path
            The folder to adopt, one sub-folder a record.
        other_names : Mapping[tuple[int, str], Sequence[str]]
            Other names of a file, by record and file id.
        earlier : Mapping[int, Mapping[str, object]]
            An earlier catalog's rows, by record id.
        gone : Collection[int]
            The records of the earlier catalog that the listing lacks and
            that do not answer.

        Raises
        ------
        SyncStop
            If the folder holds what the sync was not built for.
        """
        self._store = store
        self._run_id = run_id
        self._types = frozenset(types)
        self._folder = folder
        self._other_names = other_names
        self._earlier = earlier
        self._gone = frozenset(gone)
        self._loose, self._folders = scan(folder)
        self._actions: list[Action] = []
        self._records: list[KnownRecord] = []
        self._files: list[KnownFile] = []
        self._stays = 0

    def run(self) -> Matched:
        """Match, and give what was found.

        Returns
        -------
        Matched
            The actions, rows and table.

        Raises
        ------
        SyncStop
            If the matching meets what it was not built for.
        UnstorableName
            If a listed name cannot be stored.
        """
        owners: dict[str, int] = {}
        listed: set[int] = set()
        for record in self._store.listed_records(self._run_id):
            listed.add(record.record_id)
            for listed_file in record.files:
                owner = owners.setdefault(listed_file.file_id, record.record_id)
                if owner != record.record_id:
                    raise SyncStop(
                        f"file {listed_file.file_id} is listed by records {owner}"
                        f" and {record.record_id}"
                    )
            self._records.append(
                KnownRecord(
                    record_id=record.record_id,
                    type=record.type,
                    fields=record.fields,
                    status=model.LISTED,
                    first_missed_run=None,
                    created_at=_created_at(record.fields),
                )
            )
            if record.type in self._types:
                self._match_listed(record)
            else:
                self._check_untouched(record)
        lacking = sorted(set(self._earlier) - listed)
        for record_id in lacking:
            self._match_earlier(record_id)
        known = listed.union(lacking)
        for folder_name, entries in self._folders.items():
            record_id = record_of(folder_name)
            if record_id != NO_RECORD and record_id in known:
                continue
            for entry in entries:
                self._archive(record_id, folder_name, entry.name, RECORD_IN_NO_CATALOG)
        for name in self._loose:
            self._actions.append(
                Action(
                    model.ARCHIVE,
                    NO_RECORD,
                    None,
                    f"mirror/{name}",
                    None,
                    RECORD_IN_NO_CATALOG,
                )
            )
        self._actions.sort(
            key=lambda action: (
                action.record_id,
                _KIND_ORDER[action.kind],
                action.target or action.source or "",
                action.reason,
                action.file_id or "",
            )
        )
        self._records.sort(key=lambda record: record.record_id)
        table = self._table()
        _log.info(
            "matched %d entries of %s to %d listed records: %s",
            sum(len(entries) for entries in self._folders.values()) + len(self._loose),
            self._folder,
            len(listed),
            "; ".join(f"{line} {count}" for line, count in table),
        )
        return Matched(self._actions, self._records, self._files, table)

    def _archive(
        self,
        record_id: int,
        folder_name: str,
        name: str,
        reason: str,
        file_id: str | None = None,
    ) -> None:
        """Plan an entry of a folder for the archive.

        Parameters
        ----------
        record_id : int
            The record the action is of.
        folder_name : str
            The name of the folder that holds the entry.
        name : str
            The entry's name.
        reason : str
            Why it goes.
        file_id : str or None
            The file id it was the only candidate of, if any.
        """
        self._actions.append(
            Action(
                model.ARCHIVE,
                record_id,
                file_id,
                f"mirror/{folder_name}/{name}",
                None,
                reason,
            )
        )

    def _copy(self, folder_name: str, name: str) -> _Copy:
        """Read a candidate's size and modification time.

        Parameters
        ----------
        folder_name : str
            The name of the record's folder.
        name : str
            The candidate's name.

        Returns
        -------
        _Copy
            The candidate, by one ``os.lstat``.

        Raises
        ------
        SyncStop
            If it is no longer there, or no longer a regular file.
        """
        relative = f"{folder_name}/{name}"
        try:
            status = os.lstat(self._folder / folder_name / name)
        except FileNotFoundError:
            raise SyncStop(
                f"{relative} of {self._folder} went while the folder was read"
            ) from None
        if not stat.S_ISREG(status.st_mode):
            raise SyncStop(f"{relative} of {self._folder} is no longer a regular file")
        return _Copy(name, status.st_size, status.st_mtime_ns)

    def _names_of(
        self, record_id: int, listed: ListedFile, later: Sequence[str]
    ) -> set[str]:
        """Give the names a file id's candidates may have.

        Parameters
        ----------
        record_id : int
            The record that lists the file.
        listed : ListedFile
            The file, as listed (its first entry).
        later : Sequence[str]
            The names the record's later entries of the id list it under.

        Returns
        -------
        set[str]
            Its cleaned listed name, and the cleaned form of each of its
            later listed names and other names that cleans to a storable
            name.

        Raises
        ------
        UnstorableName
            If its first listed name cannot be stored.
        """
        try:
            names = {cleaned(listed.name)}
        except UnstorableName as error:
            raise UnstorableName(
                f"record {record_id}: file {listed.file_id}: {error}"
            ) from error
        for other in (
            *later,
            *self._other_names.get((record_id, listed.file_id), ()),
        ):
            try:
                names.add(cleaned(other))
            except UnstorableName:
                continue
        return names

    def _keep_one(
        self, record_id: int, listed: ListedFile, copies: Sequence[_Copy]
    ) -> _Copy | None:
        """Choose the copy of a file id to keep, and plan the others for the archive.

        Parameters
        ----------
        record_id : int
            The record that lists the file.
        listed : ListedFile
            The file, as listed (its first entry).
        copies : Sequence[_Copy]
            Its candidates left to it alone.

        Returns
        -------
        _Copy or None
            The copy kept; None if none is left.
        """
        folder_name = str(record_id)
        if listed.size is not None and listed.size > 0:
            for copy in copies:
                if copy.size == 0:
                    self._archive(
                        record_id, folder_name, copy.name, EMPTY_COPY, listed.file_id
                    )
            copies = [copy for copy in copies if copy.size != 0]
        if not copies:
            return None
        stored = cleaned(listed.name)
        kept = min(
            copies,
            key=lambda copy: (-copy.modified_ns, copy.name != stored, copy.name),
        )
        for copy in copies:
            if copy is not kept:
                self._archive(
                    record_id, folder_name, copy.name, SECOND_COPY, listed.file_id
                )
        return kept

    def _match_listed(self, record: ListedRecord) -> None:
        """Match the folder of a listed record of a configured type.

        Parameters
        ----------
        record : ListedRecord
            The record, as listed.

        Raises
        ------
        SyncStop
            If a candidate went while the folder was read.
        UnstorableName
            If the name of one of its files cannot be stored.
        """
        record_id = record.record_id
        folder_name = str(record_id)
        entries: list[Entry] = self._folders.get(folder_name, [])
        first: dict[str, ListedFile] = {}
        later: dict[str, list[str]] = {}
        for listed_file in record.files:
            if first.setdefault(listed_file.file_id, listed_file) is not listed_file:
                later.setdefault(listed_file.file_id, []).append(listed_file.name)
        live = [
            listed_file for listed_file in first.values() if not listed_file.is_deleted
        ]
        regular = {entry.name for entry in entries if entry.regular}
        claims: dict[str, list[str]] = {}
        for listed_file in live:
            names_of = self._names_of(
                record_id, listed_file, later.get(listed_file.file_id, ())
            )
            for name in sorted(names_of & regular):
                claims.setdefault(name, []).append(listed_file.file_id)
        candidates: dict[str, list[_Copy]] = {f.file_id: [] for f in live}
        for name, file_ids in claims.items():
            if len(file_ids) > 1:
                self._archive(record_id, folder_name, name, ONE_FILE_TWO_IDS)
            else:
                candidates[file_ids[0]].append(self._copy(folder_name, name))
        kept: dict[str, _Copy] = {}
        for listed_file in live:
            copy = self._keep_one(
                record_id, listed_file, candidates[listed_file.file_id]
            )
            if copy is not None:
                kept[listed_file.file_id] = copy
        try:
            names = stored_names(
                live, {file_id: copy.name for file_id, copy in kept.items()}
            )
        except UnstorableName as error:
            raise UnstorableName(f"record {record_id}: {error}") from error
        for listed_file in live:
            self._settle(record_id, listed_file, names[listed_file.file_id], kept)
        for entry in entries:
            if not entry.regular or entry.name not in claims:
                self._archive(record_id, folder_name, entry.name, NOT_LISTED_FOR_RECORD)

    def _settle(
        self,
        record_id: int,
        listed: ListedFile,
        stored_name: str,
        kept: Mapping[str, _Copy],
    ) -> None:
        """Know a listed file as held or to fetch, and plan its RENAME or FETCH.

        Parameters
        ----------
        record_id : int
            The record that lists the file.
        listed : ListedFile
            The file, as listed (its first entry).
        stored_name : str
            The name it is to have in its record's folder.
        kept : Mapping[str, _Copy]
            The kept copies of the record's files, by file id.
        """
        target = place(record_id, stored_name)
        copy = kept.get(listed.file_id)
        if copy is None:
            self._actions.append(
                Action(model.FETCH, record_id, listed.file_id, None, target, NEVER_HELD)
            )
        elif copy.name == stored_name:
            self._stays += 1
        else:
            self._actions.append(
                Action(
                    model.RENAME,
                    record_id,
                    listed.file_id,
                    place(record_id, copy.name),
                    target,
                    ADOPTED,
                )
            )
        self._files.append(
            KnownFile(
                file_id=listed.file_id,
                record_id=record_id,
                listed_name=listed.name,
                listed_size=listed.size,
                last_modified_on=listed.last_modified_on,
                listed=True,
                stored_name=None if copy is None else stored_name,
                status=model.TO_FETCH if copy is None else model.HELD,
                bytes=None if copy is None else copy.size,
                sha256=None,
                etag=None,
                origin=None,
                held_modified_at=(
                    None
                    if copy is None
                    else utc_text(copy.modified_ns // 1_000_000_000)
                ),
                checked_at=None,
                place=None if copy is None else target,
                original_name=listed.original_name,
                created_on=listed.created_on,
                is_deleted=False,
                fetched_at=None,
            )
        )

    def _check_untouched(self, record: ListedRecord) -> None:
        """Stop at a folder with entries of a listed record of a type not configured.

        Parameters
        ----------
        record : ListedRecord
            The record, as listed.

        Raises
        ------
        SyncStop
            If its folder holds an entry: no downloader fetched such files.
        """
        entries = self._folders.get(str(record.record_id), [])
        if entries:
            raise SyncStop(
                f"record {record.record_id} is of type {record.type}, which is not"
                f" configured, yet the folder holds mirror/{record.record_id}/"
                f"{entries[0].name}: the files of such a record were never fetched"
            )

    def _match_earlier(self, record_id: int) -> None:
        """Know a record of the earlier catalog that the listing lacks, and plan its folder out.

        Parameters
        ----------
        record_id : int
            The record.

        Raises
        ------
        SyncStop
            If it is ``Published`` in the earlier catalog and not found
            gone, or the catalog gives it no type.
        """
        row = self._earlier[record_id]
        if row.get("State") == PUBLISHED and record_id not in self._gone:
            raise SyncStop(
                f"record {record_id} is Published in the earlier catalog and the"
                " listing lacks it, but it was not asked for and found gone: ask"
                " for it first"
            )
        record_type = row.get("Type")
        if not isinstance(record_type, str) or not record_type:
            raise SyncStop(f"record {record_id} of the earlier catalog has no Type")
        self._records.append(
            KnownRecord(
                record_id=record_id,
                type=record_type,
                fields=dict(row),
                status=model.NOT_LISTED,
                first_missed_run=None,
                created_at=_created_at(row),
            )
        )
        folder_name = str(record_id)
        for entry in self._folders.get(folder_name, []):
            self._archive(record_id, folder_name, entry.name, RECORD_NOT_LISTED)

    def _table(self) -> list[tuple[str, int]]:
        """Count the outcomes.

        Returns
        -------
        list[tuple[str, int]]
            :data:`STAYS`, :data:`RENAMED`, :data:`RENAMED_IN_PLACE`, one
            line a reason of :data:`ARCHIVE_REASONS`, and :data:`TO_FETCH`,
            each with its count.
        """
        archived = {
            action.source for action in self._actions if action.kind == model.ARCHIVE
        }
        reasons = Counter(
            action.reason for action in self._actions if action.kind == model.ARCHIVE
        )
        renames = [action for action in self._actions if action.kind == model.RENAME]
        in_place = sum(action.target in archived for action in renames)
        fetches = sum(action.kind == model.FETCH for action in self._actions)
        return [
            (STAYS, self._stays),
            (RENAMED, len(renames) - in_place),
            (RENAMED_IN_PLACE, in_place),
            *((reason, reasons[reason]) for reason in ARCHIVE_REASONS),
            (TO_FETCH, fetches),
        ]


def match(
    store: Store,
    run_id: int,
    types: Collection[str],
    folder: Path,
    *,
    other_names: Mapping[tuple[int, str], Sequence[str]],
    earlier: Mapping[int, Mapping[str, object]],
    gone: Collection[int],
) -> Matched:
    """Match a held folder of files to a run's listing.

    It reads the run's listing once and the folder's names once, with one
    ``os.lstat`` of each candidate, and changes nothing. The rules are the
    module's docstring's.

    Parameters
    ----------
    store : Store
        The sync's store, with the run's listing.
    run_id : int
        The run whose listing is matched.
    types : Collection[str]
        The configured types of record.
    folder : Path
        The folder to adopt, one sub-folder a record. It may be anywhere: the
        actions' paths are written as they will be once it is the mirror.
    other_names : Mapping[tuple[int, str], Sequence[str]]
        Other names a file was held under, by record and file id
        (:func:`read_other_names`).
    earlier : Mapping[int, Mapping[str, object]]
        An earlier catalog's rows, by record id, each with its ``State`` and
        ``Type`` (:func:`read_earlier_catalog`).
    gone : Collection[int]
        The records of the earlier catalog that the listing lacks and that
        do not answer when asked for.

    Returns
    -------
    Matched
        The actions, the rows of ``record`` and ``file`` as they will be,
        and the table.

    Raises
    ------
    SyncStop
        If the folder holds a folder inside a folder or a name a plan
        cannot hold; a listed record of a type not configured has a folder
        with an entry; a record of the earlier catalog is ``Published``
        there, not listed and not found gone, or has no type; a file id is
        listed by two records; or a candidate went while it was read.
    UnstorableName
        If a listed name cannot be stored; its words name the record and
        the file.
    """
    return _Matching(
        store,
        run_id,
        types,
        folder,
        other_names=other_names,
        earlier=earlier,
        gone=gone,
    ).run()


def _whole_number(text: str) -> int | None:
    """Read a whole number written in decimal.

    Parameters
    ----------
    text : str
        The text.

    Returns
    -------
    int or None
        The number, if the text is ASCII digits and nothing else; else None.
    """
    return int(text) if text.isascii() and text.isdigit() else None


def read_other_names(path: Path) -> dict[tuple[int, str], list[str]]:
    """Read the other names files were held under.

    The file is UTF-8 text, tab-separated, its first line the header
    ``record``, ``file_id``, ``name``, then one line a name. A line given
    twice is read once.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    dict[tuple[int, str], list[str]]
        By record and file id, the names in the order first given.

    Raises
    ------
    SyncStop
        If the header is missing or another, or a line has not three fields
        or a record that is not a whole number; the words name the line.
    """
    names: dict[tuple[int, str], list[str]] = {}
    number = 0
    with path.open(encoding="utf-8", newline="") as lines:
        for number, line in enumerate(lines, start=1):
            fields = line.rstrip("\r\n").split("\t")
            if number == 1:
                if tuple(fields) != OTHER_NAMES_HEADER:
                    raise SyncStop(
                        f"{path}, line 1: the header is not"
                        f" {'<tab>'.join(OTHER_NAMES_HEADER)}"
                    )
                continue
            if len(fields) != len(OTHER_NAMES_HEADER):
                raise SyncStop(
                    f"{path}, line {number}: {len(fields)} fields, not"
                    f" {len(OTHER_NAMES_HEADER)}"
                )
            record_text, file_id, name = fields
            record_id = _whole_number(record_text)
            if record_id is None:
                raise SyncStop(
                    f"{path}, line {number}: the record {record_text!r} is not a"
                    " whole number"
                )
            given = names.setdefault((record_id, file_id), [])
            if name not in given:
                given.append(name)
    if number == 0:
        raise SyncStop(f"{path}, line 1: the file is empty, without its header")
    _log.info("read %d other names of %d files from %s", number - 1, len(names), path)
    return names


def read_earlier_catalog(path: Path) -> dict[int, dict[str, object]]:
    """Read an earlier catalog, as ``catalog.write_catalog`` writes one.

    Parameters
    ----------
    path : Path
        The catalog: gzipped CSV, its header the 26 fields of
        ``listing.CATALOG_FIELDS`` in their order, one row a record.

    Returns
    -------
    dict[int, dict[str, object]]
        Each record's row, by id, as read: every field by its name (``State``
        among them), each value as its text, an empty field as None.

    Raises
    ------
    SyncStop
        If the header is not the 26 fields in their order, a row has not 26
        fields, or its ``Id`` is not a whole number above 0 or is another
        row's; the words name the line.
    """
    rows: dict[int, dict[str, object]] = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as text:
        reader = csv.reader(text)
        header = next(reader, None)
        if header != list(CATALOG_FIELDS):
            raise SyncStop(
                f"{path}, line 1: the header is not the 26 fields of the catalog"
                " in their order"
            )
        for row in reader:
            line = reader.line_num
            if len(row) != len(CATALOG_FIELDS):
                raise SyncStop(
                    f"{path}, line {line}: {len(row)} fields, not {len(CATALOG_FIELDS)}"
                )
            record_id = _whole_number(row[0])
            if record_id is None or record_id < 1:
                raise SyncStop(
                    f"{path}, line {line}: the Id {row[0]!r} is not a whole number"
                    " above 0"
                )
            if record_id in rows:
                raise SyncStop(f"{path}, line {line}: record {record_id} again")
            rows[record_id] = {
                field: value if value else None
                for field, value in zip(CATALOG_FIELDS, row, strict=True)
            }
    _log.info("read %d records of the earlier catalog %s", len(rows), path)
    return rows
