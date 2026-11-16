import pytest

from tools.reference.rules import MINIMUM_MERGES, RULES, rules_for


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
