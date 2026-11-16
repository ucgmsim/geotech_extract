"""A simple script to run the borehole data extraction code."""

from geotech_extract import constants, parameters
from geotech_extract.borehole.run import mine_boreholes
from geotech_extract.config import load_defaults

if __name__ == "__main__":
    mine_boreholes(
        index_path=constants.INDEX_FILE_PATH,
        source_dir=constants.NZGD_SOURCE_DATA_DIR,
        ags_db_path=constants.TEMP_SPT_AGS_DB_PATH,
        pdf_db_path=constants.TEMP_SPT_PDF_DB_PATH,
        ags_log_path=constants.SPT_AGS_LOG_FILE_PATH,
        ags_warnings_dir=constants.SPT_AGS_EXTRACTION_WARNINGS_DIR,
        parameters=parameters.borehole_parameters(load_defaults()["parameters"]),
    )
