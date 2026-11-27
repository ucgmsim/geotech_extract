"""Load the tests of the dilatometer stage into a database of the new shape.

Each test of the stage is a row of ``dilatometer`` with its readings: the
depth, the readings A, B and C and the corrected pressures, as the stage
gives them. The values a file gives beside a test (the water level, the
depth of a collapse, the predrill depth) are findings, and fill the columns
of the test when they are loaded (:mod:`geotech_extract.db.findings`).
"""

import hashlib
import sqlite3
from collections.abc import Collection
from pathlib import Path

import pandas as pd

from geotech_extract.db.registry import Reading, Registry
from geotech_extract.db.soundings import RecordRefs
from geotech_extract.inputs import InputError, columns_of

KIND = "dilatometer"
"""The kind of the stage, as ``gex extract --only`` names it, and the kind
of the ids of its tests."""

TEST_KEY = ["nzgd_id", "file_name", "sheet_name", "test_name", "push"]
"""What the stage tells one test from another by, in each of its files."""

OF_A_TEST = (
    *TEST_KEY,
    "source_kind",
    "sounding_match",
    "membrane_calibration_a_kpa",
    "membrane_calibration_b_kpa",
    "test_comment",
    "readings",
    "notes",
)
"""The columns that are read of the stage's file of tests."""

_MEASURED = ["depth_m", "a_kpa", "b_kpa", "c_kpa", "p0_kpa", "p1_kpa", "p2_kpa"]
"""The columns of a reading, in the order of ``dilatometer_reading``."""

OF_A_READING = (*TEST_KEY, "reading_number", *_MEASURED)
"""The columns that are read of the stage's file of readings."""

TestKey = tuple[int, str, str, str, str]
"""A test of the stage: the number of its record, and its file, sheet, name
and push as the stage writes them (empty text where it has none)."""


def as_text(path: Path, needed: Collection[str]) -> pd.DataFrame:
    """Read a file of the stage with every cell as the text it holds.

    Parameters
    ----------
    path : Path
        A CSV file of the dilatometer stage.
    needed : Collection[str]
        The columns that are read from it.

    Returns
    -------
    pd.DataFrame
        Its rows, every cell text and an empty cell empty text, so that the
        name of a sheet or of a test is kept as it is written (``1047``,
        ``007``, ``NA``). The number of the record is the text of a whole
        number (``7`` for ``7.0``), so that the files of the stage meet,
        and the records, however a number was written.

    Raises
    ------
    InputError
        If the file lacks a column that is read.
    """
    columns_of(path, needed, KIND)
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows["nzgd_id"] = [
        str(int(float(number))) if number else "" for number in rows["nzgd_id"]
    ]
    return rows


def _number(text: str) -> float | None:
    """Give the text of a cell as a number.

    Parameters
    ----------
    text : str
        The cell.

    Returns
    -------
    float or None
        The number; None for an empty cell.
    """
    return float(text) if text else None


def _named(key: tuple[str, ...]) -> str:
    """Name a test of the stage for a message.

    Parameters
    ----------
    key : tuple[str, ...]
        The cells of ``TEST_KEY`` of the test.

    Returns
    -------
    str
        The file of the test with its record, and its sheet, name and push
        where it has them.
    """
    within = " | ".join(part for part in key[2:] if part)
    return f"{key[1]} of record {key[0]}" + (f" ({within})" if within else "")


def load(
    connection: sqlite3.Connection,
    tests_path: Path,
    readings_path: Path,
    records: RecordRefs,
    registry: Registry,
    build_id: str,
) -> dict[TestKey, int]:
    """Write the dilatometer tests of the stage into a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records.
        The caller commits.
    tests_path : Path
        The stage's file of tests, one row each. What the stage remarked of
        a test (its ``notes``) is the test's ``reader_marks``.
    readings_path : Path
        The stage's file of the readings of those tests.
    records : RecordRefs
        The ``record_id`` of each record and what the registry knows it by.
    registry : Registry
        The registry that numbers the tests. A test is known by its record
        and its file, sheet, name and push (for a test of an AGS file: the
        file, the group of readings, the location and the test), and by a
        fingerprint of its readings, through which it keeps its id when its
        file is renamed.
    build_id : str
        The id of the build.

    Returns
    -------
    dict[TestKey, int]
        The ``dilatometer_id`` of each test, by the number of its record and
        its file, sheet, name and push as the stage writes them. The
        readings of a test are stored in the order of their numbers.

    Raises
    ------
    InputError
        If a file lacks a column that is read; if a test is of a record
        that has no row; if the readings found for a test are not as many
        as the file of tests counts, or readings are of a test that the
        file of tests lacks, as when the two files are not of one run.
    """
    tests = as_text(tests_path, OF_A_TEST)
    unknown = sorted({int(number) for number in tests["nzgd_id"]} - set(records))
    if unknown:
        raise InputError(
            f"dilatometer tests exist for records that have no row: {unknown[:20]}"
        )
    readings: dict[tuple[str, ...], pd.DataFrame] = {
        tuple(rows.iloc[0][TEST_KEY]): rows
        for _, rows in as_text(readings_path, OF_A_READING).groupby(
            TEST_KEY, sort=False
        )
    }
    known = {tuple(test[name] for name in TEST_KEY) for _, test in tests.iterrows()}
    stray = sorted(set(readings) - known)
    if stray:
        raise InputError(
            f"{readings_path.name} has readings of a test that {tests_path.name} "
            f"lacks: {_named(stray[0])}. The two are not of one run: run `gex "
            f"extract --only {KIND}` again."
        )
    found, keyed = [], []
    for _, test in tests.iterrows():
        key = tuple(test[name] for name in TEST_KEY)
        measured = readings.get(key)
        count = 0 if measured is None else len(measured)
        if count != int(test["readings"]):
            raise InputError(
                f"{_named(key)}: {count} readings were found for a test that "
                f"{tests_path.name} gives {test['readings']}. The two are not of "
                f"one run: run `gex extract --only {KIND}` again."
            )
        rows = (
            []
            if measured is None
            else sorted(
                (
                    (int(float(number)), *(_number(cell) for cell in cells))
                    for number, cells in zip(
                        measured["reading_number"],
                        measured[_MEASURED].to_numpy().tolist(),
                        strict=True,
                    )
                ),
                key=lambda row: row[0],
            )
        )
        found.append((test, key, rows))
        keyed.append(
            Reading(
                KIND,
                records[int(test["nzgd_id"])][1],
                key[1:],
                hashlib.sha256(repr([row[1:] for row in rows]).encode()).hexdigest(),
            )
        )
    ids = registry.number(keyed, build_id)
    numbered: dict[TestKey, int] = {}
    for dilatometer_id, (test, key, rows) in zip(ids, found, strict=True):
        connection.execute(
            "INSERT INTO dilatometer (dilatometer_id, record_id, sounding_match,"
            " source_file, source_sheet, test_name, push, source_kind,"
            " membrane_calibration_a_kpa, membrane_calibration_b_kpa, test_comment,"
            " reader_marks) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                dilatometer_id,
                records[int(test["nzgd_id"])][0],
                test["sounding_match"],
                test["file_name"],
                test["sheet_name"] or None,
                test["test_name"] or None,
                test["push"] or None,
                test["source_kind"],
                _number(test["membrane_calibration_a_kpa"]),
                _number(test["membrane_calibration_b_kpa"]),
                test["test_comment"] or None,
                test["notes"] or None,
            ),
        )
        connection.executemany(
            "INSERT INTO dilatometer_reading (dilatometer_id, reading_number,"
            " depth_m, a_kpa, b_kpa, c_kpa, p0_kpa, p1_kpa, p2_kpa)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(dilatometer_id, *row) for row in rows],
        )
        numbered[(int(key[0]), *key[1:])] = dilatometer_id
    return numbered
