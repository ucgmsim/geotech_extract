"""Typed views of the algorithm parameters each part of the pipeline uses.

The parameters themselves live in ``RunConfig.parameters``: the packaged
defaults with a workspace's overrides merged in. Each builder here checks one
group of them and returns an object that is passed explicitly to the code
that needs it, including to worker processes.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from geotech_extract.config import ConfigError

_CPT_KEYS = (
    "search_patterns",
    "avoid_columns_containing_if_possible",
    "min_num_data_points_per_column",
    "min_numerical_surplus_per_row",
    "known_missing_value_placeholders",
    "known_special_cases",
    "column_data_validation",
    "infer_wrong_units_thresholds",
    "take_unlisted_column_name_combinations",
    "column_name_combinations",
    "unit_judgement",
)
_SUPPLEMENTAL_KEYS = ("gwl_no_water_sentinels", "allowed_bounds")
_BOUND_KEYS = (
    "min_allowed_gwl",
    "max_allowed_gwl",
    "min_allowed_predrill_depth",
    "max_allowed_predrill_depth",
    "min_allowed_tip_net_area_ratio",
    "max_allowed_tip_net_area_ratio",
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
    search_patterns : Mapping[str, Mapping[str, Sequence[str]]]
        For each of ``depth``, ``qc``, ``fs`` and ``u``, the ``characters``
        and ``substrings`` that identify that column's header.
    avoid_columns_containing_if_possible : tuple[str, ...]
        Text that marks a column to choose only when there is no alternative.
    min_num_data_points_per_column : int
        The fewest numeric values a column must hold to be usable.
    min_numerical_surplus_per_row : int
        How many more numeric than text cells a row needs to count as data.
    known_missing_value_placeholders : tuple[float, ...]
        Values that source files use to mean "no measurement".
    known_special_cases : Mapping[str, str]
        Record names whose files are known to be unusable, with the reason.
    column_data_validation : Mapping[str, Any]
        Thresholds used when scoring which column holds which quantity.
    infer_wrong_units_thresholds : Mapping[str, Any]
        Thresholds used to infer that a column is not in its expected unit.
    """

    take_unlisted_column_name_combinations: bool
    unit_judgement: Mapping[str, Any]
    column_name_combinations: tuple[tuple[str, str, str, str], ...]
    search_patterns: Mapping[str, Mapping[str, Sequence[str]]]
    avoid_columns_containing_if_possible: tuple[str, ...]
    min_num_data_points_per_column: int
    min_numerical_surplus_per_row: int
    known_missing_value_placeholders: tuple[float, ...]
    known_special_cases: Mapping[str, str]
    column_data_validation: Mapping[str, Any]
    infer_wrong_units_thresholds: Mapping[str, Any]


@dataclass(frozen=True)
class SupplementalParameters:
    """Parameters for choosing each CPT's supplemental values.

    Parameters
    ----------
    gwl_no_water_sentinels : frozenset[float]
        Groundwater levels that source files use to mean "no water
        encountered".
    min_allowed_gwl : float
        The smallest groundwater level, in metres, accepted as a real value.
    max_allowed_gwl : float
        The largest groundwater level, in metres, accepted as a real value.
    min_allowed_predrill_depth : float
        The smallest pre-drill depth, in metres, accepted as a real value.
    max_allowed_predrill_depth : float
        The largest pre-drill depth, in metres, accepted as a real value.
    min_allowed_tip_net_area_ratio : float
        The smallest tip net area ratio accepted as a real value.
    max_allowed_tip_net_area_ratio : float
        The largest tip net area ratio accepted as a real value.
    """

    gwl_no_water_sentinels: frozenset[float]
    min_allowed_gwl: float
    max_allowed_gwl: float
    min_allowed_predrill_depth: float
    max_allowed_predrill_depth: float
    min_allowed_tip_net_area_ratio: float
    max_allowed_tip_net_area_ratio: float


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
        search_patterns=table["search_patterns"],
        avoid_columns_containing_if_possible=tuple(
            table["avoid_columns_containing_if_possible"]
        ),
        min_num_data_points_per_column=table["min_num_data_points_per_column"],
        min_numerical_surplus_per_row=table["min_numerical_surplus_per_row"],
        known_missing_value_placeholders=tuple(
            table["known_missing_value_placeholders"]
        ),
        known_special_cases=table["known_special_cases"],
        column_data_validation=table["column_data_validation"],
        infer_wrong_units_thresholds=table["infer_wrong_units_thresholds"],
    )


def supplemental_parameters(parameters: Mapping[str, Any]) -> SupplementalParameters:
    """Build the parameters for choosing CPT supplemental values.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    SupplementalParameters
        The values of its ``supplemental`` table.

    Raises
    ------
    ConfigError
        If the ``supplemental`` table or its ``allowed_bounds`` table is
        absent, or has a missing or an unknown key.
    """
    path = "parameters.supplemental"
    table = _checked_table(parameters, "supplemental", path, _SUPPLEMENTAL_KEYS)
    bounds = _checked_table(
        table, "allowed_bounds", f"{path}.allowed_bounds", _BOUND_KEYS
    )
    return SupplementalParameters(
        gwl_no_water_sentinels=frozenset(
            float(value) for value in table["gwl_no_water_sentinels"]
        ),
        **{key: bounds[key] for key in _BOUND_KEYS},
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


def dedup_parameters(parameters: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the deduplication settings.

    They stay one nested mapping because a dedup run records them whole.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.

    Returns
    -------
    Mapping[str, Any]
        Its ``dedup`` table, unchanged.

    Raises
    ------
    ConfigError
        If the ``dedup`` table is absent or is not a table.
    """
    return _checked_table(parameters, "dedup", "parameters.dedup", None)
