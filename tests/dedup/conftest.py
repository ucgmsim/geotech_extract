"""Synthetic-DB fixtures for dedup integration tests."""

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

_FULL_SCHEMA_SQL = """
CREATE TABLE type (id INTEGER PRIMARY KEY, value TEXT);
INSERT INTO type VALUES (1, 'CPT'), (2, 'BH');

CREATE TABLE nzgdrecord (
    nzgd_id INTEGER PRIMARY KEY,
    type_id INTEGER NOT NULL REFERENCES type(id),
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    model_vs30_foster_2019_m_per_s REAL,
    model_vs30_stddev_foster_2019_ln REAL,
    model_gwl_westerhoff_2018_m REAL,
    model_gwl_nlm_2025_m REAL,
    model_gwl_nlm_2025_stddev_m REAL,
    original_investigation_name TEXT,
    record_created_on TEXT,
    record_last_modified_on TEXT,
    investigation_end_date TEXT,
    region_id INTEGER NOT NULL DEFAULT 0,
    district_id INTEGER NOT NULL DEFAULT 0,
    city_id INTEGER NOT NULL DEFAULT 0,
    suburb_id INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE cptreport (
    cpt_id INTEGER PRIMARY KEY,
    nzgd_id INTEGER NOT NULL REFERENCES nzgdrecord(nzgd_id),
    max_depth_m REAL,
    min_depth_m REAL,
    extracted_gwl_m REAL,
    gwl_method_id INTEGER,
    tip_net_area_ratio REAL,
    predrill_depth_m REAL,
    termination_reason_id INTEGER,
    has_cpt_data INTEGER NOT NULL DEFAULT 1,
    did_explicit_unit_conversion INTEGER,
    did_inferred_unit_conversion INTEGER,
    source_file TEXT NOT NULL DEFAULT 'synthetic.xls',
    source_note TEXT,
    assumed_gwl_m REAL,
    assumed_gwl_method_id INTEGER,
    collapse_depth_m REAL,
    termination_reason_as_written TEXT
);

CREATE TABLE cptmeasurements (
    measurement_id INTEGER PRIMARY KEY,
    cpt_id INTEGER NOT NULL REFERENCES cptreport(cpt_id),
    depth_m REAL,
    qc_MPa REAL,
    fs_MPa REAL,
    u2_MPa REAL
);

CREATE TABLE cptvs30estimates (
    vs30_id INTEGER PRIMARY KEY,
    cpt_id INTEGER REFERENCES cptreport(cpt_id),
    nzgd_id INTEGER REFERENCES nzgdrecord(nzgd_id),
    cpt_to_vs_correlation_id INTEGER,
    vs_to_vs30_correlation_id INTEGER,
    vs30 REAL,
    vs30_stddev REAL
);

CREATE TABLE sptreport (
    spt_id INTEGER PRIMARY KEY,
    nzgd_id INTEGER NOT NULL REFERENCES nzgdrecord(nzgd_id),
    efficiency REAL,
    extracted_gwl_m REAL,
    borehole_diameter REAL,
    casing_diameter REAL,
    source_file TEXT NOT NULL DEFAULT 'synthetic.ags'
);

CREATE TABLE sptmeasurements (
    spt_measurement_id INTEGER PRIMARY KEY,
    spt_id INTEGER NOT NULL REFERENCES sptreport(spt_id),
    depth_m REAL,
    ISPT_MAIN INTEGER,
    ISPT_NVAL INTEGER,
    ISPT_REP INTEGER
);

CREATE TABLE soilmeasurements (
    soil_measurement_id INTEGER PRIMARY KEY,
    spt_id INTEGER NOT NULL REFERENCES sptreport(spt_id),
    top_depth_m REAL,
    bottom_depth_m REAL
);

CREATE TABLE densitymeasurements (
    density_measurement_id INTEGER PRIMARY KEY,
    spt_id INTEGER NOT NULL REFERENCES sptreport(spt_id),
    top_depth_m REAL,
    bottom_depth_m REAL,
    density_keyword TEXT
);

CREATE TABLE soilmeasurementsoiltype (
    soil_measurement_id INTEGER NOT NULL REFERENCES soilmeasurements(soil_measurement_id),
    soil_type_id INTEGER NOT NULL,
    PRIMARY KEY (soil_measurement_id, soil_type_id)
);

CREATE TABLE sptvs30estimates (
    vs30_id INTEGER PRIMARY KEY,
    spt_id INTEGER REFERENCES sptreport(spt_id),
    spt_to_vs_correlation_id INTEGER,
    vs_to_vs30_correlation_id INTEGER,
    assumed_borehole_diameter_mm REAL,
    assumed_hammer_type_id INTEGER,
    estimate_used_extracted_efficiency INTEGER,
    estimate_used_extracted_layer_soil_types INTEGER,
    vs30 REAL,
    vs30_stddev REAL
);

CREATE INDEX cptmeasurements_cpt_id ON cptmeasurements(cpt_id);
CREATE INDEX cptreport_nzgd_id ON cptreport(nzgd_id);
CREATE INDEX sptmeasurements_spt_id ON sptmeasurements(spt_id);
CREATE INDEX sptreport_nzgd_id ON sptreport(nzgd_id);
CREATE INDEX soilmeasurements_spt_id ON soilmeasurements(spt_id);
CREATE INDEX densitymeasurements_spt_id ON densitymeasurements(spt_id);
CREATE INDEX soilmeasurementsoiltype_soil_measurement_id ON soilmeasurementsoiltype(soil_measurement_id);
"""


# The kinds of level and the classes of reason, with the numbers a built
# database gives them. Every dedup fixture has these tables, as every built
# database has: a database without a stated level among its kinds is one of
# an earlier version, which the deduplication and the summary refuse.
SUPPLEMENTAL_LOOKUPS_SQL = """
CREATE TABLE cptgroundwaterlevelmethod (id INTEGER PRIMARY KEY, value TEXT);
INSERT INTO cptgroundwaterlevelmethod VALUES
    (1, 'assumed'), (3, 'derived'), (5, 'estimated'), (6, 'measured'), (7, 'stated');
CREATE TABLE terminationreason (id INTEGER PRIMARY KEY, value TEXT);
INSERT INTO terminationreason VALUES
    (1, 'refusal'), (2, 'target depth'), (3, 'tip resistance'),
    (4, 'total load or thrust'), (5, 'sleeve friction'), (6, 'inclination'),
    (7, 'anchor or reaction'), (8, 'rods'), (9, 'other'),
    (10, 'target depth not reached');
"""
ASSUMED, DERIVED, ESTIMATED, MEASURED, STATED = 1, 3, 5, 6, 7
REFUSAL, TARGET_DEPTH, TIP_RESISTANCE, TARGET_NOT_REACHED = 1, 2, 3, 10


def _make_fresh_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_FULL_SCHEMA_SQL)
    conn.executescript(SUPPLEMENTAL_LOOKUPS_SQL)
    return conn


# What turns a fresh database into one built before the values beside a trace
# were read by their labels: no stated level among its kinds, two kinds that
# are no longer given, two classes of reason, and none of the columns of the
# assumed level, the collapse depth and the reason as written.
EARLIER_VERSION_SQL = """
ALTER TABLE cptreport DROP COLUMN assumed_gwl_m;
ALTER TABLE cptreport DROP COLUMN assumed_gwl_method_id;
ALTER TABLE cptreport DROP COLUMN collapse_depth_m;
ALTER TABLE cptreport DROP COLUMN termination_reason_as_written;
DELETE FROM cptgroundwaterlevelmethod;
INSERT INTO cptgroundwaterlevelmethod VALUES
    (1, 'assumed'), (2, 'collapsed'), (3, 'derived'), (4, 'dipper'),
    (5, 'estimated'), (6, 'measured');
DELETE FROM terminationreason;
INSERT INTO terminationreason VALUES (1, 'refusal'), (2, 'target_depth');
"""


def add_cpt_record(
    conn: sqlite3.Connection,
    nzgd_id: int,
    lat: float = -41.0,
    lon: float = 174.0,
    investigation_name: str | None = None,
    record_created_on: str | None = None,
    investigation_end_date: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO nzgdrecord (nzgd_id, type_id, latitude, longitude, "
        "original_investigation_name, record_created_on, investigation_end_date) "
        "VALUES (?,1,?,?,?,?,?)",
        (
            nzgd_id,
            lat,
            lon,
            investigation_name,
            record_created_on,
            investigation_end_date,
        ),
    )


def add_bh_record(
    conn: sqlite3.Connection,
    nzgd_id: int,
    lat: float = -41.0,
    lon: float = 174.0,
    investigation_name: str | None = None,
    record_created_on: str | None = None,
    investigation_end_date: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO nzgdrecord (nzgd_id, type_id, latitude, longitude, "
        "original_investigation_name, record_created_on, investigation_end_date) "
        "VALUES (?,2,?,?,?,?,?)",
        (
            nzgd_id,
            lat,
            lon,
            investigation_name,
            record_created_on,
            investigation_end_date,
        ),
    )


def add_cpt_report(
    conn: sqlite3.Connection,
    cpt_id: int,
    nzgd_id: int,
    trace: Sequence[tuple[float, float | None, float | None, float | None]],
    source_file: str = "synthetic.xls",
) -> None:
    conn.execute(
        "INSERT INTO cptreport (cpt_id, nzgd_id, max_depth_m, min_depth_m, has_cpt_data, source_file) "
        "VALUES (?,?,?,?,1,?)",
        (
            cpt_id,
            nzgd_id,
            max(r[0] for r in trace) if trace else None,
            min(r[0] for r in trace) if trace else None,
            source_file,
        ),
    )
    conn.executemany(
        "INSERT INTO cptmeasurements (cpt_id, depth_m, qc_MPa, fs_MPa, u2_MPa) VALUES (?,?,?,?,?)",
        [(cpt_id, *row) for row in trace],
    )


def add_spt_report(
    conn: sqlite3.Connection,
    spt_id: int,
    nzgd_id: int,
    trace: Sequence[tuple[float, int | None, int | None, int | str | None]],
    source_file: str = "synthetic.ags",
) -> None:
    conn.execute(
        "INSERT INTO sptreport (spt_id, nzgd_id, source_file) VALUES (?,?,?)",
        (spt_id, nzgd_id, source_file),
    )
    conn.executemany(
        "INSERT INTO sptmeasurements (spt_id, depth_m, ISPT_MAIN, ISPT_NVAL, ISPT_REP) VALUES (?,?,?,?,?)",
        [(spt_id, *row) for row in trace],
    )


def write_source_db(path: Path, second_spt_file: str = "synthetic.ags") -> None:
    """Write a source database that gives every dedup pass something to do.

    Records 1 and 2 hold the same CPT trace (merged by the hash pass). Record
    3 holds one report with a constant column (discarded by the quality
    filter, which empties and deletes the record). Records 6 and 7 are close
    together and hold nearly the same trace (merged by the fuzzy pass).
    Boreholes 4 and 5 hold the same SPT trace (merged by the hash pass); the
    second one's source file is `second_spt_file`.
    """
    varied = [(0.1, 1.0, 0.010, 0.05), (0.2, 1.1, 0.011, 0.06), (0.3, 1.2, 0.012, 0.07)]
    constant_qc = [(depth, 2.0, fs, u2) for depth, _, fs, u2 in varied]
    deeper = [(0.1 * i, 3.0 + 0.2 * i, 0.02 + 0.001 * i, 0.01 * i) for i in range(1, 9)]
    deeper_perturbed = [(d, qc + 0.001, fs + 0.0001, u2) for d, qc, fs, u2 in deeper]
    spt_trace = [(1.0, 5, 5, 5), (2.0, 7, 7, 7), (3.0, 10, 10, 10)]

    conn = _make_fresh_db(path)
    add_cpt_record(conn, 1, investigation_name="Site A", record_created_on="2024-01-15")
    add_cpt_record(conn, 2)
    add_cpt_report(conn, 10, 1, varied)
    add_cpt_report(conn, 20, 2, varied)
    add_cpt_record(conn, 3, lat=-42.0)
    add_cpt_report(conn, 30, 3, constant_qc)
    add_cpt_record(conn, 6, -44.0, 171.0, "Site B", "2024-03-01")
    add_cpt_record(conn, 7, -44.0, 171.0001, "Site B", "2024-03-05")
    add_cpt_report(conn, 60, 6, deeper)
    add_cpt_report(conn, 70, 7, deeper_perturbed)
    add_bh_record(conn, 4, lat=-43.0)
    add_bh_record(conn, 5, lat=-43.0)
    add_spt_report(conn, 100, 4, spt_trace)
    add_spt_report(conn, 200, 5, spt_trace, source_file=second_spt_file)
    conn.commit()
    conn.close()


@pytest.fixture
def fresh_db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A blank schema-loaded DB. Each test populates it as needed."""
    db_path = tmp_path / "fresh.db"
    conn = _make_fresh_db(db_path)
    yield conn
    conn.close()
