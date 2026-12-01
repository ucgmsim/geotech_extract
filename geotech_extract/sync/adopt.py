"""``gex sync baseline``: plan the adoption of a folder of files held before the sync.

**The baseline** (:func:`baseline`) adopts a folder of files held before the
sync (one sub-folder a record), once, for a store that knows no record yet.
This version makes its dry run only. The dry run changes nothing in the
folder, nor in the mirror, the store's records or its files: it writes only
in ``state/`` (and makes the source's folders, empty, if they are absent). In
order:

1. The configuration is checked as for a run. The folder must be a folder,
   given by its own path (not by a symbolic link: ``--apply`` moves it),
   outside the source's folder (not it, not in it, not holding it), on the
   filesystem of the source's folder (the baseline moves files by renames);
   each optional file given must be a file; both are read, and the
   folder's names too (:func:`~geotech_extract.sync.folder.scan`), so that
   what the sync was not built for stops it before anything is asked or
   made.
2. The source's folders are made if absent, its lock is held exclusively,
   and the store is opened. A store that knows a record, or a run of kind
   ``run`` that has not ended, refuses the baseline.
3. The baseline that has not ended is taken up whatever its age, at
   ``LIST``, ``COMPARE`` or ``PLAN``: its listing is dear, and is asked for
   once. One of other types than those configured stops the command (it is
   left as it is). Else a baseline is begun, with an event of kind
   ``inputs`` that names the folder and the two files and counts what was
   read; a later dry run given other inputs is noted by an event of kind
   ``inputs changed``.
4. ``LIST``, as in a run. Then each record of the earlier catalog that is
   ``Published`` there and that the listing lacks is asked for directly
   and the answer noted, unless it was before; if more are lacking than
   ``source.sync.max_records_gone`` none is asked (a baseline has no
   ``--allow-large-plan``), and one that still answers stops the command.
   Either way the baseline is left as it is, for a person to look.
5. The folder is matched to the listing
   (:func:`~geotech_extract.sync.baseline.match`); the plan is stored and
   written to ``plan.tsv`` beside ``report.txt``, and the baseline is left
   unfinished at ``PLAN``, so that a second dry run asks nothing and
   ``--apply`` can follow.

The API key is read only when a request must be made: a dry run whose
listing is complete and whose lacking records are all noted needs none.
When a listing is to be made or gone on with, it is read before the
baseline is begun or taken up, so that without it (or with one a request
header cannot carry) no baseline is begun and one at ``LIST`` is left as it
is, as a run refuses; a record to ask for at a later phase reads it then.

While the baseline works, its log is kept as a run's is
(:func:`~geotech_extract.sync.common.run_log`), and a stop is recorded as a
run's is (:func:`~geotech_extract.sync.common.note_stop`).
"""

import csv
import gzip
import logging
import os
import time
import zlib
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import geotech_extract
from geotech_extract.config import RunConfig
from geotech_extract.credentials import redact
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sync import baseline as matching
from geotech_extract.sync import common, model, plan, times
from geotech_extract.sync.apply import archive_place
from geotech_extract.sync.client import NzgdApi, Transport
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.folder import scan
from geotech_extract.sync.layout import SourceLayout, configured_types, source_layout
from geotech_extract.sync.listing import EVENT_LISTED, list_all
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

EVENT_INPUTS = "inputs"
"""The kind of the event that names what a baseline was begun with."""
EVENT_INPUTS_CHANGED = "inputs changed"
"""The kind of the event of a baseline taken up with other inputs than the last."""
SHOWN_LINES = 20
"""How many lines of each kind and reason of a baseline's plan its report shows."""

_SEEN = "; seen: "
"""What stands between the inputs a baseline was given and what it read of them."""
_FROM_THE_SOURCE = "NZGD"
"""Where a file to fetch comes from, in a baseline's report."""


def baseline(
    workspace: Workspace,
    config: RunConfig,
    *,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
    apply: bool,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Plan the adoption of a folder of files held before the sync: the dry run.

    The steps are those of the module's docstring. Nothing in the folder or
    the mirror is changed, nor the store's records and files. One line on
    standard output names the baseline, the number of files its plan moves,
    the plan and the report.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    mirror : Path
        The folder to adopt: one folder a record, named by its id.
    other_names : Path or None
        A file of other names that files were held under
        (:func:`~geotech_extract.sync.baseline.read_other_names`), if any.
    earlier_catalog : Path or None
        An earlier catalog of records
        (:func:`~geotech_extract.sync.baseline.read_earlier_catalog`), if
        any: it gives the records the source no longer lists.
    apply : bool
        Carry the plan out. This version does not: it refuses.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` or
        ``source.types`` is not set as it must be. Nothing is made.
    SyncStop
        With ``apply``, once the configuration is checked, before anything
        is read, asked or made. Before anything is asked or made: if the folder is given by a symbolic
        link, is not a folder, is in the source's folder or holds it, or is
        on another filesystem; if a file
        given is not there or cannot be read; if the folder holds what the
        sync was not built for. Before anything is asked: if the store knows
        a record, a run of kind ``run`` has not ended, or the baseline not
        ended is at a phase a dry run does not carry out or keeps other
        types than those configured; or, if a listing is to be made or gone
        on with, if the key holds a character a request header cannot carry
        (no baseline is begun, and one at ``LIST`` is left as it is; the
        words hold nothing of the key). And if the baseline must stop: the API
        refuses the key or answers what is not expected, the listing is
        short (the baseline is then ended, and the next lists again), more
        records of the earlier catalog are lacking than
        ``max_records_gone``, one that is lacking still answers, the
        matching meets what it was not built for, or the key, read to ask
        for a record, holds a character a request header cannot carry.
    LockHeldError
        If another holds the source's lock. Nothing is asked.
    MissingSecretError
        If a request must be made and ``NZGD_API_KEY`` is not set. Nothing
        is asked. When a listing is to be made or gone on with, no baseline
        is begun and one at ``LIST`` is left as it is; when a record is to
        be asked for at a later phase, the baseline is left at its phase,
        with an event of kind ``stopped``.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    types = configured_types(config)
    limits = plan.limits_of(config)
    if apply:
        raise SyncStop(
            "applying is not built yet: this version makes the dry run only;"
            " give no --apply"
        )
    inputs = _read_inputs(layout, mirror, other_names, earlier_catalog)
    layout.create()
    with (
        hold(
            layout.lock,
            shared=False,
            holder=f"{common.BASELINE_COMMAND} {workspace.root}",
        ),
        Store(layout.store) as store,
    ):
        known = _a_known_record(store)
        if known is not None:
            raise SyncStop(
                f"the store {layout.store} knows record {known}: a baseline is for"
                " a store that knows nothing; nothing was asked"
            )
        running = store.unfinished_run(model.KIND_RUN)
        if running is not None:
            raise SyncStop(
                f"run {running.name} has not ended; a baseline waits for it, since"
                " both write the plan and, later, the mirror; nothing was asked"
            )
        unfinished = _baseline_to_take_up(store, types)
        # A listing to make or to go on with needs the key: without one,
        # nothing is begun and a baseline at LIST is left as it is.
        key = (
            common.read_key()
            if unfinished is None or unfinished.phase == model.LIST
            else None
        )
        current = _current_baseline(store, clock, types, inputs, unfinished)
        run_dir = layout.run_dir(current.name)
        run_dir.mkdir(exist_ok=True)
        baselining = _Baselining(
            store=store,
            run=current,
            layout=layout,
            types=types,
            limits=limits,
            inputs=inputs,
            key=key,
            transport=transport,
            clock=clock,
            sleep=sleep,
        )
        with common.run_log(run_dir / common.LOG_FILE):
            _log.info(
                "baseline %s of %s, at phase %s, by gex %s; %s",
                current.name,
                common.SOURCE,
                current.phase,
                geotech_extract.__version__,
                inputs.words(),
            )
            matched = baselining.carry_out()
    say(
        f"baseline {current.name}, a dry run: a plan of"
        f" {common.counted(_moves(matched.actions), 'move')} in"
        f" {run_dir / common.PLAN_FILE};"
        f" the report is {run_dir / common.REPORT_FILE}"
    )


@dataclass(frozen=True)
class _Inputs:
    """What a baseline is given, checked and read.

    Attributes
    ----------
    mirror : Path
        The folder to adopt, its path resolved.
    other_names_path : Path or None
        The file of other names, its path resolved; None if none was given.
    earlier_catalog_path : Path or None
        The earlier catalog, its path resolved; None if none was given.
    other_names : dict[tuple[int, str], list[str]]
        The other names, by record and file id; empty if none were given.
    earlier : dict[int, dict[str, object]]
        The earlier catalog's rows, by record id; empty if none was given.
    entries : int
        How many entries the folder held when it was read.
    """

    mirror: Path
    other_names_path: Path | None
    earlier_catalog_path: Path | None
    other_names: dict[tuple[int, str], list[str]]
    earlier: dict[int, dict[str, object]]
    entries: int

    def given(self) -> str:
        """Name the inputs.

        Returns
        -------
        str
            ``the folder: <path>; other names: <path or none>; the earlier
            catalog: <path or none>``.
        """
        return (
            f"the folder: {self.mirror}; other names:"
            f" {self.other_names_path or 'none'}; the earlier catalog:"
            f" {self.earlier_catalog_path or 'none'}"
        )

    def words(self) -> str:
        """Name the inputs, and count what was read of them.

        Returns
        -------
        str
            :meth:`given`, then ``; seen: `` and the counts of the folder's
            entries, the other names and the earlier catalog's records.
        """
        names = sum(len(given) for given in self.other_names.values())
        return (
            f"{self.given()}{_SEEN}"
            f"{common.counted(self.entries, 'entry', 'entries')} in the folder,"
            f" {common.counted(names, 'other name')},"
            f" {common.counted(len(self.earlier), 'record')} in the earlier catalog"
        )


def _device(path: Path) -> int:
    """Tell the device a path is on.

    Parameters
    ----------
    path : Path
        A path that exists.

    Returns
    -------
    int
        Its ``st_dev``, symbolic links followed.
    """
    return os.stat(path).st_dev


def _read[T](reader: Callable[[Path], T], path: Path, what: str) -> T:
    """Read one of a baseline's files, a failure to read it a stop.

    Parameters
    ----------
    reader : Callable[[Path], T]
        What reads it.
    path : Path
        The file.
    what : str
        What it is, for the words of a stop.

    Returns
    -------
    T
        What the reader gives.

    Raises
    ------
    SyncStop
        If the reader stops, or the file is not of the encoding or the form
        it reads (not UTF-8, not gzip, a CSV it cannot parse).
    """
    try:
        return reader(path)
    except (ValueError, csv.Error, EOFError, zlib.error, gzip.BadGzipFile) as error:
        raise SyncStop(f"{what} {path} cannot be read: {error}") from None


def _read_inputs(
    layout: SourceLayout,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
) -> _Inputs:
    """Check a baseline's inputs, and read them.

    Nothing is made, and nothing but the inputs is read.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders (they need not exist yet).
    mirror : Path
        The folder to adopt.
    other_names : Path or None
        The file of other names, if any.
    earlier_catalog : Path or None
        The earlier catalog, if any.

    Returns
    -------
    _Inputs
        What was given, read.

    Raises
    ------
    SyncStop
        If the folder is given by a symbolic link (by ``lstat`` of the path
        as given), is not a folder, is the source's folder, is in it or
        holds it, or is on another filesystem than it; if a file given is
        not a file or cannot be read; or if the folder holds what the sync
        was not built for (:func:`~geotech_extract.sync.folder.scan`).
    """
    if mirror.is_symlink():
        raise SyncStop(
            f"--mirror names {mirror}, a symbolic link: give the folder itself."
            " --apply moves that folder, and a link to it would be left pointing"
            " at nothing"
        )
    if not mirror.is_dir():
        raise SyncStop(f"--mirror names {mirror}, which is not a folder")
    folder = mirror.resolve()
    source = layout.root.resolve()
    if folder.is_relative_to(source):
        raise SyncStop(
            f"the folder to adopt, {folder}, is the source's folder {source} or is"
            " in it: a baseline adopts a folder from outside it, which --apply"
            " moves in"
        )
    if source.is_relative_to(folder):
        raise SyncStop(
            f"the folder to adopt, {folder}, holds the source's folder {source}:"
            " a baseline adopts a folder of records' folders from outside it"
        )
    beside = layout.root if layout.root.exists() else layout.root.parent
    if _device(folder) != _device(beside):
        raise SyncStop(
            f"the folder to adopt, {folder}, is not on the filesystem of the"
            f" source's folder {layout.root}: a baseline moves files by renames,"
            " which cannot cross filesystems"
        )
    for option, path in (
        ("--other-names", other_names),
        ("--earlier-catalog", earlier_catalog),
    ):
        if path is not None and not path.is_file():
            raise SyncStop(f"{option} names {path}, which is not a file")
    names_path = None if other_names is None else other_names.resolve()
    catalog_path = None if earlier_catalog is None else earlier_catalog.resolve()
    names = (
        {}
        if names_path is None
        else _read(matching.read_other_names, names_path, "the file of other names")
    )
    earlier = (
        {}
        if catalog_path is None
        else _read(matching.read_earlier_catalog, catalog_path, "the earlier catalog")
    )
    loose, folders = scan(folder)
    return _Inputs(
        mirror=folder,
        other_names_path=names_path,
        earlier_catalog_path=catalog_path,
        other_names=names,
        earlier=earlier,
        entries=len(loose) + sum(len(entries) for entries in folders.values()),
    )


def _a_known_record(store: Store) -> int | None:
    """Find a record the store knows, if it knows one.

    Parameters
    ----------
    store : Store
        The sync's store.

    Returns
    -------
    int or None
        The id of the first record it knows; None if it knows none.
    """
    for known in store.known_records():
        return known.record_id
    return None


def _last_inputs(store: Store, run_id: int) -> str | None:
    """Find the inputs a baseline was last given, as its events name them.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The baseline.

    Returns
    -------
    str or None
        The words of its last event of kind :data:`EVENT_INPUTS` or
        :data:`EVENT_INPUTS_CHANGED`, before :data:`_SEEN`; None if it has
        none.
    """
    last = None
    for _, kind, _, _, words in store.events(run_id):
        if kind in (EVENT_INPUTS, EVENT_INPUTS_CHANGED):
            last = words.rsplit(_SEEN, 1)[0]
    return last


def _baseline_to_take_up(store: Store, types: Collection[str]) -> Run | None:
    """Find the baseline not ended, and check that a dry run can take it up.

    Parameters
    ----------
    store : Store
        The sync's store.
    types : Collection[str]
        The configured types of record.

    Returns
    -------
    Run or None
        The baseline not ended, whatever its age; None if every baseline
        has ended.

    Raises
    ------
    SyncStop
        If the baseline not ended is at a phase a dry run does not carry
        out, or keeps the files of other types than those configured. It is
        left as it is.
    """
    wanted = tuple(sorted(set(types)))
    unfinished = store.unfinished_run(model.KIND_BASELINE)
    if unfinished is None:
        return None
    if unfinished.phase not in common.TAKEN_UP_PHASES:
        raise SyncStop(
            f"the baseline {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}, which a dry run does not carry out; it is left"
            " as it is"
        )
    if unfinished.types != wanted:
        raise SyncStop(
            f"the baseline {unfinished.name}, begun at {unfinished.started_at},"
            f" keeps the files of the types {common.named_types(unfinished.types)};"
            f" the configured types are {common.named_types(wanted)}. It is left"
            " as it is, since its listing is kept: configure its types again to"
            " take it up; nothing was asked"
        )
    return unfinished


def _current_baseline(
    store: Store,
    clock: Callable[[], float],
    types: Collection[str],
    inputs: _Inputs,
    unfinished: Run | None,
) -> Run:
    """Take up the baseline not ended, or begin one.

    Parameters
    ----------
    store : Store
        The sync's store.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    types : Collection[str]
        The configured types of record.
    inputs : _Inputs
        What this dry run was given.
    unfinished : Run or None
        The baseline not ended, as :func:`_baseline_to_take_up` found it;
        None to begin one.

    Returns
    -------
    Run
        The baseline not ended, with an event of kind ``taken up`` (and one
        of kind ``inputs changed`` if it is given other inputs than it was
        last); else a new baseline, with an event of kind ``inputs`` (after
        one of kind ``new listing`` if the baseline before was ended as
        stopped).

    Raises
    ------
    StoreError
        If the store refuses a write.
    """
    now = times.utc_text(clock())
    if unfinished is None:
        begun = common.begin_run(store, model.KIND_BASELINE, now, types)
        store.add_event(begun.run_id, EVENT_INPUTS, inputs.words(), now=now)
        return begun
    store.add_event(
        unfinished.run_id,
        common.EVENT_TAKEN_UP,
        f"at phase {unfinished.phase}",
        now=now,
    )
    if _last_inputs(store, unfinished.run_id) != redact(inputs.given()):
        store.add_event(
            unfinished.run_id, EVENT_INPUTS_CHANGED, inputs.words(), now=now
        )
    return unfinished


def _moves(actions: Sequence[Action]) -> int:
    """Count the files a plan moves.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan.

    Returns
    -------
    int
        How many of its actions are renames or archives.
    """
    return sum(action.kind in (model.RENAME, model.ARCHIVE) for action in actions)


@dataclass
class _Baselining:
    """A baseline on its way to its plan: the dry run.

    Attributes
    ----------
    store : Store
        The sync's store.
    run : Run
        The baseline, as begun or taken up.
    layout : SourceLayout
        The source's folders.
    types : tuple[str, ...]
        The configured types of record.
    limits : plan.Limits
        The limits of the safeguards; ``max_records_gone`` bounds the
        records of the earlier catalog that are asked for.
    inputs : _Inputs
        What the dry run was given.
    key : str or None
        The API key, if it was read before the baseline was begun or taken
        up; else it is read when a request must first be made.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    """

    store: Store
    run: Run
    layout: SourceLayout
    types: tuple[str, ...]
    limits: plan.Limits
    inputs: _Inputs
    key: str | None
    transport: Transport | None
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    _api: NzgdApi | None = field(default=None, init=False)

    def now(self) -> str:
        """Tell the time.

        Returns
        -------
        str
            The time, in UTC.
        """
        return times.utc_text(self.clock())

    def api(self) -> NzgdApi:
        """Give the client, reading the key the first time it is needed.

        Returns
        -------
        NzgdApi
            The client, with the key it was given, or else the key read now.

        Raises
        ------
        MissingSecretError
            If the key must be read and ``NZGD_API_KEY`` is not set.
        SyncStop
            If the key must be read and holds a character a request header
            cannot carry.
        """
        if self._api is None:
            key = self.key if self.key is not None else common.read_key()
            self._api = common.make_client(
                self.store, key, self.transport, self.clock, self.sleep
            )
        return self._api

    def carry_out(self) -> matching.Matched:
        """Go through the phases from the baseline's own, to its plan.

        Returns
        -------
        Matched
            What the matching found.

        Raises
        ------
        BaseException
            Whatever stops the baseline: it is left unfinished at its phase
            (or ended as stopped, if its listing is in doubt), and an event
            of kind ``stopped`` says why, where the store can still be
            written.
        """
        run_id = self.run.run_id
        phase = self.run.phase
        try:
            if phase == model.LIST:
                list_all(self.api(), self.store, run_id, self.types, self.now)
                self.store.set_phase(run_id, model.COMPARE)
                phase = model.COMPARE
            gone = self._ask_for_the_lacking()
            matched = matching.match(
                self.store,
                run_id,
                self.types,
                self.inputs.mirror,
                other_names=self.inputs.other_names,
                earlier=self.inputs.earlier,
                gone=gone,
            )
            self._plan(matched)
            if phase != model.PLAN:
                self.store.set_phase(run_id, model.PLAN)
                phase = model.PLAN
        except BaseException as error:
            common.note_stop(
                self.store,
                self.run,
                phase,
                error,
                self.now,
                command=common.BASELINE_COMMAND,
            )
            raise
        _log.info(
            "baseline %s planned %s and %s",
            self.run.name,
            common.counted(_moves(matched.actions), "move"),
            common.counted(
                sum(action.kind == model.FETCH for action in matched.actions),
                "file to fetch",
                "files to fetch",
            ),
        )
        return matched

    def _ask_for_the_lacking(self) -> list[int]:
        """Ask for each Published record of the earlier catalog the listing lacks.

        A record whose answer the baseline noted before is not asked again.

        Returns
        -------
        list[int]
            Those records, ascending: each was asked for, and did not
            answer.

        Raises
        ------
        SyncStop
            Before any is asked, if more are lacking than
            ``max_records_gone``; or at the first that answers (now or when
            it was asked before). Either way the baseline is left as it is,
            for a person to look.
        """
        run_id = self.run.run_id
        name = self.run.name
        earlier = self.inputs.earlier
        listed = {record.record_id for record in self.store.listed_records(run_id)}
        lacking = [
            record_id
            for record_id in sorted(earlier)
            if record_id not in listed
            and earlier[record_id].get("State") == matching.PUBLISHED
        ]
        limit = self.limits.max_records_gone
        if len(lacking) > limit:
            raise SyncStop(
                f"{len(lacking)} records are Published in the earlier catalog and"
                f" lacking from the listing of baseline {name}, more than the limit"
                f" of {limit} (source.sync.max_records_gone); none was asked for. A"
                " baseline has no --allow-large-plan: look at the listing, and"
                " raise source.sync.max_records_gone for them all to be asked for."
                " The baseline is left as it is"
            )
        noted = self.store.misses(run_id)
        for record_id in lacking:
            answered = noted.get(record_id)
            if answered is None:
                answered = self.api().record_exists(record_id)
                self.store.note_miss(run_id, record_id, answered)
                _log.info(
                    "record %d of the earlier catalog is not in the listing; asked"
                    " for, it %s",
                    record_id,
                    "answered" if answered else "did not answer",
                )
            if answered:
                raise SyncStop(
                    f"record {record_id} is Published in the earlier catalog and"
                    f" the listing of baseline {name} lacks it, yet it answers when"
                    " asked for directly: the listing lacks a record that NZGD"
                    " gives. A person must look; the baseline is left as it is"
                )
        return lacking

    def _plan(self, matched: matching.Matched) -> None:
        """Store the plan, and write it and the report to the baseline's folder.

        Parameters
        ----------
        matched : Matched
            What the matching found.
        """
        run_id = self.run.run_id
        self.store.set_actions(run_id, matched.actions)
        text = _baseline_report(
            self.store,
            self.run,
            matched,
            self.inputs,
            self.layout,
            listed_of_type=common.listed_of_type(self.store, run_id, self.types),
            now=self.clock(),
        )
        common.write_plan_and_report(
            self.layout.run_dir(self.run.name), matched.actions, text
        )


def _age(seconds: float) -> str:
    """Say how long ago something was, in words.

    Parameters
    ----------
    seconds : float
        How long ago, in seconds.

    Returns
    -------
    str
        ``2 days 3 hours``, ``5 hours 1 minute``, ``12 minutes``.
    """
    minutes = max(0, int(seconds // 60))
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{common.counted(days, 'day')} {common.counted(hours, 'hour')}"
    if hours:
        return f"{common.counted(hours, 'hour')} {common.counted(minutes, 'minute')}"
    return common.counted(minutes, "minute")


def _bytes(count: int) -> str:
    """Write a number of bytes for a person.

    Parameters
    ----------
    count : int
        How many.

    Returns
    -------
    str
        ``4936 bytes``; with the megabytes or gigabytes after, from a
        million.
    """
    if count >= 10**9:
        return f"{count} bytes ({count / 10**9:.1f} GB)"
    if count >= 10**6:
        return f"{count} bytes ({count / 10**6:.1f} MB)"
    return f"{count} bytes"


def _listed_at(store: Store, run_id: int) -> str | None:
    """Tell when a run's listing was made.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.

    Returns
    -------
    str or None
        The time of its last event of kind ``listed``, in UTC; None if it
        has none.
    """
    listed = [at for at, kind, _, _, _ in store.events(run_id) if kind == EVENT_LISTED]
    return listed[-1] if listed else None


def _by_kind_and_reason(
    actions: Sequence[Action],
) -> list[tuple[tuple[str, str], list[Action]]]:
    """Group a baseline's plan by kind and reason.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan, in order.

    Returns
    -------
    list[tuple[tuple[str, str], list[Action]]]
        Each kind and reason with its actions in the plan's order: kinds in
        the order of ``model.ACTION_KINDS``; an archive's reasons in the
        order of the table's lines, any other alphabetically.
    """
    order = {reason: place for place, reason in enumerate(matching.ARCHIVE_REASONS)}
    kinds = {kind: place for place, kind in enumerate(model.ACTION_KINDS)}
    groups: dict[tuple[str, str], list[Action]] = {}
    for action in actions:
        groups.setdefault((action.kind, action.reason), []).append(action)
    return sorted(
        groups.items(),
        key=lambda item: (
            kinds.get(item[0][0], len(kinds)),
            order.get(item[0][1], len(order)),
            item[0][1],
        ),
    )


def _baseline_report(
    store: Store,
    current: Run,
    matched: matching.Matched,
    inputs: _Inputs,
    layout: SourceLayout,
    *,
    listed_of_type: Mapping[str, int],
    now: float,
) -> str:
    """Write the report of a baseline's dry run, for the person who decides on it.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The baseline.
    matched : Matched
        What the matching found.
    inputs : _Inputs
        What the dry run was given.
    layout : SourceLayout
        The source's folders.
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.
    now : float
        The time of the dry run, in seconds since the epoch.

    Returns
    -------
    str
        The report: the baseline and the age of its listing; its inputs;
        the counts of records; the table, with its total; the records no
        longer listed whose folder holds files; the first lines of each
        kind and reason of the plan, as ``from → to``; what it costs on disk
        and what is left to fetch; the events; and, last, that nothing was
        changed.
    """
    run_id = current.run_id
    lines = common.wrapped(
        f"gex sync baseline, a dry run: run {current.name} of {common.SOURCE},"
        f" begun {current.started_at}."
    )
    listed_at = _listed_at(store, run_id)
    lines += common.wrapped(
        "When its listing was made is not recorded."
        if listed_at is None
        else f"Its listing was made at {listed_at},"
        f" {_age(now - times.utc_seconds(listed_at))} before this dry run"
        f" ({times.utc_text(now)})."
    )
    table = dict(matched.table)
    total = sum(table.values())
    to_fetch = table[matching.TO_FETCH]
    entries = total - to_fetch
    lines += [""]
    lines += common.wrapped(
        f"The folder: {inputs.mirror}, {common.counted(entries, 'entry', 'entries')}."
    )
    names = inputs.other_names
    lines += common.wrapped(
        "Other names: none given."
        if inputs.other_names_path is None
        else f"Other names: {inputs.other_names_path},"
        f" {common.counted(sum(len(given) for given in names.values()), 'name')}"
        f" of {common.counted(len(names), 'file')}."
    )
    published = sum(
        row.get("State") == matching.PUBLISHED for row in inputs.earlier.values()
    )
    lines += common.wrapped(
        "The earlier catalog: none given."
        if inputs.earlier_catalog_path is None
        else f"The earlier catalog: {inputs.earlier_catalog_path},"
        f" {common.counted(len(inputs.earlier), 'record')}, {published} of them"
        " Published there."
    )
    lines += [""]
    lines += common.count_lines(store, run_id, listed_of_type)
    statuses = Counter(record.status for record in matched.records)
    lines += common.wrapped(
        f"Records as they will be known: {statuses[model.LISTED]} listed,"
        f" {statuses[model.NOT_LISTED]} no longer listed (those of the earlier"
        " catalog that the listing lacks: not Published there, or not given by"
        " NZGD when asked for)."
    )
    width = len(str(total))
    lines += ["", "What adopting the folder would do, a line for each outcome:"]
    lines += [f"  {count:>{width}}  {label}" for label, count in matched.table]
    in_all = (
        f"in all: {common.counted(entries, 'entry', 'entries')} of the folder and"
        f" {common.counted(to_fetch, 'file')} to fetch"
    )
    lines += [f"  {total:>{width}}  {in_all}", ""]
    lines += common.id_lines(
        "Records no longer listed whose folder holds files",
        sorted(
            {
                action.record_id
                for action in matched.actions
                if action.kind == model.ARCHIVE
                and action.reason == matching.RECORD_NOT_LISTED
            }
        ),
    )
    lines += [""]
    groups = _by_kind_and_reason(matched.actions)
    lines += common.wrapped(
        f"The plan ({common.PLAN_FILE} beside this report), by kind and reason,"
        f" with the first {SHOWN_LINES} lines of each:"
        if groups
        else f"The plan ({common.PLAN_FILE} beside this report): no actions."
    )
    for (kind, reason), group in groups:
        shown = f", the first {SHOWN_LINES}" if len(group) > SHOWN_LINES else ""
        lines += [f"{kind}: {reason} ({len(group)}{shown}):"]
        for action in group[:SHOWN_LINES]:
            source = action.source or _FROM_THE_SOURCE
            target = (
                archive_place(current, source)
                if action.kind == model.ARCHIVE
                else action.target
            )
            lines += [f"  {source} → {target}"]
    renamed = sum(action.kind == model.RENAME for action in matched.actions)
    archived = sum(action.kind == model.ARCHIVE for action in matched.actions)
    lines += [""]
    lines += common.wrapped(
        "On disk: nothing more is needed."
        f" {common.counted(renamed + archived, 'file')} would be moved ({renamed}"
        f" renamed, {archived} to the archive), and the folder itself would"
        f" become {layout.mirror}, each by a rename on one filesystem: no file"
        " is copied."
    )
    fetched = [known for known in matched.files if known.status == model.TO_FETCH]
    unsized = sum(known.listed_size is None for known in fetched)
    lines += common.wrapped(
        f"To fetch afterwards: {common.counted(len(fetched), 'file')},"
        f" {_bytes(sum(known.listed_size or 0 for known in fetched))} as listed"
        + (f" ({unsized} of them without a listed size)" if unsized else "")
        + "; the first gex sync run after the baseline fetches them."
    )
    lines += common.event_lines(store, run_id)
    lines += ["", f"The run's log is {common.LOG_FILE} beside this report."]
    lines += ["Nothing was changed. --apply carries this plan out (not built yet)."]
    return "\n".join(lines) + "\n"
