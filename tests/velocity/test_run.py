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
        "header_row": 1,
        "header": "Vs (m/s)",
        "wave_type": "S",
        "depth_kind": "point",
        "depth_headers": "Depth (m)",
        "depths_negated": False,
        "values": 60,
        "out_of_bounds": 0,
        "ignored_below": 0,
        "readings": 60,
        "median_spacing_m": pytest.approx(0.02),
        "min_velocity_m_per_s": 120.0,
        "max_velocity_m_per_s": 179.0,
        "decision": "rejected",
        "reason": "a value on nearly every CPT row: an estimate",
        "sounding_match": None,
        "source_note": None,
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
        "header_row": 1,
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


@pytest.mark.parametrize("investigation_id", ["Site 37b", None, "SCPT 37b"])
def test_every_sheet_is_kept_and_marked_when_no_name_says_whose_it_is(
    tmp_path: Path, investigation_id: str | None
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {"North": synthetic.seismic(101), "South": synthetic.seismic(102)},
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
    (record_dir / "CPT_5_Raw04.txt").write_text("Depth,Vs\n1," + "9" * 200_000 + "\n")

    report, measurements = run.record_profiles(record_dir, None, PARAMETERS)

    assert decisions(report)[1:] == [
        ("CPT_5_Raw02.csv", "", "accepted", None),
        ("CPT_5_Raw03.XLS", "S", "accepted", None),
        ("CPT_5_Raw04.txt", None, "unreadable file", report[3]["reason"]),
    ]
    assert report[3]["reason"].startswith("CPT_5_Raw04.txt: Error: field")
    unreadable = report[0]
    assert unreadable["file_name"] == "CPT_5_Raw01.xlsx"
    assert unreadable["decision"] == "unreadable file"
    assert unreadable["reason"].startswith("CPT_5_Raw01.xlsx: ")
    assert unreadable["sheet_name"] is None
    assert len(measurements) == 6


def test_a_sheet_named_for_another_sounding_is_not_taken_even_alone(
    tmp_path: Path,
) -> None:
    # The workbook of sounding 7007 was exported with sounding 7006's seismic sheet.
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "CPT_5_Raw01.xlsx",
        {
            "SCPT7007_CPT Data": synthetic.cpt_sheet_with_an_estimate(),
            "SCPT7006_Seismic Data": synthetic.SEISMIC,
        },
    )

    report, measurements = run.record_profiles(record_dir, "SCPT7007", PARAMETERS)

    assert [(row["sheet_name"], row["decision"], row["reason"]) for row in report] == [
        (
            "SCPT7007_CPT Data",
            "rejected",
            "a value on nearly every CPT row: an estimate",
        ),
        ("SCPT7006_Seismic Data", "rejected", "another sounding's sheet"),
    ]
    assert measurements == []


def test_a_sheet_named_for_the_record_is_matched(tmp_path: Path) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "CPT_5_Raw01.xlsx",
        {
            "SCPT7007_Seismic Data": synthetic.SEISMIC,
            "Seismic summary": synthetic.seismic(99),
            "SCPT-01 and SCPT-02": synthetic.seismic(98),
        },
    )

    report, _ = run.record_profiles(record_dir, "SCPT7007", PARAMETERS)

    assert [
        (row["sheet_name"], row["decision"], row["sounding_match"]) for row in report
    ] == [
        ("SCPT7007_Seismic Data", "accepted", "matched"),
        ("Seismic summary", "accepted", "unmatched"),
        ("SCPT-01 and SCPT-02", "rejected", None),
    ]


def test_a_sheet_of_another_sounding_of_one_series_is_refused(tmp_path: Path) -> None:
    # One workbook for every sounding of a series: the first number of each
    # name is the series, and only the whole label tells the soundings apart.
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SDMT_5_Raw01.xlsx",
        {
            "SDMT18_101A": synthetic.seismic(101),
            "SDMT18-101": synthetic.seismic(102),
            "SDMT18_103": synthetic.seismic(103),
        },
    )

    report, measurements = run.record_profiles(record_dir, "SDMT18_101A", PARAMETERS)

    assert [
        (row["sheet_name"], row["decision"], row["reason"], row["sounding_match"])
        for row in report
    ] == [
        ("SDMT18_101A", "accepted", None, "matched"),
        ("SDMT18-101", "rejected", "another sounding's sheet", None),
        ("SDMT18_103", "rejected", "another sounding's sheet", None),
    ]
    assert {row["sheet_name"] for row in measurements} == {"SDMT18_101A"}


def test_a_sheet_named_with_a_bare_number_is_matched_by_it(tmp_path: Path) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SDMT_5_Raw01.xlsx",
        {"1047": synthetic.seismic(101), "1079b": synthetic.seismic(102)},
    )

    report, measurements = run.record_profiles(
        record_dir, "An Expressway - One Section [sDMT1047]", PARAMETERS
    )

    assert [
        (row["sheet_name"], row["decision"], row["reason"], row["sounding_match"])
        for row in report
    ] == [
        ("1047", "accepted", None, "matched"),
        ("1079b", "rejected", "another sounding's sheet", None),
    ]
    assert {row["sheet_name"] for row in measurements} == {"1047"}


def test_every_wave_of_another_soundings_sheet_is_left_out(tmp_path: Path) -> None:
    record_dir = tmp_path / str(RECORD)
    both_waves = [["Depth (m)", "Vs (m/s)", "Vp (m/s)"], [1, 150, 1500], [2, 180, 1600]]
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {
            # The record's own sheet has too few readings to be a profile.
            "SCPT-01": [["Depth (m)", "Vs (m/s)"], [1, 150]],
            "SCPT-02": both_waves,
        },
    )

    report, measurements = run.record_profiles(record_dir, "sCPT1", PARAMETERS)

    assert [(row["sheet_name"], row["wave_type"], row["reason"]) for row in report] == [
        ("SCPT-01", "S", "fewer than two readings"),
        ("SCPT-02", "S", "another sounding's sheet"),
        ("SCPT-02", "P", "another sounding's sheet"),
    ]
    assert measurements == []


def test_two_tables_in_the_same_columns_are_two_profiles(tmp_path: Path) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "SCPT_5_Raw01.xlsx",
        {"Seismic": [*synthetic.seismic(101), *synthetic.seismic(102)]},
    )

    report, measurements = run.record_profiles(record_dir, None, PARAMETERS)

    assert [
        (row["column_number"], row["header_row"], row["readings"]) for row in report
    ] == [
        (2, 1, 3),
        (2, 5, 3),
    ]
    assert report[0]["ignored_below"] == 3
    assert [(row["header_row"], row["velocity_m_per_s"]) for row in measurements] == [
        (1, 101.0),
        (1, 180.0),
        (1, 210.0),
        (5, 102.0),
        (5, 180.0),
        (5, 210.0),
    ]


@pytest.mark.parametrize(
    ("sheet_name", "investigation_id", "relation"),
    [
        ("SCPT-01", "sCPT01", "agrees"),
        ("SCPT 2", "227927 - SCPT2", "agrees"),
        ("SCPT2_DATA", "227927 - SCPT2", "agrees"),
        ("SCPT-1", "Site 4 SCPT 001 (north)", "agrees"),
        ("SCPT7001_Seismic Data", "SCPT7001", "agrees"),
        ("SCPT-10", "sCPT1", "conflicts"),
        ("SCPT-1", "sCPT10", "conflicts"),
        ("SCPT7006_Seismic Data", "SCPT7007", "conflicts"),
        # A project code shared by every sounding does not make two soundings one.
        ("AU22-DC-SCPT002", "AU22-DC-SCPT001", "conflicts"),
        ("AVD-TCR01-XH03", "AVD-TCR01-XH02", "conflicts"),
        ("Site 37 SCPT2", "Site 37 SCPT1", "conflicts"),
        ("AU22-DC-SCPT001", "AU22-DC-SCPT001", "agrees"),
        ("Site 37 SCPT1 seismic", "Site 37 SCPT1", "agrees"),
        ("Seismic Data", "sCPT01", "neutral"),
        ("Seismic", "Seismic CPT 3", "neutral"),
        ("2", "Site 2 CPT 5", "neutral"),
        ("HN22-0011-01 - Vs", "98-7654 8 Van Fernleaf Street (CPT02)", "neutral"),
        ("", "sCPT01", "neutral"),
        ("SCPT-01", "", "neutral"),
        ("SCPT-01", None, "neutral"),
        ("---", "---", "neutral"),
    ],
)
def test_what_a_sheets_name_says_about_whose_profile_it_holds(
    sheet_name: str, investigation_id: str | None, relation: str
) -> None:
    assert run.sheet_relation(sheet_name, investigation_id) == relation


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
    assert column.header_row == 0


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
    # A record of any type is read: record 7 is a borehole record that holds
    # a velocity test. Record 6 has no folder.
    synthetic.write_workbook(files / "7" / "VsVp_7.xlsx", {"S": synthetic.SEISMIC})
    return tmp_path


def test_the_records_of_the_index_are_read_in_order(source: Path) -> None:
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
        [7, "S", "accepted"],
        [9, "SCPT-01", "rejected"],
        [9, "SCPT-02", "accepted"],
    ]
    assert report["sounding_match"].fillna("").tolist() == [
        "",
        "only",
        "only",
        "",
        "matched",
    ]
    readings = pd.read_csv(measurements)
    assert list(readings.columns) == list(run.MEASUREMENT_COLUMNS)
    assert readings["nzgd_id"].tolist() == [RECORD] * 3 + [7] * 3 + [9] * 3
    assert readings["velocity_m_per_s"].tolist() == [150, 180, 210] * 2 + [
        102,
        180,
        210,
    ]
    assert readings["depth_m"].tolist() == [1, 1.5, 2] * 3


def test_whole_numbers_are_written_as_whole_numbers(source: Path) -> None:
    # A file that cannot be read has a report row without a column number.
    (source / "files" / str(RECORD) / "CPT_5_Raw00.xlsx").write_bytes(b"PK\x03\x04 no")
    columns = source / "velocity_columns.csv"

    run.extract_velocity_profiles(
        source / "index.csv",
        source / "files",
        columns,
        source / "velocity_measurements.csv",
        PARAMETERS,
        2,
    )

    unreadable, estimate = (
        line.split(",") for line in columns.read_text().splitlines()[1:3]
    )
    assert unreadable[:2] == ["5", "CPT_5_Raw00.xlsx"]
    assert unreadable[2:17] == [""] * 15
    assert unreadable[17] == "unreadable file"
    assert estimate[:5] == ["5", "SCPT_5_Raw01.xlsx", "CPT Data", "3", "1"]
    assert estimate[9:14] == ["False", "60", "0", "0", "60"]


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


def test_every_column_of_a_workbook_carries_the_workbooks_comment(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(record_dir / "VsVp_5_Raw01.xlsx", synthetic.CROSSHOLE)
    # The comment of one file is not another file's.
    synthetic.write_text(record_dir / "VsVp_5_Raw02.csv", synthetic.SEISMIC)

    report, _ = run.record_profiles(record_dir, "AVD-TCR01-XH02", PARAMETERS)

    assert [
        (row["file_name"], row["header"], row["source_note"]) for row in report
    ] == [
        ("VsVp_5_Raw01.xlsx", "S-R1 p-wave | (m/s)", synthetic.CROSSHOLE_COMMENT),
        ("VsVp_5_Raw01.xlsx", "S-R1 s-wave | (m/s)", synthetic.CROSSHOLE_COMMENT),
        ("VsVp_5_Raw02.csv", "Vs (m/s)", None),
    ]


def test_the_first_sheet_with_a_comment_gives_the_workbooks_comment(
    tmp_path: Path,
) -> None:
    record_dir = tmp_path / str(RECORD)
    synthetic.write_workbook(
        record_dir / "VsVp_5_Raw01.xlsx",
        {
            "SETUP": [["Comments:"], ["Operator:", "A university"]],
            "Notes": [["Comments:", "Unimproved ground."]],
            "Later": [["Comments:", "not this one"]],
            "Profile": synthetic.SEISMIC,
        },
    )

    report, _ = run.record_profiles(record_dir, None, PARAMETERS)

    assert [row["source_note"] for row in report] == ["Unimproved ground."]
