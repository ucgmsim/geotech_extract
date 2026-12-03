import math
import warnings
from collections.abc import Generator
from contextlib import contextmanager

import numpy as np
import pytest

from geotech_extract.vs30 import cone, cone_correlations
from tests.vs30.making import uniform_sounding

# The audit's examples (section 8; C in section 11, D in section 7): qc, fs
# and u2 in MPa, the depth of the last reading and of the water in m.
EXAMPLE_A = (8.0, 0.05, 0.05, 6.0, 1.0)
EXAMPLE_B = (1.0, 0.02, 0.25, 8.0, 1.0)
EXAMPLE_C = (8.0, 0.05, 0.0, 2.0, 1.0)
EXAMPLE_D = (3.0, 0.03, 0.2, 20.0, 1.0)

NAMES = [
    "mcgann_2015",
    "mcgann_2018",
    "andrus_2007_holocene",
    "andrus_2007_pleistocene",
    "andrus_2007_tertiary_cooper_marl",
    "robertson_2009",
    "hegazy_mayne_2006",
]


def example(
    qc_mpa: float, fs_mpa: float, u2_mpa: float, to_depth_m: float, water_depth_m: float
) -> cone.ConeState:
    """The audit's uniform sounding (section 8): net area ratio 0.8."""
    sounding = uniform_sounding(qc_mpa, fs_mpa, u2_mpa, to_depth_m)
    return cone.cone_state(**sounding, net_area_ratio=0.8, water_depth_m=water_depth_m)


def printed(value: float) -> object:
    """A number printed in the audit, to its printed digits."""
    return pytest.approx(value, rel=5e-5)


@contextmanager
def no_warning() -> Generator[None]:
    """Turn every warning, and every floating-point error of numpy, into an error."""
    with warnings.catch_warnings(), np.errstate(all="raise"):
        warnings.simplefilter("error")
        yield


def stepped_ic_of_qt(state: cone.ConeState) -> np.ndarray:
    """The Ic Andrus et al. (2007) take: Robertson and Wride's (1998), of qt."""
    return cone.stepped_normalisation(state, resistance_kpa=state.qt_kpa)[1]


def test_mcgann_2015() -> None:
    # Audit sections 1 and 8, column "published": McGann et al. (2014
    # report, eq. 4.10), 18.4 qc^0.144 fs^0.0832 z^0.278, raw qc and fs in kPa.
    for inputs, published in ((EXAMPLE_A, 152.95), (EXAMPLE_B, 113.79)):
        vs = cone_correlations.mcgann_2015(example(*inputs))

        assert vs[-1] == printed(published)


def test_mcgann_2018() -> None:
    # Audit sections 2 and 8, column "published": McGann, Bradley and Jeong
    # (2018) eq. 6, 103.6 qt^0.0074 fs^0.130 z^0.253, with qt (not qc).
    for inputs, published in ((EXAMPLE_A, 289.72), (EXAMPLE_B, 272.48)):
        vs = cone_correlations.mcgann_2018(example(*inputs))

        assert vs[-1] == printed(published)


def test_andrus_2007_holocene() -> None:
    # Audit section 3: Andrus et al. (2007) eq. 5, 2.27 qt^0.412 Ic^0.989
    # D^0.033 with ASF = 1, qt in kPa, Ic of Robertson and Wride (1998). The
    # audit's figures (section 8) took Robertson 2009's Ic: the test computes
    # the printed equation with the stepped Ic, and bounds the audit's figure.
    for inputs, audit in ((EXAMPLE_A, 172.39), (EXAMPLE_B, 117.96)):
        state = example(*inputs)
        ic = stepped_ic_of_qt(state)
        equation = 2.27 * state.qt_kpa**0.412 * ic**0.989 * state.depth_m**0.033

        vs = cone_correlations.andrus_2007_holocene(state)

        assert vs == pytest.approx(equation, rel=1e-9)
        assert vs[-1] == pytest.approx(audit, rel=5e-3)


def test_andrus_2007_pleistocene() -> None:
    # Audit section 4: Andrus et al. (2007) eq. 7, 2.62 qt^0.395 Ic^0.912
    # D^0.124 SF, with the Pleistocene SF of 1.12 (Table 2); the audit's
    # figures took Robertson 2009's Ic, as in the Holocene test.
    for inputs, audit in ((EXAMPLE_A, 215.41), (EXAMPLE_B, 151.25)):
        state = example(*inputs)
        ic = stepped_ic_of_qt(state)
        equation = 2.62 * state.qt_kpa**0.395 * ic**0.912 * state.depth_m**0.124 * 1.12

        vs = cone_correlations.andrus_2007_pleistocene(state)

        assert vs == pytest.approx(equation, rel=1e-9)
        assert vs[-1] == pytest.approx(audit, rel=5e-3)


def test_andrus_2007_tertiary_cooper_marl() -> None:
    # Audit sections 5 and 8: Andrus et al. (2007) eq. 9, 13.0 qt^0.382
    # D^0.099. It takes no Ic, so the audit's figures are the printed
    # equation's own.
    for inputs, published in ((EXAMPLE_A, 481.03), (EXAMPLE_B, 227.74)):
        state = example(*inputs)
        equation = 13.0 * state.qt_kpa**0.382 * state.depth_m**0.099

        vs = cone_correlations.andrus_2007_tertiary_cooper_marl(state)

        assert vs == pytest.approx(equation, rel=1e-9)
        assert vs[-1] == printed(published)


def test_robertson_2009() -> None:
    # Audit sections 6 and 8, column "published": Robertson (2009) eq. [9]
    # with [8] and [11], (10^(0.55 Ic + 1.68) Qtn)^0.5 (s'v/pa)^0.25.
    for inputs, published in ((EXAMPLE_A, 191.93), (EXAMPLE_B, 136.17)):
        vs = cone_correlations.robertson_2009(example(*inputs))

        assert vs[-1] == printed(published)


def test_robertson_2009_has_no_limit_near_the_surface() -> None:
    # Audit sections 6 and 11, example C: at 2 m (pa/s'v)^n is above 1.7,
    # which Robertson (2009) does not limit; eq. [9] gives 173.45 where the
    # old code, with the limit, gave 167.95.
    vs = cone_correlations.robertson_2009(example(*EXAMPLE_C))

    assert vs[-1] == printed(173.45)


def test_hegazy_mayne_2006() -> None:
    # Audit section 7, column "published": Hegazy and Mayne (2006) eq. 6,
    # 0.0831 qc1N (s'v/pa)^0.25 exp(1.786 Ic), with qc1N and Ic of eq. 2a to
    # 4 from qc, and the limit of 1.7 of Youd and Idriss (2001, p. 301),
    # which binds in C only.
    for inputs, published in (
        (EXAMPLE_A, 181.24),
        (EXAMPLE_B, 156.22),
        (EXAMPLE_C, 163.39),
        (EXAMPLE_D, 176.76),
    ):
        vs = cone_correlations.hegazy_mayne_2006(example(*inputs))

        assert vs[-1] == printed(published)


def test_every_correlation_is_nan_not_an_error_where_it_cannot_be_computed() -> None:
    # Five readings of example A's sand below the water: as they are, fs of
    # 0, qc of 0 (with u2 0, so qt is 0 too), no u2, as they are.
    depth = np.array([2.0, 2.5, 3.0, 3.5, 4.0])
    qc = np.array([8.0, 8.0, 0.0, 8.0, 8.0])
    fs = np.array([0.05, 0.0, 0.05, 0.05, 0.05])
    u2 = np.array([0.05, 0.05, 0.0, math.nan, 0.05])
    state = cone.cone_state(depth, qc, fs, u2, net_area_ratio=0.8, water_depth_m=1.0)
    with_no_u2 = cone.cone_state(
        **uniform_sounding(8.0, 0.05, math.nan, 6.0),
        net_area_ratio=0.8,
        water_depth_m=1.0,
    )
    nothing = np.array([math.nan])
    with no_warning():
        empty = cone.cone_state(
            nothing, nothing, nothing, nothing, net_area_ratio=0.8, water_depth_m=1.0
        )
        found = {
            name: correlation(state)
            for name, correlation in cone_correlations.CONE_CORRELATIONS.items()
        }
        found_with_no_u2 = {
            name: correlation(with_no_u2)
            for name, correlation in cone_correlations.CONE_CORRELATIONS.items()
        }
        found_of_nothing = {
            name: correlation(empty)
            for name, correlation in cone_correlations.CONE_CORRELATIONS.items()
        }

    # Which readings have a value: the tertiary equation takes no fs, McGann
    # 2015 and Hegazy and Mayne take qc and no qt.
    has_value = {
        "mcgann_2015": [True, False, False, True, True],
        "mcgann_2018": [True, False, False, False, True],
        "andrus_2007_holocene": [True, False, False, False, True],
        "andrus_2007_pleistocene": [True, False, False, False, True],
        "andrus_2007_tertiary_cooper_marl": [True, True, False, False, True],
        "robertson_2009": [True, False, False, False, True],
        "hegazy_mayne_2006": [True, False, False, True, True],
    }
    assert list(found) == list(found_with_no_u2) == list(found_of_nothing) == NAMES
    for name, vs in found.items():
        assert vs.shape == (5,)
        assert np.isfinite(vs).tolist() == has_value[name], name
        assert (vs[np.isfinite(vs)] > 0).all(), name
    # With no u2 anywhere, the correlations of qt have no value at all.
    for name, vs in found_with_no_u2.items():
        assert vs.shape == (12,)
        if name in ("mcgann_2015", "hegazy_mayne_2006"):
            assert np.isfinite(vs).all(), name
        else:
            assert np.isnan(vs).all(), name
    for vs in found_of_nothing.values():
        assert vs.shape == (0,)


def test_the_table_of_correlations() -> None:
    table = cone_correlations.CONE_CORRELATIONS

    assert list(table) == NAMES
    for name, correlation in table.items():
        assert correlation is getattr(cone_correlations, name)
    assert cone_correlations.NEEDS_PORE_PRESSURE == frozenset(NAMES) - {"mcgann_2015"}
    with pytest.raises(TypeError):
        table["mcgann_2015"] = cone_correlations.mcgann_2018  # ty: ignore[invalid-assignment]
