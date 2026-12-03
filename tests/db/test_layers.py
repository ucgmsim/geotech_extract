"""The database side reads what the stages wrote without loading the stages."""

import ast
from pathlib import Path

import geotech_extract

PACKAGE = Path(geotech_extract.__file__).parent
STAGES = ("cpt", "velocity", "dilatometer", "borehole")

# What the database side may import of a stage, and why. Each is a light
# module that both sides share: the format of a borehole result and the rule
# that reconciles its blow counts, the words of a finding, and the choice of
# a record's values among its findings, which curation makes as the CPT stage
# does. A new import of a stage from the database side fails this test.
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
    "geotech_extract.curate.values": {
        "geotech_extract.cpt.supplemental",
        "geotech_extract.cpt.supplemental_choice",
        "geotech_extract.cpt.supplemental_labels",
    },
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
        ): path
        for path in paths
    }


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
