"""Synthetic boundary files and model rasters for the record index tests."""

from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Polygon

# One square of land, and a (latitude, longitude) inside and outside it.
SQUARE = Polygon([(172.0, -44.0), (173.0, -44.0), (173.0, -43.0), (172.0, -43.0)])
INSIDE = (-43.5, 172.5)
OUTSIDE = (-41.0, 174.8)


def write_raster(path: Path, values: tuple[float, ...]) -> None:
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


def write_boundaries(districts: Path, suburbs: Path) -> None:
    """Write the two boundary files, each holding the one square of land."""
    gpd.GeoDataFrame(
        {"name": ["Toy Land District"]}, geometry=[SQUARE], crs="EPSG:4326"
    ).to_file(districts)
    gpd.GeoDataFrame(
        {
            "territoria": ["Toy City"],
            "major_na_2": ["Toytown"],
            "name_ascii": ["Toy Suburb"],
        },
        geometry=[SQUARE],
        crs="EPSG:4326",
    ).to_file(suburbs)
