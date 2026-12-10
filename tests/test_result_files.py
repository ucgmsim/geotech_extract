"""The words and the columns of the files that the stages write and the build reads."""

import ast
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from geotech_extract import result_files


def test_the_words_are_spelled_as_the_files_hold_them() -> None:
    assert result_files.TRACE == "trace"
    assert result_files.NO_TRACE == "no trace"
    assert result_files.NOT_USED == "not used"
    assert result_files.ACCEPTED == "accepted"
    assert result_files.REJECTED == "rejected"


def test_the_columns_of_the_findings_stand_in_the_order_written() -> None:
    of_a_cpt_sheet = (
        "nzgd_id",
        "file_name",
        "sheet_name",
        "quantity",
        "value",
        "kind",
        "label",
        "written",
        "row",
        "column",
        "note",
    )

    assert result_files.FINDING_COLUMNS == of_a_cpt_sheet
    assert result_files.DILATOMETER_FINDING_COLUMNS == (
        *of_a_cpt_sheet,
        "test_sheet_name",
        "test_name",
        "push",
    )


def test_the_module_imports_nothing() -> None:
    tree = ast.parse(Path(result_files.__file__).read_text(encoding="utf-8"))

    assert not [
        node for node in tree.body if isinstance(node, ast.Import | ast.ImportFrom)
    ]


@pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)
def test_the_csv_columns_are_the_columns_that_the_stages_write(
    practice_built: SimpleNamespace,
) -> None:
    """CSV_COLUMNS names each column of each CSV file under results/, and no other.

    The practice workspace writes every CSV file of the results. If a stage
    one day writes one there that the practice workspace does not, list its
    columns from the code that writes it, and leave them out of the second
    check by name.
    """
    results = practice_built.workspace.results_dir
    written = set()
    missing = []
    for path in sorted(results.rglob("*")):
        if path.name.endswith((".csv", ".csv.gz")):
            for column in pd.read_csv(path, nrows=0).columns:
                written.add(column)
                if column not in result_files.CSV_COLUMNS:
                    missing.append(f"{path.relative_to(results)}: {column}")

    assert not missing, "not in result_files.CSV_COLUMNS: " + "; ".join(missing)
    assert sorted(result_files.CSV_COLUMNS - written) == []
