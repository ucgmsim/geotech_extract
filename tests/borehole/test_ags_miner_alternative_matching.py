"""Tests for alternative LOCA_ID matching strategies in ags_miner.

These tests verify that the fallback matching strategies correctly handle
cases where simple substring matching fails.
"""

import os
from pathlib import Path

import pytest

from geotech_extract.borehole.ags_miner import (
    _collect_loca_ids_and_table_counts,
    _find_matching_loca_from_investigation,
    _try_bh_t_pattern_match,
    _try_bracket_pattern_match,
    _try_context_based_match,
    _try_single_prefix_match,
)
from geotech_extract.borehole.ags_parser import load_ags_tables


class TestSimpleMatching:
    """Test simple substring matching (primary method)."""

    def test_simple_substring_match(self):
        """Test that simple substring matching works for standard cases."""
        loca_ids_with_counts = [("BH434", 2), ("BH430", 1)]
        investigation_id = "Rail Project Stage 4 [BH434]"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "BH434"


class TestSinglePrefixMatch:
    """Test single prefix matching strategy."""

    def test_single_prefix_match_basic(self):
        """Test single prefix match for case where prefix appears once."""
        loca_ids_with_counts = [("BH01", 1), ("HA1", 1), ("HA2", 1)]
        investigation_id = "Site A BH, HAs, DCPs"
        result = _try_single_prefix_match(loca_ids_with_counts, investigation_id)
        assert result == "BH01"

    def test_single_prefix_match_integration(self):
        """Test single prefix match through main function."""
        loca_ids_with_counts = [("BH01", 1), ("HA1", 1), ("HA2", 1)]
        investigation_id = "Site A BH, HAs, DCPs"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "BH01"

    def test_single_prefix_match_multiple_prefixes(self):
        """Test that single prefix match matches when one prefix appears once."""
        loca_ids_with_counts = [("BH01", 1), ("BH02", 1), ("HA1", 1)]
        investigation_id = "Site A BH, HAs, DCPs"
        result = _try_single_prefix_match(loca_ids_with_counts, investigation_id)
        # "HA" appears once, so should match HA1 (BH appears twice, so not matched)
        assert result == "HA1"

    def test_single_prefix_match_no_single_prefix(self):
        """Test that single prefix match returns None when all prefixes appear multiple times."""
        loca_ids_with_counts = [("BH01", 1), ("BH02", 1), ("HA1", 1), ("HA2", 1)]
        investigation_id = "Site A BH, HAs, DCPs"
        result = _try_single_prefix_match(loca_ids_with_counts, investigation_id)
        # Both BH and HA appear multiple times, so should return None
        assert result is None


class TestBHTPatternMatch:
    """Test BH-t pattern matching strategy."""

    def test_bh_t_pattern_match_basic(self):
        """Test BH-t pattern matching extracts number correctly."""
        loca_ids_with_counts = [("BH2", 1), ("BH5", 1)]
        investigation_id = "BH-t2"
        result = _try_bh_t_pattern_match(loca_ids_with_counts, investigation_id)
        assert result == "BH2"

    def test_bh_t_pattern_match_integration(self):
        """Test BH-t pattern match through main function."""
        loca_ids_with_counts = [("BH2", 1), ("BH5", 1)]
        investigation_id = "BH-t2"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "BH2"

    def test_bh_t_pattern_match_bh5(self):
        """Test BH-t pattern matching for BH-t5 case."""
        loca_ids_with_counts = [("BH2", 1), ("BH5", 1)]
        investigation_id = "BH-t5"
        result = _try_bh_t_pattern_match(loca_ids_with_counts, investigation_id)
        assert result == "BH5"

    def test_bh_t_pattern_match_no_match(self):
        """Test BH-t pattern returns None when no pattern found."""
        loca_ids_with_counts = [("BH2", 1), ("BH5", 1)]
        investigation_id = "No BH-t pattern here"
        result = _try_bh_t_pattern_match(loca_ids_with_counts, investigation_id)
        assert result is None


class TestBracketPatternMatch:
    """Test bracket pattern matching strategy."""

    def test_bracket_pattern_match_basic(self):
        """Test bracket pattern matching with prefix and number."""
        loca_ids_with_counts = [("MF_Boring3", 2), ("MF_Boring4", 2)]
        investigation_id = "Michael Fowler Centre [MF_BH3]"
        result = _try_bracket_pattern_match(loca_ids_with_counts, investigation_id)
        assert result == "MF_Boring3"

    def test_bracket_pattern_match_integration(self):
        """Test bracket pattern match through main function."""
        loca_ids_with_counts = [("MF_Boring3", 2), ("MF_Boring4", 2)]
        investigation_id = "Michael Fowler Centre [MF_BH3]"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "MF_Boring3"

    def test_bracket_pattern_match_multiple_numbers(self):
        """Test bracket pattern matching with multiple LOCA_IDs having same number."""
        loca_ids_with_counts = [
            ("CSD_Bore3", 1),
            ("MF_Boring3", 2),
            ("TH_BH03", 1),
        ]
        investigation_id = "Michael Fowler Centre [MF_BH3]"
        result = _try_bracket_pattern_match(loca_ids_with_counts, investigation_id)
        # Should prefer MF prefix
        assert result == "MF_Boring3"

    def test_bracket_pattern_match_no_bracket(self):
        """Test bracket pattern returns None when no bracket found."""
        loca_ids_with_counts = [("MF_Boring3", 2)]
        investigation_id = "No bracket here"
        result = _try_bracket_pattern_match(loca_ids_with_counts, investigation_id)
        assert result is None


class TestContextBasedMatch:
    """Test context-based matching strategy."""

    def test_context_based_match_town_hall(self):
        """Test context-based matching for Town Hall case."""
        loca_ids_with_counts = [
            ("CSD_Bore2", 1),
            ("TH_BH01", 1),
            ("TH_BH02", 1),
            ("VS_BH2", 1),
        ]
        investigation_id = "Wellington Town Hall JOB0001 [ABC-BH02]"
        result = _try_context_based_match(loca_ids_with_counts, investigation_id)
        assert result == "TH_BH02"

    def test_context_based_match_integration(self):
        """Test context-based match through main function."""
        loca_ids_with_counts = [
            ("CSD_Bore2", 1),
            ("TH_BH01", 1),
            ("TH_BH02", 1),
            ("VS_BH2", 1),
        ]
        investigation_id = "Wellington Town Hall JOB0001 [ABC-BH02]"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "TH_BH02"

    def test_context_based_match_no_context(self):
        """Test context-based match returns None when no context keyword found."""
        loca_ids_with_counts = [("TH_BH02", 1)]
        investigation_id = "No context keywords here [BH02]"
        result = _try_context_based_match(loca_ids_with_counts, investigation_id)
        assert result is None


class TestRealWorldCases:
    """Test with actual AGS files from problematic cases."""

    @pytest.mark.parametrize(
        "nzgd_id,investigation_id,expected_match",
        [
            (31205, "Site A BH, HAs, DCPs", "BH01"),
            (97660, "BH-t2", "BH2"),
            (99137, "BH-t5", "BH5"),
            (124644, "Michael Fowler Centre JOB0001 [MF_BH3]", "MF_Boring3"),
            (124645, "Michael Fowler Centre JOB0001 [MF_BH4]", "MF_Boring4"),
            (124646, "Michael Fowler Centre JOB0001 [MF_BH5]", "MF_Boring5"),
            (
                124647,
                "Wellington Town Hall JOB0001 [ABC-BH02]",
                "TH_BH02",
            ),
        ],
    )
    def test_real_world_cases(
        self, nzgd_id: int, investigation_id: str, expected_match: str
    ):
        """Test matching with actual AGS files from problematic cases.

        The files are read from the folder of source files named by the
        NZGD_MIRROR environment variable, which has one sub-folder per
        record. The cases are skipped when it is not set.
        """
        source_dir = os.environ.get("NZGD_MIRROR")
        if not source_dir:
            pytest.skip("NZGD_MIRROR is not set")

        nzgd_dir = Path(source_dir) / str(nzgd_id)
        ags_files = list(nzgd_dir.glob("*.ags"))

        if not ags_files:
            pytest.skip(f"No AGS file found for NZGD ID {nzgd_id}")

        tables, _headings = load_ags_tables(ags_files[0])
        loca_ids_with_counts = _collect_loca_ids_and_table_counts(tables)

        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )

        assert result == expected_match, (
            f"NZGD {nzgd_id}: Expected {expected_match}, got {result}"
        )


class TestStrategyOrder:
    """Test that strategies are tried in the correct order."""

    def test_simple_match_takes_priority(self):
        """Test that simple substring match is tried first."""
        # Both simple match and single prefix match would work
        loca_ids_with_counts = [("BH434", 2), ("BH01", 1)]
        investigation_id = "Rail Project Stage 4 [BH434] BH"
        # Simple match should win
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "BH434"

    def test_fallback_order(self):
        """Test that fallback strategies are tried in correct order."""
        # No simple match, but single prefix should work
        loca_ids_with_counts = [("BH01", 1), ("HA1", 1)]
        investigation_id = "Site A BH"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result == "BH01"

    def test_no_match_returns_none(self):
        """Test that None is returned when no strategy matches."""
        loca_ids_with_counts = [("UNKNOWN1", 1), ("UNKNOWN2", 1)]
        investigation_id = "No matching pattern here"
        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        assert result is None

    def test_none_investigation_id(self):
        """Test that None investigation_id returns None."""
        loca_ids_with_counts = [("BH01", 1)]
        result = _find_matching_loca_from_investigation(loca_ids_with_counts, None)
        assert result is None

    def test_empty_investigation_id(self):
        """Test that empty investigation_id returns None."""
        loca_ids_with_counts = [("BH01", 1)]
        result = _find_matching_loca_from_investigation(loca_ids_with_counts, "")
        assert result is None


class TestWholeNameMatching:
    """A borehole is matched when the record's name gives its name in full."""

    @pytest.mark.parametrize(
        ("loca_ids", "investigation_id", "expected"),
        [
            # A name that is the start of another must not take its place.
            (["BH-t1", "BH-t10"], "BH-t10", "BH-t10"),
            (["BH314", "BH314A"], "Example Rail Link Stage 3B [BH314A]", "BH314A"),
            (["BH1", "BH10"], "BH1", "BH1"),
            (["BH1", "BH10"], "Site 4 (BH10)", "BH10"),
            # The longest of the names given in full is the borehole.
            (["BH1", "BH1-A"], "Stage 2 [BH1-A]", "BH1-A"),
            # No name is given in full, so the rule for names like BH-t12
            # decides, and not the name BH-t1 that BH-t12 begins with.
            (["BH-t1", "BH-t10", "BH12", "BH2"], "BH-t12", "BH12"),
            # A name found only inside a longer word is still the last resort.
            (["45C", "55A", "67A"], "SAM-PLE-A Reconductoring [BH45C]", "45C"),
            (["BH1", "BH2"], "PROJECTBH2X", "BH2"),
            # A name that ends where the record's name ends it ("45C" in
            # "[BH45C]") is taken before the looser rules can pick a neighbour.
            (["45A", "45C"], "SAM-PLE-A Reconductoring [BH45C]", "45C"),
            (["45C", "T1"], "SAM-PLE-A Reconductoring [BH45C]", "45C"),
            (["1", "11"], "Site BH11", "11"),
        ],
    )
    def test_the_name_given_in_full_is_matched(
        self, loca_ids: list[str], investigation_id: str, expected: str
    ) -> None:
        loca_ids_with_counts = [(loca_id, 2) for loca_id in loca_ids]

        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )

        assert result == expected

    def test_the_borehole_in_more_tables_wins_among_equal_names(self) -> None:
        loca_ids_with_counts = [("BH2", 2), ("BH1", 1)]

        result = _find_matching_loca_from_investigation(
            loca_ids_with_counts, "Site with BH1 and BH2"
        )

        assert result == "BH2"
