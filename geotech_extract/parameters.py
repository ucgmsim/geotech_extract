"""Check the settings of each stage, and give them to the code of the stage.

The settings are the ``[parameters]`` tables of a workspace's
configuration: the package's own values in ``resources/defaults.toml``,
with the workspace's ``config.toml`` added over them
(:mod:`geotech_extract.config` reads the two). Each function here checks one
table, such as ``parameters.cpt``, refuses a value that makes no sense, and
gives an object that the code of the stage reads. The objects hold only
plain values, so that they can be sent to the worker processes: the copies
of Python that extract records side by side.

Where it sits in a run: :mod:`geotech_extract.pipeline` calls these
functions before a stage begins: ``pipeline.extract`` (``gex extract``) the
functions of the CPT, borehole and velocity stages, ``pipeline.curate``
(``gex curate``) :func:`curation_parameters`, and ``pipeline.vs30``
(``gex vs30``) :func:`vs30_parameters`, which ``vs30.run`` and ``cli`` call
too.

When you would change it: when you add a setting (docs/changing-the-code.md,
section 6, "A setting under [parameters]"). A new setting of the CPT stage
needs six changes:

1. its key in ``_CPT_KEYS``;
2. a field of ``CptParameters``, with a line for it under ``Parameters`` in
   the class's docstring (else ``npdlint``, one of the gates, fails);
3. its value given to that field in the ``CptParameters(...)`` call at the
   end of :func:`cpt_parameters`;
4. where its value has a range, an entry in the ranges that
   ``cpt_parameters`` gives ``_check_ranges``; where it and another value
   must be in order, a pair in ``_IN_DOUBT_BELOW`` or a call of
   ``_check_order``;
5. a value in ``resources/defaults.toml``;
6. a line in the README.

A key within ``depth_scale`` or ``unit_judgement`` needs only 4 to 6, in
``_DEPTH_SCALE_RANGES`` or ``_UNIT_JUDGEMENT_RANGES``: those tables are
given whole. A list that grows with what is seen in source files also needs
its place in ``config.LISTS_ADDED_TO``. Every key of ``_CPT_KEYS`` must have
a value in ``defaults.toml``, and every key there must be in ``_CPT_KEYS``:
else ``gex extract`` refuses to run. These six are enough for the gates
and the tests to pass; the code that reads the setting comes on top. A
setting of another stage needs the same changes, with its own keys, class
and function.

Be careful: a new default changes what the next build stores.
``gex build-db`` refuses results made with other settings, so extract again
with the stage that reads the setting. ``tests/test_parameters.py`` checks
that the packaged defaults pass their own checks.
"""

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from geotech_extract.config import ConfigError
from geotech_extract.cpt import names
from geotech_extract.db import shape

_CPT_KEYS = (
    "min_num_data_points_per_column",
    "known_missing_value_placeholders",
    "known_special_cases",
    "depth_scale",
    "take_unlisted_column_name_combinations",
    "column_name_combinations",
    "unit_judgement",
)
_BOREHOLE_KEYS = (
    "record_types",
    "density_related_keywords",
    "min_allowed_gwl",
    "max_allowed_gwl",
    "hammer_efficiency_bounds_percent",
)
_VELOCITY_KEYS = (
    "min_reading_spacing_m",
    "s_wave_bounds_m_per_s",
    "p_wave_bounds_m_per_s",
)
_VS30_NUMBER_KEYS = (
    "default_water_depth_cpt_m",
    "default_water_depth_borehole_m",
    "default_net_area_ratio",
    "default_hammer_energy_ratio_percent",
    "default_borehole_diameter_mm",
    "refused_test_n_value",
    "max_n_value",
    "spt_stress_depth_offset_m",
    "profile_ln_stddev",
)
_VS30_LIMIT_KEYS = ("max_profile_start_m", "max_profile_gap_m")
# What a number of a setting must be, in the words of a refusal, and the test
# of it.
_COUNT = ("a whole number, 0 or more", lambda value: _whole(value) and value >= 0)
_NOT_NEGATIVE = ("0 or more", lambda value: _finite(value) and value >= 0)
_ABOVE_ZERO = ("above 0", lambda value: _finite(value) and value > 0)
_SHARE = ("from 0 to 1", lambda value: _finite(value) and 0 <= value <= 1)
_SCORE = ("from 0 to 100", lambda value: _finite(value) and 0 <= value <= 100)
_NUMBER = ("a number", lambda value: _finite(value))
_DEPTH_SCALE_RANGES = {
    "min_depth_step_m": _NOT_NEGATIVE,
    "max_depth_step_m": _NOT_NEGATIVE,
    "max_depth_m": _ABOVE_ZERO,
    # The step is compared with it as a ratio.
    "usual_depth_step_m": _ABOVE_ZERO,
    "min_distinct_depths": _COUNT,
}
_UNIT_JUDGEMENT_RANGES = {
    "min_rows": _COUNT,
    "qc_kpa_threshold": _NOT_NEGATIVE,
    "max_share_above_qc_kpa_threshold": _SHARE,
    "max_plausible_qc_mpa": _NOT_NEGATIVE,
    "max_share_above_plausible_qc": _SHARE,
    "max_friction_ratio": _NOT_NEGATIVE,
    "min_qc_for_friction_ratio_mpa": _NOT_NEGATIVE,
    "max_share_above_friction_ratio": _SHARE,
    "share_above_friction_ratio_in_doubt": _SHARE,
    "least_friction_ratio_of_kpa": _NOT_NEGATIVE,
    "max_plausible_fs_mpa": _NOT_NEGATIVE,
    "water_mpa_per_m": _NOT_NEGATIVE,
    "pore_pressure_margin_mpa": _NOT_NEGATIVE,
    "pore_pressure_per_qc": _NOT_NEGATIVE,
    "pore_pressure_qc_cap_mpa": _NOT_NEGATIVE,
    "max_share_above_pore_pressure_bound": _SHARE,
    "share_above_pore_pressure_bound_in_doubt": _SHARE,
}
# Each share at which a unit is in doubt, with the share at which it is
# decided: the first is at most the second.
_IN_DOUBT_BELOW = (
    ("share_above_friction_ratio_in_doubt", "max_share_above_friction_ratio"),
    (
        "share_above_pore_pressure_bound_in_doubt",
        "max_share_above_pore_pressure_bound",
    ),
)
_CURATION_RANGES = {
    "quality_filter": {"min_non_null_rows": _COUNT},
    "identical": {
        "same_borehole": {"max_distance_m": _NOT_NEGATIVE, "min_readings": _COUNT}
    },
    "near_identical": {
        "spatial_radius_m": _NOT_NEGATIVE,
        "date_window_days": _NOT_NEGATIVE,
        # The likeness of two names, as rapidfuzz gives it.
        "name_similarity_min": _SCORE,
        "trace_score_max": _NOT_NEGATIVE,
        # The step of the grid on which two traces are compared.
        "trace_resample_step_m": _ABOVE_ZERO,
        "containment_frac": _SHARE,
    },
    "calibration": {"random_pair_sample_size": _COUNT},
}
MAX_ENERGY_RATIO_PERCENT = 150.0
"""The largest energy ratio of a hammer, in per cent, that the Vs30 step
takes: the default's and a file's."""
_VS30_KEYS = (
    *_VS30_NUMBER_KEYS,
    *_VS30_LIMIT_KEYS,
    "vs_bounds_m_per_s",
    "min_readings",
    "soil_unit_weights_kn_per_m3",
)


@dataclass(frozen=True)
class CptParameters:
    """Parameters of CPT trace extraction.

    The mappings are plain dictionaries so that the object can be sent to
    worker processes; they must not be modified.

    Parameters
    ----------
    take_unlisted_column_name_combinations : bool
        Whether a table is taken whose header names its columns with known
        names in a combination that is not listed.
    unit_judgement : Mapping[str, Any]
        Thresholds used to judge the unit of a column of pressures from the
        relations between the columns.
    column_name_combinations : tuple[tuple[str, str, str, str], ...]
        The names of the columns for the depth, the cone resistance, the
        sleeve friction and the pore pressure that stand together in one
        header, in order of preference; the last is empty for a table
        without a pore pressure.
    min_num_data_points_per_column : int
        A column must hold more numbers than this to be taken, and a table
        more depths.
    known_missing_value_placeholders : tuple[float, ...]
        Values that source files use to mean "no measurement".
    known_special_cases : Mapping[str, str]
        Record names whose files are known to be unusable, with the reason.
    depth_scale : Mapping[str, Any]
        Thresholds used to judge the unit of a sounding's depths from the
        step between them.
    """

    take_unlisted_column_name_combinations: bool
    unit_judgement: Mapping[str, Any]
    column_name_combinations: tuple[tuple[str, str, str, str], ...]
    min_num_data_points_per_column: int
    known_missing_value_placeholders: tuple[float, ...]
    known_special_cases: Mapping[str, str]
    depth_scale: Mapping[str, Any]


@dataclass(frozen=True)
class BoreholeParameters:
    """Parameters of borehole and SPT mining.

    Parameters
    ----------
    record_types : tuple[str, ...]
        The record types that are mined as boreholes.
    density_related_keywords : tuple[str, ...]
        Lowercase words that mark a density description in a soil log.
    min_allowed_gwl : float
        The smallest groundwater level, in metres, accepted as a real value.
    max_allowed_gwl : float
        The largest groundwater level, in metres, accepted as a real value.
    hammer_efficiency_bounds_percent : tuple[float, float]
        The smallest and the largest hammer efficiency (energy ratio), in
        per cent, accepted as a real value.
    """

    record_types: tuple[str, ...]
    density_related_keywords: tuple[str, ...]
    min_allowed_gwl: float
    max_allowed_gwl: float
    hammer_efficiency_bounds_percent: tuple[float, float]


@dataclass(frozen=True)
class VelocityParameters:
    """Parameters of velocity profile extraction.

    Parameters
    ----------
    min_reading_spacing_m : float
        A column whose readings are, in the median, closer together than
        this many metres is taken as an estimate from the CPT and not as a
        measured profile.
    s_wave_bounds_m_per_s : tuple[float, float]
        The smallest and the largest shear wave velocity, in metres per
        second, accepted as a real value.
    p_wave_bounds_m_per_s : tuple[float, float]
        The smallest and the largest pressure wave velocity, in metres per
        second, accepted as a real value.
    """

    min_reading_spacing_m: float
    s_wave_bounds_m_per_s: tuple[float, float]
    p_wave_bounds_m_per_s: tuple[float, float]


@dataclass(frozen=True)
class Vs30Parameters:
    """Parameters of the Vs30 estimates.

    Parameters
    ----------
    default_water_depth_cpt_m : float
        The depth of the water table, in metres, taken for a sounding whose
        record gives none.
    default_water_depth_borehole_m : float
        The same for a borehole.
    default_net_area_ratio : float
        The net area ratio of the cone, between 0 (not included) and 1, taken
        where the record gives none.
    default_hammer_energy_ratio_percent : float
        The hammer's energy ratio, in per cent, taken where the record gives
        none.
    default_borehole_diameter_mm : float
        The borehole's diameter, in millimetres, taken where the record gives
        none.
    refused_test_n_value : float
        The N value taken for a refused test.
    max_n_value : float
        The largest N value used; at least ``refused_test_n_value``.
    spt_stress_depth_offset_m : float
        The depth, in metres, added to the depth of an SPT test when its
        vertical stress is worked out.
    profile_ln_stddev : float
        The standard deviation of the natural logarithm of Vs30 given to a
        profile of estimates.
    vs_bounds_m_per_s : tuple[float, float]
        The smallest and the largest Vs, in metres per second, that a
        correlation may give at a reading or a test for it to be used: a
        value outside them is left out of the profile, as no velocity.
    min_readings : int
        The fewest readings with which a sounding or a borehole is estimated.
    soil_unit_weights_kn_per_m3 : Mapping[str, tuple[float, float]]
        For each soil type the database allows, the unsaturated and the
        saturated unit weight, in kN/m3.
    max_profile_start_m : float
        The deepest, in metres, that a profile's first reading may lie for
        its estimates to be made: the first reading's Vs is held from the
        surface down to it. Above 0; ``inf`` for no limit.
    max_profile_gap_m : float
        The widest, in metres, that the largest gap between two successive
        readings of a profile may be, within the depth an estimate averages
        to, for the estimate to be made: each reading's Vs is held halfway to
        its neighbours. Above 0; ``inf`` for no limit.
    """

    default_water_depth_cpt_m: float
    default_water_depth_borehole_m: float
    default_net_area_ratio: float
    default_hammer_energy_ratio_percent: float
    default_borehole_diameter_mm: float
    refused_test_n_value: float
    max_n_value: float
    spt_stress_depth_offset_m: float
    profile_ln_stddev: float
    vs_bounds_m_per_s: tuple[float, float]
    min_readings: int
    soil_unit_weights_kn_per_m3: Mapping[str, tuple[float, float]]
    max_profile_start_m: float
    max_profile_gap_m: float


def _checked_table(
    parent: Mapping[str, Any], name: str, path: str, known: Collection[str] | None
) -> Mapping[str, Any]:
    """Return one table of the parameters after checking its keys.

    Parameters
    ----------
    parent : Mapping[str, Any]
        The mapping that should hold the table.
    name : str
        The table's key in ``parent``.
    path : str
        The dotted path of the table, used in error messages.
    known : Collection[str] or None
        The keys the table must have, and the only ones it may have. None
        skips the check of the keys.

    Returns
    -------
    Mapping[str, Any]
        The table.

    Raises
    ------
    ConfigError
        If the table is absent or is not a table, has a key that is not
        known, or lacks a known key.
    """
    table = parent.get(name)
    if not isinstance(table, Mapping):
        raise ConfigError(f"{path} must be a table")
    if known is not None:
        for key in table:
            if key not in known:
                raise ConfigError(f"{path}.{key} is not a known parameter")
        for key in known:
            if key not in table:
                raise ConfigError(f"{path}.{key} is missing")
    return table


def _check_ranges(
    table: Mapping[str, Any], path: str, ranges: Mapping[str, Any]
) -> None:
    """Refuse a number of a table of settings that is outside its range.

    Parameters
    ----------
    table : Mapping[str, Any]
        The table.
    path : str
        Its dotted path, for the message.
    ranges : Mapping[str, Any]
        For each key, what its value must be, in words, and the test of it;
        or, for a table within the table, its own ranges. A key that the
        table does not hold is not looked at.

    Raises
    ------
    ConfigError
        If a value fails its test, or a table within the table is not one.
        The message names the setting and what it must be, and not the
        value given.
    """
    for key, rule in ranges.items():
        if key not in table:
            continue
        if isinstance(rule, Mapping):
            within = table[key]
            if not isinstance(within, Mapping):
                raise ConfigError(f"{path}.{key} must be a table")
            _check_ranges(within, f"{path}.{key}", rule)
            continue
        words, holds = rule
        if not holds(table[key]):
            raise ConfigError(f"{path}.{key} must be {words}")


def _check_order(
    table: Mapping[str, Any], path: str, first: str, second: str, *, strictly: bool
) -> None:
    """Refuse two settings of a table that are the wrong way round.

    Parameters
    ----------
    table : Mapping[str, Any]
        The table; its two settings are numbers.
    path : str
        Its dotted path, for the message.
    first : str
        The setting that is the smaller.
    second : str
        The setting that is the larger.
    strictly : bool
        Whether the two may not be equal.

    Raises
    ------
    ConfigError
        If the first is above the second, or equal to it where they may not
        be.
    """
    smaller, larger = table[first], table[second]
    if smaller > larger or (strictly and smaller == larger):
        words = "below" if strictly else "at most"
        raise ConfigError(f"{path}.{first} must be {words} {second}")


def _combinations(listed: object) -> tuple[tuple[str, str, str, str], ...]:
    """Check the combinations of column names.

    Parameters
    ----------
    listed : object
        The value of ``parameters.cpt.column_name_combinations``.

    Returns
    -------
    tuple[tuple[str, str, str, str], ...]
        The combinations, each as four names.

    Raises
    ------
    ConfigError
        If the value is not a list of lists of four texts, or a combination
        has no name for the depth, the cone resistance or the sleeve
        friction. Also if a name is listed for two quantities: the rule is
        that of :func:`geotech_extract.cpt.names.lexicon`, which the
        extraction uses, so that the settings are refused before any record
        is read.
    """
    key = "parameters.cpt.column_name_combinations"
    if not isinstance(listed, list):
        raise ConfigError(f"{key} must be a list of lists of four names")
    combinations = []
    for combination in listed:
        if (
            not isinstance(combination, list)
            or len(combination) != 4
            or not all(isinstance(name, str) for name in combination)
            or not all(name.strip() for name in combination[:3])
        ):
            message = (
                f"{key}: {combination!r} is not four names (depth, cone "
                "resistance, sleeve friction, and a pore pressure or an empty text)"
            )
            raise ConfigError(message)
        depth, qc, fs, u = combination
        combinations.append((depth, qc, fs, u))
    try:
        names.lexicon(combinations)
    except ValueError as error:
        message = f"{key}: {error}; list the name for one quantity only"
        raise ConfigError(message) from error
    return tuple(combinations)


def cpt_parameters(parameters: Mapping[str, Any]) -> CptParameters:
    """Build the CPT trace extraction parameters.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    CptParameters
        The values of its ``cpt`` table.

    Raises
    ------
    ConfigError
        If the ``cpt`` table is absent, or has a missing or an unknown key; or
        if a count is not a whole number of 0 or more, a length, a pressure
        or a ratio is negative, a share is not from 0 to 1, the step of the
        depths of metres has its smaller limit not below its larger, the
        largest depth or the usual step is not above 0, or a share at which
        a unit is in doubt is above the share that decides it. Also if
        ``column_name_combinations`` is not a list of combinations of four
        texts, a combination has no name for the depth, the cone
        resistance or the sleeve friction, or a name is listed for two
        quantities (:func:`_combinations`).
    """
    path = "parameters.cpt"
    table = _checked_table(parameters, "cpt", path, _CPT_KEYS)
    _check_ranges(
        table,
        path,
        {
            "min_num_data_points_per_column": _COUNT,
            "depth_scale": _DEPTH_SCALE_RANGES,
            "unit_judgement": _UNIT_JUDGEMENT_RANGES,
        },
    )
    _check_order(
        table["depth_scale"],
        f"{path}.depth_scale",
        "min_depth_step_m",
        "max_depth_step_m",
        strictly=True,
    )
    for in_doubt, decided in _IN_DOUBT_BELOW:
        _check_order(
            table["unit_judgement"],
            f"{path}.unit_judgement",
            in_doubt,
            decided,
            strictly=False,
        )
    return CptParameters(
        take_unlisted_column_name_combinations=bool(
            table["take_unlisted_column_name_combinations"]
        ),
        unit_judgement=table["unit_judgement"],
        column_name_combinations=_combinations(table["column_name_combinations"]),
        min_num_data_points_per_column=table["min_num_data_points_per_column"],
        known_missing_value_placeholders=tuple(
            table["known_missing_value_placeholders"]
        ),
        known_special_cases=table["known_special_cases"],
        depth_scale=table["depth_scale"],
    )


def borehole_parameters(parameters: Mapping[str, Any]) -> BoreholeParameters:
    """Build the borehole and SPT mining parameters.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    BoreholeParameters
        The values of its ``borehole`` table.

    Raises
    ------
    ConfigError
        If the ``borehole`` table is absent, has a missing or an unknown
        key, gives bounds of the groundwater level that are not numbers with
        the smaller below the larger, or gives efficiency bounds that are not
        a smaller then a larger number, both 0 or more.
    """
    path = "parameters.borehole"
    table = _checked_table(parameters, "borehole", path, _BOREHOLE_KEYS)
    # A level above the ground (an artesian well) is a depth below 0: only
    # the order of the bounds is checked.
    _check_ranges(
        table, path, dict.fromkeys(("min_allowed_gwl", "max_allowed_gwl"), _NUMBER)
    )
    _check_order(table, path, "min_allowed_gwl", "max_allowed_gwl", strictly=True)
    return BoreholeParameters(
        record_types=tuple(table["record_types"]),
        density_related_keywords=tuple(table["density_related_keywords"]),
        min_allowed_gwl=table["min_allowed_gwl"],
        max_allowed_gwl=table["max_allowed_gwl"],
        hammer_efficiency_bounds_percent=_bounds(
            table["hammer_efficiency_bounds_percent"],
            "parameters.borehole.hammer_efficiency_bounds_percent",
        ),
    )


def velocity_parameters(parameters: Mapping[str, Any]) -> VelocityParameters:
    """Build the velocity profile extraction parameters.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    VelocityParameters
        The values of its ``velocity`` table.

    Raises
    ------
    ConfigError
        If the ``velocity`` table is absent, has a missing or an unknown
        key, gives a spacing below 0, or gives bounds that are not a smaller
        then a larger number, both 0 or more.
    """
    path = "parameters.velocity"
    table = _checked_table(parameters, "velocity", path, _VELOCITY_KEYS)
    _check_ranges(table, path, {"min_reading_spacing_m": _NOT_NEGATIVE})
    bounds = {
        key: _bounds(table[key], f"{path}.{key}")
        for key in ("s_wave_bounds_m_per_s", "p_wave_bounds_m_per_s")
    }
    return VelocityParameters(
        min_reading_spacing_m=table["min_reading_spacing_m"], **bounds
    )


def _number(table: Mapping[str, Any], key: str) -> float:
    """Read one number of the ``vs30`` table.

    Parameters
    ----------
    table : Mapping[str, Any]
        The ``vs30`` table.
    key : str
        The key to read.

    Returns
    -------
    float
        The value.

    Raises
    ------
    ConfigError
        If the value is not a number (a true or false is not one) or is not
        finite.
    """
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigError(f"parameters.vs30.{key} must be a number")
    if not math.isfinite(value):
        raise ConfigError(f"parameters.vs30.{key} must be a finite number")
    return float(value)


def _limit(table: Mapping[str, Any], key: str) -> float:
    """Read one limit on a profile of the ``vs30`` table.

    Parameters
    ----------
    table : Mapping[str, Any]
        The ``vs30`` table.
    key : str
        The key to read.

    Returns
    -------
    float
        The limit; ``inf`` for no limit.

    Raises
    ------
    ConfigError
        If the value is not a number above 0 or ``inf`` (a true or false is
        not a number; nor is not-a-number).
    """
    value = table[key]
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or math.isnan(value)
        or value <= 0
    ):
        raise ConfigError(
            f"parameters.vs30.{key} must be a number above 0, or inf for no limit"
        )
    return float(value)


def _finite(value: object) -> bool:
    """Tell whether a value is a finite number, which a truth value is not.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    bool
        True for an integer or a finite decimal, False for anything else.
    """
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _whole(value: object) -> bool:
    """Tell whether a value is a whole number, which a truth value is not.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    bool
        True for an integer, False for anything else.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _vs_bounds(value: Any, path: str) -> tuple[float, float]:
    """Read the bounds of the velocities taken from a correlation.

    Parameters
    ----------
    value : Any
        The value of ``vs_bounds_m_per_s``.
    path : str
        The dotted path of the key, for the error message.

    Returns
    -------
    tuple[float, float]
        The lower and the upper bound, in m/s.

    Raises
    ------
    ConfigError
        If the value is not two finite numbers (a true or false is not one),
        the lower above 0 and below the upper.
    """
    if not (
        isinstance(value, list | tuple)
        and len(value) == 2
        and all(_finite(bound) for bound in value)
        and 0 < value[0] < value[1]
    ):
        raise ConfigError(
            f"{path} must be two finite numbers above 0, the lower then the upper"
        )
    return float(value[0]), float(value[1])


def _unit_weights(table: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    """Check the unit weights of the soil types.

    Parameters
    ----------
    table : Mapping[str, Any]
        The ``soil_unit_weights_kn_per_m3`` table of ``vs30``.

    Returns
    -------
    dict[str, tuple[float, float]]
        For each soil type the unsaturated and the saturated unit weight.

    Raises
    ------
    ConfigError
        If a soil type the database allows has no row, a row is for a soil
        type it does not allow, or a row is not two positive numbers.
    """
    path = "parameters.vs30.soil_unit_weights_kn_per_m3"
    for soil in shape.SOIL_TYPES:
        if soil not in table:
            raise ConfigError(f"{path}.{soil} is missing")
    weights = {}
    for soil, pair in table.items():
        if soil not in shape.SOIL_TYPES:
            raise ConfigError(f"{path}.{soil} is not a soil type of the database")
        if (
            not isinstance(pair, list | tuple)
            or len(pair) != 2
            or not all(_finite(weight) and weight > 0 for weight in pair)
        ):
            message = (
                f"{path}.{soil} must be two positive numbers (the unsaturated "
                "and the saturated unit weight)"
            )
            raise ConfigError(message)
        weights[soil] = (float(pair[0]), float(pair[1]))
    return weights


def vs30_parameters(parameters: Mapping[str, Any]) -> Vs30Parameters:
    """Build the parameters of the Vs30 estimates.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    Vs30Parameters
        The values of its ``vs30`` table.

    Raises
    ------
    ConfigError
        If the ``vs30`` table is absent, has a missing or an unknown key, a
        value that is not a number or is out of its range, a limit on a
        profile that is not a number above 0 or ``inf``, velocity bounds
        that are not two finite numbers above 0 with the lower first, or
        unit weights that are not two positive numbers for each soil type the
        database allows.
    """
    path = "parameters.vs30"
    table = _checked_table(parameters, "vs30", path, _VS30_KEYS)
    unit_weights = _checked_table(
        table,
        "soil_unit_weights_kn_per_m3",
        f"{path}.soil_unit_weights_kn_per_m3",
        None,
    )
    numbers = {key: _number(table, key) for key in _VS30_NUMBER_KEYS}
    for key in ("default_water_depth_cpt_m", "default_water_depth_borehole_m"):
        if numbers[key] < 0:
            raise ConfigError(f"{path}.{key} must be 0 or more")
    if not 0 < numbers["default_net_area_ratio"] <= 1:
        raise ConfigError(f"{path}.default_net_area_ratio must be above 0, up to 1")
    energy_ratio = numbers["default_hammer_energy_ratio_percent"]
    if not 0 < energy_ratio <= MAX_ENERGY_RATIO_PERCENT:
        raise ConfigError(
            f"{path}.default_hammer_energy_ratio_percent must be above 0, up to "
            f"{MAX_ENERGY_RATIO_PERCENT:g}"
        )
    for key in (
        "default_borehole_diameter_mm",
        "refused_test_n_value",
        "profile_ln_stddev",
    ):
        if numbers[key] <= 0:
            raise ConfigError(f"{path}.{key} must be positive")
    if numbers["spt_stress_depth_offset_m"] < 0:
        raise ConfigError(f"{path}.spt_stress_depth_offset_m must be 0 or more")
    if numbers["max_n_value"] < numbers["refused_test_n_value"]:
        raise ConfigError(f"{path}.max_n_value must be at least refused_test_n_value")
    min_readings = table["min_readings"]
    if (
        isinstance(min_readings, bool)
        or not isinstance(min_readings, int)
        or min_readings < 1
    ):
        raise ConfigError(f"{path}.min_readings must be a whole number, 1 or more")
    return Vs30Parameters(
        vs_bounds_m_per_s=_vs_bounds(
            table["vs_bounds_m_per_s"], f"{path}.vs_bounds_m_per_s"
        ),
        min_readings=min_readings,
        soil_unit_weights_kn_per_m3=_unit_weights(unit_weights),
        **numbers,
        **{key: _limit(table, key) for key in _VS30_LIMIT_KEYS},
    )


def _bounds(value: Any, path: str) -> tuple[float, float]:
    """Read a pair of bounds from a configuration value.

    Parameters
    ----------
    value : Any
        The value of the key: a sequence of two numbers.
    path : str
        The dotted path of the key, for the error message.

    Returns
    -------
    tuple[float, float]
        The smaller and the larger bound.

    Raises
    ------
    ConfigError
        If the value is not a smaller then a larger number, both finite and
        0 or more.
    """
    if not (
        isinstance(value, list | tuple)
        and len(value) == 2
        and all(_finite(bound) and bound >= 0 for bound in value)
        and value[0] < value[1]
    ):
        raise ConfigError(
            f"{path} must be a smaller then a larger number, both 0 or more"
        )
    return float(value[0]), float(value[1])


def curation_parameters(parameters: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the settings of curation.

    They stay one nested mapping because a run of curation records them
    whole.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    Mapping[str, Any]
        Its ``curation`` table, unchanged.

    Raises
    ------
    ConfigError
        If the ``curation`` table is absent or is not a table; or if a count
        is not a whole number of 0 or more, a distance, a radius, a window
        of days or a score of traces is negative, the step of the traces'
        grid is not above 0, a share is not from 0 to 1, or the likeness of
        names is not from 0 to 100.
    """
    path = "parameters.curation"
    table = _checked_table(parameters, "curation", path, None)
    _check_ranges(table, path, _CURATION_RANGES)
    return table
