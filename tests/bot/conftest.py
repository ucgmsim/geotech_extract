"""What the tests of the bot share: a made-up NZGD, made once for the session."""

from pathlib import Path

import pytest

from tests.bot import site


@pytest.fixture(scope="session")
def made_site(tmp_path_factory: pytest.TempPathFactory) -> site.Site:
    """Make the made-up NZGD, one sync on it and a first build, once.

    Nothing may write to it: a test copies it first (``Site.copy``).
    """
    return site.make(tmp_path_factory.mktemp("site"))


@pytest.fixture
def copied_site(made_site: site.Site, tmp_path: Path) -> site.Site:
    """Give a test a copy of the made-up site that is its own."""
    return made_site.copy(tmp_path / "site")
