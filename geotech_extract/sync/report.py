"""The reports of ``gex sync run``: the file ``report.txt``, for a person to read.

Each run has a folder, and its report ``report.txt`` is written there, beside
``plan.tsv`` and ``run.log``. A *call* is one ``gex sync run`` command; a run
can take several calls, and its report is written again at each.
``sync/run.py`` calls this module at each phase and when a run stops, and
``common.abandon_run`` calls :func:`write_stopped` for a run abandoned by
hand. When each function is called:

- :func:`plan_report`: in phase ``PLAN``, when the plan is made
  (``run.py::_Running._plan``). Its text is the whole report of a plan-only
  run (``plan only``, and nothing in the mirror changed), and that of a run
  cut off at its plan (under way at ``PLAN``).
- :func:`write_under_way`: at the start of every call but a plan-only one,
  and when the run begins each phase of carrying its plan out (``FETCH``,
  ``APPLY``, ``CATALOG``). So a run cut off leaves a report that says where.
- :func:`write_stopped`: when a run stops (a plan-only run too), and when
  it is abandoned by hand.
- :func:`write_done`: when a run ends as done.
- :func:`planned_line`: for the one line of a plan-only run.

The report of a run that carries its plan out: :func:`write_under_way` and
:func:`write_stopped` get its text from :func:`run_report`; :func:`write_done`
uses the same class, ``_Report``. The parts of that text come in this order,
each only if the run got that far:

1. the head: the run, when it began, and ``ended as done``, ``is under way
   at phase <phase>`` or ``stopped in phase <phase>: <words>``; for a run
   done, what it did not do (files not fetched, records held back whole,
   other actions held back); and what the next ``gex sync run`` does, by the
   rule of :mod:`~geotech_extract.sync.take_up`;
2. the counts of the listing (from ``COMPARE`` on);
3. the plan's summary, with how many of its actions are carried out and
   how many not (from ``PLAN`` on, once the plan is written);
4. the safeguards: none tripped, or those that ``--allow-large-plan`` let
   through (past ``PLAN``; a run that they stopped names them in its head);
5. ``What left NZGD``: the records no longer listed, first missed, that
   answer but are not listed, refused but not listed while the key is
   accepted (``common.unlisted``), that left the configured types, and that
   are listed again; each file archived as no longer listed, flagged
   deleted, or of a record no longer listed, with its record, its id and
   its place in the archive (or where it still is); the archive's manifest;
6. ``Fetched``, ``Not fetched`` (each, and why) and ``Checked against the
   file store`` (from ``FETCH`` on);
7. ``The catalog`` (a run done);
8. the run's events, but those of a held file found the same as its blob,
   which are only counted; and the name of the run's log.

What a run fetched is counted from the store's notes (the table
``staged``) and its actions, never from events: a stop between a file's
move into staging and its event leaves no event. The events say why a file
was not fetched, what a check found, and what the safeguards let through.

In a report, *passed by* means one of two things. A record passed by is
skipped, after it stopped an earlier call (``sync/stops.py``). An upload as
it was, passed by, is a copy that the check of held files checked and kept,
rather than marking it to fetch (``check.EVENT_UPLOAD``; not with
``gex sync verify --replace-uploads``).

When you would change it: to add a part or a line to the report.

Be careful: ``report.txt`` is stored, and people read it after a stop.
The recipe ``docs/tasks/recover-a-stopped-sync.md`` finds the reports of runs
by their first words, ``gex sync run``, and ``tests/sync/test_report.py`` and
``tests/sync/test_run_whole.py`` match its words. A failure to write the
report of a run under way or stopped is only logged
(``common.try_write_report``), so that it never hides the stop. A failure to
write the plan's report, or the report of a run done, stops the run.
"""

import dataclasses
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from geotech_extract.sync import (
    apply,
    apply_run,
    check,
    common,
    compare,
    fetch,
    model,
    take_up,
)
from geotech_extract.sync import plan as sync_plan
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Fetched, Run
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

_ORDER = (*model.WORKING_PHASES, model.DONE)
"""The phases a run goes through, in order, and the end of one done."""
_LEFT = (
    compare.NO_LONGER_LISTED,
    compare.FLAGGED_DELETED,
    compare.RECORD_NO_LONGER_LISTED,
)
"""The reasons of an archive of a file that left NZGD."""
_WHY_NOT_FETCHED = (fetch.EVENT_NOT_FETCHED, apply_run.EVENT_FETCH_LOST)
"""The kinds of event that say why one file was not fetched."""
_WHY_RECORD = (fetch.EVENT_NO_LINKS, apply_run.EVENT_RECORD_LEFT)
"""The kinds of event that say why no file of a record was fetched."""
# The words of the head that step 3 of "When status cannot tell", in section 1
# of docs/tasks/recover-a-stopped-sync.md, has a person look for: never broken
# over two lines.
_DONE = "ended as done"
_UNDER_WAY = "is under way at phase"
_STOPPED = "stopped in phase"
SEARCHED = (_DONE, _UNDER_WAY, _STOPPED)
"""The words of the head that a recipe has a person search for: no stop holds them."""
_REFUSED = "Records refused but not listed, the key accepted"
"""The heading of the known records the listing lacked that NZGD refuses when
asked for directly while it accepts the key."""


def plan_report(
    store: Store,
    current: Run,
    actions: Sequence[Action],
    limits: sync_plan.Limits,
    found: Sequence[str],
    *,
    listed_of_type: Mapping[str, int],
    allow_large_plan: bool,
    plan_only: bool,
) -> str:
    """Make the text of the report of a run at its plan, for a person to read.

    It writes no file: ``common.write_plan_and_report`` writes the text.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The run.
    actions : Sequence[Action]
        Its plan.
    limits : sync_plan.Limits
        The limits of the safeguards.
    found : Sequence[str]
        The safeguards the plan trips, one line each (the code calls them
        findings: ``plan.findings``).
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.
    allow_large_plan : bool
        Whether ``--allow-large-plan`` was given.
    plan_only : bool
        Whether ``--plan-only`` was given: the head says ``plan only`` and
        that nothing in the mirror was changed; else that the run is under
        way at its plan, which it carries out next, as a run cut off there
        leaves it.

    Returns
    -------
    str
        The report: the run, the counts (of each configured type too), the
        plan's summary, the safeguards, the records no longer listed, first
        missed, and refused but not listed while the key is accepted, and the
        run's events.
    """
    run_id = current.run_id
    begun = f"run {current.name} of {common.SOURCE}, begun {current.started_at}"
    lines = common.wrapped(
        f"gex sync run, plan only: {begun}. Nothing in the mirror was changed."
        if plan_only
        else f"gex sync run: {begun}, is under way at phase {model.PLAN}: its plan"
        " is written, and it carries it out next unless a safeguard stops it. If"
        f" no {model.RUN_COMMAND} is running now, the run was cut off (a crash, a"
        f" kill, a closed terminal): {take_up.what_next(model.PLAN)}",
        whole=[f"{_UNDER_WAY} {model.PLAN}"],
    )
    lines += [""]
    lines += common.count_lines(store, run_id, listed_of_type)
    lines += ["", f"The plan ({common.PLAN_FILE} beside this report):"]
    lines += [f"  {line}" for line in sync_plan.summary(actions)]
    lines += [""]
    if found:
        lines += common.wrapped(
            f"Safeguards: {len(found)} tripped. A run that carries out its plan"
            " stops at such a plan, and gex sync run --allow-large-plan, given to"
            f" the next call within {take_up.HOURS} hours of the run's start,"
            " carries the plan it wrote out; a plan-only run is not stopped, and"
            " its plan is not carried out: a run without --plan-only makes its own."
        )
        for finding in found:
            lines += common.wrapped(f"this plan would be stopped: {finding}", "  ")
    else:
        lines += ["Safeguards: none is tripped."]
    lines += common.wrapped(
        f"Limits (source.sync): max_archived_files {limits.max_archived_files},"
        f" max_records_gone {limits.max_records_gone}, max_fetched_files"
        f" {limits.max_fetched_files}.",
        "  ",
    )
    if allow_large_plan and plan_only:
        lines += common.wrapped(
            "--allow-large-plan was given; with --plan-only it changes nothing."
        )
    lines += [""]
    lines += common.wrapped(
        "Known records that the listing lacked and that NZGD did not give when"
        " asked for: those lacked by a run before too are no longer listed (a"
        " run that carries out its plan takes their folders to the archive);"
        " the others are first missed."
    )
    for title, reason in (
        ("Records no longer listed", compare.RECORD_NO_LONGER_LISTED),
        ("Records first missed", compare.RECORD_FIRST_MISSED),
    ):
        lines += common.id_lines(
            title,
            [
                action.record_id
                for action in actions
                if action.kind == model.MARK and action.reason == reason
            ],
        )
    lines += common.wrapped(
        "Known records that the listing lacked and that NZGD refused when asked"
        " for, while it answers the count (the key accepted): they are kept as"
        " known, their files as they are, and trip no safeguard."
    )
    lines += common.id_lines(_REFUSED, common.unlisted(store, run_id)[1])
    lines += common.event_lines(store, run_id)
    lines += ["", f"The run's log is {common.LOG_FILE} beside this report."]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Tally:
    """What a run's plan has had done, and what not, counted from the store.

    Attributes
    ----------
    fetched : int
        The files fetched and moved into the mirror: the fetches done, each
        noted in the table ``staged``.
    archived : int
        The archives done.
    renamed : int
        The renames done.
    not_fetched : int
        The fetches not done.
    held_back : int
        The records held back whole (``apply_run.EVENT_RECORD_LEFT``).
    others : int
        The other actions not done, of records not held back whole.
    """

    fetched: int
    archived: int
    renamed: int
    not_fetched: int
    held_back: int
    others: int

    def not_done(self) -> str:
        """Say what was not done, for a person.

        Returns
        -------
        str
            ``1 file not fetched, 1 record held back whole, 2 other actions
            held back``, each part only if it is not 0; empty if all was
            done.
        """
        parts = []
        if self.not_fetched:
            parts.append(f"{common.counted(self.not_fetched, 'file')} not fetched")
        if self.held_back:
            parts.append(f"{common.counted(self.held_back, 'record')} held back whole")
        if self.others:
            parts.append(f"{common.counted(self.others, 'other action')} held back")
        return ", ".join(parts)


def tally(store: Store, run: Run) -> Tally:
    """Count what a run's plan has had done, and what not.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run.

    Returns
    -------
    Tally
        The counts.
    """
    run_id = run.run_id
    return _tally_of(
        store.actions(run_id),
        {seq for seq, _ in store.pending_actions(run_id)},
        store.fetched(run_id),
        store.events(run_id, (apply_run.EVENT_RECORD_LEFT,)),
    )


def _tally_of(
    actions: Sequence[Action],
    pending: Collection[int],
    notes: Mapping[tuple[int, str], Fetched],
    events: Sequence[tuple[str, str, int | None, str | None, str]],
) -> Tally:
    """Count what a run's plan has had done, and what not, from what was read.

    Parameters
    ----------
    actions : Sequence[Action]
        The run's plan.
    pending : Collection[int]
        The seqs of its actions not done.
    notes : Mapping[tuple[int, str], Fetched]
        Its notes of files fetched (``Store.fetched``).
    events : Sequence[tuple[str, str, int or None, str or None, str]]
        Its events, of every kind or of those that hold a record back.

    Returns
    -------
    Tally
        The counts.
    """
    # Each event is (when, kind, record, file, words); _ stands for a field
    # not used. Below, sum() of tests that are True or False counts the True.
    held_back = {
        record_id
        for _, kind, record_id, _, _ in events
        if kind == apply_run.EVENT_RECORD_LEFT and record_id is not None
    }
    done = [action for seq, action in enumerate(actions, 1) if seq not in pending]
    waiting = [action for seq, action in enumerate(actions, 1) if seq in pending]
    return Tally(
        fetched=sum(
            action.kind == model.FETCH
            and (action.record_id, action.file_id or "") in notes
            for action in done
        ),
        archived=sum(action.kind == model.ARCHIVE for action in done),
        renamed=sum(action.kind == model.RENAME for action in done),
        not_fetched=sum(action.kind == model.FETCH for action in waiting),
        held_back=len(held_back),
        others=sum(
            action.kind != model.FETCH and action.record_id not in held_back
            for action in waiting
        ),
    )


def _reached(run: Run, phase: str) -> bool:
    """Tell whether a run got to a phase.

    Parameters
    ----------
    run : Run
        The run, at the phase it stopped in, or ``DONE``.
    phase : str
        A working phase.

    Returns
    -------
    bool
        True if the run is at that phase or a later one.
    """
    return _ORDER.index(run.phase) >= _ORDER.index(phase)


def _about(record_id: int, file_id: str | None) -> str:
    """Name a record's file, or an entry of its folder the store does not know.

    Parameters
    ----------
    record_id : int
        The record.
    file_id : str or None
        The file's id; None for an entry the store does not know.

    Returns
    -------
    str
        ``record <record>, file <id>``, or ``record <record>, an entry the
        store does not know``.
    """
    if file_id is None:
        return f"record {record_id}, an entry the store does not know"
    return f"record {record_id}, file {file_id}"


class _Report:
    """The report of a run that carries its plan out, part by part.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run, at the phase it stopped in or is under way at, or ``DONE``.
    layout : SourceLayout
        The source's folders.
    stopped : str or None
        Why it stopped; None for a run done or under way.
    """

    def __init__(
        self, store: Store, run: Run, layout: SourceLayout, stopped: str | None
    ) -> None:
        """Read what the report needs of the run.

        Parameters
        ----------
        store : Store
            The sync's store.
        run : Run
            The run, at the phase it stopped in or is under way at, or
            ``DONE``.
        layout : SourceLayout
            The source's folders.
        stopped : str or None
            Why it stopped; None for a run done or under way.
        """
        self.store, self.run, self.layout, self.stopped = store, run, layout, stopped
        self.done = run.phase == model.DONE
        run_id = run.run_id
        self.actions = store.actions(run_id)
        self.pending = {seq for seq, _ in store.pending_actions(run_id)}
        self.events = store.events(run_id)
        self.notes = store.fetched(run_id)
        self.tally = _tally_of(self.actions, self.pending, self.notes, self.events)
        self.plan_made = _reached(run, model.FETCH) or (
            run.phase == model.PLAN
            and (layout.run_dir(run.name) / common.PLAN_FILE).is_file()
        )

    def of_kind(self, *kinds: str) -> list[tuple[int | None, str | None, str]]:
        """Give the run's events of some kinds.

        Parameters
        ----------
        *kinds : str
            The kinds.

        Returns
        -------
        list[tuple[int or None, str or None, str]]
            The record, file and words of each, in the order they were added.
        """
        return [
            (record_id, file_id, words)
            for _, kind, record_id, file_id, words in self.events
            if kind in kinds
        ]

    def text(self) -> str:
        """Make the text of the report.

        Returns
        -------
        str
            The report, its parts in the module's order.
        """
        lines = self.head()
        if _reached(self.run, model.COMPARE):
            listed = common.listed_of_type(self.store, self.run.run_id, self.run.types)
            lines += ["", *common.count_lines(self.store, self.run.run_id, listed)]
        if self.plan_made:
            lines += self.plan()
        if _reached(self.run, model.FETCH):
            lines += self.safeguards()
        if self.plan_made:
            lines += self.what_left()
        if _reached(self.run, model.FETCH):
            lines += self.fetched() + self.not_fetched() + self.checked()
        if self.done:
            rows = sum(1 for _ in self.store.known_records())
            lines += [""]
            lines += common.wrapped(
                f"The catalog: {common.counted(rows, 'record')}, in"
                f" {self.layout.catalog}."
            )
        lines += common.event_lines(
            self.store, self.run.run_id, counted_only=(check.EVENT_SAME,)
        )
        lines += ["", f"The run's log is {common.LOG_FILE} beside this report."]
        return "\n".join(lines) + "\n"

    def head(self) -> list[str]:
        """Say what the run is, how it ended, and what the next run does.

        Returns
        -------
        list[str]
            The lines of the head.
        """
        run, next_run = self.run, f"The next {model.RUN_COMMAND}"
        begun = (
            f"gex sync run: run {run.name} of {common.SOURCE}, begun {run.started_at},"
        )
        if self.done:
            lines = common.wrapped(f"{begun} ended as done.", whole=[_DONE])
            not_done = self.tally.not_done()
            if not_done:
                return lines + common.wrapped(
                    f"Not done: {not_done}. {next_run} lists the source again"
                    " and plans them again."
                )
            return lines + common.wrapped(f"{next_run} lists the source again.")
        if self.stopped is None:
            return common.wrapped(
                f"{begun} is under way at phase {run.phase}. If no"
                f" {model.RUN_COMMAND} is running now, the run was cut off (a crash,"
                f" a kill, a closed terminal): {take_up.what_next(run.phase)}",
                whole=[f"{_UNDER_WAY} {run.phase}"],
            )
        lines = common.wrapped(
            f"{begun} stopped in phase {run.phase}: {self.stopped}",
            whole=[f"{_STOPPED} {run.phase}"],
        )
        # current_phase gives None when the store has ended the run: a run
        # whose listing is in doubt, or one abandoned by hand.
        if self.store.current_phase(run) is None:
            return lines + common.wrapped(
                f"The run is ended: {next_run} begins a new run, which lists the"
                " source again."
            )
        return lines + common.wrapped(
            f"The run is left unfinished at phase {run.phase}: {take_up.what_next(run.phase)}"
        )

    def plan(self) -> list[str]:
        """Sum up the plan, with what of it is done.

        Returns
        -------
        list[str]
            The lines of the plan's part.
        """
        lines = ["", f"The plan ({common.PLAN_FILE} beside this report):"]
        lines += [f"  {line}" for line in sync_plan.summary(self.actions)]
        done, waiting = len(self.actions) - len(self.pending), len(self.pending)
        if self.done:
            words = f"{done} carried out; {waiting} held back, left for the next run."
        else:
            words = f"{done} carried out so far; {waiting} not yet."
        return lines + common.wrapped(words, "  ")

    def safeguards(self) -> list[str]:
        """Say which safeguards the plan tripped, let through.

        Returns
        -------
        list[str]
            The lines of the safeguards' part.
        """
        let = list(
            dict.fromkeys(w for _, _, w in self.of_kind(common.EVENT_LET_THROUGH))
        )
        if not let:
            return ["", "Safeguards: none was tripped."]
        lines = [
            "",
            *common.wrapped(
                f"Safeguards: {len(let)} tripped, let through by --allow-large-plan:"
            ),
        ]
        for finding in let:
            lines += common.wrapped(finding, "  ")
        return lines

    def what_left(self) -> list[str]:
        """Name the records and the files that left NZGD, and those that came back.

        Returns
        -------
        list[str]
            The lines of ``What left NZGD``.
        """
        marked: dict[str, list[int]] = {}
        for action in self.actions:
            if action.kind == model.MARK:
                marked.setdefault(action.reason, []).append(action.record_id)
        answering, refused = common.unlisted(self.store, self.run.run_id)
        left_types = sorted(
            {a.record_id for a in self.actions if a.reason == compare.RECORD_LEFT_TYPES}
        )
        lines = ["", "What left NZGD:"]
        for title, ids in (
            (
                "Records no longer listed",
                marked.get(compare.RECORD_NO_LONGER_LISTED, []),
            ),
            ("Records first missed", marked.get(compare.RECORD_FIRST_MISSED, [])),
            ("Records that answer but are not listed", answering),
            (_REFUSED, refused),
            ("Records that left the configured types", left_types),
            ("Records listed again", marked.get(compare.RECORD_LISTED_AGAIN, [])),
        ):
            lines += common.id_lines(title, ids)
        gone = [
            (seq, action)
            for seq, action in enumerate(self.actions, 1)
            if action.kind == model.ARCHIVE and action.reason in _LEFT
        ]
        title = "Files archived as no longer listed or flagged deleted"
        lines += [f"{title} ({len(gone)}):" if gone else f"{title}: none."]
        for seq, action in gone:
            source = action.source or ""
            where = (
                f"not archived, still at {source}"
                if seq in self.pending
                else apply.archive_place(self.run, source)
            )
            about = _about(action.record_id, action.file_id)
            lines += common.wrapped(f"{about}, {action.reason}: {where}", "  ")
        manifest = self.layout.archive_dir(self.run.name) / apply.MANIFEST
        if manifest.is_file():
            return lines + common.wrapped(f"The archive's manifest: {manifest}")
        return lines + ["The archive: nothing was archived by this run."]

    def fetched(self) -> list[str]:
        """Count the files fetched, from the store's notes.

        Returns
        -------
        list[str]
            The lines of ``Fetched``.
        """
        notes = self.notes
        size = sum(note.bytes for note in notes.values())
        return [
            "",
            *common.wrapped(
                f"Fetched: {common.counted(len(notes), 'file')},"
                f" {common.bytes_words(size)} (as the store notes them);"
                f" {self.tally.fetched} moved into the mirror."
            ),
        ]

    def not_fetched(self) -> list[str]:
        """List each file to fetch that is not, and why.

        Returns
        -------
        list[str]
            The lines of ``Not fetched``.
        """
        waiting = [
            action
            for seq, action in enumerate(self.actions, 1)
            if action.kind == model.FETCH and seq in self.pending
        ]
        if not waiting:
            return ["Not fetched: none."]
        of_file = {
            (record_id, file_id): words
            for record_id, file_id, words in self.of_kind(*_WHY_NOT_FETCHED)
        }
        of_record = {
            record_id: words
            for record_id, file_id, words in self.of_kind(*_WHY_RECORD)
            if file_id is None
        }
        notes = self.notes
        lines = [f"Not fetched ({len(waiting)}):"]
        for action in waiting:
            key = (action.record_id, action.file_id)
            if key in of_file:
                why = of_file[key]
            elif action.record_id in of_record:
                why = of_record[action.record_id]
            elif self.stopped is not None:
                why = "not yet: the run stopped before"
            elif not self.done:
                why = "not yet"
            elif (action.record_id, action.file_id or "") in notes:
                why = "fetched, and held back with a move it waits on"
            else:
                why = "held back with a move it waits on"
            about = _about(action.record_id, action.file_id)
            lines += common.wrapped(f"{about} ({action.target}): {why}", "  ")
        return lines

    def checked(self) -> list[str]:
        """Count the held files checked against the file store, and list the others.

        Returns
        -------
        list[str]
            The lines of ``Checked against the file store``.
        """
        same = len(self.of_kind(check.EVENT_SAME))
        uploads = self.of_kind(check.EVENT_UPLOAD)
        differ = self.of_kind(check.EVENT_DIFFERS)
        alike = (
            "1 held file the same as its blob"
            if same == 1
            else f"{same} held files the same as their blobs"
        )
        lines = [
            "",
            *common.wrapped(
                f"Checked against the file store: {alike} (counted, not listed);"
                f" {common.counted(len(uploads), 'upload')}"
                f" as {'it was' if len(uploads) == 1 else 'they were'}, passed by;"
                f" {len(differ)} differing, marked to fetch by the next run."
            ),
        ]
        for title, found in (
            ("Uploads as they were, passed by", uploads),
            ("Differing, marked to fetch by the next run", differ),
        ):
            if found:
                lines += [f"{title} ({len(found)}):"]
                for record_id, file_id, words in found:
                    # These events are always about a record: "or 0" only
                    # tells the type checker that the id is a number.
                    about = _about(record_id or 0, file_id)
                    lines += common.wrapped(f"{about}: {words}", "  ")
        return lines


def run_report(
    store: Store, run: Run, layout: SourceLayout, *, stopped: str | None
) -> str:
    """Make the text of the report of a run that carries its plan out.

    The run is done, under way or stopped.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run, at the phase it stopped in or is under way at, or at
        ``DONE``.
    layout : SourceLayout
        The source's folders.
    stopped : str or None
        Why it stopped (the error's kind and words); None for a run done or
        under way.

    Returns
    -------
    str
        The report, its parts in the module's order.

    Raises
    ------
    StoreError
        If the store cannot be read.
    """
    return _Report(store, run, layout, stopped).text()


def write_stopped(
    store: Store, run: Run, layout: SourceLayout, *, stopped: str
) -> None:
    """Write the report of a run that stopped, in place of its report, or log why not.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run, at the phase it stopped in.
    layout : SourceLayout
        The source's folders.
    stopped : str
        Why it stopped.
    """
    common.try_write_report(
        _log,
        layout.run_dir(run.name),
        lambda: run_report(store, run, layout, stopped=stopped),
        f"run {run.name}",
    )


def write_under_way(store: Store, run: Run, layout: SourceLayout) -> None:
    """Write the report of a run under way, in place of its report, or log why not.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run, at the phase it begins.
    layout : SourceLayout
        The source's folders.
    """
    common.try_write_report(
        _log,
        layout.run_dir(run.name),
        lambda: run_report(store, run, layout, stopped=None),
        f"run {run.name}",
    )


def write_done(store: Store, run: Run, layout: SourceLayout) -> str:
    """Write the report of a run done, and say what it did in one line.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run, its catalog written: it is ended as done right after.
    layout : SourceLayout
        The source's folders.

    Returns
    -------
    str
        ``run <name>: <n> files fetched, <n> archived, <n> renamed``, then
        ``; not done, for the next run: <what>`` if anything was not done,
        then ``; the report is <path>``.

    Raises
    ------
    StoreError
        If the store cannot be read.
    OSError
        If the report cannot be written.
    """
    done = dataclasses.replace(run, phase=model.DONE)
    folder = layout.run_dir(run.name)
    written = _Report(store, done, layout, None)
    common.write_report(folder, written.text())
    counts = written.tally
    line = (
        f"run {run.name}: {common.counted(counts.fetched, 'file')} fetched,"
        f" {counts.archived} archived, {counts.renamed} renamed"
    )
    if counts.not_done():
        line += f"; not done, for the next run: {counts.not_done()}"
    _log.info("%s", line)
    return f"{line}; the report is {folder / common.REPORT_FILE}"


def planned_line(layout: SourceLayout, run: Run, actions: int) -> str:
    """Say in one line what a plan-only run made.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    run : Run
        The run, ended as planned.
    actions : int
        How many actions its plan has.

    Returns
    -------
    str
        ``run <name>: a plan of <n> actions in <plan>; the report is
        <report>``.
    """
    _log.info("run %s planned %s", run.name, common.counted(actions, "action"))
    folder = layout.run_dir(run.name)
    return (
        f"run {run.name}: a plan of {common.counted(actions, 'action')} in"
        f" {folder / common.PLAN_FILE}; the report is {folder / common.REPORT_FILE}"
    )
