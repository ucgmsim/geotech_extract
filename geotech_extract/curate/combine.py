"""Put the curated database and the files beside it into one file.

The databases of a build are separate so that each can change without the
others: the tests in one, the place names and model values of the records
in another. Whoever wants one file to hand on makes it here. The combined
file is made new, from the curated database and the chosen files of the
same build; none of them is changed.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from geotech_extract.db import schema, shape
from geotech_extract.fileio import atomic_path

_SELF_DESCRIPTION = ("build_info", "data_dictionary", "vocabulary")
"""The tables a database is made with: they are written new, for the role
of the combined file, and not copied."""


class CombineError(RuntimeError):
    """Raised when the files given cannot be combined into one."""


def _identity(path: Path, role: str) -> schema.Identity:
    """Check that a file is a database of a role, made with this shape.

    Parameters
    ----------
    path : Path
        The file.
    role : str
        The role it must have.

    Returns
    -------
    Identity
        What the database says it is.

    Raises
    ------
    CombineError
        If the file is no database of this package, is of another role,
        or was made with another version of the shape.
    """
    try:
        found = schema.identity(path)
    except schema.IdentityError as error:
        raise CombineError(str(error)) from error
    if found.role != role:
        raise CombineError(
            f"{path} is the {found.role} database of a build; the {role} "
            "database is needed here"
        )
    if found.schema_version != schema.SCHEMA_VERSION:
        raise CombineError(
            f"{path} was made with schema version {found.schema_version}; this "
            f"version of gex reads and writes schema version {schema.SCHEMA_VERSION}"
        )
    return found


def _copy(
    connection: sqlite3.Connection, tables: Sequence[shape.Table], where: str = ""
) -> dict[str, int]:
    """Copy tables of the attached database ``source`` into the new file.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the new file, with the other attached as
        ``source``.
    tables : Sequence[Table]
        The tables to copy.
    where : str, optional
        A condition on the rows to copy; every row if not given.

    Returns
    -------
    dict[str, int]
        The number of rows copied into each table.
    """
    copied = {}
    for table in tables:
        columns = ", ".join(column.name for column in table.columns)
        copied[table.name] = connection.execute(
            f"INSERT INTO main.{table.name} ({columns})"
            f" SELECT {columns} FROM source.{table.name} {where}"
        ).rowcount
    return copied


def combine(curated: Path, others: Sequence[Path], combined: Path) -> dict[str, int]:
    """Make one database of the curated database and the files beside it.

    Parameters
    ----------
    curated : Path
        The curated database.
    others : Sequence[Path]
        The other databases of the same build to put with it: the site
        context.
    combined : Path
        Where the combined file goes. It must not be there.

    Returns
    -------
    dict[str, int]
        The number of rows copied into each table. Of the site context,
        only the rows of records that the curated database has a row for
        are copied.

    Raises
    ------
    CombineError
        If there is nothing to combine the curated database with; if a
        file is no database of this package, is of another role than its
        place asks for, of another version of the shape, or of another
        build than the curated database; if two files of one role are
        given; if the combined file is already there; or if the file that
        was made holds a value of another type than its column declares
        or a row that names a row that does not exist. Nothing is left
        where the combined file would go.
    """
    if not others:
        raise CombineError(
            "there is nothing to combine the curated database with: name the "
            "site context of the same build"
        )
    of_curated = _identity(curated, shape.CURATED)
    for other in others:
        found = _identity(other, shape.SITE_CONTEXT)
        if found.build_id != of_curated.build_id:
            raise CombineError(
                f"{other} is of the build {found.build_id} and {curated} of the "
                f"build {of_curated.build_id}: only the databases of one build "
                "hold the same records"
            )
    if len(others) > 1:
        raise CombineError(
            "the site context is given twice: "
            f"{', '.join(str(other) for other in others)}"
        )
    if combined.exists():
        raise CombineError(
            f"{combined} is already there; a combined file is made new, so move "
            "that one away or give another name"
        )
    reading = sqlite3.connect(f"{curated.resolve().as_uri()}?mode=ro", uri=True)
    try:
        (build,) = reading.execute(
            "SELECT build_id, package_version, git_commit, built_at, catalog,"
            " settings FROM build_info"
        ).fetchall()
    finally:
        reading.close()
    of_the_tests = [
        table
        for table in shape.tables_of(shape.CURATED)
        if table.name not in _SELF_DESCRIPTION
    ]
    of_the_context = [
        table
        for table in shape.tables_of(shape.SITE_CONTEXT)
        if table.name not in _SELF_DESCRIPTION
    ]
    combined.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(combined) as temporary:
        schema.create(temporary, shape.COMBINED, schema.BuildInfo(*build))
        connection = sqlite3.connect(temporary.resolve().as_uri(), uri=True)
        try:
            # The file is new and takes its place only when complete; what
            # its rows name is checked once, when all of them are there.
            connection.execute("PRAGMA journal_mode = OFF")
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute(
                "ATTACH DATABASE ? AS source",
                (f"{curated.resolve().as_uri()}?mode=ro",),
            )
            with connection:
                counts = _copy(connection, of_the_tests)
            connection.execute("DETACH DATABASE source")
            for other in others:
                connection.execute(
                    "ATTACH DATABASE ? AS source",
                    (f"{other.resolve().as_uri()}?mode=ro",),
                )
                with connection:
                    counts.update(
                        _copy(
                            connection,
                            [t for t in of_the_context if t.name == "model"],
                        )
                    )
                    # A record of which every test was rejected has no row
                    # in the curated database, and so none here.
                    counts.update(
                        _copy(
                            connection,
                            [t for t in of_the_context if t.name != "model"],
                            "WHERE record_id IN (SELECT record_id FROM main.record)",
                        )
                    )
                connection.execute("DETACH DATABASE source")
            faults = schema.type_faults(connection)
            orphans = connection.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            connection.close()
        if faults or orphans:
            raise CombineError(
                "the combined file that was made does not hold to its shape: "
                f"{len(faults)} columns of another type {faults[:10]}; "
                f"{len(orphans)} rows that name a row that does not exist "
                f"{orphans[:10]}"
            )
    return counts
