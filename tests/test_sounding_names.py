"""Tests of the comparison of the names of soundings."""

import pytest

from geotech_extract.sounding_names import (
    AGREES,
    CONFLICTS,
    MATCHED,
    NEUTRAL,
    ONLY,
    SOUNDING_MATCHES,
    UNMATCHED,
    sheet_relation,
    sounding_match,
    sounding_relation,
    stored_sheet_name,
)


@pytest.mark.parametrize(
    ("sheet", "investigation", "relation"),
    [
        ("SDMT18_101A", "SDMT18_101A", "agrees"),
        # One series of soundings: the first number is the series, not the sounding.
        ("SDMT18_103", "SDMT18_101A", "conflicts"),
        # A letter after the number makes another sounding.
        ("SDMT18-101", "SDMT18_101A", "conflicts"),
        ("SDMT-211-A", "sDMT211A", "agrees"),
        ("SDMT-211", "sDMT211A", "conflicts"),
        ("SDMT-211", "sDMT211", "agrees"),
        # A sheet named with a number alone is compared with the labels' numbers.
        ("1047", "Example Expressway - Sample Section [sDMT1047]", "agrees"),
        ("1079b", "Example Expressway - Sample Section [sDMT1047]", "conflicts"),
        ("1079b", "Example Expressway - Sample Section [sDMT1079B]", "agrees"),
        ("1075a", "Example Expressway - Sample Section [sDMT1079B]", "conflicts"),
        ("1047", "Example Cycle Bridge", "neutral"),
        ("402", "SDTM402", "agrees"),
        # A number of one or two digits may be the place of the sheet in its
        # workbook as well as the number of a sounding: it says nothing.
        ("2", "Site 2 CPT 5", "neutral"),
        ("12", "CPT 5", "neutral"),
        ("2a", "CPT 2A", "neutral"),
        ("SCPT-01", "sCPT1", "agrees"),
        ("SCPT7006_Seismic Data", "SCPT7007", "conflicts"),
        ("SCPT7006_Seismic Data", "SCPT7006", "agrees"),
        ("SDMT9001", "Example WWTP - SDMT9001 - (AGD744)", "agrees"),
        ("Seismic Data", "SDMT-01", "neutral"),
        ("sCPT24-24", "24-04", "neutral"),
        (None, "SDMT-01", "neutral"),
        # A number after a space is not of the label: a year, a depth.
        ("CPT12", "CPT-12 2019", "agrees"),
        # A letter that a number follows begins another label, and is no suffix.
        ("SDMT5", "SDMT5-A3", "agrees"),
        ("SDMT5", "SDMT5 A", "agrees"),
    ],
)
def test_sheet_relation(
    sheet: str | None, investigation: str | None, relation: str
) -> None:
    assert sheet_relation(sheet, investigation) == relation


@pytest.mark.parametrize(
    ("name", "other_name", "relation"),
    [
        # The names of two records are compared by the first number alone.
        ("SDMT18_103", "SDMT18_101A", "agrees"),
        ("BH-KSY-14", "BH-KSY-14A", "agrees"),
        ("BH04", "BH05", "conflicts"),
        ("1047", "Section [sDMT1079B]", "neutral"),
    ],
)
def test_the_rule_for_two_records_is_not_the_rule_for_a_sheet(
    name: str, other_name: str, relation: str
) -> None:
    assert sounding_relation(name, other_name) == relation


@pytest.mark.parametrize(
    ("name", "stored"),
    [("CPT-01", "CPT_01"), ("A-B-C", "A_B_C"), ("CPT 01", "CPT 01"), ("", "")],
)
def test_every_hyphen_of_the_name_of_a_sheet_is_stored_as_an_underscore(
    name: str, stored: str
) -> None:
    assert stored_sheet_name(name) == stored


@pytest.mark.parametrize(
    ("names", "investigation", "alone", "match"),
    [
        (["SCPT-01"], "sCPT01", False, MATCHED),
        (["SCPT-02"], "sCPT01", True, None),
        (["Seismic"], "sCPT01", True, ONLY),
        (["Seismic"], "sCPT01", False, UNMATCHED),
        (["Seismic"], None, True, ONLY),
        # The first name that says anything decides; a later one is asked
        # only where the earlier says nothing.
        (["Data", "SDMT-01"], "SDMT-01", False, MATCHED),
        (["Data", "SDMT-02"], "SDMT-01", True, None),
        (["SDMT-01", "SDMT-02"], "SDMT-01", False, MATCHED),
        (["SDMT-02", "SDMT-01"], "SDMT-01", False, None),
        (["Data", None], "SDMT-01", True, ONLY),
        (["Data", ""], "SDMT-01", False, UNMATCHED),
    ],
)
def test_a_profile_or_a_test_is_matched_by_the_first_name_that_says_whose_it_is(
    names: list[str | None], investigation: str | None, alone: bool, match: str | None
) -> None:
    assert sounding_match(names, investigation, alone=alone) == match


def test_the_words_of_a_match_are_those_the_databases_store() -> None:
    assert SOUNDING_MATCHES == ("matched", "only", "unmatched")
    assert (AGREES, CONFLICTS, NEUTRAL) == ("agrees", "conflicts", "neutral")
