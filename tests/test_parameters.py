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
    assert len(cpt.known_missing_value_placeholders) == 23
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


def test_a_configuration_without_the_settings_of_curation_is_refused(
    defaults: dict,
) -> None:
    del defaults["curation"]

    with pytest.raises(ConfigError, match=r"parameters\.curation must be a table"):
        parameters.curation_parameters(defaults)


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
        (parameters.curation_parameters, "curation"),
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


# The line gives each of the two names as the settings write it, so that a
# search of the files for it, with its quotes, finds it.
@pytest.mark.parametrize(
    ("added", "said"),
    [
        # The name of a depth, listed again as a pore pressure.
        (
            ["test length", "qc", "fs", "depth"],
            (
                '"depth" is listed for the depth and "depth" for the pore '
                "pressure, and the package compares both as 'depth'"
            ),
        ),
        # The same name as the settings compare it: case, underscores and
        # spaces do not make it another name.
        (
            ["test length", "qc", "fs", "DEPTH"],
            (
                '"depth" is listed for the depth and "DEPTH" for the pore '
                "pressure, and the package compares both as 'depth'"
            ),
        ),
        (
            ["test length", "qc", "Cone_Resistance", ""],
            (
                '"cone resistance" is listed for the cone resistance and '
                '"Cone_Resistance" for the sleeve friction, and the package '
                "compares both as 'cone resistance'"
            ),
        ),
    ],
)
def test_a_name_listed_for_two_quantities_is_refused_before_extraction(
    added: list[str], said: str
) -> None:
    table = dict(load_defaults()["parameters"])
    listed = [*table["cpt"]["column_name_combinations"], added]
    table["cpt"] = {**table["cpt"], "column_name_combinations": listed}

    with pytest.raises(ConfigError) as raised:
        parameters.cpt_parameters(table)

    assert str(raised.value) == (
        f"parameters.cpt.column_name_combinations: {said}; list the name for one "
        "quantity only"
    )


def test_a_name_listed_twice_for_one_quantity_is_kept() -> None:
    table = dict(load_defaults()["parameters"])
    added = [["Depth", "qc", "fs", ""], ["depth", "QC", "f_s", ""]]
    listed = [*table["cpt"]["column_name_combinations"], *added]
    table["cpt"] = {**table["cpt"], "column_name_combinations": listed}

    cpt = parameters.cpt_parameters(table)

    assert cpt.column_name_combinations[-2:] == (
        ("Depth", "qc", "fs", ""),
        ("depth", "QC", "f_s", ""),
    )


_CPT = parameters.cpt_parameters
_BOREHOLE = parameters.borehole_parameters
_VELOCITY = parameters.velocity_parameters
_CURATION = parameters.curation_parameters
_WHOLE = "must be a whole number, 0 or more"


# A setting that makes no sense, given in place of its default, and the
# words of its refusal after the setting's dotted name.
@pytest.mark.parametrize(
    ("builder", "place", "value", "words"),
    [
        (_CPT, "cpt.min_num_data_points_per_column", -1, _WHOLE),
        (_CPT, "cpt.depth_scale.min_depth_step_m", -0.004, "must be 0 or more"),
        (
            _CPT,
            "cpt.depth_scale.min_depth_step_m",
            0.5,
            "must be below max_depth_step_m",
        ),
        (_CPT, "cpt.depth_scale.max_depth_m", 0.0, "must be above 0"),
        (_CPT, "cpt.depth_scale.usual_depth_step_m", -0.014, "must be above 0"),
        (_CPT, "cpt.depth_scale.min_distinct_depths", -10, _WHOLE),
        (_CPT, "cpt.unit_judgement.min_rows", -10, _WHOLE),
        (_CPT, "cpt.unit_judgement.qc_kpa_threshold", -100.0, "must be 0 or more"),
        (
            _CPT,
            "cpt.unit_judgement.max_share_above_qc_kpa_threshold",
            1.5,
            "must be from 0 to 1",
        ),
        (_CPT, "cpt.unit_judgement.max_plausible_qc_mpa", -150.0, "must be 0 or more"),
        (
            _CPT,
            "cpt.unit_judgement.max_share_above_plausible_qc",
            -0.05,
            "must be from 0 to 1",
        ),
        (_CPT, "cpt.unit_judgement.max_friction_ratio", -0.25, "must be 0 or more"),
        (
            _CPT,
            "cpt.unit_judgement.min_qc_for_friction_ratio_mpa",
            -0.1,
            "must be 0 or more",
        ),
        (
            _CPT,
            "cpt.unit_judgement.max_share_above_friction_ratio",
            2.0,
            "must be from 0 to 1",
        ),
        (
            _CPT,
            "cpt.unit_judgement.share_above_friction_ratio_in_doubt",
            0.3,
            "must be at most max_share_above_friction_ratio",
        ),
        (
            _CPT,
            "cpt.unit_judgement.least_friction_ratio_of_kpa",
            -1.0,
            "must be 0 or more",
        ),
        (_CPT, "cpt.unit_judgement.max_plausible_fs_mpa", -5.0, "must be 0 or more"),
        (_CPT, "cpt.unit_judgement.water_mpa_per_m", -0.0098, "must be 0 or more"),
        (
            _CPT,
            "cpt.unit_judgement.pore_pressure_margin_mpa",
            -0.3,
            "must be 0 or more",
        ),
        (_CPT, "cpt.unit_judgement.pore_pressure_per_qc", -1.5, "must be 0 or more"),
        (
            _CPT,
            "cpt.unit_judgement.pore_pressure_qc_cap_mpa",
            -2.0,
            "must be 0 or more",
        ),
        (
            _CPT,
            "cpt.unit_judgement.max_share_above_pore_pressure_bound",
            1.25,
            "must be from 0 to 1",
        ),
        (
            _CPT,
            "cpt.unit_judgement.share_above_pore_pressure_bound_in_doubt",
            0.3,
            "must be at most max_share_above_pore_pressure_bound",
        ),
        (_BOREHOLE, "borehole.min_allowed_gwl", 1500, "must be below max_allowed_gwl"),
        (
            _BOREHOLE,
            "borehole.hammer_efficiency_bounds_percent",
            [-20.0, 150.0],
            "must be a smaller then a larger number, both 0 or more",
        ),
        (_VELOCITY, "velocity.min_reading_spacing_m", -0.1, "must be 0 or more"),
        (
            _VELOCITY,
            "velocity.p_wave_bounds_m_per_s",
            [-100.0, 10000.0],
            "must be a smaller then a larger number, both 0 or more",
        ),
        (
            _CURATION,
            "curation.quality_filter.min_non_null_rows",
            -3,
            _WHOLE,
        ),
        (
            _CURATION,
            "curation.identical.same_borehole.max_distance_m",
            -1000.0,
            "must be 0 or more",
        ),
        (_CURATION, "curation.identical.same_borehole.min_readings", -2, _WHOLE),
        (
            _CURATION,
            "curation.near_identical.spatial_radius_m",
            -50,
            "must be 0 or more",
        ),
        (
            _CURATION,
            "curation.near_identical.date_window_days",
            -90,
            "must be 0 or more",
        ),
        (
            _CURATION,
            "curation.near_identical.name_similarity_min",
            120,
            "must be from 0 to 100",
        ),
        (
            _CURATION,
            "curation.near_identical.trace_score_max",
            -0.05,
            "must be 0 or more",
        ),
        (
            _CURATION,
            "curation.near_identical.trace_resample_step_m",
            0.0,
            "must be above 0",
        ),
        (
            _CURATION,
            "curation.near_identical.containment_frac",
            9,
            "must be from 0 to 1",
        ),
        (_CURATION, "curation.calibration.random_pair_sample_size", -5000, _WHOLE),
    ],
)
def test_a_setting_that_makes_no_sense_is_refused_with_what_it_must_be(
    defaults: dict,
    builder: Callable[[dict], object],
    place: str,
    value: object,
    words: str,
) -> None:
    *tables, key = place.split(".")
    table = defaults
    for name in tables:
        table = table[name]
    table[key] = value

    with pytest.raises(ConfigError) as raised:
        builder(defaults)

    # The setting and what it must be; not the value given.
    assert str(raised.value) == f"parameters.{place} {words}"


@pytest.mark.parametrize(
    "builder", [_CPT, _BOREHOLE, _VELOCITY, _CURATION, parameters.vs30_parameters]
)
def test_the_packaged_defaults_pass_their_own_checks(
    defaults: dict, builder: Callable[[dict], object]
) -> None:
    builder(defaults)


def test_the_bounds_of_the_water_level_may_be_decimals(defaults: dict) -> None:
    defaults["borehole"]["min_allowed_gwl"] = 0.5
    defaults["borehole"]["max_allowed_gwl"] = 999.5

    borehole = parameters.borehole_parameters(defaults)

    assert (borehole.min_allowed_gwl, borehole.max_allowed_gwl) == (0.5, 999.5)
