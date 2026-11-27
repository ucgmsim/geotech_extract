"""Load the findings into a database of the new shape.

A finding is a value that a reader found beside a test, with where it was
read, whether or not it became the value of the test: the findings of the
reader of the values beside a CPT trace, the water readings of the AGS file
of a borehole, the hammer efficiency a borehole's file states, and the
values the dilatometer stage finds beside a test.

``value_source`` says which finding gave each value of a test. Here, in the
database that holds every reading as extracted, a sounding is linked to the
findings of its own sheet that hold its values, a borehole reading to the
water reading that was adopted and to its own efficiency, and a dilatometer
test to the findings that fill its columns.
"""

import math
import sqlite3
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.borehole.results import BoreholeResult
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import shape
from geotech_extract.db.soundings import RecordRefs, as_stored
from geotech_extract.inputs import InputError, columns_of

QUANTITY_OF = {
    labels.GROUNDWATER_LEVEL: shape.GROUNDWATER_LEVEL,
    labels.COLLAPSE_DEPTH: shape.COLLAPSE_DEPTH,
    labels.PREDRILL_DEPTH: shape.PREDRILL_DEPTH,
    labels.CONE_AREA_RATIO: shape.CONE_AREA_RATIO,
    labels.TERMINATION_REASON: shape.TERMINATION_REASON,
}
"""The quantity of the database for each quantity the reader of the values
beside a CPT trace writes."""

_INSERT = (
    "INSERT INTO finding (finding_id, record_id, test_kind, source_file,"
    " source_sheet, label_row, label_column, quantity, value, kind,"
    " label_as_written, value_as_written, note)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_LINK = (
    "INSERT INTO value_source (test_kind, test_id, finding_id, quantity)"
    " VALUES (?, ?, ?, ?)"
)
_SAME = 1e-9
"""Two values of the same reader are one if they differ by less."""


def _given(value: object) -> Any:
    """Give a cell of a result file, or None for an empty one.

    Parameters
    ----------
    value : object
        A cell read by pandas.

    Returns
    -------
    Any
        None for a missing value and for empty text; text without the
        spaces around it; anything else as a Python value.
    """
    if value is None or value is pd.NA:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str):
        return value.strip() or None
    return value.item() if hasattr(value, "item") else value  # ty: ignore[call-non-callable]


_OF_A_FINDING = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "quantity",
    "value",
    "kind",
    "label",
    "written",
    "row",
    "column",
    "note",
)
"""The columns that are read of the report of the findings of the CPT sheets."""

OF_A_DILATOMETER_FINDING = (*_OF_A_FINDING, "test_sheet_name", "test_name", "push")
"""The columns that are read of the findings of the dilatometer stage: those
of a finding of a CPT sheet, and the sheet, name and push of the test the
finding is of (all empty where the file does not say whose it is)."""

_KIND_COLUMN = {
    "measured_gwl_m": "measured_gwl_kind",
    "assumed_gwl_m": "assumed_gwl_kind",
}
"""The column that says how the file gives a level, for each column of levels."""

_OF_A_DILATOMETER = (
    "measured_gwl_m",
    "assumed_gwl_m",
    "collapse_depth_m",
    "predrill_depth_m",
)
"""The columns of ``dilatometer`` that a finding can fill."""

_RANK_OF_A_KIND = {
    kind: rank
    for kinds in (labels.LEVEL_KINDS, labels.ASSUMED_KINDS)
    for rank, kind in enumerate(kinds)
}
"""Which of several findings for one column holds: a level that was measured
before one derived, before one stated; one estimated before one assumed."""

_OF_A_WATER_READING = (
    "nzgd_id",
    "AGS_file_name",
    "source",
    "raw_value",
    "depth_m",
    "usable",
    "rejection_reason",
    "adopted",
    "adoption_basis",
)
"""The columns that are read of the report of the water readings of AGS files."""


def _as_text(path: Path, needed: Collection[str], kind: str) -> pd.DataFrame:
    """Read a result file with every cell as the text it holds.

    Parameters
    ----------
    path : Path
        A CSV file of a stage.
    needed : Collection[str]
        The columns that are read from it.
    kind : str
        The kind of extraction that writes the file.

    Returns
    -------
    pd.DataFrame
        Its rows, every cell text and an empty cell empty text: what a
        file writes ("0", "2.30") is then kept as it is written, where
        pandas would make numbers of it ("0.0", "2.3").

    Raises
    ------
    InputError
        If the file lacks a column that is read.
    """
    columns_of(path, needed, kind)
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _number(value: object) -> float | None:
    """Give a cell as a number.

    Parameters
    ----------
    value : object
        A cell of a result file.

    Returns
    -------
    float or None
        The number; None for an empty cell.
    """
    cell = _given(value)
    return None if cell is None else float(cell)


def _whole(value: object) -> int | None:
    """Give a cell as a whole number.

    Parameters
    ----------
    value : object
        A cell of a result file.

    Returns
    -------
    int or None
        The whole number; None for an empty cell.
    """
    number = _number(value)
    return None if number is None else int(number)


def _text(value: object) -> str | None:
    """Give a cell as text.

    Parameters
    ----------
    value : object
        A cell of a result file.

    Returns
    -------
    str or None
        The text; None for an empty cell.
    """
    cell = _given(value)
    return None if cell is None else str(cell)


def _yes(value: object) -> bool:
    """Say whether a cell holds a yes.

    Parameters
    ----------
    value : object
        A cell of a result file.

    Returns
    -------
    bool
        True if the cell reads ``true``, in whatever case.
    """
    return str(_given(value)).lower() == "true"


def _next_id(connection: sqlite3.Connection) -> int:
    """Give the number of the next finding.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to the database.

    Returns
    -------
    int
        One more than the highest ``finding_id``; 1 if there is none.
    """
    (highest,) = connection.execute("SELECT max(finding_id) FROM finding").fetchone()
    return (highest or 0) + 1


def _record_id(records: RecordRefs, number: int) -> int:
    """Give the id of the record a finding is of.

    Parameters
    ----------
    records : RecordRefs
        The records that have a row.
    number : int
        The number of the record in its source.

    Returns
    -------
    int
        Its ``record_id``.

    Raises
    ------
    KeyError
        If the record has no row.
    """
    if number not in records:
        raise InputError(f"a finding is of record {number}, which has no row")
    return records[number][0]


def column_of(quantity: str, kind: str) -> str | None:
    """Name the column of ``cpt`` that a finding of a kind could have given.

    Parameters
    ----------
    quantity : str
        The quantity of the finding, in the words of the database.
    kind : str
        Its kind.

    Returns
    -------
    str or None
        The column; None for a finding that holds no value of a sounding
        (one that there is no value, or that was refused).
    """
    if quantity == shape.GROUNDWATER_LEVEL:
        if kind in labels.LEVEL_KINDS:
            return "measured_gwl_m"
        return "assumed_gwl_m" if kind in labels.ASSUMED_KINDS else None
    if quantity == shape.TERMINATION_REASON:
        return "termination_class" if kind in labels.REASONS else None
    if kind != labels.STATED:
        return None
    return {
        shape.COLLAPSE_DEPTH: "collapse_depth_m",
        shape.PREDRILL_DEPTH: "predrill_depth_m",
        shape.CONE_AREA_RATIO: "cone_area_ratio",
    }.get(quantity)


def is_the_value_of(sounding: Mapping[str, Any], finding: Mapping[str, Any]) -> bool:
    """Say whether a finding holds the value that a sounding's row has.

    Parameters
    ----------
    sounding : Mapping[str, Any]
        The values beside a sounding, by the columns of ``cpt``.
    finding : Mapping[str, Any]
        A finding of the sounding's own sheet.

    Returns
    -------
    bool
        Whether the sounding has, in the column the finding could have
        given, the finding's value: for a level also its kind, for a
        reason its class and its words.
    """
    column = column_of(finding["quantity"], finding["kind"])
    if column is None or sounding[column] is None:
        return False
    if column == "termination_class":
        return (
            sounding["termination_class"] == finding["kind"]
            and sounding["termination_as_written"] == finding["value_as_written"]
        )
    if finding["value"] is None or abs(sounding[column] - finding["value"]) > _SAME:
        return False
    kind_column = _KIND_COLUMN.get(column)
    return kind_column is None or sounding[kind_column] == finding["kind"]


def load_cpt(
    connection: sqlite3.Connection,
    findings_path: Path,
    records: RecordRefs,
    cpt_ids: Mapping[tuple[int, str, str], int],
) -> int:
    """Write the findings of the reader of the values beside a CPT trace.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records
        and the soundings. The caller commits.
    findings_path : Path
        The stage's report of every finding.
    records : RecordRefs
        The ``record_id`` of each record.
    cpt_ids : Mapping[tuple[int, str, str], int]
        The ``cpt_id`` of each trace, by the record's number, the file and
        the sheet as the trace extraction stores it.

    Returns
    -------
    int
        The number of findings written.

    Raises
    ------
    KeyError
        If a finding is of a record that ``records`` does not hold.
    """
    columns = [row[1] for row in connection.execute("PRAGMA table_info(cpt)")]
    soundings = {
        row[0]: dict(zip(columns, row, strict=True))
        for row in connection.execute("SELECT * FROM cpt")
    }
    next_id = _next_id(connection)
    written = 0
    linked: set[tuple[int, str]] = set()
    for _, row in _as_text(findings_path, _OF_A_FINDING, "cpt-supplemental").iterrows():
        number = int(row["nzgd_id"])
        finding = {
            "quantity": QUANTITY_OF[str(row["quantity"])],
            "value": _number(row["value"]),
            "kind": str(row["kind"]),
            "value_as_written": _text(row["written"]),
        }
        finding_id = next_id + written
        connection.execute(
            _INSERT,
            (
                finding_id,
                _record_id(records, number),
                "cpt",
                str(row["file_name"]),
                # As the stage writes it, a space at its end and all: it is
                # the name its sounding has, and the two are joined on it.
                str(row["sheet_name"]) or None,
                _whole(row["row"]),
                _whole(row["column"]),
                finding["quantity"],
                finding["value"],
                finding["kind"],
                _text(row["label"]),
                finding["value_as_written"],
                _text(row["note"]),
            ),
        )
        written += 1
        cpt_id = cpt_ids.get(
            (number, str(row["file_name"]), as_stored(row["sheet_name"]))
        )
        column = column_of(finding["quantity"], finding["kind"])
        if cpt_id is None or column is None or (cpt_id, column) in linked:
            continue
        if is_the_value_of(soundings[cpt_id], finding):
            connection.execute(_LINK, ("cpt", cpt_id, finding_id, finding["quantity"]))
            linked.add((cpt_id, column))
    return written


def load_dilatometer(
    connection: sqlite3.Connection,
    findings_path: Path,
    records: RecordRefs,
    dilatometer_ids: Mapping[tuple[int, str, str, str, str], int],
) -> int:
    """Write the findings of the dilatometer stage, and the values they give.

    Every finding is a row. The stage's file of tests holds no value beside
    a test, so the findings fill the columns of ``dilatometer`` here: a
    level by its kind (measured, derived or stated; or assumed or
    estimated), the depth of a collapse and the predrill depth. Of several
    findings for one column of one test the one of the best kind holds, as
    the values of a sounding are chosen: a level that was measured before
    one that was derived, before one that was stated; one that was
    estimated before one that was assumed. Among findings of one kind the
    first holds, in the order of the stage. The others stay findings
    without a link.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records
        and the dilatometer tests. The caller commits.
    findings_path : Path
        The stage's file of findings.
    records : RecordRefs
        The ``record_id`` of each record.
    dilatometer_ids : Mapping[tuple[int, str, str, str, str], int]
        The ``dilatometer_id`` of each test, by the record's number and the
        file, sheet, name and push of the test as the stage writes them.

    Returns
    -------
    int
        The number of findings written. A finding of no test (its sheet
        names none of the tests of its workbook) is a row without a link,
        as is one that there is no value, and one that was refused.

    Raises
    ------
    InputError
        If the file lacks a column that is read; if a finding is of a
        record that ``records`` does not hold, or of a test that has no
        row, as when the findings and the tests are not of one run.
    """
    next_id = _next_id(connection)
    written = 0
    # For each column of each test, the findings that could fill it: the
    # rank of the kind, the finding, its value, kind and quantity.
    could_fill: dict[tuple[int, str], list[tuple[int, int, float, str, str]]] = {}
    rows = _as_text(findings_path, OF_A_DILATOMETER_FINDING, "dilatometer")
    for _, row in rows.iterrows():
        number = int(float(row["nzgd_id"]))
        quantity = QUANTITY_OF[str(row["quantity"])]
        value, kind = _number(row["value"]), str(row["kind"])
        finding_id = next_id + written
        connection.execute(
            _INSERT,
            (
                finding_id,
                _record_id(records, number),
                "dilatometer",
                str(row["file_name"]),
                # As the file has it: no test is joined on this name.
                str(row["sheet_name"]) or None,
                _whole(row["row"]),
                _whole(row["column"]),
                quantity,
                value,
                kind,
                _text(row["label"]),
                _text(row["written"]),
                _text(row["note"]),
            ),
        )
        written += 1
        of_a_test = (
            str(row["test_sheet_name"]),
            str(row["test_name"]),
            str(row["push"]),
        )
        if not any(of_a_test):
            continue
        dilatometer_id = dilatometer_ids.get(
            (number, str(row["file_name"]), *of_a_test)
        )
        if dilatometer_id is None:
            named = " | ".join(part for part in of_a_test if part)
            raise InputError(
                f"{findings_path.name} has a finding of a test of record {number} "
                f"that has no row ({row['file_name']}: {named}). The findings and "
                "the tests are not of one run: run `gex extract --only "
                "dilatometer` again."
            )
        column = column_of(quantity, kind)
        if column not in _OF_A_DILATOMETER or value is None:
            continue
        could_fill.setdefault((dilatometer_id, column), []).append(
            (_RANK_OF_A_KIND.get(kind, 0), finding_id, value, kind, quantity)
        )
    for (dilatometer_id, column), found in could_fill.items():
        _, finding_id, value, kind, quantity = min(found)
        kind_column = _KIND_COLUMN.get(column)
        if kind_column is None:
            connection.execute(
                f"UPDATE dilatometer SET {column} = ? WHERE dilatometer_id = ?",
                (value, dilatometer_id),
            )
        else:
            connection.execute(
                f"UPDATE dilatometer SET {column} = ?, {kind_column} = ?"
                " WHERE dilatometer_id = ?",
                (value, kind, dilatometer_id),
            )
        connection.execute(_LINK, ("dilatometer", dilatometer_id, finding_id, quantity))
    return written


def load_borehole(
    connection: sqlite3.Connection,
    groundwater_path: Path,
    results: Iterable[BoreholeResult],
    records: RecordRefs,
    borehole_ids: Mapping[tuple[int, str], int],
) -> int:
    """Write the findings of the borehole stage.

    Every water reading of an AGS file is a finding: measured if it was
    usable, refused with the reason if it was not. The one that was adopted
    is linked to the AGS reading of its borehole. The hammer efficiency
    that a file states is a finding of its own reading. A file's remarks
    are free text and are not taken.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records
        and the borehole readings. The caller commits.
    groundwater_path : Path
        The stage's report of the water readings of the AGS files.
    results : Iterable[BoreholeResult]
        The results of the stage, of both kinds of file.
    records : RecordRefs
        The ``record_id`` of each record.
    borehole_ids : Mapping[tuple[int, str], int]
        The ``borehole_id`` of each reading, by the record's number and the
        kind of file.

    Returns
    -------
    int
        The number of findings written.

    Raises
    ------
    KeyError
        If a finding is of a record that ``records`` does not hold.
    """
    next_id = _next_id(connection)
    written = 0
    for _, row in _as_text(groundwater_path, _OF_A_WATER_READING, "spt").iterrows():
        number = int(row["nzgd_id"])
        usable, adopted = _yes(row["usable"]), _yes(row["adopted"])
        finding_id = next_id + written
        connection.execute(
            _INSERT,
            (
                finding_id,
                _record_id(records, number),
                "borehole",
                str(row["AGS_file_name"]),
                None,
                None,
                None,
                shape.GROUNDWATER_LEVEL,
                _number(row["depth_m"]),
                labels.MEASURED if usable else labels.REFUSED,
                _text(row["source"]),
                _text(row["raw_value"]),
                _text(row["adoption_basis"] if usable else row["rejection_reason"]),
            ),
        )
        written += 1
        borehole_id = borehole_ids.get((number, "AGS"))
        if adopted and borehole_id is not None:
            connection.execute(
                _LINK, ("borehole", borehole_id, finding_id, shape.GROUNDWATER_LEVEL)
            )
    for result in results:
        if result.hammer_efficiency_percent is None:
            continue
        finding_id = next_id + written
        connection.execute(
            _INSERT,
            (
                finding_id,
                _record_id(records, result.record),
                "borehole",
                result.source_file,
                None,
                None,
                None,
                shape.HAMMER_EFFICIENCY,
                float(result.hammer_efficiency_percent),
                labels.STATED,
                None,
                None,
                None,
            ),
        )
        written += 1
        borehole_id = borehole_ids.get((result.record, result.kind))
        # The reading holds another figure, or none, where its tests give
        # their own: the figure of the file then gave it nothing.
        held = connection.execute(
            "SELECT hammer_efficiency_percent FROM borehole WHERE borehole_id = ?",
            (borehole_id,),
        ).fetchone()
        if (
            held is not None
            and held[0] is not None
            and abs(held[0] - float(result.hammer_efficiency_percent)) <= _SAME
        ):
            connection.execute(
                _LINK, ("borehole", borehole_id, finding_id, shape.HAMMER_EFFICIENCY)
            )
    return written
