"""Shared set-up for the tests of the CPT entry functions."""

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.parameters import CptParameters, cpt_parameters


@pytest.fixture
def defaults() -> CptParameters:
    """The packaged CPT parameters."""
    return cpt_parameters(load_defaults()["parameters"])
