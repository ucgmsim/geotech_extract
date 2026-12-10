"""The seven CPT correlations of Vs, each in the form that its authors published.

Each takes the quantities of a sounding (``cone.ConeState``) and gives the
shear-wave velocity, in m/s, at every reading: not-a-number where an input it
needs is missing or not above 0, never an error. A reading whose qc is not
above 0 has no value in any of them, whatever qt its pore pressure would
make: a cone resistance of 0 or less is no measurement. The correlations
printed with qt take qc where a reading has no u2, and so no qt, as their
papers did; Robertson (2009) alone does not (``NEEDS_PORE_PRESSURE``).
Resistances and stresses are in kPa and depths in metres, as their authors
take them. The published form of each, with its page and equation, was
checked when the step was written (docs/methods/vs30.md, rule 1): against
its paper, or, for McGann et al. (2015), against its authors' report
(``methods.METHODS``).

Where it sits in a run: in ``gex vs30``,
``estimate.estimates_of_a_sounding`` gives the ``cone.ConeState`` of a
sounding to each function of ``CONE_CORRELATIONS``, in that order. Where
readings of the sounding are kept and no reading kept has a u2, a
correlation of ``NEEDS_PORE_PRESSURE`` is not called: its estimates are
``not eligible``. ``shape.py`` and ``store.py`` take the names from
``CONE_CORRELATIONS``.

When you would change it: when a CPT correlation is added, or a form is
found to differ from what its authors published. A new correlation needs
its row in ``methods.METHODS`` too.

Be careful: the names of ``CONE_CORRELATIONS`` are stored, as the
``vs_method`` of every estimate of a sounding.
``tests/vs30/test_cone_correlations.py`` pins the value of each correlation
on worked examples.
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
    144(9): 04018054, eq. 6, for the loess soils of Banks Peninsula. Where a
    reading has no u2, and so no qt, qc is taken: the authors found that
    using qc or qt made a negligible difference to the model (p.
    04018054-6).

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc, the resistance
        taken or fs is not above 0.
    """
    return _power_law(
        103.6,
        (_cone_resistance_kpa(state), 0.0074),
        (state.fs_kpa, 0.130),
        (state.depth_m, 0.253),
    )


def andrus_2007_holocene(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for Holocene soils.

    ``Vs = 2.27 qt^0.412 Ic^0.989 D^0.033``, with qt in kPa and D in m:
    Andrus, Mohanan, Piratheepan, Ellis and Holzer (2007), 4th Int. Conf.
    Earthquake Geotechnical Engineering, Paper No. 1454, eq. 5 with the age
    scaling factor of 1 for Holocene soils. The paper prints the exponent of
    Ic as 0.989 in eq. 5 and as 0.980 in its sentence on the confidence
    interval; the equation's 0.989 is taken.

    The paper corrects qt for the pore pressure where the cone is a
    piezocone, and took qc for qt in its 53 pairs from other cones (p. 3):
    so qc is taken where a reading has no u2, and so no qt.

    Ic is by the procedure of Robertson and Wride (1998), which the paper
    cites, as Youd and Idriss (2001, p. 301-302) and Hegazy and Mayne (2006,
    eq. 2a to 4) give it (``cone.stepped_normalisation``), of the same
    resistance; the 1998 paper itself was not seen. Its middle exponent of
    0.75 is Hegazy and Mayne's print (Youd and Idriss print 0.7), and its
    limit of 1.7 on ``(pa/s'v)^n`` is Youd and Idriss's (eq. 13).

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc or the resistance
        taken is not above 0, or Ic cannot be computed.
    """
    resistance_kpa = _cone_resistance_kpa(state)
    return _power_law(
        2.27,
        (resistance_kpa, 0.412),
        (_andrus_ic(state, resistance_kpa), 0.989),
        (state.depth_m, 0.033),
    )


def andrus_2007_pleistocene(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for Pleistocene soils.

    ``Vs = 2.62 qt^0.395 Ic^0.912 D^0.124 SF``, with qt in kPa, D in m and
    the scaling factor SF of 1.12 for Pleistocene soils: Andrus et al.
    (2007) eq. 7 and Table 2. Eq. 7 is the fit to the Holocene and the
    Pleistocene data together, which the paper prefers for Pleistocene
    deposits. qt, or qc where a reading has no u2, and Ic as in
    ``andrus_2007_holocene``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc or the resistance
        taken is not above 0, or Ic cannot be computed.
    """
    resistance_kpa = _cone_resistance_kpa(state)
    return _power_law(
        2.62 * _ANDRUS_PLEISTOCENE_SCALING_FACTOR,
        (resistance_kpa, 0.395),
        (_andrus_ic(state, resistance_kpa), 0.912),
        (state.depth_m, 0.124),
    )


def andrus_2007_tertiary_cooper_marl(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Andrus et al. (2007) for the Cooper Marl.

    ``Vs = 13.0 qt^0.382 D^0.099``, with qt in kPa and D in m: Andrus et al.
    (2007) eq. 9, fitted to the Tertiary Cooper Marl of Charleston, South
    Carolina alone. qt, or qc where a reading has no u2, as in
    ``andrus_2007_holocene``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc or the resistance
        taken is not above 0.
    """
    return _power_law(
        13.0, (_cone_resistance_kpa(state), 0.382), (state.depth_m, 0.099)
    )


def robertson_2009(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Robertson (2009).

    ``Vs = (10^(0.55 Ic + 1.68) Qtn)^0.5 (s'v/pa)^0.25``: Robertson (2009),
    Can. Geotech. J. 46, eq. [9] ``Vs1 = (avs Qtn)^0.5``, which the paper
    recommends, with eq. [8] ``Vs1 = Vs (pa/s'v)^0.25`` and eq. [11] ``avs =
    10^(0.55 Ic + 1.68)``. Qtn and Ic are the paper's own, of qt, with no
    limit on ``(pa/s'v)^n``.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc is not above 0,
        where the reading has no u2 and so no qt, and where Qtn or Ic cannot
        be computed.
    """
    qtn, ic = robertson_2009_normalisation(state)
    effective_kpa = state.effective_stress_kpa
    usable = (state.qc_kpa > 0) & (qtn > 0) & np.isfinite(ic) & (effective_kpa > 0)
    cone_factor = 10 ** (0.55 * ic[usable] + 1.68)
    stress_ratio = effective_kpa[usable] / ATMOSPHERIC_PRESSURE_KPA
    return _with_nan_elsewhere(
        usable, (cone_factor * qtn[usable]) ** 0.5 * stress_ratio**0.25
    )


def hegazy_mayne_2006(state: ConeState) -> np.ndarray:
    """Give Vs by the correlation of Hegazy and Mayne (2006).

    ``Vs = 0.0831 qc1N (s'v/pa)^0.25 exp(1.786 Ic)``: Hegazy and Mayne
    (2006), ASCE GSP 149, eq. 6, with qc1N and Ic by their eq. 2a to 4 from
    qc (``cone.stepped_normalisation``, with their middle exponent of 0.75,
    and the limit of 1.7 on ``(pa/s'v)^n`` of Youd and Idriss (2001), whom
    they follow). It takes no qt, and so needs no u2.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        Vs in m/s at each reading; not-a-number where qc is not above 0 and
        where qc1N or Ic cannot be computed.
    """
    q1n, ic = stepped_normalisation(state, resistance_kpa=state.qc_kpa)
    effective_kpa = state.effective_stress_kpa
    usable = (state.qc_kpa > 0) & (q1n > 0) & np.isfinite(ic) & (effective_kpa > 0)
    stress_ratio = effective_kpa[usable] / ATMOSPHERIC_PRESSURE_KPA
    return _with_nan_elsewhere(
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

NEEDS_PORE_PRESSURE: frozenset[str] = frozenset({"robertson_2009"})
"""The correlations that have no value at a reading with no u2.

Robertson (2009) alone: its Qtn is of qt (eq. [6]), and no qc is put in its
place, so a sounding with no u2 at any reading has no estimate from it. The
others have a value there: McGann (2015) and Hegazy and Mayne (2006) take qc
at every reading; McGann (2018) and Andrus et al. (2007) take qt where a
reading has it and qc where not, as their papers did (Andrus et al. 2007,
p. 3, took qc for qt in their pairs from cones that were not piezocones;
McGann et al. 2018, p. 04018054-6, found that qc or qt made a negligible
difference).
"""


def _cone_resistance_kpa(state: ConeState) -> np.ndarray:
    """Give the resistance the correlations printed with qt take.

    qt where the reading has it; qc where the reading has no u2, and so no
    qt (Andrus et al. 2007, p. 3; McGann et al. 2018, p. 04018054-6).

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    np.ndarray
        The resistance in kPa at each reading; not-a-number where qc is not
        above 0, whatever qt the pore pressure would make of it.
    """
    resistance_kpa = np.where(np.isfinite(state.qt_kpa), state.qt_kpa, state.qc_kpa)
    return np.where(state.qc_kpa > 0, resistance_kpa, np.nan)


def _andrus_ic(state: ConeState, resistance_kpa: np.ndarray) -> np.ndarray:
    """Give the Ic that Andrus et al. (2007) take, of the resistance given.

    The stepped normalisation with its defaults, a middle exponent of 0.75
    and a limit of 1.7; ``andrus_2007_holocene`` says where they come from.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.
    resistance_kpa : np.ndarray
        The resistance of each reading: qt, or qc where there is no qt.

    Returns
    -------
    np.ndarray
        Ic at each reading; not-a-number where it cannot be computed.
    """
    return stepped_normalisation(state, resistance_kpa=resistance_kpa)[1]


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
    return _with_nan_elsewhere(usable, product)


def _with_nan_elsewhere(usable: np.ndarray, vs_m_per_s: np.ndarray) -> np.ndarray:
    """Give the Vs of the usable readings in place, and NaN at the others.

    Parameters
    ----------
    usable : np.ndarray
        Which readings have a Vs, one flag a reading.
    vs_m_per_s : np.ndarray
        The Vs of each usable reading, in order.

    Returns
    -------
    np.ndarray
        Vs at each reading; not-a-number where the reading is not usable.
    """
    vs_at_every_reading = np.full(usable.size, np.nan)
    vs_at_every_reading[usable] = vs_m_per_s
    return vs_at_every_reading
