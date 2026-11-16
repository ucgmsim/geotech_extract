"""The search for CPT supplemental values, run on a synthetic record."""

import dataclasses
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.cpt import supplemental_search
from geotech_extract.parameters import CptParameters
from tests.cpt import synthetic

RECORD = 5


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    """Write a CPT record whose file states a water level above its trace."""
    source_dir = tmp_path / "source"
    synthetic.write_record(
        source_dir,
        RECORD,
        synthetic.trace_csv(
            "qc (MPa)",
            synthetic.cone_resistances(1.0),
            preamble=("Project,Synthetic site", "Water level (m),1.5"),
        ),
    )
    return source_dir


@pytest.fixture
def index_path(tmp_path: Path) -> Path:
    """Write an index that holds the CPT record and a borehole record."""
    index_path = tmp_path / "index.csv"
    synthetic.write_index(index_path, {RECORD: "SCP", RECORD + 1: "BH"})
    return index_path


def test_search_supplemental_values_writes_the_candidates_it_finds(
    index_path: Path, source_dir: Path, defaults: CptParameters, tmp_path: Path
) -> None:
    output_path = tmp_path / "results" / "supplemental_values" / "candidates.csv"

    supplemental_search.search_supplemental_values(
        index_path=index_path,
        source_dir=source_dir,
        output_path=output_path,
        parameters=defaults,
        workers=2,
    )

    assert pd.read_csv(output_path).to_dict("records") == [
        {
            "nzgd_id": RECORD,
            "file_name": f"CPT_{RECORD}_Raw01.csv",
            "sheet_name": 0,
            "likely_orientation": "rows",
            "search_term": "water level",
            "search_assumption": "assuming_cell_is_a_field_name_in_need_of_a_value",
            "assumed_orientation": "columns",
            "field_label": "Water level (m)",
            "value": 1.5,
        }
    ]


def test_search_workers_use_the_search_patterns_they_are_given(
    index_path: Path, source_dir: Path, defaults: CptParameters, tmp_path: Path
) -> None:
    # The search looks only above the trace's header row. With patterns that
    # no longer recognise that row it looks at the whole file, where text is
    # arranged in columns, not rows.
    no_header = dataclasses.replace(
        defaults,
        search_patterns={
            **defaults.search_patterns,
            "qc": {"characters": [], "substrings": ["not a header in the file"]},
        },
    )

    supplemental_search.search_supplemental_values(
        index_path, source_dir, tmp_path / "candidates.csv", no_header, workers=2
    )

    candidates = pd.read_csv(tmp_path / "candidates.csv")
    assert candidates["likely_orientation"].tolist() == ["columns"]
    assert candidates["value"].tolist() == [1.5]
