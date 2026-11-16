"""Copy the mined SPT data of the run named by the settings file."""

from geotech_extract import constants
from geotech_extract.db.load_spt import load_spt


def main() -> None:
    """Copy the two temporary SPT databases into the main database."""
    load_spt(
        constants.OUTPUT_DB_PATH,
        constants.TEMP_SPT_AGS_DB_PATH,
        constants.TEMP_SPT_PDF_DB_PATH,
    )


if __name__ == "__main__":
    main()
