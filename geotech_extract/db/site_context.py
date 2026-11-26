"""Build the site context of a build: where each record is, and what models say there.

The site context is a database of its own, so that a change in a model or
in a boundary never changes the database of the tests. It holds, for each
record that the as-extracted database of the same build holds, the names
of its place and the value of each model at it, as the record index gives
them, and for each model the raster file its values were sampled from.
"""

import math
import sqlite3
from collections.abc import Mapping
from pathlib import Path

import pandas as pd

from geotech_extract.db import schema, shape
from geotech_extract.db.assemble import BuildError
from geotech_extract.db.soundings import RecordRefs
from geotech_extract.fileio import atomic_path, sha256_file

NOT_NAMED = "unclassified"
"""The word the record index writes where the boundaries give no name."""

PLACE_COLUMNS = tuple(
    column.name
    for column in shape.table("record_place_name").columns
    if column.name != "record_id"
)
"""The names of a place, from the widest to the narrowest; the record index
has a column of each."""


def _name(cell: object) -> str | None:
    """Give a place name of the index, or None where it gives none.

    Parameters
    ----------
    cell : object
        A cell of a column of place names.

    Returns
    -------
    str or None
        The name without the spaces around it; None for an empty cell and
        for the word that the index writes where the boundaries give no
        name.
    """
    if cell is None or cell is pd.NA:
        return None
    if isinstance(cell, float) and math.isnan(cell):
        return None
    text = str(cell).strip()
    return None if not text or text == NOT_NAMED else text


def _value(cell: object) -> float | None:
    """Give a value of a model, or None where the index gives none.

    Parameters
    ----------
    cell : object
        A cell of a column of model values.

    Returns
    -------
    float or None
        The value if it is a finite number.
    """
    if cell is None or cell is pd.NA:
        return None
    number = float(cell)  # ty: ignore[invalid-argument-type]
    return number if math.isfinite(number) else None


def build(
    database: Path,
    index: pd.DataFrame,
    records: RecordRefs,
    rasters: Mapping[str, Path],
    build: schema.BuildInfo,
) -> dict[str, int]:
    """Build the site context database.

    It is built whole under a temporary name and takes its place only when
    it is complete and has passed its own checks.

    Parameters
    ----------
    database : Path
        Where the database goes. One that is there is replaced, whole,
        when the new one is complete.
    index : pd.DataFrame
        The record index: a column of each place name and of each model's
        values.
    records : RecordRefs
        The records of the build's as-extracted database, by their number
        in the source. Only they have rows.
    rasters : Mapping[str, Path]
        The raster file of each model, by the model's name. A model
        without one has no row, and no value.
    build : BuildInfo
        What the database says about how it was built: that of the
        as-extracted database of the same build.

    Returns
    -------
    dict[str, int]
        The number of rows of each of the three tables.

    Raises
    ------
    ValueError
        If a raster is given for a model that is not one of
        ``shape.MODELS``. Nothing is written.
    FileNotFoundError
        If a raster is not there. The database that was there stays.
    BuildError
        If the database that was built holds a value of another type than
        its column declares, or a row that names a row that does not
        exist. The database that was there stays.
    """
    unknown = sorted(set(rasters) - {model.name for model in shape.MODELS})
    if unknown:
        raise ValueError(
            f"a raster is given for a model that is not known: {', '.join(unknown)}; "
            f"the models are {', '.join(model.name for model in shape.MODELS)}"
        )
    models = [model for model in shape.MODELS if model.name in rasters]
    rows = index[index["nzgd_id"].isin(list(records))]
    places, values = [], []
    for _, row in rows.iterrows():
        record_id = records[int(row["nzgd_id"])][0]
        names = [_name(row.get(column)) for column in PLACE_COLUMNS]
        if any(name is not None for name in names):
            places.append((record_id, *names))
        for model in models:
            value = _value(row.get(model.index_column))
            if value is not None:
                values.append((record_id, model.name, value))
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        schema.create(temporary, shape.SITE_CONTEXT, build)
        connection = sqlite3.connect(temporary)
        try:
            # The file is new and takes its place only when complete, so
            # nothing is lost by writing it without a journal.
            connection.execute("PRAGMA journal_mode = OFF")
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute("PRAGMA foreign_keys = ON")
            # One raster gives the values of two models.
            hashes = {
                path: sha256_file(path)
                for path in dict.fromkeys(rasters[model.name] for model in models)
            }
            with connection:
                connection.executemany(
                    "INSERT INTO model (model, quantity, unit, citation,"
                    " raster_file, raster_sha256) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (
                            model.name,
                            model.quantity,
                            model.unit or None,
                            model.citation,
                            rasters[model.name].name,
                            hashes[rasters[model.name]],
                        )
                        for model in models
                    ],
                )
                connection.executemany(
                    "INSERT INTO record_place_name (record_id,"
                    f" {', '.join(PLACE_COLUMNS)}) VALUES (?, ?, ?, ?, ?)",
                    places,
                )
                connection.executemany(
                    "INSERT INTO record_model_value (record_id, model, value)"
                    " VALUES (?, ?, ?)",
                    values,
                )
            faults = schema.type_faults(connection)
            orphans = connection.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            connection.close()
        if faults or orphans:
            raise BuildError(
                "the site context that was built does not hold to its shape: "
                f"columns of another type {faults[:10]}; rows that name a row "
                f"that does not exist {orphans[:10]}"
            )
    return {
        "record_place_name": len(places),
        "model": len(models),
        "record_model_value": len(values),
    }
