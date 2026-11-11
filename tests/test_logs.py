import logging
from collections.abc import Generator
from pathlib import Path

import pytest

from geotech_extract import credentials
from geotech_extract.credentials import get_secret
from geotech_extract.logs import configure_logging

SECRET = "s3cr3t-value-0123456789"


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credentials, "_registered_secrets", set())


@pytest.fixture(autouse=True)
def restore_package_logger() -> Generator[None, None, None]:
    yield
    logger = logging.getLogger("geotech_extract")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.propagate = True


def test_messages_and_tracebacks_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    for handler in logging.getLogger("geotech_extract").handlers:
        handler.flush()
    text = log_file.read_text()
    assert secret not in text
    assert text.count("***") >= 2
    assert "Traceback" in text


def test_configure_logging_does_not_duplicate_handlers(tmp_path: Path) -> None:
    configure_logging(log_file=tmp_path / "a.log")
    first = len(logging.getLogger("geotech_extract").handlers)
    configure_logging(log_file=tmp_path / "a.log")
    assert len(logging.getLogger("geotech_extract").handlers) == first == 2
    assert logging.getLogger("geotech_extract").propagate is False
