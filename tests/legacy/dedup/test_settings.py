"""Each dedup function that needs a setting takes it from its argument.

Every test runs the same input twice, with the packaged defaults and with one
value changed, and checks that the outcome follows the argument.
"""

import copy
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Sequence

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.dedup.canonical_selectors import ClusterRow
from geotech_extract.dedup.data_types import CPT_TABLE_CONFIG, TableConfig
from geotech_extract.dedup.executor import apply_merge_plan
from geotech_extract.dedup.pass0_within_record import (
    apply_within_record_consolidation_plan,
    generate_within_record_consolidation_plan,
)
from geotech_extract.dedup.pass1_hash import generate_hash_merge_plan
from geotech_extract.dedup.plausibility import is_useful_value
from geotech_extract.dedup.schema import apply_dedup_schema
from geotech_extract.dedup.supplemental_consolidation import (
    consolidate_within_record_supplemental,
)
from geotech_extract.parameters import dedup_parameters
from tests.legacy.dedup.conftest import add_cpt_record, add_cpt_report

_SETTINGS = dedup_parameters(load_defaults()["parameters"])
_THRESHOLDS = {"trace_score_max": 0.05, "trace_resample_step_m": 0.05}
_TRACE = [(0.1, 1.0, 0.01, 0.0), (0.2, 1.1, 0.011, 0.0)]


def _changed(*keys: str, value: object) -> dict:
    """Return the default settings with one nested value replaced."""
    settings = copy.deepcopy(dict(_SETTINGS))
    table = settings
    for key in keys[:-1]:
        table = table[key]
    table[keys[-1]] = value
    return settings


def _start_run(conn: sqlite3.Connection) -> int:
    apply_dedup_schema(conn)
    cur = conn.execute(
        "INSERT INTO dedup_run (started_at, source_db_path, script_version, config_snapshot_json) "
        "VALUES (?, ?, ?, ?)",
        ("2026-05-20T00:00:00Z", ":memory:", "test", "{}"),
    )
    return cur.lastrowid


def highest_report_id(
    cluster_rows: Sequence[ClusterRow], table_cfg: TableConfig
) -> int:
    """Pick the report with the highest id: the opposite of the default."""
    return max(row.report_id for row in cluster_rows)


def test_plausibility_range_comes_from_the_settings() -> None:
    wider = _changed(
        "field_plausibility_ranges", "cptreport", "extracted_gwl_m", value=[0.01, 99.0]
    )
    assert not is_useful_value(60.0, "cptreport", "extracted_gwl_m", _SETTINGS)
    assert is_useful_value(60.0, "cptreport", "extracted_gwl_m", wider)
    # The same value in a table or a column without a range is always useful.
    assert is_useful_value(60.0, "cptreport", "max_depth_m", _SETTINGS)
    assert is_useful_value(60.0, "no_such_table", "extracted_gwl_m", _SETTINGS)


def test_plausibility_without_any_ranges_only_rejects_null() -> None:
    assert is_useful_value(60.0, "cptreport", "extracted_gwl_m", {})
    assert not is_useful_value(None, "cptreport", "extracted_gwl_m", {})
    # Text is never range-checked.
    assert is_useful_value("deep", "cptreport", "extracted_gwl_m", _SETTINGS)


@pytest.mark.parametrize(
    ("settings", "expected_latitude"),
    [
        (_SETTINGS, -41.0),
        (
            _changed(
                "field_plausibility_ranges", "nzgdrecord", "latitude", value=[-90, 90]
            ),
            -1.0,
        ),
    ],
)
def test_cross_record_merge_uses_the_given_plausibility_ranges(
    fresh_db: sqlite3.Connection, settings: dict, expected_latitude: float
) -> None:
    """The canonical record's latitude is replaced only if the settings call it implausible."""
    add_cpt_record(fresh_db, nzgd_id=1, lat=-1.0, investigation_name="Site A")
    add_cpt_record(fresh_db, nzgd_id=2, lat=-41.0)
    add_cpt_report(fresh_db, cpt_id=10, nzgd_id=1, trace=_TRACE)
    add_cpt_report(fresh_db, cpt_id=20, nzgd_id=2, trace=_TRACE)
    run_id = _start_run(fresh_db)

    plan = generate_hash_merge_plan(fresh_db, CPT_TABLE_CONFIG)
    apply_merge_plan(fresh_db, plan, run_id, CPT_TABLE_CONFIG, settings)

    latitude = fresh_db.execute(
        "SELECT latitude FROM nzgdrecord WHERE merged_into_nzgd_id IS NULL"
    ).fetchone()[0]
    assert latitude == expected_latitude


@pytest.mark.parametrize(
    ("settings", "expected_gwl"),
    [
        (_SETTINGS, 5.2),
        (
            _changed(
                "field_plausibility_ranges",
                "cptreport",
                "extracted_gwl_m",
                value=[0.0, 50.0],
            ),
            0.0,
        ),
    ],
)
def test_within_record_consolidation_uses_the_given_plausibility_ranges(
    fresh_db: sqlite3.Connection, settings: dict, expected_gwl: float
) -> None:
    """The canonical report's zero groundwater level is kept only if the settings allow zero."""
    add_cpt_record(fresh_db, nzgd_id=1)
    add_cpt_report(fresh_db, 10, 1, _TRACE, source_file="A.xlsx_sheet_Data")
    add_cpt_report(fresh_db, 11, 1, [], source_file="A.xlsx_sheet_Header")
    fresh_db.execute("UPDATE cptreport SET extracted_gwl_m = 0 WHERE cpt_id = 10")
    fresh_db.execute("UPDATE cptreport SET extracted_gwl_m = 5.2 WHERE cpt_id = 11")
    run_id = _start_run(fresh_db)

    plan = generate_within_record_consolidation_plan(
        fresh_db, CPT_TABLE_CONFIG, _THRESHOLDS, settings
    )
    counts = apply_within_record_consolidation_plan(
        fresh_db, plan, run_id, CPT_TABLE_CONFIG, settings
    )

    assert counts == (1, 1)
    gwl = fresh_db.execute(
        "SELECT extracted_gwl_m FROM cptreport WHERE cpt_id = 10"
    ).fetchone()[0]
    assert gwl == expected_gwl


@pytest.mark.parametrize(
    ("settings", "expected_canonical"),
    [
        (_SETTINGS, 10),
        (
            _changed(
                "within_record",
                "canonical_selector",
                value=f"{__name__}.highest_report_id",
            ),
            11,
        ),
        # Without the setting, the packaged selector is used.
        (
            {key: value for key, value in _SETTINGS.items() if key != "within_record"},
            10,
        ),
    ],
)
def test_within_record_plan_uses_the_selector_the_settings_name(
    fresh_db: sqlite3.Connection, settings: dict, expected_canonical: int
) -> None:
    add_cpt_record(fresh_db, nzgd_id=1)
    add_cpt_report(fresh_db, 10, 1, _TRACE, source_file="A.xlsx_sheet_Data")
    add_cpt_report(fresh_db, 11, 1, _TRACE, source_file="A.xlsx_sheet_Copy")
    _start_run(fresh_db)

    plan = generate_within_record_consolidation_plan(
        fresh_db, CPT_TABLE_CONFIG, _THRESHOLDS, settings
    )

    assert [entry.canonical_report_id for entry in plan] == [expected_canonical]


def test_an_explicit_selector_wins_over_the_settings(
    fresh_db: sqlite3.Connection,
) -> None:
    add_cpt_record(fresh_db, nzgd_id=1)
    add_cpt_report(fresh_db, 10, 1, _TRACE, source_file="A.xlsx_sheet_Data")
    add_cpt_report(fresh_db, 11, 1, _TRACE, source_file="A.xlsx_sheet_Copy")
    _start_run(fresh_db)

    plan = generate_within_record_consolidation_plan(
        fresh_db,
        CPT_TABLE_CONFIG,
        _THRESHOLDS,
        _SETTINGS,
        canonical_selector=highest_report_id,
    )

    assert [entry.canonical_report_id for entry in plan] == [11]


@pytest.mark.parametrize(
    ("settings", "expected_depths", "expect_conflict"),
    [
        # 0.75 and 0.80 are 0.05 apart: within the default 0.5, so one is chosen.
        (_SETTINGS, {1: 0.75, 2: 0.75, 3: 0.80}, False),
        # With a threshold of 0.01 they conflict, and nothing is filled.
        (
            _changed(
                "within_record_supplemental",
                "small_spread_threshold",
                "predrill_depth_m",
                value=0.01,
            ),
            {1: None, 2: 0.75, 3: 0.80},
            True,
        ),
    ],
)
def test_supplemental_consolidation_uses_the_given_spread_threshold(
    fresh_db: sqlite3.Connection,
    settings: dict,
    expected_depths: dict,
    expect_conflict: bool,
) -> None:
    trace = [(0.1, 1.0, 0.01, 0.0)]
    add_cpt_record(fresh_db, nzgd_id=7)
    add_cpt_report(fresh_db, 1, 7, trace, source_file="a.ags_sheet_0")
    add_cpt_report(fresh_db, 2, 7, trace, source_file="a.xls_sheet_Data")
    add_cpt_report(fresh_db, 3, 7, trace, source_file="a.txt_sheet_0")
    fresh_db.execute("UPDATE cptreport SET predrill_depth_m=0.75 WHERE cpt_id=2")
    fresh_db.execute("UPDATE cptreport SET predrill_depth_m=0.80 WHERE cpt_id=3")
    run_id = _start_run(fresh_db)

    consolidate_within_record_supplemental(fresh_db, CPT_TABLE_CONFIG, run_id, settings)

    depths = dict(fresh_db.execute("SELECT cpt_id, predrill_depth_m FROM cptreport"))
    assert depths == expected_depths
    conflicts = fresh_db.execute(
        "SELECT metadata_conflicts_json FROM dedup_audit WHERE canonical_nzgd_id = 7"
    ).fetchone()[0]
    assert (conflicts is not None) == expect_conflict
    if expect_conflict:
        assert json.loads(conflicts) == {
            "predrill_depth_m": {"values": [0.75, 0.8], "spread": pytest.approx(0.05)}
        }


def test_supplemental_consolidation_uses_the_given_plausibility_ranges(
    fresh_db: sqlite3.Connection,
) -> None:
    """A zero groundwater level is overridden by default, and kept if the settings allow zero."""
    trace = [(0.1, 1.0, 0.01, 0.0)]
    add_cpt_record(fresh_db, nzgd_id=6)
    add_cpt_report(fresh_db, 1, 6, trace, source_file="a.ags_sheet_0")
    add_cpt_report(fresh_db, 2, 6, trace, source_file="a.xls_sheet_Data")
    fresh_db.execute("UPDATE cptreport SET extracted_gwl_m=0 WHERE cpt_id=1")
    fresh_db.execute("UPDATE cptreport SET extracted_gwl_m=30 WHERE cpt_id=2")
    run_id = _start_run(fresh_db)
    zero_allowed = _changed(
        "field_plausibility_ranges", "cptreport", "extracted_gwl_m", value=[0.0, 50.0]
    )

    # Zero and 30 are both plausible and far apart: a conflict, so nothing changes.
    consolidate_within_record_supplemental(
        fresh_db, CPT_TABLE_CONFIG, run_id, zero_allowed
    )
    assert dict(fresh_db.execute("SELECT cpt_id, extracted_gwl_m FROM cptreport")) == {
        1: 0.0,
        2: 30.0,
    }

    # By default zero is not plausible, so the other value replaces it.
    consolidate_within_record_supplemental(
        fresh_db, CPT_TABLE_CONFIG, run_id, _SETTINGS
    )
    assert dict(fresh_db.execute("SELECT cpt_id, extracted_gwl_m FROM cptreport")) == {
        1: 30.0,
        2: 30.0,
    }


def test_the_dedup_and_index_modules_do_not_load_the_transitional_constants() -> None:
    """None of them can read a setting from a module global.

    Run in a fresh interpreter, because other tests import the constants, and
    without the settings file the constants need.
    """
    script = (
        "import importlib, pkgutil, sys\n"
        "import geotech_extract.dedup\n"
        "for module in pkgutil.iter_modules(geotech_extract.dedup.__path__):\n"
        "    importlib.import_module(f'geotech_extract.dedup.{module.name}')\n"
        "import geotech_extract.context.rasters\n"
        "import geotech_extract.context.record_index\n"
        "assert 'geotech_extract.dedup.run' in sys.modules\n"
        "assert 'geotech_extract.dedup.summary' in sys.modules\n"
        "assert 'geotech_extract.constants' not in sys.modules\n"
    )
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "GEX_LEGACY_SETTINGS"
    }
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    assert done.returncode == 0, done.stderr
