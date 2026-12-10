"""Tests for finding the words of a density description in a soil description."""

import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, results
from geotech_extract.parameters import BoreholeParameters


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Fine to medium SAND; grey. Very dense; moist.", ["very dense"]),
        # A word is given with what qualifies it, and once.
        ("Silty SAND, loose to medium dense, wet", ["loose to medium dense"]),
        ("sandy SILT, dense to very dense", ["dense to very dense"]),
        # The longer phrases come first, then the others in the order of
        # their length.
        (
            "GRAVEL: medium dense to dense, well compacted fill",
            ["well compacted", "medium dense", "dense"],
        ),
        ("SAND; very loose. Density index low.", ["very loose", "density index"]),
        # Spaces within a phrase are written as one.
        (
            "Medium   dense SAND with loosely packed gravel",
            ["loosely packed", "medium dense"],
        ),
        # A qualifier with a word that is not of density is not one.
        ("CLAY, firm, high plasticity", ["firm"]),
        ("PEAT; fibrous", []),
        ("", []),
        (None, []),
    ],
)
def test_the_density_words_of_a_soil_description_are_found(
    description: str | None, expected: list[str], default_parameters: BoreholeParameters
) -> None:
    assert (
        ags_miner._extract_density_from_description(
            description,  # ty: ignore[invalid-argument-type]
            default_parameters.density_related_keywords,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        # A qualifier is a word of its own, not the end of another word.
        ("Light yellow loose SAND", ["loose"]),
        ("Clover dense root mat", ["dense"]),
        ("Core recovery solid", ["solid"]),
        # Nor is a phrase of several words.
        ("Swell compacted FILL", ["compacted"]),
    ],
)
def test_a_density_word_is_not_read_from_inside_another_word(
    description: str, expected: list[str], default_parameters: BoreholeParameters
) -> None:
    assert (
        ags_miner._extract_density_from_description(
            description, default_parameters.density_related_keywords
        )
        == expected
    )


def test_a_density_word_named_twice_in_a_description_is_found_once(
    default_parameters: BoreholeParameters,
) -> None:
    assert ags_miner._extract_density_from_description(
        "Stiff CLAY with sand; stiff, moist; becoming very stiff below",
        default_parameters.density_related_keywords,
    ) == ["very stiff", "stiff"]


def test_only_the_words_given_are_looked_for() -> None:
    assert ags_miner._extract_density_from_description(
        "very dense SAND, firm", ["firm"]
    ) == ["firm"]


def test_the_patterns_of_a_set_of_words_are_built_once(
    default_parameters: BoreholeParameters,
) -> None:
    # Over a thousand patterns: building them for every description took
    # nine tenths of the time of mining an AGS file.
    words = default_parameters.density_related_keywords

    assert ags_miner._density_patterns(words) is ags_miner._density_patterns(words)


def test_a_term_that_is_no_text_is_stored_as_none() -> None:
    # Only a word of white space alone, which no packaged word is, finds such
    # a term: it is stored as an empty cell is.
    layers = pd.DataFrame(
        {"GEOL_TOP": ["1.0"], "GEOL_BASE": [""], "GEOL_DESC": ["grey SAND"]}
    )

    assert ags_miner._density_layers(layers, [" "]) == [
        results.DensityLayer(1.0, None, None)
    ]
