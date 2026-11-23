"""The report of what a change in behaviour alters between two runs."""

import gzip
import sqlite3
from pathlib import Path

from tools.reference.diff_report import diff_report


def write_run(
    root: Path,
    *,
    groundwater: float | None = None,
    measurements: int = 1,
    matched: str = "BH01",
    run_time: str = "09:00",
) -> Path:
    """Write a small run: a database, two reports, a gzipped index and a log."""
    database = root / "results" / "spt" / "ags.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE sptreport "
            "(spt_id INTEGER PRIMARY KEY, extracted_gwl_m REAL, source_file TEXT)"
        )
        connection.executemany(
            "INSERT INTO sptreport VALUES (?, ?, ?)",
            [(1, None, "a.ags"), (2, groundwater, "b.ags")],
        )
        connection.execute("CREATE TABLE sptmeasurements (spt_id INTEGER, depth REAL)")
        connection.executemany(
            "INSERT INTO sptmeasurements VALUES (1, ?)",
            [(1.5 * (row + 1),) for row in range(measurements)],
        )
        connection.execute(
            "CREATE TABLE dedup_audit (id INTEGER PRIMARY KEY, merged_at TEXT)"
        )
        connection.execute("INSERT INTO dedup_audit VALUES (1, ?)", (run_time,))
    connection.close()
    (root / "results" / "spt" / "ags_log.csv").write_text(
        f"nzgd_id,matched\n1,{matched}\n2,BH07\n"
    )
    (root / "results" / "record_index.csv.gz").write_bytes(
        gzip.compress(b"nzgd_id\n1\n2\n", mtime=len(run_time) + int(run_time[:2]))
    )
    (root / "reports" / "dedup").mkdir(parents=True)
    (root / "reports" / "dedup" / "dedup_report.csv").write_text(
        f"id,merged_at\n1,{run_time}\n"
    )
    (root / "logs").mkdir()
    (root / "logs" / "timings.csv").write_text(run_time)
    (root / "config.toml").write_text(f"# written at {run_time}\n")
    (root / ".lock").write_text(run_time)
    return root


def test_two_runs_that_differ_only_in_run_times_have_nothing_to_report(
    tmp_path: Path,
) -> None:
    before = write_run(tmp_path / "before", run_time="09:00")
    after = write_run(tmp_path / "after", run_time="10:30")

    assert diff_report(before, after) == []


def test_a_changed_cell_is_reported_by_table_column_and_key(tmp_path: Path) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after", groundwater=4.1, run_time="10:30")

    assert diff_report(before, after) == [
        "results/spt/ags.db",
        "  sptreport: 2 rows before, 2 after; 1 only before, 1 only after",
        "    extracted_gwl_m: 1 changed, such as spt_id=2: None -> 4.1",
    ]


def test_rows_of_a_table_without_a_key_are_counted(tmp_path: Path) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after", measurements=3)

    assert diff_report(before, after) == [
        "results/spt/ags.db",
        "  sptmeasurements: 1 rows before, 3 after; 0 only before, 2 only after",
    ]


def test_a_changed_line_of_a_csv_file_is_shown(tmp_path: Path) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after", matched="BH02")

    assert diff_report(before, after) == [
        "results/spt/ags_log.csv: 1 lines only before, 1 only after",
        "  before: 1,BH01",
        "  after: 1,BH02",
    ]


def test_a_file_of_one_run_only_is_named_first(tmp_path: Path) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after", groundwater=4.1)
    (after / "results" / "spt" / "readings.csv").write_text("nzgd_id\n2\n")
    (before / "results" / "old.txt").write_text("gone")
    (after / "results" / "spt" / "ags_log.csv").write_text("nzgd_id\n1\n2\n")
    (before / "reports" / "notes.txt").write_text("one")
    (after / "reports" / "notes.txt").write_text("two")

    assert diff_report(before, after) == [
        "only before: results/old.txt",
        "only after: results/spt/readings.csv",
        "reports/notes.txt: differs",
        "results/spt/ags.db",
        "  sptreport: 2 rows before, 2 after; 1 only before, 1 only after",
        "    extracted_gwl_m: 1 changed, such as spt_id=2: None -> 4.1",
        "results/spt/ags_log.csv: columns differ: nzgd_id,matched -> nzgd_id",
    ]


def test_a_table_of_one_run_only_is_named(tmp_path: Path) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after")
    with sqlite3.connect(after / "results" / "spt" / "ags.db") as connection:
        connection.execute("CREATE TABLE readings (depth REAL)")
        connection.execute("ALTER TABLE sptmeasurements ADD COLUMN remark TEXT")
    connection.close()

    assert diff_report(before, after) == [
        "results/spt/ags.db",
        "  readings: only after",
        "  sptmeasurements: columns differ: spt_id,depth -> spt_id,depth,remark",
    ]


def test_a_folder_name_with_url_characters_does_not_hide_a_difference(
    tmp_path: Path,
) -> None:
    before = write_run(tmp_path / "odd #1?" / "before")
    after = write_run(tmp_path / "odd #1?" / "after", groundwater=4.1)

    assert diff_report(before, after)[:2] == [
        "results/spt/ags.db",
        "  sptreport: 2 rows before, 2 after; 1 only before, 1 only after",
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["odd #1?"]
    assert sorted(path.name for path in (tmp_path / "odd #1?").iterdir()) == [
        "after",
        "before",
    ]


def test_a_csv_file_with_the_same_lines_in_another_order_is_said_to_be_so(
    tmp_path: Path,
) -> None:
    before = write_run(tmp_path / "before")
    after = write_run(tmp_path / "after")
    (after / "results" / "spt" / "ags_log.csv").write_text(
        "nzgd_id,matched\n2,BH07\n1,BH01\n"
    )

    assert diff_report(before, after) == [
        "results/spt/ags_log.csv: the same lines in another order"
    ]
