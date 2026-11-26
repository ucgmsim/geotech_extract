import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from geotech_extract import pipeline
from geotech_extract.config import ConfigError, RunConfig, load_defaults
from geotech_extract.db.registry import Registry
from geotech_extract.pipeline import Layout, PipelineError
from geotech_extract.workspace import Workspace
from tests.dedup.conftest import (
    EARLIER_VERSION_SQL,
    _make_fresh_db,
    add_cpt_record,
    add_cpt_report,
)

MODELS = {
    "westerhoff_2018_gwl": "models/westerhoff.tif",
    "nlm_2025_gwd": "models/gwd.tif",
    "nlm_2025_gw_std": "models/gw_std.tif",
    "foster_2019_vs30": "models/vs30.tif",
}


def config(source: dict | None = None, context: dict | None = None) -> RunConfig:
    return RunConfig(
        source="local",
        source_options=source or {},
        parameters=load_defaults()["parameters"],
        context=context or {},
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    target = Workspace(tmp_path / "ws")
    target.create()
    return target


def test_layout_keeps_everything_inside_the_workspace(workspace: Workspace) -> None:
    layout, root = Layout(workspace), workspace.root

    assert layout.record_index == root / "results" / "record_index.csv.gz"
    assert layout.location_assignments == root / "location_assignments.csv.gz"
    assert layout.cpt_trace_dir == root / "results" / "cpt_trace"
    assert layout.failed_cpt_trace_dir == root / "results" / "failed_cpt_trace"
    values = root / "results" / "supplemental_values"
    assert layout.supplemental_values == values / "cpt_supplemental_values.csv"
    assert layout.supplemental_findings == values / "supplemental_findings.csv"
    assert layout.supplemental_record_values == values / "supplemental_values.csv"
    assert layout.supplemental_unread == values / "supplemental_unread.csv"
    assert not hasattr(layout, "supplemental_candidates")
    assert layout.spt_ags_db == root / "results" / "spt" / "ags.db"
    assert layout.spt_pdf_db == root / "results" / "spt" / "pdf.db"
    assert layout.spt_ags_log == root / "results" / "spt" / "ags_log.csv"
    assert layout.spt_ags_warnings_dir == root / "results" / "spt" / "ags_warnings"
    assert layout.spt_ags_groundwater == (
        root / "results" / "spt" / "ags_groundwater_readings.csv"
    )
    assert layout.spt_ags_increments == (
        root / "results" / "spt" / "ags_spt_increments.csv"
    )
    assert layout.spt_pdf_pages == root / "results" / "spt" / "pdf_pages.csv"
    assert layout.velocity_columns == (
        root / "results" / "velocity" / "velocity_columns.csv"
    )
    assert layout.velocity_measurements == (
        root / "results" / "velocity" / "velocity_measurements.csv"
    )
    assert layout.main_db == root / "databases" / "main.db"
    assert layout.deduped_db == root / "databases" / "main_deduped.db"
    assert layout.dedup_reports_dir == root / "reports" / "dedup"
    assert layout.metadata_summary == root / "reports" / "metadata_summary.csv"


def test_source_files_default_to_the_workspace_files_folder(
    workspace: Workspace,
) -> None:
    assert pipeline.source_files_dir(workspace, config()) == workspace.files_dir


def test_source_files_may_live_elsewhere(workspace: Workspace, tmp_path: Path) -> None:
    elsewhere = tmp_path / "mirror"
    elsewhere.mkdir()
    (workspace.root / "mirror").mkdir()

    assert (
        pipeline.source_files_dir(workspace, config({"files_dir": str(elsewhere)}))
        == elsewhere
    )
    assert (
        pipeline.source_files_dir(workspace, config({"files_dir": "mirror"}))
        == workspace.root / "mirror"
    )


def test_a_source_files_setting_that_is_not_a_path_is_refused(
    workspace: Workspace,
) -> None:
    with pytest.raises(ConfigError, match=r"source\.files_dir must be set to a path"):
        pipeline.source_files_dir(workspace, config({"files_dir": 3}))


def test_a_source_files_folder_that_does_not_exist_is_refused(
    workspace: Workspace,
) -> None:
    with pytest.raises(ConfigError) as raised:
        pipeline.source_files_dir(workspace, config({"files_dir": "fiels"}))

    assert str(raised.value) == (
        f"source.files_dir names {workspace.root / 'fiels'}, which is not a folder"
    )


INDEX_INPUTS = {
    "source.investigation_catalog": "catalog.csv.gz",
    "context.district_boundaries": "districts.shp",
    "context.suburb_boundaries": "suburbs.shp",
    **{f"context.models.{key}": name for key, name in MODELS.items()},
}


@pytest.mark.parametrize("missing", list(INDEX_INPUTS))
def test_the_index_build_names_an_input_that_does_not_exist(
    workspace: Workspace, missing: str
) -> None:
    for name in INDEX_INPUTS.values():
        (workspace.root / name).parent.mkdir(exist_ok=True)
        (workspace.root / name).touch()
    (workspace.root / INDEX_INPUTS[missing]).unlink()
    complete = config(
        {"investigation_catalog": "catalog.csv.gz"},
        {
            "district_boundaries": "districts.shp",
            "suburb_boundaries": "suburbs.shp",
            "models": MODELS,
        },
    )

    with pytest.raises(ConfigError) as raised:
        pipeline.build_index(workspace, complete)

    assert str(raised.value) == (
        f"{missing} names {workspace.root / INDEX_INPUTS[missing]}, "
        "which does not exist"
    )
    assert not Layout(workspace).location_assignments.exists()


@pytest.mark.parametrize(
    ("source", "context", "missing"),
    [
        ({}, {}, r"source\.investigation_catalog"),
        ({"investigation_catalog": "c.csv"}, {}, r"context\.district_boundaries"),
        (
            {"investigation_catalog": "c.csv"},
            {"district_boundaries": "d.shp"},
            r"context\.suburb_boundaries",
        ),
        (
            {"investigation_catalog": "c.csv"},
            {"district_boundaries": "d.shp", "suburb_boundaries": "s.shp"},
            r"context\.models must be a table",
        ),
        (
            {"investigation_catalog": "c.csv"},
            {
                "district_boundaries": "d.shp",
                "suburb_boundaries": "s.shp",
                "models": {k: v for k, v in MODELS.items() if k != "nlm_2025_gwd"},
            },
            r"context\.models\.nlm_2025_gwd must be set to a path",
        ),
    ],
)
def test_the_index_build_names_a_missing_setting(
    workspace: Workspace, source: dict, context: dict, missing: str
) -> None:
    with pytest.raises(ConfigError, match=missing):
        pipeline.build_index(workspace, config(source, context))


def test_extract_refuses_an_unknown_kind(workspace: Workspace) -> None:
    with pytest.raises(ValueError, match="unknown kind of extraction 'spc'"):
        pipeline.extract(workspace, config(), only=["spc"])


def test_extract_needs_a_record_index(workspace: Workspace) -> None:
    with pytest.raises(PipelineError, match="run `gex index` first"):
        pipeline.extract(workspace, config())


def test_extract_refuses_a_source_folder_that_does_not_exist(
    workspace: Workspace,
) -> None:
    with pytest.raises(ConfigError, match=r"source\.files_dir names .* not a folder"):
        pipeline.extract(workspace, config({"files_dir": "fiels"}))


def test_extract_refuses_to_run_when_no_record_has_source_files(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1, 2], "Type": ["SCP", "SCP"]}).to_csv(
        layout.record_index, index=False
    )
    (workspace.files_dir / "3").mkdir()

    with pytest.raises(PipelineError) as raised:
        pipeline.extract(workspace, config())

    assert str(raised.value) == (
        f"no record of the index has a folder of source files in {workspace.files_dir}"
    )
    assert not layout.cpt_trace_dir.exists()
    assert not layout.spt_ags_db.exists()


def _one_cpt_record(workspace: Workspace) -> Layout:
    """Give a workspace an index of one CPT record and its file."""
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1], "Type": ["SCP"]}).to_csv(
        layout.record_index, index=False
    )
    (workspace.files_dir / "1").mkdir()
    (workspace.files_dir / "1" / "CPT_1_Raw01.csv").write_text("Predrill,0.5\n")
    return layout


def test_the_supplemental_values_need_the_report_of_the_cpt_stage_of_the_run(
    workspace: Workspace,
) -> None:
    _one_cpt_record(workspace)

    with pytest.raises(PipelineError) as raised:
        pipeline.extract(workspace, config(), only=["cpt-supplemental"])

    assert "the report of the CPT sheets not found" in str(raised.value)
    assert "run `gex extract --only cpt-traces` first" in str(raised.value)


def test_the_supplemental_values_replace_what_an_earlier_run_left(
    workspace: Workspace,
) -> None:
    layout = _one_cpt_record(workspace)
    pd.DataFrame(
        {"nzgd_id": [1], "file_name": ["CPT_1_Raw01.csv"], "outcome": ["no_table"]}
    ).to_csv(layout.cpt_sheets, index=False)
    earlier = layout.supplemental_values.with_name(
        "all_potential_cpt_supplemental_values.csv"
    )
    earlier.parent.mkdir(parents=True)
    earlier.write_text("nzgd_id\n99\n")

    pipeline.extract(workspace, config(), only=["cpt-supplemental"], workers=1)

    assert sorted(path.name for path in earlier.parent.iterdir()) == [
        "cpt_supplemental_values.csv",
        "supplemental_findings.csv",
        "supplemental_unread.csv",
        "supplemental_values.csv",
    ]
    values = pd.read_csv(layout.supplemental_values)
    assert values[["nzgd_id", "predrill_depth"]].to_dict("records") == [
        {"nzgd_id": 1, "predrill_depth": 0.5}
    ]


def test_a_borehole_run_that_stops_leaves_no_report_of_an_earlier_run(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    ).to_csv(layout.record_index, index=False)
    (workspace.files_dir / "1").mkdir()
    earlier_reports = (
        layout.spt_ags_log,
        layout.spt_ags_groundwater,
        layout.spt_ags_increments,
        layout.spt_pdf_pages,
    )
    for report in earlier_reports:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("nzgd_id\n99\n")

    def stop(*arguments: object) -> None:
        raise RuntimeError("mining stopped")

    monkeypatch.setattr("geotech_extract.borehole.run.mine_boreholes", stop)

    with pytest.raises(RuntimeError, match="mining stopped"):
        pipeline.extract(workspace, config(), only=["spt"])

    assert [report.exists() for report in earlier_reports] == [False] * 4


def test_extract_checks_its_parameters_before_doing_any_work(
    workspace: Workspace,
) -> None:
    broken = RunConfig("local", {}, {"cpt": {}}, {})

    with pytest.raises(
        ConfigError, match=r"parameters\.cpt\.min_num_data_points_per_column is missing"
    ):
        pipeline.extract(workspace, broken)


def test_build_database_names_the_first_missing_input(workspace: Workspace) -> None:
    layout = Layout(workspace)
    with pytest.raises(PipelineError, match="the record index not found"):
        pipeline.build_database(workspace, config())

    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    layout.record_index.write_bytes(b"")
    with pytest.raises(PipelineError, match="the CPT traces not found.*gex extract"):
        pipeline.build_database(workspace, config())

    for made in (layout.cpt_trace_dir, layout.spt_ags_db.parent):
        made.mkdir(parents=True)
    for output in (layout.supplemental_values, layout.spt_ags_db, layout.spt_pdf_db):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
    with pytest.raises(
        PipelineError, match="the report of velocity columns not found.*gex extract"
    ):
        pipeline.build_database(workspace, config())


def test_build_database_refuses_a_values_file_of_an_earlier_version(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    ).to_csv(layout.record_index, index=False)
    layout.cpt_trace_dir.mkdir(parents=True)
    pd.DataFrame(
        {
            "Depth": [0.1, 0.2],
            "qc": [1.0, 2.0],
            "fs": [0.01, 0.02],
            "u": [0.0, 0.001],
            "file_name": "CPT_1.xls",
            "sheet_name": "Data",
            "explicit_unit_conversions": "",
            "inferred_unit_conversions": "",
        }
    ).to_parquet(layout.cpt_trace_dir / "1.parquet")
    # The values as the version before the reading by labels wrote them.
    layout.supplemental_values.parent.mkdir(parents=True)
    layout.supplemental_values.write_text(
        "nzgd_id,file_name,sheet_name,termination_reason,ground_water_level,"
        "gwl_method,tip_net_area_ratio,predrill_depth\n"
        "1,CPT_1.xls,Data,target_depth,1.5,dipper,0.8,0.5\n"
    )
    for made_by_the_extraction in (
        layout.spt_ags_db,
        layout.spt_pdf_db,
        layout.velocity_columns,
        layout.velocity_measurements,
    ):
        made_by_the_extraction.parent.mkdir(parents=True, exist_ok=True)
        made_by_the_extraction.touch()

    with pytest.raises(PipelineError) as raised:
        pipeline.build_database(workspace, config())

    assert str(raised.value) == (
        f"{layout.supplemental_values} was written by an earlier version of gex "
        "(it has no column assumed_ground_water_level, assumed_gwl_method, "
        "collapse_depth, termination_reason_as_written). Run `gex extract "
        "--only cpt-supplemental` again, then `gex build-db`."
    )
    # It stops before a database is begun.
    assert list(layout.main_db.parent.iterdir()) == []


def test_dedup_needs_a_main_database(workspace: Workspace) -> None:
    with pytest.raises(PipelineError, match="run `gex build-db` first"):
        pipeline.deduplicate(workspace, config())


_NO_NEWER_COLUMNS = (
    "its table cptreport has no column assumed_gwl_m, assumed_gwl_method_id, "
    "collapse_depth_m, termination_reason_as_written"
)


@pytest.mark.parametrize(
    ("made_earlier_by", "why"),
    [
        # As the version before the reading by labels built it.
        (EARLIER_VERSION_SQL, _NO_NEWER_COLUMNS),
        (
            "DELETE FROM cptgroundwaterlevelmethod WHERE value = 'stated'",
            "its table cptgroundwaterlevelmethod names no stated level",
        ),
        # A database made by hand, without the kinds of level.
        (
            "DROP TABLE cptgroundwaterlevelmethod",
            "it has no table cptgroundwaterlevelmethod",
        ),
    ],
)
def test_dedup_refuses_a_database_of_an_earlier_version(
    workspace: Workspace, made_earlier_by: str, why: str
) -> None:
    layout = Layout(workspace)
    conn = _make_fresh_db(layout.main_db)
    conn.executescript(made_earlier_by)
    add_cpt_record(conn, 1)
    add_cpt_report(conn, 10, 1, [(0.1, 1.0, 0.01, 0.0), (0.2, 1.1, 0.02, 0.01)])
    conn.commit()
    conn.close()
    built = layout.main_db.read_bytes()

    with pytest.raises(PipelineError) as raised:
        pipeline.deduplicate(workspace, config())

    assert str(raised.value) == (
        f"{layout.main_db} was built by an earlier version of gex ({why}). Run "
        "`gex extract --only cpt-supplemental` again, then `gex build-db`."
    )
    # No deduplicated copy was begun, and no report of one.
    assert [path.name for path in layout.main_db.parent.iterdir()] == ["main.db"]
    assert list(workspace.reports_dir.iterdir()) == []
    assert layout.main_db.read_bytes() == built


def test_summary_refuses_a_deduplicated_database_of_an_earlier_version(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1]}).to_csv(layout.record_index, index=False)
    conn = _make_fresh_db(layout.deduped_db)
    conn.executescript(EARLIER_VERSION_SQL)
    add_cpt_record(conn, 1)
    add_cpt_report(conn, 10, 1, [(0.1, 1.0, 0.01, 0.0), (0.2, 1.1, 0.02, 0.01)])
    conn.commit()
    conn.close()

    with pytest.raises(PipelineError) as raised:
        pipeline.summarise_old_shape(workspace, config())

    assert str(raised.value) == (
        f"{layout.deduped_db} was built by an earlier version of gex "
        f"({_NO_NEWER_COLUMNS}). Run `gex extract --only cpt-supplemental` again, "
        "then `gex build-db` and `gex dedup`."
    )
    assert not layout.metadata_summary.exists()


def test_dedup_checks_its_parameters_first(workspace: Workspace) -> None:
    with pytest.raises(ConfigError, match=r"parameters\.dedup must be a table"):
        pipeline.deduplicate(workspace, RunConfig("local", {}, {}, {}))


def test_summary_needs_a_deduplicated_database(workspace: Workspace) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    layout.record_index.write_bytes(b"")

    with pytest.raises(PipelineError, match="run `gex dedup` first"):
        pipeline.summarise_old_shape(workspace, config())


def test_a_borehole_run_empties_the_results_of_an_earlier_run(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    ).to_csv(layout.record_index, index=False)
    (workspace.files_dir / "1").mkdir()
    assert layout.spt_results_dir == workspace.results_dir / "spt" / "records"
    earlier = layout.spt_results_dir / "ags" / "99.json"
    earlier.parent.mkdir(parents=True)
    earlier.write_text("{}")
    handed: list[object] = []

    def stop(*arguments: object) -> None:
        handed.extend(arguments)
        raise RuntimeError("mining stopped")

    monkeypatch.setattr("geotech_extract.borehole.run.mine_boreholes", stop)

    with pytest.raises(RuntimeError, match="mining stopped"):
        pipeline.extract(workspace, config(), only=["spt"])

    assert not earlier.exists()
    assert handed[-1] == layout.spt_results_dir
    # A run that stops does not say that its results are whole.
    assert not layout.spt_results_complete.exists()


def test_a_borehole_run_that_ends_says_that_its_results_are_whole(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also where no file of the source gave a report: the folder is there."""
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    ).to_csv(layout.record_index, index=False)
    (workspace.files_dir / "1").mkdir()
    assert layout.spt_results_complete == layout.spt_results_dir / "complete"
    monkeypatch.setattr(
        "geotech_extract.borehole.run.mine_boreholes", lambda *arguments: None
    )

    pipeline.extract(workspace, config(), only=["spt"])

    assert layout.spt_results_dir.is_dir()
    assert layout.spt_results_complete.is_file()


def test_build_databases_names_the_first_missing_input(workspace: Workspace) -> None:
    layout = Layout(workspace)
    assert layout.as_extracted_db == workspace.databases_dir / "as_extracted.db"
    assert layout.site_context_db == workspace.databases_dir / "site_context.db"
    assert layout.id_registry == workspace.root / "state" / "id_registry.db"
    with pytest.raises(PipelineError, match="the record index not found.*gex index"):
        pipeline.build_databases(workspace, config())

    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    layout.record_index.write_bytes(b"")
    with pytest.raises(PipelineError, match="the CPT traces not found.*gex extract"):
        pipeline.build_databases(workspace, config())

    layout.cpt_trace_dir.mkdir(parents=True)
    for output in (
        layout.cpt_sheets,
        layout.supplemental_values,
        layout.supplemental_findings,
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
    with pytest.raises(
        PipelineError, match="the borehole results not found.*gex extract"
    ):
        pipeline.build_databases(workspace, config())

    # The results of a borehole stage that stopped partway are not whole:
    # a database of them would lack the readings of every later record.
    (layout.spt_results_dir / "ags").mkdir(parents=True)
    with pytest.raises(PipelineError, match="the borehole stage ended.*gex extract"):
        pipeline.build_databases(workspace, config())
    assert not layout.as_extracted_db.exists()
    assert not layout.site_context_db.exists()


def test_build_databases_names_a_raster_that_is_not_there(
    workspace: Workspace, tmp_path: Path
) -> None:
    """The setting is refused before a database is begun."""
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    for output in (
        layout.record_index,
        layout.cpt_sheets,
        layout.supplemental_values,
        layout.supplemental_findings,
        layout.spt_ags_groundwater,
        layout.velocity_columns,
        layout.velocity_measurements,
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
    layout.cpt_trace_dir.mkdir(parents=True)
    layout.spt_results_dir.mkdir(parents=True)
    layout.spt_results_complete.write_bytes(b"")
    context = {"models": {"foster_2019_vs30": str(tmp_path / "no such.tif")}}

    with pytest.raises(ConfigError, match=r"context\.models\.foster_2019_vs30"):
        pipeline.build_databases(workspace, config(context=context))

    assert not layout.as_extracted_db.exists()
    assert not layout.site_context_db.exists()


def test_summarise_names_the_first_missing_input(workspace: Workspace) -> None:
    layout = Layout(workspace)
    assert layout.record_summary == workspace.reports_dir / "record_summary.csv"
    with pytest.raises(PipelineError, match="the record index not found.*gex index"):
        pipeline.summarise(workspace, config())

    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    layout.record_index.write_bytes(b"")
    with pytest.raises(
        PipelineError, match="the curated database not found.*gex curate"
    ):
        pipeline.summarise(workspace, config())

    layout.curated_db.parent.mkdir(parents=True, exist_ok=True)
    layout.curated_db.write_bytes(b"")
    with pytest.raises(PipelineError, match="the site context not found.*gex build-db"):
        pipeline.summarise(workspace, config())
    assert not layout.record_summary.exists()


def test_summarise_says_what_is_wrong_with_a_database(workspace: Workspace) -> None:
    """A file that is no database of ours is refused with a message."""
    layout = Layout(workspace)
    for path in (layout.record_index, layout.curated_db, layout.site_context_db):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")

    with pytest.raises(PipelineError, match="not a database made by gex"):
        pipeline.summarise(workspace, config())
    assert not layout.record_summary.exists()


def test_summarise_writes_a_row_for_each_record_of_the_index(
    built: SimpleNamespace,
) -> None:
    layout = Layout(built.workspace)

    pipeline.summarise(built.workspace, config())

    written = pd.read_csv(layout.record_summary)
    assert written["source_record_id"].tolist() == [1, 2, 3, 4, 5, 6]
    assert written["availability"].value_counts().to_dict() == {
        "has data": 4,
        "merged": 1,
        "no data": 1,
    }


def test_combine_makes_one_file_of_the_curated_database_and_the_site_context(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    layout = Layout(built.workspace)
    assert layout.combined_db == built.workspace.databases_dir / "combined.db"
    output = tmp_path / "out" / "one.db"

    pipeline.combine(built.workspace, config(), output=output)

    connection = sqlite3.connect(output)
    assert connection.execute("select role from build_info").fetchall() == [
        ("combined",)
    ]
    assert connection.execute("select count(*) from cpt").fetchall() == [(1,)]
    assert connection.execute("select count(*) from record_place_name").fetchall() == [
        (4,)
    ]
    connection.close()
    # The combined file of the workspace is there already (the fixture made
    # it), and is not written over.
    with pytest.raises(PipelineError, match="already there"):
        pipeline.combine(built.workspace, config())


def test_combine_names_the_first_missing_input(workspace: Workspace) -> None:
    layout = Layout(workspace)
    with pytest.raises(
        PipelineError, match="the curated database not found.*gex curate"
    ):
        pipeline.combine(workspace, config())
    layout.curated_db.parent.mkdir(parents=True, exist_ok=True)
    layout.curated_db.write_bytes(b"")
    with pytest.raises(PipelineError, match="the site context not found.*gex build-db"):
        pipeline.combine(workspace, config())
    layout.site_context_db.write_bytes(b"")
    with pytest.raises(PipelineError, match="not a database made by gex"):
        pipeline.combine(workspace, config())
    assert not layout.combined_db.exists()


def test_restore_registry_makes_the_registry_of_the_as_extracted_database(
    built: SimpleNamespace, workspace: Workspace
) -> None:
    layout = Layout(workspace)
    with pytest.raises(
        PipelineError, match="the as-extracted database not found.*gex build-db"
    ):
        pipeline.restore_registry(workspace, config())
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)

    pipeline.restore_registry(workspace, config())

    assert Registry(layout.id_registry).lacking(layout.as_extracted_db) == []
    before = layout.id_registry.read_bytes()
    # A registry is never written over.
    with pytest.raises(PipelineError, match="already"):
        pipeline.restore_registry(workspace, config())
    assert layout.id_registry.read_bytes() == before


def test_curate_refuses_a_database_that_is_not_as_extracted(
    built: SimpleNamespace, workspace: Workspace
) -> None:
    """A file in the place of the as-extracted database that is another."""
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.curated, layout.as_extracted_db)

    with pytest.raises(PipelineError, match="curated database.*as extracted"):
        pipeline.curate(workspace, config())

    assert not layout.curated_db.exists()


def test_curate_needs_the_as_extracted_database(workspace: Workspace) -> None:
    layout = Layout(workspace)
    assert layout.curated_db == workspace.databases_dir / "curated.db"
    assert layout.curation_reports_dir == workspace.reports_dir / "curation"

    with pytest.raises(
        PipelineError, match="the as-extracted database not found.*gex build-db"
    ):
        pipeline.curate(workspace, config())
    assert not layout.curated_db.exists()


def test_curate_checks_its_settings_first(workspace: Workspace) -> None:
    with pytest.raises(ConfigError, match=r"parameters\.curation must be a table"):
        pipeline.curate(workspace, RunConfig("local", {}, {}, {}))
