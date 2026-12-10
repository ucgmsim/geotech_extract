"""The database side reads what the stages wrote without loading the stages."""

import ast
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geotech_extract

PACKAGE = Path(geotech_extract.__file__).parent
STAGES = ("cpt", "velocity", "dilatometer", "borehole")

# What the database side may import of a stage, and why. Each is a light
# module that both sides share: the format of a borehole result and the rule
# that reconciles its blow counts, the words of a finding, and the choice of
# a record's values among its findings, which curation makes as the CPT stage
# does. A new import of a stage from the database side fails this test.
#
# The last entry is not of the database side: parameters, the module of the
# settings, which both sides load. It checks the combinations of column names
# with the CPT stage's own rule (cpt.names.lexicon), so that the settings and
# the stage cannot disagree about which two names are one name. cpt.names is
# light: it imports the standard library and cells.
ALLOWED = {
    "geotech_extract.db.assemble": {"geotech_extract.borehole.results"},
    "geotech_extract.db.boreholes": {
        "geotech_extract.borehole.counts",
        "geotech_extract.borehole.results",
    },
    "geotech_extract.db.findings": {
        "geotech_extract.borehole.results",
        "geotech_extract.cpt.supplemental_labels",
    },
    "geotech_extract.db.shape": {"geotech_extract.cpt.supplemental_labels"},
    "geotech_extract.curate.picture": {
        "geotech_extract.cpt.supplemental",
        "geotech_extract.cpt.supplemental_choice",
    },
    "geotech_extract.curate.predrill": {"geotech_extract.cpt.supplemental"},
    "geotech_extract.curate.values": {
        "geotech_extract.cpt.supplemental",
        "geotech_extract.cpt.supplemental_choice",
        "geotech_extract.cpt.supplemental_labels",
    },
    "geotech_extract.parameters": {"geotech_extract.cpt.names"},
}


def _stage_imports(path: Path) -> set[str]:
    """Name every module of a stage that a module imports, wherever it does."""
    imported: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            package = node.module.removeprefix("geotech_extract.")
            if package in STAGES:
                imported |= {f"{node.module}.{alias.name}" for alias in node.names}
            else:
                imported.add(node.module)
    return {
        name
        for name in imported
        if name.removeprefix("geotech_extract.").split(".")[0] in STAGES
        and name.startswith("geotech_extract.")
    }


def _modules_of_the_database_side() -> dict[str, Path]:
    paths = [
        *sorted((PACKAGE / "db").glob("*.py")),
        *sorted((PACKAGE / "curate").glob("*.py")),
        PACKAGE / "read.py",
        PACKAGE / "summary.py",
    ]
    return {
        ".".join(
            ("geotech_extract", *path.relative_to(PACKAGE).with_suffix("").parts)
        ).removesuffix(".__init__"): path
        for path in paths
    }


def _is_of_a_stage(module: str) -> bool:
    parts = module.split(".")
    return len(parts) > 1 and parts[0] == "geotech_extract" and parts[1] in STAGES


def _loaded(module: str) -> set[str]:
    """Name every module that importing one loads, in an interpreter of its own."""
    program = (
        "import importlib, json, sys; "
        f"importlib.import_module({module!r}); "
        "print(json.dumps(sorted(sys.modules)))"
    )
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=True
    )
    return set(json.loads(done.stdout))


def test_the_database_side_imports_no_stage_but_what_it_shares() -> None:
    found = {
        module: imports
        for module, path in _modules_of_the_database_side().items()
        if (imports := _stage_imports(path))
    }

    assert {module: found[module] - ALLOWED.get(module, set()) for module in found} == {
        module: set() for module in found
    }


def test_the_guard_sees_an_import_of_a_stage(tmp_path: Path) -> None:
    path = tmp_path / "module.py"
    path.write_text(
        "import geotech_extract.velocity.run\n"
        "from geotech_extract.cpt import record\n"
        "from geotech_extract.dilatometer.run import FINDINGS_COLUMNS\n"
        "from geotech_extract.db import shape\n"
        "def later():\n"
        "    from geotech_extract.borehole import results\n"
    )

    assert _stage_imports(path) == {
        "geotech_extract.velocity.run",
        "geotech_extract.cpt.record",
        "geotech_extract.dilatometer.run",
        "geotech_extract.borehole.results",
    }


def test_the_database_side_loads_no_stage_but_what_it_shares() -> None:
    """The same rule at run time: what the guard above cannot see is loaded too.

    A relative import, ``from geotech_extract import <stage>``, or an import
    of a module that itself imports a stage, loads modules that the reading
    of the imports above does not name. Each module of the database side is
    imported alone; the modules of a stage it loads must be those that the
    modules it loads may import (``ALLOWED``: modules of the database side,
    and the module of the settings), and what importing those loads.
    """
    watched = sorted(_modules_of_the_database_side())
    shared = sorted(set().union(*ALLOWED.values()))
    with ThreadPoolExecutor(max_workers=8) as pool:
        loaded = dict(zip(watched + shared, pool.map(_loaded, watched + shared)))

    found = {}
    for module in watched:
        allowed = set().union(
            *(ALLOWED[other] for other in ALLOWED if other in loaded[module])
        )
        brought = set().union(*(loaded[other] for other in allowed))
        stages = {name for name in loaded[module] if _is_of_a_stage(name)}
        found[module] = stages - brought
    assert found == {module: set() for module in watched}
