"""Load the record rows of the run named by the settings file."""

from geotech_extract import constants
from geotech_extract.db.load_records import load_records


def main() -> None:
    """Write the record rows of the main database from the record index."""
    load_records(constants.OUTPUT_DB_PATH, constants.INDEX_FILE_PATH)


if __name__ == "__main__":
    main()
