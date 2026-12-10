"""Which value stands for each input of a Vs30 estimate, and where it came from.

Each input of an estimate may be given by the file, by a model, or by neither,
and the estimate takes the first that exists in a fixed order and keeps the
name of the rung it took (its origin), so that a reader of the output can tell
a measured groundwater depth from a default one. The functions are pure: they
take plain values and return plain values, and ``None`` means that the file
gives none. A value that is NaN is treated like ``None`` on every rung, and so
is a value that cannot be one (a depth below 0, a net area ratio outside
(0, 1], an energy ratio outside (0, 150], a diameter not above 0).
:func:`tests_chosen` also says which SPT tests of a borehole are used, and
with what N.

Where it sits in a run: in ``gex vs30``, ``estimate.estimates_of_a_sounding``
and ``estimate.estimates_of_a_borehole`` call these functions for each test.
``shape.py`` takes the words of the origins from here.

When you would change it: when the order of the sources of an input changes
(docs/methods/vs30.md, rule 2), or the rule for a refused test or an N
above the limit (rule 4). The defaults themselves are settings under
``[parameters.vs30]``.

Be careful: the words of an origin are stored, in the columns of
``vs30_input`` that end in ``_origin``. ``tests/vs30/test_inputs.py`` pins
the order of the rungs.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from geotech_extract.parameters import MAX_ENERGY_RATIO_PERCENT, Vs30Parameters

MEASURED = "measured or stated"
ASSUMED = "assumed by the author"
NOT_ENCOUNTERED = "not encountered"
MODEL = "model"
DEFAULT = "default"
FROM_THE_FILE = "the file"
FROM_THE_TESTS = "the tests"

# Water that was not met lies just below the deepest reading.
_NOT_ENCOUNTERED_MARGIN_M = 0.01
_N_VALUE_OF_A_FIRM_TEST = 50.0


@dataclass(frozen=True)
class Chosen:
    """A value that stands for an input, and the rung it came from.

    Attributes
    ----------
    value : float
        The value, in the unit of the input.
    origin : str
        One of the origin words of this module.
    """

    value: float
    origin: str


@dataclass(frozen=True)
class SptTest:
    """One SPT test as read from a borehole.

    Attributes
    ----------
    depth_m : float
        Depth of the test below the ground, in metres.
    n_value : float or None
        The blow count the file gives, if any.
    refusal : str or None
        Any text that says the test was refused (or its main drive stopped
        short); an empty string is not a refusal.
    """

    depth_m: float
    n_value: float | None
    refusal: str | None


@dataclass(frozen=True)
class TestsChosen:
    """The tests of a borehole that are used, and the counts of those that are not.

    Attributes
    ----------
    depth_m : tuple of float
        Depths of the tests used, in order of depth.
    n_value : tuple of float
        The N that stands for each of them.
    refused : int
        Tests counted at the refused-test N.
    n_50_or_more : int
        Tests used whose own N, before the limit, was 50 or more.
    n_zero : int
        Tests used whose N is 0: the sampler sank with no blow. The
        estimates leave out those whose soil lets no sampler sink
        (``spt.SAMPLER_CANNOT_SINK``), which is not known here.
    unusable : int
        Tests left out for no N and no refusal, an N below 0 or NaN, or a
        depth that is not finite and above 0.
    """

    depth_m: tuple[float, ...]
    n_value: tuple[float, ...]
    refused: int
    n_50_or_more: int
    n_zero: int
    unusable: int


def _water_or_none(depth_m: float | None) -> float | None:
    """Return a water depth if it is finite and 0 or more, else None.

    Parameters
    ----------
    depth_m : float or None
        The depth in metres.

    Returns
    -------
    float or None
        The depth, or None where it is no value.
    """
    if depth_m is None or not math.isfinite(depth_m) or depth_m < 0:
        return None
    return depth_m


def water_depth_of_a_sounding(
    *,
    measured_m: float | None,
    assumed_m: float | None,
    not_encountered: bool,
    deepest_reading_m: float,
    modelled_m: float | None,
    parameters: Vs30Parameters,
) -> Chosen:
    """Choose the groundwater depth of a CPT sounding.

    The rungs, in order: the measured depth, the depth the file's author
    assumed, water not encountered (just below the deepest reading), the
    model's depth, the default. A depth below 0 or NaN is no value.

    Parameters
    ----------
    measured_m : float or None
        Measured or stated depth of the water, in metres.
    assumed_m : float or None
        Depth assumed by the author, in metres.
    not_encountered : bool
        Whether the file says that no water was met.
    deepest_reading_m : float
        Depth of the deepest reading, in metres; finite and above 0.
    modelled_m : float or None
        The model's depth of the water, in metres.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    Chosen
        Depth in metres, 0 or more, and its origin.

    Raises
    ------
    ValueError
        If ``deepest_reading_m`` is not finite and above 0.
    """
    if not (math.isfinite(deepest_reading_m) and deepest_reading_m > 0):
        raise ValueError(
            f"deepest_reading_m must be finite and above 0, got {deepest_reading_m}"
        )
    for depth_m, origin in ((measured_m, MEASURED), (assumed_m, ASSUMED)):
        depth = _water_or_none(depth_m)
        if depth is not None:
            return Chosen(depth, origin)
    if not_encountered:
        return Chosen(deepest_reading_m + _NOT_ENCOUNTERED_MARGIN_M, NOT_ENCOUNTERED)
    modelled = _water_or_none(modelled_m)
    if modelled is not None:
        return Chosen(modelled, MODEL)
    return Chosen(parameters.default_water_depth_cpt_m, DEFAULT)


def water_depth_of_a_borehole(
    *,
    measured_m: float | None,
    modelled_m: float | None,
    parameters: Vs30Parameters,
) -> Chosen:
    """Choose the groundwater depth of a borehole.

    The rungs, in order: the measured depth, the model's depth, the default.
    A depth below 0 or NaN is no value.

    Parameters
    ----------
    measured_m : float or None
        Measured or stated depth of the water, in metres.
    modelled_m : float or None
        The model's depth of the water, in metres.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    Chosen
        Depth in metres, 0 or more, and its origin.
    """
    for depth_m, origin in ((measured_m, MEASURED), (modelled_m, MODEL)):
        depth = _water_or_none(depth_m)
        if depth is not None:
            return Chosen(depth, origin)
    return Chosen(parameters.default_water_depth_borehole_m, DEFAULT)


def net_area_ratio(of_the_file: float | None, parameters: Vs30Parameters) -> Chosen:
    """Choose the net area ratio of a cone.

    Parameters
    ----------
    of_the_file : float or None
        The file's ratio; outside (0, 1] or NaN is no value.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    Chosen
        The file's ratio, or the default.
    """
    if of_the_file is not None and 0 < of_the_file <= 1:
        return Chosen(of_the_file, FROM_THE_FILE)
    return Chosen(parameters.default_net_area_ratio, DEFAULT)


def _energy_or_none(percent: float | None) -> float | None:
    """Return an energy ratio if it lies in (0, 150], else None.

    Parameters
    ----------
    percent : float or None
        The energy ratio in percent.

    Returns
    -------
    float or None
        The ratio, or None where it is no value.
    """
    if percent is not None and 0 < percent <= MAX_ENERGY_RATIO_PERCENT:
        return percent
    return None


def energy_ratio(
    of_the_borehole: float | None,
    of_the_tests: Sequence[float | None],
    parameters: Vs30Parameters,
) -> Chosen:
    """Choose the hammer's energy ratio of a borehole.

    The rungs, in order: the borehole's value; the tests' own value where
    every test that has one has the same; the default. A value that is NaN or
    not in (0, 150] is no value.

    Parameters
    ----------
    of_the_borehole : float or None
        The borehole's energy ratio, in percent.
    of_the_tests : sequence of float or None
        The energy ratio of each test, in percent.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    Chosen
        Energy ratio in percent, and its origin.
    """
    borehole = _energy_or_none(of_the_borehole)
    if borehole is not None:
        return Chosen(borehole, FROM_THE_FILE)
    values = {v for v in map(_energy_or_none, of_the_tests) if v is not None}
    if len(values) == 1:
        return Chosen(values.pop(), FROM_THE_TESTS)
    return Chosen(parameters.default_hammer_energy_ratio_percent, DEFAULT)


def borehole_diameter(of_the_file: float | None, parameters: Vs30Parameters) -> Chosen:
    """Choose the diameter of a borehole.

    Parameters
    ----------
    of_the_file : float or None
        The file's diameter in millimetres; NaN or not above 0 is no value.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    Chosen
        Diameter in millimetres, and its origin.
    """
    if of_the_file is not None and of_the_file > 0:
        return Chosen(of_the_file, FROM_THE_FILE)
    return Chosen(parameters.default_borehole_diameter_mm, DEFAULT)


def tests_chosen(tests: Sequence[SptTest], parameters: Vs30Parameters) -> TestsChosen:
    """Choose which SPT tests are used, and the N that stands for each.

    The rules for one test, in order: a depth that is not finite and above 0
    makes it unusable; any non-empty refusal text counts it at the refused-test
    N; no N makes it unusable; an N of 0 stands and is counted (Kwak et al.
    2015 have a model for it, Brandenberg et al. 2010 none; the estimates
    take it as no count where the soil lets no sampler sink); an N below 0 or
    NaN makes it unusable; otherwise its N stands, limited to the largest N
    used. The tests used are sorted by depth, equal depths keeping the order
    given.

    Parameters
    ----------
    tests : sequence of SptTest
        The borehole's tests.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    TestsChosen
        The tests used and the counts of the others.
    """
    used: list[tuple[float, float]] = []
    refused = n_50_or_more = n_zero = unusable = 0
    for test in tests:
        if not (math.isfinite(test.depth_m) and test.depth_m > 0):
            unusable += 1
            continue
        own = test.n_value
        if test.refusal:
            refused += 1
            used.append((test.depth_m, parameters.refused_test_n_value))
        elif own is None:
            unusable += 1
            continue
        elif own == 0:
            n_zero += 1
            used.append((test.depth_m, 0.0))
        elif not own > 0:  # below 0 or NaN
            unusable += 1
            continue
        else:
            used.append((test.depth_m, min(own, parameters.max_n_value)))
        if own is not None and own >= _N_VALUE_OF_A_FIRM_TEST:
            n_50_or_more += 1
    used.sort(key=lambda pair: pair[0])
    return TestsChosen(
        depth_m=tuple(d for d, _ in used),
        n_value=tuple(n for _, n in used),
        refused=refused,
        n_50_or_more=n_50_or_more,
        n_zero=n_zero,
        unusable=unusable,
    )
