import functools
from pathlib import Path

from geotech_extract.cpt import (
    conditioning,
    extraction,
    output,
    select_columns,
    tasks,
    validation,
)
from geotech_extract.parameters import CptParameters


def process_one_record(
    record_dir: Path,
    parameters: CptParameters,
    trace_dir: Path,
    failed_dir: Path,
) -> None:
    """Manage the main flow of the data extraction process.

    Parameters
    ----------
    record_dir : Path
        The directory containing the data files for a given NZGD record.
    parameters : CptParameters
        The CPT extraction parameters.
    trace_dir : Path
        The folder to save the extracted data to, in a file named after the
        record.
    failed_dir : Path
        The folder to save information about failed extractions to, in a file
        named after the record.

    Returns
    -------
    None

    """

    sheet_extractions = extraction.extract_all_data_for_one_record(
        record_dir=record_dir,
        parameters=parameters,
    )

    sheet_extractions = tasks.apply_func_to_all_sheets(
        validation.identify_missing_columns_in_sheet,
        sheet_extractions,
    )

    sheet_extractions = tasks.apply_func_to_all_sheets(
        conditioning.remove_non_numerical_data_for_one_sheet,
        sheet_extractions,
    )

    sheet_extractions = tasks.apply_func_to_all_sheets(
        functools.partial(
            select_columns.select_columns_for_one_sheet,
            parameters=parameters,
        ),
        sheet_extractions,
    )

    validated_extractions = tasks.apply_func_to_all_sheets(
        functools.partial(
            validation.validate_initial_extraction_of_sheet,
            parameters=parameters,
        ),
        sheet_extractions,
    )

    conditioned_extractions = tasks.apply_func_to_all_sheets(
        functools.partial(
            conditioning.data_conditioning_for_one_sheet,
            parameters=parameters,
        ),
        validated_extractions,
    )

    output.write_extracted_data(conditioned_extractions, trace_dir, failed_dir)
