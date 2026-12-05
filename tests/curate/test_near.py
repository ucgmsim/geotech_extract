"""Records at one place whose readings are near-identical become one record."""

import pytest

from geotech_extract.curate import identical, near
from geotech_extract.curate.picture import Hole, Record, Sheet
from geotech_extract.curate.state import State
from tests.curate.making import (
    DEPTHS,
    Traces,
    a_hole,
    a_picture,
    a_record,
    a_sheet,
    trace,
)

A, B, C = 10_000_001, 10_000_002, 10_000_003
DEEP = [round(0.1 * step, 2) for step in range(1, 81)]
THRESHOLDS = {
    "spatial_radius_m": 50,
    "date_window_days": 90,
    "name_similarity_min": 80,
    "trace_score_max": 0.05,
    "trace_resample_step_m": 0.05,
    "containment_frac": 0.9,
}
# About 11 m and about 1.1 km north of the usual place.
NEAR, FAR = -43.4999, -43.49


def _cpt(
    records: list[Record],
    sheets: list[Sheet],
    traces: dict[int, list[tuple]],
    calibration: dict | None = None,
) -> State:
    state = State(a_picture(records, sheets))
    near.merge(state, Traces(traces), "cpt", THRESHOLDS, calibration)
    return state


def _two(other: Record, factor: float = 1.001, depths: list[float] = DEPTHS) -> State:
    return _cpt(
        [a_record(A), other],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(depths, factor)},
    )


def test_two_records_at_one_place_with_alike_traces_become_one() -> None:
    state = _two(a_record(B, latitude=NEAR))

    assert state.survivor(B) == A
    merged = state.merged[B]
    assert merged.rule == "near-identical readings"
    assert merged.distance_m is not None
    assert 5 < merged.distance_m < 20
    assert merged.evidence["matched_record_id"] == A
    score = merged.evidence["trace_score"]
    assert isinstance(score, float)
    assert 0 < score < 0.05
    assert merged.evidence["name_sim"] == 100.0
    assert merged.evidence["date_days"] == 0.0
    assert state.folded["cpt", 2].into == 1
    assert state.folded["cpt", 2].rule == "same test in a merged record"


def test_copies_whose_small_pore_pressure_is_rounded_otherwise_become_one() -> None:
    """A dry sounding uploaded twice, one export rounding u2 to 0.005 MPa."""
    u2 = [round(0.0123 + 0.0011 * (step % 7), 4) for step in range(len(DEPTHS))]
    rounded = [round(round(u / 0.005) * 0.005, 3) for u in u2]
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {
            number: [
                (depth, 1.0 + depth, 0.01 * (1.0 + depth), u)
                for depth, u in zip(DEPTHS, pressures, strict=True)
            ]
            for number, pressures in ((1, u2), (2, rounded))
        },
    )

    assert state.survivor(B) == A
    assert state.folded["cpt", 2].into == 1


def test_records_farther_apart_than_the_radius_are_not_compared() -> None:
    assert _two(a_record(B, latitude=FAR)).merged == {}


def test_traces_that_differ_are_two_soundings() -> None:
    assert _two(a_record(B, latitude=NEAR), factor=1.2).merged == {}


def test_soundings_months_apart_are_two() -> None:
    assert _two(a_record(B, latitude=NEAR, day="2017-09-28")).merged == {}


def test_a_day_that_is_not_given_says_nothing() -> None:
    assert _two(a_record(B, latitude=NEAR, day=None)).survivor(B) == A


def test_names_that_are_not_alike_are_two_investigations() -> None:
    assert _two(a_record(B, latitude=NEAR, name="Borehole 7")).merged == {}


def test_a_name_that_is_not_given_says_nothing() -> None:
    assert _two(a_record(B, latitude=NEAR, name=None)).survivor(B) == A


def test_the_deeper_copy_stands_and_the_shallower_is_folded() -> None:
    state = _two(a_record(B, latitude=NEAR), depths=DEEP)

    assert state.survivor(A) == B
    assert state.folded["cpt", 1].into == 2


def test_a_copy_that_overlaps_the_other_only_in_part_is_another_sounding() -> None:
    """Less than nine tenths of the shorter lies within the other."""
    shifted = [round(depth + 2.0, 2) for depth in DEPTHS]

    assert _two(a_record(B, latitude=NEAR), factor=1.0, depths=shifted).merged == {}


def test_a_matched_sounding_that_reaches_beyond_the_survivors_is_moved_not_folded() -> (
    None
):
    """The survivor has the pore pressure, the merged record goes deeper: both stay."""
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS + [4.1, 4.2], u=None)},
    )

    assert state.survivor(B) == A
    assert state.folded == {}
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1, 2]


def test_a_chain_through_both_passes_ends_under_one_survivor() -> None:
    """B is identical to A and merged into it; then A into C, a deeper copy nearby.

    B, merged into a record that is merged in its turn, must point at C.
    """
    state = State(
        a_picture(
            [a_record(A), a_record(B, latitude=FAR), a_record(C, latitude=NEAR)],
            [
                a_sheet(A, "CPT_1.csv", None, 1),
                a_sheet(B, "CPT_2.csv", None, 2),
                a_sheet(C, "CPT_3.csv", None, 3),
            ],
        )
    )
    readings = Traces({1: trace(DEPTHS), 2: trace(DEPTHS), 3: trace(DEEP, 1.001)})

    identical.merge(state, readings, "cpt")
    assert state.merged[B].into == A
    near.merge(state, readings, "cpt", THRESHOLDS)

    assert {state.survivor(record) for record in (A, B, C)} == {C}
    assert (state.merged[B].into, state.merged[B].rule) == (C, "identical readings")
    assert not any(merged.into in state.merged for merged in state.merged.values())
    assert len(state.merged) == 2
    assert [sheet.cpt_id for sheet in state.sheets_of(C)] == [3]


def test_two_groups_of_copies_are_each_merged() -> None:
    """Found on the whole mirror: the second group was looked up after the first was folded."""
    elsewhere = -41.0
    state = _cpt(
        [
            a_record(A),
            a_record(B, latitude=NEAR),
            a_record(C, latitude=elsewhere),
            a_record(10_000_004, latitude=elsewhere + 0.0001),
        ],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(C, "CPT_3.csv", None, 3),
            a_sheet(10_000_004, "CPT_4.csv", None, 4),
        ],
        {
            # The later record of the first group has the deeper copy and
            # stands, so the test of the earlier one is folded.
            1: trace(DEPTHS),
            2: trace(DEEP, 1.001),
            3: trace(DEPTHS, 2.0),
            4: trace(DEPTHS, 2.002),
        },
    )

    assert state.survivor(A) == B
    assert state.survivor(10_000_004) == C
    assert set(state.folded) == {("cpt", 1), ("cpt", 4)}


def test_a_copy_that_reaches_beyond_the_sounding_it_matches_is_not_folded_into_it() -> (
    None
):
    """Though another, deeper sounding of the survivor covers its depths."""
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(A, "CPT_1_other.csv", None, 4),
            a_sheet(B, "CPT_2.csv", None, 2),
        ],
        {
            1: trace(DEPTHS),
            4: trace(DEEP, 3.0),
            2: trace(DEPTHS + [4.1, 4.2], u=None),
        },
    )

    assert state.survivor(B) == A
    assert state.folded == {}
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1, 4, 2]


def test_a_copy_of_a_sounding_that_came_with_an_earlier_merge_is_folded_into_it() -> (
    None
):
    """B has a copy of A's sounding and a deeper one of its own; C has a copy of that."""
    two_channels = {"u": None}
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR), a_record(C, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(B, "CPT_2_deep.csv", None, 5),
            a_sheet(C, "CPT_3_deep.csv", None, 3),
        ],
        {
            1: trace(DEPTHS),
            2: trace(DEPTHS, 1.001, **two_channels),
            5: trace(DEEP, 2.0, **two_channels),
            3: trace(DEEP, 2.002, **two_channels),
        },
    )

    assert {state.survivor(record) for record in (A, B, C)} == {A}
    assert state.folded["cpt", 2].into == 1
    assert state.folded["cpt", 3].into == 5
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1, 5]


def test_the_deeper_copy_stands_also_where_it_is_from_an_ags_file() -> None:
    """Else the sounding would stand twice: the shallower copy, and the AGS one beside it."""
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2_AGS.ags", None, 2, origin="AGS file"),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS + [4.1, 4.2], 1.001)},
    )

    assert state.survivor(A) == B
    assert state.folded["cpt", 1].into == 2
    assert [sheet.cpt_id for sheet in state.sheets_of(B)] == [2]


def test_of_copies_equally_complete_the_one_not_from_an_ags_file_stands() -> None:
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1_AGS.ags", None, 1, origin="AGS file"),
            a_sheet(B, "CPT_2.csv", None, 2),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 1.001)},
    )

    assert state.survivor(A) == B


def test_a_record_without_a_place_is_near_nothing() -> None:
    state = _cpt(
        [a_record(A, latitude=None, longitude=None), a_record(B), a_record(C, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(C, "CPT_3.csv", None, 3),
        ],
        {1: trace(DEPTHS, 1.0005), 2: trace(DEPTHS), 3: trace(DEPTHS, 1.001)},
    )  # fmt: skip

    assert set(state.merged) == {C}


def test_traces_with_no_channel_in_common_are_not_a_match() -> None:
    only_qc = [(depth, 1.0 + depth, None, None) for depth in DEPTHS]
    only_fs = [(depth, None, 0.01 * (1.0 + depth), None) for depth in DEPTHS]
    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: only_qc, 2: only_fs},
    )

    assert state.merged == {}


def test_a_record_alone_has_nothing_to_be_compared_with() -> None:
    state = _cpt([a_record(A)], [a_sheet(A, "CPT_1.csv", None, 1)], {1: trace(DEPTHS)})

    assert state.merged == {}


def test_what_was_compared_is_kept_for_calibration() -> None:
    calibration: dict = {}
    _cpt(
        [a_record(A), a_record(B, latitude=NEAR), a_record(C, latitude=NEAR)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(C, "CPT_3.csv", None, 3),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 1.001), 3: trace(DEPTHS, 3.0)},
        calibration,
    )

    assert len(calibration["positive"]) == 1
    assert set(calibration["positive"][0]) == {
        "spatial_m", "date_days", "name_sim", "max_depth_diff_m", "trace_score",
        "overlap_containment",
    }  # fmt: skip
    assert len(calibration["positive"]) + len(calibration["negative"]) <= 3


def _boreholes(
    records: list[Record], holes: list[Hole], tests: dict[int, list[tuple]]
) -> State:
    state = State(a_picture(records, holes=holes))
    near.merge(state, Traces(tests=tests), "borehole", THRESHOLDS)
    return state


LOG = [(1.5 * step, 10.0 + step, None, None) for step in range(1, 9)]
ALIKE = [
    (depth, blows + (0.2 if depth == 6.0 else 0.0), None, None)
    for depth, blows, *_ in LOG
]


def test_borehole_records_with_alike_tests_at_one_place_become_one() -> None:
    state = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04", latitude=NEAR)],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: ALIKE},
    )

    assert state.survivor(B) == A
    assert [hole.borehole_id for hole in state.holes_of(A)] == [1, 2]
    assert state.folded == {}


def test_boreholes_with_names_of_different_holes_are_not_a_match() -> None:
    state = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH05", latitude=NEAR)],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: ALIKE},
    )

    assert state.merged == {}


def test_a_group_that_holds_two_different_boreholes_is_left_alone() -> None:
    """C, unnamed, holds the log of BH04 and that of BH05: it could be either, and is
    neither, as the pass of identical readings decides; BH04 and BH05 stay two."""
    other = [(1.5 * step, 30.0 - step, None, None) for step in range(1, 9)]
    other_alike = [
        (depth, blows + (0.2 if depth == 6.0 else 0.0), None, None)
        for depth, blows, *_ in other
    ]
    state = _boreholes(
        [
            a_record(A, name="BH04"),
            a_record(B, name="BH05", latitude=NEAR),
            a_record(C, name=None, latitude=NEAR),
        ],
        [
            a_hole(1, A, "PDF"),
            a_hole(2, B, "PDF"),
            a_hole(3, C, "PDF"),
            a_hole(4, C, "AGS"),
        ],
        {1: LOG, 3: ALIKE, 2: other, 4: other_alike},
    )

    assert state.merged == {}


def _two_holes(tests: list[tuple], other_tests: list[tuple]) -> State:
    """Two records of one name at one place, a PDF log each."""
    return _boreholes(
        [a_record(A, name="BH05"), a_record(B, name="BH5", latitude=NEAR)],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: tests, 2: other_tests},
    )


def test_a_log_filed_twice_whose_tests_are_refused_becomes_one_borehole() -> None:
    """A count, then three refusals; the second filing writes each test 0.1 m deeper.

    A refused test takes part by its figure, test against test by depth.
    """
    log = [(1.5, 8.0, None, None)] + [
        (depth, "50+", None, None, "reported") for depth in (2.9, 4.4, 5.9)
    ]
    deeper = [(round(depth + 0.1, 2), *rest) for depth, *rest in log]

    state = _two_holes(log, deeper)

    assert state.survivor(B) == A


def test_two_logs_of_constant_counts_at_other_depths_are_two_boreholes() -> None:
    """No test of the one is within reach of a test of the other: nothing pairs,
    though two lines of 50 drawn between the tests would be the same line."""
    log = [(depth, 50.0, None, None) for depth in (4.5, 6.0, 7.5, 9.0, 10.0, 10.5)]
    other = [
        (depth, 50.0, None, None) for depth in (1.5, 3.0, 9.35, 12.04, 13.42, 15.0)
    ]

    assert _two_holes(log, other).merged == {}


def test_a_log_with_a_test_the_other_lacks_is_another_log() -> None:
    """Every test in the depths both logs reach must have its partner."""
    log = [(depth, 10.0 + depth, None, None) for depth in (1.5, 3.0, 4.5, 6.0, 7.5)]
    lacking = [test for test in log if test[0] != 4.5]

    assert _two_holes(log, lacking).merged == {}


def test_a_refused_test_is_compared_by_its_figure_within_the_tolerance() -> None:
    """A refusal of 50 against a count of 26 at one depth: two logs, not one."""
    log = [(1.5, 8.0, None, None), (3.0, 12.0, None, None), (4.5, 26.0, None, None),
           (6.0, 30.0, None, None)]  # fmt: skip
    refused = [*log[:2], (4.5, "50+", None, None, "reported"), log[3]]

    assert _two_holes(log, refused).merged == {}


CLOSE = -43.5 + 0.7 / 111_000
"""About 0.7 m north of the usual place."""

REFUSED_TWICE = [(depth, "50+", None, None, "reported") for depth in (1.5, 3.0)]


@pytest.mark.parametrize(
    ("name", "other_name", "tests"),
    [
        (None, None, REFUSED_TWICE),
        ("Site X", "Site X", REFUSED_TWICE),
        (None, None, [(1.5, 50.0, None, None), (3.0, 50.0, None, None)]),
        (None, None, [(1.5, 0.0, None, None), (3.0, 0.0, None, None)]),
    ],
)
def test_logs_whose_paired_tests_all_hold_one_value_are_two_boreholes(
    name: str | None, other_name: str | None, tests: list[tuple]
) -> None:
    """Two holes 0.7 m apart, each refused (or of one count) at 1.5 and 3.0 m: any two
    holes there could give that, so it is no evidence of one log."""
    state = _boreholes(
        [a_record(A, name=name), a_record(B, name=other_name, latitude=CLOSE)],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: tests, 2: tests},
    )

    assert state.merged == {}


def test_a_log_of_two_tests_of_two_values_filed_twice_becomes_one_borehole() -> None:
    """4 blows at 1.5 m and a refusal at 3.0 m, the second filing 0.1 m deeper."""
    log = [(1.5, 4.0, None, None), (3.0, "50+", None, None, "reported")]
    deeper = [(round(depth + 0.1, 2), *rest) for depth, *rest in log]

    assert _two_holes(log, deeper).survivor(B) == A


def test_a_copy_whose_last_depth_differs_by_rounding_is_folded_across_records() -> None:
    """7.53 m in one record, 7.52999999999999 m in the other: the noise of a number,
    as within a record."""
    bottom = trace(DEPTHS[30:])
    bottom[-1] = (DEPTHS[-1] + 1e-14, *bottom[-1][1:])

    state = _cpt(
        [a_record(A), a_record(B, latitude=NEAR)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: bottom},
    )

    assert state.survivor(B) == A
    assert state.folded["cpt", 2].into == 1
