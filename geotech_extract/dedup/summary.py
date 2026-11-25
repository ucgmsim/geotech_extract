"""Create the metadata summary CSV from the *deduplicated* UC NZGD SQLite DB and the NZGD index file.

Reads the deduped DB so the summary reflects dedup/consolidation: cross-record
duplicates have been merged and degenerate reports removed. For an nzgd_id with
several reports, metadata from each is combined into a single row (the first
valid value found is used). The values beside a CPT trace (groundwater level,
assumed level, collapse depth, area ratio, predrill depth, termination reason)
are not taken from the first report that holds one: they are chosen among the
reports of the record as their reader chooses among the files of a record
(``supplemental_choice.choose_among``), each with its method or its words.
A database built before those values were read by their labels is refused
(``supplemental_choice.refuse_earlier_version``): its kinds of level are not
those by which the values are chosen.

A cross-record merge leaves the merged nzgd_id as a *tombstone* in ``nzgdrecord``
(``merged_into_nzgd_id`` set, no cptreport/sptreport rows). That nzgd_id is still in
the NZGD index, so it is added back below as a trace-less row; a ``merged_into_nzgd_id``
column then points it at the canonical it was consolidated into (merge chains resolved
to the terminal canonical). This keeps every nzgd_id discoverable while ensuring each
physical sounding is represented once — under its canonical — rather than double-listed.

Many columns are renamed from the SQLite DB and the NZGD index file so they match and
can be concatenated.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
from natsort import natsort_keygen

from geotech_extract.dedup import supplemental_choice
from geotech_extract.dedup.velocity import has_velocity_tables

if TYPE_CHECKING:
    from pandas import DataFrame

try:
    from tqdm import tqdm
except ImportError:
    # Fallback if tqdm is not available
    def tqdm(
        iterable: Any, desc: str | None = None, total: int | None = None
    ) -> Iterator[Any]:
        """Fallback progress bar when tqdm is not available."""
        if desc:
            print(f"{desc}...")
        return iter(iterable)


def fill_reference_row_per_nzgd_id(
    df: "DataFrame", name: str = "DataFrame"
) -> "DataFrame":
    """
    For each nzgd_id, find the row with the most filled columns (reference row)
    and fill missing values from other rows with the same nzgd_id.

    Parameters
    ----------
    df : DataFrame
        The input DataFrame to process.
    name : str
        Name of the DataFrame for progress reporting.

    Returns
    -------
    DataFrame
        A DataFrame with one row per nzgd_id.
    """
    if df.empty or "nzgd_id" not in df.columns:
        return df

    # Make a copy to avoid modifying the original DataFrame
    df = df.copy()

    # Get unique nzgd_ids for progress tracking
    unique_nzgd_ids = df["nzgd_id"].unique()
    total_groups = len(unique_nzgd_ids)

    print(f"Processing {name}: {total_groups} unique nzgd_ids from {len(df)} rows...")

    result_rows = []
    filled_count = 0

    # Iterate groups via groupby (avoids re-filtering the whole frame per id, which is
    # O(n^2)); groupby(sort=False) preserves first-appearance and within-group order.
    for _nzgd_id, group_df in tqdm(
        df.groupby("nzgd_id", sort=False),
        desc=f"  Processing {name}",
        total=total_groups,
    ):
        if group_df.empty:
            continue

        # Find the row with the most non-null values (reference row)
        non_null_counts = group_df.notna().sum(axis=1)
        reference_idx = non_null_counts.idxmax()
        reference_row = group_df.loc[reference_idx].copy()

        # Fill missing values in reference row from other rows
        for col in group_df.columns:
            if pd.isna(reference_row[col]):
                # Find non-null values in this column from other rows
                other_values = group_df.loc[
                    group_df.index != reference_idx, col
                ].dropna()
                if not other_values.empty:
                    # Use the first non-null value found
                    reference_row[col] = other_values.iloc[0]
                    filled_count += 1

        result_rows.append(reference_row)

    print(f"  Completed: {len(result_rows)} rows created, {filled_count} values filled")
    print(f"  Original rows: {len(df)}, Final rows: {len(result_rows)}")

    if result_rows:
        return pd.DataFrame(result_rows)
    else:
        return df.iloc[0:0].copy()  # Return empty DataFrame with same structure


# For each column of a CPT report that holds a value beside the trace, the
# column of the summary that holds it: a method and a reason by name.
_SUMMARY_COLUMN_OF = {
    "extracted_gwl_m": "extracted_gwl_m",
    "gwl_method_id": "gwl_method",
    "assumed_gwl_m": "assumed_gwl_m",
    "assumed_gwl_method_id": "assumed_gwl_method",
    "collapse_depth_m": "collapse_depth_m",
    "tip_net_area_ratio": "tip_net_area_ratio",
    "predrill_depth_m": "predrill_depth_m",
    "termination_reason_id": "termination_reason",
    "termination_reason_as_written": "termination_reason_as_written",
}


def give_each_record_its_chosen_values(df: "DataFrame") -> "DataFrame":
    """Give every CPT report of a record the values chosen for the record.

    Parameters
    ----------
    df : DataFrame
        The CPT reports of the deduplicated database, one row each, with the
        columns of ``_SUMMARY_COLUMN_OF``, ``cpt_id``, ``nzgd_id`` and
        ``has_cpt_data``.

    Returns
    -------
    DataFrame
        The reports, with each value beside the trace of a record that has
        several reports set, in all of them, to the value
        ``supplemental_choice.choose_among`` chooses among them: a level
        with its method, a reason with its words. The row that later
        stands for the record then holds the record's values, whichever
        report it is.
    """
    df = df.copy()
    present = {
        column: summary_column
        for column, summary_column in _SUMMARY_COLUMN_OF.items()
        if summary_column in df.columns
    }
    # The frame holds the names themselves where a report holds a number.
    kinds = {
        name: name
        for column in ("gwl_method", "assumed_gwl_method", "termination_reason")
        if column in df.columns
        for name in df[column].dropna().unique()
    }
    names = supplemental_choice.Names(kinds, kinds)
    several = df["nzgd_id"].duplicated(keep=False)
    for _nzgd_id, group in df[several].sort_values("cpt_id").groupby("nzgd_id"):
        reports = [
            {
                "_id": row["cpt_id"],
                "has_cpt_data": row["has_cpt_data"],
                **{
                    column: None
                    if pd.isna(row[summary_column])
                    else row[summary_column]
                    for column, summary_column in present.items()
                },
            }
            for _, row in group.iterrows()
        ]
        for choice in supplemental_choice.choose_among(reports, names).values():
            for column, value in choice.values.items():
                df.loc[group.index, present[column]] = value
    return df


def write_metadata_summary(
    deduped_db_path: Path, index_path: Path, output_path: Path
) -> None:
    """Write one row of metadata per record to a CSV file.

    Every record of the index gets a row: records with reports in the deduped
    database carry the metadata of those reports, and the rest carry their
    index columns only.

    Parameters
    ----------
    deduped_db_path : Path
        The deduplicated database to summarise.
    index_path : Path
        The record index.
    output_path : Path
        The CSV file to write. Its folder must exist.

    Raises
    ------
    FileNotFoundError
        If the deduplicated database does not exist.
    supplemental_choice.EarlierDatabaseError
        If the deduplicated database was built by an earlier version of gex
        (``supplemental_choice.refuse_earlier_version``). Nothing is written.
    """
    if not deduped_db_path.exists():
        raise FileNotFoundError(
            f"Deduped DB not found: {deduped_db_path}. Run deduplicate.py first."
        )
    supplemental_choice.refuse_earlier_version(deduped_db_path, deduplicated=True)

    nzgd_index_df = pd.read_csv(index_path, low_memory=False)
    nzgd_index_df = nzgd_index_df.rename(
        columns={
            "State": "availability_status",
            "InvestigationId": "original_investigation_name",
            "Latitude": "latitude",
            "Longitude": "longitude",
            "CreatedOn": "record_created_on",
            "LastModifiedOn": "record_last_modified_on",
        }
    )

    print("Loading data from database...")
    with sqlite3.connect(deduped_db_path) as db:
        print("  Loading cptreport data...")
        cpt_report_count = db.execute("SELECT COUNT(*) FROM cptreport").fetchone()[0]
        print(f"    Loaded {cpt_report_count} CPT reports")

        print("  Loading CPT metadata summary...")
        cpt_metadata_summary_df = pd.read_sql_query(
            """
        SELECT
            cr.cpt_id,
            cr.nzgd_id,
            cr.max_depth_m,
            cr.min_depth_m,
            cr.extracted_gwl_m,
            gwl.value AS gwl_method,
            cr.assumed_gwl_m,
            cr.collapse_depth_m,
            cr.termination_reason_as_written,
            agwl.value AS assumed_gwl_method,
            cr.tip_net_area_ratio,
            cr.predrill_depth_m,
            cr.source_file,
            nz.latitude,
            nz.longitude,
            nz.model_vs30_foster_2019_m_per_s,
            nz.model_vs30_stddev_foster_2019_ln,
            nz.model_gwl_westerhoff_2018_m,
            nz.model_gwl_nlm_2025_m,
            nz.model_gwl_nlm_2025_stddev_m,
            nz.original_investigation_name,
            nz.record_created_on,
            nz.record_last_modified_on,
            r.value AS region_name,
            d.value AS district_name,
            c.value AS city_name,
            s.value AS suburb_name,
            t.value AS type,
            tr.value AS termination_reason,
            cr.has_cpt_data
        FROM cptreport cr
        LEFT JOIN nzgdrecord nz ON cr.nzgd_id = nz.nzgd_id
        LEFT JOIN type t ON nz.type_id = t.id
        LEFT JOIN region r ON nz.region_id = r.id
        LEFT JOIN district d ON nz.district_id = d.id
        LEFT JOIN city c ON nz.city_id = c.id
        LEFT JOIN suburb s ON nz.suburb_id = s.id
        LEFT JOIN terminationreason tr ON cr.termination_reason_id = tr.id
        LEFT JOIN cptgroundwaterlevelmethod gwl ON cr.gwl_method_id = gwl.id
        LEFT JOIN cptgroundwaterlevelmethod agwl
            ON cr.assumed_gwl_method_id = agwl.id
        """,
            db,
        )
        print(f"    Loaded {len(cpt_metadata_summary_df)} CPT metadata rows")
        cpt_metadata_summary_df = give_each_record_its_chosen_values(
            cpt_metadata_summary_df
        )

        print("  Loading SPT metadata summary...")
        spt_metadata_summary_df = pd.read_sql_query(
            """
        SELECT
            sr.*,
            nz.latitude,
            nz.longitude,
            nz.model_vs30_foster_2019_m_per_s,
            nz.model_vs30_stddev_foster_2019_ln,
            nz.model_gwl_westerhoff_2018_m,
            nz.model_gwl_nlm_2025_m,
            nz.model_gwl_nlm_2025_stddev_m,
            nz.original_investigation_name,
            nz.record_created_on,
            nz.record_last_modified_on,
            r.value AS region_name,
            d.value AS district_name,
            c.value AS city_name,
            s.value AS suburb_name,
            t.value AS type
        FROM sptreport sr
        LEFT JOIN nzgdrecord nz ON sr.nzgd_id = nz.nzgd_id
        LEFT JOIN type t ON nz.type_id = t.id
        LEFT JOIN region r ON nz.region_id = r.id
        LEFT JOIN district d ON nz.district_id = d.id
        LEFT JOIN city c ON nz.city_id = c.id
        LEFT JOIN suburb s ON nz.suburb_id = s.id
        """,
            db,
        )
        spt_metadata_summary_df["has_extracted_spt_trace"] = 1
        print(f"    Loaded {len(spt_metadata_summary_df)} SPT metadata rows")

        print("  Loading merge tombstones...")
        merged_into_df = pd.read_sql_query(
            "SELECT nzgd_id, merged_into_nzgd_id FROM nzgdrecord "
            "WHERE merged_into_nzgd_id IS NOT NULL",
            db,
        )
        print(f"    Loaded {len(merged_into_df)} merged-away nzgd_ids")

        velocity_counts_df = pd.DataFrame(
            columns=pd.Index(["nzgd_id", "wave_type", "n"])
        )
        if has_velocity_tables(db):
            velocity_counts_df = pd.read_sql_query(
                "SELECT nzgd_id, wave_type, COUNT(*) AS n FROM velocityprofile "
                "GROUP BY nzgd_id, wave_type",
                db,
            )
    print("Data loading complete.\n")

    # Process both DataFrames
    print("\n" + "=" * 60)
    print("Processing DataFrames to fill reference rows")
    print("=" * 60)
    cpt_metadata_summary_df_filled = fill_reference_row_per_nzgd_id(
        cpt_metadata_summary_df, name="CPT metadata"
    )
    print()
    spt_metadata_summary_df_filled = fill_reference_row_per_nzgd_id(
        spt_metadata_summary_df, name="SPT metadata"
    )
    print("\n" + "=" * 60)
    print("Processing complete!")
    print("=" * 60)
    print(f"CPT summary: {len(cpt_metadata_summary_df_filled)} rows")
    print(f"SPT summary: {len(spt_metadata_summary_df_filled)} rows")
    print()

    metadata_summary_from_db_df = pd.concat(
        [cpt_metadata_summary_df_filled, spt_metadata_summary_df_filled],
        ignore_index=True,
    )
    # Remove the simple `type` column (CPT or BH) that comes from nzgdrecord in the SQLite database so that the
    # more detailed "Type" and "TypeDisplay" columns can be used from the NZGD index file.
    metadata_summary_from_db_df = metadata_summary_from_db_df.drop(columns=["type"])

    metadata_summary_from_db_df = metadata_summary_from_db_df.drop(
        columns=["cpt_id", "spt_id"]
    )

    metadata_summary_from_db_df = metadata_summary_from_db_df.rename(
        columns={
            "tip_net_area_ratio": "cpt_tip_net_area_ratio",
            "predrill_depth_m": "cpt_predrill_depth_m",
            "termination_reason": "cpt_termination_reason",
            "termination_reason_as_written": "cpt_termination_reason_as_written",
            "assumed_gwl_m": "cpt_assumed_gwl_m",
            "assumed_gwl_method": "cpt_assumed_gwl_method",
            "collapse_depth_m": "cpt_collapse_depth_m",
            "efficiency": "spt_efficiency",
            "region_name": "region",
            "district_name": "district",
            "city_name": "city",
            "suburb_name": "suburb",
        }
    )

    # Create a copy with only nzgd_id and columns not in metadata_summary_from_db_df
    db_columns = set(metadata_summary_from_db_df.columns)
    # Preserve the order from the original DataFrame
    columns_not_in_db = [col for col in nzgd_index_df.columns if col not in db_columns]
    # Always include nzgd_id first, then other columns in their original order
    columns_to_select = ["nzgd_id"] + [
        col for col in columns_not_in_db if col != "nzgd_id"
    ]
    nzgd_metadata_additional_columns_df = nzgd_index_df[columns_to_select].copy()

    all_metadata_for_records_in_db_df = metadata_summary_from_db_df.merge(
        nzgd_metadata_additional_columns_df, on="nzgd_id", how="left"
    )

    nzgd_ids_in_db = set(all_metadata_for_records_in_db_df["nzgd_id"])
    nzgd_metadata_not_in_db_df = nzgd_index_df[
        ~nzgd_index_df["nzgd_id"].isin(nzgd_ids_in_db)
    ].copy()

    all_metadata_from_db_and_index = pd.concat(
        [all_metadata_for_records_in_db_df, nzgd_metadata_not_in_db_df],
        ignore_index=True,
    )

    all_metadata_from_db_and_index = all_metadata_from_db_and_index.sort_values(
        by="nzgd_id", key=natsort_keygen()
    )

    all_metadata_from_db_and_index = all_metadata_from_db_and_index.rename(
        columns={"has_cpt_data": "has_extracted_cpt_trace"}
    )

    # Mark cross-record merge tombstones with a pointer to the canonical they were
    # consolidated into, resolving merge chains (A->B->C) to the terminal canonical. These
    # rows were added back from the index above (they have no report rows in the deduped
    # DB), so the pointer prevents a merged-away sounding from being mistaken for an
    # independent un-extracted record.
    direct_merge = dict(
        zip(merged_into_df["nzgd_id"], merged_into_df["merged_into_nzgd_id"])
    )

    def resolve_terminal_canonical(nzgd_id: int) -> int:
        """Follow merged_into_nzgd_id pointers to the final (non-tombstone) canonical."""
        seen: set[int] = set()
        while nzgd_id in direct_merge and nzgd_id not in seen:
            seen.add(nzgd_id)
            nzgd_id = direct_merge[nzgd_id]
        return nzgd_id

    terminal_canonical_by_tombstone = {
        nzgd_id: resolve_terminal_canonical(nzgd_id) for nzgd_id in direct_merge
    }
    all_metadata_from_db_and_index["merged_into_nzgd_id"] = (
        all_metadata_from_db_and_index["nzgd_id"]
        .map(terminal_canonical_by_tombstone)
        .astype("Int64")
    )
    print(
        f"Marked {all_metadata_from_db_and_index['merged_into_nzgd_id'].notna().sum()} "
        "merged-away nzgd_ids with a pointer to their canonical."
    )

    # How many measured shear and pressure wave velocity profiles each record has.
    for wave_type, column in (("S", "vs_profile_count"), ("P", "vp_profile_count")):
        counts = velocity_counts_df[velocity_counts_df["wave_type"] == wave_type]
        all_metadata_from_db_and_index[column] = (
            all_metadata_from_db_and_index["nzgd_id"]
            .map(counts.set_index("nzgd_id")["n"])
            .fillna(0)
            .astype(int)
        )

    all_metadata_from_db_and_index.to_csv(output_path, index=False)

    print("Metadata summary saved to:")
    print(output_path)
    print()

    print("Processing complete!")
    print("=" * 60)
    print(f"Metadata summary: {len(all_metadata_from_db_and_index)} rows")
    print()
