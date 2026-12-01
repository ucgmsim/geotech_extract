"""Carrying out a plan's archives and renames in the mirror, safely enough to stop anywhere.

:func:`carry_out` carries out the ``ARCHIVE`` and ``RENAME`` actions of a
run's plan that are not done; ``FETCH`` and ``MARK`` actions are left as they
are. Nothing is deleted and nothing is overwritten: every move is made by
:func:`~geotech_extract.fileio.move_new`, which refuses a name that exists;
a file leaves the mirror only into the archive, at :func:`archive_place`;
the only thing removed is a record's folder left empty. A symbolic link is
moved as the link it is, never followed.

**What is accepted.** An archive's source is ``mirror/<record>/<name>``, or,
for a file of no record (:data:`~geotech_extract.sync.folder.NO_RECORD`),
``mirror/<name>`` or ``mirror/<folder>/<name>`` in a folder not named by a
record's id; its target is not given (the run gives it). A rename's source
and target are both in its record's own folder, ``mirror/<record>/``. No two
actions share a source, nor a target. An action that is anything else is
refused before any move of the call (:class:`ApplyStop`, naming it).

**The order.** Records by ascending id (``NO_RECORD`` first). Within a record,
the moves form chains: a move goes before the move whose target is its
source, so that every target is free when its move is made. An archive
always begins a chain, since nothing is moved into the archive's names. Every
archive of the record is made first, then the renames, chain after chain. A
ring of renames (two files that swap names; three in a ring) is broken by
first moving its member of the lowest seq aside, to ``<its target>.<8
hex>.moving`` in the same folder; the event :data:`RING_BROKEN` is committed
to the store, naming the record and the seqs of the ring's actions; the
others are moved round; and the member set aside is moved to its target.

**Marked done** together, a record at a time, after its last move: first
each archived file's line is appended to ``archive/<run>/manifest.tsv``
(:data:`MANIFEST_HEADER`, tab-separated) and flushed to disk, then the
record's folders left empty are removed, then the actions are marked.

**Taken up after a stop**, from the folder: the whole plan is judged before
the first move. A chain is judged from its last move back: the last move
whose own state shows it was made (its source gone, or its source and target
one file, the stop having fallen between link and unlink) means every move
before it was made, its source and target being refilled by the moves after;
the moves after it are still to be made. A ring with a ``.moving`` file is
in progress, a chain from the move aside to the move back; one without it is
closed if its event is in the store, else never begun. A folder that no
stop could have left (a file missing; a target there as a file no action
moves) is refused before any move. A failure while moving (the folder
changed under the call) marks the actions carried out so far, but those of a
ring not yet closed, and stops; nothing after it is moved.

The caller writes the tables ``record`` and ``file``; this writes only the
actions' marks and the events of rings.
"""

import logging
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from geotech_extract.fileio import flush_folder, move_new
from geotech_extract.sync import folder, model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

MANIFEST = "manifest.tsv"
"""The name of the archive's manifest, in the folder of the run."""
MANIFEST_HEADER = ("place_in_archive", "was_at", "reason", "file_id", "bytes")
"""The fields of a line of the manifest, in order: its first line."""
LOOSE = "_loose"
"""The folder of the run's archive for files that were directly in the mirror."""
RING_BROKEN = "ring broken"
"""The kind of the event that says a ring of renames was broken."""
_PROGRESS_EVERY = 10_000
"""How many moves pass between two lines of the log that say how far it is."""
_MOVING = r"\.[0-9a-f]{8}\.moving"
"""What follows a target's name in the name of a file set aside."""


class ApplyStop(SyncStop):
    """Raised when a plan cannot be carried out safely; its words name the action."""


def archive_place(run: Run, source: str) -> str:
    """Give the place in the archive of a file that leaves the mirror.

    A file directly in the mirror goes to the folder :data:`LOOSE`. A folder
    of the mirror of that very name would share it: the second file of one
    name would then be refused by ``move_new``, and the run would stop.

    Parameters
    ----------
    run : Run
        The run that archives it.
    source : str
        Its place in the mirror: ``mirror/<folder>/<name>`` or
        ``mirror/<name>``.

    Returns
    -------
    str
        ``archive/<run name>/<folder>/<name>``, or
        ``archive/<run name>/_loose/<name>``.

    Raises
    ------
    ApplyStop
        If the place is not one of those two forms.
    """
    parts = source.split("/")
    if (
        parts[0] != "mirror"
        or len(parts) not in (2, 3)
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise ApplyStop(
            f"{source!r} is not a place of the mirror that a file is archived from"
        )
    inside = [LOOSE, parts[1]] if len(parts) == 2 else parts[1:]
    return "/".join(["archive", run.name, *inside])


@dataclass(frozen=True)
class _Move:
    """An archive or a rename of the plan, its paths checked.

    Attributes
    ----------
    seq : int
        Its place in the plan.
    action : Action
        The action.
    source, target : str
        Where it takes the file from and puts it, relative to the source's
        folder; an archive's target is its place in the archive.
    """

    seq: int
    action: Action
    source: str
    target: str


@dataclass(frozen=True)
class _Step:
    """One move of a file, from one name to another.

    Attributes
    ----------
    move : _Move
        The action it belongs to.
    source, target : str
        Its names, relative to the source's folder.
    source_path, target_path : Path
        The same, under the source's folder.
    completes : bool
        Whether its action is carried out when it is made: False for the
        move aside of a ring's member, which its move back completes.
    """

    move: _Move
    source: str
    target: str
    source_path: Path
    target_path: Path
    completes: bool = True


@dataclass
class _Unit:
    """A chain of moves of one record, or a ring of renames, as the folder shows it.

    Attributes
    ----------
    moves : list[_Move]
        The actions it carries out.
    steps : list[_Step]
        Its moves, in the order they are made; none for a ring closed.
    complete : int
        How many of the steps are made; it grows as they are.
    cut : bool
        Whether the step after the complete ones was cut between its link
        and its unlink, so that its source only is to be removed.
    ring_words : str
        For a ring, the words of its event; empty for a chain.
    noted : bool
        For a ring, whether its event is in the store.
    """

    moves: list[_Move]
    steps: list[_Step]
    complete: int
    cut: bool = False
    ring_words: str = ""
    noted: bool = True

    def carried_out(self) -> list[_Move]:
        """Give the actions whose moves are all made.

        Returns
        -------
        list[_Move]
            Those of the complete steps that complete their action; for a
            ring, every member once it is closed, else none.
        """
        if self.ring_words:
            return list(self.moves) if self.complete == len(self.steps) else []
        return [step.move for step in self.steps[: self.complete] if step.completes]


@dataclass
class _Record:
    """The moves of one record, judged.

    Attributes
    ----------
    record_id : int
        The record.
    units : list[_Unit]
        Its chains and rings, by the lowest seq of their actions.
    """

    record_id: int
    units: list[_Unit] = field(default_factory=list)


def _named(seq: int, action: Action) -> str:
    """Name an action for a person.

    Parameters
    ----------
    seq : int
        Its place in the plan.
    action : Action
        The action.

    Returns
    -------
    str
        ``action <seq> (<kind> <source> -> <target>)``, without the target
        if it has none.
    """
    where = (
        action.source
        if action.target is None
        else f"{action.source} -> {action.target}"
    )
    return f"action {seq} ({action.kind} {where})"


def _in_its_folder(record_id: int, path: str, *, rename: bool) -> bool:
    """Tell whether a path of an action is in its record's folder of the mirror.

    Parameters
    ----------
    record_id : int
        The action's record.
    path : str
        The path, relative to the source's folder.
    rename : bool
        Whether the action is a rename, which only a record's own folder may
        hold.

    Returns
    -------
    bool
        True for ``mirror/<record>/<name>``; for a file of no record, also
        ``mirror/<name>`` and ``mirror/<folder>/<name>`` in a folder not named
        by a record's id, unless it is a rename.
    """
    parts = path.split("/")
    if parts[0] != "mirror" or len(parts) not in (2, 3):
        return False
    if record_id == folder.NO_RECORD:
        return not rename and (
            len(parts) == 2 or folder.record_of(parts[1]) == folder.NO_RECORD
        )
    return record_id >= 1 and len(parts) == 3 and parts[1] == str(record_id)


def _checked(seq: int, action: Action, run: Run, root: Path) -> _Move:
    """Check an archive's or a rename's paths, and give its move.

    Parameters
    ----------
    seq : int
        Its place in the plan.
    action : Action
        The action, an archive or a rename.
    run : Run
        The run.
    root : Path
        The source's folder.

    Returns
    -------
    _Move
        Its move.

    Raises
    ------
    ApplyStop
        If a path is missing, out of place, or would leave the source's
        folder; if an archive has a target; if a rename's target is its
        source; or if a field of an archive's line of the manifest holds a
        tab or a line break.
    """
    named = _named(seq, action)
    if action.source is None:
        raise ApplyStop(f"{named} has no source")
    if action.kind == model.ARCHIVE:
        if action.target is not None:
            raise ApplyStop(
                f"{named} has a target; an archive's place is given by the run"
            )
        target = None
    elif action.target is None:
        raise ApplyStop(f"{named} has no target")
    else:
        target = action.target
    rename = target is not None
    for path in (action.source, target):
        if path is None:
            continue
        try:
            folder.resolve(root, path)
        except SyncStop as error:
            raise ApplyStop(f"{named}: {error}") from error
        if not _in_its_folder(action.record_id, path, rename=rename):
            raise ApplyStop(
                f"{named}: {path} is not in its record's folder of the mirror"
            )
    if target is None:
        target = archive_place(run, action.source)
        fields = [target, action.source, action.reason]
        if action.file_id is not None:
            fields.append(action.file_id)
        if not all(folder.one_field(each) for each in fields):
            raise ApplyStop(
                f"{named}: a field of its line of the manifest holds a tab or a"
                " line break"
            )
    elif target == action.source:
        raise ApplyStop(f"{named} renames a file to its own name")
    return _Move(seq, action, action.source, target)


def _lstat(path: Path) -> os.stat_result | None:
    """Read a name's own state, not following a link.

    Parameters
    ----------
    path : Path
        The name.

    Returns
    -------
    os.stat_result or None
        Its state; None if nothing has that name.
    """
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _one_file(source: os.stat_result | None, target: os.stat_result | None) -> bool:
    """Tell whether two names are one file (a move cut between link and unlink).

    Parameters
    ----------
    source, target : os.stat_result or None
        The names' own states.

    Returns
    -------
    bool
        True if both are there and are the same file.
    """
    return (
        source is not None and target is not None and os.path.samestat(source, target)
    )


def _judge(steps: list[_Step]) -> tuple[int, bool]:
    """Find how far a chain of moves was made, from the folder.

    The chain is judged from its last move back: the last move whose own
    state shows it was made means every move before it was made.

    Parameters
    ----------
    steps : list[_Step]
        The chain, in the order its moves are made: each move's target is the
        source of the move before it, the first one's target is free.

    Returns
    -------
    tuple[int, bool]
        How many moves were made (the last of them perhaps cut between link
        and unlink), and whether it was cut.

    Raises
    ------
    ApplyStop
        If the folder is in a state no stop could have left: a move made
        whose target is not there; or no move made and the first one's
        target there, another file that no action moves.
    """
    made = 0
    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        source = _lstat(step.source_path)
        if source is None or _one_file(source, _lstat(step.target_path)):
            made = index + 1
            break
    for index, step in enumerate(steps[:made]):
        if _lstat(step.target_path) is not None:
            continue
        named = _named(step.move.seq, step.move.action)
        if index == made - 1:
            raise ApplyStop(
                f"{named}: neither its source {step.source} nor its target"
                f" {step.target} is there; nothing was moved"
            )
        raise ApplyStop(
            f"{named}: {step.target} is not there, though a move after it was"
            " made; nothing was moved"
        )
    if made == 0 and _lstat(steps[0].target_path) is not None:
        first = steps[0]
        raise ApplyStop(
            f"{_named(first.move.seq, first.move.action)}: its target"
            f" {first.target} is there, another file that no action of the plan"
            " moves; nothing was moved"
        )
    cut = made > 0 and _lstat(steps[made - 1].source_path) is not None
    return made, cut


def _chains_and_rings(
    moves: list[_Move],
) -> tuple[list[list[_Move]], list[list[_Move]]]:
    """Group a record's moves into chains and rings.

    Parameters
    ----------
    moves : list[_Move]
        The record's moves, by seq; no two share a source or a target.

    Returns
    -------
    tuple[list[list[_Move]], list[list[_Move]]]
        The chains, each in the order of its moves (the first one's target is
        no move's source; each next one's target is the source of the one
        before); and the rings, each from its member of the lowest seq, then
        the member whose target is its source, and so round.
    """
    by_source = {move.source: move for move in moves}
    by_target = {move.target: move for move in moves}
    seen: set[int] = set()
    chains = []
    for move in moves:
        if move.target in by_source:
            continue
        chain = []
        current: _Move | None = move
        while current is not None:
            chain.append(current)
            seen.add(current.seq)
            current = by_target.get(current.source)
        chains.append(chain)
    rings = []
    for move in moves:
        if move.seq in seen:
            continue
        ring = []
        current = move
        while current.seq not in seen:
            ring.append(current)
            seen.add(current.seq)
            current = by_target[current.source]
        rings.append(ring)
    return chains, rings


def _ring_words(moves: list[_Move]) -> str:
    """Give the words of the event of a ring's breaking.

    Parameters
    ----------
    moves : list[_Move]
        The ring's actions.

    Returns
    -------
    str
        Words naming the ring's actions by seq, the same for the same ring.
    """
    seqs = ", ".join(str(seq) for seq in sorted(move.seq for move in moves))
    return (
        f"the renames of actions {seqs} go round in a ring; the first is set"
        " aside under a temporary name until the others are made"
    )


class _Failed(Exception):  # noqa: N818 - a move that failed, with its step
    """Raised by a move that fails, with the step.

    Parameters
    ----------
    step : _Step
        The step.
    error : OSError
        Why it failed.
    """

    def __init__(self, step: _Step, error: OSError) -> None:
        """Say which step failed and why.

        Parameters
        ----------
        step : _Step
            The step.
        error : OSError
            Why it failed.
        """
        super().__init__(step.source, step.target)
        self.step = step
        self.error = error


class _Carrier:
    """Carry out a run's archives and renames.

    Parameters
    ----------
    store : Store
        The store.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    now : Callable[[], str]
        Gives the time, in UTC.
    """

    def __init__(
        self, store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]
    ) -> None:
        """Begin.

        Parameters
        ----------
        store : Store
            The store.
        run : Run
            The run.
        layout : SourceLayout
            The source's folders.
        now : Callable[[], str]
            Gives the time, in UTC.
        """
        self.store = store
        self.run = run
        self.root = layout.root
        self.now = now
        self.manifest = layout.archive_dir(run.name) / MANIFEST
        self.moves_made = 0
        self.marked = 0
        self.in_manifest: set[str] = set()

    def path(self, relative: str) -> Path:
        """Find a plan's path under the source's folder.

        Parameters
        ----------
        relative : str
            The path, relative to the source's folder.

        Returns
        -------
        Path
            It, under the source's folder.
        """
        return folder.resolve(self.root, relative)

    def step(
        self, move: _Move, source: str, target: str, *, completes: bool = True
    ) -> _Step:
        """Make a step of a move.

        Parameters
        ----------
        move : _Move
            The action it belongs to.
        source, target : str
            Its names, relative to the source's folder.
        completes : bool
            Whether it completes its action.

        Returns
        -------
        _Step
            The step.
        """
        return _Step(
            move, source, target, self.path(source), self.path(target), completes
        )

    # Before any move.

    def read_manifest(self) -> None:
        """Read which files the manifest has a line for, by where they were.

        Raises
        ------
        ApplyStop
            If the manifest cannot be read, is not UTF-8, does not begin with
            its header, has a line of other than five fields, or its last line
            is unfinished.
        """
        try:
            text = self.manifest.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError) as error:
            raise ApplyStop(
                f"cannot read the archive's manifest {self.manifest}: {error};"
                " nothing was moved"
            ) from error
        if not text:
            return
        lines = text.split("\n")
        for number, line in enumerate(lines, start=1):
            fields = line.split("\t")
            if number == len(lines):
                why = "" if line == "" else "its last line is unfinished"
            elif number == 1:
                why = "" if tuple(fields) == MANIFEST_HEADER else "it has no header"
            else:
                why = (
                    "" if len(fields) == len(MANIFEST_HEADER) else "it has not 5 fields"
                )
            if why:
                raise ApplyStop(
                    f"the archive's manifest {self.manifest} is damaged at line"
                    f" {number}: {why}; nothing was moved"
                )
            if 1 < number < len(lines):
                self.in_manifest.add(fields[1])

    def survey(self) -> list[_Record]:
        """Check the run's archives and renames, and judge them from the folder.

        Returns
        -------
        list[_Record]
            The records, by id, with their chains and rings.

        Raises
        ------
        ApplyStop
            If an action is refused, or the folder is in a state no stop
            could have left. Nothing is moved.
        """
        moves = [
            _checked(seq, action, self.run, self.root)
            for seq, action in self.store.pending_actions(self.run.run_id)
            if action.kind in (model.ARCHIVE, model.RENAME)
        ]
        for end in ("source", "target"):
            first: dict[str, _Move] = {}
            for move in moves:
                other = first.setdefault(getattr(move, end), move)
                if other is not move:
                    raise ApplyStop(
                        f"{_named(move.seq, move.action)} has the same {end} as"
                        f" action {other.seq}"
                    )
        broken = {
            (record_id, words)
            for _, kind, record_id, _, words in self.store.events(self.run.run_id)
            if kind == RING_BROKEN
        }
        by_record: dict[int, list[_Move]] = {}
        for move in moves:
            by_record.setdefault(move.action.record_id, []).append(move)
        records = []
        for record_id in sorted(by_record):
            record = _Record(record_id)
            chains, rings = _chains_and_rings(by_record[record_id])
            for chain in chains:
                steps = [self.step(move, move.source, move.target) for move in chain]
                made, cut = _judge(steps)
                record.units.append(_Unit(chain, steps, made - cut, cut))
            for ring in rings:
                noted = (record_id, _ring_words(ring)) in broken
                record.units.append(self.judge_ring(ring, noted=noted))
            record.units.sort(key=lambda unit: min(move.seq for move in unit.moves))
            records.append(record)
        return records

    def judge_ring(self, ring: list[_Move], *, noted: bool) -> _Unit:
        """Judge a ring of renames from the folder and its event.

        Parameters
        ----------
        ring : list[_Move]
            The ring, from its member of the lowest seq.
        noted : bool
            Whether the event of its breaking is in the store.

        Returns
        -------
        _Unit
            The ring: in progress if a file was set aside, closed if not and
            its event is in the store, else never begun.

        Raises
        ------
        ApplyStop
            If two files are set aside for it, or the folder is in a state no
            stop could have left.
        """
        first = ring[0]
        words = _ring_words(ring)
        holder, name = first.target.rsplit("/", 1)
        pattern = re.compile(re.escape(name) + _MOVING)
        try:
            with os.scandir(self.path(holder)) as entries:
                aside = sorted(
                    entry.name for entry in entries if pattern.fullmatch(entry.name)
                )
        except (FileNotFoundError, NotADirectoryError):
            aside = []
        named = _named(first.seq, first.action)
        if len(aside) > 1:
            raise ApplyStop(f"{named}: two files are set aside for it: {aside}")
        if aside:
            steps = self.ring_steps(ring, f"{holder}/{aside[0]}")
            made, cut = _judge(steps)
            return _Unit(ring, steps, made - cut, cut, words, noted)
        if noted:
            for move in ring:
                if _lstat(self.path(move.source)) is None:
                    raise ApplyStop(
                        f"{_named(move.seq, move.action)}: the ring of renames it is"
                        f" part of was closed, but {move.source} is not there"
                    )
            return _Unit(ring, [], 0, ring_words=words, noted=True)
        for move in ring:
            if _lstat(self.path(move.source)) is None:
                raise ApplyStop(
                    f"{_named(move.seq, move.action)}: its source is not there, and"
                    " the ring of renames it is part of was never begun; nothing"
                    " was moved"
                )
        while True:
            parked = f"{first.target}.{secrets.token_hex(4)}.moving"
            if _lstat(self.path(parked)) is None:
                break
        return _Unit(
            ring, self.ring_steps(ring, parked), 0, ring_words=words, noted=False
        )

    def ring_steps(self, ring: list[_Move], parked: str) -> list[_Step]:
        """Give the moves of a ring broken by setting its first member aside.

        Parameters
        ----------
        ring : list[_Move]
            The ring, from its member of the lowest seq.
        parked : str
            The name its first member is set aside under.

        Returns
        -------
        list[_Step]
            The first member aside, the others round, the first to its target.
        """
        first = ring[0]
        return [
            self.step(first, first.source, parked, completes=False),
            *(self.step(move, move.source, move.target) for move in ring[1:]),
            self.step(first, parked, first.target),
        ]

    # The moves.

    def carry(self, record: _Record) -> None:
        """Carry out a record's moves, write its lines, and mark its actions done.

        Parameters
        ----------
        record : _Record
            The record, judged.

        Raises
        ------
        ApplyStop
            If a move fails: the actions carried out so far are marked done
            first (those of a ring not closed excepted), and nothing after it
            is moved.
        """
        first_archives = sorted(
            (
                unit
                for unit in record.units
                if unit.steps
                and unit.complete == 0
                and unit.steps[0].move.action.kind == model.ARCHIVE
            ),
            key=lambda unit: unit.steps[0].move.seq,
        )
        try:
            for unit in first_archives:
                self.make(record.record_id, unit)
            for unit in record.units:
                while unit.complete < len(unit.steps):
                    self.make(record.record_id, unit)
        except _Failed as failed:
            self.finish(record, emptied=False)
            step = failed.step
            raise ApplyStop(
                f"{_named(step.move.seq, step.move.action)}: cannot move"
                f" {step.source} to {step.target}: {failed.error}; the actions"
                " carried out before it are marked done, and nothing after it is"
                " moved"
            ) from failed.error
        self.finish(record, emptied=True)

    def make(self, record_id: int, unit: _Unit) -> None:
        """Make the next step of a chain or ring.

        Parameters
        ----------
        record_id : int
            Its record.
        unit : _Unit
            The chain or ring.

        Raises
        ------
        _Failed
            If the step fails.
        """
        index = unit.complete
        step = unit.steps[index]
        if unit.ring_words and index >= 1 and not unit.noted:
            self.store.add_event(
                self.run.run_id,
                RING_BROKEN,
                unit.ring_words,
                record_id=record_id,
                now=self.now(),
            )
            unit.noted = True
        try:
            if unit.cut:
                os.unlink(step.source_path)
                flush_folder(step.source_path.parent)
                unit.cut = False
            else:
                _make_folder(step.target_path.parent)
                move_new(step.source_path, step.target_path)
                self.moves_made += 1
                if self.moves_made % _PROGRESS_EVERY == 0:
                    _log.info("%d moves made so far", self.moves_made)
        except OSError as error:
            raise _Failed(step, error) from error
        unit.complete += 1

    def finish(self, record: _Record, *, emptied: bool) -> None:
        """Write the lines of a record's archived files and mark its actions done.

        Parameters
        ----------
        record : _Record
            The record.
        emptied : bool
            Whether its moves are all made, so that its folders left empty
            are removed.

        Raises
        ------
        ApplyStop
            If an archived file's length cannot be read, the manifest cannot
            be written, or an empty folder cannot be removed. Nothing is
            marked.
        """
        done = sorted(
            (move for unit in record.units for move in unit.carried_out()),
            key=lambda move: move.seq,
        )
        try:
            lines = []
            for move in done:
                if move.action.kind != model.ARCHIVE or move.source in self.in_manifest:
                    continue
                length = os.lstat(self.path(move.target)).st_size
                fields = (
                    move.target,
                    move.source,
                    move.action.reason,
                    move.action.file_id or "",
                    str(length),
                )
                lines.append("\t".join(fields) + "\n")
            if lines:
                _append(self.manifest, lines)
            if emptied:
                for place in sorted(
                    {
                        move.source.rsplit("/", 1)[0]
                        for move in done
                        if move.action.kind == model.ARCHIVE
                    }
                ):
                    if place != "mirror":
                        _remove_if_empty(self.path(place))
        except OSError as error:
            raise ApplyStop(
                f"cannot finish record {record.record_id}: {error}; its actions are"
                " not marked done"
            ) from error
        self.in_manifest.update(
            move.source for move in done if move.action.kind == model.ARCHIVE
        )
        if done:
            self.store.mark_actions_done(
                self.run.run_id, [move.seq for move in done], self.now()
            )
            self.marked += len(done)


def _make_folder(path: Path) -> None:
    """Make a folder and those above it that are missing, each flushed into its parent.

    Parameters
    ----------
    path : Path
        The folder.
    """
    if path.is_dir():
        return
    _make_folder(path.parent)
    os.mkdir(path)
    flush_folder(path.parent)


def _append(manifest: Path, lines: list[str]) -> None:
    """Append lines to the manifest, with its header if it is new, and flush it to disk.

    Parameters
    ----------
    manifest : Path
        The manifest; its folder exists.
    lines : list[str]
        The lines, each with its line break.
    """
    new = _lstat(manifest) is None or manifest.stat().st_size == 0
    with manifest.open("a", encoding="utf-8", newline="") as out:
        if new:
            out.write("\t".join(MANIFEST_HEADER) + "\n")
        out.writelines(lines)
        out.flush()
        os.fsync(out.fileno())
    if new:
        flush_folder(manifest.parent)


def _remove_if_empty(path: Path) -> None:
    """Remove a folder of the mirror if it is empty, and flush its parent.

    Parameters
    ----------
    path : Path
        The folder; nothing is done if it is not a folder, or holds anything.
    """
    if path.is_symlink() or not path.is_dir():
        return
    with os.scandir(path) as entries:
        if next(entries, None) is not None:
            return
    os.rmdir(path)
    flush_folder(path.parent)


def carry_out(
    store: Store, run: Run, layout: SourceLayout, now: Callable[[], str]
) -> int:
    """Carry out the archives and renames of a run's plan that are not done.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run, unfinished.
    layout : SourceLayout
        The source's folders; the mirror and the archive are on one
        filesystem.
    now : Callable[[], str]
        Gives the time, in UTC, for the marks and the events.

    Returns
    -------
    int
        How many actions it carried out or found done, and marked done.

    Raises
    ------
    ApplyStop
        If the run has ended, an action is refused, or the folder is in a
        state no stop could have left (nothing is moved); or if a move fails
        (what was carried out before it is marked done, and nothing after it
        is moved).
    """
    unfinished = store.unfinished_run(run.kind)
    if unfinished is None or unfinished.run_id != run.run_id:
        raise ApplyStop(
            f"run {run.run_id} has ended, or is not the unfinished run of its kind:"
            " its plan is not carried out"
        )
    carrier = _Carrier(store, run, layout, now)
    carrier.read_manifest()
    records = carrier.survey()
    total = sum(len(unit.moves) for record in records for unit in record.units)
    _log.info(
        "carrying out %d actions of run %s (archives and renames)", total, run.name
    )
    for record in records:
        carrier.carry(record)
    _log.info(
        "%d actions carried out or found done, %d moves made",
        carrier.marked,
        carrier.moves_made,
    )
    return carrier.marked
