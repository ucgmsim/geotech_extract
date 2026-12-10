"""What the documents show a reader, checked against the package and a build.

The documents are the README, the note on the old database and every guide
in ``docs/`` (the folder ``docs/superpowers/`` is not among them). A guide
names commands, options, files, functions and other pages. The code is
renamed and split over time, and a guide that names what is gone misleads
its reader. The tests here check, in every document:

- each query of an ``sql`` block runs on the practice build, and names only
  its tables; each ``read.<name>(`` of a ``python`` block is in ``read``;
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
- the map, ``docs/README.md``, links every other document.
"""

import ast
import re
import shlex
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest
import typer
from typer.core import TyperGroup
from typer.exceptions import TyperException
from typer.main import get_command

from geotech_extract import read
from geotech_extract.cli import app

# The practice build runs the context step, whose libraries warn of threads.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

ROOT = Path(__file__).resolve().parent.parent
NOTE = ROOT / "docs" / "migrating-from-the-old-shape.md"
MAP = ROOT / "docs" / "README.md"
DOCUMENTS = [
    ROOT / "README.md",
    *sorted(
        path
        for path in (ROOT / "docs").rglob("*.md")
        if path.relative_to(ROOT / "docs").parts[0] != "superpowers"
    ),
]
PAGES_NOT_YET_WRITTEN = {
    "docs/tasks/trace-a-value.md",
    "docs/tasks/add-a-column-name-or-layout.md",
    "docs/tasks/run-a-sync-and-a-build.md",
    "docs/tasks/recover-a-stopped-sync.md",
    "docs/tasks/adapt-to-an-api-change.md",
    "docs/changing-the-code.md",
}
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
_SHELL_LANGUAGES = {"bash", "shell", "sh", "console"}
_SHELL_JOINS = {"|", "||", "&&", ";", "&"}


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


def _defines(file: Path, name: str) -> bool:
    """Say whether a Python file defines a name.

    The name is a def, a class or an assignment at the top of the file
    (``build_databases``), or such a name inside a class of the file
    (``Layout.record_index``).
    """
    statements = ast.parse(file.read_text()).body
    for part in name.split("."):
        found = _definition(statements, part)
        if found is None:
            return False
        statements = found.body if isinstance(found, ast.ClassDef) else []
    return True


def _shell_lines(document: Path) -> list[tuple[int, str]]:
    """Give each line of the fenced shell blocks of a document, with its line.

    A shell block is marked ``bash``, ``shell``, ``sh`` or ``console``. A line
    that ends with a backslash goes on in the next line: the two are given as
    one line, at the number of the first.
    """
    found = []
    for block in _fenced_blocks(document):
        if block.language not in _SHELL_LANGUAGES:
            continue
        joined = ""
        for number, line in enumerate(block.text.splitlines(), start=block.line):
            if not joined:
                start = number
            joined += line.removesuffix("\\")
            if not line.endswith("\\"):
                found.append((start, joined.strip()))
                joined = ""
    return found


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


def test_the_documents_show_queries() -> None:
    assert NOTE.exists()
    shown = [str(block.values[0].name) for block in _blocks("sql")]
    assert shown.count(NOTE.name) >= 6
    assert shown.count("README.md") >= 2


@pytest.mark.parametrize(("document", "line", "sql"), _blocks("sql"))
def test_an_sql_example_runs(
    built: SimpleNamespace, document: Path, line: int, sql: str
) -> None:
    """Each query runs on the curated database with the site context attached."""
    con = read.open_database(built.curated, built.site_context)
    try:
        con.execute(sql).fetchall()
    except sqlite3.Error as error:
        pytest.fail(f"{document.name}, line {line}: {error}")
    finally:
        con.close()


@pytest.mark.parametrize(("document", "line", "code"), _blocks("python"))
def test_a_python_example_names_what_the_read_module_has(
    document: Path, line: int, code: str
) -> None:
    for name in re.findall(r"\bread\.(\w+)\(", code):
        assert hasattr(read, name), f"{document.name}, line {line}: read.{name}"


def test_the_note_names_no_command_or_table_that_is_not_there(
    built: SimpleNamespace,
) -> None:
    """A table named in the SQL of the documents is a table of the build."""
    con = read.open_database(built.curated, built.site_context)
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
