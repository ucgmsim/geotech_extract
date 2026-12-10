"""What the documents show a reader, checked against the package and a build.

The documents are the README, the note on the old database and every guide
in ``docs/`` (the folder ``docs/superpowers/`` is not among them). A guide
names commands, options, files, functions and other pages. The code is
renamed and split over time, and a guide that names what is gone misleads
its reader. So each name a guide gives is checked here, and a guide that
falls behind the code fails a test.
"""

import ast
import re
import shlex
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.core import TyperGroup
from typer.exceptions import TyperException
from typer.main import get_command

from geotech_extract import read
from geotech_extract.cli import app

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
    "docs/glossary.md",
    "docs/how-it-works.md",
}
"""Pages that the map already links but nobody has written yet, as paths from
the root of the repository. A link to one of them is not a dead link. Whoever
writes one of these pages takes it out of this set."""

_BLOCK = re.compile(r"^```(\w+)\n(.*?)^```", flags=re.DOTALL | re.MULTILINE)
_ANY_BLOCK = re.compile(r"^```[^\n]*\n.*?^```", flags=re.DOTALL | re.MULTILINE)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", flags=re.MULTILINE)
_POINTER = re.compile(r"([\w./-]+\.py)::([\w.]+)")
_PATH = re.compile(r"(?:geotech_extract|tests|docs)/[\w./-]*")
_SHELL_JOINS = {"|", "||", "&&", ";", "&"}


def _blocks(language: str) -> list:
    """Give the fenced blocks of a language of every document, each with its line."""
    found = []
    for document in DOCUMENTS:
        text = document.read_text() if document.exists() else ""
        for block in _BLOCK.finditer(text):
            if block.group(1) == language:
                line = text.count("\n", 0, block.start()) + 2
                found.append(
                    pytest.param(
                        document, line, block.group(2), id=f"{document.name}:{line}"
                    )
                )
    return found


def _name(document: Path) -> str:
    """Give the path of a document from the root of the repository."""
    return document.relative_to(ROOT).as_posix()


def _prose(document: Path) -> str:
    """Give the text of a document with each fenced block made blank.

    The lines of a block stay, as empty lines, so that a line number of the
    prose is still the line number of the file.
    """
    text = document.read_text()
    return _ANY_BLOCK.sub(lambda block: "\n" * block.group().count("\n"), text)


def _line(text: str, position: int) -> int:
    """Give the number of the line, from 1, that holds a position of a text."""
    return text.count("\n", 0, position) + 1


def _inline_code(document: Path) -> list[tuple[int, str]]:
    """Give each piece of inline code (`like this`) of a document, with its line."""
    prose = _prose(document)
    return [
        (_line(prose, code.start()), code.group(1))
        for code in _INLINE_CODE.finditer(prose)
    ]


def _links(document: Path) -> list[tuple[int, str]]:
    """Give the target of each link of a document, with its line.

    A link inside a fenced block or inside inline code is not a link.
    """
    prose = _INLINE_CODE.sub(lambda code: " " * len(code.group()), _prose(document))
    return [
        (_line(prose, link.start()), link.group(1)) for link in _LINK.finditer(prose)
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


def _gex_lines() -> list[tuple[Path, int, str]]:
    """Give each line of a fenced bash block that runs ``gex``, with its document and line.

    A line that ends with a backslash goes on in the next line: the two are
    given as one line.
    """
    found = []
    for document in DOCUMENTS:
        text = document.read_text()
        for block in _BLOCK.finditer(text):
            if block.group(1) != "bash":
                continue
            first = _line(text, block.start()) + 1
            joined = ""
            for number, line in enumerate(block.group(2).splitlines(), start=first):
                if not joined:
                    start = number
                joined += line.removesuffix("\\")
                if line.endswith("\\"):
                    continue
                if joined.strip().startswith("gex "):
                    found.append((document, start, joined.strip()))
                joined = ""
    return found


def _problem_with(line: str) -> str | None:
    """Parse one line of ``gex`` as the command itself would, and say what is wrong.

    The words are those of the shell, without a comment, up to the first
    word that joins another command (``|``, ``&&``, ``;``) or sends the
    output elsewhere (``>``).

    Returns
    -------
    str or None
        What is wrong with the line; None if ``gex`` accepts it.
    """
    words = []
    for word in shlex.split(line, comments=True)[1:]:
        if word in _SHELL_JOINS or re.match(r"\d*>", word):
            break
        words.append(word)
    command = get_command(app)
    path = ["gex"]
    while isinstance(command, TyperGroup) and words:
        if words[0] not in command.commands:
            break
        path.append(words[0])
        command = command.commands[words.pop(0)]
    if isinstance(command, TyperGroup) and words and words[0][0] != "-":
        return f"{' '.join(path)} has no command {words[0]!r}"
    try:
        command.make_context(" ".join(path), words)
    except typer.Exit:
        return None  # --help or --version: the command prints and stops
    except TyperException as error:
        return f"{' '.join(path)}: {error}"
    return None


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
        for line, code in _inline_code(document):
            pointer = _POINTER.fullmatch(code)
            if pointer is None:
                continue
            path, name = pointer.groups()
            where = f"{_name(document)}, line {line}: {code}"
            if not (ROOT / path).is_file():
                problems.append(f"{where}: there is no file {path}")
            elif not _defines(ROOT / path, name):
                problems.append(f"{where}: {path} defines no {name}")
    assert not problems, "\n".join(problems)


def test_a_path_named_in_a_guide_exists() -> None:
    """Inline code that is a path under geotech_extract/, tests/ or docs/ exists."""
    problems = []
    for document in DOCUMENTS:
        for line, code in _inline_code(document):
            path = code.split("::")[0]
            if not _PATH.fullmatch(path) or path in PAGES_NOT_YET_WRITTEN:
                continue
            if not (ROOT / path).exists():
                problems.append(f"{_name(document)}, line {line}: no {path}")
    assert not problems, "\n".join(problems)


def test_a_link_between_guides_leads_somewhere() -> None:
    """A link names a file that is there, and its #anchor a heading of that file."""
    problems = []
    for document in DOCUMENTS:
        for line, target in _links(document):
            if _is_on_the_web(target):
                continue
            where = f"{_name(document)}, line {line}: ({target})"
            path, _, anchor = target.partition("#")
            linked = (document.parent / path).resolve() if path else document
            if not linked.exists():
                if _name(linked) not in PAGES_NOT_YET_WRITTEN:
                    problems.append(f"{where}: there is no {_name(linked)}")
            elif anchor and anchor not in _anchors(linked):
                problems.append(f"{where}: {_name(linked)} has no heading #{anchor}")
    for page in sorted(PAGES_NOT_YET_WRITTEN):
        if (ROOT / page).exists():
            problems.append(f"{page} is written: take it out of PAGES_NOT_YET_WRITTEN")
    assert not problems, "\n".join(problems)


def test_a_gex_command_of_a_guide_is_known() -> None:
    """A line of a bash block that runs gex names a command and only its options."""
    problems = []
    for document, line, command in _gex_lines():
        problem = _problem_with(command)
        if problem is not None:
            problems.append(f"{_name(document)}, line {line}: {command}\n    {problem}")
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
