"""The table of methods: what each correlation and each Vs30 method is, and how it was checked."""

import re

from geotech_extract.vs30 import methods
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.profile import VS30_METHODS
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS

# The rulings of the plan (task 8): the two methods checked against their
# authors' own report, not the journal paper; every other against its paper.
_CHECKED_AGAINST_THE_AUTHORS_REPORT = {"mcgann_2015", "brandenberg_2010"}


def test_twelve_methods_named_as_the_code_names_them_in_its_order() -> None:
    assert len(methods.METHODS) == 12
    assert [method.method for method in methods.METHODS] == [
        *CONE_CORRELATIONS,
        *SPT_CORRELATIONS,
        *VS30_METHODS,
    ]


def test_each_method_is_of_its_kind() -> None:
    kinds = {method.method: method.kind for method in methods.METHODS}

    assert {kinds[name] for name in CONE_CORRELATIONS} == {methods.CPT_TO_VS}
    assert {kinds[name] for name in SPT_CORRELATIONS} == {methods.SPT_TO_VS}
    assert {kinds[name] for name in VS30_METHODS} == {methods.VS_TO_VS30}
    assert methods.KINDS == ("cpt to vs", "spt to vs", "vs to vs30")


def test_each_method_says_what_it_was_checked_against() -> None:
    assert methods.CHECKED_AGAINST == (
        "the paper",
        "the authors' report",
        "secondary sources",
        "not checked",
    )
    for method in methods.METHODS:
        if method.method in _CHECKED_AGAINST_THE_AUTHORS_REPORT:
            assert method.checked_against == methods.THE_AUTHORS_REPORT, method.method
        else:
            assert method.checked_against == methods.THE_PAPER, method.method


def test_no_method_lacks_a_citation_a_range_or_a_note() -> None:
    for method in methods.METHODS:
        for text in (method.citation, method.valid_range, method.note):
            assert text.strip(), method.method
            assert text == text.strip(), method.method
            assert "  " not in text, method.method


def test_each_citation_names_the_year_of_the_method() -> None:
    for method in methods.METHODS:
        # The direct average is the definition of Boore (2004), eq. 1 and 2.
        named = re.search(r"\d{4}", method.method)
        year = "2004" if named is None else named.group()
        assert f"({year})" in method.citation, method.method


def test_the_notes_say_what_the_package_does_that_a_reader_should_know() -> None:
    """The points of the plan, each in the note of its method."""
    notes = {method.method: method.note for method in methods.METHODS}

    assert "Banks Peninsula loess" in notes["mcgann_2018"]
    for name in (
        "andrus_2007_holocene",
        "andrus_2007_pleistocene",
        "andrus_2007_tertiary_cooper_marl",
    ):
        assert "not chosen by geology" in notes[name], name
    assert "no limit on the stress normalisation" in notes["robertson_2009"]
    assert "1.7" in notes["hegazy_mayne_2006"]
    assert "Youd and Idriss" in notes["hegazy_mayne_2006"]
    assert "clay coefficients" in notes["brandenberg_2010"]
    assert "N = 50" in notes["brandenberg_2010"]
    assert "50 or more" in notes["kwak_2015"]
    assert "N = 0" in notes["kwak_2015"]
    for name in SPT_CORRELATIONS:
        assert "rod length" in notes[name], name
        assert "liners" in notes[name], name
        assert "0.3048 m" in notes[name], name
    assert "rock-like" in notes["boore_2011"]
    for name in VS30_METHODS:
        assert "Foster et al. 2019" in notes[name], name
