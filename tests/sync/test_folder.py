from pathlib import Path

import pytest

from geotech_extract.sync import folder
from geotech_extract.sync.errors import SyncStop


def test_a_files_place_is_in_its_records_folder_of_the_mirror() -> None:
    assert folder.place(12, "a b.pdf") == "mirror/12/a b.pdf"
    assert folder.place("abc", "a b.pdf") == "mirror/abc/a b.pdf"


def test_the_name_a_place_gives_a_file_in_its_records_folder() -> None:
    assert folder.stored_name_of(12, "mirror/12/a b.pdf") == "a b.pdf"
    assert folder.stored_name_of(12, folder.place(12, "x")) == "x"


@pytest.mark.parametrize(
    "target",
    [None, "mirror/12/", "mirror/13/a.pdf", "mirror/12/x/a.pdf", "staging/12/a.pdf"],
)
def test_a_place_outside_the_records_folder_gives_no_name(target: str | None) -> None:
    with pytest.raises(ValueError, match="is not a place in the folder of record 12"):
        folder.stored_name_of(12, target)


@pytest.mark.parametrize(
    "relative",
    [
        "mirror/12/a b.pdf",
        "archive/20261201T102030Z-3/12/a.pdf",
        "staging/12/a.pdf.0123abcd.part",
        "mirror/loose.txt",
    ],
)
def test_a_path_of_the_three_folders_is_resolved_under_the_root(
    tmp_path: Path, relative: str
) -> None:
    resolved = folder.resolve(tmp_path, relative)

    assert resolved == tmp_path / relative
    assert resolved.is_relative_to(tmp_path)


@pytest.mark.parametrize(
    ("relative", "why"),
    [
        ("", "empty"),
        ("/etc/passwd", "absolute"),
        ("mirror/../state/sync.sqlite", "'..'"),
        ("mirror/12/../../..", "'..'"),
        ("mirror/./12/a.pdf", "'.'"),
        ("mirror//a.pdf", "empty"),
        ("mirror/12/", "empty"),
        ("mirror", "not under"),
        ("state/sync.sqlite", "not under"),
        ("runs/x", "not under"),
        ("Mirror/12/a.pdf", "not under"),
        ("mirror/12/a\0.pdf", "NUL"),
    ],
)
def test_a_path_that_leaves_the_root_or_the_three_folders_is_refused(
    tmp_path: Path, relative: str, why: str
) -> None:
    with pytest.raises(SyncStop, match=why):
        folder.resolve(tmp_path, relative)


@pytest.mark.parametrize(
    ("target", "staged"),
    [
        ("mirror/12/a.pdf", "staging/12/a.pdf"),
        ("mirror/1/a b.0123abcd.pdf", "staging/1/a b.0123abcd.pdf"),
    ],
)
def test_a_fetched_file_is_staged_beside_its_records_other_fetched_files(
    target: str, staged: str
) -> None:
    assert folder.staged_place(target) == staged


@pytest.mark.parametrize(
    "target",
    [
        "mirror/a.pdf",
        "mirror/abc/a.pdf",
        "mirror/0/a.pdf",
        "mirror/012/a.pdf",
        "mirror/12/sub/a.pdf",
        "mirror/12/..",
        "mirror/12/.",
        "mirror/12/",
        "mirror/12/a\0.pdf",
        "staging/12/a.pdf",
        "archive/x/12/a.pdf",
        "Mirror/12/a.pdf",
        "mirror",
    ],
)
def test_a_place_not_of_a_records_file_in_the_mirror_has_no_staged_place(
    target: str,
) -> None:
    with pytest.raises(SyncStop, match="not a place of a record's file in the mirror"):
        folder.staged_place(target)


@pytest.mark.parametrize(
    ("text", "fits"),
    [
        ("a b.pdf", True),
        ("Ōtautahi", True),
        ("a\tb", False),
        ("a\nb", False),
        ("a\rb", False),
        ("a\x85b", False),
        ("a b", False),
        ("", False),
    ],
)
def test_one_field_is_a_text_without_a_tab_or_a_line_break(
    text: str, fits: bool
) -> None:
    assert folder.one_field(text) is fits


@pytest.mark.parametrize(
    ("name", "record_id"),
    [("12", 12), ("1", 1), ("0", 0), ("007", 0), ("abc", 0), ("１２", 0), ("", 0)],
)
def test_the_record_of_a_folder_is_its_name_in_decimal(
    name: str, record_id: int
) -> None:
    assert folder.record_of(name) == record_id
    assert folder.NO_RECORD == 0
