"""Per-field plausibility check shared by all dedup passes."""

from collections.abc import Mapping
from typing import Any


def is_useful_value(
    value: Any, table: str, column: str, settings: Mapping[str, Any]
) -> bool:
    """Return True if `value` is non-NULL and (if a range is configured) within range.

    A `None` value is never useful. A numeric value is checked against the
    configured plausibility range (inclusive) for `(table, column)`; if no
    range is configured, the value is treated as useful. Non-numeric values
    (text fields, dates) bypass the range check entirely — only the non-NULL
    check applies.

    Parameters
    ----------
    value : Any
        The value to check.
    table : str
        The table the value is from: 'nzgdrecord', 'cptreport', or
        'sptreport'.
    column : str
        A column name within that table.
    settings : Mapping[str, Any]
        The deduplication settings. The ranges are read from its
        ``field_plausibility_ranges`` table, which may be absent.

    Returns
    -------
    bool
        Whether the value is worth keeping.
    """
    if value is None:
        return False
    ranges = settings.get("field_plausibility_ranges", {}).get(table, {})
    if column not in ranges:
        return True
    lo, hi = ranges[column]
    try:
        v = float(value)
    except (TypeError, ValueError):
        return True
    return lo <= v <= hi
