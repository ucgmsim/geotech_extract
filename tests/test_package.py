import os
import subprocess
import sys
from pathlib import Path

import geotech_extract

IMPORT_EVERY_MODULE = """
import importlib
import pkgutil

import geotech_extract

for module in pkgutil.walk_packages(geotech_extract.__path__, "geotech_extract."):
    importlib.import_module(module.name)
"""


def test_version_is_a_non_empty_string() -> None:
    assert isinstance(geotech_extract.__version__, str)
    assert geotech_extract.__version__


def test_importing_the_package_needs_no_settings_and_writes_nothing(
    tmp_path: Path,
) -> None:
    """No module reads a setting, a path or a workspace when it is imported."""
    done = subprocess.run(
        [sys.executable, "-c", IMPORT_EVERY_MODULE],
        cwd=tmp_path,
        env={"PATH": os.environ.get("PATH", "")},
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert list(tmp_path.iterdir()) == []
