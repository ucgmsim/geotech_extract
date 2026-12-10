"""The recipe docs/tasks/add-an-ags-heading-or-a-pdf-form.md, on copies of the practice workspace.

Each part of the page is done here as the page tells a reader to do it, on
the made-up records of the practice workspace: record 3, a borehole with an
AGS file, and record 4, a borehole with a PDF log. What the page shows
after a script or a command is what it printed (see ``_not_printed`` and
``_printed_together`` of ``tests/test_docs.py``). The lines that the page
adds to the code are put in place for the test with ``monkeypatch``: the
workers of the stage are made by fork, so they read the code as the test
left it.
"""

import contextlib
import re
import shutil
import sqlite3
import textwrap
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract.borehole import ags_miner, pdf_log
from geotech_extract.cli import app
from geotech_extract.config import load_defaults
from geotech_extract.parameters import BoreholeParameters, borehole_parameters
from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tests.borehole import synthetic
from tests.synthetic_workspace import AGS_BOREHOLE, PDF_BOREHOLE
from tests.test_docs import (
    ROOT,
    Block,
    _fenced_blocks,
    _not_printed,
    _printed_together,
    _prose,
)
from tests.test_practice_workspace import _heading_above

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

RECIPE = ROOT / "docs" / "tasks" / "add-an-ags-heading-or-a-pdf-form.md"
INVESTIGATION = "Site A [BH01]"
"""The investigation name of record 3, which names its hole."""
OTHER_HEADINGS = {'"ISPT_NVAL"': '"ISPT_N"', '"ISPT_MAIN"': '"ISPT_BLOWS"'}
"""The two headings that the page makes unknown, and their other names."""


def _copy(practice_built: SimpleNamespace, folder: Path) -> Workspace:
    """Copy the practice workspace, built, as the page's ``my-workspace``."""
    workspace = Workspace(folder)
    shutil.copytree(practice_built.workspace.root, workspace.root)
    return workspace


def _gex(*words: str) -> str:
    """Run one ``gex`` command that succeeds, and give what it printed."""
    result = CliRunner().invoke(app, list(words))
    assert result.exit_code == 0, result.output
    return result.output


def _compare(before: Workspace, after: Workspace) -> str:
    """Run ``gex compare``, which finds a difference, and give what it printed."""
    result = CliRunner().invoke(app, ["compare", str(before.root), str(after.root)])
    assert result.exit_code == 1, result.output
    return result.output


def _block(heading: str, language: str, holding: str = "") -> Block:
    """Give the one block of a language under a heading that holds some text."""
    (block,) = [
        block
        for block in _fenced_blocks(RECIPE)
        if block.language == language
        and _heading_above(block) == heading
        and holding in block.text
    ]
    return block


def _shown_after(script: Block) -> Block:
    """Give the ``text`` block that follows a script, which shows what it prints."""
    blocks = _fenced_blocks(RECIPE)
    after = blocks[blocks.index(script) + 1 :]
    return next(block for block in after if block.language == "text")


def _run(
    script: Block,
    workspace: Workspace,
    capsys: pytest.CaptureFixture[str],
    nzgd_id: int | None = None,
) -> str:
    """Run a script of the page on a workspace, and give what it printed.

    ``my-workspace`` in it is the workspace; ``nzgd_id`` is put in place of
    the id of the record that the script names.
    """
    text = script.text.replace("my-workspace", str(workspace.root))
    if nzgd_id is not None:
        text = re.sub(
            r"^NZGD_ID = \d+", f"NZGD_ID = {nzgd_id}", text, flags=re.MULTILINE
        )
    capsys.readouterr()
    exec(compile(text, str(RECIPE), "exec"), {})  # noqa: S102
    return capsys.readouterr().out


def _first_script() -> Block:
    return next(block for block in _fenced_blocks(RECIPE) if block.language == "python")


def _shown(shown: Block, printed: str, workspace: Workspace | None = None) -> None:
    """Assert that the lines of a shown block are lines of what was printed, together."""
    text = shown.text
    if workspace is not None:
        text = text.replace("my-workspace", str(workspace.root))
    assert _printed_together(text, printed), (
        f"{RECIPE.name}, line {shown.line}: printed was\n{printed}"
    )


def _edit(path: Path, replacements: dict[str, str]) -> None:
    text = path.read_bytes().decode("ascii")
    for old, new in replacements.items():
        assert old in text, old
        text = text.replace(old, new)
    path.write_bytes(text.encode("ascii"))


def _n_values(workspace: Workspace) -> list[int | None]:
    """Give the N values of the tests of record 3 in ``as_extracted.db``, in order."""
    database = Layout(workspace).as_extracted_db
    with contextlib.closing(
        sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    ) as con:
        rows = con.execute(
            "SELECT t.n_value FROM spt_test AS t JOIN borehole AS b USING (borehole_id)"
            " JOIN record AS r USING (record_id)"
            " WHERE r.source_record_id = ? AND b.source_file_kind = 'AGS'"
            " ORDER BY t.test_number",
            (str(AGS_BOREHOLE),),
        ).fetchall()
    return [n_value for (n_value,) in rows]


def _parameters() -> BoreholeParameters:
    return borehole_parameters(load_defaults()["parameters"])


def _test_of_the_page() -> Callable[..., object]:
    """Give the test that step 3 of the AGS part adds, defined from its block."""
    block = _block(
        "3. Write the test first, then teach the heading", "python", "def test_"
    )
    names: dict[str, object] = {
        "Path": Path,
        "BoreholeParameters": BoreholeParameters,
        "ags_miner": ags_miner,
        "synthetic": synthetic,
    }
    exec(compile(block.text, str(RECIPE), "exec"), names)  # noqa: S102
    test = names["test_the_counts_under_other_headings_are_read"]
    assert callable(test)
    return test


def test_a_heading_of_the_page_is_not_read_then_taught_as_the_page_shows(
    practice_built: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The AGS part: two headings renamed, nothing said, then taught.

    Step 1: the stage says nothing, the tests are kept without a count, and
    the two scripts print what the page shows. Step 3: the page's test
    fails, and passes with the page's lines. Step 4: ``gex compare`` prints
    what the page shows, and the N values are in the database.
    """
    workspace = _copy(practice_built, tmp_path / "my-workspace")
    ags_file = workspace.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    heading_line = ags_file.read_bytes().decode("ascii").split("\r\n")[1]
    assert all(old in heading_line for old in OTHER_HEADINGS), "the second line"
    _edit(ags_file, OTHER_HEADINGS)

    printed = _gex("extract", str(workspace.root), "--only", "spt")
    assert "ISPT_N" not in printed
    _gex("build-db", str(workspace.root))
    _gex("curate", str(workspace.root))

    heading = "1. See which heading was not read"
    printed = _run(_first_script(), workspace, capsys)
    assert "   extracted_spt_measurements: 1" in printed.splitlines()
    _shown(_block(heading, "text", "AGS result:"), printed)
    assert _n_values(workspace) == [None, None]
    headings = _block(heading, "python", "load_ags_tables")
    _shown(_shown_after(headings), _run(headings, workspace, capsys))

    before = Workspace(tmp_path / "my-workspace-before")
    shutil.copytree(workspace.root, before.root)
    test_of_the_page = _test_of_the_page()
    with pytest.raises(AssertionError):
        test_of_the_page(tmp_path / "first", _parameters())

    lines = textwrap.dedent(
        _block("3. Write the test first, then teach the heading", "text").text
    )
    readable_groups = ags_miner._readable_groups

    def taught(ags_file: Path, data: bytes | None) -> dict[str, pd.DataFrame]:
        tables = readable_groups(ags_file, data)
        exec(compile(lines, str(RECIPE), "exec"), {"tables": tables})  # noqa: S102
        return tables

    monkeypatch.setattr(ags_miner, "_readable_groups", taught)
    test_of_the_page(tmp_path / "second", _parameters())

    _gex("extract", str(workspace.root), "--only", "spt")
    _shown(
        _block("4. Check the heading", "text"), _compare(before, workspace), workspace
    )
    assert "retired=0" in _gex("build-db", str(workspace.root))
    assert _n_values(workspace) == [12, 25]


def test_a_group_without_its_description_drops_the_file_as_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A GEOL group without GEOL_DESC: six zeros, no result, and the warning shown."""
    workspace = _copy(practice_built, tmp_path / "my-workspace")
    ags_file = workspace.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    _edit(ags_file, {'"GEOL_DESC"': '"GEOL_DESCRIPTION"'})

    _gex("extract", str(workspace.root), "--only", "spt")

    printed = _run(_first_script(), workspace, capsys).splitlines()
    assert len([line for line in printed if line.endswith(": 0")]) == 6
    assert not [line for line in printed if line.startswith("AGS result:")]
    with pytest.warns(UserWarning) as warned:
        ags_miner.process_borehole_no_exceptions(
            (AGS_BOREHOLE, ags_file, INVESTIGATION), _parameters()
        )
    (shown,) = [
        block
        for block in _fenced_blocks(RECIPE)
        if block.language == "text" and block.text.startswith("UserWarning:")
    ]
    messages = "\n".join(f"UserWarning: {warning.message}" for warning in warned)
    missing = _not_printed(shown.text, messages)
    assert not missing, f"{RECIPE.name}, line {shown.line}: not warned: {missing}"


_COUNT_SIGNS = ("(?P<sign>>=|=>|=|>)", "(?P<sign>>=|=>|=|>|:)")
_OTHER_SIGNS = ("(?:>=|=>|=|>)", "(?:>=|=>|=|>|:)")


def test_a_form_of_the_page_is_not_read_then_taught_as_the_page_shows(
    practice_built: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The PDF part: counts written "N: 12" give no test, then are read.

    The log of record 4 is written again with a colon in each count. The
    two patterns are changed as step 3 of the part says; then ``gex
    compare`` names record 4 as step 4 shows.
    """
    workspace = _copy(practice_built, tmp_path / "my-workspace")
    texts = [
        (x, y, text.replace("N = ", "N: ")) for x, y, text in synthetic._PDF_LOG_TEXTS
    ]
    assert [text for _, _, text in texts if "N: " in text] == ["N: 12", "N: 25"]
    synthetic.write_pdf_log(
        workspace.files_dir / str(PDF_BOREHOLE) / "log_4.pdf", only=texts
    )

    _gex("extract", str(workspace.root), "--only", "spt")

    printed = _run(_first_script(), workspace, capsys, nzgd_id=PDF_BOREHOLE)
    _shown(_block("1. See which form was not read", "text"), printed)
    assert pdf_log.blow_count("N: 12") is None
    assert pdf_log.blow_count("N = 12") == 12

    prose = " ".join(_prose(RECIPE).split())
    for signs in (_COUNT_SIGNS, _OTHER_SIGNS):
        assert f"`{signs[0]}` becomes `{signs[1]}`" in prose
    before = Workspace(tmp_path / "my-workspace-before")
    shutil.copytree(workspace.root, before.root)
    for name, (old, new) in (
        ("_COUNT", _COUNT_SIGNS),
        ("_SIGN_OF_A_COUNT", _OTHER_SIGNS),
    ):
        pattern = getattr(pdf_log, name).pattern
        assert pattern.count(old) == 1, name
        monkeypatch.setattr(pdf_log, name, re.compile(pattern.replace(old, new)))
    assert pdf_log.blow_count("N: 12") == 12
    assert pdf_log.blow_count("S: 3") == 3

    _gex("extract", str(workspace.root), "--only", "spt")
    _shown(_block("4. Check the form", "text"), _compare(before, workspace))
    results = Layout(workspace).spt_results_dir / "pdf" / f"{PDF_BOREHOLE}.json"
    built = Layout(practice_built.workspace).spt_results_dir / "pdf" / results.name
    assert results.read_bytes() == built.read_bytes()


def test_the_record_types_of_the_page_are_what_the_practice_workspace_does_not_read(
    practice_built: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _block("1. See which type was not read", "python")
    printed = _run(script, practice_built.workspace, capsys)
    _shown(_shown_after(script), printed)


def test_a_type_of_the_page_is_read_once_listed_as_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The type part: record 4 given a type that is not listed, then listed.

    In a copy of the catalog, record 4 has the made-up type of the page,
    and the copy is indexed again, so the stage does not read the record.
    The lines of the page added to ``config.toml`` make ``gex build-db``
    refuse as the page shows, and, once the stage is extracted again, ``gex
    compare`` names record 4 and the setting.
    """
    workspace = _copy(practice_built, tmp_path / "my-workspace")
    added = _block("3. Write the test first, then list it", "toml").text
    (practice_type,) = re.findall(r'"([^"]+)"', added)
    configured = workspace.config_path.read_text()
    catalog = tomllib.loads(configured)["source"]["investigation_catalog"]
    records = pd.read_csv(catalog)
    records.loc[records["Id"] == PDF_BOREHOLE, "TypeDisplay"] = practice_type
    records.to_csv(tmp_path / "catalog.csv.gz", index=False)
    configured = configured.replace(catalog, str(tmp_path / "catalog.csv.gz"))
    workspace.config_path.write_text(configured)
    _gex("index", str(workspace.root))
    _gex("extract", str(workspace.root))
    script = _block("1. See which type was not read", "python")
    printed = _run(script, workspace, capsys).splitlines()
    assert [line.split() for line in printed if practice_type in line] == [
        ["BH", *practice_type.split(), "1"]
    ]

    before = Workspace(tmp_path / "my-workspace-before")
    shutil.copytree(workspace.root, before.root)
    with workspace.config_path.open("a") as config:
        config.write("\n" + added)
    refused = CliRunner().invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code != 0
    shown = _block("The stage was run with other settings", "text")
    missing = _not_printed(shown.text, refused.output)
    assert not missing, f"{RECIPE.name}, line {shown.line}: printed {refused.output}"

    _gex("extract", str(workspace.root), "--only", "spt")
    printed = _compare(before, workspace)
    assert "  records only in B: 4" in printed.splitlines()
    _shown(_block("4. Check the type", "text"), printed)


def test_a_setting_written_wrong_is_refused_as_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    workspace = _copy(practice_built, tmp_path / "my-workspace")
    with workspace.config_path.open("a") as config:
        config.write('\n[parameters.borehole]\nrecord_type = ["Practice boring"]\n')

    refused = CliRunner().invoke(app, ["extract", str(workspace.root), "--only", "spt"])

    assert refused.exit_code != 0
    shown = _block("A setting that is not known", "text")
    text = shown.text.replace("my-workspace", str(workspace.root))
    missing = _not_printed(text, refused.output)
    assert not missing, f"{RECIPE.name}, line {shown.line}: not printed: {missing}"
