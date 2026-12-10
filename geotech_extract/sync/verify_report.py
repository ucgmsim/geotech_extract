"""The report of ``gex sync verify``, and the one line of a call, for a person to read.

:func:`verify_report` is the report of a verify (a run of kind ``verify``):
written into its folder, ``state/runs/<verify>/report.txt``, at the end of
every call (the pass done, or the call ended by ``--records``) and at a
stop. In this order:

1. the head: the verify, when it began and of which types, and ``ended as
   done``, ``is unfinished`` or ``stopped: <words>``; and what the next
   ``gex sync verify`` does with it (takes it up, or, once it is ended,
   begins a new pass);
2. the counts of the whole pass, over all its calls, from its events,
   counted by the store, each record and each file once, a file by what was
   last found of it (:func:`counts`):
   the records checked and those whose links the API did not give
   (``fetch.EVENT_NO_LINKS``); the held files gone through, by what was
   found (the events of :mod:`~geotech_extract.sync.check`): the same as
   their blobs, uploads as they were passed by, differing and marked to
   fetch, and not had (no link, no blob, our copy missing);
3. every event of the verify but those of :data:`EVENT_RECORD_CHECKED`,
   ``check.EVENT_SAME`` and ``check.EVENT_UPLOAD`` (one a record, one a file:
   counted, not listed), read as a stream; and the log's name.

:func:`write_end` writes it at the end of a call and gives the call's one
line; :func:`write_stopped`, at a stop.

Where it sits in a run: ``sync/verify.py`` calls :func:`write_end` and
:func:`write_stopped`, and :func:`counts` to say how far a verify is; it
hands :func:`write_stopped` to ``common.abandon_run`` for ``--abandon``.
This file reads the verify's events from the store, and uses the pieces of
a report in ``sync/common.py``. When you would change it: to add a part or
a line to the report of a verify.

Be careful: ``sync/verify.py`` finds where a pass stands by the last record
of the event :data:`EVENT_RECORD_CHECKED`, so never rename its kind
(section 8 of ``docs/how-the-sync-works.md``). The report is stored, for a
person to read. The tests are in ``tests/sync/test_verify.py``.
"""

import logging
from dataclasses import dataclass

from geotech_extract.sync import check, common, fetch, model
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Run
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

EVENT_RECORD_CHECKED = "record checked"
"""The kind of the event of a record a verify is done with: its links asked for
and its held files to check checked. Counted, not listed; the highest record of
these events is the one a verify taken up goes on after."""
_COUNTED_ONLY = (EVENT_RECORD_CHECKED, check.EVENT_SAME, check.EVENT_UPLOAD)
"""The kinds of event a verify's report counts and does not list."""
_OF_FILES = (
    check.EVENT_SAME,
    check.EVENT_UPLOAD,
    check.EVENT_DIFFERS,
    check.EVENT_NO_LINK,
    check.EVENT_NO_BLOB,
    check.EVENT_COPY_MISSING,
)
"""The kinds of event of a held file gone through."""
_OF_RECORDS = (EVENT_RECORD_CHECKED, fetch.EVENT_NO_LINKS, *_OF_FILES)
"""The kinds of event of a record a verify went through, wholly or in part."""


@dataclass(frozen=True)
class Counts:
    """What a verify found, counted from its events: each record, each file once.

    A file counts for what was last found of it: one not had, then checked
    by a later call, counts as checked alone.

    Attributes
    ----------
    records : int
        The records checked: those an event of the verify is about, of a
        record or of one of its files (a record cut by a stop after its
        files were gone through has no :data:`EVENT_RECORD_CHECKED`).
    no_links : int
        The records whose links the API did not give.
    same : int
        The held files found the same as their blobs.
    uploads : int
        The uploads as they were, passed by.
    differs : int
        The held files that differ, marked to fetch.
    no_link : int
        The held files the API gave no link for.
    no_blob : int
        The held files whose blob the file store did not give.
    missing : int
        The held files whose copy is not a regular file at its place, or
        cannot be read.
    """

    records: int
    no_links: int
    same: int
    uploads: int
    differs: int
    no_link: int
    no_blob: int
    missing: int

    @property
    def not_had(self) -> int:
        """Count the held files with no verdict.

        Returns
        -------
        int
            Those with no link, no blob, or no copy.
        """
        return self.no_link + self.no_blob + self.missing

    @property
    def files(self) -> int:
        """Count the held files gone through.

        Returns
        -------
        int
            Those gone through, a verdict found or not.
        """
        return self.same + self.uploads + self.differs + self.not_had

    def line(self) -> str:
        """Say what was found of the held files, and what is left, in a clause of a line.

        Returns
        -------
        str
            ``<n> held files: <n> the same, <n> uploads passed by, <n>
            marked to fetch by the next gex sync run; left unchecked: <n>
            held files not had, and those of <n> records whose links were not
            had``: what is left unchecked is the files not had and the files
            of those records.
        """
        return (
            f"{common.counted(self.files, 'held file')}: {self.same} the same,"
            f" {common.counted(self.uploads, 'upload')} passed by,"
            f" {self.differs} marked to fetch by the next {model.RUN_COMMAND};"
            f" left unchecked: {common.counted(self.not_had, 'held file')} not"
            f" had, and those of {common.counted(self.no_links, 'record')} whose"
            " links were not had"
        )


def counts(store: Store, run_id: int) -> Counts:
    """Count what a verify found, from its events, counted by the store.

    Each record is counted once of each kind: a record asked for again after
    a stop is one record. Each file of a record is counted once, for the
    kind of its last event of a held file gone through
    (``Store.last_kinds_of_files``): a file not had twice is one file not
    had, and one not had and then checked (a stop for an outage of the file
    store, then the record asked for again) is checked alone. Nothing is
    held but the counts.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The verify.

    Returns
    -------
    Counts
        The counts, over every call of the verify.

    Raises
    ------
    StoreError
        If the store cannot be read.
    """
    tally = {kind: once for kind, (_, once) in store.event_counts(run_id).items()}
    files = store.last_kinds_of_files(run_id, _OF_FILES)
    return Counts(
        records=store.records_of_events(run_id, _OF_RECORDS),
        no_links=tally.get(fetch.EVENT_NO_LINKS, 0),
        same=files.get(check.EVENT_SAME, 0),
        uploads=files.get(check.EVENT_UPLOAD, 0),
        differs=files.get(check.EVENT_DIFFERS, 0),
        no_link=files.get(check.EVENT_NO_LINK, 0),
        no_blob=files.get(check.EVENT_NO_BLOB, 0),
        missing=files.get(check.EVENT_COPY_MISSING, 0),
    )


def _head(store: Store, run: Run, stopped: str | None) -> list[str]:
    """Say what the verify is, how it stands, and what the next one does.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The verify, at ``FETCH`` or ``DONE``.
    stopped : str or None
        Why it stopped; None for a verify done or unfinished.

    Returns
    -------
    list[str]
        The lines of the head.
    """
    begun = (
        f"gex sync verify: verify {run.name} of {common.SOURCE}, begun"
        f" {run.started_at}, of the records of the types"
        f" {common.named_types(run.types)},"
    )
    if run.phase == model.DONE:
        return common.wrapped(
            f"{begun} ended as done: each listed record of those types that held"
            " a file never checked was asked for its links, in order of id, and"
            " each such file checked against its blob where it could be had. A"
            f" file not had stays unchecked: the next {model.VERIFY_COMMAND}"
            " begins a new pass, which asks for it again."
        )
    last = store.last_record_of(run.run_id, EVENT_RECORD_CHECKED)
    goes_on = f"The next {model.VERIFY_COMMAND} takes it up, whatever its age," + (
        " from the first record."
        if last is None
        else f" and goes on after the last record checked, record {last}."
    )
    goes_on += f" A {model.RUN_COMMAND} does not wait for it."
    if stopped is not None:
        if store.current_phase(run) is None:
            goes_on = f"It is ended: the next {model.VERIFY_COMMAND} begins a new pass."
        else:
            goes_on = f"It is left unfinished. {goes_on}"
        return common.wrapped(f"{begun} stopped: {stopped}") + common.wrapped(goes_on)
    return common.wrapped(
        f"{begun} is unfinished: the call that wrote this report asked for the"
        f" records it was given (--records). {goes_on}"
    )


def _count_lines(found: Counts) -> list[str]:
    """Say what the pass found, in counts.

    Parameters
    ----------
    found : Counts
        What it found.

    Returns
    -------
    list[str]
        The lines of the counts.
    """
    lines = common.wrapped(
        f"Records checked: {found.records}, each asked for its links (counted,"
        f" not listed); {found.no_links} whose links the API did not give."
    )
    lines += common.wrapped(
        f"Held files gone through: {found.files}, each checked against its blob"
        " but a copy missing or not of the length the store has."
    )
    differing = f"differing, marked to fetch by the next {model.RUN_COMMAND}"
    not_had = (
        f"no link {found.no_link}, no blob {found.no_blob}, our copy missing"
        f" {found.missing}"
    )
    for words in (
        f"the same as their blobs: {found.same} (counted, not listed)",
        f"uploads as they were, passed by: {found.uploads} (counted, not listed)",
        f"{differing}: {found.differs}",
        f"not had: {found.not_had} ({not_had})",
    ):
        lines += common.wrapped(words, "  ")
    return lines


def verify_report(
    store: Store, run: Run, *, stopped: str | None, found: Counts | None = None
) -> str:
    """Write the report of a verify: done, unfinished or stopped.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The verify, at ``FETCH`` (unfinished or stopped) or ``DONE``.
    stopped : str or None
        Why it stopped (the error's kind and words); None for a verify done
        or unfinished.
    found : Counts or None
        What it found, if the caller has counted it (:func:`counts`); else
        it is counted here.

    Returns
    -------
    str
        The report, its parts in the module's order.

    Raises
    ------
    StoreError
        If the store cannot be read.
    """
    if found is None:
        found = counts(store, run.run_id)
    lines = _head(store, run, stopped)
    lines += ["", *_count_lines(found)]
    lines += common.event_lines(store, run.run_id, counted_only=_COUNTED_ONLY)
    lines += ["", f"The verify's log is {common.LOG_FILE} beside this report."]
    return "\n".join(lines) + "\n"


def write_end(store: Store, run: Run, layout: SourceLayout, *, asked: int) -> str:
    """Write the report of a verify at the end of a call, and say what it did in one line.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The verify: at ``DONE`` if its pass is done (it is ended as done
        right after), else unfinished.
    layout : SourceLayout
        The source's folders.
    asked : int
        How many records the call asked for.

    Returns
    -------
    str
        ``verify <name> ended as done: <n> records checked, <what was
        found>``, or ``verify <name> is unfinished: <n> records checked in
        this call, the last record <id>; ...``; then ``; the types of its
        records: <types>; the report is <path>``.

    Raises
    ------
    StoreError
        If the store cannot be read.
    OSError
        If the report cannot be written.
    """
    found = counts(store, run.run_id)
    folder = layout.run_dir(run.name)
    common.write_report(folder, verify_report(store, run, stopped=None, found=found))
    if run.phase == model.DONE:
        line = (
            f"verify {run.name} ended as done:"
            f" {common.counted(found.records, 'record')} checked, {found.line()}"
        )
    else:
        last = store.last_record_of(run.run_id, EVENT_RECORD_CHECKED)
        line = (
            f"verify {run.name} is unfinished: {common.counted(asked, 'record')}"
            f" checked in this call, the last record {last}; the next"
            f" {model.VERIFY_COMMAND} goes on after it. So far"
            f" {common.counted(found.records, 'record')} checked, {found.line()}"
        )
    line += f"; the types of its records: {common.named_types(run.types)}"
    _log.info("%s", line)
    return f"{line}; the report is {folder / common.REPORT_FILE}"


def write_stopped(
    store: Store, run: Run, layout: SourceLayout, *, stopped: str
) -> None:
    """Write the report of a verify that stopped, in place of its report, or log why not.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The verify, unfinished.
    layout : SourceLayout
        The source's folders.
    stopped : str
        Why it stopped.
    """
    common.try_write_report(
        _log,
        layout.run_dir(run.name),
        lambda: verify_report(store, run, stopped=stopped),
        f"verify {run.name}",
    )
