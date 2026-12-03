"""Typed views of the algorithm parameters each part of the pipeline uses.

The parameters themselves live in ``RunConfig.parameters``: the packaged
defaults with a workspace's overrides merged in. Each builder here checks one
group of them and returns an object that is passed explicitly to the code
that needs it, including to worker processes.
"""

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from geotech_extract.config import ConfigError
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
        friction.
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
        If the ``cpt`` table is absent, or has a missing or an unknown key.
    """
    table = _checked_table(parameters, "cpt", "parameters.cpt", _CPT_KEYS)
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
        key, or gives efficiency bounds that are not a smaller then a larger
        number.
    """
    table = _checked_table(
        parameters, "borehole", "parameters.borehole", _BOREHOLE_KEYS
    )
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
        key, or gives bounds that are not a smaller then a larger number.
    """
    path = "parameters.velocity"
    table = _checked_table(parameters, "velocity", path, _VELOCITY_KEYS)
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
        and all(
            isinstance(bound, int | float)
            and not isinstance(bound, bool)
            and math.isfinite(bound)
            for bound in value
        )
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
    soil_types = _soil_types()
    for soil in soil_types:
        if soil not in table:
            raise ConfigError(f"{path}.{soil} is missing")
    weights = {}
    for soil, pair in table.items():
        if soil not in soil_types:
            raise ConfigError(f"{path}.{soil} is not a soil type of the database")
        if (
            not isinstance(pair, list | tuple)
            or len(pair) != 2
            or not all(
                isinstance(weight, int | float)
                and not isinstance(weight, bool)
                and math.isfinite(weight)
                and weight > 0
                for weight in pair
            )
        ):
            message = (
                f"{path}.{soil} must be two positive numbers (the unsaturated "
                "and the saturated unit weight)"
            )
            raise ConfigError(message)
        weights[soil] = (float(pair[0]), float(pair[1]))
    return weights


def _soil_types() -> tuple[str, ...]:
    """Name the soil types the database allows.

    Returns
    -------
    tuple[str, ...]
        The words of the ``soil_type`` column of ``soil_layer_type``.
    """
    for table in shape.TABLES:
        if table.name == "soil_layer_type":
            for column in table.columns:
                if column.name == "soil_type":
                    return tuple(column.words)
    raise AssertionError("soil_layer_type.soil_type is not in the shape")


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
    if not 0 < numbers["default_hammer_energy_ratio_percent"] <= 150:
        raise ConfigError(
            f"{path}.default_hammer_energy_ratio_percent must be above 0, up to 150"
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
        If the value is not a smaller then a larger number.
    """
    pair = tuple(value)
    if len(pair) != 2 or not pair[0] < pair[1]:
        raise ConfigError(f"{path} must be a smaller then a larger number")
    return float(pair[0]), float(pair[1])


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
        If the ``curation`` table is absent or is not a table.
    """
    return _checked_table(parameters, "curation", "parameters.curation", None)
