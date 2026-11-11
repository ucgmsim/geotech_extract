from pathlib import Path

import pytest

from tools.reference.sample import (
    ids_in_duplicate_clusters,
    ids_mentioned_in_code,
    select_sample,
    signature,
)

STRATA = {
    "cpt:xls": list(range(1, 201)),
    "cpt:ags+xls": [300, 301, 302],
    "bh:pdf": list(range(1000, 1100)),
}


def test_selection_is_deterministic_and_sorted() -> None:
    one = select_sample(STRATA, 0.05, 5, [], seed=1)
    assert one == select_sample(STRATA, 0.05, 5, [], seed=1)
    assert one == sorted(one)
    assert one != select_sample(STRATA, 0.05, 5, [], seed=2)


def test_fraction_and_minimum_per_stratum() -> None:
    chosen = set(select_sample(STRATA, 0.05, 5, [], seed=1))
    assert len(chosen & set(STRATA["cpt:xls"])) == 10  # ceil(200 * 0.05)
    assert chosen >= set(STRATA["cpt:ags+xls"])  # stratum smaller than the minimum
    assert len(chosen & set(STRATA["bh:pdf"])) == 5  # ceil(100 * 0.05) == minimum


def test_must_include_ids_are_added_only_if_eligible() -> None:
    chosen = select_sample(STRATA, 0.05, 5, [7, 1050, 999_999], seed=1)
    assert 7 in chosen
    assert 1050 in chosen
    assert 999_999 not in chosen


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["a.XLS", "b.pdf", "notes.docx"], "pdf+xls"),
        (["readme.md"], "none"),
        ([], "none"),
    ],
)
def test_signature(tmp_path: Path, names: list[str], expected: str) -> None:
    for name in names:
        (tmp_path / name).write_text("x")
    assert signature(tmp_path) == expected


def test_ids_mentioned_in_code(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("# noticed for CPT_125456 and SCPT_172267\n")
    (tmp_path / "b.yaml").write_text("known_special_cases:\n  CPT_59414: corrupt\n")
    (tmp_path / "c.txt").write_text("CPT_1\n")
    assert ids_mentioned_in_code(tmp_path) == {125456, 172267, 59414}


def test_ids_mentioned_in_code_covers_the_prose_forms(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        '# like "89. 9%" from NZGD ID 215925\n'
        "# (e.g., NZGD IDs 31205, 97660) - if only one\n"
        "# cpt_nzgd_ids = [218101]\n"
        "# has been lost for nzgd_id = 187732.\n"
    )
    assert ids_mentioned_in_code(tmp_path) == {215925, 31205, 97660, 218101, 187732}


def test_ids_in_duplicate_clusters() -> None:
    rows = [
        ("CPT", "fuzzy", 1, 2),
        ("CPT", "hash", 3, 4),
        ("CPT", "hash", 5, 6),
        ("CPT", "hash", 7, 8),
        ("BH", "hash", 9, 10),
        ("CPT", "within_record", 11, 11),
    ]
    assert ids_in_duplicate_clusters(rows, hash_pairs_per_type=2) == {
        1,
        2,
        3,
        4,
        5,
        6,
        9,
        10,
    }
