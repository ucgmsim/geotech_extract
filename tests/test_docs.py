"""What the documents show a reader runs on the databases of a build."""

import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from geotech_extract import read

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

ROOT = Path(__file__).parent.parent
NOTE = ROOT / "docs" / "migrating-from-the-old-shape.md"
DOCUMENTS = [ROOT / "README.md", NOTE]
_BLOCK = re.compile(r"^```(\w+)\n(.*?)^```", flags=re.DOTALL | re.MULTILINE)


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
