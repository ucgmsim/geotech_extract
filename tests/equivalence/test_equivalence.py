"""Compare the reference runs of the old code and of the ported code.

Skipped unless GEX_REFERENCE_DIR names a reference workspace that holds the
finished runs. See tools/reference/README.md.
"""

import csv
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from tools.reference.compare import compare_outputs
from tools.reference.rules import MINIMUM_MERGES, rules_for
from tools.reference.run_pipeline import steps_for

REPOSITORY = Path(__file__).resolve().parents[2]
# The run of the ported code to compare; `new` unless another is named.
NEW_LABEL = os.environ.get("GEX_NEW_LABEL", "new")


def finished_run(label: str, mode: str) -> Path:
    reference = os.environ.get("GEX_REFERENCE_DIR")
    if not reference:
        pytest.skip("GEX_REFERENCE_DIR is not set")
    root = Path(reference) / "runs" / label / mode
    timings = root / "logs" / "timings.csv"
    if not timings.is_file() or not (root / "logs" / "provenance.json").is_file():
        pytest.skip(f"no {label} {mode} run with a provenance record")
    with timings.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    finished = [row["step"] for row in rows if row["exit_code"] == "0"]
    if finished != [step.name for step in steps_for(mode, label)]:
        pytest.skip(f"the {label} {mode} run has not finished every step")
    return root


def provenance(root: Path) -> dict[str, object]:
    return json.loads((root / "logs" / "provenance.json").read_text())


def assert_same_environment(old: Path, new: Path) -> None:
    """Both runs used the same interpreter and the same library versions."""
    assert provenance(old)["python"] == provenance(new)["python"]
    assert provenance(old)["packages"] == provenance(new)["packages"]


def assert_package_unchanged_since(new: Path) -> None:
    """The ported code has not changed since the run that is being compared."""
    commit = str(provenance(new)["code_commit"])
    changed = subprocess.run(
        ["git", "diff", "--quiet", commit, "HEAD", "--"]
        + ["geotech_extract", "pyproject.toml", "uv.lock"],
        cwd=REPOSITORY,
        check=False,
    )
    assert changed.returncode == 0, (
        "the package changed after the new run; run it again"
    )


def cross_record_merges(database: Path) -> dict[tuple[str, str], int]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT record_type, match_pass, COUNT(*) FROM dedup_audit "
            "WHERE canonical_nzgd_id != merged_nzgd_id GROUP BY 1, 2"
        ).fetchall()
    finally:
        connection.close()
    return {(record_type, match_pass): count for record_type, match_pass, count in rows}


@pytest.mark.parametrize("mode", ["index", "sample"])
def test_old_a_against_old_b(mode: str) -> None:
    old_a, old_b = finished_run("old-a", mode), finished_run("old-b", mode)
    assert_same_environment(old_a, old_b)
    assert compare_outputs(old_a, old_b, rules_for(mode)) == []


@pytest.mark.parametrize("mode", ["index", "sample", "full"])
def test_old_a_against_new(mode: str) -> None:
    old, new = finished_run("old-a", mode), finished_run(NEW_LABEL, mode)
    assert_same_environment(old, new)
    assert_package_unchanged_since(new)
    assert compare_outputs(old, new, rules_for(mode, renamed=True)) == []


def test_the_sample_exercises_every_cross_record_dedup_pass() -> None:
    merges = cross_record_merges(finished_run("old-a", "sample") / "main_deduped.db")
    for kind, minimum in MINIMUM_MERGES.items():
        assert merges.get(kind, 0) >= minimum, (kind, merges)
