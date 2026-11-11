import logging
from collections.abc import Generator

import pytest

from geotech_extract import credentials, logs


@pytest.fixture(autouse=True)
def isolated_secrets_and_logging(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None, None, None]:
    """Give each test an empty secret registry and undo any logging set-up."""
    monkeypatch.setattr(credentials, "_registered_secrets", set())
    root = logging.getLogger()
    level = root.level
    yield
    for handler in list(logs._installed_handlers):
        root.removeHandler(handler)
        handler.close()
    logs._installed_handlers.clear()
    logging.captureWarnings(False)
    root.setLevel(level)
