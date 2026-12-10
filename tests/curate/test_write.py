"""The curated database is written from the as-extracted rows and the decisions."""

import ast
import hashlib
import json
import re
import sqlite3
from pathlib import Path

import pytest

from geotech_extract.curate import write
from geotech_extract.curate.boreholes import Parts
from geotech_extract.curate.picture import TRACE_COLUMNS
from geotech_extract.curate.state import Merged, State
from geotech_extract.db import schema, shape
from tests.curate.making import BUILD, DEPTHS, Extracted, trace

RUN = {
    "started_at": "2026-11-27T01:02:03Z",
    "finished_at": "2026-11-27T01:12:03Z",
    "package_version": "0.9.0",
    "git_commit": "abc1234",
    "settings": '{"fuzzy_pass":{}}',
}


class Case:
    """An as-extracted database, the state of its curation, and the result."""

    def __init__(self, folder: Path) -> None:
        self.extracted = Extracted(folder)
        self.database = folder / "curated.db"
        self.without_parts = False
        self._state: State | None = None

    @property
    def state(self) -> State:
        if self._state is None:
            self._state = State(self.extracted.picture())
        return self._state

    def write(self) -> dict[str, int]:
        state = self.state
        for record in state.picture.records.values():
            for hole in state.holes_of(record.record_id):
                if self.without_parts:
                    continue
                number = hole.borehole_id
                state.parts.setdefault(
                    number,
                    Parts(
                        tests_from=number if hole.tests else None,
                        layers_from=number if hole.layers else None,
                        density_from=number if hole.density_layers else None,
                        level_from=None if hole.measured_gwl_m is None else number,
                        efficiency_from=(
                            None if hole.hammer_efficiency_percent is None else number
                        ),
                        diameter_from=None,
                        casing_from=None,
                    ),
                )
        self.extracted.connection.commit()
        return write.write(self.database, self.extracted.path, state, RUN)

    def query(self, sql: str) -> list[tuple]:
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()


@pytest.fixture
def case(tmp_path: Path) -> Case:
    return Case(tmp_path)


def test_a_standing_sounding_is_copied_with_its_readings(case: Case) -> None:
    record = case.extracted.record(7)
    cpt = case.extracted.sounding(
        record, "a.xlsx", "Data", trace(DEPTHS), predrill_depth_m=1.2
    )

    counts = case.write()

    assert case.query(
        "select cpt_id, record_id, source_sheet, predrill_depth_m from cpt"
    ) == [(cpt, record, "Data", 1.2)]
    assert case.query(
        "select count(*), min(depth_m), max(u2_mpa) from cpt_reading"
    ) == [(40, 0.1, pytest.approx(0.4))]
    assert case.query("select cpt_id, qc_header_as_written from cpt_trace_source") == [
        (cpt, "qc")
    ]
    assert case.query("select role, build_id from build_info") == [("curated", "b1")]
    assert case.query(
        "select started_at, finished_at, package_version, git_commit, settings"
        " from curation_run"
    ) == [tuple(RUN.values())]
    assert (counts["record"], counts["cpt"], counts["cpt_reading"]) == (1, 1, 40)


def test_a_folded_sounding_has_no_row_and_resolves_through_merged_test(
    case: Case,
) -> None:
    record = case.extracted.record(7)
    stands = case.extracted.sounding(record, "a.xlsx", "Data", trace(DEPTHS))
    copy = case.extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    case.state.fold(
        ("cpt", copy), stands, "same sounding in one record", {"match": "identical"}
    )

    case.write()

    assert case.query("select cpt_id from cpt") == [(stands,)]
    assert case.query("select distinct cpt_id from cpt_reading") == [(stands,)]
    assert case.query("select * from merged_test") == [
        ("cpt", copy, stands, "same sounding in one record", '{"match":"identical"}')
    ]


def test_a_rejected_sounding_has_no_row_and_its_reason(case: Case) -> None:
    record = case.extracted.record(7)
    flat = case.extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    case.extracted.sounding(record, "b.csv", None, trace(DEPTHS, 2.0))
    case.state.reject(("cpt", flat), "constant column", {"readings": 40, "qc_mpa": 0.0})

    case.write()

    assert case.query("select count(*) from cpt") == [(1,)]
    assert case.query("select * from rejected_test") == [
        ("cpt", flat, record, "constant column", '{"qc_mpa":0.0,"readings":40}')
    ]


def test_an_emptied_pore_pressure_is_empty_and_recorded(case: Case) -> None:
    record = case.extracted.record(7)
    cpt = case.extracted.sounding(record, "a.csv", None, trace(DEPTHS, u=0.0))
    other = case.extracted.sounding(record, "b.csv", None, trace(DEPTHS, 2.0))
    case.state.emptied[cpt] = {"u2_mpa": (0.0, 40)}

    case.write()

    assert case.query(
        f"select count(u2_mpa), count(qc_mpa) from cpt_reading where cpt_id = {cpt}"
    ) == [(0, 40)]
    assert case.query(
        f"select count(u2_mpa) from cpt_reading where cpt_id = {other}"
    ) == [(40,)]
    assert case.query("select * from emptied_channel") == [
        (cpt, "pore pressure", 0.0, 40)
    ]


def test_a_merged_record_keeps_its_row_and_points_at_the_survivor(case: Case) -> None:
    stands = case.extracted.record(7)
    merged = case.extracted.record(8)
    one = case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    copy = case.extracted.sounding(merged, "CPT_8.csv", None, trace(DEPTHS))
    deeper = case.extracted.sounding(merged, "CPT_8_deep.csv", None, trace(DEPTHS, 2.0))
    profile = case.extracted.profile(merged, "s.xlsx", [(1.5, 180.0)])
    case.state.fold(("cpt", copy), one, "same test in a merged record", {})
    case.state.merge(merged, stands, "identical readings", {"fingerprint": "ab"})

    case.write()

    assert case.query(
        "select record_id, merged_into_record_id from record order by 1"
    ) == [(stands, None), (merged, stands)]
    assert case.query("select * from merged_record") == [
        (merged, stands, "identical readings", 0.0, '{"fingerprint":"ab"}')
    ]
    assert case.query("select cpt_id, record_id from cpt order by 1") == [
        (one, stands),
        (deeper, stands),
    ]
    assert case.query(
        "select velocity_profile_id, record_id from velocity_profile"
    ) == [(profile, stands)]
    assert case.query(
        "select merged_test_id, into_test_id, evidence from merged_test"
    ) == [(copy, one, None)]


def test_a_rejected_record_has_no_row(case: Case) -> None:
    gone = case.extracted.record(7)
    case.extracted.record(8)
    flat = case.extracted.sounding(gone, "a.csv", None, trace(DEPTHS))
    case.extracted.finding(gone, "a.csv", None, "groundwater level", None, "not given")
    case.state.reject(("cpt", flat), "constant column", {})
    case.state.reject_record(gone, 1)

    case.write()

    assert case.query("select source_record_id from record") == [("8",)]
    assert case.query("select * from rejected_record") == [
        (gone, "every test rejected", 1)
    ]
    assert case.query("select count(*) from finding") == [(0,)]


def test_a_borehole_keeps_the_numbers_of_the_layers_of_the_reading_it_takes_them_from(
    case: Case,
) -> None:
    # The loader numbers each table of a reading by depth; curation copies the
    # rows with their numbers, so each table of the borehole stays in order of
    # depth. Two terms of one stretch are two rows.
    record = case.extracted.record(8, source_type="RC")
    ags = case.extracted.borehole(
        record, "AGS",
        layers=[(0.0, 1.0, ["silt"]), (1.0, 2.5, ["sand"]), (2.5, None, ["gravel"])],
        density=[(0.0, 1.0, "soft"), (1.0, 2.5, "loose"), (1.0, 2.5, "dense")],
    )  # fmt: skip
    case.state.parts[ags] = Parts(
        tests_from=None, layers_from=ags, density_from=ags, level_from=None,
        efficiency_from=None, diameter_from=None, casing_from=None,
    )  # fmt: skip

    case.write()

    assert case.query(
        "select layer_number, top_depth_m, soil_type from soil_layer"
        " join soil_layer_type using (borehole_id, layer_number) order by 1"
    ) == [(1, 0.0, "silt"), (2, 1.0, "sand"), (3, 2.5, "gravel")]
    assert case.query(
        "select layer_number, top_depth_m, density_term from density_layer order by 1"
    ) == [(1, 0.0, "soft"), (2, 1.0, "loose"), (3, 1.0, "dense")]


def test_a_borehole_takes_each_part_from_the_reading_that_has_it(case: Case) -> None:
    record = case.extracted.record(8, source_type="RC")
    ags = case.extracted.borehole(
        record, "AGS", layers=[(0.0, 1.5, ["sand"])], density=[(0.0, 1.5, "dense")],
        level=2.3,
    )  # fmt: skip
    pdf = case.extracted.borehole(
        record, "PDF", tests=[(1.5, "12"), (3.0, "50")],
        layers=[(0.0, 2.0, ["sand", "silt"])], efficiency=72.0,
    )  # fmt: skip
    case.state.fold(("borehole", pdf), ags, "AGS and PDF of one borehole", {})
    case.state.parts[ags] = Parts(
        tests_from=pdf, layers_from=ags, density_from=ags, level_from=ags,
        efficiency_from=pdf, diameter_from=None, casing_from=None,
    )  # fmt: skip

    case.write()

    assert case.query(
        "select borehole_id, source_file, source_file_kind, spt_source_file,"
        " soil_source_file, hammer_efficiency_percent, measured_gwl_m from borehole"
    ) == [
        (ags, f"Borehole_{record}.ags", "AGS", f"Borehole_{record}.pdf",
         f"Borehole_{record}.ags", 72.0, 2.3)
    ]  # fmt: skip
    assert case.query(
        "select borehole_id, depth_m, n_value from spt_test order by 2"
    ) == [
        (ags, 1.5, 12),
        (ags, 3.0, 50),
    ]
    assert case.query("select borehole_id, bottom_depth_m from soil_layer") == [
        (ags, 1.5)
    ]
    assert case.query("select borehole_id, soil_type from soil_layer_type") == [
        (ags, "sand")
    ]
    assert case.query("select borehole_id, density_term from density_layer") == [
        (ags, "dense")
    ]
    assert case.query("select merged_test_id, into_test_id, rule from merged_test") == [
        (pdf, ags, "AGS and PDF of one borehole")
    ]


def test_a_value_taken_from_another_sheet_is_on_the_row_and_linked_to_its_finding(
    case: Case,
) -> None:
    record = case.extracted.record(7)
    stands = case.extracted.sounding(
        record, "a.xlsx", "Data", trace(DEPTHS), predrill_depth_m=1.2
    )
    copy = case.extracted.sounding(
        record, "a.csv", None, trace(DEPTHS),
        measured_gwl_m=1.7, measured_gwl_kind="measured",
    )  # fmt: skip
    own = case.extracted.finding(
        record, "a.xlsx", "Data", "predrill depth", 1.2, "stated"
    )
    case.extracted.finding(record, "a.csv", None, "groundwater level", 1.9, "derived")
    gave = case.extracted.finding(
        record, "a.csv", None, "groundwater level", 1.7, "measured"
    )
    header = case.extracted.finding(
        record, "a.xlsx", "Header", "collapse depth", 3.5, "stated"
    )
    state = case.state
    [sounding] = [sheet for sheet in state.picture.sheets if sheet.cpt_id == stands]
    state.give(
        sounding,
        {"measured_gwl_m": 1.7, "measured_gwl_kind": "measured"},
        (record, "a.csv", ""),
    )
    state.give(sounding, {"collapse_depth_m": 3.5}, (record, "a.xlsx", "Header"))
    state.fold(("cpt", copy), stands, "same sounding in one record", {})

    case.write()

    assert case.query(
        "select measured_gwl_m, measured_gwl_kind, collapse_depth_m, predrill_depth_m"
        " from cpt"
    ) == [(1.7, "measured", 3.5, 1.2)]
    assert case.query(
        "select test_kind, test_id, finding_id, quantity from value_source order by 3"
    ) == [
        ("cpt", stands, own, "predrill depth"),
        ("cpt", stands, gave, "groundwater level"),
        ("cpt", stands, header, "collapse depth"),
    ]
    # Every finding is kept, chosen or not.
    assert case.query("select count(*) from finding") == [(4,)]


def test_the_findings_of_a_merged_record_stay_under_the_record_they_were_read_under(
    case: Case,
) -> None:
    """A finding says where it was read; what it gave is found through its link."""
    stands = case.extracted.record(7)
    merged = case.extracted.record(8)
    one = case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    copy = case.extracted.sounding(
        merged, "CPT_8.csv", None, trace(DEPTHS), predrill_depth_m=1.2
    )
    finding = case.extracted.finding(
        merged, "CPT_8.csv", None, "predrill depth", 1.2, "stated"
    )
    state = case.state
    state.give(
        state.sounding(one), {"predrill_depth_m": 1.2}, (merged, "CPT_8.csv", "")
    )
    state.fold(("cpt", copy), one, "same test in a merged record", {})
    state.merge(merged, stands, "identical readings", {})

    case.write()

    assert case.query("select finding_id, record_id, source_file from finding") == [
        (finding, merged, "CPT_8.csv")
    ]
    assert case.query("select test_id, finding_id from value_source") == [
        (one, finding)
    ]
    assert case.query("select predrill_depth_m from cpt") == [(1.2,)]


def test_a_value_that_was_given_and_has_no_finding_is_refused(case: Case) -> None:
    """A sounding cannot hold a value from a sheet that no finding of gives it."""
    record = case.extracted.record(7)
    stands = case.extracted.sounding(record, "a.xlsx", "Data", trace(DEPTHS))
    state = case.state
    state.give(
        state.sounding(stands), {"collapse_depth_m": 3.5}, (record, "a.xlsx", "Header")
    )

    with pytest.raises(write.CurationError, match="no finding"):
        case.write()

    assert not case.database.exists()


def test_a_standing_borehole_without_its_parts_is_refused(case: Case) -> None:
    record = case.extracted.record(8, source_type="RC")
    case.extracted.borehole(record, "AGS", tests=[(1.5, "12")])
    case.without_parts = True

    with pytest.raises(write.CurationError, match="no parts"):
        case.write()


def test_a_borehole_takes_its_level_and_its_diameters_each_from_its_reading(
    case: Case,
) -> None:
    record = case.extracted.record(8, source_type="RC")
    ags = case.extracted.borehole(record, "AGS", tests=[(1.5, "12")])
    other = case.extracted.borehole(record, "PDF", tests=[(1.5, "12")], level=1.2)
    case.extracted.connection.execute(
        "update borehole set borehole_diameter_mm = 96.0 where borehole_id = ?",
        (other,),
    )
    case.extracted.connection.execute(
        "update borehole set casing_diameter_mm = 114.0 where borehole_id = ?", (ags,)
    )
    case.state.fold(("borehole", other), ags, "AGS and PDF of one borehole", {})
    case.state.parts[ags] = Parts(
        tests_from=ags, layers_from=None, density_from=None, level_from=other,
        efficiency_from=None, diameter_from=other, casing_from=ags,
    )  # fmt: skip

    case.write()

    assert case.query(
        "select measured_gwl_m, borehole_diameter_mm, casing_diameter_mm from borehole"
    ) == [(1.2, 96.0, 114.0)]


def test_a_test_left_under_a_merged_record_is_refused(case: Case) -> None:
    """Every test is under a record that stands."""
    stands = case.extracted.record(7)
    merged = case.extracted.record(8)
    case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    case.extracted.sounding(merged, "CPT_8.csv", None, trace(DEPTHS, 2.0))
    state = case.state
    # A merge that did not take the tests with it.
    state.merged[merged] = Merged(stands, "identical readings", 0.0, {})

    with pytest.raises(write.CurationError, match="resolve"):
        case.write()


def test_the_links_of_a_borehole_follow_the_readings_its_parts_are_from(
    case: Case,
) -> None:
    record = case.extracted.record(8, source_type="RC")
    ags = case.extracted.borehole(record, "AGS", tests=[(1.5, "12")], level=2.3)
    pdf = case.extracted.borehole(record, "PDF", tests=[(1.5, "12")], efficiency=72.0)
    level = case.extracted.finding(
        record,
        "b.ags",
        None,
        "groundwater level",
        2.3,
        "measured",
        test_kind="borehole",
    )
    efficiency = case.extracted.finding(
        record, "b.pdf", None, "hammer efficiency", 72.0, "stated", test_kind="borehole"
    )
    case.extracted.connection.executemany(
        "insert into value_source (test_kind, test_id, finding_id, quantity)"
        " values ('borehole', ?, ?, ?)",
        [(ags, level, "groundwater level"), (pdf, efficiency, "hammer efficiency")],
    )
    case.state.fold(("borehole", pdf), ags, "AGS and PDF of one borehole", {})
    case.state.parts[ags] = Parts(
        tests_from=ags, layers_from=None, density_from=None, level_from=ags,
        efficiency_from=pdf, diameter_from=None, casing_from=None,
    )  # fmt: skip

    case.write()

    assert case.query(
        "select test_id, finding_id, quantity from value_source order by 2"
    ) == [
        (ags, level, "groundwater level"),
        (ags, efficiency, "hammer efficiency"),
    ]


def test_the_registry_and_the_retired_ids_are_copied(case: Case) -> None:
    record = case.extracted.record(7)
    case.extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    case.extracted.connection.execute(
        "insert into retired_id (kind, id, record_id, was, last_build_id, reason)"
        " values ('cpt', 20000009, ?, 'nzgd 7: old.csv', 'b0', 'reading not in this build')",
        (record,),
    )
    case.extracted.connection.execute(
        "insert into id_registry (kind, id, source, source_record_id, reading_key,"
        " first_build_id, last_build_id) values ('cpt', 20000009, 'nzgd', '7', '[]',"
        " 'b0', 'b0')"
    )

    case.write()

    assert case.query("select kind, id from retired_id") == [("cpt", 20_000_009)]
    assert case.query("select kind, id from id_registry") == [("cpt", 20_000_009)]


def test_a_state_that_leaves_an_id_unresolved_is_refused_and_the_old_database_stays(
    case: Case,
) -> None:
    record = case.extracted.record(7)
    stands = case.extracted.sounding(record, "a.xlsx", "Data", trace(DEPTHS))
    case.write()
    before = case.database.read_bytes()
    # A sounding that neither stands nor has a decision: its id would not resolve.
    case.state._let_go(("cpt", stands))

    with pytest.raises(write.CurationError, match="resolve"):
        case.write()

    assert case.database.read_bytes() == before
    assert [path.name for path in case.database.parent.glob("curated*")] == [
        "curated.db"
    ]


def test_as_extracted_is_not_changed_and_no_column_holds_another_type(
    case: Case,
) -> None:
    record = case.extracted.record(7)
    case.extracted.sounding(record, "a.xlsx", "Data", trace(DEPTHS))
    case.extracted.connection.commit()
    before = hashlib.sha256(case.extracted.path.read_bytes()).hexdigest()

    case.write()

    assert hashlib.sha256(case.extracted.path.read_bytes()).hexdigest() == before
    connection = sqlite3.connect(case.database)
    assert schema.type_faults(connection) == []
    assert connection.execute("pragma foreign_key_check").fetchall() == []
    assert connection.execute("pragma database_list").fetchall()[0][1] == "main"
    connection.close()


def test_the_evidence_is_json_with_sorted_keys(case: Case) -> None:
    stands = case.extracted.record(7)
    merged = case.extracted.record(8)
    one = case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    copy = case.extracted.sounding(merged, "CPT_8.csv", None, trace(DEPTHS, 1.001))
    likeness = {"trace_score": 0.001, "spatial_m": 3.5, "name_sim": None}
    case.state.fold(("cpt", copy), one, "same test in a merged record", likeness)
    case.state.merge(merged, stands, "near-identical readings", likeness)

    case.write()

    [(evidence,)] = case.query("select evidence from merged_record")
    assert evidence == '{"name_sim":null,"spatial_m":3.5,"trace_score":0.001}'
    assert json.loads(evidence) == likeness


# A reading of a dilatometer test is (depth, A, B, C, p0, p1, p2).
DILATOMETER_READINGS = [
    (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
    (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
]


def _whole(database: Path, table: str, key: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(f"select * from {table} order by {key}").fetchall()
    finally:
        connection.close()


def test_a_standing_dilatometer_test_is_copied_with_its_readings_and_its_links(
    case: Case,
) -> None:
    record = case.extracted.record(7, "SDMT-01", source_type="DMT")
    test = case.extracted.dilatometer(
        record,
        "SDMT_7_Raw01.xlsx",
        DILATOMETER_READINGS,
        "DMT Data",
        "SDMT-01",
        "1",
        membrane_calibration_a_kpa=15.0,
        membrane_calibration_b_kpa=40.0,
        test_comment="Natural Soil",
        reader_marks="p1 of 0 in 1 reading: left empty",
        assumed_gwl_m=3.0,
        assumed_gwl_kind="assumed",
        predrill_depth_m=1.5,
    )
    level = case.extracted.finding(
        record, "SDMT_7_Raw01.xlsx", "DMT Setup", "groundwater level", 3.0, "assumed",
        test_kind="dilatometer",
    )  # fmt: skip
    predrill = case.extracted.finding(
        record, "SDMT_7_Raw01.xlsx", "DMT Setup", "predrill depth", 1.5, "stated",
        test_kind="dilatometer",
    )  # fmt: skip
    # A finding that no test took: a row with no link.
    case.extracted.finding(
        record, "SDMT_7_Raw01.xlsx", "Other", "groundwater level", 0.2, "assumed",
        test_kind="dilatometer",
    )  # fmt: skip
    case.extracted.link("dilatometer", test, level)
    case.extracted.link("dilatometer", test, predrill)

    counts = case.write()

    # Every column of the test and of its readings is as it was read.
    assert _whole(case.database, "dilatometer", "1") == _whole(
        case.extracted.path, "dilatometer", "1"
    )
    assert _whole(case.database, "dilatometer_reading", "1, 2") == _whole(
        case.extracted.path, "dilatometer_reading", "1, 2"
    )
    assert case.query(
        "select dilatometer_id, record_id, assumed_gwl_m, predrill_depth_m,"
        " test_comment, reader_marks from dilatometer"
    ) == [(test, record, 3.0, 1.5, "Natural Soil", "p1 of 0 in 1 reading: left empty")]
    assert case.query(
        "select test_kind, test_id, finding_id, quantity from value_source order by 3"
    ) == [
        ("dilatometer", test, level, "groundwater level"),
        ("dilatometer", test, predrill, "predrill depth"),
    ]
    assert case.query("select count(*) from finding") == [(3,)]
    assert (counts["dilatometer"], counts["dilatometer_reading"]) == (1, 2)


def test_a_folded_dilatometer_test_has_no_row_and_resolves_through_merged_test(
    case: Case,
) -> None:
    record = case.extracted.record(7, "SDMT-01", source_type="DMT")
    stands = case.extracted.dilatometer(record, "a.xlsx", DILATOMETER_READINGS)
    copy = case.extracted.dilatometer(
        record, "b.xlsx", DILATOMETER_READINGS, predrill_depth_m=1.5
    )
    finding = case.extracted.finding(
        record, "b.xlsx", "DMT Setup", "predrill depth", 1.5, "stated",
        test_kind="dilatometer",
    )  # fmt: skip
    case.extracted.link("dilatometer", copy, finding)
    case.state.fold(
        ("dilatometer", copy), stands, "same dilatometer test in one record", {}
    )

    case.write()

    assert case.query("select dilatometer_id from dilatometer") == [(stands,)]
    assert case.query("select distinct dilatometer_id from dilatometer_reading") == [
        (stands,)
    ]
    assert case.query("select * from merged_test") == [
        ("dilatometer", copy, stands, "same dilatometer test in one record", None)
    ]
    # What the copy's file states stays a finding; no test holds its value.
    assert case.query("select finding_id from finding") == [(finding,)]
    assert case.query("select count(*) from value_source") == [(0,)]


def test_a_dilatometer_test_of_a_merged_record_is_under_the_survivor(
    case: Case,
) -> None:
    stands = case.extracted.record(7)
    merged = case.extracted.record(8, "SDMT-01", source_type="DMT")
    one = case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    copy = case.extracted.sounding(merged, "CPT_8.csv", None, trace(DEPTHS))
    test = case.extracted.dilatometer(
        merged, "SDMT_8_Raw01.xlsx", DILATOMETER_READINGS, predrill_depth_m=1.5
    )
    finding = case.extracted.finding(
        merged, "SDMT_8_Raw01.xlsx", "DMT Setup", "predrill depth", 1.5, "stated",
        test_kind="dilatometer",
    )  # fmt: skip
    case.extracted.link("dilatometer", test, finding)
    state = case.state
    state.fold(("cpt", copy), one, "same test in a merged record", {})
    state.merge(merged, stands, "identical readings", {})

    case.write()

    assert case.query("select dilatometer_id, record_id from dilatometer") == [
        (test, stands)
    ]
    # The finding says where it was read; its link says what it gave.
    assert case.query("select finding_id, record_id from finding") == [
        (finding, merged)
    ]
    assert case.query("select test_kind, test_id, finding_id from value_source") == [
        ("dilatometer", test, finding)
    ]


def test_a_dilatometer_test_left_under_a_merged_record_is_refused(case: Case) -> None:
    stands = case.extracted.record(7)
    merged = case.extracted.record(8, source_type="DMT")
    case.extracted.sounding(stands, "CPT_7.csv", None, trace(DEPTHS))
    case.extracted.dilatometer(merged, "d.xlsx", DILATOMETER_READINGS)
    # A merge that did not take the test with it.
    case.state.merged[merged] = Merged(stands, "identical readings", 0.0, {})

    with pytest.raises(write.CurationError, match="dilatometer under a merged record"):
        case.write()


def test_a_dilatometer_test_without_a_decision_is_refused(case: Case) -> None:
    record = case.extracted.record(7, source_type="DMT")
    case.extracted.dilatometer(record, "a.xlsx", DILATOMETER_READINGS)
    lost = case.extracted.dilatometer(record, "b.xlsx", DILATOMETER_READINGS[:1])
    # A test that neither stands nor has a decision: its id would not resolve.
    case.state._let_go(("dilatometer", lost))

    with pytest.raises(write.CurationError, match=rf"'dilatometer', {lost}, 0"):
        case.write()


def test_what_a_velocity_profile_says_of_its_file_is_copied(case: Case) -> None:
    record = case.extracted.record(7, "SDMT-01", source_type="DMT")
    case.extracted.profile(record, "s.xlsx", [(1.5, 180.0), (2.5, 210.0)])
    case.extracted.profile(
        record,
        "SDMT_7_AGS01.ags",
        [(1.0, 150.0), (2.0, 160.0)],
        "DMTT",
        source_kind="AGS file",
        location="SDMT-01, test 1",
    )

    case.write()

    assert case.query(
        "select source_file, source_sheet, source_kind, source_location"
        " from velocity_profile order by velocity_profile_id"
    ) == [
        ("s.xlsx", "S", "file of the investigation", None),
        ("SDMT_7_AGS01.ags", "DMTT", "AGS file", "SDMT-01, test 1"),
    ]


_READINGS_OF = {
    "velocity_profile": "velocity_reading",
    "dilatometer": "dilatometer_reading",
}


@pytest.mark.parametrize("kind", list(_READINGS_OF))
def test_the_standing_tests_of_a_kind_are_copied_under_their_record_now(
    case: Case, kind: str
) -> None:
    stands, merged = case.extracted.record(7), case.extracted.record(8)
    made = (
        case.extracted.profile
        if kind == "velocity_profile"
        else case.extracted.dilatometer
    )
    reading = (
        [(1.5, 180.0), (2.5, 210.0)]
        if kind == "velocity_profile"
        else [(0.2, 120.0, 310.0, None, 125.0, 270.0, None)]
    )
    own = made(stands, "a.xlsx", reading)
    folded = made(stands, "b.xlsx", reading)
    moved = made(merged, "c.xlsx", reading)
    state = case.state
    state.fold((kind, folded), own, "same test in a merged record", {})
    state.merge(merged, stands, "identical readings", {})
    tests = (
        state.picture.profiles
        if kind == "velocity_profile"
        else state.picture.dilatometers
    )
    case.extracted.connection.commit()
    schema.create(case.database, shape.CURATED, BUILD)
    connection = sqlite3.connect(case.database)
    connection.execute("ATTACH DATABASE ? AS source", (str(case.extracted.path),))

    write._copy_standing(connection, state, kind, tests, _READINGS_OF[kind])

    key = shape.kind_of_test(kind).id_column
    assert connection.execute(
        f"select {key}, record_id from main.{kind} order by 1"
    ).fetchall() == [(own, stands), (moved, stands)]
    assert connection.execute(
        f"select {key}, count(*) from main.{_READINGS_OF[kind]} group by 1 order by 1"
    ).fetchall() == [(own, len(reading)), (moved, len(reading))]
    # The ids that stand are left for what is copied after (the links).
    assert connection.execute(
        f"select * from temp.standing_{kind} order by 1"
    ).fetchall() == [(own, stands), (moved, stands)]
    connection.close()


def _named_one_by_one() -> dict[str, list[tuple[str, ...]]]:
    """Find the tables that curate/write.py writes by names of its own.

    Returns
    -------
    dict[str, list[tuple[str, ...]]]
        For each table that a statement ``INSERT INTO <table> (<names>)`` of
        the module names, the names of each such statement. A statement
        whose names are made from a list (an f-string) is not among them.
    """
    tree = ast.parse(Path(write.__file__).read_text(encoding="utf-8"))
    named: dict[str, list[tuple[str, ...]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for table, names in re.findall(
                r"INSERT INTO (\w+) \(([^(){}]*)\)", node.value
            ):
                named.setdefault(table, []).append(
                    tuple(name.strip() for name in names.split(","))
                )
    return named


_LEFT_OUT_ON_PURPOSE: dict[str, tuple[str, ...]] = {}
"""The columns of a table of the shape that curate/write.py leaves out of its
own names on purpose, with the reason beside each. There are none: a column
added here needs its reason."""


def test_a_table_written_by_names_of_its_own_has_every_column_of_the_shape() -> None:
    """A column added to such a table of the shape, and not to these names,
    would stay empty in curated.db, and nothing would say so.

    The readings of a sounding are copied by ``picture.TRACE_COLUMNS``; the
    boreholes, the links of the values and the tables of the decisions by
    names written in their statements. The other tables are copied by the
    columns that the shape declares, and need no check.
    """
    named = _named_one_by_one()
    named["cpt_reading"] = [("cpt_id", "reading_number", *TRACE_COLUMNS)]
    curated = {table.name for table in shape.tables_of(shape.CURATED)}
    of_the_shape = {table: names for table, names in named.items() if table in curated}

    # Every table found today. A statement written in another way (its names
    # made by a function, or joined from parts) is no longer found: then this
    # fails, and the table needs a check of its own.
    assert set(of_the_shape) == {
        "borehole",
        "cpt_reading",
        "curation_run",
        "emptied_channel",
        "merged_record",
        "merged_test",
        "rejected_record",
        "rejected_test",
        "value_source",
    }
    for table, statements in of_the_shape.items():
        declared = [column.name for column in shape.table(table).columns]
        for names in statements:
            assert len(set(names)) == len(names), (table, names)
            assert set(names) <= set(declared), (table, names)
            assert tuple(sorted(set(declared) - set(names))) == (
                _LEFT_OUT_ON_PURPOSE.get(table, ())
            ), table
