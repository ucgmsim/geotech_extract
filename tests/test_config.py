import hashlib
import json
import re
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


def test_a_known_source_key_becomes_an_option(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, '[source]\nname = "local"\nroot = "/data/x"\n'))
    assert cfg.source_options == {"root": "/data/x"}


def test_an_unknown_source_key_is_refused(tmp_path: Path) -> None:
    text = '[source]\nname = "nzgd"\nfile_dir = "x"\n'
    with pytest.raises(
        ConfigError, match=r"source\.file_dir is not a known setting"
    ) as info:
        load_config(write(tmp_path, text))
    for known in (
        "root",
        "types",
        "files_dir",
        "investigation_catalog",
        "id_registry",
        "sync",
    ):
        assert known in str(info.value)


@pytest.mark.parametrize("key", ["files_dir", "investigation_catalog", "id_registry"])
@pytest.mark.parametrize("value", ['""', "3", '["a"]'])
def test_a_source_path_must_be_a_non_empty_string(
    tmp_path: Path, key: str, value: str
) -> None:
    with pytest.raises(ConfigError) as raised:
        load_config(write(tmp_path, f'[source]\nname = "nzgd"\n{key} = {value}\n'))
    assert str(raised.value).endswith(f"source.{key} must be a non-empty string")


@pytest.mark.parametrize(
    "line",
    [
        'types = "SCP"',
        "types = []",
        'types = ["SCP", ""]',
        'types = ["SCP", "SCP"]',
        "types = [1]",
    ],
)
def test_source_types_must_be_a_list_of_names(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError, match=r"source\.types"):
        load_config(write(tmp_path, f'[source]\nname = "nzgd"\n{line}\n'))


@pytest.mark.parametrize("line", ['root = ""', "root = 3"])
def test_source_root_must_be_a_non_empty_string(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError, match=r"source\.root"):
        load_config(write(tmp_path, f'[source]\nname = "nzgd"\n{line}\n'))


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("max_archived_files = -1", "max_archived_files"),
        ("max_records_gone = 1.5", "max_records_gone"),
        ("max_archived_files = true", "max_archived_files"),
        ("max_fetched_files = 1\nmax_fetched = 2", "max_fetched"),
    ],
)
def test_source_sync_takes_only_its_limits(tmp_path: Path, line: str, key: str) -> None:
    text = f'[source]\nname = "nzgd"\n[source.sync]\n{line}\n'
    with pytest.raises(ConfigError, match=rf"source\.sync\.{key}"):
        load_config(write(tmp_path, text))


def test_source_sync_must_be_a_table(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"source\.sync"):
        load_config(write(tmp_path, '[source]\nname = "nzgd"\nsync = 3\n'))


def test_known_source_keys_are_kept(tmp_path: Path) -> None:
    text = (
        '[source]\nname = "nzgd"\nroot = "/data/x"\ntypes = ["SCP", "CPT"]\n'
        'files_dir = "f"\ninvestigation_catalog = "c.csv"\nid_registry = "r.db"\n'
        "[source.sync]\nmax_archived_files = 0\nmax_records_gone = 5\n"
        "max_fetched_files = 100\n"
    )
    cfg = load_config(write(tmp_path, text))
    assert cfg.source_options == {
        "root": "/data/x",
        "types": ["SCP", "CPT"],
        "files_dir": "f",
        "investigation_catalog": "c.csv",
        "id_registry": "r.db",
        "sync": {
            "max_archived_files": 0,
            "max_records_gone": 5,
            "max_fetched_files": 100,
        },
    }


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


def test_the_limits_on_a_vs30_profile_may_be_inf_for_no_limit(tmp_path: Path) -> None:
    """What `gex vs30` tells its user to write; the step records it as no limit."""
    text = (
        '[source]\nname = "local"\n'
        "[parameters.vs30]\nmax_profile_start_m = inf\nmax_profile_gap_m = +inf\n"
    )

    vs30 = load_config(write(tmp_path, text)).parameters["vs30"]

    assert vs30["max_profile_start_m"] == vs30["max_profile_gap_m"] == float("inf")


@pytest.mark.parametrize(
    "line",
    [
        "max_profile_start_m = -inf",
        "max_profile_start_m = nan",
        "max_profile_gap_m = -inf",
        "max_profile_gap_m = nan",
        "max_n_value = inf",
        "vs_bounds_m_per_s = [10.0, inf]",
    ],
)
def test_no_other_value_of_the_vs30_settings_may_be_infinite(
    tmp_path: Path, line: str
) -> None:
    text = f'[source]\nname = "local"\n[parameters.vs30]\n{line}\n'

    with pytest.raises(ConfigError, match=r"parameters\.vs30\..*not a finite number"):
        load_config(write(tmp_path, text))


def test_secret_like_keys_inside_arrays_of_tables_are_rejected(tmp_path: Path) -> None:
    text = '[source]\nname = "nzgd"\n[[source.mirrors]]\ntoken = "abc"\n'
    with pytest.raises(ConfigError, match="environment"):
        load_config(write(tmp_path, text))


def test_keyword_lists_are_not_mistaken_for_secrets(tmp_path: Path) -> None:
    text = (
        '[source]\nname = "local"\n'
        '[parameters.borehole]\ndensity_related_keywords = ["dense"]\n'
    )
    assert load_config(write(tmp_path, text)).parameters["borehole"][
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
    one = load_config(
        write(tmp_path, '[source]\nname = "local"\nroot = "a"\nfiles_dir = "b"\n')
    )
    two = load_config(
        write(tmp_path, '[source]\nfiles_dir = "b"\nroot = "a"\nname = "local"\n')
    )
    three = load_config(
        write(tmp_path, '[source]\nname = "local"\nroot = "a"\nfiles_dir = "c"\n')
    )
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


@pytest.mark.parametrize(
    ("override", "named"),
    [
        ("[parameters.cpts]\nmin_num_data_points_per_column = 3", "parameters.cpts"),
        ("[parameters]\nmin_allowed_gwl = 0", "parameters.min_allowed_gwl"),
        (
            "[parameters.curation.near_identcal]\nspatial_radius_m = 500",
            "parameters.curation.near_identcal",
        ),
        # Curation reads the settings it has and takes no others.
        (
            "[parameters.curation.quality_filter]\nenabled_record_types = ['CPT']",
            "parameters.curation.quality_filter.enabled_record_types",
        ),
        (
            "[parameters.cpt.depth_scale]\ncm_treshold = 50",
            "parameters.cpt.depth_scale.cm_treshold",
        ),
        (
            "[parameters.cpt.unit_judgement]\nmax_friction_ration = 0.25",
            "parameters.cpt.unit_judgement.max_friction_ration",
        ),
        # The settings of the search that guessed at the values beside a
        # trace went with it.
        (
            "[parameters.supplemental]\ngwl_no_water_sentinels = [-30]",
            "parameters.supplemental",
        ),
        (
            "[parameters.cpt.search_patterns.depth]\ncharacters = ['m']",
            "parameters.cpt.search_patterns",
        ),
    ],
)
def test_an_override_of_a_parameter_that_does_not_exist_is_refused(
    tmp_path: Path, override: str, named: str
) -> None:
    path = write(tmp_path, f'[source]\nname = "local"\n{override}\n')

    with pytest.raises(ConfigError) as raised:
        load_config(path)

    assert str(raised.value) == f"{path}: {named} is not a known parameter"


@pytest.mark.parametrize(
    "override",
    [
        "[parameters.dedup.fuzzy_pass]\nspatial_radius_m = 500",
        "[parameters.dedup.hash_pass.same_borehole]\nmax_distance_m = 10.0",
        '[parameters.dedup.output]\nreport_filename = "merged.csv"',
        "[parameters.dedup]",
        "[parameters]\ndedup = 3",
    ],
)
def test_the_settings_of_the_old_deduplication_are_refused_with_what_to_change(
    tmp_path: Path, override: str
) -> None:
    """A configuration written before curation names where its settings go."""
    path = write(tmp_path, f'[source]\nname = "local"\n{override}\n')

    with pytest.raises(ConfigError) as raised:
        load_config(path)

    assert str(raised.value) == (
        f"{path}: parameters.dedup held the settings of the old deduplication, "
        "which curation has replaced. Remove it, and give the settings that are "
        "still wanted under parameters.curation: quality_filter, "
        "identical.same_borehole (it was hash_pass.same_borehole), near_identical "
        "(it was fuzzy_pass) and calibration. The columns of quality_filter are "
        "now lists of the columns of cpt_reading, under their names there: "
        "depth_m, qc_mpa, fs_mpa, u2_mpa."
    )
    assert "is not a known parameter" not in str(raised.value)


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        (
            '[parameters.borehole]\nmax_allowed_gwl = "1000"',
            "parameters.borehole.max_allowed_gwl must be a whole number",
        ),
        (
            "[parameters.cpt]\nmin_num_data_points_per_column = 2.5",
            "parameters.cpt.min_num_data_points_per_column must be a whole number",
        ),
        (
            "[parameters.cpt]\nmin_num_data_points_per_column = true",
            "parameters.cpt.min_num_data_points_per_column must be a whole number",
        ),
        (
            '[parameters.cpt.unit_judgement]\nmax_friction_ratio = "0.25"',
            "parameters.cpt.unit_judgement.max_friction_ratio must be a number",
        ),
        (
            "[parameters.curation.near_identical]\nspatial_radius_m = '50'",
            "parameters.curation.near_identical.spatial_radius_m must be a whole number",
        ),
        (
            "[parameters.curation.quality_filter]\nconstant_columns = 'depth_m'",
            "parameters.curation.quality_filter.constant_columns must be a list",
        ),
        (
            "[parameters.borehole]\nrecord_types = 'Wash boring'",
            "parameters.borehole.record_types must be a list",
        ),
        (
            "[parameters.borehole]\nrecord_types = ['Wash boring', 2]",
            "parameters.borehole.record_types must be a list of text",
        ),
        (
            "[parameters.cpt]\nknown_missing_value_placeholders = [9999, '-8.888']",
            "parameters.cpt.known_missing_value_placeholders must be a list of numbers",
        ),
        (
            "[parameters.cpt]\ndepth_scale = 3",
            "parameters.cpt.depth_scale must be a table",
        ),
        (
            "[parameters.cpt.known_special_cases]\nCPT_1 = 3",
            "parameters.cpt.known_special_cases.CPT_1 must be text",
        ),
    ],
)
def test_an_override_of_the_wrong_kind_is_refused(
    tmp_path: Path, override: str, problem: str
) -> None:
    path = write(tmp_path, f'[source]\nname = "local"\n{override}\n')

    with pytest.raises(ConfigError, match=re.escape(problem)) as raised:
        load_config(path)

    assert str(raised.value).startswith(f"{path}: {problem}, like the default")


def test_overrides_of_the_right_kind_are_merged(tmp_path: Path) -> None:
    text = """
[source]
name = "local"

[parameters.cpt]
min_num_data_points_per_column = 5
known_missing_value_placeholders = []

[parameters.cpt.known_special_cases]
CPT_1 = "corrupt_file - unreadable"

[parameters.cpt.unit_judgement]
max_friction_ratio = 1

[parameters.curation.near_identical]
spatial_radius_m = 25

[parameters.curation.quality_filter]
constant_columns = ["depth_m"]
"""
    defaults = load_defaults()["parameters"]

    parameters = load_config(write(tmp_path, text)).parameters

    assert parameters["cpt"]["min_num_data_points_per_column"] == 5
    assert parameters["cpt"]["known_missing_value_placeholders"] == []
    assert parameters["cpt"]["known_special_cases"] == {
        **defaults["cpt"]["known_special_cases"],
        "CPT_1": "corrupt_file - unreadable",
    }
    assert parameters["cpt"]["unit_judgement"]["max_friction_ratio"] == 1
    # A table of curation keeps the settings that were not overridden, and
    # a list is replaced whole.
    assert parameters["curation"]["near_identical"] == {
        **defaults["curation"]["near_identical"],
        "spatial_radius_m": 25,
    }
    assert parameters["curation"]["quality_filter"] == {
        **defaults["curation"]["quality_filter"],
        "constant_columns": ["depth_m"],
    }
    assert parameters["curation"]["identical"] == defaults["curation"]["identical"]
    assert parameters["borehole"] == defaults["borehole"]
