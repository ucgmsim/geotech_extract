"""Run configuration: packaged algorithm defaults plus a workspace's overrides."""

import copy
import hashlib
import importlib.resources
import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_TOP_LEVEL_TABLES = ("source", "parameters", "context")
_SECRET_SUFFIXES = (
    "api_key",
    "apikey",
    "subscription_key",
    "token",
    "secret",
    "password",
)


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


def digest(value: object) -> str:
    """Fingerprint a JSON-serialisable value.

    Parameters
    ----------
    value : object
        Any JSON-serialisable value.

    Returns
    -------
    str
        The lowercase hexadecimal SHA-256 of ``canonical_json(value)``.
    """
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Merge one nested mapping over another without changing either.

    Parameters
    ----------
    base : Mapping[str, Any]
        The values to start from.
    override : Mapping[str, Any]
        The values that win. A mapping here is merged into the mapping at the
        same key in ``base``; any other value replaces what was there.

    Returns
    -------
    dict[str, Any]
        A new mapping that shares no mutable structure with the inputs.
    """
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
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
        in.
    context : Mapping[str, Any]
        Settings for the site-context supplement; empty if there are none.
    """

    source: str
    source_options: Mapping[str, Any]
    parameters: Mapping[str, Any]
    context: Mapping[str, Any]

    def to_json(self) -> str:
        """Serialise the configuration for recording alongside its outputs.

        Returns
        -------
        str
            The four fields as canonical JSON.
        """
        return canonical_json(
            {
                "source": self.source,
                "source_options": self.source_options,
                "parameters": self.parameters,
                "context": self.context,
            }
        )

    def digest(self) -> str:
        """Fingerprint the configuration.

        Returns
        -------
        str
            The lowercase hexadecimal SHA-256 of ``to_json()``.
        """
        return hashlib.sha256(self.to_json().encode("utf-8")).hexdigest()


def _is_secret_like(key: str) -> bool:
    """Decide whether a configuration key is named like a secret.

    Parameters
    ----------
    key : str
        The key's name.

    Returns
    -------
    bool
        True if the lowercase name is ``key`` or ends with one of the
        secret-like suffixes.
    """
    lowered = key.lower()
    return lowered == "key" or lowered.endswith(_SECRET_SUFFIXES)


def _find_secret_like_key(value: object, prefix: str = "") -> str | None:
    """Search nested configuration for a key named like a secret.

    Parameters
    ----------
    value : object
        The configuration, or a part of it.
    prefix : str
        The dotted path of ``value`` within the whole configuration.

    Returns
    -------
    str or None
        The dotted path of the first such key, or None if there is none.
    """
    if isinstance(value, Mapping):
        for key, child in value.items():
            dotted = f"{prefix}{key}"
            if _is_secret_like(str(key)):
                return dotted
            found = _find_secret_like_key(child, f"{dotted}.")
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_secret_like_key(child, prefix)
            if found is not None:
                return found
    return None


def load_config(path: Path) -> RunConfig:
    """Read and validate a workspace's run configuration file.

    Parameters
    ----------
    path : Path
        The TOML file. It has a required ``[source]`` table whose ``name`` is
        the data source and whose other keys are that source's options, an
        optional ``[parameters]`` table of overrides for the packaged
        algorithm defaults, and an optional ``[context]`` table.

    Returns
    -------
    RunConfig
        The configuration, with parameter overrides merged over the packaged
        defaults.

    Raises
    ------
    ConfigError
        If the file is missing or is not valid TOML, has a top-level key other
        than the three tables, has a missing or empty ``source.name``, or
        contains a key that looks like a secret. Secrets are only ever read
        from the environment.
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

    secret_like = _find_secret_like_key(raw)
    if secret_like is not None:
        raise ConfigError(
            f"{path}: {secret_like!r} looks like a secret; secrets are read "
            "from the environment, never from this file"
        )

    source_table = raw.get("source", {})
    name = source_table.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"{path}: source.name must be a non-empty string")

    return RunConfig(
        source=name,
        source_options={
            key: value for key, value in source_table.items() if key != "name"
        },
        parameters=deep_merge(
            load_defaults().get("parameters", {}), raw.get("parameters", {})
        ),
        context=raw.get("context", {}),
    )
