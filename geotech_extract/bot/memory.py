"""What the bot remembers between two firings, and the note that asks for a person.

Two files live in the bot's folder. ``state.json`` is the memory: one JSON
object that each firing reads at its start and writes at its end.
``NEEDS_A_PERSON`` is the note: its presence means that the bot has
stopped and a person must look. Both are written with an indent, so that a
person can read them with ``cat``, and both are written whole or not at all
(:func:`geotech_extract.fileio.writing_text`). No mode is set here: the bot
runs with a umask of 027.

When you would change it: a new thing to remember is a new field of
:class:`Memory` (or of one of its records) and, if the old files must still
be read, a new ``format``. Be careful: a bot of an older release refuses a
file of a newer format, on purpose.
"""

import json
from dataclasses import MISSING, dataclass, fields
from pathlib import Path
from typing import Any

from geotech_extract.fileio import writing_text

FORMAT = 1
"""The one form of ``state.json`` that this release reads and writes."""

MEMORY_FILE = "state.json"
NOTE_FILE = "NEEDS_A_PERSON"


class BotMemoryError(Exception):
    """Raised when the memory or the note cannot be read, or a note is there already."""


@dataclass(frozen=True)
class Version:
    """A version of the databases that is up.

    Attributes
    ----------
    name : str
        Its name in the team's folder.
    workspace : Path
        The build it was made from.
    uploaded_at : str
        When it went up, in UTC.
    """

    name: str
    workspace: Path
    uploaded_at: str


@dataclass(frozen=True)
class Pending:
    """A build or a version that a step is still owed.

    Attributes
    ----------
    workspace : Path
        The build.
    name : str
        The name of its version.
    tries : int
        How many times the step has failed.
    began : bool
        True once the bot made sure that the dated folder was not on the
        storage, and so may have written into it. A record that is read
        without this key has False: the side that asks a person.
    """

    workspace: Path
    name: str
    tries: int
    began: bool = False


@dataclass(frozen=True)
class Firing:
    """What the last firing did.

    Attributes
    ----------
    began : str
        When it began, in UTC.
    ended : str
        When it ended, in UTC.
    did : str
        What it did, in one sentence.
    exit_status : int
        The exit status of the bot.
    """

    began: str
    ended: str
    did: str
    exit_status: int


@dataclass(frozen=True)
class Resumed:
    """Who took away the note, and when.

    Attributes
    ----------
    by : str
        Who.
    at : str
        When, in UTC.
    """

    by: str
    at: str


@dataclass(frozen=True)
class Note:
    """Why the bot needs a person.

    Attributes
    ----------
    at : str
        When the note was written, in UTC.
    reason : str
        Why, in one sentence.
    state : str or None
        The state of the bot's work at that time.
    words : str
        What ``gex`` said, already made safe to write.
    read : str or None
        The recipe to read.
    """

    at: str
    reason: str
    state: str | None
    words: str
    read: str | None


@dataclass(frozen=True)
class Memory:
    """What the bot keeps from one firing to the next.

    Attributes
    ----------
    format : int
        The form of the file; always 1 here.
    wait_until : str or None
        The latest end of a wait that NZGD asked for and the bot has read.
    firings_held : int
        Firings in a row that ended for a holder of the lock.
    firings_waiting : int
        Firings since ``NEEDS_A_PERSON`` was written.
    last_version : Version or None
        The last version that went up.
    not_yet_up : Pending or None
        A build made and checked whose upload failed.
    latest_behind : Pending or None
        A version that is up while ``latest`` is not yet equal to it.
    unfinished_build : str or None
        The workspace of a build that a firing began and did not end.
    last_firing : Firing or None
        The last firing.
    resumed : Resumed or None
        Who last took away the note.
    storage_copy_through : str or None
        The name of the last run of the sync whose moves the bot has copied
        to the storage copy of the mirror.
    storage_copy_tries : int
        Failed tries of that copy in a row.
    one_run_allowed : bool
        True after ``gex bot resume``: the next run that the bot gives is let
        past the stops by count and by age (rows 7 and 8 of ``decide.py``),
        once. The firing sets it False right before it gives that run.
    upload_target : str or None
        A hash of the settings for the pending upload or update of latest.
        None when there is no pending work or an earlier bot left no hash.
    """

    format: int = FORMAT
    wait_until: str | None = None
    firings_held: int = 0
    firings_waiting: int = 0
    last_version: Version | None = None
    not_yet_up: Pending | None = None
    latest_behind: Pending | None = None
    unfinished_build: str | None = None
    last_firing: Firing | None = None
    resumed: Resumed | None = None
    storage_copy_through: str | None = None
    storage_copy_tries: int = 0
    one_run_allowed: bool = False
    upload_target: str | None = None


def _plain(value: Any) -> Any:
    """Turn a record into what JSON holds.

    Parameters
    ----------
    value : Any
        A record, a Path, or a plain value.

    Returns
    -------
    Any
        The value with each Path as text and each record as a dict.
    """
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "__dataclass_fields__"):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    return value


def _record(kind: Any, data: Any, where: str) -> Any:
    """Make a record of one kind from a JSON object.

    Parameters
    ----------
    kind : Any
        The record's class (a dataclass).
    data : Any
        What the JSON holds for it.
    where : str
        Where it is, for the message.

    Returns
    -------
    Any
        The record; None if ``data`` is None.

    Raises
    ------
    BotMemoryError
        If ``data`` is not an object with the record's fields. A field that
        has a default may be left out; no other key may be left out or added.
    """
    if data is None:
        return None
    names = [f.name for f in fields(kind)]
    needed = [f.name for f in fields(kind) if f.default is MISSING]
    if (
        not isinstance(data, dict)
        or not set(data) <= set(names)
        or not set(needed) <= set(data)
    ):
        raise BotMemoryError(f"{where} is not in a form that this bot reads")
    if kind is Pending and not isinstance(data.get("began", False), bool):
        raise BotMemoryError(f"{where}: began must be true or false")
    values = {
        name: Path(data[name]) if name == "workspace" else data[name]
        for name in names
        if name in data
    }
    return kind(**values)


def _json_object(path: Path) -> dict[str, Any]:
    """Read a JSON object from a file.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    dict[str, Any]
        The object.

    Raises
    ------
    BotMemoryError
        If the file cannot be read, is not JSON, or is not one object.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise BotMemoryError(f"{path} cannot be read: {error}") from error
    except json.JSONDecodeError as error:
        raise BotMemoryError(f"{path} is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise BotMemoryError(f"{path} does not hold one JSON object")
    return data


def _dump(path: Path, data: dict[str, Any]) -> None:
    """Write a JSON object whole, in a form that a person can read.

    Parameters
    ----------
    path : Path
        The file.
    data : dict[str, Any]
        The object.
    """
    with writing_text(path) as stream:
        json.dump(data, stream, indent=1, ensure_ascii=False)
        stream.write("\n")


def read(folder: Path) -> Memory:
    """Read the memory.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    Memory
        What ``state.json`` holds; an empty memory if there is no file.

    Raises
    ------
    BotMemoryError
        If the file is not JSON, is not one object, holds a key that this
        release does not know, or has another ``format`` than 1.
    """
    path = folder / MEMORY_FILE
    if not path.exists():
        return Memory()
    data = _json_object(path)
    if type(data.get("format")) is not int or data["format"] != FORMAT:
        raise BotMemoryError(
            f"{path} has format {data.get('format')!r}, and this bot reads "
            f"format {FORMAT} only; use the release that wrote it"
        )
    if not isinstance(data.get("one_run_allowed", False), bool):
        raise BotMemoryError(f"{path}: one_run_allowed must be true or false")
    known = {f.name for f in fields(Memory)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise BotMemoryError(
            f"{path} holds a key that this bot does not know: {unknown[0]}"
        )
    kinds = {
        "last_version": Version,
        "not_yet_up": Pending,
        "latest_behind": Pending,
        "last_firing": Firing,
        "resumed": Resumed,
    }
    try:
        values = {
            key: _record(kinds[key], value, f"{path}: {key}") if key in kinds else value
            for key, value in data.items()
        }
        return Memory(**values)
    except TypeError as error:
        raise BotMemoryError(f"{path} is not in a form that this bot reads") from error


def write(folder: Path, memory: Memory) -> None:
    """Write the memory, whole or not at all.

    Parameters
    ----------
    folder : Path
        The bot's folder.
    memory : Memory
        What to keep.
    """
    _dump(folder / MEMORY_FILE, _plain(memory))


def needs_a_person(folder: Path) -> Note | None:
    """Read the note that asks for a person.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    Note or None
        The note, or None if there is none.

    Raises
    ------
    BotMemoryError
        If a note is there and cannot be read: a person must look.
    """
    path = folder / NOTE_FILE
    if not path.exists():
        return None
    data = _json_object(path)
    if sorted(data) != sorted(f.name for f in fields(Note)):
        raise BotMemoryError(f"{path} is not in a form that this bot reads")
    return Note(**data)


def ask_for_a_person(folder: Path, note: Note) -> None:
    """Write the note, never over one that is there.

    Parameters
    ----------
    folder : Path
        The bot's folder.
    note : Note
        Why a person is needed.

    Raises
    ------
    BotMemoryError
        If a note is there already; it is left as it is.
    """
    path = folder / NOTE_FILE
    if path.exists():
        raise BotMemoryError(f"{path} is there already, and is left as it is")
    _dump(path, _plain(note))


def resume(folder: Path) -> bool:
    """Take away the note: a person has looked.

    Who resumed and when is kept by the caller, in ``Memory.resumed``.

    Parameters
    ----------
    folder : Path
        The bot's folder.

    Returns
    -------
    bool
        True if a note was there and is gone; False if there was none.
    """
    try:
        (folder / NOTE_FILE).unlink()
    except FileNotFoundError:
        return False
    return True
