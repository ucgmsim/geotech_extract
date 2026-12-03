"""The seven CPT correlations of Vs, each as its paper prints it.

Each takes the quantities of a sounding (``cone.ConeState``) and gives the
shear-wave velocity, in m/s, at every reading: not-a-number where an input it
needs is missing or not above 0, never an error. Resistances and stresses are
in kPa and depths in metres, as the papers take them. The published form of
each, with its page and equation, was checked in the audit of the
correlations of ``vs_calc`` (3 December 2026, sections 1 to 7).
"""

from collections.abc import Callable, Mapping
from types import MappingProxyType

import numpy as np

from geotech_extract.vs30.cone import (
    ATMOSPHERIC_PRESSURE_KPA,
    ConeState,
    robertson_2009_normalisation,
    stepped_normalisation,
)

# The scaling factor of Andrus et al. (2007) eq. 7 for Pleistocene soils
# (their Table 2).
_ANDRUS_PLEISTOCENE_SCALING_FACTOR = 1.12


def mcgann_2015(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of McGann et al. (2015) for Christchurch.

    ``Vs = 18.4 qc^0.144 fs^0.0832 z^0.278``, with the raw qc and fs in kPa
    and z in m: McGann, Bradley, Cubrinovski, Taylor and Wotherspoon (2014),
    Research Report 2014-01, University of Canterbury, eq. 4.10, the
    authors' own report of McGann et al. (2015b). Their 2018 paper (eq. 1)
    prints the exponent of fs as 0.083.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc or fs is not above
        0.
    """
    return _power_law(
        18.4, (state.qc_kpa, 0.144), (state.fs_kpa, 0.0832), (state.depth_m, 0.278)
    )


def mcgann_2018(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of McGann et al. (2018) for loess.

    ``Vs = 103.6 qt^0.0074 fs^0.130 z^0.253``, with qt and fs in kPa and z in
    m: McGann, Bradley and Jeong (2018), J. Geotech. Geoenviron. Eng.
    144(9): 04018054, eq. 6, for the loess soils of Banks Peninsula.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qt (and so u2) is
        missing, or qt or fs is not above 0.
    """
    return _power_law(
        103.6, (state.qt_kpa, 0.0074), (state.fs_kpa, 0.130), (state.depth_m, 0.253)
    )


def andrus_2007_holocene(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for Holocene soils.

    ``Vs = 2.27 qt^0.412 Ic^0.989 D^0.033``, with qt in kPa and D in m:
    Andrus, Mohanan, Piratheepan, Ellis and Holzer (2007), 4th Int. Conf.
    Earthquake Geotechnical Engineering, Paper No. 1454, eq. 5 with the age
    scaling factor of 1 for Holocene soils. Ic is Robertson and Wride's
    (1998), as the paper takes it: the stepped normalisation of qt.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qt is missing or not
        above 0, or Ic cannot be computed.
    """
    return _power_law(
        2.27,
        (state.qt_kpa, 0.412),
        (_andrus_ic(state), 0.989),
        (state.depth_m, 0.033),
    )


def andrus_2007_pleistocene(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for Pleistocene soils.

    ``Vs = 2.62 qt^0.395 Ic^0.912 D^0.124 SF``, with qt in kPa, D in m and
    the scaling factor SF of 1.12 for Pleistocene soils: Andrus et al.
    (2007) eq. 7 and Table 2. Eq. 7 is the fit to the Holocene and the
    Pleistocene data together, which the paper prefers for Pleistocene
    deposits. Ic as in ``andrus_2007_holocene``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qt is missing or not
        above 0, or Ic cannot be computed.
    """
    return _power_law(
        2.62 * _ANDRUS_PLEISTOCENE_SCALING_FACTOR,
        (state.qt_kpa, 0.395),
        (_andrus_ic(state), 0.912),
        (state.depth_m, 0.124),
    )


def andrus_2007_tertiary_cooper_marl(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for the Cooper Marl.

    ``Vs = 13.0 qt^0.382 D^0.099``, with qt in kPa and D in m: Andrus et al.
    (2007) eq. 9, fitted to the Tertiary Cooper Marl of Charleston, South
    Carolina alone.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qt is missing or not
        above 0.
    """
    return _power_law(13.0, (state.qt_kpa, 0.382), (state.depth_m, 0.099))


def robertson_2009(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Robertson (2009).

    ``Vs = (10^(0.55 Ic + 1.68) Qtn)^0.5 (s'v/pa)^0.25``: Robertson (2009),
    Can. Geotech. J. 46, eq. [9] ``Vs1 = (avs Qtn)^0.5``, which the paper
    recommends, with eq. [8] ``Vs1 = Vs (pa/s'v)^0.25`` and eq. [11] ``avs =
    10^(0.55 Ic + 1.68)``. Qtn and Ic are the paper's own, with no limit on
    ``(pa/s'v)^n``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where Qtn or Ic cannot be
        computed.
    """
    qtn, ic = robertson_2009_normalisation(state)
    effective_kpa = state.effective_stress_kpa
    usable = (qtn > 0) & np.isfinite(ic) & (effective_kpa > 0)
    cone_factor = 10 ** (0.55 * ic[usable] + 1.68)
    stress_ratio = effective_kpa[usable] / ATMOSPHERIC_PRESSURE_KPA
    return _spread(usable, (cone_factor * qtn[usable]) ** 0.5 * stress_ratio**0.25)


def hegazy_mayne_2006(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Hegazy and Mayne (2006).

    ``Vs = 0.0831 qc1N (s'v/pa)^0.25 exp(1.786 Ic)``: Hegazy and Mayne
    (2006), ASCE GSP 149, eq. 6, with qc1N and Ic by their eq. 2a to 4 from
    qc (``cone.stepped_normalisation``, with their middle exponent of 0.75,
    and the limit of 1.7 on ``(pa/s'v)^n`` of Youd and Idriss (2001), whom
    they follow).

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc1N or Ic cannot be
        computed.
    """
    q1n, ic = stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    effective_kpa = state.effective_stress_kpa
    usable = (q1n > 0) & np.isfinite(ic) & (effective_kpa > 0)
    stress_ratio = effective_kpa[usable] / ATMOSPHERIC_PRESSURE_KPA
    return _spread(
        usable, 0.0831 * q1n[usable] * stress_ratio**0.25 * np.exp(1.786 * ic[usable])
    )


CONE_CORRELATIONS: Mapping[str, Callable[[ConeState], np.ndarray]] = MappingProxyType(
    {
        "mcgann_2015": mcgann_2015,
        "mcgann_2018": mcgann_2018,
        "andrus_2007_holocene": andrus_2007_holocene,
        "andrus_2007_pleistocene": andrus_2007_pleistocene,
        "andrus_2007_tertiary_cooper_marl": andrus_2007_tertiary_cooper_marl,
        "robertson_2009": robertson_2009,
        "hegazy_mayne_2006": hegazy_mayne_2006,
    }
)
"""The CPT correlations by name, in the order of the estimates."""

NEEDS_PORE_PRESSURE: frozenset[str] = frozenset(CONE_CORRELATIONS) - {"mcgann_2015"}
"""The correlations that a sounding with no u2 at any reading does not get."""


def _andrus_ic(state: ConeState) -> np.ndarray:
    """Give the Ic that Andrus et al. (2007) take.

    Robertson and Wride's (1998), as the paper says: the stepped
    normalisation of qt, with the middle exponent of 0.75 and the limit of
    1.7 of ``cone.stepped_normalisation``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Ic at each reading; not-a-number where it cannot be computed.
    """
    return stepped_normalisation(state, resistance_kpa=state.qt_kpa)[1]


def _power_law(coefficient: float, *factors: tuple[np.ndarray, float]) -> np.ndarray:
    """Give ``coefficient x1^e1 x2^e2 ...`` at each reading.

    Parameters
    ----------
    coefficient : float
        The constant factor.
    *factors : tuple[np.ndarray, float]
        Each variable, one value a reading, with its exponent.

    Returns
    -------
    np.ndarray
        The product at each reading; not-a-number where a variable is not a
        number above 0.
    """
    usable = np.ones(factors[0][0].size, dtype=bool)
    for values, _ in factors:
        usable &= values > 0
    product = np.full(np.count_nonzero(usable), coefficient)
    for values, exponent in factors:
        product *= values[usable] ** exponent
    return _spread(usable, product)


def _spread(usable: np.ndarray, vs_m_per_s: np.ndarray) -> np.ndarray:
    """Put the Vs of the usable readings among all the readings.

    Parameters
    ----------
    usable : np.ndarray
        Which readings have a Vs, one flag a reading.
    vs_m_per_s : np.ndarray
        The Vs of each usable reading.

    Returns
    -------
    np.ndarray
        Vs at each reading; not-a-number where the reading is not usable.
    """
    spread = np.full(usable.size, np.nan)
    spread[usable] = vs_m_per_s
    return spread
