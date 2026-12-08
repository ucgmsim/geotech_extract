"""Make up soundings and boreholes for the tests of the Vs30 step."""

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from geotech_extract.config import load_defaults
from geotech_extract.parameters import vs30_parameters
from geotech_extract.vs30.estimate import Borehole, Sounding
from geotech_extract.vs30.inputs import SptTest
from geotech_extract.vs30.spt import Layer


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


def default_unit_weights() -> Mapping[str, tuple[float, float]]:
    """Give the unit weights of the soil types as the package's defaults hold them.

    Returns
    -------
    Mapping[str, tuple[float, float]]
        For each of the 14 soil types the database allows, the unsaturated
        and the saturated unit weight, in kN/m3.
    """
    defaults = load_defaults()["parameters"]
    return vs30_parameters(defaults).soil_unit_weights_kn_per_m3


LayerGiven = (
    tuple[float, str | tuple[str, ...]] | tuple[float, str | tuple[str, ...], float]
)
"""A layer's top, the soil type or types its log names, and its bottom if given."""


def soil_log(*layers: LayerGiven) -> list[Layer]:
    """Make a borehole's log of soil layers.

    Parameters
    ----------
    *layers : LayerGiven
        Each layer's top in m and the soil type, or the soil types, its log
        names, and its bottom in m if the log gives one, in the order the
        layers are to be given.

    Returns
    -------
    list[Layer]
        The layers, in the order given.
    """
    made = []
    for top_m, soils, *bottom_m in layers:
        named = (soils,) if isinstance(soils, str) else soils
        made.append(Layer(top_m, named, *bottom_m))
    return made


def sounding_of(readings: Mapping[str, np.ndarray], **fields: Any) -> Sounding:
    """Make up a sounding as the run reads it.

    Parameters
    ----------
    readings : Mapping[str, np.ndarray]
        ``depth_m``, ``qc_mpa``, ``fs_mpa`` and ``u2_mpa``, as
        ``uniform_sounding`` gives them.
    **fields : Any
        Any other field of ``Sounding``. A field not given: ids of 1, no net
        area ratio, no depth of the water, water not said to be not
        encountered, and no predrill depth.

    Returns
    -------
    Sounding
        The sounding.
    """
    values: dict[str, Any] = {
        "cpt_id": 1,
        "record_id": 1,
        "net_area_ratio": None,
        "measured_water_depth_m": None,
        "assumed_water_depth_m": None,
        "water_not_encountered": False,
        "modelled_water_depth_m": None,
        "predrill_depth_m": None,
    }
    values.update(fields)
    return Sounding(
        depth_m=readings["depth_m"],
        qc_mpa=readings["qc_mpa"],
        fs_mpa=readings["fs_mpa"],
        u2_mpa=readings["u2_mpa"],
        **values,
    )


def borehole_of(
    *tests: SptTest, layers: Sequence[Layer] = (), **fields: Any
) -> Borehole:
    """Make up a borehole as the run reads it.

    Parameters
    ----------
    *tests : SptTest
        The borehole's tests.
    layers : Sequence[Layer], optional
        The layers of its log; none if it has no log.
    **fields : Any
        Any other field of ``Borehole``. A field not given: ids of 1, no
        energy ratio of the borehole or of any test, no diameter and no depth
        of the water.

    Returns
    -------
    Borehole
        The borehole.
    """
    values: dict[str, Any] = {
        "borehole_id": 1,
        "record_id": 1,
        "energy_ratio_percent": None,
        "energy_ratio_of_tests": (None,) * len(tests),
        "diameter_mm": None,
        "measured_water_depth_m": None,
        "modelled_water_depth_m": None,
    }
    values.update(fields)
    return Borehole(tests=tuple(tests), layers=tuple(layers), **values)
