"""One result file for each borehole report: written whole, read back the same."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, increments, miner, pdf_log, results
from geotech_extract.inputs import InputError


def _ags_report(record: int = 7) -> results.Report:
    """The result of a report as the AGS miner makes it, with a test of each kind."""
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
    # The density terms as the miner finds them in the layers of a file.
    density = ags_miner._density_layers(
        pd.DataFrame(
            {
                "GEOL_TOP": ["0.00", ""],
                "GEOL_BASE": ["1.20", "2.00"],
                "GEOL_DESC": ["Loose SAND", "Dense GRAVEL"],
            }
        ),
        ["loose", "dense"],
    )
    return ags_miner._result_of(
        record,
        Path(f"/somewhere/{record}/Borehole_{record}_AGS01.ags"),
        efficiency=72.0,
        groundwater_m=2.3,
        diameter=100.0,
        casing_diameter=None,
        tests=ags_miner._stored_tests(tests),
        soil_layers=ags_miner._stored_soil_layers(soil),
        density_layers=density,
    )


def _pdf_report(record: int = 9) -> results.Report:
    """The result of a report as the PDF miner makes it."""
    return miner._result_of(
        miner.PdfReport(
            record=record,
            file_name=f"Borehole_{record}_Rep01.pdf; Borehole_{record}_Rep02.pdf",
            efficiency=None,
            tests=(pdf_log.PdfTest(1.5, 12), pdf_log.PdfTest(3.0, 50)),
            layers=(
                pdf_log.SoilLayer(0.0, frozenset({"CLAY"})),
                pdf_log.SoilLayer(1.0, frozenset()),
            ),
        )
    )


def _only(folder: Path, kind: str) -> results.BoreholeResult:
    (result,) = results.read(folder, kind)
    return result


def test_the_columns_of_a_test_hold_what_the_ags_miner_keeps() -> None:
    assert set(ags_miner.TEST_AS_WRITTEN_COLUMNS) <= set(results.TEST_COLUMNS)


def test_a_result_read_back_is_the_result_written(tmp_path: Path) -> None:
    path = results.write(_ags_report(), tmp_path)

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
    results.write(_ags_report(), tmp_path)

    depths = _only(tmp_path, "AGS").tests["depth_m"].tolist()
    assert depths[:2] == [1.5, 3.0]
    assert depths[2] is None


def test_the_layers_of_an_ags_report(tmp_path: Path) -> None:
    results.write(_ags_report(), tmp_path)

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
    path = results.write(_pdf_report(), tmp_path)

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
        results.write(_ags_report(record), tmp_path)
    results.write(_pdf_report(9), tmp_path)

    assert [result.record for result in results.read(tmp_path, "AGS")] == [9, 10, 100]
    assert [result.record for result in results.read(tmp_path, "PDF")] == [9]


def test_a_folder_without_results_gives_none(tmp_path: Path) -> None:
    assert list(results.read(tmp_path, "AGS")) == []


def test_a_kind_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kind"):
        results.write(dataclasses.replace(_ags_report(), kind="XLS"), tmp_path)
    with pytest.raises(ValueError, match="kind"):
        list(results.read(tmp_path, "XLS"))


def test_a_result_is_written_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*arguments: object, **options: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(json, "dump", fail)

    with pytest.raises(OSError, match="the disk is full"):
        results.write(_ags_report(), tmp_path)

    assert list(tmp_path.rglob("*.*")) == []


def test_a_second_result_of_a_record_takes_the_place_of_the_first(
    tmp_path: Path,
) -> None:
    results.write(_ags_report(), tmp_path)
    again = _ags_report()
    results.write(dataclasses.replace(again, tests=again.tests[:1]), tmp_path)

    assert len(_only(tmp_path, "AGS").tests) == 1


@pytest.mark.parametrize("cell", [float("inf"), float("-inf")])
def test_an_infinite_cell_is_no_text_as_it_is_no_number(cell: float) -> None:
    assert results.text(cell) is None
    assert results.number(cell) is None


def _ags_report_of_every_kind_of_cell() -> results.Report:
    """A report as the AGS miner makes it, its cells of every kind it holds."""
    tests = pd.DataFrame(
        {
            "LOCA_ID": ["BH01"] * 4,
            "Depth": ["1.50", " 3.0 ", "", "nan"],
            "ISPT_MAIN": ["16", " 7 ", pd.NA, "0"],
            "ISPT_NVAL": ["16", "", None, "50"],
            "ISPT_REP": ["N=16", pd.NA, "  ", results.REFUSED],
            "ISPT_WAT": [pd.NA] * 4,
            "ISPT_ERAT": ["72", pd.NA, pd.NA, "81.5"],
            "main_as_written": ["16", "7", None, "0"],
            "nval_as_written": ["16", None, None, "50"],
            "reported_as_written": ["N=16\u00b0", None, None, "N=50/75"],
            "increment_blows": ["2,2,3,4,4,5", None, None, "8,50"],
            "increment_penetrations_mm": ["75,75,75,75,75,75", None, None, "75,75"],
            "main_drive_blows": pd.Series([16, None, None, 50], dtype=object),
            "main_drive_penetration_mm": pd.Series(
                [300.0, None, None, 75], dtype=object
            ),
            "outcome": [increments.COMPLETE, None, None, increments.SHORT],
            "energy_ratio_percent": [72.0, float("nan"), float("nan"), 81.5],
        }
    )
    soil = pd.DataFrame(
        {
            "LOCA_ID": ["BH01"] * 7,
            "top_depth": ["0.00", "1.20", "2.00", "3.5", "4.0", "", "6.0"],
            "bottom_depth": ["1.20", "2.00", "", "4", "5", "5.5", pd.NA],
            "soil_types": [
                {"SAND", "NOT A SOIL TYPE"},
                {"SILT", "CLAY", "SAND"},
                set(),
                None,
                float("nan"),
                {"GRAVEL"},
                {"NOT A SOIL TYPE"},
            ],
            "GEOL_NAME": [pd.NA] * 7,
        }
    )
    # The density terms as the miner finds them in the layers of a file.
    density = ags_miner._density_layers(
        pd.DataFrame(
            {
                "GEOL_TOP": ["0.00", "", "nan", "inf", " 2 ", "3.0", pd.NA],
                "GEOL_BASE": ["1.20", "2.0", "3.0", "4.0", "", "nan", "5.0"],
                "GEOL_DESC": [
                    "Loose SAND",
                    "Dense SAND",
                    "Dense SAND",
                    "Dense SAND",
                    "Dense SAND",
                    "Medium  dense SAND",
                    "Dense SAND",
                ],
            }
        ),
        ["loose", "dense"],
    )
    # The stage gives Python ints; a numpy integer is a defence, in case a
    # caller other than the stage gives one.
    record = np.int64(7)
    return ags_miner._result_of(
        record,  # ty: ignore[invalid-argument-type]
        Path("/somewhere/7/Borehole_7_AGS01.ags"),
        efficiency=np.float64(72.0),
        groundwater_m=2.3,
        diameter=np.float64(100.0),
        casing_diameter=float("nan"),
        tests=ags_miner._stored_tests(tests),
        soil_layers=ags_miner._stored_soil_layers(soil),
        density_layers=density,
    )


def _test_row(depth: float | None, main: str | None, **cells: Any) -> dict[str, Any]:
    return {"depth_m": depth, "main": main} | {
        column: cells.get(column) for column in results.TEST_COLUMNS[2:]
    }


def test_the_result_of_an_ags_report_is_written_as_it_was(tmp_path: Path) -> None:
    path = results.write(_ags_report_of_every_kind_of_cell(), tmp_path)

    # Every byte: a character that is not ASCII (in a reported value) written
    # as it is, not as an escape, the order of the keys, how a number is written, the text
    # of a cell without the spaces around it, an empty cell as none, a
    # number that is not finite as none; of the layers, those in which a
    # type was read, the known types in alphabetical order; of the terms of
    # density, those with a top.
    assert path == tmp_path / "ags" / "7.json"
    assert path.read_text(encoding="utf-8") == json.dumps(
        {
            "record": 7,
            "kind": "AGS",
            "source_file": "Borehole_7_AGS01.ags",
            "hammer_efficiency_percent": 72.0,
            "measured_gwl_m": 2.3,
            "borehole_diameter_mm": 100.0,
            "casing_diameter_mm": None,
            "tests": [
                _test_row(
                    1.5,
                    "16",
                    nval="16",
                    reported="N=16",
                    main_as_written="16",
                    nval_as_written="16",
                    reported_as_written="N=16\u00b0",
                    increment_blows="2,2,3,4,4,5",
                    increment_penetrations_mm="75,75,75,75,75,75",
                    main_drive_blows=16,
                    main_drive_penetration_mm=300.0,
                    outcome=increments.COMPLETE,
                    energy_ratio_percent=72.0,
                ),
                _test_row(3.0, "7", main_as_written="7"),
                _test_row(None, None),
                _test_row(
                    None,
                    "0",
                    nval="50",
                    reported="refused",
                    main_as_written="0",
                    nval_as_written="50",
                    reported_as_written="N=50/75",
                    increment_blows="8,50",
                    increment_penetrations_mm="75,75",
                    main_drive_blows=50,
                    main_drive_penetration_mm=75.0,
                    outcome=increments.SHORT,
                    energy_ratio_percent=81.5,
                ),
            ],
            "soil_layers": [
                {"top_depth_m": 0.0, "bottom_depth_m": 1.2, "soil_types": ["SAND"]},
                {
                    "top_depth_m": 1.2,
                    "bottom_depth_m": 2.0,
                    "soil_types": ["CLAY", "SAND", "SILT"],
                },
                {"top_depth_m": None, "bottom_depth_m": 5.5, "soil_types": ["GRAVEL"]},
                {"top_depth_m": 6.0, "bottom_depth_m": None, "soil_types": []},
            ],
            "density_layers": [
                {"top_depth_m": 0.0, "bottom_depth_m": 1.2, "density_term": "loose"},
                {"top_depth_m": 2.0, "bottom_depth_m": None, "density_term": "dense"},
                {
                    "top_depth_m": 3.0,
                    "bottom_depth_m": None,
                    "density_term": "medium dense",
                },
            ],
        },
        ensure_ascii=False,
    )


@pytest.mark.parametrize(
    ("cell", "text"),
    [
        (" 12 ", "12"),
        ("N=50/75", "N=50/75"),
        (12, "12"),
        (np.int64(12), "12"),
        (12.0, "12"),
        (np.float64(12.0), "12"),
        (-0.0, "0"),
        (1e20, "100000000000000000000"),
        (72.5, "72.5"),
        (np.float64(0.1), "0.1"),
        ("", None),
        ("  ", None),
        (None, None),
        (pd.NA, None),
        (float("nan"), None),
    ],
)
def test_a_cell_is_read_as_text(cell: object, text: str | None) -> None:
    assert results.text(cell) == text


@pytest.mark.parametrize(
    ("cell", "number"),
    [
        ("1.50", 1.5),
        (" 2 ", 2.0),
        (12, 12.0),
        (np.int64(3), 3.0),
        (np.float64(0.1), 0.1),
        (-0.0, -0.0),
        ("abc", None),
        ("", None),
        (None, None),
        (pd.NA, None),
        (float("nan"), None),
        ("nan", None),
        ("inf", None),
        ("1e400", None),
    ],
)
def test_a_cell_is_read_as_a_number(cell: object, number: float | None) -> None:
    read = results.number(cell)
    assert read == number
    assert read is None or type(read) is float


def test_the_rows_of_a_report_have_the_columns_of_a_result() -> None:
    assert results.SptTest._fields == results.TEST_COLUMNS
    assert results.SoilLayer._fields == results.SOIL_LAYER_COLUMNS
    assert results.DensityLayer._fields == results.DENSITY_LAYER_COLUMNS


def test_the_soil_types_of_a_layer_are_the_known_ones_once_in_order() -> None:
    assert results.known_soil_types(["SILT", "CLAY", "SILT", "NOT A TYPE"]) == (
        "CLAY",
        "SILT",
    )
    assert results.known_soil_types(frozenset()) == ()


def test_a_report_is_written_as_it_is_given(tmp_path: Path) -> None:
    report = results.Report(
        record=12,
        kind="PDF",
        source_file="a.pdf; b.pdf",
        hammer_efficiency_percent=None,
        measured_gwl_m=None,
        borehole_diameter_mm=None,
        casing_diameter_mm=None,
        tests=(results.SptTest(1.5, "12 for 50mm", reported=results.REFUSED),),
        soil_layers=(results.SoilLayer(0.0, None, ("CLAY", "SAND")),),
    )

    path = results.write(report, tmp_path)

    assert path == tmp_path / "pdf" / "12.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert list(written) == [
        "record",
        "kind",
        "source_file",
        "hammer_efficiency_percent",
        "measured_gwl_m",
        "borehole_diameter_mm",
        "casing_diameter_mm",
        "tests",
        "soil_layers",
        "density_layers",
    ]
    assert written["tests"] == [
        dict(zip(results.TEST_COLUMNS, report.tests[0], strict=True))
    ]
    assert written["soil_layers"] == [
        {"top_depth_m": 0.0, "bottom_depth_m": None, "soil_types": ["CLAY", "SAND"]}
    ]
    assert written["density_layers"] == []
    result = _only(tmp_path, "PDF")
    assert (result.record, result.source_file) == (12, "a.pdf; b.pdf")
    assert result.tests["main"].tolist() == ["12 for 50mm"]


_FIELDS = (
    "record",
    "kind",
    "source_file",
    "hammer_efficiency_percent",
    "measured_gwl_m",
    "borehole_diameter_mm",
    "casing_diameter_mm",
    "tests",
    "soil_layers",
    "density_layers",
)
"""The fields of a result, as the stage writes them."""


def _rewrite(path: Path, change: Any) -> None:
    """Read a result, change it with a function, and write it back."""
    written = json.loads(path.read_text(encoding="utf-8"))
    change(written)
    path.write_text(json.dumps(written), encoding="utf-8")


@pytest.mark.parametrize("field", _FIELDS)
def test_a_result_that_lacks_a_field_is_refused_with_what_to_run(
    tmp_path: Path, field: str
) -> None:
    """A result written before the stage wrote the field: it is not read."""
    path = results.write(_ags_report(), tmp_path)
    _rewrite(path, lambda written: written.pop(field))

    with pytest.raises(InputError) as raised:
        list(results.read(tmp_path, "AGS"))

    assert str(raised.value) == (
        f"{path} lacks the fields {field}: it was written by an earlier version "
        "of gex. Run `gex extract --only spt` again."
    )


@pytest.mark.parametrize(
    ("rows", "column", "words"),
    [
        *(("tests", column, "tests") for column in results.TEST_COLUMNS),
        *(
            ("soil_layers", column, "soil layers")
            for column in results.SOIL_LAYER_COLUMNS
        ),
        *(
            ("density_layers", column, "density layers")
            for column in results.DENSITY_LAYER_COLUMNS
        ),
    ],
)
def test_a_result_whose_rows_lack_a_column_is_refused_with_what_to_run(
    tmp_path: Path, rows: str, column: str, words: str
) -> None:
    """A column taken from the last row alone is refused too: the stage writes
    every column in every row, null where the row has no value. Before, such
    a column was read as empty, and the build stored nothing in it."""
    path = results.write(_ags_report(), tmp_path)
    _rewrite(path, lambda written: written[rows][-1].pop(column))

    with pytest.raises(InputError) as raised:
        list(results.read(tmp_path, "AGS"))

    assert str(raised.value) == (
        f"{path} lacks the columns {column} in its {words}: it was written by an "
        "earlier version of gex. Run `gex extract --only spt` again."
    )


def test_a_whole_result_whose_values_are_all_empty_is_read(tmp_path: Path) -> None:
    """The stage writes an empty value as null, never by leaving its key out."""
    empty = results.Report(
        record=5,
        kind="AGS",
        source_file="a.ags",
        hammer_efficiency_percent=None,
        measured_gwl_m=None,
        borehole_diameter_mm=None,
        casing_diameter_mm=None,
        tests=(results.SptTest(None, None),),
        soil_layers=(results.SoilLayer(None, None, ()),),
        density_layers=(results.DensityLayer(0.0, None, None),),
    )
    without_rows = dataclasses.replace(empty, record=6, tests=(), soil_layers=())
    without_rows = dataclasses.replace(without_rows, density_layers=())
    results.write(empty, tmp_path)
    results.write(without_rows, tmp_path)

    first, second = results.read(tmp_path, "AGS")

    assert first.hammer_efficiency_percent is None
    assert first.tests.to_dict("records") == [dict.fromkeys(results.TEST_COLUMNS)]
    assert first.soil_layers.to_dict("records") == [
        {"top_depth_m": None, "bottom_depth_m": None, "soil_types": ()}
    ]
    assert first.density_layers.to_dict("records") == [
        {"top_depth_m": 0.0, "bottom_depth_m": None, "density_term": None}
    ]
    assert (second.tests.empty, second.soil_layers.empty) == (True, True)
    assert second.density_layers.empty
