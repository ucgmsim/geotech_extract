from pathlib import Path

from typer.testing import CliRunner

import geotech_extract
from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.workspace import Workspace

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == geotech_extract.__version__


def test_help_lists_init() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "init" in result.output


def test_init_creates_a_usable_workspace(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    result = runner.invoke(app, ["init", str(ws.root)])
    assert result.exit_code == 0
    for directory in (
        ws.files_dir,
        ws.results_dir,
        ws.databases_dir,
        ws.reports_dir,
        ws.logs_dir,
    ):
        assert directory.is_dir()
    assert load_config(ws.config_path).source == "local"
    assert "NZGD_API_KEY" in ws.config_path.read_text()


def test_init_source_option(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    assert runner.invoke(app, ["init", str(ws.root), "--source", "nzgd"]).exit_code == 0
    assert load_config(ws.config_path).source == "nzgd"


def test_init_never_modifies_an_existing_config(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.create()
    original = '[source]\nname = "nzgd"\n# hand-written\n'
    ws.config_path.write_text(original)
    result = runner.invoke(app, ["init", str(ws.root), "--source", "local"])
    assert result.exit_code == 0
    assert ws.config_path.read_text() == original


def test_init_rejects_a_source_name_that_would_break_the_file(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    result = runner.invoke(app, ["init", str(ws.root), "--source", 'bad"name'])
    assert result.exit_code != 0
    assert not ws.config_path.exists()
