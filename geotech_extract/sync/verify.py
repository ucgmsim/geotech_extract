"""``gex sync verify``: each held file never checked, checked against its blob.

Some files of the mirror were there before the sync, and were never checked
against the copy that NZGD's file store serves. ``gex sync verify`` goes
through the records that hold such files, asks the file store what each
file is (its length, and for most files its MD5), and notes what it found.
A file that differs is only marked: the next ``gex sync run`` takes our copy
to the archive and fetches the file again. A verify moves no file.

Where it sits in a run: ``cli.py::sync_verify_command`` calls
:func:`verify`, or :func:`abandon` for ``--abandon``. A verify is a run of
its own kind, ``verify``, with its own folder under ``state/runs/``. It
holds the sync's lock alone (``locks.hold``), and uses what it shares with
``gex sync run`` (``sync/common.py``): the checks of the configuration, the
key, the client of the API and the record of a stop. For each record it
asks for the links (``record_links.Links``), checks each file
(``check.check_held``), and applies the rule of ``sync/stops.py``; its
report is written by ``sync/verify_report.py``.

When you would change it: when the pass over the records must go in another
way. How one file is judged is in ``sync/check.py``, not here.

Be careful: a verify asks NZGD, as a run does: never give it without the word
of the person you work for (rule 1 of ``AGENTS.md``). It is refused while a run
has not ended; a run is never refused because of a verify. The words of its
refusals are headings of the recipe ``docs/tasks/recover-a-stopped-sync.md``.
The tests are in ``tests/sync/test_verify.py``.

The details follow. A file adopted into the mirror from a folder held before
the sync (by the command gex sync baseline, which an earlier version had and
this one has not) was never checked against the blob NZGD's file store serves
for it (its ``checked_at`` is NULL); a file the sync fetched was checked as
it came. :func:`verify` makes one pass over the records that hold such a
file, asking the API for each record's links and the file store for each
such file's blob (a ``HEAD``), and notes what it found by
:func:`~geotech_extract.sync.check.check_held`: the same (the file's
``checked_at`` and ETag), an upload as it was (passed by, noted), or a file
that differs, which is only *marked* to fetch: the next ``gex sync run``
takes its copy to the archive and fetches the file anew. A verify changes no
file of the mirror, the archive or staging.

**A call.** The configuration is checked as for a run (the source must be
``nzgd``, with ``source.root`` and ``source.types``); with no store, nothing
is held and the call is refused, nothing made. The source's lock is held
exclusively for the whole call, and the store opened. A verify is refused,
nothing asked, while a run of kind ``run`` or ``baseline`` has not ended,
at any phase (``common.refuse_while_another_waits``); a ``gex sync run`` does
not wait for a verify. The run of kind ``verify`` that has not ended is
taken up, whatever its age, with the event ``taken up`` (``--replace-uploads``
then holds from where the pass stands), but only under the types it began
with: under others it is refused, nothing asked and no key read, in one line
that names its types, how far it is and the two ways on (:func:`abandon`, or
the command given from a workspace of its types). Else one is begun, by
``Store.begin_run``, with the configured types. The key is read from
``NZGD_API_KEY``, and the verify set to phase ``FETCH`` (a verify lists
nothing). A stop from there on is noted as below.

**Abandoning** (:func:`abandon`, ``--abandon``, alone): the verify that has
not ended is ended as stopped, its note and its event
``common.ABANDONED_BY_HAND``, under the source's lock, with no key read and
no request; what it marked to fetch stays marked, and the next verify begins
a new pass. A verify moves nothing, so it can be abandoned at any point.

**The pass**, in ascending id, over the records ``Store.records_to_check``
gives (``LISTED``, of the verify's types, holding a file ``HELD`` never
checked or, with ``replace_uploads``, passed by as an upload: checked,
without an ETag), after the highest record of the verify's events
:data:`EVENT_RECORD_CHECKED`. They are read :data:`RECORDS_AT_A_TIME` at a
time: a pass over all NZGD holds no more in memory at its end than at its
start. For each record, its files to check are read; then its links are
asked for (``NzgdApi.files``, through the limiter: at most 250 requests to
the API in any 300 s, counted in the store); not had (``NotFound``,
``UnexpectedAnswer``): ``fetch.EVENT_NO_LINKS``, and its files stay
unchecked, for the next pass; else each file is checked
(``check.check_held``), a link the file store refuses being renewed by
asking for the record's links again (``record_links.EVENT_RENEWED``, by
``record_links.Links``). Then the event :data:`EVENT_RECORD_CHECKED`. What a
record or a file cannot give is an event, and the pass goes on. A request to
the file store is not counted by the limiter.

``records`` (``--records N``) ends the call once N records were asked for in
it: the verify stays unfinished, and the next call goes on after the last
record checked. When no record is left, the report of a verify done is
written, then the verify is ended as ``DONE``.

**A stop** (the client's: the key refused, the rate limit, ten failures in a
row, of the API or of the file store; a link to a host that is not of the
file store's form; a signal; the store) leaves the verify
unfinished: an event ``stopped`` says why, where the store can still be
written (``common.note_stop``), its report says so, and the exception goes
on to the caller. A stop in the middle of a record has that record asked for
again by the next call, but not its files already checked. A record stops a
verify so once (:func:`~geotech_extract.sync.stops.once`) for the tenth
failure in a row alone (``errors.FailuresInARow``): met at a record that
stopped an earlier call, it passes the record by (``fetch.EVENT_NO_LINKS``,
or ``check.EVENT_NO_BLOB`` for the file and each file after it), the record
gets its :data:`EVENT_RECORD_CHECKED`, and the pass goes on; its files stay
unchecked, for the next pass. Every other stop stops each call that meets
it, no record passed by.

**What is written**: the report
(:func:`~geotech_extract.sync.verify_report.verify_report`) and the log (the
records of level INFO and above of the sync's loggers, redacted) in
``state/runs/<verify>/``; one line on standard output. No signed link is in
any of them, nor in the store: it lives in a
:class:`~geotech_extract.sync.links.SignedLink`, read only to make a request.
"""

import dataclasses
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

import geotech_extract
from geotech_extract.config import RunConfig
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sync import (
    check,
    common,
    events,
    fetch,
    model,
    record_links,
    stops,
    verify_report,
)
from geotech_extract.sync.blobs import Blobs
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.layout import (
    SourceLayout,
    configured_types,
    refuse_others,
    source_layout,
)
from geotech_extract.sync.model import KnownFile, Run
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import Transport
from geotech_extract.sync.verify_report import EVENT_RECORD_CHECKED
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

RECORDS_AT_A_TIME = 1000
"""How many records a pass reads from the store at a time."""
ABANDON_COMMAND = f"{model.VERIFY_COMMAND} --abandon"
"""The command that ends the verify that has not ended."""
_NOTHING_TO_ABANDON = (
    f"no verify is unfinished: {ABANDON_COMMAND} ends the verify that has not"
    " ended, and none waits; nothing was asked, and no run was changed"
)


def verify(
    workspace: Workspace,
    config: RunConfig,
    *,
    records: int | None,
    replace_uploads: bool,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Check each held file never checked against its blob, in one pass over the records.

    The steps are those of the module's docstring. One line on standard
    output names the verify, whether it ended as done or is unfinished
    (after which record), what the pass found so far, and the report.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    records : int or None
        End the call once this many records were asked for in it; None to
        go on until none is left.
    replace_uploads : bool
        Check again each file passed by as an upload as it was, and mark to
        fetch each upload as it was, as a file that differs is.
    transport : Transport or None
        What sends the requests, to the API and to the file store; the
        standard library's HTTPS client if None.
    clock : Callable[[], float]
        The time, in seconds since the epoch: for the verify's times and the
        rate limit.
    sleep : Callable[[float], None]
        Sleeps a number of seconds: for the rate limit and the clients' waits.

    Raises
    ------
    ValueError
        If ``records`` is below 1. Nothing is read.
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        If there is no store (nothing is made), a run or a baseline has not
        ended, or the verify not ended is of other types than those
        configured (nothing is asked), the key holds a character a request
        header cannot carry (nothing is asked, no verify begun), or the
        verify must stop (the API refuses the key, the client stops).
    LockHeldError
        If another holds the source's lock. Nothing is asked.
    MissingSecretError
        If ``NZGD_API_KEY`` is not set. Nothing is asked, and no verify
        begun or taken up.
    StoreError
        If the store cannot be opened or refuses a write.
    OSError
        If the report or the log cannot be written.
    """
    if records is not None and records < 1:
        raise ValueError(f"--records must be at least 1, not {records}")
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    refuse_others(layout)
    types = tuple(sorted(set(configured_types(config))))
    if not layout.store.is_file():
        raise SyncStop(
            f"there is no sync store at {layout.store}: no file is held, and there"
            f" is nothing to verify; {model.RUN_COMMAND} makes it. Nothing was asked"
            " or made"
        )
    command = f"{model.VERIFY_COMMAND} {workspace.root}"
    with (
        hold(layout.lock, shared=False, holder=command),
        Store(layout.store) as store,
    ):
        common.refuse_while_another_waits(store, model.KIND_VERIFY)
        unfinished = store.unfinished_run(model.KIND_VERIFY)
        if unfinished is not None and unfinished.types != types:
            raise SyncStop(_of_other_types(store, unfinished, types))
        key = common.read_key(layout, transport)
        now = common.clock_text(clock)
        current = unfinished or store.begin_run(
            model.KIND_VERIFY, geotech_extract.__version__, now(), types=types
        )
        carrier = transport if transport is not None else common.default_transport()
        verifying = _Verifying(
            api=common.make_client(store, key, carrier, clock, sleep),
            blobs=Blobs(carrier, sleep=sleep),
            store=store,
            run=current,
            layout=layout,
            replace_uploads=replace_uploads,
            now=now,
            taken_up=unfinished is not None,
        )
        run_dir = common.run_folder(layout, current.name)
        with common.run_log(run_dir / common.LOG_FILE):
            _log.info(
                "verify %s of %s, by gex %s: the held files never checked%s of the"
                " records of the types %s%s",
                current.name,
                common.SOURCE,
                geotech_extract.__version__,
                ", and the uploads passed by," if replace_uploads else "",
                common.named_types(current.types),
                ""
                if records is None
                else f", at most {common.counted(records, 'record')} in this call",
            )
            line = verifying.carry_out(records)
    say(line)


def _of_other_types(store: Store, unfinished: Run, types: tuple[str, ...]) -> str:
    """Say why a verify of other types than those configured is not taken up.

    Parameters
    ----------
    store : Store
        The sync's store.
    unfinished : Run
        The verify that has not ended.
    types : tuple[str, ...]
        The configured types of record, sorted, each once.

    Returns
    -------
    str
        The words: the verify, its types, how far it is, and the two ways
        on.
    """
    checked = verify_report.counts(store, unfinished.run_id).records
    last = store.last_record_of(unfinished.run_id, EVENT_RECORD_CHECKED)
    return (
        f"verify {unfinished.name}, begun {unfinished.started_at}, checks the"
        f" records of the types {common.named_types(unfinished.types)} and is"
        f" unfinished: {common.counted(checked, 'record')} checked so far, the"
        f" last record {'none yet' if last is None else last}. The configured"
        f" types are {common.named_types(types)}: it is not taken up under"
        f" them, and nothing was asked. {ABANDON_COMMAND} ends it (what it"
        f" marked to fetch stays marked), and the next {model.VERIFY_COMMAND}"
        f" begins a pass of the configured types; or {model.VERIFY_COMMAND},"
        " given from a workspace of the types"
        f" {common.named_types(unfinished.types)}, goes on with it"
    )


def abandon(
    workspace: Workspace,
    config: RunConfig,
    *,
    others: bool,
    clock: Callable[[], float] = time.time,
) -> None:
    """End the verify that has not ended, as stopped: what it marked stays marked.

    Under the source's lock, with no key read and no request: the verify is
    ended as ``STOPPED``, its note and the kind of an event
    ``common.ABANDONED_BY_HAND``; its report says so, and its log; one line
    on standard output says how far it got. Nothing it marked to fetch is
    unmarked: the next ``gex sync run`` fetches it. The next
    ``gex sync verify`` begins a new pass, with the configured types.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    others : bool
        Whether ``--records`` or ``--replace-uploads`` was given beside
        ``--abandon``.
    clock : Callable[[], float]
        The time, in seconds since the epoch.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        If another flag is given, there is no store (nothing is made), or no
        verify is unfinished: in one line, nothing asked and no run changed.
    LockHeldError
        If another holds the source's lock.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    refuse_others(layout)
    configured_types(config)  # A configuration without types is refused.
    if others:
        raise SyncStop(
            "--abandon is given alone: it ends the verify that has not ended,"
            " and --records and --replace-uploads are for a verify that goes on;"
            " nothing was asked, and no run was changed"
        )
    if not layout.store.is_file():
        raise SyncStop(_NOTHING_TO_ABANDON)
    with (
        hold(layout.lock, shared=False, holder=f"{ABANDON_COMMAND} {workspace.root}"),
        Store(layout.store) as store,
    ):
        unfinished = store.unfinished_run(model.KIND_VERIFY)
        if unfinished is None:
            raise SyncStop(_NOTHING_TO_ABANDON)
        name = unfinished.name
        checked = verify_report.counts(store, unfinished.run_id).records
        words = (
            f"the verify was abandoned by {ABANDON_COMMAND}: it is ended as"
            " stopped; what it marked to fetch stays marked, and the next"
            f" {model.VERIFY_COMMAND} begins a new pass"
        )
        common.abandon_run(
            store,
            layout,
            unfinished,
            words,
            clock,
            log=_log,
            write_stopped=verify_report.write_stopped,
        )
    say(
        f"verify {name} abandoned: it is ended as stopped, after"
        f" {common.counted(checked, 'record')} checked; what it marked to fetch"
        f" stays marked, and the next {model.VERIFY_COMMAND} begins a new pass"
    )


@dataclass
class _Verifying:
    """A verify on its way through its pass.

    Attributes
    ----------
    api : NzgdApi
        The API.
    blobs : Blobs
        The file store.
    store : Store
        The sync's store.
    run : Run
        The verify, at phase ``FETCH``.
    layout : SourceLayout
        The source's folders.
    replace_uploads : bool
        Whether the uploads passed by are checked again, and an upload as it
        was marked to fetch.
    now : Callable[[], str]
        The time, in UTC.
    taken_up : bool
        Whether the verify was begun by an earlier call.
    """

    api: NzgdApi
    blobs: Blobs
    store: Store
    run: Run
    layout: SourceLayout
    replace_uploads: bool
    now: Callable[[], str]
    taken_up: bool

    def carry_out(self, records: int | None) -> str:
        """Take the verify up, make as much of the pass as the call is given, report.

        Parameters
        ----------
        records : int or None
            How many records the call asks for at most; None for all that
            are left.

        Returns
        -------
        str
            The one line that says what was done.

        Raises
        ------
        BaseException
            Whatever stops the verify: it is left unfinished, an event of
            kind ``stopped`` says why, where the store can still be written,
            and its report says so.
        """
        try:
            self._take_up()
            asked, done = self._pass(records)
            run = self.run
            if not done:
                return verify_report.write_end(
                    self.store, run, self.layout, asked=asked
                )
            # The report of the verify done is written before it ends, so that a
            # verify done never keeps another: a stop between the two leaves it
            # unfinished, with no record left, to be ended by the next call.
            ended = dataclasses.replace(run, phase=model.DONE)
            line = verify_report.write_end(self.store, ended, self.layout, asked=asked)
            self.store.end_run(run.run_id, model.DONE, self.now())
        except BaseException as error:
            if common.run_ended(self.store, self.run):
                raise  # Ended as done, its report written: no stop to note.
            run = self.run
            common.note_stop(
                self.store,
                run,
                run.phase,
                error,
                self.now,
                command=model.VERIFY_COMMAND,
            )
            verify_report.write_stopped(
                self.store, run, self.layout, stopped=common.stop_words(error)
            )
            raise
        return line

    def _take_up(self) -> None:
        """Set the verify to phase ``FETCH``, noting its take-up if it was begun before.

        A verify begun by an earlier call is taken up whatever its age,
        with the event ``taken up`` (its types are those configured: a
        verify of others is refused before).
        """
        run, at = self.run, self.now()
        if self.taken_up:
            last = self.store.last_record_of(run.run_id, EVENT_RECORD_CHECKED)
            words = f"at phase {run.phase}, " + (
                "before its first record" if last is None else f"after record {last}"
            )
            self.store.add_event(run.run_id, common.EVENT_TAKEN_UP, words, now=at)
        if run.phase != model.FETCH:
            self.store.set_phase(run.run_id, model.FETCH)
            self.run = dataclasses.replace(run, phase=model.FETCH)

    def _pass(self, records: int | None) -> tuple[int, bool]:
        """Check the records left, in ascending id, read a batch at a time.

        Parameters
        ----------
        records : int or None
            How many records the call asks for at most; None for all.

        Returns
        -------
        tuple[int, bool]
            How many records the call asked for, and whether none is left.
        """
        after = self.store.last_record_of(self.run.run_id, EVENT_RECORD_CHECKED) or 0
        asked = 0
        while True:
            room = RECORDS_AT_A_TIME
            if records is not None:
                room = min(room, records - asked)
            # With no room left, one record is looked for: whether any is left.
            found = self.store.records_to_check(
                self.run.types,
                after=after,
                uploads=self.replace_uploads,
                limit=room or 1,
            )
            if not found:
                return asked, True
            if not room:
                return asked, False
            for record_id in found:
                self._record(record_id)
                asked += 1
                after = record_id
            _log.info(
                "verify %s: %s checked in this call, the last record %d",
                self.run.name,
                common.counted(asked, "record"),
                after,
            )

    def _record(self, record_id: int) -> None:
        """Ask for a record's links, check its held files to check, and note it done.

        Parameters
        ----------
        record_id : int
            The record.
        """
        to_check = [
            known for known in self.store.known_files(record_id) if self._due(known)
        ]
        if not to_check:
            # The store gives only records with a file to check; were it to
            # give another, nothing is asked for it.
            words = "no held file to check: nothing asked"
        else:
            try:
                words = self._check(record_id, to_check)
            except stops.PassedBy:
                words = f"{stops.PASSED_BY}; its held files stay unchecked"
        self.note(EVENT_RECORD_CHECKED, words, record_id)

    def _check(self, record_id: int, to_check: list[KnownFile]) -> str:
        """Ask for a record's links, and check its held files to check.

        Parameters
        ----------
        record_id : int
            The record.
        to_check : list[KnownFile]
            Its files to check.

        Returns
        -------
        str
            The words of the record's :data:`EVENT_RECORD_CHECKED`.

        Raises
        ------
        PassedBy
            If the site stops the call at the record, which stopped an
            earlier call of the verify (``stops.once``).
        """
        run_id = self.run.run_id
        with stops.once(
            self.store, run_id, record_id, self.now, kind=fetch.EVENT_NO_LINKS
        ):
            try:
                links = record_links.Links(self.api, record_id, self.note)
            except (NotFound, UnexpectedAnswer) as error:
                self.note(fetch.EVENT_NO_LINKS, str(error), record_id)
                return "its links were not had: its held files stay unchecked"
        for index, known in enumerate(to_check):
            try:
                with stops.once(
                    self.store,
                    run_id,
                    record_id,
                    self.now,
                    kind=check.EVENT_NO_BLOB,
                    file_id=known.file_id,
                ):
                    check.check_held(
                        self.store,
                        run_id,
                        self.blobs,
                        self.layout,
                        known,
                        links.link(known.file_id),
                        links.renewal(known.file_id),
                        self.now,
                        replace_uploads=self.replace_uploads,
                    )
            except stops.PassedBy:
                stops.rest(
                    self.store,
                    run_id,
                    record_id,
                    self.now,
                    kind=check.EVENT_NO_BLOB,
                    file_ids=[later.file_id for later in to_check[index + 1 :]],
                )
                raise
        return (
            f"its links asked for, {common.counted(len(to_check), 'held file')} checked"
        )

    def _due(self, known: KnownFile) -> bool:
        """Tell whether a file of a record is one to check.

        Parameters
        ----------
        known : KnownFile
            The file.

        Returns
        -------
        bool
            True if it is ``HELD`` and never checked or, with
            ``replace_uploads``, passed by as an upload (checked, without an
            ETag): the rule of ``Store.records_to_check``.
        """
        return known.status == model.HELD and (
            known.checked_at is None or (self.replace_uploads and known.etag is None)
        )

    def note(
        self, kind: str, words: str, record_id: int, file_id: str | None = None
    ) -> None:
        """Note an event of the verify, about a record and perhaps one of its files.

        Parameters
        ----------
        kind : str
            Its kind.
        words : str
            What happened.
        record_id : int
            The record.
        file_id : str or None
            The file, if it is about one.
        """
        events.note_event(
            _log,
            self.store,
            self.run.run_id,
            kind,
            words,
            self.now,
            record_id=record_id,
            file_id=file_id,
            quiet=kind == EVENT_RECORD_CHECKED,
        )
