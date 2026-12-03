"""The pieces of SQLite that the steps share."""

import sqlite3
from pathlib import Path

import pytest

from geotech_extract.sql import connect_read_only, placeholders, read_only_uri


def _a_database(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute("create table t (x)")
    connection.execute("insert into t values (1)")
    connection.commit()
    connection.close()
    return path


def test_the_uri_is_of_the_real_path_and_read_only(tmp_path: Path) -> None:
    real = _a_database(tmp_path / "a b.db")
    link = tmp_path / "link.db"
    link.symlink_to(real)

    assert read_only_uri(link) == f"{real.resolve().as_uri()}?mode=ro"
    assert read_only_uri(link).endswith("/a%20b.db?mode=ro")


def test_a_database_opened_read_only_is_read_and_not_written(tmp_path: Path) -> None:
    path = _a_database(tmp_path / "a.db")

    connection = connect_read_only(path)
    try:
        assert connection.execute("select x from t").fetchall() == [(1,)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("insert into t values (2)")
    finally:
        connection.close()


def test_a_database_that_is_not_there_is_not_made(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        connect_read_only(tmp_path / "nowhere.db")

    assert list(tmp_path.iterdir()) == []


def test_a_database_held_by_a_writer_is_waited_for_as_long_as_asked(
    tmp_path: Path,
) -> None:
    path = _a_database(tmp_path / "a.db")
    writer = sqlite3.connect(path)
    writer.execute("pragma locking_mode = exclusive")
    writer.execute("begin exclusive")
    try:
        connection = connect_read_only(path, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                connection.execute("select x from t").fetchall()
        finally:
            connection.close()
    finally:
        writer.rollback()
        writer.close()


@pytest.mark.parametrize(
    ("values", "marks"),
    [((), ""), ((7,), "?"), ([1, 2, 3], "?, ?, ?"), (("a", "b"), "?, ?")],
)
def test_a_statement_has_one_placeholder_for_each_value(
    values: tuple | list, marks: str
) -> None:
    assert placeholders(values) == marks
