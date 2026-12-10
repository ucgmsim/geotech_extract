import math

import pytest

from geotech_extract.vs30 import spt, spt_correlations

# The worked SPT example: N = 20 at 5.0 m, energy ratio 75 %, borehole 150 mm,
# so N60 = 22.3125 exactly. Its values, but the three marked below, were
# computed apart from the package, from the published equations, with N60
# rounded to two decimals, 22.31, and printed to two decimals; the package's
# own n60 does not round. The tests of those values therefore take 22.31, and
# a tolerance of 5e-5 relative. N = 60 gives N60 = 66.9375, which does not
# enter a refusal row.
N60_EXAMPLE = 22.31
N60_REFUSAL = 66.9375
ROUNDED_FIGURE_REL = 5e-5


@pytest.mark.parametrize(
    ("group", "stress_kpa", "expected"),
    [
        # Brandenberg et al. (2010), PEER report 2010/03, eq. 4.1 and Table
        # 4.1.
        ("sand", 69.676, 209.48),
        ("silt", 61.762, 197.98),
        ("clay", 59.066, 216.82),
    ],
)
def test_brandenberg_matches_the_worked_example(
    group: str, stress_kpa: float, expected: float
) -> None:
    value = spt_correlations.brandenberg_2010(N60_EXAMPLE, stress_kpa, group)
    assert value == pytest.approx(expected, rel=ROUNDED_FIGURE_REL)


@pytest.mark.parametrize(
    ("group", "n_value", "n60", "stress_kpa", "expected"),
    [
        # Kwak et al. (2015), eq. 1 and Table 3 (p. 1922).
        ("sand", 20, N60_EXAMPLE, 69.676, 210.23),
        ("sand", 60, N60_REFUSAL, 69.676, 290.85),
        ("clay", 60, N60_REFUSAL, 59.066, 269.67),
        ("organic", 20, N60_EXAMPLE, 6.628, 154.18),
        ("rock", 20, N60_EXAMPLE, 69.676, 255.92),
        ("fill", 20, N60_EXAMPLE, 59.066, 224.18),
        # The old code's own values (vs_calc), at the stresses its own unit
        # weights give (silt 17/19, gravel 19/21 kN/m3); they equal Kwak et
        # al.'s Table 3 because its coefficients do.
        ("gravel", 20, N60_EXAMPLE, 74.981, 256.87),
        ("silt", 20, N60_EXAMPLE, 64.371, 214.96),
        ("clay", 20, N60_EXAMPLE, 59.066, 230.66),
    ],
)
def test_kwak_matches_the_worked_examples(
    group: str, n_value: float, n60: float, stress_kpa: float, expected: float
) -> None:
    value = spt_correlations.kwak_2015(n60, n_value, stress_kpa, group)
    assert value == pytest.approx(expected, rel=ROUNDED_FIGURE_REL)


@pytest.mark.parametrize("group", list(spt_correlations.KWAK_COEFFICIENTS))
@pytest.mark.parametrize("n60", [0.0, 5.0])
def test_kwak_at_n_0_matches_the_worked_example(group: str, n60: float) -> None:
    # The push, N = 0, at s'v 59.066 kPa: 106.87. Kwak et al. (2015), Table 4
    # (p. 1925), the push case, one row for SG1-7: b0 4.537, b1 0, b2 0.033.
    # Whatever the group, and N60 is not taken.
    value = spt_correlations.kwak_2015(n60, 0.0, 59.066, group)
    assert value == pytest.approx(106.87, rel=ROUNDED_FIGURE_REL)


@pytest.mark.parametrize("stress_kpa", [5.0, 35.0, 180.0])
def test_kwak_at_n_0_is_table_4(stress_kpa: float) -> None:
    # Kwak et al. (2015), Table 4 (p. 1925): ln Vs = 4.537 + 0.033 ln s'v.
    expected = math.exp(4.537 + 0.033 * math.log(stress_kpa))
    value = spt_correlations.kwak_2015(0.0, 0.0, stress_kpa, "clay")
    assert value == pytest.approx(expected, rel=1e-12)


def test_kwak_at_n_0_refuses_what_it_cannot_use() -> None:
    with pytest.raises(ValueError, match="N60"):
        spt_correlations.kwak_2015(math.nan, 0.0, 50.0, "sand")
    with pytest.raises(ValueError, match="N60"):
        spt_correlations.kwak_2015(-1.0, 0.0, 50.0, "sand")
    with pytest.raises(ValueError, match="stress"):
        spt_correlations.kwak_2015(0.0, 0.0, 0.0, "sand")
    with pytest.raises(ValueError, match="group"):
        spt_correlations.kwak_2015(0.0, 0.0, 50.0, "peat")


def test_brandenberg_has_no_value_at_n60_of_0() -> None:
    # Brandenberg et al. (2010) eq. 4.1 takes ln N60: an N of 0 has none.
    with pytest.raises(ValueError, match="N60"):
        spt_correlations.brandenberg_2010(0.0, 50.0, "clay")


def test_kwak_at_50_takes_the_refusal_row_and_does_not_depend_on_n() -> None:
    at_50 = spt_correlations.kwak_2015(40.0, 50.0, 100.0, "sand")
    at_100 = spt_correlations.kwak_2015(90.0, 100.0, 100.0, "sand")
    assert at_50 == at_100
    assert at_50 == pytest.approx(math.exp(4.510 + 0.274 * math.log(100.0)), rel=1e-6)


def test_kwak_49_9_takes_the_first_row_and_50_the_refusal_row() -> None:
    # Table 3 (p. 1922), sand: first row 3.913, 0.167, 0.216; refusal row
    # 4.510, 0, 0.274.
    first = math.exp(3.913 + 0.167 * math.log(40.0) + 0.216 * math.log(100.0))
    refusal = math.exp(4.510 + 0.274 * math.log(100.0))
    assert spt_correlations.kwak_2015(40.0, 49.9, 100.0, "sand") == pytest.approx(
        first, rel=1e-6
    )
    assert spt_correlations.kwak_2015(40.0, 50.0, 100.0, "sand") == pytest.approx(
        refusal, rel=1e-6
    )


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
    with pytest.raises(ValueError, match="stress"):
        spt_correlations.kwak_2015(10.0, 10.0, bad, "sand")


@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf])
def test_kwak_refuses_an_n_that_is_not_a_number_of_0_or_more(bad: float) -> None:
    # An N of 0 is the push case of Table 4; a count below 0 is none.
    with pytest.raises(ValueError, match="blow count"):
        spt_correlations.kwak_2015(10.0, bad, 50.0, "sand")


def test_a_group_that_is_not_the_papers_is_refused() -> None:
    with pytest.raises(ValueError, match="group"):
        spt_correlations.brandenberg_2010(10.0, 50.0, "rock")
    with pytest.raises(ValueError, match="group"):
        spt_correlations.brandenberg_2010(10.0, 50.0, "Sand")
    with pytest.raises(ValueError, match="group"):
        spt_correlations.kwak_2015(10.0, 10.0, 50.0, "peat")


# Brandenberg et al. (2010), PEER 2010/03, Table 4.1, eq. 4.1: (b0, b1, b2).
BRANDENBERG_ROWS = {
    "sand": (4.045, 0.096, 0.236),
    "silt": (3.783, 0.178, 0.231),
    "clay": (3.996, 0.230, 0.164),
}
# Kwak et al. (2015), Table 3 (p. 1922), 1 <= N < 50: (b0, b1, b2).
KWAK_ROWS = {
    "rock": (3.727, 0.185, 0.293),
    "gravel": (3.840, 0.154, 0.285),
    "sand": (3.913, 0.167, 0.216),
    "silt": (3.879, 0.255, 0.168),
    "clay": (4.119, 0.209, 0.165),
    "organic": (3.980, 0.275, 0.108),
    "fill": (4.089, 0.153, 0.208),
}
# Kwak et al. (2015), Table 3 (p. 1922), N >= 50: (b0, b2); b1 is 0.
KWAK_REFUSAL_ROWS = {
    "rock": (4.892, 0.294),
    "gravel": (4.557, 0.302),
    "sand": (4.510, 0.274),
    "silt": (2.742, 0.643),
    "clay": (4.549, 0.257),
    "organic": (3.208, 0.490),
    "fill": (4.274, 0.304),
}
POINTS = [(8.0, 35.0), (30.0, 180.0)]


@pytest.mark.parametrize("group", list(BRANDENBERG_ROWS))
@pytest.mark.parametrize(("n60", "stress_kpa"), POINTS)
def test_every_row_of_brandenberg_table_4_1(
    group: str, n60: float, stress_kpa: float
) -> None:
    b0, b1, b2 = BRANDENBERG_ROWS[group]
    expected = math.exp(b0 + b1 * math.log(n60) + b2 * math.log(stress_kpa))
    value = spt_correlations.brandenberg_2010(n60, stress_kpa, group)
    assert value == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("group", list(KWAK_ROWS))
@pytest.mark.parametrize(("n60", "stress_kpa"), POINTS)
def test_every_row_of_kwak_table_3_below_50(
    group: str, n60: float, stress_kpa: float
) -> None:
    b0, b1, b2 = KWAK_ROWS[group]
    expected = math.exp(b0 + b1 * math.log(n60) + b2 * math.log(stress_kpa))
    value = spt_correlations.kwak_2015(n60, 20.0, stress_kpa, group)
    assert value == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("group", list(KWAK_REFUSAL_ROWS))
@pytest.mark.parametrize("stress_kpa", [35.0, 180.0])
def test_every_row_of_kwak_table_3_from_50(group: str, stress_kpa: float) -> None:
    b0, b2 = KWAK_REFUSAL_ROWS[group]
    expected = math.exp(b0 + b2 * math.log(stress_kpa))
    value = spt_correlations.kwak_2015(70.0, 60.0, stress_kpa, group)
    assert value == pytest.approx(expected, rel=1e-6)


def test_kwak_silt_refusal_row_matches_the_worked_example() -> None:
    # The worked example's SG4 silt at N = 60: 237.65 at 69.676 kPa (Kwak et
    # al. 2015, Table 3, the row from N = 50).
    value = spt_correlations.kwak_2015(N60_REFUSAL, 60.0, 69.676, "silt")
    assert value == pytest.approx(237.65, rel=ROUNDED_FIGURE_REL)
