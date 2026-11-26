"""Shared set-up for the borehole mining tests."""

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.parameters import BoreholeParameters, borehole_parameters


@pytest.fixture
def default_parameters() -> BoreholeParameters:
    """Return the packaged borehole parameters."""
    return borehole_parameters(load_defaults()["parameters"])
