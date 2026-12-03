"""Tests for GeoTIFF sampling with nodata handling."""

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin

from geotech_extract.context.rasters import (
    MODEL_COLUMNS,
    ModelRasters,
    sample_band,
    sample_bands,
    sample_model_columns,
)


def _write_tif(path, nodata=-32767.0, values=(7.0,)):
    """A 10x10 EPSG:2193 raster covering x 1000-2000, y 5000-6000.

    Band n holds `values[n - 1]` everywhere, except that cell (0, 0) of every
    band (top-left, i.e. x 1000-1100, y 5900-6000) is nodata.
    """
    transform = from_origin(1000.0, 6000.0, 100.0, 100.0)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=10,
        width=10,
        count=len(values),
        dtype="float32",
        crs="EPSG:2193",
        transform=transform,
        nodata=nodata,
    ) as ds:
        for band, value in enumerate(values, start=1):
            data = np.full((10, 10), value, dtype="float32")
            data[0, 0] = nodata
            ds.write(data, band)


def test_sample_band_inside_nodata_and_outside(tmp_path):
    """In-bounds cells return values; nodata and out-of-bounds return NaN."""
    tif = tmp_path / "t.tif"
    _write_tif(tif)
    xy = [(1550.0, 5550.0), (1050.0, 5950.0), (999999.0, 999999.0)]
    values = sample_band(tif, xy, band=1)
    assert values[0] == 7.0
    assert np.isnan(values[1])
    assert np.isnan(values[2])


def test_sample_model_columns_reads_each_column_from_its_raster(tmp_path):
    """Each model column comes from the raster, and the band, named for it."""
    rasters = ModelRasters(
        westerhoff_2018_gwl=tmp_path / "a.tif",
        nlm_2025_gwd=tmp_path / "b.tif",
        nlm_2025_gw_std=tmp_path / "c.tif",
        foster_2019_vs30=tmp_path / "d.tif",
    )
    _write_tif(rasters.westerhoff_2018_gwl, values=(1.0,))
    _write_tif(rasters.nlm_2025_gwd, values=(2.0,))
    _write_tif(rasters.nlm_2025_gw_std, values=(3.0,))
    _write_tif(rasters.foster_2019_vs30, values=(400.0, 0.5))
    # In bounds, missing coordinates, a nodata cell, and out of bounds.
    nztm = pd.DataFrame(
        {
            "nztm_x": [1550.0, np.nan, 1050.0, 999999.0],
            "nztm_y": [5550.0, 5550.0, 5950.0, 999999.0],
        },
        index=pd.Index([10, 11, 12, 13]),
    )

    out = sample_model_columns(nztm, rasters)

    assert list(out.columns) == MODEL_COLUMNS
    assert out.index.tolist() == [10, 11, 12, 13]
    assert out.loc[10].to_dict() == {
        "model_gwl_westerhoff_2018_m": 1.0,
        "model_gwl_nlm_2025_m": 2.0,
        "model_gwl_nlm_2025_stddev_m": 3.0,
        "model_vs30_foster_2019_m_per_s": 400.0,
        "model_vs30_stddev_foster_2019_ln": 0.5,
    }
    assert out.loc[[11, 12, 13]].isna().all().all()


def test_sample_model_columns_without_coordinates_opens_no_raster(tmp_path):
    """With no usable point every value is NaN and the rasters are not read."""
    rasters = ModelRasters(
        westerhoff_2018_gwl=tmp_path / "missing_a.tif",
        nlm_2025_gwd=tmp_path / "missing_b.tif",
        nlm_2025_gw_std=tmp_path / "missing_c.tif",
        foster_2019_vs30=tmp_path / "missing_d.tif",
    )
    nztm = pd.DataFrame({"nztm_x": [np.nan, 1550.0], "nztm_y": [5550.0, np.nan]})

    out = sample_model_columns(nztm, rasters)

    assert list(out.columns) == MODEL_COLUMNS
    assert out.isna().to_numpy().all()
    assert len(out) == 2


def test_the_bands_of_a_raster_are_sampled_each_as_alone(tmp_path):
    """Its values, and NaN for nodata and out of bounds, as each band alone."""
    tif = tmp_path / "t.tif"
    _write_tif(tif, values=(400.0, 0.5))
    xy = [(1550.0, 5550.0), (1050.0, 5950.0), (999999.0, 999999.0)]

    first, second = sample_bands(tif, xy, [1, 2])

    for sampled, alone in (
        (first, sample_band(tif, xy, 1)),
        (second, sample_band(tif, xy, 2)),
    ):
        assert sampled[0] == alone[0]
        assert np.isnan(sampled[1]) and np.isnan(alone[1])
        assert np.isnan(sampled[2]) and np.isnan(alone[2])
    assert (first[0], second[0]) == (400.0, 0.5)


def test_each_raster_of_the_models_is_opened_once(tmp_path, monkeypatch):
    rasters = ModelRasters(
        westerhoff_2018_gwl=tmp_path / "a.tif",
        nlm_2025_gwd=tmp_path / "b.tif",
        nlm_2025_gw_std=tmp_path / "c.tif",
        foster_2019_vs30=tmp_path / "d.tif",
    )
    for path in (
        rasters.westerhoff_2018_gwl,
        rasters.nlm_2025_gwd,
        rasters.nlm_2025_gw_std,
    ):
        _write_tif(path, values=(1.0,))
    _write_tif(rasters.foster_2019_vs30, values=(400.0, 0.5))
    opened = []
    open_raster = rasterio.open

    def counted(path, *arguments, **options):
        opened.append(path)
        return open_raster(path, *arguments, **options)

    monkeypatch.setattr(rasterio, "open", counted)

    sample_model_columns(
        pd.DataFrame({"nztm_x": [1550.0], "nztm_y": [5550.0]}), rasters
    )

    assert opened == [
        rasters.westerhoff_2018_gwl,
        rasters.nlm_2025_gwd,
        rasters.nlm_2025_gw_std,
        rasters.foster_2019_vs30,
    ]


def _write_vrt(folder, nodata_band):
    """A two-band raster whose bands differ in their nodata flag.

    A GeoTIFF without nodata, of band 1 holding 7.0 and band 2 holding 0.5
    except cell (0, 0) (3.0 and 0.25), under a VRT that gives one band
    alone the nodata -9999, written in that band's cell (0, 0).
    """
    data = np.stack([np.full((10, 10), 7.0), np.full((10, 10), 0.5)]).astype("float32")
    data[0, 0, 0], data[1, 0, 0] = 3.0, 0.25
    data[nodata_band - 1, 0, 0] = -9999.0
    with rasterio.open(
        folder / "bands.tif",
        "w",
        driver="GTiff",
        height=10,
        width=10,
        count=2,
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(1000.0, 6000.0, 100.0, 100.0),
    ) as ds:
        ds.write(data)
    bands = "".join(
        f'<VRTRasterBand dataType="Float32" band="{band}">'
        + ("<NoDataValue>-9999</NoDataValue>" if band == nodata_band else "")
        + '<SimpleSource><SourceFilename relativeToVRT="1">bands.tif</SourceFilename>'
        f"<SourceBand>{band}</SourceBand></SimpleSource></VRTRasterBand>"
        for band in (1, 2)
    )
    path = folder / "bands.vrt"
    path.write_text(
        '<VRTDataset rasterXSize="10" rasterYSize="10">'
        f"<SRS>{rasterio.crs.CRS.from_epsg(2193).to_wkt()}</SRS>"
        "<GeoTransform>1000.0, 100.0, 0.0, 6000.0, 0.0, -100.0</GeoTransform>"
        f"{bands}</VRTDataset>"
    )
    return path


# Inside; on cell (0, 0); on the top-left corner, which is in cell (0, 0);
# on the right edge, which is outside; and far outside.
_POINTS = [
    (1550.0, 5550.0),
    (1050.0, 5950.0),
    (1000.0, 6000.0),
    (2000.0, 5500.0),
    (999999.0, 999999.0),
]


@pytest.mark.parametrize(
    ("nodata_band", "first", "second"),
    [
        (1, [7.0, None, None, None, None], [0.5, 0.25, 0.25, None, None]),
        (2, [7.0, 3.0, 3.0, None, None], [0.5, None, None, None, None]),
    ],
)
def test_a_band_is_empty_outside_the_raster_whatever_the_flag_of_the_other(
    tmp_path, nodata_band, first, second
):
    """Each band as it is sampled alone, beside a band of another nodata flag."""
    vrt = _write_vrt(tmp_path, nodata_band)
    tif = tmp_path / "plain.tif"
    _write_tif(tif, values=(1.0,))
    rasters = ModelRasters(
        westerhoff_2018_gwl=tif,
        nlm_2025_gwd=tif,
        nlm_2025_gw_std=tif,
        foster_2019_vs30=vrt,
    )
    frame = pd.DataFrame(
        {"nztm_x": [x for x, _ in _POINTS], "nztm_y": [y for _, y in _POINTS]}
    )

    def written(values):
        return [None if np.isnan(value) else value for value in values]

    assert [written(band) for band in sample_bands(vrt, _POINTS, [1, 2])] == [
        first,
        second,
    ]
    out = sample_model_columns(frame, rasters)
    assert written(out["model_vs30_foster_2019_m_per_s"]) == first
    assert written(out["model_vs30_stddev_foster_2019_ln"]) == second
    assert [written(sample_band(vrt, _POINTS, band)) for band in (1, 2)] == [
        first,
        second,
    ]
