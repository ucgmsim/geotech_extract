"""Phase ``APPLY`` of a run: the look before it, then the plan carried out.

:func:`look` moves no file. It is made before a run's phase becomes
``APPLY``, and again at the start of every :func:`apply_run`:

1. **A note must be backed by a file.** A pending ``FETCH`` the run noted
   is backed if its staged copy (``fetch.staged``, which tests the length)
   has the noted SHA-256 (each is read once a call); or, with none, if the
   file at its target has the noted length and SHA-256, moved in before a
   stop (not an old copy of those bytes that a pending archive or rename,
   not made, is to take away). A note not backed is forgotten, after the
   event :data:`EVENT_FETCH_LOST` says what was found: the next run fetches.
2. **The rows are put to the store's checks before anything moves.** Each
   record listed or known and not held back has its rows worked out by
   :func:`~geotech_extract.sync.rows.after` from every action of its plan:
   one done before is carried out, a ``MARK`` always, a pending move unless
   ``apply.held_back_now`` (the engine's own judgement) names it; the moves
   held back are given as not carried out. Its rows that are not those the
   store has go, a record at a time, to ``Store.check_rows``. A record it
   refuses is held back whole (``leave``) with the event
   :data:`EVENT_RECORD_LEFT` (the store's words), once in a run; a record
   the run has that event for is held back by every later look.
3. ``apply.check_plan`` gives :attr:`Look.moves`. Before ``APPLY``, a
   refusal of the engine's look (here or in step 2) that names a record
   holds it back as a refused row does, and the look is made again; one of
   no record goes up. At ``APPLY`` every refusal goes up, its words saying
   a person must mend the folder.

A record whose moves have begun (``apply.begun_now``) is never held back:
one refused stops the call, in one line naming the record, the refusal's
words, and that a person must mend its folder.

:func:`apply_run` (the run at ``APPLY``; it makes no request) looks, then
has the engine carry the plan out (``apply.carry_out``), settling each
record it moves: its fetched files must be regular files of their noted
length at their places; each copy it archived whose row has a SHA-256 is
hashed, one that differs noted (:data:`EVENT_ARCHIVED_DIFFERS`; the copy is
kept); then one ``Store.settle`` marks the seqs carried out and the
record's pending ``MARK`` actions done, and writes its rows that change.
Every empty folder directly in the mirror is then removed; every other
record listed or known and not held back is settled where its rows change
(its pending moves given as not carried out) or a ``MARK`` of it waits;
and the records the listing gave are marked seen (``Store.seen_by``).
Called again after a stop anywhere, it ends as an uninterrupted call does;
called on a finished apply, it writes no row.

The listing, the known records and the known files are read once a call,
side by side by ascending id, and nothing is written while they are read.
An event holds a record, a file, lengths, hashes and words: never a place.
"""

import dataclasses
import hashlib
import logging
import os
import stat
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.credentials import redact
from geotech_extract.fileio import flush_folder
from geotech_extract.sync import apply, fetch, folder, model, rows
from geotech_extract.sync.apply import ApplyStop, archive_place
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Fetched, KnownFile, KnownRecord, Run
from geotech_extract.sync.store import RowRefused, Store

_log = logging.getLogger(__name__)

EVENT_ARCHIVED_DIFFERS = "archived copy differs"
"""The kind of the event of a copy archived whose SHA-256 is not its row's."""
EVENT_FETCH_LOST = "fetched file lost"
"""The kind of the event of a note of a file fetched that no file backs."""
EVENT_RECORD_LEFT = "record held back"
"""The kind of the event of a record held back whole for the rest of the run."""


@dataclass(frozen=True)
class Look:
    """What a look found, for the engine.

    Attributes
    ----------
    fetched : frozenset[int]
        The seqs of the pending fetches whose note a file backs.
    leave : frozenset[int]
        The records held back whole.
    moves : int
        How many actions the engine would carry out or find done.
    """

    fetched: frozenset[int]
    leave: frozenset[int]
    moves: int


@dataclass(frozen=True)
class Applied:
    """What a call of :func:`apply_run` did.

    Attributes
    ----------
    carried_out : int
        The actions it marked done, ``MARK`` actions among them.
    held_back : int
        The actions of the plan pending when it returned.
    records_written : int
        The records whose rows it wrote.
    """

    carried_out: int
    held_back: int
    records_written: int


_Read = tuple[model.ListedRecord | None, KnownRecord | None, list[KnownFile]]
"""A record as the call read it before anything moved: its listing, its row,
and its files' rows by file id."""
_Changed = tuple[KnownRecord | None, list[KnownFile]]
"""A record's rows that are not those the store has: its row if it changed,
and its files' rows that changed."""


def _regular(path: Path) -> os.stat_result | None:
    """Read the state of a regular file, a symbolic link not followed.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    os.stat_result or None
        Its state; None if nothing is there, or it is not a regular file.
    """
    try:
        state = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return state if stat.S_ISREG(state.st_mode) else None


def _digest(path: Path) -> tuple[int, str] | None:
    """Read a regular file's length and SHA-256, a symbolic link not followed.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    tuple[int, str] or None
        Its length and SHA-256; None if nothing is there, or it is not a
        regular file.
    """
    if _regular(path) is None:
        return None
    digest, length = hashlib.sha256(), 0
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            length += len(chunk)
    return length, digest.hexdigest()


def _side_by_side(store: Store, run_id: int) -> Iterator[tuple[int, _Read]]:
    """Read the run's listing, the known records and the known files, side by side.

    Parameters
    ----------
    store : Store
        The store.
    run_id : int
        The run whose listing is read.

    Yields
    ------
    tuple[int, _Read]
        Each record listed or known, by ascending id, as read.
    """
    listed, known = store.listed_records(run_id), store.known_records()
    files = store.known_files()
    next_listed, next_known = next(listed, None), next(known, None)
    next_file = next(files, None)
    while next_listed is not None or next_known is not None:
        record_id = min(
            each.record_id for each in (next_listed, next_known) if each is not None
        )
        this_listed = this_known = None
        if next_listed is not None and next_listed.record_id == record_id:
            this_listed, next_listed = next_listed, next(listed, None)
        if next_known is not None and next_known.record_id == record_id:
            this_known, next_known = next_known, next(known, None)
        own = []
        while next_file is not None and next_file.record_id <= record_id:
            if next_file.record_id == record_id:
                own.append(next_file)
            next_file = next(files, None)
        yield record_id, (this_listed, this_known, own)


def _changed(
    known: KnownRecord | None,
    files: Sequence[KnownFile],
    record: KnownRecord,
    after: Sequence[KnownFile],
) -> _Changed | None:
    """Give a record's rows that are not those the store has.

    Parameters
    ----------
    known : KnownRecord or None
        Its row in the store.
    files : Sequence[KnownFile]
        Its files' rows in the store.
    record : KnownRecord
        Its row as it is to be.
    after : Sequence[KnownFile]
        Its files' rows as they are to be.

    Returns
    -------
    _Changed or None
        Its row if it changed (the runs that saw it aside), and its files'
        rows that changed; None if none did.
    """
    now = {row.file_id: row for row in files}
    changed = [row for row in after if now.get(row.file_id) != row]
    unseen = {"first_seen_run": None, "last_seen_run": None}
    same = known == record or (
        known is not None
        and dataclasses.replace(known, **unseen)
        == dataclasses.replace(record, **unseen)
    )
    if same and not changed:
        return None
    return (None if same else record), changed


def _remove_empty_folders(mirror: Path) -> None:
    """Remove every empty folder directly in the mirror, as the baseline's apply does.

    Parameters
    ----------
    mirror : Path
        The mirror; a folder that holds anything is left, and a symbolic
        link is not followed.
    """
    try:
        with os.scandir(mirror) as entries:
            inside = sorted(e.name for e in entries if e.is_dir(follow_symlinks=False))
    except FileNotFoundError:
        return
    removed = 0
    for name in inside:
        with os.scandir(mirror / name) as entries:
            if next(entries, None) is not None:
                continue
        os.rmdir(mirror / name)
        removed += 1
    if removed:
        flush_folder(mirror)
        _log.info("removed %d empty folders of the mirror", removed)


class _Call:
    """One call of :func:`look` or :func:`apply_run`, and what it read.

    Parameters
    ----------
    store : Store
        The store.
    run : Run
        The run, unfinished.
    layout : SourceLayout
        The source's folders.
    now : Callable[[], str]
        Gives the time, in UTC.
    """

    def __init__(
        self, store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]
    ) -> None:
        """Begin a call.

        Parameters
        ----------
        store : Store
            The store.
        run : Run
            The run, unfinished.
        layout : SourceLayout
            The source's folders.
        now : Callable[[], str]
            Gives the time, in UTC.
        """
        self.store, self.run, self.layout, self.now = store, run, layout, now
        self.actions: list[Action] = []
        self.pending: set[int] = set()
        self.of_record: dict[int, list[int]] = {}
        self.marks: dict[int, list[int]] = {}
        self.notes: dict[int, dict[str, Fetched]] = {}
        self.misses: dict[int, bool] = {}
        self.noted: set[tuple[str, int | None, str | None, str]] = set()
        self.at_apply = False
        self.fetched: set[int] = set()
        self.leave: set[int] = set()
        self.begun: set[int] = set()
        self.held: set[int] = set()
        self.read: dict[int, _Read] = {}
        self.differ: dict[int, _Changed] = {}
        self.settled: set[int] = set()
        self.marked = self.written = 0

    def look(self) -> Look:
        """Read the run's plan, notes, misses and events, and make the look.

        Returns
        -------
        Look
            What is fetched, what is held back, and the moves.
        """
        run_id = self.run.run_id
        unfinished = self.store.unfinished_run(self.run.kind)
        self.at_apply = unfinished is not None and (
            (unfinished.run_id, unfinished.phase) == (run_id, model.APPLY)
        )
        self.actions = self.store.actions(run_id)
        self.pending = {seq for seq, _ in self.store.pending_actions(run_id)}
        for seq, action in enumerate(self.actions, start=1):
            self.of_record.setdefault(action.record_id, []).append(seq)
            if action.kind == model.MARK and seq in self.pending:
                self.marks.setdefault(action.record_id, []).append(seq)
        for (record_id, file_id), note in self.store.fetched(run_id).items():
            self.notes.setdefault(record_id, {})[file_id] = note
        self.misses = self.store.misses(run_id)
        left: dict[int, str] = {}
        for _, kind, record_id, file_id, words in self.store.events(run_id):
            self.noted.add((kind, record_id, file_id, words))
            if kind == EVENT_RECORD_LEFT and record_id is not None:
                left.setdefault(record_id, words)
        self.back_notes()
        self.begun = apply.begun_now(
            self.store, self.run, self.layout, fetched=self.fetched
        )
        for record_id in sorted(left):
            self.hold_back(record_id, left[record_id])
        self.held = self.engines(apply.held_back_now)
        self.check_rows()
        moves = self.engines(apply.check_plan)
        _log.info(
            "the look: %d fetched files backed, %d records held back, %d moves",
            len(self.fetched),
            len(self.leave),
            moves,
        )
        return Look(frozenset(self.fetched), frozenset(self.leave), moves)

    def back_notes(self) -> None:
        """Take each pending fetch whose note a file backs; forget the others."""
        have = fetch.staged(self.store, self.run, self.layout)
        takes: dict[str, int] = {}
        for seq in self.pending:
            action = self.actions[seq - 1]
            if action.kind in (model.ARCHIVE, model.RENAME) and action.source:
                takes[action.source] = seq
        for seq in sorted(self.pending):
            action = self.actions[seq - 1]
            record_id, file_id = action.record_id, action.file_id or ""
            note = self.notes.get(record_id, {}).get(file_id)
            if action.kind != model.FETCH or note is None or action.target is None:
                continue
            found = self.not_backed(note, have.get(seq), action.target, takes)
            if found is None:
                self.fetched.add(seq)
                continue
            words = f"{found}; the note is forgotten, and the file is one not fetched"
            self.note(EVENT_FETCH_LOST, words, record_id, file_id)
            self.store.forget_fetched(self.run.run_id, record_id, file_id)
            del self.notes[record_id][file_id]

    def not_backed(
        self, note: Fetched, staged: Path | None, target: str, takes: Mapping[str, int]
    ) -> str | None:
        """Say what was found where a fetch's note is not backed by a file.

        Parameters
        ----------
        note : Fetched
            The note.
        staged : Path or None
            Its staged copy, of the noted length; None if it has none.
        target : str
            The fetch's place in the mirror.
        takes : Mapping[str, int]
            By place, the pending archive or rename that takes a file from it.

        Returns
        -------
        str or None
            What was found; None if the note is backed.
        """
        noted = f"{note.bytes} bytes of SHA-256 {note.sha256}"
        if staged is not None:
            got = _digest(staged)
            if got == (note.bytes, note.sha256):
                return None
            found = "it cannot be read" if got is None else f"SHA-256 {got[1]}"
            return f"its staged copy is of the noted length, but {found}, not {noted}"
        root = self.layout.root
        got = _digest(folder.resolve(root, target))
        if got is None:
            return "no staged copy is there, nor a regular file at its place"
        if got != (note.bytes, note.sha256):
            return (
                f"no staged copy is there, and the file at its place is {got[0]}"
                f" bytes of SHA-256 {got[1]}, not {noted}"
            )
        first = takes.get(target)
        if first is None:
            return None
        # The move taking the old copy away is made if its target holds another
        # file than its source (not one cut); the engine judges odd paths.
        move = self.actions[first - 1]
        try:
            there = move.target
            if move.kind == model.ARCHIVE:
                there = archive_place(self.run, target)
            states = (
                os.lstat(folder.resolve(root, target)),
                os.lstat(folder.resolve(root, there or "")),
            )
        except SyncStop:
            return None
        except (FileNotFoundError, NotADirectoryError):
            states = None
        if states is not None and not os.path.samestat(*states):
            return None
        return (
            "no staged copy is there, and the file at its place, of the noted"
            f" bytes, is the old copy that action {first} is still to move away"
        )

    def engines[T](self, judge: Callable[..., T]) -> T:
        """Ask the engine's look, holding back the records it refuses before ``APPLY``.

        Parameters
        ----------
        judge : Callable[..., T]
            ``apply.held_back_now`` or ``apply.check_plan``, asked with what
            is fetched and what is held back, again after each record it
            refuses is held back.

        Returns
        -------
        T
            What it gives.

        Raises
        ------
        ApplyStop
            At ``APPLY``, for every refusal, its words saying a person must
            mend the folder; before, for one of no record, as it is; and for
            a record whose moves have begun.
        """
        while True:
            try:
                return judge(
                    self.store,
                    self.run,
                    self.layout,
                    fetched=self.fetched,
                    leave=self.leave,
                )
            except ApplyStop as stop:
                if self.at_apply:
                    raise ApplyStop(
                        f"{stop}; the run is at phase {model.APPLY}: a person must"
                        " mend the folder before it can go on",
                        record_id=stop.record_id,
                    ) from stop
                # One held back already: its folder changed since its look.
                if stop.record_id is None or stop.record_id in self.leave:
                    raise
                self.hold_back(stop.record_id, str(stop))

    def check_rows(self) -> None:
        """Work out each record's rows, and put those that change to the store's check."""
        for record_id, read in _side_by_side(self.store, self.run.run_id):
            if record_id in self.leave:
                continue
            if record_id in self.of_record:
                self.read[record_id] = read
            changed = self.changes(record_id, read, self.held)
            if changed is not None:
                self.differ[record_id] = changed
        for record_id in sorted(self.differ):
            record, files = self.differ[record_id]
            records = [] if record is None else [record]
            try:
                self.store.check_rows(self.run.run_id, records, files)
            except RowRefused as refused:
                self.hold_back(record_id, str(refused))

    def changes(
        self, record_id: int, read: _Read, waiting: Collection[int]
    ) -> _Changed | None:
        """Work out a record's rows, and give those that change.

        Parameters
        ----------
        record_id : int
            The record, listed or known.
        read : _Read
            The record as read.
        waiting : Collection[int]
            The seqs of the actions of its plan given as not carried out
            (held back); every other is given as carried out.

        Returns
        -------
        _Changed or None
            Its rows that are not those the store has, by ``rows.after`` from
            every action of its plan, its own notes by file id and its miss.
        """
        listed, known, files = read
        given = [
            (self.actions[seq - 1], seq not in waiting)
            for seq in self.of_record.get(record_id, [])
        ]
        answered = listed is None and self.misses.get(record_id, False)
        notes = self.notes.get(record_id, {})
        record, after = rows.after(
            self.run, listed, known, files, given, notes, answered=answered
        )
        return _changed(known, files, record, after)

    def hold_back(self, record_id: int, words: str) -> None:
        """Hold a record back whole, with its event once in the run.

        Parameters
        ----------
        record_id : int
            The record.
        words : str
            Why: the refusal's words.

        Raises
        ------
        ApplyStop
            If its moves have begun.
        """
        if record_id in self.begun:
            raise ApplyStop(
                f"record {record_id} is refused ({' '.join(words.splitlines())}),"
                " and cannot be held back: its moves have begun (the folder shows a"
                " move of it made and not marked done); a person must mend its"
                " folder before the run can go on",
                record_id=record_id,
            )
        self.leave.add(record_id)
        self.read.pop(record_id, None)
        self.differ.pop(record_id, None)
        run_id = self.run.run_id
        if not self.store.has_event(run_id, EVENT_RECORD_LEFT, record_id=record_id):
            _log.warning("record %d is held back: %s", record_id, words)
            self.store.add_event(
                run_id, EVENT_RECORD_LEFT, words, record_id=record_id, now=self.now()
            )

    def note(self, kind: str, words: str, record_id: int, file_id: str | None) -> None:
        """Add an event about a file of a record, unless the run has it already.

        Parameters
        ----------
        kind : str
            Its kind.
        words : str
            What happened; the same words of the same file are noted once.
        record_id : int
            The record.
        file_id : str or None
            The file.
        """
        key = (kind, record_id, file_id, redact(words))
        if key in self.noted:
            return
        self.noted.add(key)
        _log.info("record %d, file %s: %s: %s", record_id, file_id, kind, words)
        self.store.add_event(
            self.run.run_id,
            kind,
            words,
            record_id=record_id,
            file_id=file_id,
            now=self.now(),
        )

    def settle(self, record_id: int, seqs: Sequence[int]) -> None:
        """Settle a record the engine carried out: check, note, and write.

        Parameters
        ----------
        record_id : int
            The record.
        seqs : Sequence[int]
            The seqs the engine carried out or found done now.

        Raises
        ------
        ApplyStop
            If a file fetched is not a regular file of its noted length at
            its place: nothing is marked, and the next call's look forgets
            its note.
        """
        read = self.read.get(record_id)
        held = {} if read is None else {row.file_id: row for row in read[2]}
        for seq in sorted(seqs):
            action = self.actions[seq - 1]
            row = held.get(action.file_id or "")
            if action.kind == model.FETCH:
                note = self.notes[record_id][action.file_id or ""]
                place = folder.resolve(self.layout.root, action.target or "")
                state = _regular(place)
                if state is None or state.st_size != note.bytes:
                    raise ApplyStop(
                        f"record {record_id}: the file fetched for action {seq} is"
                        " not a regular file of its noted length at its place; its"
                        " moves are made and not marked done, and the next call"
                        " forgets the note",
                        record_id=record_id,
                    )
            elif action.kind == model.ARCHIVE and row is not None and row.sha256:
                there = archive_place(self.run, action.source or "")
                got = _digest(folder.resolve(self.layout.root, there))
                sha = None if got is None else got[1]
                if sha != row.sha256:
                    found = f"has SHA-256 {sha}" if sha else "is not a regular file"
                    words = (
                        f"the copy archived {found}, where the store had"
                        f" {row.sha256} for it; the copy is kept in the archive"
                    )
                    self.note(EVENT_ARCHIVED_DIFFERS, words, record_id, action.file_id)
        marks = self.marks.get(record_id, [])
        self.write(record_id, sorted({*seqs, *marks}), set(seqs))

    def write(self, record_id: int, seqs: Sequence[int], now_done: set[int]) -> None:
        """Mark a record's seqs done and write its rows that change, in one settle.

        Parameters
        ----------
        record_id : int
            The record.
        seqs : Sequence[int]
            The seqs to mark done.
        now_done : set[int]
            The seqs carried out now; its other pending moves are given to
            its rows as not carried out.
        """
        read = self.read.get(record_id)
        changed = self.differ.get(record_id)
        if read is not None:
            waiting = self.pending - now_done - set(self.marks.get(record_id, []))
            changed = self.changes(record_id, read, waiting)
        record, files = (None, []) if changed is None else changed
        if not seqs and record is None and not files:
            return
        self.store.settle(self.run.run_id, seqs, self.now(), record=record, files=files)
        self.settled.add(record_id)
        self.marked += len(seqs)
        if record is not None or files:
            self.written += 1

    def rest(self) -> None:
        """Settle every other record not held back whose rows change or whose mark waits."""
        for record_id in sorted(self.read.keys() | self.differ.keys()):
            if record_id not in self.leave and record_id not in self.settled:
                self.write(record_id, self.marks.get(record_id, []), set())


def look(store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]) -> Look:
    """Look at a run's notes, rows and plan before anything moves.

    What it does is the module's docstring's: it moves no file; it may
    forget a note not backed and hold a record back, each with its event.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan, notes and listing.
    run : Run
        The run, unfinished, at phase ``FETCH`` or ``APPLY``.
    layout : SourceLayout
        The source's folders.
    now : Callable[[], str]
        Gives the time, in UTC, for the events.

    Returns
    -------
    Look
        The seqs of the fetches backed, the records held back, and how many
        actions the engine would carry out or find done.

    Raises
    ------
    ApplyStop
        If the engine's look refuses the plan (at ``APPLY``; before it, for
        a reason of no record), or a record refused has begun.
    SyncStop
        If a pending fetch is not one the sync makes.
    StoreError
        If the store cannot be read or written.
    """
    return _Call(store, run, layout, now).look()


def apply_run(
    store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]
) -> Applied:
    """Carry out a run's plan at phase ``APPLY``, settling each record as it goes.

    What it does is the module's docstring's. It makes no request.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan, notes and listing.
    run : Run
        The run, unfinished, at phase ``APPLY``.
    layout : SourceLayout
        The source's folders; the mirror, the archive and staging are on one
        filesystem.
    now : Callable[[], str]
        Gives the time, in UTC.

    Returns
    -------
    Applied
        What it marked done, what it left pending, and the records whose
        rows it wrote.

    Raises
    ------
    ApplyStop
        If the run is not at ``APPLY``, the look refuses (see :func:`look`),
        a move fails, or a file fetched is not at its place.
    StoreError
        If the store cannot be read or written.
    """
    unfinished = store.unfinished_run(run.kind)
    if unfinished is None or (unfinished.run_id, unfinished.phase) != (
        run.run_id,
        model.APPLY,
    ):
        raise ApplyStop(
            f"run {run.name} is not the unfinished run of its kind at phase"
            f" {model.APPLY}: its plan is carried out only there; nothing was moved"
        )
    call = _Call(store, run, layout, now)
    seen = call.look()
    apply.carry_out(
        store,
        run,
        layout,
        now,
        fetched=seen.fetched,
        leave=seen.leave,
        settle=call.settle,
    )
    _remove_empty_folders(layout.mirror)
    call.rest()
    store.seen_by(run.run_id)
    held_back = len(store.pending_actions(run.run_id))
    _log.info(
        "applied run %s: %d actions marked done, %d held back, %d records written",
        run.name,
        call.marked,
        held_back,
        call.written,
    )
    return Applied(call.marked, held_back, call.written)
