"""Classify NZGD record locations against local LINZ shapefiles.

Port of an earlier per-row `find_region` implementation, vectorized with a single spatial join instead of a per-row pool.
A name is kept as the boundary file writes it. A point is joined to a boundary file
in the file's own coordinate system, into which it is taken.
"""

from pathlib import Path

import geopandas as gpd
import pandas as pd

from geotech_extract.errors import PipelineError

LOCATION_COLUMNS = ["region", "district", "city", "suburb"]
UNCLASSIFIED = "unclassified"

# All of New Zealand has negative latitude; anything outside this box is suspect.
NZ_LAT_BOUNDS = (-48.5, -33.5)
NZ_LON_BOUNDS = (165.0, 180.0)


def coords_outside_nz(df: pd.DataFrame) -> pd.Series:
    """Return a boolean mask of rows whose Latitude/Longitude fall outside NZ.

    Rows with missing coordinates are not flagged (NaN comparisons are False).
    """
    return (
        (df["Latitude"] < NZ_LAT_BOUNDS[0])
        | (df["Latitude"] > NZ_LAT_BOUNDS[1])
        | (df["Longitude"] < NZ_LON_BOUNDS[0])
        | (df["Longitude"] > NZ_LON_BOUNDS[1])
    )


def read_boundaries(path: Path) -> gpd.GeoDataFrame:
    """Read a boundary file, which must state its coordinate system.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    gpd.GeoDataFrame
        Its shapes, in the system the file states.

    Raises
    ------
    PipelineError
        If the file states no coordinate system: a point cannot be placed
        in it.
    """
    frame = gpd.read_file(path)
    if frame.crs is None:
        raise PipelineError(
            f"{path} states no coordinate system (a shapefile states it in its "
            ".prj file): no record can be placed in it"
        )
    return frame


def _in_the_system_of(
    points: gpd.GeoDataFrame, boundaries: gpd.GeoDataFrame, what: str
) -> gpd.GeoDataFrame:
    """Take points into the coordinate system of boundaries.

    Parameters
    ----------
    points : gpd.GeoDataFrame
        The points, in the system they state.
    boundaries : gpd.GeoDataFrame
        The boundaries.
    what : str
        What the boundaries are, for the refusal.

    Returns
    -------
    gpd.GeoDataFrame
        The points as they are where the two systems are one, so that their
        coordinates stay bit for bit; else the points transformed.

    Raises
    ------
    PipelineError
        If the boundaries state no coordinate system.
    """
    if boundaries.crs is None:
        raise PipelineError(
            f"the {what} states no coordinate system: no record can be placed in it"
        )
    if points.crs == boundaries.crs:
        return points
    return points.to_crs(boundaries.crs)


def classify_locations(
    points_df: pd.DataFrame,
    district_gdf: gpd.GeoDataFrame,
    suburbs_gdf: gpd.GeoDataFrame,
) -> pd.DataFrame:
    """Classify points into region/district/city/suburb by point-in-polygon.

    Parameters
    ----------
    points_df : pd.DataFrame
        Columns `nzgd_id`, `Latitude`, `Longitude` (WGS84). NaN or
        out-of-polygon coordinates classify as "unclassified".
    district_gdf : gpd.GeoDataFrame
        LINZ land districts; field `name` becomes `region`.
    suburbs_gdf : gpd.GeoDataFrame
        LINZ suburbs and localities; `territoria` becomes `district`,
        `major_na_2` becomes `city`, `name_ascii` becomes `suburb`.

    Returns
    -------
    pd.DataFrame
        One row per input row: `nzgd_id` plus the four location columns,
        each name as the boundary file writes it, in input order. A point is
        joined to each frame in the frame's own coordinate system, so that a
        point near a boundary is decided where the boundary is drawn.

    Raises
    ------
    PipelineError
        If a frame states no coordinate system.
    """
    points = gpd.GeoDataFrame(
        points_df[["nzgd_id"]].copy(),
        geometry=gpd.points_from_xy(points_df["Longitude"], points_df["Latitude"]),
        crs="EPSG:4326",
    )

    district_hits = gpd.sjoin(
        _in_the_system_of(points, district_gdf, "land districts"),
        district_gdf[["name", "geometry"]],
        how="left",
        predicate="within",
    ).drop_duplicates(subset="nzgd_id")
    suburb_hits = gpd.sjoin(
        _in_the_system_of(points, suburbs_gdf, "suburbs and localities"),
        suburbs_gdf[["territoria", "major_na_2", "name_ascii", "geometry"]],
        how="left",
        predicate="within",
    ).drop_duplicates(subset="nzgd_id")

    out = points_df[["nzgd_id"]].copy()
    out = out.merge(
        district_hits[["nzgd_id", "name"]].rename(columns={"name": "region"}),
        on="nzgd_id",
        how="left",
    )
    out = out.merge(
        suburb_hits[["nzgd_id", "territoria", "major_na_2", "name_ascii"]].rename(
            columns={
                "territoria": "district",
                "major_na_2": "city",
                "name_ascii": "suburb",
            }
        ),
        on="nzgd_id",
        how="left",
    )
    for col in LOCATION_COLUMNS:
        out[col] = out[col].fillna(UNCLASSIFIED).astype(str)
    return out
