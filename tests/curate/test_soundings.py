"""The copies of a sounding within one record become one sounding."""

import math
from collections.abc import Sequence
from unittest.mock import patch

import pytest

from geotech_extract.curate import soundings, values
from geotech_extract.curate.picture import Sheet
from geotech_extract.curate.state import State
from tests.curate.making import (
    DEPTHS,
    Traces,
    a_picture,
    a_record,
    a_sheet,
    trace,
    written_finer,
)

A = 10_000_001
SETTINGS = {"near_identical": {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}}
DEEP = [round(0.1 * step, 2) for step in range(1, 81)]


def _run(
    sheets: list[Sheet], traces: dict[int, list[tuple]]
) -> tuple[State, list[tuple]]:
    """Consolidate one record; give the state and the clusters whose values were chosen."""
    state = State(a_picture([a_record(A)], sheets))
    chosen: list[tuple] = []

    def choose(
        of: State, stands: Sheet, cluster: Sequence[Sheet], trace: object = None
    ) -> None:
        chosen.append((stands.key[1:], [sheet.key[1:] for sheet in cluster]))

    with patch.object(values, "of_the_cluster", choose):
        soundings.consolidate(state, Traces(traces), SETTINGS)
    return state, chosen


def _standing(state: State) -> list[tuple[str, str | None]]:
    return [(sheet.source_file, sheet.source_sheet) for sheet in state.sheets_of(A)]


def test_two_sheets_with_the_same_readings_are_one_sounding() -> None:
    state, chosen = _run(
        [a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "a.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS)},
    )

    assert _standing(state) == [("a.csv", None)]
    folded = state.folded["cpt", 1]
    assert (folded.into, folded.rule) == (2, "same sounding in one record")
    assert folded.evidence == {"match": "identical"}
    assert chosen == [(("a.csv", ""), [("a.csv", ""), ("a.xls", "Data")])]


def test_two_sheets_with_near_identical_readings_are_one_sounding() -> None:
    state, _ = _run(
        [a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "b.xls", "Data", 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 1.001)},
    )

    assert _standing(state) == [("a.xls", "Data")]
    assert state.folded["cpt", 2].evidence == {"match": "near-identical"}


def test_two_soundings_of_one_file_that_differ_stay_two() -> None:
    state, chosen = _run(
        [a_sheet(A, "a.xls", "CPT1", 1), a_sheet(A, "a.xls", "CPT2", 2)],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0)},
    )

    assert _standing(state) == [("a.xls", "CPT1"), ("a.xls", "CPT2")]
    assert state.folded == {}
    assert chosen == []


def test_the_sheets_of_values_of_a_file_join_its_first_trace() -> None:
    state, chosen = _run(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT2", 2),
            a_sheet(A, "a.xls", "Header", predrill_depth_m=1.2),
            a_sheet(A, "a.xls", "Notes", cone_area_ratio=0.8),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0)},
    )

    assert _standing(state) == [("a.xls", "CPT1"), ("a.xls", "CPT2")]
    assert chosen == [
        (
            ("a.xls", "CPT1"),
            [("a.xls", "CPT1"), ("a.xls", "Header"), ("a.xls", "Notes")],
        )
    ]
    assert state.folded == {}


def test_a_sheet_of_values_of_another_file_is_not_joined() -> None:
    """Only the sheets of the file of a trace are weighed for it here."""
    state, chosen = _run(
        [a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "b.xls", "Header", predrill_depth_m=1.2)],
        {1: trace(DEPTHS)},
    )  # fmt: skip

    assert _standing(state) == [("a.xls", "Data"), ("b.xls", "Header")]
    assert chosen == []


def test_the_sheets_of_values_of_a_file_without_a_trace_become_one() -> None:
    state, chosen = _run(
        [
            a_sheet(A, "b.xls", "Header", predrill_depth_m=1.2),
            a_sheet(A, "b.xls", "Setup", cone_area_ratio=0.8),
        ],
        {},
    )

    assert _standing(state) == [("b.xls", "Header")]
    assert chosen == [(("b.xls", "Header"), [("b.xls", "Header"), ("b.xls", "Setup")])]


def test_the_copy_with_a_pore_pressure_stands() -> None:
    state, _ = _run(
        [a_sheet(A, "a.csv", None, 1), a_sheet(A, "b.csv", None, 2)],
        {1: trace(DEPTHS, u=None), 2: trace(DEPTHS)},
    )

    assert _standing(state) == [("b.csv", None)]


def test_the_deeper_copy_stands() -> None:
    state, _ = _run(
        [a_sheet(A, "a.csv", None, 1), a_sheet(A, "b.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEEP)},
    )

    assert _standing(state) == [("b.csv", None)]
    assert state.folded["cpt", 1].into == 2


def test_of_two_alike_the_first_in_source_order_stands_whatever_the_ids() -> None:
    state, _ = _run(
        [a_sheet(A, "CPT_1_Raw9.csv", None, 20), a_sheet(A, "CPT_1_Raw10.csv", None, 3)],
        {20: trace(DEPTHS), 3: trace(DEPTHS)},
    )  # fmt: skip

    assert _standing(state) == [("CPT_1_Raw9.csv", None)]
    assert state.folded["cpt", 3].into == 20


def test_a_copy_that_reaches_beyond_the_one_that_stands_is_not_folded() -> None:
    """One copy has the pore pressure, the other goes deeper: both are kept."""
    state, chosen = _run(
        [a_sheet(A, "a.csv", None, 1), a_sheet(A, "b.csv", None, 2)],
        {1: trace(DEPTHS), 2: trace(DEEP, u=None)},
    )

    assert _standing(state) == [("a.csv", None), ("b.csv", None)]
    assert state.folded == {}
    assert chosen == []


def test_a_copy_of_the_bottom_whose_last_depth_differs_by_rounding_is_folded() -> None:
    """7.53 m in one sheet, 7.52999999999999 m in the other: the noise of a number."""
    whole = trace(DEPTHS)
    bottom = trace(DEPTHS[30:])
    bottom[-1] = (DEPTHS[-1] + 1e-14, *bottom[-1][1:])

    state, chosen = _run(
        [a_sheet(A, "a.xls", "CPT1", 1), a_sheet(A, "a.xls", "CPT1B", 2)],
        {1: whole, 2: bottom},
    )

    assert _standing(state) == [("a.xls", "CPT1")]
    assert state.folded["cpt", 2].into == 1
    assert chosen == [(("a.xls", "CPT1"), [("a.xls", "CPT1"), ("a.xls", "CPT1B")])]


def test_a_copy_that_reaches_a_reading_beyond_is_not_folded() -> None:
    """The tolerance is that of the noise of a number, not of a reading's spacing."""
    bottom = trace([*DEPTHS[30:], round(DEPTHS[-1] + 0.001, 3)])

    state, _ = _run(
        [a_sheet(A, "a.xls", "CPT1", 1), a_sheet(A, "a.xls", "CPT1B", 2)],
        {1: trace(DEPTHS), 2: bottom},
    )

    assert _standing(state) == [("a.xls", "CPT1"), ("a.xls", "CPT1B")]


def test_a_copy_is_folded_only_into_a_sounding_it_matches_itself() -> None:
    """The first and the third are each near the second, and not near each other.

    The third would be folded into the first only through the second: a
    fold drops a trace, so the copy itself must match the one that stands.
    """
    state, _ = _run(
        [
            a_sheet(A, "a.csv", None, 1),
            a_sheet(A, "b.csv", None, 2),
            a_sheet(A, "c.csv", None, 3),
        ],
        {1: trace(DEPTHS, 1.0), 2: trace(DEPTHS, 1.03), 3: trace(DEPTHS, 1.06)},
    )

    assert _standing(state) == [("a.csv", None), ("c.csv", None)]
    assert state.folded["cpt", 2].evidence == {"match": "near-identical"}
    assert ("cpt", 3) not in state.folded


def test_two_versions_joined_by_the_short_sheet_they_agree_on_stay_two() -> None:
    """A sheet of the upper part matches both long sheets; they differ below it."""
    upper = trace(DEPTHS[:20])
    whole = trace(DEPTHS)
    modified = [*whole[:20], *trace(DEPTHS[20:], 3.0)]

    state, _ = _run(
        [
            a_sheet(A, "a.xls", "CPT2", 1),
            a_sheet(A, "a.xls", "CPT2 all depths", 2),
            a_sheet(A, "a.xls", "Modified CPT2", 3),
        ],
        {1: upper, 2: whole, 3: modified},
    )

    assert _standing(state) == [
        ("a.xls", "CPT2 all depths"),
        ("a.xls", "Modified CPT2"),
    ]
    assert state.folded["cpt", 1].into == 2


def test_a_trace_of_one_reading_matches_nothing() -> None:
    state, _ = _run(
        [a_sheet(A, "a.csv", None, 1), a_sheet(A, "b.csv", None, 2)],
        {1: trace(DEPTHS[:1]), 2: trace(DEPTHS)},
    )

    assert _standing(state) == [("a.csv", None), ("b.csv", None)]


def test_two_traces_of_one_reading_that_are_the_same_are_one() -> None:
    state, _ = _run(
        [a_sheet(A, "a.csv", None, 1), a_sheet(A, "b.csv", None, 2)],
        {1: trace(DEPTHS[:1]), 2: trace(DEPTHS[:1])},
    )

    assert _standing(state) == [("a.csv", None)]


@pytest.mark.parametrize(
    ("extent", "other", "apart"),
    [
        ((0.1, 4.0), (5.0, 9.0), True),
        ((5.0, 9.0), (0.1, 4.0), True),
        # Touching at one depth: no range is shared to compare on.
        ((0.1, 4.0), (4.0, 9.0), True),
        ((0.1, 4.0), (3.9, 9.0), False),
        ((0.1, 4.0), (1.0, 2.0), False),
        ((2.0, 2.0), (2.0, 2.0), True),
        ((math.nan, math.nan), (5.0, 9.0), False),
    ],
)
def test_two_traces_are_apart_when_they_share_no_depth(
    extent: tuple[float, float], other: tuple[float, float], apart: bool
) -> None:
    assert soundings._apart(extent, other) is apart


def test_traces_that_share_no_depth_are_not_scored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Their score is infinite: they are copies only if their readings are the same."""

    def no_score(*_: object) -> float:
        raise AssertionError("two traces that share no depth were scored")

    monkeypatch.setattr(soundings, "trace_score", no_score)
    below = [round(depth + 10.0, 2) for depth in DEPTHS]

    state, chosen = _run(
        [
            a_sheet(A, "a.csv", None, 1),
            a_sheet(A, "b.csv", None, 2),
            a_sheet(A, "c.csv", None, 3),
            a_sheet(A, "d.csv", None, 4),
        ],
        {
            1: trace(DEPTHS),
            2: trace(below),
            3: trace(DEPTHS[:1]),
            4: trace(DEPTHS[:1]),
        },
    )

    assert _standing(state) == [("a.csv", None), ("b.csv", None), ("c.csv", None)]
    assert state.folded["cpt", 4].evidence == {"match": "identical"}
    assert chosen == [(("c.csv", ""), [("c.csv", ""), ("d.csv", "")])]


def _dry(u2: list[float]) -> list[tuple]:
    """A sounding of qc and fs as ``trace`` makes them, with the pore pressures given."""
    return [
        (depth, 1.0 + depth, 0.01 * (1.0 + depth), u)
        for depth, u in zip(DEPTHS, u2, strict=True)
    ]


SMALL_U2 = written_finer(0.005)
"""The pore pressure of a dry sounding, 0.003 to 0.052 MPa."""


def _match(u2: list[float], other_u2: list[float]) -> str | None:
    one, other = a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "a.csv", None, 2)
    return soundings.match(
        one, other, Traces({1: _dry(u2), 2: _dry(other_u2)}), 0.05, 0.05
    )


def test_a_small_pore_pressure_rounded_otherwise_does_not_keep_copies_apart() -> None:
    """Rounded to 0.005 MPa: an RMS difference of 2.4 kPa, the pore pressure 27.5 kPa."""
    rounded = [round(round(u / 0.005) * 0.005, 3) for u in SMALL_U2]

    assert _match(SMALL_U2, rounded) == "near-identical"


def test_a_pore_pressure_in_another_unit_keeps_copies_apart() -> None:
    """Curation cannot tell which of the two is right: both stand."""
    assert _match(SMALL_U2, [1000 * u for u in SMALL_U2]) is None
    # A copy whose pore pressure is a ten-thousandth of a MPa, the other's 0.05.
    assert _match([0.0001] * len(DEPTHS), [0.05] * len(DEPTHS)) is None


def test_a_sleeve_friction_rounded_otherwise_does_not_keep_copies_apart() -> None:
    """One export rounds fs and u2 to 0.01 MPa: fs alone scored above the limit."""
    one, other = a_sheet(A, "a.xls", "Data", 1), a_sheet(A, "a.csv", None, 2)
    fine = [
        (d, 1.0 + d, fs, u)
        for d, fs, u in zip(
            DEPTHS, written_finer(0.01), written_finer(0.01)[::-1], strict=True
        )
    ]
    coarse = [(d, qc, round(fs, 2), round(u, 2)) for d, qc, fs, u in fine]

    assert (
        soundings.match(one, other, Traces({1: fine, 2: coarse}), 0.05, 0.05)
        == "near-identical"
    )


def test_a_pore_pressure_that_differs_by_more_than_rounding_keeps_copies_apart() -> (
    None
):
    """30 kPa apart throughout is no rounding: the copies stay two."""
    assert _match([0.06] * len(DEPTHS), [0.09] * len(DEPTHS)) is None


def test_the_sounding_that_stands_takes_the_values_of_its_cluster() -> None:
    """With the choice of values that curation uses."""
    state = State(
        a_picture(
            [a_record(A)],
            [
                a_sheet(A, "a.xls", "Data", 1),
                a_sheet(A, "a.xls", "Header", predrill_depth_m=1.2),
                a_sheet(A, "a.csv", None, 2, cone_area_ratio=0.8),
            ],
        )
    )

    soundings.consolidate(state, Traces({1: trace(DEEP), 2: trace(DEPTHS)}), SETTINGS)

    [stands] = state.sheets_of(A)
    assert stands.cpt_id == 1
    assert state.values_of(stands)["predrill_depth_m"] == 1.2
    assert state.values_of(stands)["cone_area_ratio"] == 0.8
    assert state.given[stands.key] == {
        "predrill_depth_m": (1.2, (A, "a.xls", "Header")),
        "cone_area_ratio": (0.8, (A, "a.csv", "")),
    }
