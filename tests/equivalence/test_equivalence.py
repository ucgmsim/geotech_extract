"""Compare the reference runs of the old code and of the ported code.

Skipped unless GEX_REFERENCE_DIR names a reference workspace that holds the
finished runs. See tools/reference/README.md.
"""

import csv
import os
from pathlib import Path

import pytest

from tools.reference.compare import compare_outputs
from tools.reference.rules import rules_for
from tools.reference.run_pipeline import steps_for


def finished_run(label: str, mode: str) -> Path:
    reference = os.environ.get("GEX_REFERENCE_DIR")
    if not reference:
        pytest.skip("GEX_REFERENCE_DIR is not set")
    root = Path(reference) / "runs" / label / mode
    timings = root / "logs" / "timings.csv"
    if not timings.is_file():
        pytest.skip(f"no {label} {mode} run")
    with timings.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    finished = [row["step"] for row in rows if row["exit_code"] == "0"]
    if finished != [step.name for step in steps_for(mode)]:
        pytest.skip(f"the {label} {mode} run has not finished every step")
    return root


@pytest.mark.parametrize("mode", ["index", "sample"])
def test_old_a_against_old_b(mode: str) -> None:
    differences = compare_outputs(
        finished_run("old-a", mode), finished_run("old-b", mode), rules_for(mode)
    )
    assert differences == []


@pytest.mark.parametrize("mode", ["index", "sample", "full"])
def test_old_a_against_new(mode: str) -> None:
    differences = compare_outputs(
        finished_run("old-a", mode),
        finished_run("new", mode),
        rules_for(mode, renamed=True),
    )
    assert differences == []
