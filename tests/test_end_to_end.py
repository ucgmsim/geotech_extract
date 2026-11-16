"""The whole pipeline, run with the gex commands on a small synthetic workspace."""

import contextlib
import gzip
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract.cli import app
from geotech_extract.context import build
from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tests.borehole import synthetic as borehole_files
from tests.context.synthetic import INSIDE, OUTSIDE, write_boundaries, write_raster
from tests.cpt import synthetic as cpt_files

# The pools of the lifted code fork worker processes, which Python warns about
# in a process with several threads, as the test process is.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE, NO_FILES = 1, 2, 3, 4, 5
RECORDS = {
    CPT: ("SCP", "Cone Penetration Test", "CPT 1", INSIDE),
    CPT_COPY: ("SCP", "Cone Penetration Test", "CPT 2", INSIDE),
    AGS_BOREHOLE: ("BH", "Rotary Cored borehole", "Site A [BH01]", INSIDE),
    PDF_BOREHOLE: ("BH", "Wash boring", "Site B", OUTSIDE),
    NO_FILES: ("SCP", "Cone Penetration Test", "CPT 5", (None, None)),
}
runner = CliRunner()


def _write_catalog(path: Path) -> None:
    """Write the data source's catalog of the five records."""
    catalog = pd.DataFrame({"Id": list(RECORDS)})
    for column in build.RAW_CATALOG_COLUMNS:
        if column != "nzgd_id":
            catalog[column] = None
    catalog["Type"] = [record[0] for record in RECORDS.values()]
    catalog["TypeDisplay"] = [record[1] for record in RECORDS.values()]
    catalog["InvestigationId"] = [record[2] for record in RECORDS.values()]
    catalog["Latitude"] = [record[3][0] for record in RECORDS.values()]
    catalog["Longitude"] = [record[3][1] for record in RECORDS.values()]
    catalog.to_csv(path, index=False)


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """Make a workspace whose configuration names synthetic inputs."""
    target = Workspace(tmp_path / "workspace")
    assert runner.invoke(app, ["init", str(target.root)]).exit_code == 0

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _write_catalog(inputs / "catalog.csv.gz")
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

    # Two CPT records hold the same trace, and state a water level above it.
    for record_id in (CPT, CPT_COPY):
        cpt_files.write_xlsx_record(
            target.files_dir,
            record_id,
            cpt_files.cone_resistances(1.0),
            preamble=[["Project", "Synthetic site"], ["Water level (m)", 1.5]],
        )
    borehole_files.write_two_borehole_ags(
        target.files_dir / str(AGS_BOREHOLE) / "Borehole_3.ags"
    )
    borehole_files.write_pdf_log(target.files_dir / str(PDF_BOREHOLE) / "log_4.pdf")
    return target


def _gex(*arguments: object) -> str:
    """Run one gex command, which must succeed, and return what it printed."""
    result = runner.invoke(app, [str(argument) for argument in arguments])
    assert result.exit_code == 0, result.output
    return result.output


def _column(database: Path, query: str) -> list:
    """Return the first column of the rows a query selects."""
    with contextlib.closing(sqlite3.connect(database)) as connection:
        return [row[0] for row in connection.execute(query)]


def test_the_commands_take_a_workspace_from_a_catalog_to_a_summary(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)

    _gex("index", workspace.root)

    index = pd.read_csv(layout.record_index).set_index("nzgd_id")
    assert index.index.tolist() == list(RECORDS)
    assert index.loc[CPT, "district"] == "Toy_City"
    assert index.loc[PDF_BOREHOLE, "district"] == "unclassified"
    assert index.loc[CPT, "model_vs30_foster_2019_m_per_s"] == 400.0
    # A workspace starts with no location assignments; the first index build
    # classifies every record and keeps the result for the next build.
    assignments = pd.read_csv(layout.location_assignments)
    assert assignments["nzgd_id"].tolist() == list(RECORDS)

    _gex("extract", workspace.root, "--workers", 2)

    assert sorted(path.name for path in layout.cpt_trace_dir.iterdir()) == [
        f"{CPT}.parquet",
        f"{CPT_COPY}.parquet",
    ]
    trace = pd.read_parquet(layout.cpt_trace_dir / f"{CPT}.parquet")
    assert trace["Depth"].tolist() == cpt_files.depths()
    assert trace["qc"].tolist() == cpt_files.cone_resistances(1.0)
    values = pd.read_csv(layout.supplemental_values)
    assert values["nzgd_id"].tolist() == [CPT, CPT_COPY]
    assert values["ground_water_level"].tolist() == [1.5, 1.5]
    assert _column(layout.spt_ags_db, "SELECT nzgd_id FROM sptreport") == [AGS_BOREHOLE]
    assert _column(layout.spt_pdf_db, "SELECT nzgd_id FROM sptreport") == [PDF_BOREHOLE]

    _gex("build-db", workspace.root)

    in_database = [CPT, CPT_COPY, AGS_BOREHOLE, PDF_BOREHOLE]
    by_id = "SELECT nzgd_id FROM {} ORDER BY nzgd_id"
    assert _column(layout.main_db, by_id.format("nzgdrecord")) == in_database
    assert _column(layout.main_db, by_id.format("cptreport")) == [CPT, CPT_COPY]
    assert _column(layout.main_db, by_id.format("sptreport")) == [
        AGS_BOREHOLE,
        PDF_BOREHOLE,
    ]
    assert _column(layout.main_db, "SELECT extracted_gwl_m FROM cptreport") == [1.5] * 2
    assert _column(layout.main_db, "SELECT COUNT(*) FROM cptmeasurements") == [
        2 * cpt_files.ROWS
    ]

    _gex("dedup", workspace.root)

    # The two CPT records hold the same trace, so one of them is merged away.
    assert _column(layout.deduped_db, by_id.format("cptreport")) == [CPT]
    assert _column(layout.main_db, by_id.format("cptreport")) == [CPT, CPT_COPY]
    assert (workspace.reports_dir / "dedup_report.csv").exists()

    _gex("summary", workspace.root)

    summary = pd.read_csv(layout.metadata_summary).set_index("nzgd_id")
    assert summary.index.tolist() == list(RECORDS)
    assert summary["merged_into_nzgd_id"].dropna().to_dict() == {CPT_COPY: CPT}


def test_every_step_can_be_run_again_in_the_same_workspace(
    workspace: Workspace,
) -> None:
    layout = Layout(workspace)
    steps = (
        ["index"],
        ["extract", "--workers", 2],
        ["build-db"],
        ["dedup"],
        ["summary"],
    )
    for step, *options in steps:
        _gex(step, workspace.root, *options)

    def results() -> dict[str, object]:
        return {
            # Decompressed, because a gzip file records when it was written.
            "index": gzip.decompress(layout.record_index.read_bytes()),
            "values": layout.supplemental_values.read_bytes(),
            "summary": layout.metadata_summary.read_bytes(),
            "reports": _column(layout.deduped_db, "SELECT cpt_id FROM cptreport"),
            "boreholes": _column(
                layout.main_db, "SELECT COUNT(*) FROM sptmeasurements"
            ),
        }

    first = results()

    for step, *options in steps:
        _gex(step, workspace.root, *options)

    assert results() == first
    assert sorted(path.name for path in workspace.databases_dir.iterdir()) == [
        "main.db",
        "main_deduped.db",
    ]
