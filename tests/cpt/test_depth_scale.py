"""Tests for judging the unit of a sounding's depths from the step between them."""

import random

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import depth_scale
from geotech_extract.parameters import cpt_parameters

_THRESHOLDS = cpt_parameters(load_defaults()["parameters"]).infer_wrong_units_thresholds


def _every(step: float, to: float) -> list[float]:
    """Return depths from one step down to ``to``, one step apart."""
    return [round(step * row, 6) for row in range(1, round(to / step) + 1)]


def _shuffled(depths: list[float]) -> list[float]:
    return random.Random(7).sample(depths, len(depths))


@pytest.mark.parametrize(
    ("depths", "factor"),
    [
        # Metres, a reading every centimetre or two, to any depth of sounding.
        (_every(0.01, 25.0), 1.0),
        (_every(0.02, 0.9), 1.0),
        (_every(0.005, 12.0), 1.0),
        (_every(0.2, 18.0), 1.0),
        # The order of the rows and repeated depths say nothing of the unit.
        (_shuffled(_every(0.02, 20.0)), 1.0),
        (_every(0.02, 20.0)[::-1], 1.0),
        ([depth for depth in _every(0.01, 10.0) for _ in range(3)], 1.0),
        # A count of centimetres, whatever the length of the sounding.
        (_every(1.0, 1050.0), 0.01),
        (_every(1.0, 90.0), 0.01),
        (_every(2.0, 4500.0), 0.01),
        # Millimetres.
        (_every(10.0, 25000.0), 0.001),
        # Depths in metres that were divided by 100 because their header said cm.
        (_every(0.0001, 0.25), 100.0),
    ],
)
def test_the_unit_of_depths_is_judged_from_their_step(
    depths: list[float], factor: float
) -> None:
    assert depth_scale.depth_factor(depths, _THRESHOLDS) == factor


def test_of_two_units_that_fit_the_one_with_the_more_usual_step_is_taken() -> None:
    # A step of 5 to 8,000: 5 cm to 80 m, or 5 mm to 8 m. A cone that records
    # every 5 mm is far more common than one that records every 5 cm.
    assert depth_scale.depth_factor(_every(5.0, 8000.0), _THRESHOLDS) == 0.001


@pytest.mark.parametrize(
    "depths",
    [
        # Three distinct depths over many rows are not a sounding's depths.
        [6.3] * 400 + [15.5] * 400 + [15.88] * 200,
        # No unit makes a sounding of these: 1 cm steps to 400 m.
        _every(0.01, 400.0),
        [],
        [1.5],
    ],
)
def test_depths_that_no_unit_fits_are_left_as_they_are(depths: list[float]) -> None:
    assert depth_scale.depth_factor(depths, _THRESHOLDS) == 1.0


def test_depths_written_as_negative_numbers_are_judged_alike() -> None:
    depths = [-depth for depth in _every(1.0, 1050.0)]

    assert depth_scale.depth_factor(depths, _THRESHOLDS) == 0.01
