"""Finding the columns of a CPT trace by the names in a header row."""

import pytest

from geotech_extract.cpt import search
from geotech_extract.parameters import CptParameters


def names_found(header: list[str], parameters: CptParameters) -> list[list[str]]:
    """Return the names found for depth, qc, fs and u, in that order."""
    cells: list[str | float] = list(header)
    found = search.search_line_for_all_needed_cells(cells, parameters)
    return [[result.matched_string for result in results] for results in found]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        # A name that is known not to be the column wanted ("Target depth" is
        # not the depth) must not take the real one after it down with it.
        (
            ["Target depth (m)", "Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"],
            [["Depth (m)"], ["qc (MPa)"], ["fs (MPa)"], ["u (MPa)"]],
        ),
        (
            ["Depth (m)", "qc before (MPa)", "qc (MPa)", "fs (MPa)", "u (MPa)"],
            [["Depth (m)"], ["qc (MPa)"], ["fs (MPa)"], ["u (MPa)"]],
        ),
        # The other way round it was always so.
        (
            ["Depth (m)", "Target depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"],
            [["Depth (m)"], ["qc (MPa)"], ["fs (MPa)"], ["u (MPa)"]],
        ),
    ],
)
def test_a_name_that_is_not_the_column_does_not_hide_the_one_after_it(
    header: list[str], expected: list[list[str]], defaults: CptParameters
) -> None:
    assert names_found(header, defaults) == expected


def names_allotted(header: list[str], parameters: CptParameters) -> list[list[str]]:
    """Return the names each parameter keeps once a name can have only one."""
    cells: list[str | float] = list(header)
    found = search.remove_repeated_column_finds_across_all_params(
        search.search_line_for_all_needed_cells(cells, parameters)
    )
    return [[result.matched_string for result in results] for results in found]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        # "Resistance" is in the names of the cone resistance and of the
        # sleeve friction: the sleeve friction must not be lost to the cone
        # resistance, which has its own column, leaving the friction ratio.
        (
            [
                "Depth",
                "Cone_Resistance",
                "Sleeve_Friction_Resistance",
                "Friction_Ratio",
                "Pore_Pressure_u2",
            ],
            [
                ["Depth"],
                ["Cone_Resistance"],
                ["Sleeve_Friction_Resistance", "Friction_Ratio"],
                ["Pore_Pressure_u2"],
            ],
        ),
        # "presure" holds "res", so the cone resistance found it first.
        (
            [
                "Depth (m)",
                "Cone Resistance (MPa)",
                "Friction Resistance (MPa)",
                "Friction Ratio (%)",
                "Pore presure (MPa)",
            ],
            [
                ["Depth (m)"],
                ["Cone Resistance (MPa)"],
                ["Friction Resistance (MPa)", "Friction Ratio (%)"],
                ["Pore presure (MPa)"],
            ],
        ),
        # A name that is no parameter's first choice stays with the first
        # parameter that found it.
        (
            ["Depth (m)", "qc (MPa)", "Tip resistance (MPa)", "fs (MPa)", "u (MPa)"],
            [
                ["Depth (m)"],
                ["qc (MPa)", "Tip resistance (MPa)"],
                ["fs (MPa)"],
                ["u (MPa)"],
            ],
        ),
    ],
)
def test_a_name_goes_to_the_parameter_whose_first_choice_it_is(
    header: list[str], expected: list[list[str]], defaults: CptParameters
) -> None:
    assert names_allotted(header, defaults) == expected


def test_pwp_is_a_name_of_the_pore_pressure(defaults: CptParameters) -> None:
    header = ["Depth", "qc", "fs", "pwp", "PointID"]

    assert names_found(header, defaults) == [["Depth"], ["qc"], ["fs"], ["pwp"]]
