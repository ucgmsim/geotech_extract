"""A small workspace of synthetic source files that the gex commands run on."""

import json
from pathlib import Path

import pandas as pd
from typer.testing import CliRunner

from geotech_extract.catalog_columns import RAW_CATALOG_COLUMNS
from geotech_extract.cli import app
from geotech_extract.workspace import Workspace
from tests.borehole import synthetic as borehole_files
from tests.context.synthetic import INSIDE, OUTSIDE, write_boundaries, write_raster
from tests.cpt import synthetic as cpt_files

CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE, NO_FILES, SEISMIC_ONLY = 1, 2, 3, 4, 5, 6
DILATOMETER, DILATOMETER_AGS = 7, 8
RECORDS = {
    CPT: ("SCP", "Cone Penetration Test", "CPT 1", INSIDE),
    CPT_COPY: ("SCP", "Cone Penetration Test", "CPT 2", INSIDE),
    AGS_BOREHOLE: ("BH", "Rotary Cored borehole", "Site A [BH01]", INSIDE),
    PDF_BOREHOLE: ("BH", "Wash boring", "Site B", OUTSIDE),
    NO_FILES: ("SCP", "Cone Penetration Test", "CPT 5", (None, None)),
    # A seismic CPT whose files, in the test that gives it any, hold a
    # velocity profile and no CPT trace.
    SEISMIC_ONLY: ("SCP", "Cone Penetration Test", "sCPT 6", INSIDE),
    # Two flat dilatometer tests, which have files only in the test that
    # gives them some: a workbook for the one, an AGS file for the other.
    DILATOMETER: ("DMT", "Flat Plate Dilatometer (Includes SDMT)", "SDMT-01", INSIDE),
    DILATOMETER_AGS: (
        "DMT",
        "Flat Plate Dilatometer (Includes SDMT)",
        "SDMT-02",
        INSIDE,
    ),
}
runner = CliRunner()


def write_catalog(path: Path) -> None:
    """Write the data source's catalog of the records."""
    catalog = pd.DataFrame({"Id": list(RECORDS)})
    for column in RAW_CATALOG_COLUMNS:
        if column != "nzgd_id":
            catalog[column] = None
    catalog["Type"] = [record[0] for record in RECORDS.values()]
    catalog["TypeDisplay"] = [record[1] for record in RECORDS.values()]
    catalog["InvestigationId"] = [record[2] for record in RECORDS.values()]
    catalog["Latitude"] = [record[3][0] for record in RECORDS.values()]
    catalog["Longitude"] = [record[3][1] for record in RECORDS.values()]
    catalog.to_csv(path, index=False)


def make(folder: Path) -> Workspace:
    """Make a workspace whose configuration names synthetic inputs.

    Parameters
    ----------
    folder : Path
        An empty folder; the workspace and its inputs go into it.

    Returns
    -------
    Workspace
        The workspace: two CPT records with the same trace, a borehole
        with an AGS file, a borehole with a PDF log, a record without
        files, a seismic CPT without files and two dilatometer records
        without files.
    """
    target = Workspace(folder / "workspace")
    assert runner.invoke(app, ["init", str(target.root)]).exit_code == 0

    inputs = folder / "inputs"
    inputs.mkdir()
    write_catalog(inputs / "catalog.csv.gz")
    write_boundaries(inputs / "districts.shp", inputs / "suburbs.shp")
    write_raster(inputs / "gwl.tif", (1.0,))
    write_raster(inputs / "gwd.tif", (2.0,))
    write_raster(inputs / "gw_std.tif", (3.0,))
    write_raster(inputs / "vs30.tif", (400.0, 0.5))
    target.config_path.write_text(
        "\n".join(
            [
                "[source]",
                'name = "local"',
                f"investigation_catalog = {json.dumps(str(inputs / 'catalog.csv.gz'))}",
                "",
                "[context]",
                f"district_boundaries = {json.dumps(str(inputs / 'districts.shp'))}",
                f"suburb_boundaries = {json.dumps(str(inputs / 'suburbs.shp'))}",
                "",
                "[context.models]",
                f"westerhoff_2018_gwl = {json.dumps(str(inputs / 'gwl.tif'))}",
                f"nlm_2025_gwd = {json.dumps(str(inputs / 'gwd.tif'))}",
                f"nlm_2025_gw_std = {json.dumps(str(inputs / 'gw_std.tif'))}",
                f"foster_2019_vs30 = {json.dumps(str(inputs / 'vs30.tif'))}",
                "",
            ]
        )
    )

    # Two CPT records hold the same trace, and state above it a water level,
    # the level the investigator assumed and why the sounding ended.
    for record_id in (CPT, CPT_COPY):
        cpt_files.write_xlsx_record(
            target.files_dir,
            record_id,
            cpt_files.cone_resistances(1.0),
            preamble=[
                ["Project", "Synthetic site"],
                ["Water level (m)", 1.5],
                ["Assumed GWL", 2.0],
                ["Termination Reason", "Target Depth reached"],
            ],
        )
    borehole_files.write_two_borehole_ags(
        target.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    )
    borehole_files.write_pdf_log(target.files_dir / str(PDF_BOREHOLE) / "log_4.pdf")
    return target
