"""Create the metadata summary CSV from the *deduplicated* UC NZGD SQLite DB and the NZGD index file.

Reads the deduped DB (``<OUTPUT_DB_PATH stem>_deduped.db``) and writes the
summary next to it, named after it. See ``geotech_extract.dedup.summary``.
"""

from geotech_extract import constants
from geotech_extract.config import load_defaults
from geotech_extract.dedup.summary import write_metadata_summary
from geotech_extract.parameters import dedup_parameters


def main() -> None:
    """Write the summary of the deduped database the configured paths name."""
    settings = dedup_parameters(load_defaults()["parameters"])
    # Read the de-duplicated DB. deduplicate.py names its output by appending the deduped
    # suffix to the source DB stem; OUTPUT_DB_PATH (the raw DB) is left untouched so the
    # extraction and other scripts that write to it are unaffected.
    deduped_db_path = constants.OUTPUT_DB_PATH.with_name(
        constants.OUTPUT_DB_PATH.stem + settings["output"]["deduped_db_suffix"] + ".db"
    )
    # Name the output after the deduped DB for provenance (supersedes any stale summary
    # generated from an earlier deduped build).
    output_filename = (
        f"uc_nzgd_metadata_summary_{deduped_db_path.stem.removeprefix('uc_nzgd_')}.csv"
    )
    write_metadata_summary(
        deduped_db_path,
        constants.INDEX_FILE_PATH,
        deduped_db_path.parent / output_filename,
    )


if __name__ == "__main__":
    main()
