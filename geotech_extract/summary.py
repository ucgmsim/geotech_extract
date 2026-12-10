"""Write the summary of a build: one row for each record of the record index.

The summary is a report for people and for the map of the records: what
the curated database holds of each record of the source, with the place
names and the model values of the site context, and the columns of the
catalog beside them. A record of the index that the database holds no
data of has a row that says so.

Where it sits in a run: ``gex summary`` calls :func:`write_summary` (through
:func:`geotech_extract.pipeline.summarise`), which writes
``reports/record_summary.csv``. It reads the curated database through
:mod:`geotech_extract.read`, the site context, and the record index.

When you would change it: when the summary should carry another column.
docs/tasks/trace-a-value.md, section 11, says where each column comes from.

Be careful: the summary is handed to researchers. Its columns (``COLUMNS``),
their order and the words of ``availability`` are public: do not rename or
change them. ``tests/test_summary.py`` pins the columns and their order.

The details follow. It chooses the values beside a sounding (the
groundwater level, the predrill depth, ...) again, once for each record,
among the record's own sheets (:func:`_chosen`, with
:func:`geotech_extract.curate.values.among`): its soundings, with their
values in ``cpt`` as curation left them; its sheets of values; and the
sheets of the copies folded within the record. It weighs no sheet of a
record merged into it: not its sheets of values, nor the sheet of any of its
soundings or copies. The value of a copy that a merge folded can still come
in through a sounding's value in ``cpt``. So a value of the summary can
differ from the value in the table ``cpt``, also in a record of one
sounding: the summary and curation follow two rules
(``docs/tasks/trace-a-value.md``, sections 9 and 11).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from geotech_extract import read
from geotech_extract.curate import picture, values
from geotech_extract.curate.picture import VALUE_COLUMNS, Sheet, natural
from geotech_extract.db import records as index_records
from geotech_extract.db import schema, shape
from geotech_extract.fileio import atomic_path, sha256_file
from geotech_extract.files.records import read_index

HAS_DATA = "has data"
MERGED = "merged"
REJECTED = "rejected"
NO_DATA = "no data"

_OF_THE_RECORD = (
    "source_type",
    "investigation_name",
    "latitude",
    "longitude",
    "investigation_date",
)
_COUNTS = (
    "sounding_count",
    "borehole_count",
    "vs_profile_count",
    "vp_profile_count",
    "dilatometer_test_count",
)
_OF_THE_BOREHOLE = {
    "hammer_efficiency_percent": "hammer_efficiency_percent",
    "borehole_diameter_mm": "borehole_diameter_mm",
    "casing_diameter_mm": "casing_diameter_mm",
    "borehole_measured_gwl_m": "measured_gwl_m",
}
"""The columns of the summary that are of a record's borehole, each with
the column of ``borehole`` it is."""

CARRIED = (
    "TypeDisplay",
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
    "nztm_y",
    "nztm_x",
)
"""The columns of the record index that the summary carries as they are."""

COLUMNS = (
    "source_record_id",
    "record_id",
    "availability",
    "source_status",
    "merged_into_source_record_id",
    *_OF_THE_RECORD,
    *_COUNTS,
    "min_depth_m",
    "max_depth_m",
    *VALUE_COLUMNS,
    *_OF_THE_BOREHOLE,
    "source_files",
    *shape.PLACE_COLUMNS,
    *(model.name for model in shape.MODELS),
    *CARRIED,
)
"""The columns of the summary, in their order."""


class SummaryError(RuntimeError):
    """Raised when the summary of the files given cannot be written."""


def _plain(frame: pd.DataFrame) -> list[dict[str, object]]:
    """Give the rows of a table with None for what is not given.

    Parameters
    ----------
    frame : pd.DataFrame
        A table read from a database.

    Returns
    -------
    list[dict[str, object]]
        Its rows, by column.
    """
    return frame.astype(object).where(frame.notna(), None).to_dict("records")


def _by_record(rows: Sequence[dict[str, object]]) -> dict[int, list[dict[str, object]]]:
    """Group rows by their record.

    Parameters
    ----------
    rows : Sequence[dict[str, object]]
        Rows with a ``record_id``.

    Returns
    -------
    dict[int, list[dict[str, object]]]
        The rows of each record, in the order given.
    """
    grouped: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(int(row["record_id"]), []).append(row)  # ty: ignore[invalid-argument-type]
    return grouped


def _chosen(sheets: Sequence[Sheet]) -> dict[str, object]:
    """Choose the values of a record among those of its sheets.

    Parameters
    ----------
    sheets : Sequence[Sheet]
        The sheets of one record, in the order of the source: its
        soundings, and the sheets of its files that state values and gave
        no trace.

    Returns
    -------
    dict[str, object]
        The value of each of ``VALUE_COLUMNS`` that a sheet states,
        chosen as the extraction chooses among the files of a record.
    """
    chosen: dict[str, object] = {}
    for choice in values.among(sheets, lambda sheet: sheet.values).values():
        chosen.update(choice.values)
    return chosen


@dataclass(frozen=True)
class _Curated:
    """What the summary reads of the curated database and its site context.

    Attributes
    ----------
    records : list[dict[str, object]]
        Every record, as :func:`geotech_extract.read.records` gives it.
    soundings : dict[int, list[dict[str, object]]]
        The soundings of each record.
    boreholes : dict[int, list[dict[str, object]]]
        The boreholes of each record.
    profiles : dict[int, list[dict[str, object]]]
        The velocity profiles of each record.
    dilatometers : dict[int, list[dict[str, object]]]
        The dilatometer tests of each record.
    names : dict[object, dict[str, object]]
        The place names of each record, by its ``record_id``.
    models : dict[object, dict[str, object]]
        The model values of each record, by its ``record_id``.
    sheets : dict[int, list[Sheet]]
        The sheets of each record, except those of a sounding that curation
        left out.
    rejected : dict[object, object]
        The ``record_id`` of each rejected record, by its NZGD id.
    """

    records: list[dict[str, object]]
    soundings: dict[int, list[dict[str, object]]]
    boreholes: dict[int, list[dict[str, object]]]
    profiles: dict[int, list[dict[str, object]]]
    dilatometers: dict[int, list[dict[str, object]]]
    names: dict[object, dict[str, object]]
    models: dict[object, dict[str, object]]
    sheets: dict[int, list[Sheet]]
    rejected: dict[object, object]


def _read_curated(curated: Path, site_context: Path) -> _Curated:
    """Read what the summary needs of the curated database and its site context.

    Parameters
    ----------
    curated : Path
        The curated database.
    site_context : Path
        The site context of the same build.

    Returns
    -------
    _Curated
        What was read. The database is closed again.

    Raises
    ------
    SummaryError
        If the databases cannot be opened (:func:`geotech_extract.read.open_database`).
    """
    try:
        con = read.open_database(curated, site_context)
    except read.ReadError as error:
        raise SummaryError(str(error)) from error
    try:
        records = _plain(read.records(con))
        soundings = _by_record(_plain(read.soundings(con)))
        boreholes = _by_record(_plain(read.boreholes(con)))
        profiles = _by_record(_plain(read.velocity_profiles(con)))
        dilatometers = _by_record(_plain(read.dilatometer_tests(con)))
        names = {row["record_id"]: row for row in _plain(read.place_names(con))}
        models = {row["record_id"]: row for row in _plain(read.model_values(con))}
        # A sounding that curation left out has no row, and its findings
        # would read as those of a sheet that gave no trace: what such a
        # sheet states is let go of with it, as curation does.
        # reading_key is what the registry of ids knows a reading by: for a
        # sounding, the JSON list [file, sheet, ""]. Its first two items
        # are the file and the sheet of the sounding.
        left_out = set()
        for record_id, key in con.execute(
            "SELECT j.record_id, g.reading_key FROM rejected_test j"
            " JOIN id_registry g ON g.kind = j.test_kind AND g.id = j.test_id"
            " WHERE j.test_kind = ?",
            (shape.CPT,),
        ):
            file, sheet = json.loads(key)[:2]
            left_out.add((record_id, file, sheet))
        sheets: dict[int, list[Sheet]] = {}
        for sheet in picture.read_sheets(con):
            place = (sheet.record_id, sheet.source_file, sheet.source_sheet or "")
            if sheet.cpt_id is None and place in left_out:
                continue
            sheets.setdefault(sheet.record_id, []).append(sheet)
        rejected = {
            number: record_id
            for number, record_id in con.execute(
                "SELECT g.source_record_id, j.record_id FROM rejected_record j"
                " JOIN id_registry g ON g.kind = 'record' AND g.id = j.record_id"
            )
        }
    finally:
        con.close()
    return _Curated(
        records=records,
        soundings=soundings,
        boreholes=boreholes,
        profiles=profiles,
        dilatometers=dilatometers,
        names=names,
        models=models,
        sheets=sheets,
        rejected=rejected,
    )


def _refuse_another_index(
    curated: Path,
    index: Path,
    by_number: dict[str, dict[str, object]],
    listed: pd.DataFrame,
) -> None:
    """Refuse a record index that is not the one the database was built from.

    Parameters
    ----------
    curated : Path
        The curated database.
    index : Path
        The record index given.
    by_number : dict[str, dict[str, object]]
        The records of the database, by their NZGD id.
    listed : pd.DataFrame
        The rows of the index.

    Raises
    ------
    SummaryError
        If the index lacks a record that the database holds, or is not, by
        its SHA-256, the index that ``build_info.catalog`` of the database
        names.
    """
    missing = sorted(
        set(by_number) - {str(int(number)) for number in listed["nzgd_id"]}, key=natural
    )
    if missing:
        raise SummaryError(
            f"{index} lacks records that {curated} holds, so it is not the index "
            f"the database was built from: {', '.join(missing[:20])}"
        )
    # One made again since lists the records of the database and more, or
    # the same records otherwise: each row would mix the two catalogs.
    _, _, built_from = schema.read_build_info(curated).catalog.rpartition(" sha256:")
    if sha256_file(index) != built_from:
        raise SummaryError(
            f"{index} is not the record index that {curated} was built from (its"
            " build_info.catalog names that one by its SHA-256): build the"
            " databases again from this index (gex extract, gex build-db, gex"
            " curate)"
        )


def _depths(of_the_soundings: list[dict[str, object]]) -> tuple[object, object]:
    """Give the shallowest and the deepest depth of a record's soundings.

    Parameters
    ----------
    of_the_soundings : list[dict[str, object]]
        The soundings of a record.

    Returns
    -------
    tuple[object, object]
        The smallest ``min_depth_m`` and the largest ``max_depth_m`` of
        the soundings that have one; None where none has.
    """
    shallowest = min(
        (  # ty: ignore[invalid-argument-type]
            sounding["min_depth_m"]
            for sounding in of_the_soundings
            if sounding["min_depth_m"] is not None
        ),
        default=None,
    )
    deepest = max(
        (  # ty: ignore[invalid-argument-type]
            sounding["max_depth_m"]
            for sounding in of_the_soundings
            if sounding["max_depth_m"] is not None
        ),
        default=None,
    )
    return shallowest, deepest


def _source_files(
    tests: Sequence[dict[str, object]], sheets: Sequence[Sheet]
) -> str | None:
    """Name the files of a record's tests and sheets, each once.

    Parameters
    ----------
    tests : Sequence[dict[str, object]]
        The record's soundings, boreholes, velocity profiles and dilatometer
        tests, in that order.
    sheets : Sequence[Sheet]
        The record's sheets; none for a merged record.

    Returns
    -------
    str or None
        The files joined by ``"; "``, in the order first met; None where
        there is none.
    """
    # A borehole names, besides the file of its reading, the files
    # its tests and its layers were taken from: another of the
    # record's, or one of a record merged into it.
    files = []
    for test in tests:
        for file in (
            test["source_file"],
            test.get("spt_source_file"),
            test.get("soil_source_file"),
        ):
            if file is not None:
                files.append(str(file))
    for sheet in sheets:
        files.append(sheet.source_file)
    return "; ".join(dict.fromkeys(files)) or None


def _row_of_record(
    of_the_index: pd.Series,
    by_number: dict[str, dict[str, object]],
    held: _Curated,
    carried: list[str],
) -> dict[str, object]:
    """Make the row of the summary of one record of the index.

    Parameters
    ----------
    of_the_index : pd.Series
        The row of the record in the record index.
    by_number : dict[str, dict[str, object]]
        The records of the database, by their NZGD id.
    held : _Curated
        What the databases hold.
    carried : list[str]
        The columns of ``CARRIED`` that the index has.

    Returns
    -------
    dict[str, object]
        The row, by ``COLUMNS``.
    """
    number = str(int(of_the_index["nzgd_id"]))
    # What the index says, of a record the database may hold nothing of:
    # the build never read it, and nothing of it is refused here. The
    # summary shows no time of a record, and a state that is not known
    # gives no status.
    described = index_records.listed(of_the_index)
    row: dict[str, object] = dict.fromkeys(COLUMNS)
    row["source_record_id"] = number
    row["availability"] = NO_DATA
    row["source_status"] = index_records.status_of(of_the_index)
    row.update({column: described[column] for column in _OF_THE_RECORD})
    row.update(dict.fromkeys(_COUNTS, 0))
    row.update({column: of_the_index[column] for column in carried})
    record = by_number.get(number)
    if record is None and number in held.rejected:
        row["record_id"] = held.rejected[number]
        row["availability"] = REJECTED
    if record is not None:
        record_id = int(record["record_id"])  # ty: ignore[invalid-argument-type]
        row["record_id"] = record_id
        row["source_status"] = record["source_status"]
        row.update({column: record[column] for column in _OF_THE_RECORD})
        into = record["merged_into_source_record_id"]
        row["availability"] = HAS_DATA if into is None else MERGED
        row["merged_into_source_record_id"] = into
        of_the_soundings = held.soundings.get(record_id, [])
        of_the_boreholes = held.boreholes.get(record_id, [])
        of_the_profiles = held.profiles.get(record_id, [])
        of_the_dilatometers = held.dilatometers.get(record_id, [])
        row["sounding_count"] = len(of_the_soundings)
        row["borehole_count"] = len(of_the_boreholes)
        row["vs_profile_count"] = sum(
            profile["wave_type"] == "S" for profile in of_the_profiles
        )
        row["vp_profile_count"] = sum(
            profile["wave_type"] == "P" for profile in of_the_profiles
        )
        row["dilatometer_test_count"] = len(of_the_dilatometers)
        if of_the_soundings:
            # Of the soundings that have a depth; where none has, the
            # record has none, as a record without a sounding.
            shallowest, deepest = _depths(of_the_soundings)
            row["min_depth_m"] = shallowest
            row["max_depth_m"] = deepest
        if into is None:
            row.update(_chosen(held.sheets.get(record_id, [])))
        if of_the_boreholes:
            row.update(
                {
                    column: of_the_boreholes[0][of]
                    for column, of in _OF_THE_BOREHOLE.items()
                }
            )
        # The files of the sheets are named only for a record that was not
        # merged, as its values are chosen only then (above).
        of_the_sheets = []
        if into is None:
            of_the_sheets = held.sheets.get(record_id, [])
        row["source_files"] = _source_files(
            [
                *of_the_soundings,
                *of_the_boreholes,
                *of_the_profiles,
                *of_the_dilatometers,
            ],
            of_the_sheets,
        )
        if record_id in held.names:
            row.update(
                {
                    column: held.names[record_id][column]
                    for column in shape.PLACE_COLUMNS
                }
            )
        if record_id in held.models:
            row.update(
                {
                    model.name: held.models[record_id][model.name]
                    for model in shape.MODELS
                }
            )
    return row


def write_summary(curated: Path, site_context: Path, index: Path, summary: Path) -> int:
    """Write the summary of a build.

    Parameters
    ----------
    curated : Path
        The curated database.
    site_context : Path
        The site context of the same build.
    index : Path
        The record index the databases were built from: it is refused if it
        is another.
    summary : Path
        The CSV file to write. One that is there is replaced when the new
        one is complete.

    Returns
    -------
    int
        The number of rows written: one for each record of the index, in
        its order.

        ``availability`` says what the database holds of the record:
        ``has data`` (a sounding, a borehole, a velocity profile, a
        dilatometer test, or a value stated in its files); ``merged``
        (another record holds its data; ``merged_into_source_record_id``
        gives the NZGD id of that record); ``rejected`` (every test of it was
        left out); or ``no data``.

        ``source_status`` is empty for a record of which the database
        holds nothing and whose state in the index is not known.

        The counts are of the tests the record holds now. The depths are
        those of its soundings.

        The values beside a sounding are chosen among the record's own
        sheets (its soundings, with their values in ``cpt``; its sheets of
        values; and the sheets of the copies folded within the record,
        which come in as sheets with no trace), as the extraction chooses
        among the files of a record. The values of a sounding that
        curation left out are not among them, nor any sheet of a record
        merged into this one (its sheets of values, the sheets of its
        soundings and copies): the value of a copy that a merge folded
        comes in only through a sounding's value in ``cpt``.

        The files are those of the record's tests (for a borehole, also the
        files its tests and its layers were taken from) and those of its
        sheets of values, each named once.

    Raises
    ------
    SummaryError
        If ``curated`` is not the curated database of a build, the site
        context is not of the same build, the database holds records of
        more than one source, or the index lacks a record that the
        database holds or is not, by its SHA-256, the index that
        ``build_info.catalog`` of the database names. Nothing is written.
    """
    schema.require(
        curated,
        shape.CURATED,
        needed_for="the summary is of the curated database",
        error=SummaryError,
    )
    held = _read_curated(curated, site_context)
    sources = sorted({str(record["source"]) for record in held.records})
    if len(sources) > 1:
        raise SummaryError(
            f"{curated} holds records of the sources {', '.join(sources)}; the "
            "summary is of the index of one source"
        )
    by_number = {str(record["source_record_id"]): record for record in held.records}
    listed = read_index(index, empty_only=True)
    _refuse_another_index(curated, index, by_number, listed)
    carried = [column for column in CARRIED if column in listed.columns]
    rows = []
    for _, of_the_index in listed.iterrows():
        rows.append(_row_of_record(of_the_index, by_number, held, carried))
    summary.parent.mkdir(parents=True, exist_ok=True)
    table = pd.DataFrame(rows, columns=pd.Index(COLUMNS))
    for column in ("record_id", *_COUNTS):
        table[column] = table[column].astype("Int64")
    with atomic_path(summary) as temporary:
        table.to_csv(temporary, index=False)
    return len(table)
