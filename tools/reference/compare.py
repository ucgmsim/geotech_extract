"""Compare two sets of pipeline outputs for exact equality.

Two files that are byte-for-byte identical are equal. Anything else is a
difference, except where the rules name output that is expected to differ: a
database (rows are compared with their storage types, and the definitions of
every table, index, view and trigger must match) or a CSV file with ignored
columns.
"""

import csv
import filecmp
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
    patterns relative to the output root. `require_non_empty` lists relative
    paths, or ``path:table`` entries, that must exist on both sides and hold
    at least one non-empty file or one row. `declared_replacements` maps a
    ``table.column`` to text replacements applied to the old side's values
    before comparing: an intended, named difference between old and new, as
    opposed to output that differs from run to run. `renamed_paths` maps a
    file or a folder of the new side to its name on the old side (``"."`` for
    a folder whose files are at the top of the old side), for a new side that
    keeps the same outputs in a different layout; every other rule, and every
    reported difference, uses the old side's names.
    """

    ignored_columns: Mapping[str, frozenset[str]]
    ignored_tables: frozenset[str]
    ignored_paths: tuple[str, ...]
    require_non_empty: tuple[str, ...]
    ignored_csv_columns: Mapping[str, frozenset[str]] = field(default_factory=dict)
    declared_replacements: Mapping[str, tuple[tuple[str, str], ...]] = field(
        default_factory=dict
    )
    renamed_paths: Mapping[str, str] = field(default_factory=dict)


def compare_frames(old: pd.DataFrame, new: pd.DataFrame) -> str | None:
    """Describe the first mismatch between two frames, or return None if equal.

    Column names and order, dtypes, the index and every value must match. A
    missing value equals a missing value in the same cell. This describes a
    difference between two files already known to differ; it does not see
    file metadata, the sign of zero, or the kind of index.
    """
    try:
        pd.testing.assert_frame_equal(old, new, check_exact=True)
    except AssertionError as error:
        return " ".join(str(error).split())[:300]
    return None


def _same_bytes(old: Path, new: Path) -> bool:
    return filecmp.cmp(old, new, shallow=False)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _objects(connection: sqlite3.Connection) -> dict[str, tuple[str, str | None]]:
    """Map every table, index, view and trigger to its kind and definition."""
    rows = connection.execute(
        "SELECT name, type, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    )
    return {name: (kind, sql) for name, kind, sql in rows}


def _column_names(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]


def _sorted_rows(
    connection: sqlite3.Connection, table: str, columns: list[str]
) -> Iterator[tuple[object, ...]]:
    """Yield a table's rows, each value preceded by its storage type, in order."""
    selected = ", ".join(f'typeof("{column}"), "{column}"' for column in columns)
    order = ", ".join(str(position) for position in range(1, 2 * len(columns) + 1))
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
    if _same_bytes(old, new):
        return []
    differences = []
    old_connection, new_connection = _connect(old), _connect(new)
    try:
        old_objects, new_objects = _objects(old_connection), _objects(new_connection)
        for name in sorted(old_objects.keys() ^ new_objects.keys()):
            side = "old" if name in old_objects else "new"
            differences.append(Difference(f"{label}:{name}", f"only in {side}"))
        for name in sorted(old_objects.keys() & new_objects.keys()):
            item = f"{label}:{name}"
            if old_objects[name] != new_objects[name]:
                differences.append(
                    Difference(
                        item,
                        "columns or definition differ: "
                        f"{old_objects[name][1]!r} != {new_objects[name][1]!r}",
                    )
                )
                continue
            if old_objects[name][0] != "table" or name in rules.ignored_tables:
                continue
            ignored = rules.ignored_columns.get(name, frozenset())
            compared = [
                column
                for column in _column_names(old_connection, name)
                if column not in ignored
            ]
            if not compared:
                continue
            # Each compared column contributes two cells: its type, then its value.
            replacements = {
                2 * position + 1: rules.declared_replacements[f"{name}.{column}"]
                for position, column in enumerate(compared)
                if f"{name}.{column}" in rules.declared_replacements
            }
            pairs = zip_longest(
                _sorted_rows(old_connection, name, compared),
                _sorted_rows(new_connection, name, compared),
            )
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
    """Compare two SQLite databases.

    Every table, index, view and trigger must exist on both sides with the
    same definition. Each table's rows must match as a multiset over the
    columns not ignored, values compared together with their storage types.
    """
    return _compare_sqlite(old, new, rules, old.name)


def _read_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    return gzip.decompress(data) if path.name.endswith(".gz") else data


def _without_columns(lines: list[str], ignored: frozenset[str]) -> list[list[str]]:
    """Parse CSV lines and remove the named columns' cells from every row."""
    rows = list(csv.reader(lines))
    if not rows:
        return rows
    dropped = {position for position, name in enumerate(rows[0]) if name in ignored}
    return [
        [cell for position, cell in enumerate(row) if position not in dropped]
        for row in rows
    ]


def _compare_csv(old: Path, new: Path, ignored: frozenset[str]) -> str | None:
    """Compare two CSV files, decompressed if gzipped.

    Without ignored columns the bytes must match. With ignored columns the
    files are parsed, so differences in quoting or line endings are not seen.
    """
    old_bytes, new_bytes = _read_bytes(old), _read_bytes(new)
    if old_bytes == new_bytes:
        return None
    old_lines: list[str] | list[list[str]]
    new_lines: list[str] | list[list[str]]
    old_lines = old_bytes.decode("utf-8", errors="replace").splitlines()
    new_lines = new_bytes.decode("utf-8", errors="replace").splitlines()
    if ignored:
        old_lines = _without_columns(old_lines, ignored)
        new_lines = _without_columns(new_lines, ignored)
    for number, (old_line, new_line) in enumerate(
        zip_longest(old_lines, new_lines), start=1
    ):
        if old_line != new_line:
            return (
                f"line {number} differs "
                f"({len(old_lines)} lines in old, {len(new_lines)} in new)"
            )
    return None if ignored else "bytes differ (line endings or final newline)"


def _compare_parquet(old: Path, new: Path) -> str | None:
    if _same_bytes(old, new):
        return None
    try:
        described = compare_frames(pd.read_parquet(old), pd.read_parquet(new))
    except (OSError, ValueError) as error:
        return f"unreadable: {error}"
    return described or (
        "bytes differ although the values compare equal "
        "(metadata, index kind or the sign of zero)"
    )


def _entries(root: Path, rules: Rules) -> tuple[set[str], set[str]]:
    """List the files and the symbolic links under a root, minus ignored paths."""
    files, links = set(), set()
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if any(fnmatch.fnmatch(name, pattern) for pattern in rules.ignored_paths):
            continue
        if path.is_symlink():
            links.add(name)
        elif path.is_file():
            files.add(name)
    return files, links


def _renamed(name: str, renames: Mapping[str, str]) -> str:
    """Translate a relative path whose own name, or a folder above it, is renamed."""
    for before, after in renames.items():
        if name == before:
            return after
        if name.startswith(before + "/"):
            inside = name[len(before) + 1 :]
            return inside if after == "." else f"{after}/{inside}"
    return name


def _is_empty(root: Path, entry: str) -> bool:
    """Whether a required output is missing or holds nothing under `root`."""
    name, _, table = entry.partition(":")
    path = root / name
    if not path.exists():
        return True
    if table:
        connection = _connect(path)
        try:
            if table not in _objects(connection):
                return True
            return (
                connection.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone()
                is None
            )
        finally:
            connection.close()
    if path.is_dir():
        return not any(
            child.is_file() and child.stat().st_size > 0 for child in path.rglob("*")
        )
    return path.stat().st_size == 0


def compare_outputs(old_root: Path, new_root: Path, rules: Rules) -> list[Difference]:
    """Compare every output file under two roots.

    A file present on one side only is a difference; so is a symbolic link
    (links are not followed), and so is a required output that is missing or
    empty on either side.
    """
    differences = []
    old_files, old_links = _entries(old_root, rules)
    new_paths, new_links = _entries(new_root, rules)
    # The new side's files, keyed by the names they have on the old side.
    new_files: dict[str, str] = {}
    for path in sorted(new_paths):
        name = _renamed(path, rules.renamed_paths)
        if name in new_files:
            differences.append(
                Difference(name, "two files of the new side map to this name")
            )
        new_files[name] = path
    for name in sorted(old_links | new_links):
        differences.append(Difference(name, "symbolic link; not compared"))
    for name in sorted(old_files ^ set(new_files)):
        side = "old" if name in old_files else "new"
        differences.append(Difference(name, f"only in {side}"))
    for name in sorted(old_files & set(new_files)):
        old, new = old_root / name, new_root / new_files[name]
        if name.endswith(".db"):
            differences.extend(_compare_sqlite(old, new, rules, name))
            continue
        if name.endswith(".parquet"):
            detail = _compare_parquet(old, new)
        elif name.endswith((".csv", ".csv.gz")):
            ignored = rules.ignored_csv_columns.get(name, frozenset())
            detail = _compare_csv(old, new, ignored)
        else:
            detail = None if _same_bytes(old, new) else "bytes differ"
        if detail is not None:
            differences.append(Difference(name, detail))
    to_new_names = {old: new for new, old in rules.renamed_paths.items()}
    for entry in rules.require_non_empty:
        name, separator, table = entry.partition(":")
        new_entry = _renamed(name, to_new_names) + separator + table
        if _is_empty(old_root, entry) or _is_empty(new_root, new_entry):
            differences.append(Difference(entry, "missing or empty"))
    return differences
