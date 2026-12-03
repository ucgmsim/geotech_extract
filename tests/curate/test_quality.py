"""A flat trace is rejected and a flat pore pressure is held empty."""

from pathlib import Path

import pytest

from geotech_extract.curate import quality
from geotech_extract.curate.state import State
from tests.curate.making import DEPTHS, Extracted, trace

SETTINGS = {
    "constant_columns": ["depth_m", "qc_mpa", "fs_mpa"],
    "emptied_if_constant": ["u2_mpa"],
    "min_non_null_rows": 3,
}


@pytest.fixture
def extracted(tmp_path: Path) -> Extracted:
    return Extracted(tmp_path)


def _flat_qc(depths: list[float]) -> list[tuple]:
    return [(depth, 0.0, 0.01 * (1 + depth), 0.1 * depth) for depth in depths]


def _applied(extracted: Extracted, settings: dict = SETTINGS) -> State:
    state = State(extracted.picture())
    quality.apply(state, extracted.connection, settings)
    return state


def test_a_trace_with_one_cone_resistance_throughout_is_rejected(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    flat = extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))
    good = extracted.sounding(record, "b.csv", None, trace(DEPTHS))

    state = _applied(extracted)

    assert not state.standing(("cpt", flat))
    assert state.standing(("cpt", good))
    rejected = state.rejected["cpt", flat]
    assert (rejected.record_id, rejected.reason) == (record, "constant column")
    assert rejected.detail == {"qc_mpa": 0.0, "readings": 40}
    assert state.rejected_records == {}


def test_two_readings_of_one_value_are_too_few_to_judge(extracted: Extracted) -> None:
    record = extracted.record(7)
    short = extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS[:2]))

    state = _applied(extracted)

    assert state.standing(("cpt", short))


def test_empty_values_are_not_a_constant(extracted: Extracted) -> None:
    """A sleeve friction that is empty throughout was not read: it is no fault."""
    record = extracted.record(7)
    without_fs = extracted.sounding(
        record,
        "a.csv",
        None,
        [(depth, 1 + depth, None, 0.1 * depth) for depth in DEPTHS],
    )

    state = _applied(extracted)

    assert state.standing(("cpt", without_fs))


def test_a_constant_pore_pressure_is_emptied_and_the_sounding_stands(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(record, "a.csv", None, trace(DEPTHS, u=0.0))

    state = _applied(extracted)

    assert state.standing(("cpt", cpt))
    assert state.emptied == {cpt: {"u2_mpa": (0.0, 40)}}


def test_a_rejected_sounding_has_no_column_to_empty(extracted: Extracted) -> None:
    record = extracted.record(7)
    extracted.sounding(
        record, "a.csv", None, [(depth, 0.0, 0.01 * depth, 0.0) for depth in DEPTHS]
    )

    state = _applied(extracted)

    assert state.emptied == {}
    assert len(state.rejected) == 1


def test_a_record_left_with_nothing_is_rejected(extracted: Extracted) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))
    extracted.sounding(record, "b.csv", None, _flat_qc(DEPTHS[:20]))
    other = extracted.record(8)
    extracted.sounding(other, "c.csv", None, trace(DEPTHS))

    state = _applied(extracted)

    assert state.rejected_records == {record: 2}
    assert [found.record_id for found in state.records_with("cpt")] == [other]


def test_a_record_left_with_a_profile_keeps_its_row(extracted: Extracted) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))
    extracted.profile(record, "s.xlsx", [(1.5, 180.0)])

    state = _applied(extracted)

    assert len(state.rejected) == 1
    assert state.rejected_records == {}


def test_a_record_left_with_a_dilatometer_test_keeps_its_row(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))
    test = extracted.dilatometer(
        record, "d.xlsx", [(0.2, 120.0, 310.0, None, 125.0, 270.0, None)]
    )

    state = _applied(extracted)

    assert len(state.rejected) == 1
    assert state.rejected_records == {}
    assert state.standing(("dilatometer", test))


def test_a_record_left_with_a_sheet_that_gives_a_value_keeps_its_row(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "a.xlsx", "Data", _flat_qc(DEPTHS))
    extracted.finding(record, "a.xlsx", "Header", "predrill depth", 1.2, "stated")

    state = _applied(extracted)

    assert len(state.rejected) == 1
    assert state.rejected_records == {}
    assert [sheet.source_sheet for sheet in state.sheets_of(record)] == ["Header"]


def test_the_readings_are_read_once_for_both_rules(extracted: Extracted) -> None:
    record = extracted.record(7)
    flat = extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))
    emptied = extracted.sounding(record, "b.csv", None, trace(DEPTHS, u=0.0))
    # A column of both lists: the sounding is rejected, and nothing is emptied.
    both = extracted.sounding(
        record, "c.csv", None, [(depth, 0.0, 0.01 * depth, 0.0) for depth in DEPTHS]
    )
    read: list[str] = []
    extracted.connection.set_trace_callback(read.append)

    state = _applied(extracted, {**SETTINGS, "constant_columns": ["qc_mpa", "u2_mpa"]})

    assert sum("cpt_reading" in statement for statement in read) == 1
    assert state.rejected["cpt", flat].detail == {"qc_mpa": 0.0, "readings": 40}
    assert state.rejected["cpt", both].detail == {
        "qc_mpa": 0.0,
        "u2_mpa": 0.0,
        "readings": 40,
    }
    assert state.rejected["cpt", emptied].detail == {"u2_mpa": 0.0, "readings": 40}
    assert state.emptied == {}


def test_the_columns_of_a_flat_sounding_keep_the_order_of_the_settings(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(
        record, "a.csv", None, [(depth, 0.0, 0.01, 0.0) for depth in DEPTHS]
    )

    state = _applied(
        extracted,
        {
            **SETTINGS,
            "constant_columns": ["fs_mpa", "qc_mpa", "fs_mpa"],
            "emptied_if_constant": ["u2_mpa", "fs_mpa"],
        },
    )

    assert list(state.rejected["cpt", cpt].detail) == ["fs_mpa", "qc_mpa", "readings"]
    assert state.emptied == {}


def test_settings_that_name_no_column_do_nothing(extracted: Extracted) -> None:
    record = extracted.record(7)
    flat = extracted.sounding(record, "a.csv", None, _flat_qc(DEPTHS))

    state = _applied(extracted, {"min_non_null_rows": 3})

    assert state.standing(("cpt", flat))


def test_a_column_the_readings_do_not_have_raises(extracted: Extracted) -> None:
    extracted.record(7)

    with pytest.raises(ValueError, match="rf_percent"):
        _applied(extracted, {**SETTINGS, "constant_columns": ["rf_percent"]})
