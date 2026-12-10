"""A researcher's workspace of their own, on a data folder of another account.

The owner, the account that runs the sync, keeps the data folder: the
mirror, the catalog, the sync's store and the registry of ids. A researcher
works under an account of their own, which may read that folder and not
write in it, and follows ``docs/tasks/a-workspace-of-your-own.md``: a
workspace of their own whose ``id_registry`` names a copy of the shared
registry. Another account cannot be had in a test, so the data folder is
made read-only for the test's own account instead (``tests/permissions.py``).

The data folder is made by a real ``gex sync run`` on a made-up NZGD (the
fake API of ``tests/sync``) that serves the files of the synthetic
workspace; no request leaves the machine.
"""

import contextlib
import gzip
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from geotech_extract.cli import app
from geotech_extract.config import load_config
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace
from tests.permissions import needs_permissions, read_only, tree
from tests.sync import states
from tests.sync.fake_api import START, FakeNzgd, FakeTime, file_entry, file_id, record
from tests.sync.fake_blobs import FakeBlobs, FakeSite
from tests.test_practice_workspace import _shown_after

# The pools of the extraction fork worker processes, which Python warns about
# in a process with several threads, as the test process is.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

ROOT = Path(__file__).resolve().parent.parent
RECIPE = ROOT / "docs" / "tasks" / "a-workspace-of-your-own.md"
TYPES = ("BH", "DMT", "SCP")
"""The types of the synthetic records, which the sync keeps."""

runner = CliRunner()


def _site(files: Path, time: FakeTime) -> FakeSite:
    """A made-up NZGD whose records are the synthetic ones, and its files theirs.

    NZGD gives its times with an offset from UTC, which a build needs; the
    fake API's own times have none, so the records are given times with one.
    """
    blobs = FakeBlobs(time)
    rows = []
    for record_id, (kind, shown, name, (latitude, longitude)) in sorted(
        synthetic_workspace.RECORDS.items()
    ):
        folder = files / str(record_id)
        entries = []
        held = sorted(folder.iterdir()) if folder.is_dir() else []
        for number, path in enumerate(held, start=record_id * 100 + 1):
            data = path.read_bytes()
            entries.append(file_entry(file_id(number), path.name, FileSize=len(data)))
            blobs.put(record_id, file_id(number), data)
        rows.append(
            record(
                record_id,
                kind,
                files=entries,
                TypeDisplay=shown,
                InvestigationId=name,
                Latitude=latitude,
                Longitude=longitude,
                EndDate="2020-01-02T00:00:00+13:00",
                CreatedOn="2020-01-03T04:05:06.789+13:00",
                LastModifiedOn="2021-02-03T04:05:06.789+13:00",
            )
        )
    return FakeSite(FakeNzgd(rows, blobs=blobs), blobs)


def _config(data: Path, inputs: Path) -> str:
    """The config.toml of a build workspace on the data folder, as the owner's."""
    return "\n".join(
        [
            "[source]",
            'name = "nzgd"',
            f"root = {json.dumps(str(data))}",
            "",
            "[context]",
            f"district_boundaries = {json.dumps(str(inputs / 'districts.shp'))}",
            f"suburb_boundaries = {json.dumps(str(inputs / 'suburbs.shp'))}",
            "",
            "[context.models]",
            f"westerhoff_2018_gwl = {json.dumps(str(inputs / 'gwl.tif'))}",
            f"nlm_2025_gwd = {json.dumps(str(inputs / 'gwd.tif'))}",
            f"nlm_2025_gw_std = {json.dumps(str(inputs / 'gw_std.tif'))}",
            f"foster_2019_vs30 = {json.dumps(str(inputs / 'vs30.tif'))}",
            "",
        ]
    )


def _gex(*arguments: object) -> str:
    """Run one gex command, which must succeed, and return what it printed."""
    result = runner.invoke(app, [str(argument) for argument in arguments])
    assert result.exit_code == 0, result.output
    return result.output


def _the_script_of_the_recipe(name: str) -> str:
    """The Python block that the recipe tells its reader to save as ``name``."""
    text = RECIPE.read_text(encoding="utf-8")
    found = re.search(
        rf"`{re.escape(name)}`:\n\n```python\n(.*?)\n```", text, flags=re.DOTALL
    )
    assert found is not None, f"the recipe shows no script {name}"
    return found.group(1)


def _the_block_after_the_command_of_the_recipe(option: str) -> dict:
    """The ``gex`` command of the recipe that gives an option, and the block after it.

    Returns
    -------
    dict
        ``words``: the words of the command after ``gex``, with ``$LAST``
        read as the folder ``owner`` of the test; ``text``: the ``text``
        block that the page shows after it.
    """
    (found,) = [
        (words, shown) for _, words, shown in _shown_after(RECIPE) if option in words
    ]
    words, shown = found
    words = [word.replace("$LAST", "owner") for word in words]
    return {"words": words, "text": shown.text}


def _statement(path: Path) -> dict:
    """A statement, without the times its step ran at."""
    statement = json.loads(path.read_text(encoding="utf-8"))
    for key in ("started_at", "ended_at"):
        statement.pop(key)
    return statement


def _results(workspace: Path) -> dict[str, bytes | dict]:
    """Every result file of a workspace: a statement without its times, a
    compressed file by what it holds, any other file by its bytes."""
    found: dict[str, bytes | dict] = {}
    results = workspace / "results"
    for path in sorted(results.rglob("*")):
        name = path.relative_to(results).as_posix()
        if path.is_dir():
            continue
        if path.parent.name == "statements":
            found[name] = _statement(path)
        elif path.suffix == ".gz":
            found[name] = gzip.decompress(path.read_bytes())
        else:
            found[name] = path.read_bytes()
    return found


def _rows(database: Path, *, left_out: tuple[str, ...]) -> dict[str, list]:
    """Every row of every table of a database, but those of the tables left out."""
    uri = f"file:{database}?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        tables = [
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
            if name not in left_out
        ]
        return {
            table: sorted(
                connection.execute(f'SELECT * FROM "{table}"').fetchall(), key=repr
            )
            for table in tables
        }


def _ids(database: Path) -> list[tuple]:
    """The ids of a database's copy of the registry, but the build that last held each."""
    uri = f"file:{database}?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        return connection.execute(
            "SELECT kind, id, source, source_record_id, source_created_at,"
            " reading_key, fingerprint, first_build_id FROM id_registry"
            " ORDER BY kind, id"
        ).fetchall()


@needs_permissions
def test_a_researcher_builds_on_a_data_folder_they_cannot_write_with_the_owner_s_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = synthetic_workspace.make(tmp_path / "made-up").files_dir
    inputs = tmp_path / "made-up" / "inputs"
    data = tmp_path / "data"
    data.mkdir()

    # The owner: a sync, then a first build, on a folder it may write.
    sync, _ = states.make_workspace(tmp_path / "sync", TYPES)
    sync.config_path.write_text(
        f'[source]\nname = "nzgd"\nroot = {json.dumps(str(data))}\n'
        f"types = {json.dumps(list(TYPES))}\n",
        encoding="utf-8",
    )
    time = FakeTime(START)
    states.run_once(sync, load_config(sync.config_path), _site(files, time), time)
    owner = tmp_path / "owner"
    owner.mkdir()
    (owner / "config.toml").write_text(_config(data, inputs), encoding="utf-8")
    _gex("init", owner)
    _gex("index", owner, "--new-location-assignments")
    _gex("extract", owner, "--workers", 2)
    _gex("build-db", owner, "--first-build")
    _gex("curate", owner)
    state = data / "nzgd" / "state"
    assert sorted(path.name for path in state.glob("sync.sqlite*")) == ["sync.sqlite"]

    # The researcher: a workspace of their own, as the recipe makes it, in a
    # folder of their own. Their account may read the data folder and not
    # write in it.
    monkeypatch.chdir(tmp_path)
    mine = Workspace(Path("my-workspace"))
    mine.root.mkdir()
    for name in ("config.toml", "location_assignments.csv.gz"):
        (mine.root / name).write_bytes((owner / name).read_bytes())
    _gex("init", mine.root)
    before = tree(data)
    with read_only(data):
        _gex("index", mine.root)
        _gex("extract", mine.root, "--workers", 2)

        # Without a registry of its own, the build is refused at once.
        refused = runner.invoke(app, ["build-db", str(mine.root)])
        assert refused.exit_code == 1
        (line,) = refused.stderr.splitlines()
        assert line == (
            f"Error: source.root puts the registry of ids at {state / 'id_registry.db'},"
            " which this account cannot write. gex build-db writes the registry and"
            " its lock. To build in a workspace of your own on the shared data,"
            " number with a copy of the registry: name a file of your workspace"
            " with id_registry in config.toml, and copy the registry there, as"
            " docs/tasks/a-workspace-of-your-own.md says. If this account runs the"
            " shared builds, it must own the registry: see the entry Permission"
            " denied under <root>/nzgd/state in docs/tasks/run-a-sync-and-a-build.md"
        )

        # Steps 3 and 4 of the recipe: name a registry of one's own, and copy
        # the shared one there with the recipe's script.
        configured = mine.config_path.read_text(encoding="utf-8")
        mine.config_path.write_text(
            configured.replace(
                f"root = {json.dumps(str(data))}\n",
                f"root = {json.dumps(str(data))}\n"
                'id_registry = "state/id_registry.db"\n',
            ),
            encoding="utf-8",
        )
        # Step 3 without step 4: the build is refused with the words of an
        # entry of the recipe's If it refuses, which says never to give
        # --first-build here.
        refused = runner.invoke(app, ["build-db", str(mine.root)])
        assert refused.exit_code == 1
        (line,) = refused.stderr.splitlines()
        heading = "no registry of ids is at my-workspace/state/id_registry.db"
        assert line.startswith(f"Error: {heading}:")
        recipe = RECIPE.read_text(encoding="utf-8")
        entry = recipe.split(f"### `{heading}`\n", 1)[1].split("\n### ", 1)[0]
        assert "step 4" in entry
        assert "Never\ngive `--first-build` here" in entry
        assert not list((mine.root / "databases").glob("*.db"))
        script = tmp_path / "copy_registry.py"
        script.write_text(_the_script_of_the_recipe(script.name), encoding="utf-8")
        shared = state / "id_registry.db"
        copied = subprocess.run(
            [
                sys.executable,
                "-I",
                script.name,
                str(shared),
                "my-workspace/state/id_registry.db",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        _gex("build-db", mine.root)
        _gex("curate", mine.root)
        # A second copy is refused: the first holds what the builds added.
        again = subprocess.run(
            [
                sys.executable,
                "-I",
                script.name,
                str(shared),
                "my-workspace/state/id_registry.db",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    assert tree(data) == before

    count = len(_ids(owner / "databases" / "as_extracted.db"))
    assert copied.stdout == (
        f"{count} ids copied from {shared} to my-workspace/state/id_registry.db\n"
    )
    assert again.returncode == 1
    assert again.stderr == (
        "my-workspace/state/id_registry.db is there already: make a new workspace"
        " for a new copy\n"
    )

    # Step 6 of the recipe: the check that the build kept every id of the
    # last shared build, with the recipe's own command, given in the folder
    # of the researcher, on the owner's databases, which they cannot write.
    shown = _the_block_after_the_command_of_the_recipe("--ids-only")
    owners_files = tree(owner)
    with read_only(owner):
        checked = runner.invoke(app, shown["words"])
        assert checked.exit_code == 0, checked.output
        assert checked.output == shown["text"].replace("<n>", str(count))
        # And the whole comparison: the researcher's databases are the
        # owner's, but for the rows that say when and by which build.
        for name in ("as_extracted.db", "curated.db"):
            databases = [owner / "databases" / name, mine.root / "databases" / name]
            compared = runner.invoke(app, ["compare", *map(str, databases)])
            assert compared.exit_code == 0, compared.output
            assert compared.output.endswith(
                f"ids of A that B does not keep: 0 of {count}\nEqual.\n"
            ), compared.output
    assert tree(owner) == owners_files

    # The researcher's results are the owner's, of the same state of the
    # source, file for file; and every id is the owner's.
    index = json.loads((mine.root / "results/statements/index.json").read_text())
    owners = json.loads((owner / "results/statements/index.json").read_text())
    assert index["source"][0]["last_run"] == owners["source"][0]["last_run"]
    assert index["source"][0]["last_run"] is not None
    assert index["catalog"]["sha256"] == owners["catalog"]["sha256"]
    assert _results(mine.root) == _results(owner)
    # Apart from the copy of the registry, which says which build last held
    # each id, and the tables that say when and by which build each was made.
    for name in ("as_extracted.db", "curated.db"):
        assert _ids(mine.root / "databases" / name) == _ids(owner / "databases" / name)
        left_out = ("build_info", "curation_run", "id_registry")
        assert _rows(mine.root / "databases" / name, left_out=left_out) == _rows(
            owner / "databases" / name, left_out=left_out
        )
