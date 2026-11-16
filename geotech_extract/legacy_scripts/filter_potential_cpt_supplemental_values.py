"""Filter the candidate CPT supplemental values of the run named by the settings file."""

from geotech_extract import constants, parameters
from geotech_extract.config import load_defaults
from geotech_extract.cpt.supplemental_filter import filter_supplemental_values


def main() -> None:
    """Run the filter on the settings file's paths with the packaged parameters."""
    filter_supplemental_values(
        constants.SUPPLEMENTAL_VALUES_OUTPUT_DIR
        / constants.ALL_POTENTIAL_CPT_SUPPLEMENTAL_VALUES_FILENAME,
        constants.SUPPLEMENTAL_VALUES_OUTPUT_DIR
        / constants.CPT_SUPPLEMENTAL_VALUES_FILENAME,
        parameters.supplemental_parameters(load_defaults()["parameters"]),
    )


if __name__ == "__main__":
    main()
