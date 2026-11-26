"""Every value read beside a test goes into the new shape, with where it was read."""

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.borehole.results import BoreholeResult
from geotech_extract.db import findings, schema, shape
from geotech_extract.inputs import InputError

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "c sha256:0", "{}"
)
RECORDS = {
    54605: (10_000_001, ("nzgd", "54605", "")),
    2307: (10_000_002, ("nzgd", "2307", "")),
}
FINDING_COLUMNS = [
    "nzgd_id", "file_name", "sheet_name", "quantity", "value", "kind",
    "label", "written", "row", "column", "note",
]  # fmt: skip
WATER_COLUMNS = [
    "nzgd_id", "AGS_file_name", "source", "raw_value", "raw_time", "remark",
    "depth_m", "time", "hole_depth_m", "usable", "rejection_reason", "adopted",
    "adoption_basis", "usable_readings", "usable_spread_m",
]  # fmt: skip
FILE = "CPT_54605_Raw01.xls"
# The findings of record 54605 as the reader of values writes them.
OF_54605 = [
    (54605, FILE, "Description", "predrill_depth", 0.0, "stated", "Pre-Drill (m):", "0", 13, 0, None),
    (54605, FILE, "Description", "groundwater_level", 1.9, "derived", "Derived GWL (m):", "1.9", 14, 0, None),
    (54605, FILE, "Description", "groundwater_level", 1.7, "measured", "Dipped GWL (m):", "1.7", 15, 0, None),
    (54605, FILE, "Description", "collapse_depth", 3.5, "stated", "Hole Collapsed (m):", "3.5", 16, 0, None),
    (54605, FILE, "Description", "cone_area_ratio", 0.58, "stated", "Cone Tip Net Area Ratio:", "0.58", 22, 0, None),
]  # fmt: skip


@pytest.fixture
def connection(tmp_path: Path) -> sqlite3.Connection:
    """A database with the two records, a sounding and two borehole readings."""
    schema.create(tmp_path / "new.db", shape.AS_EXTRACTED, BUILD)
    made = sqlite3.connect(tmp_path / "new.db")
    made.execute("pragma foreign_keys = on")
    for record_id, (source, number, _) in RECORDS.values():
        made.execute(
            "insert into record (record_id, source, source_record_id, source_type,"
            " source_status) values (?, ?, ?, 'CPT', 'listed')",
            (record_id, source, number),
        )
    made.execute(
        "insert into cpt (cpt_id, record_id, source_file, source_sheet, trace_origin,"
        " reading_count, measured_gwl_m, measured_gwl_kind, collapse_depth_m,"
        " predrill_depth_m, cone_area_ratio) values (20000001, 10000001, ?,"
        " 'Description', 'file of the investigation', 2, 1.7, 'measured', 3.5, 0.0, 0.58)",
        (FILE,),
    )
    for borehole_id, kind in ((30_000_001, "AGS"), (30_000_002, "PDF")):
        made.execute(
            "insert into borehole (borehole_id, record_id, source_file, source_file_kind)"
            " values (?, 10000002, ?, ?)",
            (borehole_id, f"Borehole_2307.{kind.lower()}", kind),
        )
    return made


CPT_IDS = {(54605, FILE, "Description"): 20_000_001}
BOREHOLE_IDS = {(2307, "AGS"): 30_000_001, (2307, "PDF"): 30_000_002}


def _findings_file(tmp_path: Path, rows: list[tuple]) -> Path:
    path = tmp_path / "all the findings.csv"
    pd.DataFrame(rows, columns=pd.Index(FINDING_COLUMNS)).to_csv(path, index=False)
    return path


def _water_file(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "water readings.csv"
    pd.DataFrame(rows, columns=pd.Index(WATER_COLUMNS)).to_csv(path, index=False)
    return path


def _result(kind: str, efficiency: float | None) -> BoreholeResult:
    empty = pd.DataFrame()
    return BoreholeResult(
        2307, kind, f"Borehole_2307.{kind.lower()}", efficiency, None, None, None,
        empty, empty, empty,
    )  # fmt: skip


def test_every_finding_of_the_reader_is_a_row_with_where_it_was_read(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    written = findings.load_cpt(
        connection, _findings_file(tmp_path, OF_54605), RECORDS, CPT_IDS
    )

    assert written == 5
    assert connection.execute(
        "select finding_id, record_id, test_kind, source_file, source_sheet, label_row,"
        " label_column, quantity, value, kind, label_as_written, value_as_written, note"
        " from finding order by finding_id"
    ).fetchall() == [
        (1, 10_000_001, "cpt", FILE, "Description", 13, 0, "predrill depth", 0.0, "stated", "Pre-Drill (m):", "0", None),
        (2, 10_000_001, "cpt", FILE, "Description", 14, 0, "groundwater level", 1.9, "derived", "Derived GWL (m):", "1.9", None),
        (3, 10_000_001, "cpt", FILE, "Description", 15, 0, "groundwater level", 1.7, "measured", "Dipped GWL (m):", "1.7", None),
        (4, 10_000_001, "cpt", FILE, "Description", 16, 0, "collapse depth", 3.5, "stated", "Hole Collapsed (m):", "3.5", None),
        (5, 10_000_001, "cpt", FILE, "Description", 22, 0, "cone area ratio", 0.58, "stated", "Cone Tip Net Area Ratio:", "0.58", None),
    ]  # fmt: skip
    assert schema.type_faults(connection) == []


def test_the_finding_that_gave_a_soundings_value_is_linked(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    findings.load_cpt(connection, _findings_file(tmp_path, OF_54605), RECORDS, CPT_IDS)

    # The measured 1.7 m is the sounding's level; the derived 1.9 m is not.
    assert connection.execute(
        "select test_kind, test_id, finding_id, quantity from value_source"
        " order by finding_id"
    ).fetchall() == [
        ("cpt", 20_000_001, 1, "predrill depth"),
        ("cpt", 20_000_001, 3, "groundwater level"),
        ("cpt", 20_000_001, 4, "collapse depth"),
        ("cpt", 20_000_001, 5, "cone area ratio"),
    ]


def test_a_finding_that_there_is_no_value_is_kept(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    rows = [
        (54605, FILE, "Description", "groundwater_level", None, "not encountered", "Water:", "Dry", 9, 2, "the hole had collapsed"),
        (54605, FILE, "Description", "termination_reason", None, "target depth", "Termination:", "Target depth achieved", 30, 0, None),
    ]  # fmt: skip

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert connection.execute(
        "select quantity, value, kind, value_as_written, note from finding order by finding_id"
    ).fetchall() == [
        ("groundwater level", None, "not encountered", "Dry", "the hole had collapsed"),
        ("termination reason", None, "target depth", "Target depth achieved", None),
    ]
    # Neither gave the sounding a value of its row.
    assert connection.execute("select count(*) from value_source").fetchone() == (0,)


def test_a_finding_of_a_sheet_without_a_trace_is_kept_and_not_linked(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    rows = [
        (
            54605,
            FILE,
            "Setup",
            "predrill_depth",
            0.0,
            "stated",
            "Predrill:",
            "0",
            3,
            1,
            None,
        )
    ]

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert connection.execute("select source_sheet from finding").fetchall() == [
        ("Setup",)
    ]
    assert connection.execute("select count(*) from value_source").fetchone() == (0,)


def test_a_finding_keeps_the_name_of_its_sheet_as_the_stage_writes_it(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    """A sheet named with a space at its end keeps it, as its sounding does."""
    connection.execute(
        "insert into cpt (cpt_id, record_id, source_file, source_sheet, trace_origin,"
        " reading_count, predrill_depth_m) values (20000002, 10000001, ?, 'Header ',"
        " 'file of the investigation', 2, 1.2)",
        (FILE,),
    )
    rows = [
        (54605, FILE, "Header ", "predrill_depth", 1.2, "stated", "Pre-Drill (m):", "1.2", 13, 0, None),
    ]  # fmt: skip

    findings.load_cpt(
        connection,
        _findings_file(tmp_path, rows),
        RECORDS,
        {**CPT_IDS, (54605, FILE, "Header "): 20_000_002},
    )

    assert connection.execute(
        "select f.source_sheet, c.cpt_id from finding f"
        " left join cpt c on c.record_id = f.record_id"
        " and c.source_file = f.source_file and c.source_sheet = f.source_sheet"
    ).fetchall() == [("Header ", 20_000_002)]
    assert connection.execute(
        "select test_id, quantity from value_source"
    ).fetchall() == [(20_000_002, "predrill depth")]


def _links(connection: sqlite3.Connection) -> list[tuple]:
    return connection.execute(
        "select v.test_id, v.quantity, f.kind, f.value, f.value_as_written"
        " from value_source v join finding f using (finding_id) order by f.finding_id"
    ).fetchall()


def test_of_two_findings_that_hold_a_value_the_first_is_linked(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    rows = [
        (54605, FILE, "Description", "predrill_depth", 0.0, "stated", "Pre-Drill (m):", "0", 13, 0, None),
        (54605, FILE, "Description", "predrill_depth", 0.0, "stated", "Predrill depth", "0.0", 30, 2, None),
    ]  # fmt: skip

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert _links(connection) == [(20_000_001, "predrill depth", "stated", 0.0, "0")]


def test_a_level_of_another_kind_than_the_soundings_is_not_what_gave_it(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    """The sounding holds 1.7 m as measured; a derived 1.7 m did not give it."""
    rows = [
        (54605, FILE, "Description", "groundwater_level", 1.7, "derived", "Derived GWL (m):", "1.7", 14, 0, None),
        (54605, FILE, "Description", "groundwater_level", 1.7, "measured", "Dipped GWL (m):", "1.70", 15, 0, None),
    ]  # fmt: skip

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert _links(connection) == [
        (20_000_001, "groundwater level", "measured", 1.7, "1.70")
    ]


def test_a_finding_of_another_value_than_the_soundings_is_not_linked(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    rows = [
        (54605, FILE, "Description", "collapse_depth", 3.4, "stated", "Hole Collapsed (m):", "3.4", 16, 0, None),
        (54605, FILE, "Description", "cone_area_ratio", 0.8, "stated", "a:", "0.8", 22, 0, None),
    ]  # fmt: skip

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert _links(connection) == []


def test_a_value_that_was_refused_is_not_what_gave_the_soundings(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    """Of a depth or a ratio only a stated finding gives a value."""
    rows = [
        (54605, FILE, "Description", "predrill_depth", 0.0, "refused", "Pre-Drill (m):", "0", 13, 0, "x"),
        (54605, FILE, "Description", "cone_area_ratio", 0.58, "not given", "a:", "0.58", 22, 0, "x"),
    ]  # fmt: skip

    findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)

    assert _links(connection) == []


def test_an_assumed_level_and_a_reason_are_linked_by_their_kind_and_their_words(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    connection.execute(
        "insert into cpt (cpt_id, record_id, source_file, source_sheet, trace_origin,"
        " reading_count, measured_gwl_m, measured_gwl_kind, assumed_gwl_m,"
        " assumed_gwl_kind, termination_class, termination_as_written) values"
        " (20000002, 10000001, ?, 'Log', 'file of the investigation', 2, 2.0,"
        " 'stated', 2.0, 'assumed', 'target depth', 'Target depth')",
        (FILE,),
    )
    rows = [
        # The same figure as an assumed level and as a stated one: each gave its own.
        (54605, FILE, "Log", "groundwater_level", 2.0, "assumed", "Assumed GWL:", "2", 5, 0, None),
        (54605, FILE, "Log", "groundwater_level", 2.0, "stated", "GWL:", "2.0", 6, 0, None),
        # A reason of the same class in other words did not give the sounding's.
        (54605, FILE, "Log", "termination_reason", None, "target depth", "Remarks:", "End of test", 8, 0, None),
        # A reason of another class in the same words neither.
        (54605, FILE, "Log", "termination_reason", None, "refusal", "Why:", "Target depth", 9, 0, None),
        (54605, FILE, "Log", "termination_reason", None, "target depth", "Termination:", "Target depth", 10, 0, None),
    ]  # fmt: skip

    findings.load_cpt(
        connection,
        _findings_file(tmp_path, rows),
        RECORDS,
        {**CPT_IDS, (54605, FILE, "Log"): 20_000_002},
    )

    assert _links(connection) == [
        (20_000_002, "groundwater level", "assumed", 2.0, "2"),
        (20_000_002, "groundwater level", "stated", 2.0, "2.0"),
        (20_000_002, "termination reason", "target depth", None, "Target depth"),
    ]


def test_an_efficiency_that_the_borehole_does_not_hold_is_a_finding_without_a_link(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    """A hole driven with two hammers has no one figure, though its file states one."""
    connection.execute(
        "update borehole set hammer_efficiency_percent = 72.0 where borehole_id = 30000002"
    )

    findings.load_borehole(
        connection,
        _water_file(tmp_path, []),
        [_result("AGS", 85.0), _result("PDF", 72.0)],
        RECORDS,
        BOREHOLE_IDS,
    )

    assert connection.execute(
        "select f.value, v.test_id from finding f left join value_source v"
        " using (finding_id) order by f.finding_id"
    ).fetchall() == [(85.0, None), (72.0, 30_000_002)]


def test_a_water_reading_of_a_borehole_is_a_finding(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    water = _water_file(
        tmp_path,
        [
            {
                "nzgd_id": 2307, "AGS_file_name": "Borehole_2307.ags", "source": "WSTG_DPTH",
                "raw_value": "2.30", "remark": "ring Bob about the dog", "depth_m": 2.3,
                "usable": True, "adopted": True, "adoption_basis": "only usable reading",
            },
            {
                "nzgd_id": 2307, "AGS_file_name": "Borehole_2307.ags", "source": "PTIM_WAT",
                "raw_value": "45.0", "depth_m": 45.0, "usable": False,
                "rejection_reason": "below the bottom of the hole", "adopted": False,
            },
        ],
    )  # fmt: skip

    written = findings.load_borehole(connection, water, [], RECORDS, BOREHOLE_IDS)

    assert written == 2
    assert connection.execute(
        "select record_id, test_kind, source_file, source_sheet, label_row, quantity,"
        " value, kind, label_as_written, value_as_written, note from finding"
        " order by finding_id"
    ).fetchall() == [
        (10_000_002, "borehole", "Borehole_2307.ags", None, None, "groundwater level", 2.3, "measured", "WSTG_DPTH", "2.30", "only usable reading"),
        (10_000_002, "borehole", "Borehole_2307.ags", None, None, "groundwater level", 45.0, "refused", "PTIM_WAT", "45.0", "below the bottom of the hole"),
    ]  # fmt: skip
    # The reading that was adopted is the level of the AGS reading of the hole.
    assert connection.execute(
        "select test_kind, test_id, quantity from value_source"
    ).fetchall() == [("borehole", 30_000_001, "groundwater level")]
    # The remark of the file is free text and stays out.
    assert not [
        row for row in connection.execute("select * from finding") if "Bob" in str(row)
    ]


def test_the_hammer_efficiency_a_file_states_is_a_finding_of_its_reading(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    connection.execute(
        "update borehole set hammer_efficiency_percent = 72.0 where borehole_id = 30000001"
    )

    written = findings.load_borehole(
        connection,
        _water_file(tmp_path, []),
        [_result("AGS", 72.0), _result("PDF", None)],
        RECORDS,
        BOREHOLE_IDS,
    )

    assert written == 1
    assert connection.execute(
        "select f.source_file, f.quantity, f.value, f.kind, v.test_id from finding f"
        " join value_source v using (finding_id)"
    ).fetchall() == [
        ("Borehole_2307.ags", "hammer efficiency", 72.0, "stated", 30_000_001)
    ]


def test_findings_of_both_kinds_are_numbered_on(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    findings.load_cpt(connection, _findings_file(tmp_path, OF_54605), RECORDS, CPT_IDS)
    findings.load_borehole(
        connection,
        _water_file(tmp_path, []),
        [_result("AGS", 72.0)],
        RECORDS,
        BOREHOLE_IDS,
    )

    assert connection.execute(
        "select max(finding_id), count(*) from finding"
    ).fetchone() == (6, 6)


def test_the_words_of_the_reader_are_those_of_the_vocabulary() -> None:
    assert set(findings.QUANTITY_OF.values()) <= set(shape.QUANTITIES)


def test_a_finding_of_a_record_that_is_not_known_stops_the_load(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    rows = [
        (9, "a.xls", "S", "predrill_depth", 0.0, "stated", "Predrill:", "0", 3, 1, None)
    ]

    with pytest.raises(InputError, match="9"):
        findings.load_cpt(connection, _findings_file(tmp_path, rows), RECORDS, CPT_IDS)
