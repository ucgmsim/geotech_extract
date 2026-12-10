"""The run of the Vs30 step: every sounding and every borehole of a curated database."""

import dataclasses
import math
import shutil
import sqlite3
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.curate import run as curation
from geotech_extract.db import schema, shape
from geotech_extract.parameters import (
    Vs30Parameters,
    curation_parameters,
    vs30_parameters,
)
from geotech_extract.vs30 import inputs, run, store
from geotech_extract.vs30.estimate import (
    BOREHOLE,
    CPT,
    Borehole,
    Estimate,
    InputRow,
    Sounding,
    estimates_of_a_borehole,
    estimates_of_a_sounding,
)
from geotech_extract.vs30.inputs import SptTest
from geotech_extract.vs30.spt import Layer
from tests.curate.making import BUILD, Extracted, trace

RUN = store.RunInfo(
    made_at="2026-12-03T01:02:03Z",
    package_version="0.9.0",
    git_commit="abc1234",
    settings='{"min_readings": 2}',
)
PARAMETERS = vs30_parameters(load_defaults()["parameters"])

# Readings every 0.5 m down to 31 m, so that some estimates are made.
DEEP = [round(0.5 * step, 2) for step in range(1, 63)]
LEVEL = shape.GROUNDWATER_LEVEL
# The model of the depth of the water the step takes, and another.
NLM_2025, WESTERHOFF_2018 = "nlm_2025_gwl", "westerhoff_2018_gwl"

# The soundings, numbered from 20,000,001 in the order the fixture adds them.
(
    ALONE_IN_ITS_FILE,  # the file's note of no water is on another sheet
    BESIDE_ANOTHER,  # the note is on a third sheet of a file of two soundings
    THE_OTHER,
    ON_ITS_OWN_SHEET,  # the note is on its sheet, as the file names it
    NEXT_TO_IT,
    ASSUMED,  # the file says no water was met, and assumes a level
    MEASURED,
    GIVEN_A_LEVEL,  # the note is on its sheet; it has the level of a copy of it
    WITHOUT_A_WORD,  # the file says nothing of the water
    LEVEL_ELSEWHERE,  # the note is on its sheet; the file gives a level
    LEVEL_OF_ITS_OWN,  # the note is on its sheet; its sheet gives a level
) = range(20_000_001, 20_000_012)
SOUNDINGS = range(ALONE_IN_ITS_FILE, LEVEL_OF_ITS_OWN + 1)
NOT_ENCOUNTERED = {ALONE_IN_ITS_FILE, ON_ITS_OWN_SHEET}
# The boreholes, numbered from 30,000,001.
LOGGED, UNLOGGED, WITHOUT_TESTS = range(30_000_001, 30_000_004)
# Each record's id is 10,000,000 and its number, the order it is added in.
RECORD_OF = dict(zip(SOUNDINGS, (1, 2, 2, 3, 3, 4, 5, 5, 6, 7, 8), strict=True)) | {
    LOGGED: 9,
    UNLOGGED: 10,
}


def _record(extracted: Extracted, number: int, source_type: str = "SCP") -> int:
    # Records far apart, so that curation merges none of them.
    record_id = extracted.record(
        number, latitude=-40.0 - number, source_type=source_type, name=f"T-{number}"
    )
    assert record_id == 10_000_000 + number
    return record_id


@pytest.fixture(scope="module")
def build(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """A curated database of 11 soundings and three boreholes, and its site context."""
    folder = tmp_path_factory.mktemp("build")
    extracted = Extracted(folder)
    add, note = extracted.sounding, extracted.finding

    record = _record(extracted, 1)
    add(record, "CPT_1.xlsx", "Data", trace(DEEP, factor=4.0))
    note(record, "CPT_1.xlsx", "Notes", LEVEL, None, "not encountered", "dry")

    record = _record(extracted, 2)
    add(record, "CPT_2.xlsx", "CPT_1", trace(DEEP, factor=5.0))
    add(record, "CPT_2.xlsx", "CPT_2", trace(DEEP[:30], factor=6.0))
    note(record, "CPT_2.xlsx", "Notes", LEVEL, None, "not encountered", "dry")

    # The database stores a sounding's sheet with an underscore for each
    # hyphen; a finding keeps the sheet's name as the file has it.
    record = _record(extracted, 3)
    add(record, "CPT_3.xlsx", "CPT_1", trace(DEEP, factor=7.0, u=None))
    add(record, "CPT_3.xlsx", "CPT_2", trace(DEEP, factor=8.0))
    note(record, "CPT_3.xlsx", "CPT-1", LEVEL, None, "not encountered", "dry")

    record = _record(extracted, 4)
    add(record, "CPT_4.xlsx", "Data", trace(DEEP, factor=9.0),
        assumed_gwl_m=2.5, assumed_gwl_kind="assumed")  # fmt: skip
    note(record, "CPT_4.xlsx", "Data", LEVEL, None, "not encountered", "dry")
    note(record, "CPT_4.xlsx", "Data", LEVEL, 2.5, "assumed")

    # A sounding and a deeper copy of it, in a file of its own whose note says
    # no water was met: the two stand side by side, and curation gives the
    # copy the level of the first.
    record = _record(extracted, 5)
    add(record, "CPT_5_A.xlsx", "Data", trace(DEEP[:40], factor=10.0),
        measured_gwl_m=1.5, measured_gwl_kind="measured")  # fmt: skip
    add(record, "CPT_5_B.xlsx", "Data", trace(DEEP[2:], factor=10.0))
    note(record, "CPT_5_A.xlsx", "Data", LEVEL, 1.5, "measured")
    note(record, "CPT_5_B.xlsx", "Data", LEVEL, None, "not encountered", "dry")

    record = _record(extracted, 6)
    add(record, "CPT_6.csv", None, trace(DEEP, factor=12.0), cone_area_ratio=0.75)

    record = _record(extracted, 7)
    add(record, "CPT_7.xlsx", "Data", trace(DEEP, factor=13.0))
    note(record, "CPT_7.xlsx", "Data", LEVEL, None, "not encountered", "dry")

    # A level of the sounding's own sheet that no finding holds.
    record = _record(extracted, 8)
    add(record, "CPT_8.xlsx", "Data", trace(DEEP, factor=14.0),
        measured_gwl_m=4.0, measured_gwl_kind="stated")  # fmt: skip
    note(record, "CPT_8.xlsx", "Data", LEVEL, None, "not encountered", "dry")

    record = _record(extracted, 9, "BH")
    extracted.borehole(
        record,
        "AGS",
        tests=[(1.5, 8), (3.0, 12), (4.5, None), (6.0, None), (7.5, 45), (9.0, None)],
        layers=[
            (0.0, 1.0, ["sand"]),
            (1.0, 3.0, []),  # no soil type: left out
            (3.0, 6.0, ["silt", "clay"]),
            (6.0, 9.5, ["gravel"]),
            (9.5, 12.0, []),
        ],
        level=2.0,
    )
    record = _record(extracted, 10, "BH")
    extracted.borehole(record, "AGS", tests=[(2.0, 10), (4.0, 20), (6.0, 25)])
    record = _record(extracted, 11, "BH")
    extracted.borehole(record, "AGS", layers=[(0.0, 5.0, ["clay"])])
    connection = extracted.connection
    # The main drive of the third test stopped short; that of the fourth was
    # whole, and its blows are no N; the sixth was refused.
    for number, blows, penetration_mm in ((3, 40, 150.0), (4, 30, 300.0)):
        connection.execute(
            "update spt_test set main_drive_blows = ?, main_drive_penetration_mm = ?"
            " where borehole_id = ? and test_number = ?",
            (blows, penetration_mm, LOGGED, number),
        )
    connection.execute(
        "update spt_test set refusal = 'in the main drive'"
        " where borehole_id = ? and test_number = 6",
        (LOGGED,),
    )
    connection.execute(
        "update spt_test set hammer_efficiency_percent = 70.0"
        " where borehole_id = ? and test_number != 2",
        (LOGGED,),
    )
    connection.execute(
        "update borehole set borehole_diameter_mm = 100.0 where borehole_id = ?",
        (LOGGED,),
    )
    connection.commit()
    connection.close()
    curated = folder / "curated.db"
    curation.curate(
        extracted.path,
        curated,
        folder / "reports",
        curation_parameters(load_defaults()["parameters"]),
        "0.9.0",
        "abc1234",
    )
    # A level stated on another sheet of the file of LEVEL_ELSEWHERE, which
    # curation would have given to the sounding: written in afterwards, so
    # that the file gives a level and the sounding has none.
    connection = sqlite3.connect(curated)
    connection.execute(
        "insert into finding (finding_id, record_id, test_kind, source_file,"
        " source_sheet, quantity, value, kind) values"
        " (1000, 10000007, 'cpt', 'CPT_7.xlsx', 'Notes', ?, 3.0, 'stated')",
        (LEVEL,),
    )
    connection.commit()
    connection.close()
    _site_context(folder / "site_context.db", BUILD)
    return SimpleNamespace(curated=curated, site_context=folder / "site_context.db")


def _site_context(path: Path, build: schema.BuildInfo) -> None:
    """A site context in which two records have a model's depth of the water."""
    schema.create(path, shape.SITE_CONTEXT, build)
    connection = sqlite3.connect(path)
    connection.executemany(
        "insert into model (model, quantity, unit, citation, raster_file,"
        " raster_sha256) values (?, ?, ?, ?, 'model.tif', '0')",
        [(m.name, m.quantity, m.unit or None, m.citation) for m in shape.MODELS],
    )
    connection.executemany(
        "insert into record_model_value (record_id, model, value) values (?, ?, ?)",
        [
            (10_000_006, NLM_2025, 3.2),
            (10_000_006, WESTERHOFF_2018, 9.9),
            (10_000_010, NLM_2025, 4.4),
            (10_000_010, WESTERHOFF_2018, 8.8),
        ],
    )
    connection.commit()
    connection.close()


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _soundings(
    build: SimpleNamespace, ids: Iterable[int], with_context: bool = True
) -> list[Sounding]:
    curated = _read_only(build.curated)
    context = _read_only(build.site_context) if with_context else None
    try:
        return list(run.soundings_of(curated, context, list(ids)))
    finally:
        curated.close()
        if context is not None:
            context.close()


def _boreholes(
    build: SimpleNamespace, ids: Iterable[int], with_context: bool = True
) -> list[Borehole]:
    curated = _read_only(build.curated)
    context = _read_only(build.site_context) if with_context else None
    try:
        return list(run.boreholes_of(curated, context, list(ids)))
    finally:
        curated.close()
        if context is not None:
            context.close()


def _query(database: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def _values(row: InputRow | Estimate) -> tuple:
    return tuple(getattr(row, field.name) for field in dataclasses.fields(row))


def test_each_sounding_is_read_with_its_readings_and_its_values(
    build: SimpleNamespace,
) -> None:
    soundings = _soundings(build, SOUNDINGS)

    assert [sounding.cpt_id for sounding in soundings] == list(SOUNDINGS)
    by_id = {sounding.cpt_id: sounding for sounding in soundings}
    # Readings in the order of their numbers, an empty u2 as not-a-number.
    deep = np.array(trace(DEEP, factor=7.0, u=None), dtype=float)
    sounding = by_id[ON_ITS_OWN_SHEET]
    for at, values in enumerate(
        (sounding.depth_m, sounding.qc_mpa, sounding.fs_mpa, sounding.u2_mpa)
    ):
        np.testing.assert_array_equal(values, deep[:, at])
    assert np.isnan(sounding.u2_mpa).all()
    np.testing.assert_array_equal(by_id[THE_OTHER].depth_m, DEEP[:30])
    np.testing.assert_array_equal(
        by_id[THE_OTHER].qc_mpa, [6.0 * (1.0 + depth) for depth in DEEP[:30]]
    )
    assert {test_id: s.record_id for test_id, s in by_id.items()} == {
        test_id: 10_000_000 + RECORD_OF[test_id] for test_id in SOUNDINGS
    }
    read = {
        cpt_id: (
            sounding.measured_water_depth_m,
            sounding.assumed_water_depth_m,
            sounding.modelled_water_depth_m,
            sounding.net_area_ratio,
        )
        for cpt_id, sounding in by_id.items()
    }
    nothing = (None, None, None, None)
    assert read == {
        ALONE_IN_ITS_FILE: nothing,
        BESIDE_ANOTHER: nothing,
        THE_OTHER: nothing,
        ON_ITS_OWN_SHEET: nothing,
        NEXT_TO_IT: nothing,
        ASSUMED: (None, 2.5, None, None),
        MEASURED: (1.5, None, None, None),
        GIVEN_A_LEVEL: (1.5, None, None, None),
        # The NLM's depth, not Westerhoff's.
        WITHOUT_A_WORD: (None, None, 3.2, 0.75),
        LEVEL_ELSEWHERE: nothing,
        LEVEL_OF_ITS_OWN: (4.0, None, None, None),
    }


def test_water_not_encountered_is_tied_to_its_sounding(
    build: SimpleNamespace,
) -> None:
    """The file says no water was met, gives no level, and the note is the sounding's.

    The note is the sounding's where it is on the sounding's own sheet, or
    where the sounding is the only one of the database read from that file.
    A sounding with a measured or an assumed level never takes it.
    """
    soundings = _soundings(build, SOUNDINGS)

    taken = {s.cpt_id for s in soundings if s.water_not_encountered}

    assert taken == NOT_ENCOUNTERED
    # Not BESIDE_ANOTHER nor THE_OTHER: the note is on a third sheet of their
    # file. Not NEXT_TO_IT: the note is on the sheet of the sounding beside
    # it. Not ASSUMED, GIVEN_A_LEVEL nor LEVEL_OF_ITS_OWN: each has a level
    # (that of GIVEN_A_LEVEL given by curation from a copy in another file,
    # whose own file gives none; that of LEVEL_OF_ITS_OWN with no finding in
    # its file). Not LEVEL_ELSEWHERE: its file gives a level.


def test_each_borehole_is_read_with_its_tests_its_log_and_its_values(
    build: SimpleNamespace,
) -> None:
    logged, unlogged = _boreholes(build, [LOGGED, UNLOGGED])

    assert logged == Borehole(
        borehole_id=LOGGED,
        record_id=10_000_000 + RECORD_OF[LOGGED],
        tests=(
            SptTest(1.5, 8.0, None),
            SptTest(3.0, 12.0, None),
            # The main drive stopped short of 300 mm: its blows are no N.
            SptTest(4.5, None, "main drive stopped short"),
            SptTest(6.0, None, None),
            SptTest(7.5, 45.0, None),
            SptTest(9.0, None, "in the main drive"),
        ),
        # The layers without a soil type are left out, each layer with its
        # bottom: the one left out from 1 to 3 m is a gap of the log.
        layers=(
            Layer(0.0, ("sand",), 1.0),
            Layer(3.0, ("clay", "silt"), 6.0),
            Layer(6.0, ("gravel",), 9.5),
        ),
        energy_ratio_percent=None,
        energy_ratio_of_tests=(70.0, None, 70.0, 70.0, 70.0, 70.0),
        diameter_mm=100.0,
        measured_water_depth_m=2.0,
        modelled_water_depth_m=None,
    )
    assert unlogged == Borehole(
        borehole_id=UNLOGGED,
        record_id=10_000_000 + RECORD_OF[UNLOGGED],
        tests=(
            SptTest(2.0, 10.0, None),
            SptTest(4.0, 20.0, None),
            SptTest(6.0, 25.0, None),
        ),
        layers=(),
        energy_ratio_percent=None,
        energy_ratio_of_tests=(None, None, None),
        diameter_mm=None,
        measured_water_depth_m=None,
        modelled_water_depth_m=4.4,
    )


def test_a_test_where_the_log_names_no_soil_type_lies_in_a_gap_of_the_log(
    build: SimpleNamespace,
) -> None:
    """The layer from 1 to 3 m names no soil type: the test at 1.5 m is in a gap.

    It takes the sand above. The tests at 7.5 and 9.0 m lie in the gravel,
    above the log's end at 9.5 m.
    """
    (logged,) = _boreholes(build, [LOGGED])

    row, _ = estimates_of_a_borehole(logged, PARAMETERS)

    assert row.tests_in_a_gap_of_the_log == 1
    assert row.tests_in_gravel == 2
    assert row.tests_outside_the_log == 0


def test_a_bottom_above_its_layers_top_is_read_as_none(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    curated = tmp_path / "curated.db"
    shutil.copy(build.curated, curated)
    connection = sqlite3.connect(curated)
    connection.execute(
        "update soil_layer set bottom_depth_m = 5.0"
        " where borehole_id = ? and top_depth_m = 6.0",
        (LOGGED,),
    )
    connection.commit()
    connection.close()

    (logged,) = _boreholes(
        SimpleNamespace(curated=curated, site_context=build.site_context), [LOGGED]
    )

    assert logged.layers[-1] == Layer(6.0, ("gravel",))


def test_tests_are_read_in_the_order_of_the_ids_given(build: SimpleNamespace) -> None:
    ids = [WITHOUT_A_WORD, ALONE_IN_ITS_FILE, MEASURED]

    assert [s.cpt_id for s in _soundings(build, ids)] == ids
    assert [b.borehole_id for b in _boreholes(build, [UNLOGGED, LOGGED])] == [
        UNLOGGED,
        LOGGED,
    ]


def test_an_id_that_is_not_in_the_database_is_refused(build: SimpleNamespace) -> None:
    with pytest.raises(ValueError, match="20000099"):
        _soundings(build, [ALONE_IN_ITS_FILE, 20_000_099])
    with pytest.raises(ValueError, match="30000099"):
        _boreholes(build, [30_000_099])


def test_without_a_site_context_no_test_has_a_modelled_depth(
    build: SimpleNamespace,
) -> None:
    soundings = _soundings(build, SOUNDINGS, with_context=False)
    boreholes = _boreholes(build, [LOGGED, UNLOGGED], with_context=False)

    assert {s.modelled_water_depth_m for s in soundings} == {None}
    assert {b.modelled_water_depth_m for b in boreholes} == {None}


def test_the_tests_are_read_in_a_few_queries_whatever_their_number(
    build: SimpleNamespace,
) -> None:
    """Never one query a test: a whole piece is read at once."""

    def statements(read: str, ids: list[int]) -> int:
        curated, context = _read_only(build.curated), _read_only(build.site_context)
        said: list[str] = []
        for connection in (curated, context):
            connection.set_trace_callback(said.append)
        try:
            list(getattr(run, read)(curated, context, ids))
        finally:
            curated.close()
            context.close()
        return len(said)

    assert statements("soundings_of", list(SOUNDINGS)) == statements(
        "soundings_of", [ALONE_IN_ITS_FILE]
    )
    assert statements("boreholes_of", [LOGGED, UNLOGGED]) == statements(
        "boreholes_of", [LOGGED]
    )


def _run(
    build: SimpleNamespace,
    database: Path,
    workers: int,
    with_context: bool = True,
) -> dict[str, int]:
    return run.run(
        build.curated,
        build.site_context if with_context else None,
        database,
        PARAMETERS,
        run_info=RUN,
        workers=workers,
    )


def _direct(build: SimpleNamespace) -> list[tuple[InputRow, tuple[Estimate, ...]]]:
    """The estimates of every test of the run, made one by one."""
    return [
        *(
            estimates_of_a_sounding(sounding, PARAMETERS)
            for sounding in _soundings(build, SOUNDINGS)
        ),
        *(
            estimates_of_a_borehole(borehole, PARAMETERS)
            for borehole in _boreholes(build, [LOGGED, UNLOGGED])
        ),
    ]


def test_the_file_holds_the_estimates_of_every_sounding_and_every_borehole_with_a_test(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"

    counts = _run(build, database, workers=2)

    direct = _direct(build)
    assert counts == {
        "vs30_run": 1,
        "vs30_method": 12,
        "vs30_input": 11 + 2,
        "vs30_estimate": 11 * 21 + 2 * 6,
    }
    assert _query(database, "select * from vs30_input order by test_id") == [
        _values(row) for row, _ in direct
    ]
    written = {row[:4]: row for row in _query(database, "select * from vs30_estimate")}
    assert written == {
        (row.test_kind, row.test_id, estimate.vs_method, estimate.vs30_method): (
            row.test_kind,
            row.test_id,
            *_values(estimate),
        )
        for row, estimates in direct
        for estimate in estimates
    }
    # The borehole without a test is not estimated.
    assert WITHOUT_TESTS not in {row[1] for row in written}
    assert {row[4] for row in written.values()} == {"estimated", "not eligible"}


def test_the_depth_of_the_water_each_sounding_takes(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"

    _run(build, database, workers=1)

    origins = dict(
        _query(database, "select test_id, water_depth_origin from vs30_input")
    )
    assert {test_id for test_id, origin in origins.items() if origin == inputs.NOT_ENCOUNTERED} == NOT_ENCOUNTERED  # fmt: skip
    # The file says no water was met and its author assumed a level all the
    # same, as for 181 soundings of the source; the assumed level is taken.
    assert _query(
        database,
        f"select water_depth_m, water_depth_origin from vs30_input where test_id = {ASSUMED}",
    ) == [(2.5, inputs.ASSUMED)]
    assert origins[MEASURED] == inputs.MEASURED
    assert origins[WITHOUT_A_WORD] == origins[UNLOGGED] == inputs.MODEL
    assert origins[BESIDE_ANOTHER] == inputs.DEFAULT
    # The run says which site context the model's depths came from.
    assert _query(database, "select site_context_build_id from vs30_run") == [
        (BUILD.build_id,)
    ]


def test_without_a_site_context_no_origin_is_the_model(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    database = tmp_path / "vs30_estimates.db"

    _run(build, database, workers=2, with_context=False)

    origins = dict(
        _query(database, "select test_id, water_depth_origin from vs30_input")
    )
    assert len(origins) == 13
    assert inputs.MODEL not in origins.values()
    assert origins[WITHOUT_A_WORD] == origins[UNLOGGED] == inputs.DEFAULT
    # The run says it had no site context.
    assert _query(database, "select site_context_build_id from vs30_run") == [(None,)]


def test_the_rows_reach_the_file_in_order_of_id_whatever_order_the_workers_finish_in(
    build: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pieces of two tests; the first sounding is the slowest to estimate."""
    monkeypatch.setattr(run, "_TESTS_A_PIECE", 2)
    made_by_the_estimate = run.estimates_of_a_sounding

    def slow_for_the_first(
        sounding: Sounding, parameters: Vs30Parameters
    ) -> tuple[InputRow, tuple[Estimate, ...]]:
        if sounding.cpt_id == ALONE_IN_ITS_FILE:
            time.sleep(0.5)
        return made_by_the_estimate(sounding, parameters)

    monkeypatch.setattr(run, "estimates_of_a_sounding", slow_for_the_first)
    given: dict[int, tuple[list, list]] = {}
    write = store.write

    def watched(database: Path, **arguments: Any) -> dict[str, int]:
        seen: tuple[list, list] = ([], [])
        given[int(database.stem[-1])] = seen

        def inputs_seen(rows: Iterable[InputRow]) -> Iterator[InputRow]:
            for row in rows:
                seen[0].append((row.test_kind, row.test_id))
                yield row

        def estimates_seen(
            rows: Iterable[tuple[str, int, Estimate]],
        ) -> Iterator[tuple[str, int, Estimate]]:
            for row in rows:
                seen[1].append(row[:2])
                yield row

        arguments["inputs"] = inputs_seen(arguments["inputs"])
        arguments["estimates"] = estimates_seen(arguments["estimates"])
        return write(database, **arguments)

    monkeypatch.setattr(store, "write", watched)

    for workers in (1, 2):
        _run(build, tmp_path / f"vs30_estimates_{workers}.db", workers=workers)

    in_order = [(CPT, cpt_id) for cpt_id in SOUNDINGS] + [
        (BOREHOLE, LOGGED),
        (BOREHOLE, UNLOGGED),
    ]
    for workers in (1, 2):
        inputs_given, estimates_given = given[workers]
        assert inputs_given == in_order
        assert list(dict.fromkeys(estimates_given)) == in_order
    assert given[1] == given[2]
    for table in ("vs30_input", "vs30_estimate"):
        assert _query(tmp_path / "vs30_estimates_1.db", f"select * from {table}") == (
            _query(tmp_path / "vs30_estimates_2.db", f"select * from {table}")
        )


def test_a_test_that_cannot_be_estimated_stops_the_run_and_leaves_no_file(
    build: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made_by_the_estimate = run.estimates_of_a_borehole

    def broken(
        borehole: Borehole, parameters: Vs30Parameters
    ) -> tuple[InputRow, tuple[Estimate, ...]]:
        if borehole.borehole_id == UNLOGGED:
            raise KeyError("no such soil")
        return made_by_the_estimate(borehole, parameters)

    monkeypatch.setattr(run, "estimates_of_a_borehole", broken)
    database = tmp_path / "databases" / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match=rf"borehole {UNLOGGED}\b.*KeyError"):
        _run(build, database, workers=2)

    assert list(database.parent.iterdir()) == []


def test_an_older_file_stays_when_a_run_stops(
    build: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "vs30_estimates.db"
    _run(build, database, workers=1)
    before = database.read_bytes()

    def broken(sounding: Sounding, parameters: Vs30Parameters) -> None:
        raise ZeroDivisionError("by nothing")

    monkeypatch.setattr(run, "estimates_of_a_sounding", broken)

    with pytest.raises(
        store.Vs30Error, match=rf"sounding {ALONE_IN_ITS_FILE}\b.*ZeroDivisionError"
    ):
        _run(build, database, workers=1)

    assert database.read_bytes() == before
    assert [path.name for path in tmp_path.iterdir()] == ["vs30_estimates.db"]


def test_the_run_says_the_outcomes_of_each_kind_of_test_and_each_reason(
    build: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "vs30_estimates.db"

    _run(build, database, workers=2)

    said = capsys.readouterr().out.splitlines()
    for kind, tests, noun in ((CPT, 11, "soundings"), (BOREHOLE, 2, "boreholes")):
        outcomes = dict(
            _query(
                database,
                "select outcome, count(*) from vs30_estimate"
                f" where test_kind = '{kind}' group by outcome",
            )
        )
        assert (
            f"{noun}: {tests}; outcomes: {outcomes.get('estimated', 0)} estimated, "
            f"{outcomes.get('not eligible', 0)} not eligible, "
            f"{outcomes.get('failed', 0)} failed"
        ) in said
    reasons = _query(
        database,
        "select outcome, reason, count(*) from vs30_estimate"
        " where reason is not null group by outcome, reason",
    )
    assert len(reasons) > 1
    for outcome, reason, count in reasons:
        assert f"{outcome}, {reason}: {count}" in said
    assert len(said) == 2 + len(reasons)


# What a run says of the limits on a profile's start and gaps


# The notice that the author asked every run to give (docs/methods/vs30.md,
# rule 5), word for word but for its first sentence: eight kinds of reason may
# stand above it, of which only the last one or two are meant.
WITHHELD = (
    "{count} estimates were withheld for the last {reasons}. The first reading's "
    "velocity is held from the surface down to it, and each reading's halfway "
    "to its neighbours, so they would rest on an assumption over several metres. "
    "To compute them all the same, raise max_profile_start_m and "
    "max_profile_gap_m under [parameters.vs30] in config.toml (inf for no "
    "limit). They will be less reliable; each carries profile_top_m and "
    "largest_gap_m so that it can be told apart."
)
STARTS_BELOW_3_M = "not eligible, the profile starts below 3 m"
GAP_OF_MORE_THAN_5_M = "not eligible, the profile has a gap of more than 5 m"


@pytest.fixture(scope="module")
def beyond_the_limits(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A curated database of a sounding and two boreholes of 12 m, without a log.

    The first borehole's tests start at 4.5 m, the second's leave a gap of 6
    m; each has two estimates by each SPT correlation (Boore 2004 and 2011)
    that the default limits withhold: four by the start, four by a gap.
    """
    folder = tmp_path_factory.mktemp("beyond_the_limits")
    extracted = Extracted(folder)
    record = _record(extracted, 1)
    extracted.sounding(record, "CPT_1.xlsx", "Data", trace(DEEP, factor=4.0))
    for number, depths in (
        (2, (4.5, 6.0, 7.5, 9.0, 10.5, 12.0)),
        (3, (1.5, 3.0, 9.0, 10.5, 12.0)),
    ):
        record = _record(extracted, number, "BH")
        extracted.borehole(
            record,
            "AGS",
            tests=[(depth, 10 + step) for step, depth in enumerate(depths)],
        )
    extracted.connection.commit()
    extracted.connection.close()
    curated = folder / "curated.db"
    curation.curate(
        extracted.path,
        curated,
        folder / "reports",
        curation_parameters(load_defaults()["parameters"]),
        "0.9.0",
        "abc1234",
    )
    return curated


def _said_of_a_run(
    curated: Path,
    database: Path,
    parameters: Vs30Parameters,
    capsys: pytest.CaptureFixture[str],
) -> list[str]:
    capsys.readouterr()
    run.run(curated, None, database, parameters, run_info=RUN, workers=1)
    return capsys.readouterr().out.splitlines()


def _paragraphs(said: list[str]) -> list[str]:
    """What follows the list of counts: each paragraph, after a blank line, as one text."""
    assert "" in said, said
    after = said[said.index("") :]
    paragraphs: list[list[str]] = []
    for line in after:
        if not line:
            paragraphs.append([])
        else:
            assert len(line) <= 79, line
            paragraphs[-1].append(line)
    return [" ".join(lines) for lines in paragraphs]


def test_a_run_says_what_the_default_limits_withheld_and_how_to_compute_them(
    beyond_the_limits: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "vs30_estimates.db"

    said = _said_of_a_run(beyond_the_limits, database, PARAMETERS, capsys)

    reasons = dict(
        _query(
            database,
            "select reason, count(*) from vs30_estimate where reason like"
            " 'the profile starts below%' or reason like 'the profile has a gap%'"
            " group by reason",
        )
    )
    assert reasons == {
        "the profile starts below 3 m": 4,
        "the profile has a gap of more than 5 m": 4,
    }
    # The two reasons close the list of reasons, the start first, so that
    # "the kind above" is the two lines above the paragraph.
    blank = said.index("")
    assert said[blank - 2 : blank] == [
        f"{STARTS_BELOW_3_M}: 4",
        f"{GAP_OF_MORE_THAN_5_M}: 4",
    ]
    assert _paragraphs(said) == [WITHHELD.format(count=8, reasons="two reasons")]


def test_a_run_whose_limits_withhold_nothing_says_nothing_of_them(
    build: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    said = _said_of_a_run(
        build.curated, tmp_path / "vs30_estimates.db", PARAMETERS, capsys
    )

    assert "" not in said
    assert not [line for line in said if "limit" in line or "withheld" in line]


def test_a_run_with_no_limits_says_how_many_estimates_are_less_reliable(
    beyond_the_limits: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "vs30_estimates.db"
    no_limits = dataclasses.replace(
        PARAMETERS, max_profile_start_m=math.inf, max_profile_gap_m=math.inf
    )

    said = _said_of_a_run(beyond_the_limits, database, no_limits, capsys)

    assert not [line for line in said if "the profile starts below" in line]
    assert not [line for line in said if "the profile has a gap" in line]
    # The estimates the default limits would have withheld: made, and told.
    ((outside,),) = _query(
        database,
        "select count(*) from vs30_estimate where outcome = 'estimated'"
        " and (profile_top_m > 3 or largest_gap_m > 5)",
    )
    assert outside == 8
    assert _paragraphs(said) == [
        (
            "The limits on a profile's start and gaps are raised above the "
            "package's defaults in this run: max_profile_start_m is inf (default 3) "
            "and max_profile_gap_m is inf (default 5). 8 of its estimates lie "
            "outside the default limits and are less reliable; to tell them apart, "
            "filter on profile_top_m above 3 or largest_gap_m above 5."
        )
    ]


def test_a_run_with_one_limit_raised_says_both_what_was_withheld_and_what_is_less_reliable(
    beyond_the_limits: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The start raised to 6 m: the gap still withholds; the deep start is made."""
    raised = dataclasses.replace(PARAMETERS, max_profile_start_m=6.0)

    said = _said_of_a_run(
        beyond_the_limits, tmp_path / "vs30_estimates.db", raised, capsys
    )

    assert f"{GAP_OF_MORE_THAN_5_M}: 4" in said
    assert not [line for line in said if "the profile starts below" in line]
    assert _paragraphs(said) == [
        WITHHELD.format(count=4, reasons="reason"),
        (
            "The limit on a profile's start is raised above the package's default "
            "in this run: max_profile_start_m is 6 (default 3). 4 of its estimates "
            "lie outside the default limits and are less reliable; to tell them "
            "apart, filter on profile_top_m above 3 or largest_gap_m above 5."
        ),
    ]


def test_a_run_with_the_gap_raised_names_that_limit(
    beyond_the_limits: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raised = dataclasses.replace(PARAMETERS, max_profile_gap_m=6.5)

    said = _said_of_a_run(
        beyond_the_limits, tmp_path / "vs30_estimates.db", raised, capsys
    )

    assert _paragraphs(said)[-1] == (
        "The limit on a profile's gaps is raised above the package's default in "
        "this run: max_profile_gap_m is 6.5 (default 5). 4 of its estimates lie "
        "outside the default limits and are less reliable; to tell them apart, "
        "filter on profile_top_m above 3 or largest_gap_m above 5."
    )


def test_the_count_of_the_estimates_withheld_is_written_with_its_verb() -> None:
    """A figure of the size of a real run's, and one estimate as one."""
    assert run._withheld(14422, 2) == WITHHELD.format(
        count="14,422", reasons="two reasons"
    )
    assert run._withheld(1, 1).startswith(
        "1 estimate was withheld for the last reason. "
    )


def test_the_defaults_a_run_compares_its_limits_with_are_the_packages(
    beyond_the_limits: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read from resources/defaults.toml, not written a second time."""
    defaults = load_defaults()
    defaults["parameters"]["vs30"]["max_profile_start_m"] = 4.0
    monkeypatch.setattr(run, "load_defaults", lambda: defaults)
    raised = dataclasses.replace(PARAMETERS, max_profile_start_m=6.0)

    said = _said_of_a_run(
        beyond_the_limits, tmp_path / "vs30_estimates.db", raised, capsys
    )

    assert _paragraphs(said)[-1].startswith(
        "The limit on a profile's start is raised above the package's default "
        "in this run: max_profile_start_m is 6 (default 4). 4 of its estimates "
        "lie outside the default limits and are less reliable; to tell them "
        "apart, filter on profile_top_m above 4 or largest_gap_m above 5."
    )


# A sounding's predrill depth (the decision of 9 December 2026)


# Of the run's fixture, MEASURED predrilled to 2.25 m (its readings at 0.5,
# 1.0, 1.5 and 2.0 m lie above it) and WITHOUT_A_WORD to 0 m.
PREDRILLED, PREDRILLED_TO_0 = MEASURED, WITHOUT_A_WORD
READINGS_ABOVE = 4


@pytest.fixture(scope="module")
def predrilled(
    build: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    """The run's curated database, two of its soundings given a predrill depth."""
    folder = tmp_path_factory.mktemp("predrilled")
    curated = folder / "curated.db"
    shutil.copy(build.curated, curated)
    connection = sqlite3.connect(curated)
    connection.executemany(
        "update cpt set predrill_depth_m = ? where cpt_id = ?",
        [(2.25, PREDRILLED), (0.0, PREDRILLED_TO_0)],
    )
    connection.commit()
    connection.close()
    return SimpleNamespace(curated=curated, site_context=build.site_context)


def test_each_sounding_is_read_with_its_predrill_depth(
    predrilled: SimpleNamespace,
) -> None:
    soundings = _soundings(predrilled, SOUNDINGS)

    assert {s.cpt_id: s.predrill_depth_m for s in soundings} == {
        cpt_id: {PREDRILLED: 2.25, PREDRILLED_TO_0: 0.0}.get(cpt_id)
        for cpt_id in SOUNDINGS
    }


def test_the_file_counts_the_readings_above_each_soundings_predrill_depth(
    predrilled: SimpleNamespace, build: SimpleNamespace, tmp_path: Path
) -> None:
    """Of a sounding a count, 0 where none are left out; of a borehole nothing.

    The readings above are among those left out, and not among those used;
    every other test is as it is without the predrill depths.
    """
    database = tmp_path / "vs30_estimates.db"
    without = tmp_path / "without.db"

    _run(predrilled, database, workers=2)
    _run(build, without, workers=2)

    def above(kind: str, test_id: int) -> int | None:
        if kind == BOREHOLE:
            return None
        return READINGS_ABOVE if test_id == PREDRILLED else 0

    counts = (
        "select test_kind, test_id, {} readings_used, readings_left_out"
        " from vs30_input order by test_kind desc, test_id"
    )
    assert _query(database, counts.format("readings_above_predrill,")) == [
        (
            kind,
            test_id,
            above(kind, test_id),
            used - (above(kind, test_id) or 0),
            left_out + (above(kind, test_id) or 0),
        )
        for kind, test_id, used, left_out in _query(without, counts.format(""))
    ]
    assert _query(
        database,
        f"select readings_used from vs30_input where test_id = {PREDRILLED}",
    ) == [(40 - READINGS_ABOVE,)]
    assert _query(database, "select * from vs30_input order by test_id") == [
        _values(row) for row, _ in _direct(predrilled)
    ]
    others = f"select * from vs30_estimate where test_id != {PREDRILLED}"
    assert _query(database, others) == _query(without, others)
    assert set(
        _query(
            database,
            f"select profile_top_m from vs30_estimate where test_id = {PREDRILLED}",
        )
    ) == {(2.5,)}


def test_the_run_says_in_how_many_soundings_readings_above_the_predrill_depth_were_left_out(
    predrilled: SimpleNamespace,
    build: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Below the line of the soundings; no line where none were left out.

    A sounding that leaves out a reading for another reason, here an empty
    qc, is not counted.
    """
    curated = tmp_path / "curated.db"
    shutil.copy(predrilled.curated, curated)
    connection = sqlite3.connect(curated)
    connection.execute(
        "update cpt_reading set qc_mpa = null where cpt_id = ? and reading_number = ("
        " select reading_number from cpt_reading where cpt_id = ?"
        " order by reading_number limit 1 offset 1)",
        (PREDRILLED_TO_0, PREDRILLED_TO_0),
    )
    connection.commit()
    connection.close()

    said = _said_of_a_run(curated, tmp_path / "predrilled.db", PARAMETERS, capsys)
    said_without = _said_of_a_run(
        build.curated, tmp_path / "without.db", PARAMETERS, capsys
    )

    assert _query(
        tmp_path / "predrilled.db",
        "select test_id, readings_above_predrill, readings_left_out from vs30_input"
        f" where test_kind = '{CPT}' and readings_left_out > 0 order by test_id",
    ) == [(PREDRILLED, READINGS_ABOVE, READINGS_ABOVE), (PREDRILLED_TO_0, 0, 1)]
    assert said[0].startswith("soundings: 11; outcomes: ")
    assert said[1] == "soundings with readings above their predrill depth left out: 1"
    assert said[2].startswith("boreholes: 2; outcomes: ")
    assert not [line for line in said_without if "predrill" in line]
    assert said_without[1].startswith("boreholes: 2; outcomes: ")


def test_a_file_of_an_older_shape_is_made_again_by_a_run(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    """The run reads nothing of the file that is there: it writes one of its shape."""
    database = tmp_path / "vs30_estimates.db"
    _run(build, database, workers=1)
    connection = sqlite3.connect(database)
    connection.execute("update build_info set schema_version = 1")
    connection.execute("update vs30_run set shape_version = 1")
    connection.commit()
    connection.close()

    _run(build, database, workers=1)

    assert schema.identity(database).schema_version == 2
    assert _query(database, "select shape_version from vs30_run") == [(2,)]
    assert ("readings_above_predrill",) in _query(
        database, "select name from pragma_table_info('vs30_input')"
    )


def test_a_site_context_of_another_build_is_refused(
    build: SimpleNamespace, tmp_path: Path
) -> None:
    other = tmp_path / "site_context.db"
    _site_context(other, dataclasses.replace(BUILD, build_id="b2"))
    database = tmp_path / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match="b2"):
        run.run(build.curated, other, database, PARAMETERS, run_info=RUN, workers=1)

    assert not database.exists()


def test_a_curated_database_that_is_none_is_refused(tmp_path: Path) -> None:
    curated = tmp_path / "curated.db"
    curated.write_text("not a database")
    database = tmp_path / "vs30_estimates.db"

    with pytest.raises(store.Vs30Error, match="curated.db"):
        run.run(curated, None, database, PARAMETERS, run_info=RUN, workers=1)

    assert not database.exists()
