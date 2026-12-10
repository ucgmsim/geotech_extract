"""The Vs30 estimates of one sounding and of one borehole.

Everything the run reads of one CPT sounding (``Sounding``) or one borehole
(``Borehole``) goes in. Out come its row of inputs (``InputRow``: the value
that stood for each input and where it came from, and the counts of what was
used and what was left out) and its estimates (``Estimate``): one for every
combination of a Vs correlation and a Vs30 method, each with its outcome, so
that a sounding gives 7 x 3 = 21 rows and a borehole 2 x 3 = 6, always. The
outcome is ``estimated``, ``not eligible`` or ``failed``.

Where it sits in a run: in ``gex vs30``, the worker processes of ``run.py``
call :func:`estimates_of_a_sounding` and :func:`estimates_of_a_borehole` for
each test, and ``store.write`` writes what they give. They take each input
from ``inputs.py``, the readings of a sounding from ``cone.py``, the N60, the
soil and the stress of a test of a borehole from ``spt.py``, the Vs of each
correlation from ``cone_correlations.py`` and ``spt_correlations.py``, and
Vs30 from ``profile.py``.

When you would change it: when a rule of an estimate changes, such as the
bounds on a Vs, the limits on a profile's start and gaps, or which tests of a
borehole are used. The page docs/methods/vs30.md says why each rule is as it
is, and who decided it.

Be careful: the words of a reason are stored, in ``vs30_estimate.reason``,
and the run prints how many estimates have each reason.
``tests/vs30/test_estimate.py`` pins the rules.

The details follow. A correlation's profile is the Vs it gives at each
reading of a sounding or each test of a borehole. A Vs that is not a finite
number within ``Vs30Parameters.vs_bounds_m_per_s`` is not a velocity and is
left out of the profile: the printed equations have no bound of their own
near the surface, where the first step of the stepped normalisation, ``Q = (q - sv)/s'v``,
grows without limit as the effective stress goes to 0 (Hegazy and Mayne's Vs
is 1e5 m/s and more a centimetre below the ground in a soil of high friction
ratio). The profile goes to ``profile.vs30_of``, whose reasons become the
outcome ``not eligible``. An arithmetic error or an error of a value raised
while one correlation's profile or its Vs30 is made is that correlation's
outcome ``failed``, on its three rows alone. Nothing here reads or writes a
database.

The profile is averaged as a staircase: the first reading's Vs is held from
the surface down to it, and each reading's halfway to its neighbours. Last of
all, an estimate whose profile starts below
``Vs30Parameters.max_profile_start_m``, or else has a gap wider than
``Vs30Parameters.max_profile_gap_m`` within the depth the estimate averages
to (30 m directly, d for the Boore methods), would rest on that assumption
over several metres: it is withheld, ``not eligible`` with the limit's value in its
reason (``reason_of_a_deep_start``, ``reason_of_a_wide_gap``), and keeps the
figures of its profile. A value at a limit is within it; ``inf`` is no limit.
"""

import dataclasses
import functools
import itertools
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from geotech_extract.parameters import Vs30Parameters
from geotech_extract.vs30 import spt
from geotech_extract.vs30.cone import cone_state, readings_kept
from geotech_extract.vs30.cone_correlations import (
    CONE_CORRELATIONS,
    NEEDS_PORE_PRESSURE,
)
from geotech_extract.vs30.inputs import (
    Chosen,
    SptTest,
    TestsChosen,
    borehole_diameter,
    energy_ratio,
    net_area_ratio,
    tests_chosen,
    water_depth_of_a_borehole,
    water_depth_of_a_sounding,
)
from geotech_extract.vs30.profile import VS30_METHODS, averaged_to_m, vs30_of
from geotech_extract.vs30.spt import Layer
from geotech_extract.vs30.spt_correlations import (
    SPT_CORRELATIONS,
    brandenberg_2010,
    kwak_2015,
)

ESTIMATED, NOT_ELIGIBLE, FAILED = "estimated", "not eligible", "failed"
CPT, BOREHOLE = "cpt", "borehole"
NO_PORE_PRESSURE = "no pore pressure"

# The soils a borehole's log may name that are not counted as another soil.
_FOUR_SOILS = frozenset({spt.SAND, spt.SILT, spt.CLAY, spt.GRAVEL})

# ``water_depth_of_a_sounding`` checks the depth of the deepest reading even
# where the rung "not encountered" is not asked for, and reads it only then. A
# sounding with no reading kept cannot take that rung, and gives this depth,
# which is never read.
_NO_READING_DEPTH_M = 1.0


@dataclass(frozen=True)
class Estimate:
    """The Vs30 of one sounding or borehole by one combination, or why none.

    Parameters
    ----------
    vs_method : str
        The correlation that gave the Vs profile.
    vs30_method : str
        The method that made Vs30 of the profile: one of
        ``profile.VS30_METHODS``.
    outcome : str
        ``estimated``, ``not eligible`` or ``failed``.
    reason : str | None
        Why there is no estimate; None where there is one.
    vs30_m_per_s : float | None
        The estimate; None where there is none.
    ln_stddev : float | None
        The standard deviation of ln Vs30; None where there is no estimate.
    profile_depth_m : float | None
        The depth of the deepest reading or test with a Vs within the bounds
        by this correlation; None if there is none.
    profile_top_m : float | None
        The depth of the shallowest such reading or test, whose Vs the
        profile holds from the surface down to it; None if there is none.
    largest_gap_m : float | None
        The largest distance between two successive such readings or tests,
        across which each one's Vs is held to their midpoint, within the
        depth the Vs30 method averages to (``_Extent.largest_gap_m``); None
        where no gap lies within it.
    readings_used : int
        How many readings or tests have a Vs within the bounds by this
        correlation: the readings of its profile.
    """

    vs_method: str
    vs30_method: str
    outcome: str
    reason: str | None
    vs30_m_per_s: float | None
    ln_stddev: float | None
    profile_depth_m: float | None
    profile_top_m: float | None
    largest_gap_m: float | None
    readings_used: int


@dataclass(frozen=True, eq=False)
class Sounding:
    """What the run reads of one CPT sounding.

    The readings are arrays, one value a reading, in the units of the
    database; they are not changed. Two soundings are equal only if they are
    the same object.

    Parameters
    ----------
    cpt_id : int
        The sounding's id.
    record_id : int
        The id of its record.
    depth_m : np.ndarray
        The depth of each reading.
    qc_mpa : np.ndarray
        The cone resistance of each reading.
    fs_mpa : np.ndarray
        The sleeve friction of each reading.
    u2_mpa : np.ndarray
        The pore pressure behind the cone of each reading; not-a-number
        where there is none.
    net_area_ratio : float | None
        The net area ratio of the cone the file gives; None if it gives none.
    measured_water_depth_m : float | None
        The depth of the water measured or stated in the file.
    assumed_water_depth_m : float | None
        The depth of the water the file's author assumed.
    water_not_encountered : bool
        Whether the file says that no water was met.
    modelled_water_depth_m : float | None
        The model's depth of the water at the sounding.
    predrill_depth_m : float | None
        The depth to which the ground was drilled out before the sounding, as
        the curated database holds it; None if it holds none.
    """

    cpt_id: int
    record_id: int
    depth_m: np.ndarray
    qc_mpa: np.ndarray
    fs_mpa: np.ndarray
    u2_mpa: np.ndarray
    net_area_ratio: float | None
    measured_water_depth_m: float | None
    assumed_water_depth_m: float | None
    water_not_encountered: bool
    modelled_water_depth_m: float | None
    predrill_depth_m: float | None


@dataclass(frozen=True)
class Borehole:
    """What the run reads of one borehole.

    Parameters
    ----------
    borehole_id : int
        The borehole's id.
    record_id : int
        The id of its record.
    tests : tuple[SptTest, ...]
        Its SPT tests, in any order.
    layers : tuple[Layer, ...]
        The layers of its log, in any order, each with its bottom where the
        log states it; none if it has no log.
    energy_ratio_percent : float | None
        The hammer's energy ratio the file gives for the borehole.
    energy_ratio_of_tests : tuple[float | None, ...]
        The energy ratio the file gives for each test, if any.
    diameter_mm : float | None
        The borehole's diameter the file gives.
    measured_water_depth_m : float | None
        The depth of the water measured or stated in the file.
    modelled_water_depth_m : float | None
        The model's depth of the water at the borehole.
    """

    borehole_id: int
    record_id: int
    tests: tuple[SptTest, ...]
    layers: tuple[Layer, ...]
    energy_ratio_percent: float | None
    energy_ratio_of_tests: tuple[float | None, ...]
    diameter_mm: float | None
    measured_water_depth_m: float | None
    modelled_water_depth_m: float | None


@dataclass(frozen=True, kw_only=True)
class InputRow:
    """One row of ``vs30_input``: what one sounding's or borehole's estimates took.

    A field is None where it is of the other kind of test, and is not given.

    Parameters
    ----------
    test_kind : str
        ``cpt`` or ``borehole``.
    test_id : int
        The sounding's or the borehole's id.
    record_id : int
        The id of its record.
    water_depth_m : float
        The depth of the water taken.
    water_depth_origin : str
        Where it came from: an origin word of ``inputs``.
    net_area_ratio : float | None
        Of a sounding: the net area ratio of the cone taken.
    net_area_ratio_origin : str | None
        Of a sounding: where it came from.
    hammer_energy_ratio_percent : float | None
        Of a borehole: the hammer's energy ratio taken.
    hammer_energy_ratio_origin : str | None
        Of a borehole: where it came from.
    borehole_diameter_mm : float | None
        Of a borehole: the diameter taken.
    borehole_diameter_origin : str | None
        Of a borehole: where it came from.
    readings_used : int
        A sounding's readings kept; a borehole's tests used.
    readings_left_out : int
        A sounding's readings not kept, those of ``readings_above_predrill``
        among them; a borehole's tests left out (those of ``tests_unusable``
        and of ``tests_with_n_zero_not_used``).
    readings_above_predrill : int | None
        Of a sounding: the readings that would be kept but for its predrill
        depth, which lie above it and are left out.
    readings_with_default_unit_weight : int | None
        Of a sounding: the readings kept that were given the default unit
        weight.
    readings_without_pore_pressure : int | None
        Of a sounding: the readings kept with no u2, where qc stands for qt
        in every correlation but Robertson (2009).
    deepest_reading_m : float | None
        The depth of the deepest reading kept or test used; None if none.
    tests_refused : int | None
        Of a borehole: the tests counted at the refused test's N.
    tests_with_n_50_or_more : int | None
        Of a borehole: the tests used whose own N was 50 or more.
    tests_with_n_zero : int | None
        Of a borehole: the tests whose N is 0. Where a sampler can sink they
        are used, and have a Vs by Kwak et al. (2015) and none by
        Brandenberg et al. (2010); where it cannot, they are those of
        ``tests_with_n_zero_not_used``.
    tests_with_n_zero_not_used : int | None
        Of a borehole: the tests whose N is 0 that stand in a soil type
        through which no sampler sinks under its own weight
        (``spt.SAMPLER_CANNOT_SINK``): such a zero is taken as no count, and
        the test is left out.
    tests_unusable : int | None
        Of a borehole: the tests left out for no N and no refusal, or no
        depth above 0.
    tests_in_gravel : int | None
        Of a borehole: the tests used whose soil type is gravel.
    tests_in_other_soil : int | None
        Of a borehole: the tests used whose soil type is none of sand, silt,
        clay and gravel.
    tests_in_layer_of_several_soils : int | None
        Of a borehole: the tests used in a layer whose log names more than
        one soil type.
    tests_in_a_gap_of_the_log : int | None
        Of a borehole: the tests used that lie below the stated bottom of
        the layer they are given to and above the next layer's top.
    tests_outside_the_log : int | None
        Of a borehole: the tests used above the first layer's top or below
        the stated bottom of the last layer.
    has_soil_log : int | None
        Of a borehole: 1 if it has a log, 0 if not.
    """

    test_kind: str
    test_id: int
    record_id: int
    water_depth_m: float
    water_depth_origin: str
    net_area_ratio: float | None = None
    net_area_ratio_origin: str | None = None
    hammer_energy_ratio_percent: float | None = None
    hammer_energy_ratio_origin: str | None = None
    borehole_diameter_mm: float | None = None
    borehole_diameter_origin: str | None = None
    readings_used: int
    readings_left_out: int
    readings_above_predrill: int | None = None
    readings_with_default_unit_weight: int | None = None
    readings_without_pore_pressure: int | None = None
    deepest_reading_m: float | None
    tests_refused: int | None = None
    tests_with_n_50_or_more: int | None = None
    tests_with_n_zero: int | None = None
    tests_with_n_zero_not_used: int | None = None
    tests_unusable: int | None = None
    tests_in_gravel: int | None = None
    tests_in_other_soil: int | None = None
    tests_in_layer_of_several_soils: int | None = None
    tests_in_a_gap_of_the_log: int | None = None
    tests_outside_the_log: int | None = None
    has_soil_log: int | None = None


# The place of a test of a borehole with no log: clay, in no gap and in no
# layer of several soils, outside nothing.
_WITHOUT_A_LOG = spt.PlaceInTheLog(
    spt.CLAY,
    of_several=False,
    above_the_log=False,
    in_a_gap=False,
    below_the_log=False,
)


def estimates_of_a_sounding(
    sounding: Sounding, parameters: Vs30Parameters
) -> tuple[InputRow, tuple[Estimate, ...]]:
    """Estimate the Vs30 of one sounding by every combination.

    The readings kept are those of ``cone.readings_kept``, which leaves out
    those above the sounding's predrill depth where it is a finite number
    above 0: the depth is taken as given, not judged against the trace. The
    sounding is then estimated as a trace that begins at its first reading at
    or below that depth. The depth of the water and the net area ratio are
    chosen by ``inputs``; water not encountered lies just below the deepest
    reading kept, so a sounding with no reading kept cannot take that rung.
    The readings kept are taken in by ``cone.cone_state`` and each of the
    seven correlations gives its profile. Robertson (2009), which needs a pore
    pressure, has no estimate (``no pore pressure``) where no reading kept
    has a u2. A sounding with no reading kept (a predrill depth below the
    whole trace leaves none) has no state: every correlation's profile is
    empty.

    Parameters
    ----------
    sounding : Sounding
        What the run reads of the sounding.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    tuple[InputRow, tuple[Estimate, ...]]
        The sounding's row of inputs, and its 21 estimates: the correlations
        in the order of ``CONE_CORRELATIONS``, each with the methods in the
        order of ``VS30_METHODS``.

    Raises
    ------
    ValueError
        If the readings are not arrays of one dimension and one length.
    """
    depth_m, qc_mpa, fs_mpa, u2_mpa = _readings_of(sounding)
    kept = readings_kept(depth_m, qc_mpa, predrill_depth_m=sounding.predrill_depth_m)
    readings_above_predrill = readings_kept(depth_m, qc_mpa).size - kept.size
    readings_left_out = depth_m.size - kept.size
    readings_used = kept.size
    deepest_m = float(depth_m[kept[-1]]) if kept.size else None
    water = water_depth_of_a_sounding(
        measured_m=sounding.measured_water_depth_m,
        assumed_m=sounding.assumed_water_depth_m,
        not_encountered=sounding.water_not_encountered and deepest_m is not None,
        deepest_reading_m=_NO_READING_DEPTH_M if deepest_m is None else deepest_m,
        modelled_m=sounding.modelled_water_depth_m,
        parameters=parameters,
    )
    area = net_area_ratio(sounding.net_area_ratio, parameters)

    if deepest_m is None:
        no_reading = np.empty(0)
        estimates = tuple(
            estimate
            for name in CONE_CORRELATIONS
            for estimate in _estimates_of_a_profile(
                name, no_reading, lambda: no_reading, parameters
            )
        )
        readings_with_default_unit_weight = 0
        readings_without_pore_pressure = 0
    else:
        # The readings kept, in order of depth, every one of which cone_state
        # keeps by the same rule: its arrays are those readings, in this order.
        state = cone_state(
            depth_m[kept],
            qc_mpa[kept],
            fs_mpa[kept],
            u2_mpa[kept],
            net_area_ratio=area.value,
            water_depth_m=water.value,
        )
        no_pore_pressure = state.readings_without_pore_pressure == readings_used
        estimates = tuple(
            estimate
            for name, correlation in CONE_CORRELATIONS.items()
            for estimate in (
                _not_eligible(name, NO_PORE_PRESSURE)
                if no_pore_pressure and name in NEEDS_PORE_PRESSURE
                else _estimates_of_a_profile(
                    name,
                    state.depth_m,
                    functools.partial(correlation, state),
                    parameters,
                )
            )
        )
        readings_with_default_unit_weight = state.readings_with_default_unit_weight
        readings_without_pore_pressure = state.readings_without_pore_pressure

    row = InputRow(
        test_kind=CPT,
        test_id=sounding.cpt_id,
        record_id=sounding.record_id,
        water_depth_m=float(water.value),
        water_depth_origin=water.origin,
        net_area_ratio=float(area.value),
        net_area_ratio_origin=area.origin,
        readings_used=readings_used,
        readings_left_out=readings_left_out,
        readings_above_predrill=readings_above_predrill,
        readings_with_default_unit_weight=readings_with_default_unit_weight,
        readings_without_pore_pressure=readings_without_pore_pressure,
        deepest_reading_m=deepest_m,
    )
    return row, estimates


def estimates_of_a_borehole(
    borehole: Borehole, parameters: Vs30Parameters
) -> tuple[InputRow, tuple[Estimate, ...]]:
    """Estimate the Vs30 of one borehole by every combination.

    The tests used, and the N that stands for each, are chosen by
    ``inputs.tests_chosen``; the depth of the water, the hammer's energy
    ratio and the diameter by ``inputs``. Each test's N60 is by ``spt.n60``,
    its effective stress is taken at its depth plus
    ``spt_stress_depth_offset_m``, and its soil type is that of the layer it
    lies in by the tops (``spt.place_in_the_log``): a layer runs from its
    top to the next layer's top and the last runs on downward, so a test in
    a gap of the log takes the layer above, a test above the first top the
    first layer's soil and a test below the last layer's stated bottom the
    last layer's. A test in a gap is counted, and a test above or below the
    log is counted as outside it; below a layer that states no bottom
    neither can be told, and nothing is counted. With no log the soil is
    clay. Kwak et al. (2015) take the N that stands for the test, so a
    refused test, counted at the refused test's N, takes their refusal row,
    and a test with an N of 0 their model for a sampler that sank with no
    blow (Table 4). Brandenberg et al. (2010) have no value at an N of 0:
    such a test is left out of their profile, and is no failure. An N of 0
    is taken as a sampler that sank only where the soil type that stands
    for the test lets one sink under its own weight
    (``spt.SAMPLER_CAN_SINK``; clay where there is no log). Elsewhere
    (``spt.SAMPLER_CANNOT_SINK``) the zero is taken as no count, and the
    test is left out, of both correlations and of the tests used, as a
    test with no N is: counted in ``tests_with_n_zero_not_used`` and
    ``readings_left_out``, not in ``tests_unusable``.

    Parameters
    ----------
    borehole : Borehole
        What the run reads of the borehole.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    tuple[InputRow, tuple[Estimate, ...]]
        The borehole's row of inputs, and its 6 estimates: the correlations
        in the order of ``SPT_CORRELATIONS``, each with the methods in the
        order of ``VS30_METHODS``.
    """
    chosen = tests_chosen(borehole.tests, parameters)
    water = water_depth_of_a_borehole(
        measured_m=borehole.measured_water_depth_m,
        modelled_m=borehole.modelled_water_depth_m,
        parameters=parameters,
    )
    energy = energy_ratio(
        borehole.energy_ratio_percent, borehole.energy_ratio_of_tests, parameters
    )
    diameter = borehole_diameter(borehole.diameter_mm, parameters)
    places = tuple(
        spt.place_in_the_log(depth_m, borehole.layers)
        if borehole.layers
        else _WITHOUT_A_LOG
        for depth_m in chosen.depth_m
    )
    chosen, places, zeros_not_used = _without_a_zero_where_no_sampler_sinks(
        chosen, places
    )
    depth_m = np.array(chosen.depth_m, dtype=float)
    estimates = tuple(
        estimate
        for name in SPT_CORRELATIONS
        for estimate in _estimates_of_a_profile(
            name,
            depth_m,
            functools.partial(
                _spt_profile,
                _SPT_VS[name],
                chosen,
                places,
                borehole.layers,
                water=water,
                energy=energy,
                diameter=diameter,
                parameters=parameters,
            ),
            parameters,
        )
    )
    row = InputRow(
        test_kind=BOREHOLE,
        test_id=borehole.borehole_id,
        record_id=borehole.record_id,
        water_depth_m=float(water.value),
        water_depth_origin=water.origin,
        hammer_energy_ratio_percent=float(energy.value),
        hammer_energy_ratio_origin=energy.origin,
        borehole_diameter_mm=float(diameter.value),
        borehole_diameter_origin=diameter.origin,
        readings_used=len(chosen.depth_m),
        readings_left_out=chosen.unusable + zeros_not_used,
        deepest_reading_m=max(chosen.depth_m, default=None),
        tests_refused=chosen.refused,
        tests_with_n_50_or_more=chosen.n_50_or_more,
        tests_with_n_zero=chosen.n_zero,
        tests_with_n_zero_not_used=zeros_not_used,
        tests_unusable=chosen.unusable,
        tests_in_gravel=sum(place.soil_type == spt.GRAVEL for place in places),
        tests_in_other_soil=sum(place.soil_type not in _FOUR_SOILS for place in places),
        tests_in_layer_of_several_soils=sum(place.of_several for place in places),
        tests_in_a_gap_of_the_log=sum(place.in_a_gap for place in places),
        tests_outside_the_log=sum(
            place.above_the_log or place.below_the_log for place in places
        ),
        has_soil_log=int(bool(borehole.layers)),
    )
    return row, estimates


def withheld_by_the_limits(
    profile_top_m: float | None,
    largest_gap_m: float | None,
    parameters: Vs30Parameters,
) -> str | None:
    """Give why the limits withhold a profile's estimates, if they do.

    The start is checked first, then the gaps; a value at a limit is within
    it, and ``inf`` is no limit. Only an estimate that would otherwise be
    made is withheld: ``_estimates_of_a_profile`` asks this last of all.

    Parameters
    ----------
    profile_top_m : float | None
        The depth of the profile's first reading; None if it has none.
    largest_gap_m : float | None
        The largest gap of the profile within the depth the estimate averages
        to; None where there is none.
    parameters : Vs30Parameters
        The step's parameters, with the limits.

    Returns
    -------
    str | None
        The reason of the first limit the profile goes beyond
        (``reason_of_a_deep_start``, ``reason_of_a_wide_gap``); None if it
        goes beyond neither.
    """
    if profile_top_m is not None and profile_top_m > parameters.max_profile_start_m:
        return reason_of_a_deep_start(parameters.max_profile_start_m)
    if largest_gap_m is not None and largest_gap_m > parameters.max_profile_gap_m:
        return reason_of_a_wide_gap(parameters.max_profile_gap_m)
    return None


def reason_of_a_deep_start(max_profile_start_m: float) -> str:
    """Give the reason of an estimate withheld because its profile starts too deep.

    Parameters
    ----------
    max_profile_start_m : float
        The limit on the start, as the run set it: a finite number above 0.

    Returns
    -------
    str
        ``the profile starts below <limit> m``, the limit as set: ``3`` for
        3.0, ``2.5`` for 2.5; the same text for every row of a run.
    """
    return f"the profile starts below {limit_as_set(max_profile_start_m)} m"


def reason_of_a_wide_gap(max_profile_gap_m: float) -> str:
    """Give the reason of an estimate withheld because its profile has a wide gap.

    Parameters
    ----------
    max_profile_gap_m : float
        The limit on the gaps, as the run set it: a finite number above 0.

    Returns
    -------
    str
        ``the profile has a gap of more than <limit> m``, the limit as set:
        ``5`` for 5.0, ``2.5`` for 2.5; the same text for every row of a
        run.
    """
    return f"the profile has a gap of more than {limit_as_set(max_profile_gap_m)} m"


def limit_as_set(limit_m: float) -> str:
    """Write a limit on a profile as a user sets it.

    Parameters
    ----------
    limit_m : float
        The limit: a number above 0, or ``inf``.

    Returns
    -------
    str
        ``3`` for 3.0 (a whole number without its point), ``inf`` for no
        limit, and otherwise the shortest text that is the number (``2.5``).
    """
    return str(int(limit_m)) if limit_m.is_integer() else repr(limit_m)


def _without_a_zero_where_no_sampler_sinks(
    chosen: TestsChosen, places: tuple[spt.PlaceInTheLog, ...]
) -> tuple[TestsChosen, tuple[spt.PlaceInTheLog, ...], int]:
    """Leave out each test whose N of 0 stands in ground no sampler sinks through.

    A sampler that sinks with no blow, N = 0, is Kwak et al.'s push (Table
    4, p. 1925). Through a soil type of ``spt.SAMPLER_CANNOT_SINK`` none
    sinks under its own weight: such a zero is taken as no count, and the
    test is left out as a test with no N is.

    Parameters
    ----------
    chosen : TestsChosen
        The tests used and the N that stands for each.
    places : tuple[spt.PlaceInTheLog, ...]
        The place in the log, and the soil taken, of each of them.

    Returns
    -------
    tuple[TestsChosen, tuple[spt.PlaceInTheLog, ...], int]
        The tests used and their places without those tests, in the order
        given; and how many were left out. The counts of ``chosen`` are
        kept: ``n_zero`` counts every test whose N is 0.
    """
    kept = [
        n_value != 0 or place.soil_type in spt.SAMPLER_CAN_SINK
        for n_value, place in zip(chosen.n_value, places, strict=True)
    ]
    if all(kept):
        return chosen, places, 0
    return (
        dataclasses.replace(
            chosen,
            depth_m=tuple(itertools.compress(chosen.depth_m, kept)),
            n_value=tuple(itertools.compress(chosen.n_value, kept)),
        ),
        tuple(itertools.compress(places, kept)),
        kept.count(False),
    )


def _readings_of(
    sounding: Sounding,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Take a sounding's readings as arrays of floats.

    Parameters
    ----------
    sounding : Sounding
        The sounding.

    Returns
    -------
    tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
        Its depths, qc, fs and u2; an array of floats given is not copied.

    Raises
    ------
    ValueError
        If the readings are not arrays of one dimension and one length.
    """
    depth_m, qc_mpa, fs_mpa, u2_mpa = (
        np.asarray(values, dtype=float)
        for values in (
            sounding.depth_m,
            sounding.qc_mpa,
            sounding.fs_mpa,
            sounding.u2_mpa,
        )
    )
    arrays = (depth_m, qc_mpa, fs_mpa, u2_mpa)
    shapes = [values.shape for values in arrays]
    if any(len(shape) != 1 for shape in shapes) or len(set(shapes)) != 1:
        raise ValueError(
            "depth, qc, fs and u2 of a sounding must be arrays of one dimension "
            f"and one length; they have the shapes {', '.join(map(str, shapes))}."
        )
    return depth_m, qc_mpa, fs_mpa, u2_mpa


def _brandenberg_vs(
    n60: float, n_value: float, stress_kpa: float, soil_type: str
) -> float:
    """Give Vs of one test by Brandenberg et al. (2010).

    Parameters
    ----------
    n60 : float
        The test's N60.
    n_value : float
        The N that stands for the test: of 0, the test has no Vs.
    stress_kpa : float
        The vertical effective stress at the test.
    soil_type : str
        The soil type that stands for the test's layer.

    Returns
    -------
    float
        Vs in m/s, with the group of ``spt.BRANDENBERG_GROUP_OF``; not a
        number for a test whose N is 0, which has no value by the equation
        (it takes ln N60) and so is left out of the profile.
    """
    if n_value == 0:
        return math.nan
    return brandenberg_2010(n60, stress_kpa, spt.BRANDENBERG_GROUP_OF[soil_type])


def _kwak_vs(n60: float, n_value: float, stress_kpa: float, soil_type: str) -> float:
    """Give Vs of one test by Kwak et al. (2015).

    Parameters
    ----------
    n60 : float
        The test's N60.
    n_value : float
        The N that stands for the test, which chooses Kwak's model: Table 4
        for an N of 0 (a test whose zero is no count is not given here),
        else a row of Table 3.
    stress_kpa : float
        The vertical effective stress at the test.
    soil_type : str
        The soil type that stands for the test's layer.

    Returns
    -------
    float
        Vs in m/s, with the group of ``spt.KWAK_GROUP_OF``.
    """
    return kwak_2015(n60, n_value, stress_kpa, spt.KWAK_GROUP_OF[soil_type])


# The SPT correlations by name, each as one test's (N60, N, s'v, soil type) to
# Vs; the names are those of ``SPT_CORRELATIONS``.
_SPT_VS: Mapping[str, Callable[[float, float, float, str], float]] = MappingProxyType(
    {"brandenberg_2010": _brandenberg_vs, "kwak_2015": _kwak_vs}
)


def _spt_profile(
    vs_of_a_test: Callable[[float, float, float, str], float],
    chosen: TestsChosen,
    places: tuple[spt.PlaceInTheLog, ...],
    layers: tuple[Layer, ...],
    *,
    water: Chosen,
    energy: Chosen,
    diameter: Chosen,
    parameters: Vs30Parameters,
) -> np.ndarray:
    """Give the Vs of an SPT correlation at each test used.

    Parameters
    ----------
    vs_of_a_test : Callable[[float, float, float, str], float]
        The correlation, as one test's (N60, N, s'v, soil type) to Vs.
    chosen : TestsChosen
        The tests used and the N that stands for each.
    places : tuple[spt.PlaceInTheLog, ...]
        The place in the log, and the soil taken, of each test used.
    layers : tuple[Layer, ...]
        The layers of the log; none if there is no log.
    water : Chosen
        The depth of the water taken.
    energy : Chosen
        The hammer's energy ratio taken.
    diameter : Chosen
        The borehole's diameter taken.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    np.ndarray
        Vs in m/s, one value a test used, in the order of ``chosen``.
    """
    vs_m_per_s = np.empty(len(chosen.depth_m))
    for index, (depth_m, n_value, place) in enumerate(
        zip(chosen.depth_m, chosen.n_value, places, strict=True)
    ):
        n60 = spt.n60(
            n_value,
            depth_m,
            energy_ratio_percent=energy.value,
            borehole_diameter_mm=diameter.value,
        )
        stress_kpa = spt.effective_stress_at_kpa(
            depth_m + parameters.spt_stress_depth_offset_m,
            layers,
            water_depth_m=water.value,
            unit_weights=parameters.soil_unit_weights_kn_per_m3,
        )
        vs_m_per_s[index] = vs_of_a_test(n60, n_value, stress_kpa, place.soil_type)
    return vs_m_per_s


def _estimates_of_a_profile(
    vs_method: str,
    depth_m: np.ndarray,
    vs_at_each_reading: Callable[[], np.ndarray],
    parameters: Vs30Parameters,
) -> tuple[Estimate, ...]:
    """Give the three estimates of one correlation.

    The correlation's Vs is taken at each reading, a Vs outside the bounds is
    left out, and the profile goes to ``vs30_of``. An arithmetic error or an
    error of a value raised by the correlation or by ``vs30_of`` makes the
    three rows ``failed``, with the error's class and message as the reason.

    Parameters
    ----------
    vs_method : str
        The correlation's name.
    depth_m : np.ndarray
        The depth of each reading or test.
    vs_at_each_reading : Callable[[], np.ndarray]
        Gives the correlation's Vs at each reading or test, in m/s.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    tuple[Estimate, ...]
        One estimate a method, in the order of ``VS30_METHODS``.
    """
    extent = _NO_PROFILE
    try:
        vs_m_per_s = _within_bounds(vs_at_each_reading(), parameters.vs_bounds_m_per_s)
        extent = _extent_of(depth_m[np.isfinite(vs_m_per_s)])
        vs30s = vs30_of(
            depth_m,
            vs_m_per_s,
            profile_ln_stddev=parameters.profile_ln_stddev,
            min_readings=parameters.min_readings,
        )
    except (ArithmeticError, ValueError, FloatingPointError) as error:
        reason = f"{type(error).__name__}: {error}"
        return tuple(
            _row(vs_method, method, FAILED, reason, None, None, extent)
            for method in VS30_METHODS
        )
    # The limits come last: a row that vs30_of gives a reason keeps it. The
    # gap is that within the depth the row's method averages to.
    rows = []
    for vs30 in vs30s:
        reason = (
            vs30.reason
            if vs30.reason is not None
            else withheld_by_the_limits(
                extent.shallowest_m, extent.largest_gap_m(vs30.method), parameters
            )
        )
        rows.append(
            _row(
                vs_method,
                vs30.method,
                ESTIMATED,
                None,
                vs30.vs30_m_per_s,
                vs30.ln_stddev,
                extent,
            )
            if reason is None
            else _row(vs_method, vs30.method, NOT_ELIGIBLE, reason, None, None, extent)
        )
    return tuple(rows)


@dataclass(frozen=True, eq=False)
class _Extent:
    """How far a correlation's profile reaches, its gaps, and its readings.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading of the profile, in order of depth; not
        changed.
    """

    depth_m: np.ndarray

    @property
    def deepest_m(self) -> float | None:
        """Give the depth of the deepest reading.

        Returns
        -------
        float | None
            The depth; None if there is no reading.
        """
        return float(self.depth_m[-1]) if self.depth_m.size else None

    @property
    def shallowest_m(self) -> float | None:
        """Give the depth of the shallowest reading.

        Returns
        -------
        float | None
            The depth; None if there is no reading.
        """
        return float(self.depth_m[0]) if self.depth_m.size else None

    @property
    def readings(self) -> int:
        """Give how many readings the profile has.

        Returns
        -------
        int
            The number of its readings.
        """
        return int(self.depth_m.size)

    def largest_gap_m(self, vs30_method: str) -> float | None:
        """Give the largest gap within the part of the profile a method averages.

        The average is to ``profile.averaged_to_m`` of the method: 30 m for
        ``direct``, d for the Boore methods. Two successive readings whose
        upper one lies above that depth count from the upper one down to the
        lower one, or down to the depth where the lower one lies below it:
        over that stretch the average holds the upper one's Vs down to their
        midpoint and the lower one's below it, both cut at the depth
        (``profile.time_averaged_velocity``). A gap whose upper reading lies
        at or below the depth is not in the average.

        Parameters
        ----------
        vs30_method : str
            One of ``VS30_METHODS``.

        Returns
        -------
        float | None
            The largest such gap; None where there is none (fewer than two
            readings, or none above the depth but the deepest).
        """
        if self.depth_m.size < 2:
            return None
        to_depth_m = averaged_to_m(vs30_method, float(self.depth_m[-1]))
        upper, lower = self.depth_m[:-1], self.depth_m[1:]
        within = upper < to_depth_m
        if not within.any():
            return None
        return float(np.max(np.minimum(lower[within], to_depth_m) - upper[within]))


_NO_PROFILE = _Extent(np.empty(0))
"""The extent of a profile with no reading."""


def _extent_of(depth_m: np.ndarray) -> _Extent:
    """Give the extent of a profile from the depths of its readings.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading of the profile, in any order; not changed.

    Returns
    -------
    _Extent
        The profile's depths in order.
    """
    return _Extent(np.sort(depth_m))


def _within_bounds(
    vs_m_per_s: np.ndarray, bounds_m_per_s: tuple[float, float]
) -> np.ndarray:
    """Leave out a Vs that is not a velocity.

    Parameters
    ----------
    vs_m_per_s : np.ndarray
        The Vs of each reading or test.
    bounds_m_per_s : tuple[float, float]
        The lower and the upper bound of a velocity, each one included.

    Returns
    -------
    np.ndarray
        A new array: the Vs where it is a number within the bounds,
        not-a-number elsewhere.
    """
    lower, upper = bounds_m_per_s
    vs_m_per_s = np.asarray(vs_m_per_s, dtype=float)
    within = (vs_m_per_s >= lower) & (vs_m_per_s <= upper)
    return np.where(within, vs_m_per_s, math.nan)


def _row(
    vs_method: str,
    vs30_method: str,
    outcome: str,
    reason: str | None,
    vs30_m_per_s: float | None,
    ln_stddev: float | None,
    extent: _Extent,
) -> Estimate:
    """Give the row of one combination.

    Parameters
    ----------
    vs_method : str
        The correlation's name.
    vs30_method : str
        The Vs30 method's name.
    outcome : str
        ``estimated``, ``not eligible`` or ``failed``.
    reason : str | None
        Why there is no estimate; None where there is one.
    vs30_m_per_s : float | None
        The estimate; None where there is none.
    ln_stddev : float | None
        The standard deviation of ln Vs30; None where there is no estimate.
    extent : _Extent
        The extent of the correlation's profile; the largest gap is that
        within the depth the Vs30 method averages to.

    Returns
    -------
    Estimate
        The row.
    """
    return Estimate(
        vs_method=vs_method,
        vs30_method=vs30_method,
        outcome=outcome,
        reason=reason,
        vs30_m_per_s=vs30_m_per_s,
        ln_stddev=ln_stddev,
        profile_depth_m=extent.deepest_m,
        profile_top_m=extent.shallowest_m,
        largest_gap_m=extent.largest_gap_m(vs30_method),
        readings_used=extent.readings,
    )


def _not_eligible(vs_method: str, reason: str) -> tuple[Estimate, ...]:
    """Give the three rows of a correlation that cannot be taken at all.

    Parameters
    ----------
    vs_method : str
        The correlation's name.
    reason : str
        Why it cannot be taken.

    Returns
    -------
    tuple[Estimate, ...]
        One ``not eligible`` row a method, with no reading used.
    """
    return tuple(
        _row(vs_method, method, NOT_ELIGIBLE, reason, None, None, _NO_PROFILE)
        for method in VS30_METHODS
    )
