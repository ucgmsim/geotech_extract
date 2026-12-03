"""Reading the record index."""

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from geotech_extract.files import records

INDEX = "nzgd_id,Type,InvestigationId\n1,SCP,NA\n2,DMT,None\n3,BH,\n4,SCP,CPT-04\n"


def _index(tmp_path: Path) -> Path:
    path = tmp_path / "index.csv"
    path.write_text(INDEX)
    return path


def test_a_build_reads_only_an_empty_cell_as_missing(tmp_path: Path) -> None:
    index = records.read_index(_index(tmp_path), empty_only=True)

    names = index["InvestigationId"].tolist()
    assert names[0] == "NA"
    assert names[1] == "None"
    assert pd.isna(names[2])
    assert names[3] == "CPT-04"
    assert index["nzgd_id"].tolist() == [1, 2, 3, 4]


def test_the_stages_read_the_words_of_pandas_for_missing_as_missing(
    tmp_path: Path,
) -> None:
    index = records.read_index(_index(tmp_path), empty_only=False)

    assert index["InvestigationId"].isna().tolist() == [True, True, True, False]
    assert index["Type"].tolist() == ["SCP", "DMT", "BH", "SCP"]


@pytest.mark.parametrize("empty_only", [True, False])
@pytest.mark.parametrize(("in_chunks", "low_memory"), [(None, False), (True, True)])
def test_the_file_is_read_whole_unless_asked_in_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    empty_only: bool,
    in_chunks: bool | None,
    low_memory: bool,
) -> None:
    given: list[dict[str, Any]] = []
    read_csv = pd.read_csv

    def reading(path: Path, **options: Any) -> pd.DataFrame:
        given.append(options)
        return read_csv(path, **options)

    monkeypatch.setattr(records.pd, "read_csv", reading)
    chunks = {} if in_chunks is None else {"in_chunks": in_chunks}

    records.read_index(_index(tmp_path), empty_only=empty_only, **chunks)

    (options,) = given
    assert options["low_memory"] is low_memory
