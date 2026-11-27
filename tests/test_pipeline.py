import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from geotech_extract import pipeline
from geotech_extract.config import ConfigError, RunConfig, load_defaults
from geotech_extract.db.registry import Registry
from geotech_extract.inputs import InputError
from geotech_extract.pipeline import Layout, PipelineError
from geotech_extract.workspace import Workspace
from tests.dilatometer import synthetic as dilatometer_files
from tests.velocity.synthetic import write_workbook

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
    assert layout.spt_results_dir == root / "results" / "spt" / "records"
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
    dilatometer = root / "results" / "dilatometer"
    assert layout.dilatometer_tests == dilatometer / "dilatometer_tests.csv"
    assert layout.dilatometer_readings == dilatometer / "dilatometer_readings.csv"
    assert layout.dilatometer_findings == dilatometer / "dilatometer_findings.csv"
    assert layout.dilatometer_as_reported == (
        dilatometer / "dilatometer_as_reported.csv"
    )
    assert layout.dilatometer_sheets == dilatometer / "dilatometer_sheets.csv"
    # Nothing of the old shape has a place, nor the stores of the borehole
    # stage that fed it.
    for gone in (
        "main_db",
        "deduped_db",
        "dedup_reports_dir",
        "metadata_summary",
        "spt_ags_db",
        "spt_pdf_db",
    ):
        assert not hasattr(layout, gone)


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
    assert not layout.spt_results_dir.parent.exists()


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


def _one_dilatometer_record(workspace: Workspace) -> Layout:
    """Give a workspace an index of one dilatometer record and its workbook."""
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {"nzgd_id": [1], "Type": ["DMT"], "InvestigationId": ["SDMT-01"]}
    ).to_csv(layout.record_index, index=False)
    write_workbook(
        workspace.files_dir / "1" / "SDMT_1_Raw01.xlsx",
        {
            "SDMT-01": dilatometer_files.two_block("SDMT-01"),
            "Test Information": dilatometer_files.information("SDMT-01"),
        },
    )
    return layout


def _dilatometer_outputs(layout: Layout) -> tuple[Path, ...]:
    return (
        layout.dilatometer_tests,
        layout.dilatometer_readings,
        layout.dilatometer_findings,
        layout.dilatometer_as_reported,
        layout.dilatometer_sheets,
    )


def test_the_kinds_of_extraction_are_run_in_this_order() -> None:
    assert pipeline.EXTRACT_KINDS == (
        "cpt-traces",
        "cpt-supplemental",
        "spt",
        "velocity",
        "dilatometer",
    )


def test_the_dilatometer_tests_are_extracted_into_their_own_folder(
    workspace: Workspace,
) -> None:
    layout = _one_dilatometer_record(workspace)

    pipeline.extract(workspace, config(), only=["dilatometer"], workers=1)

    assert sorted(path.name for path in layout.dilatometer_tests.parent.iterdir()) == [
        "dilatometer_as_reported.csv",
        "dilatometer_findings.csv",
        "dilatometer_readings.csv",
        "dilatometer_sheets.csv",
        "dilatometer_tests.csv",
    ]
    tests = pd.read_csv(layout.dilatometer_tests)
    assert tests[["nzgd_id", "sheet_name", "sounding_match", "readings"]].to_dict(
        "records"
    ) == [
        {
            "nzgd_id": 1,
            "sheet_name": "SDMT-01",
            "sounding_match": "matched",
            "readings": 3,
        }
    ]
    assert len(pd.read_csv(layout.dilatometer_readings)) == 3
    assert len(pd.read_csv(layout.dilatometer_findings)) == 2
    # No other kind was run.
    assert not layout.cpt_trace_dir.exists()
    assert not layout.velocity_columns.exists()


def test_a_dilatometer_run_that_stops_leaves_no_file_of_an_earlier_run(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = _one_dilatometer_record(workspace)
    earlier = _dilatometer_outputs(layout)
    for output in earlier:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("nzgd_id\n99\n")

    def stop(*arguments: object, **options: object) -> None:
        raise RuntimeError("the search stopped")

    monkeypatch.setattr(
        "geotech_extract.dilatometer.run.extract_dilatometer_tests", stop
    )

    with pytest.raises(RuntimeError, match="the search stopped"):
        pipeline.extract(workspace, config(), only=["dilatometer"])

    assert [output.exists() for output in earlier] == [False] * 5


def test_extract_checks_its_parameters_before_doing_any_work(
    workspace: Workspace,
) -> None:
    broken = RunConfig("local", {}, {"cpt": {}}, {})

    with pytest.raises(
        ConfigError, match=r"parameters\.cpt\.min_num_data_points_per_column is missing"
    ):
        pipeline.extract(workspace, broken)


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
    assert handed[2] == layout.spt_results_dir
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

    # A workspace whose extraction ran before there was a dilatometer stage
    # has every other result: it is told the one command that is owed.
    for output in (
        layout.spt_results_complete,
        layout.spt_ags_groundwater,
        layout.velocity_columns,
        layout.velocity_measurements,
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
    for output, what in (
        (layout.dilatometer_tests, "the dilatometer tests"),
        (layout.dilatometer_readings, "the readings of the dilatometer tests"),
        (layout.dilatometer_findings, "the findings of the dilatometer tests"),
    ):
        with pytest.raises(
            PipelineError,
            match=f"{what} not found.*`gex extract --only dilatometer` first",
        ):
            pipeline.build_databases(workspace, config())
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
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
        layout.dilatometer_tests,
        layout.dilatometer_readings,
        layout.dilatometer_findings,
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


def _with_the_results_in_place(workspace: Workspace) -> Layout:
    """Put an empty file where each result that a build needs is looked for."""
    layout = Layout(workspace)
    for output in (
        layout.record_index,
        layout.cpt_sheets,
        layout.supplemental_values,
        layout.supplemental_findings,
        layout.spt_ags_groundwater,
        layout.velocity_columns,
        layout.velocity_measurements,
        layout.dilatometer_tests,
        layout.dilatometer_readings,
        layout.dilatometer_findings,
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"")
    layout.cpt_trace_dir.mkdir(parents=True)
    layout.spt_results_dir.mkdir(parents=True)
    layout.spt_results_complete.write_bytes(b"")
    return layout


def test_what_a_build_refuses_of_its_inputs_is_one_line(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_the_results_in_place(workspace)

    def refuse(*arguments: object, **options: object) -> None:
        raise InputError("the index is of an earlier version; run `gex index` again")

    monkeypatch.setattr("geotech_extract.db.assemble.build", refuse)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value) == (
        "the databases were not built: the index is of an earlier version; run "
        "`gex index` again"
    )


@pytest.mark.parametrize("fault", [ValueError("a fault"), KeyError("a fault")])
def test_a_fault_of_the_code_is_not_made_into_one_line(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, fault: Exception
) -> None:
    """Only what a loader means as a refusal is; the rest keeps its traceback."""
    _with_the_results_in_place(workspace)

    def fail(*arguments: object, **options: object) -> None:
        raise fault

    monkeypatch.setattr("geotech_extract.db.assemble.build", fail)

    with pytest.raises(type(fault)) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert raised.value is fault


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
    # The two dilatometer records of the workspace have no file.
    assert written["source_record_id"].tolist() == [1, 2, 3, 4, 5, 6, 7, 8]
    assert written["availability"].value_counts().to_dict() == {
        "has data": 4,
        "merged": 1,
        "no data": 3,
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
