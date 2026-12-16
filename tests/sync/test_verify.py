"""``gex sync verify``: each held file never checked, checked against its blob.

Every test builds a source's root and a workspace in ``tmp_path``, knows
records and their files in the store as a baseline leaves them (held, never
checked, no ETag), their copies in the mirror, and runs the command against a
made-up API and a made-up file store (``fake_blobs.FakeSite``) on a made-up
clock (``fake_api.FakeTime``). A stop is made by a made-up ``BaseException``
(:class:`_Kill`) that nothing in the command catches, as a killed process
would leave things.
"""

import contextlib
import dataclasses
import json
import logging
import os
import sqlite3
import tracemalloc
from collections import Counter
from collections.abc import Generator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from geotech_extract.config import RunConfig
from geotech_extract.credentials import MissingSecretError
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.sync import (
    apply,
    check,
    common,
    compare,
    fetch,
    model,
    reading,
    status,
    stops,
    verify_report,
)
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import KnownFile
from geotech_extract.sync.store import Store, StoreError
from geotech_extract.sync.transport import Response, Transport
from geotech_extract.times import utc_seconds, utc_text
from geotech_extract.workspace import Workspace
from tests.sync import test_run
from tests.sync.breaking import Breaking
from tests.sync.fake_api import (
    KEY,
    START,
    CutOffTime,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    record,
)
from tests.sync.fake_blobs import HOST, SIGNATURE, FakeBlobs, FakeSite
from tests.sync.prepared import add_known_file, add_known_record

TYPES = ("CPT",)
DAY = 24 * 3600
STAMP = b"%%made-up stamp of NZGD's own writing of its PDFs\n"
"""What NZGD added to a PDF when it wrote it anew: another length."""


class _Kill(BaseException):
    """A made-up stop that nothing in the command catches, as a killed process."""


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def content(number: int, length: int = 2500) -> bytes:
    """Made-up bytes of a file, told apart by their number."""
    return (f"made-up file {number}\n".encode() * length)[:length]


def other(number: int) -> bytes:
    """Made-up bytes of the length of ``content(number)``, and others."""
    return content(number + 1000)


@dataclass
class Site:
    """A workspace whose source's root is in a test's folder; the made-up site."""

    folder: Path
    workspace: Workspace
    config: RunConfig
    layout: SourceLayout
    time: FakeTime
    files: FakeBlobs
    nzgd: FakeNzgd
    transport: Transport

    def verify(
        self, *, records: int | None = None, replace_uploads: bool = False
    ) -> None:
        sync_verify.verify(
            self.workspace,
            self.config,
            records=records,
            replace_uploads=replace_uploads,
            transport=self.transport,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def abandon(
        self, *, records: int | None = None, replace_uploads: bool = False
    ) -> None:
        sync_verify.abandon(
            self.workspace,
            self.config,
            others=records is not None or replace_uploads,
            clock=self.time.clock,
        )

    def run(self) -> None:
        sync_run.run(
            self.workspace,
            self.config,
            plan_only=False,
            allow_large_plan=False,
            transport=self.transport,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def run_abandon(self) -> None:
        sync_run.run(
            self.workspace,
            self.config,
            plan_only=False,
            allow_large_plan=False,
            abandon=True,
            clock=self.time.clock,
        )

    def holds(
        self,
        record_id: int,
        *files: tuple[int, str],
        record_type: str = "CPT",
        status: str = model.LISTED,
    ) -> None:
        """Know a record, and hold its files as a baseline leaves them.

        Each file, by number and name, is held, never checked and without an
        ETag, of its listed size, its copy in the mirror; the API lists the
        record with its files, and the file store serves each copy as its
        blob (with an MD5 but for a PDF).
        """
        with Store(self.layout.store) as store:
            self.hold(store, record_id, files, record_type=record_type, status=status)

    def holds_many(self, record_ids: range) -> None:
        """Know records as :meth:`holds` does, each holding ``a.xls``, in one
        transaction (a transaction of the store waits for the disk)."""
        with Store(self.layout.store) as store:
            store.connection_for_tests.execute("BEGIN")
            for record_id in record_ids:
                self.hold(store, record_id, [(record_id, "a.xls")])
            store.connection_for_tests.execute("COMMIT")

    def hold(
        self,
        store: Store,
        record_id: int,
        files: Sequence[tuple[int, str]],
        *,
        record_type: str = "CPT",
        status: str = model.LISTED,
    ) -> None:
        """Know a record and hold its files, in an open store: see :meth:`holds`."""
        entries = []
        add_known_record(store, record_id, record_type=record_type, status=status)
        for number, name in files:
            data = content(number)
            add_known_file(
                store,
                file_id(number),
                record_id,
                listed_name=name,
                listed_size=len(data),
            )
            store.connection_for_tests.execute(
                "UPDATE file SET bytes = ? WHERE record_id = ? AND file_id = ?",
                (len(data), record_id, file_id(number)),
            )
            path = self.layout.mirror / str(record_id) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            entries.append(file_entry(file_id(number), name, FileSize=len(data)))
            self.serves(record_id, number, data, md5=not name.endswith(".pdf"))
        self.nzgd.records.append(record(record_id, record_type, files=entries))

    def serves(
        self, record_id: int, number: int, data: bytes, *, md5: bool = True
    ) -> None:
        """Make the file store serve a blob for a record's file."""
        self.files.put(record_id, file_id(number), data, md5=md5)

    def known(self, record_id: int, number: int) -> KnownFile:
        with Store(self.layout.store) as store:
            return next(
                known
                for known in store.known_files(record_id)
                if known.file_id == file_id(number)
            )

    def runs(self) -> list[tuple[int, str, str, str]]:
        with Store(self.layout.store) as store:
            return store.connection_for_tests.execute(
                "SELECT run_id, kind, phase, note FROM run ORDER BY run_id"
            ).fetchall()

    def events(self, run_id: int) -> list[tuple[str, int | None, str | None, str]]:
        with Store(self.layout.store) as store:
            return [
                (kind, record_id, an_id, words)
                for _, kind, record_id, an_id, words in store.events(run_id)
            ]

    def kinds(self, run_id: int) -> Counter[str]:
        return Counter(kind for kind, _, _, _ in self.events(run_id))

    def run_dir(self, run_id: int) -> Path:
        with Store(self.layout.store) as store:
            (started_at,) = store.connection_for_tests.execute(
                "SELECT started_at FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self.layout.run_dir(model.run_name(started_at, run_id))

    def report(self, run_id: int) -> str:
        return (self.run_dir(run_id) / "report.txt").read_text(encoding="utf-8")

    def api_paths(self, start: int = 0) -> list[str]:
        return [request.path for request in self.nzgd.requests[start:]]

    def blob_requests(self, start: int = 0) -> list[tuple[str, int, str]]:
        """The file store's requests, from one on: method, record and file id."""
        found = []
        for request in self.files.requests[start:]:
            _, _, record_id, an_id = urlsplit(request.url).path.split("/")
            found.append((request.method, int(record_id), an_id))
        return found


def _site(
    folder: Path,
    *,
    now: float = START,
    types: tuple[str, ...] = TYPES,
    store: bool = True,
) -> Site:
    root = folder / "data"
    root.mkdir(exist_ok=True)
    workspace = Workspace(folder / "ws")
    workspace.create()
    config = RunConfig(
        source="nzgd",
        source_options={"root": str(root), "types": list(types)},
        parameters={},
        context={},
    )
    time = FakeTime(now)
    files = FakeBlobs(time)
    nzgd = FakeNzgd([], blobs=files)
    layout = SourceLayout(root / "nzgd")
    if store:
        layout.create()
        Store(layout.store).close()
    return Site(
        folder, workspace, config, layout, time, files, nzgd, FakeSite(nzgd, files)
    )


def _tree(path: Path) -> dict[str, bytes]:
    """Every file under a folder, by its path relative to it, and its bytes."""
    return {
        each.relative_to(path).as_posix(): each.read_bytes()
        for each in sorted(path.rglob("*"))
        if each.is_file()
    }


def _trees(site: Site) -> tuple[dict[str, bytes], ...]:
    layout = site.layout
    return _tree(layout.mirror), _tree(layout.archive), _tree(layout.staging)


def _flat(text: str) -> str:
    """The text with each run of white space, line breaks included, one space."""
    return " ".join(text.split())


def _three_records(site: Site) -> None:
    """Record 1: two files the same as their blobs (a PDF, which has no MD5).
    Record 2: a PDF of the listed size that NZGD wrote anew: an upload as it
    was. Record 3: a data file whose blob has another MD5."""
    site.holds(1, (11, "a.xls"), (12, "b.pdf"))
    site.holds(2, (21, "c.pdf"))
    site.holds(3, (31, "d.xls"))
    site.serves(2, 21, content(21) + STAMP, md5=False)
    site.serves(3, 31, other(31))


def _files(*records: int) -> list[str]:
    return [f"/Investigation/{record_id}/Files" for record_id in records]


# A pass.


def test_a_pass_asks_once_a_record_and_once_a_file_and_notes_each_verdict(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    before = _trees(site)

    site.verify()

    assert site.api_paths() == _files(1, 2, 3)
    assert site.blob_requests() == [
        ("HEAD", 1, file_id(11)),
        ("HEAD", 1, file_id(12)),
        ("HEAD", 2, file_id(21)),
        ("HEAD", 3, file_id(31)),
    ]
    with Store(site.layout.store) as store:
        # The limiter counts the requests to the API, not those to the file store.
        assert store.request_times(0.0) == [START] * 3
    for record_id, number in [(1, 11), (1, 12)]:
        same = site.known(record_id, number)
        assert same.status == model.HELD
        assert same.checked_at == utc_text(START)
        assert same.etag == site.files.blobs[(record_id, file_id(number))].etag
    upload = site.known(2, 21)
    assert (upload.status, upload.checked_at, upload.etag) == (
        model.HELD,
        utc_text(START),
        None,
    )
    differs = site.known(3, 31)
    assert (differs.status, differs.place, differs.checked_at) == (
        model.TO_FETCH,
        "mirror/3/d.xls",
        None,
    )
    assert (site.layout.mirror / "3" / "d.xls").read_bytes() == content(31)
    assert _trees(site) == before
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    kinds = site.kinds(1)
    assert kinds[verify_report.EVENT_RECORD_CHECKED] == 3
    assert kinds[check.EVENT_SAME] == 2
    assert kinds[check.EVENT_UPLOAD] == 1
    assert kinds[check.EVENT_DIFFERS] == 1
    assert [
        record_id
        for kind, record_id, _, _ in site.events(1)
        if kind == verify_report.EVENT_RECORD_CHECKED
    ] == [1, 2, 3]
    assert ("upload as it was", 2, file_id(21)) in [
        (kind, record_id, an_id) for kind, record_id, an_id, _ in site.events(1)
    ]


def test_a_second_verify_asks_nothing(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify()
    asked, blobs = len(site.nzgd.requests), len(site.files.requests)
    site.time.now += 3600

    site.verify()

    assert site.api_paths(asked) == []
    assert site.blob_requests(blobs) == []
    assert [phase for _, _, phase, _ in site.runs()] == [model.DONE, model.DONE]


def test_one_line_names_the_verify_what_it_found_and_its_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _three_records(site)

    site.verify()

    (line,) = capsys.readouterr().out.splitlines()
    name = site.run_dir(1).name
    assert line.startswith(f"verify {name} ended as done: 3 records checked")
    assert "4 held files: 2 the same, 1 upload passed by," in line
    assert (
        "1 marked to fetch by the next gex sync run; left unchecked: 0 held files"
        " not had, and those of 0 records whose links were not had;"
    ) in line
    assert line.endswith(f"the report is {site.run_dir(1) / 'report.txt'}")


def test_the_report_counts_the_records_checked_and_the_same_and_lists_neither(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _three_records(site)

    site.verify()

    report = site.report(1)
    flat = _flat(report)
    assert f"verify {site.run_dir(1).name} of nzgd" in flat
    assert "ended as done" in flat
    assert "Records checked: 3, each asked for its links" in flat
    assert "0 whose links the API did not give" in flat
    assert "Held files gone through: 4, each checked against its blob" in flat
    assert "the same as their blobs: 2 (counted, not listed)" in flat
    assert "uploads as they were, passed by: 1 (counted, not listed)" in flat
    assert "differing, marked to fetch by the next gex sync run: 1" in flat
    assert "not had: 0 (no link 0, no blob 0, our copy missing 0)" in flat
    assert "Events (1):" in report
    assert "and 3 events of kind 'record checked', counted and not listed" in flat
    assert "and 2 events of kind 'the same as its blob', counted and not listed" in flat
    assert "and 1 event of kind 'upload as it was', counted and not listed" in flat
    events = report[report.index("Events (1):") :]
    assert f"differs from its blob (record 3, file {file_id(31)})" in _flat(events)
    for kind in ("record checked", "the same as its blob", "upload as it was"):
        assert f" {kind} (record" not in events
    assert "The verify's log is run.log beside this report." in flat
    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert f"verify {site.run_dir(1).name} of nzgd" in log


def test_records_2_ends_the_call_after_two_and_the_next_asks_for_the_third_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _three_records(site)

    site.verify(records=2)

    assert site.api_paths() == _files(1, 2)
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"verify {site.run_dir(1).name} is unfinished")
    assert "2 records checked in this call, the last record 2" in line
    head = _flat(site.report(1))
    assert "is unfinished" in head
    assert "goes on after the last record checked" in head
    asked = len(site.nzgd.requests)
    site.time.now += 3600

    site.verify()

    assert site.api_paths(asked) == _files(3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    assert common.EVENT_TAKEN_UP in site.kinds(1)
    assert site.kinds(1)[verify_report.EVENT_RECORD_CHECKED] == 3


def test_records_as_many_as_are_left_ends_the_pass_done(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)

    site.verify(records=3)

    assert site.api_paths() == _files(1, 2, 3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_records_are_read_from_the_store_a_batch_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    for record_id in range(1, 6):
        site.holds(record_id, (record_id * 10, "a.xls"))
    monkeypatch.setattr(sync_verify, "RECORDS_AT_A_TIME", 2)
    limits: list[int] = []
    real = Store.records_to_check

    def watched(store: Store, *args: Any, **kwargs: Any) -> list[int]:
        limits.append(kwargs["limit"])
        return real(store, *args, **kwargs)

    monkeypatch.setattr(Store, "records_to_check", watched)

    site.verify(records=3)

    assert limits == [2, 1, 1]
    assert site.api_paths() == _files(1, 2, 3)
    limits.clear()

    site.verify()

    assert limits == [2, 2]
    assert site.api_paths() == _files(1, 2, 3, 4, 5)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_record_with_nothing_left_to_check_is_not_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"))
    with Store(site.layout.store) as store:
        store.note_check(1, file_id(11), at=utc_text(START - DAY), etag='"0xOLD"')
    real = Store.records_to_check

    def and_record_1(store: Store, *args: Any, **kwargs: Any) -> list[int]:
        found = real(store, *args, **kwargs)
        return sorted({1, *found}) if kwargs["after"] < 1 else found

    monkeypatch.setattr(Store, "records_to_check", and_record_1)

    site.verify()

    assert site.api_paths() == _files(2)
    assert site.known(1, 11).checked_at == utc_text(START - DAY)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_stop_in_the_middle_of_a_record_asks_it_again_but_not_its_files_checked(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), (22, "c.xls"))
    site.holds(3, (31, "d.xls"))
    site.files.fail(3, _Kill("made up: killed at the HEAD of c.xls"))

    with pytest.raises(_Kill):
        site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    assert common.EVENT_STOPPED in site.kinds(1)
    head = _flat(site.report(1))
    assert "stopped: _Kill: made up: killed at the HEAD of c.xls" in head
    assert "goes on after the last record checked, record 1." in head
    checked = site.known(2, 21).checked_at
    assert checked is not None
    asked, blobs = len(site.nzgd.requests), len(site.files.requests)
    site.time.now += 3600

    site.verify()

    assert site.api_paths(asked) == _files(2, 3)
    assert site.blob_requests(blobs) == [
        ("HEAD", 2, file_id(22)),
        ("HEAD", 3, file_id(31)),
    ]
    assert site.known(2, 21).checked_at == checked
    assert site.known(2, 22).checked_at == utc_text(START + 3600)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_replace_uploads_marks_the_upload_passed_by_before(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify()
    asked = len(site.nzgd.requests)
    site.time.now += 3600

    site.verify(replace_uploads=True)

    assert site.api_paths(asked) == _files(2)
    upload = site.known(2, 21)
    assert (upload.status, upload.place) == (model.TO_FETCH, "mirror/2/c.pdf")
    differs = [
        words
        for kind, record_id, _, words in site.events(2)
        if kind == check.EVENT_DIFFERS and record_id == 2
    ]
    assert len(differs) == 1
    assert differs[0].startswith("an upload as it was, to be replaced")
    assert (site.layout.mirror / "2" / "c.pdf").read_bytes() == content(21)
    assert [phase for _, _, phase, _ in site.runs()] == [model.DONE, model.DONE]


def test_records_of_a_type_not_configured_or_not_listed_are_not_asked_for(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), record_type="BH")
    site.holds(3, (31, "c.xls"), status=model.NOT_LISTED)
    site.holds(4, (41, "d.xls"))

    site.verify()

    assert site.api_paths() == _files(1, 4)
    assert site.known(2, 21).checked_at is None
    assert site.known(3, 31).checked_at is None
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_record_whose_links_are_not_had_is_noted_and_the_pass_goes_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.holds(4, (41, "e.xls"))
    site.nzgd.records.pop(1)  # record 2 answers 404
    site.nzgd.answer(3, 200, {"content-type": "application/json"}, b"{}")  # record 3

    site.verify()

    assert site.api_paths() == _files(1, 2, 3, 4)
    no_links = [
        (record_id, words)
        for kind, record_id, _, words in site.events(1)
        if kind == fetch.EVENT_NO_LINKS
    ]
    assert [record_id for record_id, _ in no_links] == [2, 3]
    assert "404" in no_links[0][1]
    assert "not a list" in no_links[1][1]
    assert site.known(2, 21).checked_at is None
    assert site.known(3, 31).status == model.HELD
    assert site.known(3, 31).checked_at is None
    assert site.known(4, 41).checked_at == utc_text(START)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    assert site.kinds(1)[verify_report.EVENT_RECORD_CHECKED] == 4
    assert "2 whose links the API did not give" in _flat(site.report(1))
    (line,) = capsys.readouterr().out.splitlines()
    assert (
        "left unchecked: 0 held files not had, and those of 2 records whose links"
        " were not had;"
    ) in line


def test_an_unfinished_verify_is_taken_up_whatever_its_age(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify(records=1)
    asked = len(site.nzgd.requests)
    site.time.now += 30 * DAY

    site.verify()

    assert site.api_paths(asked) == _files(2, 3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def _typed(site: Site, *types: str) -> None:
    """Configure the site's workspace for other types of record."""
    site.config = dataclasses.replace(
        site.config,
        source_options={**site.config.source_options, "types": list(types)},
    )


def test_a_verify_of_other_types_is_not_taken_up_and_says_the_ways_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), record_type="BH")
    site.holds(3, (31, "c.xls"))
    site.verify(records=1)
    asked, events = len(site.nzgd.requests), site.events(1)
    _typed(site, "BH", "CPT")
    monkeypatch.delenv("NZGD_API_KEY")

    with pytest.raises(SyncStop) as raised:
        site.verify()

    words = str(raised.value)
    name = site.run_dir(1).name
    assert "\n" not in words
    assert f"verify {name}" in words
    assert "checks the records of the types CPT" in words
    assert "1 record checked so far, the last record 1" in words
    assert "The configured types are BH, CPT: it is not taken up" in words
    assert "nothing was asked" in words
    assert "gex sync verify --abandon ends it" in words
    assert "from a workspace of the types CPT" in words
    assert site.api_paths(asked) == []
    assert site.events(1) == events
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]


def test_a_verify_of_its_own_types_in_another_order_is_taken_up(tmp_path: Path) -> None:
    site = _site(tmp_path, types=("CPT", "BH"))
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), record_type="BH")
    site.verify(records=1)
    _typed(site, "BH", "CPT", "BH")

    site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_abandon_ends_the_verify_asking_nothing_and_what_it_marked_stays_marked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.holds(4, (41, "e.xls"))
    site.verify(records=3)
    assert site.known(3, 31).status == model.TO_FETCH
    asked, blobs = len(site.nzgd.requests), len(site.files.requests)
    monkeypatch.delenv("NZGD_API_KEY")
    capsys.readouterr()

    site.abandon()

    name = site.run_dir(1).name
    assert site.runs() == [(1, model.KIND_VERIFY, model.STOPPED, "abandoned by hand")]
    abandoned = [w for k, _, _, w in site.events(1) if k == "abandoned by hand"]
    assert len(abandoned) == 1
    assert "what it marked to fetch stays marked" in abandoned[0]
    assert site.known(3, 31).status == model.TO_FETCH
    assert site.api_paths(asked) == []
    assert site.blob_requests(blobs) == []
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"verify {name} abandoned:")
    assert "3 records checked" in line
    assert "the next gex sync verify begins a new pass" in line
    head = _flat(site.report(1))
    assert "stopped: the verify was abandoned by gex sync verify --abandon" in head
    assert "It is ended: the next gex sync verify begins a new pass" in head
    assert "It is left unfinished" not in head
    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert "abandoned by gex sync verify --abandon" in log
    monkeypatch.setenv("NZGD_API_KEY", KEY)

    site.verify()

    assert [row[1:3] for row in site.runs()] == [
        (model.KIND_VERIFY, model.STOPPED),
        (model.KIND_VERIFY, model.DONE),
    ]
    # The new pass asks for what is still unchecked: record 4 alone.
    assert site.api_paths(asked) == _files(4)


def test_abandon_with_no_verify_unfinished_is_refused_in_one_line(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify()

    with pytest.raises(SyncStop, match="no verify is unfinished") as raised:
        site.abandon()

    assert "\n" not in str(raised.value)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    (tmp_path / "bare").mkdir()
    bare = _site(tmp_path / "bare", store=False)
    with pytest.raises(SyncStop, match="no verify is unfinished"):
        bare.abandon()
    assert not bare.layout.root.exists()


@pytest.mark.parametrize(
    "given",
    [
        {"records": 2},
        {"replace_uploads": True},
        {"records": 1, "replace_uploads": True},
    ],
)
def test_abandon_beside_records_or_replace_uploads_is_refused(
    tmp_path: Path, given: dict[str, Any]
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify(records=1)

    with pytest.raises(SyncStop, match="--abandon is given alone") as raised:
        site.abandon(**given)

    assert "\n" not in str(raised.value)
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]


def test_the_trace_of_a_trial_verify_left_under_other_types(
    tmp_path: Path,
) -> None:
    # A reviewer's case: CPT records 1 to 4 and BH records 5
    # and 6, all held. A trial verify of CPT is given one record; forty days
    # later a workspace of BH gives gex sync verify.
    site = _site(tmp_path)
    for record_id in range(1, 7):
        kind = "CPT" if record_id <= 4 else "BH"
        site.holds(record_id, (record_id * 10, "f.xls"), record_type=kind)
    site.verify(records=1)
    site.time.now += 40 * DAY
    _typed(site, "BH")
    asked = len(site.nzgd.requests)

    with pytest.raises(SyncStop, match="it is not taken up"):
        site.verify(records=1)
    # gex sync run --abandon ends runs only: the verify is left as it is.
    with pytest.raises(SyncStop, match="no run is unfinished"):
        site.run_abandon()
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    assert site.api_paths(asked) == []

    site.abandon()
    site.verify()

    assert [row[1:3] for row in site.runs()] == [
        (model.KIND_VERIFY, model.STOPPED),
        (model.KIND_VERIFY, model.DONE),
    ]
    assert site.api_paths(asked) == _files(5, 6)
    with Store(site.layout.store) as store:
        (types,) = store.connection_for_tests.execute(
            "SELECT types FROM run WHERE run_id = 2"
        ).fetchone()
    assert "BH" in types
    assert "CPT" not in types


def test_the_one_line_of_a_verify_names_its_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path, types=("CPT", "BH"))
    _three_records(site)

    site.verify(records=1)
    site.verify()

    unfinished, done = capsys.readouterr().out.splitlines()
    for line in (unfinished, done):
        assert "; the types of its records: BH, CPT; the report is" in line


def test_a_verify_left_before_its_first_phase_is_taken_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    real = Store.set_phase

    def killing(store: Store, run_id: int, phase: str) -> None:
        monkeypatch.setattr(Store, "set_phase", real)
        raise _Kill(f"made up: killed before phase {phase}")

    monkeypatch.setattr(Store, "set_phase", killing)
    with pytest.raises(_Kill):
        site.verify()
    assert site.runs() == [(1, model.KIND_VERIFY, model.LIST, "")]
    assert site.nzgd.requests == []
    assert common.EVENT_STOPPED in site.kinds(1)
    assert "stopped: _Kill: made up: killed before phase fetch" in _flat(site.report(1))
    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert f"verify {site.run_dir(1).name} stopped in phase list" in log

    site.verify(records=1)

    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    taken_up = [w for k, _, _, w in site.events(1) if k == common.EVENT_TAKEN_UP]
    assert taken_up == ["at phase list, before its first record"]
    site.verify()

    assert site.api_paths() == _files(1, 2, 3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


# What a verify waits for, and what waits for it.


@pytest.mark.parametrize(
    ("kind", "phase"),
    [(model.KIND_RUN, phase) for phase in model.WORKING_PHASES]
    + [(model.KIND_BASELINE, model.LIST), (model.KIND_BASELINE, model.APPLY)],
)
def test_a_verify_is_refused_while_a_run_or_a_baseline_is_unfinished(
    tmp_path: Path, kind: str, phase: str
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    with Store(site.layout.store) as store:
        other_run = store.begin_run(kind, "1.2.3", utc_text(START - 60), types=TYPES)
        if phase != model.LIST:
            store.set_phase(other_run.run_id, phase)

    with pytest.raises(SyncStop) as raised:
        site.verify()

    words = str(raised.value)
    assert f"{other_run.name} has not ended" in words
    assert "a verify waits for it" in words
    assert "nothing was asked" in words
    if kind == model.KIND_BASELINE:
        assert words == (
            f"the baseline {other_run.name} has not ended (it is at phase {phase});"
            " a verify waits for it, since it changes the mirror whose files a"
            " verify checks; nothing was asked. "
            + test_run.ADOPTION_LEFT
            + ": "
            + test_run.ADOPTION_WAYS
        )
    assert site.nzgd.requests == []
    assert site.files.requests == []
    assert site.runs() == [(1, kind, phase, "")]
    with hold(site.layout.lock, shared=False, holder="after"):
        pass


ADOPTED = Path(__file__).with_name("adopted_baseline.sql")
"""The store that an adoption by ``gex sync baseline`` left, as the last version
that had the command made it (the file's head says how), dumped line for line."""
ADOPTED_FILES = Path(__file__).with_name("adopted_baseline.json")
"""The files that adoption left beside its store, by their paths in the source's
folder: its mirror, its archive (with its manifest) and its plan, each with its
text and, for the files it moved, their modification time."""
ADOPTED_IDS = [file_id(0xA0 + number) for number in range(8)]
"""The file ids its listing gave, of ``a.pdf`` to ``h.pdf``."""
ADOPTION_RUN = (
    "SELECT * FROM run WHERE run_id = 1",
    "SELECT * FROM event WHERE run_id = 1 ORDER BY event_id",
    "SELECT * FROM action WHERE run_id = 1 ORDER BY seq",
    "SELECT * FROM listed_record WHERE run_id = 1 ORDER BY record_id",
    "SELECT * FROM listed_file WHERE run_id = 1 ORDER BY record_id, position",
    "SELECT * FROM miss WHERE run_id = 1 ORDER BY record_id",
)
"""Every row of the adoption's run in the store: its run, events, plan,
listing (of records, of files) and misses."""


def _fetched(an_id: str) -> bytes:
    """The made-up bytes of a file the adoption did not hold, as served."""
    return f"made up, fetched: {an_id}".encode()


def _adopted(site: Site) -> None:
    """Lay down the folder and the store the adoption left, and the site.

    The API lists what the adoption's listing gave: records 1 and 2 (CPT) and
    3 (BH, of no type of the sync), 1 with ``a.pdf`` to ``f.pdf``, 2 with
    ``g.pdf``, 3 with ``h.pdf``. The file store serves each file held as it
    is held, and each other as :func:`_fetched`, without an MD5, as NZGD
    serves a PDF.
    """
    site.layout.create()
    files = json.loads(ADOPTED_FILES.read_text(encoding="utf-8"))
    for relative, held in files.items():
        path = site.layout.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(held["text"].encode())
        if "modified_ns" in held:
            os.utime(path, ns=(held["modified_ns"], held["modified_ns"]))
    with contextlib.closing(sqlite3.connect(site.layout.store)) as connection:
        connection.executescript(ADOPTED.read_text(encoding="utf-8"))
        connection.execute("PRAGMA journal_mode = WAL")
    names = {an_id: f"{letter}.pdf" for an_id, letter in zip(ADOPTED_IDS, "abcdefgh")}
    owners = [1, 1, 1, 1, 1, 1, 2, 3]
    for record_id, record_type in ((1, "CPT"), (2, "CPT"), (3, "BH")):
        entries = [
            # The adopted store holds the times as an older made-up API wrote
            # them, without an offset from UTC.
            file_entry(
                an_id,
                names[an_id],
                CreatedOn="2024-11-22T01:02:03.45",
                LastModifiedOn="2025-01-02T03:04:05.6",
            )
            for an_id, owner in zip(ADOPTED_IDS, owners)
            if owner == record_id
        ]
        site.nzgd.records.append(
            record(
                record_id,
                record_type,
                files=entries,
                CreatedOn="2020-01-03T04:05:06.789",
                LastModifiedOn="2021-02-03T04:05:06.789",
            )
        )
    for an_id, owner in zip(ADOPTED_IDS, owners):
        held = site.layout.mirror / str(owner) / names[an_id]
        data = held.read_bytes() if held.exists() else _fetched(an_id)
        site.files.put(owner, an_id, data, md5=False)


def _adoption_rows(site: Site) -> list[list[tuple[Any, ...]]]:
    with Store(site.layout.store) as store:
        return [
            store.connection_for_tests.execute(query).fetchall()
            for query in ADOPTION_RUN
        ]


def test_a_store_whose_baseline_has_ended_is_read_verified_and_run_as_any(
    tmp_path: Path,
) -> None:
    # The store and the folder an adoption left (adopted_baseline.sql), as no
    # version that can be run now could make them: its run of kind baseline
    # ended, with its counts, its six events, its listing, a miss, a plan of
    # 14 moves whose four fetches stay not done; records not listed with no
    # run that saw them; files to fetch with no name or place; held files
    # with a SHA-256 and no origin, never checked; its archive and its plan.
    site = _site(tmp_path, now=START + DAY, store=False)
    _adopted(site)
    d, e, f, g = ADOPTED_IDS[3:7]
    adoption = _adoption_rows(site)
    archive = _tree(site.layout.archive)
    assert [len(rows) for rows in adoption] == [1, 6, 14, 3, 7, 1]

    reading.refuse_half_applied(site.layout)
    site.verify()

    assert site.runs() == [
        (1, model.KIND_BASELINE, model.DONE, ""),
        (2, model.KIND_VERIFY, model.DONE, ""),
    ]
    assert site.kinds(2) == Counter(
        {check.EVENT_SAME: 3, verify_report.EVENT_RECORD_CHECKED: 1}
    )
    for number in (0xA0, 0xA1, 0xA2):
        assert site.known(1, number).checked_at is not None
    site.time.now += 3600

    site.run()

    assert site.runs()[2] == (3, model.KIND_RUN, model.DONE, "")
    with Store(site.layout.store) as store:
        actions = store.actions(3)
    assert [
        (action.kind, action.record_id, action.file_id, action.source, action.target)
        for action in actions
    ] == [
        (model.FETCH, 1, d, None, "mirror/1/d.pdf"),
        (model.FETCH, 1, e, None, "mirror/1/e.pdf"),
        (model.FETCH, 1, f, None, "mirror/1/f.pdf"),
        (model.FETCH, 2, g, None, "mirror/2/g.pdf"),
    ]
    assert {action.reason for action in actions} == {compare.STILL_TO_FETCH}
    assert site.kinds(3)[fetch.EVENT_FETCHED] == 4
    assert _tree(site.layout.mirror) == {
        "1/a.pdf": b"made up",
        "1/b.pdf": b"made up",
        "1/c.pdf": b"the API's copy",
        "1/d.pdf": _fetched(d),
        "1/e.pdf": _fetched(e),
        "1/f.pdf": _fetched(f),
        "2/g.pdf": _fetched(g),
    }
    assert _tree(site.layout.archive) == archive
    site.time.now += 3600

    site.run()

    assert site.runs()[3] == (4, model.KIND_RUN, model.DONE, "")
    with Store(site.layout.store) as store:
        assert store.actions(4) == []
    # Of the adoption's rows only its listing went, as a later run's listing
    # clears that of any run ended.
    assert _adoption_rows(site) == [*adoption[:3], [], [], adoption[5]]
    reading.refuse_half_applied(site.layout)


def test_a_run_begins_while_a_verify_is_unfinished_and_replaces_the_file_marked(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"))
    site.serves(1, 11, other(11))
    site.verify(records=1)
    assert site.known(1, 11).status == model.TO_FETCH
    site.time.now += 3600

    site.run()

    runs = site.runs()
    assert runs[0] == (1, model.KIND_VERIFY, model.FETCH, "")
    assert runs[1][1:3] == (model.KIND_RUN, model.DONE)
    run_name = site.run_dir(2).name
    with Store(site.layout.store) as store:
        actions = store.actions(2)
    assert [
        (action.kind, action.reason, action.file_id, action.source, action.target)
        for action in actions
        if action.file_id is not None
    ] == [
        (
            model.ARCHIVE,
            compare.DIFFERS_FROM_SOURCE,
            file_id(11),
            "mirror/1/a.xls",
            None,
        ),
        (
            model.FETCH,
            compare.DIFFERS_FROM_SOURCE,
            file_id(11),
            None,
            "mirror/1/a.xls",
        ),
    ]
    assert (site.layout.mirror / "1" / "a.xls").read_bytes() == other(11)
    archived = site.layout.archive_dir(run_name) / "1" / "a.xls"
    assert archived.read_bytes() == content(11)
    manifest = (site.layout.archive_dir(run_name) / apply.MANIFEST).read_text(
        encoding="utf-8"
    )
    assert file_id(11) in manifest
    assert site.known(1, 11).status == model.HELD
    assert site.known(2, 21).checked_at is None
    asked = len(site.nzgd.requests)
    site.time.now += 3600

    site.verify()

    assert site.api_paths(asked) == _files(2)
    assert site.runs()[0] == (1, model.KIND_VERIFY, model.DONE, "")


@pytest.mark.parametrize("shared", [True, False], ids=["shared", "exclusively"])
def test_a_verify_is_refused_while_the_lock_is_held(
    tmp_path: Path, shared: bool
) -> None:
    site = _site(tmp_path)
    _three_records(site)

    with (
        hold(site.layout.lock, shared=shared, holder="gex extract somewhere"),
        pytest.raises(LockHeldError, match="gex extract somewhere"),
    ):
        site.verify()

    assert site.nzgd.requests == []
    assert site.runs() == []


def test_the_verify_holds_the_source_exclusively(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    refused = []

    class Watching(FakeSite):
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            try:
                with hold(site.layout.lock, shared=True, holder="a reader"):
                    pass
            except LockHeldError as error:
                refused.append(str(error))
            return super().open(method, url, headers, timeout)

    site.transport = Watching(site.nzgd, site.files)

    site.verify()

    assert len(refused) == len(site.nzgd.requests) + len(site.files.requests) > 0
    assert f"gex sync verify {site.workspace.root}" in refused[0]


# What a verify refuses before it asks anything.


def test_a_verify_without_a_store_is_refused_and_makes_nothing(tmp_path: Path) -> None:
    site = _site(tmp_path, store=False)

    with pytest.raises(SyncStop, match="nothing to verify"):
        site.verify()

    assert not site.layout.root.exists()
    assert site.nzgd.requests == []


def test_a_verify_without_a_key_is_refused_and_begins_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path)
    _three_records(site)

    with pytest.raises(MissingSecretError):
        site.verify()

    assert site.runs() == []
    assert site.nzgd.requests == []


def test_a_run_unfinished_is_said_before_a_key_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NZGD_API_KEY")
    site = _site(tmp_path)
    _three_records(site)
    with Store(site.layout.store) as store:
        store.begin_run(model.KIND_RUN, "1.2.3", utc_text(START - 60), types=TYPES)

    with pytest.raises(SyncStop, match="a verify waits for it"):
        site.verify()

    assert [kind for _, kind, _, _ in site.runs()] == [model.KIND_RUN]


@pytest.mark.parametrize("records", [0, -1])
def test_records_below_1_is_refused_before_anything_is_read(
    tmp_path: Path, records: int
) -> None:
    site = _site(tmp_path)
    _three_records(site)

    with pytest.raises(ValueError, match="at least 1"):
        site.verify(records=records)

    assert site.runs() == []
    assert site.nzgd.requests == []


# The rate limit, and stops.


def test_251_records_give_one_sleep_of_the_limiter(tmp_path: Path) -> None:
    site = _site(tmp_path)
    site.holds_many(range(1, 252))

    site.verify()

    assert len(site.nzgd.requests) == 251
    assert len(site.time.sleeps) == 1
    assert site.time.sleeps[0] == pytest.approx(302, abs=1)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_key_refused_stops_the_verify_and_the_next_goes_on(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.nzgd.key = "another made-up key"

    with pytest.raises(SyncStop, match="refuses the key"):
        site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    stopped = [w for k, _, _, w in site.events(1) if k == common.EVENT_STOPPED]
    assert len(stopped) == 1
    assert "refuses the key" in stopped[0]
    head = _flat(site.report(1))
    assert "stopped" in head
    assert "refuses the key" in head
    assert "It is left unfinished. The next gex sync verify takes it up" in head
    assert "from the first record" in head
    site.nzgd.key = KEY

    site.verify()

    assert site.api_paths()[-3:] == _files(1, 2, 3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


@pytest.mark.parametrize(
    ("owner", "name"),
    [(Store, "end_run"), (common, "write_report")],
    ids=["right after end_run", "right after the report"],
)
def test_a_kill_once_the_pass_is_over_leaves_a_report_of_a_verify_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: object, name: str
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    real = getattr(owner, name)

    def then_killed(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(owner, name, real)
        real(*args, **kwargs)
        raise _Kill(f"made up: killed after {name}")

    monkeypatch.setattr(owner, name, then_killed)
    with pytest.raises(_Kill):
        site.verify()
    if name == "write_report":
        # The report of the pass done was written; the verify had not ended.
        assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
        assert "stopped" in _flat(site.report(1))
        asked = len(site.nzgd.requests)
        site.verify()
        assert site.api_paths(asked) == []
    else:
        assert common.EVENT_STOPPED not in site.kinds(1)

    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    assert "ended as done" in _flat(site.report(1))


# Links and the key. [link]


class _Slow:
    """The made-up site, whose clock moves on 301 s after each HEAD."""

    def __init__(self, inner: Transport, time: FakeTime) -> None:
        self.inner = inner
        self.time = time

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        opened = self.inner.open(method, url, headers, timeout)
        if urlsplit(url).netloc == HOST and method == "HEAD":
            return self._slow(opened)
        return opened

    @contextlib.contextmanager
    def _slow(self, opened: AbstractContextManager[Response]) -> Generator[Response]:
        with opened as answer:
            yield answer
        self.time.now += 301


class _OnAnotherHost:
    """Links of a host that is not the file store's."""

    def link(self, record_id: int, file_id: str) -> str:
        return f"https://elsewhere.invalid/files/{record_id}/{file_id}?sig=x"


def test_a_link_to_a_host_that_is_not_the_file_store_stops_a_verify(  # [link]
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.nzgd.blobs = _OnAnotherHost()

    with pytest.raises(SyncStop, match="not a standard address of Azure") as raised:
        site.verify()

    assert str(raised.value).startswith("HEAD elsewhere.invalid: ")
    assert "sig=" not in str(raised.value)
    assert site.files.requests == []
    ((_, kind, phase, _),) = site.runs()
    assert kind == model.KIND_VERIFY
    assert phase != model.DONE
    # The next call stops at the same link.
    with pytest.raises(SyncStop, match="not a standard address of Azure"):
        site.verify()
    assert site.files.requests == []


def test_nothing_written_holds_a_link_or_the_key(  # [link]
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key = "made-up-key-for-the-whole-verify-0123456789"
    monkeypatch.setenv("NZGD_API_KEY", key)
    caplog.set_level(logging.DEBUG)
    site = _site(tmp_path)
    site.nzgd.key = key
    site.holds(1, (11, "a.xls"), (12, "b.xls"), (13, "c.pdf"))
    site.holds(2, (21, "d.xls"))
    site.holds(3, (31, "e.xls"), (32, "gone.xls"))
    site.holds(4, (41, "f.pdf"))
    site.serves(2, 21, other(21))
    site.files.remove(3, file_id(32))
    site.transport = _Slow(site.transport, site.time)
    # The first HEAD has no answer: the transport's words hold the whole link.
    site.files.fail(1)
    # Record 3's second file is killed at its HEAD.
    site.files.fail(9, _Kill("made up: killed at a HEAD"))

    with pytest.raises(_Kill):
        site.verify()
    site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    kinds = site.kinds(1)
    assert kinds[fetch.EVENT_RENEWED] > 0
    assert kinds[check.EVENT_NO_BLOB] == 1
    assert kinds[check.EVENT_DIFFERS] == 1
    assert kinds[common.EVENT_STOPPED] == 1
    assert any(SIGNATURE in request.url for request in site.files.requests)
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert site.layout.store in written
    assert caplog.records
    for path in written:
        data = path.read_bytes()
        for secret in (SIGNATURE, "sig=", key):
            assert secret.encode() not in data, (path, secret)
    for logged in [*(each.getMessage() for each in caplog.records), caplog.text]:
        for secret in (SIGNATURE, "sig=", key):
            assert secret not in logged, logged
    captured = capsys.readouterr()
    for secret in (SIGNATURE, "sig=", key):
        assert secret not in captured.err
        assert secret not in captured.out


# A record broken for good stops a verify once.


def _eight(site: Site) -> Breaking:
    """Records 1 to 8, each holding a.xls and b.xls, record 6 c.xls too; the
    site, that can break them, as the verify's transport."""
    for record_id in range(1, 9):
        files = [(record_id * 10 + 1, "a.xls"), (record_id * 10 + 2, "b.xls")]
        if record_id == 6:
            files.append((63, "c.xls"))
        site.holds(record_id, *files)
    breaking = Breaking(site.transport)
    site.transport = breaking
    return breaking


def _of_kind(site: Site, run_id: int, kind: str) -> list[int | None]:
    return [record_id for k, record_id, _, _ in site.events(run_id) if k == kind]


def _passed_by(site: Site, run_id: int) -> list[tuple[str, int | None, str | None]]:
    return [
        (kind, record_id, an_id)
        for kind, record_id, an_id, words in site.events(run_id)
        if words.endswith(stops.PASSED_BY)
    ]


@pytest.mark.parametrize("how", ["500", "no answer", "blob 500"])
def test_a_record_broken_for_good_stops_a_verify_once(tmp_path: Path, how: str) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    if how == "blob 500":
        broken = 6
        breaking.blobs.add(6)
    else:
        broken = 5
        breaking.links[5] = how

    with pytest.raises(SyncStop):
        site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == [broken]
    checked = _of_kind(site, 1, verify_report.EVENT_RECORD_CHECKED)
    assert checked == list(range(1, broken))

    site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    if how == "blob 500":
        assert _passed_by(site, 1) == [(check.EVENT_NO_BLOB, 6, file_id(62))]
        rest = [
            (kind, an_id, words)
            for kind, record_id, an_id, words in site.events(1)
            if record_id == 6 and words == stops.WITH_RECORD
        ]
        assert rest == [(check.EVENT_NO_BLOB, file_id(63), stops.WITH_RECORD)]
        assert ("HEAD", 6, file_id(63)) not in site.blob_requests()
        unchecked = [61, 62, 63]
    else:
        assert _passed_by(site, 1) == [(fetch.EVENT_NO_LINKS, 5, None)]
        unchecked = [51, 52]
    assert _of_kind(site, 1, verify_report.EVENT_RECORD_CHECKED) == list(range(1, 9))
    for number in unchecked:
        assert site.known(broken, number).checked_at is None
    for record_id in {1, 2, 3, 4, 5, 6, 7, 8} - {broken}:
        assert site.known(record_id, record_id * 10 + 1).checked_at is not None


@pytest.mark.parametrize("status", ["403", "401"])
def test_a_record_refused_while_the_key_is_accepted_is_passed_in_one_call(
    tmp_path: Path, status: str
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.links[5] = "403" if status == "403" else "401"

    site.verify()

    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    assert breaking.links_asked() == [1, 2, 3, 4, 5, 6, 7, 8]
    assert ("GET", "/v1/Investigation/$count") in breaking.requests
    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == []
    assert _passed_by(site, 1) == []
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
    assert site.known(5, 51).checked_at is None
    for record_id in (1, 2, 3, 4, 6, 7, 8):
        assert site.known(record_id, record_id * 10 + 1).checked_at is not None
    for _, _, _, words in site.events(1):
        for secret in (KEY, "?", "sig="):
            assert secret not in words


def test_the_key_refused_for_everything_stops_each_verify_at_its_first_record(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.key_refused = True

    for _ in range(3):
        asked = len(breaking.requests)
        with pytest.raises(SyncStop, match="refuses the key"):
            site.verify()
        assert breaking.requests[asked:] == [
            ("GET", "/v1/Investigation/1/Files"),
            ("GET", "/v1/Investigation/$count"),
        ]

    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == []
    assert _of_kind(site, 1, verify_report.EVENT_RECORD_CHECKED) == []
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]
    assert "the API refuses the key" in _flat(site.report(1))


def test_two_records_broken_for_good_end_a_verify_in_three_calls(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.links[3] = "500"
    breaking.links[6] = "no answer"
    outcomes = []

    for _ in range(4):
        try:
            site.verify()
        except SyncStop:
            outcomes.append("stopped")
            continue
        outcomes.append("done")
        break

    assert outcomes == ["stopped", "stopped", "done"]
    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == [3, 6]
    assert _passed_by(site, 1) == [
        (fetch.EVENT_NO_LINKS, 3, None),
        (fetch.EVENT_NO_LINKS, 6, None),
    ]
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    assert "2 whose links the API did not give" in _flat(site.report(1))


@pytest.mark.parametrize(
    ("how", "words", "per_call"),
    [
        ("429 7200", "429; the API asks this client to wait 7200 s", 1),
        ("429 10", "429; the API has asked this client to slow down 3 times", 3),
        ("unsendable", "the request cannot be sent", 1),
    ],
)
def test_a_stop_not_of_failures_in_a_row_stops_every_verify_call_and_passes_none_by(
    tmp_path: Path, how: str, words: str, per_call: int
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.down = how

    for _ in range(5):
        asked = len(breaking.requests)
        with pytest.raises(SyncStop, match=words):
            site.verify()
        assert breaking.links_asked(asked) == [1] * per_call
        site.time.now += 60

    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == []
    assert _passed_by(site, 1) == []
    assert _of_kind(site, 1, verify_report.EVENT_RECORD_CHECKED) == []
    assert site.runs() == [(1, model.KIND_VERIFY, model.FETCH, "")]


def test_with_the_whole_site_down_each_call_passes_one_record_by(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.down = "500"
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.verify()
    # Ten requests for record 1, waiting 2, 4, ... 256 and 300 s between.
    assert breaking.links_asked() == [1] * 10

    for record_id in (1, 2, 3):
        asked, began = len(breaking.requests), site.time.now
        with pytest.raises(SyncStop, match="failures in a row"):
            site.verify()
        # The record that stopped the call before is asked ten times and passed
        # by; the next fails at once (the client's eleventh failure in a row).
        assert breaking.links_asked(asked) == [record_id] * 10 + [record_id + 1]
        assert site.time.now - began == pytest.approx(810)
        assert _passed_by(site, 1)[-1] == (fetch.EVENT_NO_LINKS, record_id, None)

    assert _of_kind(site, 1, common.EVENT_STOPPED_AT) == [1, 2, 3, 4]
    assert _of_kind(site, 1, verify_report.EVENT_RECORD_CHECKED) == [1, 2, 3]
    assert site.files.requests == []


def test_a_record_that_stopped_a_call_and_then_answers_is_checked(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.links[5] = "500"
    with pytest.raises(SyncStop):
        site.verify()
    del breaking.links[5]

    site.verify()

    assert _passed_by(site, 1) == []
    assert site.known(5, 51).checked_at is not None
    assert site.known(5, 52).checked_at is not None
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_new_pass_can_be_stopped_once_again_by_the_same_record(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.links[5] = "500"
    with pytest.raises(SyncStop):
        site.verify()
    site.verify()
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]
    asked = len(breaking.requests)

    with pytest.raises(SyncStop):
        site.verify()

    assert breaking.links_asked(asked) == [5] * 10
    assert _of_kind(site, 2, common.EVENT_STOPPED_AT) == [5]
    assert _passed_by(site, 2) == []
    site.verify()
    assert _passed_by(site, 2) == [(fetch.EVENT_NO_LINKS, 5, None)]
    assert [phase for _, _, phase, _ in site.runs()] == [model.DONE, model.DONE]


# What the report and the line count (found by a review).


def _killed_at_event(
    monkeypatch: pytest.MonkeyPatch, kind: str, record_id: int
) -> None:
    """Make the first event of a kind about a record raise _Kill before it is added."""
    real = Store.add_event

    def killing(store: Store, run_id: int, a_kind: str, words: str, **kw: Any) -> None:
        if a_kind == kind and kw.get("record_id") == record_id:
            monkeypatch.setattr(Store, "add_event", real)
            raise _Kill(f"made up: killed at {kind} of record {record_id}")
        real(store, run_id, a_kind, words, **kw)

    monkeypatch.setattr(Store, "add_event", killing)


def test_a_file_not_had_twice_is_counted_once(tmp_path: Path) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), (22, "c.xls"))
    site.holds(3, (31, "d.xls"))
    (site.layout.mirror / "2" / "b.xls").unlink()
    site.files.fail(2, _Kill("made up: killed at the HEAD of c.xls"))
    with pytest.raises(_Kill):
        site.verify()

    site.verify()

    assert site.kinds(1)[check.EVENT_COPY_MISSING] == 2
    flat = _flat(site.report(1))
    assert "Records checked: 3," in flat
    assert "Held files gone through: 4," in flat
    assert "not had: 1 (no link 0, no blob 0, our copy missing 1)" in flat


def test_a_file_given_up_in_an_outage_then_found_the_same_is_counted_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A case found by a review: the file store does not answer ten times in a
    # row. The first file is given up after five (no blob), the second meets
    # the tenth (the stop); the next call finds both the same.
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"), (12, "b.xls"))
    for n in range(1, 11):
        site.files.fail(n)
    with pytest.raises(SyncStop):
        site.verify()
    assert site.kinds(1)[check.EVENT_NO_BLOB] == 1
    capsys.readouterr()

    site.verify()

    assert site.kinds(1)[check.EVENT_SAME] == 2
    flat = _flat(site.report(1))
    assert "Held files gone through: 2," in flat
    assert "the same as their blobs: 2" in flat
    assert "not had: 0 (no link 0, no blob 0, our copy missing 0)" in flat
    (line,) = capsys.readouterr().out.splitlines()
    assert "1 record checked, 2 held files: 2 the same," in line
    assert "left unchecked: 0 held files not had" in line


def test_a_file_checked_then_asked_again_is_counted_by_its_last_event(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"))
    site.verify()
    with Store(site.layout.store) as store:
        # As a pass would note them: a file not had, then found to differ.
        for kind in (check.EVENT_NO_LINK, check.EVENT_DIFFERS):
            store.add_event(
                1,
                kind,
                "made up",
                record_id=1,
                file_id=file_id(11),
                now=utc_text(START),
            )
        counted = verify_report.counts(store, 1)
    assert (counted.same, counted.differs, counted.no_link) == (1, 1, 0)
    assert counted.files == 2


def test_a_record_cut_after_its_files_is_counted_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    _killed_at_event(monkeypatch, verify_report.EVENT_RECORD_CHECKED, 2)
    with pytest.raises(_Kill):
        site.verify()
    asked = len(site.nzgd.requests)

    site.verify()

    # Its files were all gone through: the store gives it no more.
    assert site.api_paths(asked) == _files(3)
    assert "Records checked: 3," in _flat(site.report(1))
    (line,) = capsys.readouterr().out.splitlines()
    assert "ended as done: 3 records checked, 4 held files" in line


def test_a_record_whose_links_were_not_had_twice_is_counted_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.nzgd.records.pop(1)  # record 2 answers 404
    _killed_at_event(monkeypatch, verify_report.EVENT_RECORD_CHECKED, 2)
    with pytest.raises(_Kill):
        site.verify()
    asked = len(site.nzgd.requests)

    site.verify()

    assert site.api_paths(asked) == _files(2, 3)
    assert site.kinds(1)[fetch.EVENT_NO_LINKS] == 2
    flat = _flat(site.report(1))
    assert "Records checked: 3," in flat
    assert "1 whose links the API did not give" in flat


def test_the_report_and_the_line_count_each_kind_of_file_not_had(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"), (12, "b.xls"))
    site.holds(2, (21, "c.xls"), (22, "d.xls"))
    site.holds(3, (31, "e.xls"), (32, "f.xls"))
    (site.layout.mirror / "1" / "a.xls").unlink()  # our copy missing
    site.files.remove(2, file_id(21))  # no blob
    row = next(row for row in site.nzgd.records if row["Id"] == 3)
    row["Files"] = row["Files"][1:]  # the API gives no link for e.xls

    site.verify()

    flat = _flat(site.report(1))
    assert "Held files gone through: 6," in flat
    assert "the same as their blobs: 3" in flat
    assert "not had: 3 (no link 1, no blob 1, our copy missing 1)" in flat
    (line,) = capsys.readouterr().out.splitlines()
    assert "6 held files: 3 the same," in line
    assert "left unchecked: 3 held files not had, and those of 0 records" in line


def test_a_take_up_goes_on_after_the_last_record_checked_not_from_the_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path)
    for record_id in (3, 5, 7):
        site.holds(record_id, (record_id * 10, "a.xls"))
    site.nzgd.records.pop(0)  # record 3 answers 404: its file stays due

    site.verify(records=2)

    (line,) = capsys.readouterr().out.splitlines()
    assert "is unfinished: 2 records checked in this call, the last record 5;" in line
    asked = len(site.nzgd.requests)

    site.verify()

    assert site.api_paths(asked) == _files(7)
    (line,) = capsys.readouterr().out.splitlines()
    assert "ended as done: 3 records checked," in line


def test_the_verify_s_log_has_no_line_a_record_and_names_the_verify_at_a_stop(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.files.fail(4, SyncStop("made up: the file store stops the call"))
    with pytest.raises(SyncStop):
        site.verify()

    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert f": {verify_report.EVENT_RECORD_CHECKED}:" not in log
    assert (
        f"verify {site.run_dir(1).name} stopped in phase fetch, SyncStop: made up:"
        " the file store stops the call; it is left unfinished, and the next gex"
        " sync verify takes it up"
    ) in " ".join(log.split())


def test_a_stop_at_the_take_up_is_noted_with_its_report_and_its_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify(records=1)
    real = Store.add_event

    def full(store: Store, run_id: int, kind: str, words: str, **kw: Any) -> None:
        if kind == common.EVENT_TAKEN_UP:
            raise StoreError("made up: the disk is full")
        real(store, run_id, kind, words, **kw)

    monkeypatch.setattr(Store, "add_event", full)

    with pytest.raises(StoreError, match="the disk is full"):
        site.verify()

    stopped = [w for k, _, _, w in site.events(1) if k == common.EVENT_STOPPED]
    assert stopped == ["in phase fetch, StoreError: made up: the disk is full"]
    assert "stopped: StoreError: made up: the disk is full" in _flat(site.report(1))
    log = (site.run_dir(1) / "run.log").read_text(encoding="utf-8")
    assert "StoreError: made up: the disk is full; it is left unfinished" in log


def test_the_report_of_50000_events_is_read_in_little_memory(tmp_path: Path) -> None:
    site = _site(tmp_path)
    with Store(site.layout.store) as store:
        run = store.begin_run(model.KIND_VERIFY, "1.2.3", utc_text(START), types=TYPES)
        rows = [
            (run.run_id, utc_text(START), kind, record_id, an_id, "made up")
            for record_id in range(1, 16_667)
            for kind, an_id in (
                (verify_report.EVENT_RECORD_CHECKED, None),
                (check.EVENT_SAME, file_id(record_id * 2)),
                (check.EVENT_UPLOAD, file_id(record_id * 2 + 1)),
            )
        ]
        rows += [
            (run.run_id, utc_text(START), check.EVENT_DIFFERS, n, file_id(n), "made up")
            for n in (1, 2)
        ]
        connection = store.connection_for_tests
        connection.execute("BEGIN")
        connection.executemany(
            "INSERT INTO event (run_id, at, kind, record_id, file_id, words)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        connection.execute("COMMIT")
        del rows
        tracemalloc.start()
        try:
            found = verify_report.counts(store, run.run_id)
            counted_peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.reset_peak()
            text = verify_report.verify_report(store, run, stopped=None)
            report_peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    assert (found.records, found.same, found.uploads, found.differs) == (
        16_666,
        16_666,
        16_666,
        2,
    )
    flat = _flat(text)
    assert "Events (2):" in text
    assert "and 16666 events of kind 'record checked', counted and not listed" in flat
    # Read whole, the 50,000 events held some 36 MB (measured in a review).
    assert counted_peak < 100_000, counted_peak
    assert report_peak < 500_000, report_peak


# NZGD asks a verify for a wait of more than an hour: the store holds back
# for an hour only, and no run waits for a verify, so status says when.


def test_status_names_the_end_of_a_long_wait_that_nzgd_asked_of_a_verify(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking = _eight(site)
    breaking.down = "429 7200"
    with pytest.raises(SyncStop, match="to wait 7200 s"):
        site.verify()
    stopped = site.time.now
    assert "to wait 7200 s" in _flat(site.report(1))
    with Store(site.layout.store) as store:
        assert store.not_before() == stopped + 3600

    # The store holds back no longer, but half of NZGD's wait is still to come.
    found = status.read_status(site.workspace, site.config, now=stopped + 3601)

    verify = found["unfinished_verify"]
    assert (verify["stopped_by"], verify["stopped_at"]) == (
        "SyncStop",
        utc_text(stopped),
    )
    assert verify["stop_words"] == (
        "GET api.nzgd.org.nz/v1/Investigation/1/Files: 429; the API asks this"
        " client to wait 7200 s, more than the 3600 s it waits"
    )
    assert (found["state"], found["needs_a_person"]) == ("no_run_yet", False)
    assert found["run"]["stop_words"] is None
    lines = status.status_lines(found)
    (do,) = [line for line in lines if line.startswith("Do: ")]
    assert do == (
        "Do: give gex sync run or gex sync verify only after"
        f" {utc_text(stopped + 7200)}: NZGD asked for a wait of 7200 s when"
        f" verify {verify['name']} stopped ({utc_text(stopped)}), and by itself"
        " the next command holds back for an hour at most."
    )
    assert lines[-1] == "Read: docs/tasks/recover-a-stopped-sync.md"

    # NZGD answers again, and the verify is taken up after the wait, for two
    # records. It is unfinished still, but its last call did not stop: the
    # old stop is shown no longer.
    breaking.down = ""
    site.time.now = stopped + 7201
    site.verify(records=2)

    found = status.read_status(site.workspace, site.config, now=site.time.now)

    after = found["unfinished_verify"]
    assert after["name"] == verify["name"]
    assert (after["stopped_by"], after["stop_words"], after["stopped_at"]) == (
        None,
        None,
        None,
    )
    lines = status.status_lines(found)
    (do,) = [line for line in lines if line.startswith("Do: ")]
    assert do == "Do: nothing is needed; give gex sync run when you want the next sync."
    assert not any(line.startswith("Read:") for line in lines)


# What status no longer tells of a verify's long wait (the README, "What
# status cannot see"). It reads the wait from the verify's last stop alone,
# and the lines leave it out once a run has begun since. The wait that NZGD
# asked for still holds in each case, and the verify's report keeps every
# stop, with its time and the seconds, in its list of events.


def _stopped_by_a_long_wait(site: Site) -> tuple[Breaking, float]:
    """Stop a verify of the eight records by NZGD's request to wait 7200 s;
    give the site, which answers again from then on, and the time of the stop."""
    breaking = _eight(site)
    breaking.down = "429 7200"
    with pytest.raises(SyncStop, match="to wait 7200 s"):
        site.verify()
    breaking.down = ""
    return breaking, site.time.now


def _do_line(found: Mapping[str, Any]) -> str:
    (do,) = [line for line in status.status_lines(found) if line.startswith("Do: ")]
    return do


def test_a_run_given_too_early_and_cut_off_hides_a_verifys_wait_in_the_lines(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking, stopped = _stopped_by_a_long_wait(site)
    asked = len(breaking.requests)
    # A minute later a person gives gex sync run, and cuts it off (Ctrl-C)
    # while it holds back. The run has begun, but it has asked NZGD nothing.
    site.time = CutOffTime(stopped + 60)
    with pytest.raises(KeyboardInterrupt):
        site.run()
    assert site.time.sleeps == [3540.0]
    assert len(breaking.requests) == asked

    # The store holds back no longer, but half of NZGD's wait is still to come.
    found = status.read_status(site.workspace, site.config, now=stopped + 3601)

    assert (found["state"], found["needs_a_person"]) == (
        "next_run_takes_it_up",
        False,
    )
    assert found["run"]["stopped_by"] == "KeyboardInterrupt"
    # The lines tell of the run that has not ended, and name no wait.
    assert _do_line(found) == (
        "Do: give gex sync run when you choose: it goes on with the run by itself."
    )
    assert not any(line.startswith("Read:") for line in status.status_lines(found))
    # The keys still give the verify's stop, for a program that reads them.
    verify = found["unfinished_verify"]
    assert (verify["stopped_by"], verify["stopped_at"]) == (
        "SyncStop",
        utc_text(stopped),
    )
    assert "to wait 7200 s" in verify["stop_words"]


def test_a_verify_given_too_early_and_cut_off_while_it_holds_back_hides_the_wait(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    breaking, stopped = _stopped_by_a_long_wait(site)
    asked = len(breaking.requests)
    site.time = CutOffTime(stopped + 60)
    with pytest.raises(KeyboardInterrupt):
        site.verify()
    assert site.time.sleeps == [3540.0]
    assert len(breaking.requests) == asked

    found = status.read_status(site.workspace, site.config, now=stopped + 3601)

    # The stop of the call cut off is now the verify's last, and has no words.
    verify = found["unfinished_verify"]
    assert (verify["stopped_by"], verify["stop_words"], verify["stopped_at"]) == (
        "KeyboardInterrupt",
        None,
        utc_text(stopped + 60),
    )
    assert _do_line(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    assert not any(line.startswith("Read:") for line in status.status_lines(found))
    # The report still gives the stop that NZGD's wait is counted from.
    report = _flat(site.report(1))
    assert f"{utc_text(stopped)} stopped: in phase fetch, SyncStop:" in report
    assert "the API asks this client to wait 7200 s, more than" in report


def test_a_verify_ended_by_hand_after_a_long_wait_hides_the_wait(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path)
    _, stopped = _stopped_by_a_long_wait(site)
    site.time.now = stopped + 60
    site.abandon()

    found = status.read_status(site.workspace, site.config, now=stopped + 3601)

    # No verify is unfinished now, so status names none, and no wait.
    assert set(found["unfinished_verify"].values()) == {None}
    assert _do_line(found) == (
        "Do: nothing is needed; give gex sync run when you want the next sync."
    )
    report = _flat(site.report(1))
    assert f"{utc_text(stopped)} stopped: in phase fetch, SyncStop:" in report
    assert "the API asks this client to wait 7200 s, more than" in report


# The key nzgd_wait_until of status, for a program, keeps a verify's wait:
# before any run, and after the verify has ended. Only a run of kind run
# that ended as done clears it (tests/sync/test_status.py tests the rest).


def test_a_verifys_wait_before_any_run_is_given_in_the_state_no_run_yet(
    tmp_path: Path,
) -> None:
    # The store is there, but no run of kind run has begun: the state is
    # no_run_yet, and status reads the store all the same.
    site = _site(tmp_path)
    _, stopped = _stopped_by_a_long_wait(site)

    found = status.read_status(site.workspace, site.config, now=stopped + 3601)

    assert [kind for _, kind, _, _ in site.runs()] == [model.KIND_VERIFY]
    assert found["state"] == "no_run_yet"
    assert (found["nzgd_wait_until"], found["nzgd_wait_unknown"]) == (
        utc_text(stopped + 7200),
        False,
    )


def test_a_verify_that_ended_does_not_clear_the_wait(tmp_path: Path) -> None:
    # A run ends as done. An hour later NZGD asks a verify to wait 7200 s.
    site = _site(tmp_path)
    breaking = _eight(site)
    site.run()
    site.time.now += 3600
    breaking.down = "429 7200"
    with pytest.raises(SyncStop, match="to wait 7200 s"):
        site.verify()
    stopped = site.time.now
    # NZGD answers again, and the verify, taken up after the wait, ends as
    # done.
    breaking.down = ""
    site.time.now = stopped + 7201
    site.verify()

    found = status.read_status(site.workspace, site.config, now=site.time.now)

    assert [(kind, phase) for _, kind, phase, _ in site.runs()] == [
        (model.KIND_RUN, model.DONE),
        (model.KIND_VERIFY, model.DONE),
    ]
    assert utc_seconds(found["last_done"]["ended_at"]) < stopped
    # Only a run of kind run that ended as done clears the wait.
    assert (found["nzgd_wait_until"], found["nzgd_wait_unknown"]) == (
        utc_text(stopped + 7200),
        False,
    )
