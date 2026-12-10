"""What ``gex sync run`` and ``gex sync verify`` share.

The two commands do many of the same things: they check the configuration,
read the API key, make the client of the API, open a run's log, note why a
call stopped, and write a report for a person. Each of these is here once,
so that both commands do it the same way. The names of a run's files
(``plan.tsv``, ``report.txt``, ``run.log``) and many kinds of event are
here too.

Where it sits in a run: ``sync/run.py`` and ``sync/verify.py`` call it at
each step of a call; ``sync/take_up.py``, ``sync/stops.py``, the reports
(``sync/report.py``, ``sync/verify_report.py``) and ``gex sync status``
(``sync/status.py``) use its names and its pieces of a report. It calls
the client (``sync/client.py``), the limiter, the store, the plan's file
(``plan.write_plan``), and ``credentials.get_secret`` to read the key.

When you would change it: when both commands need a new step done the same
way, or when the words of a refusal before a run must change (then change
the recipe that quotes them, ``docs/tasks/recover-a-stopped-sync.md``).

Be careful: the kinds of event here are stored, and ``gex sync status``
reads them by kind: never rename one (section 8 of
``docs/how-the-sync-works.md``). :func:`note_stop` stores the name of the
class of a stop with its words, and ``gex sync status`` reads it back.
:func:`read_key` reads the key only from the environment variable
:data:`KEY_VARIABLE`. Where the call would ask NZGD itself, it refuses a
practice data folder (:data:`PRACTICE_MARKER`) before it reads the key.

The details follow. The one source the sync knows and where its key is read
from; the names of the files in a run's folder and the kinds of event the
commands write; how the configuration's source is checked, the key read and the
client made; a run's log and the record of a stop; how a run is begun after one
that ended as stopped; and the pieces of a report for a person (lines wrapped
to its width, lists of records, the counts of a listing, the events).
"""

import errno
import logging
import os
import stat
import textwrap
import time
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import geotech_extract
from geotech_extract import times
from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.credentials import get_secret, redact
from geotech_extract.fileio import atomic_path
from geotech_extract.logs import RedactingFormatter
from geotech_extract.sync import model, plan
from geotech_extract.sync.client import NzgdApi, sendable_key
from geotech_extract.sync.errors import ListingInDoubt, SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.listing import EVENT_LISTED
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Transport, UrllibTransport
from geotech_extract.workspace import Workspace

_log = logging.getLogger(__name__)

SOURCE = "nzgd"
"""The one source ``gex sync`` knows."""
KEY_VARIABLE = "NZGD_API_KEY"
"""The environment variable that holds the API key."""
PRACTICE_MARKER = "practice-folder.txt"
"""The file that marks a practice data folder, ``<root>/nzgd/practice-folder.txt``,
beside ``state/``: a made-up sync, made by ``python -m tests.sync.practice`` for
the guides. :func:`read_key` never reads the key for such a folder. It is never
inside ``mirror/``, which the sync compares with NZGD's listing."""
PLAN_FILE = "plan.tsv"
"""The name of a run's plan, in the run's folder."""
REPORT_FILE = "report.txt"
"""The name of a run's report, in the run's folder."""
LOG_FILE = "run.log"
"""The name of a run's log, in the run's folder."""

EVENT_STOPPED = "stopped"
"""The kind of the event of a run that stopped before it ended."""
EVENT_STOPPED_AT = "stopped at record"
"""The kind of the event of a stop of the site met while a call worked on a record,
about that record (``sync/stops.py``): the record stops the run once."""
EVENT_TAKEN_UP = "taken up"
"""The kind of the event of a run taken up after a stop."""
EVENT_NEW_LISTING = "new listing"
"""The kind of the event of a run begun after the run before was ended as stopped."""
EVENT_ANSWERS_UNLISTED = "answers but is not listed"
"""The kind of the event of a known record that the listing lacks and that answers
when asked for directly: it is kept as known, its files as they are, and the
plan's safeguards name it."""
EVENT_REFUSED_UNLISTED = "refused but is not listed"
"""The kind of the event of a known record that the listing lacks and that the
source refuses (401, 403) when asked for directly while it accepts the key (the
count answers): it is kept as known, its files as they are, and the reports name
it apart; it trips no safeguard. Noted with the record's miss, in one transaction
(``Store.note_miss``): it is what tells it from a record that answers."""
EVENT_LET_THROUGH = "safeguards let through"
"""The kind of the event of a safeguard a plan trips, let through by
``--allow-large-plan``: one a safeguard, its words the finding."""

ABANDONED_BY_HAND = "abandoned by hand"
"""The note, and the kind of the event, of a run or a verify ended by ``--abandon``."""

_WAITS_FOR = {
    model.KIND_RUN: (model.KIND_BASELINE,),
    model.KIND_VERIFY: (model.KIND_RUN, model.KIND_BASELINE),
}
"""For the kinds of run of the commands, the kinds whose unfinished run the
command waits for: a run for a baseline (an adoption an earlier version began),
a verify for both, and nothing for a verify."""
_WHY_WAIT = {
    model.KIND_RUN: "since both write the plan and, later, the mirror",
    model.KIND_VERIFY: "since it changes the mirror whose files a verify checks",
}
"""Why a command of each kind waits, in the words of its refusal."""

_LOGGER = "geotech_extract.sync"
"""The logger whose records go to a run's log."""
_traceback_log = logging.getLogger(f"{_LOGGER}.traceback")
_traceback_log.propagate = False
_traceback_log.addHandler(logging.NullHandler())
"""The logger of a stop's traceback: to the run's log alone, not to standard error,
even outside a run's log (its handler that drops everything keeps the logging
module's last resort from writing it there)."""
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_WIDTH = 79
"""The longest line of a report, but for a path or a word longer than it."""
_NO_BREAK = "\ue000"
"""Holds the words of ``wrapped(whole=...)`` together while the lines are made.

A character of private use: textwrap breaks only at the spaces of ASCII,
and no text of a report holds it.
"""


def default_transport() -> Transport:
    """Make the transport of a run: the standard library's HTTPS client.

    Returns
    -------
    Transport
        A new :class:`~geotech_extract.sync.transport.UrllibTransport`.
    """
    return UrllibTransport()


def clock_text(clock: Callable[[], float]) -> Callable[[], str]:
    """Give a clock that tells the time in UTC, as a run writes it.

    Parameters
    ----------
    clock : Callable[[], float]
        The time, in seconds since the epoch.

    Returns
    -------
    Callable[[], str]
        Gives the clock's time, ``YYYY-MM-DDTHH:MM:SSZ``, each time it is
        asked.
    """
    return lambda: times.utc_text(clock())


def check_source(workspace: Workspace, config: RunConfig) -> None:
    """Refuse a configuration whose source ``gex sync`` does not know.

    Parameters
    ----------
    workspace : Workspace
        The workspace whose configuration names the source.
    config : RunConfig
        Its configuration.

    Raises
    ------
    ConfigError
        If the source is not ``nzgd``.
    """
    if config.source != SOURCE:
        raise ConfigError(
            f"gex sync knows only the source {SOURCE!r}; the configuration of"
            f" {workspace.root} names {config.source!r}"
        )


def read_key(layout: SourceLayout, transport: Transport | None) -> str:
    """Read the API key from the environment, unless the data folder is for practice.

    A practice data folder holds :data:`PRACTICE_MARKER` (as a file, a
    folder or a link, readable or not). ``gex sync run`` and ``gex sync
    verify`` never hand a transport of their own, so on such a folder they
    are refused here, before the key is read and before any run is begun or
    taken up: nothing is asked of NZGD. The practice command of the tests
    hands its made-up NZGD as the transport, and so it can run on its own
    folder. A call refused here begins, takes up or ends no run, but what
    its caller did first stays: the source's missing folders made, and a
    store of an older schema brought to this version's.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders: the marker is looked for in ``layout.root``.
    transport : Transport or None
        What the caller sends its requests with; None for NZGD itself (the
        standard library's HTTPS client).

    Returns
    -------
    str
        The key, which a request header can carry.

    Raises
    ------
    SyncStop
        If ``transport`` is None and the data folder holds the marker: the
        words say it is a practice data folder and name the practice
        command. Or if the key holds a character a request header cannot
        carry: the words hold nothing of the key, and no error is chained.
    MissingSecretError
        If ``NZGD_API_KEY`` is not set.
    """
    if transport is None and os.path.lexists(layout.root / PRACTICE_MARKER):
        raise SyncStop(
            f"{layout.root} is a practice data folder (it holds {PRACTICE_MARKER}):"
            f" gex sync never reads {KEY_VARIABLE} for it, so nothing is asked of"
            " NZGD. Practise this step with the practice command, from the"
            " repository: python -m tests.sync.practice run <the practice folder>."
            " Nothing was asked, and no run was changed"
        )
    key = get_secret(KEY_VARIABLE)
    if not sendable_key(key):
        raise SyncStop(
            f"the environment variable {KEY_VARIABLE} holds a character that"
            " cannot be sent in a request header (only visible ASCII"
            " characters can); nothing was asked"
        )
    return key


def make_client(
    store: Store,
    key: str,
    transport: Transport | None,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> NzgdApi:
    """Make the client of the API, its rate counted in the store.

    Parameters
    ----------
    store : Store
        The sync's store.
    key : str
        The API key, as :func:`read_key` gives it.
    transport : Transport or None
        What sends the requests; the standard library's HTTPS client if
        None.
    clock : Callable[[], float]
        The time, in seconds since the epoch, for the rate limit.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.

    Returns
    -------
    NzgdApi
        The client.
    """
    return NzgdApi(
        transport if transport is not None else default_transport(),
        key,
        Limiter(store, clock=clock, sleep=sleep),
        sleep=sleep,
    )


def counted(count: int, noun: str, plural: str | None = None) -> str:
    """Count things in words.

    Parameters
    ----------
    count : int
        How many.
    noun : str
        What, one of them (``action``).
    plural : str or None
        What, more than one (``entries``); the noun and ``s`` if None.

    Returns
    -------
    str
        ``1 action``, ``2 actions``, ``0 actions``, ...
    """
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {plural if plural is not None else noun + 's'}"


def named_types(types: Collection[str]) -> str:
    """Name types of record for a person.

    Parameters
    ----------
    types : Collection[str]
        The types.

    Returns
    -------
    str
        ``CPT, SCP``; ``none`` if there are none.
    """
    return ", ".join(types) if types else "none"


@contextmanager
def run_log(path: Path) -> Generator[None]:
    """Send the records of the sync's loggers to a run's log for a block.

    The log takes the records of level INFO and above, whatever the caller
    set: the logger ``geotech_extract.sync`` is set to INFO for the block if
    it lets less through, and its level is put back after. The log is
    opened without following a symbolic link at its name.

    Parameters
    ----------
    path : Path
        The run's log; added to if it is there.

    Yields
    ------
    None
        Control, while the records go to the log.

    Raises
    ------
    SyncStop
        If a symbolic link is at the log's name: nothing is written through
        it.
    """
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o666)
    except OSError as error:
        if error.errno != errno.ELOOP:
            raise
        raise SyncStop(
            f"the run's log {path} is a symbolic link, which is not followed:"
            " nothing is written through it; a person removes it, then gives the"
            " command again"
        ) from None
    stream = os.fdopen(descriptor, "a", encoding="utf-8")
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.INFO)
    formatter = RedactingFormatter(_LOG_FORMAT, datefmt=times.UTC_FORMAT)
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    logger = logging.getLogger(_LOGGER)
    level = logger.level
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    _traceback_log.addHandler(handler)
    try:
        yield
    finally:
        _traceback_log.removeHandler(handler)
        logger.removeHandler(handler)
        logger.setLevel(level)
        handler.close()
        stream.close()


def _refuse_a_link(path: Path) -> None:
    """Refuse a run's folder that is there and is not a folder itself.

    Parameters
    ----------
    path : Path
        The run's folder.

    Raises
    ------
    SyncStop
        If a symbolic link (to a folder or not) or a file is at its name.
    """
    state = os.lstat(path)
    if not stat.S_ISDIR(state.st_mode):
        raise SyncStop(
            f"the run's folder {path} is a symbolic link or a file, not a folder:"
            " nothing is written through it; a person removes it, then gives the"
            " command again"
        )


def run_folder(layout: SourceLayout, name: str) -> Path:
    """Make a run's folder, ``state/runs/<run>``, if absent, and give it: a folder itself.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    name : str
        The run's name.

    Returns
    -------
    Path
        The run's folder.

    Raises
    ------
    SyncStop
        If a symbolic link or a file is at its name: nothing is written
        through it.
    """
    path = layout.run_dir(name)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        pass  # A link that names nothing, or a file: refused below.
    _refuse_a_link(path)
    return path


def existing_run_folder(layout: SourceLayout, name: str) -> Path | None:
    """Give a run's folder if it is there: a folder itself.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    name : str
        The run's name.

    Returns
    -------
    Path or None
        The run's folder; None if nothing is at its name.

    Raises
    ------
    SyncStop
        If a symbolic link or a file is at its name: nothing is written
        through it.
    """
    path = layout.run_dir(name)
    try:
        _refuse_a_link(path)
    except FileNotFoundError:
        return None
    return path


def stop_words(error: BaseException) -> str:
    """Say what stopped a run, as its report and its event say it.

    Parameters
    ----------
    error : BaseException
        What stopped it.

    Returns
    -------
    str
        ``<its class's name>: <its words>``, or its class's name alone if it
        has no words.
    """
    detail = str(error)
    return type(error).__name__ + (f": {detail}" if detail else "")


def run_ended(store: Store, run: Run) -> bool:
    """Tell whether a run has ended, as far as the store can say.

    Parameters
    ----------
    store : Store
        The sync's store.
    run : Run
        The run.

    Returns
    -------
    bool
        True if it is no longer the unfinished run of its kind; False if
        it is, or the store cannot be read.
    """
    try:
        return store.current_phase(run) is None
    except StoreError:
        return False


def note_stop(
    store: Store,
    current: Run,
    phase: str,
    error: BaseException,
    now: Callable[[], str],
    *,
    command: str,
) -> None:
    """Record why a run stopped, where the store can still be written.

    A run whose listing is in doubt (:class:`ListingInDoubt`) is ended as
    :data:`~geotech_extract.sync.model.STOPPED`, its note saying why, so
    that the next lists again; any other is left unfinished at its phase,
    for the next to take up. The traceback goes to the run's log alone.

    Parameters
    ----------
    store : Store
        The sync's store.
    current : Run
        The run, of kind ``run`` or ``verify``; its kind and
        name begin the warning.
    phase : str
        The phase it is at.
    error : BaseException
        What stopped it.
    now : Callable[[], str]
        The time, in UTC.
    command : str
        The command that takes it up, or lists again (``gex sync run``).
    """
    words = f"in phase {phase}, {stop_words(error)}"
    in_doubt = isinstance(error, ListingInDoubt)
    then = (
        f"it is ended, since its listing is in doubt, and the next {command}"
        " lists the source again"
        if in_doubt
        else f"it is left unfinished, and the next {command} takes it up"
    )
    # Words that end with a full stop are followed by a sentence of its own.
    joined = f" {then[0].upper()}{then[1:]}" if words.endswith(".") else f"; {then}"
    _log.warning("%s %s stopped %s%s", current.kind, current.name, words, joined)
    # The traceback goes to the run's log alone: this logger does not
    # propagate, so standard error keeps the one line above.
    _traceback_log.error("traceback of the stop", exc_info=error)
    try:
        store.add_event(current.run_id, EVENT_STOPPED, words, now=now())
        if in_doubt:
            store.end_run(current.run_id, model.STOPPED, now(), note=error.note)
    except StoreError as failure:
        _log.warning("the stop could not be recorded: %s", failure)


def abandon_run(
    store: Store,
    layout: SourceLayout,
    unfinished: Run,
    words: str,
    clock: Callable[[], float],
    *,
    log: logging.Logger,
    write_stopped: Callable[..., None],
) -> None:
    """End a run abandoned by hand: its end, its event, its log and its report.

    The run's folder is found first; then the run is ended as
    :data:`~geotech_extract.sync.model.STOPPED`, its note
    :data:`ABANDONED_BY_HAND`, then the event of that kind is added; then, if
    the run has a folder, a line of its log says so and its report, stopped,
    takes the place of its report.

    Parameters
    ----------
    store : Store
        The sync's store, held under the source's lock.
    layout : SourceLayout
        The source's folders.
    unfinished : Run
        The run, not ended.
    words : str
        What was done, for its event, its log and its report.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    log : logging.Logger
        The command's logger: a run's log names it.
    write_stopped : Callable[..., None]
        Writes the report of the run stopped (``report.write_stopped`` or
        ``verify_report.write_stopped``).

    Raises
    ------
    SyncStop
        If a symbolic link or a file is at the name of the run's folder:
        nothing is changed.
    StoreError
        If the store refuses a write.
    """
    run_dir = existing_run_folder(layout, unfinished.name)
    now = times.utc_text(clock())
    store.end_run(unfinished.run_id, model.STOPPED, now, note=ABANDONED_BY_HAND)
    store.add_event(unfinished.run_id, ABANDONED_BY_HAND, words, now=now)
    if run_dir is not None:
        with run_log(run_dir / LOG_FILE):
            log.info("%s %s: %s", unfinished.kind, unfinished.name, words)
            write_stopped(store, unfinished, layout, stopped=words)


def begin_run(store: Store, kind: str, now: str, types: Collection[str]) -> Run:
    """Begin a run of a kind, saying so if the last of its kind ended as stopped.

    Parameters
    ----------
    store : Store
        The sync's store.
    kind : str
        The kind of run, ``run``.
    now : str
        The time, in UTC.
    types : Collection[str]
        The configured types of record.

    Returns
    -------
    Run
        The run, begun with the configured types (sorted, each once); with
        an event of kind ``new listing`` that names the run of its kind that
        ended last and its note, if that one was ended as stopped.

    Raises
    ------
    StoreError
        If the store refuses a write.
    """
    before = store.last_ended_run(kind)
    begun = store.begin_run(
        kind, geotech_extract.__version__, now, types=tuple(sorted(set(types)))
    )
    if before is not None and before[0].phase == model.STOPPED:
        ended, note = before
        store.add_event(
            begun.run_id,
            EVENT_NEW_LISTING,
            f"run {ended.name} was ended as stopped ({note}); this run lists"
            " the source again",
            now=now,
        )
    return begun


def refuse_while_another_waits(store: Store, kind: str) -> None:
    """Refuse a command while a run it waits for has not ended.

    Nothing is asked before: a run waits for a baseline (an adoption of a
    folder begun by an earlier version: both write the plan and, later, the
    mirror), a verify for both; nothing waits for a verify.

    Parameters
    ----------
    store : Store
        The sync's store.
    kind : str
        The kind of run of the command, ``run`` or ``verify``.

    Raises
    ------
    SyncStop
        If a run of a kind it waits for has not ended: the words name that
        run and why the command waits, say that nothing was asked, and, for
        a baseline, that the earlier version that began it must finish or
        abandon it.
    StoreError
        If the store cannot be read.
    """
    for other in _WAITS_FOR[kind]:
        unfinished = store.unfinished_run(other)
        if unfinished is None:
            continue
        waits = f"a {kind} waits for it, {_WHY_WAIT[kind]}; nothing was asked"
        if unfinished.kind == model.KIND_BASELINE:
            left = model.adoption_left(store.package_version(unfinished.run_id))
            raise SyncStop(
                f"the baseline {unfinished.name} has not ended (it is at phase"
                f" {unfinished.phase}); {waits}. {left}: with that version, gex sync"
                " baseline --apply carries out its plan, once a dry run has made"
                " it, or goes on with it; or gex sync baseline --abandon ends it,"
                " while its folder has not moved"
            )
        raise SyncStop(f"{unfinished.kind} {unfinished.name} has not ended; {waits}")


def unlisted(store: Store, run_id: int) -> tuple[list[int], list[int]]:
    """Give the known records a run's listing lacked that answer, and those refused.

    Each is a miss the run noted as answered (``Store.misses``): one with an
    event :data:`EVENT_REFUSED_UNLISTED` about it in the run is refused while
    the key is accepted, any other answers. The event is noted with the miss,
    so a run taken up tells them apart as it did.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.

    Returns
    -------
    tuple[list[int], list[int]]
        The ids of those that answer, and of those refused, each ascending.
    """
    answering: list[int] = []
    refused: list[int] = []
    for record_id, answered in sorted(store.misses(run_id).items()):
        if not answered:
            continue
        if store.has_event(run_id, EVENT_REFUSED_UNLISTED, record_id=record_id):
            refused.append(record_id)
        else:
            answering.append(record_id)
    return answering, refused


def listed_of_type(store: Store, run_id: int, types: Collection[str]) -> dict[str, int]:
    """Count a run's listed records of each configured type.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    types : Collection[str]
        The configured types, in order.

    Returns
    -------
    dict[str, int]
        For each configured type, in order and once, how many records the
        listing gave of it (0 for none).
    """
    listed = store.listed_of_type(run_id)
    return {
        record_type: listed.get(record_type, 0) for record_type in dict.fromkeys(types)
    }


def write_plan_and_report(folder: Path, actions: Sequence[Action], report: str) -> None:
    """Write a plan and its report into a run's folder, each whole or not at all.

    Parameters
    ----------
    folder : Path
        The run's folder.
    actions : Sequence[Action]
        The plan, written to :data:`PLAN_FILE` in place of any there.
    report : str
        The report, written redacted to :data:`REPORT_FILE` in place of any
        there.
    """
    plan.write_plan(folder / PLAN_FILE, actions)
    write_report(folder, report)


def try_write_report(
    log: logging.Logger, folder: Path, build: Callable[[], str], what: str
) -> None:
    """Write a report into a run's folder, or say in the log why it cannot be.

    For the report of a run that stopped, or is under way: a failure to
    make or write it never hides what stopped the run.

    Parameters
    ----------
    log : logging.Logger
        The caller's logger: a run's log names it.
    folder : Path
        The run's folder.
    build : Callable[[], str]
        Makes the report.
    what : str
        The run, for the words of the log (``run <name>``).
    """
    try:
        write_report(folder, build())
    except Exception as failure:  # noqa: BLE001 - what stopped the run goes up
        log.warning("the report of %s cannot be written: %s", what, failure)


def write_report(folder: Path, report: str) -> None:
    """Write a report into a run's folder, whole or not at all.

    Parameters
    ----------
    folder : Path
        The run's folder.
    report : str
        The report, written redacted to :data:`REPORT_FILE` in place of any
        there.
    """
    with atomic_path(folder / REPORT_FILE) as temporary:
        temporary.write_text(redact(report), encoding="utf-8")


def listed_at(store: Store, run_id: int) -> str | None:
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
    last = store.last_event(run_id, (EVENT_LISTED,))
    return None if last is None else last[0]


def age_words(seconds: float) -> str:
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
        return f"{counted(days, 'day')} {counted(hours, 'hour')}"
    if hours:
        return f"{counted(hours, 'hour')} {counted(minutes, 'minute')}"
    return counted(minutes, "minute")


def bytes_words(count: int) -> str:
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


def wrapped(text: str, indent: str = "", *, whole: Collection[str] = ()) -> list[str]:
    """Break a paragraph into the lines of a report.

    Parameters
    ----------
    text : str
        The paragraph.
    indent : str
        What each line begins with. An indented paragraph is an item of a
        list: its lines after the first are indented two spaces more.
    whole : Collection[str]
        Words that are not broken over two lines, such as those that a
        recipe tells the reader to search for (``ended as done``).

    Returns
    -------
    list[str]
        Its lines.
    """
    for words in whole:
        text = text.replace(words, words.replace(" ", _NO_BREAK))
    lines = textwrap.wrap(
        text,
        width=_WIDTH,
        initial_indent=indent,
        subsequent_indent=indent + "  " if indent else "",
        break_long_words=False,
        break_on_hyphens=False,
    )
    return [line.replace(_NO_BREAK, " ") for line in lines]


def id_lines(title: str, record_ids: Collection[int]) -> list[str]:
    """List records under a title.

    Parameters
    ----------
    title : str
        What they are.
    record_ids : Collection[int]
        Their ids, in order.

    Returns
    -------
    list[str]
        ``<title>: none.``, or ``<title> (<count>):`` and the ids.
    """
    if not record_ids:
        return [f"{title}: none."]
    return [
        f"{title} ({len(record_ids)}):",
        *wrapped(", ".join(str(record_id) for record_id in record_ids), "  "),
    ]


def count_lines(store: Store, run_id: int, of_type: Mapping[str, int]) -> list[str]:
    """Say what the source counted and what the listing gave, for a report.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.

    Returns
    -------
    list[str]
        The lines of ``NZGD counted <before> records before the listing and
        <after> after it; the listing gave <listed>.``, then those of the
        listed records of each configured type.
    """
    before, after = store.counts(run_id)
    lines = wrapped(
        f"NZGD counted {before} records before the listing and {after} after"
        f" it; the listing gave {store.listed_count(run_id)}."
    )
    lines += wrapped(
        "Listed records of each configured type: "
        + (
            ", ".join(f"{name} {count}" for name, count in of_type.items())
            or "none is configured"
        )
        + "."
    )
    return lines


def event_lines(
    store: Store, run_id: int, *, counted_only: Collection[str] = ()
) -> list[str]:
    """List a run's events, for its report.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    counted_only : Collection[str]
        The kinds of event that are counted, not listed (there may be one
        for each held file).

    Returns
    -------
    list[str]
        An empty line, then ``Events (<count>):`` and one item an event (its
        time, kind, record and file, and words), or ``Events: none.``; the
        events of a kind counted only are left out of both, and an item
        after the title says how many of each there were, if any. The
        events are counted by the store and the others read as a stream,
        once: only the lines are held.
    """
    tally = {kind: events for kind, (events, _) in store.event_counts(run_id).items()}
    listed = sum(n for kind, n in tally.items() if kind not in counted_only)
    lines = ["", f"Events ({listed}):" if listed else "Events: none."]
    for kind in dict.fromkeys(counted_only):
        if tally.get(kind):
            lines += wrapped(
                f"and {counted(tally[kind], 'event')} of kind {kind!r}, counted"
                " and not listed",
                "  ",
            )
    events = store.stream_events(run_id, leaving_out=counted_only)
    for at, kind, record_id, file_id, words in events:
        about = ", ".join(
            part
            for part in (
                f"record {record_id}" if record_id is not None else "",
                f"file {file_id}" if file_id is not None else "",
            )
            if part
        )
        lines += wrapped(f"{at} {kind}{f' ({about})' if about else ''}: {words}", "  ")
    return lines
