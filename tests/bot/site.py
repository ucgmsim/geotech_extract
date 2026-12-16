"""A made-up NZGD whose files a build can read, for the tests of the bot.

:func:`make` serves the records of ``tests/synthetic_workspace.py`` as the
made-up API and file store of ``tests/sync/`` (``fake_api.py``,
``fake_blobs.py``): each file of a record is a blob. A sync can run on it,
and a build can then read the files that the sync fetched. Every record,
file and time is made up, and no request leaves the machine.

A :class:`Site` holds the sync's workspace, the data folder (the made-up
``root``), and the workspace of a first build, made by hand from the first
run. All their paths in configuration files are relative, so
:meth:`Site.copy` gives a copy that is a site of its own.
"""

import contextlib
import copy
import io
import json
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from geotech_extract.cli import _SYNC_FAILURES, app
from geotech_extract.config import RunConfig, load_config
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace as made_up
from tests.cpt import synthetic as cpt_files
from tests.sync import states
from tests.sync.fake_api import FakeNzgd, FakeTime, file_entry, file_id, record
from tests.sync.fake_blobs import FakeBlobs, FakeSite

TYPES = ("BH", "DMT", "SCP")
"""The types of record that the sync of the site keeps."""
NEW_RECORD = 10
"""The id of the record that :meth:`Site.change` adds."""
CHANGED_RECORD = made_up.CPT
"""The id of the record whose one file :meth:`Site.change` changes."""

FIRST_RUN = 1_764_000_000.0
"""When the first sync run of the site begins."""
DAY_AFTER = FIRST_RUN + 24 * 3600.0
"""A time a day after the first run, for a run after :meth:`Site.change`."""
_BUILD = (
    ("index", "--new-location-assignments"),
    ("extract",),
    ("build-db", "--first-build"),
    ("curate",),
)
runner = CliRunner()


def _listed_time(now: float) -> str:
    """Write a time as the API lists it: UTC, with a ``Z``."""
    moment = datetime.fromtimestamp(now, UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.0Z")


def _cpt_file(record_id: int, scale: float) -> tuple[str, bytes]:
    """Make a CPT workbook of made-up readings, and give its name and bytes."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = cpt_files.write_xlsx_record(
            Path(scratch), record_id, cpt_files.cone_resistances(scale)
        )
        (path,) = folder.iterdir()
        return path.name, path.read_bytes()


def _build_config() -> str:
    """Write the configuration of a build workspace: the sync's data folder.

    Its paths are relative to the workspace (``<folder>/builds/last``), so a
    copy of the site still names its own folders.
    """
    inputs = "../../made-up/inputs"
    lines = [
        "[source]",
        'name = "nzgd"',
        'root = "../../data"',
        f"types = {json.dumps(list(TYPES))}",
        "",
        "[context]",
        f'district_boundaries = "{inputs}/districts.shp"',
        f'suburb_boundaries = "{inputs}/suburbs.shp"',
        "",
        "[context.models]",
        f'westerhoff_2018_gwl = "{inputs}/gwl.tif"',
        f'nlm_2025_gwd = "{inputs}/gwd.tif"',
        f'nlm_2025_gw_std = "{inputs}/gw_std.tif"',
        f'foster_2019_vs30 = "{inputs}/vs30.tif"',
        "",
    ]
    return "\n".join(lines)


def _gex(*words: object) -> str:
    """Give one ``gex`` command through typer, which must end with status 0."""
    result = runner.invoke(app, [str(word) for word in words])
    assert result.exit_code == 0, f"gex {words}: {result.output}"
    return result.output


@dataclass
class Site:
    """A made-up NZGD, the sync on it, and a build made from its first run.

    Parameters
    ----------
    folder : Path
        The folder that holds all of the site.
    fake : FakeSite
        The made-up API and file store.
    time : FakeTime
        The made-up clock of the site.
    """

    folder: Path
    fake: FakeSite
    time: FakeTime

    @property
    def root(self) -> Path:
        """The data folder: ``root`` of the sync, the made-up NZGD's copy."""
        return self.folder / "data"

    @property
    def sync(self) -> Workspace:
        """The workspace of the sync."""
        return Workspace(self.folder / "workspace")

    @property
    def config(self) -> RunConfig:
        """The configuration of the sync, as its config.toml says."""
        return load_config(self.sync.config_path)

    @property
    def last_build(self) -> Workspace:
        """The workspace of the first build: its registry of ids is under ``root``."""
        return Workspace(self.folder / "builds" / "last")

    def run_once(self, now: float) -> int:
        """Give one ``gex sync run`` on the made-up NZGD, at a made-up time.

        The made-up key is set for the run's length (``states.run_once``).

        Parameters
        ----------
        now : float
            The time the run begins, in seconds since the epoch.

        Returns
        -------
        int
            The exit status that ``gex sync run`` would give: 0 when the run
            ends as done, 1 when it stops with an error that the command
            reports in one line (``_SYNC_FAILURES``).
        """
        self.time.now = now
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                states.run_once(self.sync, self.config, self.fake, self.time)
        except _SYNC_FAILURES:
            return 1
        return 0

    def change(self, now: float) -> None:
        """Let the made-up NZGD gain a record and change a file.

        The new record is :data:`NEW_RECORD`, a CPT with a workbook that a
        build can read. The file changed is the workbook of
        :data:`CHANGED_RECORD`: other readings, a later size and time.

        Parameters
        ----------
        now : float
            The time of the change, in seconds since the epoch.
        """
        rows: list[dict[str, Any]] = self.fake.nzgd.records
        name, data = _cpt_file(NEW_RECORD, 1.0)
        number = NEW_RECORD * 100
        self.fake.blobs.put(NEW_RECORD, file_id(number), data)
        kind, display, _, (latitude, longitude) = made_up.RECORDS[made_up.CPT]
        rows.append(
            record(
                NEW_RECORD,
                kind,
                files=[
                    file_entry(
                        file_id(number),
                        name,
                        FileSize=len(data),
                        CreatedOn=_listed_time(now),
                        LastModifiedOn=_listed_time(now),
                    )
                ],
                TypeDisplay=display,
                InvestigationId=f"CPT {NEW_RECORD}",
                Latitude=latitude,
                Longitude=longitude,
                CreatedOn=_listed_time(now),
                LastModifiedOn=_listed_time(now),
            )
        )
        changed = next(row for row in rows if row["Id"] == CHANGED_RECORD)
        (entry,) = changed["Files"]
        _, data = _cpt_file(CHANGED_RECORD, 1.5)
        entry["FileSize"] = len(data)
        entry["LastModifiedOn"] = _listed_time(now)
        self.fake.blobs.put(CHANGED_RECORD, entry["FileId"], data)

    def copy(self, folder: Path) -> "Site":
        """Copy the whole site, made-up NZGD included, to a new folder.

        Parameters
        ----------
        folder : Path
            A folder that is not there yet.

        Returns
        -------
        Site
            The copy, which shares nothing with this site.
        """
        shutil.copytree(self.folder, folder)
        # One deep copy, so that the file store and the site keep sharing
        # one clock.
        fake, time = copy.deepcopy((self.fake, self.time))
        return Site(folder, fake, time)


def made_up_nzgd(folder: Path, start: float = FIRST_RUN) -> tuple[FakeSite, FakeTime]:
    """Make the made-up NZGD of a site that :func:`make` made in ``folder``, anew.

    It is served from the files that :func:`make` wrote in
    ``<folder>/made-up``: the records and files of
    ``tests/synthetic_workspace.py``, as they were when :func:`make` ran.
    The rehearsal of the bot (``tests/bot/rehearsal.py``) calls it in each
    new process, because the made-up NZGD lives in memory only.

    Parameters
    ----------
    folder : Path
        The folder of a site.
    start : float
        The time of the made-up clock; :data:`FIRST_RUN` by default.

    Returns
    -------
    tuple[FakeSite, FakeTime]
        The made-up API and file store, and their clock, at ``start``.
    """
    files_dir = Workspace(folder / "made-up" / "workspace").files_dir
    time = FakeTime(start)
    blobs = FakeBlobs(time)
    rows = []
    for record_id, (
        kind,
        display,
        name,
        (latitude, longitude),
    ) in made_up.RECORDS.items():
        entries = []
        source = files_dir / str(record_id)
        for number, path in enumerate(
            sorted(source.iterdir()) if source.is_dir() else []
        ):
            data = path.read_bytes()
            made = file_id(record_id * 100 + number + 1)
            entries.append(file_entry(made, path.name, FileSize=len(data)))
            blobs.put(record_id, made, data)
        rows.append(
            record(
                record_id,
                kind,
                files=entries,
                TypeDisplay=display,
                InvestigationId=name,
                Latitude=latitude,
                Longitude=longitude,
            )
        )
    return FakeSite(FakeNzgd(rows, blobs=blobs), blobs), time


def make(folder: Path, first_run: float = FIRST_RUN) -> Site:
    """Make a site: the made-up NZGD, one sync run on it, and a build of that.

    The records and files are those of ``tests/synthetic_workspace.py``.
    The data folder is made-up and new, so its registry of ids is new too:
    ``gex build-db --first-build`` is right here and nowhere else.

    Parameters
    ----------
    folder : Path
        An empty folder.
    first_run : float
        The time of the first sync run; :data:`FIRST_RUN` by default.

    Returns
    -------
    Site
        The site, with its first sync run done and its first build made.
    """
    folder.mkdir(parents=True, exist_ok=True)
    made_up.make(folder / "made-up")
    fake, time = made_up_nzgd(folder, first_run)
    site = Site(folder, fake, time)
    states.make_workspace(folder, TYPES)
    assert site.run_once(first_run) == 0

    build = site.last_build
    build.root.mkdir(parents=True)
    _gex("init", build.root)
    build.config_path.write_text(_build_config(), encoding="utf-8")
    for words in _BUILD:
        _gex(words[0], build.root, *words[1:])
    return site
