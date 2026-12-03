"""The Vs30 step against vs_calc, the module it was rewritten from.

Where the environment variable ``GEX_VS_CALC_DIR`` names the folder that
holds ``vs_calc``, these tests feed the same made-up soundings, boreholes and
profiles to the old code and to the new, and state where the two are equal
and where, and by how much, they differ: the record of what the rewrite
changed. With the variable unset every test is skipped. The old code is
imported here only, inside the tests, and nothing is written to its folder;
nothing of the package imports it.

The inputs are made up: the audit's uniform soundings A to D (the audit of the
correlations of vs_calc, 3 December 2026, section 8), 50 seeded random
soundings, 50 seeded random boreholes with logs, and seeded random profiles of
Vs. No real data. Every bound of a difference by design was measured on these
inputs: each carries, in a comment, the figures measured (the least, the
median and the greatest), and is a little outside them.

The first reading of a sounding is left out of every comparison of the CPT
correlations: the old code never sets its pore pressure (the audit, section
11), which ``test_the_first_reading_has_its_pore_pressure_only_in_the_new``
states by itself.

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

from geotech_extract.vs30 import cone, cone_correlations, profile, spt, spt_correlations
from tests.vs30.making import default_unit_weights, soil_log, uniform_sounding

OLD_CODE_FOLDER = os.environ.get("GEX_VS_CALC_DIR", "")

pytestmark = pytest.mark.skipif(
    not OLD_CODE_FOLDER,
    reason="GEX_VS_CALC_DIR does not name the folder that holds vs_calc",
)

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
BANDS = ("under 58.8 kPa", "58.8 to 150 kPa", "above 150 kPa")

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
    """Import vs_calc from the folder GEX_VS_CALC_DIR names, writing nothing there."""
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
    friction ratio from 0.3 to 8 %. Silts and clays have qc above the
    overburden (0.018 MPa a metre) at every depth. u2 is from -0.02 to
    0.005 MPa above the water; hydrostatic within 10 % in sands below it,
    and above hydrostatic by up to 0.1 MPa in silts and by 0.05 to 0.3 MPa
    in clays.
    """
    rng = np.random.default_rng(seed)
    kinds = {
        # kind: (least and greatest qc of a layer in MPa), (least and
        # greatest friction ratio in %), whether qc stands above the
        # overburden.
        "sand": ((5.0, 30.0), (0.3, 1.2), False),
        "loose sand": ((0.5, 4.0), (0.3, 1.0), False),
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
                f"random sounding {number}",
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
                f"random borehole {number}",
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


def random_profile(rng: np.random.Generator, depth_m: np.ndarray) -> np.ndarray:
    """A made-up profile of Vs: 2 to 8 layers of 80 to 600 m/s, with scatter."""
    layer_count = int(rng.integers(2, 9))
    tops_m = np.sort(rng.uniform(0.0, depth_m[-1], layer_count - 1))
    layer_vs = np.exp(rng.uniform(math.log(80.0), math.log(600.0), layer_count))
    layer = np.searchsorted(tops_m, depth_m, side="right")
    return layer_vs[layer] * np.exp(rng.normal(0.0, 0.1, depth_m.size))


# The CPT readings of both codes, side by side


def hegazy_step(state: cone.ConeState) -> np.ndarray:
    """The step of Hegazy and Mayne's normalisation each reading ends in.

    Hegazy and Mayne (2006) eq. 2a to 4, as ``cone.stepped_normalisation``
    takes them from qc: 1 where the first Ic (n = 1) is above 2.6; else 3
    where the second (n = 0.5, limited at 1.7) is above 2.6; else 2.
    """
    net_kpa = state.qc_kpa - state.total_stress_kpa
    effective_kpa = state.effective_stress_kpa
    friction_term = (np.log10(state.fs_kpa / net_kpa * 100) + 1.22) ** 2
    first_ic = np.sqrt((3.47 - np.log10(net_kpa / effective_kpa)) ** 2 + friction_term)
    second = state.qc_kpa / PA_KPA * np.minimum((PA_KPA / effective_kpa) ** 0.5, 1.7)
    second_ic = np.sqrt((3.47 - np.log10(second)) ** 2 + friction_term)
    return np.where(first_ic > 2.6, 1, np.where(second_ic > 2.6, 3, 2))


def readings_of_both(old: SimpleNamespace, sounding: MadeUpSounding) -> pd.DataFrame:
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
        # The old code's (pa/s'v)^n, before its limit of 1.7 (CPT.py).
        "old_cn": (0.1 / cpt.effStress) ** cpt.n,
        "andrus_ic_new": cone.stepped_normalisation(state, resistance_kpa=state.qt_kpa)[
            1
        ],
        "hegazy_step": hegazy_step(state),
    }
    for new_name, old_name in CONE_NAMES.items():
        columns["new_" + new_name] = cone_correlations.CONE_CORRELATIONS[new_name](
            state
        )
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
    """The readings of the audit's examples and the random soundings, but the first."""
    soundings = the_audits_examples() + random_soundings(50, seed=20261203)
    every = pd.concat(
        [readings_of_both(old, sounding) for sounding in soundings], ignore_index=True
    )
    later = every[every["reading"] > 0].reset_index(drop=True)
    # 54,838 readings of 54 soundings; every one has a value by every
    # correlation in both codes.
    assert len(later) == 54_838
    assert later.filter(regex="^(new|old)_").notna().all().all()
    return later


def ratio(readings: pd.DataFrame, name: str) -> pd.Series:
    """New over old of a correlation, reading by reading."""
    return readings["new_" + name] / readings["old_" + name]


def least_and_greatest(values: pd.Series) -> tuple[float, float]:
    """The least and the greatest of some values."""
    return float(values.min()), float(values.max())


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
    last = cone_readings.groupby("sounding").last()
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
    rng = np.random.default_rng(1)
    compared = 0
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
                # Neither gives Boore (2004) from under 10 m: the old code
                # raises, the new gives a reason.
                assert boore_2004.vs30_m_per_s is None
                with pytest.raises(IndexError):
                    _ = old_average.vs30
        compared += 1
    assert compared == 61


def test_the_standard_deviation_of_vs30_carries_the_profiles_through_the_slope(
    old: SimpleNamespace,
) -> None:
    # The old code: sqrt(0.2^2 + (ln(10) sigma)^2) (VsProfile.calc_vs30); the
    # new carries the profile's 0.2 through the relation's slope, b of Boore
    # (2004) Table 2 or c1 + 2 c2 log10 VsZ of Boore et al. (2011) eq. 2
    # (the audit, section 20). So new^2 - old^2 = (slope^2 - 1) 0.2^2, and
    # the two are equal at 30 m (0.2, with no extrapolation).
    rng = np.random.default_rng(1)
    for depth_m in profiles_to_whole_metres(rng):
        vs_m_per_s = random_profile(rng, depth_m)
        estimates = profile.vs30_of(
            depth_m, vs_m_per_s, profile_ln_stddev=PROFILE_LN_STDDEV, min_readings=2
        )
        whole_m = math.floor(depth_m[-1])
        if whole_m >= 30:
            old_sd = old_profile(old, depth_m, vs_m_per_s, "boore_2004").vs30_sd
            assert estimates[0].ln_stddev == equal(old_sd)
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
    ("spacing_m", "first_m", "greatest"),
    [
        # Every 0.02 m, off the grid of 0.02 m: where the midpoint is below d
        # the lower reading holds for up to 5 mm more in the old code.
        # Measured: 23 of the 50 differ, the greatest by 4.66e-4 relative (a
        # layer of 80 m/s beside one of 600 m/s), the median 2e-15. No
        # direction: 13 higher, 10 lower.
        (0.02, None, 4.7e-4),
        # Every 1.5 m from 1 m: the readings about d are d - 1 and d + 0.5,
        # whose midpoint is below d, so the lower holds for 0.25 m more in
        # the old code (about 30 m, 29.5 and 31, whose midpoint is above).
        # Measured: 45 of the 50 differ, the greatest by 4.97e-2, the median
        # by 1.4e-3; 18 higher, 27 lower.
        (1.5, 1.0, 0.0498),
        # Every 1 m from 0.5 m: the midpoint of the readings about d is d.
        # Measured: the greatest difference 4.4e-16, equal.
        (1.0, 0.5, 1e-9),
    ],
)
def test_the_average_where_the_deepest_reading_is_not_at_a_whole_metre(
    old: SimpleNamespace, spacing_m: float, first_m: float | None, greatest: float
) -> None:
    # The whole metres of the deepest reading, d (or 30 m), lie between two
    # readings. The new code cuts the staircase at d: the upper reading holds
    # down to the midpoint of the two (or to d, if that is above d), the
    # lower from the midpoint to d. The old code (VsProfile.__init__), where
    # the midpoint is below d, moves the lower reading up to d, so that it
    # holds from the midpoint of the upper reading and d, which is shallower;
    # where the midpoint is at d or above, it puts the upper reading's Vs at
    # d, so that the upper reading holds down to d, as in the new code.
    rng = np.random.default_rng(3)
    differences = []
    for depth_m in off_the_metre(rng, spacing_m, first_m):
        vs_m_per_s = random_profile(rng, depth_m)
        to_m = min(math.floor(depth_m[-1]), 30)
        new = profile.time_averaged_velocity(depth_m, vs_m_per_s, to_m)
        old_vsz = old_profile(old, depth_m, vs_m_per_s, "boore_2011").vsz
        differences.append(new / old_vsz - 1)
    assert np.max(np.abs(differences)) <= greatest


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
def tests_of_both(old: SimpleNamespace) -> pd.DataFrame:
    """Every test of the random boreholes by both codes, with its log and without."""
    rows = []
    weights = unit_weights()
    for borehole in random_boreholes(50, seed=3122026):
        for with_log in (True, False):
            old_spt = old_borehole(old, borehole, with_log=with_log)
            old_brandenberg, _, old_depth, old_stress = old.brandenberg_2010(old_spt)
            old_kwak, _, _, old_kwak_stress = old.kwak_2015(old_spt)
            assert np.array_equal(old_depth, borehole.depth_m), "every N60 is above 0"
            assert np.array_equal(old_stress, old_kwak_stress)
            soils = soils_of_the_tests(borehole, with_log=with_log)
            layers = log_of(borehole) if with_log else []
            for index, depth_m in enumerate(borehole.depth_m.tolist()):
                rows.append(
                    {
                        "borehole": borehole.name,
                        "with_log": with_log,
                        "water_at_a_top": borehole.water_depth_m in borehole.tops_m,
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
    # 808 tests of 50 boreholes, each with its log and without; ten
    # boreholes have the water at one of their tops.
    assert len(tests) == 2 * 808
    assert tests.loc[tests["water_at_a_top"], "borehole"].nunique() == 10
    assert set(tests["soil"]) == {*FOUR_SOILS, *OTHER_MATERIALS}
    return tests


def test_brandenberg_is_equal_given_the_same_n60_and_stress(
    tests_of_both: pd.DataFrame,
) -> None:
    # Brandenberg et al. (2010) eq. 4.1 and Table 4.1 in both (the audit,
    # section 12): sand and silt by their rows, every other soil and
    # material by clay's, in both. Measured: identical.
    found = tests_of_both["new_brandenberg"] / tests_of_both["old_brandenberg"]
    assert found.to_numpy() == equal(1.0)


def test_kwak_is_equal_under_50_in_the_four_soils(tests_of_both: pd.DataFrame) -> None:
    # Kwak et al. (2015) eq. 1 and Table 3, 1 <= N < 50, soil groups 2 to 5
    # (the audit, section 13), in both; ash is clay in both. N, not N60,
    # chooses the row in the new code; the old code has one row. Measured:
    # identical, in 1,181 tests.
    same = tests_of_both[
        (tests_of_both["n_value"] < 50)
        & tests_of_both["soil"].isin([*FOUR_SOILS, "ash"])
    ]
    assert len(same) == 1181
    assert (same["new_kwak"] / same["old_kwak"]).to_numpy() == equal(1.0)


@pytest.mark.parametrize(
    ("soil", "least", "greatest"),
    [
        # Measured new / old: least, median, greatest (tests).
        ("sand", 1.144, 1.251),  # 1.1446, 1.1938, 1.2502 (31): new higher
        ("gravel", 1.128, 1.225),  # 1.1283, 1.1562, 1.2247 (26): new higher
        ("clay", 0.809, 1.104),  # 0.80918, 0.97023, 1.1038 (170)
        ("silt", 0.413, 1.977),  # 0.41314, 0.94605, 1.9763 (29)
    ],
)
def test_kwak_takes_the_refusal_row_from_50(
    tests_of_both: pd.DataFrame, soil: str, least: float, greatest: float
) -> None:
    # Kwak et al. (2015) Table 3, N >= 50: the new code takes the refusal
    # row, in which Vs depends on s'v alone (b1 = 0); the old code
    # extrapolated the first row with N60 (the audit, sections 13 and 21).
    # The difference grows with N60 and with how far s'v is from where the
    # two rows cross: silt's refusal row (b2 0.643) is steep.
    refused = tests_of_both[
        (tests_of_both["n_value"] >= 50) & (tests_of_both["soil"] == soil)
    ]
    found_least, found_greatest = least_and_greatest(
        refused["new_kwak"] / refused["old_kwak"]
    )
    assert least <= found_least
    assert found_greatest <= greatest


@pytest.mark.parametrize(
    ("group", "refused", "least", "greatest"),
    [
        # Measured new / old: least, median, greatest (tests).
        # Sandstone, siltstone and basalt.
        ("rock", False, 0.897, 1.430),  # 0.89768, 1.2392, 1.4293 (57)
        ("rock", True, 1.318, 1.835),  # 1.3190, 1.6665, 1.8346 (6): new higher
        # Cobbles and boulders.
        ("gravel", False, 0.855, 1.323),  # 0.85518, 1.1785, 1.3222 (30)
        ("gravel", True, 1.146, 1.426),  # 1.1460, 1.2328, 1.4250 (9): new higher
        # Peat: new lower.
        ("organic", False, 0.683, 0.943),  # 0.68322, 0.84156, 0.94240 (15)
        ("organic", True, 0.674, 0.702),  # 0.67410, 0.69850, 0.70180 (4)
        # Topsoil, asphalt and concrete.
        ("fill", False, 0.897, 1.191),  # 0.89784, 1.0058, 1.1910 (49)
        ("fill", True, 0.853, 1.059),  # 0.85303, 0.99049, 1.0588 (6)
    ],
)
def test_kwak_gives_other_materials_their_own_groups(
    tests_of_both: pd.DataFrame,
    group: str,
    refused: bool,
    least: float,
    greatest: float,
) -> None:
    # Kwak et al. (2015), p. 1921 and Table 3: rock, gravel, organic soil and
    # peat, and surface soil and fill are groups of their own, each with both
    # rows; the old code gave every material but the four soils clay's
    # first row (the audit, sections 13 and 22).
    others = tests_of_both[
        tests_of_both["soil"].isin(OTHER_MATERIALS)
        & (tests_of_both["soil"].map(spt.KWAK_GROUP_OF) == group)
        & ((tests_of_both["n_value"] >= 50) == refused)
    ]
    found_least, found_greatest = least_and_greatest(
        others["new_kwak"] / others["old_kwak"]
    )
    assert least <= found_least
    assert found_greatest <= greatest


def test_the_effective_stress_of_a_borehole_is_equal_where_the_old_code_gives_one(
    tests_of_both: pd.DataFrame,
) -> None:
    # The total stress summed layer by layer from the unit weights of the
    # log's soils, split at the water, less 9.81 (z - water depth), at the
    # test's depth plus 0.3048 m, in both (the audit, section 15); without a
    # log, clay of 16 and 18 kN/m3 throughout in both. Measured: the
    # greatest difference 5.6e-16 relative with the log (the ten boreholes
    # with the water at a top included), 3.3e-16 without.
    found = tests_of_both["new_stress"] / tests_of_both["old_stress"]
    assert found.to_numpy() == equal(1.0)


def test_the_old_code_fails_where_the_water_is_at_a_top_its_sums_miss(
    old: SimpleNamespace,
) -> None:
    # vs_calc splits the layers at the water twice, in SPT.__init__ and again
    # in utils.effective_stress_from_layers, each time at the running sums of
    # the thicknesses. Where the water is at a top that the sum misses by a
    # rounding (2.3 + 13.100000000000001 = 15.400000000000002, not 15.4),
    # the first split adds a sliver of a layer, the second another, and
    # np.interp is given 5 bottoms and 6 stresses: ValueError. The new code
    # takes the tops as given.

    def borehole_of_log(
        tops_m: list[float], soils: list[str], water_m: float, bottom_m: float
    ) -> MadeUpBorehole:
        """Tests at every whole metre of a log from 1 m to 1 m above its bottom."""
        depth_m = np.arange(1.0, bottom_m - 0.5, 1.0)
        return MadeUpBorehole(
            "a log",
            depth_m,
            np.full(depth_m.size, 10.0),
            np.asarray(tops_m),
            tuple(soils),
            bottom_m,
            water_m,
            75.0,
            150.0,
        )

    failing = borehole_of_log([0.0, 2.3, 15.4, 21.8], list(FOUR_SOILS), 15.4, 24.8)
    with pytest.raises(ValueError, match="same length"):
        stresses_of_both(old, failing)
    # The same log with tops whose sums are exact: equal.
    exact = borehole_of_log([0.0, 2.25, 15.5, 21.75], list(FOUR_SOILS), 15.5, 24.75)
    old_stress, new_stress = stresses_of_both(old, exact)
    assert new_stress == equal(old_stress)

    # How often: 1,000 seeded logs of 2 to 8 layers of the four soils, tops
    # on a grid of 0.1 m, to 8 to 30 m, the water at one of their tops.
    # Measured: 2 fail; where the old code gives a stress it is the new's
    # (the greatest difference 6.7e-16 relative).
    rng = np.random.default_rng(4)
    failed = 0
    for _ in range(1000):
        layer_count = int(rng.integers(2, 9))
        bottom_m = round(float(rng.uniform(8.0, 30.0)), 1)
        grid_m = np.round(np.arange(0.1, bottom_m - 0.05, 0.1), 1)
        tops_m = np.r_[0.0, np.sort(rng.choice(grid_m, layer_count - 1, replace=False))]
        soils = [str(rng.choice(FOUR_SOILS)) for _ in range(layer_count)]
        borehole = borehole_of_log(
            tops_m.tolist(), soils, float(rng.choice(tops_m[1:])), bottom_m
        )
        try:
            old_stress, new_stress = stresses_of_both(old, borehole)
        except ValueError as error:
            assert "same length" in str(error)
            failed += 1
            continue
        assert new_stress == equal(old_stress)
    assert 1 <= failed <= 3


# Soundings: the CPT correlations and the stresses


def test_mcgann_2018_is_equal_where_u2_is_0_and_differs_by_qt_over_qc_elsewhere(
    cone_readings: pd.DataFrame,
) -> None:
    # McGann et al. (2018) eq. 6 (the audit, section 2): the new code takes
    # qt, the old qc; with u2 of 0, qt is qc (example C, and the old batch,
    # which gave McGann's correlations a u2 of 0). Elsewhere new / old is
    # (qt / qc)^0.0074 exactly. Measured: the relation to 6.7e-16; new / old
    # from 0.99988 to 1.00142.
    found = ratio(cone_readings, "mcgann_2018")
    expected = (cone_readings["qt_kpa"] / cone_readings["qc_kpa"]) ** 0.0074
    assert found.to_numpy() == equal(expected.to_numpy())
    example_c = cone_readings[cone_readings["sounding"] == "C"]
    assert ratio(example_c, "mcgann_2018").to_numpy() == equal(1.0)


def test_mcgann_2015_differs_by_fs_to_the_0_0002(cone_readings: pd.DataFrame) -> None:
    # McGann et al. (2015) as their report prints it (eq. 4.10): fs^0.0832;
    # the old code fs^0.083 (the audit, section 1). New / old is fs^0.0002
    # exactly, fs in kPa. Measured: the relation to 4.4e-16; new / old from
    # 1.00010 to 1.00127 (fs from 1.7 to 576 kPa), within the brief's 0.15 %.
    found = ratio(cone_readings, "mcgann_2015")
    expected = cone_readings["fs_kpa"] ** 0.0002
    assert found.to_numpy() == equal(expected.to_numpy())
    assert 1 < found.min()
    assert found.max() <= 1.0013


def test_the_cooper_marl_is_equal(cone_readings: pd.DataFrame) -> None:
    # Andrus et al. (2007) eq. 9 from qt in both (the audit, section 5).
    # Measured: the greatest difference 4.4e-16.
    found = ratio(cone_readings, "andrus_2007_tertiary_cooper_marl")
    assert found.to_numpy() == equal(1.0)


def test_andrus_differs_only_by_the_index(cone_readings: pd.DataFrame) -> None:
    # Andrus et al. (2007) eq. 5 and 7 from qt in both (the audit, sections 3
    # and 4): the old code feeds them Robertson's (2009) Ic, the new the
    # stepped index of Robertson and Wride (1998) from qt. Given the same Ic
    # they are equal: new / old is (new Ic / old Ic) to the exponent of Ic.
    # Measured: the relation to 6.7e-16.
    index_ratio = cone_readings["andrus_ic_new"] / cone_readings["old_ic"]
    for name, exponent in (
        ("andrus_2007_holocene", 0.989),
        ("andrus_2007_pleistocene", 0.912),
    ):
        found = ratio(cone_readings, name)
        assert found.to_numpy() == equal((index_ratio**exponent).to_numpy())


@pytest.mark.parametrize(
    ("name", "band", "least", "greatest"),
    [
        # Measured new / old: least, median, greatest, of 10,551, 23,092 and
        # 21,195 readings by band.
        # 0.77609, 0.99824, 1.0248
        ("andrus_2007_holocene", BANDS[0], 0.776, 1.025),
        # 0.95663, 1.0000, 1.0198
        ("andrus_2007_holocene", BANDS[1], 0.956, 1.020),
        # 0.90116, 1.0001, 1.0121
        ("andrus_2007_holocene", BANDS[2], 0.901, 1.013),
        # 0.79156, 0.99838, 1.0229
        ("andrus_2007_pleistocene", BANDS[0], 0.791, 1.023),
        # 0.95994, 1.0000, 1.0182
        ("andrus_2007_pleistocene", BANDS[1], 0.959, 1.019),
        # 0.90849, 1.0001, 1.0112
        ("andrus_2007_pleistocene", BANDS[2], 0.908, 1.012),
    ],
)
def test_andrus_by_band_of_effective_stress(
    cone_readings: pd.DataFrame, name: str, band: str, least: float, greatest: float
) -> None:
    # The index alone differs (test_andrus_differs_only_by_the_index). The
    # median is within 0.2 % in every band (measured: 0.18 % at most), but
    # only 58 % (under 58.8 kPa), 83 % and 60 % (above 150 kPa) of the
    # readings are within 1 %, and the tails are long, the new lower:
    # - near the surface, clay-like readings: Robertson's n of 1 with its
    #   limit of 1.7 gives a small Qtn and an Ic of about 3.4; the stepped
    #   first step, n = 1 without a limit, a large one and an Ic of about
    #   2.6 (at 0.3 m and 5 kPa: 3.37 against 2.60, Andrus 22 % lower);
    # - at depth, intermediate soils (Robertson's Ic 1.8 to 2.6, n 0.7 to
    #   0.9 as the stress grows): the stepped n of 0.5 gives an Ic lower by
    #   about 0.25, Andrus up to 10 % lower.
    readings = cone_readings[cone_readings["band"] == band]
    found = ratio(readings, name)
    found_least, found_greatest = least_and_greatest(found)
    assert least <= found_least
    assert found_greatest <= greatest
    assert abs(found.median() - 1) <= 0.002


def test_unit_weight_and_stresses_differ_by_the_unit_weight_of_water(
    cone_readings: pd.DataFrame,
) -> None:
    # Robertson and Cabal (2010), the audit, section 10: the old code takes
    # 9.80665 kN/m3 for the water in the unit weight, the new 9.81, so a unit
    # weight from the equation is higher in the new by 9.81 / 9.80665
    # (0.034 %), and one at the floor of 14 kN/m3 is 14 in both. Measured: 29
    # readings at the floor in both, 2 at the floor in the old alone; the
    # others the ratio to 4.4e-16. The total stress sums them: measured new
    # / old from 1.00018 to 1.00034. The pore pressure is equal, so the
    # effective stresses differ by what the total stresses do: measured
    # 1.7e-13 kPa at most; new / old from 1.00018 to 1.000747. All within
    # the brief's 0.15 %.
    unit_weight = cone_readings["unit_weight_new"] / cone_readings["unit_weight_old"]
    from_the_equation = cone_readings["unit_weight_old"] > 14
    assert unit_weight[from_the_equation].to_numpy() == pytest.approx(
        UNIT_WEIGHT_RATIO, rel=1e-12
    )
    assert (unit_weight[cone_readings["unit_weight_new"] == 14] == 1).all()
    assert unit_weight.between(1, UNIT_WEIGHT_RATIO * (1 + 1e-12)).all()
    total = cone_readings["total_new"] / cone_readings["total_old"]
    assert total.between(1, UNIT_WEIGHT_RATIO * (1 + 1e-12)).all()
    assert (cone_readings["pore_new"] - cone_readings["pore_old"]).abs().max() <= 1e-9
    effective = cone_readings["effective_new"] / cone_readings["effective_old"]
    assert effective.between(1, 1.00075).all()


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
    both = readings_of_both(old, sounding)
    first, second = both.iloc[0], both.iloc[1]
    assert first["effective_old"] == first["total_old"]
    assert first["effective_new"] == pytest.approx(
        first["total_new"] - WATER_KN_PER_M3 * 1.5, rel=1e-12
    )
    assert first["effective_old"] == pytest.approx(27.45, abs=0.005)
    assert first["effective_new"] == pytest.approx(12.74, abs=0.005)
    # From the second reading on, the old code sets it as the new does.
    assert second["pore_old"] == pytest.approx(second["pore_new"], rel=1e-12)


def test_robertson_2009_differs_where_the_old_limit_binds(
    cone_readings: pd.DataFrame,
) -> None:
    # Robertson (2009) eq. [6] to [9] and [11] (the audit, sections 6 and
    # 11): the old code limits (pa/s'v)^n at 1.7 and stops its iteration at
    # |dn| < 0.01; the new has no limit and iterates to 1e-10.
    found = ratio(cone_readings, "robertson_2009")
    binds = cone_readings["old_cn"] > 1.7
    # Where the old limit does not bind (46,204 readings): the loose
    # iteration and the unit weight of water alone. Measured: |new / old -
    # 1| at most 0.00386, median 1.1e-4, 99th percentile 0.0023.
    assert (found[~binds] - 1).abs().max() <= 0.0039
    # Where it binds (8,634 readings, all under 58.8 kPa): the new is higher
    # in every one. Measured new / old: least 1.00005, median 1.126, 95th
    # percentile 1.652, greatest 2.956 (2 cm below the surface).
    found_least, found_greatest = least_and_greatest(found[binds])
    assert found_least > 1
    assert found_greatest <= 2.957
    assert set(cone_readings.loc[binds, "band"]) == {BANDS[0]}


@pytest.mark.parametrize(
    ("band", "step", "least", "greatest"),
    [
        # Measured new / old: least, median, greatest (readings).
        (BANDS[0], 1, 0.9999, 3.071),  # 0.99995, 1.1948, 3.0708 (3,029)
        (BANDS[0], 2, 0.917, 1.092),  # 0.91710, 1.0009, 1.0912 (5,797)
        (BANDS[0], 3, 0.979, 1.036),  # 0.97940, 1.0058, 1.0351 (1,725)
        (BANDS[1], 1, 0.985, 1.030),  # 0.98581, 1.0019, 1.0294 (11,362)
        (BANDS[1], 2, 0.930, 1.098),  # 0.93014, 1.0081, 1.0974 (11,461)
        (BANDS[1], 3, 0.985, 1.031),  # 0.98525, 1.0004, 1.0309 (269)
        (BANDS[2], 1, 0.978, 1.019),  # 0.97828, 1.0011, 1.0187 (10,836)
        (BANDS[2], 2, 0.984, 1.276),  # 0.98436, 1.0699, 1.2757 (10,359)
    ],
)
def test_hegazy_mayne_2006_by_band_and_step(
    cone_readings: pd.DataFrame, band: str, step: int, least: float, greatest: float
) -> None:
    # Hegazy and Mayne (2006) eq. 2a to 6 (the audit, section 7): the old
    # code feeds the correlation Robertson's (2009) Qtn and Ic (from qt, a
    # continuous n, limited at 1.7); the new the paper's stepped
    # normalisation from qc, without a limit at the first step (n = 1,
    # clay-like) and with the limit of 1.7 at the second (n = 0.5) and the
    # third (n = 0.75). No reading above 150 kPa ends in the third step.
    readings = cone_readings[
        (cone_readings["band"] == band) & (cone_readings["hegazy_step"] == step)
    ]
    found_least, found_greatest = least_and_greatest(
        ratio(readings, "hegazy_mayne_2006")
    )
    assert least <= found_least
    assert found_greatest <= greatest


def test_hegazy_mayne_2006_is_higher_in_the_new_where_its_steps_say_so(
    cone_readings: pd.DataFrame,
) -> None:
    found = ratio(cone_readings, "hegazy_mayne_2006")
    steps = cone_readings.groupby(["band", "hegazy_step"], observed=True).size()
    assert (BANDS[2], 3) not in steps.index
    # Clay-like readings under 58.8 kPa (step 1): the unlimited first step
    # gives much more. Measured: new higher in 3,028 of 3,029 (99.97 %), the
    # one lower by 5e-5; median 1.195.
    clay_like_shallow = (cone_readings["band"] == BANDS[0]) & (
        cone_readings["hegazy_step"] == 1
    )
    assert (found[clay_like_shallow] > 1).mean() >= 0.999
    # Intermediate and sandy readings above 150 kPa (step 2): n = 0.5 where
    # Robertson's n grows with the stress towards 1, so more in the new (the
    # audit's example D: old / new 0.900). Measured: new higher in 96.2 %,
    # median 1.070, greatest 1.276.
    sandy_deep = (cone_readings["band"] == BANDS[2]) & (
        cone_readings["hegazy_step"] == 2
    )
    assert (found[sandy_deep] > 1).mean() >= 0.96
    assert found[sandy_deep].median() >= 1.06
