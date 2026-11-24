"""Pass 1: bit-exact match via per-trace fingerprint hashing."""

import sqlite3
from collections import defaultdict
from collections.abc import Mapping
from itertools import combinations
from typing import Any

from tqdm import tqdm

from geotech_extract.dedup.cluster import connected_components_from_edges
from geotech_extract.dedup.data_types import (
    MergePlanEntry,
    ReportPairMatch,
    TableConfig,
)
from geotech_extract.dedup.distance import haversine_m
from geotech_extract.dedup.fingerprint import compute_trace_hash
from geotech_extract.dedup.selection import select_canonical
from geotech_extract.sounding_names import sounding_relation

# The columns of the report of identical pairs that are not merged.
NOT_MERGED_REPORT_COLUMNS = (
    "record_type",
    "nzgd_id_a",
    "nzgd_id_b",
    "report_id_a",
    "report_id_b",
    "investigation_name_a",
    "investigation_name_b",
    "distance_m",
    "n_readings",
    "reason",
)
_IN_A_GROUP_NOT_MERGED = "in a group with boreholes that are not merged"


def why_not_the_same_borehole(
    distance_m: float,
    name: str | None,
    other_name: str | None,
    rules: Mapping[str, Any],
) -> str | None:
    """Say why two borehole records cannot be one borehole, whatever they hold.

    The same readings are not enough: the boreholes of one site can come
    out of the extraction with the same readings, and a log can be filed a
    second time under coordinates far away.

    Parameters
    ----------
    distance_m : float
        The distance between the two records, in metres.
    name : str or None
        The investigation name of one record.
    other_name : str or None
        The investigation name of the other record.
    rules : Mapping[str, Any]
        The ``same_borehole`` settings; ``max_distance_m`` is used.

    Returns
    -------
    str or None
        The reason, or None if nothing says they are two boreholes.
    """
    if distance_m > rules["max_distance_m"]:
        return f"farther apart than {rules['max_distance_m']:g} m"
    if sounding_relation(name, other_name) == "conflicts":
        return "the investigation names are of different boreholes"
    return None


def _n_readings(rows: list[tuple]) -> int:
    """Count the distinct rows of a trace that hold a number beside the depth.

    A reported result in words ("N=R") is not a reading: two logs that share
    nothing but such words are not shown to be one log.
    """
    return len(
        {
            row
            for row in rows
            if any(
                value is not None and not isinstance(value, str) for value in row[1:]
            )
        }
    )


def _compute_report_hashes(
    conn: sqlite3.Connection, table_cfg: TableConfig
) -> tuple[dict[int, bytes], dict[int, int]]:
    """Compute one fingerprint per non-merged report, and count its readings.

    Returns a dict `{report_id: hash}` and a dict `{report_id: number of
    readings}`. Only reports whose nzgd_id has
    `merged_into_nzgd_id IS NULL` are processed (so a re-run after pass 1
    doesn't re-hash already-merged data). Streams the full measurement table
    in (report_id, depth) order and filters in Python — using an `IN (?, ?, ...)`
    clause is not viable with ~144k cpt_ids (exceeds SQLite's host-parameter limit).
    """
    report_id_col = table_cfg.report_id_column
    cur = conn.cursor()
    cur.execute(
        f"SELECT r.{report_id_col} "
        f"FROM {table_cfg.report_table} r "
        f"JOIN nzgdrecord n ON n.nzgd_id = r.nzgd_id "
        f"WHERE n.merged_into_nzgd_id IS NULL"
    )
    active_report_ids: set[int] = {r[0] for r in cur.fetchall()}
    if not active_report_ids:
        return {}, {}

    select_cols = ", ".join(table_cfg.measurement_value_columns)
    cur.execute(
        f"SELECT {report_id_col}, {select_cols} "
        f"FROM {table_cfg.measurement_table} "
        f"ORDER BY {report_id_col}, depth_m"
    )

    hashes: dict[int, bytes] = {}
    n_readings: dict[int, int] = {}
    current_id: int | None = None
    current_rows: list[tuple] = []
    for row in tqdm(cur, desc=f"hashing {table_cfg.measurement_table}"):
        rid = row[0]
        if rid not in active_report_ids:
            continue
        if rid != current_id:
            if current_id is not None:
                hashes[current_id] = compute_trace_hash(current_rows)
                n_readings[current_id] = _n_readings(current_rows)
                current_rows = []
            current_id = rid
        current_rows.append(row[1:])
    if current_id is not None:
        hashes[current_id] = compute_trace_hash(current_rows)
        n_readings[current_id] = _n_readings(current_rows)
    return hashes, n_readings


def _pairs_of_one_borehole(
    conn: sqlite3.Connection,
    table_cfg: TableConfig,
    pairs: list[tuple[int, int, int, int, str]],
    n_readings: Mapping[int, int],
    rules: Mapping[str, Any],
    not_merged: list[dict[str, Any]],
) -> list[tuple[int, int, int, int, str]]:
    """Keep the identical pairs whose two records are one borehole.

    Parameters
    ----------
    conn : sqlite3.Connection
        The database being deduplicated.
    table_cfg : TableConfig
        The tables of the record type.
    pairs : list[tuple[int, int, int, int, str]]
        The pairs of reports with the same trace, each as (record, report,
        other record, other report, hash).
    n_readings : Mapping[int, int]
        The number of readings of each report.
    rules : Mapping[str, Any]
        The ``same_borehole`` settings.
    not_merged : list[dict[str, Any]]
        Gains a row (see ``NOT_MERGED_REPORT_COLUMNS``) for each pair that is
        left out.

    Returns
    -------
    list[tuple[int, int, int, int, str]]
        The pairs to merge. Two records are merged if nothing says they are
        two boreholes (see :func:`why_not_the_same_borehole`) and one of the
        traces they share has ``min_readings`` readings or more. A group of
        records joined by such merges is left out as a whole if any two of
        its records are two boreholes, whether or not those two share a
        trace: a record that could be either of two boreholes is neither.
    """
    place_and_name = {
        nzgd_id: (latitude, longitude, name)
        for nzgd_id, latitude, longitude, name in conn.execute(
            "SELECT nzgd_id, latitude, longitude, original_investigation_name "
            "FROM nzgdrecord"
        )
    }

    def distance_m(nz_a: int, nz_b: int) -> float:
        return haversine_m(*place_and_name[nz_a][:2], *place_and_name[nz_b][:2])

    def two_boreholes(nz_a: int, nz_b: int) -> str | None:
        return why_not_the_same_borehole(
            distance_m(nz_a, nz_b),
            place_and_name[nz_a][2],
            place_and_name[nz_b][2],
            rules,
        )

    most_readings: dict[tuple[int, int], int] = defaultdict(int)
    for nz_a, rep_a, nz_b, _rep_b, _ in pairs:
        records = (min(nz_a, nz_b), max(nz_a, nz_b))
        most_readings[records] = max(most_readings[records], n_readings[rep_a])
    reason_of = {
        records: two_boreholes(*records)
        or (
            None
            if readings >= rules["min_readings"]
            else f"fewer than {rules['min_readings']} readings"
        )
        for records, readings in most_readings.items()
    }

    group_of = connected_components_from_edges(
        records for records, reason in reason_of.items() if reason is None
    )
    members: dict[int, list[int]] = defaultdict(list)
    for nzgd_id, group in group_of.items():
        members[group].append(nzgd_id)
    groups_left_alone = {
        group
        for group, nzgd_ids in members.items()
        if any(two_boreholes(nz_a, nz_b) for nz_a, nz_b in combinations(nzgd_ids, 2))
    }

    kept = []
    for pair in pairs:
        nz_a, rep_a, nz_b, rep_b, _ = pair
        reason = reason_of[(min(nz_a, nz_b), max(nz_a, nz_b))]
        if reason is None and group_of[nz_a] in groups_left_alone:
            reason = _IN_A_GROUP_NOT_MERGED
        if reason is None:
            kept.append(pair)
            continue
        not_merged.append(
            {
                "record_type": table_cfg.record_type,
                "nzgd_id_a": nz_a,
                "nzgd_id_b": nz_b,
                "report_id_a": rep_a,
                "report_id_b": rep_b,
                "investigation_name_a": place_and_name[nz_a][2],
                "investigation_name_b": place_and_name[nz_b][2],
                "distance_m": round(distance_m(nz_a, nz_b), 1),
                "n_readings": n_readings[rep_a],
                "reason": reason,
            }
        )
    return kept


def generate_hash_merge_plan(
    conn: sqlite3.Connection,
    table_cfg: TableConfig,
    same_borehole: Mapping[str, Any] | None = None,
    not_merged: list[dict[str, Any]] | None = None,
) -> list[MergePlanEntry]:
    """Produce a list of MergePlanEntry for byte-identical traces across nzgd_ids.

    Parameters
    ----------
    conn : sqlite3.Connection
        The database being deduplicated.
    table_cfg : TableConfig
        The tables of the record type.
    same_borehole : Mapping[str, Any] or None
        The ``same_borehole`` settings, for borehole records: two records
        with the same trace are then merged only if
        :func:`why_not_the_same_borehole` finds no reason against it. None
        merges every pair of records with the same trace.
    not_merged : list[dict[str, Any]] or None
        If given, gains a row (see ``NOT_MERGED_REPORT_COLUMNS``) for each
        pair with the same trace that is not merged.

    Returns
    -------
    list[MergePlanEntry]
        One entry for each record to merge into another.
    """
    hashes, n_readings = _compute_report_hashes(conn, table_cfg)
    if not hashes:
        return []

    # Build report_id → nzgd_id lookup by scanning the full report table and
    # filtering in Python (an `IN (...)` clause would exceed the host-parameter limit).
    cur = conn.cursor()
    cur.execute(
        f"SELECT {table_cfg.report_id_column}, nzgd_id FROM {table_cfg.report_table}"
    )
    report_to_nzgd = {rid: nz for rid, nz in cur.fetchall() if rid in hashes}

    # Bucket reports by hash; drop singletons; drop buckets confined to one nzgd_id.
    by_hash: dict[bytes, list[int]] = defaultdict(list)
    for rid, h in hashes.items():
        by_hash[h].append(rid)
    cross_nzgd_buckets = []
    for h, rids in by_hash.items():
        if len(rids) < 2:
            continue
        nz_set = {report_to_nzgd[r] for r in rids}
        if len(nz_set) >= 2:
            cross_nzgd_buckets.append((h, rids))

    if not cross_nzgd_buckets:
        return []

    # Build a single list of all cross-nzgd_id matched pairs, carrying the hash hex.
    all_matched_pairs: list[tuple[int, int, int, int, str]] = []
    for h, rids in cross_nzgd_buckets:
        h_hex = h.hex()
        for a, b in combinations(rids, 2):
            nz_a, nz_b = report_to_nzgd[a], report_to_nzgd[b]
            if nz_a == nz_b:
                continue
            all_matched_pairs.append((nz_a, a, nz_b, b, h_hex))

    if same_borehole is not None:
        all_matched_pairs = _pairs_of_one_borehole(
            conn,
            table_cfg,
            all_matched_pairs,
            n_readings,
            same_borehole,
            [] if not_merged is None else not_merged,
        )
        if not all_matched_pairs:
            return []

    edges = [(nz_a, nz_b) for nz_a, _, nz_b, _, _ in all_matched_pairs]

    nzgd_to_cluster = connected_components_from_edges(edges)
    clusters: dict[int, list[int]] = defaultdict(list)
    for nz, cl in nzgd_to_cluster.items():
        clusters[cl].append(nz)

    plan: list[MergePlanEntry] = []
    for cluster_id, nzgd_ids in clusters.items():
        cluster_set = set(nzgd_ids)
        cluster_pairs = [
            (nz_a, rep_a, nz_b, rep_b, h_hex)
            for nz_a, rep_a, nz_b, rep_b, h_hex in all_matched_pairs
            if nz_a in cluster_set and nz_b in cluster_set
        ]

        canonical = select_canonical(
            conn,
            nzgd_ids,
            [(nz_a, ra, nz_b, rb) for nz_a, ra, nz_b, rb, _ in cluster_pairs],
            table_cfg,
        )
        # For each non-canonical nzgd_id, build a MergePlanEntry.
        for merged_nz in nzgd_ids:
            if merged_nz == canonical:
                continue
            # Matched pairs between (canonical, merged_nz): orient with canonical first.
            entry_matched_pairs: list[ReportPairMatch] = []
            for nz_a, rep_a, nz_b, rep_b, h_hex in cluster_pairs:
                if {nz_a, nz_b} == {canonical, merged_nz}:
                    if nz_a == canonical:
                        entry_matched_pairs.append(
                            ReportPairMatch(rep_a, rep_b, {"hash": h_hex})
                        )
                    else:
                        entry_matched_pairs.append(
                            ReportPairMatch(rep_b, rep_a, {"hash": h_hex})
                        )
            # Reports unique to merged_nz: query its report ids, subtract matched.
            cur.execute(
                f"SELECT {table_cfg.report_id_column} FROM {table_cfg.report_table} "
                f"WHERE nzgd_id = ?",
                (merged_nz,),
            )
            merged_reports = {r[0] for r in cur.fetchall()}
            matched_merged_ids = {p.merged_report_id for p in entry_matched_pairs}
            unique_ids = sorted(merged_reports - matched_merged_ids)
            plan.append(
                MergePlanEntry(
                    cluster_id=cluster_id,
                    canonical_nzgd_id=canonical,
                    merged_nzgd_id=merged_nz,
                    record_type=table_cfg.record_type,
                    match_pass="hash",
                    matched_pairs=entry_matched_pairs,
                    unique_merged_report_ids=unique_ids,
                )
            )
    return plan
