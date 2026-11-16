"""Script to extract CPT data arrays from NZGD source files.

Transitional: it runs `geotech_extract.cpt.run.extract_traces` with the paths
of the legacy settings file and the packaged parameters.
"""

from geotech_extract import constants, parameters
from geotech_extract.config import load_defaults
from geotech_extract.cpt import run

if __name__ == "__main__":
    run.extract_traces(
        index_path=constants.INDEX_FILE_PATH,
        source_dir=constants.NZGD_SOURCE_DATA_DIR,
        trace_dir=constants.CPT_TRACE_OUTPUT_DIR,
        failed_dir=constants.FAILED_CPT_TRACE_OUTPUT_DIR,
        parameters=parameters.cpt_parameters(load_defaults()["parameters"]),
    )
