"""Read the value of each model raster at the place of each record.

:func:`sample_model_columns` gives the five model columns of the record
index (``MODEL_COLUMNS``): the groundwater depth of two models, the standard
deviation of one of them, and Vs30 of Foster (2019) with the standard
deviation of its ln. The rasters are GeoTIFF files. Each is opened once, and
each of its bands is read at the records' points (NZTM), taken into the
raster's own coordinate system first. A nodata value, a masked value or a
point outside the raster gives NaN, never a number.

Where it sits in a run: in ``gex index``, ``pipeline.build_index`` names
the rasters from ``[context.models]`` (:class:`ModelRasters`), and
``record_index.build_record_index`` calls :func:`sample_model_columns`.

When you would change it: when a model is added, or a raster holds its
values in other bands. ``_SOURCES`` names the raster and the band of each
column.

Be careful: the names of the columns are stored in the record index, and
``gex build-db`` reads them by the names in ``db.shape.MODELS``: a column
renamed or added here must be named there too.

The details follow. The index of the group's earlier code wrote the nodata
value of a raster (such as -32767) into its model columns, as if it were a
value; this module never lets one through. It took the place of the
sampling code that the earlier script put_nzgd_metadata.py held twice.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
import rasterio.warp
from rasterio.crs import CRS

from geotech_extract.errors import PipelineError

# Each model column, with the field of ModelRasters that names its raster and
# the band of that raster it is sampled from, in the order of the columns.
_SOURCES = (
    ("model_gwl_westerhoff_2018_m", "westerhoff_2018_gwl", 1),
    ("model_gwl_nlm_2025_m", "nlm_2025_gwd", 1),
    ("model_gwl_nlm_2025_stddev_m", "nlm_2025_gw_std", 1),
    ("model_vs30_foster_2019_m_per_s", "foster_2019_vs30", 1),
    ("model_vs30_stddev_foster_2019_ln", "foster_2019_vs30", 2),
)
MODEL_COLUMNS = [column for column, _, _ in _SOURCES]
# The system of the points: New Zealand Transverse Mercator 2000.
_NZTM = CRS.from_epsg(2193)


@dataclass(frozen=True)
class ModelRasters:
    """The model GeoTIFFs that are sampled at record locations.

    Each raster is sampled in the coordinate system it states.

    Parameters
    ----------
    westerhoff_2018_gwl : Path
        The raster sampled for ``model_gwl_westerhoff_2018_m``.
    nlm_2025_gwd : Path
        The raster sampled for ``model_gwl_nlm_2025_m``.
    nlm_2025_gw_std : Path
        The raster sampled for ``model_gwl_nlm_2025_stddev_m``.
    foster_2019_vs30 : Path
        The raster whose band 1 is sampled for
        ``model_vs30_foster_2019_m_per_s`` and whose band 2 is sampled for
        ``model_vs30_stddev_foster_2019_ln``.
    """

    westerhoff_2018_gwl: Path
    nlm_2025_gwd: Path
    nlm_2025_gw_std: Path
    foster_2019_vs30: Path


def sample_band(raster_path: Path, xy_pairs: list, band: int = 1) -> list:
    """Sample one raster band at (easting, northing) points.

    Parameters
    ----------
    raster_path : Path
        GeoTIFF path. It must state its coordinate system; the points are
        taken into it.
    xy_pairs : list
        Sequence of (x, y) = (easting, northing) tuples with finite values,
        in NZTM (EPSG:2193).
    band : int
        1-based band index.

    Returns
    -------
    list
        One float per point; NaN for nodata, masked, or out-of-bounds samples.

    Raises
    ------
    PipelineError
        If the raster states no coordinate system.
    """
    return sample_bands(raster_path, xy_pairs, [band])[0]


def sample_bands(raster_path: Path, xy_pairs: list, bands: list[int]) -> list[list]:
    """Sample bands of a raster at (easting, northing) points, opening it once.

    Each band is sampled in a pass of its own: rasterio masks a point
    outside the raster by the flags of all the bands asked together, so that
    a band without nodata asked beside one with it would be given a value
    there. Alone, such a point is masked whatever the band's flags.

    Parameters
    ----------
    raster_path : Path
        GeoTIFF path. It must state its coordinate system; the points are
        taken into it.
    xy_pairs : list
        Sequence of (x, y) = (easting, northing) tuples with finite values,
        in NZTM (EPSG:2193).
    bands : list[int]
        1-based band indexes.

    Returns
    -------
    list[list]
        For each band, one float per point; NaN for nodata, masked, or
        out-of-bounds samples.

    Raises
    ------
    PipelineError
        If the raster states no coordinate system.
    """
    with rasterio.open(raster_path) as ds:
        in_its_system = _in_the_system_of(ds, raster_path, xy_pairs)
        return [_sampled(ds, in_its_system, band) for band in bands]


def _in_the_system_of(
    ds: rasterio.DatasetReader, raster_path: Path, xy_pairs: list
) -> list:
    """Take NZTM points into the coordinate system of a raster.

    Parameters
    ----------
    ds : rasterio.DatasetReader
        The raster, open.
    raster_path : Path
        Its path, for the refusal.
    xy_pairs : list
        Sequence of (x, y) = (easting, northing) tuples in NZTM.

    Returns
    -------
    list
        The points as they are where the raster is in NZTM, so that their
        coordinates stay bit for bit; else the points in the raster's
        system, as (x, y) in its order of axes.

    Raises
    ------
    PipelineError
        If the raster states no coordinate system.
    """
    if ds.crs is None:
        raise PipelineError(
            f"{raster_path} states no coordinate system: the value of a model at "
            "a record's place cannot be found in it"
        )
    if ds.crs == _NZTM or not xy_pairs:
        return xy_pairs
    xs, ys = rasterio.warp.transform(
        _NZTM, ds.crs, [x for x, _ in xy_pairs], [y for _, y in xy_pairs]
    )
    return list(zip(xs, ys, strict=True))


def _sampled(ds: rasterio.DatasetReader, xy_pairs: list, band: int) -> list:
    """Sample one band of an open raster at (easting, northing) points.

    Parameters
    ----------
    ds : rasterio.DatasetReader
        The raster, open.
    xy_pairs : list
        Sequence of (x, y) = (easting, northing) tuples with finite values.
    band : int
        1-based band index.

    Returns
    -------
    list
        One float per point; NaN for nodata, masked, or out-of-bounds samples.
    """
    values = []
    nodata = ds.nodatavals[band - 1]
    for sample in ds.sample(xy_pairs, indexes=[band], masked=True):
        value = sample[0]
        if np.ma.is_masked(value):
            values.append(np.nan)
            continue
        value = float(value)
        if not np.isfinite(value) or (nodata is not None and value == nodata):
            values.append(np.nan)
        else:
            values.append(value)
    return values


def sample_model_columns(nztm_df: pd.DataFrame, rasters: ModelRasters) -> pd.DataFrame:
    """Sample all five model columns for a frame with `nztm_x`/`nztm_y`.

    Rows with missing NZTM coordinates get NaN in every model column.

    Parameters
    ----------
    nztm_df : pd.DataFrame
        A frame with the columns `nztm_x` (easting) and `nztm_y` (northing).
    rasters : ModelRasters
        The rasters to sample.

    Returns
    -------
    pd.DataFrame
        The five MODEL_COLUMNS, aligned to `nztm_df.index`.
    """
    out = pd.DataFrame(index=nztm_df.index, columns=MODEL_COLUMNS, dtype=float)
    valid = nztm_df["nztm_x"].notna() & nztm_df["nztm_y"].notna()
    if not valid.any():
        return out
    xy = list(zip(nztm_df.loc[valid, "nztm_x"], nztm_df.loc[valid, "nztm_y"]))
    # Each raster is opened once, in the order of its first column, and each
    # of its bands is sampled in a pass of its own.
    of_a_raster: dict[str, list[tuple[str, int]]] = {}
    for column, raster, band in _SOURCES:
        of_a_raster.setdefault(raster, []).append((column, band))
    for raster, columns in of_a_raster.items():
        sampled = sample_bands(
            getattr(rasters, raster), xy, [band for _, band in columns]
        )
        for (column, _), values in zip(columns, sampled, strict=True):
            out.loc[valid, column] = values
    return out
