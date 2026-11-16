"""Shared set-up for the borehole mining tests."""

from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.db.create import create_database as create_empty_database
from geotech_extract.parameters import BoreholeParameters, borehole_parameters


@pytest.fixture
def default_parameters() -> BoreholeParameters:
    """Return the packaged borehole parameters."""
    return borehole_parameters(load_defaults()["parameters"])


@pytest.fixture
def create_database() -> Callable[[Path], Path]:
    """Return a function that creates a database holding the support tables."""

    def create(db_path: Path) -> Path:
        locations = pd.DataFrame(
            {
                "region": ["Region A"],
                "district": ["District A"],
                "city": ["City A"],
                "suburb": ["Suburb A"],
            }
        )
        create_empty_database(db_path, locations)
        return db_path

    return create
