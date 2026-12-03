"""Put the curated database and the files beside it into one file.

The databases of a build are separate so that each can change without the
others: the tests in one, the place names and model values of the records
in another. Whoever wants one file to hand on makes it here. The combined
file is made new, from the curated database and the chosen files of the
same build; none of them is changed.

The Vs30 estimates of the optional step (``gex vs30``) are not part of the
released databases, and a combined file has none of them. Put with the
tests, they make a file of another role (``combined with vs30 estimates``),
of the shape of :mod:`geotech_extract.vs30.shape`: every table of a combined
file, made and filled as in one, and the four tables of the estimates.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from geotech_extract.db import schema, shape
from geotech_extract.fileio import atomic_path
from geotech_extract.vs30 import estimate
from geotech_extract.vs30 import shape as vs30_shape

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
        raise CombineError(schema.of_another_version(path, found.schema_version))
    return found


def _refuse_estimates_not_of(path: Path, curated: Path, build_id: str) -> None:
    """Check that a file holds the Vs30 estimates of a curated database.

    Parameters
    ----------
    path : Path
        The file said to hold the estimates.
    curated : Path
        The curated database, for the words of a refusal.
    build_id : str
        The build id of the curated database.

    Raises
    ------
    CombineError
        If the file is no database of this package; if its role is not
        ``vs30 estimates``, its version not that of the shape of the
        estimates of this version of the package, or its build id not the
        curated database's. The refusal says which, and what the file says.
    """
    try:
        found = schema.identity(path)
    except schema.IdentityError as error:
        raise CombineError(str(error)) from error
    if found.role != vs30_shape.VS30_ESTIMATES:
        raise CombineError(
            f"{path} is not a file of Vs30 estimates: its role is {found.role!r}, "
            f"not {vs30_shape.VS30_ESTIMATES!r}; `gex vs30` makes the file of "
            "estimates"
        )
    if found.schema_version != vs30_shape.VERSION:
        raise CombineError(
            f"{path} holds Vs30 estimates of version {found.schema_version} of "
            f"their shape; this version of gex puts version {vs30_shape.VERSION} "
            "with the tests: make the estimates again with `gex vs30`"
        )
    if found.build_id != build_id:
        raise CombineError(
            f"{path} holds the Vs30 estimates of the build {found.build_id} and "
            f"{curated} is of the build {build_id}: only the estimates of the "
            "curated database of a build name its tests; make them again with "
            "`gex vs30`"
        )


def _refuse_a_test_not_held(connection: sqlite3.Connection, curated: Path) -> None:
    """Refuse estimates that name a test the combined file does not hold.

    The estimates name each test by its kind and id, which no reference of
    their tables checks: their own file has no table of the tests. With the
    curated database of their own build this cannot fail.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the combined file, its rows copied.
    curated : Path
        The curated database, for the words of a refusal.

    Raises
    ------
    CombineError
        If a row of ``vs30_input`` names a sounding that is not in ``cpt``
        or a borehole that is not in ``borehole``: naming the first in the
        order of the key (kind, then id), and how many there are.
    """
    missing = (
        "SELECT i.test_kind, i.test_id FROM main.vs30_input i"
        " WHERE NOT (i.test_kind = ? AND i.test_id IN (SELECT cpt_id FROM main.cpt))"
        " AND NOT (i.test_kind = ?"
        " AND i.test_id IN (SELECT borehole_id FROM main.borehole))"
    )
    kinds = (estimate.CPT, estimate.BOREHOLE)
    first = connection.execute(
        f"{missing} ORDER BY i.test_kind, i.test_id LIMIT 1", kinds
    ).fetchone()
    if first is None:
        return
    (tests,) = connection.execute(f"SELECT count(*) FROM ({missing})", kinds).fetchone()
    kind, test_id = first
    raise CombineError(
        f"the Vs30 estimates name the {kind} {test_id}, which {curated} does not "
        f"hold ({tests} test(s) in all): the estimates are not of this curated "
        "database; make them again with `gex vs30`"
    )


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


def combine(
    curated: Path,
    others: Sequence[Path],
    combined: Path,
    *,
    vs30_estimates: Path | None = None,
) -> dict[str, int]:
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
    vs30_estimates : Path or None, optional
        The file of the Vs30 estimates of the curated database
        (``gex vs30``), to put with the tests. Without it the combined file
        is made as it always was: of the role ``combined``, of the released
        shape. With it the file is of the role ``combined with vs30
        estimates``: the tables of a combined file, made and filled as in
        one, and the four tables of the estimates, copied whole. Its
        ``build_info`` gives the version of the released shape; the
        version of the shape of the estimates is in ``vs30_run``.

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
        build than the curated database (for the estimates: if the file
        is not of the role ``vs30 estimates``, of the version of their
        shape that this package writes, and of the curated database's
        build); if two files of one role are given; if the combined file
        is already there; if the estimates name a test that the curated
        database does not hold; or if the file that was made holds a value
        of another type than its column declares or a row that names a row
        that does not exist. Nothing is left where the combined file would
        go.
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
    if vs30_estimates is not None:
        _refuse_estimates_not_of(vs30_estimates, curated, of_curated.build_id)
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
    tables = (
        None
        if vs30_estimates is None
        else vs30_shape.tables_of(vs30_shape.COMBINED_WITH_VS30)
    )
    combined.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(combined) as temporary:
        if tables is None:
            schema.create(temporary, shape.COMBINED, schema.BuildInfo(*build))
        else:
            schema.create_shaped(
                temporary,
                vs30_shape.COMBINED_WITH_VS30,
                schema.BuildInfo(*build),
                tables=tables,
                words=vs30_shape.words_of(vs30_shape.COMBINED_WITH_VS30),
                version=schema.SCHEMA_VERSION,
                roles=vs30_shape.ROLES,
                views=(schema.model_values_view_sql(),),
            )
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
            if vs30_estimates is not None:
                connection.execute(
                    "ATTACH DATABASE ? AS source",
                    (f"{vs30_estimates.resolve().as_uri()}?mode=ro",),
                )
                with connection:
                    counts.update(_copy(connection, vs30_shape.OWN_TABLES))
                connection.execute("DETACH DATABASE source")
                _refuse_a_test_not_held(connection, curated)
            faults = schema.type_faults(connection, tables)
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
