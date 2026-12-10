import dataclasses
import math
import warnings
from collections.abc import Generator
from contextlib import contextmanager

import numpy as np
import pytest

from geotech_extract.vs30 import profile
from geotech_extract.vs30.profile import (
    BOORE_2004,
    BOORE_2011,
    DIRECT,
    VS30_METHODS,
    Vs30,
    time_averaged_velocity,
    vs30_of,
)

# The package's defaults: Foster et al. (2019)'s 0.2 (audit section 20) and two
# usable readings.
PROFILE_LN_STDDEV = 0.2
MIN_READINGS = 2
AUDIT_REL = 5e-5

DOES_NOT_REACH_30_M = "the profile does not reach 30 m"
REACHES_30_M = "the profile reaches 30 m"
SHALLOWER_THAN_10_M = "the profile is shallower than 10 m"
SHALLOWER_THAN_5_M = "the profile is shallower than 5 m"


@contextmanager
def no_warning() -> Generator[None]:
    """Turn every warning, and every floating-point error of numpy, into an error."""
    with warnings.catch_warnings(), np.errstate(all="raise"):
        warnings.simplefilter("error")
        yield


def constant_profile(vs_m_per_s: float, to_depth_m: float) -> tuple[np.ndarray, ...]:
    """Make a profile of one Vs, a reading every 0.5 m from 0.5 m to a depth.

    Parameters
    ----------
    vs_m_per_s : float
        The Vs of every reading.
    to_depth_m : float
        The depth of the deepest reading: a whole number of half metres.

    Returns
    -------
    tuple[np.ndarray, ...]
        The depths and the velocities.
    """
    depth_m = np.linspace(0.5, to_depth_m, round(to_depth_m / 0.5))
    return depth_m, np.full(depth_m.size, vs_m_per_s)


def estimates(
    depth_m: np.ndarray | list[float],
    vs_m_per_s: np.ndarray | list[float],
    *,
    profile_ln_stddev: float = PROFILE_LN_STDDEV,
    min_readings: int = MIN_READINGS,
) -> dict[str, Vs30]:
    """Give the three estimates of a profile by method, with no warning allowed.

    Parameters
    ----------
    depth_m : np.ndarray | list[float]
        The depth of each reading.
    vs_m_per_s : np.ndarray | list[float]
        The Vs of each reading.
    profile_ln_stddev : float
        The standard deviation of ln Vs of the profile.
    min_readings : int
        The fewest usable readings that make a profile.

    Returns
    -------
    dict[str, Vs30]
        The estimates by method.
    """
    with no_warning():
        results = vs30_of(
            np.asarray(depth_m, dtype=float),
            np.asarray(vs_m_per_s, dtype=float),
            profile_ln_stddev=profile_ln_stddev,
            min_readings=min_readings,
        )
    assert tuple(result.method for result in results) == VS30_METHODS
    return {result.method: result for result in results}


def boore_2004_vs30(row_m: int, vsz_m_per_s: float) -> float:
    """Boore (2004) Table 2: ``log10 Vs30 = a + b log10 VsZ``, row of ``row_m``."""
    a, b, _ = profile.BOORE_2004_COEFFICIENTS[row_m]
    return 10 ** (a + b * math.log10(vsz_m_per_s))


def boore_2011_vs30(row_m: int, vsz_m_per_s: float) -> float:
    """Boore, Thompson and Cadet (2011) eq. 2 and Table 2, row of ``row_m``."""
    c0, c1, c2, _ = profile.BOORE_2011_COEFFICIENTS[row_m]
    x = math.log10(vsz_m_per_s)
    return 10 ** (c0 + c1 * x + c2 * x**2)


def assert_estimate(result: Vs30, vs30_m_per_s: float, ln_stddev: float) -> None:
    """Assert an estimate with a value: equal at 1e-6 relative, and no reason."""
    assert result.reason is None
    assert result.vs30_m_per_s == pytest.approx(vs30_m_per_s, rel=1e-6)
    assert result.ln_stddev == pytest.approx(ln_stddev, rel=1e-6)


def assert_no_estimate(result: Vs30, reason: str) -> None:
    """Assert an estimate with no value and the reason given."""
    assert result.reason == reason
    assert result.vs30_m_per_s is None
    assert result.ln_stddev is None


def test_the_methods_and_their_order() -> None:
    assert VS30_METHODS == ("direct", "boore_2004", "boore_2011")
    assert (DIRECT, BOORE_2004, BOORE_2011) == VS30_METHODS


# ---------------------------------------------------------------- the staircase


def test_the_average_of_a_two_layer_staircase_by_hand() -> None:
    # Audit section 17; Boore (2004) eq. 1 and 2: VsZ = z / tt(z). Readings at
    # 1 m (100 m/s) and 4 m (250 m/s): the first holds from 0 to the midpoint
    # of 2.5 m, the second from 2.5 m to the depth of the average.
    depth_m = np.array([1.0, 4.0])
    vs_m_per_s = np.array([100.0, 250.0])

    with no_warning():
        to_6_m = time_averaged_velocity(depth_m, vs_m_per_s, 6.0)
        to_3_m = time_averaged_velocity(depth_m, vs_m_per_s, 3.0)
        to_2_m = time_averaged_velocity(depth_m, vs_m_per_s, 2.0)
        to_4_m = time_averaged_velocity(depth_m, vs_m_per_s, 4.0)

    # Below the last reading, the last holds to the depth of the average.
    assert to_6_m == pytest.approx(6.0 / (2.5 / 100.0 + 3.5 / 250.0), rel=1e-12)
    assert to_4_m == pytest.approx(4.0 / (2.5 / 100.0 + 1.5 / 250.0), rel=1e-12)
    # Above a midpoint the staircase is cut at the depth of the average.
    assert to_3_m == pytest.approx(3.0 / (2.5 / 100.0 + 0.5 / 250.0), rel=1e-12)
    assert to_2_m == pytest.approx(100.0, rel=1e-12)


def test_the_average_of_three_readings_takes_both_midpoints() -> None:
    # Readings at 2, 6 and 7 m: 0 to 4 m, 4 to 6.5 m, 6.5 to 10 m.
    depth_m = np.array([2.0, 6.0, 7.0])
    vs_m_per_s = np.array([120.0, 180.0, 300.0])

    value = time_averaged_velocity(depth_m, vs_m_per_s, 10.0)

    expected = 10.0 / (4.0 / 120.0 + 2.5 / 180.0 + 3.5 / 300.0)
    assert value == pytest.approx(expected, rel=1e-12)


def test_the_average_shares_a_depth_between_its_readings() -> None:
    # Audit section 17, the midpoint rule: of readings at 1 m (110), 4 m (150),
    # 4 m (400) and 12 m (260), the first at 4 m holds from 2.5 m down to 4 m,
    # the second from 4 m to the midpoint of 8 m. The review's figure: 198.34.
    depth_m = np.array([1.0, 4.0, 4.0, 12.0])
    vs_m_per_s = np.array([110.0, 150.0, 400.0, 260.0])

    with no_warning():
        value = time_averaged_velocity(depth_m, vs_m_per_s, 10.0)

    by_hand = 10.0 / (2.5 / 110.0 + 1.5 / 150.0 + 4.0 / 400.0 + 2.0 / 260.0)
    assert value == pytest.approx(by_hand, rel=1e-12)
    assert value == pytest.approx(198.34, rel=AUDIT_REL)
    # Of three readings at 2 m, the middle one holds no thickness.
    three = time_averaged_velocity(
        np.array([2.0, 2.0, 2.0]), np.array([100.0, 900.0, 300.0]), 5.0
    )
    assert three == pytest.approx(5.0 / (2.0 / 100.0 + 3.0 / 300.0), rel=1e-12)


def test_lists_and_integer_arrays_are_taken_as_floats() -> None:
    depth = [1, 4, 4, 12]
    vs = [110, 150, 400, 260]
    integer_depth_m, integer_vs_m_per_s = np.array(depth), np.array(vs)
    assert integer_depth_m.dtype.kind == integer_vs_m_per_s.dtype.kind == "i"
    float_depth_m = np.array(depth, dtype=float)
    float_vs_m_per_s = np.array(vs, dtype=float)

    average = time_averaged_velocity(float_depth_m, float_vs_m_per_s, 10.0)
    assert time_averaged_velocity(depth, vs, 10) == average  # ty: ignore[invalid-argument-type]
    assert time_averaged_velocity(integer_depth_m, integer_vs_m_per_s, 10) == average

    profiles = {
        "floats": (float_depth_m, float_vs_m_per_s),
        "lists": (depth, vs),
        "integer arrays": (integer_depth_m, integer_vs_m_per_s),
    }
    results = {
        given: vs30_of(
            depth_m,  # ty: ignore[invalid-argument-type]
            vs_m_per_s,  # ty: ignore[invalid-argument-type]
            profile_ln_stddev=PROFILE_LN_STDDEV,
            min_readings=MIN_READINGS,
        )
        for given, (depth_m, vs_m_per_s) in profiles.items()
    }
    assert results["floats"][1].reason is None
    assert results["lists"] == results["floats"]
    assert results["integer arrays"] == results["floats"]


def test_the_average_of_a_constant_profile_is_its_velocity() -> None:
    depth_m, vs_m_per_s = constant_profile(210.0, 15.0)

    assert time_averaged_velocity(depth_m, vs_m_per_s, 15.0) == pytest.approx(
        210.0, rel=1e-12
    )
    assert time_averaged_velocity(depth_m[:1], vs_m_per_s[:1], 7.3) == pytest.approx(
        210.0, rel=1e-12
    )


@pytest.mark.parametrize(
    ("depth_m", "vs_m_per_s", "to_depth_m", "message"),
    [
        ([], [], 5.0, "at least one reading"),
        ([[1.0, 2.0]], [[100.0, 100.0]], 5.0, "one dimension"),
        ([1.0, 2.0], [100.0], 5.0, "length"),
        ([2.0, 1.0], [100.0, 100.0], 5.0, "in order of depth"),
        ([1.0, 4.0, 3.0], [100.0, 100.0, 100.0], 5.0, "in order of depth"),
        ([0.0, 1.0], [100.0, 100.0], 5.0, "Every depth"),
        ([math.nan, 1.0], [100.0, 100.0], 5.0, "Every depth"),
        ([1.0, 2.0], [math.nan, 100.0], 5.0, "Every Vs"),
        ([1.0, 2.0], [0.0, 100.0], 5.0, "Every Vs"),
        ([1.0, 2.0], [100.0, -100.0], 5.0, "Every Vs"),
        ([1.0, 2.0], [100.0, 100.0], 0.0, "depth of the average"),
        ([1.0, 2.0], [100.0, 100.0], math.nan, "depth of the average"),
        ([1.0, 2.0], [100.0, 100.0], math.inf, "depth of the average"),
    ],
)
def test_a_profile_the_average_cannot_take_is_refused(
    depth_m: list, vs_m_per_s: list, to_depth_m: float, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        time_averaged_velocity(np.array(depth_m), np.array(vs_m_per_s), to_depth_m)


# ---------------------------------------------- the audit's worked examples


def test_boore_2004_from_15_m() -> None:
    # Audit section 18; Boore (2004) Table 2: constant 210 m/s to 15 m gives
    # 249.51. The slope of Boore 2004 is b = 1.0263 (row of 15 m) and its
    # sigma 0.045925 (audit section 18 prints it).
    depth_m, vs_m_per_s = constant_profile(210.0, 15.0)

    results = estimates(depth_m, vs_m_per_s)

    assert results[BOORE_2004].vs30_m_per_s == pytest.approx(249.51, rel=AUDIT_REL)
    ln_stddev = math.hypot(1.0263 * PROFILE_LN_STDDEV, math.log(10) * 0.045925)
    assert results[BOORE_2004].ln_stddev == pytest.approx(ln_stddev, rel=1e-6)
    assert results[BOORE_2004].reason is None
    assert_no_estimate(results[DIRECT], DOES_NOT_REACH_30_M)
    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(15, 210.0), rel=1e-6
    )


def test_boore_2011_and_boore_2004_from_10_m() -> None:
    # Audit section 19: constant 200 m/s to 10 m gives 331.00 by Boore,
    # Thompson and Cadet (2011) eq. 2 and Table 2, and 257.2 by Boore (2004)
    # Table 2 (four digits printed, so rel 5e-4).
    depth_m, vs_m_per_s = constant_profile(200.0, 10.0)

    results = estimates(depth_m, vs_m_per_s)

    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(331.00, rel=AUDIT_REL)
    assert results[BOORE_2004].vs30_m_per_s == pytest.approx(257.2, rel=5e-4)
    assert_no_estimate(results[DIRECT], DOES_NOT_REACH_30_M)


def test_boore_2011_from_5_m() -> None:
    # Audit section 19; Boore, Thompson and Cadet (2011) eq. 2 and Table 2:
    # constant 150 m/s to 5 m gives 328.67.
    depth_m, vs_m_per_s = constant_profile(150.0, 5.0)

    results = estimates(depth_m, vs_m_per_s)

    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(328.67, rel=AUDIT_REL)
    assert_no_estimate(results[DIRECT], DOES_NOT_REACH_30_M)
    assert_no_estimate(results[BOORE_2004], SHALLOWER_THAN_10_M)


def test_a_constant_profile_to_30_m_is_its_velocity() -> None:
    # audit_numbers_output.txt, "boore_2004 z=30 VsZ=210.0": Vs30 210.00 and a
    # standard deviation of 0.2000, the profile's alone.
    depth_m, vs_m_per_s = constant_profile(210.0, 30.0)

    results = estimates(depth_m, vs_m_per_s)

    assert results[DIRECT].vs30_m_per_s == pytest.approx(210.00, rel=AUDIT_REL)
    assert results[DIRECT].ln_stddev == PROFILE_LN_STDDEV
    assert results[DIRECT].reason is None


def test_the_standard_deviation_takes_boore_2011s_slope() -> None:
    # Audit section 20: d log Vs30 / d log VsZ = c1 + 2 c2 log10 VsZ is 0.81 at
    # 5 m and 150 m/s (audit_numbers_output.txt: 0.807). The row of 5 m of
    # Boore, Thompson and Cadet (2011) Table 2: c1 = 1.318, c2 = -0.1174,
    # sigma = 0.119 (log10).
    depth_m, vs_m_per_s = constant_profile(150.0, 5.0)
    slope = 1.318 + 2 * -0.1174 * math.log10(150.0)
    assert round(slope, 2) == 0.81

    results = estimates(depth_m, vs_m_per_s)

    expected = math.sqrt((slope * 0.2) ** 2 + (math.log(10) * 0.119) ** 2)
    assert results[BOORE_2011].ln_stddev == pytest.approx(expected, rel=1e-6)
    # The same profile with no uncertainty of its own: Boore's residual alone.
    alone = estimates(depth_m, vs_m_per_s, profile_ln_stddev=0.0)
    assert alone[BOORE_2011].ln_stddev == pytest.approx(math.log(10) * 0.119, rel=1e-6)
    assert alone[BOORE_2011].vs30_m_per_s == results[BOORE_2011].vs30_m_per_s


@pytest.mark.parametrize(
    ("table", "row_m", "printed"),
    [
        # Audit section 18 (Boore 2004, row of 15 m) and section 19 (Boore 2011,
        # rows of 10 and 5 m): sqrt(0.2^2 + (ln 10 sigma)^2), the old code's
        # standard deviation without the slope, printed to four places.
        ("2004", 15, 0.2262),
        ("2011", 10, 0.2782),
        ("2011", 5, 0.3392),
    ],
)
def test_the_sigmas_give_the_old_codes_standard_deviations(
    table: str, row_m: int, printed: float
) -> None:
    if table == "2004":
        sigma_log10 = profile.BOORE_2004_COEFFICIENTS[row_m][2]
    else:
        sigma_log10 = profile.BOORE_2011_COEFFICIENTS[row_m][3]

    old_standard_deviation = math.hypot(0.2, math.log(10) * sigma_log10)

    assert old_standard_deviation == pytest.approx(printed, abs=5e-5)


# ------------------------------------------------------------------ the tables


def test_the_tables_have_a_row_for_every_whole_metre() -> None:
    # Boore (2004) Table 2: d = 10 to 29 m; Boore, Thompson and Cadet (2011)
    # Table 2: z = 5 to 29 m.
    assert list(profile.BOORE_2004_COEFFICIENTS) == list(range(10, 30))
    assert list(profile.BOORE_2011_COEFFICIENTS) == list(range(5, 30))
    assert all(len(row) == 3 for row in profile.BOORE_2004_COEFFICIENTS.values())
    assert all(len(row) == 4 for row in profile.BOORE_2011_COEFFICIENTS.values())


def test_the_first_and_last_rows_of_both_tables() -> None:
    # Boore (2004) Table 2, d = 10 and 29 m (a, b, sigma); Boore, Thompson and
    # Cadet (2011) Table 2, z = 5 and 29 m (c0, c1, c2, sigma): the digits of
    # the audit's own transcription of both tables, made with the papers at
    # hand (audit_numbers.py lines 262 to 286), which every cell of both module
    # tables equals; the audit found vs_calc's tables equal to it (sections 18
    # and 19). The first rows also meet the audit's worked examples above
    # (257.2 from d = 10; 328.67 and 0.3392 from z = 5), and 0.045925, the
    # sigma of d = 15 m, is printed in section 18.
    boore_2004 = profile.BOORE_2004_COEFFICIENTS
    boore_2011 = profile.BOORE_2011_COEFFICIENTS
    assert boore_2004[10] == (0.042062, 1.0292, 0.07126)
    assert boore_2004[29] == (0.00043143, 1.0015, 0.0027355)
    assert boore_2004[15][2] == 0.045925
    assert boore_2011[5] == (0.2046, 1.318, -0.1174, 0.119)
    assert boore_2011[29] == (-0.04612, 1.040, -0.007618, 0.003)


def test_the_tables_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        profile.BOORE_2004_COEFFICIENTS[30] = (0.0, 1.0, 0.0)  # ty: ignore[invalid-assignment]
    with pytest.raises(TypeError):
        profile.BOORE_2011_COEFFICIENTS[4] = (0.0, 1.0, 0.0, 0.0)  # ty: ignore[invalid-assignment]


# ---------------------------------------------------------- which method, when


def test_a_profile_to_30_4_m_is_averaged_to_30_m() -> None:
    # Audit section 17: readings at 10 m (150 m/s), 20 m (250 m/s) and 30.4 m
    # (400 m/s) hold 0 to 15 m, 15 to 25.2 m and 25.2 to 30 m.
    results = estimates([10.0, 20.0, 30.4], [150.0, 250.0, 400.0])

    by_hand = 30.0 / (15.0 / 150.0 + 10.2 / 250.0 + 4.8 / 400.0)
    assert_estimate(results[DIRECT], by_hand, PROFILE_LN_STDDEV)
    assert_no_estimate(results[BOORE_2004], REACHES_30_M)
    assert_no_estimate(results[BOORE_2011], REACHES_30_M)


@pytest.mark.parametrize(
    ("deepest_m", "direct", "boore_2004", "boore_2011"),
    [
        # Review focus 5. A whole number is the row expected (30 for direct: the
        # average to 30 m); a string is the reason expected.
        (4.99, DOES_NOT_REACH_30_M, SHALLOWER_THAN_10_M, SHALLOWER_THAN_5_M),
        (5.0, DOES_NOT_REACH_30_M, SHALLOWER_THAN_10_M, 5),
        (9.99, DOES_NOT_REACH_30_M, SHALLOWER_THAN_10_M, 9),
        (10.0, DOES_NOT_REACH_30_M, 10, 10),
        (29.99, DOES_NOT_REACH_30_M, 29, 29),
        (30.0, 30, REACHES_30_M, REACHES_30_M),
    ],
)
def test_the_methods_follow_the_whole_metres_of_the_deepest_reading(
    deepest_m: float,
    direct: str | int,
    boore_2004: str | int,
    boore_2011: str | int,
) -> None:
    depth_m = np.append(np.arange(1.0, math.ceil(deepest_m)), deepest_m)
    vs_m_per_s = np.full(depth_m.size, 200.0)

    results = estimates(depth_m, vs_m_per_s)

    expected_value = {
        DIRECT: lambda _row: 200.0,
        BOORE_2004: lambda row: boore_2004_vs30(row, 200.0),
        BOORE_2011: lambda row: boore_2011_vs30(row, 200.0),
    }
    for method, expected in zip(
        VS30_METHODS, (direct, boore_2004, boore_2011), strict=True
    ):
        if isinstance(expected, str):
            assert_no_estimate(results[method], expected)
        else:
            assert results[method].reason is None
            assert results[method].vs30_m_per_s == pytest.approx(
                expected_value[method](expected), rel=1e-6
            )


def test_boore_takes_the_average_to_the_whole_metres_not_to_the_deepest() -> None:
    # The deepest reading is at 9.99 m: d = 9, and the average is to 9 m, where
    # the fast reading at 9.99 m (its layer starts at 9.495 m) has no part.
    depth_m = np.append(np.arange(1.0, 10.0), 9.99)
    vs_m_per_s = np.append(np.full(9, 100.0), 1000.0)

    results = estimates(depth_m, vs_m_per_s)

    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(9, 100.0), rel=1e-6
    )


def test_the_average_to_the_whole_metres_takes_a_reading_below_them() -> None:
    # Readings at 5 m (100 m/s) and 10.8 m (300 m/s): d = 10, and the second
    # holds from the midpoint of 7.9 m to 10 m.
    results = estimates([5.0, 10.8], [100.0, 300.0])

    vsz = 10.0 / (7.9 / 100.0 + 2.1 / 300.0)
    assert results[BOORE_2004].vs30_m_per_s == pytest.approx(
        boore_2004_vs30(10, vsz), rel=1e-6
    )
    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(10, vsz), rel=1e-6
    )


# ------------------------------------------------------------ usable readings


def test_one_usable_reading_is_too_few() -> None:
    expected = "fewer than 2 usable readings"

    for depth_m, vs_m_per_s in (
        ([12.0], [200.0]),
        ([6.0, 12.0], [math.nan, 200.0]),
        ([6.0, 12.0], [0.0, 200.0]),
        ([], []),
    ):
        results = estimates(depth_m, vs_m_per_s)
        for method in VS30_METHODS:
            assert_no_estimate(results[method], expected)


def test_the_reason_names_the_fewest_readings_given() -> None:
    depth_m, vs_m_per_s = constant_profile(200.0, 12.0)

    results = estimates(depth_m[:4], vs_m_per_s[:4], min_readings=5)
    for method in VS30_METHODS:
        assert_no_estimate(results[method], "fewer than 5 usable readings")

    # With one reading allowed, one reading at 12 m is a profile.
    alone = estimates([12.0], [200.0], min_readings=1)
    assert alone[BOORE_2004].vs30_m_per_s == pytest.approx(
        boore_2004_vs30(12, 200.0), rel=1e-6
    )


def test_a_vs_that_is_nan_or_not_above_0_is_left_out() -> None:
    depth_m, vs_m_per_s = constant_profile(200.0, 12.0)
    vs_m_per_s[3] = 350.0
    with_holes = vs_m_per_s.copy()
    with_holes[[1, 5, 9]] = [math.nan, 0.0, -40.0]
    kept = np.isfinite(with_holes) & (with_holes > 0)

    assert estimates(depth_m, with_holes) == estimates(depth_m[kept], vs_m_per_s[kept])


def test_the_deepest_usable_reading_sets_the_depth() -> None:
    # The reading at 10.0 m has no Vs: the deepest usable is at 9.5 m, d = 9.
    depth_m, vs_m_per_s = constant_profile(200.0, 10.0)
    vs_m_per_s[-1] = math.nan

    results = estimates(depth_m, vs_m_per_s)

    assert_no_estimate(results[BOORE_2004], SHALLOWER_THAN_10_M)
    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(9, 200.0), rel=1e-6
    )


def test_readings_out_of_order_are_put_in_order_of_depth() -> None:
    depth_m = np.array([1.0, 4.0, 7.5, 9.0, 12.0, 15.5])
    vs_m_per_s = np.array([110.0, 140.0, 180.0, 210.0, 260.0, 300.0])
    shuffled = np.array([4, 0, 5, 2, 1, 3])

    assert estimates(depth_m[shuffled], vs_m_per_s[shuffled]) == estimates(
        depth_m, vs_m_per_s
    )


def test_readings_at_one_depth_both_make_the_profile() -> None:
    # Audit section 17, the midpoint rule: the midpoint of two readings at 4 m
    # is 4 m, so the first given holds from 2.5 m down to 4 m and the second
    # from 4 m to the midpoint of 8 m with the reading at 12 m (as vs_calc's
    # convert_to_midpoint does). d = 12.
    results = estimates([1.0, 4.0, 4.0, 12.0], [110.0, 150.0, 400.0, 260.0])

    vsz = 12.0 / (2.5 / 110.0 + 1.5 / 150.0 + 4.0 / 400.0 + 4.0 / 260.0)
    assert results[BOORE_2004].vs30_m_per_s == pytest.approx(
        boore_2004_vs30(12, vsz), rel=1e-6
    )
    assert results[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(12, vsz), rel=1e-6
    )


def test_readings_at_one_depth_each_count_as_a_usable_reading() -> None:
    three = estimates([4.0, 4.0, 12.0], [150.0, 400.0, 260.0], min_readings=3)
    assert three[BOORE_2004].reason is None
    assert three[BOORE_2011].reason is None

    # The first given holds down to 12 m, the second only from 12 m on: the
    # average to d = 12 m is the first's Vs.
    two = estimates([12.0, 12.0], [200.0, 300.0])
    assert_no_estimate(two[DIRECT], DOES_NOT_REACH_30_M)
    assert two[BOORE_2004].vs30_m_per_s == pytest.approx(
        boore_2004_vs30(12, 200.0), rel=1e-6
    )
    assert two[BOORE_2011].vs30_m_per_s == pytest.approx(
        boore_2011_vs30(12, 200.0), rel=1e-6
    )


def test_of_readings_at_one_depth_the_order_given_stands() -> None:
    # The order of two readings at one depth matters, and is the order given.
    assert estimates([12.0, 12.0], [300.0, 200.0])[BOORE_2004].vs30_m_per_s == (
        pytest.approx(boore_2004_vs30(12, 300.0), rel=1e-6)
    )
    # Out of order, the sort keeps the order given at one depth: 400 above 150.
    assert estimates([4.0, 12.0, 1.0, 4.0], [400.0, 260.0, 110.0, 150.0]) == estimates(
        [1.0, 4.0, 4.0, 12.0], [110.0, 400.0, 150.0, 260.0]
    )
    # A reading with no usable Vs is left out; the other at its depth stays.
    assert estimates(
        [1.0, 4.0, 4.0, 12.0], [110.0, math.nan, 400.0, 260.0]
    ) == estimates([1.0, 4.0, 12.0], [110.0, 400.0, 260.0])


def test_nothing_given_is_changed() -> None:
    # Read-only arrays: a write raises. The second pair is in order, for the
    # average, which takes no other.
    depth_m = np.array([4.0, 1.0, 4.0, 12.0, 31.0])
    vs_m_per_s = np.array([150.0, 110.0, math.nan, 0.0, 260.0])
    ordered_depth_m = np.array([1.0, 4.0, 31.0])
    ordered_vs_m_per_s = np.array([110.0, 150.0, 260.0])
    given = [depth_m, vs_m_per_s, ordered_depth_m, ordered_vs_m_per_s]
    copies = [array.copy() for array in given]
    for array in given:
        array.setflags(write=False)

    vs30_of(
        depth_m,
        vs_m_per_s,
        profile_ln_stddev=PROFILE_LN_STDDEV,
        min_readings=MIN_READINGS,
    )
    time_averaged_velocity(ordered_depth_m, ordered_vs_m_per_s, 30.0)

    for array, copy in zip(given, copies, strict=True):
        np.testing.assert_array_equal(array, copy)


TWO = ([1.0, 2.0], [100.0, 100.0])


@pytest.mark.parametrize(
    ("profile_arrays", "profile_ln_stddev", "min_readings", "message"),
    [
        (([[1.0, 2.0]], [[100.0, 100.0]]), 0.2, 2, "one dimension"),
        (([1.0, 2.0], [100.0]), 0.2, 2, "length"),
        (([0.0, 2.0], [100.0, 100.0]), 0.2, 2, "Every depth"),
        (([-1.0, 2.0], [100.0, 100.0]), 0.2, 2, "Every depth"),
        (([math.nan, 2.0], [math.nan, 100.0]), 0.2, 2, "Every depth"),
        (([math.inf, 2.0], [100.0, 100.0]), 0.2, 2, "Every depth"),
        (TWO, 0.2, 0, "min_readings"),
        (TWO, -0.1, 2, "profile_ln_stddev"),
        (TWO, math.nan, 2, "profile_ln_stddev"),
        (TWO, math.inf, 2, "profile_ln_stddev"),
    ],
)
def test_a_profile_that_cannot_be_read_is_refused(
    profile_arrays: tuple[list, list],
    profile_ln_stddev: float,
    min_readings: int,
    message: str,
) -> None:
    depth_m, vs_m_per_s = (np.array(values) for values in profile_arrays)

    with pytest.raises(ValueError, match=message):
        vs30_of(
            depth_m,
            vs_m_per_s,
            profile_ln_stddev=profile_ln_stddev,
            min_readings=min_readings,
        )


def test_an_estimate_is_frozen() -> None:
    result = Vs30(DIRECT, 200.0, 0.2, None)

    with pytest.raises(dataclasses.FrozenInstanceError):
        result.vs30_m_per_s = 300.0  # ty: ignore[invalid-assignment]


def test_each_method_averages_to_its_depth() -> None:
    """direct to 30 m; Boore (2004) and Boore et al. (2011) to d, the whole metres."""
    assert profile.averaged_to_m(profile.DIRECT, 12.7) == 30.0
    assert profile.averaged_to_m(profile.DIRECT, 41.0) == 30.0
    for method in (profile.BOORE_2004, profile.BOORE_2011):
        assert profile.averaged_to_m(method, 12.7) == 12.0
        assert profile.averaged_to_m(method, 26.0) == 26.0
    with pytest.raises(ValueError, match="not a Vs30 method"):
        profile.averaged_to_m("mcgann_2015", 12.0)


def test_the_estimates_are_the_averages_to_those_depths() -> None:
    depth_m = np.arange(0.5, 31.0, 0.5)
    vs_m_per_s = 150.0 + 4.0 * depth_m
    direct, _, _ = profile.vs30_of(
        depth_m, vs_m_per_s, profile_ln_stddev=0.2, min_readings=2
    )
    assert direct.vs30_m_per_s == profile.time_averaged_velocity(
        depth_m, vs_m_per_s, profile.averaged_to_m(profile.DIRECT, depth_m[-1])
    )
    shorter = depth_m <= 12.7
    _, boore_2004, _ = profile.vs30_of(
        depth_m[shorter], vs_m_per_s[shorter], profile_ln_stddev=0.2, min_readings=2
    )
    a, b, _ = profile.BOORE_2004_COEFFICIENTS[12]
    vsz = profile.time_averaged_velocity(
        depth_m[shorter],
        vs_m_per_s[shorter],
        profile.averaged_to_m(profile.BOORE_2004, depth_m[shorter][-1]),
    )
    assert boore_2004.vs30_m_per_s == 10 ** (a + b * math.log10(vsz))
