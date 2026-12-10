"""Carrying out a plan's moves in the mirror, safely enough to stop anywhere.

This file is the *engine*: the code that moves files in the mirror. It
takes each file that leaves the mirror into the archive, renames files,
and moves each fetched file from staging into the mirror. It never deletes
a file of the mirror and never writes over one. If a call stops at any
move, the next call finds from the folders what was done, and finishes the
rest. Start at :func:`carry_out`.

Where it sits in a run: in phase ``PLAN``, ``sync/run.py`` calls
:func:`check_plan`, so that a plan the engine would refuse stops the run
before any download. In phase ``APPLY``, ``apply_run.apply_run`` calls
:func:`carry_out`; before it, the look of ``sync/apply_run.py`` calls
:func:`begun_now`, :func:`look_plan` and, if the store's checks then held a
record back, :func:`check_plan`; these move nothing. :func:`held_back_now`
gives what :func:`look_plan` holds back; only the tests call it.
``sync/rows.py``, ``sync/backing.py`` and the report use
:func:`archive_place`. This file moves files only with
``fileio.move_new``, reads the mirror's names with ``sync/folder.py``, and
writes to the store only the marks of actions done and two kinds of event.

When you would change it: only when a plan must carry out a new kind of
move. That is rare, and needs a test that fails first.

**This file is delicate.** A mistake here can lose a file of the mirror.
What it guarantees:

- No file of the mirror is deleted or written over without a copy in the
  archive. Every move is made by ``fileio.move_new``, which refuses a name
  that exists. A file leaves the mirror only into the archive. The only
  things removed are a record's folder left empty, and the old name of a
  file whose move was cut between its link and its unlink (the file stays
  at its new name).
- A plan that cannot be carried out safely is refused before its first
  move, with :class:`ApplyStop`, whose words name the action.
- A stop at any move can be taken up, and the next call ends as a call
  that was never stopped.

The tests that pin it, in ``tests/sync/test_apply.py``:
``test_a_staged_file_is_moved_onto_the_name_of_the_copy_it_replaces``,
``test_an_archive_whose_place_holds_another_file_is_refused_before_any_move``
and ``test_a_stop_at_any_move_is_taken_up``; also
``test_move_new_refuses_an_existing_target`` in ``tests/test_fileio.py`` and
``test_a_run_killed_anywhere_and_run_again_ends_as_an_untouched_run`` in
``tests/sync/test_run_whole.py``.

Be careful: the archive's ``manifest.tsv`` (:data:`MANIFEST_HEADER`) and the
events :data:`RING_BROKEN` and :data:`MANIFEST_MENDED` are stored; never rename
a kind of event (section 8 of ``docs/how-the-sync-works.md``). The words of an
:class:`ApplyStop` (``action <n> (<kind> <path>): ...``) are a heading of the
recipe ``docs/tasks/recover-a-stopped-sync.md``. Before you change this file,
read "What the sync promises, and the tests that hold it to it" in
``docs/how-the-sync-works.md``, and run ``tests/sync/test_apply.py``,
``tests/sync/test_apply_run.py`` and ``tests/sync/test_run_whole.py``.

The details follow. :func:`carry_out` carries out the ``ARCHIVE`` and
``RENAME`` actions of a run's plan that are not done. Given the fetches whose
file is fetched (``fetched``), it also moves each such file in, from its place
in staging (:func:`~geotech_extract.sync.folder.staged_place`), and holds back
what cannot be carried out yet; without it, ``FETCH`` actions are left as they
are, and ``MARK`` actions always. Nothing is deleted and nothing is
overwritten: every move is made by :func:`~geotech_extract.fileio.move_new`,
which refuses a name that exists; a file leaves the mirror only into the
archive, at :func:`archive_place`; the only thing removed is a record's folder
(of the mirror, or of staging) left empty. A symbolic link is moved as the link
it is, never followed. :func:`check_plan` makes the same look at a plan as
:func:`carry_out` makes before its first move, changing nothing.

**What is accepted.** An archive's source is ``mirror/<record>/<name>``, or,
for a file of no record (:data:`~geotech_extract.sync.folder.NO_RECORD`),
``mirror/<name>`` or ``mirror/<folder>/<name>`` in a folder not named by a
record's id, nor named as the archive's own names (:data:`MANIFEST`,
:data:`LOOSE`) in any case, which its place in the archive would share (on a
copy that does not tell case apart, too); its target is not given (the run
gives it). A rename's source and target are both in its record's own
folder, ``mirror/<record>/``; so is a fetch's target, and a fetch has no
source (its file is at its staged place), and its staged file is a regular
file. No two actions share a source, nor a target. Fetches (fetched or not)
are checked only given ``fetched``, and the actions of a record in ``leave``
not at all. An action that is anything else is refused before any move of
the call (:class:`ApplyStop`, naming it, and its record:
:attr:`ApplyStop.record_id`).

**The order.** Records by ascending id (``NO_RECORD`` first). Within a record,
the moves form chains: a move goes before the move whose target is its
source, so that every target is free when its move is made. An archive
always begins a chain, since nothing is moved into the archive's names. Every
archive of the record is made first, then the renames, chain after chain. A
fetched file is moved as a rename is, after the move whose source is its
target; nothing is moved onto its staged place, so it ends a chain. A
ring of renames (two files that swap names; three in a ring) is broken by
first moving its member of the lowest seq aside, to ``<its target>.<8
hex>.moving`` in the same folder; the event :data:`RING_BROKEN` is committed
to the store, naming the record and each of the ring's actions by seq, source
and target; the others are moved round; and the member set aside is moved to
its target.

**Held back**, given ``fetched``: not moved, not marked, left pending, the
actions :func:`held_back` names of those not done but the moves the folder
shows made. A move the folder shows made (a stop fell after it, in a call
whose fetch was had: an old copy archived, whose new one was lost since) is
marked done as any move found made, and what waited on it goes ahead. A
record in ``leave`` is not looked at, but to refuse it if it has begun (a
move of it made or cut and not marked: a record begun is finished, not left;
:func:`begun_now` names such records). :func:`held_back_now` says, by the
same look and changing nothing, what a call made now would hold back.

**Marked done** together, a record at a time, after its last move: first
each archived file's line is appended to ``archive/<run>/manifest.tsv``
(:data:`MANIFEST_HEADER`, tab-separated) and flushed to disk, then the
record's folders left empty are removed (in staging too), then the actions
are marked: by the caller's ``settle`` if it gives one (with the record's
rows, in one transaction), else in the store.

**Taken up after a stop**, from the folder: the whole plan is judged before
the first move (a fetched file's move as a rename's). A chain is judged
from its last move back: the last move
whose own state shows it was made (its source gone, or its source and target
one file, the stop having fallen between link and unlink) means every move
before it was made, its source and target being refilled by the moves after;
the moves after it are still to be made. A ring with a ``.moving`` file is
in progress, a chain from the move aside to the move back; one without it is
closed if its event is in the store, else never begun. An event of a ring
broken that matches no ring of the plan (done or not) means the plan was
changed after: it stops the call. A manifest whose last line is unfinished
(a stop in the middle of its write) is cut back to its last whole line
before anything is appended, and the event :data:`MANIFEST_MENDED` says how
many bytes were cut; the files whose lines were lost get them again. A
manifest that is not a regular file (a symbolic link among them) is refused
before anything is cut or written, and only a run at phase ``APPLY`` has its
plan carried out. A
folder that no stop could have left (a file missing; a target there as a
file no action moves; a source that is a folder; a folder on the way that
is a symbolic link or a file; a name that cannot be read) is refused before
any move. A failure while moving (the folder
changed under the call) marks the actions carried out so far, but those of a
ring not yet closed, and stops; nothing after it is moved.

The caller writes the tables ``record`` and ``file``; this writes only the
actions' marks (none, given ``settle``) and the events of rings and of the
manifest mended.
"""

import logging
import os
import re
import secrets
import stat
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from geotech_extract.credentials import redact
from geotech_extract.fileio import (
    flush_folder,
    lstat_or_none,
    move_new,
    remove_if_empty,
)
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
MANIFEST_MENDED = "manifest mended"
"""The kind of the event that says an unfinished last line was cut from the manifest."""
_RESERVED = {
    MANIFEST: "the archive's manifest",
    LOOSE: "the archive's folder of the files directly in the mirror",
}
"""The archive's own names in the folder of a run, which no folder of the mirror
may share, whatever its case (they are compared case-folded, as the names of a
folder are): a folder of no record is archived under its own name there."""
_PROGRESS_EVERY = 10_000
"""How many moves pass between two lines of the log that say how far it is."""
_MOVING = r"\.[0-9a-f]{8}\.moving"
"""What follows a target's name in the name of a file set aside."""


Settle = Callable[[int, Sequence[int]], None]
"""The caller's way to mark a record's actions done: given the record and the
seqs carried out, it marks them done (and writes the record's rows) in one
transaction of the store."""


class ApplyStop(SyncStop):
    """Raised when a plan cannot be carried out safely; its words name the action.

    Parameters
    ----------
    words : str
        Why, naming the action.
    record_id : int or None
        The record of the action the words name; None if they name no one
        record's action (the archive's manifest, a folder shared by records).

    Attributes
    ----------
    record_id : int or None
        As given.
    """

    def __init__(self, words: str, *, record_id: int | None = None) -> None:
        """Make the stop.

        Parameters
        ----------
        words : str
            Why, naming the action.
        record_id : int or None
            The record of the action the words name, if one record's.
        """
        super().__init__(words)
        self.record_id = record_id


def archive_place(run: Run, source: str) -> str:
    """Give the place in the archive of a file that leaves the mirror.

    A file directly in the mirror goes to the folder :data:`LOOSE`. A folder
    of the mirror of that very name would share it, and one named as the
    manifest (:data:`MANIFEST`) would take the manifest's place, whatever the
    case of its name: the check of an action refuses an archive from either,
    before anything moves. A file of either name goes beside the others of
    its folder.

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
    """An archive, a rename or a fetch of the plan, its paths checked.

    Attributes
    ----------
    seq : int
        Its place in the plan.
    action : Action
        The action.
    source, target : str
        Where it takes the file from and puts it, relative to the source's
        folder; an archive's target is its place in the archive, a fetch's
        source its staged place.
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

    def read_source(self) -> os.stat_result | None:
        """Read its source's own state, naming its action if it cannot.

        Returns
        -------
        os.stat_result or None
            The state; None if nothing has that name.

        Raises
        ------
        ApplyStop
            As :func:`_look` raises it.
        """
        return _look(
            self.source_path,
            self.source,
            _named(self.move.seq, self.move.action),
            self.move.action.record_id,
        )

    def read_target(self) -> os.stat_result | None:
        """Read its target's own state, naming its action if it cannot.

        Returns
        -------
        os.stat_result or None
            The state; None if nothing has that name.

        Raises
        ------
        ApplyStop
            As :func:`_look` raises it.
        """
        return _look(
            self.target_path,
            self.target,
            _named(self.move.seq, self.move.action),
            self.move.action.record_id,
        )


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
        if it has none; for a fetch, ``action <seq> (fetch <target>)``.
    """
    if action.kind == model.FETCH:
        where = action.target
    elif action.target is None:
        where = action.source
    else:
        where = f"{action.source} -> {action.target}"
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
        Whether only a record's own folder may hold the path: a rename's
        source and target, a fetch's target.

    Returns
    -------
    bool
        True for ``mirror/<record>/<name>``; for a file of no record, also
        ``mirror/<name>`` and ``mirror/<folder>/<name>`` in a folder not named
        by a record's id, unless ``rename``.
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
    """Check an archive's, a rename's or a fetch's paths, and give its move.

    Parameters
    ----------
    seq : int
        Its place in the plan.
    action : Action
        The action, an archive, a rename or a fetch.
    run : Run
        The run.
    root : Path
        The source's folder.

    Returns
    -------
    _Move
        Its move; a fetch's is from its staged place
        (:func:`~geotech_extract.sync.folder.staged_place`) to its target.

    Raises
    ------
    ApplyStop
        Naming the action's record: if a path is missing, out of place, or
        would leave the source's folder; if a fetch has a source; if an
        archive has a target, or its source is in a folder of the mirror
        named as the archive's own names (:data:`MANIFEST`, :data:`LOOSE`)
        in any case, which would then share them; if a rename's target is
        its source; or if a field of an archive's line of the manifest holds
        a tab or a line break.
    """
    named = _named(seq, action)
    record_id = action.record_id

    def check(path: str, *, rename: bool) -> None:
        """Refuse a path that leaves the source's folder or its record's folder.

        Parameters
        ----------
        path : str
            The path.
        rename : bool
            Whether only a record's own folder may hold it.
        """
        try:
            folder.resolve(root, path)
        except SyncStop as error:
            raise ApplyStop(f"{named}: {error}", record_id=record_id) from error
        if not _in_its_folder(record_id, path, rename=rename):
            raise ApplyStop(
                f"{named}: {path} is not in its record's folder of the mirror",
                record_id=record_id,
            )

    if action.kind == model.FETCH:
        if action.source is not None:
            raise ApplyStop(
                f"{named} has a source; a fetched file comes from its place in staging",
                record_id=record_id,
            )
        if action.target is None:
            raise ApplyStop(f"{named} has no target", record_id=record_id)
        check(action.target, rename=True)
        return _Move(seq, action, folder.staged_place(action.target), action.target)
    if action.source is None:
        raise ApplyStop(f"{named} has no source", record_id=record_id)
    if action.kind == model.ARCHIVE:
        if action.target is not None:
            raise ApplyStop(
                f"{named} has a target; an archive's place is given by the run",
                record_id=record_id,
            )
        target = None
    elif action.target is None:
        raise ApplyStop(f"{named} has no target", record_id=record_id)
    else:
        target = action.target
    for path in (action.source, target):
        if path is not None:
            check(path, rename=target is not None)
    if target is None:
        parts = action.source.split("/")
        reserved = _RESERVED.get(parts[1].casefold()) if len(parts) == 3 else None
        if reserved is not None:
            raise ApplyStop(
                f"{named}: mirror/{parts[1]} is named as {reserved}, a"
                " name the archive keeps for its own: the folder must be renamed"
                " before the mirror can hold it",
                record_id=record_id,
            )
        target = archive_place(run, action.source)
        fields = [target, action.source, action.reason]
        if action.file_id is not None:
            fields.append(action.file_id)
        if not all(folder.one_field(each) for each in fields):
            raise ApplyStop(
                f"{named}: a field of its line of the manifest holds a tab or a"
                " line break",
                record_id=record_id,
            )
    elif target == action.source:
        raise ApplyStop(f"{named} renames a file to its own name", record_id=record_id)
    return _Move(seq, action, action.source, target)


def _look(
    path: Path, where: str, named: str, record_id: int | None
) -> os.stat_result | None:
    """Read a name's own state before any move, stopping at what cannot be read.

    Parameters
    ----------
    path : Path
        The name.
    where : str
        The name, relative to the source's folder, for the words.
    named : str
        The action that reads it, for the words.
    record_id : int or None
        The record the stop names, if one record's.

    Returns
    -------
    os.stat_result or None
        Its state; None if nothing has that name.

    Raises
    ------
    ApplyStop
        If it cannot be read for another reason (a name too long, no
        permission).
    """
    try:
        return lstat_or_none(path)
    except OSError as error:
        raise ApplyStop(
            f"{named}: {where} cannot be read: {error}; nothing was moved",
            record_id=record_id,
        ) from error


def _movable(state: os.stat_result, step: _Step) -> None:
    """Refuse a source that is neither a file nor a symbolic link, or a staged link.

    Parameters
    ----------
    state : os.stat_result
        The source's own state.
    step : _Step
        The step that would move it.

    Raises
    ------
    ApplyStop
        If it is a folder, or anything else that is not a regular file or a
        symbolic link; or, a fetch's staged file, a symbolic link (a fetched
        file is a regular file; an archive or a rename moves a link as it is).
    """
    named = _named(step.move.seq, step.move.action)
    if not (stat.S_ISREG(state.st_mode) or stat.S_ISLNK(state.st_mode)):
        raise ApplyStop(
            f"{named}: its source {step.source} is not a file or a symbolic link;"
            " nothing was moved",
            record_id=step.move.action.record_id,
        )
    if step.move.action.kind == model.FETCH and stat.S_ISLNK(state.st_mode):
        raise ApplyStop(
            f"{named}: its source {step.source} is a symbolic link, not the regular"
            " file a fetch moves in; nothing was moved",
            record_id=step.move.action.record_id,
        )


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
        target there, another file that no action moves; if a source still
        to move is neither a file nor a symbolic link; or if a name cannot be
        read.
    """
    made = 0
    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        source = step.read_source()
        if source is not None:
            _movable(source, step)
        if source is None or _one_file(source, step.read_target()):
            made = index + 1
            break
    for index, step in enumerate(steps[:made]):
        if step.read_target() is not None:
            continue
        named = _named(step.move.seq, step.move.action)
        if index == made - 1:
            raise ApplyStop(
                f"{named}: neither its source {step.source} nor its target"
                f" {step.target} is there; nothing was moved",
                record_id=step.move.action.record_id,
            )
        raise ApplyStop(
            f"{named}: {step.target} is not there, though a move after it was"
            " made; nothing was moved",
            record_id=step.move.action.record_id,
        )
    if made == 0 and steps[0].read_target() is not None:
        first = steps[0]
        raise ApplyStop(
            f"{_named(first.move.seq, first.move.action)}: its target"
            f" {first.target} is there, another file that no action of the plan"
            " moves; nothing was moved",
            record_id=first.move.action.record_id,
        )
    cut = made > 0 and steps[made - 1].read_source() is not None
    return made, cut


def _made_quietly(steps: list[_Step]) -> int:
    """Find how many moves of a chain the folder proves made, never stopping.

    The test of :func:`_judge`, from the chain's last move back: a move whose
    source is gone and target there, or whose source and target are one
    file, means it and every move before it were made, if every move before
    it shows its target too; else it proves nothing, and the moves before it
    are judged. A name that cannot be read is taken for one not moved, and a
    target that cannot be read for one not there: where :func:`_judge` does
    not stop, the two agree.

    Parameters
    ----------
    steps : list[_Step]
        The chain, in the order its moves are made.

    Returns
    -------
    int
        How many of its moves the folder shows made (the last perhaps cut).
    """

    def there(step: _Step) -> bool:
        """Tell whether a step's target is there, one that cannot be read not.

        Parameters
        ----------
        step : _Step
            The step.

        Returns
        -------
        bool
            Whether its target is there.
        """
        try:
            return lstat_or_none(step.target_path) is not None
        except OSError:
            return False

    for index in range(len(steps) - 1, -1, -1):
        step = steps[index]
        try:
            source = lstat_or_none(step.source_path)
            target = lstat_or_none(step.target_path)
        except OSError:
            continue
        if (
            target is not None
            and (source is None or _one_file(source, target))
            and all(there(before) for before in steps[:index])
        ):
            return index + 1
    return 0


def _by_record(moves: Iterable[_Move]) -> dict[int, list[_Move]]:
    """Group moves by their record.

    Parameters
    ----------
    moves : Iterable[_Move]
        The moves.

    Returns
    -------
    dict[int, list[_Move]]
        By record, in the order the records first come, its moves in their
        order.
    """
    grouped: dict[int, list[_Move]] = {}
    for move in moves:
        grouped.setdefault(move.action.record_id, []).append(move)
    return grouped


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
        Words naming each of the ring's actions by seq with its source and
        target, the same for the same ring, as the store keeps them (passed
        through :func:`~geotech_extract.credentials.redact`).
    """
    renames = ", ".join(
        f"{move.seq} ({move.source} -> {move.target})"
        for move in sorted(moves, key=lambda move: move.seq)
    )
    return redact(
        f"the renames of actions {renames} go round in a ring; the first is set"
        " aside under a temporary name until the others are made"
    )


def held_back(
    plan: Sequence[tuple[int, Action]],
    fetched: Collection[int],
    leave: Collection[int] = (),
) -> set[int]:
    """Give the actions of a plan that are held back: not moved, not marked.

    Held back: every action of a record in ``leave``; a fetch not in
    ``fetched``; the archive of the same record and file id as a fetch held
    back (the copy it would replace stays where it is); and, until none is
    added, every move whose target is the source of a move held back. The
    plan alone decides. :func:`carry_out` gives it the actions not done but
    those the folder shows made, which it marks done as any move found
    made: what waited only on one of them is then not held back.

    Parameters
    ----------
    plan : Sequence[tuple[int, Action]]
        The actions not done, each with its seq (``Store.pending_actions``).
    fetched : Collection[int]
        The seqs of the fetches whose file is fetched.
    leave : Collection[int]
        The records held back whole.

    Returns
    -------
    set[int]
        The seqs held back.
    """
    actions = dict(plan)
    onto: dict[str, list[int]] = {}
    archives: dict[tuple[int, str | None], list[int]] = {}
    for seq, action in plan:
        if action.kind in (model.RENAME, model.FETCH) and action.target is not None:
            onto.setdefault(action.target, []).append(seq)
        elif action.kind == model.ARCHIVE and action.file_id is not None:
            archives.setdefault((action.record_id, action.file_id), []).append(seq)
    waiting = [
        seq
        for seq, action in plan
        if action.record_id in leave
        or (action.kind == model.FETCH and seq not in fetched)
    ]
    held: set[int] = set()
    while waiting:
        seq = waiting.pop()
        if seq in held:
            continue
        held.add(seq)
        action = actions[seq]
        if action.kind == model.FETCH:
            waiting += archives.get((action.record_id, action.file_id), [])
        elif action.kind in (model.ARCHIVE, model.RENAME) and action.source is not None:
            waiting += onto.get(action.source, [])
    return held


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
    """Carry out a run's archives, renames and fetched files, or look at them.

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
    fetched : Collection[int] or None
        The seqs of the fetches whose file is fetched; None to pass every
        fetch by and hold nothing back.
    leave : Collection[int]
        The records held back whole; only with ``fetched``.
    settle : Settle or None
        Marks a record's actions done; the store's marks if None.
    """

    def __init__(
        self,
        store: Store,
        run: Run,
        layout: SourceLayout,
        now: Callable[[], str],
        *,
        fetched: Collection[int] | None = None,
        leave: Collection[int] = (),
        settle: Settle | None = None,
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
        fetched : Collection[int] or None
            The seqs of the fetches whose file is fetched; None to pass
            every fetch by and hold nothing back.
        leave : Collection[int]
            The records held back whole; only with ``fetched``.
        settle : Settle or None
            Marks a record's actions done; the store's marks if None.

        Raises
        ------
        ValueError
            If ``leave`` is given without ``fetched``.
        """
        if fetched is None and leave:
            raise ValueError("leave is read only with fetched: give both")
        self.store = store
        self.run = run
        self.root = layout.root
        self.now = now
        self.fetched = None if fetched is None else frozenset(fetched)
        self.leave = frozenset(leave)
        self.settle = settle
        self.manifest = layout.archive_dir(run.name) / MANIFEST
        self.moves_made = 0
        self.marked = 0
        self.in_manifest: set[str] = set()
        self.torn: tuple[int, int] | None = None
        self.staged_records: set[int] = set()
        # The plan is read once, when the carrier is made: nothing writes it
        # before the carrier has looked.
        plan = store.plan(run.run_id)
        self.actions = [action for _, action, _ in plan]
        self.pending_actions = [(seq, action) for seq, action, done in plan if not done]

    def path(self, relative: str) -> Path:
        """Find a plan's path, its words checked.

        Parameters
        ----------
        relative : str
            The path, relative to the source's folder.

        Returns
        -------
        Path
            It, as :meth:`place` finds it.

        Raises
        ------
        SyncStop
            If the path is not one of the source's folder
            (:func:`~geotech_extract.sync.folder.resolve`).
        """
        folder.resolve(self.root, relative)
        return self.place(relative)

    def place(self, relative: str) -> Path:
        """Find a path of the source's folder.

        Parameters
        ----------
        relative : str
            The path, relative to the source's folder (``mirror`` alone too).

        Returns
        -------
        Path
            It, under the source's folder.
        """
        return self.root.joinpath(*relative.split("/"))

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

    def chain_steps(self, chain: list[_Move]) -> list[_Step]:
        """Make the steps of a chain of moves, one a move.

        Parameters
        ----------
        chain : list[_Move]
            The chain, in the order its moves are made.

        Returns
        -------
        list[_Step]
            Each move's step, from its source to its target.
        """
        return [self.step(move, move.source, move.target) for move in chain]

    # Before any move.

    def read_manifest(self) -> None:
        """Read which files the manifest has a line for, by where they were.

        A last line without its line break is what a stop in the middle of a
        write leaves: it is noted, to be cut by :meth:`mend`, and the files
        whose lines it held are taken for files without a line.

        Raises
        ------
        ApplyStop
            If the manifest is not a regular file by its own state (a
            symbolic link is not followed, nor cut or written through), it
            cannot be read, its whole lines are not UTF-8, it does not begin
            with its header (or a part of it, if it holds no whole line), or
            a whole line has other than five fields.
        """
        try:
            try:
                state = os.lstat(self.manifest)
            except FileNotFoundError:
                return
            if not stat.S_ISREG(state.st_mode):
                raise ApplyStop(
                    f"cannot read the archive's manifest {self.manifest}: it is not"
                    " a regular file (a symbolic link, a folder or another kind of"
                    " file); nothing was moved"
                )
            data = self.manifest.read_bytes()
            whole = data.rfind(b"\n") + 1
            text = data[:whole].decode("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise ApplyStop(
                f"cannot read the archive's manifest {self.manifest}: {error};"
                " nothing was moved"
            ) from error
        header = "\t".join(MANIFEST_HEADER) + "\n"
        for number, line in enumerate(text.split("\n")[:-1], start=1):
            fields = line.split("\t")
            if number == 1:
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
            if number > 1:
                self.in_manifest.add(fields[1])
        torn = data[whole:]
        if whole == 0 and torn and not header.encode().startswith(torn):
            raise ApplyStop(
                f"the archive's manifest {self.manifest} is damaged at line 1: it"
                " has no header; nothing was moved"
            )
        if torn:
            self.torn = (whole, len(torn))

    def mend(self) -> None:
        """Cut an unfinished last line from the manifest, and say so in an event.

        The manifest is cut back to the end of its last whole line and
        flushed to disk; then the event :data:`MANIFEST_MENDED` is committed,
        before anything is appended. Nothing is done if its last line is
        whole.

        Raises
        ------
        ApplyStop
            If the manifest cannot be cut.
        """
        if self.torn is None:
            return
        whole, cut = self.torn
        try:
            descriptor = os.open(self.manifest, os.O_WRONLY | os.O_NOFOLLOW)
            try:
                os.ftruncate(descriptor, whole)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as error:
            raise ApplyStop(
                f"cannot cut the unfinished last line of the archive's manifest"
                f" {self.manifest}: {error}; nothing was moved"
            ) from error
        self.store.add_event(
            self.run.run_id,
            MANIFEST_MENDED,
            f"the archive's manifest {self.manifest.name} of run {self.run.name}"
            f" ended in an unfinished line, left by a stop in the middle of a"
            f" write: its last {cut} bytes were cut, and the lines lost are"
            " written again",
            now=self.now(),
        )
        self.torn = None

    def survey(self) -> list[_Record]:
        """Check the run's moves, and judge them from the folder.

        Returns
        -------
        list[_Record]
            The records, by id, with their chains and rings; given
            ``fetched``, without what is held back (:func:`held_back` of the
            actions not done, less the moves the folder shows made).

        Raises
        ------
        ApplyStop
            If an action is refused (also a done one, or two that share a
            source or a target), an event of a ring broken matches no ring of
            the plan, or the folder is in a state no stop could have left;
            or if a record in ``leave`` has begun (:meth:`begun`: the only
            look taken at its actions, which stops at nothing else). Nothing
            is moved.
        """
        begun = self.begun(self.leave) if self.leave else {}
        if begun:
            record_id = min(begun)
            move = begun[record_id]
            raise ApplyStop(
                f"record {record_id} is to be left whole, but it has begun: the folder"
                f" shows {_named(move.seq, move.action)} made and it is not marked"
                " done; a record begun is finished, not left; nothing was moved",
                record_id=record_id,
            )
        pending_actions = self.pending_actions
        pending = {seq for seq, _ in pending_actions}
        fetched = self.fetched
        kinds = (model.ARCHIVE, model.RENAME)
        if fetched is not None:
            kinds += (model.FETCH,)
        plan = [
            _checked(seq, action, self.run, self.root)
            for seq, action in enumerate(self.actions, start=1)
            if action.kind in kinds and action.record_id not in self.leave
        ]
        for end in ("source", "target"):
            first: dict[str, _Move] = {}
            for move in plan:
                if end == "source" and move.action.kind == model.FETCH:
                    continue
                other = first.setdefault(getattr(move, end), move)
                if other is not move:
                    raise ApplyStop(
                        f"{_named(move.seq, move.action)} has the same {end} as"
                        f" action {other.seq}",
                        record_id=move.action.record_id,
                    )
        self.staged_records = {
            move.action.record_id for move in plan if move.action.kind == model.FETCH
        }
        moves = [
            move
            for move in plan
            if move.seq in pending
            and (move.action.kind != model.FETCH or move.seq in (fetched or ()))
        ]
        self.check_folders(moves)
        broken = self.ring_events(plan)
        by_record = _by_record(moves)
        records: dict[int, _Record] = {}
        chains_judged: list[tuple[_Record, list[_Move], list[_Step], int, bool]] = []
        for record_id in sorted(by_record):
            record = records[record_id] = _Record(record_id)
            chains, rings = _chains_and_rings(by_record[record_id])
            for chain in chains:
                steps = self.chain_steps(chain)
                chains_judged.append((record, chain, steps, *_judge(steps)))
            for ring in rings:
                noted = (record_id, _ring_words(ring)) in broken
                record.units.append(self.judge_ring(ring, noted=noted))
        held: set[int] = set()
        if fetched is not None:
            # A move the folder shows made is not held back, nor what waits on it.
            made = {
                move.seq for _, chain, _, n, _ in chains_judged for move in chain[:n]
            }
            plan_left = [pair for pair in pending_actions if pair[0] not in made]
            held = held_back(plan_left, fetched, self.leave)
        for record, chain, steps, n, cut in chains_judged:
            end = next((i for i, m in enumerate(chain) if m.seq in held), len(chain))
            if end:
                record.units.append(_Unit(chain[:end], steps[:end], n - cut, cut))
        for record in records.values():
            record.units.sort(key=lambda unit: min(move.seq for move in unit.moves))
        return [record for record in records.values() if record.units]

    def look(self) -> list[_Record]:
        """Check the plan, judge it from the folder, and read the manifest.

        Nothing is changed: no folder is made, the manifest is not cut or
        written, and nothing is marked.

        Returns
        -------
        list[_Record]
            The records, by id, with their chains and rings (:meth:`survey`).

        Raises
        ------
        ApplyStop
            As :meth:`survey` and :meth:`read_manifest` do.
        """
        records = self.survey()
        self.read_manifest()
        return records

    def check_folders(self, moves: list[_Move]) -> None:
        """Refuse a folder on the way of a move that is not a real folder.

        For every move, ``mirror``, the folder of its source and of its
        target, for an archive ``archive`` and ``archive/<run>``, and for a
        fetched file ``staging``, must each be a folder by its own state (not
        a symbolic link, not a file) where it is there; each is read once.

        Parameters
        ----------
        moves : list[_Move]
            The moves to be made, by seq.

        Raises
        ------
        ApplyStop
            If one is not a folder, or cannot be read, naming the first action
            whose way it is on, and its record if the folder is one record's.
        """
        first: dict[str, _Move] = {}
        shared = {"mirror", "staging", "archive", f"archive/{self.run.name}"}
        for move in moves:
            places = [
                "mirror",
                move.source.rsplit("/", 1)[0],
                move.target.rsplit("/", 1)[0],
            ]
            if move.action.kind == model.ARCHIVE:
                places += ["archive", f"archive/{self.run.name}"]
            elif move.action.kind == model.FETCH:
                places.append("staging")
            for place in places:
                first.setdefault(place, move)
        for place in sorted(first, key=lambda place: (place.count("/"), place)):
            move = first[place]
            named = _named(move.seq, move.action)
            record_id = None if place in shared else move.action.record_id
            state = _look(self.place(place), place, named, record_id)
            if state is not None and not stat.S_ISDIR(state.st_mode):
                raise ApplyStop(
                    f"{named}: {place} is not a folder (it is a symbolic link, or a"
                    " file); nothing was moved",
                    record_id=record_id,
                )

    def ring_events(self, plan: list[_Move]) -> set[tuple[int | None, str]]:
        """Read the events of the rings broken in the run, each of a ring of the plan.

        Parameters
        ----------
        plan : list[_Move]
            Every move of the plan, done or not, by seq, but those of a
            record in ``leave``, whose events are passed by.

        Returns
        -------
        set[tuple[int or None, str]]
            The record and the words of each event of a ring broken.

        Raises
        ------
        ApplyStop
            If an event's words are not those of a ring of renames of the
            plan, done or not, in its record: the plan was changed after a
            ring of it was broken.
        """
        rings = {
            (record_id, _ring_words(ring))
            for record_id, moves in _by_record(plan).items()
            for ring in _chains_and_rings(moves)[1]
        }
        broken = set()
        for _, _, record_id, _, words in self.store.events(
            self.run.run_id, (RING_BROKEN,)
        ):
            if record_id in self.leave:
                continue
            if (record_id, words) not in rings:
                raise ApplyStop(
                    f"the event {RING_BROKEN!r} of record {record_id} ({words})"
                    " matches no ring of renames of the plan: the plan was changed"
                    " after a ring of it was broken; nothing was moved",
                    record_id=record_id,
                )
            broken.add((record_id, words))
        return broken

    def begun(self, records: Collection[int] | None = None) -> dict[int, _Move]:
        """Find the records whose moves the folder shows begun, never stopping for one.

        The actions not done that the engine would move (archives, renames,
        and the fetches in ``fetched``) are grouped into chains and rings as
        the look groups them, an action the look would refuse left out, and
        every action that shares a source or a target with another; and
        judged quietly: a chain with a move the folder proves made or cut
        (:func:`_made_quietly`), a ring with a file set aside, or closed by
        its event, has begun. Nothing is changed.

        Parameters
        ----------
        records : Collection[int] or None
            The records to look at; every record if None.

        Returns
        -------
        dict[int, _Move]
            By record begun, a move of it shown made (a ring's first member).
        """
        fetched = self.fetched or frozenset()
        moves: list[_Move] = []
        for seq, action in self.pending_actions:
            if records is not None and action.record_id not in records:
                continue
            if action.kind == model.FETCH and seq not in fetched:
                continue
            if action.kind not in (model.ARCHIVE, model.RENAME, model.FETCH):
                continue
            try:
                moves.append(_checked(seq, action, self.run, self.root))
            except ApplyStop:
                continue
        sources = Counter(move.source for move in moves)
        targets = Counter(move.target for move in moves)
        by_record = _by_record(
            move
            for move in moves
            if sources[move.source] == 1 and targets[move.target] == 1
        )
        noted = {
            (record_id, words)
            for _, _, record_id, _, words in self.store.events(
                self.run.run_id, (RING_BROKEN,)
            )
        }
        begun: dict[int, _Move] = {}
        for record_id in sorted(by_record):
            chains, rings = _chains_and_rings(by_record[record_id])
            for chain in chains:
                made = _made_quietly(self.chain_steps(chain))
                if made:
                    begun.setdefault(record_id, chain[made - 1])
            for ring in rings:
                if self.ring_begun(ring, noted=(record_id, _ring_words(ring)) in noted):
                    begun.setdefault(record_id, ring[0])
        return begun

    def set_aside(self, ring: list[_Move]) -> Iterator[str]:
        """Give the names of the files set aside for a ring, as its folder is read.

        Parameters
        ----------
        ring : list[_Move]
            The ring, from its member of the lowest seq.

        Yields
        ------
        str
            The name of each entry of the folder of its first member's target
            that is that target's name and a ``.<8 hex>.moving``.

        Raises
        ------
        OSError
            If the folder cannot be read (it is not there among the reasons),
            for the caller to stop at or pass by.
        SyncStop
            If the folder is not one of the source's folder.
        """
        holder, name = ring[0].target.rsplit("/", 1)
        pattern = re.compile(re.escape(name) + _MOVING)
        with os.scandir(self.path(holder)) as entries:
            for entry in entries:
                if pattern.fullmatch(entry.name):
                    yield entry.name

    def ring_begun(self, ring: list[_Move], *, noted: bool) -> bool:
        """Tell, never stopping, whether a ring of renames was begun.

        Parameters
        ----------
        ring : list[_Move]
            The ring, from its member of the lowest seq.
        noted : bool
            Whether the event of its breaking is in the store.

        Returns
        -------
        bool
            True if a file is set aside for it (in progress), or its event
            is in the store (closed, or in progress): as :meth:`judge_ring`
            finds it.
        """
        try:
            aside = any(self.set_aside(ring))
        except OSError:
            aside = False
        return aside or noted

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
        holder = first.target.rsplit("/", 1)[0]
        named = _named(first.seq, first.action)
        record_id = first.action.record_id
        try:
            aside = sorted(self.set_aside(ring))
        except (FileNotFoundError, NotADirectoryError):
            aside = []
        except OSError as error:
            raise ApplyStop(
                f"{named}: {holder} cannot be read: {error}; nothing was moved",
                record_id=record_id,
            ) from error
        if len(aside) > 1:
            raise ApplyStop(
                f"{named}: two files are set aside for it: {aside}",
                record_id=record_id,
            )
        if aside:
            steps = self.ring_steps(ring, f"{holder}/{aside[0]}")
            made, cut = _judge(steps)
            return _Unit(ring, steps, made - cut, cut, words, noted)
        if noted:
            for move in ring:
                if _look(self.path(move.source), move.source, named, record_id) is None:
                    raise ApplyStop(
                        f"{_named(move.seq, move.action)}: the ring of renames it is"
                        f" part of was closed, but {move.source} is not there",
                        record_id=record_id,
                    )
            return _Unit(ring, [], 0, ring_words=words, noted=True)
        for move in ring:
            state = _look(self.path(move.source), move.source, named, record_id)
            if state is None:
                raise ApplyStop(
                    f"{_named(move.seq, move.action)}: its source is not there, and"
                    " the ring of renames it is part of was never begun; nothing"
                    " was moved",
                    record_id=record_id,
                )
            _movable(state, self.step(move, move.source, move.target))
        while True:
            parked = f"{first.target}.{secrets.token_hex(4)}.moving"
            if _look(self.path(parked), parked, named, record_id) is None:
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
                " moved",
                record_id=step.move.action.record_id,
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

        They are marked by the caller's settle if it gave one, else in the
        store.

        Parameters
        ----------
        record : _Record
            The record.
        emptied : bool
            Whether its moves are all made, so that its folders left empty
            (in the mirror, and in staging) are removed.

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
                places = {
                    move.source.rsplit("/", 1)[0]
                    for move in done
                    if move.action.kind == model.ARCHIVE
                }
                if record.record_id in self.staged_records:
                    places.add(f"staging/{record.record_id}")
                for place in sorted(places):
                    if place != "mirror":
                        _remove_if_empty(self.path(place))
        except OSError as error:
            raise ApplyStop(
                f"cannot finish record {record.record_id}: {error}; its actions are"
                " not marked done",
                record_id=record.record_id,
            ) from error
        self.in_manifest.update(
            move.source for move in done if move.action.kind == model.ARCHIVE
        )
        if done:
            seqs = [move.seq for move in done]
            if self.settle is None:
                self.store.mark_actions_done(self.run.run_id, seqs, self.now())
            else:
                self.settle(record.record_id, seqs)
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
    """Append a record's lines to the manifest in one write, and flush it to disk.

    The lines, with the header if the manifest is new or empty, are written
    by one ``os.write`` on a descriptor opened to append (again only for what
    a short write left), so that a stop leaves at most one unfinished line,
    at the end. A manifest that has become a symbolic link is not opened.

    Parameters
    ----------
    manifest : Path
        The manifest; its folder exists.
    lines : list[str]
        The lines, each with its line break.
    """
    new = lstat_or_none(manifest) is None or manifest.stat().st_size == 0
    header = "\t".join(MANIFEST_HEADER) + "\n" if new else ""
    data = memoryview((header + "".join(lines)).encode("utf-8"))
    descriptor = os.open(
        manifest, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o666
    )
    try:
        while data:
            data = data[os.write(descriptor, data) :]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    if new:
        flush_folder(manifest.parent)


def _remove_if_empty(path: Path) -> None:
    """Remove a folder of the mirror or of staging if it is empty, and flush its parent.

    Parameters
    ----------
    path : Path
        The folder; nothing is done if it is not a folder, or holds anything.
    """
    if path.is_symlink() or not path.is_dir():
        return
    if remove_if_empty(path):
        flush_folder(path.parent)


def _no_time() -> str:
    """Stand in for the time where the engine only looks.

    Returns
    -------
    str
        Never.

    Raises
    ------
    RuntimeError
        Always: a look at a plan writes nothing, so it tells no time.
    """
    raise RuntimeError("a look at a plan writes nothing, and tells no time")


def check_plan(
    store: Store,
    run: Run,
    layout: SourceLayout,
    *,
    fetched: Collection[int] | None = None,
    leave: Collection[int] = (),
) -> int:
    """Look at the moves of a run's plan as :func:`carry_out` does first.

    The same code as :func:`carry_out` runs before its first move: every
    archive and rename of the plan (and fetch, given ``fetched``) is
    checked (its paths in place, an archive without a target and not from a
    folder named as the archive's own names, a fetch without a source, no
    two actions with one source or one target, the fields of its manifest
    line), the events of rings broken
    must match rings of the plan, the folders on the way of the moves still
    to be made must be folders, each chain and ring is judged from the
    folder (a source that is not a file or a symbolic link, a target held
    by a file no action moves, ...), and the archive's manifest, if it is
    there, is read. Nothing is changed: no folder is made, the manifest is
    not cut or written, nothing is marked, and no event is written. The
    run's phase is not looked at; the actions of a record in ``leave`` only
    to refuse it if it has begun (:func:`begun_now`).

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders. The archive, its manifest and the archive's
        folders on the way are looked at under its folder.
    fetched : Collection[int] or None
        As :func:`carry_out` takes it.
    leave : Collection[int]
        As :func:`carry_out` takes it.

    Returns
    -------
    int
        How many actions :func:`carry_out` would carry out or find done.

    Raises
    ------
    ApplyStop
        If :func:`carry_out` would refuse the plan before its first move, in
        its words, naming the record as it would.
    ValueError
        If ``leave`` is given without ``fetched``.
    """
    carrier = _Carrier(store, run, layout, _no_time, fetched=fetched, leave=leave)
    records = carrier.look()
    return sum(len(unit.moves) for record in records for unit in record.units)


def held_back_now(
    store: Store,
    run: Run,
    layout: SourceLayout,
    *,
    fetched: Collection[int],
    leave: Collection[int] = (),
) -> set[int]:
    """Give what :func:`carry_out` would hold back, called now with these arguments.

    The look is :func:`check_plan`'s, the one :func:`carry_out` makes before
    its first move; nothing is changed. Unlike :func:`held_back`, which reads
    the plan alone, it reads the folder: a move it shows made is not held
    back (it would be marked done), nor what waits only on it.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    fetched : Collection[int]
        As :func:`carry_out` takes it.
    leave : Collection[int]
        As :func:`carry_out` takes it.

    Returns
    -------
    set[int]
        The seqs of the actions not done that an uninterrupted
        :func:`carry_out` with these arguments would leave not done, but the
        ``MARK`` actions of the records not in ``leave`` (never the
        engine's): every action of a record in ``leave`` among them.

    Raises
    ------
    ApplyStop
        As :func:`check_plan` raises it.
    """
    return look_plan(store, run, layout, fetched=fetched, leave=leave)[1]


def look_plan(
    store: Store,
    run: Run,
    layout: SourceLayout,
    *,
    fetched: Collection[int],
    leave: Collection[int] = (),
) -> tuple[int, set[int]]:
    """Give, by one look, what :func:`check_plan` and :func:`held_back_now` give.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    fetched : Collection[int]
        As :func:`carry_out` takes it.
    leave : Collection[int]
        As :func:`carry_out` takes it.

    Returns
    -------
    tuple[int, set[int]]
        How many actions :func:`carry_out` would carry out or find done, and
        the seqs it would hold back, as :func:`held_back_now` gives them.

    Raises
    ------
    ApplyStop
        As :func:`check_plan` raises it.
    """
    carrier = _Carrier(store, run, layout, _no_time, fetched=fetched, leave=leave)
    records = carrier.look()
    moves = sum(len(unit.moves) for record in records for unit in record.units)
    carried = {
        move.seq for record in records for unit in record.units for move in unit.moves
    }
    held = {
        seq
        for seq, action in carrier.pending_actions
        if seq not in carried
        and (action.kind != model.MARK or action.record_id in carrier.leave)
    }
    return moves, held


def begun_now(
    store: Store, run: Run, layout: SourceLayout, *, fetched: Collection[int]
) -> set[int]:
    """Give the records whose moves have begun: a move made or cut and not marked.

    A record begun is to be finished, not left (:func:`carry_out` refuses a
    ``leave`` that names one). The moves are those :func:`carry_out` would
    make with ``fetched``, grouped into chains and rings as its look groups
    them and judged by the same test of made; but where that look would
    stop at one record's folder, this passes it by (an action the look
    refuses is left out, a name that cannot be read is taken for one not
    moved): a caller may ask it of a record it means to leave because the
    look refused it. Nothing is changed.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    fetched : Collection[int]
        As :func:`carry_out` takes it.

    Returns
    -------
    set[int]
        The records with an action not done whose move the folder shows made
        (or cut between link and unlink), or a ring of whose renames was
        begun.
    """
    return set(_Carrier(store, run, layout, _no_time, fetched=fetched).begun())


def carry_out(
    store: Store,
    run: Run,
    layout: SourceLayout,
    now: Callable[[], str],
    *,
    fetched: Collection[int] | None = None,
    leave: Collection[int] = (),
    settle: Settle | None = None,
) -> int:
    """Carry out the moves of a run's plan that are not done.

    Parameters
    ----------
    store : Store
        The store, which holds the run's plan.
    run : Run
        The run, unfinished, at phase ``APPLY`` (as the store has it).
    layout : SourceLayout
        The source's folders; the mirror, the archive and staging are on
        one filesystem.
    now : Callable[[], str]
        Gives the time, in UTC, for the marks and the events.
    fetched : Collection[int] or None
        The seqs of the plan's fetches whose file is fetched, in staging (or
        moved in before a stop): each is moved in. None to pass every fetch
        by and hold nothing back.
    leave : Collection[int]
        The records held back whole: nothing of them is moved or marked, and
        they are looked at only to refuse one that has begun
        (:func:`begun_now`). Only with ``fetched``.
    settle : Settle or None
        Called with a record and the seqs of its actions carried out, in
        place of the store's marks; None to mark them in the store. What it
        raises goes up as it is: the record's moves are made, the engine has
        marked nothing, and the next call finds them made and hands it the
        same seqs.

    Returns
    -------
    int
        How many actions it carried out or found done, and marked done (or
        handed to ``settle``).

    Raises
    ------
    ApplyStop
        If the run has ended or is not at phase ``APPLY``, an action is
        refused, the manifest is not a regular file, the folder is in a
        state no stop could have left, or a record in ``leave`` has begun
        (nothing is moved); or if a move fails (what was carried out before
        it is marked done, and nothing after it is moved).
    ValueError
        If ``leave`` is given without ``fetched``.
    Exception
        Whatever ``settle`` raises, as it is (see ``settle``).
    """
    phase = store.current_phase(run)
    if phase is None:
        raise ApplyStop(
            f"run {run.run_id} has ended, or is not the unfinished run of its kind:"
            " its plan is not carried out"
        )
    if phase != model.APPLY:
        raise ApplyStop(
            f"run {run.name} is at phase {phase}: its plan is carried"
            f" out only at phase {model.APPLY}, which a run reaches once its plan"
            " is final; nothing was moved"
        )
    carrier = _Carrier(
        store, run, layout, now, fetched=fetched, leave=leave, settle=settle
    )
    records = carrier.look()
    carrier.mend()
    total = sum(len(unit.moves) for record in records for unit in record.units)
    kinds = "archives and renames" if fetched is None else "with fetched files"
    _log.info("carrying out %d actions of run %s (%s)", total, run.name, kinds)
    for record in records:
        carrier.carry(record)
    _log.info(
        "%d actions carried out or found done, %d moves made",
        carrier.marked,
        carrier.moves_made,
    )
    return carrier.marked
