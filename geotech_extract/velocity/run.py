"""Extract the velocity profiles of every record that has source files."""

import functools
import itertools
import multiprocessing
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd
from tqdm import tqdm

from geotech_extract.parameters import VelocityParameters
from geotech_extract.velocity import sheets
from geotech_extract.velocity.profiles import (
    VelocityColumn,
    comment,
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
    "source_note",
)
"""The columns of the report of velocity columns, in order."""

MEASUREMENT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "header_row",
    "wave_type",
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
)
"""The columns of the file of readings of the accepted profiles, in order.
The first five identify the profile a reading belongs to."""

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
_RECORDS_PER_TASK = 20


def _sounding_labels(name: str) -> dict[str, set[str]]:
    """Find the labels of soundings in a name.

    Parameters
    ----------
    name : str
        The name of a sheet or of an investigation.

    Returns
    -------
    dict[str, set[str]]
        For each run of letters that is followed by a number, in lower
        case, the numbers that follow it, without leading zeros: ``SCPT-01``
        gives ``{"scpt": {"1"}}``.
    """
    tokens = re.findall(r"[a-z]+|\d+", name.lower())
    labels: dict[str, set[str]] = {}
    for letters, number in itertools.pairwise(tokens):
        if letters.isalpha() and number.isdigit():
            labels.setdefault(letters, set()).add(str(int(number)))
    return labels


def sounding_relation(sheet_name: str, investigation_id: str | None) -> str:
    """Say what a sheet's name tells about whose profile the sheet holds.

    The names are compared by their sounding labels: letters followed by a
    number, such as ``SCPT-01``, ``sCPT1`` or ``SCPT7006``.

    Parameters
    ----------
    sheet_name : str
        The name of a sheet of a workbook.
    investigation_id : str or None
        The name the index gives the record's investigation.

    Returns
    -------
    str
        ``conflicts`` if some letters of a label are in both names but with
        no number in common, as in ``SCPT7006_Seismic Data`` and
        ``SCPT7007``, or ``AU22-DC-SCPT002`` and ``AU22-DC-SCPT001`` (which
        share a project code): the sheet is another sounding's. ``agrees``
        if the names share label letters and every shared one has a number
        in common, as ``SCPT-01`` and ``sCPT1`` do. ``neutral`` if the
        names have no label letters in common, or there is no investigation
        name.
    """
    sheet_labels = _sounding_labels(sheet_name)
    record_labels = _sounding_labels(investigation_id or "")
    shared_letters = sheet_labels.keys() & record_labels.keys()
    if not shared_letters:
        return "neutral"
    if any(
        not sheet_labels[letters] & record_labels[letters] for letters in shared_letters
    ):
        return "conflicts"
    return "agrees"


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
        match (or None). The decision is made for a sheet as a whole. A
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
        relation = sounding_relation(sheet_name, investigation_id)
        if not column.accepted:
            outcomes.append((column.rejection_reason, None))
        elif relation == "conflicts":
            outcomes.append(("another sounding's sheet", None))
        elif relation == "agrees":
            outcomes.append((None, "matched"))
        elif len(sheets_with_a_profile) == 1:
            outcomes.append((None, "only"))
        else:
            outcomes.append((None, "unmatched"))
    return outcomes


def record_profiles(
    record_dir: Path, investigation_id: str | None, parameters: VelocityParameters
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find the velocity profiles in the spreadsheets of one record.

    Parameters
    ----------
    record_dir : Path
        The folder of the record's source files, named with the record's ID.
    investigation_id : str or None
        The name the index gives the record's investigation, used to tell
        the record's own sheet from another sounding's.
    parameters : VelocityParameters
        The parameters for judging a velocity column.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        The rows of the column report (``COLUMN_REPORT_COLUMNS``): one for
        each velocity column that holds a value, and one for each file that
        could not be read. Each column's row carries the comment its file
        gives about its test (``source_note``), if it gives one. Then the readings of the accepted profiles
        (``MEASUREMENT_COLUMNS``). Files are taken in the order of their
        names.
    """
    record_id = int(record_dir.name)
    report: list[dict[str, Any]] = []
    measurements: list[dict[str, Any]] = []
    for path in sorted(record_dir.iterdir()):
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
            velocities = [reading.velocity_m_per_s for reading in column.readings]
            report.append(
                row
                | {
                    "sheet_name": sheet_name,
                    "column_number": column.column_index + 1,
                    "header_row": column.header_row + 1,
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
                    "decision": "accepted" if reason is None else "rejected",
                    "reason": reason,
                    "sounding_match": match,
                }
            )
            if reason is not None:
                continue
            measurements.extend(
                {
                    "nzgd_id": record_id,
                    "file_name": path.name,
                    "sheet_name": sheet_name,
                    "column_number": column.column_index + 1,
                    "header_row": column.header_row + 1,
                    "wave_type": column.wave_type,
                    "top_depth_m": reading.top_depth_m,
                    "bottom_depth_m": reading.bottom_depth_m,
                    "depth_m": reading.depth_m,
                    "velocity_m_per_s": reading.velocity_m_per_s,
                    "lower_bound_m_per_s": reading.lower_bound_m_per_s,
                    "upper_bound_m_per_s": reading.upper_bound_m_per_s,
                }
                for reading in column.readings
            )
    return report, measurements


def _profiles_of(
    task: tuple[Path, str | None], parameters: VelocityParameters
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run :func:`record_profiles` for one task of a worker process.

    Parameters
    ----------
    task : tuple[Path, str or None]
        A record's folder and the name of its investigation.
    parameters : VelocityParameters
        The parameters for judging a velocity column.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        What :func:`record_profiles` returns for the record.
    """
    record_dir, investigation_id = task
    return record_profiles(record_dir, investigation_id, parameters)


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
    records, and crosshole tests are filed as boreholes.

    Parameters
    ----------
    index_path : Path
        The record index, a CSV file with the column ``nzgd_id`` and,
        optionally, ``InvestigationId``.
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
    index = pd.read_csv(index_path, low_memory=False)
    records = index.sort_values("nzgd_id")
    names = records.get("InvestigationId", pd.Series(pd.NA, index=records.index))
    tasks = [
        (source_dir / str(record_id), None if pd.isna(name) else str(name))
        for record_id, name in zip(records["nzgd_id"], names, strict=True)
        if (source_dir / str(record_id)).is_dir()
    ]

    report: list[dict[str, Any]] = []
    measurements: list[dict[str, Any]] = []
    with multiprocessing.Pool(processes=workers or os.cpu_count()) as pool:
        results = pool.imap(
            functools.partial(_profiles_of, parameters=parameters),
            tasks,
            chunksize=_RECORDS_PER_TASK,
        )
        for record_report, record_measurements in tqdm(results, total=len(tasks)):
            report.extend(record_report)
            measurements.extend(record_measurements)

    report_frame = pd.DataFrame(report, columns=pd.Index(COLUMN_REPORT_COLUMNS))
    report_frame[_WHOLE_NUMBER_COLUMNS] = report_frame[_WHOLE_NUMBER_COLUMNS].astype(
        "Int64"
    )
    measurement_frame = pd.DataFrame(
        measurements, columns=pd.Index(MEASUREMENT_COLUMNS)
    )
    for path, frame in (
        (columns_path, report_frame),
        (measurements_path, measurement_frame),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(path, index=False)
