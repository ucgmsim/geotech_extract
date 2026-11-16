import gzip
import sqlite3
from pathlib import Path

import pytest

from tools.reference.compare import compare_outputs
from tools.reference.rules import MINIMUM_MERGES, RULES, rules_for

# Where each output of an old run is in a run of the new code.
OLD_TO_NEW = {
    "index.csv.gz": "results/record_index.csv.gz",
    "location_sidecar.csv.gz": "location_assignments.csv.gz",
    "cpt_trace/1.txt": "results/cpt_trace/1.txt",
    "failed_cpt_trace/2.txt": "results/failed_cpt_trace/2.txt",
    "supplemental_values/cpt_supplemental_values.csv": (
        "results/supplemental_values/cpt_supplemental_values.csv"
    ),
    "temp_spt_ags.db": "results/spt/ags.db",
    "temp_spt_pdf.db": "results/spt/pdf.db",
    "spt_ags_log.csv": "results/spt/ags_log.csv",
    "spt_ags_warnings/all.csv": "results/spt/ags_warnings/all.csv",
    "main.db": "databases/main.db",
    "main_deduped.db": "databases/main_deduped.db",
    "dedup_report.csv": "reports/dedup/dedup_report.csv",
    "cpt_calibration_report.csv": "reports/dedup/cpt_calibration_report.csv",
    "uc_nzgd_metadata_summary_main_deduped.csv": "reports/metadata_summary.csv",
}


def write_output(path: Path, text: str = "a,b\n1,2\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".db":
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE t (a TEXT)")
            connection.execute("INSERT INTO t VALUES (?)", (text,))
        connection.close()
    elif path.suffix == ".gz":
        path.write_bytes(gzip.compress(text.encode()))
    else:
        path.write_text(text)


def test_a_workspace_run_pairs_with_every_output_of_an_old_run(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for old_name, new_name in OLD_TO_NEW.items():
        write_output(old / old_name)
        write_output(new / new_name)
    write_output(new / "config.toml", "[source]")
    write_output(new / ".lock", "")
    (new / "files").mkdir()
    (new / "logs").mkdir()

    rules = rules_for("full", renamed=True)
    assert compare_outputs(old, new, rules) == []

    write_output(new / "reports" / "metadata_summary.csv", "a,b\n1,3\n")
    assert [difference.item for difference in compare_outputs(old, new, rules)] == [
        "uc_nzgd_metadata_summary_main_deduped.csv"
    ]


def test_two_runs_of_the_old_code_use_no_path_mapping() -> None:
    assert rules_for("sample").renamed_paths == {}
    assert "config.toml" not in rules_for("sample").ignored_paths


def test_every_mode_requires_its_main_outputs() -> None:
    assert rules_for("index").require_non_empty == (
        "index.csv.gz",
        "location_sidecar.csv.gz",
    )
    assert rules_for("full").require_non_empty == ("cpt_trace", "failed_cpt_trace")
    sample = rules_for("sample").require_non_empty
    assert "main.db:cptmeasurements" in sample
    assert "main_deduped.db:dedup_audit" in sample
    assert "temp_spt_pdf.db:sptreport" in sample


def test_the_ignore_rules_are_the_same_in_every_mode() -> None:
    for mode in ("index", "sample", "full"):
        rules = rules_for(mode)
        assert rules.ignored_columns == RULES.ignored_columns
        assert rules.ignored_tables == RULES.ignored_tables
        assert rules.ignored_paths == RULES.ignored_paths
        renamed = rules_for(mode, renamed=True)
        assert renamed.ignored_columns == RULES.ignored_columns
        assert renamed.ignored_tables == RULES.ignored_tables
        assert renamed.ignored_csv_columns == RULES.ignored_csv_columns
        assert set(renamed.ignored_paths) == {
            *RULES.ignored_paths,
            "config.toml",
            ".lock",
        }
    assert "logs/*" in RULES.ignored_paths
    assert "merged_at" in RULES.ignored_columns["dedup_audit"]


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(KeyError):
        rules_for("everything")


def test_the_package_rename_is_declared_only_for_old_against_new() -> None:
    assert rules_for("sample").declared_replacements == {}
    assert rules_for("sample", renamed=True).declared_replacements == {
        "dedup_run.config_snapshot_json": (("nzgd.dedup.", "geotech_extract.dedup."),)
    }


def test_the_recorded_code_version_is_compared() -> None:
    assert "script_version" not in RULES.ignored_columns["dedup_run"]


def test_every_cross_record_dedup_pass_must_be_exercised() -> None:
    assert set(MINIMUM_MERGES) == {
        ("CPT", "hash"),
        ("CPT", "fuzzy"),
        ("BH", "hash"),
        ("BH", "fuzzy"),
    }
    assert all(count >= 5 for count in MINIMUM_MERGES.values())
