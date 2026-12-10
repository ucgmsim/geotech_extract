"""From a profile of Vs against depth to Vs30.

A profile is the Vs of a correlation at each reading of a sounding or each
test of a borehole. Where the profile reaches 30 m, Vs30 is its average to
30 m (the method ``direct``). Where it does not, Vs30 is extrapolated from
its average to a shallower depth by one of two published relations
(``boore_2004`` and ``boore_2011``). :func:`vs30_of` gives the three, or the
reason why a method gives none.

Where it sits in a run: in ``gex vs30``, ``estimate.py`` gives the profile of
each correlation to :func:`vs30_of`, and asks :func:`averaged_to_m` the depth
each method averages to. ``shape.py`` and ``store.py`` take the names of the
methods from ``VS30_METHODS``.

When you would change it: when a method of Vs30 is added, or the rule of
the average changes (docs/methods/vs30.md, rule 3).

Be careful: the reasons of :func:`vs30_of` are stored, as the reason of an
estimate ``not eligible``, and the names of ``VS30_METHODS`` as the
``vs30_method`` of every estimate. ``tests/vs30/test_profile.py`` pins the
first and last rows of both tables, and that the tables cannot be changed.

The details follow. The time-averaged velocity of a profile to a depth z is
``VsZ = z / tt(z)``, with ``tt(z)`` the time a shear wave takes from the
surface to z: Boore (2004), BSSA 94(2): 591-597, eq. 1 and 2. The velocity
is taken as a staircase: each reading's Vs holds from the midpoint with the
reading above to the midpoint with the reading below, the first from the
surface, the last to the depth of the average. To carry the first reading's
Vs up to the surface was the assumption of the old code, ``vs_calc``. Two
readings at one depth share it, the first given above the second, as the
midpoint rule gives.

Where the profile does not reach 30 m, Vs30 is extrapolated from the average
to the whole metres of its deepest reading, d, by the two published
relations: Boore (2004), Table 2, from d = 10 to 29 m; and Boore, Thompson
and Cadet (2011), BSSA 101(6): 3046-3059, eq. 2 and Table 2 (KiK-net data,
without regard to site class), from d = 5 to 29 m. The two tables were taken
from ``vs_calc`` (its file vs30_correlations.py) and have been read against
the papers cell by cell (Boore 2004, Table 2, p. 594; Boore, Thompson and
Cadet 2011, Table 2, p. 3051): they were found equal in every printed digit.
The standard deviation of ln Vs30 is formed as :func:`vs30_of` says.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from geotech_extract.vs30.checks import require_finite

DIRECT = "direct"
BOORE_2004 = "boore_2004"
BOORE_2011 = "boore_2011"
VS30_METHODS: tuple[str, ...] = (DIRECT, BOORE_2004, BOORE_2011)

# Boore (2004), BSSA 94(2): 591-597, Table 2: log10 Vs30 = a + b log10 Vs(d),
# with sigma the standard deviation of the residuals of log10 Vs30. One row a
# depth d in metres: (a, b, sigma).
BOORE_2004_COEFFICIENTS: Mapping[int, tuple[float, float, float]] = MappingProxyType(
    {
        10: (0.042062, 1.0292, 0.07126),
        11: (0.02214, 1.0341, 0.064722),
        12: (0.012571, 1.0352, 0.059353),
        13: (0.014186, 1.0318, 0.054754),
        14: (0.0123, 1.0297, 0.050086),
        15: (0.013795, 1.0263, 0.045925),
        16: (0.013893, 1.0237, 0.042219),
        17: (0.019565, 1.019, 0.039422),
        18: (0.024879, 1.0144, 0.036365),
        19: (0.025614, 1.0117, 0.033233),
        20: (0.025439, 1.0095, 0.030181),
        21: (0.025311, 1.0072, 0.027001),
        22: (0.0269, 1.0044, 0.024087),
        23: (0.022207, 1.0042, 0.020826),
        24: (0.016891, 1.0043, 0.017676),
        25: (0.011483, 1.0045, 0.014691),
        26: (0.0065646, 1.0045, 0.011452),
        27: (0.002519, 1.0043, 0.0083871),
        28: (0.00077322, 1.0031, 0.0055264),
        29: (0.00043143, 1.0015, 0.0027355),
    }
)

# Boore, Thompson and Cadet (2011), BSSA 101(6): 3046-3059, eq. 2 and Table 2
# (KiK-net data, without regard to site class): log10 Vs30 = c0 + c1 x +
# c2 x^2 with x = log10 VsZ, and sigma the standard deviation of the residuals
# of log10 Vs30. One row a depth z in metres: (c0, c1, c2, sigma).
BOORE_2011_COEFFICIENTS: Mapping[int, tuple[float, float, float, float]] = (
    MappingProxyType(
        {
            5: (0.2046, 1.318, -0.1174, 0.119),
            6: (-0.06072, 1.482, -0.1423, 0.111),
            7: (-0.2744, 1.607, -0.1600, 0.103),
            8: (-0.3723, 1.649, -0.1634, 0.097),
            9: (-0.4941, 1.707, -0.1692, 0.090),
            10: (-0.5438, 1.715, -0.1667, 0.084),
            11: (-0.6006, 1.727, -0.1649, 0.078),
            12: (-0.6082, 1.707, -0.1576, 0.072),
            13: (-0.6322, 1.698, -0.1524, 0.067),
            14: (-0.6118, 1.659, -0.1421, 0.062),
            15: (-0.5780, 1.611, -0.1303, 0.056),
            16: (-0.5430, 1.565, -0.1193, 0.052),
            17: (-0.5282, 1.535, -0.1115, 0.047),
            18: (-0.4960, 1.494, -0.1020, 0.043),
            19: (-0.4552, 1.447, -0.09156, 0.038),
            20: (-0.4059, 1.396, -0.08064, 0.035),
            21: (-0.3827, 1.365, -0.07338, 0.030),
            22: (-0.3531, 1.331, -0.06585, 0.027),
            23: (-0.3158, 1.291, -0.05751, 0.023),
            24: (-0.2736, 1.250, -0.04896, 0.019),
            25: (-0.2227, 1.202, -0.03943, 0.016),
            26: (-0.1768, 1.159, -0.03087, 0.013),
            27: (-0.1349, 1.120, -0.02310, 0.009),
            28: (-0.09038, 1.080, -0.01527, 0.006),
            29: (-0.04612, 1.040, -0.007618, 0.003),
        }
    )
)


@dataclass(frozen=True)
class Vs30:
    """The Vs30 of a profile by one method, or why there is none.

    Parameters
    ----------
    method : str
        The method: one of ``VS30_METHODS``.
    vs30_m_per_s : float | None
        The estimate; None where there is none.
    ln_stddev : float | None
        The standard deviation of ln Vs30; None where there is no estimate.
    reason : str | None
        Why there is no estimate; None where there is one.
    """

    method: str
    vs30_m_per_s: float | None
    ln_stddev: float | None
    reason: str | None


def time_averaged_velocity(
    depth_m: np.ndarray, vs_m_per_s: np.ndarray, to_depth_m: float
) -> float:
    """Give the time-averaged Vs of a profile from the surface to a depth.

    ``VsZ = z / sum(thickness / Vs)`` (Boore 2004, eq. 1 and 2) over a
    staircase (docs/methods/vs30.md, rule 5): each reading's Vs holds from the
    midpoint with the reading above to the midpoint with the reading below;
    the first holds from the surface, and the last to the depth of the
    average. The staircase is cut at that depth: a reading below it counts
    for the part of its step above it, if any.

    The readings must be given in order of depth; they are not sorted here.
    Two readings at one depth share it, as the midpoint rule gives of itself
    (the midpoint of z and z is z): the first given holds from the midpoint
    with the reading above down to that depth, the second from that depth to
    the midpoint with the reading below. A reading between two at its own
    depth holds no thickness.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading: finite, above 0 and in order, none
        shallower than the one before.
    vs_m_per_s : np.ndarray
        The Vs of each reading: finite and above 0.
    to_depth_m : float
        The depth of the average, z: finite and above 0.

    Returns
    -------
    float
        VsZ in m/s.

    Raises
    ------
    ValueError
        If the arrays are not of one dimension and one length, hold no
        reading, or a depth, a Vs or the depth of the average is not as
        above.
    """
    depth_m, vs_m_per_s = _profile_arrays(depth_m, vs_m_per_s)
    if depth_m.size == 0:
        raise ValueError("A profile needs at least one reading.")
    _check_depths(depth_m)
    if np.any(np.diff(depth_m) < 0):
        raise ValueError(
            "The readings of a profile must be in order of depth, none shallower "
            "than the one before."
        )
    if not np.all(np.isfinite(vs_m_per_s) & (vs_m_per_s > 0)):
        raise ValueError("Every Vs of a profile must be a finite number above 0.")
    require_finite(to_depth_m, "The depth of the average", above_zero=True)
    midpoints_m = (depth_m[:-1] + depth_m[1:]) / 2
    tops_m = np.minimum(np.concatenate(([0.0], midpoints_m)), to_depth_m)
    bottoms_m = np.minimum(np.concatenate((midpoints_m, [to_depth_m])), to_depth_m)
    travel_time_s = float(np.sum((bottoms_m - tops_m) / vs_m_per_s))
    return to_depth_m / travel_time_s


def vs30_of(
    depth_m: np.ndarray,
    vs_m_per_s: np.ndarray,
    *,
    profile_ln_stddev: float,
    min_readings: int,
) -> tuple[Vs30, Vs30, Vs30]:
    """Give the Vs30 of a profile by each method, or why there is none.

    The profile is made of every reading with a finite Vs above 0, the others
    left out, put in order of depth by a stable sort: readings at one depth
    stay in the order given, and each counts as a reading. They share their
    depth, the first given above the second (``time_averaged_velocity``). With
    fewer than ``min_readings`` such readings there is no estimate by any
    method: ``fewer than <n> usable readings``. Otherwise, with d the whole
    metres of the deepest of them (``math.floor``):

    - d of 30 or more: ``direct`` is the average to 30 m, with
      ``profile_ln_stddev`` as its standard deviation; neither Boore method
      gives an estimate (``the profile reaches 30 m``).
    - d under 30: ``direct`` gives none (``the profile does not reach 30
      m``). Boore (2004) from d = 10 (else ``the profile is shallower than 10
      m``): ``10^(a + b log10 VsZ)``, VsZ the average to d, with the row of d
      of its Table 2. Boore, Thompson and Cadet (2011) from d = 5 (else ``the
      profile is shallower than 5 m``): ``10^(c0 + c1 x + c2 x^2)``, ``x =
      log10 VsZ``, with the row of d of its Table 2.

    The standard deviation of ln Vs30 by a Boore method is ``sqrt((slope
    profile_ln_stddev)^2 + (ln(10) sigma)^2)``: the profile's uncertainty
    carried through the relation by its slope ``d log Vs30 / d log VsZ`` (b
    for Boore 2004, ``c1 + 2 c2 x`` for Boore 2011), and the row's residual,
    a standard deviation of log10 Vs30 in Table 2 of each paper, made natural
    by ln(10).

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading: finite and above 0, in any order.
    vs_m_per_s : np.ndarray
        The Vs of each reading; not-a-number, or a value not above 0, where
        there is none.
    profile_ln_stddev : float
        The standard deviation of ln VsZ, the profile's own average (of ln
        Vs30 where the profile reaches 30 m): a finite number, 0 or more.
    min_readings : int
        The fewest usable readings that make a profile: 1 or more.

    Returns
    -------
    tuple[Vs30, Vs30, Vs30]
        The estimates in the order of ``VS30_METHODS``.

    Raises
    ------
    ValueError
        If the arrays are not of one dimension and one length, a depth is not
        a finite number above 0, ``min_readings`` is under 1, or
        ``profile_ln_stddev`` is not a finite number of 0 or more.
    """
    depth_m, vs_m_per_s = _profile_arrays(depth_m, vs_m_per_s)
    _check_depths(depth_m)
    if min_readings < 1:
        raise ValueError(f"min_readings must be 1 or more, not {min_readings}.")
    require_finite(profile_ln_stddev, "profile_ln_stddev", above_zero=False)
    usable = np.isfinite(vs_m_per_s) & (vs_m_per_s > 0)
    in_order = np.argsort(depth_m[usable], kind="stable")
    depth_m = depth_m[usable][in_order]
    vs_m_per_s = vs_m_per_s[usable][in_order]

    if depth_m.size < min_readings:
        reason = f"fewer than {min_readings} usable readings"
        return (
            Vs30(DIRECT, None, None, reason),
            Vs30(BOORE_2004, None, None, reason),
            Vs30(BOORE_2011, None, None, reason),
        )
    whole_metres = math.floor(depth_m[-1])
    if whole_metres >= 30:
        vs30_m_per_s = time_averaged_velocity(depth_m, vs_m_per_s, 30.0)
        return (
            Vs30(DIRECT, vs30_m_per_s, float(profile_ln_stddev), None),
            Vs30(BOORE_2004, None, None, "the profile reaches 30 m"),
            Vs30(BOORE_2011, None, None, "the profile reaches 30 m"),
        )
    return (
        Vs30(DIRECT, None, None, "the profile does not reach 30 m"),
        _boore_2004(depth_m, vs_m_per_s, whole_metres, profile_ln_stddev),
        _boore_2011(depth_m, vs_m_per_s, whole_metres, profile_ln_stddev),
    )


def averaged_to_m(vs30_method: str, deepest_m: float) -> float:
    """Give the depth to which a Vs30 method averages a profile.

    As ``vs30_of`` takes them: ``direct`` to 30 m; Boore (2004) and Boore,
    Thompson and Cadet (2011) to d, the whole metres of the deepest reading
    (where d is 30 or more neither gives an estimate, and d is given all the
    same).

    Parameters
    ----------
    vs30_method : str
        One of ``VS30_METHODS``.
    deepest_m : float
        The depth of the profile's deepest usable reading.

    Returns
    -------
    float
        The depth of the average, in m.

    Raises
    ------
    ValueError
        If the method is not one of ``VS30_METHODS``.
    """
    if vs30_method == DIRECT:
        return 30.0
    if vs30_method in (BOORE_2004, BOORE_2011):
        return float(math.floor(deepest_m))
    raise ValueError(
        f"{vs30_method!r} is not a Vs30 method; expected one of "
        f"{', '.join(VS30_METHODS)}"
    )


def _boore_2004(
    depth_m: np.ndarray,
    vs_m_per_s: np.ndarray,
    whole_metres: int,
    profile_ln_stddev: float,
) -> Vs30:
    """Give the Vs30 of Boore (2004) of a profile short of 30 m, or why none.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each usable reading, in order.
    vs_m_per_s : np.ndarray
        The Vs of each usable reading.
    whole_metres : int
        d, the whole metres of the deepest reading: under 30.
    profile_ln_stddev : float
        The standard deviation of ln VsZ, the profile's own average to d.

    Returns
    -------
    Vs30
        The estimate from the average to d; none where d is under 10.
    """
    if whole_metres < 10:
        return Vs30(BOORE_2004, None, None, "the profile is shallower than 10 m")
    a, b, sigma_log10 = BOORE_2004_COEFFICIENTS[whole_metres]
    log_vsz = math.log10(time_averaged_velocity(depth_m, vs_m_per_s, whole_metres))
    return Vs30(
        BOORE_2004,
        10 ** (a + b * log_vsz),
        _ln_stddev(b, profile_ln_stddev, sigma_log10),
        None,
    )


def _boore_2011(
    depth_m: np.ndarray,
    vs_m_per_s: np.ndarray,
    whole_metres: int,
    profile_ln_stddev: float,
) -> Vs30:
    """Give the Vs30 of Boore et al. (2011) of a profile short of 30 m, or why none.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each usable reading, in order.
    vs_m_per_s : np.ndarray
        The Vs of each usable reading.
    whole_metres : int
        d, the whole metres of the deepest reading: under 30.
    profile_ln_stddev : float
        The standard deviation of ln VsZ, the profile's own average to d.

    Returns
    -------
    Vs30
        The estimate from the average to d; none where d is under 5.
    """
    if whole_metres < 5:
        return Vs30(BOORE_2011, None, None, "the profile is shallower than 5 m")
    c0, c1, c2, sigma_log10 = BOORE_2011_COEFFICIENTS[whole_metres]
    log_vsz = math.log10(time_averaged_velocity(depth_m, vs_m_per_s, whole_metres))
    slope = c1 + 2 * c2 * log_vsz
    return Vs30(
        BOORE_2011,
        10 ** (c0 + c1 * log_vsz + c2 * log_vsz**2),
        _ln_stddev(slope, profile_ln_stddev, sigma_log10),
        None,
    )


def _ln_stddev(slope: float, profile_ln_stddev: float, sigma_log10: float) -> float:
    """Give the standard deviation of ln Vs30 extrapolated by a Boore relation.

    ``sqrt((slope profile_ln_stddev)^2 + (ln(10) sigma)^2)`` (see
    :func:`vs30_of`): the two taken as independent.

    Parameters
    ----------
    slope : float
        ``d log Vs30 / d log VsZ`` of the relation at the profile's VsZ.
    profile_ln_stddev : float
        The standard deviation of ln VsZ, the profile's own average to d.
    sigma_log10 : float
        The standard deviation of the relation's residuals of log10 Vs30.

    Returns
    -------
    float
        The standard deviation of ln Vs30.
    """
    return math.hypot(slope * profile_ln_stddev, math.log(10) * sigma_log10)


def _profile_arrays(
    depth_m: np.ndarray, vs_m_per_s: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Take a profile's depths and velocities as arrays of floats.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading.
    vs_m_per_s : np.ndarray
        The Vs of each reading.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        The two, as floats; an array of floats given is not copied.

    Raises
    ------
    ValueError
        If the two are not of one dimension and one length.
    """
    depth_m = np.asarray(depth_m, dtype=float)
    vs_m_per_s = np.asarray(vs_m_per_s, dtype=float)
    if depth_m.ndim != 1 or vs_m_per_s.ndim != 1:
        raise ValueError("The depths and the Vs of a profile must be of one dimension.")
    if depth_m.size != vs_m_per_s.size:
        raise ValueError(
            "The depths and the Vs of a profile must have one length; they have "
            f"{depth_m.size} and {vs_m_per_s.size}."
        )
    return depth_m, vs_m_per_s


def _check_depths(depth_m: np.ndarray) -> None:
    """Refuse a profile with a depth that is not a finite number above 0.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading.

    Raises
    ------
    ValueError
        If a depth is not a finite number above 0.
    """
    if not np.all(np.isfinite(depth_m) & (depth_m > 0)):
        raise ValueError("Every depth of a profile must be a finite number above 0.")
