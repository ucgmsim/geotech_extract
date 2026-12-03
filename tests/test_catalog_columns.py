"""The fields of a record that the catalog keeps, named once."""

import ast
import subprocess
import sys
from pathlib import Path

from geotech_extract import catalog_columns
from geotech_extract.catalog_columns import CATALOG_FIELDS, RAW_CATALOG_COLUMNS


def test_the_fields_are_the_26_the_api_names() -> None:
    # Spelled out, as the catalog's header and the API hold them.
    assert CATALOG_FIELDS == (
        "Id",
        "State",
        "InvestigationId",
        "Type",
        "TypeDisplay",
        "Latitude",
        "Longitude",
        "Northings",
        "Eastings",
        "EpsgCode",
        "FinalDepth",
        "GroundLevel",
        "MethodOfGroundLevel",
        "MethodOfGroundLevelDisplay",
        "HasGroundImprovementConducted",
        "HasReportedIssues",
        "ElevationDatum",
        "ElevationDatumDisplay",
        "Remarks",
        "LocationDescription",
        "MethodOfLocation",
        "MethodOfLocationDisplay",
        "ProjectId",
        "EndDate",
        "CreatedOn",
        "LastModifiedOn",
    )


def test_the_columns_of_the_index_are_the_fields_with_id_named_nzgd_id() -> None:
    assert len(CATALOG_FIELDS) == 26
    assert CATALOG_FIELDS[0] == "Id"
    assert RAW_CATALOG_COLUMNS[0] == "nzgd_id"
    assert CATALOG_FIELDS == ("Id", *RAW_CATALOG_COLUMNS[1:])


def test_the_module_imports_nothing() -> None:
    tree = ast.parse(Path(catalog_columns.__file__).read_text(encoding="utf-8"))

    assert not [
        node for node in tree.body if isinstance(node, ast.Import | ast.ImportFrom)
    ]


def test_the_listing_of_the_sync_names_them_without_the_site_context() -> None:
    program = (
        "import sys, geotech_extract.sync.listing as listing; "
        "print(len(listing.CATALOG_FIELDS), 'geopandas' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=True,
    )

    assert done.stdout.split() == ["26", "False"]
