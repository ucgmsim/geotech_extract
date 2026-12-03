"""The text rules that both borehole miners share."""

import re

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
