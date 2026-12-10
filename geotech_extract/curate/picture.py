"""What curation reads of the as-extracted database.

Curation decides on a picture of the database held in memory: its records,
the sheets of its soundings, the readings of its boreholes, its velocity
profiles and its dilatometer tests. It does not hold the readings of the
soundings: :class:`Readings` reads a trace when a pass asks for it, and
keeps in memory only the traces used last (``_TRACES_KEPT``).

A *sheet* is what the passes weigh for a sounding: a sheet with a trace (a
sounding, with the values of its own sheet as its row holds them), or a
sheet that only gives values, which has no row of its own in a database.
The values of such a sheet are made from its findings as the extraction
makes those of a sounding's sheet.

Where it sits in a run: ``run._run_the_passes`` calls :func:`read` once, at
the start of ``gex curate``, makes one :class:`Readings` after the quality
filter, and takes the findings of a predrill depth for pass 2 from
:func:`findings_of_sheets`. ``gex summary`` reads the sheets here too
(``summary.py`` calls :func:`read_sheets`). The other modules of curation
take its kinds of things, such as ``Sheet`` and ``Record``. To make the
values of a sheet of values it calls ``supplemental_choice.choose`` of the
CPT stage, and to find the labels of a sheet's values,
``findings.is_the_value_of``.

When you would change it: when a pass needs something of
``as_extracted.db`` that the picture does not hold.

Be careful: the records and each kind of test are held in the order of the
source (:func:`source_order` and the orders made of it), never in the order
of the ids, and a tie in a decision of curation is broken by it;
``tests/curate/test_picture.py`` pins the orders. The values of a sheet of
values are made as the CPT stage makes those of a sounding's sheet: both
call ``supplemental_choice.choose``. Of the stages, this file may import
only ``cpt.supplemental`` and ``cpt.supplemental_choice``
(``tests/db/test_layers.py``).
"""

import hashlib
import re
import sqlite3
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

import numpy as np
from natsort import natsort_keygen

from geotech_extract.cpt import supplemental, supplemental_choice
from geotech_extract.curate.traces import coerce_to_float, trace_depth_extent
from geotech_extract.db import shape
from geotech_extract.db.findings import QUANTITY_OF, column_of, is_the_value_of
from geotech_extract.db.soundings import as_stored

VALUE_COLUMNS = (
    "measured_gwl_m",
    "measured_gwl_kind",
    "assumed_gwl_m",
    "assumed_gwl_kind",
    "collapse_depth_m",
    "predrill_depth_m",
    "cone_area_ratio",
    "termination_class",
    "termination_as_written",
)
"""The columns of ``cpt`` that hold the values beside a sounding."""

TRACE_COLUMNS = ("depth_m", "qc_mpa", "fs_mpa", "u2_mpa")
"""The columns of a trace, in the order of the columns of its array."""

_RECORD_COLUMNS = (
    "source",
    "source_record_id",
    "source_type",
    "investigation_name",
    "latitude",
    "longitude",
    "position_origin",
    "position_discrepancy_m",
    "investigation_date",
    "source_created_at",
    "source_modified_at",
    "source_status",
)
"""The columns of ``record`` that say something of the record."""

_OF_THE_READER = {words: name for name, words in QUANTITY_OF.items()}
"""The reader's name of each quantity of a finding of the database."""

_TRACES_KEPT = 4000
"""How many traces are kept in memory at once."""

_TESTS_KEPT = 50_000
"""How many readings of boreholes have their SPT tests kept in memory at once."""

natural = natsort_keygen()
"""The key of the natural order of names (``Raw9`` before ``Raw10``)."""

SheetKey = tuple[int, str, str]


@dataclass(frozen=True)
class Record:
    """A record, as far as curation looks at it.

    Attributes
    ----------
    record_id : int
        Its id.
    source : str
        The name of its source.
    number : str
        Its id in the source.
    name : str or None
        The source's name for the investigation.
    latitude : float or None
        Where it is; None if the source gives no place.
    longitude : float or None
        Where it is; None if the source gives no place.
    day : str or None
        The day the investigation ended.
    filled : int
        How many of the columns of its row are not empty.
    """

    record_id: int
    source: str
    number: str
    name: str | None
    latitude: float | None
    longitude: float | None
    day: str | None
    filled: int


@dataclass(frozen=True)
class Sheet:
    """A sheet of a record's files that gives a trace, values, or both.

    Attributes
    ----------
    record_id : int
        The record it was read under.
    source_file : str
        Its file.
    source_sheet : str or None
        Its name; None for a file without sheets.
    cpt_id : int or None
        The id of its sounding; None for a sheet that only gives values.
    trace_origin : str or None
        What kind of file the trace is from; None without a trace.
    values : Mapping[str, object]
        What the sheet itself states, by ``VALUE_COLUMNS``; None for a
        value it does not give.
    labels : Mapping[str, tuple[str, ...]]
        For each of those values, the labels, as written, of the findings
        of the sheet that hold it (:func:`geotech_extract.db.findings.is_the_value_of`):
        what the reader of the values ranks an area ratio and a reason by.
        A value no finding holds has none.
    """

    record_id: int
    source_file: str
    source_sheet: str | None
    cpt_id: int | None
    trace_origin: str | None
    values: Mapping[str, object]
    labels: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def key(self) -> SheetKey:
        """What tells the sheet from every other.

        Returns
        -------
        SheetKey
            The record it was read under, its file, and its name (empty
            for a file without sheets).
        """
        return (self.record_id, self.source_file, self.source_sheet or "")


@dataclass(frozen=True)
class Hole:
    """One reading of a borehole: what one file of a record gives of it.

    Attributes
    ----------
    borehole_id : int
        Its id.
    record_id : int
        The record it was read under.
    kind : str
        ``AGS`` or ``PDF``: the kind of its file.
    source_file : str
        Its file.
    tests : int
        How many SPT tests it has.
    layers : int
        How many soil layers.
    density_layers : int
        How many stretches with a density term.
    hammer_efficiency_percent : float or None
        The one figure that holds for it, if it has one.
    measured_gwl_m : float or None
        Its groundwater level, if it has one.
    borehole_diameter_mm : float or None
        The diameter of the hole, if it gives one.
    casing_diameter_mm : float or None
        The diameter of the casing, if it gives one.
    """

    borehole_id: int
    record_id: int
    kind: str
    source_file: str
    tests: int
    layers: int
    density_layers: int
    hammer_efficiency_percent: float | None
    measured_gwl_m: float | None = None
    borehole_diameter_mm: float | None = None
    casing_diameter_mm: float | None = None


@dataclass(frozen=True)
class Profile:
    """A velocity profile.

    Attributes
    ----------
    velocity_profile_id : int
        Its id.
    record_id : int
        The record it was read under.
    wave_type : str
        The wave.
    depth_kind : str
        How its depths are given.
    source_file : str
        Its file.
    source_sheet : str or None
        Its sheet.
    readings : tuple[tuple, ...]
        Its readings in order, each without its number.
    source_column : str or None
        The column of its sheet that it was read from.
    source_kind : str
        What kind of file it was read from: a file of the investigation,
        or an AGS file.
    """

    velocity_profile_id: int
    record_id: int
    wave_type: str
    depth_kind: str
    source_file: str
    source_sheet: str | None
    readings: tuple[tuple, ...]
    source_column: str | None = None
    source_kind: str = shape.FILE_OF_THE_INVESTIGATION


@dataclass(frozen=True)
class Dilatometer:
    """A dilatometer test.

    Attributes
    ----------
    dilatometer_id : int
        Its id.
    record_id : int
        The record it was read under.
    source_file : str
        Its file.
    source_sheet : str or None
        Its sheet; the group of readings of an AGS file.
    readings : tuple[tuple, ...]
        Its readings in order, each without its number: the depth, the
        readings A, B and C, and the corrected pressures p0, p1 and p2.
    source_kind : str
        What kind of file it was read from: a file of the investigation,
        or an AGS file.
    test_name : str or None
        The name its file gives it; the location of an AGS file.
    push : str or None
        Its push; the test number of an AGS file.
    """

    dilatometer_id: int
    record_id: int
    source_file: str
    source_sheet: str | None
    readings: tuple[tuple, ...]
    source_kind: str = shape.FILE_OF_THE_INVESTIGATION
    test_name: str | None = None
    push: str | None = None


@dataclass(frozen=True)
class Picture:
    """An as-extracted database, as far as curation looks at it.

    Attributes
    ----------
    records : Mapping[int, Record]
        Its records by their ids, in the order of the source.
    sheets : Sequence[Sheet]
        The sheets, in the order of the source.
    holes : Sequence[Hole]
        The readings of boreholes, in the order of the source.
    profiles : Sequence[Profile]
        The velocity profiles, in the order of the source.
    dilatometers : Sequence[Dilatometer]
        The dilatometer tests, in the order of the source.
    """

    records: Mapping[int, Record]
    sheets: Sequence[Sheet]
    holes: Sequence[Hole]
    profiles: Sequence[Profile]
    dilatometers: Sequence[Dilatometer] = ()


def source_order(record: Record, file: str = "", sheet: str | None = "") -> tuple:
    """Give what a record, or a sheet of it, is ordered by.

    Parameters
    ----------
    record : Record
        The record.
    file : str, optional
        A file of it.
    sheet : str or None, optional
        A sheet of the file.

    Returns
    -------
    tuple
        A key that orders by the source, then naturally (``Raw9`` before
        ``Raw10``) by the record's number, the file and the sheet. No
        decision of curation depends on the order of our own ids, which
        the history of builds gives; a tie is broken by this order, which
        is that of the ids of the old databases.
    """
    return (record.source, natural(f"{record.number}_AND_{file}_AND_{sheet or ''}"))


def sheet_order(records: Mapping[int, Record], sheet: Sheet) -> tuple:
    """Give what a sheet is ordered by.

    Parameters
    ----------
    records : Mapping[int, Record]
        The records, by their ids.
    sheet : Sheet
        The sheet.

    Returns
    -------
    tuple
        The order of the source (:func:`source_order`) of its record, file
        and sheet.
    """
    return source_order(records[sheet.record_id], sheet.source_file, sheet.source_sheet)


def hole_order(records: Mapping[int, Record], hole: Hole) -> tuple:
    """Give what a reading of a borehole is ordered by.

    Parameters
    ----------
    records : Mapping[int, Record]
        The records, by their ids.
    hole : Hole
        The reading.

    Returns
    -------
    tuple
        The order of the source of its record and file.
    """
    return source_order(records[hole.record_id], hole.source_file)


def profile_order(records: Mapping[int, Record], profile: Profile) -> tuple:
    """Give what a velocity profile is ordered by.

    Parameters
    ----------
    records : Mapping[int, Record]
        The records, by their ids.
    profile : Profile
        The profile.

    Returns
    -------
    tuple
        The order of the source of its record, file and sheet, then the
        natural order of its column.
    """
    return (
        source_order(
            records[profile.record_id], profile.source_file, profile.source_sheet
        ),
        natural(profile.source_column or ""),
    )


def dilatometer_order(records: Mapping[int, Record], test: Dilatometer) -> tuple:
    """Give what a dilatometer test is ordered by.

    Parameters
    ----------
    records : Mapping[int, Record]
        The records, by their ids.
    test : Dilatometer
        The test.

    Returns
    -------
    tuple
        The order of the source of its record, file and sheet, then the
        natural order of its name and of its push.
    """
    return (
        source_order(records[test.record_id], test.source_file, test.source_sheet),
        natural(test.test_name or ""),
        natural(test.push or ""),
    )


def _values_of(found: Sequence[supplemental.Finding], file: str) -> dict[str, object]:
    """Make the values of a sheet from its findings, as the extraction does.

    Parameters
    ----------
    found : Sequence[supplemental.Finding]
        The findings of one sheet, in the order they were read.
    file : str
        The file of the sheet.

    Returns
    -------
    dict[str, object]
        The value of each of ``VALUE_COLUMNS`` that
        :func:`geotech_extract.cpt.supplemental_choice.choose` chooses among
        them; None where it chooses none or the choice has no value.
    """
    chosen = supplemental_choice.choose({file: found})
    value = {
        quantity: None if choice is None else choice.value
        for quantity, choice in chosen.items()
    }
    # The kind of a choice that has no value says why there is none.
    kind = {
        quantity: None if choice is None or choice.value is None else choice.kind
        for quantity, choice in chosen.items()
    }
    reason = chosen[supplemental.TERMINATION_REASON]
    return {
        "measured_gwl_m": value[supplemental.GROUNDWATER_LEVEL],
        "measured_gwl_kind": kind[supplemental.GROUNDWATER_LEVEL],
        "assumed_gwl_m": value[supplemental.ASSUMED_GROUNDWATER_LEVEL],
        "assumed_gwl_kind": kind[supplemental.ASSUMED_GROUNDWATER_LEVEL],
        "collapse_depth_m": value[supplemental.COLLAPSE_DEPTH],
        "predrill_depth_m": value[supplemental.PREDRILL_DEPTH],
        "cone_area_ratio": value[supplemental.CONE_AREA_RATIO],
        "termination_class": None if reason is None else reason.kind,
        "termination_as_written": None if reason is None else reason.written or None,
    }


def _records(connection: sqlite3.Connection) -> dict[int, Record]:
    """Read the records.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.

    Returns
    -------
    dict[int, Record]
        The records by their ids, in the order of the source.
    """
    records = []
    for record_id, *row in connection.execute(
        f"SELECT record_id, {', '.join(_RECORD_COLUMNS)} FROM record"
    ):
        of = dict(zip(_RECORD_COLUMNS, row, strict=True))
        records.append(
            Record(
                record_id,
                of["source"],
                of["source_record_id"],
                of["investigation_name"],
                of["latitude"],
                of["longitude"],
                of["investigation_date"],
                sum(value is not None for value in row),
            )
        )
    records.sort(key=source_order)
    return {record.record_id: record for record in records}


def read_sheets(
    connection: sqlite3.Connection, records: Mapping[int, Record] | None = None
) -> list[Sheet]:
    """Read the sheets: the soundings, and the sheets that only give values.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    records : Mapping[int, Record] or None, optional
        The records; read from the database if not given.

    Returns
    -------
    list[Sheet]
        The sheets, in the order of the source.
    """
    if records is None:
        records = _records(connection)
    sheets = [
        Sheet(
            record_id,
            file,
            sheet,
            cpt_id,
            origin,
            dict(zip(VALUE_COLUMNS, values, strict=True)),
        )
        for cpt_id, record_id, file, sheet, origin, *values in connection.execute(
            "SELECT cpt_id, record_id, source_file, source_sheet, trace_origin,"
            f" {', '.join(VALUE_COLUMNS)} FROM cpt"
        )
    ]
    with_a_trace = {sheet.key for sheet in sheets}
    found = findings_of_sheets(connection)
    sheets = [
        replace(sheet, labels=_labels_of(sheet.values, found.get(sheet.key, ())))
        for sheet in sheets
    ]
    for (record_id, file, sheet), findings in found.items():
        if (record_id, file, sheet) in with_a_trace:
            continue
        values = _values_of(findings, file)
        if any(value is not None for value in values.values()):
            sheets.append(
                Sheet(
                    record_id,
                    file,
                    sheet or None,
                    None,
                    None,
                    values,
                    _labels_of(values, findings),
                )
            )
    sheets.sort(key=lambda sheet: sheet_order(records, sheet))
    return sheets


def findings_of_sheets(
    connection: sqlite3.Connection, quantity: str | None = None
) -> dict[SheetKey, list[supplemental.Finding]]:
    """Read the findings of the soundings' records, by the sheets that hold them.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    quantity : str or None, optional
        The quantity of the findings, as the database names it
        (``shape.PREDRILL_DEPTH``); every quantity if None.

    Returns
    -------
    dict[SheetKey, list[supplemental.Finding]]
        The findings of each sheet as the reader made them, in the order
        they were read; the sheet named in the form the soundings have
        their sheets in, as the loader of the findings joins the two.
    """
    found: dict[SheetKey, list[supplemental.Finding]] = {}
    for record_id, file, sheet, of, *rest in connection.execute(
        "SELECT record_id, source_file, source_sheet, quantity, value, kind,"
        " label_as_written, value_as_written, label_row, label_column, note"
        " FROM finding WHERE test_kind = ? AND (? IS NULL OR quantity = ?)"
        " ORDER BY finding_id",
        (shape.CPT, quantity, quantity),
    ):
        key = (record_id, file, as_stored(sheet) if sheet else "")
        value, kind, label, written, row, column, note = rest
        found.setdefault(key, []).append(
            supplemental.Finding(
                _OF_THE_READER[of],
                value,
                kind,
                label or "",
                written or "",
                row or 0,
                column or 0,
                note or "",
            )
        )
    return found


def _labels_of(
    values: Mapping[str, object], found: Sequence[supplemental.Finding]
) -> dict[str, tuple[str, ...]]:
    """Give the labels of the findings of a sheet that hold its values.

    Parameters
    ----------
    values : Mapping[str, object]
        The values of the sheet, by ``VALUE_COLUMNS``.
    found : Sequence[supplemental.Finding]
        The findings of the sheet, in the order they were read.

    Returns
    -------
    dict[str, tuple[str, ...]]
        For each column of a value, the labels as written, each once in
        the order of the findings, of the findings that hold the value as
        :func:`geotech_extract.db.findings.is_the_value_of` judges it (the
        rule by which a value is linked to its finding).
    """
    labels: dict[str, tuple[str, ...]] = {}
    for finding in found:
        quantity = QUANTITY_OF[finding.quantity]
        column = column_of(quantity, finding.kind)
        if column is None or finding.label in labels.get(column, ()):
            continue
        if is_the_value_of(
            values,
            {
                "quantity": quantity,
                "kind": finding.kind,
                "value": finding.value,
                "value_as_written": finding.written or None,
            },
        ):
            labels[column] = (*labels.get(column, ()), finding.label)
    return labels


def _holes(connection: sqlite3.Connection, records: Mapping[int, Record]) -> list[Hole]:
    """Read the readings of boreholes, with how much each has.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    records : Mapping[int, Record]
        The records.

    Returns
    -------
    list[Hole]
        The readings, in the order of the source.
    """
    counts = {
        table: dict(
            connection.execute(f"SELECT borehole_id, count(*) FROM {table} GROUP BY 1")
        )
        for table in ("spt_test", "soil_layer", "density_layer")
    }
    holes = [
        Hole(
            borehole_id,
            record_id,
            kind,
            file,
            counts["spt_test"].get(borehole_id, 0),
            counts["soil_layer"].get(borehole_id, 0),
            counts["density_layer"].get(borehole_id, 0),
            efficiency,
            level,
            diameter,
            casing,
        )
        for (
            borehole_id,
            record_id,
            kind,
            file,
            efficiency,
            level,
            diameter,
            casing,
        ) in connection.execute(
            "SELECT borehole_id, record_id, source_file_kind, source_file,"
            " hammer_efficiency_percent, measured_gwl_m, borehole_diameter_mm,"
            " casing_diameter_mm FROM borehole"
        )
    ]
    holes.sort(key=lambda hole: hole_order(records, hole))
    return holes


def _profiles(
    connection: sqlite3.Connection, records: Mapping[int, Record]
) -> list[Profile]:
    """Read the velocity profiles with their readings.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    records : Mapping[int, Record]
        The records.

    Returns
    -------
    list[Profile]
        The profiles, in the order of the source.
    """
    readings: dict[int, list[tuple]] = {}
    for profile_id, *reading in connection.execute(
        "SELECT velocity_profile_id, top_depth_m, bottom_depth_m, depth_m,"
        " velocity_m_per_s, lower_bound_m_per_s, upper_bound_m_per_s"
        " FROM velocity_reading ORDER BY velocity_profile_id, reading_number"
    ):
        readings.setdefault(profile_id, []).append(tuple(reading))
    profiles = [
        Profile(
            profile_id,
            record_id,
            wave,
            depth_kind,
            file,
            sheet,
            tuple(readings.get(profile_id, ())),
            column,
            source_kind,
        )
        for (
            profile_id,
            record_id,
            wave,
            depth_kind,
            file,
            sheet,
            column,
            source_kind,
        ) in connection.execute(
            "SELECT velocity_profile_id, record_id, wave_type, depth_kind,"
            " source_file, source_sheet, source_column, source_kind"
            " FROM velocity_profile ORDER BY velocity_profile_id"
        )
    ]
    profiles.sort(key=lambda profile: profile_order(records, profile))
    return profiles


def _dilatometers(
    connection: sqlite3.Connection, records: Mapping[int, Record]
) -> list[Dilatometer]:
    """Read the dilatometer tests with their readings.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.
    records : Mapping[int, Record]
        The records.

    Returns
    -------
    list[Dilatometer]
        The tests, in the order of the source: by record, file and sheet,
        then by the name and the push of the test.
    """
    readings: dict[int, list[tuple]] = {}
    for dilatometer_id, *reading in connection.execute(
        "SELECT dilatometer_id, depth_m, a_kpa, b_kpa, c_kpa, p0_kpa, p1_kpa, p2_kpa"
        " FROM dilatometer_reading ORDER BY dilatometer_id, reading_number"
    ):
        readings.setdefault(dilatometer_id, []).append(tuple(reading))
    tests = [
        Dilatometer(
            dilatometer_id,
            record_id,
            file,
            sheet,
            tuple(readings.get(dilatometer_id, ())),
            source_kind,
            name,
            push,
        )
        for (
            dilatometer_id,
            record_id,
            file,
            sheet,
            source_kind,
            name,
            push,
        ) in connection.execute(
            "SELECT dilatometer_id, record_id, source_file, source_sheet,"
            " source_kind, test_name, push FROM dilatometer ORDER BY dilatometer_id"
        )
    ]
    tests.sort(key=lambda test: dilatometer_order(records, test))
    return tests


def read(connection: sqlite3.Connection) -> Picture:
    """Read the picture of an as-extracted database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.

    Returns
    -------
    Picture
        Its records, sheets, readings of boreholes, velocity profiles and
        dilatometer tests. A sheet that only gives values is among the
        sheets if its findings give a value: one for each file and sheet
        of the findings of a sounding's record that no sounding is of.
    """
    records = _records(connection)
    return Picture(
        records,
        tuple(read_sheets(connection, records)),
        tuple(_holes(connection, records)),
        tuple(_profiles(connection, records)),
        tuple(_dilatometers(connection, records)),
    )


def _kept[T](
    cache: OrderedDict[int, T], key: int, most: int, make: Callable[[], T]
) -> T:
    """Give what a cache keeps for a key, making and keeping it if it has none.

    Parameters
    ----------
    cache : OrderedDict[int, T]
        What is kept, the least lately used first.
    key : int
        The key.
    most : int
        How many keys the cache keeps; the least lately used goes first.
    make : Callable[[], T]
        What makes the value of the key.

    Returns
    -------
    T
        The value.
    """
    kept = cache.get(key)
    if kept is not None:
        cache.move_to_end(key)
        return kept
    made = make()
    cache[key] = made
    if len(cache) > most:
        cache.popitem(last=False)
    return made


_FIGURE = re.compile(r"\d+")
"""The figure of a refused test whose blows are written in words: its first
whole number (the 50 of ``50+``, ``>=50`` or ``50/75mm``)."""


def _number_or_words(cell: object) -> object:
    """Give a cell as the number it is, or as its words.

    Parameters
    ----------
    cell : object
        A cell of a test as its file writes it.

    Returns
    -------
    object
        None for nothing; the number of a cell that is one, however it is
        written (``12``, ``12.0``); else the text.
    """
    if cell is None:
        return None
    number = coerce_to_float(cell)
    return cell if np.isnan(number) else number


class Readings:
    """The readings of the tests, read when asked for.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the as-extracted database.
    emptied : Mapping[int, Collection[str]]
        For each sounding of which a channel is held empty: the columns
        (of ``TRACE_COLUMNS``) of those channels. It is looked at each
        time a trace is read, so what is added later holds for the traces
        read after.
    """

    def __init__(
        self, connection: sqlite3.Connection, emptied: Mapping[int, Collection[str]]
    ) -> None:
        """Begin without a trace in memory.

        Parameters
        ----------
        connection : sqlite3.Connection
            A connection to the as-extracted database.
        emptied : Mapping[int, Collection[str]]
            The channels held empty, by sounding.
        """
        self._connection = connection
        self._emptied = emptied
        self._traces: OrderedDict[int, np.ndarray] = OrderedDict()
        self._tests: OrderedDict[int, tuple[tuple, ...]] = OrderedDict()

    def trace(self, cpt_id: int) -> np.ndarray:
        """Give the readings of a sounding.

        Parameters
        ----------
        cpt_id : int
            The sounding.

        Returns
        -------
        np.ndarray
            An array with a row for each reading and the columns of
            ``TRACE_COLUMNS``, in order of depth (readings at one depth in
            the order of their numbers); not-a-number for an empty value,
            and for every value of a channel that is held empty.
        """

        def read() -> np.ndarray:
            """Read the trace from the database.

            Returns
            -------
            np.ndarray
                The trace.
            """
            rows = self._connection.execute(
                f"SELECT {', '.join(TRACE_COLUMNS)} FROM cpt_reading WHERE cpt_id = ?"
                " ORDER BY reading_number",
                (cpt_id,),
            ).fetchall()
            trace = np.array(rows, dtype=float).reshape(len(rows), len(TRACE_COLUMNS))
            trace = trace[np.argsort(trace[:, 0], kind="stable")]
            for column in self._emptied.get(cpt_id, ()):
                trace[:, TRACE_COLUMNS.index(column)] = np.nan
            return trace

        return _kept(self._traces, cpt_id, _TRACES_KEPT, read)

    def fingerprint(self, cpt_id: int) -> bytes:
        """Give the fingerprint of the readings of a sounding.

        Parameters
        ----------
        cpt_id : int
            The sounding.

        Returns
        -------
        bytes
            A digest that two soundings share only if they have the same
            readings, value for value, in order of depth; an empty value
            and one of a channel held empty are the same.
        """
        trace = np.ascontiguousarray(self.trace(cpt_id), dtype="<f8")
        return hashlib.blake2b(trace.tobytes(), digest_size=16).digest()

    def tests(self, borehole_id: int) -> list[tuple]:
        """Give the SPT tests of a reading of a borehole, to compare it with another.

        Parameters
        ----------
        borehole_id : int
            The reading.

        Returns
        -------
        list[tuple]
            For each test, in order of depth: the depth; the blows of the
            main drive as the reader best knows them (the N value, else
            the blows the increments give for a drive that stopped short,
            else the total as written, as ``>50`` of a refused test); the N
            value and the reported result as the file writes them; and
            where the test was refused (``spt_test.refusal``), else None. A
            cell that is a number is that number; one that is words is its
            text.

        Notes
        -----
        The blows are not taken as written first: in some files the total
        counts increments and is 4 in every test, so that two boreholes
        would look the same test for test.
        """

        def read() -> tuple[tuple, ...]:
            """Read the tests from the database.

            Returns
            -------
            tuple[tuple, ...]
                The tests.
            """
            return tuple(
                (
                    depth,
                    float(blows) if blows is not None else _number_or_words(main),
                    _number_or_words(nval),
                    _number_or_words(reported),
                    refusal,
                )
                for depth, blows, main, nval, reported, refusal in (
                    self._connection.execute(
                        "SELECT depth_m, coalesce(n_value, main_drive_blows),"
                        " main_as_written, nval_as_written, reported_as_written,"
                        " refusal FROM spt_test WHERE borehole_id = ?"
                        " ORDER BY depth_m, test_number",
                        (borehole_id,),
                    )
                )
            )

        # A list of its own for each caller: what is kept is not changed.
        return list(_kept(self._tests, borehole_id, _TESTS_KEPT, read))

    def extent(self, kind: str, number: int) -> tuple[float, float]:
        """Give the least and the greatest depth of a test.

        Parameters
        ----------
        kind : str
            ``cpt`` or ``borehole``.
        number : int
            The sounding, or the reading of a borehole.

        Returns
        -------
        tuple[float, float]
            The two depths of its trace or of its SPT tests; not-a-number
            twice for a test without readings.
        """
        return trace_depth_extent(
            self.trace(number) if kind == shape.CPT else self.test_array(number)
        )

    def count(self, kind: str, number: int) -> int:
        """Count the readings of a test.

        Parameters
        ----------
        kind : str
            ``cpt`` or ``borehole``.
        number : int
            The sounding, or the reading of a borehole.

        Returns
        -------
        int
            The readings of the trace, or the SPT tests of the reading.
        """
        if kind == shape.CPT:
            return int(self.trace(number).shape[0])
        return len(self.tests(number))

    def test_array(self, borehole_id: int) -> np.ndarray:
        """Give the SPT tests of a reading as numbers, to compare two readings.

        Parameters
        ----------
        borehole_id : int
            The reading.

        Returns
        -------
        np.ndarray
            The rows of :meth:`tests` with not-a-number for nothing and
            for words, the refusal left out; but a refused test whose blows
            the file writes in words (``50+``, ``>=50``, ``50/75mm``) has
            the first figure of them as its blows. The pass of
            near-identical readings compares a refused test so, as a number
            within its tolerance; the pass of identical readings compares
            the cells as the file writes them (:meth:`tests`).
        """
        rows = []
        for test in self.tests(borehole_id):
            numbers = [coerce_to_float(cell) for cell in test[:4]]
            if test[4] is not None and isinstance(test[1], str):
                figure = _FIGURE.search(test[1])
                if figure is not None:
                    numbers[1] = float(figure.group())
            rows.append(tuple(numbers))
        return np.array(rows, dtype=float).reshape(len(rows), 4)
