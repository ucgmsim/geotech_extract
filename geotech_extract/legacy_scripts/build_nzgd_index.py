"""Rebuild nzgd_index.csv.gz from the current API investigation catalog.

Run after each NZGD sync (Stage 4 of the update workflow):

    python -m geotech_extract.legacy_scripts.build_nzgd_index

Inputs are all local: the catalog, the location sidecar, LINZ shapefiles,
and the model GeoTIFFs. No NZGD API calls are made.
"""

import sys

from geotech_extract import constants
from geotech_extract.context.rasters import ModelRasters
from geotech_extract.context.record_index import build_record_index


def main() -> int:
    """Build the index; return a process exit code."""
    return build_record_index(
        constants.NZGD_API_INVESTIGATION_CATALOG_PATH_CURRENT,
        constants.LOCATION_SIDECAR_PATH,
        constants.INDEX_FILE_PATH,
        constants.DISTRICT_SHAPEFILE_PATH,
        constants.SUBURBS_SHAPEFILE_PATH,
        ModelRasters(
            westerhoff_2018_gwl=constants.WESTERHOFF_2018_MODEL_PATH,
            nlm_2025_gwd=constants.NLM_GWD_PATH,
            nlm_2025_gw_std=constants.NLM_GW_STD_PATH,
            foster_2019_vs30=constants.FOSTER_2019_VS30_MODEL_PATH,
        ),
    )


if __name__ == "__main__":
    sys.exit(main())
