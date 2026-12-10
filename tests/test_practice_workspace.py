"""The practice workspace, which a newcomer makes with one command, and ``python -m``.

``python -m tests.synthetic_workspace <folder>`` makes the practice
workspace: made-up records with files of every kind that the package
extracts, and a record whose sheet gives no trace until a combination of
column names is added. ``docs/getting-started.md`` shows how to build it.
``python -m geotech_extract`` runs ``gex`` where the command ``gex`` is not
found.
"""

import contextlib
import itertools
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner

import geotech_extract
from geotech_extract.cli import app
from geotech_extract.cpt import supplemental_labels
from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    DILATOMETER,
    DILATOMETER_AGS,
    NO_FILES,
    PDF_BOREHOLE,
    PRACTICE_BUILD,
    SEISMIC_ONLY,
    UNLISTED_COMBINATION,
    UNLISTED_HEADER,
)
from tests.test_docs import (
    _HEADING,
    _SHELL_LANGUAGES,
    GETTING_STARTED,
    ROOT,
    Block,
    _command_lines,
    _fenced_blocks,
    _gex_words,
    _not_printed,
    _practice_words,
    _printed_together,
    _prose,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

RECIPE = ROOT / "docs" / "tasks" / "add-a-column-name-or-layout.md"
RUN_RECIPE = ROOT / "docs" / "tasks" / "run-a-sync-and-a-build.md"
DEFAULTS = ROOT / "geotech_extract" / "resources" / "defaults.toml"


def _shown_after(document: Path) -> list[tuple[Block, list[str], Block]]:
    """Give each shell block of one ``gex`` command that a ``text`` block follows.

    Returns
    -------
    list of tuple
        The shell block, the words of its command after ``gex``, and the
        ``text`` block right after it.
    """
    blocks = _fenced_blocks(document)
    found = []
    for block, following in itertools.pairwise(blocks):
        if block.language not in _SHELL_LANGUAGES or following.language != "text":
            continue
        commands = [_gex_words(command) for _, command in _command_lines(block)]
        if len(commands) == 1 and commands[0]:
            found.append((block, commands[0], following))
    return found


def test_the_practice_workspace_has_a_record_with_files_for_every_kind(
    practice_built: SimpleNamespace,
) -> None:
    layout = Layout(practice_built.workspace)

    traces = sorted(path.name for path in layout.cpt_trace_dir.iterdir())
    assert traces == [f"{CPT}.parquet", f"{CPT_COPY}.parquet"]
    assert (layout.spt_results_dir / "ags" / f"{AGS_BOREHOLE}.json").exists()
    assert (layout.spt_results_dir / "pdf" / f"{PDF_BOREHOLE}.json").exists()
    profiles = pd.read_csv(layout.velocity_measurements)
    assert {CPT, CPT_COPY, SEISMIC_ONLY} <= set(profiles["nzgd_id"])
    dilatometers = pd.read_csv(layout.dilatometer_tests)
    assert set(dilatometers["nzgd_id"]) == {DILATOMETER, DILATOMETER_AGS}
    assert not (practice_built.workspace.files_dir / str(NO_FILES)).exists()


def test_the_ninth_record_has_a_sheet_without_a_trace_and_a_label_not_read(
    practice_built: SimpleNamespace,
) -> None:
    """Record 9 holds what the recipe on column names and labels starts from."""
    layout = Layout(practice_built.workspace)

    sheets = pd.read_csv(layout.cpt_sheets)
    of_the_record = sheets[sheets["nzgd_id"] == UNLISTED_HEADER]
    assert of_the_record["outcome"].tolist() == ["no trace"]
    assert of_the_record["header"].tolist() == [" | ".join(UNLISTED_COMBINATION)]
    assert (layout.failed_cpt_trace_dir / f"{UNLISTED_HEADER}.parquet").exists()
    unread = pd.read_csv(layout.supplemental_unread)
    assert unread["text"].tolist() == ["groundwater at:"]
    assert unread["examples"].str.startswith(f"{UNLISTED_HEADER}:").all()


def _compared_as_the_recipe_shows(
    heading: str,
    practice_built: SimpleNamespace,
    workspace: Workspace,
    database: str | None = None,
) -> tuple[str, Block, str]:
    """Run the ``gex compare`` of the recipe under a heading, on a copy of the practice build.

    The copy kept before the change, ``my-workspace-before``, is the
    practice build itself, which the copy was made from; ``my-workspace``
    is the copy, changed.

    Parameters
    ----------
    heading : str
        The beginning of the heading above the command, such as ``8.``.
    practice_built : SimpleNamespace
        The practice build of the session.
    workspace : Workspace
        The copy, changed.
    database : str or None
        None for the command that compares the two folders of results; the
        name of a database, such as ``curated.db``, for the command that
        compares the two databases of that name.

    Returns
    -------
    tuple
        What ``gex compare`` printed, the ``text`` block that the page
        shows after the command, and that block's text with the two
        folders put in place of their names.
    """
    (shown,) = [
        following
        for block, words, following in _shown_after(RECIPE)
        if words[0] == "compare"
        and _heading_above(block).startswith(heading)
        and words[1].endswith(".db") == (database is not None)
    ]
    before = practice_built.workspace.root
    after = workspace.root
    if database is None:
        compared = [str(before), str(after)]
    else:
        compared = [
            str(before / "databases" / database),
            str(after / "databases" / database),
        ]
    result = CliRunner().invoke(app, ["compare", *compared])
    assert result.exit_code == 1, result.output
    text = shown.text.replace("my-workspace-before", str(before))
    return result.output, shown, text.replace("my-workspace", str(after))


def _tables_that_differ(printed: str) -> list[str]:
    """Give the tables that ``gex compare`` of two databases names as different, in order."""
    return [
        line.split(":")[0].strip()
        for line in printed.splitlines()
        if line.startswith("  ")
    ]


def test_the_combination_of_the_recipe_gives_the_sheet_of_the_ninth_record_a_trace(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """The steps of the recipe, on a copy: the sheet then gives a trace.

    The combination is the one the recipe adds to the workspace's
    ``config.toml``, read from the page. Each name is read for the
    quantity of its place, ``gex build-db`` prints what step 6 of the
    page shows, and ``gex compare`` prints what step 8 shows, all of it, in
    its order.
    """
    workspace = Workspace(tmp_path / "workspace")
    shutil.copytree(practice_built.workspace.root, workspace.root)
    added = next(
        block.text
        for block in _fenced_blocks(RECIPE)
        if block.language == "toml" and "column_name_combinations" in block.text
    )
    combinations = tomllib.loads(added)["parameters"]["cpt"]["column_name_combinations"]
    assert len(combinations) == 1
    with workspace.config_path.open("a") as config:
        config.write("\n" + added)

    printed = {}
    for arguments in (["extract", "--only", "cpt"], ["build-db"], ["curate"]):
        command = [arguments[0], str(workspace.root), *arguments[1:]]
        result = CliRunner().invoke(app, command)
        assert result.exit_code == 0, result.output
        printed[arguments[0]] = result.output

    layout = Layout(workspace)
    assert (layout.cpt_trace_dir / f"{UNLISTED_HEADER}.parquet").exists()
    assert not (layout.failed_cpt_trace_dir / f"{UNLISTED_HEADER}.parquet").exists()
    sheets = pd.read_csv(layout.cpt_sheets)
    (sheet,) = sheets[sheets["nzgd_id"] == UNLISTED_HEADER].to_dict("records")
    assert sheet["outcome"] == "trace"
    headers = [sheet[f"{quantity}_header"] for quantity in ("depth", "qc", "fs", "u")]
    assert headers == list(UNLISTED_COMBINATION)
    # No id is retired, and the new sounding stands after curation.
    assert "retired=0" in printed["build-db"]
    (shown,) = [
        following
        for _, words, following in _shown_after(RECIPE)
        if words[0] == "build-db"
    ]
    missing = _not_printed(shown.text, printed["build-db"])
    assert not missing, f"{RECIPE.name}, line {shown.line}: not printed: {missing}"
    printed, shown, text = _compared_as_the_recipe_shows(
        "8.", practice_built, workspace
    )
    assert _printed_together(text, printed), (
        f"{RECIPE.name}, line {shown.line}: gex compare printed\n{printed}"
    )
    # The two databases: what the page shows is all that gex compare prints.
    printed, shown, text = _compared_as_the_recipe_shows(
        "8.", practice_built, workspace, "curated.db"
    )
    assert _printed_together(text, printed), (
        f"{RECIPE.name}, line {shown.line}: gex compare printed\n{printed}"
    )
    assert len(text.splitlines()) == len(printed.splitlines()), printed
    # The page says that as_extracted.db names the same six tables.
    databases = [
        str(root / "databases" / "as_extracted.db")
        for root in (practice_built.workspace.root, workspace.root)
    ]
    result = CliRunner().invoke(app, ["compare", *databases])
    assert result.exit_code == 1, result.output
    assert _tables_that_differ(result.output) == _tables_that_differ(printed)
    assert len(_tables_that_differ(printed)) == 6
    with contextlib.closing(
        sqlite3.connect(f"file:{layout.curated_db}?mode=ro", uri=True)
    ) as con:
        records = con.execute(
            "SELECT r.source_record_id FROM cpt AS c JOIN record AS r USING (record_id)"
        ).fetchall()
    assert (str(UNLISTED_HEADER),) in records


def test_the_record_of_the_recipe_alone_shows_what_step_5_shows(
    practice_built: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Step 5 first extracts record 9 alone, then compares it: as the page shows.

    The commands are those of the page, run in a folder that holds
    ``my-workspace``, a copy of the practice build with the combination of
    step 4 added, so that the names the page prints are the names given.
    """
    workspace = Workspace(tmp_path / "my-workspace")
    shutil.copytree(practice_built.workspace.root, workspace.root)
    added = next(
        block.text
        for block in _fenced_blocks(RECIPE)
        if block.language == "toml" and "column_name_combinations" in block.text
    )
    with workspace.config_path.open("a") as config:
        config.write("\n" + added)
    monkeypatch.chdir(tmp_path)
    shown = [
        (words, following)
        for block, words, following in _shown_after(RECIPE)
        if _heading_above(block).startswith("5.")
    ]
    assert [words[0] for words, _ in shown] == ["extract", "compare"]

    for (words, following), status in zip(shown, (0, 1), strict=True):
        result = CliRunner().invoke(app, words)

        assert result.exit_code == status, result.output
        assert _printed_together(following.text, result.stdout), (
            f"{RECIPE.name}, line {following.line}: gex {words[0]} printed\n"
            f"{result.stdout}"
        )
    assert (tmp_path / "my-record-9" / "results" / "cpt_trace" / "9.parquet").exists()


def test_the_label_of_the_recipe_is_read_and_gex_compare_shows_what_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The label part of the recipe, on a copy: the label of record 9 is read.

    The entry that the page adds to ``LABELS`` is added for the test (and to
    ``WITHOUT_SPACES``, which is made from ``LABELS`` when the module is
    imported). The workers of the stage are made by fork, so they read the
    tables as the test left them. Each line that the page shows after
    ``gex compare`` is a whole line of what it printed.
    """
    entry = '"groundwater at": _groundwater(),'
    assert any(entry in block.text for block in _fenced_blocks(RECIPE)), entry
    label = supplemental_labels._groundwater()
    monkeypatch.setitem(supplemental_labels.LABELS, "groundwater at", label)
    monkeypatch.setitem(supplemental_labels.WITHOUT_SPACES, "groundwaterat", label)
    workspace = Workspace(tmp_path / "workspace")
    shutil.copytree(practice_built.workspace.root, workspace.root)

    result = CliRunner().invoke(app, ["extract", str(workspace.root), "--only", "cpt"])

    assert result.exit_code == 0, result.output
    unread = pd.read_csv(Layout(workspace).supplemental_unread)
    assert unread.empty
    printed, shown, text = _compared_as_the_recipe_shows(
        "A new label", practice_built, workspace
    )
    missing = _not_printed(text, printed)
    assert not missing, f"{RECIPE.name}, line {shown.line}: not printed: {missing}"
    # What the page says gex compare of the two curated.db names: four
    # tables, no table of a test; the new finding is only in B, the findings
    # after it are changed, and record 9 is new.
    for command in ("build-db", "curate"):
        result = CliRunner().invoke(app, [command, str(workspace.root)])
        assert result.exit_code == 0, result.output
    databases = [
        str(root / "databases" / "curated.db")
        for root in (practice_built.workspace.root, workspace.root)
    ]
    result = CliRunner().invoke(app, ["compare", *databases])
    assert result.exit_code == 1, result.output
    tables = _tables_that_differ(result.output)
    assert tables == ["finding", "id_registry", "record", "value_source"]
    finding = result.output.splitlines()[4]
    assert "0 only in A, 1 only in B, 8 changed" in finding, finding
    assert "ids of A that B does not keep: 0 of 18" in result.output


def test_a_name_listed_for_two_quantities_stops_the_extraction_as_the_recipe_shows(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """A combination whose name is listed already for another quantity.

    ``gex extract --only cpt`` prints the line that the recipe shows under
    "A name listed for two quantities", ends with an error, and leaves the
    results of the stage as they were.
    """
    workspace = Workspace(tmp_path / "workspace")
    shutil.copytree(practice_built.workspace.root, workspace.root)
    # "depth" is listed for the depth in the package's list: here it is
    # listed again, as "Depth", in the place of the pore pressure.
    with workspace.config_path.open("a") as config:
        config.write(
            "\n[parameters.cpt]\ncolumn_name_combinations = [\n"
            '  ["practice depth", "practice cone resistance", '
            '"practice sleeve friction", "Depth"],\n]\n'
        )
    layout = Layout(workspace)
    before = sorted(path.name for path in layout.cpt_trace_dir.iterdir())

    result = CliRunner().invoke(app, ["extract", str(workspace.root), "--only", "cpt"])

    assert result.exit_code != 0
    (shown,) = [
        block
        for block in _fenced_blocks(RECIPE)
        if _heading_above(block) == "A name listed for two quantities"
    ]
    missing = _not_printed(shown.text, result.output)
    assert not missing, f"{RECIPE.name}, line {shown.line}: not printed: {missing}"
    assert sorted(path.name for path in layout.cpt_trace_dir.iterdir()) == before
    assert before
    # Each name the line gives, with its quotes, is found by a search of the
    # package's list and of the workspace's config.toml.
    listed = DEFAULTS.read_text() + workspace.config_path.read_text()
    (line,) = [line for line in result.output.splitlines() if "Error:" in line]
    quoted = re.findall(r'"[^"]+"', line)
    assert quoted == ['"depth"', '"Depth"']
    assert all(name in listed for name in quoted)


def test_the_practice_command_makes_it_and_points_to_the_guide(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"

    assert synthetic_workspace.main([str(folder)]) == 0

    printed = capsys.readouterr().out
    assert printed == (
        f"Made the practice workspace {folder / 'workspace'} (9 made-up records)"
        f" and its inputs {folder / 'inputs'}. Build it as docs/getting-started.md"
        " shows.\n"
    )
    assert Workspace(folder / "workspace").config_path.exists()


def test_the_practice_command_refuses_a_folder_that_is_not_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"
    folder.mkdir()
    (folder / "notes.txt").write_text("my notes\n")

    assert synthetic_workspace.main([str(folder)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"Error: {folder} is not empty: the practice workspace is made in a new"
        " or empty folder, and nothing is written over\n"
    )
    assert [path.name for path in folder.iterdir()] == ["notes.txt"]
    assert (folder / "notes.txt").read_text() == "my notes\n"


def test_the_practice_command_makes_a_workspace_that_builds_from_a_short_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A short path starts at the folder where the command runs.

    The workspace's ``config.toml`` names its inputs by their full paths,
    so ``gex index`` finds them from any folder.
    """
    monkeypatch.chdir(tmp_path)

    assert synthetic_workspace.main(["rel"]) == 0

    folder = tmp_path / "rel"
    assert capsys.readouterr().out.startswith(
        f"Made the practice workspace {folder / 'workspace'} "
    )
    monkeypatch.chdir(folder)
    result = CliRunner().invoke(
        app, ["index", str(folder / "workspace"), "--new-location-assignments"]
    )
    assert result.exit_code == 0, result.output


def test_the_practice_command_refuses_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "a-file"
    file.write_text("")

    assert synthetic_workspace.main([str(file)]) == 1

    assert capsys.readouterr().err == (
        f"Error: {file} is a file, not a folder: the practice workspace is made"
        " in a new or empty folder\n"
    )
    assert file.read_text() == ""


@pytest.mark.parametrize("word", ["", " "])
def test_the_practice_command_refuses_an_empty_word(
    word: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty word is what the shell gives for "$PRACTICE" when PRACTICE is not set."""
    monkeypatch.chdir(tmp_path)

    assert synthetic_workspace.main([word]) == 1

    assert capsys.readouterr().err == (
        'Error: no folder was given. If you wrote "$PRACTICE", the name PRACTICE'
        " is perhaps not set in this terminal: give its line again, as"
        " docs/getting-started.md shows\n"
    )
    assert list(tmp_path.iterdir()) == []


def test_the_practice_command_makes_it_in_an_empty_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"
    folder.mkdir()

    assert synthetic_workspace.main([str(folder)]) == 0

    assert sorted(path.name for path in folder.iterdir()) == ["inputs", "workspace"]
    assert capsys.readouterr().err == ""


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


def _heading_above(block: Block) -> str:
    """Give the words of the heading that a fenced block stands under."""
    lines = _prose(block.document).split("\n")[: block.line - 1]
    for line in reversed(lines):
        heading = _HEADING.match(line)
        if heading:
            return heading.group(1)
    return ""


_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(\S*)")
"""A line of the shell that gives a name a value, such as ``PRACTICE=~/gex-practice``."""
_NAME_GIVEN = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
"""A name that the shell puts a value in place of, such as ``$PRACTICE``."""


def test_the_getting_started_steps_run_on_a_new_practice_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commands of docs/getting-started.md run, and print what the page shows.

    A folder of the test takes the place of the home folder, ``~``. A line
    such as ``PRACTICE=~/gex-practice`` gives a name its value, as the
    shell does; a command that names ``$PRACTICE`` with no such line above
    it fails. The page's command that makes the practice workspace runs as
    a program, in the folder of the repository, as a reader runs it. Each
    ``gex`` command of the page runs on what it made and succeeds: those
    under the heading "Build it" make its first build. Each line of a
    ``text`` block that follows a command is a whole line of what the
    command printed (see ``_not_printed``). This is the page's protection
    against rot.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    given: dict[str, str] = {}

    def as_the_shell_reads(word: str, line: int) -> str:
        """Put the value of each name given above in place of the name, and expand ~."""

        def value(name: re.Match) -> str:
            if name.group(1) not in given:
                pytest.fail(f"line {line}: no line of the page above gives {name[0]}")
            return given[name.group(1)]

        return os.path.expanduser(_NAME_GIVEN.sub(value, word))

    built_by_the_page = []
    printed = None
    command = ""
    problems = []
    for block in _fenced_blocks(GETTING_STARTED):
        if block.language in _SHELL_LANGUAGES:
            for line, command in _command_lines(block):
                assignment = _ASSIGNMENT.fullmatch(command.strip())
                to_make = _practice_words(command)
                to_gex = _gex_words(command)
                if assignment is not None:
                    name, value = assignment.groups()
                    given[name] = as_the_shell_reads(value, line)
                elif to_make is not None:
                    module, words = to_make
                    assert module == "tests.synthetic_workspace", command
                    words = [as_the_shell_reads(word, line) for word in words]
                    finished = subprocess.run(
                        [sys.executable, "-m", module, *words],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    assert finished.returncode == 0, (
                        f"line {line}: {command}\n{finished.stderr}"
                    )
                    printed = finished.stdout
                elif to_gex is not None:
                    words = [as_the_shell_reads(word, line) for word in to_gex]
                    result = CliRunner().invoke(app, words)
                    assert result.exit_code == 0, (
                        f"line {line}: {command}\n{result.output}"
                    )
                    printed = result.output
                    if _heading_above(block).endswith("Build it"):
                        built_by_the_page.append(words[0])
        elif block.language == "text" and printed is not None:
            problems += [
                f"line {block.line}: {command} does not print {shown!r}"
                for shown in _not_printed(block.text, printed)
            ]
            printed = None
    assert not problems, "\n".join(problems)
    assert built_by_the_page[:4] == ["index", "extract", "build-db", "curate"]


def test_the_run_recipe_shows_what_the_practice_build_prints(
    practice_built: SimpleNamespace,
) -> None:
    """Steps 1 and 3 of Practise first, and step 12, show what the practice build printed.

    They are the blocks after ``gex index``, ``gex build-db`` and ``gex
    curate`` given ``"$NEW"`` and the options of the practice build. Each
    line of such a block is a whole line of what the command printed, with
    ``<NEW>`` standing for the workspace.
    """
    root = str(practice_built.workspace.root)
    checked = []
    problems = []
    for _, words, shown in _shown_after(RUN_RECIPE):
        if words[1:2] != ["$NEW"] or tuple(words[:1] + words[2:]) not in PRACTICE_BUILD:
            continue
        checked.append(words[0])
        printed = practice_built.printed[words[0]]
        problems += [
            f"line {shown.line}: gex {words[0]} does not print {line!r}"
            for line in _not_printed(shown.text.replace("<NEW>", root), printed)
        ]
    assert not problems, "\n".join(problems)
    assert sorted(checked) == ["build-db", "curate", "index"]


def test_the_run_recipe_checks_the_ids_as_the_page_shows(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Check 4 of the run recipe, on the practice build: gex compare --ids-only.

    As step 4 of Practise first shows, ``$LAST`` is a folder that holds a
    copy of the databases of the practice build, and ``$NEW`` the practice
    build itself. The command of the check succeeds, and each line of the
    ``text`` block after it is a whole line of what it printed.
    """
    practise = next(
        block.text
        for block in _fenced_blocks(RUN_RECIPE)
        if block.language in _SHELL_LANGUAGES and "LAST=" in block.text
    )
    assert 'cp -r "$NEW/databases" "$LAST/"' in practise, practise
    last = tmp_path / "last"
    last.mkdir()
    shutil.copytree(practice_built.workspace.root / "databases", last / "databases")
    named = {"$LAST": str(last), "$NEW": str(practice_built.workspace.root)}
    (found,) = [
        (block, words, shown)
        for block, words, shown in _shown_after(RUN_RECIPE)
        if words[0] == "compare"
    ]
    _, words, shown = found
    assert "--ids-only" in words
    for name, folder in named.items():
        words = [word.replace(name, folder) for word in words]

    result = CliRunner().invoke(app, words)

    assert result.exit_code == 0, result.output
    missing = _not_printed(shown.text, result.output)
    assert not missing, f"{RUN_RECIPE.name}, line {shown.line}: not printed: {missing}"


def test_the_run_recipe_checks_that_each_database_is_sound_as_the_page_shows(
    practice_built: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """Check 5 of the run recipe, on the practice build: PRAGMA quick_check.

    Its script names the new databases by a path to put in, which the folder
    of the practice build's databases takes. The ``text`` block after it is
    what it prints, line for line.
    """
    blocks = _fenced_blocks(RUN_RECIPE)
    (number,) = [
        number
        for number, block in enumerate(blocks)
        if block.language == "python" and "quick_check" in block.text
    ]
    shown = next(block for block in blocks[number + 1 :] if block.language == "text")
    placeholder = "/path/to/the/new/workspace/databases"
    assert f'"{placeholder}"' in blocks[number].text
    folder = str(practice_built.workspace.root / "databases")
    script = blocks[number].text.replace(placeholder, folder)

    exec(compile(script, str(RUN_RECIPE), "exec"), {})  # noqa: S102

    printed = capsys.readouterr().out
    assert _printed_together(shown.text, printed), (
        f"{RUN_RECIPE.name}, line {shown.line}: the script printed\n{printed}"
    )
