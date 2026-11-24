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

    assert cpt.search_patterns["depth"]["substrings"] == [
        "depth",
        "length",
        "top",
        "h ",
    ]
    assert cpt.avoid_columns_containing_if_possible == ("clean",)
    assert cpt.take_unlisted_column_name_combinations is True
    assert cpt.column_name_combinations[0] == (
        "depth",
        "qc clean",
        "fs clean",
        "u2 clean",
    )
    assert ("depth", "qc", "fs", "") in cpt.column_name_combinations
    assert cpt.min_num_data_points_per_column == 3
    assert cpt.min_numerical_surplus_per_row == 3
    assert cpt.known_missing_value_placeholders[:2] == (9999, -8.888)
    assert len(cpt.known_missing_value_placeholders) == 19
    assert cpt.known_special_cases["CPT_59414"].startswith("corrupt_file")
    assert cpt.column_data_validation["min_data_rows_for_scoring"] == 10
    assert cpt.infer_wrong_units_thresholds["qc_kpa_threshold"] == 100
    assert cpt.infer_wrong_units_thresholds["max_depth_step_m"] == 0.3


def test_integer_defaults_stay_integers(defaults: dict) -> None:
    cpt = parameters.cpt_parameters(defaults)

    assert type(cpt.infer_wrong_units_thresholds["min_distinct_depths"]) is int
    assert type(cpt.known_missing_value_placeholders[0]) is int
    assert type(cpt.known_missing_value_placeholders[1]) is float


def test_supplemental_parameters_come_from_the_packaged_defaults(
    defaults: dict,
) -> None:
    supplemental = parameters.supplemental_parameters(defaults)

    assert supplemental.gwl_no_water_sentinels == frozenset({-30.0, -60.0, -100.0})
    assert (supplemental.min_allowed_gwl, supplemental.max_allowed_gwl) == (0, 1000)
    assert supplemental.min_allowed_predrill_depth == 0
    assert supplemental.max_allowed_predrill_depth == 50
    assert supplemental.min_allowed_tip_net_area_ratio == 0.2
    assert supplemental.max_allowed_tip_net_area_ratio == 1.0


def test_borehole_parameters_come_from_the_packaged_defaults(defaults: dict) -> None:
    borehole = parameters.borehole_parameters(defaults)

    assert borehole.record_types[0] == "Rotary Cored borehole"
    assert len(borehole.record_types) == 5
    assert "dense" in borehole.density_related_keywords
    assert len(borehole.density_related_keywords) == 38
    assert (borehole.min_allowed_gwl, borehole.max_allowed_gwl) == (0, 1000)
    assert borehole.hammer_efficiency_bounds_percent == (20.0, 150.0)


def test_dedup_parameters_are_the_dedup_table_itself(defaults: dict) -> None:
    dedup = parameters.dedup_parameters(defaults)

    assert dedup is defaults["dedup"]
    assert list(dedup) == [
        "hash_pass",
        "fuzzy_pass",
        "calibration",
        "output",
        "within_record_supplemental",
        "within_record",
        "quality_filter",
        "field_plausibility_ranges",
    ]
    assert dedup["fuzzy_pass"]["spatial_radius_m"] == 50


@pytest.mark.parametrize(
    ("builder", "table", "key"),
    [
        (parameters.cpt_parameters, "cpt", "search_patterns"),
        (parameters.supplemental_parameters, "supplemental", "gwl_no_water_sentinels"),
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
        (parameters.supplemental_parameters, "supplemental"),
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


def test_a_missing_bound_is_named_with_its_full_path(defaults: dict) -> None:
    del defaults["supplemental"]["allowed_bounds"]["max_allowed_gwl"]

    with pytest.raises(
        ConfigError,
        match=r"parameters\.supplemental\.allowed_bounds\.max_allowed_gwl is missing",
    ):
        parameters.supplemental_parameters(defaults)


@pytest.mark.parametrize(
    ("builder", "table"),
    [
        (parameters.cpt_parameters, "cpt"),
        (parameters.supplemental_parameters, "supplemental"),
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
        parameters.supplemental_parameters,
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
