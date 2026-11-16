"""Smoke tests for the metadata summary of a deduplicated database."""

import runpy
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract import constants
from geotech_extract.config import load_defaults
from geotech_extract.dedup import summary as summary_module
from geotech_extract.dedup.run import deduplicate
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.dedup.summary import write_metadata_summary
from geotech_extract.parameters import dedup_parameters
from tests.legacy.dedup.conftest import (
    _make_fresh_db,
    add_bh_record,
    add_cpt_record,
    add_cpt_report,
    add_spt_report,
    write_source_db,
)

# The lookup tables a built database has and the dedup fixtures leave out.
_LOOKUP_TABLES_SQL = """
CREATE TABLE region (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE district (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE city (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE suburb (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE terminationreason (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE cptgroundwaterlevelmethod (id INTEGER PRIMARY KEY, value TEXT);
INSERT INTO region VALUES (0, 'unclassified'), (1, 'Region_One');
INSERT INTO district VALUES (0, 'unclassified'), (1, 'District_One');
INSERT INTO city VALUES (0, 'unclassified'), (1, 'City_One');
INSERT INTO suburb VALUES (0, 'unclassified'), (1, 'Suburb_One');
INSERT INTO terminationreason VALUES (1, 'Refusal');
INSERT INTO cptgroundwaterlevelmethod VALUES (1, 'Measured');
"""

_TRACE = [(0.1, 1.0, 0.010, 0.05), (0.2, 1.1, 0.011, 0.06), (0.3, 1.2, 0.012, 0.07)]


def _write_index(path: Path, nzgd_ids: list[int]) -> None:
    """Write a record index with the columns the summary renames and a few it keeps."""
    pd.DataFrame(
        {
            "nzgd_id": nzgd_ids,
            "State": "Published",
            "InvestigationId": [f"Investigation {i}" for i in nzgd_ids],
            "Type": "SCP",
            "TypeDisplay": "CPT",
            "Latitude": -43.5,
            "Longitude": 172.5,
            "CreatedOn": "2024-01-01",
            "LastModifiedOn": "2024-02-01",
            "region": "Region_From_Index",
            "nztm_x": 1_500_000.0,
        }
    ).to_csv(path, index=False)


def _write_deduped_db(path: Path) -> None:
    """Write a deduplicated database by hand.

    Record 1 keeps two CPT reports that each hold a value the other lacks.
    Records 2 and 8 were merged away (8 into 2, then 2 into 1). Record 4 is a
    borehole with one SPT report.
    """
    conn = _make_fresh_db(path)
    conn.executescript(_LOOKUP_TABLES_SQL)
    apply_dedup_schema(conn)
    add_cpt_record(conn, 1, lat=-43.6, lon=172.6, investigation_name="Site A")
    conn.execute(
        "UPDATE nzgdrecord SET region_id = 1, district_id = 1, city_id = 1, "
        "suburb_id = 1, model_gwl_nlm_2025_m = 2.5 WHERE nzgd_id = 1"
    )
    add_cpt_report(conn, 10, 1, _TRACE, source_file="a.xls_sheet_Data")
    add_cpt_report(conn, 11, 1, _TRACE, source_file="b.csv_sheet_0")
    conn.execute(
        "UPDATE cptreport SET extracted_gwl_m = 1.5, gwl_method_id = 1, "
        "termination_reason_id = 1 WHERE cpt_id = 10"
    )
    conn.execute("UPDATE cptreport SET tip_net_area_ratio = 0.8 WHERE cpt_id = 11")
    add_cpt_record(conn, 2)
    add_cpt_record(conn, 8)
    conn.execute("UPDATE nzgdrecord SET merged_into_nzgd_id = 2 WHERE nzgd_id = 8")
    conn.execute("UPDATE nzgdrecord SET merged_into_nzgd_id = 1 WHERE nzgd_id = 2")
    add_bh_record(conn, 4, investigation_name="Bore B")
    add_spt_report(conn, 100, 4, [(1.0, 5, 5, 5)], source_file="bore.ags")
    conn.execute("UPDATE sptreport SET efficiency = 60.0 WHERE spt_id = 100")
    conn.commit()
    conn.close()


def test_summary_has_one_row_per_index_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deduped = tmp_path / "databases" / "main_deduped.db"
    index = tmp_path / "index.csv.gz"
    output = tmp_path / "reports" / "summary.csv"
    deduped.parent.mkdir()
    output.parent.mkdir()
    _write_deduped_db(deduped)
    # Record 9 is in the index only: nothing was extracted for it.
    _write_index(index, [9, 8, 4, 2, 1])

    write_metadata_summary(deduped, index, output)

    summary = pd.read_csv(output).set_index("nzgd_id")
    assert summary.index.tolist() == [1, 2, 4, 8, 9]
    assert not {"type", "cpt_id", "spt_id"} & set(summary.columns)
    assert {path.name for path in deduped.parent.iterdir()} == {"main_deduped.db"}

    # Record 1: one row from its two reports, each supplying what the other lacks.
    cpt = summary.loc[1]
    assert cpt["extracted_gwl_m"] == 1.5
    assert cpt["gwl_method"] == "Measured"
    assert cpt["cpt_termination_reason"] == "Refusal"
    assert cpt["cpt_tip_net_area_ratio"] == 0.8
    assert cpt["max_depth_m"] == 0.3
    assert cpt["has_extracted_cpt_trace"] == 1
    assert pd.isna(cpt["has_extracted_spt_trace"])
    # Columns the database holds come from the database, the rest from the index.
    assert (cpt["latitude"], cpt["longitude"]) == (-43.6, 172.6)
    assert cpt["original_investigation_name"] == "Site A"
    assert cpt["region"] == "Region_One"
    assert cpt["suburb"] == "Suburb_One"
    assert cpt["model_gwl_nlm_2025_m"] == 2.5
    assert cpt["availability_status"] == "Published"
    assert cpt["TypeDisplay"] == "CPT"
    assert cpt["nztm_x"] == 1_500_000.0
    assert pd.isna(cpt["merged_into_nzgd_id"])

    borehole = summary.loc[4]
    assert borehole["spt_efficiency"] == 60.0
    assert borehole["source_file"] == "bore.ags"
    assert borehole["has_extracted_spt_trace"] == 1
    assert pd.isna(borehole["has_extracted_cpt_trace"])
    assert borehole["region"] == "unclassified"

    # Merged-away records point at the record that finally absorbed them.
    assert summary.loc[2, "merged_into_nzgd_id"] == 1
    assert summary.loc[8, "merged_into_nzgd_id"] == 1
    for nzgd_id in (2, 8, 9):
        row = summary.loc[nzgd_id]
        assert pd.isna(row["has_extracted_cpt_trace"])
        assert pd.isna(row["source_file"])
        assert row["original_investigation_name"] == f"Investigation {nzgd_id}"
        assert row["region"] == "Region_From_Index"
        assert (row["latitude"], row["longitude"]) == (-43.5, 172.5)
    assert pd.isna(summary.loc[9, "merged_into_nzgd_id"])

    printed = capsys.readouterr().out
    assert "    Loaded 2 CPT reports\n" in printed
    assert "    Loaded 2 merged-away nzgd_ids\n" in printed
    assert "CPT summary: 1 rows\nSPT summary: 1 rows\n" in printed
    assert (
        "Marked 2 merged-away nzgd_ids with a pointer to their canonical.\n" in printed
    )
    assert f"Metadata summary saved to:\n{output}\n" in printed
    assert printed.endswith("Metadata summary: 5 rows\n\n")


def test_summary_of_a_database_the_dedup_run_wrote(tmp_path: Path) -> None:
    source = tmp_path / "main.db"
    deduped = tmp_path / "main_deduped.db"
    index = tmp_path / "index.csv"
    output = tmp_path / "summary.csv"
    write_source_db(source)
    conn = sqlite3.connect(source)
    conn.executescript(_LOOKUP_TABLES_SQL)
    conn.close()
    deduplicate(
        source, deduped, tmp_path, dedup_parameters(load_defaults()["parameters"])
    )
    _write_index(index, [1, 2, 3, 4, 5, 6, 7])

    write_metadata_summary(deduped, index, output)

    summary = pd.read_csv(output).set_index("nzgd_id")
    assert summary.index.tolist() == [1, 2, 3, 4, 5, 6, 7]
    # Records 2, 5 and 7 were merged away; record 3 lost its only report.
    assert summary["merged_into_nzgd_id"].dropna().to_dict() == {2: 1, 5: 4, 7: 6}
    assert summary["has_extracted_cpt_trace"].dropna().index.tolist() == [1, 6]
    assert summary["has_extracted_spt_trace"].dropna().index.tolist() == [4]


@pytest.mark.parametrize(
    ("database_name", "summary_name"),
    [
        ("main.db", "uc_nzgd_metadata_summary_main_deduped.csv"),
        ("uc_nzgd_v9.db", "uc_nzgd_metadata_summary_v9_deduped.csv"),
    ],
)
def test_the_script_passes_the_paths_the_old_script_used(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    database_name: str,
    summary_name: str,
) -> None:
    calls = []
    monkeypatch.setattr(constants, "OUTPUT_DB_PATH", tmp_path / database_name)
    monkeypatch.setattr(constants, "INDEX_FILE_PATH", tmp_path / "index.csv.gz")
    monkeypatch.setattr(
        summary_module, "write_metadata_summary", lambda *paths: calls.append(paths)
    )

    runpy.run_module(
        "geotech_extract.legacy_scripts.make_metadata_summary_csv", run_name="__main__"
    )

    deduped = tmp_path / f"{Path(database_name).stem}_deduped.db"
    assert calls == [(deduped, tmp_path / "index.csv.gz", tmp_path / summary_name)]


def test_a_missing_database_is_reported_and_not_created(tmp_path: Path) -> None:
    deduped = tmp_path / "main_deduped.db"
    index = tmp_path / "index.csv"
    output = tmp_path / "summary.csv"
    _write_index(index, [1])

    with pytest.raises(FileNotFoundError) as error:
        write_metadata_summary(deduped, index, output)

    assert str(error.value) == (
        f"Deduped DB not found: {deduped}. Run deduplicate.py first."
    )
    assert not deduped.exists()
    assert not output.exists()
