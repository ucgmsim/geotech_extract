"""The practice workspace, which a newcomer makes with one command, and ``python -m``.

``python -m tests.synthetic_workspace <folder>`` makes the practice
workspace: made-up records with files of every kind that the package
extracts, and a record whose sheet gives no trace until a combination of
column names is added. ``docs/getting-started.md`` shows how to build it.
``python -m geotech_extract`` runs ``gex`` where the command ``gex`` is not
found.
"""

import subprocess
import sys

import pytest

import geotech_extract

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)


@pytest.mark.parametrize("module", ["geotech_extract", "geotech_extract.cli"])
def test_python_m_geotech_extract_is_gex(module: str) -> None:
    finished = subprocess.run(
        [sys.executable, "-m", module, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == geotech_extract.__version__
