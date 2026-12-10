"""Judge the unit of a sounding's depths from the step between them.

A cone records every centimetre or two as it is pushed, whatever the length
of the sounding, so the step between the depths of a trace says in which unit
they are written. The size of the depths does not: a count of centimetres to
45 m reads like millimetres, and one to 0.9 m like metres.

Where it sits in a run: ``trace._depths_in_metres`` calls :func:`depth_factor`
with the limits of ``[parameters.cpt.depth_scale]`` in the settings.

Be careful: the words of ``NOTES`` are stored, as the judged unit conversions
of a trace.
"""

import math
from collections.abc import Mapping
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from geotech_extract.cpt import names

# What multiplies the depths to give metres, with what the trace's note says.
# The last two undo a division by 100 or by 1000 of depths that were in
# metres already, made because their header said centimetres or millimetres.
NOTES = {
    **{
        names.length_factor(unit): names.conversion_note(unit, "m")
        for unit in ("cm", "mm")
    },
    100.0: "was multiplied by 100: its step is that of depths already in metres",
    1000.0: "was multiplied by 1000: its step is that of depths already in metres",
}


def depth_factor(depths: npt.ArrayLike, thresholds: Mapping[str, Any]) -> float:
    """Find what multiplies a sounding's depths to give metres.

    Parameters
    ----------
    depths : npt.ArrayLike
        The depths of a trace, in any order; their sign is ignored.
    thresholds : Mapping[str, Any]
        ``min_depth_step_m`` and ``max_depth_step_m``, between which the
        step of a sounding lies; ``max_depth_m``, the greatest depth of a
        sounding; ``usual_depth_step_m``; and ``min_distinct_depths``, the
        fewest distinct depths the step is judged from.

    Returns
    -------
    float
        1.0 if the median step between the distinct depths and the greatest
        depth are those of a sounding in metres. Otherwise the one of
        ``NOTES`` that makes them so; of several, the one that brings the
        step nearest the usual step. 1.0 if none does, or there are too few
        distinct depths to judge.
    """
    values = np.abs(pd.to_numeric(pd.Series(depths), errors="coerce").to_numpy(float))
    distinct = np.unique(values[np.isfinite(values)])
    if len(distinct) < max(2, thresholds["min_distinct_depths"]):
        return 1.0
    step = float(np.median(np.diff(distinct)))
    deepest = float(distinct[-1])

    def fits(factor: float) -> bool:
        return (
            thresholds["min_depth_step_m"]
            <= step * factor
            <= thresholds["max_depth_step_m"]
            and deepest * factor <= thresholds["max_depth_m"]
        )

    if fits(1.0):
        return 1.0
    fitting = [factor for factor in NOTES if fits(factor)]
    if not fitting:
        return 1.0
    return min(
        fitting,
        key=lambda factor: abs(
            math.log10(step * factor / thresholds["usual_depth_step_m"])
        ),
    )
