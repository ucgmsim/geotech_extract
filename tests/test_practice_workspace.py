"""The practice workspace, which a newcomer makes with one command, and ``python -m``.

``python -m tests.synthetic_workspace <folder>`` makes the practice
workspace: made-up records with files of every kind that the package
extracts, and a record whose sheet gives no trace until a combination of
column names is added. ``docs/getting-started.md`` shows how to build it.
``python -m geotech_extract`` runs ``gex`` where the command ``gex`` is not
found.
"""

import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

import geotech_extract
from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.synthetic_workspace import (
    AGS_BOREHOLE,
    CPT,
    CPT_COPY,
    DILATOMETER,
    DILATOMETER_AGS,
    NO_FILES,
    PDF_BOREHOLE,
    SEISMIC_ONLY,
    UNLISTED_COMBINATION,
    UNLISTED_HEADER,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)


def test_the_practice_workspace_has_a_record_with_files_for_every_kind(
    practice_built: Workspace,
) -> None:
    layout = Layout(practice_built)

    traces = sorted(path.name for path in layout.cpt_trace_dir.iterdir())
    assert traces == [f"{CPT}.parquet", f"{CPT_COPY}.parquet"]
    assert (layout.spt_results_dir / "ags" / f"{AGS_BOREHOLE}.json").exists()
    assert (layout.spt_results_dir / "pdf" / f"{PDF_BOREHOLE}.json").exists()
    profiles = pd.read_csv(layout.velocity_measurements)
    assert {CPT, CPT_COPY, SEISMIC_ONLY} <= set(profiles["nzgd_id"])
    dilatometers = pd.read_csv(layout.dilatometer_tests)
    assert set(dilatometers["nzgd_id"]) == {DILATOMETER, DILATOMETER_AGS}
    assert not (practice_built.files_dir / str(NO_FILES)).exists()


def test_the_ninth_record_has_a_sheet_without_a_trace_and_a_label_not_read(
    practice_built: Workspace,
) -> None:
    """Record 9 holds what the recipe on column names and labels starts from."""
    layout = Layout(practice_built)

    sheets = pd.read_csv(layout.cpt_sheets)
    of_the_record = sheets[sheets["nzgd_id"] == UNLISTED_HEADER]
    assert of_the_record["outcome"].tolist() == ["no trace"]
    assert of_the_record["header"].tolist() == [" | ".join(UNLISTED_COMBINATION)]
    assert (layout.failed_cpt_trace_dir / f"{UNLISTED_HEADER}.parquet").exists()
    unread = pd.read_csv(layout.supplemental_unread)
    assert unread["text"].tolist() == ["groundwater at:"]
    assert unread["examples"].str.startswith(f"{UNLISTED_HEADER}:").all()


def test_the_practice_command_makes_it_and_points_to_the_guide(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"

    assert synthetic_workspace.main([str(folder)]) == 0

    printed = capsys.readouterr().out
    assert printed == (
        f"Made the practice workspace {folder / 'workspace'} (9 made-up records)"
        f" and its inputs {folder / 'inputs'}. Build it as docs/getting-started.md"
        " shows.\n"
    )
    assert Workspace(folder / "workspace").config_path.exists()


def test_the_practice_command_refuses_a_folder_that_is_not_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"
    folder.mkdir()
    (folder / "notes.txt").write_text("my notes\n")

    assert synthetic_workspace.main([str(folder)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"Error: {folder} is not empty: the practice workspace is made in a new"
        " or empty folder, and nothing is written over\n"
    )
    assert [path.name for path in folder.iterdir()] == ["notes.txt"]
    assert (folder / "notes.txt").read_text() == "my notes\n"


def test_the_practice_command_makes_it_in_an_empty_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "gex-practice"
    folder.mkdir()

    assert synthetic_workspace.main([str(folder)]) == 0

    assert sorted(path.name for path in folder.iterdir()) == ["inputs", "workspace"]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("module", ["geotech_extract", "geotech_extract.cli"])
def test_python_m_geotech_extract_is_gex(module: str) -> None:
    finished = subprocess.run(
        [sys.executable, "-m", module, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == geotech_extract.__version__
