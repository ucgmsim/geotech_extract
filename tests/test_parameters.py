import copy
import pickle
from collections.abc import Callable

import pytest

from geotech_extract import parameters
from geotech_extract.config import ConfigError, load_defaults


@pytest.fixture
def defaults() -> dict:
    return copy.deepcopy(load_defaults()["parameters"])


def test_cpt_parameters_come_from_the_packaged_defaults(defaults: dict) -> None:
    cpt = parameters.cpt_parameters(defaults)

    assert cpt.take_unlisted_column_name_combinations is False
    assert cpt.column_name_combinations[0] == (
        "depth",
        "qc clean",
        "fs clean",
        "u2 clean",
    )
    assert ("depth", "qc", "fs", "") in cpt.column_name_combinations
    assert cpt.min_num_data_points_per_column == 3
    assert cpt.known_missing_value_placeholders[:2] == (9999, -8.888)
    assert len(cpt.known_missing_value_placeholders) == 19
    assert cpt.known_special_cases["CPT_59414"].startswith("corrupt_file")
    assert cpt.depth_scale["max_depth_step_m"] == 0.3
    assert cpt.unit_judgement["max_friction_ratio"] == 0.25


def test_integer_defaults_stay_integers(defaults: dict) -> None:
    cpt = parameters.cpt_parameters(defaults)

    assert type(cpt.depth_scale["min_distinct_depths"]) is int
    assert type(cpt.known_missing_value_placeholders[0]) is int
    assert type(cpt.known_missing_value_placeholders[1]) is float


def test_the_values_beside_a_trace_are_read_without_parameters(
    defaults: dict,
) -> None:
    # They are read by exact labels, which are tables of the code; the
    # patterns, the sentinels and the bounds of the search that guessed at
    # them went with it.
    assert "supplemental" not in defaults
    assert "search_patterns" not in defaults["cpt"]
    assert not hasattr(parameters, "supplemental_parameters")
    assert not hasattr(parameters.cpt_parameters(defaults), "search_patterns")


def test_borehole_parameters_come_from_the_packaged_defaults(defaults: dict) -> None:
    borehole = parameters.borehole_parameters(defaults)

    assert borehole.record_types[0] == "Rotary Cored borehole"
    assert len(borehole.record_types) == 5
    assert "dense" in borehole.density_related_keywords
    assert len(borehole.density_related_keywords) == 38
    assert (borehole.min_allowed_gwl, borehole.max_allowed_gwl) == (0, 1000)
    assert borehole.hammer_efficiency_bounds_percent == (20.0, 150.0)


def test_the_settings_of_curation_are_the_curation_table(defaults: dict) -> None:
    curation = parameters.curation_parameters(defaults)

    assert curation is defaults["curation"]
    assert list(curation) == [
        "quality_filter",
        "identical",
        "near_identical",
        "calibration",
    ]


def test_the_defaults_of_curation_hold_the_thresholds_of_the_old_table(
    defaults: dict,
) -> None:
    """Nothing is tuned with the move: each figure is the one deduplication had."""
    curation = parameters.curation_parameters(defaults)

    assert curation["quality_filter"] == {
        "constant_columns": ["depth_m", "qc_mpa", "fs_mpa"],
        "emptied_if_constant": ["u2_mpa"],
        "min_non_null_rows": 3,
    }
    assert curation["identical"] == {
        "same_borehole": {"max_distance_m": 1000.0, "min_readings": 2}
    }
    assert curation["near_identical"] == {
        "spatial_radius_m": 50,
        "date_window_days": 90,
        "name_similarity_min": 80,
        "trace_score_max": 0.05,
        "trace_resample_step_m": 0.05,
        "containment_frac": 0.9,
    }
    assert curation["calibration"] == {"random_pair_sample_size": 5000}
    old = defaults["dedup"]
    assert curation["near_identical"] == old["fuzzy_pass"]
    assert curation["identical"]["same_borehole"] == old["hash_pass"]["same_borehole"]


def test_a_configuration_without_the_settings_of_curation_is_refused(
    defaults: dict,
) -> None:
    del defaults["curation"]

    with pytest.raises(ConfigError, match=r"parameters\.curation must be a table"):
        parameters.curation_parameters(defaults)


def test_dedup_parameters_are_the_dedup_table_itself(defaults: dict) -> None:
    dedup = parameters.dedup_parameters(defaults)

    assert dedup is defaults["dedup"]
    assert list(dedup) == [
        "hash_pass",
        "fuzzy_pass",
        "calibration",
        "output",
        "within_record",
        "quality_filter",
        "field_plausibility_ranges",
    ]
    assert dedup["fuzzy_pass"]["spatial_radius_m"] == 50


@pytest.mark.parametrize(
    "column", ["extracted_gwl_m", "tip_net_area_ratio", "predrill_depth_m"]
)
def test_a_range_for_a_value_beside_a_cpt_trace_is_not_a_dedup_parameter(
    defaults: dict, column: str
) -> None:
    # The deduplication judged these by a range before their reader said of
    # what kind each is. A range for one of them would be read by nothing.
    ranges = defaults["dedup"]["field_plausibility_ranges"]
    ranges["cptreport"] = {"max_depth_m": [0.0, 200.0]}
    assert parameters.dedup_parameters(defaults) is defaults["dedup"]

    ranges["cptreport"][column] = [0.0, 50.0]

    with pytest.raises(ConfigError) as raised:
        parameters.dedup_parameters(defaults)

    assert str(raised.value) == (
        f"parameters.dedup.field_plausibility_ranges.cptreport.{column} "
        "is not a known parameter"
    )


@pytest.mark.parametrize(
    ("builder", "table", "key"),
    [
        (parameters.cpt_parameters, "cpt", "depth_scale"),
        (parameters.borehole_parameters, "borehole", "record_types"),
        (parameters.velocity_parameters, "velocity", "min_reading_spacing_m"),
    ],
)
def test_a_missing_parameter_is_named(
    defaults: dict, builder: Callable[[dict], object], table: str, key: str
) -> None:
    del defaults[table][key]

    with pytest.raises(ConfigError, match=rf"parameters\.{table}\.{key} is missing"):
        builder(defaults)


@pytest.mark.parametrize(
    ("builder", "table"),
    [
        (parameters.cpt_parameters, "cpt"),
        (parameters.borehole_parameters, "borehole"),
        (parameters.velocity_parameters, "velocity"),
    ],
)
def test_an_unknown_parameter_is_named(
    defaults: dict, builder: Callable[[dict], object], table: str
) -> None:
    defaults[table]["serch_patterns"] = {}

    with pytest.raises(
        ConfigError, match=rf"parameters\.{table}\.serch_patterns is not a known"
    ):
        builder(defaults)


@pytest.mark.parametrize(
    ("builder", "table"),
    [
        (parameters.cpt_parameters, "cpt"),
        (parameters.borehole_parameters, "borehole"),
        (parameters.dedup_parameters, "dedup"),
    ],
)
def test_a_parameter_group_that_is_not_a_table_is_refused(
    defaults: dict, builder: Callable[[dict], object], table: str
) -> None:
    defaults[table] = 3

    with pytest.raises(ConfigError, match=rf"parameters\.{table} must be a table"):
        builder(defaults)


def test_a_missing_parameter_group_is_refused() -> None:
    with pytest.raises(ConfigError, match=r"parameters\.cpt must be a table"):
        parameters.cpt_parameters({})


@pytest.mark.parametrize(
    "builder",
    [
        parameters.cpt_parameters,
        parameters.borehole_parameters,
    ],
)
def test_parameters_survive_pickling(
    defaults: dict, builder: Callable[[dict], object]
) -> None:
    built = builder(defaults)

    assert pickle.loads(pickle.dumps(built)) == built


def test_velocity_parameters_come_from_the_packaged_defaults(defaults: dict) -> None:
    velocity = parameters.velocity_parameters(defaults)

    assert velocity == parameters.VelocityParameters(
        min_reading_spacing_m=0.1,
        s_wave_bounds_m_per_s=(10.0, 5000.0),
        p_wave_bounds_m_per_s=(100.0, 10000.0),
    )
    assert pickle.loads(pickle.dumps(velocity)) == velocity


@pytest.mark.parametrize("bounds", [[5000.0, 10.0], [10.0], [10.0, 20.0, 30.0]])
def test_velocity_bounds_must_be_a_smaller_then_a_larger_number(
    defaults: dict, bounds: list[float]
) -> None:
    defaults["velocity"]["s_wave_bounds_m_per_s"] = bounds

    with pytest.raises(
        ConfigError,
        match=r"parameters\.velocity\.s_wave_bounds_m_per_s must be a smaller then",
    ):
        parameters.velocity_parameters(defaults)


@pytest.mark.parametrize(
    "combinations",
    [
        "depth, qc, fs",
        [["depth", "qc", "fs"]],
        [["depth", "qc", "", "u2"]],
        [["depth", "qc", "fs", 2]],
    ],
)
def test_combinations_of_column_names_that_are_not_four_names_are_refused(
    combinations: object,
) -> None:
    table = dict(load_defaults()["parameters"])
    table["cpt"] = {**table["cpt"], "column_name_combinations": combinations}

    with pytest.raises(ConfigError, match=r"parameters\.cpt\.column_name_combinations"):
        parameters.cpt_parameters(table)
