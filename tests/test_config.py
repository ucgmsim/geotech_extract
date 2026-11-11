import hashlib
import json
from pathlib import Path

import pytest

from geotech_extract import config
from geotech_extract.config import (
    ConfigError,
    deep_merge,
    load_config,
    load_defaults,
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_minimal_config(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, '[source]\nname = "local"\n'))
    assert cfg.source == "local"
    assert cfg.source_options == {}
    assert cfg.context == {}
    assert cfg.parameters == load_defaults()["parameters"]


def test_other_source_keys_become_options(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, '[source]\nname = "local"\nroot = "/data/x"\n'))
    assert cfg.source_options == {"root": "/data/x"}


def test_parameter_overrides_merge_over_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        config, "load_defaults", lambda: {"parameters": {"a": {"x": 1, "y": 2}, "b": 3}}
    )
    cfg = load_config(
        write(tmp_path, '[source]\nname = "local"\n[parameters.a]\ny = 20\n')
    )
    assert cfg.parameters == {"a": {"x": 1, "y": 20}, "b": 3}


def test_context_is_passed_through(tmp_path: Path) -> None:
    cfg = load_config(
        write(tmp_path, '[source]\nname = "local"\n[context]\nrasters = ["a.tif"]\n')
    )
    assert cfg.context == {"rasters": ["a.tif"]}


def test_unknown_top_level_table_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="sorce"):
        load_config(write(tmp_path, '[source]\nname = "local"\n[sorce]\n'))


@pytest.mark.parametrize(
    "text", ["", "[source]\n", '[source]\nname = ""\n', "[source]\nname = 3\n"]
)
def test_source_name_is_required(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match=r"source\.name"):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    "key",
    [
        "key",
        "api_key",
        "nzgd_api_key",
        "subscription_key",
        "token",
        "password",
        "client_secret",
        "api-key",
        "subscription-key",
        "Ocp-Apim-Subscription-Key",
        "nzgd_key",
        "secret_key",
        "access_key",
        "private_key",
        "authorization",
    ],
)
def test_secret_like_keys_are_rejected(tmp_path: Path, key: str) -> None:
    text = f'[source]\nname = "nzgd"\n{key} = "abc"\n'
    with pytest.raises(ConfigError, match="environment") as raised:
        load_config(write(tmp_path, text))
    assert f"source.{key}" in str(raised.value)


@pytest.mark.parametrize("table", ["parameters.cpt", "context"])
def test_secret_like_keys_are_rejected_in_every_table(
    tmp_path: Path, table: str
) -> None:
    text = f'[source]\nname = "nzgd"\n[{table}]\ntoken = "abc"\n'
    with pytest.raises(ConfigError, match=rf"{table}\.token"):
        load_config(write(tmp_path, text))


def test_values_that_look_like_secrets_are_rejected(tmp_path: Path) -> None:
    url = "https://h.example/c/f?sv=1&sig=AbCdEf123456&se=2"
    text = f'[source]\nname = "nzgd"\nendpoint = "{url}"\n'
    with pytest.raises(ConfigError, match=r"source\.endpoint"):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    "line",
    [
        "since = 2024-01-01",
        "since = 2024-01-01T00:00:00Z",
        "since = 12:30:00",
        "since = nan",
        "since = inf",
        "since = [1.0, -inf]",
    ],
)
def test_values_that_cannot_be_recorded_are_rejected(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError, match=r"source\.since"):
        load_config(write(tmp_path, f'[source]\nname = "local"\n{line}\n'))


def test_secret_like_keys_inside_arrays_of_tables_are_rejected(tmp_path: Path) -> None:
    text = '[source]\nname = "nzgd"\n[[source.mirrors]]\ntoken = "abc"\n'
    with pytest.raises(ConfigError, match="environment"):
        load_config(write(tmp_path, text))


def test_keyword_lists_are_not_mistaken_for_secrets(tmp_path: Path) -> None:
    text = (
        '[source]\nname = "local"\n[parameters]\ndensity_related_keywords = ["dense"]\n'
    )
    assert load_config(write(tmp_path, text)).parameters[
        "density_related_keywords"
    ] == ["dense"]


@pytest.mark.parametrize("table", ["source", "parameters", "context"])
def test_top_level_entries_must_be_tables(tmp_path: Path, table: str) -> None:
    text = f'{table} = 3\n[source]\nname = "local"\n'
    if table == "source":
        text = "source = 3\n"
    with pytest.raises(ConfigError, match=table):
        load_config(write(tmp_path, text))


def test_missing_file_and_invalid_toml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="config.toml"):
        load_config(tmp_path / "config.toml")
    with pytest.raises(ConfigError, match="config.toml"):
        load_config(write(tmp_path, "[source\n"))


def test_digest_ignores_key_order_and_tracks_values(tmp_path: Path) -> None:
    one = load_config(write(tmp_path, '[source]\nname = "local"\na = 1\nb = 2\n'))
    two = load_config(write(tmp_path, '[source]\nb = 2\na = 1\nname = "local"\n'))
    three = load_config(write(tmp_path, '[source]\nname = "local"\na = 1\nb = 3\n'))
    assert one.digest() == two.digest()
    assert one.digest() != three.digest()
    assert len(one.digest()) == 64


def test_to_json_is_canonical(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, '[source]\nname = "local"\n'))
    assert json.loads(cfg.to_json()) == {
        "context": {},
        "parameters": load_defaults()["parameters"],
        "source": "local",
        "source_options": {},
    }
    assert cfg.to_json() == json.dumps(
        json.loads(cfg.to_json()), sort_keys=True, separators=(",", ":")
    )


def test_digest_of_a_value_is_the_sha256_of_its_canonical_json() -> None:
    assert config.digest({"a": 1}) == hashlib.sha256(b'{"a":1}').hexdigest()
    assert config.digest({"b": 1, "a": 2}) == config.digest({"a": 2, "b": 1})
    assert config.digest({"a": 1}) != config.digest({"a": 2})


def test_deep_merge_does_not_mutate_inputs() -> None:
    base = {"a": {"x": 1}}
    override = {"a": {"y": 2}}
    assert deep_merge(base, override) == {"a": {"x": 1, "y": 2}}
    assert base == {"a": {"x": 1}}
    assert override == {"a": {"y": 2}}
