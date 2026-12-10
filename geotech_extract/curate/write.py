"""Write the curated database from the as-extracted rows and the decisions.

The curated database is built whole under a temporary name: the rows of
the tests that stand are copied from the as-extracted database, each under
the record that holds it now and with the values chosen for it, and the
decisions go into the curation tables. It takes its place only when it has
passed its checks, one of which is that every id of the as-extracted
database resolves: to a row, to the test it was folded into, or to the
reason it was left out.

Where it sits in a run: ``run.curate`` calls :func:`write` once every pass
of ``gex curate`` has ended, with a temporary name for the database;
``run._written_together`` then puts it in place with the reports. It makes
the empty database with ``schema.create``, attaches ``as_extracted.db``
read-only and copies from it, links each value of a sounding to the finding
that gave it by the rule of ``db/findings.py`` (``findings.column_of``,
``findings.is_the_value_of``), and checks the result with
``schema.shape_faults`` and :func:`_unresolved`.

When you would change it: when curation makes a new kind of decision, or
``db/shape.py`` gives a new column to a table whose columns are named here.
The columns of ``borehole``, of ``cpt_reading`` (``picture.TRACE_COLUMNS``),
of ``value_source`` and of the tables of curation's decisions are named
here one by one; the other tables are copied with the columns the shape
declares.

Be careful: the evidence of each decision is written as JSON with its keys
in order (``_json``; ``tests/curate/test_write.py``). A finding stays under
the record it was read under, also where that record was merged
(docs/methods/curation.md, rule 9). The tables ``retired_id`` and
``id_registry`` are copied whole from ``as_extracted.db``, so that an id
can be looked up in either database. A column that the shape adds to a
table named here one by one, and that is not added here, stays empty in
``curated.db`` and nothing says so (one that may not be empty stops the
write). ``tests/db/test_shape.py`` lists the columns of ``cpt_reading``, so
a new one fails it, but no test compares them with
``picture.TRACE_COLUMNS``.
"""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from geotech_extract.curate.picture import TRACE_COLUMNS, SheetKey
from geotech_extract.curate.state import (
    BOREHOLE,
    CPT,
    DILATOMETER,
    PROFILE,
    State,
)
from geotech_extract.db import findings, schema, shape
from geotech_extract.db.soundings import as_stored
from geotech_extract.fileio import atomic_path
from geotech_extract.sql import read_only_uri

_CHANNEL_OF = {"u2_mpa": shape.PORE_PRESSURE}
"""The channel that each column of the readings that may be emptied is."""

_VALUES_WITH_A_FINDING = (
    "measured_gwl_m",
    "assumed_gwl_m",
    "collapse_depth_m",
    "predrill_depth_m",
    "cone_area_ratio",
    "termination_class",
)
"""The columns of a sounding that a finding gives (each with its kind or
its words, which are not linked by themselves)."""


class CurationError(RuntimeError):
    """Raised when a curated database that was written does not pass its checks."""


def _json(evidence: Mapping[str, object]) -> str | None:
    """Write what a rule compared.

    Parameters
    ----------
    evidence : Mapping[str, object]
        What was compared.

    Returns
    -------
    str or None
        Compact JSON with its keys in order; None for nothing.
    """
    if not evidence:
        return None
    return json.dumps(evidence, sort_keys=True, separators=(",", ":"), default=float)


def _columns(table: str, but: tuple[str, ...] = ()) -> list[str]:
    """Name the columns of a table.

    Parameters
    ----------
    table : str
        A table of the shape.
    but : tuple[str, ...], optional
        Columns to leave out.

    Returns
    -------
    list[str]
        The columns, in order.
    """
    return [
        column.name for column in shape.table(table).columns if column.name not in but
    ]


def _copy_the_records(connection: sqlite3.Connection, state: State) -> None:
    """Write the records: all but the rejected, each with where it was merged.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions.
    """
    connection.execute(
        "CREATE TEMP TABLE merged_into (record_id INTEGER PRIMARY KEY, into_id INTEGER)"
    )
    connection.executemany(
        "INSERT INTO merged_into VALUES (?, ?)",
        [(record, merged.into) for record, merged in state.merged.items()],
    )
    connection.execute("CREATE TEMP TABLE rejected (record_id INTEGER PRIMARY KEY)")
    connection.executemany(
        "INSERT INTO rejected VALUES (?)",
        [(record,) for record in state.rejected_records],
    )
    columns = _columns("record", ("merged_into_record_id",))
    connection.execute(
        f"INSERT INTO record ({', '.join(columns)}, merged_into_record_id)"
        f" SELECT {', '.join(f'r.{column}' for column in columns)}, m.into_id"
        " FROM source.record r LEFT JOIN merged_into m USING (record_id)"
        " WHERE r.record_id NOT IN (SELECT record_id FROM rejected)"
    )


def _copy_the_soundings(connection: sqlite3.Connection, state: State) -> None:
    """Write the soundings that stand, with their readings and their values.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions.

    Raises
    ------
    CurationError
        If a column is held empty that is no channel that may be.
    """
    standing = [
        (sheet.cpt_id, state.holder((CPT, sheet.cpt_id)), sheet)
        for sheet in state.picture.sheets
        if sheet.cpt_id is not None and state.standing((CPT, sheet.cpt_id))
    ]
    connection.execute(
        "CREATE TEMP TABLE standing_cpt (cpt_id INTEGER PRIMARY KEY, record_id INTEGER)"
    )
    connection.executemany(
        "INSERT INTO standing_cpt VALUES (?, ?)",
        [(cpt_id, record_id) for cpt_id, record_id, _ in standing],
    )
    columns = _columns("cpt", ("cpt_id", "record_id"))
    connection.execute(
        f"INSERT INTO cpt (cpt_id, record_id, {', '.join(columns)})"
        f" SELECT c.cpt_id, s.record_id, {', '.join(f'c.{name}' for name in columns)}"
        " FROM source.cpt c JOIN standing_cpt s USING (cpt_id)"
    )
    for cpt_id, _, sheet in standing:
        given = state.given.get(sheet.key)
        if given:
            connection.execute(
                f"UPDATE cpt SET {', '.join(f'{column} = ?' for column in given)}"
                " WHERE cpt_id = ?",
                (*(value for value, _ in given.values()), cpt_id),
            )
    connection.execute("CREATE TEMP TABLE emptied (cpt_id INTEGER PRIMARY KEY)")
    for cpt_id, channels in state.emptied.items():
        unknown = set(channels) - set(_CHANNEL_OF)
        if unknown:
            raise CurationError(
                f"sounding {cpt_id} has {sorted(unknown)} held empty, which is no "
                f"channel that may be: {sorted(_CHANNEL_OF)}"
            )
        if state.standing((CPT, cpt_id)):
            connection.execute("INSERT INTO emptied VALUES (?)", (cpt_id,))
            connection.executemany(
                "INSERT INTO emptied_channel (cpt_id, channel, constant_value_mpa,"
                " reading_count) VALUES (?, ?, ?, ?)",
                [
                    (cpt_id, _CHANNEL_OF[column], value, count)
                    for column, (value, count) in channels.items()
                ],
            )
    kept = ", ".join(f"r.{column}" for column in TRACE_COLUMNS[:-1])
    connection.execute(
        f"INSERT INTO cpt_reading (cpt_id, reading_number, {', '.join(TRACE_COLUMNS)})"
        f" SELECT r.cpt_id, r.reading_number, {kept},"
        " CASE WHEN e.cpt_id IS NULL THEN r.u2_mpa END"
        " FROM source.cpt_reading r JOIN standing_cpt s USING (cpt_id)"
        " LEFT JOIN emptied e USING (cpt_id)"
    )
    columns = _columns("cpt_trace_source")
    connection.execute(
        f"INSERT INTO cpt_trace_source ({', '.join(columns)})"
        f" SELECT {', '.join(f't.{name}' for name in columns)}"
        " FROM source.cpt_trace_source t JOIN standing_cpt s USING (cpt_id)"
    )


def _copy_the_boreholes(connection: sqlite3.Connection, state: State) -> None:
    """Write the boreholes that stand, each part from the reading that gives it.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions, with the parts of each borehole that stands.

    Raises
    ------
    CurationError
        If a borehole that stands has no parts named.
    """
    # Every reading as read, standing or not: the parts are taken from them.
    as_read = {hole.borehole_id: hole for hole in state.picture.holes}

    def of(giver: int | None, name: str) -> object:
        """Give a value of the reading a part is taken from.

        Parameters
        ----------
        giver : int or None
            The reading.
        name : str
            The attribute of the reading (a column of ``borehole``) that
            holds the value.

        Returns
        -------
        object
            The value; None if no reading gives the part.
        """
        return None if giver is None else getattr(as_read[giver], name)

    connection.execute(
        "CREATE TEMP TABLE part_from (part TEXT, borehole_id INTEGER, from_id INTEGER,"
        " PRIMARY KEY (part, from_id))"
    )
    for hole in state.picture.holes:
        number = hole.borehole_id
        if not state.standing((BOREHOLE, number)):
            continue
        parts = state.parts.get(number)
        if parts is None:
            raise CurationError(f"borehole {number} stands and has no parts named")
        connection.execute(
            "INSERT INTO borehole (borehole_id, record_id, source_file,"
            " source_file_kind, spt_source_file, soil_source_file,"
            " hammer_efficiency_percent, measured_gwl_m, borehole_diameter_mm,"
            " casing_diameter_mm) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                number,
                state.holder((BOREHOLE, number)),
                hole.source_file,
                hole.kind,
                of(parts.tests_from, "source_file"),
                of(parts.layers_from, "source_file"),
                of(parts.efficiency_from, "hammer_efficiency_percent"),
                of(parts.level_from, "measured_gwl_m"),
                of(parts.diameter_from, "borehole_diameter_mm"),
                of(parts.casing_from, "casing_diameter_mm"),
            ),
        )
        connection.executemany(
            "INSERT INTO part_from VALUES (?, ?, ?)",
            [
                (part, number, giver)
                for part, giver in (
                    ("tests", parts.tests_from),
                    ("layers", parts.layers_from),
                    ("density", parts.density_from),
                    ("level", parts.level_from),
                    ("efficiency", parts.efficiency_from),
                    ("diameter", parts.diameter_from),
                    ("casing", parts.casing_from),
                )
                if giver is not None
            ],
        )
    for table, part in (
        ("spt_test", "tests"),
        ("soil_layer", "layers"),
        ("soil_layer_type", "layers"),
        ("density_layer", "density"),
    ):
        columns = _columns(table, ("borehole_id",))
        connection.execute(
            f"INSERT INTO {table} (borehole_id, {', '.join(columns)})"
            f" SELECT p.borehole_id, {', '.join(f't.{name}' for name in columns)}"
            f" FROM source.{table} t JOIN part_from p"
            " ON p.part = ? AND p.from_id = t.borehole_id",
            (part,),
        )


def _link_the_boreholes(connection: sqlite3.Connection) -> None:
    """Link each borehole's level and efficiency to the finding that gave it.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``,
        after the boreholes and the findings are written.

    Notes
    -----
    The link that the as-extracted database has for the reading a part is
    taken from is carried to the borehole that stands.
    """
    connection.execute(
        "INSERT INTO value_source (test_kind, test_id, finding_id, quantity)"
        " SELECT ?, p.borehole_id, v.finding_id, v.quantity"
        " FROM source.value_source v JOIN part_from p ON p.from_id = v.test_id"
        " AND ((v.quantity = ? AND p.part = 'level')"
        " OR (v.quantity = ? AND p.part = 'efficiency'))"
        " WHERE v.test_kind = ?",
        (BOREHOLE, shape.GROUNDWATER_LEVEL, shape.HAMMER_EFFICIENCY, BOREHOLE),
    )


def _copy_standing(
    connection: sqlite3.Connection,
    state: State,
    kind: str,
    tests: Sequence[Any],
    readings: str,
) -> None:
    """Write the tests of a kind that stand, with their readings.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions.
    kind : str
        ``velocity_profile`` or ``dilatometer``.
    tests : Sequence[Any]
        Every test of the kind that was read, standing or not.
    readings : str
        The table of their readings.

    Notes
    -----
    Each test is written under the record that holds it now. The ids of
    those that stand are left in the temporary table ``standing_<kind>``.
    """
    key = shape.kind_of_test(kind).id_column
    standing = f"standing_{kind}"
    connection.execute(
        f"CREATE TEMP TABLE {standing} ({key} INTEGER PRIMARY KEY, record_id INTEGER)"
    )
    connection.executemany(
        f"INSERT INTO {standing} VALUES (?, ?)",
        [
            (number, state.holder((kind, number)))
            for number in (getattr(test, key) for test in tests)
            if state.standing((kind, number))
        ],
    )
    table = shape.kind_of_test(kind).table
    columns = _columns(table, (key, "record_id"))
    connection.execute(
        f"INSERT INTO {table} ({key}, record_id, {', '.join(columns)})"
        f" SELECT t.{key}, s.record_id, {', '.join(f't.{name}' for name in columns)}"
        f" FROM source.{table} t JOIN {standing} s USING ({key})"
    )
    columns = _columns(readings)
    connection.execute(
        f"INSERT INTO {readings} ({', '.join(columns)})"
        f" SELECT {', '.join(f'r.{name}' for name in columns)}"
        f" FROM source.{readings} r JOIN {standing} s USING ({key})"
    )


def _link_the_dilatometers(connection: sqlite3.Connection) -> None:
    """Link each value beside a dilatometer test to the finding that gave it.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``,
        after the dilatometer tests and the findings are written.

    Notes
    -----
    A test that stands holds the values its own file gave it, so the links
    that the as-extracted database has for it are carried as they are. The
    links of a test that another stands for are not: what its file states
    stays a finding.
    """
    connection.execute(
        "INSERT INTO value_source (test_kind, test_id, finding_id, quantity)"
        " SELECT v.test_kind, v.test_id, v.finding_id, v.quantity"
        " FROM source.value_source v JOIN standing_dilatometer s"
        " ON s.dilatometer_id = v.test_id WHERE v.test_kind = ?",
        (DILATOMETER,),
    )


def _copy_the_findings(connection: sqlite3.Connection, state: State) -> None:
    """Write every finding of a record that has a row, and link the values.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions.

    Raises
    ------
    CurationError
        If a sounding holds a value that another sheet gave it and no
        finding of that sheet holds the value.

    Notes
    -----
    A finding stays under the record it was read under, also where that
    record is merged: it says where it was read. A value of a sounding is
    linked to the first finding, of the sheet that states it, that holds
    it (the rule of :mod:`geotech_extract.db.findings`). A value of a
    sounding's own sheet with no such finding has no link.
    """
    columns = _columns("finding")
    connection.execute(
        f"INSERT INTO finding ({', '.join(columns)})"
        f" SELECT {', '.join(f'f.{name}' for name in columns)} FROM source.finding f"
        " WHERE f.record_id NOT IN (SELECT record_id FROM rejected)"
    )
    of_sheet: dict[SheetKey, list[dict]] = {}
    for (
        finding_id,
        record_id,
        file,
        sheet,
        quantity,
        value,
        kind,
        written,
    ) in connection.execute(
        "SELECT finding_id, record_id, source_file, source_sheet, quantity, value,"
        " kind, value_as_written FROM source.finding WHERE test_kind = ?"
        " ORDER BY finding_id",
        (CPT,),
    ):
        # In the form the soundings have their sheets in.
        of_sheet.setdefault(
            (record_id, file, as_stored(sheet) if sheet else ""), []
        ).append(
            {
                "finding_id": finding_id,
                "quantity": quantity,
                "value": value,
                "kind": kind,
                "value_as_written": written,
            }
        )
    links = []
    without = []
    for sheet in state.picture.sheets:
        if sheet.cpt_id is None or not state.standing((CPT, sheet.cpt_id)):
            continue
        held = state.values_of(sheet)
        given = state.given.get(sheet.key, {})
        for column in _VALUES_WITH_A_FINDING:
            if held[column] is None:
                continue
            giver = given[column][1] if column in given else sheet.key
            for finding in of_sheet.get(giver, []):
                if findings.column_of(
                    finding["quantity"], finding["kind"]
                ) == column and findings.is_the_value_of(held, finding):
                    links.append(
                        (CPT, sheet.cpt_id, finding["finding_id"], finding["quantity"])
                    )
                    break
            else:
                if column in given:
                    without.append((sheet.cpt_id, column, held[column], giver))
    if without:
        raise CurationError(
            f"{len(without)} values of soundings were given by a sheet of which no "
            f"finding holds them (sounding, column, value, sheet): {without[:10]}"
        )
    connection.executemany(
        "INSERT INTO value_source (test_kind, test_id, finding_id, quantity)"
        " VALUES (?, ?, ?, ?)",
        links,
    )


def _write_the_decisions(
    connection: sqlite3.Connection, state: State, run: Mapping[str, str]
) -> None:
    """Write what curation decided, and what the run was.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.
    state : State
        The decisions.
    run : Mapping[str, str]
        The run: ``started_at``, ``finished_at``, ``package_version``,
        ``git_commit`` and ``settings``.
    """
    connection.execute(
        "INSERT INTO curation_run (run_id, started_at, finished_at, package_version,"
        " git_commit, settings) VALUES (1, ?, ?, ?, ?, ?)",
        tuple(
            run[name]
            for name in (
                "started_at",
                "finished_at",
                "package_version",
                "git_commit",
                "settings",
            )
        ),
    )
    connection.executemany(
        "INSERT INTO merged_test (test_kind, merged_test_id, into_test_id, rule,"
        " evidence) VALUES (?, ?, ?, ?, ?)",
        [
            (kind, number, folded.into, folded.rule, _json(folded.evidence))
            for (kind, number), folded in state.folded.items()
        ],
    )
    connection.executemany(
        "INSERT INTO merged_record (merged_record_id, into_record_id, rule,"
        " distance_m, evidence) VALUES (?, ?, ?, ?, ?)",
        [
            (
                record,
                merged.into,
                merged.rule,
                merged.distance_m,
                _json(merged.evidence),
            )
            for record, merged in state.merged.items()
        ],
    )
    connection.executemany(
        "INSERT INTO rejected_test (test_kind, test_id, record_id, reason, detail)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            (kind, number, rejected.record_id, rejected.reason, _json(rejected.detail))
            for (kind, number), rejected in state.rejected.items()
        ],
    )
    connection.executemany(
        "INSERT INTO rejected_record (record_id, reason, tests_rejected)"
        " VALUES (?, ?, ?)",
        [
            (record, shape.EVERY_TEST_REJECTED, count)
            for record, count in state.rejected_records.items()
        ],
    )
    for table in ("retired_id", "id_registry"):
        connection.execute(f"INSERT INTO {table} SELECT * FROM source.{table}")


def _unresolved(connection: sqlite3.Connection) -> list[tuple[str, int, int]]:
    """List the ids of the as-extracted database that do not resolve to one thing.

    Parameters
    ----------
    connection : sqlite3.Connection
        The new database, with the as-extracted one attached as ``source``.

    Returns
    -------
    list[tuple[str, int, int]]
        The kind and the id of each record or test that is not exactly
        one of: a row; a row of ``merged_test`` whose test is a row; a row
        of ``rejected_test`` (for a record: of ``rejected_record``); and
        in how many of these ways it resolves. Also each merged record
        that points at a record that is itself merged or has no row, or
        whose row and whose merge do not say the same; each test left
        under a merged record; and each link of a value to a finding for
        a test that is no row.
    """
    faults = []
    for test in shape.TESTS:
        kind, table, column = test.kind, test.table, test.id_column
        faults.extend(
            connection.execute(
                f"SELECT ?, s.{column}, (r.{column} IS NOT NULL)"
                " + (m.merged_test_id IS NOT NULL AND i.{column} IS NOT NULL)"
                " + (x.test_id IS NOT NULL) AS ways"
                f" FROM source.{table} s"
                f" LEFT JOIN main.{table} r USING ({column})"
                " LEFT JOIN merged_test m ON m.test_kind = ?"
                f" AND m.merged_test_id = s.{column}"
                f" LEFT JOIN main.{table} i ON i.{column} = m.into_test_id"
                " LEFT JOIN rejected_test x ON x.test_kind = ?"
                f" AND x.test_id = s.{column}"
                " WHERE ways != 1".replace("{column}", column),
                (kind, kind, kind),
            ).fetchall()
        )
    faults.extend(
        connection.execute(
            "SELECT 'record', s.record_id,"
            " (r.record_id IS NOT NULL) + (x.record_id IS NOT NULL) AS ways"
            " FROM source.record s LEFT JOIN main.record r USING (record_id)"
            " LEFT JOIN rejected_record x USING (record_id) WHERE ways != 1"
        ).fetchall()
    )
    faults.extend(
        connection.execute(
            "SELECT 'record', r.record_id, 0 FROM main.record r"
            " LEFT JOIN main.record i ON i.record_id = r.merged_into_record_id"
            " WHERE r.merged_into_record_id IS NOT NULL"
            " AND (i.record_id IS NULL OR i.merged_into_record_id IS NOT NULL)"
        ).fetchall()
    )
    # The record's own column and the table of merges say the same.
    faults.extend(
        connection.execute(
            "SELECT 'merged record', r.record_id, 0 FROM main.record r"
            " LEFT JOIN merged_record m ON m.merged_record_id = r.record_id"
            " WHERE r.merged_into_record_id IS NOT m.into_record_id"
        ).fetchall()
    )
    for test in shape.TESTS:
        kind, table, column = test.kind, test.table, test.id_column
        # No test is left under a record that is merged into another.
        faults.extend(
            connection.execute(
                f"SELECT ?, t.{column}, 0 FROM main.{table} t"
                " JOIN main.record r USING (record_id)"
                " WHERE r.merged_into_record_id IS NOT NULL",
                (f"{kind} under a merged record",),
            ).fetchall()
        )
        # A value is linked to a finding for a test that is a row.
        faults.extend(
            connection.execute(
                "SELECT ?, v.test_id, 0 FROM value_source v"
                f" LEFT JOIN main.{table} t ON t.{column} = v.test_id"
                f" WHERE v.test_kind = ? AND t.{column} IS NULL",
                (f"link of a {kind} that is no row", kind),
            ).fetchall()
        )
    return faults


def write(
    database: Path, as_extracted: Path, state: State, run: Mapping[str, str]
) -> dict[str, int]:
    """Write the curated database.

    Parameters
    ----------
    database : Path
        Where the database goes. One that is there is replaced, whole,
        when the new one has passed its checks.
    as_extracted : Path
        The as-extracted database that the state is of. It is read, never
        changed.
    state : State
        What stands and what was decided.
    run : Mapping[str, str]
        The run of curation: ``started_at`` and ``finished_at`` (UTC),
        ``package_version``, ``git_commit`` and ``settings`` (JSON).

    Returns
    -------
    dict[str, int]
        The number of rows written to each table.

    Raises
    ------
    CurationError
        If the database that was written holds a value of another type
        than its column declares or a row that names a row that does not
        exist, or if an id of the as-extracted database does not resolve.
        The database that was there stays.
    """
    build = schema.read_build_info(as_extracted)
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        schema.create(temporary, shape.CURATED, build)
        connection = schema.open_new(temporary)
        try:
            connection.execute(
                "ATTACH DATABASE ? AS source",
                (read_only_uri(as_extracted),),
            )
            with connection:
                _copy_the_records(connection, state)
                _copy_the_soundings(connection, state)
                _copy_the_boreholes(connection, state)
                _copy_standing(
                    connection,
                    state,
                    PROFILE,
                    state.picture.profiles,
                    "velocity_reading",
                )
                _copy_standing(
                    connection,
                    state,
                    DILATOMETER,
                    state.picture.dilatometers,
                    "dilatometer_reading",
                )
                _copy_the_findings(connection, state)
                _link_the_boreholes(connection)
                _link_the_dilatometers(connection)
                _write_the_decisions(connection, state, run)
            unresolved = _unresolved(connection)
            counts = {
                table.name: connection.execute(
                    f"SELECT count(*) FROM main.{table.name}"
                ).fetchone()[0]
                for table in shape.tables_of(shape.CURATED)
            }
            connection.execute("DETACH DATABASE source")
            faults, orphans = schema.shape_faults(connection)
        finally:
            connection.close()
        if unresolved or faults or orphans:
            raise CurationError(
                "the curated database that was written does not pass its checks: "
                f"{len(unresolved)} ids that do not resolve to one thing (kind, id, "
                f"the ways it resolves) {unresolved[:10]}; {len(faults)} columns of "
                f"another type {faults[:10]}; {len(orphans)} rows that name a row "
                f"that does not exist {orphans[:10]}"
            )
    return counts
