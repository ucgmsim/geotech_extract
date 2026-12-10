"""The summary: one row for each record of the index, from the databases."""

import csv
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from geotech_extract import read, summary
from geotech_extract.config import load_defaults
from geotech_extract.curate import run
from geotech_extract.db import shape, site_context
from geotech_extract.db.records import RecordRef
from geotech_extract.fileio import sha256_file
from geotech_extract.parameters import curation_parameters
from tests.curate.making import BUILD, DEPTHS, Extracted, trace
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    DILATOMETER,
    DILATOMETER_AGS,
    NO_FILES,
    PDF_BOREHOLE,
    SEISMIC_ONLY,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

COLUMNS = [
    "source_record_id",
    "record_id",
    "availability",
    "source_status",
    "merged_into_source_record_id",
    "source_type",
    "investigation_name",
    "latitude",
    "longitude",
    "investigation_date",
    "sounding_count",
    "borehole_count",
    "vs_profile_count",
    "vp_profile_count",
    "dilatometer_test_count",
    "min_depth_m",
    "max_depth_m",
    "measured_gwl_m",
    "measured_gwl_kind",
    "assumed_gwl_m",
    "assumed_gwl_kind",
    "collapse_depth_m",
    "predrill_depth_m",
    "cone_area_ratio",
    "termination_class",
    "termination_as_written",
    "hammer_efficiency_percent",
    "borehole_diameter_mm",
    "casing_diameter_mm",
    "borehole_measured_gwl_m",
    "source_files",
    "region",
    "district",
    "city",
    "suburb",
    "westerhoff_2018_gwl",
    "nlm_2025_gwl",
    "nlm_2025_gwl_stddev",
    "foster_2019_vs30",
    "foster_2019_vs30_stddev",
    "TypeDisplay",
    "Northings",
    "Eastings",
    "EpsgCode",
    "FinalDepth",
    "GroundLevel",
    "MethodOfGroundLevel",
    "MethodOfGroundLevelDisplay",
    "HasGroundImprovementConducted",
    "HasReportedIssues",
    "ElevationDatum",
    "ElevationDatumDisplay",
    "Remarks",
    "LocationDescription",
    "MethodOfLocation",
    "MethodOfLocationDisplay",
    "ProjectId",
    "EndDate",
    "nztm_y",
    "nztm_x",
]
SETTINGS = curation_parameters(load_defaults()["parameters"])


@pytest.fixture
def table(built: SimpleNamespace, tmp_path: Path) -> pd.DataFrame:
    """Write the summary of the synthetic workspace and read it back."""
    path = tmp_path / "reports" / "record_summary.csv"
    rows = summary.write_summary(
        built.curated, built.site_context, built.record_index, path
    )
    frame = pd.read_csv(path)
    assert rows == len(frame)
    return frame.set_index("source_record_id", drop=False)


def _given(row: pd.Series) -> dict[str, object]:
    """Give what a row of the summary holds, without its empty cells."""
    return {str(name): value for name, value in row.items() if not pd.isna(value)}


def test_every_record_of_the_index_has_a_row(table: pd.DataFrame) -> None:
    assert table["source_record_id"].tolist() == [
        CPT,
        CPT_COPY,
        AGS_BOREHOLE,
        PDF_BOREHOLE,
        NO_FILES,
        SEISMIC_ONLY,
        DILATOMETER,
        DILATOMETER_AGS,
    ]
    # The two dilatometer records of the workspace have no file.
    assert table["availability"].tolist() == [
        "has data",
        "merged",
        "has data",
        "has data",
        "no data",
        "has data",
        "no data",
        "no data",
    ]
    assert set(table["source_status"]) == {"listed"}
    # The record that no file gave data of was never numbered.
    assert pd.isna(table.loc[NO_FILES, "record_id"])
    assert table["record_id"].notna().sum() == 5
    assert table.loc[NO_FILES, "TypeDisplay"] == "Cone Penetration Test"
    assert table.loc[NO_FILES, "source_type"] == "SCP"
    assert table.loc[NO_FILES, "investigation_name"] == "CPT 5"
    counts = [
        "sounding_count",
        "borehole_count",
        "vs_profile_count",
        "vp_profile_count",
        "dilatometer_test_count",
    ]
    assert table.loc[NO_FILES, counts].tolist() == [0, 0, 0, 0, 0]


def test_the_columns_are_these_in_this_order(table: pd.DataFrame) -> None:
    assert list(table.columns) == COLUMNS
    assert COLUMNS[35:40] == [model.name for model in shape.MODELS]


def test_a_record_with_data_says_what_it_holds(
    built: SimpleNamespace, table: pd.DataFrame
) -> None:
    sounding = _given(table.loc[CPT])
    carried = {
        name for name in sounding if name[0].isupper() or name.startswith("nztm")
    }

    assert {name: sounding[name] for name in sounding if name not in carried} == {
        "source_record_id": CPT,
        "record_id": 10_000_001,
        "availability": "has data",
        "source_status": "listed",
        "source_type": "SCP",
        "investigation_name": "CPT 1",
        "latitude": -43.5,
        "longitude": 172.5,
        "sounding_count": 1,
        "borehole_count": 0,
        "vs_profile_count": 1,
        "vp_profile_count": 0,
        "dilatometer_test_count": 0,
        "min_depth_m": 0.02,
        "max_depth_m": 0.8,
        "measured_gwl_m": 1.5,
        "measured_gwl_kind": "stated",
        "assumed_gwl_m": 2.0,
        "assumed_gwl_kind": "assumed",
        "termination_class": "target depth",
        "termination_as_written": "Target Depth reached",
        "source_files": "CPT_1_Raw01.xlsx; SCPT_1_Raw02.xlsx",
        "region": sounding["region"],
        "district": sounding["district"],
        "city": sounding["city"],
        "suburb": sounding["suburb"],
        "westerhoff_2018_gwl": 1.0,
        "nlm_2025_gwl": 2.0,
        "nlm_2025_gwl_stddev": 3.0,
        "foster_2019_vs30": 400.0,
        "foster_2019_vs30_stddev": 0.5,
    }
    borehole = table.loc[AGS_BOREHOLE]
    assert borehole[
        [
            "sounding_count",
            "borehole_count",
            "hammer_efficiency_percent",
            "borehole_diameter_mm",
            "casing_diameter_mm",
            "borehole_measured_gwl_m",
            "source_files",
        ]
    ].tolist() == [0, 1, 72.0, 100.0, 125.0, 2.5, "Borehole_3.ags"]
    assert pd.isna(borehole["measured_gwl_m"])
    assert table.loc[PDF_BOREHOLE, "source_files"] == "log_4.pdf"
    seismic = table.loc[SEISMIC_ONLY]
    assert seismic[["sounding_count", "vs_profile_count"]].tolist() == [0, 1]
    assert seismic["source_files"] == "SCPT_6_Raw02.xlsx"
    # What the summary says of a record is what the database says of it.
    connection = sqlite3.connect(built.curated)
    for number, record_id, source_type, name, latitude, longitude in connection.execute(
        "select source_record_id, record_id, source_type, investigation_name,"
        " latitude, longitude from record"
    ):
        row = table.loc[int(number)]
        assert row[
            ["record_id", "source_type", "investigation_name", "latitude", "longitude"]
        ].tolist() == [record_id, source_type, name, latitude, longitude]
    connection.close()


def test_a_merged_record_names_its_survivor_and_holds_nothing(
    table: pd.DataFrame,
) -> None:
    merged = table.loc[CPT_COPY]

    assert merged["availability"] == "merged"
    assert merged["merged_into_source_record_id"] == CPT
    assert merged["record_id"] == 10_000_002
    assert merged[
        ["sounding_count", "borehole_count", "vs_profile_count", "vp_profile_count"]
    ].tolist() == [0, 0, 0, 0]
    assert (
        merged[["max_depth_m", "measured_gwl_m", "termination_class", "source_files"]]
        .isna()
        .all()
    )
    # Its own name and place stay.
    assert merged["investigation_name"] == "CPT 2"
    assert table["merged_into_source_record_id"].notna().sum() == 1


def test_the_place_names_and_models_are_from_the_site_context(
    built: SimpleNamespace, table: pd.DataFrame
) -> None:
    connection = sqlite3.connect(built.site_context)
    names = {
        row[0]: row[1:]
        for row in connection.execute(
            "select record_id, region, district, city, suburb from record_place_name"
        )
    }
    values = {
        row[0]: row[1:]
        for row in connection.execute("select * from record_model_values")
    }
    connection.close()
    models = [model.name for model in shape.MODELS]

    assert len(names) == 4
    assert len(values) == 5
    for _, row in table.iterrows():
        of_the_names = [
            None if pd.isna(value) else value
            for value in row[["region", "district", "city", "suburb"]]
        ]
        of_the_models = [None if pd.isna(value) else value for value in row[models]]
        known = None if pd.isna(row["record_id"]) else int(row["record_id"])
        assert of_the_names == list(names.get(known, (None,) * 4))
        assert of_the_models == list(values.get(known, (None,) * 5))
    # The merged record is in the site context, and the record without data
    # is not.
    assert table.loc[CPT_COPY, "foster_2019_vs30"] == 400.0
    assert pd.isna(table.loc[NO_FILES, "foster_2019_vs30"])


# ------------------------------------------------- databases made by hand


class Made:
    """A curated database, its site context and an index, made row by row."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.extracted = Extracted(folder)
        self.records: dict[int, int] = {}
        self.index_rows: list[dict[str, object]] = []

    def record(self, number: int, state: str = "Published", **given: object) -> int:
        """Add a record to the index and to the database."""
        record_id = self.extracted.record(number, **given)  # ty: ignore[invalid-argument-type]
        self.records[number] = record_id
        self.listed(number, state)
        return record_id

    def listed(self, number: int, state: str = "Published") -> None:
        """Add a record to the index only."""
        self.index_rows.append(
            {
                "nzgd_id": number,
                "State": state,
                "InvestigationId": "CPT-01",
                "Type": "SCP",
                "TypeDisplay": "Cone Penetration Test",
                "Latitude": -43.5,
                "Longitude": 172.6,
                "EndDate": "2017-04-28T00:00:00+12:00",
                "CreatedOn": "2019-03-01T10:00:00.0000000Z",
                "LastModifiedOn": "2019-03-01T10:00:00.0000000Z",
                "region": "Canterbury",
                "district": "unclassified",
                "city": "unclassified",
                "suburb": "unclassified",
                "position_origin": "listed latitude and longitude",
            }
        )

    def summary(self) -> pd.DataFrame:
        """Curate, write the site context and the summary, and read it.

        The database is said to be built from the index written.
        """
        index = pd.DataFrame(self.index_rows)
        index_path = self.folder / "index.csv"
        index.to_csv(index_path, index=False)
        connection = self.extracted.connection
        connection.executemany(
            "insert into id_registry (kind, id, source, source_record_id,"
            " reading_key, first_build_id, last_build_id)"
            " values ('record', ?, 'nzgd', ?, '[]', 'b1', 'b1')",
            [(record_id, str(number)) for number, record_id in self.records.items()],
        )
        connection.execute(
            "update build_info set catalog = ?",
            (f"index.csv sha256:{sha256_file(index_path)}",),
        )
        connection.commit()
        connection.close()
        curated = self.folder / "curated.db"
        run.curate(
            self.extracted.path,
            curated,
            self.folder / "reports",
            SETTINGS,
            "0.9.0",
            "a",
        )
        context = self.folder / "site_context.db"
        site_context.build(
            context,
            index,
            {
                number: RecordRef(record_id, ("nzgd", str(number), ""))
                for number, record_id in self.records.items()
            },
            {},
            BUILD,
        )
        path = self.folder / "summary.csv"
        summary.write_summary(curated, context, index_path, path)
        return pd.read_csv(path).set_index("source_record_id", drop=False)


@pytest.fixture
def made(tmp_path: Path) -> Made:
    return Made(tmp_path)


def test_a_rejected_record_says_so(made: Made) -> None:
    """Record 11 holds only a flat trace; 12 is no longer listed and has no data."""
    seven = made.record(7)
    made.extracted.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    eleven = made.record(11, latitude=-38.0)
    flat = [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS]
    made.extracted.sounding(eleven, "CPT_11.csv", None, flat)
    made.listed(12, state="no_longer_in_nzgd")

    table = made.summary()

    assert table["availability"].to_dict() == {
        7: "has data",
        11: "rejected",
        12: "no data",
    }
    assert table["source_status"].to_dict() == {
        7: "listed",
        11: "listed",
        12: "no longer listed",
    }
    rejected = table.loc[11]
    assert rejected["record_id"] == eleven
    assert rejected["sounding_count"] == 0
    assert pd.isna(rejected["max_depth_m"])
    assert pd.isna(rejected["source_files"])
    assert pd.isna(table.loc[12, "record_id"])


def test_a_record_the_build_never_read_has_a_row_whatever_the_index_says_of_it(
    made: Made,
) -> None:
    """Record 12 is in a state not known, 13 has times without an offset."""
    seven = made.record(7)
    made.extracted.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    made.listed(12, state="Draft")
    made.listed(13)
    made.index_rows[-1].update(
        CreatedOn="2020-01-03T04:05:06.789", LastModifiedOn="2020-01-03T04:05:06.789"
    )

    table = made.summary()

    assert table["availability"].to_dict() == {
        7: "has data",
        12: "no data",
        13: "no data",
    }
    # The summary shows no time of a record; a state not known gives no
    # status, and the rest of what the index says.
    assert table["source_status"].fillna("").to_dict() == {
        7: "listed",
        12: "",
        13: "listed",
    }
    for number in (12, 13):
        assert _given(table.loc[number])["source_type"] == "SCP"
        assert _given(table.loc[number])["investigation_date"] == "2017-04-28"
        assert _given(table.loc[number])["latitude"] == -43.5


def test_the_files_of_a_borehole_are_those_of_its_reading_tests_and_layers(
    made: Made,
) -> None:
    """Record 7's AGS file has layers and no test, its PDF log the tests.

    Record 8's AGS file has tests and no layer; record 9's has the same
    tests and the layers, and is merged into 8: the layers of 8's borehole
    are those of 9's file, which is named with the record that holds them.
    """
    seven = made.record(7, source_type="BH")
    made.extracted.borehole(seven, "AGS", layers=[(0.0, 2.0, ["sand"])], file="7.ags")
    made.extracted.borehole(
        seven, "PDF", tests=[(1.5, "12"), (3.0, "20")], file="7_log.pdf"
    )
    eight = made.record(8, source_type="BH")
    made.extracted.borehole(eight, "AGS", tests=[(1.5, "9"), (3.0, "11")], file="8.ags")
    nine = made.record(9, source_type="BH")
    made.extracted.borehole(
        nine,
        "AGS",
        tests=[(1.5, "9"), (3.0, "11")],
        layers=[(0.0, 2.0, ["sand"])],
        file="9.ags",
    )

    table = made.summary()

    assert table["availability"].to_dict() == {
        7: "has data",
        8: "has data",
        9: "merged",
    }
    assert table["source_files"].fillna("").to_dict() == {
        7: "7.ags; 7_log.pdf",
        8: "8.ags; 9.ags",
        9: "",
    }


def test_a_record_whose_borehole_holds_only_a_hammer_efficiency_has_data(
    made: Made,
) -> None:
    """A figure its file states is data of the record, as a CPT sheet's is."""
    seven = made.record(7, source_type="BH")
    made.extracted.borehole(seven, "PDF", efficiency=78.0, file="7_log.pdf")

    table = made.summary()

    assert _given(table.loc[7]) | {"record_id": None} == _given(table.loc[7]) | {
        "record_id": None,
        "availability": "has data",
        "borehole_count": 1,
        "sounding_count": 0,
        "hammer_efficiency_percent": 78.0,
        "source_files": "7_log.pdf",
    }
    assert "min_depth_m" not in _given(table.loc[7])


DILATOMETER_READINGS = [
    (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
    (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
]


def test_a_record_with_nothing_but_a_dilatometer_test_has_data(made: Made) -> None:
    """Record 7 holds one test in two of its files; 8 a flat trace and a test."""
    seven = made.record(7, source_type="DMT")
    made.extracted.dilatometer(seven, "SDMT_7_Raw01.xlsx", DILATOMETER_READINGS)
    made.extracted.dilatometer(seven, "SDMT_7_Raw02.xlsx", DILATOMETER_READINGS)
    eight = made.record(8, latitude=-38.0)
    flat = [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS]
    made.extracted.sounding(eight, "CPT_8.csv", None, flat)
    made.extracted.dilatometer(eight, "SDMT_8_Raw01.xlsx", DILATOMETER_READINGS[:1])

    table = made.summary()

    assert table["availability"].to_dict() == {7: "has data", 8: "has data"}
    assert table["dilatometer_test_count"].to_dict() == {7: 1, 8: 1}
    assert table["sounding_count"].to_dict() == {7: 0, 8: 0}
    assert table["source_files"].to_dict() == {
        7: "SDMT_7_Raw01.xlsx",
        8: "SDMT_8_Raw01.xlsx",
    }
    assert table.loc[7, "record_id"] == seven


def test_the_dilatometer_tests_of_a_merged_record_are_counted_with_its_survivor(
    made: Made,
) -> None:
    """Records 8 and 9 hold the same sounding; 8 also holds a dilatometer test."""
    eight = made.record(8)
    made.extracted.sounding(eight, "CPT_8.csv", None, trace(DEPTHS))
    made.extracted.dilatometer(eight, "SDMT_8_Raw01.xlsx", DILATOMETER_READINGS)
    nine = made.record(9)
    made.extracted.sounding(nine, "CPT_9.csv", None, trace(DEPTHS))
    made.extracted.sounding(nine, "CPT_9_b.csv", None, trace(DEPTHS, 5.0))

    table = made.summary()

    assert table["availability"].to_dict() == {8: "merged", 9: "has data"}
    assert table["dilatometer_test_count"].to_dict() == {8: 0, 9: 1}
    assert "SDMT_8_Raw01.xlsx" in table.loc[9, "source_files"]


def test_the_values_of_a_record_are_chosen_among_its_soundings(made: Made) -> None:
    """Three soundings of one record state their predrill depths."""
    seven = made.record(7)
    for file, factor, depth in (
        ("a.csv", 1.0, 0.8),
        ("b.csv", 2.0, 1.2),
        ("c.csv", 3.0, 1.2),
    ):
        made.extracted.sounding(
            seven, file, None, trace(DEPTHS, factor), predrill_depth_m=depth
        )
        made.extracted.finding(seven, file, None, "predrill depth", depth, "stated")
    eight = made.record(8, latitude=-41.0)
    for file, factor, depth in (("d.csv", 4.0, 0.0), ("e.csv", 5.0, 1.5)):
        made.extracted.sounding(
            eight, file, None, trace(DEPTHS, factor), predrill_depth_m=depth
        )
        made.extracted.finding(eight, file, None, "predrill depth", depth, "stated")

    table = made.summary()

    assert table["sounding_count"].to_dict() == {7: 3, 8: 2}
    # The depth that most of the soundings state; and a depth before a 0.
    assert table["predrill_depth_m"].to_dict() == {7: 1.2, 8: 1.5}
    assert table.loc[7, "source_files"] == "a.csv; b.csv; c.csv"
    assert table.loc[7, ["min_depth_m", "max_depth_m"]].tolist() == [0.1, 4.0]


def test_a_record_without_a_sounding_gives_what_its_files_state(made: Made) -> None:
    """The trace of record 9 was not read; a sheet of its file states two values."""
    nine = made.record(9)
    made.extracted.finding(nine, "CPT_9.xls", "Setup", "predrill depth", 1.2, "stated")
    made.extracted.finding(
        nine, "CPT_9.xls", "Setup", "groundwater level", 2.4, "measured"
    )
    seven = made.record(7, latitude=-41.0)
    made.extracted.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    # A sheet beside the sounding of record 7 states a level that the
    # sounding's own file does not.
    made.extracted.finding(
        seven, "CPT_7.xls", "Setup", "groundwater level", 1.1, "measured"
    )

    table = made.summary()

    without = table.loc[9]
    assert without["availability"] == "has data"
    assert without["sounding_count"] == 0
    assert without[
        ["predrill_depth_m", "measured_gwl_m", "measured_gwl_kind"]
    ].tolist() == [
        1.2,
        2.4,
        "measured",
    ]
    assert pd.isna(without["max_depth_m"])
    assert without["source_files"] == "CPT_9.xls"
    # Curation gave the sounding the level of the record; the summary agrees.
    assert table.loc[7, ["measured_gwl_m", "measured_gwl_kind"]].tolist() == [
        1.1,
        "measured",
    ]
    assert table.loc[7, "source_files"] == "CPT_7.csv; CPT_7.xls"


def test_the_summary_and_curation_differ_also_where_records_were_merged(
    made: Made,
) -> None:
    """Three more cases in which the summary gives another value than curation.

    The same two rules as in the test above, and the same ruling: this test
    holds the behaviour as it is today, and section 11 of
    ``docs/tasks/trace-a-value.md`` describes it. If the owner changes either
    rule, change this test with it: a failure here is no reason to keep the
    rule.

    Record 2 has two soundings: P states a level of 2.0 (stated), Q states
    none, and a sheet of values in a third file states 3.0 (measured).
    Record 4 holds the sounding of record 3 again, and is merged into it;
    record 3's sounding states 2.5 (stated), and a sheet of values of record
    4 states 4.0 (measured). Record 6 holds the sounding of record 5 again,
    and is merged into it; the copy of record 6 itself states 4.0
    (measured).
    """
    level = "groundwater level"
    two = made.record(2, latitude=-43.0)
    p = made.extracted.sounding(
        two,
        "P.csv",
        None,
        trace(DEPTHS, 3.0),
        measured_gwl_m=2.0,
        measured_gwl_kind="stated",
    )
    made.extracted.link(
        "cpt", p, made.extracted.finding(two, "P.csv", None, level, 2.0, "stated")
    )
    q = made.extracted.sounding(two, "Q.csv", None, trace(DEPTHS, 7.0))
    made.extracted.finding(two, "N2.xlsx", "Notes", level, 3.0, "measured")
    # Records 3 and 4: one sounding twice; a sheet of values of record 4.
    three = made.record(3, latitude=-41.0)
    c3 = made.extracted.sounding(
        three,
        "C3.csv",
        None,
        trace(DEPTHS, 2.0),
        measured_gwl_m=2.5,
        measured_gwl_kind="stated",
    )
    made.extracted.link(
        "cpt", c3, made.extracted.finding(three, "C3.csv", None, level, 2.5, "stated")
    )
    four = made.record(4, latitude=-41.0)
    c4 = made.extracted.sounding(four, "C4.csv", None, trace(DEPTHS, 2.0))
    made.extracted.finding(four, "N4.xlsx", "Notes", level, 4.0, "measured")
    # Records 5 and 6: one sounding twice; the copy of record 6 states 4.0.
    five = made.record(5, latitude=-39.0)
    c5 = made.extracted.sounding(
        five,
        "C5.csv",
        None,
        trace(DEPTHS, 5.0),
        measured_gwl_m=2.5,
        measured_gwl_kind="stated",
    )
    made.extracted.link(
        "cpt", c5, made.extracted.finding(five, "C5.csv", None, level, 2.5, "stated")
    )
    six = made.record(6, latitude=-39.0)
    c6 = made.extracted.sounding(
        six,
        "C6.csv",
        None,
        trace(DEPTHS, 5.0),
        measured_gwl_m=4.0,
        measured_gwl_kind="measured",
    )
    made.extracted.link(
        "cpt", c6, made.extracted.finding(six, "C6.csv", None, level, 4.0, "measured")
    )

    table = made.summary()

    connection = sqlite3.connect(made.folder / "curated.db")
    try:
        # Q stays empty: the sheet of values of the third file is weighed
        # with no sounding, and in a record of several soundings record_wide
        # weighs no sheet of values. Each sounding that stands keeps its own.
        assert connection.execute(
            "select cpt_id, record_id, measured_gwl_m, measured_gwl_kind"
            " from cpt order by cpt_id"
        ).fetchall() == [
            (p, two, 2.0, "stated"),
            (q, two, None, None),
            (c3, three, 2.5, "stated"),
            (c5, five, 2.5, "stated"),
        ]
        assert connection.execute(
            "select merged_record_id, into_record_id, rule from merged_record"
            " order by merged_record_id"
        ).fetchall() == [
            (four, three, "identical readings"),
            (six, five, "identical readings"),
        ]
        assert connection.execute(
            "select merged_test_id, into_test_id, rule from merged_test"
            " order by merged_test_id"
        ).fetchall() == [
            (c4, c3, "same test in a merged record"),
            (c6, c5, "same test in a merged record"),
        ]
        assert connection.execute(
            "select v.test_id, f.value from value_source v"
            " join finding f using (finding_id) order by v.test_id"
        ).fetchall() == [(p, 2.0), (c3, 2.5), (c5, 2.5)]
    finally:
        connection.close()
    with (made.folder / "reports" / "value_conflicts.csv").open() as file:
        conflicts = {
            row["source_record_id"]: (
                row["column"],
                row["values"],
                row["cpt_id"],
                row["kept"],
                row["why"],
            )
            for row in csv.DictReader(file)
        }
    # Record 2 has no row: curation weighed its sheet of values with no
    # sounding.
    assert conflicts == {
        "3": (
            "measured_gwl_m",
            "2.5; 4.0",
            "",
            "",
            "the sheets of the sounding differ: none of them is given the value",
        ),
        "5": (
            "measured_gwl_m",
            "2.5; 4.0",
            str(c5),
            "2.5",
            (
                "a sounding keeps what it states; a copy of another record gives it"
                " only what it states none of"
            ),
        ),
    }
    # The summary takes the 3.0 of record 2's sheet of values, and weighs
    # neither the sheet of values of record 4 nor the sheet of the copy of
    # record 6.
    assert table.loc[[2, 3, 5], "measured_gwl_m"].tolist() == [3.0, 2.5, 2.5]
    assert table.loc[[2, 3, 5], "measured_gwl_kind"].tolist() == [
        "measured",
        "stated",
        "stated",
    ]
    assert table.loc[[4, 6], "availability"].tolist() == ["merged", "merged"]
    # read.findings lists the 4.0 of each, under the merged record.
    con = read.open_database(made.folder / "curated.db")
    try:
        for number, stands, merged in ((3, three, four), (5, five, six)):
            found = read.findings(con, source_record_id=number)
            assert found[["record_id", "value", "is_chosen"]].values.tolist() == [
                [stands, 2.5, 1],
                [merged, 4.0, 0],
            ]
    finally:
        con.close()


def test_a_sounding_keeps_a_value_that_an_earlier_step_of_curation_gave_it(
    made: Made,
) -> None:
    """Four cases in which a step of curation gives a sounding its value.

    The test holds, for each case, the value in ``cpt``, the rows of
    ``value_conflicts.csv`` and the summary's value, as the code behaves
    today. Sections 9 and 11 of ``docs/tasks/trace-a-value.md`` say what
    happens in these cases: if this test fails, read them again. If the
    owner changes a rule, change this test with it: a failure here is no
    reason to keep the rule.

    Record 1 holds one sounding three times: A, which stands, states no
    level; B states 3.0 (measured); C states 2.0 (stated). Record 3 holds
    the sounding P of record 2 again, and is merged into it: P states no
    level, its copy states 4.0 (measured), and a sheet of values of record 3
    states 5.0 (stated). Record 4 has one sounding D, whose own sheet states
    2.0 (stated); a sheet of its file states 3.0 (measured), and a sheet of
    another file 4.0 (stated). Record 5 holds one sounding twice: G, which
    stands, states no level, and its copy 3.0 (measured); record 6 holds it
    again, states 4.0 (measured), and is merged into record 5.
    """
    level = "groundwater level"

    def sounding(
        record: int,
        file: str,
        factor: float,
        value: float | None = None,
        kind: str = "",
    ) -> int:
        """Add a sounding, and the finding of its level if it states one."""
        if value is None:
            return made.extracted.sounding(record, file, None, trace(DEPTHS, factor))
        added = made.extracted.sounding(
            record,
            file,
            None,
            trace(DEPTHS, factor),
            measured_gwl_m=value,
            measured_gwl_kind=kind,
        )
        made.extracted.link(
            "cpt", added, made.extracted.finding(record, file, None, level, value, kind)
        )
        return added

    one = made.record(1)
    a = sounding(one, "A.csv", 1.0)
    sounding(one, "B.csv", 1.0, 3.0, "measured")
    sounding(one, "C.csv", 1.0, 2.0, "stated")
    two = made.record(2, latitude=-43.0)
    p = sounding(two, "P.csv", 3.0)
    three = made.record(3, latitude=-43.0)
    sounding(three, "Q.csv", 3.0, 4.0, "measured")
    made.extracted.finding(three, "N3.xlsx", "Notes", level, 5.0, "stated")
    four = made.record(4, latitude=-41.0)
    d = made.extracted.sounding(
        four,
        "D.xlsx",
        "Data",
        trace(DEPTHS, 2.0),
        measured_gwl_m=2.0,
        measured_gwl_kind="stated",
    )
    made.extracted.link(
        "cpt", d, made.extracted.finding(four, "D.xlsx", "Data", level, 2.0, "stated")
    )
    made.extracted.finding(four, "D.xlsx", "Header", level, 3.0, "measured")
    made.extracted.finding(four, "N4.xlsx", "Notes", level, 4.0, "stated")
    five = made.record(5, latitude=-37.0)
    g = sounding(five, "G1.csv", 4.0)
    sounding(five, "G2.csv", 4.0, 3.0, "measured")
    six = made.record(6, latitude=-37.0)
    sounding(six, "G3.csv", 4.0, 4.0, "measured")

    table = made.summary()

    connection = sqlite3.connect(made.folder / "curated.db")
    try:
        # A takes the cluster's 3.0; P the 4.0 of its copy in record 3; D
        # the cluster's 3.0 in place of its own 2.0; G the cluster's 3.0,
        # which it keeps over the 4.0 of its copy in record 6.
        assert connection.execute(
            "select cpt_id, measured_gwl_m, measured_gwl_kind from cpt order by cpt_id"
        ).fetchall() == [
            (a, 3.0, "measured"),
            (p, 4.0, "measured"),
            (d, 3.0, "measured"),
            (g, 3.0, "measured"),
        ]
    finally:
        connection.close()
    by_rank = "a measured level before a derived one, and either before a stated one"
    not_given = "the sheets of the sounding differ: none of them is given the value"
    with (made.folder / "reports" / "value_conflicts.csv").open() as file:
        conflicts = sorted(
            (
                row["source_record_id"],
                row["values"],
                row["cpt_id"],
                row["kept"],
                row["why"],
            )
            for row in csv.DictReader(file)
        )
    assert conflicts == [
        ("1", "2.0; 3.0", str(a), "3.0", by_rank),
        # record_wide gives P nothing more: P keeps the 4.0 of the merge.
        ("2", "4.0; 5.0", "", "", not_given),
        ("4", "2.0; 3.0", str(d), "3.0", by_rank),
        # record_wide gives D nothing more: D keeps the cluster's 3.0.
        ("4", "3.0; 4.0", "", "", not_given),
        (
            "5",
            "3.0; 4.0",
            str(g),
            "3.0",
            (
                "a sounding keeps what it states; a copy of another record gives it"
                " only what it states none of"
            ),
        ),
    ]
    assert table.loc[[1, 2, 4, 5], "measured_gwl_m"].tolist() == [3.0, 4.0, 3.0, 3.0]
    assert set(table.loc[[1, 2, 4, 5], "measured_gwl_kind"]) == {"measured"}
    # The copy's 4.0 is in the summary of record 2 through P's value in cpt;
    # the summary names only P's file.
    assert table.loc[2, "source_files"] == "P.csv"


def test_the_files_of_the_tests_come_before_those_of_the_sheets(made: Made) -> None:
    """The files of a record: those of its tests, then those of its sheets.

    The sheet of values of record 7 is in a file that comes first in the
    order of the source; its file is still named after the sounding's.
    """
    seven = made.record(7)
    made.extracted.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    made.extracted.finding(
        seven, "A_7.xls", "Setup", "groundwater level", 1.1, "measured"
    )

    table = made.summary()

    assert table.loc[7, "source_files"] == "CPT_7.csv; A_7.xls"


def test_a_record_whose_soundings_have_no_depth_has_no_depth(made: Made) -> None:
    """A sounding of a trace without a depth has none: the database allows it."""
    seven = made.record(7)
    made.extracted.sounding(seven, "CPT_7.csv", None, trace(DEPTHS))
    made.summary()
    curated = made.folder / "curated.db"
    connection = sqlite3.connect(curated)
    connection.execute("update cpt set min_depth_m = null, max_depth_m = null")
    connection.commit()
    connection.close()
    path = made.folder / "summary.csv"

    summary.write_summary(
        curated, made.folder / "site_context.db", made.folder / "index.csv", path
    )

    row = pd.read_csv(path).set_index("source_record_id").loc[7]
    assert row["availability"] == "has data"
    assert row["sounding_count"] == 1
    assert pd.isna(row["min_depth_m"])
    assert pd.isna(row["max_depth_m"])


def test_a_value_of_a_sounding_that_was_left_out_is_not_the_records(made: Made) -> None:
    """Curation let go of the flat sounding, and of what its sheet states."""
    seven = made.record(7)
    made.extracted.sounding(seven, "a.csv", None, trace(DEPTHS))
    flat = [(depth, 0.0, 0.01 * depth, 0.1) for depth in DEPTHS]
    left_out = made.extracted.sounding(
        seven, "b.csv", None, flat, measured_gwl_m=1.5, measured_gwl_kind="measured"
    )
    made.extracted.finding(seven, "b.csv", None, "groundwater level", 1.5, "measured")
    # A build knows each reading by its file and sheet.
    made.extracted.connection.execute(
        "insert into id_registry (kind, id, source, source_record_id, reading_key,"
        " first_build_id, last_build_id)"
        " values ('cpt', ?, 'nzgd', '7', '[\"b.csv\", \"\", \"\"]', 'b1', 'b1')",
        (left_out,),
    )

    table = made.summary()

    row = table.loc[7]
    assert row["sounding_count"] == 1
    assert pd.isna(row["measured_gwl_m"])
    assert pd.isna(row["measured_gwl_kind"])
    assert row["source_files"] == "a.csv"


def test_the_summary_and_curation_choose_by_two_rules(made: Made) -> None:
    """Two cases in which the summary gives another value than curation keeps.

    The summary and curation follow two rules. Section 9 of
    ``docs/tasks/trace-a-value.md`` gives curation's. The summary chooses
    again among the record's own sheets, also those of a copy folded within
    the record, with no trace: section 11 describes it.

    This test holds the behaviour as it is today. Whether the summary
    should take curation's value is for the person who owns the data to
    decide; the test does not say that either rule is right. If the owner
    changes either rule, change this test with it: a failure here is no
    reason to keep the rule.

    Record 1 has one sounding that states a level of 2.0 (stated); a sheet
    of values in another file states 3.0 (measured). Record 2 has two
    copies of one sounding with predrill depths of 0 and 1.5; its trace
    reads firm ground above 1.5 m.
    """
    one = made.record(1)
    sounding = made.extracted.sounding(
        one,
        "CPT_1.csv",
        None,
        trace(DEPTHS),
        measured_gwl_m=2.0,
        measured_gwl_kind="stated",
    )
    made.extracted.link(
        "cpt",
        sounding,
        made.extracted.finding(
            one, "CPT_1.csv", None, "groundwater level", 2.0, "stated"
        ),
    )
    made.extracted.finding(
        one, "Notes_1.xlsx", "Notes", "groundwater level", 3.0, "measured"
    )
    two = made.record(2, latitude=-43.0)
    copies = []
    for file, depth in (("CPT_2a.csv", 0.0), ("CPT_2b.csv", 1.5)):
        copy = made.extracted.sounding(
            two, file, None, trace(DEPTHS, 3.0), predrill_depth_m=depth
        )
        made.extracted.link(
            "cpt",
            copy,
            made.extracted.finding(two, file, None, "predrill depth", depth, "stated"),
        )
        copies.append(copy)

    table = made.summary()

    connection = sqlite3.connect(made.folder / "curated.db")
    try:
        # What curation keeps: the sounding's own level, and the 0 of the
        # first copy, into which the second was folded.
        assert connection.execute(
            "select cpt_id, record_id, measured_gwl_m, measured_gwl_kind,"
            " predrill_depth_m from cpt order by cpt_id"
        ).fetchall() == [
            (sounding, one, 2.0, "stated", None),
            (copies[0], two, None, None, 0.0),
        ]
        assert connection.execute(
            "select merged_test_id, into_test_id, rule from merged_test"
        ).fetchall() == [(copies[1], copies[0], "same sounding in one record")]
        # Neither 3.0 nor 1.5 gave a value of a sounding.
        assert connection.execute(
            "select f.value from value_source v join finding f using (finding_id)"
            " order by f.value"
        ).fetchall() == [(0.0,), (2.0,)]
    finally:
        connection.close()
    with (made.folder / "reports" / "value_conflicts.csv").open() as file:
        conflicts = {
            row["source_record_id"]: (
                row["column"],
                row["values"],
                row["cpt_id"],
                row["kept"],
                row["why"],
            )
            for row in csv.DictReader(file)
        }
    assert conflicts == {
        "1": (
            "measured_gwl_m",
            "2.0; 3.0",
            "",
            "",
            "the sheets of the sounding differ: none of them is given the value",
        ),
        "2": (
            "predrill_depth_m",
            "0.0; 1.5",
            str(copies[0]),
            "0.0",
            (
                "a 0, or a predrill depth that the trace does not contradict, before"
                " a depth that it contradicts: the trace reads firm ground above this"
                " depth"
            ),
        ),
    }
    # What the summary gives: the measured 3.0 of the sheet of values, and the
    # 1.5 of the folded copy, whose sheet comes in with no trace.
    assert table.loc[1, ["measured_gwl_m", "measured_gwl_kind"]].tolist() == [
        3.0,
        "measured",
    ]
    assert table.loc[2, "predrill_depth_m"] == 1.5


def test_a_summary_is_not_made_of_another_database(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    path = tmp_path / "summary.csv"

    with pytest.raises(summary.SummaryError, match="as extracted"):
        summary.write_summary(
            built.as_extracted, built.site_context, built.record_index, path
        )
    with pytest.raises(summary.SummaryError, match="site context"):
        summary.write_summary(built.curated, built.curated, built.record_index, path)

    assert not path.exists()


@pytest.mark.parametrize("other", ["a record more", "a record moved"])
def test_an_index_other_than_the_one_the_database_was_built_from_is_refused(
    built: SimpleNamespace, tmp_path: Path, other: str
) -> None:
    """One made again since: a row would mix the database with another catalog.

    An index that lists every record the database holds, and more, or the
    same records otherwise, is not the one ``build_info.catalog`` names.
    """
    index = pd.read_csv(built.record_index)
    if other == "a record more":
        index = pd.concat([index, index.iloc[:1].assign(nzgd_id=99)])
    else:
        index.loc[index["nzgd_id"] == CPT, "Latitude"] += 0.5
    path = tmp_path / built.record_index.name
    index.to_csv(path, index=False)

    with pytest.raises(summary.SummaryError) as raised:
        summary.write_summary(
            built.curated, built.site_context, path, tmp_path / "summary.csv"
        )

    assert str(raised.value) == (
        f"{path} is not the record index that {built.curated} was built from (its"
        " build_info.catalog names that one by its SHA-256): build the databases"
        " again from this index (gex extract, gex build-db, gex curate)"
    )
    assert not (tmp_path / "summary.csv").exists()


def test_a_record_of_the_database_that_the_index_lacks_is_refused(
    built: SimpleNamespace, tmp_path: Path
) -> None:
    """The summary is of the index the databases were built from."""
    index = pd.read_csv(built.record_index)
    shorter = tmp_path / "index.csv"
    index[index["nzgd_id"] != AGS_BOREHOLE].to_csv(shorter, index=False)

    with pytest.raises(summary.SummaryError, match=f"{AGS_BOREHOLE}"):
        summary.write_summary(
            built.curated, built.site_context, shorter, tmp_path / "summary.csv"
        )

    assert not (tmp_path / "summary.csv").exists()
