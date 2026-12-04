"""One result file for each borehole report: written whole, read back the same."""

import json
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, increments, results
from geotech_extract.borehole.report import SPTReport


def _ags_report(record: int = 7) -> SPTReport:
    """A report as the AGS miner makes it, with a test of each kind."""
    tests = pd.DataFrame(
        {
            "Depth": ["1.50", "3.00", ""],
            "ISPT_MAIN": ["16", "", "5"],
            "ISPT_NVAL": ["16", "50", ""],
            "ISPT_REP": ["", "N=50+", pd.NA],
            "main_as_written": ["4", "0", "5"],
            "nval_as_written": ["16", "50", None],
            "reported_as_written": [None, "N=50+", None],
            "increment_blows": ["2,2,3,4,4,5", "8,50", None],
            "increment_penetrations_mm": ["75,75,75,75,75,75", "75,70", None],
            "main_drive_blows": [16, None, None],
            "main_drive_penetration_mm": [300.0, None, None],
            "outcome": [increments.COMPLETE, increments.NO_MAIN_DRIVE, None],
            "energy_ratio_percent": [72.0, 81.0, None],
        }
    )
    soil = pd.DataFrame(
        {
            "top_depth": ["0.00", "1.20", "2.00"],
            "bottom_depth": ["1.20", "2.00", ""],
            "soil_types": [["SAND"], ["SILT", "MUD", "CLAY"], []],
        }
    )
    density = pd.DataFrame(
        {
            "top_depth_m": [0.0, None],
            "bottom_depth_m": [1.2, 2.0],
            "density_description": ["loose", "dense"],
        }
    )
    return SPTReport(
        borehole_id=record,
        nzgd_id=record,
        efficiency=72.0,
        extracted_gwl=2.3,
        extracted_diameter=100.0,
        extracted_casing_diameter=None,
        source_file=Path(f"/somewhere/{record}/Borehole_{record}_AGS01.ags"),
        spt_measurements=tests,
        soil_measurements=soil,
        density_measurements=density,
    )


def _pdf_report(record: int = 9) -> SPTReport:
    """A report as the PDF miner makes it."""
    return SPTReport(
        borehole_id=record,
        nzgd_id=record,
        efficiency=None,
        extracted_gwl=None,
        extracted_diameter=None,
        extracted_casing_diameter=None,
        source_file=Path(f"Borehole_{record}_Rep01.pdf; Borehole_{record}_Rep02.pdf"),
        spt_measurements=pd.DataFrame({"Depth": [1.5, 3.0], "N": [12.0, 50.0]}),
        soil_measurements=pd.DataFrame(
            {"top_depth": [0.0, 1.0], "soil_types": [["CLAY"], []]}
        ),
        density_measurements=pd.DataFrame(
            columns=pd.Index(["top_depth_m", "bottom_depth_m", "density_description"])
        ),
    )


def _only(folder: Path, kind: str) -> results.BoreholeResult:
    (result,) = results.read(folder, kind)
    return result


def test_the_columns_of_a_test_hold_what_the_ags_miner_keeps() -> None:
    assert set(ags_miner.TEST_AS_WRITTEN_COLUMNS) <= set(results.TEST_COLUMNS)


def test_a_result_read_back_is_the_result_written(tmp_path: Path) -> None:
    path = results.write(_ags_report(), "AGS", tmp_path)

    assert path == tmp_path / "ags" / "7.json"
    result = _only(tmp_path, "AGS")
    assert (result.record, result.kind) == (7, "AGS")
    # The name of the file, never its path.
    assert result.source_file == "Borehole_7_AGS01.ags"
    assert result.hammer_efficiency_percent == 72.0
    assert result.measured_gwl_m == 2.3
    assert result.borehole_diameter_mm == 100.0
    assert result.casing_diameter_mm is None
    tests = result.tests
    assert list(tests.columns) == list(results.TEST_COLUMNS)
    # The totals are kept as the miner holds them: text, a refusal's words
    # and all.
    assert tests["main"].tolist() == ["16", None, "5"]
    assert tests["nval"].tolist() == ["16", "50", None]
    assert tests["reported"].tolist() == [None, "N=50+", None]
    assert tests["main_as_written"].tolist() == ["4", "0", "5"]
    assert tests["increment_blows"].tolist() == ["2,2,3,4,4,5", "8,50", None]
    assert tests["outcome"].tolist() == [
        increments.COMPLETE,
        increments.NO_MAIN_DRIVE,
        None,
    ]
    assert tests["main_drive_blows"].tolist()[0] == 16
    assert tests["main_drive_penetration_mm"].tolist()[0] == 300.0
    assert tests["energy_ratio_percent"].tolist()[:2] == [72.0, 81.0]


def test_a_depth_of_empty_text_is_read_back_as_not_given(tmp_path: Path) -> None:
    results.write(_ags_report(), "AGS", tmp_path)

    depths = _only(tmp_path, "AGS").tests["depth_m"].tolist()
    assert depths[:2] == [1.5, 3.0]
    assert depths[2] is None


def test_the_layers_of_an_ags_report(tmp_path: Path) -> None:
    results.write(_ags_report(), "AGS", tmp_path)

    result = _only(tmp_path, "AGS")
    # A layer without a soil type is not a layer of an AGS report, and a
    # type that is not one of the known ones is not kept: as in the store
    # the miner wrote before.
    # The miners hold the types of a layer as a set, which has no order of its
    # own: the file gives them in alphabetical order, so that two runs over
    # the same source files write the same bytes.
    assert result.soil_layers.to_dict("records") == [
        {"top_depth_m": 0.0, "bottom_depth_m": 1.2, "soil_types": ("SAND",)},
        {"top_depth_m": 1.2, "bottom_depth_m": 2.0, "soil_types": ("CLAY", "SILT")},
    ]
    # A density term without a top depth has no place.
    assert result.density_layers.to_dict("records") == [
        {"top_depth_m": 0.0, "bottom_depth_m": 1.2, "density_term": "loose"}
    ]


def test_a_pdf_report_keeps_its_counts_and_every_layer(tmp_path: Path) -> None:
    path = results.write(_pdf_report(), "PDF", tmp_path)

    assert path == tmp_path / "pdf" / "9.json"
    result = _only(tmp_path, "PDF")
    assert result.source_file == "Borehole_9_Rep01.pdf; Borehole_9_Rep02.pdf"
    assert result.tests["depth_m"].tolist() == [1.5, 3.0]
    assert result.tests["main"].tolist() == ["12", "50"]
    assert result.tests["nval"].tolist() == [None, None]
    assert result.tests["outcome"].tolist() == [None, None]
    # A PDF's layer is kept though no soil type was read in it.
    assert result.soil_layers.to_dict("records") == [
        {"top_depth_m": 0.0, "bottom_depth_m": None, "soil_types": ("CLAY",)},
        {"top_depth_m": 1.0, "bottom_depth_m": None, "soil_types": ()},
    ]
    assert result.density_layers.empty


def test_results_come_in_order_of_record_and_by_kind(tmp_path: Path) -> None:
    for record in (10, 9, 100):
        results.write(_ags_report(record), "AGS", tmp_path)
    results.write(_pdf_report(9), "PDF", tmp_path)

    assert [result.record for result in results.read(tmp_path, "AGS")] == [9, 10, 100]
    assert [result.record for result in results.read(tmp_path, "PDF")] == [9]


def test_a_folder_without_results_gives_none(tmp_path: Path) -> None:
    assert list(results.read(tmp_path, "AGS")) == []


def test_a_kind_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kind"):
        results.write(_ags_report(), "XLS", tmp_path)
    with pytest.raises(ValueError, match="kind"):
        list(results.read(tmp_path, "XLS"))


def test_a_result_is_written_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*arguments: object, **options: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(json, "dump", fail)

    with pytest.raises(OSError, match="the disk is full"):
        results.write(_ags_report(), "AGS", tmp_path)

    assert list(tmp_path.rglob("*.*")) == []


def test_a_second_result_of_a_record_takes_the_place_of_the_first(
    tmp_path: Path,
) -> None:
    results.write(_ags_report(), "AGS", tmp_path)
    again = _ags_report()
    again.spt_measurements = again.spt_measurements.iloc[:1]
    results.write(again, "AGS", tmp_path)

    assert len(_only(tmp_path, "AGS").tests) == 1


@pytest.mark.parametrize("cell", [float("inf"), float("-inf")])
def test_an_infinite_cell_is_no_text_as_it_is_no_number(cell: float) -> None:
    assert results._text(cell) is None
    assert results._number(cell) is None
