"""The AGS borehole miner with its paths and parameters passed explicitly."""

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract.borehole import ags_miner
from geotech_extract.parameters import BoreholeParameters
from tests.borehole import synthetic

RECORD = 7


def _index_naming(path: Path, borehole: str) -> Path:
    """Write an index whose InvestigationId for the record names a borehole."""
    return synthetic.write_index(
        path, [{"nzgd_id": RECORD, "InvestigationId": f"Site A [{borehole}]"}]
    )


def test_the_index_loader_reads_the_path_it_is_given(tmp_path: Path) -> None:
    first = _index_naming(tmp_path / "first.csv", "BH01")
    second = _index_naming(tmp_path / "second.csv", "BH02")

    assert ags_miner._get_investigation_id(RECORD, first) == "Site A [BH01]"
    assert ags_miner._get_investigation_id(RECORD, second) == "Site A [BH02]"
    assert ags_miner._get_investigation_id(RECORD, first) == "Site A [BH01]"
    assert list(ags_miner._load_index_data(second)["InvestigationId"]) == [
        "Site A [BH02]"
    ]


def test_a_missing_index_is_reported_by_the_path_given(tmp_path: Path) -> None:
    missing = tmp_path / "no_such_index.csv"

    with pytest.warns(UserWarning, match="Index file not found at .*no_such_index"):
        index = ags_miner._load_index_data(missing)

    assert index.empty
    assert list(index.columns) == ["nzgd_id", "InvestigationId"]
    assert ags_miner._get_investigation_id(RECORD, missing) is None


def test_an_unreadable_index_is_reported_by_the_path_given(tmp_path: Path) -> None:
    empty = tmp_path / "empty_index.csv"
    empty.write_text("")

    with pytest.warns(UserWarning, match="Failed to load index file .*empty_index"):
        index = ags_miner._load_index_data(empty)

    assert index.empty


def test_the_borehole_mined_is_the_one_the_given_index_names(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    first = _index_naming(tmp_path / "first.csv", "BH01")
    second = _index_naming(tmp_path / "second.csv", "BH02")

    from_first = ags_miner.process_borehole(RECORD, ags_file, first, default_parameters)
    from_second = ags_miner.process_borehole(
        RECORD, ags_file, second, default_parameters
    )

    assert from_first.log_row["matched_LOCA_ID"] == "BH01"
    assert list(from_first.report.spt_measurements["Depth"]) == ["1.50", "3.00"]
    assert from_second.log_row["matched_LOCA_ID"] == "BH02"
    assert list(from_second.report.spt_measurements["Depth"]) == ["4.50"]


def test_the_single_file_command_reads_the_index_it_is_given(tmp_path: Path) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH02")
    output = tmp_path / "borehole.json"

    result = CliRunner().invoke(ags_miner.app, [str(ags_file), str(output), str(index)])

    assert result.exit_code == 0, result.output
    mined = json.loads(output.read_text())
    assert mined["Borehole Id"] == RECORD
    assert mined["Efficiency"] == 68.0
    assert [row["LOCA_ID"] for row in mined["Measurements"]] == ["BH02"]


def test_mining_an_ags_file_fills_the_database_and_writes_the_logs(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")
    log = tmp_path / "logs" / "ags_log.csv"
    warnings_dir = tmp_path / "ags_warnings"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)], db, index, log, warnings_dir, default_parameters
    )

    assert synthetic.rows(db, synthetic.SPT_REPORTS) == [
        (RECORD, RECORD, 72.0, 2.5, 100.0, 125.0, "Borehole_7.ags")
    ]
    assert synthetic.rows(db, synthetic.SPT_MEASUREMENTS) == [
        (RECORD, 1.5, 12, 12, "2,3/3,3,3,3"),
        (RECORD, 3.0, 25, 25, "4,5/6,6,6,7"),
    ]
    assert synthetic.rows(db, synthetic.SOIL_LAYERS) == [
        (RECORD, 0.0, 2.0, "SAND"),
        (RECORD, 2.0, 5.0, "GRAVEL"),
    ]
    assert synthetic.rows(db, synthetic.DENSITY_LAYERS) == [
        (RECORD, 0.0, 2.0, "loose"),
        (RECORD, 2.0, 5.0, "very dense"),
    ]

    assert pd.read_csv(log).to_dict("records") == [
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "InvestigationId": "Site A [BH01]",
            "has_multiple_LOCA_ID": True,
            "found_LOCA_ID_match": True,
            "matched_LOCA_ID": "BH01",
            "all_LOCA_ID": "BH01|BH02",
            "warned_no_InvestigationID": False,
            "warning_no_match": False,
        }
    ]
    assert [path.name for path in warnings_dir.iterdir()] == [
        "all_spt_ags_extraction_status.csv"
    ]
    status = pd.read_csv(warnings_dir / "all_spt_ags_extraction_status.csv")
    assert status.to_dict("records") == [
        {
            "nzgd_id": RECORD,
            "file_name": "Borehole_7.ags",
            "extracted_spt_measurements": 1,
            "extracted_soil_measurements": 1,
            "extracted_density_measurements": 1,
            "extracted_efficiency": 1,
            "extracted_diameter": 1,
            "extracted_casing_diameter": 1,
        }
    ]


def test_worker_processes_use_the_parameters_they_are_given(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")
    # The file gives BH01 a groundwater level of 2.5 m, and its soil
    # descriptions hold "silty", which is not a density word by default.
    parameters = dataclasses.replace(
        default_parameters, density_related_keywords=("silty",), max_allowed_gwl=2
    )

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        parameters,
    )

    assert synthetic.rows(db, "SELECT extracted_gwl_m FROM sptreport") == [(None,)]
    assert synthetic.rows(db, synthetic.DENSITY_LAYERS) == [(RECORD, 0.0, 2.0, "silty")]
