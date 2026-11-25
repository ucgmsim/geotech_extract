"""Tests for the deduplication entry function and its explicit settings."""

import copy
import csv
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.dedup import run
from geotech_extract.dedup.run import DedupError, code_version, deduplicate
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import write_source_db

_SETTINGS = dedup_parameters(load_defaults()["parameters"])

_ALWAYS_WRITTEN = {
    "dedup_report.csv",
    "supplemental_consolidation_report.csv",
    "quality_filter_report.csv",
    "quality_reject_record_report.csv",
    "identical_boreholes_not_merged.csv",
}


def _changed(*keys: str, value: object) -> dict:
    """Return the default settings with one nested value replaced."""
    settings = copy.deepcopy(dict(_SETTINGS))
    table = settings
    for key in keys[:-1]:
        table = table[key]
    table[keys[-1]] = value
    return settings


def _names(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def _query(db_path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_reports_go_to_the_report_directory_not_beside_the_target(
    tmp_path: Path,
) -> None:
    source = tmp_path / "in" / "source.db"
    target = tmp_path / "out" / "deduped.db"
    report_dir = tmp_path / "reports"
    for directory in (source.parent, target.parent, report_dir):
        directory.mkdir()
    write_source_db(source)

    deduplicate(source, target, report_dir, _SETTINGS)

    assert _names(report_dir) == _ALWAYS_WRITTEN | {"cpt_calibration_report.csv"}
    assert _names(target.parent) == {"deduped.db"}
    assert _names(source.parent) == {"source.db"}
    # Every pass ran: the report lists the two hash merges and the fuzzy merge.
    with (report_dir / "dedup_report.csv").open(newline="") as handle:
        merges = [
            (row["record_type"], row["match_pass"], row["merged_nzgd_id"])
            for row in csv.DictReader(handle)
        ]
    assert sorted(merges) == [
        ("BH", "hash", "5"),
        ("CPT", "fuzzy", "7"),
        ("CPT", "hash", "2"),
    ]
    assert _query(target, "SELECT cpt_id FROM cptreport ORDER BY cpt_id") == [
        (10,),
        (60,),
    ]
    assert _query(target, "SELECT report_id FROM quality_reject") == [(30,)]
    # The source is only ever read.
    assert _query(source, "SELECT COUNT(*) FROM cptreport") == [(5,)]


def test_the_settings_are_recorded_as_given(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    write_source_db(source)

    deduplicate(source, target, tmp_path, _SETTINGS)

    recorded = _query(
        target,
        "SELECT source_db_path, script_version, config_snapshot_json, "
        "n_clusters_merged, n_records_merged FROM dedup_run",
    )
    assert recorded == [(str(source), code_version(), json.dumps(_SETTINGS), 3, 3)]


def test_a_changed_report_name_is_honoured(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    write_source_db(source)
    settings = _changed("output", "report_filename", value="merges.csv")

    deduplicate(source, target, report_dir, settings)

    assert _names(report_dir) == (_ALWAYS_WRITTEN - {"dedup_report.csv"}) | {
        "merges.csv",
        "cpt_calibration_report.csv",
    }
    assert _query(target, "SELECT config_snapshot_json FROM dedup_run") == [
        (json.dumps(settings),)
    ]
    assert json.dumps(settings) != json.dumps(_SETTINGS)


def test_a_changed_calibration_report_name_is_honoured(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    write_source_db(source)
    settings = _changed("output", "calibration_report_filename", value="pairs.csv")

    deduplicate(source, tmp_path / "deduped.db", tmp_path, settings)

    assert (tmp_path / "cpt_pairs.csv").exists()
    assert not (tmp_path / "cpt_calibration_report.csv").exists()


def test_a_quality_filter_switched_off_in_the_settings_stays_off(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    write_source_db(source)
    settings = _changed("quality_filter", "enabled_record_types", value=[])

    deduplicate(source, target, tmp_path, settings)

    assert _query(target, "SELECT COUNT(*) FROM quality_reject") == [(0,)]
    assert (30,) in _query(target, "SELECT cpt_id FROM cptreport")


def test_a_stricter_fuzzy_threshold_in_the_settings_is_used(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    write_source_db(source)
    # With no tolerance for trace differences the near-duplicate pair is kept.
    settings = _changed("fuzzy_pass", "trace_score_max", value=0.0)

    deduplicate(source, target, tmp_path, settings)

    assert _query(
        target, "SELECT COUNT(*) FROM dedup_audit WHERE match_pass = 'fuzzy'"
    ) == [(0,)]
    assert _query(target, "SELECT cpt_id FROM cptreport ORDER BY cpt_id") == [
        (10,),
        (60,),
        (70,),
    ]


def test_skip_flags_leave_a_record_type_alone(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    write_source_db(source)

    deduplicate(
        source, target, tmp_path, _SETTINGS, skip_spt=True, skip_quality_filter=True
    )

    assert _query(target, "SELECT spt_id FROM sptreport ORDER BY spt_id") == [
        (100,),
        (200,),
    ]
    assert _query(target, "SELECT COUNT(*) FROM quality_reject") == [(0,)]
    assert (30,) in _query(target, "SELECT cpt_id FROM cptreport")


def test_an_existing_target_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    write_source_db(source)
    target.write_bytes(b"already here")

    with pytest.raises(DedupError) as error:
        deduplicate(source, target, report_dir, _SETTINGS)

    assert str(error.value) == (
        f"Target {target} already exists; refusing to overwrite. Delete it and rerun."
    )
    assert target.read_bytes() == b"already here"
    assert _names(report_dir) == set()


def test_a_lost_borehole_format_is_reported_in_the_report_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    # The two boreholes hold the same trace, one from an AGS file and one from
    # a PDF, so merging them leaves only one of the two formats.
    write_source_db(source, second_spt_file="synthetic.pdf")

    deduplicate(source, target, report_dir, _SETTINGS, skip_cpt=True)

    orphans_path = report_dir / "dedup_spt_format_orphans.csv"
    with orphans_path.open(newline="") as handle:
        orphans = list(csv.DictReader(handle))
    assert len(orphans) == 1
    assert {orphans[0]["canonical_nzgd_id"], orphans[0]["merged_nzgd_id"]} == {"4", "5"}
    captured = capsys.readouterr()
    assert (
        "VERIFY FAIL: 1 cross-record SPT merge(s) dropped the only copy of an "
        f"AGS/PDF format; see {orphans_path}.\n"
    ) in captured.err
    assert "VERIFY" not in captured.out
    assert captured.out.endswith(
        f"Done. Deduped DB at {target}. Report at {report_dir / 'dedup_report.csv'}.\n"
    )


def test_the_printed_lines_of_a_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    write_source_db(source)

    deduplicate(source, target, report_dir, _SETTINGS)

    supplemental = report_dir / "supplemental_consolidation_report.csv"
    rejected_records = report_dir / "quality_reject_record_report.csv"
    assert capsys.readouterr().out.splitlines() == [
        f"Copying {source} → {target} ...",
        "[CPT] Quality filter: discarding constant-column reports ...",
        "[CPT] Quality filter: discarded 1 reports.",
        "[CPT] Quality filter: deleted 1 emptied records.",
        "[CPT] Quality filter: emptied a constant column of 0 reports.",
        "[CPT] Pass 0: within-record consolidation ...",
        "[CPT] Pass 0: absorbed 0 rows across 0 clusters.",
        "[CPT] Pass 1: hash ...",
        "[CPT] Pass 1: merged 1 records across 1 clusters.",
        "[CPT] Pass 2: fuzzy ...",
        "[CPT] Pass 2: merged 1 records across 1 clusters.",
        "[CPT] Supplemental consolidation ...",
        "[CPT] Supplemental consolidation: filled 0 cells across 0 records.",
        "[BH] Pass 0: skipped (not in within_record.enabled_record_types).",
        "[BH] Pass 1: hash ...",
        "[BH] Pass 1: merged 1 records across 1 clusters.",
        "[BH] Pass 2: fuzzy ...",
        "[BH] Pass 2: merged 0 records across 0 clusters.",
        f"Supplemental consolidation report at {supplemental}.",
        f"Quality filter report at {report_dir / 'quality_filter_report.csv'}.",
        f"Quality reject record report at {rejected_records}.",
        (
            "0 pair(s) of boreholes with the same readings not merged; "
            f"see {report_dir / 'identical_boreholes_not_merged.csv'}."
        ),
        "VERIFY OK: 1 cross-record SPT merges checked; no orphaned AGS/PDF formats.",
        f"Done. Deduped DB at {target}. Report at {report_dir / 'dedup_report.csv'}.",
    ]


def test_a_run_with_boreholes_in_the_within_record_pass_finishes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "deduped.db"
    write_source_db(source)
    settings = _changed("within_record", "enabled_record_types", value=["CPT", "BH"])

    deduplicate(source, target, tmp_path, settings)

    printed = capsys.readouterr().out
    assert "[BH] Pass 0: absorbed 0 rows across 0 clusters.\n" in printed
    # The values beside a trace are those of CPT reports: a borehole has none.
    assert "[CPT] Supplemental consolidation ...\n" in printed
    assert "[BH] Supplemental consolidation" not in printed
    assert _query(target, "SELECT spt_id FROM sptreport") == [(100,)]


def test_code_version_asks_git_in_the_repository_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict = {}

    def fake_run(command: list[str], **options: object) -> subprocess.CompletedProcess:
        seen["command"] = command
        seen["cwd"] = options["cwd"]
        return subprocess.CompletedProcess(command, 0, stdout="abc123\n", stderr="")

    monkeypatch.setattr(run.subprocess, "run", fake_run)

    assert code_version() == "abc123"
    assert seen["command"] == ["git", "rev-parse", "HEAD"]
    # The folder that holds the package: two levels above this module's folder.
    assert seen["cwd"] == Path(run.__file__).resolve().parents[2]
    assert (seen["cwd"] / "geotech_extract" / "dedup" / "run.py").is_file()


@pytest.mark.parametrize("failure", ["exit", "missing"])
def test_code_version_is_unknown_without_git(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    def fake_run(command: list[str], **options: object) -> subprocess.CompletedProcess:
        if failure == "missing":
            raise FileNotFoundError("git")
        return subprocess.CompletedProcess(command, 128, stdout="", stderr="fatal")

    monkeypatch.setattr(run.subprocess, "run", fake_run)

    assert code_version() == "unknown"
