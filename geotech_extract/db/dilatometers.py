"""Load the tests of the dilatometer stage into a database of the new shape.

Each test of the stage is a row of ``dilatometer`` with its readings: the
depth, the readings A, B and C and the corrected pressures, as the stage
gives them. The values a file gives beside a test (the water level, the
depth of a collapse, the predrill depth) are findings, and fill the columns
of the test when they are loaded (:mod:`geotech_extract.db.findings`).

Where it sits in a run: ``gex build-db`` calls :func:`load` after the
velocity profiles (``assemble.build``); ``findings.load_dilatometer`` then
fills the columns of each test from its findings. Before a database is
begun, ``db/assemble.py`` refuses a file of the stage that lacks a column of
``OF_A_TEST`` or ``OF_A_READING`` (an earlier version of the stage wrote
it).

When you would change it: when the dilatometer stage writes a new column of
a test or of a reading.

Be careful: a test is known by its record and its file, sheet, name and
push, and carried across a rename by a SHA-256 of its readings
(docs/methods/the-ids.md, rules 4 and 5). A change of either changes which
id a test keeps. ``tests/db/test_dilatometers.py`` holds that a test is
known by these, and that a renamed test keeps its id by its readings.
"""

import hashlib
import sqlite3
from pathlib import Path

import pandas as pd

from geotech_extract.cells import number_of_text
from geotech_extract.db import schema, shape
from geotech_extract.db.records import RecordRefs
from geotech_extract.db.registry import Reading, Registry
from geotech_extract.inputs import InputError, read_as_text

KIND = shape.DILATOMETER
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

_INSERT_TEST = schema.insert_sql(
    "dilatometer",
    (
        "dilatometer_id",
        "record_id",
        "sounding_match",
        "source_file",
        "source_sheet",
        "test_name",
        "push",
        "source_kind",
        "membrane_calibration_a_kpa",
        "membrane_calibration_b_kpa",
        "test_comment",
        "reader_marks",
    ),
)
"""The columns of a test that its row of the stage's file gives: the values
beside it come from its findings."""
_INSERT_READING = schema.insert_sql("dilatometer_reading")

TestKey = tuple[int, str, str, str, str]
"""A test of the stage: the number of its record, and its file, sheet, name
and push as the stage writes them (empty text where it has none)."""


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
    tests = read_as_text(tests_path, OF_A_TEST, KIND, whole=("nzgd_id",))
    unknown = sorted({int(number) for number in tests["nzgd_id"]} - set(records))
    if unknown:
        raise InputError(
            f"dilatometer tests exist for records that have no row: {unknown[:20]}"
        )
    readings: dict[tuple[str, ...], pd.DataFrame] = {
        tuple(rows.iloc[0][TEST_KEY]): rows
        for _, rows in read_as_text(
            readings_path, OF_A_READING, KIND, whole=("nzgd_id",)
        ).groupby(TEST_KEY, sort=False)
    }
    listed = tests.to_dict("records")
    known = {tuple(test[name] for name in TEST_KEY) for test in listed}
    stray = sorted(set(readings) - known)
    if stray:
        raise InputError(
            f"{readings_path.name} has readings of a test that {tests_path.name} "
            f"lacks: {_named(stray[0])}. The two are not of one run: run `gex "
            f"extract --only {KIND}` again."
        )
    found, keyed = [], []
    for test in listed:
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
                    (int(float(number)), *(number_of_text(cell) for cell in cells))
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
                records[int(test["nzgd_id"])].known_by,
                key[1:],
                hashlib.sha256(repr([row[1:] for row in rows]).encode()).hexdigest(),
            )
        )
    ids = registry.number(keyed, build_id)
    numbered: dict[TestKey, int] = {}
    for dilatometer_id, (test, key, rows) in zip(ids, found, strict=True):
        connection.execute(
            _INSERT_TEST,
            (
                dilatometer_id,
                records[int(test["nzgd_id"])].record_id,
                test["sounding_match"],
                test["file_name"],
                test["sheet_name"] or None,
                test["test_name"] or None,
                test["push"] or None,
                test["source_kind"],
                number_of_text(test["membrane_calibration_a_kpa"]),
                number_of_text(test["membrane_calibration_b_kpa"]),
                test["test_comment"] or None,
                test["notes"] or None,
            ),
        )
        connection.executemany(
            _INSERT_READING,
            [(dilatometer_id, *row) for row in rows],
        )
        numbered[(int(key[0]), *key[1:])] = dilatometer_id
    return numbered
