"""``gex compare``: two folders of results, or two databases, and what differs.

The folders are copies of the results of the practice workspace, built once
for the session (``tests/conftest.py::practice_built``). The databases are
those of two builds of the same results (``two_builds``). A test changes its
own copy, never the practice workspace.
"""

import contextlib
import csv
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner, Result

from geotech_extract import compare_outputs, pipeline, sql
from geotech_extract.cli import app
from geotech_extract.compare_outputs import (
    BATCH,
    KIND_OF,
    KINDS_IN_ORDER,
    LEFT_OUT_OF_STATEMENTS,
    SHOWN,
    SHOWN_OF_SEVERAL_COLUMNS,
    VALUES_SHOWN,
    CompareError,
)
from geotech_extract.result_files import CHOSEN_RECORDS
from tests.permissions import needs_permissions, read_only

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
    assert SHOWN_OF_SEVERAL_COLUMNS == 5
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
    assert compare_outputs.BUILD_COLUMNS == {
        "build_info": ("build_id", "package_version", "git_commit", "built_at"),
        "curation_run": ("started_at", "finished_at", "package_version", "git_commit"),
        "vs30_run": (
            "made_at",
            "package_version",
            "git_commit",
            "curated_build_id",
            "curation_started_at",
            "site_context_build_id",
        ),
        "id_registry": ("first_build_id", "last_build_id"),
    }
    assert compare_outputs.CATALOG_OF_A_BUILD == "curated.db build "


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
        "left out (not one record's, or counted over all records of a run):"
        " record_index.csv.gz, spt/records/complete, statements/cpt.json,"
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
        "B holds the chosen records 3 of the kind spt: only their files and their"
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


def test_two_folders_of_the_same_chosen_records_compare_the_report_of_unread_cells(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """It counts over all the records of a run, so it is compared only there."""
    before, _ = _copies(practice_built, tmp_path)
    one = _chosen_folder(before / "results", tmp_path / "one", [1, 9])
    other = _chosen_folder(before / "results", tmp_path / "other", [1, 9])
    name = "supplemental_values/supplemental_unread.csv"
    for side in (one, other):
        (side / name).parent.mkdir(parents=True, exist_ok=True)
        (side / name).write_text("word,count,examples\nlevel,1,9:a\n")

    result = _compare(one, other)

    assert result.exit_code == 0, result.output
    assert not any(line.startswith("left out") for line in result.output.splitlines())
    assert result.output.splitlines()[-1] == "Equal."

    (other / name).write_text("word,count,examples\nlevel,2,9:a\n")

    result = _compare(one, other, "--no-values")

    assert result.exit_code == 1, result.output
    assert any(line.startswith(f"  {name}: ") for line in result.output.splitlines())

    # Beside the results of a workspace, it is left out.
    result = _compare(before, other)

    assert result.exit_code == 0, result.output
    assert name in result.output.splitlines()[3]


def test_a_row_of_a_chosen_folder_compared_whose_id_is_not_a_whole_number_is_none_of_its(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    """Only the rows whose id, as text, is a chosen id: never the whole file."""
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [9])
    sheets = before / "results" / "cpt_sheets.csv"
    table = pd.read_csv(sheets, dtype=str, keep_default_na=False)
    others = table.index[table["nzgd_id"] != "9"]
    assert len(others) >= 2
    table.loc[others[0], "nzgd_id"] = ""
    table.loc[others[1], "nzgd_id"] = "a record"
    table.to_csv(sheets, index=False)

    result = _compare(before, chosen)

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "Equal."

    # A chosen record's row that differs is still seen, and no other row.
    table = pd.read_csv(chosen / "cpt_sheets.csv", dtype=str, keep_default_na=False)
    table.loc[0, "outcome"] = "a changed outcome"
    table.to_csv(chosen / "cpt_sheets.csv", index=False)

    result = _compare(before, chosen)

    assert result.exit_code == 1, result.output
    (line,) = [line for line in result.output.splitlines() if "cpt_sheets.csv:" in line]
    assert "record 9, row 0" in line
    assert "a record" not in result.output


def test_a_chosen_folder_that_did_not_end_is_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [1], ended_at=None)

    result = _compare(before, chosen)

    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr == (
        f"Error: {chosen} holds chosen records whose extraction did not end: run the"
        " same `gex extract --record ... --to ...` again\n"
    )


def test_two_folders_of_other_chosen_records_are_refused(
    practice_built: SimpleNamespace, tmp_path: Path
) -> None:
    before, _ = _copies(practice_built, tmp_path)
    one = _chosen_folder(before / "results", tmp_path / "one", [1])
    other = _chosen_folder(before / "results", tmp_path / "other", [1, 9])

    result = _compare(one, other)

    assert result.exit_code == 2
    assert result.stderr == (
        "Error: A holds the chosen records 1 and B the chosen records 1, 9: compare"
        " two folders of the same chosen records, or one with the results of a"
        " workspace\n"
    )

    # The same records, extracted for other kinds: no file would be compared.
    one = _chosen_folder(before / "results", tmp_path / "spt", [1, 9], kinds=["spt"])
    other = _chosen_folder(before / "results", tmp_path / "cpt", [1, 9], kinds=["cpt"])

    result = _compare(one, other)

    assert result.exit_code == 2
    assert result.stderr == (
        "Error: A holds chosen records of the kind spt and B of the kind cpt: compare"
        " two folders extracted with the same --only\n"
    )

    one = _chosen_folder(
        before / "results", tmp_path / "two", [1, 9], kinds=["cpt", "spt"]
    )

    result = _compare(one, other)

    assert result.stderr == (
        "Error: A holds chosen records of the kinds cpt, spt and B of the kind cpt:"
        " compare two folders extracted with the same --only\n"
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
        "Error: the chosen records 3 have no results of the kind velocity in A or B:"
        " there is nothing to compare\n"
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
            f"Error: {side} is empty: give two folders or two databases (a shell"
            " variable that is not set is empty)\n"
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
    practice_built: SimpleNamespace, two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """Nothing is written beside a database: no -wal, -shm or -journal file."""
    before, after = _copies(practice_built, tmp_path)
    _changed_everywhere(before, after)
    index = after / "results" / "record_index.csv.gz"
    table = pd.read_csv(index, dtype=str, keep_default_na=False)
    table[table["nzgd_id"] != "5"].to_csv(index, index=False)
    chosen = _chosen_folder(before / "results", tmp_path / "chosen", [1, 9])
    pairs = [(before, after), (after, chosen), (chosen, before)]
    for name in DATABASES:
        database_a, database_b = _databases(two_builds, tmp_path / "databases", name)
        _change(database_b, "UPDATE build_info SET settings = settings || ' '")
        pairs.append((database_a, database_b))
    seen = _tree(tmp_path)

    for options in ([], ["--no-values"]):
        for one, other in pairs:
            result = _compare(one, other, *options)
            assert result.exit_code in (0, 1), result.output
            if one.suffix == ".db":
                assert result.exit_code == 1, result.output
    for one, other in pairs[3:5]:  # as_extracted.db and curated.db
        result = _compare(one, other, "--ids-only")
        assert result.exit_code == 0, result.output

    assert _tree(tmp_path) == seen


def test_a_database_and_a_folder_cannot_be_compared(
    practice_built: SimpleNamespace, two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """What cannot be compared ends with exit 2 and one line: never a verdict."""
    before, _ = _copies(practice_built, tmp_path)
    database, other = _databases(two_builds, tmp_path, "curated.db")
    text = tmp_path / "a-file.txt"
    text.write_text("made up\n")
    link = tmp_path / "link.db"
    link.symlink_to(database)
    empty_a = _made_up_database(tmp_path / "empty-a.db", [])
    empty_b = _made_up_database(tmp_path / "empty-b.db", [])
    beside = tmp_path / "beside" / "curated.db"
    beside.parent.mkdir()
    shutil.copyfile(database, beside)
    (tmp_path / "beside" / "curated.db-wal").write_bytes(b"made up")
    journal = tmp_path / "journal" / "curated.db"
    journal.parent.mkdir()
    shutil.copyfile(database, journal)
    (tmp_path / "journal" / "curated.db-journal").write_bytes(b"made up")
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"SQLite format 3\x00" + b"\xff" * 4080)
    give = "give two folders of results, or two databases"
    refused = [
        (before, database, f"{before} is a folder and {database} is a file: {give}"),
        (database, before, f"{database} is a file and {before} is a folder: {give}"),
        (before, text, f"{before} is a folder and {text} is a file: {give}"),
        (text, database, f"{text} is not a SQLite database: {give}"),
        (
            database,
            broken,
            f"{broken} is damaged: its header gives no page size SQLite knows",
        ),
        (database, text, f"{text} is not a SQLite database: {give}"),
        (
            database,
            database,
            (
                f"{database} and {database} are the same database: compare a copy kept"
                " before a change, or the last build, with the database after it"
            ),
        ),
        (
            link,
            database,
            (
                f"{link} and {database} are the same database: compare a copy kept"
                " before a change, or the last build, with the database after it"
            ),
        ),
        (
            empty_a,
            empty_b,
            (
                f"neither {empty_a} nor {empty_b} holds a table: there is nothing to"
                " compare"
            ),
        ),
        (
            beside,
            other,
            (
                f"{beside} cannot be read without writing: {beside}-wal beside it holds"
                " changes of a command that writes the database now or was cut off;"
                " wait for that command to end, or, if none runs, ask the owner of the"
                " database to open it once"
            ),
        ),
        (
            other,
            journal,
            (
                f"{journal} cannot be read without writing: {journal}-journal beside it"
                " holds changes of a command that writes the database now or was cut"
                " off; wait for that command to end, or, if none runs, ask the owner of"
                " the database to open it once"
            ),
        ),
    ]

    for one, two, words in refused:
        for options in ([], ["--no-values"], ["--ids-only"]):
            if options == ["--ids-only"] and one == empty_a:
                words = (
                    f"{empty_a} holds no table id_registry: --ids-only compares the ids"
                    " of two builds, such as the as_extracted.db of each"
                )
            result = _compare(one, two, *options)

            assert result.exit_code == 2, (one, two, options, result.output)
            assert result.stdout == ""
            assert result.stderr == f"Error: {words}\n"

    # --ids-only compares two databases, not two folders.
    result = _compare(before, practice_built.workspace.root, "--ids-only")

    assert result.exit_code == 2
    assert result.stderr == (
        "Error: --ids-only compares the ids of two databases: give two databases,"
        " such as the as_extracted.db of each build\n"
    )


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


# Two databases ---------------------------------------------------------------

DATABASES = ("as_extracted.db", "curated.db", "site_context.db", "vs30_estimates.db")
"""The databases of a build that ``two_builds`` holds, those of gex vs30 among them."""

TABLES = {
    "as_extracted.db": 26,
    "curated.db": 26,
    "site_context.db": 6,
    "vs30_estimates.db": 7,
}
"""The number of tables of each database of a build."""

NOT_COMPARED = "columns not compared (they change in every build):"
"""The words that begin the line of the columns left out."""

LEFT_OUT = {
    "as_extracted.db": "build_info build_id, package_version, git_commit, built_at;"
    " curation_run started_at, finished_at, package_version, git_commit;"
    " id_registry first_build_id, last_build_id",
    "curated.db": "build_info build_id, package_version, git_commit, built_at;"
    " curation_run started_at, finished_at, package_version, git_commit;"
    " id_registry first_build_id, last_build_id",
    "site_context.db": "build_info build_id, package_version, git_commit, built_at",
    "vs30_estimates.db": "build_info build_id, package_version, git_commit,"
    " built_at, catalog; vs30_run made_at, package_version, git_commit,"
    " curated_build_id, curation_started_at, site_context_build_id",
}
"""What the line ``columns not compared (they change in every build):`` of each
database says after its colon."""

RULE_OF_THE_RECIPES = (
    "SELECT count(*), count(n.id) FROM last.id_registry AS l"
    " LEFT JOIN id_registry AS n ON n.kind = l.kind AND n.id = l.id"
    " AND n.source = l.source AND n.source_record_id = l.source_record_id"
    " AND n.source_created_at IS l.source_created_at"
    " AND n.first_build_id = l.first_build_id"
)
"""The query of the script kept_ids.py, which the run recipe (its check of the
ids) and A workspace of your own (its step 6) showed before gex compare
--ids-only took its place: the ids of the last build, and how many of them the
new build keeps."""


@pytest.fixture(scope="module")
def two_builds(
    practice_built: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    """Two builds of the same results, each in a copy of the practice workspace.

    The first is the practice build. In the second copy, gex build-db and gex
    curate ran again, with the copy of the practice build's registry of ids.
    gex vs30 ran in both. Nothing may write to them: copy a database first
    (``_databases``, ``_two_copies``).

    Returns
    -------
    SimpleNamespace
        ``first`` and ``second``: the folder of the databases of each build.
    """
    folder = tmp_path_factory.mktemp("two-builds")
    first = folder / "first"
    second = folder / "second"
    shutil.copytree(practice_built.workspace.root, first)
    shutil.copytree(practice_built.workspace.root, second)
    for command, workspace in (
        ("build-db", second),
        ("curate", second),
        ("vs30", first),
        ("vs30", second),
    ):
        result = runner.invoke(app, [command, str(workspace)])
        assert result.exit_code == 0, result.output
    return SimpleNamespace(first=first / "databases", second=second / "databases")


def _databases(
    two_builds: SimpleNamespace, folder: Path, name: str
) -> tuple[Path, Path]:
    """Copy one database of each build: A, of the first build, and B, of the second."""
    before = folder / "before" / name
    after = folder / "after" / name
    for build, path in ((two_builds.first, before), (two_builds.second, after)):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(build / name, path)
    return before, after


def _two_copies(database: Path, folder: Path) -> tuple[Path, Path]:
    """Copy one database twice: A and B, the same until a test changes one."""
    before = folder / "before" / database.name
    after = folder / "after" / database.name
    for path in (before, after):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(database, path)
    return before, after


def _change(database: Path, *statements: str) -> None:
    """Change a copy of a database, so that it differs."""
    connection = sqlite3.connect(database)
    try:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()


def _made_up_database(path: Path, statements: list[str]) -> Path:
    """Make a database of made-up tables; with no statement, one with no table."""
    _change(path, "CREATE TABLE gone (x)", "DROP TABLE gone", *statements)
    return path


def _values(database: Path, query: str) -> list:
    """The values of the first column of a query, on a database opened read-only."""
    uri = f"file:{database}?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        return [row[0] for row in connection.execute(query)]


def _columns(database: Path) -> dict[str, list[str]]:
    """The columns of each table of a database."""
    found = {}
    for table in _values(
        database, "SELECT name FROM sqlite_master WHERE type = 'table'"
    ):
        found[table] = _values(
            database, f'SELECT name FROM pragma_table_info("{table}")'
        )
    return found


@pytest.mark.parametrize("name", DATABASES)
def test_two_builds_are_equal_but_for_the_build_rows(
    name: str, two_builds: SimpleNamespace
) -> None:
    before = two_builds.first / name
    after = two_builds.second / name
    # Each build has an id of its own.
    build_info = "SELECT build_id FROM build_info"
    assert _values(before, build_info) != _values(after, build_info)

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    ids = []
    if name in ("as_extracted.db", "curated.db"):
        ids = ["ids of A that B does not keep: 0 of 18"]
    assert result.output.splitlines() == [
        f"A (before): {before}",
        f"B (after): {after}",
        "schema: equal",
        f"tables: {TABLES[name]} in both; only in A: none; only in B: none",
        f"{NOT_COMPARED} {LEFT_OUT[name]}",
        *ids,
        "Equal.",
    ]


def test_the_build_columns_are_columns_of_the_databases_of_a_build(
    two_builds: SimpleNamespace,
) -> None:
    """A table or a column of BUILD_COLUMNS that the package renames fails this test."""
    found = set()
    for name in DATABASES:
        for table, columns in _columns(two_builds.first / name).items():
            found |= {(table, column) for column in columns}

    named = {
        (table, column)
        for table, columns in compare_outputs.BUILD_COLUMNS.items()
        for column in columns
    }
    assert sorted(named - found) == []
    assert ("build_info", "catalog") in found
    # The catalog of the Vs30 estimates names the build of curated.db that
    # they were made from.
    (catalog,) = _values(
        two_builds.first / "vs30_estimates.db", "SELECT catalog FROM build_info"
    )
    (build_id,) = _values(
        two_builds.first / "curated.db", "SELECT build_id FROM build_info"
    )
    assert catalog == f"{compare_outputs.CATALOG_OF_A_BUILD}{build_id}"


def _middle(result: Result) -> list[str]:
    """The lines of a comparison of two databases, but the first two and the last three."""
    return result.output.splitlines()[2:-3]


def test_a_changed_value_is_named_by_its_key_and_column(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    _change(
        after,
        "UPDATE cpt_reading SET qc_mpa = qc_mpa + 1 WHERE reading_number IN (3, 7)",
        "UPDATE cpt_reading SET fs_mpa = fs_mpa + 1 WHERE reading_number = 7",
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines() == [
        f"A (before): {before}",
        f"B (after): {after}",
        "schema: equal",
        "tables: 26 in both; only in A: none; only in B: none",
        (
            "  cpt_reading: 40 rows in A, 40 in B; rows paired by their key (cpt_id,"
            " reading_number): 0 only in A, 0 only in B, 2 changed; keys changed:"
            " (20000001, 3), (20000001, 7); columns changed: qc_mpa (in 2 rows),"
            " fs_mpa (in 1 row)"
        ),
        f"{NOT_COMPARED} {LEFT_OUT['curated.db']}",
        "ids of A that B does not keep: 0 of 18",
        "Different: 1 table of 26 differs.",
    ]


def test_a_row_added_and_a_row_gone_are_counted(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    _change(
        after,
        "DELETE FROM velocity_reading"
        " WHERE velocity_profile_id = 40000003 AND reading_number = 2",
        "INSERT INTO velocity_reading SELECT velocity_profile_id, 9, top_depth_m,"
        " bottom_depth_m, depth_m, velocity_m_per_s, lower_bound_m_per_s,"
        " upper_bound_m_per_s FROM velocity_reading"
        " WHERE velocity_profile_id = 40000004 AND reading_number = 1",
        "DELETE FROM record WHERE record_id = 10000007",
        "DELETE FROM cpt_reading",
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    shown = ", ".join(
        f"(20000001, {number})" for number in range(1, SHOWN_OF_SEVERAL_COLUMNS + 1)
    )
    assert _middle(result) == [
        "schema: equal",
        "tables: 26 in both; only in A: none; only in B: none",
        (
            "  cpt_reading: 40 rows in A, 0 in B; rows paired by their key (cpt_id,"
            " reading_number): 40 only in A, 0 only in B, 0 changed; keys only in A:"
            f" {shown} and 35 more"
        ),
        (
            "  record: 7 rows in A, 6 in B; rows paired by their key (record_id): 1 only"
            " in A, 0 only in B, 0 changed; keys only in A: 10000007"
        ),
        (
            "  velocity_reading: 12 rows in A, 12 in B; rows paired by their key"
            " (velocity_profile_id, reading_number): 1 only in A, 1 only in B, 0"
            " changed; keys only in A: (40000003, 2); keys only in B: (40000004, 9)"
        ),
    ]
    assert result.output.splitlines()[-1] == "Different: 3 tables of 26 differ."


def test_a_schema_change_is_named(two_builds: SimpleNamespace, tmp_path: Path) -> None:
    """By the names of what differs, never by the text of its SQL."""
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    _change(
        after,
        "ALTER TABLE cpt ADD COLUMN made_up REAL",
        "CREATE INDEX made_up_by_quantity ON finding (quantity)",
        "CREATE TABLE made_up (made_up_id INTEGER PRIMARY KEY)",
        "DROP TABLE emptied_channel",
        "DROP INDEX finding_by_record_id",
        "CREATE INDEX finding_by_record_id ON finding (record_id, quantity)",
        "PRAGMA user_version = 7",
    )

    for options in ([], ["--no-values"]):
        result = _compare(before, after, *options)

        assert result.exit_code == 1, result.output
        assert result.output.splitlines()[2:10] == [
            "schema: differs",
            "  only in A: table emptied_channel",
            "  only in B: index made_up_by_quantity, table made_up",
            "  index finding_by_record_id: defined otherwise",
            "  table cpt: columns only in B: made_up",
            "  user_version: 0 in A, 7 in B",
            "tables: 25 in both; only in A: emptied_channel; only in B: made_up",
            (
                "  cpt: 1 row in A, 1 in B; columns only in B: made_up; rows paired by"
                " their key (cpt_id): 0 only in A, 0 only in B, 0 changed"
            ),
        ]
        assert result.output.splitlines()[-1] == (
            "Different: 3 tables of 27 differ; the schema differs."
        )
        assert "CREATE" not in result.output


def test_no_values_names_no_text_key(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """A key that holds text can be a value of a source file; a whole number is an id."""
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    _change(
        after,
        "UPDATE id_registry SET reading_key = 'Zebedee_Brown'"
        " WHERE kind = 'cpt' AND id = 20000001",
        "INSERT INTO vocabulary"
        " VALUES ('record', 'investigation_name', 'Ottoline Quibble', 'made up')",
        "UPDATE record SET investigation_name = 'Ōtiletta' WHERE record_id = 10000001",
    )

    with_values = _compare(before, after)
    result = _compare(before, after, "--no-values")

    assert with_values.exit_code == result.exit_code == 1
    assert _middle(with_values) == [
        "schema: equal",
        "tables: 26 in both; only in A: none; only in B: none",
        (
            "  id_registry: 18 rows in A, 18 in B; rows paired by their key (kind, id): 0"
            " only in A, 0 only in B, 1 changed; keys changed: ('cpt', 20000001); columns"
            " changed: reading_key (in 1 row)"
        ),
        (
            "  record: 7 rows in A, 7 in B; rows paired by their key (record_id): 0 only"
            " in A, 0 only in B, 1 changed; keys changed: 10000001; columns changed:"
            " investigation_name (in 1 row)"
        ),
        (
            "  vocabulary: 130 rows in A, 131 in B; rows paired by their key"
            " (table_name, column_name, word): 0 only in A, 1 only in B, 0 changed; keys"
            " only in B: ('record', 'investigation_name', 'Ottoline Quibble')"
        ),
    ]
    assert _middle(result) == [
        "schema: equal",
        "tables: 26 in both; only in A: none; only in B: none",
        (
            "  id_registry: 18 rows in A, 18 in B; rows paired by their key (kind, id): 0"
            " only in A, 0 only in B, 1 changed; the keys are not all whole numbers, and"
            " are not shown; columns changed: reading_key (in 1 row)"
        ),
        (
            "  record: 7 rows in A, 7 in B; rows paired by their key (record_id): 0 only"
            " in A, 0 only in B, 1 changed; keys changed: 10000001; columns changed:"
            " investigation_name (in 1 row)"
        ),
        (
            "  vocabulary: 130 rows in A, 131 in B; rows paired by their key"
            " (table_name, column_name, word): 0 only in A, 1 only in B, 0 changed; the"
            " keys are not all whole numbers, and are not shown"
        ),
    ]
    for made_up in ("Zebedee_Brown", "Ottoline", "Ōtiletta"):
        assert made_up not in result.output
    # The value of a cell is never printed, with or without --no-values.
    assert "Zebedee_Brown" not in with_values.output
    assert "Ōtiletta" not in with_values.output


@pytest.mark.parametrize(
    ("kind", "key_a", "key_b"),
    [
        ("REAL", "1.5", "2.5"),
        ("BLOB", "x'01'", "x'02'"),
        ("", "1.5", "NULL"),
    ],
)
def test_no_values_names_no_key_but_whole_numbers(
    kind: str, key_a: str, key_b: str, tmp_path: Path
) -> None:
    """A decimal, bytes or NULL in a key are not ids either: no value is shown."""
    table = f"CREATE TABLE t (k {kind}, v INTEGER, PRIMARY KEY (k))"
    before = _made_up_database(
        tmp_path / "a.db", [table, f"INSERT INTO t VALUES ({key_a}, 1)"]
    )
    after = _made_up_database(
        tmp_path / "b.db", [table, f"INSERT INTO t VALUES ({key_b}, 1)"]
    )

    result = _compare(before, after, "--no-values")

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[4] == (
        "  t: 1 row in A, 1 in B; rows paired by their key (k): 1 only in A, 1 only in"
        " B, 0 changed; the keys are not all whole numbers, and are not shown"
    )


def test_a_table_whose_rows_stand_in_another_order_is_said(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _two_copies(two_builds.first / "site_context.db", tmp_path)
    _change(
        after,
        "CREATE TEMP TABLE kept AS SELECT * FROM model",
        "DELETE FROM model",
        "INSERT INTO model SELECT * FROM kept ORDER BY model DESC",
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    # site_context.db holds no ids: its last two lines are those of the build
    # rows and the verdict.
    assert result.output.splitlines()[2:-2] == [
        "schema: equal",
        "tables: 6 in both; only in A: none; only in B: none",
        (
            "  model: 5 rows in A, 5 in B; rows paired by their key (model): 0 only in A,"
            " 0 only in B, 0 changed; the same rows, in another order"
        ),
    ]
    assert result.output.splitlines()[-1] == "Different: 1 table of 6 differs."


def test_keys_are_compared_as_sqlite_orders_them(tmp_path: Path) -> None:
    """Text by its bytes, so upper case before lower case; whole numbers as numbers."""
    tables = [
        "CREATE TABLE word (word TEXT PRIMARY KEY, value INTEGER) WITHOUT ROWID",
        "CREATE TABLE number (number INTEGER PRIMARY KEY, value INTEGER)",
    ]
    rows_a = [
        (
            "INSERT INTO word VALUES ('Zeta', 1), ('alpha', 2), ('beta', 3),"
            " ('éclair', 4), ('Ōtaki', 5)"
        ),
        "INSERT INTO number VALUES (2, 1), (9, 2), (10, 3), (100, 4)",
    ]
    rows_b = [
        (
            "INSERT INTO word VALUES ('Zeta', 1), ('alpha', 2), ('Beta', 3),"
            " ('éclair', 4), ('Ōtaki', 6)"
        ),
        "INSERT INTO number VALUES (2, 1), (9, 2), (11, 3), (100, 5)",
    ]
    before = _made_up_database(tmp_path / "a.db", tables + rows_a)
    after = _made_up_database(tmp_path / "b.db", tables + rows_b)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[2:6] == [
        "schema: equal",
        "tables: 2 in both; only in A: none; only in B: none",
        (
            "  number: 4 rows in A, 4 in B; rows paired by their key (number): 1 only in"
            " A, 1 only in B, 1 changed; keys only in A: 10; keys only in B: 11; keys"
            " changed: 100; columns changed: value (in 1 row)"
        ),
        (
            "  word: 5 rows in A, 5 in B; rows paired by their key (word): 1 only in A, 1"
            " only in B, 1 changed; keys only in A: 'beta'; keys only in B: 'Beta'; keys"
            " changed: 'Ōtaki'; columns changed: value (in 1 row)"
        ),
    ]
    assert result.output.splitlines()[6:] == [
        f"{NOT_COMPARED} none",
        "Different: 2 tables of 2 differ.",
    ]


def test_a_table_without_a_key_is_compared_by_the_place_of_its_rows(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    table = "CREATE TABLE note (place INTEGER, words TEXT)"
    before = _made_up_database(
        tmp_path / "a.db",
        [table, "INSERT INTO note VALUES (1, 'a'), (2, 'b'), (3, 'c')"],
    )
    after = _made_up_database(
        tmp_path / "b.db",
        [table, "INSERT INTO note VALUES (1, 'a'), (2, 'B'), (3, 'c'), (4, 'd')"],
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[4] == (
        "  note: 3 rows in A, 4 in B; rows paired in their stored order (it has no"
        " primary key): 0 only in A, 1 only in B, 1 changed; the first row that"
        " differs is row 2; columns changed: words (in 1 row)"
    )

    # The key of build_info is a build's id, which is left out.
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path / "curated")
    _change(after, "UPDATE build_info SET settings = settings || ' '")

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert _middle(result)[2:] == [
        (
            "  build_info: 1 row in A, 1 in B; rows paired in their stored order (its"
            " key build_id is left out): 0 only in A, 0 only in B, 1 changed; the first"
            " row that differs is row 1; columns changed: settings (in 1 row)"
        )
    ]


def test_a_table_that_cannot_be_read_is_refused(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """What cannot be read is never Equal: exit 2, and one line that names it."""
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    (page,) = _values(
        after, "SELECT rootpage FROM sqlite_master WHERE name = 'finding'"
    )
    (size,) = _values(after, "PRAGMA page_size")
    content = bytearray(after.read_bytes())
    content[(page - 1) * size : page * size] = b"\xff" * size
    after.write_bytes(bytes(content))

    for options in ([], ["--no-values"]):
        result = _compare(before, after, *options)

        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        assert result.stderr == (
            f"Error: the table finding of {after} cannot be read: the file is damaged"
            " (SQLITE_CORRUPT)\n"
        )


def _cut(database: Path, length: int) -> None:
    """Cut a database short: keep its first bytes, up to a length."""
    database.write_bytes(database.read_bytes()[:length])


def _header_number(database: Path, offset: int, size: int, number: int) -> None:
    """Write a number into the header of a database, big-endian, as SQLite writes it."""
    content = bytearray(database.read_bytes())
    content[offset : offset + size] = number.to_bytes(size, "big")
    database.write_bytes(bytes(content))


def _length(database: Path) -> int:
    return database.stat().st_size


@pytest.mark.parametrize("name", ["as_extracted.db", "curated.db"])
def test_a_database_cut_short_is_refused(
    name: str, two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """SQLite reads a last page cut short as if zeros followed: such a file is refused.

    Its header says how many pages it has, and how large each is; a file
    shorter than that is refused before it is read, by the full comparison
    and by --ids-only.
    """
    before, after = _two_copies(two_builds.first / name, tmp_path)
    (size,) = _values(after, "PRAGMA page_size")
    (pages,) = _values(after, "PRAGMA page_count")
    whole = _length(after)
    assert whole == size * pages
    for cut in (1, 2, 100, size):
        _cut(after, whole - cut)
        said = (
            f"Error: {after} is cut short: its header says that it holds {pages} pages"
            f" of {size} bytes, {whole} bytes, but it has {whole - cut} bytes\n"
        )
        for options in ([], ["--no-values"], ["--ids-only"]):
            result = _compare(before, after, *options)

            assert result.exit_code == 2, result.output
            assert result.stdout == ""
            assert result.stderr == said
        shutil.copyfile(before, after)


def test_a_journal_beside_a_database_cut_short_is_said_before_the_cut(
    tmp_path: Path,
) -> None:
    """A database that a command writes now can look cut short: the journal is said.

    While a command writes a database in the mode of a rollback journal, its
    header can already name pages that are not yet written. Such a state
    could not be made on made-up data at will: a writer cut off before its
    commit leaves the header as it was, and a file longer than its pages.
    So both faults are made by hand, and the words must be those of the
    journal, which tell the person to wait.
    """
    statements = [
        "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)",
        (
            "WITH RECURSIVE n(k) AS (SELECT 1 UNION ALL SELECT k + 1 FROM n"
            " WHERE k < 100) INSERT INTO t SELECT k, printf('%.500c', 'x') FROM n"
        ),
    ]
    before = _made_up_database(tmp_path / "a.db", statements)
    after = _made_up_database(tmp_path / "b.db", statements)
    (size,) = _values(after, "PRAGMA page_size")
    _cut(after, _length(after) - size)
    Path(f"{after}-journal").write_bytes(b"made up")

    for options in ([], ["--no-values"], ["--ids-only"]):
        result = _compare(before, after, *options)

        assert result.exit_code == 2, result.output
        assert result.stderr == (
            f"Error: {after} cannot be read without writing: {after}-journal beside it"
            " holds changes of a command that writes the database now or was cut"
            " off; wait for that command to end, or, if none runs, ask the owner of"
            " the database to open it once\n"
        )


def test_a_header_that_cannot_be_trusted_asks_for_whole_pages(tmp_path: Path) -> None:
    """Where its size in pages cannot be trusted, the length must be whole pages.

    SQLite trusts the size in pages of the header (bytes 28 to 31) only when
    it is not 0 and the change counter (bytes 24 to 27) equals the
    version-valid-for number (bytes 92 to 95). Else it counts the pages of
    the file, and a last page cut short is read as if zeros followed.
    """
    statements = [
        "CREATE TABLE t (k INTEGER PRIMARY KEY, v)",
        "INSERT INTO t VALUES (1, 256)",
    ]
    before = _made_up_database(tmp_path / "a.db", statements)
    after = _made_up_database(tmp_path / "b.db", statements)
    _header_number(after, 92, 4, 999)
    (size,) = _values(after, "PRAGMA page_size")
    whole = _length(after)

    # A whole number of pages: compared, and equal.
    result = _compare(before, after)
    assert result.exit_code == 0, result.output
    assert result.output.endswith("Equal.\n")

    _cut(after, whole - 1)
    result = _compare(before, after)

    assert result.exit_code == 2, result.output
    assert result.stderr == (
        f"Error: {after} is cut short: it has {whole - 1} bytes, which is not a whole"
        f" number of its pages of {size} bytes\n"
    )


def test_a_header_cut_short_or_without_a_page_size_is_refused(tmp_path: Path) -> None:
    statements = ["CREATE TABLE t (k INTEGER PRIMARY KEY, v)"]
    before = _made_up_database(tmp_path / "a.db", statements)
    short = _made_up_database(tmp_path / "short.db", statements)
    _cut(short, 50)
    no_size = _made_up_database(tmp_path / "no_size.db", statements)
    _header_number(no_size, 16, 2, 1000)

    for after, said in (
        (short, f"{short} is cut short: it ends inside its header, at byte 50"),
        (no_size, f"{no_size} is damaged: its header gives no page size SQLite knows"),
    ):
        result = _compare(before, after)

        assert result.exit_code == 2, result.output
        assert result.stderr == f"Error: {said}\n"


def _good(path: Path, *pragmas: str) -> Path:
    """Make a good database, with settings first, then a table and rows."""
    connection = sqlite3.connect(path)
    try:
        for pragma in pragmas:
            connection.execute(pragma)
        connection.execute("CREATE TABLE t (k INTEGER PRIMARY KEY, v BLOB)")
        connection.executemany(
            "INSERT INTO t VALUES (?, ?)", ((k, b"y" * 300) for k in range(3000))
        )
        connection.commit()
        connection.execute("DELETE FROM t WHERE k > 100")
        connection.commit()
    finally:
        connection.close()
    return path


def test_a_good_database_is_never_taken_for_one_cut_short(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """Databases written by SQLite in its several ways are compared, and are equal to a copy.

    In WAL mode once its log is taken in (as when the last connection
    closes); shrunk by auto_vacuum; with the smallest and the largest page
    size; with no table but its first page; and the databases of a build.
    """
    made = [
        _good(tmp_path / "wal.db", "PRAGMA journal_mode = WAL"),
        _good(
            tmp_path / "wal_vacuum.db",
            "PRAGMA auto_vacuum = FULL",
            "PRAGMA journal_mode = WAL",
        ),
        _good(tmp_path / "vacuum.db", "PRAGMA auto_vacuum = FULL"),
        _good(tmp_path / "small.db", "PRAGMA page_size = 512"),
        _good(tmp_path / "large.db", "PRAGMA page_size = 65536"),
    ]
    empty = tmp_path / "empty.db"
    with contextlib.closing(sqlite3.connect(empty)) as connection:
        connection.execute("VACUUM")
    assert _length(empty) == _values(empty, "PRAGMA page_size")[0]
    for database in made:
        assert not Path(f"{database}-wal").exists()
        copy = tmp_path / "copies" / database.name
        copy.parent.mkdir(exist_ok=True)
        shutil.copyfile(database, copy)

        result = _compare(database, copy)

        assert result.exit_code == 0, result.output
        result = _compare(empty, database)
        assert result.exit_code == 1, result.output
        assert "only in B: table t" in result.output
    for name in DATABASES:
        result = _compare(two_builds.first / name, two_builds.second / name)
        assert result.exit_code == 0, result.output


def _out_of_order(table: str, path: Path) -> str:
    """The line of a table whose keys do not rise in the order the comparison needs."""
    return (
        f"Error: the keys of the table {table} of {path} do not come in the order that"
        " the comparison needs (a text stored in another encoding than UTF-8, or a key"
        " that is empty or given twice), so this table cannot be compared by its key:"
        " compare copies of the two databases written in UTF-8, with each key given"
        " once\n"
    )


TEXT_KEYS = ["A0", "\u01001", "a2", "\u65e53", "\U0001f6004", "z5", "\uff216"]
"""Keys that UTF-8 and UTF-16 order otherwise: U+0100 comes before "a" in UTF-16le."""

REGISTRY_ROWS = (
    "INSERT INTO id_registry VALUES ('cpt', 1, 'n', '1', NULL, 'b'),"
    " ('\u0100thing', 2, 'n', '2', NULL, 'b'), ('borehole', 3, 'n', '3', NULL, 'b'),"
    " ('record', 4, 'n', '4', NULL, 'b')"
)


def _in_encoding(path: Path, encoding: str, *statements: str) -> Path:
    """Make a database whose text SQLite stores in an encoding, such as UTF-16le."""
    _change(path, f"PRAGMA encoding = '{encoding}'", *statements)
    return path


def test_keys_that_do_not_rise_are_refused_and_no_count_is_made_up(
    tmp_path: Path,
) -> None:
    """Keys that are not each above the one before, in the order of the merge, are refused.

    The merge pairs the rows of A and B by keys in the order of SQLite's
    BINARY collation on UTF-8 text. A key given twice (NULL may be, in a
    table with a rowid) or text stored in UTF-16, which SQLite orders by its
    UTF-16 bytes, would give made-up counts: the table is refused instead.
    """
    rows = ", ".join(f"('{key}', {place})" for place, key in enumerate(TEXT_KEYS))
    changed = rows.replace(", 3)", ", 33)")
    table = "CREATE TABLE t (k TEXT PRIMARY KEY, v) WITHOUT ROWID"
    cases = [
        (
            _made_up_database(
                tmp_path / "null_a.db",
                [
                    "CREATE TABLE t (k TEXT PRIMARY KEY, v)",
                    "INSERT INTO t VALUES (NULL, 1), (NULL, 2)",
                ],
            ),
            _made_up_database(
                tmp_path / "null_b.db",
                [
                    "CREATE TABLE t (k TEXT PRIMARY KEY, v)",
                    "INSERT INTO t VALUES (NULL, 2), (NULL, 1)",
                ],
            ),
            [],
            "t",
            "a",
        ),
        (
            _in_encoding(
                tmp_path / "utf16_a.db",
                "UTF-16le",
                table,
                f"INSERT INTO t VALUES {rows}",
            ),
            _in_encoding(
                tmp_path / "utf16_b.db",
                "UTF-16le",
                table,
                f"INSERT INTO t VALUES {changed}",
            ),
            [],
            "t",
            "a",
        ),
        (
            _in_encoding(
                tmp_path / "utf8.db", "UTF-8", table, f"INSERT INTO t VALUES {rows}"
            ),
            _in_encoding(
                tmp_path / "utf16.db", "UTF-16le", table, f"INSERT INTO t VALUES {rows}"
            ),
            [],
            "t",
            "b",
        ),
        (
            _in_encoding(tmp_path / "ids_a.db", "UTF-16le", REGISTRY, REGISTRY_ROWS),
            _in_encoding(tmp_path / "ids_b.db", "UTF-16le", REGISTRY, REGISTRY_ROWS),
            ["--ids-only"],
            "id_registry",
            "a",
        ),
        (
            _made_up_database(
                tmp_path / "twice_a.db",
                [
                    REGISTRY.replace(", PRIMARY KEY (kind, id)", ""),
                    REGISTRY_ROWS.replace("\u0100thing", "pdf"),
                ],
            ),
            _made_up_database(
                tmp_path / "twice_b.db",
                [
                    REGISTRY.replace(", PRIMARY KEY (kind, id)", ""),
                    REGISTRY_ROWS.replace("\u0100thing", "pdf"),
                    "INSERT INTO id_registry VALUES ('cpt', 1, 'n', '1', NULL, 'b')",
                ],
            ),
            ["--ids-only"],
            "id_registry",
            "b",
        ),
    ]
    for before, after, options, name, side in cases:
        for more in ([], ["--no-values"]):
            result = _compare(before, after, *options, *more)

            assert result.exit_code == 2, (before.name, result.output)
            assert result.stdout == ""
            path = before if side == "a" else after
            assert result.stderr == _out_of_order(name, path), result.stderr


def test_a_database_in_utf_16_whose_keys_rise_alike_is_compared(tmp_path: Path) -> None:
    """No encoding is refused as such: keys that rise alike in UTF-8 and UTF-16 compare rightly."""
    table = "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)"
    before = _in_encoding(
        tmp_path / "a.db", "UTF-16le", table, "INSERT INTO t VALUES (1, 'x'), (2, 'y')"
    )
    after = _in_encoding(
        tmp_path / "b.db",
        "UTF-16le",
        table,
        "INSERT INTO t VALUES (1, 'x'), (2, 'z'), (3, 'w')",
    )
    ascii_rows = REGISTRY_ROWS.replace("\u0100thing", "pdf")
    ids_a = _in_encoding(tmp_path / "ids_a.db", "UTF-16le", REGISTRY, ascii_rows)
    ids_b = _in_encoding(tmp_path / "ids_b.db", "UTF-16le", REGISTRY, ascii_rows)

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert "0 only in A, 1 only in B, 1 changed" in result.output
    result = _compare(ids_a, ids_b, "--ids-only")
    assert result.exit_code == 0, result.output
    assert result.output == "ids of A that B does not keep: 0 of 4\n"


def test_keys_of_several_kinds_are_checked_as_sqlite_orders_them(
    tmp_path: Path,
) -> None:
    """Python cannot compare a number with a text or NULL; SQLite orders them.

    A key of a table with a rowid can hold NULL, and NULL twice.
    """
    table = "CREATE TABLE t (a, b, v INTEGER, PRIMARY KEY (a, b))"
    before = _made_up_database(
        tmp_path / "a.db",
        [table, "INSERT INTO t VALUES (1, 2, 1), (1, 'a', 2), (2, x'01', 3)"],
    )
    after = _made_up_database(
        tmp_path / "b.db",
        [table, "INSERT INTO t VALUES (1, 2, 1), (1, 'a', 4), (2, x'01', 3)"],
    )
    twice = _made_up_database(
        tmp_path / "twice.db",
        [
            table,
            "INSERT INTO t VALUES (1, NULL, 1), (1, 2, 1), (2, NULL, 1), (2, NULL, 2)",
        ],
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[4] == (
        "  t: 3 rows in A, 3 in B; rows paired by their key (a, b): 0 only in A, 0"
        " only in B, 1 changed; keys changed: (1, 'a'); columns changed: v (in 1 row)"
    )
    result = _compare(before, twice)
    assert result.exit_code == 2, result.output
    assert result.stderr == _out_of_order("t", twice)


def test_keys_that_do_not_rise_from_one_batch_to_the_next_are_refused(
    tmp_path: Path,
) -> None:
    """The last key of a batch is checked against the first of the next."""
    table = "CREATE TABLE t (a INTEGER, b INTEGER, PRIMARY KEY (a, b))"
    rows = "WITH RECURSIVE n(k) AS (SELECT 1 UNION ALL SELECT k + 1 FROM n"
    before = _made_up_database(
        tmp_path / "a.db",
        [table, f"INSERT INTO t {rows} WHERE k < {BATCH}) SELECT k, 0 FROM n"],
    )
    # The key (BATCH, NULL) twice: the last row of the first batch, and the
    # first row of the second.
    after = _made_up_database(
        tmp_path / "b.db",
        [
            table,
            f"INSERT INTO t {rows} WHERE k < {BATCH}) SELECT k, 0 FROM n",
            f"INSERT INTO t VALUES ({BATCH}, NULL), ({BATCH}, NULL)",
        ],
    )

    result = _compare(before, after)

    assert result.exit_code == 2, result.output
    assert result.stderr == _out_of_order("t", after)


def test_a_key_not_the_same_in_a_and_b_pairs_rows_in_their_stored_order(
    tmp_path: Path,
) -> None:
    before = _made_up_database(
        tmp_path / "a.db",
        [
            "CREATE TABLE t (a INTEGER, b INTEGER, PRIMARY KEY (a))",
            "INSERT INTO t VALUES (1, 1), (2, 2)",
        ],
    )
    after = _made_up_database(
        tmp_path / "b.db",
        [
            "CREATE TABLE t (a INTEGER, b INTEGER, PRIMARY KEY (a, b))",
            "INSERT INTO t VALUES (1, 1), (2, 3)",
        ],
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[-3] == (
        "  t: 2 rows in A, 2 in B; rows paired in their stored order (its primary key"
        " is not the same in A and B): 0 only in A, 0 only in B, 1 changed; the first"
        " row that differs is row 2; columns changed: b (in 1 row)"
    )


BUILD_INFO = (
    "CREATE TABLE build_info (build_id TEXT PRIMARY KEY, package_version TEXT,"
    " git_commit TEXT, built_at TEXT, catalog TEXT, settings TEXT)"
)


@pytest.mark.parametrize(
    ("row_a", "row_b", "equal", "catalog_left_out"),
    [
        (("b0", "curated.db build b0"), ("b1", "curated.db build b1"), True, True),
        (
            ("b0", "curated.db build b0"),
            ("b0", "curated.db build b0 and more"),
            False,
            False,
        ),
        (("b0", "curated.db build b0"), ("b1", "curated.db build b2"), False, False),
        (("b0", "curated.db build b0"), ("b1", "curated.db build b0"), True, False),
        (("b0", "another catalog"), ("b1", "another catalog"), True, False),
        (("b0", "another catalog"), ("b1", "another catalog, changed"), False, False),
    ],
)
def test_the_catalog_is_left_out_only_where_it_is_the_name_of_its_build(
    row_a: tuple, row_b: tuple, equal: bool, catalog_left_out: bool, tmp_path: Path
) -> None:
    """The catalog of the Vs30 estimates, ``curated.db build <build id>``, is left out.

    Only where it is exactly that, with the build id of its own row (which
    is left out), on both sides: any other catalog is compared, whole.
    """
    databases = []
    for name, (build_id, catalog) in (("a.db", row_a), ("b.db", row_b)):
        insert = (
            f"INSERT INTO build_info VALUES ('{build_id}', '1', 'c', 't', '{catalog}',"
            " '{}')"
        )
        databases.append(_made_up_database(tmp_path / name, [BUILD_INFO, insert]))

    result = _compare(databases[0], databases[1])

    assert result.exit_code == (0 if equal else 1), result.output
    lines = result.output.splitlines()
    catalog = ", catalog" if catalog_left_out else ""
    said = f"{NOT_COMPARED} build_info build_id, package_version, git_commit,"
    assert f"{said} built_at{catalog}" in lines
    assert ("columns changed: catalog (in 1 row)" in result.output) is not equal


def test_the_catalog_of_an_empty_build_info_is_compared(tmp_path: Path) -> None:
    """No row names its build: nothing says that the catalog is a build's name."""
    before = _made_up_database(tmp_path / "a.db", [BUILD_INFO])
    after = _made_up_database(tmp_path / "b.db", [BUILD_INFO])

    result = _compare(before, after)

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-2] == (
        f"{NOT_COMPARED} build_info build_id, package_version, git_commit, built_at"
    )


MARKER = "MARKERQUIBBLE"
"""A made-up value, which no output of gex compare may hold, in part or whole."""

NOT_UTF_8 = f"CAST(x'{MARKER.encode().hex()}ff' AS TEXT)"
"""SQL of a text that is not valid UTF-8: the marker, then a byte that no UTF-8 text holds."""

REGISTRY = (
    "CREATE TABLE id_registry (kind TEXT, id INTEGER, source TEXT,"
    " source_record_id TEXT, source_created_at TEXT, first_build_id TEXT,"
    " PRIMARY KEY (kind, id))"
)


@pytest.mark.parametrize(
    ("statements_a", "statements_b", "table"),
    [
        pytest.param(
            [
                "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)",
                "INSERT INTO t VALUES (1, 'x')",
            ],
            [
                "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)",
                f"INSERT INTO t VALUES (1, {NOT_UTF_8})",
            ],
            "t",
            id="a cell of B",
        ),
        pytest.param(
            [
                "CREATE TABLE t (k TEXT PRIMARY KEY, v)",
                f"INSERT INTO t VALUES ({NOT_UTF_8}, 1)",
            ],
            [
                "CREATE TABLE t (k TEXT PRIMARY KEY, v)",
                f"INSERT INTO t VALUES ({NOT_UTF_8}, 2)",
            ],
            "t",
            id="a key",
        ),
        pytest.param(
            [
                "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)",
                f"INSERT INTO t VALUES (1, {NOT_UTF_8})",
            ],
            [
                "CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)",
                f"INSERT INTO t VALUES (1, {NOT_UTF_8})",
            ],
            "t",
            id="two equal tables",
        ),
        pytest.param(
            [
                REGISTRY,
                f"INSERT INTO id_registry VALUES ('cpt', 1, 'nzgd', {NOT_UTF_8}, NULL, 'b')",
            ],
            [
                REGISTRY,
                f"INSERT INTO id_registry VALUES ('cpt', 1, 'nzgd', {NOT_UTF_8}, NULL, 'b')",
            ],
            "id_registry",
            id="the registry",
        ),
    ],
)
def test_no_words_of_an_error_give_a_value_of_a_row(
    statements_a: list[str], statements_b: list[str], table: str, tmp_path: Path
) -> None:
    """An error of SQLite or of Python, raised while a table is read, can quote a value.

    So its words are never printed: fixed words say why the table cannot be
    read, with or without --no-values, and under --ids-only.
    """
    before = _made_up_database(tmp_path / "a.db", statements_a)
    after = _made_up_database(tmp_path / "b.db", statements_b)
    runs = [[], ["--no-values"]]
    if table == "id_registry":
        runs.append(["--ids-only"])

    for options in runs:
        result = _compare(before, after, *options)

        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        assert MARKER[:6] not in result.output
        assert MARKER[6:] not in result.output
        (line,) = result.stderr.splitlines()
        assert line in (
            f"Error: the table {table} of {path} cannot be read: a text in it is not"
            " written in UTF-8"
            for path in (before, after)
        ), line


def test_a_table_name_that_is_not_utf_8_is_said_in_fixed_words(tmp_path: Path) -> None:
    """Python's own error on such a name, UnicodeDecodeError, quotes its bytes."""
    table = "CREATE TABLE t (k INTEGER PRIMARY KEY, v)"
    before = _made_up_database(tmp_path / "a.db", [table])
    after = _made_up_database(
        tmp_path / "b.db",
        [
            table,
            "PRAGMA writable_schema = ON",
            (
                f"UPDATE sqlite_master SET name = {NOT_UTF_8}, tbl_name = {NOT_UTF_8}"
                " WHERE name = 't'"
            ),
        ],
    )

    for options in ([], ["--no-values"]):
        result = _compare(before, after, *options)

        assert result.exit_code == 2, result.output
        assert MARKER[:6] not in result.output
        assert MARKER[6:] not in result.output
        assert result.stderr == (
            f"Error: {after} cannot be read: a text in it is not written in UTF-8\n"
        )


def test_equal_speaks_of_the_rows_and_not_of_a_damaged_index(tmp_path: Path) -> None:
    """A page of an index of B is damaged, and the comparison still says ``Equal.``.

    This is the documented limit of the command, not a fault: it does not
    check that a file is sound, and it reads the rows of this table and not
    its index, so ``Equal.`` speaks of the schema and of the rows. SQLite's own
    check, ``PRAGMA quick_check``, sees the damage; it takes about as long
    for one database as a whole comparison of two, so the command does not
    run it. The README says so where it says what ``Equal.`` means (section
    Two databases), and check 5 of How to check the result in
    docs/tasks/run-a-sync-and-a-build.md runs the check on each database
    handed over.
    """
    statements = [
        "CREATE TABLE t (k TEXT PRIMARY KEY, v INTEGER)",
        (
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n"
            " WHERE i < 2000) INSERT INTO t SELECT printf('key %08d', i), i FROM n"
        ),
    ]
    before = _made_up_database(tmp_path / "a.db", statements)
    after = _made_up_database(tmp_path / "b.db", statements)
    (root,) = _values(
        after, "SELECT rootpage FROM sqlite_master WHERE name = 'sqlite_autoindex_t_1'"
    )
    (size,) = _values(after, "PRAGMA page_size")
    # The first page of the index holds pointers to its other pages: each
    # pointer to a cell of the page is moved on by one byte.
    content = bytearray(after.read_bytes())
    page = (root - 1) * size
    cells = int.from_bytes(content[page + 3 : page + 5], "big")
    assert content[page] == 2, "the first page of the index points to others"
    for cell in range(cells):
        at = page + 12 + 2 * cell
        pointer = int.from_bytes(content[at : at + 2], "big")
        content[at : at + 2] = (pointer + 1).to_bytes(2, "big")
    after.write_bytes(bytes(content))

    for options in ([], ["--no-values"]):
        result = _compare(before, after, *options)

        assert result.exit_code == 0, result.output
        assert result.output.endswith("Equal.\n")
    assert _values(before, "PRAGMA quick_check") == ["ok"]
    assert _values(after, "PRAGMA quick_check") != ["ok"]


def test_the_ids_not_kept_are_counted_by_the_rule_of_the_recipes(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _two_copies(two_builds.first / "as_extracted.db", tmp_path)
    _change(
        after,
        # Gone.
        "DELETE FROM id_registry WHERE kind = 'record' AND id = 10000007",
        # Another record, another time it was made, another build gave it.
        "UPDATE id_registry SET source_record_id = '99'"
        " WHERE kind = 'record' AND id = 10000006",
        "UPDATE id_registry SET source_created_at = '2020-01-01T00:00:00Z'"
        " WHERE kind = 'record' AND id = 10000005",
        "UPDATE id_registry SET first_build_id = 'another build'"
        " WHERE kind = 'cpt' AND id = 20000002",
        # Kept: a file that was renamed or changed keeps its id.
        'UPDATE id_registry SET reading_key = \'["renamed.xlsx", "Data", ""]\','
        " fingerprint = 'changed', last_build_id = 'a later build'"
        " WHERE kind = 'cpt' AND id = 20000001",
        # An id of B alone.
        "INSERT INTO id_registry SELECT kind, 20000009, source, source_record_id,"
        " source_created_at, reading_key, fingerprint, first_build_id, last_build_id"
        " FROM id_registry WHERE kind = 'cpt' AND id = 20000001",
    )

    lines = []
    for one, other in ((before, after), (after, before)):
        uri = f"file:{other}?mode=ro&immutable=1"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute(
                "ATTACH DATABASE ? AS last", (f"file:{one}?mode=ro&immutable=1",)
            )
            ids, kept = connection.execute(RULE_OF_THE_RECIPES).fetchone()
        line = f"ids of A that B does not keep: {ids - kept} of {ids}"
        lines.append(line)

        for options in ([], ["--ids-only"]):
            result = _compare(one, other, *options)

            assert result.exit_code == 1, result.output
            assert line in result.output.splitlines()
    # Each side has one id that the other has not, and three that differ.
    assert lines == ["ids of A that B does not keep: 4 of 18"] * 2


def test_ids_only_compares_the_ids_alone(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    before, after = _databases(two_builds, tmp_path, "as_extracted.db")

    result = _compare(before, after, "--ids-only")

    assert result.exit_code == 0, result.output
    assert result.output == "ids of A that B does not keep: 0 of 18\n"

    # The other tables are not compared.
    _change(after, "DELETE FROM cpt_reading")

    result = _compare(before, after, "--ids-only")

    assert result.exit_code == 0, result.output
    assert result.output == "ids of A that B does not keep: 0 of 18\n"

    _change(after, "DELETE FROM id_registry WHERE kind = 'dilatometer'")

    result = _compare(before, after, "--ids-only")

    assert result.exit_code == 1, result.output
    assert result.output == "ids of A that B does not keep: 2 of 18\n"

    # The as-extracted and the curated database of one build hold the same ids.
    result = _compare(
        two_builds.first / "as_extracted.db",
        two_builds.first / "curated.db",
        "--ids-only",
    )

    assert result.exit_code == 0, result.output
    assert result.output == "ids of A that B does not keep: 0 of 18\n"

    site_context = two_builds.first / "site_context.db"
    for one, other in ((before, site_context), (site_context, before)):
        result = _compare(one, other, "--ids-only")

        assert result.exit_code == 2, result.output
        assert result.stderr == (
            f"Error: {site_context} holds no table id_registry: --ids-only compares"
            " the ids of two builds, such as the as_extracted.db of each\n"
        )


def test_an_id_not_kept_makes_two_databases_different(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """Though the tables are equal: first_build_id is a build row, left out of them."""
    before, after = _two_copies(two_builds.first / "curated.db", tmp_path)
    _change(
        after,
        "UPDATE id_registry SET first_build_id = 'another build'"
        " WHERE kind = 'record' AND id = 10000001",
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[-2:] == [
        "ids of A that B does not keep: 1 of 18",
        "Different: the tables are equal, but 1 id of A is not kept in B.",
    ]

    _change(after, "CREATE INDEX made_up ON record (record_id)")

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[-1] == (
        "Different: the tables are equal, but the schema differs and 1 id of A is not"
        " kept in B."
    )

    _change(
        after,
        "UPDATE id_registry SET first_build_id = (SELECT first_build_id FROM"
        " id_registry WHERE kind = 'record' AND id = 10000002)"
        " WHERE kind = 'record' AND id = 10000001",
    )

    result = _compare(before, after)

    assert result.exit_code == 1, result.output
    assert result.output.splitlines()[-1] == (
        "Different: the tables are equal, but the schema differs."
    )


def test_every_table_is_read_in_the_order_of_its_key_without_a_temporary_table(
    two_builds: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a table of tens of millions of rows, a temporary table would be gigabytes.

    Each database is opened by ``sql.connect_writing_nothing``, which the test
    wraps to keep each statement that gex compare sends. B lacks a row of
    every table that has one, so that every table is walked by its key. Each
    statement is then explained by SQLite: none may sort the rows in a
    temporary B-tree.
    """
    statements = []
    connect = sql.connect_writing_nothing

    def connect_and_keep_each_statement(
        path: Path, *, timeout: float
    ) -> sqlite3.Connection:
        connection = connect(path, timeout=timeout)

        def keep(statement: str) -> None:
            statements.append((path, statement))

        connection.set_trace_callback(keep)
        return connection

    monkeypatch.setattr(sql, "connect_writing_nothing", connect_and_keep_each_statement)
    walked = set()
    for name in DATABASES:
        before, after = _two_copies(two_builds.first / name, tmp_path / name)
        for table in _columns(after):
            key = _values(
                after,
                f'SELECT name FROM pragma_table_info("{table}") WHERE pk > 0 ORDER BY pk',
            )
            if table != "build_info" and _values(
                after, f'SELECT count(*) FROM "{table}"'
            ) != [0]:
                names = ", ".join(f'"{column}"' for column in key)
                _change(
                    after,
                    f'DELETE FROM "{table}" WHERE ({names}) IN'
                    f' (SELECT {names} FROM "{table}" LIMIT 1)',
                )
                walked.add((name, table))

        result = _compare(before, after)

        assert result.exit_code == 1, result.output

    ordered = set()
    for path, statement in statements:
        if not statement.lstrip().upper().startswith("SELECT"):
            continue
        uri = f"file:{path}?mode=ro&immutable=1"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
            plan = connection.execute(f"EXPLAIN QUERY PLAN {statement}").fetchall()
        assert not [step for step in plan if "TEMP B-TREE" in step[3]], statement
        if " ORDER BY " in statement:
            table = statement.split(" FROM ")[1].split()[0].strip('"')
            ordered.add((path.name, table))
    assert walked <= ordered


@needs_permissions
def test_a_database_in_a_folder_this_account_cannot_write_is_compared(
    two_builds: SimpleNamespace, tmp_path: Path
) -> None:
    """As a researcher compares their build with the last shared build, of another account."""
    before, after = _databases(two_builds, tmp_path, "curated.db")
    _change(after, "DELETE FROM cpt_reading WHERE reading_number = 40")
    printed = {}
    for options in ([], ["--no-values"], ["--ids-only"]):
        result = _compare(before, after, *options)
        printed[" ".join(options)] = (result.exit_code, result.output)
    seen = _tree(tmp_path)

    with read_only(tmp_path):
        for options in ([], ["--no-values"], ["--ids-only"]):
            result = _compare(before, after, *options)

            assert (result.exit_code, result.output) == printed[" ".join(options)]

    assert _tree(tmp_path) == seen
    assert printed[""][0] == 1
    assert printed["--ids-only"] == (0, "ids of A that B does not keep: 0 of 18\n")
