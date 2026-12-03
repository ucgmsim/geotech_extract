"""The words and the columns of the files that the stages write and the build reads."""

import ast
from pathlib import Path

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
