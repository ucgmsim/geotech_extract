"""Phase ``APPLY`` of a run: the look before it, then the plan carried out.

Before a run moves any file, :func:`look` checks that each file the fetch noted
is really there (in staging, or already moved into the mirror), and that the
store will take each record's new rows. The note of a file that is not there is
forgotten, and a record that the store or the engine would refuse is held back:
what is not done now, the next run plans again. Then :func:`apply_run` has the
engine (``sync/apply.py``) carry the plan out, and writes, for each record,
what the store now knows of it and its files. Start at :func:`apply_run`.

Where it sits in a run: ``sync/run.py`` (``_Running.carry_out``) calls
:func:`refuse_unfit_folders` before the first file of each call of phase
``FETCH``, :func:`look` at the end of ``FETCH``, and :func:`apply_run` in
phase ``APPLY``. This file calls the engine (``sync/apply.py``),
``sync/backing.py`` (is a file noted really there?), ``sync/rows.py`` (the
rows a record is to have) and the store. The report (``sync/report.py``)
reads two of its events.

When you would change it: only when the look must check something new
before files move. That is rare, and needs a test that fails first.

**This file is delicate.** A mistake here can move the wrong file into the
mirror, or leave the store and the mirror out of step. What it guarantees:

- :func:`look` moves no file.
- A file is moved into the mirror only if it is the file fetched: never an
  old copy of the same bytes.
- A record's rows and the marks of its actions done are written together,
  in one transaction (``Store.settle``).
- Called again after a stop anywhere, :func:`apply_run` ends as a call that
  was never stopped; called on a finished apply, it writes no row.

The tests that pin it, in ``tests/sync/test_apply_run.py``:
``test_the_look_moves_nothing_and_writes_nothing``,
``test_an_old_copy_of_the_same_bytes_whose_archive_was_cut_does_not_back_a_note``,
``test_rows_and_marks_of_a_record_come_together_after_a_kill_in_the_settle``,
``test_a_stop_anywhere_then_a_second_call_ends_as_an_uninterrupted_call`` and
``test_a_second_call_on_a_finished_apply_writes_nothing``.

Be careful: the kinds of its events are stored and read back by the report;
never rename one (section 8 of ``docs/how-the-sync-works.md``). The words of
its stops are headings of the recipe ``docs/tasks/recover-a-stopped-sync.md``.
Before you change this file, read ``docs/how-the-sync-works.md``, and run
``tests/sync/test_apply_run.py``, ``tests/sync/test_apply.py`` and
``tests/sync/test_run_whole.py``.

The details follow. :func:`look` moves no file. It is made before a run's
phase becomes ``APPLY``, and again at the start of every :func:`apply_run`:

0. **The folders must take the moves**, before ``APPLY`` only (the look
   that ends ``FETCH``, while the run can still be abandoned): every move
   is a hard link and an unlink, so ``mirror``, ``archive`` and
   ``staging``, and ``archive/<run>`` if it is there, must be on one
   filesystem (one ``st_dev``), and the caller must be able to write in
   each (:func:`refuse_unfit_folders`, which a run also asks before it
   fetches the first file of a call). Else the look stops, in words of no
   record, nothing moved.
1. **A note must be backed by a file.** Of each pending ``FETCH`` the run
   noted, :func:`~geotech_extract.sync.backing.judge` says whether its staged
   copy has the noted SHA-256, or, with none, the file at its target is the
   file fetched, moved in before a stop (never an old copy of those bytes
   that the chain of pending moves from that place is still to take away).
   A note not backed is forgotten, after the event :data:`EVENT_FETCH_LOST`
   says what was found: the next run fetches the file.
2. **The rows are put to the store's checks before anything moves.** Each
   record listed or known and not held back has its rows worked out by
   :func:`~geotech_extract.sync.rows.after` from every action of its plan:
   one done before is carried out, a ``MARK`` always, a pending move unless
   the engine's own judgement (``apply.look_plan``, as
   ``apply.held_back_now``) names it; the moves
   held back are given as not carried out. Its rows that are not those the
   store has go, a record at a time, to ``Store.check_rows``. A record it
   refuses is held back whole (``leave``) with the event
   :data:`EVENT_RECORD_LEFT` (the store's words), once in a run; a record
   the run has that event for is held back by every later look.
3. The same look gives :attr:`Look.moves`, made again (``apply.check_plan``)
   if step 2 held a record back. Before ``APPLY``, a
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
The events :data:`EVENT_FETCH_LOST` and :data:`EVENT_ARCHIVED_DIFFERS` hold a
record, a file, lengths and hashes: never a place. :data:`EVENT_RECORD_LEFT`
holds the refusal's words: the store's, or the engine's, which name the
places of the action refused.
"""

import dataclasses
import logging
import os
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.credentials import redact
from geotech_extract.fileio import flush_folder, remove_if_empty
from geotech_extract.sync import apply, backing, events, fetch, folder, model, rows
from geotech_extract.sync.apply import ApplyStop, archive_place
from geotech_extract.sync.compare import fields_digest
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Fetched, KnownFile, KnownRecord, Run
from geotech_extract.sync.store import RowRefused, Store
from geotech_extract.sync.take_up import ABANDON_COMMAND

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
        Its row if it changed, and its files' rows that changed; None if
        none did. A record's fields are compared as the comparison compares
        them (``compare.fields_digest``: ``7`` and ``7.0`` differ), its other
        columns as values. (``rows.after`` carries the runs that saw a record
        from its row, so those never differ.)
    """
    now = {row.file_id: row for row in files}
    changed = [row for row in after if now.get(row.file_id) != row]
    same = (
        known is not None
        and dataclasses.replace(known, fields=record.fields) == record
        and fields_digest(known.fields) == fields_digest(record.fields)
    )
    if same and not changed:
        return None
    return (None if same else record), changed


def _remove_empty_folders(mirror: Path) -> None:
    """Remove every empty folder directly in the mirror.

    Parameters
    ----------
    mirror : Path
        The mirror; a folder that holds anything is left, and a symbolic
        link is not followed. A folder that cannot be read or removed
        (``OSError``) is left with a warning: an empty folder does no harm.
    """
    try:
        with os.scandir(mirror) as entries:
            inside = sorted(e.name for e in entries if e.is_dir(follow_symlinks=False))
    except FileNotFoundError:
        return
    removed = 0
    for name in inside:
        try:
            if not remove_if_empty(mirror / name):
                continue
        except OSError as error:
            _log.warning("the empty folder mirror/%s is left: %s", name, error)
            continue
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
    at_apply : bool
        Whether the run is at ``APPLY``: every refusal of the look goes up.
    """

    def __init__(
        self,
        store: Store,
        run: Run,
        layout: SourceLayout,
        now: Callable[[], str],
        *,
        at_apply: bool,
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
        at_apply : bool
            Whether the run is at ``APPLY``.
        """
        self.store, self.run, self.layout, self.now = store, run, layout, now
        self.actions: list[Action] = []
        self.pending: set[int] = set()
        self.of_record: dict[int, list[int]] = {}
        self.marks: dict[int, list[int]] = {}
        self.notes: dict[int, dict[str, Fetched]] = {}
        self.misses: dict[int, bool] = {}
        self.noted: set[tuple[str, int | None, str | None, str]] = set()
        self.at_apply = at_apply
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
        plan = self.store.plan(run_id)
        self.actions = [action for _, action, _ in plan]
        self.pending = {seq for seq, _, done in plan if not done}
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
        moves, self.held = self.engines(apply.look_plan)
        looked = set(self.leave)
        self.check_rows()
        if self.leave != looked:
            # A record refused by the store's checks is held back: look again.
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
        staged = fetch.staged(self.store, self.run, self.layout)
        notes = {(r, f): note for r, of in self.notes.items() for f, note in of.items()}
        judged = backing.judge(
            self.run, self.layout, self.actions, self.pending, notes, staged
        )
        for seq, found in judged.items():
            if found is None:
                self.fetched.add(seq)
                continue
            action = self.actions[seq - 1]
            record_id, file_id = action.record_id, action.file_id or ""
            words = f"{found}; the note is forgotten, and the file is one not fetched"
            self.note(EVENT_FETCH_LOST, words, record_id, file_id)
            self.store.forget_fetched(self.run.run_id, record_id, file_id)
            del self.notes[record_id][file_id]

    def engines[T](self, judge: Callable[..., T]) -> T:
        """Ask the engine's look, holding back the records it refuses before ``APPLY``.

        Parameters
        ----------
        judge : Callable[..., T]
            ``apply.look_plan`` or ``apply.check_plan``, asked with what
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

    def note(self, kind: str, words: str, record_id: int, file_id: str) -> None:
        """Add an event about a file of a record, unless the run has it already.

        Parameters
        ----------
        kind : str
            Its kind.
        words : str
            What happened; the same words of the same file are noted once.
        record_id : int
            The record.
        file_id : str
            The file.
        """
        key = (kind, record_id, file_id, redact(words))
        if key in self.noted:
            return
        self.noted.add(key)
        events.note_event(
            _log,
            self.store,
            self.run.run_id,
            kind,
            words,
            self.now,
            record_id=record_id,
            file_id=file_id,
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
            its place: nothing is marked; its words say that file must be
            taken out of the mirror by hand, and the next call's look then
            forgets the note.
        """
        read = self.read.get(record_id)
        held = {} if read is None else {row.file_id: row for row in read[2]}
        for seq in sorted(seqs):
            action = self.actions[seq - 1]
            row = held.get(action.file_id or "")
            if action.kind == model.FETCH:
                note = self.notes[record_id][action.file_id or ""]
                place = folder.resolve(self.layout.root, action.target or "")
                state = backing.regular(place)
                if state is None or state.st_size != note.bytes:
                    found = "not a regular file"
                    if state is not None:
                        found = f"{state.st_size} bytes long"
                    raise ApplyStop(
                        f"record {record_id}: the file at {action.target} is not the"
                        f" file fetched for action {seq}: it is {found}, where the"
                        f" file fetched is {note.bytes} bytes long; it must be taken"
                        " out of the mirror by hand: the run then goes on, and the"
                        " next run fetches the file again",
                        record_id=record_id,
                    )
            elif action.kind == model.ARCHIVE and row is not None and row.sha256:
                there = archive_place(self.run, action.source or "")
                got = backing.digest(folder.resolve(self.layout.root, there))
                sha = None if got is None else got[1]
                if sha != row.sha256:
                    found = f"has SHA-256 {sha}" if sha else "is not a regular file"
                    words = (
                        f"the copy archived {found}, where the store had"
                        f" {row.sha256} for it; the copy is kept in the archive"
                    )
                    self.note(EVENT_ARCHIVED_DIFFERS, words, record_id, row.file_id)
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
            waiting = {
                seq
                for seq in self.of_record[record_id]
                if seq in self.pending
                and seq not in now_done
                and self.actions[seq - 1].kind != model.MARK
            }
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


def refuse_unfit_folders(layout: SourceLayout, run: Run) -> None:
    """Refuse the folders of the moves, unless they are on one filesystem and writable.

    A run asks it at phase ``FETCH`` before it fetches a file, at every call,
    and :func:`look` again before ``APPLY``. It only reads.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    run : Run
        The run, before ``APPLY``.

    Raises
    ------
    ApplyStop
        Of no record, if ``mirror``, ``archive`` or ``staging``, or
        ``archive/<run>`` if it is there, cannot be looked at, or the caller
        cannot write in it (``os.access``, to write and to pass through), or
        if they are not all on one device (``st_dev``); the words name the
        folders, and say that nothing was moved and the ways on.
    """
    folders = {
        "mirror": layout.mirror,
        "archive": layout.archive,
        "staging": layout.staging,
    }
    own = layout.archive_dir(run.name)
    if own.exists():
        folders[f"archive/{run.name}"] = own
    devices: dict[str, int] = {}
    found = None
    for name, path in folders.items():
        try:
            devices[name] = os.stat(path).st_dev
        except OSError as error:
            found = f"{name} cannot be looked at ({error.strerror})"
            break
        if not os.access(path, os.W_OK | os.X_OK):
            found = f"{name} cannot be written in by the caller"
            break
    if found is None and len(set(devices.values())) > 1:
        on = ", ".join(f"{name} on device {device}" for name, device in devices.items())
        found = f"they are not on one filesystem ({on})"
    if found is not None:
        raise ApplyStop(
            f"the folders of run {run.name} cannot take its moves: {found}. Every"
            " move of its apply is a link and an unlink within one filesystem, so"
            " mirror, archive and staging must be on one filesystem and the caller"
            f" must be able to write in each. Nothing was moved, and the run is"
            f" left at phase {model.FETCH}: mend the folders and give"
            f" {model.RUN_COMMAND} again, or end the run with {ABANDON_COMMAND}"
        )


def look(store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]) -> Look:
    """Look at a run's notes, rows and plan before anything moves.

    What it does is the module's docstring's: it moves no file; it may
    forget a note not backed and hold a record back, each with its event.
    Before ``APPLY`` it first looks at the folders the moves need (step 0).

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
        Before ``APPLY``, if the folders cannot take the moves (step 0); if
        the engine's look refuses the plan (at ``APPLY``; before it, for a
        reason of no record), or a record refused has begun.
    SyncStop
        If a pending fetch is not one the sync makes.
    StoreError
        If the store cannot be read or written.
    """
    at_apply = store.current_phase(run) == model.APPLY
    if not at_apply:
        refuse_unfit_folders(layout, run)
    return _Call(store, run, layout, now, at_apply=at_apply).look()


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
    if store.current_phase(run) != model.APPLY:
        raise ApplyStop(
            f"run {run.name} is not the unfinished run of its kind at phase"
            f" {model.APPLY}: its plan is carried out only there; nothing was moved"
        )
    call = _Call(store, run, layout, now, at_apply=True)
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
    held_back = store.pending_count(run.run_id)
    _log.info(
        "applied run %s: %d actions marked done, %d held back, %d records written",
        run.name,
        call.marked,
        held_back,
        call.written,
    )
    return Applied(call.marked, held_back, call.written)
