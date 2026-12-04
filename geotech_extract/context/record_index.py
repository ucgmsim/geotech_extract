"""Rebuild the record index from the current investigation catalog.

Inputs are all local: the catalog, the location assignments, LINZ shapefiles,
and the model GeoTIFFs. No NZGD API calls are made.
"""

import gzip
from pathlib import Path

import pandas as pd

from geotech_extract.context import build
from geotech_extract.context.location import (
    LOCATION_COLUMNS,
    UNCLASSIFIED,
    read_boundaries,
)
from geotech_extract.context.rasters import (
    MODEL_COLUMNS,
    ModelRasters,
    sample_model_columns,
)
from geotech_extract.fileio import atomic_path
from geotech_extract.files.records import read_index
from geotech_extract.logs import say


def write_csv_gz(frame: pd.DataFrame, path: Path) -> None:
    """Write a frame to a gzipped CSV file, which takes its name only when whole.

    The gzip header holds no time and no name (as the sync writes its
    catalog), so the same content gives the same bytes: a statement names
    the record index by its SHA-256, and an index made again of the same
    inputs is the same file.

    Parameters
    ----------
    frame : pd.DataFrame
        The frame; its index is not written.
    path : Path
        The file, its name ending in ``.csv.gz``. Its folder exists.
    """
    with (
        atomic_path(path) as temporary,
        temporary.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped,
    ):
        frame.to_csv(zipped, index=False, mode="wb")


def build_record_index(
    catalog_path: Path,
    assignments_path: Path,
    index_path: Path,
    district_boundaries: Path,
    suburb_boundaries: Path,
    rasters: ModelRasters,
) -> None:
    """Build the index.

    Records of the catalog that have no location assignment yet are
    classified and appended to the assignments file. If an index already
    exists it is replaced, after checking that no record would disappear
    from it.

    Parameters
    ----------
    catalog_path : Path
        The investigation catalog.
    assignments_path : Path
        The location assigned to each record (the location sidecar). It must
        exist; it is rewritten when records are added to it.
    index_path : Path
        The record index to write.
    district_boundaries : Path
        The shapefile of land districts.
    suburb_boundaries : Path
        The shapefile of suburbs and localities.
    rasters : ModelRasters
        The model rasters to sample at each record's location.

    Raises
    ------
    FileNotFoundError
        If the assignments file is missing.
    PipelineError
        If the catalog lists a record more than once, a record of the
        existing index is missing from the catalog, an existing location
        assignment would change, or a boundary file or a raster states no
        coordinate system.
    """
    catalog = build.load_catalog(catalog_path)
    if not assignments_path.exists():
        raise FileNotFoundError(f"{assignments_path} not found.")
    catalog = build.place_by_northing_and_easting(catalog)
    origin = catalog["position_origin"]
    from_grid = catalog.loc[
        origin == build.LISTED_NORTHING_AND_EASTING, "nzgd_id"
    ].tolist()
    nowhere = catalog.loc[origin == "", "nzgd_id"].tolist()
    if from_grid:
        say(
            "Records placed by their Northings/Eastings, for want of a Latitude and"
            f" Longitude: {len(from_grid)}"
        )
    if nowhere:
        shown = nowhere if len(nowhere) <= 20 else [*nowhere[:20], "..."]
        say(f"Records with no place at all ({len(nowhere)}): {shown}")
    sidecar = pd.read_csv(assignments_path)
    district_gdf = read_boundaries(district_boundaries)
    suburbs_gdf = read_boundaries(suburb_boundaries)

    known_before = set(sidecar["nzgd_id"])
    sidecar, new_rows = build.update_sidecar(
        sidecar, catalog, district_gdf, suburbs_gdf
    )
    nztm = build.compute_nztm(catalog)
    say("Sampling model rasters...")
    models = sample_model_columns(nztm, rasters)
    index_df = build.assemble_index(catalog, sidecar, nztm, models)

    added_ids: list = []
    changed: dict = {}
    if index_path.exists():
        prev = read_index(index_path, empty_only=False)
        build.check_id_superset(prev["nzgd_id"], index_df["nzgd_id"])
        added_ids = sorted(set(index_df["nzgd_id"]) - set(prev["nzgd_id"]))
        changed = build.diff_raw_columns(prev, index_df)

    if len(new_rows):
        write_csv_gz(sidecar, assignments_path)
    write_csv_gz(index_df, index_path)

    say(f"Wrote {index_path} ({len(index_df):,} rows).")
    say(f"Newly classified IDs appended to sidecar: {len(new_rows)}")
    if len(new_rows):
        say(f"  IDs: {new_rows['nzgd_id'].tolist()}")
        again = [i for i in new_rows["nzgd_id"].tolist() if i in known_before]
        if again:
            say(f"  of which had no location before: {again}")
        fully_unclassified = new_rows[
            (new_rows[LOCATION_COLUMNS] == UNCLASSIFIED).all(axis=1)
        ]
        say(f"  of which fully unclassified: {fully_unclassified['nzgd_id'].tolist()}")
    if added_ids:
        say(f"IDs added since previous index ({len(added_ids)}): {added_ids[:50]}")
    if changed:
        say("Catalog-column changes since previous index (column: changed IDs):")
        for col, ids in changed.items():
            shown = ids if len(ids) <= 20 else ids[:20] + ["..."]
            say(f"  {col}: {shown}")
    say("NaN model-value counts:")
    say(index_df[MODEL_COLUMNS].isna().sum().to_string())
