"""Make a database of the declared shape, and check that one holds to it.

The SQL is written from the tables declared in
:mod:`geotech_extract.db.shape`; the copy of it that ships with the package
(``resources/schema.sql``) is there to be read, and a test keeps it equal to
what is written here. Nothing in the SQL is newer than ``WITHOUT ROWID``
tables, so that any SQLite of the last ten years opens a database.

A file of another shape, such as the Vs30 estimates of the optional step
(:mod:`geotech_extract.vs30.shape`), is made in the same way from tables,
words, a version and roles of its own (:func:`create_shaped`); the shape of
the released databases is not changed by it.

Where it sits in a run: each command that makes a database makes it empty
with :func:`create` (``gex build-db`` in ``assemble.build`` and
``site_context.build``, ``gex curate`` in ``curate/write.py``,
``gex combine``) or :func:`create_shaped` (``gex vs30``, and
``gex combine --with-vs30``), writes it through :func:`open_new`, and
checks it with :func:`shape_faults` before it takes its place. The modules
of ``db/`` write their rows with :func:`insert_sql`. Each command that
reads a database first checks what it is with :func:`require` or
:func:`identity`: curation, ``gex combine``, the summary, the Vs30 step and
:mod:`geotech_extract.read`. ``gex build-db`` and ``gex restore-registry``
read only the copy of the registry in ``as_extracted.db``, without this
check.

When you would change it: when the shape changes the database itself (a
table or a column: a name, a type, one added or taken away): raise
``SCHEMA_VERSION``, and read docs/changing-the-code.md ("A table or a
column of the databases").

Be careful: ``tests/db/test_schema.py`` keeps ``resources/schema.sql``
equal to :func:`statements`, joined by blank lines: write it again after a
change of the shape. The same file holds that no statement uses a feature
newer than ``WITHOUT ROWID``. A database of another ``SCHEMA_VERSION`` is
refused by :func:`require` and by :mod:`geotech_extract.read`, in the words
of :func:`of_another_version`; the file of the Vs30 estimates has a version
of its own.
"""

import json
import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract.db import shape
from geotech_extract.sql import connect_read_only, placeholders

SCHEMA_VERSION = 3
"""The version of the shape. The databases of the shape before the redesign
carried no version; they count as 1. Version 2 had no dilatometer test and
did not say what kind of file gave a velocity profile."""

ROLES = (shape.AS_EXTRACTED, shape.CURATED, shape.SITE_CONTEXT, shape.COMBINED)
"""The databases a build makes, and the one that combines them."""


def of_another_version(path: Path, found: int) -> str:
    """Say that a database is of another version of the shape, and what to do.

    Parameters
    ----------
    path : Path
        The database.
    found : int
        The version of the shape it was made with.

    Returns
    -------
    str
        The refusal: this version of the package reads and writes one
        version of the shape. A database of another is read with the
        version of the package that made it or with SQL, or built again.
    """
    return (
        f"{path} was made with schema version {found}; this version of gex "
        f"reads and writes schema version {SCHEMA_VERSION}. Read it with the "
        "version of gex that made it (git_commit in its table build_info) or "
        "with SQL, or build it again with this one"
    )


_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_ABSOLUTE_PATH = re.compile(r"^(/|~|[A-Za-z]:[\\/]|\\\\)")


@dataclass(frozen=True)
class BuildInfo:
    """What a database says about how it was built.

    Attributes
    ----------
    build_id : str
        The id of the build, shared by the databases of one build.
    package_version : str
        The version of the package that built it.
    git_commit : str
        The commit of the package that built it.
    built_at : str
        When it was built, in UTC (``YYYY-MM-DDTHH:MM:SSZ``).
    catalog : str
        The catalog of records the build is based on: its file name and
        SHA-256, never its path.
    settings : str
        The settings of the build as JSON. No value of it may be an
        absolute path.
    """

    build_id: str
    package_version: str
    git_commit: str
    built_at: str
    catalog: str
    settings: str


def _literal(text: str) -> str:
    """Write text as a literal of SQL.

    Parameters
    ----------
    text : str
        The text.

    Returns
    -------
    str
        The text in single quotes, its own quotes doubled.
    """
    return "'" + text.replace("'", "''") + "'"


_DIGIT = "[0-9]"
_DAY = f"{_DIGIT * 4}-{_DIGIT * 2}-{_DIGIT * 2}"
_FORMS = {
    "day": _DAY,
    "time": f"{_DAY}T{_DIGIT * 2}:{_DIGIT * 2}:{_DIGIT * 2}Z",
}
"""The pattern (of GLOB) that a column of each form holds."""


def _column_sql(column: shape.Column) -> str:
    """Write the SQL of a column.

    Parameters
    ----------
    column : Column
        The column as it is declared.

    Returns
    -------
    str
        Its name, its type, and the check that it holds its declared type,
        one of its words, its form and, where it may be empty, nothing.
    """
    stored = column.type.lower()
    holds = f"typeof({column.name}) = '{stored}'"
    if column.type == "TEXT":
        holds += f" AND length({column.name}) > 0"
    if column.words:
        words = ", ".join(_literal(word) for word in column.words)
        holds += f" AND {column.name} IN ({words})"
    if column.form:
        holds += f" AND {column.name} GLOB {_literal(_FORMS[column.form])}"
    if column.id_of:
        first = shape.ID_RANGES[column.id_of]
        holds += f" AND {column.name} BETWEEN {first} AND {first + shape.ID_SPAN - 1}"
    if column.nullable:
        return f"{column.name} {column.type} CHECK ({column.name} IS NULL OR ({holds}))"
    return f"{column.name} {column.type} NOT NULL CHECK ({holds})"


def _table_sql(table: shape.Table) -> str:
    """Write the SQL that makes a table.

    Parameters
    ----------
    table : Table
        The table as it is declared.

    Returns
    -------
    str
        The statement, with the description of the table as a comment
        above it.
    """
    lines = [_column_sql(column) for column in table.columns]
    lines.extend(f"CHECK ({condition})" for condition in table.conditions)
    lines.append(f"PRIMARY KEY ({', '.join(table.key)})")
    lines.extend(f"UNIQUE ({', '.join(columns)})" for columns in table.unique)
    lines.extend(
        f"FOREIGN KEY ({column}) REFERENCES {other} ({other_column})"
        for column, other, other_column in table.references
    )
    body = ",\n".join(f"    {line}" for line in lines)
    ending = " WITHOUT ROWID" if table.without_rowid else ""
    return f"-- {table.description}\nCREATE TABLE {table.name} (\n{body}\n){ending};"


def model_values_view_sql() -> str:
    """Write the view that puts the values of the models side by side.

    A database that has the site context has it; so does a file of another
    shape that has the site context in it (:func:`create_shaped`), such as
    the combined database with the Vs30 estimates.

    Returns
    -------
    str
        The statement of the view ``record_model_values``: a row for each
        record that has a value, and a column for each model.
    """
    columns = ",\n".join(
        f"    max(CASE WHEN model = {_literal(model.name)} THEN value END)"
        f" AS {model.name}"
        for model in shape.MODELS
    )
    return (
        "-- The value of every model at each record, one column for each model.\n"
        f"CREATE VIEW {shape.MODEL_VALUES_VIEW} AS\nSELECT\n    record_id,\n"
        f"{columns}\nFROM record_model_value\nGROUP BY record_id;"
    )


def _views_of(role: str) -> tuple[str, ...]:
    """Give the views of a database of a released role.

    Parameters
    ----------
    role : str
        One of ``ROLES``.

    Returns
    -------
    tuple[str, ...]
        The statement of the view of the models' values for a database that
        has the site context; none for another.
    """
    return (
        (model_values_view_sql(),)
        if role in (shape.SITE_CONTEXT, shape.COMBINED)
        else ()
    )


def _statements_of(tables: Sequence[shape.Table], views: Sequence[str]) -> list[str]:
    """Write the SQL that makes tables, their indexes and views.

    Parameters
    ----------
    tables : Sequence[shape.Table]
        The tables, in an order in which each comes after those it names.
    views : Sequence[str]
        The statements of the views, made after the tables.

    Returns
    -------
    list[str]
        One statement for each table, in the order given, each followed by
        the statements of its indexes; then the views.
    """
    made = []
    for table in tables:
        made.append(_table_sql(table))
        made.extend(
            f"CREATE INDEX {table.name}_by_{'_and_'.join(index)}"
            f" ON {table.name} ({', '.join(index)});"
            for index in table.indexes
        )
    made.extend(views)
    return made


def statements(role: str = shape.COMBINED) -> list[str]:
    """Write the SQL that makes the tables and indexes of a database.

    Parameters
    ----------
    role : str, optional
        The role of the database; every table (a combined database) if
        not given.

    Returns
    -------
    list[str]
        One statement for each table of the role, in an order in which
        each table comes after those it names, each followed by the
        statements of its indexes; then, for a database that has the site
        context, the view of the models' values.
    """
    return _statements_of(shape.tables_of(role), _views_of(role))


def insert_sql(table: str, columns: Sequence[str] | None = None) -> str:
    """Write the statement that puts a row into a table of the shape.

    Parameters
    ----------
    table : str
        The name of a table of ``shape.TABLES``.
    columns : Sequence[str] or None, optional
        The columns that are given, in the order of the values; every
        column of the table, in the order it declares them, if None.

    Returns
    -------
    str
        ``INSERT INTO <table> (<columns>) VALUES (?, ...)``, with one
        placeholder for each column.

    Raises
    ------
    KeyError
        If the shape has no table of the name.
    """
    names = (
        [column.name for column in shape.table(table).columns]
        if columns is None
        else list(columns)
    )
    return f"INSERT INTO {table} ({', '.join(names)}) VALUES ({placeholders(names)})"


def _absolute_path_in(value: object) -> str | None:
    """Find an absolute path among the values of settings.

    Parameters
    ----------
    value : object
        A value of the settings, or a table or list of them.

    Returns
    -------
    str or None
        The first text that is an absolute path; None if there is none.
    """
    if isinstance(value, str):
        return value if _ABSOLUTE_PATH.match(value) else None
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _absolute_path_in(item)
            if found is not None:
                return found
    return None


def _refuse_an_unknown_role(role: str, roles: Collection[str]) -> None:
    """Refuse a role that a database of a shape cannot have.

    Parameters
    ----------
    role : str
        The role of the database.
    roles : Collection[str]
        The roles of the shape.

    Raises
    ------
    ValueError
        If the role is not one of ``roles``.
    """
    if role not in roles:
        raise ValueError(
            f"unknown role {role!r} of a database; expected one of {', '.join(roles)}"
        )


def _refuse_a_bad_build(role: str, build: BuildInfo, roles: Collection[str]) -> None:
    """Check what a database is to say about its build.

    Parameters
    ----------
    role : str
        The role of the database.
    build : BuildInfo
        What it is to say about how it was built.
    roles : Collection[str]
        The roles of its shape.

    Raises
    ------
    ValueError
        If the role is not one of ``roles``, the time of building is not
        written in UTC, or the settings are not JSON or hold an absolute
        path.
    """
    _refuse_an_unknown_role(role, roles)
    if not _UTC.fullmatch(build.built_at):
        raise ValueError(
            f"the time of building {build.built_at!r} is not a time in UTC "
            "written YYYY-MM-DDTHH:MM:SSZ"
        )
    try:
        settings = json.loads(build.settings)
    except json.JSONDecodeError as error:
        raise ValueError(f"the settings of the build are not JSON: {error}") from error
    path = _absolute_path_in(settings)
    if path is not None:
        raise ValueError(
            "the settings of the build hold an absolute path, which a database "
            f"must not: {path!r}"
        )


def create(path: Path, role: str, build: BuildInfo) -> None:
    """Make an empty database that describes itself.

    Every table and index of the role is made, and three tables are filled: what the
    database is and how it was built (``build_info``), what every column
    holds (``data_dictionary``) and what every word of a closed set means
    (``vocabulary``). It is :func:`create_shaped` with the released shape:
    the tables of the role, ``shape.WORDS``, ``SCHEMA_VERSION``, ``ROLES``
    and, for a database that has the site context, the view of the models'
    values.

    Parameters
    ----------
    path : Path
        Where to make the database. No file may be there.
    role : str
        Which of the databases of a build it is, from ``ROLES``.
    build : BuildInfo
        What it says about how it was built.

    Raises
    ------
    ValueError
        If the role is not one of ``ROLES``, the time of building is not
        written in UTC, or the settings are not JSON or hold an absolute
        path. Nothing is made.
    FileExistsError
        If a file is at ``path``.
    """
    _refuse_an_unknown_role(role, ROLES)
    create_shaped(
        path,
        role,
        build,
        tables=shape.tables_of(role),
        words=shape.WORDS,
        version=SCHEMA_VERSION,
        roles=ROLES,
        views=_views_of(role),
    )


def create_shaped(
    path: Path,
    role: str,
    build: BuildInfo,
    *,
    tables: Sequence[shape.Table],
    words: Mapping[tuple[str, str, str], str],
    version: int,
    roles: Collection[str],
    views: Sequence[str] = (),
) -> None:
    """Make an empty database of a given shape that describes itself.

    Every table, index and view given is made, and three tables are filled:
    what the database is and how it was built (``build_info``), what every
    column of the tables holds (``data_dictionary``) and what every word of
    a closed set of the tables means (``vocabulary``).

    Parameters
    ----------
    path : Path
        Where to make the database. No file may be there.
    role : str
        Which database of the shape it is, from ``roles``.
    build : BuildInfo
        What it says about how it was built.
    tables : Sequence[shape.Table]
        The tables, in an order in which each comes after those it names;
        among them ``build_info``, ``data_dictionary`` and ``vocabulary``.
    words : Mapping[tuple[str, str, str], str]
        The meaning of each word of a closed set, by table, column and word;
        those of a table that is not given are passed over.
    version : int
        The version of the shape, which ``build_info`` gives.
    roles : Collection[str]
        The roles a database of the shape may have.
    views : Sequence[str], optional
        The statements of the views, made after the tables.

    Raises
    ------
    ValueError
        If the role is not one of ``roles``, the time of building is not
        written in UTC, or the settings are not JSON or hold an absolute
        path. Nothing is made.
    FileExistsError
        If a file is at ``path``.
    """
    _refuse_a_bad_build(role, build, roles)
    if path.exists():
        raise FileExistsError(f"a file is already at {path}")
    connection = sqlite3.connect(path)
    try:
        with connection:
            for statement in _statements_of(tables, views):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO build_info (build_id, role, schema_version,"
                " package_version, git_commit, built_at, catalog, settings)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    build.build_id,
                    role,
                    version,
                    build.package_version,
                    build.git_commit,
                    build.built_at,
                    build.catalog,
                    build.settings,
                ),
            )
            connection.executemany(
                "INSERT INTO data_dictionary (table_name, column_name,"
                " declared_type, unit, description) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        table.name,
                        column.name,
                        column.type,
                        column.unit or None,
                        column.description,
                    )
                    for table in tables
                    for column in table.columns
                ],
            )
            made = {table.name for table in tables}
            connection.executemany(
                "INSERT INTO vocabulary (table_name, column_name, word, meaning)"
                " VALUES (?, ?, ?, ?)",
                [(*key, meaning) for key, meaning in words.items() if key[0] in made],
            )
    except BaseException:
        connection.close()
        path.unlink(missing_ok=True)
        raise
    connection.close()


class IdentityError(ValueError):
    """Raised when a file does not say what database of this package it is."""


@dataclass(frozen=True)
class Identity:
    """What a database says it is.

    Attributes
    ----------
    role : str
        Which of the databases of a build it is, from ``ROLES``.
    schema_version : int
        The version of the shape it was made with.
    build_id : str
        The id of its build, shared by the databases of one build.
    """

    role: str
    schema_version: int
    build_id: str


def _holds_tables(connection: sqlite3.Connection) -> bool:
    """Tell whether a file that has no ``build_info`` is a database with tables.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the file.

    Returns
    -------
    bool
        True where it is an SQLite database that holds a table; False for
        an empty one and for a file that is no database.
    """
    try:
        found = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1"
        ).fetchone()
    except sqlite3.DatabaseError:
        return False
    return found is not None


def identity(path: Path) -> Identity:
    """Read what a database says it is.

    Parameters
    ----------
    path : Path
        The file. It is opened read-only.

    Returns
    -------
    Identity
        Its role, the version of its shape and the id of its build.

    Raises
    ------
    IdentityError
        If the file is not there, is not a database, or is not one made
        by this package (it has no ``build_info`` with one row). Of a
        database with tables and no ``build_info`` it says that the old
        layout, which the releases up to v0.9.0 were, is one such, and how
        that is read.
    """
    if not path.is_file():
        raise IdentityError(f"there is no file {path}")
    connection = connect_read_only(path)
    try:
        rows = connection.execute(
            "SELECT role, schema_version, build_id FROM build_info"
        ).fetchall()
    except sqlite3.DatabaseError as error:
        if _holds_tables(connection):
            raise IdentityError(
                f"{path} is a database without build_info, which every database "
                "of the layout this version reads holds: this version does not "
                "read it. A database of the old layout, the one file of the "
                "releases up to v0.9.0, is such a database: it is read with SQL, "
                "as any SQLite database, and docs/migrating-from-the-old-shape.md "
                "says where each of its tables went in the databases of this "
                "version"
            ) from error
        raise IdentityError(f"{path} is not a database made by gex: {error}") from error
    finally:
        connection.close()
    if len(rows) != 1:
        raise IdentityError(
            f"{path} is not a database made by gex: it says {len(rows)} times what "
            "it is"
        )
    return Identity(*rows[0])


def require(
    path: Path, role: str, *, needed_for: str, error: type[Exception]
) -> Identity:
    """Check that a file is the database of a role, made with this shape.

    Parameters
    ----------
    path : Path
        The file.
    role : str
        The role it must have.
    needed_for : str
        What the database of that role is needed for, which ends the
        refusal of a database of another role (``"curation is made of the
        as_extracted database"``).
    error : type[Exception]
        The class of the caller's refusals.

    Returns
    -------
    Identity
        What the database says it is.

    Raises
    ------
    Exception
        Of the class ``error``: if the file is no database of this package
        (caused by the :class:`IdentityError` that says so), is the
        database of another role, or was made with another version of the
        shape.
    """
    try:
        found = identity(path)
    except IdentityError as refusal:
        raise error(str(refusal)) from refusal
    if found.role != role:
        raise error(f"{path} is the {found.role} database of a build; {needed_for}")
    if found.schema_version != SCHEMA_VERSION:
        raise error(of_another_version(path, found.schema_version))
    return found


def read_build_info(path: Path) -> BuildInfo:
    """Read what a database says about how it was built.

    Parameters
    ----------
    path : Path
        A database of this package. It is opened read-only.

    Returns
    -------
    BuildInfo
        The row of its ``build_info``.

    Raises
    ------
    ValueError
        If ``build_info`` has not one row.
    """
    connection = connect_read_only(path)
    try:
        (build,) = connection.execute(
            "SELECT build_id, package_version, git_commit, built_at, catalog,"
            " settings FROM build_info"
        ).fetchall()
    finally:
        connection.close()
    return BuildInfo(*build)


def type_faults(
    connection: sqlite3.Connection, tables: Sequence[shape.Table] | None = None
) -> list[tuple[str, str, str, int]]:
    """Find the columns of a database that hold another type than declared.

    A database made by :func:`create` cannot have any: its tables refuse
    them. This is the check for a database that was written to in another
    way, and the proof at the end of a build that none slipped in.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    tables : Sequence[shape.Table] or None, optional
        The declared tables to check it by; every table of the released
        shape (``shape.TABLES``) if None.

    Returns
    -------
    list[tuple[str, str, str, int]]
        For each fault the table, the column, the type that is stored
        (``null`` in a column that may not be empty) and the number of rows
        that hold it, in the order of the declared tables and columns. Empty
        if every column holds its declared type. A declared table or column
        that the database does not have is passed over.
    """
    present = {
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    faults = []
    for table in shape.TABLES if tables is None else tables:
        if table.name not in present:
            continue
        columns = {
            row[1] for row in connection.execute(f"PRAGMA table_info({table.name})")
        }
        for column in table.columns:
            if column.name not in columns:
                continue
            allowed = {column.type.lower()}
            if column.nullable:
                allowed.add("null")
            faults.extend(
                (table.name, column.name, stored, rows)
                for stored, rows in connection.execute(
                    f"SELECT typeof({column.name}), count(*) FROM {table.name}"
                    " GROUP BY 1 ORDER BY 1"
                )
                if stored not in allowed
            )
    return faults


def open_new(path: Path, *, foreign_keys: bool = True) -> sqlite3.Connection:
    """Open a database that is being made, to write it whole.

    The file is new and takes its place only when complete (the temporary
    file of :func:`~geotech_extract.fileio.atomic_path`), so nothing is
    lost by writing it without a journal and without waiting for the disk.

    Parameters
    ----------
    path : Path
        The new database.
    foreign_keys : bool, default True
        Whether SQLite refuses each row that names a row that does not
        exist, as it is written. A caller that checks every row at the end
        (:func:`shape_faults`) may leave it off.

    Returns
    -------
    sqlite3.Connection
        The connection, opened by the URI of the file, so that a database
        can be attached to it read-only by its URI. The caller closes it.
    """
    connection = sqlite3.connect(path.resolve().as_uri(), uri=True)
    try:
        connection.execute("PRAGMA journal_mode = OFF")
        connection.execute("PRAGMA synchronous = OFF")
        if foreign_keys:
            connection.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        connection.close()
        raise
    return connection


def shape_faults(
    connection: sqlite3.Connection, tables: Sequence[shape.Table] | None = None
) -> tuple[list[tuple[str, str, str, int]], list[tuple[Any, ...]]]:
    """Find what does not hold to its shape in a database that was written.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database, its rows written.
    tables : Sequence[shape.Table] or None, optional
        The declared tables to check it by; every table of the released
        shape if None (see :func:`type_faults`).

    Returns
    -------
    tuple[list[tuple[str, str, str, int]], list[tuple[Any, ...]]]
        The columns that hold another type than declared
        (:func:`type_faults`), and the rows that name a row that does not
        exist, as ``PRAGMA foreign_key_check`` gives them. Both empty for a
        database that holds to its shape.
    """
    faults = type_faults(connection, tables)
    orphans = connection.execute("PRAGMA foreign_key_check").fetchall()
    return faults, orphans
