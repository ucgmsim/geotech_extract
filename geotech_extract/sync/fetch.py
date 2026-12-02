"""Phase ``FETCH`` of a run: each file to fetch put whole into staging, and noted.

A run at phase ``FETCH`` has its plan final (the run's command sets the
phases; nothing here changes a phase or the plan). :func:`fetch_all` fetches
the file of each pending ``FETCH`` of the plan into its place in staging,
``staging/<record>/<name>``
(:func:`~geotech_extract.sync.folder.staged_place` of the action's target),
where phase ``APPLY`` finds it and moves it into the mirror.

**A staged copy** (:func:`staged`, the one test of it in the package): a
pending ``FETCH`` the run has noted (``Store.note_fetched``) whose place in
staging holds a regular file of the noted length, in folders ``staging`` and
``staging/<record>`` that are folders themselves (a symbolic link is not
followed, at any of the three names).

**The sweep** (:func:`sweep`), at the start of a call of the run's command:
every file and symbolic link under ``staging/`` (a link removed, never
followed) that is not a staged copy is removed, then every folder left
empty under it. Staging is scratch: a stale ``.part``, a copy whose note
was lost, anything a person left there.

**A record** (:func:`fetch_all`), for each record with a pending ``FETCH``,
by id:

1. A ``FETCH`` with a staged copy is not fetched again; one noted without
   one is forgotten (``Store.forget_fetched``) and fetched again. A record
   whose every pending ``FETCH`` has its staged copy is not asked for.
2. Its links are asked for (``NzgdApi.files``, through the limiter). Not
   had (``NotFound``, ``UnexpectedAnswer``): :data:`EVENT_NO_LINKS`, with
   why, and the next record; its files stay to fetch.
3. Each ``FETCH`` not staged, by its place in the plan: without a link,
   :data:`EVENT_NOT_FETCHED` (``no link``); else its blob is downloaded to
   its place in staging with :data:`PART` added (``Blobs.download``). A link
   the file store refuses is renewed by asking for the record's links again
   (through the limiter, :data:`EVENT_RENEWED`): the new answer serves the
   record's files after it too; not had, the file is not fetched. A blob not
   had (``BlobError``): :data:`EVENT_NOT_FETCHED` with its words, and the
   next file; a ``.part`` it leaves waits for the next call's sweep. Had
   whole: the store notes it FIRST, then it is moved to its place in
   staging (``fileio.move_new``), then :data:`EVENT_FETCHED`; a stop between
   the note and the move costs that one file one more download (the next
   call finds the note without its copy). A blob of length 0 is an empty
   file, and :data:`EVENT_EMPTY` too if the run's listing gives it a size
   above 0. Something already at the place (left by hand, where no sweep
   ran): :data:`EVENT_NOT_FETCHED`, nothing written over.
4. Each of its files ``HELD``, never checked, that no action of the plan
   names, is checked against its blob with its link from the same answer
   (:func:`~geotech_extract.sync.check.check_held`). One that differs is only
   marked to fetch: the plan is final, and the next run plans its archive and
   its fetch.

What stops the phase is the client's alone: the key refused, the rate limit,
ten failures in a row (``SyncStop``); the run stays at ``FETCH`` to be taken
up. A record stops the run so once (:func:`~geotech_extract.sync.stops.once`):
met at a record that stopped an earlier call of the run, such a stop passes
the record by (:data:`EVENT_NO_LINKS`, or :data:`EVENT_NOT_FETCHED` for the
file and each of its record's files after it; ``check.EVENT_NO_BLOB`` for a
held file checked), its files stay to fetch, and the next record is taken.
And a folder that is not one: ``staging``, or ``staging/<record>``, a
symbolic link or a file (``SyncStop``; the sweep removes the second); and a
file that cannot be written into staging (``OSError``: the disk). An event
holds a record, a file, lengths and words: never a link, nor a place in the
source's folder.
"""

import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.fileio import move_new
from geotech_extract.sync import check, folder, model, stops
from geotech_extract.sync.blobs import BlobError, Blobs, Renew
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.links import SignedLink
from geotech_extract.sync.model import Fetched, Run
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

EVENT_FETCHED = "fetched"
"""The kind of the event of a file fetched whole into staging, and noted."""
EVENT_NOT_FETCHED = "not fetched"
"""The kind of the event of a file to fetch that was not had."""
EVENT_NO_LINKS = "links not had"
"""The kind of the event of a record whose links the API did not give."""
EVENT_RENEWED = "links asked again"
"""The kind of the event of a record's links asked for again, a link refused."""
EVENT_EMPTY = "empty blob"
"""The kind of the event of a blob of length 0 that the listing gives a size."""

PART = ".part"
"""What is added to a file's place in staging while its blob is downloaded."""


@dataclass(frozen=True)
class _Fetch:
    """A pending ``FETCH`` of the plan.

    Attributes
    ----------
    seq : int
        Its place in the plan.
    record_id : int
        Its record.
    file_id : str
        Its file.
    staged : str
        Its place in staging, relative to the source's folder.
    """

    seq: int
    record_id: int
    file_id: str
    staged: str


def _fetches(store: Store, run: Run) -> list[_Fetch]:
    """Read the pending ``FETCH`` actions of a run's plan.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run.

    Returns
    -------
    list[_Fetch]
        Each, by its place in the plan.

    Raises
    ------
    SyncStop
        If one has no file or no target, or a target that is not a place of
        a record's file in the mirror: a plan the sync does not make.
    """
    found: list[_Fetch] = []
    for seq, action in store.pending_actions(run.run_id):
        if action.kind != model.FETCH:
            continue
        if action.file_id is None or action.target is None:
            raise SyncStop(
                f"action {seq} of the plan of run {run.run_id} fetches without a file"
                " or a target: a plan the sync does not make"
            )
        staged_place = folder.staged_place(action.target)
        found.append(_Fetch(seq, action.record_id, action.file_id, staged_place))
    return found


def _state(path: Path) -> os.stat_result | None:
    """Read a name's own state, a symbolic link not followed.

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


def _is_folder(path: Path) -> bool:
    """Tell whether a name is a folder itself, not a symbolic link to one.

    Parameters
    ----------
    path : Path
        The name.

    Returns
    -------
    bool
        True if it is a folder.
    """
    state = _state(path)
    return state is not None and stat.S_ISDIR(state.st_mode)


def _folder_or_none(layout: SourceLayout, path: Path) -> None:
    """Refuse a name of staging that is there and is not a folder.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    path : Path
        ``staging``, or a folder in it.

    Raises
    ------
    SyncStop
        If something is at the name and is not a folder (a symbolic link, a
        file); its words name it, and say who mends it: a person, for
        ``staging`` itself; the sweep at the start of the next call, for a
        folder in it.
    """
    state = _state(path)
    if state is not None and not stat.S_ISDIR(state.st_mode):
        named = f"{path.relative_to(layout.root).as_posix()} is not a folder but a"
        if path == layout.staging:
            raise SyncStop(
                f"{named} symbolic link or a file: nothing is fetched into it, nor"
                " swept from it, until a person mends it"
            )
        raise SyncStop(
            f"{named} symbolic link or a file: nothing is fetched into it; the"
            " sweep at the start of the next call removes it"
        )


def staged(store: Store, run: Run, layout: SourceLayout) -> dict[int, Path]:
    """Find the staged copy of each pending ``FETCH`` the run has noted.

    The one test, in the package, of whether a fetch has its staged copy.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.

    Returns
    -------
    dict[int, Path]
        By the place in the plan of each pending ``FETCH`` the run has noted
        (``Store.fetched``) whose place in staging is a regular file of the
        noted length, in folders ``staging`` and ``staging/<record>`` that
        are folders themselves (no name followed as a symbolic link): that
        file.

    Raises
    ------
    SyncStop
        If a pending ``FETCH`` is not one the sync makes (no file, no target,
        or a target that is not a place of a record's file in the mirror).
    StoreError
        If the store cannot be read.
    """
    notes = store.fetched(run.run_id)
    folders: dict[Path, bool] = {}
    found: dict[int, Path] = {}
    for fetch in _fetches(store, run):
        note = notes.get((fetch.record_id, fetch.file_id))
        if note is None:
            continue
        path = folder.resolve(layout.root, fetch.staged)
        for each in (layout.staging, path.parent):
            if each not in folders:
                folders[each] = _is_folder(each)
        if not (folders[layout.staging] and folders[path.parent]):
            continue
        state = _state(path)
        if (
            state is not None
            and stat.S_ISREG(state.st_mode)
            and state.st_size == note.bytes
        ):
            found[fetch.seq] = path
    return found


def sweep(store: Store, run: Run, layout: SourceLayout) -> int:
    """Empty staging of all but the run's staged copies.

    Everything under ``staging/`` is looked at first, by its own state: a
    symbolic link is an entry, never followed. Then every file and link that
    is not a copy :func:`staged` gives is removed, then every folder under
    ``staging/`` left empty. A run that has noted nothing keeps nothing.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run.
    layout : SourceLayout
        The source's folders.

    Returns
    -------
    int
        How many files (and links) were removed; 0 if there is no
        ``staging/``.

    Raises
    ------
    SyncStop
        If ``staging`` is not a folder (a symbolic link, a file), or holds
        something that is neither a file, a symbolic link nor a folder (a
        pipe, a socket, a device), naming it: nothing is removed.
    StoreError
        If the store cannot be read.
    """
    keep = set(staged(store, run, layout).values())
    _folder_or_none(layout, layout.staging)
    if _state(layout.staging) is None:
        return 0
    files: list[Path] = []
    folders: list[Path] = []
    waiting = [layout.staging]
    while waiting:
        with os.scandir(waiting.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                mode = entry.stat(follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    waiting.append(path)
                    folders.append(path)
                elif stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                    if path not in keep:
                        files.append(path)
                else:
                    raise SyncStop(
                        f"staging holds {path.relative_to(layout.root).as_posix()},"
                        " which is neither a file, a symbolic link nor a folder: a"
                        " person must remove it before staging can be swept"
                    )
    for path in files:
        path.unlink()
    for path in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        with os.scandir(path) as entries:
            empty = next(entries, None) is None
        if empty:
            path.rmdir()
    if files:
        _log.info("swept %d files from staging", len(files))
    return len(files)


class _Phase:
    """One call of phase ``FETCH``: the run, its store and folders, the API and Azure.

    Parameters
    ----------
    api : NzgdApi
        The API.
    blobs : Blobs
        The file store.
    store : Store
        The sync's store.
    run : Run
        The run, at phase ``FETCH``.
    layout : SourceLayout
        The source's folders.
    now : Callable[[], str]
        Gives the time, in UTC.
    """

    def __init__(
        self,
        api: NzgdApi,
        blobs: Blobs,
        store: Store,
        run: Run,
        layout: SourceLayout,
        now: Callable[[], str],
    ) -> None:
        """Begin a call.

        Parameters
        ----------
        api : NzgdApi
            The API.
        blobs : Blobs
            The file store.
        store : Store
            The sync's store.
        run : Run
            The run, at phase ``FETCH``.
        layout : SourceLayout
            The source's folders.
        now : Callable[[], str]
            Gives the time, in UTC.
        """
        self.api = api
        self.blobs = blobs
        self.store = store
        self.run = run
        self.layout = layout
        self.now = now
        self._records: set[int] = set()
        self._sizes: dict[tuple[int, str], int | None] | None = None

    def note(
        self, kind: str, words: str, record_id: int, file_id: str | None = None
    ) -> None:
        """Note an event of the run, about a record and perhaps one of its files.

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
        level = logging.DEBUG if kind == EVENT_FETCHED else logging.INFO
        _log.log(level, "%s: %s: %s", about, kind, words)
        self.store.add_event(
            self.run.run_id,
            kind,
            words,
            record_id=record_id,
            file_id=file_id,
            now=self.now(),
        )

    def all(self) -> int:
        """Fetch the files of every record with a pending ``FETCH``, by id.

        Returns
        -------
        int
            The files fetched in this call.
        """
        _folder_or_none(self.layout, self.layout.staging)
        have = staged(self.store, self.run, self.layout)
        notes = self.store.fetched(self.run.run_id)
        wanted: dict[int, list[_Fetch]] = {}
        for fetch in _fetches(self.store, self.run):
            if fetch.seq not in have:
                wanted.setdefault(fetch.record_id, []).append(fetch)
        self._records = set(wanted)
        named = {
            (action.record_id, action.file_id)
            for action in self.store.actions(self.run.run_id)
            if action.file_id is not None
        }
        count = 0
        for record_id in sorted(wanted):
            for fetch in wanted[record_id]:
                if (record_id, fetch.file_id) in notes:
                    self.store.forget_fetched(self.run.run_id, record_id, fetch.file_id)
            count += self.record(record_id, wanted[record_id], named)
        _log.info(
            "fetched %d files of %d records (%d already staged)",
            count,
            len(wanted),
            len(have),
        )
        return count

    def record(
        self, record_id: int, fetches: list[_Fetch], named: set[tuple[int, str]]
    ) -> int:
        """Fetch a record's files not staged, then check its held files never checked.

        Parameters
        ----------
        record_id : int
            The record.
        fetches : list[_Fetch]
            Its pending ``FETCH`` actions without a staged copy, by place in
            the plan.
        named : set[tuple[int, str]]
            The record and file of every action of the plan that names a file.

        Returns
        -------
        int
            The files fetched.
        """
        run_id, count = self.run.run_id, 0
        try:
            with stops.once(
                self.store, run_id, record_id, self.now, kind=EVENT_NO_LINKS
            ):
                try:
                    links = Links(self.api, record_id, self.note)
                except (NotFound, UnexpectedAnswer) as error:
                    self.note(EVENT_NO_LINKS, str(error), record_id)
                    return 0
            for index, fetch in enumerate(fetches):
                try:
                    count += self.one(links, fetch)
                except stops.PassedBy:
                    rest = [later.file_id for later in fetches[index + 1 :]]
                    stops.rest(
                        self.store,
                        run_id,
                        record_id,
                        self.now,
                        kind=EVENT_NOT_FETCHED,
                        file_ids=rest,
                    )
                    raise
            held = [
                known
                for known in self.store.known_files(record_id)
                if known.status == model.HELD
                and known.checked_at is None
                and (record_id, known.file_id) not in named
            ]
            for known in held:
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
                    )
        except stops.PassedBy:
            pass  # Its files stay to fetch, each with its event.
        return count

    def one(self, links: "Links", fetch: _Fetch) -> bool:
        """Fetch one file whole into its place in staging, and note it.

        Parameters
        ----------
        links : Links
            Its record's links.
        fetch : _Fetch
            Its ``FETCH``.

        Returns
        -------
        bool
            True if it was fetched.

        Raises
        ------
        PassedBy
            If the file store or a renewal stops the call at a record that
            stopped an earlier call (``stops.once``).
        """
        record_id, file_id = fetch.record_id, fetch.file_id
        link = links.link(file_id)
        if link is None:
            self.note(EVENT_NOT_FETCHED, "no link", record_id, file_id)
            return False
        path = folder.resolve(self.layout.root, fetch.staged)
        for each in (self.layout.staging, path.parent):
            _folder_or_none(self.layout, each)
            if _state(each) is None:
                each.mkdir()
        if _state(path) is not None:
            self.note(
                EVENT_NOT_FETCHED,
                "its place in staging is taken; the next call's sweep clears it",
                record_id,
                file_id,
            )
            return False
        part = path.with_name(path.name + PART)
        try:
            with stops.once(
                self.store,
                self.run.run_id,
                record_id,
                self.now,
                kind=EVENT_NOT_FETCHED,
                file_id=file_id,
            ):
                got = self.blobs.download(
                    link, part, check.about(record_id, file_id), links.renewal(file_id)
                )
        except BlobError as error:
            self.note(EVENT_NOT_FETCHED, str(error), record_id, file_id)
            return False
        self.store.note_fetched(
            self.run.run_id,
            record_id,
            file_id,
            Fetched(got.bytes, got.sha256, got.etag, got.md5_checked, self.now()),
        )
        move_new(part, path)
        self.note(EVENT_FETCHED, f"{got.bytes} bytes", record_id, file_id)
        if got.bytes == 0:
            listed = self.listed_size(record_id, file_id)
            if listed is not None and listed > 0:
                self.note(
                    EVENT_EMPTY,
                    f"listed as {listed} bytes; its blob is empty",
                    record_id,
                    file_id,
                )
        return True

    def listed_size(self, record_id: int, file_id: str) -> int | None:
        """Give a file's size as the run's listing gives it.

        The listing is read once in a call, at the first file asked about,
        for the files of the records to fetch.

        Parameters
        ----------
        record_id : int
            Its record, one with a file to fetch.
        file_id : str
            The file.

        Returns
        -------
        int or None
            The size of the first entry of its id in its record's list; None
            if the listing gives none.
        """
        if self._sizes is None:
            sizes: dict[tuple[int, str], int | None] = {}
            for listed in self.store.listed_records(self.run.run_id):
                if listed.record_id in self._records:
                    for entry in listed.files:
                        sizes.setdefault((listed.record_id, entry.file_id), entry.size)
            self._sizes = sizes
        return self._sizes.get((record_id, file_id))


Note = Callable[[str, str, int, str | None], None]
"""Notes an event of the run: its kind, words, record and file (or None)."""


class Links:
    """A record's links, as the API last gave them; asked for again when one is refused.

    Phase ``FETCH`` and ``gex sync verify`` ask for a record's links so.

    Parameters
    ----------
    api : NzgdApi
        The API.
    record_id : int
        The record.
    note : Note
        Notes the event of the links asked for again.
    """

    def __init__(self, api: NzgdApi, record_id: int, note: Note) -> None:
        """Ask for the record's links.

        Parameters
        ----------
        api : NzgdApi
            The API.
        record_id : int
            The record.
        note : Note
            Notes the event of the links asked for again.

        Raises
        ------
        NotFound
            If the API answers 404.
        UnexpectedAnswer
            If its answer is not one of a record's files.
        SyncStop
            If the client stops the run.
        """
        self._api = api
        self._record_id = record_id
        self._note = note
        self._links = self._ask()

    def _ask(self) -> dict[str, SignedLink]:
        """Ask the API for the record's links.

        Returns
        -------
        dict[str, SignedLink]
            The link of each of its files, by id.
        """
        return {
            linked.file_id: linked.link for linked in self._api.files(self._record_id)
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
            Asks for the record's links again, notes :data:`EVENT_RENEWED`,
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
                self._note(EVENT_RENEWED, words, self._record_id, file_id)
                return None
            self._note(EVENT_RENEWED, words, self._record_id, file_id)
            return self._links.get(file_id)

        return renew


def fetch_all(
    api: NzgdApi,
    blobs: Blobs,
    store: Store,
    run: Run,
    layout: SourceLayout,
    now: Callable[[], str],
) -> int:
    """Fetch the files of a run's pending ``FETCH`` actions into staging.

    What is done, and what stops, is the module's. It is called while the run
    is at phase ``FETCH``; it sets no phase and changes no action.

    Parameters
    ----------
    api : NzgdApi
        The API.
    blobs : Blobs
        The file store.
    store : Store
        The sync's store.
    run : Run
        The run, at phase ``FETCH``.
    layout : SourceLayout
        The source's folders.
    now : Callable[[], str]
        Gives the time, in UTC.

    Returns
    -------
    int
        The files fetched in this call.

    Raises
    ------
    SyncStop
        If the client or the file store stops the run, or ``staging`` or a
        folder of it is not a folder.
    StoreError
        If the store cannot be read or written.
    OSError
        If a file cannot be written into staging.
    """
    return _Phase(api, blobs, store, run, layout, now).all()
