"""The made-up NZGD of ``tests/bot/site.py``: a sync on it, then a build."""

import contextlib
import shutil
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from geotech_extract import read
from geotech_extract.cli import app
from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tests.bot import site

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)


def _count(connection: sqlite3.Connection, table: str) -> int:
    (counted,) = connection.execute(f"select count(*) from {table}").fetchone()
    return counted


def _new_build(of: site.Site, folder: Path) -> Workspace:
    """Make a new workspace as step 8 of the recipe says, and build it."""
    last = of.last_build
    new = Workspace(folder)
    new.root.mkdir(parents=True)
    for name in ("config.toml", "location_assignments.csv.gz"):
        shutil.copy(last.root / name, new.root / name)
    for command in ("init", "index", "extract", "build-db", "curate"):
        result = CliRunner().invoke(app, [command, str(new.root)])
        assert result.exit_code == 0, f"gex {command}: {result.output}"
    return new


def test_a_sync_then_a_build_on_the_made_up_nzgd(copied_site: site.Site) -> None:
    layout = Layout(_new_build(copied_site, copied_site.folder / "builds" / "new"))

    connection = read.open_database(layout.curated_db, layout.site_context_db)
    with contextlib.closing(connection):
        assert _count(connection, "cpt") >= 1
        assert _count(connection, "borehole") >= 1


def test_a_run_after_a_change_fetches_the_new_record_and_the_changed_file(
    copied_site: site.Site,
) -> None:
    before = copied_site.root / "nzgd" / "mirror"
    held = sorted(path for path in before.rglob("*") if path.is_file())

    copied_site.change(site.DAY_AFTER)
    assert copied_site.run_once(site.DAY_AFTER) == 0

    now = sorted(path for path in before.rglob("*") if path.is_file())
    assert len(now) == len(held) + 1
    assert any(f"/{site.NEW_RECORD}/" in str(path) for path in now)


def test_a_run_that_stops_gives_status_1(copied_site: site.Site) -> None:
    copied_site.fake.nzgd.records.clear()

    assert copied_site.run_once(site.DAY_AFTER) == 1


def test_a_copy_is_a_site_of_its_own(made_site: site.Site, tmp_path: Path) -> None:
    copied = made_site.copy(tmp_path / "copy")
    copied.change(site.DAY_AFTER)

    assert copied.run_once(site.DAY_AFTER) == 0
    assert len(copied.fake.nzgd.records) == len(made_site.fake.nzgd.records) + 1


def test_a_copy_keeps_one_clock_for_the_site_and_its_file_store(
    made_site: site.Site, tmp_path: Path
) -> None:
    copied = made_site.copy(tmp_path / "copy")

    assert copied.fake.blobs.time is copied.time
    assert copied.time is not made_site.time
    assert copied.fake.blobs.time is not made_site.fake.blobs.time
