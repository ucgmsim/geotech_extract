"""Constant-column data-quality filter for CPT reports with a flat channel.

A physically real CPT varies with depth in every channel. A depth, a cone
resistance or a sleeve friction that holds a single repeated value is a broken
extraction, so the whole report is discarded. A pore pressure that holds a
single repeated value was not measured (a cone without that sensor, written as
zeros): the column is emptied and the report kept. This runs before the dedup
passes so a flat report cannot be chosen as canonical or pollute fuzzy matching.
"""

import json
import sqlite3
from datetime import UTC, datetime

from geotech_extract.dedup.data_types import QualityRejectEntry, TableConfig
from geotech_extract.dedup.executor import delete_report
from geotech_extract.dedup.velocity import record_has_velocity_profile


def find_constant_column_reports(
    conn: sqlite3.Connection,
    table_cfg: TableConfig,
    columns: list[str],
    min_non_null_rows: int,
) -> list[QualityRejectEntry]:
    """Return reports that have a constant value in at least one of `columns`.

    A column is constant when it has ``>= min_non_null_rows`` non-null values that
    are all equal (``COUNT(DISTINCT col) = 1``). An all-NULL column is never
    constant. The DB is not modified.

    Parameters
    ----------
    conn
        Connection to the (deduped-target) DB.
    table_cfg
        Table configuration for the record type (only CPT is used in practice).
    columns
        Measurement columns to test; each must be in
        ``table_cfg.measurement_value_columns``.
    min_non_null_rows
        Minimum non-null values a column must have before it can be judged
        constant.

    Returns
    -------
    list[QualityRejectEntry]
        One entry per offending report; ``constant_columns`` maps each offending
        column to its constant value.
    """
    valid = set(table_cfg.measurement_value_columns)
    invalid = [c for c in columns if c not in valid]
    if invalid:
        raise ValueError(
            f"quality_filter columns {invalid} are not measurement columns of "
            f"{table_cfg.record_type}: {sorted(valid)}"
        )
    if not columns:
        return []

    report_id_col = table_cfg.report_id_column
    select_terms = [f"m.{report_id_col}", "r.nzgd_id", "COUNT(*) AS n_rows"]
    for i, col in enumerate(columns):
        select_terms.append(f"COUNT({col}) AS nn{i}")
        select_terms.append(f"COUNT(DISTINCT {col}) AS d{i}")
        select_terms.append(f"MIN({col}) AS v{i}")
    having_terms = [
        f"(COUNT({col}) >= ? AND COUNT(DISTINCT {col}) = 1)" for col in columns
    ]
    sql = (
        f"SELECT {', '.join(select_terms)} "
        f"FROM {table_cfg.measurement_table} m "
        f"JOIN {table_cfg.report_table} r ON r.{report_id_col} = m.{report_id_col} "
        f"GROUP BY m.{report_id_col}, r.nzgd_id "
        f"HAVING {' OR '.join(having_terms)}"
    )

    entries: list[QualityRejectEntry] = []
    for row in conn.execute(sql, [min_non_null_rows] * len(columns)).fetchall():
        report_id, nzgd_id, n_rows = row[0], row[1], row[2]
        constant_columns: dict[str, float] = {}
        for i, col in enumerate(columns):
            nn, distinct, value = row[3 + i * 3], row[4 + i * 3], row[5 + i * 3]
            if nn >= min_non_null_rows and distinct == 1:
                constant_columns[col] = value
        entries.append(
            QualityRejectEntry(
                record_type=table_cfg.record_type,
                nzgd_id=nzgd_id,
                report_id=report_id,
                reason="constant_column",
                constant_columns=constant_columns,
                n_rows=n_rows,
            )
        )
    return entries


def apply_quality_filter(
    conn: sqlite3.Connection,
    entries: list[QualityRejectEntry],
    run_id: int,
    table_cfg: TableConfig,
    failures: list[dict] | None = None,
) -> int:
    """Delete each report in `entries` and record it in `quality_reject`.

    Each report is deleted in its own SAVEPOINT (via ``executor.delete_report``),
    so one failure only rolls back that report. Failures are appended to
    `failures` (shared with the dedup failures report). Returns the number of
    reports successfully discarded.
    """
    if not entries:
        return 0
    cur = conn.cursor()
    n_discarded = 0
    for entry in entries:
        savepoint = f"quality_reject_{entry.report_id}"
        cur.execute(f"SAVEPOINT {savepoint}")
        try:
            delete_report(conn, entry.report_id, table_cfg)
            cur.execute(
                "INSERT INTO quality_reject (run_id, record_type, nzgd_id, report_id, "
                "reason, constant_columns_json, n_rows, rejected_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    entry.record_type,
                    entry.nzgd_id,
                    entry.report_id,
                    entry.reason,
                    json.dumps(entry.constant_columns),
                    entry.n_rows,
                    datetime.now(UTC).isoformat(),
                ),
            )
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            n_discarded += 1
        except Exception as exc:  # noqa: BLE001 — one bad report must not abort the rest
            cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            if failures is not None:
                # A discard is not a merge: no records are merged, so
                # merged_nzgd_ids is empty. The offending report's id is a
                # report_id (cpt_id), a different ID space from nzgd_id, so it
                # is carried in the error text rather than in an nzgd_id column.
                failures.append(
                    {
                        "cluster_id": None,
                        "canonical_nzgd_id": entry.nzgd_id,
                        "merged_nzgd_ids": [],
                        "record_type": table_cfg.record_type,
                        "error": f"quality-filter discard of report_id={entry.report_id} failed: {exc!r}",
                    }
                )
    conn.commit()
    return n_discarded


def empty_constant_columns(
    conn: sqlite3.Connection,
    entries: list[QualityRejectEntry],
    run_id: int,
    table_cfg: TableConfig,
    failures: list[dict] | None = None,
) -> int:
    """Empty the constant columns of each report in `entries`, and keep the report.

    Each report is recorded in ``quality_reject`` with the reason
    ``constant_column_emptied`` and the columns that were emptied with the
    value each held.

    Parameters
    ----------
    conn
        Connection to the (deduped-target) DB.
    entries
        The reports with a constant value in a column that is to be emptied,
        as :func:`find_constant_column_reports` gives them.
    run_id
        The deduplication run.
    table_cfg
        Table configuration for the record type.
    failures
        Gains a row for each report whose columns could not be emptied.

    Returns
    -------
    int
        The number of reports whose columns were emptied.
    """
    cur = conn.cursor()
    n_emptied = 0
    for entry in entries:
        savepoint = f"quality_empty_{entry.report_id}"
        cur.execute(f"SAVEPOINT {savepoint}")
        try:
            for column in entry.constant_columns:
                cur.execute(
                    f"UPDATE {table_cfg.measurement_table} SET {column} = NULL "
                    f"WHERE {table_cfg.report_id_column} = ?",
                    (entry.report_id,),
                )
            cur.execute(
                "INSERT INTO quality_reject (run_id, record_type, nzgd_id, report_id, "
                "reason, constant_columns_json, n_rows, rejected_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    entry.record_type,
                    entry.nzgd_id,
                    entry.report_id,
                    "constant_column_emptied",
                    json.dumps(entry.constant_columns),
                    entry.n_rows,
                    datetime.now(UTC).isoformat(),
                ),
            )
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            n_emptied += 1
        except Exception as exc:  # noqa: BLE001 — one bad report must not abort the rest
            cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            if failures is not None:
                failures.append(
                    {
                        "cluster_id": None,
                        "canonical_nzgd_id": entry.nzgd_id,
                        "merged_nzgd_ids": [],
                        "record_type": table_cfg.record_type,
                        "error": f"quality-filter emptying of report_id={entry.report_id} failed: {exc!r}",
                    }
                )
    conn.commit()
    return n_emptied


def delete_emptied_records(
    conn: sqlite3.Connection,
    run_id: int,
    table_cfg: TableConfig,
    failures: list[dict] | None = None,
) -> int:
    """Delete nzgdrecord rows this run's quality filter left with zero reports.

    Candidates are the records this run's filter touched (distinct nzgd_ids in
    ``quality_reject`` for this run and record type). A record is deleted only if
    its report table now has zero rows for it, it has no velocity profile, AND its
    ``merged_into_nzgd_id`` is NULL — never a merge tombstone. This runs before any merge pass, so no
    ``merged_into`` pointers exist yet; the NULL check is belt-and-suspenders.

    Each deletion is its own SAVEPOINT (mirroring ``apply_quality_filter``) and is
    recorded in ``quality_reject_record``. Failures are appended to ``failures``
    (shared with the dedup failures report). Returns the number of records deleted.
    """
    cur = conn.cursor()
    candidates = [
        row[0]
        for row in cur.execute(
            "SELECT DISTINCT nzgd_id FROM quality_reject WHERE run_id = ? AND record_type = ?",
            (run_id, table_cfg.record_type),
        ).fetchall()
    ]
    n_deleted = 0
    for nzgd_id in candidates:
        remaining = cur.execute(
            f"SELECT COUNT(*) FROM {table_cfg.report_table} WHERE nzgd_id = ?",
            (nzgd_id,),
        ).fetchone()[0]
        if remaining != 0:
            continue
        if record_has_velocity_profile(conn, nzgd_id):
            continue  # the record still holds a velocity profile: not empty
        row = cur.execute(
            "SELECT merged_into_nzgd_id FROM nzgdrecord WHERE nzgd_id = ?",
            (nzgd_id,),
        ).fetchone()
        if row is None or row[0] is not None:
            continue  # record missing, or a merge tombstone — never delete
        savepoint = f"quality_reject_record_{nzgd_id}"
        cur.execute(f"SAVEPOINT {savepoint}")
        try:
            n_reports = cur.execute(
                "SELECT COUNT(*) FROM quality_reject "
                "WHERE run_id = ? AND record_type = ? AND nzgd_id = ?",
                (run_id, table_cfg.record_type, nzgd_id),
            ).fetchone()[0]
            cur.execute("DELETE FROM nzgdrecord WHERE nzgd_id = ?", (nzgd_id,))
            cur.execute(
                "INSERT INTO quality_reject_record (run_id, record_type, nzgd_id, "
                "reason, n_reports_discarded, deleted_at) VALUES (?,?,?,?,?,?)",
                (
                    run_id,
                    table_cfg.record_type,
                    nzgd_id,
                    "emptied_by_quality_filter",
                    n_reports,
                    datetime.now(UTC).isoformat(),
                ),
            )
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            n_deleted += 1
        except Exception as exc:  # noqa: BLE001 — one bad record must not abort the rest
            cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            if failures is not None:
                failures.append(
                    {
                        "cluster_id": None,
                        "canonical_nzgd_id": nzgd_id,
                        "merged_nzgd_ids": [],
                        "record_type": table_cfg.record_type,
                        "error": f"emptied-record delete of nzgd_id={nzgd_id} failed: {exc!r}",
                    }
                )
    conn.commit()
    return n_deleted
