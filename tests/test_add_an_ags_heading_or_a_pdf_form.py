"""The recipe docs/tasks/add-an-ags-heading-or-a-pdf-form.md, on copies of the practice workspace.

Each part of the page is done here as the page tells a reader to do it, on
the made-up records of the practice workspace: record 3, a borehole with an
AGS file, and record 4, a borehole with a PDF log. The commands are those
of the page: the lines of "Keep a copy", the ``gex`` lines of a step, and
the ``gex`` commands of "How to check the result", in their order, with
the folders in the order that the page gives them. What the page shows
after a script or a command is what it printed (see ``_not_printed`` and
``_printed_together`` of ``tests/test_docs.py``).

The lines that the page adds to the code are put into the text of the
module, where the page says, and the module so changed is run in place of
the module of the package (``monkeypatch``). The workers of the stage are
made by fork, so they run it too.
"""

import contextlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType, SimpleNamespace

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
    _HEADING,
    ROOT,
    Block,
    _code_spans,
    _command_lines,
    _fenced_blocks,
    _gex_words,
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
WORKSPACE = "my-workspace"
BEFORE = "my-workspace-before"


def _copy(practice_built: SimpleNamespace, folder: Path) -> Workspace:
    """Copy the practice workspace, built, as the page's ``my-workspace`` in a folder."""
    workspace = Workspace(folder / WORKSPACE)
    shutil.copytree(practice_built.workspace.root, workspace.root)
    return workspace


def _subcommand(command: str) -> str:
    """Give the command of ``gex`` that a command line runs, such as ``extract``."""
    words = _gex_words(command)
    assert words, command
    return words[0]


def _gex(command: str, folder: Path, *, may_be_equal: bool = False) -> str:
    """Run a ``gex`` command of the page in a folder, and give what it printed.

    The folders and files of the page, such as ``my-workspace``,
    ``my-workspace-before/databases/curated.db`` and ``my-record-3``, are
    those of the folder. ``gex compare`` finds a difference (1), or, where
    ``may_be_equal``, none (0); every other command succeeds.
    """
    words = _gex_words(command)
    assert words is not None, command
    in_folder = [
        str(folder / word) if word.startswith("my-") else word for word in words
    ]
    result = CliRunner().invoke(app, in_folder)
    if words[0] != "compare":
        assert result.exit_code == 0, result.output
    else:
        assert result.exit_code in ((0, 1) if may_be_equal else (1,)), result.output
    return result.output


def _section(heading: str) -> tuple[int, int]:
    """Give the first and the last line of the page under a heading, before the next."""
    lines = _prose(RECIPE).split("\n")
    first = next(
        number
        for number, line in enumerate(lines, start=1)
        if (found := _HEADING.match(line)) and found.group(1) == heading
    )
    last = next(
        (
            number - 1
            for number, line in enumerate(lines, start=1)
            if number > first and _HEADING.match(line)
        ),
        len(lines),
    )
    return first, last


def _prose_of(heading: str) -> str:
    """Give the sentences under a heading, each run of spaces and line ends one space."""
    first, last = _section(heading)
    return " ".join(" ".join(_prose(RECIPE).split("\n")[first - 1 : last]).split())


def _spans_of(heading: str) -> list[str]:
    """Give the pieces of code of the sentences under a heading, in order."""
    first, last = _section(heading)
    return [code for line, code in _code_spans(RECIPE) if first <= line <= last]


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


def _commands(heading: str) -> list[str]:
    """Give the command lines of the shell block under a heading."""
    return [command for _, command in _command_lines(_block(heading, "bash"))]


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
    text = script.text.replace(WORKSPACE, str(workspace.root))
    if nzgd_id is not None:
        text = re.sub(
            r"^NZGD_ID = \d+", f"NZGD_ID = {nzgd_id}", text, flags=re.MULTILINE
        )
    capsys.readouterr()
    exec(compile(text, str(RECIPE), "exec"), {})  # noqa: S102
    return capsys.readouterr().out


def _first_script() -> Block:
    return next(block for block in _fenced_blocks(RECIPE) if block.language == "python")


def _shown(shown: Block, printed: str) -> None:
    """Assert that the lines of a shown block are lines of what was printed, together."""
    assert _printed_together(shown.text, printed), (
        f"{RECIPE.name}, line {shown.line}: printed was\n{printed}"
    )


def _edit(path: Path, replacements: Sequence[tuple[str, str]]) -> None:
    text = path.read_bytes().decode("ascii")
    for old, new in replacements:
        assert old in text, old
        text = text.replace(old, new)
    path.write_bytes(text.encode("ascii"))


def _keep_a_copy(folder: Path) -> None:
    """Run the lines of "Keep a copy" in the folder that holds ``my-workspace``."""
    for command in _commands("Keep a copy"):
        subprocess.run(shlex.split(command), cwd=folder, check=True)


def _check_the_result(folder: Path, record: int = AGS_BOREHOLE) -> str:
    """Run the ``gex`` commands of "How to check the result", in their order.

    Step 1 names record 3, the AGS example; for another record the page
    says to give its id in place of 3, in both commands, as is done here.
    The chosen record differs from the workspace's results. A database may
    be equal to the copy's: the log of the PDF example gives, once taught,
    the tests that the practice build had read from it. ``retired`` is
    the number of rows of ``retired_id`` in the copy, as step 3 says, and
    ``retired_id`` has no row only after; the comparison of the databases
    names no ``retired_id``, as step 4 says.

    Returns
    -------
    str
        What ``gex compare`` of the copy and the workspace printed.
    """
    spans = [
        code
        for code in _spans_of("How to check the result")
        if code.startswith("gex ") and WORKSPACE in code
    ]
    assert [_subcommand(code) for code in spans] == [
        "extract",
        "compare",
        "extract",
        "compare",
        "build-db",
        "curate",
        "compare",
        "compare",
    ]
    in_place = f"give {PDF_BOREHOLE} in place of {AGS_BOREHOLE}, in both commands"
    assert in_place in _prose_of("How to check the result")
    chosen = f"--record {AGS_BOREHOLE} --to my-record-{AGS_BOREHOLE}"
    assert spans[0].endswith(chosen)
    assert spans[1].endswith(f"my-record-{AGS_BOREHOLE}")
    commands = [
        code.replace(f"-{AGS_BOREHOLE}", f"-{record}").replace(
            f"--record {AGS_BOREHOLE}", f"--record {record}"
        )
        for code in spans
    ]
    printed = dict(
        zip(
            (
                "chosen",
                "of the chosen",
                "extract",
                "compare",
                "build-db",
                "curate",
                "curated.db",
                "as_extracted.db",
            ),
            (
                _gex(command, folder, may_be_equal=".db " in command)
                for command in commands
            ),
            strict=True,
        )
    )
    assert (
        f"  records whose results differ: {record}"
        in printed["of the chosen"].splitlines()
        or f"  records only in B: {record}" in printed["of the chosen"].splitlines()
    )
    for database in ("curated.db", "as_extracted.db"):
        assert (
            f"B (after): {folder / WORKSPACE / 'databases' / database}"
            in printed[database]
        )
        assert "  retired_id:" not in printed[database]
    copy, built = (
        folder / name / "databases" / "as_extracted.db" for name in (BEFORE, WORKSPACE)
    )
    retired = []
    for database in (copy, built):
        with contextlib.closing(
            sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        ) as con:
            rows = "SELECT kind, id, record_id, was, reason FROM retired_id"
            retired.append(set(con.execute(rows).fetchall()))
    assert f"retired={len(retired[0])}," in printed["build-db"]
    assert retired[1] <= retired[0], "rows of retired_id only after"
    on_practice = f"({len(retired[0])} on the practice workspace)"
    assert on_practice in _prose_of("How to check the result")
    return printed["compare"]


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


def _changed(module: ModuleType, changes: Sequence[tuple[str, str]]) -> dict:
    """Give the names of a module whose text is changed, each old text for its new.

    Each old text stands once in the module. The module so changed is run
    under the module's own name, and gives its names.
    """
    source = Path(str(module.__file__)).read_text()
    for old, new in changes:
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    names = {"__name__": module.__name__, "__file__": module.__file__}
    exec(compile(source, str(module.__file__), "exec"), names)  # noqa: S102
    return names


def _change(
    module: ModuleType,
    changes: Sequence[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run a module, changed as ``_changed`` says, in place of the module."""
    for name, value in _changed(module, changes).items():
        if not name.startswith("__"):
            monkeypatch.setattr(module, name, value, raising=False)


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


def _the_headings_made_unknown() -> list[tuple[str, str]]:
    """Give the headings that step 1 of the AGS part renames, each with its new name."""
    spans = [
        code
        for code in _spans_of("1. See which heading was not read")
        if re.fullmatch(r'"ISPT_\w+"', code)
    ]
    assert len(spans) == 4, spans
    return [(spans[0], spans[1]), (spans[2], spans[3])]


def _the_lines_that_teach_the_heading() -> list[tuple[str, str]]:
    """Give the page's two additions to ags_miner.py, each as an old text and its new.

    The list goes under the list ``ISPT_COLUMNS``; the lines that use it
    go under the line that the excerpt of the page shows.
    """
    heading = "3. Write the test first, then teach the heading"
    constant = _block(heading, "text", "OTHER_NAMES_OF_ISPT_HEADINGS = ").text
    lines = _block(heading, "text", 'if "ISPT" in tables').text
    under = _block(heading, "py").text
    source = Path(str(ags_miner.__file__)).read_text()
    columns = re.search(r"^ISPT_COLUMNS = \[\n(?:.*\n)*?\]\n", source, re.MULTILINE)
    assert columns is not None
    return [
        (columns.group(), f"{columns.group()}\n{constant}"),
        (under, f"{under}{lines}"),
    ]


def test_the_page_says_where_to_check_above_the_steps_of_the_check() -> None:
    """The safeguard for the real data stands, in its words, above step 1.

    No run can hold this paragraph: it says what a person must not do on the
    real data. So its words are held here: the practice workspace first, the
    word of the person, a copy of the registry of ids named by
    ``id_registry``, the databases never handed over, and ids given for good.
    """
    said = _prose_of("How to check the result")
    where = said.index("Where you check.")
    first_step = said.index("Extract the stage again")
    assert where < first_step
    paragraph = said[where:first_step]
    for words in (
        "on the practice workspace first",
        "only with the word of the person responsible for the databases",
        "a workspace whose `id_registry` names a copy of the registry of ids",
        "never hand them over",
        "A build that numbers with the shared registry gives its ids for good",
    ):
        assert words in paragraph, f"{RECIPE.name}: Where you check lacks: {words}"


def test_a_heading_of_the_page_is_not_read_then_taught_as_the_page_shows(
    practice_built: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The AGS part: two headings renamed, nothing said, then taught.

    Step 1: the stage says nothing, the tests are kept without a count, and
    the two scripts print what the page shows. Step 3: the page's test
    fails, and passes with the page's lines; a group that has both names
    keeps the heading of the map. Step 4: ``gex compare`` prints what the
    page shows, and the N values in the database are those the page gives.
    """
    workspace = _copy(practice_built, tmp_path)
    ags_file = workspace.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    unknown = _the_headings_made_unknown()
    assert "On its second line" in _prose_of("1. See which heading was not read")
    second_line = ags_file.read_bytes().decode("ascii").split("\r\n")[1]
    assert all(old in second_line for old, _ in unknown)
    _edit(ags_file, unknown)

    heading = "1. See which heading was not read"
    for command in _commands(heading):
        assert "ISPT_N" not in _gex(command, tmp_path)
    printed = _run(_first_script(), workspace, capsys)
    assert "   extracted_spt_measurements: 1" in printed.splitlines()
    _shown(_block(heading, "text", "AGS result:"), printed)
    assert _n_values(workspace) == [None, None]
    headings = _block(heading, "python", "load_ags_tables")
    _shown(_shown_after(headings), _run(headings, workspace, capsys))

    _keep_a_copy(tmp_path)
    test_of_the_page = _test_of_the_page()
    with pytest.raises(AssertionError):
        test_of_the_page(tmp_path / "first", _parameters())
    _change(ags_miner, _the_lines_that_teach_the_heading(), monkeypatch)
    test_of_the_page(tmp_path / "second", _parameters())
    # A file with ISPT_N beside ISPT_NVAL keeps the counts of ISPT_NVAL.
    both = synthetic.write_two_borehole_ags(tmp_path / "both" / "Borehole_7.ags")
    lines = both.read_bytes().decode("ascii").split("\r\n")
    added = ['"ISPT_N"', '""', '"X"', *['"99"'] * 3]
    lines[1:7] = [
        f"{line},{cell}" for line, cell in zip(lines[1:7], added, strict=True)
    ]
    both.write_bytes("\r\n".join(lines).encode("ascii"))
    result = ags_miner.process_borehole(7, both, INVESTIGATION, _parameters())
    assert [test.nval for test in result.report.tests] == ["12", "25"]

    printed = _check_the_result(tmp_path)
    _shown(_block("4. Check the heading", "text"), printed)
    n_values = _n_values(workspace)
    assert n_values == [12, 25]
    stated = "was empty, and is now {} and {}".format(*n_values)
    assert stated in _prose_of("4. Check the heading")


@pytest.mark.parametrize(
    ("renamed", "warned"),
    [
        ((("GEOL_DESC", "GEOL_DESCRIPTION"),), "could not be mined"),
        (
            (
                ("ISPT_NVAL", "ISPT_N"),
                ("ISPT_MAIN", "ISPT_BLOWS"),
                ("ISPT_REP", "ISPT_REPORTED"),
            ),
            "no SPT test is kept",
        ),
    ],
    ids=["no GEOL_DESC", "no ISPT_REP"],
)
def test_a_file_that_keeps_nothing_says_so_as_the_page_shows(
    renamed: tuple[tuple[str, str], ...],
    warned: str,
    practice_built: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A file that gives no SPT test: the flags, and the warning the page names.

    Without ``GEOL_DESC`` the file gives nothing: six zeros, no result, and
    the warning that the page shows. With ``ISPT_REP`` renamed too, the file
    gives no SPT test, and the warning that the opening of the page names.
    Each warning holds the words the page says to search the log for.
    """
    workspace = _copy(practice_built, tmp_path)
    ags_file = workspace.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    _edit(ags_file, [(f'"{old}"', f'"{new}"') for old, new in renamed])

    _gex(_commands("1. See which heading was not read")[0], tmp_path)

    printed = _run(_first_script(), workspace, capsys).splitlines()
    with pytest.warns(UserWarning) as warnings:
        ags_miner.process_borehole_no_exceptions(
            (AGS_BOREHOLE, ags_file, INVESTIGATION), _parameters()
        )
    messages = "\n".join(f"UserWarning: {warning.message}" for warning in warnings)
    searched = re.search(
        r"search the log .* for `([^`]+)` and for `([^`]+)`",
        _prose_of("1. See which heading was not read"),
    )
    assert searched is not None
    assert warned in searched.groups()
    assert warned in messages
    if renamed[0][0] == "GEOL_DESC":
        assert len([line for line in printed if line.endswith(": 0")]) == 6
        assert not [line for line in printed if line.startswith("AGS result:")]
        (shown,) = [
            block
            for block in _fenced_blocks(RECIPE)
            if block.language == "text" and block.text.startswith("UserWarning:")
        ]
        missing = _not_printed(shown.text, messages)
        assert not missing, f"{RECIPE.name}, line {shown.line}: not warned: {missing}"
    else:
        assert "   extracted_spt_measurements: 0" in printed
        (bullet,) = [
            code
            for code in _spans_of("Add an AGS heading, a PDF form or a record type")
            if code.startswith(warned)
        ]
        assert bullet in messages


def _cases_of_the_form() -> list[tuple[str, int]]:
    """Give the cases that step 3 of the PDF part adds to the test of the forms."""
    cases = [
        re.fullmatch(r'\("([^"]+)", (\d+)\),', code)
        for code in _spans_of("3. Write the test first, then teach the form")
    ]
    return [(case[1], int(case[2])) for case in cases if case is not None]


def _the_lines_that_teach_the_form() -> list[tuple[str, str]]:
    """Give each old text of pdf_log.py with its new one, as the page writes "becomes"."""
    return re.findall(
        r"`([^`]+)` becomes `([^`]+)`",
        _prose_of("3. Write the test first, then teach the form"),
    )


def test_a_form_of_the_page_is_not_read_then_taught_as_the_page_shows(
    practice_built: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The PDF part: counts written "N: 12" give no test, then are read.

    The log of record 4 is written again by the page's script, and the stage
    run by the page's command. The cases that step 3 adds fail before the
    page's changes and hold after them; without the last change, the six
    increments give the first figure. Then ``gex compare`` names record 4
    as step 4 shows, and its result is that of the practice build.
    """
    workspace = _copy(practice_built, tmp_path)
    heading = "1. See which form was not read"
    _run(_block(heading, "python", "write_pdf_log"), workspace, capsys)
    for command in _commands(heading):
        _gex(command, tmp_path)

    printed = _run(_first_script(), workspace, capsys, nzgd_id=PDF_BOREHOLE)
    _shown(_block(heading, "text"), printed)
    calls = re.findall(
        r"`(pdf_log\.blow_count\([^`]*\))` gives (\w+)", _prose_of(heading)
    )
    assert len(calls) == 2
    for call, count in calls:
        given = eval(call, {"pdf_log": pdf_log})
        assert given == (None if count == "None" else int(count)), call

    _keep_a_copy(tmp_path)
    cases = _cases_of_the_form()
    assert cases == [("N: 12", 12), ("N: 2,3/3,3,3,3", 12)]
    assert all(pdf_log.blow_count(text) != count for text, count in cases)
    changes = _the_lines_that_teach_the_form()
    assert len(changes) == 3
    without_the_last = _changed(pdf_log, changes[:2])["blow_count"]
    assert without_the_last("N: 2,3/3,3,3,3") == 2
    _change(pdf_log, changes, monkeypatch)
    assert all(pdf_log.blow_count(text) == count for text, count in cases)
    assert pdf_log.blow_count("S: 3") == 3

    printed = _check_the_result(tmp_path, PDF_BOREHOLE)
    _shown(_block("4. Check the form", "text"), printed)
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
    refuse as the page shows; the checks of the page then name record 4 and
    the setting.
    """
    workspace = _copy(practice_built, tmp_path)
    added = _block("3. Write the test first, then list it", "toml").text
    (practice_type,) = re.findall(r'"([^"]+)"', added)
    configured = workspace.config_path.read_text()
    catalog = tomllib.loads(configured)["source"]["investigation_catalog"]
    records = pd.read_csv(catalog)
    records.loc[records["Id"] == PDF_BOREHOLE, "TypeDisplay"] = practice_type
    records.to_csv(tmp_path / "catalog.csv.gz", index=False)
    configured = configured.replace(catalog, str(tmp_path / "catalog.csv.gz"))
    workspace.config_path.write_text(configured)
    for command in (f"gex index {WORKSPACE}", f"gex extract {WORKSPACE}"):
        _gex(command, tmp_path)
    script = _block("1. See which type was not read", "python")
    printed = _run(script, workspace, capsys).splitlines()
    assert [line.split() for line in printed if practice_type in line] == [
        ["BH", *practice_type.split(), "1"]
    ]

    _keep_a_copy(tmp_path)
    with workspace.config_path.open("a") as config:
        config.write("\n" + added)
    refused = CliRunner().invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code != 0
    shown = _block("The stage was run with other settings", "text")
    missing = _not_printed(shown.text, refused.output)
    assert not missing, f"{RECIPE.name}, line {shown.line}: printed {refused.output}"

    printed = _check_the_result(tmp_path, PDF_BOREHOLE)
    assert "  records only in B: 4" in printed.splitlines()
    _shown(_block("4. Check the type", "text"), printed)


def test_a_setting_written_wrong_is_refused_as_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    workspace = _copy(practice_built, tmp_path)
    with workspace.config_path.open("a") as config:
        config.write('\n[parameters.borehole]\nrecord_type = ["Practice boring"]\n')

    refused = CliRunner().invoke(app, ["extract", str(workspace.root), "--only", "spt"])

    assert refused.exit_code != 0
    shown = _block("A setting that is not known", "text")
    text = shown.text.replace(WORKSPACE, str(workspace.root))
    missing = _not_printed(text, refused.output)
    assert not missing, f"{RECIPE.name}, line {shown.line}: not printed: {missing}"
