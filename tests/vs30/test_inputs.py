import copy
import dataclasses
import math
from typing import Any

import pytest

from geotech_extract import parameters
from geotech_extract.config import load_defaults
from geotech_extract.parameters import Vs30Parameters
from geotech_extract.vs30 import inputs
from geotech_extract.vs30.inputs import SptTest

NAN = math.nan


@pytest.fixture
def params() -> Vs30Parameters:
    return parameters.vs30_parameters(copy.deepcopy(load_defaults()["parameters"]))


def sounding(params: Vs30Parameters, **kw: Any) -> inputs.Chosen:
    args = {
        "measured_m": None,
        "assumed_m": None,
        "not_encountered": False,
        "deepest_reading_m": 10.0,
        "modelled_m": None,
        "parameters": params,
    }
    args.update(kw)
    return inputs.water_depth_of_a_sounding(**args)


def test_sounding_water_rungs_in_order(params: Vs30Parameters) -> None:
    full: dict[str, Any] = {
        "measured_m": 1.5,
        "assumed_m": 2.5,
        "not_encountered": True,
        "modelled_m": 3.5,
    }
    assert sounding(params, **full) == inputs.Chosen(1.5, inputs.MEASURED)
    full["measured_m"] = None
    assert sounding(params, **full) == inputs.Chosen(2.5, inputs.ASSUMED)
    full["assumed_m"] = None
    assert sounding(params, **full) == inputs.Chosen(10.01, inputs.NOT_ENCOUNTERED)
    full["not_encountered"] = False
    assert sounding(params, **full) == inputs.Chosen(3.5, inputs.MODEL)
    full["modelled_m"] = None
    assert sounding(params, **full) == inputs.Chosen(
        params.default_water_depth_cpt_m, inputs.DEFAULT
    )


def test_sounding_not_encountered_is_just_below_the_deepest_reading(
    params: Vs30Parameters,
) -> None:
    got = sounding(params, not_encountered=True, deepest_reading_m=12.3)
    assert got.value == pytest.approx(12.31)
    assert got.origin == inputs.NOT_ENCOUNTERED


@pytest.mark.parametrize("bad", [NAN, 0.0 - 1e-12, -0.5, math.inf * -1])
def test_sounding_values_below_zero_or_nan_are_no_value(
    params: Vs30Parameters, bad: float
) -> None:
    assert sounding(params, measured_m=bad, assumed_m=2.0).origin == inputs.ASSUMED
    assert sounding(params, assumed_m=bad, modelled_m=3.0).origin == inputs.MODEL
    assert sounding(params, modelled_m=bad).origin == inputs.DEFAULT


def test_sounding_zero_is_a_value(params: Vs30Parameters) -> None:
    assert sounding(params, measured_m=0.0) == inputs.Chosen(0.0, inputs.MEASURED)


@pytest.mark.parametrize("deepest", [NAN, 0.0, -1.0, math.inf])
def test_not_encountered_needs_a_usable_deepest_reading(
    params: Vs30Parameters, deepest: float
) -> None:
    with pytest.raises(ValueError, match="deepest"):
        sounding(params, not_encountered=True, deepest_reading_m=deepest)


def test_borehole_water_rungs(params: Vs30Parameters) -> None:
    f = inputs.water_depth_of_a_borehole
    assert f(measured_m=1.0, modelled_m=2.0, parameters=params) == inputs.Chosen(
        1.0, inputs.MEASURED
    )
    assert f(measured_m=None, modelled_m=2.0, parameters=params) == inputs.Chosen(
        2.0, inputs.MODEL
    )
    assert f(measured_m=NAN, modelled_m=-0.5, parameters=params) == inputs.Chosen(
        params.default_water_depth_borehole_m, inputs.DEFAULT
    )
    assert (
        f(measured_m=-1.0, modelled_m=NAN, parameters=params).origin == inputs.DEFAULT
    )


def test_the_default_water_depth_is_returned_as_it_is(params: Vs30Parameters) -> None:
    p = dataclasses.replace(params, default_water_depth_cpt_m=0.0)
    assert sounding(p) == inputs.Chosen(0.0, inputs.DEFAULT)


def test_net_area_ratio(params: Vs30Parameters) -> None:
    assert inputs.net_area_ratio(0.75, params) == inputs.Chosen(
        0.75, inputs.FROM_THE_FILE
    )
    assert inputs.net_area_ratio(1.0, params).origin == inputs.FROM_THE_FILE
    for bad in (None, NAN, 0.0, -0.1, 1.01):
        assert inputs.net_area_ratio(bad, params) == inputs.Chosen(
            params.default_net_area_ratio, inputs.DEFAULT
        )


def test_energy_ratio_rungs(params: Vs30Parameters) -> None:
    d = params.default_hammer_energy_ratio_percent
    assert inputs.energy_ratio(60.0, [70.0, 70.0], params) == inputs.Chosen(
        60.0, inputs.FROM_THE_FILE
    )
    assert inputs.energy_ratio(None, [70.0, None, 70.0], params) == inputs.Chosen(
        70.0, inputs.FROM_THE_TESTS
    )
    assert inputs.energy_ratio(None, [70.0, 80.0], params) == inputs.Chosen(
        d, inputs.DEFAULT
    )
    assert inputs.energy_ratio(None, [], params).origin == inputs.DEFAULT
    assert inputs.energy_ratio(None, [None], params).origin == inputs.DEFAULT


def test_energy_ratio_bad_values_are_no_value(params: Vs30Parameters) -> None:
    for bad in (NAN, 0.0, -5.0, 150.1):
        assert inputs.energy_ratio(bad, [65.0], params) == inputs.Chosen(
            65.0, inputs.FROM_THE_TESTS
        )
        assert inputs.energy_ratio(None, [bad], params).origin == inputs.DEFAULT
    assert inputs.energy_ratio(150.0, [], params).value == 150.0
    # a test with a bad value is left out, like one with none
    assert inputs.energy_ratio(None, [NAN, 70.0, 70.0], params).value == 70.0


def test_borehole_diameter(params: Vs30Parameters) -> None:
    assert inputs.borehole_diameter(100.0, params) == inputs.Chosen(
        100.0, inputs.FROM_THE_FILE
    )
    for bad in (None, NAN, 0.0, -1.0):
        assert inputs.borehole_diameter(bad, params) == inputs.Chosen(
            params.default_borehole_diameter_mm, inputs.DEFAULT
        )


def test_tests_chosen_one_of_each_kind(params: Vs30Parameters) -> None:
    tests = [
        SptTest(9.0, 150.0, None),  # -> 100, n_50_or_more
        SptTest(8.0, None, "refused"),  # -> 50, refused only
        SptTest(7.0, 37.0, "refused"),  # -> 50, refused
        SptTest(6.0, 51.0, None),  # n_50_or_more
        SptTest(5.0, 50.0, None),  # n_50_or_more
        SptTest(4.0, 12.0, None),
        SptTest(3.0, 0.0, None),  # n_zero: used, at N = 0
        SptTest(2.0, None, None),  # unusable
        SptTest(0.0, 12.0, None),  # unusable
        SptTest(1.0, None, ""),  # unusable: an empty string is no refusal
    ]
    got = inputs.tests_chosen(tests, params)
    assert got.depth_m == (3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0)
    assert got.n_value == (0.0, 12.0, 50.0, 51.0, 50.0, 50.0, 100.0)
    assert got.refused == 2
    assert got.n_50_or_more == 3 + 0  # 150, 51, 50 ; the refused 37 is below 50
    assert got.n_zero == 1
    assert got.unusable == 3


def test_tests_chosen_a_refused_test_with_its_own_n_of_50_or_more(
    params: Vs30Parameters,
) -> None:
    got = inputs.tests_chosen([SptTest(3.0, 80.0, "refusal")], params)
    assert got.n_value == (50.0,)
    assert got.refused == 1
    assert got.n_50_or_more == 1


def test_tests_chosen_order_of_the_rules(params: Vs30Parameters) -> None:
    tests = [
        SptTest(NAN, 5.0, "refused"),  # depth first: unusable
        SptTest(math.inf, 5.0, None),
        SptTest(-1.0, 5.0, None),
        SptTest(2.0, 0.0, "refused"),  # refusal beats N of 0
        SptTest(3.0, -4.0, None),  # unusable
        SptTest(4.0, NAN, None),  # unusable
    ]
    got = inputs.tests_chosen(tests, params)
    assert got.depth_m == (2.0,)
    assert got.n_value == (50.0,)
    assert got.unusable == 5
    assert got.n_zero == 0
    assert got.refused == 1


def test_tests_chosen_sorted_stably_by_depth(params: Vs30Parameters) -> None:
    tests = [
        SptTest(5.0, 7.0, None),
        SptTest(2.0, 9.0, None),
        SptTest(5.0, 3.0, None),
        SptTest(2.0, 1.0, None),
    ]
    got = inputs.tests_chosen(tests, params)
    assert got.depth_m == (2.0, 2.0, 5.0, 5.0)
    assert got.n_value == (9.0, 1.0, 7.0, 3.0)


def test_tests_chosen_empty(params: Vs30Parameters) -> None:
    got = inputs.tests_chosen([], params)
    assert got == inputs.TestsChosen((), (), 0, 0, 0, 0)
