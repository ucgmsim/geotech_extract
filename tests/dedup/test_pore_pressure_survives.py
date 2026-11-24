"""A sounding's copy with a pore pressure must outlive its copy without one."""

import sqlite3
from pathlib import Path

from geotech_extract.config import load_defaults
from geotech_extract.dedup.run import deduplicate
from geotech_extract.parameters import dedup_parameters
from tests.dedup.conftest import _make_fresh_db, add_cpt_record, add_cpt_report

_SETTINGS = dedup_parameters(load_defaults()["parameters"])
_DEPTHS = [round(0.1 * row, 1) for row in range(1, 13)]
_WITH = [(d, 1.0 + 0.3 * d, 0.01 + 0.002 * d, 0.02 * d - 0.01) for d in _DEPTHS]
_WITHOUT = [(d, qc, fs, None) for d, qc, fs, _u in _WITH]


def _pore_pressures(db: Path) -> list[tuple[int, int]]:
    """Return, for each record that is left, how many pore pressures it holds."""
    conn = sqlite3.connect(db)
    try:
        return conn.execute(
            "SELECT r.nzgd_id, COUNT(m.u2_MPa) FROM cptreport r "
            "JOIN cptmeasurements m ON m.cpt_id = r.cpt_id "
            "GROUP BY r.nzgd_id ORDER BY r.nzgd_id"
        ).fetchall()
    finally:
        conn.close()


def test_of_two_copies_in_one_record_the_one_with_pore_pressure_is_kept(
    tmp_path: Path,
) -> None:
    # The copy without a pore pressure has the smaller id, which used to
    # decide between copies of the same depth range.
    source = tmp_path / "source.db"
    conn = _make_fresh_db(source)
    add_cpt_record(conn, 1)
    add_cpt_report(conn, 10, 1, _WITHOUT, source_file="CPT_1_Raw01.xls")
    add_cpt_report(conn, 20, 1, _WITH, source_file="CPT_1_AGS01.ags")
    conn.commit()
    conn.close()

    deduplicate(source, tmp_path / "deduped.db", tmp_path, _SETTINGS, skip_spt=True)

    assert _pore_pressures(tmp_path / "deduped.db") == [(1, len(_DEPTHS))]


def test_of_two_records_of_one_sounding_the_one_with_pore_pressure_is_kept(
    tmp_path: Path,
) -> None:
    nearly_the_same = [(d, qc + 0.001, fs + 0.0001, None) for d, qc, fs, _u in _WITH]
    source = tmp_path / "source.db"
    conn = _make_fresh_db(source)
    add_cpt_record(conn, 1, -41.0, 174.0, "Site A CPT1")
    add_cpt_record(conn, 2, -41.0, 174.0001, "Site A CPT1")
    add_cpt_report(conn, 10, 1, nearly_the_same)
    add_cpt_report(conn, 20, 2, _WITH)
    conn.commit()
    conn.close()

    deduplicate(source, tmp_path / "deduped.db", tmp_path, _SETTINGS, skip_spt=True)

    assert _pore_pressures(tmp_path / "deduped.db") == [(2, len(_DEPTHS))]
