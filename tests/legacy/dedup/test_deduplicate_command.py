"""Tests for the transitional command that wraps the deduplication function."""

import json
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from geotech_extract.config import load_defaults
from geotech_extract.legacy_scripts.deduplicate import app
from geotech_extract.parameters import dedup_parameters
from tests.legacy.dedup.conftest import write_source_db

_REPORTS = {
    "dedup_report.csv",
    "supplemental_consolidation_report.csv",
    "quality_filter_report.csv",
    "quality_reject_record_report.csv",
    "cpt_calibration_report.csv",
}


def test_default_target_is_named_after_the_source_with_reports_beside_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "main.db"
    write_source_db(source)

    result = CliRunner().invoke(app, ["--source", str(source)])

    assert result.exit_code == 0, result.output
    target = tmp_path / "main_deduped.db"
    assert {path.name for path in tmp_path.iterdir()} == {
        "main.db",
        "main_deduped.db",
        *_REPORTS,
    }
    lines = result.stdout.splitlines()
    assert lines[0] == f"Copying {source} → {target} ..."
    assert lines[-1] == (
        f"Done. Deduped DB at {target}. Report at {tmp_path / 'dedup_report.csv'}."
    )
    assert len(lines) == 22
    conn = sqlite3.connect(target)
    try:
        snapshot = conn.execute(
            "SELECT config_snapshot_json FROM dedup_run"
        ).fetchone()[0]
    finally:
        conn.close()
    # The packaged settings, recorded whole and in their packaged order.
    assert snapshot == json.dumps(dedup_parameters(load_defaults()["parameters"]))


def test_explicit_target_puts_the_reports_in_its_folder(tmp_path: Path) -> None:
    source = tmp_path / "main.db"
    target = tmp_path / "elsewhere" / "result.db"
    target.parent.mkdir()
    write_source_db(source)

    result = CliRunner().invoke(app, ["--source", str(source), "--target", str(target)])

    assert result.exit_code == 0, result.output
    assert {path.name for path in target.parent.iterdir()} == {"result.db", *_REPORTS}
    assert {path.name for path in tmp_path.iterdir()} == {"main.db", "elsewhere"}


def test_existing_target_exits_with_code_1_and_the_message(tmp_path: Path) -> None:
    source = tmp_path / "main.db"
    target = tmp_path / "main_deduped.db"
    write_source_db(source)
    target.write_bytes(b"already here")

    result = CliRunner().invoke(app, ["--source", str(source)])

    assert result.exit_code == 1
    assert result.stderr == (
        f"Target {target} already exists; refusing to overwrite. Delete it and rerun.\n"
    )
    assert result.stdout == ""
    assert target.read_bytes() == b"already here"


def test_skip_options_reach_the_function(tmp_path: Path) -> None:
    source = tmp_path / "main.db"
    write_source_db(source)

    skipped_both = CliRunner().invoke(
        app,
        ["--source", str(source), "--skip-cpt", "--skip-spt", "--skip-quality-filter"],
    )
    assert skipped_both.exit_code == 0, skipped_both.output
    assert skipped_both.stdout.splitlines()[1:3] == [
        "Skipping CPT per CLI flag.",
        "Skipping BH per CLI flag.",
    ]

    (tmp_path / "main_deduped.db").unlink()
    no_filter = CliRunner().invoke(
        app, ["--source", str(source), "--skip-spt", "--skip-quality-filter"]
    )
    assert no_filter.exit_code == 0, no_filter.output
    assert "Quality filter: discard" not in no_filter.stdout
    assert "Skipping BH per CLI flag." in no_filter.stdout
    assert "[CPT] Pass 1: hash ..." in no_filter.stdout


def test_source_is_required(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 2
    assert "--source" in result.output
