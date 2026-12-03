import math

import pytest

from geotech_extract.vs30 import spt, spt_correlations

# The audit's example (sections 12 and 13): N = 20 at 5.0 m, energy ratio
# 75 %, borehole 150 mm, so N60 = 22.3125; N = 60 gives N60 = 66.9375.
# The stresses are the audit's, rounded to 3 decimals, so values agree to 0.01.
N60_EXAMPLE = 22.3125
N60_REFUSAL = 66.9375


@pytest.mark.parametrize(
    ("group", "stress_kpa", "expected"),
    [
        # Section 12; PEER report 2010/03, eq. 4.1 and Table 4.1.
        ("sand", 69.676, 209.48),
        ("silt", 61.762, 197.98),
        ("clay", 59.066, 216.82),
    ],
)
def test_brandenberg_matches_the_audits_worked_example(
    group: str, stress_kpa: float, expected: float
) -> None:
    value = spt_correlations.brandenberg_2010(N60_EXAMPLE, stress_kpa, group)
    assert value == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    ("group", "n_value", "n60", "stress_kpa", "expected"),
    [
        # Section 13; Kwak et al. (2015), eq. 1 and Table 3 (p. 1922).
        ("sand", 20, N60_EXAMPLE, 69.676, 210.23),
        ("sand", 60, N60_REFUSAL, 69.676, 290.85),
        ("clay", 60, N60_REFUSAL, 59.066, 269.67),
        ("organic", 20, N60_EXAMPLE, 6.628, 154.18),
        ("rock", 20, N60_EXAMPLE, 69.676, 255.92),
        ("fill", 20, N60_EXAMPLE, 59.066, 224.18),
        # audit_numbers_output.txt, "SPT: N=20 at depth 5.0 m".
        ("gravel", 20, N60_EXAMPLE, 74.981, 256.87),
        ("silt", 20, N60_EXAMPLE, 64.371, 214.96),
        ("clay", 20, N60_EXAMPLE, 59.066, 230.66),
    ],
)
def test_kwak_matches_the_audits_worked_examples(
    group: str, n_value: float, n60: float, stress_kpa: float, expected: float
) -> None:
    value = spt_correlations.kwak_2015(n60, n_value, stress_kpa, group)
    assert value == pytest.approx(expected, abs=0.01)


def test_kwak_at_50_takes_the_refusal_row_and_does_not_depend_on_n() -> None:
    at_50 = spt_correlations.kwak_2015(40.0, 50.0, 100.0, "sand")
    at_100 = spt_correlations.kwak_2015(90.0, 100.0, 100.0, "sand")
    below = spt_correlations.kwak_2015(40.0, 49.99, 100.0, "sand")
    assert at_50 == at_100
    assert at_50 == pytest.approx(math.exp(4.510 + 0.274 * math.log(100.0)))
    assert below != at_50


def test_kwak_below_1_takes_the_first_row() -> None:
    value = spt_correlations.kwak_2015(0.5, 0.5, 100.0, "sand")
    expected = math.exp(3.913 + 0.167 * math.log(0.5) + 0.216 * math.log(100.0))
    assert value == pytest.approx(expected)


def test_kwak_row_is_chosen_by_n_not_by_n60() -> None:
    # N = 40 is below 50 whatever its N60: the first row, with ln N60.
    value = spt_correlations.kwak_2015(70.0, 40.0, 100.0, "sand")
    expected = math.exp(3.913 + 0.167 * math.log(70.0) + 0.216 * math.log(100.0))
    assert value == pytest.approx(expected)


def test_the_tables_hold_exactly_the_groups_of_the_group_tables() -> None:
    assert set(spt_correlations.BRANDENBERG_COEFFICIENTS) == set(
        spt.BRANDENBERG_GROUP_OF.values()
    )
    assert set(spt_correlations.KWAK_COEFFICIENTS) == set(spt.KWAK_GROUP_OF.values())
    assert set(spt_correlations.KWAK_REFUSAL_COEFFICIENTS) == set(
        spt.KWAK_GROUP_OF.values()
    )


def test_the_names_of_the_correlations() -> None:
    assert spt_correlations.SPT_CORRELATIONS == ("brandenberg_2010", "kwak_2015")


@pytest.mark.parametrize("bad", [0.0, -1.0, math.nan, math.inf])
def test_a_value_that_is_not_above_0_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="N60"):
        spt_correlations.brandenberg_2010(bad, 50.0, "sand")
    with pytest.raises(ValueError, match="stress"):
        spt_correlations.brandenberg_2010(10.0, bad, "sand")
    with pytest.raises(ValueError, match="N60"):
        spt_correlations.kwak_2015(bad, 10.0, 50.0, "sand")
    with pytest.raises(ValueError, match="blow count"):
        spt_correlations.kwak_2015(10.0, bad, 50.0, "sand")
    with pytest.raises(ValueError, match="stress"):
        spt_correlations.kwak_2015(10.0, 10.0, bad, "sand")


def test_a_group_that_is_not_the_papers_is_refused() -> None:
    with pytest.raises(ValueError, match="group"):
        spt_correlations.brandenberg_2010(10.0, 50.0, "rock")
    with pytest.raises(ValueError, match="group"):
        spt_correlations.brandenberg_2010(10.0, 50.0, "Sand")
    with pytest.raises(ValueError, match="group"):
        spt_correlations.kwak_2015(10.0, 10.0, 50.0, "peat")
