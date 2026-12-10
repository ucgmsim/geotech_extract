import dataclasses
import math
import warnings
from collections.abc import Generator
from contextlib import contextmanager

import numpy as np
import pytest

from geotech_extract.vs30 import cone
from tests.vs30.making import uniform_sounding

PA_KPA = 100.0
WATER_KN_PER_M3 = 9.81
ARRAY_FIELDS = (
    "depth_m",
    "qc_kpa",
    "fs_kpa",
    "u2_kpa",
    "qt_kpa",
    "unit_weight_kn_per_m3",
    "total_stress_kpa",
    "pore_pressure_kpa",
    "effective_stress_kpa",
)


def printed(value: float) -> object:
    """A value of a worked example, computed apart from the package from the
    published equations and printed to three or four decimals: to 5e-5
    relative."""
    return pytest.approx(value, rel=5e-5)


def example(
    qc_mpa: float, fs_mpa: float, u2_mpa: float, to_depth_m: float, water_depth_m: float
) -> cone.ConeState:
    """A worked example's uniform sounding: net area ratio 0.8."""
    sounding = uniform_sounding(qc_mpa, fs_mpa, u2_mpa, to_depth_m)
    return cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=water_depth_m)


def one_reading(state: cone.ConeState, index: int) -> cone.ConeState:
    """One reading of a state by itself, with the stresses it has there."""
    arrays = {name: getattr(state, name)[index : index + 1] for name in ARRAY_FIELDS}
    return dataclasses.replace(state, **arrays)


def robertson_by_hand(
    qt_kpa: float, fs_kpa: float, total_kpa: float, effective_kpa: float
) -> tuple[float, float, float]:
    """Robertson (2009) eq. [2], [5], [6], [7] for one reading, to its fixed point.

    Returns n, Qtn and Ic.
    """
    friction = fs_kpa / (qt_kpa - total_kpa) * 100
    n = 1.0
    for _ in range(10_000):
        qtn = (qt_kpa - total_kpa) / PA_KPA * (PA_KPA / effective_kpa) ** n
        ic = math.sqrt(
            (3.47 - math.log10(qtn)) ** 2 + (math.log10(friction) + 1.22) ** 2
        )
        next_n = min(0.381 * ic + 0.05 * effective_kpa / PA_KPA - 0.15, 1.0)
        if abs(next_n - n) < 1e-14:
            break
        n = next_n
    return n, qtn, ic


# The worked CPT examples A to D: uniform soundings (tests/vs30/making.py),
# with qc, fs and u2 in MPa, the depth of the last reading and of the water
# in m. Their values were computed apart from the package, from each paper's
# equation as printed, at the last reading.
EXAMPLE_A = (8.0, 0.05, 0.05, 6.0, 1.0)
EXAMPLE_B = (1.0, 0.02, 0.25, 8.0, 1.0)
EXAMPLE_C = (8.0, 0.05, 0.0, 2.0, 1.0)
EXAMPLE_D = (3.0, 0.03, 0.2, 20.0, 1.0)


@contextmanager
def no_warning() -> Generator[None]:
    """Turn every warning, and every floating-point error of numpy, into an error."""
    with warnings.catch_warnings(), np.errstate(all="raise"):
        warnings.simplefilter("error")
        yield


def test_example_a_state() -> None:
    state = example(*EXAMPLE_A)

    # Example A, computed apart from the package: qt by Wair et al. (2012)
    # eq. 5.1, the unit weight by Robertson and Cabal (2010), as their Guide
    # to Cone Penetration Testing (2022) prints it, p. 39, the total stress
    # summed down from the surface, and the pore pressure hydrostatic below
    # the water.
    assert state.qt_kpa[-1] == pytest.approx(8010.0, rel=5e-4)
    assert state.unit_weight_kn_per_m3[-1] == pytest.approx(18.306, rel=5e-4)
    assert state.total_stress_kpa[-1] == pytest.approx(109.84, rel=5e-4)
    assert state.effective_stress_kpa[-1] == pytest.approx(60.79, rel=5e-4)
    assert state.depth_m[-1] == 6.0
    assert state.depth_m.size == uniform_sounding(*EXAMPLE_A[:4])["depth_m"].size
    assert state.readings_with_default_unit_weight == 0
    assert state.readings_without_pore_pressure == 0


def test_example_b_state() -> None:
    state = example(*EXAMPLE_B)

    # Example B, computed apart from the package as example A is.
    assert state.qt_kpa[-1] == pytest.approx(1050.0, rel=5e-4)
    assert state.unit_weight_kn_per_m3[-1] == pytest.approx(16.473, rel=5e-4)
    assert state.total_stress_kpa[-1] == pytest.approx(131.78, rel=5e-4)
    assert state.effective_stress_kpa[-1] == pytest.approx(63.11, rel=5e-4)
    assert state.pore_pressure_kpa[-1] == pytest.approx(WATER_KN_PER_M3 * 7.0)


def test_robertson_2009_normalisation_of_examples_a_and_b() -> None:
    for inputs, n, qtn, ic in (
        # Examples A and B, computed apart from the package: Robertson
        # (2009) eq. [2], [5], [6], [7]. A's n is printed as 0.5568 only,
        # too short for 5e-5: it is checked against the equations computed
        # here instead.
        (EXAMPLE_A, None, 104.233, 1.7752),
        (EXAMPLE_B, 0.9457, 14.1898, 2.793),
    ):
        state = example(*inputs)
        qtn_found, ic_found = cone.robertson_2009_normalisation(state)
        stress_ratio = state.effective_stress_kpa[-1] / PA_KPA
        n_found = min(0.381 * ic_found[-1] + 0.05 * stress_ratio - 0.15, 1.0)
        by_hand = robertson_by_hand(
            state.qt_kpa[-1],
            state.fs_kpa[-1],
            state.total_stress_kpa[-1],
            state.effective_stress_kpa[-1],
        )

        if n is not None:
            assert n_found == printed(n)
        assert qtn_found[-1] == printed(qtn)
        assert ic_found[-1] == printed(ic)
        assert (n_found, qtn_found[-1], ic_found[-1]) == pytest.approx(
            by_hand, rel=1e-6
        )

    # Example C without a limit: Robertson (2009) puts no limit on
    # (pa/s'v)^n, so the 1.7 of the old code does not apply.
    qtn_found, ic_found = cone.robertson_2009_normalisation(example(*EXAMPLE_C))
    assert qtn_found[-1] == printed(151.6538)
    assert ic_found[-1] == printed(1.6425)


def test_a_readings_normalisation_does_not_depend_on_its_companions() -> None:
    # A made-up sounding whose readings settle at different rounds: sands
    # and clays in turn, from 0.05 m to 30 m. Each reading's Qtn and Ic are
    # the same alone as among the others.
    depth = np.round(np.arange(0.05, 30.0 + 0.025, 0.05), 6)
    qc = 5.0 + 4.5 * np.sin(depth)
    fs = 0.03 + 0.02 * np.cos(depth / 3)
    u2 = np.full(depth.size, 0.1)
    state = cone.cone_state(depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=1.5)

    qtn, ic = cone.robertson_2009_normalisation(state)

    assert np.isfinite(qtn).all()
    for index in range(state.depth_m.size):
        qtn_alone, ic_alone = cone.robertson_2009_normalisation(
            one_reading(state, index)
        )
        assert qtn_alone[0] == pytest.approx(qtn[index], rel=1e-9, abs=0)
        assert ic_alone[0] == pytest.approx(ic[index], rel=1e-9, abs=0)


def test_stepped_normalisation_of_hegazy_examples() -> None:
    # The examples' published qc1N and Ic, computed apart from the package:
    # Hegazy and Mayne (2006) eq. 2a to 4 with qc, and the limit of 1.7 of
    # Youd and Idriss (2001, p. 301), which binds in C.
    for inputs, q1n, ic in (
        (EXAMPLE_A, 102.610, 1.7811),
        (EXAMPLE_B, 13.757, 2.8178),
        (EXAMPLE_C, 136.000, 1.6799),
        (EXAMPLE_D, 23.677, 2.4522),
    ):
        state = example(*inputs)
        q1n_found, ic_found = cone.stepped_normalisation(
            state, resistance_kpa=state.qc_kpa
        )

        assert q1n_found[-1] == printed(q1n)
        assert ic_found[-1] == printed(ic)


def test_stepped_normalisation_without_the_limit_binding() -> None:
    state = example(*EXAMPLE_C)

    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa, limit=2.0)

    # Example C by Hegazy and Mayne without the limit of 1.7: eq. 3,
    # (pa/s'v)^0.5 = 1.93, under a limit of 2.
    assert q1n[-1] == printed(154.531)
    assert ic[-1] == printed(1.6361)


def stepped_by_hand(
    q_kpa: float, fs_kpa: float, total_kpa: float, effective_kpa: float
) -> tuple[float, float, float, float]:
    """Hegazy and Mayne (2006) eq. 2a and 2b, and the factor of eq. 3 and 4.

    Returns F, the Ic of the first step's Q (eq. 2c as printed, without a
    limit), and (pa/s'v)^0.5 and (pa/s'v)^0.75.
    """
    friction = fs_kpa / (q_kpa - total_kpa) * 100
    q = (q_kpa - total_kpa) / effective_kpa
    ic = math.sqrt((3.47 - math.log10(q)) ** 2 + (math.log10(friction) + 1.22) ** 2)
    ratio = PA_KPA / effective_kpa
    return friction, ic, ratio**0.5, ratio**0.75


def ic_of(normalised: float, friction: float) -> float:
    """Hegazy and Mayne (2006) eq. 2a."""
    return math.sqrt(
        (3.47 - math.log10(normalised)) ** 2 + (math.log10(friction) + 1.22) ** 2
    )


def test_stepped_normalisation_takes_the_middle_exponent() -> None:
    # A made-up silty sand at 7 m whose Ic with n = 1 is under 2.6 and with
    # n = 0.5 over it: the third step of Hegazy and Mayne (2006), eq. 4.
    # The test computes the equations itself from the state's stresses.
    state = example(1.5, 0.025, 0.0, 7.0, 1.0)
    qc = 1500.0
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]
    friction, ic_first, factor_half, factor_middle = stepped_by_hand(
        qc, 25.0, total, effective
    )

    assert ic_first <= 2.6
    assert ic_of(qc / PA_KPA * factor_half, friction) > 2.6
    assert factor_middle < 1.7

    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    expected = qc / PA_KPA * factor_middle
    assert q1n[-1] == pytest.approx(expected, rel=1e-6)
    assert ic[-1] == pytest.approx(ic_of(expected, friction), rel=1e-6)

    # Youd and Idriss (2001, p. 302) take 0.7 for this step.
    q1n, ic = cone.stepped_normalisation(
        state, resistance_kpa=state.qc_kpa, middle_exponent=0.7
    )
    expected = qc / PA_KPA * (PA_KPA / effective) ** 0.7
    assert q1n[-1] == pytest.approx(expected, rel=1e-6)
    assert ic[-1] == pytest.approx(ic_of(expected, friction), rel=1e-6)


def test_the_limit_can_bind_at_the_third_step_only() -> None:
    # A made-up silty sand at 3.5 m, water at 2 m, with s'v of about 45 kPa,
    # between 34.6 and 49.3 kPa: (pa/s'v)^0.5 is under 1.7 and
    # (pa/s'v)^0.75 over it, so of the two later steps the limit of Youd
    # and Idriss (2001, p. 301) binds at the third alone. Its first step
    # (eq. 2c, no limit) is not clay-like.
    state = example(1.5, 0.03, 0.0, 3.5, 2.0)
    qc = 1500.0
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]
    friction, ic_first, factor_half, factor_middle = stepped_by_hand(
        qc, 30.0, total, effective
    )

    assert ic_first <= 2.6
    assert factor_half < 1.7 < factor_middle
    assert ic_of(qc / PA_KPA * factor_half, friction) > 2.6

    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    expected = qc / PA_KPA * 1.7
    assert q1n[-1] == pytest.approx(expected, rel=1e-6)
    assert ic[-1] == pytest.approx(ic_of(expected, friction), rel=1e-6)


def test_the_first_step_grows_without_bound_near_the_surface() -> None:
    # As printed, the first step has no limit: Q = (q - sv)/s'v (Hegazy and
    # Mayne 2006 eq. 2c; Youd and Idriss 2001 eq. 17, p. 302). As s'v goes
    # to 0 near the surface Q grows without bound, its Ic is clay-like, and
    # it stands as q1N. This is the published behaviour, not an oversight;
    # the caller bounds the velocities it accepts.
    state = cone.cone_state(
        np.array([0.001, 1.0]),
        np.full(2, 20.0),
        np.full(2, 0.1),
        np.full(2, 0.0),
        net_area_ratio=0.8,
        water_depth_m=1.0,
    )

    with no_warning():
        q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    total, effective = state.total_stress_kpa[0], state.effective_stress_kpa[0]
    assert np.isfinite(q1n).all()
    assert np.isfinite(ic).all()
    assert q1n[0] > 1e5
    assert q1n[0] == pytest.approx((20_000.0 - total) / effective, rel=1e-12)
    assert ic[0] > 2.6


def test_a_clay_like_reading_at_a_low_stress_takes_the_first_step_as_printed() -> None:
    # A made-up soft clay at 2 m, water at 1 m: pa/s'v is over 1.7, and the
    # first step's Q = (q - sv)/s'v, with no limit, is clay-like, so it
    # stands (Hegazy and Mayne 2006 eq. 2a to 2c; Youd and Idriss 2001,
    # eq. 17).
    state = example(0.3, 0.02, 0.1, 2.0, 1.0)
    qc = 300.0
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]
    friction = 20.0 / (qc - total) * 100
    expected = (qc - total) / effective

    assert PA_KPA / effective > 1.7
    assert ic_of(expected, friction) > 2.6

    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert q1n[-1] == pytest.approx(expected, rel=1e-9)
    assert ic[-1] == pytest.approx(ic_of(expected, friction), rel=1e-9)


def test_the_first_step_is_eq_2c_as_printed() -> None:
    # Example B (s'v 63.1 kPa, above 58.8, where a limit of 1.7 on pa/s'v
    # could not bind either way): the first step is Hegazy and Mayne (2006)
    # eq. 2c, Q = (q - sv)/s'v, and it stands (clay-like).
    state = example(*EXAMPLE_B)
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]

    assert PA_KPA / effective < 1.7
    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert q1n[-1] == pytest.approx((1000.0 - total) / effective, rel=1e-12)
    # The value of commit 5300806, to its printed digits.
    assert q1n[-1] == pytest.approx(13.756677, abs=5e-7)
    assert ic[-1] > 2.6

    # Example C (s'v 26.8 kPa): its first step is not clay-like, so it goes
    # on to the second step, where the limit gives 136.00 (Hegazy and Mayne
    # 2006, eq. 3, with the limit of Youd and Idriss 2001, p. 301).
    state = example(*EXAMPLE_C)
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]
    _, ic_first, _, _ = stepped_by_hand(8000.0, 50.0, total, effective)

    assert PA_KPA / effective > 1.7
    assert ic_first <= 2.6
    q1n, _ = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    assert q1n[-1] == printed(136.000)


def test_an_ic_of_exactly_the_bound_goes_on_to_the_next_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ic of exactly 2.6 cannot be made from readings, so the bound is moved
    # to a reading's own Ic, as the code computes it, and to the number just
    # under it. Only an Ic above the bound stands (Hegazy and Mayne 2006,
    # p. 246).
    def stepped(state: cone.ConeState, bound: float) -> tuple[float, float]:
        monkeypatch.setattr(cone, "_CLAY_LIKE_IC", bound)
        q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)
        return q1n[-1], ic[-1]

    # Example D (s'v above pa): its Ic falls from the first step to the second.
    deep = example(*EXAMPLE_D)
    first = stepped(deep, -math.inf)  # every Ic is above: the first step stands
    second = stepped(deep, math.inf)  # no Ic is above: the second step stands
    assert second[1] < first[1]
    assert stepped(deep, first[1]) == second
    assert stepped(deep, math.nextafter(first[1], -math.inf)) == first

    # The silty sand of the middle exponent: its Ic rises at the second step.
    shallow = example(1.5, 0.025, 0.0, 7.0, 1.0)
    second = stepped(shallow, math.inf)
    third = stepped(shallow, math.nextafter(second[1], -math.inf))
    assert third != second
    assert stepped(shallow, second[1]) == second


def test_the_first_reading_below_the_water_has_its_pore_pressure() -> None:
    # The old code left the first reading's pore pressure at 0. Sand A's
    # inputs, water at the surface, a predrill to 1.5 m.
    sounding = uniform_sounding(8.0, 0.05, 0.05, 20.0, 0.02, from_depth_m=1.5)

    state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=0.0)

    assert state.depth_m[0] == 1.5
    assert state.pore_pressure_kpa[0] == pytest.approx(WATER_KN_PER_M3 * 1.5)
    # Computed apart from the package, at 1.50 m: sigma_v 27.459, sigma'_v
    # 12.744.
    assert state.total_stress_kpa[0] == printed(27.459)
    assert state.effective_stress_kpa[0] == printed(12.744)


def test_pore_pressure_is_zero_above_the_water() -> None:
    state = example(*EXAMPLE_A)

    above = state.depth_m <= 1.0
    assert (state.pore_pressure_kpa[above] == 0.0).all()
    assert state.pore_pressure_kpa[~above] == pytest.approx(
        WATER_KN_PER_M3 * (state.depth_m[~above] - 1.0)
    )
    assert state.effective_stress_kpa == pytest.approx(
        state.total_stress_kpa - state.pore_pressure_kpa
    )


def test_water_below_the_last_reading_gives_no_pore_pressure() -> None:
    state = example(8.0, 0.05, 0.05, 6.0, 10.0)

    assert (state.pore_pressure_kpa == 0.0).all()
    np.testing.assert_array_equal(state.effective_stress_kpa, state.total_stress_kpa)


def test_readings_that_cannot_be_used_are_left_out_and_counted() -> None:
    nan = math.nan
    depth = np.array([0.5, nan, 0.0, -0.5, 1.5, 1.0, 1.0, 2.0, 2.5, 3.0])
    qc = np.array([8.0, 8.0, 8.0, 8.0, 8.0, 7.0, 6.0, nan, 8.0, 8.0])
    fs = np.array([0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, nan, 0.05])
    u2 = np.array([0.05, nan, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, nan])

    with no_warning():
        state = cone.cone_state(
            depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=1.0
        )

    # Left out: no depth, depth 0, a depth above the surface, the second
    # reading at 1.0 m, no qc. The reading at 1.5 m that came too early is
    # put in its place; the one without u2 is kept and counted (the one
    # without depth has no u2 either, and is not counted: it is left out).
    # The one without fs is kept, with the default unit weight.
    assert depth.size - state.depth_m.size == 5
    assert state.readings_with_default_unit_weight == 1
    assert state.readings_without_pore_pressure == 1
    assert state.depth_m.tolist() == [0.5, 1.0, 1.5, 2.5, 3.0]
    assert state.qc_kpa.tolist() == [8000.0, 7000.0, 8000.0, 8000.0, 8000.0]
    assert np.isnan(state.fs_kpa[3])
    assert state.unit_weight_kn_per_m3[3] == pytest.approx(1.9 * WATER_KN_PER_M3)
    assert np.isnan(state.u2_kpa[-1])
    assert np.isnan(state.qt_kpa[-1])
    assert np.isfinite(state.qt_kpa[:-1]).all()
    # The total stress as the old code sums it: the first reading's weight
    # from the surface, each later one's over its step.
    steps = np.array([0.5, 0.5, 0.5, 1.0, 0.5])
    assert state.total_stress_kpa == pytest.approx(
        np.cumsum(state.unit_weight_kn_per_m3 * steps)
    )
    for field in ARRAY_FIELDS:
        assert getattr(state, field).shape == (5,)


def test_the_readings_kept_are_those_with_a_depth_and_a_qc() -> None:
    """In order of depth; of readings at one depth, the first given; fs plays no part."""
    nan, inf = math.nan, math.inf
    depth = np.array([2.0, 0.5, nan, 0.0, 1.0, 1.0, -0.5, 3.0, inf, 1.5])
    qc = np.array([8.0, 8.0, 8.0, 8.0, 7.0, 6.0, 8.0, inf, 8.0, -1.0])
    given = (depth.copy(), qc.copy())

    kept = cone.readings_kept(depth, qc)

    # 0.5 m, 1.0 m (the first of two), 1.5 m (a qc below 0 is a number),
    # 2.0 m; not the depth that is not a number, 0 m, -0.5 m, the infinite
    # qc at 3.0 m nor the infinite depth.
    assert kept.tolist() == [1, 4, 9, 0]
    np.testing.assert_array_equal(depth, given[0])
    np.testing.assert_array_equal(qc, given[1])
    assert cone.readings_kept(np.empty(0), np.empty(0)).tolist() == []


def test_the_readings_above_a_predrill_depth_are_not_kept() -> None:
    """By the value of the depth, not by place: out of order, two at a depth on each side.

    A reading at the predrill depth is kept, and one a hair above it, at it
    to the millimetre; one a centimetre above it is not. Of two readings at
    one depth the first given stands, below the predrill depth as above it.
    """
    hair = float(np.nextafter(2.0, 0.0))
    depth = np.array([3.0, 1.0, 2.5, hair, 1.0, 2.0, 0.5, 3.0, 2.5, 1.99])
    qc = np.array([8.0, 7.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0, 9.0, 10.0])
    given = (depth.copy(), qc.copy())

    kept = cone.readings_kept(depth, qc, predrill_depth_m=2.0)

    # The reading a hair above 2.0 m, 2.0 m, 2.5 m (the first of two) and
    # 3.0 m (the first of two); not 0.5 m, 1.0 m (either of two) nor 1.99 m.
    assert kept.tolist() == [3, 5, 2, 0]
    assert cone.readings_kept(depth, qc).tolist() == [6, 1, 9, 3, 5, 2, 0]
    np.testing.assert_array_equal(depth, given[0])
    np.testing.assert_array_equal(qc, given[1])
    assert cone.readings_kept(depth, qc, predrill_depth_m=3.5).tolist() == []


# Around a predrill depth of 1.5 m: the readings at or below it to the
# nearest millimetre, and those that are not.
AROUND_1_5_M = [1.499, 1.4994, 1.4996, 1.5]
AT_OR_BELOW_1_5_M = [1.4996, 1.5]


@pytest.mark.parametrize(
    ("depth_m", "predrill_depth_m", "kept_m"),
    [
        ([1.589999, 1.599999, 1.609999], 1.6, [1.599999, 1.609999]),
        (AROUND_1_5_M, 1.5, AT_OR_BELOW_1_5_M),
        (AROUND_1_5_M, 1.5000001, AT_OR_BELOW_1_5_M),
        (AROUND_1_5_M, 1.4999999, AT_OR_BELOW_1_5_M),
        ([1.599999, 1.6], 1.6, [1.599999, 1.6]),
        ([0.0, 0.0002, 0.001], 0.0004, [0.0002, 0.001]),
        ([1.4994, 1.4996, 1.5], 1.5004, [1.4996, 1.5]),
        ([1.4994, 1.4996], 1.4996, [1.4996]),
    ],
    ids=[
        "a reading stored a hair above the predrill depth",
        "half a millimetre",
        "a predrill depth stored a hair below its millimetre",
        "a predrill depth stored a hair above its millimetre",
        "two readings in one millimetre",
        "a predrill depth of less than half a millimetre",
        "a predrill depth off its millimetre, above",
        "a predrill depth off its millimetre, below",
    ],
)
def test_a_depth_is_compared_with_the_predrill_depth_to_the_nearest_millimetre(
    depth_m: list[float], predrill_depth_m: float, kept_m: list[float]
) -> None:
    """Rule 6 of docs/methods/vs30.md, decided on 9 December 2026.

    Each depth in metres times 1000, rounded to a whole number: a reading is
    left out where its millimetres are fewer than the predrill depth's. The
    readings kept keep the depths they are given. The other tests of a
    reading compare as they did: two readings in one millimetre are two
    readings, and a depth of 0 is not kept, though a predrill depth that
    rounds to 0 mm leaves nothing above 0 out.
    """
    depth = np.array(depth_m)
    qc = np.full(depth.size, 5.0)

    kept = cone.readings_kept(depth, qc, predrill_depth_m=predrill_depth_m)

    assert depth[kept].tolist() == kept_m


@pytest.mark.parametrize(
    "predrill_depth_m",
    [None, 0.0, math.nan, math.inf, -0.5],
    ids=["none", "0", "not a number", "infinite", "below 0"],
)
def test_a_predrill_depth_that_is_not_a_finite_number_above_0_leaves_nothing_out(
    predrill_depth_m: float | None,
) -> None:
    depth = np.array([1.5, 0.5, 1.0, 1.0])
    qc = np.array([8.0, 7.0, 6.0, 5.0])

    kept = cone.readings_kept(depth, qc, predrill_depth_m=predrill_depth_m)

    assert kept.tolist() == cone.readings_kept(depth, qc).tolist() == [1, 2, 0]


def test_the_state_keeps_every_reading_the_rule_keeps_with_a_predrill_depth() -> None:
    """One rule: given the readings ``readings_kept`` keeps, ``cone_state`` keeps them all.

    Its state is that of the trace from the predrill depth down: the first
    reading kept, at the predrill depth, takes its own unit weight from the
    surface down to it, as the first reading of any trace does.
    """
    sounding = uniform_sounding(*EXAMPLE_A[:4])
    # The trace given from the bottom up, with a second reading at 4.0 m.
    sounding = {
        name: np.append(values, values[7])[::-1] for name, values in sounding.items()
    }
    kept = cone.readings_kept(
        sounding["depth_m"], sounding["qc_mpa"], predrill_depth_m=2.0
    )
    from_there = {name: values[::-1][3:12] for name, values in sounding.items()}

    with no_warning():
        state = cone.cone_state(
            *(
                sounding[name][kept]
                for name in ("depth_m", "qc_mpa", "fs_mpa", "u2_mpa")
            ),
            net_area_ratio=0.8,
            water_depth_m=1.0,
        )
        cut = cone.cone_state(**from_there, net_area_ratio=0.8, water_depth_m=1.0)

    assert state.depth_m.tolist() == [2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0]
    assert state.depth_m.size == kept.size
    assert cut.depth_m.size == from_there["depth_m"].size
    for field in ARRAY_FIELDS:
        np.testing.assert_array_equal(getattr(state, field), getattr(cut, field))
    assert (
        state.readings_with_default_unit_weight,
        state.readings_without_pore_pressure,
    ) == (cut.readings_with_default_unit_weight, cut.readings_without_pore_pressure)


def test_a_reading_without_fs_is_kept_with_the_default_weight_and_no_fs() -> None:
    # The sleeve lies behind the tip: example A's sand to 6 m, its last two
    # readings without fs (one not a number, one infinite).
    sounding = uniform_sounding(8.0, 0.05, 0.05, 6.0)
    sounding["fs_mpa"][-2:] = [math.nan, math.inf]

    with no_warning():
        state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=1.0)
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    whole = example(8.0, 0.05, 0.05, 6.0, 1.0)

    assert state.depth_m.size == 12
    assert state.depth_m.size == sounding["depth_m"].size
    assert np.isnan(state.fs_kpa[-2:]).all()
    # The old code's default where the equation of Robertson and Cabal
    # (2010) cannot be taken, and counted.
    assert state.unit_weight_kn_per_m3[-2:] == pytest.approx(1.9 * WATER_KN_PER_M3)
    assert state.readings_with_default_unit_weight == 2
    # The readings above are as they were; the two have no friction ratio.
    np.testing.assert_array_equal(
        state.total_stress_kpa[:-2], whole.total_stress_kpa[:-2]
    )
    for values in (qtn, ic, q1n, ic_stepped):
        assert np.isnan(values[-2:]).all()
        assert np.isfinite(values[:-2]).all()


def test_qc_or_fs_of_zero_or_less_is_kept_with_the_default_weight() -> None:
    depth = np.array([0.5, 1.0, 1.5, 2.0, 2.5])
    qc = np.array([8.0, 0.0, -1.0, 8.0, 0.1])
    fs = np.array([0.05, 0.05, 0.05, 0.0, 0.05])
    # The last reading's u2 makes its qt negative while qc and fs are above 0.
    u2 = np.array([0.05, 0.05, 0.05, 0.05, -1.0])

    with no_warning():
        state = cone.cone_state(
            depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=1.0
        )
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert state.depth_m.size == depth.size
    # The old code's 1.9 times water where the equation of Robertson and
    # Cabal (2010) cannot be taken; each such reading counted.
    assert state.unit_weight_kn_per_m3[1:] == pytest.approx(1.9 * WATER_KN_PER_M3)
    assert state.readings_with_default_unit_weight == 4
    assert np.isfinite(state.total_stress_kpa).all()
    assert state.qt_kpa[-1] < 0 < state.qc_kpa[-1] - state.total_stress_kpa[-1]
    # Robertson (2009) needs qt - sv and Fr above 0; the stepped
    # normalisation of qc has qc - sv above 0 at the last reading.
    for values in (qtn, ic):
        assert np.isfinite(values[0])
        assert np.isnan(values[1:]).all()
    for values in (q1n, ic_stepped):
        assert np.isfinite(values[[0, 4]]).all()
        assert np.isnan(values[1:4]).all()


def test_the_floor_of_the_unit_weight_is_not_counted_as_the_default() -> None:
    # Robertson and Cabal (2010): qt 100 kPa and fs 0.5 kPa give 11.3 kN/m3,
    # which the old code's floor makes 14.
    from_equation = (0.27 * math.log10(0.5) + 0.36 * math.log10(1.0) + 1.236) * 9.81
    assert from_equation < 14.0

    state = cone.cone_state(
        np.array([0.5]),
        np.array([0.1]),
        np.array([0.0005]),
        np.array([0.0]),
        net_area_ratio=0.8,
        water_depth_m=1.0,
    )

    assert state.unit_weight_kn_per_m3[0] == 14.0
    assert state.readings_with_default_unit_weight == 0


def test_no_pore_pressure_gives_no_qt_and_no_warning() -> None:
    sounding = uniform_sounding(8.0, 0.05, math.nan, 6.0)

    with no_warning():
        state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=1.0)
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert np.isnan(state.u2_kpa).all()
    assert np.isnan(state.qt_kpa).all()
    # Robertson and Cabal (2010), from qc for want of qt.
    from_qc = (
        0.27 * math.log10(50.0 / 8000.0 * 100)
        + 0.36 * math.log10(8000.0 / PA_KPA)
        + 1.236
    ) * WATER_KN_PER_M3
    assert state.unit_weight_kn_per_m3 == pytest.approx(np.full(12, from_qc), rel=1e-12)
    assert state.readings_with_default_unit_weight == 0
    assert state.readings_without_pore_pressure == 12
    assert np.isnan(qtn).all()
    assert np.isnan(ic).all()
    assert np.isfinite(q1n).all()
    assert np.isfinite(ic_stepped).all()


def test_a_normalisation_is_nan_where_it_cannot_be_computed() -> None:
    # qc under the total stress at depth (qt - sv and qc - sv below 0).
    deep = uniform_sounding(0.1, 0.01, 0.0, 10.0)
    # A state built by hand whose effective stress is 0 or below 0 at its
    # first two readings (cone_state refuses water above the ground).
    sand = example(8.0, 0.05, 0.05, 2.0, 1.0)
    effective = np.array([0.0, -1.0, *sand.effective_stress_kpa[2:]])
    by_hand = dataclasses.replace(sand, effective_stress_kpa=effective)

    with no_warning():
        deep_state = cone.cone_state(**deep, net_area_ratio=0.8, water_depth_m=1.0)
        results = [
            cone.robertson_2009_normalisation(deep_state),
            cone.stepped_normalisation(deep_state, resistance_kpa=deep_state.qc_kpa),
            cone.robertson_2009_normalisation(by_hand),
            cone.stepped_normalisation(by_hand, resistance_kpa=by_hand.qc_kpa),
        ]

    assert (deep_state.qt_kpa[-1] - deep_state.total_stress_kpa[-1]) < 0
    for normalised, ic in results[:2]:
        assert np.isnan(normalised[-1])
        assert np.isnan(ic[-1])
    for normalised, ic in results[2:]:
        assert np.isnan(normalised[:2]).all()
        assert np.isnan(ic[:2]).all()
        assert np.isfinite(normalised[2:]).all()
        assert np.isfinite(ic[2:]).all()


def test_a_reading_that_does_not_settle_is_nan(monkeypatch: pytest.MonkeyPatch) -> None:
    # Sand A to 4 m over a made-up soft clay whose n is 1 from the start
    # (eq. [7] of Robertson 2009 gives more than 1 there).
    sand = uniform_sounding(8.0, 0.05, 0.05, 4.0)
    clay = uniform_sounding(0.3, 0.02, 0.1, 8.0, from_depth_m=4.5)
    sounding = {name: np.concatenate([sand[name], clay[name]]) for name in sand}
    state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=1.0)
    in_sand = state.depth_m <= 4.0

    qtn, ic = cone.robertson_2009_normalisation(state)
    assert np.isfinite(qtn).all()
    assert np.isfinite(ic).all()

    monkeypatch.setattr(cone, "_MAX_ROUNDS", 1)
    qtn_one_round, ic_one_round = cone.robertson_2009_normalisation(state)

    assert np.isnan(qtn_one_round[in_sand]).all()
    assert np.isnan(ic_one_round[in_sand]).all()
    assert qtn_one_round[~in_sand] == pytest.approx(qtn[~in_sand], rel=1e-12)
    assert ic_one_round[~in_sand] == pytest.approx(ic[~in_sand], rel=1e-12)


def test_nothing_given_is_changed() -> None:
    nan = math.nan
    depth = np.array([1.0, 0.5, nan, 1.5, 1.5, 2.0])
    qc = np.array([8.0, 8.0, 8.0, 0.0, 8.0, 8.0])
    fs = np.array([0.05, 0.05, 0.05, 0.05, 0.05, nan])
    u2 = np.array([0.05, nan, 0.05, 0.05, 0.05, 0.05])
    resistance = np.array([8000.0, 8000.0, 7000.0, 6000.0])
    given = [depth, qc, fs, u2, resistance]
    copies = [array.copy() for array in given]

    state = cone.cone_state(depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=0.0)
    cone.robertson_2009_normalisation(state)
    cone.stepped_normalisation(state, resistance_kpa=resistance)

    for array, copy in zip(given, copies, strict=True):
        np.testing.assert_array_equal(array, copy)
        assert array.flags.writeable
        for field in ARRAY_FIELDS:
            assert not np.shares_memory(getattr(state, field), array)


def test_the_state_is_read_only() -> None:
    state = example(*EXAMPLE_A)

    for name in ARRAY_FIELDS:
        values = getattr(state, name)
        assert not values.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            values[0] = 0.0
    # Compared and hashed by identity, never array by array.
    same = state
    assert same == state
    assert state != example(*EXAMPLE_A)
    assert {state: 1}[same] == 1


def test_no_reading_gives_an_empty_state() -> None:
    nothing = np.array([math.nan])

    with no_warning():
        state = cone.cone_state(
            nothing, nothing, nothing, nothing, net_area_ratio=0.8, water_depth_m=1.0
        )
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert nothing.size - state.depth_m.size == 1
    assert state.readings_with_default_unit_weight == 0
    assert state.readings_without_pore_pressure == 0
    assert state.depth_m.size == 0
    assert qtn.size == ic.size == q1n.size == ic_stepped.size == 0


ONE = ([0.5], [8.0], [0.05], [0.0])


@pytest.mark.parametrize(
    ("arrays", "keywords", "message"),
    [
        (([0.5, 1.0], [8.0], [0.05, 0.05], [0.0, 0.0]), {}, "length"),
        (
            ([[0.5, 1.0]], [[8.0, 8.0]], [[0.05, 0.05]], [[0.0, 0.0]]),
            {},
            "one dimension",
        ),
        (ONE, {"net_area_ratio": math.nan}, "net area ratio"),
        (ONE, {"net_area_ratio": 0.0}, "net area ratio"),
        (ONE, {"net_area_ratio": -0.1}, "net area ratio"),
        (ONE, {"net_area_ratio": 5.0}, "net area ratio"),
        (ONE, {"water_depth_m": math.inf}, "water"),
        (ONE, {"water_depth_m": math.nan}, "water"),
        (ONE, {"water_depth_m": -0.5}, r"below 0 is not modelled.*-0\.5"),
    ],
)
def test_a_sounding_that_cannot_be_read_is_refused(
    arrays: tuple[list, ...], keywords: dict[str, float], message: str
) -> None:
    given = {"net_area_ratio": 0.8, "water_depth_m": 1.0} | keywords

    with pytest.raises(ValueError, match=message):
        cone.cone_state(*(np.array(array) for array in arrays), **given)


def test_the_bounds_of_the_scalars_are_accepted() -> None:
    sounding = uniform_sounding(8.0, 0.05, 0.05, 2.0)
    state = cone.cone_state(**sounding, net_area_ratio=1.0, water_depth_m=0.0)

    assert state.qt_kpa == pytest.approx(state.qc_kpa)
    for keywords in (
        {"limit": 1.0},
        {"middle_exponent": 0.5},
        {"middle_exponent": 1.0},
    ):
        q1n, _ = cone.stepped_normalisation(
            state, resistance_kpa=state.qc_kpa, **keywords
        )
        assert np.isfinite(q1n).all()


@pytest.mark.parametrize(
    ("keywords", "message"),
    [
        ({"limit": math.nan}, "limit"),
        ({"limit": math.inf}, "limit"),
        ({"limit": 0.99}, "limit"),
        ({"limit": 0.0}, "limit"),
        ({"middle_exponent": math.nan}, "exponent"),
        ({"middle_exponent": 0.4}, "exponent"),
        ({"middle_exponent": 1.1}, "exponent"),
    ],
)
def test_a_limit_or_exponent_out_of_range_is_refused(
    keywords: dict[str, float], message: str
) -> None:
    state = example(*EXAMPLE_A)

    with pytest.raises(ValueError, match=message):
        cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa, **keywords)


def test_a_resistance_of_another_length_is_refused() -> None:
    state = example(*EXAMPLE_A)

    with pytest.raises(ValueError, match="length"):
        cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa[:-1])
