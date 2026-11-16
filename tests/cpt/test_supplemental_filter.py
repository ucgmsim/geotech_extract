"""The supplemental-value filter, run on a small synthetic candidates file."""

import dataclasses
from pathlib import Path

import pandas as pd
import pytest

# Imported first for its side effect: the filter still takes its keyword lists
# from `geotech_extract.constants`, which reads a settings file when imported.
import tests.legacy.conftest  # noqa: F401
from geotech_extract.config import load_defaults
from geotech_extract.cpt.supplemental_filter import filter_supplemental_values
from geotech_extract.parameters import SupplementalParameters, supplemental_parameters

STANDALONE = "assuming_cell_is_standalone"
FIELD_NAME = "assuming_cell_is_a_field_name_in_need_of_a_value"
CANDIDATE_COLUMNS = [
    "nzgd_id",
    "file_name",
    "sheet_name",
    "likely_orientation",
    "search_term",
    "search_assumption",
    "assumed_orientation",
    "field_label",
    "value",
]
# The rows the search step would write for three records. Record 3's values
# lie either side of the default bounds: its groundwater level is inside them,
# its pre-drill depth and its tip net area ratio are outside.
CANDIDATES = [
    (1, "CPT_1.xls", "Data", "columns", "gwl", STANDALONE, None, None, "Assumed GWL:"),
    (1, "CPT_1.xls", "Data", "columns", "gwl", FIELD_NAME, "columns", "Assumed GWL:", "1.5"),
    (1, "CPT_1.xls", "Data", "columns", "predrill", FIELD_NAME, "columns", "PreDrill:", "0.80"),
    (1, "CPT_1.xls", "Data", "columns", "area ratio", FIELD_NAME, "columns", "Cone area ratio:", "0.75"),
    (1, "CPT_1.xls", "Data", "columns", "termination", FIELD_NAME, "columns", "Termination:", "Refusal"),
    (2, "CPT_2.txt", "0", "columns", "waterlevel", FIELD_NAME, "columns", "Waterlevel:", "-30.00"),
    (2, "CPT_2.txt", "0", "columns", "target", STANDALONE, None, None, "Target depth reached"),
    (3, "CPT_3.csv", "0", "rows", "water level", FIELD_NAME, "rows", "Water level (m):", "12.5"),
    (3, "CPT_3.csv", "0", "rows", "pre-drill", FIELD_NAME, "rows", "Pre-drill:", "60"),
    (3, "CPT_3.csv", "0", "rows", "alpha factor", FIELD_NAME, "rows", "Alpha factor:", "0.1"),
]  # fmt: skip
HEADER = (
    "nzgd_id,file_name,sheet_name,termination_reason,ground_water_level,"
    "gwl_method,tip_net_area_ratio,predrill_depth\n"
)


@pytest.fixture
def defaults() -> SupplementalParameters:
    return supplemental_parameters(load_defaults()["parameters"])


@pytest.fixture
def candidates_path(tmp_path: Path) -> Path:
    path = tmp_path / "searched" / "candidates.csv"
    path.parent.mkdir()
    rows = [dict(zip(CANDIDATE_COLUMNS, row, strict=True)) for row in CANDIDATES]
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _differences(
    candidates_path: Path,
    folder: Path,
    defaults: SupplementalParameters,
    changed: SupplementalParameters,
) -> dict[tuple[int, str], tuple[object, object]]:
    """Run the filter with two sets of parameters and list the cells that differ.

    Each cell is keyed by its record and column and holds the value with the
    defaults and the value with the change; an empty cell is None.
    """
    frames = []
    for name, parameters in (("default", defaults), ("changed", changed)):
        output_path = folder / f"{name}.csv"
        filter_supplemental_values(candidates_path, output_path, parameters)
        frame = pd.read_csv(output_path).set_index("nzgd_id").astype(object)
        frames.append(frame.where(frame.notna(), None))
    before, after = frames
    return {
        (record, column): (before.loc[record, column], after.loc[record, column])
        for record in before.index
        for column in before.columns
        if before.loc[record, column] != after.loc[record, column]
    }


def test_filter_writes_one_row_per_sheet_to_the_given_path(
    candidates_path: Path, tmp_path: Path, defaults: SupplementalParameters
) -> None:
    output_path = tmp_path / "filtered" / "values.csv"
    output_path.parent.mkdir()

    filter_supplemental_values(candidates_path, output_path, defaults)

    assert output_path.read_text() == (
        HEADER
        + "1,CPT_1.xls,Data,refusal,1.5,assumed,0.75,0.8\n"
        + "2,CPT_2.txt,0,target_depth,,,,\n"
        + "3,CPT_3.csv,0,,12.5,,,\n"
    )
    # Nothing is written beside the candidates or anywhere else.
    assert sorted(path.name for path in tmp_path.rglob("*.csv")) == [
        "candidates.csv",
        "values.csv",
    ]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"max_allowed_gwl": 10}, {(3, "ground_water_level"): (12.5, None)}),
        (
            # A rejected groundwater level takes its method with it.
            {"min_allowed_gwl": 5},
            {
                (1, "ground_water_level"): (1.5, None),
                (1, "gwl_method"): ("assumed", None),
            },
        ),
        ({"max_allowed_predrill_depth": 100}, {(3, "predrill_depth"): (None, 60.0)}),
        ({"min_allowed_predrill_depth": 1}, {(1, "predrill_depth"): (0.8, None)}),
        (
            {"max_allowed_tip_net_area_ratio": 0.5},
            {(1, "tip_net_area_ratio"): (0.75, None)},
        ),
        (
            {"min_allowed_tip_net_area_ratio": 0.05},
            {(3, "tip_net_area_ratio"): (None, 0.1)},
        ),
    ],
)
def test_a_changed_bound_changes_whether_a_value_is_accepted(
    candidates_path: Path,
    tmp_path: Path,
    defaults: SupplementalParameters,
    change: dict[str, float],
    expected: dict[tuple[int, str], tuple[object, object]],
) -> None:
    changed = dataclasses.replace(defaults, **change)

    assert _differences(candidates_path, tmp_path, defaults, changed) == expected


def test_the_no_water_sentinels_come_from_the_parameters(
    candidates_path: Path, tmp_path: Path, defaults: SupplementalParameters
) -> None:
    changed = dataclasses.replace(defaults, gwl_no_water_sentinels=frozenset())

    assert _differences(candidates_path, tmp_path, defaults, changed) == {
        (2, "ground_water_level"): (None, 30.0)
    }
