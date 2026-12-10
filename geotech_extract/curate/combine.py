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

Where it sits in a run: ``gex combine`` calls :func:`combine` (through
:func:`geotech_extract.pipeline.combine`), and ``gex combine --with-vs30``
calls it with the file of the estimates too. It checks what each file is
(``schema.require``, ``schema.identity``), makes the new file with
``schema.create`` (with the estimates, ``schema.create_shaped``), copies
the tables into it with SQL (:func:`_copy`), and checks the result with
``schema.shape_faults``.

When you would change it: when a table of the curated database or of the
site context must not be copied whole. A new table of the curated database
is copied by itself; one of the site context is copied for the records that
the curated database holds, so it needs a ``record_id``.

Be careful: a combined file is made new, and never written over. A file
without the estimates must be what it always was:
``tests/curate/test_combine.py`` holds that its SQL and its description of
itself are those of ``schema.create`` for the role ``combined``.
"""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

from geotech_extract.db import schema, shape
from geotech_extract.fileio import atomic_path
from geotech_extract.sql import connect_read_only, read_only_uri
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
    return schema.require(
        path,
        role,
        needed_for=f"the {role} database is needed here",
        error=CombineError,
    )


_OF_THE_ESTIMATES = ("a file of Vs30 estimates", "make it again with `gex vs30`")
_OF_THE_CURATED = (f"the {shape.CURATED} database", "make it again with `gex curate`")
"""What a file is read as, and what makes it again, for the words of a refusal."""


def _unreadable(path: Path, of: tuple[str, str], error: sqlite3.Error) -> CombineError:
    """Say that a file cannot be read as what it is given as.

    Parameters
    ----------
    path : Path
        The file.
    of : tuple[str, str]
        What it is read as, and what makes it again.
    error : sqlite3.Error
        What SQLite said.

    Returns
    -------
    CombineError
        The refusal, naming the file.
    """
    read_as, remedy = of
    return CombineError(f"{path} cannot be read as {read_as}: {error}; {remedy}")


def _rows(path: Path, sql: str, of: tuple[str, str]) -> list[tuple]:
    """Read rows of a database, refusing it in words if it cannot be read.

    Parameters
    ----------
    path : Path
        The database. It is opened read-only.
    sql : str
        The query.
    of : tuple[str, str]
        What the database is read as, and what makes it again, for the
        words of a refusal.

    Returns
    -------
    list[tuple]
        The rows.

    Raises
    ------
    CombineError
        If SQLite cannot run the query on the database (a table or a column
        that is not there, a file that is damaged), naming the file.
    """
    connection = connect_read_only(path)
    try:
        return connection.execute(sql).fetchall()
    except sqlite3.Error as error:
        raise _unreadable(path, of, error) from error
    finally:
        connection.close()


def _refuse_estimates_not_of(path: Path, curated: Path, build_id: str) -> None:
    """Check that a file holds the Vs30 estimates of a curated database.

    The build id alone does not tie the estimates to the curated database:
    one made again of the same build (``gex curate`` with other settings)
    keeps it, and the ids of its tests. The run of the estimates says when
    the curation they were made from began, and that is compared too.

    Parameters
    ----------
    path : Path
        The file said to hold the estimates.
    curated : Path
        The curated database.
    build_id : str
        The build id of the curated database.

    Raises
    ------
    CombineError
        If the file is no database of this package; if its role is not
        ``vs30 estimates``, its version not that of the shape of the
        estimates of this version of the package, or its build id not the
        curated database's; if its ``vs30_run`` names another build than
        its ``build_info``; or if the curation it was made from is not the
        one that made the curated database (``vs30_run.curation_started_at``
        is not the ``started_at`` of the curated database's
        ``curation_run``). The refusal says which, and what each file says.
        A file whose tables cannot be read is refused in words, naming it.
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
    runs = _rows(
        path,
        "SELECT curated_build_id, curation_started_at FROM vs30_run",
        _OF_THE_ESTIMATES,
    )
    if len(runs) != 1:
        read_as, remedy = _OF_THE_ESTIMATES
        raise CombineError(
            f"{path} cannot be read as {read_as}: its vs30_run has {len(runs)} "
            f"rows, not one; {remedy}"
        )
    ((run_build_id, made_from),) = runs
    if run_build_id != found.build_id:
        raise CombineError(
            f"{path} says in build_info that its estimates are of the build "
            f"{found.build_id}, and in vs30_run of the build {run_build_id}: it is "
            "not the file `gex vs30` wrote; make it again with `gex vs30`"
        )
    curations = _rows(
        curated,
        "SELECT started_at FROM curation_run ORDER BY run_id DESC LIMIT 1",
        _OF_THE_CURATED,
    )
    if not curations:
        raise CombineError(
            f"{curated} does not say which curation made it: its curation_run has "
            "no row; make it again with `gex curate`"
        )
    ((held,),) = curations
    if made_from != held:
        raise CombineError(
            f"the Vs30 estimates of {path} were made from another curation of the "
            f"build {build_id}: of the curated database whose curation began at "
            f"{made_from}, and {curated} is of the curation that began at {held}; "
            "run `gex vs30` again"
        )


def _first_and_count(
    connection: sqlite3.Connection, select: str
) -> tuple[tuple, int] | None:
    """Give the first row of a query of the estimates, and how many rows it has.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the combined file, its rows copied.
    select : str
        A query of ``main.vs30_input i``, with two parameters: the kinds of
        a sounding and of a borehole.

    Returns
    -------
    tuple[tuple, int] or None
        The first row in the order of the key of the estimates (kind, then
        id), and the number of rows; None if the query has none.
    """
    kinds = (estimate.CPT, estimate.BOREHOLE)
    first = connection.execute(
        f"{select} ORDER BY i.test_kind, i.test_id LIMIT 1", kinds
    ).fetchone()
    if first is None:
        return None
    (rows,) = connection.execute(f"SELECT count(*) FROM ({select})", kinds).fetchone()
    return first, rows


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
    found = _first_and_count(connection, missing)
    if found is None:
        return
    (kind, test_id), tests = found
    raise CombineError(
        f"the Vs30 estimates name the {kind} {test_id}, which {curated} does not "
        f"hold ({tests} test(s) in all): the estimates are not of this curated "
        "database; make them again with `gex vs30`"
    )


def _refuse_a_test_under_another_record(
    connection: sqlite3.Connection, curated: Path
) -> None:
    """Refuse estimates that give a test another record than the tests do.

    ``vs30_input.record_id`` is the record of the test as the curated
    database held it when the estimates were made; no reference checks it.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the combined file, its rows copied.
    curated : Path
        The curated database, for the words of a refusal.

    Raises
    ------
    CombineError
        If a row of ``vs30_input`` gives its sounding or borehole another
        ``record_id`` than its row of ``cpt`` or ``borehole``: naming the
        first in the order of the key (kind, then id), both records, and how
        many there are.
    """
    apart = (
        "SELECT i.test_kind, i.test_id, i.record_id, t.record_id"
        " FROM main.vs30_input i JOIN ("
        " SELECT ? AS test_kind, cpt_id AS test_id, record_id FROM main.cpt"
        " UNION ALL SELECT ?, borehole_id, record_id FROM main.borehole"
        ") t ON t.test_kind = i.test_kind AND t.test_id = i.test_id"
        " WHERE i.record_id != t.record_id"
    )
    found = _first_and_count(connection, apart)
    if found is None:
        return
    (kind, test_id, given, held), tests = found
    raise CombineError(
        f"the Vs30 estimates give the {kind} {test_id} the record {given}, and "
        f"{curated} holds it under the record {held} ({tests} test(s) in all): "
        "the estimates are not of this curated database; make them again with "
        "`gex vs30`"
    )


@contextmanager
def _attached(connection: sqlite3.Connection, path: Path) -> Generator[None]:
    """Attach a database read-only as ``source`` for the time of a block.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the new file.
    path : Path
        The database to attach.

    Yields
    ------
    None
        While the database is attached. It is detached when the block
        ends, and not when the block raises: the error then reaches the
        caller as it was raised.
    """
    connection.execute("ATTACH DATABASE ? AS source", (read_only_uri(path),))
    yield
    connection.execute("DETACH DATABASE source")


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
        build; if its ``vs30_run`` names another build; or if it was made
        from another curation than the one that made the curated
        database); if two files of one role are given; if the combined
        file is already there; if the file of estimates cannot be read or
        copied (a table that is not there, a damaged file); if the
        estimates name a test that the curated database does not hold, or
        give a test another record than it does; or if the file that was
        made holds a value of another type than its column declares or a
        row that names a row that does not exist. Nothing is left where the
        combined file would go.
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
    build = schema.read_build_info(curated)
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
            schema.create(temporary, shape.COMBINED, build)
        else:
            schema.create_shaped(
                temporary,
                vs30_shape.COMBINED_WITH_VS30,
                build,
                tables=tables,
                words=vs30_shape.words_of(vs30_shape.COMBINED_WITH_VS30),
                version=schema.SCHEMA_VERSION,
                roles=vs30_shape.ROLES,
                views=(schema.model_values_view_sql(),),
            )
        # What its rows name is checked once, when all of them are there.
        connection = schema.open_new(temporary, foreign_keys=False)
        try:
            with _attached(connection, curated), connection:
                counts = _copy(connection, of_the_tests)
            for other in others:
                with _attached(connection, other), connection:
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
            if vs30_estimates is not None:
                try:
                    with _attached(connection, vs30_estimates), connection:
                        counts.update(_copy(connection, vs30_shape.OWN_TABLES))
                except sqlite3.Error as error:
                    raise _unreadable(
                        vs30_estimates, _OF_THE_ESTIMATES, error
                    ) from error
                _refuse_a_test_not_held(connection, curated)
                _refuse_a_test_under_another_record(connection, curated)
            faults, orphans = schema.shape_faults(connection, tables)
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
