"""Script to serialize only CPT data into a SQLite database using existing cpt_id mapping and metadata summary."""

import sqlite3
from pathlib import Path

import natsort
import pandas as pd
from tqdm import tqdm

from geotech_extract import constants
from geotech_extract.db import cpt_ids


def source_note_of(trace: pd.DataFrame) -> str | None:
    """Give the note of where a trace is from.

    Parameters
    ----------
    trace : pd.DataFrame
        The rows of one trace, as the trace extraction wrote them.

    Returns
    -------
    str or None
        The note of a trace of an AGS file; None for a trace of a workbook
        or a text file, which has none, and for a trace of an earlier
        extraction, which did not write one.
    """
    if "source_note" not in trace.columns or trace.empty:
        return None
    return trace["source_note"].iloc[0] or None


def serialize_cpt_reports(
    extracted_cpt_dir: Path,
    cpt_id_df: pd.DataFrame,
    nzgd_index_with_metadata_from_coordinates: pd.DataFrame,
    conn: sqlite3.Connection,
):
    """Serialize only CPT data to the SQLite database.

    Parameters
    ----------
    extracted_cpt_path : list
        The path to the extracted CPT data files.
    cpt_id_df : pd.DataFrame
        DataFrame mapping (nzgd_id, investigation_number) to cpt_id.
    conn : sqlite3.Connection
        SQLite database connection.

    """
    cursor = conn.cursor()

    extracted_cpt_files = natsort.natsorted(list(extracted_cpt_dir.glob("*.parquet")))
    nzgd_ids_with_extractions = {int(cpt_file.stem) for cpt_file in extracted_cpt_files}

    for _, cpt_id_df_row in tqdm(cpt_id_df.iterrows(), total=len(cpt_id_df)):
        # Initialize variables to None
        termination_reason_id = None
        gwl_method_id = None
        assumed_gwl_method_id = None
        termination_reason_as_written = None
        max_depth = None
        min_depth = None
        has_cpt_data = 0
        did_explicit_unit_conversion = 0
        did_inferred_unit_conversion = 0
        source_note = None

        # Retrieve values from the cpt_id index file
        if pd.notna(cpt_id_df_row["termination_reason"]):
            termination_reason_id = constants.CPT_TERMINATION_REASON_TO_ID[
                cpt_id_df_row["termination_reason"]
            ]

        if pd.notna(cpt_id_df_row["gwl_method"]):
            gwl_method_id = constants.GROUND_WATER_LEVEL_METHOD_TO_ID[
                cpt_id_df_row["gwl_method"]
            ]

        # An assumed or estimated level has its own column and its own
        # method: it is never the groundwater level of the report.
        if pd.notna(cpt_id_df_row["assumed_gwl_method"]):
            assumed_gwl_method_id = constants.GROUND_WATER_LEVEL_METHOD_TO_ID[
                cpt_id_df_row["assumed_gwl_method"]
            ]

        if pd.notna(cpt_id_df_row["termination_reason_as_written"]):
            termination_reason_as_written = cpt_id_df_row[
                "termination_reason_as_written"
            ]

        _, source_file_name, source_sheet_name = cpt_id_df_row[
            "nzgd_id_AND_filename_AND_sheetname"
        ].split("_AND_")

        # Retrieve values from the extracted CPT data
        if cpt_id_df_row["nzgd_id"] in nzgd_ids_with_extractions:
            cpt_data_df = pd.read_parquet(
                extracted_cpt_dir / f"{cpt_id_df_row['nzgd_id']}.parquet",
            )

            cpt_data_df_for_sheet = cpt_data_df[
                (cpt_data_df["file_name"] == source_file_name)
                & (cpt_data_df["sheet_name"] == source_sheet_name)
            ]

            if len(cpt_data_df_for_sheet) > 0:
                max_depth = cpt_data_df_for_sheet["Depth"].max()
                min_depth = cpt_data_df_for_sheet["Depth"].min()
                has_cpt_data = 1
                source_note = source_note_of(cpt_data_df_for_sheet)

                explicit_unit_conversions = cpt_data_df_for_sheet[
                    "explicit_unit_conversions"
                ].unique()

                if (
                    len(explicit_unit_conversions) > 0
                    and len(explicit_unit_conversions[0]) > 0
                ):
                    did_explicit_unit_conversion = 1

                inferred_unit_conversions = cpt_data_df_for_sheet[
                    "inferred_unit_conversions"
                ].unique()

                if (
                    len(inferred_unit_conversions) > 0
                    and len(inferred_unit_conversions[0]) > 0
                ):
                    did_inferred_unit_conversion = 1

        # Insert into cptreport
        cursor.execute(
            """
            INSERT OR REPLACE INTO cptreport (
                cpt_id, nzgd_id, max_depth_m, min_depth_m, extracted_gwl_m, gwl_method_id,
                tip_net_area_ratio, predrill_depth_m, termination_reason_id, has_cpt_data,
                did_explicit_unit_conversion, did_inferred_unit_conversion, source_file,
                source_note, assumed_gwl_m, assumed_gwl_method_id, collapse_depth_m,
                termination_reason_as_written
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cpt_id_df_row["cpt_id"],
                cpt_id_df_row["nzgd_id"],
                max_depth,
                min_depth,
                cpt_id_df_row["ground_water_level"],
                gwl_method_id,
                cpt_id_df_row["tip_net_area_ratio"],
                cpt_id_df_row["predrill_depth"],
                termination_reason_id,
                has_cpt_data,
                did_explicit_unit_conversion,
                did_inferred_unit_conversion,
                f"{source_file_name}_sheet_{source_sheet_name}",
                source_note,
                cpt_id_df_row["assumed_ground_water_level"],
                assumed_gwl_method_id,
                cpt_id_df_row["collapse_depth"],
                termination_reason_as_written,
            ),
        )


def serialize_cpt_data_arrays(
    extracted_cpt_dir: Path,
    cpt_id_df: pd.DataFrame,
    conn: sqlite3.Connection,
):
    """Serialize the CPT data arrays to the SQLite database.

    Parameters
    ----------
    extracted_cpt_path : list
        The path to the extracted CPT data files.
    cpt_id_df : pd.DataFrame
        DataFrame mapping (nzgd_id, investigation_number) to cpt_id.
    conn : sqlite3.Connection
        SQLite database connection.

    """
    cursor = conn.cursor()

    extracted_cpt_files = natsort.natsorted(list(extracted_cpt_dir.glob("*.parquet")))
    nzgd_ids_with_extractions = {int(cpt_file.stem) for cpt_file in extracted_cpt_files}

    # Set the initial measurement_id to 1
    cpt_measurements_id = 1

    for _, cpt_id_df_row in tqdm(cpt_id_df.iterrows(), total=len(cpt_id_df)):
        _, source_file_name, source_sheet_name = cpt_id_df_row[
            "nzgd_id_AND_filename_AND_sheetname"
        ].split("_AND_")

        # Retrieve values from the extracted CPT data
        if cpt_id_df_row["nzgd_id"] in nzgd_ids_with_extractions:
            cpt_data_df = pd.read_parquet(
                extracted_cpt_dir / f"{cpt_id_df_row['nzgd_id']}.parquet",
            )

            cpt_data_df_for_sheet = cpt_data_df[
                (cpt_data_df["file_name"] == source_file_name)
                & (cpt_data_df["sheet_name"] == source_sheet_name)
            ]

            if len(cpt_data_df_for_sheet) > 0:
                # Insert CPT measurements
                for _, row in cpt_data_df_for_sheet.iterrows():
                    cursor.execute(
                        """
                        INSERT OR REPLACE INTO cptmeasurements (
                            measurement_id, cpt_id, depth_m, qc_MPa, fs_MPa, u2_MPa
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cpt_measurements_id,
                            cpt_id_df_row["cpt_id"],
                            row["Depth"],
                            row["qc"],
                            row["fs"],
                            row["u"],
                        ),
                    )
                    cpt_measurements_id += 1


def load_cpt(
    db_path: Path, index_path: Path, trace_dir: Path, supplemental_values_path: Path
) -> None:
    """Replace the CPT reports and measurements of a database with the extracted ones.

    Parameters
    ----------
    db_path : Path
        The database to load into. Its tables must already exist.
    index_path : Path
        The record index. A record that is not in it is not loaded.
    trace_dir : Path
        The folder of extracted CPT traces, one parquet file per record.
    supplemental_values_path : Path
        The CSV file of supplemental values chosen for each sheet of each
        source file.
    """
    cpt_id_and_single_values_df = cpt_ids.assign(trace_dir, supplemental_values_path)

    nzgd_index_with_metadata_from_coordinates = pd.read_csv(
        index_path,
    )

    # The metadata (including lat, lon) has been lost for nzgd_id = 187732.
    # Unknown how this happened. Perhaps NZGD removed it after the files were
    # downloaded. Only keep records for which we have metadata.
    cpt_id_and_single_values_df = cpt_id_and_single_values_df[
        cpt_id_and_single_values_df["nzgd_id"].isin(
            nzgd_index_with_metadata_from_coordinates["nzgd_id"]
        )
    ]

    extracted_cpt_dir = Path(
        trace_dir,
    )

    output_path = Path(
        db_path,
    )

    print("Clearing existing CPT tables...")
    with sqlite3.connect(output_path) as db:
        db.execute("DELETE FROM cptmeasurements")
        db.execute("DELETE FROM cptreport")

    print("Writing CPT supplemental values to database...")
    with sqlite3.connect(output_path) as db:
        serialize_cpt_reports(
            extracted_cpt_dir,
            cpt_id_and_single_values_df,
            nzgd_index_with_metadata_from_coordinates,
            db,
        )

    print("Writing CPT trace data arrays to database...")
    with sqlite3.connect(output_path) as db:
        serialize_cpt_data_arrays(
            extracted_cpt_dir,
            cpt_id_and_single_values_df,
            db,
        )
