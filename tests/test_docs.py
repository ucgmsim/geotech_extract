"""What the documents show a reader, checked against the package and a build.

The documents are the README, ``AGENTS.md`` (what a coding assistant reads
before it works here), the note on the old database and every guide in
``docs/`` (the folder ``docs/superpowers/`` is not among them). A guide
names commands, options, files, functions and other pages. The code is
renamed and split over time, and a guide that names what is gone misleads
its reader. The tests here check, in every document:

- each query of an ``sql`` block runs on the practice build, and names only
  its tables; a query followed by the result that the page shows gives at
  least one row there;
- each ``python`` block compiles; each module it imports is there, and each
  name it takes from a module of the package or of its tests
  (``from geotech_extract.sync.common import read_key``) is in that module;
  each ``read.<name>(`` in it is in ``read``. The scripts are not run, but
  for the first script of each recipe of ``RUN_FIRST_SCRIPT``: it runs on
  the practice workspace, built, and prints what the page shows;
- each ``py`` block is an excerpt of the code, not a script: it has at most
  six lines, one of them at least with a name in it, and the pointer
  nearest above it, in its section, names the definition that holds its
  lines, together and as they are (a class holds the lines of its methods);
- each pointer ``path/to/file.py::name``, wherever it stands in a piece of
  code, names a file and a name defined at the top of that file or in a
  class of it;
- each path in a piece of code that begins ``geotech_extract/``, ``tests/``
  or ``docs/`` exists;
- each link leads to a file that is there, and its ``#anchor`` to a heading
  of a document; a link with a title, and a reference link, are refused;
- each ``gex`` command, as a line of a fenced shell block (``bash``,
  ``shell``, ``sh`` or ``console``, indented or not) or as a piece of code
  in a sentence, parses as ``gex`` parses it: its command and its options
  exist, and its values are accepted. A command in a sentence may leave
  out an argument, such as the workspace, and a placeholder (``<stage>``,
  ``...``) may stand for a value. An option written alone is an option of
  some command;
- each other piece of code that has the form of a name of the package
  (see ``_kind``) is one the package has. A name in lower case, with ``_``
  and ``.``, is a table, a column (alone or as ``table.column``), a word of
  the vocabulary, a file or folder, a column of a result file, a setting
  (its key, alone or dotted, or its text), a string of the code, a name
  that the code of the package or of its tests defines (a function, a
  class, a constant, a field), or a script that the page tells its reader
  to save, just before the script (``run_query.py``); a name that ends with
  ``_`` begins one of these (``model_``). It may also be a name of Python
  itself that ``NAMES_OF_PYTHON`` lists, such as ``yield`` or
  ``functools.partial``, which the page on changing the code explains.
  Words in lower case with spaces
  are among these or inside a string of the code. A section,
  ``[parameters.cpt]``, is a section of ``config.toml``. A path that begins
  with a folder of a workspace or of the sync's folder (``results/``,
  ``mirror/``, ``state/``, ...) or with a placeholder (``<root>/``) is a
  path of the practice build or of the layouts of the package; the name of
  a run in it, such as ``20261209T224704Z-2``, stands for ``<run>``.
  ``read.<name>`` is in ``read``. A line of Python, ``import sqlite3``,
  imports what is there, as in a ``python`` block. The names and words of
  the note on the old database are not checked: they are those of that
  database;
- each command that runs a module of the tests, such as
  ``python -m tests.synthetic_workspace "$PRACTICE"``, names a module that
  is there, and that module's ``parser()`` takes its words;
- the map, ``docs/README.md``, links every other document;
- the generic words of the names of sheets that the README lists one by
  one are the words of ``geotech_extract/curate/ties.py::GENERIC_WORDS``.

The steps of ``docs/getting-started.md`` run in
``tests/test_practice_workspace.py``: its command makes the practice
workspace, each ``gex`` command of that page runs on it, and each line the
page shows of what a command prints is in what it printed.

What the tests do not check: a piece of code that is none of these forms,
such as a word with capitals (an AGS heading, a field of NZGD's catalog), a
number, or a label as a file writes it; that a name is the right one where
it stands (a column of the table the sentence names); a name in a fenced
block other than ``sql``, ``python`` and a shell block, such as ``toml``;
that a command a guide shows is not refused when it runs, though it parses
(``--abandon`` with ``--plan-only``); a command of another program, such as
``uv`` or ``git``; what a script of a guide does when it runs (only the
first script of each recipe of ``RUN_FIRST_SCRIPT`` is run), and whether a
name a script uses, other than one it imports or ``read.<name>``, is there;
and anything a sentence says in words.
"""

import ast
import functools
import importlib
import importlib.util
import inspect
import json
import re
import shlex
import shutil
import sqlite3
import textwrap
import tomllib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pandas as pd
import pytest
import typer
from typer.core import TyperGroup
from typer.exceptions import TyperException
from typer.main import get_command
from typer.testing import CliRunner

from geotech_extract import config, read
from geotech_extract.cli import app
from geotech_extract.curate import ties
from geotech_extract.pipeline import Layout
from geotech_extract.sync import model
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.workspace import Workspace
from tests.sync.practice import STATES as PRACTICE_STATES

# The practice build runs the context step, whose libraries warn of threads.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

ROOT = Path(__file__).resolve().parent.parent
NOTE = ROOT / "docs" / "migrating-from-the-old-shape.md"
MAP = ROOT / "docs" / "README.md"
GETTING_STARTED = ROOT / "docs" / "getting-started.md"
CHANGING_THE_CODE = ROOT / "docs" / "changing-the-code.md"
DOCUMENTS = [
    ROOT / "README.md",
    # What a coding assistant reads before it works here: its links,
    # pointers, commands and names are held as a guide's are.
    ROOT / "AGENTS.md",
    *sorted(
        path
        for path in (ROOT / "docs").rglob("*.md")
        if path.relative_to(ROOT / "docs").parts[0] != "superpowers"
    ),
]
RUN_FIRST_SCRIPT = [
    ROOT / "docs" / "tasks" / "trace-a-value.md",
    ROOT / "docs" / "tasks" / "add-a-column-name-or-layout.md",
    ROOT / "docs" / "tasks" / "add-an-ags-heading-or-a-pdf-form.md",
]
"""The recipes whose first script is run on the practice workspace."""
PAGES_NOT_YET_WRITTEN: set[str] = set()
"""Pages that the map already links but nobody has written yet, as paths from
the root of the repository. A link to one of them is not a dead link. Whoever
writes one of these pages takes it out of this set."""

# A piece of code in a sentence, between two backticks: `gex index`. A long
# one may go on past one line end, where the line was wrapped.
_CODE = re.compile(r"`([^`\n]+(?:\n[^`\n]+)?)`")
# A link, [words](target): the group is what stands between the round
# brackets, the target and a title if the link has one.
_LINK = re.compile(r"\[[^\]]*\]\(([^)]*)\)")
# The line that defines a reference link: [glossary]: docs/glossary.md
_REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:[ \t]", flags=re.MULTILINE)
# A heading: one to six # at the start of a line, then its words: ## Ids
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", flags=re.MULTILINE)
# A pointer to code: a file of the repository, two colons and a name defined
# in it, geotech_extract/pipeline.py::build_index, or a name inside a class
# of it, geotech_extract/pipeline.py::Layout.record_index. It may stand
# anywhere in a piece of code, and be followed by () or other words.
_POINTER = re.compile(r"([\w./-]+\.py)::([\w.]+)")
# A path of the repository: geotech_extract/cpt/run.py, tests/, docs/README.md.
# It may stand anywhere in a piece of code, but not inside another path.
_REPOSITORY_PATH = re.compile(r"(?<![\w./<>-])(?:geotech_extract|tests|docs)/[\w./-]*")
# An option of gex written alone: --first-build, or --only with its value.
_OPTION = re.compile(r"--[a-z][\w-]*(=\S*)?")
# A placeholder, which stands for one name or value: <workspace>, <NZGD id>.
_PLACEHOLDER = re.compile(r"<[^<>/]+>")
# A function or other name of the read module: read.place_names, read.findings().
_READ_NAME = re.compile(r"read\.(\w+)(?:\(.*\))?")
# A section of config.toml: [source], [parameters.cpt].
_SECTION = re.compile(r"\[([a-z_][a-z0-9_.]*)\]")
# A name as the package writes its names, in lower case with _ and .: a table
# (merged_test), a column (measured_gwl_m, cpt.source_file), a setting
# (max_archived_files, source.root), a file (curated.db) or a word (cpt).
_NAME = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z0-9_]+)*")
# Words in lower case, as the vocabulary of the databases has many of them:
# not given, same sounding in one record, near-identical readings.
_PHRASE = re.compile(r"[a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)+")
# The name of a script that a page gives, in the words before the script:
# "Save this script as `run_query.py`".
_SCRIPT_NAME = re.compile(r"`([\w-]+\.py)`")
_SHELL_LANGUAGES = {"bash", "shell", "sh", "console"}
_SHELL_JOINS = {"|", "||", "&&", ";", "&"}
EXCERPT = "py"
"""The word that marks a fenced block as an excerpt of the code: ```py. A
``python`` block is a script that a reader copies and runs."""
MOST_EXCERPT_LINES = 6
"""The most lines an excerpt of the code may have."""
_A_NAME = re.compile(r"[A-Za-z_]\w*")

NAMES_OF_PYTHON = frozenset(
    {
        # keywords
        "as",
        "class",
        "def",
        "yield",
        # a built-in function, and names in modules of Python's own library
        "help",
        "fcntl.flock",
        "functools.lru_cache",
        "functools.partial",
    }
)
"""The names of Python itself that a guide may write as a piece of code.

The page on changing the code explains them. Each is listed here by hand,
and none is looked up: to look a name up, its module would be imported,
and importing a module runs its code. Add a name here when a guide
explains it.
"""


class Block(NamedTuple):
    """A fenced block of a document."""

    document: Path
    line: int
    """The number of its first line of text, from 1."""
    language: str
    """The word after the opening backticks, such as ``bash``; empty if none."""
    text: str
    """Its lines, without the spaces its fence is indented by."""


def _fenced_blocks(document: Path) -> list[Block]:
    """Give the fenced blocks of a document, in order.

    A fence is a line of three backticks. It may have spaces before it: a
    block inside an item of a list is indented, as the steps of a recipe are.
    """
    blocks = []
    opening = None
    lines: list[str] = []
    for number, line in enumerate(document.read_text().splitlines(), start=1):
        unindented = line.lstrip(" ")
        indent = len(line) - len(unindented)
        if unindented.startswith("```"):
            if opening is None:
                words = unindented[3:].split()
                opening = (number, indent, words[0] if words else "")
                lines = []
            else:
                start, _, language = opening
                blocks.append(
                    Block(document, start + 1, language, "\n".join(lines) + "\n")
                )
                opening = None
        elif opening is not None:
            lines.append(line[min(indent, opening[1]) :])
    return blocks


def _blocks(language: str) -> list:
    """Give the fenced blocks of a language of every document, as test cases."""
    return [
        pytest.param(
            block.document,
            block.line,
            block.text,
            id=f"{block.document.name}:{block.line}",
        )
        for document in DOCUMENTS
        for block in _fenced_blocks(document)
        if block.language == language
    ]


def _name(document: Path) -> str:
    """Give the path of a document from the root of the repository."""
    return document.relative_to(ROOT).as_posix()


def _prose(document: Path) -> str:
    """Give the text of a document with each fenced block made blank.

    The lines of a block stay, as empty lines, so that a line number of the
    prose is still the line number of the file.
    """
    lines = document.read_text().split("\n")
    inside = False
    for number, line in enumerate(lines):
        is_fence = line.lstrip(" ").startswith("```")
        if inside or is_fence:
            lines[number] = ""
        if is_fence:
            inside = not inside
    return "\n".join(lines)


def _line(text: str, position: int) -> int:
    """Give the number of the line, from 1, that holds a position of a text."""
    return text.count("\n", 0, position) + 1


def _code_spans(document: Path) -> list[tuple[int, str]]:
    """Give each piece of code in the sentences of a document, with its line.

    A piece that goes on past a line end is given as one line: the line end
    and the spaces around it become one space.
    """
    prose = _prose(document)
    return [
        (_line(prose, code.start()), " ".join(code.group(1).split()))
        for code in _CODE.finditer(prose)
    ]


def _links(document: Path) -> list[tuple[int, str]]:
    """Give what stands between the round brackets of each link, with its line.

    A link inside a fenced block or inside a piece of code is not a link.
    """
    prose = _CODE.sub(
        lambda code: re.sub(r"[^\n]", " ", code.group()), _prose(document)
    )
    return [
        (_line(prose, link.start()), link.group(1).strip())
        for link in _LINK.finditer(prose)
    ]


def _is_on_the_web(target: str) -> bool:
    """Say whether the target of a link is a web address, not a file here."""
    return target.startswith(("http://", "https://", "mailto:"))


def _anchors(document: Path) -> set[str]:
    """Give the anchor of each heading of a document, as GitHub makes them.

    An anchor is the heading in lower case, without its code marks and
    punctuation, with each space made a hyphen. A second heading of the
    same words gets ``-1`` after it, a third ``-2``, and so on.
    """
    anchors = set()
    for heading in _HEADING.findall(_prose(document)):
        anchor = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        number = 1
        unique = anchor
        while unique in anchors:
            unique = f"{anchor}-{number}"
            number += 1
        anchors.add(unique)
    return anchors


def _names_defined_by(statement: ast.stmt) -> list[str]:
    """Give the names that a statement defines: a def, a class, or an assignment."""
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return [statement.name]
    if isinstance(statement, ast.Assign):
        return [
            target.id for target in statement.targets if isinstance(target, ast.Name)
        ]
    if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        return [statement.target.id]
    return []


def _definition(statements: list[ast.stmt], name: str) -> ast.stmt | None:
    """Find the statement that defines a name, among some statements."""
    for statement in statements:
        if name in _names_defined_by(statement):
            return statement
    return None


def _defining(file: Path, name: str) -> ast.stmt | None:
    """Find the statement of a Python file that defines a name, or None.

    The name is a def, a class or an assignment at the top of the file
    (``build_databases``), or such a name inside a class of the file
    (``Layout.record_index``).
    """
    statements = ast.parse(file.read_text()).body
    found = None
    for part in name.split("."):
        found = _definition(statements, part)
        if found is None:
            return None
        statements = found.body if isinstance(found, ast.ClassDef) else []
    return found


def _defines(file: Path, name: str) -> bool:
    """Say whether a Python file defines a name (see _defining)."""
    return _defining(file, name) is not None


def _command_lines(block: Block) -> list[tuple[int, str]]:
    """Give each command line of a fenced shell block, with its line.

    A line that ends with a backslash goes on in the next line: the two are
    given as one line, at the number of the first.
    """
    found = []
    joined = ""
    for number, line in enumerate(block.text.splitlines(), start=block.line):
        if not joined:
            start = number
        joined += line.removesuffix("\\")
        if not line.endswith("\\"):
            found.append((start, joined.strip()))
            joined = ""
    return found


def _shell_lines(document: Path) -> list[tuple[int, str]]:
    """Give each command line of the fenced shell blocks of a document.

    A shell block is marked ``bash``, ``shell``, ``sh`` or ``console``.
    """
    return [
        found
        for block in _fenced_blocks(document)
        if block.language in _SHELL_LANGUAGES
        for found in _command_lines(block)
    ]


def _gex_words(command: str) -> list[str] | None:
    """Give the words that follow ``gex`` in a command, or None if it runs no ``gex``.

    Before ``gex`` may stand a prompt (``$``), settings of the environment
    (``NZGD_API_KEY=...``) and ``uv run`` with its options; they are passed
    over. The words are those of the shell, without a comment, up to the
    first word that joins another command (``|``, ``&&``, ``;``) or sends
    the output elsewhere (``>``).
    """
    try:
        words = shlex.split(command, comments=True)
    except ValueError:  # a quote that is not closed: not a command
        return None
    if words[:1] == ["$"]:
        words = words[1:]
    while words and re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]):
        words = words[1:]
    if words[:2] == ["uv", "run"]:
        words = words[2:]
        while words and words[0].startswith("-"):
            words = words[1:]
    if words[:1] != ["gex"]:
        return None
    following = []
    for word in words[1:]:
        if word in _SHELL_JOINS or re.match(r"\d*>", word):
            break
        following.append(word)
    return following


def _practice_words(command: str) -> tuple[str, list[str]] | None:
    """Give the module and the words of a practice command, or None if it is not one.

    A practice command runs a module of the tests, such as
    ``python -m tests.synthetic_workspace "$PRACTICE"``, perhaps after
    ``uv run``. The words are those of the shell after the module, without
    a comment, up to the first word that joins another command (``|``,
    ``&&``, ``;``) or sends the output elsewhere (``>``).
    """
    try:
        words = shlex.split(command, comments=True)
    except ValueError:  # a quote that is not closed: not a command
        return None
    if words[:2] == ["uv", "run"]:
        words = words[2:]
    if words[:2] != ["python", "-m"] or len(words) < 3:
        return None
    if not words[2].startswith("tests."):
        return None
    following = []
    for word in words[3:]:
        if word in _SHELL_JOINS or re.match(r"\d*>", word):
            break
        following.append(word)
    return words[2], following


def _problem_with(words: list[str], whole: bool) -> str | None:
    """Parse the words of a ``gex`` command as ``gex`` itself would, and say what is wrong.

    Parameters
    ----------
    words : list of str
        The words after ``gex``.
    whole : bool
        True for a line of a shell block, which a reader copies as it
        stands. False for a command in a sentence, which may leave out an
        argument, such as the workspace: that is not an error there.

    Returns
    -------
    str or None
        What is wrong with the command; None if ``gex`` accepts it.
    """
    words = list(words)
    # get_command gives the command that typer makes of the app, as click,
    # the library under typer, sees it. gex and gex sync are groups
    # (TyperGroup): their .commands maps the name of each command under them
    # to that command. make_context reads the words as the command would,
    # and raises the error gex would print, without running anything.
    command = get_command(app)
    path = ["gex"]
    while isinstance(command, TyperGroup) and words and words[0] in command.commands:
        path.append(words[0])
        command = command.commands[words.pop(0)]
    if isinstance(command, TyperGroup):
        if not words:
            return None  # a group named alone, such as gex sync
        if not words[0].startswith("-"):
            return f"{' '.join(path)} has no command {words[0]!r}"
    try:
        command.make_context(" ".join(path), list(words))  # it takes the words up
    except typer.Exit:
        return None  # --help or --version: the command prints and stops
    except TyperException as error:
        # typer raises MissingParameter, from its own copy of click, when an
        # argument is left out; the class is not public, so it is named here.
        if not whole and type(error).__name__ == "MissingParameter":
            return None
        # A placeholder stands for a value: gex cannot judge it.
        if isinstance(error, typer.BadParameter) and any(map(_is_placeholder, words)):
            return None
        return f"{' '.join(path)}: {error}"
    return None


def _is_placeholder(word: str) -> bool:
    """Say whether a word of a command stands for a value: ``<stage>`` or ``...``."""
    return word == "..." or _PLACEHOLDER.fullmatch(word) is not None


def _options() -> set[str]:
    """Give every long option of every ``gex`` command, with ``--help``."""
    options = {"--help"}
    commands = [get_command(app)]
    while commands:
        command = commands.pop()
        for parameter in command.params:
            options.update(
                option
                for option in (*parameter.opts, *parameter.secondary_opts)
                if option.startswith("--")
            )
        if isinstance(command, TyperGroup):
            commands.extend(command.commands.values())
    return options


def _layout_paths() -> set[str]:
    """Give the paths that the layouts of the package name.

    They are the paths of a workspace (``Workspace`` and ``pipeline.Layout``),
    from the workspace, and those of a source's folder of the sync
    (``SourceLayout``), from that folder and from the folder above it, as
    ``nzgd/state/sync.sqlite``.
    """
    above = Path("/root")
    workspace = Workspace(above / "workspace")
    source = SourceLayout(above / "nzgd")
    paths = set()
    for layout, start in (
        (workspace, workspace.root),
        (Layout(workspace), workspace.root),
        (source, source.root),
        (source, above),
    ):
        for name, member in inspect.getmembers(type(layout)):
            value = getattr(layout, name) if isinstance(member, property) else None
            if (
                isinstance(value, Path)
                and value != start
                and value.is_relative_to(start)
            ):
                paths.add(value.relative_to(start).as_posix())
    return paths


_TOP_FOLDERS = {path.split("/")[0] for path in _layout_paths()}
"""The names a path of a workspace or of the sync's folder begins with:
``results``, ``databases``, ``mirror``, ``state`` and the others."""


@functools.cache
def _strings_of_the_code() -> frozenset[str]:
    """Give every string the code of the package writes, as it stands in the code.

    A docstring is not among them.
    """
    strings = set()
    for file in (ROOT / "geotech_extract").rglob("*.py"):
        tree = ast.parse(file.read_text())
        docstrings = {
            id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)
        }
        strings |= {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        }
    return frozenset(strings)


@functools.cache
def _names_of_the_code() -> frozenset[str]:
    """Give every name the code of the package and of its tests defines.

    A name is that of a function, a method or a class, wherever it stands,
    or one given a value at the top of a file or of a class (a constant,
    or a field such as ``Summary.tests_without_a_depth``).
    """
    names = set()
    for folder in ("geotech_extract", "tests"):
        for file in (ROOT / folder).rglob("*.py"):
            tree = ast.parse(file.read_text())
            bodies = [tree.body] + [
                node.body for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
            ]
            names |= {
                node.name
                for node in ast.walk(tree)
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                )
            }
            for body in bodies:
                for statement in body:
                    targets = (
                        statement.targets
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                        if isinstance(statement, ast.AnnAssign)
                        else []
                    )
                    names |= {
                        target.id for target in targets if isinstance(target, ast.Name)
                    }
    return frozenset(names)


def _import_problems(tree: ast.AST) -> list[str]:
    """Say what a piece of Python imports that is not there.

    A module of the package or of its tests (``geotech_extract.sync.common``,
    ``tests.synthetic_workspace``) is imported, and each name taken from it
    must be in it, or be a module under it. Any other module (``sqlite3``,
    ``pandas``) must be found; it is not imported.
    """
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            wanted = [(alias.name, []) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            wanted = [(node.module, [alias.name for alias in node.names])]
        else:
            continue
        for module, names in wanted:
            if module.split(".")[0] not in ("geotech_extract", "tests"):
                if importlib.util.find_spec(module.split(".")[0]) is None:
                    problems.append(f"no module {module}")
                continue
            try:
                found = importlib.import_module(module)
            except ImportError:
                problems.append(f"no module {module}")
                continue
            for name in names:
                if name == "*" or hasattr(found, name):
                    continue
                try:
                    importlib.import_module(f"{module}.{name}")
                except ImportError:
                    problems.append(f"{module} has no {name}")
    return problems


def _scripts_of(document: Path) -> set[str]:
    """Give the names of the scripts a page tells its reader to save.

    The name is in the paragraph just before a ``python`` block:
    "Save this script as `run_query.py`:", then the script.
    """
    lines = document.read_text().splitlines()
    names = set()
    for block in _fenced_blocks(document):
        if block.language != "python":
            continue
        number = block.line - 3  # the line above the fence, counted from 0
        while number >= 0 and not lines[number].strip():
            number -= 1
        paragraph = []
        while (
            number >= 0
            and lines[number].strip()
            and not lines[number].lstrip().startswith("```")
        ):
            paragraph.append(lines[number])
            number -= 1
        names |= set(_SCRIPT_NAME.findall(" ".join(paragraph)))
    return names


def _is_a_run_name(name: str) -> bool:
    """Say whether a name is that of a run of the sync, such as 20261209T224704Z-2.

    It is one if ``sync.model.run_name`` makes it of a time and a number.
    """
    stamp, _, number = name.rpartition("-")
    try:
        began = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return False
    started_at = began.strftime("%Y-%m-%dT%H:%M:%SZ")
    return number.isdigit() and model.run_name(started_at, int(number)) == name


def _texts(value: object) -> list[str]:
    """Give the strings in a value of a setting, which may be a list of lists."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]
    return []


def _settings(table: dict, dotted: str, names: set[str], sections: set[str]) -> None:
    """Add the names of a table of settings: each key, alone and dotted, and each text.

    The table and each table inside it are added to the sections, as
    ``parameters.cpt``.
    """
    sections.add(dotted)
    for key, value in table.items():
        names |= {key, f"{dotted}.{key}"}
        if isinstance(value, dict):
            _settings(value, f"{dotted}.{key}", names, sections)
        else:
            names |= set(_texts(value))


def _kind(code: str) -> str:
    """Say what a piece of code is, by its form alone.

    Returns
    -------
    str
        ``command`` (it runs gex), ``option`` (it begins --), ``repository``
        (a pointer, or a path of the repository), ``read`` (read.<name>),
        ``section`` ([source]), ``import`` (import sqlite3, from x import
        y), ``path`` (it holds a / and begins with a folder of a workspace or
        of the sync's folder, or with a placeholder), ``name`` (as _NAME),
        ``phrase`` (as _PHRASE), or ``text``: anything else, such as a word
        with capitals, a number or a label as a file writes it, which is not
        checked. A command of another program, such as uv run python, has the
        form of a phrase: write it without backticks, or in a fenced shell
        block.
    """
    if _gex_words(code) is not None:
        return "command"
    if code.startswith("--"):
        return "option"
    if "::" in code or _REPOSITORY_PATH.search(code):
        return "repository"
    if _READ_NAME.fullmatch(code):
        return "read"
    if _SECTION.fullmatch(code):
        return "section"
    if code.startswith(("import ", "from ")):
        return "import"
    unnamed = _PLACEHOLDER.sub("x", code)
    first = code.split("/")[0]
    if (
        "/" in unnamed
        and " " not in unnamed
        and (first in _TOP_FOLDERS or _PLACEHOLDER.fullmatch(first))
    ):
        return "path"
    if _NAME.fullmatch(code):
        return "name"
    if _PHRASE.fullmatch(code):
        return "phrase"
    return "text"


def _pattern(path: str) -> re.Pattern:
    """Make a pattern of a path of a guide: a placeholder matches any one name."""
    parts = _PLACEHOLDER.split(path)
    return re.compile("[^/]+".join(re.escape(part) for part in parts))


def _is_a_known_path(path: str, known: set[str]) -> bool:
    """Say whether a path of a guide is one the practice build or a layout has.

    A placeholder, such as ``<run>``, stands for any one name. A path that
    begins with a placeholder (``<root>/nzgd/mirror``) is also tried
    without it. Below a known folder, the names may all be placeholders
    (``mirror/<NZGD id>/<file>``), and the last one may be the name of a
    file that the code writes (``state/runs/<run>/report.txt``). The name
    of a run, such as ``20261209T224704Z-2``, stands for ``<run>``.
    """
    names = [
        "<run>" if _is_a_run_name(name) else name
        for name in path.rstrip("/").split("/")
    ]
    tries = [names, names[1:]] if _PLACEHOLDER.fullmatch(names[0]) else [names]
    for parts in tries:
        for cut in range(len(parts), 0, -1):
            head = _pattern("/".join(parts[:cut]))
            if not any(head.fullmatch(other) for other in known):
                continue
            tail = parts[cut:]
            last = _PLACEHOLDER.sub("", tail[-1]) if tail else ""
            if all(_PLACEHOLDER.fullmatch(name) for name in tail[:-1]) and (
                not tail
                or _PLACEHOLDER.fullmatch(tail[-1])
                or last in _strings_of_the_code()
            ):
                return True
    return False


def _unknown(
    kind: str, code: str, practice: SimpleNamespace, scripts: set[str]
) -> str | None:
    """Say what is wrong with a name of a guide, if it is not one the package has.

    ``scripts`` are the names of the scripts that the page tells its reader
    to save (see _scripts_of): they are names too, on that page.
    """
    if kind == "import":
        try:
            problems = _import_problems(ast.parse(code))
        except SyntaxError:
            return "it is not a line of Python: write it without backticks"
        return "; ".join(problems) or None
    if kind == "read":
        name = code.removeprefix("read.").partition("(")[0]
        return None if hasattr(read, name) else f"read has no {name}"
    if kind == "section":
        known = code[1:-1] in practice.sections
        return None if known else "it is not a section of config.toml"
    if kind == "path":
        known = _is_a_known_path(code, practice.paths)
        return (
            None if known else "it is not a path of a workspace or of the sync's folder"
        )
    # A name that ends with _ is the beginning of names: model_ of model_gwl_...
    begins = code.endswith("_") and any(
        name.startswith(code) for name in practice.names
    )
    if (
        kind == "name"
        and code not in practice.names | scripts
        and not begins
        and code not in NAMES_OF_PYTHON
    ):
        return (
            "no table, column, word of the vocabulary, file, column of a result"
            " file, setting, name or string of the code, or script of the page"
            " has this name: fix the name, or write it without backticks"
        )
    in_the_code = any(code in string for string in _strings_of_the_code())
    if kind == "phrase" and code not in practice.names and not in_the_code:
        return (
            "these words are not a word of the vocabulary, nor words of a setting"
            " or of the code: fix them, or write them without backticks"
        )
    return None


@pytest.fixture(scope="module")
def practice(
    practice_built: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    """Give every name that the practice build, the settings and the code have.

    The practice workspace of the guides, built once for the session, is
    copied, and ``gex vs30`` and ``gex combine --with-vs30`` run on the
    copy, so that the files of the session stay as they are and the
    databases of Vs30 are read too.

    Returns
    -------
    SimpleNamespace
        ``names``: every table and view, column (alone and as
        ``table.column``), word of the vocabulary, file and folder, column
        of a result file, setting (its key, alone and dotted, and its text)
        and string of the code. ``vocabulary``: the words of the
        vocabulary. ``sections``: the sections of ``config.toml``.
        ``paths``: the paths of the practice workspace, and those the
        layouts name.
    """
    workspace = tmp_path_factory.mktemp("practice") / "workspace"
    shutil.copytree(practice_built.workspace.root, workspace)
    for arguments in (["vs30"], ["combine", "--with-vs30"]):
        command = [arguments[0], str(workspace), *arguments[1:]]
        result = CliRunner().invoke(app, command)
        assert result.exit_code == 0, result.output
    names: set[str] = set(_strings_of_the_code()) | _names_of_the_code()
    vocabulary: set[str] = set()
    for database in sorted((workspace / "databases").glob("*.db")):
        con = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            for (table,) in con.execute(
                "select name from sqlite_master where type in ('table', 'view')"
            ):
                names.add(table)
                for column in con.execute(f"pragma table_info('{table}')"):
                    names |= {column[1], f"{table}.{column[1]}"}
            vocabulary |= {
                word for (word,) in con.execute("select word from vocabulary")
            }
        finally:
            con.close()
    names |= vocabulary
    paths = {path.relative_to(workspace).as_posix() for path in workspace.rglob("*")}
    paths |= _layout_paths()
    names |= {path.split("/")[-1] for path in paths}
    for table in (*workspace.rglob("*.csv"), *workspace.rglob("*.csv.gz")):
        names |= set(pd.read_csv(table, nrows=0).columns)
    for traces in workspace.rglob("*.parquet"):
        names |= set(pd.read_parquet(traces).columns)
    for statement in (workspace / "results" / "statements").glob("*.json"):
        names |= set(json.loads(statement.read_text()))
    sections: set[str] = set()
    defaults = ROOT / "geotech_extract" / "resources" / "defaults.toml"
    _settings(
        tomllib.loads(defaults.read_text())["parameters"], "parameters", names, sections
    )
    own = tomllib.loads((workspace / "config.toml").read_text())
    for table in ("source", "context"):
        _settings(own[table], table, names, sections)
    source_keys = {"name", *config._SOURCE_KEYS}
    names |= source_keys | {f"source.{key}" for key in source_keys}
    names |= {
        *config._SYNC_LIMITS,
        *(f"source.sync.{key}" for key in config._SYNC_LIMITS),
    }
    sections.add("source.sync")
    return SimpleNamespace(
        names=names, vocabulary=vocabulary, sections=sections, paths=paths
    )


def test_the_documents_show_queries() -> None:
    assert NOTE.exists()
    shown = [str(block.values[0].name) for block in _blocks("sql")]
    assert shown.count(NOTE.name) >= 6
    assert shown.count("README.md") >= 2


def _open_the_practice_build(practice_built: SimpleNamespace) -> sqlite3.Connection:
    """Open the curated database of the practice build, with its site context."""
    layout = Layout(practice_built.workspace)
    return read.open_database(layout.curated_db, layout.site_context_db)


@pytest.mark.parametrize(("document", "line", "sql"), _blocks("sql"))
def test_an_sql_example_runs(
    practice_built: SimpleNamespace, document: Path, line: int, sql: str
) -> None:
    """Each query runs on the practice build, the curated database with its site context.

    A query whose next block is a ``text`` block, the result that the page
    shows, gives at least one row there.
    """
    con = _open_the_practice_build(practice_built)
    try:
        rows = con.execute(sql).fetchall()
    except sqlite3.Error as error:
        pytest.fail(f"{document.name}, line {line}: {error}")
    finally:
        con.close()
    blocks = _fenced_blocks(document)
    (number,) = [n for n, block in enumerate(blocks) if block.line == line]
    shows_a_result = number + 1 < len(blocks) and blocks[number + 1].language == "text"
    assert rows or not shows_a_result, (
        f"{document.name}, line {line}: the page shows a result, but the query"
        " gives no row on the practice build"
    )


@pytest.mark.parametrize(("document", "line", "code"), _blocks("python"))
def test_a_python_example_names_what_the_read_module_has(
    document: Path, line: int, code: str
) -> None:
    for name in re.findall(r"\bread\.(\w+)\(", code):
        assert hasattr(read, name), f"{document.name}, line {line}: read.{name}"


@pytest.mark.parametrize(("document", "line", "code"), _blocks("python"))
def test_a_python_block_compiles(document: Path, line: int, code: str) -> None:
    """A script of a guide is Python, as a reader would copy it. It is not run."""
    try:
        compile(code, "<python block>", "exec")
    except SyntaxError as error:
        pytest.fail(
            f"{_name(document)}, line {line + (error.lineno or 1) - 1}: {error.msg}"
        )


@pytest.mark.parametrize(("document", "line", "code"), _blocks("python"))
def test_a_python_block_imports_what_is_there(
    document: Path, line: int, code: str
) -> None:
    """Each module and name a script of a guide imports exists (see _import_problems)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        pytest.skip("it does not compile: the test of compiling says why")
    problems = _import_problems(tree)
    assert not problems, f"{_name(document)}, line {line}: " + "; ".join(problems)


def test_the_note_names_no_command_or_table_that_is_not_there(
    practice_built: SimpleNamespace,
) -> None:
    """A table named in the SQL of the documents is a table of the practice build."""
    con = _open_the_practice_build(practice_built)
    try:
        tables = {
            name
            for schema in ("main", "context")
            for (name,) in con.execute(
                f"select name from {schema}.sqlite_master"
                " where type in ('table', 'view')"
            )
        }
    finally:
        con.close()
    for block in _blocks("sql"):
        document, line, sql = block.values
        for name in re.findall(r"\b(?:FROM|JOIN)\s+(\w+)", str(sql)):
            assert name in tables, f"{document.name}, line {line}: {name}"


def test_a_pointer_to_code_names_something_that_exists() -> None:
    """A pointer `path/to/file.py::name` names a file and a name defined in it."""
    problems = []
    for document in DOCUMENTS:
        for line, code in _code_spans(document):
            for path, name in _POINTER.findall(code):
                where = f"{_name(document)}, line {line}: {code}"
                if not (ROOT / path).is_file():
                    problems.append(f"{where}: there is no file {path}")
                elif not _defines(ROOT / path, name):
                    problems.append(f"{where}: {path} defines no {name}")
    assert not problems, "\n".join(problems)


def _pointer_above(block: Block) -> tuple[str, str] | None:
    """Give the pointer nearest above a fenced block, in the same section.

    The lines above the block's fence are read upward, up to the heading of
    their section; the fenced blocks among them are passed over.

    Returns
    -------
    tuple[str, str] or None
        The file and the name of the pointer; None if there is none.
    """
    lines = _prose(block.document).split("\n")
    above: list[str] = []
    for line in reversed(lines[: block.line - 2]):  # the lines above the fence
        if _HEADING.match(line):
            break
        above.insert(0, line)
    found = _POINTER.findall(" ".join(above))
    return found[-1] if found else None


def _excerpt_problem(block: Block) -> str | None:
    """Say what is wrong with an excerpt of the code, if anything.

    An excerpt has at most MOST_EXCERPT_LINES lines, and a name of the code
    in one of them at least: a block that is empty, or only a bracket, shows
    nothing. The pointer nearest above it, in its section, names a
    definition of a file (a function, a class or a name given a value), and
    the excerpt's lines stand in that definition, its decorators included,
    together and as they are. A class holds its methods, so the pointer may
    name the class above the lines of one of its methods. Only the indent of
    the lines may differ: an excerpt of a method can begin at the left.
    """
    pointer = _pointer_above(block)
    if pointer is None:
        return "no pointer `path/to/file.py::name` stands above it in its section"
    path, name = pointer
    file = ROOT / path
    definition = _defining(file, name) if file.is_file() else None
    if definition is None:
        return f"{path}::{name} is not a definition of a file"
    shown = block.text.rstrip("\n").split("\n")
    if len(shown) > MOST_EXCERPT_LINES:
        return f"it has {len(shown)} lines, more than {MOST_EXCERPT_LINES}"
    if not any(_A_NAME.search(line) for line in shown):
        return "no line of it holds a name of the code: it shows nothing"
    decorators = getattr(definition, "decorator_list", [])
    first = min([definition.lineno, *(node.lineno for node in decorators)])
    lines = file.read_text().split("\n")[first - 1 : definition.end_lineno]
    wanted = textwrap.dedent("\n".join(shown))
    for start in range(len(lines) - len(shown) + 1):
        if textwrap.dedent("\n".join(lines[start : start + len(shown)])) == wanted:
            return None
    return f"its lines do not stand together, as they are, in {path}::{name}"


def test_an_excerpt_of_the_code_is_in_the_definition_it_points_to() -> None:
    """A ``py`` block is an excerpt of the code, held to the file (see _excerpt_problem).

    An excerpt may be a part of a function, so it is not compiled, as a
    ``python`` block is.
    """
    problems = []
    for document in DOCUMENTS:
        for block in _fenced_blocks(document):
            if block.language != EXCERPT:
                continue
            problem = _excerpt_problem(block)
            if problem is not None:
                problems.append(f"{_name(document)}, line {block.line}: {problem}")
    assert not problems, "\n".join(problems)


COLUMN_RECIPE = ROOT / "docs" / "tasks" / "add-a-column-name-or-layout.md"
# A line of the table of reasons of the column recipe: the words of a reason,
# then the function that gives it.
_REASON_ROW = re.compile(r"^\| `([^`]+)` \| `([^`]+\.py)::(\w+)` \|$", re.MULTILINE)
# The files of the CPT stage whose code writes the reasons that it stores,
# for a sheet, a file or a record that gave no trace.
_REASON_FILES = ("tables.py", "trace.py", "grids.py", "record.py")
# The other files of the CPT stage: they write no such reason. (The
# supplemental files read the reason why a sounding ended, a stored value.)
_FILES_WITHOUT_REASONS = (
    "__init__.py",
    "depth_scale.py",
    "names.py",
    "run.py",
    "supplemental.py",
    "supplemental_choice.py",
    "supplemental_labels.py",
    "supplemental_record.py",
    "supplemental_words.py",
)


def _texts_named_in(function: ast.AST, module: object) -> list[str]:
    """Give the constants of a module, of text or of texts, that a function names.

    ``NO_NAMES`` is one text; ``_NO_FILES`` is a category with its words.
    """
    texts = []
    for node in ast.walk(function):
        if not isinstance(node, ast.Name):
            continue
        value = getattr(module, node.id, None)
        if isinstance(value, str):
            texts.append(value)
        elif isinstance(value, tuple) and all(isinstance(item, str) for item in value):
            texts.extend(value)
    return texts


def _texts_of(file: Path, function: ast.FunctionDef) -> list[str]:
    """Give the texts in which a function may write the words of a reason.

    The text of its code, the constants of text that it names, and the same
    of each function that it calls by name: ``other_columns`` writes the
    reason that ``in_the_units_its_values_bear_out`` gives.
    """
    module = importlib.import_module(
        file.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
    )
    texts = [
        ast.get_source_segment(file.read_text(), function) or "",
        *_texts_named_in(function, module),
    ]
    for node in ast.walk(function):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        called = getattr(module, node.func.id, None)
        if inspect.isfunction(called):
            source = textwrap.dedent(inspect.getsource(called))
            texts.append(source)
            texts.extend(_texts_named_in(ast.parse(source), inspect.getmodule(called)))
    return texts


def test_the_words_of_each_reason_of_the_column_recipe_are_in_its_function() -> None:
    """Each line of the table of reasons, in Where this page ends, holds.

    The words that the page gives for a reason stand in the function that
    the page names: in the text of its code (as the fixed part of an
    f-string), in a constant of text that the function uses (``NO_NAMES``),
    or in a function that it calls.
    """
    rows = _REASON_ROW.findall(COLUMN_RECIPE.read_text())
    assert len(rows) >= 10, "the table of reasons of the column recipe is not found"
    problems = []
    for words, path, name in rows:
        file = ROOT / path
        found = _defining(file, name)
        if not isinstance(found, ast.FunctionDef):
            problems.append(f"{path}::{name}: no such function")
            continue
        if not any(words in text for text in _texts_of(file, found)):
            problems.append(f"{path}::{name}: {words!r} is not in its code")
    assert not problems, "\n".join(problems)


def _returns_text(function: ast.FunctionDef) -> bool:
    """Say whether a function may return a text, by the type it is marked to return.

    ``str``, ``str | None`` and ``Trace | str`` are; ``tuple[str, str]`` is not.
    """
    members: list[ast.expr] = []
    waiting = [] if function.returns is None else [function.returns]
    while waiting:
        node = waiting.pop()
        if isinstance(node, ast.BinOp):
            waiting += [node.left, node.right]
        else:
            members.append(node)
    return any(
        isinstance(member, ast.Name) and member.id == "str" for member in members
    )


def _ways_of_writing(
    expression: ast.expr, function: ast.FunctionDef, module: object
) -> list[list[str]]:
    """Give the fixed parts of each text that an expression of a function may be.

    Each item is one way of making the text: the parts that the code writes
    out (a text, the fixed parts of an f-string, a constant of text of the
    module, a text joined to another with +). A name is followed to each
    value that the function gives it, but not to a value made from the name
    itself. What cannot be followed has no part.
    """
    if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
        return [[expression.value]]
    if isinstance(expression, ast.JoinedStr):
        parts = [
            part.value for part in expression.values if isinstance(part, ast.Constant)
        ]
        return [[str(part) for part in parts]]
    if isinstance(expression, ast.Name):
        value = getattr(module, expression.id, None)
        if isinstance(value, str):
            return [[value]]
        given = [
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == expression.id
                for target in node.targets
            )
            and not any(
                isinstance(used, ast.Name) and used.id == expression.id
                for used in ast.walk(node.value)
            )
        ]
        ways = [
            way for value in given for way in _ways_of_writing(value, function, module)
        ]
        return ways or [[]]
    if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Add):
        return [
            left + right
            for left in _ways_of_writing(expression.left, function, module)
            for right in _ways_of_writing(expression.right, function, module)
        ]
    if isinstance(expression, ast.BoolOp):
        return [
            way
            for value in expression.values
            for way in _ways_of_writing(value, function, module)
        ]
    if (
        isinstance(expression, ast.Call)
        and isinstance(expression.func, ast.Attribute)
        and expression.func.attr == "format"
    ):
        return _ways_of_writing(expression.func.value, function, module)
    return [[]]


def _reasons_written_in_the_cpt_stage() -> list[tuple[str, list[str]]]:
    """Give each reason that the code of the CPT stage writes out, with its function.

    The function is given by its whole path, as a line of the table gives it.
    A reason is taken where the code gives one: a constant that holds a
    category of a failure with its words (``_NO_FILES``), named by the
    function that gives it, the first value of ``NoTable``, the words of
    ``NotReadError``, a value given as ``reason=``, and what a function marked
    to return a text returns. Each reason is given as the fixed parts of its
    text. A reason with no letter in its fixed parts, such as the words of an
    error that a reader raised, is left out: the page says where those come
    from.
    """
    found = []
    for file_name in _REASON_FILES:
        path = ROOT / "geotech_extract" / "cpt" / file_name
        module = importlib.import_module(f"geotech_extract.cpt.{path.stem}")
        tree = ast.parse(path.read_text())
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            where = f"{path.relative_to(ROOT).as_posix()}::{function.name}"
            for name in ast.walk(function):
                if not isinstance(name, ast.Name):
                    continue
                value = getattr(module, name.id, None)
                if (
                    isinstance(value, tuple)
                    and len(value) == 2
                    and all(isinstance(item, str) for item in value)
                    and re.fullmatch(r"[a-z_]+", value[0])
                ):
                    found.append((where, [value[1]]))
            given: list[ast.expr] = []
            if _returns_text(function):
                given += [
                    node.value
                    for node in ast.walk(function)
                    if isinstance(node, ast.Return) and node.value is not None
                ]
            for call in ast.walk(function):
                if not isinstance(call, ast.Call):
                    continue
                called = ast.unparse(call.func)
                if called == "NoTable" and call.args:
                    given.append(call.args[0])
                if called == "NotReadError" and len(call.args) > 1:
                    given.append(call.args[1])
                given += [word.value for word in call.keywords if word.arg == "reason"]
            for expression in given:
                for parts in _ways_of_writing(expression, function, module):
                    if any(re.search("[a-z]", part) for part in parts):
                        found.append((where, parts))
    return found


def test_the_table_of_reasons_of_the_column_recipe_holds_every_reason() -> None:
    """Each reason that the code of the CPT stage writes out has a line of the table.

    A line holds the reason if its words stand in one fixed part of the
    reason's text. A reason added to the code without a line makes this
    test fail.
    """
    rows = _REASON_ROW.findall(COLUMN_RECIPE.read_text())
    written = _reasons_written_in_the_cpt_stage()
    assert len(written) >= 15, "the reasons of the code are not found"
    missing = sorted(
        {
            f"{where}: {' ... '.join(parts)!r}"
            for where, parts in written
            if not any(words in part for words, _, _ in rows for part in parts)
        }
    )
    assert not missing, (
        "add a line | `<words of the reason>` | "
        "`geotech_extract/cpt/<file>::<function>` | to the table of reasons in "
        "docs/tasks/add-a-column-name-or-layout.md (section Where this page "
        "ends) for:\n" + "\n".join(missing)
    )


def test_each_file_of_the_cpt_stage_is_looked_at_for_reasons() -> None:
    """Each Python file of geotech_extract/cpt/ is named in one of two lists.

    ``_REASON_FILES`` (the test above reads their reasons) or
    ``_FILES_WITHOUT_REASONS``: so a new file is not passed over.
    """
    files = {path.name for path in (ROOT / "geotech_extract" / "cpt").glob("*.py")}
    listed = set(_REASON_FILES) | set(_FILES_WITHOUT_REASONS)
    assert files <= listed, (
        f"put each of {sorted(files - listed)} in a list of tests/test_docs.py: "
        "in _REASON_FILES if its code writes a reason why a sheet, a file or a "
        "record gave no trace, else in _FILES_WITHOUT_REASONS"
    )
    assert listed <= files, (
        f"take {sorted(listed - files)} out of _REASON_FILES or "
        "_FILES_WITHOUT_REASONS in tests/test_docs.py: no such file is in "
        "geotech_extract/cpt/"
    )


def test_changing_the_code_shows_excerpts_of_the_code() -> None:
    """The page on changing the code shows the Python it explains, from the code."""
    blocks = _fenced_blocks(CHANGING_THE_CODE) if CHANGING_THE_CODE.exists() else []
    assert sum(block.language == EXCERPT for block in blocks) >= 15


def test_claude_md_only_brings_in_agents_md() -> None:
    """CLAUDE.md is the one line that brings AGENTS.md in, and AGENTS.md is there.

    Claude Code reads CLAUDE.md; every other assistant reads AGENTS.md. A
    rule written in CLAUDE.md would reach one assistant only.
    """
    assert (ROOT / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert (ROOT / "AGENTS.md").is_file()


def test_a_path_named_in_a_guide_exists() -> None:
    """A path under geotech_extract/, tests/ or docs/ in a piece of code exists."""
    problems = []
    for document in DOCUMENTS:
        for line, code in _code_spans(document):
            for path in _REPOSITORY_PATH.findall(code):
                if path in PAGES_NOT_YET_WRITTEN:
                    continue
                if not (ROOT / path).exists():
                    problems.append(f"{_name(document)}, line {line}: no {path}")
    assert not problems, "\n".join(problems)


def test_a_link_between_guides_leads_somewhere() -> None:
    """A link names a file that is there, and its #anchor a heading of that file.

    A link with a title, [words](target "title"), and a reference link,
    [words][label] with its line [label]: target, are refused: write each
    link as [words](target), so that its target is checked here.
    """
    problems = []
    for document in DOCUMENTS:
        prose = _prose(document)
        for reference in _REFERENCE.finditer(prose):
            problems.append(
                f"{_name(document)}, line {_line(prose, reference.start())}:"
                " a reference link: write the link as [words](target)"
            )
        for line, target in _links(document):
            where = f"{_name(document)}, line {line}: ({target})"
            if _is_on_the_web(target):
                continue
            if re.search(r"\s", target):
                problems.append(
                    f"{where}: a link with a title or a space: write (target) alone"
                )
                continue
            path, _, anchor = target.partition("#")
            linked = (document.parent / path).resolve() if path else document
            if not linked.exists():
                if _name(linked) not in PAGES_NOT_YET_WRITTEN:
                    problems.append(f"{where}: there is no {_name(linked)}")
            elif anchor and linked.suffix != ".md":
                problems.append(
                    f"{where}: an anchor into a file that is not a document"
                )
            elif anchor and anchor not in _anchors(linked):
                problems.append(f"{where}: {_name(linked)} has no heading #{anchor}")
    for page in sorted(PAGES_NOT_YET_WRITTEN):
        if (ROOT / page).exists():
            problems.append(f"{page} is written: take it out of PAGES_NOT_YET_WRITTEN")
    assert not problems, "\n".join(problems)


def test_a_gex_command_of_a_guide_is_known() -> None:
    """A gex command names a command of gex and only its options.

    A command is a line of a fenced shell block, or a piece of code in a
    sentence that begins ``gex``. An option written alone in a piece of
    code, such as ``--first-build``, is an option of some command of gex.
    """
    options = _options()
    problems = []
    for document in DOCUMENTS:
        commands = [(line, text, True) for line, text in _shell_lines(document)]
        commands += [(line, code, False) for line, code in _code_spans(document)]
        for line, text, whole in commands:
            words = _gex_words(text)
            first = text.split()[0] if text.split() else ""
            if words is not None:
                problem = _problem_with(words, whole)
            elif not whole and _OPTION.fullmatch(first):
                option = first.partition("=")[0]
                problem = None if option in options else "no command of gex has it"
            else:
                problem = None
            if problem is not None:
                problems.append(
                    f"{_name(document)}, line {line}: {text}\n    {problem}"
                )
    assert not problems, "\n".join(problems)


def test_the_readme_names_the_newest_release_of_the_changelog() -> None:
    """The install line and "Status" of the README name the CHANGELOG's newest release.

    A reader installs the release that the README's first lines name. So a
    release that changes the heading of the CHANGELOG and forgets the README
    would send every reader to the release before.
    """
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = re.findall(
        r"^## (\d+\.\d+\.\d+) \(\d{4}-\d{2}-\d{2}\)$", changelog, re.MULTILINE
    )
    assert releases, (
        "the CHANGELOG has no heading of a release, such as ## 1.0.0 (2026-12-16)"
    )
    newest = releases[0]
    assert re.search(r"^## Unreleased$", changelog, re.MULTILINE), (
        "the heading Unreleased is gone"
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert (
        f'pip install "git+https://github.com/ucgmsim/geotech_extract@v{newest}"'
        in readme
    )
    status = readme.split("\n## Status\n", 1)[1].split("\n## ", 1)[0]
    assert f"Version {newest}," in status


def test_every_gex_command_and_option_is_in_the_readme() -> None:
    """Each command of gex, and each of its long options but --help, is in the README.

    The rule of the repository says that a new option goes into the README:
    this holds it. A command is found as ``gex <its words>``, and an option
    as itself, anywhere in the README. A hidden command is passed over.
    """
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    missing = []
    commands = [([], get_command(app))]
    while commands:
        words, command = commands.pop()
        if command.hidden:
            continue
        name = " ".join(["gex", *words])
        if words and not re.search(rf"{re.escape(name)}(?![\w-])", readme):
            missing.append(name)
        for parameter in command.params:
            for option in (*parameter.opts, *parameter.secondary_opts):
                if option == "--help" or not option.startswith("--"):
                    continue
                if not re.search(rf"(?<![\w-]){re.escape(option)}(?![\w-])", readme):
                    missing.append(f"{name} {option}")
        if isinstance(command, TyperGroup):
            commands.extend(
                ([*words, word], each) for word, each in command.commands.items()
            )
    assert not missing, "not in README.md: " + ", ".join(sorted(missing))


def test_the_generic_words_of_the_readme_are_those_of_the_code() -> None:
    """The README lists the generic words of the names of sheets one by one.

    The list stands in "What curation decides", as one piece of code after
    the words ``(`GENERIC_WORDS` of `geotech_extract/curate/ties.py`) are``.
    It must hold each word of ``GENERIC_WORDS`` once, and no other word: a
    word added to the code and not to the README, or the other way round,
    fails here.
    """
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    listed = re.search(
        r"\(`GENERIC_WORDS` of `geotech_extract/curate/ties\.py`\) are `([^`]+)`",
        readme,
    )
    assert listed is not None, "README.md no longer lists the generic words"
    words = listed.group(1).split()
    assert len(words) == len(set(words)), "README.md lists a generic word twice"
    assert set(words) == set(ties.GENERIC_WORDS), (
        "README.md and geotech_extract/curate/ties.py::GENERIC_WORDS differ: only in"
        f" the README {sorted(set(words) - ties.GENERIC_WORDS)}, only in the code"
        f" {sorted(ties.GENERIC_WORDS - set(words))}"
    )


def test_a_practice_command_of_a_guide_is_known() -> None:
    """A practice command names a module of the tests, and that module takes its words.

    A practice command is a line of a fenced shell block that begins
    ``python -m tests.`` or ``uv run python -m tests.``, such as the command
    that makes the practice workspace. Its module must import, and the
    module's ``parser()`` must accept the words after the module, as
    ``argparse`` reads them when the command runs.
    """
    problems = []
    for document in DOCUMENTS:
        for line, command in _shell_lines(document):
            found = _practice_words(command)
            if found is None:
                continue
            name, words = found
            where = f"{_name(document)}, line {line}: {command}"
            try:
                module = importlib.import_module(name)
            except ImportError as error:
                problems.append(f"{where}\n    {error}")
                continue
            if not hasattr(module, "parser"):
                problems.append(f"{where}\n    {name} has no parser()")
                continue
            try:
                module.parser().parse_args(words)
            except SystemExit as stop:  # argparse refuses words so
                if stop.code:
                    problems.append(f"{where}\n    {name} refuses these words")
    assert not problems, "\n".join(problems)


RUN_RECIPE = ROOT / "docs" / "tasks" / "run-a-sync-and-a-build.md"
RECOVER_RECIPE = ROOT / "docs" / "tasks" / "recover-a-stopped-sync.md"
PRACTISE_THE_SYNC = {RUN_RECIPE: "Practise the sync", RECOVER_RECIPE: "Practise first"}
"""The section of each recipe of the sync that practises it on a practice sync."""


def _section(document: Path, heading: str) -> tuple[int, int]:
    """Give the lines of one section of a page: from its heading to the next.

    The section ends before the next heading of its level or above, or at
    the end of the page; it holds the sections under it.

    Returns
    -------
    tuple of int
        The number of the line of its heading, and of the line after its
        end, from 1.
    """
    lines = _prose(document).split("\n")
    start = level = None
    for number, line in enumerate(lines, start=1):
        found = re.match(r"(#{1,6})[ \t]+(.+?)[ \t#]*$", line)
        if found is None:
            continue
        if start is None and found.group(2) == heading:
            start, level = number, len(found.group(1))
        elif start is not None and level is not None and len(found.group(1)) <= level:
            return start, number
    assert start is not None, f"{_name(document)} has no heading {heading}"
    return start, len(lines) + 1


def _section_blocks(document: Path, heading: str) -> list[Block]:
    """Give the fenced blocks of one section of a page (see ``_section``)."""
    start, end = _section(document, heading)
    return [block for block in _fenced_blocks(document) if start < block.line < end]


@pytest.mark.parametrize(
    ("recipe", "heading"),
    PRACTISE_THE_SYNC.items(),
    ids=lambda found: found.name if isinstance(found, Path) else found,
)
def test_a_recipe_of_the_sync_practises_it_with_the_practice_command(
    recipe: Path, heading: str
) -> None:
    """Each recipe of the sync shows how to make a practice sync, and how to run it.

    Its section on practice has a line ``python -m tests.sync.practice
    make`` and a line ``python -m tests.sync.practice run``; the module
    takes their words (``test_a_practice_command_of_a_guide_is_known``).
    The page on a stopped sync names every state that the command makes.
    """
    blocks = _section_blocks(recipe, heading)
    commands = [
        found
        for block in blocks
        if block.language in _SHELL_LANGUAGES
        for _, command in _command_lines(block)
        if (found := _practice_words(command)) is not None
    ]
    assert {
        words[0] for module, words in commands if module == "tests.sync.practice"
    } == {
        "make",
        "run",
    }
    if recipe == RECOVER_RECIPE:
        start, end = _section(recipe, heading)
        prose = "\n".join(_prose(recipe).split("\n")[start - 1 : end - 1])
        named = set(re.findall(r"`([a-z-]+)`", prose))
        assert set(PRACTICE_STATES) <= named


NEVER_COPY_OR_DELETE_THE_MARKER = (
    "Never delete the file practice-folder.txt, and never copy it into another"
    " folder: it is the only thing that keeps gex sync from asking NZGD for this"
    " folder, and a copy makes another folder look like one for practice."
)
"""What the pages say of the marker of a practice data folder."""


@pytest.mark.parametrize(
    "page",
    [RUN_RECIPE, RECOVER_RECIPE, ROOT / "docs" / "glossary.md"],
    ids=lambda page: page.name,
)
def test_a_page_says_never_to_copy_or_delete_the_marker_and_why(page: Path) -> None:
    assert NEVER_COPY_OR_DELETE_THE_MARKER in " ".join(_prose(page).split())


def _line_pattern(shown: str) -> re.Pattern:
    """Give the pattern of a line that a page shows: ``...`` in it stands for any text."""
    return re.compile(
        ".*".join(re.escape(part) for part in shown.rstrip().split("..."))
    )


def _not_printed(shown: str, printed: str) -> list[str]:
    """Give each line of a shown block that is not a whole line of what was printed.

    A line of the block must match a line of the printed text from its
    start to its end, so that a line cut short is not taken for it. ``...``
    stands for any text inside the line. Spaces at the end of a line are
    not compared.
    """
    lines = [line.rstrip() for line in printed.splitlines()]
    return [
        line
        for line in shown.splitlines()
        if not any(_line_pattern(line).fullmatch(other) for other in lines)
    ]


def _printed_together(shown: str, printed: str) -> bool:
    """Say whether the lines of a shown block are whole lines of what was printed, together.

    As ``_not_printed``, and the lines follow each other in the printed
    text, in the order of the block.
    """
    patterns = [_line_pattern(line) for line in shown.rstrip("\n").split("\n")]
    lines = [line.rstrip() for line in printed.splitlines()]
    return any(
        all(
            pattern.fullmatch(line)
            for pattern, line in zip(patterns, lines[start:], strict=False)
        )
        for start in range(len(lines) - len(patterns) + 1)
    )


@pytest.mark.parametrize("recipe", RUN_FIRST_SCRIPT, ids=lambda recipe: recipe.name)
def test_the_first_script_of_a_recipe_prints_what_the_page_shows(
    recipe: Path, practice_built: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first script of a recipe runs on the practice workspace, as the page shows.

    The script names its workspace ``my-workspace``: the practice
    workspace, built as docs/getting-started.md builds it, takes that
    place. The first ``text`` block after the script is what the page says
    it prints. Its lines must be whole lines of what it printed, together
    and in order (see ``_printed_together``).
    """
    blocks = _fenced_blocks(recipe)
    first = next(
        number for number, block in enumerate(blocks) if block.language == "python"
    )
    shown = next(block for block in blocks[first + 1 :] if block.language == "text")
    root = str(practice_built.workspace.root)
    script = blocks[first].text.replace("my-workspace", root)
    exec(compile(script, str(recipe), "exec"), {})  # noqa: S102
    printed = capsys.readouterr().out
    assert _printed_together(shown.text, printed), (
        f"{_name(recipe)}, line {shown.line}: the script printed\n{printed}"
    )


def test_a_name_of_a_guide_is_one_the_package_has(practice: SimpleNamespace) -> None:
    """A table, column, word, setting, path or read.<name> in a piece of code exists.

    Which pieces of code are names is told by their form alone (see _kind).
    The note on the old database names the tables and columns of that
    database, which are gone: its names and words are not checked.
    """
    problems = []
    for document in DOCUMENTS:
        scripts = _scripts_of(document)
        for line, code in _code_spans(document):
            kind = _kind(code)
            if document == NOTE and kind in ("name", "phrase"):
                continue
            problem = _unknown(kind, code, practice, scripts)
            if problem is not None:
                problems.append(f"{_name(document)}, line {line}: `{code}`: {problem}")
    assert not problems, "\n".join(problems)


def test_every_guide_is_reached_from_the_map() -> None:
    """docs/README.md, the map, links every other document."""
    assert MAP.exists(), "there is no map of the guides, docs/README.md"
    linked = {
        (MAP.parent / target.partition("#")[0]).resolve()
        for _, target in _links(MAP)
        if not _is_on_the_web(target)
    }
    missing = [
        _name(document)
        for document in DOCUMENTS
        if document != MAP and document.resolve() not in linked
    ]
    assert not missing, f"the map links none of: {', '.join(missing)}"


def test_the_bot_guide_calls_only_functions_that_upload_has() -> None:
    """Each ``upload.<name>`` in a code block of the bot's guide is a function of the module."""
    from geotech_extract.bot import upload

    names = {
        name
        for block in _fenced_blocks(ROOT / "docs" / "the-bot.md")
        for name in re.findall(r"\bupload\.(\w+)\(", block.text)
    }
    assert names, "the guide shows no call of upload"
    for name in sorted(names):
        assert inspect.isfunction(getattr(upload, name, None)), f"upload.{name}"
