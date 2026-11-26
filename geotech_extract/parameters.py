"""Typed views of the algorithm parameters each part of the pipeline uses.

The parameters themselves live in ``RunConfig.parameters``: the packaged
defaults with a workspace's overrides merged in. Each builder here checks one
group of them and returns an object that is passed explicitly to the code
that needs it, including to worker processes.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from geotech_extract.config import CLOSED_PARAMETERS, ConfigError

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
        If the ``dedup`` table is absent or is not a table, or gives a
        plausibility range for a value beside a CPT trace
        (``config.CLOSED_PARAMETERS``): those are not judged by a range.
    """
    table = _checked_table(parameters, "dedup", "parameters.dedup", None)
    for dotted in CLOSED_PARAMETERS:
        if _is_set(parameters, dotted.removeprefix("parameters.")):
            raise ConfigError(f"{dotted} is not a known parameter")
    return table


def _is_set(parameters: Mapping[str, Any], dotted: str) -> bool:
    """Say whether the parameters hold a key.

    Parameters
    ----------
    parameters : Mapping[str, Any]
        A run configuration's ``parameters``.
    dotted : str
        The dotted name of the key within them.

    Returns
    -------
    bool
        True if every table on the way to the key is there and holds the
        next part of the name.
    """
    table: Any = parameters
    for part in dotted.split("."):
        if not isinstance(table, Mapping) or part not in table:
            return False
        table = table[part]
    return True
