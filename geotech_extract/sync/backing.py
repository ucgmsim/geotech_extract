"""Whether a file backs a run's note of a file fetched: the first step of the apply's look.

Phase ``FETCH`` notes in the store each file that it fetched. Before the
apply moves any file, :func:`judge` checks that each such note is still
true: that the file noted is in staging, or was moved into the mirror
before a stop. A note that no file backs is forgotten by the caller, and the
next run fetches the file again.

Where it sits in a run: ``apply_run.look`` calls :func:`judge` at the end
of phase ``FETCH`` and at the start of phase ``APPLY``; ``apply_run`` also
uses :func:`regular` and :func:`digest` when it settles a record. This file
calls ``apply.archive_place`` and ``sync/folder.py``, and changes nothing.

When you would change it: only together with the engine
(``sync/apply.py``), if the way the engine moves files changes.

Be careful: an old copy of the same bytes must never be taken for the file
fetched. The tests whose names begin ``test_an_old_copy`` in
``tests/sync/test_apply_run.py`` pin this.

The details follow. Phase ``FETCH`` notes each file it fetches whole into staging
(``Store.note_fetched``). Before anything moves, :func:`judge` says, of each
pending ``FETCH`` the run has noted, whether a file backs its note:

- its staged copy (:func:`~geotech_extract.sync.fetch.staged`, which tests the
  length) has the noted SHA-256; each staged copy is read once a call;
- or, with no staged copy, the file at the fetch's target is a regular file of
  the noted length and SHA-256 that was moved in before a stop. It was not if
  the place is still to be emptied: if a pending archive or rename of the plan
  takes a file from it and that move is not made. A move is made if its target
  holds a file other than its source's (a move cut between its link and its
  unlink is not made) and, for a rename, if the move that empties its own
  target is made too, and so on along the chain. So an old copy of the noted
  bytes (a file whose time changed at the source and not its bytes, or one
  document uploaded under a second id) is never taken for the file fetched.

A chain ends. The fetch's target is the target of no other action, and no two
actions of a plan share a target (the engine's look refuses a plan where they
do), so following the moves from the fetch's target never comes back to a
place; a place met twice, and a path the engine refuses, are left to the
engine's look, which refuses that plan before any move.

Nothing is changed: the caller forgets a note not backed, with its event.
"""

import hashlib
import os
import stat
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from geotech_extract.fileio import lstat_or_none
from geotech_extract.sync import folder, model
from geotech_extract.sync.apply import archive_place
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Fetched, Run


def regular(path: Path) -> os.stat_result | None:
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
    state = lstat_or_none(path)
    return state if state is not None and stat.S_ISREG(state.st_mode) else None


def digest(path: Path) -> tuple[int, str] | None:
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
    if regular(path) is None:
        return None
    sha256, length = hashlib.sha256(), 0
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
        while chunk := handle.read(1 << 20):
            sha256.update(chunk)
            length += len(chunk)
    return length, sha256.hexdigest()


class _Chains:
    """The pending moves of a plan that take a file from a place, and their chains.

    Parameters
    ----------
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    plan : Sequence[Action]
        Its actions, the seq of each its place from 1.
    pending : Collection[int]
        The seqs not done.
    """

    def __init__(
        self,
        run: Run,
        layout: SourceLayout,
        plan: Sequence[Action],
        pending: Collection[int],
    ) -> None:
        """Index the pending archives and renames by the place they take a file from.

        Parameters
        ----------
        run : Run
            The run.
        layout : SourceLayout
            The source's folders.
        plan : Sequence[Action]
            Its actions, the seq of each its place from 1.
        pending : Collection[int]
            The seqs not done.
        """
        self.run, self.root, self.plan = run, layout.root, plan
        self.takes: dict[str, int] = {}
        for seq in pending:
            action = plan[seq - 1]
            if action.kind in (model.ARCHIVE, model.RENAME) and action.source:
                self.takes[action.source] = seq

    def found(self, note: Fetched, staged: Path | None, target: str) -> str | None:
        """Say what was found where a fetch's note is not backed by a file.

        Parameters
        ----------
        note : Fetched
            The note.
        staged : Path or None
            Its staged copy, of the noted length; None if it has none.
        target : str
            The fetch's place in the mirror.

        Returns
        -------
        str or None
            What was found, in lengths and hashes; None if the note is backed.
        """
        noted = f"{note.bytes} bytes of SHA-256 {note.sha256}"
        if staged is not None:
            got = digest(staged)
            if got == (note.bytes, note.sha256):
                return None
            found = "it cannot be read" if got is None else f"SHA-256 {got[1]}"
            return f"its staged copy is of the noted length, but {found}, not {noted}"
        got = digest(folder.resolve(self.root, target))
        if got is None:
            return "no staged copy is there, nor a regular file at its place"
        if got != (note.bytes, note.sha256):
            return (
                f"no staged copy is there, and the file at its place is {got[0]}"
                f" bytes of SHA-256 {got[1]}, not {noted}"
            )
        if self.emptied(target, set()):
            return None
        return (
            "no staged copy is there, and the file at its place, of the noted bytes,"
            f" is an old copy that the moves from action {self.takes[target]} on"
            " are still to take away"
        )

    def emptied(self, place: str, seen: set[str]) -> bool:
        """Tell whether the chain of pending moves that empties a filled place is made.

        Parameters
        ----------
        place : str
            The place; a file is there.
        seen : set[str]
            The places of the chain judged so far; this one is added.

        Returns
        -------
        bool
            True if no pending move takes a file from it; else whether that
            move is made: its target holds a file other than the place's, and,
            for a rename, the chain that empties its target is made. True too
            for a place met twice or a path the engine refuses: its look
            judges those.
        """
        seq = self.takes.get(place)
        if seq is None or place in seen:
            return True
        seen.add(place)
        move = self.plan[seq - 1]
        try:
            there = move.target or ""
            if move.kind == model.ARCHIVE:
                there = archive_place(self.run, place)
            source = os.lstat(folder.resolve(self.root, place))
            target = os.lstat(folder.resolve(self.root, there))
        except SyncStop:
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False
        if os.path.samestat(source, target):
            return False
        return move.kind == model.ARCHIVE or self.emptied(there, seen)


def judge(
    run: Run,
    layout: SourceLayout,
    plan: Sequence[Action],
    pending: Collection[int],
    notes: Mapping[tuple[int, str], Fetched],
    staged: Mapping[int, Path],
) -> dict[int, str | None]:
    """Judge whether a file backs the note of each pending fetch the run noted.

    Parameters
    ----------
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.
    plan : Sequence[Action]
        The run's actions, the seq of each its place from 1.
    pending : Collection[int]
        The seqs not done.
    notes : Mapping[tuple[int, str], Fetched]
        The run's notes, by record and file id.
    staged : Mapping[int, Path]
        The staged copy of each noted fetch that has one, by seq
        (:func:`~geotech_extract.sync.fetch.staged`).

    Returns
    -------
    dict[int, str or None]
        By seq of each pending ``FETCH`` with a note, by ascending seq: None
        if a file backs it, else what was found.
    """
    chains = _Chains(run, layout, plan, pending)
    judged: dict[int, str | None] = {}
    for seq in sorted(pending):
        action = plan[seq - 1]
        note = notes.get((action.record_id, action.file_id or ""))
        if action.kind == model.FETCH and note is not None and action.target:
            judged[seq] = chains.found(note, staged.get(seq), action.target)
    return judged
