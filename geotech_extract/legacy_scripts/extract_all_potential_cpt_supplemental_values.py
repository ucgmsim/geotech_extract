"""Script to search CPT source files for candidate supplemental values.

Transitional: it runs
`geotech_extract.cpt.supplemental_search.search_supplemental_values` with the
paths of the legacy settings file and the packaged parameters.
"""

from geotech_extract import constants, parameters
from geotech_extract.config import load_defaults
from geotech_extract.cpt import supplemental_search

if __name__ == "__main__":
    supplemental_search.search_supplemental_values(
        index_path=constants.INDEX_FILE_PATH,
        source_dir=constants.NZGD_SOURCE_DATA_DIR,
        output_path=constants.SUPPLEMENTAL_VALUES_OUTPUT_DIR
        / constants.ALL_POTENTIAL_CPT_SUPPLEMENTAL_VALUES_FILENAME,
        parameters=parameters.cpt_parameters(load_defaults()["parameters"]),
    )
