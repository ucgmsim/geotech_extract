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
import logging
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
from geotech_extract.sync import apply, check, common, compare, fetch, model
from geotech_extract.sync import run as sync_run
from geotech_extract.sync import verify as sync_verify
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import KnownFile
from geotech_extract.sync.store import Store
from geotech_extract.sync.times import utc_text
from geotech_extract.sync.transport import Response, Transport
from geotech_extract.workspace import Workspace
from tests.sync.fake_api import (
    KEY,
    START,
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
    assert kinds[sync_verify.EVENT_RECORD_CHECKED] == 3
    assert kinds[check.EVENT_SAME] == 2
    assert kinds[check.EVENT_UPLOAD] == 1
    assert kinds[check.EVENT_DIFFERS] == 1
    assert [
        record_id
        for kind, record_id, _, _ in site.events(1)
        if kind == sync_verify.EVENT_RECORD_CHECKED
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
    assert "1 marked to fetch by the next gex sync run, 0 not had;" in line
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
    assert "Held files checked against the file store: 4" in flat
    assert "the same as their blobs: 2" in flat
    assert "uploads as they were, passed by: 1" in flat
    assert "differing, marked to fetch by the next gex sync run: 1" in flat
    assert "not had: 0 (no link 0, no blob 0, our copy missing 0)" in flat
    assert "Events (2):" in report
    assert "and 3 events of kind 'record checked', counted and not listed" in flat
    assert "and 2 events of kind 'the same as its blob', counted and not listed" in flat
    events = report[report.index("Events (2):") :]
    assert f"upload as it was (record 2, file {file_id(21)})" in _flat(events)
    assert f"differs from its blob (record 3, file {file_id(31)})" in _flat(events)
    for kind in ("record checked", "the same as its blob"):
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
    assert site.kinds(1)[sync_verify.EVENT_RECORD_CHECKED] == 3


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
    assert "stopped" in _flat(site.report(1))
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
    tmp_path: Path,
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
    assert site.kinds(1)[sync_verify.EVENT_RECORD_CHECKED] == 4
    assert "2 whose links the API did not give" in _flat(site.report(1))


def test_an_unfinished_verify_is_taken_up_whatever_its_age(tmp_path: Path) -> None:
    site = _site(tmp_path)
    _three_records(site)
    site.verify(records=1)
    asked = len(site.nzgd.requests)
    site.time.now += 30 * DAY

    site.verify()

    assert site.api_paths(asked) == _files(2, 3)
    assert site.runs() == [(1, model.KIND_VERIFY, model.DONE, "")]


def test_a_verify_taken_up_under_other_types_keeps_its_own(tmp_path: Path) -> None:
    site = _site(tmp_path)
    site.holds(1, (11, "a.xls"))
    site.holds(2, (21, "b.xls"), record_type="BH")
    site.holds(3, (31, "c.xls"))
    site.verify(records=1)
    asked = len(site.nzgd.requests)
    site.config = dataclasses.replace(
        site.config,
        source_options={**site.config.source_options, "types": ["BH", "CPT"]},
    )

    site.verify()

    assert site.api_paths(asked) == _files(3)
    taken_up = [
        words for kind, _, _, words in site.events(1) if kind == common.EVENT_TAKEN_UP
    ]
    assert len(taken_up) == 1
    assert "the types CPT, as when it began" in taken_up[0]
    assert "BH, CPT" in taken_up[0]
    site.verify()
    assert site.runs()[-1][1:3] == (model.KIND_VERIFY, model.DONE)
    assert site.api_paths(asked) == _files(3, 2)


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
    assert site.nzgd.requests == []
    assert site.files.requests == []
    assert site.runs() == [(1, kind, phase, "")]
    with hold(site.layout.lock, shared=False, holder="after"):
        pass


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
    assert site.time.sleeps[0] == pytest.approx(300, abs=1)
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
