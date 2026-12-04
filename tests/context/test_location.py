"""Tests for point-in-polygon location classification."""

from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Polygon

from geotech_extract.context.location import (
    classify_locations,
    coords_outside_nz,
    read_boundaries,
)
from geotech_extract.errors import PipelineError


def _square(lon0: float, lat0: float, size: float = 1.0) -> Polygon:
    return Polygon(
        [
            (lon0, lat0),
            (lon0 + size, lat0),
            (lon0 + size, lat0 + size),
            (lon0, lat0 + size),
        ]
    )


def _toy_gdfs() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    district_gdf = gpd.GeoDataFrame(
        {"name": ["Canterbury Land District"]},
        geometry=[_square(172.0, -44.0)],
        crs="EPSG:4326",
    )
    suburbs_gdf = gpd.GeoDataFrame(
        {
            "territoria": ["Christchurch City"],
            "major_na_2": ["Christchurch"],
            "name_ascii": ["Aranui"],
        },
        geometry=[_square(172.0, -44.0)],
        crs="EPSG:4326",
    )
    return district_gdf, suburbs_gdf


def test_classify_point_inside_polygons():
    """A point inside both polygons gets all four names, as the files write them."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    points = pd.DataFrame({"nzgd_id": [10], "Latitude": [-43.5], "Longitude": [172.5]})
    out = classify_locations(points, district_gdf, suburbs_gdf)
    row = out.iloc[0]
    assert row["region"] == "Canterbury Land District"
    assert row["district"] == "Christchurch City"
    assert row["city"] == "Christchurch"
    assert row["suburb"] == "Aranui"


def test_classify_point_outside_is_unclassified():
    """Points outside the polygons (or with NaN coords) become unclassified."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    points = pd.DataFrame(
        {"nzgd_id": [1, 2], "Latitude": [12.123, None], "Longitude": [34.123, None]}
    )
    out = classify_locations(points, district_gdf, suburbs_gdf)
    assert (out[["region", "district", "city", "suburb"]] == "unclassified").all().all()
    assert out["nzgd_id"].tolist() == [1, 2]


def test_a_name_is_kept_as_the_boundary_file_writes_it():
    """Spaces, apostrophes, commas, slashes and macrons stay as they are."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    district_gdf["name"] = ["Hawke's Bay"]
    suburbs_gdf["territoria"] = ["Ōpōtiki District, Whakatane District"]
    suburbs_gdf["major_na_2"] = ["Arthur's Pass"]
    suburbs_gdf["name_ascii"] = ["Saint Kilda/Tainui"]
    points = pd.DataFrame({"nzgd_id": [10], "Latitude": [-43.5], "Longitude": [172.5]})

    out = classify_locations(points, district_gdf, suburbs_gdf)

    assert out[["region", "district", "city", "suburb"]].values.tolist() == [
        [
            "Hawke's Bay",
            "Ōpōtiki District, Whakatane District",
            "Arthur's Pass",
            "Saint Kilda/Tainui",
        ]
    ]


def test_coords_outside_nz():
    """Out-of-bbox coords are flagged; NZ coords and NaN coords are not."""
    df = pd.DataFrame(
        {
            "Latitude": [-43.5, 12.123, 0.0, None],
            "Longitude": [172.6, 34.123, 0.0, None],
        }
    )
    assert coords_outside_nz(df).tolist() == [False, True, True, False]


def _in_nztm_square(
    x0: float = 1_500_000.0, y0: float = 5_100_000.0, size: float = 200_000.0
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Boundary frames in NZTM (EPSG:2193): one square, 200 km a side."""
    square = Polygon(
        [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)]
    )
    district_gdf = gpd.GeoDataFrame(
        {"name": ["Grid Land District"]}, geometry=[square], crs="EPSG:2193"
    )
    suburbs_gdf = gpd.GeoDataFrame(
        {
            "territoria": ["Grid District"],
            "major_na_2": ["Grid City"],
            "name_ascii": ["Grid Suburb"],
        },
        geometry=[square],
        crs="EPSG:2193",
    )
    return district_gdf, suburbs_gdf


def _latitude_longitude(easting: float, northing: float) -> tuple[float, float]:
    point = gpd.GeoSeries(gpd.points_from_xy([easting], [northing]), crs="EPSG:2193")
    (place,) = point.to_crs("EPSG:4326")
    return place.y, place.x


def test_boundaries_in_another_system_are_joined_in_their_own():
    """A point is taken into the boundary file's system, not compared as degrees."""
    district_gdf, suburbs_gdf = _in_nztm_square()
    latitude, longitude = _latitude_longitude(1_600_000.0, 5_200_000.0)
    points = pd.DataFrame(
        {"nzgd_id": [10], "Latitude": [latitude], "Longitude": [longitude]}
    )

    out = classify_locations(points, district_gdf, suburbs_gdf)

    assert out[["region", "district", "city", "suburb"]].values.tolist() == [
        ["Grid Land District", "Grid District", "Grid City", "Grid Suburb"]
    ]


def test_a_point_near_a_boundary_is_decided_in_the_files_own_system():
    """100 m inside the edge in NZTM; outside the square drawn in degrees."""
    district_gdf, suburbs_gdf = _in_nztm_square()
    latitude, longitude = _latitude_longitude(1_600_000.0, 5_100_100.0)
    in_degrees = district_gdf.to_crs("EPSG:4326").geometry.iloc[0]
    assert not in_degrees.contains(gpd.points_from_xy([longitude], [latitude])[0])
    points = pd.DataFrame(
        {"nzgd_id": [10], "Latitude": [latitude], "Longitude": [longitude]}
    )

    out = classify_locations(points, district_gdf, suburbs_gdf)

    assert out["region"].tolist() == ["Grid Land District"]
    assert out["suburb"].tolist() == ["Grid Suburb"]


def test_boundaries_in_the_points_own_system_are_joined_as_they_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No transform where the systems are one: the coordinates stay bit for bit."""
    district_gdf, suburbs_gdf = _toy_gdfs()

    def refused(*arguments, **options):
        raise AssertionError("the points were transformed")

    monkeypatch.setattr(gpd.GeoDataFrame, "to_crs", refused)
    points = pd.DataFrame({"nzgd_id": [10], "Latitude": [-43.5], "Longitude": [172.5]})

    out = classify_locations(points, district_gdf, suburbs_gdf)

    assert out["suburb"].tolist() == ["Aranui"]


@pytest.mark.parametrize("which", ["districts", "suburbs"])
def test_boundaries_that_state_no_system_are_refused(which: str) -> None:
    district_gdf, suburbs_gdf = _toy_gdfs()
    stated = {"districts": district_gdf, "suburbs": suburbs_gdf}
    stated[which] = stated[which].set_crs(None, allow_override=True)
    points = pd.DataFrame({"nzgd_id": [10], "Latitude": [-43.5], "Longitude": [172.5]})

    with pytest.raises(PipelineError, match="states no coordinate system"):
        classify_locations(points, stated["districts"], stated["suburbs"])


def test_a_boundary_file_that_states_no_system_is_refused_when_read(
    tmp_path: Path,
) -> None:
    path = tmp_path / "districts.shp"
    district_gdf, _ = _toy_gdfs()
    district_gdf.to_file(path)
    path.with_suffix(".prj").unlink()

    with pytest.raises(PipelineError) as raised:
        read_boundaries(path)

    assert str(raised.value) == (
        f"{path} states no coordinate system (a shapefile states it in its .prj "
        "file): no record can be placed in it"
    )
