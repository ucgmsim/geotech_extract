import subprocess
from pathlib import Path

import pytest

from geotech_extract.dedup.run import code_version


def test_code_version_is_the_checkout_commit() -> None:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    if head.returncode != 0:
        pytest.skip("not a git checkout")
    assert code_version() == head.stdout.strip()
