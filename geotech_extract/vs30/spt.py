"""What the SPT correlations of Vs need of one borehole.

Three quantities of a test: its blow count corrected to an energy ratio of
60 %, N60, by the corrections of Youd and Idriss (2001, Table 2, p. 300); the
soil type that stands for the layer of the borehole's log the test lies in,
and the soil group of that type in each correlation (Kwak et al. 2015, p.
1921; Brandenberg et al. 2010, Table 4); and the vertical effective stress
at a depth, summed layer by layer from the unit weights of the log's soil
types. Every stress here is in kPa.

The soil of a depth and its stress are taken from the layers' tops. A layer
runs from its top to the next layer's top, and the last runs on downward, so
a gap between one layer's stated bottom and the next layer's top belongs to
the layer above, and a depth below the log's stated end lies in the last
layer. A depth above the first layer's top lies in no layer, but its stress
is taken with the first layer's weight. Layers that share a top are one
layer, naming the soils of all of them, whose bottom is the deepest of their
stated bottoms. The bottoms a log states say only where a depth lies outside
the layers it names (``place_in_the_log``): in a gap of the log or below its
end. Where a log states no bottoms, neither is known.

Where it sits in a run: in ``gex vs30``, ``estimate.estimates_of_a_borehole``
calls :func:`place_in_the_log` for each test, and :func:`n60` and
:func:`effective_stress_at_kpa` for the Vs of each test. The soil groups
(``KWAK_GROUP_OF``, ``BRANDENBERG_GROUP_OF``) choose the coefficients of
``spt_correlations.py``. ``methods.py`` and ``shape.py`` name the soils of
``SAMPLER_CAN_SINK`` and ``SAMPLER_CANNOT_SINK`` in their words.

When you would change it: when the borehole stage learns a new soil type,
or a rule of the soils changes (docs/methods/vs30.md, rules 4 and 7).

Be careful: every soil type of the database (``db.shape.SOIL_TYPES``) must
be in both group tables, and in exactly one of ``SAMPLER_CAN_SINK`` and
``SAMPLER_CANNOT_SINK``; ``tests/vs30/test_spt.py`` fails where one is
missing. Each soil type also needs its two unit weights under
``[parameters.vs30.soil_unit_weights_kn_per_m3]`` in
``resources/defaults.toml``, or ``gex vs30`` refuses to start.
"""

import bisect
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from geotech_extract.vs30.checks import require_finite
from geotech_extract.vs30.cone import WATER_UNIT_WEIGHT_KN_PER_M3

SAND, SILT, CLAY, GRAVEL = "sand", "silt", "clay", "gravel"

# The four soils the old code knew, finest first: of a layer that names
# several soils, the finest of these that it names stands for it; of one that
# names none of them, the first of its names in alphabetical order.
_FINEST_FIRST = (CLAY, SILT, SAND, GRAVEL)

# Kwak et al. (2015), p. 1921: seven soil groups, (1) rock, (2) gravel and
# gravelly soil, (3) sand and sandy soil, (4) silt, (5) clay and volcanic ash
# clay, (6) organic soil and peat, (7) surface soil and fill soil; each of the
# soil types of the database in its group.
KWAK_GROUP_OF: Mapping[str, str] = MappingProxyType(
    {
        "sandstone": "rock",
        "siltstone": "rock",
        "basalt": "rock",
        GRAVEL: GRAVEL,
        "cobbles": GRAVEL,
        "boulders": GRAVEL,
        SAND: SAND,
        SILT: SILT,
        CLAY: CLAY,
        "ash": CLAY,
        "peat": "organic",
        "topsoil": "fill",
        "asphalt": "fill",
        "concrete": "fill",
    }
)

# Brandenberg et al. (2010), Table 4 (Table 4.1 of their PEER report): sand,
# silt and clay were fitted, and gravel was too seldom met to be; every soil
# type but sand and silt takes clay.
BRANDENBERG_GROUP_OF: Mapping[str, str] = MappingProxyType(
    {soil: soil if soil in (SAND, SILT) else CLAY for soil in KWAK_GROUP_OF}
)

# Kwak et al. (2015), Table 4 (p. 1925): the model of a test whose sampler
# sank with no blow, N = 0. Such a zero is taken as one only where the soil
# type that stands for the test could let a sampler sink under its own
# weight; through the others no sampler sinks, and a zero there is taken as
# no count (the user's decision of 4 December 2026). Each soil type of the
# database is in one of the two. A borehole without a log is taken as clay.
SAMPLER_CAN_SINK: tuple[str, ...] = (SAND, SILT, CLAY, "ash", "peat", "topsoil")
SAMPLER_CANNOT_SINK: tuple[str, ...] = (
    GRAVEL,
    "cobbles",
    "boulders",
    "sandstone",
    "siltstone",
    "basalt",
    "asphalt",
    "concrete",
)

# Youd and Idriss (2001), Table 2, p. 300.
_REFERENCE_ENERGY_RATIO_PERCENT = 60.0
# CR by rod length: < 3 m 0.75, 3-4 m 0.8, 4-6 m 0.85, 6-10 m 0.95, 10-30 m
# 1.0. The rod length is taken as the test's depth, as the old code took it,
# and 1.0 holds below 30 m too.
_ROD_LENGTH_FROM_M = (3.0, 4.0, 6.0, 10.0)
_ROD_LENGTH_FACTORS = (0.75, 0.8, 0.85, 0.95, 1.0)
# CB: 1.0 for 65-115 mm, 1.05 for 150 mm, 1.15 for 200 mm. The table gives
# no factor between these sizes. The package gives a diameter the factor of
# the nearest of the three, each limit about halfway between two sizes:
# under 133 mm 1.0, from 133 to under 175 mm 1.05, from 175 mm 1.15 (a
# choice of commit b80385e, 3 December 2026; no study is recorded).
_BOREHOLE_DIAMETER_FROM_MM = (133.0, 175.0)
_BOREHOLE_DIAMETER_FACTORS = (1.0, 1.05, 1.15)


@dataclass(frozen=True)
class Layer:
    """A layer of a borehole's log.

    For its soil and its weight a layer runs from its top to the top of the
    next layer of the log, and the last runs on downward: a gap below a
    layer belongs to it, and a depth below the end of the log lies in the
    last layer. The bottom the log states for the layer says whether a depth
    lies in such a gap or below the end (``place_in_the_log``).

    Parameters
    ----------
    top_m : float
        The depth of the layer's top: a finite number, 0 or more.
    soil_types : tuple[str, ...]
        The soil types the log names for the layer, one or several.
    bottom_m : float | None, optional
        The depth of the layer's bottom as the log states it: a finite
        number, not above the top. None where the log states none.

    Raises
    ------
    ValueError
        If the top is not a finite number of 0 or more, the soil types are
        not a tuple of one or more names, or the bottom is given and is not
        a finite number at or below the top.
    """

    top_m: float
    soil_types: tuple[str, ...]
    bottom_m: float | None = None

    def __post_init__(self) -> None:
        """Refuse a layer that cannot be used.

        Raises
        ------
        ValueError
            If the top is not a finite number of 0 or more, the soil types
            are not a tuple of one or more names, or the bottom is given and
            is not a finite number at or below the top.
        """
        require_finite(self.top_m, "The top of a layer", above_zero=False)
        if not (
            isinstance(self.soil_types, tuple)
            and self.soil_types
            and all(isinstance(soil, str) for soil in self.soil_types)
        ):
            raise ValueError(
                "The soil types of a layer must be a tuple of one or more names, "
                f"not {self.soil_types!r}."
            )
        if self.bottom_m is not None and not (
            math.isfinite(self.bottom_m) and self.bottom_m >= self.top_m
        ):
            raise ValueError(
                "The bottom of a layer must be a finite number at or below its top "
                f"({self.top_m} m), not {self.bottom_m}."
            )


@dataclass(frozen=True)
class PlaceInTheLog:
    """Where a depth lies in a borehole's log, and the soil that stands for it.

    Parameters
    ----------
    soil_type : str
        The soil type that stands for the layer taken: the layer the depth
        lies in by the tops (the layer above a gap, the last layer below the
        log's end), or the first layer for a depth above its top.
    of_several : bool
        Whether that layer names more than one soil type.
    above_the_log : bool
        Whether the depth lies above the first layer's top.
    in_a_gap : bool
        Whether the depth lies below the stated bottom of the layer taken and
        above the next layer's top.
    below_the_log : bool
        Whether the depth lies below the stated bottom of the last layer.
    """

    soil_type: str
    of_several: bool
    above_the_log: bool
    in_a_gap: bool
    below_the_log: bool


def soil_type_at(depth_m: float, layers: Iterable[Layer]) -> tuple[str | None, bool]:
    """Give the soil type that stands for the layer a depth lies in.

    A layer runs from its top to the next layer's top, so a depth on a top
    lies in the layer below it; the last layer runs on downward, and a depth
    above the first layer's top lies in no layer. The layers may be given in
    any order of top, and are read once; layers that share a top are one
    layer naming the soils of all of them.

    Of a layer that names one soil type, that type stands for it. Of a layer
    that names several, the finest of clay, silt, sand and gravel that it
    names, in that order; another material only when it names none of the
    four, and then the first of its names in alphabetical order. The order
    in which the names are given plays no part: the database keeps no order
    of a layer's soil types, so the order a caller gives them in means
    nothing.

    Parameters
    ----------
    depth_m : float
        The depth: a finite number, 0 or more.
    layers : Iterable[Layer]
        The layers of the borehole's log; none if it has no log.

    Returns
    -------
    tuple[str | None, bool]
        The soil type that stands for the layer the depth lies in, None if it
        lies in no layer; and whether that layer names more than one soil
        type (a type named twice counts once).

    Raises
    ------
    ValueError
        If the depth is not a finite number of 0 or more.
    """
    require_finite(depth_m, "The depth", above_zero=False)
    ordered = _in_order(layers)
    index = _index_of_the_layer_at(depth_m, ordered)
    if index < 0:
        return None, False
    soil_types = ordered[index].soil_types
    return _standing_soil_type(soil_types), len(soil_types) > 1


def place_in_the_log(depth_m: float, layers: Iterable[Layer]) -> PlaceInTheLog:
    """Give where a depth lies in a borehole's log, and the soil taken there.

    The soil is that of ``soil_type_at``: the layer the depth lies in by the
    tops, which is the layer above a gap of the log and the last layer below
    its end; for a depth above the first layer's top, the first layer's.
    Then the place: above the log, above the first layer's top; in a gap,
    below the stated bottom of its layer and above the next layer's top;
    below the log, below the stated bottom of the last layer. A depth on a
    bottom lies in its layer. Where a layer states no bottom, no depth below
    it is in a gap or below the log: the log does not say where that layer
    ends. The layers may be given in any order of top, and are read once;
    layers that share a top are one layer, whose bottom is the deepest of
    their stated bottoms (none if none of them states one).

    Parameters
    ----------
    depth_m : float
        The depth: a finite number, 0 or more.
    layers : Iterable[Layer]
        The layers of the borehole's log: one or more.

    Returns
    -------
    PlaceInTheLog
        The soil type taken, whether its layer names several, and where the
        depth lies.

    Raises
    ------
    ValueError
        If the depth is not a finite number of 0 or more, or there are no
        layers.
    """
    require_finite(depth_m, "The depth", above_zero=False)
    ordered = _in_order(layers)
    if not ordered:
        raise ValueError("A log of no layers has no place for a depth.")
    index = _index_of_the_layer_at(depth_m, ordered)
    taken = ordered[max(index, 0)]
    below_its_bottom = (
        index >= 0 and taken.bottom_m is not None and depth_m > taken.bottom_m
    )
    is_last = index == len(ordered) - 1
    return PlaceInTheLog(
        _standing_soil_type(taken.soil_types),
        of_several=len(taken.soil_types) > 1,
        above_the_log=index < 0,
        in_a_gap=below_its_bottom and not is_last,
        below_the_log=below_its_bottom and is_last,
    )


def effective_stress_at_kpa(
    depth_m: float,
    layers: Iterable[Layer],
    *,
    water_depth_m: float,
    unit_weights: Mapping[str, tuple[float, float]],
) -> float:
    """Give the vertical effective stress at a depth of a borehole.

    The total stress is summed layer by layer from the surface: the
    unsaturated unit weight above the water, the saturated below it, a
    layer the water cuts split there. A layer weighs as the soil type that
    stands for it (``soil_type_at``). The pore pressure, ``9.81 (z - water
    depth)`` below the water and 0 above it, is taken off. The layers may be
    given in any order of top, and are read once; layers that share a top
    are one layer naming the soils of all of them. The first layer's weight
    is taken from the surface down to its top (a log given by its layers'
    tops leaves no other stretch outside a layer); with no layers, the soil
    is clay throughout. Water standing above the ground is not modelled.

    Parameters
    ----------
    depth_m : float
        The depth: a finite number, 0 or more.
    layers : Iterable[Layer]
        The layers of the borehole's log; none if it has no log.
    water_depth_m : float
        The depth of the water table below the surface: a finite number, 0
        or more.
    unit_weights : Mapping[str, tuple[float, float]]
        For each soil type, the unsaturated and the saturated unit weight,
        in kN/m3.

    Returns
    -------
    float
        The vertical effective stress, in kPa.

    Raises
    ------
    ValueError
        If the depth or the depth of the water is not a finite number of 0
        or more, or a soil type the layers name (clay, where there are no
        layers) has no unit weights.
    """
    layers = tuple(layers)
    require_finite(depth_m, "The depth", above_zero=False)
    if not math.isfinite(water_depth_m):
        raise ValueError(
            f"The depth of the water must be a finite number, not {water_depth_m}."
        )
    if water_depth_m < 0:
        raise ValueError(
            "A depth of the water below 0 is not modelled (water standing above "
            f"the ground); the depth given is {water_depth_m} m."
        )
    named = (
        {soil for layer in layers for soil in layer.soil_types} if layers else {CLAY}
    )
    without_weights = sorted(named - set(unit_weights))
    if without_weights:
        raise ValueError(
            "These soil types have no unit weights: " + ", ".join(without_weights) + "."
        )

    ordered = _in_order(layers)
    if ordered:
        soil_types = [_standing_soil_type(layer.soil_types) for layer in ordered]
        # The first layer is taken up to the surface.
        tops = [0.0] + [layer.top_m for layer in ordered[1:]]
    else:
        soil_types = [CLAY]
        tops = [0.0]
    bottoms = [*tops[1:], math.inf]

    total_stress_kpa = 0.0
    for top_m, bottom_m, soil_type in zip(tops, bottoms, soil_types, strict=True):
        if top_m >= depth_m:
            break
        bottom_m = min(bottom_m, depth_m)
        unsaturated, saturated = unit_weights[soil_type]
        above_water_m = max(0.0, min(bottom_m, water_depth_m) - top_m)
        below_water_m = max(0.0, bottom_m - max(top_m, water_depth_m))
        total_stress_kpa += unsaturated * above_water_m + saturated * below_water_m
    pore_pressure_kpa = WATER_UNIT_WEIGHT_KN_PER_M3 * max(0.0, depth_m - water_depth_m)
    return total_stress_kpa - pore_pressure_kpa


def n60(
    n_value: float,
    depth_m: float,
    *,
    energy_ratio_percent: float,
    borehole_diameter_mm: float,
) -> float:
    """Correct a test's blow count to an energy ratio of 60 %.

    ``N60 = N (ER/60) CB CR`` by Youd and Idriss (2001), Table 2, p. 300.
    CR is the table's rod-length factor, the rod length taken as the test's
    depth: 0.75 under 3 m, 0.8 from 3 m, 0.85 from 4 m, 0.95 from 6 m, 1.0
    from 10 m. The table gives no CB between its three borehole diameters;
    the package gives a diameter the factor of the nearest of the three (a
    choice of commit b80385e): 1.0 under 133 mm, 1.05 from 133 mm, 1.15 from
    175 mm. There is no sampler
    correction and no overburden correction, and the result is not rounded.

    Parameters
    ----------
    n_value : float
        The blow count N: a finite number, 0 or more.
    depth_m : float
        The depth of the test: a finite number, 0 or more.
    energy_ratio_percent : float
        The energy ratio of the hammer: a finite number above 0.
    borehole_diameter_mm : float
        The diameter of the borehole: a finite number above 0.

    Returns
    -------
    float
        N60.

    Raises
    ------
    ValueError
        If N or the depth is not a finite number of 0 or more, or the energy
        ratio or the diameter is not a finite number above 0.
    """
    require_finite(n_value, "N", above_zero=False)
    require_finite(depth_m, "The depth of a test", above_zero=False)
    require_finite(energy_ratio_percent, "The energy ratio", above_zero=True)
    require_finite(borehole_diameter_mm, "The borehole diameter", above_zero=True)
    energy_factor = energy_ratio_percent / _REFERENCE_ENERGY_RATIO_PERCENT
    borehole_factor = _BOREHOLE_DIAMETER_FACTORS[
        bisect.bisect_right(_BOREHOLE_DIAMETER_FROM_MM, borehole_diameter_mm)
    ]
    rod_factor = _ROD_LENGTH_FACTORS[bisect.bisect_right(_ROD_LENGTH_FROM_M, depth_m)]
    return n_value * energy_factor * borehole_factor * rod_factor


def _in_order(layers: Iterable[Layer]) -> list[Layer]:
    """Put a log's layers in order of top, those that share a top made one.

    Parameters
    ----------
    layers : Iterable[Layer]
        The layers, in any order; read once.

    Returns
    -------
    list[Layer]
        One layer a top, in order of top, naming the soil types of every
        layer given with that top, each once and in alphabetical order, with
        the deepest of their stated bottoms (none if none states one).
    """
    soil_types_at: dict[float, set[str]] = {}
    bottoms_at: dict[float, list[float]] = {}
    for layer in layers:
        soil_types_at.setdefault(layer.top_m, set()).update(layer.soil_types)
        bottoms = bottoms_at.setdefault(layer.top_m, [])
        if layer.bottom_m is not None:
            bottoms.append(layer.bottom_m)
    return [
        Layer(
            top_m,
            tuple(sorted(soil_types_at[top_m])),
            max(bottoms_at[top_m], default=None),
        )
        for top_m in sorted(soil_types_at)
    ]


def _index_of_the_layer_at(depth_m: float, ordered: list[Layer]) -> int:
    """Give the position of the layer a depth lies in, by the layers' tops.

    Parameters
    ----------
    depth_m : float
        The depth.
    ordered : list[Layer]
        The layers, as ``_in_order`` gives them.

    Returns
    -------
    int
        The position of the last layer whose top is at or above the depth;
        -1 if the depth lies above the first top or there are no layers.
    """
    return bisect.bisect_right([layer.top_m for layer in ordered], depth_m) - 1


def _standing_soil_type(soil_types: tuple[str, ...]) -> str:
    """Give the soil type that stands for a layer.

    Parameters
    ----------
    soil_types : tuple[str, ...]
        The soil types the log names for the layer, one or more.

    Returns
    -------
    str
        The finest of clay, silt, sand and gravel named; if none of the four
        is, the first of the names in alphabetical order, so that the order
        they are given in plays no part.
    """
    for soil_type in _FINEST_FIRST:
        if soil_type in soil_types:
            return soil_type
    return min(soil_types)
