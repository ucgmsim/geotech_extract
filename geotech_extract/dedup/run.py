"""Cross-record CPT/SPT deduplication of a built database.

Copies a source NZGD SQLite DB to a target path, then applies the deduplication
passes to the copy: within-record consolidation (Pass 0), bit-exact hash
matching (Pass 1), and metadata-blocked fuzzy matching (Pass 2), followed by
supplemental consolidation. The deduped DB is written to the target path and
the CSV reports to the report directory. The source DB is never modified.
"""

import csv
import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from geotech_extract.dedup import supplemental_choice
from geotech_extract.dedup.data_types import CPT_TABLE_CONFIG, SPT_TABLE_CONFIG
from geotech_extract.dedup.executor import apply_merge_plan
from geotech_extract.dedup.pass0_within_record import (
    apply_within_record_consolidation_plan,
    generate_within_record_consolidation_plan,
)
from geotech_extract.dedup.pass1_hash import generate_hash_merge_plan
from geotech_extract.dedup.pass2_fuzzy import generate_fuzzy_merge_plan
from geotech_extract.dedup.quality_filter import (
    apply_quality_filter,
    delete_emptied_records,
    empty_constant_columns,
    find_constant_column_reports,
)
from geotech_extract.dedup.reports import (
    write_calibration_report,
    write_dedup_report,
    write_failures_report,
    write_not_merged_report,
    write_quality_filter_report,
    write_quality_reject_record_report,
    write_supplemental_consolidation_report,
)
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.dedup.supplemental_consolidation import (
    consolidate_within_record_supplemental,
)
from geotech_extract.dedup.velocity import (
    REPORT_COLUMNS as VELOCITY_REPORT_COLUMNS,
)
from geotech_extract.dedup.velocity import (
    REPORT_FILE_NAME as VELOCITY_REPORT_FILE_NAME,
)
from geotech_extract.dedup.velocity import (
    consolidate_velocity_profiles,
    has_velocity_tables,
)
from geotech_extract.dedup.verify import find_spt_format_orphans


class DedupError(Exception):
    """Raised when a deduplication run cannot go ahead."""


def _echo(message: str, err: bool = False) -> None:
    """Print one line and flush it, as the command this was lifted from did.

    Parameters
    ----------
    message : str
        The line to print.
    err : bool
        If True, print to standard error instead of standard output.
    """
    print(message, file=sys.stderr if err else sys.stdout, flush=True)


def code_version() -> str:
    """Return the current git commit hash for provenance, or ``"unknown"``.

    Returns
    -------
    str
        The full HEAD commit hash of the repository containing this module, or
        ``"unknown"`` if git is unavailable or the command fails.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            cwd=Path(__file__).resolve().parents[2],
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except OSError:
        pass
    return "unknown"


def deduplicate(
    source: Path,
    target: Path,
    report_dir: Path,
    settings: Mapping[str, Any],
    *,
    skip_cpt: bool = False,
    skip_spt: bool = False,
    skip_quality_filter: bool = False,
) -> None:
    """Run the dedup pipeline against ``source``, producing a deduped DB at ``target``.

    Copies ``source`` to ``target`` and applies, to the copy, the constant-column
    quality filter followed by the deduplication passes (quality filter,
    within-record consolidation, hash matching, fuzzy matching, then supplemental
    consolidation), writing the deduped DB to ``target`` and the CSV reports to
    ``report_dir``. A read-only post-run check confirms no cross-record SPT merge
    dropped the only copy of an AGS/PDF format. The source DB is never modified.

    A database built before the values beside a CPT trace were read by their
    labels is refused before it is copied, whichever record types are
    skipped: its kinds of groundwater level are not those by which the values
    are chosen, and the summary refuses its deduplicated copy all the same.

    Parameters
    ----------
    source : Path
        Path to the source NZGD SQLite DB. Opened read-only; never modified.
    target : Path
        Path for the deduped output DB. Its folder must exist. An existing
        file is never overwritten.
    report_dir : Path
        The existing folder the CSV reports are written to.
    settings : Mapping[str, Any]
        The deduplication settings. They are recorded whole, as JSON, in the
        run's ``dedup_run`` row.
    skip_cpt : bool
        If True, skip deduplication of CPT records.
    skip_spt : bool
        If True, skip deduplication of SPT (borehole) records.
    skip_quality_filter : bool
        If True, skip the constant-column quality filter for all record types.

    Raises
    ------
    DedupError
        If ``target`` already exists.
    supplemental_choice.EarlierDatabaseError
        If ``source`` was built by an earlier version of gex
        (``supplemental_choice.refuse_earlier_version``). Nothing is copied
        and nothing is written.
    """
    if target.exists():
        raise DedupError(
            f"Target {target} already exists; refusing to overwrite. Delete it and rerun."
        )
    supplemental_choice.refuse_earlier_version(source)
    _echo(f"Copying {source} → {target} ...")
    shutil.copyfile(source, target)

    conn = sqlite3.connect(target)
    conn.execute("PRAGMA foreign_keys = ON")
    apply_dedup_schema(conn)

    config_snapshot = json.dumps(settings)
    started = datetime.now(UTC).isoformat()
    cur = conn.execute(
        "INSERT INTO dedup_run (started_at, source_db_path, script_version, config_snapshot_json) "
        "VALUES (?, ?, ?, ?)",
        (started, str(source), code_version(), config_snapshot),
    )
    run_id = cur.lastrowid
    conn.commit()

    out_dir = report_dir
    fuzzy_thresholds = {
        **settings["fuzzy_pass"],
        "random_pair_sample_size": settings["calibration"]["random_pair_sample_size"],
    }

    all_failures: list[dict] = []
    not_merged: list[dict] = []
    total_clusters = 0
    total_records = 0

    within_enabled = set(
        settings.get("within_record", {}).get("enabled_record_types", ["CPT", "BH"])
    )
    qf_cfg = settings.get("quality_filter", {})
    qf_enabled = set(qf_cfg.get("enabled_record_types", []))
    qf_columns = qf_cfg.get("constant_columns", {})
    qf_min_rows = qf_cfg.get("min_non_null_rows", 3)
    for cfg, skip in ((CPT_TABLE_CONFIG, skip_cpt), (SPT_TABLE_CONFIG, skip_spt)):
        if skip:
            _echo(f"Skipping {cfg.record_type} per CLI flag.")
            continue
        if not skip_quality_filter and cfg.record_type in qf_enabled:
            _echo(
                f"[{cfg.record_type}] Quality filter: discarding constant-column reports ..."
            )
            qf_entries = find_constant_column_reports(
                conn, cfg, qf_columns.get(cfg.record_type, []), qf_min_rows
            )
            n_qf = apply_quality_filter(
                conn, qf_entries, run_id, cfg, failures=all_failures
            )
            _echo(f"[{cfg.record_type}] Quality filter: discarded {n_qf} reports.")
            n_emptied = delete_emptied_records(conn, run_id, cfg, failures=all_failures)
            _echo(
                f"[{cfg.record_type}] Quality filter: deleted {n_emptied} emptied records."
            )
            # After the discards: a report that goes has no column to empty.
            n_columns = empty_constant_columns(
                conn,
                find_constant_column_reports(
                    conn,
                    cfg,
                    qf_cfg.get("emptied_if_constant", {}).get(cfg.record_type, []),
                    qf_min_rows,
                ),
                run_id,
                cfg,
                failures=all_failures,
            )
            _echo(
                f"[{cfg.record_type}] Quality filter: emptied a constant column "
                f"of {n_columns} reports."
            )
        if cfg.record_type in within_enabled:
            _echo(f"[{cfg.record_type}] Pass 0: within-record consolidation ...")
            pass0_thresholds = {
                "trace_score_max": settings["fuzzy_pass"]["trace_score_max"],
                "trace_resample_step_m": settings["fuzzy_pass"][
                    "trace_resample_step_m"
                ],
            }
            within_plan = generate_within_record_consolidation_plan(
                conn, cfg, pass0_thresholds, settings
            )
            c0, r0 = apply_within_record_consolidation_plan(
                conn,
                within_plan,
                run_id,
                cfg,
                settings,
                failures=all_failures,
            )
            _echo(
                f"[{cfg.record_type}] Pass 0: absorbed {r0} rows across {c0} clusters."
            )
        else:
            _echo(
                f"[{cfg.record_type}] Pass 0: skipped (not in within_record.enabled_record_types)."
            )
            c0, r0 = 0, 0
        _echo(f"[{cfg.record_type}] Pass 1: hash ...")
        hash_plan = generate_hash_merge_plan(
            conn,
            cfg,
            settings["hash_pass"]["same_borehole"] if cfg.record_type == "BH" else None,
            not_merged,
        )
        c1, r1 = apply_merge_plan(
            conn, hash_plan, run_id, cfg, settings, failures=all_failures
        )
        _echo(f"[{cfg.record_type}] Pass 1: merged {r1} records across {c1} clusters.")

        _echo(f"[{cfg.record_type}] Pass 2: fuzzy ...")
        calibration: dict = {}
        fuzzy_plan = generate_fuzzy_merge_plan(
            conn, cfg, fuzzy_thresholds, calibration_collector=calibration
        )
        c2, r2 = apply_merge_plan(
            conn, fuzzy_plan, run_id, cfg, settings, failures=all_failures
        )
        _echo(f"[{cfg.record_type}] Pass 2: merged {r2} records across {c2} clusters.")

        # The values beside a trace are those of CPT reports.
        if cfg.record_type == "CPT" and cfg.record_type in within_enabled:
            _echo(f"[{cfg.record_type}] Supplemental consolidation ...")
            supp_records, supp_cells = consolidate_within_record_supplemental(
                conn, cfg, run_id, settings, failures=all_failures
            )
            _echo(
                f"[{cfg.record_type}] Supplemental consolidation: filled {supp_cells} "
                f"cells across {supp_records} records."
            )

        # Write a per-record-type calibration file when there's content
        if calibration.get("positive") or calibration.get("negative"):
            cal_path = (
                out_dir
                / f"{cfg.record_type.lower()}_{settings['output']['calibration_report_filename']}"
            )
            write_calibration_report(
                calibration.get("positive", []),
                calibration.get("negative", []),
                cal_path,
            )

        total_clusters += c0 + c1 + c2
        total_records += r0 + r1 + r2

    # Velocity profiles belong to records, so they follow the merges above.
    if has_velocity_tables(conn):
        _echo("Velocity profiles: following merged records ...")
        velocity_actions = consolidate_velocity_profiles(conn)
        velocity_report_path = out_dir / VELOCITY_REPORT_FILE_NAME
        with open(velocity_report_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(VELOCITY_REPORT_COLUMNS))
            writer.writeheader()
            writer.writerows(velocity_actions)
        _echo(
            f"Velocity profiles: {len(velocity_actions)} moved or removed; "
            f"report at {velocity_report_path}."
        )

    finished = datetime.now(UTC).isoformat()
    conn.execute(
        "UPDATE dedup_run SET finished_at = ?, n_clusters_merged = ?, n_records_merged = ? WHERE run_id = ?",
        (finished, total_clusters, total_records, run_id),
    )
    conn.commit()

    report_path = out_dir / settings["output"]["report_filename"]
    write_dedup_report(conn, run_id, report_path)

    supp_report_path = (
        out_dir / settings["output"]["supplemental_consolidation_report_filename"]
    )
    write_supplemental_consolidation_report(conn, run_id, supp_report_path)
    _echo(f"Supplemental consolidation report at {supp_report_path}.")

    qf_report_path = out_dir / settings["output"]["quality_filter_report_filename"]
    write_quality_filter_report(conn, run_id, qf_report_path)
    _echo(f"Quality filter report at {qf_report_path}.")

    qrr_report_path = (
        out_dir / settings["output"]["quality_reject_record_report_filename"]
    )
    write_quality_reject_record_report(conn, run_id, qrr_report_path)
    _echo(f"Quality reject record report at {qrr_report_path}.")

    not_merged_path = out_dir / settings["output"]["not_merged_report_filename"]
    write_not_merged_report(not_merged, not_merged_path)
    _echo(
        f"{len(not_merged)} pair(s) of boreholes with the same readings not merged; "
        f"see {not_merged_path}."
    )

    if all_failures:
        failures_path = out_dir / settings["output"]["failures_filename"]
        write_failures_report(all_failures, failures_path)
        _echo(f"{len(all_failures)} cluster(s) failed; see {failures_path}")

    # Post-run verification (read-only): confirm no cross-record SPT merge dropped the
    # only copy of an AGS/PDF format. Deleted reports survive only in `source`, so open
    # it read-only to recover their formats.
    source_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        spt_format_orphans = find_spt_format_orphans(conn, source_conn)
    finally:
        source_conn.close()
    n_spt_cross_record = conn.execute(
        "SELECT COUNT(*) FROM dedup_audit WHERE record_type = 'BH' "
        "AND match_pass IN ('hash', 'fuzzy')"
    ).fetchone()[0]
    if spt_format_orphans:
        orphans_path = out_dir / "dedup_spt_format_orphans.csv"
        with open(orphans_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(spt_format_orphans[0].keys()))
            writer.writeheader()
            writer.writerows(spt_format_orphans)
        _echo(
            f"VERIFY FAIL: {len(spt_format_orphans)} cross-record SPT merge(s) dropped the "
            f"only copy of an AGS/PDF format; see {orphans_path}.",
            err=True,
        )
    else:
        _echo(
            f"VERIFY OK: {n_spt_cross_record} cross-record SPT merges checked; "
            f"no orphaned AGS/PDF formats."
        )

    _echo(f"Done. Deduped DB at {target}. Report at {report_path}.")
    conn.close()
