"""Smoke tests for the metadata summary of a deduplicated database."""

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.dedup.run import deduplicate
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.dedup.summary import write_metadata_summary
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import (
    ASSUMED,
    MEASURED,
    REFUSAL,
    STATED,
    TIP_RESISTANCE,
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
INSERT INTO region VALUES (0, 'unclassified'), (1, 'Region_One');
INSERT INTO district VALUES (0, 'unclassified'), (1, 'District_One');
INSERT INTO city VALUES (0, 'unclassified'), (1, 'City_One');
INSERT INTO suburb VALUES (0, 'unclassified'), (1, 'Suburb_One');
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
        "UPDATE cptreport SET extracted_gwl_m = 1.5, gwl_method_id = ?, "
        "termination_reason_id = ?, termination_reason_as_written = 'Refusal' "
        "WHERE cpt_id = 10",
        (MEASURED, REFUSAL),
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
    assert cpt["gwl_method"] == "measured"
    assert cpt["cpt_termination_reason"] == "refusal"
    assert cpt["cpt_termination_reason_as_written"] == "Refusal"
    assert cpt["cpt_tip_net_area_ratio"] == 0.8
    assert pd.isna(cpt["cpt_assumed_gwl_m"])
    assert pd.isna(cpt["cpt_collapse_depth_m"])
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


def test_the_summary_of_a_record_holds_the_values_its_reader_would_choose(
    tmp_path: Path,
) -> None:
    """Two reports of one record differ: the summary does not take the first it meets."""
    deduped = tmp_path / "main_deduped.db"
    index = tmp_path / "index.csv"
    output = tmp_path / "summary.csv"
    conn = _make_fresh_db(deduped)
    conn.executescript(_LOOKUP_TABLES_SQL)
    apply_dedup_schema(conn)
    add_cpt_record(conn, 1)
    add_cpt_report(conn, 10, 1, _TRACE, source_file="a.xls_sheet_Data")
    add_cpt_report(conn, 11, 1, _TRACE, source_file="b.csv_sheet_0")
    # The first report has more filled in, and only a stated level.
    conn.execute(
        "UPDATE cptreport SET extracted_gwl_m = 1.5, gwl_method_id = ?, "
        "predrill_depth_m = 0, tip_net_area_ratio = 0.8, assumed_gwl_m = 2.0, "
        "assumed_gwl_method_id = ?, collapse_depth_m = 1.7 WHERE cpt_id = 10",
        (STATED, ASSUMED),
    )
    conn.execute(
        "UPDATE cptreport SET extracted_gwl_m = 1.4, gwl_method_id = ?, "
        "predrill_depth_m = 0.8, termination_reason_id = ?, "
        "termination_reason_as_written = 'Tip refusal.' WHERE cpt_id = 11",
        (MEASURED, TIP_RESISTANCE),
    )
    conn.commit()
    conn.close()
    _write_index(index, [1])

    write_metadata_summary(deduped, index, output)

    cpt = pd.read_csv(output).set_index("nzgd_id").loc[1]
    # The measured level with its method, not the stated one of the fuller row.
    assert (cpt["extracted_gwl_m"], cpt["gwl_method"]) == (1.4, "measured")
    # The assumed level stays in its own columns.
    assert (cpt["cpt_assumed_gwl_m"], cpt["cpt_assumed_gwl_method"]) == (2.0, "assumed")
    assert cpt["cpt_collapse_depth_m"] == 1.7
    assert cpt["cpt_predrill_depth_m"] == 0.8
    assert cpt["cpt_tip_net_area_ratio"] == 0.8
    assert cpt["cpt_termination_reason"] == "tip resistance"
    assert cpt["cpt_termination_reason_as_written"] == "Tip refusal."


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
