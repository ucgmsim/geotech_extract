from pathlib import Path

import pandas as pd
import pytest

from tools.reference.run_pipeline import (
    STEPS,
    command_for,
    packages_from_freeze,
    steps_for,
)
from tools.reference.workspace import (
    drop_location_rows,
    is_new,
    link_sample_mirror,
    new_settings,
    old_config,
    run_paths,
    write_sample_index,
)

ORIGINAL = {
    "base_output_dir": "/somewhere/out",
    "subdirectories": {
        "cpt_trace": "a",
        "failed_cpt_trace": "b",
        "supplemental_values": "c",
    },
    "output_db_path": "/somewhere/out/release.db",
    "temp_spt_ags_db": "/somewhere/out/ags.db",
    "temp_spt_pdf_db": "/somewhere/out/pdf.db",
    "spt_ags_log_file_path": "/somewhere/out/log.csv",
    "spt_ags_extraction_warnings_dir": "/somewhere/out/warnings",
    "all_potential_cpt_supplemental_values_filename": "all_v1.csv",
    "cpt_supplemental_values_filename": "filtered_v1.csv",
    "nzgd_source_data_dir": "/somewhere/mirror",
    "westerhoff_2018_model_path": "/rasters/w.tif",
    "nlm_gwd_path": "/rasters/gwd.tif",
    "nlm_gw_std_path": "/rasters/std.tif",
    "foster_2019_vs30_model_path": "/rasters/vs30.tif",
    "district_shapefile_path": "/shapes/districts.shp",
    "suburbs_shapefile_path": "/shapes/suburbs.shp",
    "min_num_data_points_per_column": 3,
    "search_patterns": {"depth": {"substrings": ["depth"]}},
}
RUN_KEYS = {
    "base_output_dir",
    "subdirectories",
    "output_db_path",
    "temp_spt_ags_db",
    "temp_spt_pdf_db",
    "spt_ags_log_file_path",
    "spt_ags_extraction_warnings_dir",
    "all_potential_cpt_supplemental_values_filename",
    "cpt_supplemental_values_filename",
    "nzgd_source_data_dir",
}
EXTERNAL_DATA_KEYS = {
    "westerhoff_2018_model_path",
    "nlm_gwd_path",
    "nlm_gw_std_path",
    "foster_2019_vs30_model_path",
    "district_shapefile_path",
    "suburbs_shapefile_path",
}


def test_run_paths_layout(tmp_path: Path) -> None:
    paths = run_paths(tmp_path, "old-a", "sample")
    root = tmp_path / "runs" / "old-a" / "sample"
    assert paths.root == root
    assert paths.cpt_trace == root / "cpt_trace"
    assert paths.failed_cpt_trace == root / "failed_cpt_trace"
    assert paths.supplemental_values == root / "supplemental_values"
    assert paths.main_db == root / "main.db"
    assert paths.temp_spt_ags_db == root / "temp_spt_ags.db"
    assert paths.temp_spt_pdf_db == root / "temp_spt_pdf.db"
    assert paths.spt_ags_log == root / "spt_ags_log.csv"
    assert paths.spt_ags_warnings == root / "spt_ags_warnings"
    assert paths.index == root / "index.csv.gz"
    assert paths.location_sidecar == root / "location_sidecar.csv.gz"
    assert paths.logs == root / "logs"


@pytest.mark.parametrize(
    ("label", "mode"),
    [
        ("old-c", "sample"),
        ("new", "everything"),
        ("newer", "sample"),
        ("new-", "sample"),
    ],
)
def test_run_paths_rejects_unknown_label_or_mode(
    tmp_path: Path, label: str, mode: str
) -> None:
    with pytest.raises(ValueError, match=mode if label == "new" else label):
        run_paths(tmp_path, label, mode)


def test_a_suffixed_label_is_another_run_of_the_new_code(tmp_path: Path) -> None:
    assert is_new("new")
    assert is_new("new-cpt")
    assert not is_new("old-a")
    paths = run_paths(tmp_path, "new-cpt", "sample")
    assert paths.root == tmp_path / "runs" / "new-cpt" / "sample"


def test_old_config_replaces_only_run_settings(tmp_path: Path) -> None:
    paths = run_paths(tmp_path, "old-a", "sample")
    config = old_config(ORIGINAL, paths, tmp_path / "mirror")
    assert set(config) == set(ORIGINAL)
    for key in set(ORIGINAL) - RUN_KEYS:
        assert config[key] == ORIGINAL[key]
    assert config["base_output_dir"] == str(paths.root)
    assert config["subdirectories"] == {
        "cpt_trace": "cpt_trace",
        "failed_cpt_trace": "failed_cpt_trace",
        "supplemental_values": "supplemental_values",
    }
    assert config["output_db_path"] == str(paths.main_db)
    assert config["temp_spt_ags_db"] == str(paths.temp_spt_ags_db)
    assert config["temp_spt_pdf_db"] == str(paths.temp_spt_pdf_db)
    assert config["spt_ags_log_file_path"] == str(paths.spt_ags_log)
    assert config["spt_ags_extraction_warnings_dir"] == str(paths.spt_ags_warnings)
    assert (
        config["all_potential_cpt_supplemental_values_filename"]
        == "all_potential_cpt_supplemental_values.csv"
    )
    assert config["cpt_supplemental_values_filename"] == "cpt_supplemental_values.csv"
    assert config["nzgd_source_data_dir"] == str(tmp_path / "mirror")
    assert ORIGINAL["base_output_dir"] == "/somewhere/out"


def test_new_settings_has_the_run_settings_and_the_extra_paths(tmp_path: Path) -> None:
    paths = run_paths(tmp_path, "new", "sample")
    settings = new_settings(
        ORIGINAL, paths, tmp_path / "mirror", tmp_path / "catalog.csv.gz"
    )
    assert set(settings) == RUN_KEYS | EXTERNAL_DATA_KEYS | {
        "index_file_path",
        "location_sidecar_path",
        "investigation_catalog_path",
    }
    assert settings["index_file_path"] == str(paths.index)
    assert settings["location_sidecar_path"] == str(paths.location_sidecar)
    assert settings["investigation_catalog_path"] == str(tmp_path / "catalog.csv.gz")
    for key in EXTERNAL_DATA_KEYS:
        assert settings[key] == ORIGINAL[key]
    for key in RUN_KEYS:
        assert settings[key] == old_config(ORIGINAL, paths, tmp_path / "mirror")[key]


def test_link_sample_mirror_creates_links(tmp_path: Path) -> None:
    mirror = tmp_path / "mirror"
    for record_id in (1, 2, 3):
        (mirror / str(record_id)).mkdir(parents=True)
        (mirror / str(record_id) / "data.csv").write_text(str(record_id))
    out = tmp_path / "sample_mirror"
    assert link_sample_mirror(mirror, [1, 3], out) == 2
    assert sorted(path.name for path in out.iterdir()) == ["1", "3"]
    assert (out / "3").is_symlink()
    assert (out / "3" / "data.csv").read_text() == "3"


def test_link_sample_mirror_refuses_a_non_empty_target(tmp_path: Path) -> None:
    (tmp_path / "mirror" / "1").mkdir(parents=True)
    out = tmp_path / "sample_mirror"
    out.mkdir()
    (out / "stale").write_text("x")
    with pytest.raises(FileExistsError):
        link_sample_mirror(tmp_path / "mirror", [1], out)


def test_write_sample_index_keeps_only_sample_rows(tmp_path: Path) -> None:
    index = tmp_path / "index.csv.gz"
    pd.DataFrame({"nzgd_id": [1, 2, 3, 4], "Type": ["SCP", "RC", "SCP", "HA"]}).to_csv(
        index, index=False
    )
    out = tmp_path / "sample" / "index.csv.gz"
    assert write_sample_index(index, [2, 3, 99], out) == 2
    written = pd.read_csv(out)
    assert written["nzgd_id"].tolist() == [2, 3]
    assert written["Type"].tolist() == ["RC", "SCP"]


def test_steps_cover_each_mode() -> None:
    assert [step.name for step in steps_for("index")] == ["index"]
    assert [step.name for step in steps_for("full")] == ["cpt_traces"]
    assert [step.name for step in steps_for("sample")] == [
        "cpt_traces",
        "supplemental_search",
        "supplemental_filter",
        "create_db",
        "spt",
        "load_cpt",
        "load_spt",
        "load_metadata",
        "dedup",
        "summary",
    ]
    assert len(STEPS) == 11


def test_commands_use_the_right_module_for_old_and_new(tmp_path: Path) -> None:
    paths = run_paths(tmp_path, "new", "sample")
    python = Path("/env/bin/python")
    by_name = {step.name: step for step in STEPS}
    assert command_for(by_name["cpt_traces"], "old-a", python, paths) == [
        "/env/bin/python",
        "-m",
        "nzgd.scripts.extract.cpt.extract_cpt_trace_arrays",
    ]
    assert command_for(by_name["cpt_traces"], "new", python, paths) == [
        "/env/bin/python",
        "-m",
        "geotech_extract.legacy_scripts.extract_cpt_trace_arrays",
    ]
    assert command_for(by_name["cpt_traces"], "new-cpt", python, paths) == [
        "/env/bin/python",
        "-m",
        "geotech_extract.legacy_scripts.extract_cpt_trace_arrays",
    ]
    assert command_for(by_name["dedup"], "new", python, paths) == [
        "/env/bin/python",
        "-m",
        "geotech_extract.legacy_scripts.deduplicate",
        "--source",
        str(paths.main_db),
    ]


def test_drop_location_rows_removes_a_fixed_subset(tmp_path: Path) -> None:
    sidecar = tmp_path / "sidecar.csv.gz"
    pd.DataFrame({"nzgd_id": range(1, 2001), "region": "x"}).to_csv(
        sidecar, index=False
    )
    assert drop_location_rows(sidecar, modulus=400) == 5
    kept = pd.read_csv(sidecar)
    assert len(kept) == 1995
    assert not (kept["nzgd_id"] % 400 == 0).any()


def test_packages_from_freeze_drops_the_project_itself() -> None:
    text = (
        "numpy==2.3.3\n-e /somewhere/code/new\n"
        "geotech-extract @ file:///somewhere/code/new\npandas==2.3.2\n"
    )
    assert packages_from_freeze(text) == ["numpy==2.3.3", "pandas==2.3.2"]
