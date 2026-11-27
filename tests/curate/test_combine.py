"""The curated database and the site context in one file."""

import shutil
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.curate import combine, run
from geotech_extract.db import schema, shape, site_context
from geotech_extract.parameters import curation_parameters
from tests.curate.making import BUILD, DEPTHS, Extracted, trace

SETTINGS = curation_parameters(load_defaults()["parameters"])
SELF_DESCRIPTION = ("build_info", "data_dictionary", "vocabulary")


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
            {number: (record_id, ()) for number, record_id in numbers.items()},  # ty: ignore[invalid-argument-type]
            {"foster_2019_vs30": raster},
            build,
        )
        return path

    def combine(self) -> dict[str, int]:
        return combine.combine(self.curated, [self.site_context], self.combined)


def _query(database: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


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
