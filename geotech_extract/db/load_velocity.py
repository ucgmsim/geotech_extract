"""Load the extracted velocity profiles into a database."""

import sqlite3
from pathlib import Path

import pandas as pd

_PROFILE_KEY = ["nzgd_id", "file_name", "sheet_name", "column_number"]
_MEASUREMENT_VALUES = [
    "top_depth_m",
    "bottom_depth_m",
    "depth_m",
    "velocity_m_per_s",
    "lower_bound_m_per_s",
    "upper_bound_m_per_s",
]


def _without_missing(frame: pd.DataFrame) -> list[tuple]:
    """Return the rows of a frame with None for every missing value.

    Parameters
    ----------
    frame : pd.DataFrame
        The values to hand to the database.

    Returns
    -------
    list[tuple]
        One tuple per row, holding plain Python values.
    """
    plain = frame.astype(object).where(frame.notna(), None)
    return list(plain.itertuples(index=False, name=None))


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
    """
    index = pd.read_csv(index_path, usecols=["nzgd_id"])
    # The exact reader, so that a velocity is stored as the source gives it.
    report = pd.read_csv(columns_path, float_precision="round_trip")
    profiles = report[
        (report["decision"] == "accepted") & report["nzgd_id"].isin(index["nzgd_id"])
    ].copy()
    profiles["velocity_id"] = range(1, len(profiles) + 1)
    measurements = pd.read_csv(measurements_path, float_precision="round_trip")
    # A text file has no sheet name, and a missing value never matches itself.
    for frame in (profiles, measurements):
        frame["sheet_name"] = frame["sheet_name"].fillna("")
    measurements = measurements.merge(
        profiles[[*_PROFILE_KEY, "velocity_id"]], on=_PROFILE_KEY, how="inner"
    )
    profiles["sheet_name"] = profiles["sheet_name"].replace("", None)

    with sqlite3.connect(db_path) as db:
        db.execute("DELETE FROM velocitymeasurements")
        db.execute("DELETE FROM velocityprofile")
        db.executemany(
            "INSERT INTO velocityprofile (velocity_id, nzgd_id, wave_type, "
            "depth_kind, sounding_match, source_file, source_sheet, source_column) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            _without_missing(
                profiles[
                    [
                        "velocity_id",
                        "nzgd_id",
                        "wave_type",
                        "depth_kind",
                        "sounding_match",
                        "file_name",
                        "sheet_name",
                        "header",
                    ]
                ]
            ),
        )
        db.executemany(
            "INSERT INTO velocitymeasurements (velocity_id, top_depth_m, "
            "bottom_depth_m, depth_m, velocity_m_per_s, lower_bound_m_per_s, "
            "upper_bound_m_per_s) VALUES (?, ?, ?, ?, ?, ?, ?)",
            _without_missing(measurements[["velocity_id", *_MEASUREMENT_VALUES]]),
        )
    db.close()
