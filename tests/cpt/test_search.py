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
