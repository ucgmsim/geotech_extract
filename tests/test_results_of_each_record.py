"""A record's results do not depend on the other records that a run reads.

Each record of a made-up workspace is extracted in the whole run, alone, and
in two other sets of the records. Its rows of every file of many records, and
its own files, must be the same in each run: the text of each cell, and the
bytes of each file. A run over fewer records must write every file of many
records that the whole run writes, with the same header.

The workspace is the practice workspace and five more boreholes. Two have
investigations named ``01`` and ``1.50``: names that pandas would read as
numbers in an index of their rows alone. Two have SPTs by increment, which
give rows of ``spt/ags_spt_increments.csv``: the one has a main drive
stopped short, the other a whole one, so that a fault that makes the file's
columns depend on all its rows is seen; one has water readings, one of them
with no depth (``dry``). Records 7 and 8 are dilatometer tests: the table of
7 reports whole numbers where 8 reports nothing.

Left out: the record index (the input of a run), the statements (a run of
fewer records writes none here), and the two files of no record: the cells
not understood (``supplemental_unread.csv``), counted over the records of
the run, and the mark that the borehole stage ended.
"""

import csv
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from typer.testing import CliRunner

from geotech_extract import pipeline
from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.pipeline import Layout
from geotech_extract.source_places import source_files_dir
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.borehole import synthetic as borehole_files
from tests.context.synthetic import INSIDE

# The practice build runs the context step, whose libraries warn of threads.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

LEADING_ZERO, LOOKS_DECIMAL, BY_INCREMENT, WATER = 10, 11, 12, 13
WHOLE_INCREMENTS = 14
RECORDS = {
    **synthetic_workspace.PRACTICE_RECORDS,
    LEADING_ZERO: ("BH", "Rotary Cored borehole", "01", INSIDE),
    LOOKS_DECIMAL: ("BH", "Rotary Cored borehole", "1.50", INSIDE),
    BY_INCREMENT: ("BH", "Rotary Cored borehole", "Site C [BH01]", INSIDE),
    WATER: ("BH", "Rotary Cored borehole", "Site D [BH01]", INSIDE),
    WHOLE_INCREMENTS: ("BH", "Rotary Cored borehole", "Site E [BH01]", INSIDE),
}
"""The records of the workspace: the practice records; two boreholes whose
AGS files name their boreholes as the index names the investigation; two
with SPTs by increment, the second with one whole main drive alone; and one
with water readings."""


def _extract(workspace: Workspace, records: list[int], folder: Path) -> None:
    """Extract some records of a workspace into a folder, as a run over them alone.

    The folder gets an index of their rows, each cell as the workspace's
    index writes it, and every kind of extraction is run over it.
    """
    config = load_config(workspace.config_path)
    layout = Layout(Workspace(folder))
    layout.record_index.parent.mkdir(parents=True)
    index = pd.read_csv(
        Layout(workspace).record_index, dtype=str, keep_default_na=False
    )
    chosen = index[index["nzgd_id"].isin([str(record) for record in records])]
    chosen.to_csv(layout.record_index, index=False)
    parameters = pipeline._stage_parameters(config)
    source = source_files_dir(workspace, config)
    for kind in pipeline.EXTRACT_KINDS:
        pipeline._clear(layout, kind)
        pipeline._extract_kind(layout, source, kind, parameters, 1)


def _record_of(name: str) -> int | None:
    """Give the record whose own file this is, by the whole number its name begins with."""
    stem = name.split("/")[-1].split(".")[0]
    return int(stem) if stem.isdigit() else None


def _results(results: Path) -> SimpleNamespace:
    """Read a folder of results: the files of many records, and what each record has.

    Returns
    -------
    SimpleNamespace
        ``headers``: the header of each CSV file with a column ``nzgd_id``,
        by its name under ``results/``. ``of``: for each record, its rows
        of each of those files (each row a list of the texts of its cells)
        and the bytes of each of its own files, by the file's name.
    """
    headers: dict[str, list[str]] = {}
    of: dict[int, dict[str, Any]] = {}
    for path in sorted(results.rglob("*")):
        name = path.relative_to(results).as_posix()
        if not path.is_file() or name.startswith("statements/"):
            continue
        record = _record_of(name)
        if record is not None:
            of.setdefault(record, {})[name] = path.read_bytes()
            continue
        if not name.endswith(".csv"):
            continue
        with path.open(newline="", encoding="utf-8") as stream:
            header, *rows = list(csv.reader(stream))
        if "nzgd_id" not in header:
            continue
        headers[name] = header
        place = header.index("nzgd_id")
        for row in rows:
            of.setdefault(int(row[place]), {}).setdefault(name, []).append(row)
    return SimpleNamespace(headers=headers, of=of)


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """Extract the workspace whole, each record alone, and two other sets of records.

    Returns
    -------
    SimpleNamespace
        ``whole``: the results of ``gex extract``. ``subsets``: for each
        other run, by its name, the records it read and its results.
    """
    folder = tmp_path_factory.mktemp("each_record")
    workspace = synthetic_workspace.make_practice(folder)
    synthetic_workspace.write_catalog(folder / "inputs" / "catalog.csv.gz", RECORDS)
    for record, names in (
        (LEADING_ZERO, ("01", "02")),
        (LOOKS_DECIMAL, ("1.50", "2.50")),
    ):
        borehole_files.write_two_borehole_ags(
            workspace.files_dir / str(record) / f"Borehole_{record}.ags", names
        )
    borehole_files.write_increments_ags(
        workspace.files_dir / str(BY_INCREMENT) / f"Borehole_{BY_INCREMENT}.ags"
    )
    borehole_files.write_water_ags(
        workspace.files_dir / str(WATER) / f"Borehole_{WATER}.ags"
    )
    borehole_files.write_spt_ags(
        workspace.files_dir
        / str(WHOLE_INCREMENTS)
        / f"Borehole_{WHOLE_INCREMENTS}.ags",
        [("1.50", "", "", "", "", "2", "2", "3", "4", "4", "5", *("75",) * 6)],
    )
    runner = CliRunner()
    for arguments in (["index", "--new-location-assignments"], ["extract"]):
        result = runner.invoke(app, [arguments[0], str(workspace.root), *arguments[1:]])
        assert result.exit_code == 0, result.output

    ids = sorted(RECORDS)
    sets = {f"record {record} alone": [record] for record in ids}
    sets["every other record"] = ids[::2]
    sets["the first half"] = ids[: len(ids) // 2]
    subsets = {}
    for place, (name, records) in enumerate(sets.items()):
        out = folder / f"run_{place}"
        _extract(workspace, records, out)
        subsets[name] = SimpleNamespace(
            records=records, results=_results(out / "results")
        )
    return SimpleNamespace(whole=_results(workspace.results_dir), subsets=subsets)


def test_the_workspace_reaches_the_cases_it_is_made_for(runs: SimpleNamespace) -> None:
    """Every record with files has results; the cases of the text at the top are there."""
    whole = runs.whole
    assert set(whole.of) >= set(RECORDS) - {synthetic_workspace.NO_FILES}
    log = "spt/ags_log.csv"
    names = whole.headers[log].index("InvestigationId")
    logged = {
        record: {row[names] for row in whole.of[record][log]}
        for record in (LEADING_ZERO, LOOKS_DECIMAL)
    }
    assert logged == {LEADING_ZERO: {"01"}, LOOKS_DECIMAL: {"1.50"}}
    as_reported = "dilatometer/dilatometer_as_reported.csv"
    place = whole.headers[as_reported].index("effective_vertical_stress_kpa")
    cells = {
        record: {row[place] for row in whole.of[record][as_reported]}
        for record in (
            synthetic_workspace.DILATOMETER,
            synthetic_workspace.DILATOMETER_AGS,
        )
    }
    assert cells == {
        synthetic_workspace.DILATOMETER: {"12"},
        synthetic_workspace.DILATOMETER_AGS: {""},
    }
    increments = "spt/ags_spt_increments.csv"
    assert {record for record, files in whole.of.items() if increments in files} == {
        BY_INCREMENT,
        WHOLE_INCREMENTS,
    }
    water = "spt/ags_groundwater_readings.csv"
    columns = whole.headers[water]
    readings = whole.of[WATER][water]
    depths = [row[columns.index("depth_m")] for row in readings]
    raw = [row[columns.index("raw_value")] for row in readings]
    assert "" in depths
    assert "dry" in raw


@pytest.mark.parametrize(
    "subset",
    [f"record {record} alone" for record in sorted(RECORDS)]
    + ["every other record", "the first half"],
)
def test_each_record_s_results_are_those_of_the_whole_run(
    runs: SimpleNamespace, subset: str
) -> None:
    whole = runs.whole
    run = runs.subsets[subset]
    differences = []
    for name, header in whole.headers.items():
        if name not in run.results.headers:
            differences.append(f"{name}: not written")
        elif run.results.headers[name] != header:
            differences.append(f"{name}: another header")
    for record in run.records:
        mine = run.results.of.get(record, {})
        theirs = whole.of.get(record, {})
        for name in sorted(set(mine) | set(theirs)):
            if name not in mine:
                differences.append(f"record {record}: {name} has nothing of it")
            elif name not in theirs:
                differences.append(f"record {record}: {name} only in this run")
            elif mine[name] != theirs[name]:
                differences.append(f"record {record}: {name} differs")
    # Nothing of another record is written.
    others = set(run.results.of) - set(run.records)
    differences += [f"record {record}: has results, not read" for record in others]

    assert not differences, "; ".join(differences)
