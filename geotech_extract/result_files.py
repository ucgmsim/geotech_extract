"""What the stages write in their files of results, where the build reads it.

A stage writes these words and these columns, and the build of the databases
reads them: both sides import them from here, so that each is stated once.
The module imports nothing, so that the loaders of the databases need not
load a stage to read what it wrote.

Where it sits in a run: the stages of ``gex extract`` write with these
names, and the loaders of ``gex build-db`` (in ``db/``) read with them.
``gex compare`` reads :data:`CHOSEN_RECORDS`, and with ``--no-values`` it
names a column of a CSV file only if the name is in ``CSV_COLUMNS``: a file
written without its header line would give a row of values as its header.

When you would change it: when a stage writes a new column in a CSV file of
the results: add it to ``CSV_COLUMNS``.

Be careful: a change to a word or a column here changes the result files
that the stages write, and what the build reads from them.
``tests/test_result_files.py`` pins the words, the order of the columns of
the findings, that the module imports nothing, and that ``CSV_COLUMNS`` is
the set of columns that the stages write.
"""

TRACE = "trace"
"""The outcome, in the CPT stage's report of sheets, of a sheet that gave a
trace."""
NO_TRACE = "no trace"
"""The outcome of a sheet that gave no trace."""
NOT_USED = "not used"
"""The outcome of an AGS file that was not read, because another file of the
record gave a trace."""

ACCEPTED = "accepted"
"""The decision, in the velocity stage's report of columns, on a velocity
column that is a profile of the record."""
REJECTED = "rejected"
"""The decision on one that is not."""

# In the table ``finding`` of the databases, these columns have other names
# (geotech_extract/db/findings.py makes the rows): ``nzgd_id`` is found as
# the ``record_id`` of the record; ``file_name`` is ``source_file``;
# ``sheet_name`` is ``source_sheet``; ``label`` is ``label_as_written``;
# ``written`` is ``value_as_written``; ``row`` is ``label_row``; ``column``
# is ``label_column``. ``quantity``, ``value``, ``kind`` and ``note`` keep
# their names; the words of ``quantity`` become those of the database
# (``QUANTITY_OF`` of db/findings.py: groundwater_level is "groundwater level").
FINDING_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "quantity",
    "value",
    "kind",
    "label",
    "written",
    "row",
    "column",
    "note",
)
"""The columns of the CPT stage's report of every finding of the
supplemental values, in order."""

CHOSEN_RECORDS = "chosen_records.json"
"""The file, in a folder of results, that says it holds the results of chosen
records only, and which records. It holds the keys ``records`` (NZGD's ids,
sorted), ``kinds``, ``workspace`` (its whole path), ``record_index_sha256``,
``package_version``, ``git_commit``, ``started_at`` and ``ended_at`` (null
until the extraction ended). ``gex compare`` reads it."""

DILATOMETER_FINDING_COLUMNS = (
    *FINDING_COLUMNS,
    "test_sheet_name",
    "test_name",
    "push",
)
"""The columns of the dilatometer stage's file of findings, in order: those of
the findings beside a CPT trace, and the sheet, name and push of the test a
finding is of, which are empty where the file does not say whose it is."""

CSV_COLUMNS = frozenset(
    {
        "a_kpa",
        "adopted",
        "adoption_basis",
        "AGS_file_name",
        "all_LOCA_ID",
        "assumed_ground_water_level",
        "assumed_groundwater_level",
        "assumed_groundwater_level_distinct",
        "assumed_groundwater_level_file",
        "assumed_groundwater_level_kind",
        "assumed_groundwater_level_written",
        "assumed_gwl_method",
        "b_kpa",
        "below_the_end",
        "bottom_depth_m",
        "c_kpa",
        "cells",
        "city",
        "collapse_depth",
        "collapse_depth_distinct",
        "collapse_depth_file",
        "collapse_depth_kind",
        "collapse_depth_written",
        "column",
        "column_number",
        "combination",
        "combination_listed",
        "cone_area_ratio",
        "cone_area_ratio_distinct",
        "cone_area_ratio_file",
        "cone_area_ratio_kind",
        "cone_area_ratio_written",
        "constrained_modulus_m_mpa",
        "CreatedOn",
        "decision",
        "deepest_label_m",
        "depth_column",
        "depth_factor",
        "depth_from_m",
        "depth_header",
        "depth_headers",
        "depth_kind",
        "depth_labels",
        "depth_m",
        "depth_to_m",
        "depth_unit_stated",
        "depths_negated",
        "dilatometer_modulus_ed",
        "dilatometer_modulus_ed_unit",
        "district",
        "Eastings",
        "effective_vertical_stress_kpa",
        "ElevationDatum",
        "ElevationDatumDisplay",
        "EndDate",
        "EpsgCode",
        "examples",
        "extracted_casing_diameter",
        "extracted_density_measurements",
        "extracted_diameter",
        "extracted_efficiency",
        "extracted_soil_measurements",
        "extracted_spt_measurements",
        "file",
        "file_name",
        "FinalDepth",
        "first_data_row",
        "found_LOCA_ID_match",
        "friction_angle_deg",
        "fs_column",
        "fs_factor",
        "fs_header",
        "fs_unit_stated",
        "ground_water_level",
        "GroundLevel",
        "groundwater_level",
        "groundwater_level_distinct",
        "groundwater_level_file",
        "groundwater_level_kind",
        "groundwater_level_written",
        "gwl_method",
        "has_multiple_LOCA_ID",
        "HasGroundImprovementConducted",
        "HasReportedIssues",
        "header",
        "header_row",
        "header_rows",
        "hole_depth_m",
        "horizontal_effective_stress_kpa",
        "horizontal_stress_index_kd",
        "ignored_below",
        "in_the_report",
        "increment_blows",
        "increment_penetrations_mm",
        "InvestigationId",
        "ISPT_MAIN_in_file",
        "ISPT_NVAL_in_file",
        "judged_conversions",
        "k0",
        "kind",
        "label",
        "LastModifiedOn",
        "Latitude",
        "layout",
        "left_out",
        "location",
        "LocationDescription",
        "log",
        "Longitude",
        "lower_bound_m_per_s",
        "main_drive_blows",
        "main_drive_penetration_mm",
        "matched_LOCA_ID",
        "material_index_id",
        "max_depth_m",
        "max_velocity_m_per_s",
        "median_spacing_m",
        "membrane_calibration_a_kpa",
        "membrane_calibration_b_kpa",
        "MethodOfGroundLevel",
        "MethodOfGroundLevelDisplay",
        "MethodOfLocation",
        "MethodOfLocationDisplay",
        "min_depth_m",
        "min_velocity_m_per_s",
        "model_gwl_nlm_2025_m",
        "model_gwl_nlm_2025_stddev_m",
        "model_gwl_westerhoff_2018_m",
        "model_vs30_foster_2019_m_per_s",
        "model_vs30_stddev_foster_2019_ln",
        "n_value",
        "Northings",
        "note",
        "notes",
        "nzgd_id",
        "nztm_x",
        "nztm_y",
        "ocr",
        "out_of_bounds",
        "outcome",
        "p0_kpa",
        "p1_kpa",
        "p2_kpa",
        "page",
        "pore_pressure_index_ud",
        "pore_pressure_kpa",
        "position_origin",
        "predrill_depth",
        "predrill_depth_distinct",
        "predrill_depth_file",
        "predrill_depth_kind",
        "predrill_depth_written",
        "ProjectId",
        "push",
        "qc_column",
        "qc_factor",
        "qc_header",
        "qc_unit_stated",
        "quantity",
        "raw_time",
        "raw_value",
        "reading_number",
        "readings",
        "reason",
        "records",
        "region",
        "rejection_reason",
        "remark",
        "Remarks",
        "repeated_spt_rows_left_out",
        "row",
        "rows",
        "shallowest_label_m",
        "sheet_name",
        "soil_description",
        "soil_descriptions",
        "sounding_match",
        "source",
        "source_kind",
        "source_note",
        "spt_results",
        "State",
        "stated_conversions",
        "suburb",
        "taken",
        "termination_reason",
        "termination_reason_as_written",
        "termination_reason_distinct",
        "termination_reason_file",
        "termination_reason_kind",
        "termination_reason_written",
        "test",
        "test_comment",
        "test_name",
        "test_sheet_name",
        "text",
        "time",
        "tip_net_area_ratio",
        "top_depth_m",
        "total_horizontal_stress_kpa",
        "total_vertical_stress_kpa",
        "Type",
        "TypeDisplay",
        "u_column",
        "u_factor",
        "u_header",
        "u_unit_stated",
        "under_label",
        "undrained_shear_strength_cu_kpa",
        "unit_weight_kn_per_m3",
        "upper_bound_m_per_s",
        "usable",
        "usable_readings",
        "usable_spread_m",
        "value",
        "values",
        "velocity_m_per_s",
        "warned_no_InvestigationID",
        "warning_no_match",
        "wave_type",
        "written",
    }
)
"""The names of the columns of the CSV files that the stages write under
``results/``, of every file.

``gex compare --no-values`` prints the name of a column of a CSV file only
if the name is here, and names any other column by its place
(``column 4``). This is because a file that lost its header line has a row
of values where its names should be, and a value can hold a person's name.
A column whose name is missing here is named by its place: that is safe,
but less clear.

When you add a column to a CSV file of the results, add its name here. The
test ``test_the_csv_columns_are_the_columns_that_the_stages_write`` in
``tests/test_result_files.py`` fails until you do, and also when a name here
is no longer written."""
