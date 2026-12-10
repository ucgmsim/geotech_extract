"""The whole curation, from an as-extracted database to a curated one."""

import csv
import errno
import os
import sqlite3
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.curate import run
from geotech_extract.db import schema
from geotech_extract.parameters import curation_parameters
from tests.curate.making import DEPTHS, Extracted, trace

SETTINGS = curation_parameters(load_defaults()["parameters"])
LOG = [(1.5, "12"), (3.0, "20"), (4.5, "31")]


@pytest.fixture
def extracted(tmp_path: Path) -> Extracted:
    """A database with one case of each decision.

    Record 7 holds a sounding twice, and a header sheet with its predrill;
    8 and 9 the same sounding, 9 with a deeper one beside it; 10 a
    borehole read from its AGS file and its PDF; 11 only a flat trace.
    """
    made = Extracted(tmp_path)
    seven = made.record(7)
    made.sounding(seven, "CPT_7_Raw01.xlsx", "Data", trace(DEPTHS))
    made.sounding(seven, "CPT_7_Raw01.csv", None, trace(DEPTHS))
    made.finding(seven, "CPT_7_Raw01.xlsx", "Header", "predrill depth", 1.2, "stated")
    eight = made.record(8, latitude=-41.0)
    nine = made.record(9, latitude=-41.0)
    made.sounding(eight, "CPT_8.csv", None, trace(DEPTHS, 2.0))
    made.sounding(nine, "CPT_9.csv", None, trace(DEPTHS, 2.0))
    made.sounding(nine, "CPT_9_b.csv", None, trace(DEPTHS, 5.0))
    ten = made.record(10, name="BH04", source_type="RC", latitude=-39.0)
    made.borehole(ten, "AGS", tests=LOG, layers=[(0.0, 1.5, ["sand"])])
    made.borehole(ten, "PDF", tests=LOG, layers=[(0.0, 1.6, ["sand"])], efficiency=72.0)
    eleven = made.record(11, latitude=-38.0)
    made.sounding(
        eleven,
        "CPT_11.csv",
        None,
        [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS],
    )
    made.connection.commit()
    return made


def _curate(extracted: Extracted, name: str = "curated.db") -> tuple[Path, dict]:
    database = extracted.path.parent / name
    counts = run.curate(
        extracted.path,
        database,
        extracted.path.parent / "reports",
        SETTINGS,
        "0.9.0",
        "abc1234",
    )
    return database, counts


def _query(database: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_the_run_makes_a_database_that_passes_its_checks(extracted: Extracted) -> None:
    database, counts = _curate(extracted)

    connection = sqlite3.connect(database)
    assert schema.type_faults(connection) == []
    assert connection.execute("pragma foreign_key_check").fetchall() == []
    connection.close()
    assert _query(database, "select role from build_info") == [("curated",)]
    # Six soundings were read: one a copy in its record, one a copy across
    # records, one flat; three stand. Two readings of a borehole are one.
    assert (counts["cpt"], counts["borehole"], counts["record"]) == (3, 1, 4)
    assert _query(
        database,
        "select package_version, git_commit, started_at <= finished_at from curation_run",
    ) == [("0.9.0", "abc1234", 1)]


def test_each_decision_is_in_its_table(extracted: Extracted) -> None:
    database, _ = _curate(extracted)

    assert _query(
        database, "select test_kind, rule from merged_test order by 1, 2"
    ) == [
        ("borehole", "AGS and PDF of one borehole"),
        ("cpt", "same sounding in one record"),
        ("cpt", "same test in a merged record"),
    ]
    assert _query(
        database,
        "select m.source_record_id, i.source_record_id, d.rule from merged_record d"
        " join record m on m.record_id = d.merged_record_id"
        " join record i on i.record_id = d.into_record_id",
    ) == [("8", "9", "identical readings")]
    assert _query(database, "select test_kind, reason from rejected_test") == [
        ("cpt", "constant column")
    ]
    assert _query(database, "select reason, tests_rejected from rejected_record") == [
        ("every test rejected", 1)
    ]
    # The sounding of record 7 that stands has the predrill of the header sheet.
    assert _query(
        database,
        "select c.source_file, c.predrill_depth_m, f.source_sheet from cpt c"
        " join record r using (record_id) join value_source v on v.test_id = c.cpt_id"
        " join finding f using (finding_id) where r.source_record_id = '7'",
    ) == [("CPT_7_Raw01.csv", 1.2, "Header")]
    assert _query(
        database,
        "select spt_source_file like '%.ags', hammer_efficiency_percent from borehole",
    ) == [(1, 72.0)]


def test_the_dilatometer_tests_are_kept_once_under_the_records_that_stand(
    extracted: Extracted, capsys: pytest.CaptureFixture[str]
) -> None:
    readings = [
        (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
        (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
    ]
    # A record with nothing but a dilatometer test, which two of its files hold.
    twelve = extracted.record(12, "SDMT-01", source_type="DMT", latitude=-37.0)
    stands = extracted.dilatometer(twelve, "SDMT_12_Raw01.xlsx", readings)
    copy = extracted.dilatometer(twelve, "SDMT_12_Raw02.xlsx", readings)
    # Record 8, which is merged into record 9, holds a test of its own.
    [(eight,)] = extracted.connection.execute(
        "select record_id from record where source_record_id = '8'"
    ).fetchall()
    moved = extracted.dilatometer(eight, "SDMT_8_Raw01.xlsx", readings[:1])
    # Record 11, whose only sounding is flat, holds one too and keeps its row.
    [(eleven,)] = extracted.connection.execute(
        "select record_id from record where source_record_id = '11'"
    ).fetchall()
    kept = extracted.dilatometer(eleven, "SDMT_11_Raw01.xlsx", readings[1:])
    extracted.connection.commit()

    database, counts = _curate(extracted)

    assert _query(
        database,
        "select d.dilatometer_id, r.source_record_id from dilatometer d"
        " join record r using (record_id) order by 1",
    ) == [(stands, "12"), (moved, "9"), (kept, "11")]
    assert _query(
        database,
        "select merged_test_id, into_test_id, rule from merged_test"
        " where test_kind = 'dilatometer'",
    ) == [(copy, stands, "same dilatometer test in one record")]
    assert _query(database, "select count(*) from rejected_record") == [(0,)]
    # Two readings, one and one: the copy has no row.
    assert (counts["dilatometer"], counts["dilatometer_reading"]) == (3, 4)
    assert "3 dilatometer tests" in capsys.readouterr().out


def test_tests_of_two_records_with_the_same_readings_are_in_the_report(
    extracted: Extracted,
) -> None:
    readings = [
        (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
        (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
    ]
    velocities = [(1.5, 180.0), (2.5, 210.0)]
    # One test and its profile, listed by the source as two records.
    twelve = extracted.record(12, "SDMT2", source_type="DMT", latitude=-37.0)
    thirteen = extracted.record(13, "Report", source_type="DMT", latitude=-37.0004)
    tests = [
        extracted.dilatometer(record, f"SDMT_{number}_Raw01.xls", readings)
        for number, record in ((12, twelve), (13, thirteen))
    ]
    profiles = [
        extracted.profile(record, f"SDMT_{number}_Raw01.xls", velocities)
        for number, record in ((12, twelve), (13, thirteen))
    ]
    extracted.connection.commit()

    database, _ = _curate(extracted)

    with (extracted.path.parent / "reports" / "not_merged.csv").open() as file:
        told = [
            (row["kind"], row["source_record_id_a"], row["source_record_id_b"],
             int(row["test_id_a"]), int(row["test_id_b"]), row["n_readings"],
             row["reason"])
            for row in csv.DictReader(file)
            if row["kind"] in ("dilatometer", "velocity_profile")
        ]  # fmt: skip
    reason = "records are not merged for this kind of test"
    assert told == [
        ("velocity_profile", "12", "13", *profiles, "2", reason),
        ("dilatometer", "12", "13", *tests, "2", reason),
    ]
    # Both records and both tests stand: only the report tells of them.
    assert _query(database, "select count(*) from dilatometer") == [(2,)]
    assert _query(
        database,
        f"select count(*) from merged_record where merged_record_id in ({twelve},"
        f" {thirteen}) or into_record_id in ({twelve}, {thirteen})",
    ) == [(0,)]


def test_a_second_run_gives_the_same_database(extracted: Extracted) -> None:
    first, _ = _curate(extracted)
    second, _ = _curate(extracted, "again.db")

    for (table,) in _query(
        first, "select name from sqlite_master where type = 'table'"
    ):
        if table == "curation_run":
            continue
        assert _query(first, f"select * from {table} order by 1, 2") == _query(
            second, f"select * from {table} order by 1, 2"
        ), table


def test_a_report_is_written_in_utf_8_whatever_the_locale(tmp_path: Path) -> None:
    # A process whose locale is plain ASCII, as a server's may be.
    path = tmp_path / "value_conflicts.csv"
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from geotech_extract.curate.run import _report\n"
        # The name is escaped: a process of that locale reads its arguments
        # as ASCII.
        "_report(Path(sys.argv[1]), ['place'], [{'place': '\\u014ctautahi'}])\n"
    )
    ascii_locale = {
        **os.environ,
        "LC_ALL": "C",
        "LANG": "C",
        "PYTHONUTF8": "0",
        "PYTHONCOERCECLOCALE": "0",
    }

    subprocess.run(
        [sys.executable, "-c", script, str(path)], env=ascii_locale, check=True
    )

    assert path.read_bytes().decode("utf-8") == "place\r\n\u014ctautahi\r\n"


def test_a_value_copies_of_a_sounding_state_differently_is_in_the_report(
    extracted: Extracted,
) -> None:
    """The workbook's predrill of 0.0 yields to the raw file's 0.35, which the trace
    (from 0.4 m) does not contradict, and it is said."""
    twelve = extracted.record(12, latitude=-36.0)
    readings = trace(DEPTHS[3:], 7.0)
    stands = extracted.sounding(
        twelve, "CPT_12_AGS01.xls", "TabulatedData", readings, predrill_depth_m=0.0
    )
    extracted.finding(
        twelve, "CPT_12_AGS01.xls", "TabulatedData", "predrill depth", 0.0, "stated"
    )
    extracted.sounding(twelve, "CPT_12_RAW01.txt", "0", readings, predrill_depth_m=0.35)
    raw = extracted.finding(
        twelve, "CPT_12_RAW01.txt", "0", "predrill depth", 0.35, "stated"
    )
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database,
        "select c.cpt_id, c.predrill_depth_m, v.finding_id from cpt c"
        " join value_source v on v.test_id = c.cpt_id where c.record_id = "
        f"{twelve}",
    ) == [(stands, 0.35, raw)]
    with (extracted.path.parent / "reports" / "value_conflicts.csv").open() as file:
        rows = list(csv.DictReader(file))
    assert rows == [
        {
            "record_id": str(twelve),
            "source_record_id": "12",
            "column": "predrill_depth_m",
            "values": "0.0; 0.35",
            "cpt_id": str(stands),
            "sheets": "0.0 in CPT_12_AGS01.xls / TabulatedData;"
            " 0.35 in CPT_12_RAW01.txt / 0",
            "kept": "0.35",
            "why": "a predrill depth that is not 0 before a 0",
        }
    ]


FIRM_GROUND_ABOVE = (
    "a 0, or a predrill depth that the trace does not contradict, before a depth"
    " that it contradicts: the trace reads firm ground above this depth"
)
"""Why the trace's rank chose, where it reads firm ground above the depth set aside."""


def _report_rows(extracted: Extracted) -> list[dict]:
    with (extracted.path.parent / "reports" / "value_conflicts.csv").open() as file:
        return list(csv.DictReader(file))


def test_a_sheet_stating_a_0_and_a_depth_its_trace_contradicts_holds_the_0(
    extracted: Extracted,
) -> None:
    """The reader took the depth; curation takes the 0 by the trace, which reads
    firm ground from the surface, and says so."""
    twelve = extracted.record(12, latitude=-36.0)
    cpt = extracted.sounding(
        twelve, "CPT_12.xls", "Data", trace(DEPTHS, 7.0), predrill_depth_m=1.5
    )
    zero = extracted.finding(
        twelve, "CPT_12.xls", "Data", "predrill depth", 0.0, "stated", label="pre-drill"
    )
    extracted.finding(
        twelve, "CPT_12.xls", "Data", "predrill depth", 1.5, "stated", label="predrill"
    )
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database,
        "select c.predrill_depth_m, v.finding_id from cpt c join value_source v"
        f" on v.test_id = c.cpt_id where c.cpt_id = {cpt}",
    ) == [(0.0, zero)]
    assert [
        (row["cpt_id"], row["values"], row["kept"], row["why"])
        for row in _report_rows(extracted)
    ] == [(str(cpt), "0.0; 1.5", "0.0", FIRM_GROUND_ABOVE)]


def test_a_sheet_of_values_is_judged_by_the_first_sounding_of_its_file(
    extracted: Extracted,
) -> None:
    """The header sheet states a 0 and a depth; the file's trace reads firm ground."""
    twelve = extracted.record(12, latitude=-36.0)
    cpt = extracted.sounding(twelve, "CPT_12.xls", "Data", trace(DEPTHS, 7.0))
    for value, label in ((0.0, "pre-drill"), (1.5, "predrill")):
        extracted.finding(
            twelve,
            "CPT_12.xls",
            "Header",
            "predrill depth",
            value,
            "stated",
            label=label,
        )
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database, f"select predrill_depth_m from cpt where cpt_id = {cpt}"
    ) == [(0.0,)]
    # The row of the sheet of values names the sounding it gives its value to.
    assert [
        (row["cpt_id"], row["sheets"], row["kept"], row["why"])
        for row in _report_rows(extracted)
    ] == [
        (
            str(cpt),
            "0.0 in CPT_12.xls / Header; 1.5 in CPT_12.xls / Header",
            "0.0",
            FIRM_GROUND_ABOVE,
        )
    ]


def test_the_row_of_a_tied_sheet_of_values_names_the_sounding_it_ties_to(
    extracted: Extracted,
) -> None:
    """The header of the second sounding of the file states a 0 and a depth; both
    traces read firm ground."""
    twelve = extracted.record(12, latitude=-36.0)
    first = extracted.sounding(twelve, "CPT_12.xls", "CPT1", trace(DEPTHS, 7.0))
    second = extracted.sounding(twelve, "CPT_12.xls", "CPT2", trace(DEPTHS, 11.0))
    for value, label in ((0.0, "pre-drill"), (1.5, "predrill")):
        extracted.finding(
            twelve,
            "CPT_12.xls",
            "CPT2 Header",
            "predrill depth",
            value,
            "stated",
            label=label,
        )
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database,
        "select cpt_id, predrill_depth_m from cpt"
        f" where record_id = {twelve} order by cpt_id",
    ) == [(first, None), (second, 0.0)]
    assert [
        (row["cpt_id"], row["sheets"], row["kept"], row["why"])
        for row in _report_rows(extracted)
    ] == [
        (
            str(second),
            "0.0 in CPT_12.xls / CPT2 Header; 1.5 in CPT_12.xls / CPT2 Header",
            "0.0",
            FIRM_GROUND_ABOVE,
        )
    ]


def test_a_sheet_of_values_that_gives_no_sounding_its_value_names_none(
    extracted: Extracted,
) -> None:
    """The record's one sounding states its own 0: the header sheet of another file,
    which states a 0 and a depth, is chosen again by that trace and gives nothing."""
    twelve = extracted.record(12, latitude=-36.0)
    extracted.sounding(
        twelve, "CPT_12.csv", None, trace(DEPTHS, 7.0), predrill_depth_m=0.0
    )
    extracted.finding(twelve, "CPT_12.csv", None, "predrill depth", 0.0, "stated")
    for value, label in ((0.0, "pre-drill"), (1.5, "predrill")):
        extracted.finding(
            twelve,
            "CPT_12.xls",
            "Header",
            "predrill depth",
            value,
            "stated",
            label=label,
        )
    extracted.connection.commit()

    _curate(extracted)

    assert [
        (row["cpt_id"], row["sheets"], row["kept"], row["why"])
        for row in _report_rows(extracted)
    ] == [
        (
            "",
            "0.0 in CPT_12.xls / Header; 1.5 in CPT_12.xls / Header",
            "0.0",
            FIRM_GROUND_ABOVE,
        )
    ]


ENDS_ABOVE = (
    "a 0, or a predrill depth that the trace does not contradict, before a depth"
    " that it contradicts: the trace ends above this depth"
)
"""Why the trace's rank chose, where it ends above the depth set aside."""


def test_the_choice_of_a_rejected_sounding_has_no_row_in_the_report(
    extracted: Extracted,
) -> None:
    """Each sheet states 9.0 m and a 0, and each trace ends at 4.0 m: the 0 is kept.
    Record 12 holds a sounding that stands and a flat one beside it; record 13 only
    a flat one. The quality filter rejects the flat soundings before the choice is
    made again. A rejected sounding is not stored as a sounding (no row of ``cpt``,
    no readings, no values): ``rejected_test`` names it, and the findings of its
    sheet stay as extracted where its record stands. The report tells only of the
    sounding that stands."""
    flat = [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS]
    twelve = extracted.record(12, latitude=-36.0)
    thirteen = extracted.record(13, latitude=-35.0)
    made = {}
    for record_id, file, readings in (
        (twelve, "CPT_12.csv", trace(DEPTHS, 7.0)),
        (twelve, "CPT_12_b.csv", flat),
        (thirteen, "CPT_13.csv", flat),
    ):
        made[file] = extracted.sounding(
            record_id, file, None, readings, predrill_depth_m=9.0
        )
        for value in (9.0, 0.0):
            extracted.finding(record_id, file, None, "predrill depth", value, "stated")
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _report_rows(extracted) == [
        {
            "record_id": str(twelve),
            "source_record_id": "12",
            "column": "predrill_depth_m",
            "values": "0.0; 9.0",
            "cpt_id": str(made["CPT_12.csv"]),
            "sheets": "9.0 in CPT_12.csv; 0.0 in CPT_12.csv",
            "kept": "0.0",
            "why": ENDS_ABOVE,
        }
    ]
    assert _query(
        database, f"select predrill_depth_m from cpt where record_id = {twelve}"
    ) == [(0.0,)]
    rejected = _query(
        database, "select test_id, reason from rejected_test where test_kind = 'cpt'"
    )
    assert (made["CPT_12_b.csv"], "constant column") in rejected
    assert (made["CPT_13.csv"], "constant column") in rejected
    assert (thirteen,) in _query(database, "select record_id from rejected_record")


def test_an_area_ratio_stated_by_name_is_taken_before_a_programs_factor(
    extracted: Extracted,
) -> None:
    """As the reader of the values ranks them: curation ranked every ratio alike.

    Two header sheets of the workbook of a sounding: the program's field
    gives 0.85, the other sheet names the ratio, 0.6.
    """
    twelve = extracted.record(12, latitude=-36.0)
    stands = extracted.sounding(twelve, "CPT_12_Raw01.xls", "Data", trace(DEPTHS, 7.0))
    extracted.finding(
        twelve, "CPT_12_Raw01.xls", "Header", "cone area ratio", 0.85, "stated",
        label="Alpha factor",
    )  # fmt: skip
    named = extracted.finding(
        twelve, "CPT_12_Raw01.xls", "Header ASTM", "cone area ratio", 0.6, "stated",
        label="Cone area ratio",
    )  # fmt: skip
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database,
        "select c.cpt_id, c.cone_area_ratio, v.finding_id from cpt c"
        f" join value_source v on v.test_id = c.cpt_id where c.record_id = {twelve}",
    ) == [(stands, 0.6, named)]
    with (extracted.path.parent / "reports" / "value_conflicts.csv").open() as file:
        [row] = list(csv.DictReader(file))
    assert (row["cpt_id"], row["kept"], row["why"]) == (
        str(stands),
        "0.6",
        "an area ratio stated by name before the factor of a logging program",
    )


REFUSED = [
    (1.5, "8"),
    (2.9, "50+", None, None, "reported"),
    (4.4, "50+", None, None, "reported"),
    (5.9, "50+", None, None, "reported"),
]
"""A log whose tests are refused but for the first: no N, the figure as written."""


def _merges(database: Path) -> list[tuple]:
    return _query(
        database,
        "select m.source_record_id, i.source_record_id, d.rule from merged_record d"
        " join record m on m.record_id = d.merged_record_id"
        " join record i on i.record_id = d.into_record_id order by 1",
    )


def test_a_log_of_refused_tests_filed_twice_is_merged(extracted: Extracted) -> None:
    """A refused test at a depth is a reading, compared by what the log writes."""
    for number, latitude in ((12, -35.0), (13, -35.0001)):
        record = extracted.record(number, "BH01", source_type="RC", latitude=latitude)
        extracted.borehole(record, "PDF", tests=REFUSED)
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert ("13", "12", "identical readings") in _merges(database)


def test_a_refused_test_is_never_the_same_as_a_count_to_identical_readings(
    extracted: Extracted,
) -> None:
    """The pass of identical readings compares the cells as the file writes them:
    `50+` is not 50. The pass of near-identical readings compares a refused
    test by its figure, within its tolerance, and takes these for one log."""
    counted = [(depth, "50" if "+" in main else main) for depth, main, *_ in REFUSED]
    for number, latitude, tests in ((12, -35.0, REFUSED), (13, -35.0001, counted)):
        record = extracted.record(number, "BH01", source_type="RC", latitude=latitude)
        extracted.borehole(record, "PDF", tests=tests)
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert [merge for merge in _merges(database) if "12" in merge[:2]] == [
        ("13", "12", "near-identical readings")
    ]


def _as_they_are(database: Path, reports: Path) -> dict[str, bytes]:
    return {
        path.name: path.read_bytes() for path in [database, *sorted(reports.iterdir())]
    }


def test_a_run_that_cannot_write_a_report_leaves_what_was_there(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk while a report is written: no new database beside old reports."""
    database, _ = _curate(extracted)
    reports = extracted.path.parent / "reports"
    before = _as_they_are(database, reports)
    extracted.record(12, latitude=-36.0)
    extracted.connection.commit()
    write_a_report = run._report

    def full(path: Path, columns: Sequence[str], rows: Sequence[Mapping]) -> None:
        if path.name.startswith("value_conflicts.csv"):
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        write_a_report(path, columns, rows)

    monkeypatch.setattr(run, "_report", full)

    with pytest.raises(OSError, match="No space left on device"):
        _curate(extracted)

    # Nothing of the run is left, under its name or another.
    assert _as_they_are(database, reports) == before
    assert sorted(path.name for path in database.parent.iterdir()) == [
        "as_extracted.db",
        "curated.db",
        "reports",
    ]


def test_a_run_whose_report_has_a_folder_in_its_place_replaces_nothing(
    extracted: Extracted,
) -> None:
    """The folder is found before anything is replaced: the old state stays whole."""
    database, _ = _curate(extracted)
    reports = extracted.path.parent / "reports"
    (reports / "value_conflicts.csv").unlink()
    (reports / "value_conflicts.csv").mkdir()
    before = {
        path.name: path.read_bytes()
        for path in [database, *reports.iterdir()]
        if path.is_file()
    }

    with pytest.raises(run.CurationError, match="value_conflicts.csv is not a file"):
        _curate(extracted)

    assert {
        path.name: path.read_bytes()
        for path in [database, *reports.iterdir()]
        if path.is_file()
    } == before
    assert not [path for path in reports.iterdir() if ".part" in path.name]


def test_the_name_of_the_database_holds_a_whole_database_at_every_step(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old database is kept aside under a second name, not moved away."""
    database, _ = _curate(extracted)
    replace = os.replace
    there: list[bool] = []

    def watched(source: Path, target: Path) -> None:
        replace(source, target)
        there.append(database.is_file())

    monkeypatch.setattr(run.os, "replace", watched)
    _curate(extracted)

    assert there
    assert all(there)


def test_a_run_removes_what_a_killed_run_of_its_kind_left_and_nothing_else(
    extracted: Extracted,
) -> None:
    database, _ = _curate(extracted)
    reports = extracted.path.parent / "reports"
    left = [
        database.with_name(f"curated.db.{'0' * 16}.old"),
        database.with_name(f"curated.db.{'1' * 16}.part.{'2' * 16}.part"),
        database.with_name(f"curated.db.{'3' * 16}.part.{'4' * 16}.part-journal"),
        reports / f"value_conflicts.csv.{'5' * 16}.part",
        reports / f"not_merged.csv.{'6' * 16}.old",
    ]
    others = [
        database.with_name("curated.db.bak"),
        database.with_name("notes.part"),
        database.with_name(f"curated.db.{'x' * 16}.part"),
        reports / "value_conflicts.csv.old",
    ]
    for path in [*left, *others]:
        path.write_text("x")

    _curate(extracted)

    assert [path.name for path in left if path.exists()] == []
    assert all(path.exists() for path in others)


def _no_hard_link(source: Path, target: Path) -> None:
    raise OSError(errno.EPERM, "Operation not permitted")


def _records_in(database: Path) -> int:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return connection.execute("SELECT count(*) FROM record").fetchone()[0]
    finally:
        connection.close()


def _one_more_record(extracted: Extracted) -> None:
    twelve = extracted.record(12, latitude=-36.0)
    extracted.sounding(twelve, "CPT_12.csv", None, trace(DEPTHS, 3.0))
    extracted.connection.commit()


def test_without_a_hard_link_the_old_database_is_copied_aside_and_the_name_holds_one(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file system that makes no hard link: the database a run replaces is copied
    aside instead, and the name holds a whole database, the old or the new, at every
    rename."""
    database, _ = _curate(extracted)
    before = _records_in(database)
    _one_more_record(extracted)
    monkeypatch.setattr(run.os, "link", _no_hard_link)
    copy = run.shutil.copy2
    copied: list[str] = []

    def watched_copy(source: Path, target: Path) -> None:
        copy(source, target)
        copied.append(Path(target).name)

    replace = os.replace
    held: list[tuple[str, int]] = []

    def watched(source: Path, target: Path) -> None:
        replace(source, target)
        held.append((Path(target).name, _records_in(database)))

    monkeypatch.setattr(run.shutil, "copy2", watched_copy)
    monkeypatch.setattr(run.os, "replace", watched)
    _curate(extracted)

    assert [name for name in copied if name.startswith("curated.db.")] != []
    assert {records for _, records in held} <= {before, before + 1}
    after = [name for name, _ in held].index("curated.db")
    assert [records for _, records in held[after:]] == [before + 1] * len(held[after:])
    reports = extracted.path.parent / "reports"
    assert sorted(path.name for path in database.parent.iterdir()) == [
        "as_extracted.db",
        "curated.db",
        "reports",
    ]
    assert [path.name for path in reports.iterdir() if "." in path.stem] == []


class _Killed(BaseException):
    """The run is killed: no clean-up of an error of its own runs."""


def test_without_a_hard_link_the_copy_a_killed_run_left_goes_with_the_next(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed after the old database was copied aside, before the new one took its
    name: the old one stands whole, and the next run removes the copy."""
    database, _ = _curate(extracted)
    before = database.read_bytes()
    records = _records_in(database)
    _one_more_record(extracted)
    monkeypatch.setattr(run.os, "link", _no_hard_link)
    replace = os.replace

    def killed(source: Path, target: Path) -> None:
        if Path(target) == database:
            raise _Killed
        replace(source, target)

    with monkeypatch.context() as killing, pytest.raises(_Killed):
        killing.setattr(run.os, "replace", killed)
        _curate(extracted)

    assert database.read_bytes() == before
    left = [path for path in database.parent.iterdir() if path.name != database.name]
    assert sorted(path.name.split(".")[-1] for path in left if path.is_file()) == [
        "db",
        "old",
    ]
    assert [path.read_bytes() for path in left if path.suffix == ".old"] == [before]

    _curate(extracted)

    assert sorted(path.name for path in database.parent.iterdir()) == [
        "as_extracted.db",
        "curated.db",
        "reports",
    ]
    assert _records_in(database) == records + 1


def test_files_put_in_place_together_are_taken_back_if_one_cannot_be(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    finals = [tmp_path / "a.db", tmp_path / "b.csv", tmp_path / "c.csv"]
    for final in finals[:2]:
        final.write_text(f"old {final.name}")
    written = {final: final.with_name(f"{final.name}.new") for final in finals}
    for final, temporary in written.items():
        temporary.write_text(f"new {final.name}")
    replace = os.replace

    def fails_for_c(source: Path, target: Path) -> None:
        if Path(target).name == "c.csv":
            raise OSError(errno.EIO, "Input/output error")
        replace(source, target)

    monkeypatch.setattr(run.os, "replace", fails_for_c)

    with pytest.raises(OSError, match="Input/output error"):
        run._put_in_place(written, "token")

    assert [final.read_text() for final in finals[:2]] == ["old a.db", "old b.csv"]
    assert not finals[2].exists()
    # Nothing set aside is left; the caller removes what it wrote and is not placed.
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "a.db", "b.csv", "c.csv.new",
    ]  # fmt: skip


def test_a_sounding_is_given_no_value_of_another_sounding_of_its_record(
    extracted: Extracted,
) -> None:
    """Decided by the owner: values are filled only from copies of the same sounding.

    Two soundings of one workbook: the first states a level, a predrill and
    why it ended; the second states none of them, and that no water was met.
    """
    twelve = extracted.record(12, latitude=-36.0)
    file = "CPT_12_Raw01.xls"
    first = extracted.sounding(
        twelve, file, "CPT1", trace(DEPTHS, 7.0), measured_gwl_m=2.0,
        measured_gwl_kind="stated", predrill_depth_m=0.5,
        termination_class="tip resistance", termination_as_written="qc limit",
    )  # fmt: skip
    extracted.finding(twelve, file, "CPT1", "groundwater level", 2.0, "stated")
    extracted.finding(twelve, file, "CPT1", "predrill depth", 0.5, "stated")
    extracted.finding(
        twelve, file, "CPT1", "termination reason", None, "tip resistance",
        written="qc limit",
    )  # fmt: skip
    second = extracted.sounding(twelve, file, "CPT2", trace(DEPTHS, 9.0))
    extracted.finding(
        twelve, file, "CPT2", "groundwater level", None, "not encountered",
        written="dry",
    )  # fmt: skip
    extracted.connection.commit()

    database, _ = _curate(extracted)

    assert _query(
        database,
        "select cpt_id, measured_gwl_m, predrill_depth_m, termination_class from cpt"
        f" where record_id = {twelve} order by cpt_id",
    ) == [(first, 2.0, 0.5, "tip resistance"), (second, None, None, None)]
    assert _query(
        database, f"select count(*) from value_source where test_id = {second}"
    ) == [(0,)]


def test_every_row_of_value_conflicts_names_a_sounding_that_stands_and_its_value(
    extracted: Extracted,
) -> None:
    """Record 13 chose 0.35 of its two copies; a merge folds them into 12's sounding,
    which keeps its 1.5: no row names a sounding the database does not hold."""
    readings = trace(DEPTHS, 7.0)
    twelve = extracted.record(12, latitude=-36.0)
    extracted.sounding(twelve, "CPT_12.csv", None, readings, predrill_depth_m=1.5)
    extracted.finding(twelve, "CPT_12.csv", None, "predrill depth", 1.5, "stated")
    thirteen = extracted.record(13, latitude=-35.0)
    for file, sheet, depth in (
        ("CPT_13_AGS01.xls", "TabulatedData", 0.0),
        ("CPT_13_RAW01.txt", "0", 0.35),
    ):
        extracted.sounding(thirteen, file, sheet, readings, predrill_depth_m=depth)
        extracted.finding(thirteen, file, sheet, "predrill depth", depth, "stated")
    extracted.connection.commit()

    database, _ = _curate(extracted)

    stored = dict(_query(database, "select cpt_id, predrill_depth_m from cpt"))
    with (extracted.path.parent / "reports" / "value_conflicts.csv").open() as file:
        rows = [row for row in csv.DictReader(file) if row["cpt_id"]]
    assert len(rows) == 2
    assert all(
        int(row["cpt_id"]) in stored
        and float(row["kept"]) == stored[int(row["cpt_id"])]
        for row in rows
    )


def test_the_reports_are_written(extracted: Extracted) -> None:
    _curate(extracted)
    reports = extracted.path.parent / "reports"

    assert sorted(path.name for path in reports.iterdir()) == [
        "borehole_readings_apart.csv",
        "near_identical_calibration_borehole.csv",
        "near_identical_calibration_cpt.csv",
        "not_merged.csv",
        "value_conflicts.csv",
    ]
    with (reports / "not_merged.csv").open() as file:
        assert next(csv.reader(file))[:3] == [
            "kind",
            "source_record_id_a",
            "source_record_id_b",
        ]


def test_the_calibration_report_gives_the_pairs_that_matched_then_the_others(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rows of what the pass of near-identical readings compared, in order.

    The pass is made to give two pairs that matched and one that did not,
    the one that did not first, so that the order of the rows is the
    report's own: the pairs that matched, then the others, each in the
    order the pass gives them.
    """

    def likeness(spatial_m: float) -> dict[str, float]:
        return {
            "spatial_m": spatial_m,
            "date_days": 0.0,
            "name_sim": 1.0,
            "max_depth_diff_m": 0.0,
            "trace_score": 0.1,
            "overlap_containment": 1.0,
        }

    def compare(
        state: object,
        readings: object,
        kind: str,
        settings: object,
        calibration: dict[str, list],
    ) -> None:
        calibration["negative"] = [likeness(3.0)]
        calibration["positive"] = [likeness(1.0), likeness(2.0)]

    monkeypatch.setattr(run.near, "merge", compare)

    _curate(extracted)

    report = extracted.path.parent / "reports" / "near_identical_calibration_cpt.csv"
    with report.open() as file:
        rows = [(row["matched"], row["spatial_m"]) for row in csv.DictReader(file)]
    assert rows == [("1", "1.0"), ("1", "2.0"), ("0", "3.0")]


def test_a_curation_that_fails_leaves_no_database(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*arguments: object) -> None:
        raise RuntimeError("the profiles cannot be weighed")

    monkeypatch.setattr(run.profiles, "consolidate", fail)

    with pytest.raises(RuntimeError, match="the profiles cannot be weighed"):
        _curate(extracted)

    assert not (extracted.path.parent / "curated.db").exists()
    assert not (extracted.path.parent / "reports").exists()


def test_a_database_of_another_schema_version_is_refused_with_what_to_do(
    extracted: Extracted,
) -> None:
    extracted.connection.execute(
        "update build_info set schema_version = schema_version - 1"
    )
    extracted.connection.commit()

    with pytest.raises(run.CurationError, match="schema version.*build_info.*SQL"):
        _curate(extracted)

    assert not (extracted.path.parent / "curated.db").exists()


def test_a_database_that_is_not_as_extracted_is_refused(extracted: Extracted) -> None:
    database, _ = _curate(extracted)
    before = database.read_bytes()

    with pytest.raises(run.CurationError, match="curated database.*as extracted"):
        run.curate(
            database,
            extracted.path.parent / "again.db",
            extracted.path.parent / "reports",
            SETTINGS,
            "0.9.0",
            "abc1234",
        )

    assert database.read_bytes() == before
    assert not (extracted.path.parent / "again.db").exists()


def test_a_file_that_is_no_database_of_ours_is_refused(tmp_path: Path) -> None:
    text = tmp_path / "notes.db"
    text.write_text("not a database")

    with pytest.raises(run.CurationError, match="notes.db"):
        run.curate(
            text, tmp_path / "curated.db", tmp_path / "reports", SETTINGS, "0.9.0", "a"
        )

    assert not (tmp_path / "curated.db").exists()
    assert not (tmp_path / "reports").exists()


def test_settings_that_name_a_column_the_readings_do_not_have_are_refused(
    extracted: Extracted,
) -> None:
    """The old table of settings wrote qc_MPa; the readings have qc_mpa."""
    settings = {
        **SETTINGS,
        "quality_filter": {
            **SETTINGS["quality_filter"],
            "constant_columns": ["depth_m", "qc_MPa", "fs_MPa"],
        },
    }
    database = extracted.path.parent / "curated.db"

    with pytest.raises(run.CurationError) as raised:
        run.curate(
            extracted.path,
            database,
            extracted.path.parent / "reports",
            settings,
            "0.9.0",
            "abc1234",
        )

    assert str(raised.value) == (
        "parameters.curation.quality_filter names ['qc_MPa', 'fs_MPa'], which the "
        "readings of a sounding do not have: depth_m, qc_mpa, fs_mpa, u2_mpa"
    )
    assert not database.exists()
    assert not (extracted.path.parent / "reports").exists()
