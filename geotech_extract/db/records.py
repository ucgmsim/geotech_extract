"""Load the records of the index into a database of the new shape.

A record has a row if a file of it gave data. What the row holds is taken
from the columns of the index that say what and where the investigation is;
the free text of a catalog (its remarks, its descriptions of the location)
is never read. The registry of ids knows a record by its source, its number
there and the time the source says it was created (:func:`utc`); a time
that does not say its offset from UTC stops the load.

Where it sits in a run: ``gex build-db`` calls :func:`load` first of the
loaders (``assemble.build``), and has the registry number the records. The
other loaders, and ``site_context.build``, find the ``record_id`` of each
record in the :data:`RecordRefs` that it gives (some through
:func:`record_of`). ``gex summary`` reads what the index says of a record
here too (:func:`listed`, :func:`status_of`).

When you would change it: when the record index gains a column that
``record`` should hold, or the source writes a time, a day or a state in
another form. Why a record is known as it is: docs/methods/the-ids.md,
rule 3.

Be careful: what the registry knows a record by (``RecordRef.known_by``)
gives every record its id. A record has no fingerprint, so a change of
what it is known by retires the id of every record and gives new ones
(docs/methods/the-ids.md, "What it cannot do"). ``tests/db/test_records.py``
holds that the free text of the catalog never enters.
"""

import math
import re
import sqlite3
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any, NamedTuple

import pandas as pd

from geotech_extract.cells import given, strict_number
from geotech_extract.db import schema, shape
from geotech_extract.db.registry import Reading, Registry
from geotech_extract.inputs import InputError
from geotech_extract.times import utc_of


class RecordRef(NamedTuple):
    """A record that has a row.

    Attributes
    ----------
    record_id : int
        Its ``record_id``.
    known_by : tuple[str, str, str]
        What the registry knows it by: its source, its id in the source and
        the time the source says it was created.
    """

    record_id: int
    known_by: tuple[str, str, str]


RecordRefs = Mapping[int, RecordRef]
"""For each record's number in its source: its ``record_id`` and what the
registry knows the record by (source, id in the source, time created)."""


def record_of(records: RecordRefs, number: int, what: str) -> RecordRef:
    """Give a record that has a row, or refuse what is of one that has none.

    Parameters
    ----------
    records : RecordRefs
        The records that have a row, by their number in the source.
    number : int
        The number of a record in its source.
    what : str
        What is of the record, for the refusal (``a trace``).

    Returns
    -------
    RecordRef
        The record.

    Raises
    ------
    InputError
        If the record has no row.
    """
    if number not in records:
        raise InputError(f"{what} is of record {number}, which has no row")
    return records[number]


_STATUS_OF = {
    "Published": shape.LISTED,
    "no_longer_in_nzgd": shape.NO_LONGER_LISTED,
}
"""The status of a record for each state the index gives it."""

_EARLIEST_YEAR = 1900
"""A day before this year is a placeholder of the source, not a day."""

_FRACTION = re.compile(r"\.(\d{6})\d*")
_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def utc(listed: object) -> str | None:
    """Write a time of a source in UTC.

    Parameters
    ----------
    listed : object
        A time as a source lists it, with its offset from UTC or a ``Z``
        (``2024-10-17T11:49:08.2+12:00``, ``2026-11-10T00:59:55.9324762Z``).

    Returns
    -------
    str or None
        The time as ``YYYY-MM-DDTHH:MM:SSZ``, without the fraction of its
        second, the year in four digits (:func:`geotech_extract.times.utc_of`);
        None if none is given, and for a time that no time in UTC can be
        (the year 1 east of UTC, the year 9999 west of it): the placeholder
        of a time never set, which the sync reads as no time too
        (:func:`geotech_extract.times.utc_of_listed`).

    Raises
    ------
    ValueError
        If the time has neither: a record is known by the time it was
        created, and a guess at its zone would be a guess at the record.
    """
    text = given(listed)
    if text is None:
        return None
    # No more of a fraction than a datetime holds, and an offset in digits.
    text = _FRACTION.sub(r".\1", str(text)).replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise InputError(
            f"the time {listed!r} does not say its offset from UTC, so it is not "
            "known what moment it is"
        )
    try:
        return utc_of(moment)
    except OverflowError:
        return None


def day(listed: object) -> str | None:
    """Give the day of a time as the source writes it.

    Parameters
    ----------
    listed : object
        A day or a time as a source lists it.

    Returns
    -------
    str or None
        The day as ``YYYY-MM-DD``, as written (the day where the
        investigation was made, not the day in UTC); None if none is
        given, and for a day before 1900, which is a placeholder.
    """
    text = given(listed)
    found = None if text is None else _DAY.match(str(text))
    if found is None or int(found.group(1)) < _EARLIEST_YEAR:
        return None
    return found.group(0)


def _place(
    row: Mapping[str, Any] | pd.Series,
) -> tuple[float | None, float | None, str | None, float | None]:
    """Give the place of a record and where it came from.

    Parameters
    ----------
    row : Mapping[str, Any] or pd.Series
        A row of the index.

    Returns
    -------
    tuple[float | None, float | None, str | None, float | None]
        The latitude and longitude, where they came from, and how far
        they are from the listed northing and easting where the source
        lists both. All None for a record with no place.
    """
    origin = given(row.get("position_origin"))
    latitude, longitude = (
        strict_number(row.get("Latitude")),
        strict_number(row.get("Longitude")),
    )
    if origin is None or latitude is None or longitude is None:
        return None, None, None, None
    discrepancy = None
    if origin == shape.LISTED_LATITUDE_AND_LONGITUDE:
        listed = [strict_number(row.get(name)) for name in ("Northings", "Eastings")]
        worked_out = [strict_number(row.get(name)) for name in ("nztm_y", "nztm_x")]
        if all(listed) and all(part is not None for part in worked_out):
            discrepancy = math.hypot(
                listed[0] - worked_out[0],  # ty: ignore[unsupported-operator]
                listed[1] - worked_out[1],  # ty: ignore[unsupported-operator]
            )
    return latitude, longitude, origin, discrepancy


def status_of(row: Mapping[str, Any] | pd.Series) -> str | None:
    """Give whether the source lists a record still, by the state the index gives.

    Parameters
    ----------
    row : Mapping[str, Any] or pd.Series
        A row of the index.

    Returns
    -------
    str or None
        ``record.source_status`` of the record; None for a state that is not
        known. A record whose catalog gives it no state is listed: the
        catalog, by holding it, says that it lists it.
    """
    return _STATUS_OF.get(given(row.get("State")) or "Published")


def listed(row: Mapping[str, Any] | pd.Series) -> dict[str, object]:
    """Give what the index says of a record, but its times and whether it is listed.

    Parameters
    ----------
    row : Mapping[str, Any] or pd.Series
        A row of the index.

    Returns
    -------
    dict[str, object]
        The type of the record, its name, its place and where the place
        came from, and its day, by the names of the columns of ``record``.
        None where the index gives nothing.
    """
    source_type = given(row.get("Type"))
    latitude, longitude, origin, discrepancy = _place(row)
    return {
        "source_type": None if source_type is None else str(source_type),
        "investigation_name": given(row.get("InvestigationId")),
        "latitude": latitude,
        "longitude": longitude,
        "position_origin": origin,
        "position_discrepancy_m": discrepancy,
        "investigation_date": day(row.get("EndDate")),
    }


def described(row: Mapping[str, Any] | pd.Series) -> dict[str, object]:
    """Give what the index says of a record, as a database holds it.

    Parameters
    ----------
    row : Mapping[str, Any] or pd.Series
        A row of the index.

    Returns
    -------
    dict[str, object]
        The type of the record, its name, its place and where the place
        came from, its day, the times the source created and last changed
        it, and whether the source lists it still: the columns of
        ``record`` that come from the index, by their names. None where
        the index gives nothing.

    Raises
    ------
    ValueError
        If the record is in a state that is not known, or a time does not
        say its offset from UTC. A record whose catalog gives it no state
        is listed.
    """
    status = status_of(row)
    if status is None:
        raise InputError(
            f"record {given(row.get('nzgd_id'))} is in a state that is not known: "
            f"{given(row.get('State'))!r}"
        )
    return {
        **listed(row),
        "source_created_at": utc(row.get("CreatedOn")),
        "source_modified_at": utc(row.get("LastModifiedOn")),
        "source_status": status,
    }


def load(
    connection: sqlite3.Connection,
    index: pd.DataFrame,
    with_data: Collection[int],
    registry: Registry,
    build_id: str,
    source: str,
) -> RecordRefs:
    """Write the records that have data into a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape. The caller commits.
    index : pd.DataFrame
        The record index.
    with_data : Collection[int]
        The numbers, in the source, of the records of which a file gave a
        trace, a borehole, a velocity profile, a dilatometer test or a
        finding.
    registry : Registry
        The registry that numbers the records. A record is known by its
        source, its number in it and the time the source says it was
        created.
    build_id : str
        The id of the build.
    source : str
        The name of the source of the index.

    Returns
    -------
    RecordRefs
        For each record written, by its number in the source: its
        ``record_id`` and what the registry knows it by.

    Raises
    ------
    ValueError
        If the index does not say where the places of its records came
        from (it was made by an earlier version), or a record is in a
        state that is not known, has no type, or has a time that does not
        say its offset from UTC. A record whose catalog gives it no state
        is listed.
    KeyError
        If a record with data is not in the index.
    """
    if "position_origin" not in index.columns:
        raise InputError(
            "the record index does not say where the place of each record came "
            "from: it was made by an earlier version of gex; run `gex index` again"
        )
    rows = index[index["nzgd_id"].isin(list(with_data))].sort_values("nzgd_id")
    missing = sorted(set(with_data) - set(rows["nzgd_id"].astype(int)))
    if missing:
        raise InputError(
            f"results exist for records that the index does not hold: {missing[:20]}"
        )
    # One dict for each row, made once: a row of pandas (``iterrows``) is
    # slow to make, and every value is the same.
    listed = rows.to_dict("records")
    known_by = [
        (source, str(int(row["nzgd_id"])), utc(row.get("CreatedOn")) or "")
        for row in listed
    ]
    ids = registry.number(
        [Reading("record", record, ()) for record in known_by], build_id
    )
    refs = {}
    for record_id, record, row in zip(ids, known_by, listed, strict=True):
        of_the_index = described(row)
        if of_the_index["source_type"] is None:
            raise InputError(f"record {record[1]} has no type in the index")
        connection.execute(
            schema.insert_sql(
                "record", ("record_id", "source", "source_record_id", *of_the_index)
            ),
            (record_id, source, record[1], *of_the_index.values()),
        )
        refs[int(row["nzgd_id"])] = RecordRef(record_id, record)
    return refs
