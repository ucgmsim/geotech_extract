"""Make up soundings and boreholes for the tests of the Vs30 step."""

import numpy as np


def uniform_sounding(
    qc_mpa: float,
    fs_mpa: float,
    u2_mpa: float,
    to_depth_m: float,
    step_m: float = 0.5,
    *,
    from_depth_m: float | None = None,
) -> dict[str, np.ndarray]:
    """Make a sounding with the same readings at every depth.

    The audit's worked CPT examples (its section 8) are such soundings:
    readings every 0.5 m from 0.5 m to the depth of the example.

    Parameters
    ----------
    qc_mpa : float
        The cone resistance of every reading.
    fs_mpa : float
        The sleeve friction of every reading.
    u2_mpa : float
        The pore pressure behind the cone of every reading.
    to_depth_m : float
        The depth of the last reading.
    step_m : float, optional
        The distance between two readings.
    from_depth_m : float or None, optional
        The depth of the first reading; ``step_m`` if None.

    Returns
    -------
    dict[str, np.ndarray]
        ``depth_m``, ``qc_mpa``, ``fs_mpa`` and ``u2_mpa``, the arguments
        of ``cone_state`` by those names.
    """
    start = step_m if from_depth_m is None else from_depth_m
    depth = np.round(np.arange(start, to_depth_m + step_m / 2, step_m), 6)
    return {
        "depth_m": depth,
        "qc_mpa": np.full(depth.size, qc_mpa),
        "fs_mpa": np.full(depth.size, fs_mpa),
        "u2_mpa": np.full(depth.size, u2_mpa),
    }
