"""The whole pipeline, run with the gex commands on a small synthetic workspace."""

import contextlib
import gzip
import itertools
import json
import shutil
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner, Result

import geotech_extract
from geotech_extract import locks, parameters, pipeline, provenance, read, times
from geotech_extract.borehole import results as borehole_results
from geotech_extract.cli import app
from geotech_extract.config import load_config, load_defaults
from geotech_extract.db import schema
from geotech_extract.dilatometer import setup as dilatometer_setup
from geotech_extract.errors import PipelineError
from geotech_extract.fileio import sha256_file
from geotech_extract.pipeline import Layout
from geotech_extract.vs30 import inputs as vs30_inputs
from geotech_extract.vs30 import run as vs30_run
from geotech_extract.vs30.inputs import SptTest
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.cpt import synthetic as cpt_files
from tests.dilatometer import synthetic as dilatometer_files
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    DILATOMETER,
    DILATOMETER_AGS,
    NO_FILES,
    PDF_BOREHOLE,
    RECORDS,
    SEISMIC_ONLY,
)

# The pools of the lifted code fork worker processes, which Python warns about
# in a process with several threads, as the test process is.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

runner = CliRunner()


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """Make a workspace whose configuration names synthetic inputs."""
    return synthetic_workspace.make(tmp_path)


def _gex(*arguments: object) -> str:
    """Run one gex command, which must succeed, and return what it printed."""
    result = runner.invoke(app, [str(argument) for argument in arguments])
    assert result.exit_code == 0, result.output
    return result.output


def _column(database: Path, query: str) -> list:
    """Return the first column of the rows a query selects."""
    with contextlib.closing(sqlite3.connect(database)) as connection:
        return [row[0] for row in connection.execute(query)]


def _names(folder: Path) -> list[str]:
    """Return the names of what a folder holds, in order."""
    return sorted(path.name for path in folder.iterdir())


_REGISTRY_COLUMNS = (
    "kind, id, source, source_record_id, source_created_at, reading_key,"
    " fingerprint, first_build_id"
)
"""The columns of a registry of ids that no later build changes."""


def _registry_rows(registry: Path, columns: str = _REGISTRY_COLUMNS) -> list[tuple]:
    """Return the rows of a registry of ids, in the order of their ids."""
    with contextlib.closing(
        sqlite3.connect(f"file:{registry}?mode=ro", uri=True)
    ) as connection:
        return connection.execute(
            f"select {columns} from id_registry order by kind, id"
        ).fetchall()


def test_the_commands_take_a_workspace_from_a_catalog_to_the_results_of_the_stages(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)

    # A workspace has no location assignments to begin with, and the index
    # build does not start them unless it is told to.
    refused = runner.invoke(app, ["index", str(workspace.root)])
    assert refused.exit_code == 1
    assert refused.output == (
        f"Error: there are no location assignments at {layout.location_assignments}. "
        "To keep the assignments of an earlier build, copy its file there. To "
        "classify every record afresh from the boundary files, run "
        "`gex index` again with --new-location-assignments, but only for data "
        "that has no build yet, or if the assignments of the last build are "
        "lost (docs/tasks/run-a-sync-and-a-build.md).\n"
    )
    assert not layout.location_assignments.exists()
    assert not layout.record_index.exists()

    _gex("index", workspace.root, "--new-location-assignments")

    index = pd.read_csv(layout.record_index).set_index("nzgd_id")
    assert index.index.tolist() == list(RECORDS)
    assert index.loc[CPT, "district"] == "Toy City"
    assert index.loc[PDF_BOREHOLE, "district"] == "unclassified"
    assert index.loc[CPT, "model_vs30_foster_2019_m_per_s"] == 400.0
    # A workspace starts with no location assignments; the first index build
    # classifies every record and keeps the result for the next build.
    assignments = pd.read_csv(layout.location_assignments)
    assert assignments["nzgd_id"].tolist() == list(RECORDS)
    # Beside the index, what it was made from.
    stated = json.loads(layout.statement("index").read_text(encoding="utf-8"))
    began, ended = stated.pop("started_at"), stated.pop("ended_at")
    assert times.utc_seconds(began) <= times.utc_seconds(ended)
    inputs = workspace.root.parent / "inputs"
    assert stated == {
        "stage": "index",
        "record_index_sha256": sha256_file(layout.record_index),
        "catalog": {
            "file": "catalog.csv.gz",
            "sha256": sha256_file(inputs / "catalog.csv.gz"),
        },
        # The catalog is a plain file, not a sync's.
        "source": [],
        # A shapefile is read with the files beside it of its name.
        "boundaries": {
            key: {
                path.name: sha256_file(path)
                for path in sorted(inputs.glob(f"{stem}.*"))
            }
            for key, stem in (
                ("district_boundaries", "districts"),
                ("suburb_boundaries", "suburbs"),
            )
        },
        "rasters": {
            key: {"file": name, "sha256": sha256_file(inputs / name)}
            for key, name in (
                ("westerhoff_2018_gwl", "gwl.tif"),
                ("nlm_2025_gwd", "gwd.tif"),
                ("nlm_2025_gw_std", "gw_std.tif"),
                ("foster_2019_vs30", "vs30.tif"),
            )
        },
        "package_version": geotech_extract.__version__,
        "git_commit": provenance.code_commit(),
    }
    assert len(stated["boundaries"]["district_boundaries"]) > 1

    _gex("extract", workspace.root, "--workers", 2)

    assert sorted(path.name for path in layout.cpt_trace_dir.iterdir()) == [
        f"{CPT}.parquet",
        f"{CPT_COPY}.parquet",
    ]
    trace = pd.read_parquet(layout.cpt_trace_dir / f"{CPT}.parquet")
    assert trace["Depth"].tolist() == cpt_files.depths()
    assert trace["qc"].tolist() == cpt_files.cone_resistances(1.0)
    values = pd.read_csv(layout.supplemental_values)
    assert values["nzgd_id"].tolist() == [CPT, CPT_COPY]
    assert values["ground_water_level"].tolist() == [1.5, 1.5]
    assert values["gwl_method"].tolist() == ["stated"] * 2
    assert values["assumed_ground_water_level"].tolist() == [2.0, 2.0]
    # Beside the values of each sheet: every finding, the values chosen for
    # each record, and the cells under a label that were not read.
    findings = pd.read_csv(layout.supplemental_findings)
    of_one_record = findings[findings["nzgd_id"] == CPT]
    assert sorted(zip(of_one_record["quantity"], of_one_record["kind"])) == [
        ("groundwater_level", "assumed"),
        ("groundwater_level", "stated"),
        ("termination_reason", "target depth"),
    ]
    of_records = pd.read_csv(layout.supplemental_record_values).set_index("nzgd_id")
    assert of_records["groundwater_level"].to_dict() == {CPT: 1.5, CPT_COPY: 1.5}
    assert of_records["termination_reason_kind"].tolist() == ["target depth"] * 2
    assert pd.read_csv(layout.supplemental_unread).empty
    from_ags = list(borehole_results.read(layout.spt_results_dir, "AGS"))
    from_pdf = list(borehole_results.read(layout.spt_results_dir, "PDF"))
    assert [result.record for result in from_ags] == [AGS_BOREHOLE]
    assert [result.record for result in from_pdf] == [PDF_BOREHOLE]
    # The AGS borehole's file gives 2.50 m against both of its SPTs.
    readings = pd.read_csv(layout.spt_ags_groundwater)
    assert readings["nzgd_id"].tolist() == [AGS_BOREHOLE, AGS_BOREHOLE]
    assert readings["depth_m"].tolist() == [2.5, 2.5]
    assert readings["adopted"].tolist() == [True, False]
    assert from_ags[0].measured_gwl_m == 2.5
    # Its SPTs have their totals, so none was read from its increments.
    assert pd.read_csv(layout.spt_ags_increments).empty
    # The stage writes its results, their mark and its reports: no database.
    assert _names(layout.spt_results_dir.parent) == [
        "ags_groundwater_readings.csv",
        "ags_log.csv",
        "ags_spt_increments.csv",
        "ags_warnings",
        "pdf_pages.csv",
        "records",
    ]
    assert _names(layout.spt_results_dir) == ["ags", "complete", "pdf"]
    # Each stage ended, and states what its results were made from.
    stated = {
        kind: json.loads(layout.statement(kind).read_text(encoding="utf-8"))
        for kind in pipeline.EXTRACT_KINDS
    }
    assert _names(layout.statement("spt").parent) == sorted(
        f"{kind}.json" for kind in (*pipeline.EXTRACT_KINDS, "index")
    )
    assert {each["record_index_sha256"] for each in stated.values()} == {
        sha256_file(layout.record_index)
    }
    assert [each["source"] for each in stated.values()] == [[]] * 4


@pytest.mark.parametrize("fault", ["a record listed twice", "a record gone"])
def test_a_catalog_the_index_cannot_be_built_from_is_refused_in_one_line(
    workspace: Workspace, fault: str
) -> None:
    catalog = workspace.root.parent / "inputs" / "catalog.csv.gz"
    rows = pd.read_csv(catalog)
    if fault == "a record gone":
        _gex("index", workspace.root, "--new-location-assignments")
        rows.iloc[1:].to_csv(catalog, index=False)
        arguments = ["index", str(workspace.root)]
        words = "Error: the catalog lacks 1 record of the record index"
    else:
        pd.concat([rows, rows.iloc[:1]]).to_csv(catalog, index=False)
        arguments = ["index", str(workspace.root), "--new-location-assignments"]
        words = f"Error: the catalog {catalog} lists 1 record more than once"

    refused = runner.invoke(app, arguments)

    # An index refused is no index whose making ended.
    assert not Layout(workspace).statement("index").exists()
    # The build says what it is doing until it is refused, in one line.
    assert refused.exit_code == 1
    assert isinstance(refused.exception, SystemExit)
    line = refused.output.splitlines()[-1]
    assert line.startswith(words)
    assert sum(line.startswith("Error:") for line in refused.output.splitlines()) == 1
    # It says what it removed, and what it began, and what to do next.
    removed = (
        " Any statement of an earlier record index was removed: run `gex index`"
        " again when this is fixed, before `gex extract`."
    )
    assignments = Layout(workspace).location_assignments
    if fault == "a record gone":
        assert line.endswith(removed)
    else:
        assert line.endswith(
            removed + f" This run began the location assignments at {assignments},"
            " which hold no record: move that file away before you give `gex"
            " index` again with --new-location-assignments."
        )
        assert len(pd.read_csv(assignments)) == 0


def test_a_refusal_of_gex_index_without_a_full_stop_reads_as_a_sentence(
    workspace: Workspace,
) -> None:
    """A boundary file that states no coordinate system: the refusal ends in a full stop."""
    (workspace.root.parent / "inputs" / "districts.prj").unlink()

    refused = runner.invoke(
        app, ["index", str(workspace.root), "--new-location-assignments"]
    )

    assert refused.exit_code == 1
    line = refused.output.splitlines()[-1]
    assert line.startswith("Error: ")
    assert "no record can be placed in it. Any statement of an earlier record" in line


def test_every_step_can_be_run_again_in_the_same_workspace(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    steps = (
        ["index"],
        ["extract", "--workers", 2],
        ["build-db"],
        ["curate"],
        ["summary"],
    )
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--workers", 2)
    # Only the first build ever is said to be the first.
    _gex("build-db", workspace.root, "--first-build")
    _gex("curate", workspace.root)
    _gex("summary", workspace.root)

    def results() -> dict[str, object]:
        return {
            # Decompressed, because a gzip file records when it was written.
            "index": gzip.decompress(layout.record_index.read_bytes()),
            "values": layout.supplemental_values.read_bytes(),
            "summary": layout.record_summary.read_bytes(),
            "records": _column(
                layout.as_extracted_db,
                "select record_id || ' ' || source_record_id from record"
                " order by record_id",
            ),
            "soundings": _column(layout.curated_db, "select cpt_id from cpt"),
            "boreholes": _column(
                layout.curated_db, "select borehole_id from borehole order by 1"
            ),
            "tests": _column(layout.as_extracted_db, "select count(*) from spt_test"),
        }

    first = results()
    assignments = layout.location_assignments.read_bytes()

    # The second index build carries the assignments forward, unasked.
    for step, *options in steps:
        _gex(step, workspace.root, *options)

    assert results() == first
    assert layout.location_assignments.read_bytes() == assignments

    # Asking for new assignments when there are some is refused, not ignored.
    refused = runner.invoke(
        app, ["index", str(workspace.root), "--new-location-assignments"]
    )
    assert refused.exit_code == 1
    assert refused.output == (
        "Error: --new-location-assignments was given, but there are already "
        f"location assignments at {layout.location_assignments}. Leave the option "
        "out to keep them. Start afresh only if the assignments of the last "
        "build are lost (docs/tasks/run-a-sync-and-a-build.md).\n"
    )
    assert layout.location_assignments.read_bytes() == assignments
    # Each database took the place of the one before it: nothing is left
    # beside them.
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "as_extracted.db",
        "curated.db",
        "site_context.db",
    ]


def test_a_second_extraction_leaves_nothing_of_the_first(workspace: Workspace) -> None:
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--workers", 2)
    assert _names(layout.cpt_trace_dir) == [f"{CPT}.parquet", f"{CPT_COPY}.parquet"]
    assert _names(layout.failed_cpt_trace_dir) == []
    # A file an earlier run left in the folder of the status file, such as the
    # per-file status files of the AGS miner before it wrote the status once:
    # the stage starts from an empty folder, and it neither stays nor enters
    # the status.
    stray = layout.spt_ags_warnings_dir / "extraction_status_1_99.csv"
    stray.write_text(
        (layout.spt_ags_warnings_dir / "all_spt_ags_extraction_status.csv")
        .read_text()
        .replace(f"\n{AGS_BOREHOLE},", "\n99,")
    )

    # The second record's files are now declared unusable.
    with workspace.config_path.open("a") as config_file:
        config_file.write(
            "\n[parameters.cpt.known_special_cases]\n"
            f'CPT_{CPT_COPY} = "corrupt_file - declared unusable"\n'
        )
    _gex("extract", workspace.root, "--workers", 2)

    assert _names(layout.cpt_trace_dir) == [f"{CPT}.parquet"]
    assert _names(layout.failed_cpt_trace_dir) == [f"{CPT_COPY}.parquet"]
    status = pd.read_csv(
        layout.spt_ags_warnings_dir / "all_spt_ags_extraction_status.csv"
    )
    assert status["nzgd_id"].tolist() == [AGS_BOREHOLE]
    assert _names(layout.spt_ags_warnings_dir) == ["all_spt_ags_extraction_status.csv"]


def test_dilatometer_tests_go_from_source_files_to_the_as_extracted_database(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    synthetic_workspace.write_dilatometer_files(workspace)

    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--workers", 2)
    built = _gex("build-db", workspace.root, "--first-build")

    assert "dilatometers=2" in built
    extracted = layout.as_extracted_db
    with contextlib.closing(sqlite3.connect(extracted)) as connection:
        tests = connection.execute(
            "select r.source_record_id, r.source_type, d.dilatometer_id,"
            " d.source_kind, d.source_sheet, d.test_name, d.push, d.sounding_match,"
            " d.membrane_calibration_a_kpa, d.membrane_calibration_b_kpa,"
            " d.measured_gwl_m, d.measured_gwl_kind, d.assumed_gwl_m,"
            " d.assumed_gwl_kind, d.predrill_depth_m,"
            " (select count(*) from dilatometer_reading g"
            "  where g.dilatometer_id = d.dilatometer_id)"
            " from dilatometer d join record r using (record_id) order by 3"
        ).fetchall()
        readings = connection.execute(
            "select depth_m, a_kpa, b_kpa, c_kpa, p0_kpa, p1_kpa, p2_kpa"
            " from dilatometer_reading where dilatometer_id = 50000001"
            " order by reading_number"
        ).fetchall()
        linked = connection.execute(
            "select v.test_id, f.quantity, f.kind, f.value, f.source_sheet"
            " from value_source v join finding f using (finding_id)"
            " where v.test_kind = 'dilatometer' order by v.test_id, f.finding_id"
        ).fetchall()
        profiles = connection.execute(
            "select r.source_record_id, p.source_kind, p.source_sheet,"
            " p.source_column, p.source_location from velocity_profile p"
            " join record r using (record_id) order by p.velocity_profile_id"
        ).fetchall()
        faults = schema.type_faults(connection)
        orphans = connection.execute("pragma foreign_key_check").fetchall()
    count = len(dilatometer_files.READINGS)
    assert tests == [
        ("7", "DMT", 50_000_001, "file of the investigation", "DMT Data", "SDMT-01", "1", "matched", dilatometer_files.DELTA_A, dilatometer_files.DELTA_B, None, None, 3.0, "assumed", 1.5, count),
        ("8", "DMT", 50_000_002, "AGS file", "DMTT", "SDMT-02", "1", "matched", dilatometer_files.DELTA_A, dilatometer_files.DELTA_B, 0.8, "measured", None, None, 1.5, count),
    ]  # fmt: skip
    # Each reading as the workbook has it: an empty cell is empty.
    assert readings == [
        tuple(None if cell is None else float(cell) for cell in reading)
        for reading in dilatometer_files.READINGS
    ]
    assert linked == [
        (50_000_001, "predrill depth", "stated", 1.5, "DMT Setup"),
        (50_000_001, "groundwater level", "assumed", 3.0, "DMT Setup"),
        (50_000_002, "predrill depth", "stated", 1.5, "DMTG"),
        (50_000_002, "groundwater level", "measured", 0.8, "DMTG"),
    ]
    # The workbook gives its record a profile; the AGS file gives one where
    # no workbook does, and says where in the file it is.
    assert profiles == [
        ("7", "file of the investigation", "Seismic Data", "Vs (m/s)", None),
        ("8", "AGS file", "DMTT", "DMTT_SWV", "SDMT-02, test 1"),
    ]
    assert (faults, orphans) == ([], [])
    # No person of the workbook or of the AGS file is in the database.
    dump = "\n".join(sqlite3.connect(extracted).iterdump())
    for person in dilatometer_files.PEOPLE:
        assert person not in dump

    # A second build gives every test the id it had.
    _gex("build-db", workspace.root)
    assert _column(extracted, "select dilatometer_id from dilatometer order by 1") == [
        50_000_001,
        50_000_002,
    ]


def test_dilatometer_tests_go_from_the_as_extracted_database_to_the_summary(
    workspace: Workspace,
) -> None:
    """The steps after the build carry the tests, their values and their profiles."""
    layout = Layout(workspace)
    synthetic_workspace.write_dilatometer_files(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--workers", 2)
    _gex("build-db", workspace.root, "--first-build")

    assert "2 dilatometer tests" in _gex("curate", workspace.root)
    _gex("combine", workspace.root)
    _gex("summary", workspace.root)

    tests = (
        "select r.source_record_id, d.dilatometer_id, d.source_kind, d.assumed_gwl_m,"
        " d.measured_gwl_m, d.predrill_depth_m,"
        " (select count(*) from dilatometer_reading g"
        "  where g.dilatometer_id = d.dilatometer_id)"
        " from dilatometer d join record r using (record_id) order by 2"
    )
    links = (
        "select v.test_id, f.quantity, f.kind, f.value from value_source v"
        " join finding f using (finding_id) where v.test_kind = 'dilatometer'"
        " order by v.test_id, f.finding_id"
    )
    profiles = (
        "select r.source_record_id, p.source_kind, p.source_location,"
        " (select count(*) from velocity_reading g"
        "  where g.velocity_profile_id = p.velocity_profile_id)"
        " from velocity_profile p join record r using (record_id)"
        " order by p.velocity_profile_id"
    )
    count = len(dilatometer_files.READINGS)
    for database in (layout.as_extracted_db, layout.curated_db, layout.combined_db):
        with contextlib.closing(sqlite3.connect(database)) as connection:
            assert connection.execute(tests).fetchall() == [
                ("7", 50_000_001, "file of the investigation", 3.0, None, 1.5, count),
                ("8", 50_000_002, "AGS file", None, 0.8, 1.5, count),
            ], database.name
            # What the reader remarked of a test goes with it: the AGS file
            # states no unit for its calibrations.
            assert connection.execute(
                "select reader_marks from dilatometer order by dilatometer_id"
            ).fetchall() == [(None,), (dilatometer_setup.NO_UNIT_HOLD_AS_KPA,)]
            assert connection.execute(links).fetchall() == [
                (50_000_001, "predrill depth", "stated", 1.5),
                (50_000_001, "groundwater level", "assumed", 3.0),
                (50_000_002, "predrill depth", "stated", 1.5),
                (50_000_002, "groundwater level", "measured", 0.8),
            ], database.name
            assert connection.execute(profiles).fetchall() == [
                ("7", "file of the investigation", None, 3),
                ("8", "AGS file", "SDMT-02, test 1", count),
            ], database.name
            assert schema.type_faults(connection) == [], database.name
            assert connection.execute("pragma foreign_key_check").fetchall() == []
    # Nothing was decided about them: no test is a copy, none is left out.
    assert _column(
        layout.curated_db,
        "select count(*) from merged_test where test_kind = 'dilatometer'",
    ) == [0]
    assert _column(layout.curated_db, "select count(*) from rejected_record") == [0]

    summary = pd.read_csv(layout.record_summary).set_index("source_record_id")
    of_the_two = summary.loc[[DILATOMETER, DILATOMETER_AGS]]
    assert of_the_two["availability"].tolist() == ["has data", "has data"]
    assert of_the_two["dilatometer_test_count"].tolist() == [1, 1]
    assert of_the_two["vs_profile_count"].tolist() == [1, 1]
    assert of_the_two["sounding_count"].tolist() == [0, 0]
    assert of_the_two["source_files"].tolist() == [
        "SDMT_7_Raw01.xlsx",
        "SDMT_8_AGS01.ags",
    ]
    assert summary["dilatometer_test_count"].sum() == 2

    con = read.open_database(layout.curated_db, layout.site_context_db)
    try:
        found = read.dilatometer_tests(con)
        assert found["source_record_id"].tolist() == ["7", "8"]
        assert found["reader_marks"].tolist() == [
            None,
            dilatometer_setup.NO_UNIT_HOLD_AS_KPA,
        ]
        assert found["reading_count"].tolist() == [count, count]
        of_the_ags_file = read.dilatometer_readings(con, source_record_id=8)
        assert of_the_ags_file["depth_m"].tolist() == [
            reading[0] for reading in dilatometer_files.READINGS
        ]
        assert of_the_ags_file["p0_kpa"].tolist() == [
            reading[4] for reading in dilatometer_files.READINGS
        ]
        chosen = read.findings(con, dilatometer_id=50_000_002)
        assert chosen[chosen["is_chosen"] == 1]["quantity"].tolist() == [
            "predrill depth",
            "groundwater level",
        ]
        of_the_profile = read.velocity_readings(con, source_record_id=8)
        # The AGS file has a velocity beside every reading.
        assert of_the_profile["velocity_m_per_s"].tolist() == [160, 170, 180]
        assert read.resolve(con, "dilatometer", 50_000_001)["status"] == "row"
    finally:
        con.close()


def test_velocity_profiles_go_from_source_files_to_the_databases(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    # The two CPT records that hold the same trace also hold the same seismic
    # sheet, and a third CPT record has nothing but a seismic sheet.
    synthetic_workspace.write_seismic_files(workspace)

    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--only", "velocity", "--workers", 2)

    report = pd.read_csv(layout.velocity_columns)
    assert report["nzgd_id"].tolist() == [CPT, CPT_COPY, SEISMIC_ONLY]
    assert report["decision"].tolist() == ["accepted"] * 3
    readings = pd.read_csv(layout.velocity_measurements)
    assert readings["velocity_m_per_s"].tolist() == [150, 180, 210] * 3
    assert not layout.cpt_trace_dir.exists()

    _gex("extract", workspace.root, "--workers", 2)
    _gex("build-db", workspace.root, "--first-build")

    extracted = layout.as_extracted_db
    profiles = (
        "select r.source_record_id from velocity_profile p"
        " join record r on r.record_id = p.record_id order by p.velocity_profile_id"
    )
    assert _column(extracted, profiles) == [str(CPT), str(CPT_COPY), str(SEISMIC_ONLY)]
    assert _column(extracted, "select count(*) from velocity_reading") == [9]
    # A record with a velocity profile and no CPT trace still has a record row.
    assert _column(
        extracted, "select source_record_id from record order by record_id"
    ) == [
        str(record)
        for record in (CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE, SEISMIC_ONLY)
    ]

    _gex("curate", workspace.root)

    # The second CPT record is merged into the first, and its copy of the
    # profile is folded into the profile of the first.
    curated = layout.curated_db
    assert _column(curated, profiles) == [str(CPT), str(SEISMIC_ONLY)]
    assert _column(curated, "select count(*) from velocity_reading") == [6]
    assert _column(extracted, profiles) == [str(CPT), str(CPT_COPY), str(SEISMIC_ONLY)]
    of_the_first, of_the_copy, _ = _column(
        extracted, "select velocity_profile_id from velocity_profile order by 1"
    )
    assert _column(
        curated,
        "select merged_test_id || ' into ' || into_test_id || ': ' || rule"
        " from merged_test where test_kind = 'velocity_profile'",
    ) == [f"{of_the_copy} into {of_the_first}: same test in a merged record"]

    _gex("summary", workspace.root)

    summary = pd.read_csv(layout.record_summary).set_index("source_record_id")
    assert summary["vs_profile_count"].to_dict() == {
        CPT: 1,
        CPT_COPY: 0,
        AGS_BOREHOLE: 0,
        PDF_BOREHOLE: 0,
        NO_FILES: 0,
        SEISMIC_ONLY: 1,
        DILATOMETER: 0,
        DILATOMETER_AGS: 0,
    }
    assert summary["vp_profile_count"].sum() == 0


def test_the_results_of_the_stages_become_the_databases(
    workspace: Workspace,
) -> None:
    """The real stages, from source files, feed the database of the new shape."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)

    # No build has given an id yet, and a build must be told so.
    with pytest.raises(
        PipelineError, match="If a registry was ever made for these data"
    ):
        pipeline.build_databases(workspace, load_config(workspace.config_path))
    # A first database that fails leaves no second.
    assert not layout.as_extracted_db.exists()
    assert not layout.site_context_db.exists()
    pipeline.build_databases(
        workspace, load_config(workspace.config_path), first_build=True
    )
    first = sorted(_column(layout.as_extracted_db, "select cpt_id from cpt"))
    # A second build over the same results gives every reading the same id.
    pipeline.build_databases(workspace, load_config(workspace.config_path))

    database = layout.as_extracted_db
    assert sorted(_column(database, "select cpt_id from cpt")) == first
    assert len(first) == 2
    assert _column(database, "select role from build_info") == ["as extracted"]
    assert _column(
        database, "select source_record_id from record order by record_id"
    ) == [str(CPT), str(CPT_COPY), str(AGS_BOREHOLE), str(PDF_BOREHOLE)]
    # The values beside the trace, the measured level apart from the assumed.
    assert set(
        _column(
            database,
            "select measured_gwl_m || ' ' || assumed_gwl_m || ' ' || termination_class"
            " from cpt",
        )
    ) == {"1.5 2.0 target depth"}
    assert _column(
        database, "select source_file_kind from borehole order by borehole_id"
    ) == ["AGS", "PDF"]
    assert _column(database, "select count(*) from spt_test")[0] > 0
    assert _column(database, "select count(*) from finding")[0] > 0
    assert _column(database, "select count(*) from value_source")[0] > 0
    with contextlib.closing(sqlite3.connect(database)) as connection:
        assert schema.type_faults(connection) == []
        assert connection.execute("pragma foreign_key_check").fetchall() == []
    # The settings of the build name no path of this machine, and are those
    # of the extraction: curation has its own, recorded with its run.
    settings = _column(database, "select settings from build_info")[0]
    assert str(workspace.root.parent) not in settings
    assert sorted(json.loads(settings)["parameters"]) == ["borehole", "cpt", "velocity"]

    # The site context is of the same build, and of the same records.
    context = layout.site_context_db
    assert _column(context, "select role from build_info") == ["site context"]
    assert _column(context, "select build_id from build_info") == _column(
        database, "select build_id from build_info"
    )
    records = _column(database, "select record_id from record order by record_id")
    # The borehole outside every boundary has no name of a place, and the
    # values of the models all the same.
    assert (
        _column(context, "select record_id from record_place_name order by record_id")
        == records[:3]
    )
    assert (
        _column(context, "select record_id from record_model_values order by record_id")
        == records
    )
    assert _column(
        context,
        "select westerhoff_2018_gwl || ' ' || nlm_2025_gwl || ' ' ||"
        " nlm_2025_gwl_stddev || ' ' || foster_2019_vs30 || ' ' ||"
        " foster_2019_vs30_stddev from record_model_values order by record_id",
    ) == ["1.0 2.0 3.0 400.0 0.5"] * len(records)
    assert _column(context, "select raster_file from model order by model") == [
        "vs30.tif",
        "vs30.tif",
        "gwd.tif",
        "gw_std.tif",
        "gwl.tif",
    ]
    assert str(workspace.root.parent) not in "\n".join(
        str(cell)
        for table in ("model", "record_place_name", "build_info")
        for cell in _column(context, f"select * from {table}")
    )
    with contextlib.closing(sqlite3.connect(context)) as connection:
        assert schema.type_faults(connection) == []
        assert connection.execute("pragma foreign_key_check").fetchall() == []

    # Curation makes of it the database with one row for each physical test.
    pipeline.curate(workspace, load_config(workspace.config_path))
    curated = layout.curated_db
    assert _column(curated, "select role from build_info") == ["curated"]
    assert sorted(
        json.loads(_column(curated, "select settings from curation_run")[0])
    ) == ["calibration", "identical", "near_identical", "quality_filter"]
    with contextlib.closing(sqlite3.connect(curated)) as connection:
        assert schema.type_faults(connection) == []
        assert connection.execute("pragma foreign_key_check").fetchall() == []
    # The two CPT records hold the same sounding: one record stands with it.
    assert _column(curated, "select count(*) from cpt") == [1]
    assert _column(
        curated,
        "select m.source_record_id || ' into ' || i.source_record_id from"
        " merged_record d join record m on m.record_id = d.merged_record_id"
        " join record i on i.record_id = d.into_record_id",
    ) == [f"{CPT_COPY} into {CPT}"]
    # Every id of the as-extracted database is a row here, or has its reason.
    resolved = set(_column(curated, "select cpt_id from cpt")) | set(
        _column(
            curated, "select merged_test_id from merged_test where test_kind = 'cpt'"
        )
    )
    assert resolved == set(first)
    assert sorted(path.name for path in layout.curation_reports_dir.iterdir()) == [
        "borehole_readings_apart.csv",
        "near_identical_calibration_borehole.csv",
        "near_identical_calibration_cpt.csv",
        "not_merged.csv",
        "value_conflicts.csv",
    ]


def test_the_whole_chain_from_source_files_to_the_summary(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commands of a build, in their order, and the result read back."""
    # Each reading of the clock is a second after the one before, however
    # fast the builds of the test are: the times of its builds are in the
    # order of the builds.
    seconds = itertools.count(times.utc_seconds("2026-01-01T00:00:00Z"))
    monkeypatch.setattr(
        provenance, "now", lambda: datetime.fromtimestamp(next(seconds), UTC)
    )
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)

    # The first build must be said to be the first, and the message says how.
    refused = runner.invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code == 1
    assert refused.output.startswith(
        f"Error: no registry of ids is at {workspace.root / 'state' / 'id_registry.db'}:"
    )
    # It asks for no copy of a registry: it says to stop, and where to read.
    # One condition, the strict one: a person whose registry is lost cannot
    # take it for theirs.
    assert (
        "If a registry was ever made for these data, stop "
        "and tell the person who looks after the data: the registry is lost, or "
        "the configuration names the wrong place (read The registry of ids is "
        "missing, in docs/tasks/run-a-sync-and-a-build.md)"
    ) in " ".join(refused.output.split())
    assert "Put the registry" not in refused.output
    # Then how to make the registry again, in the workspace of the last
    # build, as the recipe says: this one has no database to make it from.
    # The option that begins a new registry comes last.
    assert " ".join(refused.output.split()).endswith(
        "in docs/tasks/run-a-sync-and-a-build.md). To make the registry again "
        "from the as-extracted database of the last build: `gex restore-registry "
        "<workspace of the last build>`, the last workspace where `gex build-db` "
        "ended with this registry (not this one, which has no as-extracted "
        "database). Only where no registry was ever made for these data (the "
        "practice workspace, a new set of data, or the first build of part of "
        "NZGD with a new registry of its own, set under `id_registry` before it; "
        "never a copy of the shared registry): `gex build-db <workspace> "
        "--first-build`."
    )
    assert "Traceback" not in refused.output
    # Nor can anything later run before it.
    refused = runner.invoke(app, ["curate", str(workspace.root)])
    assert refused.exit_code == 1
    assert "gex build-db" in refused.output

    built = _gex("build-db", workspace.root, "--first-build")
    assert "as_extracted.db" in built
    # The last line names the registry of ids that the build used, and how
    # many ids it holds after this build.
    registry = workspace.root / "state" / "id_registry.db"
    with contextlib.closing(
        sqlite3.connect(f"file:{registry}?mode=ro", uri=True)
    ) as db:
        (ids,) = db.execute("select count(*) from id_registry").fetchone()
    assert ids > 0
    assert built.splitlines()[-1] == (
        f"{registry.resolve()}: the registry of ids that this build numbered "
        f"with, which holds {ids} ids after this build"
    )
    assert "curated.db" in _gex("curate", workspace.root)
    _gex("combine", workspace.root)
    assert f"record_summary.csv: {len(RECORDS)} records" in _gex(
        "summary", workspace.root
    )
    # A combined file is not written over, and another name is taken.
    refused = runner.invoke(app, ["combine", str(workspace.root)])
    assert refused.exit_code == 1
    assert "already there" in refused.output
    _gex("combine", workspace.root, "--output", workspace.root / "other.db")

    # A second build needs no flag, and refuses the one of the first.
    refused = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])
    assert refused.exit_code == 1
    assert "this is not the first build" in refused.output
    _gex("build-db", workspace.root)
    # The curated database is now of the build before: nothing is made of
    # the two together until it is made again.
    for command in (
        ["combine", "--output", str(workspace.root / "third.db")],
        ["summary"],
    ):
        refused = runner.invoke(app, [command[0], str(workspace.root), *command[1:]])
        assert refused.exit_code == 1, command
        assert "only the databases of one build" in refused.output
        assert "Traceback" not in refused.output
    assert not (workspace.root / "third.db").exists()
    _gex("curate", workspace.root)
    _gex("summary", workspace.root)

    con = read.open_database(layout.curated_db, layout.site_context_db)
    try:
        assert read.soundings(con)["source_record_id"].tolist() == [str(CPT)]
        assert read.resolve_record(con, CPT_COPY)["into_source_record_id"] == str(CPT)
        assert len(read.boreholes(con)) == 2
        assert len(read.place_names(con)) == 3
    finally:
        con.close()
    one = read.open_database(workspace.root / "other.db")
    try:
        assert len(read.model_values(one)) == 4
    finally:
        one.close()
    summary = pd.read_csv(layout.record_summary).set_index("source_record_id")
    assert summary["availability"].to_dict() == {
        CPT: "has data",
        CPT_COPY: "merged",
        AGS_BOREHOLE: "has data",
        PDF_BOREHOLE: "has data",
        NO_FILES: "no data",
        SEISMIC_ONLY: "no data",
        DILATOMETER: "no data",
        DILATOMETER_AGS: "no data",
    }

    # A registry that is lost is made again from the database, and the
    # next build gives every reading the id it had.
    ids = sorted(_column(layout.as_extracted_db, "select cpt_id from cpt"))
    # The workspace names no root: its registry is its own, as it always was,
    # held by the lock beside it, as every registry is.
    registry = workspace.root / "state" / "id_registry.db"
    assert list(workspace.root.parent.rglob("*id_registry.lock")) == [
        workspace.root / "state" / "id_registry.lock"
    ]
    registry.unlink()
    refused = runner.invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code == 1
    assert "gex restore-registry" in refused.output
    _gex("restore-registry", workspace.root)
    _gex("build-db", workspace.root)
    assert sorted(_column(layout.as_extracted_db, "select cpt_id from cpt")) == ids


def test_a_registry_lost_with_every_build_comes_back_from_a_curated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only ``curated.db`` is left of the last build, and no id changes.

    The disk that held the registry of ids and every workspace is lost. What
    is left is a ``curated.db`` that was handed over. It holds a copy of the
    registry: put in the place of the as-extracted database of a new
    workspace, it makes the registry again, and the next build gives every
    record and test the id it had.
    """
    seconds = itertools.count(times.utc_seconds("2026-01-01T00:00:00Z"))
    monkeypatch.setattr(
        provenance, "now", lambda: datetime.fromtimestamp(next(seconds), UTC)
    )
    tests_of = (("record", "record_id"), ("cpt", "cpt_id"), ("borehole", "borehole_id"))

    lost = synthetic_workspace.make(tmp_path / "lost")
    _gex("index", lost.root, "--new-location-assignments")
    _gex("extract", lost.root)
    _gex("build-db", lost.root, "--first-build")
    _gex("curate", lost.root)
    before = Layout(lost)
    given = _registry_rows(lost.root / "state" / "id_registry.db")
    assert given
    ids = {
        table: sorted(_column(before.as_extracted_db, f"select {column} from {table}"))
        for table, column in tests_of
    }
    assert all(ids.values())

    # A new workspace of the same source files. All that it has of the lost
    # build is the curated database, under the name that the command reads.
    new = synthetic_workspace.make(tmp_path / "new")
    after = Layout(new)
    after.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(before.curated_db, after.as_extracted_db)
    made = " ".join(_gex("restore-registry", new.root).split())
    registry = new.root / "state" / "id_registry.db"
    assert f"{registry}: made again from as_extracted.db" in made
    assert f"with its {len(given)} ids" in made
    # Every column, the last build of each id too: the copy is whole.
    whole = _REGISTRY_COLUMNS + ", last_build_id"
    assert _registry_rows(registry, whole) == _registry_rows(
        lost.root / "state" / "id_registry.db", whole
    )

    # The build of the new workspace writes its own database over the copy,
    # gives no new id, and every record and test has the id it had.
    _gex("index", new.root, "--new-location-assignments")
    _gex("extract", new.root)
    built = _gex("build-db", new.root)
    assert f"which holds {len(given)} ids after this build" in " ".join(built.split())
    for table, column in tests_of:
        assert (
            sorted(_column(after.as_extracted_db, f"select {column} from {table}"))
            == ids[table]
        ), table
    assert _registry_rows(registry) == given
    compared = _gex(
        "compare", before.as_extracted_db, after.as_extracted_db, "--ids-only"
    )
    assert f"ids of A that B does not keep: 0 of {len(given)}" in compared


def test_an_n_of_0_of_a_borehole_log_reaches_the_inputs_of_the_vs30_step(
    workspace: Workspace,
) -> None:
    """The sampler sank in sand with no blow: an N of 0 all the way, not no N."""
    layout = Layout(workspace)
    log = workspace.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    first = b'"BH01","1.50","12","2,3/3,3,3,3","12"'
    assert log.read_bytes().count(first) == 1
    log.write_bytes(
        log.read_bytes().replace(first, b'"BH01","1.50","0","0/0,0,0,0","0"')
    )
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    _gex("build-db", workspace.root, "--first-build")
    _gex("curate", workspace.root)

    (result,) = borehole_results.read(layout.spt_results_dir, "AGS")
    assert result.tests[["depth_m", "main", "nval"]].iloc[0].tolist() == [1.5, "0", "0"]
    with contextlib.closing(sqlite3.connect(layout.curated_db)) as curated:
        (borehole_id,) = [
            row[0]
            for row in curated.execute(
                "SELECT borehole_id FROM borehole JOIN record USING (record_id)"
                " WHERE source_record_id = ?",
                (str(AGS_BOREHOLE),),
            )
        ]
        (borehole,) = vs30_run.boreholes_of(curated, None, [borehole_id])
    assert borehole.tests == (SptTest(1.5, 0.0, None), SptTest(3.0, 25.0, None))
    chosen = vs30_inputs.tests_chosen(
        borehole.tests, parameters.vs30_parameters(load_defaults()["parameters"])
    )
    assert chosen.n_value == (0.0, 25.0)
    assert chosen.n_zero == 1


def _under(folder: Path) -> dict[Path, bytes | None]:
    """What a folder holds: each file with its bytes, each folder with None."""
    return {
        path: None if path.is_dir() else path.read_bytes()
        for path in sorted(folder.rglob("*"))
    }


def _refused_in_one_line(arguments: list[str], holder: str) -> None:
    """Run a gex command that a holder of a lock refuses, in one line."""
    refused = runner.invoke(app, arguments)
    assert refused.exit_code == 1, refused.output
    assert refused.output.startswith("Error: the lock ")
    assert holder in refused.output
    assert len(refused.output.splitlines()) == 1


def test_a_workspace_with_a_source_root_builds_from_what_the_sync_keeps(
    tmp_path: Path,
) -> None:
    """The mirror, the catalog and the registry of ids are found under the root."""
    workspace = synthetic_workspace.make(tmp_path)
    layout = Layout(workspace)
    source = tmp_path / "root" / "local"
    (source / "state").mkdir(parents=True)
    # As a sync leaves them: the files in the mirror, the catalog in state/.
    workspace.files_dir.rename(source / "mirror")
    workspace.files_dir.mkdir()
    catalog = tmp_path / "inputs" / "catalog.csv.gz"
    catalog.rename(source / "state" / "investigation_catalog.csv.gz")
    text = workspace.config_path.read_text()
    named = f"investigation_catalog = {json.dumps(str(catalog))}"
    assert named in text
    workspace.config_path.write_text(
        text.replace(named, f"root = {json.dumps(str(tmp_path / 'root'))}")
    )

    _gex("index", workspace.root, "--new-location-assignments")
    assert pd.read_csv(layout.record_index)["nzgd_id"].tolist() == list(RECORDS)
    _gex("extract", workspace.root, "--workers", 2)
    assert _names(layout.cpt_trace_dir) == [f"{CPT}.parquet", f"{CPT_COPY}.parquet"]
    # The index and each stage say that they read the sync's catalog and
    # mirror, which no run of the sync has made: there is no store.
    for stage in ("index", *pipeline.EXTRACT_KINDS):
        stated = json.loads(layout.statement(stage).read_text(encoding="utf-8"))
        assert stated["source"] == [{"sync": str(source.resolve()), "last_run": None}]
    _gex("build-db", workspace.root, "--first-build")

    registry = source / "state" / "id_registry.db"
    assert registry.is_file()
    assert not (workspace.root / "state").exists()
    ids = _column(layout.as_extracted_db, "select cpt_id from cpt order by 1")
    assert len(ids) == 2
    # A second build finds the registry, and gives every reading its id.
    _gex("build-db", workspace.root)
    assert _column(layout.as_extracted_db, "select cpt_id from cpt order by 1") == ids

    # While another holds the registry, a build is refused in one line, and
    # nothing is written: not the registry, not a database, nothing beside.
    lock = source / "state" / "id_registry.lock"
    with locks.hold(lock, shared=False, holder="gex build-db another"):
        before, written = _under(tmp_path), registry.stat().st_mtime_ns
        _refused_in_one_line(["build-db", str(workspace.root)], "gex build-db another")
        assert _under(tmp_path) == before
        assert registry.stat().st_mtime_ns == written

    # A registry that is lost is made again under the root, under its lock.
    registry.unlink()
    with locks.hold(lock, shared=False, holder="gex build-db another"):
        before = _under(tmp_path)
        _refused_in_one_line(
            ["restore-registry", str(workspace.root)], "gex build-db another"
        )
        assert _under(tmp_path) == before
    _gex("restore-registry", workspace.root)
    assert registry.is_file()
    assert not (workspace.root / "state").exists()
    _gex("build-db", workspace.root)
    assert _column(layout.as_extracted_db, "select cpt_id from cpt order by 1") == ids


def test_results_that_a_build_cannot_use_are_refused_in_one_line(
    workspace: Workspace,
) -> None:
    """A values file of an earlier version: the command says what to run."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    values = pd.read_csv(layout.supplemental_values)
    values.drop(columns=["assumed_ground_water_level", "collapse_depth"]).to_csv(
        layout.supplemental_values, index=False
    )

    refused = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])

    assert refused.exit_code == 1
    assert refused.output.startswith("Error: the databases were not built: ")
    assert "Run `gex extract --only cpt` again." in refused.output
    assert "Traceback" not in refused.output
    assert not layout.as_extracted_db.exists()
    assert not layout.site_context_db.exists()
    assert not (workspace.root / "state" / "id_registry.db").exists()


def _without_the_efficiency(layout: Layout) -> str:
    path = layout.spt_results_dir / "ags" / f"{AGS_BOREHOLE}.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    del result["hammer_efficiency_percent"]
    path.write_text(json.dumps(result), encoding="utf-8")
    return f"{path} lacks the fields hammer_efficiency_percent: "


def _without_the_outcome(layout: Layout) -> str:
    path = layout.spt_results_dir / "ags" / f"{AGS_BOREHOLE}.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    for test in result["tests"]:
        del test["outcome"]
    path.write_text(json.dumps(result), encoding="utf-8")
    return f"{path} lacks the columns outcome in its tests: "


def _without_the_note_of_a_trace(layout: Layout) -> str:
    path = layout.cpt_trace_dir / f"{CPT}.parquet"
    pd.read_parquet(path).drop(columns=["source_note"]).to_parquet(path)
    return f"cpt_trace/{CPT}.parquet lacks the columns source_note: "


def _without_the_record_of_the_findings(layout: Layout) -> str:
    path = layout.supplemental_findings
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    table.drop(columns=["nzgd_id"]).to_csv(path, index=False)
    return "supplemental_findings.csv lacks the columns nzgd_id: "


def _without_the_record_of_the_water_readings(layout: Layout) -> str:
    path = layout.spt_ags_groundwater
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    table.drop(columns=["nzgd_id"]).to_csv(path, index=False)
    return "ags_groundwater_readings.csv lacks the columns nzgd_id: "


def _without_the_outcome_of_a_sheet(layout: Layout) -> str:
    path = layout.cpt_sheets
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    table.drop(columns=["outcome"]).to_csv(path, index=False)
    return "cpt_sheets.csv lacks the columns outcome: "


def _without_the_collapse_depth_of_a_sheet(layout: Layout) -> str:
    path = layout.supplemental_values
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    table.drop(columns=["collapse_depth"]).to_csv(path, index=False)
    return "cpt_supplemental_values.csv lacks the columns collapse_depth: "


@pytest.mark.parametrize(
    ("take_away", "kind"),
    [
        (_without_the_efficiency, "spt"),
        (_without_the_outcome, "spt"),
        (_without_the_note_of_a_trace, "cpt"),
        (_without_the_record_of_the_findings, "cpt"),
        (_without_the_record_of_the_water_readings, "spt"),
        (_without_the_outcome_of_a_sheet, "cpt"),
        (_without_the_collapse_depth_of_a_sheet, "cpt"),
    ],
)
def test_a_result_that_lacks_what_its_stage_writes_now_is_refused_before_a_database_is_begun(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    take_away: Callable[[Layout], str],
    kind: str,
) -> None:
    """As a stage that gained a field and was not run again leaves its results.

    The line comes before a database is begun: here the first borehole
    result of a kind and the first file of traces. Before, the build
    stopped with a bare KeyError, or a ValueError of pandas for the two CSV
    files, or stored the column of the tests empty and said nothing; and it
    refused a borehole result only after every trace was read.
    """
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    words = take_away(layout)

    def never(*arguments: object, **options: object) -> None:
        raise AssertionError("a database was begun")

    monkeypatch.setattr(schema, "create", never)
    refused = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])

    assert refused.exit_code == 1
    assert refused.output == (
        f"Error: the databases were not built: {words}it was written by an "
        f"earlier version of gex. Run `gex extract --only {kind}` again.\n"
    )
    assert not list(layout.as_extracted_db.parent.glob("*"))
    assert not (workspace.root / "state" / "id_registry.db").exists()


_DAMAGED = {
    "empty": "is empty: it is cut short or damaged.",
    "cut short": "is not a whole gzip file: it is cut short or damaged.",
    "not gzip": "is not a whole gzip file: it is cut short or damaged.",
    "garbled": "is not a whole gzip file: it is cut short or damaged.",
    "not parquet": "is not a whole parquet file: it is cut short or damaged.",
    "not UTF-8": "holds bytes that are not text (UTF-8): it is damaged.",
    "not UTF-8 far in": "holds bytes that are not text (UTF-8): it is damaged.",
    "open quote": "is not a whole CSV file: it is cut short or damaged.",
}
"""What the line says is wrong with a file damaged in each way, as a gzipped
CSV file is damaged; a file of traces cut short is not a whole parquet file."""


def _damage(path: Path, how: str) -> None:
    """Damage a file as a copy cut short, or a file of another format, leaves it."""
    data = path.read_bytes()
    if how == "empty":
        path.write_bytes(b"")
    elif how == "cut short":
        path.write_bytes(data[: len(data) // 2])
    elif how == "not gzip":
        path.write_bytes(gzip.decompress(data))
    elif how == "garbled":
        # Eight bytes changed, a third of the way in.
        at = len(data) // 3
        changed = bytes(byte ^ 0xFF for byte in data[at : at + 8])
        path.write_bytes(data[:at] + changed + data[at + 8 :])
    elif how == "not parquet":
        path.write_text("Depth,qc,fs,u\n1,2,3,4\n", encoding="utf-8")
    elif how == "not UTF-8":
        header, rows = data.split(b"\n", 1)
        path.write_bytes(header + b"\n\xff\xfe" + rows)
    elif how == "not UTF-8 far in":
        # After a line of a megabyte: pandas reads the names of the columns
        # from the first quarter of one, so only a reading of the rows meets
        # these bytes, as it would in a large file.
        path.write_bytes(data + b"x" * 1_000_000 + b"\n\xff\xfe\n")
    else:
        # A last row cut inside a quoted cell.
        path.write_bytes(data + b'1,"a cell that does not end')


def _refusal(result: Result, *, one_line: bool = True) -> str:
    """Give the words of a refusal, after checking how the command ended.

    It ended with the status 1 and no error of the code; not with Click's
    "Aborted.", which names no cause; and the refusal is the last it printed.
    A refusal is one line that begins ``Error:``. Only a build refused for
    causes that extracting again cures has more: a line for each cause, and
    the command on the last (``one_line`` False; the lines are given joined
    by a newline).
    """
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit), result.exception
    assert "Aborted" not in result.output
    lines = result.output.splitlines()
    starts = [place for place, line in enumerate(lines) if line.startswith("Error:")]
    assert len(starts) == 1, result.output
    refused = lines[starts[0] :]
    if one_line:
        assert len(refused) == 1, result.output
    return "\n".join(refused)


@pytest.mark.parametrize("how", ["empty", "not parquet", "cut short"])
@pytest.mark.parametrize("record", [CPT, CPT_COPY])
def test_a_damaged_file_of_traces_is_refused_in_one_line(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, record: int, how: str
) -> None:
    """The first file is looked at before a database is begun, a later one when
    the build comes to it. Before, a traceback of pyarrow that named no file."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    _damage(layout.cpt_trace_dir / f"{record}.parquet", how)
    if record == CPT:

        def never(*arguments: object, **options: object) -> None:
            raise AssertionError("a database was begun")

        monkeypatch.setattr(schema, "create", never)

    refused = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])

    assert _refusal(refused) == (
        f"Error: the databases were not built: cpt_trace/{record}.parquet "
        f"{_DAMAGED['not parquet']} Run `gex extract --only cpt` again."
    )
    assert not list(layout.as_extracted_db.parent.glob("*"))


@pytest.mark.parametrize(
    ("file", "how", "kind"),
    [
        # Each way that a build reads a CSV file of a stage: the names of its
        # columns first, before a database is begun (inputs.columns_of); then
        # its rows (soundings._by_sheet, assemble.records_with_data twice,
        # inputs.read_as_text).
        ("cpt_sheets", "empty", "cpt"),
        ("cpt_sheets", "not UTF-8", "cpt"),
        ("cpt_sheets", "open quote", "cpt"),
        ("cpt_sheets", "not UTF-8 far in", "cpt"),
        ("supplemental_findings", "not UTF-8 far in", "cpt"),
        ("velocity_columns", "not UTF-8 far in", "velocity"),
        ("velocity_measurements", "not UTF-8 far in", "velocity"),
        # Each line names the stage that writes the file.
        ("supplemental_values", "not UTF-8 far in", "cpt"),
        ("spt_ags_groundwater", "not UTF-8 far in", "spt"),
        ("dilatometer_tests", "not UTF-8 far in", "dilatometer"),
        ("dilatometer_findings", "not UTF-8 far in", "dilatometer"),
    ],
)
def test_a_damaged_csv_file_of_a_stage_is_refused_in_one_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file: str,
    how: str,
    kind: str,
) -> None:
    """Before, a traceback of pandas that named no file."""
    workspace = synthetic_workspace.make_practice(tmp_path)
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    path = getattr(layout, file)
    _damage(path, how)
    if how in ("empty", "not UTF-8"):

        def never(*arguments: object, **options: object) -> None:
            raise AssertionError("a database was begun")

        monkeypatch.setattr(schema, "create", never)

    refused = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])

    assert _refusal(refused) == (
        f"Error: the databases were not built: {path.parent.name}/{path.name} "
        f"{_DAMAGED[how]} Run `gex extract --only {kind}` again."
    )
    assert not list(layout.as_extracted_db.parent.glob("*"))


def test_a_folder_in_the_place_of_a_csv_file_of_a_stage_keeps_its_traceback(
    workspace: Workspace,
) -> None:
    """An error of the disk is no damaged file: it keeps its traceback, which
    shows where it happened (cli._STEP_FAILURES)."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    layout.cpt_sheets.unlink()
    layout.cpt_sheets.mkdir()

    failed = runner.invoke(app, ["build-db", str(workspace.root), "--first-build"])

    assert failed.exit_code == 1
    assert isinstance(failed.exception, IsADirectoryError), failed.output
    assert "Error:" not in failed.output


_AGAIN_FROM_THE_CATALOG = (
    "Move it out of the folder results, then run `gex index` again, which "
    "writes it anew. Then run the step that refused again. You need "
    "`gex extract` only if a step then asks for it."
)


@pytest.mark.parametrize("how", ["empty", "not gzip", "cut short", "garbled"])
@pytest.mark.parametrize("command", ["extract", "extract --record", "summary"])
def test_a_damaged_record_index_is_refused_in_one_line(
    workspace: Workspace, command: str, how: str
) -> None:
    """gex extract --record reads the rows of the chosen records. gex index
    reads the index it replaces, and says more (the test below). gex build-db
    refuses it already: it is not the index that its statement names.
    Before, a traceback, or for a file cut short the bare "Aborted." of
    Click."""
    _gex("index", workspace.root, "--new-location-assignments")
    if command == "summary":
        _gex("extract", workspace.root)
        _gex("build-db", workspace.root, "--first-build")
        _gex("curate", workspace.root)
    _damage(Layout(workspace).record_index, how)
    words = [command.split()[0], str(workspace.root)]
    if command == "extract --record":
        words += ["--record", str(CPT), "--to", str(workspace.root.parent / "chosen")]

    refused = runner.invoke(app, words)

    assert _refusal(refused) == (
        f"Error: results/record_index.csv.gz {_DAMAGED[how]} {_AGAIN_FROM_THE_CATALOG}"
    )


@pytest.mark.parametrize("catalog_changed", [False, True])
def test_a_record_index_written_again_asks_for_gex_extract_only_if_it_changed(
    workspace: Workspace, catalog_changed: bool
) -> None:
    """What the line of a damaged record index says after `gex index`: run the
    step that refused again, and `gex extract` only if a step asks for it.
    Written again from the same catalog, the index is the same file and the
    steps go on; from a changed catalog, the steps that read it refuse and
    name `gex extract`."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    _gex("build-db", workspace.root, "--first-build")
    _gex("curate", workspace.root)
    before = layout.record_index.read_bytes()
    _damage(layout.record_index, "cut short")
    _refusal(runner.invoke(app, ["summary", str(workspace.root)]))
    if catalog_changed:
        catalog = workspace.root.parent / "inputs" / "catalog.csv.gz"
        rows = pd.read_csv(catalog)
        added = rows.iloc[:1].assign(Id=rows["Id"].max() + 100)
        pd.concat([rows, added]).to_csv(catalog, index=False)
    # As the line says: move it out of the folder results, then gex index.
    layout.record_index.unlink()
    _gex("index", workspace.root)

    if not catalog_changed:
        assert layout.record_index.read_bytes() == before
        _gex("build-db", workspace.root)
        _gex("curate", workspace.root)
        _gex("summary", workspace.root)
    else:
        for step in ("build-db", "summary"):
            # The build names the cause on one line and the command on the next.
            refused = _refusal(
                runner.invoke(app, [step, str(workspace.root)]),
                one_line=step != "build-db",
            )
            assert "gex extract" in refused, refused
            if step == "build-db":
                assert refused.splitlines()[1:] == ["run `gex extract <workspace>`"]


@pytest.mark.parametrize("how", ["empty", "not gzip", "cut short", "garbled"])
@pytest.mark.parametrize(
    ("which", "option"),
    [
        ("catalog", False),
        ("catalog", True),
        # With the option, damaged assignments are refused before they are
        # read: they are there (test_every_step_can_be_run_again_...).
        ("location assignments", False),
        ("record index", False),
        ("record index", True),
    ],
)
def test_a_damaged_input_of_gex_index_is_refused_in_one_line(
    workspace: Workspace, which: str, option: bool, how: str
) -> None:
    """The line says what to do with the file. Neither the catalog nor the
    location assignments is made again lightly: the line says whom to tell.
    Then, as every refusal of gex index that comes while it makes the index,
    it says what the run removed and began. Before, a traceback, or for a
    file cut short the bare "Aborted." of Click."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    if which == "catalog":
        path = workspace.root.parent / "inputs" / "catalog.csv.gz"
        what_to_do = (
            "Tell the person who looks after the data: where `gex sync` wrote "
            "it, its next run that ends as done writes it anew."
        )
    elif which == "location assignments":
        path = layout.location_assignments
        what_to_do = (
            "Keep it as it is, stop, and tell the person who looks after the "
            "data: a whole copy may be in the workspace of the last build "
            "(docs/tasks/run-a-sync-and-a-build.md)."
        )
    else:
        path = layout.record_index
        what_to_do = (
            "Move it out of the folder results: `gex index` then writes it anew."
        )
    _damage(path, how)
    damaged = path.read_bytes()
    assignments = layout.location_assignments.read_bytes()
    words = ["index", str(workspace.root)]
    if option:
        # The option is for a workspace without location assignments.
        layout.location_assignments.unlink()
        words.append("--new-location-assignments")

    refused = runner.invoke(app, words)

    removed = (
        " Any statement of an earlier record index was removed: run `gex index`"
        " again when this is fixed, before `gex extract`."
    )
    begun = (
        f" This run began the location assignments at {layout.location_assignments},"
        " which hold no record: move that file away before you give `gex"
        " index` again with --new-location-assignments."
    )
    assert _refusal(refused) == (
        f"Error: {path.parent.name}/{path.name} {_DAMAGED[how]} {what_to_do}"
        f"{removed}{begun if option else ''}"
    )
    # What the line says it left: the statement is gone, the damaged file is
    # as it was, and the option began location assignments with no record.
    assert not layout.statement("index").exists()
    assert path.read_bytes() == damaged
    if option:
        assert len(pd.read_csv(layout.location_assignments)) == 0
    else:
        assert layout.location_assignments.read_bytes() == assignments


def test_a_workspace_extracted_before_the_dilatometer_stage_is_told_what_to_run(
    workspace: Workspace,
) -> None:
    """Its velocity results lack what the stage now writes, and it has no dilatometer results."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)
    _gex("build-db", workspace.root, "--first-build")
    registry = workspace.root / "state" / "id_registry.db"
    before = (layout.as_extracted_db.read_bytes(), registry.read_bytes())
    # As the extraction of the version before left the workspace.
    for path, columns in (
        (layout.velocity_columns, ["source_kind", "location", "test"]),
        (layout.velocity_measurements, ["location", "test"]),
    ):
        pd.read_csv(path).drop(columns=columns).to_csv(path, index=False)
    kept = layout.dilatometer_tests.parent.rename(workspace.root / "set aside")

    refused = runner.invoke(app, ["build-db", str(workspace.root)])

    assert refused.exit_code == 1
    assert "the dilatometer tests not found" in refused.output
    assert "`gex extract <workspace> --only dilatometer` first" in refused.output
    assert "Traceback" not in refused.output

    kept.rename(layout.dilatometer_tests.parent)
    refused = runner.invoke(app, ["build-db", str(workspace.root)])

    assert refused.exit_code == 1
    assert refused.output.startswith("Error: the databases were not built: ")
    assert "velocity_columns.csv lacks the columns" in refused.output
    assert "gex extract --only velocity" in refused.output
    assert "Traceback" not in refused.output
    # The databases and the registry of the build before stay as they were,
    # and nothing is left beside them.
    assert (
        layout.as_extracted_db.read_bytes(),
        registry.read_bytes(),
    ) == before
    assert not [
        path.name
        for path in layout.as_extracted_db.parent.iterdir()
        if path.name.endswith(".part")
    ]

    # What it is told to run makes the build go through, with every id as it was.
    ids = _column(layout.as_extracted_db, "select cpt_id from cpt order by 1")
    _gex("extract", workspace.root, "--only", "velocity")
    _gex("build-db", workspace.root)
    assert _column(layout.as_extracted_db, "select cpt_id from cpt order by 1") == ids
