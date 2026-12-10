"""Records that hold the same readings become one record."""

from typing import Any

import pytest

from geotech_extract.curate import identical, soundings, survivor, values
from geotech_extract.curate.picture import Hole, Record, Sheet
from geotech_extract.curate.state import State
from tests.curate.making import (
    DEPTHS,
    Traces,
    a_dilatometer,
    a_hole,
    a_picture,
    a_profile,
    a_record,
    a_sheet,
    rows_as_decided,
    trace,
)

A, B, C, D = 10_000_001, 10_000_002, 10_000_003, 10_000_004
DEEP = [round(0.1 * step, 2) for step in range(1, 81)]
RULE = "identical readings"
SAME_BOREHOLE = {"max_distance_m": 1000.0, "min_readings": 2}
LOG = [(1.5, 12.0, None, None), (3.0, 20.0, None, None), (4.5, 50.0, None, "N=50+")]


def _cpt(
    records: list[Record], sheets: list[Sheet], traces: dict[int, list[tuple]]
) -> State:
    state = State(a_picture(records, sheets))
    identical.merge(state, Traces(traces), "cpt")
    return state


def _boreholes(
    records: list[Record], holes: list[Hole], tests: dict[int, list[tuple]]
) -> tuple[State, list[dict]]:
    state = State(a_picture(records, holes=holes))
    not_merged: list[dict] = []
    identical.merge(state, Traces(tests=tests), "borehole", SAME_BOREHOLE, not_merged)
    return state, not_merged


def test_two_records_with_the_same_trace_become_one() -> None:
    state = _cpt(
        [a_record(A), a_record(B)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.survivor(B) == A
    merged = state.merged[B]
    assert (merged.into, merged.rule, merged.distance_m) == (
        A,
        "identical readings",
        0.0,
    )
    assert merged.evidence["matched_record_id"] == A
    folded = state.folded["cpt", 2]
    assert (folded.into, folded.rule) == (1, "same test in a merged record")
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1]


def test_the_distance_between_them_is_stored_however_far() -> None:
    state = _cpt(
        [a_record(A, latitude=-43.5), a_record(B, latitude=-37.0)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.merged[B].distance_m == pytest.approx(722_800, rel=0.01)


def test_records_whose_traces_differ_stay_two() -> None:
    state = _cpt(
        [a_record(A), a_record(B)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 1.0001)},
    )

    assert state.merged == {}


def test_a_sounding_only_the_merged_record_had_moves_to_the_survivor() -> None:
    """And the record with more readings of its own is the one that stands."""
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(B, "CPT_2_deep.csv", None, 3),
            a_sheet(B, "CPT_2_deep.xls", "Header", predrill_depth_m=1.2),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS), 3: trace(DEEP, 2.0)},
    )

    assert state.survivor(A) == B
    assert state.folded["cpt", 1].into == 2
    assert [sheet.cpt_id for sheet in state.sheets_of(B)] == [2, 3, None]

    # The other way: what the merged record alone had is under the survivor.
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(A, "CPT_1_deep.csv", None, 4),
            a_sheet(A, "CPT_1_deeper.csv", None, 5),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(B, "CPT_2_deep.csv", None, 3),
            a_sheet(B, "CPT_2_deep.xls", "Header", predrill_depth_m=1.2),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS), 3: trace(DEEP, 2.0),
         4: trace(DEEP, 3.0), 5: trace(DEEP, 4.0)},
    )  # fmt: skip

    assert state.survivor(B) == A
    assert [(sheet.record_id, sheet.cpt_id) for sheet in state.sheets_of(A)] == [
        (A, 1), (A, 4), (A, 5), (B, 3), (B, None),
    ]  # fmt: skip
    assert state.holder(("cpt", 3)) == A


def test_three_records_with_one_trace_end_under_one() -> None:
    state = _cpt(
        [a_record(A), a_record(B), a_record(C)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(C, "CPT_3.csv", None, 3),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS), 3: trace(DEPTHS)},
    )

    assert {state.survivor(record) for record in (A, B, C)} == {A}
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1]
    assert set(state.folded) == {("cpt", 2), ("cpt", 3)}


def test_records_joined_through_a_third_leave_no_copy_twice_under_the_survivor() -> (
    None
):
    """A and B share one trace, B and C another: C's copy is folded into B's."""
    state = _cpt(
        [a_record(A), a_record(B), a_record(C)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(A, "CPT_1_b.csv", None, 4),
            a_sheet(A, "CPT_1_c.csv", None, 5),
            a_sheet(B, "CPT_2.csv", None, 2),
            a_sheet(B, "CPT_2_y.csv", None, 6),
            a_sheet(C, "CPT_3_y.csv", None, 3),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS), 6: trace(DEEP, 2.0), 3: trace(DEEP, 2.0),
         4: trace(DEEP, 3.0), 5: trace(DEEP, 4.0)},
    )  # fmt: skip

    assert {state.survivor(record) for record in (A, B, C)} == {A}
    assert state.folded["cpt", 2].into == 1
    assert state.folded["cpt", 3].into == 6
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1, 4, 5, 6]
    # C shares nothing with the survivor itself: it is merged for what it shares with B.
    assert state.merged[C].evidence["matched_record_id"] == B


def test_a_record_holding_the_file_another_folded_into_its_sounding_is_merged() -> None:
    """A folded its csv into its workbook, which has the pore pressure; B holds the csv.

    Whether two uploads hold one sounding does not depend on what else one
    of them holds: the copies a record folded are fingerprinted too.
    """
    state = State(
        a_picture(
            [a_record(A), a_record(B, name="Site 7")],
            [
                a_sheet(A, "CPT_1.xlsx", "Data", 1),
                a_sheet(A, "CPT_1.csv", None, 2),
                a_sheet(B, "upload.csv", None, 3),
            ],
        )
    )
    readings = Traces(
        {1: trace(DEPTHS), 2: trace(DEPTHS, u=None), 3: trace(DEPTHS, u=None)}
    )
    soundings.consolidate(
        state,
        readings,
        {"near_identical": {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}},
    )
    assert state.folded["cpt", 2].into == 1

    identical.merge(state, readings, "cpt")

    assert state.survivor(B) == A
    folded = state.folded["cpt", 3]
    assert (folded.into, folded.rule) == (1, "same test in a merged record")
    # The fingerprint is that of the copy folded before, which the evidence names.
    assert folded.evidence["folded_copies"] == [2]
    assert state.merged[B].evidence["folded_copies"] == [2]
    assert [sheet.cpt_id for sheet in state.sheets_of(A)] == [1]


def test_the_same_borehole_filed_twice_is_merged() -> None:
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04")],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: LOG},
    )

    assert state.survivor(B) == A
    # The readings of both are under the survivor; which stands for the
    # borehole, and what each gives, is settled for the record as a whole.
    assert [hole.borehole_id for hole in state.holes_of(A)] == [1, 2]
    assert state.folded == {}
    assert not_merged == []


def test_boreholes_farther_apart_than_the_limit_are_listed_and_not_merged() -> None:
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04", latitude=-43.6)],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: LOG},
    )

    assert state.merged == {}
    [row] = not_merged
    assert row["reason"] == "farther apart than 1000 m"
    assert (row["source_record_id_a"], row["source_record_id_b"]) == ("1", "2")
    assert (row["test_id_a"], row["test_id_b"], row["n_readings"]) == (1, 2, 3)
    assert row["distance_m"] == pytest.approx(11_119.5, rel=0.01)


def test_boreholes_named_bh04_and_bh05_are_not_merged() -> None:
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH05")],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: LOG},
    )

    assert state.merged == {}
    assert [row["reason"] for row in not_merged] == [
        "the investigation names are of different boreholes"
    ]


def test_boreholes_that_share_a_single_reading_are_not_merged() -> None:
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04")],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG[:1], 2: LOG[:1]},
    )

    assert state.merged == {}
    assert [row["reason"] for row in not_merged] == ["fewer than 2 readings"]


def test_readings_in_words_alone_show_nothing() -> None:
    words = [(1.5, None, None, "N=R"), (3.0, None, None, "N=R")]
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04")],
        [a_hole(1, A, "AGS"), a_hole(2, B, "AGS")],
        {1: words, 2: words},
    )

    assert state.merged == {}
    assert [row["reason"] for row in not_merged] == ["fewer than 2 readings"]


def test_a_group_with_two_different_boreholes_is_left_alone() -> None:
    """C could be BH04 or BH05: it is neither, and nothing of the group is merged."""
    other = [(1.0, 5.0, None, None), (2.0, 6.0, None, None)]
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH05"), a_record(C, name="Site 7")],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF"), a_hole(3, C, "PDF"), a_hole(4, C, "AGS")],
        {1: LOG, 3: LOG, 2: other, 4: other},
    )  # fmt: skip

    assert state.merged == {}
    assert (
        sorted(row["reason"] for row in not_merged)
        == ["in a group with boreholes that are not merged"] * 2
    )


def test_a_reading_without_tests_is_like_no_other() -> None:
    state, not_merged = _boreholes(
        [a_record(A, name="BH04"), a_record(B, name="BH04")],
        [a_hole(1, A, "PDF", tests=0), a_hole(2, B, "PDF", tests=0)],
        {1: [], 2: []},
    )

    assert (state.merged, not_merged) == ({}, [])


def test_a_record_whose_trace_is_not_from_an_ags_file_stands() -> None:
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(A, "CPT_1_AGS.ags", None, 1, origin="AGS file"),
            a_sheet(B, "CPT_2.csv", None, 2),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.survivor(A) == B


def test_then_the_record_with_more_of_its_row_filled_stands() -> None:
    state = _cpt(
        [a_record(A, filled=7), a_record(B, filled=9)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.survivor(A) == B


def test_then_the_first_in_source_order_whatever_the_ids() -> None:
    late, early = a_record(A, number=10), a_record(B, number=9)
    state = _cpt(
        [early, late],
        [a_sheet(A, "CPT_10.csv", None, 1), a_sheet(B, "CPT_9.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.survivor(A) == B


def test_the_record_that_stands_is_chosen_among_those_given() -> None:
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        )
    )
    records = list(state.picture.records.values())

    chosen = survivor.choose(
        records,
        {A: [("cpt", 1)], B: [("cpt", 2)]},
        state,
        Traces({1: trace(DEPTHS), 2: trace(DEPTHS)}),
        completeness={A: (2, 4.0), B: (3, 4.0)},
    )

    assert chosen.record_id == B


def test_the_sounding_that_stands_takes_what_the_copy_of_the_merged_record_states() -> (
    None
):
    """Nothing a file states of a sounding is dropped because its copy is folded."""
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(A, "CPT_1.csv", None, 1),
            a_sheet(B, "CPT_2.csv", None, 2, predrill_depth_m=1.2),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    [stands] = state.sheets_of(A)
    assert stands.cpt_id == 1
    assert state.values_of(stands)["predrill_depth_m"] == 1.2
    assert state.given[stands.key] == {"predrill_depth_m": (1.2, (B, "CPT_2.csv", ""))}


def test_what_the_standing_sounding_states_itself_is_not_replaced_by_the_copys() -> (
    None
):
    """Found on the whole mirror: an assumed level of 1.0 m became the copy's 1.5 m.

    Two uploads of one sounding can state different values; which is right
    is not for a merge to decide, so the one that stands keeps its own.
    """
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(
                A, "CPT_1.csv", None, 1,
                assumed_gwl_m=1.0, assumed_gwl_kind="assumed", predrill_depth_m=0.0,
            ),
            a_sheet(
                B, "CPT_2.csv", None, 2,
                assumed_gwl_m=1.5, assumed_gwl_kind="estimated", predrill_depth_m=7.0,
                collapse_depth_m=3.5,
            ),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )  # fmt: skip

    [stands] = state.sheets_of(A)
    held = state.values_of(stands)
    assert (held["assumed_gwl_m"], held["assumed_gwl_kind"]) == (1.0, "assumed")
    assert held["predrill_depth_m"] == 0.0
    # What it does not state, it takes.
    assert held["collapse_depth_m"] == 3.5
    assert state.given[stands.key] == {"collapse_depth_m": (3.5, (B, "CPT_2.csv", ""))}


def test_the_values_a_copy_of_a_merged_record_states_differently_are_listed() -> None:
    """The sounding that stands keeps its own, and the report says so."""
    state = _cpt(
        [a_record(A), a_record(B)],
        [
            a_sheet(
                A, "CPT_1.csv", None, 1,
                assumed_gwl_m=1.0, assumed_gwl_kind="assumed", predrill_depth_m=0.0,
            ),
            a_sheet(
                B, "CPT_2.xls", "TabulatedData", 2,
                assumed_gwl_m=1.5, assumed_gwl_kind="estimated", predrill_depth_m=7.0,
                collapse_depth_m=3.5,
            ),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )  # fmt: skip

    kept = (
        "a sounding keeps what it states; a copy of another record gives it only"
        " what it states none of"
    )
    assert rows_as_decided(state) == [
        {
            "record_id": A,
            "source_record_id": "1",
            "column": "assumed_gwl_m",
            "values": "1.0; 1.5",
            "cpt_id": 1,
            "sheets": "1.0 in CPT_1.csv; 1.5 in CPT_2.xls / TabulatedData of record 2",
            "kept": 1.0,
            "why": kept,
        },
        {
            "record_id": A,
            "source_record_id": "1",
            "column": "predrill_depth_m",
            "values": "0.0; 7.0",
            "cpt_id": 1,
            "sheets": "0.0 in CPT_1.csv; 7.0 in CPT_2.xls / TabulatedData of record 2",
            "kept": 0.0,
            "why": kept,
        },
    ]


def test_records_without_a_place_with_the_same_trace_are_merged_without_a_distance() -> (
    None
):
    state = _cpt(
        [a_record(A, latitude=None, longitude=None), a_record(B)],
        [a_sheet(A, "CPT_1.csv", None, 1), a_sheet(B, "CPT_2.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert state.merged[B].into == A
    assert state.merged[B].distance_m is None


def test_borehole_records_without_a_place_are_listed_and_not_merged() -> None:
    """How far apart they are cannot be said, so it cannot be said they are one."""
    state, not_merged = _boreholes(
        [a_record(A, name="BH04", latitude=None, longitude=None), a_record(B, name="BH04")],
        [a_hole(1, A, "PDF"), a_hole(2, B, "PDF")],
        {1: LOG, 2: LOG},
    )  # fmt: skip

    assert state.merged == {}
    [row] = not_merged
    assert row["reason"] == "one of the two has no place"
    assert row["distance_m"] is None


_SAME = ((0.5, 150.0, 300.0, None, 150.0, 290.0, None),)
_OTHER = ((0.7, 160.0, 320.0, None, 160.0, 300.0, None),)
_OF_A_KIND = {
    "velocity_profile": lambda number, record, file, readings, source_kind: a_profile(
        number, record, file, readings, source_kind=source_kind
    ),
    "dilatometer": lambda number, record, file, readings, source_kind: a_dilatometer(
        number, record, file, readings, source_kind=source_kind
    ),
}


def _copies(kind: str, *tests: tuple) -> State:
    """Records A and B, each test given as (id, record, file, readings, source kind)."""
    made: list[Any] = [_OF_A_KIND[kind](*test) for test in tests]
    records = [a_record(A), a_record(B)]
    if kind == "velocity_profile":
        return State(a_picture(records, profiles=made))
    return State(a_picture(records, dilatometers=made))


@pytest.mark.parametrize("kind", list(_OF_A_KIND))
def test_of_the_copies_in_a_record_the_file_of_the_investigation_and_the_own_stand(
    kind: str,
) -> None:
    state = _copies(
        kind,
        (1, A, "a.ags", _SAME, "AGS file"),
        (2, A, "b.xlsx", _SAME, "file of the investigation"),
        (3, A, "c.xlsx", _OTHER, "file of the investigation"),
        (4, B, "d.xlsx", _SAME, "file of the investigation"),
    )
    state.merge(B, A, RULE, {})

    identical.fold_copies(
        state, kind, lambda test: test.readings, "same test in one record, by kind"
    )

    assert state.tests_of(A, kind) == [(kind, 2), (kind, 3)]
    # The other copy of a file of the investigation came by a merge.
    assert (state.folded[kind, 4].into, state.folded[kind, 4].rule) == (
        2,
        "same test in a merged record",
    )
    # Both the record's own: the rule of the kind.
    assert (state.folded[kind, 1].into, state.folded[kind, 1].rule) == (
        2,
        "same test in one record, by kind",
    )


@pytest.mark.parametrize("kind", list(_OF_A_KIND))
def test_the_same_test_in_two_records_is_told_once_for_each_pair(kind: str) -> None:
    state = _copies(
        kind,
        (1, A, "a.xlsx", _SAME, "file of the investigation"),
        (2, A, "b.xlsx", _OTHER, "file of the investigation"),
        (3, B, "c.xlsx", _SAME, "file of the investigation"),
    )

    rows = identical.same_in_two_records(state, kind, lambda test: test.readings)

    assert [
        (row["kind"], row["test_id_a"], row["test_id_b"], row["n_readings"])
        for row in rows
    ] == [(kind, 1, 3, 1)]
    assert rows[0]["reason"] == identical.NOT_MERGED_FOR_THIS_KIND


def test_a_row_of_what_is_not_merged_names_both_records_and_their_distance() -> None:
    state = State(
        a_picture(
            [
                a_record(A, name="SCPT-1"),
                a_record(B, latitude=-43.4999, name=None),
                a_record(C, latitude=None, longitude=None),
            ]
        )
    )

    row = identical._not_merged_row(state, "borehole", (A, 7), (B, 9), 12, "far")
    no_place = identical._not_merged_row(state, "borehole", (A, 7), (C, 8), 3, "far")

    assert list(row) == list(identical.NOT_MERGED_COLUMNS)
    assert row == {
        "kind": "borehole",
        "source_record_id_a": "1",
        "source_record_id_b": "2",
        "record_id_a": A,
        "record_id_b": B,
        "test_id_a": 7,
        "test_id_b": 9,
        "investigation_name_a": "SCPT-1",
        "investigation_name_b": None,
        # 11.12 m, to the decimetre.
        "distance_m": 11.1,
        "n_readings": 12,
        "reason": "far",
    }
    assert no_place["distance_m"] is None


def test_a_row_of_a_copy_that_a_merge_folds_names_the_sounding_that_stands() -> None:
    """B chose 0.35 of its own two copies (the trace, from 0.4 m, does not contradict
    it); B's sounding is then folded into A's, which keeps its 1.5: the row is A's
    sounding's, with the value it holds."""
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            [
                a_sheet(A, "CPT_1.csv", None, 1, predrill_depth_m=1.5),
                a_sheet(B, "CPT_2_AGS01.xls", "TabulatedData", 2, predrill_depth_m=0.0),
                a_sheet(B, "CPT_2_RAW01.txt", "0", 3, predrill_depth_m=0.35),
            ],
        )
    )
    below = DEPTHS[3:]
    readings = Traces({1: trace(below), 2: trace(below), 3: trace(below)})
    soundings.consolidate(
        state,
        readings,
        {"near_identical": {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}},
    )
    identical.merge(state, readings, "cpt")

    rows = values.standing_rows(state, state.conflicts)

    assert [(row["record_id"], row["cpt_id"], row["kept"]) for row in rows] == [
        (A, 1, 1.5),
        (A, 1, 1.5),
    ]
    assert rows[0]["sheets"] == (
        "0.0 in CPT_2_AGS01.xls / TabulatedData of record 2;"
        " 0.35 in CPT_2_RAW01.txt / 0 of record 2"
    )
    assert rows[0]["why"] == values.KEPT_BY_THE_SOUNDING
    assert rows[1]["values"] == "0.35; 1.5"


def test_a_value_a_sounding_was_given_is_named_by_the_sheet_that_states_it() -> None:
    """A's sounding takes its predrill, 1.2 m, from the header sheet of its file; B's
    copy of it states 1.5 m. The row of the two names the header for the 1.2."""
    state = State(
        a_picture(
            [a_record(A), a_record(B)],
            [
                a_sheet(A, "CPT_1.xls", "Data", 1),
                a_sheet(A, "CPT_1.xls", "Header", predrill_depth_m=1.2),
                a_sheet(B, "CPT_2.csv", None, 2, predrill_depth_m=1.5),
            ],
        )
    )
    readings = Traces({1: trace(DEPTHS), 2: trace(DEPTHS)})
    soundings.consolidate(
        state,
        readings,
        {"near_identical": {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}},
    )
    identical.merge(state, readings, "cpt")

    [row] = values.standing_rows(state, state.conflicts)

    assert row["sheets"] == "1.2 in CPT_1.xls / Header; 1.5 in CPT_2.csv of record 2"
