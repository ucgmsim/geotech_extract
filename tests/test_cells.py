"""The rules that turn a cell or a value into text, a number or nothing."""

import math

import numpy as np
import pandas as pd
import pytest

from geotech_extract.cells import (
    cell_at,
    compared,
    given,
    holds_something,
    number_of_text,
    strict_number,
    text_of,
    whole_number_text,
)


@pytest.mark.parametrize(
    ("cell", "holds"),
    [
        (None, False),
        (math.nan, False),
        (np.float64("nan"), False),
        ("", False),
        ("  \t ", False),
        ("x", True),
        (" 0 ", True),
        ("nan", True),
        (0, True),
        (0.0, True),
        (False, True),
        # Not a float, so not taken for an empty cell.
        (pd.NA, True),
        (np.float32("nan"), True),
    ],
)
def test_a_cell_of_a_grid_holds_something_unless_it_is_empty(
    cell: object, holds: bool
) -> None:
    assert holds_something(cell) is holds


@pytest.mark.parametrize(
    ("cell", "text"),
    [
        (None, ""),
        (math.nan, ""),
        ("  depth \n (m) ", "depth (m)"),
        ("a b", "a b"),
        (2.0, "2.0"),
        (7, "7"),
        (True, "True"),
        ("nan", "nan"),
        (pd.NA, "<NA>"),
    ],
)
def test_the_words_of_a_cell_have_single_spaces(cell: object, text: str) -> None:
    assert text_of(cell) == text


def test_a_cell_beyond_the_end_of_a_short_row_is_none() -> None:
    row = ["a", None, 3]
    assert cell_at(row, 0) == "a"
    assert cell_at(row, 1) is None
    assert cell_at(row, 2) == 3
    assert cell_at(row, 3) is None
    assert cell_at((), 0) is None


@pytest.mark.parametrize(
    ("value", "found"),
    [
        (None, None),
        (pd.NA, None),
        (math.nan, None),
        (np.float64("nan"), None),
        ("", None),
        ("   ", None),
        ("  NA ", "NA"),
        ("nan", "nan"),
        (7, 7),
        (2.5, 2.5),
        (True, True),
    ],
)
def test_a_value_that_is_not_given_is_none(value: object, found: object) -> None:
    assert given(value) == found


def test_a_scalar_of_numpy_is_given_as_a_value_of_python() -> None:
    for value, plain in ((np.int64(7), 7), (np.float64(2.5), 2.5), (np.bool_(1), True)):
        found = given(value)
        assert found == plain
        assert type(found) is type(plain)


@pytest.mark.parametrize(
    ("value", "number"),
    [
        (None, None),
        ("", None),
        (" ", None),
        (math.nan, None),
        (pd.NA, None),
        (" 7 ", 7.0),
        ("1e3", 1000.0),
        ("-0.5", -0.5),
        (np.int64(3), 3.0),
        (True, 1.0),
    ],
)
def test_a_strict_number_is_none_only_for_a_value_not_given(
    value: object, number: float | None
) -> None:
    assert strict_number(value) == number


@pytest.mark.parametrize("value", ["1,5", "NA", "<NA>", "a b"])
def test_a_strict_number_refuses_text_that_is_no_number(value: str) -> None:
    with pytest.raises(ValueError, match="could not convert"):
        strict_number(value)


def test_the_text_of_a_number_is_empty_only_when_empty() -> None:
    assert number_of_text("") is None
    assert number_of_text("2.30") == 2.3
    assert number_of_text("-1e-3") == -0.001
    found = number_of_text("nan")
    assert found is not None
    assert math.isnan(found)
    with pytest.raises(ValueError, match="could not convert"):
        number_of_text(" ")
    with pytest.raises(ValueError, match="could not convert"):
        number_of_text("NA")


@pytest.mark.parametrize(
    ("text", "whole"),
    [("", ""), ("7", "7"), ("7.0", "7"), (" 7 ", "7"), ("7.", "7"), ("-7.0", "-7")],
)
def test_a_whole_number_is_written_in_one_way(text: str, whole: str) -> None:
    assert whole_number_text(text) == whole


def test_a_whole_number_that_is_no_number_is_refused() -> None:
    with pytest.raises(ValueError, match="could not convert"):
        whole_number_text("x")


@pytest.mark.parametrize("text", ["7.5", "7.9", "-7.5", ".5", "inf", "nan"])
def test_a_number_that_is_not_whole_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match=f"not a whole number: {text!r}"):
        whole_number_text(text)


@pytest.mark.parametrize(
    ("text", "as_compared"),
    [
        ("  Water  LEVEL:\t", "water level:"),
        ("Depth_(m)", "depth_(m)"),
        ("", ""),
        ("İ", "i̇"),
    ],
)
def test_text_is_compared_in_lower_case_with_single_spaces(
    text: str, as_compared: str
) -> None:
    assert compared(text) == as_compared
