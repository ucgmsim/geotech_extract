"""The table of methods: what each correlation and each Vs30 method is, and how it was checked."""

import re

from geotech_extract.vs30 import methods
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.profile import VS30_METHODS
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS

# As docs/methods/vs30.md (rule 1) says: McGann et al. (2015) was checked
# against its authors' own report, the journal paper not seen; every other
# method against its paper. The Table 4 of the paper of Brandenberg et al.
# (2010) equals Table 4.1 of their PEER report 2010/03; see the note of
# brandenberg_2010 in vs30/methods.py.
_CHECKED_AGAINST_THE_AUTHORS_REPORT = {"mcgann_2015"}

# The settings of [parameters.vs30] whose defaults a note or a range could
# state as a fact, false in a run that changes them: each with its default as
# a text would write it, and the methods it bears on.
_SETTINGS = {
    "refused_test_n_value": (r"(?<![\d.,])50(?!\d|\.\d)", SPT_CORRELATIONS),
    "max_n_value": (r"(?<![\d.,])100(?!\d|\.\d)", SPT_CORRELATIONS),
    "spt_stress_depth_offset_m": (r"0\.3048", tuple(CONE_CORRELATIONS)
                                  + SPT_CORRELATIONS + VS30_METHODS),
    "profile_ln_stddev": (r"(?<![\d.])0\.2(?!\d)", tuple(CONE_CORRELATIONS)
                          + SPT_CORRELATIONS + VS30_METHODS),
}  # fmt: skip
# Kwak et al. (2015), Table 3, split N at 50: the paper's own split, not a
# setting, which their range and note state as "under 50" and "50 or more".
_KWAKS_SPLIT = re.compile(r"under 50|50 or more")
# How far before a default its setting's name must stand.
_BESIDE = 60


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


def test_brandenberg_is_cited_by_the_journal_paper_and_the_report() -> None:
    """Soil Dyn. Earthq. Eng. 30 (2010) 1026-1035, from its first page."""
    (brandenberg,) = [m for m in methods.METHODS if m.method == "brandenberg_2010"]

    assert "at California bridge sites" in brandenberg.citation
    assert "Soil Dynamics and Earthquake Engineering 30: 1026-1035" in (
        brandenberg.citation
    )
    assert "PEER Report 2010/03" in brandenberg.citation
    assert "Table 4" in brandenberg.note
    assert "Table 4.1" in brandenberg.note


def test_no_note_or_range_states_the_default_of_a_setting_without_naming_it() -> None:
    """A setting's default is written beside its name, never alone as a fact.

    Each setting's default is searched for in the texts of the methods it bears
    on, Kwak's own split at 50 set aside; the setting's name must stand just
    before each one found. Every setting is named by some text.
    """
    texts = {
        method.method: (method.valid_range, method.note) for method in methods.METHODS
    }
    named = set()
    for setting, (default, bearing_on) in _SETTINGS.items():
        for name in bearing_on:
            for text in texts[name]:
                searched = _KWAKS_SPLIT.sub("", text)
                for found in re.finditer(default, searched):
                    before = searched[max(0, found.start() - _BESIDE) : found.start()]
                    assert setting in before, (name, setting, found.group(), text)
                    named.add(setting)
    assert named == set(_SETTINGS)


def test_the_notes_say_what_the_package_does_that_a_reader_should_know() -> None:
    """What a user of each method should know, each in the note of its method."""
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
    assert "refused_test_n_value (50 by default)" in notes["brandenberg_2010"]
    assert "max_n_value (100 by default)" in notes["brandenberg_2010"]
    assert "50 or more" in notes["kwak_2015"]
    assert "not a setting" in notes["kwak_2015"]
    assert "refused_test_n_value (50 by default)" in notes["kwak_2015"]
    assert "N = 0" in notes["kwak_2015"]
    for name in SPT_CORRELATIONS:
        assert "rod length" in notes[name], name
        assert "liners" in notes[name], name
        assert "spt_stress_depth_offset_m (0.3048 m by default)" in notes[name], name
    assert "rock-like" in notes["boore_2011"]
    for name in VS30_METHODS:
        assert "profile_ln_stddev (0.2 by default" in notes[name], name
        assert "Foster et al. 2019" in notes[name], name


def test_kwaks_model_for_no_blow_is_one_for_all_groups() -> None:
    """Kwak et al. (2015), Table 4 (p. 1925): one row for SG1 to SG7."""
    (kwak,) = [m for m in methods.METHODS if m.method == "kwak_2015"]

    assert "each for seven soil groups" not in kwak.valid_range
    assert "one model for all groups for an N of 0" in kwak.valid_range
    assert "one row for all groups" in kwak.note


def test_kwaks_model_for_no_blow_is_said_to_rest_on_a_few_borings() -> None:
    """Kwak et al. (2015), p. 1922: "Push was only encountered within a few borings"."""
    (kwak,) = [m for m in methods.METHODS if m.method == "kwak_2015"]

    assert (
        "for an N of 0 (push), a case the paper met only within a few borings "
        "(p. 1922)" in kwak.valid_range
    )


def test_a_test_with_an_n_of_0_takes_kwaks_model_and_no_brandenbergs() -> None:
    """Kwak's Table 4 is used; Brandenberg has no value at N = 0.

    Rule 4 of docs/methods/vs30.md.
    """
    notes = {method.method: method.note for method in methods.METHODS}

    assert "not used" not in notes["kwak_2015"]
    assert "Table 4" in notes["kwak_2015"]
    # Only where a sampler can sink under its own weight (the user's
    # decision of 4 December 2026); elsewhere the zero is no count.
    assert "sand, silt, clay, ash, peat or topsoil" in notes["kwak_2015"]
    assert (
        "gravel, cobbles, boulders, sandstone, siltstone, basalt, asphalt or "
        "concrete" in notes["kwak_2015"]
    )
    assert "no count" in notes["kwak_2015"]
    assert "tests_with_n_zero_not_used" in notes["kwak_2015"]
    assert (
        "no sampler sinks under its own weight: the zero is taken as no count"
        in notes["kwak_2015"]
    )
    assert "sinks so" not in notes["kwak_2015"]
    assert "N of 0" in notes["brandenberg_2010"]
    assert "left out" in notes["brandenberg_2010"]
    assert "raises its Vs30" in notes["brandenberg_2010"]


def test_the_three_vs30_methods_say_the_staircase() -> None:
    """Each reading's Vs between the midpoints; the first's from the surface."""
    notes = {method.method: method.note for method in methods.METHODS}

    for name in VS30_METHODS:
        assert "between the midpoints with its neighbours" in notes[name], name
        assert "the first from the surface" in notes[name], name
        assert "profile_top_m" in notes[name], name
        # The limits on a profile's start and gaps, and what they are for.
        assert "max_profile_start_m" in notes[name], name
        assert "max_profile_gap_m" in notes[name], name
        assert "not eligible" in notes[name], name
        assert "less reliable" in notes[name], name


def test_the_extrapolations_take_a_profile_short_of_30_m() -> None:
    """A profile at 29.6 m takes the row of 29 m (Boore 2004 and 2011, Table 2)."""
    ranges = {method.method: method.valid_range for method in methods.METHODS}

    assert "from 10 m to short of 30 m" in ranges["boore_2004"]
    assert "from 5 m to short of 30 m" in ranges["boore_2011"]


# The CPT correlations that take a stress: Robertson (2009) and Hegazy and
# Mayne (2006) directly, and the two of Andrus et al. (2007) that take the
# soil behaviour type index, which is normalised by the stresses.
_TAKE_A_STRESS = {
    "robertson_2009",
    "hegazy_mayne_2006",
    "andrus_2007_holocene",
    "andrus_2007_pleistocene",
}


def test_the_notes_of_the_correlations_that_take_a_stress_say_how_it_is_made() -> None:
    """The unit weight of a reading: Robertson and Cabal (2010), secondary sources only."""
    notes = {method.method: method.note for method in methods.METHODS}

    for name in CONE_CORRELATIONS:
        said = "Robertson and Cabal (2010)" in notes[name]
        assert said == (name in _TAKE_A_STRESS), name
    for name in _TAKE_A_STRESS:
        assert "secondary sources only" in notes[name], name
        assert "14 kN/m3" in notes[name], name


def test_the_boore_2004_row_says_what_the_paper_was_fitted_to_and_for() -> None:
    """Boore (2004), p. 594 and p. 596, read with the paper at hand."""
    (boore,) = [m for m in methods.METHODS if m.method == "boore_2004"]

    assert "not at hand" not in boore.note
    assert "cell by cell" in boore.note
    for words in ("mostly Holocene", "Pleistocene", "Mesozoic", "class C and D"):
        assert words in boore.valid_range, words
    assert "on average over many sites" in boore.valid_range


def test_the_boore_2011_row_says_what_its_authors_advise_for_soil_sites() -> None:
    """Boore, Thompson and Cadet (2011), p. 3051 and p. 3054."""
    (boore,) = [m for m in methods.METHODS if m.method == "boore_2011"]

    assert "soft sites" not in boore.note
    assert "NEHRP class E sites (Vs30 under 180 m/s)" in boore.note
    assert "NEHRP class E sites (Vs30 under 180 m/s)" in boore.valid_range
    # The 29 % is the package's computation, in a sentence of its own.
    assert "331.0 m/s" in boore.note
    assert "257.2 m/s" in boore.note
    assert "the package's own computation" in boore.note
    # The authors' preferred weighting by depth, which the package does not do.
    assert "p. 3054" in boore.note
    assert "does not weight them" in boore.note


def test_the_spt_correlations_cite_brandenbergs_journal_paper() -> None:
    from geotech_extract.vs30 import spt_correlations

    for text in (spt_correlations.__doc__, spt_correlations.brandenberg_2010.__doc__):
        assert text is not None
        words = " ".join(text.split())
        assert "Soil Dynamics and Earthquake Engineering 30: 1026-1035" in words
        assert "Table 4" in words
