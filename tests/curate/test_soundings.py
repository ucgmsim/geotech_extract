"""The copies of a sounding within one record become one sounding."""

import math
from collections.abc import Sequence
from unittest.mock import patch

import pytest

from geotech_extract.cpt import supplemental
from geotech_extract.curate import soundings, ties, values
from geotech_extract.curate.picture import Sheet
from geotech_extract.curate.state import CPT, State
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


# A sheet of values goes to the sounding its name ties to, where it ties to
# exactly one sounding of its file; else to the first sounding of its file.


def _from(top: float, bottom: float) -> list[float]:
    """Depths every 0.1 m from ``top`` to ``bottom``."""
    return [
        round(top + 0.1 * step, 2) for step in range(round((bottom - top) / 0.1) + 1)
    ]


def _consolidated(sheets: list[Sheet], traces: dict[int, list[tuple]]) -> State:
    """Consolidate one record with the choice of values that curation uses."""
    state = State(a_picture([a_record(A)], sheets))
    soundings.consolidate(state, Traces(traces), SETTINGS)
    return state


def _held(state: State, cpt_id: int) -> dict[str, object]:
    """The values a standing sounding holds, those it holds none of left out."""
    [sheet] = [sheet for sheet in state.sheets_of(A) if sheet.cpt_id == cpt_id]
    return {
        column: value
        for column, value in state.values_of(sheet).items()
        if value is not None
    }


def test_each_push_takes_the_sheet_of_values_its_name_ties_to() -> None:
    """The second name begins with a space, so that its push is the first of the file;
    that push begins below its predrill depth."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "Test(CPT02)", 1),
            a_sheet(A, "a.xls", " Test (CPT02a)", 2),
            a_sheet(
                A, "a.xls", "General (CPT02)", measured_gwl_m=1.1,
                measured_gwl_kind="measured", predrill_depth_m=0.0,
            ),
            a_sheet(
                A, "a.xls", "General (CPT02a)", measured_gwl_m=1.1,
                measured_gwl_kind="measured", predrill_depth_m=5.2,
            ),
        ],
        {1: trace(DEPTHS), 2: trace(_from(5.3, 9.0))},
    )  # fmt: skip

    level = {"measured_gwl_m": 1.1, "measured_gwl_kind": "measured"}
    assert _held(state, 1) == {**level, "predrill_depth_m": 0.0}
    assert _held(state, 2) == {**level, "predrill_depth_m": 5.2}


def test_an_equal_name_is_taken_before_one_that_holds_it() -> None:
    """``402 Header`` ties to ``402 Data``, not also to ``402 B Data``, which sorts
    first; the lower push gets no level of the upper one's sheet."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "402 Data", 1),
            a_sheet(A, "a.xls", "402 B Data", 2),
            a_sheet(
                A, "a.xls", "402 Header", measured_gwl_m=0.7,
                measured_gwl_kind="measured", predrill_depth_m=1.5,
            ),
            a_sheet(
                A, "a.xls", "402 B Header", predrill_depth_m=7.5,
                termination_class="target depth", termination_as_written="Target",
            ),
        ],
        {1: trace(_from(1.6, 7.0)), 2: trace(_from(7.6, 12.0))},
    )  # fmt: skip

    assert _held(state, 1) == {
        "measured_gwl_m": 0.7,
        "measured_gwl_kind": "measured",
        "predrill_depth_m": 1.5,
    }
    assert _held(state, 2) == {
        "predrill_depth_m": 7.5,
        "termination_class": "target depth",
        "termination_as_written": "Target",
    }


def test_numbered_sheets_of_values_go_to_their_numbered_pushes() -> None:
    """``General`` ties to nothing and goes to the first push, ``Test``."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "Test", 1),
            a_sheet(A, "a.xls", "Test (2)", 2),
            a_sheet(A, "a.xls", "Test (3)", 3),
            a_sheet(A, "a.xls", "General", predrill_depth_m=4.0),
            a_sheet(A, "a.xls", "General (2)", predrill_depth_m=9.0),
            a_sheet(A, "a.xls", "General (3)", predrill_depth_m=13.0),
        ],
        {
            1: trace(_from(4.1, 8.0)),
            2: trace(_from(9.1, 12.0)),
            3: trace(_from(13.1, 16.0)),
        },
    )

    assert [_held(state, cpt_id) for cpt_id in (1, 2, 3)] == [
        {"predrill_depth_m": 4.0},
        {"predrill_depth_m": 9.0},
        {"predrill_depth_m": 13.0},
    ]


def test_the_first_push_keeps_only_what_the_sheet_of_no_label_states() -> None:
    """``CPT_Details (3A)`` is of ``CPT_03A``; ``CPT_Details`` names no push."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "CPT_03", 1),
            a_sheet(A, "a.xls", "CPT_03A", 2),
            a_sheet(A, "a.xls", "CPT_Details", cone_area_ratio=0.8),
            a_sheet(
                A, "a.xls", "CPT_Details (3A)", predrill_depth_m=3.6,
                assumed_gwl_m=4.92, assumed_gwl_kind="estimated",
            ),
        ],
        {1: trace(_from(0.1, 1.0)), 2: trace(_from(3.7, 8.0))},
    )  # fmt: skip

    assert _held(state, 1) == {"cone_area_ratio": 0.8}
    assert _held(state, 2) == {
        "predrill_depth_m": 3.6,
        "assumed_gwl_m": 4.92,
        "assumed_gwl_kind": "estimated",
    }


REASON = {"termination_class": "tip resistance", "termination_as_written": "Refusal"}
"""What a sheet of values of these tests states: a reason, with its words."""


def _stating_a_reason(name: str | None) -> Sheet:
    """A sheet of values of ``a.xls`` that states ``REASON``."""
    return a_sheet(
        A,
        "a.xls",
        name,
        termination_class="tip resistance",
        termination_as_written="Refusal",
    )


@pytest.mark.parametrize(
    ("traced", "of_values"),
    [
        # A generic name.
        (["CPTU001", "CPTU002"], "Bore Log"),
        (["CPTU001", "CPTU002"], "Header"),
        (["CPTU001", "CPTU002"], "General"),
        # In the next four, a sounding of another label comes first, so that a
        # tie to one of the others does not land on the first of the file.
        # Several soundings hold its name.
        (
            [
                "CPTU001",
                "HN22_0012 (B3_01)",
                "HN22_0012 (B3_03)",
                "HN22_0012 (B3_06)",
            ],
            "HN22_0012 Header",
        ),
        # A label of no sounding of the file.
        (
            [
                "CPTU001",
                "HN22_0008_01",
                "HN22_0008_02",
                "HN22_0008_03",
                "HN22_0008_04",
                "HN22_0008_05",
            ],
            "HN22_0007_01 Header",
        ),
        # A letter that no sounding has after the number.
        (["CPTU001", "CPTU002", "CPTU002B", "CPTU002D"], "Cone Zero 2C"),
        # Two soundings leave what its name leaves: not tied, though one other
        # leaves that and more.
        (["CPTU001", "CPTU002", "CPTU002 Final", "Data 2"], "CPTU002 Header"),
        # No name.
        (["CPT1", "CPT2"], None),
        # Excel's own name of a sheet: read as a label, it would tie to CPT2.
        (["CPT1", "CPT2"], "Sheet2"),
    ],
)
def test_a_sheet_of_values_that_ties_to_no_one_sounding_goes_to_the_first(
    traced: list[str], of_values: str | None
) -> None:
    state = _consolidated(
        [
            *(
                a_sheet(A, "a.xls", name, cpt_id)
                for cpt_id, name in enumerate(traced, start=1)
            ),
            _stating_a_reason(of_values),
        ],
        {cpt_id: trace(DEPTHS, float(cpt_id)) for cpt_id in range(1, len(traced) + 1)},
    )

    assert [_held(state, cpt_id) for cpt_id in range(1, len(traced) + 1)] == [
        REASON,
        *[{}] * (len(traced) - 1),
    ]


@pytest.mark.parametrize(("of_values", "tied"), [("A1 Header", 1), ("B1 Header", 2)])
def test_a_leading_letter_that_is_no_generic_word_is_part_of_the_label(
    of_values: str, tied: int
) -> None:
    """With the letters dropped, ``B1 Header`` would tie to both, and so to none."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "A1", 1),
            a_sheet(A, "a.xls", "B1", 2),
            _stating_a_reason(of_values),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0)},
    )

    assert _held(state, tied) == REASON
    assert _held(state, 3 - tied) == {}


def test_a_sheet_of_values_ties_to_the_one_sounding_whose_name_holds_its_own() -> None:
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT2 Final", 2),
            _stating_a_reason("CPT2 Header"),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0)},
    )

    assert (_held(state, 1), _held(state, 2)) == ({}, REASON)


def test_a_sheet_of_values_whose_name_two_soundings_hold_goes_to_the_first() -> None:
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT2 Final", 2),
            a_sheet(A, "a.xls", "CPT2 Corrected", 3),
            _stating_a_reason("CPT2 Header"),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0), 3: trace(DEPTHS, 3.0)},
    )

    assert [_held(state, cpt_id) for cpt_id in (1, 2, 3)] == [REASON, {}, {}]


def test_a_sheet_of_values_never_ties_to_a_sounding_of_another_file() -> None:
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT3", 2),
            _stating_a_reason("CPT2 Header"),
            a_sheet(A, "b.xls", "CPT2", 3),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0), 3: trace(DEPTHS, 3.0)},
    )

    assert [_held(state, cpt_id) for cpt_id in (1, 2, 3)] == [REASON, {}, {}]


def test_a_sheet_of_values_never_ties_to_a_sounding_of_another_record() -> None:
    """Two records with a file of one name: the clusters of the sheets of both."""
    sheets = [
        a_sheet(A, "a.xls", "CPT1", 1),
        _stating_a_reason("CPT2 Header"),
        a_sheet(A, "a.xls", "CPT3", 2),
        a_sheet(A + 1, "a.xls", "CPT2", 3),
    ]
    traces = Traces({1: trace(DEPTHS), 2: trace(DEPTHS, 2.0), 3: trace(DEPTHS, 3.0)})
    weighed_with = ties.weighed_with(
        State(a_picture([a_record(A), a_record(A + 1)], sheets))
    )

    found = soundings.clusters(sheets, traces, 0.05, 0.05, weighed_with)

    assert [[sheet.key for sheet in cluster] for cluster in found] == [
        [sheets[0].key, sheets[1].key],
        [sheets[2].key],
        [sheets[3].key],
    ]


def test_a_tied_sheet_of_values_goes_where_its_sounding_is_folded() -> None:
    """The workbook's CPT2 is folded into its text export, which has the pore pressure."""
    state = _consolidated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT2", 2),
            _stating_a_reason("CPT2 Header"),
            a_sheet(A, "CPT2.csv", None, 3),
        ],
        {1: trace(DEPTHS), 2: trace(DEPTHS, 2.0, u=None), 3: trace(DEPTHS, 2.0)},
    )

    assert state.folded["cpt", 2].into == 3
    assert (_held(state, 1), _held(state, 3)) == ({}, REASON)


# Where the quality filter rejects a sounding of the file, a sheet of values is
# still tied over every sounding of its file; one tied to a rejected sounding is
# weighed with no sounding that stands.


def _predrill_found(sheet: Sheet) -> dict[tuple, list[supplemental.Finding]]:
    """The findings of a sheet that states a predrill depth of 0 and one of 1.5 m."""
    return {
        sheet.key: [
            supplemental.Finding(
                supplemental.PREDRILL_DEPTH,
                value,
                "stated",
                "predrill",
                str(value),
                0,
                0,
            )
            for value in (0.0, 1.5)
        ]
    }


def _rejected_then_curated(
    sheets: list[Sheet],
    traces: dict[int, list[tuple]],
    rejected: int,
    header: Sheet,
) -> State:
    """Reject a sounding as the quality filter does, then, as a run does, choose the
    header's predrill depth again by a trace and consolidate the record."""
    state = State(a_picture([a_record(A)], sheets))
    state.reject((CPT, rejected), "constant column", {})
    readings = Traces(traces)
    values.predrill_by_the_trace(state, _predrill_found(header), readings.trace)
    soundings.consolidate(state, readings, SETTINGS)
    return state


def _a_header(name: str) -> Sheet:
    """A sheet of values that states a measured level and, as the reader chose
    without a trace, a predrill depth of 1.5 m (beside a 0)."""
    return a_sheet(
        A, "a.xls", name, measured_gwl_m=0.7, measured_gwl_kind="measured",
        predrill_depth_m=1.5,
    )  # fmt: skip


def test_a_sheet_of_values_tied_to_a_rejected_sounding_goes_to_no_standing_one() -> (
    None
):
    """``402 Data`` is rejected. ``402 Header`` ties to it, its name leaving the same;
    ``402 B Data``, whose name holds that and more, does not take it. Its predrill
    depth is judged by the trace of ``402 Data``, which reads firm ground from the
    surface (the two that stand begin at 1.6 m and would keep 1.5 m): both places
    that weigh the sheet take ``402 Data``, and no push that stands takes its values."""
    header = _a_header("402 Header")
    state = _rejected_then_curated(
        [
            a_sheet(A, "a.xls", "401 Data", 1),
            a_sheet(A, "a.xls", "402 B Data", 2),
            a_sheet(A, "a.xls", "402 Data", 3),
            header,
        ],
        {1: trace(_from(1.6, 4.0)), 2: trace(_from(1.6, 4.0), 2.0), 3: trace(DEPTHS)},
        3,
        header,
    )

    assert state.values_of(header)["predrill_depth_m"] == 0.0
    assert (_held(state, 1), _held(state, 2)) == ({}, {})
    assert header in state.sheets_of(A)


def test_a_sheet_of_values_tied_to_none_goes_to_the_first_sounding_that_stands() -> (
    None
):
    """``CPT1``, the first sounding of the file, is rejected; ``Header`` ties to none.
    ``CPT2`` takes its values, and its trace, which reads firm ground from the
    surface, judges the predrill depth: by the trace of ``CPT1``, which begins at
    1.6 m, 1.5 m would stand."""
    header = _a_header("Header")
    state = _rejected_then_curated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            a_sheet(A, "a.xls", "CPT2", 2),
            a_sheet(A, "a.xls", "CPT3", 3),
            header,
        ],
        {1: trace(_from(1.6, 4.0)), 2: trace(DEPTHS), 3: trace(_from(1.6, 4.0), 3.0)},
        1,
        header,
    )

    assert _held(state, 2) == {
        "measured_gwl_m": 0.7,
        "measured_gwl_kind": "measured",
        "predrill_depth_m": 0.0,
    }
    assert _held(state, 3) == {}


def test_a_sheet_of_values_of_a_file_whose_only_sounding_is_rejected() -> None:
    """Its predrill depth is judged by the trace of the rejected sounding, which reads
    firm ground from the surface, and the two soundings of another file that stand
    take none of its values."""
    header = _a_header("Header")
    state = _rejected_then_curated(
        [
            a_sheet(A, "a.xls", "CPT1", 1),
            header,
            a_sheet(A, "b.xls", "CPT2", 2),
            a_sheet(A, "b.xls", "CPT3", 3),
        ],
        {1: trace(DEPTHS), 2: trace(_from(1.6, 4.0)), 3: trace(_from(1.6, 4.0), 3.0)},
        1,
        header,
    )

    assert state.values_of(header)["predrill_depth_m"] == 0.0
    assert (_held(state, 2), _held(state, 3)) == ({}, {})
    assert header in state.sheets_of(A)


def test_sheets_of_values_tied_to_rejected_soundings_are_weighed_together() -> None:
    """``CPT1`` and ``CPT2`` are rejected; ``CPT1 Header`` and ``CPT2 Header`` tie to
    them. Each takes the path of the sheets of values of a file whose only sounding is
    rejected: the one cluster of the sheets of values of its file, no cluster of its
    own nor its sounding's. The two are weighed together: one is left, holding the
    level chosen, the report's row of the level names no sounding, and ``CPT3`` and
    ``CPT4``, which stand, take neither level."""
    first = a_sheet(
        A, "a.xls", "CPT1 Header", measured_gwl_m=0.7, measured_gwl_kind="measured"
    )
    second = a_sheet(
        A, "a.xls", "CPT2 Header", measured_gwl_m=0.9, measured_gwl_kind="measured"
    )
    state = State(
        a_picture(
            [a_record(A)],
            [
                a_sheet(A, "a.xls", "CPT1", 1),
                first,
                a_sheet(A, "a.xls", "CPT2", 2),
                second,
                a_sheet(A, "a.xls", "CPT3", 3),
                a_sheet(A, "a.xls", "CPT4", 4),
            ],
        )
    )
    for rejected in (1, 2):
        state.reject((CPT, rejected), "constant column", {})

    soundings.consolidate(
        state,
        Traces(
            {
                1: trace(DEPTHS),
                2: trace(DEPTHS, 2.0),
                3: trace(DEPTHS, 3.0),
                4: trace(DEPTHS, 4.0),
            }
        ),
        SETTINGS,
    )

    left = [sheet for sheet in state.sheets_of(A) if sheet.cpt_id is None]
    assert left == [first]
    assert state.values_of(first)["measured_gwl_m"] == 0.7
    assert (_held(state, 3), _held(state, 4)) == ({}, {})
    assert [
        (row["column"], row["values"], row["cpt_id"], row["kept"])
        for row in values.standing_rows(state, state.conflicts)
    ] == [("measured_gwl_m", "0.7; 0.9", None, 0.7)]
