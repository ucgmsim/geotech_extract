"""A small workspace of synthetic source files that the gex commands run on.

``make`` makes the workspace that most tests use. ``make_practice`` makes
the practice workspace of the guides: the same records with files of every
kind, and one more record. A reader makes it with one command, in the folder
of the repository::

    uv run python -m tests.synthetic_workspace ~/gex-practice

Every record, file and value here is made up.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
from typer.testing import CliRunner

from geotech_extract.catalog_columns import RAW_CATALOG_COLUMNS
from geotech_extract.cli import app
from geotech_extract.workspace import Workspace
from tests.borehole import synthetic as borehole_files
from tests.context.synthetic import INSIDE, OUTSIDE, write_boundaries, write_raster
from tests.cpt import synthetic as cpt_files
from tests.dilatometer import synthetic as dilatometer_files
from tests.velocity import synthetic as velocity_files

CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE, NO_FILES, SEISMIC_ONLY = 1, 2, 3, 4, 5, 6
DILATOMETER, DILATOMETER_AGS = 7, 8
# A CPT record of the practice workspace alone: the header of its sheet names
# no listed combination, so the sheet gives no trace until one is added.
UNLISTED_HEADER = 9
RECORDS = {
    CPT: ("SCP", "Cone Penetration Test", "CPT 1", INSIDE),
    CPT_COPY: ("SCP", "Cone Penetration Test", "CPT 2", INSIDE),
    AGS_BOREHOLE: ("BH", "Rotary Cored borehole", "Site A [BH01]", INSIDE),
    PDF_BOREHOLE: ("BH", "Wash boring", "Site B", OUTSIDE),
    NO_FILES: ("SCP", "Cone Penetration Test", "CPT 5", (None, None)),
    # A seismic CPT whose files, in the practice workspace and in the tests
    # that give it any, hold a velocity profile and no CPT trace.
    SEISMIC_ONLY: ("SCP", "Cone Penetration Test", "sCPT 6", INSIDE),
    # Two flat dilatometer tests, which have files only in the practice
    # workspace and in the tests that give them some: a workbook for the one,
    # an AGS file for the other.
    DILATOMETER: ("DMT", "Flat Plate Dilatometer (Includes SDMT)", "SDMT-01", INSIDE),
    DILATOMETER_AGS: (
        "DMT",
        "Flat Plate Dilatometer (Includes SDMT)",
        "SDMT-02",
        INSIDE,
    ),
}
PRACTICE_RECORDS = {
    **RECORDS,
    UNLISTED_HEADER: ("SCP", "Cone Penetration Test", "CPT 9", INSIDE),
}
"""The records of the practice workspace: those of ``make``, and record 9."""
UNLISTED_COMBINATION = (
    "Practice depth (m)",
    "Practice cone resistance (MPa)",
    "Practice sleeve friction (MPa)",
    "Pore pressure u2 (MPa)",
)
"""The header of the sheet of record 9: no combination lists these four names.

The first three are plainly made up, so that nobody adds them to the
package's list. The last is a listed name of the pore pressure, in its own
place: a sheet whose cells name no quantity at all has no header in the
report of the sheets, and the recipe on column names starts from that header.
"""
runner = CliRunner()


def write_catalog(path: Path, records: dict = RECORDS) -> None:
    """Write the data source's catalog of the records: those of ``make`` by default."""
    catalog = pd.DataFrame({"Id": list(records)})
    for column in RAW_CATALOG_COLUMNS:
        if column != "nzgd_id":
            catalog[column] = None
    catalog["Type"] = [record[0] for record in records.values()]
    catalog["TypeDisplay"] = [record[1] for record in records.values()]
    catalog["InvestigationId"] = [record[2] for record in records.values()]
    catalog["Latitude"] = [record[3][0] for record in records.values()]
    catalog["Longitude"] = [record[3][1] for record in records.values()]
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


def write_seismic_files(workspace: Workspace) -> None:
    """Give records 1, 2 and 6 a workbook with a sheet of shear wave velocities.

    Records 1 and 2 then hold the same velocity profile beside their trace;
    record 6 holds a profile and no trace.
    """
    for record_id in (CPT, CPT_COPY, SEISMIC_ONLY):
        velocity_files.write_workbook(
            workspace.files_dir / str(record_id) / f"SCPT_{record_id}_Raw02.xlsx",
            {"Seismic Data": velocity_files.SEISMIC},
        )


def write_dilatometer_files(workspace: Workspace) -> None:
    """Give the two dilatometer records of the workspace their files.

    One record has the workbook of its test, with the shear wave velocities
    on a sheet beside it; the other has nothing but an AGS file.
    """
    velocity_files.write_workbook(
        workspace.files_dir / str(DILATOMETER) / "SDMT_7_Raw01.xlsx",
        {
            **dilatometer_files.newer_workbook("SDMT-01"),
            "Seismic Data": velocity_files.SEISMIC,
        },
    )
    of_the_ags_file = workspace.files_dir / str(DILATOMETER_AGS) / "SDMT_8_AGS01.ags"
    of_the_ags_file.parent.mkdir(parents=True)
    of_the_ags_file.write_text(
        dilatometer_files.ags4(dilatometer_files.point_groups("SDMT-02"))
    )


def write_unlisted_header_file(workspace: Workspace) -> None:
    """Give record 9 a CPT workbook whose header names no listed combination.

    The four names of ``UNLISTED_COMBINATION`` stand over the readings, so
    the sheet gives no trace until a combination of them is added. Above the
    header, the label ``Groundwater at:`` is not one the package reads, so
    the report of the cells not understood has a row. The sleeve friction
    is above 0.1 MPa: with the cone resistance and the sleeve friction
    exchanged in a combination, the package takes the cone resistance for a
    sleeve friction in kPa, and the exchanged pair looks right by its sizes.
    """
    rows: list[list[object]] = [
        ["Project", "Practice site"],
        ["Groundwater at:", 7],
        list(UNLISTED_COMBINATION),
    ]
    for row, depth in enumerate(cpt_files.depths()):
        cone = round(12.0 + 0.1 * row, 2)
        sleeve = round(0.15 + 0.003 * row, 3)
        pore_pressure = round(0.01 + 0.0005 * row, 4)
        rows.append([depth, cone, sleeve, pore_pressure])
    velocity_files.write_workbook(
        workspace.files_dir / str(UNLISTED_HEADER) / "CPT_9_Raw01.xlsx",
        {"Data": rows},
    )


PRACTICE_BUILD = (
    ("index", "--new-location-assignments"),
    ("extract",),
    ("build-db", "--first-build"),
    ("curate",),
)
"""The commands of the first build of the practice workspace, as the guides give them.

Each is a command and its options; the workspace comes after the command.
``tests/conftest.py::practice_built`` runs them.
"""


def make_practice(folder: Path) -> Workspace:
    """Make the practice workspace of the guides.

    It is the workspace of ``make``, in which every kind of extraction has a
    record with files, and one more record for the recipe on column names
    and labels.

    Parameters
    ----------
    folder : Path
        An empty folder; the workspace and its inputs go into it.

    Returns
    -------
    Workspace
        The workspace: the records of ``make``, where records 1, 2 and 6
        also hold a velocity profile and records 7 and 8 a dilatometer test,
        and record 9, a CPT record whose sheet gives no trace (see
        ``write_unlisted_header_file``). Record 5 keeps no files.
    """
    target = make(folder)
    write_catalog(folder / "inputs" / "catalog.csv.gz", PRACTICE_RECORDS)
    write_seismic_files(target)
    write_dilatometer_files(target)
    write_unlisted_header_file(target)
    return target


def parser() -> argparse.ArgumentParser:
    """Give the parser of the words of ``python -m tests.synthetic_workspace``."""
    command = argparse.ArgumentParser(
        prog="python -m tests.synthetic_workspace",
        description=(
            "Make the practice workspace of the guides: made-up records, their"
            " files, and the inputs that its configuration names."
        ),
    )
    command.add_argument(
        "folder",
        help="a new or empty folder; the workspace and its inputs go into it",
    )
    return command


def main(argv: Sequence[str] | None = None) -> int:
    """Make the practice workspace in a folder, and say where it is.

    Parameters
    ----------
    argv : Sequence[str] or None
        The words after the module; None reads those of the command line.

    Returns
    -------
    int
        0 when the workspace is made; 1 when no folder was given, or the
        folder is a file or holds something already, and nothing was
        written.
    """
    word = parser().parse_args(argv).folder
    # An empty word is what the shell gives for "$PRACTICE" when PRACTICE is
    # not set. As a path it would be the folder where the command runs.
    if not word.strip():
        print(
            'Error: no folder was given. If you wrote "$PRACTICE", the name'
            " PRACTICE is perhaps not set in this terminal: give its line again,"
            " as docs/getting-started.md shows",
            file=sys.stderr,
        )
        return 1
    # The configuration names the inputs by this path: a short path would
    # start at the folder where gex runs, not where this command ran.
    folder = Path(word).expanduser().absolute()
    if folder.is_file():
        print(
            f"Error: {folder} is a file, not a folder: the practice workspace is"
            " made in a new or empty folder",
            file=sys.stderr,
        )
        return 1
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        print(
            f"Error: {folder} is not empty: the practice workspace is made in a new"
            " or empty folder, and nothing is written over",
            file=sys.stderr,
        )
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    workspace = make_practice(folder)
    print(
        f"Made the practice workspace {workspace.root}"
        f" ({len(PRACTICE_RECORDS)} made-up records) and its inputs"
        f" {folder / 'inputs'}. Build it as docs/getting-started.md shows."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
