import subprocess
from pathlib import Path

import pytest

from geotech_extract.legacy_scripts.deduplicate import _script_version


def test_script_version_is_the_checkout_commit() -> None:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    if head.returncode != 0:
        pytest.skip("not a git checkout")
    assert _script_version() == head.stdout.strip()
