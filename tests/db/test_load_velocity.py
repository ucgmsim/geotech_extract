"""Loading the extracted velocity profiles into a database."""

import contextlib
import sqlite3
from collections.abc import Mapping
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.db.create import create_database
from geotech_extract.db.load_records import load_records
from geotech_extract.db.load_velocity import load_velocity
from geotech_extract.parameters import VelocityParameters
from geotech_extract.velocity import run
from tests.velocity import synthetic

PARAMETERS = VelocityParameters(0.1, (10.0, 5000.0), (100.0, 10000.0))
PROFILES = (
    "SELECT velocity_id, nzgd_id, wave_type, depth_kind, sounding_match, "
    "source_file, source_sheet, source_column FROM velocityprofile "
    "ORDER BY velocity_id"
)
MEASUREMENTS = (
    "SELECT velocity_id, top_depth_m, bottom_depth_m, depth_m, velocity_m_per_s, "
    "lower_bound_m_per_s, upper_bound_m_per_s FROM velocitymeasurements "
    "ORDER BY measurement_id"
)


def rows(database: Path, query: str) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(database)) as connection:
        return connection.execute(query).fetchall()


@pytest.fixture
def extracted(tmp_path: Path) -> Path:
    """Extract the profiles of three CPT records and make an empty database."""
    index = pd.DataFrame(
        {
            "nzgd_id": [5, 9, 11],
            "Type": ["SCP"] * 3,
            "InvestigationId": ["Site 4", "sCPT2", "Site 6"],
            "region": ["Region A"] * 3,
            "district": ["District A"] * 3,
            "city": ["City A"] * 3,
            "suburb": ["Suburb A"] * 3,
        }
    )
    index.to_csv(tmp_path / "index.csv", index=False)
    files = tmp_path / "files"
    synthetic.write_workbook(
        files / "5" / "SCPT_5_Raw01.xlsx",
        {
            "CPT Data": synthetic.cpt_sheet_with_an_estimate(),
            "Seismic": [
                ["From (m)", "To (m)", "Vs (m/s)", "Vs lower (m/s)", "Vs upper (m/s)"],
                [0, 1, 150, 140, 160],
                [1, 2, 180, 170, None],
            ],
        },
    )
    synthetic.write_text(files / "5" / "SCPT_5_Raw02.csv", synthetic.SEISMIC)
    synthetic.write_workbook(
        files / "9" / "SCPT_9_Raw01.xlsx",
        {
            "SCPT-01": synthetic.seismic(101),
            "SCPT-02": [
                ["Depth", "Vs (m/s)", "Vp (m/s)"],
                [1, 102, 1500],
                [2, 180, 1600],
            ],
        },
    )
    synthetic.write_workbook(files / "11" / "S.xlsx", {"S": synthetic.SEISMIC})
    run.extract_velocity_profiles(
        tmp_path / "index.csv",
        files,
        tmp_path / "velocity_columns.csv",
        tmp_path / "velocity_measurements.csv",
        PARAMETERS,
        2,
    )
    # Record 11 was extracted but is not in the index the database is built from.
    index[index["nzgd_id"] != 11].to_csv(tmp_path / "index.csv", index=False)
    create_database(tmp_path / "main.db", index)
    return tmp_path


def load(folder: Path) -> Path:
    load_velocity(
        folder / "main.db",
        folder / "index.csv",
        folder / "velocity_columns.csv",
        folder / "velocity_measurements.csv",
    )
    return folder / "main.db"


def test_the_accepted_profiles_of_indexed_records_are_loaded(extracted: Path) -> None:
    database = load(extracted)

    assert rows(database, PROFILES) == [
        (1, 5, "S", "interval", "only", "SCPT_5_Raw01.xlsx", "Seismic", "Vs (m/s)"),
        (2, 5, "S", "point", "only", "SCPT_5_Raw02.csv", None, "Vs (m/s)"),
        (3, 9, "S", "point", "matched", "SCPT_9_Raw01.xlsx", "SCPT-02", "Vs (m/s)"),
        (4, 9, "P", "point", "matched", "SCPT_9_Raw01.xlsx", "SCPT-02", "Vp (m/s)"),
    ]
    assert rows(database, "SELECT DISTINCT source_note FROM velocityprofile") == [
        (None,)
    ]
    assert rows(database, MEASUREMENTS) == [
        (1, 0.0, 1.0, None, 150.0, 140.0, 160.0),
        (1, 1.0, 2.0, None, 180.0, 170.0, None),
        (2, None, None, 1.0, 150.0, None, None),
        (2, None, None, 1.5, 180.0, None, None),
        (2, None, None, 2.0, 210.0, None, None),
        (3, None, None, 1.0, 102.0, None, None),
        (3, None, None, 2.0, 180.0, None, None),
        (4, None, None, 1.0, 1500.0, None, None),
        (4, None, None, 2.0, 1600.0, None, None),
    ]


def test_a_velocity_is_stored_exactly_as_the_source_gives_it(tmp_path: Path) -> None:
    # A value such as an average of three readings, which a fast reader of
    # decimal text gets wrong in its last digit.
    exact = [113.66666666666667, 121.66666666666667, 180.33333333333334]
    index = pd.DataFrame(
        {
            "nzgd_id": [5],
            "Type": ["SCP"],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    )
    index.to_csv(tmp_path / "index.csv", index=False)
    # Text keeps every digit; a workbook written by the test helper would not.
    synthetic.write_text(
        tmp_path / "files" / "5" / "SCPT_5_Raw01.csv",
        [["Depth (m)", "Vs (m/s)"], *zip([1 / 3, 2 / 3, 1.0], exact, strict=True)],
    )
    run.extract_velocity_profiles(
        tmp_path / "index.csv",
        tmp_path / "files",
        tmp_path / "velocity_columns.csv",
        tmp_path / "velocity_measurements.csv",
        PARAMETERS,
        1,
    )
    create_database(tmp_path / "main.db", index)

    database = load(tmp_path)

    stored = rows(
        database, "SELECT depth_m, velocity_m_per_s FROM velocitymeasurements"
    )
    assert stored == list(zip([1 / 3, 2 / 3, 1.0], exact, strict=True))


def one_record(folder: Path, sheets: Mapping[str, synthetic.Rows]) -> Path:
    """Extract one record's workbook and make an empty database beside it."""
    index = pd.DataFrame(
        {
            "nzgd_id": [5],
            "Type": ["SCP"],
            "region": ["Region A"],
            "district": ["District A"],
            "city": ["City A"],
            "suburb": ["Suburb A"],
        }
    )
    index.to_csv(folder / "index.csv", index=False)
    synthetic.write_workbook(folder / "files" / "5" / "SCPT_5_Raw01.xlsx", sheets)
    run.extract_velocity_profiles(
        folder / "index.csv",
        folder / "files",
        folder / "velocity_columns.csv",
        folder / "velocity_measurements.csv",
        PARAMETERS,
        1,
    )
    create_database(folder / "main.db", index)
    return load(folder)


def test_a_sheet_name_is_kept_as_the_text_it_is(tmp_path: Path) -> None:
    # Names that a reader guessing types would turn into numbers, a missing
    # value or a truth value; two of them would become the same number.
    names = ["1", "01", "NA", "True", "1e5"]
    sheets = {name: synthetic.seismic(101 + n) for n, name in enumerate(names)}
    sheets["Data"] = synthetic.cpt_sheet_with_an_estimate()

    database = one_record(tmp_path, sheets)

    stored = rows(
        database,
        "SELECT p.source_sheet, MIN(m.velocity_m_per_s), COUNT(*) "
        "FROM velocityprofile p JOIN velocitymeasurements m USING (velocity_id) "
        "GROUP BY p.velocity_id ORDER BY p.velocity_id",
    )
    assert stored == [(name, 101.0 + n, 3) for n, name in enumerate(names)]


def test_two_tables_in_the_same_column_keep_their_own_readings(tmp_path: Path) -> None:
    stacked = [*synthetic.seismic(101), *synthetic.seismic(102)]

    database = one_record(tmp_path, {"Seismic": stacked})

    assert rows(
        database,
        "SELECT velocity_id, velocity_m_per_s FROM velocitymeasurements "
        "ORDER BY measurement_id",
    ) == [(1, 101.0), (1, 180.0), (1, 210.0), (2, 102.0), (2, 180.0), (2, 210.0)]


def test_profiles_are_loaded_beside_a_file_that_could_not_be_read(
    tmp_path: Path,
) -> None:
    (tmp_path / "files" / "5").mkdir(parents=True)
    (tmp_path / "files" / "5" / "SCPT_5_Raw00.xlsx").write_bytes(b"PK\x03\x04 no")

    database = one_record(tmp_path, {"Seismic": synthetic.SEISMIC})

    assert rows(database, "SELECT COUNT(*) FROM velocityprofile") == [(1,)]
    assert rows(database, "SELECT COUNT(*) FROM velocitymeasurements") == [(3,)]


def test_a_profile_whose_readings_are_not_all_there_is_refused(tmp_path: Path) -> None:
    one_record(tmp_path, {"Seismic": synthetic.SEISMIC})
    readings = tmp_path / "velocity_measurements.csv"
    readings.write_text("\n".join(readings.read_text().splitlines()[:-1]) + "\n")

    with pytest.raises(ValueError, match=r"SCPT_5_Raw01\.xlsx.*2 readings.*report.* 3"):
        load(tmp_path)


def test_a_record_with_only_a_profile_has_the_type_the_index_gives_it(
    tmp_path: Path,
) -> None:
    index = pd.DataFrame(
        {
            "nzgd_id": [5, 6],
            "Type": ["SCP", "RC"],
            "InvestigationId": ["sCPT 5", "Crosshole 6"],
            "Latitude": [-43.5, -43.6],
            "Longitude": [172.6, 172.7],
            "CreatedOn": ["2020-01-02", "2021-03-04"],
            "LastModifiedOn": ["2022-01-02", "2022-03-04"],
            "region": ["Region A"] * 2,
            "district": ["District A"] * 2,
            "city": ["City A"] * 2,
            "suburb": ["Suburb A"] * 2,
            "model_gwl_westerhoff_2018_m": [1.0, 2.0],
            "model_gwl_nlm_2025_m": [1.5, 2.5],
            "model_gwl_nlm_2025_stddev_m": [0.1, 0.2],
            "model_vs30_foster_2019_m_per_s": [200.0, 250.0],
            "model_vs30_stddev_foster_2019_ln": [0.3, 0.35],
        }
    )
    index.to_csv(tmp_path / "index.csv", index=False)
    for record_id in (5, 6):
        synthetic.write_workbook(
            tmp_path / "files" / str(record_id) / "Raw01.xlsx", {"S": synthetic.SEISMIC}
        )
    run.extract_velocity_profiles(
        tmp_path / "index.csv",
        tmp_path / "files",
        tmp_path / "velocity_columns.csv",
        tmp_path / "velocity_measurements.csv",
        PARAMETERS,
        1,
    )
    create_database(tmp_path / "main.db", index)
    database = load(tmp_path)

    load_records(database, tmp_path / "index.csv")

    types = (
        "SELECT r.nzgd_id, t.value FROM nzgdrecord r JOIN type t ON t.id = r.type_id"
    )
    assert rows(database, types + " ORDER BY r.nzgd_id") == [(5, "CPT"), (6, "BH")]


def test_an_index_whose_ids_read_as_decimals_still_matches_its_profiles(
    tmp_path: Path,
) -> None:
    one_record(tmp_path, {"Seismic": synthetic.SEISMIC})
    index = pd.read_csv(tmp_path / "index.csv")
    # An index whose ID column holds a gap is written with decimal IDs.
    index["nzgd_id"] = index["nzgd_id"].astype(float)
    pd.concat([index, index.assign(nzgd_id=float("nan"))]).to_csv(
        tmp_path / "index.csv", index=False
    )
    assert "5.0" in (tmp_path / "index.csv").read_text()

    database = load(tmp_path)

    assert rows(database, "SELECT nzgd_id FROM velocityprofile") == [(5,)]


def test_a_profile_carries_the_comment_of_its_workbook(tmp_path: Path) -> None:
    one_record(tmp_path, synthetic.CROSSHOLE)

    database = load(tmp_path)

    assert rows(
        database, "SELECT wave_type, source_column, source_note FROM velocityprofile"
    ) == [
        ("P", "S-R1 p-wave | (m/s)", synthetic.CROSSHOLE_COMMENT),
        ("S", "S-R1 s-wave | (m/s)", synthetic.CROSSHOLE_COMMENT),
    ]


def test_a_report_written_before_comments_were_read_still_loads(
    tmp_path: Path,
) -> None:
    one_record(tmp_path, synthetic.CROSSHOLE)
    report = pd.read_csv(tmp_path / "velocity_columns.csv", dtype=str)
    report.drop(columns="source_note").to_csv(
        tmp_path / "velocity_columns.csv", index=False
    )

    database = load(tmp_path)

    assert rows(database, "SELECT source_note FROM velocityprofile") == [(None,)] * 2


def test_loading_again_replaces_what_was_loaded(extracted: Path) -> None:
    database = load(extracted)
    report = pd.read_csv(extracted / "velocity_columns.csv")
    report[report["nzgd_id"] == 9].to_csv(
        extracted / "velocity_columns.csv", index=False
    )

    load(extracted)

    assert [row[:2] for row in rows(database, PROFILES)] == [(1, 9), (2, 9)]
    assert {row[0] for row in rows(database, MEASUREMENTS)} == {1, 2}
    assert len(rows(database, MEASUREMENTS)) == 4


def test_a_run_that_found_nothing_loads_nothing(extracted: Path) -> None:
    for name, columns in (
        ("velocity_columns.csv", run.COLUMN_REPORT_COLUMNS),
        ("velocity_measurements.csv", run.MEASUREMENT_COLUMNS),
    ):
        (extracted / name).write_text(",".join(columns) + "\n")

    database = load(extracted)

    assert rows(database, PROFILES) == []
    assert rows(database, MEASUREMENTS) == []
