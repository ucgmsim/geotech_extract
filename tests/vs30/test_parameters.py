import copy
import pickle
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


def test_a_missing_or_unknown_key_is_refused(defaults: dict[str, Any]) -> None:
    defaults["vs30"]["unknown"] = 1.0
    with pytest.raises(ConfigError, match="not a known parameter"):
        parameters.vs30_parameters(defaults)
    del defaults["vs30"]["unknown"]
    del defaults["vs30"]["max_n_value"]
    with pytest.raises(ConfigError, match="max_n_value is missing"):
        parameters.vs30_parameters(defaults)
