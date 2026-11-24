"""Pluggable canonical-selection rules for within-record consolidation."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from geotech_extract.dedup.data_types import TableConfig


@dataclass(frozen=True)
class ClusterRow:
    """Compact summary of one cptreport/sptreport row for selector input."""

    report_id: int  # cpt_id or spt_id
    has_data: bool  # has_cpt_data=1 for CPT; measurement_row_count > 0 for SPT
    measurement_row_count: int
    metadata_non_null_count: int  # non-NULL fields in cptreport/sptreport metadata
    depth_span: float  # max_depth - min_depth of the trace; 0.0 if no finite depth
    # Channels of the trace (qc, fs, u2) that hold a value.
    channels_with_data: int = 0


CanonicalSelector = Callable[[Sequence[ClusterRow], TableConfig], int]


def default_within_record_canonical(
    cluster_rows: Sequence[ClusterRow],
    table_cfg: TableConfig,
) -> int:
    """Prefer rows with data; then the most channels, the widest depth span, the smallest id.

    The channels come first so that a copy of a sounding with its pore
    pressure is kept over a copy whose pore pressure is empty.
    """
    candidates = [r for r in cluster_rows if r.has_data] or list(cluster_rows)
    return min(
        candidates,
        key=lambda r: (-r.channels_with_data, -r.depth_span, r.report_id),
    ).report_id
