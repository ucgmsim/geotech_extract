"""Importing the database modules reads no settings and touches no data path."""

import os
import subprocess
import sys
from pathlib import Path

# Run in a fresh interpreter. It records every file opened, every folder
# listed and every database connected to while the two modules are imported,
# and fails on any of them outside the interpreter, the installed libraries
# and the package's own code.
_SCRIPT = """
import os
import sys
from pathlib import Path

WATCHED = {"open", "os.listdir", "os.scandir", "glob.glob", "sqlite3.connect"}
events = []


def record(event, args):
    if event in WATCHED:
        events.append((event, args[0] if args else None))


sys.addaudithook(record)
import geotech_extract
from geotech_extract.db import cpt_ids, orm

seen = list(events)
package = Path(geotech_extract.__file__).resolve().parent
allowed = [package, Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()]
allowed += [Path(entry).resolve() for entry in sys.path if entry]
outside = []
for event, target in seen:
    if event == "sqlite3.connect":
        outside.append((event, target))
    elif isinstance(target, (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(target)).resolve()
        if not any(path == root or root in path.parents for root in allowed):
            outside.append((event, str(path)))

assert not outside, outside
assert "geotech_extract.constants" not in sys.modules
assert orm.db.database is None, orm.db.database
assert orm.db.deferred
assert not hasattr(cpt_ids, "extracted_files")
"""


def test_importing_the_database_modules_touches_no_path(tmp_path: Path) -> None:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "GEX_LEGACY_SETTINGS"
    }

    # -P keeps the working folder off the module search path, so the import
    # system itself does not list it; -B writes no bytecode files.
    done = subprocess.run(
        [sys.executable, "-P", "-B", "-c", _SCRIPT],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert list(tmp_path.iterdir()) == []
