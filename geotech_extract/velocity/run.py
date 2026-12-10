"""Extract the velocity profiles of every record that has source files.

The spreadsheets of every record are searched for columns of velocities.
The record of a seismic dilatometer whose spreadsheets give no shear wave
profile has the velocities of its AGS file read instead (the heading
``DMTT_SWV`` of its dilatometer tests), and such a profile is marked.

Where it sits in a run: ``gex extract`` (``pipeline.extract``) calls
:func:`extract_velocity_profiles` for the ``velocity`` stage, which reads
each record with :func:`record_profiles` in worker processes. A spreadsheet
is read into grids by ``files.sheets.read_grids``, and
``profiles.velocity_columns`` finds and judges its columns.
``_sounding_outcomes`` tells a sheet of another sounding, with
``sounding_names.sounding_match``. The AGS file of a dilatometer is read by
``dilatometer.ags.read_tests``. This file writes
``results/velocity/velocity_columns.csv`` (every column and the decision on
it) and ``results/velocity/velocity_measurements.csv`` (the readings of the
profiles accepted); ``gex build-db`` reads both.

When you would change it: to change which files of a record are searched,
or how a profile is told to be the record's own. How a column is found and
judged is in ``profiles.py``. Why each rule is as it is:
docs/methods/velocity-profiles.md.

Be careful: ``gex build-db`` takes the profiles whose decision is
``ACCEPTED``. The decisions and the reasons of ``velocity_columns.csv`` are
stored words.
"""

import functools
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.db.shape import AGS_FILE, FILE_OF_THE_INVESTIGATION
from geotech_extract.dilatometer import ags
from geotech_extract.dilatometer.layouts import HEADER_NOT_KNOWN, number_of
from geotech_extract.files import sheets, suffixes
from geotech_extract.files.records import DILATOMETER, read_index
from geotech_extract.files.tables import write_rows
from geotech_extract.parameters import VelocityParameters
from geotech_extract.pools import imap_with_progress
from geotech_extract.result_files import ACCEPTED, REJECTED
from geotech_extract.sounding_names import sounding_match
from geotech_extract.velocity.profiles import (
    Reading,
    VelocityColumn,
    comment,
    profile_of_rows,
    velocity_columns,
)

COLUMN_REPORT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "header_row",
    "header",
    "wave_type",
    "depth_kind",
    "depth_headers",
    "depths_negated",
    "values",
    "out_of_bounds",
    "ignored_below",
    "readings",
    "median_spacing_m",
    "min_velocity_m_per_s",
    "max_velocity_m_per_s",
    "decision",
    "reason",
    "sounding_match",
    "source_kind",
    "location",
    "test",
    "source_note",
)
"""The columns of the report of velocity columns, in order. A column of a
sheet has the kind of source ``FILE_OF_THE_INVESTIGATION``. The velocities
of a test of an AGS file have ``AGS_FILE``, the group of readings as their
sheet, the heading as their header, the location and the test of the file,
and no column number or header row."""

MEASUREMENT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "header_row",
    "location",
    "test",
    "wave_type",
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
)
"""The columns of the file of readings of the accepted profiles, in order.
The first seven identify the profile a reading belongs to: a profile of a
sheet by its column number and header row, one of an AGS file by its
location and test."""

# The report's columns of whole numbers. They are empty in the row of a file
# that could not be read, and must still be written as whole numbers.
_WHOLE_NUMBER_COLUMNS = [
    "column_number",
    "header_row",
    "values",
    "out_of_bounds",
    "ignored_below",
    "readings",
]
# The readings of an AGS file have no column number or header row.
_MEASUREMENT_WHOLE_NUMBERS = ["column_number", "header_row"]
# The columns written as decimals (see geotech_extract/files/tables.py): a
# whole number in them is written 12.0, as a run over every record wrote it.
_REPORT_DECIMALS = ["median_spacing_m", "min_velocity_m_per_s", "max_velocity_m_per_s"]
_MEASUREMENT_DECIMALS = [
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
]
_RECORDS_PER_TASK = 20
_UNIT_OF_A_VELOCITY = "m/s"


def _sounding_outcomes(
    found: Sequence[tuple[str, VelocityColumn]], investigation_id: str | None
) -> list[tuple[str | None, str | None]]:
    """Decide which accepted profiles of one file are the record's own.

    Parameters
    ----------
    found : Sequence[tuple[str, VelocityColumn]]
        The velocity columns of one file, each with the name of its sheet.
    investigation_id : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    list[tuple[str or None, str or None]]
        For each column, why it is rejected (or None) and its sounding
        match (or None). The decision is made for a sheet as a whole, by
        :func:`~geotech_extract.sounding_names.sheet_relation`. A
        profile on a sheet whose name conflicts with the investigation's
        is rejected as another sounding's, even if it is the only one in
        the file. One on a sheet whose name agrees is ``matched``. One on
        a sheet whose name says nothing is ``only`` if no other sheet of
        the file has a measured profile, and ``unmatched`` otherwise.
    """
    sheets_with_a_profile = {
        sheet_name for sheet_name, column in found if column.accepted
    }
    outcomes: list[tuple[str | None, str | None]] = []
    for sheet_name, column in found:
        if not column.accepted:
            outcomes.append((column.rejection_reason, None))
            continue
        match = sounding_match(
            [sheet_name], investigation_id, alone=len(sheets_with_a_profile) == 1
        )
        outcomes.append(
            ("another sounding's sheet", None) if match is None else (None, match)
        )
    return outcomes


def _report_cells(column: VelocityColumn) -> dict[str, Any]:
    """Give what the report says of a profile whatever it was read from.

    Parameters
    ----------
    column : VelocityColumn
        A velocity column of a sheet, or the velocities of a test of an AGS
        file.

    Returns
    -------
    dict[str, Any]
        The cells of its row of the report that are counted or measured
        from it.
    """
    velocities = [reading.velocity_m_per_s for reading in column.readings]
    return {
        "header": column.header,
        "wave_type": column.wave_type,
        "depth_kind": column.depth_kind,
        "depth_headers": " ; ".join(column.depth_headers),
        "depths_negated": column.depths_negated,
        "values": column.values,
        "out_of_bounds": column.out_of_bounds,
        "ignored_below": column.ignored_below,
        "readings": len(column.readings),
        "median_spacing_m": column.median_spacing_m,
        "min_velocity_m_per_s": min(velocities, default=None),
        "max_velocity_m_per_s": max(velocities, default=None),
    }


def _ags_profiles(
    path: Path, investigation_id: str | None, parameters: VelocityParameters
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find the shear wave profiles of the dilatometer tests of one AGS file.

    Parameters
    ----------
    path : Path
        An AGS file of a record of a dilatometer test.
    investigation_id : str or None
        The name the index gives the record's investigation.
    parameters : VelocityParameters
        The parameters for judging a velocity column.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        The rows of the column report and the readings, as
        :func:`record_profiles` gives them: a row for each test that has a
        shear wave velocity, and one for a file that could not be read or
        whose groups are not the listed ones. The velocities of a test are
        a profile if they are headed ``m/s``, their depths are in metres,
        and at least two of them are within the bounds, as in a column of a
        sheet. A test whose location is named for another sounding is
        rejected; one whose location agrees with the investigation is
        ``matched``; where the location says nothing the profiles are
        ``only`` if the file has one location with a profile, and
        ``unmatched`` otherwise.
    """
    record_id = int(path.parent.name)
    row: dict[str, Any] = dict.fromkeys(COLUMN_REPORT_COLUMNS)
    row.update(nzgd_id=record_id, file_name=path.name)
    try:
        tests = ags.read_tests(path)
    except ags.HeadingsError as error:
        return [
            row
            | {
                "sheet_name": ags.READINGS_GROUP,
                "decision": REJECTED,
                "reason": HEADER_NOT_KNOWN,
                "source_note": str(error),
            }
        ], []
    except ags.AgsError as error:
        return [row | {"decision": "unreadable file", "reason": str(error)}], []

    found: list[tuple[ags.AgsTest, VelocityColumn, str | None]] = []
    for test in tests:
        rows = [
            (number_of(cells[test.depth_heading]), velocity)
            for cells in test.rows
            if (velocity := number_of(cells.get(ags.VELOCITY))) is not None
        ]
        if not rows:
            continue
        column = profile_of_rows(ags.VELOCITY, test.depth_heading, rows, parameters)
        unit = test.units[ags.VELOCITY]
        reason = column.rejection_reason
        if unit.replace(" ", "").lower() != _UNIT_OF_A_VELOCITY:
            reason = f"the velocities are headed {ags.headed(unit)}"
        elif not ags.depths_in_metres(test):
            depth_unit = test.units.get(test.depth_heading, "")
            reason = f"the depths are headed {ags.headed(depth_unit)}"
        found.append((test, column, reason))

    # As for the sheets of a workbook: the locations that hold a profile,
    # whoever's they are.
    locations = {test.location for test, _, reason in found if reason is None}
    report: list[dict[str, Any]] = []
    measurements: list[dict[str, Any]] = []
    for test, column, judged in found:
        reason, match = judged, None
        if reason is None:
            match = sounding_match(
                [test.location], investigation_id, alone=len(locations) == 1
            )
            if match is None:
                reason = "another sounding's location"
        report.append(
            row
            | _report_cells(column)
            | {
                "sheet_name": ags.READINGS_GROUP,
                "decision": ACCEPTED if reason is None else REJECTED,
                "reason": reason,
                "sounding_match": match,
                "source_kind": AGS_FILE,
                "location": test.location,
                "test": test.test,
            }
        )
        if reason is not None:
            continue
        measurements.extend(
            _measurement(
                record_id,
                path.name,
                ags.READINGS_GROUP,
                column,
                reading,
                location=test.location,
                test=test.test,
            )
            for reading in column.readings
        )
    return report, measurements


def _measurement(
    record_id: int,
    file_name: str,
    sheet_name: str,
    column: VelocityColumn,
    reading: Reading,
    **where: Any,
) -> dict[str, Any]:
    """Make the row of one reading of an accepted profile.

    Parameters
    ----------
    record_id : int
        The number of the record.
    file_name : str
        The file of the profile.
    sheet_name : str
        Its sheet, or the group of an AGS file.
    column : VelocityColumn
        The profile.
    reading : Reading
        The reading.
    **where : Any
        What else tells the profile: the column number and header row of
        a sheet's, or the location and test of an AGS file's.

    Returns
    -------
    dict[str, Any]
        The row, with every column of ``MEASUREMENT_COLUMNS``; empty where
        the profile or the reading has nothing.
    """
    return (
        dict.fromkeys(MEASUREMENT_COLUMNS)
        | {
            "nzgd_id": record_id,
            "file_name": file_name,
            "sheet_name": sheet_name,
            "wave_type": column.wave_type,
            "top_depth_m": reading.top_depth_m,
            "bottom_depth_m": reading.bottom_depth_m,
            "depth_m": reading.depth_m,
            "velocity_m_per_s": reading.velocity_m_per_s,
            "lower_bound_m_per_s": reading.lower_bound_m_per_s,
            "upper_bound_m_per_s": reading.upper_bound_m_per_s,
        }
        | where
    )


def record_profiles(
    record_dir: Path,
    investigation_id: str | None,
    parameters: VelocityParameters,
    record_type: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find the velocity profiles in the files of one record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's source files, named with the record's ID.
    investigation_id : str or None
        The name the index gives the record's investigation, used to tell
        the record's own sheet from another sounding's.
    parameters : VelocityParameters
        The parameters for judging a velocity column.
    record_type : str or None, optional
        The type the index gives the record. The AGS files of a record of
        a dilatometer test (``DMT``) are read if none of its spreadsheets
        gives a shear wave profile that is accepted; those of any other
        record are not opened.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        The rows of the column report (``COLUMN_REPORT_COLUMNS``): one for
        each velocity column that holds a value, one for each file that
        could not be read, and, where the AGS files of the record are read,
        one for each of their tests that has a shear wave velocity. Each
        column's row carries the comment its file gives about its test
        (``source_note``), if it gives one. Then the readings of the
        accepted profiles (``MEASUREMENT_COLUMNS``). Files are taken in the
        order of their names, the spreadsheets before the AGS files.
    """
    record_id = int(record_dir.name)
    report: list[dict[str, Any]] = []
    measurements: list[dict[str, Any]] = []
    entries = sorted(record_dir.iterdir())
    for path in entries:
        if not path.is_file() or path.suffix.lower() not in sheets.SUFFIXES:
            continue
        row: dict[str, Any] = dict.fromkeys(COLUMN_REPORT_COLUMNS)
        row.update(nzgd_id=record_id, file_name=path.name)
        try:
            grids = sheets.read_grids(path)
        except sheets.UnreadableFileError as error:
            report.append(row | {"decision": "unreadable file", "reason": str(error)})
            continue
        # What the file says about its test: the first comment of its sheets.
        row["source_note"] = next(filter(None, map(comment, grids.values())), None)
        found = [
            (sheet_name, column)
            for sheet_name, grid in grids.items()
            for column in velocity_columns(grid, parameters)
        ]
        outcomes = _sounding_outcomes(found, investigation_id)
        for (sheet_name, column), (reason, match) in zip(found, outcomes, strict=True):
            report.append(
                row
                | _report_cells(column)
                | {
                    "sheet_name": sheet_name,
                    "column_number": column.column_index + 1,
                    "header_row": column.header_row + 1,
                    "decision": ACCEPTED if reason is None else REJECTED,
                    "reason": reason,
                    "sounding_match": match,
                    "source_kind": FILE_OF_THE_INVESTIGATION,
                }
            )
            if reason is not None:
                continue
            measurements.extend(
                _measurement(
                    record_id,
                    path.name,
                    sheet_name,
                    column,
                    reading,
                    column_number=column.column_index + 1,
                    header_row=column.header_row + 1,
                )
                for reading in column.readings
            )
    has_a_shear_wave_profile = any(
        line["decision"] == ACCEPTED and line["wave_type"] == "S" for line in report
    )
    if record_type == DILATOMETER and not has_a_shear_wave_profile:
        for path in entries:
            if path.is_file() and path.suffix.lower() == suffixes.AGS:
                of_the_file = _ags_profiles(path, investigation_id, parameters)
                report.extend(of_the_file[0])
                measurements.extend(of_the_file[1])
    return report, measurements


def _profiles_of(
    task: tuple[Path, str | None, str | None], parameters: VelocityParameters
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run :func:`record_profiles` for one task of a worker process.

    Parameters
    ----------
    task : tuple[Path, str or None, str or None]
        A record's folder, the name of its investigation and its type.
    parameters : VelocityParameters
        The parameters for judging a velocity column.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        What :func:`record_profiles` returns for the record.
    """
    record_dir, investigation_id, record_type = task
    return record_profiles(record_dir, investigation_id, parameters, record_type)


def extract_velocity_profiles(
    index_path: Path,
    source_dir: Path,
    columns_path: Path,
    measurements_path: Path,
    parameters: VelocityParameters,
    workers: int | None = None,
) -> None:
    """Extract the measured velocity profiles of every record.

    The spreadsheets and text files of each record of the index that has a
    folder in ``source_dir`` are searched for shear and pressure wave
    velocity columns, whatever the record's type: seismic CPTs are CPT
    records, and crosshole tests are filed as boreholes. The AGS files of a
    record are read only for a record of a dilatometer test whose
    spreadsheets give no shear wave profile.

    Parameters
    ----------
    index_path : Path
        The record index, a CSV file with the column ``nzgd_id`` and,
        optionally, ``InvestigationId`` and ``Type``. Without the type no
        record is taken as that of a dilatometer test.
    source_dir : Path
        The folder of source files, holding one folder per record that is
        named with the record's ID.
    columns_path : Path
        The CSV report to write: every velocity column that holds a value,
        with the decision made about it, and every file that could not be
        read. Its parent folder is created.
    measurements_path : Path
        The CSV file to write the readings of the accepted profiles to. Its
        parent folder is created.
    parameters : VelocityParameters
        The parameters for judging a velocity column, which every worker
        process is given.
    workers : int or None, optional
        The number of worker processes. None means one per CPU.
    """
    index = read_index(index_path, empty_only=False)
    records = index.sort_values("nzgd_id")
    nothing = pd.Series(pd.NA, index=records.index)
    names = records.get("InvestigationId", nothing)
    types = records.get("Type", nothing)
    tasks = [
        (
            source_dir / str(record_id),
            None if pd.isna(name) else str(name),
            None if pd.isna(record_type) else str(record_type),
        )
        for record_id, name, record_type in zip(
            records["nzgd_id"], names, types, strict=True
        )
        if (source_dir / str(record_id)).is_dir()
    ]

    report: list[dict[str, Any]] = []
    measurements: list[dict[str, Any]] = []
    with imap_with_progress(
        functools.partial(_profiles_of, parameters=parameters),
        tasks,
        processes=workers or os.cpu_count(),
        chunksize=_RECORDS_PER_TASK,
        stage="velocity",
    ) as results:
        for record_report, record_measurements in results:
            report.extend(record_report)
            measurements.extend(record_measurements)

    write_rows(
        columns_path,
        report,
        COLUMN_REPORT_COLUMNS,
        whole_numbers=_WHOLE_NUMBER_COLUMNS,
        decimals=_REPORT_DECIMALS,
    )
    write_rows(
        measurements_path,
        measurements,
        MEASUREMENT_COLUMNS,
        whole_numbers=_MEASUREMENT_WHOLE_NUMBERS,
        decimals=_MEASUREMENT_DECIMALS,
    )
