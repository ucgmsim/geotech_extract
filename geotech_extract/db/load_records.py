"""Serialize NZGD record metadata from the index into the database.

Model values (Vs30, groundwater) come straight from the regenerated NZGD
index, which samples the GeoTIFFs at build time (nzgd/metadata/rasters.py).
"""

import re
import sqlite3
from pathlib import Path

import pandas as pd
from tqdm import tqdm


def _day(timestamp: object) -> str | None:
    """Take the day from a date that may carry a time of day.

    Parameters
    ----------
    timestamp : object
        A date as the index gives it, such as ``2010-11-19T12:00:00+12:00``,
        or nothing.

    Returns
    -------
    str or None
        Its first ten characters if they are a date (``2010-11-19``), else
        None.
    """
    day = str(timestamp)[:10]
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None


def serialize_record_metadata(
    metadata_df: pd.DataFrame, spt_ids: set, cpt_ids: set, conn: sqlite3.Connection
) -> None:
    """Insert or replace nzgdrecord rows from index metadata.

    Parameters
    ----------
    metadata_df : pd.DataFrame
        Rows of the NZGD index (nzgd_id, Latitude, Longitude, model columns,
        InvestigationId, CreatedOn, LastModifiedOn, region/district/city/suburb,
        and EndDate if the index has it).
    spt_ids : set
        nzgd_id values that correspond to SPT records (type_id 2).
    cpt_ids : set
        nzgd_id values that correspond to CPT records (type_id 1).
    conn : sqlite3.Connection
        Open database connection (modified in place).
    """
    cursor = conn.cursor()

    location_categories = ["region", "district", "city", "suburb"]
    location_id_maps = {}
    for category in location_categories:
        cursor.execute(f"SELECT id, value FROM {category}")
        location_id_maps[category] = {name: id_ for id_, name in cursor.fetchall()}

    for category in location_categories:
        metadata_df[f"{category}_id"] = metadata_df[category].map(
            location_id_maps[category],
        )

    # pandas NaN must reach sqlite as NULL, not a REAL NaN. Convert the whole
    # frame to object with None in place of every NaN before inserting.
    metadata_df = metadata_df.astype(object).where(pd.notna(metadata_df), None)

    for _, row in tqdm(metadata_df.iterrows(), total=metadata_df.shape[0]):
        if row["nzgd_id"] in cpt_ids:
            type_id = 1
        elif row["nzgd_id"] in spt_ids:
            type_id = 2
        else:
            raise ValueError(
                f"nzgd_id {row['nzgd_id']} is not in either cpt_ids or spt_ids"
            )

        cursor.execute(
            """
            INSERT OR REPLACE INTO nzgdrecord (
                nzgd_id, type_id, latitude, longitude,
                model_vs30_foster_2019_m_per_s, model_vs30_stddev_foster_2019_ln,
                model_gwl_westerhoff_2018_m, model_gwl_nlm_2025_m,
                model_gwl_nlm_2025_stddev_m, original_investigation_name,
                record_created_on, record_last_modified_on,
                investigation_end_date,
                region_id, district_id, city_id, suburb_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(row["nzgd_id"]),
                type_id,
                row["Latitude"],
                row["Longitude"],
                row["model_vs30_foster_2019_m_per_s"],
                row["model_vs30_stddev_foster_2019_ln"],
                row["model_gwl_westerhoff_2018_m"],
                row["model_gwl_nlm_2025_m"],
                row["model_gwl_nlm_2025_stddev_m"],
                row["InvestigationId"],
                row["CreatedOn"],
                row["LastModifiedOn"],
                _day(row.get("EndDate")),
                row["region_id"],
                row["district_id"],
                row["city_id"],
                row["suburb_id"],
            ),
        )


def load_records(db_path: Path, index_path: Path) -> None:
    """Write a record row for every record that has a report or a profile.

    A record has a row if it has a CPT report, an SPT report or a velocity
    profile. A record that has only a velocity profile takes its type from
    the index: the CPT type if the index gives it the type ``SCP`` (a
    seismic CPT) or gives no types, and the borehole type otherwise (a
    crosshole test is filed as a borehole).

    Parameters
    ----------
    db_path : Path
        The database to load into. Its CPT and SPT reports and its velocity
        profiles must already be loaded.
    index_path : Path
        The record index, which holds each record's location, model values
        and dates.
    """
    with sqlite3.connect(db_path) as db:
        sptreport_df = pd.read_sql_query("SELECT * FROM sptreport", db)
        cpt_report_df = pd.read_sql_query("SELECT * FROM cptreport", db)
        velocity_df = pd.read_sql_query("SELECT nzgd_id FROM velocityprofile", db)

    spt_ids = set(sptreport_df["nzgd_id"].unique().tolist())
    cpt_ids = set(cpt_report_df["nzgd_id"].unique().tolist())
    only_a_profile = set(velocity_df["nzgd_id"].unique().tolist()) - spt_ids - cpt_ids
    index_types = pd.read_csv(index_path, low_memory=False)
    if "Type" in index_types:
        cone_tests = set(index_types.loc[index_types["Type"] == "SCP", "nzgd_id"])
    else:
        cone_tests = only_a_profile
    cpt_ids |= only_a_profile & cone_tests
    spt_ids |= only_a_profile - cone_tests
    nzgd_ids_in_db = spt_ids.union(cpt_ids)

    metadata_df = pd.read_csv(index_path, low_memory=False)
    metadata_df = metadata_df[metadata_df["nzgd_id"].isin(nzgd_ids_in_db)]

    with sqlite3.connect(db_path) as db:
        serialize_record_metadata(metadata_df, spt_ids, cpt_ids, db)
