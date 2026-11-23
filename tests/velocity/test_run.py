"""Extracting the velocity profiles of the CPT records of an index."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geotech_extract.parameters import VelocityParameters
from geotech_extract.velocity import run
from geotech_extract.velocity.profiles import velocity_columns
from tests.velocity import synthetic

PARAMETERS = VelocityParameters(0.1, (10.0, 5000.0), (100.0, 10000.0))
RECORD = 5


def decisions(report: list[dict]) -> list[tuple[object, ...]]:
    return [
        (row["file_name"], row["sheet_name"], row["decision"], row["reason"])
        for row in report
    ]


def test_a_records_measured_profile_is_extracted_and_its_estimate_is_not(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {
            "CPT Data": synthetic.cpt_sheet_with_an_estimate(),
            "Seismic Data": synthetic.SEISMIC,
        },
    )
    (record_dir / "SCPT_5_Rep01.pdf").write_bytes(b"%PDF-1.4")

    report, measurements = run.record_profiles(record_dir, "Site 4", PARAMETERS)

    assert [list(row) for row in report] == [list(run.COLUMN_REPORT_COLUMNS)] * 2
    assert report[0] == {
        "nzgd_id": RECORD,
        "file_name": "SCPT_5_Raw01.xlsx",
        "sheet_name": "CPT Data",
        "column_number": 3,
        "header": "Vs (m/s)",
        "wave_type": "S",
        "depth_kind": "point",
        "depth_headers": "Depth (m)",
        "values": 60,
        "out_of_bounds": 0,
        "readings": 60,
        "median_spacing_m": pytest.approx(0.02),
        "min_velocity_m_per_s": 120.0,
        "max_velocity_m_per_s": 179.0,
        "decision": "rejected",
        "reason": "a value on nearly every CPT row: an estimate",
        "sounding_match": None,
    }
    assert report[1]["sheet_name"] == "Seismic Data"
    assert report[1]["column_number"] == 2
    assert report[1]["decision"] == "accepted"
    assert report[1]["reason"] is None
    assert report[1]["sounding_match"] == "only"
    assert [list(row) for row in measurements] == [list(run.MEASUREMENT_COLUMNS)] * 3
    assert measurements[1] == {
        "nzgd_id": RECORD,
        "file_name": "SCPT_5_Raw01.xlsx",
        "sheet_name": "Seismic Data",
        "column_number": 2,
        "wave_type": "S",
        "top_depth_m": None,
        "bottom_depth_m": None,
        "depth_m": 1.5,
        "velocity_m_per_s": 180.0,
        "lower_bound_m_per_s": None,
        "upper_bound_m_per_s": None,
    }


def test_only_the_records_own_sheet_of_a_project_workbook_is_kept(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {
            "SCPT-01": synthetic.seismic(101),
            "SCPT-02": synthetic.seismic(102),
            "SCPT-10": synthetic.seismic(110),
        },
    )

    report, measurements = run.record_profiles(record_dir, "sCPT1", PARAMETERS)

    assert [
        (row["sheet_name"], row["decision"], row["reason"], row["sounding_match"])
        for row in report
    ] == [
        ("SCPT-01", "accepted", None, "matched"),
        ("SCPT-02", "rejected", "another sounding's sheet", None),
        ("SCPT-10", "rejected", "another sounding's sheet", None),
    ]
    assert {row["sheet_name"] for row in measurements} == {"SCPT-01"}
    assert measurements[0]["velocity_m_per_s"] == 101.0


@pytest.mark.parametrize("investigation_id", ["Site 37b", None, "SCPT-01 and SCPT-02"])
def test_every_sheet_is_kept_and_marked_when_none_or_several_match(
    tmp_path: Path, investigation_id: str | None
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {"SCPT-01": synthetic.seismic(101), "SCPT-02": synthetic.seismic(102)},
    )

    report, measurements = run.record_profiles(record_dir, investigation_id, PARAMETERS)

    assert [(row["decision"], row["sounding_match"]) for row in report] == [
        ("accepted", "unmatched"),
        ("accepted", "unmatched"),
    ]
    assert len(measurements) == 6


def test_shear_and_pressure_profiles_of_one_sheet_are_both_the_only_ones(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {
            "Seismic": [
                ["Depth (m)", "Vs (m/s)", "Vp (m/s)"],
                [1, 150, 1500],
                [2, 180, 1600],
            ]
        },
    )

    report, measurements = run.record_profiles(record_dir, None, PARAMETERS)

    assert [(row["wave_type"], row["sounding_match"]) for row in report] == [
        ("S", "only"),
        ("P", "only"),
    ]
    assert [row["wave_type"] for row in measurements] == ["S", "S", "P", "P"]


def test_a_file_that_cannot_be_read_is_reported_and_the_rest_are_read(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    record_dir.mkdir()
    (record_dir / "CPT_5_Raw01.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
    synthetic.write_text(record_dir / "CPT_5_Raw02.csv", synthetic.SEISMIC)
    synthetic.write_workbook(record_dir / "CPT_5_Raw03.XLS", {"S": synthetic.SEISMIC})

    report, measurements = run.record_profiles(record_dir, None, PARAMETERS)

    assert decisions(report)[1:] == [
        ("CPT_5_Raw02.csv", "", "accepted", None),
        ("CPT_5_Raw03.XLS", "S", "accepted", None),
    ]
    unreadable = report[0]
    assert unreadable["file_name"] == "CPT_5_Raw01.xlsx"
    assert unreadable["decision"] == "unreadable file"
    assert unreadable["reason"].startswith("CPT_5_Raw01.xlsx: ")
    assert unreadable["sheet_name"] is None
    assert len(measurements) == 6


@pytest.mark.parametrize(
    ("sheet_name", "investigation_id", "same"),
    [
        ("SCPT-01", "sCPT01", True),
        ("SCPT-10", "sCPT1", False),
        ("SCPT-1", "sCPT10", False),
        ("SCPT 2", "227927 - SCPT2", True),
        ("SCPT-1", "Site 4 SCPT 001 (north)", True),
        ("Site 4 SCPT 001 (north)", "SCPT-1", True),
        ("Seismic Data", "sCPT01", False),
        ("", "sCPT01", False),
        ("SCPT-01", "", False),
        ("---", "---", False),
    ],
)
def test_a_sheet_is_a_soundings_own_when_their_names_agree(
    sheet_name: str, investigation_id: str, same: bool
) -> None:
    assert run.same_sounding(sheet_name, investigation_id) is same


def test_the_cells_a_workbook_reader_gives_are_understood() -> None:
    grid = [
        ["Depth (m)", "Vs (m/s)"],
        [np.int64(1), np.float64(150.0)],
        [np.float32(1.5), np.int32(180)],
        [True, 200],
    ]

    (column,) = velocity_columns(grid, PARAMETERS)

    assert [reading.depth_m for reading in column.readings] == [1.0, 1.5]
    assert [reading.velocity_m_per_s for reading in column.readings] == [150.0, 180.0]
    assert column.column_index == 1


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Write an index of four records and the files of three of them."""
    pd.DataFrame(
        {
            "nzgd_id": [9, RECORD, 6, 7],
            "Type": ["SCP", "SCP", "SCP", "RC"],
            "InvestigationId": ["sCPT2", "Site 4", "Site 5", "BH1"],
        }
    ).to_csv(tmp_path / "index.csv", index=False)
    files = tmp_path / "files"
    synthetic.write_workbook(
        files / "9" / "SCPT_9_Raw01.xlsx",
        {"SCPT-01": synthetic.seismic(101), "SCPT-02": synthetic.seismic(102)},
    )
    synthetic.write_workbook(
        files / str(RECORD) / "SCPT_5_Raw01.xlsx",
        {
            "CPT Data": synthetic.cpt_sheet_with_an_estimate(),
            "Seismic": synthetic.SEISMIC,
        },
    )
    # A borehole record is not a CPT record, and record 6 has no folder.
    synthetic.write_workbook(files / "7" / "BH_7.xlsx", {"S": synthetic.SEISMIC})
    return tmp_path


def test_the_cpt_records_of_the_index_are_read_in_order(source: Path) -> None:
    columns = source / "out" / "velocity_columns.csv"
    measurements = source / "out" / "velocity_measurements.csv"

    run.extract_velocity_profiles(
        source / "index.csv", source / "files", columns, measurements, PARAMETERS, 2
    )

    report = pd.read_csv(columns)
    assert list(report.columns) == list(run.COLUMN_REPORT_COLUMNS)
    assert report[["nzgd_id", "sheet_name", "decision"]].to_dict("split")["data"] == [
        [RECORD, "CPT Data", "rejected"],
        [RECORD, "Seismic", "accepted"],
        [9, "SCPT-01", "rejected"],
        [9, "SCPT-02", "accepted"],
    ]
    assert report["sounding_match"].fillna("").tolist() == ["", "only", "", "matched"]
    readings = pd.read_csv(measurements)
    assert list(readings.columns) == list(run.MEASUREMENT_COLUMNS)
    assert readings["nzgd_id"].tolist() == [RECORD] * 3 + [9] * 3
    assert readings["velocity_m_per_s"].tolist() == [150, 180, 210, 102, 180, 210]
    assert readings["depth_m"].tolist() == [1, 1.5, 2, 1, 1.5, 2]


def test_a_run_that_finds_nothing_writes_files_with_only_their_headers(
    tmp_path: Path,
) -> None:
    pd.DataFrame({"nzgd_id": [1], "Type": ["SCP"]}).to_csv(
        tmp_path / "index.csv", index=False
    )
    (tmp_path / "files" / "1").mkdir(parents=True)
    (tmp_path / "files" / "1" / "CPT_1_Rep01.pdf").write_bytes(b"%PDF-1.4")
    columns = tmp_path / "velocity_columns.csv"
    measurements = tmp_path / "velocity_measurements.csv"

    run.extract_velocity_profiles(
        tmp_path / "index.csv", tmp_path / "files", columns, measurements, PARAMETERS
    )

    assert columns.read_text().splitlines() == [",".join(run.COLUMN_REPORT_COLUMNS)]
    assert measurements.read_text().splitlines() == [",".join(run.MEASUREMENT_COLUMNS)]
