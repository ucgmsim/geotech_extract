import signal
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

import geotech_extract
from geotech_extract import cli, logs
from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.credentials import get_secret
from geotech_extract.workspace import Workspace

runner = CliRunner()
SECRET = "s3cr3t-value-0123456789"
RUN = "from geotech_extract.cli import run; run()"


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
    original = b'[source]\r\nname = "nzgd"\r\n# hand-written\r\n'
    ws.config_path.write_bytes(original)
    result = runner.invoke(app, ["init", str(ws.root), "--source", "local"])
    assert result.exit_code == 0
    assert "Kept the existing configuration" in result.output
    assert ws.config_path.read_bytes() == original


def test_init_rejects_a_source_name_that_would_break_the_file(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    result = runner.invoke(app, ["init", str(ws.root), "--source", 'bad"name'])
    assert result.exit_code != 0
    assert not ws.config_path.exists()


def test_typer_never_renders_exceptions_itself() -> None:
    assert app.pretty_exceptions_enable is False


def test_uncaught_exception_text_is_redacted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")
    try:
        raise RuntimeError(f"request failed with key {secret}")
    except RuntimeError as error:
        cli._redacting_excepthook(type(error), error, error.__traceback__)
    err = capsys.readouterr().err
    assert secret not in err
    assert "RuntimeError: request failed with key ***" in err
    assert "Traceback" in err


def test_sigterm_becomes_a_normal_exit() -> None:
    with pytest.raises(SystemExit) as raised:
        cli._exit_on_sigterm(signal.SIGTERM, None)
    assert raised.value.code == 128 + signal.SIGTERM


def test_run_installs_the_safeguards_and_runs_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["gex", "--version"])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit) as raised:
            cli.run()
        assert raised.value.code == 0
        assert capsys.readouterr().out.strip() == geotech_extract.__version__
        assert sys.excepthook is cli._redacting_excepthook
        assert signal.getsignal(signal.SIGTERM) is cli._exit_on_sigterm
        assert len(logs._installed_handlers) == 1
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_an_uncaught_exception_in_a_command_is_redacted_end_to_end(
    tmp_path: Path,
) -> None:
    not_a_directory = tmp_path / "ws?sv=1&sig=AbCdEf123456"
    not_a_directory.write_text("a file where a directory is expected")
    done = subprocess.run(
        [sys.executable, "-c", RUN, "init", str(not_a_directory)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "AbCdEf123456" not in done.stderr
    assert "sig=***" in done.stderr
    assert "Traceback" in done.stderr


SLOW_WRITE = """
import signal
import sys
import time
from pathlib import Path

from geotech_extract import cli
from geotech_extract.fileio import atomic_path

signal.signal(signal.SIGTERM, cli._exit_on_sigterm)
with atomic_path(Path(sys.argv[1])) as temporary_path:
    temporary_path.write_bytes(b"partial")
    print("writing", flush=True)
    time.sleep(60)
"""


def test_sigterm_during_a_write_leaves_no_temporary_file(tmp_path: Path) -> None:
    writer = subprocess.Popen(
        [sys.executable, "-c", SLOW_WRITE, str(tmp_path / "out.bin")],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert writer.stdout is not None
    assert writer.stdout.readline().strip() == "writing"
    writer.send_signal(signal.SIGTERM)
    assert writer.wait(timeout=10) == 128 + signal.SIGTERM
    assert list(tmp_path.iterdir()) == []
