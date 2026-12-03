"""The file of Vs30 estimates: made whole or not at all, from the rows of the estimates."""

import collections
import dataclasses
import math
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.curate import run as curation
from geotech_extract.db import schema
from geotech_extract.parameters import curation_parameters, vs30_parameters
from geotech_extract.vs30 import methods, store
from geotech_extract.vs30 import shape as vs30_shape
from geotech_extract.vs30.estimate import (
    ESTIMATED,
    FAILED,
    NOT_ELIGIBLE,
    Estimate,
    InputRow,
    estimates_of_a_borehole,
    estimates_of_a_sounding,
)
from geotech_extract.vs30.inputs import SptTest
from tests.curate.making import DEPTHS, Extracted, trace
from tests.vs30.making import borehole_of, soil_log, sounding_of, uniform_sounding

RUN = store.RunInfo(
    made_at="2026-12-03T01:02:03Z",
    package_version="0.9.0",
    git_commit="abc1234",
    settings='{"min_readings": 2, "profile_ln_stddev": 0.2}',
)
PARAMETERS = vs30_parameters(load_defaults()["parameters"])
CPT_ID, BOREHOLE_ID, RECORD_ID = 20_000_001, 30_000_001, 10_000_001

Tests = list[tuple[InputRow, tuple[Estimate, ...]]]


@pytest.fixture(scope="module")
def build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder with an as-extracted database and the curated database made of it."""
    folder = tmp_path_factory.mktemp("build")
    extracted = Extracted(folder)
    record = extracted.record(7)
    extracted.sounding(record, "CPT_7.csv", None, trace(DEPTHS))
    extracted.connection.commit()
    extracted.connection.close()
    curation.curate(
        extracted.path,
        folder / "curated.db",
        folder / "reports",
        curation_parameters(load_defaults()["parameters"]),
        "0.9.0",
        "abc1234",
    )
    return folder


def _tests() -> Tests:
    """A sounding to 12 m and a borehole to 7.5 m, each with every combination."""
    sounding = sounding_of(
        uniform_sounding(3.0, 0.03, 0.2, to_depth_m=12.0),
        cpt_id=CPT_ID,
        record_id=RECORD_ID,
        measured_water_depth_m=1.0,
    )
    borehole = borehole_of(
        SptTest(1.5, 8.0, None),
        SptTest(3.0, 12.0, None),
        SptTest(4.5, None, "refused after 30 blows"),
        SptTest(6.0, 0.0, None),
        SptTest(7.5, 45.0, None),
        layers=soil_log((0.0, "sand"), (3.5, ("silt", "clay"))),
        borehole_id=BOREHOLE_ID,
        record_id=RECORD_ID,
    )
    return [
        estimates_of_a_sounding(sounding, PARAMETERS),
        estimates_of_a_borehole(borehole, PARAMETERS),
    ]


def _inputs(tests: Tests) -> Iterator[InputRow]:
    return (row for row, _ in tests)


def _estimates(tests: Tests) -> Iterator[tuple[str, int, Estimate]]:
    return (
        (row.test_kind, row.test_id, estimate)
        for row, estimates in tests
        for estimate in estimates
    )


def _write(database: Path, build: Path, tests: Tests) -> dict[str, int]:
    return store.write(
        database,
        curated=build / "curated.db",
        site_context_build_id=None,
        run=RUN,
        parameters=PARAMETERS,
        inputs=_inputs(tests),
        estimates=_estimates(tests),
    )


def _query(database: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def _values(row: InputRow | Estimate | methods.Method) -> tuple:
    return tuple(getattr(row, field.name) for field in dataclasses.fields(row))


def test_a_file_is_written_and_read_back_row_for_row(
    tmp_path: Path, build: Path
) -> None:
    tests = _tests()
    database = tmp_path / "databases" / "vs30_estimates.db"

    counts = _write(database, build, tests)

    assert counts == {
        "vs30_run": 1,
        "vs30_method": 12,
        "vs30_input": 2,
        "vs30_estimate": 27,
    }
    assert _query(database, "select * from vs30_input order by test_id") == [
        _values(row) for row, _ in tests
    ]
    written = {row[:4]: row for row in _query(database, "select * from vs30_estimate")}
    expected = {
        (kind, test_id, estimate.vs_method, estimate.vs30_method): (
            kind,
            test_id,
            *_values(estimate),
        )
        for kind, test_id, estimate in _estimates(tests)
    }
    assert written == expected
    # Both kinds of outcome are in it, with and without a value.
    outcomes = {row[4] for row in written.values()}
    assert outcomes == {"estimated", "not eligible"}
    assert _query(database, "select * from vs30_method") == [
        _values(method) for method in methods.METHODS
    ]
    curated = schema.identity(build / "curated.db").build_id
    ((started,),) = _query(build / "curated.db", "select started_at from curation_run")
    assert _query(database, "select * from vs30_run") == [
        (
            1,
            RUN.made_at,
            "0.9.0",
            "abc1234",
            vs30_shape.VERSION,
            curated,
            started,
            None,
            RUN.settings,
            3.0,
            5.0,
        )
    ]


@pytest.mark.parametrize(
    ("start_m", "gap_m", "recorded"),
    [
        (2.5, 12.0, (2.5, 12.0)),
        (math.inf, 5.0, (None, 5.0)),
        (math.inf, math.inf, (None, None)),
    ],
)
def test_the_run_records_the_limits_it_used_and_no_limit_as_empty(
    tmp_path: Path, build: Path, start_m: float, gap_m: float, recorded: tuple
) -> None:
    database = tmp_path / "vs30_estimates.db"
    limits = dataclasses.replace(
        PARAMETERS, max_profile_start_m=start_m, max_profile_gap_m=gap_m
    )

    store.write(
        database,
        curated=build / "curated.db",
        site_context_build_id=None,
        run=RUN,
        parameters=limits,
        inputs=_inputs(_tests()),
        estimates=_estimates(_tests()),
    )

    assert _query(
        database, "select max_profile_start_m, max_profile_gap_m from vs30_run"
    ) == [recorded]


def test_the_run_names_the_build_of_its_site_context(
    tmp_path: Path, build: Path
) -> None:
    """The model's groundwater depths come from the site context of the same build."""
    curated = schema.identity(build / "curated.db").build_id
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    store.write(
        database,
        curated=build / "curated.db",
        site_context_build_id=curated,
        run=RUN,
        parameters=PARAMETERS,
        inputs=_inputs(tests),
        estimates=_estimates(tests),
    )

    assert _query(database, "select site_context_build_id from vs30_run") == [
        (curated,)
    ]


def test_a_site_context_of_another_build_is_refused(
    tmp_path: Path, build: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    with pytest.raises(store.Vs30Error, match="site context.*b-other"):
        store.write(
            database,
            curated=build / "curated.db",
            site_context_build_id="b-other",
            run=RUN,
            parameters=PARAMETERS,
            inputs=_inputs(tests),
            estimates=_estimates(tests),
        )

    assert list(tmp_path.iterdir()) == []


def _curated_with_runs(build: Path, folder: Path, *statements: str) -> Path:
    """Copy the curated database, and change its runs of curation by the statements."""
    curated = folder / "curated.db"
    shutil.copy(build / "curated.db", curated)
    connection = sqlite3.connect(curated)
    try:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()
    return curated


def test_the_run_names_the_latest_curation_of_the_curated_database(
    tmp_path: Path, build: Path
) -> None:
    """A curated database of the package has one run; of several, the last counts."""
    curated = _curated_with_runs(
        build,
        tmp_path,
        "insert into curation_run (run_id, started_at, finished_at,"
        " package_version, git_commit, settings) values"
        " (3, '2031-01-01T00:00:00Z', null, '0.9.0', 'abc1234', '{}'),"
        " (2, '2032-01-01T00:00:00Z', null, '0.9.0', 'abc1234', '{}')",
    )
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    store.write(
        database,
        curated=curated,
        site_context_build_id=None,
        run=RUN,
        parameters=PARAMETERS,
        inputs=_inputs(tests),
        estimates=_estimates(tests),
    )

    assert _query(database, "select curation_started_at from vs30_run") == [
        ("2031-01-01T00:00:00Z",)
    ]


def test_a_curated_database_without_a_run_of_curation_is_refused(
    tmp_path: Path, build: Path
) -> None:
    curated = _curated_with_runs(build, tmp_path, "delete from curation_run")
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    with pytest.raises(store.Vs30Error, match=r"curated\.db.*curation_run"):
        store.write(
            database,
            curated=curated,
            site_context_build_id=None,
            run=RUN,
            parameters=PARAMETERS,
            inputs=_inputs(tests),
            estimates=_estimates(tests),
        )

    assert not database.exists()


def test_the_file_says_what_it_is(tmp_path: Path, build: Path) -> None:
    database = tmp_path / "vs30_estimates.db"
    curated = schema.identity(build / "curated.db")

    _write(database, build, _tests())

    assert schema.identity(database) == schema.Identity(
        "vs30 estimates", vs30_shape.VERSION, curated.build_id
    )
    assert _query(
        database,
        "select package_version, git_commit, built_at, catalog, settings"
        " from build_info",
    ) == [
        (
            "0.9.0",
            "abc1234",
            RUN.made_at,
            f"curated.db build {curated.build_id}",
            RUN.settings,
        )
    ]


def test_its_dictionary_and_vocabulary_describe_every_column_and_word(
    tmp_path: Path, build: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"

    _write(database, build, _tests())

    tables = vs30_shape.tables_of(vs30_shape.VS30_ESTIMATES)
    assert set(
        _query(database, "select table_name, column_name from data_dictionary")
    ) == {(table.name, column.name) for table in tables for column in table.columns}
    for table in vs30_shape.OWN_TABLES:
        for column in table.columns:
            assert _query(
                database,
                "select declared_type, unit, description from data_dictionary"
                f" where table_name = '{table.name}'"
                f" and column_name = '{column.name}'",
            ) == [(column.type, column.unit or None, column.description)]
    assert {
        (table, column, word): meaning
        for table, column, word, meaning in _query(
            database, "select table_name, column_name, word, meaning from vocabulary"
        )
    } == dict(vs30_shape.WORDS)
    assert {
        name
        for (name,) in _query(
            database, "select name from sqlite_master where type = 'table'"
        )
    } == {table.name for table in tables}


def _estimate_changed(
    of_outcome: str, which: int = 0, /, **changes: Any
) -> Callable[[Tests], Tests]:
    """Change the first estimate of an outcome of the sounding (0) or the borehole (1)."""

    def changed(tests: Tests) -> Tests:
        tests = list(tests)
        row, estimates = tests[which]
        at = [estimate.outcome for estimate in estimates].index(of_outcome)
        new = dataclasses.replace(estimates[at], **changes)
        tests[which] = (row, (*estimates[:at], new, *estimates[at + 1 :]))
        return tests

    return changed


def _input_changed(which: int, **changes: Any) -> Callable[[Tests], Tests]:
    """Change the row of inputs of the sounding (0) or of the borehole (1)."""

    def changed(tests: Tests) -> Tests:
        tests = list(tests)
        row, estimates = tests[which]
        tests[which] = (dataclasses.replace(row, **changes), estimates)
        return tests

    return changed


_BROKEN = {
    "a correlation not in vs30_method": _estimate_changed(
        ESTIMATED, vs_method="nobody_2030"
    ),
    "a Vs30 method not in vs30_method": _estimate_changed(
        ESTIMATED, vs30_method="nobody_2030"
    ),
    "a value on a not eligible row": _estimate_changed(
        NOT_ELIGIBLE, vs30_m_per_s=250.0
    ),
    "a deviation on a not eligible row": _estimate_changed(NOT_ELIGIBLE, ln_stddev=0.2),
    "a not eligible row without a reason": _estimate_changed(NOT_ELIGIBLE, reason=None),
    "an estimate with a reason": _estimate_changed(ESTIMATED, reason="a reason"),
    "an estimate without a value": _estimate_changed(ESTIMATED, vs30_m_per_s=None),
    "an estimate without a deviation": _estimate_changed(ESTIMATED, ln_stddev=None),
    # SQLite keeps a NaN as nothing.
    "an estimate whose value is not a number": _estimate_changed(
        ESTIMATED, vs30_m_per_s=float("nan")
    ),
    "a failed row with a value": _estimate_changed(
        ESTIMATED, outcome=FAILED, reason="ValueError: x"
    ),
    "an outcome of no closed set": _estimate_changed(ESTIMATED, outcome="guessed"),
    "an input of a sounding with a hammer": _input_changed(
        0, hammer_energy_ratio_percent=60.0
    ),
    "an input of a sounding without its counts": _input_changed(
        0, readings_without_pore_pressure=None
    ),
    "an input of a borehole with a cone": _input_changed(1, net_area_ratio=0.8),
    "an input of a borehole without its counts": _input_changed(1, tests_unusable=None),
    "an input of a borehole without its count of gravel": _input_changed(
        1, tests_in_gravel=None
    ),
    "an input of a sounding with a count of the log": _input_changed(
        0, tests_in_a_gap_of_the_log=0
    ),
    "an origin of no closed set": _input_changed(0, water_depth_origin="guessed"),
    "a log that is neither had nor not": _input_changed(1, has_soil_log=2),
    "two rows of one test": lambda tests: [tests[0], *tests],
    "a sounding given an SPT correlation": _estimate_changed(
        ESTIMATED, vs_method="brandenberg_2010"
    ),
    "a borehole given a CPT correlation": _estimate_changed(
        NOT_ELIGIBLE, 1, vs_method="mcgann_2015"
    ),
    "a Vs30 method given as the correlation": _estimate_changed(
        ESTIMATED, vs_method="boore_2011"
    ),
    "a correlation given as the Vs30 method": _estimate_changed(
        ESTIMATED, vs30_method="mcgann_2015"
    ),
    # Errors of binding, not of a constraint: sqlite3 cannot hold the value.
    "an id beyond 64 bits": _input_changed(0, test_id=2**70),
    "a value of a type SQLite does not take": _input_changed(0, water_depth_m=object()),
}


@pytest.mark.parametrize("fault", list(_BROKEN))
def test_a_row_that_breaks_the_shape_leaves_no_file(
    tmp_path: Path, build: Path, fault: str
) -> None:
    database = tmp_path / "databases" / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match="does not hold to (the|its) shape"):
        _write(database, build, _BROKEN[fault](_tests()))

    assert not database.exists()
    assert list(database.parent.iterdir()) == []


class _FullDisk:
    """A connection on which every insert fails as on a full disk."""

    def executemany(self, sql: str, rows: Any) -> None:
        raise sqlite3.OperationalError("database or disk is full")


def test_an_insert_that_fails_for_another_reason_says_what_sqlite_said() -> None:
    """Not every error of SQLite is a row that breaks the shape."""
    (row, _), _ = _tests()
    table = vs30_shape.OWN_TABLES[2]
    assert table.name == "vs30_input"

    with pytest.raises(store.Vs30Error) as raised:
        store._insert(_FullDisk(), table, [_values(row)])  # ty: ignore[invalid-argument-type]

    said = str(raised.value)
    assert "does not hold to the shape" not in said
    assert "database or disk is full" in said
    assert "vs30_input" in said
    assert str(CPT_ID) in said


def test_an_estimate_of_a_test_without_inputs_leaves_no_file(
    tmp_path: Path, build: Path
) -> None:
    (sounding, _), (borehole, estimates) = _tests()
    database = tmp_path / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match="vs30_estimate"):
        store.write(
            database,
            curated=build / "curated.db",
            site_context_build_id=None,
            run=RUN,
            parameters=PARAMETERS,
            inputs=iter([sounding]),
            estimates=((borehole.test_kind, borehole.test_id, e) for e in estimates),
        )

    assert list(tmp_path.iterdir()) == []


def test_a_failed_outcome_has_a_reason_and_no_value(
    tmp_path: Path, build: Path
) -> None:
    row, estimates = _tests()[1]
    failed = tuple(
        Estimate(
            e.vs_method,
            e.vs30_method,
            FAILED,
            "ValueError: x",
            None,
            None,
            None,
            None,
            None,
            0,
        )
        for e in estimates
    )
    database = tmp_path / "vs30_estimates.db"

    _write(database, build, [(row, failed)])

    assert set(
        _query(database, "select outcome, reason, vs30_m_per_s from vs30_estimate")
    ) == {("failed", "ValueError: x", None)}


def test_a_file_that_is_there_is_replaced_only_by_a_whole_new_one(
    tmp_path: Path, build: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"
    _write(database, build, _tests())
    before = database.read_bytes()

    with pytest.raises(store.Vs30Error):
        _write(database, build, _BROKEN["a value on a not eligible row"](_tests()))

    assert database.read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == ["vs30_estimates.db"]

    _write(database, build, _tests()[1:])

    assert _query(database, "select test_kind, count(*) from vs30_estimate") == [
        ("borehole", 6)
    ]


def test_a_curated_that_is_an_as_extracted_database_is_refused(
    tmp_path: Path, build: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    with pytest.raises(store.Vs30Error, match="as extracted"):
        store.write(
            database,
            curated=build / "as_extracted.db",
            site_context_build_id=None,
            run=RUN,
            parameters=PARAMETERS,
            inputs=_inputs(tests),
            estimates=_estimates(tests),
        )

    assert not database.exists()


def test_a_curated_of_another_version_or_none_at_all_is_refused(
    tmp_path: Path, build: Path
) -> None:
    older = tmp_path / "older.db"
    shutil.copy(build / "curated.db", older)
    connection = sqlite3.connect(older)
    connection.execute("update build_info set schema_version = 2")
    connection.commit()
    connection.close()
    text = tmp_path / "notes.db"
    text.write_text("not a database")
    database = tmp_path / "vs30_estimates.db"

    for curated, said in (
        (older, "schema version 2"),
        (text, "notes.db"),
        (tmp_path / "nowhere.db", "nowhere.db"),
    ):
        tests = _tests()
        with pytest.raises(store.Vs30Error, match=said):
            store.write(
                database,
                curated=curated,
                site_context_build_id=None,
                run=RUN,
                parameters=PARAMETERS,
                inputs=_inputs(tests),
                estimates=_estimates(tests),
            )
        assert not database.exists()


@pytest.mark.parametrize(
    "run",
    [
        dataclasses.replace(RUN, made_at="2026-12-03T14:02:03+13:00"),
        dataclasses.replace(RUN, settings="not JSON"),
        dataclasses.replace(RUN, settings='{"rasters": "/srv/rasters"}'),
    ],
)
def test_a_run_that_a_database_may_not_say_is_refused(
    tmp_path: Path, build: Path, run: store.RunInfo
) -> None:
    database = tmp_path / "vs30_estimates.db"
    tests = _tests()

    with pytest.raises(store.Vs30Error):
        store.write(
            database,
            curated=build / "curated.db",
            site_context_build_id=None,
            run=run,
            parameters=PARAMETERS,
            inputs=_inputs(tests),
            estimates=_estimates(tests),
        )

    assert list(tmp_path.iterdir()) == []


def test_the_inputs_and_the_estimates_are_taken_in_step(
    tmp_path: Path, build: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller that splits one stream of tests in two holds a test or two at a time.

    The run makes each test's row of inputs and its estimates together; were
    the file to take every input before the first estimate, the estimates of
    every test would wait in memory. Batches of a few rows make the file
    write many of them, each input before the estimates that name it.
    """
    monkeypatch.setattr(store, "_BATCH_ROWS", 7)
    sounding, borehole = _tests()
    stream = [
        (
            dataclasses.replace(row, test_id=row.test_id + number),
            estimates,
        )
        for number in range(30)
        for row, estimates in (sounding, borehole)
    ]
    source = iter(stream)
    waiting_inputs: collections.deque[InputRow] = collections.deque()
    waiting_estimates: collections.deque[tuple[str, int, Estimate]] = (
        collections.deque()
    )
    most_waiting = 0

    def next_test() -> bool:
        nonlocal most_waiting
        test = next(source, None)
        if test is None:
            return False
        row, estimates = test
        waiting_inputs.append(row)
        waiting_estimates.extend((row.test_kind, row.test_id, e) for e in estimates)
        most_waiting = max(most_waiting, len(waiting_inputs) + len(waiting_estimates))
        return True

    def inputs() -> Iterator[InputRow]:
        while waiting_inputs or next_test():
            yield waiting_inputs.popleft()

    def estimates() -> Iterator[tuple[str, int, Estimate]]:
        while waiting_estimates or next_test():
            yield waiting_estimates.popleft()

    database = tmp_path / "vs30_estimates.db"
    counts = store.write(
        database,
        curated=build / "curated.db",
        site_context_build_id=None,
        run=RUN,
        parameters=PARAMETERS,
        inputs=inputs(),
        estimates=estimates(),
    )

    assert counts["vs30_input"] == 60
    assert counts["vs30_estimate"] == 30 * (21 + 6)
    # One test's row and its 21 estimates, and the row of the next test.
    assert most_waiting <= 1 + 21 + 1
    assert _query(database, "select count(*) from vs30_input") == [(60,)]


def test_an_input_without_its_estimates_leaves_no_file(
    tmp_path: Path, build: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every test has a row for every combination: a test with none is refused.

    Batches of one row: each input is written when it is taken, the last one
    after the estimates are done, and the file is refused when the rows are
    counted.
    """
    monkeypatch.setattr(store, "_BATCH_ROWS", 1)
    database = tmp_path / "vs30_estimates.db"
    (sounding, _), borehole = _tests()

    with pytest.raises(store.Vs30Error, match=r"cpt 20000001 has 0 .* not 21"):
        store.write(
            database,
            curated=build / "curated.db",
            site_context_build_id=None,
            run=RUN,
            parameters=PARAMETERS,
            inputs=iter([borehole[0], sounding]),
            estimates=_estimates([borehole]),
        )

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("which", "kept", "said"),
    [
        (0, 20, r"cpt 20000001 has 20 .* not 21"),
        (1, 1, r"borehole 30000001 has 1 .* not 6"),
    ],
)
def test_an_input_with_some_of_its_estimates_leaves_no_file(
    tmp_path: Path, build: Path, which: int, kept: int, said: str
) -> None:
    """A sounding has 7 x 3 = 21 rows of estimates, a borehole 2 x 3 = 6."""
    tests = _tests()
    row, estimates = tests[which]
    tests[which] = (row, estimates[:kept])
    database = tmp_path / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match=said):
        _write(database, build, tests)

    assert list(tmp_path.iterdir()) == []


def test_the_curated_database_is_never_written_over(
    tmp_path: Path, build: Path
) -> None:
    curated = tmp_path / "databases" / "curated.db"
    curated.parent.mkdir()
    shutil.copy(build / "curated.db", curated)
    before = curated.read_bytes()
    tests = _tests()

    for database in (
        curated,
        tmp_path / "databases" / ".." / "databases" / "curated.db",
    ):
        with pytest.raises(store.Vs30Error, match="curated database itself"):
            store.write(
                database,
                curated=curated,
                site_context_build_id=None,
                run=RUN,
                parameters=PARAMETERS,
                inputs=_inputs(tests),
                estimates=_estimates(tests),
            )

    assert curated.read_bytes() == before
    assert schema.identity(curated).role == "curated"
    assert list(curated.parent.iterdir()) == [curated]
