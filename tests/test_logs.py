import io
import logging
import sys
import warnings
from pathlib import Path

import pytest

from geotech_extract import logs
from geotech_extract.credentials import get_secret
from geotech_extract.logs import configure_logging

SECRET = "s3cr3t-value-0123456789"


def read_log(log_file: Path) -> str:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return log_file.read_text()


def test_messages_and_tracebacks_are_redacted_in_the_file_and_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")
    log_file = tmp_path / "run.log"
    configure_logging(log_file=log_file)
    logger = logging.getLogger("geotech_extract.test")
    logger.error("request failed with key %s", secret)
    try:
        raise RuntimeError(f"bad header {secret}")
    except RuntimeError:
        logger.exception("crashed")
    for text in (read_log(log_file), capsys.readouterr().err):
        assert secret not in text
        assert text.count("***") >= 2
        assert "Traceback" in text


def test_records_from_other_libraries_are_redacted(tmp_path: Path) -> None:
    log_file = tmp_path / "run.log"
    configure_logging(log_file=log_file)
    logging.getLogger("some_http_library.retry").warning(
        "retrying %s", "https://h.example/c/f?sv=1&sig=AbCdEf123456&se=2"
    )
    assert "sig=***&se=2" in read_log(log_file)


def test_warnings_are_logged_and_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")
    log_file = tmp_path / "run.log"
    configure_logging(log_file=log_file)
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.warn(f"deprecated use of {secret}", stacklevel=1)
    text = read_log(log_file)
    assert "deprecated use of ***" in text
    assert secret not in text


class _Stream(io.StringIO):
    """A text stream that counts the times it is flushed."""

    flushes = 0

    def flush(self) -> None:
        self.flushes += 1
        super().flush()


def test_say_redacts_and_writes_to_standard_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEX_TEST_SECRET", SECRET)
    secret = get_secret("GEX_TEST_SECRET")
    stdout, stderr = _Stream(), _Stream()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    logs.say(f"key {secret}; link https://h.example/c/f?sv=1&sig=AbCdEf123456&se=2")
    assert stdout.getvalue() == (
        "key ***; link https://h.example/c/f?sv=1&sig=***&se=2\n"
    )
    assert stdout.flushes == 1
    assert stderr.getvalue() == ""


def test_configure_logging_replaces_only_its_own_handlers(tmp_path: Path) -> None:
    root = logging.getLogger()
    foreign = logging.NullHandler()
    root.addHandler(foreign)
    try:
        configure_logging(log_file=tmp_path / "a.log")
        first = list(logs._installed_handlers)
        configure_logging(log_file=tmp_path / "a.log")
        second = list(logs._installed_handlers)
        assert len(first) == len(second) == 2
        assert not set(first) & set(root.handlers)
        assert set(second) <= set(root.handlers)
        assert foreign in root.handlers
    finally:
        root.removeHandler(foreign)
