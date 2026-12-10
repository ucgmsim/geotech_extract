"""Build the site context of a build: where each record is, and what models say there.

The site context is a database of its own, so that a change in a model or
in a boundary never changes the database of the tests. It holds, for each
record that the as-extracted database of the same build holds, the names
of its place and the value of each model at it, as the record index gives
them, and for each model the raster file its values were sampled from.

Where it sits in a run: ``gex build-db`` calls :func:`build` (through
:func:`geotech_extract.pipeline.build_databases`) after ``assemble.build``,
with the records that the as-extracted database holds. It takes the place
names and the values from the record index: ``gex index`` sampled the
values from the rasters, and here each raster is only hashed
(``model.raster_sha256``). ``gex combine`` and ``gex vs30`` read the
database it makes.

When you would change it: when the record index gains a place name or a
model; both are declared in ``db/shape.py`` (``PLACE_COLUMNS``,
``MODELS``).

Be careful: ``NOT_NAMED`` must be the word that ``context/location.py``
writes where no boundary names a place (``UNCLASSIFIED``);
``tests/db/test_site_context.py`` checks it.
"""

import math
from collections.abc import Mapping
from pathlib import Path

import pandas as pd

from geotech_extract.db import schema, shape
from geotech_extract.db.assemble import BuildError
from geotech_extract.db.records import RecordRefs
from geotech_extract.fileio import atomic_path, sha256_file

NOT_NAMED = "unclassified"
"""The word the record index writes where the boundaries give no name."""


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
        The value if it is a finite number; None for an empty cell, text
        of white space alone included, as :func:`_name` gives none.
    """
    if cell is None or cell is pd.NA:
        return None
    if isinstance(cell, str) and not cell.strip():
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
    for row in rows.to_dict("records"):
        record_id = records[int(row["nzgd_id"])].record_id
        names = [_name(row.get(column)) for column in shape.PLACE_COLUMNS]
        if any(name is not None for name in names):
            places.append((record_id, *names))
        for model in models:
            value = _value(row.get(model.index_column))
            if value is not None:
                values.append((record_id, model.name, value))
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        schema.create(temporary, shape.SITE_CONTEXT, build)
        connection = schema.open_new(temporary)
        try:
            # One raster gives the values of two models.
            hashes = {
                path: sha256_file(path)
                for path in dict.fromkeys(rasters[model.name] for model in models)
            }
            with connection:
                connection.executemany(
                    schema.insert_sql("model"),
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
                    schema.insert_sql("record_place_name"),
                    places,
                )
                connection.executemany(
                    schema.insert_sql("record_model_value"),
                    values,
                )
            faults, orphans = schema.shape_faults(connection)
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
