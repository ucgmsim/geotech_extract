"""The curated database and the site context in one file."""

import shutil
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.curate import combine, run
from geotech_extract.db import schema, shape, site_context
from geotech_extract.db.records import RecordRef
from geotech_extract.parameters import curation_parameters, vs30_parameters
from geotech_extract.vs30 import run as vs30_run
from geotech_extract.vs30 import shape as vs30_shape
from geotech_extract.vs30 import store
from tests.curate.making import BUILD, DEPTHS, Extracted, trace

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

SETTINGS = curation_parameters(load_defaults()["parameters"])
SELF_DESCRIPTION = ("build_info", "data_dictionary", "vocabulary")
VS30_SETTINGS = vs30_parameters(load_defaults()["parameters"])
VS30_RUN = store.RunInfo(
    made_at="2026-12-03T01:02:03Z",
    package_version="0.9.0",
    git_commit="abc1234",
    settings="{}",
)


class Files:
    """A curated database and the site context of the same build.

    Record 7 holds a sounding twice; 8 and 9 hold the same sounding, so
    one of them is merged into the other; 11 holds only a flat trace, so
    the curated database has no row for it.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        made = Extracted(folder)
        self.seven = made.record(7)
        made.sounding(self.seven, "CPT_7_Raw01.xlsx", "Data", trace(DEPTHS))
        made.sounding(self.seven, "CPT_7_Raw01.csv", None, trace(DEPTHS))
        # A dilatometer test with the level its file assumes, and a profile.
        test = made.dilatometer(
            self.seven,
            "SDMT_7_Raw01.xlsx",
            [
                (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
                (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
            ],
            assumed_gwl_m=3.0,
            assumed_gwl_kind="assumed",
        )
        level = made.finding(
            self.seven, "SDMT_7_Raw01.xlsx", "DMT Setup", "groundwater level", 3.0,
            "assumed", test_kind="dilatometer",
        )  # fmt: skip
        made.link("dilatometer", test, level)
        made.profile(
            self.seven,
            "SDMT_7_AGS01.ags",
            [(1.0, 150.0), (2.0, 160.0)],
            "DMTT",
            source_kind="AGS file",
            location="SDMT-07, test 1",
        )
        self.eight = made.record(8, latitude=-41.0)
        self.nine = made.record(9, latitude=-41.0)
        made.sounding(self.eight, "CPT_8.csv", None, trace(DEPTHS, 2.0))
        made.sounding(self.nine, "CPT_9.csv", None, trace(DEPTHS, 2.0))
        self.eleven = made.record(11, latitude=-38.0)
        flat = [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS]
        made.sounding(self.eleven, "CPT_11.csv", None, flat)
        made.connection.commit()
        made.connection.close()
        self.as_extracted = made.path
        self.curated = folder / "curated.db"
        run.curate(
            made.path, self.curated, folder / "reports", SETTINGS, "0.9.0", "abc1234"
        )
        self.site_context = self.context("site_context.db", BUILD)
        self.combined = folder / "out" / "combined.db"

    def context(self, name: str, build: schema.BuildInfo) -> Path:
        """Write a site context of the four records under a build."""
        raster = self.folder / "vs30.tif"
        raster.write_bytes(b"raster")
        numbers = {7: self.seven, 8: self.eight, 9: self.nine, 11: self.eleven}
        index = pd.DataFrame(
            {
                "nzgd_id": list(numbers),
                "region": ["Canterbury", "Wellington", "Wellington", "Waikato"],
                "district": "unclassified",
                "city": "unclassified",
                "suburb": "unclassified",
                "model_vs30_foster_2019_m_per_s": [250.0, 300.0, 300.0, 180.0],
            }
        )
        path = self.folder / name
        site_context.build(
            path,
            index,
            {
                number: RecordRef(record_id, ("nzgd", str(number), ""))
                for number, record_id in numbers.items()
            },
            {"foster_2019_vs30": raster},
            build,
        )
        return path

    def combine(self) -> dict[str, int]:
        return combine.combine(self.curated, [self.site_context], self.combined)

    def estimate(self) -> Path:
        """Write the Vs30 estimates of the curated database, as ``gex vs30`` does."""
        path = self.folder / "vs30_estimates.db"
        vs30_run.run(
            self.curated,
            self.site_context,
            path,
            VS30_SETTINGS,
            run_info=VS30_RUN,
            workers=1,
        )
        return path

    def combine_with(self, estimates: Path) -> Path:
        """Combine the curated database and the site context with estimates."""
        path = self.folder / "out" / "combined_with_vs30.db"
        combine.combine(
            self.curated, [self.site_context], path, vs30_estimates=estimates
        )
        return path


def _query(database: Path, sql: str, *arguments: object) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql, arguments).fetchall()
    finally:
        connection.close()


def _all_rows(database: Path, table: shape.Table) -> list[tuple]:
    """Every row of a table, in the order of all its columns."""
    columns = ", ".join(column.name for column in table.columns)
    return _query(database, f"select {columns} from {table.name} order by {columns}")


def _as_kept(statement: str) -> str:
    """Give a statement as SQLite keeps it: without the comment above it or its ``;``."""
    lines = [line for line in statement.splitlines() if not line.startswith("-- ")]
    return "\n".join(lines).removesuffix(";")


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


@pytest.fixture
def estimates(files: Files) -> Path:
    return files.estimate()


def test_the_combined_file_has_the_tests_and_the_place_names(files: Files) -> None:
    counts = files.combine()

    assert _query(files.combined, "select count(*) from cpt") == _query(
        files.curated, "select count(*) from cpt"
    )
    assert _query(
        files.combined,
        "select r.source_record_id, p.region from record r"
        " join record_place_name p using (record_id) order by r.record_id",
    ) == [("7", "Canterbury"), ("8", "Wellington"), ("9", "Wellington")]
    assert counts["cpt"] == 2
    assert counts["cpt_reading"] == 2 * len(DEPTHS)
    assert counts["record_place_name"] == 3
    assert counts["model"] == 1
    connection = sqlite3.connect(files.combined)
    assert schema.type_faults(connection) == []
    assert connection.execute("pragma foreign_key_check").fetchall() == []
    assert connection.execute("pragma quick_check").fetchall() == [("ok",)]


def test_the_combined_file_has_the_dilatometer_tests(files: Files) -> None:
    counts = files.combine()

    assert _query(
        files.combined,
        "select r.source_record_id, d.source_file, d.assumed_gwl_m, f.kind,"
        " (select count(*) from dilatometer_reading g"
        "  where g.dilatometer_id = d.dilatometer_id)"
        " from dilatometer d join record r using (record_id)"
        " join value_source v on v.test_kind = 'dilatometer'"
        " and v.test_id = d.dilatometer_id join finding f using (finding_id)",
    ) == [("7", "SDMT_7_Raw01.xlsx", 3.0, "assumed", 2)]
    assert (counts["dilatometer"], counts["dilatometer_reading"]) == (1, 2)
    assert _query(
        files.combined,
        "select source_kind, source_location from velocity_profile",
    ) == [("AGS file", "SDMT-07, test 1")]


def test_every_table_of_the_curated_database_is_copied_whole(files: Files) -> None:
    files.combine()

    for table in shape.tables_of(shape.CURATED):
        if table.name in SELF_DESCRIPTION:
            continue
        columns = ", ".join(column.name for column in table.columns)
        sql = f"select {columns} from {table.name} order by {columns}"
        assert _query(files.combined, sql) == _query(files.curated, sql), table.name
    assert _query(files.combined, "select count(*) from merged_record") == [(1,)]
    assert _query(files.combined, "select count(*) from curation_run") == [(1,)]


def test_the_view_of_the_models_is_there(files: Files) -> None:
    files.combine()

    assert _query(
        files.combined,
        "select r.source_record_id, v.foster_2019_vs30, v.nlm_2025_gwl"
        " from record r join record_model_values v using (record_id)"
        " order by r.record_id",
    ) == [("7", 250.0, None), ("8", 300.0, None), ("9", 300.0, None)]


def test_the_role_is_combined_and_the_build_id_is_the_builds(files: Files) -> None:
    files.combine()

    assert _query(
        files.combined,
        "select role, build_id, schema_version, package_version, git_commit,"
        " built_at, catalog, settings from build_info",
    ) == [
        (
            "combined",
            "b1",
            schema.SCHEMA_VERSION,
            "0.9.0",
            "abc1234",
            "2026-11-26T01:02:03Z",
            "index.csv sha256:0",
            "{}",
        )
    ]
    described = {
        name
        for (name,) in _query(
            files.combined, "select distinct table_name from data_dictionary"
        )
    }
    assert {"cpt", "merged_test", "model", "record_place_name"} <= described
    assert ("build_info", "role", "combined") in _query(
        files.combined, "select table_name, column_name, word from vocabulary"
    )


def test_the_site_context_of_a_record_the_curated_database_does_not_hold_is_left_out(
    files: Files,
) -> None:
    """Record 11 was rejected whole: nothing of the combined file names it."""
    files.combine()

    held = {
        record_id
        for (record_id,) in _query(files.combined, "select record_id from record")
    }
    assert files.eleven not in held
    for table in ("record_place_name", "record_model_value"):
        named = {
            record_id
            for (record_id,) in _query(files.combined, f"select record_id from {table}")
        }
        assert named == held, table
    # The separate file has it still.
    assert (files.eleven,) in _query(
        files.site_context, "select record_id from record_place_name"
    )


def test_a_site_context_of_another_build_is_refused(files: Files) -> None:
    other = files.context(
        "other.db",
        schema.BuildInfo("b2", "0.9.0", "abc1234", "2026-11-27T01:02:03Z", "x", "{}"),
    )

    with pytest.raises(combine.CombineError, match="b2.*b1|b1.*b2"):
        combine.combine(files.curated, [other], files.combined)

    assert not files.combined.exists()


def test_a_database_that_is_not_curated_is_refused(files: Files) -> None:
    with pytest.raises(combine.CombineError, match="as extracted.*curated"):
        combine.combine(files.as_extracted, [files.site_context], files.combined)
    with pytest.raises(combine.CombineError, match="curated.*site context"):
        combine.combine(files.curated, [files.curated], files.combined)
    assert not files.combined.exists()


def test_a_file_that_is_no_database_of_ours_is_refused(files: Files) -> None:
    text = files.folder / "notes.db"
    text.write_text("not a database")
    empty = files.folder / "empty.db"
    sqlite3.connect(empty).close()

    for path in (text, empty, files.folder / "nowhere.db"):
        with pytest.raises(combine.CombineError, match=path.name):
            combine.combine(path, [files.site_context], files.combined)
        with pytest.raises(combine.CombineError, match=path.name):
            combine.combine(files.curated, [path], files.combined)
    assert not files.combined.exists()


def test_a_database_of_another_schema_version_is_refused(files: Files) -> None:
    older = files.folder / "older.db"
    shutil.copy(files.curated, older)
    connection = sqlite3.connect(older)
    connection.execute("update build_info set schema_version = schema_version - 1")
    connection.commit()
    connection.close()

    with pytest.raises(combine.CombineError, match="schema version.*build_info.*SQL"):
        combine.combine(older, [files.site_context], files.combined)


def test_a_combined_file_is_not_written_over(files: Files) -> None:
    files.combine()
    before = files.combined.read_bytes()

    with pytest.raises(combine.CombineError, match="already"):
        files.combine()

    assert files.combined.read_bytes() == before


def test_the_curated_database_alone_is_not_combined(files: Files) -> None:
    with pytest.raises(combine.CombineError, match="nothing to combine"):
        combine.combine(files.curated, [], files.combined)


def test_two_site_contexts_are_refused(files: Files) -> None:
    with pytest.raises(combine.CombineError, match="twice|two"):
        combine.combine(
            files.curated, [files.site_context, files.site_context], files.combined
        )
    assert not files.combined.exists()


def test_the_files_that_are_combined_are_not_changed(files: Files) -> None:
    before = [files.curated.read_bytes(), files.site_context.read_bytes()]

    files.combine()

    assert [files.curated.read_bytes(), files.site_context.read_bytes()] == before
    assert sorted(path.name for path in files.combined.parent.iterdir()) == [
        "combined.db"
    ]


def test_without_estimates_the_file_is_what_it_was(files: Files) -> None:
    """The combined file is made as before the estimates could be put in it.

    Its SQL, read back, is the statements of the role ``combined`` in their
    order, and its description of itself is that of ``schema.create``.
    """
    files.combine()
    made = files.folder / "made.db"
    schema.create(made, shape.COMBINED, BUILD)

    kept = [
        sql
        for (sql,) in _query(
            files.combined,
            "select sql from sqlite_master where sql is not null order by rowid",
        )
    ]
    assert kept == [
        _as_kept(statement) for statement in schema.statements(shape.COMBINED)
    ]
    for table in SELF_DESCRIPTION:
        sql = f"select * from {table} order by 1, 2, 3"
        assert _query(files.combined, sql) == _query(made, sql), table


def test_with_estimates_the_released_tables_are_those_of_the_combined_file(
    files: Files, estimates: Path
) -> None:
    files.combine()
    given = [files.curated, files.site_context, estimates]
    before = [path.read_bytes() for path in given]

    with_vs30 = files.combine_with(estimates)

    for table in shape.tables_of(shape.COMBINED):
        if table.name in SELF_DESCRIPTION:
            continue
        assert _all_rows(with_vs30, table) == _all_rows(files.combined, table), (
            table.name
        )
    # What the combined file says of its columns and words, the file with the
    # estimates says too; but the words of its role.
    every = "select * from data_dictionary"
    assert set(_query(files.combined, every)) <= set(_query(with_vs30, every))
    every = "select * from vocabulary"
    assert {
        row
        for row in _query(files.combined, every)
        if row[:2] != ("build_info", "role")
    } <= set(_query(with_vs30, every))
    assert _query(
        with_vs30,
        "select r.source_record_id, v.foster_2019_vs30 from record r"
        " join record_model_values v using (record_id) order by r.record_id",
    ) == [("7", 250.0), ("8", 300.0), ("9", 300.0)]
    assert [path.read_bytes() for path in given] == before
    assert sorted(path.name for path in with_vs30.parent.iterdir()) == [
        "combined.db",
        "combined_with_vs30.db",
    ]


def test_with_estimates_the_four_tables_are_those_of_the_estimates_file(
    files: Files, estimates: Path
) -> None:
    with_vs30 = files.folder / "out" / "combined_with_vs30.db"

    counts = combine.combine(
        files.curated, [files.site_context], with_vs30, vs30_estimates=estimates
    )

    for table in vs30_shape.OWN_TABLES:
        rows = _all_rows(estimates, table)
        assert _all_rows(with_vs30, table) == rows, table.name
        assert counts[table.name] == len(rows), table.name
    # Two soundings stand in the curated database, each with its estimates.
    assert _query(
        with_vs30, "select test_kind, count(*) from vs30_input group by 1"
    ) == [("cpt", 2)]
    assert _query(with_vs30, "select count(*) from vs30_estimate")[0][0] > 0
    # The limits on a profile the run used, and the count of the zeros where
    # no sampler sinks, are carried with the rest.
    assert _query(
        with_vs30, "select max_profile_start_m, max_profile_gap_m from vs30_run"
    ) == [(3.0, 5.0)]
    assert _query(with_vs30, "select tests_with_n_zero_not_used from vs30_input") == [
        (None,),
        (None,),
    ]
    connection = sqlite3.connect(with_vs30)
    try:
        tables = vs30_shape.tables_of(vs30_shape.COMBINED_WITH_VS30)
        assert schema.type_faults(connection, tables) == []
        assert connection.execute("pragma foreign_key_check").fetchall() == []
        assert connection.execute("pragma quick_check").fetchall() == [("ok",)]
        assert {
            name
            for (name,) in connection.execute(
                "select name from sqlite_master where type = 'table'"
            )
        } == {table.name for table in tables}
    finally:
        connection.close()


def test_with_estimates_the_file_says_what_it_is(files: Files, estimates: Path) -> None:
    with_vs30 = files.combine_with(estimates)

    # The released tables are of the released version; the estimates of the
    # version of their own shape, which their run gives.
    assert _query(
        with_vs30,
        "select role, build_id, schema_version, package_version, git_commit,"
        " built_at, catalog, settings from build_info",
    ) == [
        (
            "combined with vs30 estimates",
            "b1",
            schema.SCHEMA_VERSION,
            "0.9.0",
            "abc1234",
            "2026-11-26T01:02:03Z",
            "index.csv sha256:0",
            "{}",
        )
    ]
    assert _query(
        with_vs30, "select shape_version, curated_build_id from vs30_run"
    ) == [(vs30_shape.VERSION, "b1")]
    described = {
        name
        for (name,) in _query(
            with_vs30, "select distinct table_name from data_dictionary"
        )
    }
    assert {table.name for table in vs30_shape.OWN_TABLES} | {
        "cpt",
        "model",
    } <= described
    roles = _query(
        with_vs30,
        "select word from vocabulary where table_name = 'build_info'"
        " and column_name = 'role' order by word",
    )
    assert roles == [("combined with vs30 estimates",), ("vs30 estimates",)]
    assert ("vs30_estimate", "outcome", "estimated") in _query(
        with_vs30, "select table_name, column_name, word from vocabulary"
    )


def _changed_copy(files: Files, estimates: Path, *statements: str) -> Path:
    """Copy the file of estimates, and change it by the statements."""
    changed = files.folder / "changed.db"
    shutil.copy(estimates, changed)
    connection = sqlite3.connect(changed)
    try:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()
    return changed


def test_estimates_of_another_build_are_refused(files: Files, estimates: Path) -> None:
    other = _changed_copy(files, estimates, "update build_info set build_id = 'b2'")
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(combine.CombineError, match="build b2.*build b1"):
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=other
        )

    assert not target.exists()


def test_estimates_of_another_version_of_their_shape_are_refused(
    files: Files, estimates: Path
) -> None:
    older = _changed_copy(
        files, estimates, "update build_info set schema_version = schema_version + 1"
    )
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(
        combine.CombineError,
        match=f"version {vs30_shape.VERSION + 1}.*version {vs30_shape.VERSION}.*gex vs30",
    ):
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=older
        )

    assert not target.exists()


def test_estimates_of_the_shape_without_the_count_above_the_predrill_are_refused(
    files: Files, estimates: Path
) -> None:
    """Version 1 of their shape has no vs30_input.readings_above_predrill."""
    older = _changed_copy(
        files,
        estimates,
        "update build_info set schema_version = 1",
        "update vs30_run set shape_version = 1",
    )
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(
        combine.CombineError,
        match="version 1 of their shape; this version of gex puts version 2 with the "
        "tests: make the estimates again with `gex vs30`",
    ):
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=older
        )

    assert not target.exists()


def test_with_estimates_the_readings_above_each_predrill_depth_are_carried(
    files: Files,
) -> None:
    """The first sounding predrilled to 1.05 m: its ten readings above, from 0.1 m."""
    connection = sqlite3.connect(files.curated)
    try:
        ((first, second),) = connection.execute(
            "select min(cpt_id), max(cpt_id) from cpt"
        ).fetchall()
        connection.execute(
            "update cpt set predrill_depth_m = 1.05 where cpt_id = ?", (first,)
        )
        connection.commit()
    finally:
        connection.close()
    estimates = files.estimate()

    with_vs30 = files.combine_with(estimates)

    counts = (
        "select test_kind, test_id, readings_above_predrill from vs30_input"
        " order by test_id"
    )
    assert _query(with_vs30, counts) == _query(estimates, counts)
    assert _query(with_vs30, counts) == [("cpt", first, 10), ("cpt", second, 0)]


def test_a_file_that_is_not_one_of_estimates_is_refused(files: Files) -> None:
    target = files.folder / "out" / "combined_with_vs30.db"
    files.combine()
    text = files.folder / "notes.db"
    text.write_text("not a database")

    for path, role in (
        (files.curated, "curated"),
        (files.site_context, "site context"),
        (files.combined, "combined"),
    ):
        with pytest.raises(
            combine.CombineError,
            match=f"{path.name}.*role is '{role}', not 'vs30 estimates'.*gex vs30",
        ):
            combine.combine(
                files.curated, [files.site_context], target, vs30_estimates=path
            )
    for path in (text, files.folder / "nowhere.db"):
        with pytest.raises(combine.CombineError, match=path.name):
            combine.combine(
                files.curated, [files.site_context], target, vs30_estimates=path
            )
    assert not target.exists()


def test_estimates_that_name_a_test_the_curated_database_does_not_hold_are_refused(
    files: Files, estimates: Path
) -> None:
    """Of one build this cannot be; the test ids are the one link of the two."""
    target = files.folder / "out" / "combined_with_vs30.db"
    first = _query(estimates, "select min(test_id) from vs30_input")[0][0]
    record_id = _query(
        files.curated, "select record_id from cpt where cpt_id = ?", first
    )[0][0]

    gone = _changed_copy(
        files,
        estimates,
        f"update vs30_estimate set test_id = 20999999 where test_id = {first}",
        f"update vs30_input set test_id = 20999999 where test_id = {first}",
    )
    with pytest.raises(combine.CombineError, match="cpt 20999999.*curated.db.*1 test"):
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=gone
        )
    assert not target.exists()

    # A borehole is looked for among the boreholes: the id of a sounding is
    # not one.
    as_a_borehole = _changed_copy(
        files,
        estimates,
        "insert into vs30_input (test_kind, test_id, record_id, water_depth_m,"
        " water_depth_origin, hammer_energy_ratio_percent,"
        " hammer_energy_ratio_origin, borehole_diameter_mm,"
        " borehole_diameter_origin, readings_used, readings_left_out,"
        " tests_refused, tests_with_n_50_or_more, tests_with_n_zero,"
        " tests_with_n_zero_not_used, tests_unusable, tests_in_gravel,"
        " tests_in_other_soil, tests_in_layer_of_several_soils,"
        " tests_in_a_gap_of_the_log, tests_outside_the_log, has_soil_log)"
        f" values ('borehole', {first}, {record_id}, 2.0, 'default', 60.0,"
        " 'default', 100.0, 'default', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)",
    )
    with pytest.raises(combine.CombineError, match=f"borehole {first}"):
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=as_a_borehole
        )
    assert not target.exists()


def test_a_combined_file_with_estimates_is_not_written_over(
    files: Files, estimates: Path
) -> None:
    with_vs30 = files.combine_with(estimates)
    before = with_vs30.read_bytes()

    with pytest.raises(combine.CombineError, match="already"):
        files.combine_with(estimates)

    assert with_vs30.read_bytes() == before


def _nothing_at(target: Path) -> bool:
    """Whether nothing was left where a combined file would go, nor beside it."""
    return not target.parent.exists() or list(target.parent.iterdir()) == []


def test_estimates_of_another_curation_of_the_build_are_refused(
    files: Files, estimates: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Curation run again keeps the build id and the ids of the tests, not its run.

    The estimates are made; the curated database is then made again with
    another setting, which keeps the flat sounding of record 11 that the
    first left out. The build id is the same, and every test the estimates
    name is still there, but the tests are not those that were estimated.
    """
    ((first,),) = _query(files.curated, "select started_at from curation_run")
    again = "2001-02-03T04:05:06Z"
    # The two curations would else begin in one second, as a test runs.
    monkeypatch.setattr(run, "utc_now", lambda: again)
    settings = {
        **SETTINGS,
        "quality_filter": {**SETTINGS["quality_filter"], "constant_columns": []},
    }
    run.curate(
        files.as_extracted,
        files.curated,
        files.folder / "reports",
        settings,
        "0.9.0",
        "abc1234",
    )
    assert schema.identity(files.curated).build_id == "b1"
    assert _query(files.curated, "select count(*) from cpt") == [(3,)]
    target = files.folder / "out" / "combined_with_vs30.db"
    given = [files.curated, files.site_context, estimates]
    before = [path.read_bytes() for path in given]

    with pytest.raises(combine.CombineError) as raised:
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=estimates
        )

    assert str(raised.value) == (
        f"the Vs30 estimates of {estimates} were made from another curation of "
        f"the build b1: of the curated database whose curation began at {first}, "
        f"and {files.curated} is of the curation that began at {again}; run "
        "`gex vs30` again"
    )
    assert _nothing_at(target)
    assert [path.read_bytes() for path in given] == before

    # Made again of the curated database as it is, they are taken.
    files.estimate()
    combine.combine(
        files.curated, [files.site_context], target, vs30_estimates=estimates
    )
    assert _query(target, "select test_kind, count(*) from vs30_input group by 1") == [
        ("cpt", 3)
    ]
    assert _query(target, "select curation_started_at from vs30_run") == [(again,)]


def test_estimates_whose_run_names_another_build_are_refused(
    files: Files, estimates: Path
) -> None:
    # The run's site context is of its curated database's build (a condition
    # of vs30_run): a run of another build names it for both.
    changed = _changed_copy(
        files,
        estimates,
        "update vs30_run set curated_build_id = 'b9', site_context_build_id = 'b9'",
    )
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(combine.CombineError) as raised:
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=changed
        )

    assert str(raised.value) == (
        f"{changed} says in build_info that its estimates are of the build b1, "
        "and in vs30_run of the build b9: it is not the file `gex vs30` wrote; "
        "make it again with `gex vs30`"
    )
    assert _nothing_at(target)


def test_an_input_under_another_record_than_its_test_is_refused(
    files: Files, estimates: Path
) -> None:
    first = _query(estimates, "select min(test_id) from vs30_input")[0][0]
    ((held,),) = _query(
        files.curated, "select record_id from cpt where cpt_id = ?", first
    )
    changed = _changed_copy(
        files,
        estimates,
        f"update vs30_input set record_id = 10000099 where test_id = {first}",
    )
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(combine.CombineError) as raised:
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=changed
        )

    assert str(raised.value) == (
        f"the Vs30 estimates give the cpt {first} the record 10000099, and "
        f"{files.curated} holds it under the record {held} (1 test(s) in all): "
        "the estimates are not of this curated database; make them again with "
        "`gex vs30`"
    )
    assert _nothing_at(target)


@pytest.mark.parametrize(
    "table", ["vs30_run", "vs30_method", "vs30_input", "vs30_estimate"]
)
def test_a_damaged_file_of_estimates_is_refused_in_words(
    files: Files, estimates: Path, table: str
) -> None:
    damaged = _changed_copy(files, estimates, f"drop table {table}")
    target = files.folder / "out" / "combined_with_vs30.db"

    with pytest.raises(combine.CombineError) as raised:
        combine.combine(
            files.curated, [files.site_context], target, vs30_estimates=damaged
        )

    said = str(raised.value)
    assert said.startswith(f"{damaged} cannot be read as a file of Vs30 estimates: ")
    assert table in said
    assert _nothing_at(target)


def test_a_file_is_attached_for_a_block_and_left_attached_when_it_raises(
    tmp_path: Path,
) -> None:
    other = tmp_path / "other.db"
    sqlite3.connect(other).close()
    # Opened as the package opens the new file, by its URI: SQLite attaches a
    # database by its URI to a plain connection only where it was built to,
    # and the Python that uv downloads is not built so.
    connection = schema.open_new(tmp_path / "new.db", foreign_keys=False)

    def attached() -> list[str]:
        return [row[1] for row in connection.execute("PRAGMA database_list")]

    with combine._attached(connection, other):
        assert "source" in attached()
    assert "source" not in attached()
    with pytest.raises(ZeroDivisionError), combine._attached(connection, other):
        _ = 1 / 0
    # As before: the error reaches the caller, which closes the connection.
    assert "source" in attached()
    connection.close()


def test_the_first_row_of_a_query_of_the_estimates_is_in_the_order_of_their_key() -> (
    None
):
    connection = sqlite3.connect(":memory:")
    connection.execute("create table vs30_input (test_kind text, test_id integer)")
    select = (
        "SELECT i.test_kind, i.test_id FROM main.vs30_input i"
        " WHERE i.test_kind IN (?, ?)"
    )

    assert combine._first_and_count(connection, select) is None
    connection.executemany(
        "insert into vs30_input values (?, ?)",
        [
            ("cpt", 20_000_005),
            ("borehole", 30_000_002),
            ("cpt", 20_000_001),
            ("other", 1),
        ],
    )
    # By kind, then id; and the count of every row the query gives.
    assert combine._first_and_count(connection, select) == (
        ("borehole", 30_000_002),
        3,
    )
    connection.close()
