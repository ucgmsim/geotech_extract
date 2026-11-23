"""Report what differs between two runs that keep their outputs the same way.

For checking a change in behaviour: run the same steps on the same inputs
before and after the change, then read here which files, tables, columns and
rows it altered. Output that differs from run to run (wall-clock times, logs,
the configuration written for the run) is left out, by the rules of the
equivalence comparison.

    python -m tools.reference.diff_report BEFORE AFTER
"""

import csv
import filecmp
import fnmatch
import gzip
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from tools.reference.rules import RULES

# A run's own files and its source files, which are not outputs.
_SKIPPED = (*RULES.ignored_paths, "config.toml", ".lock", "files/*")
_SAMPLES = 3


def _files(root: Path) -> set[str]:
    """List the regular files under a root, by relative path."""
    names = set()
    for folder, _folders, files in os.walk(root):
        for file_name in files:
            path = Path(folder) / file_name
            name = path.relative_to(root).as_posix()
            skipped = any(fnmatch.fnmatch(name, pattern) for pattern in _SKIPPED)
            if not skipped and not path.is_symlink():
                names.add(name)
    return names


def _csv_rows(path: Path, ignored: frozenset[str]) -> list[tuple[str, ...]]:
    """Read a CSV file, gzipped or not, without the ignored columns."""
    data = path.read_bytes()
    if path.name.endswith(".gz"):
        data = gzip.decompress(data)
    rows = list(csv.reader(data.decode("utf-8", errors="replace").splitlines()))
    if not rows:
        return []
    kept = [position for position, name in enumerate(rows[0]) if name not in ignored]
    return [
        tuple(row[position] for position in kept if position < len(row)) for row in rows
    ]


def _csv_lines(name: str, before: Path, after: Path) -> list[str]:
    """Describe how two CSV files differ; nothing if only ignored columns do."""
    ignored = RULES.ignored_csv_columns.get(Path(name).name, frozenset())
    old, new = _csv_rows(before, ignored), _csv_rows(after, ignored)
    if old == new:
        return []
    if old[:1] != new[:1]:
        headers = " -> ".join(",".join(rows[0]) if rows else "" for rows in (old, new))
        return [f"{name}: columns differ: {headers}"]
    only_before = Counter(old) - Counter(new)
    only_after = Counter(new) - Counter(old)
    if not only_before and not only_after:
        return [f"{name}: the same lines in another order"]
    lines = [
        (
            f"{name}: {sum(only_before.values())} lines only before, "
            f"{sum(only_after.values())} only after"
        )
    ]
    for side, rows in (("before", only_before), ("after", only_after)):
        lines += [f"  {side}: {','.join(row)}" for row in sorted(rows)[:_SAMPLES]]
    return lines


def _columns(connection: sqlite3.Connection, side: str, table: str) -> list[tuple]:
    """Return a table's columns as (name, position in the primary key)."""
    rows = connection.execute(f'PRAGMA {side}.table_info("{table}")')
    return [(row[1], row[5]) for row in rows]


def _table_lines(connection: sqlite3.Connection, table: str) -> list[str]:
    """Describe how one table differs between the two attached databases."""
    columns = _columns(connection, "before", table)
    after_columns = _columns(connection, "after", table)
    if columns != after_columns:
        names = " -> ".join(
            ",".join(name for name, _key in side) for side in (columns, after_columns)
        )
        return [f"  {table}: columns differ: {names}"]
    ignored = RULES.ignored_columns.get(table, frozenset())
    compared = [name for name, _key in columns if name not in ignored]
    if not compared:
        return []
    quoted = ", ".join(f'"{name}"' for name in compared)

    def counted(side: str) -> str:
        return f'SELECT {quoted}, COUNT(*) FROM {side}."{table}" GROUP BY {quoted}'

    def count(query: str) -> int:
        return connection.execute(f"SELECT COUNT(*) FROM ({query})").fetchone()[0]

    only_before = count(f"{counted('before')} EXCEPT {counted('after')}")
    only_after = count(f"{counted('after')} EXCEPT {counted('before')}")
    if not only_before and not only_after:
        return []
    rows_before = count(f'SELECT 1 FROM before."{table}"')
    rows_after = count(f'SELECT 1 FROM after."{table}"')
    lines = [
        (
            f"  {table}: {rows_before} rows before, {rows_after} after; "
            f"{only_before} only before, {only_after} only after"
        )
    ]
    keys = [name for name, key in sorted(columns, key=lambda c: c[1]) if key > 0]
    if not keys:
        return lines
    same_key = " AND ".join(f'b."{key}" = a."{key}"' for key in keys)
    key_values = ", ".join(f'b."{key}"' for key in keys)
    for column in compared:
        if column in keys:
            continue
        changed = (
            f'FROM before."{table}" b JOIN after."{table}" a ON {same_key} '
            f'WHERE b."{column}" IS NOT a."{column}"'
        )
        number = connection.execute(f"SELECT COUNT(*) {changed}").fetchone()[0]
        if not number:
            continue
        samples = connection.execute(
            f'SELECT {key_values}, b."{column}", a."{column}" {changed} '
            f"ORDER BY {key_values} LIMIT {_SAMPLES}"
        ).fetchall()
        shown = "; ".join(
            ", ".join(
                f"{key}={value}" for key, value in zip(keys, sample, strict=False)
            )
            + f": {sample[-2]} -> {sample[-1]}"
            for sample in samples
        )
        lines.append(f"    {column}: {number} changed, such as {shown}")
    return lines


def _database_lines(name: str, before: Path, after: Path) -> list[str]:
    """Describe how two databases differ, table by table."""
    connection = sqlite3.connect("file::memory:", uri=True)
    try:
        for side, path in (("before", before), ("after", after)):
            connection.execute(
                f"ATTACH DATABASE ? AS {side}", (f"{path.resolve().as_uri()}?mode=ro",)
            )
        tables = {
            side: {
                row[0]
                for row in connection.execute(
                    f"SELECT name FROM {side}.sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            for side in ("before", "after")
        }
        lines = []
        for table in sorted(tables["before"] | tables["after"]):
            if table in RULES.ignored_tables:
                continue
            if table not in tables["after"]:
                lines.append(f"  {table}: only before")
            elif table not in tables["before"]:
                lines.append(f"  {table}: only after")
            else:
                lines += _table_lines(connection, table)
    finally:
        connection.close()
    return [name, *lines] if lines else []


def diff_report(before: Path, after: Path) -> list[str]:
    """Describe every difference between the outputs of two runs.

    Parameters
    ----------
    before : Path
        The folder of the run made before the change.
    after : Path
        The folder of the run made after it, laid out the same way.

    Returns
    -------
    list[str]
        The lines of the report: first the files that only one run has,
        then, for each file of both that differs, what differs. For a
        database that is each table's row counts, the rows only one side
        has and, where the table has a primary key, how many rows changed
        in each column, with examples. For a CSV file it is the lines only
        one side has, with examples. Files that are the same, and columns
        and paths that differ from run to run, are left out; no lines means
        no difference.
    """
    old, new = _files(before), _files(after)
    lines = [f"only before: {name}" for name in sorted(old - new)]
    lines += [f"only after: {name}" for name in sorted(new - old)]
    for name in sorted(old & new):
        old_path, new_path = before / name, after / name
        if filecmp.cmp(old_path, new_path, shallow=False):
            continue
        if name.endswith(".db"):
            lines += _database_lines(name, old_path, new_path)
        elif name.endswith((".csv", ".csv.gz")):
            lines += _csv_lines(name, old_path, new_path)
        else:
            lines.append(f"{name}: differs")
    return lines


if __name__ == "__main__":
    print(
        "\n".join(diff_report(Path(sys.argv[1]), Path(sys.argv[2]))) or "no difference"
    )
