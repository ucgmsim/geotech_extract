"""Choosing the values beside the trace among the reports of one sounding or record.

The choice is the reader's own (``geotech_extract.cpt.supplemental.choose``):
kind before kind, then the report that has the trace, then the value most
reports hold.
"""

import sqlite3
from typing import Any

from geotech_extract.dedup import supplemental_choice
from geotech_extract.dedup.supplemental_choice import Names, choose_among
from tests.dedup.conftest import (
    ASSUMED,
    ESTIMATED,
    MEASURED,
    STATED,
    SUPPLEMENTAL_LOOKUPS_SQL,
    TARGET_NOT_REACHED,
    TIP_RESISTANCE,
)

NAMES = Names(
    methods={1: "assumed", 3: "derived", 5: "estimated", 6: "measured", 7: "stated"},
    reasons={1: "refusal", 3: "tip resistance", 10: "target depth not reached"},
)


def _report(report_id: int, has_trace: bool = True, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(supplemental_choice.COLUMNS)
    return {**row, "_id": report_id, "has_cpt_data": int(has_trace), **values}


def test_a_measured_level_is_chosen_before_a_stated_one_with_its_method() -> None:
    reports = [
        _report(1, extracted_gwl_m=1.5, gwl_method_id=STATED),
        _report(2, has_trace=False, extracted_gwl_m=1.4, gwl_method_id=MEASURED),
    ]

    chosen = choose_among(reports, NAMES)["extracted_gwl_m"]

    assert chosen.values == {"extracted_gwl_m": 1.4, "gwl_method_id": MEASURED}
    assert (chosen.source_id, chosen.distinct) == (2, 2)
    assert chosen.candidates == [(1.5, 1), (1.4, 2)]


def test_an_assumed_level_is_never_chosen_as_the_groundwater_level() -> None:
    reports = [
        _report(1),
        _report(2, assumed_gwl_m=2.0, assumed_gwl_method_id=ASSUMED),
        _report(3, assumed_gwl_m=1.3, assumed_gwl_method_id=ESTIMATED),
    ]

    chosen = choose_among(reports, NAMES)

    assert "extracted_gwl_m" not in chosen
    # An estimate is taken before an assumed level, as the reader takes it.
    assert chosen["assumed_gwl_m"].values == {
        "assumed_gwl_m": 1.3,
        "assumed_gwl_method_id": ESTIMATED,
    }


def test_a_level_named_assumed_in_the_column_of_groundwater_levels_is_not_chosen() -> (
    None
):
    # No reader writes one there. Where one stands there all the same, it is
    # not taken for a stated level and carried on with its method.
    misplaced = [
        _report(1, extracted_gwl_m=1.3, gwl_method_id=ASSUMED),
        _report(2, extracted_gwl_m=2.0, gwl_method_id=ESTIMATED),
        _report(3),
    ]
    beside_a_stated_one = [*misplaced, _report(4, has_trace=False, extracted_gwl_m=1.8)]

    assert "extracted_gwl_m" not in choose_among(misplaced, NAMES)
    chosen = choose_among(beside_a_stated_one, NAMES)["extracted_gwl_m"]
    assert (chosen.source_id, chosen.distinct) == (4, 1)
    assert chosen.candidates == [(1.8, 4)]


def test_among_levels_of_one_kind_the_report_with_the_trace_is_taken() -> None:
    reports = [
        _report(1, has_trace=False, extracted_gwl_m=1.5, gwl_method_id=STATED),
        _report(2, has_trace=False, extracted_gwl_m=1.5, gwl_method_id=STATED),
        _report(3, extracted_gwl_m=1.8, gwl_method_id=STATED),
    ]

    assert (
        choose_among(reports, NAMES)["extracted_gwl_m"].values["extracted_gwl_m"] == 1.8
    )


def test_then_the_value_that_most_reports_hold_and_then_the_first() -> None:
    most = [_report(1, tip_net_area_ratio=0.75)] + [
        _report(report_id, tip_net_area_ratio=0.8) for report_id in (2, 3)
    ]
    tied = [_report(1, tip_net_area_ratio=0.8), _report(2, tip_net_area_ratio=0.92)]

    assert choose_among(most, NAMES)["tip_net_area_ratio"].source_id == 2
    first = choose_among(tied, NAMES)["tip_net_area_ratio"]
    assert (first.source_id, first.distinct) == (1, 2)


def test_a_predrill_that_is_not_zero_is_taken_before_a_zero() -> None:
    reports = [_report(1, predrill_depth_m=0.0), _report(2, predrill_depth_m=0.8)]

    assert choose_among(reports, NAMES)["predrill_depth_m"].values == {
        "predrill_depth_m": 0.8
    }


def test_a_reason_comes_with_its_words_and_a_target_not_reached_is_taken_last() -> None:
    reports = [
        _report(
            1,
            termination_reason_id=TARGET_NOT_REACHED,
            termination_reason_as_written="Target Depth: No",
        ),
        _report(
            2,
            has_trace=False,
            termination_reason_id=TIP_RESISTANCE,
            termination_reason_as_written="Tip refusal.",
        ),
    ]

    chosen = choose_among(reports, NAMES)["termination_reason_id"]

    assert chosen.values == {
        "termination_reason_id": TIP_RESISTANCE,
        "termination_reason_as_written": "Tip refusal.",
    }
    assert chosen.source_id == 2


def test_a_measured_level_of_zero_is_a_level_like_any_other() -> None:
    reports = [
        _report(1, extracted_gwl_m=0.0, gwl_method_id=MEASURED),
        _report(2, extracted_gwl_m=5.2, gwl_method_id=STATED),
    ]

    assert (
        choose_among(reports, NAMES)["extracted_gwl_m"].values["extracted_gwl_m"] == 0.0
    )


def test_reports_that_hold_nothing_give_no_choice() -> None:
    assert choose_among([_report(1), _report(2)], NAMES) == {}


def test_the_names_are_read_from_the_lookup_tables_of_the_database() -> None:
    conn = sqlite3.connect(":memory:")
    assert supplemental_choice.names_in(conn) == Names({}, {})

    conn.executescript(SUPPLEMENTAL_LOOKUPS_SQL)

    names = supplemental_choice.names_in(conn)
    assert names.methods[MEASURED] == "measured"
    assert names.reasons[TARGET_NOT_REACHED] == "target depth not reached"


def test_a_level_without_a_known_method_is_a_stated_one() -> None:
    # The level stands without a method, or with one the database does not
    # name.
    reports = [
        _report(1, has_trace=False, extracted_gwl_m=1.5),
        _report(2, extracted_gwl_m=1.8, gwl_method_id=99),
    ]

    chosen = choose_among(reports, Names({}, {}))["extracted_gwl_m"]

    assert chosen.values == {"extracted_gwl_m": 1.8, "gwl_method_id": 99}
