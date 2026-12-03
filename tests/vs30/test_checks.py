import math

import numpy as np
import pytest

from geotech_extract.vs30.checks import require_finite


@pytest.mark.parametrize("value", [1e-300, 0.5, 5, 30.0, np.float64(3.0)])
@pytest.mark.parametrize("above_zero", [True, False])
def test_a_finite_number_above_0_passes(value: float, above_zero: bool) -> None:
    require_finite(value, "The depth", above_zero=above_zero)


@pytest.mark.parametrize("value", [0, 0.0, -0.0])
def test_0_passes_only_where_0_will_do(value: float) -> None:
    require_finite(value, "The depth", above_zero=False)
    with pytest.raises(ValueError) as raised:
        require_finite(value, "The depth", above_zero=True)
    assert str(raised.value) == (
        f"The depth must be a finite number above 0, not {value}."
    )


@pytest.mark.parametrize(
    "value", [math.nan, math.inf, -math.inf, -1.0, -1e-300, np.float64("nan")]
)
def test_what_is_not_finite_or_is_below_0_is_refused_in_the_words_of_its_rule(
    value: float,
) -> None:
    with pytest.raises(ValueError) as raised:
        require_finite(value, "N60", above_zero=True)
    assert str(raised.value) == f"N60 must be a finite number above 0, not {value}."
    with pytest.raises(ValueError) as raised:
        require_finite(value, "The top of a layer", above_zero=False)
    assert str(raised.value) == (
        f"The top of a layer must be a finite number of 0 or more, not {value}."
    )
