"""Compare two sets of pipeline outputs for exact equality."""

import csv
import fnmatch
import gzip
import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

import pandas as pd


@dataclass(frozen=True)
class Difference:
    """One way in which two sets of outputs differ."""

    item: str
    detail: str


@dataclass(frozen=True)
class Rules:
    """What a comparison may ignore and what it must find.

    `ignored_columns` maps a database table name to columns whose values are
    run-dependent, and `ignored_csv_columns` does the same for a CSV file,
    named by its path relative to the output root. `ignored_paths` are glob
    patterns relative to the output root. `declared_replacements` maps a
    ``table.column`` to text replacements applied to the old side's values
    before comparing: an intended, named difference between old and new, as
    opposed to output that differs from run to run. `require_non_empty` lists relative paths, or ``path:table`` entries,
    that must exist on both sides and hold at least one file or row.
    """

    ignored_columns: Mapping[str, frozenset[str]]
    ignored_tables: frozenset[str]
    ignored_paths: tuple[str, ...]
    require_non_empty: tuple[str, ...]
    ignored_csv_columns: Mapping[str, frozenset[str]] = field(default_factory=dict)
    declared_replacements: Mapping[str, tuple[tuple[str, str], ...]] = field(
        default_factory=dict
    )


def compare_frames(old: pd.DataFrame, new: pd.DataFrame) -> str | None:
    """Describe the first mismatch between two frames, or return None if equal.

    Column names and order, dtypes, the index and every value must match
    exactly. A missing value equals a missing value in the same cell.
    """
    try:
        pd.testing.assert_frame_equal(old, new, check_exact=True)
    except AssertionError as error:
        return " ".join(str(error).split())[:300]
    return None


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    )
    return {name for (name,) in rows}


def _columns(connection: sqlite3.Connection, table: str) -> list[tuple[str, str]]:
    rows = connection.execute(f'PRAGMA table_info("{table}")')
    return [(name, declared_type) for _, name, declared_type, *_ in rows]


def _sorted_rows(
    connection: sqlite3.Connection, table: str, columns: list[str]
) -> Iterator[tuple[object, ...]]:
    selected = ", ".join(f'"{column}"' for column in columns)
    order = ", ".join(str(position) for position in range(1, len(columns) + 1))
    return iter(
        connection.execute(f'SELECT {selected} FROM "{table}" ORDER BY {order}')
    )


def _with_replacements(
    row: tuple[object, ...], replacements: Mapping[int, tuple[tuple[str, str], ...]]
) -> tuple[object, ...]:
    """Apply the declared text replacements to the text cells of one row."""
    cells = list(row)
    for index, pairs in replacements.items():
        cell = cells[index]
        if isinstance(cell, str):
            for old_text, new_text in pairs:
                cell = cell.replace(old_text, new_text)
            cells[index] = cell
    return tuple(cells)


def _compare_sqlite(old: Path, new: Path, rules: Rules, label: str) -> list[Difference]:
    differences = []
    old_connection, new_connection = _connect(old), _connect(new)
    try:
        old_tables, new_tables = _tables(old_connection), _tables(new_connection)
        for table in sorted(old_tables ^ new_tables):
            side = "old" if table in old_tables else "new"
            differences.append(Difference(f"{label}:{table}", f"only in {side}"))
        for table in sorted((old_tables & new_tables) - rules.ignored_tables):
            item = f"{label}:{table}"
            old_columns = _columns(old_connection, table)
            new_columns = _columns(new_connection, table)
            if old_columns != new_columns:
                differences.append(
                    Difference(item, f"columns differ: {old_columns} != {new_columns}")
                )
                continue
            ignored = rules.ignored_columns.get(table, frozenset())
            compared = [name for name, _ in old_columns if name not in ignored]
            if not compared:
                continue
            pairs = zip_longest(
                _sorted_rows(old_connection, table, compared),
                _sorted_rows(new_connection, table, compared),
            )
            replacements = {
                index: rules.declared_replacements[f"{table}.{name}"]
                for index, name in enumerate(compared)
                if f"{table}.{name}" in rules.declared_replacements
            }
            for position, (old_row, new_row) in enumerate(pairs, start=1):
                if old_row is not None and replacements:
                    old_row = _with_replacements(old_row, replacements)
                if old_row != new_row:
                    differences.append(
                        Difference(
                            item,
                            f"sorted row {position} differs: {old_row} != {new_row}",
                        )
                    )
                    break
    finally:
        old_connection.close()
        new_connection.close()
    return differences


def compare_sqlite(old: Path, new: Path, rules: Rules) -> list[Difference]:
    """Compare two SQLite databases table by table.

    The table sets, each table's column names and declared types, and each
    table's rows (as a multiset over the columns not ignored) must match.
    """
    return _compare_sqlite(old, new, rules, old.name)


def _read_text(path: Path) -> list[str]:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        return handle.read().splitlines()


def _without_columns(lines: list[str], ignored: frozenset[str]) -> list[list[str]]:
    """Parse CSV lines and drop the named columns from every row."""
    rows = list(csv.reader(lines))
    if not rows:
        return rows
    kept = [position for position, name in enumerate(rows[0]) if name not in ignored]
    return [[row[position] for position in kept if position < len(row)] for row in rows]


def _compare_text(old: Path, new: Path, ignored: frozenset[str]) -> str | None:
    old_lines: list[str] | list[list[str]] = _read_text(old)
    new_lines: list[str] | list[list[str]] = _read_text(new)
    if ignored:
        old_lines = _without_columns(_read_text(old), ignored)
        new_lines = _without_columns(_read_text(new), ignored)
    for number, (old_line, new_line) in enumerate(
        zip_longest(old_lines, new_lines), start=1
    ):
        if old_line != new_line:
            return (
                f"line {number} differs "
                f"({len(old_lines)} lines in old, {len(new_lines)} in new)"
            )
    return None


def _files(root: Path, rules: Rules) -> set[str]:
    relative = (
        path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()
    )
    return {
        name
        for name in relative
        if not any(fnmatch.fnmatch(name, pattern) for pattern in rules.ignored_paths)
    }


def _is_empty(root: Path, entry: str) -> bool:
    """Whether a required output is missing or holds nothing under `root`."""
    name, _, table = entry.partition(":")
    path = root / name
    if not path.exists():
        return True
    if table:
        connection = _connect(path)
        try:
            if table not in _tables(connection):
                return True
            return (
                connection.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone()
                is None
            )
        finally:
            connection.close()
    if path.is_dir():
        return not any(child.is_file() for child in path.rglob("*"))
    return path.stat().st_size == 0


def compare_outputs(old_root: Path, new_root: Path, rules: Rules) -> list[Difference]:
    """Compare every output file under two roots.

    Parquet files are compared as frames, SQLite databases table by table,
    CSV files (plain or gzipped) as text, and anything else byte for byte.
    A file present on one side only is a difference, and so is a required
    output that is missing or empty on either side.
    """
    differences = []
    old_files, new_files = _files(old_root, rules), _files(new_root, rules)
    for name in sorted(old_files ^ new_files):
        side = "old" if name in old_files else "new"
        differences.append(Difference(name, f"only in {side}"))
    for name in sorted(old_files & new_files):
        old, new = old_root / name, new_root / name
        if name.endswith(".parquet"):
            detail = compare_frames(pd.read_parquet(old), pd.read_parquet(new))
        elif name.endswith(".db"):
            differences.extend(_compare_sqlite(old, new, rules, name))
            continue
        elif name.endswith((".csv", ".csv.gz")):
            ignored = rules.ignored_csv_columns.get(name, frozenset())
            detail = _compare_text(old, new, ignored)
        else:
            detail = None if old.read_bytes() == new.read_bytes() else "bytes differ"
        if detail is not None:
            differences.append(Difference(name, detail))
    for entry in rules.require_non_empty:
        if _is_empty(old_root, entry) or _is_empty(new_root, entry):
            differences.append(Difference(entry, "missing or empty"))
    return differences
