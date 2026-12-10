"""``gex compare``: two folders of results, and what differs between them.

The folders are copies of the results of the practice workspace, built once
for the session (``tests/conftest.py::practice_built``). A test changes its
own copy, never the practice workspace.
"""

import csv
import gzip
import hashlib
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner, Result

from geotech_extract import compare_outputs, pipeline
from geotech_extract.cli import app
from geotech_extract.compare_outputs import (
    KIND_OF,
    KINDS_IN_ORDER,
    LEFT_OUT_OF_STATEMENTS,
    SHOWN,
    VALUES_SHOWN,
    CompareError,
)
from geotech_extract.result_files import CHOSEN_RECORDS

# The practice build runs the context step, whose libraries warn of threads.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

runner = CliRunner()


def _copies(practice_built: SimpleNamespace, tmp_path: Path) -> tuple[Path, Path]:
    """Copy the results of the practice build twice: A and B, each a folder that holds results/."""
    results = practice_built.workspace.results_dir
    before = tmp_path / "before"
    after = tmp_path / "after"
    shutil.copytree(results, before / "results")
    shutil.copytree(results, after / "results")
    return before, after


def _compare(before: Path, after: Path, *options: str) -> Result:
    """Run ``gex compare`` on two folders."""
    return runner.invoke(app, ["compare", str(before), str(after), *options])


def _files_of(folder: Path, kind: str) -> int:
    """Count the files of one kind in a folder of results."""
    count = 0
    for path in folder.rglob("*"):
        if path.is_file() and KIND_OF[path.relative_to(folder).parts[0]] == kind:
            count += 1
    return count


def _all_files(folder: Path) -> int:
    """Count the files in a folder of results."""
    return sum(1 for path in folder.rglob("*") if path.is_file())


def test_the_constants_are_those_of_the_plan() -> None:
    assert LEFT_OUT_OF_STATEMENTS == (
        "started_at",
        "ended_at",
        "git_commit",
        "package_version",
    )
    assert SHOWN == 20
    assert VALUES_SHOWN == 3
    assert KIND_OF == {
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
    # Each kind once, in its order, then the kind of a name that is not listed.
    assert KINDS_IN_ORDER == (*dict.fromkeys(KIND_OF.values()), "other")
    assert issubclass(CompareError, RuntimeError)
    assert CHOSEN_RECORDS == "chosen_records.json"


def test_a_copy_of_the_results_is_equal(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == f"A (before): {before / 'results'}"
    assert lines[1] == f"B (after): {after / 'results'}"
    assert lines[-1] == "Equal."
    cpt = _files_of(before / "results", "cpt")
    assert (
        f"cpt: {cpt} files in both: {cpt} equal, 0 differ; 0 only in A; 0 only in B"
        in lines
    )
    assert "statements: 5 in both, equal (times, commit and version left out)" in lines
    assert "index: 1 file in both: 1 equal, 0 differ; 0 only in A; 0 only in B" in lines
    # The kinds come in their order, each once, and nothing is described.
    kinds = [line.split(":")[0] for line in lines[2:-1]]
    assert kinds == ["cpt", "spt", "velocity", "dilatometer", "statements", "index"]

    # A folder of results given as it is, and the workspace itself, are the same.
    equal, lines = compare_outputs.compare(
        before / "results", practice_built.workspace.root
    )
    assert equal is True
    assert lines[1] == f"B (after): {practice_built.workspace.results_dir}"
    assert lines[-1] == "Equal."


def test_the_results_of_an_extraction_again_without_a_change_are_equal(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """As docs/changing-the-code.md says: the statements differ only in what is left out."""
    workspace = tmp_path / "workspace"
    shutil.copytree(practice_built.workspace.root, workspace)

    result = runner.invoke(app, ["extract", str(workspace)])

    assert result.exit_code == 0, result.output
    statement = Path("results") / "statements" / "cpt.json"
    before = json.loads((practice_built.workspace.root / statement).read_text())
    after = json.loads((workspace / statement).read_text())
    assert after["started_at"] != before["started_at"]
    result = _compare(practice_built.workspace.root, workspace)
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "Equal."


def test_statements_differ_only_where_they_may(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "statements" / "cpt.json"
    statement = json.loads(path.read_text())
    statement["started_at"] = "2000-01-01T00:00:00Z"
    statement["ended_at"] = "2000-01-01T00:00:01Z"
    statement["git_commit"] = "0" * 40
    statement["package_version"] = "0.0.0"
    path.write_text(json.dumps(statement, indent=4))

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "statements: 5 in both, equal (times, commit and version left out)" in lines
    assert lines[-1] == "Equal."

    setting = "take_unlisted_column_name_combinations"
    assert statement["parameters"]["cpt"][setting] is False
    statement["parameters"]["cpt"][setting] = True
    path.write_text(json.dumps(statement))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert (
        "statements: 5 files in both: 4 equal, 1 differs; 0 only in A; 0 only in B"
        " (times, commit and version left out)"
    ) in lines
    assert f"  statements/cpt.json: /parameters/cpt/{setting}: false -> true" in lines
    total = _all_files(before / "results")
    assert lines[-1] == (
        f"Different: 1 file differs, 0 only in A, 0 only in B (of {total} files)."
    )


def test_a_file_changed_with_its_size_and_its_time_kept_differs(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """The bytes decide, not the size, nor the size and the time of a change."""
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "spt" / "records" / "complete"
    content = path.read_bytes()
    path.write_bytes(content[:-2] + bytes([content[-2] ^ 1]) + content[-1:])
    kept = (before / "results" / "spt" / "records" / "complete").stat()
    os.utime(path, ns=(kept.st_atime_ns, kept.st_mtime_ns))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    size = len(content)
    assert f"  spt/records/complete: bytes differ ({size} in A, {size} in B)" in (
        result.output.splitlines()
    )


def test_a_statement_whose_keys_stand_in_another_order_is_equal(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """The order of the keys of an object does not count, at any depth."""
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "statements" / "cpt.json"
    statement = json.loads(path.read_text())
    statement["parameters"]["cpt"] = dict(
        reversed(list(statement["parameters"]["cpt"].items()))
    )
    path.write_text(json.dumps(dict(reversed(list(statement.items())))))
    assert (
        path.read_bytes()
        != (before / "results" / "statements" / "cpt.json").read_bytes()
    )

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "Equal."


def test_a_left_out_key_deeper_in_a_statement_is_compared(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Only the four keys at the top of a statement are left out."""
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "statements" / "cpt.json"
    statement = json.loads(path.read_text())
    statement["parameters"]["cpt"]["started_at"] = "2000-01-01T00:00:00Z"
    path.write_text(json.dumps(statement))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert "  statements/cpt.json: /parameters/cpt/started_at" in result.output


@pytest.mark.parametrize("change", ["line ends", "quotes"])
def test_a_csv_file_whose_line_ends_or_quotes_alone_changed_differs(
    practice_built: SimpleNamespace, tmp_path: Path, change: str
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_sheets.csv"
    sheets = pd.read_csv(path, dtype=str, keep_default_na=False)
    if change == "line ends":
        # The other line end than the file has.
        other = "\n" if b"\r\n" in path.read_bytes() else "\r\n"
        sheets.to_csv(path, index=False, lineterminator=other)
    else:
        sheets.to_csv(path, index=False, quoting=csv.QUOTE_ALL)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    (line,) = [line for line in result.output.splitlines() if "cpt_sheets.csv" in line]
    assert line.startswith(
        f"  cpt_sheets.csv: {len(sheets)} rows in A, {len(sheets)} in B; the rows of each"
        " record are the same; bytes differ ("
    )


def test_a_statement_whose_values_are_nested_otherwise_differs(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Two statements are equal as JSON, not by the paths of their values."""
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "statements" / "cpt.json"
    statement = json.loads(path.read_text())
    settings = statement["parameters"]["cpt"]
    # A list made an object with the keys "0", "1", ...: the same paths.
    combinations = settings["column_name_combinations"]
    settings["column_name_combinations"] = {
        str(place): combination for place, combination in enumerate(combinations)
    }
    path.write_text(json.dumps(statement))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert (
        "  statements/cpt.json: the values are the same at the same paths, nested"
        " otherwise"
    ) in result.output.splitlines()

    # A key that holds a / in place of two keys, one inside the other.
    settings["column_name_combinations"] = combinations
    scale = settings.pop("depth_scale")
    for key, value in scale.items():
        settings[f"depth_scale/{key}"] = value
    path.write_text(json.dumps(statement))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output


def test_a_changed_trace_is_named_by_record_with_its_first_changed_values(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_trace" / "1.parquet"
    trace = pd.read_parquet(path)
    old = trace["qc"].tolist()
    new = [100.5, 101.5, 102.5, 103.5]
    for row, value in zip((5, 6, 7, 8), new, strict=True):
        trace.iloc[row, trace.columns.get_loc("qc")] = value
    trace.to_parquet(path, index=False)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    cpt = _files_of(before / "results", "cpt")
    assert (
        f"cpt: {cpt} files in both: {cpt - 1} equal, 1 differs; 0 only in A; 0 only in B"
        in lines
    )
    assert "  records whose results differ: 1" in lines
    rows = len(trace)
    assert (
        f"  cpt_trace/1.parquet: {rows} rows in A, {rows} in B;"
        f" row 5, qc: {old[5]} -> 100.5; row 6, qc: {old[6]} -> 101.5;"
        f" row 7, qc: {old[7]} -> 102.5; and 1 more cell"
    ) in lines


def test_a_file_on_one_side_is_named(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    (after / "results" / "cpt_trace" / "2.parquet").unlink()
    ags = after / "results" / "spt" / "records" / "ags"
    shutil.copy(ags / "3.json", ags / "30.json")

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    cpt = _files_of(before / "results", "cpt")
    spt = _files_of(before / "results", "spt")
    index = lines.index(
        f"cpt: {cpt - 1} files in both: {cpt - 1} equal, 0 differ; 1 only in A; 0 only in B"
    )
    # Record 2 still has a file of a sheet that gave no trace in B.
    assert lines[index + 1 : index + 3] == [
        "  records whose results differ: 2",
        "  files only in A: cpt_trace/2.parquet",
    ]
    index = lines.index(
        f"spt: {spt} files in both: {spt} equal, 0 differ; 0 only in A; 1 only in B"
    )
    assert lines[index + 1 : index + 3] == [
        "  records only in B: 30",
        "  files only in B: spt/records/ags/30.json",
    ]
    total = _all_files(before / "results") + 1
    assert lines[-1] == (
        f"Different: 0 files differ, 1 only in A, 1 only in B (of {total} files)."
    )


def test_a_record_whose_own_files_are_gone_but_not_its_rows_has_results_on_both_sides(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Records only in A have no results at all in B, also in an equal CSV file."""
    before, after = _copies(practice_built, tmp_path)
    for folder in ("cpt_trace", "failed_cpt_trace"):
        (after / "results" / folder / "1.parquet").unlink()
    sheets = pd.read_csv(after / "results" / "cpt_sheets.csv", dtype=str)
    assert "1" in set(sheets["nzgd_id"])

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert "  records whose results differ: 1" in lines
    assert not any(line.startswith("  records only in A") for line in lines)


def test_rows_of_one_record_in_a_report_are_named_by_record(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_sheets.csv"
    sheets = pd.read_csv(path, dtype=str, keep_default_na=False)
    (row,) = sheets.index[sheets["nzgd_id"] == "6"]
    old = sheets.loc[row, "reason"]
    sheets.loc[row, "reason"] = "a made-up reason"
    # Written again by pandas: the bytes of other rows may differ, their values not.
    sheets.to_csv(path, index=False)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert "  records whose results differ: 6" in lines
    assert (
        f"  cpt_sheets.csv: {len(sheets)} rows in A, {len(sheets)} in B;"
        f" record 6, row 0, reason: {old!r} -> 'a made-up reason'"
    ) in lines


def test_the_record_index_is_compared_decompressed(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "record_index.csv.gz"
    content = gzip.decompress(path.read_bytes())
    path.write_bytes(gzip.compress(content, mtime=1))
    assert (
        path.read_bytes() != (before / "results" / "record_index.csv.gz").read_bytes()
    )

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "index: 1 file in both: 1 equal, 0 differ; 0 only in A; 0 only in B" in lines
    assert lines[-1] == "Equal."

    # A record taken out of the index is named, read from the gzipped file.
    index = pd.read_csv(path, dtype=str, keep_default_na=False)
    index[index["nzgd_id"] != "5"].to_csv(path, index=False)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    at = lines.index(
        "index: 1 file in both: 0 equal, 1 differs; 0 only in A; 0 only in B"
    )
    assert lines[at + 1 : at + 3] == [
        "  records only in A: 5",
        (
            f"  record_index.csv.gz: {len(index)} rows in A, {len(index) - 1} in B;"
            " record 5: 1 row in A, 0 in B"
        ),
    ]


def test_at_most_20_files_a_kind_are_described_and_all_are_counted(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    trace = pd.read_parquet(before / "results" / "cpt_trace" / "1.parquet")
    changed = trace.copy()
    changed["qc"] = changed["qc"] + 1
    records = list(range(100, 125))
    for record in records:
        trace.to_parquet(before / "results" / "cpt_trace" / f"{record}.parquet")
        changed.to_parquet(after / "results" / "cpt_trace" / f"{record}.parquet")

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    cpt = _files_of(before / "results", "cpt")
    assert (
        f"cpt: {cpt} files in both: {cpt - 25} equal, 25 differ; 0 only in A; 0 only in B"
        in lines
    )
    shown = ", ".join(str(record) for record in records[:20])
    assert f"  records whose results differ: {shown} and 5 more" in lines
    described = [
        line.split(":")[0] for line in lines if line.startswith("  cpt_trace/")
    ]
    assert described == [f"  cpt_trace/{record}.parquet" for record in records[:20]]
    assert "  and 5 more files that differ" in lines
    total = _all_files(before / "results")
    assert lines[-1] == (
        f"Different: 25 files differ, 0 only in A, 0 only in B (of {total} files)."
    )


def _changed_everywhere(before: Path, after: Path) -> list[str]:
    """Change values of every form of result file in B, and give the values involved.

    Returns
    -------
    list of str
        The values before and after each change, as text.
    """
    results = after / "results"
    involved = []

    trace_path = results / "cpt_trace" / "1.parquet"
    trace = pd.read_parquet(trace_path)
    involved.append(str(trace["qc"].iloc[5]))
    trace.iloc[5, trace.columns.get_loc("qc")] = 9876.5
    trace.to_parquet(trace_path, index=False)
    involved.append("9876.5")

    sheets_path = results / "cpt_sheets.csv"
    sheets = pd.read_csv(sheets_path, dtype=str, keep_default_na=False)
    (row,) = sheets.index[sheets["nzgd_id"] == "6"]
    involved.append(sheets.loc[row, "reason"])
    sheets.loc[row, "reason"] = "a made-up reason"
    sheets.to_csv(sheets_path, index=False)
    involved.append("a made-up reason")

    unread_path = results / "supplemental_values" / "supplemental_unread.csv"
    unread = pd.read_csv(unread_path, dtype=str, keep_default_na=False)
    involved.append(unread.loc[0, "text"])
    unread.loc[0, "text"] = "a made-up label:"
    unread.to_csv(unread_path, index=False)
    involved.append("a made-up label:")

    spt_path = results / "spt" / "records" / "ags" / "3.json"
    borehole = json.loads(spt_path.read_text())
    involved.append(borehole["source_file"])
    borehole["source_file"] = "a-made-up-file.ags"
    spt_path.write_text(json.dumps(borehole))
    involved.append("a-made-up-file.ags")

    statement_path = results / "statements" / "cpt.json"
    statement = json.loads(statement_path.read_text())
    statement["parameters"]["cpt"]["column_name_combinations"].append(
        ["made-up depth", "made-up qc", "made-up fs", ""]
    )
    statement_path.write_text(json.dumps(statement))
    involved += ["made-up depth", "made-up qc", "made-up fs"]

    (results / "spt" / "records" / "complete").write_text("made-up bytes\n")
    return involved


def test_no_values_prints_no_value_of_a_file(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    involved = _changed_everywhere(before, after)

    with_values = _compare(before, after)

    assert with_values.exit_code == 1, with_values.output
    # The changes are described, with their values.
    for value in (
        "9876.5",
        "a made-up reason",
        "a made-up label:",
        "a-made-up-file.ags",
    ):
        assert value in with_values.output
    assert '/0 (only in B): "made-up depth"' in with_values.output

    result = _compare(before, after, "--no-values")

    assert result.exit_code == 1, result.output
    for value in involved:
        assert value not in result.output, value
    assert " -> " not in result.output
    lines = result.output.splitlines()
    rows = len(pd.read_parquet(after / "results" / "cpt_trace" / "1.parquet"))
    assert f"  cpt_trace/1.parquet: {rows} rows in A, {rows} in B; row 5, qc" in lines
    sheets = len(pd.read_csv(after / "results" / "cpt_sheets.csv"))
    assert (
        f"  cpt_sheets.csv: {sheets} rows in A, {sheets} in B; record 6, row 0, reason"
        in lines
    )
    assert (
        "  supplemental_values/supplemental_unread.csv: 1 row in A, 1 in B; row 0, text"
    ) in lines
    assert "  spt/records/ags/3.json: /source_file" in lines
    assert (
        "  statements/cpt.json: /parameters/cpt/column_name_combinations/"
        in result.output
    )
    assert "(only in B)" in result.output
    size = (before / "results" / "spt" / "records" / "complete").stat().st_size
    assert f"  spt/records/complete: bytes differ ({size} in A, 14 in B)" in lines
    # The same lines as with the values, but for the values.
    assert len(lines) == len(with_values.output.splitlines())


def test_no_values_names_no_column_that_was_read_from_a_row(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """A CSV file written without its header line: pandas reads its first row as one.

    Under --no-values a column is named only when its name is in both
    headers and is a name as the package writes it; columns on one side
    only are counted.
    """
    made_up = "Ottoline Quibble sheet"
    before, after = _copies(practice_built, tmp_path)
    sheets_path = after / "results" / "cpt_sheets.csv"
    sheets = pd.read_csv(sheets_path, dtype=str, keep_default_na=False)
    sheets.loc[0, "sheet_name"] = made_up
    sheets.to_csv(sheets_path, index=False, header=False)
    unread_path = after / "results" / "supplemental_values" / "supplemental_unread.csv"
    unread = pd.read_csv(unread_path, dtype=str, keep_default_na=False)
    unread.loc[0, "examples"] = f"a-made-up-file.xlsx[{made_up}]"
    unread.to_csv(unread_path, index=False, header=False)
    read_as = pd.read_csv(sheets_path, dtype=str, keep_default_na=False).columns

    with_values = _compare(before, after)
    result = _compare(before, after, "--no-values")

    assert with_values.exit_code == 1, with_values.output
    assert f"columns only in B: {', '.join(read_as)}" in with_values.output
    assert result.exit_code == 1, result.output
    assert made_up not in result.output
    for value in (
        sheets.loc[0, "file_name"],
        unread.loc[0, "text"],
        unread.loc[0, "examples"],
    ):
        assert value not in result.output, value
    (line,) = [line for line in result.output.splitlines() if "cpt_sheets.csv" in line]
    assert (
        f"; {len(sheets.columns)} columns only in A; {len(read_as)} columns only in B"
        in line
    )

    # Both written without their header line: the first rows are read as two
    # equal headers. A cell that changed in the column of the sheet's name is
    # said by its place: that name is not one the package writes.
    sheets.to_csv(before / "results" / "cpt_sheets.csv", index=False, header=False)
    sheets.loc[1, "sheet_name"] = "another made-up sheet"
    sheets.to_csv(sheets_path, index=False, header=False)
    place = list(sheets.columns).index("sheet_name")

    result = _compare(before, after, "--no-values")

    assert result.exit_code == 1, result.output
    assert made_up not in result.output
    (line,) = [line for line in result.output.splitlines() if "cpt_sheets.csv" in line]
    assert f"; row 0, column {place}" in line


@pytest.mark.parametrize("marker", ["Zebedee_Brown", "Ōtiletta", "Quibble"])
def test_no_values_names_a_column_of_a_csv_file_only_if_the_package_writes_it(
    practice_built: SimpleNamespace, tmp_path: Path, marker: str
) -> None:
    """Both files written without their header line: their first rows are read as headers.

    A made-up name in the first row is then the name of a column in both,
    written like a name of a column: one word, words joined by _, or a
    letter that is not ASCII. Under --no-values it is not printed: a column
    of a CSV file is named only if the package writes that name.
    """
    before, after = _copies(practice_built, tmp_path)
    sheets = pd.read_csv(
        before / "results" / "cpt_sheets.csv", dtype=str, keep_default_na=False
    )
    sheets.loc[0, "sheet_name"] = marker
    sheets.to_csv(before / "results" / "cpt_sheets.csv", index=False, header=False)
    sheets.loc[1, "sheet_name"] = "another made-up sheet"
    sheets.to_csv(after / "results" / "cpt_sheets.csv", index=False, header=False)
    place = list(sheets.columns).index("sheet_name")

    result = _compare(before, after, "--no-values")

    assert result.exit_code == 1, result.output
    assert marker not in result.output
    (line,) = [line for line in result.output.splitlines() if "cpt_sheets.csv" in line]
    assert line.endswith(f"; row 0, column {place}")

    # With the values, the name read from the first row is printed.
    assert f"row 0, {marker}: " in _compare(before, after).output


def _chosen_folder(
    whole: Path, folder: Path, records: list[int], **keys: object
) -> Path:
    """Make, by hand, the results of an extraction of chosen records only.

    Each file of a chosen record is copied from the whole results, and each
    CSV file with an ``nzgd_id`` column keeps the rows of the chosen records.

    Returns
    -------
    Path
        The folder of results made.
    """
    results = folder / "results"
    for path in sorted(whole.rglob("*")):
        relative = path.relative_to(whole)
        if not path.is_file() or relative.parts[0] in (
            "statements",
            "record_index.csv.gz",
        ):
            continue
        record = path.name.split(".")[0]
        if record.isdigit():
            if int(record) in records:
                (results / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, results / relative)
        elif path.suffix == ".csv":
            table = pd.read_csv(path, dtype=str, keep_default_na=False)
            if "nzgd_id" in table.columns:
                (results / relative).parent.mkdir(parents=True, exist_ok=True)
                kept = table[table["nzgd_id"].isin([str(record) for record in records])]
                kept.to_csv(results / relative, index=False)
    chosen = {
        "records": records,
        "kinds": list(pipeline.EXTRACT_KINDS),
        "workspace": "a-made-up-workspace",
        "record_index_sha256": hashlib.sha256(
            (whole / "record_index.csv.gz").read_bytes()
        ).hexdigest(),
        "package_version": "0.0.0",
        "git_commit": "0" * 40,
        "started_at": "2026-12-10T00:00:00Z",
        "ended_at": "2026-12-10T00:00:01Z",
    }
    chosen.update(keys)
    (results / CHOSEN_RECORDS).write_text(json.dumps(chosen))
    return results


def test_a_chosen_records_folder_is_compared_for_its_records_only(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [1, 9])

    result = _compare(before, chosen.parent)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert (
        lines[2]
        == "B holds the chosen records 1, 9: only their files and their rows are compared"
    )
    assert lines[3] == (
        "left out: record_index.csv.gz, spt/records/complete, statements/cpt.json,"
        " statements/dilatometer.json, statements/index.json, statements/spt.json,"
        " statements/velocity.json, supplemental_values/supplemental_unread.csv"
    )
    assert not any(line.startswith("note:") for line in lines)
    # Records 1 and 9 have three traces, of which two of sheets that gave none.
    assert "cpt: 7 files in both: 7 equal, 0 differ; 0 only in A; 0 only in B" in lines
    assert lines[-1] == "Equal."

    # The other way round, and with a value of a chosen record changed.
    trace_path = chosen / "cpt_trace" / "1.parquet"
    trace = pd.read_parquet(trace_path)
    trace.iloc[0, trace.columns.get_loc("qc")] = 9876.5
    trace.to_parquet(trace_path, index=False)

    result = _compare(chosen, before)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert lines[2].startswith("A holds the chosen records 1, 9: ")
    assert "  records whose results differ: 1" in lines
    assert lines[-1].startswith(
        "Different: 1 file differs, 0 only in A, 0 only in B (of "
    )


def test_a_chosen_folder_from_another_record_index_has_a_note(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(
        before / "results", tmp_path / "chosen", [1], record_index_sha256="0" * 64
    )

    result = _compare(before, chosen)

    assert result.exit_code == 0, result.output
    assert (
        "note: the record index of A is not the one that the chosen records of B"
        " were extracted from (another SHA-256)"
    ) in result.output.splitlines()

    (before / "results" / "record_index.csv.gz").unlink()

    result = _compare(before, chosen)

    assert (
        "note: A holds no record index to check the chosen records of B against"
    ) in result.output.splitlines()


def test_a_chosen_folder_of_some_kinds_is_compared_for_those_kinds(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [3], kinds=["spt"])
    for kind in ("cpt_trace", "failed_cpt_trace", "supplemental_values", "velocity"):
        shutil.rmtree(chosen / kind, ignore_errors=True)
    (chosen / "cpt_sheets.csv").unlink()
    shutil.rmtree(chosen / "dilatometer")

    result = _compare(before, chosen)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[2] == (
        "B holds the chosen records 3 of the kinds spt: only their files and their"
        " rows are compared"
    )
    assert [line.split(":")[0] for line in lines[4:-1] if not line.startswith(" ")] == [
        "spt"
    ]


def test_two_folders_of_the_same_chosen_records_are_compared(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    one = _chosen_folder(before / "results", tmp_path / "one", [1, 9])
    other = _chosen_folder(
        before / "results", tmp_path / "other", [9, 1], record_index_sha256="0" * 64
    )

    result = _compare(one, other)

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[2].startswith("A and B hold the chosen records 1, 9: ")
    assert (
        "note: the chosen records of A and B were extracted from other record indexes"
        " (another SHA-256)"
    ) in lines


def test_a_chosen_folder_that_did_not_end_is_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [1], ended_at=None)

    result = _compare(before, chosen)

    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr == (
        f"Error: {chosen} holds chosen records whose extraction did not end\n"
    )


def test_two_folders_of_other_chosen_records_are_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    one = _chosen_folder(before / "results", tmp_path / "one", [1])
    other = _chosen_folder(before / "results", tmp_path / "other", [1, 9])

    result = _compare(one, other)

    assert result.exit_code == 2
    assert result.stderr == "Error: the two folders hold other chosen records\n"

    # The same records, extracted for other kinds: no file would be compared.
    one = _chosen_folder(before / "results", tmp_path / "spt", [1, 9], kinds=["spt"])
    other = _chosen_folder(before / "results", tmp_path / "cpt", [1, 9], kinds=["cpt"])

    result = _compare(one, other)

    assert result.exit_code == 2
    assert result.stderr == (
        "Error: the two folders hold chosen records of other kinds of extraction\n"
    )


@pytest.mark.parametrize(
    ("words", "why"),
    [
        ("not json", "cannot be read as a file of chosen records"),
        ('{"records": "1"}', "names no list of chosen records"),
        ('{"records": [1, true]}', "names no list of chosen records"),
        ('{"records": []}', "names no chosen record"),
        ('{"kinds": "spt"}', "names no list of kinds of extraction"),
        ('{"kinds": null}', "names no list of kinds of extraction"),
        ('{"kinds": []}', "names no kind of extraction"),
        (
            '{"kinds": ["cpt-traces"]}',
            (
                "names a kind of extraction that is not known: the kinds are cpt,"
                " spt, velocity, dilatometer"
            ),
        ),
    ],
)
def test_a_file_of_chosen_records_that_cannot_be_used_is_refused(
    tmp_path: Path, words: str, why: str
) -> None:
    for side in ("one", "other"):
        (tmp_path / side / "results" / "cpt_trace").mkdir(parents=True)
        (tmp_path / side / "results" / "cpt_trace" / "1.parquet").write_bytes(b"")
    path = tmp_path / "other" / "results" / CHOSEN_RECORDS
    if words.startswith("{"):
        chosen = {"records": [1], "kinds": ["cpt"], "ended_at": "2026-12-10T00:00:01Z"}
        chosen.update(json.loads(words))
        words = json.dumps(chosen)
    path.write_text(words)

    result = _compare(tmp_path / "one", tmp_path / "other")

    assert result.exit_code == 2
    assert result.stderr == f"Error: {path} {why}\n"


def test_a_comparison_of_nothing_is_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Equal. is said only of what was compared: some file, or some row."""
    for side in ("one", "other"):
        (tmp_path / side / "results" / "cpt_trace").mkdir(parents=True)

    result = _compare(tmp_path / "one", tmp_path / "other")

    assert result.exit_code == 2
    one, other = tmp_path / "one" / "results", tmp_path / "other" / "results"
    assert result.stderr == (
        f"Error: neither {one} nor {other} holds a file: there is nothing to compare\n"
    )

    # Record 3 has no results of the kind velocity, on either side.
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(
        before / "results", tmp_path / "chosen", [3], kinds=["velocity"]
    )

    result = _compare(before, chosen)

    assert result.exit_code == 2
    assert result.stderr == (
        "Error: neither A nor B holds a file or a row of the chosen records: there is"
        " nothing to compare\n"
    )


def test_the_same_folder_twice_is_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    link = tmp_path / "link"
    link.symlink_to(before, target_is_directory=True)

    for one, other in ((before, before), (before, before / "results"), (link, before)):
        result = _compare(one, other)

        assert result.exit_code == 2, result.output
        assert result.stderr == (
            f"Error: {one} and {other} are the same folder of results: compare a copy"
            " kept before a change with the results after it\n"
        )

    # An empty text is no folder: a shell variable that is not set gives one.
    for words, side in (([str(before), ""], "AFTER"), (["", str(before)], "BEFORE")):
        result = runner.invoke(app, ["compare", *words])

        assert result.exit_code == 2, result.output
        assert result.stderr == (
            f"Error: {side} is empty: give two folders (a shell variable that is not"
            " set is empty)\n"
        )


def test_every_name_an_extraction_writes_has_a_kind(
    practice_built: SimpleNamespace,
) -> None:
    names = sorted(path.name for path in practice_built.workspace.results_dir.iterdir())

    assert len(names) == len(KIND_OF)
    assert [name for name in names if name not in KIND_OF] == []


def _tree(folder: Path) -> dict[str, tuple[str, bytes, int]]:
    """Give each file and folder under a folder: its form, its bytes and its mtime."""
    found = {}
    for top, folders, files in os.walk(folder):
        for name in folders + files:
            path = Path(top) / name
            content = path.read_bytes() if path.is_file() else b""
            form = "file" if path.is_file() else "folder"
            relative = path.relative_to(folder).as_posix()
            found[relative] = (form, content, path.stat().st_mtime_ns)
    return found


def test_a_compared_database_or_folder_is_not_written(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    _changed_everywhere(before, after)
    index = after / "results" / "record_index.csv.gz"
    table = pd.read_csv(index, dtype=str, keep_default_na=False)
    table[table["nzgd_id"] != "5"].to_csv(index, index=False)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [1, 9])
    seen = _tree(tmp_path)

    for options in ([], ["--no-values"]):
        for one, other in ((before, after), (after, chosen), (chosen, before)):
            result = _compare(one, other, *options)
            assert result.exit_code in (0, 1), result.output

    assert _tree(tmp_path) == seen


def test_a_folder_and_a_file_cannot_be_compared(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    file = tmp_path / "a-file.txt"
    file.write_text("made up\n")

    result = _compare(before, file)

    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr == (
        f"Error: {file} is not a folder: give two folders of results, or two folders"
        " that hold results/\n"
    )

    # Two files cannot be compared either, yet.
    result = _compare(file, file)

    assert result.exit_code == 2
    assert result.stderr.startswith(f"Error: {file} is not a folder: ")


def test_a_folder_without_results_cannot_be_compared(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()

    result = _compare(before, empty)

    assert result.exit_code == 2
    assert result.stderr == (
        f"Error: {empty} is neither a folder of results nor a folder that holds"
        " results/\n"
    )

    result = _compare(tmp_path / "not-there", before)

    assert result.exit_code == 2
    assert result.stderr == f"Error: {tmp_path / 'not-there'} is not there\n"


def test_a_folder_or_a_file_of_the_results_that_cannot_be_read_is_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """What cannot be read is never Equal: exit 2, with one line that names it."""
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_trace" / "1.parquet"
    trace = pd.read_parquet(path)
    trace.iloc[0, trace.columns.get_loc("qc")] = 9876.5
    trace.to_parquet(path, index=False)
    traces_a = before / "results" / "cpt_trace"
    traces_b = after / "results" / "cpt_trace"
    try:
        traces_a.chmod(0)
        traces_b.chmod(0)
        both = _compare(before, after)
        traces_a.chmod(0o755)
        one = _compare(before, after)
        traces_b.chmod(0o755)
        path.chmod(0)
        file = _compare(before, after)
        path.chmod(0o644)
        (after / "results").chmod(0)
        results = _compare(before, after)
    finally:
        for folder in (after / "results", traces_a, traces_b):
            folder.chmod(0o755)
        path.chmod(0o644)

    for result, where in (
        (both, traces_a),
        (one, traces_b),
        (file, path),
        (results, after / "results"),
    ):
        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        assert result.stderr == f"Error: {where} cannot be read: Permission denied\n"


def test_a_link_to_a_folder_in_the_results_is_refused_and_a_link_to_a_file_is_followed(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    for side in (before, after):
        traces = side / "results" / "cpt_trace"
        traces.rename(side / "traces")
        traces.symlink_to(side / "traces", target_is_directory=True)

    result = _compare(before, after)

    assert result.exit_code == 2, result.output
    link = before / "results" / "cpt_trace"
    assert result.stderr == (
        f"Error: {link} is a link to a folder: gex extract writes none, so it is not"
        " compared\n"
    )

    # A link to a file is followed: what it leads to is compared.
    before, after = _copies(practice_built, tmp_path / "files")
    path = after / "results" / "cpt_trace" / "1.parquet"
    shutil.copy(path, tmp_path / "files" / "1.parquet")
    path.unlink()
    path.symlink_to(tmp_path / "files" / "1.parquet")

    result = _compare(before, after)

    assert result.exit_code == 0, result.output


def test_a_link_that_leads_nowhere_is_named(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    broken = after / "results" / "notes.txt"
    broken.symlink_to(tmp_path / "not-there")

    result = _compare(before, after)

    assert result.exit_code == 2, result.output
    assert result.stderr == (
        f"Error: {broken} is a link that leads to nothing (a broken link, or a loop"
        " of links)\n"
    )

    # A named pipe is neither a file nor a folder: reading it would wait for ever.
    broken.unlink()
    pipe = after / "results" / "notes.csv"
    os.mkfifo(pipe)

    result = _compare(before, after)

    assert result.exit_code == 2, result.output
    assert result.stderr == f"Error: {pipe} is neither a file nor a folder\n"

    # Given as a folder to compare: a broken link, and a loop of links.
    broken = tmp_path / "broken"
    broken.symlink_to(tmp_path / "not-there")
    loop = tmp_path / "loop"
    loop.symlink_to(tmp_path / "loop")
    for path in (broken, loop):
        result = _compare(before, path)

        assert result.exit_code == 2, result.output
        assert result.stderr == (
            f"Error: {path} is a link that leads to nothing (a broken link, or a"
            " loop of links)\n"
        )


def test_other_columns_rows_and_types_of_a_table_are_said(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_trace" / "1.parquet"
    trace = pd.read_parquet(path)
    rows = len(trace)
    columns = list(trace.columns)
    trace = trace.iloc[:-1].copy()
    trace["made_up"] = 1.0
    trace = trace[[columns[1], columns[0], *columns[2:], "made_up"]]
    trace = trace.drop(columns=["u"])
    trace["qc"] = trace["qc"].astype(str)
    trace.to_parquet(path, index=False)
    # The same values, but not the same bytes.
    other = after / "results" / "cpt_trace" / "2.parquet"
    pd.read_parquet(other).to_parquet(other, index=True, compression="gzip")

    with_values = _compare(before, after)
    result = _compare(before, after, "--no-values")

    (line,) = [
        line
        for line in with_values.output.splitlines()
        if line.startswith("  cpt_trace/1.parquet: ")
    ]
    assert line.startswith(
        f"  cpt_trace/1.parquet: {rows} rows in A, {rows - 1} in B; columns only in A: u;"
        f" columns only in B: made_up; the columns stand in another order;"
        f" type of qc: float64 -> object; row 0, qc: "
    )
    lines = result.output.splitlines()
    (line,) = [line for line in lines if line.startswith("  cpt_trace/1.parquet: ")]
    assert line.startswith(
        f"  cpt_trace/1.parquet: {rows} rows in A, {rows - 1} in B; 1 column only in A;"
        f" 1 column only in B; the columns stand in another order;"
        f" type of qc: float64 -> object; row 0, qc; "
    )
    (line,) = [line for line in lines if line.startswith("  cpt_trace/2.parquet: ")]
    assert line.startswith("  cpt_trace/2.parquet: ")
    assert " rows in A, " in line
    assert "; the values are the same; bytes differ (" in line


def test_a_file_that_cannot_be_read_as_its_form_is_compared_by_its_bytes(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    results = after / "results"
    (results / "cpt_trace" / "1.parquet").write_bytes(b"not parquet")
    (results / "statements" / "spt.json").write_text("{not json")
    (results / "spt" / "records" / "pdf" / "4.json").write_text(
        json.dumps(
            json.loads((results / "spt" / "records" / "pdf" / "4.json").read_text())
        )
        + "\n\n"
    )
    (results / "spt" / "pdf_pages.csv").write_bytes(b"")
    (results / "notes.txt").write_text("made up\n")
    (before / "results" / "notes.txt").write_text("made up too\n")

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    size = (before / "results" / "cpt_trace" / "1.parquet").stat().st_size
    assert f"  cpt_trace/1.parquet: bytes differ ({size} in A, 11 in B)" in lines
    assert any(
        line.startswith("  statements/spt.json: bytes differ (") for line in lines
    )
    assert any(
        line.startswith(
            "  spt/records/pdf/4.json: the values are the same; bytes differ"
        )
        for line in lines
    )
    assert any(line.startswith("  spt/pdf_pages.csv: bytes differ (") for line in lines)
    assert (
        "other: 1 file in both: 0 equal, 1 differs; 0 only in A; 0 only in B" in lines
    )
    assert "  notes.txt: bytes differ (12 in A, 8 in B)" in lines


def test_a_gzip_file_that_is_not_whole_cannot_be_compared(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "record_index.csv.gz"
    path.write_bytes(path.read_bytes()[:-20])

    result = _compare(before, after)

    assert result.exit_code == 2
    assert result.stderr == f"Error: {path} is not a whole gzip file\n"

    # The words of the error never hold what the file holds, here its first bytes.
    path.write_bytes(b"Ottoline Quibble")

    result = _compare(before, after, "--no-values")

    assert result.exit_code == 2
    assert result.stderr == f"Error: {path} is not a whole gzip file\n"


def test_a_parquet_file_broken_inside_differs_by_its_bytes(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _copies(practice_built, tmp_path)
    path = after / "results" / "cpt_trace" / "1.parquet"
    content = bytearray(path.read_bytes())
    content[10] ^= 0xFF  # a byte of the header of the first page
    path.write_bytes(bytes(content))

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    size = len(content)
    assert f"  cpt_trace/1.parquet: bytes differ ({size} in A, {size} in B)" in (
        result.output.splitlines()
    )
