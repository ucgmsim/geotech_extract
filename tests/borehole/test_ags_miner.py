"""The AGS borehole miner with its paths and parameters passed explicitly."""

import builtins
import dataclasses
import math
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, groundwater, increments, results
from geotech_extract.files.records import read_index
from geotech_extract.parameters import BoreholeParameters
from tests.borehole import synthetic

RECORD = 7


def _naming(borehole: str) -> str:
    """Give the InvestigationId of the record, which names a borehole."""
    return f"Site A [{borehole}]"


def _index_naming(path: Path, borehole: str) -> Path:
    """Write an index whose InvestigationId for the record names a borehole."""
    return synthetic.write_index(
        path, [{"nzgd_id": RECORD, "InvestigationId": _naming(borehole)}]
    )


def _name_in(index: pd.DataFrame) -> str | None:
    """Give the record's InvestigationId in an index, as the AGS miner reads it."""
    return ags_miner.investigation_names(index).get(RECORD)


def test_the_names_are_those_of_the_index_file_as_the_stage_reads_it(
    tmp_path: Path,
) -> None:
    first = _index_naming(tmp_path / "first.csv", "BH01")
    second = _index_naming(tmp_path / "second.csv", "BH02")

    assert _name_in(read_index(first, empty_only=False)) == "Site A [BH01]"
    assert _name_in(read_index(second, empty_only=False)) == "Site A [BH02]"


def test_the_name_of_a_record_is_that_of_its_first_row_without_its_spaces() -> None:
    index = pd.DataFrame(
        {
            "nzgd_id": [RECORD, 8, 9, 10, 11, 11, 12, 12],
            "InvestigationId": [
                "  Site A [BH01] ",
                "",
                float("nan"),
                "   ",
                "first",
                "second",
                float("nan"),
                "after a missing one",
            ],
        }
    )

    names = ags_miner.investigation_names(index)

    assert names == {
        RECORD: "Site A [BH01]",
        8: None,
        9: None,
        # Spaces alone are no missing cell: the name is empty.
        10: "",
        11: "first",
        12: None,
    }
    assert names.get(13) is None


def test_an_index_without_names_gives_none() -> None:
    assert ags_miner.investigation_names(pd.DataFrame({"nzgd_id": [RECORD]})) == {}
    empty = pd.DataFrame(columns=pd.Index(["nzgd_id", "InvestigationId"]))
    assert _name_in(empty) is None


def test_the_borehole_mined_is_the_one_the_given_name_names(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    first = _naming("BH01")
    second = _naming("BH02")

    from_first = ags_miner.process_borehole(RECORD, ags_file, first, default_parameters)
    from_second = ags_miner.process_borehole(
        RECORD, ags_file, second, default_parameters
    )

    assert from_first.log_row["matched_LOCA_ID"] == "BH01"
    assert _depths(from_first.report) == [1.5, 3.0]
    assert from_second.log_row["matched_LOCA_ID"] == "BH02"
    assert _depths(from_second.report) == [4.5]


def test_mining_an_ags_file_writes_its_result_and_the_logs(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    name = _naming("BH01")
    results_dir = tmp_path / "records"
    log = tmp_path / "logs" / "ags_log.csv"
    warnings_dir = tmp_path / "ags_warnings"

    readings = tmp_path / "logs" / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        log,
        warnings_dir,
        readings,
        default_parameters,
    )

    assert synthetic.spt_reports(results_dir, "AGS") == [
        (RECORD, 72.0, 2.5, 100.0, 125.0, "Borehole_7.ags")
    ]
    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 1.5, 12, 12, "2,3/3,3,3,3"),
        (RECORD, 3.0, 25, 25, "4,5/6,6,6,7"),
    ]
    assert synthetic.soil_layers(results_dir, "AGS") == [
        (RECORD, 0.0, 2.0, "SAND"),
        (RECORD, 2.0, 5.0, "GRAVEL"),
    ]
    assert synthetic.density_layers(results_dir, "AGS") == [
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
            "repeated_spt_rows_left_out": 0,
        }
    ]


def test_each_file_has_a_row_of_what_was_extracted_from_it(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    whole = synthetic.write_two_borehole_ags(tmp_path / "7" / "Borehole_7.ags")
    # SPTs, soils and density terms, but no efficiency and no diameters.
    older = synthetic.write_old_format_ags(tmp_path / "5" / "Borehole_5.ags")
    # A file that gives nothing fails, and has a row all of zeros.
    nothing = tmp_path / "3" / "Borehole_3.ags"
    nothing.parent.mkdir()
    nothing.write_text("not an AGS file\n")
    warnings_dir = tmp_path / "ags_warnings"

    ags_miner.mine_borehole_log(
        [
            (RECORD, whole, _naming("BH01")),
            (5, older, _naming("BH301")),
            (3, nothing, None),
        ],
        tmp_path / "records",
        tmp_path / "ags_log.csv",
        warnings_dir,
        tmp_path / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert [path.name for path in warnings_dir.iterdir()] == [
        "all_spt_ags_extraction_status.csv"
    ]
    assert (warnings_dir / "all_spt_ags_extraction_status.csv").read_text() == (
        "nzgd_id,file_name,extracted_spt_measurements,extracted_soil_measurements,"
        "extracted_density_measurements,extracted_efficiency,extracted_diameter,"
        "extracted_casing_diameter,repeated_spt_rows_left_out\n"
        "3,Borehole_3.ags,0,0,0,0,0,0,0\n"
        "5,Borehole_5.ags,1,1,1,0,0,0,0\n"
        "7,Borehole_7.ags,1,1,1,1,1,1,0\n"
    )


def test_a_run_without_ags_files_writes_the_status_file_with_its_header_alone(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    """As the log is written: a run of fewer records writes every file of the whole run."""
    warnings_dir = tmp_path / "ags_warnings"

    ags_miner.mine_borehole_log(
        [],
        tmp_path / "records",
        tmp_path / "ags_log.csv",
        warnings_dir,
        tmp_path / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert [path.name for path in warnings_dir.iterdir()] == [
        "all_spt_ags_extraction_status.csv"
    ]
    assert (warnings_dir / "all_spt_ags_extraction_status.csv").read_text() == (
        ",".join(ags_miner.STATUS_COLUMNS) + "\n"
    )
    assert (tmp_path / "ags_log.csv").read_text() == (
        ",".join(ags_miner.LOG_COLUMNS) + "\n"
    )


def test_worker_processes_use_the_parameters_they_are_given(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    name = _naming("BH01")
    results_dir = tmp_path / "records"
    # The file gives BH01 a groundwater level of 2.5 m, and its soil
    # descriptions hold "silty", which is not a density word by default.
    parameters = dataclasses.replace(
        default_parameters, density_related_keywords=("silty",), max_allowed_gwl=2
    )

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "ags_groundwater_readings.csv",
        parameters,
    )

    assert [row[2] for row in synthetic.spt_reports(results_dir, "AGS")] == [None]
    assert synthetic.density_layers(results_dir, "AGS") == [(RECORD, 0.0, 2.0, "silty")]


def test_the_groundwater_depth_is_the_earliest_usable_reading_of_the_borehole(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    name = _naming("BH01")

    result = ags_miner.process_borehole(RECORD, ags_file, name, default_parameters)

    assert result.report.measured_gwl_m == 4.1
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
    name = _naming("BH02")

    # The drilling progress group holds rows of BH01 only.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = ags_miner.process_borehole(RECORD, ags_file, name, default_parameters)

    assert result.report.measured_gwl_m == 0.8
    assert [
        (row["source"], row["raw_value"], row["adoption_basis"])
        for row in result.groundwater_rows
    ] == [("WSTG_DPTH", "0.80", "only usable reading")]
    assert result.groundwater_rows[0]["hole_depth_m"] == 12.0
    assert result.log_row["matched_LOCA_ID"] == "BH02"
    assert result.log_row["warning_no_match"] is False
    assert not [
        warning
        for warning in caught
        if "this is said once for a file" in str(warning.message)
    ]


def _two_holes_file(path: Path, spt_hole: str, diameter_hole: str) -> Path:
    """Write a file that logs BH1 and HA1; its SPTs and diameter name one hole."""
    lines = (
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
        '"UNIT","","m","m",""',
        '"TYPE","ID","2DP","2DP","X"',
        '"DATA","BH1","0.00","3.00","Firm SILT"',
        '"DATA","HA1","0.00","1.00","Loose SAND"',
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL"',
        '"UNIT","","m","",""',
        '"TYPE","ID","2DP","X","X"',
        f'"DATA","{spt_hole}","1.50","12","12"',
        f'"DATA","{spt_hole}","3.00","18","18"',
        '"GROUP","HDIA"',
        '"HEADING","LOCA_ID","HDIA_DPTH","HDIA_DIAM"',
        '"UNIT","","m","mm"',
        '"TYPE","ID","2DP","0DP"',
        f'"DATA","{diameter_hole}","3.00","100"',
        "",
    )
    path.write_bytes("\r\n".join(lines).encode("ascii"))
    return path


def test_a_file_that_cannot_be_mined_says_that_the_record_gets_nothing_from_it(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The GEOL group lacks GEOL_DESC, which the miner needs.
    lines = (
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE"',
        '"UNIT","","m","m"',
        '"TYPE","ID","2DP","2DP"',
        '"DATA","BH01","0.00","4.00"',
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL"',
        '"UNIT","","m","",""',
        '"TYPE","ID","2DP","X","X"',
        '"DATA","BH01","1.50","12","12"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result, status = ags_miner.process_borehole_no_exceptions(
            (RECORD, ags_file, _naming("BH01")), default_parameters
        )

    assert result is None
    assert status["extracted_spt_measurements"] == 0
    [failed] = [
        str(warning.message)
        for warning in caught
        if "could not be mined" in str(warning.message)
    ]
    assert failed.startswith(
        f"Record {RECORD}: its AGS file could not be mined (KeyError: "
    )
    assert "Nothing of it is kept" in failed
    assert ags_file.name not in failed


def _said(caught: list[warnings.WarningMessage], words: str) -> str:
    """The one warning of the record that holds the words."""
    [said] = [
        str(warning.message)
        for warning in caught
        if str(warning.message).startswith(f"Record {RECORD}:")
        and words in str(warning.message)
    ]
    return said


def test_a_file_of_several_holes_for_a_record_without_a_name_says_so(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The SPTs are of BH01 and the layers of BH02: the file names two holes,
    # though no group names more than one, and the record has no name.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"',
        '"UNIT","","m",""',
        '"TYPE","ID","2DP","X"',
        '"DATA","BH01","1.50","12"',
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
        '"UNIT","","m","m",""',
        '"TYPE","ID","2DP","2DP","X"',
        '"DATA","BH02","0.00","2.00","Loose SAND"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result, status = ags_miner.process_borehole_no_exceptions(
            (RECORD, ags_file, None), default_parameters
        )

    said = _said(caught, "no investigation name")
    assert said == (
        f"Record {RECORD}: its AGS file names more than one hole, and the record "
        "has no investigation name to find its own hole by. So a group of the "
        "file gives the record nothing, and other groups that name a hole may "
        "give it nothing too (this is said once for a file): the record may "
        "lack SPT tests, soil layers or diameters. Read its row in "
        "results/spt/ags_log.csv, written where anything of the file is kept; "
        "where nothing is kept, a later warning says that the file could not "
        "be mined."
    )
    assert ags_file.name not in said
    # Neither group gives the record anything: nothing is left of the file,
    # so it has no row in the log, and the later warning says so.
    assert result is None
    assert status["extracted_spt_measurements"] == 0
    assert _said(caught, "its AGS file could not be mined")


def test_a_group_of_several_holes_where_the_miner_looked_for_none_says_so(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The SPTs and the layers are of BH01 alone, so the miner looks for no
    # hole in the name, though it names BH01; the diameters name two holes.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"',
        '"UNIT","","m",""',
        '"TYPE","ID","2DP","X"',
        '"DATA","BH01","1.50","12"',
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
        '"UNIT","","m","m",""',
        '"TYPE","ID","2DP","2DP","X"',
        '"DATA","BH01","0.00","2.00","Loose SAND"',
        '"GROUP","HDIA"',
        '"HEADING","LOCA_ID","HDIA_DPTH","HDIA_DIAM"',
        '"UNIT","","m","mm"',
        '"TYPE","ID","2DP","0DP"',
        '"DATA","BH01","5.00","100"',
        '"DATA","BH02","5.00","150"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    said = _said(caught, "has not found which is the record's own")
    assert said == (
        f"Record {RECORD}: its AGS file names more than one hole, and the miner "
        "has not found which is the record's own. (It looks for it in the "
        "record's investigation name only where the ISPT and GEOL groups "
        "together name more than one hole.) So a group of the file gives the "
        "record nothing, and other groups that name a hole may give it nothing "
        "too (this is said once for a file): the record may lack SPT tests, "
        "soil layers or diameters. Read its row in results/spt/ags_log.csv, "
        "written where anything of the file is kept; where nothing is kept, a "
        "later warning says that the file could not be mined. If the row is "
        "there and has_multiple_LOCA_ID is True in it, the comment above "
        "_try_context_based_match in geotech_extract/borehole/ags_miner.py says "
        "how to teach the miner a name."
    )
    assert ags_file.name not in said
    assert result.log_row["has_multiple_LOCA_ID"] is False
    # The SPTs are kept; the group of the diameters gives nothing.
    assert _depths(result.report) == [1.5]
    assert result.report.borehole_diameter_mm is None


def test_a_group_that_names_only_another_borehole_gives_the_record_nothing(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The record is HA1, a hand auger beside BH1. The SPTs and the diameter
    # of the file are BH1's alone.
    ags_file = _two_holes_file(tmp_path / "Borehole_7.ags", "BH1", "BH1")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("HA1"), default_parameters
        )

    said = _said(caught, "but not the record's own hole")
    assert said == (
        f"Record {RECORD}: a group of its AGS file names another hole, or other "
        "holes, under LOCA_ID, but not the record's own hole. The record gets "
        "no rows from that group, nor from another such group (this is said "
        "once for a file): it may lack SPT tests, soil layers or diameters. Its "
        "row in results/spt/ags_log.csv, written where anything of the file is "
        "kept, names the record's hole under matched_LOCA_ID."
    )
    # The hole is text of the file, and part of the investigation name: the
    # warning sends the reader to the log for it.
    assert "HA1" not in said
    assert result.log_row["matched_LOCA_ID"] == "HA1"
    assert result.report.tests == ()
    assert result.report.borehole_diameter_mm is None
    assert _soil_types(result.report) == [("SAND",)]


def test_a_group_that_names_only_the_records_borehole_is_taken_whole(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = _two_holes_file(tmp_path / "Borehole_7.ags", "HA1", "HA1")

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("HA1"), default_parameters
    )

    assert _depths(result.report) == [1.5, 3.0]
    assert result.report.borehole_diameter_mm == 100.0


def test_a_file_of_two_exports_joined_gives_the_record_its_own_borehole(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # Two exports of one project joined in one AGS 4 file, each with its
    # groups (python_ags4 refuses the file for its groups written twice): the
    # groups of both are read, so the file names two boreholes and the
    # record BH01 is given its own SPT and layer, not those of BH02.
    def export(hole: str, depth: str, blows: str, layer: str) -> list[str]:
        return [
            '"GROUP","PROJ"',
            '"HEADING","PROJ_ID"',
            '"UNIT",""',
            '"TYPE","ID"',
            '"DATA","P1"',
            '"GROUP","ISPT"',
            '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN"',
            '"UNIT","","m",""',
            '"TYPE","ID","2DP","X"',
            f'"DATA","{hole}","{depth}","{blows}"',
            '"GROUP","GEOL"',
            '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
            '"UNIT","","m","m",""',
            '"TYPE","ID","2DP","2DP","X"',
            f'"DATA","{hole}","0.00","5.00","{layer}"',
        ]

    ags_file = tmp_path / "Borehole_7.ags"
    lines = [
        *export("BH01", "1.50", "12", "Loose SAND"),
        *export("BH02", "4.50", "40", "Dense GRAVEL"),
        "",
    ]
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    assert result.log_row["has_multiple_LOCA_ID"] is True
    assert result.log_row["matched_LOCA_ID"] == "BH01"
    assert _depths(result.report) == [1.5]
    assert _soil_types(result.report) == [("SAND",)]


def test_mining_writes_every_reading_to_the_groundwater_report(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    other_record = 5
    first_file = synthetic.write_water_ags(tmp_path / "7" / "Borehole_7.ags")
    second_file = synthetic.write_water_ags(tmp_path / "5" / "Borehole_5.ags")
    results_dir = tmp_path / "records"
    readings = tmp_path / "spt" / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [
            (RECORD, first_file, "Site A [BH01]"),
            (other_record, second_file, "Site A [BH02]"),
        ],
        results_dir,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        readings,
        default_parameters,
    )

    assert [(row[0], row[2]) for row in synthetic.spt_reports(results_dir, "AGS")] == [
        (other_record, 0.8),
        (RECORD, 4.1),
    ]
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
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_water_ags(tmp_path / "Borehole_7.ags")
    content = ags_file.read_bytes()
    without_water = content[: content.index(b'"GROUP","WSTG"')]
    ags_file.write_bytes(without_water.replace(b'"75.00"', b'""'))
    name = _naming("BH01")
    results_dir = tmp_path / "records"
    readings = tmp_path / "ags_groundwater_readings.csv"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "ags_log.csv",
        tmp_path / "ags_warnings",
        readings,
        default_parameters,
    )

    assert [row[2] for row in synthetic.spt_reports(results_dir, "AGS")] == [None]
    assert readings.read_text().splitlines() == [",".join(groundwater.REPORT_COLUMNS)]


def test_an_older_format_file_gives_its_earliest_dated_reading(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_old_format_ags(tmp_path / "Borehole_7.ags")
    name = _naming("BH301")

    result = ags_miner.process_borehole(RECORD, ags_file, name, default_parameters)

    assert _depths(result.report) == [1.5]
    assert result.report.measured_gwl_m == 2.1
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
    name = _naming("BH01")

    def fail(*arguments: object) -> None:
        raise ValueError("two location columns")

    monkeypatch.setattr(groundwater, "groundwater_level", fail)

    with pytest.warns(UserWarning, match="water readings") as caught:
        result = ags_miner.process_borehole(RECORD, ags_file, name, default_parameters)

    assert _said(caught.list, "water readings") == (
        f"Record {RECORD}: the water readings of its AGS file could not be read "
        "(two location columns); the record gets no groundwater depth from it"
    )
    assert _depths(result.report) == [1.5, 3.0]
    assert result.report.measured_gwl_m is None
    assert result.groundwater_rows == []


def test_an_error_of_the_water_readings_that_names_the_file_is_said_without_it(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file's name can hold a person's name: the warning says "the file"."""
    ags_file = synthetic.write_water_ags(tmp_path / "Made Up Name 7.ags")

    def fail(*arguments: object) -> None:
        raise ValueError(f"cannot read {ags_file}, nor {ags_file.name} alone")

    monkeypatch.setattr(groundwater, "groundwater_level", fail)

    with pytest.warns(UserWarning, match="water readings") as caught:
        ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    said = _said(caught.list, "water readings")
    assert "(cannot read the file, nor the file alone)" in said
    assert ags_file.name not in said
    assert str(tmp_path) not in said


def test_a_file_without_a_diameter_says_so_by_the_record_and_names_no_file(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    """The warning goes to the screen and the log: it names the record alone."""
    ags_file = synthetic.write_spt_ags(
        tmp_path / "Made Up Name 7.ags", [("1.50", "", "17", "17", "", *[""] * 12)]
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    assert _said(caught, "gives no diameter") == (
        f"Record {RECORD}: its AGS file gives no diameter of the record's hole "
        "(no HDIA_DIAM that is a number other than 0)"
    )
    assert _said(caught, "gives no casing diameter") == (
        f"Record {RECORD}: its AGS file gives no casing diameter of the record's "
        "hole (no CDIA_DIAM that is a number other than 0)"
    )
    assert not [
        warning
        for warning in caught
        if ags_file.name in str(warning.message)
        or str(tmp_path) in str(warning.message)
    ]


def test_an_efficiency_of_a_few_percent_in_an_ags_file_is_not_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    # BH01's energy ratio becomes 4 per cent.
    ags_file.write_bytes(ags_file.read_bytes().replace(b'"72"', b'"4"'))
    name = _naming("BH01")
    results_dir = tmp_path / "records"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    ((_, stored_efficiency, *_),) = synthetic.spt_reports(results_dir, "AGS")
    assert stored_efficiency is None
    assert len(synthetic.spt_tests(results_dir, "AGS")) == 2


def _stored_efficiency_of_ags(
    tmp_path: Path,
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
    name = _naming("BH01")
    results_dir = tmp_path / "records"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        parameters,
    )

    ((_, stored_efficiency, *_),) = synthetic.spt_reports(results_dir, "AGS")
    return stored_efficiency


def test_an_ags_file_is_read_once_for_its_tables_and_its_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    # No ISPT_ERAT: the efficiency is looked for in the text of the file.
    ags_file.write_bytes(
        ags_file.read_bytes()
        .replace(b'"72"', b'""')
        .replace(b"Very dense sandy GRAVEL", b"GRAVEL. SPT hammer energy ratio 85%.")
    )
    read_bytes, open_ = Path.read_bytes, builtins.open
    reads: list[str] = []

    def read_and_remove(path: Path) -> bytes:
        reads.append("read_bytes")
        content = read_bytes(path)
        # Any second read of the file would now fail.
        path.unlink()
        return content

    def counted_open(file: object, *arguments: Any, **options: Any) -> Any:
        if str(file) == str(ags_file):
            reads.append("open")
        return open_(file, *arguments, **options)  # ty: ignore[no-matching-overload]

    monkeypatch.setattr(Path, "read_bytes", read_and_remove)
    monkeypatch.setattr(builtins, "open", counted_open)

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    assert reads == ["read_bytes"]
    assert not ags_file.exists()
    assert result.report.hammer_efficiency_percent == 85.0
    assert _depths(result.report) == [1.5, 3.0]


def test_the_hammer_efficiency_of_the_tests_is_taken_before_that_of_the_text(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The tests of BH01 give 72 per cent under ISPT_ERAT; the text gives 85.
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    ags_file.write_bytes(
        ags_file.read_bytes().replace(
            b"Very dense sandy GRAVEL", b"GRAVEL. SPT hammer energy ratio 85%."
        )
    )

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    assert result.report.hammer_efficiency_percent == 72.0


def test_the_hammer_efficiency_is_read_where_no_encoding_of_the_file_is_detected(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The text is then read as the reader of the tables reads it: UTF-8, a
    # replacement for each byte that is not, such as the one beside the label.
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    ags_file.write_bytes(
        ags_file.read_bytes()
        .replace(b'"72"', b'""')
        .replace(
            b"Very dense sandy GRAVEL", b"GRAVEL\xb0. SPT hammer energy ratio 85%."
        )
    )
    monkeypatch.setattr(
        ags_miner.chardet,
        "detect",
        lambda data: {"encoding": None, "confidence": 0.0, "language": None},
    )

    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        warnings.filterwarnings("ignore", "No (casing )?diameter", UserWarning)
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    assert result.report.hammer_efficiency_percent == 85.0


def test_a_ratio_in_a_soil_description_of_an_ags_file_is_not_the_hammer_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    stored = _stored_efficiency_of_ags(
        tmp_path,
        default_parameters,
        {b"Loose silty SAND": b"SANDSTONE (65%), high ratio of broken faces"},
    )

    assert stored is None


def test_the_hammer_efficiency_of_an_ags_file_is_read_past_another_ratio(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    stored = _stored_efficiency_of_ags(
        tmp_path,
        default_parameters,
        {
            b"Loose silty SAND": b"SANDSTONE (65%), high ratio of broken faces",
            b"Very dense sandy GRAVEL": b"GRAVEL. SPT hammer energy ratio 85%.",
        },
    )

    assert stored == 85.0


def test_a_percentage_far_from_the_hammers_label_in_an_ags_file_is_not_its_efficiency(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The log names the hammer's efficiency without giving it; the only
    # percentage of the file is in a soil description far below.
    stored = _stored_efficiency_of_ags(
        tmp_path,
        default_parameters,
        {
            b"Loose silty SAND": b"SAND. SPT hammer efficiency not known",
            b"Stiff CLAY": b"CLAY " + b"with a trace of fine sand " * 10 + b"(65%)",
        },
    )

    assert stored is None


def _mine_increments(
    tmp_path: Path,
    parameters: BoreholeParameters,
    with_the_test_that_has_its_n: bool = True,
) -> tuple[Path, Path]:
    """Mine the file of SPTs by increment; return the results and the report."""
    ags_file = synthetic.write_increments_ags(
        tmp_path / "Borehole_7.ags", with_the_test_that_has_its_n
    )
    name = _naming("BH01")
    results_dir = tmp_path / "records"
    report = tmp_path / "logs" / "ags_spt_increments.csv"
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        parameters,
        increments_path=report,
    )
    return results_dir, report


def test_an_spt_given_only_by_increment_gets_the_blows_of_its_main_drive(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    results_dir, _ = _mine_increments(tmp_path, default_parameters)

    assert synthetic.spt_tests(results_dir, "AGS") == [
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
    default_parameters: BoreholeParameters,
) -> None:
    results_dir, _ = _mine_increments(
        tmp_path,
        default_parameters,
        with_the_test_that_has_its_n=False,
    )

    assert [row[1:4] for row in synthetic.spt_tests(results_dir, "AGS")] == [
        (1.5, 16, 16),
        (3.0, 52, None),
        (4.5, None, None),
    ]


def test_each_spt_read_from_its_increments_is_listed_in_a_report(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    _, report = _mine_increments(tmp_path, default_parameters)

    rows = pd.read_csv(report, keep_default_na=False).to_dict("records")
    assert rows == [
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 1.5,
            "reason": "the file gives no totals",
            "ISPT_MAIN_in_file": "",
            "ISPT_NVAL_in_file": "",
            "increment_blows": "2,2,3,4,4,5",
            "increment_penetrations_mm": "75,75,75,75,75,75",
            "main_drive_blows": "16",
            "main_drive_penetration_mm": "300.0",
            "n_value": "16",
            "outcome": "complete main drive: its blows are the N value",
        },
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 3.0,
            "reason": "the file gives no totals",
            "ISPT_MAIN_in_file": "",
            "ISPT_NVAL_in_file": "",
            "increment_blows": "11,14,15,17,20",
            "increment_penetrations_mm": "75,75,75,75,75",
            "main_drive_blows": "52",
            "main_drive_penetration_mm": "225.0",
            "n_value": "",
            "outcome": "main drive stopped short: its blows are not an N value",
        },
        {
            "nzgd_id": RECORD,
            "AGS_file_name": "Borehole_7.ags",
            "depth_m": 4.5,
            "reason": "the file gives no totals",
            "ISPT_MAIN_in_file": "",
            "ISPT_NVAL_in_file": "",
            "increment_blows": "8,50",
            "increment_penetrations_mm": "75,70",
            "main_drive_blows": "",
            "main_drive_penetration_mm": "",
            "n_value": "",
            "outcome": "stopped before the main drive: no blows of one",
        },
    ]


_SIX_OF_75 = ("75",) * 6


def _mine_spts(
    tmp_path: Path,
    parameters: BoreholeParameters,
    tests: Sequence[Sequence[str]],
) -> tuple[Path, Path]:
    """Mine a file that logs BH01 with the given SPTs; return the results and the report."""
    ags_file = synthetic.write_spt_ags(tmp_path / "Borehole_7.ags", tests)
    name = _naming("BH01")
    results_dir = tmp_path / "records"
    report = tmp_path / "logs" / "ags_spt_increments.csv"
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        parameters,
        increments_path=report,
    )
    return results_dir, report


# A borehole whose file gives the number of increments driven as its totals:
# 2 of seating and 4 of the main drive, 3 where the main drive was stopped in
# its third, none where the test was stopped in the seating drive.
_TOTALS_THAT_COUNT_INCREMENTS = [
    ("1.50", "2", "4", "", "", "1", "1", "2", "2", "1", "2", *_SIX_OF_75),
    ("3.00", "2", "4", "", "", "3", "6", "7", "12", "8", "7", *_SIX_OF_75),
    # Stopped 35 mm into the third increment of the main drive.
    (
        "4.50",
        "2",
        "3",
        "",
        "",
        *("10", "15", "20", "21", "9", ""),
        *("75", "75", "75", "75", "35", ""),
    ),
    # The file gives this test its N value: a refusal, written as 50.
    (
        "6.00",
        "2",
        "4",
        "50",
        "N=50+",
        *("5", "12", "11", "18", "20", "12"),
        *("75", "75", "75", "75", "75", "45"),
    ),
    # Stopped in the seating drive.
    (
        "7.50",
        "2",
        "0",
        "50",
        "",
        "25",
        "50",
        "",
        "",
        "",
        "",
        "75",
        "65",
        "",
        "",
        "",
        "",
    ),
    # Four blows in four increments: the same number either way.
    ("9.00", "2", "4", "", "", "1", "1", "1", "1", "1", "1", *_SIX_OF_75),
]


def test_totals_that_count_increments_are_replaced_by_the_blows_of_the_increments(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    results_dir, _ = _mine_spts(
        tmp_path, default_parameters, _TOTALS_THAT_COUNT_INCREMENTS
    )

    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 1.5, 7, 7, None),
        (RECORD, 3.0, 34, 34, None),
        # A main drive of 185 mm: its blows, and no N value.
        (RECORD, 4.5, 50, None, None),
        # The N value the file gives is kept beside the blows of 270 mm.
        (RECORD, 6.0, 61, 50, "N=50+"),
        # No main drive: no blows of one, not the 0 of the file.
        (RECORD, 7.5, None, 50, None),
        (RECORD, 9.0, 4, 4, None),
    ]


def test_each_total_that_was_not_taken_is_listed_in_the_report(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    _, report = _mine_spts(tmp_path, default_parameters, _TOTALS_THAT_COUNT_INCREMENTS)

    rows = pd.read_csv(report, keep_default_na=False, dtype=str)
    assert set(rows["reason"]) == {"ISPT_MAIN of the file counts increments, not blows"}
    columns = [
        "depth_m",
        "ISPT_MAIN_in_file",
        "ISPT_NVAL_in_file",
        "main_drive_blows",
        "n_value",
        "outcome",
    ]
    whole = "complete main drive: its blows are the N value"
    short = "main drive stopped short: its blows are not an N value"
    assert rows[columns].to_numpy().tolist() == [
        ["1.5", "4", "", "7", "7", whole],
        ["3.0", "4", "", "34", "34", whole],
        ["4.5", "3", "", "50", "", short],
        # The N value of the file is what is stored for this test.
        ["6.0", "4", "50", "61", "", short],
        ["7.5", "0", "50", "", "", "stopped before the main drive: no blows of one"],
        ["9.0", "4", "", "4", "4", whole],
    ]


def test_a_total_of_half_the_main_drive_is_replaced_by_the_blows_of_both_halves(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Blows by 150 mm in the first, third and fifth columns; the file gives
    # the blows of the third alone as the blows of the main drive.
    results_dir, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            ("1.50", "4", "6", "16", "N=16", "4", "", "6", "", "10", "", *_SIX_OF_75),
            (
                "3.00",
                "20",
                "16",
                "31",
                "N=31",
                "20",
                "",
                "16",
                "",
                "15",
                "",
                *_SIX_OF_75,
            ),
            # The second half went 100 mm: the file writes the refusal as 50.
            (
                "4.50",
                "13",
                "32",
                "50",
                "",
                *("13", "", "32", "", "18", ""),
                *("75", "75", "75", "75", "100", ""),
            ),
            # Stopped in the first half: its blows are the blows of the drive.
            (
                "6.00",
                "29",
                "50",
                "50",
                "",
                *("29", "", "50", "", "", ""),
                *("75", "75", "110", "", "", ""),
            ),
        ],
    )

    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 1.5, 16, 16, "N=16"),
        (RECORD, 3.0, 31, 31, "N=31"),
        (RECORD, 4.5, 50, 50, None),
        (RECORD, 6.0, 50, 50, None),
    ]
    rows = pd.read_csv(report, keep_default_na=False, dtype=str)
    assert rows[
        ["depth_m", "reason", "ISPT_MAIN_in_file", "main_drive_blows"]
    ].to_numpy().tolist() == [
        ["1.5", "ISPT_MAIN of the file is the blows of half the main drive", "6", "16"],
        [
            "3.0",
            "ISPT_MAIN of the file is the blows of half the main drive",
            "16",
            "31",
        ],
        [
            "4.5",
            "ISPT_MAIN of the file is the blows of half the main drive",
            "32",
            "50",
        ],
    ]


def test_a_half_total_without_an_n_value_gets_the_one_of_the_increments(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    results_dir, _ = _mine_spts(
        tmp_path,
        default_parameters,
        [
            ("12.00", "9", "14", "", "", "9", "", "14", "", "18", "", *_SIX_OF_75),
            # No penetrations: three figures are of 150 mm each.
            ("13.50", "5", "7", "16", "", "5", "", "7", "", "9", "", *[""] * 6),
        ],
    )

    assert [row[1:4] for row in synthetic.spt_tests(results_dir, "AGS")] == [
        (12.0, 32, 32),
        (13.5, 16, 16),
    ]


def test_totals_that_are_lengths_are_replaced_by_the_blows_of_the_increments(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The lengths of the two drives in millimetres as their blows.
    results_dir, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            ("1.50", "150", "300", "6", "", "1", "1", "1", "2", "1", "2", *_SIX_OF_75),
            (
                "3.00",
                "150",
                "300",
                "43",
                "",
                "7",
                "10",
                "9",
                "10",
                "11",
                "13",
                *_SIX_OF_75,
            ),
            # The main drive was stopped after 130 mm.
            (
                "4.50",
                "150",
                "130",
                "50",
                "",
                *("15", "18", "21", "29", "", ""),
                *("75", "75", "75", "55", "", ""),
            ),
            # A test without increments: its total is still a length.
            ("6.00", "150", "75", "14", "", *[""] * 6, "75", "75", "75", "", "", ""),
        ],
    )

    assert [row[1:4] for row in synthetic.spt_tests(results_dir, "AGS")] == [
        (1.5, 6, 6),
        (3.0, 43, 43),
        (4.5, 50, 50),
        (6.0, None, 14),
    ]
    rows = pd.read_csv(report, keep_default_na=False, dtype=str)
    assert set(rows["reason"]) == {"ISPT_MAIN of the file is a length, not blows"}
    assert rows[["depth_m", "ISPT_MAIN_in_file", "outcome"]].to_numpy().tolist()[
        -1
    ] == [
        "6.0",
        "75",
        "not read: the test has no increments",
    ]


def test_a_zero_for_a_test_that_was_refused_is_not_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    results_dir, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            (
                "1.50",
                "5",
                "16",
                "16",
                "N=16",
                "2",
                "3",
                "3",
                "4",
                "4",
                "5",
                *_SIX_OF_75,
            ),
            # The sampler sank: a main drive that took no blows.
            ("3.00", "1", "0", "0", "N=0", "1", "0", "0", "0", "0", "0", *_SIX_OF_75),
            # Stopped 60 mm into the seating drive; the file gives no N value.
            (
                "4.50",
                "",
                "0",
                "",
                "26/60mm N=50+",
                *("26", "", "", "", "", ""),
                *("60", "", "", "", "", ""),
            ),
            # The seating drive took 50 blows; the file gives the N value of
            # a refusal.
            (
                "6.00",
                "50",
                "0",
                "50",
                "",
                *("20", "30", "0", "0", "0", "0"),
                *("75", "75", "0", "0", "0", "0"),
            ),
            # No blows were written down: only the reported result tells.
            (
                "7.50",
                "",
                "0",
                "",
                "(/0mm) N* = 50+",
                *[""] * 6,
                "0",
                "",
                "0",
                "0",
                "",
                "",
            ),
        ],
    )

    # No main drive: no blows of one, not the 0 of the file; the test is
    # reported refused, and what the file reports is kept as written.
    refused = results.REFUSED
    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 1.5, 16, 16, "N=16"),
        # The blows of a main drive that was driven: none.
        (RECORD, 3.0, 0, 0, "N=0"),
        (RECORD, 4.5, None, None, refused),
        (RECORD, 6.0, None, 50, refused),
        (RECORD, 7.5, None, None, refused),
    ]
    (result,) = results.read(results_dir, "AGS")
    assert result.tests["reported_as_written"].tolist() == [
        "N=16",
        "N=0",
        "26/60mm N=50+",
        None,
        "(/0mm) N* = 50+",
    ]
    rows = pd.read_csv(report, keep_default_na=False, dtype=str)
    columns = [
        "depth_m",
        "reason",
        "ISPT_MAIN_in_file",
        "ISPT_NVAL_in_file",
        "main_drive_blows",
        "n_value",
        "outcome",
    ]
    reason = "ISPT_MAIN of the file is 0 for a test that was refused"
    stopped = "stopped before the main drive: no blows of one"
    assert rows[columns].to_numpy().tolist() == [
        ["4.5", reason, "0", "", "", "", stopped],
        ["6.0", reason, "0", "50", "", "", stopped],
        ["7.5", reason, "0", "", "", "", "not read: the test has no increments"],
    ]


def test_a_borehole_whose_every_test_was_refused_keeps_its_tests(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Two tests in rock, both stopped in the seating drive. The file gives
    # 0 for each main drive and no N value: no number is left to store.
    results_dir, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            (
                "6.50",
                "",
                "0",
                "",
                "(50/90mm) N* = 50+",
                *("50", "", "", "", "", ""),
                *("90", "", "", "", "", ""),
            ),
            (
                "8.00",
                "",
                "0",
                "",
                "(26/0mm) N* = 50+",
                *("26", "", "", "", "", ""),
                *("0", "", "", "", "", ""),
            ),
        ],
    )

    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 6.5, None, None, results.REFUSED),
        (RECORD, 8.0, None, None, results.REFUSED),
    ]
    assert len(pd.read_csv(report)) == 2


def test_a_zero_of_a_refusal_is_emptied_in_a_file_without_n_values() -> None:
    tests = pd.DataFrame(
        {
            "ISPT_TOP": ["6.50"],
            "ISPT_MAIN": ["0"],
            "ISPT_INC1": ["26"],
            "ISPT_PEN1": ["60"],
        }
    )

    read, rows = ags_miner._with_counts_from_increments(tests)

    assert read["ISPT_MAIN"].tolist() == [""]
    assert "ISPT_NVAL" not in read.columns
    assert [row["reason"] for row in rows] == [
        "ISPT_MAIN of the file is 0 for a test that was refused"
    ]


def test_each_test_is_read_from_its_own_increments_whatever_the_labels_of_the_rows() -> (
    None
):
    # Two rows under one label, as a table put together from several has.
    tests = pd.DataFrame(
        {
            "ISPT_TOP": ["1.50", "3.00", "4.50"],
            "ISPT_MAIN": ["", "", ""],
            "ISPT_NVAL": ["", "", ""],
            **{
                f"ISPT_INC{place}": list(blows)
                for place, blows in enumerate(
                    zip(
                        ("1", "1", "2", "2", "1", "2"),
                        ("3", "6", "7", "12", "8", "7"),
                        ("2", "2", "3", "4", "4", "5"),
                        strict=True,
                    ),
                    start=1,
                )
            },
            **{f"ISPT_PEN{place}": ["75"] * 3 for place in range(1, 7)},
        },
        index=pd.Index([0, 0, 1]),
    )

    read, rows = ags_miner._with_counts_from_increments(tests)

    assert read["ISPT_MAIN"].tolist() == ["7", "34", "16"]
    assert [row["main_drive_blows"] for row in rows] == [7, 34, 16]


def test_totals_are_kept_where_it_is_the_increments_that_are_wrong(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A file whose fourth increment is a copy of its third, while its totals
    # and its reported results are right.
    results_dir, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            (
                "1.50",
                "8",
                "20",
                "20",
                "3, 5, 5, 6, 5, 4   N=20",
                *("3", "5", "5", "5", "5", "4"),
                *_SIX_OF_75,
            ),
            (
                "3.00",
                "4",
                "14",
                "14",
                "2, 2, 2, 3, 4, 5   N=14",
                *("2", "2", "2", "2", "4", "5"),
                *_SIX_OF_75,
            ),
            (
                "4.50",
                "5",
                "22",
                "22",
                "2, 3, 5, 6, 6, 5   N=22",
                *("2", "3", "5", "5", "6", "5"),
                *_SIX_OF_75,
            ),
        ],
    )

    assert [row[1:4] for row in synthetic.spt_tests(results_dir, "AGS")] == [
        (1.5, 20, 20),
        (3.0, 14, 14),
        (4.5, 22, 22),
    ]
    assert pd.read_csv(report).empty


def test_tests_with_only_their_reported_result_are_still_stored(
    tmp_path: Path,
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
    name = _naming("BH01")
    results_dir = tmp_path / "records"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, name)],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert synthetic.spt_tests(results_dir, "AGS") == [
        (RECORD, 1.5, None, None, "N=R"),
        (RECORD, 3.0, None, None, "50 for 75mm"),
    ]


def test_a_file_whose_only_test_has_no_depth_gives_no_result(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The one SPT row reports a result but gives no depth: no test can be
    # stored, so the file gives nothing, as one with no SPT at all does.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL","ISPT_REP"',
        '"UNIT","","m","","",""',
        '"TYPE","ID","2DP","X","X","X"',
        '"DATA","BH01","","","","N*=R"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with pytest.raises(ValueError, match="No meaningful data"):
        ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )


def test_a_test_without_a_depth_stays_beside_tests_with_one(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Beside a test with a depth, the one without stays in the result, for
    # the database to leave out and count, as before.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL","ISPT_REP"',
        '"UNIT","","m","","",""',
        '"TYPE","ID","2DP","X","X","X"',
        '"DATA","BH01","","","","N*=R"',
        '"DATA","BH01","1.50","12","12",""',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    assert _depths(result.report) == [None, 1.5]
    assert result.status["extracted_spt_measurements"] == 1


@pytest.mark.parametrize(
    "totals",
    [(), ("ISPT_MAIN",), ("ISPT_NVAL",)],
    ids=["neither column", "an empty ISPT_MAIN alone", "an empty ISPT_NVAL alone"],
)
def test_tests_without_a_total_or_a_result_are_not_stored_whatever_columns_the_file_has(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    totals: tuple[str, ...],
) -> None:
    # The SPT rows give no total, in a column the file leaves empty or in
    # one it lacks, and no reported result: the table holds no SPT, as one
    # with both columns empty does. The soil layer is still the file's.
    lines = (
        '"GROUP","ISPT"',
        ",".join(f'"{c}"' for c in ("HEADING", "LOCA_ID", "ISPT_TOP", *totals)),
        ",".join(f'"{c}"' for c in ("UNIT", "", "m", *[""] * len(totals))),
        ",".join(f'"{c}"' for c in ("TYPE", "ID", "2DP", *["X"] * len(totals))),
        ",".join(f'"{c}"' for c in ("DATA", "BH01", "1.50", *[""] * len(totals))),
        ",".join(f'"{c}"' for c in ("DATA", "BH01", "3.00", *[""] * len(totals))),
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
        '"UNIT","","m","m",""',
        '"TYPE","ID","2DP","2DP","X"',
        '"DATA","BH01","0.00","4.00","Loose SAND"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    assert _said(caught, "no SPT test is kept") == (
        f"Record {RECORD}: no SPT test is kept from its AGS file: no row of its "
        "ISPT group for the record's hole gives ISPT_MAIN, ISPT_NVAL, ISPT_REP "
        "or the blows of an increment. Its soil layers, diameters and water "
        "readings are still read; where it gives no soil type, density term or "
        "hammer efficiency either, nothing of it is kept, and another warning "
        "says so. If the file writes its counts under other headings, read the "
        "map of headings at the top of geotech_extract/borehole/ags_miner.py."
    )
    assert result.report.tests == ()
    assert result.status["extracted_spt_measurements"] == 0
    assert _soil_types(result.report) == [("SAND",)]


def test_the_soil_types_that_geol_name_names_are_added_to_those_of_geol_desc(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL"',
        '"UNIT","","m","",""',
        '"TYPE","ID","2DP","X","X"',
        '"DATA","BH01","1.50","12","12"',
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC","GEOL_NAME"',
        '"UNIT","","m","m","",""',
        '"TYPE","ID","2DP","2DP","X","X"',
        '"DATA","BH01","0.00","2.00","Stiff CLAY","SAND"',
        '"DATA","BH01","2.00","4.00","Loose SAND",""',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    assert _soil_types(result.report) == [("CLAY", "SAND"), ("SAND",)]


def test_a_layer_that_the_file_lists_twice_is_one_layer(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The group holds the log twice, as the files that do so write it: a
    # listing of some layers without legend codes, then the whole log from
    # the top with them. A layer of the first listing that the second
    # repeats (the same top, bottom and description; the legend code is no
    # part of a layer) is one layer, with its type and its term once. The
    # first listing's other row (at 5.00 m, without a bottom) stays, and so
    # do two descriptions of one stretch (2.50 to 3.00 m).
    lines = (
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC","GEOL_LEG"',
        '"UNIT","","m","m","",""',
        '"TYPE","ID","2DP","2DP","X","PA"',
        '"DATA","BH01","1.20","2.50","Loose grey SAND",""',
        '"DATA","BH01","5.00","","Stiff brown PEAT",""',
        '"DATA","BH01","0.00","1.20","Firm brown SILT","102"',
        '"DATA","BH01","1.20","2.50","Loose grey SAND","101"',
        '"DATA","BH01","2.50","3.00","Stiff CLAY","201"',
        '"DATA","BH01","2.50","3.00","Dense GRAVEL","301"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))
    results_dir = tmp_path / "records"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, _naming("BH01"))],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert synthetic.soil_layers(results_dir, "AGS") == [
        (RECORD, 0.0, 1.2, "SILT"),
        (RECORD, 1.2, 2.5, "SAND"),
        (RECORD, 2.5, 3.0, "CLAY"),
        (RECORD, 2.5, 3.0, "GRAVEL"),
        (RECORD, 5.0, None, "PEAT"),
    ]
    assert synthetic.density_layers(results_dir, "AGS") == [
        (RECORD, 0.0, 1.2, "firm"),
        (RECORD, 1.2, 2.5, "loose"),
        (RECORD, 2.5, 3.0, "dense"),
        (RECORD, 2.5, 3.0, "stiff"),
        (RECORD, 5.0, None, "stiff"),
    ]


def test_a_group_with_a_heading_written_twice_gives_nothing_and_the_others_are_read(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # The SPT group of an AGS 3 file writes a heading twice: its cells cannot
    # be told to their headings, so it gives nothing, with a warning that
    # says why; the layers of the file are read.
    lines = (
        '"**ISPT"',
        '"*HOLE_ID","*ISPT_TOP","*ISPT_NVAL","*ISPT_REM","*ISPT_REM"',
        '"<UNITS>","m","","",""',
        '"BH01","1.50","12","",""',
        '"**GEOL"',
        '"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC"',
        '"<UNITS>","m","m",""',
        '"BH01","0.00","3.00","Dense SAND"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with pytest.warns(
        UserWarning,
        match="group ISPT of .* is not read: the heading ISPT_REM is written twice",
    ):
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    assert result.report.tests == ()
    assert _soil_types(result.report) == [("SAND",)]


def test_a_group_with_a_value_beyond_its_headings_gives_nothing_and_the_others_are_read(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A layer of an AGS 4 file has a stray cell after its top, which
    # python_ags4 refuses: the tolerant reader would put the bottom, the
    # description and the legend each under the heading on its left. The
    # geology gives nothing, with a warning that says why; the SPTs are read.
    lines = (
        '"GROUP","ISPT"',
        '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"',
        '"UNIT","","m",""',
        '"TYPE","ID","2DP","0DP"',
        '"DATA","BH01","1.50","12"',
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC","GEOL_LEG"',
        '"UNIT","","m","m","",""',
        '"TYPE","ID","2DP","2DP","X","PA"',
        '"DATA","BH01","0.00","2.00","Loose SAND","101"',
        '"DATA","BH01","2.00","2.5","3.00","Stiff CLAY","102"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    with pytest.warns(
        UserWarning,
        match="group GEOL of .* is not read: a row of the group GEOL has more cells",
    ):
        result = ags_miner.process_borehole(
            RECORD, ags_file, _naming("BH01"), default_parameters
        )

    assert result.report.soil_layers == ()
    assert _depths(result.report) == [1.5]


def test_a_description_continued_on_a_continuation_line_is_read_whole(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # An AGS 3 file continues the description of the first layer on a
    # line of its own, a word broken across the two: the layer has the soil
    # type and the density term that only the continued part names.
    lines = (
        '"**GEOL"',
        '"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC"',
        '"<UNITS>","m","m",""',
        '"BH01","0.10","1.20","Firm brown SILT with some CONC"',
        '"<CONT>","","","RETE fragments, loose"',
        '"BH01","1.20","3.00","Dense SAND"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    soil = result.report.soil_layers
    assert [layer.top_depth_m for layer in soil] == [0.1, 1.2]
    assert _soil_types(result.report) == [("CONCRETE", "SILT"), ("SAND",)]
    density = result.report.density_layers
    assert sorted((layer.top_depth_m, layer.density_term) for layer in density) == [
        (0.1, "firm"),
        (0.1, "loose"),
        (1.2, "dense"),
    ]


def test_a_layer_named_by_soil_types_joined_by_a_sign_is_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # A layer whose only soil types are joined by a slash, and one whose
    # type is joined to the next word by a comma with no space: both are
    # layers with types. So is a layer "as above" whose material stands in
    # brackets. A type in brackets after a weathered rock is the soil the
    # rock is recovered as, a note of the log: that layer has no type and is
    # not stored.
    lines = (
        '"GROUP","GEOL"',
        '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
        '"UNIT","","m","m",""',
        '"TYPE","ID","2DP","2DP","X"',
        '"DATA","BH01","0.00","1.20","SILT/CLAY; firm, grey"',
        '"DATA","BH01","1.20","2.50","Dense GRAVEL,some sand"',
        '"DATA","BH01","2.50","3.00","As above (Sandy GRAVEL)"',
        '"DATA","BH01","3.00","4.00","Weathered mudstone (Sandy GRAVEL)"',
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))
    results_dir = tmp_path / "records"

    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, _naming("BH01"))],
        results_dir,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        default_parameters,
    )

    assert synthetic.soil_layers(results_dir, "AGS") == [
        (RECORD, 0.0, 1.2, "CLAY"),
        (RECORD, 0.0, 1.2, "SILT"),
        (RECORD, 1.2, 2.5, "GRAVEL"),
        (RECORD, 2.5, 3.0, "GRAVEL"),
    ]


@pytest.mark.parametrize("version", [3, 4])
def test_the_first_row_of_data_of_a_group_without_a_row_of_types_is_read(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
) -> None:
    # Groups of version 4 without a row of types, and of version 3 without
    # a row of units: the first SPT, layer, diameter and water reading are
    # read with the others.
    if version == 4:
        lines = (
            '"GROUP","ISPT"',
            '"HEADING","LOCA_ID","ISPT_TOP","ISPT_NVAL"',
            '"UNIT","","m",""',
            '"DATA","BH01","1.50","12"',
            '"DATA","BH01","3.00","20"',
            '"GROUP","GEOL"',
            '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
            '"UNIT","","m","m",""',
            '"DATA","BH01","0.00","2.00","Loose SAND"',
            '"DATA","BH01","2.00","4.00","Soft CLAY"',
            '"GROUP","HDIA"',
            '"HEADING","LOCA_ID","HDIA_DIAM"',
            '"UNIT","","mm"',
            '"DATA","BH01","100"',
            '"DATA","BH01","150"',
            '"GROUP","WSTG"',
            '"HEADING","LOCA_ID","WSTG_DPTH"',
            '"UNIT","","m"',
            '"DATA","BH01","2.50"',
            '"DATA","BH01","3.50"',
            "",
        )
    else:
        lines = (
            '"**ISPT"',
            '"*HOLE_ID","*ISPT_TOP","*ISPT_NVAL"',
            '"BH01","1.50","12"',
            '"BH01","3.00","20"',
            '"**GEOL"',
            '"*HOLE_ID","*GEOL_TOP","*GEOL_BASE","*GEOL_DESC"',
            '"BH01","0.00","2.00","Loose SAND"',
            '"BH01","2.00","4.00","Soft CLAY"',
            '"**HDIA"',
            '"*HOLE_ID","*HDIA_DIAM"',
            '"BH01","100"',
            '"BH01","150"',
            '"**WSTG"',
            '"*HOLE_ID","*WSTG_DPTH"',
            '"BH01","2.50"',
            '"BH01","3.50"',
            "",
        )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))

    result = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), default_parameters
    )

    report = result.report
    assert _depths(report) == [1.5, 3.0]
    assert [layer.top_depth_m for layer in report.soil_layers] == [0.0, 2.0]
    assert report.borehole_diameter_mm == 100.0
    assert [row["depth_m"] for row in result.groundwater_rows] == [2.5, 3.5]


def _tests_of(
    tmp_path: Path,
    parameters: BoreholeParameters,
    tests: Sequence[Sequence[str]],
    energy_ratios: Sequence[str] | None = None,
) -> dict[str, list[Any]]:
    """Mine a file of the given SPTs and return each column of its tests, as
    the result holds them."""
    ags_file = synthetic.write_spt_ags(
        tmp_path / "Borehole_7.ags", tests, energy_ratios
    )
    name = _naming("BH01")
    result = ags_miner.process_borehole(RECORD, ags_file, name, parameters)
    return {
        column: [getattr(test, column) for test in result.report.tests]
        for column in results.TEST_COLUMNS
    }


def _depths(report: results.Report) -> list[float | None]:
    """The depth of each test of a report."""
    return [test.depth_m for test in report.tests]


def _soil_types(report: results.Report) -> list[tuple[str, ...]]:
    """The soil types of each layer of a report."""
    return [layer.soil_types for layer in report.soil_layers]


def test_the_totals_are_kept_as_written_beside_the_corrected_ones(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    tests = _tests_of(tmp_path, default_parameters, _TOTALS_THAT_COUNT_INCREMENTS)

    # The totals of the file count increments; those stored are blows.
    assert tests["main"][:2] == ["7", "34"]
    assert tests["main_as_written"] == ["4", "4", "3", "4", "0", "4"]
    assert tests["nval_as_written"] == [None, None, None, "50", "50", None]
    assert tests["reported_as_written"] == [
        None,
        None,
        None,
        "N=50+",
        None,
        None,
    ]


def test_what_the_increments_say_is_kept_for_every_test_that_has_them(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    tests = _tests_of(tmp_path, default_parameters, _TOTALS_THAT_COUNT_INCREMENTS)

    assert tests["increment_blows"][:3] == [
        "1,1,2,2,1,2",
        "3,6,7,12,8,7",
        "10,15,20,21,9",
    ]
    assert tests["increment_penetrations_mm"][2] == "75,75,75,75,35"
    assert tests["outcome"] == [
        increments.COMPLETE,
        increments.COMPLETE,
        increments.SHORT,
        increments.SHORT,
        increments.NO_MAIN_DRIVE,
        increments.COMPLETE,
    ]
    assert tests["main_drive_blows"][:3] == [7, 34, 50]
    assert tests["main_drive_penetration_mm"][:3] == [300.0, 300.0, 185.0]
    assert tests["main_drive_blows"][4] is None


def test_increments_are_kept_for_a_test_whose_totals_are_right(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # Nothing of this test is corrected: its totals are its blows.
    tests = _tests_of(
        tmp_path,
        default_parameters,
        [("1.50", "8", "28", "28", "N=28", "3", "5", "6", "7", "5", "10", *_SIX_OF_75)],
    )

    assert tests["main"] == ["28"]
    assert tests["main_as_written"] == ["28"]
    assert tests["outcome"] == [increments.COMPLETE]
    assert tests["main_drive_blows"] == [28]
    assert tests["main_drive_penetration_mm"] == [300.0]


def test_a_test_without_increments_says_nothing_of_them(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    tests = _tests_of(
        tmp_path, default_parameters, [("1.50", "", "17", "17", "", *[""] * 12)]
    )

    assert tests["main_as_written"] == ["17"]
    for column in (
        "increment_blows",
        "increment_penetrations_mm",
        "main_drive_blows",
        "main_drive_penetration_mm",
        "outcome",
    ):
        assert tests[column] == [None], column


def test_each_test_keeps_its_own_energy_ratio(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = synthetic.write_spt_ags(
        tmp_path / "Borehole_7.ags",
        [
            ("1.50", "", "17", "17", "", *[""] * 12),
            ("3.00", "", "21", "21", "", *[""] * 12),
            ("4.50", "", "25", "25", "", *[""] * 12),
        ],
        energy_ratios=["72", "81", ""],
    )
    name = _naming("BH01")

    report = ags_miner.process_borehole(
        RECORD, ags_file, name, default_parameters
    ).report

    ratios = [test.energy_ratio_percent for test in report.tests]
    assert ratios == [72.0, 81.0, None]
    # The figure of the borehole is the first, as before.
    assert report.hammer_efficiency_percent == 72.0


def test_an_energy_ratio_of_a_test_outside_the_bounds_is_not_kept(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    """As for the figure of the file: a few per cent is another number."""
    tests = _tests_of(
        tmp_path,
        default_parameters,
        [
            ("1.50", "", "17", "17", "", *[""] * 12),
            ("3.00", "", "21", "21", "", *[""] * 12),
            ("4.50", "", "25", "25", "", *[""] * 12),
        ],
        energy_ratios=["6", "81", "600"],
    )

    assert tests["energy_ratio_percent"] == [None, 81.0, None]


# The lengths of the increments where the blows should stand, 75 mm each,
# and the blows where the lengths should: a test that the increments tell.
def _exchanged(depth: str) -> tuple[str, ...]:
    return (depth, "5", "22", "22", "", *_SIX_OF_75, "2", "3", "4", "5", "6", "7")


# The blows and the lengths each in its place.
def _in_their_places(depth: str) -> tuple[str, ...]:
    return (depth, "5", "22", "22", "", "2", "3", "4", "5", "6", "7", *_SIX_OF_75)


# Lengths of 0, 25 and then four of 75 where the blows should stand: the
# increments do not tell it, but its totals are the sums of the cells where
# the lengths should stand (3 = 1 + 2, 18 = 3 + 4 + 5 + 6).
_TOLD_BY_THE_TOTALS = (
    "4.50",
    "3",
    "18",
    "18",
    "",
    *("0", "25", "75", "75", "75", "75"),
    *("1", "2", "3", "4", "5", "6"),
)


@pytest.mark.parametrize(
    ("others", "blows"),
    [
        # Half of the other tests are written exchanged: not most.
        ((_exchanged("1.50"), _in_their_places("3.00")), "0,25,75,75,75,75"),
        # Most of them are.
        (
            (_exchanged("1.50"), _exchanged("3.00"), _in_their_places("6.00")),
            "1,2,3,4,5,6",
        ),
    ],
    ids=["half of the others", "most of the others"],
)
def test_a_test_told_by_its_totals_is_exchanged_only_where_most_others_are(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    others: tuple[tuple[str, ...], ...],
    blows: str,
) -> None:
    tests = _tests_of(tmp_path, default_parameters, [*others, _TOLD_BY_THE_TOTALS])

    told = tests["depth_m"].index(4.5)
    assert tests["increment_blows"][told] == blows


def test_the_rule_of_the_borehole_is_the_reason_before_half_the_main_drive(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
) -> None:
    # Every ISPT_SEAT is 150: the totals of the borehole are lengths. The
    # test at 3 m gives its blows by 150 mm in every other column, and its
    # ISPT_MAIN is also the blows of the first half of its main drive.
    _, report = _mine_spts(
        tmp_path,
        default_parameters,
        [
            ("1.50", "150", "300", "", "", "2", "3", "4", "5", "6", "7", *_SIX_OF_75),
            (
                "3.00",
                "150",
                "8",
                "",
                "",
                *("5", "", "8", "", "10", ""),
                *("150", "", "150", "", "150", ""),
            ),
        ],
    )

    rows = pd.read_csv(report, keep_default_na=False, dtype=str)
    assert rows["reason"].tolist() == [increments.MAIN_IS_A_LENGTH] * 2


def test_blows_given_in_the_columns_of_the_penetrations_are_read(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The file has no totals, and its increments in each other's columns.
    tests = _tests_of(
        tmp_path,
        default_parameters,
        [
            ("1.50", "", "", "", "", *_SIX_OF_75, "2", "2", "3", "4", "4", "5"),
            (
                "3.00",
                "",
                "",
                "",
                "",
                "75",
                "75",
                "75",
                "75",
                "75",
                "50",
                "11",
                "13",
                "15",
                "15",
                "16",
                "4",
            ),
        ],
    )

    assert tests["main"] == ["16", "50"]
    # A main drive that stopped short has no N value.
    assert tests["nval"] == ["16", None]
    assert tests["outcome"] == [increments.COMPLETE, increments.SHORT]
    # What is kept of the increments is the blows as blows.
    assert tests["increment_blows"] == ["2,2,3,4,4,5", "11,13,15,15,16,4"]
    assert tests["increment_penetrations_mm"][1] == "75,75,75,75,75,50"


@pytest.mark.parametrize(
    ("cell", "depth"),
    [("1.50", 1.5), (" 2 ", 2.0), ("", None), ("  ", None), (None, None), ("x", None)],
)
def test_the_depth_of_a_layer_is_the_number_its_cell_gives(
    cell: object, depth: float | None
) -> None:
    assert ags_miner._depth(cell) == depth


def test_a_missing_cell_of_a_depth_is_read_as_not_a_number() -> None:
    # The cell is read as its text, and the text of a missing cell is "nan".
    depth = ags_miner._depth(float("nan"))

    assert depth is not None
    assert math.isnan(depth)


# Some files write one SPT test as two rows at one hole and one depth: a whole
# row (the blows by increment over lengths of 75 mm, ISPT_NPEN 450, the totals,
# the result reported with its N value) and a remnant (ISPT_NPEN 0, the same N
# value, the reported result cut short), the depth often written 6.00 in one
# and 6 in the other.
_ROW_HEADINGS = (
    "ISPT_TOP",
    "ISPT_MAIN",
    "ISPT_NVAL",
    "ISPT_NPEN",
    "ISPT_REP",
    *(f"ISPT_INC{place}" for place in range(1, 7)),
    *(f"ISPT_PEN{place}" for place in range(1, 7)),
)
_BLOWS = (2, 1, 2, 3, 3, 4)
"""Two blows of seating and four of the main drive: N = 12."""


def _whole_row(
    depth: str, blows: Sequence[int] = _BLOWS, total: str | None = None
) -> tuple[str, ...]:
    """A whole row of a test: its blows by increment, its totals and its result.

    ``total`` stands in ISPT_MAIN and ISPT_NVAL where it is given; else the
    blows of the main drive do.
    """
    reported = "/".join(map(str, blows[:2])) + "//" + "/".join(map(str, blows[2:]))
    total = str(sum(blows[2:])) if total is None else total
    return (
        depth,
        total,
        total,
        "450",
        f"{reported}, N = {total}",
        *map(str, blows),
        *("75",) * 6,
    )


def _remnant(
    depth: str, blows: Sequence[int] = _BLOWS, nval: str | None = None
) -> tuple[str, ...]:
    """The remnant of a test: its N value and its reported result cut short."""
    reported = "/".join(map(str, blows[:2])) + "//" + "/".join(map(str, blows[2:]))
    return (
        depth,
        "",
        str(sum(blows[2:])) if nval is None else nval,
        "0",
        f"{reported},",
        *("",) * 12,
    )


def _reported_only(depth: str, reported: str, nval: str = "") -> tuple[str, ...]:
    """A row that gives only a reported result, or that and its N value."""
    return (depth, "", nval, "", reported, *("",) * 12)


def _rows_file(
    path: Path,
    version: int,
    rows: Sequence[tuple[str, tuple[str, ...]]],
    headings: Sequence[str] = _ROW_HEADINGS,
) -> Path:
    """Write an AGS file whose SPT group holds these rows: each its hole and its
    cells under ``headings``."""
    after_the_depth = len(headings) - 1
    if version == 4:
        lines = [
            '"GROUP","ISPT"',
            ",".join(f'"{c}"' for c in ("HEADING", "LOCA_ID", *headings)),
            ",".join(f'"{c}"' for c in ("UNIT", "", "m", *[""] * after_the_depth)),
            ",".join(f'"{c}"' for c in ("TYPE", "ID", "2DP", *["X"] * after_the_depth)),
            *(",".join(f'"{c}"' for c in ("DATA", hole, *row)) for hole, row in rows),
            "",
        ]
    else:
        lines = [
            '"**ISPT"',
            ",".join(f'"*{c}"' for c in ("HOLE_ID", *headings)),
            ",".join(f'"{c}"' for c in ("<UNITS>", "m", *[""] * after_the_depth)),
            *(",".join(f'"{c}"' for c in (hole, *row)) for hole, row in rows),
            "",
        ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(lines).encode("ascii"))
    return path


def _mined_rows(
    tmp_path: Path,
    parameters: BoreholeParameters,
    version: int,
    rows: Sequence[tuple[str, tuple[str, ...]]],
    borehole: str = "BH01",
) -> list[tuple[Any, ...]]:
    """Mine a file of these SPT rows for the record whose borehole is named;
    give each test's depth, the blows and length of its main drive, its N
    value as written and its reported result as written, as the result holds
    them."""
    ags_file = _rows_file(tmp_path / "Borehole_7.ags", version, rows)
    report = ags_miner.process_borehole(
        RECORD, ags_file, _naming(borehole), parameters
    ).report
    return [
        (
            test.depth_m,
            test.main_drive_blows,
            test.main_drive_penetration_mm,
            test.nval_as_written,
            test.reported_as_written,
        )
        for test in report.tests
    ]


_RATIO_HEADINGS = (*_ROW_HEADINGS, "ISPT_ERAT")
"""The headings of ``_ROW_HEADINGS``, then the test's energy ratio."""


def _mined_ratios(
    tmp_path: Path,
    parameters: BoreholeParameters,
    version: int,
    rows: Sequence[tuple[str, tuple[str, ...]]],
) -> list[tuple[Any, ...]]:
    """Mine a file of these SPT rows, each with its cells under
    ``_RATIO_HEADINGS``, for the record of BH01; give each test's depth as
    written, the blows of its main drive, its N value as written and its
    energy ratio, as the result holds them."""
    ags_file = _rows_file(tmp_path / "Borehole_7.ags", version, rows, _RATIO_HEADINGS)
    report = ags_miner.process_borehole(
        RECORD, ags_file, _naming("BH01"), parameters
    ).report
    return [
        (
            test.depth_m,
            test.main_drive_blows,
            test.nval_as_written,
            test.energy_ratio_percent,
        )
        for test in report.tests
    ]


_WHOLE_AT_6 = (6.0, 12, 300.0, "12", "2/1//2/3/3/4, N = 12")
_REMNANT_AT_6 = (6.0, None, None, "12", "2/1//2/3/3/4,")
"""The tests that ``_whole_row`` and ``_remnant`` at 6 m give, as stored."""
_PLAIN_AT_1_5 = ("1.50", "", "9", "", "N=9", *("",) * 12)
_REFUSED_AT_6 = (
    "6.00", "50", "50", "450", "10/15//20/30 50 for 125mm",
    "10", "15", "20", "30", "0", "0", "75", "75", "75", "50", "0", "0",
)  # fmt: skip
"""A whole row of a test that the ground stopped in its main drive: 50 blows
in its first 125 mm, no N value."""
_SHORT_AT_6 = (
    "6.00", "18", "18", "450", "2/3//5/6/7",
    "2", "3", "5", "6", "7", "", "75", "75", "75", "75", "50", "",
)  # fmt: skip
"""A whole row of a test whose main drive stopped at 200 mm after 18 blows,
nothing saying why: a main drive, and no N value and no refusal."""


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "whole_first", [True, False], ids=["whole first", "remnant first"]
)
def test_a_test_written_as_a_whole_row_and_its_remnant_is_stored_once(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    whole_first: bool,
) -> None:
    # The two rows give one N value, 12, and one main drive, that of the
    # whole row: the test is stored once, with its main drive, in whichever
    # order the file writes them. The test above them stays as it is.
    pair = [("BH01", _whole_row("6.00")), ("BH01", _remnant("6"))]
    rows = [("BH01", _PLAIN_AT_1_5), *(pair if whole_first else pair[::-1])]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [(1.5, None, None, "9", "N=9"), _WHOLE_AT_6]


@pytest.mark.parametrize("version", [3, 4])
def test_a_row_that_states_nothing_beside_a_refused_test_leaves_the_refused_test(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # The first row reports no count and no refusal; the second a refusal.
    # They do not differ in what they state: the one that states it is kept.
    rows = [
        ("BH01", _reported_only("1.55", "N =")),
        ("BH01", _reported_only("1.55", "50 for 120mm N=50+")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [(1.55, None, None, None, "50 for 120mm N=50+")]


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "rows",
    [
        # Another N value: 12 and 13.
        [_whole_row("6.00"), _remnant("6", nval="13")],
        # The same N value, 12 (the file's totals hold against increments
        # that give 13), and two main drives: 12 and 13 blows.
        [_whole_row("6.00"), _whole_row("6", (2, 1, 3, 3, 3, 4), total="12")],
        # The same N value as written, 50: one a count, one a refusal.
        [
            _reported_only("6.00", "", nval="50"),
            _reported_only("6", "N=50+", nval="50"),
        ],
        # No N value in either, and two refusals: in the main drive, and a
        # refusal reported.
        [_REFUSED_AT_6, _reported_only("6", "50 for 125mm", nval="50")],
        # An N value of 0 is stated: 0 and 5, in either order of the rows.
        [_remnant("6.00", nval="0"), _remnant("6", nval="5")],
        [_remnant("6.00", nval="5"), _remnant("6", nval="0")],
        # The same 18 blows of a main drive, in 300 mm and in 200 mm.
        [_whole_row("6.00", (2, 3, 4, 5, 4, 5)), ("6", *_SHORT_AT_6[1:])],
    ],
    ids=[
        "two N values",
        "two main drives",
        "a count and a refusal",
        "two refusals",
        "an N value of 0 first",
        "an N value of 0 last",
        "two lengths of a main drive",
    ],
)
def test_tests_at_one_depth_that_differ_are_each_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    rows: list[tuple[str, ...]],
) -> None:
    # Holds today: two tests at one depth may be two tests (one driven again
    # after a failed drive); where their results or main drives differ, both
    # are stored.
    tests = _mined_rows(
        tmp_path, default_parameters, version, [("BH01", row) for row in rows]
    )

    # Each in its place: the N value and the result as the row writes them.
    assert [test[0] for test in tests] == [6.0, 6.0]
    assert [test[3:] for test in tests] == [
        (row[2] or None, row[4] or None) for row in rows
    ]


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "reported",
    [
        ("2/1//2/3/3/4,", "2/1//2/3/3/4, N=12"),
        ("2/1//2/3/3/4, N=12", "2/1//2/3/3/4,"),
    ],
    ids=["the shorter text first", "the longer text first"],
)
def test_rows_of_a_test_that_state_the_same_leave_the_first_in_the_file(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    reported: tuple[str, str],
) -> None:
    # Holds today: two rows at 6 m state the same, an N value of 12, and
    # differ only in their reported results: the first in the file is
    # stored, whichever of the two texts it holds.
    first, second = reported
    rows = [
        ("BH01", _reported_only("6.00", first, nval="12")),
        ("BH01", _reported_only("6", second, nval="12")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [(6.0, None, None, "12", first)]


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    ("ratios", "stored"),
    [(("60", "82"), (60.0, 82.0)), (("", "82"), (None, 82.0))],
    ids=["two ratios", "a ratio of the remnant alone"],
)
def test_rows_of_a_test_that_do_not_state_one_energy_ratio_alike_are_each_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    ratios: tuple[str, str],
    stored: tuple[float | None, float | None],
) -> None:
    # The whole row and its remnant state one N value, 12, and the remnant
    # no main drive; but the remnant states another energy ratio than the
    # whole row, or one that the whole row does not state. No row states
    # all that the other states: each is stored, with its own ratio.
    of_the_whole, of_the_remnant = ratios
    rows = [
        ("BH01", (*_whole_row("6.00"), of_the_whole)),
        ("BH01", (*_remnant("6"), of_the_remnant)),
    ]

    tests = _mined_ratios(tmp_path, default_parameters, version, rows)

    assert tests == [(6.0, 12, "12", stored[0]), (6.0, None, "12", stored[1])]


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "of_the_remnant",
    ["60", ""],
    ids=["one ratio in both", "a ratio of the whole row alone"],
)
@pytest.mark.parametrize(
    "whole_first", [True, False], ids=["whole first", "remnant first"]
)
def test_a_test_written_twice_with_one_energy_ratio_is_stored_once_with_it(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    of_the_remnant: str,
    whole_first: bool,
) -> None:
    # Holds today: the whole row states an energy ratio of 60, and its
    # remnant the same or none. The whole row states all that the remnant
    # states, and as it does: it is stored, with its ratio, in whichever
    # order the file writes the two.
    pair = [
        ("BH01", (*_whole_row("6.00"), "60")),
        ("BH01", (*_remnant("6"), of_the_remnant)),
    ]

    tests = _mined_ratios(
        tmp_path, default_parameters, version, pair if whole_first else pair[::-1]
    )

    assert tests == [(6.0, 12, "12", 60.0)]


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "short_first", [True, False], ids=["short drive first", "remnant first"]
)
def test_a_main_drive_without_a_result_and_a_result_without_one_are_each_stored(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    version: int,
    short_first: bool,
) -> None:
    # At 6 m a whole row whose main drive stopped short (18 blows in 200 mm:
    # no N value, no refusal) and a remnant that states an N value of 18 and
    # no main drive. Neither row states all that the other states: each is
    # stored.
    short = (6.0, 18, 200.0, "18", "2/3//5/6/7")
    remnant = (6.0, None, None, "18", "2/3//5/6/7,")
    pair = [("BH01", _SHORT_AT_6), ("BH01", _remnant("6", (2, 3, 5, 6, 7)))]

    tests = _mined_rows(
        tmp_path, default_parameters, version, pair if short_first else pair[::-1]
    )

    assert tests == ([short, remnant] if short_first else [remnant, short])


@pytest.mark.parametrize("version", [3, 4])
def test_three_rows_of_one_test_are_stored_once(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # A remnant and a row that states nothing beside the whole row: one test.
    rows = [
        ("BH01", _remnant("6")),
        ("BH01", _reported_only("6.0", "N =")),
        ("BH01", _whole_row("6.00")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [_WHOLE_AT_6]


@pytest.mark.parametrize("version", [3, 4])
def test_three_rows_at_one_depth_of_which_one_differs_are_each_stored(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # Two rows agree and the third gives another N value: the rule is over
    # all the tests of the place, and none of them is one test with another.
    rows = [
        ("BH01", _whole_row("6.00")),
        ("BH01", _remnant("6")),
        ("BH01", _remnant("6.0", nval="15")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [
        _WHOLE_AT_6,
        _REMNANT_AT_6,
        (6.0, None, None, "15", "2/1//2/3/3/4,"),
    ]


@pytest.mark.parametrize("version", [3, 4])
def test_a_test_is_stored_once_within_its_hole_alone(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # The record's hole writes its test at 6 m twice, and another hole has a
    # test at 6 m that is like it: the record's is stored once, the other
    # hole's not at all, and the other hole's record gets its own.
    rows = [
        ("BH01", _whole_row("6.00")),
        ("BH01", _remnant("6")),
        ("BH02", _whole_row("6.00")),
    ]

    of_the_first = _mined_rows(tmp_path, default_parameters, version, rows)
    of_the_second = _mined_rows(
        tmp_path, default_parameters, version, rows, borehole="BH02"
    )

    assert of_the_first == [_WHOLE_AT_6]
    assert of_the_second == [_WHOLE_AT_6]


@pytest.mark.parametrize("version", [3, 4])
def test_rows_that_name_no_hole_are_not_one_test_with_rows_of_the_hole(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # A row whose hole is left empty, beside the rows of the one hole the
    # file names: the file does not say that it is of that hole, so it is no
    # row of the hole's test at that depth.
    rows = [
        ("BH01", _whole_row("6.00")),
        ("BH01", _remnant("6")),
        ("", _whole_row("6.0")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    # The record's test once, then the test of no hole.
    assert tests == [_WHOLE_AT_6, _WHOLE_AT_6]


@pytest.mark.parametrize("version", [3, 4])
def test_a_file_without_a_test_written_twice_gives_every_test(
    tmp_path: Path, default_parameters: BoreholeParameters, version: int
) -> None:
    # Holds today: tests a few centimetres apart, and two rows without a
    # depth that report alike (no depth, so no place), are all stored, in
    # the order of the file.
    rows = [
        ("BH01", _PLAIN_AT_1_5),
        ("BH01", _whole_row("1.55")),
        ("BH01", _reported_only("", "N=R")),
        ("BH01", _reported_only("", "N=R")),
        ("BH01", _remnant("3.00")),
    ]

    tests = _mined_rows(tmp_path, default_parameters, version, rows)

    assert tests == [
        (1.5, None, None, "9", "N=9"),
        (1.55, 12, 300.0, "12", "2/1//2/3/3/4, N = 12"),
        (None, None, None, None, "N=R"),
        (None, None, None, None, "N=R"),
        (3.0, None, None, "12", "2/1//2/3/3/4,"),
    ]


def test_the_status_of_a_file_counts_the_rows_of_tests_written_twice(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The first file writes one test three times and another twice: three
    # rows are not stored. The second writes each test once, and the third
    # cannot be read.
    twice = _rows_file(
        tmp_path / "7" / "Borehole_7.ags",
        4,
        [
            ("BH01", _whole_row("1.50")),
            ("BH01", _remnant("1.5")),
            ("BH01", _reported_only("1.5", "N =")),
            ("BH01", _remnant("3")),
            ("BH01", _whole_row("3.00")),
        ],
    )
    once = _rows_file(
        tmp_path / "5" / "Borehole_5.ags", 3, [("BH01", _whole_row("1.50"))]
    )
    nothing = tmp_path / "3" / "Borehole_3.ags"
    nothing.parent.mkdir()
    nothing.write_text("not an AGS file\n")
    warnings_dir = tmp_path / "ags_warnings"

    ags_miner.mine_borehole_log(
        [
            (RECORD, twice, _naming("BH01")),
            (5, once, _naming("BH01")),
            (3, nothing, None),
        ],
        tmp_path / "records",
        tmp_path / "ags_log.csv",
        warnings_dir,
        tmp_path / "ags_groundwater_readings.csv",
        default_parameters,
    )

    status = pd.read_csv(warnings_dir / "all_spt_ags_extraction_status.csv")
    assert dict(
        zip(status["nzgd_id"], status["repeated_spt_rows_left_out"], strict=True)
    ) == {3: 0, 5: 0, RECORD: 3}
    assert [row[1:3] for row in synthetic.spt_tests(tmp_path / "records", "AGS")] == [
        (1.5, 12),
        (1.5, 12),
        (3.0, 12),
    ]


# A cell of a depth is read as the result stores it (results.number): a figure
# with nothing else, the spaces around it aside. The status of a file says
# what its result holds, so a cell that gives no depth gives no test of SPT
# data and no term of density, whatever another reading of it would give.


def _depths_file(
    path: Path,
    test_depths: Sequence[str] = (),
    layers: Sequence[tuple[str, str, str]] = (),
) -> Path:
    """Write an AGS 4 file of BH01: a test of N = 12 at each depth as written,
    and the layers, each its top, its bottom and its description."""
    lines = []
    if test_depths:
        lines += [
            '"GROUP","ISPT"',
            '"HEADING","LOCA_ID","ISPT_TOP","ISPT_MAIN","ISPT_NVAL","ISPT_REP"',
            '"UNIT","","m","","",""',
            '"TYPE","ID","2DP","X","X","X"',
            *(f'"DATA","BH01","{depth}","12","12","N=12"' for depth in test_depths),
            "",
        ]
    if layers:
        lines += [
            '"GROUP","GEOL"',
            '"HEADING","LOCA_ID","GEOL_TOP","GEOL_BASE","GEOL_DESC"',
            '"UNIT","","m","m",""',
            '"TYPE","ID","2DP","2DP","X"',
            *(
                f'"DATA","BH01","{top}","{base}","{words}"'
                for top, base, words in layers
            ),
            "",
        ]
    path.write_bytes("\r\n".join(lines).encode("utf-8"))
    return path


def _mined(
    path: Path, parameters: BoreholeParameters
) -> ags_miner.BoreholeProcessingResult:
    """Mine a file for the record whose borehole is BH01."""
    return ags_miner.process_borehole(RECORD, path, _naming("BH01"), parameters)


@pytest.mark.parametrize("depth", ["inf", "-Infinity"])
def test_a_file_whose_only_test_depth_is_an_infinity_gives_no_result(
    tmp_path: Path, default_parameters: BoreholeParameters, depth: str
) -> None:
    # An infinity is no depth: the test could not be stored, so the file
    # gives nothing, as one whose only test has no depth does.
    ags_file = _depths_file(tmp_path / "Borehole_7.ags", test_depths=[depth])

    with pytest.raises(ValueError, match="No meaningful data"):
        _mined(ags_file, default_parameters)


def test_a_test_depth_with_a_no_break_space_after_it_is_stored(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # A no-break space after the figure is a space around it.
    ags_file = _depths_file(tmp_path / "Borehole_7.ags", test_depths=["6\xa0"])

    result = _mined(ags_file, default_parameters)

    assert _depths(result.report) == [6.0]
    assert result.status["extracted_spt_measurements"] == 1


def test_a_test_depth_cut_short_by_a_nul_is_no_depth_and_no_spt_data(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The figure is followed by a NUL: the cell is no figure, and the test is
    # stored without a depth. The file has no other test, so no SPT data;
    # its soil layer gives it a result.
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags",
        test_depths=["6.00\x00"],
        layers=[("0.00", "3.00", "SAND")],
    )

    result = _mined(ags_file, default_parameters)

    assert _depths(result.report) == [None]
    assert result.status["extracted_spt_measurements"] == 0
    assert result.status["extracted_soil_measurements"] == 1


def test_a_file_whose_only_density_top_is_not_a_number_gives_no_result(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # "dense" is a term of density and names no soil type: with a top of
    # "nan" the term has no place, and the file gives nothing.
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags", layers=[("nan", "3.00", "dense")]
    )

    with pytest.raises(ValueError, match="No meaningful data"):
        _mined(ags_file, default_parameters)


def test_a_density_top_too_large_for_a_number_gives_no_term_and_no_density_data(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # 1e999 overflows to an infinity, which is no depth. The test gives the
    # file a result.
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags",
        test_depths=["1.50"],
        layers=[("1e999", "3.00", "dense")],
    )

    result = _mined(ags_file, default_parameters)

    assert result.report.density_layers == ()
    assert result.status["extracted_density_measurements"] == 0


@pytest.mark.parametrize(
    "separator",
    ["\x1c", "\x1d", "\x1e", "\x1f"],
    ids=["file separator", "group separator", "record separator", "unit separator"],
)
def test_a_test_depth_with_a_separator_after_it_is_no_depth_and_no_repeat(
    tmp_path: Path, default_parameters: BoreholeParameters, separator: str
) -> None:
    # Two rows at 6 m that state the same, one with a control character of
    # ASCII after its figure: that cell is no figure, so its test is in no
    # place and is not one test with the other. Both are stored, none left
    # out as a repeat.
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags", test_depths=["6", f"6{separator}"]
    )

    result = _mined(ags_file, default_parameters)

    assert _depths(result.report) == [6.0, None]
    assert result.status["repeated_spt_rows_left_out"] == 0


def test_a_layer_top_with_a_separator_after_it_is_no_top_of_its_layer_or_term(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The soil layer has no top, and the term of density, which needs one,
    # is not stored.
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags", layers=[("2.0\x1f", "3.0", "Dense SAND")]
    )

    result = _mined(ags_file, default_parameters)

    assert [tuple(layer) for layer in result.report.soil_layers] == [
        (None, 3.0, ("SAND",))
    ]
    assert result.report.density_layers == ()
    assert result.status["extracted_density_measurements"] == 0


def test_a_layer_bottom_with_a_separator_after_it_is_no_bottom_of_its_layer_or_term(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    ags_file = _depths_file(
        tmp_path / "Borehole_7.ags", layers=[("2.0", "3.0\x1e", "Dense SAND")]
    )

    result = _mined(ags_file, default_parameters)

    assert [tuple(layer) for layer in result.report.soil_layers] == [
        (2.0, None, ("SAND",))
    ]
    assert [tuple(layer) for layer in result.report.density_layers] == [
        (2.0, None, "dense")
    ]


# What the miner reads of a main drive with what its file states of it (see
# _drive_of_the_test), as the result holds it, through process_borehole: the
# tests of the database (tests/db/test_boreholes.py) read the same rows
# after loading them.

_HEADINGS_OF_A_DRIVE = (
    "ISPT_TOP", "ISPT_SEAT", "ISPT_MAIN", "ISPT_NVAL", "ISPT_NPEN", "ISPT_REP",
    *(f"ISPT_INC{place}" for place in range(1, 7)),
    *(f"ISPT_PEN{place}" for place in range(1, 7)),
)  # fmt: skip


def _drives(
    tmp_path: Path, parameters: BoreholeParameters, rows: Sequence[tuple[str, ...]]
) -> list[tuple[Any, ...]]:
    """Mine a file of BH01 whose SPT rows hold these cells under
    ``_HEADINGS_OF_A_DRIVE``; give each test's depth, what its main drive
    was read as, and the blows and the length of the main drive, as the
    result holds them."""
    ags_file = _rows_file(
        tmp_path / "Borehole_7.ags",
        4,
        [("BH01", row) for row in rows],
        _HEADINGS_OF_A_DRIVE,
    )
    return [
        (
            test.depth_m,
            test.outcome,
            test.main_drive_blows,
            test.main_drive_penetration_mm,
        )
        for test in _mined(ags_file, parameters).report.tests
    ]


def test_a_main_drive_read_as_stopped_short_that_the_file_gives_as_complete_is_complete(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # The file writes the lengths of the increments in the columns of the
    # blows (ISPT_INC) and the blows in those of the lengths (ISPT_PEN), in
    # the two forms that increments.complete_as_the_file_states knows: blows
    # in four increments under 75 mm in all six columns, and a first
    # increment of 0 blows given 0 mm. Read by the first 150 mm of
    # penetration, each main drive stopped short; the file's seating, totals
    # and main drive of 300 mm (ISPT_NPEN) say that it was complete. Where
    # the file gives the main drive as 150 mm, it stopped short.
    rows = [
        ("1.50", "5", "16", "16", "300", "16", *_SIX_OF_75, "2", "3", "7", "9", "", ""),
        ("6.00", "1", "12", "12", "300", "12", "0", "75", "75", "75", "75", "75",
         "0", "1", "3", "3", "3", "3"),
        ("7.50", "5", "16", "16", "150", "16", *_SIX_OF_75, "2", "3", "7", "9", "", ""),
    ]  # fmt: skip

    assert _drives(tmp_path, default_parameters, rows) == [
        (1.5, increments.COMPLETE, 16, 300.0),
        (6.0, increments.COMPLETE, 12, 300.0),
        (7.5, increments.SHORT, 16, 150.0),
    ]


@pytest.mark.parametrize(
    ("row", "drive"),
    [
        (
            ("1.50", "", "", "", "", "9,12//13,14,11,6 for 20mm",
             "9", "12", "13", "14", "11", "6", *_SIX_OF_75),
            (increments.SHORT, 44, 245.0),
        ),
        (
            ("1.50", "", "", "50", "", "N > 50",
             "9", "14", "12", "13", "11", "14", *_SIX_OF_75),
            (increments.STOPPED_AT_50, None, None),
        ),
        (
            ("1.50", "", "", "40", "", "4,4,9,9,11,11 for 75mm N>50",
             "4", "4", "9", "9", "11", "11", *_SIX_OF_75),
            (increments.COUNT_NOT_TOLD, None, None),
        ),
        (
            ("1.50", "4", "46", "46", "", "bouncing N=50+",
             "1", "3", "7", "8", "12", "19", *_SIX_OF_75),
            (increments.COUNT_NOT_TOLD, None, None),
        ),
        (
            ("1.50", "15", "50", "50", "", "N=50+ (14 for 75mm)",
             "6", "9", "11", "11", "14", "14", *_SIX_OF_75),
            (increments.COMPLETE, 50, 300.0),
        ),
        (
            ("1.50", "5", "22", "22", "", "not bouncing",
             "2", "3", "4", "5", "6", "7", *_SIX_OF_75),
            (increments.COMPLETE, 22, 300.0),
        ),
    ],
    ids=[
        "a length short of an increment",
        "a count above 50 beside 50 blows",
        "50 or more beside fewer blows",
        "a bouncing beside fewer blows",
        "50 or more beside 50 blows",
        "a bouncing denied",
    ],
)  # fmt: skip
def test_words_of_refusal_beside_a_main_drive_read_as_complete_are_read_against_it(
    tmp_path: Path,
    default_parameters: BoreholeParameters,
    row: tuple[str, ...],
    drive: tuple[Any, ...],
) -> None:
    # Six increments under 75 mm in every column, read as a complete main
    # drive, beside a reported result that says otherwise: a length short of
    # an increment (the last went that far), a count above 50 beside exactly
    # 50 blows (stopped at 50 blows, how far not told), or 50 or more or a
    # bouncing beside fewer blows (the count is not told). Words that say
    # none of these leave the main drive complete.
    assert _drives(tmp_path, default_parameters, [row]) == [(1.5, *drive)]
