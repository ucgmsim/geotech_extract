"""Load the extracted velocity profiles into a database."""

import sqlite3
from pathlib import Path

import pandas as pd

# What identifies a profile in both files the extraction writes.
_PROFILE_KEY = ["nzgd_id", "file_name", "sheet_name", "column_number", "header_row"]
_MEASUREMENT_VALUES = [
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
]


def _read_as_text(path: Path) -> pd.DataFrame:
    """Read a CSV file with every cell as the text it holds.

    Nothing is guessed: a sheet named ``01``, ``NA`` or ``True`` stays that
    name, and an empty cell is the empty string.

    Parameters
    ----------
    path : Path
        The CSV file.

    Returns
    -------
    pd.DataFrame
        Its rows, every value a string.
    """
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _number(text: str) -> float | None:
    """Read a number exactly as it is written.

    Parameters
    ----------
    text : str
        A cell of a CSV file.

    Returns
    -------
    float or None
        The number, or None for an empty cell.
    """
    return float(text) if text else None


def load_velocity(
    db_path: Path, index_path: Path, columns_path: Path, measurements_path: Path
) -> None:
    """Replace the velocity profiles of a database with the extracted ones.

    Parameters
    ----------
    db_path : Path
        The database to load into. Its tables must already exist.
    index_path : Path
        The record index. A profile of a record that is not in it is not
        loaded.
    columns_path : Path
        The report of velocity columns that the extraction wrote. Each row
        whose decision is ``accepted`` becomes a profile; profiles are
        numbered in the order of the report.
    measurements_path : Path
        The readings of the accepted profiles that the extraction wrote.

    Raises
    ------
    ValueError
        If the readings found for a profile are not as many as its report
        row counts, as when the two files are not from the same run.
    """
    # Written out as whole numbers, however the index's column happens to read.
    index_ids = pd.read_csv(index_path, usecols=["nzgd_id"])["nzgd_id"].dropna()
    indexed = {str(int(record_id)) for record_id in index_ids}
    report = _read_as_text(columns_path)
    profiles = report[
        (report["decision"] == "accepted") & report["nzgd_id"].isin(indexed)
    ].copy()
    profiles["velocity_id"] = range(1, len(profiles) + 1)
    measurements = _read_as_text(measurements_path).merge(
        profiles[[*_PROFILE_KEY, "velocity_id"]],
        on=_PROFILE_KEY,
        how="inner",
        validate="many_to_one",
    )

    # Every profile must have all the readings its report row counts: a
    # profile loaded without them would look like data and hold none.
    found = measurements["velocity_id"].value_counts()
    for row in profiles.itertuples(index=False):
        if int(found.get(row.velocity_id, 0)) != int(row.readings):
            raise ValueError(
                f"{row.file_name} of record {row.nzgd_id}: "
                f"{found.get(row.velocity_id, 0)} readings were found for a profile "
                f"that the report of velocity columns gives {row.readings}"
            )

    profile_rows = [
        (
            row.velocity_id,
            int(row.nzgd_id),
            row.wave_type,
            row.depth_kind,
            row.sounding_match,
            row.file_name,
            row.sheet_name or None,  # a text file has no sheet
            row.header,
            # A report written before comments were read has no such column.
            getattr(row, "source_note", "") or None,
        )
        for row in profiles.itertuples(index=False)
    ]
    measurement_rows = [
        (velocity_id, *(_number(value) for value in values))
        for velocity_id, *values in measurements[
            ["velocity_id", *_MEASUREMENT_VALUES]
        ].itertuples(index=False, name=None)
    ]
    with sqlite3.connect(db_path) as db:
        db.execute("DELETE FROM velocitymeasurements")
        db.execute("DELETE FROM velocityprofile")
        db.executemany(
            "INSERT INTO velocityprofile (velocity_id, nzgd_id, wave_type, "
            "depth_kind, sounding_match, source_file, source_sheet, source_column, "
            "source_note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            profile_rows,
        )
        db.executemany(
            "INSERT INTO velocitymeasurements (velocity_id, top_depth_m, "
            "bottom_depth_m, depth_m, velocity_m_per_s, lower_bound_m_per_s, "
            "upper_bound_m_per_s) VALUES (?, ?, ?, ?, ?, ?, ?)",
            measurement_rows,
        )
    db.close()
