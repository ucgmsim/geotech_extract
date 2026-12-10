"""The two SPT correlations of Vs, each as its paper prints it.

Each takes one test: its blow count corrected to 60 % energy (N60), the
vertical effective stress at its depth in kPa, and its soil group (the values
of ``spt.BRANDENBERG_GROUP_OF`` and ``spt.KWAK_GROUP_OF``), and gives the
shear-wave velocity in m/s. Both are ``ln Vs = b0 + b1 ln N60 + b2 ln s'v``,
the form of Brandenberg et al. (2010), which Kwak et al. (2015), eq. 1 (p.
1922), took over: Brandenberg, Bellana and Shantz (2010), Soil Dynamics and
Earthquake Engineering 30: 1026-1035, eq. 5 and Table 4 (p. 1030), the same
as eq. 4.1 and Table 4.1 of the authors' PEER report 2010/03. A test they
cannot use is refused with a ``ValueError``: the caller leaves such tests out
before. The published form of each was checked against its source when the
step was written (docs/methods/vs30.md, rule 1), and Brandenberg's against
the journal paper since.

Where it sits in a run: in ``gex vs30``, ``estimate.estimates_of_a_borehole``
calls :func:`brandenberg_2010` and :func:`kwak_2015` at each test of a
borehole. ``shape.py`` and ``store.py`` take the names from
``SPT_CORRELATIONS``.

When you would change it: when an SPT correlation is added, or a coefficient
is found to differ from its paper. A new correlation needs its row in
``methods.METHODS`` too.

Be careful: the names of ``SPT_CORRELATIONS`` are stored, as the
``vs_method`` of every estimate of a borehole.
``tests/vs30/test_spt_correlations.py`` checks every row of the tables of
coefficients.
"""

import math
from collections.abc import Mapping
from types import MappingProxyType

from geotech_extract.vs30.checks import require_finite
from geotech_extract.vs30.spt import (
    CLAY,
    GRAVEL,
    SAND,
    SILT,
)

SPT_CORRELATIONS: tuple[str, ...] = ("brandenberg_2010", "kwak_2015")

# Brandenberg, Bellana and Shantz (2010), Soil Dynamics and Earthquake
# Engineering 30: 1026-1035, Table 4 (p. 1030), the same as Table 4.1 of their
# PEER report 2010/03: (b0, b1, b2) of sand, silt and clay.
BRANDENBERG_COEFFICIENTS: Mapping[str, tuple[float, float, float]] = MappingProxyType(
    {
        SAND: (4.045, 0.096, 0.236),
        SILT: (3.783, 0.178, 0.231),
        CLAY: (3.996, 0.230, 0.164),
    }
)

# Kwak et al. (2015), Table 3 (p. 1922), for 1 <= N < 50: (b0, b1, b2) of the
# seven soil groups, SG1 to SG7.
KWAK_COEFFICIENTS: Mapping[str, tuple[float, float, float]] = MappingProxyType(
    {
        "rock": (3.727, 0.185, 0.293),
        GRAVEL: (3.840, 0.154, 0.285),
        SAND: (3.913, 0.167, 0.216),
        SILT: (3.879, 0.255, 0.168),
        CLAY: (4.119, 0.209, 0.165),
        "organic": (3.980, 0.275, 0.108),
        "fill": (4.089, 0.153, 0.208),
    }
)

# Kwak et al. (2015), Table 3 (p. 1922), for N >= 50, a refusal: (b0, b2) of
# the seven soil groups. b1 is 0: the paper leaves N out and uses only s'v.
KWAK_REFUSAL_COEFFICIENTS: Mapping[str, tuple[float, float]] = MappingProxyType(
    {
        "rock": (4.892, 0.294),
        GRAVEL: (4.557, 0.302),
        SAND: (4.510, 0.274),
        SILT: (2.742, 0.643),
        CLAY: (4.549, 0.257),
        "organic": (3.208, 0.490),
        "fill": (4.274, 0.304),
    }
)

# Kwak et al. (2015), Table 4 (p. 1925), the push case, N = 0 (the sampler
# sinks with no blow): (b0, b2), one row for all seven soil groups. b1 is 0:
# the paper leaves N out and uses only s'v.
KWAK_PUSH_COEFFICIENTS: tuple[float, float] = (4.537, 0.033)

# Kwak et al. (2015), p. 1922: "blow counts exceeding about 50 correspond to a
# refusal condition"; Table 3 splits at N = 50.
_REFUSAL_FROM_N = 50.0


def brandenberg_2010(n60: float, effective_stress_kpa: float, group: str) -> float:
    """Give Vs of one SPT test by Brandenberg et al. (2010).

    ``ln Vs = b0 + b1 ln N60 + b2 ln s'v`` with the coefficients of Table 4
    (p. 1030) of Brandenberg, Bellana and Shantz (2010), Soil Dynamics and
    Earthquake Engineering 30: 1026-1035, eq. 5, the same as eq. 4.1 and
    Table 4.1 of their PEER report 2010/03; Vs in m/s, N60 in blows per foot
    and s'v in kPa. The authors did not fit gravel; ``BRANDENBERG_GROUP_OF``
    gives each soil type its group.

    Parameters
    ----------
    n60 : float
        The blow count corrected to 60 % energy: a finite number above 0.
    effective_stress_kpa : float
        The vertical effective stress at the test: a finite number above 0.
    group : str
        The soil group: "sand", "silt" or "clay".

    Returns
    -------
    float
        Vs in m/s.

    Raises
    ------
    ValueError
        If N60 or the stress is not a finite number above 0, or the group is
        not one of the three.
    """
    require_finite(n60, "N60", above_zero=True)
    require_finite(effective_stress_kpa, "The effective stress", above_zero=True)
    if group not in BRANDENBERG_COEFFICIENTS:
        raise ValueError(
            f"The group {group!r} is not one of Brandenberg et al.'s: "
            + ", ".join(BRANDENBERG_COEFFICIENTS)
            + "."
        )
    b0, b1, b2 = BRANDENBERG_COEFFICIENTS[group]
    return math.exp(b0 + b1 * math.log(n60) + b2 * math.log(effective_stress_kpa))


def kwak_2015(
    n60: float, n_value: float, effective_stress_kpa: float, group: str
) -> float:
    """Give Vs of one SPT test by Kwak et al. (2015).

    ``ln Vs = b0 + b1 ln N60 + b2 ln s'v`` (eq. 1, p. 1922). Which model
    applies is decided by the blow count as counted, ``n_value``, not by
    N60. For an N of 0, a sampler that sank with no blow (the paper's push
    case), the one row of Table 4 (p. 1925) for every soil group, whose b1 is
    0, so that N60 does not enter. Otherwise the coefficients of Table 3
    (p. 1922) of the soil group: for N under 50 (an N above 0 and under 1
    too) the first row, with N60; for N of 50 or more the refusal row, whose
    b1 is 0. Vs in m/s, s'v in kPa.

    Parameters
    ----------
    n60 : float
        The blow count corrected to 60 % energy: a finite number above 0, or
        of 0 or more where N is 0 (it is not taken there).
    n_value : float
        The blow count as counted, N: a finite number, 0 or more.
    effective_stress_kpa : float
        The vertical effective stress at the test: a finite number above 0.
    group : str
        The soil group: "rock", "gravel", "sand", "silt", "clay", "organic"
        or "fill".

    Returns
    -------
    float
        Vs in m/s.

    Raises
    ------
    ValueError
        If N is not a finite number of 0 or more; if N60 is not a finite
        number above 0 (of 0 or more where N is 0); if the stress is not a
        finite number above 0; or if the group is not one of the seven.
    """
    require_finite(n_value, "The blow count N", above_zero=False)
    if n_value == 0:
        require_finite(n60, "N60", above_zero=False)
    else:
        require_finite(n60, "N60", above_zero=True)
    require_finite(effective_stress_kpa, "The effective stress", above_zero=True)
    if group not in KWAK_COEFFICIENTS:
        raise ValueError(
            f"The group {group!r} is not one of Kwak et al.'s: "
            + ", ".join(KWAK_COEFFICIENTS)
            + "."
        )
    log_stress = math.log(effective_stress_kpa)
    if n_value == 0:
        b0, b2 = KWAK_PUSH_COEFFICIENTS
        return math.exp(b0 + b2 * log_stress)
    if n_value >= _REFUSAL_FROM_N:
        b0, b2 = KWAK_REFUSAL_COEFFICIENTS[group]
        return math.exp(b0 + b2 * log_stress)
    b0, b1, b2 = KWAK_COEFFICIENTS[group]
    return math.exp(b0 + b1 * math.log(n60) + b2 * log_stress)
