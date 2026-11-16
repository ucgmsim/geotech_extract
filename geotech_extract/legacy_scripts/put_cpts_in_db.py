"""Load the extracted CPT data of the run named by the settings file."""

from geotech_extract import constants
from geotech_extract.db.load_cpt import load_cpt


def main() -> None:
    """Load the CPT traces and supplemental values into the main database."""
    load_cpt(
        constants.OUTPUT_DB_PATH,
        constants.INDEX_FILE_PATH,
        constants.CPT_TRACE_OUTPUT_DIR,
        constants.SUPPLEMENTAL_VALUES_OUTPUT_DIR
        / constants.CPT_SUPPLEMENTAL_VALUES_FILENAME,
    )


if __name__ == "__main__":
    main()
