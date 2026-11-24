from pathlib import Path

import pandas as pd
import pytest

from geotech_extract import pipeline
from geotech_extract.config import ConfigError, RunConfig, load_defaults
from geotech_extract.pipeline import Layout, PipelineError
from geotech_extract.workspace import Workspace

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
    assert layout.supplemental_candidates == (
        root
        / "results"
        / "supplemental_values"
        / "all_potential_cpt_supplemental_values.csv"
    )
    assert layout.supplemental_values == (
        root / "results" / "supplemental_values" / "cpt_supplemental_values.csv"
    )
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
        ConfigError, match=r"parameters\.cpt\.search_patterns is missing"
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


def test_dedup_needs_a_main_database(workspace: Workspace) -> None:
    with pytest.raises(PipelineError, match="run `gex build-db` first"):
        pipeline.deduplicate(workspace, config())


def test_dedup_checks_its_parameters_first(workspace: Workspace) -> None:
    with pytest.raises(ConfigError, match=r"parameters\.dedup must be a table"):
        pipeline.deduplicate(workspace, RunConfig("local", {}, {}, {}))


def test_summary_needs_a_deduplicated_database(workspace: Workspace) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    layout.record_index.write_bytes(b"")

    with pytest.raises(PipelineError, match="run `gex dedup` first"):
        pipeline.summarise(workspace, config())
