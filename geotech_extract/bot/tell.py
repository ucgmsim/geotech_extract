"""The messages of the bot in Slack: which message to post, and the posting.

When the bot stops for a person, no one knows until someone looks. After each
weekly firing, the service starts ``gex bot tell`` (the line ``ExecStopPost``
of ``gex-bot.service``). It reads what the firing left, chooses one message
and posts it to the team's Slack channel. A week with no message tells that
the bot did not run at all.

``gex bot tell`` is not a part of the firing. It starts no child, takes no
lock, and writes no file. A fault of Slack can never touch the sync, a build
or an upload. Without ``--test`` it always ends with status 0, so that the
result of the service stays what the firing gave.

The address of the channel (an incoming webhook of Slack) is a secret. It
is the only line of ``secret/slack_webhook`` in the bot's folder. It is
registered with :mod:`geotech_extract.credentials`, so that ``redact`` takes
it out of any text. It is never put into a message, an error or a log. An
error of the request is told by its class, or by the HTTP status number.

Which message (:func:`choose`). "Fresh" means that the last firing ended at
most 15 minutes from now (before or after). The rows, in this order:

1. The settings or the memory cannot be read: say so.
2. Not fresh, and the service ended well (or no result is given): nothing
   ran, or another firing held the bot's lock. Post nothing.
3. Not fresh, and the service did not end well: an unexpected error.
4. Fresh, and the exit status is 143: the bot was told to stop.
5. Fresh, and a note is there, and no firing has passed since it: a person
   is needed.
6. The same, and firings have passed since: a person is still needed.
7. Fresh, no note, and the exit status is not 0: an unexpected error.
8. Fresh, status 0, and a version went up in this firing: say which.
9. Fresh, status 0, no build is due, and no work is waiting: all is well.
   This is the ONLY row that says it. ``firing.py`` ends with status 0 in
   several ways that are not well (a holder of the sync's lock, a failed
   upload that is tried again, a wait for NZGD).
10. Fresh, status 0, anything else: say what the bot left for its next
    start. A way of ending that someone adds to ``firing.py`` later falls
    here by itself.

Which messages name people. The messages that need a person (rows 1, 3, 5, 6
and 7) can begin with a Slack mention of each person that the file
``slack_mention`` in the bot's folder lists. The file is not a secret. A
person writes it. Each line is one Slack member id (``U`` or ``W``, then
capital letters and digits) and nothing else; an empty line and a line that
begins with ``#`` are skipped; at most ten ids, and at most 2,000 bytes (a
longer file is refused whole, never read in part). Where the file is not there,
the messages are what they are without it. Where it cannot be used, a message
that needs a person begins with ``NO_ONE_NAMED`` and the others do not change.
The rows 4, 8, 9 and 10 never name anyone. A text of the memory is escaped
(``_line``), so it can never name anybody.

What is posted. Every ``reason``, ``did`` and version name is made safe
(``words.safe``), put on one line, has each full path replaced by ``(a path)``,
and is escaped as Slack asks. The ``words`` of the note (what the package
said) are never posted. The whole message has at most 1,500 characters.

When you would change it: a new message is a new row of :func:`choose` and a
new test in ``tests/bot/test_tell.py``. Be careful with every text that comes
from the memory: it can name a file or a person. Never post it as it is.
"""

import contextlib
import http.client
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from geotech_extract.bot import memory as bot_memory
from geotech_extract.bot import settings as bot_settings
from geotech_extract.bot import words
from geotech_extract.bot.memory import Memory, Note
from geotech_extract.config import ConfigError, load_config
from geotech_extract.credentials import register_secret
from geotech_extract.sql import connect_writing_nothing
from geotech_extract.sync import model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.transport import _RefuseRedirects
from geotech_extract.times import utc_seconds
from geotech_extract.workspace import Workspace

ADDRESS_FILE = Path("secret") / "slack_webhook"
"""Where the address is kept, under the bot's folder."""

ADDRESS_START = "https://hooks.slack.com/services/"
"""What every address of an incoming webhook of Slack begins with."""

_ADDRESS = re.compile(re.escape(ADDRESS_START) + r"[A-Za-z0-9/]+")

TEST_TEXT = "A test message from the bot of geotech_extract: the messages work."
"""The message of ``gex bot tell --test``."""

MAX_CHARS = 1500
"""The most characters of a message."""

FRESH_SECONDS = 15 * 60
"""A firing is fresh if it ended at most so many seconds from now."""

TIMEOUT = 10
"""The longest wait for Slack, in seconds, at each step."""

WAITS = (5, 30)
"""The seconds to wait after the first and after the second failed try."""

PAGE = "https://github.com/ucgmsim/geotech_extract/blob/main/"
"""Where the pages of the guides can be read."""

MENTION_FILE = Path("slack_mention")
"""The file of the people to name, in the bot's folder. It is not a secret."""

NO_ONE_NAMED = "(The file slack_mention cannot be used, so this message names no one.)"
"""Where a message needs a person and the file cannot be used."""

_MEMBER_ID = re.compile(r"[UW][A-Z0-9]{5,20}")
_MOST_IDS = 10
_MOST_BYTES = 2000

_READ = re.compile(r"docs/[A-Za-z0-9_./-]+\.md(?:#[A-Za-z0-9_-]+)?")
_PATH = re.compile(r"(?<![\w:/.<-])~?/[^\s)\]}'\",;]*")
_PARTIAL_ENTITY = re.compile(r"&[a-z]{0,3}$")

ROW_1 = (
    "The bot could not read its settings or its memory. "
    "Look at it on its machine: gex bot status."
)
ROW_3 = (
    "The bot ended with an error it did not expect. "
    "Look at the journal of its service on its machine."
)
ROW_4 = (
    "The bot was told to stop, so this run ended early. It goes on at its next start."
)
_ENDED_WELL = ("success", None)
"""What ``SERVICE_RESULT`` is where the service ended well, or where none is given."""


class AddressError(Exception):
    """The address cannot be used. The words never hold any part of its file."""


class MentionError(Exception):
    """The file ``slack_mention`` cannot be used. The words never hold its content."""


class TellError(Exception):
    """Slack did not take the message. The words hold a class or a status, no address."""


class _Opener(Protocol):
    """What :func:`send` needs of an opener: the ``open`` of ``urllib``."""

    def open(
        self,
        request: urllib.request.Request,
        /,
        data: Any = None,
        timeout: float | None = None,
    ) -> Any:
        """Send a request and give the answer, a context manager.

        Parameters
        ----------
        request : urllib.request.Request
            The request.
        data : Any
            Not used: the request holds its body.
        timeout : float or None
            The longest wait, in seconds.
        """


# ---- the address -----------------------------------------------------------


def register(address: str) -> None:
    """Make ``redact`` take the address, and each long part of it, out of any text.

    Parameters
    ----------
    address : str
        The address of the webhook.
    """
    register_secret(address)
    for part in address.removeprefix(ADDRESS_START).split("/"):
        if len(part) >= 6:
            register_secret(part)


def read_address(folder: Path) -> str | None:
    """Read the address from ``secret/slack_webhook`` in the bot's folder.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    str or None
        The address, which is registered as a secret; None if there is no
        file.

    Raises
    ------
    AddressError
        If the file cannot be read, or does not hold one Slack address and
        nothing else. The words say that and never hold what the file holds.
    """
    path = folder / ADDRESS_FILE
    try:
        with path.open("rb") as stream:
            raw = stream.read(2000)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        raise AddressError(
            f"The file {ADDRESS_FILE} cannot be read ({type(error).__name__})."
        ) from None
    try:
        text = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        text = ""
    if not _ADDRESS.fullmatch(text):
        raise AddressError(
            f"The file {ADDRESS_FILE} does not hold a Slack address."
        ) from None
    register(text)
    return text


# ---- the people to name ------------------------------------------------------


def read_mention(folder: Path) -> tuple[str, ...]:
    """Read the Slack member ids from ``slack_mention`` in the bot's folder.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    tuple[str, ...]
        The ids, each once, in the order of the file; empty if there is no
        file.

    Raises
    ------
    MentionError
        If the file cannot be read, or is not in the form: one member id on
        each line, empty lines and lines that begin with ``#`` skipped, one
        id at least and ten at most, 2,000 bytes at most. The words never
        hold what the file holds.
    """
    try:
        with (folder / MENTION_FILE).open("rb") as stream:
            # One byte more than the limit, to see a file that is too long.
            raw = stream.read(_MOST_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return ()
    except OSError as error:
        raise MentionError(
            f"The file {MENTION_FILE} cannot be read ({type(error).__name__})."
        ) from None
    wrong = MentionError(
        f"The file {MENTION_FILE} does not hold Slack member ids, one on each line."
    )
    if len(raw) > _MOST_BYTES:
        # A line that the limit cut could look like the id of another person.
        raise wrong
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeDecodeError:
        raise wrong from None
    ids: dict[str, None] = {}
    for line in (each.strip() for each in lines):
        if not line or line.startswith("#"):
            continue
        if not _MEMBER_ID.fullmatch(line):
            raise wrong
        ids[line] = None
    if not 1 <= len(ids) <= _MOST_IDS:
        raise wrong
    return tuple(ids)


def mention_text(ids: Sequence[str]) -> str:
    """Make the Slack mention of some people.

    Parameters
    ----------
    ids : Sequence[str]
        Slack member ids.

    Returns
    -------
    str
        ``<@U1> <@U2>``, one space between; an empty text for no id.
    """
    return " ".join(f"<@{each}>" for each in ids)


# ---- the count of files -----------------------------------------------------


def sync_folder_of(sync_workspace: Path) -> Path | None:
    """Find the sync's folder from the sync's workspace, writing nothing.

    Parameters
    ----------
    sync_workspace : Path
        The workspace of the sync, as ``bot.toml`` names it.

    Returns
    -------
    Path or None
        The folder of the source, ``<root>/nzgd``; None if the configuration
        cannot be used.
    """
    try:
        workspace = Workspace(sync_workspace)
        layout = source_layout(workspace, load_config(workspace.config_path))
    except (ConfigError, OSError, ValueError, KeyError, TypeError):
        return None
    return layout.root.resolve()


def count_new_files(sync_folder: Path, since: str) -> int | None:
    """Count the files that the runs of the sync fetched since a time.

    The store is read as ``upload.runs_to_copy`` reads it: nothing is
    written, and nothing is made beside it.

    Parameters
    ----------
    sync_folder : Path
        The sync's folder.
    since : str
        A time in UTC (``YYYY-MM-DDTHH:MM:SSZ``): when the firing began.

    Returns
    -------
    int or None
        The actions of the kind ``fetch`` that are done, of the runs of the
        kind ``run`` that began at or after ``since``; None if ``since`` is
        no time or the store cannot be read.
    """
    try:
        utc_seconds(since)
        with contextlib.closing(
            connect_writing_nothing(SourceLayout(sync_folder).store, timeout=5)
        ) as store:
            row = store.execute(
                "SELECT count(*) FROM action JOIN run USING (run_id)"
                " WHERE action.kind = ? AND action.done_at IS NOT NULL"
                " AND run.kind = ? AND run.started_at >= ?",
                (model.FETCH, model.KIND_RUN, since),
            ).fetchone()
    except (sqlite3.Error, OSError, SyncStop, ValueError, TypeError):
        return None
    return int(row[0])


def files_text(count: int | None) -> str:
    """Say a count of files in a sentence.

    Parameters
    ----------
    count : int or None
        The count.

    Returns
    -------
    str
        ``No new files from NZGD.``, ``1 new file from NZGD.`` or ``<n> new
        files from NZGD.``; an empty text if the count is None.
    """
    if count is None:
        return ""
    if count == 0:
        return "No new files from NZGD."
    return f"{count} new file{'' if count == 1 else 's'} from NZGD."


# ---- which message ----------------------------------------------------------


def _escape(text: str) -> str:
    """Escape a text as Slack asks: ``&``, ``<`` and ``>``.

    Parameters
    ----------
    text : str
        The text.

    Returns
    -------
    str
        The text with each ``&``, ``<`` and ``>`` as an escape.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _line(text: object) -> str:
    """Make a text from the memory fit to post.

    Parameters
    ----------
    text : object
        Any text of the memory (a reason, a line of a firing, a name).

    Returns
    -------
    str
        The text made safe by ``words.safe``, on one line, with each full
        path replaced by ``(a path)``, and escaped for Slack.
    """
    one = " ".join(words.safe(str(text)).split())
    return _escape(_PATH.sub("(a path)", one))


def _cut(text: str, limit: int) -> str:
    """Cut a text to at most ``limit`` characters, never inside an escape.

    Parameters
    ----------
    text : str
        The text, already escaped.
    limit : int
        The most characters.

    Returns
    -------
    str
        The text; if it was cut, it ends with ``...``.
    """
    if len(text) <= limit:
        return text
    cut = _PARTIAL_ENTITY.sub("", text[: max(limit - 3, 0)]).rstrip()
    return cut + "..."


def _finish(head: str, link: str = "", mention: str = "") -> str:
    """Join a mention, a text and its link, so that the whole fits in ``MAX_CHARS``.

    Parameters
    ----------
    head : str
        The text, already escaped.
    link : str
        The link, or an empty text. It is never cut.
    mention : str
        The mention, or an empty text. It is never cut or escaped.

    Returns
    -------
    str
        The mention and a space (if there is a mention), the text (cut if
        need be), a space, and the link (if there is one).
    """
    front = f"{mention} " if mention else ""
    room = MAX_CHARS - len(front) - (len(link) + 1 if link else 0)
    cut = _cut(head, max(room, 0))
    return f"{front}{cut} {link}" if link else f"{front}{cut}"


def _link(note: Note) -> str:
    """Make the link to the page that the note names.

    Parameters
    ----------
    note : Note
        The note.

    Returns
    -------
    str
        The link in the form of Slack; an empty text if the note names no page
        of the guides.
    """
    read = note.read
    if isinstance(read, str) and _READ.fullmatch(read):
        return f"<{PAGE}{read}|What to do>"
    return ""


def _seconds(text: object) -> float | None:
    """Read a time of the memory.

    Parameters
    ----------
    text : object
        What the memory holds as a time; it may be anything.

    Returns
    -------
    float or None
        Seconds since the epoch; None if it is not a time.
    """
    try:
        return utc_seconds(text)  # ty: ignore[invalid-argument-type]
    except (ValueError, TypeError):
        return None


def is_fresh(kept: Memory, now: float) -> bool:
    """Tell whether the last firing ended within 15 minutes of now.

    Parameters
    ----------
    kept : Memory
        What the bot remembers.
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    bool
        False if there is no last firing, its end is no time, or the clock
        is far from it (either way).
    """
    last = kept.last_firing
    if last is None:
        return False
    ended = _seconds(last.ended)
    return ended is not None and abs(now - ended) <= FRESH_SECONDS


def _a_version_went_up(kept: Memory) -> bool:
    """Tell whether the last firing put a version up (row 8).

    A build that no storage took (the line of the firing says ``nothing went
    up``) is not one.

    Parameters
    ----------
    kept : Memory
        What the bot remembers.

    Returns
    -------
    bool
        True if the last version went up at or after the start of the firing.
    """
    last, version = kept.last_firing, kept.last_version
    if last is None or version is None or "nothing went up" in str(last.did):
        return False
    began, up = _seconds(last.began), _seconds(version.uploaded_at)
    return began is not None and up is not None and up >= began


def _sentence(text: str) -> str:
    """Make words a sentence: a capital letter first, and a full stop at the end.

    Parameters
    ----------
    text : str
        The words.

    Returns
    -------
    str
        The sentence.
    """
    if not text:
        return text
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def choose(
    kept: Memory | None,
    note: Note | None,
    service_result: str | None,
    now: float,
    new_files: int | None,
    mention: str = "",
) -> str | None:
    """Choose the message of this firing (the table of the module's text).

    Parameters
    ----------
    kept : Memory or None
        What the bot remembers; None if the settings or the memory could not
        be read.
    note : Note or None
        The note that asks for a person, if there is one.
    service_result : str or None
        ``SERVICE_RESULT`` that systemd gives to ``ExecStopPost``
        (``success``, ``exit-code``, ``signal``, ``timeout``, ...); None or
        empty where it is not given.
    now : float
        The time, in seconds since the epoch.
    new_files : int or None
        The files that the sync fetched in this firing; None if not known.
    mention : str
        The mention of the people to name (:func:`mention_text`), or an
        empty text. The messages of rows 1, 3, 5, 6 and 7 begin with it and
        a space; no other message holds it.

    Returns
    -------
    str or None
        The message; None if there is nothing to tell.
    """
    front = f"{mention} " if mention else ""
    if kept is None:
        return front + ROW_1
    failed = (service_result or None) not in _ENDED_WELL
    last = kept.last_firing
    if last is None or not is_fresh(kept, now):
        return front + ROW_3 if failed else None
    if last.exit_status == 143:
        return ROW_4
    if note is not None:
        link = _link(note)
        if kept.firings_waiting > 0:
            head = (
                f"The bot still needs a person, since {_line(str(note.at)[:10])}. "
                f"Firings that gave no command since then: {kept.firings_waiting}. "
                f"{_line(note.reason)}"
            )
        else:
            head = f"The bot needs a person: {_line(note.reason)}"
        return _finish(head, link, mention)
    if last.exit_status != 0:
        return front + ROW_3
    count = files_text(new_files)
    if _a_version_went_up(kept):
        assert kept.last_version is not None
        second = (
            "The folder latest is not up to date yet; the bot tries again."
            if kept.latest_behind is not None
            else "The folder latest now holds it."
        )
        head = f"A new version is up: {_line(kept.last_version.name)}. {second}"
        return _finish(f"{head} {count}".rstrip())
    did = str(last.did)
    waiting = (
        kept.not_yet_up is not None
        or kept.latest_behind is not None
        or kept.storage_copy_tries != 0
    )
    if did.startswith("no build is due") and not waiting:
        said = _sentence(_line(did))
        return _finish(f"All is well. {count} {said}".replace("  ", " "))
    said = _line(words.plain_did(did)) or "(no line was kept)"
    return _finish(f"The bot left something for its next start: {said}")


# ---- the sending ------------------------------------------------------------


def make_opener() -> urllib.request.OpenerDirector:
    """Make the opener of the real posting: it follows no redirect.

    Returns
    -------
    urllib.request.OpenerDirector
        The standard library's opener, with the sync's handler that refuses
        redirects (the address is a secret, and goes nowhere else).
    """
    return urllib.request.build_opener(_RefuseRedirects)


def send(
    address: str,
    text: str,
    *,
    opener: _Opener | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Post a message to Slack: ``POST`` of ``{"text": ...}``, three tries at most.

    A network error, HTTP 429 and HTTP 5xx are tried again, after 5 and then
    30 seconds. Any other status is not. No redirect is followed.

    Parameters
    ----------
    address : str
        The address of the webhook.
    text : str
        The message.
    opener : object or None
        What opens a request (the ``open`` of ``urllib``); None makes
        :func:`make_opener`. A test gives one that answers by itself.
    sleep : callable or None
        What waits for some seconds; None is ``time.sleep``.

    Raises
    ------
    TellError
        If Slack did not take the message. The words give a class or a
        status number, and never the address; the error holds no cause.
    """
    chosen: _Opener = opener or make_opener()
    wait = sleep or time.sleep
    body = json.dumps({"text": text}).encode("utf-8")
    why = ""
    for attempt in range(len(WAITS) + 1):
        request = urllib.request.Request(
            address,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with chosen.open(request, timeout=TIMEOUT) as answer:
                status = int(answer.status)
            if 200 <= status < 300:
                return
            again = status == 429 or 500 <= status < 600
            why = f"HTTP status {status}"
        except urllib.error.HTTPError as error:
            status = error.code
            again = status == 429 or 500 <= status < 600
            why = f"HTTP status {status}"
            with contextlib.suppress(Exception):
                error.close()
        except (OSError, http.client.HTTPException) as error:
            again, why = True, f"a network error, {type(error).__name__}"
        except Exception as error:  # noqa: BLE001 - told by its class only
            again, why = False, f"an error, {type(error).__name__}"
        if not again or attempt == len(WAITS):
            break
        wait(WAITS[attempt])
    raise TellError(f"Slack did not take the message ({why}).") from None


# ---- the command ------------------------------------------------------------


def _count_for(bot: bot_settings.BotSettings, kept: Memory, now: float) -> int | None:
    """Count the files of this firing, if the memory says one just ended.

    Parameters
    ----------
    bot : bot_settings.BotSettings
        The settings of the bot.
    kept : Memory
        What the bot remembers.
    now : float
        The time, in seconds since the epoch.

    Returns
    -------
    int or None
        The count; None if no firing just ended or the store cannot be read.
    """
    last = kept.last_firing
    if last is None or not is_fresh(kept, now):
        return None
    folder = sync_folder_of(bot.sync_workspace)
    return None if folder is None else count_new_files(folder, last.began)


def _the_message(
    bot_toml: Path, environ: Mapping[str, str], now: float, mention: str = ""
) -> str | None:
    """Read what the firing left, and choose the message.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot.
    environ : Mapping[str, str]
        The environment, for ``SERVICE_RESULT``.
    now : float
        The time, in seconds since the epoch.
    mention : str
        The mention of the people to name, or an empty text; see
        :func:`choose`.

    Returns
    -------
    str or None
        The message; None if there is nothing to tell. The message of row 1
        if the settings or the memory cannot be read.
    """
    result = environ.get("SERVICE_RESULT")
    try:
        bot = bot_settings.load(bot_toml)
        kept = bot_memory.read(bot.folder)
        note = bot_memory.needs_a_person(bot.folder)
    except (ConfigError, bot_memory.BotMemoryError, OSError, ValueError, TypeError):
        return choose(None, None, result, now, None, mention)
    return choose(kept, note, result, now, _count_for(bot, kept, now), mention)


def run(
    bot_toml: Path,
    *,
    test: bool,
    environ: Mapping[str, str],
    now: float,
    opener: _Opener | None = None,
    sleep: Callable[[float], None] | None = None,
) -> tuple[int, str]:
    """Do ``gex bot tell``: choose a message and post it.

    Parameters
    ----------
    bot_toml : Path
        The settings file of the bot; its folder holds the address and, if
        the group wants people named, the file ``slack_mention``.
    test : bool
        Post the test message; and fail with status 1 if it cannot be posted.
    environ : Mapping[str, str]
        The environment, for ``SERVICE_RESULT``.
    now : float
        The time, in seconds since the epoch.
    opener : object or None
        See :func:`send`.
    sleep : callable or None
        See :func:`send`.

    Returns
    -------
    tuple[int, str]
        The exit status and one line to say. Without ``test`` the status is
        always 0 (a file ``slack_mention`` that cannot be used never stops a
        message); with ``test`` it is 1 for such a file. A line that begins
        ``Error:`` goes to standard error.
    """
    bad = 1 if test else 0
    try:
        address = read_address(bot_toml.parent)
    except AddressError as error:
        return bad, f"Error: {error}"
    if address is None:
        no = f"There is no Slack address in {ADDRESS_FILE}, so nothing is posted."
        return (1, f"Error: {no}") if test else (0, no)
    try:
        ids = read_mention(bot_toml.parent)
    except MentionError as error:
        if test:
            return 1, f"Error: {error}"
        ids, mention = (), NO_ONE_NAMED
    else:
        mention = mention_text(ids)
    if test:
        text = TEST_TEXT
        if ids:
            text += f" When the bot needs a person, its message names {mention}."
    else:
        text = _the_message(bot_toml, environ, now, mention)
    if text is None:
        return 0, "There is nothing to tell: no firing of the bot ended just now."
    try:
        send(address, text, opener=opener, sleep=sleep)
    except TellError as error:
        return bad, f"Error: {error}"
    return 0, "The message was posted to Slack."
