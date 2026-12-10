"""The catalog of records, written from what the store knows.

``gex index`` reads a catalog of the investigations (a gzipped CSV, one row a
record, 26 columns, the first ``Id``). :func:`write_catalog` writes one from
the store's known records, so that the sync needs no script outside the
package for it.

Where it sits in a run: in phase ``CATALOG``, ``_Running.carry_out`` in
``sync/run.py`` calls :func:`write_catalog`, which writes
``state/investigation_catalog.csv.gz``. The columns are ``CATALOG_FIELDS``
of ``catalog_columns.py``. When you would change it: when ``gex index``
needs the catalog written in another way.

Be careful: ``gex index`` reads this file, and ``db/records.py`` reads the
``State`` ``no_longer_in_nzgd`` (:data:`NO_LONGER_LISTED_STATE`) by its
words. The same content gives the same bytes. The tests are in
``tests/sync/test_catalog.py``.
"""

import csv
import gzip
import io
import logging
import math
from collections.abc import Iterator
from pathlib import Path

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.fileio import atomic_path
from geotech_extract.sync import model
from geotech_extract.sync.store import Store

logger = logging.getLogger(__name__)

NO_LONGER_LISTED_STATE = "no_longer_in_nzgd"
"""The ``State`` the catalog gives a record the source no longer lists."""


def _written(record_id: int, field: str, value: object) -> str:
    """Give the text a value is written as.

    Parameters
    ----------
    record_id : int
        The record, for the words of an error.
    field : str
        The field, for the words of an error.
    value : object
        The value as listed.

    Returns
    -------
    str
        The text of the field.

    Raises
    ------
    ValueError
        If the value is not a null, boolean, number or text, or is a number
        that is not finite.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"record {record_id}: {field} is not a finite number")
        return repr(value)
    if isinstance(value, str):
        return value
    raise ValueError(
        f"record {record_id}: {field} is a {type(value).__name__}, which the "
        "catalog cannot hold"
    )


def _rows(store: Store) -> Iterator[list[str]]:
    """Give the row of each known record, by id, as texts of the 26 fields.

    Parameters
    ----------
    store : Store
        The store.

    Yields
    ------
    list[str]
        A row.

    Raises
    ------
    ValueError
        If a record's fields lack one of the 26; the words name the record
        and the field.
    """
    for known in store.known_records():
        row = []
        for field in CATALOG_FIELDS:
            if field not in known.fields:
                raise ValueError(
                    f"record {known.record_id}: its fields have no {field}, one of"
                    " the 26 of the catalog"
                )
            if field == "State" and known.status == model.NOT_LISTED:
                row.append(NO_LONGER_LISTED_STATE)
            else:
                row.append(_written(known.record_id, field, known.fields[field]))
        yield row


def write_catalog(store: Store, path: Path) -> int:
    """Write the catalog of the records the store knows.

    The file is gzipped CSV with the 26 fields as its header (the first,
    ``Id``) and one row a record, by id. A record known as listed has the
    ``State`` the source listed for it; one known as not listed has
    ``no_longer_in_nzgd``. A null is an empty field, a boolean ``True`` or
    ``False``, an integer its digits, a float its shortest form that reads
    back the same (``repr``), and a text as it is, quoted where CSV needs it.
    Lines end ``\\n``. The gzip header holds no time and no name, so the same
    content gives the same bytes. The rows are written one at a time.

    Parameters
    ----------
    store : Store
        The store whose known records are written.
    path : Path
        Where the catalog goes. The file is written whole or not at all: an
        existing one is replaced only by a complete one.

    Returns
    -------
    int
        The number of rows written.

    Raises
    ------
    ValueError
        If a record's fields lack one of the 26, or a value is not a null,
        boolean, number or text; the words name the record and the field.
    """
    count = 0
    with (
        atomic_path(path) as temporary,
        temporary.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped,
        io.TextIOWrapper(
            zipped, encoding="utf-8", newline="", write_through=True
        ) as text,
    ):
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(CATALOG_FIELDS)
        for row in _rows(store):
            writer.writerow(row)
            count += 1
    logger.info("wrote the catalog of %d records to %s", count, path)
    return count
