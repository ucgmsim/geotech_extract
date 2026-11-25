"""Post-dedup within-record supplemental-value consolidation.

After the dedup passes, one nzgd_id can have several surviving cptreport rows
(format-sibling files that landed in different trace clusters). A supplemental
value extracted from one sibling never reaches the others. This step gives each
surviving row that lacks a value the value of the record, where the rows of
the record that hold one agree on it. A level is filled with its method and a
reason with its words, those of the row that the reader of the values would
choose among the rows that hold the value
(``supplemental_choice.choose_among``): the better kind first (a measured
level before a stated one), then the row that has the trace, then the first.
An assumed or estimated level has columns of its own and never fills the
groundwater level. Only empty cells are filled: what a row's own sheet states
is never replaced. Where the rows state different values (of a reason,
different classes), nothing is filled and the values are reported: which of
them holds for a row whose own sheet states none is not for this step to
decide.
"""

import json
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from geotech_extract.dedup import supplemental_choice
from geotech_extract.dedup.data_types import TableConfig


def consolidate_within_record_supplemental(
    conn: sqlite3.Connection,
    table_cfg: TableConfig,
    run_id: int,
    settings: Mapping[str, Any],
    failures: list[dict] | None = None,
) -> tuple[int, int]:
    """Fill each nzgd_id's surviving rows with the values its rows agree on.

    Writes one dedup_audit row per affected nzgd_id
    (match_pass='supplemental_consolidation'), recording filled cells in
    metadata_copied_json and, for each value the rows state differently and
    of which nothing was therefore filled, the values they state in
    metadata_conflicts_json.

    Parameters
    ----------
    conn : sqlite3.Connection
        The deduped target database.
    table_cfg : TableConfig
        The tables of the record type being consolidated. Only CPT reports
        have values beside a trace: nothing is done for another type.
    run_id : int
        The dedup run the audit rows belong to.
    settings : Mapping[str, Any]
        The deduplication settings. None is used: the values are chosen by
        the rule of their reader, not judged by a range. Taken so that every
        pass is called alike.
    failures : list[dict] or None
        If given, a per-record error appends `{nzgd_id, error}` and the run
        continues; otherwise the error is re-raised.

    Returns
    -------
    tuple[int, int]
        (n_records_changed, n_cells_filled), a cell being one value with its
        method or its words.
    """
    if table_cfg.record_type != "CPT":
        # The values beside a trace are those of CPT reports.
        return 0, 0
    table = table_cfg.report_table
    id_col = table_cfg.report_id_column
    cols = supplemental_choice.columns_in(conn, table)
    if not cols:
        return 0, 0
    names = supplemental_choice.names_in(conn)

    cur = conn.cursor()
    cur.execute(
        f"SELECT nzgd_id, {id_col}, has_cpt_data, {', '.join(cols)} FROM {table} "
        f"ORDER BY nzgd_id, {id_col}"
    )
    rows_by_nzgd: dict[int, list[dict]] = {}
    for row in cur.fetchall():
        rec = {"_id": row[1], "has_cpt_data": row[2], **dict(zip(cols, row[3:]))}
        rows_by_nzgd.setdefault(row[0], []).append(rec)

    n_records_changed = 0
    n_cells_filled = 0

    for nzgd_id, rows in rows_by_nzgd.items():
        if len(rows) < 2:
            continue
        savepoint = f"supp_consol_{nzgd_id}"
        cur.execute(f"SAVEPOINT {savepoint}")
        try:
            copied: dict[str, dict] = {}
            conflicts: dict[str, dict] = {}
            for value_col, choice in supplemental_choice.choose_among(
                rows, names
            ).items():
                stated = sorted({value for value, _ in choice.candidates})
                if len(stated) > 1:
                    # The rows differ: nothing is filled, and they are named.
                    conflicts[value_col] = {"values": stated}
                    continue
                values = {c: v for c, v in choice.values.items() if c in cols}
                filled = []
                for r in rows:
                    if r[value_col] is not None:
                        continue  # what its own sheet states is never replaced
                    set_clause = ", ".join(f"{c} = ?" for c in values)
                    cur.execute(
                        f"UPDATE {table} SET {set_clause} WHERE {id_col} = ?",
                        (*values.values(), r["_id"]),
                    )
                    r.update(values)
                    filled.append(r["_id"])
                    n_cells_filled += 1
                if filled:
                    copied[value_col] = {
                        "value": values[value_col],
                        "source_report_id": choice.source_id,
                        "target_report_ids": filled,
                    }

            if copied or conflicts:
                cur.execute(
                    "INSERT INTO dedup_audit (run_id, cluster_id, canonical_nzgd_id, "
                    "merged_nzgd_id, record_type, match_pass, report_pairs_json, "
                    "metadata_copied_json, metadata_conflicts_json, merged_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        nzgd_id,
                        nzgd_id,
                        nzgd_id,
                        table_cfg.record_type,
                        "supplemental_consolidation",
                        json.dumps([]),
                        json.dumps(copied) if copied else None,
                        json.dumps(conflicts) if conflicts else None,
                        datetime.now(UTC).isoformat(),
                    ),
                )
            if copied:
                n_records_changed += 1
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception as exc:
            cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            if failures is not None:
                failures.append({"nzgd_id": nzgd_id, "error": repr(exc)})
                continue
            raise
    conn.commit()
    return n_records_changed, n_cells_filled
