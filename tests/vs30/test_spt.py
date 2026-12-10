import copy
import math

import pytest

from geotech_extract.db import shape
from geotech_extract.vs30 import spt
from tests.vs30.making import default_unit_weights, soil_log

WATER_KN_PER_M3 = 9.81


def printed(value: float) -> object:
    """A value of a worked example, computed apart from the package from the
    published equations and printed to three or four decimals: to 5e-5
    relative."""
    return pytest.approx(value, rel=5e-5)


def by_hand(value: float) -> object:
    """A value the test computes from the published equation itself."""
    return pytest.approx(value, rel=1e-6)


def soil_types_of_the_database() -> set[str]:
    """The words of the soil_type column of soil_layer_type."""
    return {
        word
        for table in shape.TABLES
        if table.name == "soil_layer_type"
        for column in table.columns
        if column.name == "soil_type"
        for word in column.words
    }


# N60


def test_n60_of_the_worked_example() -> None:
    # The worked SPT example: N = 20 at 5.0 m, an energy ratio of 75 %, a
    # borehole of 150 mm: 20 x 1.25 x 1.05 x 0.85.
    # Youd and Idriss (2001) Table 2: CE = ER/60, CB 1.05 at 150 mm, CR 0.85
    # for 4-6 m.
    assert (
        spt.n60(20, 5.0, energy_ratio_percent=75, borehole_diameter_mm=150) == 22.3125
    )


def test_n60_is_not_rounded() -> None:
    # Youd and Idriss (2001) Table 2, as in the worked example above, with
    # N = 7: 7 x 1.25 x 1.05 x 0.85 = 7.809375 (the old code rounded to
    # 7.81).
    found = spt.n60(7, 5.0, energy_ratio_percent=75, borehole_diameter_mm=150)

    assert found == by_hand(7 * 1.25 * 1.05 * 0.85)
    assert found != round(found, 2)


@pytest.mark.parametrize(
    ("depth_m", "rod_factor"),
    [
        # Youd and Idriss (2001) Table 2, p. 300, CR by rod length, taken as
        # the test's depth: < 3 m 0.75; 3-4 m 0.8; 4-6 m 0.85; 6-10 m 0.95;
        # 10-30 m 1.0, and 1.0 beyond 30 m.
        (0.0, 0.75),
        (2.99, 0.75),
        (3.0, 0.8),
        (3.99, 0.8),
        (4.0, 0.85),
        (5.99, 0.85),
        (6.0, 0.95),
        (9.99, 0.95),
        (10.0, 1.0),
        (35.0, 1.0),
    ],
)
def test_the_rod_length_factor_by_depth(depth_m: float, rod_factor: float) -> None:
    found = spt.n60(10, depth_m, energy_ratio_percent=60, borehole_diameter_mm=100)

    assert found == by_hand(10 * rod_factor)


@pytest.mark.parametrize(
    ("diameter_mm", "borehole_factor"),
    [
        # Youd and Idriss (2001) Table 2, p. 300: CB 1.0 for 65-115 mm, 1.05
        # for 150 mm, 1.15 for 200 mm. The table gives no factor between
        # these sizes, so a diameter takes the factor of the nearest of the
        # three: under 133 mm 1.0, from 133 to under 175 mm 1.05, 175 mm and
        # over 1.15.
        (50.0, 1.0),
        (115.0, 1.0),
        (132.9, 1.0),
        (133.0, 1.05),
        (150.0, 1.05),
        (174.9, 1.05),
        (175.0, 1.15),
        (200.0, 1.15),
        (250.0, 1.15),
    ],
)
def test_the_borehole_diameter_factor(
    diameter_mm: float, borehole_factor: float
) -> None:
    found = spt.n60(10, 12.0, energy_ratio_percent=60, borehole_diameter_mm=diameter_mm)

    assert found == by_hand(10 * borehole_factor)


def test_the_energy_ratio_is_taken_over_60() -> None:
    # Youd and Idriss (2001) p. 300 and Table 2: CE = ER/60.
    found = spt.n60(10, 12.0, energy_ratio_percent=45, borehole_diameter_mm=100)

    assert found == by_hand(10 * 45 / 60)


def test_an_n_of_zero_gives_zero() -> None:
    assert spt.n60(0, 5.0, energy_ratio_percent=75, borehole_diameter_mm=150) == 0.0


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ((math.nan, 5.0, 75.0, 150.0), "N"),
        ((math.inf, 5.0, 75.0, 150.0), "N"),
        ((-1.0, 5.0, 75.0, 150.0), "N"),
        ((10.0, -0.1, 75.0, 150.0), "depth"),
        ((10.0, math.nan, 75.0, 150.0), "depth"),
        ((10.0, math.inf, 75.0, 150.0), "depth"),
        ((10.0, 5.0, 0.0, 150.0), "energy ratio"),
        ((10.0, 5.0, -75.0, 150.0), "energy ratio"),
        ((10.0, 5.0, math.nan, 150.0), "energy ratio"),
        ((10.0, 5.0, math.inf, 150.0), "energy ratio"),
        ((10.0, 5.0, 75.0, 0.0), "diameter"),
        ((10.0, 5.0, 75.0, -150.0), "diameter"),
        ((10.0, 5.0, 75.0, math.nan), "diameter"),
        ((10.0, 5.0, 75.0, math.inf), "diameter"),
    ],
)
def test_n60_refuses_what_cannot_be_used(
    arguments: tuple[float, float, float, float], message: str
) -> None:
    n_value, depth_m, energy_ratio_percent, diameter_mm = arguments

    with pytest.raises(ValueError, match=message):
        spt.n60(
            n_value,
            depth_m,
            energy_ratio_percent=energy_ratio_percent,
            borehole_diameter_mm=diameter_mm,
        )


# Soil groups


def test_both_group_tables_cover_exactly_the_soil_types_of_the_database() -> None:
    assert set(spt.KWAK_GROUP_OF) == soil_types_of_the_database()
    assert set(spt.BRANDENBERG_GROUP_OF) == soil_types_of_the_database()
    assert len(soil_types_of_the_database()) == 14


def test_kwaks_groups() -> None:
    # Kwak et al. (2015) p. 1921: seven groups,
    # rock; gravel and gravelly soil; sand and sandy soil; silt; clay and
    # volcanic ash clay; organic soil and peat; surface soil and fill soil.
    assert dict(spt.KWAK_GROUP_OF) == {
        "sandstone": "rock",
        "siltstone": "rock",
        "basalt": "rock",
        "gravel": "gravel",
        "cobbles": "gravel",
        "boulders": "gravel",
        "sand": "sand",
        "silt": "silt",
        "clay": "clay",
        "ash": "clay",
        "peat": "organic",
        "topsoil": "fill",
        "asphalt": "fill",
        "concrete": "fill",
    }


def test_brandenbergs_groups() -> None:
    # Brandenberg et al. (2010), PEER report 2010/03, Table 4.1: sand, silt
    # and clay were fitted;
    # every other soil type takes clay (docs/methods/vs30.md, rule 7).
    others = soil_types_of_the_database() - {"sand", "silt"}

    assert spt.BRANDENBERG_GROUP_OF["sand"] == "sand"
    assert spt.BRANDENBERG_GROUP_OF["silt"] == "silt"
    assert {spt.BRANDENBERG_GROUP_OF[soil] for soil in others} == {"clay"}


def test_every_soil_type_is_one_a_sampler_can_sink_in_or_one_it_cannot() -> None:
    """A material added to the database later cannot fall through the rule."""
    can, cannot = spt.SAMPLER_CAN_SINK, spt.SAMPLER_CANNOT_SINK

    for soil in shape.SOIL_TYPES:
        assert (soil in can) + (soil in cannot) == 1, soil
    assert set(can) | set(cannot) == set(shape.SOIL_TYPES)
    assert len(set(can)) == len(can)
    assert len(set(cannot)) == len(cannot)


def test_the_materials_a_sampler_can_sink_in_under_its_own_weight() -> None:
    """The user's decision of 4 December 2026: Kwak's push model only there.

    Kwak et al. (2015), Table 4 (p. 1925): a test whose sampler sank with no
    blow (N = 0). No sampler sinks under its own weight through gravel
    (Kwak's gravel group: gravel, cobbles, boulders), rock, asphalt or
    concrete.
    """
    assert spt.SAMPLER_CAN_SINK == ("sand", "silt", "clay", "ash", "peat", "topsoil")
    assert spt.SAMPLER_CANNOT_SINK == (
        "gravel",
        "cobbles",
        "boulders",
        "sandstone",
        "siltstone",
        "basalt",
        "asphalt",
        "concrete",
    )
    # A borehole without a log is taken as clay, where a sampler can sink.
    assert spt.CLAY in spt.SAMPLER_CAN_SINK


def test_the_group_tables_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        spt.KWAK_GROUP_OF["fill"] = "fill"  # ty: ignore[invalid-assignment]
    with pytest.raises(TypeError):
        spt.BRANDENBERG_GROUP_OF["gravel"] = "gravel"  # ty: ignore[invalid-assignment]


def test_the_names_of_the_four_soils() -> None:
    assert (spt.SAND, spt.SILT, spt.CLAY, spt.GRAVEL) == (
        "sand",
        "silt",
        "clay",
        "gravel",
    )


# The soil type at a depth


def test_one_soil() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    assert spt.soil_type_at(1.0, layers) == ("clay", False)
    assert spt.soil_type_at(4.0, layers) == ("sand", False)


@pytest.mark.parametrize(
    ("soils", "standing"),
    [
        (("clay", "sand"), "clay"),
        (("sand", "clay"), "clay"),
        (("sand", "gravel"), "sand"),
        (("gravel", "silt", "peat"), "silt"),
        (("peat", "gravel"), "gravel"),
        (("topsoil", "silt", "clay", "boulders"), "clay"),
    ],
)
def test_a_layer_of_several_soils_takes_the_finest_of_the_four(
    soils: tuple[str, ...], standing: str
) -> None:
    layers = soil_log((0.0, soils))

    assert spt.soil_type_at(2.0, layers) == (standing, True)


@pytest.mark.parametrize(
    ("soils", "standing"),
    [
        # None of clay, silt, sand, gravel named: the first of the names in
        # alphabetical order, whatever the order given (the database keeps
        # no order of a layer's soils).
        (("siltstone", "sandstone"), "sandstone"),
        (("peat", "topsoil"), "peat"),
        (("cobbles", "basalt"), "basalt"),
        (("sandstone", "peat"), "peat"),
        (("topsoil", "concrete", "asphalt"), "asphalt"),
    ],
)
def test_a_layer_of_other_materials_takes_the_first_alphabetically(
    soils: tuple[str, ...], standing: str
) -> None:
    for given in (soils, tuple(reversed(soils))):
        assert spt.soil_type_at(2.0, soil_log((0.0, given))) == (standing, True)


def test_a_soil_named_twice_is_not_several() -> None:
    layers = soil_log((0.0, ("sand", "sand")))

    assert spt.soil_type_at(2.0, layers) == ("sand", False)


def test_below_the_last_top_is_the_last_layer() -> None:
    layers = soil_log((0.0, "clay"), (3.0, ("silt", "sand")))

    assert spt.soil_type_at(40.0, layers) == ("silt", True)


def test_above_the_first_top_is_in_no_layer() -> None:
    layers = soil_log((1.5, "sand"), (3.0, "clay"))

    assert spt.soil_type_at(1.0, layers) == (None, False)
    assert spt.soil_type_at(0.0, layers) == (None, False)


def test_a_depth_on_a_top_is_in_the_lower_layer() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    assert spt.soil_type_at(3.0, layers) == ("sand", False)
    assert spt.soil_type_at(0.0, layers) == ("clay", False)


def test_no_layers_is_no_soil() -> None:
    assert spt.soil_type_at(5.0, []) == (None, False)


def test_layers_are_taken_in_order_of_top() -> None:
    layers = soil_log((6.0, "gravel"), (0.0, "clay"), (3.0, "sand"))
    given = list(layers)

    assert spt.soil_type_at(1.0, layers) == ("clay", False)
    assert spt.soil_type_at(4.0, layers) == ("sand", False)
    assert spt.soil_type_at(7.0, layers) == ("gravel", False)
    assert layers == given


def test_layers_with_one_top_are_one_layer_naming_the_soils_of_all() -> None:
    sand_and_clay = soil_log((0.0, "gravel"), (3.0, "sand"), (3.0, "clay"))
    three = soil_log((0.0, "clay"), (3.0, ("sand", "peat")), (3.0, "gravel"))

    for layers in (sand_and_clay, list(reversed(sand_and_clay))):
        assert spt.soil_type_at(4.0, layers) == ("clay", True)
        assert spt.soil_type_at(1.0, layers) == ("gravel", False)
    for layers in (three, list(reversed(three))):
        assert spt.soil_type_at(4.0, layers) == ("sand", True)


def test_layers_with_one_top_naming_one_soil_are_not_several() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"), (3.0, "sand"))

    assert spt.soil_type_at(4.0, layers) == ("sand", False)


def test_the_soil_type_of_layers_given_once_over() -> None:
    log = soil_log((0.0, "clay"), (3.0, "sand"))

    assert spt.soil_type_at(4.0, (layer for layer in log)) == ("sand", False)


@pytest.mark.parametrize("depth_m", [-0.1, math.nan, math.inf, -math.inf])
def test_soil_type_at_refuses_a_depth_that_cannot_be_used(depth_m: float) -> None:
    with pytest.raises(ValueError, match="depth"):
        spt.soil_type_at(depth_m, soil_log((0.0, "clay")))


# Where a depth lies in the log: its layer, a gap, above or below the log

# Sand from 1 to 3 m, a gap to 5 m, clay and silt from 5 to 8 m, gravel from
# 8 to 10 m.
LOG_WITH_A_GAP = (
    spt.Layer(1.0, ("sand",), 3.0),
    spt.Layer(5.0, ("silt", "clay"), 8.0),
    spt.Layer(8.0, ("gravel",), 10.0),
)


def place(
    soil_type: str,
    *,
    of_several: bool = False,
    above_the_log: bool = False,
    in_a_gap: bool = False,
    below_the_log: bool = False,
) -> spt.PlaceInTheLog:
    return spt.PlaceInTheLog(
        soil_type,
        of_several=of_several,
        above_the_log=above_the_log,
        in_a_gap=in_a_gap,
        below_the_log=below_the_log,
    )


def test_a_layer_may_give_its_bottom() -> None:
    assert spt.Layer(1.0, ("sand",), 2.5).bottom_m == 2.5
    assert spt.Layer(1.0, ("sand",)).bottom_m is None
    # A layer of no thickness: its bottom is not below its top.
    assert spt.Layer(1.0, ("sand",), 1.0).bottom_m == 1.0


@pytest.mark.parametrize("bottom_m", [0.5, math.nan, math.inf, -math.inf])
def test_a_bottom_above_the_top_or_not_a_number_is_refused(bottom_m: float) -> None:
    with pytest.raises(ValueError, match="bottom"):
        spt.Layer(1.0, ("sand",), bottom_m)


@pytest.mark.parametrize(
    ("depth_m", "expected"),
    [
        # Above the first top: the first layer's soil.
        (0.5, place("sand", above_the_log=True)),
        (2.0, place("sand")),
        # On a layer's bottom is in that layer.
        (3.0, place("sand")),
        # Below sand's bottom and above the next top: the layer above.
        (4.0, place("sand", in_a_gap=True)),
        (5.0, place("clay", of_several=True)),
        (8.0, place("gravel")),
        (10.0, place("gravel")),
        # Below the last layer's bottom: the last layer's soil.
        (12.0, place("gravel", below_the_log=True)),
    ],
)
def test_the_place_of_a_depth_in_a_log_with_bottoms(
    depth_m: float, expected: spt.PlaceInTheLog
) -> None:
    assert spt.place_in_the_log(depth_m, LOG_WITH_A_GAP) == expected
    assert spt.place_in_the_log(depth_m, reversed(LOG_WITH_A_GAP)) == expected


def test_a_log_without_bottoms_has_no_gap_and_no_known_end() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    assert spt.place_in_the_log(2.9, layers) == place("clay")
    assert spt.place_in_the_log(40.0, layers) == place("sand")


def test_layers_with_one_top_have_the_deepest_bottom_given() -> None:
    layers = (
        spt.Layer(3.0, ("sand",), 4.0),
        spt.Layer(3.0, ("clay",), 6.0),
        spt.Layer(3.0, ("peat",)),
        spt.Layer(7.0, ("gravel",), 9.0),
    )

    # One layer from 3 to 6 m, for which clay stands: 5 m is in it, 6.5 m
    # in the gap below it.
    assert spt.place_in_the_log(5.0, layers) == place("clay", of_several=True)
    assert spt.place_in_the_log(6.5, layers) == place(
        "clay", of_several=True, in_a_gap=True
    )


def test_a_layer_whose_bottom_lies_below_the_next_top_leaves_no_gap() -> None:
    layers = (spt.Layer(0.0, ("sand",), 4.0), spt.Layer(3.0, ("clay",), 5.0))

    assert spt.place_in_the_log(3.5, layers) == place("clay")
    assert spt.place_in_the_log(6.0, layers) == place("clay", below_the_log=True)


def test_a_log_of_no_layers_has_no_place() -> None:
    with pytest.raises(ValueError, match="no layers"):
        spt.place_in_the_log(2.0, [])


@pytest.mark.parametrize("depth_m", [-0.1, math.nan, math.inf])
def test_the_place_of_a_depth_that_cannot_be_used_is_refused(depth_m: float) -> None:
    with pytest.raises(ValueError, match="depth"):
        spt.place_in_the_log(depth_m, LOG_WITH_A_GAP)


@pytest.mark.parametrize(
    ("top_m", "soils", "message"),
    [
        (-0.5, ("clay",), "top"),
        (math.nan, ("clay",), "top"),
        (math.inf, ("clay",), "top"),
        (0.0, (), "soil type"),
        (0.0, "clay", "soil type"),
        (0.0, ["clay"], "soil type"),
        (0.0, ("clay", 3), "soil type"),
    ],
)
def test_a_layer_that_cannot_be_used_is_refused(
    top_m: float, soils: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        spt.Layer(top_m, soils)  # ty: ignore[invalid-argument-type]


# The vertical effective stress at a depth


@pytest.mark.parametrize(
    ("soil", "stress_kpa"),
    [
        # The worked SPT example, with the unit weights of Brandenberg et
        # al. (2010), PEER report 2010/03, Table 3.3: N at 5.0 m, stress at
        # 5.0 + 0.3048 m, water
        # at 2.0 m. Sand 18/20: 69.676 kPa; clay 16/18: 59.066 kPa; silt
        # 19/17 (saturated below unsaturated, as the table has it): 61.762
        # kPa.
        ("sand", 69.676),
        ("clay", 59.066),
        ("silt", 61.762),
    ],
)
def test_the_stress_of_the_worked_example(soil: str, stress_kpa: float) -> None:
    found = spt.effective_stress_at_kpa(
        5.3048,
        soil_log((0.0, soil)),
        water_depth_m=2.0,
        unit_weights=default_unit_weights(),
    )

    assert found == printed(stress_kpa)


def test_no_layers_is_clay_throughout() -> None:
    found = spt.effective_stress_at_kpa(
        5.3048, [], water_depth_m=2.0, unit_weights=default_unit_weights()
    )

    # The worked SPT example: clay (16/18) gives 59.066 kPa.
    assert found == printed(59.066)


def test_a_layer_the_water_cuts_is_split_there() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    found = spt.effective_stress_at_kpa(
        5.0, layers, water_depth_m=1.5, unit_weights=default_unit_weights()
    )

    # Clay 16 kN/m3 to the water at 1.5 m, 18 from there to 3 m; sand 20
    # below the water from 3 to 5 m; less 9.81 x 3.5 of water (the layers
    # split at the water table, sigma_v summed layer by layer, u = 9.81
    # (z - gwl)).
    assert found == by_hand(16 * 1.5 + 18 * 1.5 + 20 * 2.0 - WATER_KN_PER_M3 * 3.5)


def test_water_in_a_lower_layer_cuts_that_layer() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"), (8.0, "gravel"))

    found = spt.effective_stress_at_kpa(
        9.0, layers, water_depth_m=4.0, unit_weights=default_unit_weights()
    )

    # Clay 16 above the water to 3 m; sand 18 from 3 to 4 m, 20 from 4 to
    # 8 m; gravel 17 (saturated) from 8 to 9 m; less 9.81 x 5.
    expected = 16 * 3.0 + 18 * 1.0 + 20 * 4.0 + 17 * 1.0 - WATER_KN_PER_M3 * 5.0
    assert found == by_hand(expected)


def test_water_below_the_depth_gives_no_pore_pressure() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    found = spt.effective_stress_at_kpa(
        5.0, layers, water_depth_m=10.0, unit_weights=default_unit_weights()
    )

    assert found == by_hand(16 * 3.0 + 18 * 2.0)


def test_water_at_the_surface_saturates_every_layer() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    found = spt.effective_stress_at_kpa(
        5.0, layers, water_depth_m=0.0, unit_weights=default_unit_weights()
    )

    assert found == by_hand(18 * 3.0 + 20 * 2.0 - WATER_KN_PER_M3 * 5.0)


def test_water_on_a_top_is_no_split() -> None:
    layers = soil_log((0.0, "clay"), (3.0, "sand"))

    found = spt.effective_stress_at_kpa(
        5.0, layers, water_depth_m=3.0, unit_weights=default_unit_weights()
    )

    assert found == by_hand(16 * 3.0 + 20 * 2.0 - WATER_KN_PER_M3 * 2.0)


def test_the_stress_at_the_surface_is_zero() -> None:
    found = spt.effective_stress_at_kpa(
        0.0,
        soil_log((0.0, "sand")),
        water_depth_m=0.0,
        unit_weights=default_unit_weights(),
    )

    assert found == 0.0


def test_above_the_first_top_takes_the_weight_of_the_first_layer() -> None:
    from_the_surface = spt.effective_stress_at_kpa(
        5.0,
        soil_log((0.0, "sand"), (4.0, "clay")),
        water_depth_m=1.0,
        unit_weights=default_unit_weights(),
    )
    from_two_metres = spt.effective_stress_at_kpa(
        5.0,
        soil_log((2.0, "sand"), (4.0, "clay")),
        water_depth_m=1.0,
        unit_weights=default_unit_weights(),
    )

    assert from_two_metres == from_the_surface
    assert from_two_metres == by_hand(
        18 * 1.0 + 20 * 3.0 + 18 * 1.0 - WATER_KN_PER_M3 * 4.0
    )


def test_a_layer_of_several_soils_weighs_as_the_soil_that_stands_for_it() -> None:
    weights = default_unit_weights()

    several = spt.effective_stress_at_kpa(
        6.0,
        soil_log((0.0, ("peat", "sand", "silt"))),
        water_depth_m=2.0,
        unit_weights=weights,
    )
    silt = spt.effective_stress_at_kpa(
        6.0, soil_log((0.0, "silt")), water_depth_m=2.0, unit_weights=weights
    )

    assert several == silt
    assert several == by_hand(19 * 2.0 + 17 * 4.0 - WATER_KN_PER_M3 * 4.0)


def test_the_stress_takes_layers_in_order_of_top() -> None:
    weights = default_unit_weights()
    in_order = spt.effective_stress_at_kpa(
        9.0,
        soil_log((0.0, "clay"), (3.0, "sand"), (6.0, "gravel")),
        water_depth_m=2.0,
        unit_weights=weights,
    )
    layers = soil_log((6.0, "gravel"), (3.0, "sand"), (0.0, "clay"))
    given = list(layers)

    found = spt.effective_stress_at_kpa(
        9.0, layers, water_depth_m=2.0, unit_weights=weights
    )

    assert found == in_order
    assert layers == given


def test_layers_with_one_top_weigh_as_the_soil_that_stands_for_them() -> None:
    weights = default_unit_weights()
    one_layer = spt.effective_stress_at_kpa(
        9.0,
        soil_log((0.0, "peat"), (3.0, "clay"), (6.0, "gravel")),
        water_depth_m=2.0,
        unit_weights=weights,
    )
    merged = soil_log((6.0, "gravel"), (3.0, "sand"), (0.0, "peat"), (3.0, "clay"))

    for layers in (merged, list(reversed(merged))):
        found = spt.effective_stress_at_kpa(
            9.0, layers, water_depth_m=2.0, unit_weights=weights
        )

        # Sand and clay at 3 m are one layer, for which clay stands: peat
        # 3 kN/m3 to the water at 2 m, 10 to 3 m; clay 18 below the water
        # to 6 m (sand would be 20); gravel 17 to 9 m; less 9.81 x 7.
        assert found == one_layer
        assert found == by_hand(
            3 * 2.0 + 10 * 1.0 + 18 * 3.0 + 17 * 3.0 - WATER_KN_PER_M3 * 7.0
        )


def test_a_depth_above_the_first_top_takes_the_weight_of_the_first_layer() -> None:
    found = spt.effective_stress_at_kpa(
        1.0,
        soil_log((2.0, "sand"), (4.0, "clay")),
        water_depth_m=0.5,
        unit_weights=default_unit_weights(),
    )

    # Sand 18 to the water at 0.5 m, 20 to 1 m, less 9.81 x 0.5; the clay
    # below plays no part.
    assert found == by_hand(18 * 0.5 + 20 * 0.5 - WATER_KN_PER_M3 * 0.5)


def test_water_inside_the_last_layer_cuts_it() -> None:
    found = spt.effective_stress_at_kpa(
        8.0,
        soil_log((0.0, "clay"), (3.0, "sand")),
        water_depth_m=5.0,
        unit_weights=default_unit_weights(),
    )

    # Clay 16 to 3 m; sand 18 from 3 to the water at 5 m, 20 from 5 to 8 m;
    # less 9.81 x 3.
    assert found == by_hand(16 * 3.0 + 18 * 2.0 + 20 * 3.0 - WATER_KN_PER_M3 * 3.0)


def test_the_stress_of_layers_given_once_over() -> None:
    weights = default_unit_weights()
    log = soil_log((0.0, "sand"))

    found = spt.effective_stress_at_kpa(
        5.0, (layer for layer in log), water_depth_m=10.0, unit_weights=weights
    )

    assert found == spt.effective_stress_at_kpa(
        5.0, tuple(log), water_depth_m=10.0, unit_weights=weights
    )
    assert found == by_hand(18 * 5.0)


def test_the_unit_weights_given_are_not_changed() -> None:
    weights = dict(default_unit_weights())
    given = copy.deepcopy(weights)

    spt.effective_stress_at_kpa(
        5.0, soil_log((0.0, "sand")), water_depth_m=2.0, unit_weights=weights
    )

    assert weights == given


@pytest.mark.parametrize(
    ("depth_m", "water_depth_m", "message"),
    [
        (-0.1, 2.0, "depth"),
        (math.nan, 2.0, "depth"),
        (math.inf, 2.0, "depth"),
        (5.0, math.nan, "water"),
        (5.0, math.inf, "water"),
        (5.0, -0.5, "water"),
    ],
)
def test_the_stress_refuses_a_depth_that_cannot_be_used(
    depth_m: float, water_depth_m: float, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        spt.effective_stress_at_kpa(
            depth_m,
            soil_log((0.0, "sand")),
            water_depth_m=water_depth_m,
            unit_weights=default_unit_weights(),
        )


def test_a_soil_type_without_unit_weights_is_refused() -> None:
    weights = dict(default_unit_weights())
    del weights["peat"]

    # Every soil type the log names needs its weights, even one that does
    # not stand for its layer or lies below the depth.
    for layers in (
        soil_log((0.0, "peat")),
        soil_log((0.0, ("sand", "peat"))),
        soil_log((0.0, "sand"), (10.0, "peat")),
    ):
        with pytest.raises(ValueError, match="peat"):
            spt.effective_stress_at_kpa(
                5.0, layers, water_depth_m=2.0, unit_weights=weights
            )
    with pytest.raises(ValueError, match="fill"):
        spt.effective_stress_at_kpa(
            5.0,
            soil_log((0.0, "fill")),
            water_depth_m=2.0,
            unit_weights=default_unit_weights(),
        )


def test_clay_without_unit_weights_is_refused_only_where_it_is_taken() -> None:
    weights = dict(default_unit_weights())
    del weights["clay"]

    with pytest.raises(ValueError, match="clay"):
        spt.effective_stress_at_kpa(5.0, [], water_depth_m=2.0, unit_weights=weights)
    found = spt.effective_stress_at_kpa(
        5.0, soil_log((0.0, "sand")), water_depth_m=10.0, unit_weights=weights
    )
    assert found == by_hand(18 * 5.0)
