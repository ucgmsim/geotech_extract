"""Create the three databases of the run named by the settings file."""

import pandas as pd

from geotech_extract import constants
from geotech_extract.db.create import create_database


def main() -> None:
    """Create the main database and the two temporary SPT databases."""
    index = pd.read_csv(
        constants.INDEX_FILE_PATH,
    )
    for db_path in (
        constants.OUTPUT_DB_PATH,
        constants.TEMP_SPT_PDF_DB_PATH,
        constants.TEMP_SPT_AGS_DB_PATH,
    ):
        create_database(db_path, index)


if __name__ == "__main__":
    main()
