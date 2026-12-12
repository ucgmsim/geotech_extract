"""Extracting the dilatometer tests of the records of an index."""

from collections.abc import Mapping
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import shape
from geotech_extract.dilatometer import ags, layouts, run, setup
from tests.dilatometer import synthetic
from tests.velocity.synthetic import write_workbook

OUTPUTS = ("tests", "readings", "findings", "as_reported", "sheets")


def read(path: Path) -> pd.DataFrame:
    """Read a result file with every cell as the text it holds."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def extract(root: Path, workers: int = 2) -> dict[str, pd.DataFrame]:
    """Run the stage over the made-up records and give its five files."""
    paths = [root / "out" / f"dilatometer_{name}.csv" for name in OUTPUTS]
    run.extract_dilatometer_tests(
        root / "index.csv", root / "files", *paths, workers=workers
    )
    return {name: read(path) for name, path in zip(OUTPUTS, paths, strict=True)}


def record(
    tmp_path: Path, sheets: Mapping[str, synthetic.Rows], number: int = 5
) -> Path:
    """Make the folder of a record with one workbook."""
    folder = tmp_path / str(number)
    write_workbook(folder / f"SDMT_{number}_Raw01.xlsx", sheets)
    return folder


def decisions(result: run.Results) -> list[tuple[object, ...]]:
    return [
        (
            row["sheet_name"],
            row["test_name"] or "",
            row["decision"],
            row["reason"] or "",
        )
        for row in result.sheets
    ]


@pytest.fixture
def source(tmp_path: Path) -> Path:
    files = tmp_path / "files"
    pd.DataFrame(
        {
            "nzgd_id": [12, 5, 6, 7, 8, 9, 10, 11],
            "Type": ["DMT", "DMT", "DMT", "SCP", "DMT", "DMT", "DMT", "DMT"],
            "InvestigationId": [
                "DMT-09",
                "SDMT-01",
                "SDMT-02",
                "CPT-07",
                "SDMT-04",
                "Site 9",
                "SDMT-10",
                "DMT-01",
            ],
        }
    ).to_csv(tmp_path / "index.csv", index=False)
    # Record 5: the two-block layout with its information sheet, and a PDF.
    write_workbook(
        files / "5" / "SDMT_5_Raw01.xlsx",
        {
            "SDMT-01": synthetic.two_block("SDMT-01"),
            "Test Information": synthetic.information("SDMT-01"),
        },
    )
    (files / "5" / "SDMT_5_Rep01.pdf").write_bytes(b"%PDF-1.4")
    # Record 6 has no folder. Record 7 is a CPT record that holds a
    # dilatometer workbook: it is not this stage's.
    write_workbook(files / "7" / "SDMT_7_Raw01.xlsx", {"S": synthetic.two_block("S")})
    # Records 8 and 9: the newer template, the push a number and a text.
    write_workbook(
        files / "8" / "SDMT_8_Raw01.xlsx", synthetic.newer_workbook("SDMT-04", 1)
    )
    write_workbook(
        files / "9" / "SDMT_9_Raw01.xlsx", synthetic.newer_workbook("DMT-9", "1")
    )
    # Record 10: a report and an AGS file only.
    (files / "10").mkdir(parents=True)
    (files / "10" / "SDMT_10_Rep01.pdf").write_bytes(b"%PDF-1.4")
    (files / "10" / "SDMT_10_AGS01.ags").write_text('"GROUP","PROJ"\n')
    # Record 11: the software's output, with a sheet of a dissipation test.
    write_workbook(
        files / "11" / "Other_11_Raw01.xlsx",
        {
            "DMT-01 - DMT": synthetic.software_output("DMT-01"),
            "DMT-01 - Diss": (("Time", "A"), (1, 150), (2, 140)),
        },
    )
    # Record 12: a workbook that cannot be read beside one that can.
    (files / "12").mkdir(parents=True)
    (files / "12" / "DMT_12_Raw00.xlsx").write_bytes(b"PK\x03\x04 no")
    write_workbook(
        files / "12" / "DMT_12_Raw01.xlsx",
        {"DMT-09": synthetic.two_block("DMT-09", velocity=False)},
    )
    return tmp_path


def test_the_tests_of_the_dilatometer_records_are_extracted(source: Path) -> None:
    out = extract(source)

    assert list(out["tests"].columns) == list(run.TESTS_COLUMNS)
    assert list(out["readings"].columns) == list(run.READINGS_COLUMNS)
    assert list(out["findings"].columns) == list(run.FINDINGS_COLUMNS)
    assert list(out["as_reported"].columns) == list(run.AS_REPORTED_COLUMNS)
    assert list(out["sheets"].columns) == list(run.SHEETS_COLUMNS)
    # The records in the order of their numbers; the CPT record is not read.
    assert out["tests"][list(run.TEST_KEY)].to_numpy().tolist() == [
        ["5", "SDMT_5_Raw01.xlsx", "SDMT-01", "SDMT-01", ""],
        ["8", "SDMT_8_Raw01.xlsx", "DMT Data", "SDMT-04", "1"],
        ["9", "SDMT_9_Raw01.xlsx", "DMT Data", "DMT-9", "1"],
        ["11", "Other_11_Raw01.xlsx", "DMT-01 - DMT", "DMT-01", ""],
        ["12", "DMT_12_Raw01.xlsx", "DMT-09", "DMT-09", ""],
    ]
    assert out["tests"].iloc[0].to_dict() == {
        "nzgd_id": "5",
        "file_name": "SDMT_5_Raw01.xlsx",
        "sheet_name": "SDMT-01",
        "test_name": "SDMT-01",
        "push": "",
        "layout": layouts.TWO_BLOCK,
        "source_kind": "file of the investigation",
        "sounding_match": "matched",
        "membrane_calibration_a_kpa": "",
        "membrane_calibration_b_kpa": "",
        "test_comment": "Natural Soil",
        "readings": "3",
        "min_depth_m": "0.2",
        "max_depth_m": "0.6",
        "notes": "",
    }
    assert out["tests"]["layout"].tolist() == [
        layouts.TWO_BLOCK,
        layouts.NEWER_TEMPLATE,
        layouts.NEWER_TEMPLATE,
        layouts.SOFTWARE_OUTPUT,
        layouts.TWO_BLOCK,
    ]
    assert out["tests"]["sounding_match"].tolist() == [
        "matched",
        "matched",
        "only",
        "matched",
        "matched",
    ]
    assert out["tests"]["membrane_calibration_a_kpa"].tolist() == [
        "",
        "15.0",
        "15.0",
        "15.0",
        "",
    ]
    assert out["tests"]["membrane_calibration_b_kpa"].tolist()[1:4] == ["40.0"] * 3


def test_the_readings_are_written_in_the_order_of_the_file(source: Path) -> None:
    readings = extract(source)["readings"]

    assert len(readings) == 15
    assert readings.iloc[1].to_dict() == {
        "nzgd_id": "5",
        "file_name": "SDMT_5_Raw01.xlsx",
        "sheet_name": "SDMT-01",
        "test_name": "SDMT-01",
        "push": "",
        "reading_number": "2",
        "depth_m": "0.4",
        "a_kpa": "150.0",
        "b_kpa": "400.0",
        "c_kpa": "20.0",
        "p0_kpa": "155.25",
        "p1_kpa": "360.0",
        "p2_kpa": "35.0",
    }
    assert readings["reading_number"].tolist() == ["1", "2", "3"] * 5
    # A reading the test did not take is an empty cell.
    assert readings["c_kpa"].tolist()[:3] == ["", "20.0", ""]


def test_what_the_files_report_is_kept_as_written(source: Path) -> None:
    out = extract(source)
    told = out["as_reported"]

    # A row for each reading, known as the reading is.
    key = [*run.TEST_KEY, "reading_number", "depth_m"]
    assert told[key].equals(out["readings"][key])
    first = told.iloc[0]
    assert first["horizontal_stress_index_kd"] == ">99.9"
    assert first["ocr"] == "<0.8"
    assert first["unit_weight_kn_per_m3"] == "17.5"
    assert first["soil_description"] == "SILT"
    assert first["dilatometer_modulus_ed_unit"] == "MPa"
    # The newer template states no unit for the modulus.
    assert told.iloc[3]["dilatometer_modulus_ed"] == "6.9"
    assert told.iloc[3]["dilatometer_modulus_ed_unit"] == ""


def test_the_values_beside_a_test_are_findings_of_that_test(source: Path) -> None:
    findings = extract(source)["findings"]

    assert findings.iloc[:2].to_dict("records") == [
        {
            "nzgd_id": "5",
            "file_name": "SDMT_5_Raw01.xlsx",
            "sheet_name": "Test Information",
            "quantity": labels.PREDRILL_DEPTH,
            "value": "0.0",
            "kind": labels.STATED,
            "label": "Pre-Drill:",
            "written": "0",
            "row": "14",
            "column": "0",
            "note": "",
            "test_sheet_name": "SDMT-01",
            "test_name": "SDMT-01",
            "push": "",
        },
        {
            "nzgd_id": "5",
            "file_name": "SDMT_5_Raw01.xlsx",
            "sheet_name": "Test Information",
            "quantity": labels.GROUNDWATER_LEVEL,
            "value": "1.5",
            "kind": labels.ASSUMED,
            "label": "Assumed GWL:",
            "written": "1.5",
            "row": "15",
            "column": "0",
            "note": "",
            "test_sheet_name": "SDMT-01",
            "test_name": "SDMT-01",
            "push": "",
        },
    ]
    of_the_newer = findings[findings["nzgd_id"] == "8"]
    assert of_the_newer[
        [
            "sheet_name",
            "quantity",
            "value",
            "kind",
            "test_sheet_name",
            "test_name",
            "push",
        ]
    ].to_numpy().tolist() == [
        [
            "DMT Setup",
            labels.PREDRILL_DEPTH,
            "1.5",
            labels.STATED,
            "DMT Data",
            "SDMT-04",
            "1",
        ],
        [
            "DMT Setup",
            labels.GROUNDWATER_LEVEL,
            "3.0",
            labels.ASSUMED,
            "DMT Data",
            "SDMT-04",
            "1",
        ],
    ]
    # The software's output gives no value beside its test.
    assert findings[findings["nzgd_id"] == "11"].empty


def test_every_record_of_the_type_has_a_row_in_the_report_of_sheets(
    source: Path,
) -> None:
    sheets = extract(source)["sheets"]

    assert sorted(set(sheets["nzgd_id"]), key=int) == [
        "5",
        "6",
        "8",
        "9",
        "10",
        "11",
        "12",
    ]
    rows = (
        sheets[["nzgd_id", "file_name", "sheet_name", "decision", "reason", "readings"]]
        .to_numpy()
        .tolist()
    )
    assert rows[:4] == [
        ["5", "SDMT_5_Raw01.xlsx", "SDMT-01", run.TAKEN, "", "3"],
        ["5", "SDMT_5_Raw01.xlsx", "Test Information", run.NO_TABLE, "", ""],
        ["6", "", "", run.NO_FILE, run.NO_FOLDER, ""],
        ["8", "SDMT_8_Raw01.xlsx", "DMT Data", run.TAKEN, "", "3"],
    ]
    # Record 10 has an AGS file without the dilatometer groups.
    assert ["10", "SDMT_10_AGS01.ags", "", run.NO_TABLE, run.NO_GROUP, ""] in rows
    assert ["11", "Other_11_Raw01.xlsx", "DMT-01 - Diss", run.NO_TABLE, "", ""] in rows
    unreadable = sheets[sheets["decision"] == run.UNREADABLE].iloc[0]
    assert (unreadable["nzgd_id"], unreadable["file_name"]) == (
        "12",
        "DMT_12_Raw00.xlsx",
    )
    assert "DMT_12_Raw00.xlsx" in unreadable["reason"]
    # A sheet of details says that it was read.
    assert sheets.iloc[1]["notes"] == run.DETAILS_READ


def test_no_result_holds_a_person_of_the_workbooks(source: Path) -> None:
    extract(source)

    for name in OUTPUTS:
        written = (source / "out" / f"dilatometer_{name}.csv").read_text()
        assert not [person for person in synthetic.PEOPLE if person in written], name


def test_a_run_that_finds_nothing_writes_files_with_only_their_headers(
    tmp_path: Path,
) -> None:
    pd.DataFrame({"nzgd_id": [1], "Type": ["SCP"]}).to_csv(
        tmp_path / "index.csv", index=False
    )
    (tmp_path / "files" / "1").mkdir(parents=True)

    out = extract(tmp_path, workers=1)

    assert all(frame.empty for frame in out.values())
    assert list(out["sheets"].columns) == list(run.SHEETS_COLUMNS)


def test_the_words_for_the_kind_of_source_are_the_databases() -> None:
    assert run.FILE_OF_THE_INVESTIGATION == shape.FILE_OF_THE_INVESTIGATION
    assert run.AGS_FILE == shape.AGS_FILE
    # Spelled out, as the files of the stage and the database hold them.
    assert run.FILE_OF_THE_INVESTIGATION == "file of the investigation"
    assert run.AGS_FILE == "AGS file"


def test_a_sheet_named_for_the_record_is_matched_and_anothers_is_refused(
    tmp_path: Path,
) -> None:
    folder = record(
        tmp_path,
        {
            "SDMT18_101A": synthetic.two_block("SDMT18_101A"),
            "SDMT18_103": synthetic.two_block("SDMT18_103"),
            "Test Information": synthetic.information("SDMT18_103"),
        },
    )

    result = run.record_tests(folder, "SDMT18_101A")

    assert [(row["sheet_name"], row["sounding_match"]) for row in result.tests] == [
        ("SDMT18_101A", "matched")
    ]
    assert decisions(result) == [
        ("SDMT18_101A", "SDMT18_101A", run.TAKEN, ""),
        ("SDMT18_103", "SDMT18_103", run.REFUSED, run.ANOTHER_SOUNDING),
        ("Test Information", "", run.NO_TABLE, ""),
    ]
    assert len(result.readings) == len(result.as_reported) == 3
    # The details of the other sounding's test are not this record's.
    assert result.findings == []
    assert result.tests[0]["test_comment"] is None


def test_the_one_test_of_a_file_whose_name_says_nothing_is_the_only_one(
    tmp_path: Path,
) -> None:
    folder = record(tmp_path, {"Data": synthetic.two_block("Results")})

    result = run.record_tests(folder, "SDMT-01")

    assert [row["sounding_match"] for row in result.tests] == ["only"]


def test_two_tests_whose_names_say_nothing_are_kept_and_marked(tmp_path: Path) -> None:
    folder = record(
        tmp_path,
        {
            "SDMT-02": synthetic.two_block("SDMT-02"),
            "SDMT-03": synthetic.two_block("SDMT-03"),
        },
    )

    result = run.record_tests(folder, "Example Cycle Bridge")

    assert [row["sounding_match"] for row in result.tests] == ["unmatched"] * 2


def test_the_name_in_the_first_row_says_whose_test_a_plain_sheet_holds(
    tmp_path: Path,
) -> None:
    own = record(tmp_path, {"Sheet1": synthetic.two_block("sDMT101")}, number=5)
    other = record(tmp_path, {"Sheet1": synthetic.two_block("sDMT103")}, number=6)

    assert [
        row["sounding_match"] for row in run.record_tests(own, "sDMT101").tests
    ] == ["matched"]
    refused = run.record_tests(other, "sDMT101")
    assert refused.tests == []
    assert decisions(refused) == [
        ("Sheet1", "sDMT103", run.REFUSED, run.ANOTHER_SOUNDING)
    ]


def test_a_test_is_known_by_the_same_key_however_its_workbook_writes_it(
    source: Path,
) -> None:
    out = extract(source)

    # The push is the number 1 in one workbook and the text 1 in the other.
    for name in ("tests", "readings", "as_reported"):
        of_the_newer = out[name][out[name]["nzgd_id"].isin(["8", "9"])]
        assert set(of_the_newer["push"]) == {"1"}, name
    assert set(out["findings"][out["findings"]["nzgd_id"] == "8"]["push"]) == {"1"}
    # A hyphen in the name of a sheet is kept in every file.
    assert set(out["readings"][out["readings"]["nzgd_id"] == "5"]["sheet_name"]) == {
        "SDMT-01"
    }
    assert set(
        out["findings"][out["findings"]["nzgd_id"] == "5"]["test_sheet_name"]
    ) == {"SDMT-01"}
    # Every reading and finding of a test meets a row of the tests.
    tests = {tuple(row) for row in out["tests"][list(run.TEST_KEY)].to_numpy()}
    assert {
        tuple(row) for row in out["readings"][list(run.TEST_KEY)].to_numpy()
    } == tests
    of_a_test = out["findings"][
        ["nzgd_id", "file_name", "test_sheet_name", "test_name", "push"]
    ]
    assert {tuple(row) for row in of_a_test.to_numpy()} <= tests


def test_whole_numbers_are_written_as_whole_numbers(source: Path) -> None:
    out = extract(source)

    assert set(out["tests"]["readings"]) == {"3"}
    assert set(out["sheets"]["readings"]) == {"3", ""}
    assert set(out["findings"]["row"]) == {"14", "15", "0"}
    assert set(out["findings"]["column"]) == {"0", "1"}


def test_an_information_sheet_that_names_neither_test_gives_findings_of_no_test(
    tmp_path: Path,
) -> None:
    folder = record(
        tmp_path,
        {
            "SDMT1a": synthetic.two_block("SDMT1a"),
            "SDMT1b": synthetic.two_block("SDMT1b"),
            "Test Information": synthetic.information("SDMT1", level=0.2),
        },
    )

    result = run.record_tests(folder, None)

    assert [row["sounding_match"] for row in result.tests] == ["unmatched"] * 2
    assert [row["test_comment"] for row in result.tests] == [None, None]
    assert [
        (row["quantity"], row["value"], row["test_sheet_name"], row["test_name"])
        for row in result.findings
    ] == [
        (labels.PREDRILL_DEPTH, 0.0, None, None),
        (labels.GROUNDWATER_LEVEL, 0.2, None, None),
    ]


def test_the_information_sheet_of_a_workbook_of_several_tests_is_the_one_it_names(
    tmp_path: Path,
) -> None:
    folder = record(
        tmp_path,
        {
            "SDMT-02": synthetic.two_block("SDMT-02"),
            "SDMT-03": synthetic.two_block("SDMT-03"),
            "Test Information": synthetic.information(
                "SDMT-03", comment="Stone columns"
            ),
        },
    )

    result = run.record_tests(folder, "Example Cycle Bridge")

    assert [row["test_comment"] for row in result.tests] == [None, "Stone columns"]
    assert {row["test_sheet_name"] for row in result.findings} == {"SDMT-03"}


def test_a_test_whose_depths_go_back_is_refused(tmp_path: Path) -> None:
    readings = [
        (depth, *reading[1:])
        for depth, reading in zip((0.2, 0.6, 0.4), synthetic.READINGS, strict=True)
    ]
    folder = record(tmp_path, {"SDMT-01": synthetic.two_block("SDMT-01", readings)})

    result = run.record_tests(folder, "SDMT-01")

    assert result.tests == [] and result.readings == []
    (row,) = result.sheets
    assert (row["decision"], row["reason"]) == (
        run.REFUSED,
        layouts.DEPTH_LESS_THAN_THE_ONE_BEFORE,
    )
    assert "0.4" in row["notes"]


def test_readings_at_one_depth_are_stored_in_the_order_of_the_file(
    tmp_path: Path,
) -> None:
    readings = [
        (depth, *reading[1:])
        for depth, reading in zip((0.2, 0.4, 0.4), synthetic.READINGS, strict=True)
    ]
    folder = record(tmp_path, {"SDMT-01": synthetic.two_block("SDMT-01", readings)})

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert test["readings"] == 3
    assert "1 reading at the depth of the one before" in test["notes"]
    assert [(row["reading_number"], row["depth_m"]) for row in result.readings] == [
        (1, 0.2),
        (2, 0.4),
        (3, 0.4),
    ]
    assert [row["a_kpa"] for row in result.readings] == [100, 150, 200]


def test_a_table_whose_header_is_not_listed_is_refused_with_its_header(
    tmp_path: Path,
) -> None:
    rows = [list(row) for row in synthetic.two_block()]
    rows[4].append("CRR")
    folder = record(tmp_path, {"SDMT-01": rows})

    result = run.record_tests(folder, "SDMT-01")

    assert result.tests == []
    (row,) = result.sheets
    assert (row["decision"], row["reason"]) == (run.REFUSED, layouts.HEADER_NOT_KNOWN)
    assert "CRR" in row["notes"]


def test_a_setup_sheet_that_is_not_the_listed_one_is_reported(tmp_path: Path) -> None:
    sheets = dict(synthetic.newer_workbook())
    setup_rows = [list(row) for row in sheets["DMT Setup"]]
    setup_rows[0][0] = "Predrill (ft)"
    sheets["DMT Setup"] = setup_rows
    folder = record(tmp_path, sheets)

    result = run.record_tests(folder, "SDMT-01")

    assert result.findings == []
    assert ("DMT Setup", run.SETUP_NOT_KNOWN) in [
        (row["sheet_name"], row["notes"]) for row in result.sheets
    ]
    # The test is taken, without the calibrations of that sheet.
    (test,) = result.tests
    assert test["membrane_calibration_a_kpa"] is None


def test_calibrations_that_hold_as_bar_are_stored_in_kpa_and_remarked(
    tmp_path: Path,
) -> None:
    sheets = synthetic.newer_workbook(setup=(0, 3, "Assumed", 0.15, 0.4))
    folder = record(tmp_path, sheets)

    (test,) = run.record_tests(folder, "SDMT-01").tests

    assert (test["membrane_calibration_a_kpa"], test["membrane_calibration_b_kpa"]) == (
        15.0,
        40.0,
    )
    assert test["notes"] == setup.HOLD_AS_BAR


def test_what_is_remarked_of_a_test_is_in_its_notes(tmp_path: Path) -> None:
    readings = (
        (0.2, 100, 300, 0, 107.75, 260, 0),
        (0.4, 300, 290, 20, 320, 250, 35),
    )
    folder = record(
        tmp_path,
        {
            "SDMT-01": synthetic.two_block(
                readings=readings, units=synthetic.SHIFTED_UNITS
            )
        },
    )

    (test,) = run.record_tests(folder, "SDMT-01").tests

    assert test["notes"].split("; ") == [
        layouts.SHORT_ROW_OF_UNITS,
        "C and p2 of 0 in 1 reading: not taken",
        "B not above A in 1 reading",
        "p1 not above p0 in 1 reading",
    ]


def ags_record(
    tmp_path: Path,
    groups: synthetic.AgsGroups,
    number: int = 5,
    version_3: bool = False,
) -> Path:
    """Make the folder of a record with one AGS file."""
    folder = tmp_path / str(number)
    folder.mkdir(parents=True, exist_ok=True)
    text = synthetic.ags3(groups) if version_3 else synthetic.ags4(groups)
    (folder / f"SDMT_{number}_AGS01.ags").write_text(text)
    return folder


def measured(result: run.Results) -> list[tuple[object, ...]]:
    return [
        tuple(row[name] for name in ("depth_m", *layouts.MEASURED_COLUMNS))
        for row in result.readings
    ]


def test_a_record_with_neither_a_spreadsheet_nor_an_ags_file_has_its_row(
    tmp_path: Path,
) -> None:
    (tmp_path / "5").mkdir()
    (tmp_path / "5" / "SDMT_5_Rep01.pdf").write_bytes(b"%PDF-1.4")

    result = run.record_tests(tmp_path / "5", "SDMT-01")

    assert decisions(result) == [(None, "", run.NO_FILE, run.NOTHING_TO_READ)]


@pytest.mark.parametrize("version_3", [False, True])
def test_the_tests_of_an_ags_file_are_taken_where_no_workbook_gives_one(
    tmp_path: Path, version_3: bool
) -> None:
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT-01"), version_3=version_3)

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert [test[name] for name in run.TEST_KEY] == [
        5,
        "SDMT_5_AGS01.ags",
        "DMTT",
        "SDMT-01",
        "1",
    ]
    assert (test["layout"], test["source_kind"], test["sounding_match"]) == (
        run.AGS,
        run.AGS_FILE,
        "matched",
    )
    assert (test["readings"], test["min_depth_m"], test["max_depth_m"]) == (3, 0.2, 0.6)
    # The readings are headed bar and hold kPa, which the corrected
    # pressures and the calibration of the test show.
    assert measured(result) == [
        (0.2, 100, 300, None, 107.75, 260, None),
        (0.4, 150, 400, 20, 155.25, 360, 35),
        (0.6, 200, 520, None, 201.75, 480, None),
    ]
    assert [row["reading_number"] for row in result.readings] == [1, 2, 3]
    assert ags.HOLD_AS_KPA in test["notes"]
    assert (
        test["membrane_calibration_a_kpa"],
        test["membrane_calibration_b_kpa"],
    ) == (15, 40)
    assert setup.CONVERTED_FROM_BAR in test["notes"]
    assert decisions(result) == [("DMTT", "SDMT-01", run.TAKEN, "")]
    assert result.sheets[0]["push"] == "1"


def test_readings_that_hold_bar_as_headed_are_converted(tmp_path: Path) -> None:
    readings = [
        (depth, a / 100, b / 100, None if c is None else c / 100, p0, p1, p2)
        for depth, a, b, c, p0, p1, p2 in synthetic.READINGS
    ]
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT-01", readings))

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert measured(result)[1] == (0.4, 150, 400, 20, 155.25, 360, 35)
    assert ags.CONVERTED_FROM_BAR in test["notes"]


def test_readings_whose_unit_the_pressures_do_not_show_are_left_empty(
    tmp_path: Path,
) -> None:
    # p1 is B less the calibration in neither unit.
    readings = [(*reading[:5], 222, reading[6]) for reading in synthetic.READINGS]
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT-01", readings))

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert measured(result) == [
        (0.2, None, None, None, 107.75, 222, None),
        (0.4, None, None, None, 155.25, 222, 35),
        (0.6, None, None, None, 201.75, 222, None),
    ]
    assert ags.NOT_BORNE_OUT in test["notes"]
    assert test["membrane_calibration_b_kpa"] is None


def test_readings_headed_bar_without_a_calibration_are_left_empty(
    tmp_path: Path,
) -> None:
    groups = synthetic.ags_groups("SDMT-01", calibrations=(None, None))

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    (test,) = result.tests
    assert measured(result)[0] == (0.2, None, None, None, 107.75, 260, None)
    assert ags.CANNOT_BE_CHECKED in test["notes"]


def test_a_test_of_corrected_pressures_alone_is_taken(tmp_path: Path) -> None:
    readings = [
        (depth, None, None, None, p0, p1, p2)
        for depth, *_, p0, p1, p2 in synthetic.READINGS
    ]
    groups = synthetic.ags_groups(
        "SDMT9002", readings, water=None, calibrations=(None, None)
    )

    result = run.record_tests(
        ags_record(tmp_path, groups, version_3=True), "Site - SDMT9002 - (AGD745)"
    )

    (test,) = result.tests
    assert measured(result)[1] == (0.4, None, None, None, 155.25, 360, 35)
    assert test["notes"] == ""
    assert result.findings == []


def test_the_tests_of_an_ags_file_are_not_taken_beside_a_workbooks(
    tmp_path: Path,
) -> None:
    folder = record(tmp_path, {"SDMT-01": synthetic.two_block("SDMT-01")})
    ags_record(tmp_path, synthetic.ags_groups("SDMT-01"))

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert test["source_kind"] == run.FILE_OF_THE_INVESTIGATION
    assert decisions(result) == [
        ("SDMT-01", "SDMT-01", run.TAKEN, ""),
        (None, "", run.NOT_READ, run.A_WORKBOOK_GIVES_THE_TESTS),
    ]
    assert result.sheets[1]["file_name"] == "SDMT_5_AGS01.ags"


def test_the_ags_file_is_read_where_the_workbook_has_velocities_alone(
    tmp_path: Path,
) -> None:
    folder = record(tmp_path, {"Vs": (("Depth (m)", "Vs (m/s)"), (1, 150), (1.5, 180))})
    ags_record(tmp_path, synthetic.ags_groups("SDMT-01"))

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert test["source_kind"] == run.AGS_FILE
    assert decisions(result) == [
        ("Vs", "", run.NO_TABLE, ""),
        ("DMTT", "SDMT-01", run.TAKEN, ""),
    ]


def test_the_water_level_of_an_ags_test_without_an_origin_is_stated(
    tmp_path: Path,
) -> None:
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT-01", water=6.0))

    result = run.record_tests(folder, "SDMT-01")

    assert result.findings == [
        {
            "nzgd_id": 5,
            "file_name": "SDMT_5_AGS01.ags",
            "sheet_name": "DMTG",
            "quantity": labels.GROUNDWATER_LEVEL,
            "value": 6.0,
            "kind": labels.STATED,
            "label": "DMTG_WAT",
            "written": "6.00",
            "row": None,
            "column": None,
            "note": "",
            "test_sheet_name": "DMTT",
            "test_name": "SDMT-01",
            "push": "1",
        }
    ]


@pytest.mark.parametrize(
    ("water", "kind", "value"),
    [
        ((0.8, "Measured"), labels.MEASURED, 0.8),
        ((3.0, "Assumed"), labels.ASSUMED, 3.0),
        ((0.0, "Measured"), labels.MEASURED, 0.0),
        ((0.0, "Assumed"), labels.NOT_GIVEN, None),
        ((2.0, "Dowsed"), labels.REFUSED, None),
    ],
)
def test_the_water_level_of_an_ags_test_is_what_its_origin_says(
    tmp_path: Path, water: tuple[object, object], kind: str, value: float | None
) -> None:
    groups = synthetic.point_groups("SDMT-01", water=water, predrill=1.5)

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    predrill, level = result.findings
    assert (predrill["quantity"], predrill["value"], predrill["kind"]) == (
        labels.PREDRILL_DEPTH,
        1.5,
        labels.STATED,
    )
    assert (predrill["label"], predrill["sheet_name"]) == ("DMTG_PDRL", "DMTG")
    assert (level["quantity"], level["kind"], level["value"]) == (
        labels.GROUNDWATER_LEVEL,
        kind,
        value,
    )
    assert level["label"] == "DMTG_WAT"


def test_a_depth_of_a_test_in_another_unit_than_metres_is_refused(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.point_groups("SDMT-01"))
    headings, units, rows = groups["DMTG"]
    groups["DMTG"] = (headings, ("", "", "", "ft", "ft", *units[5:]), rows)

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    assert [(row["kind"], row["value"], row["note"]) for row in result.findings] == [
        (labels.REFUSED, None, "its unit is not known: ft"),
        (labels.REFUSED, None, "its unit is not known: ft"),
    ]


def test_calibrations_of_an_ags_file_with_no_unit_are_judged_by_the_readings(
    tmp_path: Path,
) -> None:
    folder = ags_record(tmp_path, synthetic.point_groups("SDMT-01"))

    result = run.record_tests(folder, "SDMT-01")

    (test,) = result.tests
    assert (
        test["membrane_calibration_a_kpa"],
        test["membrane_calibration_b_kpa"],
    ) == (15, 40)
    assert test["notes"] == setup.NO_UNIT_HOLD_AS_KPA
    assert measured(result)[1] == (0.4, 150, 400, 20, 155.25, 360, 35)


def test_what_an_ags_file_reports_beside_a_reading_is_kept_as_written(
    tmp_path: Path,
) -> None:
    result = run.record_tests(
        ags_record(tmp_path, synthetic.ags_groups("SDMT-01")), "SDMT-01"
    )

    row = result.as_reported[1]
    assert [row[name] for name in (*run.TEST_KEY, "reading_number", "depth_m")] == [
        5,
        "SDMT_5_AGS01.ags",
        "DMTT",
        "SDMT-01",
        "1",
        2,
        0.4,
    ]
    assert {
        name: cell
        for name in layouts.REPORTED_COLUMNS
        if (cell := row[name]) is not None
    } == {
        "unit_weight_kn_per_m3": "17.50",
        "effective_vertical_stress_kpa": "12",
        "pore_pressure_kpa": "0",
    }


def test_what_an_ags_file_worked_out_is_kept_as_written(tmp_path: Path) -> None:
    result = run.record_tests(
        ags_record(tmp_path, synthetic.point_groups("SDMT-01")), "SDMT-01"
    )

    row = result.as_reported[0]
    assert {
        name: cell
        for name in layouts.REPORTED_COLUMNS
        if (cell := row[name]) is not None
    } == {
        "unit_weight_kn_per_m3": "17.5",
        "pore_pressure_kpa": "0",
        "material_index_id": "1.80",
        "horizontal_stress_index_kd": "6.9",
        "dilatometer_modulus_ed": "20.5",
        "dilatometer_modulus_ed_unit": "MPa",
        "k0": "0.90",
        "ocr": "<0.8",
        "constrained_modulus_m_mpa": "14.5",
        "undrained_shear_strength_cu_kpa": "22",
        "soil_description": "SILT",
    }


def test_a_reported_heading_in_another_unit_is_not_taken_and_remarked(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.point_groups("SDMT-01"))
    headings, units, rows = groups["DMTP"]
    at = headings.index("DMTP_DSU")
    groups["DMTP"] = (headings, (*units[:at], "MPa", *units[at + 1 :]), rows)

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    assert result.as_reported[0]["undrained_shear_strength_cu_kpa"] is None
    assert "DMTP_DSU is headed MPa: not taken" in result.tests[0]["notes"]


def test_an_ags_test_of_velocities_alone_is_not_a_dilatometer_test(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.ags_groups("SDMT9001"))
    velocities = [
        ("SDMT9001", "1 VS", depth, *(None,) * 7, velocity, *(None,) * 5)
        for depth, velocity in ((1.0, 508), (1.5, 198))
    ]
    pressures = [("SDMT9001", "2 DMT", *row[2:]) for row in groups["DMTT"][2]]
    groups["DMTT"] = (*groups["DMTT"][:2], [*velocities, *pressures])

    result = run.record_tests(ags_record(tmp_path, groups, version_3=True), "SDMT9001")

    (test,) = result.tests
    assert (test["test_name"], test["push"], test["readings"]) == (
        "SDMT9001",
        "2 DMT",
        3,
    )
    assert decisions(result) == [
        ("DMTT", "SDMT9001", run.NO_TABLE, run.VELOCITIES_ALONE),
        ("DMTT", "SDMT9001", run.TAKEN, ""),
    ]
    assert [row["push"] for row in result.sheets] == ["1 VS", "2 DMT"]


def test_two_tests_of_one_location_of_an_ags_file_are_two_tests(
    tmp_path: Path,
) -> None:
    groups = synthetic.point_groups(
        "SDMT-211", {"1": synthetic.READINGS[:2], "2": synthetic.READINGS[2:]}
    )

    named = run.record_tests(ags_record(tmp_path, groups), "sDMT211")
    plain = run.record_tests(ags_record(tmp_path, groups), "Cycle Bridge")

    assert [(row["push"], row["readings"]) for row in named.tests] == [
        ("1", 2),
        ("2", 1),
    ]
    assert [row["sounding_match"] for row in named.tests] == ["matched", "matched"]
    # The tests of the one location of a file are that file's only sounding.
    assert [row["sounding_match"] for row in plain.tests] == ["only", "only"]
    assert [(row["push"], row["quantity"]) for row in named.findings] == [
        ("1", labels.PREDRILL_DEPTH),
        ("1", labels.GROUNDWATER_LEVEL),
        ("2", labels.PREDRILL_DEPTH),
        ("2", labels.GROUNDWATER_LEVEL),
    ]


def test_the_test_of_another_soundings_location_is_refused(tmp_path: Path) -> None:
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT-211"))

    result = run.record_tests(folder, "sDMT211A")

    assert result.tests == [] and result.findings == []
    assert decisions(result) == [
        ("DMTT", "SDMT-211", run.REFUSED, run.ANOTHER_SOUNDING)
    ]


def test_two_locations_whose_names_say_nothing_are_kept_and_marked(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.ags_groups("North"))
    other = synthetic.ags_groups("South")
    groups["DMTG"] = (*groups["DMTG"][:2], [*groups["DMTG"][2], *other["DMTG"][2]])
    groups["DMTT"] = (*groups["DMTT"][:2], [*groups["DMTT"][2], *other["DMTT"][2]])

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    assert [(row["test_name"], row["sounding_match"]) for row in result.tests] == [
        ("North", "unmatched"),
        ("South", "unmatched"),
    ]


def test_readings_at_one_depth_of_an_ags_test_are_both_kept(tmp_path: Path) -> None:
    readings = [
        (depth, *reading[1:])
        for depth, reading in zip((0.2, 0.4, 0.4), synthetic.READINGS, strict=True)
    ]
    back = [
        (depth, *reading[1:])
        for depth, reading in zip((0.2, 0.6, 0.4), synthetic.READINGS, strict=True)
    ]

    kept = run.record_tests(
        ags_record(tmp_path, synthetic.ags_groups("SDMT-01", readings)), "SDMT-01"
    )
    refused = run.record_tests(
        ags_record(tmp_path, synthetic.ags_groups("SDMT-01", back)), "SDMT-01"
    )

    assert [row["depth_m"] for row in kept.readings] == [0.2, 0.4, 0.4]
    assert "1 reading at the depth of the one before" in kept.tests[0]["notes"]
    assert decisions(refused) == [
        ("DMTT", "SDMT-01", run.REFUSED, layouts.DEPTH_LESS_THAN_THE_ONE_BEFORE)
    ]


def test_readings_under_the_headings_of_the_pressures_are_stored_as_what_they_are(
    tmp_path: Path,
) -> None:
    # A workbook of the newer template and an AGS file of the same export,
    # each with the readings where the corrected pressures belong.
    exchanged = synthetic.under_each_other_s_headings(synthetic.READINGS)
    workbook = tmp_path / "workbook" / "5"
    workbook.mkdir(parents=True)
    write_workbook(
        workbook / "SDMT_5_Raw01.xlsx",
        {"DMT Data": synthetic.newer_data(readings=exchanged)},
    )
    file = ags_record(tmp_path / "ags", synthetic.point_groups(tests={"1": exchanged}))

    for folder in (workbook, file):
        result = run.record_tests(folder, "SDMT-01")

        (test,) = result.tests
        assert measured(result) == [
            (0.2, 100.0, 300.0, None, 107.75, 260.0, None),
            (0.4, 150.0, 400.0, 20.0, 155.25, 360.0, 35.0),
            (0.6, 200.0, 520.0, None, 201.75, 480.0, None),
        ]
        # The report and the row of the test say what was done.
        assert layouts.UNDER_EACH_OTHERS_HEADINGS in test["notes"]
        assert layouts.UNDER_EACH_OTHERS_HEADINGS in result.sheets[-1]["notes"]
        assert "p1 above B" not in test["notes"]


def test_a_test_whose_headings_the_values_contradict_either_way_is_refused(
    tmp_path: Path,
) -> None:
    readings = (
        (0.2, 100, 300, None, 107.75, 310, None),
        (0.4, 150, 400, None, 155.25, 450, None),
        (0.6, 200, 520, None, 201.75, 700, None),
    )
    folder = tmp_path / "5"
    folder.mkdir()
    write_workbook(
        folder / "SDMT_5_Raw01.xlsx",
        {"DMT Data": synthetic.newer_data(readings=readings)},
    )

    result = run.record_tests(folder, "SDMT-01")

    assert result.tests == []
    assert result.readings == []
    assert decisions(result) == [
        ("DMT Data", "SDMT-01", run.REFUSED, layouts.HEADINGS_CONTRADICTED)
    ]


@pytest.mark.parametrize(
    ("heading", "unit", "told"),
    [
        ("DMTT_DPTH", "ft", "the depths are headed ft"),
        ("DMTT_APTB", "bar", "the corrected pressures are headed bar"),
    ],
)
def test_an_ags_test_whose_units_are_not_the_listed_ones_is_refused(
    tmp_path: Path, heading: str, unit: str, told: str
) -> None:
    groups = dict(synthetic.ags_groups("SDMT-01"))
    headings, units, rows = groups["DMTT"]
    at = headings.index(heading)
    groups["DMTT"] = (headings, (*units[:at], unit, *units[at + 1 :]), rows)

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    assert result.tests == [] and result.readings == []
    (row,) = result.sheets
    assert (row["decision"], row["reason"]) == (run.REFUSED, layouts.UNITS_NOT_KNOWN)
    assert told in row["notes"]


def test_an_ags_file_whose_headings_are_not_listed_is_refused(tmp_path: Path) -> None:
    groups = dict(synthetic.ags_groups("SDMT-01"))
    headings, units, rows = groups["DMTT"]
    groups["DMTT"] = (headings[:-7], units[:-7], [row[:-7] for row in rows])

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    assert result.tests == []
    (row,) = result.sheets
    assert (row["file_name"], row["sheet_name"]) == ("SDMT_5_AGS01.ags", "DMTT")
    assert (row["decision"], row["reason"]) == (run.REFUSED, layouts.HEADER_NOT_KNOWN)
    assert "DMTT_PTA" in row["notes"]


def test_no_result_holds_a_person_of_an_ags_file(tmp_path: Path) -> None:
    pd.DataFrame(
        {"nzgd_id": [5, 6], "Type": ["DMT", "DMT"], "InvestigationId": ["A", "B"]}
    ).to_csv(tmp_path / "index.csv", index=False)
    ags_record(tmp_path / "files", synthetic.ags_groups("SDMT-01"), 5)
    ags_record(tmp_path / "files", synthetic.point_groups("SDMT-02"), 6)

    out = extract(tmp_path, workers=1)

    assert list(out["tests"]["nzgd_id"]) == ["5", "6"]
    for name in OUTPUTS:
        written = (tmp_path / "out" / f"dilatometer_{name}.csv").read_text()
        assert not [person for person in synthetic.PEOPLE if person in written], name
    # The findings of an AGS file have no cell of a sheet.
    assert set(out["findings"]["row"]) == {""}
    assert set(out["findings"]["sheet_name"]) == {"DMTG"}


def test_calibrations_of_an_ags_file_headed_with_two_units_are_not_stored(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.point_groups("SDMT-01"))
    headings, units, rows = groups["DMTG"]
    at = headings.index("DMTG_BCVA")
    groups["DMTG"] = (headings, (*units[:at], "bar", "kPa", *units[at + 2 :]), rows)

    result = run.record_tests(ags_record(tmp_path, groups), "SDMT-01")

    (test,) = result.tests
    assert test["membrane_calibration_a_kpa"] is None
    assert test["notes"] == "the calibrations are headed bar and kPa: not stored"


def test_an_ags_file_cut_after_the_name_of_its_group_of_readings_is_reported(
    tmp_path: Path,
) -> None:
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT9001"))
    path = folder / "SDMT_5_AGS01.ags"
    # The file ends just after the line that names the group of readings.
    before, _after = path.read_text().split('"GROUP","DMTT"')
    path.write_text(before + '"GROUP","DMTT"\n')

    result = run.record_tests(folder, "SDMT9001")

    assert result.tests == []
    (row,) = result.sheets
    assert (row["file_name"], row["decision"]) == ("SDMT_5_AGS01.ags", run.UNREADABLE)
    assert row["reason"] == "the group DMTT has no row of headings"


def test_an_ags_file_that_cannot_be_told_to_its_headings_is_reported(
    tmp_path: Path,
) -> None:
    folder = ags_record(tmp_path, synthetic.ags_groups("SDMT9001"), version_3=True)
    path = folder / "SDMT_5_AGS01.ags"
    # A continuation line that continues no reading: right below the units.
    lines = path.read_text().splitlines()
    lines.insert(lines.index('"**DMTT"') + 3, '"<CONT>","more"')
    path.write_text("\r\n".join(lines))

    result = run.record_tests(folder, "SDMT9001")

    assert result.tests == []
    (row,) = result.sheets
    assert (row["file_name"], row["decision"]) == ("SDMT_5_AGS01.ags", run.UNREADABLE)
    assert "rows that are not read: CONT" in row["reason"]
