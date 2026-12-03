"""The Vs30 step against vs_calc, the module it was rewritten from.

Where the environment variable ``GEX_VS_CALC_DIR`` names the folder that
holds ``vs_calc``, these tests feed the same made-up soundings, boreholes and
profiles to the old code and to the new, and state where the two are equal
and where, and by how much, they differ: the record of what the rewrite
changed. A test that needs the old code is skipped where the variable is
unset (one that names a folder without vs_calc fails on the import). The old
code is imported here only, inside the tests, and nothing is written to its
folder; that nothing of the package imports it is checked always.

The inputs are made up, with no real data: the audit's uniform soundings A to
D (the audit of the correlations of vs_calc, 3 December 2026, section 8),
checked against the audit's own figures; and random soundings, boreholes with
logs, logs and profiles of Vs, each drawn with every one of the five seeds of
``SEEDS``. What is recorded is of three kinds:

- equal: asserted to 1e-9 relative on every input;
- different by a known amount, or by design where the difference can be
  written down: asserted as the exact relation (new / old as a function of
  the inputs) on every input;
- different by design where it cannot: asserted for each seed by robust
  statistics of a group of readings (a median; for a group of at least
  ``LEAST_GROUP_FOR_A_SHARE`` readings, a share), within bounds sized from
  the spread of the seeds' figures over 25 seeds, the five of ``SEEDS`` and
  1000 to 1019: the mean, give or take four standard deviations (at least
  0.005 for a median and 0.03 for a share), rounded outward. 30 other seeds,
  2000 to 2019 and two sets of five (101, 202, 303, 404, 505; 8675309, 1, 2,
  3, 99991), fall inside every bound. numpy does not promise the same random
  streams across its versions (NEP 19); the bounds are made to survive other
  draws, but that is not certain.

The first reading of a sounding is left out of every comparison of the CPT
correlations: the old code never sets its pore pressure (the audit, section
11), which ``test_the_first_reading_has_its_pore_pressure_only_in_the_new``
states by itself.

Two inputs the old batch left out are now used, and recorded as such: an SPT
test with an N of 0 where a sampler can sink under its own weight (sand,
silt, clay, ash, peat or topsoil, or a borehole without a log, taken as
clay), which Kwak et al. (2015) give their model for a sampler that sank
with no blow; and a CPT reading without fs, which the Cooper Marl equation
of Andrus et al. (2007) takes and the others cannot. An N of 0 in gravel,
cobbles, boulders, sandstone, siltstone, basalt, asphalt or concrete, through
which no sampler sinks under its own weight, the new code takes as no count
and leaves out (the user's decision of 4 December 2026), as the old code left
out every zero: there the two agree again, which
``test_a_zero_where_no_sampler_sinks_is_left_out_by_both_codes`` records.

The new code withholds an estimate whose profile starts deep or has a wide
gap (``max_profile_start_m``, ``max_profile_gap_m``; 4 December 2026), which
the old code never did. The comparisons here are of the correlations and of
``profile``, where no such limit acts; where an estimate of the new code is
compared, both limits are inf.

Not compared, because the old code has nothing to compare with:

- the new code refuses a depth of the water below 0 (water standing above the
  ground), which the old code took as given;
- the new code gives no value where qc is not above 0; the old batch left
  such readings out before the old code saw them, and the old correlations
  put 0.0001 in place of a qt or a Qtn not above 0;
- the new code takes qc where a reading has no u2; the old code had no such
  reading, its batch giving it readings with a u2 only (and a u2 of 0
  throughout for McGann's two correlations).
"""

import ast
import copy
import dataclasses
import functools
import importlib
import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

from geotech_extract.config import load_defaults
from geotech_extract.parameters import vs30_parameters
from geotech_extract.vs30 import cone, cone_correlations, profile, spt, spt_correlations
from geotech_extract.vs30.estimate import estimates_of_a_borehole
from geotech_extract.vs30.inputs import SptTest
from tests.vs30.making import (
    borehole_of,
    default_unit_weights,
    soil_log,
    uniform_sounding,
)

OLD_CODE_FOLDER = os.environ.get("GEX_VS_CALC_DIR", "")

# The seeds of every random draw: of the soundings, the boreholes, the logs
# and the profiles.
SEEDS = (20261203, 777, 555, 31, 4242)
AUDIT = 0  # the "seed" of the audit's examples among the readings

PA_KPA = 100.0
WATER_KN_PER_M3 = 9.81
# The old code takes 9.80665 kN/m3 for the water in the unit weight of the
# soil (vs_calc, CPT.py, gamma), and 9.81 in the pore pressure.
OLD_WATER_IN_UNIT_WEIGHT_KN_PER_M3 = 9.80665
UNIT_WEIGHT_RATIO = WATER_KN_PER_M3 / OLD_WATER_IN_UNIT_WEIGHT_KN_PER_M3
SPT_STRESS_DEPTH_OFFSET_M = 0.3048
PROFILE_LN_STDDEV = 0.2
# The old code's standard deviation of a profile's ln Vs30 (vs_calc,
# constants.py, PROFILE_SIGMA_LN_VS30).
OLD_PROFILE_SIGMA_LN_VS30 = 0.2
# The bands of effective stress: under 100/1.7 kPa the limit of 1.7 on
# (pa/s'v)^n can bind, whatever n is (n is at most 1); above 150 kPa a reading
# is deep.
BAND_EDGES_KPA = (100 / 1.7, 150.0)
SHALLOW, MIDDLE, DEEP = "under 58.8 kPa", "58.8 to 150 kPa", "above 150 kPa"
BANDS = (SHALLOW, MIDDLE, DEEP)
# A group of readings is judged in a seed only if the seed has this many, and
# its share of readings only if the seed has the second number.
LEAST_GROUP = 100
LEAST_GROUP_FOR_A_SHARE = 2000

# The CPT correlations by their names in the new code and in the old.
CONE_NAMES = {
    "mcgann_2015": "mcgann_2015",
    "mcgann_2018": "mcgann_2018",
    "andrus_2007_holocene": "andrus_2007_holocene",
    "andrus_2007_pleistocene": "andrus_2007_pleistocene",
    "andrus_2007_tertiary_cooper_marl": "andrus_2007_tertiary_age_cooper_marl",
    "robertson_2009": "robertson_2009",
    "hegazy_mayne_2006": "hegazy_2006",
}

FOUR_SOILS = ("sand", "silt", "clay", "gravel")
OTHER_MATERIALS = (
    "sandstone",
    "siltstone",
    "basalt",
    "peat",
    "topsoil",
    "asphalt",
    "concrete",
    "ash",
    "cobbles",
    "boulders",
)


def equal(value: object) -> object:
    """A value the other code gives too, to 1e-9 relative."""
    return pytest.approx(value, rel=1e-9)


@functools.cache
def unit_weights() -> Mapping[str, tuple[float, float]]:
    """The unit weights of the soil types of the package's defaults, read once."""
    return default_unit_weights()


@dataclass(frozen=True)
class MadeUpSounding:
    """A made-up sounding, as both codes take it (qc, fs and u2 in MPa)."""

    name: str
    depth_m: np.ndarray
    qc_mpa: np.ndarray
    fs_mpa: np.ndarray
    u2_mpa: np.ndarray
    water_depth_m: float
    net_area_ratio: float


@dataclass(frozen=True)
class MadeUpBorehole:
    """A made-up borehole: its tests, and its log by the layers' tops."""

    name: str
    depth_m: np.ndarray
    n_value: np.ndarray
    tops_m: np.ndarray
    soils: tuple[str, ...]
    log_bottom_m: float
    water_depth_m: float
    energy_ratio_percent: float
    diameter_mm: float


# The old code


@pytest.fixture(scope="module")
def old() -> SimpleNamespace:
    """Import vs_calc from the folder GEX_VS_CALC_DIR names, writing nothing there.

    Skips the test that asks for it where the variable is unset.
    """
    if not OLD_CODE_FOLDER:
        pytest.skip("GEX_VS_CALC_DIR is not set: the old code is not at hand")
    folder = str(Path(OLD_CODE_FOLDER).resolve())
    writes_bytecode = sys.dont_write_bytecode
    sys.path.insert(0, folder)
    sys.dont_write_bytecode = True
    try:
        package = importlib.import_module("vs_calc")
        cpt_correlations = importlib.import_module("vs_calc.cpt_vs_correlations")
        spt_correlations_of_old = importlib.import_module("vs_calc.spt_vs_correlations")
        constants = importlib.import_module("vs_calc.constants")
    finally:
        sys.path.remove(folder)
        sys.dont_write_bytecode = writes_bytecode
    return SimpleNamespace(
        CPT=package.CPT,
        SPT=package.SPT,
        VsProfile=package.VsProfile,
        cpt_correlations=cpt_correlations.CPT_CORRELATIONS,
        brandenberg_2010=spt_correlations_of_old.brandenberg_2010,
        kwak_2015=spt_correlations_of_old.kwak_2015,
        soil_type=constants.SoilType,
    )


def old_cone(old: SimpleNamespace, sounding: MadeUpSounding) -> Any:
    """A fresh old CPT with its parameters worked out, as the old batch made it."""
    cpt = old.CPT(
        sounding.name,
        sounding.depth_m.copy(),
        sounding.qc_mpa.copy(),
        sounding.fs_mpa.copy(),
        sounding.u2_mpa.copy(),
        ground_water_level=sounding.water_depth_m,
        net_area_ratio=sounding.net_area_ratio,
    )
    # The old batch worked the parameters out once, with at most 1,000 rounds,
    # and gave each correlation a deep copy (batch.py, prepare_cpt and
    # process_report): the old correlations change the object they are given.
    (cpt._Qtn, cpt._effStress, cpt._Ic, cpt._n, cpt._totalStress) = cpt.calc_cpt_params(
        max_iterations=1000
    )
    return cpt


def old_profile(
    old: SimpleNamespace, depth_m: np.ndarray, vs_m_per_s: np.ndarray, method: str
) -> Any:
    """A fresh old VsProfile of copies, as the old batch made it."""
    return old.VsProfile(
        "made up",
        vs_m_per_s.copy(),
        np.zeros_like(vs_m_per_s),
        depth_m.copy(),
        vs30_correlation=method,
    )


def old_borehole(
    old: SimpleNamespace, borehole: MadeUpBorehole, *, with_log: bool
) -> Any:
    """A fresh old SPT of a borehole, with its log as layers or with none.

    The log goes to the old code as layers from the surface, each with its
    thickness (the difference of the tops) and the unit weights of its soil
    from the package's defaults, down to the log's bottom; each test takes
    the soil the new code finds for it (``spt.soil_type_at``), clay for any
    material but the four soils, as the old code took them (the audit,
    section 22). Without a log every test is clay.
    """
    weights = unit_weights()
    if not with_log:
        layers, soil_types = None, None
    else:
        layers = pd.DataFrame(
            {
                "layer_thickness_m": np.diff(
                    np.r_[borehole.tops_m, borehole.log_bottom_m]
                ),
                "unsaturated_unit_weight_kN/m3": [
                    weights[s][0] for s in borehole.soils
                ],
                "saturated_unit_weight_kN/m3": [weights[s][1] for s in borehole.soils],
            }
        )
        soil_types = np.array(
            [
                old_soil_type(old, soil)
                for soil in soils_of_the_tests(borehole, with_log=True)
            ]
        )
    return old.SPT(
        borehole.name,
        borehole.depth_m.copy(),
        borehole.n_value.copy(),
        borehole_diameter=borehole.diameter_mm,
        energy_ratio=borehole.energy_ratio_percent,
        soil_type=soil_types,
        layers=layers,
        groundwater_level=borehole.water_depth_m,
    )


def old_soil_type(old: SimpleNamespace, soil: str) -> Any:
    """The old code's soil type of a material: clay for all but the four soils."""
    return (
        old.soil_type[soil.capitalize()] if soil in FOUR_SOILS else old.soil_type.Clay
    )


def old_kwak_group(soil: str) -> str:
    """The group of Kwak et al. (2015) the old code took: clay for all but the four."""
    return soil if soil in FOUR_SOILS else spt.CLAY


def soils_of_the_tests(borehole: MadeUpBorehole, *, with_log: bool) -> list[str]:
    """The soil the new code finds for each test; clay where there is no log."""
    if not with_log:
        return ["clay"] * borehole.depth_m.size
    layers = log_of(borehole)
    found = [spt.soil_type_at(float(depth), layers)[0] for depth in borehole.depth_m]
    assert all(soil is not None for soil in found), "the first top is at 0 m"
    return [str(soil) for soil in found]


def log_of(borehole: MadeUpBorehole) -> list[spt.Layer]:
    """The borehole's log as the new code takes it."""
    return soil_log(*zip(borehole.tops_m.tolist(), borehole.soils, strict=True))


def stresses_of_both(
    old: SimpleNamespace, borehole: MadeUpBorehole
) -> tuple[np.ndarray, np.ndarray]:
    """The effective stress at each test with its log, by the old code and the new.

    Raises the old code's ValueError where it fails.
    """
    _, _, _, old_stress_kpa = old.brandenberg_2010(
        old_borehole(old, borehole, with_log=True)
    )
    layers = log_of(borehole)
    new_stress_kpa = [
        spt.effective_stress_at_kpa(
            depth_m + SPT_STRESS_DEPTH_OFFSET_M,
            layers,
            water_depth_m=borehole.water_depth_m,
            unit_weights=unit_weights(),
        )
        for depth_m in borehole.depth_m.tolist()
    ]
    return np.asarray(old_stress_kpa), np.asarray(new_stress_kpa)


# Made-up inputs


def the_audits_examples() -> list[MadeUpSounding]:
    """The audit's uniform soundings A to D (section 8; C in 11, D in 7)."""
    examples = {
        "A": (8.0, 0.05, 0.05, 6.0, 1.0),
        "B": (1.0, 0.02, 0.25, 8.0, 1.0),
        "C": (8.0, 0.05, 0.0, 2.0, 1.0),
        "D": (3.0, 0.03, 0.2, 20.0, 1.0),
    }
    made = []
    for name, (qc_mpa, fs_mpa, u2_mpa, to_depth_m, water_depth_m) in examples.items():
        readings = uniform_sounding(qc_mpa, fs_mpa, u2_mpa, to_depth_m)
        made.append(
            MadeUpSounding(
                name,
                readings["depth_m"],
                readings["qc_mpa"],
                readings["fs_mpa"],
                readings["u2_mpa"],
                water_depth_m,
                0.8,
            )
        )
    return made


def random_soundings(count: int, seed: int) -> list[MadeUpSounding]:
    """Made-up soundings of layered sands, loose sands, silts and clays.

    Readings every 0.02 m from 0.02 m to between 6 and 35 m; water at 0.5 to
    6 m; a net area ratio of 0.75, 0.8 or 0.85. Each sounding has 2 to 8
    layers, and each layer a resistance and a friction ratio of its kind,
    which every reading takes with scatter: qc from 0.3 to 40 MPa, the
    friction ratio from 0.3 to 8 %. Loose sands, silts and clays have qc
    above the overburden (0.018 MPa a metre) at every depth. u2 is from -0.02
    to 0.005 MPa above the water; hydrostatic within 10 % in sands below it,
    and above hydrostatic by up to 0.1 MPa in silts and by 0.05 to 0.3 MPa in
    clays.
    """
    rng = np.random.default_rng(seed)
    kinds = {
        # kind: (least and greatest qc of a layer in MPa), (least and
        # greatest friction ratio in %), whether qc stands above the
        # overburden.
        "sand": ((5.0, 30.0), (0.3, 1.2), False),
        "loose sand": ((0.5, 4.0), (0.3, 1.0), True),
        "silt": ((1.0, 6.0), (1.0, 3.5), True),
        "clay": ((0.3, 1.5), (2.5, 8.0), True),
    }
    made = []
    for number in range(count):
        deepest_m = rng.uniform(6.0, 35.0)
        depth_m = np.round(np.arange(0.02, deepest_m, 0.02), 6)
        water_depth_m = round(float(rng.uniform(0.5, 6.0)), 2)
        net_area_ratio = float(rng.choice([0.75, 0.8, 0.85]))
        layer_count = int(rng.integers(2, 9))
        tops_m = np.r_[0.0, np.sort(rng.uniform(0.0, deepest_m, layer_count - 1))]
        layer_kinds = rng.choice(list(kinds), layer_count)
        layer_qc_mpa, layer_ratio_percent = [], []
        for kind in layer_kinds:
            (qc_low, qc_high), (ratio_low, ratio_high), _ = kinds[kind]
            layer_qc_mpa.append(
                math.exp(rng.uniform(math.log(qc_low), math.log(qc_high)))
            )
            layer_ratio_percent.append(rng.uniform(ratio_low, ratio_high))
        layer = np.searchsorted(tops_m, depth_m, side="right") - 1
        scatter_qc = np.exp(rng.normal(0.0, 0.15, depth_m.size))
        scatter_ratio = np.exp(rng.normal(0.0, 0.15, depth_m.size))
        excess = rng.uniform(0.0, 1.0, depth_m.size)
        qc_mpa = np.empty(depth_m.size)
        u2_mpa = np.empty(depth_m.size)
        ratio_percent = np.empty(depth_m.size)
        for index, depth in enumerate(depth_m):
            kind = layer_kinds[layer[index]]
            qc = layer_qc_mpa[layer[index]] * scatter_qc[index]
            if kinds[kind][2]:
                qc = 0.018 * depth + qc * (1 + 0.03 * depth)
            else:
                qc *= 1 + 0.02 * depth
            qc_mpa[index] = qc
            ratio_percent[index] = (
                layer_ratio_percent[layer[index]] * scatter_ratio[index]
            )
            hydrostatic_mpa = WATER_KN_PER_M3 * (depth - water_depth_m) / 1000
            if depth <= water_depth_m:
                u2_mpa[index] = -0.02 + 0.025 * excess[index]
            elif kind in ("sand", "loose sand"):
                u2_mpa[index] = hydrostatic_mpa * (0.9 + 0.2 * excess[index])
            elif kind == "silt":
                u2_mpa[index] = hydrostatic_mpa + 0.1 * excess[index]
            else:
                u2_mpa[index] = hydrostatic_mpa + 0.05 + 0.25 * excess[index]
        qc_mpa = np.clip(qc_mpa, 0.3, 40.0)
        fs_mpa = qc_mpa * np.clip(ratio_percent, 0.3, 8.0) / 100
        made.append(
            MadeUpSounding(
                f"random sounding {number} of seed {seed}",
                depth_m,
                qc_mpa,
                fs_mpa,
                u2_mpa,
                water_depth_m,
                net_area_ratio,
            )
        )
    return made


def random_boreholes(count: int, seed: int) -> list[MadeUpBorehole]:
    """Made-up boreholes with logs.

    Tests every 1 or 1.5 m from 0.5, 1 or 1.5 m to between 6 and 30 m, with
    N from 1 to 60; logs of 2 to 8 layers from the surface, tops on a grid of
    0.1 m, to 1 m below the deepest test, each layer of one of the four soils
    (three in four) or of another material; an energy ratio of 60, 75, 82 or
    90 %; a diameter of 65, 90, 100, 115, 150 or 200 mm. The water is at 0.5
    to 8 m on a grid of 0.1 m, but in one borehole in five exactly at one of
    the log's tops below the surface, however deep.
    """
    rng = np.random.default_rng(seed)
    made = []
    for number in range(count):
        spacing_m = float(rng.choice([1.0, 1.5]))
        first_m = float(rng.choice([0.5, 1.0, 1.5]))
        depth_m = np.round(np.arange(first_m, rng.uniform(6.0, 30.0), spacing_m), 6)
        n_value = rng.integers(1, 61, depth_m.size).astype(float)
        layer_count = int(rng.integers(2, 9))
        log_bottom_m = round(float(depth_m[-1]) + 1.0, 1)
        grid_m = np.round(np.arange(0.1, log_bottom_m - 0.05, 0.1), 1)
        tops_m = np.r_[0.0, np.sort(rng.choice(grid_m, layer_count - 1, replace=False))]
        soils = tuple(
            str(rng.choice(FOUR_SOILS))
            if rng.uniform() < 0.75
            else str(rng.choice(OTHER_MATERIALS))
            for _ in range(layer_count)
        )
        if number % 5 == 0:
            water_depth_m = float(rng.choice(tops_m[1:]))
        else:
            water_depth_m = round(float(rng.uniform(0.5, 8.0)), 1)
        made.append(
            MadeUpBorehole(
                f"random borehole {number} of seed {seed}",
                depth_m,
                n_value,
                tops_m,
                soils,
                log_bottom_m,
                water_depth_m,
                float(rng.choice([60.0, 75.0, 82.0, 90.0])),
                float(rng.choice([65.0, 90.0, 100.0, 115.0, 150.0, 200.0])),
            )
        )
    return made


def random_logs(count: int, seed: int) -> list[MadeUpBorehole]:
    """Made-up logs of the four soils with a test at every whole metre.

    2 to 8 layers from the surface, tops on a grid of 0.1 m, to 8 to 30 m;
    the water at 0.5 to 8 m (above the bottom) to the centimetre, wherever
    that falls; N of 10 at every whole metre from 1 m to 1 m above the bottom.
    """
    rng = np.random.default_rng(seed)
    made = []
    for number in range(count):
        layer_count = int(rng.integers(2, 9))
        bottom_m = round(float(rng.uniform(8.0, 30.0)), 1)
        grid_m = np.round(np.arange(0.1, bottom_m - 0.05, 0.1), 1)
        tops_m = np.r_[0.0, np.sort(rng.choice(grid_m, layer_count - 1, replace=False))]
        soils = tuple(str(rng.choice(FOUR_SOILS)) for _ in range(layer_count))
        water_m = round(float(rng.uniform(0.5, 8.0)), 2)
        made.append(
            log_with_tests(
                f"log {number} of seed {seed}", tops_m, soils, water_m, bottom_m
            )
        )
    return made


def log_with_tests(
    name: str,
    tops_m: np.ndarray | list[float],
    soils: tuple[str, ...],
    water_m: float,
    bottom_m: float,
) -> MadeUpBorehole:
    """A log with a test of N 10 at every whole metre from 1 m to 1 m above its bottom."""
    depth_m = np.arange(1.0, bottom_m - 0.5, 1.0)
    return MadeUpBorehole(
        name,
        depth_m,
        np.full(depth_m.size, 10.0),
        np.asarray(tops_m, dtype=float),
        soils,
        bottom_m,
        water_m,
        75.0,
        150.0,
    )


def random_profile(rng: np.random.Generator, depth_m: np.ndarray) -> np.ndarray:
    """A made-up profile of Vs: 2 to 8 layers of 80 to 600 m/s, with scatter."""
    layer_count = int(rng.integers(2, 9))
    tops_m = np.sort(rng.uniform(0.0, depth_m[-1], layer_count - 1))
    layer_vs = np.exp(rng.uniform(math.log(80.0), math.log(600.0), layer_count))
    layer = np.searchsorted(tops_m, depth_m, side="right")
    return layer_vs[layer] * np.exp(rng.normal(0.0, 0.1, depth_m.size))


# The CPT readings of both codes, side by side


def stepped_step(state: cone.ConeState, resistance_kpa: np.ndarray) -> np.ndarray:
    """The step of the stepped normalisation each reading ends in: for grouping only.

    Restated from ``cone.stepped_normalisation`` (Hegazy and Mayne 2006, eq.
    2a to 4) only to put the readings in groups; every value compared is the
    package's own. 1 where the first Ic (n = 1, of the net resistance,
    without a limit) is above 2.6; else 3 where the second (n = 0.5, of the
    resistance, limited at 1.7) is above 2.6; else 2; 0 where the resistance
    is not above the total stress. Hegazy and Mayne take qc, Andrus et al.
    qt.
    """
    step = np.zeros(resistance_kpa.size, dtype=int)
    net_kpa = resistance_kpa - state.total_stress_kpa
    usable = net_kpa > 0
    effective_kpa = state.effective_stress_kpa[usable]
    friction_term = (np.log10(state.fs_kpa[usable] / net_kpa[usable] * 100) + 1.22) ** 2
    first_ic = np.sqrt(
        (3.47 - np.log10(net_kpa[usable] / effective_kpa)) ** 2 + friction_term
    )
    second = (
        resistance_kpa[usable]
        / PA_KPA
        * np.minimum((PA_KPA / effective_kpa) ** 0.5, 1.7)
    )
    second_ic = np.sqrt((3.47 - np.log10(second)) ** 2 + friction_term)
    step[usable] = np.where(first_ic > 2.6, 1, np.where(second_ic > 2.6, 3, 2))
    return step


def readings_of_both(
    old: SimpleNamespace, sounding: MadeUpSounding, seed: int
) -> pd.DataFrame:
    """Every reading of a sounding with the quantities of both codes."""
    state = cone.cone_state(
        sounding.depth_m,
        sounding.qc_mpa,
        sounding.fs_mpa,
        sounding.u2_mpa,
        net_area_ratio=sounding.net_area_ratio,
        water_depth_m=sounding.water_depth_m,
    )
    cpt = old_cone(old, sounding)
    assert np.array_equal(state.depth_m, cpt.depth), "both keep every reading"
    # The old code's stresses and resistances are in MPa.
    old_effective_kpa = cpt.effStress * 1000
    old_total_kpa = cpt.totalStress * 1000
    columns = {
        "seed": seed,
        "sounding": sounding.name,
        "reading": np.arange(state.depth_m.size),
        "depth_m": state.depth_m,
        "qc_kpa": state.qc_kpa,
        "qt_kpa": state.qt_kpa,
        "fs_kpa": state.fs_kpa,
        "unit_weight_new": state.unit_weight_kn_per_m3,
        "unit_weight_old": cpt.gamma * 1000,
        "total_new": state.total_stress_kpa,
        "total_old": old_total_kpa,
        "pore_new": state.pore_pressure_kpa,
        "pore_old": old_total_kpa - old_effective_kpa,
        "effective_new": state.effective_stress_kpa,
        "effective_old": old_effective_kpa,
        "old_ic": cpt.Ic,
        # The old code's (pa/s'v)^n with its own stress and final n, before
        # its limit of 1.7 (CPT.py; it limited with the n of the round before
        # the last, so near 1.7 this can be either side of the limit).
        "old_cn": (0.1 / cpt.effStress) ** cpt.n,
        "andrus_ic_new": cone.stepped_normalisation(state, resistance_kpa=state.qt_kpa)[
            1
        ],
        "hegazy_step": stepped_step(state, state.qc_kpa),
        "andrus_step": stepped_step(state, state.qt_kpa),
    }
    for new_name, old_name in CONE_NAMES.items():
        # The new correlation by the module's own name, so that a change
        # undone in the module is seen here. That each entry of
        # CONE_CORRELATIONS, which the package estimates by, is the function
        # of its name is checked always, by
        # tests/vs30/test_cone_correlations.py::test_the_table_of_correlations.
        columns["new_" + new_name] = getattr(cone_correlations, new_name)(state)
        old_vs, _ = old.cpt_correlations[old_name](copy.deepcopy(cpt))
        columns["old_" + new_name] = np.asarray(old_vs).reshape(-1)
    readings = pd.DataFrame(columns)
    readings["band"] = pd.cut(
        readings["effective_new"],
        [-np.inf, *BAND_EDGES_KPA, np.inf],
        labels=list(BANDS),
        right=False,
    )
    return readings


@pytest.fixture(scope="module")
def cone_readings(old: SimpleNamespace) -> pd.DataFrame:
    """The readings of the audit's examples and of 50 random soundings a seed.

    The first reading of every sounding is left out. Every reading kept has a
    value by every correlation in both codes.
    """
    frames = [
        readings_of_both(old, sounding, AUDIT) for sounding in the_audits_examples()
    ]
    for seed in SEEDS:
        frames += [
            readings_of_both(old, sounding, seed)
            for sounding in random_soundings(50, seed)
        ]
    every = pd.concat(frames, ignore_index=True)
    later = every[every["reading"] > 0].reset_index(drop=True)
    assert later.filter(regex="^(new|old)_").notna().all().all()
    return later


def ratio(readings: pd.DataFrame, name: str) -> pd.Series:
    """New over old of a correlation, reading by reading."""
    return readings["new_" + name] / readings["old_" + name]


def by_seed(readings: pd.DataFrame) -> list[tuple[int, pd.DataFrame]]:
    """The random readings of each seed (the audit's examples left out)."""
    return [(seed, readings[readings["seed"] == seed]) for seed in SEEDS]


def share_within(values: pd.Series, tolerance: float) -> float:
    """The share of the values within a tolerance of 1."""
    return float(((values - 1).abs() <= tolerance).mean())


# Nothing of the package imports the old code


def test_the_package_does_not_import_vs_calc() -> None:
    package = Path(cone.__file__).resolve().parents[1]
    importers = []
    for path in sorted(package.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            if any(name.split(".")[0] == "vs_calc" for name in names):
                importers.append(str(path.relative_to(package)))
    assert importers == []


# The audit's examples, through the harness


def test_the_harness_gives_the_audits_figures_for_its_examples(
    cone_readings: pd.DataFrame,
) -> None:
    examples = cone_readings[cone_readings["seed"] == AUDIT]
    last = examples.groupby("sounding").last()
    # The audit, section 7, the worked examples of hegazy_2006: "code"
    # against "published" (the stepped normalisation from qc, with the limit
    # of 1.7 at the second and third steps, which is the new code's).
    for example, old_vs, new_vs, old_over_new in (
        ("A", 182.30, 181.24, 1.006),
        ("B", 154.13, 156.22, 0.987),
        ("C", 163.08, 163.39, 0.998),
        ("D", 159.14, 176.76, 0.900),
    ):
        found = last.loc[example]
        assert found["old_hegazy_mayne_2006"] == pytest.approx(old_vs, rel=2e-4)
        assert found["new_hegazy_mayne_2006"] == pytest.approx(new_vs, rel=2e-4)
        assert found["old_hegazy_mayne_2006"] / found[
            "new_hegazy_mayne_2006"
        ] == pytest.approx(old_over_new, abs=5e-4)
    # The audit, section 6, robertson_2009: "code" against eq. [9] with
    # Robertson's own Qtn, which is the new code's.
    for example, old_vs, new_vs in (
        ("A", 192.02, 191.93),
        ("B", 136.14, 136.17),
        ("C", 167.95, 173.45),
    ):
        found = last.loc[example]
        assert found["old_robertson_2009"] == pytest.approx(old_vs, rel=2e-4)
        assert found["new_robertson_2009"] == pytest.approx(new_vs, rel=2e-4)


# Profiles: VsZ and Vs30


def profiles_to_whole_metres(rng: np.random.Generator) -> list[np.ndarray]:
    """Depths of readings whose deepest is at a whole metre: 61 profiles.

    Every 0.02 m from 0.02 m and every 1 m from 1 m to 20 whole metres each
    from 5 to 34 m; every 1.5 m from 1.5 m to 20 multiples of 3 m from 6 to
    33 m; and one with two pairs of readings at one depth. A profile deeper
    than 30 m has a reading at 30 m.
    """
    depths = []
    for to_m in rng.integers(5, 35, 20):
        depths.append(np.round(np.arange(0.02, to_m + 0.01, 0.02), 6))
        depths.append(np.arange(1.0, to_m + 0.5, 1.0))
    for to_m in rng.choice(np.arange(6, 34, 3), 20):
        depths.append(np.arange(1.5, to_m + 0.75, 1.5))
    depths.append(np.array([0.5, 1.0, 2.0, 2.0, 3.5, 5.0, 7.0, 7.0, 9.0, 12.0]))
    return depths


def test_the_average_and_vs30_are_equal_where_the_deepest_reading_is_at_a_whole_metre(
    old: SimpleNamespace,
) -> None:
    # Boore (2004) eq. 1 and 2 over the staircase of the audit's section 17,
    # in both codes; the tables of Boore (2004) and Boore et al. (2011) are
    # equal in both (the audit, sections 18 and 19). Where the deepest
    # reading is at a whole metre, or a reading is at 30 m, the old code
    # moves no reading and the new cuts none. Two readings at one depth are
    # both kept by both. Measured: the greatest difference 3e-16 relative.
    compared = 0
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        for depth_m in profiles_to_whole_metres(rng):
            vs_m_per_s = random_profile(rng, depth_m)
            to_m = min(math.floor(depth_m[-1]), 30)
            direct, boore_2004, boore_2011 = profile.vs30_of(
                depth_m, vs_m_per_s, profile_ln_stddev=PROFILE_LN_STDDEV, min_readings=2
            )
            old_average = old_profile(old, depth_m, vs_m_per_s, "boore_2004")
            assert profile.time_averaged_velocity(depth_m, vs_m_per_s, to_m) == equal(
                old_average.vsz
            )
            if to_m == 30:
                assert direct.vs30_m_per_s == equal(old_average.vs30)
                assert boore_2004.vs30_m_per_s is None
                assert boore_2011.vs30_m_per_s is None
            else:
                assert direct.vs30_m_per_s is None
                assert boore_2011.vs30_m_per_s == equal(
                    old_profile(old, depth_m, vs_m_per_s, "boore_2011").vs30
                )
                if to_m >= 10:
                    assert boore_2004.vs30_m_per_s == equal(old_average.vs30)
                else:
                    # Neither gives Boore (2004) from under 10 m: the old
                    # code raises, the new gives a reason.
                    assert boore_2004.vs30_m_per_s is None
                    with pytest.raises(IndexError):
                        _ = old_average.vs30
            compared += 1
    assert compared == 61 * len(SEEDS)


def test_the_standard_deviation_of_vs30_carries_the_profiles_through_the_slope(
    old: SimpleNamespace,
) -> None:
    # The old code: sqrt(0.2^2 + (ln(10) sigma)^2) (VsProfile.calc_vs30); the
    # new carries the profile's 0.2 through the relation's slope, b of Boore
    # (2004) Table 2 or c1 + 2 c2 log10 VsZ of Boore et al. (2011) eq. 2
    # (the audit, section 20). So new^2 - old^2 = (slope^2 - 1) 0.2^2, and
    # the two are equal at 30 m (0.2, with no extrapolation).
    compared = 0
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        for depth_m in profiles_to_whole_metres(rng):
            vs_m_per_s = random_profile(rng, depth_m)
            estimates = profile.vs30_of(
                depth_m, vs_m_per_s, profile_ln_stddev=PROFILE_LN_STDDEV, min_readings=2
            )
            whole_m = math.floor(depth_m[-1])
            if whole_m >= 30:
                old_sd = old_profile(old, depth_m, vs_m_per_s, "boore_2004").vs30_sd
                assert estimates[0].ln_stddev == equal(old_sd)
                compared += 1
                continue
            log_vsz = math.log10(
                profile.time_averaged_velocity(depth_m, vs_m_per_s, whole_m)
            )
            _, c1, c2, _ = profile.BOORE_2011_COEFFICIENTS[whole_m]
            slopes = {"boore_2011": c1 + 2 * c2 * log_vsz}
            if whole_m >= 10:
                slopes["boore_2004"] = profile.BOORE_2004_COEFFICIENTS[whole_m][1]
            for estimate in estimates[1:]:
                if estimate.method not in slopes:
                    continue
                old_sd = old_profile(old, depth_m, vs_m_per_s, estimate.method).vs30_sd
                assert estimate.ln_stddev is not None
                assert estimate.ln_stddev**2 - old_sd**2 == pytest.approx(
                    (slopes[estimate.method] ** 2 - 1) * OLD_PROFILE_SIGMA_LN_VS30**2,
                    abs=1e-12,
                )
                compared += 1
    assert compared > 400


def off_the_metre(
    rng: np.random.Generator, spacing_m: float, first_m: float | None
) -> list[np.ndarray]:
    """Depths of 50 profiles whose deepest reading is not at a whole metre.

    Readings every ``spacing_m`` from ``first_m`` (from a depth drawn between
    0.001 m and the spacing where it is None) to between 6 and 34 m.
    """
    depths = []
    while len(depths) < 50:
        start_m = rng.uniform(0.001, spacing_m - 0.001) if first_m is None else first_m
        depth_m = np.round(np.arange(start_m, rng.uniform(6.0, 34.0), spacing_m), 6)
        if depth_m[-1] != math.floor(depth_m[-1]):
            depths.append(depth_m)
    return depths


@pytest.mark.parametrize(
    ("spacing_m", "first_m"),
    [
        # Every 0.02 m, off the grid of 0.02 m: the midpoint of the readings
        # about d is below d in about half the profiles; the lower then
        # holds for up to 5 mm more in the old code.
        (0.02, None),
        # Every 1.5 m from 1 m: the readings about d are d - 1 and d + 0.5,
        # whose midpoint is below d (about 30 m: 29.5 and 31, above it).
        (1.5, 1.0),
        # Every 1 m from 0.5 m: the midpoint of the readings about d is d.
        (1.0, 0.5),
    ],
)
def test_the_average_where_the_deepest_reading_is_not_at_a_whole_metre(
    old: SimpleNamespace, spacing_m: float, first_m: float | None
) -> None:
    # The whole metres of the deepest reading, d (or 30 m), lie between two
    # readings, the upper and the lower. The new code cuts the staircase at
    # d: the upper holds down to their midpoint (or to d, if that is above
    # d), the lower from the midpoint to d. The old code (VsProfile.__init__)
    # moves the lower reading up to d where the midpoint is below d, so that
    # the lower holds from the midpoint of the upper and d, (lower - d) / 2
    # higher than in the new code: the old travel time to d is the new one
    # plus (lower - d) / 2 (1 / Vs of the lower - 1 / Vs of the upper).
    # Where the midpoint is at d or above, it puts the upper reading's Vs at
    # d, which is the new code's cut: equal. Both asserted, on 50 profiles a
    # seed, so that the size of the difference needs no bound of its own.
    # Measured on the five seeds (the seeds 11 to 15 in brackets): every
    # 0.02 m, 133 of the 250 profiles differ (127), by 9e-6 in median and
    # 3.3e-4 at most (1.4e-4); every 1.5 m from 1 m, 227 (221), by 1.9e-3 in
    # median and 7.7e-2 at most (13.1e-2); every 1 m from 0.5 m, none. No
    # direction: about as many higher as lower.
    moved = 0
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        for depth_m in off_the_metre(rng, spacing_m, first_m):
            vs_m_per_s = random_profile(rng, depth_m)
            to_m = min(math.floor(depth_m[-1]), 30)
            new = profile.time_averaged_velocity(depth_m, vs_m_per_s, to_m)
            old_vsz = old_profile(old, depth_m, vs_m_per_s, "boore_2011").vsz
            upper = int(np.flatnonzero(depth_m <= to_m)[-1])
            lower = upper + 1
            if (depth_m[upper] + depth_m[lower]) / 2 < to_m:
                old_travel_time_s = to_m / new + (depth_m[lower] - to_m) / 2 * (
                    1 / vs_m_per_s[lower] - 1 / vs_m_per_s[upper]
                )
                assert old_vsz == equal(to_m / old_travel_time_s)
                assert abs(new / old_vsz - 1) > 1e-12
                moved += 1
            else:
                assert new == equal(old_vsz)
    if spacing_m == 1.0:
        assert moved == 0
    else:
        # Both cases are met.
        assert 0 < moved < 50 * len(SEEDS)


# N60


def test_n60_is_equal_for_the_three_diameters_of_the_table(
    old: SimpleNamespace,
) -> None:
    # Youd and Idriss (2001) Table 2 (the audit, section 14): CE = ER/60, CB
    # of 1.0 for 65 to 115 mm, 1.05 for 150 mm, 1.15 for 200 mm, CR by rod
    # length taken as the depth, in both. The old code rounds N60 to two
    # decimals; before it rounds, the two are equal (measured: identical),
    # and after, within 0.005.
    for diameter_mm in (65.0, 80.0, 100.0, 115.0, 150.0, 200.0):
        for energy_percent in (55.0, 60.0, 75.0, 82.0, 90.0):
            for depth_m in np.arange(0.5, 35.0, 0.25).tolist():
                for n_value in (1.0, 7.0, 23.0, 49.0, 50.0, 60.0, 100.0):
                    ce, cb, cr = old.SPT.calc_n60_variables(
                        energy_percent, None, diameter_mm, depth_m
                    )
                    old_n60 = n_value * ce * cb * cr
                    new_n60 = spt.n60(
                        n_value,
                        depth_m,
                        energy_ratio_percent=energy_percent,
                        borehole_diameter_mm=diameter_mm,
                    )
                    assert new_n60 == equal(old_n60)
                    assert abs(new_n60 - round(old_n60, 2)) <= 0.005 + 1e-12


@pytest.mark.parametrize(
    ("diameter_mm", "new_factor"),
    [
        (50.0, 1.0),
        (60.0, 1.0),
        (120.0, 1.0),
        (125.0, 1.0),
        (132.9, 1.0),
        (133.0, 1.05),
        (174.9, 1.05),
        (175.0, 1.15),
        (199.0, 1.15),
        (201.0, 1.15),
        (300.0, 1.15),
    ],
)
def test_n60_at_other_diameters_takes_the_nearest_size(
    old: SimpleNamespace, diameter_mm: float, new_factor: float
) -> None:
    # The old code gives CB = 1.05 to every diameter but 65 to 115 mm and
    # 200 mm exactly (SPT.calc_n60_variables); the new the factor of the
    # nearest of Youd and Idriss's three sizes (the plan's ruling D5). The
    # new N60 is the old (before its rounding) times new_factor / 1.05: 5 %
    # lower from 115 to 133 mm and under 65 mm, 9.5 % higher from 175 mm
    # (but 200 mm).
    for depth_m in (1.0, 3.5, 5.0, 8.0, 20.0):
        ce, cb, cr = old.SPT.calc_n60_variables(75.0, None, diameter_mm, depth_m)
        assert cb == 1.05
        new_n60 = spt.n60(
            20.0, depth_m, energy_ratio_percent=75.0, borehole_diameter_mm=diameter_mm
        )
        assert new_n60 == equal(20.0 * ce * cb * cr * new_factor / 1.05)


# Boreholes: the two SPT correlations and the effective stress


@pytest.fixture(scope="module")
def boreholes_of_both(old: SimpleNamespace) -> SimpleNamespace:
    """Every test of 50 random boreholes a seed by both codes, with its log and without.

    ``tests`` holds the tests of the boreholes the old code answers;
    ``refused`` the boreholes it fails on with their log, with the error.
    """
    rows, refused = [], []
    weights = unit_weights()
    for seed in SEEDS:
        for borehole in random_boreholes(50, seed):
            for with_log in (True, False):
                old_spt = old_borehole(old, borehole, with_log=with_log)
                try:
                    old_brandenberg, _, old_depth, old_stress = old.brandenberg_2010(
                        old_spt
                    )
                except ValueError as error:
                    refused.append(
                        {
                            "seed": seed,
                            "borehole": borehole.name,
                            "water_at_a_top": borehole.water_depth_m in borehole.tops_m,
                            "error": str(error),
                        }
                    )
                    continue
                old_kwak, _, _, old_kwak_stress = old.kwak_2015(old_spt)
                assert np.array_equal(old_depth, borehole.depth_m), "every N60 above 0"
                assert np.array_equal(old_stress, old_kwak_stress)
                soils = soils_of_the_tests(borehole, with_log=with_log)
                layers = log_of(borehole) if with_log else []
                for index, depth_m in enumerate(borehole.depth_m.tolist()):
                    rows.append(
                        {
                            "seed": seed,
                            "borehole": borehole.name,
                            "with_log": with_log,
                            "n_value": borehole.n_value[index],
                            "soil": soils[index],
                            "old_n60": old_spt.N60[index],
                            "old_stress": old_stress[index],
                            "new_stress": spt.effective_stress_at_kpa(
                                depth_m + SPT_STRESS_DEPTH_OFFSET_M,
                                layers,
                                water_depth_m=borehole.water_depth_m,
                                unit_weights=weights,
                            ),
                            "old_brandenberg": old_brandenberg[index],
                            "old_kwak": old_kwak[index],
                        }
                    )
    tests = pd.DataFrame(rows)
    boreholes = len(SEEDS) * 50
    # The new correlations given the old code's own N60 (rounded to two
    # decimals) and stress.
    inputs = list(
        zip(
            tests["old_n60"],
            tests["n_value"],
            tests["old_stress"],
            tests["soil"],
            strict=True,
        )
    )
    tests["new_brandenberg"] = [
        spt_correlations.brandenberg_2010(
            n60, stress_kpa, spt.BRANDENBERG_GROUP_OF[soil]
        )
        for n60, _, stress_kpa, soil in inputs
    ]
    tests["new_kwak"] = [
        spt_correlations.kwak_2015(n60, n_value, stress_kpa, spt.KWAK_GROUP_OF[soil])
        for n60, n_value, stress_kpa, soil in inputs
    ]
    # The old code's first row of Table 3 (N < 50), in the group it took.
    tests["old_row_by_new_code"] = [
        spt_correlations.kwak_2015(n60, 1.0, stress_kpa, old_kwak_group(soil))
        for n60, _, stress_kpa, soil in inputs
    ]
    assert set(tests["soil"]) == {*FOUR_SOILS, *OTHER_MATERIALS}
    # Named columns, so that a draw with no borehole refused gives a frame
    # that has them.
    return SimpleNamespace(
        tests=tests,
        boreholes=boreholes,
        refused=pd.DataFrame(
            refused, columns=pd.Index(["seed", "borehole", "water_at_a_top", "error"])
        ),
    )


def test_brandenberg_is_equal_given_the_same_n60_and_stress(
    boreholes_of_both: SimpleNamespace,
) -> None:
    # Brandenberg et al. (2010) eq. 4.1 and Table 4.1 in both (the audit,
    # section 12): sand and silt by their rows, every other soil and
    # material by clay's, in both. Measured: identical.
    tests = boreholes_of_both.tests
    found = tests["new_brandenberg"] / tests["old_brandenberg"]
    assert found.to_numpy() == equal(1.0)


def test_kwak_differs_only_by_its_row_and_its_group(
    boreholes_of_both: SimpleNamespace,
) -> None:
    # Kwak et al. (2015) eq. 1 and Table 3 (the audit, sections 13, 21 and
    # 22). The old code is the new code's first row (1 <= N < 50) in the
    # group the old code took (each of the four soils its own, every other
    # material clay), whatever N: so the whole difference is the row (the
    # refusal row from N = 50) and the group (rock, organic, fill, and
    # gravel for cobbles and boulders). Measured: identical.
    tests = boreholes_of_both.tests
    assert tests["old_kwak"].to_numpy() == equal(
        tests["old_row_by_new_code"].to_numpy()
    )
    # Where neither applies, equal: N under 50 in the four soils and ash.
    same = tests[(tests["n_value"] < 50) & tests["soil"].isin([*FOUR_SOILS, "ash"])]
    assert len(same) > 4000
    assert (same["new_kwak"] / same["old_kwak"]).to_numpy() == equal(1.0)
    # The refusal row takes no N60.
    refused = tests[tests["n_value"] >= 50]
    assert len(refused) > 500
    for n60, n_value, stress_kpa, soil in zip(
        refused["old_n60"],
        refused["n_value"],
        refused["old_stress"],
        refused["soil"],
        strict=True,
    ):
        group = spt.KWAK_GROUP_OF[soil]
        assert spt_correlations.kwak_2015(
            n60, n_value, stress_kpa, group
        ) == spt_correlations.kwak_2015(2 * n60, n_value, stress_kpa, group)


def test_an_n_of_0_is_left_out_by_the_old_code_and_used_by_the_new(
    old: SimpleNamespace,
) -> None:
    # vs_calc skips a test whose N60 is not above 0 (the audit, sections 13
    # and 21). The new code uses it (ruling D4 reversed): Kwak et al. (2015)
    # give it their model for a sampler that sank with no blow, Table 4 (p.
    # 1925), one row for all soil groups; Brandenberg et al. (2010), whose
    # equation takes ln N60, have no value for it, and the estimate leaves
    # it out of their profile (tests/vs30/test_estimate.py). At the tests
    # both keep, the two codes are as recorded above.
    borehole = MadeUpBorehole(
        "an N of 0 at 3 and 4.5 m",
        np.array([1.5, 3.0, 4.5, 6.0, 10.5]),
        np.array([8.0, 0.0, 0.0, 12.0, 20.0]),
        np.array([0.0]),
        ("clay",),
        11.0,
        2.0,
        75.0,
        150.0,
    )
    old_spt = old_borehole(old, borehole, with_log=False)
    _, _, old_depth, old_stress = old.brandenberg_2010(old_spt)
    _, _, old_kwak_depth, _ = old.kwak_2015(old_spt)

    assert np.asarray(old_depth).tolist() == [1.5, 6.0, 10.5]
    assert np.asarray(old_kwak_depth).tolist() == [1.5, 6.0, 10.5]
    new_stress = [
        spt.effective_stress_at_kpa(
            depth_m + SPT_STRESS_DEPTH_OFFSET_M,
            [],
            water_depth_m=2.0,
            unit_weights=unit_weights(),
        )
        for depth_m in (1.5, 3.0, 4.5, 6.0, 10.5)
    ]
    assert np.asarray(new_stress)[[0, 3, 4]] == equal(np.asarray(old_stress))
    for depth_m, stress_kpa in zip((3.0, 4.5), new_stress[1:3], strict=True):
        n60 = spt.n60(
            0.0, depth_m, energy_ratio_percent=75.0, borehole_diameter_mm=150.0
        )
        assert n60 == 0.0
        assert spt_correlations.kwak_2015(
            n60, 0.0, stress_kpa, "clay"
        ) == pytest.approx(math.exp(4.537 + 0.033 * math.log(stress_kpa)), rel=1e-12)
        with pytest.raises(ValueError, match="N60"):
            spt_correlations.brandenberg_2010(n60, stress_kpa, "clay")


def test_a_zero_where_no_sampler_sinks_is_left_out_by_both_codes(
    old: SimpleNamespace,
) -> None:
    # vs_calc skips every test whose N60 is not above 0 (the audit, sections
    # 13 and 21). The new code takes an N of 0 as no count where the soil
    # that stands for the test lets no sampler sink under its own weight
    # (spt.SAMPLER_CANNOT_SINK; the user's decision of 4 December 2026), and
    # leaves the test out of both correlations: a zero in the gravel and one
    # in the sandstone here. The two codes then make their profiles of the
    # same tests. With both limits on a profile inf, as the old code has none.
    borehole = MadeUpBorehole(
        "an N of 0 in gravel at 3 m and in sandstone at 7.5 m",
        np.array([1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5]),
        np.array([10.0, 0.0, 12.0, 15.0, 0.0, 30.0, 35.0]),
        np.array([0.0, 5.0]),
        ("gravel", "sandstone"),
        11.5,
        2.0,
        75.0,
        150.0,
    )
    old_spt = old_borehole(old, borehole, with_log=True)
    _, _, old_depth, _ = old.brandenberg_2010(old_spt)
    _, _, old_kwak_depth, _ = old.kwak_2015(old_spt)
    no_limits = dataclasses.replace(
        vs30_parameters(load_defaults()["parameters"]),
        max_profile_start_m=math.inf,
        max_profile_gap_m=math.inf,
    )
    tests = [
        SptTest(depth_m, n_value, None)
        for depth_m, n_value in zip(
            borehole.depth_m.tolist(), borehole.n_value.tolist(), strict=True
        )
    ]

    row, estimates = estimates_of_a_borehole(
        borehole_of(
            *tests,
            layers=log_of(borehole),
            energy_ratio_percent=borehole.energy_ratio_percent,
            diameter_mm=borehole.diameter_mm,
            measured_water_depth_m=borehole.water_depth_m,
        ),
        no_limits,
    )

    kept = [1.5, 4.5, 6.0, 9.0, 10.5]
    assert np.asarray(old_depth).tolist() == kept
    assert np.asarray(old_kwak_depth).tolist() == kept
    assert (row.tests_with_n_zero, row.tests_with_n_zero_not_used) == (2, 2)
    assert (row.readings_used, row.readings_left_out) == (len(kept), 2)
    for made in estimates:
        assert (made.readings_used, made.profile_top_m, made.profile_depth_m) == (
            len(kept),
            kept[0],
            kept[-1],
        ), made.vs_method


# The size of Kwak's difference over the domain of the made-up tests: N60 of
# the refused tests from 37.5 to 103.5 (N of 50 to 60, an energy ratio of 60
# to 90 %, CB 1 to 1.15, CR 0.75 to 1), of the others from 0.75 to 84.5, and
# s'v from 5 to 500 kPa. ln(new / old) is linear in ln N60 and ln s'v, so its
# least and greatest are at the corners of that domain, which are computed
# with the new code's own function (the old being its first row in the old
# group, as asserted above).
KWAK_REFUSED_N60 = (37.5, 103.5)
KWAK_UNDER_50_N60 = (0.75, 84.5)
KWAK_STRESS_KPA = (5.0, 500.0)


def kwak_change_at_the_corners(
    group: str, old_group: str, *, refused: bool
) -> tuple[float, float]:
    """The least and greatest new / old of Kwak et al. over the domain."""
    n60s = KWAK_REFUSED_N60 if refused else KWAK_UNDER_50_N60
    changes = [
        spt_correlations.kwak_2015(n60, 60.0 if refused else 1.0, stress_kpa, group)
        / spt_correlations.kwak_2015(n60, 1.0, stress_kpa, old_group)
        for n60 in n60s
        for stress_kpa in KWAK_STRESS_KPA
    ]
    return min(changes), max(changes)


@pytest.mark.parametrize(
    ("group", "old_group", "refused", "least", "greatest"),
    [
        # In each comment, the median new / old of the made-up tests of the
        # five seeds (how many); a few of them have s'v under 5 kPa, outside
        # the domain.
        # The four soils from N = 50: Table 3's refusal row against its first.
        ("sand", "sand", True, 0.91901, 1.42217),  # 1.193 (126)
        ("gravel", "gravel", True, 1.03032, 1.30278),  # 1.164 (100); higher
        ("clay", "clay", True, 0.67597, 1.27667),  # 0.990 (120, with ash)
        ("silt", "silt", True, 0.21106, 2.43691),  # 1.048 (168)
        # Other materials: their own group against clay's first row. Rock
        # (sandstone, siltstone, basalt):
        ("rock", "clay", False, 0.74641, 1.50738),  # 1.183 (186)
        ("rock", "clay", True, 1.01101, 2.26414),  # 1.723 (35); higher
        # Cobbles and boulders:
        ("gravel", "clay", False, 0.71900, 1.62024),  # 1.154 (134)
        ("gravel", "clay", True, 0.73258, 1.70219),  # 1.286 (29)
        # Peat:
        ("organic", "clay", False, 0.59916, 1.06406),  # 0.854 (43)
        ("organic", "clay", True, 0.25728, 1.42086),  # 0.932 (11)
        # Topsoil, asphalt and concrete:
        ("fill", "clay", False, 0.81119, 1.28832),  # 0.985 (220)
        ("fill", "clay", True, 0.55380, 1.29867),  # 0.980 (55)
    ],
)
def test_kwak_changes_over_the_domain(
    group: str, old_group: str, refused: bool, least: float, greatest: float
) -> None:
    found_least, found_greatest = kwak_change_at_the_corners(
        group, old_group, refused=refused
    )
    assert found_least == pytest.approx(least, abs=1e-5)
    assert found_greatest == pytest.approx(greatest, abs=1e-5)


def test_the_effective_stress_of_a_borehole_is_equal_where_the_old_code_gives_one(
    boreholes_of_both: SimpleNamespace,
) -> None:
    # The total stress summed layer by layer from the unit weights of the
    # log's soils, split at the water, less 9.81 (z - water depth), at the
    # test's depth plus 0.3048 m, in both (the audit, section 15); without a
    # log, clay of 16 and 18 kN/m3 throughout in both. Measured: the
    # greatest difference 6.7e-16 relative (3.6e-15 on the seeds 11 to 15).
    tests = boreholes_of_both.tests
    assert (tests["new_stress"] / tests["old_stress"]).to_numpy() == equal(1.0)
    # The old code refuses a borehole only with its log, and only so
    # (test_the_old_code_fails_where_its_sums_of_thicknesses_miss_the_water).
    # Measured: 0 to 3 of the 50 boreholes of a seed on each of the 55 seeds
    # of the module's docstring; 12 of 1,250 on the 25 measuring seeds, 21 of
    # 1,500 on the 30 checking ones; up to 7 in five seeds. Asserted: at most
    # 5 % of the boreholes (12 of 250).
    refused = boreholes_of_both.refused
    assert len(refused) <= 0.05 * boreholes_of_both.boreholes
    assert set(refused["error"]) <= {"fp and xp are not of the same length."}


def test_the_old_code_fails_where_its_sums_of_thicknesses_miss_the_water(
    old: SimpleNamespace,
) -> None:
    # vs_calc splits the layers at the water twice, in SPT.__init__ and again
    # in utils.effective_stress_from_layers, each time at the running sums
    # of the thicknesses (the differences of the tops). Where such a sum
    # misses the depth of the water by a rounding, the split adds a sliver of
    # a layer; the second split re-sums the first's thicknesses, misses
    # again and adds another, and np.interp is given bottoms and stresses of
    # two lengths: ValueError. That needs no water at a top: inside a layer
    # the first split's own sums miss it too. The new code takes the tops and
    # the water as given, and answers.
    for tops_m, soils, water_m, bottom_m in (
        # At a top: 2.3 + 13.100000000000001 is 15.400000000000002.
        ([0.0, 2.3, 15.4, 21.8], FOUR_SOILS, 15.4, 24.8),
        # Inside a layer: the bottoms are 4.8, 13.100000000000001 and 19.6
        # after one split, and 4.8, 13.100000000000001, 13.100000000000003
        # and 19.6 after two.
        ([0.0, 4.8], ("sand", "clay"), 13.1, 19.6),
    ):
        log = log_with_tests(
            "a log the old code refuses", tops_m, soils, water_m, bottom_m
        )
        with pytest.raises(ValueError, match="same length"):
            stresses_of_both(old, log)
        layers = log_of(log)
        assert all(
            math.isfinite(
                spt.effective_stress_at_kpa(
                    depth_m + SPT_STRESS_DEPTH_OFFSET_M,
                    layers,
                    water_depth_m=water_m,
                    unit_weights=unit_weights(),
                )
            )
            for depth_m in log.depth_m.tolist()
        )
    # The first log on tops whose sums are exact: equal.
    exact = log_with_tests("exact", [0.0, 2.25, 15.5, 21.75], FOUR_SOILS, 15.5, 24.75)
    old_stress, new_stress = stresses_of_both(old, exact)
    assert new_stress == equal(old_stress)

    # How often: 400 random logs a seed, the water at 0.5 to 8 m to the
    # centimetre. Measured on the five seeds: 31 of the 2,000 fail (11, 7, 6,
    # 4 and 3 a seed), none with the water at a top; 1 to 12 a seed on the 55
    # seeds of the module's docstring, 23 to 32 in each of its six sets of
    # five checking seeds. Where the old code answers, it is the new (the
    # greatest difference 7.8e-16 relative).
    failed = failed_inside_a_layer = 0
    for seed in SEEDS:
        for log in random_logs(400, seed):
            try:
                old_stress, new_stress = stresses_of_both(old, log)
            except ValueError as error:
                assert "same length" in str(error)
                failed += 1
                failed_inside_a_layer += log.water_depth_m not in log.tops_m
                continue
            assert new_stress == equal(old_stress)
    # Asserted: 0.4 to 3 % of the logs, some with the water inside a layer.
    assert 8 <= failed <= 60
    assert failed_inside_a_layer > 0


# Soundings: the CPT correlations and the stresses


def test_mcgann_2018_is_equal_where_u2_is_0_and_differs_by_qt_over_qc_elsewhere(
    cone_readings: pd.DataFrame,
) -> None:
    # McGann et al. (2018) eq. 6 (the audit, section 2): the new code takes
    # qt, the old qc; with u2 of 0, qt is qc (example C, and the old batch,
    # which gave McGann's correlations a u2 of 0). Elsewhere new / old is
    # (qt / qc)^0.0074 exactly. Measured: the relation to 6.7e-16.
    found = ratio(cone_readings, "mcgann_2018")
    expected = (cone_readings["qt_kpa"] / cone_readings["qc_kpa"]) ** 0.0074
    assert found.to_numpy() == equal(expected.to_numpy())
    example_c = cone_readings[cone_readings["sounding"] == "C"]
    assert ratio(example_c, "mcgann_2018").to_numpy() == equal(1.0)


def test_mcgann_2015_differs_by_fs_to_the_0_0002(cone_readings: pd.DataFrame) -> None:
    # McGann et al. (2015) as their report prints it (eq. 4.10): fs^0.0832;
    # the old code fs^0.083 (the audit, section 1). New / old is fs^0.0002
    # exactly, fs in kPa: above 1 wherever fs is above 1 kPa, and within the
    # brief's 0.15 % wherever fs is under 1.7 MPa (1.0015 at 1.8 MPa).
    # Measured: the relation to 4.4e-16.
    found = ratio(cone_readings, "mcgann_2015")
    fs_kpa = cone_readings["fs_kpa"]
    assert found.to_numpy() == equal((fs_kpa**0.0002).to_numpy())
    assert (found[fs_kpa > 1] > 1).all()
    assert (found[fs_kpa < 1700] <= 1.0015).all()


def test_the_cooper_marl_is_equal(cone_readings: pd.DataFrame) -> None:
    # Andrus et al. (2007) eq. 9 from qt in both (the audit, section 5).
    # Measured: the greatest difference 4.4e-16.
    found = ratio(cone_readings, "andrus_2007_tertiary_cooper_marl")
    assert found.to_numpy() == equal(1.0)


def test_a_reading_without_fs_is_kept_by_the_cooper_marl_in_both_and_by_all_in_the_new(
    old: SimpleNamespace,
) -> None:
    # The old batch (batch.py, prepare_cpt) gave the Cooper Marl equation of
    # Andrus et al. (2007) the readings with a depth, a qc and a u2, with an
    # fs of 0 (its group "qt"), and the six others only the readings with an
    # fs above 0. The new code keeps a reading without fs for all seven (the
    # last centimetres of a trace usually have none): the Cooper Marl
    # equation has its value there, equal in both; the six others have none
    # there, and above it what they have of the trace without those readings,
    # which is what the old batch gave them.
    readings = uniform_sounding(3.0, 0.03, 0.2, 10.0)
    readings["fs_mpa"][-3:] = math.nan
    state = cone.cone_state(**readings, net_area_ratio=0.8, water_depth_m=1.0)
    cut = cone.cone_state(
        **{name: values[:-3] for name, values in readings.items()},
        net_area_ratio=0.8,
        water_depth_m=1.0,
    )
    group_qt = old.CPT(
        "group qt",
        readings["depth_m"].copy(),
        readings["qc_mpa"].copy(),
        np.zeros(readings["depth_m"].size),
        readings["u2_mpa"].copy(),
        ground_water_level=1.0,
        net_area_ratio=0.8,
    )
    old_vs, _ = old.cpt_correlations["andrus_2007_tertiary_age_cooper_marl"](group_qt)

    assert state.depth_m.size == readings["depth_m"].size
    assert cone_correlations.andrus_2007_tertiary_cooper_marl(state) == equal(
        np.asarray(old_vs).reshape(-1)
    )
    for name, correlation in cone_correlations.CONE_CORRELATIONS.items():
        if name == "andrus_2007_tertiary_cooper_marl":
            continue
        vs_m_per_s = correlation(state)
        assert np.isnan(vs_m_per_s[-3:]).all(), name
        assert vs_m_per_s[:-3] == equal(correlation(cut)), name


def test_andrus_differs_only_by_the_index(cone_readings: pd.DataFrame) -> None:
    # Andrus et al. (2007) eq. 5 and 7 from qt in both (the audit, sections 3
    # and 4): the old code feeds them Robertson's (2009) Ic (n continuous,
    # (pa/s'v)^n limited at 1.7), the new the stepped index of Robertson and
    # Wride (1998) from qt (cone.stepped_normalisation). Given the same Ic
    # they are equal: new / old is (new Ic / old Ic) to the exponent of Ic.
    # So Pleistocene's new / old is Holocene's to the power 0.912 / 0.989.
    # Measured: the relation to 6.7e-16.
    index_ratio = cone_readings["andrus_ic_new"] / cone_readings["old_ic"]
    for name, exponent in (
        ("andrus_2007_holocene", 0.989),
        ("andrus_2007_pleistocene", 0.912),
    ):
        found = ratio(cone_readings, name)
        assert found.to_numpy() == equal((index_ratio**exponent).to_numpy())


def test_unit_weight_and_stresses_differ_by_the_unit_weight_of_water(
    cone_readings: pd.DataFrame,
) -> None:
    # Robertson and Cabal (2010), the audit, section 10: the old code takes
    # 9.80665 kN/m3 for the water in the unit weight, the new 9.81, so a unit
    # weight from the equation is higher in the new by 9.81 / 9.80665
    # (0.034 %), and one at the floor of 14 kN/m3 is 14 in both, or between
    # where the old alone is at the floor. The total stress sums them: new /
    # old from 1 to 9.81 / 9.80665. The pore pressure is equal, so the
    # effective stresses differ by what the total stresses do: new / old at
    # most 1 + 0.034 % of total / effective stress. All within the brief's
    # 0.15 % for the unit weight and the total stress.
    unit_weight = cone_readings["unit_weight_new"] / cone_readings["unit_weight_old"]
    from_the_equation = cone_readings["unit_weight_old"] > 14
    assert unit_weight[from_the_equation].to_numpy() == pytest.approx(
        UNIT_WEIGHT_RATIO, rel=1e-12
    )
    assert (unit_weight[cone_readings["unit_weight_new"] == 14] == 1).all()
    assert unit_weight.between(1 - 1e-12, UNIT_WEIGHT_RATIO * (1 + 1e-12)).all()
    total = cone_readings["total_new"] / cone_readings["total_old"]
    # Sums of the same unit weights can round apart by 1e-16.
    assert total.between(1 - 1e-12, UNIT_WEIGHT_RATIO * (1 + 1e-12)).all()
    assert (cone_readings["pore_new"] - cone_readings["pore_old"]).abs().max() <= 1e-9
    effective_change = cone_readings["effective_new"] - cone_readings["effective_old"]
    total_change = cone_readings["total_new"] - cone_readings["total_old"]
    assert (effective_change - total_change).abs().max() <= 1e-9
    effective = cone_readings["effective_new"] / cone_readings["effective_old"]
    most = 1 + (UNIT_WEIGHT_RATIO - 1) * (
        cone_readings["total_old"] / cone_readings["effective_old"]
    )
    assert (effective >= 1 - 1e-12).all()
    assert (effective <= most * (1 + 1e-12)).all()


def test_the_first_reading_has_its_pore_pressure_only_in_the_new(
    old: SimpleNamespace,
) -> None:
    # The audit, section 11: the old code never sets the pore pressure of the
    # first reading, so its effective stress there is its total stress; the
    # new sets it. Example A's readings every 0.02 m from 1.5 m with the
    # water at 0 m (the audit's own case): the old code 27.45 kPa at the
    # first reading, the new 12.74, as the audit has it.
    readings = uniform_sounding(8.0, 0.05, 0.05, 20.0, 0.02, from_depth_m=1.5)
    sounding = MadeUpSounding(
        "A from 1.5 m",
        readings["depth_m"],
        readings["qc_mpa"],
        readings["fs_mpa"],
        readings["u2_mpa"],
        0.0,
        0.8,
    )
    both = readings_of_both(old, sounding, AUDIT)
    first, second = both.iloc[0], both.iloc[1]
    assert first["effective_old"] == first["total_old"]
    assert first["effective_new"] == pytest.approx(
        first["total_new"] - WATER_KN_PER_M3 * 1.5, rel=1e-12
    )
    assert first["effective_old"] == pytest.approx(27.45, abs=0.005)
    assert first["effective_new"] == pytest.approx(12.74, abs=0.005)
    # From the second reading on, the old code sets it as the new does.
    assert second["pore_old"] == pytest.approx(second["pore_new"], rel=1e-12)


# Andrus et al. (2007), Holocene, new / old by band of effective stress and by
# the step of the stepped normalisation from qt the reading ends at
# (``stepped_step``). Pleistocene's is Holocene's to the power 0.912 / 0.989
# (test_andrus_differs_only_by_the_index), a little nearer 1.
# Measured: each seed's median of the group, and its share within 1 % where
# the seed's group has LEAST_GROUP_FOR_A_SHARE readings, over the 25 seeds of
# the module's docstring; the bounds from their mean and spread as it says. A
# share is not asserted (None) where too few seeds had a group that large.
ANDRUS_BY_GROUP = [
    # band, step, median from, to, share within 1 % from, to
    # 1,375 to 3,989 readings a seed; medians 0.9519 to 0.9693 (mean 0.9612,
    # sd 0.0047); shares 0.123 to 0.205 (16 seeds): the old limit of 1.7 no
    # longer applied at the first step, and Robertson's own n of about 0.9
    # there, not 1.
    (SHALLOW, 1, 0.942, 0.980, 0.05, 0.26),
    # 5,237 to 8,772; 0.9995 to 0.9998; 0.661 to 0.772 (mean 0.708, sd 0.030)
    (SHALLOW, 2, 0.994, 1.005, 0.58, 0.83),
    # 873 to 2,085; 0.9970 to 0.9987; a share in 2 seeds only
    (SHALLOW, 3, 0.992, 1.003, None, None),
    # 7,474 to 11,231; 1.0001; 1.000: clay-like, unchanged
    (MIDDLE, 1, 0.995, 1.006, 0.97, 1.00),
    # 10,752 to 14,225; 0.9951 to 0.9974 (sd 0.0007); 0.562 to 0.712 (mean
    # 0.650, sd 0.036)
    (MIDDLE, 2, 0.991, 1.002, 0.50, 0.80),
    # 80 to 268; 0.9948 to 1.0009 (24 seeds; mean 0.9980, sd 0.0015)
    (MIDDLE, 3, 0.992, 1.004, None, None),
    # 4,563 to 13,517; 1.0001; 1.000: clay-like, unchanged
    (DEEP, 1, 0.995, 1.006, 0.97, 1.00),
    # 5,566 to 11,021; 0.9587 to 0.9765 (mean 0.9668, sd 0.0042); 0.039 to
    # 0.236 (mean 0.121, sd 0.051): the stepped n of 0.5 where Robertson's is
    # 0.89 to 0.985 in the worst readings, and the gross qt of the later
    # steps.
    (DEEP, 2, 0.949, 0.984, 0.00, 0.33),
]


@pytest.mark.parametrize(
    ("band", "step", "median_from", "median_to", "share_from", "share_to"),
    ANDRUS_BY_GROUP,
)
def test_andrus_by_band_and_step(
    cone_readings: pd.DataFrame,
    band: str,
    step: int,
    median_from: float,
    median_to: float,
    share_from: float | None,
    share_to: float | None,
) -> None:
    # Andrus et al. (2007) eq. 5 with Robertson and Wride's (1998) Ic in the
    # new code, Robertson's (2009) in the old: the index alone differs. Two
    # groups move, the new lower:
    # - clay-like readings near the surface (step 1 under 58.8 kPa): the new
    #   first step, n = 1 of the net qt without a limit, gives a large
    #   normalised resistance and a low Ic; the old code's limit of 1.7 on
    #   (pa/s'v)^n a small one and a high Ic. In the worst reading of seed
    #   20261203 (0.776), Ic 3.365 old, 2.701 by Robertson's own procedure
    #   without the limit, 2.604 stepped: 86 % of the change is the limit,
    #   the rest that Robertson's n there is 0.88, not 1. Median 4 % lower,
    #   the worst 23 %.
    # - readings that end at the second step above 150 kPa: n = 0.5 where
    #   Robertson's n grows with the stress (0.89 to 0.985 in the 50 worst
    #   of seed 20261203), and the second and third steps normalise the
    #   gross qt without taking the total stress off (Hegazy and Mayne eq. 3
    #   and 4): in that seed's worst reading (0.901), Ic 2.592 old, 2.386
    #   stepped on the net qt, 2.333 as built, about a fifth of the change.
    #   Median 3 % lower, the worst 11 %.
    # Clay-like readings at 58.8 kPa and more are unchanged (median 1.0001);
    # the other groups move by under 1 % in median.
    for seed, readings in by_seed(cone_readings):
        group = readings[(readings["band"] == band) & (readings["andrus_step"] == step)]
        if len(group) < LEAST_GROUP:
            continue
        found = ratio(group, "andrus_2007_holocene")
        assert median_from <= found.median() <= median_to, seed
        if share_from is not None and len(group) >= LEAST_GROUP_FOR_A_SHARE:
            assert share_to is not None
            assert share_from <= share_within(found, 0.01) <= share_to, seed


def test_no_reading_above_100_kpa_ends_at_the_third_step(
    cone_readings: pd.DataFrame,
) -> None:
    # Above pa, q1N at n = 0.5, (q/pa) (pa/s'v)^0.5, is above Q = (q - sv)/s'v;
    # both being under 10^3.47 (as at every reading here), the second Ic is
    # below the first, and a reading that is not clay-like at the first step
    # is not at the second either. So the groups above have no third step
    # above 150 kPa.
    deep = cone_readings["effective_new"] > 100
    assert not (deep & (cone_readings["hegazy_step"] == 3)).any()
    assert not (deep & (cone_readings["andrus_step"] == 3)).any()


def test_robertson_2009_differs_where_the_old_limit_binds(
    cone_readings: pd.DataFrame,
) -> None:
    # Robertson (2009) eq. [6] to [9] and [11] (the audit, sections 6 and
    # 11): the old code limits (pa/s'v)^n at 1.7 and stops its iteration at
    # |dn| < 0.01; the new has no limit and iterates to 1e-10. The readings
    # are told apart by the old code's own (pa/s'v)^n, its stress and its
    # final n (``old_cn``), so the band of the new stress plays no part.
    # Measured on the five seeds (the seeds 11 to 15 in brackets):
    # Measured on the 25 seeds of the module's docstring (on its 30 checking
    # seeds in brackets):
    # - old factor at most 1.7, the limit not binding: the loose iteration
    #   and the unit weight of water. |new / old - 1| at most 0.00337 to
    #   0.00443 a seed (0.00332 to 0.00478), its 99th percentile 0.00185 to
    #   0.00275 (0.00201 to 0.00290). Asserted: at most 0.0055 and 0.0035, for
    #   each seed (the mean and some 8 and 5 standard deviations).
    # - old factor above 1.8, well into the limit (7,119 to 8,325 a seed;
    #   6,721 to 8,558): new / old at least 1.01241 to 1.01367 (1.01228 to
    #   1.01357), median 1.114 to 1.143 (1.110 to 1.147). Asserted: every
    #   reading above 1.01, the median at least 1.08, for each seed. With the
    #   old limit put back into the new code, new / old is at most 1.0026
    #   there.
    # - between 1.7 and 1.8 (667 to 875 a seed): the old code limited with
    #   the n of the round before its last, so a reading can be either side
    #   of the limit (the least new / old 0.99997); not asserted.
    for seed, readings in by_seed(cone_readings):
        found = ratio(readings, "robertson_2009")
        not_binding = readings["old_cn"] <= 1.7
        well_into = readings["old_cn"] > 1.8
        assert well_into.sum() > 1000, seed
        difference = (found[not_binding] - 1).abs()
        assert difference.max() <= 0.0055, seed
        assert difference.quantile(0.99) <= 0.0035, seed
        assert found[well_into].min() > 1.01, seed
        assert found[well_into].median() >= 1.08, seed


# Hegazy and Mayne (2006), new / old by band of effective stress and by the
# step of the stepped normalisation from qc the reading ends at. Measured and
# asserted as for Andrus et al. above, with the share of readings where the
# new is higher in place of the share within 1 %; that share is asserted only
# where the group moves (its median is not within 1 % of 1): elsewhere it is
# the sign of noise (0.54 to 0.90 over the seeds above 150 kPa at step 1).
HEGAZY_BY_GROUP = [
    # band, step, median from, to, share new higher from, to
    # 1,381 to 4,001 readings a seed; medians 1.1218 to 1.2073 (mean 1.1585,
    # sd 0.0234); shares 0.9995 to 1 (16 seeds): clay-like near the surface,
    # the unlimited first step.
    (SHALLOW, 1, 1.064, 1.253, 0.96, 1.00),
    # 5,232 to 8,766; 1.0005 to 1.0013
    (SHALLOW, 2, 0.995, 1.006, None, None),
    # 857 to 2,109; 1.0045 to 1.0083 (sd 0.0009)
    (SHALLOW, 3, 1.001, 1.012, None, None),
    # 7,536 to 11,305; 1.0020 to 1.0038
    (MIDDLE, 1, 0.997, 1.008, None, None),
    # 10,696 to 14,124; 1.0055 to 1.0106 (mean 1.0080, sd 0.0015)
    (MIDDLE, 2, 1.001, 1.015, None, None),
    # 82 to 262; 0.9979 to 1.0106 (24 seeds; mean 1.0056, sd 0.0034)
    (MIDDLE, 3, 0.991, 1.020, None, None),
    # 4,584 to 13,592; 1.0005 to 1.0051 (sd 0.0009)
    (DEEP, 1, 0.996, 1.007, None, None),
    # 5,475 to 10,902; 1.0520 to 1.0974 (mean 1.0766, sd 0.0115); 0.905 to
    # 1 (mean 0.974, sd 0.023): n = 0.5 where Robertson's n grows towards 1
    # (the audit's example D: old / new 0.900).
    (DEEP, 2, 1.030, 1.123, 0.88, 1.00),
]


@pytest.mark.parametrize(
    ("band", "step", "median_from", "median_to", "share_from", "share_to"),
    HEGAZY_BY_GROUP,
)
def test_hegazy_mayne_2006_by_band_and_step(
    cone_readings: pd.DataFrame,
    band: str,
    step: int,
    median_from: float,
    median_to: float,
    share_from: float | None,
    share_to: float | None,
) -> None:
    # Hegazy and Mayne (2006) eq. 2a to 6 (the audit, section 7): the old
    # code feeds the correlation Robertson's (2009) Qtn and Ic (from qt, a
    # continuous n, limited at 1.7); the new the paper's stepped
    # normalisation from qc, without a limit at the first step (n = 1,
    # clay-like) and with the limit of 1.7 at the second (n = 0.5) and the
    # third (n = 0.75). Two groups move, the new higher: clay-like readings
    # near the surface (median 16 % higher, the worst more than 3 times),
    # and readings ending at the second step above 150 kPa (median 7 %, the
    # worst 34 %); the others by under 1 % in median.
    for seed, readings in by_seed(cone_readings):
        group = readings[(readings["band"] == band) & (readings["hegazy_step"] == step)]
        if len(group) < LEAST_GROUP:
            continue
        found = ratio(group, "hegazy_mayne_2006")
        assert median_from <= found.median() <= median_to, seed
        if share_from is not None and len(group) >= LEAST_GROUP_FOR_A_SHARE:
            assert share_to is not None
            assert share_from <= float((found > 1).mean()) <= share_to, seed
