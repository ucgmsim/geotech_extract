"""Pure logic for building nzgd_index.csv.gz from the API investigation catalog."""

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from qcore import coordinates

from geotech_extract.context.location import (
    LOCATION_COLUMNS,
    UNCLASSIFIED,
    classify_locations,
)
from geotech_extract.context.rasters import MODEL_COLUMNS

# The 26 catalog columns, with Id renamed to nzgd_id, in catalog order.
RAW_CATALOG_COLUMNS = [
    "nzgd_id",
    "State",
    "InvestigationId",
    "Type",
    "TypeDisplay",
    "Latitude",
    "Longitude",
    "Northings",
    "Eastings",
    "EpsgCode",
    "FinalDepth",
    "GroundLevel",
    "MethodOfGroundLevel",
    "MethodOfGroundLevelDisplay",
    "HasGroundImprovementConducted",
    "HasReportedIssues",
    "ElevationDatum",
    "ElevationDatumDisplay",
    "Remarks",
    "LocationDescription",
    "MethodOfLocation",
    "MethodOfLocationDisplay",
    "ProjectId",
    "EndDate",
    "CreatedOn",
    "LastModifiedOn",
]

NZTM_COLUMNS = ["nztm_y", "nztm_x"]
# Where the latitude and longitude of a record came from: the catalog's own, or
# worked out from its northing and easting. Last, so that the columns before
# it stand where they stood.
POSITION_COLUMNS = ["position_origin"]
LISTED_LATITUDE_AND_LONGITUDE = "listed latitude and longitude"
LISTED_NORTHING_AND_EASTING = "listed northing and easting"
INDEX_COLUMNS = (
    RAW_CATALOG_COLUMNS
    + LOCATION_COLUMNS
    + NZTM_COLUMNS
    + MODEL_COLUMNS
    + POSITION_COLUMNS
)

# A northing and an easting inside these can be a place in New Zealand
# Transverse Mercator 2000 (the country lies well inside them); a pair outside
# them is in another system, or is not a place.
NZTM_NORTHING_BOUNDS = (4_700_000.0, 6_300_000.0)
NZTM_EASTING_BOUNDS = (1_000_000.0, 2_200_000.0)


def load_catalog(path: Path) -> pd.DataFrame:
    """Load the investigation catalog, rename Id to nzgd_id, reject duplicates."""
    df = pd.read_csv(path, low_memory=False).rename(columns={"Id": "nzgd_id"})
    duplicates = sorted(df.loc[df["nzgd_id"].duplicated(), "nzgd_id"].unique())
    if duplicates:
        raise ValueError(f"catalog has duplicate nzgd_id values: {duplicates[:20]}")
    return df


def _not_given(first: pd.Series, second: pd.Series) -> pd.Series:
    """Rows where a pair of coordinates is missing, or is 0 for both."""
    return first.isna() | second.isna() | ((first == 0) & (second == 0))


def place_by_northing_and_easting(
    catalog_df: pd.DataFrame,
) -> tuple[pd.DataFrame, list[int], list[int]]:
    """Give a latitude and longitude to the records listed without one.

    NZGD lists the records made since its relaunch of November 2024 with
    `Latitude` and `Longitude` 0, and their place in `Northings` and
    `Eastings` only. Those two are New Zealand Transverse Mercator 2000
    coordinates whatever `EpsgCode` says (it names the system the record was
    uploaded in): where a record has both, they agree to within 10 m in
    198,305 of 198,321 records. So a record without a latitude and longitude
    is placed by its northing and easting, and one that has a latitude and
    longitude keeps it.

    Parameters
    ----------
    catalog_df : pd.DataFrame
        The investigation catalog, with the columns `nzgd_id`, `Latitude`,
        `Longitude`, `Northings` and `Eastings`.

    Returns
    -------
    tuple[pd.DataFrame, list[int], list[int]]
        A copy of the catalog with `Latitude` and `Longitude` filled where
        they were missing or both 0; the records filled; and the records that
        have no place either way, whose `Latitude` and `Longitude` are left
        as listed.
    """
    latitude = pd.to_numeric(catalog_df["Latitude"], errors="coerce").astype(float)
    longitude = pd.to_numeric(catalog_df["Longitude"], errors="coerce").astype(float)
    northing = pd.to_numeric(catalog_df["Northings"], errors="coerce").astype(float)
    easting = pd.to_numeric(catalog_df["Eastings"], errors="coerce").astype(float)
    unplaced = _not_given(latitude, longitude)
    on_the_grid = northing.between(*NZTM_NORTHING_BOUNDS) & easting.between(
        *NZTM_EASTING_BOUNDS
    )
    fill = unplaced & on_the_grid
    if fill.any():
        latitude_longitude = coordinates.nztm_to_wgs_depth(
            np.column_stack([northing[fill], easting[fill]])
        )
        latitude = latitude.mask(
            fill, pd.Series(latitude_longitude[:, 0], fill[fill].index)
        )
        longitude = longitude.mask(
            fill, pd.Series(latitude_longitude[:, 1], fill[fill].index)
        )
    out = catalog_df.copy()
    out["Latitude"] = catalog_df["Latitude"].where(~fill, latitude)
    out["Longitude"] = catalog_df["Longitude"].where(~fill, longitude)
    return (
        out,
        catalog_df.loc[fill, "nzgd_id"].tolist(),
        catalog_df.loc[unplaced & ~fill, "nzgd_id"].tolist(),
    )


def position_origins(
    catalog_df: pd.DataFrame, from_grid: list[int], nowhere: list[int]
) -> pd.Series:
    """Say where the latitude and longitude of each record came from.

    Parameters
    ----------
    catalog_df : pd.DataFrame
        The catalog, with the column `nzgd_id`.
    from_grid : list[int]
        The records that :func:`place_by_northing_and_easting` placed by
        their northing and easting.
    nowhere : list[int]
        The records that have no place either way.

    Returns
    -------
    pd.Series
        For each row of the catalog `LISTED_NORTHING_AND_EASTING`,
        `LISTED_LATITUDE_AND_LONGITUDE`, or empty text for a record with
        no place.
    """
    origins = pd.Series(LISTED_LATITUDE_AND_LONGITUDE, index=catalog_df.index)
    origins = origins.mask(
        catalog_df["nzgd_id"].isin(from_grid), LISTED_NORTHING_AND_EASTING
    )
    return origins.mask(catalog_df["nzgd_id"].isin(nowhere), "")


def compute_nztm(catalog_df: pd.DataFrame) -> pd.DataFrame:
    """NZTM northing/easting for rows with coordinates; NaN otherwise."""
    out = pd.DataFrame(index=catalog_df.index, columns=NZTM_COLUMNS, dtype=float)
    valid = ~_not_given(catalog_df["Latitude"], catalog_df["Longitude"])
    if valid.any():
        northing_easting = coordinates.wgs_depth_to_nztm(
            catalog_df.loc[valid, ["Latitude", "Longitude"]].values
        )
        out.loc[valid, "nztm_y"] = northing_easting[:, 0]
        out.loc[valid, "nztm_x"] = northing_easting[:, 1]
    return out


def update_sidecar(
    sidecar_df: pd.DataFrame,
    catalog_df: pd.DataFrame,
    district_gdf: gpd.GeoDataFrame,
    suburbs_gdf: gpd.GeoDataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Classify the catalog's records that have no location yet.

    A record that the sidecar gives any name keeps its row as it is. A record
    that is not in the sidecar, or that is there with no name at all, is
    classified: such a row says only that the record had no place then, and
    NZGD has given the number of a test entry to a real investigation since.

    Returns
    -------
    tuple[pd.DataFrame, pd.DataFrame]
        (updated sidecar sorted by nzgd_id, the rows that are new or that now
        have a location where they had none).
    """
    empty = pd.DataFrame(columns=["nzgd_id", *LOCATION_COLUMNS])
    located = sidecar_df[~(sidecar_df[LOCATION_COLUMNS] == UNCLASSIFIED).all(axis=1)]
    to_classify = catalog_df.loc[
        ~catalog_df["nzgd_id"].isin(located["nzgd_id"]),
        ["nzgd_id", "Latitude", "Longitude"],
    ]
    if to_classify.empty:
        return sidecar_df, empty
    classified = classify_locations(to_classify, district_gdf, suburbs_gdf)
    # A record that had no location and still has none is as it was.
    as_before = classified["nzgd_id"].isin(sidecar_df["nzgd_id"]) & (
        classified[LOCATION_COLUMNS] == UNCLASSIFIED
    ).all(axis=1)
    new_rows = classified[~as_before]
    if new_rows.empty:
        return sidecar_df, empty
    combined = (
        pd.concat(
            [sidecar_df[~sidecar_df["nzgd_id"].isin(new_rows["nzgd_id"])], new_rows],
            ignore_index=True,
        )
        .sort_values("nzgd_id")
        .reset_index(drop=True)
    )
    before = located.sort_values("nzgd_id").reset_index(drop=True)
    after = combined[combined["nzgd_id"].isin(before["nzgd_id"])].reset_index(drop=True)
    if not after.equals(before):
        raise RuntimeError("append-only violation: an existing sidecar row changed")
    return combined, new_rows


def check_id_superset(old_ids: pd.Series, new_ids: pd.Series) -> None:
    """Raise if any previously indexed ID would disappear from the new index."""
    missing = sorted(set(old_ids) - set(new_ids))
    if missing:
        raise RuntimeError(
            f"{len(missing)} previously indexed nzgd_id values would disappear "
            f"(preservation invariant violated): {missing[:20]}"
        )


def assemble_index(
    catalog_df: pd.DataFrame,
    sidecar_df: pd.DataFrame,
    nztm_df: pd.DataFrame,
    model_df: pd.DataFrame,
) -> pd.DataFrame:
    """Join catalog + location + nztm + model columns into INDEX_COLUMNS order.

    A catalog that does not say where its places came from (it has no
    `position_origin` column) gets the column empty.
    """
    out = catalog_df.merge(sidecar_df, on="nzgd_id", how="left", validate="one_to_one")
    out = pd.concat([out, nztm_df, model_df], axis=1)
    for column in POSITION_COLUMNS:
        if column not in out:
            out[column] = ""
    return out[INDEX_COLUMNS]


def nan_aware_neq(a: pd.Series, b: pd.Series) -> pd.Series:
    """Elementwise inequality where NaN equals NaN."""
    return (a != b) & ~(a.isna() & b.isna())


def diff_raw_columns(prev_index_df: pd.DataFrame, new_index_df: pd.DataFrame) -> dict:
    """Per-column changed-ID lists for the raw catalog columns, common IDs only."""
    merged = prev_index_df.merge(
        new_index_df, on="nzgd_id", suffixes=("_prev", "_new"), how="inner"
    )
    changed = {}
    for col in RAW_CATALOG_COLUMNS:
        if col == "nzgd_id":
            continue
        mask = nan_aware_neq(merged[f"{col}_prev"], merged[f"{col}_new"])
        if mask.any():
            changed[col] = merged.loc[mask, "nzgd_id"].tolist()
    return changed
