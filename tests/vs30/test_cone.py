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


def printed(text: str) -> object:
    """A number as the audit prints it: equal to its last printed digit."""
    decimals = len(text.partition(".")[2])
    return pytest.approx(float(text), rel=0, abs=0.5 * 10.0**-decimals)


def example(
    qc_mpa: float, fs_mpa: float, u2_mpa: float, to_depth_m: float, water_depth_m: float
) -> cone.ConeState:
    """The audit's uniform sounding (section 8): net area ratio 0.8."""
    sounding = uniform_sounding(qc_mpa, fs_mpa, u2_mpa, to_depth_m)
    return cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=water_depth_m)


# The audit's examples (section 8; C in section 11, D in section 7).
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

    # Audit section 8, example A, "independent" column: qt by section 9
    # (Wair et al. 2012 eq. 5.1), the unit weight by section 10 (Robertson
    # and Cabal 2010, as the CPT Guide 2022 prints it, p. 39), the stresses
    # by sections 10 and 11.
    assert state.qt_kpa[-1] == pytest.approx(8010.0, rel=5e-4)
    assert state.unit_weight_kn_per_m3[-1] == pytest.approx(18.306, rel=5e-4)
    assert state.total_stress_kpa[-1] == pytest.approx(109.84, rel=5e-4)
    assert state.effective_stress_kpa[-1] == pytest.approx(60.79, rel=5e-4)
    assert state.depth_m[-1] == 6.0
    assert state.readings_left_out == 0


def test_example_b_state() -> None:
    state = example(*EXAMPLE_B)

    # Audit section 8, example B, "independent" column (sections 9 to 11).
    assert state.qt_kpa[-1] == pytest.approx(1050.0, rel=5e-4)
    assert state.unit_weight_kn_per_m3[-1] == pytest.approx(16.473, rel=5e-4)
    assert state.total_stress_kpa[-1] == pytest.approx(131.78, rel=5e-4)
    assert state.effective_stress_kpa[-1] == pytest.approx(63.11, rel=5e-4)
    assert state.pore_pressure_kpa[-1] == pytest.approx(WATER_KN_PER_M3 * 7.0)


def test_robertson_2009_normalisation_of_examples_a_and_b() -> None:
    for inputs, n, qtn, ic in (
        # Audit section 8, "independent" column; Robertson (2009) eq. [2],
        # [5], [6], [7]. n is eq. [7] of the Ic returned.
        (EXAMPLE_A, "0.5568", "104.23", "1.7752"),
        (EXAMPLE_B, "0.9457", "14.190", "2.7930"),
    ):
        state = example(*inputs)
        qtn_found, ic_found = cone.robertson_2009_normalisation(state)
        stress_ratio = state.effective_stress_kpa[-1] / PA_KPA
        n_found = min(0.381 * ic_found[-1] + 0.05 * stress_ratio - 0.15, 1.0)

        assert n_found == printed(n)
        assert qtn_found[-1] == printed(qtn)
        assert ic_found[-1] == printed(ic)

    # Audit section 11, example C uncapped: Robertson (2009) puts no limit
    # on (pa/s'v)^n, so the 1.7 of the old code does not apply.
    qtn_found, ic_found = cone.robertson_2009_normalisation(example(*EXAMPLE_C))
    assert qtn_found[-1] == printed("151.65")
    assert ic_found[-1] == printed("1.6425")


def test_stepped_normalisation_of_hegazy_examples() -> None:
    # Audit section 7, column "published qc1N, Ic": Hegazy and Mayne (2006)
    # eq. 2a to 4 with qc, and the limit of 1.7 of Youd and Idriss (2001,
    # p. 301), which binds in C.
    for inputs, q1n, ic in (
        (EXAMPLE_A, "102.61", "1.7811"),
        (EXAMPLE_B, "13.757", "2.8178"),
        (EXAMPLE_C, "136.00", "1.6799"),
        (EXAMPLE_D, "23.677", "2.4522"),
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

    # audit_numbers_output.txt, Hegazy and Mayne example C without the cap:
    # eq. 3, (pa/s'v)^0.5 = 1.93, under a limit of 2.
    assert q1n[-1] == printed("154.531")
    assert ic[-1] == printed("1.6361")


def test_stepped_normalisation_takes_the_middle_exponent() -> None:
    # A made-up silty sand at 7 m whose Ic with n = 1 is under 2.6 and with
    # n = 0.5 over it: the third step of Hegazy and Mayne (2006) eq. 4
    # (Youd and Idriss 2001, p. 302). The test computes the equations
    # itself from the state's stresses.
    state = example(1.5, 0.025, 0.0, 7.0, 1.0)
    qc, fs = 1500.0, 25.0
    total, effective = state.total_stress_kpa[-1], state.effective_stress_kpa[-1]
    friction = fs / (qc - total) * 100

    def ic_of(q: float) -> float:
        return math.sqrt(
            (3.47 - math.log10(q)) ** 2 + (math.log10(friction) + 1.22) ** 2
        )

    assert ic_of((qc - total) / effective) <= 2.6
    assert ic_of(qc / PA_KPA * (PA_KPA / effective) ** 0.5) > 2.6
    assert (PA_KPA / effective) ** 0.75 < 1.7

    q1n, ic = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    expected = qc / PA_KPA * (PA_KPA / effective) ** 0.75
    assert q1n[-1] == pytest.approx(expected, rel=1e-6)
    assert ic[-1] == pytest.approx(ic_of(expected), rel=1e-6)

    q1n, ic = cone.stepped_normalisation(
        state, resistance_kpa=state.qc_kpa, middle_exponent=0.7
    )
    expected = qc / PA_KPA * (PA_KPA / effective) ** 0.7
    assert q1n[-1] == pytest.approx(expected, rel=1e-6)
    assert ic[-1] == pytest.approx(ic_of(expected), rel=1e-6)


def test_the_first_reading_below_the_water_has_its_pore_pressure() -> None:
    # Audit section 11: the old code left the first reading's pore pressure
    # at 0. Sand A's inputs, water at the surface, a predrill to 1.5 m.
    sounding = uniform_sounding(8.0, 0.05, 0.05, 20.0, 0.02, from_depth_m=1.5)

    state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=0.0)

    assert state.depth_m[0] == 1.5
    assert state.pore_pressure_kpa[0] == pytest.approx(WATER_KN_PER_M3 * 1.5)
    # Audit section 11: "correct 12.74 kPa" (12.744 in its output).
    assert state.effective_stress_kpa[0] == printed("12.74")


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


def test_readings_that_cannot_be_used_are_left_out_and_counted() -> None:
    nan = math.nan
    depth = np.array([0.5, nan, 0.0, -0.5, 1.5, 1.0, 1.0, 2.0, 2.5, 3.0])
    qc = np.array([8.0, 8.0, 8.0, 8.0, 8.0, 7.0, 6.0, nan, 8.0, 8.0])
    fs = np.array([0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, nan, 0.05])
    u2 = np.array([0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, nan])

    with no_warning():
        state = cone.cone_state(
            depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=1.0
        )

    # Left out: no depth, depth 0, a depth above the surface, the second
    # reading at 1.0 m, no qc, no fs. The reading at 1.5 m that came too
    # early is put in its place; the one without u2 is kept.
    assert state.readings_left_out == 6
    assert state.depth_m.tolist() == [0.5, 1.0, 1.5, 3.0]
    assert state.qc_kpa.tolist() == [8000.0, 7000.0, 8000.0, 8000.0]
    assert np.isnan(state.u2_kpa[-1])
    assert np.isnan(state.qt_kpa[-1])
    assert np.isfinite(state.qt_kpa[:-1]).all()
    # The total stress as the old code sums it (audit section 10): the first
    # reading's weight from the surface, each later one's over its step.
    steps = np.array([0.5, 0.5, 0.5, 1.5])
    assert state.total_stress_kpa == pytest.approx(
        np.cumsum(state.unit_weight_kn_per_m3 * steps)
    )
    for field in (
        "depth_m",
        "qc_kpa",
        "fs_kpa",
        "u2_kpa",
        "qt_kpa",
        "unit_weight_kn_per_m3",
        "total_stress_kpa",
        "pore_pressure_kpa",
        "effective_stress_kpa",
    ):
        assert getattr(state, field).shape == (4,)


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

    assert state.readings_left_out == 0
    # Audit section 10: the old code's 1.9 times water where the equation of
    # Robertson and Cabal (2010) cannot be taken.
    assert state.unit_weight_kn_per_m3[1:] == pytest.approx(1.9 * WATER_KN_PER_M3)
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


def test_no_pore_pressure_gives_no_qt_and_no_warning() -> None:
    sounding = uniform_sounding(8.0, 0.05, math.nan, 6.0)

    with no_warning():
        state = cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=1.0)
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert np.isnan(state.u2_kpa).all()
    assert np.isnan(state.qt_kpa).all()
    # Robertson and Cabal (2010), audit section 10, from qc for want of qt.
    from_qc = (
        0.27 * math.log10(50.0 / 8000.0 * 100)
        + 0.36 * math.log10(8000.0 / PA_KPA)
        + 1.236
    ) * WATER_KN_PER_M3
    assert state.unit_weight_kn_per_m3 == pytest.approx(np.full(12, from_qc), rel=1e-12)
    assert np.isnan(qtn).all()
    assert np.isnan(ic).all()
    assert np.isfinite(q1n).all()
    assert np.isfinite(ic_stepped).all()


def test_a_normalisation_is_nan_where_it_cannot_be_computed() -> None:
    # qc under the total stress at depth (qt - sv and qc - sv below 0).
    deep = uniform_sounding(0.1, 0.01, 0.0, 10.0)
    # Water 5 m above the ground: the effective stress is below 0.
    flooded = uniform_sounding(8.0, 0.05, 0.05, 1.0)

    with no_warning():
        deep_state = cone.cone_state(**deep, net_area_ratio=0.8, water_depth_m=1.0)
        flooded_state = cone.cone_state(
            **flooded, net_area_ratio=0.8, water_depth_m=-5.0
        )
        results = [
            cone.robertson_2009_normalisation(deep_state),
            cone.stepped_normalisation(deep_state, resistance_kpa=deep_state.qc_kpa),
            cone.robertson_2009_normalisation(flooded_state),
            cone.stepped_normalisation(
                flooded_state, resistance_kpa=flooded_state.qc_kpa
            ),
        ]

    assert (deep_state.qt_kpa[-1] - deep_state.total_stress_kpa[-1]) < 0
    assert (flooded_state.effective_stress_kpa < 0).all()
    for normalised, ic in results[:2]:
        assert np.isnan(normalised[-1])
        assert np.isnan(ic[-1])
    for normalised, ic in results[2:]:
        assert np.isnan(normalised).all()
        assert np.isnan(ic).all()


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
    resistance = np.array([8000.0, 8000.0, 7000.0])
    given = [depth, qc, fs, u2, resistance]
    copies = [array.copy() for array in given]

    state = cone.cone_state(depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=0.0)
    cone.robertson_2009_normalisation(state)
    cone.stepped_normalisation(state, resistance_kpa=resistance)

    for array, copy in zip(given, copies, strict=True):
        np.testing.assert_array_equal(array, copy)
        assert array.flags.writeable
        assert not np.shares_memory(state.depth_m, array)


def test_the_state_is_read_only() -> None:
    state = example(*EXAMPLE_A)

    for name in (
        "depth_m",
        "qc_kpa",
        "fs_kpa",
        "u2_kpa",
        "qt_kpa",
        "unit_weight_kn_per_m3",
        "total_stress_kpa",
        "pore_pressure_kpa",
        "effective_stress_kpa",
    ):
        values = getattr(state, name)
        assert not values.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            values[0] = 0.0


def test_no_reading_gives_an_empty_state() -> None:
    nothing = np.array([math.nan])

    with no_warning():
        state = cone.cone_state(
            nothing, nothing, nothing, nothing, net_area_ratio=0.8, water_depth_m=1.0
        )
        qtn, ic = cone.robertson_2009_normalisation(state)
        q1n, ic_stepped = cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa)

    assert state.readings_left_out == 1
    assert state.depth_m.size == 0
    assert qtn.size == ic.size == q1n.size == ic_stepped.size == 0


@pytest.mark.parametrize(
    ("arrays", "keywords", "message"),
    [
        (([0.5, 1.0], [8.0], [0.05, 0.05], [0.0, 0.0]), {}, "length"),
        (
            ([[0.5, 1.0]], [[8.0, 8.0]], [[0.05, 0.05]], [[0.0, 0.0]]),
            {},
            "one dimension",
        ),
        (([0.5], [8.0], [0.05], [0.0]), {"net_area_ratio": math.nan}, "net area ratio"),
        (([0.5], [8.0], [0.05], [0.0]), {"water_depth_m": math.inf}, "water"),
    ],
)
def test_a_sounding_that_cannot_be_read_is_refused(
    arrays: tuple[list, ...], keywords: dict[str, float], message: str
) -> None:
    given = {"net_area_ratio": 0.8, "water_depth_m": 1.0} | keywords

    with pytest.raises(ValueError, match=message):
        cone.cone_state(*(np.array(array) for array in arrays), **given)


def test_a_resistance_of_another_length_is_refused() -> None:
    state = example(*EXAMPLE_A)

    with pytest.raises(ValueError, match="length"):
        cone.stepped_normalisation(state, resistance_kpa=state.qc_kpa[:-1])
