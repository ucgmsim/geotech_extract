"""The AGS borehole miner with its paths and parameters passed explicitly."""

import dataclasses
import json
import warnings
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract.borehole import ags_miner, groundwater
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

    readings = tmp_path / "logs" / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)], db, index, log, warnings_dir, readings, default_parameters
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
    # The file gives 2.50 m against both of BH01's SPTs and no time.
    written = pd.read_csv(readings, dtype=str, keep_default_na=False)
    assert written["source"].tolist() == ["ISPT_WAT", "ISPT_WAT"]
    assert written["adopted"].tolist() == ["True", "False"]
    assert written["adoption_basis"].tolist() == ["shallowest, none dated", ""]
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
        tmp_path / "ags_groundwater_readings.csv",
        parameters,
    )

    assert synthetic.rows(db, "SELECT extracted_gwl_m FROM sptreport") == [(None,)]
    assert synthetic.rows(db, synthetic.DENSITY_LAYERS) == [(RECORD, 0.0, 2.0, "silty")]


def test_the_groundwater_depth_is_the_earliest_usable_reading_of_the_borehole(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH01")

    result = ags_miner.process_borehole(RECORD, ags_file, index, default_parameters)

    assert result.report.extracted_gwl == 4.1
    assert [
        (
            row["source"],
            row["depth_m"],
            row["rejection_reason"],
            row["adoption_basis"],
        )
        for row in result.groundwater_rows
    ] == [
        ("WSTG_DPTH", 3.2, None, None),
        ("WSTG_DPTH", 0.0, "zero", None),
        ("PTIM_WAT", 4.1, None, "earliest dated"),
        ("PTIM_WAT", None, "not a number", None),
        ("PTIM_WAT", 2.6, None, None),
        ("ISPT_WAT", 75.0, "deeper than the borehole", None),
    ]
    for row in result.groundwater_rows:
        assert list(row) == list(groundwater.REPORT_COLUMNS)
        assert row["nzgd_id"] == RECORD
        assert row["AGS_file_name"] == "Borehole_7.ags"
        assert row["hole_depth_m"] == 10.0
        assert row["usable_readings"] == 3
        assert row["usable_spread_m"] == 1.5


def test_another_boreholes_readings_are_not_used_and_do_not_change_the_log(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH02")

    # The drilling progress group holds rows of BH01 only.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = ags_miner.process_borehole(RECORD, ags_file, index, default_parameters)

    assert result.report.extracted_gwl == 0.8
    assert [
        (row["source"], row["raw_value"], row["adoption_basis"])
        for row in result.groundwater_rows
    ] == [("WSTG_DPTH", "0.80", "only usable reading")]
    assert result.groundwater_rows[0]["hole_depth_m"] == 12.0
    assert result.log_row["matched_LOCA_ID"] == "BH02"
    assert result.log_row["warning_no_match"] is False
    assert not [
        warning for warning in caught if "empty DataFrame" in str(warning.message)
    ]


def test_mining_writes_every_reading_to_the_groundwater_report(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    other_record = 5
    first_file = synthetic.write_water_ags(tmp_path / "7" / "Borehole_7.ags")
    second_file = synthetic.write_water_ags(tmp_path / "5" / "Borehole_5.ags")
    index = synthetic.write_index(
        tmp_path / "index.csv",
        [
            {"nzgd_id": RECORD, "InvestigationId": "Site A [BH01]"},
            {"nzgd_id": other_record, "InvestigationId": "Site A [BH02]"},
        ],
    )
    db = create_database(tmp_path / "ags.db")
    readings = tmp_path / "spt" / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [(RECORD, first_file), (other_record, second_file)],
        db,
        index,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        readings,
        default_parameters,
    )

    assert synthetic.rows(
        db, "SELECT spt_id, extracted_gwl_m FROM sptreport ORDER BY spt_id"
    ) == [(other_record, 0.8), (RECORD, 4.1)]
    written = pd.read_csv(readings, dtype=str, keep_default_na=False)
    assert list(written.columns) == list(groundwater.REPORT_COLUMNS)
    assert written["nzgd_id"].tolist() == ["5", "7", "7", "7", "7", "7", "7"]
    assert written["raw_value"].tolist() == [
        "0.80",
        "3.20",
        "0.00",
        "4.10",
        "dry",
        "2.60",
        "75.00",
    ]
    assert written["rejection_reason"].tolist() == [
        "",
        "",
        "zero",
        "",
        "not a number",
        "",
        "deeper than the borehole",
    ]
    assert written.to_dict("records")[3] == {
        "nzgd_id": "7",
        "AGS_file_name": "Borehole_7.ags",
        "source": "PTIM_WAT",
        "raw_value": "4.10",
        "raw_time": "2020-03-01T17:00",
        "remark": "End of shift",
        "depth_m": "4.1",
        "time": "2020-03-01T17:00:00",
        "hole_depth_m": "10.0",
        "usable": "True",
        "rejection_reason": "",
        "adopted": "True",
        "adoption_basis": "earliest dated",
        "usable_readings": "3",
        "usable_spread_m": "1.5",
    }
    assert written["time"].tolist()[5] == "2020-03-03T08:00:00"


def test_a_run_without_readings_writes_a_report_with_only_its_header(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    content = ags_file.read_bytes()
    without_water = content[: content.index(b'"GROUP","WSTG"')]
    ags_file.write_bytes(without_water.replace(b'"75.00"', b'""'))
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")
    readings = tmp_path / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        readings,
        default_parameters,
    )

    assert synthetic.rows(db, "SELECT extracted_gwl_m FROM sptreport") == [(None,)]
    assert readings.read_text().splitlines() == [",".join(groundwater.REPORT_COLUMNS)]


def test_an_older_format_file_gives_its_earliest_dated_reading(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_old_format_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH301")

    result = ags_miner.process_borehole(RECORD, ags_file, index, default_parameters)

    assert list(result.report.spt_measurements["Depth"]) == ["1.50"]
    assert result.report.extracted_gwl == 2.1
    assert [
        (row["raw_time"], row["time"], row["depth_m"], row["adoption_basis"])
        for row in result.groundwater_rows
    ] == [
        ("18/07/2024 1600", "2024-07-18T16:00:00", 2.1, "earliest dated"),
        ("19/07/2024 0945", "2024-07-19T09:45:00", 2.25, None),
        ("22/07/2024 0938", "2024-07-22T09:38:00", 0.9, None),
    ]
    assert {row["hole_depth_m"] for row in result.groundwater_rows} == {30.5}


def test_water_rows_that_cannot_be_read_do_not_cost_a_file_its_other_data(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    index = _index_naming(tmp_path / "index.csv", "BH01")

    def fail(*arguments: object) -> None:
        raise ValueError("two location columns")

    monkeypatch.setattr(groundwater, "groundwater_level", fail)

    with pytest.warns(
        UserWarning,
        match=r"Could not read the water readings of .*Borehole_7\.ags: two location",
    ):
        result = ags_miner.process_borehole(RECORD, ags_file, index, default_parameters)

    assert list(result.report.spt_measurements["Depth"]) == ["1.50", "3.00"]
    assert result.report.extracted_gwl is None
    assert result.groundwater_rows == []


def test_an_efficiency_of_a_few_percent_in_an_ags_file_is_not_stored(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    # BH01's energy ratio becomes 4 per cent.
    ags_file.write_bytes(ags_file.read_bytes().replace(b'"72"', b'"4"'))
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    ((_, _, stored_efficiency, *_),) = synthetic.rows(db, synthetic.SPT_REPORTS)
    assert stored_efficiency is None
    assert len(synthetic.rows(db, synthetic.SPT_MEASUREMENTS)) == 2


def _stored_efficiency_of_ags(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    parameters: BoreholeParameters,
    descriptions: dict[bytes, bytes],
) -> float | None:
    """Mine BH01 of the two-borehole file with no ISPT_ERAT and other soil descriptions."""
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    content = ags_file.read_bytes().replace(b'"72"', b'""')
    for description, replacement in descriptions.items():
        assert description in content
        content = content.replace(description, replacement)
    ags_file.write_bytes(content)
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        parameters,
    )

    ((_, _, stored_efficiency, *_),) = synthetic.rows(db, synthetic.SPT_REPORTS)
    return stored_efficiency


def test_a_ratio_in_a_soil_description_of_an_ags_file_is_not_the_hammer_efficiency(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    stored = _stored_efficiency_of_ags(
        tmp_path,
        create_database,
        default_parameters,
        {b"Loose silty SAND": b"SANDSTONE (65%), high ratio of broken faces"},
    )

    assert stored is None


def test_the_hammer_efficiency_of_an_ags_file_is_read_past_another_ratio(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    stored = _stored_efficiency_of_ags(
        tmp_path,
        create_database,
        default_parameters,
        {
            b"Loose silty SAND": b"SANDSTONE (65%), high ratio of broken faces",
            b"Very dense sandy GRAVEL": b"GRAVEL. SPT hammer energy ratio 85%.",
        },
    )

    assert stored == 85.0


def test_a_percentage_far_from_the_hammers_label_in_an_ags_file_is_not_its_efficiency(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # The log names the hammer's efficiency without giving it; the only
    # percentage of the file is in a soil description far below.
    stored = _stored_efficiency_of_ags(
        tmp_path,
        create_database,
        default_parameters,
        {
            b"Loose silty SAND": b"SAND. SPT hammer efficiency not known",
            b"Stiff CLAY": b"CLAY " + b"with a trace of fine sand " * 10 + b"(65%)",
        },
    )

    assert stored is None


def _mine_increments(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    parameters: BoreholeParameters,
    with_the_test_that_has_its_n: bool = True,
) -> tuple[Path, Path]:
    """Mine the file of SPTs by increment; return the database and the report."""
    ags_file = synthetic.write_increments_ags(
        tmp_path / "Borehole_7.ags", with_the_test_that_has_its_n
    )
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")
    report = tmp_path / "logs" / "ags_spt_increments.csv"
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        parameters,
        increments_path=report,
    )
    return db, report


def test_an_spt_given_only_by_increment_gets_the_blows_of_its_main_drive(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    db, _ = _mine_increments(tmp_path, create_database, default_parameters)

    assert synthetic.rows(db, synthetic.SPT_MEASUREMENTS) == [
        # Driven the whole 300 mm: 3 + 4 + 4 + 5 is the N value.
        (RECORD, 1.5, 16, 16, None),
        # Stopped after 225 mm: 52 blows, and no N value.
        (RECORD, 3.0, 52, None, None),
        # Stopped in the seating drive: only what the log reports.
        (RECORD, 4.5, None, None, "N=50+ (8,50 for 70mm)"),
        # A test that has its N value is left as the file gives it.
        (RECORD, 6.0, None, 30, None),
    ]


def test_a_file_whose_spts_are_all_by_increment_is_mined(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    db, _ = _mine_increments(
        tmp_path,
        create_database,
        default_parameters,
        with_the_test_that_has_its_n=False,
    )

    assert [row[1:4] for row in synthetic.rows(db, synthetic.SPT_MEASUREMENTS)] == [
        (1.5, 16, 16),
        (3.0, 52, None),
        (4.5, None, None),
    ]


def test_each_spt_read_from_its_increments_is_listed_in_a_report(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    _, report = _mine_increments(tmp_path, create_database, default_parameters)

    rows = pd.read_csv(report, keep_default_na=False).to_dict("records")
    assert rows == [
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 1.5,
            "increment_blows": "2,2,3,4,4,5",
            "increment_penetrations_mm": "75,75,75,75,75,75",
            "main_drive_blows": "16",
            "main_drive_penetration_mm": "300.0",
            "n_value": "16",
            "outcome": "N from a complete main drive",
        },
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 3.0,
            "increment_blows": "11,14,15,17,20",
            "increment_penetrations_mm": "75,75,75,75,75",
            "main_drive_blows": "52",
            "main_drive_penetration_mm": "225.0",
            "n_value": "",
            "outcome": "main drive stopped short: its blows stored without N",
        },
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 4.5,
            "increment_blows": "8,50",
            "increment_penetrations_mm": "75,70",
            "main_drive_blows": "",
            "main_drive_penetration_mm": "",
            "n_value": "",
            "outcome": "stopped before the main drive: nothing stored",
        },
    ]


def test_tests_with_only_their_reported_result_are_still_stored(
    tmp_path: Path,
    create_database: Callable[[Path], Path],
    default_parameters: BoreholeParameters,
) -> None:
    # A file whose SPT table has no column for the totals, and no increments.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_REP"',
        '"UNIT","","m",""',
        '"TYPE","ID","2DP","X"',
        '"DATA","BH01","1.50","N=R"',
        '"DATA","BH01","3.00","50 for 75mm"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))
    index = _index_naming(tmp_path / "index.csv", "BH01")
    db = create_database(tmp_path / "ags.db")

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file)],
        db,
        index,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert synthetic.rows(db, synthetic.SPT_MEASUREMENTS) == [
        (RECORD, 1.5, None, None, "N=R"),
        (RECORD, 3.0, None, None, "50 for 75mm"),
    ]
