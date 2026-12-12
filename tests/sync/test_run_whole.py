"""``gex sync run``, whole: a plan carried out, taken up after a stop anywhere.

Every test builds a source's root and a workspace in ``tmp_path`` and runs
the command against a made-up API and a made-up file store
(``fake_blobs.FakeSite``) on a made-up clock (``fake_api.FakeTime``). A stop
is made by a made-up ``BaseException`` (:class:`_Kill`) that nothing in the
command catches, as a killed process would leave things.

The scenario most tests share is :func:`_third_run`: a template made once
(a first run that fetches everything, then a second that first misses two
records), and the listing of a third run in which a file changed at the
source, one was renamed with a new file at its old name, one left, a record
left for the second time, one came back, and one is new.
"""

import contextlib
import csv
import gzip
import logging
import os
import re
import shutil
import sqlite3
from collections import Counter
from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from geotech_extract.config import RunConfig
from geotech_extract.credentials import MissingSecretError
from geotech_extract.sync import (
    apply,
    apply_run,
    catalog,
    common,
    compare,
    fetch,
    folder,
    model,
    status,
    stops,
    take_up,
)
from geotech_extract.sync import plan as sync_plan
from geotech_extract.sync import run as sync_run
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, KnownFile
from geotech_extract.sync.report import SEARCHED
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Response, Transport
from geotech_extract.times import utc_seconds, utc_text
from geotech_extract.workspace import Workspace
from tests.sync import prepared, test_run
from tests.sync.breaking import Breaking
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeResponse,
    FakeTime,
    Request,
    file_entry,
    file_id,
    record,
)
from tests.sync.fake_blobs import HOST, SIGNATURE, FakeBlobs, FakeSite

TYPES = ("CPT",)
DAY = 24 * 3600
CHANGED = "2025-06-01T00:00:00.0"
"""A ``LastModifiedOn`` later than the one :func:`file_entry` gives."""
BIG = 2_500_000
"""The length of the one blob of the third run read in several pieces (the
file store's client reads a megabyte at a time)."""


class _Kill(BaseException):
    """A made-up stop that nothing in the command catches, as a killed process."""


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def content(number: int, length: int = 2500) -> bytes:
    """Made-up bytes of a blob, told apart by their number."""
    return (f"made-up blob {number}\n".encode() * length)[:length]


# A site, and the transport that can be told to kill.


@dataclass
class Killer:
    """Raises :class:`_Kill` at the n-th call of one point, counting every call."""

    point: str | None = None
    n: int = 0
    seen: Counter[str] = field(default_factory=Counter)
    fired: bool = False

    def tick(self, point: str) -> None:
        self.seen[point] += 1
        if point == self.point and self.seen[point] == self.n:
            self.fired = True
            raise _Kill(f"made up: killed at call {self.n} of {point}")


class _Reading:
    """An answer of the file store whose body's reads are counted, and may kill."""

    def __init__(self, answer: Response, killer: Killer) -> None:
        self.status = answer.status
        self.headers = answer.headers
        self._answer = answer
        self._killer = killer

    def read(self, size: int = -1) -> bytes:
        self._killer.tick("read")
        return self._answer.read(size)


class Killing:
    """The made-up site, each request and each read of a blob's body a point."""

    def __init__(self, inner: Transport, killer: Killer) -> None:
        self.inner = inner
        self.killer = killer

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        self.killer.tick("open")
        opened = self.inner.open(method, url, headers, timeout)
        if urlsplit(url).netloc == HOST and method == "GET":
            return self._reading(opened)
        return opened

    @contextlib.contextmanager
    def _reading(self, opened: AbstractContextManager[Response]) -> Generator[Response]:
        with opened as answer:
            yield _Reading(answer, self.killer)


@dataclass
class Site:
    """A workspace whose source's root is in a test's folder; the made-up site."""

    folder: Path
    workspace: Workspace
    config: RunConfig
    layout: SourceLayout
    time: FakeTime
    files: FakeBlobs
    nzgd: "_Nzgd"
    killer: Killer
    transport: Transport

    def run(
        self,
        *,
        plan_only: bool = False,
        allow_large_plan: bool = False,
        abandon: bool = False,
    ) -> None:
        sync_run.run(
            self.workspace,
            self.config,
            plan_only=plan_only,
            allow_large_plan=allow_large_plan,
            abandon=abandon,
            transport=self.transport,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def lists(
        self, record_id: int, *files: tuple[int, str], record_type: str = "CPT"
    ) -> None:
        """List a record with its files, by number and name; their blobs put."""
        entries = []
        for number, name in files:
            data = content(number)
            entries.append(file_entry(file_id(number), name, FileSize=len(data)))
            self.files.put(record_id, file_id(number), data)
        self.nzgd.records.append(record(record_id, record_type, files=entries))

    def row(self, record_id: int) -> dict[str, Any]:
        return next(row for row in self.nzgd.records if row["Id"] == record_id)

    def entry(self, record_id: int, number: int) -> dict[str, Any]:
        return next(
            entry
            for entry in self.row(record_id)["Files"]
            if entry["FileId"] == file_id(number)
        )

    def unlist(self, record_id: int) -> None:
        self.nzgd.records.remove(self.row(record_id))

    def change(self, record_id: int, number: int, data: bytes) -> None:
        """Change a listed file at the source: its time, its size and its blob."""
        entry = self.entry(record_id, number)
        entry["LastModifiedOn"] = CHANGED
        entry["FileSize"] = len(data)
        self.files.put(record_id, file_id(number), data)

    def runs(self) -> list[tuple[int, str, str]]:
        with Store(self.layout.store) as store:
            return store.connection_for_tests.execute(
                "SELECT run_id, phase, note FROM run ORDER BY run_id"
            ).fetchall()

    def last_run(self) -> int:
        return self.runs()[-1][0]

    def events(self, run_id: int) -> list[tuple[str, int | None, str | None, str]]:
        with Store(self.layout.store) as store:
            return [
                (kind, record_id, an_id, words)
                for _, kind, record_id, an_id, words in store.events(run_id)
            ]

    def kinds(self, run_id: int) -> list[str]:
        return [kind for kind, _, _, _ in self.events(run_id)]

    def run_dir(self, run_id: int | None = None) -> Path:
        run_id = self.last_run() if run_id is None else run_id
        with Store(self.layout.store) as store:
            (started_at,) = store.connection_for_tests.execute(
                "SELECT started_at FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self.layout.run_dir(model.run_name(started_at, run_id))

    def run_name(self, run_id: int | None = None) -> str:
        return self.run_dir(run_id).name

    def report(self, run_id: int | None = None) -> str:
        return (self.run_dir(run_id) / "report.txt").read_text(encoding="utf-8")

    def plan(self, run_id: int | None = None) -> list[Action]:
        return sync_plan.read_plan(self.run_dir(run_id) / "plan.tsv")

    def actions(self, run_id: int | None = None) -> list[Action]:
        with Store(self.layout.store) as store:
            return store.actions(self.last_run() if run_id is None else run_id)

    def pending(self, run_id: int | None = None) -> list[tuple[int, Action]]:
        with Store(self.layout.store) as store:
            return store.pending_actions(self.last_run() if run_id is None else run_id)

    def known(self, record_id: int, number: int) -> KnownFile:
        with Store(self.layout.store) as store:
            return next(
                known
                for known in store.known_files(record_id)
                if known.file_id == file_id(number)
            )

    def gets(self, start: int = 0) -> list[tuple[int, str]]:
        """The blobs asked for whole (GET), by record and file id, from a request on."""
        return [
            _blob(request)
            for request in self.files.requests[start:]
            if request.method == "GET"
        ]

    def api_paths(self, start: int = 0) -> list[str]:
        return [request.path for request in self.nzgd.requests[start:]]


def _blob(request: Request) -> tuple[int, str]:
    _, _, record_id, an_id = urlsplit(request.url).path.split("/")
    return int(record_id), an_id


class _Nzgd(FakeNzgd):
    """The made-up API, but that the count and the pages leave out ``hidden``
    records, which still answer when asked for one by one, but those also
    ``refused``, which answer 403 when asked for one by one."""

    def __init__(self, records: list[dict[str, Any]], *, blobs: FakeBlobs) -> None:
        super().__init__(records, blobs=blobs)
        self.hidden: set[int] = set()
        self.refused: set[int] = set()

    def _answer(self, method: str, url: str) -> Any:
        path = urlsplit(url).path
        if any(path.endswith(f"/Investigation/{n}") for n in self.refused):
            return FakeResponse(403, {}, b"")
        if not path.endswith(("/Investigation", "/Investigation/$count")):
            return super()._answer(method, url)
        kept = self.records
        self.records = [row for row in kept if row["Id"] not in self.hidden]
        try:
            return super()._answer(method, url)
        finally:
            self.records = kept


def _site(
    folder: Path, *, now: float = START, types: tuple[str, ...] = TYPES, **sync: int
) -> Site:
    root = folder / "data"
    root.mkdir(exist_ok=True)
    workspace = Workspace(folder / "ws")
    workspace.create()
    options: dict[str, Any] = {"root": str(root), "types": list(types)}
    if sync:
        options["sync"] = sync
    config = RunConfig(source="nzgd", source_options=options, parameters={}, context={})
    time = FakeTime(now)
    files = FakeBlobs(time)
    nzgd = _Nzgd([], blobs=files)
    killer = Killer()
    return Site(
        folder,
        workspace,
        config,
        SourceLayout(root / "nzgd"),
        time,
        files,
        nzgd,
        killer,
        Killing(FakeSite(nzgd, files), killer),
    )


# What a site holds at the end.

_TIMES = ("fetched_at", "held_modified_at", "checked_at")
"""The columns of ``file`` that hold a time of the clock."""


def _tree(path: Path) -> dict[str, bytes]:
    """Every file under a folder, by its path relative to it, and its bytes."""
    if not path.exists():
        return {}
    return {
        each.relative_to(path).as_posix(): each.read_bytes()
        for each in sorted(path.rglob("*"))
        if each.is_file()
    }


def _rows(site: Site) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Every row of ``record``, and of ``file`` with its times aside."""
    with Store(site.layout.store) as store:
        connection = store.connection_for_tests
        records = connection.execute(
            "SELECT * FROM record ORDER BY record_id"
        ).fetchall()
        cursor = connection.execute("SELECT * FROM file ORDER BY record_id, file_id")
        names = [column[0] for column in cursor.description]
        files = [
            tuple(
                None if name in _TIMES else value
                for name, value in zip(names, row, strict=True)
            )
            for row in cursor.fetchall()
        ]
    return records, files


def _end(site: Site) -> tuple[object, ...]:
    """What a run leaves: the mirror, the archive, staging, the rows, the runs."""
    return (
        _tree(site.layout.mirror),
        _tree(site.layout.archive),
        _tree(site.layout.staging),
        _rows(site),
        [(run_id, phase) for run_id, phase, _ in site.runs()],
        site.pending(),
    )


def _flat(text: str) -> str:
    """The text with each run of white space, line breaks included, one space."""
    return " ".join(text.split())


# The scenario of three runs.


def _first_listing(site: Site) -> None:
    """Records 1 to 3, 5 and 6 of CPT with their files; 4 of BH, not configured."""
    site.lists(1, (11, "a.pdf"), (12, "b.pdf"), (13, "c.pdf"))
    site.lists(2, (21, "d.pdf"), (22, "e.pdf"))
    site.lists(3, (31, "f.pdf"))
    site.lists(4, (41, "borehole.pdf"), record_type="BH")
    site.lists(5, (51, "g.pdf"))
    site.lists(6, (61, "h.pdf"))


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A first run that fetched everything, a second that first missed 5 and 6,
    and a held file (2's d.pdf) never checked against its blob."""
    folder = tmp_path_factory.mktemp("template")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("NZGD_API_KEY", KEY)
        site = _site(folder)
        _first_listing(site)
        site.run()
        site.unlist(5)
        site.unlist(6)
        site.time.now += DAY
        site.run()
    with Store(site.layout.store) as store:
        store.connection_for_tests.execute(
            "UPDATE file SET checked_at = NULL WHERE record_id = 2 AND file_id = ?",
            (file_id(21),),
        )
    assert [phase for _, phase, _ in site.runs()] == [model.DONE, model.DONE]
    return folder


def _third_run(template: Path, folder: Path) -> Site:
    """A copy of the template, and the listing of the third run.

    The blobs of the first listing are put again in the same order, so that
    their ETags are those the store has.
    """
    shutil.copytree(template, folder)
    site = _site(folder, now=START + 2 * DAY)
    _first_listing(site)
    site.change(1, 11, content(111))
    site.entry(1, 12)["FileName"] = "b2.pdf"
    new = file_entry(file_id(14), "b.pdf", FileSize=BIG)
    site.row(1)["Files"].append({**new, "EntityKey": 1})
    site.files.put(1, file_id(14), content(14, BIG))
    site.row(2)["Files"] = [site.entry(2, 21)]
    site.row(2)["Files"].append(
        {**file_entry(file_id(23), "i.pdf", FileSize=len(content(23))), "EntityKey": 2}
    )
    site.files.put(2, file_id(23), content(23))
    site.unlist(6)
    site.lists(7, (71, "j.pdf"))
    return site


# The whole.


def test_a_first_run_fetches_every_listed_file_into_the_mirror(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)

    site.run()

    mirror = _tree(site.layout.mirror)
    assert mirror == {
        f"{record_id}/{name}": content(number)
        for record_id, number, name in [
            (1, 11, "a.pdf"),
            (1, 12, "b.pdf"),
            (1, 13, "c.pdf"),
            (2, 21, "d.pdf"),
            (2, 22, "e.pdf"),
            (3, 31, "f.pdf"),
            (5, 51, "g.pdf"),
            (6, 61, "h.pdf"),
        ]
    }
    assert list(site.layout.staging.rglob("*")) == []
    with Store(site.layout.store) as store:
        files = list(store.known_files())
        blobs = site.files.blobs
        for known in files:
            assert known.status == model.HELD
            assert known.origin == "production"
            assert known.bytes == len(blobs[(known.record_id, known.file_id)].content)
            assert known.etag == blobs[(known.record_id, known.file_id)].etag
            assert known.sha256 == fetch_sha(
                blobs[(known.record_id, known.file_id)].content
            )
        assert len(files) == 8
        assert {known.record_id for known in store.known_records()} == {
            1,
            2,
            3,
            4,
            5,
            6,
        }
    assert site.runs() == [(1, model.DONE, "")]
    with gzip.open(site.layout.catalog, "rt", encoding="utf-8", newline="") as text:
        rows = list(csv.reader(text))
    assert rows[0][0] == "Id"
    assert [row[0] for row in rows[1:]] == ["1", "2", "3", "4", "5", "6"]
    report = site.report()
    flat = _flat(report)
    assert f"run {site.run_name()} of nzgd" in flat
    assert "ended as done" in flat
    assert "NZGD counted 6 records before the listing and 6 after" in flat
    assert "8 fetch: new file" in flat
    assert "Safeguards: none was tripped." in flat
    assert "What left NZGD:" in report
    assert "Fetched: 8 files" in flat
    assert "Not fetched: none." in flat
    assert "The catalog: 6 records" in flat
    assert str(site.layout.catalog) in flat
    assert "Events (" in report
    assert "The run's log is run.log beside this report." in flat


def fetch_sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def test_a_second_run_on_an_unchanged_api_plans_nothing_and_asks_azure_nothing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    before = _tree(site.layout.mirror)
    asked = len(site.files.requests)
    site.time.now += 3600

    site.run()

    assert site.actions(2) == []
    assert site.files.requests[asked:] == []
    assert _tree(site.layout.mirror) == before
    assert site.runs() == [(1, model.DONE, ""), (2, model.DONE, "")]


def test_after_two_runs_only_the_seconds_listing_is_kept(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.time.now += 3600

    site.run()

    with Store(site.layout.store) as store:
        assert store.connection_for_tests.execute(
            "SELECT DISTINCT run_id FROM listed_record"
        ).fetchall() == [(2,)]
        assert store.connection_for_tests.execute(
            "SELECT DISTINCT run_id FROM listed_file"
        ).fetchall() == [(2,)]


def test_one_line_names_the_run_what_it_did_and_its_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)

    site.run()

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0] == (
        f"run {site.run_name()}: 8 files fetched, 0 archived, 0 renamed; the"
        f" report is {site.run_dir() / 'report.txt'}"
    )


def test_a_run_carries_out_changes_renames_and_departures(
    template: Path, tmp_path: Path
) -> None:
    site = _third_run(template, tmp_path / "site")

    site.run()

    assert site.runs()[-1] == (3, model.DONE, "")
    name = site.run_name()
    assert _tree(site.layout.mirror) == {
        "1/a.pdf": content(111),
        "1/b.pdf": content(14, BIG),
        "1/b2.pdf": content(12),
        "1/c.pdf": content(13),
        "2/d.pdf": content(21),
        "2/i.pdf": content(23),
        "3/f.pdf": content(31),
        "5/g.pdf": content(51),
        "7/j.pdf": content(71),
    }
    archive = _tree(site.layout.archive)
    assert {
        path: data for path, data in archive.items() if path != f"{name}/manifest.tsv"
    } == {
        f"{name}/1/a.pdf": content(11),
        f"{name}/2/e.pdf": content(22),
        f"{name}/6/h.pdf": content(61),
    }
    manifest = archive[f"{name}/manifest.tsv"].decode().splitlines()
    assert manifest[0] == "\t".join(apply.MANIFEST_HEADER)
    assert sorted(manifest[1:]) == sorted(
        [
            f"archive/{name}/1/a.pdf\tmirror/1/a.pdf\tchanged at the source\t{file_id(11)}\t2500",
            f"archive/{name}/2/e.pdf\tmirror/2/e.pdf\tno longer listed\t{file_id(22)}\t2500",
            f"archive/{name}/6/h.pdf\tmirror/6/h.pdf\trecord no longer listed\t{file_id(61)}\t2500",
        ]
    )
    assert site.known(1, 11).status == model.HELD
    assert site.known(1, 11).bytes == len(content(111))
    assert site.known(1, 12).place == "mirror/1/b2.pdf"
    assert site.known(2, 22).status == model.ARCHIVED
    assert site.known(2, 22).place == f"archive/{name}/2/e.pdf"
    assert site.known(6, 61).status == model.ARCHIVED
    with Store(site.layout.store) as store:
        statuses = {known.record_id: known.status for known in store.known_records()}
    assert statuses == {
        1: model.LISTED,
        2: model.LISTED,
        3: model.LISTED,
        4: model.LISTED,
        5: model.LISTED,
        6: model.NOT_LISTED,
        7: model.LISTED,
    }
    report = site.report()
    left = report[report.index("What left NZGD:") : report.index("Fetched:")]
    assert "Records no longer listed (1):\n  6\n" in left
    assert "Records listed again (1):\n  5\n" in left
    flat = _flat(left)
    assert (
        f"record 2, file {file_id(22)}, no longer listed: archive/{name}/2/e.pdf"
        in flat
    )
    assert (
        f"record 6, file {file_id(61)}, record no longer listed:"
        f" archive/{name}/6/h.pdf" in flat
    )
    assert "a.pdf" not in left
    assert str(site.layout.archive_dir(name) / "manifest.tsv") in flat
    assert "1 held file the same as its blob" in _flat(report)


# The whole, taken up after a stop anywhere.

POINTS = (
    "open",
    "read",
    "move",
    "note_fetched",
    "settle",
    "set_phase",
    "write_catalog",
)
"""Where a run is killed: the n-th request, read of a blob's body, move of a
file, note of a file fetched, settle of a record, phase set, and catalog."""


@contextlib.contextmanager
def _armed(site: Site, point: str, n: int) -> Generator[None]:
    """Kill the n-th call of a point within the block."""
    killer = site.killer
    killer.point, killer.n, killer.seen, killer.fired = point, n, Counter(), False

    def counted(name: str, real: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            killer.tick(name)
            return real(*args, **kwargs)

        return call

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(fetch, "move_new", counted("move", fetch.move_new))
        patch.setattr(apply, "move_new", counted("move", apply.move_new))
        for method in ("note_fetched", "settle", "set_phase"):
            patch.setattr(Store, method, counted(method, getattr(Store, method)))
        patch.setattr(
            catalog, "write_catalog", counted("write_catalog", catalog.write_catalog)
        )
        try:
            yield
        finally:
            killer.point = None


def _noted_and_renamed(site: Site) -> set[tuple[int, str]]:
    """The files the unfinished run noted fetched whose ``.part`` was renamed."""
    with Store(site.layout.store) as store:
        unfinished = store.unfinished_run(model.KIND_RUN)
        assert unfinished is not None
        notes = store.fetched(unfinished.run_id)
        targets = {
            (action.record_id, action.file_id): action.target or ""
            for action in store.actions(unfinished.run_id)
            if action.kind == model.FETCH
        }
    renamed = set()
    for key in notes:
        staged = folder.resolve(site.layout.root, folder.staged_place(targets[key]))
        if not staged.with_name(staged.name + fetch.PART).exists():
            renamed.add(key)
    return renamed


def test_a_listing_that_cannot_be_read_stops_the_run_before_a_record_is_asked_for(
    template: Path, tmp_path: Path
) -> None:
    # The store damaged once the third run has listed (its table listed_file
    # gone): the run taken up is refused by the store before it asks for the
    # record its listing lacks, and notes no miss.
    site = _third_run(template, tmp_path / "third")
    with _armed(site, "set_phase", 1), pytest.raises(_Kill):
        site.run()
    run_id = site.last_run()
    asked = len(site.nzgd.requests)
    with contextlib.closing(sqlite3.connect(site.layout.store)) as connection:
        connection.execute("DROP TABLE listed_file")
        connection.commit()

    with pytest.raises(StoreError) as raised:
        site.run()

    assert str(raised.value).startswith(
        f"cannot read the listing of run {run_id} from the sync store"
    )
    assert str(raised.value).endswith(": no such table: listed_file")
    assert site.api_paths(asked) == ["/Investigation", "/Investigation/$count"]
    with contextlib.closing(sqlite3.connect(site.layout.store)) as connection:
        assert (
            connection.execute(
                "SELECT * FROM miss WHERE run_id = ?", (run_id,)
            ).fetchall()
            == []
        )


def test_a_run_killed_anywhere_and_run_again_ends_as_an_untouched_run(
    template: Path, tmp_path: Path
) -> None:
    untouched = _third_run(template, tmp_path / "untouched")
    untouched.run()
    expected = _end(untouched)
    gets = Counter(untouched.gets())
    kills: Counter[str] = Counter()
    for point in POINTS:
        n = 1
        while True:
            site = _third_run(template, tmp_path / f"{point}-{n}")
            with _armed(site, point, n):
                try:
                    site.run()
                except _Kill:
                    pass
            if not site.killer.fired:
                assert _end(site) == expected, point
                break
            kills[point] += 1
            where = f"call {n} of {point}"
            assert "stopped in phase" in _flat(site.report()), where
            assert "_Kill: made up: killed at" in _flat(site.report()), where
            renamed = _noted_and_renamed(site)
            asked = len(site.files.requests)

            site.run()

            assert _end(site) == expected, where
            again = site.gets(asked)
            assert not set(again) & renamed, where
            both = Counter(site.gets())
            assert sum(both.values()) <= sum(gets.values()) + 1, where
            assert all(both[blob] <= gets[blob] + 1 for blob in both), where
            n += 1
    # The kills the harness makes; a change of the scenario changes them.
    assert dict(kills) == {
        "open": 13,
        "read": 6,
        "move": 12,
        "note_fetched": 4,
        "settle": 5,
        "set_phase": 5,
        "write_catalog": 1,
    }


# The whole, as a first run's plan and the files it finds.


def _stopped_by(
    patch: pytest.MonkeyPatch, module: object, name: str, *, once: bool = True
) -> None:
    """Make a function of a module raise :class:`_Kill`, once or every time."""
    real = getattr(module, name)

    def killing(*args: Any, **kwargs: Any) -> Any:
        if once:
            patch.setattr(module, name, real)
        raise _Kill(f"made up: killed in {name}")

    patch.setattr(module, name, killing)


def test_a_held_file_found_to_differ_is_marked_and_the_next_run_fetches_it(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    with Store(site.layout.store) as store:
        store.connection_for_tests.execute(
            "UPDATE file SET checked_at = NULL WHERE record_id = 2 AND file_id = ?",
            (file_id(21),),
        )
    other = content(921)
    site.files.put(2, file_id(21), other)
    site.row(2)["Files"].append(
        {**file_entry(file_id(23), "i.pdf", FileSize=len(content(23))), "EntityKey": 2}
    )
    site.files.put(2, file_id(23), content(23))
    site.time.now += 3600

    site.run()

    marked = site.known(2, 21)
    assert (marked.status, marked.place) == (model.TO_FETCH, "mirror/2/d.pdf")
    assert (site.layout.mirror / "2" / "d.pdf").read_bytes() == content(21)
    assert site.plan(2) == site.actions(2)
    assert [(a.kind, a.file_id) for a in site.actions(2)] == [
        (model.FETCH, file_id(23))
    ]
    assert site.runs()[-1] == (2, model.DONE, "")
    report = _flat(site.report(2))
    assert "0 held files the same as their blobs" in report
    assert "1 differing, marked to fetch by the next run" in report
    assert f"record 2, file {file_id(21)}: the MD5 differs" in report
    site.time.now += 3600

    site.run()

    assert [(a.kind, a.reason, a.file_id) for a in site.actions(3)] == [
        (model.ARCHIVE, compare.DIFFERS_FROM_SOURCE, file_id(21)),
        (model.FETCH, compare.DIFFERS_FROM_SOURCE, file_id(21)),
    ]
    assert (site.layout.mirror / "2" / "d.pdf").read_bytes() == other
    archived = site.layout.archive_dir(site.run_name(3)) / "2" / "d.pdf"
    assert archived.read_bytes() == content(21)
    assert site.known(2, 21).status == model.HELD


def test_a_blob_gone_ends_the_run_done_and_the_next_run_fetches_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.files.remove(3, file_id(31))

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    line = capsys.readouterr().out
    assert "7 files fetched" in line
    assert "not done, for the next run: 1 file not fetched;" in line
    report = site.report()
    head = _flat(report[: report.index("NZGD counted")])
    assert "ended as done. Not done: 1 file not fetched." in head
    not_fetched = _flat(report[report.index("Not fetched (1):") :])
    assert f"record 3, file {file_id(31)} (mirror/3/f.pdf): " in not_fetched
    assert "404" in not_fetched[: not_fetched.index("Checked against")]
    assert site.known(3, 31).status == model.TO_FETCH
    assert not (site.layout.mirror / "3" / "f.pdf").exists()
    site.files.put(3, file_id(31), content(31))
    site.time.now += 3600

    site.run()

    assert [(a.kind, a.reason) for a in site.actions(2)] == [
        (model.FETCH, compare.STILL_TO_FETCH)
    ]
    assert (site.layout.mirror / "3" / "f.pdf").read_bytes() == content(31)
    assert site.known(3, 31).status == model.HELD


# The safeguards.


def _holding_101(site: Site) -> None:
    """Record 1 known, its 101 files held in the mirror; the API lists none of them,
    and lists record 2 with a file to fetch."""
    site.layout.create()
    files = [prepared.listed_file(file_id(n), f"old {n}.pdf") for n in range(101)]
    with Store(site.layout.store) as store:
        prepared.hold(
            store, prepared.listed_record(1, *files), mirror=site.layout.mirror
        )
    site.lists(1)
    site.lists(2, (21, "d.pdf"))


def _started_at(site: Site, run_id: int) -> str:
    with Store(site.layout.store) as store:
        (started_at,) = store.connection_for_tests.execute(
            "SELECT started_at FROM run WHERE run_id = ?", (run_id,)
        ).fetchone()
    return started_at


def _deadline(site: Site, run_id: int) -> str:
    """The time until which the flag is taken for a run: its start and 24 hours."""
    return utc_text(utc_seconds(_started_at(site, run_id)) + DAY)


RECOVER_RECIPE = (
    Path(__file__).parents[2] / "docs" / "tasks" / "recover-a-stopped-sync.md"
)
"""The recipe whose sections the words of a stop at a plan name."""


def _places_of_the_recipe(text: str) -> dict[str, str]:
    """The text of each place of the recipe that a stop's words can name.

    The box at the top: the lines of the block quote above section 1. A
    section: from its heading (``## 2. ...``) to the next ``## ``. A step:
    from ``4. `` at the start of a line of its section, above the section's
    first ``### `` (the list of steps of a later heading is another), to the
    next step or heading.
    """
    head, _, _ = text.partition("\n## 1. ")
    places = {
        "the box at the top": "\n".join(
            line for line in head.splitlines() if line.startswith(">")
        )
    }
    for part in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        if number := re.match(r"(\d+)\. ", part):
            section = f"section {number.group(1)}"
            places[section] = part
            steps = part.split("\n### ")[0]
            for step in re.finditer(
                r"^(\d+)\. (.*?)(?=^\d+\. |^#{2,6} |\Z)",
                steps,
                flags=re.MULTILINE | re.DOTALL,
            ):
                places[f"{section}, step {step.group(1)}"] = step.group(2)
    return places


def test_each_place_of_the_recipe_that_a_stop_at_a_plan_names_holds_what_it_is_named_for(
    tmp_path: Path,
) -> None:
    """The words of the stop are kept in report.txt and in the store.

    So a section that moves in the recipe must not leave them naming another:
    each place they name must still hold what they send the person there for.
    """
    site = _site(tmp_path)
    _holding_101(site)
    with pytest.raises(SyncStop) as raised:
        site.run()
    words = str(raised.value)
    # What each place is named for, as the words say, and words that it holds.
    named_for = {
        "section 2": (
            "the plan and its report: what each safeguard means",
            ["### The run stopped at its plan: a safeguard", "#### `files to archive:"],
        ),
        "section 1, step 4": (
            "the lines under Types: of gex sync status",
            ["the lines under `Types:`"],
        ),
        "the box at the top": (
            "when --abandon is right: the listing may be wrong",
            ["right when the listing may be wrong", "`--abandon`"],
        ),
        "section 3": (
            "what --allow-large-plan does",
            ["--allow-large-plan", "makes the plan again from the same listing"],
        ),
    }
    places = _places_of_the_recipe(RECOVER_RECIPE.read_text(encoding="utf-8"))

    assert "docs/tasks/recover-a-stopped-sync.md" in words
    named = set(re.findall(r"section \d+(?:, step \d+)?|the box at the top", words))
    assert named == set(named_for), "a place named anew needs its check here"
    for place, (what, held) in named_for.items():
        for each in held:
            assert each in places.get(place, ""), f"{place} no longer holds {what}"


def test_a_plan_that_trips_a_safeguard_stops_at_its_plan_and_is_let_through(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _holding_101(site)
    held = _tree(site.layout.mirror)

    with pytest.raises(SyncStop) as raised:
        site.run()

    words = str(raised.value)
    assert "stops at its plan, which trips 1 safeguard: files to archive: 101" in words
    for searched in SEARCHED:
        assert searched not in words, searched
    # What the safeguard found, then what to read, then the checks of the
    # two settings, and the option that carries the plan out last, with the
    # one case it is right for.
    found, advice = words.split(" Nothing was fetched or moved. ")
    assert "files to archive: 101" in found
    assert advice == (
        f"Read the plan, {site.run_dir() / 'plan.tsv'}, and its report, "
        f"{site.run_dir() / 'report.txt'}, with section 2 of "
        "docs/tasks/recover-a-stopped-sync.md. Check types in config.toml against "
        "the lines under Types: of gex sync status (section 1, step 4 of that "
        "page): a typo there makes the plan archive every file of a type. Check "
        "root in "
        "config.toml: the line Data folder: of gex sync status must show the "
        "folder of the real mirror. If either is wrong, fix it, and do not carry "
        "this plan out. Other ways on: gex sync run --abandon drops the run, and "
        "the next run lists the source again. It is right when the listing may be "
        "wrong (the box at the top of that page). Once types is fixed it is not "
        "needed: the next gex sync run ends this run itself. gex sync run "
        "--plan-only would end the run as planned, and --allow-large-plan would "
        "no longer be taken. Only if every action of the plan is right, give gex "
        f"sync run --allow-large-plan until {_deadline(site, 1)} (24 hours after "
        "the run began): it takes the run up, makes the plan again from the same "
        "listing, and carries it out only if it is this plan (section 3 of that "
        "page)."
    )
    assert site.runs() == [(1, model.PLAN, "")]
    assert len(site.plan()) == len(site.actions()) == 103
    report = _flat(site.report())
    assert f"stopped in phase plan: SyncStop: {_flat(words)}" in report
    # Words that end with a full stop are followed by a sentence in the log.
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert (
        "(section 3 of that page). It is left unfinished, and the next gex sync "
        "run takes it up" in log
    )
    assert ".;" not in log
    assert site.files.requests == []
    assert _tree(site.layout.mirror) == held
    asked = len(site.nzgd.requests)
    written = (site.run_dir() / "plan.tsv").read_bytes()

    site.run(allow_large_plan=True)

    assert site.api_paths(asked) == ["/Investigation/2/Files"]
    assert site.runs() == [(1, model.DONE, "")]
    assert (site.run_dir() / "plan.tsv").read_bytes() == written
    assert site.pending() == []
    assert _tree(site.layout.mirror) == {"2/d.pdf": content(21)}
    assert len(_tree(site.layout.archive_dir(site.run_name()))) == 102
    assert "safeguards let through" in site.kinds(1)
    report = _flat(site.report())
    assert (
        "Safeguards: 1 tripped, let through by --allow-large-plan: files to"
        " archive: 101" in report
    )


# The flag carries out only a plan an earlier call wrote.


def _snapshot(site: Site) -> tuple[object, ...]:
    """Every file of the source's folder but its lock, and every row of the store."""
    files = {
        path: data
        for path, data in _tree(site.layout.root).items()
        if not path.startswith(("state/lock", "state/sync.sqlite"))
    }
    if not site.layout.store.exists():
        return files, None
    with Store(site.layout.store) as store:
        rows = list(store.connection_for_tests.iterdump())
    return files, rows


def _stopped_at_its_plan(site: Site) -> None:
    """A first run of the first listing, its 8 fetches over the limit of 0."""
    _first_listing(site)
    with pytest.raises(SyncStop, match="stops at its plan"):
        site.run()
    assert site.runs() == [(1, model.PLAN, "")]


def _too_late(site: Site) -> None:
    _stopped_at_its_plan(site)
    site.time.now += 25 * 3600


def _looked_at_again(site: Site) -> None:
    _stopped_at_its_plan(site)
    site.run(plan_only=True)
    assert site.runs() == [(1, model.PLANNED, "")]


def _ended_in_doubt(site: Site) -> None:
    site.layout.create()
    with Store(site.layout.store) as store:
        for record_id in range(1, 22):
            prepared.add_known_record(store, record_id)
    with pytest.raises(SyncStop, match="21 known records are missing"):
        site.run()
    assert site.runs()[0][1] == model.STOPPED


def _stopped_in_the_listing(site: Site) -> None:
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, sync_run, "list_all")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.LIST, "")]


@pytest.mark.parametrize(
    ("before", "found"),
    [
        (_too_late, "waits at its plan, but began at"),
        (_looked_at_again, "no run of gex sync run waits"),
        (_ended_in_doubt, "no run of gex sync run waits"),
        (_stopped_in_the_listing, "is at phase list"),
    ],
    ids=["25 hours", "plan only between", "ended in doubt", "at its listing"],
)
def test_the_flag_without_a_plan_written_before_is_refused_and_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: Any, found: str
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    before(site)
    asked = len(site.nzgd.requests), len(site.files.requests)
    then = _snapshot(site)
    monkeypatch.delenv("NZGD_API_KEY")

    with pytest.raises(SyncStop) as raised:
        site.run(allow_large_plan=True)

    words = _flat(str(raised.value))
    assert "--allow-large-plan carries out the plan" in words
    assert found in words
    assert f"gex sync run {site.workspace.root} without it" in words
    assert "Nothing was asked, and no run was changed" in words
    assert (len(site.nzgd.requests), len(site.files.requests)) == asked
    assert _snapshot(site) == then


def test_the_flag_on_an_empty_root_is_refused_and_makes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path)
    _first_listing(site)

    with pytest.raises(SyncStop, match="no run of gex sync run waits"):
        site.run(allow_large_plan=True)

    assert not site.layout.root.exists()
    assert site.nzgd.requests == []


def test_the_flag_is_refused_for_a_plan_kept_under_other_types(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    then = _snapshot(site)
    site.config = RunConfig(
        source="nzgd",
        source_options={**site.config.source_options, "types": ["BH"]},
        parameters={},
        context={},
    )

    with pytest.raises(SyncStop, match="kept the files of the types CPT"):
        site.run(allow_large_plan=True)

    assert _snapshot(site) == then


def test_the_flag_within_24_hours_carries_out_the_plan_written_before(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    written = site.actions(1)
    plan_file = (site.run_dir() / "plan.tsv").read_bytes()
    asked = len(site.nzgd.requests)
    site.time.now += 23 * 3600

    site.run(allow_large_plan=True)

    assert site.runs() == [(1, model.DONE, "")]
    assert all(
        not path.startswith("/Investigation/$count") for path in site.api_paths(asked)
    )
    assert not any(path == "/Investigation" for path in site.api_paths(asked))
    assert site.actions(1) == written
    assert (site.run_dir() / "plan.tsv").read_bytes() == plan_file
    assert site.pending() == []
    assert len(_tree(site.layout.mirror)) == 8


def test_a_plan_made_again_that_is_another_is_written_and_stops_the_flag(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.change(1, 11, content(111))
    site.config = RunConfig(
        source="nzgd",
        source_options={
            **site.config.source_options,
            "sync": {"max_archived_files": 0},
        },
        parameters={},
        context={},
    )
    site.time.now += 3600
    with pytest.raises(SyncStop, match="files to archive: 1"):
        site.run()
    first = site.plan(2)
    assert [(a.kind, a.reason) for a in first] == [
        (model.ARCHIVE, compare.CHANGED_AT_SOURCE),
        (model.FETCH, compare.CHANGED_AT_SOURCE),
    ]
    (site.layout.mirror / "1" / "a.pdf").unlink()
    asked = len(site.files.requests)

    with pytest.raises(SyncStop) as raised:
        site.run(allow_large_plan=True)

    words = _flat(str(raised.value))
    assert "is not the plan written before" in words
    assert f"until {_deadline(site, 2)}" in words
    # The other ways on come last, each a sentence, --abandon with its case.
    assert words.endswith(
        " again. gex sync run --abandon drops the run, and the next run lists the"
        " source again. It is right when the listing may be wrong (the box at the"
        " top of docs/tasks/recover-a-stopped-sync.md). Once types is fixed it is"
        " not needed: the next gex sync run ends this run itself. gex sync run"
        " --plan-only would end the run as planned, and --allow-large-plan would"
        " no longer be taken."
    )
    # The head of the run's report holds the words of the stop: none of
    # those that a recipe has a person look for there.
    for searched in SEARCHED:
        assert searched not in words, searched
    assert site.runs()[-1] == (2, model.PLAN, "")
    again = site.plan(2)
    assert again == site.actions(2) != first
    assert [(a.kind, a.reason) for a in again] == [
        (model.FETCH, compare.HELD_FILE_MISSING)
    ]
    assert site.files.requests[asked:] == []
    assert "is not the plan written before" in _flat(site.report(2))

    site.run(allow_large_plan=True)

    assert site.runs()[-1] == (2, model.DONE, "")
    assert (site.layout.mirror / "1" / "a.pdf").read_bytes() == content(111)


def test_the_flag_needs_the_stores_plan_and_its_file_to_be_the_plan_made_again(
    tmp_path: Path,
) -> None:
    # The store holds a plan its file does not (the file's write failed):
    # the flag takes neither for the plan written before.
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.change(1, 11, content(111))
    site.config = RunConfig(
        source="nzgd",
        source_options={
            **site.config.source_options,
            "sync": {"max_archived_files": 0},
        },
        parameters={},
        context={},
    )
    site.time.now += 3600
    with pytest.raises(SyncStop, match="files to archive: 1"):
        site.run()
    first = site.plan(2)
    held = site.layout.mirror / "1" / "a.pdf"
    kept = held.read_bytes()
    held.unlink()

    def full(path: Path, actions: list[Action]) -> None:
        raise OSError(28, "made up: no space left on the device")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sync_plan, "write_plan", full)
        with pytest.raises(OSError, match="no space left"):
            site.run()
    assert site.plan(2) == first != site.actions(2)
    held.write_bytes(kept)
    asked = len(site.files.requests)

    with pytest.raises(SyncStop, match="is not the plan written before"):
        site.run(allow_large_plan=True)

    assert site.files.requests[asked:] == []
    assert site.plan(2) == site.actions(2) == first

    site.run(allow_large_plan=True)

    assert site.runs()[-1] == (2, model.DONE, "")
    assert held.read_bytes() == content(111)


class _Stepping(FakeTime):
    """A clock that moves on 2 s at every reading of it."""

    def clock(self) -> float:
        now = self.now
        self.now += 2.0
        return now


def test_a_call_given_the_flag_at_the_deadline_reads_the_clock_once(
    tmp_path: Path,
) -> None:
    # One reading 1 s before the deadline, the next 1 s after it: the
    # refusal and the take-up must judge the same moment, or the call lists.
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    site.time = _Stepping(utc_seconds(_started_at(site, 1)) + DAY - 1)
    asked = len(site.nzgd.requests)

    site.run(allow_large_plan=True)

    assert site.runs() == [(1, model.DONE, "")]
    assert all(path.endswith("/Files") for path in site.api_paths(asked))


@pytest.mark.parametrize(
    "edit",
    ["deleted", "not a plan", "a reason edited", "a line cut"],
)
def test_a_plan_file_that_is_not_the_stores_plan_is_not_the_plan_written_before(
    tmp_path: Path, edit: str
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    stored = site.actions(1)
    path = site.run_dir() / "plan.tsv"
    text = path.read_text(encoding="utf-8")
    if edit == "deleted":
        path.unlink()
    elif edit == "not a plan":
        path.write_text("made up\n", encoding="utf-8")
    elif edit == "a reason edited":
        path.write_text(text.replace("\tnew file\n", "\tstill to fetch\n", 1))
    else:
        path.write_text("".join(text.splitlines(keepends=True)[:-1]))

    with pytest.raises(SyncStop, match="is not the plan written before"):
        site.run(allow_large_plan=True)

    assert site.files.requests == []
    assert site.actions(1) == stored
    assert site.plan(1) == stored


def test_a_plan_equal_but_for_a_reason_is_not_the_plan_written_before(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    with Store(site.layout.store) as store:
        store.connection_for_tests.execute(
            "UPDATE action SET reason = 'still to fetch' WHERE run_id = 1 AND seq = 1"
        )
    sync_plan.write_plan(site.run_dir() / "plan.tsv", site.actions(1))
    assert site.actions(1)[0].reason == compare.STILL_TO_FETCH

    with pytest.raises(SyncStop, match="is not the plan written before"):
        site.run(allow_large_plan=True)

    assert site.files.requests == []
    assert site.actions(1)[0].reason == compare.NEW_FILE


def test_the_flag_on_a_run_at_fetch_takes_it_up_as_without_it(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()
    site.time.now += 25 * 3600

    site.run(allow_large_plan=True)

    assert site.runs() == [(1, model.DONE, "")]
    assert common.EVENT_LET_THROUGH not in site.kinds(1)
    assert len(_tree(site.layout.mirror)) == 8


def test_a_missing_record_that_answers_stops_at_the_plan_and_the_flag_keeps_it(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.nzgd.hidden.add(2)
    site.time.now += 3600

    with pytest.raises(SyncStop) as raised:
        site.run()

    words = _flat(str(raised.value))
    assert (
        "known records missing from the listing that answer when asked for"
        " directly: 1 (2)" in words
    )
    assert "the listing may be wrong" in words
    assert site.runs()[-1] == (2, model.PLAN, "")
    with Store(site.layout.store) as store:
        assert store.misses(2) == {2: True}
    answering = [
        words
        for kind, record_id, _, words in site.events(2)
        if kind == common.EVENT_ANSWERS_UNLISTED
    ]
    assert len(answering) == 1
    assert "--allow-large-plan" not in answering[0]

    site.run(allow_large_plan=True)

    assert site.runs()[-1] == (2, model.DONE, "")
    with Store(site.layout.store) as store:
        (known,) = [k for k in store.known_records() if k.record_id == 2]
    assert known.status == model.LISTED
    assert site.known(2, 21).status == model.HELD
    assert (site.layout.mirror / "2" / "d.pdf").exists()
    report = site.report()
    assert "Records that answer but are not listed (1):\n  2\n" in report
    assert "Safeguards: 1 tripped, let through by --allow-large-plan" in _flat(report)


def _refused_events(site: Site, run_id: int) -> list[tuple[int | None, str]]:
    return [
        (record_id, words)
        for kind, record_id, _, words in site.events(run_id)
        if kind == common.EVENT_REFUSED_UNLISTED
    ]


def test_a_missing_record_refused_while_the_key_is_accepted_is_kept_and_stops_no_run(
    tmp_path: Path,
) -> None:
    # A case found by a review: record 2 leaves the listing and answers 403
    # when asked for directly, while the key lists and counts. It is its own
    # kind: kept, named, and no stop.
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.nzgd.hidden.add(2)
    site.nzgd.refused.add(2)
    for run_id in (2, 3):
        site.time.now += 3600
        asked = len(site.nzgd.requests)

        site.run()

        assert site.runs()[-1] == (run_id, model.DONE, "")
        assert site.api_paths(asked)[-2:] == [
            "/Investigation/2",
            "/Investigation/$count",
        ]
        assert site.actions() == []
        (refused,) = _refused_events(site, run_id)
        assert refused[0] == 2
        assert "it is refused (403) while the key is accepted" in refused[1]
        assert common.EVENT_ANSWERS_UNLISTED not in site.kinds(run_id)
        report = site.report()
        assert "Records refused but not listed, the key accepted (1):\n  2\n" in report
        assert "Records that answer but are not listed: none." in report
        assert "Safeguards: none was tripped." in report
        assert site.known(2, 21).status == model.HELD
        assert (site.layout.mirror / "2" / "d.pdf").exists()


def test_a_refused_and_an_answering_record_are_named_apart_and_one_alone_stops(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.nzgd.hidden.update({2, 3})
    site.nzgd.refused.add(2)
    site.time.now += 3600

    with pytest.raises(SyncStop) as raised:
        site.run()

    words = _flat(str(raised.value))
    assert (
        "known records missing from the listing that answer when asked for"
        " directly: 1 (3)" in words
    )
    assert "while the key is accepted" not in words
    assert site.runs()[-1] == (2, model.PLAN, "")
    assert [record_id for record_id, _ in _refused_events(site, 2)] == [2]
    plan = site.plan()

    # Taken up again at its plan: the same plan from the same listing.
    site.run(allow_large_plan=True)

    assert site.runs()[-1] == (2, model.DONE, "")
    assert site.plan() == plan
    report = site.report()
    assert "Records refused but not listed, the key accepted (1):\n  2\n" in report
    assert "Records that answer but are not listed (1):\n  3\n" in report
    assert "Safeguards: 1 tripped, let through by --allow-large-plan" in _flat(report)
    for record_id, number in ((2, 21), (3, 31)):
        assert site.known(record_id, number).status == model.HELD


def test_a_plan_the_engine_refuses_stops_before_any_request_to_the_file_store(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    prepared.put(site.layout.mirror, "_LOOSE/stray.pdf")

    with pytest.raises(apply.ApplyStop, match="_LOOSE"):
        site.run()

    assert site.runs() == [(1, model.PLAN, "")]
    assert site.files.requests == []
    assert not any(path.endswith("/Files") for path in site.api_paths())
    assert "stopped in phase plan: ApplyStop:" in _flat(site.report())


# Taking up.


def test_a_run_at_fetch_is_taken_up_whatever_its_age(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.FETCH, "")]
    site.time.now += 25 * 3600

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    assert site.kinds(1).count(common.EVENT_TAKEN_UP) == 1
    assert len(_tree(site.layout.mirror)) == 8


def test_a_run_at_apply_is_taken_up_with_no_key_and_its_own_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "apply_run")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.APPLY, "")]
    asked = len(site.nzgd.requests), len(site.files.requests)
    monkeypatch.delenv("NZGD_API_KEY")
    site.config = RunConfig(
        source="nzgd",
        source_options={**site.config.source_options, "types": ["BH"]},
        parameters={},
        context={},
    )

    site.run()

    assert (len(site.nzgd.requests), len(site.files.requests)) == asked
    assert site.runs() == [(1, model.DONE, "")]
    assert len(_tree(site.layout.mirror)) == 8
    kinds = site.kinds(1)
    assert take_up.EVENT_TYPES_DIFFER in kinds
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "the configured types are now BH, which the next run keeps" in log


def test_plan_only_on_a_run_at_fetch_is_refused_and_the_run_left_as_it_is(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()
    asked = len(site.nzgd.requests)
    events = site.events(1)

    with pytest.raises(SyncStop, match="--plan-only makes none"):
        site.run(plan_only=True)

    assert len(site.nzgd.requests) == asked
    assert site.runs() == [(1, model.FETCH, "")]
    assert site.events(1) == events


def test_a_plan_only_run_leaves_staging_as_it_was(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.layout.create()
    stray = site.layout.staging / "9" / "left by hand.pdf.part"
    stray.parent.mkdir()
    stray.write_bytes(b"made up")

    site.run(plan_only=True)

    assert site.runs() == [(1, model.PLANNED, "")]
    assert _tree(site.layout.staging) == {"9/left by hand.pdf.part": b"made up"}
    assert site.files.requests == []


# A way on.


def test_staging_emptied_by_hand_before_the_apply_leaves_the_files_to_fetch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "apply_run")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.APPLY, "")]
    for each in list(site.layout.staging.iterdir()):
        shutil.rmtree(each)
    capsys.readouterr()

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    assert _tree(site.layout.mirror) == {}
    assert "not done, for the next run: 8 files not fetched" in capsys.readouterr().out
    assert site.kinds(1).count(apply_run.EVENT_FETCH_LOST) == 8
    site.time.now += 3600

    site.run()

    assert len(_tree(site.layout.mirror)) == 8
    assert site.runs()[-1] == (2, model.DONE, "")


def test_a_held_file_to_archive_removed_by_hand_holds_its_record_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.change(1, 11, content(111))
    site.time.now += 3600
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "look")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs()[-1] == (2, model.FETCH, "")
    (site.layout.mirror / "1" / "a.pdf").unlink()
    capsys.readouterr()

    site.run()

    assert site.runs()[-1] == (2, model.DONE, "")
    line = capsys.readouterr().out
    assert "1 file not fetched, 1 record held back whole" in line
    assert [
        (r, kind)
        for kind, r, _, _ in site.events(2)
        if kind == apply_run.EVENT_RECORD_LEFT
    ] == [(1, apply_run.EVENT_RECORD_LEFT)]
    assert "Not done: 1 file not fetched, 1 record held back whole." in _flat(
        site.report(2)
    )
    site.time.now += 3600

    site.run()

    assert [(a.kind, a.reason) for a in site.actions(3)] == [
        (model.FETCH, compare.HELD_FILE_MISSING)
    ]
    assert (site.layout.mirror / "1" / "a.pdf").read_bytes() == content(111)


def test_abandon_ends_a_run_at_fetch_and_the_next_run_empties_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "look")
        with pytest.raises(_Kill):
            site.run()
    assert len(_tree(site.layout.staging)) == 8
    asked = len(site.nzgd.requests), len(site.files.requests)
    monkeypatch.delenv("NZGD_API_KEY")
    capsys.readouterr()

    site.run(abandon=True)

    assert (len(site.nzgd.requests), len(site.files.requests)) == asked
    assert site.runs() == [(1, model.STOPPED, common.ABANDONED_BY_HAND)]
    assert common.ABANDONED_BY_HAND in site.kinds(1)
    line = capsys.readouterr().out
    assert line.startswith(f"run {site.run_name(1)} abandoned at phase fetch")
    assert "The run is ended" in _flat(site.report(1))
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, sync_run, "list_all")
        with pytest.raises(_Kill):
            site.run()

    assert _tree(site.layout.staging) == {}
    assert site.kinds(2)[0] == common.EVENT_NEW_LISTING


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
def test_an_archive_the_caller_cannot_write_in_stops_the_run_at_fetch_not_at_apply(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()
    site.change(1, 11, content(111))
    site.time.now += 3600
    held = _tree(site.layout.mirror)
    site.layout.archive.chmod(0o550)
    try:
        with pytest.raises(SyncStop, match="archive cannot be written in"):
            site.run()
        # The run stopped before its point of no return: nothing moved, no
        # build is refused, and it can still be abandoned.
        assert [phase for _, phase, _ in site.runs()] == [model.DONE, model.FETCH]
        assert _tree(site.layout.mirror) == held
        site.run(abandon=True)
        assert site.runs()[-1][1:] == (model.STOPPED, common.ABANDONED_BY_HAND)
    finally:
        site.layout.archive.chmod(0o750)
    site.run()
    assert site.runs()[-1][1] == model.DONE
    assert _tree(site.layout.mirror)["1/a.pdf"] == content(111)


def _files_asked(site: Site) -> tuple[int, int]:
    """The requests for files so far: of the file store, and of the API's links."""
    links = [path for path in site.api_paths() if path.endswith("/Files")]
    return len(site.files.requests), len(links)


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
def test_a_staging_the_caller_cannot_write_in_stops_a_run_before_a_file_is_asked_for(
    tmp_path: Path,
) -> None:
    # The folders are looked at before the first file of the plan is
    # fetched, not only once the whole plan is downloaded.
    site = _site(tmp_path)
    _first_listing(site)
    site.layout.create()
    site.layout.staging.chmod(0o550)
    try:
        with pytest.raises(SyncStop, match="staging cannot be written in"):
            site.run()
        assert site.runs() == [(1, model.FETCH, "")]
        assert _files_asked(site) == (0, 0)
    finally:
        site.layout.staging.chmod(0o750)
    site.run()
    assert site.runs()[-1][1] == model.DONE
    assert len(_tree(site.layout.mirror)) == 8


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)
def test_a_run_taken_up_in_its_fetch_looks_at_the_folders_before_it_fetches_on(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.FETCH, "")]
    asked = _files_asked(site)
    site.layout.staging.chmod(0o550)
    try:
        with pytest.raises(SyncStop, match="staging cannot be written in"):
            site.run()
        assert _files_asked(site) == asked
        assert site.runs() == [(1, model.FETCH, "")]
    finally:
        site.layout.staging.chmod(0o750)
    site.run()
    assert site.runs()[-1][1] == model.DONE


def _at_apply(site: Site) -> None:
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "apply_run")
        with pytest.raises(_Kill):
            site.run()


@pytest.mark.parametrize(
    ("before", "flags", "words"),
    [
        (_at_apply, {}, "is at phase apply"),
        (None, {}, "no run is unfinished"),
        (_at_apply, {"plan_only": True}, "--abandon is given alone"),
        (_at_apply, {"allow_large_plan": True}, "--abandon is given alone"),
    ],
    ids=["at apply", "no run", "plan only", "allow large plan"],
)
def test_abandon_is_refused_and_changes_nothing(
    tmp_path: Path, before: Any, flags: dict[str, bool], words: str
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    if before is not None:
        before(site)
    runs = site.runs() if site.layout.store.exists() else None

    with pytest.raises(SyncStop, match=words):
        site.run(abandon=True, **flags)

    assert (site.runs() if site.layout.store.exists() else None) == runs


def test_no_run_to_abandon_in_a_store_that_knows_runs(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    site.run()

    with pytest.raises(SyncStop, match="no run is unfinished"):
        site.run(abandon=True)

    assert site.runs() == [(1, model.DONE, "")]


# Links and the key.


class _Slow:
    """The made-up site, whose clock moves on 301 s after each blob read whole."""

    def __init__(self, inner: Transport, time: FakeTime) -> None:
        self.inner = inner
        self.time = time

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        opened = self.inner.open(method, url, headers, timeout)
        if urlsplit(url).netloc == HOST and method == "GET":
            return self._slow(opened)
        return opened

    @contextlib.contextmanager
    def _slow(self, opened: AbstractContextManager[Response]) -> Generator[Response]:
        with opened as answer:
            yield answer
        self.time.now += 301


def test_nothing_written_holds_a_link_or_the_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key = "made-up-key-for-the-whole-run-0123456789"
    monkeypatch.setenv("NZGD_API_KEY", key)
    caplog.set_level(logging.DEBUG)
    site = _site(tmp_path)
    site.nzgd.key = key
    _first_listing(site)
    site.transport = _Slow(site.transport, site.time)
    # The first GET is cut short (a link past its time follows each read).
    site.files.cut(1, 100)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, apply_run, "apply_run")
        with pytest.raises(_Kill):
            site.run()

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    statuses = Counter(
        (request.method, urlsplit(request.url).path) for request in site.files.requests
    )
    assert sum(statuses.values()) > 8
    assert apply_run.EVENT_RECORD_LEFT not in site.kinds(1)
    assert fetch.EVENT_RENEWED in site.kinds(1)
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert site.layout.store in written
    for path in written:
        data = path.read_bytes()
        for secret in (SIGNATURE, "sig=", key):
            assert secret.encode() not in data, (path, secret)
    for record_ in caplog.records:
        line = record_.getMessage()
        for secret in (SIGNATURE, "sig=", key):
            assert secret not in line, line
    err = capsys.readouterr().err
    for secret in (SIGNATURE, "sig=", key):
        assert secret not in err


class _OnAnotherHost:
    """Links of a host that is not the file store's."""

    def link(self, record_id: int, file_id: str) -> str:
        return f"https://elsewhere.invalid/files/{record_id}/{file_id}?sig=x"


def test_a_link_to_a_host_that_is_not_the_file_store_stops_the_run_for_a_person(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.lists(1, (11, "a.pdf"))
    site.nzgd.blobs = _OnAnotherHost()

    with pytest.raises(SyncStop) as raised:
        site.run()

    words = str(raised.value)
    assert words.startswith("GET elsewhere.invalid: the link's host is not a standard")
    assert "sig=" not in words
    # No request went to that host: the made-up site would fail on one.
    assert site.files.requests == []
    # The run is left unfinished at its phase, with the words in its report.
    assert site.runs() == [(1, model.FETCH, "")]
    assert f"SyncStop: {words}" in _flat(site.report())
    # Status says that a person must act, and does not say that the next run
    # gets past the stop.
    found = status.read_status(site.workspace, site.config, now=site.time.now)
    assert found["needs_a_person"] is True
    assert found["run"]["stopped_by"] == "SyncStop"
    lines = status.status_lines(found)
    why = next(line for line in lines if line.startswith("Why:"))
    assert "not a standard address of Azure Blob Storage" in why
    assert "docs/tasks/adapt-to-an-api-change.md" in why
    assert not any("by itself" in line for line in lines)
    # The next call stops at the same link.
    with pytest.raises(SyncStop, match="not a standard address"):
        site.run()
    assert site.files.requests == []


def test_the_api_key_is_not_needed_for_a_missing_store_with_abandon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path)

    with pytest.raises(SyncStop, match="no run is unfinished"):
        site.run(abandon=True)

    assert not site.layout.store.exists()


def test_no_key_and_no_store_is_refused_before_anything_is_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path)
    _first_listing(site)

    with pytest.raises(MissingSecretError):
        site.run()

    assert not site.layout.store.exists()
    assert site.nzgd.requests == []


# The end of a run, and its report while it carries its plan out.


def _killed_after(patch: pytest.MonkeyPatch, owner: object, name: str) -> None:
    """Make a method or function run, then raise :class:`_Kill`, once."""
    real = getattr(owner, name)

    def then_killed(*args: Any, **kwargs: Any) -> Any:
        patch.setattr(owner, name, real)
        real(*args, **kwargs)
        raise _Kill(f"made up: killed after {name}")

    patch.setattr(owner, name, then_killed)


@pytest.mark.parametrize(
    ("owner", "name", "after"),
    [(Store, "clear_listings", False), (Store, "end_run", True)],
    ids=["at clear_listings", "right after end_run"],
)
def test_a_kill_once_the_run_is_done_leaves_its_report_of_a_run_done(
    tmp_path: Path, owner: object, name: str, after: bool
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        if after:
            _killed_after(patch, owner, name)
        else:
            _stopped_by(patch, owner, name)
        with pytest.raises(_Kill):
            site.run()

    assert site.runs() == [(1, model.DONE, "")]
    report = _flat(site.report())
    assert "ended as done" in report
    assert "The catalog: 6 records" in report
    assert "plan only" not in report


def test_a_full_disk_while_the_report_of_a_run_done_is_written_leaves_it_to_finish(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    real = common.write_report

    def full(folder: Path, text: str) -> None:
        if "ended as done" in _flat(text):
            raise OSError(28, "made up: no space left on the device")
        real(folder, text)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(common, "write_report", full)
        with pytest.raises(OSError, match="no space left"):
            site.run()
    assert site.runs() == [(1, model.CATALOG, "")]
    assert "stopped in phase catalog: OSError" in _flat(site.report())

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    assert "ended as done" in _flat(site.report())


def test_a_failure_to_clear_the_listings_is_logged_and_the_run_ends_well(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _first_listing(site)

    def refusing(store: Store, keep: int) -> int:
        raise StoreError("made up: the listings cannot be cleared")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Store, "clear_listings", refusing)
        site.run()

    assert site.runs() == [(1, model.DONE, "")]
    assert "8 files fetched" in capsys.readouterr().out
    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "the listings of the runs before cannot be cleared" in log


@pytest.mark.parametrize(
    ("owner", "name", "phase"),
    [
        (fetch, "fetch_all", model.FETCH),
        (apply_run, "apply_run", model.APPLY),
        (catalog, "write_catalog", model.CATALOG),
    ],
)
def test_a_run_carrying_out_its_plan_has_a_report_that_says_so(
    tmp_path: Path, owner: object, name: str, phase: str
) -> None:
    # What a crash or a closed terminal leaves: the report as it was when the
    # process died, here read at the moment the phase begins.
    site = _site(tmp_path)
    _first_listing(site)
    seen: list[str] = []

    def looking(*args: Any, **kwargs: Any) -> Any:
        seen.append(_flat(site.report()))
        raise _Kill("made up: killed")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(owner, name, looking)
        with pytest.raises(_Kill):
            site.run()

    (report,) = seen
    assert f"is under way at phase {phase}" in report
    assert "If no gex sync run is running now, the run was cut off" in report
    assert "plan only" not in report
    assert "Nothing in the mirror was changed" not in report


# What no other test pins.


def _at_catalog(site: Site) -> None:
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, catalog, "write_catalog")
        with pytest.raises(_Kill):
            site.run()
    assert site.runs() == [(1, model.CATALOG, "")]


def test_a_run_at_its_catalog_refuses_plan_only_and_abandon_and_needs_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    _at_catalog(site)
    events = site.events(1)

    with pytest.raises(SyncStop, match="--plan-only makes none"):
        site.run(plan_only=True)
    with pytest.raises(SyncStop, match="is at phase catalog"):
        site.run(abandon=True)
    assert site.events(1) == events
    asked = len(site.nzgd.requests), len(site.files.requests)
    monkeypatch.delenv("NZGD_API_KEY")

    site.run()

    assert site.runs() == [(1, model.DONE, "")]
    assert (len(site.nzgd.requests), len(site.files.requests)) == asked


def test_a_stop_of_the_sweep_is_noted_with_its_report(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()
    os.mkfifo(site.layout.staging / "made up pipe")

    with pytest.raises(SyncStop, match="neither a file, a symbolic link nor a folder"):
        site.run()

    assert site.kinds(1)[-1] == common.EVENT_STOPPED
    assert "stopped in phase fetch: SyncStop: staging holds" in _flat(site.report())


def test_a_plan_only_run_that_stops_has_a_report_that_says_so(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, sync_run, "list_all")
        with pytest.raises(_Kill):
            site.run(plan_only=True)

    report = _flat(site.report())
    assert "stopped in phase list: _Kill: made up: killed in list_all" in report
    assert "The run is left unfinished at phase list" in report


def test_abandon_says_so_in_the_runs_log(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, fetch, "fetch_all")
        with pytest.raises(_Kill):
            site.run()

    site.run(abandon=True)

    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert "the run was abandoned by gex sync run --abandon at phase fetch" in log


def test_abandon_while_only_a_baseline_waits_says_its_version_must_end_it(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.layout.create()
    with Store(site.layout.store) as store:
        baseline = store.begin_run(
            model.KIND_BASELINE, "1.2.3", prepared.NOW, types=TYPES
        )

    with pytest.raises(SyncStop) as raised:
        site.run(abandon=True)

    assert str(raised.value) == (
        f"no run of gex sync run is unfinished; the baseline {baseline.name} has not"
        " ended (it is at phase list). "
        + test_run.ADOPTION_LEFT
        + ": with that version, gex sync baseline --abandon ends it, while its"
        " folder has not moved. No run was changed"
    )


def test_a_run_at_its_plan_24_hours_old_is_ended_and_a_new_one_lists_again(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, max_fetched_files=0)
    _stopped_at_its_plan(site)
    asked = len(site.nzgd.requests)
    site.time.now += 25 * 3600

    with pytest.raises(SyncStop, match="stops at its plan"):
        site.run()

    assert site.runs() == [(1, model.STOPPED, "abandoned"), (2, model.PLAN, "")]
    assert "/Investigation" in site.api_paths(asked)
    assert site.kinds(2)[0] == take_up.EVENT_ABANDONED


# A record broken for good stops a run once.


def _eight_to_fetch(site: Site) -> Breaking:
    """Records 1 to 8 listed, each with a.pdf and b.pdf, record 6 c.pdf too, all
    to fetch; the site, that can break them, as the run's transport."""
    for record_id in range(1, 9):
        files = [(record_id * 10 + 1, "a.pdf"), (record_id * 10 + 2, "b.pdf")]
        if record_id == 6:
            files.append((63, "c.pdf"))
        site.lists(record_id, *files)
    breaking = Breaking(site.transport)
    site.transport = breaking
    return breaking


def _records_of(site: Site, kind: str, run_id: int = 1) -> list[int | None]:
    return [record_id for k, record_id, _, _ in site.events(run_id) if k == kind]


def _passed_by(site: Site, run_id: int = 1) -> list[tuple[str, int | None, str | None]]:
    return [
        (kind, record_id, an_id)
        for kind, record_id, an_id, words in site.events(run_id)
        if words.endswith(stops.PASSED_BY)
    ]


@pytest.mark.parametrize("how", ["500", "no answer", "blob 500"])
def test_a_record_broken_for_good_stops_a_run_once(
    tmp_path: Path, how: str, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    if how == "blob 500":
        broken, numbers = 6, [61, 62, 63]
        breaking.blobs.add(6)
    else:
        broken, numbers = 5, [51, 52]
        breaking.links[5] = how

    with pytest.raises(SyncStop):
        site.run()

    assert [phase for _, phase, _ in site.runs()] == [model.FETCH]
    assert _records_of(site, common.EVENT_STOPPED_AT) == [broken]
    capsys.readouterr()

    site.run()

    assert [phase for _, phase, _ in site.runs()] == [model.DONE]
    line = capsys.readouterr().out
    words = f"not done, for the next run: {len(numbers)} files not fetched;"
    assert words in line
    if how == "blob 500":
        assert _passed_by(site) == [(fetch.EVENT_NOT_FETCHED, 6, file_id(62))]
        rest = [
            (kind, an_id)
            for kind, record_id, an_id, words in site.events(1)
            if words == stops.WITH_RECORD
        ]
        assert rest == [(fetch.EVENT_NOT_FETCHED, file_id(63))]
        assert all(an_id != file_id(63) for _, an_id in site.gets())
    else:
        assert _passed_by(site) == [(fetch.EVENT_NO_LINKS, 5, None)]
    for number in numbers:
        assert site.known(broken, number).status == model.TO_FETCH
    for record_id in {1, 2, 3, 4, 5, 6, 7, 8} - {broken}:
        assert (site.layout.mirror / str(record_id) / "a.pdf").is_file()
    report = _flat(site.report())
    assert f"Not fetched ({len(numbers)}):" in report
    assert stops.PASSED_BY in report


@pytest.mark.parametrize("status", ["403", "401"])
def test_a_record_refused_while_the_key_is_accepted_is_not_fetched_in_one_call(
    tmp_path: Path, status: str, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.links[5] = status

    site.run()

    assert [phase for _, phase, _ in site.runs()] == [model.DONE]
    assert breaking.links_asked() == [1, 2, 3, 4, 5, 6, 7, 8]
    assert "not done, for the next run: 2 files not fetched;" in capsys.readouterr().out
    assert _records_of(site, common.EVENT_STOPPED_AT) == []
    assert _passed_by(site) == []
    no_links = [
        (record_id, words)
        for kind, record_id, _, words in site.events(1)
        if kind == fetch.EVENT_NO_LINKS
    ]
    words = (
        f"GET api.nzgd.org.nz/v1/Investigation/5/Files: {status}, the links of"
        " record 5 are refused while the key is accepted (the count answers)"
    )
    assert no_links == [(5, words)]
    for number in (51, 52):
        assert site.known(5, number).status == model.TO_FETCH
    for record_id in (1, 2, 3, 4, 6, 7, 8):
        assert (site.layout.mirror / str(record_id) / "a.pdf").is_file()
    assert words in _flat(site.report())
    for _, _, _, said in site.events(1):
        for secret in (KEY, "?", "sig="):
            assert secret not in said


def test_the_key_refused_for_everything_stops_each_run_call_at_its_first_record(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.links[5] = "500"
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.run()
    breaking.key_refused = True

    for _ in range(3):
        asked = len(breaking.requests)
        with pytest.raises(SyncStop, match="refuses the key"):
            site.run()
        # Record 5, which stopped a call before, is not passed by: the key
        # is refused, a person's to mend.
        assert breaking.requests[asked:] == [
            ("GET", "/v1/Investigation/5/Files"),
            ("GET", "/v1/Investigation/$count"),
        ]

    assert _records_of(site, common.EVENT_STOPPED_AT) == [5]
    assert _passed_by(site) == []
    assert [phase for _, phase, _ in site.runs()] == [model.FETCH]


def test_two_records_broken_for_good_end_a_run_in_three_calls(tmp_path: Path) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.links[3] = "500"
    breaking.links[6] = "no answer"
    outcomes = []

    for _ in range(4):
        try:
            site.run()
        except SyncStop:
            outcomes.append("stopped")
            continue
        outcomes.append("done")
        break

    assert outcomes == ["stopped", "stopped", "done"]
    assert _records_of(site, common.EVENT_STOPPED_AT) == [3, 6]
    assert sorted(_passed_by(site)) == [
        (fetch.EVENT_NO_LINKS, 3, None),
        (fetch.EVENT_NO_LINKS, 3, None),
        (fetch.EVENT_NO_LINKS, 6, None),
    ]
    assert [phase for _, phase, _ in site.runs()] == [model.DONE]


@pytest.mark.parametrize(
    ("how", "words", "per_call"),
    [
        ("429 7200", "429; the API asks this client to wait 7200 s", 1),
        ("429 10", "429; the API has asked this client to slow down 3 times", 3),
        ("unsendable", "the request cannot be sent", 1),
    ],
)
def test_a_stop_not_of_failures_in_a_row_stops_every_run_call_and_passes_none_by(
    tmp_path: Path, how: str, words: str, per_call: int
) -> None:
    # A reviewer's case: the API answers 429 to every request for
    # links (or the request cannot be sent). Each call asks for record 1
    # alone, and stops with the client's own words; no record is passed by,
    # and the run never ends as done with nothing fetched.
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.down = how

    for _ in range(5):
        asked = len(breaking.requests)
        with pytest.raises(SyncStop, match=words):
            site.run()
        assert breaking.links_asked(asked) == [1] * per_call
        site.time.now += 60

    assert _records_of(site, common.EVENT_STOPPED_AT) == []
    assert _passed_by(site) == []
    assert [phase for _, phase, _ in site.runs()] == [model.FETCH]
    assert site.files.requests == []


def test_with_the_whole_site_down_each_run_call_passes_one_more_record_by(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.down = "500"
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.run()
    assert breaking.links_asked() == [1] * 10

    for record_id in (2, 3, 4):
        asked, began = len(breaking.requests), site.time.now
        with pytest.raises(SyncStop, match="failures in a row"):
            site.run()
        # Record 1, still to fetch, is asked ten times and passed by; each
        # record after it that stopped a call before fails at once and is
        # passed by; the next fails at once, and stops the call.
        assert breaking.links_asked(asked) == [1] * 10 + list(range(2, record_id + 1))
        assert site.time.now - began == pytest.approx(810)

    assert _records_of(site, common.EVENT_STOPPED_AT) == [1, 2, 3, 4]
    assert [phase for _, phase, _ in site.runs()] == [model.FETCH]
    assert site.files.requests == []


def test_a_record_that_stopped_a_run_and_then_answers_is_fetched(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.links[5] = "500"
    with pytest.raises(SyncStop):
        site.run()
    del breaking.links[5]
    capsys.readouterr()

    site.run()

    assert _passed_by(site) == []
    assert (site.layout.mirror / "5" / "a.pdf").read_bytes() == content(51)
    assert "not done" not in capsys.readouterr().out
    assert [phase for _, phase, _ in site.runs()] == [model.DONE]


def test_a_new_run_can_be_stopped_once_again_by_the_same_record(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight_to_fetch(site)
    breaking.links[5] = "500"
    with pytest.raises(SyncStop):
        site.run()
    site.run()
    assert [phase for _, phase, _ in site.runs()] == [model.DONE]
    site.time.now += 3600

    with pytest.raises(SyncStop):
        site.run()

    assert _records_of(site, common.EVENT_STOPPED_AT, 2) == [5]
    assert _passed_by(site, 2) == []
    site.run()
    assert _passed_by(site, 2) == [(fetch.EVENT_NO_LINKS, 5, None)]
    assert [phase for _, phase, _ in site.runs()] == [model.DONE, model.DONE]
    assert site.known(5, 51).status == model.TO_FETCH


# A record's fields are changed as the comparison says (found by a review).


def test_a_field_changed_only_as_json_is_written_once_and_planned_no_more(
    tmp_path: Path,
) -> None:
    # A reviewer's case: ProjectId 7 becomes 7.0, equal in Python, other
    # as JSON. The comparison marks it; the run must write it, so that the
    # next comparison plans nothing for it.
    site = _site(tmp_path)
    site.lists(1, (11, "a.pdf"))
    site.lists(2, (21, "b.pdf"))
    site.run()
    site.row(1)["ProjectId"] = 7.0
    site.time.now += 3600

    site.run()

    marks = [
        (action.record_id, action.reason)
        for action in site.actions()
        if action.kind == model.MARK
    ]
    assert marks == [(1, compare.RECORD_FIELDS_CHANGED)]
    with Store(site.layout.store) as store:
        (kind,) = store.connection_for_tests.execute(
            "SELECT typeof(json_extract(fields, '$.ProjectId')) FROM record"
            " WHERE record_id = 1"
        ).fetchone()
    assert kind == "real"
    for _ in range(2):
        site.time.now += 3600
        site.run()
        assert site.actions() == []


# The forms of the real listing (measured on 4 December 2026): 59 file ids
# listed twice or more within a record, every entry live, 56 of them under two
# names or more, 67 with two texts of time (two instants); and times written
# with a Z and 3 to 7 fraction digits, or +12:00 and 0 to 3.

_FORMS = {
    1: [
        (11, "one.pdf", "2024-10-19T04:56:31.1234567Z"),
        (11, "two.pdf", "2024-10-20T04:56:31.7654321Z"),
        (12, "lone.pdf", "2011-06-01T12:00:00.123+12:00"),
    ],
    2: [
        (21, "a.pdf", "2024-10-19T04:56:31.123456Z"),
        (21, "b.pdf", "2024-10-19T04:56:31.12345Z"),
        (21, "c.pdf", "2024-10-19T04:56:31.1234Z"),
        (22, "z.pdf", "2011-06-01T12:00:00.12+12:00"),
    ],
    3: [(31, f"part {k}.pdf", "2011-06-01T12:00:00.1+12:00") for k in range(6)]
    + [(32, "x.pdf", "2011-06-01T12:00:00+12:00")],
    4: [(41, "same.pdf", "2024-10-19T04:56:31.123Z")] * 2,
}
"""Records with their entries: file number, name, LastModifiedOn."""


def _lists_forms(site: Site) -> None:
    """List the records of :data:`_FORMS`, their blobs put."""
    for record_id, entries in _FORMS.items():
        rows = []
        for number, name, time in entries:
            data = content(number)
            rows.append(
                file_entry(
                    file_id(number), name, FileSize=len(data), LastModifiedOn=time
                )
            )
            site.files.put(record_id, file_id(number), data)
        site.nzgd.records.append(record(record_id, "CPT", files=rows))


def test_the_forms_of_the_real_listing_are_fetched_once_and_then_plan_nothing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _lists_forms(site)
    site.run()
    held = _tree(site.layout.mirror)
    assert sorted(held) == [
        "1/lone.pdf",
        "1/one.pdf",
        "2/a.pdf",
        "2/z.pdf",
        "3/part 0.pdf",
        "3/x.pdf",
        "4/same.pdf",
    ]

    for _ in range(2):
        site.time.now += 3600
        site.run()
        assert site.actions() == []
        assert _tree(site.layout.mirror) == held
    assert [phase for _, phase, _ in site.runs()] == [model.DONE] * 3


_OTHER_FORM = {
    "2024-10-19T04:56:31.1234567Z": "2024-10-19T17:56:31.1234567+13:00",
    "2024-10-20T04:56:31.7654321Z": "2024-10-20T16:56:31.765432100+12:00",
    "2011-06-01T12:00:00.123+12:00": "2011-06-01T00:00:00.1230000Z",
    "2024-10-19T04:56:31.123456Z": "2024-10-19T16:56:31.123456+12:00",
    "2024-10-19T04:56:31.12345Z": "2024-10-19T16:56:31.1234500+12:00",
    "2024-10-19T04:56:31.1234Z": "2024-10-19T04:56:31.1234+00:00",
    "2011-06-01T12:00:00.12+12:00": "2011-06-01T00:00:00.120Z",
    "2011-06-01T12:00:00.1+12:00": "2011-06-01T00:00:00.1000000Z",
    "2011-06-01T12:00:00+12:00": "2011-06-01T00:00:00.0000000Z",
    "2024-10-19T04:56:31.123Z": "2024-10-19T16:56:31.123+12:00",
}
"""Each time of :data:`_FORMS`, the same instant written another way."""


def test_times_written_another_way_plan_nothing_and_the_listed_text_is_kept(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _lists_forms(site)
    site.run()
    held = _tree(site.layout.mirror)
    for row in site.nzgd.records:
        for entry in row["Files"]:
            entry["LastModifiedOn"] = _OTHER_FORM[entry["LastModifiedOn"]]
    site.time.now += 3600

    site.run()

    assert site.actions() == []
    assert _tree(site.layout.mirror) == held
    assert _tree(site.layout.archive) == {}
    # The store keeps each held file's time as the listing now writes it.
    with Store(site.layout.store) as store:
        stored = {
            (known.record_id, known.file_id): known.last_modified_on
            for known in store.known_files()
        }
    assert stored == {
        (record_id, file_id(number)): _OTHER_FORM[time]
        for record_id, entries in _FORMS.items()
        for number, _, time in reversed(entries)
    }
    site.time.now += 3600
    site.run()
    assert site.actions() == []


# What a run's report says while it lists and plans (found by a review).


def _report_when(
    patch: pytest.MonkeyPatch, site: Site, module: object, name: str
) -> list[str | None]:
    """Read the first run's report each time a function of a module is called."""
    seen: list[str | None] = []
    real = getattr(module, name)
    path = (
        site.layout.run_dir(model.run_name(utc_text(site.time.now), 1)) / "report.txt"
    )

    def reading(*args: Any, **kwargs: Any) -> Any:
        seen.append(path.read_text(encoding="utf-8") if path.is_file() else None)
        return real(*args, **kwargs)

    patch.setattr(module, name, reading)
    return seen


def test_a_run_writes_its_report_under_way_before_it_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    seen = _report_when(monkeypatch, site, sync_run, "list_all")

    site.run()

    (report,) = seen
    assert report is not None
    flat = _flat(report)
    assert "is under way at phase list" in flat
    assert "If no gex sync run is running now, the run was cut off" in flat
    assert "plan only" not in flat


def test_a_plan_only_run_writes_no_report_before_it_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    seen = _report_when(monkeypatch, site, sync_run, "list_all")

    site.run(plan_only=True)

    assert seen == [None]
    flat = _flat(site.report())
    assert "gex sync run, plan only: run" in flat
    assert "Nothing in the mirror was changed." in flat


def test_the_plan_s_report_of_a_run_that_carries_it_out_is_not_called_plan_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    seen = _report_when(monkeypatch, site, apply, "check_plan")

    site.run()

    report = seen[0]  # at the plan; the look before the apply calls it again
    assert report is not None
    flat = _flat(report)
    assert "plan only" not in flat
    assert "Nothing in the mirror was changed" not in flat
    assert f"gex sync run: run {site.run_name(1)} of nzgd" in flat
    assert "is under way at phase plan: its plan is written" in flat
    assert "The plan (plan.tsv beside this report):" in flat


def test_a_run_taken_up_writes_its_report_under_way_at_the_start_of_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _first_listing(site)
    with pytest.MonkeyPatch.context() as patch:
        _stopped_by(patch, compare, "compare")
        with pytest.raises(_Kill):
            site.run()
    assert "stopped in phase compare" in _flat(site.report())
    seen = _report_when(monkeypatch, site, compare, "compare")

    site.run()

    (report,) = seen
    assert report is not None
    assert "is under way at phase compare" in _flat(report)


def test_a_run_after_a_plan_only_run_lists_again_and_makes_its_own_plan(
    tmp_path: Path,
) -> None:
    """The plan that a person read is not the plan that the next run carries out."""
    site = _site(tmp_path)
    _first_listing(site)
    site.run(plan_only=True)
    read = site.plan()
    # NZGD lists one more record between the two runs.
    site.lists(7, (71, "i.pdf"))

    site.run()

    assert site.runs() == [(1, model.PLANNED, ""), (2, model.DONE, "")]
    assert 7 not in {action.record_id for action in read}
    assert 7 in {action.record_id for action in site.plan()}
    assert (7, file_id(71)) in site.gets()
