"""The Vs30 estimates of one sounding and of one borehole.

Everything the run reads of one CPT sounding (``Sounding``) or one borehole
(``Borehole``) goes in. Out come its row of inputs (``InputRow``: the value
that stood for each input and where it came from, and the counts of what was
used and what was left out) and its estimates (``Estimate``): one for every
combination of a Vs correlation and a Vs30 method, each with its outcome, so
that a sounding gives 7 x 3 = 21 rows and a borehole 2 x 3 = 6, always.

A correlation's profile is the Vs it gives at each reading of a sounding or
each test of a borehole. A Vs that is not a finite number within
``Vs30Parameters.vs_bounds_m_per_s`` is not a velocity and is left out of the
profile: the printed equations have no bound of their own near the surface,
where the first step of the stepped normalisation, ``Q = (q - sv)/s'v``,
grows without limit as the effective stress goes to 0 (Hegazy and Mayne's Vs
is 1e5 m/s and more a centimetre below the ground in a soil of high friction
ratio). The profile goes to ``profile.vs30_of``, whose reasons become the
outcome ``not eligible``. An arithmetic error or an error of a value raised
while one correlation's profile or its Vs30 is made is that correlation's
outcome ``failed``, on its three rows alone. Nothing here reads or writes a
database.
"""

import functools
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from geotech_extract.parameters import Vs30Parameters
from geotech_extract.vs30 import spt
from geotech_extract.vs30.cone import cone_state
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
from geotech_extract.vs30.profile import VS30_METHODS, Vs30, vs30_of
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
        The layers of its log, in any order; none if it has no log.
    log_bottom_m : float | None
        The bottom of the log's last layer, where the log gives it.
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
    log_bottom_m: float | None
    energy_ratio_percent: float | None
    energy_ratio_of_tests: tuple[float | None, ...]
    diameter_mm: float | None
    measured_water_depth_m: float | None
    modelled_water_depth_m: float | None


@dataclass(frozen=True)
class InputRow:
    """One row of ``vs30_input``: what one sounding's or borehole's estimates took.

    A field is None where it is of the other kind of test.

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
        A sounding's readings not kept; a borehole's tests left out.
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
        Of a borehole: the tests left out for an N of 0.
    tests_unusable : int | None
        Of a borehole: the tests left out for no N and no refusal, or no
        depth above 0.
    tests_in_other_soil : int | None
        Of a borehole: the tests used whose soil type is none of sand, silt,
        clay and gravel.
    tests_in_layer_of_several_soils : int | None
        Of a borehole: the tests used in a layer whose log names more than
        one soil type.
    tests_outside_the_log : int | None
        Of a borehole with a log: the tests used above the first layer's top
        or below the log's last bottom.
    has_soil_log : int | None
        Of a borehole: 1 if it has a log, 0 if not.
    """

    test_kind: str
    test_id: int
    record_id: int
    water_depth_m: float
    water_depth_origin: str
    net_area_ratio: float | None
    net_area_ratio_origin: str | None
    hammer_energy_ratio_percent: float | None
    hammer_energy_ratio_origin: str | None
    borehole_diameter_mm: float | None
    borehole_diameter_origin: str | None
    readings_used: int
    readings_left_out: int
    readings_with_default_unit_weight: int | None
    readings_without_pore_pressure: int | None
    deepest_reading_m: float | None
    tests_refused: int | None
    tests_with_n_50_or_more: int | None
    tests_with_n_zero: int | None
    tests_unusable: int | None
    tests_in_other_soil: int | None
    tests_in_layer_of_several_soils: int | None
    tests_outside_the_log: int | None
    has_soil_log: int | None


@dataclass(frozen=True)
class _SoilOfATest:
    """The soil a borehole's test lies in, as the log gives it.

    Parameters
    ----------
    soil_type : str
        The soil type that stands for the test's layer: clay where there is
        no log.
    of_several : bool
        Whether the log names more than one soil type for that layer.
    outside_the_log : bool
        Whether the test lies above the first layer's top or below the log's
        last bottom.
    """

    soil_type: str
    of_several: bool
    outside_the_log: bool


def estimates_of_a_sounding(
    sounding: Sounding, parameters: Vs30Parameters
) -> tuple[InputRow, tuple[Estimate, ...]]:
    """Estimate the Vs30 of one sounding by every combination.

    The depth of the water and the net area ratio are chosen by ``inputs``;
    water not encountered lies just below the deepest reading kept, so a
    sounding with no reading kept cannot take that rung. The readings are
    taken in by ``cone.cone_state`` and each of the seven correlations gives
    its profile. Robertson (2009), which needs a pore pressure, has no
    estimate (``no pore pressure``) where no reading kept has a u2. A
    sounding with no reading kept has no state: every correlation's profile
    is empty.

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
    deepest_m = _deepest_reading_kept_m(depth_m, qc_mpa, fs_mpa)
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
        readings_used = readings_with_default_unit_weight = 0
        readings_without_pore_pressure = 0
        readings_left_out = depth_m.size
        deepest_reading_m = None
    else:
        state = cone_state(
            depth_m,
            qc_mpa,
            fs_mpa,
            u2_mpa,
            net_area_ratio=area.value,
            water_depth_m=water.value,
        )
        readings_used = state.depth_m.size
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
        readings_left_out = state.readings_left_out
        deepest_reading_m = float(state.depth_m[-1])

    row = InputRow(
        test_kind=CPT,
        test_id=sounding.cpt_id,
        record_id=sounding.record_id,
        water_depth_m=float(water.value),
        water_depth_origin=water.origin,
        net_area_ratio=float(area.value),
        net_area_ratio_origin=area.origin,
        hammer_energy_ratio_percent=None,
        hammer_energy_ratio_origin=None,
        borehole_diameter_mm=None,
        borehole_diameter_origin=None,
        readings_used=readings_used,
        readings_left_out=readings_left_out,
        readings_with_default_unit_weight=readings_with_default_unit_weight,
        readings_without_pore_pressure=readings_without_pore_pressure,
        deepest_reading_m=deepest_reading_m,
        tests_refused=None,
        tests_with_n_50_or_more=None,
        tests_with_n_zero=None,
        tests_unusable=None,
        tests_in_other_soil=None,
        tests_in_layer_of_several_soils=None,
        tests_outside_the_log=None,
        has_soil_log=None,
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
    lies in (``spt.soil_type_at``): a layer runs from its top to the next
    layer's top and the last runs on downward, so a test above the first top
    takes the first layer's soil and a test below the log's last bottom the
    last layer's, and both are counted as outside the log. With no log the
    soil is clay. Kwak et al. (2015) take the N that stands for the test, so
    a refused test, counted at the refused test's N, takes their refusal
    row.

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
    soils = tuple(_soil_of_a_test(depth_m, borehole) for depth_m in chosen.depth_m)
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
                soils,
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
        net_area_ratio=None,
        net_area_ratio_origin=None,
        hammer_energy_ratio_percent=float(energy.value),
        hammer_energy_ratio_origin=energy.origin,
        borehole_diameter_mm=float(diameter.value),
        borehole_diameter_origin=diameter.origin,
        readings_used=len(chosen.depth_m),
        readings_left_out=chosen.n_zero + chosen.unusable,
        readings_with_default_unit_weight=None,
        readings_without_pore_pressure=None,
        deepest_reading_m=max(chosen.depth_m, default=None),
        tests_refused=chosen.refused,
        tests_with_n_50_or_more=chosen.n_50_or_more,
        tests_with_n_zero=chosen.n_zero,
        tests_unusable=chosen.unusable,
        tests_in_other_soil=sum(soil.soil_type not in _FOUR_SOILS for soil in soils),
        tests_in_layer_of_several_soils=sum(soil.of_several for soil in soils),
        tests_outside_the_log=sum(soil.outside_the_log for soil in soils),
        has_soil_log=int(bool(borehole.layers)),
    )
    return row, estimates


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


def _deepest_reading_kept_m(
    depth_m: np.ndarray, qc_mpa: np.ndarray, fs_mpa: np.ndarray
) -> float | None:
    """Give the depth of the deepest reading ``cone_state`` will keep.

    A reading is kept if its depth is a number above 0 and its qc and fs are
    numbers, as ``cone.cone_state`` keeps them.

    Parameters
    ----------
    depth_m : np.ndarray
        The depth of each reading.
    qc_mpa : np.ndarray
        The cone resistance of each reading.
    fs_mpa : np.ndarray
        The sleeve friction of each reading.

    Returns
    -------
    float | None
        The depth; None if no reading will be kept.
    """
    kept = np.isfinite(depth_m) & np.isfinite(qc_mpa) & np.isfinite(fs_mpa)
    kept[kept] = depth_m[kept] > 0
    if not kept.any():
        return None
    return float(np.max(depth_m[kept]))


def _soil_of_a_test(depth_m: float, borehole: Borehole) -> _SoilOfATest:
    """Give the soil a borehole's test lies in.

    Parameters
    ----------
    depth_m : float
        The depth of the test: a finite number above 0.
    borehole : Borehole
        The borehole.

    Returns
    -------
    _SoilOfATest
        Clay where the borehole has no log. Otherwise the soil type of the
        layer the test lies in by ``spt.soil_type_at``, or of the first
        layer for a test above its top; a test above the first top or below
        the log's last bottom is outside the log.
    """
    if not borehole.layers:
        return _SoilOfATest(spt.CLAY, of_several=False, outside_the_log=False)
    soil_type, of_several = spt.soil_type_at(depth_m, borehole.layers)
    outside_the_log = (
        borehole.log_bottom_m is not None and depth_m > borehole.log_bottom_m
    )
    if soil_type is None:
        # Above the first layer's top: the first layer's soil.
        first_top_m = min(layer.top_m for layer in borehole.layers)
        soil_type, of_several = spt.soil_type_at(first_top_m, borehole.layers)
        outside_the_log = True
    assert soil_type is not None, "a layer's top lies in that layer"
    return _SoilOfATest(soil_type, of_several, outside_the_log)


def _brandenberg_vs(
    n60: float, n_value: float, stress_kpa: float, soil_type: str
) -> float:
    """Give Vs of one test by Brandenberg et al. (2010).

    Parameters
    ----------
    n60 : float
        The test's N60.
    n_value : float
        The N that stands for the test; not taken by this correlation.
    stress_kpa : float
        The vertical effective stress at the test.
    soil_type : str
        The soil type that stands for the test's layer.

    Returns
    -------
    float
        Vs in m/s, with the group of ``spt.BRANDENBERG_GROUP_OF``.
    """
    return brandenberg_2010(n60, stress_kpa, spt.BRANDENBERG_GROUP_OF[soil_type])


def _kwak_vs(n60: float, n_value: float, stress_kpa: float, soil_type: str) -> float:
    """Give Vs of one test by Kwak et al. (2015).

    Parameters
    ----------
    n60 : float
        The test's N60.
    n_value : float
        The N that stands for the test, which chooses the row of Kwak's
        Table 3.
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
    soils: tuple[_SoilOfATest, ...],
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
    soils : tuple[_SoilOfATest, ...]
        The soil of each test used.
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
    for index, (depth_m, n_value, soil) in enumerate(
        zip(chosen.depth_m, chosen.n_value, soils, strict=True)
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
        vs_m_per_s[index] = vs_of_a_test(n60, n_value, stress_kpa, soil.soil_type)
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
    readings_used = 0
    profile_depth_m = None
    try:
        vs_m_per_s = _within_bounds(vs_at_each_reading(), parameters.vs_bounds_m_per_s)
        has_vs = np.isfinite(vs_m_per_s)
        readings_used = int(np.count_nonzero(has_vs))
        if readings_used:
            profile_depth_m = float(np.max(depth_m[has_vs]))
        vs30s = vs30_of(
            depth_m,
            vs_m_per_s,
            profile_ln_stddev=parameters.profile_ln_stddev,
            min_readings=parameters.min_readings,
        )
    except (ArithmeticError, ValueError, FloatingPointError) as error:
        reason = f"{type(error).__name__}: {error}"
        return tuple(
            Estimate(
                vs_method,
                method,
                FAILED,
                reason,
                None,
                None,
                profile_depth_m,
                readings_used,
            )
            for method in VS30_METHODS
        )
    return tuple(
        _estimate_of(vs_method, vs30, profile_depth_m, readings_used) for vs30 in vs30s
    )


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


def _estimate_of(
    vs_method: str, vs30: Vs30, profile_depth_m: float | None, readings_used: int
) -> Estimate:
    """Give the row of one combination from its Vs30.

    Parameters
    ----------
    vs_method : str
        The correlation's name.
    vs30 : Vs30
        The Vs30 of its profile by one method, or why there is none.
    profile_depth_m : float | None
        The depth of the profile's deepest reading.
    readings_used : int
        The readings of the profile.

    Returns
    -------
    Estimate
        ``estimated`` with the value, or ``not eligible`` with the reason.
    """
    if vs30.reason is None:
        return Estimate(
            vs_method,
            vs30.method,
            ESTIMATED,
            None,
            vs30.vs30_m_per_s,
            vs30.ln_stddev,
            profile_depth_m,
            readings_used,
        )
    return Estimate(
        vs_method,
        vs30.method,
        NOT_ELIGIBLE,
        vs30.reason,
        None,
        None,
        profile_depth_m,
        readings_used,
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
        Estimate(vs_method, method, NOT_ELIGIBLE, reason, None, None, None, 0)
        for method in VS30_METHODS
    )
