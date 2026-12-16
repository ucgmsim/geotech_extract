"""The bot's settings file, ``bot.toml``: read, checked, and given as plain values.

``bot.toml`` lives in the bot's own folder. Its top level names four
folders by full path: the workspace of the sync, the folder of the builds,
the last build that a person made by hand, and the copies of the registry
of ids. ``[limits]`` holds the numbers that tell the bot when to stop and
ask for a person. ``[storage]`` says where the finished databases go; leave
it out and the bot builds and checks, and uploads nothing.

:func:`load` checks the form of the file only. It does not look whether a
folder is there: the bot does that when it needs the folder.

When you would change it: a new limit is a new field of :class:`Limits`
(its name is then a key of ``[limits]``), with a line in the README. A new
kind of database that may go up is a name in ``ALLOWED_FILES``. Be careful:
``as_extracted.db`` is not in that list, and must never be.
"""

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from geotech_extract.config import ConfigError

PATH_KEYS = ("sync_workspace", "builds", "last_build_by_hand", "registry_copies")
"""The top-level keys of ``bot.toml``: each is a full path."""

ALLOWED_FILES = (
    "curated.db",
    "site_context.db",
    "combined.db",
    "combined_with_vs30.db",
    "vs30_estimates.db",
)
"""The databases that the bot may upload."""

DEFAULT_FILES = ("curated.db", "site_context.db", "vs30_estimates.db")
"""The databases that go up when ``[storage]`` names no files."""
_STORAGE_KEYS = (
    "rclone",
    "rclone_config",
    "versions",
    "files",
    "mirror_copy",
    "mirror_copy_through",
)
RUN_NAME = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9]+")
"""The form of the name of a run of the sync, and of its folder under ``state/runs/``."""
_TABLES = ("limits", "storage")


@dataclass(frozen=True)
class Limits:
    """The numbers that tell the bot when to stop and ask for a person.

    Attributes
    ----------
    free_gb_before_a_run : int
        Free disk, in GB, that a sync needs before it starts.
    free_gb_before_a_build : int
        Free disk, in GB, that a build needs before it starts.
    days_without_a_done_run : int
        Days without a finished sync after which the bot asks for a person.
    runs_not_done : int
        Syncs in a row that did not finish, after which it asks.
    days_between_builds : int
        Days from one build to the next.
    tries_for_a_holder : int
        Tries to get the lock from another holder, before it asks.
    minutes_between_tries : int
        Minutes between two such tries.
    firings_held : int
        Firings in a row that ended for a holder of the lock, before it asks.
    """

    free_gb_before_a_run: int = 20
    free_gb_before_a_build: int = 40
    days_without_a_done_run: int = 21
    runs_not_done: int = 3
    days_between_builds: int = 28
    tries_for_a_holder: int = 6
    minutes_between_tries: int = 60
    firings_held: int = 3


@dataclass(frozen=True)
class Storage:
    """Where the finished databases go.

    Attributes
    ----------
    rclone : str
        The program that copies: ``"rclone"`` or a full path.
    rclone_config : Path or None
        The configuration file of rclone, if it is not the usual one.
    versions : str
        ``<remote>:<folder of the team>``. It never ends with ``latest``:
        the bot adds that name itself.
    files : tuple[str, ...]
        The databases of ``databases/`` that go up.
    mirror_copy : str or None
        ``<remote>:<folder>``: the folder on the storage that holds the copy
        of the sync's folder, with ``mirror/`` and ``archive/`` in it. None:
        the bot keeps no copy. It is set together with ``mirror_copy_through``.
    mirror_copy_through : str or None
        The name of the last run of the sync whose moves are in that copy on
        the day the bot is set up. None where ``mirror_copy`` is None.
    """

    rclone: str
    rclone_config: Path | None
    versions: str
    files: tuple[str, ...]
    mirror_copy: str | None = None
    mirror_copy_through: str | None = None

    def upload_target(self) -> str:
        """Identify the version settings without saving paths in the memory.

        This does not read rclone's configuration. The account behind a
        remote name must stay the same while an upload is pending.

        Returns
        -------
        str
            SHA-256 of the program, configuration path, folder and file list.
        """
        chosen = [
            self.rclone,
            str(self.rclone_config),
            self.versions.rstrip("/"),
            sorted(self.files),
        ]
        return hashlib.sha256(json.dumps(chosen).encode()).hexdigest()


@dataclass(frozen=True)
class BotSettings:
    """What ``bot.toml`` says.

    Attributes
    ----------
    folder : Path
        The folder of ``bot.toml``: it holds ``state.json``,
        ``NEEDS_A_PERSON``, the logs and the lock.
    sync_workspace : Path
        The workspace of the sync.
    builds : Path
        The folder where the builds are made.
    last_build_by_hand : Path
        The last build before the bot's first.
    registry_copies : Path
        The folder of the copies of the registry of ids.
    limits : Limits
        The limits.
    storage : Storage or None
        None: builds are made and checked, nothing is uploaded.
    """

    folder: Path
    sync_workspace: Path
    builds: Path
    last_build_by_hand: Path
    registry_copies: Path
    limits: Limits
    storage: Storage | None


def _full_path(value: object, key: str, where: Path) -> Path:
    """Check that a value is a full path and give it as a Path.

    Parameters
    ----------
    value : object
        What the file holds.
    key : str
        Its name, for the message.
    where : Path
        The file, for the message.

    Returns
    -------
    Path
        The path.

    Raises
    ------
    ConfigError
        If the value is not a text that begins with ``/``.
    """
    if not isinstance(value, str) or not value.startswith("/"):
        raise ConfigError(f"{where}: {key} must be a full path that begins with /")
    return Path(value)


def _limits(table: object, where: Path) -> Limits:
    """Read ``[limits]``.

    Parameters
    ----------
    table : object
        What the file holds under ``limits``.
    where : Path
        The file, for the message.

    Returns
    -------
    Limits
        The limits, the default for each one left out.

    Raises
    ------
    ConfigError
        If a name is unknown or a value is not a whole number of 1 or more.
    """
    if not isinstance(table, dict):
        raise ConfigError(f"{where}: limits must be a table")
    known = {field.name for field in fields(Limits)}
    for key, value in table.items():
        if key not in known:
            raise ConfigError(
                f"{where}: limits.{key} is not a known limit; "
                f"the known ones are {', '.join(sorted(known))}"
            )
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ConfigError(
                f"{where}: limits.{key} must be a whole number, 1 or more"
            )
    return Limits(**table)


def _versions(value: object, where: Path) -> str:
    """Check ``storage.versions``.

    Parameters
    ----------
    value : object
        What the file holds.
    where : Path
        The file, for the message.

    Returns
    -------
    str
        The value, as it is.

    Raises
    ------
    ConfigError
        If it is not ``<remote>:<folder>`` or its folder ends with ``latest``.
    """
    text = value if isinstance(value, str) else ""
    folder = text.partition(":")[2]
    if (
        ":" not in text
        or not folder.strip("/")
        or {".", ".."}.intersection(folder.split("/"))
    ):
        raise ConfigError(
            f"{where}: storage.versions must be <remote>:<folder of the team>"
        )
    if folder.rstrip("/").rsplit("/", 1)[-1].casefold() == "latest":
        raise ConfigError(
            f"{where}: storage.versions must not end with latest; "
            "the bot adds that name itself"
        )
    return text


def _files(value: object, where: Path) -> tuple[str, ...]:
    """Check ``storage.files``.

    Parameters
    ----------
    value : object
        What the file holds.
    where : Path
        The file, for the message.

    Returns
    -------
    tuple[str, ...]
        The names.

    Raises
    ------
    ConfigError
        If it is not a list of distinct names of ``ALLOWED_FILES``.
    """
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(name, str) for name in value)
        or len(set(value)) != len(value)
    ):
        raise ConfigError(f"{where}: storage.files must be a list of distinct names")
    for name in value:
        if name not in ALLOWED_FILES:
            raise ConfigError(
                f"{where}: storage.files names {name}, which may not go up; "
                f"the allowed names are {', '.join(ALLOWED_FILES)}"
            )
    return tuple(value)


def _alike(folder: str) -> str:
    """Make a folder's text comparable: one ``/`` between names, none at the ends, no case.

    Parameters
    ----------
    folder : str
        The folder of a remote, as ``bot.toml`` gives it.

    Returns
    -------
    str
        The folder with each run of ``/`` made one, no ``/`` at either end,
        and its letters folded to one case.
    """
    return re.sub("/+", "/", folder).strip("/").casefold()


def _mirror_copy(
    table: dict[str, Any], versions: str, where: Path
) -> tuple[str | None, str | None]:
    """Check ``storage.mirror_copy`` and ``storage.mirror_copy_through``.

    Parameters
    ----------
    table : dict[str, Any]
        What the file holds under ``storage``.
    versions : str
        The checked ``storage.versions``.
    where : Path
        The file, for the message.

    Returns
    -------
    tuple[str | None, str | None]
        The two values, both None where both are left out.

    Raises
    ------
    ConfigError
        If only one is given, ``mirror_copy`` is not ``<remote>:<folder>``,
        it is the folder of the versions or lies inside it (or the other
        way round), or ``mirror_copy_through`` is not the name of a run.
    """
    copy = table.get("mirror_copy")
    through = table.get("mirror_copy_through")
    if copy is None and through is None:
        return None, None
    if copy is None or through is None:
        left_out = "mirror_copy" if copy is None else "mirror_copy_through"
        raise ConfigError(
            f"{where}: storage.{left_out} is missing; "
            "storage.mirror_copy and storage.mirror_copy_through go together"
        )
    text = copy if isinstance(copy, str) else ""
    remote, _, folder = text.partition(":")
    if (
        ":" not in text
        or not folder.strip("/")
        or {".", ".."}.intersection(folder.split("/"))
    ):
        raise ConfigError(
            f"{where}: storage.mirror_copy must be <remote>:<folder of the copy>"
        )
    other_remote, _, other_folder = versions.partition(":")
    mine = _alike(folder)
    theirs = _alike(other_folder)
    if remote.casefold() == other_remote.casefold() and (
        mine == theirs or mine.startswith(theirs + "/") or theirs.startswith(mine + "/")
    ):
        raise ConfigError(
            f"{where}: storage.mirror_copy must not be the folder of "
            "storage.versions, nor inside it, nor hold it"
        )
    if not isinstance(through, str) or not RUN_NAME.fullmatch(through):
        raise ConfigError(
            f"{where}: storage.mirror_copy_through must be the name of a run "
            "of the sync, for example 20261201T000000Z-3"
        )
    return text, through


def _storage(table: object, where: Path) -> Storage:
    """Read ``[storage]``.

    Parameters
    ----------
    table : object
        What the file holds under ``storage``.
    where : Path
        The file, for the message.

    Returns
    -------
    Storage
        The storage, the default for each setting left out.

    Raises
    ------
    ConfigError
        If a setting is unknown or wrong.
    """
    if not isinstance(table, dict):
        raise ConfigError(f"{where}: storage must be a table")
    for key in table:
        if key not in _STORAGE_KEYS:
            raise ConfigError(
                f"{where}: storage.{key} is not a known setting; "
                f"the known ones are {', '.join(_STORAGE_KEYS)}"
            )
    rclone = table.get("rclone", "rclone")
    if not isinstance(rclone, str) or not rclone:
        raise ConfigError(f"{where}: storage.rclone must be a non-empty text")
    config = table.get("rclone_config")
    versions = _versions(table.get("versions"), where)
    copy, through = _mirror_copy(table, versions, where)
    return Storage(
        rclone=rclone,
        rclone_config=(
            None
            if config is None
            else _full_path(config, "storage.rclone_config", where)
        ),
        versions=versions,
        files=_files(table.get("files", list(DEFAULT_FILES)), where),
        mirror_copy=copy,
        mirror_copy_through=through,
    )


def load(path: Path) -> BotSettings:
    """Read and check ``bot.toml``.

    Parameters
    ----------
    path : Path
        The file ``bot.toml``.

    Returns
    -------
    BotSettings
        The settings, with the defaults for what the file leaves out.

    Raises
    ------
    ConfigError
        If the file is not there or is not TOML, has a key that is unknown,
        lacks one of the four paths, has a path that is not a full path, a
        limit below 1, a name of a database that may not go up, or a
        ``storage.versions`` that has no ``:`` or ends with ``latest``, or a
        wrong ``storage.mirror_copy`` or ``storage.mirror_copy_through``.
    """
    try:
        with path.open("rb") as handle:
            raw: dict[str, Any] = tomllib.load(handle)
    except FileNotFoundError as error:
        raise ConfigError(f"configuration file not found: {path}") from error
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} cannot be read ({type(error).__name__})") from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from error
    for key in raw:
        if key not in (*PATH_KEYS, *_TABLES):
            raise ConfigError(
                f"{path}: {key} is not a known setting; "
                f"the known ones are {', '.join((*PATH_KEYS, *_TABLES))}"
            )
    for key in PATH_KEYS:
        if key not in raw:
            raise ConfigError(f"{path}: {key} is missing")
    paths = {key: _full_path(raw[key], key, path) for key in PATH_KEYS}
    return BotSettings(
        folder=path.parent,
        limits=_limits(raw.get("limits", {}), path),
        storage=_storage(raw["storage"], path) if "storage" in raw else None,
        **paths,
    )
