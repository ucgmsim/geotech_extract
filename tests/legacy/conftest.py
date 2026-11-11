"""Give the lifted code's transitional settings loader a settings file.

`geotech_extract.constants` reads the file named by GEX_LEGACY_SETTINGS when
it is first imported, so the variable is set here, before any lifted test
module is collected. Every path points into a temporary folder.
"""

import os
import tempfile
from pathlib import Path

import yaml

from tools.reference.workspace import EXTERNAL_DATA_KEYS, new_settings, run_paths

_ROOT = Path(tempfile.mkdtemp(prefix="gex-legacy-tests-"))
_SETTINGS = new_settings(
    {key: str(_ROOT / "external" / key) for key in EXTERNAL_DATA_KEYS},
    run_paths(_ROOT, "new", "sample"),
    _ROOT / "mirror",
    _ROOT / "investigation_catalog.csv.gz",
)
(_ROOT / "settings.yaml").write_text(yaml.safe_dump(_SETTINGS))
os.environ["GEX_LEGACY_SETTINGS"] = str(_ROOT / "settings.yaml")
