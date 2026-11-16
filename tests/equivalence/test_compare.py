import gzip
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from tools.reference.compare import (
    Difference,
    Rules,
    compare_frames,
    compare_outputs,
    compare_sqlite,
)

NO_RULES = Rules(
    ignored_columns={},
    ignored_tables=frozenset(),
    ignored_paths=(),
    require_non_empty=(),
)
ROWS = [(1, 1.5, "monday"), (2, 2.5, "monday")]


def frame() -> pd.DataFrame:
    return pd.DataFrame(
        {"Depth": [0.01, 0.02, 0.03], "qc": [1.0, np.nan, 3.0], "n": [1, 2, 3]}
    )


def write_traces(root: Path, df: pd.DataFrame | None = None) -> None:
    (root / "traces").mkdir(parents=True, exist_ok=True)
    (frame() if df is None else df).to_parquet(root / "traces" / "1.parquet")


def write_db(
    path: Path,
    rows: list[tuple[int, float, str]],
    gwl_type: str = "REAL",
    extra_table: bool = False,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute(
        f"CREATE TABLE cptreport (cpt_id INTEGER PRIMARY KEY, gwl {gwl_type}, built TEXT)"
    )
    connection.executemany("INSERT INTO cptreport VALUES (?, ?, ?)", rows)
    connection.execute("CREATE TABLE cptmeasurements (cpt_id INTEGER, depth REAL)")
    if extra_table:
        connection.execute("CREATE TABLE extra (x INTEGER)")
    connection.commit()
    connection.close()


def two_roots(tmp_path: Path) -> tuple[Path, Path]:
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    return old, new


def test_identical_trees_have_no_differences(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    for root in (old, new):
        write_traces(root)
        write_db(root / "main.db", ROWS)
        (root / "values.csv").write_text("a,b\n1,2\n")
    assert compare_outputs(old, new, NO_RULES) == []


def test_parquet_value_change_is_reported(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    write_traces(old)
    changed = frame()
    changed.loc[2, "qc"] = 3.5
    write_traces(new, changed)
    differences = compare_outputs(old, new, NO_RULES)
    assert [d.item for d in differences] == ["traces/1.parquet"]


def test_parquet_dtype_change_is_reported() -> None:
    changed = frame().astype({"n": "float64"})
    assert compare_frames(frame(), changed) is not None


def test_parquet_nan_in_the_same_cells_is_equal() -> None:
    assert compare_frames(frame(), frame()) is None


def test_parquet_column_order_change_is_reported() -> None:
    assert compare_frames(frame(), frame()[["qc", "Depth", "n"]]) is not None


def test_file_on_one_side_only_is_reported(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    write_traces(old)
    write_traces(new)
    (old / "traces" / "2.parquet").write_bytes(b"x")
    (new / "extra.txt").write_text("x")
    assert compare_outputs(old, new, NO_RULES) == [
        Difference(item="extra.txt", detail="only in new"),
        Difference(item="traces/2.parquet", detail="only in old"),
    ]


def test_sqlite_row_order_does_not_matter(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", ROWS)
    write_db(tmp_path / "new.db", ROWS[::-1])
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) == []


def test_sqlite_changed_value_is_reported(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    write_db(old / "main.db", ROWS)
    write_db(new / "main.db", [(1, 1.5, "monday"), (2, 9.9, "monday")])
    differences = compare_outputs(old, new, NO_RULES)
    assert [d.item for d in differences] == ["main.db:cptreport"]


def test_sqlite_ignored_column_may_differ(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", ROWS)
    write_db(tmp_path / "new.db", [(1, 1.5, "tuesday"), (2, 2.5, "tuesday")])
    rules = Rules({"cptreport": frozenset({"built"})}, frozenset(), (), ())
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", rules) == []
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) != []


def test_sqlite_ignored_table_may_differ(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", ROWS)
    write_db(tmp_path / "new.db", [(1, 7.0, "monday")])
    rules = Rules({}, frozenset({"cptreport"}), (), ())
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", rules) == []


def test_sqlite_declared_type_change_is_reported(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", ROWS, gwl_type="REAL")
    write_db(tmp_path / "new.db", ROWS, gwl_type="NUMERIC")
    differences = compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES)
    assert [d.item for d in differences] == ["old.db:cptreport"]
    assert "columns" in differences[0].detail


def test_sqlite_extra_table_is_reported(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", ROWS)
    write_db(tmp_path / "new.db", ROWS, extra_table=True)
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) == [
        Difference(item="old.db:extra", detail="only in new")
    ]


def test_csv_gz_with_same_text_but_different_gzip_bytes_is_equal(
    tmp_path: Path,
) -> None:
    old, new = two_roots(tmp_path)
    for root, level in ((old, 1), (new, 9)):
        with gzip.open(root / "index.csv.gz", "wt", compresslevel=level) as handle:
            handle.write("id,name\n" + "1,aaaaaaaaaaaaaaaaaaaa\n" * 200)
    assert (old / "index.csv.gz").read_bytes() != (new / "index.csv.gz").read_bytes()
    assert compare_outputs(old, new, NO_RULES) == []


def test_csv_first_differing_line_is_reported(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    (old / "values.csv").write_text("a,b\n1,2\n3,4\n5,6\n")
    (new / "values.csv").write_text("a,b\n1,2\n3,9\n5,6\n")
    differences = compare_outputs(old, new, NO_RULES)
    assert [d.item for d in differences] == ["values.csv"]
    assert "line 3" in differences[0].detail


def test_ignored_paths_are_skipped(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    for root, text in ((old, "took 3 s"), (new, "took 4 s")):
        (root / "logs").mkdir()
        (root / "logs" / "step.log").write_text(text)
    assert compare_outputs(old, new, NO_RULES) != []
    assert compare_outputs(old, new, Rules({}, frozenset(), ("logs/*",), ())) == []


def test_require_non_empty_fails_on_missing_file(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    rules = Rules({}, frozenset(), (), ("main.db:cptreport",))
    differences = compare_outputs(old, new, rules)
    assert [d.item for d in differences] == ["main.db:cptreport"]


def test_require_non_empty_fails_on_empty_table(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    for root in (old, new):
        write_db(root / "main.db", ROWS)
    rules = Rules({}, frozenset(), (), ("main.db:cptreport", "main.db:cptmeasurements"))
    differences = compare_outputs(old, new, rules)
    assert [d.item for d in differences] == ["main.db:cptmeasurements"]


def test_require_non_empty_fails_on_empty_directory(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    for root in (old, new):
        (root / "traces").mkdir()
    rules = Rules({}, frozenset(), (), ("traces",))
    assert [d.item for d in compare_outputs(old, new, rules)] == ["traces"]
    write_traces(old)
    write_traces(new)
    assert compare_outputs(old, new, rules) == []


def test_csv_ignored_column_may_differ(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    (old / "report.csv").write_text("id,merged_at\n1,monday\n2,monday\n")
    (new / "report.csv").write_text("id,merged_at\n1,tuesday\n2,tuesday\n")
    rules = Rules(
        {},
        frozenset(),
        (),
        (),
        ignored_csv_columns={"report.csv": frozenset({"merged_at"})},
    )
    assert compare_outputs(old, new, NO_RULES) != []
    assert compare_outputs(old, new, rules) == []
    (new / "report.csv").write_text("id,merged_at\n1,tuesday\n3,tuesday\n")
    differences = compare_outputs(old, new, rules)
    assert [d.item for d in differences] == ["report.csv"]
    assert "line 3" in differences[0].detail


def test_sqlite_declared_replacement_is_applied_to_the_old_side(tmp_path: Path) -> None:
    write_db(tmp_path / "old.db", [(1, 1.5, "old_name.dedup.selector")])
    write_db(tmp_path / "new.db", [(1, 1.5, "new_name.dedup.selector")])
    write_db(tmp_path / "other.db", [(1, 1.5, "new_name.dedup.something_else")])
    rules = Rules(
        {},
        frozenset(),
        (),
        (),
        declared_replacements={"cptreport.built": (("old_name.", "new_name."),)},
    )
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) != []
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", rules) == []
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "other.db", rules) != []


def one_file(tmp_path: Path, name: str, old: bytes, new: bytes) -> list[Difference]:
    old_root, new_root = two_roots(tmp_path)
    (old_root / name).write_bytes(old)
    (new_root / name).write_bytes(new)
    return compare_outputs(old_root, new_root, NO_RULES)


def parquet_pair(
    tmp_path: Path, old: pd.DataFrame, new: pd.DataFrame
) -> list[Difference]:
    old_root, new_root = two_roots(tmp_path)
    old.to_parquet(old_root / "t.parquet")
    new.to_parquet(new_root / "t.parquet")
    return compare_outputs(old_root, new_root, NO_RULES)


def test_parquet_attrs_change_is_reported(tmp_path: Path) -> None:
    old, new = frame(), frame()
    old.attrs = {"explicit_unit_conversions": "none"}
    new.attrs = {"explicit_unit_conversions": "kPa to MPa"}
    assert [d.item for d in parquet_pair(tmp_path, old, new)] == ["t.parquet"]


def test_parquet_negative_zero_is_reported(tmp_path: Path) -> None:
    old = pd.DataFrame({"u": [0.0, 1.0]})
    new = pd.DataFrame({"u": [-0.0, 1.0]})
    assert [d.item for d in parquet_pair(tmp_path, old, new)] == ["t.parquet"]


def test_parquet_index_kind_change_is_reported(tmp_path: Path) -> None:
    old = frame()
    new = frame().set_index(pd.Index([0, 1, 2], dtype="int64"))
    assert [d.item for d in parquet_pair(tmp_path, old, new)] == ["t.parquet"]


def test_unreadable_parquet_is_a_difference_not_a_crash(tmp_path: Path) -> None:
    old_root, new_root = two_roots(tmp_path)
    frame().to_parquet(old_root / "t.parquet")
    (new_root / "t.parquet").write_bytes(b"")
    assert [d.item for d in compare_outputs(old_root, new_root, NO_RULES)] == [
        "t.parquet"
    ]


def loose_db(path: Path, value: object, extra_sql: str = "") -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (id INTEGER, x)")
    connection.execute("INSERT INTO t VALUES (1, ?)", (value,))
    if extra_sql:
        connection.execute(extra_sql)
    connection.commit()
    connection.close()


def test_sqlite_integer_versus_real_is_reported(tmp_path: Path) -> None:
    loose_db(tmp_path / "old.db", 1)
    loose_db(tmp_path / "new.db", 1.0)
    differences = compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES)
    assert [d.item for d in differences] == ["old.db:t"]


def test_sqlite_dropped_index_is_reported(tmp_path: Path) -> None:
    loose_db(tmp_path / "old.db", 1, "CREATE INDEX t_id ON t (id)")
    loose_db(tmp_path / "new.db", 1)
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) == [
        Difference(item="old.db:t_id", detail="only in old")
    ]


def test_sqlite_added_view_is_reported(tmp_path: Path) -> None:
    loose_db(tmp_path / "old.db", 1)
    loose_db(tmp_path / "new.db", 1, "CREATE VIEW v AS SELECT id FROM t")
    assert compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES) == [
        Difference(item="old.db:v", detail="only in new")
    ]


def test_sqlite_constraint_change_is_reported(tmp_path: Path) -> None:
    for name, constraint in (("old.db", ""), ("new.db", " NOT NULL")):
        connection = sqlite3.connect(tmp_path / name)
        connection.execute(f"CREATE TABLE t (id INTEGER{constraint})")
        connection.execute("INSERT INTO t VALUES (1)")
        connection.commit()
        connection.close()
    differences = compare_sqlite(tmp_path / "old.db", tmp_path / "new.db", NO_RULES)
    assert [d.item for d in differences] == ["old.db:t"]


def test_csv_line_ending_change_is_reported(tmp_path: Path) -> None:
    differences = one_file(tmp_path, "v.csv", b"a,b\n1,2\n", b"a,b\r\n1,2\r\n")
    assert [d.item for d in differences] == ["v.csv"]


def test_csv_missing_final_newline_is_reported(tmp_path: Path) -> None:
    differences = one_file(tmp_path, "v.csv", b"a,b\n1,2\n", b"a,b\n1,2")
    assert [d.item for d in differences] == ["v.csv"]


def test_csv_with_ignored_column_still_reports_an_extra_cell(tmp_path: Path) -> None:
    old_root, new_root = two_roots(tmp_path)
    (old_root / "r.csv").write_text("id,at\n1,monday\n")
    (new_root / "r.csv").write_text("id,at\n1,tuesday,extra\n")
    rules = Rules(
        {}, frozenset(), (), (), ignored_csv_columns={"r.csv": frozenset({"at"})}
    )
    assert [d.item for d in compare_outputs(old_root, new_root, rules)] == ["r.csv"]


def test_symbolic_link_is_reported(tmp_path: Path) -> None:
    old_root, new_root = two_roots(tmp_path)
    for root in (old_root, new_root):
        (root / "real").mkdir()
        (root / "real" / "a.txt").write_text("x")
        (root / "link").symlink_to(root / "real", target_is_directory=True)
    differences = compare_outputs(old_root, new_root, NO_RULES)
    assert [d.item for d in differences] == ["link"]
    assert "symbolic link" in differences[0].detail


def test_require_non_empty_fails_on_a_directory_of_empty_files(tmp_path: Path) -> None:
    old_root, new_root = two_roots(tmp_path)
    for root in (old_root, new_root):
        (root / "traces").mkdir()
        (root / "traces" / "1.parquet").write_bytes(b"")
    rules = Rules({}, frozenset(), (), ("traces",))
    assert [d.item for d in compare_outputs(old_root, new_root, rules)] == ["traces"]


def test_a_renamed_folder_is_compared_under_its_old_name(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    (old / "traces").mkdir()
    (new / "results" / "traces").mkdir(parents=True)
    (old / "traces" / "1.txt").write_text("same")
    (new / "results" / "traces" / "1.txt").write_text("same")
    (old / "traces" / "2.txt").write_text("before")
    (new / "results" / "traces" / "2.txt").write_text("after")
    rules = Rules({}, frozenset(), (), (), renamed_paths={"results/traces": "traces"})

    assert compare_outputs(old, new, rules) == [
        Difference("traces/2.txt", "bytes differ")
    ]


def test_a_renamed_file_keeps_the_rules_written_for_its_old_name(
    tmp_path: Path,
) -> None:
    old, new = two_roots(tmp_path)
    (new / "reports").mkdir()
    (old / "old_summary.csv").write_text("id,when\n1,monday\n")
    (new / "reports" / "summary.csv").write_text("id,when\n1,tuesday\n")
    rules = Rules(
        {},
        frozenset(),
        (),
        (),
        ignored_csv_columns={"old_summary.csv": frozenset({"when"})},
        renamed_paths={"reports/summary.csv": "old_summary.csv"},
    )

    assert compare_outputs(old, new, rules) == []


def test_a_renamed_path_does_not_match_a_longer_name(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    (new / "results").mkdir()
    (new / "results" / "tracesextra.txt").write_text("x")
    rules = Rules({}, frozenset(), (), (), renamed_paths={"results/traces": "traces"})

    assert compare_outputs(old, new, rules) == [
        Difference("results/tracesextra.txt", "only in new")
    ]


def test_required_outputs_are_found_under_their_new_names(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    write_traces(old)
    (new / "results").mkdir()
    write_traces(new / "results")
    write_db(old / "main.db", ROWS)
    (new / "databases").mkdir()
    write_db(new / "databases" / "main.db", ROWS)
    rules = Rules(
        {},
        frozenset(),
        (),
        ("traces", "main.db:cptreport"),
        renamed_paths={"results/traces": "traces", "databases/main.db": "main.db"},
    )

    assert compare_outputs(old, new, rules) == []


def test_a_required_output_missing_under_its_new_name_is_reported(
    tmp_path: Path,
) -> None:
    old, new = two_roots(tmp_path)
    write_traces(old)
    write_traces(new)
    rules = Rules(
        {}, frozenset(), (), ("traces",), renamed_paths={"results/traces": "traces"}
    )

    assert Difference("traces", "missing or empty") in compare_outputs(old, new, rules)


def test_two_new_files_with_one_old_name_are_reported(tmp_path: Path) -> None:
    old, new = two_roots(tmp_path)
    (old / "a.txt").write_text("x")
    (new / "a.txt").write_text("x")
    (new / "b.txt").write_text("x")
    rules = Rules({}, frozenset(), (), (), renamed_paths={"b.txt": "a.txt"})

    assert Difference("a.txt", "two files of the new side map to this name") in (
        compare_outputs(old, new, rules)
    )
