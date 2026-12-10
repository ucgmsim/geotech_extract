"""Write the file of Vs30 estimates.

The file (``vs30_estimates.db``) is made whole or not at all: it is written
under a temporary name, checked, and only then takes its place, as the site
context is (``db/site_context.build``). Its shape is that of
:mod:`geotech_extract.vs30.shape`, apart from the shape of the released
databases; its ``build_info`` carries the build id of the curated database
whose soundings and boreholes were estimated, so that the two are known to
belong together.

Where it sits in a run: in ``gex vs30``, ``run.run`` calls :func:`write`
with the rows as the workers give them. :func:`write` makes the file with
``db.schema``, writes the run, the methods (``methods.METHODS``), the inputs
and the estimates, and checks that every test has all its estimates.

When you would change it: when the file of estimates gains a table, or the
run records more of itself (:class:`RunInfo`).

Be careful: the curated database is only read, never written over, and a
file of estimates that is there is replaced only by a whole new one; a run
that fails leaves no part of a new file, and the file that was there stays.
``tests/vs30/test_store.py`` pins each of these.
"""

import math
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, fields
from operator import attrgetter
from pathlib import Path

from geotech_extract.db import schema
from geotech_extract.db import shape as released
from geotech_extract.fileio import atomic_path
from geotech_extract.parameters import Vs30Parameters
from geotech_extract.sql import connect_read_only, placeholders
from geotech_extract.vs30 import methods
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.estimate import BOREHOLE, CPT, Estimate, InputRow
from geotech_extract.vs30.profile import VS30_METHODS
from geotech_extract.vs30.shape import (
    OWN_TABLES,
    ROLES,
    VERSION,
    VS30_ESTIMATES,
    WORDS,
    tables_of,
)
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS

_BATCH_ROWS = 10_000
"""How many rows of inputs or of estimates are inserted at a time."""

_ESTIMATES_OF_A_TEST = {
    CPT: (len(CONE_CORRELATIONS), len(VS30_METHODS)),
    BOREHOLE: (len(SPT_CORRELATIONS), len(VS30_METHODS)),
}
"""Of a test of each kind: its correlations and the Vs30 methods, whose
product is its rows of ``vs30_estimate``."""

_TABLE = {table.name: table for table in OWN_TABLES}

_OF_A_ROW = (
    sqlite3.IntegrityError,
    sqlite3.InterfaceError,
    sqlite3.ProgrammingError,
    OverflowError,
    ValueError,
    TypeError,
)
"""The errors of an insert that are of the rows given: a constraint of the
table, or a value SQLite cannot hold or bind. Any other error of SQLite (a
full disk, an error of the file) is not the rows'."""
_VALUES_OF_AN_INPUT = attrgetter(*(field.name for field in fields(InputRow)))
_VALUES_OF_AN_ESTIMATE = attrgetter(*(field.name for field in fields(Estimate)))
_VALUES_OF_A_METHOD = attrgetter(*(field.name for field in fields(methods.Method)))


class Vs30Error(RuntimeError):
    """Raised when the file of estimates cannot be written; no file is left by it."""


@dataclass(frozen=True)
class RunInfo:
    """What the file says about the run that made the estimates.

    Attributes
    ----------
    made_at : str
        When the estimates were made, in UTC (``YYYY-MM-DDTHH:MM:SSZ``).
    package_version : str
        The version of the package that made them.
    git_commit : str
        The commit of the package that made them.
    settings : str
        The settings of the step (``[parameters.vs30]``) as canonical JSON.
        No value of it may be an absolute path.
    """

    made_at: str
    package_version: str
    git_commit: str
    settings: str


def write(
    database: Path,
    *,
    curated: Path,
    site_context_build_id: str | None,
    run: RunInfo,
    parameters: Vs30Parameters,
    inputs: Iterable[InputRow],
    estimates: Iterable[tuple[str, int, Estimate]],
) -> dict[str, int]:
    """Write the file of the Vs30 estimates of a curated database.

    The file is made by ``schema.create_shaped`` with the tables of
    ``vs30 estimates``, and filled: the run (``vs30_run``), the methods
    (``methods.METHODS``), the inputs and the estimates. Its ``build_info``
    gives the build id of the curated database, the role ``vs30 estimates``
    and the version of the shape of the estimates, and the rest from the
    run. ``vs30_run`` gives the build id too, and when the curation that
    made the curated database began (the ``started_at`` of its
    ``curation_run``): a curated database made again of one build keeps
    the build id, so that alone does not say which one the estimates are
    of; the build of the site context the run read the model's depths of
    the water from, if it had one; and the limits on a profile's start and
    gaps that the estimates were made with, each empty where it is ``inf``
    (no limit). When the rows are written, no column
    may hold another type than it declares and no row may name a row that
    is not there; and every test of ``vs30_input`` must have a row of
    ``vs30_estimate`` for every combination of its kind: a sounding one for
    each CPT correlation and Vs30 method, a borehole one for each SPT
    correlation and Vs30 method.

    The inputs and the estimates are taken in step, and inserted in batches:
    an estimate is taken after the input of its test, which is written
    before it, and an input is taken only when an estimate needs it or the
    estimates are done. A caller that makes both of one stream of tests, a
    test's input and its estimates together, so holds no more than a test or
    two at a time; neither is ever held whole here. What this function holds
    for the whole run is the key of each input taken, one a test (about 120
    bytes each).

    Parameters
    ----------
    database : Path
        Where the file goes. A file that is there is replaced, whole, when
        the new one is complete; its folder is made if it is not there.
    curated : Path
        The curated database whose soundings and boreholes were estimated.
        Only what it says it is is read.
    site_context_build_id : str | None
        The build of the site context the run read, which is the curated
        database's; None if the run had none.
    run : RunInfo
        What the file says about the run.
    parameters : Vs30Parameters
        The step's parameters the estimates were made with, whose limits on
        a profile (``max_profile_start_m``, ``max_profile_gap_m``) the file
        records.
    inputs : Iterable[InputRow]
        The row of inputs of each sounding and each borehole.
    estimates : Iterable[tuple[str, int, Estimate]]
        Each estimate with the kind and the id of its test.

    Returns
    -------
    dict[str, int]
        The number of rows written to each of the four tables.

    Raises
    ------
    Vs30Error
        If ``database`` is ``curated`` itself, which is then not touched; if
        ``curated`` is not the curated database of a build of this version
        of the shape, or has no run of curation; if the site context is of
        another build than ``curated``; if the run's time is not
        written in UTC, or its settings are not JSON or hold an absolute
        path; if a row does not
        hold to the shape of the file (a word of no closed set, a value on a
        row without an estimate or none on a row with one, a column of the
        other kind of test given, two rows of one test or of one
        combination, an estimate of a test without inputs, by a method that
        ``methods.METHODS`` does not have, or by a correlation of the other
        kind of test) or cannot be held by SQLite at all; or if a test lacks
        some of its estimates, naming the first such test; or if SQLite
        cannot write a row for another reason (a full disk, an error of the
        file), saying what it said. The file that was there stays, and no
        other is left.
    """
    if database.resolve() == curated.resolve():
        raise Vs30Error(
            f"{database} is the curated database itself; the Vs30 estimates go "
            "to a file of their own"
        )
    build_id, curation_started_at = _of_the_curated(curated)
    if site_context_build_id is not None and site_context_build_id != build_id:
        raise Vs30Error(
            f"the site context of the run is of the build {site_context_build_id} "
            f"and {curated} of the build {build_id}: only the databases of one "
            "build hold the same records"
        )
    build = schema.BuildInfo(
        build_id=build_id,
        package_version=run.package_version,
        git_commit=run.git_commit,
        built_at=run.made_at,
        catalog=f"curated.db build {build_id}",
        settings=run.settings,
    )
    tables = tables_of(VS30_ESTIMATES)
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        try:
            schema.create_shaped(
                temporary,
                VS30_ESTIMATES,
                build,
                tables=tables,
                words=WORDS,
                version=VERSION,
                roles=ROLES,
            )
        except ValueError as error:
            raise Vs30Error(
                f"the run cannot be recorded in the file of estimates: {error}"
            ) from error
        connection = schema.open_new(temporary)
        try:
            with connection:
                _insert(
                    connection,
                    _TABLE["vs30_run"],
                    [
                        (
                            1,
                            run.made_at,
                            run.package_version,
                            run.git_commit,
                            VERSION,
                            build_id,
                            curation_started_at,
                            site_context_build_id,
                            run.settings,
                            _recorded(parameters.max_profile_start_m),
                            _recorded(parameters.max_profile_gap_m),
                        )
                    ],
                )
                _insert(
                    connection,
                    _TABLE["vs30_method"],
                    [_VALUES_OF_A_METHOD(method) for method in methods.METHODS],
                )
                written_inputs, written_estimates = _write_in_step(
                    connection, inputs, estimates
                )
            _refuse_a_test_without_all_its_estimates(connection)
            faults, orphans = schema.shape_faults(connection, tables)
        finally:
            connection.close()
        if faults or orphans:
            raise Vs30Error(
                "the file of estimates does not hold to its shape: columns of "
                f"another type {faults[:10]}; rows that name a row that does not "
                f"exist {orphans[:10]}"
            )
    return {
        "vs30_run": 1,
        "vs30_method": len(methods.METHODS),
        "vs30_input": written_inputs,
        "vs30_estimate": written_estimates,
    }


def _recorded(limit_m: float) -> float | None:
    """Give a limit on a profile as ``vs30_run`` records it.

    Parameters
    ----------
    limit_m : float
        The limit: a number above 0, or ``inf`` for no limit.

    Returns
    -------
    float | None
        The limit; None, an empty value, for no limit.
    """
    return None if math.isinf(limit_m) else limit_m


def _of_the_curated(curated: Path) -> tuple[str, str]:
    """Give a curated database's build id and when its curation began, or refuse it.

    Parameters
    ----------
    curated : Path
        The database said to be curated.

    Returns
    -------
    tuple[str, str]
        Its build id, and the ``started_at`` of its run of curation: of the
        row of ``curation_run`` of the greatest ``run_id`` (a curated
        database of the package has one). A curated database made again of
        one build keeps the build id, and not this.

    Raises
    ------
    Vs30Error
        If it is no database of the package, not the curated database of a
        build, or of another version of the shape; or if it has no run of
        curation (no row of ``curation_run``, or no such table).
    """
    found = schema.require(
        curated,
        released.CURATED,
        needed_for=f"the Vs30 estimates are made of the {released.CURATED} database",
        error=Vs30Error,
    )
    connection = connect_read_only(curated)
    try:
        latest = connection.execute(
            "SELECT started_at FROM curation_run ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
    except sqlite3.Error as error:
        raise Vs30Error(
            f"{curated} does not say which curation made it (curation_run): {error}"
        ) from error
    finally:
        connection.close()
    if latest is None:
        raise Vs30Error(
            f"{curated} does not say which curation made it: its curation_run has "
            "no row; make it again with `gex curate`"
        )
    return found.build_id, latest[0]


def _refuse_a_test_without_all_its_estimates(connection: sqlite3.Connection) -> None:
    """Refuse a file in which a test lacks some of its rows of estimates.

    With the key and the conditions of ``vs30_estimate`` (one row of a
    combination; a correlation of the test's kind; a Vs30 method), a test
    with as many rows as its kind's correlations times the Vs30 methods has
    one for every combination.

    Parameters
    ----------
    connection : sqlite3.Connection
        The file, its rows written.

    Raises
    ------
    Vs30Error
        If a test of ``vs30_input`` has another number of rows of
        ``vs30_estimate``: naming the first such test in the order of the key
        (kind, then id), its rows and how many tests lack rows.
    """
    expected = " ".join(
        f"WHEN '{kind}' THEN {correlations * vs30_methods}"
        for kind, (correlations, vs30_methods) in _ESTIMATES_OF_A_TEST.items()
    )
    lacking = (
        "SELECT vs30_input.test_kind, vs30_input.test_id,"
        " count(vs30_estimate.test_id) AS estimates"
        " FROM vs30_input LEFT JOIN vs30_estimate"
        " ON vs30_estimate.test_kind = vs30_input.test_kind"
        " AND vs30_estimate.test_id = vs30_input.test_id"
        " GROUP BY vs30_input.test_kind, vs30_input.test_id"
        f" HAVING estimates != CASE vs30_input.test_kind {expected} END"
    )
    first = connection.execute(
        f"{lacking} ORDER BY vs30_input.test_kind, vs30_input.test_id LIMIT 1"
    ).fetchone()
    if first is None:
        return
    (tests,) = connection.execute(f"SELECT count(*) FROM ({lacking})").fetchone()
    kind, test_id, estimates = first
    correlations, vs30_methods = _ESTIMATES_OF_A_TEST[kind]
    raise Vs30Error(
        f"the estimates are not complete: the {kind} {test_id} has {estimates} "
        f"rows of vs30_estimate, not {correlations * vs30_methods} ({correlations} "
        f"correlations by {vs30_methods} Vs30 methods); {tests} test(s) in all "
        "lack rows"
    )


def _write_in_step(
    connection: sqlite3.Connection,
    inputs: Iterable[InputRow],
    estimates: Iterable[tuple[str, int, Estimate]],
) -> tuple[int, int]:
    """Insert the inputs and the estimates, each input before the estimates of its test.

    Parameters
    ----------
    connection : sqlite3.Connection
        The file, in a transaction.
    inputs : Iterable[InputRow]
        The rows of inputs.
    estimates : Iterable[tuple[str, int, Estimate]]
        Each estimate with the kind and the id of its test.

    Returns
    -------
    tuple[int, int]
        The number of inputs and of estimates inserted.

    Raises
    ------
    Vs30Error
        If a row does not hold to the shape of its table.
    """
    remaining: Iterator[InputRow] = iter(inputs)
    taken: set[tuple[str, int]] = set()
    waiting_inputs: list[tuple] = []
    waiting_estimates: list[tuple] = []
    written_inputs = written_estimates = 0

    def write_waiting() -> None:
        """Insert the rows that wait, the inputs first: the estimates name them.

        Raises
        ------
        Vs30Error
            If a row does not hold to the shape of its table.
        """
        nonlocal written_inputs, written_estimates
        _insert(connection, _TABLE["vs30_input"], waiting_inputs)
        _insert(connection, _TABLE["vs30_estimate"], waiting_estimates)
        written_inputs += len(waiting_inputs)
        written_estimates += len(waiting_estimates)
        waiting_inputs.clear()
        waiting_estimates.clear()

    def take_input() -> bool:
        """Take the next row of inputs, and write what waits once a batch waits.

        Returns
        -------
        bool
            Whether there was a row to take.

        Raises
        ------
        Vs30Error
            If a row that is written does not hold to the shape of its table.
        """
        row = next(remaining, None)
        if row is None:
            return False
        taken.add((row.test_kind, row.test_id))
        waiting_inputs.append(_VALUES_OF_AN_INPUT(row))
        if len(waiting_inputs) >= _BATCH_ROWS:
            write_waiting()
        return True

    for test_kind, test_id, estimate in estimates:
        # The inputs are taken up to the estimate's own; an estimate of a test
        # that has none takes them all, and is refused when it is written.
        while (test_kind, test_id) not in taken:
            if not take_input():
                break
        waiting_estimates.append(
            (test_kind, test_id, *_VALUES_OF_AN_ESTIMATE(estimate))
        )
        if len(waiting_estimates) >= _BATCH_ROWS:
            write_waiting()
    while take_input():
        pass
    write_waiting()
    return written_inputs, written_estimates


def _insert(
    connection: sqlite3.Connection, table: released.Table, rows: Sequence[tuple]
) -> None:
    """Insert rows into a table of the file.

    Parameters
    ----------
    connection : sqlite3.Connection
        The file.
    table : shape.Table
        The table, as it is declared.
    rows : Sequence[tuple]
        The rows, each with a value for every column in the declared order.

    Raises
    ------
    Vs30Error
        If a row does not hold to the shape of the table (a constraint), or
        SQLite cannot hold or bind one of its values (an integer beyond 64
        bits, a value of a type it does not take); or if SQLite cannot write
        the rows for another reason (a full disk, an error of the file),
        saying what it said. Each with the keys of the first and the last row
        of the batch.
    """
    if not rows:
        return
    columns = [column.name for column in table.columns]
    at = [columns.index(name) for name in table.key]
    try:
        connection.executemany(
            f"INSERT INTO {table.name} ({', '.join(columns)})"
            f" VALUES ({placeholders(columns)})",
            rows,
        )
    except _OF_A_ROW as error:
        first, last = ([row[index] for index in at] for row in (rows[0], rows[-1]))
        raise Vs30Error(
            f"a row of {table.name} does not hold to the shape of the file "
            f"({type(error).__name__}: {error}), in the rows from {first} to {last}"
        ) from error
    except sqlite3.Error as error:
        first, last = ([row[index] for index in at] for row in (rows[0], rows[-1]))
        raise Vs30Error(
            f"the rows of {table.name} from {first} to {last} could not be "
            f"written: SQLite said {type(error).__name__}: {error}"
        ) from error
