"""The database is created and loaded from synthetic results in a temporary folder.

Every file has a name the old pipeline never used, so a function that still
took a path from the run settings would not find its input.
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import cpt_ids, orm
from geotech_extract.db.create import create_database
from geotech_extract.db.load_cpt import load_cpt, source_note_of
from geotech_extract.db.load_records import load_records
from geotech_extract.db.load_spt import load_spt

# The lifted code that numbers the CPT reports forks a pool of worker
# processes, which Python warns about in a process with several threads, as
# the test process is.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

TABLES = [
    "city",
    "cptgroundwaterlevelmethod",
    "cptmeasurements",
    "cptreport",
    "cpttovscorrelation",
    "cptvs30estimates",
    "densitymeasurements",
    "district",
    "nzgdrecord",
    "region",
    "soilmeasurements",
    "soilmeasurementsoiltype",
    "soiltypes",
    "sptmeasurements",
    "sptreport",
    "spttovs30hammertype",
    "spttovscorrelation",
    "sptvs30estimates",
    "suburb",
    "terminationreason",
    "type",
    "velocitymeasurements",
    "velocityprofile",
    "vstovs30correlation",
]


@dataclass(frozen=True)
class Results:
    """Where the synthetic inputs and the databases built from them are."""

    index: Path
    traces: Path
    supplemental_values: Path
    main_db: Path
    ags_db: Path
    pdf_db: Path


_VALUES_HEADER = (
    "nzgd_id,file_name,sheet_name,termination_reason,ground_water_level,"
    "gwl_method,tip_net_area_ratio,predrill_depth,assumed_ground_water_level,"
    "assumed_gwl_method,collapse_depth,termination_reason_as_written\n"
)


def _index() -> pd.DataFrame:
    """Six records: three CPTs, two boreholes and one with nothing extracted."""
    return pd.DataFrame(
        {
            "nzgd_id": [11, 12, 13, 21, 22, 30],
            "InvestigationId": ["CPT_11", "CPT_12", "CPT_13", "BH_21", "BH_22", "CPT_30"],
            "Latitude": [-43.5, -43.6, -41.3, -36.8, -45.9, -40.0],
            "Longitude": [172.6, 172.7, 174.8, 174.7, 170.5, 175.0],
            "CreatedOn": ["2020-01-02", "2021-03-04", np.nan, "2019-05-06", "2018-07-08", np.nan],
            "LastModifiedOn": ["2022-01-02", np.nan, np.nan, "2019-06-06", "2018-08-08", np.nan],
            "EndDate": ["2019-12-24T12:00:00+13:00", "2021-03-01", np.nan, "0001-01-01T00:00:00+11:30", "2018-07-01T12:00:00+12:00", np.nan],
            "region": ["Region B", "Region B", "Region A", "Region C", "Region A", "Region D"],
            "district": ["District B", "District B", "District A", "District C", "District A", "District D"],
            "city": ["City B", "City B", "City A", "City C", "City A", "City D"],
            "suburb": ["Suburb Z", "Suburb Y", "Suburb X", "Suburb W", "Suburb V", "Suburb U"],
            "model_gwl_westerhoff_2018_m": [1.0, np.nan, 3.0, 4.0, 5.0, 6.0],
            "model_gwl_nlm_2025_m": [1.5, 2.5, np.nan, 4.5, 5.5, 6.5],
            "model_gwl_nlm_2025_stddev_m": [0.1, 0.2, np.nan, 0.4, 0.5, 0.6],
            "model_vs30_foster_2019_m_per_s": [200.0, 250.0, 300.0, np.nan, 400.0, 450.0],
            "model_vs30_stddev_foster_2019_ln": [0.3, 0.35, 0.4, np.nan, 0.5, 0.55],
        }
    )  # fmt: skip


def _write_trace(
    path: Path,
    file_name: str,
    sheet_name: str,
    depths: list[float],
    explicit: str = "",
    inferred: str = "",
    source_note: str = "",
) -> None:
    """Write one record's extracted trace as the trace extraction does."""
    count = len(depths)
    pd.DataFrame(
        {
            "Depth": depths,
            "qc": [1.0, 2.0, 3.0][:count],
            "fs": [0.01, 0.02, 0.03][:count],
            "u": [0.0, -0.001, -0.002][:count],
            "file_name": file_name,
            "sheet_name": sheet_name,
            "explicit_unit_conversions": explicit,
            "inferred_unit_conversions": inferred,
            "source_note": source_note,
            "investigation_number": 0,
        }
    ).to_parquet(path)


def _fill_spt_databases(ags_db: Path, pdf_db: Path) -> None:
    """Add what the borehole mining would: one report in each database.

    Both reports have ``spt_id`` 1, and the second database also holds a
    measurement that belongs to no report.
    """
    with sqlite3.connect(ags_db) as ags:
        ags.execute(
            "INSERT INTO sptreport VALUES (1, 21, 60.0, 1.2, 100.0, NULL, 'BH_21.ags')"
        )
        ags.executemany(
            "INSERT INTO sptmeasurements VALUES (?, ?, ?, ?, ?, ?)",
            [(1, 1, 1.5, 10, 12, None), (2, 1, 3.0, 20, None, None)],
        )
        ags.executemany(
            "INSERT INTO soilmeasurements VALUES (?, ?, ?, ?)",
            [(1, 1, 0.0, 1.0), (2, 1, 1.0, None)],
        )
        ags.executemany(
            "INSERT INTO soilmeasurementsoiltype VALUES (?, ?)",
            [(1, 10), (1, 12), (2, 5)],
        )
        ags.execute("INSERT INTO densitymeasurements VALUES (1, 1, 0.0, 1.0, 'loose')")
    ags.close()
    with sqlite3.connect(pdf_db) as pdf:
        pdf.execute(
            "INSERT INTO sptreport VALUES (1, 22, NULL, NULL, NULL, NULL, 'BH_22.pdf')"
        )
        pdf.executemany(
            "INSERT INTO sptmeasurements VALUES (?, ?, ?, ?, ?, ?)",
            [(1, 1, 2.0, 15, None, None), (2, 7, 9.0, 99, None, None)],
        )
    pdf.close()


def _rows(db_path: Path, query: str) -> list[tuple]:
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> Results:
    """Write the synthetic inputs and build the three databases from them."""
    root = tmp_path_factory.mktemp("results")
    made = Results(
        index=root / "records" / "all_records.csv",
        traces=root / "traces_by_record",
        supplemental_values=root / "chosen" / "values.csv",
        main_db=root / "built" / "everything.sqlite",
        ags_db=root / "boreholes" / "from_ags.sqlite",
        pdf_db=root / "boreholes" / "from_pdf.sqlite",
    )
    made.index.parent.mkdir()
    _index().to_csv(made.index, index=False)

    made.traces.mkdir()
    _write_trace(
        made.traces / "11.parquet",
        "CPT_11.csv",
        "0",
        [0.1, 0.2, 0.3],
        explicit="fs was converted from kPa to MPa",
    )
    _write_trace(
        made.traces / "12.parquet",
        "CPT_12.xls",
        "Sheet1",
        [1.0, 2.5],
        inferred="u was converted from kPa to MPa",
        source_note="from an AGS file",
    )
    # A record with results but no row in the index.
    _write_trace(made.traces / "99.parquet", "CPT_99.csv", "0", [0.5])

    made.supplemental_values.parent.mkdir()
    made.supplemental_values.write_text(
        _VALUES_HEADER
        + "11,CPT_11.csv,0,tip resistance,1.5,measured,0.8,0.5,,,,Tip refusal.\n"
        "13,CPT_13.xls,Data,target depth,,,,,2.0,assumed,1.3,Target Depth\n"
        "99,CPT_99.csv,0,,3.0,stated,,,,,,\n"
    )

    index = pd.read_csv(made.index)
    for db_path in (made.main_db, made.pdf_db, made.ags_db):
        create_database(db_path, index)
    _fill_spt_databases(made.ags_db, made.pdf_db)
    return made


@pytest.fixture(scope="module")
def loaded_db(results: Results) -> Path:
    """Load the CPT results, the SPT results and the record rows, in that order."""
    load_cpt(
        results.main_db, results.index, results.traces, results.supplemental_values
    )
    load_spt(results.main_db, results.ags_db, results.pdf_db)
    load_records(results.main_db, results.index)
    return results.main_db


def test_create_database_makes_every_table_at_the_given_path(tmp_path: Path) -> None:
    db_path = tmp_path / "not_yet" / "there" / "new.sqlite"

    create_database(db_path, _index())

    names = _rows(db_path, "SELECT name FROM sqlite_master WHERE type = 'table'")
    assert sorted(name for (name,) in names) == TABLES
    statement = (
        'CREATE TABLE "cptmeasurements" ("measurement_id" INTEGER NOT NULL '
        'PRIMARY KEY, "cpt_id" INTEGER NOT NULL, "depth_m" REAL, "qc_MPa" REAL, '
        '"fs_MPa" REAL, "u2_MPa" REAL, FOREIGN KEY ("cpt_id") REFERENCES '
        '"cptreport" ("cpt_id"))'
    )
    assert _rows(
        db_path, "SELECT sql FROM sqlite_master WHERE name = 'cptmeasurements'"
    ) == [(statement,)]
    # The only file made is the database.
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [db_path]


def test_create_database_fills_the_support_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "new.sqlite"

    create_database(db_path, _index())

    assert _rows(db_path, "SELECT * FROM type ORDER BY id") == [(1, "CPT"), (2, "BH")]
    # The classes of the reason and the kinds of level that the reading of
    # the values beside a trace gives.
    reasons = _rows(db_path, "SELECT * FROM terminationreason ORDER BY id")
    assert reasons == [
        (1, "refusal"),
        (2, "target depth"),
        (3, "tip resistance"),
        (4, "total load or thrust"),
        (5, "sleeve friction"),
        (6, "inclination"),
        (7, "anchor or reaction"),
        (8, "rods"),
        (9, "other"),
        (10, "target depth not reached"),
    ]
    assert {name for _, name in reasons} == set(labels.REASONS)
    methods = _rows(db_path, "SELECT * FROM cptgroundwaterlevelmethod ORDER BY id")
    assert methods == [
        (1, "assumed"),
        (3, "derived"),
        (5, "estimated"),
        (6, "measured"),
        (7, "stated"),
    ]
    assert {name for _, name in methods} == {
        *labels.LEVEL_KINDS,
        *labels.ASSUMED_KINDS,
    }
    assert _rows(db_path, "SELECT * FROM spttovs30hammertype ORDER BY id") == [
        (1, "Auto"),
        (2, "Safety"),
        (3, "Standard"),
    ]
    assert _rows(db_path, "SELECT count(*) FROM soiltypes") == [(14,)]
    assert _rows(db_path, "SELECT count(*) FROM cpttovscorrelation") == [(7,)]
    assert _rows(db_path, "SELECT count(*) FROM spttovscorrelation") == [(2,)]
    assert _rows(db_path, "SELECT count(*) FROM vstovs30correlation") == [(2,)]
    # Location names are numbered in sorted order, once each.
    assert _rows(db_path, "SELECT * FROM region ORDER BY id") == [
        (1, "Region A"),
        (2, "Region B"),
        (3, "Region C"),
        (4, "Region D"),
    ]
    assert _rows(db_path, "SELECT * FROM suburb ORDER BY id") == [
        (1, "Suburb U"),
        (2, "Suburb V"),
        (3, "Suburb W"),
        (4, "Suburb X"),
        (5, "Suburb Y"),
        (6, "Suburb Z"),
    ]
    for table in ("nzgdrecord", "cptreport", "cptmeasurements", "sptreport"):
        assert _rows(db_path, f"SELECT count(*) FROM {table}") == [(0,)]


def test_each_database_gets_the_names_of_its_own_index(tmp_path: Path) -> None:
    index = _index()
    other = index.assign(region=["North", "North", "South", "South", "East", "East"])

    create_database(tmp_path / "first.sqlite", index)
    create_database(tmp_path / "second.sqlite", other)

    assert _rows(tmp_path / "first.sqlite", "SELECT count(*) FROM region") == [(4,)]
    assert _rows(
        tmp_path / "second.sqlite", "SELECT value FROM region ORDER BY id"
    ) == [
        ("East",),
        ("North",),
        ("South",),
    ]
    # The shared model database is left bound to no file.
    assert orm.db.database is None


def test_assign_numbers_every_sheet_with_a_trace_or_values(results: Results) -> None:
    assigned = cpt_ids.assign(results.traces, results.supplemental_values)

    assert assigned["cpt_id"].tolist() == [1, 2, 3, 4]
    assert assigned["nzgd_id"].tolist() == [11, 12, 13, 99]
    assert assigned["nzgd_id_AND_filename_AND_sheetname"].tolist() == [
        "11_AND_CPT_11.csv_AND_0",
        "12_AND_CPT_12.xls_AND_Sheet1",
        "13_AND_CPT_13.xls_AND_Data",
        "99_AND_CPT_99.csv_AND_0",
    ]
    assert assigned["termination_reason"].tolist()[0] == "tip resistance"
    assert assigned["ground_water_level"].tolist()[3] == 3.0
    of_the_third = assigned.iloc[2]
    assert pd.isna(of_the_third["ground_water_level"])
    assert of_the_third[
        [
            "assumed_ground_water_level",
            "assumed_gwl_method",
            "collapse_depth",
            "termination_reason_as_written",
        ]
    ].tolist() == [2.0, "assumed", 1.3, "Target Depth"]


def test_values_of_a_sheet_with_a_hyphen_in_its_name_join_its_trace(
    tmp_path: Path,
) -> None:
    # The trace extraction writes the sheet "CPT-01" as "CPT_01"; the values
    # found in that sheet keep the name as the workbook has it.
    traces = tmp_path / "traces"
    traces.mkdir()
    _write_trace(traces / "14.parquet", "CPT-14.xlsx", "CPT_01", [0.1, 0.2])
    values = tmp_path / "values.csv"
    values.write_text(
        _VALUES_HEADER
        + "14,CPT-14.xlsx,CPT-01,refusal,1.5,measured,0.8,0.5,,,,Refusal\n"
    )

    assigned = cpt_ids.assign(traces, values)

    assert assigned["nzgd_id_AND_filename_AND_sheetname"].tolist() == [
        "14_AND_CPT-14.xlsx_AND_CPT_01"
    ]
    assert assigned["cpt_id"].tolist() == [1]
    assert assigned["termination_reason"].tolist() == ["refusal"]
    assert assigned["ground_water_level"].tolist() == [1.5]


_AGAIN = "Run `gex extract --only cpt-supplemental` again, then `gex build-db`."


def test_a_values_file_of_an_earlier_version_is_refused_with_what_to_run(
    results: Results, tmp_path: Path
) -> None:
    # As the search that guessed at the values wrote it: without the columns
    # of the assumed level, the collapse depth and the reason as written.
    values = tmp_path / "values.csv"
    values.write_text(
        "nzgd_id,file_name,sheet_name,termination_reason,ground_water_level,"
        "gwl_method,tip_net_area_ratio,predrill_depth\n"
        "12,CPT_12.xls,Sheet1,target_depth,1.5,dipper,0.8,0.5\n"
    )

    with pytest.raises(ValueError, match="earlier version") as raised:
        cpt_ids.assign(results.traces, values)

    assert isinstance(raised.value, cpt_ids.EarlierVersionError)
    assert str(raised.value) == (
        f"{values} was written by an earlier version of gex (it has no column "
        "assumed_ground_water_level, assumed_gwl_method, collapse_depth, "
        f"termination_reason_as_written). {_AGAIN}"
    )


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        (
            "12,CPT_12.xls,Sheet1,,1.5,dipper,,,,,,\n13,CPT_13.xls,Data,,2,collapsed,,,,,,",
            "its column gwl_method holds 'collapsed', 'dipper'",
        ),
        # An assumed level was the groundwater level then. Now it has columns
        # of its own, and is never loaded as the groundwater level.
        (
            "12,CPT_12.xls,Sheet1,,1.5,assumed,,,,,,",
            "its column gwl_method holds 'assumed'",
        ),
        (
            "12,CPT_12.xls,Sheet1,,,,,,2.0,measured,,",
            "its column assumed_gwl_method holds 'measured'",
        ),
        (
            "12,CPT_12.xls,Sheet1,target_depth,,,,,,,,Target Depth",
            "its column termination_reason holds 'target_depth'",
        ),
    ],
)
def test_a_values_file_with_the_names_of_an_earlier_version_is_refused(
    results: Results, tmp_path: Path, rows: str, why: str
) -> None:
    values = tmp_path / "values.csv"
    values.write_text(_VALUES_HEADER + rows + "\n")

    with pytest.raises(ValueError, match="earlier version") as raised:
        cpt_ids.assign(results.traces, values)

    assert isinstance(raised.value, cpt_ids.EarlierVersionError)
    assert str(raised.value) == (
        f"{values} was written by an earlier version of gex ({why}, which this "
        f"version does not write there). {_AGAIN}"
    )


def test_values_whose_sheets_are_all_numbered_join_their_traces(
    tmp_path: Path,
) -> None:
    # A source of text files only: every sheet is "0", and the column of the
    # sheets must not be read as a column of numbers.
    traces = tmp_path / "traces"
    traces.mkdir()
    _write_trace(traces / "15.parquet", "CPT_15.csv", "0", [0.1, 0.2])
    values = tmp_path / "values.csv"
    values.write_text(_VALUES_HEADER + "15,CPT_15.csv,0,,1.5,measured,,0.5,,,,\n")

    assigned = cpt_ids.assign(traces, values)

    assert assigned["nzgd_id_AND_filename_AND_sheetname"].tolist() == [
        "15_AND_CPT_15.csv_AND_0"
    ]
    assert assigned["cpt_id"].tolist() == [1]
    assert assigned["predrill_depth"].tolist() == [0.5]


def test_the_values_file_is_read_with_the_columns_the_extraction_writes(
    results: Results,
) -> None:
    from geotech_extract.cpt import supplemental_run

    assert cpt_ids.VALUE_COLUMNS == supplemental_run.VALUE_COLUMNS
    assert _VALUES_HEADER == ",".join(cpt_ids.VALUE_COLUMNS) + "\n"
    read = cpt_ids.read_supplemental_values(results.supplemental_values)
    assert tuple(read.columns) == cpt_ids.VALUE_COLUMNS
    assert read["nzgd_id"].tolist() == [11, 13, 99]


def test_load_cpt_writes_the_reports_of_records_in_the_index(loaded_db: Path) -> None:
    # After the note of the source: the assumed level and its method, the
    # collapse depth and the reason as written.
    assert _rows(loaded_db, "SELECT * FROM cptreport ORDER BY cpt_id") == [
        (1, 11, 0.3, 0.1, 1.5, 6, 0.8, 0.5, 3, 1, 1, 0, "CPT_11.csv_sheet_0", None, None, None, None, "Tip refusal."),
        (2, 12, 2.5, 1.0, None, None, None, None, None, 1, 0, 1, "CPT_12.xls_sheet_Sheet1", "from an AGS file", None, None, None, None),
        (3, 13, None, None, None, None, None, None, 2, 0, 0, 0, "CPT_13.xls_sheet_Data", None, 2.0, 1, 1.3, "Target Depth"),
    ]  # fmt: skip


def test_an_assumed_level_is_never_loaded_as_the_groundwater_level(
    loaded_db: Path,
) -> None:
    query = (
        "SELECT r.extracted_gwl_m, m.value, r.assumed_gwl_m, a.value FROM cptreport r "
        "LEFT JOIN cptgroundwaterlevelmethod m ON r.gwl_method_id = m.id "
        "LEFT JOIN cptgroundwaterlevelmethod a ON r.assumed_gwl_method_id = a.id "
        "ORDER BY r.cpt_id"
    )

    assert _rows(loaded_db, query) == [
        (1.5, "measured", None, None),
        (None, None, None, None),
        (None, None, 2.0, "assumed"),
    ]


def test_the_note_of_where_a_trace_is_from_is_empty_for_most(tmp_path: Path) -> None:
    _write_trace(tmp_path / "1.parquet", "CPT_1.csv", "0", [0.1, 0.2])
    _write_trace(
        tmp_path / "2.parquet", "CPT_2.ags", "0", [0.1], source_note="from an AGS file"
    )
    of_a_text_file = pd.read_parquet(tmp_path / "1.parquet")
    of_an_ags_file = pd.read_parquet(tmp_path / "2.parquet")
    # The trace files of an earlier extraction have no such column.
    of_an_earlier_extraction = of_a_text_file.drop(columns="source_note")

    assert source_note_of(of_a_text_file) is None
    assert source_note_of(of_an_earlier_extraction) is None
    assert source_note_of(of_an_ags_file) == "from an AGS file"


def test_load_cpt_writes_the_measurements_of_each_trace(loaded_db: Path) -> None:
    assert _rows(
        loaded_db, "SELECT * FROM cptmeasurements ORDER BY measurement_id"
    ) == [
        (1, 1, 0.1, 1.0, 0.01, 0.0),
        (2, 1, 0.2, 2.0, 0.02, -0.001),
        (3, 1, 0.3, 3.0, 0.03, -0.002),
        (4, 2, 1.0, 1.0, 0.01, 0.0),
        (5, 2, 2.5, 2.0, 0.02, -0.001),
    ]


def test_load_cpt_replaces_what_an_earlier_load_wrote(
    results: Results, loaded_db: Path
) -> None:
    before = _rows(loaded_db, "SELECT * FROM cptreport ORDER BY cpt_id")

    load_cpt(loaded_db, results.index, results.traces, results.supplemental_values)

    assert _rows(loaded_db, "SELECT * FROM cptreport ORDER BY cpt_id") == before
    assert _rows(loaded_db, "SELECT count(*) FROM cptmeasurements") == [(5,)]


def test_load_spt_copies_both_databases_with_new_ids(loaded_db: Path) -> None:
    assert _rows(loaded_db, "SELECT * FROM sptreport ORDER BY spt_id") == [
        (1, 21, 60.0, 1.2, 100.0, None, "BH_21.ags"),
        (2, 22, None, None, None, None, "BH_22.pdf"),
    ]
    # The measurement that belongs to no report is left behind.
    assert _rows(
        loaded_db, "SELECT * FROM sptmeasurements ORDER BY spt_measurement_id"
    ) == [
        (1, 1, 1.5, 10, 12, None),
        (2, 1, 3.0, 20, None, None),
        (3, 2, 2.0, 15, None, None),
    ]
    assert _rows(
        loaded_db, "SELECT * FROM soilmeasurements ORDER BY soil_measurement_id"
    ) == [(1, 1, 0.0, 1.0), (2, 1, 1.0, None)]
    assert _rows(loaded_db, "SELECT * FROM soilmeasurementsoiltype ORDER BY 1, 2") == [
        (1, 10),
        (1, 12),
        (2, 5),
    ]
    assert _rows(loaded_db, "SELECT * FROM densitymeasurements") == [
        (1, 1, 0.0, 1.0, "loose")
    ]


def test_load_spt_skips_a_database_that_does_not_exist(
    results: Results, tmp_path: Path
) -> None:
    main_db = tmp_path / "main.sqlite"
    create_database(main_db, pd.read_csv(results.index))

    load_spt(main_db, tmp_path / "absent.sqlite", results.pdf_db)

    assert _rows(main_db, "SELECT * FROM sptreport") == [
        (1, 22, None, None, None, None, "BH_22.pdf")
    ]
    assert not (tmp_path / "absent.sqlite").exists()


def test_load_records_writes_a_row_for_each_record_with_a_report(
    loaded_db: Path,
) -> None:
    assert _rows(loaded_db, "SELECT * FROM nzgdrecord ORDER BY nzgd_id") == [
        (11, 1, -43.5, 172.6, 200.0, 0.3, 1.0, 1.5, 0.1, "CPT_11", "2020-01-02", "2022-01-02", "2019-12-24", 2, 2, 2, 6),
        (12, 1, -43.6, 172.7, 250.0, 0.35, None, 2.5, 0.2, "CPT_12", "2021-03-04", None, "2021-03-01", 2, 2, 2, 5),
        (13, 1, -41.3, 174.8, 300.0, 0.4, 3.0, None, None, "CPT_13", None, None, None, 1, 1, 1, 4),
        (21, 2, -36.8, 174.7, None, None, 4.0, 4.5, 0.4, "BH_21", "2019-05-06", "2019-06-06", "0001-01-01", 3, 3, 3, 3),
        (22, 2, -45.9, 170.5, 400.0, 0.5, 5.0, 5.5, 0.5, "BH_22", "2018-07-08", "2018-08-08", "2018-07-01", 1, 1, 1, 2),
    ]  # fmt: skip


def test_load_records_stores_the_date_the_investigation_ended(loaded_db: Path) -> None:
    rows = _rows(
        loaded_db,
        "SELECT nzgd_id, investigation_end_date FROM nzgdrecord ORDER BY nzgd_id",
    )

    # The date as the index writes it, without its time of day; a record
    # without one has none.
    assert rows == [
        (11, "2019-12-24"),
        (12, "2021-03-01"),
        (13, None),
        (21, "0001-01-01"),
        (22, "2018-07-01"),
    ]
