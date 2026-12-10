"""Distance between two records.

:func:`haversine_m` gives how far apart two places are, in metres, on a
sphere of the Earth's mean radius. Where it sits in a run: ``State.distance_m``
(``curate/state.py``) uses it for the distance kept with a merge
(``merged_record.distance_m``) and for the limit ``max_distance_m`` of two
borehole records; the pass of near-identical readings (``curate/near.py``)
uses it, and ``EARTH_RADIUS_M`` for its search within a radius.
"""

import math

EARTH_RADIUS_M = 6371008.8
"""The Earth's mean radius, in metres."""


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the great-circle distance between two points.

    Parameters
    ----------
    lat1 : float
        The latitude of the first point, in degrees.
    lon1 : float
        The longitude of the first point, in degrees.
    lat2 : float
        The latitude of the second point, in degrees.
    lon2 : float
        The longitude of the second point, in degrees.

    Returns
    -------
    float
        The distance in metres, on a sphere of the Earth's mean radius.
    """
    r = EARTH_RADIUS_M
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    )
    return float(2 * r * math.asin(math.sqrt(a)))
