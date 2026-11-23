"""Extract the velocity profiles of every CPT record that has source files."""

import functools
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
from geotech_extract.velocity.profiles import VelocityColumn, velocity_columns

COLUMN_REPORT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "header",
    "wave_type",
    "depth_kind",
    "depth_headers",
    "values",
    "out_of_bounds",
    "readings",
    "median_spacing_m",
    "min_velocity_m_per_s",
    "max_velocity_m_per_s",
    "decision",
    "reason",
    "sounding_match",
)
"""The columns of the report of velocity columns, in order."""

MEASUREMENT_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "column_number",
    "wave_type",
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
)
"""The columns of the file of readings of the accepted profiles, in order."""

_CPT_RECORD_TYPE = "SCP"
_RECORDS_PER_TASK = 20


def _name_tokens(name: str) -> list[str]:
    """Reduce a name to its runs of letters and its numbers.

    Parameters
    ----------
    name : str
        The name of a sheet or of an investigation.

    Returns
    -------
    list[str]
        The runs of letters, in lower case, and the runs of digits, without
        leading zeros, in the order they occur.
    """
    tokens = re.findall(r"[a-z]+|\d+", name.lower())
    return [str(int(token)) if token.isdigit() else token for token in tokens]


def same_sounding(sheet_name: str, investigation_id: str) -> bool:
    """Say whether a sheet's name and an investigation's name agree.

    Both names are reduced to their runs of letters and their numbers, so
    that ``SCPT-01`` and ``sCPT1`` are the same while ``SCPT-1`` and
    ``SCPT-10`` are not.

    Parameters
    ----------
    sheet_name : str
        The name of a sheet of a workbook.
    investigation_id : str
        The name the index gives the record's investigation.

    Returns
    -------
    bool
        True if one name's letters and numbers occur, in order and unbroken,
        within the other's. False if either name has neither.
    """
    shorter, longer = sorted(
        (_name_tokens(sheet_name), _name_tokens(investigation_id)), key=len
    )
    if not shorter:
        return False
    return any(
        longer[start : start + len(shorter)] == shorter
        for start in range(len(longer) - len(shorter) + 1)
    )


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
        match (or None). A profile whose wave has accepted columns on one
        sheet only is ``only``. Where several sheets have one, the sheet
        whose name agrees with the investigation's is ``matched`` and the
        others are rejected as another sounding's; if none or several
        agree, all are ``unmatched``.
    """
    own_sheet: dict[str, str | None] = {}
    several: dict[str, bool] = {}
    for wave_type in ("S", "P"):
        names = list(
            dict.fromkeys(
                sheet_name
                for sheet_name, column in found
                if column.accepted and column.wave_type == wave_type
            )
        )
        agreeing = [
            name
            for name in names
            if investigation_id and same_sounding(name, investigation_id)
        ]
        several[wave_type] = len(names) > 1
        own_sheet[wave_type] = agreeing[0] if len(agreeing) == 1 else None

    outcomes: list[tuple[str | None, str | None]] = []
    for sheet_name, column in found:
        own = own_sheet[column.wave_type]
        if not column.accepted:
            outcomes.append((column.rejection_reason, None))
        elif not several[column.wave_type]:
            outcomes.append((None, "only"))
        elif own is None:
            outcomes.append((None, "unmatched"))
        elif sheet_name == own:
            outcomes.append((None, "matched"))
        else:
            outcomes.append(("another sounding's sheet", None))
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
        The name the index gives the record's investigation, used to pick
        the record's own sheet from a workbook that has one per sounding.
    parameters : VelocityParameters
        The parameters for judging a velocity column.

    Returns
    -------
    tuple[list[dict[str, Any]], list[dict[str, Any]]]
        The rows of the column report (``COLUMN_REPORT_COLUMNS``): one for
        each velocity column that holds a value, and one for each file that
        could not be read. Then the readings of the accepted profiles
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
                    "header": column.header,
                    "wave_type": column.wave_type,
                    "depth_kind": column.depth_kind,
                    "depth_headers": " ; ".join(column.depth_headers),
                    "values": column.values,
                    "out_of_bounds": column.out_of_bounds,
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
    """Extract the measured velocity profiles of every CPT record.

    The CPT records are those the index gives the type ``SCP``. The
    spreadsheets and text files of each one that has a folder in
    ``source_dir`` are searched for shear and pressure wave velocity
    columns.

    Parameters
    ----------
    index_path : Path
        The record index, a CSV file with the columns ``nzgd_id`` and
        ``Type`` and, optionally, ``InvestigationId``.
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
    records = index[index["Type"] == _CPT_RECORD_TYPE].sort_values("nzgd_id")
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

    for path, rows, columns in (
        (columns_path, report, COLUMN_REPORT_COLUMNS),
        (measurements_path, measurements, MEASUREMENT_COLUMNS),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=pd.Index(columns)).to_csv(path, index=False)
