"""The whole pipeline, run with the gex commands on a small synthetic workspace."""

import contextlib
import gzip
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract import pipeline, read
from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.db import schema
from geotech_extract.pipeline import Layout, PipelineError
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.cpt import synthetic as cpt_files
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    NO_FILES,
    PDF_BOREHOLE,
    RECORDS,
    SEISMIC_ONLY,
)
from tests.velocity import synthetic as velocity_files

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


OLD_STEPS = {
    "build-db": "build_database",
    "dedup": "deduplicate",
    "summary": "summarise_old_shape",
}


def _run(step: object, root: Path, *options: object) -> None:
    """Run a step of the old chain.

    No command runs the three steps of the old shape any more; until the
    old shape is removed their functions are called as the commands did.
    """
    if step in OLD_STEPS:
        workspace = Workspace(root)
        getattr(pipeline, OLD_STEPS[str(step)])(
            workspace, load_config(workspace.config_path)
        )
    else:
        _gex(step, root, *options)


def _column(database: Path, query: str) -> list:
    """Return the first column of the rows a query selects."""
    with contextlib.closing(sqlite3.connect(database)) as connection:
        return [row[0] for row in connection.execute(query)]


def test_the_commands_take_a_workspace_from_a_catalog_to_a_summary(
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
        "`gex index` again with --new-location-assignments.\n"
    )
    assert not layout.location_assignments.exists()
    assert not layout.record_index.exists()

    _gex("index", workspace.root, "--new-location-assignments")

    index = pd.read_csv(layout.record_index).set_index("nzgd_id")
    assert index.index.tolist() == list(RECORDS)
    assert index.loc[CPT, "district"] == "Toy_City"
    assert index.loc[PDF_BOREHOLE, "district"] == "unclassified"
    assert index.loc[CPT, "model_vs30_foster_2019_m_per_s"] == 400.0
    # A workspace starts with no location assignments; the first index build
    # classifies every record and keeps the result for the next build.
    assignments = pd.read_csv(layout.location_assignments)
    assert assignments["nzgd_id"].tolist() == list(RECORDS)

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
    assert _column(layout.spt_ags_db, "SELECT nzgd_id FROM sptreport") == [AGS_BOREHOLE]
    assert _column(layout.spt_pdf_db, "SELECT nzgd_id FROM sptreport") == [PDF_BOREHOLE]
    # The AGS borehole's file gives 2.50 m against both of its SPTs.
    readings = pd.read_csv(layout.spt_ags_groundwater)
    assert readings["nzgd_id"].tolist() == [AGS_BOREHOLE, AGS_BOREHOLE]
    assert readings["depth_m"].tolist() == [2.5, 2.5]
    assert readings["adopted"].tolist() == [True, False]
    assert _column(layout.spt_ags_db, "SELECT extracted_gwl_m FROM sptreport") == [2.5]
    # Its SPTs have their totals, so none was read from its increments.
    assert pd.read_csv(layout.spt_ags_increments).empty

    _run("build-db", workspace.root)

    in_database = [CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE]
    by_id = "SELECT nzgd_id FROM {} ORDER BY nzgd_id"
    assert _column(layout.main_db, by_id.format("nzgdrecord")) == in_database
    assert _column(layout.main_db, by_id.format("cptreport")) == [CPT, CPT_COPY]
    assert _column(layout.main_db, by_id.format("sptreport")) == [
        AGS_BOREHOLE,
        PDF_BOREHOLE,
    ]
    assert _column(layout.main_db, "SELECT extracted_gwl_m FROM cptreport") == [1.5] * 2
    # The assumed level is kept apart from the level, each with its kind.
    assert _column(layout.main_db, "SELECT assumed_gwl_m FROM cptreport") == [2.0] * 2
    kinds = "SELECT m.value FROM cptreport r JOIN cptgroundwaterlevelmethod m ON m.id = r.{}"
    assert _column(layout.main_db, kinds.format("gwl_method_id")) == ["stated"] * 2
    assert _column(layout.main_db, kinds.format("assumed_gwl_method_id")) == [
        "assumed",
        "assumed",
    ]
    assert (
        _column(
            layout.main_db,
            "SELECT t.value || ': ' || r.termination_reason_as_written FROM cptreport r "
            "JOIN terminationreason t ON t.id = r.termination_reason_id",
        )
        == ["target depth: Target Depth reached"] * 2
    )
    assert _column(layout.main_db, "SELECT COUNT(*) FROM cptmeasurements") == [
        2 * cpt_files.ROWS
    ]

    _run("dedup", workspace.root)

    # The two CPT records hold the same trace, so one of them is merged away.
    assert _column(layout.deduped_db, by_id.format("cptreport")) == [CPT]
    assert _column(layout.main_db, by_id.format("cptreport")) == [CPT, CPT_COPY]
    assert (layout.dedup_reports_dir / "dedup_report.csv").exists()

    _run("summary", workspace.root)

    summary = pd.read_csv(layout.metadata_summary).set_index("nzgd_id")
    assert summary.index.tolist() == list(RECORDS)
    assert summary["merged_into_nzgd_id"].dropna().to_dict() == {CPT_COPY: CPT}
    of_the_sounding = summary.loc[CPT]
    assert of_the_sounding["extracted_gwl_m"] == 1.5
    assert of_the_sounding["gwl_method"] == "stated"
    assert of_the_sounding["cpt_assumed_gwl_m"] == 2.0
    assert of_the_sounding["cpt_assumed_gwl_method"] == "assumed"
    assert of_the_sounding["cpt_termination_reason"] == "target depth"
    assert of_the_sounding["cpt_termination_reason_as_written"] == (
        "Target Depth reached"
    )


def test_every_step_can_be_run_again_in_the_same_workspace(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    steps = (
        ["index"],
        ["extract", "--workers", 2],
        ["build-db"],
        ["dedup"],
        ["summary"],
    )
    _gex("index", workspace.root, "--new-location-assignments")
    for step, *options in steps[1:]:
        _run(step, workspace.root, *options)

    def results() -> dict[str, object]:
        return {
            # Decompressed, because a gzip file records when it was written.
            "index": gzip.decompress(layout.record_index.read_bytes()),
            "values": layout.supplemental_values.read_bytes(),
            "summary": layout.metadata_summary.read_bytes(),
            "reports": _column(layout.deduped_db, "SELECT cpt_id FROM cptreport"),
            "boreholes": _column(
                layout.main_db, "SELECT COUNT(*) FROM sptmeasurements"
            ),
        }

    first = results()
    assignments = layout.location_assignments.read_bytes()

    # The second index build carries the assignments forward, unasked.
    for step, *options in steps:
        _run(step, workspace.root, *options)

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
        "out to keep them, or move that file away to start afresh.\n"
    )
    assert layout.location_assignments.read_bytes() == assignments
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "main.db",
        "main_deduped.db",
    ]


def _names(folder: Path) -> list[str]:
    """Return the names of what a folder holds, in order."""
    return sorted(path.name for path in folder.iterdir())


def test_a_second_extraction_leaves_nothing_of_the_first(workspace: Workspace) -> None:
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--workers", 2)
    assert _names(layout.cpt_trace_dir) == [f"{CPT}.parquet", f"{CPT_COPY}.parquet"]
    assert _names(layout.failed_cpt_trace_dir) == []
    # A status file such as an interrupted borehole run leaves behind.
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


def test_a_second_deduplication_replaces_the_reports_of_the_first(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    for step in ("extract", "build-db", "dedup"):
        _run(step, workspace.root)
    written = _names(layout.dedup_reports_dir)
    assert "dedup_report.csv" in written
    # A report that only some runs write, left by an earlier one.
    (layout.dedup_reports_dir / "dedup_failures.csv").write_text("left behind\n")
    (workspace.reports_dir / "notes.txt").write_text("not a dedup report\n")

    _run("dedup", workspace.root)

    assert _names(layout.dedup_reports_dir) == written
    assert _names(workspace.reports_dir) == ["dedup", "notes.txt"]


def test_a_failed_deduplication_keeps_the_previous_database_and_reports(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    for step in ("extract", "build-db", "dedup"):
        _run(step, workspace.root)
    database = layout.deduped_db.read_bytes()
    report = (layout.dedup_reports_dir / "dedup_report.csv").read_bytes()

    def fail_after_writing(
        source: Path, target: Path, report_dir: Path, *_: object, **__: object
    ) -> None:
        target.write_bytes(b"half a database")
        (report_dir / "dedup_report.csv").write_text("half a report\n")
        raise RuntimeError("the deduplication stopped part-way")

    monkeypatch.setattr("geotech_extract.dedup.run.deduplicate", fail_after_writing)
    with pytest.raises(RuntimeError, match="stopped part-way"):
        _run("dedup", workspace.root)

    assert layout.deduped_db.read_bytes() == database
    assert (layout.dedup_reports_dir / "dedup_report.csv").read_bytes() == report
    assert _names(workspace.databases_dir) == ["main.db", "main_deduped.db"]
    assert _names(workspace.reports_dir) == ["dedup"]


def test_velocity_profiles_go_from_source_files_to_the_databases(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    # The two CPT records that hold the same trace also hold the same seismic
    # sheet, and a third CPT record has nothing but a seismic sheet.
    for record_id in (CPT, CPT_COPY, SEISMIC_ONLY):
        velocity_files.write_workbook(
            workspace.files_dir / str(record_id) / f"SCPT_{record_id}_Raw02.xlsx",
            {"Seismic Data": velocity_files.SEISMIC},
        )

    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root, "--only", "velocity", "--workers", 2)

    report = pd.read_csv(layout.velocity_columns)
    assert report["nzgd_id"].tolist() == [CPT, CPT_COPY, SEISMIC_ONLY]
    assert report["decision"].tolist() == ["accepted"] * 3
    readings = pd.read_csv(layout.velocity_measurements)
    assert readings["velocity_m_per_s"].tolist() == [150, 180, 210] * 3
    assert not layout.cpt_trace_dir.exists()

    _gex("extract", workspace.root, "--workers", 2)
    _run("build-db", workspace.root)

    profiles = "SELECT nzgd_id FROM velocityprofile ORDER BY velocity_id"
    assert _column(layout.main_db, profiles) == [CPT, CPT_COPY, SEISMIC_ONLY]
    assert _column(layout.main_db, "SELECT COUNT(*) FROM velocitymeasurements") == [9]
    # A record with a velocity profile and no CPT trace still has a record row.
    assert _column(layout.main_db, "SELECT nzgd_id FROM nzgdrecord ORDER BY 1") == [
        CPT,
        CPT_COPY,
        AGS_BOREHOLE,
        PDF_BOREHOLE,
        SEISMIC_ONLY,
    ]

    _run("dedup", workspace.root)

    # The second CPT record is merged into the first, and its copy of the
    # profile goes with it.
    assert _column(layout.deduped_db, profiles) == [CPT, SEISMIC_ONLY]
    assert _column(layout.deduped_db, "SELECT COUNT(*) FROM velocitymeasurements") == [
        6
    ]
    assert _column(layout.main_db, profiles) == [CPT, CPT_COPY, SEISMIC_ONLY]
    moved = pd.read_csv(layout.dedup_reports_dir / "velocity_profile_report.csv")
    assert moved[["nzgd_id", "action", "new_nzgd_id"]].to_dict("records") == [
        {
            "nzgd_id": CPT_COPY,
            "action": "duplicate of merged record's profile",
            "new_nzgd_id": CPT,
        }
    ]

    _run("summary", workspace.root)

    summary = pd.read_csv(layout.metadata_summary).set_index("nzgd_id")
    assert summary["vs_profile_count"].to_dict() == {
        CPT: 1,
        CPT_COPY: 0,
        AGS_BOREHOLE: 0,
        PDF_BOREHOLE: 0,
        NO_FILES: 0,
        SEISMIC_ONLY: 1,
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
    with pytest.raises(PipelineError, match="first build"):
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
    workspace: Workspace,
) -> None:
    """The commands of a build, in their order, and the result read back."""
    layout = Layout(workspace)
    _gex("index", workspace.root, "--new-location-assignments")
    _gex("extract", workspace.root)

    # The first build must be said to be the first, and the message says how.
    refused = runner.invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code == 1
    assert refused.output.startswith("Error: no registry of ids is at ")
    assert "gex build-db --first-build" in refused.output
    assert "Traceback" not in refused.output
    # Nor can anything later run before it.
    refused = runner.invoke(app, ["curate", str(workspace.root)])
    assert refused.exit_code == 1
    assert "gex build-db" in refused.output

    assert "as_extracted.db" in _gex("build-db", workspace.root, "--first-build")
    assert "curated.db" in _gex("curate", workspace.root)
    _gex("combine", workspace.root)
    assert "record_summary.csv: 6 records" in _gex("summary", workspace.root)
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
    }

    # A registry that is lost is made again from the database, and the
    # next build gives every reading the id it had.
    ids = sorted(_column(layout.as_extracted_db, "select cpt_id from cpt"))
    layout.id_registry.unlink()
    refused = runner.invoke(app, ["build-db", str(workspace.root)])
    assert refused.exit_code == 1
    assert "gex restore-registry" in refused.output
    _gex("restore-registry", workspace.root)
    _gex("build-db", workspace.root)
    assert sorted(_column(layout.as_extracted_db, "select cpt_id from cpt")) == ids
