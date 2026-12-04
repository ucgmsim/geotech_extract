"""The text rules that both borehole miners share."""

import re

import pytest

from geotech_extract.borehole import ags_miner, miner, text


def _nearest(written: str, ratio: re.Pattern[str]) -> tuple[float, int] | None:
    label = text.hammer_label(written)
    assert label is not None
    return text.nearest_percentage(list(ratio.finditer(written)), label)


def test_no_percentage_gives_nothing() -> None:
    label = text.hammer_label("Hammer energy ratio")
    assert label is not None
    assert text.nearest_percentage([], label) is None


def test_the_percentage_nearest_the_label_is_taken_with_its_distance() -> None:
    # The label "Ratio" stands at 0 to 5; 72% at 17 to 20, 81% at 25 to 28.
    written = "Ratio of hammer: 72% and 81% far"
    assert _nearest(written, ags_miner.RATIO_RE) == (72.0, 17)


def test_the_distance_is_the_larger_of_the_starts_and_the_ends() -> None:
    # The label "efficiency" stands at 10 to 20, "5%" at 0 to 2 and "100 %"
    # at 21 to 26. By their starts alone 5% is nearer (10 against 11); by
    # the larger of the two distances 100 % is (11 against 18).
    written = "5%  (SPT) efficiency 100 %"
    assert _nearest(written, ags_miner.RATIO_RE) == (100.0, 11)


def test_of_equally_near_percentages_the_first_is_taken() -> None:
    # The label stands at 4 to 14: both percentages are 11 from it.
    assert _nearest("50% efficiency 70%", ags_miner.RATIO_RE) == (50.0, 11)


def test_a_space_in_a_figure_of_a_pdf_is_left_out() -> None:
    # As "89. 9%" of NZGD ID 215925.
    assert _nearest("Hammer efficiency 89. 9%", miner.RATIO_RE) == (89.9, 11)


def test_the_soil_types_of_a_text_are_a_set_of_their_names_as_written() -> None:
    found = text.extract_soil_report("Loose silty SAND, with GRAVEL; sand (CLAY)")

    # A set the miners may add to; frozenset is not a set to `isinstance`.
    assert type(found) is set
    assert found == {"SAND", "GRAVEL"}
    assert text.extract_soil_report("") == set()


@pytest.mark.parametrize(
    ("description", "types"),
    [
        ("SILT/CLAY, firm, grey", {"SILT", "CLAY"}),
        ("Soft brown CLAY-SILT; wet", {"CLAY", "SILT"}),
        ("Interbedded SANDSTONE/mudstone", {"SANDSTONE"}),
        ("Firm CLAY,with some sand", {"CLAY"}),
        ("Grey,SILTSTONE.Very weak", {"SILTSTONE"}),
        ("1.20m to 2.40m:...SILT with clay", {"SILT"}),
        ("Weak.<br>SAND, grey", {"SAND"}),
        ("TOPSOIL(organic silt) with rootlets", {"TOPSOIL"}),
        ("Soft dark PEAT &CLAY", {"PEAT", "CLAY"}),
        ("BASALT- dark grey", {"BASALT"}),
        ("TOPSOIL- SILT with rootlets", {"TOPSOIL", "SILT"}),
        ("1.5 to 2.0 m \u2013GRAVEL", {"GRAVEL"}),
        ("1.2m\x00-\x00GRAVEL,\x00SILT\x00and\x00CLAY", {"GRAVEL", "SILT", "CLAY"}),
    ],
)
def test_a_soil_type_joined_to_its_neighbour_by_a_sign_is_read(
    description: str, types: set[str]
) -> None:
    # A slash, a hyphen or dash, a comma or stop with no space after it,
    # markup, an ampersand, a bracket after the type, or a character a PDF
    # puts for a space join the words of a description as a space does.
    assert text.extract_soil_report(description) == types


@pytest.mark.parametrize(
    ("description", "types"),
    [
        # The words before the bracket give the layer by reference or by its
        # kind, and name no soil type: the bracket gives its material.
        ("As above (Sandy GRAVEL)", {"GRAVEL"}),
        ("as above (sandy SILT)", {"SILT"}),
        ("FILL (sandy clayey SILT): brown, moist", {"SILT"}),
        ("Organic topsoil (clayey SILT); dark brown", {"SILT"}),
        # Its words in capitals change nothing.
        ("As above (SAND).", {"SAND"}),
        ("Topsoil (TOPSOIL)", {"TOPSOIL"}),
        ("Fill (SAND)", {"SAND"}),
    ],
)
def test_a_bracket_that_gives_the_material_of_a_layer_named_by_no_type_is_read(
    description: str, types: set[str]
) -> None:
    assert text.extract_soil_report(description) == types


@pytest.mark.parametrize(
    ("description", "types"),
    [
        # A bracket holds a note of the log: the unit or origin of the
        # layer, the soil that a weathered rock is recovered as.
        ("Organic SILT; dark brown (TOPSOIL)", {"SILT"}),
        ("Firm CLAY-SILT; highly plastic [PEAT]", {"CLAY", "SILT"}),
        ("Weathered SANDSTONE (SAND. Very dense, moist)", {"SANDSTONE"}),
        # Words before the bracket that name no soil type but are no
        # reference to the layer above nor its kind: a weathered rock, whose
        # bracket is the soil it is recovered as; doubt or recovery.
        ("Highly weathered mudstone; very weak (silty CLAY)", set()),
        ("No recovery (Sandy GRAVEL)", set()),
        ("Possibly FILL (sandy SILT)", set()),
        ("As above (SAND?)", set()),
        ("As above, recovered as (fine GRAVEL)", set()),
        # A label in brackets is not read, wherever it stands: it is as often
        # the name of a unit beside the log, or a note, as the layer's type.
        ("Organic silt; dark brown, moist (TOPSOIL)", set()),
        ("Silt, orange brown, stiff [ASH]", set()),
        ("[TOPSOIL]", set()),
        ("Grey silt, firm (ZETA FORMATION GRAVEL)", set()),
        ("WEATHERED MUDSTONE (SANDY GRAVEL)", set()),
        ("Weathered mudstone (SILT)", set()),
        ("Joint, 30 deg, rough, planar (SILT)", set()),
        ("Legend: (SAND)", set()),
        # Where spaces part it from the brackets it is read, as before.
        ("FILL (dense SAND with some silt)", {"SAND"}),
        ("FILL ( SAND )", {"SAND"}),
        # A word that a soil type only qualifies; a doubt; the key of a log;
        # a quoted remark; a type run into a word in lower case.
        ("Gravel in a fine to coarse SAND-sized matrix", set()),
        # Half of a type broken at the end of a line by a hyphen.
        ("Weathered SAND- STONE, weak", set()),
        ("Weathered SAND-\nSTONE, weak", set()),
        ("SILT-  STONE", set()),
        ("Weathered BASALT? fragments", set()),
        ("TS=TOPSOIL, F=FILL", set()),
        ('Core recovered as "fine to coarse GRAVEL"', set()),
        ("SANDy silt", set()),
        ("Silty Sand", set()),
    ],
)
def test_a_soil_type_that_is_no_name_of_the_layer_is_not_read(
    description: str, types: set[str]
) -> None:
    assert text.extract_soil_report(description) == types
