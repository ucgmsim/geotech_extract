"""Read the databases of a build without writing SQL.

Every function takes a connection made by :func:`open_database` and gives
a pandas table with the columns of the database, under their names. A
test or a record that was merged into another is followed to the one that
holds its data, so the numbers of a source keep working after two of
its records were found to be one investigation.

>>> from geotech_extract import read
>>> con = read.open_database("curated.db", "site_context.db")  # doctest: +SKIP
>>> read.soundings(con)  # doctest: +SKIP
>>> read.cpt_readings(con, source_record_id="1234")  # doctest: +SKIP

A database holds four kinds of test: soundings, boreholes, velocity
profiles and dilatometer tests. Each kind has a function for its tests, and
one or more for what a test holds (its readings, or the SPT tests and the
layers of a borehole), as :func:`soundings` and :func:`cpt_readings` above.

Where it sits in a run: ``gex summary`` reads the curated database and the
site context through it (:mod:`geotech_extract.summary`). ``gex vs30``
(``vs30.run``) only opens and checks the databases with
:func:`open_database`, and reads the tests with SQL of its own. Researchers'
own scripts and the scripts of the guides (such as
``docs/tasks/trace-a-value.md``) use it too.

When you would change it: when the databases gain a table or a column that
researchers should read without SQL.

Be careful: every public name here, every parameter of a public function,
and every column and word that a function returns is public: do not rename
or change them. ``tests/test_docs.py`` checks that each name of this module
that a guide writes in backticks, such as ``read.findings``, exists. The
functions only read; the connection that :func:`open_database` makes cannot
write.

The details follow. A record is asked for by NZGD's id of it (its number in
its source, the column ``source_record_id``), not by the package's
``record_id``. The
functions that give tests, readings or findings follow a merged test or
record to the one that stands: the test or the record that is kept.
:func:`resolve` and :func:`resolve_record` say what became of an id: of a
merged one, that it was merged, and into which.
"""

import math
import operator
import re
import sqlite3
from pathlib import Path

import pandas as pd

from geotech_extract.db import schema, shape
from geotech_extract.sql import connect_read_only, placeholders, read_only_uri
from geotech_extract.vs30 import shape as vs30_shape

_OF_THE_RECORD = (
    "source",
    "source_record_id",
    "source_type",
    "investigation_name",
    "latitude",
    "longitude",
    "investigation_date",
)
"""The columns of a record that are given beside each of its tests."""

_ID_OF = {test.kind: (test.table, test.id_column) for test in shape.TESTS}
"""The table and the id column of each kind of test."""

_CONTEXT = "context"
"""The name under which the site context is attached."""

# A guard: in a broken database, merges that form a loop would be followed
# forever. The number was set by hand; no study is recorded.
_MOST_HOPS = 100
"""More merges in a row than this mean a database that does not resolve."""

_WHOLE_WITH_ZEROS = re.compile(r"(\d+)\.0+")
"""Text that is a whole number written with a fraction of zeros (``2.0``)."""


class ReadError(RuntimeError):
    """Raised when a database cannot be read as asked."""


def _id(given: object) -> int:
    """Give an id as a whole number that SQLite knows.

    Parameters
    ----------
    given : object
        An id: a whole number of Python, or of numpy, as a table of pandas
        gives it.

    Returns
    -------
    int
        The id.

    Raises
    ------
    TypeError
        If it is not a whole number. A number of numpy handed to SQLite
        as it is would match no row, and say nothing.
    """
    try:
        return operator.index(given)  # ty: ignore[invalid-argument-type]
    except TypeError:
        raise TypeError(f"an id is a whole number, and {given!r} is not one") from None


def _number_of_a_record(given: object) -> str:
    """Give NZGD's id of a record as the database writes it (``source_record_id``).

    Parameters
    ----------
    given : object
        The number, as text or as a number of any kind (a column of a
        table that has gaps gives 2.0 for the record 2, and "2.0" where it
        is read as text).

    Returns
    -------
    str
        The number as text; text that is a whole number written with a
        fraction of zeros as the whole number.

    Raises
    ------
    ValueError
        If it is a number that is not whole, or nothing.
    """
    if isinstance(given, str):
        whole = _WHOLE_WITH_ZEROS.fullmatch(given.strip())
        return given.strip() if whole is None else whole.group(1)
    try:
        return str(operator.index(given))  # ty: ignore[invalid-argument-type]
    except TypeError:
        pass
    try:
        number = float(given)  # ty: ignore[invalid-argument-type]
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number) or number != int(number):
        raise ValueError(f"{given!r} is not the number of a record")
    return str(int(number))


def _identity(path: Path) -> schema.Identity:
    """Check that a file is a database of this package and of this shape.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    Identity
        What the database says it is.

    Raises
    ------
    ReadError
        If the file is no database of this package, is the file of the Vs30
        estimates of a build (no database of its tests), or was made with
        another version of the shape.
    """
    try:
        found = schema.identity(path)
    except schema.IdentityError as error:
        raise ReadError(str(error)) from error
    if found.role == vs30_shape.VS30_ESTIMATES:
        raise ReadError(
            f"{path} is the file of the Vs30 estimates of a build, not a database of "
            "its tests: `gex combine --with-vs30` puts the estimates in one file "
            "with the tests, which is opened here"
        )
    if found.schema_version != schema.SCHEMA_VERSION:
        raise ReadError(schema.of_another_version(path, found.schema_version))
    return found


def open_database(
    path: Path | str, site_context: Path | str | None = None
) -> sqlite3.Connection:
    """Open a database of a build for reading.

    Parameters
    ----------
    path : Path or str
        The curated database, the as-extracted database, or a combined
        file, with the Vs30 estimates in it or not (the estimates are read
        with SQL: the read functions give the tests).
    site_context : Path or str or None, optional
        The site context of the same build, for the place names and the
        model values of the records. A combined file has it in itself.

    Returns
    -------
    sqlite3.Connection
        A connection that cannot write. The caller closes it.

    Raises
    ------
    ReadError
        If a file is no database of this package or was made with another
        version of the shape; if a file is the file of the Vs30 estimates
        (``gex combine --with-vs30`` puts them in one file with the tests);
        if ``path`` is a site context (it is given as ``site_context``); if
        ``site_context`` is not one, is of another build, or is given with
        a combined file.
    """
    path = Path(path)
    found = _identity(path)
    if found.role == shape.SITE_CONTEXT:
        raise ReadError(
            f"{path} is the site context of a build: give the curated database "
            "first, and this file as site_context"
        )
    if site_context is not None:
        site_context = Path(site_context)
        other = _identity(site_context)
        if other.role != shape.SITE_CONTEXT:
            raise ReadError(
                f"{site_context} is the {other.role} database of a build, not its "
                "site context"
            )
        if found.role in (shape.COMBINED, vs30_shape.COMBINED_WITH_VS30):
            raise ReadError(
                f"{path} is a combined file, which has the site context in "
                "itself: open it alone"
            )
        if other.build_id != found.build_id:
            raise ReadError(
                f"{site_context} is of the build {other.build_id} and {path} of the "
                f"build {found.build_id}: only the databases of one build hold the "
                "same records"
            )
    connection = connect_read_only(path)
    if site_context is not None:
        try:
            connection.execute(
                f"ATTACH DATABASE ? AS {_CONTEXT}",
                (read_only_uri(site_context),),
            )
        except BaseException:
            connection.close()
            raise
    return connection


def _columns(table: str, alias: str) -> str:
    """Write the columns of a table for a SELECT.

    Parameters
    ----------
    table : str
        The table.
    alias : str
        The name the table has in the query.

    Returns
    -------
    str
        Its columns, in their order, each under the alias.
    """
    return ", ".join(f"{alias}.{column.name}" for column in shape.table(table).columns)


def _frame(con: sqlite3.Connection, sql: str, arguments: tuple = ()) -> pd.DataFrame:
    """Run a query and give its rows as a table.

    Parameters
    ----------
    con : sqlite3.Connection
        The connection.
    sql : str
        The query.
    arguments : tuple, optional
        Its arguments.

    Returns
    -------
    pd.DataFrame
        The rows, under the names of the query's columns.
    """
    cursor = con.execute(sql, arguments)
    return pd.DataFrame(
        cursor.fetchall(),
        columns=pd.Index([column[0] for column in cursor.description]),
    )


def _with_the_record(table: str, counted: dict[str, str] | None = None) -> str:
    """Write the query of every test of a kind with its record.

    Parameters
    ----------
    table : str
        The table of the tests.
    counted : dict[str, str] or None, optional
        Columns to add that count the rows of other tables for each test:
        the name of the column and the table whose rows are counted.

    Returns
    -------
    str
        The query: the columns of the test, those of its record, and the
        counts, in the order of the tests' ids.
    """
    key = shape.table(table).key[0]
    counts = "".join(
        f", (SELECT count(*) FROM {other} o WHERE o.{key} = t.{key}) AS {name}"
        for name, other in (counted or {}).items()
    )
    return (
        f"SELECT {_columns(table, 't')}, "
        f"{', '.join(f'r.{name}' for name in _OF_THE_RECORD)}{counts}"
        f" FROM {table} t JOIN record r USING (record_id) ORDER BY t.{key}"
    )


def records(con: sqlite3.Connection) -> pd.DataFrame:
    """Give every record of the database.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.

    Returns
    -------
    pd.DataFrame
        One row for each record: the columns of ``record``, and for a
        record that was merged into another the number of that other in
        the source (``merged_into_source_record_id``). A record of which
        every test was left out has no row.
    """
    return _frame(
        con,
        f"SELECT {_columns('record', 'r')},"
        " i.source_record_id AS merged_into_source_record_id FROM record r"
        " LEFT JOIN record i ON i.record_id = r.merged_into_record_id"
        " ORDER BY r.record_id",
    )


def soundings(con: sqlite3.Connection) -> pd.DataFrame:
    """Give every sounding with its record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.

    Returns
    -------
    pd.DataFrame
        One row for each sounding: the columns of ``cpt`` (its file and
        sheet, its depths, the values stated beside it), then the source,
        number, type, name, place and day of its record.
    """
    return _frame(con, _with_the_record("cpt"))


def boreholes(con: sqlite3.Connection) -> pd.DataFrame:
    """Give every borehole with its record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.

    Returns
    -------
    pd.DataFrame
        One row for each borehole: the columns of ``borehole``, those of
        its record as in :func:`soundings`, and the number of its SPT
        tests (``spt_test_count``) and soil layers (``soil_layer_count``).
    """
    return _frame(
        con,
        _with_the_record(
            "borehole",
            {"spt_test_count": "spt_test", "soil_layer_count": "soil_layer"},
        ),
    )


def velocity_profiles(con: sqlite3.Connection) -> pd.DataFrame:
    """Give every velocity profile with its record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.

    Returns
    -------
    pd.DataFrame
        One row for each profile: the columns of ``velocity_profile``,
        those of its record as in :func:`soundings`, and the number of
        its readings (``reading_count``).
    """
    return _frame(
        con, _with_the_record("velocity_profile", {"reading_count": "velocity_reading"})
    )


def dilatometer_tests(con: sqlite3.Connection) -> pd.DataFrame:
    """Give every dilatometer test with its record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.

    Returns
    -------
    pd.DataFrame
        One row for each test: the columns of ``dilatometer`` (its file,
        sheet, name and push, the membrane calibrations and the values
        stated beside it), those of its record as in :func:`soundings`,
        and the number of its readings (``reading_count``).
    """
    return _frame(
        con, _with_the_record("dilatometer", {"reading_count": "dilatometer_reading"})
    )


def _merged_into(
    con: sqlite3.Connection, kind: str, test_id: int
) -> tuple[int, str] | None:
    """Give the test that a test was merged into, and the rule.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    kind : str
        The kind of the test.
    test_id : int
        Its id.

    Returns
    -------
    tuple[int, str] or None
        The id of the test it is a copy of, and why; None if it was not
        merged.
    """
    return con.execute(
        "SELECT into_test_id, rule FROM merged_test WHERE test_kind = ?"
        " AND merged_test_id = ?",
        (kind, test_id),
    ).fetchone()


def _status(
    answer: dict[str, object], status: str, **found: object
) -> dict[str, object]:
    """Give the answer of :func:`resolve` for what became of an id.

    Parameters
    ----------
    answer : dict[str, object]
        The answer of an id that was never given, with every key.
    status : str
        What became of the id.
    **found : object
        What was found, by key of the answer.

    Returns
    -------
    dict[str, object]
        The answer, its keys in their order.
    """
    return {**answer, "status": status, **found}


def _refuse_an_id_of_another_kind(kind: str, test_id: int) -> None:
    """Refuse an id that lies in the range of the ids of another kind.

    Parameters
    ----------
    kind : str
        The kind the id is asked as.
    test_id : int
        The id.

    Raises
    ------
    ValueError
        If the id is in the range of another kind's ids: no id of the kind
        asked can be it. An id in the range of no kind is let through: it
        was never given.
    """
    first = shape.ID_RANGES[kind]
    # The ranges do not overlap: an id in its own kind's range is in no other.
    for other, start in shape.ID_RANGES.items():
        if other != kind and start <= test_id < start + shape.ID_SPAN:
            raise ValueError(
                f"{test_id} is not an id of kind {kind}, whose ids run from "
                f"{first} to {first + shape.ID_SPAN - 1}: it is in the range of "
                f"the ids of kind {other}"
            )


def resolve(con: sqlite3.Connection, kind: str, test_id: int) -> dict[str, object]:
    """Say what became of the id of a test.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    kind : str
        ``cpt``, ``borehole``, ``velocity_profile`` or ``dilatometer``.
    test_id : int
        The id.

    Returns
    -------
    dict[str, object]
        ``status``: ``row`` (the test stands under this id), ``merged``
        (it is a copy of the test ``into_id``, by the ``rule``),
        ``rejected`` (it was left out, for the ``reason``), ``retired``
        (an earlier build held it and this one does not, for the
        ``reason``) or ``unknown`` (the id was never given). Also
        ``kind``, ``id``, and ``record_id``: the record that holds the
        test now, or held it. What does not apply is None.

    Raises
    ------
    ValueError
        If the kind is not one of the four, or the id is in the range of
        the ids of another kind (:data:`shape.ID_RANGES`), which it says.
    TypeError
        If the id is not a whole number.
    ReadError
        If the merges of the database do not end at a test.
    """
    if kind not in _ID_OF:
        raise ValueError(
            f"unknown kind {kind!r} of a test; expected one of {', '.join(_ID_OF)}"
        )
    test_id = _id(test_id)
    _refuse_an_id_of_another_kind(kind, test_id)
    table, key = _ID_OF[kind]
    answer: dict[str, object] = {
        "status": "unknown",
        "kind": kind,
        "id": test_id,
        "record_id": None,
        "into_id": None,
        "rule": None,
        "reason": None,
    }

    def _record_of_test(of: int) -> int | None:
        """Give the record of a test that has a row.

        Parameters
        ----------
        of : int
            The id of a test.

        Returns
        -------
        int or None
            The id of its record; None if the test has no row.
        """
        row = con.execute(
            f"SELECT record_id FROM {table} WHERE {key} = ?", (of,)
        ).fetchone()
        return None if row is None else row[0]

    record_id = _record_of_test(test_id)
    if record_id is not None:
        return _status(answer, "row", record_id=record_id)
    merged = _merged_into(con, kind, test_id)
    if merged is not None:
        # The rule is that of the first merge; a chain of merges is followed
        # to the test that has a row.
        into, rule = merged
        for _ in range(_MOST_HOPS):
            record_id = _record_of_test(into)
            if record_id is not None:
                return _status(
                    answer, "merged", record_id=record_id, into_id=into, rule=rule
                )
            further = _merged_into(con, kind, into)
            if further is None:
                break
            into = further[0]
        raise ReadError(
            f"the {kind} {test_id} was merged into a test that the database does "
            "not hold: the database does not resolve its own ids"
        )
    rejected = con.execute(
        "SELECT record_id, reason FROM rejected_test WHERE test_kind = ?"
        " AND test_id = ?",
        (kind, test_id),
    ).fetchone()
    if rejected is not None:
        return _status(answer, "rejected", record_id=rejected[0], reason=rejected[1])
    retired = con.execute(
        "SELECT record_id, reason FROM retired_id WHERE kind = ? AND id = ?",
        (kind, test_id),
    ).fetchone()
    if retired is not None:
        return _status(answer, "retired", record_id=retired[0], reason=retired[1])
    return answer


def resolve_record(
    con: sqlite3.Connection, source_record_id: str | float, source: str | None = None
) -> dict[str, object]:
    """Say what became of a record of a source.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    source_record_id : str or float
        NZGD's id of the record: its number in its source
        (``source_record_id``).
    source : str or None, optional
        The source. It need only be given if two sources of the database
        use the same number.

    Returns
    -------
    dict[str, object]
        ``status``: ``row`` (the record stands), ``merged`` (it is the
        same investigation as the record ``into_record_id``, whose NZGD id
        is ``into_source_record_id``, by the ``rule``),
        ``rejected`` (every test of it was left out; ``reason``),
        ``retired`` (an earlier build held it and this one does not;
        ``reason``) or ``unknown`` (no build has held data of it). Also
        ``source``, ``source_record_id`` and ``record_id``. What does not
        apply is None.

    Raises
    ------
    ReadError
        If two sources use the number and none is named.
    ValueError
        If the number is a number that is not whole.
    """
    number = _number_of_a_record(source_record_id)
    answer: dict[str, object] = {
        "status": "unknown",
        "source": source,
        "source_record_id": number,
        "record_id": None,
        "into_record_id": None,
        "into_source_record_id": None,
        "rule": None,
        "reason": None,
    }
    of_the_source = "" if source is None else " AND source = ?"
    arguments = (number,) if source is None else (number, source)

    def one_source(rows: list[tuple]) -> None:
        """Refuse a number that several sources use.

        Parameters
        ----------
        rows : list[tuple]
            Rows whose first value is the source.

        Raises
        ------
        ReadError
            If the rows are of more than one source.
        """
        sources = sorted({row[0] for row in rows})
        if len(sources) > 1:
            raise ReadError(
                f"the sources {', '.join(sources)} each have a record {number}: "
                "name the source"
            )

    held = con.execute(
        "SELECT source, record_id, merged_into_record_id FROM record"
        f" WHERE source_record_id = ?{of_the_source}",
        arguments,
    ).fetchall()
    one_source(held)
    if held:
        # One row at most: one_source refuses rows of two sources, and the
        # table record holds a number once in a source
        # (UNIQUE (source, source_record_id)).
        found_source, record_id, into = held[0]
        answer = {**answer, "source": found_source, "record_id": record_id}
        if into is None:
            return {**answer, "status": "row"}
        merged = con.execute(
            "SELECT rule FROM merged_record WHERE merged_record_id = ?", (record_id,)
        ).fetchone()
        (into_number,) = con.execute(
            "SELECT source_record_id FROM record WHERE record_id = ?", (into,)
        ).fetchone()
        return {
            **answer,
            "status": "merged",
            "into_record_id": into,
            "into_source_record_id": into_number,
            "rule": None if merged is None else merged[0],
        }
    # A record without a row is known by the registry of the ids, which
    # holds every id that a build has given. The latest comes first: a
    # number that the source gave to another investigation has two.
    numbered = con.execute(
        "SELECT source, id FROM id_registry WHERE kind = 'record'"
        f" AND source_record_id = ?{of_the_source} ORDER BY id DESC",
        arguments,
    ).fetchall()
    one_source(numbered)
    for found_source, record_id in numbered:
        rejected = con.execute(
            "SELECT reason FROM rejected_record WHERE record_id = ?", (record_id,)
        ).fetchone()
        if rejected is not None:
            return {
                **answer,
                "status": "rejected",
                "source": found_source,
                "record_id": record_id,
                "reason": rejected[0],
            }
    for found_source, record_id in numbered:
        retired = con.execute(
            "SELECT reason FROM retired_id WHERE kind = 'record' AND id = ?",
            (record_id,),
        ).fetchone()
        if retired is not None:
            return {
                **answer,
                "status": "retired",
                "source": found_source,
                "record_id": record_id,
                "reason": retired[0],
            }
    return answer


def _record_holding(
    con: sqlite3.Connection, source_record_id: str | float
) -> int | None:
    """Give the record that holds the data of a record of a source now.

    Parameters
    ----------
    con : sqlite3.Connection
        The connection.
    source_record_id : str or float
        NZGD's id of the record.

    Returns
    -------
    int or None
        The id of the record, or of the record it was merged into; None
        if the database holds no data of it.
    """
    found = resolve_record(con, source_record_id)
    if found["status"] == "row":
        return found["record_id"]  # ty: ignore[invalid-return-type]
    if found["status"] == "merged":
        return found["into_record_id"]  # ty: ignore[invalid-return-type]
    return None


def _tests(
    con: sqlite3.Connection,
    kind: str,
    test_id: int | None,
    source_record_id: str | float | None,
) -> list[int]:
    """Give the tests that hold the data asked for.

    Parameters
    ----------
    con : sqlite3.Connection
        The connection.
    kind : str
        The kind of test.
    test_id : int or None
        The id of a test, or None.
    source_record_id : str or float or None
        NZGD's id of a record, or None.

    Returns
    -------
    list[int]
        The test that stands for the id, or the tests of the record that
        holds the record's data now; empty if there is none.

    Raises
    ------
    ValueError
        If not exactly one of the two is given, or the id is of the range
        of another kind.
    """
    table, key = _ID_OF[kind]
    if (test_id is None) == (source_record_id is None):
        raise ValueError(f"give {key} or source_record_id, one of the two")
    if test_id is not None:
        found = resolve(con, kind, test_id)
        if found["status"] == "row":
            return [found["id"]]  # ty: ignore[invalid-return-type]
        if found["status"] == "merged":
            return [found["into_id"]]  # ty: ignore[invalid-return-type]
        return []
    record_id = _record_holding(con, source_record_id)  # ty: ignore[invalid-argument-type]
    if record_id is None:
        return []
    return [
        row[0]
        for row in con.execute(
            f"SELECT {key} FROM {table} WHERE record_id = ? ORDER BY {key}",
            (record_id,),
        )
    ]


def _rows_of(con: sqlite3.Connection, table: str, tests: list[int]) -> pd.DataFrame:
    """Give the rows of a table of readings for some tests.

    Parameters
    ----------
    con : sqlite3.Connection
        The connection.
    table : str
        A table whose key begins with the id of a test.
    tests : list[int]
        The ids of the tests.

    Returns
    -------
    pd.DataFrame
        The rows of those tests, in the order of the table's key, with
        the columns of the table.
    """
    declared = shape.table(table)
    return _frame(
        con,
        f"SELECT {_columns(table, 't')} FROM {table} t"
        f" WHERE t.{declared.key[0]} IN ({placeholders(tests)})"
        f" ORDER BY {', '.join(f't.{name}' for name in declared.key)}",
        tuple(tests),
    )


def cpt_readings(
    con: sqlite3.Connection,
    *,
    cpt_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the readings of a sounding, or of the soundings of a record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    cpt_id : int or None, optional
        The id of a sounding. One that was found to be a copy of another
        gives the readings of that other.
    source_record_id : str or float or None, optional
        NZGD's id of a record. A record that was merged into another gives
        the soundings of that other.

    Returns
    -------
    pd.DataFrame
        The columns of ``cpt_reading``, by sounding and down the hole.
        Empty if the database holds no such sounding.

    Raises
    ------
    ValueError
        If not exactly one of ``cpt_id`` and ``source_record_id`` is given,
        or the id is of the range of another kind.
    """
    return _rows_of(
        con, "cpt_reading", _tests(con, shape.CPT, cpt_id, source_record_id)
    )


def spt_tests(
    con: sqlite3.Connection,
    *,
    borehole_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the SPT tests of a borehole, or of the boreholes of a record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    borehole_id : int or None, optional
        The id of a borehole; a copy gives the tests of what it is a
        copy of.
    source_record_id : str or float or None, optional
        NZGD's id of a record; a merged record gives the boreholes of the
        record that stands.

    Returns
    -------
    pd.DataFrame
        The columns of ``spt_test``, by borehole and down the hole.

    Raises
    ------
    ValueError
        If not exactly one of ``borehole_id`` and ``source_record_id`` is
        given, or the id is of the range of another kind.
    """
    return _rows_of(
        con, "spt_test", _tests(con, shape.BOREHOLE, borehole_id, source_record_id)
    )


def soil_layers(
    con: sqlite3.Connection,
    *,
    borehole_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the soil layers of a borehole, or of the boreholes of a record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    borehole_id : int or None, optional
        The id of a borehole; a copy gives the layers of what it is a
        copy of.
    source_record_id : str or float or None, optional
        NZGD's id of a record; a merged record gives the boreholes of the
        record that stands.

    Returns
    -------
    pd.DataFrame
        One row for each layer, by borehole and down the hole (in order of
        ``layer_number``, which is that of depth): the columns of
        ``soil_layer`` and ``soil_types``, the soil types of the layer in
        alphabetical order, joined by ``", "``.

    Raises
    ------
    ValueError
        If not exactly one of ``borehole_id`` and ``source_record_id`` is
        given, or the id is of the range of another kind.
    """
    tests = _tests(con, shape.BOREHOLE, borehole_id, source_record_id)
    layers = _rows_of(con, "soil_layer", tests)
    types: dict[tuple[int, int], list[str]] = {}
    for hole, layer, soil_type in con.execute(
        "SELECT borehole_id, layer_number, soil_type FROM soil_layer_type"
        f" WHERE borehole_id IN ({placeholders(tests)})"
        " ORDER BY borehole_id, layer_number, soil_type",
        tuple(tests),
    ):
        types.setdefault((hole, layer), []).append(soil_type)
    layers["soil_types"] = [
        ", ".join(types[key]) if key in types else None
        for key in zip(layers["borehole_id"], layers["layer_number"], strict=True)
    ]
    return layers


def density_layers(
    con: sqlite3.Connection,
    *,
    borehole_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the density terms of a borehole's log, layer by layer.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    borehole_id : int or None, optional
        The id of a borehole; a copy gives the layers of what it is a
        copy of.
    source_record_id : str or float or None, optional
        NZGD's id of a record; a merged record gives the boreholes of the
        record that stands.

    Returns
    -------
    pd.DataFrame
        The columns of ``density_layer``, by borehole and down the hole (in
        order of ``layer_number``, which is that of depth). A term pairs with
        its soil layer (see :func:`soil_layers`) by the borehole and both
        depths, not by ``layer_number``.

    Raises
    ------
    ValueError
        If not exactly one of ``borehole_id`` and ``source_record_id`` is
        given, or the id is of the range of another kind.
    """
    return _rows_of(
        con, "density_layer", _tests(con, shape.BOREHOLE, borehole_id, source_record_id)
    )


def velocity_readings(
    con: sqlite3.Connection,
    *,
    velocity_profile_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the readings of a velocity profile, or of the profiles of a record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    velocity_profile_id : int or None, optional
        The id of a profile; a copy gives the readings of what it is a
        copy of.
    source_record_id : str or float or None, optional
        NZGD's id of a record; a merged record gives the profiles of the
        record that stands.

    Returns
    -------
    pd.DataFrame
        The columns of ``velocity_reading``, by profile and down the hole.

    Raises
    ------
    ValueError
        If not exactly one of ``velocity_profile_id`` and
        ``source_record_id`` is given, or the id is of the range of another
        kind.
    """
    return _rows_of(
        con,
        "velocity_reading",
        _tests(con, shape.VELOCITY_PROFILE, velocity_profile_id, source_record_id),
    )


def dilatometer_readings(
    con: sqlite3.Connection,
    *,
    dilatometer_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the readings of a dilatometer test, or of the tests of a record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    dilatometer_id : int or None, optional
        The id of a test; a copy gives the readings of what it is a copy
        of.
    source_record_id : str or float or None, optional
        NZGD's id of a record; a merged record gives the tests of the
        record that stands.

    Returns
    -------
    pd.DataFrame
        The columns of ``dilatometer_reading`` (the depth, the readings A,
        B and C and the corrected pressures p0, p1 and p2), by test and
        down the hole.

    Raises
    ------
    ValueError
        If not exactly one of ``dilatometer_id`` and ``source_record_id``
        is given, or the id is of the range of another kind.
    """
    return _rows_of(
        con,
        "dilatometer_reading",
        _tests(con, shape.DILATOMETER, dilatometer_id, source_record_id),
    )


def findings(
    con: sqlite3.Connection,
    *,
    cpt_id: int | None = None,
    borehole_id: int | None = None,
    dilatometer_id: int | None = None,
    source_record_id: str | float | None = None,
) -> pd.DataFrame:
    """Give the values found beside a test, and which of them were chosen.

    A finding is a value that a file states beside a test (a groundwater
    level, a predrill depth, why the sounding ended), with where it was
    read and what kind it is. The findings of a test are those of its
    record and of the records merged into it.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database`.
    cpt_id : int or None, optional
        The id of a sounding: every CPT finding of the record that holds it
        now, and of each record merged into it. This includes its other
        soundings. ``is_chosen`` marks those that gave its values. A
        sounding that was merged gives the findings of the one that stands
        for it. An id that was rejected, retired or never given gives no
        rows.
    borehole_id : int or None, optional
        The id of a borehole: every borehole finding of the record that
        holds it now, and of each record merged into it. This includes its
        other boreholes. ``is_chosen`` marks those that gave its values. A
        borehole that was merged gives the findings of the one that stands
        for it. An id that was rejected, retired or never given gives no
        rows.
    dilatometer_id : int or None, optional
        The id of a dilatometer test: every dilatometer finding of the
        record that holds it now, and of each record merged into it. This
        includes its other dilatometer tests. ``is_chosen`` marks those that
        gave its values. A test that was merged gives the findings of the
        one that stands for it. An id that was rejected, retired or never
        given gives no rows.
    source_record_id : str or float or None, optional
        NZGD's id of a record: the findings of every test of the record
        that holds its data now.

    Returns
    -------
    pd.DataFrame
        The columns of ``finding`` and ``is_chosen``: 1 if the value on
        the row of the test (asked by a record: of a test of it) is this
        finding, else 0.

    Raises
    ------
    ValueError
        If not exactly one of the four is given, or the id is of the range
        of another kind.
    """
    given = []
    for name, value in (
        ("cpt_id", cpt_id),
        ("borehole_id", borehole_id),
        ("dilatometer_id", dilatometer_id),
        ("source_record_id", source_record_id),
    ):
        if value is not None:
            given.append(name)
    if len(given) != 1:
        raise ValueError(
            "give cpt_id, borehole_id, dilatometer_id or source_record_id, one "
            "of the four"
        )
    if given == ["source_record_id"]:
        record_id = _record_holding(con, source_record_id)  # ty: ignore[invalid-argument-type]
        sql = (
            f"SELECT {_columns('finding', 'f')}, EXISTS (SELECT 1 FROM value_source v"
            " WHERE v.finding_id = f.finding_id) AS is_chosen"
            " FROM finding f JOIN record r USING (record_id)"
            " WHERE (r.record_id = ? OR r.merged_into_record_id = ?)"
            " ORDER BY f.finding_id"
        )
        arguments = (
            record_id,  # r.record_id: the record that holds the data now
            record_id,  # r.merged_into_record_id: a record merged into it
        )
        return _frame(con, sql, arguments)
    if given == ["cpt_id"]:
        kind, test_id = shape.CPT, cpt_id
    elif given == ["borehole_id"]:
        kind, test_id = shape.BOREHOLE, borehole_id
    else:
        kind, test_id = shape.DILATOMETER, dilatometer_id
    found = resolve(con, kind, test_id)  # ty: ignore[invalid-argument-type]
    stands = found["into_id"] if found["status"] == "merged" else found["id"]
    record_id = found["record_id"] if found["status"] in ("row", "merged") else None
    sql = (
        f"SELECT {_columns('finding', 'f')}, EXISTS (SELECT 1 FROM value_source v"
        " WHERE v.finding_id = f.finding_id"
        " AND v.test_kind = ? AND v.test_id = ?) AS is_chosen"
        " FROM finding f JOIN record r USING (record_id)"
        " WHERE (r.record_id = ? OR r.merged_into_record_id = ?)"
        " AND f.test_kind = ? ORDER BY f.finding_id"
    )
    arguments = (
        kind,  # v.test_kind: is_chosen is 1 for a finding that gave a value
        stands,  # v.test_id: ... of the test that stands for the id asked
        record_id,  # r.record_id: the record that holds that test (None: no rows)
        record_id,  # r.merged_into_record_id: a record merged into it
        kind,  # f.test_kind: only the findings of this kind of test
    )
    return _frame(con, sql, arguments)


def _context(con: sqlite3.Connection) -> str:
    """Find where the tables of the site context are.

    Parameters
    ----------
    con : sqlite3.Connection
        The connection.

    Returns
    -------
    str
        The name of the database that has them: the attached site
        context, or the file itself if it is a combined one.

    Raises
    ------
    ReadError
        If the connection has no site context.
    """
    attached = {row[1] for row in con.execute("PRAGMA database_list")}
    if _CONTEXT in attached:
        return _CONTEXT
    if con.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type = 'table'"
        " AND name = 'record_place_name'"
    ).fetchone():
        return "main"
    raise ReadError(
        "the place names and the model values of the records are in the site "
        "context of the build: open the database with it, "
        "open_database(path, site_context=...)"
    )


def place_names(con: sqlite3.Connection) -> pd.DataFrame:
    """Give the names of the place of each record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database` with the site context,
        or to a combined file.

    Returns
    -------
    pd.DataFrame
        One row for each record of the database that has a name of its
        place: ``record_id``, ``source``, ``source_record_id``, and the
        region, district, city and suburb.

    Raises
    ------
    ReadError
        If the connection has no site context.
    """
    return _frame(
        con,
        "SELECT r.record_id, r.source, r.source_record_id,"
        f" {', '.join(f'p.{name}' for name in shape.PLACE_COLUMNS)} FROM main.record r"
        f" JOIN {_context(con)}.record_place_name p USING (record_id)"
        " ORDER BY r.record_id",
    )


def model_values(con: sqlite3.Connection) -> pd.DataFrame:
    """Give the value of each model at the place of each record.

    Parameters
    ----------
    con : sqlite3.Connection
        A connection made by :func:`open_database` with the site context,
        or to a combined file.

    Returns
    -------
    pd.DataFrame
        One row for each record of the database of which a model gives a
        value: ``record_id``, ``source``, ``source_record_id``, and a
        column for each model (the table ``model`` says what each is).

    Raises
    ------
    ReadError
        If the connection has no site context.
    """
    return _frame(
        con,
        "SELECT r.record_id, r.source, r.source_record_id,"
        f" {', '.join(f'v.{model.name}' for model in shape.MODELS)}"
        f" FROM main.record r JOIN {_context(con)}.{shape.MODEL_VALUES_VIEW} v"
        " USING (record_id) ORDER BY r.record_id",
    )
