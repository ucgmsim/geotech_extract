"""The dilatometer tests of the stage go into the new shape, with ids that stand."""

import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.db import dilatometers, schema, shape
from geotech_extract.db.records import RecordRef
from geotech_extract.db.registry import Registry
from geotech_extract.dilatometer import run as stage
from geotech_extract.dilatometer.run import READINGS_COLUMNS, TESTS_COLUMNS
from geotech_extract.inputs import InputError

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "c sha256:0", "{}"
)
RECORDS = {
    7: RecordRef(10_000_001, ("nzgd", "7", "")),
    8: RecordRef(10_000_002, ("nzgd", "8", "")),
}
WORKBOOK = "SDMT_7_Raw01.xlsx"


def _test(record: int = 7, **cells: object) -> dict[str, object]:
    """A row of the stage's file of tests, of a workbook unless said otherwise."""
    return {
        "nzgd_id": record,
        "file_name": WORKBOOK,
        "sheet_name": "SDMT-01",
        "test_name": "SDMT-01",
        "push": "",
        "layout": "two-block",
        "source_kind": "file of the investigation",
        "sounding_match": "matched",
        "readings": 2,
        "min_depth_m": 0.2,
        "max_depth_m": 0.4,
        "notes": "",
    } | cells


def _readings(test: dict[str, object], rows: list[tuple]) -> list[dict[str, object]]:
    """Rows of the stage's file of readings: depth, A, B, C, p0, p1, p2 of each."""
    names = ("depth_m", "a_kpa", "b_kpa", "c_kpa", "p0_kpa", "p1_kpa", "p2_kpa")
    key = {name: test[name] for name in READINGS_COLUMNS[:5]}
    return [
        key | {"reading_number": place} | dict(zip(names, row, strict=True))
        for place, row in enumerate(rows, start=1)
    ]


TWO = [(0.2, 135, 405, "", 143, 350, ""), (0.4, 125, 382, 60, 133, 328, 71.5)]


def _files(
    tmp_path: Path, tests: list[dict], readings: list[dict]
) -> tuple[Path, Path]:
    tests_path, readings_path = tmp_path / "tests.csv", tmp_path / "readings.csv"
    pd.DataFrame(tests, columns=pd.Index(TESTS_COLUMNS)).to_csv(tests_path, index=False)
    pd.DataFrame(readings, columns=pd.Index(READINGS_COLUMNS)).to_csv(
        readings_path, index=False
    )
    return tests_path, readings_path


@pytest.fixture
def connection(tmp_path: Path) -> sqlite3.Connection:
    """A database with two records of the type and no test."""
    schema.create(tmp_path / "new.db", shape.AS_EXTRACTED, BUILD)
    made = sqlite3.connect(tmp_path / "new.db")
    made.execute("pragma foreign_keys = on")
    for record_id, (source, number, _) in RECORDS.values():
        made.execute(
            "insert into record (record_id, source, source_record_id, source_type,"
            " source_status) values (?, ?, ?, 'DMT', 'listed')",
            (record_id, source, number),
        )
    return made


def _load(
    connection: sqlite3.Connection,
    tmp_path: Path,
    tests: list[dict],
    readings: list[dict],
    build_id: str = "b1",
) -> dict[tuple[int, str, str, str, str], int]:
    """Load through a registry that is read from its file and written back."""
    registry = Registry(tmp_path / "ids.db")
    ids = dilatometers.load(
        connection, *_files(tmp_path, tests, readings), RECORDS, registry, build_id
    )
    registry.commit()
    return ids


def test_a_test_of_the_stage_is_a_row_with_its_readings_in_the_order_of_the_file(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test(
        membrane_calibration_a_kpa=17.5,
        membrane_calibration_b_kpa=54.5,
        test_comment="Natural Soil",
        # What the stage remarked of the test, or did to its values.
        notes="p1 of 0 in 1 reading: left empty",
    )

    ids = _load(connection, tmp_path, [test], _readings(test, TWO))

    assert ids == {(7, WORKBOOK, "SDMT-01", "SDMT-01", ""): 50_000_001}
    assert connection.execute("select * from dilatometer").fetchall() == [
        (
            50_000_001, 10_000_001, "matched", WORKBOOK, "SDMT-01", "SDMT-01", None,
            "file of the investigation", 17.5, 54.5, "Natural Soil",
            "p1 of 0 in 1 reading: left empty",
            None, None, None, None, None, None,
        )
    ]  # fmt: skip
    assert connection.execute(
        "select * from dilatometer_reading order by reading_number"
    ).fetchall() == [
        (50_000_001, 1, 0.2, 135.0, 405.0, None, 143.0, 350.0, None),
        (50_000_001, 2, 0.4, 125.0, 382.0, 60.0, 133.0, 328.0, 71.5),
    ]
    assert schema.type_faults(connection) == []
    assert connection.execute("pragma foreign_key_check").fetchall() == []


def test_a_cell_the_stage_leaves_empty_is_empty_in_the_database(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test(sheet_name="", test_name="", readings=1)

    _load(
        connection, tmp_path, [test], _readings(test, [(1.0, "", "", "", 143, "", "")])
    )

    assert connection.execute(
        "select source_sheet, test_name, push, membrane_calibration_a_kpa,"
        " membrane_calibration_b_kpa, test_comment, reader_marks from dilatometer"
    ).fetchall() == [(None, None, None, None, None, None, None)]
    assert connection.execute(
        "select a_kpa, b_kpa, c_kpa, p0_kpa, p1_kpa, p2_kpa from dilatometer_reading"
    ).fetchall() == [(None, None, None, 143.0, None, None)]


def test_two_readings_at_one_depth_are_both_kept_in_the_order_of_the_file(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test()
    rows = [(18.5, 767, "", "", "", "", ""), (18.5, 49, "", "", "", "", "")]

    _load(connection, tmp_path, [test], _readings(test, rows))

    assert connection.execute(
        "select reading_number, depth_m, a_kpa from dilatometer_reading order by 1"
    ).fetchall() == [(1, 18.5, 767.0), (2, 18.5, 49.0)]


def test_the_readings_are_stored_by_their_number_however_the_file_orders_them(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test()
    readings = _readings(test, TWO)

    _load(connection, tmp_path, [test], readings[::-1])

    assert connection.execute(
        "select reading_number, depth_m from dilatometer_reading order by 1"
    ).fetchall() == [(1, 0.2), (2, 0.4)]


def test_a_second_build_gives_every_test_the_id_it_had(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    first = _test()
    second = _test(8, file_name="b.xlsx", sheet_name="DMT Data", test_name="DMT-02", push="1")  # fmt: skip
    earlier = _test(file_name="a.xlsx", sheet_name="A", test_name="A")
    deeper = [(1.0, 1, 2, "", 3, 4, ""), (2.0, 5, 6, "", 7, 8, "")]

    before = _load(
        connection,
        tmp_path,
        [first, second],
        [*_readings(first, TWO), *_readings(second, deeper)],
    )
    connection.execute("delete from dilatometer_reading")
    connection.execute("delete from dilatometer")
    after = _load(
        connection,
        tmp_path,
        [earlier, first, second],
        [*_readings(earlier, deeper), *_readings(first, TWO), *_readings(second, deeper)],
        "b2",
    )  # fmt: skip

    assert before == {
        (7, WORKBOOK, "SDMT-01", "SDMT-01", ""): 50_000_001,
        (8, "b.xlsx", "DMT Data", "DMT-02", "1"): 50_000_002,
    }
    assert after == before | {(7, "a.xlsx", "A", "A", ""): 50_000_003}


def test_a_test_whose_file_was_renamed_keeps_its_id_by_its_readings(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test()
    renamed = _test(file_name="SDMT_7_Raw02.xlsx")

    [before] = _load(connection, tmp_path, [test], _readings(test, TWO)).values()
    connection.execute("delete from dilatometer_reading")
    connection.execute("delete from dilatometer")
    [after] = _load(
        connection, tmp_path, [renamed], _readings(renamed, TWO), "b2"
    ).values()

    assert after == before == 50_000_001


def test_a_test_is_known_by_its_file_sheet_name_and_push(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    workbook = _test(sheet_name="DMT Data", test_name="SDMT-02", push="1")
    ags = _test(
        8,
        file_name="SDMT_8_AGS01.ags",
        sheet_name="DMTT",
        test_name="SDMT-211",
        push="2",
        layout="AGS",
        source_kind="AGS file",
    )

    _load(
        connection,
        tmp_path,
        [workbook, ags],
        [*_readings(workbook, TWO), *_readings(ags, TWO)],
    )

    registry = sqlite3.connect(tmp_path / "ids.db")
    assert [
        (kind, number, record, json.loads(key))
        for kind, number, record, key in registry.execute(
            "select kind, id, source_record_id, reading_key from id_registry order by id"
        )
    ] == [
        ("dilatometer", 50_000_001, "7", [WORKBOOK, "DMT Data", "SDMT-02", "1"]),
        ("dilatometer", 50_000_002, "8", ["SDMT_8_AGS01.ags", "DMTT", "SDMT-211", "2"]),
    ]  # fmt: skip
    assert connection.execute(
        "select source_kind, source_sheet, test_name, push from dilatometer order by 1"
    ).fetchall() == [
        ("AGS file", "DMTT", "SDMT-211", "2"),
        ("file of the investigation", "DMT Data", "SDMT-02", "1"),
    ]


@pytest.mark.parametrize(
    ("sheet", "name", "push"),
    [
        ("1047", "007", "1"),
        ("SDMT18-101A ", " SDMT18_101A", "2 DMT"),
        ("NA", "null", "1.0"),
    ],
)
def test_a_test_meets_its_readings_whatever_its_names_look_like(
    connection: sqlite3.Connection, tmp_path: Path, sheet: str, name: str, push: str
) -> None:
    """A name is text: a number, a space at its end or `NA` is kept as written."""
    test = _test(sheet_name=sheet, test_name=name, push=push)

    ids = _load(connection, tmp_path, [test], _readings(test, TWO))

    assert list(ids) == [(7, WORKBOOK, sheet, name, push)]
    assert connection.execute(
        "select source_sheet, test_name, push, (select count(*) from"
        " dilatometer_reading r where r.dilatometer_id = d.dilatometer_id)"
        " from dilatometer d"
    ).fetchall() == [(sheet, name, push, 2)]
    [(key,)] = sqlite3.connect(tmp_path / "ids.db").execute(
        "select reading_key from id_registry"
    )
    assert json.loads(key) == [WORKBOOK, sheet, name, push]


def test_a_test_meets_its_record_however_the_number_is_written(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """A file read back by pandas may write the number 7 as 7.0."""
    test = _test(nzgd_id="7.0")

    ids = _load(connection, tmp_path, [test], _readings(_test(), TWO))

    assert list(ids) == [(7, WORKBOOK, "SDMT-01", "SDMT-01", "")]
    assert connection.execute("select record_id from dilatometer").fetchall() == [
        (10_000_001,)
    ]


def test_a_test_of_a_record_that_has_no_row_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test = _test(9)

    with pytest.raises(InputError, match="9"):
        _load(connection, tmp_path, [test], _readings(test, TWO))


def test_a_test_without_all_its_readings_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """The two files are then not of one run of the stage."""
    test = _test(readings=3)

    with pytest.raises(InputError, match=r"2 readings.*gives 3"):
        _load(connection, tmp_path, [test], _readings(test, TWO))


def test_readings_of_a_test_that_the_file_of_tests_lacks_stop_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    test, other = _test(), _test(sheet_name="SDMT-02", test_name="SDMT-02")

    with pytest.raises(InputError, match="SDMT-02"):
        _load(
            connection,
            tmp_path,
            [test],
            [*_readings(test, TWO), *_readings(other, TWO)],
        )


@pytest.mark.parametrize(
    ("which", "column"), [(0, "source_kind"), (0, "push"), (1, "p2_kpa")]
)
def test_a_file_without_a_column_that_is_read_is_refused_with_what_to_run(
    connection: sqlite3.Connection, tmp_path: Path, which: int, column: str
) -> None:
    test = _test()
    paths = _files(tmp_path, [test], _readings(test, TWO))
    pd.read_csv(paths[which]).drop(columns=column).to_csv(paths[which], index=False)

    with pytest.raises(InputError, match="gex extract --only dilatometer") as refused:
        dilatometers.load(
            connection, *paths, RECORDS, Registry(tmp_path / "ids.db"), "b1"
        )

    assert column in str(refused.value)
    assert connection.execute("select count(*) from dilatometer").fetchall() == [(0,)]


def test_a_stage_that_found_no_test_gives_no_row(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    assert _load(connection, tmp_path, [], []) == {}
    assert connection.execute("select count(*) from dilatometer").fetchall() == [(0,)]


def test_the_columns_that_are_read_are_columns_the_stage_writes() -> None:
    assert tuple(dilatometers.TEST_KEY) == stage.TEST_KEY
    assert set(dilatometers.OF_A_TEST) <= set(TESTS_COLUMNS)
    assert set(dilatometers.OF_A_READING) <= set(READINGS_COLUMNS)
    assert dilatometers.KIND in shape.ID_RANGES
