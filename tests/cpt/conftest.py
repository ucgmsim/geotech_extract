"""Shared set-up for the tests of the CPT entry functions.

Every CPT module imports `geotech_extract.constants` for its code constants,
and that module still reads the settings file named by GEX_LEGACY_SETTINGS
when it is first imported. The lifted tests' conftest writes such a file and
sets the variable; importing it here does the same when the CPT tests are
collected first, or on their own.
"""

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.parameters import CptParameters, cpt_parameters
from tests.legacy import conftest as _legacy_settings  # noqa: F401


@pytest.fixture
def defaults() -> CptParameters:
    """The packaged CPT parameters."""
    return cpt_parameters(load_defaults()["parameters"])
