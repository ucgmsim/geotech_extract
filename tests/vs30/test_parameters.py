import copy
import math
import pickle
from pathlib import Path
from typing import Any

import pytest

from geotech_extract import parameters
from geotech_extract.config import ConfigError, load_defaults
from geotech_extract.db import shape


@pytest.fixture
def defaults() -> dict[str, Any]:
    return copy.deepcopy(load_defaults()["parameters"])


def test_the_defaults_give_the_old_steps_values(defaults: dict[str, Any]) -> None:
    vs30 = parameters.vs30_parameters(defaults)

    assert vs30.default_water_depth_cpt_m == 1.0
    assert vs30.default_water_depth_borehole_m == 2.0
    assert vs30.default_net_area_ratio == 0.8
    assert vs30.default_hammer_energy_ratio_percent == 75.0
    assert vs30.default_borehole_diameter_mm == 150.0
    assert vs30.refused_test_n_value == 50.0
    assert vs30.max_n_value == 100.0
    assert vs30.spt_stress_depth_offset_m == 0.3048
    assert vs30.profile_ln_stddev == 0.2
    assert vs30.min_readings == 2
    assert type(vs30.min_readings) is int
    assert vs30.soil_unit_weights_kn_per_m3["clay"] == (16.0, 18.0)
    assert vs30.soil_unit_weights_kn_per_m3["silt"] == (19.0, 17.0)
    assert vs30.soil_unit_weights_kn_per_m3["peat"] == (3.0, 10.0)
    soil_types = next(
        column.words
        for table in shape.TABLES
        if table.name == "soil_layer_type"
        for column in table.columns
        if column.name == "soil_type"
    )
    assert len(soil_types) == 14
    assert set(vs30.soil_unit_weights_kn_per_m3) == set(soil_types)
    assert pickle.loads(pickle.dumps(vs30)) == vs30


def test_a_soil_type_without_unit_weights_is_refused(
    defaults: dict[str, Any],
) -> None:
    # A workspace cannot remove a row (its overrides are merged into the
    # defaults, so the row stays), so the accessor is given the mapping.
    del defaults["vs30"]["soil_unit_weights_kn_per_m3"]["peat"]

    with pytest.raises(ConfigError, match="peat"):
        parameters.vs30_parameters(defaults)


@pytest.mark.parametrize(
    "weights",
    [[16.0], [16.0, 18.0, 19.0], [0.0, 18.0], [16.0, -1.0], [16.0, "x"], 17.0],
)
def test_a_unit_weight_that_is_not_two_positive_numbers_is_refused(
    defaults: dict[str, Any], weights: object
) -> None:
    defaults["vs30"]["soil_unit_weights_kn_per_m3"]["clay"] = weights

    with pytest.raises(ConfigError, match="clay"):
        parameters.vs30_parameters(defaults)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("default_net_area_ratio", 0.0),
        ("default_net_area_ratio", 1.1),
        ("default_hammer_energy_ratio_percent", 0.0),
        ("default_hammer_energy_ratio_percent", 150.5),
        ("default_water_depth_cpt_m", -0.1),
        ("default_water_depth_borehole_m", -0.1),
        ("max_n_value", 49.0),
        ("default_borehole_diameter_mm", 0.0),
        ("profile_ln_stddev", 0.0),
        ("min_readings", 0),
    ],
)
def test_a_default_out_of_range_is_refused(
    defaults: dict[str, Any], key: str, value: float
) -> None:
    defaults["vs30"][key] = value

    with pytest.raises(ConfigError, match=key):
        parameters.vs30_parameters(defaults)


def test_the_velocity_bounds_are_those_of_a_measured_s_wave_velocity(
    defaults: dict[str, Any],
) -> None:
    vs30 = parameters.vs30_parameters(defaults)

    assert vs30.vs_bounds_m_per_s == (10.0, 5000.0)
    assert vs30.vs_bounds_m_per_s == tuple(
        defaults["velocity"]["s_wave_bounds_m_per_s"]
    )


def test_velocity_bounds_given_as_whole_numbers_are_taken_as_floats(
    defaults: dict[str, Any],
) -> None:
    defaults["vs30"]["vs_bounds_m_per_s"] = [20, 3000]

    bounds = parameters.vs30_parameters(defaults).vs_bounds_m_per_s

    assert bounds == (20.0, 3000.0)
    assert all(type(bound) is float for bound in bounds)


@pytest.mark.parametrize(
    "bounds",
    [
        [0.0, 5000.0],
        [-10.0, 5000.0],
        [10.0, 10.0],
        [5000.0, 10.0],
        [10.0],
        [10.0, 100.0, 5000.0],
        [10.0, math.inf],
        [math.nan, 5000.0],
        [True, 5000.0],
        ["10", 5000.0],
        5000.0,
        "10, 5000",
    ],
)
def test_velocity_bounds_that_are_not_two_rising_numbers_above_0_are_refused(
    defaults: dict[str, Any], bounds: object
) -> None:
    defaults["vs30"]["vs_bounds_m_per_s"] = bounds

    with pytest.raises(
        ConfigError,
        match=r"parameters\.vs30\.vs_bounds_m_per_s must be two finite numbers above 0",
    ):
        parameters.vs30_parameters(defaults)


LIMITS = ("max_profile_start_m", "max_profile_gap_m")


def test_the_limits_on_a_profile_are_3_m_on_its_start_and_5_m_on_its_gaps(
    defaults: dict[str, Any],
) -> None:
    """The user's decision of 4 December 2026: on by default."""
    vs30 = parameters.vs30_parameters(defaults)

    assert vs30.max_profile_start_m == 3.0
    assert vs30.max_profile_gap_m == 5.0


@pytest.mark.parametrize("key", LIMITS)
@pytest.mark.parametrize("value", [math.inf, 0.5, 12, 1e-3])
def test_a_limit_on_a_profile_is_a_number_above_0_or_inf(
    defaults: dict[str, Any], key: str, value: float
) -> None:
    defaults["vs30"][key] = value

    taken = getattr(parameters.vs30_parameters(defaults), key)

    assert taken == value
    assert type(taken) is float


@pytest.mark.parametrize("key", LIMITS)
@pytest.mark.parametrize(
    "value", [math.nan, 0, 0.0, -1.0, -math.inf, True, False, "3", "inf", None, [3.0]]
)
def test_a_limit_on_a_profile_that_is_not_a_number_above_0_or_inf_is_refused(
    defaults: dict[str, Any], key: str, value: object
) -> None:
    defaults["vs30"][key] = value

    with pytest.raises(
        ConfigError,
        match=rf"parameters\.vs30\.{key} must be a number above 0, or inf for no limit",
    ):
        parameters.vs30_parameters(defaults)


def test_the_defaults_say_what_each_limit_is_for_and_that_inf_is_no_limit() -> None:
    text = (Path(parameters.__file__).parent / "resources" / "defaults.toml").read_text(
        encoding="utf-8"
    )
    vs30 = text[text.index("[parameters.vs30]") :]
    vs30 = vs30[: vs30.index("[parameters.vs30.soil_unit_weights_kn_per_m3]")]
    comment_lines = {}
    for key in LIMITS:
        lines = vs30[: vs30.index(f"{key} =")].splitlines()
        above = []
        for line in reversed(lines):
            if not line.startswith("#"):
                break
            above.append(line.lstrip("# "))
        comment_lines[key] = " ".join(reversed(above))

    for key in LIMITS:
        assert "inf for no limit" in comment_lines[key], key
        assert "not eligible" in comment_lines[key], key
        assert "less reliable" in comment_lines[key], key
    start, gap = (comment_lines[key] for key in LIMITS)
    assert "from the surface" in start
    assert "profile_top_m" in start
    assert "halfway" in gap
    assert "largest_gap_m" in gap
    assert "within the depth the estimate averages to" in gap


def test_a_missing_or_unknown_key_is_refused(defaults: dict[str, Any]) -> None:
    defaults["vs30"]["unknown"] = 1.0
    with pytest.raises(ConfigError, match="not a known parameter"):
        parameters.vs30_parameters(defaults)
    del defaults["vs30"]["unknown"]
    del defaults["vs30"]["max_n_value"]
    with pytest.raises(ConfigError, match="max_n_value is missing"):
        parameters.vs30_parameters(defaults)
