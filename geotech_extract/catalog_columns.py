"""The fields of a record that the catalog of investigations keeps.

The sync reads them from NZGD's answers (``sync.listing``) and writes the
catalog with them (``sync.catalog``); ``gex index`` makes them the first
columns of the record index (``context.build``). The module imports nothing,
so that the sync names them without the geospatial libraries of
``gex index``. Be careful: keep each name, also when NZGD renames its field
(the comment below, and docs/tasks/adapt-to-an-api-change.md, step 4).
"""

# These names are two things at once: the fields of a record in NZGD's API,
# and the columns of the stored catalog (and of the record index, through
# RAW_CATALOG_COLUMNS). Renaming one here changes both. A local source's
# catalog must use these names too. Code names fields by hand in many places
# (db/records.py, summary.py CARRIED, context/, the stages that pick records
# by Type or TypeDisplay): search for a name in quotes before any change.
# tests/test_catalog_columns.py spells out the 26 names, so a rename fails a
# test. When NZGD renames a field, read the new name in sync/listing.py and
# keep the name here: see docs/tasks/adapt-to-an-api-change.md.
CATALOG_FIELDS = (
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
"""The 26 fields of a record that the catalog keeps, as the API names them, in
order."""

RAW_CATALOG_COLUMNS = ["nzgd_id", *CATALOG_FIELDS[1:]]
"""The same fields, in the same order, as the columns of the record index name
them: ``Id`` is ``nzgd_id``."""
