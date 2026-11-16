"""Mining every borehole record of an index, and the transitional script."""

import dataclasses
import inspect
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from geotech_extract import constants
from geotech_extract.borehole import run
from geotech_extract.config import load_defaults
from geotech_extract.parameters import BoreholeParameters, borehole_parameters
from tests.borehole import synthetic

AGS_BOREHOLE = 7
OTHER_TYPE = 8
PDF_BOREHOLE = 9
NO_FILES = 10


@pytest.fixture
def workspace(tmp_path: Path, create_database: Callable[[Path], Path]) -> Path:
    """Build an index, the files of its records and the two empty databases."""
    synthetic.write_index(
        tmp_path / "index.csv",
        [
            {
                "nzgd_id": AGS_BOREHOLE,
                "TypeDisplay": "Rotary Cored borehole",
                "InvestigationId": "Site A [BH01]",
            },
            {
                "nzgd_id": OTHER_TYPE,
                "TypeDisplay": "Another type of record",
                "InvestigationId": "Site B [BH02]",
            },
            {
                "nzgd_id": PDF_BOREHOLE,
                "TypeDisplay": "Wash boring",
                "InvestigationId": "Site C",
            },
            {
                "nzgd_id": NO_FILES,
                "TypeDisplay": "Sonic core drilling",
                "InvestigationId": "Site D",
            },
        ],
    )
    source = tmp_path / "source"
    synthetic.write_two_borehole_ags(source / str(AGS_BOREHOLE) / "Borehole_7.ags")
    (source / str(AGS_BOREHOLE) / "notes.txt").write_text("not a borehole log")
    synthetic.write_two_borehole_ags(source / str(OTHER_TYPE) / "Borehole_8.ags")
    synthetic.write_pdf_log(source / str(OTHER_TYPE) / "log_8.pdf")
    synthetic.write_pdf_log(source / str(PDF_BOREHOLE) / "log_9.PDF")
    create_database(tmp_path / "spt" / "ags.db")
    create_database(tmp_path / "spt" / "pdf.db")
    return tmp_path


def _mine(workspace: Path, parameters: BoreholeParameters) -> None:
    run.mine_boreholes(
        index_path=workspace / "index.csv",
        source_dir=workspace / "source",
        ags_db_path=workspace / "spt" / "ags.db",
        pdf_db_path=workspace / "spt" / "pdf.db",
        ags_log_path=workspace / "spt" / "ags_log.csv",
        ags_warnings_dir=workspace / "spt" / "ags_warnings",
        parameters=parameters,
    )


def test_the_borehole_records_of_the_index_are_mined(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    _mine(workspace, default_parameters)

    ags_db = workspace / "spt" / "ags.db"
    pdf_db = workspace / "spt" / "pdf.db"
    assert synthetic.rows(ags_db, synthetic.SPT_REPORTS) == [
        (AGS_BOREHOLE, AGS_BOREHOLE, 72.0, 2.5, 100.0, 125.0, "Borehole_7.ags")
    ]
    assert synthetic.rows(ags_db, synthetic.SPT_MEASUREMENTS) == [
        (AGS_BOREHOLE, 1.5, 12, 12, "2,3/3,3,3,3"),
        (AGS_BOREHOLE, 3.0, 25, 25, "4,5/6,6,6,7"),
    ]
    assert synthetic.rows(pdf_db, synthetic.SPT_REPORTS) == [
        (PDF_BOREHOLE, PDF_BOREHOLE, 72.0, None, None, None, "log_9.PDF")
    ]
    assert synthetic.rows(pdf_db, synthetic.SPT_MEASUREMENTS) == [
        (PDF_BOREHOLE, 1.0, 12, None, None),
        (PDF_BOREHOLE, 2.0, 25, None, None),
    ]

    log = pd.read_csv(workspace / "spt" / "ags_log.csv")
    assert list(log["nzgd_id"]) == [AGS_BOREHOLE]
    assert list(log["matched_LOCA_ID"]) == ["BH01"]
    status = pd.read_csv(
        workspace / "spt" / "ags_warnings" / "all_spt_ags_extraction_status.csv"
    )
    assert list(status["nzgd_id"]) == [AGS_BOREHOLE]


def test_the_record_types_mined_are_the_ones_given(
    workspace: Path, default_parameters: BoreholeParameters
) -> None:
    parameters = dataclasses.replace(
        default_parameters, record_types=("Another type of record",)
    )

    _mine(workspace, parameters)

    assert synthetic.rows(workspace / "spt" / "ags.db", synthetic.SPT_REPORTS) == [
        (OTHER_TYPE, OTHER_TYPE, 68.0, 3.5, 150.0, 175.0, "Borehole_8.ags")
    ]
    assert synthetic.rows(workspace / "spt" / "pdf.db", synthetic.SPT_REPORTS) == [
        (OTHER_TYPE, OTHER_TYPE, 72.0, None, None, None, "log_8.pdf")
    ]


def test_the_legacy_script_passes_its_settings_to_mine_boreholes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signature = inspect.signature(run.mine_boreholes)
    calls: list[dict[str, Any]] = []

    def record_call(*args: Any, **kwargs: Any) -> None:
        calls.append(dict(signature.bind(*args, **kwargs).arguments))

    monkeypatch.setattr(run, "mine_boreholes", record_call)

    runpy.run_module("geotech_extract.legacy_scripts.extract_spt", run_name="__main__")

    assert calls == [
        {
            "index_path": constants.INDEX_FILE_PATH,
            "source_dir": constants.NZGD_SOURCE_DATA_DIR,
            "ags_db_path": constants.TEMP_SPT_AGS_DB_PATH,
            "pdf_db_path": constants.TEMP_SPT_PDF_DB_PATH,
            "ags_log_path": constants.SPT_AGS_LOG_FILE_PATH,
            "ags_warnings_dir": constants.SPT_AGS_EXTRACTION_WARNINGS_DIR,
            "parameters": borehole_parameters(load_defaults()["parameters"]),
        }
    ]
