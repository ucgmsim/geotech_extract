"""``gex sync baseline``: adopt a folder of files held before the sync, by a plan.

**The baseline** (:func:`baseline`) adopts a folder of files held before the
sync (one sub-folder a record), once, for a store that knows no record yet.
Its dry run makes the plan; ``--apply`` carries it out. The dry run changes
nothing in the folder, nor in the mirror, the store's records or its files:
it writes only in ``state/`` (and makes the source's folders, empty, if they
are absent). In order:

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
   written to ``plan.tsv`` beside ``report.txt``. Then the engine looks at
   it as it will carry it out, the folder standing for the mirror
   (:func:`~geotech_extract.sync.apply.check_plan`, which changes nothing):
   a plan it would refuse (an entry that is neither a file nor a symbolic
   link; two entries whose places in the archive are one; a folder named
   as the archive's own names) stops the dry run, which names the entry,
   and the baseline is left at its phase with its plan, for the folder to
   be mended and a dry run made again. So do rows of ``record`` and
   ``file`` the store would refuse: they are put to its checks and none is
   kept (:meth:`~geotech_extract.sync.store.Store.check_rows`), the words
   naming the row. Else the baseline is left unfinished at ``PLAN``, so
   that a second dry run asks nothing and ``--apply`` can follow.

A dry run is refused, before its inputs are read, while a baseline is at
``APPLY`` or ``CATALOG``, or once the last one ended as done: its folder is
then the mirror, and the words say where the baseline is, whatever
``--mirror`` names.

The API key is read only when a request must be made: a dry run whose
listing is complete and whose lacking records are all noted needs none.
When a listing is to be made or gone on with, it is read before the
baseline is begun or taken up, so that without it (or with one a request
header cannot carry) no baseline is begun and one at ``LIST`` is left as it
is, as a run refuses; a record to ask for at a later phase reads it then.

**The apply** (``--apply``) carries out the plan a dry run made, once. It
makes no request and reads no key, whatever the state. It needs the baseline
a dry run left at ``PLAN`` (or one whose apply stopped, at ``APPLY`` or
``CATALOG``), of the types configured, and the three inputs its plan was
made from (as the last event of kind ``inputs`` or ``inputs changed`` names
them); it is refused while a record the baseline asked for answered, and,
for a baseline at ``PLAN``, while the store knows a record. A stop anywhere
leaves the baseline unfinished at its phase, with an event of kind
``stopped``, and the next ``--apply`` goes on from there; each step can be
made again:

1. In every call in which the folder has not moved (at ``PLAN``; at
   ``APPLY`` while no event :data:`EVENT_FOLDER_MOVED` is noted and
   something still has the folder's name): the inputs are checked and read
   again, and the matching is made again from them and the folder as it
   is. A plan that is not the stored plan, action for action, stops the
   apply before anything is moved, as does a plan the engine would refuse
   (its look, as in the dry run) or rows the store would refuse (put to its
   checks, as in the dry run). The rows of ``record`` and ``file`` the
   matching gives are written to :data:`ROWS_FILE` in the baseline's folder
   (the matching cannot be made again once the folder has moved), an event
   of kind :data:`EVENT_APPLYING` is noted, and at ``PLAN`` the phase
   becomes ``APPLY``: from there the plan is never replaced, and a folder
   that changed before its move must be put back as the plan has it.
2. The folder becomes the mirror by one ``os.rename``, made only onto a
   mirror that is absent or an empty folder, right after the checks of the
   folder are made again; both folders are flushed, and the event
   :data:`EVENT_FOLDER_MOVED` records it. Taken up without that event, a
   folder gone and a mirror that holds entries is a move made before a stop,
   recorded then; any other state of the two stops the apply.
3. The plan's archives and renames are carried out
   (:func:`~geotech_extract.sync.apply.carry_out`, itself taken up where it
   stopped), and every empty folder directly in the mirror is removed.
4. Unless the event :data:`EVENT_ROWS_WRITTEN` says it was done, every file
   the rows call held is checked to be a regular file at its place, of the
   length the matching saw; then the records and the files are written to
   the store, and the event noted.
5. Each held file without a SHA-256 is hashed, and its length and hash
   written, a commit a file; a file not of its row's length stops it. The
   log says how far it is every 5,000 files.
6. ``CATALOG``: the catalog of the records the store knows is written to
   the source's ``state/`` (:func:`~geotech_extract.sync.catalog.write_catalog`).
7. The report is written again, with what was done, and the baseline ends
   as ``DONE``. Its fetches stay pending in it: the files are ``TO_FETCH``
   in the store, left to fetch; this version's ``gex sync run`` plans their
   fetch.

Nothing is deleted and nothing is overwritten: a file leaves the mirror only
into the archive, and the only things removed are empty folders.

**Abandoning** (:func:`abandon`, ``--abandon``) ends the baseline that has
not ended, unapplied, as ``STOPPED``: at ``LIST``, ``COMPARE`` or ``PLAN``,
and at ``APPLY`` while its folder has not moved, none of its actions is done
and the mirror is absent or an empty folder. It reads no key and no input,
makes no request and moves nothing. A dry run then begins a new baseline,
which lists again, and ``gex sync run`` is no longer refused. Once the
folder has moved, or may have (a mirror that holds entries: a folder moved
in by a call that stopped before it recorded the move, whose old name
something made again since), and at ``CATALOG``, it is refused: ``--apply``
takes the baseline up, and its words then do not offer ``--abandon``.

While the baseline works, its log is kept as a run's is
(:func:`~geotech_extract.sync.common.run_log`), and a stop is recorded as a
run's is (:func:`~geotech_extract.sync.common.note_stop`).
"""

import csv
import dataclasses
import gzip
import json
import logging
import os
import stat
import time
import zlib
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import geotech_extract
from geotech_extract import times
from geotech_extract.config import RunConfig
from geotech_extract.credentials import redact
from geotech_extract.fileio import atomic_path, flush_folder, sha256_file
from geotech_extract.locks import hold
from geotech_extract.logs import say
from geotech_extract.sync import baseline as matching
from geotech_extract.sync import common, model, plan
from geotech_extract.sync.apply import (
    MANIFEST,
    ApplyStop,
    archive_place,
    carry_out,
    check_plan,
)
from geotech_extract.sync.catalog import write_catalog
from geotech_extract.sync.client import NzgdApi
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.folder import resolve, scan
from geotech_extract.sync.layout import (
    SourceLayout,
    configured_types,
    refuse_others,
    source_layout,
)
from geotech_extract.sync.listing import list_all
from geotech_extract.sync.model import Action, KnownFile, KnownRecord, Run
from geotech_extract.sync.store import RowRefused, Store
from geotech_extract.sync.transport import Transport
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

EVENT_INPUTS = "inputs"
"""The kind of the event that names what a baseline was begun with."""
EVENT_INPUTS_CHANGED = "inputs changed"
"""The kind of the event of a baseline taken up with other inputs than the last."""
SHOWN_LINES = 20
"""How many lines of each kind and reason of a baseline's plan its report shows."""

ROWS_FILE = "rows.json"
"""The file, in a baseline's folder, of the rows of ``record`` and ``file`` its
apply writes: written before the folder is moved, since the matching cannot be
made again from the folder after."""
EVENT_APPLYING = "applying"
"""The kind of the event of a baseline whose plan begins to be carried out."""
EVENT_FOLDER_MOVED = "folder moved"
"""The kind of the event that says the folder to adopt became the mirror."""
EVENT_ROWS_WRITTEN = "rows written"
"""The kind of the event that says the rows of ``record`` and ``file`` are written."""
EVENT_ABANDONED = "abandoned"
"""The kind of the event of a baseline ended, unapplied, by ``--abandon``."""
ABANDON_COMMAND = f"{common.BASELINE_COMMAND} --abandon"
"""The command that ends a baseline whose folder has not moved, unapplied."""
_HASH_PROGRESS_EVERY = 5_000
"""How many files are hashed between two lines of the log that say how far it is."""
_APPLY_COMMAND = f"{common.BASELINE_COMMAND} --apply"
"""The command that carries out a baseline's plan, and takes it up."""
_APPLYING_PHASES = (model.APPLY, model.CATALOG)
"""The phases of a baseline whose plan is being carried out."""
_NO_PLAN = (
    "no baseline waits to be applied: --apply carries out the plan a dry run"
    " made, and no baseline waits at its plan; give no --apply, for a dry run to"
    " make one first. Nothing was changed"
)

_NOTHING_TO_ABANDON = (
    "no baseline is unfinished: --abandon ends a baseline whose dry run or"
    " apply has not ended, and none waits; nothing was changed"
)
_ABANDON_THEN = f"{ABANDON_COMMAND} ends it, and a new dry run lists again"
"""The way on from a baseline that a person cannot mend, for the words of a stop."""

_SEEN = "; seen: "
"""What stands between the inputs a baseline was given and what it read of them."""
_THE_FOLDER = "the folder: "
"""What begins the words that name a baseline's inputs, before the folder."""
_OTHER_NAMES = "; other names: "
"""What follows the folder, in the words that name a baseline's inputs."""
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
    """Plan the adoption of a folder of files held before the sync, or carry it out.

    The steps are those of the module's docstring. The dry run changes
    nothing in the folder or the mirror, nor the store's records and files;
    one line on standard output names the baseline, the number of files its
    plan moves, the plan and the report. ``--apply`` carries the plan out;
    its line names the baseline, the files moved, the files hashed and their
    bytes, the catalog and the report.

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
        Carry out the plan a dry run made, or go on with it, rather than make
        the dry run. It makes no request, and reads no key.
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
        With ``apply``: if no baseline waits at its plan (nothing is made),
        or the one that waits is of other types; if the baseline was
        applied, or, at its plan, the store knows a record; if a record it
        asked for answered, or it is given other inputs than its plan was
        made from; until the folder has moved, if the inputs cannot be used
        (as below), the plan made again from them is another, the engine
        would refuse it, or the store would refuse its rows (nothing is
        moved); and once moving: if the folder
        and the mirror are in a state no stop could have left, the engine
        stops, a held file is not as the matching saw it, or the rows cannot
        be read. The baseline is then left at its phase, and the next
        ``--apply`` goes on. For the dry run, before anything is read, asked
        or made: if a baseline is at ``APPLY`` or ``CATALOG``, or the last
        ended as done. Before anything is asked or made: if the folder is
        given by a symbolic link, is not a folder, is in the source's folder
        or holds it, or is on another filesystem; if a file given is not
        there or cannot be read; if the folder holds what the sync was not
        built for. Before anything is asked: if the store knows a record
        (the words say so if the baseline was applied), a run of kind
        ``run`` has not ended, or the baseline not ended is at a phase a dry
        run does not carry out or keeps other types than those configured;
        or, if a listing is to be made or gone on with, if the key holds a
        character a request header cannot carry (no baseline is begun, and
        one at ``LIST`` is left as it is; the words hold nothing of the
        key). And if the baseline must stop: the API refuses the key or
        answers what is not expected, the listing is short (the baseline is
        then ended, and the next lists again), more records of the earlier
        catalog are lacking than ``max_records_gone``, one that is lacking
        still answers, the matching meets what it was not built for, the
        engine would refuse the plan or the store the rows it gives (the
        folder cannot be adopted as it is), or the key, read to ask for a
        record, holds a character a request header cannot carry.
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
    refuse_others(layout)
    types = configured_types(config)
    limits = plan.limits_of(config)
    if apply:
        _apply(
            workspace,
            layout,
            types,
            mirror=mirror,
            other_names=other_names,
            earlier_catalog=earlier_catalog,
            clock=clock,
        )
        return
    _refuse_a_dry_run_once_applying(workspace, layout)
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
        unfinished = _waiting(store, layout, types, applying=False)
        # A listing to make or to go on with needs the key: without one,
        # nothing is begun and a baseline at LIST is left as it is.
        key = (
            common.read_key()
            if unfinished is None or unfinished.phase == model.LIST
            else None
        )
        current = _current_baseline(store, clock, types, inputs, unfinished)
        run_dir = common.run_folder(layout, current.name)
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


def abandon(
    workspace: Workspace,
    config: RunConfig,
    *,
    clock: Callable[[], float] = time.time,
) -> None:
    """End the baseline that has not ended, unapplied, while its folder has not moved.

    The baseline is ended as ``STOPPED``, its note and an event of kind
    :data:`EVENT_ABANDONED` saying it was abandoned by this command, and one
    line on standard output says so. Nothing else is changed: no key is
    read, no request is made, neither the folder nor the input files are
    read, and nothing is moved (its plan, report and log stay in its
    folder). A dry run then begins a new baseline, which lists again; and
    ``gex sync run`` is no longer refused by it.

    A baseline is abandoned at ``LIST``, ``COMPARE`` or ``PLAN``, and at
    ``APPLY`` only while its folder has not moved and none of its actions
    is done: by the judgement ``--apply`` makes before it plans again (no
    event :data:`EVENT_FOLDER_MOVED`, and something has the name of the
    folder its last event of kind ``inputs`` or ``inputs changed`` names),
    and while the mirror is absent or an empty folder, so that a folder
    moved in by a call that stopped before it recorded the move is not taken
    for one never moved when something has made its old name again.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.
    clock : Callable[[], float]
        The time, in seconds since the epoch.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``, or ``source.root`` is not set as it
        must be. Nothing is made.
    SyncStop
        If no store is there (nothing is made) or no baseline is unfinished;
        or if the baseline's folder has moved, or may have (at ``APPLY``
        with the event of the move, with an action done, without its folder
        where it was, with a mirror that is not an empty folder, or without
        the inputs recorded; at ``CATALOG``): ``--apply`` takes it up.
        Nothing is changed.
    LockHeldError
        If another holds the source's lock.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    common.check_source(workspace, config)
    layout = source_layout(workspace, config)
    refuse_others(layout)
    if not layout.store.is_file():
        raise SyncStop(_NOTHING_TO_ABANDON)
    with (
        hold(layout.lock, shared=False, holder=f"{ABANDON_COMMAND} {workspace.root}"),
        Store(layout.store) as store,
    ):
        unfinished = store.unfinished_run(model.KIND_BASELINE)
        if unfinished is None:
            raise SyncStop(_NOTHING_TO_ABANDON)
        name, phase = unfinished.name, unfinished.phase
        why = _not_abandoned(store, unfinished, layout.mirror)
        if why is not None:
            raise SyncStop(
                f"the baseline {name} is at phase {phase}, and {why}: it is not"
                f" abandoned, since what was moved stays moved; {_APPLY_COMMAND}"
                " takes it up; nothing was changed"
            )
        run_dir = common.existing_run_folder(layout, name)
        now = times.utc_text(clock())
        store.end_run(
            unfinished.run_id,
            model.STOPPED,
            now,
            note=f"abandoned by {ABANDON_COMMAND} at phase {phase}",
        )
        words = (
            f"the baseline was abandoned by {ABANDON_COMMAND} at phase {phase},"
            " before its folder moved: it is ended as stopped, and nothing was"
            " moved; a new dry run begins a new baseline, which lists again"
        )
        store.add_event(unfinished.run_id, EVENT_ABANDONED, words, now=now)
        if run_dir is not None:
            with common.run_log(run_dir / common.LOG_FILE):
                _log.info("baseline %s: %s", name, words)
    say(
        f"baseline {name} abandoned at phase {phase}: it is ended as stopped, and"
        f" nothing was moved; a new dry run of {common.BASELINE_COMMAND} begins a"
        " new baseline, which lists again"
    )


def _folder_of_the_plan(store: Store, run_id: int) -> Path | None:
    """Find the folder a baseline's plan was made from, as its events name it.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The baseline.

    Returns
    -------
    Path or None
        The folder its last event of kind :data:`EVENT_INPUTS` or
        :data:`EVENT_INPUTS_CHANGED` names; None if it has none, or its words
        are not those :func:`_given` writes.
    """
    given = _last_inputs(store, run_id)
    if given is None or not given.startswith(_THE_FOLDER):
        return None
    folder, found, _ = given.removeprefix(_THE_FOLDER).partition(_OTHER_NAMES)
    return Path(folder) if found and folder else None


def _folder_not_moved(store: Store, run_id: int, folder: Path) -> bool:
    """Tell whether a baseline's folder is still where it was, never moved in.

    The judgement ``--apply`` makes before it plans again; ``--abandon``
    makes it too before it ends a baseline at ``APPLY``, and asks besides
    that the mirror be absent or empty (:func:`_not_abandoned`).

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The baseline.
    folder : Path
        The folder to adopt, its path resolved.

    Returns
    -------
    bool
        True if no event says the folder was moved and something has its
        name (a folder, else the move refuses it).
    """
    if store.has_event(run_id, EVENT_FOLDER_MOVED):
        return False
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return False
    return True


def _not_abandoned(store: Store, unfinished: Run, mirror: Path) -> str | None:
    """Say why a baseline is not abandoned, if it is not.

    Parameters
    ----------
    store : Store
        The sync's store.
    unfinished : Run
        The baseline not ended.
    mirror : Path
        The source's mirror, where its folder goes.

    Returns
    -------
    str or None
        None if it may be abandoned: at a phase of its dry run, or at
        ``APPLY`` with no action done, its folder where it was, never moved
        in, and the mirror absent or an empty folder. Else why not, for the
        words.
    """
    phase = unfinished.phase
    if phase in common.TAKEN_UP_PHASES:
        return None
    if phase != model.APPLY:
        return "its folder has moved into the mirror"
    run_id = unfinished.run_id
    if len(store.pending_actions(run_id)) != len(store.actions(run_id)):
        return "actions of its plan are done"
    folder = _folder_of_the_plan(store, run_id)
    if folder is None:
        return "where its folder was is not recorded"
    if not _folder_not_moved(store, run_id, folder):
        return f"its folder {folder} has moved into the mirror"
    if not _absent_or_empty(mirror):
        # A move made by a call that stopped before it was recorded, and the
        # old name made again since, looks like a folder never moved: the
        # mirror tells them apart, as the move itself does.
        return (
            f"its folder {folder} may have moved into the mirror {mirror}, which"
            " is not an empty folder"
        )
    return None


def _given(folder: Path, other_names: Path | None, earlier_catalog: Path | None) -> str:
    """Name a baseline's inputs, as its events do.

    Parameters
    ----------
    folder : Path
        The folder to adopt, its path resolved.
    other_names : Path or None
        The file of other names, its path resolved; None if none was given.
    earlier_catalog : Path or None
        The earlier catalog, its path resolved; None if none was given.

    Returns
    -------
    str
        ``the folder: <path>; other names: <path or none>; the earlier
        catalog: <path or none>``.
    """
    return (
        f"{_THE_FOLDER}{folder}{_OTHER_NAMES}{other_names or 'none'}; the earlier"
        f" catalog: {earlier_catalog or 'none'}"
    )


@dataclass(frozen=True)
class _Seen:
    """What a dry run read of a baseline's inputs, as its report counts it.

    Attributes
    ----------
    folder : str
        The folder to adopt, its path resolved.
    other_names : str or None
        The file of other names, its path resolved; None if none was given.
    names : int
        How many other names it gave.
    named_files : int
        Of how many files.
    earlier_catalog : str or None
        The earlier catalog, its path resolved; None if none was given.
    earlier_records : int
        How many records it gave.
    published : int
        How many of them are ``Published`` there.
    """

    folder: str
    other_names: str | None
    names: int
    named_files: int
    earlier_catalog: str | None
    earlier_records: int
    published: int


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
        return _given(self.mirror, self.other_names_path, self.earlier_catalog_path)

    def seen(self) -> _Seen:
        """Count what was read of the inputs, for a report.

        Returns
        -------
        _Seen
            The paths and the counts.
        """
        return _Seen(
            folder=str(self.mirror),
            other_names=(
                None if self.other_names_path is None else str(self.other_names_path)
            ),
            names=sum(len(given) for given in self.other_names.values()),
            named_files=len(self.other_names),
            earlier_catalog=(
                None
                if self.earlier_catalog_path is None
                else str(self.earlier_catalog_path)
            ),
            earlier_records=len(self.earlier),
            published=sum(
                row.get("State") == matching.PUBLISHED for row in self.earlier.values()
            ),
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


def _check_folder(layout: SourceLayout, mirror: Path) -> Path:
    """Check the folder a baseline is given.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders (they need not exist yet).
    mirror : Path
        The folder to adopt, as given.

    Returns
    -------
    Path
        Its path, resolved.

    Raises
    ------
    SyncStop
        If it is given by a symbolic link (by ``lstat`` of the path as
        given), is not a folder, is the source's folder, is in it or holds
        it, or is on another filesystem than it.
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
    return folder


def _read_inputs(
    layout: SourceLayout,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
) -> _Inputs:
    """Check a baseline's inputs, and read them.

    Nothing is made, and nothing but the inputs is read. The folder is
    checked by :func:`_check_folder`.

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
    folder = _check_folder(layout, mirror)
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


def _applied(done: Run, layout: SourceLayout) -> str:
    """Say that a baseline was applied, and so no other is.

    Parameters
    ----------
    done : Run
        The baseline, ended as done.
    layout : SourceLayout
        The source's folders.

    Returns
    -------
    str
        The words.
    """
    return (
        f"the baseline {done.name} was already applied: the store {layout.store}"
        " knows the records it adopted, and a baseline is for a store that knows"
        " nothing; nothing was asked or changed"
    )


def _being_applied(unfinished: Run) -> str:
    """Say that a dry run does not take up a baseline whose plan is being carried out.

    Parameters
    ----------
    unfinished : Run
        The baseline, at ``APPLY`` or ``CATALOG``.

    Returns
    -------
    str
        The words.
    """
    return (
        f"the baseline {unfinished.name} has not ended and is at phase"
        f" {unfinished.phase}, which a dry run does not carry out; it is left as it"
        f" is; {_APPLY_COMMAND} takes it up"
    )


def _refuse_a_dry_run_once_applying(workspace: Workspace, layout: SourceLayout) -> None:
    """Refuse a dry run of a baseline being applied, or applied, before its inputs.

    Its folder is then gone, moved in as the mirror (or about to be), so the
    inputs are not read: the refusal says where the baseline is, whatever
    ``--mirror`` names. The store is read under the source's lock; nothing
    is made.

    Parameters
    ----------
    workspace : Workspace
        The workspace, which names the holder of the lock.
    layout : SourceLayout
        The source's folders.

    Raises
    ------
    SyncStop
        If a baseline not ended is at ``APPLY`` or ``CATALOG``, or none is
        unfinished and the last ended as done.
    LockHeldError
        If another holds the source's lock.
    """
    if not layout.store.is_file():
        return
    with (
        hold(
            layout.lock,
            shared=False,
            holder=f"{common.BASELINE_COMMAND} {workspace.root}",
        ),
        Store(layout.store) as store,
    ):
        unfinished = store.unfinished_run(model.KIND_BASELINE)
        if unfinished is not None and unfinished.phase in _APPLYING_PHASES:
            raise SyncStop(_being_applied(unfinished))
        last = store.last_ended_run(model.KIND_BASELINE)
        if unfinished is None and last is not None and last[0].phase == model.DONE:
            raise SyncStop(_applied(last[0], layout))


def _knows_a_record(store: Store, layout: SourceLayout, known: int) -> str:
    """Say why a store that knows a record refuses a baseline.

    Parameters
    ----------
    store : Store
        The sync's store.
    layout : SourceLayout
        The source's folders.
    known : int
        A record the store knows.

    Returns
    -------
    str
        That the last baseline was already applied, if it ended as done;
        else that the store knows the record.
    """
    last = store.last_ended_run(model.KIND_BASELINE)
    if last is not None and last[0].phase == model.DONE:
        return _applied(last[0], layout)
    return (
        f"the store {layout.store} knows record {known}: a baseline is for a store"
        " that knows nothing; nothing was asked"
    )


def _waiting(
    store: Store, layout: SourceLayout, types: Collection[str], *, applying: bool
) -> Run | None:
    """Find the baseline not ended, and check that this command may take it up.

    Parameters
    ----------
    store : Store
        The sync's store.
    layout : SourceLayout
        The source's folders.
    types : Collection[str]
        The configured types of record.
    applying : bool
        Whether the command is ``--apply``, which takes up a baseline at
        ``PLAN``, ``APPLY`` or ``CATALOG``; else a dry run, which takes one up
        at ``LIST``, ``COMPARE`` or ``PLAN``.

    Returns
    -------
    Run or None
        The baseline not ended, whatever its age; None if every baseline
        has ended.

    Raises
    ------
    SyncStop
        If the store knows a record and no baseline is being carried out
        (at ``APPLY`` or ``CATALOG``: its rows are those records), a run of
        kind ``run`` has not ended, or the baseline not ended is at a phase
        the command does not take up or keeps the files of other types than
        those configured. Each is left as it is.
    """
    unfinished = store.unfinished_run(model.KIND_BASELINE)
    if unfinished is None or unfinished.phase not in _APPLYING_PHASES:
        known = _a_known_record(store)
        if known is not None:
            raise SyncStop(_knows_a_record(store, layout, known))
    common.refuse_while_another_waits(store, model.KIND_BASELINE)
    if unfinished is None:
        return None
    if applying and unfinished.phase not in (model.PLAN, *_APPLYING_PHASES):
        raise SyncStop(
            f"the baseline {unfinished.name} is at phase {unfinished.phase}: its"
            " dry run has not made its plan, and --apply carries out only a plan"
            " a dry run made. It is left as it is: give no --apply, for a dry run"
            " to take it up"
        )
    if not applying and unfinished.phase in _APPLYING_PHASES:
        raise SyncStop(_being_applied(unfinished))
    if not applying and unfinished.phase not in common.TAKEN_UP_PHASES:
        raise SyncStop(
            f"the baseline {unfinished.name} has not ended and is at phase"
            f" {unfinished.phase}, which a dry run does not carry out; it is left"
            " as it is"
        )
    wanted = tuple(sorted(set(types)))
    if unfinished.types != wanted:
        raise SyncStop(
            f"the baseline {unfinished.name}, begun at {unfinished.started_at},"
            f" keeps the files of the types {common.named_types(unfinished.types)};"
            f" the configured types are {common.named_types(wanted)}. It is left"
            " as it is, since its listing is kept: configure its types again to"
            " take it up; nothing was asked"
        )
    return unfinished


def _lacking(
    store: Store, run_id: int, earlier: Mapping[int, Mapping[str, object]]
) -> list[int]:
    """Find the records Published in the earlier catalog that the listing lacks.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The baseline, whose listing is read.
    earlier : Mapping[int, Mapping[str, object]]
        The earlier catalog's rows, by record id.

    Returns
    -------
    list[int]
        Those records, ascending.
    """
    listed = {record.record_id for record in store.listed_records(run_id)}
    return [
        record_id
        for record_id in sorted(earlier)
        if record_id not in listed
        and earlier[record_id].get("State") == matching.PUBLISHED
    ]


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
        The baseline not ended, as :func:`_waiting` found it; None to begin
        one.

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
        up; else it is read when a request must first be made. It is kept
        out of the object's ``repr``.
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
    key: str | None = field(repr=False)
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
            then = (
                f"the plan, in {self.layout.run_dir(self.run.name) / common.PLAN_FILE},"
                " is not applied: mend the folder, and make the dry run again"
            )
            _the_engine_takes(
                self.store, self.run, self.layout, self.inputs.mirror, then
            )
            _the_store_takes(self.store, self.run, matched, self.inputs.mirror, then)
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
        lacking = _lacking(self.store, run_id, self.inputs.earlier)
        limit = self.limits.max_records_gone
        if len(lacking) > limit:
            raise SyncStop(
                f"{len(lacking)} records are Published in the earlier catalog and"
                f" lacking from the listing of baseline {name}, more than the limit"
                f" of {limit} (source.sync.max_records_gone); none was asked for. A"
                " baseline has no --allow-large-plan: look at the listing, and"
                " raise source.sync.max_records_gone for them all to be asked for."
                f" The baseline is left as it is; or {_ABANDON_THEN}"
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
                    " gives. A person must look; the baseline is left as it is,"
                    f" and {_ABANDON_THEN}"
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
            self.inputs.seen(),
            self.layout,
            listed_of_type=common.listed_of_type(self.store, run_id, self.types),
            now=self.clock(),
        )
        common.write_plan_and_report(
            self.layout.run_dir(self.run.name), matched.actions, text
        )


def _apply(
    workspace: Workspace,
    layout: SourceLayout,
    types: tuple[str, ...],
    *,
    mirror: Path,
    other_names: Path | None,
    earlier_catalog: Path | None,
    clock: Callable[[], float],
) -> None:
    """Carry out the plan of the baseline a dry run made, or go on with it.

    The steps are those of the module's docstring. Nothing is asked, and no
    key is read. One line on standard output says what was done.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    layout : SourceLayout
        The source's folders.
    types : tuple[str, ...]
        The configured types of record.
    mirror : Path
        The folder to adopt, as given: the dry run's.
    other_names : Path or None
        The file of other names, as given: the dry run's.
    earlier_catalog : Path or None
        The earlier catalog, as given: the dry run's.
    clock : Callable[[], float]
        The time, in seconds since the epoch.

    Raises
    ------
    SyncStop
        If no store is there (nothing is made), no baseline waits, or the
        apply must stop (see :func:`baseline`).
    LockHeldError
        If another holds the source's lock.
    StoreError
        If the store cannot be opened or refuses a write.
    """
    if not layout.store.is_file():
        raise SyncStop(_NO_PLAN)
    with (
        hold(layout.lock, shared=False, holder=f"{_APPLY_COMMAND} {workspace.root}"),
        Store(layout.store) as store,
    ):
        waiting = _waiting(store, layout, types, applying=True)
        if waiting is None:
            raise SyncStop(_NO_PLAN)
        run_dir = common.run_folder(layout, waiting.name)
        applying = _Applying(
            store=store,
            run=waiting,
            layout=layout,
            types=types,
            mirror=mirror,
            other_names=other_names,
            earlier_catalog=earlier_catalog,
            clock=clock,
        )
        with common.run_log(run_dir / common.LOG_FILE):
            _log.info(
                "baseline %s of %s, at phase %s, applied by gex %s; %s",
                waiting.name,
                common.SOURCE,
                waiting.phase,
                geotech_extract.__version__,
                applying.given(),
            )
            done = applying.apply_plan()
    say(done.line(waiting.name, run_dir / common.REPORT_FILE))


@dataclass
class _Applying:
    """A baseline's plan on its way to being carried out: the apply.

    Attributes
    ----------
    store : Store
        The sync's store.
    run : Run
        The baseline, as it waits: at ``PLAN``, ``APPLY`` or ``CATALOG``.
    layout : SourceLayout
        The source's folders.
    types : tuple[str, ...]
        The configured types of record.
    mirror : Path
        The folder to adopt, as given.
    other_names : Path or None
        The file of other names, as given.
    earlier_catalog : Path or None
        The earlier catalog, as given.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    """

    store: Store
    run: Run
    layout: SourceLayout
    types: tuple[str, ...]
    mirror: Path
    other_names: Path | None
    earlier_catalog: Path | None
    clock: Callable[[], float]

    def now(self) -> str:
        """Tell the time.

        Returns
        -------
        str
            The time, in UTC.
        """
        return times.utc_text(self.clock())

    def given(self) -> str:
        """Name the inputs given, as the baseline's events name them.

        Returns
        -------
        str
            The words of :func:`_given`, of the paths resolved.
        """
        return _given(
            self.mirror.resolve(),
            None if self.other_names is None else self.other_names.resolve(),
            None if self.earlier_catalog is None else self.earlier_catalog.resolve(),
        )

    @property
    def rows_path(self) -> Path:
        """The file of the rows the store is to know.

        Returns
        -------
        Path
            :data:`ROWS_FILE` in the baseline's folder.
        """
        return self.layout.run_dir(self.run.name) / ROWS_FILE

    def apply_plan(self) -> "_Done":
        """Go through the steps from the baseline's phase, to its end.

        Returns
        -------
        _Done
            What was done.

        Raises
        ------
        BaseException
            Whatever stops the apply: the baseline is left unfinished at its
            phase, and an event of kind ``stopped`` says why, where the store
            can still be written.
        """
        run_id = self.run.run_id
        phase = self.run.phase
        try:
            self.store.add_event(
                run_id,
                common.EVENT_TAKEN_UP,
                f"at phase {phase}, to apply its plan",
                now=self.now(),
            )
            self._refuse_an_answer()
            folder = self._inputs_of_the_plan()
            if phase == model.PLAN or (
                phase == model.APPLY and self._not_moved(folder)
            ):
                self._plan_again(phase)
                if phase == model.PLAN:
                    self.store.set_phase(run_id, model.APPLY)
                    phase = model.APPLY
            if phase == model.APPLY:
                self._move_the_folder(folder)
                carry_out(self.store, self.run, self.layout, self.now)
                self._remove_empty_folders()
                self._write_the_rows()
                self._hash()
                self.store.set_phase(run_id, model.CATALOG)
                phase = model.CATALOG
            records = write_catalog(self.store, self.layout.catalog)
            done = self._done(folder, records)
            self._report(done)
            self.store.end_run(run_id, model.DONE, done.ended)
        except BaseException as error:
            common.note_stop(
                self.store, self.run, phase, error, self.now, command=_APPLY_COMMAND
            )
            raise
        _log.info("baseline %s applied", self.run.name)
        return done

    def _refuse_an_answer(self) -> None:
        """Refuse a baseline that noted a lacking record that answered.

        Raises
        ------
        SyncStop
            If a record the listing lacks answered when it was asked for: the
            listing lacks a record NZGD gives.
        """
        misses = self.store.misses(self.run.run_id)
        answered = [record_id for record_id, did in misses.items() if did]
        if answered:
            raise SyncStop(
                f"record {answered[0]} is lacking from the listing of baseline"
                f" {self.run.name}, yet it answered when it was asked for: the"
                " listing lacks a record NZGD gives, and a plan made from it is"
                " not applied. A person must look; the baseline is left as it is,"
                f" and {_ABANDON_THEN}"
            )

    def _inputs_of_the_plan(self) -> Path:
        """Check that the inputs given are those the plan was made from.

        Returns
        -------
        Path
            The folder to adopt, its path resolved (it may be gone, moved).

        Raises
        ------
        SyncStop
            If they are not those the last event of kind ``inputs`` or
            ``inputs changed`` names.
        """
        given = self.given()
        last = _last_inputs(self.store, self.run.run_id)
        if last != redact(given):
            raise SyncStop(
                f"--apply was given {given}; the plan of baseline {self.run.name}"
                f" was made from {last}. --apply takes the inputs of the dry run"
                " that made the plan, since it makes the plan again from them; the"
                " baseline is left as it is"
            )
        return self.mirror.resolve()

    def _not_moved(self, folder: Path) -> bool:
        """Tell whether the folder to adopt is still where it was, never moved in.

        Parameters
        ----------
        folder : Path
            The folder to adopt, its path resolved.

        Returns
        -------
        bool
            True if no event says the folder was moved and something has its
            name (a folder, else the move refuses it): :func:`_folder_not_moved`.
        """
        return _folder_not_moved(self.store, self.run.run_id, folder)

    def _plan_again(self, phase: str) -> None:
        """Make the plan again, check it is the stored one and the engine takes it.

        Then put the rows the store is to know to its checks, and keep them,
        in place of any kept before.

        Parameters
        ----------
        phase : str
            The baseline's phase, ``PLAN`` or ``APPLY`` (where the plan is no
            longer made anew: a folder that changed must be put back).

        Raises
        ------
        SyncStop
            If the inputs cannot be used, a record lacking from the listing
            was not asked for, the matching stops, its plan is not the
            stored plan, the engine refuses it, or the store refuses a row:
            nothing is moved.
        """
        if phase == model.PLAN:
            changed = (
                "A dry run makes the plan again, for a person to read before --apply"
            )
            refused = "mend the folder, and make the dry run again"
        else:
            # --abandon refuses a baseline whose mirror is not empty: then the
            # folder may have moved in before a stop, and a folder made since
            # at its old name must go for --apply to take the move up.
            way_on = (
                "or abandon the baseline with --abandon and make a new dry run"
                if _absent_or_empty(self.layout.mirror)
                else "or, if the folder moved into the mirror"
                f" {self.layout.mirror} before a stop (the mirror is not empty),"
                " move elsewhere what has the folder's name now, and give --apply"
                " again"
            )
            changed = refused = (
                f"The baseline is at phase {phase}, where its plan is not made anew:"
                " put the folder back as the plan has it (plan.tsv beside the"
                f" report), and give --apply again; {way_on}"
            )
        run_id = self.run.run_id
        inputs = _read_inputs(
            self.layout, self.mirror, self.other_names, self.earlier_catalog
        )
        matched = matching.match(
            self.store,
            run_id,
            self.types,
            inputs.mirror,
            other_names=inputs.other_names,
            earlier=inputs.earlier,
            gone=self._gone(inputs.earlier),
        )
        planned = self.store.actions(run_id)
        if matched.actions != planned:
            raise SyncStop(
                f"the plan made again from {inputs.mirror} is not the plan of"
                f" baseline {self.run.name}:"
                f" {_first_difference(planned, matched.actions)}. The folder"
                f" changed after the dry run; nothing was moved. {changed}"
            )
        then = f"nothing was moved, and the baseline is left as it is: {refused}"
        _the_engine_takes(self.store, self.run, self.layout, inputs.mirror, then)
        _the_store_takes(self.store, self.run, matched, inputs.mirror, then)
        _write_rows(self.rows_path, self.run, matched, inputs.seen())
        self.store.add_event(
            run_id,
            EVENT_APPLYING,
            f"the plan made again from {inputs.mirror} is the plan of the dry run:"
            f" its {common.counted(_moves(planned), 'move')} are carried out, and"
            f" the rows the store is to know are kept in {ROWS_FILE} until they"
            " are written",
            now=self.now(),
        )

    def _gone(self, earlier: Mapping[int, Mapping[str, object]]) -> list[int]:
        """Find the records of the earlier catalog the dry run found gone.

        Parameters
        ----------
        earlier : Mapping[int, Mapping[str, object]]
            The earlier catalog's rows, by record id.

        Returns
        -------
        list[int]
            The records Published there that the listing lacks, ascending:
            each was asked for, and did not answer.

        Raises
        ------
        SyncStop
            If one was not asked for: the plan was not made from this
            earlier catalog.
        """
        run_id = self.run.run_id
        lacking = _lacking(self.store, run_id, earlier)
        noted = self.store.misses(run_id)
        for record_id in lacking:
            if record_id not in noted:
                raise SyncStop(
                    f"record {record_id} is Published in the earlier catalog and"
                    f" the listing of baseline {self.run.name} lacks it, but it was"
                    " not asked for: the plan was not made from this earlier"
                    " catalog; the baseline is left as it is"
                )
        return lacking

    def _move_the_folder(self, folder: Path) -> None:
        """Make the folder the mirror, unless that was done.

        Parameters
        ----------
        folder : Path
            The folder to adopt, its path resolved.

        Raises
        ------
        SyncStop
            If the move was recorded and the folder is there again or the
            mirror is not; if neither the folder nor the mirror holds it; if
            both hold entries; if either is not a folder; or if a check of
            the folder, made again, fails. Nothing is moved.
        OSError
            If the rename fails (on another filesystem, a mirror filled
            meanwhile): nothing is moved.
        """
        mirror = self.layout.mirror
        moved = self.store.has_event(self.run.run_id, EVENT_FOLDER_MOVED)
        there = _holds_entries(folder, "the folder to adopt")
        held = _holds_entries(mirror, "the mirror")
        if moved:
            if there is not None or held is None:
                raise SyncStop(
                    f"baseline {self.run.name} moved {folder} to {mirror}, yet"
                    + (
                        f" {folder} is there again"
                        if there is not None
                        else f" {mirror} is not there"
                    )
                    + ": the folders were changed by hand; the baseline is left as"
                    " it is"
                )
            return
        if there is None:
            if not held:
                raise SyncStop(
                    f"neither {folder} nor the mirror {mirror} holds the folder to"
                    " adopt: it is not where the dry run saw it, and was not moved"
                    " into the mirror; the baseline is left as it is"
                )
            flush_folder(folder.parent)
            flush_folder(mirror.parent)
            self._moved(folder, found=True)
            return
        if held:
            raise SyncStop(
                f"both {folder} and the mirror {mirror} hold entries: the folder is"
                " moved only onto a mirror that is absent or empty, and nothing is"
                " overwritten; nothing was moved, and the baseline is left as it is"
            )
        if _check_folder(self.layout, self.mirror) != folder:
            raise SyncStop(
                f"--mirror {self.mirror} no longer leads to {folder}; nothing was"
                " moved, and the baseline is left as it is"
            )
        os.rename(folder, mirror)
        flush_folder(folder.parent)
        flush_folder(mirror.parent)
        self._moved(folder, found=False)

    def _moved(self, folder: Path, *, found: bool) -> None:
        """Record that the folder became the mirror.

        Parameters
        ----------
        folder : Path
            The folder adopted, its path resolved.
        found : bool
            Whether the move was found made, by a call that a stop ended
            before it recorded it.
        """
        words = (
            f"the folder {folder} became the mirror {self.layout.mirror}, by one rename"
        )
        if found:
            words += (
                "; it was found moved, the call that moved it having stopped"
                " before it recorded the move"
            )
        self.store.add_event(self.run.run_id, EVENT_FOLDER_MOVED, words, now=self.now())
        _log.info("%s", words)

    def _remove_empty_folders(self) -> None:
        """Remove every empty folder directly in the mirror.

        The engine removes the folders it empties; folders that were empty
        before are removed here. A folder that holds anything is left.
        """
        mirror = self.layout.mirror
        with os.scandir(mirror) as entries:
            inside = sorted(
                entry.name for entry in entries if entry.is_dir(follow_symlinks=False)
            )
        removed = 0
        for name in inside:
            with os.scandir(mirror / name) as entries:
                if next(entries, None) is not None:
                    continue
            os.rmdir(mirror / name)
            removed += 1
        if removed:
            flush_folder(mirror)
            _log.info(
                "removed %s of the mirror", common.counted(removed, "empty folder")
            )

    def _write_the_rows(self) -> None:
        """Write the rows of ``record`` and ``file``, unless that was done.

        Raises
        ------
        SyncStop
            If the rows cannot be read, or a file they call held is not a
            regular file at its place of the length the matching saw: no row
            is written.
        """
        run_id = self.run.run_id
        if self.store.has_event(run_id, EVENT_ROWS_WRITTEN):
            return
        rows = _read_rows(self.rows_path, self.run)
        for known in rows.files:
            if known.status == model.HELD:
                self._held(known, "the rows are not written")
        self.store.put_records(run_id, rows.records)
        self.store.put_files(rows.files)
        held = sum(known.status == model.HELD for known in rows.files)
        self.store.add_event(
            run_id,
            EVENT_ROWS_WRITTEN,
            f"{common.counted(len(rows.records), 'record')} and"
            f" {common.counted(len(rows.files), 'file')} written to the store:"
            f" {held} held, {len(rows.files) - held} to fetch",
            now=self.now(),
        )

    def _held(self, known: KnownFile, consequence: str) -> tuple[Path, int]:
        """Check a held file is a regular file at its place, of its row's length.

        Parameters
        ----------
        known : KnownFile
            The file, held.
        consequence : str
            What follows if it is not, for the words.

        Returns
        -------
        tuple[Path, int]
            Its path, and its length.

        Raises
        ------
        SyncStop
            If it has no place or length, is not at its place, is not a
            regular file there, or is of another length.
        """
        where = f"file {known.file_id} of record {known.record_id}"
        if known.place is None or known.bytes is None:
            raise SyncStop(
                f"{where} is held, yet has no place or length; {consequence}"
            )
        path = resolve(self.layout.root, known.place)
        try:
            state = os.lstat(path)
        except FileNotFoundError:
            raise SyncStop(
                f"{where} is not at {known.place}, where the matching put it;"
                f" {consequence}"
            ) from None
        if not stat.S_ISREG(state.st_mode):
            raise SyncStop(
                f"{where}: {known.place} is not a regular file; {consequence}"
            )
        if state.st_size != known.bytes:
            raise SyncStop(
                f"{where}: {known.place} holds {state.st_size} bytes, not the"
                f" {known.bytes} the matching saw; {consequence}"
            )
        return path, state.st_size

    def _hash(self) -> None:
        """Hash each held file that has no SHA-256, a commit a file.

        Raises
        ------
        SyncStop
            If a file is not a regular file at its place of its row's length.
        """
        hashed = 0
        for known in self.store.files_without_hash():
            path, length = self._held(known, "it is not hashed")
            self.store.set_file_hash(
                known.record_id, known.file_id, bytes=length, sha256=sha256_file(path)
            )
            hashed += 1
            if hashed % _HASH_PROGRESS_EVERY == 0:
                _log.info("%d files hashed so far", hashed)
        _log.info("hashed %s", common.counted(hashed, "file"))

    def _done(self, folder: Path, records: int) -> "_Done":
        """Count what the apply did, from the plan and the store.

        Parameters
        ----------
        folder : Path
            The folder adopted, its path resolved.
        records : int
            How many records the catalog holds.

        Returns
        -------
        _Done
            What was done, ended now.
        """
        run_id = self.run.run_id
        planned = self.store.actions(run_id)
        statuses: Counter[str] = Counter()
        held_bytes = 0
        for known in self.store.known_files():
            statuses[known.status] += 1
            if known.status == model.HELD:
                held_bytes += known.bytes or 0
        began = [
            at
            for at, kind, _, _, _ in self.store.events(run_id)
            if kind == EVENT_APPLYING
        ]
        return _Done(
            began=began[0] if began else None,
            ended=self.now(),
            folder=folder,
            mirror=self.layout.mirror,
            renamed=sum(action.kind == model.RENAME for action in planned),
            archived=sum(action.kind == model.ARCHIVE for action in planned),
            archive=self.layout.archive_dir(self.run.name),
            held=statuses[model.HELD],
            held_bytes=held_bytes,
            catalog=self.layout.catalog,
            records=records,
            to_fetch=statuses[model.TO_FETCH],
        )

    def _report(self, done: "_Done") -> None:
        """Write the report again, with what was done.

        Parameters
        ----------
        done : _Done
            What was done.

        Raises
        ------
        SyncStop
            If the rows cannot be read.
        """
        run_id = self.run.run_id
        rows = _read_rows(self.rows_path, self.run)
        text = _baseline_report(
            self.store,
            self.run,
            matching.Matched(
                self.store.actions(run_id), rows.records, rows.files, rows.table
            ),
            rows.seen,
            self.layout,
            listed_of_type=common.listed_of_type(self.store, run_id, self.types),
            now=times.utc_seconds(done.began or done.ended),
            done=done,
        )
        common.write_report(self.layout.run_dir(self.run.name), text)


@dataclass(frozen=True)
class _Rows:
    """The rows of ``record`` and ``file`` an apply writes, and what the dry run saw.

    Attributes
    ----------
    seen : _Seen
        What was read of the inputs.
    table : list[tuple[str, int]]
        The matching's table.
    records : list[KnownRecord]
        The records, as they will be known.
    files : list[KnownFile]
        The files, as they will be known.
    """

    seen: _Seen
    table: list[tuple[str, int]]
    records: list[KnownRecord]
    files: list[KnownFile]


def _as_row(known: KnownRecord | KnownFile) -> dict[str, object]:
    """Give a known record or file as a mapping of its fields, for JSON.

    Parameters
    ----------
    known : KnownRecord or KnownFile
        The record or file.

    Returns
    -------
    dict[str, object]
        Each field by its name; a record's fields as a dict.
    """
    row = {each.name: getattr(known, each.name) for each in dataclasses.fields(known)}
    if isinstance(known, KnownRecord):
        row["fields"] = dict(known.fields)
    return row


def _write_rows(path: Path, run: Run, matched: matching.Matched, seen: _Seen) -> None:
    """Keep the rows the matching gives, before anything is moved.

    The file is JSON, written whole or not at all: the baseline's id, what
    was seen, the table, and every record and file as it will be known.

    Parameters
    ----------
    path : Path
        The file, in the baseline's folder.
    run : Run
        The baseline.
    matched : Matched
        What the matching found.
    seen : _Seen
        What was read of the inputs.
    """
    content = {
        "run": run.run_id,
        "seen": dataclasses.asdict(seen),
        "table": [[label, count] for label, count in matched.table],
        "records": [_as_row(known) for known in matched.records],
        "files": [_as_row(known) for known in matched.files],
    }
    with (
        atomic_path(path) as temporary,
        temporary.open("w", encoding="utf-8") as written,
    ):
        json.dump(
            content,
            written,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )


def _read_rows(path: Path, run: Run) -> _Rows:
    """Read the rows an apply kept before it moved anything.

    Parameters
    ----------
    path : Path
        The file.
    run : Run
        The baseline, whose id the file must carry.

    Returns
    -------
    _Rows
        What it holds.

    Raises
    ------
    SyncStop
        If it is not there, cannot be read, is not JSON of the form
        :func:`_write_rows` writes, or is of another baseline.
    """
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        if content["run"] != run.run_id:
            raise ValueError(f"they are the rows of run {content['run']}")
        return _Rows(
            seen=_Seen(**content["seen"]),
            table=[(label, count) for label, count in content["table"]],
            records=[KnownRecord(**row) for row in content["records"]],
            files=[KnownFile(**row) for row in content["files"]],
        )
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise SyncStop(
            f"the rows of baseline {run.name}, kept in {path} before the folder was"
            f" moved, cannot be read: {error}; the baseline is left as it is"
        ) from error


@dataclass(frozen=True)
class _Done:
    """What an apply did, for its report and its line.

    Attributes
    ----------
    began : str or None
        When the apply began (the first event of kind ``applying``), in UTC;
        None if that is not recorded.
    ended : str
        When it ended, in UTC.
    folder : Path
        The folder adopted.
    mirror : Path
        The mirror it became.
    renamed, archived : int
        The files the plan renamed, and took to the archive.
    archive : Path
        The baseline's folder of the archive.
    held : int
        The files held, each hashed.
    held_bytes : int
        Their bytes, in all.
    catalog : Path
        The catalog written.
    records : int
        The records it holds.
    to_fetch : int
        The files to fetch.
    """

    began: str | None
    ended: str
    folder: Path
    mirror: Path
    renamed: int
    archived: int
    archive: Path
    held: int
    held_bytes: int
    catalog: Path
    records: int
    to_fetch: int

    def line(self, name: str, report: Path) -> str:
        """Say in one line what was done.

        Parameters
        ----------
        name : str
            The baseline's name.
        report : Path
            Its report.

        Returns
        -------
        str
            The files moved, hashed, the catalog and the report.
        """
        return (
            f"baseline {name} applied:"
            f" {common.counted(self.renamed + self.archived, 'file')} moved"
            f" ({self.renamed} renamed, {self.archived} to the archive),"
            f" {common.counted(self.held, 'file')} hashed"
            f" ({common.bytes_words(self.held_bytes)}), the catalog of"
            f" {common.counted(self.records, 'record')} written to {self.catalog};"
            f" the report is {report}"
        )

    def lines(self) -> list[str]:
        """Give the report's part "What was done".

        Returns
        -------
        list[str]
            An empty line, the title and one item a thing done.
        """
        archive = (
            f"{self.archived} to the archive {self.archive}, each with a line in"
            f" its manifest {self.archive / MANIFEST}"
            if self.archived
            else "none to the archive"
        )
        return [
            "",
            "What was done:",
            *common.wrapped(
                f"The apply began at {self.began or 'a time not recorded'} and"
                f" ended at {self.ended}.",
                "  ",
            ),
            *common.wrapped(
                f"The folder {self.folder} became the mirror {self.mirror}, by"
                " one rename.",
                "  ",
            ),
            *common.wrapped(
                f"{common.counted(self.renamed + self.archived, 'file')} moved:"
                f" {self.renamed} renamed in the mirror, {archive}.",
                "  ",
            ),
            *common.wrapped(
                f"{common.counted(self.held, 'held file')} hashed,"
                f" {common.bytes_words(self.held_bytes)} in all: the store keeps the length and"
                " the SHA-256 of each.",
                "  ",
            ),
            *common.wrapped(
                "The catalog of the records the store knows was written to"
                f" {self.catalog}: {common.counted(self.records, 'record')}.",
                "  ",
            ),
            *common.wrapped(
                f"{common.counted(self.to_fetch, 'file')} to fetch: the baseline's"
                " fetches stay pending in it, and the files are left to fetch;"
                " this version's gex sync run plans their fetch.",
                "  ",
            ),
        ]


def _action_words(action: Action) -> str:
    """Name an action of a plan for a person.

    Parameters
    ----------
    action : Action
        The action.

    Returns
    -------
    str
        ``<kind> <from> → <to> (<reason>)``.
    """
    source = action.source or _FROM_THE_SOURCE
    return (
        f"{action.kind} {source} → {action.target or 'the archive'} ({action.reason})"
    )


def _first_difference(planned: Sequence[Action], made: Sequence[Action]) -> str:
    """Say where a plan made again first differs from the stored plan.

    Parameters
    ----------
    planned : Sequence[Action]
        The stored plan.
    made : Sequence[Action]
        The plan made again.

    Returns
    -------
    str
        The first action that differs, as each plan has it.
    """
    for seq, (old, new) in enumerate(zip(planned, made, strict=False), start=1):
        if old != new:
            return (
                f"action {seq} is {_action_words(old)} in the plan, and"
                f" {_action_words(new)} now"
            )
    if len(planned) > len(made):
        return (
            f"the plan has {len(planned)} actions and the folder now gives"
            f" {len(made)}; action {len(made) + 1} of the plan is"
            f" {_action_words(planned[len(made)])}"
        )
    return (
        f"the plan has {len(planned)} actions and the folder now gives"
        f" {len(made)}; action {len(planned) + 1} would be"
        f" {_action_words(made[len(planned)])}"
    )


def _the_engine_takes(
    store: Store, run: Run, layout: SourceLayout, folder: Path, then: str
) -> None:
    """Have the engine look at a baseline's plan, its folder standing for the mirror.

    The look changes nothing (:func:`~geotech_extract.sync.apply.check_plan`).

    Parameters
    ----------
    store : Store
        The sync's store, which holds the plan.
    run : Run
        The baseline.
    layout : SourceLayout
        The source's folders.
    folder : Path
        The folder to adopt, where it stands.
    then : str
        What follows a refusal, and what a person does, for the words.

    Raises
    ------
    SyncStop
        If the engine would refuse the plan: in one line, that the folder
        cannot be adopted as it is, the engine's words (which name the
        action and its entry as the mirror would hold it), and ``then``.
    """
    try:
        check_plan(store, run, layout, mirror=folder)
    except ApplyStop as error:
        raise SyncStop(
            f"the folder {folder} cannot be adopted as it is ({error}); {then}"
        ) from error


def _the_store_takes(
    store: Store, run: Run, matched: matching.Matched, folder: Path, then: str
) -> None:
    """Put the rows the matching gives to the store's own checks, keeping none.

    The apply writes these rows only after the folder has moved, where a
    refusal could not be mended; so they are put to the checks before
    (:meth:`~geotech_extract.sync.store.Store.check_rows`, which leaves the
    store as it was).

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The baseline, which would write them.
    matched : Matched
        What the matching found: its records and files.
    folder : Path
        The folder to adopt, for the words.
    then : str
        What follows a refusal, and what a person does, for the words.

    Raises
    ------
    SyncStop
        If the store refuses a row: in one line, that the folder cannot be
        adopted as it is, the store's words (which name the record, or the
        file and its record, and why), and ``then``.
    """
    try:
        store.check_rows(run.run_id, matched.records, matched.files)
    except RowRefused as error:
        raise SyncStop(
            f"the folder {folder} cannot be adopted as it is ({error}); {then}"
        ) from error


def _absent_or_empty(path: Path) -> bool:
    """Tell whether nothing has a folder's name, or it is an empty folder.

    Parameters
    ----------
    path : Path
        The folder.

    Returns
    -------
    bool
        True if nothing has its name, or it is a folder by its own state
        that holds no entry; False if it holds one, or is not a folder (a
        symbolic link, a file).
    """
    try:
        state = os.lstat(path)
    except FileNotFoundError:
        return True
    if not stat.S_ISDIR(state.st_mode):
        return False
    with os.scandir(path) as entries:
        return next(entries, None) is None


def _holds_entries(path: Path, what: str) -> bool | None:
    """Tell whether a folder is there, and holds anything.

    Parameters
    ----------
    path : Path
        The folder.
    what : str
        What it is, for the words.

    Returns
    -------
    bool or None
        None if nothing has its name; else whether it holds an entry.

    Raises
    ------
    SyncStop
        If it is there and is not a folder by its own state (a symbolic
        link, a file).
    """
    try:
        state = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(state.st_mode):
        raise SyncStop(
            f"{what}, {path}, is not a folder: it is a symbolic link or a file; the"
            " baseline is left as it is"
        )
    with os.scandir(path) as entries:
        return next(entries, None) is not None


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
    groups: dict[tuple[str, str], list[Action]] = {}
    for action in actions:
        groups.setdefault((action.kind, action.reason), []).append(action)
    return sorted(
        groups.items(),
        key=lambda item: (
            model.KIND_ORDER.get(item[0][0], len(model.KIND_ORDER)),
            order.get(item[0][1], len(order)),
            item[0][1],
        ),
    )


def _baseline_report(
    store: Store,
    current: Run,
    matched: matching.Matched,
    seen: _Seen,
    layout: SourceLayout,
    *,
    listed_of_type: Mapping[str, int],
    now: float,
    done: "_Done | None" = None,
) -> str:
    """Write the report of a baseline, for the person who decides on it.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The baseline.
    matched : Matched
        What the matching found.
    seen : _Seen
        What the dry run read of its inputs.
    layout : SourceLayout
        The source's folders.
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.
    now : float
        The time of the dry run, or when the apply began, in seconds since
        the epoch.
    done : _Done or None
        What the apply did; None for the report of a dry run.

    Returns
    -------
    str
        The report: the baseline and the age of its listing; its inputs;
        the counts of records; the table, with its total; the records no
        longer listed whose folder holds files; the first lines of each
        kind and reason of the plan, as ``from → to``; for a dry run, what
        it costs on disk; what is left to fetch; once applied, what was
        done; the events; and, for a dry run, last, that nothing was
        changed.
    """
    run_id = current.run_id
    lines = common.wrapped(
        f"gex sync baseline, {'a dry run' if done is None else 'applied'}: run"
        f" {current.name} of {common.SOURCE}, begun {current.started_at}."
    )
    listed_at = common.listed_at(store, run_id)
    lines += common.wrapped(
        "When its listing was made is not recorded."
        if listed_at is None
        else f"Its listing was made at {listed_at},"
        f" {common.age_words(now - times.utc_seconds(listed_at))} before"
        f" {'this dry run' if done is None else 'the apply began'}"
        f" ({times.utc_text(now)})."
    )
    table = dict(matched.table)
    total = sum(table.values())
    to_fetch = table[matching.TO_FETCH]
    entries = total - to_fetch
    lines += [""]
    lines += common.wrapped(
        f"The folder: {seen.folder}, {common.counted(entries, 'entry', 'entries')}."
    )
    lines += common.wrapped(
        "Other names: none given."
        if seen.other_names is None
        else f"Other names: {seen.other_names},"
        f" {common.counted(seen.names, 'name')} of"
        f" {common.counted(seen.named_files, 'file')}."
    )
    lines += common.wrapped(
        "The earlier catalog: none given."
        if seen.earlier_catalog is None
        else f"The earlier catalog: {seen.earlier_catalog},"
        f" {common.counted(seen.earlier_records, 'record')}, {seen.published} of"
        " them Published there."
    )
    lines += [""]
    lines += common.count_lines(store, run_id, listed_of_type)
    statuses = Counter(record.status for record in matched.records)
    lines += common.wrapped(
        f"Records as they {'will be' if done is None else 'are now'} known:"
        f" {statuses[model.LISTED]} listed,"
        f" {statuses[model.NOT_LISTED]} no longer listed (those of the earlier"
        " catalog that the listing lacks: not Published there, or not given by"
        " NZGD when asked for)."
    )
    width = len(str(total))
    doing = "would do" if done is None else "did"
    lines += ["", f"What adopting the folder {doing}, a line for each outcome:"]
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
    if done is None:
        lines += common.wrapped(
            "On disk: nothing more is needed."
            f" {common.counted(renamed + archived, 'file')} would be moved"
            f" ({renamed} renamed, {archived} to the archive), and the folder"
            f" itself would become {layout.mirror}, each by a rename on one"
            " filesystem: no file is copied."
        )
    fetched = [known for known in matched.files if known.status == model.TO_FETCH]
    unsized = sum(known.listed_size is None for known in fetched)
    lines += common.wrapped(
        f"To fetch afterwards: {common.counted(len(fetched), 'file')},"
        f" {common.bytes_words(sum(known.listed_size or 0 for known in fetched))} as listed"
        + (f" ({unsized} of them without a listed size)" if unsized else "")
        + "; they are left to fetch after the baseline, and this version's gex"
        " sync run plans their fetch."
    )
    if done is not None:
        lines += done.lines()
    lines += common.event_lines(store, run_id)
    lines += ["", f"The run's log is {common.LOG_FILE} beside this report."]
    if done is None:
        lines += ["Nothing was changed. --apply carries this plan out."]
    return "\n".join(lines) + "\n"
