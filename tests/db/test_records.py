"""Records and velocity profiles go from the index and the results into the new shape."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.db import records, schema, shape, velocities
from geotech_extract.db.records import RecordRefs
from geotech_extract.db.registry import Registry
from geotech_extract.inputs import InputError

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "c sha256:0", "{}"
)
LISTED = "listed latitude and longitude"
FROM_GRID = "listed northing and easting"


def _index(*rows: dict) -> pd.DataFrame:
    """An index of records, each with what a row gives over the usual."""
    usual = {
        "State": "Published",
        "InvestigationId": "CPT-01",
        "Type": "SCP",
        "Latitude": -43.5,
        "Longitude": 172.6,
        "Northings": float("nan"),
        "Eastings": float("nan"),
        "nztm_y": 5180000.0,
        "nztm_x": 1570000.0,
        "Remarks": "ring Bob on 021 555 0100 about the dog",
        "LocationDescription": "behind Bob's shed",
        "EndDate": "2017-04-28T00:00:00+12:00",
        "CreatedOn": "2019-03-01T10:00:00.0000000Z",
        "LastModifiedOn": "2024-10-17T11:49:08.2+12:00",
        "position_origin": LISTED,
    }
    return pd.DataFrame([{**usual, **row} for row in rows])


@pytest.fixture
def connection(tmp_path: Path) -> sqlite3.Connection:
    schema.create(tmp_path / "new.db", shape.AS_EXTRACTED, BUILD)
    made = sqlite3.connect(tmp_path / "new.db")
    made.execute("pragma foreign_keys = on")
    return made


def _load(
    connection: sqlite3.Connection,
    tmp_path: Path,
    index: pd.DataFrame,
    with_data: set[int],
) -> RecordRefs:
    registry = Registry(tmp_path / "ids.db")
    refs = records.load(connection, index, with_data, registry, "b1", "nzgd")
    registry.commit()
    return refs


def test_a_time_that_does_not_say_its_offset_is_refused() -> None:
    """A record is known by this time: a guess at its zone would be a guess at it."""
    with pytest.raises(ValueError, match="offset"):
        records.utc("2024-10-17T11:49:08")


def test_a_record_without_a_type_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="record 7 has no type"):
        _load(connection, tmp_path, _index({"nzgd_id": 7, "Type": None}), {7})


def test_a_time_with_an_offset_and_a_time_in_utc_come_to_one_form() -> None:
    assert records.utc("2024-10-17T11:49:08.2+12:00") == "2024-10-16T23:49:08Z"
    assert records.utc("2026-11-10T00:59:55.9324762Z") == "2026-11-10T00:59:55Z"
    assert records.utc("2010-11-19T12:00:00.0000000Z") == "2010-11-19T12:00:00Z"
    assert records.utc(None) is None
    assert records.utc(float("nan")) is None
    assert records.utc("") is None


def test_a_year_below_1000_is_written_in_four_digits() -> None:
    # The placeholder of a .NET service for a time never set, as the sync
    # writes it (times.utc_of_listed).
    assert records.utc("0001-01-01T00:00:00Z") == "0001-01-01T00:00:00Z"
    assert records.utc("0999-06-01T12:00:00.5+12:00") == "0999-06-01T00:00:00Z"


@pytest.mark.parametrize(
    "listed", ["0001-01-01T00:00:00+12:00", "9999-12-31T23:00:00-12:00"]
)
def test_a_time_that_no_time_in_utc_can_be_is_no_time(listed: str) -> None:
    # The year 1 east of UTC, the year 9999 west of it: a placeholder, which
    # the sync reads as no time too.
    assert records.utc(listed) is None


def test_a_day_is_the_day_the_source_writes_and_a_placeholder_is_none() -> None:
    # The day of the investigation where it was made, not the day in UTC.
    assert records.day("2017-04-28T00:00:00+12:00") == "2017-04-28"
    assert records.day("2026-01-28T00:00:00+13:00") == "2026-01-28"
    assert records.day("0001-01-01T00:00:00") is None
    assert records.day("1899-12-31T00:00:00+12:00") is None
    assert records.day(float("nan")) is None


def test_only_a_record_with_data_has_a_row(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    index = _index({"nzgd_id": 7}, {"nzgd_id": 8}, {"nzgd_id": 9})

    refs = _load(connection, tmp_path, index, {9, 7})

    assert refs == {
        7: (10_000_001, ("nzgd", "7", "2019-03-01T10:00:00Z")),
        9: (10_000_002, ("nzgd", "9", "2019-03-01T10:00:00Z")),
    }
    assert connection.execute(
        "select record_id, source, source_record_id, source_type, investigation_name,"
        " latitude, longitude, position_origin, position_discrepancy_m,"
        " investigation_date, source_created_at, source_modified_at, source_status,"
        " merged_into_record_id from record order by record_id"
    ).fetchall() == [
        (10_000_001, "nzgd", "7", "SCP", "CPT-01", -43.5, 172.6, LISTED, None, "2017-04-28", "2019-03-01T10:00:00Z", "2024-10-16T23:49:08Z", "listed", None),
        (10_000_002, "nzgd", "9", "SCP", "CPT-01", -43.5, 172.6, LISTED, None, "2017-04-28", "2019-03-01T10:00:00Z", "2024-10-16T23:49:08Z", "listed", None),
    ]  # fmt: skip
    assert schema.type_faults(connection) == []


def test_what_the_index_says_of_a_record_is_what_its_row_holds(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """A report of every record of the index describes them as the database does."""
    index = _index(
        {"nzgd_id": 7},
        {"nzgd_id": 8, "Latitude": float("nan"), "State": "no_longer_in_nzgd"},
        {"nzgd_id": 9, "Type": float("nan"), "InvestigationId": "  "},
    )
    _load(connection, tmp_path, index, {7, 8})
    columns = (
        "source_type, investigation_name, latitude, longitude, position_origin,"
        " position_discrepancy_m, investigation_date, source_created_at,"
        " source_modified_at, source_status"
    )

    described = [records.described(row) for _, row in index.iterrows()]

    assert [list(of) for of in described] == [columns.split(", ")] * 3
    assert [tuple(of.values()) for of in described[:2]] == connection.execute(
        f"select {columns} from record order by record_id"
    ).fetchall()
    assert described[1]["source_status"] == "no longer listed"
    assert described[1]["latitude"] is None
    # A record without data may lack what a record with data must have.
    assert described[2]["source_type"] is None
    assert described[2]["investigation_name"] is None
    with pytest.raises(ValueError, match="state that is not known"):
        records.described(_index({"nzgd_id": 7, "State": "Draft"}).iloc[0])


def test_a_record_placed_by_its_northing_and_easting_says_so(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    index = _index(
        {
            "nzgd_id": 7,
            "position_origin": FROM_GRID,
            "Northings": 5180000.0,
            "Eastings": 1570000.0,
        }
    )

    _load(connection, tmp_path, index, {7})

    # One place was listed, so there is nothing for it to differ from.
    assert connection.execute(
        "select position_origin, position_discrepancy_m from record"
    ).fetchall() == [(FROM_GRID, None)]


def test_the_distance_between_the_two_places_of_a_record(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    # Listed both ways, 1,300 m apart (as record 139781 is).
    index = _index(
        {"nzgd_id": 7, "Northings": 5180000.0 + 500.0, "Eastings": 1570000.0 + 1200.0}
    )

    _load(connection, tmp_path, index, {7})

    assert connection.execute(
        "select position_discrepancy_m from record"
    ).fetchall() == [(pytest.approx(1300.0),)]


@pytest.mark.parametrize(
    "place",
    [
        {"Latitude": 0.0, "Longitude": 0.0, "position_origin": ""},
        {
            "Latitude": float("nan"),
            "Longitude": float("nan"),
            "position_origin": float("nan"),
        },
    ],
)
def test_a_record_without_a_place_has_none(
    connection: sqlite3.Connection, tmp_path: Path, place: dict
) -> None:
    _load(connection, tmp_path, _index({"nzgd_id": 7, **place}), {7})

    assert connection.execute(
        "select latitude, longitude, position_origin from record"
    ).fetchall() == [(None, None, None)]


def test_the_catalogs_free_text_never_enters(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})

    (row,) = connection.execute("select * from record").fetchall()
    assert not [cell for cell in row if "Bob" in str(cell)]


def test_a_record_no_longer_listed_says_so(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    index = _index({"nzgd_id": 7, "State": "no_longer_in_nzgd"}, {"nzgd_id": 8})

    _load(connection, tmp_path, index, {7, 8})

    assert connection.execute(
        "select source_record_id, source_status from record order by 1"
    ).fetchall() == [("7", "no longer listed"), ("8", "listed")]


def test_a_record_of_a_catalog_that_gives_no_state_is_listed(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    # A catalog of another source may have no such column, or leave it empty:
    # the record is in the catalog, which is all "listed" says.
    index = _index({"nzgd_id": 7, "State": float("nan")}, {"nzgd_id": 8}).drop(
        columns=["State"]
    )
    index.loc[0, "Unrelated"] = 1.0

    _load(connection, tmp_path, index, {7, 8})

    assert connection.execute("select source_status from record").fetchall() == [
        ("listed",),
        ("listed",),
    ]


def test_a_state_that_is_not_known_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="Withdrawn"):
        _load(connection, tmp_path, _index({"nzgd_id": 7, "State": "Withdrawn"}), {7})


def test_data_of_a_record_that_the_index_does_not_hold_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(InputError, match="8"):
        _load(connection, tmp_path, _index({"nzgd_id": 7}), {7, 8})


def test_an_index_that_does_not_say_where_places_came_from_is_refused(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    index = _index({"nzgd_id": 7}).drop(columns=["position_origin"])

    with pytest.raises(ValueError, match="gex index"):
        _load(connection, tmp_path, index, {7})


COLUMNS = [
    "nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "header",
    "wave_type", "depth_kind", "readings", "decision", "sounding_match", "source_note",
]  # fmt: skip
READINGS = [
    "nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "wave_type",
    "top_depth_m", "bottom_depth_m", "depth_m", "velocity_m_per_s",
    "lower_bound_m_per_s", "upper_bound_m_per_s",
]  # fmt: skip


def _velocity_files(
    tmp_path: Path,
    profiles: list[tuple],
    readings: list[tuple],
    of_an_ags_file: tuple[list[dict], list[dict]] = ([], []),
) -> tuple[Path, Path]:
    """Write the two files of the stage.

    A profile and a reading given as a tuple are of a sheet, in the columns
    ``COLUMNS`` and ``READINGS``: the stage says of each that a file of the
    investigation gave it, and names no location and no test. Those of an
    AGS file are given as rows by the names of the stage's columns.
    """
    columns, measured = tmp_path / "columns report.csv", tmp_path / "all readings.csv"
    report = pd.DataFrame(profiles, columns=pd.Index(COLUMNS)).astype(object)
    # A file that could not be read has a row that names no column.
    report["source_kind"] = [
        "" if decision == "unreadable file" else "file of the investigation"
        for decision in report["decision"]
    ]
    pd.concat(
        [report, pd.DataFrame(of_an_ags_file[0], dtype=object)], ignore_index=True
    ).reindex(columns=[*COLUMNS, "source_kind", "location", "test"]).to_csv(
        columns, index=False
    )
    pd.concat(
        [
            pd.DataFrame(readings, columns=pd.Index(READINGS)).astype(object),
            pd.DataFrame(of_an_ags_file[1], dtype=object),
        ],
        ignore_index=True,
    ).reindex(columns=[*READINGS, "location", "test"]).to_csv(measured, index=False)
    return columns, measured


def _of_an_ags_file(
    test: str, readings: list[tuple[str, str]], location: str = "SDMT-211"
) -> tuple[dict, list[dict]]:
    """The report row and the readings of the velocities of one test of an AGS file."""
    key = {
        "nzgd_id": 7,
        "file_name": "SDMT_7_AGS01.ags",
        "sheet_name": "DMTT",
        "location": location,
        "test": test,
    }
    profile = key | {
        "header": "DMTT_SWV",
        "wave_type": "S",
        "depth_kind": "point",
        "readings": len(readings),
        "decision": "accepted",
        "sounding_match": "matched",
        "source_kind": "AGS file",
    }
    return profile, [
        key | {"wave_type": "S", "depth_m": depth, "velocity_m_per_s": velocity}
        for depth, velocity in readings
    ]


def test_a_velocity_profile_and_its_readings(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    columns, measured = _velocity_files(
        tmp_path,
        [
            (7, "a.xlsx", "SCPT-01", 4, 1, "Vs (m/s)", "S", "point", 2, "accepted", "matched", "through improved ground"),
            (7, "a.xlsx", "SCPT-01", 5, 1, "Vs est", "S", "point", 0, "rejected", "", ""),
        ],
        [
            (7, "a.xlsx", "SCPT-01", 4, 1, "S", "", "", "1.50", "180", "", ""),
            (7, "a.xlsx", "SCPT-01", 4, 1, "S", "", "", "2.50", "210.5", "200", "220"),
        ],
    )  # fmt: skip
    registry = Registry(tmp_path / "ids.db")

    profiles = velocities.load(connection, columns, measured, refs, registry, "b1")

    assert profiles == 1
    assert connection.execute("select * from velocity_profile").fetchall() == [
        (40_000_001, 10_000_001, "S", "point", "matched", "a.xlsx", "SCPT-01", "Vs (m/s)", None, "file of the investigation", "through improved ground")
    ]  # fmt: skip
    assert connection.execute(
        "select * from velocity_reading order by reading_number"
    ).fetchall() == [
        (40_000_001, 1, None, None, 1.5, 180.0, None, None),
        (40_000_001, 2, None, None, 2.5, 210.5, 200.0, 220.0),
    ]
    assert schema.type_faults(connection) == []


def test_a_profile_without_all_its_readings_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    columns, measured = _velocity_files(
        tmp_path,
        [(7, "a.xlsx", "S", 4, 1, "Vs", "S", "point", 2, "accepted", "only", "")],
        [(7, "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")],
    )

    with pytest.raises(ValueError, match="2"):
        velocities.load(
            connection, columns, measured, refs, Registry(tmp_path / "v.db"), "b1"
        )


def test_a_profile_meets_its_record_however_its_number_is_written(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """A report read back by pandas may write the number 7 as 7.0."""
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    columns, measured = _velocity_files(
        tmp_path,
        [("7.0", "a.xlsx", "S", 4, 1, "Vs", "S", "point", 1, "accepted", "only", "")],
        [("7.0", "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")],
    )

    velocities.load(
        connection, columns, measured, refs, Registry(tmp_path / "v.db"), "b1"
    )

    assert connection.execute(
        "select record_id, source_file from velocity_profile"
    ).fetchall() == [(refs[7][0], "a.xlsx")]


def test_a_file_that_could_not_be_read_has_a_row_of_the_report_and_no_profile(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """The report says of such a file only that it is unreadable: no column, no row."""
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    columns, measured = _velocity_files(
        tmp_path,
        [
            (7, "broken.xls", "", "", "", "", "", "", "", "unreadable file", "", ""),
            (7, "a.xlsx", "S", 4, 1, "Vs", "S", "point", 1, "accepted", "only", ""),
        ],
        [(7, "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")],
    )

    velocities.load(
        connection, columns, measured, refs, Registry(tmp_path / "v.db"), "b1"
    )

    assert connection.execute(
        "select source_file from velocity_profile"
    ).fetchall() == [("a.xlsx",)]


def test_a_profile_of_a_record_that_is_not_known_stops_the_load(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    columns, measured = _velocity_files(
        tmp_path,
        [(8, "b.xlsx", "S", 2, 1, "Vs", "S", "point", 1, "accepted", "only", "")],
        [(8, "b.xlsx", "S", 2, 1, "S", "", "", "1.0", "150", "", "")],
    )

    with pytest.raises(InputError, match="8"):
        velocities.load(
            connection, columns, measured, refs, Registry(tmp_path / "v.db"), "b1"
        )


def test_two_builds_give_a_profile_the_same_id(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    profile = (7, "a.xlsx", "S", 4, 1, "Vs", "S", "point", 1, "accepted", "only", "")
    reading = (7, "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")
    earlier = (7, "a.xlsx", "A", 2, 1, "Vs", "S", "point", 1, "accepted", "only", "")
    earlier_reading = (7, "a.xlsx", "A", 2, 1, "S", "", "", "3.00", "190", "", "")
    path = tmp_path / "v.db"

    registry = Registry(path)
    velocities.load(
        connection,
        *_velocity_files(tmp_path, [profile], [reading]),
        refs,
        registry,
        "b1",
    )
    registry.commit()
    connection.execute("delete from velocity_reading")
    connection.execute("delete from velocity_profile")
    registry = Registry(path)
    velocities.load(
        connection,
        *_velocity_files(tmp_path, [earlier, profile], [earlier_reading, reading]),
        refs,
        registry,
        "b2",
    )

    assert connection.execute(
        "select velocity_profile_id, source_sheet from velocity_profile order by 1"
    ).fetchall() == [(40_000_001, "S"), (40_000_002, "A")]


def _registry_rows(path: Path) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return [
            (number, json.loads(key), fingerprint)
            for number, key, fingerprint in connection.execute(
                "select id, reading_key, fingerprint from id_registry"
                " where kind = 'velocity_profile' order by id"
            )
        ]
    finally:
        connection.close()


def test_a_profile_of_a_sheet_keeps_its_key(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """What the registry of an earlier build knows a profile by, to the character.

    A registry made before the stage read AGS files holds the file, the
    sheet, the column number and the header row of each profile, and the
    digest of its readings as text: a build with it gives every profile the
    id it had only if both are made as they were.
    """
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    files = _velocity_files(
        tmp_path,
        [(7, "a.xlsx", "SCPT-01", 4, 1, "Vs (m/s)", "S", "point", 2, "accepted", "matched", "")],
        [
            (7, "a.xlsx", "SCPT-01", 4, 1, "S", "", "", "1.50", "180", "", ""),
            (7, "a.xlsx", "SCPT-01", 4, 1, "S", "", "", "2.50", "210.5", "200", "220"),
        ],
    )  # fmt: skip
    registry = Registry(tmp_path / "ids.db")

    velocities.load(connection, *files, refs, registry, "b1")
    registry.commit()

    as_text = [["", "", "1.50", "180", "", ""], ["", "", "2.50", "210.5", "200", "220"]]
    assert _registry_rows(tmp_path / "ids.db") == [
        (
            40_000_001,
            ["a.xlsx", "SCPT-01", "4", "1"],
            hashlib.sha256(repr(as_text).encode()).hexdigest(),
        )
    ]


def test_a_profile_of_an_ags_file_says_its_location_and_test(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    """Two tests of one location are two profiles, each with its own readings."""
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    first, first_readings = _of_an_ags_file("1", [("2", "99"), ("3", "349")])
    second, second_readings = _of_an_ags_file("2", [("5", "150"), ("6", "146")])
    files = _velocity_files(
        tmp_path, [], [], ([first, second], [*first_readings, *second_readings])
    )
    registry = Registry(tmp_path / "ids.db")

    profiles = velocities.load(connection, *files, refs, registry, "b1")
    registry.commit()

    assert profiles == 2
    assert connection.execute(
        "select * from velocity_profile order by velocity_profile_id"
    ).fetchall() == [
        (40_000_001, 10_000_001, "S", "point", "matched", "SDMT_7_AGS01.ags", "DMTT", "DMTT_SWV", "SDMT-211, test 1", "AGS file", None),
        (40_000_002, 10_000_001, "S", "point", "matched", "SDMT_7_AGS01.ags", "DMTT", "DMTT_SWV", "SDMT-211, test 2", "AGS file", None),
    ]  # fmt: skip
    assert connection.execute(
        "select velocity_profile_id, reading_number, depth_m, velocity_m_per_s"
        " from velocity_reading order by 1, 2"
    ).fetchall() == [
        (40_000_001, 1, 2.0, 99.0),
        (40_000_001, 2, 3.0, 349.0),
        (40_000_002, 1, 5.0, 150.0),
        (40_000_002, 2, 6.0, 146.0),
    ]
    assert [
        (number, key) for number, key, _ in _registry_rows(tmp_path / "ids.db")
    ] == [
        (40_000_001, ["SDMT_7_AGS01.ags", "DMTT", "SDMT-211", "1"]),
        (40_000_002, ["SDMT_7_AGS01.ags", "DMTT", "SDMT-211", "2"]),
    ]
    assert schema.type_faults(connection) == []


def test_a_test_of_an_ags_file_named_in_words_is_kept_as_written(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    profile, readings = _of_an_ags_file("1 VS", [("1.00", "508"), ("1.50", "198")], "SDMT9001")  # fmt: skip

    velocities.load(
        connection,
        *_velocity_files(tmp_path, [], [], ([profile], readings)),
        refs,
        Registry(tmp_path / "v.db"),
        "b1",
    )

    assert connection.execute(
        "select source_location, source_kind from velocity_profile"
    ).fetchall() == [("SDMT9001, test 1 VS", "AGS file")]


def test_profiles_of_a_sheet_and_of_an_ags_file_are_numbered_together(
    connection: sqlite3.Connection, tmp_path: Path
) -> None:
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    of_the_ags_file, its_readings = _of_an_ags_file("1", [("2", "99"), ("3", "349")])
    files = _velocity_files(
        tmp_path,
        [(7, "a.xlsx", "S", 4, 1, "Vs", "S", "point", 1, "accepted", "only", "")],
        [(7, "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")],
        ([of_the_ags_file], its_readings),
    )

    velocities.load(connection, *files, refs, Registry(tmp_path / "v.db"), "b1")

    assert connection.execute(
        "select velocity_profile_id, source_file, source_kind, (select count(*) from"
        " velocity_reading r where r.velocity_profile_id = p.velocity_profile_id)"
        " from velocity_profile p order by 1"
    ).fetchall() == [
        (40_000_001, "a.xlsx", "file of the investigation", 1),
        (40_000_002, "SDMT_7_AGS01.ags", "AGS file", 2),
    ]


@pytest.mark.parametrize(
    ("which", "column"), [(0, "source_kind"), (0, "location"), (1, "test")]
)
def test_velocity_results_of_before_the_ags_files_are_refused_with_what_to_run(
    connection: sqlite3.Connection, tmp_path: Path, which: int, column: str
) -> None:
    """A workspace whose velocity stage ran before it read AGS files."""
    refs = _load(connection, tmp_path, _index({"nzgd_id": 7}), {7})
    files = _velocity_files(
        tmp_path,
        [(7, "a.xlsx", "S", 4, 1, "Vs", "S", "point", 1, "accepted", "only", "")],
        [(7, "a.xlsx", "S", 4, 1, "S", "", "", "1.50", "180", "", "")],
    )
    pd.read_csv(files[which]).drop(columns=column).to_csv(files[which], index=False)

    with pytest.raises(InputError, match="gex extract --only velocity") as refused:
        velocities.load(connection, *files, refs, Registry(tmp_path / "v.db"), "b1")

    assert column in str(refused.value)
    assert connection.execute("select count(*) from velocity_profile").fetchall() == [
        (0,)
    ]


def test_what_is_of_a_record_without_a_row_is_refused_in_its_own_words() -> None:
    refs = {7: records.RecordRef(10_000_001, ("nzgd", "7", ""))}

    assert records.record_of(refs, 7, "a trace") == (10_000_001, ("nzgd", "7", ""))
    assert records.record_of(refs, 7, "a trace").record_id == 10_000_001
    with pytest.raises(
        InputError, match="^a finding is of record 8, which has no row$"
    ):
        records.record_of(refs, 8, "a finding")
