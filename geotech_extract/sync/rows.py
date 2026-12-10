"""A record's rows as a run leaves them, its actions carried out or held back.

When the apply has moved a record's files, the store must learn what is now
true of the record and of each of its files: which files are held, under
what name, and which are still to fetch. :func:`after` works this out from
the listing, the rows the store has, and the plan's actions that were
carried out. It only computes: it reads no store, folder or clock.

Where it sits in a run: at the end of phase ``FETCH`` and in phase ``APPLY``,
``sync/apply_run.py`` calls :func:`after` for each record: first in the look
(to put the rows to the store's checks before anything moves), then, in
``APPLY``, when it writes the record's rows with ``Store.settle``. This file
uses the reasons of ``sync/compare.py``, ``apply.archive_place`` and
``times.utc_of_listed``.

When you would change it: together with ``sync/compare.py``. A new rule of
the comparison needs the rows that make the next comparison plan nothing
for what was carried out.

Be careful: it is the mirror image of the comparison, as told below.
``test_the_next_comparison_plans_again_exactly_what_was_not_carried_out``
and ``test_the_module_reads_no_store_folder_or_clock`` in
``tests/sync/test_rows.py`` pin this.

The details follow. :func:`after` works out what the store is to know of a
record and of each of its files once the run's actions for the record are
carried out, some of them perhaps held back (a fetch whose file was not had,
and what waits on it): from the record as the run's listing gave it, the rows
the store has of it, its actions of the plan, each with whether it is carried
out, and the files the run fetched. It is the mirror image of
:func:`~geotech_extract.sync.compare.compare`: once its rows are in the store
and the folder is as the actions carried out leave it, the next comparison of
the same listing plans nothing for what was carried out and plans again what
was not (a file not fetched as still to fetch), but in three cases: after an
ARCHIVE found made without its FETCH, the file is to fetch without a copy, and
the next plan may move its fetch's target and rename other held files; a record
first missed, compared again on the same listing, is missed a second time and
goes; and a held file that phase FETCH marked to fetch after the plan was made
keeps its copy's row, and the next plan archives the copy under its id and
fetches the file. It is pure: it reads no store, folder or clock, and logs
nothing; the caller writes its rows (``Store.settle``) in the transaction that
marks the actions done. Given its own result it gives it again, so that a
record settled twice is settled alike.

An action is a file's if it carries the file's id; a ``MARK`` is always
carried out. The rows are whole: every column that no rule below decides is
carried as the row has it (the hash, the ETag, the times, the origin of a
copy that stays). *No copy* is ``stored_name``, ``place``, ``bytes``,
``sha256``, ``etag``, ``fetched_at``, ``origin``, ``held_modified_at`` and
``checked_at`` all None. A file's *listed columns* are ``listed_name``,
``original_name``, ``listed_size``, ``created_on``, ``last_modified_on`` and
``is_deleted``, from the entry that stands for its id in its record's list
(``model.entries_by_id``: its first entry not flagged deleted, else its
first), and ``listed`` True.

**The record.** Listed: ``LISTED``, its type and fields as listed,
``created_at`` its ``CreatedOn`` in UTC
(:func:`~geotech_extract.times.utc_of_listed`; None if it is not a time
with an offset), ``first_missed_run`` None. Not listed: with a MARK
:data:`~geotech_extract.sync.compare.RECORD_NO_LONGER_LISTED`, as it was but
``NOT_LISTED``; with a MARK
:data:`~geotech_extract.sync.compare.RECORD_FIRST_MISSED`, as it was but
``first_missed_run`` the run; else (it answered when asked for directly; it
is known as not listed; its MARK was settled before) as it was. Its
``first_seen_run`` and ``last_seen_run`` are carried as its row has them
(None for a record not known): ``Store.seen_by`` sets them afterwards, for
every record of the run's listing.

**The files of a record listed and of one of the run's types**: one row an
id that is listed or has a row.

- Listed, not flagged deleted (by the entry that stands for it): its listed
  columns, and its copy by the first rule that holds:

  1. a FETCH carried out: ``HELD`` at its target (``stored_name`` the
     target's last part), ``bytes``, ``sha256`` and ``etag`` those of the
     file fetched, ``fetched_at``, ``held_modified_at`` and ``checked_at``
     when it was fetched, ``origin`` :data:`PRODUCTION`;
  2. a RENAME carried out: ``stored_name`` and ``place`` the target's;
  3. an ARCHIVE carried out: ``TO_FETCH``, no copy;
  4. no row, or a row ``ARCHIVED`` or ``NOT_HELD``: ``TO_FETCH``, no copy;
  5. a row ``TO_FETCH`` with a ``place``, a FETCH of its id among the
     record's actions and no ARCHIVE of its id: ``TO_FETCH``, no copy (the
     comparison found no copy standing there: the place is stale, and left
     in the row it would stop every later comparison at two copies at one
     place once another file takes that name). A row ``TO_FETCH`` with a
     ``place`` and no action of its id was marked after the plan was made,
     by phase FETCH's check of a held file: its copy stands, and it is as
     it was (rule 7);
  6. a row whose ``place`` is the target of another file's RENAME or FETCH
     carried out: ``TO_FETCH``, no copy (its copy was not there, or the
     move could not have been made: a held file missing whose fetch is held
     back, its name now another file's; left in the row, it would stop
     every later comparison at two copies at one place);
  7. else as it was: a held file with nothing to do, or whose fetch is held
     back; a copy that stands whose ARCHIVE is held back (it is still in
     the mirror); a file marked to fetch after the plan (its copy stands).

  A row that stays ``HELD`` (rule 7) with a FETCH not carried out keeps its
  ``listed_size`` and ``last_modified_on``, so that the next comparison
  finds the change again (a row whose copy went to the archive is to fetch:
  its listed columns are those listed).
- Flagged deleted (its listed columns), or no longer listed (``listed``
  False, the other listed columns as the row has them): by the first of the
  *rules of a file that leaves*:

  1. an ARCHIVE carried out: ``ARCHIVED``, ``place`` its place in the
     archive (:func:`~geotech_extract.sync.apply.archive_place`),
     ``stored_name`` None, the copy's other columns kept;
  2. a MARK :data:`~geotech_extract.sync.compare.HELD_FILE_LOST`:
     ``NOT_HELD``, no copy;
  3. a row ``TO_FETCH`` and no ARCHIVE of its id among the record's
     actions: ``NOT_HELD``, no copy (with an ARCHIVE held back, its copy
     still stands: as it was);
  4. no row: none is made;
  5. else as it was.

**The files of a record no longer listed** (a MARK
:data:`~geotech_extract.sync.compare.RECORD_NO_LONGER_LISTED`), **known as
not listed, or listed of a type not one of the run's**: each row ``listed``
False and by the rules of a file that leaves. Of any other record not
listed (first missed, answered): as they were.

The files come ordered by id, as ``Store.known_files`` gives a record's.
"""

import dataclasses
from collections.abc import Mapping, Sequence

from geotech_extract.sync import compare, folder, model
from geotech_extract.sync.apply import archive_place
from geotech_extract.sync.model import (
    Action,
    Fetched,
    KnownFile,
    KnownRecord,
    ListedFile,
    ListedRecord,
    Run,
)
from geotech_extract.times import utc_of_listed

PRODUCTION = "production"
"""The ``origin`` of a copy a run fetched."""

_NO_COPY: Mapping[str, None] = {
    "stored_name": None,
    "place": None,
    "bytes": None,
    "sha256": None,
    "etag": None,
    "fetched_at": None,
    "origin": None,
    "held_modified_at": None,
    "checked_at": None,
}
"""The columns of a row of a file of which we hold no copy."""

_Actions = Mapping[str, tuple[Action, bool]]
"""A file's actions, by kind, each with whether it is carried out."""


def _record_id(listed: ListedRecord | None, known: KnownRecord | None) -> int:
    """Give the record's id, from its listing or its row.

    Parameters
    ----------
    listed : ListedRecord or None
        The record as listed.
    known : KnownRecord or None
        Its row.

    Returns
    -------
    int
        Its id.

    Raises
    ------
    ValueError
        If neither is given, or the two are of two records.
    """
    if listed is None and known is None:
        raise ValueError("a record neither listed nor known has no rows")
    if listed is not None and known is not None and listed.record_id != known.record_id:
        raise ValueError(
            f"record {listed.record_id} is listed, but the row given is of record"
            f" {known.record_id}"
        )
    return listed.record_id if listed is not None else _given(known).record_id


def _given[T](value: T | None) -> T:
    """Give a value that the caller's checks say is there.

    Parameters
    ----------
    value : T or None
        The value.

    Returns
    -------
    T
        It.

    Raises
    ------
    ValueError
        If it is None after all.
    """
    if value is None:
        raise ValueError("a value the record's actions need is missing")
    return value


def _rows_of(record_id: int, files: Sequence[KnownFile]) -> dict[str, KnownFile]:
    """Index a record's rows of files by file id.

    Parameters
    ----------
    record_id : int
        The record.
    files : Sequence[KnownFile]
        Its rows.

    Returns
    -------
    dict[str, KnownFile]
        Each row, by file id.

    Raises
    ------
    ValueError
        If a row is of another record, or two are of one file.
    """
    rows: dict[str, KnownFile] = {}
    for row in files:
        if row.record_id != record_id:
            raise ValueError(
                f"the rows of record {record_id} hold file {row.file_id} of record"
                f" {row.record_id}"
            )
        if row.file_id in rows:
            raise ValueError(f"record {record_id} has two rows of file {row.file_id}")
        rows[row.file_id] = row
    return rows


def _actions_of(
    record_id: int, actions: Sequence[tuple[Action, bool]]
) -> tuple[dict[str, dict[str, tuple[Action, bool]]], set[str]]:
    """Sort a record's actions by file and kind, and give the reasons of its MARKs.

    Parameters
    ----------
    record_id : int
        The record.
    actions : Sequence[tuple[Action, bool]]
        Its actions, each with whether it is carried out.

    Returns
    -------
    tuple[dict[str, dict[str, tuple[Action, bool]]], set[str]]
        Each file's actions, by file id and then by kind; and the reasons of
        the MARKs of the record itself (without a file id).

    Raises
    ------
    ValueError
        If an action is of another record, a MARK is not carried out, or a
        file has two actions of one kind.
    """
    of_file: dict[str, dict[str, tuple[Action, bool]]] = {}
    marks: set[str] = set()
    for action, done in actions:
        if action.record_id != record_id:
            raise ValueError(
                f"the actions of record {record_id} hold a {action.kind} of record"
                f" {action.record_id}"
            )
        if action.kind == model.MARK and not done:
            raise ValueError(
                f"a MARK of record {record_id} ({action.reason}) is said not to be"
                " carried out, but a MARK always is"
            )
        if action.file_id is None:
            if action.kind == model.MARK:
                marks.add(action.reason)
            continue
        kinds = of_file.setdefault(action.file_id, {})
        if action.kind in kinds:
            raise ValueError(
                f"file {action.file_id} of record {record_id} has two actions of"
                f" kind {action.kind}"
            )
        kinds[action.kind] = (action, done)
    return of_file, marks


def _carried_out(actions: _Actions, kind: str) -> Action | None:
    """Give a file's action of a kind, if it is carried out.

    Parameters
    ----------
    actions : _Actions
        The file's actions, by kind.
    kind : str
        The kind.

    Returns
    -------
    Action or None
        The action, if the file has one of that kind and it is carried out.
    """
    action, done = actions.get(kind, (None, False))
    return action if done else None


def _record_row(
    run: Run,
    listed: ListedRecord | None,
    known: KnownRecord | None,
    marks: set[str],
) -> KnownRecord:
    """Give the record's row as the run leaves it.

    Parameters
    ----------
    run : Run
        The run.
    listed : ListedRecord or None
        The record as the run's listing gave it, if it did.
    known : KnownRecord or None
        Its row, if it has one.
    marks : set[str]
        The reasons of its MARKs.

    Returns
    -------
    KnownRecord
        Its row.
    """
    if listed is None:
        row = _given(known)
        if compare.RECORD_NO_LONGER_LISTED in marks:
            return dataclasses.replace(row, status=model.NOT_LISTED)
        if compare.RECORD_FIRST_MISSED in marks:
            return dataclasses.replace(row, first_missed_run=run.run_id)
        return row
    created = listed.fields.get("CreatedOn")
    return KnownRecord(
        record_id=listed.record_id,
        type=listed.type,
        fields=listed.fields,
        status=model.LISTED,
        first_missed_run=None,
        created_at=utc_of_listed(created) if isinstance(created, str) else None,
        first_seen_run=None if known is None else known.first_seen_run,
        last_seen_run=None if known is None else known.last_seen_run,
    )


def _as_listed(row: KnownFile, entry: ListedFile) -> KnownFile:
    """Give a row the listed columns of an entry.

    Parameters
    ----------
    row : KnownFile
        The row.
    entry : ListedFile
        The entry that stands for its id in its record's list.

    Returns
    -------
    KnownFile
        The row, its listed columns from the entry and ``listed`` True.
    """
    return dataclasses.replace(
        row,
        listed_name=entry.name,
        original_name=entry.original_name,
        listed_size=entry.size,
        created_on=entry.created_on,
        last_modified_on=entry.last_modified_on,
        is_deleted=entry.is_deleted,
        listed=True,
    )


def _new_row(record_id: int, entry: ListedFile) -> KnownFile:
    """Give the row of a listed file the store does not know.

    Parameters
    ----------
    record_id : int
        Its record.
    entry : ListedFile
        The entry that stands for its id in the record's list.

    Returns
    -------
    KnownFile
        ``TO_FETCH``, no copy, its listed columns from the entry.
    """
    return KnownFile(
        file_id=entry.file_id,
        record_id=record_id,
        listed_name=entry.name,
        listed_size=entry.size,
        last_modified_on=entry.last_modified_on,
        listed=True,
        stored_name=None,
        status=model.TO_FETCH,
        bytes=None,
        sha256=None,
        etag=None,
        origin=None,
        held_modified_at=None,
        checked_at=None,
        place=None,
        original_name=entry.original_name,
        created_on=entry.created_on,
        is_deleted=entry.is_deleted,
        fetched_at=None,
    )


def _listed_file(
    record_id: int,
    entry: ListedFile,
    row: KnownFile | None,
    actions: _Actions,
    fetched: Mapping[str, Fetched],
    taken: Mapping[str, str],
) -> KnownFile:
    """Give the row of a file listed and not flagged deleted.

    Parameters
    ----------
    record_id : int
        Its record, listed and of one of the run's types.
    entry : ListedFile
        The entry that stands for its id in the record's list.
    row : KnownFile or None
        Its row, if it has one.
    actions : _Actions
        Its actions, by kind.
    fetched : Mapping[str, Fetched]
        The files the run fetched, by file id.
    taken : Mapping[str, str]
        The target of each RENAME and FETCH of the record carried out, and
        the file it puts there.

    Returns
    -------
    KnownFile
        Its row, by the rules of the module's docstring.

    Raises
    ------
    ValueError
        If its FETCH is carried out but its file is not among ``fetched``, or
        a target is not in its record's folder.
    """
    listed = _new_row(record_id, entry) if row is None else _as_listed(row, entry)
    fetch = _carried_out(actions, model.FETCH)
    if fetch is not None:
        got = fetched.get(entry.file_id)
        if got is None:
            raise ValueError(
                f"the FETCH of file {entry.file_id} of record {record_id} is carried"
                " out, but the file is not among those fetched"
            )
        return dataclasses.replace(
            listed,
            status=model.HELD,
            stored_name=folder.stored_name_of(record_id, fetch.target),
            place=fetch.target,
            bytes=got.bytes,
            sha256=got.sha256,
            etag=got.etag,
            fetched_at=got.at,
            held_modified_at=got.at,
            checked_at=got.at,
            origin=PRODUCTION,
        )
    rename = _carried_out(actions, model.RENAME)
    if rename is not None:
        return dataclasses.replace(
            listed,
            stored_name=folder.stored_name_of(record_id, rename.target),
            place=rename.target,
        )
    if (
        row is None
        or _carried_out(actions, model.ARCHIVE) is not None
        or row.status in (model.ARCHIVED, model.NOT_HELD)
        or (
            row.status == model.TO_FETCH
            and row.place is not None
            and model.FETCH in actions
            and model.ARCHIVE not in actions
        )
        or (
            row.place is not None
            and taken.get(row.place, entry.file_id) != entry.file_id
        )
    ):
        return dataclasses.replace(listed, status=model.TO_FETCH, **_NO_COPY)
    if row.status == model.HELD and model.FETCH in actions:
        # Its fetch is held back: the next comparison must find the change again.
        return dataclasses.replace(
            listed, listed_size=row.listed_size, last_modified_on=row.last_modified_on
        )
    return listed


def _leaving(run: Run, row: KnownFile, actions: _Actions) -> KnownFile:
    """Give the row of a file that leaves: flagged deleted, or no longer listed.

    Parameters
    ----------
    run : Run
        The run.
    row : KnownFile
        Its row, its listed columns already as they are to be.
    actions : _Actions
        Its actions, by kind.

    Returns
    -------
    KnownFile
        Its row, by the rules of a file that leaves.
    """
    archive = _carried_out(actions, model.ARCHIVE)
    if archive is not None:
        return dataclasses.replace(
            row,
            status=model.ARCHIVED,
            place=archive_place(run, _given(archive.source)),
            stored_name=None,
        )
    lost = _carried_out(actions, model.MARK)
    if (lost is not None and lost.reason == compare.HELD_FILE_LOST) or (
        row.status == model.TO_FETCH and model.ARCHIVE not in actions
    ):
        return dataclasses.replace(row, status=model.NOT_HELD, **_NO_COPY)
    return row


def _listed_files(
    run: Run,
    listed: ListedRecord,
    rows: Mapping[str, KnownFile],
    of_file: Mapping[str, _Actions],
    fetched: Mapping[str, Fetched],
) -> list[KnownFile]:
    """Give the rows of the files of a record listed and of one of the run's types.

    Parameters
    ----------
    run : Run
        The run.
    listed : ListedRecord
        The record as listed.
    rows : Mapping[str, KnownFile]
        Its rows of files, by file id.
    of_file : Mapping[str, _Actions]
        Its files' actions, by file id and kind.
    fetched : Mapping[str, Fetched]
        The files the run fetched, by file id.

    Returns
    -------
    list[KnownFile]
        One row an id that is listed (but flagged deleted without a row) or
        has a row.
    """
    first = model.entries_by_id(listed.files)
    taken: dict[str, str] = {}
    for file_id, actions in of_file.items():
        for kind in (model.RENAME, model.FETCH):
            action = _carried_out(actions, kind)
            if action is not None and action.target is not None:
                taken[action.target] = file_id
    out: list[KnownFile] = []
    for file_id, entry in first.items():
        row = rows.get(file_id)
        actions = of_file.get(file_id, {})
        if not entry.is_deleted:
            out.append(
                _listed_file(listed.record_id, entry, row, actions, fetched, taken)
            )
        elif row is not None:
            out.append(_leaving(run, _as_listed(row, entry), actions))
    for file_id, row in rows.items():
        if file_id not in first:
            leaving = dataclasses.replace(row, listed=False)
            out.append(_leaving(run, leaving, of_file.get(file_id, {})))
    return out


def after(
    run: Run,
    listed: ListedRecord | None,
    known: KnownRecord | None,
    files: Sequence[KnownFile],
    actions: Sequence[tuple[Action, bool]],
    fetched: Mapping[str, Fetched],
    *,
    answered: bool = False,
) -> tuple[KnownRecord, list[KnownFile]]:
    """Work out a record's row and its files' rows as a run leaves them.

    The rules are the module's docstring's. Given its own result (its record
    as ``known`` and its files as ``files``, all else alike) it gives it
    again.

    Parameters
    ----------
    run : Run
        The run.
    listed : ListedRecord or None
        The record as the run's listing gave it, if it did.
    known : KnownRecord or None
        The record's row now, if it has one; at least one of ``listed`` and
        ``known`` is given.
    files : Sequence[KnownFile]
        The rows of its files now, each once; none of another record.
    actions : Sequence[tuple[Action, bool]]
        Its actions of the run's plan, each with whether it is carried out
        (a MARK always is): those carried out before, now, and held back.
    fetched : Mapping[str, Fetched]
        The files the run fetched, by file id; it holds each whose FETCH is
        carried out, and may hold others.
    answered : bool
        Whether the record, known as listed and not listed, answered when
        asked for directly. The comparison gives such a record no MARK and
        keeps its files: its rows stay as they were.

    Returns
    -------
    tuple[KnownRecord, list[KnownFile]]
        The record's row, ``first_seen_run`` and ``last_seen_run`` as
        ``known`` has them (``Store.seen_by`` sets them); and the rows of
        all its files, by file id.

    Raises
    ------
    ValueError
        If neither ``listed`` nor ``known`` is given; a row or an action is
        of another record; two rows are of one file, or two actions of one
        kind; a MARK is said not to be carried out; a FETCH is carried out
        whose file is not in ``fetched``; a FETCH's or RENAME's target is
        not in the record's folder; or ``answered`` is said of a record that
        is listed, known as not listed, or marked missed by its actions (the
        comparison asks only for a record known as listed and not listed,
        and gives one that answered no MARK).
    """
    record_id = _record_id(listed, known)
    rows = _rows_of(record_id, files)
    of_file, marks = _actions_of(record_id, actions)
    gone = compare.RECORD_NO_LONGER_LISTED in marks
    if answered and (
        listed is not None
        or gone
        or compare.RECORD_FIRST_MISSED in marks
        or _given(known).status == model.NOT_LISTED
    ):
        raise ValueError(
            f"record {record_id} is said to have answered when asked for, but"
            " it is listed, known as not listed, or marked missed"
        )
    record = _record_row(run, listed, known, marks)
    if listed is not None and listed.type in run.types:
        out = _listed_files(run, listed, rows, of_file, fetched)
    elif listed is not None or record.status == model.NOT_LISTED:
        out = [
            _leaving(run, dataclasses.replace(row, listed=False), of_file.get(fid, {}))
            for fid, row in rows.items()
        ]
    else:
        out = list(rows.values())
    return record, sorted(out, key=lambda row: row.file_id)
