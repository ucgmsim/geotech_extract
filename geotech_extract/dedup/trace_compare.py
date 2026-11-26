"""Read the traces of a record of the old shape; their comparison is in ``curate.traces``."""

import sqlite3
from collections import defaultdict

import numpy as np

from geotech_extract.curate.traces import (
    best_trace_score,
    channels_with_data,
    coerce_to_float,
    trace_depth_extent,
    trace_score,
)
from geotech_extract.dedup.data_types import TableConfig

__all__ = [
    "best_trace_score",
    "channels_with_data",
    "coerce_to_float",
    "load_traces",
    "trace_depth_extent",
    "trace_score",
]


def load_traces(
    conn: sqlite3.Connection, nzgd_id: int, table_cfg: TableConfig
) -> dict[int, np.ndarray]:
    """Return `{report_id: ndarray of shape (n_rows, len(value_columns))}` for one nzgd_id.

    Columns appear in the order given by `table_cfg.measurement_value_columns`;
    the first must be `depth_m` so column 0 of each array is depth. Non-numeric
    measurement values (e.g., SPT `ISPT_REP` blow-count strings) become NaN.
    """
    value_cols_with_m = ", ".join(f"m.{c}" for c in table_cfg.measurement_value_columns)
    cur = conn.cursor()
    cur.execute(
        f"SELECT r.{table_cfg.report_id_column}, {value_cols_with_m} "
        f"FROM {table_cfg.measurement_table} m "
        f"JOIN {table_cfg.report_table} r "
        f"ON r.{table_cfg.report_id_column} = m.{table_cfg.report_id_column} "
        f"WHERE r.nzgd_id = ? "
        f"ORDER BY r.{table_cfg.report_id_column}, m.depth_m",
        (nzgd_id,),
    )
    rows_by_report: dict[int, list[tuple]] = defaultdict(list)
    for row in cur.fetchall():
        rid = row[0]
        rows_by_report[rid].append(tuple(coerce_to_float(v) for v in row[1:]))
    return {rid: np.array(rows, dtype=float) for rid, rows in rows_by_report.items()}
