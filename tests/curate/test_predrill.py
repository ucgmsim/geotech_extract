"""A stated predrill depth is judged by the trace of its sounding."""

import numpy as np
import pytest

from geotech_extract.cpt import supplemental
from geotech_extract.curate import predrill, soundings, values
from geotech_extract.curate.state import CPT, State
from geotech_extract.db import shape
from tests.curate.making import Traces, a_picture, a_record, a_sheet, rows_as_decided

NAN = float("nan")


def _trace(readings: list[tuple[float, float]]) -> np.ndarray:
    """A trace of (depth, cone resistance), the other channels empty."""
    return np.array([(depth, qc, NAN, NAN) for depth, qc in readings])


FIRM = _trace([(round(0.1 * step, 2), 2.0) for step in range(1, 41)])
"""Firm ground from 0.1 m to 4.0 m."""


@pytest.mark.parametrize(
    ("depth", "trace", "judged"),
    [
        (1.5, FIRM, predrill.FIRM_GROUND_ABOVE),
        (5.0, FIRM, predrill.ENDS_ABOVE),
        # An open hole: no reading above the depth, or no resistance.
        (1.5, _trace([(1.5, 2.0), (3.0, 2.0)]), None),
        (1.5, _trace([(0.5, 0.1), (1.0, 0.1), (1.5, 2.0), (3.0, 2.0)]), None),
        # Loose fill: resistance above the depth, but not firm.
        (1.5, _trace([(0.5, 0.5), (1.0, 0.8), (1.5, 2.0), (3.0, 2.0)]), None),
        # No cone resistance above the depth.
        (1.5, _trace([(0.5, NAN), (1.0, NAN), (1.5, 2.0), (3.0, 2.0)]), None),
        # No trace to judge it by, and a 0, which is no depth.
        (1.5, None, None),
        (0.0, FIRM, None),
    ],
)
def test_a_depth_is_judged_by_the_readings_above_it(
    depth: float, trace: np.ndarray | None, judged: str | None
) -> None:
    assert predrill.contradiction(depth, trace) == judged


def test_a_reading_at_the_depth_less_its_margin_is_not_above_it() -> None:
    """1.4 m against 1.5 m: not above, so the trace holds no reading above it."""
    assert predrill.contradiction(1.5, _trace([(1.4, 2.0), (3.0, 2.0)])) is None


def test_half_the_readings_above_a_depth_in_firm_ground_contradict_it() -> None:
    assert (
        predrill.contradiction(1.5, _trace([(0.5, 2.0), (1.0, 0.5), (3.0, 2.0)]))
        == predrill.FIRM_GROUND_ABOVE
    )


def test_a_trace_whose_last_reading_is_the_depth_and_its_margin_reaches_it() -> None:
    """A last reading at 1.6 m against 1.5 m: the trace does not end above it."""
    assert predrill.contradiction(1.5, _trace([(1.5, 2.0), (1.6, 2.0)])) is None


def _finding(value: float | None) -> supplemental.Finding:
    return supplemental.Finding(
        supplemental.PREDRILL_DEPTH, value, "stated", "predrill", str(value), 0, 0
    )


def test_a_depth_the_trace_does_not_contradict_ranks_first_and_one_it_does_last() -> (
    None
):
    rank = predrill.rank_by(_trace([(1.0, 0.1), (2.0, 2.0), (3.0, 2.0)]))

    assert [rank(_finding(value)) for value in (1.5, 0.0, 2.5, 3.5, None)] == [
        0,
        1,
        2,
        2,
        None,
    ]


A = 10_000_001
SETTINGS = {"near_identical": {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}}
DEPTHS = [round(0.1 * step, 2) for step in range(1, 41)]


def _readings(qc_above_1_m: float | None = 2.0, start: float = 0.1) -> list[tuple]:
    """A sounding from ``start`` to 4.0 m: firm below 1.0 m, and above it a cone
    resistance of ``qc_above_1_m`` (an open hole at 0.1 MPa)."""
    return [
        (d, 2.0 + d if d >= 1.0 else qc_above_1_m, 0.02, None)
        for d in DEPTHS
        if d >= start
    ]


def _chosen(predrills: dict[str, float | None], readings: list[tuple]) -> State:
    """Copies of one sounding in one record, each file stating its predrill."""
    sheets = [
        a_sheet(A, file, None, number, predrill_depth_m=value)
        for number, (file, value) in enumerate(predrills.items(), start=1)
    ]
    state = State(a_picture([a_record(A)], sheets))
    soundings.consolidate(
        state, Traces(dict.fromkeys(range(1, len(sheets) + 1), readings)), SETTINGS
    )
    return state


def _predrill(state: State) -> object:
    [stands] = state.sheets_of(A)
    return state.values_of(stands)["predrill_depth_m"]


def test_a_0_is_kept_before_a_depth_above_which_the_trace_reads_firm_ground() -> None:
    """The logger's raw file states 0, the tabulated export 1.5 m; the trace reads
    firm ground from the surface: ground pushed, not a hole."""
    state = _chosen(
        {"CPT_1_AGS01.xls": 1.5, "CPT_1_RAW01.txt": 0.0}, _readings(qc_above_1_m=1.5)
    )

    assert _predrill(state) == 0.0
    [row] = rows_as_decided(state)
    assert (row["values"], row["kept"]) == ("0.0; 1.5", 0.0)
    assert row["why"] == (
        "a 0, or a predrill depth that the trace does not contradict, before a depth"
        " that it contradicts: the trace reads firm ground above this depth"
    )


@pytest.mark.parametrize(
    "readings",
    [_readings(start=1.0), _readings(qc_above_1_m=0.1)],
    ids=["no reading above it", "an open hole above it"],
)
def test_a_depth_the_trace_bears_out_is_kept_before_a_0(readings: list[tuple]) -> None:
    state = _chosen({"CPT_1_AGS01.xls": 0.0, "CPT_1_RAW01.txt": 1.0}, readings)

    assert _predrill(state) == 1.0


def test_a_0_is_kept_before_a_depth_the_trace_ends_above() -> None:
    state = _chosen({"CPT_1_AGS01.xls": 5.0, "CPT_1_RAW01.txt": 0.0}, _readings())

    assert _predrill(state) == 0.0
    assert [row["why"] for row in rows_as_decided(state)] == [
        (
            "a 0, or a predrill depth that the trace does not contradict, before a"
            " depth that it contradicts: the trace ends above this depth"
        )
    ]


def test_of_two_depths_the_one_the_trace_does_not_contradict_is_kept() -> None:
    """An open hole to 1.0 m and firm ground below: 3.0 m is contradicted, 1.0 m not;
    the first file in the order of the source states 3.0 m."""
    state = _chosen(
        {"CPT_1_AGS01.xls": 3.0, "CPT_1_RAW01.txt": 1.0}, _readings(qc_above_1_m=0.1)
    )

    assert _predrill(state) == 1.0


def test_a_contradicted_depth_that_nothing_else_is_stated_beside_is_kept() -> None:
    state = _chosen({"CPT_1_AGS01.xls": 1.5, "CPT_1_RAW01.txt": None}, _readings())

    assert _predrill(state) == 1.5


def test_a_depth_with_loose_ground_above_it_is_kept_before_a_0() -> None:
    """0.5 MPa above the depth: not firm, so not contradicted."""
    state = _chosen(
        {"CPT_1_AGS01.xls": 0.0, "CPT_1_RAW01.txt": 1.0}, _readings(qc_above_1_m=0.5)
    )

    assert _predrill(state) == 1.0


def _header_judged(soundings_of_other_files: int) -> tuple[State, object]:
    """A file of values only that states a 0 and 1.5 m, beside soundings of other
    files whose traces read firm ground."""
    sheets = [
        a_sheet(A, f"CPT_{number}.csv", None, number)
        for number in range(1, soundings_of_other_files + 1)
    ]
    header = a_sheet(A, "CPT_0.xls", "Header", None, predrill_depth_m=1.5)
    state = State(a_picture([a_record(A)], [*sheets, header]))
    found = {header.key: [_finding(0.0), _finding(1.5)]}
    values.predrill_by_the_trace(state, found, lambda cpt_id: FIRM)
    return state, state.values_of(header)["predrill_depth_m"]


def test_a_sheet_of_values_with_no_sounding_to_judge_it_by_keeps_the_readers_choice() -> (
    None
):
    """Two soundings, neither of the sheet's file: none is the record's only one."""
    state, kept = _header_judged(2)

    assert kept == 1.5
    assert state.conflicts == []


def test_a_sheet_of_values_is_judged_by_the_only_sounding_of_its_record() -> None:
    state, kept = _header_judged(1)

    assert kept == 0.0
    assert [(row["cpt_id"], row["kept"]) for row in rows_as_decided(state)] == [
        (None, 0.0)
    ]


def test_a_tied_sheet_of_values_is_judged_by_the_trace_of_the_sounding_it_ties_to() -> (
    None
):
    """The header names the second push, whose trace reads firm ground from the
    surface. The first push of the file begins at 1.6 m: by its trace 1.5 m would
    stand."""
    first = a_sheet(A, "CPT_1.xls", "CPT1", 1)
    second = a_sheet(A, "CPT_1.xls", "CPT2", 2)
    header = a_sheet(A, "CPT_1.xls", "CPT2 Header", predrill_depth_m=1.5)
    state = State(a_picture([a_record(A)], [first, header, second]))
    traces = {1: _trace([(1.6, 2.0), (2.0, 2.0), (3.0, 2.0)]), 2: FIRM}

    values.predrill_by_the_trace(
        state, {header.key: [_finding(0.0), _finding(1.5)]}, traces.__getitem__
    )

    assert state.values_of(header)["predrill_depth_m"] == 0.0
    assert [
        (row["cpt_id"], row["kept"], row["why"]) for row in rows_as_decided(state)
    ] == [(None, 0.0, values.by_the_trace([0.0, 1.5], FIRM))]


def test_a_sheet_of_values_tied_to_none_is_judged_by_the_first_sounding_of_its_file() -> (
    None
):
    """``Header`` names no push. The first push of the file reads firm ground from the
    surface; the second begins at 1.6 m, and by its trace 1.5 m would stand."""
    first = a_sheet(A, "CPT_1.xls", "CPT1", 1)
    second = a_sheet(A, "CPT_1.xls", "CPT2", 2)
    header = a_sheet(A, "CPT_1.xls", "Header", predrill_depth_m=1.5)
    state = State(a_picture([a_record(A)], [first, second, header]))
    traces = {1: FIRM, 2: _trace([(1.6, 2.0), (2.0, 2.0), (3.0, 2.0)])}

    values.predrill_by_the_trace(
        state, {header.key: [_finding(0.0), _finding(1.5)]}, traces.__getitem__
    )

    assert state.values_of(header)["predrill_depth_m"] == 0.0
    assert [
        (row["cpt_id"], row["kept"], row["why"]) for row in rows_as_decided(state)
    ] == [(None, 0.0, values.by_the_trace([0.0, 1.5], FIRM))]


def test_the_choice_of_a_rejected_sounding_has_no_row_in_the_report() -> None:
    """Both soundings state 5.0 m and a 0, and both traces end at 4.0 m; the quality
    filter rejected the second, and its choice is made again too. A rejected
    sounding is not stored as a sounding (no row of ``cpt``, no readings, no
    values): ``rejected_test`` names it, and the findings of its sheet stay as
    extracted where its record stands. The report tells only of the sounding that
    stands."""
    stands = a_sheet(A, "CPT_1.csv", None, 1, predrill_depth_m=5.0)
    rejected = a_sheet(A, "CPT_2.csv", None, 2, predrill_depth_m=5.0)
    state = State(a_picture([a_record(A)], [stands, rejected]))
    state.reject((CPT, 2), shape.CONSTANT_COLUMN, {})
    found = {sheet.key: [_finding(5.0), _finding(0.0)] for sheet in (stands, rejected)}

    values.predrill_by_the_trace(state, found, lambda cpt_id: FIRM)

    assert [(row["cpt_id"], row["kept"]) for row in rows_as_decided(state)] == [
        (1, 0.0),
        (2, 0.0),
    ]
    assert [
        (row["cpt_id"], row["kept"])
        for row in values.standing_rows(state, state.conflicts)
    ] == [(1, 0.0)]
