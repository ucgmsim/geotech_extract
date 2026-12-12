"""Make the rows of the record index from the catalog of the source.

The functions here work on tables in memory: this file reads the catalog
(:func:`load_catalog`) and writes no file. It places a record that is
listed without a latitude and longitude by its northing and easting, gives
place names to the records that have none yet in the location assignments,
and joins the columns of the record index in their order
(``INDEX_COLUMNS``). It also checks the new index against the one it
replaces.

Where it sits in a run: ``gex index`` calls ``pipeline.build_index``, which
calls ``record_index.build_record_index``. That function calls the
functions here, and writes the record index,
``results/record_index.csv.gz``, and the location assignments. This file
calls ``location.classify_locations`` for the place names, and
``qcore.coordinates`` to turn a northing and easting into a latitude and
longitude, and back.

When you would change it: when the source lists the place of a record in
another way, or when the catalog gains or loses a field (its fields are in
``catalog_columns.py``; see docs/tasks/adapt-to-an-api-change.md).

Be careful: the words ``LISTED_LATITUDE_AND_LONGITUDE`` and
``LISTED_NORTHING_AND_EASTING`` are stored, in the column
``position_origin`` of the record index and of the table ``record``.
``db/shape.py`` holds the same words for that column: change both
together. ``position_origin`` is the last of ``INDEX_COLUMNS``, so that the
columns before it stand where they stood (``tests/context/test_build.py``).
A record of the index replaced may not leave the new one
(:func:`check_id_superset`), and a row of the location assignments that
has a name may not change (:func:`update_sidecar`): both are refused with
:class:`~geotech_extract.errors.PipelineError`.
"""

from collections.abc import Hashable
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from qcore import coordinates

from geotech_extract.catalog_columns import RAW_CATALOG_COLUMNS
from geotech_extract.context.location import (
    LOCATION_COLUMNS,
    UNCLASSIFIED,
    classify_locations,
)
from geotech_extract.context.rasters import MODEL_COLUMNS
from geotech_extract.errors import PipelineError
from geotech_extract.files.records import NAMES_AS_TEXT
from geotech_extract.inputs import refusing_a_damaged_file

NZTM_COLUMNS = ["nztm_y", "nztm_x"]
# Where the latitude and longitude of a record came from: the catalog's own, or
# worked out from its northing and easting. Last, so that the columns before
# it stand where they stood.
POSITION_COLUMNS = ["position_origin"]
LISTED_LATITUDE_AND_LONGITUDE = "listed latitude and longitude"
LISTED_NORTHING_AND_EASTING = "listed northing and easting"
CATALOG_DAMAGED = (
    "Tell the person who looks after the data: where `gex sync` wrote it, its "
    "next run that ends as done writes it anew."
)
"""What to do with a damaged catalog. A run of the sync that ends as done
writes the catalog whole from its store; one that ends as planned
(``--plan-only``) does not. A catalog that
``source.investigation_catalog`` names is made outside the package."""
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
    """Load the investigation catalog, rename Id to nzgd_id, reject duplicates.

    The columns of names (``NAMES_AS_TEXT``) are read as text, as the stages
    read them from the record index: a name such as ``01`` stays ``01``.
    A cell that holds one of pandas' words for a missing value (``N/A``,
    ``NA``, ``None``, ``NULL``, ``null``, ``nan`` and others) is read as
    missing, also in these columns. This is kept: in the catalog of December
    2026, 8 of 220,899 records have such an investigation name (``N/A`` or
    ``NA``), and each is a placeholder for "no name".
    pandas guesses the type of each other column from its cells. A catalog
    that is empty or damaged is refused with ``InputError``
    (:func:`~geotech_extract.inputs.refusing_a_damaged_file`), and one that
    lists a record twice with ``PipelineError``.
    """
    as_text: dict[Hashable, Any] = dict.fromkeys(NAMES_AS_TEXT, str)
    with refusing_a_damaged_file(path, CATALOG_DAMAGED):
        df = pd.read_csv(path, low_memory=False, dtype=as_text).rename(
            columns={"Id": "nzgd_id"}
        )
    duplicates = sorted(df.loc[df["nzgd_id"].duplicated(), "nzgd_id"].unique().tolist())
    if duplicates:
        raise PipelineError(
            f"the catalog {path} lists {_records(len(duplicates))} more than once"
            f" (NZGD's ids: {duplicates[:20]}): a record index cannot be made from"
            " it, and none was written. Tell the person who looks after the"
            " data."
        )
    return df


def _records(count: int) -> str:
    """Count records in words, for a refusal: ``1 record``, ``2 records``."""
    return f"{count} record" if count == 1 else f"{count} records"


def _not_given(first: pd.Series, second: pd.Series) -> pd.Series:
    """Rows where a pair of coordinates is missing, or is 0 for both."""
    return first.isna() | second.isna() | ((first == 0) & (second == 0))


def place_by_northing_and_easting(catalog_df: pd.DataFrame) -> pd.DataFrame:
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
    pd.DataFrame
        A copy of the catalog with `Latitude` and `Longitude` filled where
        they were missing or both 0, and a column `position_origin` that says
        where each record's place came from: `LISTED_NORTHING_AND_EASTING`
        for a record so filled, `LISTED_LATITUDE_AND_LONGITUDE` for one that
        keeps its own, and empty text for a record that has no place either
        way, whose `Latitude` and `Longitude` are left as listed.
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
    origins = pd.Series(LISTED_LATITUDE_AND_LONGITUDE, index=catalog_df.index)
    origins = origins.mask(fill, LISTED_NORTHING_AND_EASTING)
    out["position_origin"] = origins.mask(unplaced & ~fill, "")
    return out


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
        raise PipelineError(
            "the place names of a record in the location assignments would change:"
            " a record keeps its place names from one build to the next, so"
            " neither file was written. This is a fault of the code"
            " (geotech_extract/context/build.py::update_sidecar): tell the person"
            " who looks after the code."
        )
    return combined, new_rows


def check_id_superset(old_ids: pd.Series, new_ids: pd.Series) -> None:
    """Raise if any previously indexed ID would disappear from the new index."""
    missing = sorted(set(old_ids) - set(new_ids))
    if missing:
        raise PipelineError(
            f"the catalog lacks {_records(len(missing))} of the record index that"
            f" is there now (NZGD's ids: {missing[:20]}): a record never leaves the"
            " record index, so the new one was not written. Check root, or"
            " investigation_catalog, in config.toml: the catalog of another data"
            " folder lacks records. Then tell the person who looks after the data."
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
