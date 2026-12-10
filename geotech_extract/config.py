"""Read and check a workspace's configuration: the package's defaults, with the workspace's values over them.

A workspace's ``config.toml`` has three tables. ``[source]`` names the
source, and where its files, its catalog and its registry of ids are.
``[parameters]`` holds the settings of the stages: the package's own values
in ``resources/defaults.toml``, with the workspace's values over them.
``[context]`` names the boundary files and the model rasters of the site
context. :func:`load_config` reads the file, refuses what is unknown, of
the wrong kind or like a secret, and gives a :class:`RunConfig`.

Where it sits in a run: every command that reads a workspace's
configuration (all but ``gex init`` and ``gex compare``) reads it through
:func:`load_config` (:mod:`geotech_extract.cli`). The settings of each
stage are then checked by :mod:`geotech_extract.parameters`.

When you would change it: a new setting of ``[source]`` is a name in
``_SOURCE_KEYS`` (and in ``_SOURCE_PATHS`` where it names a file or a
folder), with its check in ``_source_problem`` and a line in the README. A
new setting of a stage goes into ``resources/defaults.toml``, not here: a
key that the defaults do not have is refused. The opening of
:mod:`geotech_extract.parameters` lists the other changes it needs.

Be careful: the settings are stored. Each stage of ``gex extract`` records
the sections of ``[parameters]`` it ran with in its statement
(:mod:`geotech_extract.statements`), and ``gex build-db`` records them, with
the name of the source, in ``build_info.settings``; it refuses results
whose stages ran with other settings than the configuration holds now.
"""

import copy
import datetime
import importlib.resources
import json
import math
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract.credentials import redact

_TOP_LEVEL_TABLES = ("source", "parameters", "context")
# The tables of packaged parameters to which a workspace may add keys of its
# own.
_OPEN_PARAMETER_TABLES = ("parameters.cpt.known_special_cases",)
LISTS_ADDED_TO = (
    "cpt.column_name_combinations",
    "cpt.known_missing_value_placeholders",
    "borehole.record_types",
    "borehole.density_related_keywords",
)
"""The lists of packaged parameters, by their places under ``[parameters]``,
that a workspace adds to: lists of entries, which grow with what is seen in
source files. The list a workspace gives follows the packaged one, without the
entries already in it, and no packaged entry can be taken out. Every other list
is replaced whole by the one a workspace gives: a pair of bounds (the smaller,
then the larger), the two unit weights of a soil (unsaturated, then
saturated), and the choice of the columns of a sounding's readings that the
quality filter of curation judges."""
DECIMAL_WHATEVER_THE_DEFAULT = frozenset(
    {
        "parameters.borehole.min_allowed_gwl",
        "parameters.borehole.max_allowed_gwl",
        "parameters.curation.near_identical.spatial_radius_m",
        "parameters.curation.near_identical.name_similarity_min",
    }
)
"""The settings whose packaged default is written as a whole number and that
take a decimal too: those in metres, as every other setting in metres does by
its default, and the least likeness of two names, a score that rapidfuzz
gives with decimals."""
# What a configuration written before curation is told: its table of
# settings is gone, and this is where each of them went.
_DEDUP_IS_NOW_CURATION = (
    "parameters.dedup held the settings of the old deduplication, which curation "
    "has replaced. Remove it, and give the settings that are still wanted under "
    "parameters.curation: quality_filter, identical.same_borehole (it was "
    "hash_pass.same_borehole), near_identical (it was fuzzy_pass) and calibration. "
    "The columns of quality_filter are now lists of the columns of cpt_reading, "
    "under their names there: depth_m, qc_mpa, fs_mpa, u2_mpa."
)
# The settings that ``[source]`` knows besides ``name``; any other is refused.
_SOURCE_KEYS = (
    "root",
    "types",
    "files_dir",
    "investigation_catalog",
    "id_registry",
    "sync",
)
# The settings that may be ``inf``, which means no limit; every other number
# must be finite. A run that takes one records ``inf`` as no limit (null), so
# that what it records stays JSON (``gex vs30``: ``vs30_run``).
_MAY_BE_INFINITE = frozenset(
    {"parameters.vs30.max_profile_start_m", "parameters.vs30.max_profile_gap_m"}
)
# The settings of ``[source]`` that name a file or a folder.
_SOURCE_PATHS = ("files_dir", "investigation_catalog", "id_registry")
_SYNC_LIMITS = ("max_archived_files", "max_records_gone", "max_fetched_files")
_SECRET_NAMES = frozenset({"key", "auth", "authorization"})
_SECRET_SUFFIXES = (
    "_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "credentials",
)
_FROM_THE_ENVIRONMENT = "secrets are read from the environment, never from this file"


class ConfigError(ValueError):
    """Raised when a run configuration file is missing or invalid."""


def canonical_json(value: object) -> str:
    """Serialise a value to JSON in one fixed form.

    Parameters
    ----------
    value : object
        Any JSON-serialisable value.

    Returns
    -------
    str
        JSON with sorted keys and no optional whitespace, so that equal values
        always give equal text.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def deep_merge(
    base: Mapping[str, Any],
    override: Mapping[str, Any],
    added_to: Collection[str] = (),
) -> dict[str, Any]:
    """Merge one nested mapping over another without changing either.

    Parameters
    ----------
    base : Mapping[str, Any]
        The values to start from.
    override : Mapping[str, Any]
        The values that win. A mapping here is merged into the mapping at the
        same key in ``base``; a list at a place of ``added_to`` is added to
        the list there; any other value replaces what was there.
    added_to : Collection[str], optional
        The dotted places, within ``base``, of the lists that ``override``
        adds to: the entries of its list that the list of ``base`` does not
        hold follow those of ``base``, in their order, each once.

    Returns
    -------
    dict[str, Any]
        A new mapping that shares no mutable structure with the inputs.
    """
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            within = [
                place.removeprefix(f"{key}.")
                for place in added_to
                if place.startswith(f"{key}.")
            ]
            merged[key] = deep_merge(merged[key], value, within)
        elif key in added_to and isinstance(merged.get(key), list):
            added = merged[key]
            for entry in value:
                if entry not in added:
                    added.append(copy.deepcopy(entry))
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_defaults() -> dict[str, Any]:
    """Read the algorithm defaults that ship with the package.

    Returns
    -------
    dict[str, Any]
        The contents of the packaged ``resources/defaults.toml``.
    """
    resource = (
        importlib.resources.files("geotech_extract") / "resources" / "defaults.toml"
    )
    return tomllib.loads(resource.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class RunConfig:
    """The validated configuration of one run.

    Parameters
    ----------
    source : str
        The name of the data source, for example ``"nzgd"`` or ``"local"``.
    source_options : Mapping[str, Any]
        Settings for that data source.
    parameters : Mapping[str, Any]
        The packaged algorithm defaults with the workspace's overrides merged
        in: a list of ``LISTS_ADDED_TO`` holds the packaged entries and then
        the workspace's, any other value is the workspace's where it gives
        one.
    context : Mapping[str, Any]
        Settings for the site-context supplement; empty if there are none.
    """

    source: str
    source_options: Mapping[str, Any]
    parameters: Mapping[str, Any]
    context: Mapping[str, Any]


def _is_secret_like(key: str) -> bool:
    """Decide whether a configuration key is named like a secret.

    Parameters
    ----------
    key : str
        The key's name.

    Returns
    -------
    bool
        True if the name, lowercased and with ``-`` and spaces read as ``_``,
        is one of the secret-like names or ends with a secret-like suffix.
    """
    normalised = key.lower().replace("-", "_").replace(" ", "_")
    return normalised in _SECRET_NAMES or normalised.endswith(_SECRET_SUFFIXES)


def _find_problem(value: object, path: str) -> str | None:
    """Search nested configuration for anything that must not be in it.

    Parameters
    ----------
    value : object
        The configuration, or a part of it.
    path : str
        The dotted path of ``value`` within the whole configuration; empty
        for the configuration itself.

    Returns
    -------
    str or None
        A description of the first problem found, or None if there is none.
        The problems are a key named like a secret, a string value that
        contains a secret, a date or time value, and a non-finite number
        (but ``inf`` for a setting of ``_MAY_BE_INFINITE``). The last two
        cannot be recorded faithfully as JSON.
    """
    if isinstance(value, Mapping):
        for key, child in value.items():
            dotted = f"{path}.{key}" if path else str(key)
            if _is_secret_like(str(key)):
                return f"{dotted!r} looks like a secret; {_FROM_THE_ENVIRONMENT}"
            problem = _find_problem(child, dotted)
            if problem is not None:
                return problem
        return None
    if isinstance(value, list):
        for child in value:
            problem = _find_problem(child, path)
            if problem is not None:
                return problem
        return None
    if isinstance(value, (datetime.date, datetime.time)):
        return f"{path!r} is a date or time; write it as a quoted string"
    if (
        isinstance(value, float)
        and not math.isfinite(value)
        and not (value == math.inf and path in _MAY_BE_INFINITE)
    ):
        return f"{path!r} is not a finite number"
    if isinstance(value, str) and redact(value) != value:
        return f"{path!r} holds what looks like a secret; {_FROM_THE_ENVIRONMENT}"
    return None


def _is_number(value: object) -> bool:
    """Tell whether a value is a number, which a truth value is not.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    bool
        True for an integer or a decimal, False for anything else.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _leaf_problem(value: object, default: object) -> str | None:
    """Say what is wrong with an override of one packaged value, if anything.

    Parameters
    ----------
    value : object
        The override.
    default : object
        The packaged value it would replace; not a table.

    Returns
    -------
    str or None
        What the override must be, or None if it is of the default's kind. A
        whole number may stand in for a decimal, but not the reverse.
    """
    if isinstance(default, bool):
        return None if isinstance(value, bool) else "true or false"
    if isinstance(default, int):
        return (
            None if _is_number(value) and isinstance(value, int) else "a whole number"
        )
    if isinstance(default, float):
        return None if _is_number(value) else "a number"
    if isinstance(default, str):
        return None if isinstance(value, str) else "text"
    if isinstance(default, list):
        if not isinstance(value, list):
            return "a list"
        # A list is checked item by item only where the default is a list of
        # numbers, or of text; any other list takes any items.
        if default and all(_is_number(item) for item in default):
            if all(_is_number(item) for item in value):
                return None
            return "a list of numbers"
        if default and all(isinstance(item, str) for item in default):
            if all(isinstance(item, str) for item in value):
                return None
            return "a list of text"
    return None


def _override_problem(value: object, default: object, dotted: str) -> str | None:
    """Find the first parameter override that the packaged defaults rule out.

    An override must replace a parameter that exists, with a value of the
    same kind; a setting of ``DECIMAL_WHATEVER_THE_DEFAULT`` takes any
    number. Only the tables named in ``_OPEN_PARAMETER_TABLES`` take new
    keys, and a new entry there must look like the entries already present.

    Parameters
    ----------
    value : object
        The override, or a table of overrides.
    default : object
        The packaged value or table at the same place.
    dotted : str
        The dotted name of that place, used in the message.

    Returns
    -------
    str or None
        A description of the first problem, or None if there is none.
    """
    if not isinstance(default, Mapping):
        # A length in metres, or a score, is a decimal, whatever its
        # default's form.
        problem = _leaf_problem(
            value, 0.0 if dotted in DECIMAL_WHATEVER_THE_DEFAULT else default
        )
        if problem is None:
            return None
        return f"{dotted} must be {problem}, like the default {default!r}"
    if not isinstance(value, Mapping):
        return f"{dotted} must be a table, like the default"
    takes_new_keys = any(
        dotted == table or dotted.startswith(f"{table}.")
        for table in _OPEN_PARAMETER_TABLES
    )
    for key, child in value.items():
        if key in default:
            pattern = default[key]
        elif takes_new_keys and default:
            # A new key of an open table is checked against the first
            # entry of the defaults alone: the entries of such a table are
            # all of one kind (each of parameters.cpt.known_special_cases
            # is a text).
            pattern = next(iter(default.values()))
        elif takes_new_keys:
            # An open table whose defaults are empty: there is nothing to
            # check a new key against, so it is taken as it is.
            continue
        else:
            return f"{dotted}.{key} is not a known parameter"
        problem = _override_problem(child, pattern, f"{dotted}.{key}")
        if problem is not None:
            return problem
    return None


def _source_problem(table: Mapping[str, Any]) -> str | None:
    """Find the first setting of ``[source]`` that is unknown or of the wrong kind.

    Parameters
    ----------
    table : Mapping[str, Any]
        The ``[source]`` table, whose ``name`` has already been checked.

    Returns
    -------
    str or None
        A description of the first problem, naming the dotted key, or None if
        there is none. A relative ``root`` is accepted here.
    """
    for key in table:
        if key != "name" and key not in _SOURCE_KEYS:
            return (
                f"source.{key} is not a known setting; "
                f"the known ones are {', '.join(_SOURCE_KEYS)}"
            )
    # Each of these settings may be left out; where it is given, it is checked.
    if "root" in table:
        root = table["root"]
        if not isinstance(root, str) or not root:
            return "source.root must be a non-empty string"
    if "types" in table:
        types = table["types"]
        if (
            not isinstance(types, list)
            or not types
            or not all(isinstance(item, str) and item for item in types)
            or len(set(types)) != len(types)
        ):
            return "source.types must be a list of distinct, non-empty names"
    for key in _SOURCE_PATHS:
        if key in table:
            value = table[key]
            if not isinstance(value, str) or not value:
                return f"source.{key} must be a non-empty string"
    sync = table.get("sync", {})
    if not isinstance(sync, dict):
        return "source.sync must be a table"
    for key, value in sync.items():
        if key not in _SYNC_LIMITS:
            return (
                f"source.sync.{key} is not a known setting; "
                f"the known ones are {', '.join(_SYNC_LIMITS)}"
            )
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return f"source.sync.{key} must be a whole number, 0 or more"
    return None


def load_config(path: Path) -> RunConfig:
    """Read and validate a workspace's run configuration file.

    Parameters
    ----------
    path : Path
        The TOML file. It has a required ``[source]`` table whose ``name`` is
        the data source and whose other keys are that source's options, an
        optional ``[parameters]`` table of overrides for the packaged
        algorithm defaults, and an optional ``[context]`` table. Besides
        ``name``, ``[source]`` may hold only ``root``, ``types``,
        ``files_dir``, ``investigation_catalog``, ``id_registry`` and a
        ``sync`` table of limits.

    Returns
    -------
    RunConfig
        The configuration, with parameter overrides merged over the packaged
        defaults: a list of ``LISTS_ADDED_TO`` that the file gives adds its
        entries to the packaged list, and any other value it gives replaces
        the packaged one.

    Raises
    ------
    ConfigError
        If the file is missing or is not valid TOML, has a top-level key other
        than the three tables, has a missing or empty ``source.name``, has a
        ``[source]`` setting that is unknown or of the wrong kind,
        contains a key or a value that looks like a secret, contains a
        date, a time or a non-finite number (``inf`` is a number a limit on
        a Vs30 profile may be: no limit), overrides a parameter that
        does not exist or with a value of another kind than its default, or
        still has ``parameters.dedup``, the settings of the deduplication
        that curation replaced (the message says where they go). Secrets
        are only ever read from the environment.
    """
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError as error:
        raise ConfigError(f"configuration file not found: {path}") from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from error

    for key in raw:
        if key not in _TOP_LEVEL_TABLES:
            raise ConfigError(
                f"{path}: unknown top-level key {key!r}; "
                f"expected only {', '.join(_TOP_LEVEL_TABLES)}"
            )
    for table in _TOP_LEVEL_TABLES:
        if not isinstance(raw.get(table, {}), dict):
            raise ConfigError(f"{path}: {table} must be a table")

    problem = _find_problem(raw, "")
    if problem is not None:
        raise ConfigError(f"{path}: {problem}")

    source_table = raw.get("source", {})
    name = source_table.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"{path}: source.name must be a non-empty string")

    problem = _source_problem(source_table)
    if problem is not None:
        raise ConfigError(f"{path}: {problem}")

    defaults = load_defaults().get("parameters", {})
    overrides = raw.get("parameters", {})
    if "dedup" in overrides:
        raise ConfigError(f"{path}: {_DEDUP_IS_NOW_CURATION}")
    problem = _override_problem(overrides, defaults, "parameters")
    if problem is not None:
        raise ConfigError(f"{path}: {problem}")

    return RunConfig(
        source=name,
        source_options={
            key: value for key, value in source_table.items() if key != "name"
        },
        parameters=deep_merge(defaults, overrides, LISTS_ADDED_TO),
        context=raw.get("context", {}),
    )
