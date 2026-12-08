import copy
import dataclasses
import itertools
import math
import warnings
from collections.abc import Generator
from contextlib import contextmanager
from types import MappingProxyType
from typing import Any

import numpy as np
import pytest

from geotech_extract import parameters
from geotech_extract.config import load_defaults
from geotech_extract.parameters import Vs30Parameters
from geotech_extract.vs30 import cone, estimate, inputs, spt, spt_correlations
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.estimate import (
    BOREHOLE,
    CPT,
    ESTIMATED,
    FAILED,
    NO_PORE_PRESSURE,
    NOT_ELIGIBLE,
    Estimate,
    InputRow,
    estimates_of_a_borehole,
    estimates_of_a_sounding,
)
from geotech_extract.vs30.inputs import SptTest
from geotech_extract.vs30.profile import (
    BOORE_2004,
    BOORE_2011,
    DIRECT,
    VS30_METHODS,
    vs30_of,
)
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS
from tests.vs30.making import borehole_of, soil_log, sounding_of, uniform_sounding

# The package's defaults (resources/defaults.toml): Foster et al. (2019)'s 0.2
# (the audit, section 20), two usable readings, and the bounds of a measured
# S-wave velocity.
PROFILE_LN_STDDEV = 0.2
MIN_READINGS = 2
VS_BOUNDS_M_PER_S = (10.0, 5000.0)

FEWER_THAN_2 = "fewer than 2 usable readings"
DOES_NOT_REACH_30_M = "the profile does not reach 30 m"
REACHES_30_M = "the profile reaches 30 m"
SHALLOWER_THAN_10_M = "the profile is shallower than 10 m"
SHALLOWER_THAN_5_M = "the profile is shallower than 5 m"

# A sounding of a stiff silty sand: Vs by every correlation is finite and
# within the bounds at every reading (checked where a test relies on it).
QC_MPA, FS_MPA, U2_MPA = 3.0, 0.03, 0.2
WATER_M = 1.0

# Brandenberg et al. (2010), Table 4.1 (the audit, section 12): b0, b1, b2 of
# ln Vs = b0 + b1 ln N60 + b2 ln s'v.
BRANDENBERG_SAND = (4.045, 0.096, 0.236)
BRANDENBERG_CLAY = (3.996, 0.230, 0.164)
# Kwak et al. (2015), Table 3, p. 1922 (the audit, section 13): b0, b1, b2 for
# 1 <= N < 50; b0, b2 for N >= 50, a refusal (b1 = 0).
KWAK_SAND = (3.913, 0.167, 0.216)
KWAK_CLAY = (4.119, 0.209, 0.165)
KWAK_SAND_REFUSAL = (4.510, 0.274)
KWAK_CLAY_REFUSAL = (4.549, 0.257)

# The stress of an SPT test is taken one foot below its depth
# (spt_stress_depth_offset_m; the audit, section 15).
OFFSET_M = 0.3048

# Six tests in sand over clay: a refusal in the sand; in the clay an N of 45,
# whose N60 is above 50, and an N of 55.
SAND_OVER_CLAY_TESTS = (
    SptTest(1.5, 8.0, None),
    SptTest(3.0, 12.0, None),
    SptTest(4.5, None, "refused after 30 blows"),
    SptTest(6.0, 6.0, ""),
    SptTest(7.5, 45.0, None),
    SptTest(10.5, 55.0, None),
)

# Four tests of a borehole with no log, and their rod factors by depth (Youd
# and Idriss 2001, Table 2; the audit, section 14).
NO_LOG_TESTS = (
    SptTest(1.5, 10.0, None),
    SptTest(3.0, 15.0, None),
    SptTest(6.0, 20.0, None),
    SptTest(10.5, 25.0, None),
)
NO_LOG_ROD_FACTORS = (0.75, 0.8, 0.95, 1.0)


@pytest.fixture
def params() -> Vs30Parameters:
    return parameters.vs30_parameters(copy.deepcopy(load_defaults()["parameters"]))


@contextmanager
def no_warning() -> Generator[None]:
    """Turn every warning, and every floating-point error of numpy, into an error."""
    with warnings.catch_warnings(), np.errstate(all="raise"):
        warnings.simplefilter("error")
        yield


def state_of(
    readings: dict[str, np.ndarray],
    *,
    water_depth_m: float = WATER_M,
    net_area_ratio: float = 0.8,
) -> cone.ConeState:
    return cone.cone_state(
        **readings, net_area_ratio=net_area_ratio, water_depth_m=water_depth_m
    )


def gap_within(in_order: np.ndarray, to_depth_m: float) -> float | None:
    """The largest gap of a profile within an average to a depth.

    Each two successive readings whose upper one lies above the depth count
    from the upper one down to the lower one, or to the depth where the lower
    one lies below it: the stretch over which the average holds the upper
    one's Vs down to their midpoint and the lower one's below it, both cut at
    the depth. None if no gap lies within the average.
    """
    gaps = [
        min(lower, to_depth_m) - upper
        for upper, lower in zip(in_order[:-1].tolist(), in_order[1:].tolist())
        if upper < to_depth_m
    ]
    return max(gaps) if gaps else None


def averaged_to_m(vs30_method: str, deepest_m: float) -> float:
    """The depth a Vs30 method averages to: 30 m directly; a Boore method to d.

    d is the whole metres of the deepest reading (Boore 2004, Table 2; Boore
    et al. 2011, Table 2).
    """
    return 30.0 if vs30_method == DIRECT else float(math.floor(deepest_m))


def expected_of(
    vs_method: str, depth_m: np.ndarray, vs_m_per_s: np.ndarray
) -> tuple[Estimate, ...]:
    """The three rows of a correlation whose profile is given, by vs30_of.

    Every Vs given is NaN or within the bounds. The largest gap of each row
    is that within the depth its method averages to.
    """
    depth_m = np.asarray(depth_m, dtype=float)
    vs_m_per_s = np.asarray(vs_m_per_s, dtype=float)
    has_vs = np.isfinite(vs_m_per_s)
    used = int(np.count_nonzero(has_vs))
    in_the_profile = np.sort(depth_m[has_vs])
    deepest = float(in_the_profile[-1]) if used else None
    shallowest = float(in_the_profile[0]) if used else None
    # A Vs30 with a reason has no value: its row is not eligible.
    return tuple(
        Estimate(
            vs_method,
            vs30.method,
            ESTIMATED if vs30.reason is None else NOT_ELIGIBLE,
            vs30.reason,
            vs30.vs30_m_per_s,
            vs30.ln_stddev,
            deepest,
            shallowest,
            None
            if deepest is None
            else gap_within(in_the_profile, averaged_to_m(vs30.method, deepest)),
            used,
        )
        for vs30 in vs30_of(
            depth_m,
            vs_m_per_s,
            profile_ln_stddev=PROFILE_LN_STDDEV,
            min_readings=MIN_READINGS,
        )
    )


def rows_of(estimates: tuple[Estimate, ...], vs_method: str) -> tuple[Estimate, ...]:
    return tuple(row for row in estimates if row.vs_method == vs_method)


def by_method(rows: tuple[Estimate, ...]) -> dict[str, Estimate]:
    return {row.vs30_method: row for row in rows}


def assert_close(actual: tuple[Estimate, ...], expected: tuple[Estimate, ...]) -> None:
    """The rows are equal, but for their values of Vs30 and its standard
    deviation, which agree to a relative 1e-9 (a profile computed by hand)."""
    assert len(actual) == len(expected)
    for got, want in zip(actual, expected, strict=True):
        for field in dataclasses.fields(Estimate):
            got_value = getattr(got, field.name)
            want_value = getattr(want, field.name)
            if field.name in ("vs30_m_per_s", "ln_stddev") and want_value is not None:
                assert got_value == pytest.approx(want_value, rel=1e-9), field.name
            else:
                assert got_value == want_value, field.name


def within_bounds(vs_m_per_s: np.ndarray) -> bool:
    lower, upper = VS_BOUNDS_M_PER_S
    return bool(
        np.all(np.isfinite(vs_m_per_s) & (vs_m_per_s >= lower) & (vs_m_per_s <= upper))
    )


# --- soundings ---------------------------------------------------------------


def test_a_sounding_gives_21_rows_one_for_every_correlation_and_method(
    params: Vs30Parameters,
) -> None:
    sounding = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0), measured_water_depth_m=WATER_M
    )

    _, estimates = estimates_of_a_sounding(sounding, params)

    assert len(estimates) == 21
    assert [(row.vs_method, row.vs30_method) for row in estimates] == list(
        itertools.product(CONE_CORRELATIONS, VS30_METHODS)
    )


def test_a_sounding_to_12_m_is_estimated_by_both_boore_methods_for_every_correlation(
    params: Vs30Parameters,
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding, params)

    for name, correlation in CONE_CORRELATIONS.items():
        vs_m_per_s = correlation(state)
        assert within_bounds(vs_m_per_s), name
        rows = rows_of(estimates, name)
        assert rows == expected_of(name, state.depth_m, vs_m_per_s)
        methods = by_method(rows)
        assert methods[DIRECT].outcome == NOT_ELIGIBLE
        assert methods[DIRECT].reason == DOES_NOT_REACH_30_M
        assert methods[BOORE_2004].outcome == ESTIMATED
        assert methods[BOORE_2011].outcome == ESTIMATED
        assert all(row.readings_used == 24 for row in rows)
        assert all(row.profile_depth_m == 12.0 for row in rows)


def test_a_sounding_with_no_pore_pressure_has_no_estimate_by_robertson_2009_alone(
    params: Vs30Parameters,
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, math.nan, 12.0)
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row.readings_used == 24
    assert row.readings_without_pore_pressure == row.readings_used
    assert rows_of(estimates, "robertson_2009") == tuple(
        Estimate(
            "robertson_2009",
            method,
            NOT_ELIGIBLE,
            NO_PORE_PRESSURE,
            None,
            None,
            None,
            None,
            None,
            0,
        )
        for method in VS30_METHODS
    )
    for name, correlation in CONE_CORRELATIONS.items():
        if name == "robertson_2009":
            continue
        rows = rows_of(estimates, name)
        assert rows == expected_of(name, state.depth_m, correlation(state))
        assert by_method(rows)[BOORE_2004].outcome == ESTIMATED
        assert by_method(rows)[BOORE_2011].outcome == ESTIMATED


def test_robertson_2009_takes_the_readings_with_a_pore_pressure_where_some_have_one(
    params: Vs30Parameters,
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    readings["u2_mpa"][:12] = math.nan
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    # Robertson's profile starts at 6.5 m: beyond the default limit on the
    # start, which is not the subject here.
    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, no_limits(params))

    assert row.readings_without_pore_pressure == 12
    rows = rows_of(estimates, "robertson_2009")
    assert rows == expected_of(
        "robertson_2009", state.depth_m, CONE_CORRELATIONS["robertson_2009"](state)
    )
    assert all(row.readings_used == 12 for row in rows)
    assert by_method(rows)[BOORE_2011].outcome == ESTIMATED


def test_a_pore_pressure_on_a_reading_left_out_does_not_count(
    params: Vs30Parameters,
) -> None:
    # The one reading with a u2 has no qc, so no reading kept has a u2.
    readings = uniform_sounding(QC_MPA, FS_MPA, math.nan, 12.0)
    readings["u2_mpa"][5] = U2_MPA
    readings["qc_mpa"][5] = math.nan
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row.readings_used == 23
    assert row.readings_left_out == 1
    assert row.readings_without_pore_pressure == 23
    assert {row.reason for row in rows_of(estimates, "robertson_2009")} == {
        NO_PORE_PRESSURE
    }


def test_a_sounding_to_31_m_is_estimated_directly(params: Vs30Parameters) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 31.0)
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding, params)

    for name, correlation in CONE_CORRELATIONS.items():
        vs_m_per_s = correlation(state)
        assert within_bounds(vs_m_per_s), name
        rows = rows_of(estimates, name)
        assert rows == expected_of(name, state.depth_m, vs_m_per_s)
        methods = by_method(rows)
        assert methods[DIRECT].outcome == ESTIMATED
        assert methods[DIRECT].ln_stddev == PROFILE_LN_STDDEV
        assert methods[BOORE_2004].reason == REACHES_30_M
        assert methods[BOORE_2011].reason == REACHES_30_M
        assert methods[DIRECT].profile_depth_m == 31.0


def test_a_sounding_to_4_m_has_no_estimate_and_each_method_says_why(
    params: Vs30Parameters,
) -> None:
    sounding = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 4.0), measured_water_depth_m=WATER_M
    )

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding, params)

    reasons = {
        DIRECT: DOES_NOT_REACH_30_M,
        BOORE_2004: SHALLOWER_THAN_10_M,
        BOORE_2011: SHALLOWER_THAN_5_M,
    }
    assert len(estimates) == 21
    for row in estimates:
        assert row.outcome == NOT_ELIGIBLE
        assert row.reason == reasons[row.vs30_method]
        assert row.vs30_m_per_s is None
        assert row.ln_stddev is None
        assert row.readings_used == 8
        assert row.profile_depth_m == 4.0


def test_a_sounding_of_one_reading_has_too_few_readings(params: Vs30Parameters) -> None:
    sounding = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 0.5), measured_water_depth_m=WATER_M
    )

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row.readings_used == 1
    assert row.deepest_reading_m == 0.5
    assert len(estimates) == 21
    assert {(row.outcome, row.reason) for row in estimates} == {
        (NOT_ELIGIBLE, FEWER_THAN_2)
    }
    assert {row.readings_used for row in estimates} == {1}


@pytest.mark.parametrize(
    "readings",
    [
        {
            "depth_m": np.array([0.0, 0.5, 1.0, -1.0]),
            "qc_mpa": np.array([3.0, math.nan, math.inf, 3.0]),
            "fs_mpa": np.array([0.03, 0.03, 0.03, 0.03]),
            "u2_mpa": np.full(4, 0.2),
        },
        {
            "depth_m": np.empty(0),
            "qc_mpa": np.empty(0),
            "fs_mpa": np.empty(0),
            "u2_mpa": np.empty(0),
        },
    ],
    ids=["none usable", "none at all"],
)
def test_a_sounding_with_no_usable_reading_has_no_state_and_skips_not_encountered(
    params: Vs30Parameters, readings: dict[str, np.ndarray]
) -> None:
    sounding = sounding_of(
        readings,
        cpt_id=3,
        record_id=30,
        water_not_encountered=True,
        modelled_water_depth_m=3.0,
    )

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row == InputRow(
        test_kind=CPT,
        test_id=3,
        record_id=30,
        water_depth_m=3.0,
        water_depth_origin=inputs.MODEL,
        net_area_ratio=0.8,
        net_area_ratio_origin=inputs.DEFAULT,
        hammer_energy_ratio_percent=None,
        hammer_energy_ratio_origin=None,
        borehole_diameter_mm=None,
        borehole_diameter_origin=None,
        readings_used=0,
        readings_left_out=readings["depth_m"].size,
        readings_above_predrill=0,
        readings_with_default_unit_weight=0,
        readings_without_pore_pressure=0,
        deepest_reading_m=None,
        tests_refused=None,
        tests_with_n_50_or_more=None,
        tests_with_n_zero=None,
        tests_with_n_zero_not_used=None,
        tests_unusable=None,
        tests_in_gravel=None,
        tests_in_other_soil=None,
        tests_in_layer_of_several_soils=None,
        tests_in_a_gap_of_the_log=None,
        tests_outside_the_log=None,
        has_soil_log=None,
    )
    assert estimates == tuple(
        Estimate(
            name, method, NOT_ELIGIBLE, FEWER_THAN_2, None, None, None, None, None, 0
        )
        for name, method in itertools.product(CONE_CORRELATIONS, VS30_METHODS)
    )


# The deepest reading given (13 m) has no qc: water not encountered lies just
# below the deepest reading kept, 12 m.
@pytest.mark.parametrize(
    ("water", "water_depth_m", "origin"),
    [
        (
            {
                "measured_water_depth_m": 1.5,
                "assumed_water_depth_m": 2.5,
                "water_not_encountered": True,
                "modelled_water_depth_m": 3.5,
            },
            1.5,
            inputs.MEASURED,
        ),
        (
            {
                "assumed_water_depth_m": 2.5,
                "water_not_encountered": True,
                "modelled_water_depth_m": 3.5,
            },
            2.5,
            inputs.ASSUMED,
        ),
        (
            {"water_not_encountered": True, "modelled_water_depth_m": 3.5},
            12.0 + 0.01,
            inputs.NOT_ENCOUNTERED,
        ),
        ({"modelled_water_depth_m": 3.5}, 3.5, inputs.MODEL),
        ({}, 1.0, inputs.DEFAULT),
    ],
    ids=["measured", "assumed", "not encountered", "model", "default"],
)
def test_the_input_row_of_a_sounding_for_each_water_origin(
    params: Vs30Parameters,
    water: dict[str, Any],
    water_depth_m: float,
    origin: str,
) -> None:
    readings = {
        name: np.append(values, 13.0 if name == "depth_m" else values[0])
        for name, values in uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0).items()
    }
    readings["qc_mpa"][-1] = math.nan
    sounding = sounding_of(readings, cpt_id=7, record_id=70, **water)

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row == InputRow(
        test_kind=CPT,
        test_id=7,
        record_id=70,
        water_depth_m=water_depth_m,
        water_depth_origin=origin,
        net_area_ratio=0.8,
        net_area_ratio_origin=inputs.DEFAULT,
        hammer_energy_ratio_percent=None,
        hammer_energy_ratio_origin=None,
        borehole_diameter_mm=None,
        borehole_diameter_origin=None,
        readings_used=24,
        readings_left_out=1,
        readings_above_predrill=0,
        readings_with_default_unit_weight=0,
        readings_without_pore_pressure=0,
        deepest_reading_m=12.0,
        tests_refused=None,
        tests_with_n_50_or_more=None,
        tests_with_n_zero=None,
        tests_with_n_zero_not_used=None,
        tests_unusable=None,
        tests_in_gravel=None,
        tests_in_other_soil=None,
        tests_in_layer_of_several_soils=None,
        tests_in_a_gap_of_the_log=None,
        tests_outside_the_log=None,
        has_soil_log=None,
    )
    # The estimates were made with that depth of the water.
    state = state_of(readings, water_depth_m=water_depth_m)
    for name in ("robertson_2009", "hegazy_mayne_2006"):
        assert rows_of(estimates, name) == expected_of(
            name, state.depth_m, CONE_CORRELATIONS[name](state)
        )


@pytest.mark.parametrize(
    ("of_the_file", "ratio", "origin"),
    [
        (0.7, 0.7, inputs.FROM_THE_FILE),
        (1.5, 0.8, inputs.DEFAULT),
        (None, 0.8, inputs.DEFAULT),
    ],
)
def test_a_sounding_takes_the_net_area_ratio_chosen(
    params: Vs30Parameters, of_the_file: float | None, ratio: float, origin: str
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    sounding = sounding_of(
        readings, net_area_ratio=of_the_file, measured_water_depth_m=WATER_M
    )

    row, estimates = estimates_of_a_sounding(sounding, params)

    assert (row.net_area_ratio, row.net_area_ratio_origin) == (ratio, origin)
    state = state_of(readings, net_area_ratio=ratio)
    assert rows_of(estimates, "mcgann_2018") == expected_of(
        "mcgann_2018", state.depth_m, CONE_CORRELATIONS["mcgann_2018"](state)
    )


def test_a_sounding_counts_the_readings_left_out_and_given_the_default_unit_weight(
    params: Vs30Parameters,
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    # A depth of 0, a depth given twice: two left out. A reading with no fs
    # and one with an fs of 0: kept, with the default unit weight.
    readings["depth_m"][0] = 0.0
    readings["depth_m"][4] = readings["depth_m"][3]
    readings["fs_mpa"][6] = math.nan
    readings["fs_mpa"][8] = 0.0
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row.readings_used == 22 == state.depth_m.size
    assert row.readings_left_out == 2
    assert row.readings_with_default_unit_weight == 2
    for name, correlation in CONE_CORRELATIONS.items():
        vs_m_per_s = correlation(state)
        has_vs = np.isfinite(vs_m_per_s)
        assert within_bounds(vs_m_per_s[has_vs]), name
        assert rows_of(estimates, name) == expected_of(name, state.depth_m, vs_m_per_s)


def test_a_trace_whose_last_readings_have_no_fs(params: Vs30Parameters) -> None:
    """The sleeve lies behind the tip: a 10 m trace has no fs at its last readings.

    The readings are kept. Andrus et al.'s (2007) equation for the Cooper Marl
    takes no fs: its profile reaches 10 m, and Boore (2004) gives it an
    estimate. Every other correlation needs fs: its profile stops at 9 m.
    """
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 10.0)
    readings["fs_mpa"][-2:] = math.nan
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert (row.readings_used, row.readings_left_out) == (20, 0)
    assert row.deepest_reading_m == 10.0
    assert row.readings_with_default_unit_weight == 2
    for name, correlation in CONE_CORRELATIONS.items():
        rows = rows_of(estimates, name)
        assert rows == expected_of(name, state.depth_m, correlation(state)), name
        methods = by_method(rows)
        if name == "andrus_2007_tertiary_cooper_marl":
            assert {row.profile_depth_m for row in rows} == {10.0}
            assert methods[BOORE_2004].outcome == ESTIMATED
        else:
            assert {row.profile_depth_m for row in rows} == {9.0}, name
            assert methods[BOORE_2004].reason == SHALLOWER_THAN_10_M, name
        assert methods[BOORE_2011].outcome == ESTIMATED, name


def test_a_sounding_does_not_change_its_readings(params: Vs30Parameters) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    readings["u2_mpa"][:3] = math.nan
    copies = {name: values.copy() for name, values in readings.items()}
    for values in readings.values():
        values.setflags(write=False)

    estimates_of_a_sounding(sounding_of(readings), params)

    for name, values in readings.items():
        np.testing.assert_array_equal(values, copies[name])


def test_readings_of_different_lengths_are_refused(params: Vs30Parameters) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    readings["u2_mpa"] = readings["u2_mpa"][:-1]

    with pytest.raises(ValueError, match="one length"):
        estimates_of_a_sounding(sounding_of(readings), params)


# --- the bounds of a velocity -------------------------------------------------


def test_a_velocity_outside_the_bounds_is_left_out(params: Vs30Parameters) -> None:
    # A first reading 0.01 m deep, of a friction ratio of 9 %: the first step
    # of the stepped normalisation (Hegazy and Mayne 2006, eq. 2c) makes the
    # soil clay-like and gives Q of about 9e4, and their eq. 6 a Vs of about
    # 1.7e5 m/s there.
    readings = uniform_sounding(20.0, 1.8, 0.0, 12.0)
    readings = {
        name: np.concatenate(([0.01 if name == "depth_m" else values[0]], values))
        for name, values in readings.items()
    }
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)
    vs_m_per_s = CONE_CORRELATIONS["hegazy_mayne_2006"](state)
    assert vs_m_per_s[0] > 5000.0
    assert within_bounds(vs_m_per_s[1:])

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row.readings_used == 25
    rows = rows_of(estimates, "hegazy_mayne_2006")
    assert all(row.readings_used == 24 for row in rows)
    assert rows == expected_of("hegazy_mayne_2006", state.depth_m[1:], vs_m_per_s[1:])
    assert by_method(rows)[BOORE_2011].outcome == ESTIMATED
    # Every other correlation keeps every reading there.
    for name, correlation in CONE_CORRELATIONS.items():
        if name != "hegazy_mayne_2006":
            assert within_bounds(correlation(state)), name
            assert {row.readings_used for row in rows_of(estimates, name)} == {25}


def test_a_velocity_on_a_bound_is_kept_and_one_beyond_it_is_not(
    params: Vs30Parameters, monkeypatch: pytest.MonkeyPatch
) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    vs_m_per_s = np.full(24, 200.0)
    vs_m_per_s[:6] = [9.999, 10.0, 5000.0, 5000.001, math.inf, math.nan]
    vs_m_per_s[-1] = 6000.0
    given = vs_m_per_s.copy()
    vs_m_per_s.setflags(write=False)
    patched = dict(CONE_CORRELATIONS)
    patched["mcgann_2015"] = lambda state: vs_m_per_s
    monkeypatch.setattr(estimate, "CONE_CORRELATIONS", MappingProxyType(patched))

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding_of(readings), params)

    kept = vs_m_per_s.copy()
    kept[[0, 3, 4, 23]] = math.nan
    rows = rows_of(estimates, "mcgann_2015")
    assert rows == expected_of("mcgann_2015", readings["depth_m"], kept)
    assert all(row.readings_used == 19 for row in rows)
    # The deepest and the shallowest reading with a Vs within the bounds, and
    # the largest step between two of them: from 1.5 m (the third reading)
    # to 3.5 m (the seventh), the fourth to the sixth being left out.
    assert all(row.profile_depth_m == 11.5 for row in rows)
    assert all(row.profile_top_m == 1.0 for row in rows)
    assert all(row.largest_gap_m == 2.0 for row in rows)
    np.testing.assert_array_equal(vs_m_per_s, given)


def test_an_estimate_says_where_its_profile_starts_and_its_largest_gap(
    params: Vs30Parameters,
) -> None:
    """The first reading's Vs is held from the surface, a gap's sides to its midpoint.

    A sounding predrilled to 2 m, with no reading from 5 to 8 m: every
    correlation's profile starts at 2 m and has a gap of 3 m.
    """
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0, from_depth_m=2.0)
    outside_the_gap = (readings["depth_m"] <= 5.0) | (readings["depth_m"] >= 8.0)
    readings = {name: values[outside_the_gap] for name, values in readings.items()}
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding, params)

    assert {(row.profile_top_m, row.largest_gap_m) for row in estimates} == {(2.0, 3.0)}
    assert {row.profile_depth_m for row in estimates} == {12.0}


def test_a_profile_of_one_reading_has_no_gap_and_one_of_none_no_top(
    params: Vs30Parameters,
) -> None:
    one = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 0.5), measured_water_depth_m=WATER_M
    )
    none = sounding_of(
        {name: np.empty(0) for name in ("depth_m", "qc_mpa", "fs_mpa", "u2_mpa")}
    )

    _, of_one = estimates_of_a_sounding(one, params)
    _, of_none = estimates_of_a_sounding(none, params)

    assert {(row.profile_top_m, row.largest_gap_m) for row in of_one} == {(0.5, None)}
    assert {(row.profile_top_m, row.largest_gap_m) for row in of_none} == {(None, None)}


# --- the limits on a profile's start and its gaps -------------------------------

# The reasons of the package's defaults, 3 m and 5 m: the limit's value as set.
STARTS_BELOW_3_M = "the profile starts below 3 m"
GAP_OF_MORE_THAN_5_M = "the profile has a gap of more than 5 m"


def no_limits(params: Vs30Parameters) -> Vs30Parameters:
    return dataclasses.replace(
        params, max_profile_start_m=math.inf, max_profile_gap_m=math.inf
    )


def withheld(row: Estimate, reason: str) -> Estimate:
    """The row of an estimate withheld by a limit: its profile's figures kept."""
    return dataclasses.replace(
        row, outcome=NOT_ELIGIBLE, reason=reason, vs30_m_per_s=None, ln_stddev=None
    )


def sounding_between(
    from_depth_m: float, to_depth_m: float, *, gap_m: tuple[float, float] | None = None
) -> estimate.Sounding:
    """A stiff silty sand read every 0.5 m, none strictly inside the gap given."""
    readings = uniform_sounding(
        QC_MPA, FS_MPA, U2_MPA, to_depth_m, from_depth_m=from_depth_m
    )
    if gap_m is not None:
        top_m, bottom_m = gap_m
        kept = (readings["depth_m"] <= top_m) | (readings["depth_m"] >= bottom_m)
        readings = {name: values[kept] for name, values in readings.items()}
    return sounding_of(readings, measured_water_depth_m=WATER_M)


@pytest.mark.parametrize(
    ("sounding", "top_m", "gap_m"),
    [
        (sounding_between(3.5, 12.0), 3.5, 0.5),
        (sounding_between(10.0, 31.0), 10.0, 0.5),
    ],
    ids=["from 3.5 m to 12 m", "from 10 m to 31 m"],
)
def test_an_estimate_of_a_profile_that_starts_below_the_limit_is_withheld(
    params: Vs30Parameters, sounding: estimate.Sounding, top_m: float, gap_m: float
) -> None:
    """The first reading's Vs would be held from the surface down to it.

    Every row that would have an estimate is not eligible; a row that has
    another reason keeps it, and every row keeps its profile's figures.
    """
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert {row.outcome for row in unlimited} == {ESTIMATED, NOT_ELIGIBLE}
    assert {row.profile_top_m for row in limited} == {top_m}
    assert {row.largest_gap_m for row in limited} == {gap_m}
    for got, without in zip(limited, unlimited, strict=True):
        if without.outcome == ESTIMATED:
            assert got == withheld(without, STARTS_BELOW_3_M)
        else:
            assert got == without


def test_an_estimate_of_a_profile_with_a_gap_above_the_limit_is_withheld(
    params: Vs30Parameters,
) -> None:
    """Each reading's Vs would be held halfway across the gap: 5.5 m here."""
    sounding = sounding_between(0.5, 12.0, gap_m=(4.0, 9.5))
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert {(row.profile_top_m, row.largest_gap_m) for row in limited} == {(0.5, 5.5)}
    assert ESTIMATED in {row.outcome for row in unlimited}
    for got, without in zip(limited, unlimited, strict=True):
        if without.outcome == ESTIMATED:
            assert got == withheld(without, GAP_OF_MORE_THAN_5_M)
        else:
            assert got == without


def test_the_start_is_checked_before_the_gaps(params: Vs30Parameters) -> None:
    sounding = sounding_between(4.0, 12.0, gap_m=(5.0, 11.0))
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    _, limited = estimates_of_a_sounding(sounding, params)

    assert {(row.profile_top_m, row.largest_gap_m) for row in limited} == {(4.0, 6.0)}
    reasons = {
        row.reason
        for row, without in zip(limited, unlimited, strict=True)
        if without.outcome == ESTIMATED
    }
    assert reasons == {STARTS_BELOW_3_M}


def test_a_profile_exactly_at_the_limits_is_estimated(params: Vs30Parameters) -> None:
    """A first test at 3.0 m is common; a gap of 5.0 m is at its limit too."""
    sounding = sounding_between(3.0, 12.0, gap_m=(4.0, 9.0))
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert {(row.profile_top_m, row.largest_gap_m) for row in limited} == {(3.0, 5.0)}
    assert limited == unlimited
    assert ESTIMATED in {row.outcome for row in limited}


def test_the_reasons_carry_each_limit_as_set(params: Vs30Parameters) -> None:
    other = dataclasses.replace(params, max_profile_start_m=2.5, max_profile_gap_m=12.0)
    starting_deep = sounding_between(2.75, 12.0)
    other_gap = dataclasses.replace(
        params, max_profile_start_m=10.0, max_profile_gap_m=1.25
    )

    _, by_start = estimates_of_a_sounding(starting_deep, other)
    _, by_gap = estimates_of_a_sounding(starting_deep, other_gap)

    assert "the profile starts below 2.5 m" in {row.reason for row in by_start}
    assert "the profile has a gap of more than 1.25 m" not in {
        row.reason for row in by_gap
    }
    gapped = sounding_between(0.5, 12.0, gap_m=(4.0, 6.0))
    _, by_gap = estimates_of_a_sounding(gapped, other_gap)
    assert "the profile has a gap of more than 1.25 m" in {row.reason for row in by_gap}
    assert (
        estimate.reason_of_a_deep_start(3.0),
        estimate.reason_of_a_wide_gap(5.0),
        estimate.reason_of_a_deep_start(2.5),
        estimate.reason_of_a_wide_gap(12.0),
    ) == (
        STARTS_BELOW_3_M,
        GAP_OF_MORE_THAN_5_M,
        "the profile starts below 2.5 m",
        "the profile has a gap of more than 12 m",
    )


def test_a_borehole_whose_tests_start_deep_or_leave_a_gap_is_withheld_too(
    params: Vs30Parameters,
) -> None:
    deep = borehole_of(
        *(SptTest(depth, 10.0, None) for depth in (4.5, 6.0, 10.5, 12.0))
    )
    gapped = borehole_of(
        *(SptTest(depth, 10.0, None) for depth in (1.5, 3.0, 9.0, 12.0))
    )

    for borehole, reason in ((deep, STARTS_BELOW_3_M), (gapped, GAP_OF_MORE_THAN_5_M)):
        _, unlimited = estimates_of_a_borehole(borehole, no_limits(params))
        with no_warning():
            _, limited = estimates_of_a_borehole(borehole, params)
        assert {row.outcome for row in unlimited} == {ESTIMATED, NOT_ELIGIBLE}
        for got, without in zip(limited, unlimited, strict=True):
            if without.outcome == ESTIMATED:
                assert got == withheld(without, reason)
            else:
                assert got == without


def test_a_failed_profile_stays_failed_whatever_the_limits(
    params: Vs30Parameters,
) -> None:
    """The deepest test's stress is below 0 (as in the test of a light clay)."""
    weights = dict(params.soil_unit_weights_kn_per_m3)
    weights[spt.CLAY] = (16.0, 5.0)
    light = dataclasses.replace(params, soil_unit_weights_kn_per_m3=weights)
    borehole = borehole_of(*(SptTest(depth, 10.0, None) for depth in (4.5, 6.0, 10.5)))

    _, estimates = estimates_of_a_borehole(borehole, light)

    assert {row.outcome for row in estimates} == {FAILED}


def by_vs30_method(estimates: tuple[Estimate, ...], name: str) -> dict[str, Estimate]:
    return by_method(rows_of(estimates, name))


@pytest.mark.parametrize(
    ("gap_m", "direct_gap_m"),
    [((31.0, 37.0), 0.5), ((27.0, 34.0), 3.0), ((25.0, 31.0), 5.0)],
    ids=["from 31 m to 37 m", "from 27 m to 34 m", "from 25 m to 31 m"],
)
def test_a_gap_below_30_m_does_not_withhold_the_direct_estimate(
    params: Vs30Parameters, gap_m: tuple[float, float], direct_gap_m: float
) -> None:
    """The average to 30 m holds no reading below 30 m.

    A gap that begins below 30 m is not within it; one that straddles 30 m
    counts from its upper reading down to 30 m. The Boore rows of the same
    profile (it reaches 30 m: not eligible) count every gap down to 40 m.
    """
    sounding = sounding_between(0.5, 40.0, gap_m=gap_m)
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert limited == unlimited
    for name in CONE_CORRELATIONS:
        methods = by_vs30_method(limited, name)
        assert methods[DIRECT].outcome == ESTIMATED, name
        assert methods[DIRECT].largest_gap_m == direct_gap_m, name
        for boore in (BOORE_2004, BOORE_2011):
            assert methods[boore].reason == REACHES_30_M, name
            assert methods[boore].largest_gap_m == gap_m[1] - gap_m[0], name


@pytest.mark.parametrize(
    ("gap_m", "direct_gap_m"),
    [((20.0, 26.0), 6.0), ((24.0, 31.0), 6.0)],
    ids=["from 20 m to 26 m", "from 24 m to 31 m"],
)
def test_a_gap_above_30_m_withholds_the_direct_estimate_as_before(
    params: Vs30Parameters, gap_m: tuple[float, float], direct_gap_m: float
) -> None:
    sounding = sounding_between(0.5, 40.0, gap_m=gap_m)
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    for name in CONE_CORRELATIONS:
        methods = by_vs30_method(limited, name)
        without = by_vs30_method(unlimited, name)
        assert methods[DIRECT].largest_gap_m == direct_gap_m, name
        assert methods[DIRECT] == withheld(without[DIRECT], GAP_OF_MORE_THAN_5_M)
        for boore in (BOORE_2004, BOORE_2011):
            assert methods[boore] == without[boore], name


def test_the_boore_rows_count_the_gaps_within_the_whole_metres_they_average_to(
    params: Vs30Parameters,
) -> None:
    """A profile to 26.9 m with no reading from 21 m: Boore averages it to 26 m.

    The gap is 5.0 m within the average, at the limit: estimated. The direct
    row (the profile does not reach 30 m) counts the whole 5.9 m.
    """
    readings = {
        name: np.append(values, 26.9 if name == "depth_m" else values[-1])
        for name, values in uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 21.0).items()
    }
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert limited == unlimited
    for name in CONE_CORRELATIONS:
        methods = by_vs30_method(limited, name)
        for boore in (BOORE_2004, BOORE_2011):
            assert methods[boore].outcome == ESTIMATED, name
            assert methods[boore].largest_gap_m == 5.0, name
        assert methods[DIRECT].reason == DOES_NOT_REACH_30_M, name
        assert methods[DIRECT].largest_gap_m == 26.9 - 21.0, name


def test_a_gap_within_the_whole_metres_withholds_the_boore_rows(
    params: Vs30Parameters,
) -> None:
    """No reading from 12 m to 18 m of a profile to 20.5 m, averaged to 20 m."""
    sounding = sounding_between(0.5, 20.5, gap_m=(12.0, 18.0))
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    _, limited = estimates_of_a_sounding(sounding, params)

    for name in CONE_CORRELATIONS:
        methods = by_vs30_method(limited, name)
        without = by_vs30_method(unlimited, name)
        for boore in (BOORE_2004, BOORE_2011):
            assert methods[boore] == withheld(without[boore], GAP_OF_MORE_THAN_5_M)
            assert methods[boore].largest_gap_m == 6.0
        assert methods[DIRECT] == without[DIRECT]


def test_a_borehole_whose_gap_begins_at_30_m_keeps_its_direct_estimate(
    params: Vs30Parameters,
) -> None:
    """Tests every 1.5 m to 30 m, then at 36 and 37.5 m: no gap within 30 m."""
    depths = [1.5 * step for step in range(1, 21)] + [36.0, 37.5]
    borehole = borehole_of(
        *(SptTest(depth, 20.0, None) for depth in depths), measured_water_depth_m=2.0
    )

    with no_warning():
        _, estimates = estimates_of_a_borehole(borehole, params)

    for name in SPT_CORRELATIONS:
        methods = by_vs30_method(estimates, name)
        assert methods[DIRECT].outcome == ESTIMATED, name
        assert methods[DIRECT].largest_gap_m == 1.5, name
        for boore in (BOORE_2004, BOORE_2011):
            assert methods[boore].reason == REACHES_30_M, name
            assert methods[boore].largest_gap_m == 6.0, name


def test_with_no_limits_every_estimate_is_that_of_the_profile_alone(
    params: Vs30Parameters,
) -> None:
    """inf is no limit: the rows are those vs30_of gives, whatever the start or gaps."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 31.0, from_depth_m=12.0)
    sounding = sounding_of(readings, measured_water_depth_m=WATER_M)
    state = state_of(readings)

    with no_warning():
        _, estimates = estimates_of_a_sounding(sounding, no_limits(params))

    for name, correlation in CONE_CORRELATIONS.items():
        assert rows_of(estimates, name) == expected_of(
            name, state.depth_m, correlation(state)
        )
    assert by_method(rows_of(estimates, "mcgann_2015"))[DIRECT].outcome == ESTIMATED


def test_other_bounds_are_taken_from_the_parameters(params: Vs30Parameters) -> None:
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    state = state_of(readings)
    vs_m_per_s = CONE_CORRELATIONS["mcgann_2015"](state)
    lower = 100.0
    narrower = dataclasses.replace(params, vs_bounds_m_per_s=(lower, 5000.0))

    _, estimates = estimates_of_a_sounding(
        sounding_of(readings, measured_water_depth_m=WATER_M), narrower
    )

    below = vs_m_per_s < lower
    assert 0 < np.count_nonzero(below) < 24
    rows = rows_of(estimates, "mcgann_2015")
    assert rows == expected_of(
        "mcgann_2015", state.depth_m, np.where(below, math.nan, vs_m_per_s)
    )
    assert {row.readings_used for row in rows} == {24 - int(np.count_nonzero(below))}


# --- the predrill depth ---------------------------------------------------------


def varied_trace(to_depth_m: float, step_m: float, seed: int) -> dict[str, np.ndarray]:
    """A trace whose qc, fs and u2 vary with depth, drawn with a seed."""
    rng = np.random.default_rng(seed)
    depth = np.round(np.arange(step_m, to_depth_m + step_m / 2, step_m), 6)
    qc = 1.0 + 0.4 * depth + rng.uniform(0.0, 2.0, depth.size)
    return {
        "depth_m": depth,
        "qc_mpa": qc,
        "fs_mpa": qc * rng.uniform(0.005, 0.03, depth.size),
        "u2_mpa": 0.00981 * np.maximum(depth - 1.0, 0.0)
        + rng.uniform(0.0, 0.05, depth.size),
    }


def stored_a_hair_above(
    readings: dict[str, np.ndarray], hair_m: float
) -> dict[str, np.ndarray]:
    """The readings of a trace, each depth stored a hair less than it is: 1.599999 for 1.6."""
    return {**readings, "depth_m": readings["depth_m"] - hair_m}


def without_readings_above(
    readings: dict[str, np.ndarray], depth_m: float
) -> dict[str, np.ndarray]:
    """The readings of a trace but those at a depth less than the one given, in order.

    The depths are compared to the nearest millimetre: each in metres times
    1000, rounded to a whole number.
    """
    stays = ~(np.rint(readings["depth_m"] * 1000) < np.rint(depth_m * 1000))
    return {name: values[stays] for name, values in readings.items()}


def read_only(readings: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """The readings, each array a copy that cannot be written."""
    copies = {name: values.copy() for name, values in readings.items()}
    for values in copies.values():
        values.setflags(write=False)
    return copies


def assert_as_if_never_given(
    readings: dict[str, np.ndarray],
    predrill_depth_m: float,
    params: Vs30Parameters,
    **fields: Any,
) -> InputRow:
    """A sounding with a predrill depth is the same sounding with the readings above it never given.

    Its estimates are equal, and its row of inputs but for the readings
    above the predrill depth and the readings left out, which count them.
    The readings given are not changed. Gives the row of the sounding with
    the predrill depth.
    """
    given = read_only(readings)
    sounding = sounding_of(given, predrill_depth_m=predrill_depth_m, **fields)
    cut = sounding_of(without_readings_above(readings, predrill_depth_m), **fields)

    row, estimates = estimates_of_a_sounding(sounding, params)
    cut_row, cut_estimates = estimates_of_a_sounding(cut, params)
    _, whole_estimates = estimates_of_a_sounding(
        sounding_of(readings, **fields), params
    )

    assert estimates == cut_estimates
    assert cut_row.readings_above_predrill == 0
    assert (
        dataclasses.replace(
            row,
            readings_above_predrill=0,
            readings_left_out=cut_row.readings_left_out,
        )
        == cut_row
    )
    given_above = readings["depth_m"].size - cut.depth_m.size
    assert row.readings_left_out == cut_row.readings_left_out + given_above
    # The predrill depth made a difference: the whole trace starts higher.
    assert estimates != whole_estimates
    for name, values in readings.items():
        np.testing.assert_array_equal(getattr(sounding, name), values)
    return row


@pytest.mark.parametrize(
    ("readings", "predrill_depth_m", "fields", "above"),
    [
        (
            uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0),
            2.0,
            {"measured_water_depth_m": WATER_M},
            3,
        ),
        (
            varied_trace(31.0, 0.02, seed=1),
            1.37,
            {"water_not_encountered": True, "modelled_water_depth_m": 3.0},
            68,
        ),
        (
            varied_trace(20.0, 0.05, seed=2),
            5.25,
            {"measured_water_depth_m": 1.5},
            104,
        ),
        (
            uniform_sounding(QC_MPA, FS_MPA, math.nan, 12.0),
            0.8,
            {},
            1,
        ),
        # Readings at 1.589999, 1.599999 and 1.609999 m: the first is above
        # 1.6 m to the millimetre, the second at it.
        (
            stored_a_hair_above(varied_trace(20.0, 0.01, seed=3), 1e-6),
            1.6,
            {"measured_water_depth_m": 1.0},
            159,
        ),
    ],
    ids=[
        "at a reading",
        "between readings, water not encountered",
        "below the water, beyond the limit on the start",
        "no pore pressure",
        "each depth stored a hair above its millimetre",
    ],
)
def test_a_predrilled_sounding_is_estimated_as_if_its_readings_above_were_never_given(
    params: Vs30Parameters,
    readings: dict[str, np.ndarray],
    predrill_depth_m: float,
    fields: dict[str, Any],
    above: int,
) -> None:
    """The decision of 9 December 2026: readings above the predrill depth are left out."""
    row = assert_as_if_never_given(readings, predrill_depth_m, params, **fields)

    assert row.readings_above_predrill == above
    assert row.readings_used == readings["depth_m"].size - above


def test_a_reading_a_hair_above_the_predrill_depth_is_kept_and_one_a_centimetre_above_is_not(
    params: Vs30Parameters,
) -> None:
    """At the predrill depth to the millimetre, the reading keeps the depth it is given."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    hair = float(np.nextafter(1.5, 0.0))
    readings = {
        name: np.insert(values, 2, [1.49, hair] if name == "depth_m" else values[:2])
        for name, values in readings.items()
    }
    sounding = sounding_of(
        readings, measured_water_depth_m=WATER_M, predrill_depth_m=1.5
    )

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    # 0.5 m, 1.0 m and 1.49 m are left out; the hair above 1.5 m and 1.5 m
    # to 12 m are kept.
    assert (row.readings_above_predrill, row.readings_used) == (3, 23)
    assert row.readings_left_out == 3
    assert {row.profile_top_m for row in estimates} == {hair}
    assert ESTIMATED in {row.outcome for row in estimates}


def test_a_first_reading_stored_a_hair_above_a_predrill_depth_of_3_m_starts_within_the_limit(
    params: Vs30Parameters,
) -> None:
    """The reading at 3.0 m, stored at 2.999998 m, begins the profile: a value at a limit is within it."""
    readings = stored_a_hair_above(uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0), 2e-6)
    sounding = sounding_of(
        readings, measured_water_depth_m=WATER_M, predrill_depth_m=3.0
    )
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    # 0.499998 m to 2.499998 m are left out.
    assert row.readings_above_predrill == 5
    assert {row.profile_top_m for row in estimates} == {readings["depth_m"][5]}
    assert readings["depth_m"][5] < 3.0
    assert ESTIMATED in {row.outcome for row in estimates}
    assert estimates == unlimited


@pytest.mark.parametrize(
    "predrill_depth_m",
    [0.0, None, math.nan, math.inf, -0.5],
    ids=["0", "none", "not a number", "infinite", "below 0"],
)
def test_a_predrill_depth_of_0_none_or_not_a_number_changes_nothing(
    params: Vs30Parameters, predrill_depth_m: float | None
) -> None:
    """Holds today: only a finite predrill depth above 0 leaves readings out."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)

    row, estimates = estimates_of_a_sounding(
        sounding_of(
            readings,
            measured_water_depth_m=WATER_M,
            predrill_depth_m=predrill_depth_m,
        ),
        params,
    )

    assert (row, estimates) == estimates_of_a_sounding(
        sounding_of(readings, measured_water_depth_m=WATER_M), params
    )
    assert (row.readings_above_predrill, row.readings_left_out) == (0, 0)


def test_a_predrill_depth_below_the_whole_trace_leaves_no_reading(
    params: Vs30Parameters,
) -> None:
    """Trap 7: the path of a sounding with no reading kept, and its words."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    sounding = sounding_of(
        readings,
        cpt_id=3,
        record_id=30,
        water_not_encountered=True,
        modelled_water_depth_m=3.0,
        predrill_depth_m=15.0,
    )

    with no_warning():
        row, estimates = estimates_of_a_sounding(sounding, params)

    assert row == InputRow(
        test_kind=CPT,
        test_id=3,
        record_id=30,
        water_depth_m=3.0,
        water_depth_origin=inputs.MODEL,
        net_area_ratio=0.8,
        net_area_ratio_origin=inputs.DEFAULT,
        readings_used=0,
        readings_left_out=24,
        readings_above_predrill=24,
        readings_with_default_unit_weight=0,
        readings_without_pore_pressure=0,
        deepest_reading_m=None,
    )
    assert estimates == tuple(
        Estimate(
            name, method, NOT_ELIGIBLE, FEWER_THAN_2, None, None, None, None, None, 0
        )
        for name, method in itertools.product(CONE_CORRELATIONS, VS30_METHODS)
    )


def test_a_predrill_depth_of_4_m_withholds_the_estimates_by_the_limit_on_the_start(
    params: Vs30Parameters,
) -> None:
    """The profile begins at the predrill depth, below 3 m; raised, the limit lets it be."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    sounding = sounding_of(
        readings, measured_water_depth_m=WATER_M, predrill_depth_m=4.0
    )
    _, unlimited = estimates_of_a_sounding(sounding, no_limits(params))
    _, raised = estimates_of_a_sounding(
        sounding, dataclasses.replace(params, max_profile_start_m=4.0)
    )

    with no_warning():
        _, limited = estimates_of_a_sounding(sounding, params)

    assert {row.profile_top_m for row in limited} == {4.0}
    assert ESTIMATED in {row.outcome for row in unlimited}
    assert raised == unlimited
    for got, without in zip(limited, unlimited, strict=True):
        if without.outcome == ESTIMATED:
            assert got == withheld(without, STARTS_BELOW_3_M)
        else:
            assert got == without


def test_the_readings_above_the_predrill_depth_are_found_by_depth_not_by_place(
    params: Vs30Parameters,
) -> None:
    """Trap 2: readings out of order, two at one depth on each side of the predrill depth."""
    readings = uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0)
    # A second reading at 1.0 m, above the predrill depth, and one at 6.0 m,
    # below it, each with another qc; then the whole trace reversed, so that
    # each second reading is given first.
    readings = {
        name: np.append(values, [1.0, 6.0] if name == "depth_m" else values[:2])[::-1]
        for name, values in readings.items()
    }
    readings["qc_mpa"][:2] = [4.0, 5.0]

    row = assert_as_if_never_given(
        readings, 3.25, params, measured_water_depth_m=WATER_M
    )

    # Above 3.25 m: 0.5 m to 3.0 m, six depths, 1.0 m counted once. Left
    # out besides: the other reading at 1.0 m and the other at 6.0 m.
    assert row.readings_above_predrill == 6
    assert row.readings_used == 18
    assert row.readings_left_out == 8


# --- failures -----------------------------------------------------------------


def test_a_failure_in_one_combination_is_its_outcome_alone(
    params: Vs30Parameters, monkeypatch: pytest.MonkeyPatch
) -> None:
    sounding = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0), measured_water_depth_m=WATER_M
    )
    _, unpatched = estimates_of_a_sounding(sounding, params)

    def overflowing(state: cone.ConeState) -> np.ndarray:
        raise FloatingPointError("overflow encountered in power")

    patched = dict(CONE_CORRELATIONS)
    patched["andrus_2007_holocene"] = overflowing
    monkeypatch.setattr(estimate, "CONE_CORRELATIONS", MappingProxyType(patched))

    _, estimates = estimates_of_a_sounding(sounding, params)

    assert rows_of(estimates, "andrus_2007_holocene") == tuple(
        Estimate(
            "andrus_2007_holocene",
            method,
            FAILED,
            "FloatingPointError: overflow encountered in power",
            None,
            None,
            None,
            None,
            None,
            0,
        )
        for method in VS30_METHODS
    )
    assert [row for row in estimates if row.vs_method != "andrus_2007_holocene"] == [
        row for row in unpatched if row.vs_method != "andrus_2007_holocene"
    ]


def test_a_failure_of_vs30_of_is_the_outcome_of_its_correlation(
    params: Vs30Parameters, monkeypatch: pytest.MonkeyPatch
) -> None:
    sounding = sounding_of(
        uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0), measured_water_depth_m=WATER_M
    )
    real_vs30_of = estimate.vs30_of
    calls = []

    def vs30_of_failing_once(*args: Any, **kwargs: Any) -> Any:
        calls.append(None)
        if len(calls) == 2:
            raise OverflowError("math range error")
        return real_vs30_of(*args, **kwargs)

    monkeypatch.setattr(estimate, "vs30_of", vs30_of_failing_once)

    _, estimates = estimates_of_a_sounding(sounding, params)

    # The second correlation's profile was made: its counts stand.
    assert rows_of(estimates, "mcgann_2018") == tuple(
        Estimate(
            "mcgann_2018",
            method,
            FAILED,
            "OverflowError: math range error",
            None,
            None,
            12.0,
            0.5,
            0.5,
            24,
        )
        for method in VS30_METHODS
    )
    assert {row.outcome for row in rows_of(estimates, "mcgann_2015")} == {
        NOT_ELIGIBLE,
        ESTIMATED,
    }


@pytest.mark.parametrize("error", [RuntimeError("a bug"), KeyError("a bug")])
def test_an_error_that_is_not_arithmetic_or_of_a_value_is_not_caught(
    params: Vs30Parameters, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def raising(state: cone.ConeState) -> np.ndarray:
        raise error

    patched = dict(CONE_CORRELATIONS)
    patched["mcgann_2015"] = raising
    monkeypatch.setattr(estimate, "CONE_CORRELATIONS", MappingProxyType(patched))
    sounding = sounding_of(uniform_sounding(QC_MPA, FS_MPA, U2_MPA, 12.0))

    with pytest.raises(type(error), match="a bug"):
        estimates_of_a_sounding(sounding, params)


def test_a_failure_in_one_spt_correlation_is_its_outcome_alone(
    params: Vs30Parameters, monkeypatch: pytest.MonkeyPatch
) -> None:
    borehole = borehole_of(*NO_LOG_TESTS, measured_water_depth_m=2.0)
    _, unpatched = estimates_of_a_borehole(borehole, params)

    def refusing(*args: Any) -> float:
        raise ValueError("The group 'x' is not one of Kwak et al.'s.")

    monkeypatch.setattr(estimate, "kwak_2015", refusing)

    _, estimates = estimates_of_a_borehole(borehole, params)

    assert rows_of(estimates, "kwak_2015") == tuple(
        Estimate(
            "kwak_2015",
            method,
            FAILED,
            "ValueError: The group 'x' is not one of Kwak et al.'s.",
            None,
            None,
            None,
            None,
            None,
            0,
        )
        for method in VS30_METHODS
    )
    assert rows_of(estimates, "brandenberg_2010") == rows_of(
        unpatched, "brandenberg_2010"
    )


def test_one_test_that_cannot_be_used_fails_its_correlations_whole(
    params: Vs30Parameters,
) -> None:
    # A saturated clay lighter than water: below about 8.7 m the effective
    # stress is below 0, so the deepest test cannot be used by either
    # correlation; the tests above it could, but a correlation's profile is
    # one whole.
    weights = dict(params.soil_unit_weights_kn_per_m3)
    weights[spt.CLAY] = (16.0, 5.0)
    light = dataclasses.replace(params, soil_unit_weights_kn_per_m3=weights)
    borehole = borehole_of(*NO_LOG_TESTS, measured_water_depth_m=2.0)

    with no_warning():
        _, estimates = estimates_of_a_borehole(borehole, light)

    assert len(estimates) == 6
    for row in estimates:
        assert row.outcome == FAILED
        assert row.reason is not None
        assert row.reason.startswith(
            "ValueError: The effective stress must be a finite number above 0, not -"
        )
        assert (row.vs30_m_per_s, row.ln_stddev) == (None, None)
        assert (row.readings_used, row.profile_depth_m) == (0, None)
        assert (row.profile_top_m, row.largest_gap_m) == (None, None)


# --- boreholes ----------------------------------------------------------------


def n60_by_hand(
    n_value: float,
    rod_factor: float,
    *,
    energy_percent: float = 75.0,
    diameter_factor: float = 1.05,
) -> float:
    """N60 = N (ER/60) CB CR: Youd and Idriss (2001), Table 2 (the audit, section 14)."""
    return n_value * energy_percent / 60.0 * diameter_factor * rod_factor


def vs_by_hand(coefficients: tuple[float, ...], n60: float, stress_kpa: float) -> float:
    """ln Vs = b0 + b1 ln N60 + b2 ln s'v (Brandenberg et al. 2010 eq. 4.1; Kwak et al. 2015 eq. 1)."""
    if len(coefficients) == 2:  # Kwak's refusal row: b1 = 0
        b0, b2 = coefficients
        return math.exp(b0 + b2 * math.log(stress_kpa))
    b0, b1, b2 = coefficients
    return math.exp(b0 + b1 * math.log(n60) + b2 * math.log(stress_kpa))


def sand_over_clay_stress_kpa(depth_m: float) -> float:
    """s'v of sand (18/20 kN/m3) to 5 m over clay (16/18), water at 2 m."""
    total = (
        18.0 * min(depth_m, 2.0)
        + 20.0 * max(0.0, min(depth_m, 5.0) - 2.0)
        + 18.0 * max(0.0, depth_m - 5.0)
    )
    return total - 9.81 * max(0.0, depth_m - 2.0)


def clay_stress_kpa(depth_m: float) -> float:
    """s'v of clay (16/18 kN/m3) throughout, water at 2 m."""
    total = 16.0 * min(depth_m, 2.0) + 18.0 * max(0.0, depth_m - 2.0)
    return total - 9.81 * max(0.0, depth_m - 2.0)


def test_a_borehole_of_six_tests_in_sand_over_clay_with_a_refusal(
    params: Vs30Parameters,
) -> None:
    borehole = borehole_of(
        *SAND_OVER_CLAY_TESTS,
        layers=soil_log((0.0, "sand", 5.0), (5.0, "clay", 12.0)),
        borehole_id=4,
        record_id=40,
        measured_water_depth_m=2.0,
    )

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert row == InputRow(
        test_kind=BOREHOLE,
        test_id=4,
        record_id=40,
        water_depth_m=2.0,
        water_depth_origin=inputs.MEASURED,
        net_area_ratio=None,
        net_area_ratio_origin=None,
        hammer_energy_ratio_percent=75.0,
        hammer_energy_ratio_origin=inputs.DEFAULT,
        borehole_diameter_mm=150.0,
        borehole_diameter_origin=inputs.DEFAULT,
        readings_used=6,
        readings_left_out=0,
        readings_with_default_unit_weight=None,
        readings_without_pore_pressure=None,
        deepest_reading_m=10.5,
        tests_refused=1,
        tests_with_n_50_or_more=1,
        tests_with_n_zero=0,
        tests_with_n_zero_not_used=0,
        tests_unusable=0,
        tests_in_gravel=0,
        tests_in_other_soil=0,
        tests_in_layer_of_several_soils=0,
        tests_in_a_gap_of_the_log=0,
        tests_outside_the_log=0,
        has_soil_log=1,
    )
    assert [(row.vs_method, row.vs30_method) for row in estimates] == list(
        itertools.product(SPT_CORRELATIONS, VS30_METHODS)
    )

    depth_m = [1.5, 3.0, 4.5, 6.0, 7.5, 10.5]
    stress_kpa = [sand_over_clay_stress_kpa(depth + OFFSET_M) for depth in depth_m]
    # The refused test counts at N = 50 (refused_test_n_value).
    n60 = [
        n60_by_hand(8.0, 0.75),
        n60_by_hand(12.0, 0.8),
        n60_by_hand(50.0, 0.85),
        n60_by_hand(6.0, 0.95),
        n60_by_hand(45.0, 0.95),
        n60_by_hand(55.0, 1.0),
    ]
    assert n60[4] > 50.0
    brandenberg = [BRANDENBERG_SAND] * 3 + [BRANDENBERG_CLAY] * 3
    # Kwak's row is chosen by N (Kwak et al. 2015, Table 3): the refusal row
    # for the refused test (its N stands at 50) and for the N of 55, the
    # first row for the N of 45 whatever its N60.
    kwak = [
        KWAK_SAND,
        KWAK_SAND,
        KWAK_SAND_REFUSAL,
        KWAK_CLAY,
        KWAK_CLAY,
        KWAK_CLAY_REFUSAL,
    ]
    brandenberg_vs = [
        vs_by_hand(*args) for args in zip(brandenberg, n60, stress_kpa, strict=True)
    ]
    kwak_vs = [vs_by_hand(*args) for args in zip(kwak, n60, stress_kpa, strict=True)]
    # The refused test's Vs by Kwak's refusal row of sand: s'v at 4.8048 m is
    # 18 x 2 + (20 - 9.81) x 2.8048 kPa.
    assert stress_kpa[2] == pytest.approx(36.0 + 10.19 * 2.8048, rel=1e-12)
    assert kwak_vs[2] == pytest.approx(
        math.exp(4.510 + 0.274 * math.log(64.580912)), rel=1e-9
    )

    assert_close(
        rows_of(estimates, "brandenberg_2010"),
        expected_of("brandenberg_2010", np.array(depth_m), np.array(brandenberg_vs)),
    )
    assert_close(
        rows_of(estimates, "kwak_2015"),
        expected_of("kwak_2015", np.array(depth_m), np.array(kwak_vs)),
    )
    methods = by_method(rows_of(estimates, "kwak_2015"))
    assert methods[DIRECT].reason == DOES_NOT_REACH_30_M
    assert methods[BOORE_2004].outcome == ESTIMATED
    assert methods[BOORE_2011].outcome == ESTIMATED
    # Kwak's first row at the refused test would give another estimate.
    first_row = list(kwak_vs)
    first_row[2] = vs_by_hand(KWAK_SAND, n60[2], stress_kpa[2])
    other = expected_of("kwak_2015", np.array(depth_m), np.array(first_row))
    assert by_method(other)[BOORE_2004].vs30_m_per_s != pytest.approx(
        methods[BOORE_2004].vs30_m_per_s, rel=1e-3
    )


def test_a_test_outside_the_log_takes_the_nearest_layers_soil_and_is_counted(
    params: Vs30Parameters,
) -> None:
    # The log begins at 1 m and ends at 8 m; the middle layer names clay and
    # silt (clay stands for it), the last peat (none of the four soils).
    layers = soil_log((1.0, "sand"), (3.0, ("silt", "clay")), (6.0, "peat", 8.0))
    tests = (
        SptTest(0.5, 5.0, None),  # above the first top: sand, outside
        SptTest(2.0, 10.0, None),  # sand
        SptTest(4.0, 12.0, None),  # clay and silt: clay
        SptTest(7.0, 4.0, None),  # peat
        SptTest(8.0, 7.0, None),  # on the log's bottom: peat, inside
        SptTest(9.0, 6.0, None),  # below the log's bottom: peat, outside
    )
    borehole = borehole_of(*tests, layers=layers)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert (row.water_depth_m, row.water_depth_origin) == (2.0, inputs.DEFAULT)
    assert row.tests_in_gravel == 0
    assert row.tests_in_other_soil == 3
    assert row.tests_in_layer_of_several_soils == 1
    assert row.tests_in_a_gap_of_the_log == 0
    assert row.tests_outside_the_log == 2
    assert row.has_soil_log == 1
    assert row.readings_used == 6
    assert row.deepest_reading_m == 9.0

    soils = [spt.SAND, spt.SAND, spt.CLAY, "peat", "peat", "peat"]
    depth_m = np.array([test.depth_m for test in tests])
    weights = params.soil_unit_weights_kn_per_m3
    expected = {}
    for name, correlation in (
        (
            "brandenberg_2010",
            lambda n60, n, s, soil: spt_correlations.brandenberg_2010(
                n60, s, spt.BRANDENBERG_GROUP_OF[soil]
            ),
        ),
        (
            "kwak_2015",
            lambda n60, n, s, soil: spt_correlations.kwak_2015(
                n60, n, s, spt.KWAK_GROUP_OF[soil]
            ),
        ),
    ):
        vs_m_per_s = []
        for test, soil in zip(tests, soils, strict=True):
            assert test.n_value is not None
            n60 = spt.n60(
                test.n_value,
                test.depth_m,
                energy_ratio_percent=75.0,
                borehole_diameter_mm=150.0,
            )
            stress = spt.effective_stress_at_kpa(
                test.depth_m + OFFSET_M, layers, water_depth_m=2.0, unit_weights=weights
            )
            vs_m_per_s.append(correlation(n60, test.n_value, stress, soil))
        expected[name] = expected_of(name, depth_m, np.array(vs_m_per_s))
    assert spt.KWAK_GROUP_OF["peat"] == "organic"
    for name in SPT_CORRELATIONS:
        assert_close(rows_of(estimates, name), expected[name])
        methods = by_method(rows_of(estimates, name))
        assert methods[BOORE_2004].reason == SHALLOWER_THAN_10_M
        assert methods[BOORE_2011].outcome == ESTIMATED


def spt_profiles(
    tests: tuple[SptTest, ...],
    soils: list[str],
    layers: list[spt.Layer],
    params: Vs30Parameters,
    *,
    water_depth_m: float,
) -> dict[str, tuple[Estimate, ...]]:
    """The rows of both SPT correlations, each test given the soil named.

    By the package's own N60, stress and correlations, with the default
    energy ratio (75 %) and diameter (150 mm); every test has an N above 0.
    """
    depth_m = np.array([test.depth_m for test in tests])
    weights = params.soil_unit_weights_kn_per_m3
    expected = {}
    for name in SPT_CORRELATIONS:
        vs_m_per_s = []
        for test, soil in zip(tests, soils, strict=True):
            assert test.n_value is not None
            n60 = spt.n60(
                test.n_value,
                test.depth_m,
                energy_ratio_percent=75.0,
                borehole_diameter_mm=150.0,
            )
            stress = spt.effective_stress_at_kpa(
                test.depth_m + OFFSET_M,
                layers,
                water_depth_m=water_depth_m,
                unit_weights=weights,
            )
            vs_m_per_s.append(
                spt_correlations.brandenberg_2010(
                    n60, stress, spt.BRANDENBERG_GROUP_OF[soil]
                )
                if name == "brandenberg_2010"
                else spt_correlations.kwak_2015(
                    n60, test.n_value, stress, spt.KWAK_GROUP_OF[soil]
                )
            )
        expected[name] = expected_of(name, depth_m, np.array(vs_m_per_s))
    return expected


def test_a_test_in_a_gap_of_the_log_takes_the_layer_above_and_is_counted(
    params: Vs30Parameters,
) -> None:
    # Sand to 2 m, a gap to 4 m, gravel to 7 m, a gap to 9 m, then a layer of
    # clay and gravel (clay stands for it) to 12 m, the log's end.
    layers = soil_log(
        (0.0, "sand", 2.0), (4.0, "gravel", 7.0), (9.0, ("gravel", "clay"), 12.0)
    )
    tests = (
        SptTest(1.0, 6.0, None),  # sand
        SptTest(3.0, 8.0, None),  # in the gap below the sand: sand
        SptTest(5.0, 20.0, None),  # gravel
        SptTest(8.0, 25.0, None),  # in the gap below the gravel: gravel
        SptTest(10.0, 12.0, None),  # clay and gravel: clay
        SptTest(13.0, 15.0, None),  # below the log's end: clay, outside
    )
    borehole = borehole_of(*tests, layers=layers, measured_water_depth_m=2.5)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert row.tests_in_a_gap_of_the_log == 2
    assert row.tests_outside_the_log == 1
    # Brandenberg et al. (2010) take the clay coefficients for the gravel.
    assert row.tests_in_gravel == 2
    assert row.tests_in_other_soil == 0
    assert row.tests_in_layer_of_several_soils == 2
    soils = [spt.SAND, spt.SAND, spt.GRAVEL, spt.GRAVEL, spt.CLAY, spt.CLAY]
    expected = spt_profiles(tests, soils, layers, params, water_depth_m=2.5)
    for name in SPT_CORRELATIONS:
        assert_close(rows_of(estimates, name), expected[name])
        assert by_method(rows_of(estimates, name))[BOORE_2004].outcome == ESTIMATED


def test_a_log_without_bottoms_counts_no_test_below_its_end(
    params: Vs30Parameters,
) -> None:
    """Most logs read from PDF give no bottom: where the log ends is not known."""
    layers = soil_log((0.0, "sand"), (3.0, "clay"))
    tests = (
        SptTest(1.5, 6.0, None),
        SptTest(4.0, 8.0, None),
        SptTest(20.0, 30.0, None),
        SptTest(25.0, 35.0, None),
    )
    borehole = borehole_of(*tests, layers=layers, measured_water_depth_m=2.0)

    # A gap of 16 m: beyond the default limit on the gaps, which is not the
    # subject here.
    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, no_limits(params))

    assert row.tests_outside_the_log == 0
    assert row.tests_in_a_gap_of_the_log == 0
    expected = spt_profiles(
        tests,
        [spt.SAND, spt.CLAY, spt.CLAY, spt.CLAY],
        layers,
        params,
        water_depth_m=2.0,
    )
    for name in SPT_CORRELATIONS:
        assert_close(rows_of(estimates, name), expected[name])


def test_a_borehole_with_no_log_is_clay(params: Vs30Parameters) -> None:
    borehole = borehole_of(*NO_LOG_TESTS, measured_water_depth_m=2.0)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert row.has_soil_log == 0
    assert row.tests_in_gravel == 0
    assert row.tests_in_other_soil == 0
    assert row.tests_in_layer_of_several_soils == 0
    assert row.tests_in_a_gap_of_the_log == 0
    assert row.tests_outside_the_log == 0
    assert row.readings_used == 4
    assert row.deepest_reading_m == 10.5

    depth_m = np.array([test.depth_m for test in NO_LOG_TESTS])
    n60 = [
        n60_by_hand(test.n_value or 0.0, rod)
        for test, rod in zip(NO_LOG_TESTS, NO_LOG_ROD_FACTORS, strict=True)
    ]
    stress_kpa = [clay_stress_kpa(test.depth_m + OFFSET_M) for test in NO_LOG_TESTS]
    for name, coefficients in (
        ("brandenberg_2010", BRANDENBERG_CLAY),
        ("kwak_2015", KWAK_CLAY),
    ):
        vs_m_per_s = [
            vs_by_hand(coefficients, *args)
            for args in zip(n60, stress_kpa, strict=True)
        ]
        assert_close(
            rows_of(estimates, name), expected_of(name, depth_m, np.array(vs_m_per_s))
        )
        assert by_method(rows_of(estimates, name))[BOORE_2004].outcome == ESTIMATED


@pytest.mark.parametrize(
    ("fields", "energy", "diameter", "diameter_factor"),
    [
        (
            {"energy_ratio_of_tests": (80.0, 80.0, None, 80.0), "diameter_mm": 100.0},
            (80.0, inputs.FROM_THE_TESTS),
            (100.0, inputs.FROM_THE_FILE),
            1.0,
        ),
        (
            {
                "energy_ratio_percent": 60.0,
                "energy_ratio_of_tests": (80.0, 90.0, None, 80.0),
                "diameter_mm": 200.0,
            },
            (60.0, inputs.FROM_THE_FILE),
            (200.0, inputs.FROM_THE_FILE),
            1.15,
        ),
    ],
    ids=["of the tests", "of the borehole"],
)
def test_a_borehole_takes_the_energy_ratio_and_the_diameter_chosen(
    params: Vs30Parameters,
    fields: dict[str, Any],
    energy: tuple[float, str],
    diameter: tuple[float, str],
    diameter_factor: float,
) -> None:
    borehole = borehole_of(*NO_LOG_TESTS, measured_water_depth_m=2.0, **fields)

    row, estimates = estimates_of_a_borehole(borehole, params)

    assert (row.hammer_energy_ratio_percent, row.hammer_energy_ratio_origin) == energy
    assert (row.borehole_diameter_mm, row.borehole_diameter_origin) == diameter
    depth_m = np.array([test.depth_m for test in NO_LOG_TESTS])
    vs_m_per_s = [
        vs_by_hand(
            BRANDENBERG_CLAY,
            n60_by_hand(
                test.n_value or 0.0,
                rod,
                energy_percent=energy[0],
                diameter_factor=diameter_factor,
            ),
            clay_stress_kpa(test.depth_m + OFFSET_M),
        )
        for test, rod in zip(NO_LOG_TESTS, NO_LOG_ROD_FACTORS, strict=True)
    ]
    assert_close(
        rows_of(estimates, "brandenberg_2010"),
        expected_of("brandenberg_2010", depth_m, np.array(vs_m_per_s)),
    )


def test_a_borehole_whose_every_test_is_left_out(params: Vs30Parameters) -> None:
    tests = (
        SptTest(3.0, None, None),  # no N and no refusal
        SptTest(4.0, None, ""),  # an empty refusal is none
        SptTest(5.0, math.nan, None),
        SptTest(0.0, 10.0, None),  # no depth above 0
        SptTest(math.nan, 10.0, "refused"),
    )
    borehole = borehole_of(
        *tests,
        layers=soil_log((0.0, "sand")),
        borehole_id=9,
        record_id=90,
        modelled_water_depth_m=4.0,
    )

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert row == InputRow(
        test_kind=BOREHOLE,
        test_id=9,
        record_id=90,
        water_depth_m=4.0,
        water_depth_origin=inputs.MODEL,
        net_area_ratio=None,
        net_area_ratio_origin=None,
        hammer_energy_ratio_percent=75.0,
        hammer_energy_ratio_origin=inputs.DEFAULT,
        borehole_diameter_mm=150.0,
        borehole_diameter_origin=inputs.DEFAULT,
        readings_used=0,
        readings_left_out=5,
        readings_with_default_unit_weight=None,
        readings_without_pore_pressure=None,
        deepest_reading_m=None,
        tests_refused=0,
        tests_with_n_50_or_more=0,
        tests_with_n_zero=0,
        tests_with_n_zero_not_used=0,
        tests_unusable=5,
        tests_in_gravel=0,
        tests_in_other_soil=0,
        tests_in_layer_of_several_soils=0,
        tests_in_a_gap_of_the_log=0,
        tests_outside_the_log=0,
        has_soil_log=1,
    )
    assert estimates == tuple(
        Estimate(
            name, method, NOT_ELIGIBLE, FEWER_THAN_2, None, None, None, None, None, 0
        )
        for name, method in itertools.product(SPT_CORRELATIONS, VS30_METHODS)
    )


# Kwak et al. (2015), Table 4 (p. 1925; the audit, section 13): the push case,
# one row for all soil groups, b0 and b2 of ln Vs = b0 + b2 ln s'v.
KWAK_PUSH = (4.537, 0.033)


def test_a_test_with_an_n_of_0_takes_kwaks_push_model_and_no_brandenberg_vs(
    params: Vs30Parameters,
) -> None:
    """The sampler sank with no blow: Kwak et al. have a model; Brandenberg none.

    Five tests in clay with no log, two of them with an N of 0. Kwak's
    profile has all five, the two from Table 4; Brandenberg's has the other
    three, an N of 0 having no value by its equation (ln N60): not a failure.
    """
    tests = (
        SptTest(1.5, 4.0, None),
        SptTest(3.0, 0.0, None),
        SptTest(4.5, 0.0, None),
        SptTest(6.0, 5.0, None),
        SptTest(10.5, 9.0, None),
    )
    borehole = borehole_of(*tests, measured_water_depth_m=2.0)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert (row.readings_used, row.readings_left_out) == (5, 0)
    assert row.tests_with_n_zero == 2
    # Without a log the tests are clay, where a sampler can sink.
    assert row.tests_with_n_zero_not_used == 0
    assert row.tests_unusable == 0
    assert FAILED not in {estimate.outcome for estimate in estimates}
    depth_m = np.array([test.depth_m for test in tests])
    stress_kpa = [clay_stress_kpa(depth + OFFSET_M) for depth in depth_m]
    rods = (0.75, 0.8, 0.85, 0.95, 1.0)
    n60 = [
        n60_by_hand(test.n_value or 0.0, rod)
        for test, rod in zip(tests, rods, strict=True)
    ]
    kwak = [KWAK_CLAY, KWAK_PUSH, KWAK_PUSH, KWAK_CLAY, KWAK_CLAY]
    kwak_vs = [vs_by_hand(*args) for args in zip(kwak, n60, stress_kpa, strict=True)]
    # The push at 3.3048 m: s'v = 16 x 2 + (18 - 9.81) x 1.3048 kPa.
    assert stress_kpa[1] == pytest.approx(32.0 + 8.19 * 1.3048, rel=1e-12)
    assert kwak_vs[1] == pytest.approx(
        math.exp(4.537 + 0.033 * math.log(42.686312)), rel=1e-9
    )
    brandenberg_vs = [
        math.nan if n == 0 else vs_by_hand(BRANDENBERG_CLAY, n, stress)
        for n, stress in zip(n60, stress_kpa, strict=True)
    ]
    assert_close(
        rows_of(estimates, "kwak_2015"),
        expected_of("kwak_2015", depth_m, np.array(kwak_vs)),
    )
    assert_close(
        rows_of(estimates, "brandenberg_2010"),
        expected_of("brandenberg_2010", depth_m, np.array(brandenberg_vs)),
    )
    assert {row.readings_used for row in rows_of(estimates, "kwak_2015")} == {5}
    assert {row.readings_used for row in rows_of(estimates, "brandenberg_2010")} == {3}
    for name in SPT_CORRELATIONS:
        assert by_method(rows_of(estimates, name))[BOORE_2004].outcome == ESTIMATED


# The materials where a sampler can sink under its own weight, and where it
# cannot (the user's decision of 4 December 2026): written out here, not
# taken from the code.
CAN_SINK = {"sand", "silt", "clay", "ash", "peat", "topsoil"}
CANNOT_SINK = {
    "gravel",
    "cobbles",
    "boulders",
    "sandstone",
    "siltstone",
    "basalt",
    "asphalt",
    "concrete",
}


def vs_of_each_test(
    name: str,
    tests: tuple[SptTest, ...],
    soils: list[str],
    layers: list[spt.Layer],
    params: Vs30Parameters,
    *,
    water_depth_m: float,
) -> np.ndarray:
    """The Vs of an SPT correlation at each test, each given the soil named.

    By the package's own N60, stress and correlations, with the default
    energy ratio (75 %) and diameter (150 mm); a test with an N of 0 has no
    Vs by Brandenberg et al. (2010).
    """
    vs_m_per_s = []
    for test, soil in zip(tests, soils, strict=True):
        assert test.n_value is not None
        n60 = spt.n60(
            test.n_value,
            test.depth_m,
            energy_ratio_percent=75.0,
            borehole_diameter_mm=150.0,
        )
        stress = spt.effective_stress_at_kpa(
            test.depth_m + OFFSET_M,
            layers,
            water_depth_m=water_depth_m,
            unit_weights=params.soil_unit_weights_kn_per_m3,
        )
        if name == "kwak_2015":
            vs_m_per_s.append(
                spt_correlations.kwak_2015(
                    n60, test.n_value, stress, spt.KWAK_GROUP_OF[soil]
                )
            )
        elif test.n_value == 0:
            vs_m_per_s.append(math.nan)
        else:
            vs_m_per_s.append(
                spt_correlations.brandenberg_2010(
                    n60, stress, spt.BRANDENBERG_GROUP_OF[soil]
                )
            )
    return np.array(vs_m_per_s)


def test_a_zero_where_no_sampler_sinks_is_no_count_and_one_in_silt_is_kwaks_push(
    params: Vs30Parameters,
) -> None:
    """Gravel to 5 m, silt to 10 m, sandstone to 20 m; a zero in each.

    The zeros in the gravel and the sandstone are taken as no count: left out
    of both correlations, and of the tests used. Those in the silt take
    Kwak's model for a sampler that sank with no blow (Table 4), and are left
    out of Brandenberg's profile as before.
    """
    layers = soil_log(
        (0.0, "gravel", 5.0), (5.0, "silt", 10.0), (10.0, "sandstone", 20.0)
    )
    tests = (
        SptTest(1.5, 10.0, None),
        SptTest(3.0, 0.0, None),  # gravel: no count
        SptTest(4.5, 12.0, None),
        SptTest(6.0, 0.0, None),  # silt: the push
        SptTest(7.5, 8.0, None),
        SptTest(9.0, 0.0, None),  # silt: the push
        SptTest(10.5, 30.0, None),
        SptTest(12.0, 0.0, None),  # sandstone: no count
        SptTest(13.5, 40.0, None),
    )
    borehole = borehole_of(*tests, layers=layers, measured_water_depth_m=2.0)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert (row.readings_used, row.readings_left_out) == (7, 2)
    assert (row.tests_with_n_zero, row.tests_with_n_zero_not_used) == (4, 2)
    assert row.tests_unusable == 0
    # The counts of the tests used leave out the two zeros that are no count.
    assert (row.tests_in_gravel, row.tests_in_other_soil) == (2, 2)
    assert row.deepest_reading_m == 13.5
    used = tuple(test for test in tests if test.depth_m not in (3.0, 12.0))
    soils = ["gravel", "gravel", "silt", "silt", "silt", "sandstone", "sandstone"]
    depth_m = np.array([test.depth_m for test in used])
    for name in SPT_CORRELATIONS:
        vs_m_per_s = vs_of_each_test(
            name, used, soils, layers, params, water_depth_m=2.0
        )
        assert_close(rows_of(estimates, name), expected_of(name, depth_m, vs_m_per_s))
        assert by_method(rows_of(estimates, name))[BOORE_2004].outcome == ESTIMATED
    assert {row.readings_used for row in rows_of(estimates, "kwak_2015")} == {7}
    assert {row.readings_used for row in rows_of(estimates, "brandenberg_2010")} == {5}


@pytest.mark.parametrize("soil", sorted(CAN_SINK | CANNOT_SINK))
def test_kwaks_push_is_taken_only_where_a_sampler_can_sink(
    params: Vs30Parameters, soil: str
) -> None:
    tests = (
        SptTest(1.5, 10.0, None),
        SptTest(3.0, 0.0, None),
        SptTest(4.5, 10.0, None),
    )
    borehole = borehole_of(*tests, layers=soil_log((0.0, soil)))

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    sinks = soil in CAN_SINK
    assert row.tests_with_n_zero == 1
    assert row.tests_with_n_zero_not_used == (0 if sinks else 1)
    assert (row.readings_used, row.readings_left_out) == ((3, 0) if sinks else (2, 1))
    assert {e.readings_used for e in rows_of(estimates, "kwak_2015")} == {
        3 if sinks else 2
    }
    assert {e.readings_used for e in rows_of(estimates, "brandenberg_2010")} == {2}


def test_a_zero_outside_the_log_takes_the_material_that_stands_for_it(
    params: Vs30Parameters,
) -> None:
    """As every other rule of the step: the first layer's above it, the last's below.

    A zero above a log that begins in gravel is no count; one below a log
    that ends in silt is Kwak's push.
    """
    layers = soil_log((1.0, "gravel", 4.0), (4.0, "silt", 6.0))
    tests = (
        SptTest(0.5, 0.0, None),  # above the log: gravel, no count
        SptTest(2.0, 10.0, None),
        SptTest(5.0, 12.0, None),
        SptTest(7.0, 0.0, None),  # below the log: silt, the push
        SptTest(8.0, 9.0, None),
    )
    borehole = borehole_of(*tests, layers=layers, measured_water_depth_m=2.0)

    with no_warning():
        row, estimates = estimates_of_a_borehole(borehole, params)

    assert (row.tests_with_n_zero, row.tests_with_n_zero_not_used) == (2, 1)
    assert (row.readings_used, row.readings_left_out) == (4, 1)
    # Below the log, 7 and 8 m; the zero above it is no count, and not counted.
    assert row.tests_outside_the_log == 2
    assert {e.readings_used for e in rows_of(estimates, "kwak_2015")} == {4}
    assert {e.profile_top_m for e in rows_of(estimates, "kwak_2015")} == {2.0}


def test_a_borehole_with_no_test_gives_its_six_rows(params: Vs30Parameters) -> None:
    row, estimates = estimates_of_a_borehole(borehole_of(), params)

    assert (row.readings_used, row.readings_left_out, row.has_soil_log) == (0, 0, 0)
    assert len(estimates) == 6
    assert {(row.outcome, row.reason) for row in estimates} == {
        (NOT_ELIGIBLE, FEWER_THAN_2)
    }


def test_the_bounds_of_a_velocity_apply_to_a_borehole(params: Vs30Parameters) -> None:
    """A test's Vs outside the bounds is left out of its profile, as a reading's is.

    Bounds set between the two smallest and the two largest Vs of each
    correlation leave out its slowest and its fastest test.
    """
    borehole = borehole_of(*NO_LOG_TESTS, measured_water_depth_m=2.0)
    depth_m = np.array([test.depth_m for test in NO_LOG_TESTS])
    n60 = [
        n60_by_hand(test.n_value or 0.0, rod)
        for test, rod in zip(NO_LOG_TESTS, NO_LOG_ROD_FACTORS, strict=True)
    ]
    stress_kpa = [clay_stress_kpa(test.depth_m + OFFSET_M) for test in NO_LOG_TESTS]
    for name, coefficients in (
        ("brandenberg_2010", BRANDENBERG_CLAY),
        ("kwak_2015", KWAK_CLAY),
    ):
        vs_m_per_s = np.array(
            [
                vs_by_hand(coefficients, *args)
                for args in zip(n60, stress_kpa, strict=True)
            ]
        )
        in_order = np.sort(vs_m_per_s)
        bounds = (
            float(in_order[0] + in_order[1]) / 2,
            float(in_order[-2] + in_order[-1]) / 2,
        )
        narrower = dataclasses.replace(params, vs_bounds_m_per_s=bounds)

        with no_warning():
            _, estimates = estimates_of_a_borehole(borehole, narrower)

        kept = np.where(
            (vs_m_per_s >= bounds[0]) & (vs_m_per_s <= bounds[1]), vs_m_per_s, math.nan
        )
        assert np.count_nonzero(np.isfinite(kept)) == 2
        rows = rows_of(estimates, name)
        assert_close(rows, expected_of(name, depth_m, kept))
        assert {row.readings_used for row in rows} == {2}


def test_tests_at_one_depth_each_count(params: Vs30Parameters) -> None:
    tests = (
        SptTest(1.5, 10.0, None),
        SptTest(6.0, 12.0, None),
        SptTest(6.0, 30.0, None),
        SptTest(10.5, 25.0, None),
    )
    borehole = borehole_of(*tests, measured_water_depth_m=2.0)

    row, estimates = estimates_of_a_borehole(borehole, params)

    assert row.readings_used == 4
    assert {row.readings_used for row in estimates} == {4}
