"""Compare two folders of results of an extraction, and say what differs.

``gex compare BEFORE AFTER`` calls :func:`compare`. It is how a change is
checked: keep a copy of ``results/`` before the change, extract again, and
compare the copy (A) with the new results (B). It writes nothing.

How two folders of results are compared (:func:`compare_results`):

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
CSV file as they are read.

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
"""

import filecmp
import gzip
import json
import zlib
from pathlib import Path

import pandas as pd

from geotech_extract.fileio import sha256_file
from geotech_extract.pipeline import EXTRACT_KINDS
from geotech_extract.result_files import CHOSEN_RECORDS, CSV_COLUMNS

LEFT_OUT_OF_STATEMENTS = ("started_at", "ended_at", "git_commit", "package_version")
"""The keys of a statement that are not compared: they differ in every run.
Only the keys at the top of a statement are left out."""

SHOWN = 20
"""The most files of a kind that are described, and the most record ids or
names of files that a line lists. The others are counted."""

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


class CompareError(RuntimeError):
    """Two folders that cannot be compared. The words say why."""


def compare(
    before: Path, after: Path, *, values: bool = True
) -> tuple[bool, list[str]]:
    """Compare two folders of results, and say what differs.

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
        If a path is not there, or is not a folder, or the two cannot be
        compared (see :func:`compare_results`), or a file or a folder cannot
        be read.
    """
    for path in (before, after):
        if path.is_symlink() and not path.exists():
            raise CompareError(_leads_to_nothing(path))
        if not path.exists():
            raise CompareError(f"{path} is not there")
    for path in (before, after):
        if not path.is_dir():
            raise CompareError(
                f"{path} is not a folder: give two folders of results, or two"
                " folders that hold results/"
            )
    try:
        return compare_results(before, after, values=values)
    except OSError as error:
        # Only the name of the file and the words of the system: never what
        # the file holds.
        words = f"{error.filename or 'a file of the results'} cannot be read"
        if error.strerror:
            words += f": {error.strerror}"
        raise CompareError(words) from error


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
    if chosen_a is not None or chosen_b is not None:
        records, kinds = _chosen_of_both(chosen_a, chosen_b)
        names, left_out = _of_the_chosen(names, files_a, files_b, records, kinds)
        lines += _chosen_lines(chosen_a, chosen_b, records, kinds, files_a, files_b)
        if left_out:
            lines.append(f"left out: {_listed(left_out)}")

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
            "neither A nor B holds a file or a row of the chosen records: there is"
            " nothing to compare"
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
    """
    tables = []
    for path in (path_a, path_b):
        table = None if path is None else _read_table(path)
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
    if records is not None:
        chosen = [str(record) for record in records]
        table_a = table_a[table_a["nzgd_id"].isin(chosen)]
        table_b = table_b[table_b["nzgd_id"].isin(chosen)]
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
            f"{folder} holds chosen records whose extraction did not end"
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
    for chosen in sides:
        if set(chosen["records"]) != records:
            raise CompareError("the two folders hold other chosen records")
        if set(chosen["kinds"]) != kinds:
            raise CompareError(
                "the two folders hold chosen records of other kinds of extraction"
            )
    return records, [kind for kind in EXTRACT_KINDS if kind in kinds]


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
) -> tuple[list[str], list[str]]:
    """Choose the files to compare when a side holds chosen records only.

    Compared: the file of a chosen record, and a CSV file of many records,
    of a kind extracted for them. Left out, and named: a statement, the
    record index, and any other file of no record. Not compared, and not
    named: the file of another record, and a file of a kind not extracted
    for them.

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
        elif _is_table(name) and _has_record_column(files_a.get(name) or files_b[name]):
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
        of_kinds = f" of the kinds {', '.join(kinds)}"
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
