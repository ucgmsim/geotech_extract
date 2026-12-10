"""Mine the AGS files of the borehole records.

:func:`mine_borehole_log`, which the borehole stage
(:mod:`geotech_extract.borehole.run`) calls, mines each record's AGS file in
a worker process (:func:`process_borehole`): the SPTs of the record's own
borehole with their totals read and reconciled
(:mod:`geotech_extract.borehole.increments`), a test that the file writes
as several rows once (:func:`_each_test_once`), the soil types and density
terms of its layers, the hammer efficiency, the borehole and casing
diameters, and its water readings (:mod:`geotech_extract.borehole.groundwater`).
It writes one result per record (:mod:`geotech_extract.borehole.results`),
the log of how the record's borehole was found among the file's, the
reports of the water readings and of the SPTs read from their increments,
and the extraction status of every file, which counts the rows of a test
written twice that were left out.
"""

import math
import re
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache, partial
from pathlib import Path
from typing import Any

import chardet
import pandas as pd

from geotech_extract.borehole import counts, groundwater, increments, results
from geotech_extract.borehole.results import REFUSED
from geotech_extract.borehole.text import (
    extract_soil_report,
    hammer_label,
    nearest_percentage,
)
from geotech_extract.fileio import atomic_path
from geotech_extract.files.ags import data_rows, location_column
from geotech_extract.files.ags_parser import NOT_READ, load_ags_tables
from geotech_extract.parameters import BoreholeParameters
from geotech_extract.pools import imap_with_progress

# AGS ISPT column names used during extraction and output normalization.
ISPT_COLUMNS = [
    "ISPT_TOP",
    "ISPT_MAIN",
    "ISPT_NVAL",
    "ISPT_REP",
    "ISPT_WAT",
    "ISPT_ERAT",
]

DESIRED_ISPT_COLUMNS = [
    "Depth",
    "ISPT_MAIN",
    "ISPT_NVAL",
    "ISPT_REP",
    "ISPT_WAT",
    "ISPT_ERAT",
]

# Density keyword modifiers (ordered from most specific to least specific)
# Each is a regex pattern.
# These modifiers can appear before density keywords to create compound phrases
DENSITY_MODIFIERS = (
    # Multi-word intensity modifiers (most specific)
    r"very\s+high",
    r"very\s+low",
    r"very\s+well",
    r"very\s+poorly",
    r"medium\s+to\s+high",
    r"medium\s+to\s+low",
    r"medium\s+high",
    r"loose\s+to\s+medium",
    r"loose\s+to",
    r"dense\s+to\s+very",
    # Single-word intensity modifiers
    r"very",
    r"extremely",
    r"highly",
    r"moderately",
    r"slightly",
    r"somewhat",
    r"quite",
    r"rather",
    r"fairly",
    r"high",
    r"medium",
    r"low",
    # Compaction/consolidation quality modifiers
    r"well",
    r"poorly",
    r"strongly",
    r"lightly",
    r"heavily",
    r"fully",
    r"partially",
    r"completely",
    r"incompletely",
    r"properly",
    r"improperly",
    r"over",
    r"under",
    # Packing/spacing modifiers
    r"tightly",
    r"loosely",
    r"densely",
    r"sparsely",
    r"closely",
    # Consistency/stiffness modifiers
    r"firmly",
    r"stiffly",
    r"softly",
)


@dataclass
class LocaDiagnostics:
    """Holds metadata for LOCA_ID filtering and logging.

    Attributes
    ----------
    nzgd_id : int
        Identifier of the NZGD record being processed.
    ags_file_name : str
        Source AGS file name.
    investigation_raw : str | None
        Original `InvestigationId` string retrieved from the NZGD index.
    has_multiple : bool
        Indicates whether more than one LOCA_ID was detected.
    found_match : bool | None
        True when a LOCA_ID matches the investigation id; None when not applicable.
    matched_loca_id : str | None
        The matched LOCA_ID value when available.
    all_loca_ids : str | None
        Pipe-delimited list of all observed LOCA_ID values when multiples exist.
    warned_no_InvestigationID : bool
        Flag that the missing-investigation warning has been emitted.
    warned_no_match : bool
        Flag that the missing-match warning has been emitted.
    """

    nzgd_id: int
    ags_file_name: str
    investigation_raw: str | None
    has_multiple: bool = False
    found_match: bool | None = None
    matched_loca_id: str | None = None
    all_loca_ids: str | None = None
    warned_no_InvestigationID: bool = False
    warned_no_match: bool = False

    def to_log_row(self) -> dict[str, Any]:
        """Return the diagnostics state formatted for CSV logging."""
        return {
            "nzgd_id": self.nzgd_id,
            "AGS_file_name": self.ags_file_name,
            "InvestigationId": self.investigation_raw
            if self.investigation_raw
            else pd.NA,
            "has_multiple_LOCA_ID": self.has_multiple,
            "found_LOCA_ID_match": (self.found_match if self.has_multiple else pd.NA),
            "matched_LOCA_ID": (
                self.matched_loca_id
                if self.has_multiple and self.matched_loca_id
                else pd.NA
            ),
            "all_LOCA_ID": (
                self.all_loca_ids if self.has_multiple and self.all_loca_ids else pd.NA
            ),
            "warned_no_InvestigationID": self.warned_no_InvestigationID,
            "warning_no_match": self.warned_no_match,
        }


@dataclass
class BoreholeProcessingResult:
    """Aggregates the extracted report, its diagnostic log row and its water readings.

    Attributes
    ----------
    report : results.Report
        What was mined from the file, as its result holds it.
    log_row : dict[str, Any]
        The row of the location-ID matching log for the file.
    groundwater_rows : list[dict[str, Any]]
        One row per water reading of the record's borehole, with the columns
        of ``groundwater.REPORT_COLUMNS``.
    increment_rows : list[dict[str, Any]]
        One row per SPT of the record's borehole that was read from its
        blows by increment, with the columns of
        ``increments.REPORT_COLUMNS``.
    status : dict[str, Any]
        The file's row of the extraction status, with the columns of
        ``STATUS_COLUMNS`` (see :func:`_status`).
    """

    report: results.Report
    log_row: dict[str, Any]
    groundwater_rows: list[dict[str, Any]]
    increment_rows: list[dict[str, Any]] = field(default_factory=list)
    status: dict[str, Any] = field(default_factory=dict)


STATUS_COLUMNS = (
    "nzgd_id",
    "file_name",
    "extracted_spt_measurements",
    "extracted_soil_measurements",
    "extracted_density_measurements",
    "extracted_efficiency",
    "extracted_diameter",
    "extracted_casing_diameter",
    "repeated_spt_rows_left_out",
)
"""The columns of the extraction status: the record, the file, whether
the file gave SPTs, soil types, density terms, a hammer efficiency, a
borehole diameter and a casing diameter (1 or 0), and how many SPT rows of
the record's borehole were left out as further rows of a test that the file
writes more than once (see :func:`_each_test_once`)."""


def _status(
    nzgd_id: int, file_name: str, *extracted: bool, repeated_spt_rows: int = 0
) -> dict[str, Any]:
    """Make the row of the extraction status of a file.

    Parameters
    ----------
    nzgd_id : int
        The record.
    file_name : str
        The name of the file.
    *extracted : bool
        Whether each of the six things of ``STATUS_COLUMNS`` was extracted,
        in that order.
    repeated_spt_rows : int
        How many SPT rows were left out as further rows of a test that the
        file writes more than once.

    Returns
    -------
    dict[str, Any]
        The row, each of the six as 1 or 0, then the count.
    """
    flags = [1 if found else 0 for found in extracted]
    return dict(
        zip(
            STATUS_COLUMNS,
            (nzgd_id, file_name, *flags, repeated_spt_rows),
            strict=True,
        )
    )


LOG_COLUMNS = [
    "nzgd_id",
    "AGS_file_name",
    "InvestigationId",
    "has_multiple_LOCA_ID",
    "found_LOCA_ID_match",
    "matched_LOCA_ID",
    "all_LOCA_ID",
    "warned_no_InvestigationID",
    "warning_no_match",
]


def _try_single_prefix_match(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str,
) -> str | None:
    """Try to match using single prefix strategy.

    When a prefix appears in InvestigationId and only one LOCA_ID has that prefix,
    use that LOCA_ID.

    This fallback method was developed to address problematic NZGD IDs where
    simple substring matching failed:
    - NZGD ID 31205 (InvestigationId: "Site A BH, HAs, DCPs") → BH01
      In this case, if only one of the LOCA_IDs has "BH" prefix, that one is selected.
    - NZGD ID 97660 (InvestigationId: "BH-t2") → BH2
      In this case, if only one of the LOCA_IDs has "BH" prefix, that one is selected.

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        List of (LOCA_ID, table_count) tuples.
    investigation_id : str
        The InvestigationId string.

    Returns
    -------
    str | None
        Matched LOCA_ID if found, None otherwise.
    """
    investigation_upper = investigation_id.upper()
    loca_ids = [loca_id for loca_id, _count in loca_ids_with_counts]

    # Count occurrences of each prefix in LOCA_IDs
    prefix_counts: dict[str, list[str]] = {}
    for loca_id in loca_ids:
        prefix_match = re.match(r"^([A-Za-z]+)", loca_id)
        if prefix_match:
            prefix = prefix_match.group(1).upper()
            if prefix in investigation_upper:
                if prefix not in prefix_counts:
                    prefix_counts[prefix] = []
                prefix_counts[prefix].append(loca_id)

    # Find prefixes that appear only once
    for prefix, matching_loca_ids in prefix_counts.items():
        if len(matching_loca_ids) == 1:
            return matching_loca_ids[0]

    return None


def _try_bh_t_pattern_match(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str,
) -> str | None:
    """Try to match using BH-t pattern strategy.

    When InvestigationId has pattern "BH-tX" or "BH_tX", extract number X and
    find LOCA_ID with same number (preferring BH prefix).

    This fallback method was developed to address problematic NZGD IDs where
    simple substring matching failed:
    - NZGD ID 99137 (InvestigationId: "BH-t5") → BH5
      (matches "BH-t5" in InvestigationId to "BH5" in LOCA_IDs)

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        List of (LOCA_ID, table_count) tuples, sorted by table_count descending.
    investigation_id : str
        The InvestigationId string.

    Returns
    -------
    str | None
        Matched LOCA_ID if found, None otherwise.
    """
    bh_t_match = re.search(r"BH[-_]t(\d+)", investigation_id, re.IGNORECASE)
    if not bh_t_match:
        return None

    number = bh_t_match.group(1)
    loca_ids = [loca_id for loca_id, _count in loca_ids_with_counts]

    # Find LOCA_IDs with this number, preferring BH prefix
    candidates_with_bh = []
    candidates_without_bh = []

    for loca_id in loca_ids:
        loca_number_match = re.search(r"(\d+)", loca_id)
        if loca_number_match and loca_number_match.group(1) == number:
            if "BH" in loca_id.upper():
                candidates_with_bh.append(loca_id)
            else:
                candidates_without_bh.append(loca_id)

    # Prefer BH-prefixed matches, then others
    if candidates_with_bh:
        return candidates_with_bh[0]
    if candidates_without_bh:
        return candidates_without_bh[0]

    return None


def _try_bracket_pattern_match(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str,
) -> str | None:
    """Try to match using bracket pattern strategy.

    When InvestigationId has pattern "[PREFIX_BHX]" or "[PREFIX-BHX]", extract
    prefix and number, find LOCA_ID with same prefix and number.

    This fallback method is a general-purpose strategy for matching bracket patterns
    in InvestigationId. It extracts content from brackets and attempts to match
    prefixes and numbers to LOCA_IDs. Note that for the 7 problematic NZGD IDs
    (124644, 124645, 124646, 124647), the context-based match runs first and handles
    these cases before bracket pattern matching is attempted. This method serves as
    a fallback for cases with brackets but no recognized location keywords.

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        List of (LOCA_ID, table_count) tuples, sorted by table_count descending.
    investigation_id : str
        The InvestigationId string.

    Returns
    -------
    str | None
        Matched LOCA_ID if found, None otherwise.
    """
    bracket_match = re.search(r"\[([^\]]+)\]", investigation_id)
    if not bracket_match:
        return None

    bracket_content = bracket_match.group(1)
    parts = re.split(r"[-_]", bracket_content)
    number_match = re.search(r"(\d+)", bracket_content)

    if not number_match:
        return None

    number = int(number_match.group(1))  # Convert to int to handle leading zeros
    prefix = parts[0].upper() if len(parts) >= 2 else None

    loca_ids = [loca_id for loca_id, _count in loca_ids_with_counts]

    # Find LOCA_IDs with this number
    candidates = []
    for loca_id in loca_ids:
        loca_number_match = re.search(r"(\d+)", loca_id)
        if loca_number_match and int(loca_number_match.group(1)) == number:
            candidates.append(loca_id)

    if not candidates:
        return None

    # Filter by prefix if available
    if prefix:
        prefix_candidates = [
            lid
            for lid in candidates
            if prefix in lid.upper() or prefix[:2] in lid.upper()
        ]
        if prefix_candidates:
            return prefix_candidates[0]

    # Return first candidate if no prefix match
    return candidates[0]


def _try_context_based_match(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str,
) -> str | None:
    """Try to match using context-based strategy.

    When InvestigationId contains location/context keywords that map to prefixes,
    use that prefix along with number from bracket.

    This fallback method was developed to address problematic NZGD IDs where
    simple substring matching failed:
    - NZGD ID 124644 (InvestigationId: "Michael Fowler Centre JOB0001 [MF_BH3]")
      → MF_Boring3 (matches "Michael Fowler" keyword to "MF" prefix)
    - NZGD ID 124645 (InvestigationId: "Michael Fowler Centre JOB0001 [MF_BH4]")
      → MF_Boring4 (matches "Michael Fowler" keyword to "MF" prefix)
    - NZGD ID 124646 (InvestigationId: "Michael Fowler Centre JOB0001 [MF_BH5]")
      → MF_Boring5 (matches "Michael Fowler" keyword to "MF" prefix)
    - NZGD ID 124647 (InvestigationId: "Wellington Town Hall JOB0001 [ABC-BH02]")
      → TH_BH02 (matches "Town Hall" keyword to "TH" prefix)

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        List of (LOCA_ID, table_count) tuples, sorted by table_count descending.
    investigation_id : str
        The InvestigationId string.

    Returns
    -------
    str | None
        Matched LOCA_ID if found, None otherwise.
    """
    # Keyword to prefix mapping
    keyword_to_prefix = {
        "town hall": "TH",
        "michael fowler": "MF",
        # Add more mappings as needed
    }

    investigation_upper = investigation_id.upper()

    # Find matching keyword
    matched_prefix = None
    for keyword, prefix in keyword_to_prefix.items():
        if keyword.upper() in investigation_upper:
            matched_prefix = prefix
            break

    if not matched_prefix:
        return None

    # Extract number from bracket
    bracket_match = re.search(r"\[([^\]]+)\]", investigation_id)
    if not bracket_match:
        return None

    bracket_content = bracket_match.group(1)
    number_match = re.search(r"(\d+)", bracket_content)
    if not number_match:
        return None

    number = int(number_match.group(1))

    # Find LOCA_IDs with this prefix and number
    loca_ids = [loca_id for loca_id, _count in loca_ids_with_counts]
    prefix_loca_ids = [
        lid for lid in loca_ids if lid.upper().startswith(matched_prefix + "_")
    ]

    matching_loca_ids = [lid for lid in prefix_loca_ids if str(number) in lid]

    if matching_loca_ids:
        return matching_loca_ids[0]

    return None


def _find_matching_loca_from_investigation(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str | None,
) -> str | None:
    """Find the best matching LOCA_ID by checking if it appears in InvestigationId.

    The LOCA_IDs come sorted by the number of tables they appear in (descending
    order), considering only ISPT and GEOL tables. A LOCA_ID matches first when
    the InvestigationId gives it in full, not touching a letter or a digit on
    either side; the longest such LOCA_ID is returned, and of equally long ones
    the one in more tables.

    If no LOCA_ID is given in full, the longest LOCA_ID that ends where a word
    of the InvestigationId ends is taken. Failing that, alternative strategies
    are tried as fallbacks, and last of all a LOCA_ID found anywhere in the
    InvestigationId:
    1. Context-based matching (e.g., "Town Hall" → "TH", "Michael Fowler" → "MF")
    2. Single prefix match (e.g., NZGD IDs 31205, 97660) - if only one LOCA_ID has
       a prefix that appears in InvestigationId, that one is selected
    3. BH-t pattern matching (e.g., "BH-t5" → "BH5" for NZGD ID 99137)
    4. Bracket pattern matching

    These fallback methods successfully match all 7 previously problematic NZGD IDs:
    - 31205 ("Site A BH, HAs, DCPs") → BH01
      (only one LOCA_ID has "BH" prefix, so that one is selected)
    - 97660 ("BH-t2") → BH2
      (only one LOCA_ID has "BH" prefix, so that one is selected)
    - 99137 ("BH-t5") → BH5
    - 124644 ("Michael Fowler Centre JOB0001 [MF_BH3]") → MF_Boring3
    - 124645 ("Michael Fowler Centre JOB0001 [MF_BH4]") → MF_Boring4
    - 124646 ("Michael Fowler Centre JOB0001 [MF_BH5]") → MF_Boring5
    - 124647 ("Wellington Town Hall JOB0001 [ABC-BH02]") → TH_BH02

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        List of (LOCA_ID, table_count) tuples, sorted by table_count descending.
    investigation_id : str | None
        The InvestigationId string to search in.

    Returns
    -------
    str | None
        The first LOCA_ID that appears in the InvestigationId string, or None if
        no match is found or investigation_id is None/empty.
    """
    if not investigation_id:
        return None

    investigation_upper = investigation_id.upper()

    # Strategy 1: a LOCA_ID that the InvestigationId gives in full, that is, not
    # touching a letter or a digit on either side. "BH434" is given in full in
    # "Rail Project Stage 4 [BH434]"; "BH-t1" is not given in full in "BH-t10" or
    # "BH-t12", and "BH314" is not in "[BH314A]". Of several, the longest is the
    # borehole ("BH1-A" before "BH1"); of equally long ones, the first in the
    # order given (the one in more tables).
    given_in_full = [
        loca_id
        for loca_id, _table_count in loca_ids_with_counts
        if re.search(
            rf"(?<![A-Z0-9]){re.escape(loca_id.upper())}(?![A-Z0-9])",
            investigation_upper,
        )
    ]
    if given_in_full:
        return max(given_in_full, key=len)

    # Next, a LOCA_ID that ends where a word of the InvestigationId ends, that
    # is, not followed by a letter or a digit: "45C" in "[BH45C]". The longest
    # wins. "BH-t1" in "BH-t10" and "BH314" in "[BH314A]" do not end there. This
    # comes before the looser fallback rules, which could otherwise pick a
    # neighbour ("45A" for "[BH45C]") although the record's own name is there.
    ending_a_word = [
        loca_id
        for loca_id, _table_count in loca_ids_with_counts
        if re.search(rf"{re.escape(loca_id.upper())}(?![A-Z0-9])", investigation_upper)
    ]
    if ending_a_word:
        return max(ending_a_word, key=len)

    # Strategy 2: Single prefix match (fallback)
    match = _try_single_prefix_match(loca_ids_with_counts, investigation_id)
    if match:
        return match

    # Strategy 3: BH-t pattern matching (fallback)
    match = _try_bh_t_pattern_match(loca_ids_with_counts, investigation_id)
    if match:
        return match

    # Strategy 4: Context-based matching (fallback - try before bracket pattern)
    # This should run before bracket pattern to prioritize context when available
    match = _try_context_based_match(loca_ids_with_counts, investigation_id)
    if match:
        return match

    # Strategy 5: Bracket pattern matching (fallback)
    match = _try_bracket_pattern_match(loca_ids_with_counts, investigation_id)
    if match:
        return match

    # Last resort: a LOCA_ID found anywhere in the InvestigationId, even inside a
    # longer word ("45C" in "[BH45C]"). This was once the first strategy, where
    # it gave a record named "BH-t10" the borehole "BH-t1".
    for loca_id, _table_count in loca_ids_with_counts:
        if loca_id.upper() in investigation_upper:
            return loca_id

    return None


def investigation_names(index: pd.DataFrame) -> dict[Any, str | None]:
    """Give the InvestigationId of each record of the index, as the AGS miner reads it.

    Parameters
    ----------
    index : pd.DataFrame
        The record index, read with pandas' words for a missing value.

    Returns
    -------
    dict[Any, str | None]
        By ``nzgd_id``, the ``InvestigationId`` of the record's first row,
        without the spaces around it; None where that cell is missing or
        empty. Empty if the index has no ``InvestigationId`` column.
    """
    if "InvestigationId" not in index.columns:
        return {}
    names: dict[Any, str | None] = {}
    for nzgd_id, value in zip(index["nzgd_id"], index["InvestigationId"], strict=True):
        if nzgd_id not in names:
            names[nzgd_id] = (
                None if pd.isna(value) or value == "" else str(value).strip()
            )
    return names


def _filter_by_investigation(
    df: pd.DataFrame,
    investigation_id: str | None,
    diagnostics: LocaDiagnostics | None = None,
) -> pd.DataFrame:
    """Filter a table to rows matching the matched location ID (LOCA_ID or HOLE_ID) from diagnostics.

    Parameters
    ----------
    df : pd.DataFrame
        The DataFrame to filter.
    investigation_id : str | None
        The InvestigationId string (kept for compatibility, but matching is done via diagnostics).
    diagnostics : LocaDiagnostics | None
        Diagnostics object containing the matched location ID.

    Returns
    -------
    pd.DataFrame
        Filtered DataFrame containing only rows with the matched location ID.
        Returns empty DataFrame if:
        - No match found in InvestigationId, OR
        - Matched location ID doesn't exist in this table
        Returns the original DataFrame where the table names one location
        ID and the file's SPTs and geology name only one, or the table's
        one ID is the matched one; a table that names one other ID gives an
        empty one.
    """
    location_id_col = location_column(df)
    if not location_id_col:
        return df

    unique_loca_ids = sorted(
        {
            str(value).strip()
            for value in df[location_id_col].dropna().unique()
            if str(value).strip()
        }
    )

    # A group that names one borehole, in a file whose SPTs and geology
    # (ISPT, GEOL) name only one, needs no filtering, whatever its other
    # groups name. Where those name several, a group that names one is
    # taken whole only if that one is the record's borehole; one that names
    # another borehole, or a file whose borehole was not found, gives
    # nothing, as a group of several boreholes does.
    if len(unique_loca_ids) <= 1:
        if not unique_loca_ids or diagnostics is None or not diagnostics.has_multiple:
            return df
        matched = diagnostics.matched_loca_id
        if matched and unique_loca_ids[0].upper() == matched.strip().upper():
            return df

    # Use the matched location ID from diagnostics if available
    matched_loca_id = diagnostics.matched_loca_id if diagnostics else None

    # If no match was found in InvestigationId, return empty DataFrame
    if not matched_loca_id:
        if diagnostics:
            if not investigation_id:
                if not diagnostics.warned_no_InvestigationID:
                    diagnostics.warned_no_InvestigationID = True
                    warnings.warn(
                        f"Multiple {location_id_col} values present but no InvestigationId found; "
                        "returning empty DataFrame."
                    )
            else:
                if not diagnostics.warned_no_match:
                    diagnostics.warned_no_match = True
                    warnings.warn(
                        f"No {location_id_col} found in InvestigationId '{investigation_id}'; "
                        "returning empty DataFrame."
                    )
        else:
            # Fallback: warn if no diagnostics available
            if not investigation_id:
                warnings.warn(
                    f"Multiple {location_id_col} values present but no InvestigationId found; "
                    "returning empty DataFrame."
                )
            else:
                warnings.warn(
                    f"No {location_id_col} found in InvestigationId '{investigation_id}'; "
                    "returning empty DataFrame."
                )
        # Return empty DataFrame with same columns
        return df.iloc[0:0].copy()

    # Try to filter by matched location ID
    mask = (
        df[location_id_col].astype(str).str.strip().str.upper()
        == matched_loca_id.strip().upper()
    )

    if mask.any():
        # Matched location ID exists in this table, return filtered rows
        return df[mask]
    else:
        # Matched location ID doesn't exist in this table, return empty DataFrame
        if diagnostics and not diagnostics.warned_no_match:
            diagnostics.warned_no_match = True
            warnings.warn(
                f"Matched {location_id_col} '{matched_loca_id}' from InvestigationId "
                f"'{investigation_id}' not found in this table; returning empty DataFrame."
            )
        # Return empty DataFrame with same columns
        return df.iloc[0:0].copy()


@lru_cache(maxsize=8)
def _density_patterns(
    density_related_keywords: tuple[str, ...],
) -> tuple[re.Pattern[str], ...]:
    """Build the patterns that find density words in a soil description.

    There are over a thousand of them (each modifier with each word), so
    they are compiled once for a set of words and kept.

    Parameters
    ----------
    density_related_keywords : tuple[str, ...]
        Lowercase words that mark a density description.

    Returns
    -------
    tuple[re.Pattern[str], ...]
        The patterns, the longest first, so that a word with its modifier
        ("very dense") is found before the word alone.
    """
    # Separate single-word and multi-word keywords
    single_word_keywords = [
        kw for kw in density_related_keywords if " " not in kw and "-" not in kw
    ]
    multi_word_keywords = [
        kw for kw in density_related_keywords if " " in kw or "-" in kw
    ]

    # Each pattern twice: as it is ordered, and as it is matched, a word of
    # its own at both ends ("low loose" is not read from "yellow loose").
    patterns = []
    # First, add patterns with modifiers + single-word keywords (most specific)
    for modifier_pattern in DENSITY_MODIFIERS:
        for keyword in single_word_keywords:
            pattern = rf"{modifier_pattern}\s+{re.escape(keyword)}\b"
            patterns.append((pattern, rf"\b{pattern}"))

    # Then add multi-word keywords (they may already contain modifiers)
    for keyword in multi_word_keywords:
        pattern = re.escape(keyword)
        patterns.append((pattern, rf"\b{pattern}\b"))

    # Finally, add standalone single-word keywords (least specific)
    for keyword in single_word_keywords:
        pattern = rf"\b{re.escape(keyword)}\b"
        patterns.append((pattern, pattern))

    # Sort patterns by length (longest first) to prioritize more specific
    # matches; the length is that of the pattern without the bounds of a
    # word added above, so that the order is as it always was.
    patterns.sort(key=lambda pair: len(pair[0]), reverse=True)
    return tuple(re.compile(matched, re.IGNORECASE) for _, matched in patterns)


def _extract_density_from_description(
    description: str, density_related_keywords: Sequence[str]
) -> list[str]:
    """Extract density-related keywords from a soil description string.

    Extracts all density-related keywords from ``density_related_keywords`` along with
    their modifiers (e.g., "very", "high", "low", "medium", "well", "poorly", etc.).
    Patterns are matched in order from most specific to least specific to avoid
    double-counting (e.g., "very dense" is matched before standalone "dense").

    Parameters
    ----------
    description : str
        Soil description text (e.g., from GEOL_DESC).
    density_related_keywords : Sequence[str]
        Lowercase words that mark a density description.

    Returns
    -------
    list[str]
        List of density keywords found with modifiers (e.g., ['very dense', 'loose', 'well compacted']).
        Compound phrases are prioritized over standalone terms. A term that
        the description names more than once is given once: a layer has it
        once.
    """
    if pd.isna(description) or not description:
        return []

    description_str = str(description).lower()

    found_phrases = []
    matched_positions = set()  # Track positions to avoid overlapping matches

    for pattern in _density_patterns(tuple(density_related_keywords)):
        for match in pattern.finditer(description_str):
            start_pos = match.start()
            end_pos = match.end()

            # Check if this position overlaps with a previously matched phrase
            overlaps = any(
                start_pos < prev_end and end_pos > prev_start
                for prev_start, prev_end in matched_positions
            )

            if not overlaps:
                # Extract the actual matched text and normalize whitespace
                matched_text = match.group().strip()
                matched_text = re.sub(r"\s+", " ", matched_text)
                found_phrases.append(matched_text)
                matched_positions.add((start_pos, end_pos))

    return list(dict.fromkeys(found_phrases))


def _first_numeric_value(
    df: pd.DataFrame, column: str, allow_zero: bool = True
) -> float | None:
    """Return the first value in `column` convertible to float."""
    if df.empty or column not in df.columns:
        return None

    series = df[column].dropna()
    for value in series:
        if value == "" or pd.isna(value):
            continue

        candidate = value.strip() if isinstance(value, str) else value
        if candidate == "":
            continue

        try:
            val = float(candidate)
            if not allow_zero and val == 0:
                continue
            return val
        except (TypeError, ValueError):
            continue

    return None


def _collect_loca_ids_and_table_counts(
    tables: dict[str, pd.DataFrame],
) -> list[tuple[str, int]]:
    """Collect all location IDs (LOCA_ID or HOLE_ID) and count how many tables each appears in.

    Only counts occurrences in ISPT and GEOL tables, ignoring all other tables.

    Parameters
    ----------
    tables : dict[str, pd.DataFrame]
        Dictionary of table names to DataFrames loaded from an AGS file.

    Returns
    -------
    list[tuple[str, int]]
        List of (location_id, table_count) tuples, sorted by table_count descending,
        then by location_id alphabetically. Location IDs appearing in more tables come first.
        Only counts occurrences in ISPT and GEOL tables.
    """
    loca_id_to_tables: dict[str, set[str]] = {}

    # Find only ISPT and GEOL tables that have a location ID column (LOCA_ID or HOLE_ID)
    tables_with_loca_id = {}
    for table_name, table in tables.items():
        if isinstance(table, pd.DataFrame) and table_name in ("ISPT", "GEOL"):
            location_id_col = location_column(table)
            if location_id_col:
                tables_with_loca_id[table_name] = (table, location_id_col)

    # Process each table
    for table_name, (table, location_id_col) in tables_with_loca_id.items():
        # The rows of data alone: not those of the units and the types.
        series = data_rows(table)[location_id_col]
        for value in series.dropna():
            value_str = str(value).strip()
            if value_str:
                # Track which table this location ID appears in
                if value_str not in loca_id_to_tables:
                    loca_id_to_tables[value_str] = set()
                loca_id_to_tables[value_str].add(table_name)

    # Convert to list of tuples and sort by table count (descending), then by location ID
    result = [
        (loca_id, len(tables_set)) for loca_id, tables_set in loca_id_to_tables.items()
    ]
    result.sort(key=lambda x: (-x[1], x[0]))  # Negative for descending order

    return result


def _build_loca_diagnostics(
    loca_ids_with_counts: list[tuple[str, int]],
    investigation_id: str | None,
    nzgd_id: int,
    ags_file_name: str,
) -> LocaDiagnostics:
    """Build LOCA_ID diagnostics using the new approach.

    The new approach:
    1. Collects all LOCA_IDs and sorts them by number of tables they appear in (descending)
    2. Checks if each LOCA_ID appears in the InvestigationId string
    3. Uses the first matching LOCA_ID (prioritizing those in more tables)

    Parameters
    ----------
    loca_ids_with_counts : list[tuple[str, int]]
        The location IDs of the file, each with the number of tables it
        appears in (see :func:`_collect_loca_ids_and_table_counts`).
    investigation_id : str | None
        The raw InvestigationId string from the index.
    nzgd_id : int
        The NZGD ID being processed.
    ags_file_name : str
        The name of the AGS file being processed.

    Returns
    -------
    LocaDiagnostics
        Diagnostics object with matching information.
    """
    diagnostics = LocaDiagnostics(
        nzgd_id=nzgd_id,
        ags_file_name=ags_file_name,
        investigation_raw=investigation_id,
    )

    unique_ids = [loca_id for loca_id, _count in loca_ids_with_counts]

    diagnostics.has_multiple = len(unique_ids) > 1

    if diagnostics.has_multiple and unique_ids:
        diagnostics.all_loca_ids = "|".join(unique_ids)
        # Find matching LOCA_ID by checking if it appears in InvestigationId
        matched_loca_id = _find_matching_loca_from_investigation(
            loca_ids_with_counts, investigation_id
        )
        if matched_loca_id:
            diagnostics.found_match = True
            diagnostics.matched_loca_id = matched_loca_id
        else:
            diagnostics.found_match = False
            diagnostics.matched_loca_id = None
    else:
        diagnostics.all_loca_ids = None
        diagnostics.found_match = None
        diagnostics.matched_loca_id = None

    return diagnostics


def process_borehole(
    borehole_id: int,
    report: Path,
    investigation_id: str | None,
    parameters: BoreholeParameters,
) -> BoreholeProcessingResult:
    """Process a borehole report to extract SPT values and soil types.

    Parameters
    ----------
    borehole_id : int
        The borehole ID.
    report : Path
        The path to the borehole report AGS.
    investigation_id : str or None
        The borehole's InvestigationId, as :func:`investigation_names` gives
        it.
    parameters : BoreholeParameters
        The density keywords to look for and the bounds of an accepted
        groundwater level.

    Returns
    -------
    BoreholeProcessingResult
        Aggregated result containing the extracted SPT report, metadata
        captured for LOCA_ID logging, and every water reading of the
        borehole with the decision made about it.

    """
    # The file is read once: its tables and the search of its text for the
    # hammer efficiency below decode the same content, each in its own way.
    # A file that cannot be read is left for the reader of the tables to
    # fail on, as it always did.
    try:
        data: bytes | None = report.read_bytes()
    except OSError:
        data = None
    tables = load_ags_tables(report, data)
    # A group whose cells the reader could not tell to their headings gives
    # nothing, and the warning says why; the other groups are read.
    for group in [name for name, table in tables.items() if NOT_READ in table.attrs]:
        reason = tables.pop(group).attrs[NOT_READ]
        warnings.warn(f"The group {group} of {report} is not read: {reason}")

    # The boreholes the file's SPT and soil rows name, by the number of those
    # tables each is in: read once, for the matching and for the water.
    loca_ids_with_counts = _collect_loca_ids_and_table_counts(tables)
    diagnostics = _build_loca_diagnostics(
        loca_ids_with_counts,
        investigation_id,
        borehole_id,
        report.name,
    )

    ispt_columns, desired_ispt_columns, geology_columns = _columns(tables)

    spt_table, increment_rows = _spt_table(
        tables,
        ispt_columns,
        desired_ispt_columns,
        investigation_id,
        diagnostics,
        report,
    )
    geology_table, density_layers = _geology(
        tables,
        geology_columns,
        investigation_id,
        diagnostics,
        parameters.density_related_keywords,
    )

    # Note: HDIA can have multiple rows (different diameters at different depths
    # for a telescoped borehole). For SPT correction, the diameter at the test
    # depth matters. Grabbing the first parseable value (typically the top-of-hole
    # diameter) is a known simplification.
    diameter = _first_diameter(tables, "HDIA", investigation_id, diagnostics)
    if diameter is None:
        warnings.warn(f"No diameter data found in {report}")

    casing_diameter = _first_diameter(tables, "CDIA", investigation_id, diagnostics)
    if casing_diameter is None:
        warnings.warn(f"No casing diameter data found in {report}")

    efficiency = _first_numeric_value(spt_table, "ISPT_ERAT", allow_zero=False)

    # The water readings of the record's own borehole, and the one adopted as
    # its groundwater depth. The rows are picked without the matching
    # diagnostics, so reading a water group never changes the matching log.
    named_loca_ids = [loca_id for loca_id, _count in loca_ids_with_counts]
    try:
        groundwater_level = groundwater.groundwater_level(
            tables,
            named_loca_ids,
            diagnostics.matched_loca_id,
            parameters.min_allowed_gwl,
            parameters.max_allowed_gwl,
        )
    except Exception as e:
        # A file keeps what else is mined from it when its water rows cannot
        # be read; it gets no groundwater depth and no rows in the report.
        warnings.warn(f"Could not read the water readings of {report}: {e}")
        groundwater_level = groundwater.GroundwaterLevel(None, [])

    # Try to extract efficiency from report text only if not already found
    if efficiency is None:
        efficiency = _efficiency_in_text(report, data)

    # A figure outside the bounds is not a hammer efficiency: a few per cent
    # is another number read by mistake.
    low, high = parameters.hammer_efficiency_bounds_percent
    if efficiency is not None and not low <= efficiency <= high:
        warnings.warn(
            f"Efficiency of {efficiency} per cent in {report} is outside "
            f"{low} to {high} and is not stored"
        )
        efficiency = None
    if "energy_ratio_percent" in spt_table.columns:
        # The same holds for the figure of each test.
        ratios = pd.to_numeric(spt_table["energy_ratio_percent"], errors="coerce")
        spt_table["energy_ratio_percent"] = ratios.where(ratios.between(low, high))

    # A test that the file writes as several rows is stored once.
    spt_table, repeated_spt_rows = _each_test_once(spt_table)

    # Check if any meaningful data was extracted
    # Rows that gave no SPT result were left out above: what is left holds
    # the tests of the borehole, with or without a number. A test without a
    # depth cannot be stored, so it alone is no SPT data; beside tests with
    # a depth it stays, for the database to leave out and count.
    has_spt_data = bool(
        pd.to_numeric(spt_table["Depth"], errors="coerce").notna().any()
    )

    # Check if geology_table has any rows with non-empty soil_types
    has_soil_data = (
        not geology_table.empty
        and geology_table["soil_types"]
        .apply(lambda x: len(x) > 0 if isinstance(x, set) else False)
        .any()
    )
    has_density_data = bool(density_layers)
    has_efficiency = efficiency is not None

    if not (has_spt_data or has_soil_data or has_density_data or has_efficiency):
        raise ValueError(
            f"No meaningful data extracted from {report}: no SPT measurements, soil measurements, density measurements, or efficiency found"
        )

    return BoreholeProcessingResult(
        report=_result_of(
            borehole_id,
            report,
            efficiency=efficiency,
            groundwater_m=groundwater_level.adopted_m,
            diameter=diameter,
            casing_diameter=casing_diameter,
            tests=spt_table,
            layers=geology_table,
            density_layers=density_layers,
        ),
        log_row=diagnostics.to_log_row(),
        groundwater_rows=[
            {"nzgd_id": borehole_id, "AGS_file_name": report.name, **row}
            for row in groundwater_level.rows
        ],
        increment_rows=[
            {"nzgd_id": borehole_id, "AGS_file_name": report.name, **row}
            for row in increment_rows
        ],
        status=_status(
            borehole_id,
            report.name,
            has_spt_data,
            has_soil_data,
            has_density_data,
            has_efficiency,
            diameter is not None,
            casing_diameter is not None,
            repeated_spt_rows=repeated_spt_rows,
        ),
    )


def _result_of(
    borehole_id: int,
    report: Path,
    *,
    efficiency: float | None,
    groundwater_m: float | None,
    diameter: float | None,
    casing_diameter: float | None,
    tests: pd.DataFrame,
    layers: pd.DataFrame,
    density_layers: Sequence[results.DensityLayer],
) -> results.Report:
    """Give what was mined from a file as the result of its record holds it.

    Parameters
    ----------
    borehole_id : int
        The record.
    report : Path
        The file.
    efficiency, groundwater_m, diameter, casing_diameter : float or None
        The hammer efficiency, the depth of the groundwater adopted, and the
        diameters of the borehole and of its casing.
    tests : pd.DataFrame
        The tests of the record's borehole, with the columns of
        :func:`_spt_table`, each once (see :func:`_each_test_once`).
    layers : pd.DataFrame
        Its layers, with the soil types read in each (see :func:`_geology`).
    density_layers : Sequence[results.DensityLayer]
        Its density terms (see :func:`_density_layers`).

    Returns
    -------
    results.Report
        The report, each value and cell read as a number or as text (see
        :func:`geotech_extract.borehole.results.number` and
        :func:`geotech_extract.borehole.results.text`), with the name of the
        file: of the layers those in which a soil type was read (see
        :func:`_stored_soil_layers`), and of the density terms those whose
        top is a number.
    """
    return results.Report(
        record=int(borehole_id),
        kind="AGS",
        source_file=report.name,
        hammer_efficiency_percent=results.number(efficiency),
        measured_gwl_m=results.number(groundwater_m),
        borehole_diameter_mm=results.number(diameter),
        casing_diameter_mm=results.number(casing_diameter),
        tests=tuple(_stored_tests(tests)),
        soil_layers=tuple(_stored_soil_layers(layers)),
        density_layers=tuple(
            results.DensityLayer(
                top_depth_m=top,
                bottom_depth_m=results.number(layer.bottom_depth_m),
                density_term=results.text(layer.density_term),
            )
            for layer in density_layers
            if (top := results.number(layer.top_depth_m)) is not None
        ),
    )


def _stored_tests(spt_table: pd.DataFrame) -> list[results.SptTest]:
    """Give the tests of the record's borehole as its result holds them.

    Parameters
    ----------
    spt_table : pd.DataFrame
        The tests, with the columns of :func:`_spt_table`.

    Returns
    -------
    list[results.SptTest]
        A row for each test, in their order: the totals of the file
        (``ISPT_MAIN``, ``ISPT_NVAL``, ``ISPT_REP``) and what it keeps of the
        test as written (``TEST_AS_WRITTEN_COLUMNS``), each cell read as text
        or as a number, the blows of the main drive a whole number.
    """
    tests = []
    for _, test in spt_table.iterrows():
        blows = results.number(test.get("main_drive_blows"))
        tests.append(
            results.SptTest(
                depth_m=results.number(test.get("Depth")),
                main=results.text(test.get("ISPT_MAIN")),
                nval=results.text(test.get("ISPT_NVAL")),
                reported=results.text(test.get("ISPT_REP")),
                main_as_written=results.text(test.get("main_as_written")),
                nval_as_written=results.text(test.get("nval_as_written")),
                reported_as_written=results.text(test.get("reported_as_written")),
                increment_blows=results.text(test.get("increment_blows")),
                increment_penetrations_mm=results.text(
                    test.get("increment_penetrations_mm")
                ),
                main_drive_blows=None if blows is None else int(blows),
                main_drive_penetration_mm=results.number(
                    test.get("main_drive_penetration_mm")
                ),
                outcome=results.text(test.get("outcome")),
                energy_ratio_percent=results.number(test.get("energy_ratio_percent")),
            )
        )
    return tests


def _stored_soil_layers(geology_table: pd.DataFrame) -> list[results.SoilLayer]:
    """Give the layers of the record's borehole as its result holds them.

    Parameters
    ----------
    geology_table : pd.DataFrame
        The layers, with ``top_depth``, ``bottom_depth`` and the soil types
        read in each as ``soil_types`` (see :func:`_geology`).

    Returns
    -------
    list[results.SoilLayer]
        A row for each layer in which a soil type was read, in their order
        (a layer whose cell of soil types is missing has none): its top and
        bottom read as numbers, and its known soil types (see
        :func:`geotech_extract.borehole.results.known_soil_types`).
    """
    layers = []
    for _, layer in geology_table.iterrows():
        named = layer.get("soil_types")
        if named is None or isinstance(named, float) or not named:
            continue
        layers.append(
            results.SoilLayer(
                top_depth_m=results.number(layer.get("top_depth")),
                bottom_depth_m=results.number(layer.get("bottom_depth")),
                soil_types=results.known_soil_types(named),
            )
        )
    return layers


def _data_rows(
    table: pd.DataFrame,
    investigation_id: str | None,
    diagnostics: LocaDiagnostics,
) -> pd.DataFrame:
    """Give the data rows of a group that belong to the record's borehole.

    Parameters
    ----------
    table : pd.DataFrame
        A group of the file as read, with its column ``HEADING``.
    investigation_id : str or None
        The borehole's InvestigationId.
    diagnostics : LocaDiagnostics
        The matching of the file's boreholes, whose warnings it keeps.

    Returns
    -------
    pd.DataFrame
        A copy of the group's rows of data (see
        :func:`geotech_extract.files.ags.data_rows`), filtered by
        :func:`_filter_by_investigation`.
    """
    return _filter_by_investigation(
        data_rows(table).copy(), investigation_id, diagnostics
    )


def _columns(
    tables: dict[str, pd.DataFrame],
) -> tuple[list[str], list[str], list[str]]:
    """Give the columns of the SPTs and of the geology that are kept of a file.

    Parameters
    ----------
    tables : dict[str, pd.DataFrame]
        The groups of the file.

    Returns
    -------
    tuple[list[str], list[str], list[str]]
        The columns of the SPTs as read, the columns of the SPTs as kept
        (``Depth`` in place of ``ISPT_TOP``), and the columns of the
        geology, each with the location column of its group first where it
        has one.
    """
    # Determine which location ID column name to use (LOCA_ID or HOLE_ID) for each table
    ispt_location_id_col = None
    geol_location_id_col = None

    if "ISPT" in tables and isinstance(tables["ISPT"], pd.DataFrame):
        ispt_location_id_col = location_column(tables["ISPT"])
    if "GEOL" in tables and isinstance(tables["GEOL"], pd.DataFrame):
        geol_location_id_col = location_column(tables["GEOL"])

    # Build column lists, only including location ID column if it exists
    # Copy the constant list (using list()) so we can safely prepend the location ID column.
    ispt_columns = [*ISPT_COLUMNS, *TEST_AS_WRITTEN_COLUMNS]
    if ispt_location_id_col:
        ispt_columns.insert(0, ispt_location_id_col)

    geology_columns = ["GEOL_TOP", "GEOL_BASE", "GEOL_DESC"]
    # Also include GEOL_NAME if it exists, as it may contain soil type information
    if "GEOL" in tables and isinstance(tables["GEOL"], pd.DataFrame):
        if "GEOL_NAME" in tables["GEOL"].columns:
            geology_columns.append("GEOL_NAME")
    if geol_location_id_col:
        geology_columns.insert(0, geol_location_id_col)

    # Copy the constant list (using list()) so we can safely prepend the location ID column.
    desired_ispt_columns = [*DESIRED_ISPT_COLUMNS, *TEST_AS_WRITTEN_COLUMNS]
    if ispt_location_id_col:
        desired_ispt_columns.insert(0, ispt_location_id_col)
    return ispt_columns, desired_ispt_columns, geology_columns


def _spt_table(
    tables: dict[str, pd.DataFrame],
    ispt_columns: list[str],
    desired_ispt_columns: list[str],
    investigation_id: str | None,
    diagnostics: LocaDiagnostics,
    report: Path,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Read the SPTs of the record's borehole.

    Parameters
    ----------
    tables : dict[str, pd.DataFrame]
        The groups of the file.
    ispt_columns, desired_ispt_columns : list[str]
        The columns of the SPTs as read and as kept (see :func:`_columns`).
    investigation_id : str or None
        The borehole's InvestigationId.
    diagnostics : LocaDiagnostics
        The matching of the file's boreholes.
    report : Path
        The file, named in a warning.

    Returns
    -------
    tuple[pd.DataFrame, list[dict[str, Any]]]
        The SPTs with the kept columns, given their totals by their
        increments (see :func:`_with_counts_from_increments`): each test
        that gives a total, the blows of its increments or a reported
        result; empty, with a warning, where no test does. Then the rows of
        the report of the tests read from their increments.
    """
    # Initialize SPT table with empty DataFrame
    spt_table = pd.DataFrame(columns=desired_ispt_columns)
    increment_rows: list[dict[str, Any]] = []
    # Try to extract SPT data if ISPT table exists
    if "ISPT" in tables:
        ispt_df = _data_rows(tables["ISPT"], investigation_id, diagnostics)
        ispt_df, increment_rows = _with_counts_from_increments(ispt_df)
        ispt_df = ispt_df.reindex(columns=ispt_columns, fill_value=pd.NA)

        spt_table = ispt_df.rename(columns={"ISPT_TOP": "Depth"}).reindex(
            columns=desired_ispt_columns, fill_value=pd.NA
        )
        # A test is a test of the borehole where the file gives it a total
        # (ISPT_MAIN or ISPT_NVAL, taken or not), the blows of its increments
        # or a reported result; a row that gives none of these holds no SPT
        # result, whether the file leaves its columns empty or lacks them.
        gives_something = (
            spt_table[
                [
                    "main_as_written",
                    "nval_as_written",
                    "reported_as_written",
                    "increment_blows",
                ]
            ]
            .notna()
            .any(axis="columns")
        )
        spt_table = spt_table[gives_something].copy()
        if spt_table.empty:
            spt_table = pd.DataFrame(columns=desired_ispt_columns)
            warnings.warn(
                f"No SPT ISPT_MAIN or ISPT_NVAL values found in {report}, creating empty SPT measurements"
            )
    return spt_table, increment_rows


def _hole(cell: object) -> str:
    """Give the hole of an SPT row as the matching of holes compares it.

    Parameters
    ----------
    cell : object
        The row's cell of ``LOCA_ID`` or ``HOLE_ID``.

    Returns
    -------
    str
        The name without the spaces around it, in capitals; empty for an
        empty or missing cell.
    """
    return "" if pd.isna(cell) else str(cell).strip().upper()  # ty: ignore[invalid-argument-type]


def _number_or_none(cell: object) -> float | None:
    """Give a cell of a test that holds a number, or None for a missing one."""
    return None if pd.isna(cell) else float(cell)  # ty: ignore[invalid-argument-type]


def _what_it_states(test: pd.Series) -> tuple[object, ...]:
    """Give the values of a test that the database stores, its texts aside.

    Parameters
    ----------
    test : pd.Series
        A test of the borehole, with the columns of :func:`_spt_table`.

    Returns
    -------
    tuple[object, ...]
        The N value and the refusal that the database gives the test (see
        :func:`geotech_extract.borehole.counts.reconcile`, of the cells as
        the result of the borehole holds them), the blows and the length of
        the main drive that its increments give, and its energy ratio; each
        None where the test does not state it. The cells of the test as
        written (``ISPT_MAIN``, ``ISPT_NVAL``, ``ISPT_REP``) are not among
        them.
    """
    blows = _number_or_none(test.get("main_drive_blows"))
    count = counts.reconcile(
        _cell_as_written(test.get("ISPT_MAIN")),
        _cell_as_written(test.get("ISPT_NVAL")),
        _cell_as_written(test.get("ISPT_REP")),
        _cell_as_written(test.get("outcome")),
        None if blows is None else int(blows),
    )
    return (
        count.n_value,
        count.refusal,
        blows,
        _number_or_none(test.get("main_drive_penetration_mm")),
        _number_or_none(test.get("energy_ratio_percent")),
    )


def _states_all_of(test: tuple[object, ...], other: tuple[object, ...]) -> bool:
    """Say whether a test states each value that another states, and the same.

    Parameters
    ----------
    test, other : tuple[object, ...]
        The values of two tests (see :func:`_what_it_states`).

    Returns
    -------
    bool
        Whether each value that ``other`` states, ``test`` states the same.
    """
    return all(
        theirs is None or theirs == mine
        for mine, theirs in zip(test, other, strict=True)
    )


def _each_test_once(spt_table: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Keep one row of a test that the file writes as several rows.

    Some files write one test as two rows at one hole and one depth: a
    whole row (the blows by increment, the totals, the result reported
    with its N value) and a remnant (the same N value, the reported result
    cut short), the depth ``6.00`` in one and ``6`` in the other.

    Parameters
    ----------
    spt_table : pd.DataFrame
        The tests of the record's borehole, with the columns of
        :func:`_spt_table`.

    Returns
    -------
    tuple[pd.DataFrame, int]
        The tests, in their order, where those of one place are one test,
        that one alone. A place is the tests of one hole (a row whose hole
        is empty is of no hole the file names) at one depth, read as the
        number it is stored as; a test without a depth is in no place. The
        tests of a place are one test where one of them states every value
        that any of them states (see :func:`_what_it_states`) and no two of
        them state a value differently: that one is kept, of several such
        the first. No cell of one row goes into another's test. In every
        other case each test of the place is kept. Then how many rows were
        left out.
    """
    location = location_column(spt_table)
    places: dict[tuple[str, float], list[int]] = {}
    for at, (_label, test) in enumerate(spt_table.iterrows()):
        depth = _depth(test.get("Depth"))
        if depth is None or not math.isfinite(depth):
            continue
        hole = "" if location is None else _hole(test.get(location))
        places.setdefault((hole, depth), []).append(at)
    left_out: set[int] = set()
    for rows in places.values():
        if len(rows) < 2:
            continue
        stated = [_what_it_states(spt_table.iloc[at]) for at in rows]
        # The first test that states each value that any test of the place
        # states, and states it as they do, is kept.
        kept = next(
            (
                place
                for place, values in enumerate(stated)
                if all(_states_all_of(values, other) for other in stated)
            ),
            None,
        )
        if kept is None:
            continue
        left_out.update(at for place, at in enumerate(rows) if place != kept)
    if not left_out:
        return spt_table, 0
    stays = [at not in left_out for at in range(len(spt_table))]
    return spt_table[stays].copy(), len(left_out)


def _geology(
    tables: dict[str, pd.DataFrame],
    geology_columns: list[str],
    investigation_id: str | None,
    diagnostics: LocaDiagnostics,
    density_related_keywords: Sequence[str],
) -> tuple[pd.DataFrame, list[results.DensityLayer]]:
    """Read the soil types and the density terms of the record's borehole.

    Parameters
    ----------
    tables : dict[str, pd.DataFrame]
        The groups of the file.
    geology_columns : list[str]
        The columns of the geology that are kept (see :func:`_columns`).
    investigation_id : str or None
        The borehole's InvestigationId.
    diagnostics : LocaDiagnostics
        The matching of the file's boreholes.
    density_related_keywords : Sequence[str]
        Lowercase words that mark a density description.

    Returns
    -------
    tuple[pd.DataFrame, list[results.DensityLayer]]
        The layers, with ``top_depth``, ``bottom_depth`` and the soil types
        that ``GEOL_DESC`` and ``GEOL_NAME`` name as ``soil_types``; and the
        density terms of each layer (see :func:`_density_layers`). Both
        without rows where the file has no ``GEOL`` group.
    """
    # Initialize geology table
    geology_table = pd.DataFrame(columns=geology_columns)
    density_layers: list[results.DensityLayer] = []

    # Try to extract geology data if GEOL table exists
    if tables.get("GEOL") is not None:
        geol_df = _one_row_a_layer(
            _data_rows(
                tables["GEOL"][["HEADING", *geology_columns]],
                investigation_id,
                diagnostics,
            ).drop(columns="HEADING")
        )

        # Rename columns, including GEOL_BASE if it exists
        rename_dict = {"GEOL_TOP": "top_depth", "GEOL_DESC": "soil_types"}
        if "GEOL_BASE" in geol_df.columns:
            rename_dict["GEOL_BASE"] = "bottom_depth"
        geology_table = geol_df.rename(columns=rename_dict)

        # Extract soil types from GEOL_DESC
        geology_table["soil_types"] = geology_table["soil_types"].apply(
            extract_soil_report,
        )

        # If GEOL_NAME exists, also extract soil types from it and combine with GEOL_DESC results
        if "GEOL_NAME" in geology_table.columns:

            def extract_from_both(
                desc_soil_types: set[str], geol_name: Any
            ) -> set[str]:
                """Extract soil types from both GEOL_DESC and GEOL_NAME."""
                # Start with soil types from GEOL_DESC
                combined_soil_types = (
                    desc_soil_types.copy() if desc_soil_types else set()
                )

                # Also extract from GEOL_NAME if it exists and is not empty
                if pd.notna(geol_name) and str(geol_name).strip():
                    name_soil_types = extract_soil_report(str(geol_name))
                    combined_soil_types.update(name_soil_types)

                return combined_soil_types

            # Combine soil types from both columns
            geology_table["soil_types"] = geology_table.apply(
                lambda row: extract_from_both(
                    row["soil_types"], row.get("GEOL_NAME", "")
                ),
                axis=1,
            )

        density_layers = _density_layers(geol_df, density_related_keywords)
    return geology_table, density_layers


def _one_row_a_layer(geol_df: pd.DataFrame) -> pd.DataFrame:
    """Keep one row of each layer that a file writes more than once.

    Parameters
    ----------
    geol_df : pd.DataFrame
        The layers of the record's borehole, with the columns of the file.

    Returns
    -------
    pd.DataFrame
        The rows, in their order, without those that repeat an earlier row
        in its top, its bottom (as numbers) and its words (``GEOL_DESC`` and
        ``GEOL_NAME`` as written): nothing in two such rows says two layers,
        and they cannot be told apart. Rows of one stretch with other words
        are all kept.
    """
    if geol_df.empty:
        return geol_df
    words = [
        geol_df[column].map(lambda cell: None if pd.isna(cell) else str(cell))
        for column in ("GEOL_DESC", "GEOL_NAME")
        if column in geol_df.columns
    ]
    identity = pd.DataFrame(
        {
            "top": geol_df["GEOL_TOP"].map(_depth),
            "bottom": geol_df["GEOL_BASE"].map(_depth)
            if "GEOL_BASE" in geol_df.columns
            else None,
            **{f"words{place}": column for place, column in enumerate(words)},
        },
        index=geol_df.index,
    )
    repeated = identity.astype(str).duplicated(keep="first").to_numpy()
    return geol_df[~repeated]


def _depth(value: object) -> float | None:
    """Read the depth of a layer: the number its text gives, or None."""
    try:
        if value is not None and str(value).strip():
            return float(str(value).strip())
    except (ValueError, TypeError):
        pass
    return None


def _density_layers(
    geol_df: pd.DataFrame, density_related_keywords: Sequence[str]
) -> list[results.DensityLayer]:
    """Find the density terms of each layer.

    Parameters
    ----------
    geol_df : pd.DataFrame
        The layers of the record's borehole, with the columns of the file.
    density_related_keywords : Sequence[str]
        Lowercase words that mark a density description.

    Returns
    -------
    list[results.DensityLayer]
        A row for each term of each layer whose top is a number, with its
        top and bottom as :func:`_depth` reads them (None where that is not
        a number; a number that is not finite is kept here, and the result
        does not hold it, see :func:`_result_of`) and the term, read from
        ``GEOL_DESC`` or, where that is empty, from ``GEOL_NAME``; a term
        once for each row of the file, however often its description names
        it.
    """
    # Extract density measurements from GEOL descriptions
    # Use GEOL_DESC if available, otherwise try GEOL_NAME
    density_rows = []
    for _idx, row in geol_df.iterrows():
        description = row.get("GEOL_DESC", "")
        # If GEOL_DESC is empty, try GEOL_NAME as fallback
        if (
            not description or pd.isna(description) or str(description).strip() == ""
        ) and "GEOL_NAME" in row:
            description = row.get("GEOL_NAME", "")
        top_depth = row.get("GEOL_TOP", None)

        # Try to get bottom depth if GEOL_BASE exists
        bottom_depth = None
        if "GEOL_BASE" in geol_df.columns:
            bottom_depth = row.get("GEOL_BASE", None)

        # Extract density keywords (with modifiers like "very", "high", etc.)
        density_keywords = _extract_density_from_description(
            description, density_related_keywords
        )

        # Try to convert depths to float
        top_depth_float = _depth(top_depth)
        bottom_depth_float = _depth(bottom_depth)

        # Only add density rows if we have a valid top_depth (required field)
        if top_depth_float is not None:
            # Create rows for density keywords
            for density_keyword in density_keywords:
                density_rows.append(
                    results.DensityLayer(
                        top_depth_m=top_depth_float,
                        bottom_depth_m=bottom_depth_float,
                        density_term=density_keyword,
                    )
                )
    return density_rows


def _first_diameter(
    tables: dict[str, pd.DataFrame],
    group: str,
    investigation_id: str | None,
    diagnostics: LocaDiagnostics,
) -> float | None:
    """Give the first diameter of the record's borehole in a group.

    Parameters
    ----------
    tables : dict[str, pd.DataFrame]
        The groups of the file.
    group : str
        ``HDIA`` for the borehole's diameters, ``CDIA`` for its casing's;
        the diameter is the group's ``<group>_DIAM``.
    investigation_id : str or None
        The borehole's InvestigationId.
    diagnostics : LocaDiagnostics
        The matching of the file's boreholes.

    Returns
    -------
    float or None
        The first diameter that is a number and not 0; None if there is
        none or the file has no such group.
    """
    if tables.get(group) is None:
        return None
    rows = _data_rows(tables[group], investigation_id, diagnostics)
    return _first_numeric_value(rows, f"{group}_DIAM", allow_zero=False)


def _efficiency_in_text(report: Path, data: bytes | None) -> float | None:
    """Find the hammer efficiency in the text of an AGS file.

    Parameters
    ----------
    report : Path
        The file, read again only if ``data`` is None, and named in a
        warning.
    data : bytes or None
        The content of the file, as read.

    Returns
    -------
    float or None
        The percentage, not 0, nearest the label of the hammer's efficiency
        if it stands within ``_FIGURE_WITHIN_OF_LABEL`` characters of it;
        else None, and None with a warning if the text cannot be read.
    """
    efficiency = None
    try:
        report_data = report.read_bytes() if data is None else data
        encoding = chardet.detect(report_data)["encoding"]
        # Where no encoding is detected, the text is read as the reader of
        # the tables reads it then: UTF-8, a replacement for each byte that
        # is not.
        report_text = (
            report_data.decode(encoding)
            if encoding
            else report_data.decode("utf-8", errors="replace")
        )

        if efficiencies := list(re.finditer(RATIO_RE, report_text)):
            efficiencies = [m for m in efficiencies if float(m.group(1)) != 0]
            label = hammer_label(report_text)
            if label and (nearest := nearest_percentage(efficiencies, label)):
                figure, distance_from_the_label = nearest
                # The figure stands beside its label or, when the text is
                # continued on the next line of the file, a line away. A
                # percentage farther off is not the hammer's.
                if distance_from_the_label <= _FIGURE_WITHIN_OF_LABEL:
                    efficiency = figure
    except Exception as e:
        warnings.warn(f"Could not extract efficiency from {report}: {e}")
    return efficiency


def _as_written(cells: Sequence[object]) -> str:
    """Write the cells of a test's increments on one line.

    Parameters
    ----------
    cells : Sequence[object]
        The cells of the increments of one test, in order.

    Returns
    -------
    str
        The cells joined with commas, without the empty ones after the
        last increment driven.
    """
    written = [
        "" if pd.isna(cell) else str(cell).strip()  # ty: ignore[invalid-argument-type]
        for cell in cells
    ]
    while written and not written[-1]:
        written.pop()
    return ",".join(written)


TEST_AS_WRITTEN_COLUMNS = (
    "main_as_written",
    "nval_as_written",
    "reported_as_written",
    "increment_blows",
    "increment_penetrations_mm",
    "main_drive_blows",
    "main_drive_penetration_mm",
    "outcome",
    "energy_ratio_percent",
)
"""The columns that keep each SPT as its file writes it, beside the totals
that are stored: the cells of ``ISPT_MAIN``, ``ISPT_NVAL`` and ``ISPT_REP``
before any correction; the blows and penetrations by increment (each in
its own place, where the file has them in each other's columns), what they
say of the main drive and the outcome they give
(:mod:`geotech_extract.borehole.increments`), all empty for a test without
increments; and the test's own ``ISPT_ERAT``."""


def _cell_as_written(cell: object) -> str | None:
    """Give a cell as the file writes it, or None for an empty one.

    Parameters
    ----------
    cell : object
        A cell of a table of the file.

    Returns
    -------
    str or None
        The text of the cell without the spaces around it; None if the
        cell is missing or empty.
    """
    if pd.isna(cell):  # ty: ignore[invalid-argument-type]
        return None
    return str(cell).strip() or None


def _as_the_file_writes_them(
    tests: Sequence[pd.Series],
    cells: Sequence[tuple[Sequence[object], Sequence[object]]],
    drives: Sequence[increments.Drive | None],
) -> dict[str, list[Any]]:
    """Gather what each SPT of a borehole is in its file, before any correction.

    Parameters
    ----------
    tests : Sequence[pd.Series]
        The SPT rows of one borehole, with the columns of the file.
    cells : Sequence[tuple[Sequence[object], Sequence[object]]]
        The blows and the penetrations by increment of each test.
    drives : Sequence[increments.Drive | None]
        What the increments of each test say (see
        :func:`geotech_extract.borehole.increments.read_drive`).

    Returns
    -------
    dict[str, list[Any]]
        The values of each column of ``TEST_AS_WRITTEN_COLUMNS``, one for
        each test in order.
    """
    kept: dict[str, list[Any]] = {name: [] for name in TEST_AS_WRITTEN_COLUMNS}
    for test, (blows, penetrations), drive in zip(tests, cells, drives, strict=True):
        ratio = pd.to_numeric(test.get("ISPT_ERAT"), errors="coerce")
        kept["main_as_written"].append(_cell_as_written(test.get("ISPT_MAIN")))
        kept["nval_as_written"].append(_cell_as_written(test.get("ISPT_NVAL")))
        kept["reported_as_written"].append(_cell_as_written(test.get("ISPT_REP")))
        kept["increment_blows"].append(
            None if drive is None else _as_written(blows) or None
        )
        kept["increment_penetrations_mm"].append(
            None if drive is None else _as_written(penetrations) or None
        )
        kept["main_drive_blows"].append(None if drive is None else drive.main_blows)
        kept["main_drive_penetration_mm"].append(
            None if drive is None else drive.main_penetration_mm
        )
        kept["outcome"].append(None if drive is None else drive.outcome)
        kept["energy_ratio_percent"].append(
            None if pd.isna(ratio) or ratio == 0 else float(ratio)
        )
    return kept


def _drive_of_the_test(
    test: pd.Series,
    blows: Sequence[object],
    penetrations: Sequence[object],
    exchanged: bool,
) -> increments.Drive | None:
    """Read what the increments of one SPT say, with what its file states of it.

    Parameters
    ----------
    test : pd.Series
        The SPT row, with the columns of the file.
    blows, penetrations : Sequence[object]
        The cells of the test's increments, each in its place.
    exchanged : bool
        Whether the file writes the two in each other's columns.

    Returns
    -------
    increments.Drive or None
        What the increments say (see
        :func:`geotech_extract.borehole.increments.read_drive`); None for a
        test without increments. Then, in this order: a main drive read as
        stopped short, which the file gives as complete in one of two forms,
        is read as the file states it (see
        :func:`geotech_extract.borehole.increments.complete_as_the_file_states`);
        and a main drive read as complete beside words of refusal is read as
        the words say where they give a length that it stopped short (see
        :func:`geotech_extract.borehole.increments.short_by_a_stated_length`)
        or a count above the 50 blows it took (see
        :func:`geotech_extract.borehole.increments.stopped_at_50`), and not
        read where they give 50 or more beside fewer blows (see
        :func:`geotech_extract.borehole.increments.count_not_told`).
    """
    drive = increments.read_drive(blows, penetrations)
    as_stated = increments.complete_as_the_file_states(
        test.get("ISPT_SEAT", ""),
        test.get("ISPT_MAIN", ""),
        test.get("ISPT_NVAL", ""),
        test.get("ISPT_NPEN", ""),
        test.get("ISPT_REP", ""),
        blows,
        penetrations,
        exchanged,
        drive,
    )
    if as_stated is not None:
        drive = as_stated
    words = _cell_as_written(test.get("ISPT_REP"))
    if words is None or not counts.says_refused(words):
        return drive
    as_the_words_say = (
        increments.short_by_a_stated_length(words, blows, penetrations, drive)
        or increments.stopped_at_50(words, penetrations, drive)
        or increments.count_not_told(words, blows, drive)
    )
    if as_the_words_say is not None:
        drive = as_the_words_say
    return drive


def _with_counts_from_increments(
    ispt_df: pd.DataFrame,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Give the SPTs of a borehole the totals that their increments give.

    Parameters
    ----------
    ispt_df : pd.DataFrame
        The SPT rows of one borehole, with the columns of the file.

    Returns
    -------
    tuple[pd.DataFrame, list[dict[str, Any]]]
        The rows, where a test that has neither ``ISPT_MAIN`` nor
        ``ISPT_NVAL`` but has increments (``ISPT_INC1`` to ``ISPT_INC6``)
        has gained the blows of its main drive as ``ISPT_MAIN`` and, if the
        main drive went its whole 300 mm, as ``ISPT_NVAL`` (see
        :func:`geotech_extract.borehole.increments.read_drive`), the blows
        and the penetrations each in its place where the file writes them
        in each other's columns (see
        :func:`geotech_extract.borehole.increments.in_their_places`, and
        :func:`geotech_extract.borehole.increments.exchanged_by_the_totals`
        for a test of a borehole whose other tests are mostly written so).
        An ``ISPT_MAIN`` that is not the blows of the main drive, as the
        increments show, is replaced by them, and emptied where they cannot
        be read: in a borehole whose totals count increments or are lengths
        (see :func:`geotech_extract.borehole.increments.counts_increments`
        and :func:`geotech_extract.borehole.increments.are_lengths`), and
        in a test whose total is the first half of its main drive (see
        :func:`geotech_extract.borehole.increments.is_half_of_the_main_drive`).
        A main drive read as stopped short whose file gives it as complete
        in one of two forms (see
        :func:`geotech_extract.borehole.increments.complete_as_the_file_states`)
        is read as complete. A main drive read as complete beside words of
        refusal (see :func:`geotech_extract.borehole.counts.says_refused`)
        is read as stopped short where the words give a length short of it
        (see :func:`geotech_extract.borehole.increments.short_by_a_stated_length`),
        and as stopped at 50 blows where they put a count of exactly 50
        above 50 (see :func:`geotech_extract.borehole.increments.stopped_at_50`);
        it is not read where they give 50 or more beside fewer blows (see
        :func:`geotech_extract.borehole.increments.count_not_told`).
        An ``ISPT_MAIN`` of 0 is emptied where the test was refused (see
        :func:`geotech_extract.borehole.increments.is_zero_for_a_refusal`),
        and the test's ``ISPT_REP`` is then
        :data:`geotech_extract.borehole.results.REFUSED`.
        An ``ISPT_NVAL`` that the file gives is kept. Every row has gained
        the columns of ``TEST_AS_WRITTEN_COLUMNS``: what the test is in the
        file, before any of this. Then a row of the report for each test
        that was given a total or lost one, without the record and the file.
    """
    ispt_df = ispt_df.copy()
    # The rows are gone through by their place: two rows can have one label.
    tests = [test for _label, test in ispt_df.iterrows()]
    # A file that gives its blows in the columns of the penetrations, and
    # the penetrations in those of the blows, is read with each in its place
    # (see :func:`geotech_extract.borehole.increments.in_their_places`).
    placed = [
        increments.in_their_places(
            [test.get(f"ISPT_INC{place}", "") for place in range(1, 7)],
            [test.get(f"ISPT_PEN{place}", "") for place in range(1, 7)],
        )
        for test in tests
    ]
    # A test whose lengths are not 75 or 150 in every increment is told by
    # the file's totals, where most of the borehole's other tests are
    # written so.
    written_so = [exchanged for _blows, _penetrations, exchanged in placed]
    for at, (test, (blows, penetrations, exchanged)) in enumerate(
        zip(tests, placed, strict=True)
    ):
        others = written_so[:at] + written_so[at + 1 :]
        if (
            not exchanged
            and 2 * sum(others) > len(others)
            and increments.exchanged_by_the_totals(
                test.get("ISPT_SEAT", ""),
                test.get("ISPT_MAIN", ""),
                test.get("ISPT_NVAL", ""),
                blows,
                penetrations,
            )
        ):
            placed[at] = (penetrations, blows, True)
    cells = [(blows, penetrations) for blows, penetrations, _exchanged in placed]
    # What the increments of each test say, with what its file states of it,
    # read once for every rule below.
    drives = [
        _drive_of_the_test(test, blows, penetrations, exchanged)
        for test, (blows, penetrations, exchanged) in zip(tests, placed, strict=True)
    ]
    as_the_file_writes_them = _as_the_file_writes_them(tests, cells, drives)
    of_the_borehole = None
    if increments.counts_increments(
        [
            (test.get("ISPT_SEAT", ""), test.get("ISPT_MAIN", ""), blows, drive)
            for test, (blows, _penetrations), drive in zip(
                tests, cells, drives, strict=True
            )
        ]
    ):
        of_the_borehole = increments.MAIN_COUNTS_INCREMENTS
    elif increments.are_lengths([test.get("ISPT_SEAT", "") for test in tests]):
        of_the_borehole = increments.MAIN_IS_A_LENGTH
    rows = []
    for at, (test, (blows, penetrations)) in enumerate(zip(tests, cells, strict=True)):
        main_in_file = _row_value_or_none(test, "ISPT_MAIN")
        nval_in_file = _row_value_or_none(test, "ISPT_NVAL")
        if main_in_file is not None and of_the_borehole is not None:
            reason = of_the_borehole
        elif increments.is_half_of_the_main_drive(main_in_file, blows):
            reason = increments.MAIN_IS_HALF
        elif increments.is_zero_for_a_refusal(
            main_in_file, nval_in_file, test.get("ISPT_REP", ""), blows, drives[at]
        ):
            reason = increments.MAIN_IS_ZERO_FOR_A_REFUSAL
        elif main_in_file is None and nval_in_file is None:
            reason = increments.NO_TOTALS
        else:
            continue
        drive = drives[at]
        if drive is None and reason == increments.NO_TOTALS:
            continue
        if drive is None:
            drive = increments.Drive(None, None, None, increments.NO_INCREMENTS)
        # A total that is not the blows of the main drive is not stored,
        # whether or not the increments give them. A total the file has no
        # column for gets one only when a test is given it, empty for the
        # others as a column the file lacks is: a table that this function
        # gives nothing is left as it was.
        totals = {
            "ISPT_MAIN": drive.main_blows,
            "ISPT_NVAL": drive.n_value if nval_in_file is None else None,
        }
        if reason != increments.NO_TOTALS and drive.main_blows is None:
            ispt_df.iloc[at, ispt_df.columns.get_loc("ISPT_MAIN")] = ""
        if reason == increments.MAIN_IS_ZERO_FOR_A_REFUSAL:
            # The 0 tells that the test was refused: the count is made with
            # that knowledge (see :func:`geotech_extract.borehole.counts.reconcile`).
            # What the file reports stays in ``reported_as_written``.
            if "ISPT_REP" not in ispt_df.columns:
                ispt_df["ISPT_REP"] = pd.NA
            ispt_df.iloc[at, ispt_df.columns.get_loc("ISPT_REP")] = REFUSED
        for total, value in totals.items():
            if value is None:
                continue
            if total not in ispt_df.columns:
                ispt_df[total] = pd.NA
            ispt_df.iloc[at, ispt_df.columns.get_loc(total)] = str(value)
        depth = pd.to_numeric(test.get("ISPT_TOP"), errors="coerce")
        rows.append(
            {
                "depth_m": None if pd.isna(depth) else float(depth),
                "reason": reason,
                "ISPT_MAIN_in_file": main_in_file,
                "ISPT_NVAL_in_file": nval_in_file,
                "increment_blows": _as_written(blows),
                "increment_penetrations_mm": _as_written(penetrations),
                "main_drive_blows": drive.main_blows,
                "main_drive_penetration_mm": drive.main_penetration_mm,
                "n_value": drive.n_value,
                "outcome": drive.outcome,
            }
        )
    for name, values in as_the_file_writes_them.items():
        ispt_df[name] = pd.Series(values, index=ispt_df.index, dtype=object)
    return ispt_df, rows


RATIO_RE = re.compile(r"(\d{1,3}(\.\d+)?)\s*%")
# How far from the label of a hammer efficiency, in characters, its figure may
# stand in the text of an AGS file. In the source data the figure is within
# 40 characters of the label, but for one file where it is 141 away.
_FIGURE_WITHIN_OF_LABEL = 200


def process_borehole_no_exceptions(
    borehole_file_tuple: tuple[int, Path, str | None],
    parameters: BoreholeParameters,
) -> tuple[BoreholeProcessingResult | None, dict[str, Any]]:
    """Process a borehole report while suppressing exceptions.

    Parameters
    ----------
    borehole_file_tuple : tuple[int, Path, str | None]
        A tuple containing (borehole_id, file_path, investigation_id), the
        last as :func:`investigation_names` gives it.
    parameters : BoreholeParameters
        The density keywords to look for and the bounds of an accepted
        groundwater level.

    Returns
    -------
    tuple[BoreholeProcessingResult | None, dict[str, Any]]
        Aggregated borehole output containing both the SPT report and its
        logging metadata, or None if an exception occurs; and the file's
        row of the extraction status, all zeros for a file that failed.

    """

    borehole_id, report, investigation_id = borehole_file_tuple
    try:
        result = process_borehole(borehole_id, report, investigation_id, parameters)
    except Exception as e:
        warnings.warn(f"Failed to process {report}: {e}")
        # Nothing was extracted from a file that failed.
        return None, _status(borehole_id, report.name, *[False] * 6)
    return result, result.status


def _write_status(warnings_dir: Path, statuses: Sequence[dict[str, Any]]) -> None:
    """Write the extraction status of every file mined, in one file.

    Parameters
    ----------
    warnings_dir : Path
        The folder that receives ``all_spt_ags_extraction_status.csv``.
    statuses : Sequence[dict[str, Any]]
        The row of each file (see :func:`_status`). Without any, no file
        is written.
    """
    if not statuses:
        return
    status_df = pd.DataFrame(list(statuses), columns=pd.Index(STATUS_COLUMNS))
    status_df.sort_values(by=["nzgd_id", "file_name"], inplace=True, ignore_index=True)
    with atomic_path(warnings_dir / "all_spt_ags_extraction_status.csv") as temporary:
        status_df.to_csv(temporary, index=False)


def _row_value_or_none(row: pd.Series, col: str) -> Any:
    """Return the value of a column from a row, or None if it is missing or empty.

    Parameters
    ----------
    row : pd.Series
        A row from a pandas DataFrame, typically obtained via ``iterrows()``.
    col : str
        The column name to look up in ``row``.

    Returns
    -------
    Any
        The value at ``row[col]`` if the column is present, the value is not
        null (``pd.isna``), and the value is not an empty string.
        Returns ``None`` otherwise.
    """
    if col not in row or pd.isna(row[col]) or row[col] == "":
        return None
    return row[col]


def mine_borehole_log(
    input_file_tuples: list[tuple[int, Path, str | None]],
    results_dir: Path,
    log_path: Path,
    warnings_dir: Path,
    groundwater_path: Path,
    parameters: BoreholeParameters,
    increments_path: Path | None = None,
    workers: int | None = None,
) -> None:
    """Extract and consolidate borehole log data from a directory of reports.

    Parameters
    ----------
    input_file_tuples : list[tuple[int, Path, str | None]]
        List of tuples of borehole ID, path to the borehole log AGS file
        and the borehole's InvestigationId (see :func:`investigation_names`).
    results_dir : Path
        The folder of the results of the stage, where each report is
        written to a file of its own (see
        :func:`geotech_extract.borehole.results.write`).
    log_path : Path
        Path of the CSV log of location-ID matching to write, one row per
        mined file. Its parent folder is created.
    warnings_dir : Path
        The folder that receives the extraction status CSV. It is created.
    groundwater_path : Path
        Path of the CSV report of water readings to write: one row per
        reading of each mined borehole, saying whether it was adopted as the
        borehole's groundwater depth or why it was not. Its parent folder is
        created.
    parameters : BoreholeParameters
        The density keywords to look for and the bounds of an accepted
        groundwater level.
    increments_path : Path or None
        Path of the CSV report of the SPTs that were read from their blows
        by increment: what each was given. Its parent folder is created.
        None writes no such report.
    workers : int or None
        The number of worker processes; None for the pool's default.

    """
    # Ensure warnings directory exists
    warnings_dir.mkdir(parents=True, exist_ok=True)

    # Each worker process receives the parameters with its task.
    worker = partial(process_borehole_no_exceptions, parameters=parameters)
    with imap_with_progress(worker, input_file_tuples, processes=workers) as mined:
        outcomes = list(mined)
    processed = [result for result, _status in outcomes if result is not None]

    reports = [result.report for result in processed]
    log_rows = [result.log_row for result in processed]

    for report in reports:
        results.write(report, results_dir)

    log_df = pd.DataFrame(log_rows, columns=LOG_COLUMNS)
    log_df.sort_values(by=["nzgd_id", "AGS_file_name"], inplace=True, ignore_index=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(log_path) as temporary:
        log_df.to_csv(temporary, index=False)

    # Python's sort is stable, so the readings of a file stay in the order
    # they were read.
    groundwater_rows = sorted(
        (row for result in processed for row in result.groundwater_rows),
        key=lambda row: (row["nzgd_id"], row["AGS_file_name"]),
    )
    groundwater_df = pd.DataFrame(
        groundwater_rows, columns=pd.Index(groundwater.REPORT_COLUMNS)
    )
    groundwater_path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(groundwater_path) as temporary:
        groundwater_df.to_csv(temporary, index=False)

    if increments_path is not None:
        increment_rows = sorted(
            (row for result in processed for row in result.increment_rows),
            key=lambda row: (row["nzgd_id"], row["AGS_file_name"]),
        )
        # Whole numbers stay whole beside the empty cells of other rows.
        increments_df = pd.DataFrame(
            increment_rows, columns=pd.Index(increments.REPORT_COLUMNS), dtype=object
        )
        increments_path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_path(increments_path) as temporary:
            increments_df.to_csv(temporary, index=False)

    # The extraction status of every file, those that failed among them.
    _write_status(warnings_dir, [status for _result, status in outcomes])
