"""Reading the values beside a CPT trace by label and layout.

The layouts and labels of the grids are those of sheets of the NZGD records
named in the comments, and so are most of their remarks and numbers. Any
name in them, of a site, a company, a rig or a person, is made up.
"""

from typing import Any

import pytest

from geotech_extract.cpt import grids, supplemental, supplemental_choice
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import (
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    TERMINATION_REASON,
    Finding,
)
from geotech_extract.result_files import FINDING_COLUMNS

EMPTY = float("nan")


def _found(grid: list[list[Any]], quantity: str) -> list[Finding]:
    return [
        finding
        for finding in supplemental.read_grid(grid).findings
        if finding.quantity == quantity
    ]


def _one(grid: list[list[Any]], quantity: str) -> Finding:
    found = _found(grid, quantity)
    assert len(found) == 1, found
    return found[0]


def _values(grid: list[list[Any]], quantity: str) -> list[tuple[float | None, str]]:
    return [(finding.value, finding.kind) for finding in _found(grid, quantity)]


# Where the value of a label stands.


def test_a_value_is_read_right_of_its_label() -> None:
    # 2629, CPT_2629_Raw01.xls, sheet Header.
    grid = [["Ground level", 0], ["Predrill", 0], ["Penetration Depth", 20]]

    finding = _one(grid, PREDRILL_DEPTH)

    assert (finding.value, finding.kind) == (0.0, labels.STATED)
    assert (finding.label, finding.written) == ("Predrill", "0")
    assert (finding.row, finding.column) == (1, 0)


def test_a_value_is_read_under_its_label_where_the_labels_run_across() -> None:
    # 22335, CPT_22335_Raw02.xls, sheet Sounding_Header.
    grid = [
        ["PointID", "ProbeID", "Date", "GWL", "Predrill", "AreaFactorA", "TotalDepth"],
        ["CPT01", 4473, "2012-05-17 00:00:00", 1.86, 0, EMPTY, 20.06],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [(1.86, labels.STATED)]
    assert _values(grid, PREDRILL_DEPTH) == [(0.0, labels.STATED)]
    assert _found(grid, CONE_AREA_RATIO) == []


def test_the_value_may_stand_as_far_as_three_columns_to_the_right() -> None:
    # 110096, CPT_110096_Raw01.CSV.
    grid = [["PREDRILLED DEPTH:", "", "", "0"], ["TEST DEPTH:", "", "", "6.9M"]]

    assert _values(grid, PREDRILL_DEPTH) == [(0.0, labels.STATED)]


def test_a_cell_further_to_the_right_is_not_the_value_of_the_label() -> None:
    # 37210, CPT_37210_Raw02.xlsx, sheet Header ASTM: the row of the predrill,
    # with its value taken out, holds the name of a standard ten columns on.
    grid = [["Predrill:", *[EMPTY] * 3, 0.5, *[EMPTY] * 5, "ISO 22476-1:2012"]]

    assert _found(grid, PREDRILL_DEPTH) == []


def test_the_value_of_one_label_stands_four_columns_to_the_right() -> None:
    # 30903 and 37418, CPT_30903_Raw01.CSV: the only sheets with this label
    # and nothing nearer hold its value four columns on.
    grid = [["Pre-Drill depth:", "", "", "", "1m"], ["Assumed GWL:", "", "", "", "nil"]]

    finding = _one(grid, PREDRILL_DEPTH)

    assert (finding.value, finding.written) == (1.0, "1m")
    assert _found(grid, GROUNDWATER_LEVEL) == []


def test_a_label_is_known_whatever_its_case_its_spaces_and_its_closing_colon() -> None:
    # 1, CPT_1_RAW01.txt.
    grid = [["Waterlevel:", "0.00"], ["PreDrill:", "0.80"], ["E", "Coordinate: 0.00"]]

    assert _values(grid, PREDRILL_DEPTH) == [(0.8, labels.STATED)]


def test_a_label_may_hold_its_value_in_its_own_cell() -> None:
    # 114391, CPT_114391_Raw01.xls, sheet Header ASTM; 93662, sheet Bore Log.
    grid = [["Pre drill depth: 0.70", EMPTY], [EMPTY, EMPTY], [EMPTY, "GWL: 1.5m"]]

    predrill = _one(grid, PREDRILL_DEPTH)
    level = _one(grid, GROUNDWATER_LEVEL)

    assert (predrill.value, predrill.label, predrill.written) == (
        0.7,
        "Pre drill depth",
        "0.70",
    )
    assert (level.value, level.kind, level.row, level.column) == (
        1.5,
        labels.STATED,
        2,
        1,
    )


def test_a_number_written_with_its_unit_is_read() -> None:
    # 378, CPT_378_AGS01.xls; 30106, CPT_30106_Raw01.xlsx, sheet Data.
    grid = [["Pre-Drill:", "10.0m"], ["Assumed GWL", "1.00m"]]

    assert _values(grid, PREDRILL_DEPTH) == [(10.0, labels.STATED)]
    assert _values(grid, GROUNDWATER_LEVEL) == [(1.0, labels.ASSUMED)]


def test_a_note_of_the_unit_beside_an_empty_value_is_not_a_value() -> None:
    # 2474, CPT_2474_AGS02.xls, sheet TabulatedData.
    grid = [
        ["Pre-Drill:", EMPTY, "m below ground level"],
        ["Assumed GWL:", EMPTY, "m below ground level"],
    ]

    assert supplemental.read_grid(grid).findings == ()


def test_a_decimal_comma_is_read_as_a_decimal_point() -> None:
    # 2448, CPT_2448_Raw01.TXT writes its numbers with commas.
    grid = [["PreDrill:", "0,20"]]

    assert _values(grid, PREDRILL_DEPTH) == [(0.2, labels.STATED)]


def test_a_label_may_be_set_apart_from_its_value_by_a_space_or_an_equals_sign() -> None:
    # 73085, CPT_73085_Raw01.xls, sheet Bore Log; 56157, sheet CPT Input;
    # 5329, CPT_5329_Raw01.xlsx, sheet General.
    assert _values([["GWL 1.93m", "15.0m"]], GROUNDWATER_LEVEL) == [
        (1.93, labels.STATED)
    ]
    assert _values([["GWL=", 1.7]], GROUNDWATER_LEVEL) == [(1.7, labels.STATED)]
    assert _values([["SWL = Wet at 3.4m.b.g.l"]], GROUNDWATER_LEVEL) == [
        (3.4, labels.STATED)
    ]


def test_a_label_cut_in_two_by_the_columns_of_a_text_file_is_read_whole() -> None:
    # 99423, CPT_99423_Raw01.txt; 11939, CPT_11939_Raw01.xls, sheet Sheet1.
    words = [
        ["Predrill", ":-0.80"],
        ["Ground", "level", ":0.00"],
        ["Water", "level", ":-1.20"],
    ]
    cut = [
        ["Waterl", "evel: -0.60"],
        ["PreDri", "ll: 0.00"],
        ["E Coord", "inate: 0.00"],
    ]

    level = _one(words, GROUNDWATER_LEVEL)

    assert (level.value, level.label, level.written) == (1.2, "Waterlevel", "-1.20")
    assert (level.row, level.column) == (2, 0)
    assert _values(words, PREDRILL_DEPTH) == [(0.8, labels.STATED)]
    assert _values(cut, GROUNDWATER_LEVEL) == [(0.6, labels.STATED)]
    assert _values(cut, PREDRILL_DEPTH) == [(0.0, labels.STATED)]
    assert supplemental.read_grid(words).unread == ()


def test_rows_of_several_soundings_under_one_label_are_not_read_unless_they_agree() -> (
    None
):
    # 26454, CPT_26454_Raw01.xlsx, sheet CPT SUMMARY SHEET: the record is the
    # sounding of the third row.
    grid = [
        [
            "PointID",
            "END_DEPTH",
            "CONE_ID",
            "PRE_DRILLED_/_INSPECTION_PIT",
            "REFUSAL_FACTOR",
        ],
        ["CPT01", 8.5501, "S15CFIIP.835", 0.3, "Tip load"],
        ["CPT02", 24.37, "S15CFIIP.835", 0.3, "Artesian water risk"],
        ["CPT03", 24.5, "S15CFIIP.835", 0.3, "Artesian water risk"],
    ]

    reason = _one(grid, TERMINATION_REASON)

    assert _values(grid, PREDRILL_DEPTH) == [(0.3, labels.STATED)]
    assert (reason.kind, reason.written, reason.value) == (
        labels.REFUSED,
        "Tip load",
        None,
    )
    assert "rows" in reason.note


def test_a_level_in_the_row_of_another_push_of_the_sounding_is_read() -> None:
    # 108030, CPT_108030_Raw01.xls, sheet General: two pushes of one test.
    grid = [
        ["Job No", "Test No", "Sounding No", "Predrilled", "SWL", "Target Depth"],
        [15380, "CPTu001", 11, EMPTY, EMPTY, EMPTY],
        [15380, "CPTu001", 1, EMPTY, "4.80", "yes"],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [(4.8, labels.STATED)]
    assert _one(grid, TERMINATION_REASON).kind == labels.TARGET_DEPTH
    assert _found(grid, PREDRILL_DEPTH) == []


def test_a_value_in_the_row_of_another_sounding_is_not_read() -> None:
    # 26454, CPT_26454_Raw01.xlsx, sheet CPT SUMMARY SHEET: the first sounding
    # has no predrill written; the 0.3 is the second's and the third's.
    grid = [
        [
            "PointID",
            "END_DEPTH",
            "CONE_ID",
            "PRE_DRILLED_/_INSPECTION_PIT",
            "CASING_DEPTH",
        ],
        ["CPT01", 8.5501, "S15CFIIP.835", EMPTY, EMPTY],
        ["CPT02", 24.37, "S15CFIIP.835", 0.3, EMPTY],
        ["CPT03", 24.5, "S15CFIIP.835", 0.3, EMPTY],
    ]

    assert supplemental.read_grid(grid).findings == ()


def test_rows_of_long_names_and_units_under_the_labels_are_not_rows_of_values() -> None:
    # 15321, CPT_15321_Raw02.xlsx, sheet CPT_GENERAL.
    grid = [
        ["PointID", "End_Depth", "Pre_drilled_Depth", "Water_Depth", "Zero_Location"],
        [
            "Point ID",
            "End Depth",
            "Pre-drilled Depth ",
            "Offshore Water Depth ",
            "Zero",
        ],
        [EMPTY, "m", "m", "m", EMPTY],
        ["CPT01", "12.4", "0", EMPTY, "surface"],
    ]

    assert supplemental.read_grid(grid).findings == ()


def test_two_pushes_of_one_sounding_with_different_predrills_give_none() -> None:
    # 103387, CPT_103387_Raw01.xls, sheet General.
    grid = [
        ["Job No", "Test No", "Sounding No", "Predrilled", "SWL", "Target Depth"],
        [15065, "CPTu602", 12, "6.20", EMPTY, EMPTY],
        [15065, "CPTu602", 2, "1.40", "1.43", EMPTY],
    ]

    assert _values(grid, PREDRILL_DEPTH) == [(None, labels.REFUSED)]
    # The level stands in the row of the other push: it is the sounding's.
    assert _values(grid, GROUNDWATER_LEVEL) == [(1.43, labels.STATED)]


# Units.


def test_a_label_in_centimetres_gives_metres() -> None:
    # 31343, CPT_31343_Raw01.xls; 105084, CPT_105084_Raw01.xls, sheet CPTU.
    grid = [["Prehole depth [cm]:", 13], ["Hydrostatic line [cm]:", 500]]

    predrill = _one(grid, PREDRILL_DEPTH)
    level = _one(grid, GROUNDWATER_LEVEL)

    assert predrill.value == pytest.approx(0.13)
    assert predrill.note == "was converted from cm to m"
    # The level a program is given for its line of hydrostatic pressure.
    assert (level.value, level.kind) == (5.0, labels.ASSUMED)


def test_a_label_without_a_unit_is_in_centimetres_where_the_depths_are() -> None:
    # 8673, CPT_8673_Raw01.xls: a prehole of 100 and depths from 101, in cm.
    grid = [
        ["Prehole depth:", 100],
        ["Hydrostatic line:", 0],
        ["Depth [cm]", "Qc [MPa]", "Fs [KPa]"],
        [101, 0, 9.93],
    ]

    finding = _one(grid, PREDRILL_DEPTH)

    assert (finding.value, finding.kind) == (1.0, labels.STATED)
    assert finding.note == "was converted from cm to m"
    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]


def test_a_label_without_a_unit_is_refused_where_the_depths_are_not_in_centimetres() -> (
    None
):
    # 8685, CPT_8685_Raw01.xls: 120 over depths in metres from 1.21: the
    # program wrote centimetres. 157335, sheet raw data: 1.5 over depths
    # without a unit from 151: it wrote metres. 12254: no telling.
    for grid in (
        [["Prehole depth:", 120], ["Depth [m]", "Qc [MPa]"], [1.21, 0.4]],
        [["Prehole Depth:", 1.5], ["Depth", "Qc", "Fs"], [151, 0, 0]],
        [["Hydrostatic line:", 1], ["Depth [m]", "Qc [MPa]"], [0.01, 0.02]],
    ):
        finding = supplemental.read_grid(grid).findings[0]

        assert (finding.value, finding.kind) == (None, labels.REFUSED)
        assert "unit" in finding.note


def test_a_zero_under_a_label_without_a_unit_is_a_zero() -> None:
    # 12254, CPT_12254_Raw01.xls.
    grid = [["Prehole depth:", 0], ["Depth [m]", "Qc [MPa]"], [0.01, 0.02]]

    assert _values(grid, PREDRILL_DEPTH) == [(0.0, labels.STATED)]


def test_a_unit_written_with_the_value_that_is_not_the_labels_is_refused() -> None:
    # 24475, CPT_24475_Raw01.xls: "12m" over depths in centimetres from 12.
    grid = [["Prehole depth:", "12m"], ["Depth [cm]", "Qc [MPa]"], [12, 3.05]]

    assert _values(grid, PREDRILL_DEPTH) == [(None, labels.REFUSED)]


# Groundwater: what kind of figure.


def test_a_zero_left_by_the_logging_program_is_not_a_groundwater_level() -> None:
    # 2629, CPT_2629_Raw01.xls, sheet Header; 1, CPT_1_RAW01.txt.
    for grid in ([["Water level", 0]], [["Waterlevel:", "0.00"]]):
        finding = _one(grid, GROUNDWATER_LEVEL)

        assert (finding.value, finding.kind) == (None, labels.NOT_GIVEN)
        assert finding.note == "0 is what the field holds before anything is entered"


def test_a_negative_level_is_a_depth_below_the_ground() -> None:
    # 30106, CPT_30106_Raw01.xlsx, sheet Header.
    finding = _one(
        [["Water level", -1.2], ["Reference level", EMPTY]], GROUNDWATER_LEVEL
    )

    assert (finding.value, finding.kind, finding.written) == (
        1.2,
        labels.STATED,
        "-1.2",
    )
    assert finding.note == "was written as a level: negative is below the ground"


def test_a_depth_written_positive_under_a_label_of_levels_is_kept_and_noted() -> None:
    # 38411, CPT_38411_Raw03.xlsx, sheet Header.
    finding = _one([["Water level", 1.22]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (1.22, labels.STATED)
    assert "positive" in finding.note


def test_a_negative_assumed_level_is_a_depth_too() -> None:
    # 75761, CPT_75761_Raw01.xls, sheet TabulatedData.
    finding = _one([["Assumed GWL:", -2, "m below ground level"]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (2.0, labels.ASSUMED)
    assert finding.note == "was written as a level: negative is below the ground"


def test_a_note_that_the_level_was_dipped_makes_it_measured() -> None:
    # 160245, CPT_160245_Raw01.xlsx, sheet Header ASTM.
    note = "Water level determined with electric dip meter"
    grid = [["Water level (m):", "-1.0", EMPTY, note], ["Reference level:", EMPTY]]

    reading = supplemental.read_grid(grid)

    assert [(f.value, f.kind) for f in reading.findings] == [(1.0, labels.MEASURED)]
    assert reading.unread == ()


def test_a_level_of_thirty_metres_in_a_program_field_is_what_it_was_left_with() -> None:
    # 25, CPT_25_RAW01.txt; 56565, CPT_56565_Raw01.xlsx, sheet Sheet1.
    for grid in ([["Waterlevel:", "-30.00"]], [["Waterlevel: -30.00"]]):
        finding = _one(grid, GROUNDWATER_LEVEL)

        assert (finding.value, finding.kind) == (None, labels.NOT_GIVEN)
        assert "30, 60 and 100 m" in finding.note


def test_an_assumed_level_is_read_as_assumed() -> None:
    # 1, CPT_1_AGS01.xls, sheet TabulatedData.
    grid = [["Pre-Drill:", 0.8, "m below ground level"], ["Assumed GWL:", 1, "m bgl"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(1.0, labels.ASSUMED)]


def test_an_assumed_level_of_zero_is_not_given() -> None:
    # 439, CPT_439_AGS01.xls; 128124, CPT_128124_Raw01.xls, sheet Presentation.
    for grid in ([["Assumed GWL:", 0]], [["Assumed GWL: 0.00 m"]]):
        assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]


def test_a_remark_that_says_estimated_and_assumed_gives_an_estimated_level() -> None:
    # Made up: the words "estimated" are looked for before "assumed".
    grid = [["Comments:", "water level estimated at 2.0 m, assumed"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(2.0, labels.ESTIMATED)]


def test_the_label_says_whether_a_level_was_dipped_or_derived() -> None:
    # 31875 and 31323, sheet Description; 71730, sheet TabulatedData.
    assert _values([["Dipped GWL (m):", 0.4]], GROUNDWATER_LEVEL) == [
        (0.4, labels.MEASURED)
    ]
    assert _values([["Derived GWL (m):", 2.6]], GROUNDWATER_LEVEL) == [
        (2.6, labels.DERIVED)
    ]
    assert _values([["Measured GWL:", 1.22]], GROUNDWATER_LEVEL) == [
        (1.22, labels.MEASURED)
    ]


def test_a_cell_of_origin_says_what_kind_of_level_it_is() -> None:
    # 71714 and 71753, sheet CPT_Details.
    estimated = [
        ["Predrill", 0],
        ["Water Level", 1.28],
        ["Water Level Origin", "Estimated"],
    ]
    measured = [["Water Level", 3.7], ["Water Level Origin", "Measured"]]

    assert _values(estimated, GROUNDWATER_LEVEL) == [(1.28, labels.ESTIMATED)]
    assert _values(measured, GROUNDWATER_LEVEL) == [(3.7, labels.MEASURED)]


def test_a_cell_of_origin_is_read_under_its_label_too() -> None:
    # 134798, CPT_134798_Raw01.xls, sheet CPT Setup.
    grid = [
        [
            "Predrill (m)",
            "Water Level (m)",
            "Water Level Origin",
            "Sleeve Offset Applied (m)",
        ],
        [EMPTY, 1.6, "Measured", 0.08],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [(1.6, labels.MEASURED)]
    assert _found(grid, PREDRILL_DEPTH) == []


def test_a_zero_is_a_level_only_where_the_sheet_says_it_was_measured() -> None:
    # 139636, CPT_139636_Raw01.xlsx, sheet CPT Setup holds 0 | Estimated; the
    # same row with Measured is how the sheets of that program say a level
    # was measured (134798).
    head = ["Predrill (m)", "Water Level (m)", "Water Level Origin"]

    estimated = _one([head, [0, 0, "Estimated"]], GROUNDWATER_LEVEL)
    measured = _one([head, [0, 0, "Measured"]], GROUNDWATER_LEVEL)

    assert (estimated.value, estimated.kind) == (None, labels.NOT_GIVEN)
    assert (measured.value, measured.kind) == (0.0, labels.MEASURED)


def test_a_zero_under_a_label_that_says_dipped_is_not_given() -> None:
    # 47675, CPT_47675_Raw01.xls, sheet Description: the label heads a field
    # that holds 0 whether the hole was dipped or not.
    grid = [["Derived GWL (m):", 0], ["Dipped GWL (m):", 0]]

    assert _values(grid, GROUNDWATER_LEVEL) == [
        (None, labels.NOT_GIVEN),
        (None, labels.NOT_GIVEN),
    ]


def test_words_in_the_place_of_a_level_say_why_there_is_none() -> None:
    # 76022 and 36203, Assumed GWL; 8949, sheet Header; 56322, sheet Header.
    assert _values([["Assumed GWL:", "Not encountered"]], GROUNDWATER_LEVEL) == [
        (None, labels.NOT_ENCOUNTERED)
    ]
    assert _values([["Assumed GWL", "nil"]], GROUNDWATER_LEVEL) == [
        (None, labels.NOT_GIVEN)
    ]
    assert _values([["Water level:", "-"]], GROUNDWATER_LEVEL) == [
        (None, labels.NOT_GIVEN)
    ]
    assert _values([["GWL", "Unknown"]], GROUNDWATER_LEVEL) == [
        (None, labels.NOT_GIVEN)
    ]


def test_a_hole_dipped_dry_gives_no_level() -> None:
    # 208002, CPT_208002_Raw01.xlsx, sheet Cover Page.
    finding = _one([["Water depth (m):", "4.3m dry"]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind, finding.written) == (
        None,
        labels.NOT_ENCOUNTERED,
        "4.3m dry",
    )


def test_a_level_dipped_at_the_end_of_the_hole_is_measured() -> None:
    # 59079, CPT_59079_Raw01.xlsx, sheet Header.
    finding = _one([["Water level", "EOH - Dipped - GWL @ 3.4m"]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (3.4, labels.MEASURED)


def test_a_sentence_that_says_how_a_level_was_measured_gives_it() -> None:
    # 202514, CPT_202514_Raw01.xlsx, sheet General.
    grid = [
        ["Predrilled", "GWL", "Target Depth"],
        ["0.00", "Measured with dipmeter on completion at 4.28m", "Y"],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [(4.28, labels.MEASURED)]


def test_water_said_to_be_at_the_surface_is_a_measured_level_of_zero() -> None:
    # 110096, CPT_110096_Raw01.CSV.
    finding = _one([["GROUND WATER LEVEL:", "", "", "SURFACE 0.00"]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (0.0, labels.MEASURED)


def test_the_disclaimer_about_levels_is_not_a_label() -> None:
    # 157731, CPT_157731_Raw01.xlsx, sheet Test Information: the cell beside
    # the sentence names the rig.
    sentence = (
        "Where possible GWL is measured after testing, or estimated in the "
        "office. This may not represent the true GWL"
    )
    grid = [["Remarks Office", "Remarks Field", "Rig"], [sentence, "Sample 4", EMPTY]]

    reading = supplemental.read_grid(grid)

    assert reading.findings == ()
    assert reading.unread == ()


# The depth at which a hole collapsed.


def test_a_collapse_depth_under_a_groundwater_label_is_not_a_level() -> None:
    # 2562, CPT_2562_Raw01.xls, sheet General.
    grid = [["Predrilled", 0], ["SWL", "collapsed at 1.7 m"]]

    collapse = _one(grid, COLLAPSE_DEPTH)
    level = _one(grid, GROUNDWATER_LEVEL)

    assert (collapse.value, collapse.label, collapse.written) == (
        1.7,
        "SWL",
        "collapsed at 1.7 m",
    )
    assert (level.value, level.kind) == (None, labels.NOT_GIVEN)
    assert level.note == "the hole had collapsed"


def test_a_collapse_depth_is_read_however_it_is_worded() -> None:
    # 168312 (CSV); 88509, sheet Bore Log; 40751, sheet Header ASTM; 148117.
    for written, depth in (
        ("COLLAPSED 1.6M", 1.6),
        ("Collapse at 0.7m", 0.7),
        ("Hole collapse @ 1.1m", 1.1),
        ("Hole Collapse at -1.3m", 1.3),
        ("HOLE COLLAPASED AT 0.97M", 0.97),
    ):
        grid = [["Ground water level:", written]]

        assert _values(grid, COLLAPSE_DEPTH) == [(depth, labels.STATED)]


def test_a_collapse_is_known_however_it_is_spelt() -> None:
    # 9466, CPT_9466_Raw01.xls, sheet General; 210212, sheet General.
    assert _values([["SWL", "colllapsed at 0.1 m"]], COLLAPSE_DEPTH) == [
        (0.1, labels.STATED)
    ]
    grid = [["GWL", "Target Depth"], ["Collapsed dry when measured at 0.60m", "Yes"]]
    assert _values(grid, COLLAPSE_DEPTH) == [(0.6, labels.STATED)]
    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_ENCOUNTERED)]
    # 139792, CPT_139792_Raw01.xls, sheet CPT01.
    remark = [["Comments:", "GWL - Collapsed hole at 2.11m"]]
    assert _values(remark, COLLAPSE_DEPTH) == [(2.11, labels.STATED)]
    assert _found(remark, GROUNDWATER_LEVEL) == []


def test_a_hole_that_collapsed_dry_met_no_water() -> None:
    # 73274, CPT_73274_Raw01.xls, sheet Header.
    grid = [["Water level", "EOH - Dipped - Collapsed dry @ 0.7m"]]

    assert _values(grid, COLLAPSE_DEPTH) == [(0.7, labels.STATED)]
    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_ENCOUNTERED)]


def test_a_collapse_without_a_depth_gives_no_collapse_depth() -> None:
    # 40594, CPT_40594_Raw05.xls, sheet Header ASTM.
    grid = [["Water level (m):", "Hole Collapse"]]

    assert _found(grid, COLLAPSE_DEPTH) == []
    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]


def test_a_remark_gives_the_level_and_the_collapse_depth_it_states() -> None:
    # 16968, CPT_16968_Raw01.xls, sheet CPTU.
    grid = [["Comments:", "Target Depth 20m SWL 0.8m, Collapsed at 1.3m."]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(0.8, labels.STATED)]
    assert _values(grid, COLLAPSE_DEPTH) == [(1.3, labels.STATED)]
    assert _one(grid, TERMINATION_REASON).kind == labels.TARGET_DEPTH


def test_the_depth_of_a_collapse_has_a_label_of_its_own() -> None:
    # 54217, CPT_54217_Raw01.xls, sheet Description.
    finding = _one([["Hole Collapsed (m):", 1.2]], COLLAPSE_DEPTH)

    assert (finding.value, finding.kind) == (1.2, labels.STATED)


def test_the_depth_of_a_collapse_is_not_the_level_at_which_the_hole_was_dipped() -> (
    None
):
    # 126026, CPT_126026_Raw01.xls, sheet CPT_Details; 18650, sheet CPTU.
    dipped = "Hole dipped after testing, but had collapsed at 1.6 m and was dry."
    both = "0.8m water level 1.0m collapsed.Target depth achieved."

    assert _values([["Remarks Office", dipped]], COLLAPSE_DEPTH) == [
        (1.6, labels.STATED)
    ]
    assert _found([["Remarks Office", dipped]], GROUNDWATER_LEVEL) == []
    # A number before the word for the water is not read as a level.
    assert _found([["Comments:", both]], GROUNDWATER_LEVEL) == []
    assert _values([["Comments:", both]], COLLAPSE_DEPTH) == [(1.0, labels.STATED)]
    assert _values([["Comments:", both]], COLLAPSE_DEPTH) == [(1.0, labels.STATED)]


def test_a_level_dipped_is_read_from_a_remark_though_it_has_no_unit() -> None:
    # 25133, CPT_25133_Raw01.xls, sheet CPTU.
    grid = [["Comments:", "50MPA Refusal,Dipped Hole SWL .87 Collapsed 1.03"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(0.87, labels.MEASURED)]
    assert _values(grid, COLLAPSE_DEPTH) == [(1.03, labels.STATED)]
    # A whole number without a unit may count anything.
    assert supplemental.read_grid([["Comments:", "Collapsed 2 times"]]).findings == ()


def test_a_water_table_is_read_under_its_label() -> None:
    # 213224, CPT_213224_Raw01.xls, sheet HN22_0012 Header.
    grid = [
        [
            "Prehole Depth:",
            "Hydrostatic Line:",
            "Probe Code:",
            "Water Table",
            "Comments:",
        ],
        [0, 0, "MKJ650", "4.8m", EMPTY],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [
        (None, labels.NOT_GIVEN),
        (4.8, labels.STATED),
    ]


def test_the_depth_before_a_collapse_is_its_depth_only_where_the_words_end_there() -> (
    None
):
    # 18592, CPT_18592_Raw01.xls, sheet CPTU: 17.45 m is where the anchors
    # pulled up.
    remark = "Effective refusal (Anchors pulled up) 17.45m Collapse/SWL 3.3m"

    assert _found([["Comments:", remark]], COLLAPSE_DEPTH) == []
    assert _values([["Comments:", remark]], GROUNDWATER_LEVEL) == [(3.3, labels.STATED)]


# The predrill depth.


def test_a_negative_predrill_of_a_logger_is_a_depth() -> None:
    # 47954, CPT_47954_Raw01.TXT.
    finding = _one([["Waterlevel:", "-2.20"], ["PreDrill:", "-1.43"]], PREDRILL_DEPTH)

    assert (finding.value, finding.kind) == (1.43, labels.STATED)
    assert finding.note == "was written as a level: negative is below the ground"


def test_words_in_the_place_of_a_predrill_say_none_was_made_or_none_is_given() -> None:
    # 34470, CPT_34470_Raw01.csv; 168832, CPT_168832_Raw01.xls, sheet Cover Page.
    nothing = _one([["Pre-Drill:", "nil"]], PREDRILL_DEPTH)
    not_given = _one([["Predrill (m):", "-"]], PREDRILL_DEPTH)

    assert (nothing.value, nothing.kind, nothing.written) == (0.0, labels.STATED, "nil")
    assert (not_given.value, not_given.kind) == (None, labels.NOT_GIVEN)


def test_one_depth_among_words_under_a_predrill_label_is_the_predrill() -> None:
    # 36263, sheet TabulatedData; 171142, SCPT_171142_Raw01.CSV; 47943.
    for written, depth in (
        ("0.2 concrete cut", 0.2),
        ("VACUUM CLEARED TOP 1.5M", 1.5),
        ("0.15 (Concrete core)", 0.15),
    ):
        finding = _one([["Pre-Drill:", written]], PREDRILL_DEPTH)

        assert (finding.value, finding.kind, finding.written) == (
            depth,
            labels.STATED,
            written,
        )
        assert finding.note == "the one depth among the words"


def test_words_with_two_numbers_under_a_predrill_label_are_not_read() -> None:
    # 36260, CPT_36260_Raw03.xlsx, sheet TabulatedData.
    reading = supplemental.read_grid([["Pre-Drill:", "Predrill of 1.2-CPT02"]])

    assert reading.findings == ()
    assert [cell.text for cell in reading.unread] == ["Predrill of 1.2-CPT02"]


def test_a_remark_gives_the_predrill_it_states() -> None:
    # 168765, CPT_168765_Raw01.xlsx, sheet CPTU; 130253, sheet TabulatedData;
    # 64064, CPT_64064_Raw01.xls (under "Remark 2").
    for remark, depth in (
        ("Target Depth | Hole Collapsed Wet At 16.46m | Predrill = 0.14m", 0.14),
        ("Pre-drill 0.5m.  Refusal at 3.28m > 45 MPa", 0.5),
        ("Example Springs Depot, Pre Drill to 2.90 m", 2.9),
    ):
        finding = _one([["Comments:", remark]], PREDRILL_DEPTH)

        assert (finding.value, finding.kind, finding.label) == (
            depth,
            labels.STATED,
            "Comments:",
        )


def test_a_remark_that_names_the_predrill_without_its_depth_gives_none() -> None:
    # 219629, CPT_219629_Raw01.xlsx, sheet Test Information: the cell beside
    # the remark names the rig.
    grid = [
        ["Remarks Office", "Rig"],
        ["Hole collapsed within predrill after CPT testing.", "22 Tonne EXA Truck"],
    ]

    assert _found(grid, PREDRILL_DEPTH) == []


# The area ratio of the cone.


def test_the_area_ratio_of_the_sleeve_is_never_read() -> None:
    # 212675, CPT_212675_Raw01.xlsx, sheet CPT Setup.
    grid = [
        ["Test Name", "Push", "Sleeve Area Ratio", "Cone Reference", "Cone Area Ratio"],
        ["CPT01", 1, 1, "S10CFIIPT.S22393", 0.8],
    ]

    reading = supplemental.read_grid(grid)

    assert [(f.value, f.label) for f in reading.findings] == [(0.8, "Cone Area Ratio")]
    assert reading.unread == ()


def test_the_area_ratio_is_read_under_the_names_the_programs_give_it() -> None:
    # 30106, sheet Header; 16377, sheet CPTU001; 37210, sheet Header ASTM;
    # 135767; 34703, sheet CPT_Setup.
    for grid, ratio in (
        ([["Alpha Factor", 0.81], ["Beta Factor", 0]], 0.81),
        (
            [
                [EMPTY, "Qc", "Fs", "Speed", "U2", "Tilt", "a Factor"],
                ["Factors:", 241260, 24366, 10, 11154, 141138, 0.58],
            ],
            0.58,
        ),
        (
            [
                ["Net Area Ratio:", EMPTY, 0.8],
                ["Friction sleeve end areas:", EMPTY, "Equal"],
            ],
            0.8,
        ),
        ([["Net surface area quotient of cone tip", 0.85]], 0.85),
        # 30611 and 124019, sheet Header: slips of the hand in the label.
        ([["Conea Area Ratio", 0.8]], 0.8),
        ([["Cone Area Ration", 0.8]], 0.8),
        (
            [
                ["WaterLevel", "ConeAreaRatio", "Date"],
                [EMPTY, 0.801999986171722, EMPTY],
            ],
            0.802,
        ),
    ):
        assert _one(grid, CONE_AREA_RATIO).value == pytest.approx(ratio, abs=1e-6)


def test_an_area_ratio_that_no_cone_has_is_refused() -> None:
    # 168832, CPT_168832_Raw01.xls, sheet Cover Page.
    finding = _one([["Tip Net Area Ratio:", EMPTY, 0.079]], CONE_AREA_RATIO)

    assert (finding.value, finding.kind, finding.written) == (
        None,
        labels.REFUSED,
        "0.079",
    )
    assert finding.note == "an area ratio lies between 0.3 and 1"


# Why the sounding ended.


def test_a_termination_reason_is_kept_as_written_with_its_class() -> None:
    # 71714, CPT_71714_Raw01.xls, sheet CPT_Details.
    grid = [
        ["Hole Depth", 9.59],
        ["Termination Reason", "High cone end resistance"],
        ["Remarks Office", "Stopped due to high qc"],
    ]

    reasons = _found(grid, TERMINATION_REASON)

    assert [(f.label, f.written, f.kind) for f in reasons] == [
        ("Termination Reason", "High cone end resistance", labels.TIP_RESISTANCE),
        ("Remarks Office", "Stopped due to high qc", labels.TIP_RESISTANCE),
    ]
    assert all(finding.value is None for finding in reasons)


@pytest.mark.parametrize(
    ("written", "reason"),
    [
        # 88436, 72651, 136852, 143399, 142593, 72494: one program's choices.
        ("Limit of reaction force", labels.ANCHOR_OR_REACTION),
        ("Danger of buckling rods", labels.RODS),
        ("Inclination high or rapid increase", labels.INCLINATION),
        ("High total load", labels.TOTAL_LOAD),
        ("High friction resistance", labels.SLEEVE_FRICTION),
        ("Target depth", labels.TARGET_DEPTH),
        ("High pore water pressure", labels.OTHER),
        # 132535, 112542, 152807, 120437, 126285: other firms' words.
        ("Tip refusal ", labels.TIP_RESISTANCE),
        ("HIGH QC", labels.TIP_RESISTANCE),
        ("MAX MPA", labels.TIP_RESISTANCE),
        ("ANCHOR FAILURE", labels.ANCHOR_OR_REACTION),
        ("MAX TILT ANGLE", labels.INCLINATION),
        # 115989 and 94619: one more program's choice, and a slip of the hand.
        ("Danger of damaging machine", labels.REFUSAL),
        ("TRAGET DEPTH", labels.TARGET_DEPTH),
    ],
)
def test_the_reasons_under_a_label_are_classed(written: str, reason: str) -> None:
    finding = _one([["Termination reason:", written]], TERMINATION_REASON)

    assert (finding.written, finding.kind) == (written.strip(), reason)


@pytest.mark.parametrize(
    ("written", "reason"),
    [
        # 2629; 37210; 30106; 94056; 59079; 110680; 71955; 8952; 113987; 8949.
        ("Target Depth", labels.TARGET_DEPTH),
        ("Tip Refusal.", labels.TIP_RESISTANCE),
        ("Refusal (AF)", labels.ANCHOR_OR_REACTION),
        ("Refusal 10t.", labels.TOTAL_LOAD),
        ("Refusal ( Tonnage )", labels.TOTAL_LOAD),
        ("Refusal ( Qc 40+ Mpa )", labels.TIP_RESISTANCE),
        ("Refusal (12Ton)", labels.TOTAL_LOAD),
        ("Refusal (Rod Flex)", labels.RODS),
        ("Refusal (Inclination)", labels.INCLINATION),
        ("Refusal", labels.REFUSAL),
        # 132262: what was done to the hole afterwards is no part of the class.
        ("Target Depth, BNTP Backfilled", labels.TARGET_DEPTH),
    ],
)
def test_a_remark_that_states_why_the_sounding_ended_is_classed(
    written: str, reason: str
) -> None:
    finding = _one(
        [["Remarks", written], ["E Coordinate", 1576837]], TERMINATION_REASON
    )

    assert (finding.label, finding.written, finding.kind) == (
        "Remarks",
        written,
        reason,
    )


def test_a_remark_that_begins_with_the_words_of_a_label_is_still_a_remark() -> None:
    # 130253, CPT_130253_Raw01.xlsx, sheet TabulatedData; 56322, sheet Header.
    grid = [
        ["Comments:", "Pre-drill 0.5m.  Refusal at 3.28m > 45 MPa"],
        ["Notes:", EMPTY, "Target Depth Reached"],
    ]

    assert [(f.label, f.kind) for f in _found(grid, TERMINATION_REASON)] == [
        ("Comments:", labels.TIP_RESISTANCE),
        ("Notes:", labels.TARGET_DEPTH),
    ]


def test_what_a_remark_says_of_another_test_is_no_reason_of_the_sounding() -> None:
    # 99559, sheet Header ASTM; 73133, sheet CPT_Details; 55387, sheet Bore
    # Log; 47226, sheet Header ASTM.
    tip = _one(
        [["Remarks:", "Tip Refusal. Advanced Dummy Cone to 10 ton."]],
        TERMINATION_REASON,
    )
    went_on = "Stopped due to high cone end resistance. Continued with DPSH."

    assert (tip.kind, tip.note) == (labels.TIP_RESISTANCE, "")
    assert (
        _one([["Remarks Office", went_on]], TERMINATION_REASON).kind
        == labels.TIP_RESISTANCE
    )
    assert _found([["Comments", "EOH due to hammer refusal"]], TERMINATION_REASON) == []
    assert (
        _found(
            [["Remarks:", "Pushed dummy cone to maximum push 15 ton at 5m."]],
            TERMINATION_REASON,
        )
        == []
    )


def test_a_remark_that_states_no_reason_gives_none() -> None:
    # 105084, CPT_105084_Raw01.xls; 30106, sheet Data.
    grid = [["Comments:", "porous filter"], ["Remarks", "nil"]]

    assert supplemental.read_grid(grid).findings == ()


def test_the_inclination_of_the_rods_is_an_inclination() -> None:
    # 114455, CPT_114455_Raw01.xls, sheet Header ASTM.
    finding = _one([["Remarks:", "Maximum Rod Inclination"]], TERMINATION_REASON)

    assert (finding.kind, finding.note) == (labels.INCLINATION, "")


def test_the_greatest_value_of_the_cone_is_a_tip_resistance() -> None:
    # 220290, CPT_220290_Raw01.xls, sheet Header.
    finding = _one(
        [["Remarks", "MAX : CONE VALUE & PORE PRESSURE"]], TERMINATION_REASON
    )

    assert (finding.kind, finding.note) == (
        labels.TIP_RESISTANCE,
        f"also: {labels.OTHER}",
    )


@pytest.mark.parametrize(
    "remark",
    [
        # 35521, sheet Bore Log: the required depth is a target, and a remark
        # that names both a target and a refusal is not a reason.
        "CPTU002 to required depth, 100Mpa cone used. High Qc values!!",
        # 49104, sheet Bore Log: why another sounding was made again.
        "This is a re-attempt of CPTU001 due to high tilt issues",
        # 120556 and 87781, sheet CPT_Details: the cause of one push of
        # several; which push ended the sounding is not said.
        (
            "High friction resistance on initial push. Dummy probe used to push "
            "through hard layer then second push carried out down same hole."
        ),
        (
            "Stopped on initial push due to high cone end resistance. Continued "
            "with DPSH then pushed again. Second push also stopped due to high "
            "cone end resistance."
        ),
    ],
)
def test_a_remark_that_does_not_say_why_this_sounding_ended_gives_no_reason(
    remark: str,
) -> None:
    assert _found([["Remarks Office", remark]], TERMINATION_REASON) == []


def test_the_reason_named_first_gives_the_class_and_the_others_are_noted() -> None:
    # 105751, CPT_105751_Raw01.xls.
    grid = [["Comments:", "Test refusal at 12.3m > 40MPa, truck lifting"]]

    finding = _one(grid, TERMINATION_REASON)

    assert finding.kind == labels.TIP_RESISTANCE
    assert finding.note == f"also: {labels.ANCHOR_OR_REACTION}"


def test_a_reason_under_its_label_is_taken_before_a_label_worded_like_a_reason() -> (
    None
):
    # Made up. Right of the label of the reason stands the next label, worded
    # like a reason; under it stands the reason itself, in a cell that is no
    # label. That cell is taken.
    grid = [["Termination", "Target Depth"], ["Refusal on gravel", EMPTY]]

    finding = _one(grid, TERMINATION_REASON)

    assert (finding.written, finding.kind) == ("Refusal on gravel", labels.REFUSAL)


def test_a_yes_beside_a_reason_gives_that_reason() -> None:
    # 5297, CPT_5297_Raw01.xlsx, sheet General.
    grid = [
        ["SWL", "collapsed at 2.0 m"],
        ["Target Depth", EMPTY],
        ["Effective Refusal - tip", "yes"],
        ["Effective Refusal - gauge", EMPTY],
        ["Effective Refusal - inclinometer", EMPTY],
        ["Effective Refusal - other", EMPTY],
    ]

    finding = _one(grid, TERMINATION_REASON)

    assert (finding.written, finding.kind) == (
        "Effective Refusal - tip",
        labels.TIP_RESISTANCE,
    )
    assert (finding.row, finding.column) == (2, 0)


def test_a_yes_beside_the_target_depth_says_it_was_reached() -> None:
    # 2562, CPT_2562_Raw01.xls, sheet General; 25335, with the labels across.
    down = [["Effective Refusal - other", EMPTY], ["Target Depth", "yes"]]
    across = [["SWL", "Target Depth", "Before Tip"], [0.9, "yes", -0.002]]

    assert _one(down, TERMINATION_REASON).kind == labels.TARGET_DEPTH
    assert _one(across, TERMINATION_REASON).kind == labels.TARGET_DEPTH


def test_a_planned_depth_beside_the_target_depth_is_no_reason() -> None:
    # 161684, sheet General; 175456.
    for grid in (
        [["GWL", "Target Depth", "Depth scan step(mm)"], ["1.85m", "15mbgl", 10]],
        [["Target Depth:", "15m"], ["Total depth", "15.02m"]],
    ):
        assert _found(grid, TERMINATION_REASON) == []


def test_a_no_beside_the_target_depth_says_it_was_not_reached() -> None:
    # 190332, CPT_190332_Raw01.xlsx, sheet General; 173249, the labels down.
    across = [["GWL", "Target Depth", "Depth scan step(mm)"], ["5.60m", "No", 10]]
    down = [["Effective Refusal - other", EMPTY], ["Target Depth", "no"]]

    finding = _one(across, TERMINATION_REASON)

    assert (finding.written, finding.kind, finding.value) == (
        "Target Depth: No",
        labels.TARGET_NOT_REACHED,
        None,
    )
    assert labels.TARGET_NOT_REACHED not in labels.REFUSALS
    assert _one(down, TERMINATION_REASON).kind == labels.TARGET_NOT_REACHED


def test_a_no_beside_a_refusal_says_nothing() -> None:
    # 9458, CPT_9458_Raw02.xls, sheet General.
    grid = [["Effective Refusal - tip", "no"], ["Target Depth", EMPTY]]

    assert _found(grid, TERMINATION_REASON) == []


def test_words_beside_another_cause_of_refusal_are_kept_with_it() -> None:
    # 19642, CPT_19642_Raw01.xls, sheet General.
    grid = [
        ["Effective Refusal - other", "Anchor pulling out"],
        ["Target Depth", EMPTY],
    ]

    finding = _one(grid, TERMINATION_REASON)

    assert (finding.written, finding.kind) == (
        "Effective Refusal - other: Anchor pulling out",
        labels.ANCHOR_OR_REACTION,
    )


def test_a_yes_beside_another_cause_is_a_refusal_of_no_named_cause() -> None:
    # 27265, CPT_27265_Raw02.xlsx, sheet General.
    grid = [["Effective Refusal - other", "Yes"], ["Target Depth", EMPTY]]

    assert _one(grid, TERMINATION_REASON).kind == labels.REFUSAL


def test_a_list_of_choices_on_a_form_is_not_a_reason() -> None:
    # 128132, CPT_128132_Raw01.xlsx, sheet Sheet2.
    choices = (
        "Anchor failure and Tip refusal OR High cone end resistance OR Target depth"
    )
    grid = [["Remarks:"], ["Termination reason:"], [choices], ["Cone type:"]]

    reading = supplemental.read_grid(grid)

    assert reading.findings == ()
    assert [(cell.text, cell.label) for cell in reading.unread] == [
        (choices, "Termination reason:")
    ]


def test_a_reason_is_read_under_its_label_where_the_labels_run_across() -> None:
    # 134798, CPT_134798_Raw01.xls, sheet Test Information.
    grid = [
        ["Hole Depth (m)", "Termination Reason", "Remarks Office", "Remarks Field"],
        [15.16, "Target Depth", EMPTY, EMPTY],
    ]

    finding = _one(grid, TERMINATION_REASON)

    assert (finding.label, finding.written, finding.kind) == (
        "Termination Reason",
        "Target Depth",
        labels.TARGET_DEPTH,
    )


def test_a_reason_right_of_its_label_is_read_though_it_is_worded_like_a_label() -> None:
    # 72494, CPT_72494_Raw01.xls, sheet CPT_Details.
    grid = [
        ["Termination Reason", "Target depth"],
        ["Remarks Office", "Target depth reached"],
    ]

    assert [(f.label, f.kind) for f in _found(grid, TERMINATION_REASON)] == [
        ("Termination Reason", labels.TARGET_DEPTH),
        ("Remarks Office", labels.TARGET_DEPTH),
    ]


def test_a_reason_the_table_does_not_hold_is_not_read_but_reported() -> None:
    # 34046, CPT_34046_Raw01.xlsx, sheet CPT SUMMARY SHEET.
    grid = [
        ["CASING_DEPTH", "REFUSAL_FACTOR", "DISSIPATIONS"],
        [EMPTY, "Acquisition error", 0],
    ]

    reading = supplemental.read_grid(grid)

    assert reading.findings == ()
    assert [(cell.text, cell.label) for cell in reading.unread] == [
        ("Acquisition error", "REFUSAL_FACTOR")
    ]


def test_the_next_label_of_a_row_of_labels_is_not_an_unread_reason() -> None:
    # 2601, CPT_2601_Raw01.csv: the labels run across and nothing stands
    # under the label of the reason.
    grid = [["Remark", "Termination", "Zero_Before_Cone"], [EMPTY, EMPTY, 0.2]]

    reading = supplemental.read_grid(grid)

    assert (reading.findings, reading.unread) == ((), ())


def test_the_column_of_remarks_of_a_table_of_readings_is_not_a_remark() -> None:
    # 139636, CPT_139636_Raw01.xlsx, sheet CPT Data.
    grid = [
        ["Depth (m)", "qc Clean (MPa)", "Temperature", "Remarks", "qc (MPa)"],
        [0.01, 0.932, EMPTY, EMPTY, EMPTY],
    ]

    reading = supplemental.read_grid(grid)

    assert (reading.findings, reading.unread) == ((), ())


def test_the_entries_of_a_log_are_read_down_its_column() -> None:
    # 57855, CPT_57855_Raw01.xls, sheet Bore Log.
    collapse = "GWL: Hole collapse at 1.1m, water not encountered"
    grid = [
        ["Core  %", "Method", "Moisture", "Depth", "Soil Description:"],
        [EMPTY, EMPTY, EMPTY, EMPTY, "Soil Type, minor components, plasticity"],
        [EMPTY, "CPTU", EMPTY, "0m", "CPTU001 to 5.68m"],
        [EMPTY, EMPTY, EMPTY, "5.68m", "Tip refusal"],
        [EMPTY, EMPTY, EMPTY, "END", collapse],
        [EMPTY, "DPSH", EMPTY, "5.6-5.8m", 24],
    ]

    reason = _one(grid, TERMINATION_REASON)

    assert (reason.written, reason.kind, reason.row) == (
        "Tip refusal",
        labels.TIP_RESISTANCE,
        3,
    )
    assert _values(grid, COLLAPSE_DEPTH) == [(1.1, labels.STATED)]
    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_ENCOUNTERED)]


def test_the_entries_of_another_test_in_a_log_are_not_the_soundings() -> None:
    # 57855, CPT_57855_Raw01.xls, sheet Bore Log: the sounding refused; the
    # dynamic probe that went on from there reached its target.
    grid = [
        ["Core  %", "Method", "Moisture", "Depth", "Soil Description:"],
        [EMPTY, "CPTU", EMPTY, "0m", "CPTU001 to 5.68m"],
        [EMPTY, EMPTY, EMPTY, "5.68m", "Tip refusal"],
        [EMPTY, "DPSH", EMPTY, "5.6-5.8m", 24],
        [EMPTY, EMPTY, EMPTY, "9.8-10.0m", 11],
        [EMPTY, EMPTY, EMPTY, "END", "Target depth"],
    ]

    assert [f.written for f in _found(grid, TERMINATION_REASON)] == ["Tip refusal"]


def test_a_sheet_of_another_test_is_not_read() -> None:
    # 90620, CPT_90620_Raw01.xls, sheet DPSH_Details.
    grid = [["Hole Depth", 4.5], ["Termination", "Target depth"], ["Predrill", 1.2]]

    assert supplemental.read_sheet(grids.Sheet("DPSH_Details", grid)).findings == ()
    assert len(supplemental.read_sheet(grids.Sheet("CPT_Details", grid)).findings) == 2


# What is not read is reported.


def test_a_cell_with_a_word_of_the_values_under_no_known_label_is_reported() -> None:
    # 56008, CPT_56008_Raw01.xls, sheet Input; 114434, sheet Header ASTM.
    grid = [
        ["Groundwater at:", 7],
        ["Water level (m):", "0.5 surface water surrounding hole"],
    ]

    reading = supplemental.read_grid(grid)

    assert reading.findings == ()
    assert [
        (cell.text, cell.label, cell.row, cell.column) for cell in reading.unread
    ] == [
        ("Groundwater at:", "", 0, 0),
        ("0.5 surface water surrounding hole", "Water level (m):", 1, 1),
    ]


def test_cells_that_were_read_and_cells_known_not_to_be_values_are_not_reported() -> (
    None
):
    # 71714, CPT_71714_Raw01.xls, sheet CPT_Details; 8949, sheet Header.
    grid = [
        ["Cone Area Ratio", 0.79],
        ["Sleeve Area Ratio", 0],
        ["Water Level", 1.28],
        ["Water Level Origin", "Estimated"],
        ["Porewater pressure measurement location:", EMPTY, "U2"],
    ]

    assert supplemental.read_grid(grid).unread == ()


def test_a_sheet_is_read_as_its_grid() -> None:
    sheet = grids.Sheet("Header", [["Predrill", 0.5]])

    assert supplemental.read_sheet(sheet) == supplemental.read_grid(sheet.grid)


# One value for a record, of the findings of its files.


def _level(value: float | None, kind: str, written: str = "") -> Finding:
    return Finding(GROUNDWATER_LEVEL, value, kind, "Water level", written, 0, 0)


def test_a_measured_level_is_chosen_before_a_derived_and_a_stated_one() -> None:
    chosen = supplemental_choice.choose(
        {
            "a.xls": [_level(1.5, labels.STATED)],
            "b.xls": [_level(1.9, labels.DERIVED), _level(2.1, labels.MEASURED)],
        }
    )

    level = chosen[GROUNDWATER_LEVEL]
    assert level is not None
    assert (level.value, level.kind, level.file, level.distinct) == (
        2.1,
        labels.MEASURED,
        "b.xls",
        3,
    )


def test_an_assumed_level_is_kept_apart_from_a_measured_one() -> None:
    # 2629: Assumed GWL 2 in one file; a dipped level in another is how other
    # records of the same programme hold both.
    chosen = supplemental_choice.choose(
        {
            "CPT_2629_AGS01.xls": [_level(2.0, labels.ASSUMED)],
            "CPT_2629_Raw01.xls": [_level(1.4, labels.MEASURED)],
        }
    )

    level, assumed = chosen[GROUNDWATER_LEVEL], chosen[ASSUMED_GROUNDWATER_LEVEL]
    assert level is not None
    assert assumed is not None
    assert (level.value, level.kind, level.distinct) == (1.4, labels.MEASURED, 1)
    assert (assumed.value, assumed.kind, assumed.distinct) == (2.0, labels.ASSUMED, 1)


def test_an_assumed_or_estimated_level_never_fills_the_groundwater_level() -> None:
    chosen = supplemental_choice.choose(
        {
            "a.xls": [_level(2.0, labels.ASSUMED)],
            "b.xls": [_level(1.3, labels.ESTIMATED)],
        }
    )

    assumed = chosen[ASSUMED_GROUNDWATER_LEVEL]
    assert chosen[GROUNDWATER_LEVEL] is None
    assert assumed is not None
    # An estimate was made of this sounding; an assumed level is often a
    # header copied from sheet to sheet.
    assert (assumed.value, assumed.kind, assumed.distinct) == (1.3, labels.ESTIMATED, 2)


def test_among_findings_of_one_kind_the_file_of_the_trace_is_taken() -> None:
    findings = {
        "a.xls": [_level(1.5, labels.STATED)],
        "b.xls": [_level(1.5, labels.STATED)],
        "c.txt": [_level(1.8, labels.STATED)],
    }

    level = supplemental_choice.choose(findings, trace_files=["c.txt"])[
        GROUNDWATER_LEVEL
    ]

    assert level is not None
    assert (level.value, level.file, level.distinct) == (1.8, "c.txt", 2)


def test_then_the_value_that_most_files_agree_on_is_taken() -> None:
    findings = {
        "a.xls": [_level(1.8, labels.STATED)],
        "b.xls": [_level(1.5, labels.STATED)],
        "c.txt": [_level(1.5, labels.STATED)],
    }

    level = supplemental_choice.choose(findings)[GROUNDWATER_LEVEL]

    assert level is not None
    assert (level.value, level.file, level.distinct) == (1.5, "b.xls", 2)


def test_a_record_whose_files_only_say_why_there_is_no_level_keeps_that() -> None:
    findings = {
        "a.xls": [_level(None, labels.NOT_GIVEN)],
        "b.xls": [_level(None, labels.NOT_ENCOUNTERED, "Dry")],
    }

    level = supplemental_choice.choose(findings)[GROUNDWATER_LEVEL]

    assert level is not None
    assert (level.value, level.kind, level.distinct) == (
        None,
        labels.NOT_ENCOUNTERED,
        0,
    )


def test_a_collapse_depth_is_a_value_of_its_own() -> None:
    # 2562: SWL | collapsed at 1.7 m.
    reading = supplemental.read_grid([["SWL", "collapsed at 1.7 m"]])

    chosen = supplemental_choice.choose({"CPT_2562_Raw01.xls": reading.findings})

    collapse, level = chosen[COLLAPSE_DEPTH], chosen[GROUNDWATER_LEVEL]
    assert collapse is not None
    assert level is not None
    assert (collapse.value, collapse.distinct) == (1.7, 1)
    assert (level.value, level.kind) == (None, labels.NOT_GIVEN)
    assert chosen[ASSUMED_GROUNDWATER_LEVEL] is None


def test_the_reason_of_a_record_is_kept_as_written_with_its_class() -> None:
    # 71714: the reason under its own label is taken before a remark.
    reading = supplemental.read_grid(
        [
            ["Remarks Office", "Stopped due to high qc"],
            ["Termination Reason", "High cone end resistance"],
        ]
    )

    reason = supplemental_choice.choose({"CPT_71714_Raw01.xls": reading.findings})[
        TERMINATION_REASON
    ]

    assert reason is not None
    assert (reason.value, reason.written, reason.kind, reason.distinct) == (
        None,
        "High cone end resistance",
        labels.TIP_RESISTANCE,
        1,
    )


def test_an_area_ratio_stated_by_name_is_taken_before_a_factor_of_the_program() -> None:
    # 59079, CPT_59079_Raw01.xlsx, sheet Header.
    reading = supplemental.read_grid(
        [["Alpha Factor", 0.81], ["Beta Factor", 1], ["Cone Area Ratio", 0.8]]
    )

    ratio = supplemental_choice.choose({"CPT_59079_Raw01.xlsx": reading.findings})[
        CONE_AREA_RATIO
    ]

    assert ratio is not None
    assert (ratio.value, ratio.distinct) == (0.8, 2)


def test_a_predrill_that_is_not_zero_is_taken_before_a_zero() -> None:
    # 168765: the field of the logging program holds 0, the remark of the
    # same sheet says 0.14 m; 2135: 0 in two files, 0.8 in the third.
    sheet = supplemental.read_grid(
        [
            ["Prehole depth [cm]:", 0],
            [
                "Comments:",
                "Target Depth | Hole Collapsed Wet At 16.46m | Predrill = 0.14m",
            ],
        ]
    )
    zero = Finding(PREDRILL_DEPTH, 0.0, labels.STATED, "Predrill", "0", 0, 0)
    stated = Finding(PREDRILL_DEPTH, 0.8, labels.STATED, "Pre-Drill:", "0.8", 0, 0)

    in_one_sheet = supplemental_choice.choose({"a.xlsx": sheet.findings})[
        PREDRILL_DEPTH
    ]
    in_three_files = supplemental_choice.choose(
        {"a.xls": [zero], "b.txt": [zero], "c.xls": [stated]}, trace_files=["b.txt"]
    )[PREDRILL_DEPTH]

    assert in_one_sheet is not None
    assert in_three_files is not None
    assert (in_one_sheet.value, in_one_sheet.distinct) == (0.14, 2)
    assert (in_three_files.value, in_three_files.file, in_three_files.distinct) == (
        0.8,
        "c.xls",
        2,
    )


def test_a_reason_that_is_stated_is_chosen_before_a_target_that_was_not_reached() -> (
    None
):
    # 9458: a yes beside a refusal and a no beside the target depth;
    # 216565: the remark of the same sheet says what stopped the sounding.
    answered = supplemental.read_grid(
        [["Target Depth", "no"], ["Effective Refusal - tip", "yes"]]
    )
    remarked = supplemental.read_grid(
        [["Target Depth", "No"], ["Comments:", "Refusal 12.3m ( Tip )"]]
    )
    alone = supplemental.read_grid([["Target Depth", "No"]])

    reasons = [
        supplemental_choice.choose({"a.xls": reading.findings})[TERMINATION_REASON]
        for reading in (answered, remarked, alone)
    ]

    assert [(reason.kind, reason.distinct) for reason in reasons if reason] == [
        (labels.TIP_RESISTANCE, 2),
        (labels.TIP_RESISTANCE, 2),
        (labels.TARGET_NOT_REACHED, 1),
    ]


def test_a_refused_value_is_never_chosen() -> None:
    # 168832: an area ratio no cone has; 26454: the reasons of three soundings.
    reading = supplemental.read_grid(
        [
            ["Tip Net Area Ratio:", EMPTY, 0.079],
            ["PointID", "CONE_ID", "REFUSAL_FACTOR"],
            ["CPT01", "S15CFIIP.835", "Tip load"],
            ["CPT02", "S15CFIIP.835", "Artesian water risk"],
        ]
    )

    chosen = supplemental_choice.choose({"a.xls": reading.findings})

    assert {finding.kind for finding in reading.findings} == {labels.REFUSED}
    assert chosen[CONE_AREA_RATIO] is None
    assert chosen[TERMINATION_REASON] is None
    assert chosen[PREDRILL_DEPTH] is None


# The sheets of the records made since 2024.


def test_a_level_whose_origin_is_unknown_is_not_given() -> None:
    # 242686, SCP_242686_372375.xlsx, sheet CPT Setup: the level is the depth
    # of the hole (4.54 m, "No water at EOH"), as in all 9 sheets of the
    # source data that hold a level beside this origin.
    grid = [
        ["Predrill (m)", "Water Level (m)", "Water Level Origin", "Sleeve Offset"],
        [0, 4.54, "Unknown", 0.09],
    ]

    reading = supplemental.read_grid(grid)

    (level,) = (f for f in reading.findings if f.quantity == GROUNDWATER_LEVEL)
    assert (level.value, level.kind) == (None, labels.NOT_GIVEN)
    assert level.note == "its origin is said to be unknown"
    assert reading.unread == ()


_HEAD_OF_THE_TEST = [
    "Hole Depth (m)",
    "Termination Reason",
    "Remarks Office",
    "Remarks Field",
]


def _told_of_the_test(remark: str) -> supplemental.Reading:
    # The sheet Test Information of a logging program: the remark of the
    # office stands under its head.
    return supplemental.read_grid([_HEAD_OF_THE_TEST, [4.6, EMPTY, remark, EMPTY]])


def test_the_sentence_of_a_field_measurement_gives_a_measured_level() -> None:
    # 235688, SCP_235688_360726.xlsx, sheet Test Information; 251410, where
    # other words stand before the sentence.
    alone = "Field water measurement: Measured after testing, depth: 1.85 m"
    after_words = (
        "Repeat test due to issue with initial test. Field water measurement: "
        "Measured after testing, depth: 1.8 m"
    )

    for remark, depth in ((alone, 1.85), (after_words, 1.8)):
        reading = _told_of_the_test(remark)

        assert [(f.quantity, f.value, f.kind) for f in reading.findings] == [
            (GROUNDWATER_LEVEL, depth, labels.MEASURED)
        ]
        assert reading.findings[0].written == remark
        assert reading.unread == ()


def test_the_sentence_of_a_level_assumed_from_nearby_gives_an_assumed_level() -> None:
    # 254898, SCP_254898_400442.xlsx, sheet Test Information.
    reading = _told_of_the_test(
        "Field water measurement: Assumed from near by source, depth: 1 m, comments: Ok"
    )

    assert [(f.quantity, f.value, f.kind) for f in reading.findings] == [
        (GROUNDWATER_LEVEL, 1.0, labels.ASSUMED)
    ]
    assert reading.unread == ()


def test_the_sentence_of_a_hole_that_collapsed_gives_the_depth_of_the_collapse() -> (
    None
):
    # 250360, CPT_TT283174_Raw01.xlsx; 240686 and 249292, where the comment
    # gives the same depth again: one collapse depth, no level.
    alone = "Field water measurement: Hole collapse, depth: 5.6 m"
    twice = (
        "Field water measurement: Hole collapse, depth: 2 m, comments: "
        "Hole collapsed at at 2m"
    )
    twice_below_ground = (
        "Field water measurement: Hole collapse, depth: 1.3 m, comments: "
        "Hole collapse at 1.3m BGL"
    )

    for remark, depth in ((alone, 5.6), (twice, 2.0), (twice_below_ground, 1.3)):
        reading = _told_of_the_test(remark)

        assert [(f.quantity, f.value, f.kind) for f in reading.findings] == [
            (COLLAPSE_DEPTH, depth, labels.STATED)
        ]
        assert reading.unread == ()


def test_a_depth_of_zero_in_the_sentence_of_a_field_measurement_is_none() -> None:
    # 235689 (nothing was measured); 238637 (the comment tells of the
    # collapse); 242686 (the method is unknown and the comment says why).
    nothing = _told_of_the_test("Field water measurement: Hole collapse, depth: 0 m")
    collapsed = _told_of_the_test(
        "Field water measurement: Hole collapse, depth: 0 m, comments: "
        "Hole collapsed at 0.8m no water"
    )
    dry = _told_of_the_test(
        "Field water measurement: Unknown, depth: 0 m, comments: No water at EOH"
    )

    assert nothing.findings == ()
    assert nothing.unread == ()
    assert [(f.quantity, f.value, f.kind) for f in collapsed.findings] == [
        (COLLAPSE_DEPTH, 0.8, labels.STATED),
        (GROUNDWATER_LEVEL, None, labels.NOT_ENCOUNTERED),
    ]
    assert [(f.quantity, f.value, f.kind) for f in dry.findings] == [
        (GROUNDWATER_LEVEL, None, labels.NOT_ENCOUNTERED)
    ]


def test_a_field_measurement_by_a_method_that_is_not_known_is_reported() -> None:
    remark = "Field water measurement: Piezometer nearby, depth: 2.1 m"

    reading = _told_of_the_test(remark)

    assert reading.findings == ()
    assert [cell.text for cell in reading.unread] == [remark]


def test_a_level_measured_in_the_field_and_one_estimated_are_both_kept() -> None:
    # 238951-like sheets of one file: the sheet CPT Setup calls its level
    # estimated, the remark of the sheet Test Information says that the same
    # depth was measured after testing (9 records, such as 242263).
    setup = supplemental.read_grid(
        [
            ["Predrill (m)", "Water Level (m)", "Water Level Origin"],
            [0, 1.5, "Estimated"],
        ]
    )
    told = _told_of_the_test(
        "Field water measurement: Measured after testing, depth: 1.5 m"
    )

    chosen = supplemental_choice.choose({"a.xlsx": [*setup.findings, *told.findings]})

    level, assumed = chosen[GROUNDWATER_LEVEL], chosen[ASSUMED_GROUNDWATER_LEVEL]
    assert level is not None and (level.value, level.kind) == (1.5, labels.MEASURED)
    assert assumed is not None and (assumed.value, assumed.kind) == (
        1.5,
        labels.ESTIMATED,
    )


def test_the_area_ratio_of_the_cone_tip_is_read_and_not_that_of_the_sleeve() -> None:
    # 254622, SCP_254622_399351.xlsx, sheet Cover Page.
    grid = [
        ["Offset between Tip and Sleeve Sensors:", EMPTY, "TE2"],
        ["Cone Tip Net Area Ratio (a):", EMPTY, 0.8137],
        ["Sleeve Friction Net Area Ratio (b):", EMPTY, -0.0005],
    ]

    reading = supplemental.read_grid(grid)

    assert [(f.quantity, f.value) for f in reading.findings] == [
        (CONE_AREA_RATIO, 0.8137)
    ]
    assert reading.unread == ()


def test_water_that_was_encountered_at_a_depth_is_a_level() -> None:
    # 254622 and 253508, sheet Cover Page: the depth at which water was met,
    # or to which the hole was dry.
    met = [["Water depth (m):", "3.90m (Water encountered)"]]
    dry = [["Water depth (m):", "7.45m (Dry)"]]

    reading = supplemental.read_grid(met)

    assert [(f.value, f.kind) for f in reading.findings] == [(3.9, labels.STATED)]
    assert reading.unread == ()
    assert _values(dry, GROUNDWATER_LEVEL) == [(None, labels.NOT_ENCOUNTERED)]


def test_a_label_that_says_the_groundwater_was_measured() -> None:
    # 234410, 242428 and 242411, sheet INFO.
    unable = [["GROUND WATER MEASURED:", "unable to measure, hole collapse"]]

    assert _values([["GROUND WATER MEASURED:", "1.3m"]], GROUNDWATER_LEVEL) == [
        (1.3, labels.MEASURED)
    ]
    assert _values([["GROUND WATER MEASURED:", ".8m"]], GROUNDWATER_LEVEL) == [
        (0.8, labels.MEASURED)
    ]
    assert _values(unable, GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]
    assert _found(unable, COLLAPSE_DEPTH) == []
    assert supplemental.read_grid(unable).unread == ()


def test_a_note_of_an_electronic_dip_meter_makes_the_level_measured() -> None:
    # 235878, SCP_235878_361087.xls, sheet CPT01 WRE8701_002_R001.
    note = "Water level determined with electronic dip meter."
    grid = [["Water level (m):", -0.86, EMPTY, note], ["Reference level:", EMPTY]]

    reading = supplemental.read_grid(grid)

    assert [(f.value, f.kind) for f in reading.findings] == [(0.86, labels.MEASURED)]
    assert reading.unread == ()


def test_a_hole_that_collapsed_dry_is_told_under_the_other_testing() -> None:
    # 242460, SCP_242460_371862.xlsx, sheet TabulatedData.
    grid = [
        ["Assumed GWL:", 2.4, "m below ground level"],
        ["Max Depth:", 4.5, "m below ground level"],
        ["Other Testing:", "Hole collapsed (Dry) at 2.25 m"],
    ]

    reading = supplemental.read_grid(grid)

    assert [(f.quantity, f.value, f.kind) for f in reading.findings] == [
        (GROUNDWATER_LEVEL, 2.4, labels.ASSUMED),
        (COLLAPSE_DEPTH, 2.25, labels.STATED),
        (GROUNDWATER_LEVEL, None, labels.NOT_ENCOUNTERED),
    ]
    assert reading.unread == ()


def test_what_else_stands_under_the_other_testing_gives_nothing() -> None:
    # 1, CPT_1_AGS01.xls (the choices the form prints); 242933; 3.
    for written in (
        "(Options = 'Dissipation' and/or 'Seismic Downhole')",
        "Dissipation at 9.34 m - refer to relevant attachment",
        "Seismic Downhole",
    ):
        reading = supplemental.read_grid([["Other Testing:", written]])

        assert reading.findings == ()
        assert reading.unread == ()


def test_what_the_other_testing_tells_is_not_why_the_sounding_ended() -> None:
    # 243123, CPT_TT269152_Raw01.xlsx, sheet TabulatedData: the reason stands
    # in the comments.
    grid = [
        ["Other Testing:", "None. Anchors refused at 0.7 mbgl due to shallow gravels."],
        ["Comments:", "Test refusal at 0.36 m >10 MPa, anchor failure"],
    ]

    reason = _one(grid, TERMINATION_REASON)

    assert (reason.kind, reason.label) == (labels.TIP_RESISTANCE, "Comments:")


def test_a_predrill_told_under_the_other_testing_is_read() -> None:
    # 254780, CPT_TT290542_Raw01.xlsx, sheet TabulatedData: the field of the
    # predrill was left at 0.
    grid = [
        ["Pre-Drill:", 0, "m below ground level"],
        ["Other Testing:", "Predrill 1.25 m - Sand backfilled"],
    ]

    reading = supplemental.read_grid(grid)
    chosen = supplemental_choice.choose({"a.xlsx": reading.findings})[PREDRILL_DEPTH]

    assert _values(grid, PREDRILL_DEPTH) == [
        (0.0, labels.STATED),
        (1.25, labels.STATED),
    ]
    assert chosen is not None and chosen.value == 1.25


def test_the_row_of_a_finding_has_the_columns_of_a_file_of_findings() -> None:
    finding = supplemental.Finding(
        "groundwater_level", None, "refused", "GWL", "dry", 3, 1, "not a number"
    )

    row = supplemental.finding_row("7", "CPT_7.csv", "Sheet1", finding)

    assert list(row) == list(FINDING_COLUMNS)
    assert list(row.values()) == [
        "7",
        "CPT_7.csv",
        "Sheet1",
        "groundwater_level",
        None,
        "refused",
        "GWL",
        "dry",
        3,
        1,
        "not a number",
    ]
