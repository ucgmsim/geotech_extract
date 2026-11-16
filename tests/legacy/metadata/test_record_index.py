"""Smoke tests for building the record index from files given explicitly."""

import runpy
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Polygon

from geotech_extract import constants
from geotech_extract.context import build, record_index
from geotech_extract.context.rasters import ModelRasters
from geotech_extract.context.record_index import build_record_index

_SQUARE = Polygon([(172.0, -44.0), (173.0, -44.0), (173.0, -43.0), (172.0, -43.0)])
_INSIDE = (-43.5, 172.5)
_OUTSIDE = (-41.0, 174.8)


def _write_raster(path: Path, values: tuple[float, ...]) -> None:
    """Write an EPSG:2193 raster that covers the country, one constant per band."""
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=160,
        width=110,
        count=len(values),
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(1_000_000.0, 6_300_000.0, 10_000.0, 10_000.0),
        nodata=-32767.0,
    ) as dataset:
        for band, value in enumerate(values, start=1):
            dataset.write(np.full((160, 110), value, dtype="float32"), band)


def _write_catalog(
    path: Path, rows: dict[int, tuple[float | None, float | None]]
) -> None:
    """Write an investigation catalog of ``{Id: (Latitude, Longitude)}``."""
    catalog = pd.DataFrame({"Id": list(rows)})
    for column in build.RAW_CATALOG_COLUMNS:
        if column != "nzgd_id":
            catalog[column] = None
    catalog["Type"] = "SCP"
    catalog["Remarks"] = "as first catalogued"
    catalog["Latitude"] = [latitude for latitude, _ in rows.values()]
    catalog["Longitude"] = [longitude for _, longitude in rows.values()]
    catalog.to_csv(path, index=False)


class Inputs:
    """The files of one synthetic index build, under one folder."""

    def __init__(self, root: Path) -> None:
        self.catalog = root / "catalog.csv.gz"
        self.assignments = root / "assignments.csv.gz"
        self.index = root / "results" / "index.csv.gz"
        self.districts = root / "districts.shp"
        self.suburbs = root / "suburbs.shp"
        self.rasters = ModelRasters(
            westerhoff_2018_gwl=root / "gwl.tif",
            nlm_2025_gwd=root / "gwd.tif",
            nlm_2025_gw_std=root / "gw_std.tif",
            foster_2019_vs30=root / "vs30.tif",
        )
        self.index.parent.mkdir()
        gpd.GeoDataFrame(
            {"name": ["Toy Land District"]}, geometry=[_SQUARE], crs="EPSG:4326"
        ).to_file(self.districts)
        gpd.GeoDataFrame(
            {
                "territoria": ["Toy City"],
                "major_na_2": ["Toytown"],
                "name_ascii": ["Toy Suburb"],
            },
            geometry=[_SQUARE],
            crs="EPSG:4326",
        ).to_file(self.suburbs)
        _write_raster(self.rasters.westerhoff_2018_gwl, (1.0,))
        _write_raster(self.rasters.nlm_2025_gwd, (2.0,))
        _write_raster(self.rasters.nlm_2025_gw_std, (3.0,))
        _write_raster(self.rasters.foster_2019_vs30, (400.0, 0.5))
        # Record 1 already has a location, assigned by hand.
        pd.DataFrame(
            {
                "nzgd_id": [1],
                "region": ["ManualRegion"],
                "district": ["ManualDistrict"],
                "city": ["ManualCity"],
                "suburb": ["ManualSuburb"],
            }
        ).to_csv(self.assignments, index=False)

    def build(self) -> int:
        return build_record_index(
            self.catalog,
            self.assignments,
            self.index,
            self.districts,
            self.suburbs,
            self.rasters,
        )


@pytest.fixture
def inputs(tmp_path: Path) -> Inputs:
    return Inputs(tmp_path)


def test_builds_the_index_and_extends_the_assignments(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(
        inputs.catalog, {1: _INSIDE, 2: _INSIDE, 3: (None, None), 4: _OUTSIDE}
    )

    assert inputs.build() == 0

    index = pd.read_csv(inputs.index).set_index("nzgd_id")
    assert ["nzgd_id", *index.columns] == build.INDEX_COLUMNS
    assert index.index.tolist() == [1, 2, 3, 4]
    locations = index[["region", "district", "city", "suburb"]]
    assert locations.loc[1].tolist() == [
        "ManualRegion",
        "ManualDistrict",
        "ManualCity",
        "ManualSuburb",
    ]
    assert locations.loc[2].tolist() == [
        "Toy_Land_District",
        "Toy_City",
        "Toytown",
        "Toy_Suburb",
    ]
    assert (locations.loc[[3, 4]] == "unclassified").all().all()
    # Every record with coordinates gets its model values from the named rasters.
    for nzgd_id in (1, 2, 4):
        assert index.loc[nzgd_id, build.MODEL_COLUMNS].tolist() == [
            1.0,
            2.0,
            3.0,
            400.0,
            0.5,
        ]
        assert 1_000_000 < index.loc[nzgd_id, "nztm_x"] < 2_100_000
        assert 4_700_000 < index.loc[nzgd_id, "nztm_y"] < 6_300_000
    assert index.loc[3, [*build.MODEL_COLUMNS, "nztm_x", "nztm_y"]].isna().all()

    assignments = pd.read_csv(inputs.assignments)
    assert assignments["nzgd_id"].tolist() == [1, 2, 3, 4]
    assert assignments["region"].tolist() == [
        "ManualRegion",
        "Toy_Land_District",
        "unclassified",
        "unclassified",
    ]

    assert capsys.readouterr().out.splitlines() == [
        "Sampling model rasters...",
        f"Wrote {inputs.index} (4 rows).",
        "Newly classified IDs appended to sidecar: 3",
        "  IDs: [2, 3, 4]",
        "  of which fully unclassified: [3, 4]",
        "NaN model-value counts:",
        "model_gwl_westerhoff_2018_m         1",
        "model_gwl_nlm_2025_m                1",
        "model_gwl_nlm_2025_stddev_m         1",
        "model_vs30_foster_2019_m_per_s      1",
        "model_vs30_stddev_foster_2019_ln    1",
    ]


def test_a_rebuild_reports_what_changed_since_the_previous_index(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(inputs.catalog, {1: _INSIDE, 2: _INSIDE})
    assert inputs.build() == 0
    capsys.readouterr()

    # Record 5 is new but already has a location; record 2's remarks changed.
    _write_catalog(inputs.catalog, {1: _INSIDE, 2: _INSIDE, 5: _OUTSIDE})
    catalog = pd.read_csv(inputs.catalog)
    catalog.loc[catalog["Id"] == 2, "Remarks"] = "revised"
    catalog.to_csv(inputs.catalog, index=False)
    assignments = pd.read_csv(inputs.assignments)
    assignments.loc[len(assignments)] = [5, "r", "d", "c", "s"]
    assignments.to_csv(inputs.assignments, index=False)
    assignments_before = inputs.assignments.read_bytes()

    assert inputs.build() == 0

    assert pd.read_csv(inputs.index)["nzgd_id"].tolist() == [1, 2, 5]
    # Nothing was newly classified, so the assignments file was left alone.
    assert inputs.assignments.read_bytes() == assignments_before
    printed = capsys.readouterr().out.splitlines()
    assert printed[:6] == [
        "Sampling model rasters...",
        f"Wrote {inputs.index} (3 rows).",
        "Newly classified IDs appended to sidecar: 0",
        "IDs added since previous index (1): [5]",
        "Catalog-column changes since previous index (column: changed IDs):",
        "  Remarks: [2]",
    ]


def test_a_missing_assignments_file_returns_1_and_writes_nothing(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(inputs.catalog, {1: _INSIDE})
    inputs.assignments.unlink()

    assert inputs.build() == 1

    assert capsys.readouterr().out == f"ERROR: {inputs.assignments} not found.\n"
    assert not inputs.index.exists()
    assert not inputs.assignments.exists()


def test_a_record_may_not_disappear_from_an_existing_index(inputs: Inputs) -> None:
    _write_catalog(inputs.catalog, {1: _INSIDE, 2: _INSIDE})
    assert inputs.build() == 0
    index_before = inputs.index.read_bytes()

    _write_catalog(inputs.catalog, {1: _INSIDE})
    with pytest.raises(RuntimeError, match="would disappear"):
        inputs.build()

    assert inputs.index.read_bytes() == index_before


def test_the_script_passes_the_configured_paths_and_exits_with_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def fake_build(*arguments: object) -> int:
        calls.append(arguments)
        return 3

    monkeypatch.setattr(record_index, "build_record_index", fake_build)

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module(
            "geotech_extract.legacy_scripts.build_nzgd_index", run_name="__main__"
        )

    assert exit_info.value.code == 3
    assert calls == [
        (
            constants.NZGD_API_INVESTIGATION_CATALOG_PATH_CURRENT,
            constants.LOCATION_SIDECAR_PATH,
            constants.INDEX_FILE_PATH,
            constants.DISTRICT_SHAPEFILE_PATH,
            constants.SUBURBS_SHAPEFILE_PATH,
            ModelRasters(
                westerhoff_2018_gwl=constants.WESTERHOFF_2018_MODEL_PATH,
                nlm_2025_gwd=constants.NLM_GWD_PATH,
                nlm_2025_gw_std=constants.NLM_GW_STD_PATH,
                foster_2019_vs30=constants.FOSTER_2019_VS30_MODEL_PATH,
            ),
        )
    ]
