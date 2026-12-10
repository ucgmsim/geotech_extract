"""What the CPT correlations of Vs need of one sounding.

The readings are taken in once, in MPa as the database holds them, by
``cone_state``, which works out the corrected cone resistance, the unit
weight of the soil, the vertical stresses and the pore pressure of each
reading kept. ``readings_kept`` says which readings are kept: those above a
sounding's predrill depth are left out. Two normalisations of the cone
resistance follow, each with its soil behaviour type index: Robertson's
(2009), and the stepped one of Robertson and Wride (1998) that Hegazy and
Mayne (2006) take. Every stress and resistance here is in kPa.

Where it sits in a run: in ``gex vs30``, ``estimate.estimates_of_a_sounding``
calls :func:`readings_kept` and :func:`cone_state` for each sounding. The
correlations of ``cone_correlations.py`` take the :class:`ConeState` and the
two normalisations. ``spt.py`` takes ``WATER_UNIT_WEIGHT_KN_PER_M3`` from
here.

When you would change it: when a correlation needs another quantity of a
sounding, or the rule of the readings kept changes (docs/methods/vs30.md,
rule 6).

Be careful: every CPT estimate rests on what this module gives.
``tests/vs30/test_cone.py`` pins worked examples; and
``tests/vs30/test_against_vs_calc.py`` compares the results with the old
code, ``vs_calc``, where the environment variable ``GEX_VS_CALC_DIR`` names
its folder.
"""

import math
from dataclasses import dataclass

import numpy as np

ATMOSPHERIC_PRESSURE_KPA = 100.0
WATER_UNIT_WEIGHT_KN_PER_M3 = 9.81

_KPA_PER_MPA = 1000.0
_MM_PER_M = 1000.0

# The unit weight of a reading for which the equation of Robertson and Cabal
# (2010) cannot be taken, and the least unit weight of any reading: both are
# the old code's own (vs_calc, CPT.py), not the paper's, and carried over with
# no reason recorded (docs/methods/vs30.md, section Decisions).
_DEFAULT_UNIT_WEIGHT_KN_PER_M3 = 1.9 * WATER_UNIT_WEIGHT_KN_PER_M3
_LEAST_UNIT_WEIGHT_KN_PER_M3 = 14.0

# Robertson (2009) gives n and Ic each in terms of the other. A reading has
# settled when its n moves by less than _N_TOLERANCE in a round; one that has
# not settled after _MAX_ROUNDS rounds has no value.
_N_TOLERANCE = 1e-10
_MAX_ROUNDS = 1000

# The Ic above which the stepped normalisation takes a soil as clay-like
# (Hegazy and Mayne 2006, p. 246; Youd and Idriss 2001, p. 302).
_CLAY_LIKE_IC = 2.6


@dataclass(frozen=True, eq=False)
class ConeState:
    """The quantities of a sounding's readings that the correlations need.

    One row a reading kept, in order of depth. The arrays are all of one
    length and read-only. Two states are equal only if they are the same
    object. The estimate of a sounding
    (``estimate.estimates_of_a_sounding``) counts the readings it leaves
    out itself, those above its predrill depth among them, and gives
    ``cone_state`` only the readings it keeps.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading, above 0 and increasing.
    qc_kpa : np.ndarray
        The cone resistance.
    fs_kpa : np.ndarray
        The sleeve friction; not-a-number where the reading has none.
    u2_kpa : np.ndarray
        The pore pressure behind the cone; not-a-number where the reading has
        none.
    qt_kpa : np.ndarray
        The cone resistance corrected for the pore pressure; not-a-number
        where ``u2_kpa`` is.
    unit_weight_kn_per_m3 : np.ndarray
        The unit weight of the soil at the reading.
    total_stress_kpa : np.ndarray
        The total vertical stress.
    pore_pressure_kpa : np.ndarray
        The hydrostatic pore pressure; 0 above the water.
    effective_stress_kpa : np.ndarray
        The effective vertical stress.
    readings_with_default_unit_weight : int
        How many of the readings kept were given the default unit weight
        (1.9 times that of water) because the equation of Robertson and
        Cabal (2010) could not be taken: no fs, or qc, fs or the resistance
        used not above 0. A reading raised to the floor of 14 kN/m3 is not
        counted.
    readings_without_pore_pressure : int
        How many of the readings kept have no u2, and so no qt.
    """

    depth_m: np.ndarray
    qc_kpa: np.ndarray
    fs_kpa: np.ndarray
    u2_kpa: np.ndarray
    qt_kpa: np.ndarray
    unit_weight_kn_per_m3: np.ndarray
    total_stress_kpa: np.ndarray
    pore_pressure_kpa: np.ndarray
    effective_stress_kpa: np.ndarray
    readings_with_default_unit_weight: int
    readings_without_pore_pressure: int


def readings_kept(
    depth_m: np.ndarray,
    qc_mpa: np.ndarray,
    *,
    predrill_depth_m: float | None = None,
) -> np.ndarray:
    """Give which readings of a trace are kept, in order of depth.

    A reading is kept if its depth is a finite number above 0 and its qc a
    finite number; its fs and its u2 may be missing (the last centimetres of
    a trace usually have no fs, the sleeve lying behind the tip). Where the
    sounding's predrill depth is a finite number above 0, a reading at a
    depth less than it is not kept; a reading at it is. The two are compared
    to the nearest millimetre, each in metres times 1000 rounded to a whole
    number, so that a reading stored a hair above the predrill depth
    (1.599999 m for 1.6 m) is at it; the reading keeps the depth it is
    given. Of the readings at one depth, the first given is kept. This is
    the rule of ``cone_state``, which is given no predrill depth: a
    sounding's readings above its own are left out by this rule before
    ``cone_state`` is given the rest.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading of the trace.
    qc_mpa : np.ndarray
        The cone resistance of each reading.
    predrill_depth_m : float | None, optional
        The depth to which the ground was drilled out before the sounding;
        None, 0, a depth below 0 or one that is not a finite number leaves
        no reading out. One above 0 that rounds to 0 mm leaves out none
        above 0.

    Returns
    -------
    np.ndarray
        The positions of the readings kept among those given, in order of
        depth.

    Raises
    ------
    ValueError
        If the two are not arrays of one dimension and one length.
    """
    given_depth_m = np.asarray(depth_m, dtype=float)
    given_qc_mpa = np.asarray(qc_mpa, dtype=float)
    if given_depth_m.ndim != 1 or given_qc_mpa.shape != given_depth_m.shape:
        raise ValueError(
            "The depths and the qc of a trace must be arrays of one dimension and "
            f"one length; they have the shapes {given_depth_m.shape} and "
            f"{given_qc_mpa.shape}."
        )
    usable = np.isfinite(given_depth_m) & np.isfinite(given_qc_mpa)
    usable[usable] = given_depth_m[usable] > 0
    if (
        predrill_depth_m is not None
        and math.isfinite(predrill_depth_m)
        and predrill_depth_m > 0
    ):
        usable[usable] = _whole_millimetres(given_depth_m[usable]) >= (
            _whole_millimetres(predrill_depth_m)
        )
    candidates = np.flatnonzero(usable)
    # A stable sort keeps the readings of one depth in the order given, so
    # the first of them comes first.
    in_order = candidates[np.argsort(given_depth_m[candidates], kind="stable")]
    first_of_its_depth = np.ones(in_order.size, dtype=bool)
    first_of_its_depth[1:] = given_depth_m[in_order[1:]] != given_depth_m[in_order[:-1]]
    return in_order[first_of_its_depth]


def _whole_millimetres(depth_m: np.ndarray | float) -> np.ndarray:
    """Give a depth in metres as a whole number of millimetres, the nearest.

    Parameters
    ----------
    depth_m : np.ndarray | float
        The depth, or depths, in metres.

    Returns
    -------
    np.ndarray
        Each depth in metres times 1000, rounded to a whole number.
    """
    return np.rint(np.asarray(depth_m, dtype=float) * _MM_PER_M)


def cone_state(
    depth_m: np.ndarray,
    qc_mpa: np.ndarray,
    fs_mpa: np.ndarray,
    u2_mpa: np.ndarray,
    *,
    net_area_ratio: float,
    water_depth_m: float,
) -> ConeState:
    """Work out what the correlations need of a sounding's readings.

    The readings kept are those of ``readings_kept`` (a depth above 0 and a
    qc that are numbers; the first of a depth that repeats), put in order of
    depth. An fs or a u2 that is not a finite number is none.

    The corrected cone resistance is ``qc + u2 (1 - a)``. The unit weight is
    Robertson and Cabal's (2010) as the old code takes it, from qt, or from
    qc where the reading has no u2; 1.9 times the unit weight of water where
    the equation cannot be taken (no fs, or a resistance or an fs of 0 or
    less), each such reading counted, and never less than 14 kN/m3. The total stress is
    summed as the old code sums it: the first reading's unit weight from the
    surface to its depth, and each later reading's over the step from the
    reading above. The pore pressure is hydrostatic below the water, the
    first reading included, and 0 above it. Water standing above the ground
    is not modelled.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading of the trace.
    qc_mpa : np.ndarray
        The cone resistance of each reading.
    fs_mpa : np.ndarray
        The sleeve friction of each reading.
    u2_mpa : np.ndarray
        The pore pressure behind the cone of each reading; not-a-number
        where there is none.
    net_area_ratio : float
        The net area ratio of the cone: above 0 and at most 1.
    water_depth_m : float
        The depth of the water table below the surface: 0 or more.

    Returns
    -------
    ConeState
        The readings kept and their quantities.

    Raises
    ------
    ValueError
        If the four arrays are not of one dimension and one length, if the
        net area ratio is not above 0 and at most 1, or if the depth of the
        water is not a finite number or is below 0.
    """
    arrays = [
        np.asarray(values, dtype=float) for values in (depth_m, qc_mpa, fs_mpa, u2_mpa)
    ]
    if any(values.ndim != 1 for values in arrays):
        raise ValueError("The readings of a sounding must be arrays of one dimension.")
    if len({values.size for values in arrays}) != 1:
        raise ValueError(
            "depth, qc, fs and u2 must have one length; they have "
            f"{', '.join(str(values.size) for values in arrays)}."
        )
    if not 0 < net_area_ratio <= 1:
        raise ValueError(
            f"The net area ratio must be above 0 and at most 1, not {net_area_ratio}."
        )
    if not math.isfinite(water_depth_m):
        raise ValueError(
            f"The depth of the water must be a finite number, not {water_depth_m}."
        )
    if water_depth_m < 0:
        raise ValueError(
            "A depth of the water below 0 is not modelled (water standing above "
            f"the ground); the depth given is {water_depth_m} m."
        )
    given_depth_m, given_qc_mpa, given_fs_mpa, given_u2_mpa = arrays

    kept = readings_kept(given_depth_m, given_qc_mpa)

    kept_depth_m = given_depth_m[kept]
    qc_kpa = given_qc_mpa[kept] * _KPA_PER_MPA
    kept_fs_mpa = given_fs_mpa[kept]
    fs_kpa = np.full(kept.size, np.nan)
    has_fs = np.isfinite(kept_fs_mpa)
    fs_kpa[has_fs] = kept_fs_mpa[has_fs] * _KPA_PER_MPA
    kept_u2_mpa = given_u2_mpa[kept]
    u2_kpa = np.full(kept.size, np.nan)
    has_u2 = np.isfinite(kept_u2_mpa)
    u2_kpa[has_u2] = kept_u2_mpa[has_u2] * _KPA_PER_MPA
    # Wair et al. (2012), eq. 5.1.
    qt_kpa = qc_kpa + u2_kpa * (1 - net_area_ratio)
    unit_weight_kn_per_m3, from_equation = _unit_weight_kn_per_m3(
        qc_kpa, fs_kpa, qt_kpa
    )
    total_stress_kpa = np.cumsum(
        unit_weight_kn_per_m3 * np.diff(kept_depth_m, prepend=0.0)
    )
    below_water = kept_depth_m > water_depth_m
    pore_pressure_kpa = np.zeros(kept.size)
    pore_pressure_kpa[below_water] = WATER_UNIT_WEIGHT_KN_PER_M3 * (
        kept_depth_m[below_water] - water_depth_m
    )
    effective_stress_kpa = total_stress_kpa - pore_pressure_kpa

    columns = (
        kept_depth_m,
        qc_kpa,
        fs_kpa,
        u2_kpa,
        qt_kpa,
        unit_weight_kn_per_m3,
        total_stress_kpa,
        pore_pressure_kpa,
        effective_stress_kpa,
    )
    for values in columns:
        values.setflags(write=False)
    return ConeState(
        *columns,
        readings_with_default_unit_weight=int(np.count_nonzero(~from_equation)),
        readings_without_pore_pressure=int(np.count_nonzero(~has_u2)),
    )


def robertson_2009_normalisation(state: ConeState) -> tuple[np.ndarray, np.ndarray]:
    """Normalise the cone resistance as Robertson (2009) does.

    ``Qtn = ((qt - sv)/pa) (pa/s'v)^n`` (eq. [6]), with ``n = 0.381 Ic +
    0.05 (s'v/pa) - 0.15`` and at most 1 (eq. [7]), ``Ic = ((3.47 - log
    Qtn)^2 + (log Fr + 1.22)^2)^0.5`` (eq. [5], with Qtn), and ``Fr = fs /
    (qt - sv) 100`` (eq. [2]). n and Ic are found together from n = 1, each
    reading by itself: its n is iterated until it moves by less than 1e-10
    in a round, for at most 1,000 rounds, so that a reading's values do not
    depend on the other readings given. There is no limit on
    ``(pa/s'v)^n``: Robertson (2009) puts none. The earlier code's limit of
    1.7 is Youd and Idriss's (2001, p. 301), for their procedure of
    liquefaction; this package keeps it only at the later steps of the
    stepped normalisation.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        Qtn and Ic of each reading. Not-a-number where the reading has no qt,
        where ``qt - sv``, Fr or the effective stress is not above 0, and
        where n has not settled.
    """
    pa = ATMOSPHERIC_PRESSURE_KPA
    net_kpa = state.qt_kpa - state.total_stress_kpa
    friction_ratio_percent = _percent_of(state.fs_kpa, net_kpa)
    effective_kpa = state.effective_stress_kpa
    usable = (net_kpa > 0) & (friction_ratio_percent > 0) & (effective_kpa > 0)

    net_over_pa = net_kpa[usable] / pa
    pa_over_effective = pa / effective_kpa[usable]
    friction_term = (np.log10(friction_ratio_percent[usable]) + 1.22) ** 2
    stress_term = 0.05 * effective_kpa[usable] / pa - 0.15

    def qtn_and_ic(n: np.ndarray, which: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Give Qtn (eq. [6]) and Ic (eq. [5]) of some readings for their n.

        Parameters
        ----------
        n : np.ndarray
            The exponent of each of those readings.
        which : np.ndarray
            The positions of those readings among the usable ones.

        Returns
        -------
        tuple[np.ndarray, np.ndarray]
            Qtn and Ic.
        """
        qtn = net_over_pa[which] * pa_over_effective[which] ** n
        return qtn, np.sqrt((3.47 - np.log10(qtn)) ** 2 + friction_term[which])

    n = np.ones(net_over_pa.size)
    settled = np.zeros(n.size, dtype=bool)
    # A reading leaves the iteration as soon as its own n has settled.
    moving = np.arange(n.size)
    for _ in range(_MAX_ROUNDS):
        if moving.size == 0:
            break
        _, ic = qtn_and_ic(n[moving], moving)
        next_n = np.minimum(0.381 * ic + stress_term[moving], 1.0)
        now_settled = np.abs(next_n - n[moving]) < _N_TOLERANCE
        n[moving] = next_n
        settled[moving[now_settled]] = True
        moving = moving[~now_settled]
    qtn, ic = qtn_and_ic(n, np.arange(n.size))
    return _spread(qtn, usable, settled), _spread(ic, usable, settled)


def stepped_normalisation(
    state: ConeState,
    *,
    resistance_kpa: np.ndarray,
    middle_exponent: float = 0.75,
    limit: float = 1.7,
) -> tuple[np.ndarray, np.ndarray]:
    """Normalise a cone resistance in steps, as Hegazy and Mayne (2006) do.

    The steps are Hegazy and Mayne's eq. 2a to 4, which they take from
    Robertson and Wride (1998) through Youd and Idriss (2001); unlike Youd
    and Idriss's own second step (p. 302), their eq. 3 does not subtract the
    total stress. With q the resistance given, first ``Q = (q - sv)/s'v``
    (n = 1) and ``F = fs / (q - sv) 100``, and ``Ic = ((3.47 - log Q)^2 +
    (log F + 1.22)^2)^0.5``; where Ic is above 2.6 the soil is clay-like
    and Q stands. Elsewhere ``q1N = (q/pa) min((pa/s'v)^0.5, limit)`` and Ic
    again with it; where that Ic is above 2.6, ``q1N = (q/pa)
    min((pa/s'v)^m, limit)`` with m the middle exponent, and Ic again. An
    Ic of exactly 2.6 is not above 2.6: at the first step it goes on to the
    second, and at the second it stands.

    The first step is as Hegazy and Mayne's eq. 2c and Youd and Idriss's
    eq. 17 (p. 302) print it, without a limit. The limit of 1.7 is the one
    Youd and Idriss state for CQ = ``(pa/s'v)^n`` of qc1N (eq. 12 and 13,
    p. 301), which the second and third steps compute. The first step's Q
    has no bound as the effective stress goes to 0, so a reading within a
    centimetre or so of the surface can get a q1N of 1e5 and more; the
    caller meets that by bounding the velocities it accepts.

    Parameters
    ----------
    state : ConeState
        The sounding's readings and their quantities.
    resistance_kpa : np.ndarray
        The resistance to normalise, one value a reading of the state: qc
        for Hegazy and Mayne.
    middle_exponent : float, optional
        The exponent of the third step, from 0.5 to 1: 0.75 in Hegazy and
        Mayne (2006), 0.7 in Youd and Idriss (2001).
    limit : float, optional
        The largest value of ``(pa/s'v)^n`` in the second and the third
        step, finite and at least 1: 1.7 in Youd and Idriss (2001, p. 301).

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        The q1N and the Ic of each reading. Not-a-number where an argument
        of a logarithm would not be above 0.

    Raises
    ------
    ValueError
        If the resistance is not of the state's shape, the middle exponent
        is not from 0.5 to 1, or the limit is not finite and at least 1.
    """
    q_kpa = np.asarray(resistance_kpa, dtype=float)
    if q_kpa.shape != state.depth_m.shape:
        raise ValueError(
            f"The resistance has the shape {q_kpa.shape}; the sounding's "
            f"readings have the shape {state.depth_m.shape}: they must have one length."
        )
    if not 0.5 <= middle_exponent <= 1:
        raise ValueError(
            f"The middle exponent must be from 0.5 to 1, not {middle_exponent}."
        )
    if not (math.isfinite(limit) and limit >= 1):
        raise ValueError(
            f"The limit must be a finite number of at least 1, not {limit}."
        )
    pa = ATMOSPHERIC_PRESSURE_KPA
    net_kpa = q_kpa - state.total_stress_kpa
    friction_ratio_percent = _percent_of(state.fs_kpa, net_kpa)
    effective_kpa = state.effective_stress_kpa
    usable = (
        (q_kpa > 0) & (net_kpa > 0) & (friction_ratio_percent > 0) & (effective_kpa > 0)
    )

    q_over_pa = q_kpa[usable] / pa
    pa_over_effective = pa / effective_kpa[usable]
    friction_term = (np.log10(friction_ratio_percent[usable]) + 1.22) ** 2

    def index(normalised: np.ndarray) -> np.ndarray:
        """Give Ic (Hegazy and Mayne eq. 2a) for a normalised resistance.

        Parameters
        ----------
        normalised : np.ndarray
            The normalised resistance of each reading, above 0.

        Returns
        -------
        np.ndarray
            Ic.
        """
        return np.sqrt((3.47 - np.log10(normalised)) ** 2 + friction_term)

    # Eq. 2c (Youd and Idriss eq. 17): n = 1, the net resistance, no limit.
    q1n = net_kpa[usable] / effective_kpa[usable]
    ic = index(q1n)
    # Eq. 3: n = 0.5, where the soil is not clay-like.
    not_clay_like = ~(ic > _CLAY_LIKE_IC)
    q1n = np.where(
        not_clay_like, q_over_pa * np.minimum(pa_over_effective**0.5, limit), q1n
    )
    ic = np.where(not_clay_like, index(q1n), ic)
    # Eq. 4: the middle exponent, where n = 0.5 makes the soil clay-like.
    middle = not_clay_like & (ic > _CLAY_LIKE_IC)
    q1n = np.where(
        middle, q_over_pa * np.minimum(pa_over_effective**middle_exponent, limit), q1n
    )
    ic = np.where(middle, index(q1n), ic)
    every = np.ones(q1n.size, dtype=bool)
    return _spread(q1n, usable, every), _spread(ic, usable, every)


def _unit_weight_kn_per_m3(
    qc_kpa: np.ndarray, fs_kpa: np.ndarray, qt_kpa: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Give the unit weight of the soil at each reading.

    Robertson and Cabal (2010), as their Guide to Cone Penetration Testing
    (7th edition, 2022) prints it (p. 39) and the old code takes it
    (vs_calc, CPT.py): ``g/gw = 0.27 log Rf + 0.36 log(qt/pa) + 1.236``,
    ``Rf = fs/qt 100``, with a specific gravity of 2.65.

    Parameters
    ----------
    qc_kpa : np.ndarray
        The cone resistance.
    fs_kpa : np.ndarray
        The sleeve friction; not-a-number where there is none.
    qt_kpa : np.ndarray
        The corrected cone resistance; not-a-number where there is no u2, and
        qc is taken there.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        The unit weight, the old code's default where there is no fs or qc,
        fs or the resistance taken is not above 0, and never less than its
        floor; and whether each reading's unit weight was taken from the
        equation.
    """
    q_kpa = np.where(np.isnan(qt_kpa), qc_kpa, qt_kpa)
    computable = (qc_kpa > 0) & (fs_kpa > 0) & (q_kpa > 0)
    unit_weight_kn_per_m3 = np.full(qc_kpa.size, _DEFAULT_UNIT_WEIGHT_KN_PER_M3)
    q_taken_kpa = q_kpa[computable]
    friction_ratio_percent = fs_kpa[computable] / q_taken_kpa * 100
    unit_weight_kn_per_m3[computable] = (
        0.27 * np.log10(friction_ratio_percent)
        + 0.36 * np.log10(q_taken_kpa / ATMOSPHERIC_PRESSURE_KPA)
        + 1.236
    ) * WATER_UNIT_WEIGHT_KN_PER_M3
    floored = np.maximum(unit_weight_kn_per_m3, _LEAST_UNIT_WEIGHT_KN_PER_M3)
    return floored, computable


def _percent_of(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    """Give one array as a percentage of another, where the other is above 0.

    Parameters
    ----------
    numerator : np.ndarray
        The part.
    denominator : np.ndarray
        The whole.

    Returns
    -------
    np.ndarray
        ``numerator / denominator 100``; not-a-number where the denominator
        is not above 0.
    """
    percent = np.full(denominator.size, np.nan)
    above_zero = denominator > 0
    percent[above_zero] = numerator[above_zero] / denominator[above_zero] * 100
    return percent


def _spread(values: np.ndarray, usable: np.ndarray, settled: np.ndarray) -> np.ndarray:
    """Put the values of the usable readings back among all the readings.

    Parameters
    ----------
    values : np.ndarray
        One value a usable reading.
    usable : np.ndarray
        Which readings are usable, one flag a reading.
    settled : np.ndarray
        Which of the usable readings have a value, one flag a usable reading.

    Returns
    -------
    np.ndarray
        One value a reading; not-a-number for a reading that is not usable
        or has not settled.
    """
    spread = np.full(usable.size, np.nan)
    spread[np.flatnonzero(usable)[settled]] = values[settled]
    return spread
