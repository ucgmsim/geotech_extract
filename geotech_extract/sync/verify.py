"""``gex sync verify``: each held file never checked, checked against its blob.

A file a baseline adopted into the mirror was never checked against the
blob NZGD's file store serves for it (its ``checked_at`` is NULL); a file
the sync fetched was checked as it came. :func:`verify` makes one pass over
the records that hold such a file, asking the API for each record's links
and the file store for each such file's blob (a ``HEAD``), and notes what
it found by :func:`~geotech_extract.sync.check.check_held`: the same (the
file's ``checked_at`` and ETag), an upload as it was (passed by, noted), or
a file that differs, which is only *marked* to fetch: the next ``gex sync
run`` takes its copy to the archive and fetches the file anew. A verify
changes no file of the mirror, the archive or staging.

**A call.** The configuration is checked as for a run (the source must be
``nzgd``, with ``source.root`` and ``source.types``); with no store, nothing
is held and the call is refused, nothing made. The source's lock is held
exclusively for the whole call, and the store opened. A verify is refused,
nothing asked, while a run of kind ``run`` or ``baseline`` has not ended,
at any phase (``common.refuse_while_another_waits``); a ``gex sync run`` does
not wait for a verify. The key is read from ``NZGD_API_KEY``. The run of kind
``verify`` that has not ended is taken up, whatever its age, with the types
it began with and the event ``taken up``; else one is begun, by
``Store.begin_run``, with the configured types, and set to phase ``FETCH``
(a verify lists nothing).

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
asking for the record's links again (``fetch.EVENT_RENEWED``). Then the
event :data:`EVENT_RECORD_CHECKED`. What a record or a file cannot give is
an event, and the pass goes on. A request to the file store is not counted
by the limiter.

``records`` (``--records N``) ends the call once N records were asked for in
it: the verify stays unfinished, and the next call goes on after the last
record checked. When no record is left, the report of a verify done is
written, then the verify is ended as ``DONE``.

**A stop** (the client's: the key refused, the rate limit, ten failures in a
row, of the API or of the file store; a signal; the store) leaves the verify
unfinished: an event ``stopped`` says why, where the store can still be
written (``common.note_stop``), its report says so, and the exception goes
on to the caller. A stop in the middle of a record has that record asked for
again by the next call, but not its files already checked.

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
from geotech_extract.sync import check, common, fetch, model, times, verify_report
from geotech_extract.sync.blobs import Blobs, Renew
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.links import SignedLink
from geotech_extract.sync.model import KnownFile, Run
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Transport
from geotech_extract.sync.verify_report import EVENT_RECORD_CHECKED
from geotech_extract.workspace import Workspace

__all__ = ["EVENT_RECORD_CHECKED", "RECORDS_AT_A_TIME", "verify"]
"""The command, how many records it reads at a time, and the kind of its event of
a record (kept in :mod:`~geotech_extract.sync.verify_report`, which counts it)."""

_log = logging.getLogger(__name__)

RECORDS_AT_A_TIME = 1000
"""How many records a pass reads from the store at a time."""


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
        ended (nothing is asked), the key holds a character a request header
        cannot carry (nothing is asked, no verify begun), or the verify must
        stop (the API refuses the key, the client stops).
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
    types = tuple(sorted(set(configured_types(config))))
    if not layout.store.is_file():
        raise SyncStop(
            f"there is no sync store at {layout.store}: no file is held, and there"
            f" is nothing to verify; {common.RUN_COMMAND} or"
            f" {common.BASELINE_COMMAND} makes it. Nothing was asked or made"
        )
    command = f"{common.VERIFY_COMMAND} {workspace.root}"
    with (
        hold(layout.lock, shared=False, holder=command),
        Store(layout.store) as store,
    ):
        common.refuse_while_another_waits(store, model.KIND_VERIFY)
        key = common.read_key()

        def now() -> str:
            """Tell the time, in UTC.

            Returns
            -------
            str
                The clock's time, ``YYYY-MM-DDTHH:MM:SSZ``.
            """
            return times.utc_text(clock())

        current, warning = _current(store, now(), types)
        carrier = transport if transport is not None else common.default_transport()
        verifying = _Verifying(
            api=common.make_client(store, key, carrier, clock, sleep),
            blobs=Blobs(carrier, sleep=sleep),
            store=store,
            run=current,
            layout=layout,
            replace_uploads=replace_uploads,
            now=now,
        )
        run_dir = layout.run_dir(current.name)
        run_dir.mkdir(parents=True, exist_ok=True)
        with common.run_log(run_dir / common.LOG_FILE):
            if warning is not None:
                _log.warning("%s", warning)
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


def _current(store: Store, at: str, types: tuple[str, ...]) -> tuple[Run, str | None]:
    """Take up the verify not ended, at phase ``FETCH``, or begin one.

    Parameters
    ----------
    store : Store
        The sync's store.
    at : str
        The time, in UTC.
    types : tuple[str, ...]
        The configured types of record, sorted, each once.

    Returns
    -------
    tuple[Run, str or None]
        The verify not ended, whatever its age and its types, with the event
        ``taken up``; else a new one, begun with ``types``. And a warning for
        the verify's log, if the one taken up checks other types than those
        configured now; else None.

    Raises
    ------
    StoreError
        If the store refuses a write.
    """
    unfinished = store.unfinished_run(model.KIND_VERIFY)
    if unfinished is None:
        begun = store.begin_run(
            model.KIND_VERIFY, geotech_extract.__version__, at, types=types
        )
        store.set_phase(begun.run_id, model.FETCH)
        return dataclasses.replace(begun, phase=model.FETCH), None
    last = store.last_record_of(unfinished.run_id, EVENT_RECORD_CHECKED)
    words = f"at phase {unfinished.phase}, " + (
        "before its first record" if last is None else f"after record {last}"
    )
    warning = None
    if unfinished.types != types:
        differ = (
            "it checks the records of the types"
            f" {common.named_types(unfinished.types)}, as when it began; the"
            f" configured types are now {common.named_types(types)}, which the"
            " next verify checks"
        )
        words += f"; {differ}"
        warning = (
            f"verify {unfinished.name}, begun at {unfinished.started_at}, is taken"
            f" up: {differ}"
        )
    store.add_event(unfinished.run_id, common.EVENT_TAKEN_UP, words, now=at)
    if unfinished.phase != model.FETCH:
        store.set_phase(unfinished.run_id, model.FETCH)
    return dataclasses.replace(unfinished, phase=model.FETCH), warning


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
    """

    api: NzgdApi
    blobs: Blobs
    store: Store
    run: Run
    layout: SourceLayout
    replace_uploads: bool
    now: Callable[[], str]

    def carry_out(self, records: int | None) -> str:
        """Make the pass, or as much of it as the call is given, and write the report.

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
        run = self.run
        try:
            asked, done = self._pass(records)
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
            if self._ended():
                raise  # Ended as done, its report written: no stop to note.
            common.note_stop(
                self.store,
                run,
                run.phase,
                error,
                self.now,
                command=common.VERIFY_COMMAND,
            )
            detail = str(error)
            verify_report.write_stopped(
                self.store,
                run,
                self.layout,
                stopped=type(error).__name__ + (f": {detail}" if detail else ""),
            )
            raise
        return line

    def _ended(self) -> bool:
        """Tell whether the verify has ended, as far as the store can say.

        Returns
        -------
        bool
            True if it is no longer the unfinished verify; False if it is,
            or the store cannot be read.
        """
        try:
            unfinished = self.store.unfinished_run(model.KIND_VERIFY)
        except StoreError:
            return False
        return unfinished is None or unfinished.run_id != self.run.run_id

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
            self.note(
                EVENT_RECORD_CHECKED, "no held file to check: nothing asked", record_id
            )
            return
        try:
            links = _Links(self, record_id)
        except (NotFound, UnexpectedAnswer) as error:
            self.note(fetch.EVENT_NO_LINKS, str(error), record_id)
            self.note(
                EVENT_RECORD_CHECKED,
                "its links were not had: its held files stay unchecked",
                record_id,
            )
            return
        for known in to_check:
            check.check_held(
                self.store,
                self.run.run_id,
                self.blobs,
                self.layout,
                known,
                links.link(known.file_id),
                links.renewal(known.file_id),
                self.now,
                replace_uploads=self.replace_uploads,
            )
        self.note(
            EVENT_RECORD_CHECKED,
            f"its links asked for, {common.counted(len(to_check), 'held file')}"
            " checked",
            record_id,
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
        about = (
            f"record {record_id}"
            if file_id is None
            else check.about(record_id, file_id)
        )
        level = logging.DEBUG if kind == EVENT_RECORD_CHECKED else logging.INFO
        _log.log(level, "%s: %s: %s", about, kind, words)
        self.store.add_event(
            self.run.run_id,
            kind,
            words,
            record_id=record_id,
            file_id=file_id,
            now=self.now(),
        )


class _Links:
    """A record's links, as the API last gave them; asked for again when one is refused.

    The same rule as phase ``FETCH``'s (``sync/fetch.py``), with its events.

    Parameters
    ----------
    verifying : _Verifying
        The verify, whose API asks and whose events note.
    record_id : int
        The record.
    """

    def __init__(self, verifying: _Verifying, record_id: int) -> None:
        """Ask for the record's links.

        Parameters
        ----------
        verifying : _Verifying
            The verify, whose API asks and whose events note.
        record_id : int
            The record.

        Raises
        ------
        NotFound
            If the API answers 404.
        UnexpectedAnswer
            If its answer is not one of a record's files.
        SyncStop
            If the client stops the verify.
        """
        self._verifying = verifying
        self._record_id = record_id
        self._links = self._ask()

    def _ask(self) -> dict[str, SignedLink]:
        """Ask the API for the record's links.

        Returns
        -------
        dict[str, SignedLink]
            The link of each of its files, by id.
        """
        return {
            linked.file_id: linked.link
            for linked in self._verifying.api.files(self._record_id)
        }

    def link(self, file_id: str) -> SignedLink | None:
        """Give a file's link, as last given.

        Parameters
        ----------
        file_id : str
            The file.

        Returns
        -------
        SignedLink or None
            Its link; None if the last answer gave none.
        """
        return self._links.get(file_id)

    def renewal(self, file_id: str) -> Renew:
        """Make what renews a file's link, after the file store refused it.

        Parameters
        ----------
        file_id : str
            The file.

        Returns
        -------
        Renew
            Asks for the record's links again, notes ``fetch.EVENT_RENEWED``,
            and gives the file's new link: None if the API did not give the
            links (``NotFound``, ``UnexpectedAnswer``) or gave none for it.
            The new answer serves the record's other files too.
        """

        def renew() -> SignedLink | None:
            """Ask for the record's links again, and give the file's.

            Returns
            -------
            SignedLink or None
                Its new link, if any.
            """
            words = "asked again after a refused link"
            try:
                self._links = self._ask()
            except (NotFound, UnexpectedAnswer) as error:
                words = f"{words}, and not had: {error}"
                self._verifying.note(
                    fetch.EVENT_RENEWED, words, self._record_id, file_id
                )
                return None
            self._verifying.note(fetch.EVENT_RENEWED, words, self._record_id, file_id)
            return self._links.get(file_id)

        return renew
