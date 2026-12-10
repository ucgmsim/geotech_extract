"""What the reader of the values beside a CPT trace refuses or leaves alone.

A number is stored only where the sheet leaves no doubt what it is. The
layouts and labels of the grids are those of sheets of the NZGD records
named in the comments, and so are most of their remarks and numbers. They
hold no name of a site, a company, a rig or a person.
"""

import time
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

EMPTY = float("nan")


def _found(
    grid: list[list[Any]], quantity: str, trace_ends: tuple[float, ...] = ()
) -> list[Finding]:
    return [
        finding
        for finding in supplemental.read_grid(grid, trace_ends).findings
        if finding.quantity == quantity
    ]


def _values(
    grid: list[list[Any]], quantity: str, trace_ends: tuple[float, ...] = ()
) -> list[tuple[float | None, str]]:
    return [
        (finding.value, finding.kind) for finding in _found(grid, quantity, trace_ends)
    ]


def _unread(grid: list[list[Any]]) -> list[str]:
    return [cell.text for cell in supplemental.read_grid(grid).unread]


# The depth of the test in the place of a level or of a predrill.


def test_a_level_of_the_logger_that_is_the_end_of_the_trace_is_refused() -> None:
    # 117218, CPT_117218_Raw01.TXT: -9.20 over a trace that ends at 9.26 m.
    grid = [["Waterlevel:", "-9.20"], ["PreDrill:", "0.00"]]

    (finding,) = _found(grid, GROUNDWATER_LEVEL, trace_ends=(9.26,))

    assert (finding.value, finding.kind) == (None, labels.REFUSED)
    assert "95% of the end of a trace of its file" in finding.note
    # Another trace of the file ends far deeper; without a trace nothing is known.
    assert _values(grid, GROUNDWATER_LEVEL, (27.47,)) == [(9.2, labels.STATED)]
    assert _values(grid, GROUNDWATER_LEVEL) == [(9.2, labels.STATED)]


@pytest.mark.parametrize(
    ("level", "end", "refused"),
    [
        ("-9.80", 10.0, True),  # 105780: just above the end of the sounding
        ("-19.60", 20.02, True),
        ("-12.00", 10.0, True),  # deeper than the sounding
        ("-9.40", 10.0, False),
        ("-1.20", 10.0, False),
    ],
)
def test_a_level_of_the_logger_near_or_below_the_end_of_the_trace_is_refused(
    level: str, end: float, refused: bool
) -> None:
    kinds = [
        kind for _, kind in _values([["Waterlevel:", level]], GROUNDWATER_LEVEL, (end,))
    ]

    assert kinds == [labels.REFUSED if refused else labels.STATED]


def test_a_level_under_another_label_may_equal_the_end_of_the_trace() -> None:
    # Under these labels a level equals the end no oftener than by chance.
    grid = [["Assumed GWL:", 2.0, "m bgl"], ["SWL", 2.0]]

    assert _values(grid, GROUNDWATER_LEVEL, trace_ends=(1.98,)) == [
        (2.0, labels.ASSUMED),
        (2.0, labels.STATED),
    ]


@pytest.mark.parametrize(
    ("grid", "end"),
    [
        # 177713, SCPT_177713_Raw01.xlsx, sheet Header.
        ([["Predrill", 40], ["Penetration Depth", 30.37]], 30.3706),
        # 55519, CPT_55519_Raw01.xlsx.
        ([["Pre-Drill:", 15]], 10.2),
        ([["Predrill", 10.2]], 10.2),
    ],
)
def test_a_predrill_at_or_beyond_the_end_of_the_trace_is_refused(
    grid: list[list[Any]], end: float
) -> None:
    (finding,) = _found(grid, PREDRILL_DEPTH, trace_ends=(end,))

    assert (finding.value, finding.kind) == (None, labels.REFUSED)
    assert "95% of the end of the deepest trace of its file" in finding.note


@pytest.mark.parametrize(
    ("predrill", "end"),
    [(1.2, 1.16), (1.5, 1.17), (1.2, 0.23), (1.0, 0.46), (3.0, 3.1), (5.0, 5.0)],
)
def test_a_shallow_predrill_is_read_whatever_the_trace_and_says_so(
    predrill: float, end: float
) -> None:
    # 828, 18871, 87937, 224: the sounding refused at the base of the hole
    # that was predrilled, or its depths are counted from there.
    (finding,) = _found([["Pre-Drill:", predrill]], PREDRILL_DEPTH, trace_ends=(end,))

    assert (finding.value, finding.kind) == (predrill, labels.STATED)
    assert "95% of the end of the deepest trace of its file" in finding.note


def test_a_deep_predrill_just_above_the_end_of_the_trace_is_refused() -> None:
    assert _values([["Predrill", 9.8]], PREDRILL_DEPTH, (10.2,)) == [
        (None, labels.REFUSED)
    ]
    assert _values([["Predrill", 9.0]], PREDRILL_DEPTH, (10.2,)) == [
        (9.0, labels.STATED)
    ]
    (far,) = _found([["Predrill", 1.5]], PREDRILL_DEPTH, trace_ends=(10.2,))
    assert far.note == ""


def test_a_predrill_above_the_end_of_a_trace_of_the_file_is_read() -> None:
    grid = [["Predrill", 1.5]]

    assert _values(grid, PREDRILL_DEPTH, (10.2,)) == [(1.5, labels.STATED)]
    # A file of two soundings: the predrill is beyond one and not the other.
    assert _values(grid, PREDRILL_DEPTH, (1.2, 10.2)) == [(1.5, labels.STATED)]


# What a logging program leaves in its fields.


@pytest.mark.parametrize("left", ["-30.00", "30", "-60", "100.00", "-100"])
def test_thirty_sixty_and_a_hundred_metres_are_what_a_program_leaves(left: str) -> None:
    # 25, CPT_25_RAW01.txt.
    (finding,) = _found([["Waterlevel:", left]], GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (None, labels.NOT_GIVEN)
    assert "30, 60 and 100 m" in finding.note


@pytest.mark.parametrize(
    ("grid", "level"),
    [
        # 99334, CPT_99334_Raw01.xlsx, sheet Header.
        ([["Water level", -21.5]], 21.5),
        # 105830, CPT_105830_Raw01.TXT.
        ([["Waterlevel:", "-23.72"]], 23.72),
        ([["Water level", -30.5]], 30.5),
    ],
)
def test_a_deep_level_that_was_typed_is_read(
    grid: list[list[Any]], level: float
) -> None:
    assert _values(grid, GROUNDWATER_LEVEL) == [(level, labels.STATED)]


def test_the_predrill_of_the_program_has_the_same_defaults() -> None:
    # 73388, CPT_73388_Raw01.xlsx, sheet CPT251.
    grid = [["Waterlevel:", -30], ["PreDrill:", -30]]

    (finding,) = _found(grid, PREDRILL_DEPTH)

    assert (finding.value, finding.kind) == (None, labels.NOT_GIVEN)
    assert "30, 60 and 100 m" in finding.note


# Bounds that hold for any sounding.


@pytest.mark.parametrize(
    ("grid", "quantity"),
    [
        ([["GWL", 44567]], GROUNDWATER_LEVEL),
        ([["GWL", 150]], GROUNDWATER_LEVEL),
        ([["Assumed GWL:", 101]], GROUNDWATER_LEVEL),
        ([["Pre-drill:", 20230412]], PREDRILL_DEPTH),
        ([["Predrill", 2023]], PREDRILL_DEPTH),
        ([["Hole collapsed (m)", 250]], COLLAPSE_DEPTH),
    ],
)
def test_a_depth_of_more_than_a_hundred_metres_is_refused(
    grid: list[list[Any]], quantity: str
) -> None:
    (finding,) = _found(grid, quantity)

    assert (finding.value, finding.kind) == (None, labels.REFUSED)
    assert finding.note == "deeper than any sounding"


# Soundings or pushes side by side.


def test_differing_values_of_two_soundings_side_by_side_are_refused() -> None:
    # 179278, CPT_179278_Raw01.xlsx, sheet Header.
    grid = [
        ["Sounding Number", 5, "05a"],
        ["Water level", -1.6, -2.3],
        ["Predrill", 1.6, 4.1],
        ["Alpha Factor", 0.8, 0.8],
    ]

    reading = supplemental.read_grid(grid)

    by_quantity = {finding.quantity: finding for finding in reading.findings}
    for quantity in (GROUNDWATER_LEVEL, PREDRILL_DEPTH):
        assert by_quantity[quantity].kind == labels.REFUSED
        assert "which is this sounding's" in by_quantity[quantity].note
    # Equal values are read.
    assert by_quantity[CONE_AREA_RATIO].value == 0.8


def test_a_zero_beside_another_predrill_is_refused_too() -> None:
    # 72543 and 88440, sheet CPT_Details.
    for row in (["Predrill", 0, 8.4], ["Predrill", 5.8, 0]):
        assert _values([row], PREDRILL_DEPTH) == [(None, labels.REFUSED)]


def test_a_label_or_a_unit_after_a_value_is_no_second_value() -> None:
    # 92133, CPT_92133_Raw01.xls, sheet Header: the labels run across.
    across = [["Water level", -1.9, "Water level", 0], ["Predrill", 1.5, "m"]]

    assert (1.9, labels.STATED) in _values(across, GROUNDWATER_LEVEL)
    assert _values(across, PREDRILL_DEPTH) == [(1.5, labels.STATED)]


def test_the_origin_of_a_level_is_read_in_the_column_of_the_level() -> None:
    # 120556, CPT_120556_Raw01.xls, sheet CPT_Details.
    grid = [
        ["Predrill (m)", 1.5, 2.2],
        ["Water Level (m)", EMPTY, 2.63],
        ["Water Level Origin", "Unknown", "Estimated"],
    ]

    assert _values(grid, GROUNDWATER_LEVEL) == [(2.63, labels.ESTIMATED)]
    assert _values(grid, PREDRILL_DEPTH) == [(None, labels.REFUSED)]


# The origin of a level.


@pytest.mark.parametrize(
    ("origin", "kind"),
    [
        ("Estimated below", labels.ESTIMATED),  # 72559
        ("Estimated from nearby BH", labels.ESTIMATED),
        ("Estiamted", labels.ESTIMATED),
        ("Assumed (office)", labels.ASSUMED),
        ("Measured with dipmeter ", labels.MEASURED),
        ("Measured through intalled piezometer", labels.MEASURED),
    ],
)
def test_the_origin_is_found_by_its_words(origin: str, kind: str) -> None:
    grid = [["Water Level", 2.9], ["Water Level Origin", origin]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(2.9, kind)]


def test_an_origin_that_is_not_understood_refuses_its_level() -> None:
    grid = [["Water Level", 2.9], ["Water Level Origin", "Local borehole"]]

    reading = supplemental.read_grid(grid)

    (finding,) = reading.findings
    assert (finding.value, finding.kind) == (None, labels.REFUSED)
    assert "origin" in finding.note
    assert [(cell.label, cell.text) for cell in reading.unread] == [
        ("Water Level Origin", "Local borehole")
    ]


def test_an_origin_that_says_not_measured_is_not_a_measured_one() -> None:
    grid = [["Water Level", 2.9], ["Water Level Origin", "Not measured"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.REFUSED)]


# A level of 0.


@pytest.mark.parametrize(
    "grid",
    [
        [["Dipped GWL (m):", 0]],  # 47675
        [["Measured GWL:", 0]],  # 153810
        [["Water level", "Hole positioned in swamp - GWL 0.0m"]],  # 73414
        [["GWL", "Measured at 0.0m"]],
    ],
)
def test_a_zero_that_a_label_or_words_call_measured_is_not_given(
    grid: list[list[Any]],
) -> None:
    (finding,) = _found(grid, GROUNDWATER_LEVEL)

    assert (finding.value, finding.kind) == (None, labels.NOT_GIVEN)
    assert "0" in finding.note


def test_a_zero_in_a_remark_is_not_a_level() -> None:
    grid = [["Comments:", "Tip refusal. SWL 0.0m"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]


def test_a_zero_is_kept_where_the_origin_says_measured_or_water_at_the_surface() -> (
    None
):
    head = ["Predrill (m)", "Water Level (m)", "Water Level Origin"]

    assert _values([head, [0, 0, "Measured"]], GROUNDWATER_LEVEL) == [
        (0.0, labels.MEASURED)
    ]
    assert _values([head, [0, 0, "Water presnt at surface"]], GROUNDWATER_LEVEL) == [
        (0.0, labels.MEASURED)
    ]
    # 77754 and 194604.
    for grid in (
        [["Water level (m):", "Water at surface"]],
        [["Remarks Office", "Water present at surface after testing."]],
    ):
        assert _values(grid, GROUNDWATER_LEVEL) == [(0.0, labels.MEASURED)]


def test_water_poured_at_the_surface_is_not_the_groundwater() -> None:
    grid = [["Comments:", "Poured water at surface to cool the cone"]]

    assert supplemental.read_grid(grid).findings == ()


# Levels in words.


@pytest.mark.parametrize(
    "text",
    [
        "GWL not measured. Predrill 1.5m",
        "Hole not dipped. Refusal at 12.5m",
        "Target depth 20m water level not taken",
        "Water level could not be measured as hole collapsed. Refused 14.2m",
        "Test stopped, measured 15 m of rods in hole",
        "Sleeve measured at 150 mm. Target depth",
        "Inclination measured 12 m down the hole was high",
        "Cone 150 mm dia. EOH 20m. Measured depth 20.05m",
        "Refusal at 12.5 m groundwater seepage",
        "Unable to dip, water level 3 m in nearby well",
    ],
)
def test_a_number_that_does_not_follow_a_word_for_the_water_is_no_level(
    text: str,
) -> None:
    assert _found([["Comments:", text]], GROUNDWATER_LEVEL) == []


@pytest.mark.parametrize(
    "text", ["Not measured, assumed 2m", "Not dipped - est 1.5m", "not taken"]
)
def test_negated_words_in_the_place_of_a_level_give_none(text: str) -> None:
    assert _values([["GWL", text]], GROUNDWATER_LEVEL) == [(None, labels.NOT_GIVEN)]


@pytest.mark.parametrize(
    ("label", "text", "level", "kind"),
    [
        ("Water level", "EOH - Dipped - GWL @ 3.4m", 3.4, labels.MEASURED),  # 59079
        ("GWL", "Measured with dipmeter at 5.6m", 5.6, labels.MEASURED),  # 190332
        ("GWL", "Measured with dipmeter on completion at 4.28m", 4.28, labels.MEASURED),
        ("GWL", "Measured 4.43m", 4.43, labels.MEASURED),  # 205989
        (
            "Comments:",
            "Target depth, GWL dipped on site at 3.52m",
            3.52,
            labels.MEASURED,
        ),
        ("Comments:", "Refusal GWL 4.35m", 4.35, labels.STATED),  # 139793
        (
            "Remarks Office",
            "Ground water level located at 8.28m",
            8.28,
            labels.STATED,
        ),  # 216748
        ("Remarks1", "Target Depth Reached at 12m - W/L 2.5m", 2.5, labels.STATED),
        ("Comments:", "Assume GWL at 2m", 2.0, labels.ASSUMED),
    ],
)
def test_a_level_that_follows_its_word_is_read(
    label: str, text: str, level: float, kind: str
) -> None:
    assert _values([[label, text]], GROUNDWATER_LEVEL) == [(level, kind)]


def test_a_hole_that_collapsed_and_was_wet_gives_a_collapse_depth() -> None:
    # 202208.
    grid = [["Remarks Office", "Hole collapsed and wet at 5.4m"]]

    assert _values(grid, COLLAPSE_DEPTH) == [(5.4, labels.STATED)]
    assert [value for value, _ in _values(grid, GROUNDWATER_LEVEL) if value] == []


def test_a_sentence_alone_that_gives_an_estimated_level_is_read() -> None:
    # 105833, CPT_105833_Raw01.xls, sheet Bore Log: under no label.
    grid = [[EMPTY, "END"], [EMPTY, EMPTY, "Groundwater level estimated to be at 1.8m"]]

    assert _values(grid, GROUNDWATER_LEVEL) == [(1.8, labels.ESTIMATED)]


def test_a_sentence_alone_that_gives_a_level_of_zero_is_not_read() -> None:
    # Made up: a level of 0 m in such a sentence is no level. The cell is
    # left unread.
    text = "Groundwater level estimated to be at 0m"

    reading = supplemental.read_grid([[EMPTY, "END"], [EMPTY, EMPTY, text]])

    assert reading.findings == ()
    assert [cell.text for cell in reading.unread] == [text]


# Why a sounding ended.


@pytest.mark.parametrize(
    "text",
    [
        "Unable to achieve the 20 m target depth",
        "Could not achieve target depth",
        "Target depth unachievable",
        "Stopped 2 m above target depth",
        "Terminated above target depth",
        "Short of target by 3 m",
        "Target depth not achieved",
    ],
)
def test_words_that_say_the_target_was_not_reached_say_so(text: str) -> None:
    assert _values([["Remarks", text]], TERMINATION_REASON) == [
        (None, labels.TARGET_NOT_REACHED)
    ]


def test_a_cause_named_with_a_target_not_reached_is_the_reason() -> None:
    grid = [["Remarks", "Target depth not reached, tip refusal at 9 m"]]

    assert _values(grid, TERMINATION_REASON) == [(None, labels.TIP_RESISTANCE)]


@pytest.mark.parametrize(
    "text",
    [
        "Target depth was 20 m. Test stopped at 12.3 m.",
        "Target depth 20 m. Hole terminated early at 8 m, client request",
        "Target 15m. Achieved 9.2m",
    ],
)
def test_a_target_and_another_depth_of_stopping_give_no_target_depth(text: str) -> None:
    assert _found([["Remarks", text]], TERMINATION_REASON) == []


@pytest.mark.parametrize(
    "text",
    [
        "Target Depth Reached at 12m - W/L 2.5m",
        "Target depth 12.5m, SWL 1.25m, collapsed at 2.1m.",
        "Tested to target of 10m bgl without incident.",
    ],
)
def test_a_target_that_was_reached_is_still_the_target_depth(text: str) -> None:
    assert _values([["Comments:", text]], TERMINATION_REASON) == [
        (None, labels.TARGET_DEPTH)
    ]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("SIGNAL LOSS - WATER IN RODS", labels.OTHER),  # 129853
        ("Test terminated due to dameaged friction sleeve", labels.OTHER),  # 158259
        ("Target depth not reached", labels.TARGET_NOT_REACHED),
        ("Before target", labels.TARGET_NOT_REACHED),
    ],
)
def test_reasons_under_their_label(text: str, reason: str) -> None:
    assert _values([["Reason for ending test:", text]], TERMINATION_REASON) == [
        (None, reason)
    ]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        # 128603: a pause, not the end.
        ("Testing stopped at various depths to let friction heat dissipate.", None),
        # 111137, 115989, 165086: the sounding went on down the same hole.
        (
            (
                "Problem with friction readings. Stopped test at 7.48 m. Probe returned "
                "to the surface and retested down the same hole."
            ),
            None,
        ),
        (
            (
                "Stopped test @ 5.04 m due to suspect Qc data presenting since approx. "
                "4.70m bgl. Extract, change cone and retest down same hole."
            ),
            None,
        ),
        (
            "Stopped test at 2.71m due to tip readings. Go down same hole with next test.",
            None,
        ),
        # 114430: what was met when the rods were pulled after the end.
        ("Natural gas encountered once rods were extracted at the end of test.", None),
        # 101071: a spring of water.
        ("Stopped short of target depth to avoid creating a spring.", labels.OTHER),
        # 111136: the cause stands in the sentence that says it refused.
        (
            (
                "In-test: Attempted dissipation test at 6.00m. Pore pressure indicated "
                "0.2MPa. Rapid dissipation.Attempted another dissipation at 6.53m. "
                "Refused at 24.28m due to bolts pulling out of concrete."
            ),
            labels.ANCHOR_OR_REACTION,
        ),
        # 103213 to 103215: it ended where the client asked.
        (
            "tesat started from above GL, refusal @ 15m as per client request",
            labels.TARGET_DEPTH,
        ),
        (
            "test started from above GL, refusal @ requested depth of 15m.",
            labels.TARGET_DEPTH,
        ),
        # 93544: a misspelt anchor.
        ("Amchor Failure (12t)", labels.ANCHOR_OR_REACTION),
        # 171128, 187763: friction along the rods is no bending of the rods
        # and no friction of the sleeve.
        ("TOTAL ROD FRICTION, TRUCK LIFTING", labels.ANCHOR_OR_REACTION),
        ("MAX ROD FRICTION, ANCHOR FAILURE", labels.ANCHOR_OR_REACTION),
        # These stay as they were.
        ("Refusal ( Rod Spring )", labels.RODS),
        (
            "Tested in the same hole as CPTU1 after predrilling to 3m. Continued to target 20m bgl.",
            labels.TARGET_DEPTH,
        ),
        (
            "Refusal at 12m, sleeve friction, bore closed at 3m when rods extracted",
            labels.SLEEVE_FRICTION,
        ),
    ],
)
def test_wordings_that_the_review_found_mis_classed(
    text: str, reason: str | None
) -> None:
    found = supplemental.reason_of(text, under_its_label=False)

    assert (None if found is None else found[0]) == reason


def test_the_last_push_of_a_log_is_the_reason() -> None:
    # 33557, CPT_33557_Raw01.xls, sheet Bore Log 2.
    grid = [
        ["Depth", "Soil Description:"],
        [0.5, "Sandy SILT"],
        [7.25, "CPTU 2 friction refusal at 725"],
        [8.0, "GRAVEL"],
        [12.1, "CPTU2B Tip refusal at 1210"],
    ]

    assert _values(grid, TERMINATION_REASON) == [(None, labels.TIP_RESISTANCE)]


def test_a_depth_beside_one_of_refusal_and_target_says_which_it_was() -> None:
    # 90647, CPT_90647_Raw01.xlsx, sheet ASTM Control, has both filled.
    refusal = [["Target Depth m bgl", EMPTY, EMPTY], ["Refusal m bgl", EMPTY, "5.87"]]
    target = [["Target Depth m bgl", EMPTY, 15], ["Refusal m bgl", EMPTY, EMPTY]]
    both = [["Target Depth m bgl", EMPTY, 15], ["Refusal m bgl", EMPTY, "6.56m"]]

    (finding,) = _found(refusal, TERMINATION_REASON)
    assert (finding.kind, finding.written) == (labels.REFUSAL, "Refusal m bgl: 5.87")
    assert _values(target, TERMINATION_REASON) == [(None, labels.TARGET_DEPTH)]
    assert _found(both, TERMINATION_REASON) == []
    assert _found([["Refusal m bgl", EMPTY, "5.87"]], TERMINATION_REASON) == []


def test_the_lines_under_test_description_are_remarks() -> None:
    # 82872, CPT_82872_Raw01.xlsx, sheet ASTM Control.
    grid = [
        ["Test Description", EMPTY, EMPTY],
        ["Test conducted with rig anchored by two 8 inch single flight", EMPTY],
        ["Tested to target of 10m bgl without incident.", EMPTY],
    ]

    assert _values(grid, TERMINATION_REASON) == [(None, labels.TARGET_DEPTH)]


@pytest.mark.parametrize(
    "line",
    [
        "Maximum point resistance was 12 MPa at 5.2m.",  # 36012
        "as rods were pulled.",  # 29541
        "and sleeve friction increased rapidly to refusal at 4.1m.",  # 45011
    ],
)
def test_a_line_of_a_description_that_does_not_say_how_far_it_was_tested_gives_none(
    line: str,
) -> None:
    grid = [["Test Description", EMPTY], [line, EMPTY]]

    assert _found(grid, TERMINATION_REASON) == []


def test_a_description_that_says_it_was_tested_to_refusal_gives_the_cause() -> None:
    # 82874, CPT_82874_Raw01.xlsx, sheet ASTM Control.
    line = "Tested to refusal at 9.1m bgl when anchors pulled and cone penetration"
    grid = [["Test Description", EMPTY], [line, EMPTY]]

    assert _values(grid, TERMINATION_REASON) == [(None, labels.ANCHOR_OR_REACTION)]


def test_a_collapse_depth_is_read_where_it_touches_the_words_before_it() -> None:
    # 128738 (Hole Collapse at0.8m) and 16964 (Anchor refusal.1.2m collapsed).
    assert _values([["SWL", "Collapsed at2.5m"]], COLLAPSE_DEPTH) == [
        (2.5, labels.STATED)
    ]
    assert _values(
        [["Comments:", "Anchor refusal.2.3m collapsed"]], COLLAPSE_DEPTH
    ) == [(2.3, labels.STATED)]


def test_a_depth_before_the_words_for_the_water_is_read_in_the_place_of_a_level() -> (
    None
):
    # 196286, sheet Test Information.
    assert _values(
        [["Water Depth (m)", "1.5mbgl ground water"]], GROUNDWATER_LEVEL
    ) == [(1.5, labels.STATED)]


def test_a_reason_beside_the_total_depth_is_read() -> None:
    # 185961, CPT_185961_Raw01.xlsx, sheet INFO.
    grid = [["TOTAL DEPTH:", " 6.289m (refusal into gravel)"], ["SCAN STEP:", "10MM"]]

    assert _values(grid, TERMINATION_REASON) == [(None, labels.REFUSAL)]
    assert _found([["TOTAL DEPTH:", "6.9M"]], TERMINATION_REASON) == []


def test_a_predrill_written_behind_pre_drill_is_read() -> None:
    # 116715, CPT_116715_Raw01.xlsx, sheet Sheet1.
    assert _values([["Pre Drill         :0.50"]], PREDRILL_DEPTH) == [
        (0.5, labels.STATED)
    ]


def test_a_level_beyond_a_greater_than_sign_is_left_unread() -> None:
    grid = [["SWL", "= >0.53m"]]

    assert _found(grid, GROUNDWATER_LEVEL) == []
    assert _unread(grid) == ["= >0.53m"]


# What is given to an analysis.


@pytest.mark.parametrize(
    "name", ["CPT Analysis", "CPT Input", "CPT_Parameter_Setup", "CPTAnalysis_Setup"]
)
def test_the_level_given_to_an_analysis_is_not_read(name: str) -> None:
    # 56247, CPT_56247_Raw01.xls, sheet CPT Analysis.
    grid = [["GWL", 0.5, "m", 65, "layers"], ["Predrill", 1.2]]

    reading = supplemental.read_sheet(grids.Sheet(name, grid))

    assert [finding.quantity for finding in reading.findings] == [PREDRILL_DEPTH]
    assert [cell.text for cell in reading.unread] == ["GWL"]
    assert len(supplemental.read_sheet(grids.Sheet("Header", grid)).findings) == 2


def test_the_hydrostatic_line_is_an_assumed_level() -> None:
    # 105074, CPT_105074_Raw01.xls: the level assumed for the line of
    # hydrostatic pressure.
    grid = [["Depth [cm]"], ["Hydrostatic line [cm]:", 150]]

    (finding,) = _found(grid, GROUNDWATER_LEVEL)
    chosen = supplemental_choice.choose({"a.xls": [finding]})

    assert (finding.value, finding.kind) == (1.5, labels.ASSUMED)
    assumed = chosen[ASSUMED_GROUNDWATER_LEVEL]
    assert chosen[GROUNDWATER_LEVEL] is None
    assert assumed is not None
    assert assumed.value == 1.5


# Slips of the unit and of the sign.


def test_a_fraction_of_a_centimetre_over_depths_in_metres_is_refused() -> None:
    # 25151, CPT_25151_Raw01.xls, sheet CPTU.
    grid = [["Prehole depth [cm]:", 3.99], ["Depth [m]", "qc [MPa]"]]

    (finding,) = _found(grid, PREDRILL_DEPTH)

    assert (finding.value, finding.kind) == (None, labels.REFUSED)
    assert _values([["Prehole depth [cm]:", 120], ["Depth [m]"]], PREDRILL_DEPTH) == [
        (1.2, labels.STATED)
    ]


def test_a_zero_is_not_chosen_beside_a_refused_number_that_is_not_zero() -> None:
    # 47993, CPT_47993_Raw01.xlsx, sheet Header ASTM.
    grid = [["Predrill (m):", "-6.0m"], ["Pre drill depth", "0.00"]]
    found = _found(grid, PREDRILL_DEPTH)

    assert [(finding.value, finding.kind) for finding in found] == [
        (None, labels.REFUSED),
        (0.0, labels.STATED),
    ]
    assert supplemental_choice.choose({"a.xlsx": found})[PREDRILL_DEPTH] is None
    # Without the refused number the 0 is chosen.
    alone = supplemental_choice.choose({"a.xlsx": found[1:]})[PREDRILL_DEPTH]
    assert alone is not None
    assert alone.value == 0.0


# The time of reading.


@pytest.mark.parametrize("character", ["1", " ", "a", "-", ":", ". 1"])
@pytest.mark.parametrize(
    "label", ["Comments:", "Predrill", "GWL", "Termination reason"]
)
def test_a_very_long_cell_is_read_in_no_time(label: str, character: str) -> None:
    long = character * (30_000 // len(character))
    cells = [long, long + " concrete cut", "collapsed " + long, long + " m"]

    start = time.perf_counter()
    for cell in cells:
        supplemental.read_grid([[label, cell], [cell]])
    taken = time.perf_counter() - start

    assert taken < 0.5
