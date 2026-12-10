"""Compare two folders of results, or two databases, and say what differs.

It is how a change is checked: keep a copy of ``results/`` and
``databases/`` before the change, extract and build again, and compare the
copy (A) with the new results or the new database (B). The report has a
line for each kind of result file, or for each table that differs, and
names the records or the ids whose data differ. It writes nothing, and
needs no right to write in the folders of A and B.

Where it sits in a run: it is no step of a build. ``gex compare BEFORE
AFTER`` (``cli.compare_command``) calls :func:`compare`, which calls
:func:`compare_results` for two folders, :func:`compare_databases` for two
databases, and :func:`compare_ids` with ``--ids-only``. It takes the kinds
of extraction from ``pipeline.EXTRACT_KINDS`` and the names of result
files and columns from ``result_files.py``, and opens each database with
``sql.connect_writing_nothing``.

When you would change it: when ``gex extract`` writes a new file or folder
under ``results/``, give it a kind in ``KIND_OF``; when a table of a
database gains a column that says when, or by which build, a row was made,
add it to ``BUILD_COLUMNS``. Tests of ``tests/test_compare_outputs.py`` on
the practice workspace fail until you do. The README section "Comparing
two extractions: ``gex compare``" says what each line means.

Be careful: the guides quote the lines that it prints, and tests of the
guides hold the quotes (such as ``tests/test_practice_workspace.py``):
change the words of a line with the guides. With ``values=False`` (the
option ``--no-values``) no value of a file or a row may be printed, because
a value can hold a person's name. ``Equal.`` says that the schema and the
rows are equal, not that a file is sound: a damaged index of a database
can leave it ``Equal.`` (``tests/test_compare_outputs.py`` holds this
limit, which the README states).

The details follow. How two folders of results are compared
(:func:`compare_results`):

- The files are paired by their names under ``results/``. Two files are
  equal when their bytes are equal. A ``.gz`` file is compared decompressed,
  because a gzip file records when it was written. A statement is compared
  as JSON, without the times, commit and version at its top
  (``LEFT_OUT_OF_STATEMENTS``).
- Each file is of a kind (``KIND_OF``): ``cpt``, ``spt``, ``velocity``, ...
  The report has one line for each kind, with its counts.
- A file whose name, before its first dot, is a whole number is the file of
  that record (``cpt_trace/9.parquet``). A CSV file with a column
  ``nzgd_id`` holds rows of many records: it is compared record by record.
  So the report names the records whose results differ.
- A file is read only to say how it differs, and only the first ``SHOWN``
  files of each kind are described. A CSV file of records that is equal is
  read only when a record seems to have results on one side only: its rows
  may show that the record has results on both.
- What cannot be read, or was not compared, is never ``Equal.``: a
  ``CompareError`` names it, and ``gex compare`` ends with the exit status 2.

When one folder holds the results of chosen records only (it holds the file
``result_files.CHOSEN_RECORDS``), only the files and the rows of those
records, of the kinds of extraction it names, are compared; the rows of a
CSV file as they are read, a row being a chosen record's when its
``nzgd_id``, as text, is a chosen id. When both folders hold the same chosen
records, the other files of those kinds are compared too.

With ``values=False`` no value taken from a file is printed: only counts,
record ids, the names of result files, of columns, and of the keys of a JSON
file. A value can be a file name or a sheet name, and such a name can hold a
person's name. A column of a CSV file is named only where its name is in
both headers and is one that the package writes
(``result_files.CSV_COLUMNS``, see :func:`_column_words`), because a CSV
file written without its header line is read with a row of values as its
header. No key of a JSON file of the results is taken from a source file:
the keys are those of the code (a record's own file), of the settings and of
the files of the context that the workspace names (a statement).

How two databases are compared (:func:`compare_databases`; its code is the
second half of this module, after the line ``# Two databases``):

- Each is opened read-only, so that nothing is written beside it
  (``sql.connect_writing_nothing``).
- The schema: the tables, indexes, views and triggers, by their names and
  their SQL, and the numbers ``user_version`` and ``application_id``. A
  difference is said by the names of what differs, never by its SQL.
- Each table of both, in the columns of both but those that say when and by
  which build a row was made (``BUILD_COLUMNS``). It is equal when its rows
  are equal, value for value, in the order SQLite stores them. Both tables
  are read side by side, ``BATCH`` rows at a time, so that the memory used
  does not grow with the table.
- A table that differs is read again, both sides in the order of its
  primary key, and walked side by side (:func:`_walk_by_key`): the keys only
  in A, only in B, and those whose rows changed, and the columns changed.
  No query builds a temporary table: on a table of tens of millions of
  rows, that would be gigabytes of the disk. The keys must rise strictly on
  each side: a table whose keys do not is refused (:func:`_rows_with_keys`).
  A table without a key of its own is walked by the place of its rows
  (:func:`_walk_by_place`).
- When both hold the table ``id_registry``, the line ``ids of A that B does
  not keep`` (:func:`_ids_not_kept`). ``gex compare --ids-only`` compares
  that alone (:func:`compare_ids`).

With ``values=False`` no value of a row is printed: no key that holds
anything but whole numbers, only keys that are whole numbers (ids). Names
of tables and columns are printed: in the package's databases they come from
the code. With or without it, no message holds the words of an error that
SQLite or Python raised while a database was read, which can quote a value
(:func:`_cannot_be_read`).
"""

import filecmp
import gzip
import itertools
import json
import operator
import os
import sqlite3
import zlib
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from geotech_extract import sql
from geotech_extract.fileio import sha256_file
from geotech_extract.pipeline import EXTRACT_KINDS
from geotech_extract.result_files import CHOSEN_RECORDS, CSV_COLUMNS

LEFT_OUT_OF_STATEMENTS = ("started_at", "ended_at", "git_commit", "package_version")
"""The keys of a statement that are not compared: they differ in every run.
Only the keys at the top of a statement are left out."""

SHOWN = 20
"""The most files of a kind that are described, and the most record ids or
names of files that a line lists. The others are counted. Also the most keys
that the line of a table of a database lists, where its key has one column."""

SHOWN_OF_SEVERAL_COLUMNS = 5
"""The most keys that the line of a table of a database lists, where its key
has several columns, such as (cpt_id, reading_number): twenty of them would
make a line of some 400 characters. The others are counted."""

VALUES_SHOWN = 3
"""The most differences (cells, or values of a JSON file) shown for one file.
The others are counted."""

KIND_OF = {
    "cpt_trace": "cpt",
    "failed_cpt_trace": "cpt",
    "supplemental_values": "cpt",
    "cpt_sheets.csv": "cpt",
    "spt": "spt",
    "velocity": "velocity",
    "dilatometer": "dilatometer",
    "statements": "statements",
    "record_index.csv.gz": "index",
}
"""The kind of a result file, by the first part of its name under
``results/``. A name that is not here is of the kind ``other``."""

OTHER = "other"
"""The kind of a file whose name is not in ``KIND_OF``."""

KINDS_IN_ORDER = ("cpt", "spt", "velocity", "dilatometer", "statements", "index", OTHER)
"""The kinds, in the order of their lines in the report: each kind of
``KIND_OF`` once, then ``other``."""

# Each column below says when a row was made, by which code, or in which
# build. So it differs between any two builds of the same data, and would
# hide what a change of the code did to the data. Why each is here:
BUILD_COLUMNS = {
    # The id of the build, the version and the commit of the package that
    # made it, and the time it was made.
    "build_info": ("build_id", "package_version", "git_commit", "built_at"),
    # When curation started and finished, and the version and the commit of
    # the package that ran it.
    "curation_run": ("started_at", "finished_at", "package_version", "git_commit"),
    # When gex vs30 made the estimates, the version and the commit of the
    # package, and the builds of curated.db and site_context.db that it read
    # (their build ids, and when that curation started).
    "vs30_run": (
        "made_at",
        "package_version",
        "git_commit",
        "curated_build_id",
        "curation_started_at",
        "site_context_build_id",
    ),
    # The build that gave each id, and the last build that held it. Whether B
    # keeps every id of A, given by the same build, is the line of its own
    # "ids of A that B does not keep" (KEPT_ID_COLUMNS).
    "id_registry": ("first_build_id", "last_build_id"),
}
"""The columns that two databases are compared without, by their table.

A test holds each name to the databases that the practice workspace builds,
so that a table or a column renamed in the package fails it."""

CATALOG_OF_A_BUILD = "curated.db build "
"""How ``build_info.catalog`` begins in the database of the Vs30 estimates:
``curated.db build <build id>``, the build of curated.db that the estimates
were made from, whose id is also the ``build_id`` of the same row. Such a
catalog is that build id and nothing more, and differs between two builds as
the build id does. So where every catalog of both sides is exactly
``curated.db build`` and the ``build_id`` of its row, ``catalog`` is left
out too; any other catalog is compared, whole."""

KEPT_ID_COLUMNS = (
    "kind",
    "id",
    "source",
    "source_record_id",
    "source_created_at",
    "first_build_id",
)
"""The columns of ``id_registry`` that make an id of A kept in B: B has the
same kind and number, for the same record of the same source (made at the
same time), given by the same build. A file that the source renamed or
changed keeps its id, so ``reading_key`` and ``fingerprint`` are not
compared, nor ``last_build_id``."""

BATCH = 10_000
"""The most rows read from a table at a time, on each side."""

SQLITE_HEADER = b"SQLite format 3\x00"
"""The first 16 bytes of every SQLite database."""

SQLITE_ERRORS = {
    "SQLITE_CORRUPT": "the file is damaged",
    "SQLITE_NOTADB": "the file is not a database",
    "SQLITE_CANTOPEN": "the file cannot be opened",
    "SQLITE_IOERR": "the file cannot be read from the disk",
    "SQLITE_BUSY": "another command holds a lock on it",
}
"""Plain words for the errors of SQLite met most, by the name of the error.

The words of an error that SQLite or Python's ``sqlite3`` gives are never
printed: they can quote a value of a row (a text that is not UTF-8 is
quoted whole). Only these words, and the name of the error, are printed."""

READ_ERRORS = (sqlite3.Error, ValueError, OverflowError)
"""The errors that reading a database can raise: those of SQLite and of
Python's ``sqlite3``, and those of Python where a value cannot be made of
what a cell holds."""


class CompareError(RuntimeError):
    """Two folders that cannot be compared. The words say why."""


def compare(
    before: Path, after: Path, *, values: bool = True, ids_only: bool = False
) -> tuple[bool, list[str]]:
    """Compare two folders of results, or two databases, and say what differs.

    Parameters
    ----------
    before : Path
        A: a folder of results, a folder that holds ``results/``, or a
        database.
    after : Path
        B: the same, to compare with A.
    values : bool
        False to print no value taken from a file or a database.
    ids_only : bool
        True to compare only whether B keeps every id of A
        (:func:`compare_ids`): two databases only.

    Returns
    -------
    tuple[bool, list[str]]
        Whether the two are equal, and the lines of the report.

    Raises
    ------
    CompareError
        If a path is not there, or is neither a file nor a folder; if one is
        a folder and the other a file; if ``ids_only`` is given two folders;
        or if the two cannot be compared (see :func:`compare_results` and
        :func:`compare_databases`), or a file or a folder cannot be read.
    """
    for path in (before, after):
        if path.is_symlink() and not path.exists():
            raise CompareError(_leads_to_nothing(path))
        if not path.exists():
            raise CompareError(f"{path} is not there")
    for path in (before, after):
        if not path.is_dir() and not path.is_file():  # a named pipe would never end
            raise CompareError(f"{path} is neither a file nor a folder")
    give = "give two folders of results, or two databases"
    if before.is_dir() and after.is_dir():
        if ids_only:
            raise CompareError(
                "--ids-only compares the ids of two databases: give two databases,"
                " such as the as_extracted.db of each build"
            )
        try:
            return compare_results(before, after, values=values)
        except OSError as error:
            # Only the name of the file and the words of the system: never
            # what the file holds.
            words = f"{error.filename or 'a file of the results'} cannot be read"
            if error.strerror:
                words += f": {error.strerror}"
            raise CompareError(words) from error
    if before.is_dir():
        raise CompareError(f"{before} is a folder and {after} is a file: {give}")
    if after.is_dir():
        raise CompareError(f"{before} is a file and {after} is a folder: {give}")
    if ids_only:
        return compare_ids(before, after)
    return compare_databases(before, after, values=values)


def _leads_to_nothing(path: Path) -> str:
    """Say that a path is a link that leads to no file or folder.

    Parameters
    ----------
    path : Path
        The link.

    Returns
    -------
    str
        The words of the error.
    """
    return f"{path} is a link that leads to nothing (a broken link, or a loop of links)"


def compare_results(
    before: Path, after: Path, *, values: bool = True
) -> tuple[bool, list[str]]:
    """Compare two folders of results, and give the lines of the report.

    The lines, in order: ``A:`` and ``B:``, the folders compared; when a
    folder holds chosen records, which, and what is left out; then, for each
    kind, a line of counts, the records whose results differ, the files on
    one side only, and a line for each file that differs; the last line is
    ``Equal.`` or ``Different: ...``.

    Parameters
    ----------
    before : Path
        A: a folder of results, or a folder that holds ``results/``.
    after : Path
        B: the same, to compare with A.
    values : bool
        False to print no value taken from a file.

    Returns
    -------
    tuple[bool, list[str]]
        Whether the two are equal, and the lines of the report.

    Raises
    ------
    CompareError
        If a folder is neither a folder of results nor holds one, the two
        are the same folder, neither holds a file (or a file or a row of the
        chosen records), a file of chosen records cannot be used, or a gzip
        file is not whole: whatever was not compared is never ``Equal.``.
    """
    # filecmp remembers what it found of two files. Start afresh, so that a
    # file changed since an earlier call is read again.
    filecmp.clear_cache()
    folder_a = _results_folder(before)
    folder_b = _results_folder(after)
    if folder_a.samefile(folder_b):
        raise CompareError(
            f"{before} and {after} are the same folder of results: compare a copy"
            " kept before a change with the results after it"
        )
    files_a = _files(folder_a)
    files_b = _files(folder_b)
    if not files_a and not files_b:
        raise CompareError(
            f"neither {folder_a} nor {folder_b} holds a file: there is nothing to"
            " compare"
        )
    names = sorted(set(files_a) | set(files_b), key=_order)
    lines = [f"A (before): {folder_a}", f"B (after): {folder_b}"]

    chosen_a = _chosen_records(folder_a)
    chosen_b = _chosen_records(folder_b)
    records = None
    kinds: list[str] = []
    if chosen_a is not None or chosen_b is not None:
        records, kinds = _chosen_of_both(chosen_a, chosen_b)
        both = chosen_a is not None and chosen_b is not None
        names, left_out = _of_the_chosen(names, files_a, files_b, records, kinds, both)
        lines += _chosen_lines(chosen_a, chosen_b, records, kinds, files_a, files_b)
        if left_out:
            lines.append(
                "left out (not one record's, or counted over all records of a run):"
                f" {_listed(left_out)}"
            )

    differ = 0
    only_a = 0
    only_b = 0
    seen = set()  # the records with results on either side
    for kind in KINDS_IN_ORDER:
        of_the_kind = [name for name in names if _kind(name) == kind]
        if not of_the_kind:
            continue
        found = _compare_kind(kind, of_the_kind, files_a, files_b, records, values)
        lines += _kind_lines(kind, found, files_a, files_b, values)
        differ += len(found["differ"])
        only_a += len(found["only_a"])
        only_b += len(found["only_b"])
        seen |= found["records"]
    if records is not None and not seen:
        raise CompareError(
            f"the chosen records {_listed(sorted(records))} have no results of the"
            f" {_kinds_named(kinds)} in A or B: there is nothing to compare"
        )

    equal = differ == 0 and only_a == 0 and only_b == 0
    if equal:
        lines.append("Equal.")
    else:
        lines.append(
            f"Different: {_count(differ, 'file differs', 'files differ')},"
            f" {only_a} only in A, {only_b} only in B"
            f" (of {_count(len(names), 'file', 'files')})."
        )
    return equal, lines


def _results_folder(path: Path) -> Path:
    """Give the folder of results that a path stands for.

    Parameters
    ----------
    path : Path
        A folder of results, or a folder that holds ``results/`` (a
        workspace).

    Returns
    -------
    Path
        The folder of results.

    Raises
    ------
    CompareError
        If the folder holds neither ``results/`` nor a name of ``KIND_OF``.
    """
    if (path / "results").is_dir():
        return path / "results"
    for name in KIND_OF:
        if (path / name).exists():
            return path
    raise CompareError(
        f"{path} is neither a folder of results nor a folder that holds results/"
    )


def _files(folder: Path) -> dict[str, Path]:
    """Give every file under a folder of results, by its name under the folder.

    The file of chosen records is not among them: it says what the folder
    holds, and is not a result. A link to a file stands for the file it
    leads to, whose bytes are compared. A link to a folder is refused:
    ``gex extract`` writes none, and a folder that is not walked would not
    be compared.

    Parameters
    ----------
    folder : Path
        The folder of results.

    Returns
    -------
    dict[str, Path]
        Each file, by its name under the folder, with ``/`` between its parts
        (``cpt_trace/9.parquet``).

    Raises
    ------
    CompareError
        If a folder under it cannot be read, or holds a link to a folder, a
        link that leads to nothing, or what is neither a file nor a folder.
    """
    found = {}
    to_read = [folder]  # the folders whose names are still to be read
    while to_read:
        current = to_read.pop()
        try:
            paths = list(current.iterdir())
        except OSError as error:
            raise CompareError(f"{current} cannot be read: {error.strerror}") from error
        for path in paths:
            if path.is_symlink() and path.is_dir():
                raise CompareError(
                    f"{path} is a link to a folder: gex extract writes none, so it"
                    " is not compared"
                )
            if path.is_dir():
                to_read.append(path)
            elif not path.exists():
                raise CompareError(_leads_to_nothing(path))
            elif not path.is_file():  # a named pipe or a device would never end
                raise CompareError(f"{path} is neither a file nor a folder")
            elif path.relative_to(folder).as_posix() != CHOSEN_RECORDS:
                found[path.relative_to(folder).as_posix()] = path
    return found


def _kind(name: str) -> str:
    """Give the kind of a result file, by its name.

    Parameters
    ----------
    name : str
        The name of the file under ``results/``.

    Returns
    -------
    str
        Its kind in ``KIND_OF``, or ``other``.
    """
    return KIND_OF.get(name.split("/")[0], OTHER)


def _record_of(name: str) -> int | None:
    """Give NZGD's id of the record whose file this is.

    A file is a record's when its name, before its first dot, is a whole
    number: ``cpt_trace/9.parquet`` is record 9's.

    Parameters
    ----------
    name : str
        The name of the file under ``results/``.

    Returns
    -------
    int or None
        The id; None for a file that is no one record's.
    """
    return _whole_number(name.split("/")[-1].split(".")[0])


def _whole_number(text: str) -> int | None:
    """Read a text that is a whole number, written with the digits 0 to 9.

    Parameters
    ----------
    text : str
        The text.

    Returns
    -------
    int or None
        The number; None if the text is not one.
    """
    if text.isascii() and text.isdigit():
        return int(text)
    return None


def _order(name: str) -> tuple[str, bool, int, str]:
    """Give the place of a file in the report.

    Parameters
    ----------
    name : str
        The name of the file under ``results/``.

    Returns
    -------
    tuple[str, bool, int, str]
        What the files are sorted by: their folder; in a folder, the files of
        records first, by the number of the record; then the name.
    """
    folder, _, file_name = name.rpartition("/")
    record = _record_of(name)
    if record is None:
        return (folder, True, 0, file_name)
    return (folder, False, record, file_name)


def _is_table(name: str) -> bool:
    """Say whether a file is a CSV file, gzipped or not.

    Parameters
    ----------
    name : str
        The name of the file.

    Returns
    -------
    bool
        True for a name that ends with ``.csv`` or ``.csv.gz``.
    """
    return name.endswith((".csv", ".csv.gz"))


def _count(number: int, one: str, many: str) -> str:
    """Write a number with its word, such as ``1 file`` or ``2 files``.

    Parameters
    ----------
    number : int
        The number.
    one : str
        The word after 1.
    many : str
        The word after any other number.

    Returns
    -------
    str
        The number and its word.
    """
    if number == 1:
        return f"{number} {one}"
    return f"{number} {many}"


def _listed(items: list) -> str:
    """Write up to ``SHOWN`` items with a comma between two, and count the others.

    Parameters
    ----------
    items : list
        The items: names, or record ids.

    Returns
    -------
    str
        Such as ``1, 2, 3`` or ``1, 2, ... 20 and 5 more``.
    """
    words = ", ".join(str(item) for item in items[:SHOWN])
    if len(items) > SHOWN:
        words += f" and {len(items) - SHOWN} more"
    return words


def _compare_kind(
    kind: str,
    names: list[str],
    files_a: dict[str, Path],
    files_b: dict[str, Path],
    records: set[int] | None,
    values: bool,
) -> dict:
    """Compare the files of one kind, and find the records whose results differ.

    Parameters
    ----------
    kind : str
        The kind.
    names : list of str
        The names of its files, on either side, in the order of the report.
    files_a, files_b : dict of str to Path
        The files of A and of B, by their names.
    records : set of int or None
        The chosen records, whose rows alone are compared; None for all.
    values : bool
        False to print no value taken from a file.

    Returns
    -------
    dict
        ``equal`` (a count); ``differ``, ``only_a`` and ``only_b`` (the
        names of the files that differ, or are on one side only);
        ``records_differ``, ``records_only_a`` and ``records_only_b`` (sets
        of record ids); ``records``, those with results on either side, as
        far as they were seen; and ``descriptions`` (how each CSV file of
        many records that was read differs, by its name).
    """
    found = {
        "equal": 0,
        "differ": [],
        "only_a": [],
        "only_b": [],
        "descriptions": {},
    }
    seen_a = set()  # the records that have results in A
    seen_b = set()
    changed = set()  # the records whose results differ
    equal_tables = []  # the CSV files of many records that were not read
    for name in names:
        path_a = files_a.get(name)
        path_b = files_b.get(name)
        record = _record_of(name)
        if record is not None:
            # The name says whose file it is: nothing is opened.
            if path_a is not None:
                seen_a.add(record)
            if path_b is not None:
                seen_b.add(record)

        # First the verdict: is the file the same on both sides?
        rows = None
        if records is not None and record is None and path_a and path_b:
            # A CSV file of many records, of which only the chosen are
            # compared: their rows decide.
            rows = _compare_rows(path_a, path_b, records, values)
        same = rows["same"] if rows is not None else _same_file(kind, path_a, path_b)
        # Then, for a CSV file of many records that differs, or is on one
        # side only, whose rows differ.
        if rows is None and not same and record is None and _is_table(name):
            rows = _compare_rows(path_a, path_b, records, values)
        if rows is not None:
            seen_a |= rows["records_a"]
            seen_b |= rows["records_b"]
            changed |= rows["changed"]
            found["descriptions"][name] = rows["description"]
        elif same and record is None and _is_table(name):
            equal_tables.append(name)

        if same:
            found["equal"] += 1
        elif path_a is not None and path_b is not None:
            found["differ"].append(name)
        elif path_a is not None:
            found["only_a"].append(name)
        else:
            found["only_b"].append(name)
        if record is not None and not same:
            changed.add(record)

    gone = seen_a - seen_b  # records with results in A and none in B
    new = seen_b - seen_a
    if gone or new:
        # A record may also have rows in a CSV file that is equal on both
        # sides, and was not read: then it has results on both sides.
        for name in equal_tables:
            on_both = _records_in(files_a[name])
            gone -= on_both
            new -= on_both
    found["records"] = seen_a | seen_b
    found["records_differ"] = changed - gone - new
    found["records_only_a"] = gone
    found["records_only_b"] = new
    return found


def _same_file(kind: str, path_a: Path | None, path_b: Path | None) -> bool:
    """Say whether a file is the same on both sides.

    Parameters
    ----------
    kind : str
        Its kind.
    path_a, path_b : Path or None
        The file in A and in B; None on a side without it.

    Returns
    -------
    bool
        False if it is on one side only; for a statement, whether the two
        are equal but for what is left out (:func:`_same_statement`); for
        any other file, whether their bytes are equal (:func:`_same_bytes`).
    """
    if path_a is None or path_b is None:
        return False
    if kind == "statements":
        return _same_statement(path_a, path_b)
    return _same_bytes(path_a, path_b)


def _kind_lines(
    kind: str,
    found: dict,
    files_a: dict[str, Path],
    files_b: dict[str, Path],
    values: bool,
) -> list[str]:
    """Write the lines of one kind: its counts, its records and its files that differ.

    Parameters
    ----------
    kind : str
        The kind.
    found : dict
        What :func:`_compare_kind` found.
    files_a, files_b : dict of str to Path
        The files of A and of B, by their names.
    values : bool
        False to print no value taken from a file.

    Returns
    -------
    list[str]
        The lines. Those under the line of counts begin with two spaces.
    """
    differ = found["differ"]
    only_a = found["only_a"]
    only_b = found["only_b"]
    both = found["equal"] + len(differ)
    if kind == "statements" and not differ and not only_a and not only_b:
        return [
            f"statements: {both} in both, equal (times, commit and version left out)"
        ]

    line = (
        f"{kind}: {_count(both, 'file', 'files')} in both: {found['equal']} equal,"
        f" {_count(len(differ), 'differs', 'differ')}; {len(only_a)} only in A;"
        f" {len(only_b)} only in B"
    )
    if kind == "statements":
        line += " (times, commit and version left out)"
    lines = [line]
    for words, key in (
        ("records whose results differ", "records_differ"),
        ("records only in A", "records_only_a"),
        ("records only in B", "records_only_b"),
    ):
        if found[key]:
            lines.append(f"  {words}: {_listed(sorted(found[key]))}")
    if only_a:
        lines.append(f"  files only in A: {_listed(only_a)}")
    if only_b:
        lines.append(f"  files only in B: {_listed(only_b)}")
    for name in differ[:SHOWN]:
        description = found["descriptions"].get(name)
        if description is None:
            description = _describe(kind, name, files_a[name], files_b[name], values)
        lines.append(f"  {name}: {description}")
    if len(differ) > SHOWN:
        lines.append(f"  and {len(differ) - SHOWN} more files that differ")
    return lines


def _same_bytes(path_a: Path, path_b: Path) -> bool:
    """Say whether two files hold the same bytes; two ``.gz`` files decompressed.

    ``filecmp.cmp`` compares the sizes first, then the bytes.

    Parameters
    ----------
    path_a, path_b : Path
        The two files.

    Returns
    -------
    bool
        True if they hold the same bytes.

    Raises
    ------
    CompareError
        If a ``.gz`` file is not a whole gzip file.
    """
    if not path_a.name.endswith(".gz"):
        return filecmp.cmp(path_a, path_b, shallow=False)
    return _decompressed(path_a) == _decompressed(path_b)


def _decompressed(path: Path) -> bytes:
    """Give the bytes of a gzip file, decompressed. A file of the results is small.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    bytes
        What it holds.

    Raises
    ------
    CompareError
        If the file is not a whole gzip file.
    """
    try:
        return gzip.decompress(path.read_bytes())
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        # Not the words of the error: they can quote the first bytes of the file.
        raise CompareError(f"{path} is not a whole gzip file") from error


def _describe(kind: str, name: str, path_a: Path, path_b: Path, values: bool) -> str:
    """Say how two files of the same name differ.

    A statement and a JSON file are described by their values, a Parquet
    file and a CSV file by their rows, columns and cells; another file, or
    one that cannot be read in its form, by its size.

    Parameters
    ----------
    kind : str
        The kind of the files.
    name : str
        Their name under ``results/``.
    path_a, path_b : Path
        The file in A and in B.
    values : bool
        False to print no value taken from a file.

    Returns
    -------
    str
        The words that follow the name in the report.
    """
    if kind == "statements":
        return _describe_json(path_a, path_b, values, LEFT_OUT_OF_STATEMENTS)
    if name.endswith(".json"):
        return _describe_json(path_a, path_b, values, ())
    if name.endswith(".parquet"):
        frame_a = _read_parquet(path_a)
        frame_b = _read_parquet(path_b)
    elif _is_table(name):
        frame_a = _read_table(path_a)
        frame_b = _read_table(path_b)
    else:
        return _bytes_differ(path_a, path_b)
    if frame_a is None or frame_b is None:
        return _bytes_differ(path_a, path_b)
    paths = (path_a, path_b)
    return _compare_tables(frame_a, frame_b, paths, False, values)["description"]


def _bytes_differ(path_a: Path, path_b: Path) -> str:
    """Say that two files differ, with their sizes.

    Parameters
    ----------
    path_a, path_b : Path
        The file in A and in B.

    Returns
    -------
    str
        ``bytes differ (25 in A, 14 in B)``, the sizes in bytes.
    """
    return f"bytes differ ({path_a.stat().st_size} in A, {path_b.stat().st_size} in B)"


def _rows_on_each_side(rows_a: int, rows_b: int) -> str:
    """Say how many rows each side has.

    Parameters
    ----------
    rows_a, rows_b : int
        The number of rows in A and in B.

    Returns
    -------
    str
        Such as ``6 rows in A, 5 in B``.
    """
    return f"{_count(rows_a, 'row', 'rows')} in A, {rows_b} in B"


def _read_parquet(path: Path) -> pd.DataFrame | None:
    """Read a Parquet file.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    pandas.DataFrame or None
        Its table; None if it is not a Parquet file, or a broken one.
    """
    try:
        return pd.read_parquet(path)
    except ValueError:  # not a Parquet file
        return None
    except OSError as error:
        if error.errno is not None:  # the system could not read the file
            raise
        return None  # pyarrow found it broken inside


def _read_table(path: Path) -> pd.DataFrame | None:
    """Read a CSV file, gzipped or not, each value as text.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    pandas.DataFrame or None
        Its table, an empty cell as an empty text; None if it is not a
        table (empty, not text, or not CSV).

    Raises
    ------
    CompareError
        If a gzipped file is not whole.
    """
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    except ValueError:  # empty, or not a table, or not text
        return None
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        # Not the words of the error: they can quote the first bytes of the file.
        raise CompareError(f"{path} is not a whole gzip file") from error


def _shown(value: object) -> str:
    """Write a value of a cell as the report shows it.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    str
        A text in quotes, as Python writes it (``'trace'``, and ``''`` for
        an empty one); a number as it is (``13.95``, ``nan``).
    """
    if isinstance(value, str):
        return repr(value)
    return str(value)


def _rows(frame: pd.DataFrame, columns: list) -> list[list]:
    """Give the rows of a table, each as a list of its values.

    Parameters
    ----------
    frame : pandas.DataFrame
        The table.
    columns : list
        The columns to give, in this order.

    Returns
    -------
    list[list]
        A list of the values of ``columns`` for each row, in order.
    """
    by_column = [frame[column].tolist() for column in columns]
    rows = []
    for position in range(len(frame)):
        rows.append([values[position] for values in by_column])
    return rows


def _add(found: dict, item: str, noun: tuple[str, str]) -> None:
    """Keep the words of a difference if fewer than ``VALUES_SHOWN`` are kept, else count it.

    Parameters
    ----------
    found : dict
        What was found: ``shown``, the words of the first ``VALUES_SHOWN``
        differences, and ``more``, how many more of each noun (such as
        ``("cell", "cells")``) there are.
    item : str
        The words of the difference, such as ``row 5, qc: 1.2 -> 1.3``.
    noun : tuple of str
        What differs, for one and for many: ``("cell", "cells")``.
    """
    if len(found["shown"]) < VALUES_SHOWN:
        found["shown"].append(item)
    else:
        found["more"][noun] = found["more"].get(noun, 0) + 1


def _found_parts(found: dict) -> list[str]:
    """Give the differences kept, then how many more there are.

    Parameters
    ----------
    found : dict
        What was found: ``shown``, the words of the first ``VALUES_SHOWN``
        differences, and ``more``, how many more of each noun (such as
        ``("cell", "cells")``) there are.

    Returns
    -------
    list[str]
        The words of each difference kept, then, for each noun, such as
        ``and 22 more cells``.
    """
    parts = list(found["shown"])
    for (one, many), number in found["more"].items():
        parts.append(f"and {_count(number, f'more {one}', f'more {many}')}")
    return parts


def _add_cells(
    found: dict,
    rows_a: list[list],
    rows_b: list[list],
    columns: list,
    where: str,
    values: bool,
) -> None:
    """Count each cell that differs between two lists of rows.

    Rows are compared by their place, from 0 as pandas counts them, as far
    as both lists have rows. A cell differs where the two values are not
    written the same (see :func:`_shown`): 1 and 1.0 differ.

    Parameters
    ----------
    found : dict
        What was found: ``shown``, the words of the first ``VALUES_SHOWN``
        differences, and ``more``, how many more of each noun (such as
        ``("cell", "cells")``) there are.
    rows_a, rows_b : list of list
        The rows of A and of B, each the values of ``columns``.
    columns : list
        The words that name each column (see :func:`_column_words`).
    where : str
        The words that begin each difference, such as ``record 9, ``.
    values : bool
        False to name the cell without its values.
    """
    for row in range(min(len(rows_a), len(rows_b))):
        for column, value_a, value_b in zip(
            columns, rows_a[row], rows_b[row], strict=True
        ):
            if _shown(value_a) != _shown(value_b):
                item = f"{where}row {row}, {column}"
                if values:
                    item += f": {_shown(value_a)} -> {_shown(value_b)}"
                _add(found, item, ("cell", "cells"))


def _column_words(
    columns_a: list, common: list, values: bool, of_csv: bool
) -> list[str]:
    """Give the words that name each column of both tables in the report.

    A column is named by its name when values are shown, and in a Parquet
    file, whose names the code writes. In a CSV file without values, it is
    named by its name only if the package writes that name
    (``result_files.CSV_COLUMNS``). Else it is named by its place in A,
    counted from 0 (``column 4``): a CSV file written without its header
    line is read with its first row as the header, and such a name is a
    value of the file.

    Parameters
    ----------
    columns_a : list
        The names of the columns of A, in order.
    common : list
        The names of the columns of both, in the order of A.
    values : bool
        False to print no value taken from a file.
    of_csv : bool
        True for the columns of a CSV file.

    Returns
    -------
    list[str]
        The words for each column of ``common``.
    """
    words = []
    for column in common:
        if values or not of_csv or column in CSV_COLUMNS:
            words.append(str(column))
        else:
            words.append(f"column {columns_a.index(column)}")
    return words


def _column_parts(columns_a: list, columns_b: list, values: bool) -> list[str]:
    """Say how the columns of two tables differ.

    Parameters
    ----------
    columns_a, columns_b : list
        The names of the columns of A and of B, in order.
    values : bool
        False to count the columns on one side only, and not name them: a
        name that only one side has may be a value, read as a header.

    Returns
    -------
    list[str]
        The columns on one side only, and whether the others stand in
        another order; empty if the columns are the same.
    """
    parts = []
    only_a = [str(column) for column in columns_a if column not in columns_b]
    only_b = [str(column) for column in columns_b if column not in columns_a]
    for side, only in (("A", only_a), ("B", only_b)):
        if only and values:
            parts.append(f"columns only in {side}: {', '.join(only)}")
        elif only:
            parts.append(f"{_count(len(only), 'column', 'columns')} only in {side}")
    common_a = [column for column in columns_a if column in columns_b]
    common_b = [column for column in columns_b if column in columns_a]
    if common_a != common_b:
        parts.append("the columns stand in another order")
    return parts


def _ids_are_whole_numbers(table: pd.DataFrame) -> bool:
    """Say whether every ``nzgd_id`` of a CSV file of records is a whole number.

    Parameters
    ----------
    table : pandas.DataFrame
        The table, each value as text, with a column ``nzgd_id``.

    Returns
    -------
    bool
        True if each is one.
    """
    return all(_whole_number(text) is not None for text in table["nzgd_id"])


def _rows_by_record(table: pd.DataFrame, columns: list) -> dict[int, list[list]]:
    """Give the rows of each record of a CSV file of many records.

    Parameters
    ----------
    table : pandas.DataFrame
        The table, each value as text, with a column ``nzgd_id`` of whole
        numbers.
    columns : list
        The columns of each row to give.

    Returns
    -------
    dict of int to list of list
        The rows of each record, in the order of the file, by NZGD's id.
    """
    by_record = {}
    for text, row in zip(table["nzgd_id"].tolist(), _rows(table, columns), strict=True):
        by_record.setdefault(int(text), []).append(row)
    return by_record


def _records_in(path: Path) -> set[int]:
    """Give the records that have rows in a CSV file.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    set of int
        NZGD's ids of its rows; none if it is not a CSV file of records.
    """
    table = _read_table(path)
    if table is None or "nzgd_id" not in table.columns:
        return set()
    if not _ids_are_whole_numbers(table):
        return set()
    return {int(text) for text in table["nzgd_id"]}


def _compare_rows(
    path_a: Path | None,
    path_b: Path | None,
    records: set[int] | None,
    values: bool,
) -> dict | None:
    """Compare a CSV file of many records, record by record.

    Each file is read as text, and the list of rows of each record is
    compared, in the columns of both (see :func:`_compare_tables`). A file
    on one side only is compared with no rows.

    Parameters
    ----------
    path_a, path_b : Path or None
        The file in A and in B; None on a side without it.
    records : set of int or None
        The chosen records, whose rows alone are compared; None for all.
    values : bool
        False to print no value taken from a file.

    Returns
    -------
    dict or None
        What :func:`_compare_tables` gives. None if a file is not a table,
        or has no column ``nzgd_id``, or one that is not of whole numbers.
        With chosen records, only the rows whose ``nzgd_id``, as text, is a
        chosen id are kept first: a row with any other text there is no
        chosen record's, and is never compared.
    """
    chosen = None if records is None else [str(record) for record in records]
    tables = []
    for path in (path_a, path_b):
        table = None if path is None else _read_table(path)
        if table is not None and chosen is not None and "nzgd_id" in table.columns:
            table = table[table["nzgd_id"].isin(chosen)]
        if path is not None and (
            table is None
            or "nzgd_id" not in table.columns
            or not _ids_are_whole_numbers(table)
        ):
            return None
        tables.append(table)
    table_a, table_b = tables
    # A side without the file has the columns of the other, and no rows.
    if table_a is None and table_b is not None:
        table_a = table_b.iloc[0:0]
    if table_b is None and table_a is not None:
        table_b = table_a.iloc[0:0]
    if table_a is None or table_b is None:
        return None
    return _compare_tables(table_a, table_b, (path_a, path_b), True, values)


def _compare_tables(
    table_a: pd.DataFrame,
    table_b: pd.DataFrame,
    paths: tuple[Path | None, Path | None],
    by_record: bool,
    values: bool,
) -> dict:
    """Compare two tables, row by row: the rows of each record, or all in one group.

    A Parquet file, or a CSV file of no record, is one group of rows. A CSV
    file of records has a group for each record (see
    :func:`_rows_by_record`). Rows are compared by their place in their
    group, in the columns of both.

    Parameters
    ----------
    table_a, table_b : pandas.DataFrame
        The table of A and of B.
    paths : tuple of Path or None
        Their files, for their sizes; None on a side without the file.
    by_record : bool
        True to compare the rows of each record (a column ``nzgd_id`` of
        whole numbers); False for one group.
    values : bool
        False to name each cell that differs without its values.

    Returns
    -------
    dict
        ``same`` (the same columns, and the same rows in each group),
        ``records_a`` and ``records_b`` (the records with rows on each
        side), ``changed`` (the records whose rows differ), and
        ``description``: the rows of each side, the columns on one side
        only, the columns whose type changed, and the first
        ``VALUES_SHOWN`` differences (``row 5, qc: 1.234 -> 1.235``), with
        ``; `` between two.
    """
    columns_a = list(table_a.columns)
    columns_b = list(table_b.columns)
    common = [column for column in columns_a if column in columns_b]
    of_csv = any(path is not None and _is_table(path.name) for path in paths)
    words = _column_words(columns_a, common, values, of_csv)
    if by_record:
        groups_a = _rows_by_record(table_a, common)
        groups_b = _rows_by_record(table_b, common)
        keys = sorted(set(groups_a) | set(groups_b))
    else:
        groups_a = {None: _rows(table_a, common)}
        groups_b = {None: _rows(table_b, common)}
        keys = [None]
    changed = [key for key in keys if groups_a.get(key) != groups_b.get(key)]

    parts = [_rows_on_each_side(len(table_a), len(table_b))]
    parts += _column_parts(columns_a, columns_b, values)
    for column, word in zip(common, words, strict=True):
        type_a = str(table_a[column].dtype)
        type_b = str(table_b[column].dtype)
        if type_a != type_b:
            parts.append(f"type of {word}: {type_a} -> {type_b}")
    found = {"shown": [], "more": {}}
    for key in changed:
        of_a = groups_a.get(key, [])
        of_b = groups_b.get(key, [])
        if key is not None and len(of_a) != len(of_b):
            _add(
                found,
                f"record {key}: {_rows_on_each_side(len(of_a), len(of_b))}",
                (
                    "record with another number of rows",
                    "records with other numbers of rows",
                ),
            )
        where = "" if key is None else f"record {key}, "
        _add_cells(found, of_a, of_b, words, where, values)
    parts += _found_parts(found)
    path_a, path_b = paths
    if len(parts) == 1 and len(table_a) == len(table_b) and path_a and path_b:
        same = "the rows of each record" if by_record else "the values"
        parts.append(f"{same} are the same; {_bytes_differ(path_a, path_b)}")
    return {
        "same": columns_a == columns_b and not changed,
        "records_a": set(groups_a) - {None},
        "records_b": set(groups_b) - {None},
        "changed": set(changed) - {None},
        "description": "; ".join(parts),
    }


def _values_by_path(value: object, path: str, found: dict[str, str]) -> None:
    """Add each value of a JSON value that holds no other to ``found``, by its path.

    A value that holds no other is a number, a text, true, false, null, or
    an empty list or object. Its path names the keys and the places in lists
    that lead to it: ``/tests/0/nval``. The function calls itself for each
    value inside a list or an object.

    Parameters
    ----------
    value : object
        The value, as ``json.loads`` gives it.
    path : str
        The path of the value; empty for the whole file.
    found : dict of str to str
        Where each value is added, as JSON text (``"trace"``, ``12``).
    """
    if isinstance(value, dict) and value:
        for key, item in value.items():
            _values_by_path(item, f"{path}/{key}", found)
    elif isinstance(value, list) and value:
        for place, item in enumerate(value):
            _values_by_path(item, f"{path}/{place}", found)
    else:
        found[path or "/"] = json.dumps(value, ensure_ascii=False)


def _json_text(path: Path, left_out: tuple[str, ...]) -> str | None:
    """Give a JSON file as one text, its keys sorted, without some keys at its top.

    Two files that give the same text are equal as JSON: in their keys,
    their values, and how the values are nested. The order of the keys of
    an object, and the spaces, do not count.

    Parameters
    ----------
    path : Path
        The file.
    left_out : tuple of str
        The keys at the top of the file that are not given, such as
        ``LEFT_OUT_OF_STATEMENTS``.

    Returns
    -------
    str or None
        The text; None if the file is not JSON.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:  # not JSON, or not text
        return None
    if isinstance(document, dict):
        for key in left_out:
            document.pop(key, None)
    return json.dumps(document, sort_keys=True, ensure_ascii=False)


def _same_statement(path_a: Path, path_b: Path) -> bool:
    """Say whether two statements are equal, but for their times, commit and version.

    Parameters
    ----------
    path_a, path_b : Path
        The statement in A and in B.

    Returns
    -------
    bool
        True if they are equal as JSON without ``LEFT_OUT_OF_STATEMENTS``;
        where one is not JSON, if their bytes are equal.
    """
    text_a = _json_text(path_a, LEFT_OUT_OF_STATEMENTS)
    text_b = _json_text(path_b, LEFT_OUT_OF_STATEMENTS)
    if text_a is None or text_b is None:
        return _same_bytes(path_a, path_b)
    return text_a == text_b


def _describe_json(
    path_a: Path, path_b: Path, values: bool, left_out: tuple[str, ...]
) -> str:
    """Say how two JSON files differ: their first values that differ, by path.

    Parameters
    ----------
    path_a, path_b : Path
        The file in A and in B.
    values : bool
        False to name the path of each value that differs, without the value.
    left_out : tuple of str
        The keys at the top of the files that are not compared.

    Returns
    -------
    str
        Such as ``/tests/0/nval: "12" -> "13"``; a value on one side only
        is followed by ``(only in A)``, then by the value unless values are
        not shown. A file that is not JSON is described by its size.
    """
    text_a = _json_text(path_a, left_out)
    text_b = _json_text(path_b, left_out)
    if text_a is None or text_b is None:
        return _bytes_differ(path_a, path_b)
    by_path_a = {}
    by_path_b = {}
    _values_by_path(json.loads(text_a), "", by_path_a)
    _values_by_path(json.loads(text_b), "", by_path_b)
    found = {"shown": [], "more": {}}
    noun = ("value", "values")
    for path, value_a in by_path_a.items():
        value_b = by_path_b.get(path)
        if value_b is None:
            _add(
                found, f"{path} (only in A)" + (f": {value_a}" if values else ""), noun
            )
        elif value_a != value_b:
            _add(found, f"{path}: {value_a} -> {value_b}" if values else path, noun)
    for path, value_b in by_path_b.items():
        if path not in by_path_a:
            _add(
                found, f"{path} (only in B)" + (f": {value_b}" if values else ""), noun
            )
    parts = _found_parts(found)
    if not parts and text_a != text_b:
        # A list made an object with the keys "0", "1", ..., or a key that
        # holds a /: the same paths, but not the same document.
        return "the values are the same at the same paths, nested otherwise"
    if not parts:
        return f"the values are the same; {_bytes_differ(path_a, path_b)}"
    return "; ".join(parts)


def _chosen_records(folder: Path) -> dict | None:
    """Read the file of chosen records of a folder of results, if it holds one.

    Parameters
    ----------
    folder : Path
        The folder of results.

    Returns
    -------
    dict or None
        What the file holds (see ``result_files.CHOSEN_RECORDS``); None if
        the folder holds no such file.

    Raises
    ------
    CompareError
        If the file cannot be read; names no list of records, or an empty
        one; its extraction did not end; or it names no list of kinds of
        extraction, an empty one, or a kind that is not known. The words
        never repeat what the file holds.
    """
    path = folder / CHOSEN_RECORDS
    if not path.is_file():
        return None
    try:
        chosen = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise CompareError(
            f"{path} cannot be read as a file of chosen records"
        ) from error
    if not isinstance(chosen, dict) or not _is_list_of_ids(chosen.get("records")):
        raise CompareError(f"{path} names no list of chosen records")
    if not chosen["records"]:
        raise CompareError(f"{path} names no chosen record")
    if chosen.get("ended_at") is None:
        raise CompareError(
            f"{folder} holds chosen records whose extraction did not end: run the"
            " same `gex extract --record ... --to ...` again"
        )
    kinds = chosen.get("kinds")
    if not isinstance(kinds, list):
        raise CompareError(f"{path} names no list of kinds of extraction")
    if not kinds:
        raise CompareError(f"{path} names no kind of extraction")
    if any(kind not in EXTRACT_KINDS for kind in kinds):
        raise CompareError(
            f"{path} names a kind of extraction that is not known: the kinds are"
            f" {', '.join(EXTRACT_KINDS)}"
        )
    return chosen


def _is_list_of_ids(value: object) -> bool:
    """Say whether a value of a JSON file is a list of whole numbers.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    bool
        True for a list whose items are all whole numbers (not true or
        false).
    """
    if not isinstance(value, list):
        return False
    for item in value:
        if not isinstance(item, int) or isinstance(item, bool):
            return False
    return True


def _chosen_of_both(
    chosen_a: dict | None, chosen_b: dict | None
) -> tuple[set[int], list[str]]:
    """Give the chosen records, and the kinds extracted for them.

    Parameters
    ----------
    chosen_a, chosen_b : dict or None
        The files of chosen records of A and of B; one at least is not None.

    Returns
    -------
    tuple[set[int], list[str]]
        The records, and the kinds of extraction that the files name, in
        the order of ``EXTRACT_KINDS``.

    Raises
    ------
    CompareError
        If both sides hold chosen records, and not the same records or not
        of the same kinds.
    """
    sides = [chosen for chosen in (chosen_a, chosen_b) if chosen is not None]
    records = set(sides[0]["records"])
    kinds = set(sides[0]["kinds"])
    if chosen_a is not None and chosen_b is not None:
        records_b = set(chosen_b["records"])
        kinds_b = set(chosen_b["kinds"])
        if records_b != records:
            raise CompareError(
                f"A holds the chosen records {_listed(sorted(records))} and B the"
                f" chosen records {_listed(sorted(records_b))}: compare two folders"
                " of the same chosen records, or one with the results of a workspace"
            )
        if kinds_b != kinds:
            raise CompareError(
                f"A holds chosen records of the {_kinds_named(_in_order(kinds))} and"
                f" B of the {_kinds_named(_in_order(kinds_b))}: compare two folders"
                " extracted with the same --only"
            )
    return records, _in_order(kinds)


def _in_order(kinds: set[str]) -> list[str]:
    """Give kinds of extraction in the order of ``EXTRACT_KINDS``.

    Parameters
    ----------
    kinds : set of str
        The kinds.

    Returns
    -------
    list of str
        The same kinds, in their order.
    """
    return [kind for kind in EXTRACT_KINDS if kind in kinds]


def _kinds_named(kinds: list[str]) -> str:
    """Name kinds of extraction, with the word ``kind`` or ``kinds`` before them.

    Parameters
    ----------
    kinds : list of str
        The kinds, in their order.

    Returns
    -------
    str
        Such as ``kind spt`` or ``kinds cpt, spt``.
    """
    return f"{'kind' if len(kinds) == 1 else 'kinds'} {', '.join(kinds)}"


def _has_record_column(path: Path) -> bool:
    """Say whether a CSV file has the column ``nzgd_id``, by its first line alone.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    bool
        True if its first line names the column.
    """
    try:
        return "nzgd_id" in pd.read_csv(path, nrows=0).columns
    except ValueError:  # empty, or not a table
        return False


def _of_the_chosen(
    names: list[str],
    files_a: dict[str, Path],
    files_b: dict[str, Path],
    records: set[int],
    kinds: list[str],
    both: bool,
) -> tuple[list[str], list[str]]:
    """Choose the files to compare when a side holds chosen records only.

    Compared: the file of a chosen record, and a CSV file of many records,
    of a kind extracted for them; where both sides hold the same chosen
    records, also every other file of such a kind (such as
    ``supplemental_values/supplemental_unread.csv``, which counts over all
    the records of a run). Left out, and named: a statement, the record
    index, and any other file of no record. Not compared, and not named:
    the file of another record, and a file of a kind not extracted for
    them.

    Parameters
    ----------
    names : list of str
        The names of the files on either side, in the order of the report.
    files_a, files_b : dict of str to Path
        The files of A and of B, by their names.
    records : set of int
        The chosen records.
    kinds : list of str
        The kinds extracted for them.
    both : bool
        True if both sides hold these chosen records.

    Returns
    -------
    tuple[list[str], list[str]]
        The names to compare, and the names left out, in the order given.
    """
    compared = []
    left_out = []
    for name in names:
        kind = _kind(name)
        record = _record_of(name)
        if kind not in EXTRACT_KINDS:
            left_out.append(name)
        elif kind not in kinds:
            continue
        elif record is not None:
            if record in records:
                compared.append(name)
        elif both or (
            _is_table(name) and _has_record_column(files_a.get(name) or files_b[name])
        ):
            compared.append(name)
        else:
            left_out.append(name)
    return compared, left_out


def _chosen_lines(
    chosen_a: dict | None,
    chosen_b: dict | None,
    records: set[int],
    kinds: list[str],
    files_a: dict[str, Path],
    files_b: dict[str, Path],
) -> list[str]:
    """Say which side holds chosen records, which, and whether the indexes agree.

    Parameters
    ----------
    chosen_a, chosen_b : dict or None
        The files of chosen records of A and of B; one at least is not None.
    records : set of int
        The chosen records.
    kinds : list of str
        The kinds extracted for them.
    files_a, files_b : dict of str to Path
        The files of A and of B, by their names.

    Returns
    -------
    list[str]
        A line that names the chosen records; and a note where the record
        index of the other side is not the one the chosen records were
        extracted from, by its SHA-256.
    """
    if chosen_a is not None and chosen_b is not None:
        who = "A and B hold"
    elif chosen_a is not None:
        who = "A holds"
    else:
        who = "B holds"
    of_kinds = ""
    if kinds != list(EXTRACT_KINDS):
        of_kinds = f" of the {_kinds_named(kinds)}"
    words = f"{who} the chosen records {_listed(sorted(records))}{of_kinds}"
    lines = [f"{words}: only their files and their rows are compared"]

    if chosen_a is not None and chosen_b is not None:
        if chosen_a.get("record_index_sha256") != chosen_b.get("record_index_sha256"):
            lines.append(
                "note: the chosen records of A and B were extracted from other record"
                " indexes (another SHA-256)"
            )
        return lines
    if chosen_a is not None:
        recorded = chosen_a.get("record_index_sha256")
        side, other, index = "A", "B", files_b.get("record_index.csv.gz")
    elif chosen_b is not None:
        recorded = chosen_b.get("record_index_sha256")
        side, other, index = "B", "A", files_a.get("record_index.csv.gz")
    else:
        return lines
    if index is None:
        lines.append(
            f"note: {other} holds no record index to check the chosen records of {side}"
            " against"
        )
    elif sha256_file(index) != recorded:
        lines.append(
            f"note: the record index of {other} is not the one that the chosen records"
            f" of {side} were extracted from (another SHA-256)"
        )
    return lines


# Two databases ----------------------------------------------------------------


def compare_databases(
    before: Path, after: Path, *, values: bool = True
) -> tuple[bool, list[str]]:
    """Compare two databases, and say what differs.

    The lines, in order: ``A (before):`` and ``B (after):``, the databases;
    ``schema: equal``, or ``schema: differs`` and a line for each difference
    (:func:`_schema_lines`); ``tables:``, how many tables are in both and
    which are on one side only; a line for each table of both that differs
    (:func:`_compare_table`); ``columns not compared (they change in every
    build):``, the columns of ``BUILD_COLUMNS`` that were not compared; when
    both hold the table
    ``id_registry``, ``ids of A that B does not keep: <n> of <n>``; last,
    ``Equal.`` or ``Different: ...``.

    Parameters
    ----------
    before : Path
        A: a database.
    after : Path
        B: a database, to compare with A.
    values : bool
        False to print no key that holds anything but whole numbers.

    Returns
    -------
    tuple[bool, list[str]]
        Whether the two are equal, and the lines of the report. They are
        equal when their schemas are, every table of either is in both and
        equal, and B keeps every id of A.

    Raises
    ------
    CompareError
        If the two are one database, a file is not a database or cannot be
        read without writing beside it (:func:`_open_both`), neither holds a
        table, a table cannot be read, or the keys of a table do not rise
        (:func:`_rows_with_keys`).
    """
    connections = _open_both(before, after)
    try:
        return _compare_open_databases(before, after, connections, values)
    finally:
        for connection in connections:
            connection.close()


def compare_ids(before: Path, after: Path) -> tuple[bool, list[str]]:
    """Say how many ids of A that B does not keep, and nothing else.

    Parameters
    ----------
    before : Path
        A: a database of a build, such as its ``as_extracted.db``.
    after : Path
        B: a database of another build, to compare with A.

    Returns
    -------
    tuple[bool, list[str]]
        Whether B keeps every id of A, and one line:
        ``ids of A that B does not keep: <n> of <n>``.

    Raises
    ------
    CompareError
        If the two cannot be opened (:func:`_open_both`), or a database
        holds no table ``id_registry``, or it cannot be read, or its keys do
        not rise (:func:`_rows_with_keys`).
    """
    connections = _open_both(before, after)
    try:
        for connection, path in zip(connections, (before, after), strict=True):
            if "id_registry" not in _tables(_schema(connection, path)):
                raise CompareError(
                    f"{path} holds no table id_registry: --ids-only compares the ids"
                    " of two builds, such as the as_extracted.db of each"
                )
        not_kept, ids = _ids_not_kept(connections, (before, after))
    finally:
        for connection in connections:
            connection.close()
    return not_kept == 0, [_ids_line(not_kept, ids)]


def _open_both(before: Path, after: Path) -> list[sqlite3.Connection]:
    """Open two databases that are not one, each so that nothing is written beside it.

    Parameters
    ----------
    before, after : Path
        A and B.

    Returns
    -------
    list[sqlite3.Connection]
        The connection of A, then that of B; the caller closes them.

    Raises
    ------
    CompareError
        If the two are one file (also through a link), or a database cannot
        be opened (:func:`_open_database`).
    """
    if before.samefile(after):
        raise CompareError(
            f"{before} and {after} are the same database: compare a copy kept before"
            " a change, or the last build, with the database after it"
        )
    connections = []
    try:
        for path in (before, after):
            connections.append(_open_database(path))
    except CompareError:
        for connection in connections:
            connection.close()
        raise
    return connections


def _open_database(path: Path) -> sqlite3.Connection:
    """Open a database read-only, so that nothing is written beside it, nor elsewhere.

    It is opened as the package opens what it only reads
    (``sql.connect_writing_nothing``): ``immutable``, so that SQLite makes
    no file beside it and works in a folder this account may not write in.
    What SQLite would sort is kept in memory (``temp_store``), and never
    written in the system's folder of temporary files.

    Parameters
    ----------
    path : Path
        The database.

    Returns
    -------
    sqlite3.Connection
        A connection that cannot write; the caller closes it.

    Raises
    ------
    CompareError
        If the file cannot be read, is not a SQLite database, is cut short
        (:func:`_cut_short`), or has beside it a log or a journal with
        changes in it (``sql.beside_with_changes``), which the message
        names: SQLite could read those only by writing beside the database.
    """
    try:
        with path.open("rb") as file:
            header = file.read(100)
            length = file.seek(0, os.SEEK_END)
    except OSError as error:
        raise CompareError(f"{path} cannot be read: {error.strerror}") from error
    if not header.startswith(SQLITE_HEADER):
        raise CompareError(
            f"{path} is not a SQLite database: give two folders of results, or two"
            " databases"
        )
    # The journal first: while a command writes the database, its header can
    # name pages not yet written, and the file would look cut short.
    beside = sql.beside_with_changes(path)
    if beside is not None:
        raise CompareError(
            f"{path} cannot be read without writing: {beside} beside it holds changes"
            " of a command that writes the database now or was cut off; wait for that"
            " command to end, or, if none runs, ask the owner of the database to open"
            " it once"
        )
    cut_short = _cut_short(header, length)
    if cut_short:
        raise CompareError(f"{path} {cut_short}")
    try:
        connection = sql.connect_writing_nothing(path, timeout=5.0)
    except READ_ERRORS as error:
        raise CompareError(_cannot_be_read(path, None, error)) from None
    try:
        connection.execute("PRAGMA temp_store = MEMORY")
    except READ_ERRORS as error:
        connection.close()
        raise CompareError(_cannot_be_read(path, None, error)) from None
    return connection


def _cut_short(header: bytes, length: int) -> str | None:
    """Say whether a database is cut short, from its header and its length.

    SQLite reads a last page that is cut short as if zeros followed, and
    says nothing: a file cut by a few bytes would be compared as whole. So
    the length is held to the header, as "Database File Format" of SQLite's
    documentation (sqlite.org/fileformat.html, section 1.3) gives it:

    - bytes 16 and 17: the size of a page, a power of two from 512 to 32768,
      or 1 for 65536;
    - bytes 24 to 27: the change counter;
    - bytes 28 to 31: the size of the database, in pages;
    - bytes 92 to 95: the version-valid-for number.

    The size in pages is trusted, as SQLite trusts it, only when it is not
    0 and the change counter equals the version-valid-for number. Then a
    file shorter than those pages is cut short. A file longer than them is
    read as SQLite reads it, up to them: a program may make the file larger
    than its pages ahead of time. Where the size in pages is not trusted,
    SQLite counts the pages of the file, so the length must be a whole
    number of pages.

    Parameters
    ----------
    header : bytes
        The first 100 bytes of the file, or all of it if it is shorter.
    length : int
        The length of the file, in bytes.

    Returns
    -------
    str or None
        What is wrong, in words that follow the name of the file; None if
        the length fits the header.
    """
    if len(header) < 100:
        return f"is cut short: it ends inside its header, at byte {len(header)}"
    size = int.from_bytes(header[16:18], "big")
    if size == 1:
        size = 65536
    if size < 512 or size > 32768 and size != 65536 or size & (size - 1):
        return "is damaged: its header gives no page size SQLite knows"
    pages = int.from_bytes(header[28:32], "big")
    trusted = pages != 0 and header[24:28] == header[92:96]
    if trusted and length < pages * size:
        return (
            f"is cut short: its header says that it holds {pages} pages of {size}"
            f" bytes, {pages * size} bytes, but it has {length} bytes"
        )
    if not trusted and length % size:
        return (
            f"is cut short: it has {length} bytes, which is not a whole number of"
            f" its pages of {size} bytes"
        )
    return None


def _cannot_be_read(path: Path, table: str | None, error: Exception) -> str:
    """Say that a database, or a table of it, cannot be read, and why, in fixed words.

    The words of the error itself are never given: SQLite and Python's
    ``sqlite3`` can quote a value of a row in them. So the words name no
    value of a row, whatever the database holds.

    Parameters
    ----------
    path : Path
        The database.
    table : str or None
        The table; None for the database as a whole.
    error : Exception
        The error, one of ``READ_ERRORS``.

    Returns
    -------
    str
        The words of the error.
    """
    name = getattr(error, "sqlite_errorname", None)
    if name is not None:
        # An error of SQLite: its name, such as SQLITE_CORRUPT, and plain
        # words for those met most. An extended name, such as
        # SQLITE_IOERR_SHORT_READ, has the words of its first two parts.
        plain = SQLITE_ERRORS.get("_".join(name.split("_")[:2]))
        why = f"{plain} ({name})" if plain else f"SQLite's error {name}"
    elif isinstance(error, UnicodeDecodeError) or str(error).startswith(
        "Could not decode to UTF-8"
    ):
        # Python's sqlite3 quotes the text it could not read, and Python
        # gives the bytes of a name it could not read: only say so.
        why = "a text in it is not written in UTF-8"
    else:
        why = f"Python's error {type(error).__name__}"
    if table is None:
        return f"{path} cannot be read: {why}"
    return f"the table {table} of {path} cannot be read: {why}"


def _execute(
    connection: sqlite3.Connection, path: Path, statement: str, table: str | None
) -> sqlite3.Cursor:
    """Run a statement that reads a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        The database, open.
    path : Path
        Its file, for the words of an error.
    statement : str
        The statement.
    table : str or None
        The table it reads, for the words of an error; None for none.

    Returns
    -------
    sqlite3.Cursor
        The cursor of its rows.

    Raises
    ------
    CompareError
        If SQLite cannot run it.
    """
    try:
        return connection.execute(statement)
    except READ_ERRORS as error:
        raise CompareError(_cannot_be_read(path, table, error)) from None


def _reader(
    connection: sqlite3.Connection, path: Path, statement: str, table: str | None
) -> dict:
    """Begin to read the rows of a statement, ``BATCH`` at a time (see :func:`_next_row`).

    Parameters
    ----------
    connection : sqlite3.Connection
        The database, open.
    path : Path
        Its file, for the words of an error.
    statement : str
        The statement, a SELECT.
    table : str or None
        The table it reads, for the words of an error.

    Returns
    -------
    dict
        ``cursor``; ``rows``, the rows of the batch read last; ``place``, the
        place in it of the next row to give; ``count``, the rows given so
        far; and ``path`` and ``table``.
    """
    cursor = _execute(connection, path, statement, table)
    return {
        "cursor": cursor,
        "rows": [],
        "place": 0,
        "count": 0,
        "path": path,
        "table": table,
    }


def _next_batch(reader: dict) -> list[tuple]:
    """Read the next ``BATCH`` rows of a reader.

    Parameters
    ----------
    reader : dict
        What :func:`_reader` gave.

    Returns
    -------
    list[tuple]
        The rows; none when every row has been read.

    Raises
    ------
    CompareError
        If SQLite cannot read them.
    """
    try:
        return reader["cursor"].fetchmany(BATCH)
    except READ_ERRORS as error:
        raise CompareError(
            _cannot_be_read(reader["path"], reader["table"], error)
        ) from None


def _next_row(reader: dict) -> tuple | None:
    """Give the next row of a reader, and read the next batch when it needs one.

    Parameters
    ----------
    reader : dict
        What :func:`_reader` gave.

    Returns
    -------
    tuple or None
        The row; None when every row has been given.
    """
    if reader["place"] == len(reader["rows"]):
        reader["rows"] = _next_batch(reader)
        reader["place"] = 0
        if not reader["rows"]:
            return None
    row = reader["rows"][reader["place"]]
    reader["place"] += 1
    reader["count"] += 1
    return row


def _quoted(name: str) -> str:
    """Write the name of a table or a column as SQL reads it, whatever it holds.

    Parameters
    ----------
    name : str
        The name.

    Returns
    -------
    str
        The name between double quotes; a double quote in it is written twice.
    """
    return '"' + name.replace('"', '""') + '"'


def _selected(columns: list[str]) -> str:
    """Write the columns that a SELECT gives.

    Parameters
    ----------
    columns : list of str
        The columns.

    Returns
    -------
    str
        Their names, quoted, with a comma between two; ``1`` for no column,
        so that each row still gives a row (and the rows are counted).
    """
    if not columns:
        return "1"
    return ", ".join(_quoted(column) for column in columns)


def _in_stored_order(table: str, columns: list[str]) -> str:
    """Write the SELECT of some columns of a table, its rows in the order SQLite reads them.

    Parameters
    ----------
    table : str
        The table.
    columns : list of str
        The columns.

    Returns
    -------
    str
        The statement.
    """
    return f"SELECT {_selected(columns)} FROM {_quoted(table)}"


def _in_key_order(table: str, key: list[str], others: list[str]) -> str:
    """Write the SELECT of a table's key and other columns, its rows in the order of the key.

    The primary key of a table has an index, kept in this order, so SQLite
    reads the rows in it and sorts nothing. ``COLLATE BINARY`` makes SQLite
    order text by its bytes, as :func:`_as_sqlite_orders` does.

    Parameters
    ----------
    table : str
        The table.
    key : list of str
        The columns of its primary key, in their order in the key.
    others : list of str
        The other columns to give, after the key.

    Returns
    -------
    str
        The statement.
    """
    order = ", ".join(f"{_quoted(column)} COLLATE BINARY" for column in key)
    return f"SELECT {_selected(key + others)} FROM {_quoted(table)} ORDER BY {order}"


def _schema(connection: sqlite3.Connection, path: Path) -> dict:
    """Read the schema of a database, and the columns of each of its tables.

    Parameters
    ----------
    connection : sqlite3.Connection
        The database, open.
    path : Path
        Its file, for the words of an error.

    Returns
    -------
    dict
        ``entries``: the SQL of each table, index, view and trigger, by its
        type and its name (an index that SQLite made for a table's key or
        a UNIQUE rule is part of its table, and not listed); ``columns``:
        the columns of each table, each as its name, its declared type and
        its place in the primary key (0 for none); ``user_version`` and
        ``application_id``.
    """
    entries = {}
    reader = _reader(
        connection, path, "SELECT type, name, sql FROM sqlite_master", None
    )
    row = _next_row(reader)
    while row is not None:
        kind, name, text = row
        if text is not None:
            entries[(kind, name)] = text
        row = _next_row(reader)
    columns = {}
    for kind, name in entries:
        if kind == "table":
            statement = f"PRAGMA table_info({_quoted(name)})"
            columns[name] = []
            # Each row: its place, name, type, NOT NULL, default, place in the key.
            reader = _reader(connection, path, statement, name)
            row = _next_row(reader)
            while row is not None:
                columns[name].append((row[1], row[2], row[5]))
                row = _next_row(reader)
    schema = {"entries": entries, "columns": columns}
    for number in ("user_version", "application_id"):
        row = _next_row(_reader(connection, path, f"PRAGMA {number}", None))
        schema[number] = 0 if row is None else row[0]
    return schema


def _tables(schema: dict) -> list[str]:
    """Give the names of the tables of a schema, in order.

    Parameters
    ----------
    schema : dict
        What :func:`_schema` gave.

    Returns
    -------
    list[str]
        The names, sorted.
    """
    return sorted(schema["columns"])


def _names(columns: list[tuple]) -> list[str]:
    """Give the names of the columns of a table, in their order.

    Parameters
    ----------
    columns : list of tuple
        The columns of the table, as :func:`_schema` gives them.

    Returns
    -------
    list[str]
        Their names.
    """
    return [column[0] for column in columns]


def _primary_key(columns: list[tuple]) -> list[str]:
    """Give the columns of the primary key of a table, in their order in the key.

    Parameters
    ----------
    columns : list of tuple
        The columns of the table, as :func:`_schema` gives them.

    Returns
    -------
    list[str]
        Their names; empty for a table with no primary key.
    """
    by_place = {}  # the name of each column of the key, by its place in the key
    for name, _, place in columns:
        if place > 0:
            by_place[place] = name
    return [by_place[place] for place in sorted(by_place)]


def _schema_lines(schema_a: dict, schema_b: dict) -> list[str]:
    """Say how two schemas differ, by the names of what differs, and never by its SQL.

    Parameters
    ----------
    schema_a, schema_b : dict
        What :func:`_schema` gave for A and for B.

    Returns
    -------
    list[str]
        A line for the entries only in A, for those only in B, for each
        entry of both whose SQL differs (for a table: its columns on one
        side only, of another type, or in another order), and for each
        number that differs. Empty if the schemas are the same.
    """
    entries_a = schema_a["entries"]
    entries_b = schema_b["entries"]
    lines = []
    for side, entries, other in (
        ("A", entries_a, entries_b),
        ("B", entries_b, entries_a),
    ):
        only = sorted(entry for entry in entries if entry not in other)
        if only:
            names = ", ".join(f"{kind} {name}" for kind, name in only)
            lines.append(f"  only in {side}: {names}")
    for entry in sorted(entries_a):
        if entry not in entries_b or entries_a[entry] == entries_b[entry]:
            continue
        kind, name = entry
        if kind == "table":
            columns_a = schema_a["columns"][name]
            columns_b = schema_b["columns"][name]
            lines.append(f"  table {name}: {_definition(columns_a, columns_b)}")
        else:
            lines.append(f"  {kind} {name}: defined otherwise")
    for number in ("user_version", "application_id"):
        if schema_a[number] != schema_b[number]:
            lines.append(
                f"  {number}: {schema_a[number]} in A, {schema_b[number]} in B"
            )
    return lines


def _definition(columns_a: list[tuple], columns_b: list[tuple]) -> str:
    """Say how the columns of a table that is defined otherwise in A and B differ.

    Parameters
    ----------
    columns_a, columns_b : list of tuple
        The columns of the table in A and in B, as :func:`_schema` gives
        them.

    Returns
    -------
    str
        The columns on one side only, of another type, or in another order;
        or, if they are the same, that the table is defined otherwise (a
        rule of a column, or of the table, differs).
    """
    parts = _column_parts(_names(columns_a), _names(columns_b), True)
    types_b = {column[0]: column[1] for column in columns_b}
    other_type = [
        column[0]
        for column in columns_a
        if column[0] in types_b and column[1] != types_b[column[0]]
    ]
    if other_type:
        parts.append(f"columns of another type: {', '.join(other_type)}")
    if not parts:
        return "the same columns, defined otherwise"
    return "; ".join(parts)


def _compare_open_databases(
    before: Path, after: Path, connections: list[sqlite3.Connection], values: bool
) -> tuple[bool, list[str]]:
    """Compare two open databases, and give the lines of the report.

    Parameters
    ----------
    before, after : Path
        A and B.
    connections : list of sqlite3.Connection
        A and B, open.
    values : bool
        False to print no key that holds anything but whole numbers.

    Returns
    -------
    tuple[bool, list[str]]
        Whether the two are equal, and the lines of the report (see
        :func:`compare_databases`).

    Raises
    ------
    CompareError
        If neither holds a table, a table cannot be read, or the keys of a
        table do not rise (:func:`_rows_with_keys`).
    """
    paths = (before, after)
    schema_a = _schema(connections[0], before)
    schema_b = _schema(connections[1], after)
    tables_a = _tables(schema_a)
    tables_b = _tables(schema_b)
    if not tables_a and not tables_b:
        raise CompareError(
            f"neither {before} nor {after} holds a table: there is nothing to compare"
        )
    lines = [f"A (before): {before}", f"B (after): {after}"]
    schema_lines = _schema_lines(schema_a, schema_b)
    if schema_lines:
        lines += ["schema: differs", *schema_lines]
    else:
        lines.append("schema: equal")

    both = [table for table in tables_a if table in tables_b]
    only_a = [table for table in tables_a if table not in tables_b]
    only_b = [table for table in tables_b if table not in tables_a]
    lines.append(
        f"tables: {len(both)} in both; only in A: {_listed(only_a) or 'none'};"
        f" only in B: {_listed(only_b) or 'none'}"
    )
    differ = len(only_a) + len(only_b)
    left_out_words = []
    for table in both:
        columns_a = schema_a["columns"][table]
        columns_b = schema_b["columns"][table]
        left_out = _left_out(table, columns_a, columns_b, connections, paths)
        if left_out:
            left_out_words.append(f"{table} {', '.join(left_out)}")
        line = _compare_table(
            table, columns_a, columns_b, left_out, connections, paths, values
        )
        if line is not None:
            lines.append(line)
            differ += 1
    lines.append(
        "columns not compared (they change in every build):"
        f" {'; '.join(left_out_words) or 'none'}"
    )

    not_kept = 0
    if "id_registry" in both:
        not_kept, ids = _ids_not_kept(connections, paths)
        lines.append(_ids_line(not_kept, ids))

    if differ == 0 and not schema_lines and not_kept == 0:
        lines.append("Equal.")
        return True, lines
    words = []
    if schema_lines:
        words.append("the schema differs")
    if not_kept:
        words.append(f"{_count(not_kept, 'id of A is', 'ids of A are')} not kept in B")
    if differ == 0:
        lines.append(f"Different: the tables are equal, but {' and '.join(words)}.")
        return False, lines
    tables = len(set(tables_a) | set(tables_b))
    verb = "differs" if differ == 1 else "differ"
    words.insert(0, f"{_count(differ, 'table', 'tables')} of {tables} {verb}")
    lines.append(f"Different: {'; '.join(words)}.")
    return False, lines


def _left_out(
    table: str,
    columns_a: list[tuple],
    columns_b: list[tuple],
    connections: list[sqlite3.Connection],
    paths: tuple[Path, Path],
) -> list[str]:
    """Give the columns of a table that are not compared, because they say when and by which build.

    Parameters
    ----------
    table : str
        The table.
    columns_a, columns_b : list of tuple
        Its columns in A and in B, as :func:`_schema` gives them.
    connections : list of sqlite3.Connection
        A and B, open.
    paths : tuple of Path
        A and B, for the words of an error.

    Returns
    -------
    list[str]
        The columns of ``BUILD_COLUMNS`` that both sides have; for
        ``build_info``, also ``catalog`` where every catalog of both sides
        is the name of its own build of curated.db, and nothing more
        (``CATALOG_OF_A_BUILD``).
    """
    common = [name for name in _names(columns_a) if name in _names(columns_b)]
    left_out = [name for name in BUILD_COLUMNS.get(table, ()) if name in common]
    if table == "build_info" and "catalog" in common and "build_id" in common:
        names_its_build = [
            _every_catalog_names_its_build(connection, path)
            for connection, path in zip(connections, paths, strict=True)
        ]
        if all(names_its_build):
            left_out.append("catalog")
    return left_out


def _every_catalog_names_its_build(connection: sqlite3.Connection, path: Path) -> bool:
    """Say whether each catalog of ``build_info`` is the name of the build of its row.

    Parameters
    ----------
    connection : sqlite3.Connection
        The database, open.
    path : Path
        Its file, for the words of an error.

    Returns
    -------
    bool
        True if the table has a row, and the catalog of each is exactly
        ``CATALOG_OF_A_BUILD`` and the ``build_id`` of the row.
    """
    reader = _reader(
        connection, path, 'SELECT "catalog", "build_id" FROM "build_info"', "build_info"
    )
    row = _next_row(reader)
    if row is None:
        return False
    while row is not None:
        catalog, build_id = row
        if not isinstance(build_id, str) or catalog != CATALOG_OF_A_BUILD + build_id:
            return False
        row = _next_row(reader)
    return True


def _compare_table(
    table: str,
    columns_a: list[tuple],
    columns_b: list[tuple],
    left_out: list[str],
    connections: list[sqlite3.Connection],
    paths: tuple[Path, Path],
    values: bool,
) -> str | None:
    """Compare a table of both databases, and say how it differs.

    The rows are first compared in the order SQLite reads them
    (:func:`_same_in_stored_order`). If they differ, or the columns do,
    the table is walked: by its primary key (:func:`_walk_by_key`), or, if
    it has none, or its key is left out or is not the same on both sides,
    by the place of its rows (:func:`_walk_by_place`).

    Parameters
    ----------
    table : str
        The table.
    columns_a, columns_b : list of tuple
        Its columns in A and in B, as :func:`_schema` gives them.
    left_out : list of str
        The columns not compared (:func:`_left_out`).
    connections : list of sqlite3.Connection
        A and B, open.
    paths : tuple of Path
        A and B, for the words of an error.
    values : bool
        False to print no key that holds anything but whole numbers.

    Returns
    -------
    str or None
        The line of the table; None if it is equal.
    """
    names_a = _names(columns_a)
    names_b = _names(columns_b)
    compared = [name for name in names_a if name in names_b and name not in left_out]
    same = _same_in_stored_order(table, compared, connections, paths)
    if same and names_a == names_b:
        return None

    key = _primary_key(columns_a)
    if not key:
        why = "it has no primary key"
    elif key != _primary_key(columns_b):
        why = "its primary key is not the same in A and B"
    elif any(name in left_out for name in key):
        why = f"its key {', '.join(key)} is left out"
    else:
        why = None
    if why is None:
        others = [name for name in compared if name not in key]
        found = _walk_by_key(table, key, others, connections, paths)
        how = f"rows paired by their key ({', '.join(key)})"
    else:
        others = compared
        found = _walk_by_place(table, compared, connections, paths)
        how = f"rows paired in their stored order ({why})"

    parts = [_rows_on_each_side(found["rows_a"], found["rows_b"])]
    parts += _column_parts(names_a, names_b, True)
    parts.append(
        f"{how}: {found['only_a']} only in A, {found['only_b']} only in B,"
        f" {found['changed']} changed"
    )
    hidden = False
    shown = SHOWN if len(key) == 1 else SHOWN_OF_SEVERAL_COLUMNS
    for words, count, keys in (
        ("keys only in A", found["only_a"], found["keys_only_a"]),
        ("keys only in B", found["only_b"], found["keys_only_b"]),
        ("keys changed", found["changed"], found["keys_changed"]),
    ):
        if not keys:
            continue
        if values or all(_is_an_id(each) for each in keys):
            parts.append(f"{words}: {_keys_listed(keys[:shown], count)}")
        else:
            hidden = True
    if hidden:
        parts.append("the keys are not all whole numbers, and are not shown")
    if found["first"] is not None:
        # found["first"] counts from 0; a person counts from 1.
        parts.append(f"the first row that differs is row {found['first'] + 1}")
    changed = [
        f"{name} (in {_count(found['columns'][name], 'row', 'rows')})"
        for name in others
        if found["columns"][name]
    ]
    if changed:
        parts.append(f"columns changed: {', '.join(changed)}")
    if not same and found["only_a"] + found["only_b"] + found["changed"] == 0:
        parts.append("the same rows, in another order")
    return f"  {table}: {'; '.join(parts)}"


def _same_in_stored_order(
    table: str,
    columns: list[str],
    connections: list[sqlite3.Connection],
    paths: tuple[Path, Path],
) -> bool:
    """Say whether a table holds the same rows on both sides, in the order SQLite reads them.

    Both sides are read ``BATCH`` rows at a time, and the reading stops at
    the first batch that differs.

    Parameters
    ----------
    table : str
        The table.
    columns : list of str
        The columns compared.
    connections : list of sqlite3.Connection
        A and B, open.
    paths : tuple of Path
        A and B, for the words of an error.

    Returns
    -------
    bool
        True if each row is equal to the row at its place on the other side,
        value for value, and both sides have as many rows.
    """
    statement = _in_stored_order(table, columns)
    reader_a = _reader(connections[0], paths[0], statement, table)
    reader_b = _reader(connections[1], paths[1], statement, table)
    while True:
        rows_a = _next_batch(reader_a)
        rows_b = _next_batch(reader_b)
        if rows_a != rows_b:
            return False
        if not rows_a:
            return True


def _found(names: list[str]) -> dict:
    """Begin what a walk of a table finds.

    Parameters
    ----------
    names : list of str
        The columns compared, but the key.

    Returns
    -------
    dict
        ``rows_a`` and ``rows_b``; ``only_a``, ``only_b`` and ``changed``,
        the rows only in A, only in B, and in both but changed; the first
        ``SHOWN`` keys of each (``keys_only_a``, ``keys_only_b``,
        ``keys_changed``); ``columns``, how many rows changed in each column;
        and ``first``, the place of the first row that differs, for a walk
        by place.
    """
    return {
        "rows_a": 0,
        "rows_b": 0,
        "only_a": 0,
        "only_b": 0,
        "changed": 0,
        "keys_only_a": [],
        "keys_only_b": [],
        "keys_changed": [],
        "columns": dict.fromkeys(names, 0),
        "first": None,
    }


def _add_key(keys: list, key: tuple | None) -> None:
    """Keep a key if fewer than ``SHOWN`` are kept.

    Parameters
    ----------
    keys : list
        The keys kept.
    key : tuple or None
        The key; None for a row that has none.
    """
    if key is not None and len(keys) < SHOWN:
        keys.append(key)


def _add_changed(
    found: dict, key: tuple | None, row_a: tuple, row_b: tuple, names: list[str]
) -> None:
    """Count a row that is in both, but changed, and each of its columns that changed.

    Parameters
    ----------
    found : dict
        What the walk found (:func:`_found`).
    key : tuple or None
        The key of the row; None for a walk by place.
    row_a, row_b : tuple
        The values of the row in A and in B, but its key, in the order of
        ``names``.
    names : list of str
        The columns of those values.
    """
    found["changed"] += 1
    _add_key(found["keys_changed"], key)
    for name, value_a, value_b in zip(names, row_a, row_b, strict=True):
        if value_a != value_b:
            found["columns"][name] += 1


def _as_sqlite_orders(key: tuple) -> tuple:
    """Give what a key is sorted by, so that keys are in the order SQLite gives them.

    SQLite puts a value with no value (NULL) first, then numbers by their
    size (whole or not), then texts by their bytes (``COLLATE BINARY``: upper
    case before lower case, a letter that is not ASCII after both), then
    other bytes.

    Parameters
    ----------
    key : tuple
        The values of the key, as SQLite gives them.

    Returns
    -------
    tuple
        For each value, its rank and what it is sorted by within the rank.
    """
    parts = []
    for value in key:
        if value is None:
            parts.append((0, 0))
        elif isinstance(value, (int, float)):
            parts.append((1, value))
        elif isinstance(value, str):
            parts.append((2, value.encode("utf-8")))
        else:
            parts.append((3, bytes(value)))
    return tuple(parts)


def _comes_before(key_a: tuple, key_b: tuple) -> bool:
    """Say whether a key comes before another, in the order SQLite gives them.

    Python compares two numbers, two texts or two runs of bytes as SQLite
    does, for a database whose text is UTF-8: a text by its letters, which
    is the order of its UTF-8 bytes. Only values of two kinds, such as a
    number and a text, or NULL and anything, cannot be compared by Python:
    then the ranks of :func:`_as_sqlite_orders` decide. So the quick way is
    taken for nearly every key.

    Parameters
    ----------
    key_a, key_b : tuple
        The values of two keys, as SQLite gives them.

    Returns
    -------
    bool
        True if ``key_a`` comes before ``key_b``.
    """
    try:
        return key_a < key_b
    except TypeError:
        return _as_sqlite_orders(key_a) < _as_sqlite_orders(key_b)


def _rows_with_keys(reader: dict, size: int) -> Iterator[tuple[tuple, tuple]]:
    """Give each row of a reader with its key, one at a time, and check that the keys rise.

    The merge of two tables by their key holds only if each key comes after
    the one before it, in the order of :func:`_comes_before`. It does not
    where SQLite stores text in UTF-16, which it orders by the bytes of
    UTF-16, nor where a key is NULL or given twice, as a table with a rowid
    allows. Then the counts would be made up: the table is refused instead,
    before its batch is given.

    This gives the rows as Python's own ``zip`` does, and takes and compares
    the keys of a batch all at once, by ``map``, ``operator.itemgetter``
    and ``operator.lt``, which loop in C. So the walk is no slower than it
    was without the check: a call of a function of Python for each row
    would make it about a fifth slower.

    Parameters
    ----------
    reader : dict
        What :func:`_reader` gave, for a statement that reads in the order of
        a key (:func:`_in_key_order`). Its ``count`` grows by each batch.
    size : int
        How many columns the key has: the first of each row.

    Yields
    ------
    tuple
        The key of a row, and the row.

    Raises
    ------
    CompareError
        If a key does not come after the key before it.
    """
    take_key = operator.itemgetter(slice(size))
    last = None
    while True:
        rows = _next_batch(reader)
        if not rows:
            return
        keys = list(map(take_key, rows))
        if not _rising(last, keys):
            raise CompareError(
                f"the keys of the table {reader['table']} of {reader['path']} do not"
                " come in the order that the comparison needs (a text stored in another"
                " encoding than UTF-8, or a key that is empty or given twice), so this"
                " table cannot be compared by its key: compare copies of the two"
                " databases written in UTF-8, with each key given once"
            )
        last = keys[-1]
        reader["count"] += len(rows)
        yield from zip(keys, rows, strict=True)


def _rising(last: tuple | None, keys: list[tuple]) -> bool:
    """Say whether each key comes after the one before it, the first after ``last``.

    Parameters
    ----------
    last : tuple or None
        The key of the row before the first; None for none.
    keys : list of tuple
        The keys of a batch, in the order read.

    Returns
    -------
    bool
        True if each comes after the one before it (:func:`_comes_before`).
    """
    if last is not None and not _comes_before(last, keys[0]):
        return False
    try:
        # A loop in C; Python cannot compare values of two kinds, such as
        # NULL and a text, and then says so with a TypeError.
        return all(map(operator.lt, keys, itertools.islice(keys, 1, None)))
    except TypeError:
        for key, after in itertools.pairwise(keys):
            if not _comes_before(key, after):
                return False
        return True


def _walk_by_key(
    table: str,
    key: list[str],
    others: list[str],
    connections: list[sqlite3.Connection],
    paths: tuple[Path, Path],
) -> dict:
    """Walk a table of both sides side by side, in the order of its primary key.

    Both sides are read in the order of the key (:func:`_in_key_order`),
    ``BATCH`` rows at a time, so the memory used does not grow with the
    table. At each step the two rows that come first are compared: a key on
    one side only is counted there, and the rows of a key on both sides are
    compared value for value.

    Parameters
    ----------
    table : str
        The table.
    key : list of str
        The columns of its primary key.
    others : list of str
        The other columns compared.
    connections : list of sqlite3.Connection
        A and B, open.
    paths : tuple of Path
        A and B, for the words of an error.

    Returns
    -------
    dict
        What the walk found (:func:`_found`).
    """
    statement = _in_key_order(table, key, others)
    reader_a = _reader(connections[0], paths[0], statement, table)
    reader_b = _reader(connections[1], paths[1], statement, table)
    found = _found(others)
    size = len(key)
    # Each side gives pairs: the key of a row, and the row.
    pairs_a = _rows_with_keys(reader_a, size)
    pairs_b = _rows_with_keys(reader_b, size)
    pair_a = next(pairs_a, None)
    pair_b = next(pairs_b, None)
    while pair_a is not None or pair_b is not None:
        if pair_a is not None and pair_b is not None and pair_a[0] == pair_b[0]:
            # The same key on both sides: compare the rows.
            if pair_a[1] != pair_b[1]:
                row_a, row_b = pair_a[1], pair_b[1]
                _add_changed(found, pair_a[0], row_a[size:], row_b[size:], others)
            pair_a = next(pairs_a, None)
            pair_b = next(pairs_b, None)
        elif pair_a is not None and (
            pair_b is None or _comes_before(pair_a[0], pair_b[0])
        ):
            # The key of A comes first: B has no row of that key.
            found["only_a"] += 1
            _add_key(found["keys_only_a"], pair_a[0])
            pair_a = next(pairs_a, None)
        elif pair_b is not None:
            # The key of B comes first: A has no row of that key.
            found["only_b"] += 1
            _add_key(found["keys_only_b"], pair_b[0])
            pair_b = next(pairs_b, None)
    found["rows_a"] = reader_a["count"]
    found["rows_b"] = reader_b["count"]
    return found


def _walk_by_place(
    table: str,
    columns: list[str],
    connections: list[sqlite3.Connection],
    paths: tuple[Path, Path],
) -> dict:
    """Walk a table of both sides side by side, its rows paired by their place.

    The rows are read in the order SQLite reads them, ``BATCH`` at a time:
    the first row of A with the first of B, and so on. A row past the end
    of the other side is on its side only.

    Parameters
    ----------
    table : str
        The table.
    columns : list of str
        The columns compared.
    connections : list of sqlite3.Connection
        A and B, open.
    paths : tuple of Path
        A and B, for the words of an error.

    Returns
    -------
    dict
        What the walk found (:func:`_found`), with ``first``, the place of
        the first row that differs, counted from 0.
    """
    statement = _in_stored_order(table, columns)
    reader_a = _reader(connections[0], paths[0], statement, table)
    reader_b = _reader(connections[1], paths[1], statement, table)
    found = _found(columns)
    place = 0
    row_a = _next_row(reader_a)
    row_b = _next_row(reader_b)
    while row_a is not None or row_b is not None:
        if row_a is None:
            found["only_b"] += 1
        elif row_b is None:
            found["only_a"] += 1
        elif row_a != row_b:
            _add_changed(found, None, row_a, row_b, columns)
        if found["first"] is None and row_a != row_b:
            found["first"] = place
        place += 1
        row_a = _next_row(reader_a)
        row_b = _next_row(reader_b)
    found["rows_a"] = reader_a["count"]
    found["rows_b"] = reader_b["count"]
    return found


def _is_an_id(key: tuple) -> bool:
    """Say whether each value of a key is a whole number, such as an id.

    Parameters
    ----------
    key : tuple
        The values of the key.

    Returns
    -------
    bool
        True if each is a whole number: a key that ``--no-values`` may show.
    """
    return all(isinstance(value, int) for value in key)


def _keys_listed(keys: list[tuple], count: int) -> str:
    """Write the keys kept of some rows, and count the others.

    Parameters
    ----------
    keys : list of tuple
        The first ``SHOWN`` keys.
    count : int
        How many rows there are.

    Returns
    -------
    str
        Such as ``10000007``, ``(20000001, 3), (20000001, 7)``, or
        ``('cpt', 20000001)``, then ``and 20 more`` if there are more rows.
    """
    words = []
    for key in keys:
        if len(key) == 1:
            words.append(_shown(key[0]))
        else:
            words.append("(" + ", ".join(_shown(value) for value in key) + ")")
    listed = ", ".join(words)
    if count > len(keys):
        listed += f" and {count - len(keys)} more"
    return listed


def _ids_not_kept(
    connections: list[sqlite3.Connection], paths: tuple[Path, Path]
) -> tuple[int, int]:
    """Count the ids of A that B does not keep, as the check of a build counts them.

    Both tables ``id_registry`` are walked side by side, in the order of
    their key (kind, id). An id of A is kept when B has a row of the same
    kind and id whose ``KEPT_ID_COLUMNS`` are the same. This is the rule of
    the script that the recipes of a build showed before this line: a JOIN
    that compares each column with ``=``, so that a column with no value
    (NULL) is never the same, but ``source_created_at`` with ``IS``, so that
    two with no value are.

    Parameters
    ----------
    connections : list of sqlite3.Connection
        A and B, open; both hold ``id_registry``.
    paths : tuple of Path
        A and B, for the words of an error.

    Returns
    -------
    tuple[int, int]
        The ids of A that B does not keep, and all the ids of A.

    Raises
    ------
    CompareError
        If a table cannot be read, or its keys do not rise, as a registry
        without its key can hold an id twice (:func:`_rows_with_keys`).
    """
    key = ["kind", "id"]
    statement = _in_key_order("id_registry", key, list(KEPT_ID_COLUMNS[2:]))
    reader_a = _reader(connections[0], paths[0], statement, "id_registry")
    reader_b = _reader(connections[1], paths[1], statement, "id_registry")
    not_kept = 0
    # Each side gives pairs: the key (kind, id) of a row, and the row.
    pairs_a = _rows_with_keys(reader_a, len(key))
    pairs_b = _rows_with_keys(reader_b, len(key))
    pair_a = next(pairs_a, None)
    pair_b = next(pairs_b, None)
    while pair_a is not None:
        while pair_b is not None and _comes_before(pair_b[0], pair_a[0]):
            pair_b = next(pairs_b, None)
        if (
            pair_b is None
            or pair_b[0] != pair_a[0]
            or not _is_kept(pair_a[1], pair_b[1])
        ):
            not_kept += 1
        pair_a = next(pairs_a, None)
    return not_kept, reader_a["count"]


def _is_kept(row_a: tuple, row_b: tuple) -> bool:
    """Say whether an id of A is kept by the row of B of the same kind and id.

    Parameters
    ----------
    row_a, row_b : tuple
        The values of ``KEPT_ID_COLUMNS`` in A and in B.

    Returns
    -------
    bool
        True if each value is the same: ``source_created_at`` as SQL's
        ``IS`` compares (two with no value are the same), each other as
        ``=`` does (a value that is not there is never the same).
    """
    for column, value_a, value_b in zip(KEPT_ID_COLUMNS, row_a, row_b, strict=True):
        if column == "source_created_at":
            if value_a != value_b:
                return False
        elif value_a is None or value_a != value_b:
            return False
    return True


def _ids_line(not_kept: int, ids: int) -> str:
    """Write the line that says how many ids of A that B does not keep.

    Parameters
    ----------
    not_kept : int
        The ids of A that B does not keep.
    ids : int
        All the ids of A.

    Returns
    -------
    str
        ``ids of A that B does not keep: <n> of <n>``.
    """
    return f"ids of A that B does not keep: {not_kept} of {ids}"
