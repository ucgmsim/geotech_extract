import contextlib
import gzip
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Generator, Mapping
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import geotech_extract
from geotech_extract import locks, pipeline, registry_place, source_places
from geotech_extract.config import ConfigError, RunConfig, load_config, load_defaults
from geotech_extract.db import schema
from geotech_extract.db.registry import Registry, Standing
from geotech_extract.errors import PipelineError
from geotech_extract.inputs import InputError
from geotech_extract.locks import LockHeldError
from geotech_extract.pipeline import Layout
from geotech_extract.sync.layout import source_layout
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
    statements = root / "results" / "statements"
    for kind in pipeline.EXTRACT_KINDS:
        assert layout.statement(kind) == statements / f"{kind}.json"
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
    # The registry of ids is named by the configuration: see `id_registry`.
    assert not hasattr(layout, "id_registry")


def test_source_files_default_to_the_workspace_files_folder(
    workspace: Workspace,
) -> None:
    assert source_places.source_files_dir(workspace, config()) == workspace.files_dir


def test_source_files_may_live_elsewhere(workspace: Workspace, tmp_path: Path) -> None:
    elsewhere = tmp_path / "mirror"
    elsewhere.mkdir()
    (workspace.root / "mirror").mkdir()

    assert (
        source_places.source_files_dir(workspace, config({"files_dir": str(elsewhere)}))
        == elsewhere
    )
    assert (
        source_places.source_files_dir(workspace, config({"files_dir": "mirror"}))
        == workspace.root / "mirror"
    )


def test_a_source_files_setting_that_is_not_a_path_is_refused(
    workspace: Workspace,
) -> None:
    with pytest.raises(ConfigError, match=r"source\.files_dir must be set to a path"):
        source_places.source_files_dir(workspace, config({"files_dir": 3}))


def test_a_source_files_folder_that_does_not_exist_is_refused(
    workspace: Workspace,
) -> None:
    with pytest.raises(ConfigError) as raised:
        source_places.source_files_dir(workspace, config({"files_dir": "fiels"}))

    assert str(raised.value) == (
        f"source.files_dir names {workspace.root / 'fiels'}, which is not a folder"
    )


# The places of the source: its files, its catalog and its registry of ids.


@pytest.fixture(params=["absolute", "relative"])
def root(
    request: pytest.FixtureRequest, workspace: Workspace, tmp_path: Path
) -> tuple[str, Path]:
    """Give a root with the source's mirror: its setting, and the source's folder.

    A relative root is taken from the workspace, as the sync takes it.
    """
    if request.param == "absolute":
        folder, setting = tmp_path / "root", str(tmp_path / "root")
    else:
        folder, setting = workspace.root / "data", "data"
    (folder / "local" / "mirror").mkdir(parents=True)
    return setting, folder / "local"


def test_without_a_root_the_places_are_those_of_the_workspace(
    workspace: Workspace,
) -> None:
    assert source_places.source_files_dir(workspace, config()) == workspace.files_dir
    assert (
        source_places.id_registry(workspace, config())
        == workspace.root / "state" / "id_registry.db"
    )
    assert not source_places.reads_the_mirror(workspace, config())
    with pytest.raises(ConfigError) as raised:
        source_places.source_catalog(workspace, config())
    assert str(raised.value) == (
        f"source.investigation_catalog must be set to a path in {workspace.config_path}"
    )


def test_without_a_root_a_place_that_is_named_is_taken(
    workspace: Workspace, tmp_path: Path
) -> None:
    named = config(
        {"investigation_catalog": str(tmp_path / "c.csv.gz"), "id_registry": "r.db"}
    )

    assert source_places.source_catalog(workspace, named) == tmp_path / "c.csv.gz"
    assert source_places.id_registry(workspace, named) == workspace.root / "r.db"
    assert not source_places.reads_the_mirror(workspace, named)


def test_with_a_root_the_places_are_those_of_the_source_under_it(
    workspace: Workspace, root: tuple[str, Path]
) -> None:
    setting, source = root
    rooted = config({"root": setting})

    assert source_places.source_files_dir(workspace, rooted) == source / "mirror"
    assert source_places.source_catalog(workspace, rooted) == (
        source / "state" / "investigation_catalog.csv.gz"
    )
    assert (
        source_places.id_registry(workspace, rooted)
        == source / "state" / "id_registry.db"
    )
    assert source_places.reads_the_mirror(workspace, rooted)
    # Naming them makes nothing.
    assert not (source / "state").exists()
    assert not (workspace.root / "state").exists()


def test_with_a_root_a_place_that_is_named_is_taken(
    workspace: Workspace, root: tuple[str, Path]
) -> None:
    setting, _ = root
    (workspace.root / "elsewhere").mkdir()
    named = config(
        {
            "root": setting,
            "files_dir": "elsewhere",
            "investigation_catalog": "c.csv.gz",
            "id_registry": "ids/r.db",
        }
    )

    assert (
        source_places.source_files_dir(workspace, named) == workspace.root / "elsewhere"
    )
    assert source_places.source_catalog(workspace, named) == workspace.root / "c.csv.gz"
    assert (
        source_places.id_registry(workspace, named) == workspace.root / "ids" / "r.db"
    )
    assert not source_places.reads_the_mirror(workspace, named)


def test_files_named_by_another_path_to_the_mirror_are_the_mirror(
    workspace: Workspace, root: tuple[str, Path], tmp_path: Path
) -> None:
    setting, source = root
    link = tmp_path / "link to the mirror"
    link.symlink_to(source / "mirror")

    for files_dir in (
        str(source / "mirror"),
        str(source / "mirror" / ".." / "mirror"),
        str(link),
    ):
        named = config({"root": setting, "files_dir": files_dir})
        assert source_places.reads_the_mirror(workspace, named), files_dir


def test_a_root_without_a_mirror_is_refused_where_the_files_are_read(
    workspace: Workspace, tmp_path: Path
) -> None:
    (tmp_path / "root").mkdir()
    rooted = config({"root": str(tmp_path / "root")})
    mirror = tmp_path / "root" / "local" / "mirror"

    for step in (source_places.source_files_dir, source_places.reads_the_mirror):
        with pytest.raises(ConfigError) as raised:
            step(workspace, rooted)
        assert str(raised.value) == (
            f"there is no mirror of the source at {mirror}, where source.root puts "
            "it: `gex sync` makes it, or name the folder of the files in "
            "source.files_dir"
        )
    # The catalog and the registry are named all the same.
    assert (
        source_places.source_catalog(workspace, rooted).parent
        == mirror.parent / "state"
    )
    assert (
        source_places.id_registry(workspace, rooted).parent == mirror.parent / "state"
    )


def test_a_root_that_is_not_a_folder_is_refused(
    workspace: Workspace, tmp_path: Path
) -> None:
    rooted = config({"root": str(tmp_path / "nowhere")})

    for step in (
        source_places.source_files_dir,
        source_places.source_catalog,
        source_places.id_registry,
        source_places.reads_the_mirror,
    ):
        with pytest.raises(ConfigError) as raised:
            step(workspace, rooted)
        assert str(raised.value) == (
            f"source.root names {tmp_path / 'nowhere'}, which is not a folder"
        )


def test_the_index_build_names_a_catalog_missing_under_the_root(
    workspace: Workspace, root: tuple[str, Path]
) -> None:
    setting, source = root
    context = {
        "district_boundaries": "districts.shp",
        "suburb_boundaries": "suburbs.shp",
        "models": MODELS,
    }

    with pytest.raises(ConfigError) as raised:
        pipeline.build_index(workspace, config({"root": setting}, context))

    assert str(raised.value) == (
        f"there is no catalog of the source at "
        f"{source / 'state' / 'investigation_catalog.csv.gz'}, where source.root "
        "puts it: `gex sync` writes it, or name a catalog in "
        "source.investigation_catalog"
    )
    assert not Layout(workspace).location_assignments.exists()


def test_the_index_build_names_a_named_catalog_that_is_missing_beside_a_root(
    workspace: Workspace, root: tuple[str, Path]
) -> None:
    """The setting is named, as without a root: not the root's place."""
    setting, _ = root
    context = {
        "district_boundaries": "districts.shp",
        "suburb_boundaries": "suburbs.shp",
        "models": MODELS,
    }
    named = config({"root": setting, "investigation_catalog": "c.csv.gz"}, context)

    with pytest.raises(ConfigError) as raised:
        pipeline.build_index(workspace, named)

    assert str(raised.value) == (
        f"source.investigation_catalog names {workspace.root / 'c.csv.gz'}, "
        "which does not exist"
    )


@pytest.fixture(params=["through ..", "through a link"])
def spelled_root(
    request: pytest.FixtureRequest, workspace: Workspace, tmp_path: Path
) -> tuple[str, Path]:
    """Give a root spelled through `..` or a link: its setting, and the source's folder.

    The source's folder is given as it is, without the other spelling.
    """
    folder = tmp_path / "root"
    (folder / "local" / "mirror").mkdir(parents=True)
    if request.param == "through ..":
        return "../root", folder / "local"
    (tmp_path / "link to the root").symlink_to(folder)
    return str(tmp_path / "link to the root"), folder / "local"


def test_a_root_spelled_another_way_reads_its_mirror(
    workspace: Workspace, spelled_root: tuple[str, Path]
) -> None:
    setting, source = spelled_root

    assert source_places.reads_the_mirror(workspace, config({"root": setting}))
    # The mirror named as it is, and the root spelled another way.
    named = config({"root": setting, "files_dir": str(source / "mirror")})
    assert source_places.reads_the_mirror(workspace, named)


def test_a_root_spelled_another_way_locks_its_registry(
    workspace: Workspace,
    spelled_root: tuple[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setting, source = spelled_root
    _with_the_results_in_place(workspace)
    given = _stop_the_build(monkeypatch, source / "state" / "id_registry.lock")

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config({"root": setting}), first_build=True)

    assert len(given) == 1
    assert given[0].resolve() == (source / "state" / "id_registry.db").resolve()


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


@pytest.mark.parametrize("required", [True, False])
def test_the_table_of_the_models_is_read_from_the_context(
    workspace: Workspace, required: bool
) -> None:
    assert (
        pipeline._models_table(
            workspace, config(context={"models": MODELS}), required=required
        )
        == MODELS
    )
    for models in (3, "models", [MODELS]):
        with pytest.raises(ConfigError) as raised:
            pipeline._models_table(
                workspace, config(context={"models": models}), required=required
            )
        assert str(raised.value) == (
            f"context.models must be a table in {workspace.config_path}"
        )


def test_the_table_of_the_models_is_empty_where_none_is_needed(
    workspace: Workspace,
) -> None:
    assert pipeline._models_table(workspace, config(), required=False) == {}
    with pytest.raises(ConfigError) as raised:
        pipeline._models_table(workspace, config(), required=True)
    assert str(raised.value) == (
        f"context.models must be a table in {workspace.config_path}"
    )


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


def _index_stated(layout: Layout) -> Layout:
    """State of the index of a workspace what gex index states when it ends.

    The index stands for its own catalog, which is no sync's; it read no
    raster.
    """
    from geotech_extract import statements

    statements.end_the_index(
        statements.begin_the_index(layout.record_index, [], {}, {}),
        layout.record_index,
        layout.statement("index"),
    )
    return layout


def _one_cpt_record(workspace: Workspace) -> Layout:
    """Give a workspace an index of one CPT record and its file."""
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1], "Type": ["SCP"]}).to_csv(
        layout.record_index, index=False
    )
    _index_stated(layout)
    (workspace.files_dir / "1").mkdir()
    (workspace.files_dir / "1" / "CPT_1_Raw01.csv").write_text("Predrill,0.5\n")
    return layout


def test_the_supplemental_values_replace_what_an_earlier_run_left(
    workspace: Workspace,
) -> None:
    layout = _one_cpt_record(workspace)
    earlier = layout.supplemental_values.with_name(
        "all_potential_cpt_supplemental_values.csv"
    )
    earlier.parent.mkdir(parents=True)
    earlier.write_text("nzgd_id\n99\n")

    pipeline.extract(workspace, config(), only=["cpt"], workers=1)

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


def test_a_cpt_trace_run_removes_the_report_a_killed_run_left_half_written(
    workspace: Workspace,
) -> None:
    """A run killed while it wrote the report leaves it under a temporary name."""
    layout = Layout(workspace)
    killed = layout.cpt_sheets.with_name("cpt_sheets.csv.0123456789abcdef.part")
    killed.write_text("nzgd_id\n1\n")
    other = layout.cpt_sheets.with_name("cpt_sheets.csv.notes.part")
    other.write_text("kept\n")

    pipeline._clear(layout, "cpt")

    assert not killed.exists()
    assert other.exists()


@pytest.mark.parametrize("kind", pipeline.EXTRACT_KINDS)
def test_a_run_removes_what_a_killed_write_of_its_files_left_and_nothing_else(
    workspace: Workspace, kind: str
) -> None:
    """A run killed while it wrote a file leaves it under a temporary name.

    The next run of the kind removes it with the file it removes; it keeps
    a file whose name only looks like one, a file beside the report, and
    what a killed write of another kind's file left.
    """
    layout = Layout(workspace)
    left, kept = [], []
    for stage in pipeline._STAGES:
        for name in stage.removed:
            path = getattr(layout, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            leftover = path.with_name(f"{path.name}.0123456789abcdef.part")
            if stage.kind == kind:
                left.append(leftover)
            else:
                kept.append(leftover)
            looks_like_one = [
                f"{path.name}.0123456789ABCDEF.part",
                f"{path.name}.0123456789abcde.part",
                f"{path.name}.0123456789abcdef0.part",
                f"{path.name}.notes.part",
                f"{path.name}.0123456789abcdef.part.csv",
                f"other_{path.name}.0123456789abcdef.part",
                f"{path.stem}.0123456789abcdef.part",
                f"notes beside {path.name}",
                # Sixteen letters that are not hexadecimal; the dots of the
                # pattern as other characters; the dots of the file's name so.
                f"{path.name}.{'g' * 16}.part",
                f"{path.name}x0123456789abcdefxpart",
                path.name.replace(".", "x") + ".0123456789abcdef.part",
            ]
            kept.extend(path.with_name(each) for each in looks_like_one)
    for path in left + kept:
        path.write_text("x\n")

    pipeline._clear(layout, kind)

    assert len(left) == len(pipeline._STAGE[kind].removed)
    assert [path.name for path in left if path.exists()] == []
    assert [path.name for path in kept if not path.exists()] == []


@pytest.mark.parametrize("kind", pipeline.EXTRACT_KINDS)
def test_a_link_named_like_a_leftover_is_removed_whatever_it_points_to(
    workspace: Workspace, kind: str
) -> None:
    """A link that points nowhere and a link to a folder go, as a leftover does.

    The folder a link points to stays, with what is in it.
    """
    layout = Layout(workspace)
    folder = workspace.root / "a folder"
    folder.mkdir()
    (folder / "inside.csv").write_text("x\n")
    links = []
    for name in pipeline._STAGE[kind].removed:
        path = getattr(layout, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        to_nothing = path.with_name(f"{path.name}.0123456789abcdef.part")
        to_nothing.symlink_to(workspace.root / "nothing is here")
        to_a_folder = path.with_name(f"{path.name}.fedcba9876543210.part")
        to_a_folder.symlink_to(folder, target_is_directory=True)
        links.extend([to_nothing, to_a_folder])

    pipeline._clear(layout, kind)

    assert [link.name for link in links if link.is_symlink()] == []
    assert (folder / "inside.csv").exists()


@pytest.mark.parametrize("kind", pipeline.EXTRACT_KINDS)
def test_a_folder_named_like_a_leftover_is_passed_over(
    workspace: Workspace, kind: str
) -> None:
    """A folder is no leftover, whatever its name: it stays, with what is in it.

    The stage is cleared all the same: the leftovers beside it go.
    """
    layout = Layout(workspace)
    folders, leftovers = [], []
    for name in pipeline._STAGE[kind].removed:
        path = getattr(layout, name)
        folder = path.with_name(f"{path.name}.0123456789abcdef.part")
        folder.mkdir(parents=True)
        (folder / "inside.csv").write_text("x\n")
        folders.append(folder)
        leftover = path.with_name(f"{path.name}.fedcba9876543210.part")
        leftover.write_text("x\n")
        leftovers.append(leftover)

    pipeline._clear(layout, kind)

    assert [each.name for each in folders if not (each / "inside.csv").exists()] == []
    assert [each.name for each in leftovers if each.exists()] == []


def test_a_cpt_trace_run_that_stops_leaves_no_report_of_an_earlier_run(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report is written when the stage ends: one of an earlier run must not
    stand beside the traces of the records this run reached."""
    layout = _one_cpt_record(workspace)
    layout.cpt_sheets.write_text(
        "nzgd_id,file_name,sheet_name,outcome\n1,CPT_1_Raw01.csv,0,trace\n"
    )

    def stop(index: Path, source: Path, trace_dir: Path, *arguments: object) -> None:
        trace_dir.mkdir(parents=True)
        (trace_dir / "1.parquet").write_bytes(b"a trace of the records reached")
        raise RuntimeError("the stage stopped")

    monkeypatch.setattr(_DONE_BY["cpt"], stop)

    with pytest.raises(RuntimeError, match="the stage stopped"):
        pipeline.extract(workspace, config(), only=["cpt"])

    assert not layout.cpt_sheets.exists()
    # A build is refused.
    with pytest.raises(
        PipelineError,
        match="the report of the CPT sheets not found.*`gex extract <workspace>`",
    ):
        pipeline.build_databases(workspace, config())


@pytest.mark.parametrize(
    ("given", "handed"), [({"workers": 2}, {"workers": 2}), ({}, {})]
)
def test_extract_hands_the_borehole_stage_the_number_of_workers_it_is_given(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    given: dict[str, int],
    handed: dict[str, int],
) -> None:
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1]}).to_csv(layout.record_index, index=False)
    _index_stated(layout)
    (workspace.files_dir / "1").mkdir()
    options = []

    def mine(*arguments: object, **given_options: object) -> None:
        options.append(given_options)
        layout.spt_results_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("geotech_extract.borehole.run.mine_boreholes", mine)

    pipeline.extract(workspace, config(), only=["spt"], **given)

    assert options == [handed]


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
    _index_stated(layout)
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
    _index_stated(layout)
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
    assert pipeline.EXTRACT_KINDS == ("cpt", "spt", "velocity", "dilatometer")


@pytest.mark.parametrize("kind", ["cpt-traces", "cpt-supplemental"])
def test_the_two_cpt_kinds_that_the_cpt_stage_replaced_are_refused(
    workspace: Workspace, kind: str
) -> None:
    """As any unknown kind is, with the kinds there are; no alias is kept."""
    with pytest.raises(ValueError) as raised:
        pipeline.extract(workspace, config(), only=[kind])

    assert str(raised.value) == (
        f"unknown kind of extraction {kind!r}; expected one of cpt, spt, velocity, "
        "dilatometer"
    )


def test_each_kind_of_extraction_names_results_of_the_layout(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    for stage in pipeline._STAGES:
        names = [
            *stage.emptied,
            *stage.made,
            *stage.removed,
            *(name for name, _ in stage.needed),
        ]
        for name in names:
            assert isinstance(getattr(Layout, name), property), name
            assert getattr(layout, name).is_relative_to(workspace.results_dir)


def test_a_kind_of_extraction_clears_what_it_declares_and_nothing_else(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    places = {
        name: getattr(layout, name)
        for stage in pipeline._STAGES
        for name in (*stage.emptied, *stage.removed)
    }
    for kind in pipeline.EXTRACT_KINDS:
        # Its statement first: whatever else of it is there, a stage that
        # has begun has not ended.
        for each in pipeline.EXTRACT_KINDS:
            layout.statement(each).parent.mkdir(parents=True, exist_ok=True)
            layout.statement(each).write_text("{}")
        for name, place in places.items():
            if name in ("cpt_trace_dir", "failed_cpt_trace_dir", "supplemental_dir"):
                place.mkdir(parents=True, exist_ok=True)
                (place / "earlier.csv").write_text("x\n")
            elif name in ("spt_ags_warnings_dir", "spt_results_dir"):
                place.mkdir(parents=True, exist_ok=True)
                (place / "earlier.json").write_text("x\n")
            else:
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text("x\n")
        stage = pipeline._STAGE[kind]

        pipeline._clear(layout, kind)

        for name, place in places.items():
            if name in stage.made:
                assert list(place.iterdir()) == [], (kind, name)
            elif name in (*stage.emptied, *stage.removed):
                assert not place.exists(), (kind, name)
            else:
                assert place.exists(), (kind, name)
                if place.is_dir():
                    assert list(place.iterdir()), (kind, name)
        assert [
            each for each in pipeline.EXTRACT_KINDS if layout.statement(each).exists()
        ] == [each for each in pipeline.EXTRACT_KINDS if each != kind]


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


# What each stage's results were made from.

_DONE_BY = {
    "cpt": "geotech_extract.cpt.run.extract_cpt_soundings",
    "spt": "geotech_extract.borehole.run.mine_boreholes",
    "velocity": "geotech_extract.velocity.run.extract_velocity_profiles",
    "dilatometer": "geotech_extract.dilatometer.run.extract_dilatometer_tests",
}
"""The function that does the work of each stage."""

_SETTINGS_OF = {
    "cpt": ("cpt",),
    "spt": ("borehole",),
    "velocity": ("velocity",),
    "dilatometer": (),
}
"""The sections of the parameters that each stage is run with."""


def _ready_for_every_stage(workspace: Workspace) -> Layout:
    """Give a workspace an index of one record, its file and a CPT report."""
    layout = _one_cpt_record(workspace)
    layout.cpt_sheets.write_text("nzgd_id,file_name,sheet_name,outcome\n")
    return layout


def _a_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the clock tick a second at each reading, from 2026-12-05T00:00:00Z."""
    from geotech_extract import provenance, times

    seconds = itertools.count(times.utc_seconds("2026-12-05T00:00:00Z"))
    monkeypatch.setattr(provenance, "utc_now", lambda: times.utc_text(next(seconds)))


@pytest.mark.parametrize("kind", pipeline.EXTRACT_KINDS)
def test_a_stage_that_ends_states_what_its_results_were_made_from(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from geotech_extract import provenance
    from geotech_extract.fileio import sha256_file

    layout = _ready_for_every_stage(workspace)
    monkeypatch.setattr(_DONE_BY[kind], lambda *arguments, **options: None)
    monkeypatch.setattr(provenance, "code_commit", lambda: "c" * 40)
    _a_clock(monkeypatch)

    pipeline.extract(workspace, config(), only=[kind])

    stated = json.loads(layout.statement(kind).read_text(encoding="utf-8"))
    assert stated == {
        "stage": kind,
        "started_at": "2026-12-05T00:00:00Z",
        "ended_at": "2026-12-05T00:00:01Z",
        "record_index_sha256": sha256_file(layout.record_index),
        # The files are a plain folder, not a sync's mirror.
        "source": [],
        "parameters": {
            section: load_defaults()["parameters"][section]
            for section in _SETTINGS_OF[kind]
        },
        "package_version": geotech_extract.__version__,
        "git_commit": "c" * 40,
    }
    assert sorted(each.name for each in layout.statement(kind).parent.iterdir()) == (
        sorted([f"{kind}.json", "index.json"])
    )


@pytest.mark.parametrize("kind", pipeline.EXTRACT_KINDS)
def test_a_stage_that_stops_leaves_no_statement(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Not that of the run before either: a statement says that its stage ended."""
    layout = _ready_for_every_stage(workspace)
    layout.statement(kind).write_text("{}")

    def stop(*arguments: object, **options: object) -> None:
        raise RuntimeError("the stage stopped")

    monkeypatch.setattr(_DONE_BY[kind], stop)

    with pytest.raises(RuntimeError, match="the stage stopped"):
        pipeline.extract(workspace, config(), only=[kind])

    assert [each.name for each in layout.statement(kind).parent.iterdir()] == [
        "index.json"
    ]


def test_a_stage_whose_record_index_changes_while_it_runs_fails_and_says_so(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = _ready_for_every_stage(workspace)

    def index_again(index: Path, *arguments: object, **options: object) -> None:
        pd.DataFrame({"nzgd_id": [1, 2], "Type": ["SCP", "SCP"]}).to_csv(
            index, index=False
        )

    monkeypatch.setattr(_DONE_BY["velocity"], index_again)

    with pytest.raises(PipelineError) as raised:
        pipeline.extract(workspace, config(), only=["velocity"])

    assert str(raised.value) == (
        f"the record index at {layout.record_index} changed while the stage "
        "velocity ran, so its results are of no one index: run `gex extract` again"
    )
    assert not layout.statement("velocity").exists()


@pytest.mark.parametrize(
    "only",
    [
        pytest.param(["cpt"], id="the stage"),
        pytest.param(None, id="a whole run"),
        pytest.param(["cpt", "dilatometer"], id="the stage and another"),
    ],
)
def test_a_run_that_wants_the_cpt_stage_runs_its_pass_once_and_states_what_it_was_made_from(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, only: list[str] | None
) -> None:
    from geotech_extract import provenance
    from geotech_extract.fileio import sha256_file

    layout = _ready_for_every_stage(workspace)
    layout.statement("cpt").write_text("{}")
    for kind in set(_DONE_BY) - {"cpt"}:
        # The other stages of a run that wants them: they do nothing here.
        monkeypatch.setattr(_DONE_BY[kind], lambda *arguments, **options: None)
    given = []

    def the_pass(*arguments: object, **options: object) -> None:
        # The stage was cleared before its pass: no statement, no report.
        assert not layout.statement("cpt").exists()
        assert not layout.cpt_sheets.exists()
        given.append((arguments, options))

    monkeypatch.setattr(_DONE_BY["cpt"], the_pass)
    monkeypatch.setattr(provenance, "code_commit", lambda: "c" * 40)
    _a_clock(monkeypatch)

    pipeline.extract(workspace, config(), only=only, workers=3)

    cpt = pipeline.parameters.cpt_parameters(config().parameters)
    assert given == [
        (
            (
                layout.record_index,
                workspace.files_dir,
                layout.cpt_trace_dir,
                layout.failed_cpt_trace_dir,
                layout.cpt_sheets,
                layout.supplemental_values,
                layout.supplemental_findings,
                layout.supplemental_record_values,
                layout.supplemental_unread,
                cpt,
            ),
            {"workers": 3},
        )
    ]
    # One statement, as every stage states what it was made from: of the
    # result of no other stage.
    assert json.loads(layout.statement("cpt").read_text(encoding="utf-8")) == {
        "stage": "cpt",
        "started_at": "2026-12-05T00:00:00Z",
        "ended_at": "2026-12-05T00:00:01Z",
        "record_index_sha256": sha256_file(layout.record_index),
        "source": [],
        "parameters": {"cpt": load_defaults()["parameters"]["cpt"]},
        "package_version": geotech_extract.__version__,
        "git_commit": "c" * 40,
    }


def test_a_cpt_stage_that_stops_leaves_what_the_next_run_clears(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It states nothing, and what a run killed in its pass leaves, the next
    run clears."""
    layout = _ready_for_every_stage(workspace)
    layout.statement("cpt").write_text("{}")
    earlier_values = layout.supplemental_values
    earlier_values.parent.mkdir(parents=True)
    earlier_values.write_text("nzgd_id\n99\n")
    left = [
        layout.cpt_sheets.with_name("cpt_sheets.csv.0123456789abcdef.part"),
        layout.cpt_trace_dir / "1.parquet",
        layout.failed_cpt_trace_dir / "1.parquet",
        *(
            path.with_name(f"{path.name}.0123456789abcdef.part")
            for path in (
                layout.supplemental_values,
                layout.supplemental_findings,
                layout.supplemental_record_values,
            )
        ),
    ]

    def killed(*arguments: object, **options: object) -> None:
        # What a run killed in the pass leaves: the files of the records
        # reached, and the reports under their temporary names.
        for path in left:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"left by a run killed in the pass")
        raise RuntimeError("the pass stopped")

    monkeypatch.setattr(_DONE_BY["cpt"], killed)

    with pytest.raises(RuntimeError, match="the pass stopped"):
        pipeline.extract(workspace, config(), only=["cpt"])

    assert [each.name for each in layout.statement("index").parent.iterdir()] == [
        "index.json"
    ]
    assert not layout.cpt_sheets.exists()
    assert not earlier_values.exists()

    monkeypatch.undo()
    pipeline.extract(workspace, config(), only=["cpt"], workers=1)

    assert not any(path.exists() for path in left[:2] + left[3:])
    # The record's file gives no trace: its failure is this run's.
    assert left[2].read_bytes() != b"left by a run killed in the pass"
    assert sorted(each.name for each in layout.statement("index").parent.iterdir()) == [
        "cpt.json",
        "index.json",
    ]


def test_a_cpt_stage_whose_record_index_changes_states_nothing(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = _ready_for_every_stage(workspace)

    def index_again(index: Path, *arguments: object, **options: object) -> None:
        layout.cpt_sheets.write_text("nzgd_id\n")
        pd.DataFrame({"nzgd_id": [1, 2], "Type": ["SCP", "SCP"]}).to_csv(
            index, index=False
        )

    monkeypatch.setattr(_DONE_BY["cpt"], index_again)

    with pytest.raises(PipelineError) as raised:
        pipeline.extract(workspace, config(), only=["cpt"])

    assert str(raised.value) == (
        f"the record index at {layout.record_index} changed while the stage "
        "cpt ran, so its results are of no one index: run `gex extract` again"
    )
    assert not layout.statement("cpt").exists()


def _a_mirror_under_a_root(workspace: Workspace) -> tuple[RunConfig, Path]:
    """Give a workspace a source under a root: a mirror of one CPT record.

    Returns
    -------
    tuple of RunConfig and Path
        The configuration, and the sync's folder under the root.
    """
    (workspace.root / "data").mkdir()
    with_root = config(source={"root": "data"})
    sync = source_layout(workspace, with_root)
    sync.create()
    (sync.mirror / "1").mkdir()
    (sync.mirror / "1" / "CPT_1_Raw01.csv").write_text("Predrill,0.5\n")
    layout = Layout(workspace)
    layout.record_index.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"nzgd_id": [1], "Type": ["SCP"]}).to_csv(
        layout.record_index, index=False
    )
    _index_stated(layout)
    return with_root, sync.root


@pytest.mark.parametrize("moved", ["fetch", "archive", "rename"])
def test_a_stage_that_reads_a_sync_s_mirror_states_its_last_run_that_moved_a_file(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, moved: str
) -> None:
    """The mirror is as that run left it.

    A run that planned nothing or marked files only, a run planned only, a
    verify, and a run not yet at its apply move no file of it; a baseline
    (an adoption of an earlier version) is taken to have moved files.
    """
    from geotech_extract.sync import model as sync_model
    from geotech_extract.sync.layout import SourceLayout
    from geotech_extract.sync.store import Store

    with_root, root = _a_mirror_under_a_root(workspace)
    sync = SourceLayout(root)
    monkeypatch.setattr(_DONE_BY["velocity"], lambda *arguments, **options: None)

    def stated() -> list:
        pipeline.extract(workspace, with_root, only=["velocity"])
        return json.loads(Layout(workspace).statement("velocity").read_text())["source"]

    # A mirror with no store has no run.
    assert stated() == [{"sync": str(root.resolve()), "last_run": None}]

    first = _a_run(root, "2026-12-01", moved)
    with Store(sync.store) as store:
        planned = store.begin_run(
            sync_model.KIND_RUN, "1.2.3", "2026-12-02T00:00:00Z", types=("CPT",)
        )
        store.end_run(planned.run_id, sync_model.PLANNED, "2026-12-02T01:00:00Z")
        verify = store.begin_run(
            sync_model.KIND_VERIFY, "1.2.3", "2026-12-03T00:00:00Z", types=("CPT",)
        )
        store.end_run(verify.run_id, sync_model.DONE, "2026-12-03T01:00:00Z")
    _a_run(root, "2026-12-04", None)
    _a_run(root, "2026-12-05", "mark")
    with Store(sync.store) as store:
        fetching = store.begin_run(
            sync_model.KIND_RUN, "1.2.3", "2026-12-06T00:00:00Z", types=("CPT",)
        )
        for phase in (sync_model.COMPARE, sync_model.PLAN, sync_model.FETCH):
            store.set_phase(fetching.run_id, phase)

    assert stated() == [
        {
            "sync": str(root.resolve()),
            "last_run": {
                "run_id": first,
                "kind": "run",
                "started_at": "2026-12-01T00:00:00Z",
                "ended_at": "2026-12-01T01:00:00Z",
            },
        }
    ]

    adopted = _a_run(root, "2026-12-07", None, kind=sync_model.KIND_BASELINE)
    assert stated() == [
        {
            "sync": str(root.resolve()),
            "last_run": {
                "run_id": adopted,
                "kind": "baseline",
                "started_at": "2026-12-07T00:00:00Z",
                "ended_at": "2026-12-07T01:00:00Z",
            },
        }
    ]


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
    _index_stated(layout)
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
    _index_stated(layout)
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
            match=f"{what} not found.*`gex extract <workspace> --only dilatometer` first",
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
    """Put an empty file where each result that a build needs is looked for.

    Each is stated as made together (:func:`_state`), with the packaged
    settings.
    """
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
    _state(layout)
    return layout


def _state(layout: Layout, settings: RunConfig | None = None) -> None:
    """State what the index and each stage's results were made from, as each does.

    The index of the workspace stands for its own catalog; it read no
    raster, and no source is a sync's.
    """
    from geotech_extract import statements

    given = settings or config()
    _index_stated(layout)
    for stage in pipeline._STAGES:
        statements.end(
            statements.begin(layout.record_index, []),
            layout.record_index,
            layout.statement(stage.kind),
            stage.kind,
            {section: given.parameters[section] for section in stage.settings},
        )


@pytest.mark.parametrize(
    ("name", "what"),
    [
        pytest.param("cpt_trace_dir", "the CPT traces", id="the-traces"),
        pytest.param(
            "cpt_sheets", "the report of the CPT sheets", id="the-report-of-the-sheets"
        ),
        pytest.param(
            "supplemental_values",
            "the CPT supplemental values",
            id="the-supplemental-values",
        ),
        pytest.param(
            "supplemental_findings",
            "the findings of the CPT supplemental values",
            id="the-findings-of-the-supplemental-values",
        ),
    ],
)
def test_a_build_without_a_result_of_the_cpt_stage_is_refused(
    workspace: Workspace, name: str, what: str
) -> None:
    layout = _with_the_results_in_place(workspace)
    path = getattr(layout, name)
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert (
        str(raised.value)
        == f"{what} not found at {path}; run `gex extract <workspace>` first"
    )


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


# A build is of results made together: of one record index, of one state of
# the source, with the settings of the configuration, and of the rasters the
# index sampled.


def _extracted(tmp_path: Path) -> tuple[Workspace, Layout]:
    """Index and extract the synthetic workspace with the gex commands."""
    from tests import synthetic_workspace

    workspace = synthetic_workspace.make(tmp_path)
    for arguments in (
        ["index", "--new-location-assignments"],
        ["extract", "--workers", "1"],
    ):
        _gex(*arguments[:1], workspace.root, *arguments[1:])
    return workspace, Layout(workspace)


def _gex(*arguments: object) -> None:
    """Run one gex command, which must succeed."""
    from typer.testing import CliRunner

    from geotech_extract.cli import app

    result = CliRunner().invoke(app, [str(argument) for argument in arguments])
    assert result.exit_code == 0, result.output


def _refused(workspace: Workspace) -> str:
    """Build, which must be refused with nothing made or written; give its words."""
    before = _under(workspace.root)
    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, load_config(workspace.config_path), first_build=True
        )
    assert _under(workspace.root) == before
    return str(raised.value)


def _built(workspace: Workspace) -> None:
    """Build, which must go through."""
    pipeline.build_databases(
        workspace, load_config(workspace.config_path), first_build=True
    )
    assert Layout(workspace).as_extracted_db.is_file()


def _a_sync_of_the_synthetic_workspace(tmp_path: Path) -> tuple[Workspace, Path]:
    """Make the synthetic workspace, its files and catalog kept by a made-up sync.

    The sync is under ``tmp_path / "root"`` and named by ``source.root``; one
    run of it, which fetched a file, ended.

    Returns
    -------
    tuple of Workspace and Path
        The workspace, and the sync's folder.
    """
    from geotech_extract.sync.layout import SourceLayout
    from tests import synthetic_workspace

    workspace = synthetic_workspace.make(tmp_path)
    sync = SourceLayout(tmp_path / "root" / "local")
    sync.create()
    sync.lock.touch()
    for folder in workspace.files_dir.iterdir():
        shutil.move(folder, sync.mirror / folder.name)
    catalog = tmp_path / "inputs" / "catalog.csv.gz"
    shutil.move(catalog, sync.catalog)
    _a_run(sync.root, "2026-12-01", "fetch")
    text = workspace.config_path.read_text(encoding="utf-8")
    named = f"investigation_catalog = {json.dumps(str(catalog))}"
    assert named in text
    workspace.config_path.write_text(
        text.replace(named, f"root = {json.dumps(str(sync.root.parent))}"),
        encoding="utf-8",
    )
    return workspace, sync.root


def _a_run(sync: Path, day: str, carried_out: str | None, kind: str = "run") -> int:
    """Record a run of a made-up sync that ended done, its plan carried out.

    Parameters
    ----------
    sync : Path
        The sync's folder.
    day : str
        The day it ran.
    carried_out : str or None
        The kind of the one action of its plan (``fetch``, ``archive``,
        ``rename``, ``mark``); None for a run that planned nothing.
    kind : str
        The kind of the run: ``run``, or ``baseline``.

    Returns
    -------
    int
        The run's id.
    """
    from geotech_extract.sync import model
    from geotech_extract.sync.layout import SourceLayout
    from geotech_extract.sync.store import Store

    with Store(SourceLayout(sync).store) as store:
        run = store.begin_run(kind, "1.2.3", f"{day}T00:00:00Z", types=())
        if carried_out is not None:
            store.set_actions(
                run.run_id,
                [model.Action(carried_out, 9, "file 9", None, None, "made up")],
            )
        for phase in model.WORKING_PHASES[1:]:
            store.set_phase(run.run_id, phase)
            if phase == model.APPLY and carried_out is not None:
                store.mark_actions_done(run.run_id, [1], f"{day}T00:30:00Z")
        store.end_run(run.run_id, model.DONE, f"{day}T01:00:00Z")
    return run.run_id


def _a_record_more(sync: Path, day: str) -> None:
    """A run of the sync that fetches record 9, a copy of CPT record 1, and lists it."""
    from geotech_extract.sync.layout import SourceLayout

    layout = SourceLayout(sync)
    (layout.mirror / "9").mkdir()
    (first,) = (layout.mirror / "1").glob("*.xlsx")
    shutil.copy(first, layout.mirror / "9" / "CPT_9_Raw01.xlsx")
    catalog = pd.read_csv(layout.catalog)
    row = catalog[catalog["Id"] == 1].assign(Id=9, InvestigationId="CPT 9")
    with gzip.GzipFile(layout.catalog, "wb", mtime=0) as zipped:
        zipped.write(pd.concat([catalog, row]).to_csv(index=False).encode())
    _a_run(sync, day, "fetch")


def test_a_build_of_a_sync_moved_between_index_and_extraction_is_refused(
    tmp_path: Path,
) -> None:
    """A run of the sync between them adds a record that the index lacks."""
    workspace, sync = _a_sync_of_the_synthetic_workspace(tmp_path)
    _gex("index", workspace.root, "--new-location-assignments")
    moved = sync.parent.rename(tmp_path / "root moved") / "local"
    workspace.config_path.write_text(
        workspace.config_path.read_text(encoding="utf-8").replace(
            json.dumps(str(tmp_path / "root")), json.dumps(str(moved.parent))
        ),
        encoding="utf-8",
    )
    _a_record_more(moved, "2026-12-02")

    # Refused at the start of the extraction, as the build would refuse it.
    assert _extraction_refused(workspace) == (
        "Error: the record index was made from the catalog of another sync than "
        "the one whose mirror the stages cpt, spt, velocity, dilatometer read, or "
        "the sync was moved since: run `gex index`, then `gex extract`"
    )
    _gex("index", workspace.root)
    _gex("extract", workspace.root, "--workers", "1")
    _built(workspace)
    # The record the run added is built.
    assert ("9",) in _query_of(
        Layout(workspace).as_extracted_db, "select source_record_id from record"
    )


def test_an_index_made_again_of_the_same_inputs_is_the_same_file_and_owes_nothing(
    tmp_path: Path,
) -> None:
    """A gex index again (or one that was stopped) does not cost an extraction."""
    workspace, layout = _extracted(tmp_path)
    made = layout.record_index.read_bytes()

    _gex("index", workspace.root)

    assert layout.record_index.read_bytes() == made
    _built(workspace)
    _gex("curate", workspace.root)
    _gex("index", workspace.root)
    _gex("summary", workspace.root)


@pytest.mark.parametrize("planned", [None, "mark"], ids=["nothing", "marks only"])
def test_a_run_of_the_sync_that_moved_no_file_between_index_and_extraction_owes_nothing(
    tmp_path: Path, planned: str | None
) -> None:
    """The mirror is as the index's catalog left it: the build is whole."""
    workspace, sync = _a_sync_of_the_synthetic_workspace(tmp_path)
    _gex("index", workspace.root, "--new-location-assignments")
    _a_run(sync, "2026-12-02", planned)
    _gex("extract", workspace.root, "--workers", "1")

    _built(workspace)


def test_a_run_of_the_sync_that_fetched_a_file_between_index_and_extraction_is_refused(
    tmp_path: Path,
) -> None:
    """The record it fetched has a folder, and no row of the index."""
    workspace, sync = _a_sync_of_the_synthetic_workspace(tmp_path)
    _gex("index", workspace.root, "--new-location-assignments")
    _a_record_more(sync, "2026-12-02")

    assert _extraction_refused(workspace, "--only", "velocity") == (
        "Error: the record index was made from the catalog of another run of the "
        "sync than the one whose mirror the stage velocity read: run `gex index`, "
        "then `gex extract`"
    )


def test_an_extraction_from_an_index_without_its_statement_is_refused_at_its_start(
    tmp_path: Path,
) -> None:
    """As a workspace indexed by an earlier version is: the build would refuse it."""
    workspace, layout = _extracted(tmp_path)
    layout.statement("index").unlink()

    assert _extraction_refused(workspace, "--only", "spt") == (
        f"Error: there is no statement of what the record index at "
        f"{layout.record_index} was made from, in {layout.statement('index')}: it "
        "was made by an earlier version of gex, or `gex index` did not end, or the "
        "statement there is of another index (one copied in or restored); run "
        "`gex index`, then `gex extract`"
    )


def test_an_extraction_after_a_raster_changed_since_the_index_is_refused_at_its_start(
    tmp_path: Path,
) -> None:
    """The build would refuse its results; a file moved is the same file."""
    from tests.context.synthetic import write_raster

    workspace, _ = _extracted(tmp_path)
    inputs = workspace.root.parent / "inputs"
    kept = (inputs / "vs30.tif").read_bytes()
    write_raster(inputs / "vs30.tif", (999.0, 0.5))

    # The raster of two models is named once.
    assert _extraction_refused(workspace, "--only", "velocity") == (
        "Error: the raster of context.models.foster_2019_vs30 is not the file that "
        "`gex index` sampled for the record index (their SHA-256 differ): run "
        "`gex index`, then `gex extract`"
    )

    (inputs / "vs30.tif").unlink()
    (inputs / "moved.tif").write_bytes(kept)
    workspace.config_path.write_text(
        workspace.config_path.read_text(encoding="utf-8").replace(
            "vs30.tif", "moved.tif"
        ),
        encoding="utf-8",
    )
    _gex("extract", workspace.root, "--only", "velocity", "--workers", "1")


def _extraction_refused(workspace: Workspace, *options: str) -> str:
    """Run gex extract, which must be refused in one line with nothing changed.

    Returns
    -------
    str
        Its words.
    """
    from typer.testing import CliRunner

    from geotech_extract.cli import app

    before = _under(workspace.root)
    result = CliRunner().invoke(
        app, ["extract", str(workspace.root), "--workers", "1", *options]
    )
    assert result.exit_code == 1, result.output
    assert len(result.output.splitlines()) == 1, result.output
    assert _under(workspace.root) == before
    return result.output.strip()


def test_a_build_of_results_without_statements_is_told_what_to_run(
    tmp_path: Path,
) -> None:
    """As a workspace extracted by a version before statements is left."""
    workspace, layout = _extracted(tmp_path)
    folder = layout.statement("index").parent
    kept = {path.name: path.read_bytes() for path in folder.iterdir()}

    shutil.rmtree(folder)
    assert _refused(workspace) == (
        f"there is no statement of what the record index at {layout.record_index} "
        f"was made from, in {layout.statement('index')}: it was made by an earlier "
        "version of gex, or `gex index` did not end, or the statement there is of "
        "another index (one copied in or restored); run `gex index`, then "
        "`gex extract`"
    )

    folder.mkdir()
    (folder / "index.json").write_bytes(kept["index.json"])
    assert _refused(workspace) == (
        "there is no statement of what the results of the stages cpt, spt, "
        f"velocity, dilatometer were made from, in {folder}: the stage stopped "
        "before it ended, or was run by an earlier version of gex\n"
        "run `gex extract <workspace>`"
    )

    for name in ("velocity.json", "dilatometer.json"):
        (folder / name).write_bytes(kept[name])
    assert _refused(workspace) == (
        "there is no statement of what the results of the stages cpt, spt "
        f"were made from, in {folder}: the stage stopped before it ended, or was "
        "run by an earlier version of gex\n"
        "run `gex extract <workspace> --only cpt --only spt`"
    )

    for name in ("cpt.json", "spt.json"):
        (folder / name).write_bytes(kept[name])
    _built(workspace)


def test_a_workspace_extracted_with_the_two_cpt_kinds_is_told_to_extract_the_cpt_stage(
    tmp_path: Path,
) -> None:
    """It has the statements of the two kinds the CPT stage replaced and none of
    the stage: it is refused as after a stage that stopped. No step reads,
    renames or removes the two."""
    from geotech_extract import statements
    from geotech_extract.fileio import sha256_file

    workspace, layout = _extracted(tmp_path)
    folder = layout.statement("index").parent
    of_the_stage = json.loads(layout.statement("cpt").read_text(encoding="utf-8"))
    layout.statement("cpt").unlink()
    # As the version before the CPT stage wrote them.
    for name, stated in (
        ("cpt-traces.json", {**of_the_stage, "stage": "cpt-traces"}),
        (
            "cpt-supplemental.json",
            {
                **of_the_stage,
                "stage": "cpt-supplemental",
                "parameters": {},
                "cpt_sheets_sha256": sha256_file(layout.cpt_sheets),
            },
        ),
    ):
        statements.write(folder / name, stated)
    kept = {
        name: (folder / name).read_bytes()
        for name in ("cpt-traces.json", "cpt-supplemental.json")
    }

    assert _refused(workspace) == (
        "there is no statement of what the results of the stage cpt were made "
        f"from, in {folder}: the stage stopped before it ended, or was run by an "
        "earlier version of gex\n"
        "run `gex extract <workspace> --only cpt`"
    )

    _gex("extract", workspace.root, "--only", "cpt", "--workers", "1")
    _built(workspace)
    assert {name: (folder / name).read_bytes() for name in kept} == kept


def test_a_build_of_results_of_another_record_index_is_refused(
    tmp_path: Path,
) -> None:
    """The index was made again, of a catalog that changed, and nothing extracted."""
    workspace, layout = _extracted(tmp_path)
    catalog = workspace.root.parent / "inputs" / "catalog.csv.gz"
    rows = pd.read_csv(catalog)
    rows.loc[rows["Id"] == 5, "InvestigationId"] = "CPT 5, renamed"
    rows.to_csv(catalog, index=False)
    _gex("index", workspace.root)

    assert _refused(workspace) == (
        "the results of the stages cpt, spt, velocity, dilatometer were extracted "
        "from another record index than the one at "
        f"{layout.record_index} (it was made again since)\n"
        "run `gex extract <workspace>`"
    )

    _gex("extract", workspace.root, "--only", "velocity", "--workers", "1")
    assert "the stages cpt, spt, dilatometer were" in _refused(workspace)
    _gex("extract", workspace.root, "--workers", "1")
    _built(workspace)


def test_a_build_with_settings_changed_since_the_extraction_names_them_not_their_values(
    tmp_path: Path,
) -> None:
    """build_info.settings would state settings that the readings were not made with."""
    workspace, _ = _extracted(tmp_path)
    kept = workspace.config_path.read_text(encoding="utf-8")
    workspace.config_path.write_text(
        kept
        + "\n[parameters.velocity]\nmin_reading_spacing_m = 0.5\n"
        + "\n[parameters.cpt]\ntake_unlisted_column_name_combinations = true\n",
        encoding="utf-8",
    )

    words = _refused(workspace)

    assert words == (
        "the stage cpt was run with other settings than those of the "
        "configuration now (parameters.cpt.take_unlisted_column_name_combinations)"
        ": extract it again with these, or set them back\n"
        "the stage velocity was run with other settings than those of the "
        "configuration now (parameters.velocity.min_reading_spacing_m)"
        ": extract it again with these, or set them back\n"
        "run `gex extract <workspace> --only cpt --only velocity`"
    )
    assert "0.5" not in words
    assert "true" not in words.lower()

    workspace.config_path.write_text(kept, encoding="utf-8")
    _built(workspace)


def test_the_settings_changed_are_each_named_once_in_order_of_name() -> None:
    """A setting is named where its value differs, or where only one side has it."""
    from geotech_extract import statements

    stated = {"b": 1, "a": {"x": 1, "y": [1, 2]}, "gone": 3, "t": {"x": 1}}
    now = {"a": {"x": 2, "y": [1, 2], "new": 0}, "b": 1, "added": 4, "t": 5}

    assert statements.changed_settings(stated, now, "parameters") == [
        "parameters.a.new",
        "parameters.a.x",
        "parameters.added",
        "parameters.gone",
        "parameters.t",
    ]
    assert statements.changed_settings(stated, stated, "parameters") == []


def test_a_build_with_a_raster_other_than_the_one_the_index_sampled_is_refused(
    tmp_path: Path,
) -> None:
    """The site context would name a file whose values it does not hold."""
    from tests.context.synthetic import write_raster

    workspace, _ = _extracted(tmp_path)
    inputs = workspace.root.parent / "inputs"
    kept = (inputs / "vs30.tif").read_bytes()
    write_raster(inputs / "vs30.tif", (999.0, 0.5))

    # The raster gives two models, and is named once.
    assert _refused(workspace) == (
        "the raster of context.models.foster_2019_vs30 is not the file that "
        "`gex index` sampled for the record index (their SHA-256 differ): run "
        "`gex index`, then `gex extract`"
    )

    # The file sampled, moved: it is the one by its hash.
    (inputs / "vs30.tif").unlink()
    (inputs / "moved.tif").write_bytes(kept)
    workspace.config_path.write_text(
        workspace.config_path.read_text(encoding="utf-8").replace(
            "vs30.tif", "moved.tif"
        ),
        encoding="utf-8",
    )
    _built(workspace)


def test_stages_that_read_different_states_of_the_source_are_refused(
    workspace: Workspace,
) -> None:
    """A run of the sync ended between them, or between the index and them."""
    from geotech_extract import statements

    layout = _with_the_results_in_place(workspace)
    run = {
        "run_id": 2,
        "kind": "run",
        "started_at": "2026-12-03T00:00:00Z",
        "ended_at": "2026-12-03T01:00:00Z",
    }
    for kind in pipeline.EXTRACT_KINDS:
        stated = json.loads(layout.statement(kind).read_text())
        stated["source"] = [
            {
                "sync": "/a sync",
                "last_run": run
                if kind in ("spt", "velocity")
                else {**run, "run_id": 1},
            }
        ]
        statements.write(layout.statement(kind), stated)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)
    assert str(raised.value) == (
        "the results of the stages cpt, spt, velocity, dilatometer were extracted "
        "from different states of the source files (a run of the sync ended "
        "between them): run `gex extract <workspace>`"
    )

    for kind in pipeline.EXTRACT_KINDS:
        stated = json.loads(layout.statement(kind).read_text())
        stated["source"] = [{"sync": "/a sync", "last_run": run}]
        statements.write(layout.statement(kind), stated)
    stated = json.loads(layout.statement("index").read_text())
    stated["source"] = [{"sync": "/a sync", "last_run": {**run, "run_id": 1}}]
    statements.write(layout.statement("index"), stated)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)
    assert str(raised.value) == (
        "the record index was made from the catalog of another run of the sync "
        "than the one whose mirror the stages cpt, spt, velocity, dilatometer "
        "read: run `gex index`, then `gex extract`"
    )
    assert not layout.as_extracted_db.exists()
    assert not (workspace.root / "state").exists()


def _restate(layout: Layout, sources: Mapping[str, list]) -> None:
    """Make the statements of steps say that they read these sources."""
    from geotech_extract import statements

    for stage, source in sources.items():
        stated = json.loads(layout.statement(stage).read_text(encoding="utf-8"))
        stated["source"] = source
        statements.write(layout.statement(stage), stated)


_RUN = {
    "run_id": 1,
    "kind": "run",
    "started_at": "2026-12-01T00:00:00Z",
    "ended_at": "2026-12-01T01:00:00Z",
}
"""A run of a made-up sync that moved files of its mirror."""


@pytest.mark.parametrize(
    "stages",
    [
        pytest.param({"sync": "/the sync, moved", "last_run": _RUN}, id="moved"),
        pytest.param(
            {"sync": "/the sync, moved", "last_run": {**_RUN, "run_id": 2}},
            id="moved, and a run between",
        ),
        pytest.param({"sync": "/another sync", "last_run": _RUN}, id="another sync"),
    ],
)
def test_stages_of_a_sync_that_the_index_does_not_name_are_refused(
    workspace: Workspace, stages: dict
) -> None:
    """The sync was moved, or source.root names another, since the index was made.

    Its catalog is not known to be the one of the mirror the stages read.
    """
    layout = _with_the_results_in_place(workspace)
    _restate(
        layout,
        {
            "index": [{"sync": "/the sync", "last_run": _RUN}],
            **{kind: [stages] for kind in pipeline.EXTRACT_KINDS},
        },
    )

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value) == (
        "the record index was made from the catalog of another sync than the one "
        "whose mirror the stages cpt, spt, velocity, dilatometer read, or the sync "
        "was moved since: run `gex index`, then `gex extract`"
    )
    assert not layout.as_extracted_db.exists()
    assert not (workspace.root / "state").exists()


@pytest.mark.parametrize(
    "others",
    [
        pytest.param([{"sync": "/the sync, moved", "last_run": _RUN}], id="moved"),
        pytest.param([], id="a plain folder"),
    ],
)
def test_stages_that_read_the_files_of_different_syncs_are_refused_for_that(
    workspace: Workspace, others: list
) -> None:
    """No run ended between them: the words do not say one did."""
    layout = _with_the_results_in_place(workspace)
    _restate(
        layout,
        {
            "cpt": [{"sync": "/the sync", "last_run": _RUN}],
            "spt": others,
            "velocity": others,
            "dilatometer": others,
        },
    )

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value) == (
        "the results of the stages cpt, spt, velocity, dilatometer were extracted "
        "from the files of different syncs, or of a sync that was moved between "
        "them: run `gex extract <workspace>`"
    )


def test_a_build_owed_for_two_reasons_names_the_one_command_that_cures_both(
    workspace: Workspace,
) -> None:
    """The first command named leads to a build, not to a second refusal."""
    import copy

    layout = _with_the_results_in_place(workspace)
    # The index made again, of another content, and one stage's statement gone.
    layout.record_index.write_bytes(b"nzgd_id\n1\n")
    _index_stated(layout)
    layout.statement("cpt").unlink()

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value) == (
        "there is no statement of what the results of the stage cpt "
        f"were made from, in {layout.statement('index').parent}: the stage stopped "
        "before it ended, or was run by an earlier version of gex\n"
        "the results of the stages spt, velocity, dilatometer were extracted from "
        f"another record index than the one at {layout.record_index} "
        "(it was made again since)\n"
        "run `gex extract <workspace>`"
    )

    # The CPT stage's statement gone, and a setting of the velocity changed.
    _state(layout)
    layout.statement("cpt").unlink()
    changed = copy.deepcopy(load_defaults()["parameters"])
    changed["velocity"]["min_reading_spacing_m"] = 0.5
    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, RunConfig("local", {}, changed, {}), first_build=True
        )

    assert str(raised.value) == (
        "there is no statement of what the results of the stage cpt were "
        f"made from, in {layout.statement('index').parent}: the stage stopped before "
        "it ended, or was run by an earlier version of gex\n"
        "the stage velocity was run with other settings than those of the "
        "configuration now (parameters.velocity.min_reading_spacing_m)"
        ": extract it again with these, or set them back\n"
        "run `gex extract <workspace> --only cpt --only velocity`"
    )
    assert "0.5" not in str(raised.value)


def test_a_build_owed_for_three_reasons_names_each_on_a_line_and_the_command_last(
    workspace: Workspace,
) -> None:
    """Each cause has a line, in their order; the one command is the last line."""
    import copy

    layout = _with_the_results_in_place(workspace)
    # The index made again, of another content; the CPT stage's statement
    # gone; and a setting of the velocity changed.
    layout.record_index.write_bytes(b"nzgd_id\n1\n")
    _index_stated(layout)
    layout.statement("cpt").unlink()
    changed = copy.deepcopy(load_defaults()["parameters"])
    changed["velocity"]["min_reading_spacing_m"] = 0.5

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, RunConfig("local", {}, changed, {}), first_build=True
        )

    assert str(raised.value) == (
        "there is no statement of what the results of the stage cpt "
        f"were made from, in {layout.statement('index').parent}: the stage stopped "
        "before it ended, or was run by an earlier version of gex\n"
        "the results of the stages spt, velocity, dilatometer were extracted from "
        f"another record index than the one at {layout.record_index} "
        "(it was made again since)\n"
        "the stage velocity was run with other settings than those of the "
        "configuration now (parameters.velocity.min_reading_spacing_m)"
        ": extract it again with these, or set them back\n"
        "run `gex extract <workspace>`"
    )
    assert not layout.as_extracted_db.exists()


def test_a_build_of_two_stages_with_other_settings_gives_a_line_for_each(
    workspace: Workspace,
) -> None:
    """Each stage has its own settings on its line; the one command names both."""
    import copy

    layout = _with_the_results_in_place(workspace)
    changed = copy.deepcopy(load_defaults()["parameters"])
    changed["velocity"]["min_reading_spacing_m"] = 0.5
    changed["cpt"]["take_unlisted_column_name_combinations"] = True

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, RunConfig("local", {}, changed, {}), first_build=True
        )

    assert str(raised.value) == (
        "the stage cpt was run with other settings than those of the "
        "configuration now (parameters.cpt.take_unlisted_column_name_combinations)"
        ": extract it again with these, or set them back\n"
        "the stage velocity was run with other settings than those of the "
        "configuration now (parameters.velocity.min_reading_spacing_m)"
        ": extract it again with these, or set them back\n"
        "run `gex extract <workspace> --only cpt --only velocity`"
    )
    assert not layout.as_extracted_db.exists()


@pytest.mark.parametrize("refused_by", ["its statements", "the place of its registry"])
def test_a_build_refused_by_a_check_takes_no_stamp(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, refused_by: str
) -> None:
    """The build's stamp is taken only once its results and its registry pass."""
    from geotech_extract import provenance

    layout = _with_the_results_in_place(workspace)
    stamped: list[str] = []
    monkeypatch.setattr(provenance, "stamp", lambda: stamped.append("stamp"))
    if refused_by == "its statements":
        layout.statement("cpt").unlink()
        with pytest.raises(PipelineError, match="there is no statement"):
            pipeline.build_databases(workspace, config(), first_build=True)
    else:
        with pytest.raises(ConfigError, match="which is a folder"):
            pipeline.build_databases(
                workspace, config({"id_registry": "results"}), first_build=True
            )

    assert stamped == []


def test_a_build_refused_by_its_statements_and_its_registry_names_its_statements(
    workspace: Workspace,
) -> None:
    """What the results owe is said first, before the place of the registry."""
    layout = _with_the_results_in_place(workspace)
    layout.statement("cpt").unlink()

    with pytest.raises(PipelineError, match="there is no statement"):
        pipeline.build_databases(
            workspace, config({"id_registry": "results"}), first_build=True
        )


@pytest.mark.parametrize(
    ("stage", "key", "value"),
    [
        ("spt", "source", "x"),
        ("spt", "source", [{"sync": 1, "last_run": None}]),
        ("spt", "source", [{"sync": "/a sync", "last_run": "x"}]),
        ("spt", "source", ["x"]),
        ("spt", "parameters", []),
        ("spt", "record_index_sha256", 5),
        ("spt", "git_commit", None),
        ("index", "rasters", None),
        ("index", "rasters", {"foster_2019_vs30": "x"}),
        ("index", "source", {}),
        ("index", "git_commit", 7),
    ],
)
def test_a_statement_of_values_of_the_wrong_kind_is_no_statement(
    workspace: Workspace, stage: str, key: str, value: object
) -> None:
    """A statement edited by hand is refused in words, not with a traceback."""
    from geotech_extract import statements

    layout = _with_the_results_in_place(workspace)
    stated = json.loads(layout.statement(stage).read_text(encoding="utf-8"))
    stated[key] = value
    statements.write(layout.statement(stage), stated)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value).startswith("there is no statement of what the ")
    assert f"{'record index' if stage == 'index' else 'stage ' + stage} " in str(
        raised.value
    )


@pytest.mark.parametrize(
    ("index", "stages", "building", "stamped"),
    [
        ("a" * 40, "a" * 40, "a" * 40, "a" * 40),
        ("a" * 40, "a" * 40, "b" * 40, f"{'b' * 40} (results not made by this commit)"),
        ("c" * 40, "a" * 40, "a" * 40, f"{'a' * 40} (results not made by this commit)"),
        (
            "a" * 40,
            "a" * 40,
            f"{'a' * 40} (uncommitted changes)",
            f"{'a' * 40} (uncommitted changes)",
        ),
        (
            f"{'a' * 40} (uncommitted changes)",
            f"{'a' * 40} (uncommitted changes)",
            f"{'a' * 40} (uncommitted changes)",
            f"{'a' * 40} (uncommitted changes; results not made by this commit)",
        ),
        ("unknown", "unknown", "unknown", "unknown"),
    ],
)
def test_a_build_of_results_made_by_other_code_is_built_and_says_so(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    index: str,
    stages: str,
    building: str,
    stamped: str,
) -> None:
    """A rebuild after a fix to one stage is so made: it must not claim a clean build."""
    from geotech_extract import provenance, statements

    layout = _with_the_results_in_place(workspace)
    for stage, commit in (
        ("index", index),
        *((k, stages) for k in pipeline.EXTRACT_KINDS),
    ):
        stated = json.loads(layout.statement(stage).read_text())
        stated["git_commit"] = commit
        statements.write(layout.statement(stage), stated)
    monkeypatch.setattr(provenance, "code_commit", lambda: building)
    given = []

    def assemble(
        database: Path,
        registry: Path,
        inputs: object,
        info: object,
        *args: object,
        **kwargs: object,
    ) -> None:
        given.append(info)
        raise InputError("stopped here")

    monkeypatch.setattr("geotech_extract.db.assemble.build", assemble)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config(), first_build=True)

    (info,) = given
    assert info.git_commit == stamped
    assert info.build_id.endswith(f"-{building[:7]}")


def test_the_data_dictionary_says_what_the_mark_of_results_of_other_code_means() -> (
    None
):
    from geotech_extract.db import shape

    (column,) = [
        column
        for column in shape.table("build_info").columns
        if column.name == "git_commit"
    ]
    assert "(results not made by this commit)" in column.description
    assert (
        "(uncommitted changes; results not made by this commit)" in column.description
    )
    assert "the second since its commit of 2026-12-04T21:50Z" in column.description
    assert "from commit" not in column.description
    assert "0.0.1.dev" not in column.description


def test_the_statement_of_another_index_is_refused_in_words_that_say_so(
    workspace: Workspace,
) -> None:
    """An index copied in or restored beside the statement of another."""
    layout = _with_the_results_in_place(workspace)
    layout.record_index.write_bytes(b"nzgd_id\n1\n")

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(), first_build=True)

    assert str(raised.value) == (
        f"there is no statement of what the record index at {layout.record_index} "
        f"was made from, in {layout.statement('index')}: it was made by an earlier "
        "version of gex, or `gex index` did not end, or the statement there is of "
        "another index (one copied in or restored); run `gex index`, then "
        "`gex extract`"
    )


# The registry of ids under the root is the source's, shared by every build:
# one build at a time holds it.


def _stop_the_build(
    monkeypatch: pytest.MonkeyPatch, lock: Path | None = None
) -> list[Path]:
    """Put in place of the assembly one that stops, and say what it was given.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        The patcher.
    lock : Path or None
        A lock that must be held exclusively while the assembly runs.

    Returns
    -------
    list of Path
        The registry each assembly was given, in order.
    """
    given: list[Path] = []

    def assemble(
        database: Path, registry: Path, *args: object, **kwargs: object
    ) -> None:
        given.append(registry)
        if lock is not None:
            with (
                pytest.raises(LockHeldError),
                locks.hold(lock, shared=True, holder="a reader"),
            ):
                pass
        raise InputError("stopped here")

    monkeypatch.setattr("geotech_extract.db.assemble.build", assemble)
    return given


def _a_registry(path: Path) -> None:
    """Make an empty registry of ids at a path, its folder too."""
    Registry(path).commit()


def _under(folder: Path) -> dict[Path, bytes | None]:
    """What a folder holds: each file with its bytes, each folder with None."""
    return {
        path: None if path.is_dir() else path.read_bytes()
        for path in sorted(folder.rglob("*"))
    }


GEX = "from geotech_extract.cli import run; run()"


def _gex_in_another_process(*arguments: object) -> subprocess.CompletedProcess[str]:
    """Run a gex command in a process of its own."""
    return subprocess.run(
        [sys.executable, "-c", GEX, *(str(argument) for argument in arguments)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def test_a_build_holds_the_registry_of_the_root_while_it_numbers(
    workspace: Workspace, root: tuple[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    setting, source = root
    _with_the_results_in_place(workspace)
    lock = source / "state" / "id_registry.lock"
    given = _stop_the_build(monkeypatch, lock)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config({"root": setting}), first_build=True)

    assert given == [source / "state" / "id_registry.db"]
    # Let go of when the build ends, here by a failure.
    with locks.hold(lock, shared=False, holder="after"):
        pass


def test_a_build_is_refused_while_another_holds_the_registry_of_the_root(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "root" / "local" / "state"
    registry = state / "id_registry.db"
    _a_registry(registry)
    kept = registry.read_bytes()
    rooted = config({"root": str(tmp_path / "root")})
    other = Workspace(tmp_path / "other")
    other.create()
    for each in (workspace, other):
        _with_the_results_in_place(each)
    refusals = []

    def assemble(*args: object, **kwargs: object) -> None:
        # A second build of the same source, while the first numbers.
        with pytest.raises(LockHeldError) as raised:
            pipeline.build_databases(other, rooted)
        refusals.append(str(raised.value))
        raise InputError("stopped here")

    monkeypatch.setattr("geotech_extract.db.assemble.build", assemble)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, rooted)

    [refusal] = refusals
    assert refusal.startswith(
        f"the lock {(state / 'id_registry.lock').resolve()} cannot be held "
        f"exclusively now: it is held by gex build-db {workspace.root} (process "
        f"{os.getpid()}, since "
    )
    assert "\n" not in refusal
    assert registry.read_bytes() == kept
    assert not Layout(other).as_extracted_db.exists()


def test_a_workspace_without_a_root_numbers_with_its_own_registry_under_its_lock(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As before there was a root, but for the lock: every registry has one."""
    _with_the_results_in_place(workspace)
    _a_registry(workspace.root / "state" / "id_registry.db")
    lock = workspace.root / "state" / "id_registry.lock"
    given = _stop_the_build(monkeypatch, lock)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config())

    assert given == [workspace.root / "state" / "id_registry.db"]
    assert sorted(path.name for path in tmp_path.rglob("*lock*")) == [
        "id_registry.lock",
        "id_registry.lock.holders",
    ]


def test_the_workspace_s_own_registry_named_beside_a_root_is_locked_in_its_state(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_the_results_in_place(workspace)
    _a_registry(workspace.root / "state" / "id_registry.db")
    (tmp_path / "root" / "local" / "mirror").mkdir(parents=True)
    given = _stop_the_build(monkeypatch, workspace.root / "state" / "id_registry.lock")
    named = config(
        {"root": str(tmp_path / "root"), "id_registry": "state/id_registry.db"}
    )

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, named)

    assert given == [workspace.root / "state" / "id_registry.db"]
    assert not (tmp_path / "root" / "local" / "state").exists()


def test_the_registry_of_the_root_named_by_another_path_is_locked(
    workspace: Workspace,
    root: tuple[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setting, source = root
    _with_the_results_in_place(workspace)
    link = tmp_path / "link to the source"
    link.symlink_to(source)
    given = _stop_the_build(monkeypatch, source / "state" / "id_registry.lock")

    for named in (
        str(source / "mirror" / ".." / "state" / "id_registry.db"),
        str(link / "state" / "id_registry.db"),
    ):
        with pytest.raises(PipelineError, match="stopped here"):
            pipeline.build_databases(
                workspace,
                config({"root": setting, "id_registry": named}),
                first_build=True,
            )

    assert given == [
        source / "mirror" / ".." / "state" / "id_registry.db",
        link / "state" / "id_registry.db",
    ]


@pytest.mark.parametrize("spelling", ["through a link", "through .."])
def test_the_workspace_s_own_registry_has_one_lock_however_it_is_spelled(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    spelling: str,
) -> None:
    _with_the_results_in_place(workspace)
    _a_registry(workspace.root / "state" / "id_registry.db")
    if spelling == "through a link":
        (tmp_path / "link to the workspace").symlink_to(workspace.root)
        spelled = Workspace(tmp_path / "link to the workspace")
    else:
        spelled = Workspace(workspace.root / ".." / workspace.root.name)
    given = _stop_the_build(monkeypatch, workspace.root / "state" / "id_registry.lock")

    for options in (
        {},
        {"id_registry": str(workspace.root / "state" / "id_registry.db")},
    ):
        with pytest.raises(PipelineError, match="stopped here"):
            pipeline.build_databases(spelled, config(options))

    assert len(given) == 2
    assert [path.name for path in tmp_path.rglob("*.lock")] == ["id_registry.lock"]


def test_the_lock_of_the_root_s_registry_is_the_one_beside_it(
    workspace: Workspace, root: tuple[str, Path], tmp_path: Path
) -> None:
    """Reached through the root or named, the registry has one lock."""
    setting, source = root
    rooted = config({"root": setting})
    layout = source_layout(workspace, rooted)

    assert registry_place.registry_lock(
        source_places.id_registry(workspace, rooted)
    ) == (layout.id_registry_lock.resolve())
    named = config({"id_registry": str(source / "state" / "id_registry.db")})
    assert registry_place.registry_lock(
        source_places.id_registry(workspace, named)
    ) == (layout.id_registry_lock.resolve())
    assert registry_place.registry_lock(tmp_path / "shared" / "ids.db") == (
        tmp_path.resolve() / "shared" / "ids.lock"
    )


def test_the_lock_of_a_registry_however_it_is_reached_is_one(
    workspace: Workspace, spelled_root: tuple[str, Path], tmp_path: Path
) -> None:
    """Through a root spelled another way, or a link to the registry's file."""
    setting, source = spelled_root
    lock = (source / "state" / "id_registry.lock").resolve()
    _a_registry(source / "state" / "id_registry.db")
    link = tmp_path / "link to the registry.db"
    link.symlink_to(source / "state" / "id_registry.db")

    rooted = config({"root": setting})
    assert (
        registry_place.registry_lock(source_places.id_registry(workspace, rooted))
        == lock
    )
    assert registry_place.registry_lock(link) == lock


@pytest.mark.parametrize("first_build", [False, True])
def test_a_build_with_the_workspace_s_own_registry_named_is_not_held_off(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, first_build: bool
) -> None:
    """Named by another spelling, the registry in use is the workspace's own."""
    _with_the_results_in_place(workspace)
    _a_registry(workspace.root / "state" / "id_registry.db")
    given = _stop_the_build(monkeypatch)
    named = config({"id_registry": "state/../state/id_registry.db"})
    spelled = workspace.root / "state" / ".." / "state" / "id_registry.db"

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, named, first_build=first_build)

    if first_build:
        assert str(raised.value).startswith(
            f"a registry of ids is at {spelled}: this is not the first build."
        )
        assert given == []
    else:
        assert str(raised.value) == "the databases were not built: stopped here"
        assert given == [spelled]


def test_a_registry_named_outside_the_workspace_is_locked_beside_it(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_the_results_in_place(workspace)
    lock = tmp_path / "shared" / "ids.lock"
    given = _stop_the_build(monkeypatch, lock)
    named = config({"id_registry": str(tmp_path / "shared" / "ids.db")})

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, named, first_build=True)

    assert given == [tmp_path / "shared" / "ids.db"]
    with locks.hold(lock, shared=False, holder="after"):
        pass


@pytest.mark.parametrize("first", ["with a root", "naming the registry"])
def test_two_workspaces_that_share_a_registry_refuse_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """One reaches the registry through its root, the other names it."""
    registry = tmp_path / "root" / "local" / "state" / "id_registry.db"
    _refuse_each_other(
        tmp_path,
        monkeypatch,
        registry,
        {
            "with a root": f"root = {json.dumps(str(tmp_path / 'root'))}",
            "naming the registry": f"id_registry = {json.dumps(str(registry))}",
        },
        first,
    )


@pytest.mark.parametrize("first", ["its own", "naming it"])
def test_a_workspace_s_own_registry_named_by_another_is_held_from_both_sides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """One keeps the registry in its own state/, the other names it there."""
    registry = tmp_path / "its own" / "state" / "id_registry.db"
    _refuse_each_other(
        tmp_path,
        monkeypatch,
        registry,
        {"its own": "", "naming it": f"id_registry = {json.dumps(str(registry))}"},
        first,
    )


def _refuse_each_other(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    registry: Path,
    lines: dict[str, str],
    first: str,
) -> None:
    """Build in two workspaces of one registry at once: the second is refused.

    The first builds in this process; the second, run in a process of its
    own while the first numbers, is refused in one line naming the first.

    Parameters
    ----------
    tmp_path : Path
        The folder of the test; each workspace is made in it under its name.
    monkeypatch : pytest.MonkeyPatch
        The patcher.
    registry : Path
        The registry the two share; it is made.
    lines : dict of str to str
        The line of ``[source]`` of each workspace, by its name.
    first : str
        The name of the workspace that builds first.
    """
    _a_registry(registry)
    kept = registry.read_bytes()
    workspaces = {}
    for name, line in lines.items():
        each = Workspace(tmp_path / name)
        each.create()
        each.config_path.write_text(f'[source]\nname = "local"\n{line}\n')
        _with_the_results_in_place(each)
        workspaces[name] = each
    [second] = [name for name in workspaces if name != first]
    seen = []

    def assemble(*args: object, **kwargs: object) -> None:
        seen.append(_gex_in_another_process("build-db", workspaces[second].root))
        raise InputError("stopped here")

    monkeypatch.setattr("geotech_extract.db.assemble.build", assemble)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(
            workspaces[first], load_config(workspaces[first].config_path)
        )

    [done] = seen
    assert done.returncode == 1, done.stderr
    [line] = done.stderr.splitlines()
    assert line.startswith(
        f"Error: the lock {(registry.parent / 'id_registry.lock').resolve()} cannot "
        f"be held exclusively now: it is held by gex build-db "
        f"{workspaces[first].root} (process {os.getpid()}, since "
    )
    assert registry.read_bytes() == kept
    assert not Layout(workspaces[second]).as_extracted_db.exists()


# No build passes the registry of the workspace by for another one.

IN_USE = {
    "the root's": ({"root": "root"}, "root/local/state/id_registry.db"),
    "named relative": ({"id_registry": "../shared/ids.db"}, "shared/ids.db"),
    "named relative, beside a root": (
        {"root": "root", "id_registry": "../shared/ids.db"},
        "shared/ids.db",
    ),
    "named absolute": ({"id_registry": "shared/ids.db"}, "shared/ids.db"),
    "named absolute, beside a root": (
        {"root": "root", "id_registry": "shared/ids.db"},
        "shared/ids.db",
    ),
}


@pytest.mark.parametrize("as_extracted", [False, True])
@pytest.mark.parametrize("first_build", [False, True])
@pytest.mark.parametrize("there", [False, True])
@pytest.mark.parametrize("in_use", list(IN_USE))
def test_no_build_passes_by_the_registry_of_the_workspace(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    in_use: str,
    there: bool,
    first_build: bool,
    as_extracted: bool,
) -> None:
    """With another registry at the place in use or none, with the flag or not.

    The five ways of `IN_USE` to name the registry in use: by `root`, or by
    `id_registry`, relative or absolute, beside a `root` or not. Each is
    refused alike. A setting of `IN_USE` that begins with `..` is
    given as it is (taken from the workspace); every other is made absolute
    under ``tmp_path``.
    """
    layout = _with_the_results_in_place(workspace)
    (tmp_path / "root").mkdir()
    settings, place = IN_USE[in_use]
    options = {
        key: value
        if key == "id_registry" and value.startswith("..")
        else str(tmp_path / value)
        for key, value in settings.items()
    }
    registry = tmp_path / place
    own = workspace.root / "state" / "id_registry.db"
    _a_registry(own)
    if there:
        Registry(registry).commit()
    if as_extracted:
        layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
        layout.as_extracted_db.write_bytes(b"")
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config(options), first_build=first_build)

    in_words = source_places.id_registry(workspace, config(options))
    assert in_words.resolve() == registry.resolve()
    assert str(raised.value) == (
        f"a registry of ids is at {own}, in this workspace, but its builds now "
        f"number with the registry at {in_words}: move the workspace's registry "
        "there if none is there and its ids are to go on, or out of the "
        "workspace's state/ if the one there is the one to number with"
    )
    assert given == []
    assert _under(tmp_path) == before


def test_a_database_without_a_registry_is_refused_with_what_to_do_in_its_order(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First to stop and ask, then how the registry is made again: no Python name."""
    layout = _with_the_results_in_place(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    layout.as_extracted_db.write_bytes(b"")
    place = tmp_path / "ids.db"
    _stop_the_build(monkeypatch)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(workspace, config({"id_registry": str(place)}))

    assert str(raised.value) == (
        f"a database is at {layout.as_extracted_db} and no registry of ids at "
        f"{place}: a build would number every reading afresh. Stop, and tell the "
        "person who looks after the data: the registry is lost, or the "
        "configuration names the wrong place (read The registry of ids is "
        "missing, in docs/tasks/run-a-sync-and-a-build.md). The registry is made "
        "again from the as-extracted database of the last build made with it, "
        "which is this one unless a build in another workspace came after it: "
        "`gex restore-registry <workspace>`."
    )


# A build refused before it numbers makes nothing, its lock among it.


@pytest.mark.parametrize("database", [False, True])
@pytest.mark.parametrize("named", ["a misspelt folder", "the root's"])
def test_a_build_refused_for_want_of_a_registry_makes_nothing(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    named: str,
    database: bool,
) -> None:
    layout = _with_the_results_in_place(workspace)
    (tmp_path / "root").mkdir()
    if named == "a misspelt folder":
        options = {"id_registry": "registy/ids.db"}
        place = workspace.root / "registy" / "ids.db"
    else:
        options = {"root": str(tmp_path / "root")}
        place = tmp_path / "root" / "local" / "state" / "id_registry.db"
    if database:
        layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
        layout.as_extracted_db.write_bytes(b"")
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)

    for first_build in (False, True) if database else (False,):
        with pytest.raises(PipelineError) as raised:
            pipeline.build_databases(
                workspace, config(options), first_build=first_build
            )
        words = "a database is at" if database else f"no registry of ids is at {place}"
        assert str(raised.value).startswith(words)
        assert given == []
        assert _under(tmp_path) == before

    if not database:
        # Asked to begin the registry, the build makes its folder and lock.
        with pytest.raises(PipelineError, match="stopped here"):
            pipeline.build_databases(workspace, config(options), first_build=True)
        assert given == [place]
        assert registry_place.registry_lock(place).is_file()


def test_a_first_build_refused_for_a_registry_there_makes_nothing(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_the_results_in_place(workspace)
    place = tmp_path / "shared" / "ids.db"
    _a_registry(place)
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, config({"id_registry": str(place)}), first_build=True
        )

    # Neither the first build nor a registry made again is a remedy of it.
    assert str(raised.value) == (
        f"a registry of ids is at {place}: this is not the first build."
    )
    assert given == []
    assert _under(tmp_path) == before


@pytest.mark.parametrize("step", ["build-db", "build-db --first-build", "restore"])
def test_a_registry_being_begun_is_left_to_its_lock(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    """A file of 0 bytes is a registry in the first instant of its making."""
    layout = _with_the_results_in_place(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    layout.as_extracted_db.write_bytes(b"")
    place = tmp_path / "shared" / "ids.db"
    place.parent.mkdir()
    place.write_bytes(b"")
    named = config({"id_registry": str(place)})
    given = _stop_the_build(monkeypatch)
    restored = []
    monkeypatch.setattr(Registry, "restore", lambda *args: restored.append(args))

    def run() -> None:
        if step == "restore":
            pipeline.restore_registry(workspace, named)
        else:
            pipeline.build_databases(
                workspace, named, first_build=step.endswith("first-build")
            )

    with (
        locks.hold(
            registry_place.registry_lock(place),
            shared=False,
            holder="gex build-db beginning",
        ),
        pytest.raises(LockHeldError, match="gex build-db beginning"),
    ):
        run()
    # Once the lock is had, it is judged as it is: no registry.
    with pytest.raises(ConfigError) as raised:
        run()

    assert str(raised.value) == (
        f"source.id_registry names {place}, which is not a registry of ids"
    )
    assert (given, restored) == ([], [])
    assert place.read_bytes() == b""


def test_a_registry_busy_with_a_write_is_let_through_to_its_lock_at_once(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The look before the lock does not wait out the writer, nor judge it."""
    _with_the_results_in_place(workspace)
    place = tmp_path / "shared" / "ids.db"
    _a_registry(place)
    given = _stop_the_build(monkeypatch)
    writer = sqlite3.connect(place, isolation_level=None, timeout=0)
    try:
        writer.execute("BEGIN EXCLUSIVE")
        began = time.monotonic()
        with pytest.raises(PipelineError, match="stopped here"):
            pipeline.build_databases(workspace, config({"id_registry": str(place)}))
        took = time.monotonic() - began
    finally:
        writer.rollback()
        writer.close()

    assert given == [place]
    assert took < 2


HOT_JOURNAL = """
import os
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("PRAGMA cache_size = 1")
connection.execute("BEGIN")
connection.execute("UPDATE filler SET x = x || 'y'")
os._exit(0)
"""


def test_the_look_before_the_lock_leaves_a_journal_to_roll_back_as_it_is(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writer that died in its write left a journal: only the build rolls it back."""
    _with_the_results_in_place(workspace)
    place = tmp_path / "shared" / "ids.db"
    _a_registry(place)
    with contextlib.closing(sqlite3.connect(place)) as connection:
        connection.execute("create table filler (x)")
        connection.executemany(
            "insert into filler values (?)", [(b"x" * 200,) for _ in range(2000)]
        )
        connection.commit()
    subprocess.run([sys.executable, "-c", HOT_JOURNAL, str(place)], check=True)
    assert place.with_name("ids.db-journal").is_file()
    before = _under(tmp_path)
    given = _stop_the_build(monkeypatch)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config({"id_registry": str(place)}))

    assert given == [place]
    after = _under(tmp_path)
    assert {path: after[path] for path in before} == before


# A place of the registry that holds something else than a registry.


def _not_a_registry(
    case: str, workspace: Workspace, tmp_path: Path
) -> tuple[dict[str, str], str]:
    """Make a place of the registry that holds no registry.

    Returns
    -------
    tuple of dict and str
        The settings of ``[source]``, and the words of the refusal.
    """
    (tmp_path / "root").mkdir(exist_ok=True)
    named = "source.id_registry names"
    if case == "a folder named":
        return {"id_registry": "results"}, (
            f"{named} {workspace.root / 'results'}, which is a folder, not a "
            "registry of ids"
        )
    if case == "a text file named":
        (workspace.root / "notes.txt").write_text("not a registry")
        return {"id_registry": "notes.txt"}, (
            f"{named} {workspace.root / 'notes.txt'}, which is not a registry of ids"
        )
    if case == "a database of another kind named":
        with contextlib.closing(sqlite3.connect(workspace.root / "other.db")) as other:
            other.execute("create table other (x)")
        return {"id_registry": "other.db"}, (
            f"{named} {workspace.root / 'other.db'}, which is not a registry of ids"
        )
    if case == "a folder at the root's place":
        place = tmp_path / "root" / "local" / "state" / "id_registry.db"
        place.mkdir(parents=True)
        return {"root": str(tmp_path / "root")}, (
            f"source.root puts the registry of ids at {place}, which is a folder, "
            "not a registry of ids"
        )
    place = workspace.root / "state" / "id_registry.db"
    place.mkdir(parents=True)
    return {}, (
        f"the workspace keeps its registry of ids at {place}, which is a folder, "
        "not a registry of ids"
    )


NOT_REGISTRIES = [
    "a folder named",
    "a text file named",
    "a database of another kind named",
    "a folder at the root's place",
    "a folder at the workspace's place",
]


@pytest.mark.parametrize("first_build", [False, True])
@pytest.mark.parametrize("case", NOT_REGISTRIES)
def test_a_build_refuses_a_place_of_the_registry_that_holds_no_registry(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    first_build: bool,
) -> None:
    _with_the_results_in_place(workspace)
    options, words = _not_a_registry(case, workspace, tmp_path)
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)

    with pytest.raises(ConfigError) as raised:
        pipeline.build_databases(workspace, config(options), first_build=first_build)

    assert str(raised.value) == words
    assert given == []
    assert _under(tmp_path) == before


@pytest.mark.parametrize("case", NOT_REGISTRIES)
def test_a_restore_refuses_a_place_of_the_registry_that_holds_no_registry(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    layout.as_extracted_db.write_bytes(b"")
    options, words = _not_a_registry(case, workspace, tmp_path)
    restored = []
    monkeypatch.setattr(Registry, "restore", lambda *args: restored.append(args))
    before = _under(tmp_path)

    with pytest.raises(ConfigError) as raised:
        pipeline.restore_registry(workspace, config(options))

    assert str(raised.value) == words
    assert restored == []
    assert _under(tmp_path) == before


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
def test_a_lock_of_the_registry_that_cannot_be_made_stops_the_build_in_words(
    workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "root" / "local"
    source.mkdir(parents=True)
    _with_the_results_in_place(workspace)
    given = _stop_the_build(monkeypatch)
    source.chmod(0o555)
    try:
        with pytest.raises(PipelineError) as raised:
            pipeline.build_databases(
                workspace, config({"root": str(tmp_path / "root")}), first_build=True
            )
    finally:
        source.chmod(0o755)

    assert str(raised.value).startswith(
        "the lock of the registry of ids, "
        f"{(source / 'state' / 'id_registry.lock').resolve()}, cannot be held: "
    )
    assert "Permission denied" in str(raised.value)
    assert given == []


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
@pytest.mark.parametrize("first_build", [False, True])
@pytest.mark.parametrize(
    "cannot_write", ["the registry", "its folder", "its lock", "its lock's notes"]
)
def test_a_registry_this_account_cannot_write_stops_the_build_at_once_in_words(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cannot_write: str,
    first_build: bool,
) -> None:
    # As for a researcher whose root is the data folder of another account,
    # which they may read and not write.
    place = tmp_path / "root" / "local" / "state" / "id_registry.db"
    _a_registry(place)
    lock = registry_place.registry_lock(place)
    with locks.hold(lock, shared=False, holder="the owner's build"):
        pass
    notes = lock.with_name("id_registry.lock.holders")
    folder = place.parent.resolve()
    read_only, which = {
        "the registry": (place, "which this account cannot write"),
        "its folder": (folder, f"and this account cannot write its folder, {folder}"),
        "its lock": (lock, f"and this account cannot write its lock, {lock}"),
        "its lock's notes": (
            notes,
            f"and this account cannot write the folder of its lock's notes, {notes}",
        ),
    }[cannot_write]
    layout = _with_the_results_in_place(workspace)
    # What a killed build left stays: a refused build changes nothing.
    left = layout.as_extracted_db.with_name(f"as_extracted.db.{'1' * 16}.part")
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_bytes(b"left")
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)
    mode = read_only.stat().st_mode
    read_only.chmod(mode & ~0o222)
    try:
        with pytest.raises(PipelineError) as raised:
            pipeline.build_databases(
                workspace,
                config({"root": str(tmp_path / "root")}),
                first_build=first_build,
            )
    finally:
        read_only.chmod(mode)

    assert str(raised.value) == (
        f"source.root puts the registry of ids at {place}, {which}. gex build-db"
        " writes the registry and its lock. To build in a workspace of your own on"
        " the shared data, number with a copy of the registry: name a file of your"
        " workspace with id_registry in config.toml, and copy the registry there,"
        " as docs/tasks/a-workspace-of-your-own.md says. If this account runs the"
        " shared builds, it must own the registry: see the entry Permission denied"
        " under <root>/nzgd/state in docs/tasks/run-a-sync-and-a-build.md"
    )
    assert given == []
    assert _under(tmp_path) == before
    assert left.exists()


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
@pytest.mark.parametrize("command", ["gex build-db", "gex restore-registry"])
@pytest.mark.parametrize(
    "where",
    [
        "under source.root",
        "named outside the workspace",
        "the workspace's own",
        "named inside the workspace",
    ],
)
def test_a_registry_this_account_cannot_write_is_refused_in_words_that_fit_it(
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    command: str,
) -> None:
    # A copy is offered only for the shared registry, which a researcher may
    # read and not write: never for a workspace's own, nor to make one again.
    options, place, named, shared = {
        "under source.root": (
            {"root": str(tmp_path / "root")},
            tmp_path / "root" / "local" / "state" / "id_registry.db",
            "source.root puts the registry of ids at",
            True,
        ),
        "named outside the workspace": (
            {"id_registry": str(tmp_path / "elsewhere" / "id_registry.db")},
            tmp_path / "elsewhere" / "id_registry.db",
            "source.id_registry names",
            True,
        ),
        "the workspace's own": (
            {},
            workspace.root / "state" / "id_registry.db",
            "the workspace keeps its registry of ids at",
            False,
        ),
        "named inside the workspace": (
            {"id_registry": "registries/id_registry.db"},
            workspace.root / "registries" / "id_registry.db",
            "source.id_registry names",
            False,
        ),
    }[where]
    _a_registry(place)
    folder = place.parent.resolve()
    layout = _with_the_results_in_place(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    layout.as_extracted_db.write_bytes(b"")
    given = _stop_the_build(monkeypatch)
    before = _under(tmp_path)
    mode = folder.stat().st_mode
    folder.chmod(mode & ~0o222)
    try:
        with pytest.raises(PipelineError) as raised:
            if command == "gex build-db":
                pipeline.build_databases(workspace, config(options), first_build=False)
            else:
                pipeline.restore_registry(workspace, config(options))
    finally:
        folder.chmod(mode)

    first = (
        f"{named} {place}, and this account cannot write its folder, {folder}."
        f" {command} writes the registry and its lock"
    )
    copy = (
        ". To build in a workspace of your own on the shared data, number with a"
        " copy of the registry: name a file of your workspace with id_registry in"
        " config.toml, and copy the registry there, as"
        " docs/tasks/a-workspace-of-your-own.md says"
    )
    owner = (
        ". If this account runs the shared builds, it must own the registry: see"
        " the entry Permission denied under <root>/nzgd/state in"
        " docs/tasks/run-a-sync-and-a-build.md"
    )
    if not shared:
        expected = f"{first}: run it as the account that owns them"
    elif command == "gex build-db":
        expected = first + copy + owner
    else:
        expected = first + owner
    assert str(raised.value) == expected
    assert given == []
    assert _under(tmp_path) == before


def test_a_build_removes_what_a_killed_build_left_of_its_databases_and_nothing_else(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = _with_the_results_in_place(workspace)
    databases = layout.as_extracted_db.parent
    databases.mkdir(parents=True, exist_ok=True)
    # What a build killed outright leaves: each database under its temporary
    # name, and the journal of a database written so.
    left = [
        databases / f"as_extracted.db.{'1' * 16}.part",
        databases / f"as_extracted.db.{'1' * 16}.part-journal",
        databases / f"site_context.db.{'a' * 16}.part",
        databases / f"site_context.db.{'a' * 16}.part-journal",
    ]
    look_alikes = [
        databases / f"curated.db.{'2' * 16}.part",
        databases / f"as_extracted.db.{'3' * 15}.part",
        databases / f"as_extracted.db.{'x' * 16}.part",
        databases / f"site_context.db.{'4' * 16}.part.copy",
        databases / "as_extracted.db.part",
        # Upper-case hex, and the files of a database kept with a log: none
        # is a name that a build gives.
        databases / f"as_extracted.db.{'A' * 16}.part",
        databases / f"site_context.db.{'B' * 16}.part-journal",
        databases / f"as_extracted.db.{'6' * 16}.part-wal",
        databases / f"site_context.db.{'7' * 16}.part-shm",
    ]
    for path in left + look_alikes:
        path.write_bytes(b"left")
    folder = databases / f"site_context.db.{'5' * 16}.part"
    folder.mkdir()
    (folder / "inside").write_bytes(b"kept")
    given = _stop_the_build(monkeypatch)

    with pytest.raises(PipelineError, match="stopped here"):
        pipeline.build_databases(workspace, config(), first_build=True)

    assert len(given) == 1
    assert [path.name for path in left if path.exists()] == []
    assert [path.name for path in look_alikes if not path.exists()] == []
    assert (folder / "inside").read_bytes() == b"kept"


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


def _with_the_built_databases(
    built: SimpleNamespace, workspace: Workspace, *, site_context: bool = True
) -> Layout:
    """Copy the session's databases into a workspace of their own: none is written."""
    layout = Layout(workspace)
    layout.curated_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.curated, layout.curated_db)
    if site_context:
        shutil.copy(built.site_context, layout.site_context_db)
    return layout


def _query_of(database: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def _tests_of(database: Path) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(
            "select test_kind, count(*), sum(water_depth_origin = 'model')"
            " from vs30_input group by test_kind"
        ).fetchall()
    finally:
        connection.close()


def test_vs30_makes_the_file_beside_the_curated_database(
    built: SimpleNamespace,
    workspace: Workspace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    layout = _with_the_built_databases(built, workspace)
    assert layout.vs30_estimates_db == workspace.databases_dir / "vs30_estimates.db"
    given = (layout.curated_db, layout.site_context_db)
    before = {path: path.read_bytes() for path in given}
    connection = sqlite3.connect(built.curated)
    build_id, soundings, boreholes = connection.execute(
        "select build_id, (select count(*) from cpt),"
        " (select count(distinct borehole_id) from spt_test) from build_info"
    ).fetchone()
    connection.close()
    assert soundings and boreholes

    pipeline.vs30(workspace, config())

    connection = sqlite3.connect(layout.vs30_estimates_db)
    try:
        assert connection.execute(
            "select role, build_id from build_info"
        ).fetchall() == [("vs30 estimates", build_id)]
        settings = connection.execute("select settings from vs30_run").fetchone()[0]
    finally:
        connection.close()
    assert json.loads(settings) == load_defaults()["parameters"]["vs30"]
    tests = _tests_of(layout.vs30_estimates_db)
    assert [row[:2] for row in tests] == [("borehole", boreholes), ("cpt", soundings)]
    # A test without a level of its own takes the site context's model.
    assert any(row[2] for row in tests)
    # The curated database and the site context are as they were.
    assert {path: path.read_bytes() for path in given} == before
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "curated.db",
        "site_context.db",
        "vs30_estimates.db",
    ]
    said = capsys.readouterr().out.splitlines()
    ((estimated,),) = _query_of(
        layout.vs30_estimates_db,
        "select count(*) from vs30_estimate where outcome = 'estimated'",
    )
    # The rows of vs30_estimate are not all estimates: say what they are.
    assert said[-1] == (
        f"vs30_estimates.db: {soundings + boreholes} tests; "
        f"{21 * soundings + 6 * boreholes} rows of vs30_estimate, one for each "
        f"correlation and Vs30 method of each test, {estimated} of them with an "
        "estimate"
    )
    assert not any("site context" in line for line in said)


def test_vs30_with_no_limit_from_the_workspace_records_it_as_none_in_strict_json(
    built: SimpleNamespace, workspace: Workspace
) -> None:
    """`inf` in config.toml, as the step tells its user: JSON has no inf."""
    layout = _with_the_built_databases(built, workspace)
    workspace.config_path.write_text(
        '[source]\nname = "local"\n'
        "[parameters.vs30]\nmax_profile_start_m = inf\nmax_profile_gap_m = 8.0\n"
    )

    pipeline.vs30(workspace, load_config(workspace.config_path))

    connection = sqlite3.connect(layout.vs30_estimates_db)
    try:
        run_settings, start_m, gap_m = connection.execute(
            "select settings, max_profile_start_m, max_profile_gap_m from vs30_run"
        ).fetchone()
        (build_settings,) = connection.execute(
            "select settings from build_info"
        ).fetchone()
    finally:
        connection.close()

    def refused(constant: str) -> None:
        raise ValueError(f"{constant} is not JSON")

    for settings in (run_settings, build_settings):
        recorded = json.loads(settings, parse_constant=refused)
        assert recorded["max_profile_start_m"] is None
        assert recorded["max_profile_gap_m"] == 8.0
        assert recorded["max_n_value"] == 100.0
    assert (start_m, gap_m) == (None, 8.0)


def test_vs30_without_the_site_context_says_so_and_takes_no_model(
    built: SimpleNamespace,
    workspace: Workspace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    layout = _with_the_built_databases(built, workspace, site_context=False)

    pipeline.vs30(workspace, config())

    said = capsys.readouterr().out.splitlines()
    assert said[0] == (
        f"no site context at {layout.site_context_db}: no record has a modelled "
        "depth of the water"
    )
    assert [row[2] for row in _tests_of(layout.vs30_estimates_db)] == [0, 0]


def test_vs30_names_the_missing_curated_database(workspace: Workspace) -> None:
    layout = Layout(workspace)

    with pytest.raises(
        PipelineError, match="the curated database not found.*gex curate"
    ):
        pipeline.vs30(workspace, config())

    assert not layout.vs30_estimates_db.exists()


def test_vs30_says_what_is_wrong_with_the_curated_database(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    layout.curated_db.parent.mkdir(parents=True, exist_ok=True)
    layout.curated_db.write_bytes(b"")

    with pytest.raises(PipelineError, match="not a database made by gex"):
        pipeline.vs30(workspace, config())

    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "curated.db"
    ]


def test_vs30_checks_its_settings_first(workspace: Workspace) -> None:
    with pytest.raises(ConfigError, match=r"parameters\.vs30 must be a table"):
        pipeline.vs30(workspace, RunConfig("local", {}, {}, {}))


@pytest.fixture(scope="module")
def estimated(built: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The Vs30 estimates of the session's databases, made once by the step."""
    workspace = Workspace(tmp_path_factory.mktemp("estimated") / "ws")
    workspace.create()
    layout = _with_the_built_databases(built, workspace)
    pipeline.vs30(workspace, config())
    return layout.vs30_estimates_db


def _with_the_estimates(
    built: SimpleNamespace, workspace: Workspace, estimated: Path
) -> Layout:
    """Put the session's databases and their estimates into a workspace."""
    layout = _with_the_built_databases(built, workspace)
    shutil.copy(estimated, layout.vs30_estimates_db)
    return layout


def test_combine_with_vs30_writes_a_file_of_its_own_and_leaves_combined_alone(
    built: SimpleNamespace,
    workspace: Workspace,
    estimated: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    layout = _with_the_estimates(built, workspace, estimated)
    assert (
        layout.combined_with_vs30_db
        == workspace.databases_dir / "combined_with_vs30.db"
    )
    shutil.copy(built.combined, layout.combined_db)
    given = (
        layout.curated_db,
        layout.site_context_db,
        layout.vs30_estimates_db,
        layout.combined_db,
    )
    before = {path: path.read_bytes() for path in given}

    pipeline.combine(workspace, config(), with_vs30=True)

    connection = sqlite3.connect(layout.combined_with_vs30_db)
    try:
        assert connection.execute("select role from build_info").fetchall() == [
            ("combined with vs30 estimates",)
        ]
        tests = connection.execute(
            "select test_kind, count(*) from vs30_input group by 1"
        ).fetchall()
        rows = sum(
            connection.execute(f"select count(*) from {name}").fetchone()[0]
            for (name,) in connection.execute(
                "select name from sqlite_master where type = 'table' and name not in"
                " ('build_info', 'data_dictionary', 'vocabulary')"
            ).fetchall()
        )
    finally:
        connection.close()
    assert tests == [row[:2] for row in _tests_of(layout.vs30_estimates_db)]
    assert [kind for kind, _ in tests] == ["borehole", "cpt"]
    assert {path: path.read_bytes() for path in given} == before
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"combined_with_vs30.db: {rows} rows"
    )
    with pytest.raises(PipelineError, match="already there"):
        pipeline.combine(workspace, config(), with_vs30=True)


def test_combine_with_vs30_needs_the_estimates(
    built: SimpleNamespace, workspace: Workspace
) -> None:
    _with_the_built_databases(built, workspace)

    with pytest.raises(PipelineError, match="the Vs30 estimates not found.*`gex vs30`"):
        pipeline.combine(workspace, config(), with_vs30=True)

    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "curated.db",
        "site_context.db",
    ]


def test_combine_with_vs30_refuses_the_name_of_the_combined_file(
    built: SimpleNamespace, workspace: Workspace, estimated: Path, tmp_path: Path
) -> None:
    """A file with the estimates must not go out where the combined file does."""
    _with_the_estimates(built, workspace, estimated)
    elsewhere = tmp_path / "out" / "combined.db"

    for output in (workspace.databases_dir / "combined.db", elsewhere):
        with pytest.raises(PipelineError) as raised:
            pipeline.combine(workspace, config(), output=output, with_vs30=True)
        assert str(raised.value) == (
            f"{output} is named as the combined file without the Vs30 estimates, "
            "combined.db; a file with them must not go out under that name: give "
            "another with --output, or leave it out for combined_with_vs30.db"
        )

    assert not elsewhere.parent.exists()
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "curated.db",
        "site_context.db",
        "vs30_estimates.db",
    ]
    # Another name is taken.
    other = tmp_path / "out" / "with_vs30.db"
    pipeline.combine(workspace, config(), output=other, with_vs30=True)
    assert other.exists()


def test_combine_without_vs30_refuses_the_name_of_the_file_with_them(
    built: SimpleNamespace, workspace: Workspace, tmp_path: Path
) -> None:
    """A file without the estimates must not take the name of the file with them."""
    _with_the_built_databases(built, workspace)
    elsewhere = tmp_path / "out" / "combined_with_vs30.db"

    for output in (workspace.databases_dir / "combined_with_vs30.db", elsewhere):
        with pytest.raises(PipelineError) as raised:
            pipeline.combine(workspace, config(), output=output)
        assert str(raised.value) == (
            f"{output} is named as the combined file with the Vs30 estimates, "
            "combined_with_vs30.db; a file without them must not go out under "
            "that name: give another with --output, or leave it out for "
            "combined.db"
        )

    assert not elsewhere.parent.exists()
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "curated.db",
        "site_context.db",
    ]


@pytest.mark.parametrize(
    ("refusal", "restore", "first"),
    [
        ("RegistryError", None, False),
        ("RestorableRegistryError", "<workspace>", False),
        ("NoRegistryYetError", "<workspace of the last build>", True),
        ("RegistryDisagreesError", None, False),
    ],
)
def test_only_a_registry_that_a_command_can_mend_is_refused_with_the_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusal: str,
    restore: str | None,
    first: bool,
) -> None:
    """No command is named where the registry and the database disagree.

    The first build is named only where there is neither a registry nor a
    database: a registry behind its database is no first build. Making the
    registry again is named only where it is a remedy: not for "this is not
    the first build", nor for a refusal of the numbering itself. Where there
    is no database, it is made again in the workspace of the last build, not
    in this one; and the first build is named after it, last.
    """
    from geotech_extract.db import assemble
    from geotech_extract.db.registry import RegistryError

    workspace, _ = _extracted(tmp_path)
    kind = {
        "RegistryError": RegistryError,
        "RestorableRegistryError": getattr(
            assemble, "RestorableRegistryError", RegistryError
        ),
        "NoRegistryYetError": getattr(assemble, "NoRegistryYetError", RegistryError),
        "RegistryDisagreesError": assemble.RegistryDisagreesError,
    }[refusal]

    def refused(*arguments: object, **options: object) -> None:
        raise kind("the words of the assembly")

    monkeypatch.setattr(assemble, "build", refused)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace, load_config(workspace.config_path), first_build=True
        )

    words = str(raised.value)
    assert words.startswith("the words of the assembly")
    named = re.findall(r"`gex restore-registry ([^`]*)`", words)
    assert named == ([] if restore is None else [restore])
    assert ("--first-build" in words) is first
    if first:
        assert words.endswith("`gex build-db <workspace> --first-build`.")


@pytest.mark.parametrize("allowed", [False, True])
def test_a_build_lets_a_mass_retirement_through_only_where_asked_and_names_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, allowed: bool
) -> None:
    """The assembly is given no largest share where a mass retirement is allowed."""
    from geotech_extract.db import assemble

    workspace, _ = _extracted(tmp_path)
    given: list[object] = []

    def refused(*arguments: object, **options: object) -> None:
        given.append(options["most_retired_share"])
        raise assemble.MassRetirementError("the words of the assembly")

    monkeypatch.setattr(assemble, "build", refused)

    with pytest.raises(PipelineError) as raised:
        pipeline.build_databases(
            workspace,
            load_config(workspace.config_path),
            first_build=True,
            allow_mass_retirement=allowed,
        )

    assert given == [None if allowed else assemble.MOST_RETIRED_SHARE]
    assert str(raised.value) == (
        "the words of the assembly: `gex build-db <workspace> --allow-mass-retirement`."
    )


def test_restore_registry_makes_the_registry_of_the_as_extracted_database(
    built: SimpleNamespace, workspace: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = Layout(workspace)
    # A workspace with no build: the words lead to the workspace of the last
    # build, and away from gex build-db, which would begin no registry here.
    with pytest.raises(PipelineError) as raised:
        pipeline.restore_registry(workspace, config())
    assert str(raised.value) == (
        f"there is no as-extracted database at {layout.as_extracted_db} to make "
        "the registry from. Give the workspace of the last build made with this "
        "registry: `gex restore-registry <workspace of the last build>`. Do not "
        "run `gex build-db` here first (read The registry of ids is missing, in "
        "docs/tasks/run-a-sync-and-a-build.md)."
    )
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    capsys.readouterr()

    pipeline.restore_registry(workspace, config())

    registry = workspace.root / "state" / "id_registry.db"
    assert Registry(registry).standing(layout.as_extracted_db) == Standing(
        behind=[], ahead=[], disagreeing=[]
    )
    # The line says which build the registry was made from, and that the ids
    # of a later build are not in it.
    build_id = schema.read_build_info(layout.as_extracted_db).build_id
    ids = len(Registry(registry).rows())
    assert ids > 0
    assert capsys.readouterr().out == (
        f"{registry.resolve()}: made again from as_extracted.db, the database of "
        f"build {build_id}, with its {ids} ids. It lacks the ids of any later "
        "build made with this registry: if there was one, read The registry of "
        "ids is missing, in docs/tasks/run-a-sync-and-a-build.md.\n"
    )
    before = registry.read_bytes()
    # A registry is never written over, and nothing is asked of the reader
    # but to read the recipe, where gex build-db said that it is behind.
    with pytest.raises(PipelineError) as raised:
        pipeline.restore_registry(workspace, config())
    assert str(raised.value) == (
        f"a registry of ids is already at {registry}; a registry is never "
        "written over. If `gex build-db` said that it is behind the database, "
        "read that entry of docs/tasks/run-a-sync-and-a-build.md first; else "
        "there is nothing to make again"
    )
    assert registry.read_bytes() == before
    # Every registry is held by its lock, the workspace's own too.
    assert [path.name for path in workspace.root.rglob("*.lock")] == [
        "id_registry.lock"
    ]


def test_restore_registry_refuses_a_folder_at_the_place_of_the_database(
    workspace: Workspace,
) -> None:
    """A folder there gives the words of a workspace with no build, not a traceback."""
    layout = Layout(workspace)
    layout.as_extracted_db.mkdir(parents=True)

    with pytest.raises(PipelineError) as raised:
        pipeline.restore_registry(workspace, config())

    assert str(raised.value).startswith(
        f"there is no as-extracted database at {layout.as_extracted_db} to make "
        "the registry from."
    )
    assert not (workspace.root / "state" / "id_registry.db").exists()


def test_restore_registry_makes_the_registry_of_the_root_under_its_lock(
    built: SimpleNamespace,
    workspace: Workspace,
    root: tuple[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setting, source = root
    rooted = config({"root": setting})
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    registry = source / "state" / "id_registry.db"
    lock = source / "state" / "id_registry.lock"
    restore = Registry.restore
    restored = []

    def restoring(path: Path, database: Path) -> Registry:
        with (
            pytest.raises(LockHeldError),
            locks.hold(lock, shared=True, holder="a reader"),
        ):
            pass
        restored.append(path)
        return restore(path, database)

    monkeypatch.setattr(Registry, "restore", restoring)
    (source / "state").mkdir()

    with (
        locks.hold(lock, shared=False, holder="gex build-db elsewhere"),
        pytest.raises(LockHeldError, match="gex build-db elsewhere"),
    ):
        pipeline.restore_registry(workspace, rooted)
    assert not registry.exists()

    pipeline.restore_registry(workspace, rooted)

    assert restored == [registry]
    assert Registry(registry).standing(layout.as_extracted_db) == Standing(
        behind=[], ahead=[], disagreeing=[]
    )
    assert not (workspace.root / "state").exists()
    before = registry.read_bytes()
    # A registry is never written over, nor is one there looked at but under
    # the lock: a refusal while another holds it says so.
    with pytest.raises(PipelineError, match="already"):
        pipeline.restore_registry(workspace, rooted)
    with (
        locks.hold(lock, shared=False, holder="gex build-db elsewhere"),
        pytest.raises(LockHeldError, match="gex build-db elsewhere"),
    ):
        pipeline.restore_registry(workspace, rooted)
    assert registry.read_bytes() == before
    with locks.hold(lock, shared=False, holder="after"):
        pass


def test_restore_registry_looks_for_a_registry_under_its_lock(
    built: SimpleNamespace,
    workspace: Workspace,
    root: tuple[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registry another command made just before the lock was had is seen."""
    setting, source = root
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    registry = source / "state" / "id_registry.db"
    taking = locks.hold
    made = []

    @contextlib.contextmanager
    def made_meanwhile(path: Path, *, shared: bool, holder: str) -> Generator[None]:
        _a_registry(registry)
        made.append(registry.read_bytes())
        with taking(path, shared=shared, holder=holder):
            yield

    monkeypatch.setattr(registry_place, "hold", made_meanwhile)

    with pytest.raises(PipelineError, match="already"):
        pipeline.restore_registry(workspace, config({"root": setting}))

    assert [registry.read_bytes()] == made


def test_restore_registry_names_itself_to_a_build_it_holds_off(
    built: SimpleNamespace,
    workspace: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "root").mkdir()
    rooted = config({"root": str(tmp_path / "root")})
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    # A first build of another workspace of the source, which reaches the
    # lock: the registry is not there yet.
    other = Workspace(tmp_path / "other")
    other.create()
    _with_the_results_in_place(other)
    restore = Registry.restore
    refusals = []

    def restoring(path: Path, database: Path) -> Registry:
        with pytest.raises(LockHeldError) as raised:
            pipeline.build_databases(other, rooted, first_build=True)
        refusals.append(str(raised.value))
        return restore(path, database)

    monkeypatch.setattr(Registry, "restore", restoring)

    pipeline.restore_registry(workspace, rooted)

    [refusal] = refusals
    assert f"held by gex restore-registry {workspace.root} (process " in refusal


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


def test_curate_records_the_version_and_commit_and_reads_no_clock_of_its_own(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Curation records when it ran itself; the step only hands it the code."""
    from geotech_extract import provenance
    from geotech_extract.curate import run

    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    layout.as_extracted_db.write_bytes(b"")
    handed: list[tuple] = []

    def no_clock() -> str:
        raise AssertionError("the step read the clock")

    monkeypatch.setattr(provenance, "utc_now", no_clock)
    monkeypatch.setattr(provenance, "code_commit", lambda: "abc1234")
    monkeypatch.setattr(run, "curate", lambda *given: handed.append(given))

    pipeline.curate(workspace, config())

    [given] = handed
    assert given[-2:] == (geotech_extract.__version__, "abc1234")


def test_curate_checks_its_settings_first(workspace: Workspace) -> None:
    with pytest.raises(ConfigError, match=r"parameters\.curation must be a table"):
        pipeline.curate(workspace, RunConfig("local", {}, {}, {}))


def test_restore_registry_is_refused_while_the_workspace_s_own_is_passed_by(
    built: SimpleNamespace, workspace: Workspace, root: tuple[str, Path]
) -> None:
    # gex build-db has this guard too: a registry in the workspace that its
    # builds no longer number with is not passed by, here as there.
    setting, source = root
    rooted = config({"root": setting})
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    own = workspace.root / "state" / "id_registry.db"
    own.parent.mkdir(parents=True, exist_ok=True)
    Registry(own).commit()
    kept = own.read_bytes()

    with pytest.raises(PipelineError, match="in this workspace, but its builds now"):
        pipeline.restore_registry(workspace, rooted)

    assert own.read_bytes() == kept
    assert not (source / "state").exists()


def test_restore_registry_names_the_registry_by_its_full_path(
    built: SimpleNamespace,
    workspace: Workspace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    layout = Layout(workspace)
    layout.as_extracted_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built.as_extracted, layout.as_extracted_db)
    capsys.readouterr()

    pipeline.restore_registry(workspace, config())

    registry = (workspace.root / "state" / "id_registry.db").resolve()
    assert capsys.readouterr().out.startswith(
        f"{registry}: made again from {layout.as_extracted_db.name}, the database "
        "of build "
    )


def test_source_check_fails_before_extraction_if_the_index_is_unstated(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    layout.record_index.write_bytes(b"synthetic")
    with pytest.raises(PipelineError, match="no statement"):
        pipeline._check_extraction_source(layout, config(), ["spt"])


def test_the_record_of_a_build_takes_its_time_and_its_id_from_one_reading_of_the_clock(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from geotech_extract import provenance

    read: list[str] = []
    at = datetime(2026, 12, 13, 1, 2, 3, 123456, tzinfo=UTC)
    monkeypatch.setattr(provenance, "now", lambda: read.append("clock") or at)
    monkeypatch.setattr(provenance, "code_commit", lambda: "c" * 40)
    monkeypatch.setattr(provenance.secrets, "token_hex", lambda size: "a1b2c3d4")
    layout = Layout(workspace)
    layout.record_index.write_bytes(b"made up")

    info = pipeline._build_info(layout, config(), [])

    assert info.built_at == "2026-12-13T01:02:03Z"
    assert info.build_id == "2026-12-13T01:02:03Z-123456a1b2c3d4-ccccccc"
    assert read == ["clock"]


def test_two_builds_begun_at_one_instant_with_one_commit_have_two_build_ids(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Builds in two workspaces can begin in the same second: their databases must not pair."""
    from datetime import UTC, datetime

    from geotech_extract import provenance

    at = datetime(2026, 12, 13, 1, 2, 3, 123456, tzinfo=UTC)
    monkeypatch.setattr(provenance, "now", lambda: at)
    monkeypatch.setattr(provenance, "code_commit", lambda: "c" * 40)
    layout = Layout(workspace)
    layout.record_index.write_bytes(b"made up")

    first = pipeline._build_info(layout, config(), [])
    second = pipeline._build_info(layout, config(), [])

    assert first.built_at == second.built_at
    assert first.build_id != second.build_id
