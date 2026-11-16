"""Shared set-up for the borehole mining tests.

Transitional: the borehole modules import `geotech_extract.constants` for
their code constants, and that module still reads the settings file named by
GEX_LEGACY_SETTINGS when it is imported. Importing the lifted tests' conftest
sets the variable before any borehole test module is collected, and gives
both groups of tests the same settings whichever is collected first.
"""

from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.parameters import BoreholeParameters, borehole_parameters
from tests.legacy import conftest as _legacy_settings  # noqa: F401


@pytest.fixture
def default_parameters() -> BoreholeParameters:
    """Return the packaged borehole parameters."""
    return borehole_parameters(load_defaults()["parameters"])


@pytest.fixture
def create_database() -> Callable[[Path], Path]:
    """Return a function that creates a database holding the support tables."""

    def create(db_path: Path) -> Path:
        # Imported here, not at the top: the module reads the transitional
        # settings when it is imported.
        from geotech_extract.legacy_scripts import (
            create_empty_db_and_fill_support_tables as create_db,
        )

        locations = pd.DataFrame(
            {
                "region": ["Region A"],
                "district": ["District A"],
                "city": ["City A"],
                "suburb": ["Suburb A"],
            }
        )
        create_db.initialize_database_at_path(db_path)
        create_db.populate_database(db_path, locations)
        return db_path

    return create
