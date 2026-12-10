"""Extract the dilatometer tests of every record of the type.

A record of the type ``DMT`` holds the workbook of a flat dilatometer test,
often with the sheets of the other tests of its site. Each workbook is
searched for the listed tables (:mod:`geotech_extract.dilatometer.layouts`)
and for the values that stand beside a test
(:mod:`geotech_extract.dilatometer.setup`). A test is taken if the name of
its sheet, or the name the sheet gives it, does not say that it is another
sounding's. An AGS file of the record is read only where no workbook gives a
test (:mod:`geotech_extract.dilatometer.ags`).

Where it sits in a run: ``gex extract`` (``pipeline.extract``) calls
:func:`extract_dilatometer_tests` for the ``dilatometer`` stage, which reads
each record with :func:`record_tests` in worker processes. A workbook is read
into grids by ``files.sheets.read_grids``; ``layouts.read_sheet`` finds the
table of each sheet, and ``setup.read_information`` and ``setup.read_setup``
the details of the tests. ``sounding_names.sounding_match`` compares the
names with the investigation name, and ``cpt.supplemental.finding_row``
writes the findings. ``gex build-db`` reads the files of the tests, of their
readings and of the findings.

When you would change it: to change which files or sheets of a record are
read, or how a test is told to be the record's own. A new layout of a table
goes into ``layouts.py``. Why each rule is as it is:
docs/methods/dilatometer-tests.md.

Be careful: the decisions, the reasons and the notes of the report of
sheets are stored words, and so are the notes of a test, which become its
``reader_marks`` in the database.

The details follow. Five files are written, under ``results/dilatometer/``:

- the tests, one row each;
- their readings: the depth, the readings A, B and C and the corrected
  pressures p0, p1 and p2, as the file gives them;
- the findings: the water level, the depth of a collapse and the predrill
  depth of a test, each with the cell it was read from;
- what the tables report beside each reading (the stresses, the indices,
  the interpreted soil properties), as written. No database is built from
  this file: those values rest on assumptions that are not the file's to
  check;
- the report of every sheet that was looked at, and of every record of the
  type that has no table.
"""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.cpt.supplemental import finding_row
from geotech_extract.db.shape import AGS_FILE, FILE_OF_THE_INVESTIGATION
from geotech_extract.dilatometer import ags, layouts, setup
from geotech_extract.dilatometer.layouts import MEASURED_COLUMNS, REPORTED_COLUMNS
from geotech_extract.files import sheets, suffixes
from geotech_extract.files.records import DILATOMETER, read_index
from geotech_extract.files.tables import write_rows
from geotech_extract.pools import imap_with_progress
from geotech_extract.result_files import (
    DILATOMETER_FINDING_COLUMNS as FINDINGS_COLUMNS,
)
from geotech_extract.sounding_names import AGREES, sheet_relation, sounding_match

AGS = "AGS"
"""The layout of a test that was read from an AGS file."""

TEST_KEY = ("nzgd_id", "file_name", "sheet_name", "test_name", "push")
"""What tells one test from another, in every file of the stage. The name
and the push are text, a whole number without a decimal."""

TESTS_COLUMNS = (
    *TEST_KEY,
    "layout",
    "source_kind",
    "sounding_match",
    "membrane_calibration_a_kpa",
    "membrane_calibration_b_kpa",
    "test_comment",
    "readings",
    "min_depth_m",
    "max_depth_m",
    "notes",
)
"""The columns of the file of tests, in order."""

READINGS_COLUMNS = (*TEST_KEY, "reading_number", "depth_m", *MEASURED_COLUMNS)
"""The columns of the file of readings, in order."""

AS_REPORTED_COLUMNS = (*TEST_KEY, "reading_number", "depth_m", *REPORTED_COLUMNS)
"""The columns of the file of what the tables report, in order."""

# How each file of many records writes its numbers (see
# geotech_extract/files/tables.py). The decimals are the columns whose
# values are written as decimals in a run over every record of the
# source: a whole number in them is written 12.0. Every other value
# reported is written as it came, so 12 beside 12.5, as the source file
# gives it.
_DECIMALS_OF_TESTS = (
    "membrane_calibration_a_kpa",
    "membrane_calibration_b_kpa",
    "min_depth_m",
    "max_depth_m",
)
_DECIMALS_OF_READINGS = ("depth_m", *MEASURED_COLUMNS)
_DECIMALS_AS_REPORTED = (
    "depth_m",
    "total_vertical_stress_kpa",
    "pore_pressure_index_ud",
    "horizontal_effective_stress_kpa",
    "total_horizontal_stress_kpa",
)
_DECIMALS_OF_FINDINGS = ("value",)

SHEETS_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "test_name",
    "push",
    "layout",
    "decision",
    "reason",
    "readings",
    "notes",
)
"""The columns of the report of sheets, in order: a row for each test of a
sheet that has a table, and one for every other sheet."""

TAKEN = "taken"
REFUSED = "refused"
NO_TABLE = "no dilatometer table"
UNREADABLE = "unreadable file"
NO_FILE = "no file with a table"
NOT_READ = "not read"

ANOTHER_SOUNDING = "another sounding's test"
NO_FOLDER = "no folder of source files"
NOTHING_TO_READ = "no spreadsheet or AGS file among the files"
A_WORKBOOK_GIVES_THE_TESTS = "a workbook of the record gives its tests"
NO_GROUP = f"no group {ags.READINGS_GROUP}"
VELOCITIES_ALONE = "shear wave velocities and no pressure"

DETAILS_READ = "the details of the tests of the workbook are read here"
SETUP_NOT_KNOWN = "a setup sheet whose names are not the listed ones: not read"

_RECORDS_PER_TASK = 5


@dataclass
class Results:
    """The rows a record, or a run, gives to the five files of the stage.

    Attributes
    ----------
    tests : list[dict[str, Any]]
        The rows of the file of tests (``TESTS_COLUMNS``).
    readings : list[dict[str, Any]]
        The rows of the file of readings (``READINGS_COLUMNS``).
    findings : list[dict[str, Any]]
        The rows of the file of findings (``FINDINGS_COLUMNS``).
    as_reported : list[dict[str, Any]]
        The rows of the file of what the tables report
        (``AS_REPORTED_COLUMNS``).
    sheets : list[dict[str, Any]]
        The rows of the report of sheets (``SHEETS_COLUMNS``).
    """

    tests: list[dict[str, Any]] = field(default_factory=list)
    readings: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    as_reported: list[dict[str, Any]] = field(default_factory=list)
    sheets: list[dict[str, Any]] = field(default_factory=list)

    def extend(self, other: "Results") -> None:
        """Add the rows of another result after these.

        Parameters
        ----------
        other : Results
            The rows to add.
        """
        self.tests.extend(other.tests)
        self.readings.extend(other.readings)
        self.findings.extend(other.findings)
        self.as_reported.extend(other.as_reported)
        self.sheets.extend(other.sheets)


def _sheet_row(record_id: int, **cells: Any) -> dict[str, Any]:
    """Make a row of the report of sheets.

    Parameters
    ----------
    record_id : int
        The number of the record.
    **cells : Any
        The cells of the row that are not empty.

    Returns
    -------
    dict[str, Any]
        The row, with every column of ``SHEETS_COLUMNS``.
    """
    return dict.fromkeys(SHEETS_COLUMNS) | {"nzgd_id": record_id} | cells


@dataclass(frozen=True)
class _Found:
    """A test found in a workbook, and what is decided of it.

    Attributes
    ----------
    sheet_name : str
        The sheet of its table.
    sheet : layouts.Sheet
        What that sheet holds.
    table : layouts.Table
        The table of the test.
    sounding_match : str or None
        ``matched``, ``only`` or ``unmatched`` for a test that is taken;
        None for one that is not.
    reason : str
        Why the test is not taken; empty if it is.
    """

    sheet_name: str
    sheet: layouts.Sheet
    table: layouts.Table
    sounding_match: str | None
    reason: str


def _within_the_workbook(test: _Found) -> tuple[str, str, str]:
    """Give what tells a test from the others of its workbook.

    Parameters
    ----------
    test : _Found
        A test of a workbook.

    Returns
    -------
    tuple[str, str, str]
        The sheet, the name and the push of the test.
    """
    return test.sheet_name, test.table.test_name, test.table.push


def _decided(
    found: Sequence[tuple[str, layouts.Sheet, layouts.Table]],
    investigation_id: str | None,
) -> list[_Found]:
    """Decide which tests of one workbook are the record's own.

    Parameters
    ----------
    found : Sequence[tuple[str, layouts.Sheet, layouts.Table]]
        The tests of the workbook, each with the name of its sheet and what
        the sheet holds.
    investigation_id : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    list[_Found]
        Each test with its decision. A test the reader refused keeps that
        reason. The others are judged by the name of their sheet and, where
        that says nothing, by the name the sheet gives the test: a name
        that conflicts with the investigation's makes the test another
        sounding's, one that agrees makes it ``matched``; where neither
        name says anything the test is ``only`` if the workbook gives no
        other, and ``unmatched`` otherwise.
    """
    readable = sum(not table.refusal for _, _, table in found)
    decided = []
    for sheet_name, sheet, table in found:
        match, reason = None, table.refusal
        if not reason:
            match = sounding_match(
                [sheet_name, table.test_name], investigation_id, alone=readable == 1
            )
            if match is None:
                reason = ANOTHER_SOUNDING
        decided.append(_Found(sheet_name, sheet, table, match, reason))
    return decided


def _test_of(
    details: setup.Details, of_one_test: bool, found: Sequence[_Found]
) -> _Found | None:
    """Find the test that a sheet of details is of.

    Parameters
    ----------
    details : setup.Details
        What the sheet says, with the name it gives its test.
    of_one_test : bool
        Whether the sheet is the information sheet of the two-block
        layout, which is of one test and names it by a code; a setup sheet
        names each test as the table of readings does.
    found : Sequence[_Found]
        The tests of the workbook.

    Returns
    -------
    _Found or None
        For a setup sheet, the test of the same name and push. For an
        information sheet, the one test of the workbook; in a workbook of
        several, the one whose sheet, or whose name, agrees with the code
        of the information sheet. None if the workbook has no such test or
        more than one.
    """
    if not of_one_test:
        named = [
            test
            for test in found
            if (test.table.test_name, test.table.push)
            == (details.test_name, details.push)
        ]
    elif len(found) == 1:
        named = list(found)
    else:
        named = [
            test
            for test in found
            if AGREES
            in (
                sheet_relation(test.sheet_name, details.test_name),
                sheet_relation(test.table.test_name, details.test_name),
            )
        ]
    return named[0] if len(named) == 1 else None


def _read_workbook(
    record_id: int,
    file_name: str,
    grids: Mapping[str, layouts.Grid],
    investigation_id: str | None,
) -> Results:
    """Find the dilatometer tests in the sheets of one workbook.

    Parameters
    ----------
    record_id : int
        The number of the record.
    file_name : str
        The name of the workbook.
    grids : Mapping[str, layouts.Grid]
        The cells of each of its sheets.
    investigation_id : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    Results
        The rows of the workbook. The findings of a sheet of details are
        those of the test the sheet is of, if that test is taken; they are
        written without a test where the workbook has a test that is taken
        and the sheet names none of its tests; they are left out where the
        sheet is of a test that is not taken, and where no test of the
        workbook is.
    """
    result = Results()
    read = {name: layouts.read_sheet(grid) for name, grid in grids.items()}
    found = _decided(
        [(name, sheet, table) for name, sheet in read.items() for table in sheet.tests],
        investigation_id,
    )
    taken = [test for test in found if test.sounding_match is not None]

    # The sheets of details, and the test each is of.
    remarked: dict[str, str] = {}
    details_of: dict[tuple[str, str, str], setup.Details] = {}
    for name, grid in grids.items():
        if read[name].layout or read[name].refusal:
            continue
        information = setup.read_information(grid)
        tests_of_a_setup = () if information else setup.read_setup(grid)
        if information is None and tests_of_a_setup is None:
            if setup.looks_like_a_setup(grid):
                remarked[name] = SETUP_NOT_KNOWN
            continue
        remarked[name] = DETAILS_READ
        for details in (information,) if information else tests_of_a_setup or ():
            test = _test_of(details, information is not None, found)
            if test is not None and test.sounding_match is None:
                continue
            if test is None and not taken:
                continue
            if test is not None:
                details_of[_within_the_workbook(test)] = details
            result.findings.extend(
                finding_row(record_id, file_name, name, finding)
                | {
                    "test_sheet_name": test.sheet_name if test else None,
                    "test_name": test.table.test_name if test else None,
                    "push": test.table.push if test else None,
                }
                for finding in details.findings
            )

    tests_of_a_sheet: dict[str, list[_Found]] = {}
    for test in found:
        tests_of_a_sheet.setdefault(test.sheet_name, []).append(test)
    for name, sheet in read.items():
        about = {"file_name": file_name, "sheet_name": name}
        if sheet.refusal:
            result.sheets.append(
                _sheet_row(
                    record_id,
                    **about,
                    decision=REFUSED,
                    reason=sheet.refusal,
                    notes="; ".join(sheet.notes),
                )
            )
        elif not sheet.layout:
            result.sheets.append(
                _sheet_row(
                    record_id, **about, decision=NO_TABLE, notes=remarked.get(name, "")
                )
            )
        for test in tests_of_a_sheet.get(name, ()):
            details = details_of.get(_within_the_workbook(test))
            _add_test(result, record_id, file_name, test, details)
    return result


def _add_test(
    result: Results,
    record_id: int,
    file_name: str,
    test: _Found,
    details: setup.Details | None,
    source_kind: str = FILE_OF_THE_INVESTIGATION,
) -> None:
    """Write the rows of one test of a workbook or of an AGS file.

    Parameters
    ----------
    result : Results
        The rows of the workbook, to which the test's are added: its row
        of the report of sheets, and, if it is taken, its row of the tests
        and the rows of its readings and of what its table reports.
    record_id : int
        The number of the record.
    file_name : str
        The name of the workbook.
    test : _Found
        The test, with what was decided of it.
    details : setup.Details or None
        What a sheet of details says of the test, if one does.
    source_kind : str, optional
        ``FILE_OF_THE_INVESTIGATION`` or ``AGS_FILE``.
    """
    table = test.table
    key = {
        "nzgd_id": record_id,
        "file_name": file_name,
        "sheet_name": test.sheet_name,
        "test_name": table.test_name,
        "push": table.push,
    }
    notes = [*test.sheet.notes, *table.notes]

    def sheet_row(decision: str, **cells: Any) -> dict[str, Any]:
        """Make the test's row of the report of sheets.

        Parameters
        ----------
        decision : str
            ``TAKEN`` or ``REFUSED``.
        **cells : Any
            The other cells that are not empty.

        Returns
        -------
        dict[str, Any]
            The row, with the notes as they stand when it is made.
        """
        return _sheet_row(
            record_id,
            **{name: key[name] for name in TEST_KEY[1:]},
            layout=test.sheet.layout,
            decision=decision,
            readings=len(table.readings),
            notes="; ".join(notes),
            **cells,
        )

    if test.sounding_match is None:
        result.sheets.append(sheet_row(REFUSED, reason=test.reason))
        return
    stated = (table.calibration_a, table.calibration_b, table.calibration_unit)
    if details is not None and details.calibration_unit:
        stated = (
            details.calibration_a,
            details.calibration_b,
            details.calibration_unit,
        )
    calibration_a, calibration_b, remark = setup.calibrations_borne_out(
        *stated, table.readings
    )
    notes += [remark] if remark else []
    notes += setup.remarks(table.readings, calibration_a, calibration_b)
    depths = [reading.depth_m for reading in table.readings]
    result.tests.append(
        key
        | {
            "layout": test.sheet.layout,
            "source_kind": source_kind,
            "sounding_match": test.sounding_match,
            "membrane_calibration_a_kpa": calibration_a,
            "membrane_calibration_b_kpa": calibration_b,
            "test_comment": details.comment if details else None,
            "readings": len(table.readings),
            "min_depth_m": min(depths),
            "max_depth_m": max(depths),
            "notes": "; ".join(notes),
        }
    )
    for place, reading in enumerate(table.readings, start=1):
        of_the_reading = key | {"reading_number": place, "depth_m": reading.depth_m}
        result.readings.append(
            of_the_reading | dict(zip(MEASURED_COLUMNS, reading.measured, strict=True))
        )
        result.as_reported.append(
            of_the_reading | dict(zip(REPORTED_COLUMNS, reading.reported, strict=True))
        )
    result.sheets.append(sheet_row(TAKEN))


def _read_ags(record_id: int, path: Path, investigation_id: str | None) -> Results:
    """Find the dilatometer tests of one AGS file.

    Parameters
    ----------
    record_id : int
        The number of the record.
    path : Path
        The AGS file.
    investigation_id : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    Results
        The rows of the file. A test is told by its location and what the
        file calls it there; its sheet is the group of readings. A test
        whose location is named for another sounding is not taken; one
        whose location agrees with the investigation is ``matched``; where
        the location says nothing the tests are ``only`` if the file has
        one location, and ``unmatched`` otherwise. A test of shear wave
        velocities alone is no dilatometer test, and the report says so.
        The findings of a test stand under the group of tests, without the
        place of a cell.
    """
    result = Results()
    about = {"file_name": path.name}
    try:
        tests = ags.read_tests(path)
    except ags.HeadingsError as error:
        result.sheets.append(
            _sheet_row(
                record_id,
                **about,
                sheet_name=ags.READINGS_GROUP,
                decision=REFUSED,
                reason=layouts.HEADER_NOT_KNOWN,
                notes=str(error),
            )
        )
        return result
    except ags.AgsError as error:
        result.sheets.append(
            _sheet_row(record_id, **about, decision=UNREADABLE, reason=str(error))
        )
        return result
    if not tests:
        result.sheets.append(
            _sheet_row(record_id, **about, decision=NO_TABLE, reason=NO_GROUP)
        )
        return result

    judged = [(test, ags.judged(test)) for test in tests]
    locations = {test.location for test, of in judged if not of.table.refusal}
    sheet = layouts.Sheet(layout=AGS)
    for test, of in judged:
        table = of.table
        if table.refusal == layouts.NO_READING:
            result.sheets.append(
                _sheet_row(
                    record_id,
                    **about,
                    sheet_name=ags.READINGS_GROUP,
                    test_name=test.location,
                    push=test.test,
                    layout=AGS,
                    decision=NO_TABLE,
                    reason=VELOCITIES_ALONE if of.velocities else layouts.NO_READING,
                    notes="; ".join(table.notes),
                )
            )
            continue
        match, reason = None, table.refusal
        if not reason:
            match = sounding_match(
                [test.location], investigation_id, alone=len(locations) == 1
            )
            if match is None:
                reason = ANOTHER_SOUNDING
        found = _Found(ags.READINGS_GROUP, sheet, table, match, reason)
        _add_test(result, record_id, path.name, found, None, AGS_FILE)
        if match is None:
            continue
        result.findings.extend(
            finding_row(record_id, path.name, ags.TESTS_GROUP, finding)
            | {
                # A value of an AGS file has no row or column of a sheet.
                "row": None,
                "column": None,
                "test_sheet_name": ags.READINGS_GROUP,
                "test_name": test.location,
                "push": test.test,
            }
            for finding in of.findings
        )
    return result


def record_tests(record_dir: Path, investigation_id: str | None) -> Results:
    """Find the dilatometer tests in the files of one record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's source files, named with the record's ID.
    investigation_id : str or None
        The name the index gives the record's investigation, used to tell
        the record's own test from another sounding's.

    Returns
    -------
    Results
        The rows of the record for the five files of the stage. Files are
        taken in the order of their names, and the sheets of a workbook in
        its own order. The AGS files of the record are read only if none of
        its workbooks gives a test, and a test read from one is marked;
        beside a workbook's tests they are listed as not read. A file that
        cannot be read has a row in the report of sheets, as has a record
        with neither a spreadsheet nor an AGS file.
    """
    record_id = int(record_dir.name)
    result = Results()
    files = sorted(path for path in record_dir.iterdir() if path.is_file())
    paths = [path for path in files if path.suffix.lower() in sheets.SUFFIXES]
    ags_paths = [path for path in files if path.suffix.lower() == suffixes.AGS]
    if not paths and not ags_paths:
        result.sheets.append(
            _sheet_row(record_id, decision=NO_FILE, reason=NOTHING_TO_READ)
        )
    for path in paths:
        try:
            grids = sheets.read_grids(path)
        except sheets.UnreadableFileError as error:
            result.sheets.append(
                _sheet_row(
                    record_id,
                    file_name=path.name,
                    decision=UNREADABLE,
                    reason=str(error),
                )
            )
            continue
        result.extend(_read_workbook(record_id, path.name, grids, investigation_id))
    given_by_a_workbook = bool(result.tests)
    for path in ags_paths:
        if given_by_a_workbook:
            result.sheets.append(
                _sheet_row(
                    record_id,
                    file_name=path.name,
                    decision=NOT_READ,
                    reason=A_WORKBOOK_GIVES_THE_TESTS,
                )
            )
        else:
            result.extend(_read_ags(record_id, path, investigation_id))
    return result


def _tests_of(task: tuple[Path, str | None]) -> Results:
    """Run :func:`record_tests` for one task of a worker process.

    Parameters
    ----------
    task : tuple[Path, str or None]
        A record's folder and the name of its investigation.

    Returns
    -------
    Results
        What :func:`record_tests` returns for the record; for a record
        without a folder, its one row of the report of sheets.
    """
    record_dir, investigation_id = task
    if not record_dir.is_dir():
        return Results(
            sheets=[
                _sheet_row(int(record_dir.name), decision=NO_FILE, reason=NO_FOLDER)
            ]
        )
    return record_tests(record_dir, investigation_id)


def extract_dilatometer_tests(
    index_path: Path,
    source_dir: Path,
    tests_path: Path,
    readings_path: Path,
    findings_path: Path,
    as_reported_path: Path,
    sheets_path: Path,
    workers: int | None = None,
) -> None:
    """Extract the dilatometer tests of every record of the type.

    Parameters
    ----------
    index_path : Path
        The record index, a CSV file with the columns ``nzgd_id`` and
        ``Type`` and, optionally, ``InvestigationId``. The records whose
        type is ``DMT`` are read.
    source_dir : Path
        The folder of source files, holding one folder per record that is
        named with the record's ID.
    tests_path : Path
        The CSV file of tests to write.
    readings_path : Path
        The CSV file of their readings to write.
    findings_path : Path
        The CSV file of the values found beside the tests to write.
    as_reported_path : Path
        The CSV file to write of what the tables report beside each
        reading, as written.
    sheets_path : Path
        The CSV report to write of every sheet that was looked at. Every
        record of the type has at least one row in it.
    workers : int or None, optional
        The number of worker processes. None means one per CPU.
    """
    index = read_index(index_path, empty_only=False)
    records = index.loc[index["Type"] == DILATOMETER].sort_values("nzgd_id")
    names = records.get("InvestigationId", pd.Series(pd.NA, index=records.index))
    tasks = [
        (source_dir / str(record_id), None if pd.isna(name) else str(name))
        for record_id, name in zip(records["nzgd_id"], names, strict=True)
    ]

    result = Results()
    with imap_with_progress(
        _tests_of,
        tasks,
        processes=workers or os.cpu_count(),
        chunksize=_RECORDS_PER_TASK,
        stage="dilatometer",
    ) as of_the_records:
        for of_a_record in of_the_records:
            result.extend(of_a_record)

    write_rows(
        tests_path,
        result.tests,
        TESTS_COLUMNS,
        whole_numbers=["readings"],
        decimals=_DECIMALS_OF_TESTS,
    )
    write_rows(
        readings_path,
        result.readings,
        READINGS_COLUMNS,
        whole_numbers=["reading_number"],
        decimals=_DECIMALS_OF_READINGS,
    )
    write_rows(
        findings_path,
        result.findings,
        FINDINGS_COLUMNS,
        whole_numbers=["row", "column"],
        decimals=_DECIMALS_OF_FINDINGS,
    )
    write_rows(
        as_reported_path,
        result.as_reported,
        AS_REPORTED_COLUMNS,
        whole_numbers=["reading_number"],
        decimals=_DECIMALS_AS_REPORTED,
    )
    write_rows(sheets_path, result.sheets, SHEETS_COLUMNS, whole_numbers=["readings"])
