"""Phase FETCH: staging, the links of a record, downloads, and the held files checked.

Every test builds a source's folder and its store in ``tmp_path``, with a
plan at phase ``FETCH``, and asks a made-up API and a made-up file store
(``fake_blobs.FakeSite``) on a made-up clock (``fake_api.FakeTime``). A stop
is made by ``move_new`` patched to raise :class:`_Kill`, which nothing in
the phase catches, as a killed process would leave things.
"""

import contextlib
import hashlib
import logging
import os
from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from geotech_extract.sync import check, common, fetch, model
from geotech_extract.sync.blobs import Blobs
from geotech_extract.sync.client import NzgdApi, Refused
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.fetch import (
    EVENT_EMPTY,
    EVENT_FETCHED,
    EVENT_NO_LINKS,
    EVENT_NOT_FETCHED,
    EVENT_RENEWED,
    fetch_all,
    staged,
    sweep,
)
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.model import Action, Fetched, KnownFile, Run
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import Response
from geotech_extract.times import utc_text
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    record,
)
from tests.sync.fake_blobs import HOST, SIGNATURE, FakeBlobs, FakeSite, make_blobs
from tests.sync.prepared import (
    add_known_file,
    add_known_record,
    add_listing,
    begin_run,
    listed_file,
    listed_record,
)

API = "api.nzgd.org.nz/v1"
"""The API's host and base path, as the words of its errors name a request."""


class _Kill(BaseException):
    """A stop that nothing in the phase catches, as a killed process."""


def content(number: int, length: int = 3000) -> bytes:
    """Made-up bytes of a blob, told apart by their number."""
    return (f"made-up blob {number}\n".encode() * length)[:length]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Watched:
    """The made-up site, noting the status of each answer of the file store.

    ``slow`` names files whose download moves the made-up clock on, by a
    number of seconds, once its body has been read.
    """

    def __init__(self, site: FakeSite, time: FakeTime) -> None:
        self.site = site
        self.time = time
        self.answers: list[tuple[str, str, int]] = []
        self.slow: dict[str, float] = {}

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        opened = self.site.open(method, url, headers, timeout)
        if urlsplit(url).netloc != HOST:
            return opened
        return self._watch(method, urlsplit(url).path.rsplit("/", 1)[1], opened)

    @contextlib.contextmanager
    def _watch(
        self, method: str, file: str, opened: AbstractContextManager[Response]
    ) -> Generator[Response]:
        with opened as answer:
            self.answers.append((method, file, answer.status))
            yield answer
        if method == "GET" and answer.status == 200 and file in self.slow:
            self.time.now += self.slow.pop(file)


class Site:
    """A source's folder, its store and a run, before a plan at FETCH; the made-up site."""

    def __init__(self, root: Path) -> None:
        self.layout = SourceLayout(root)
        self.layout.create()
        self.store = Store(self.layout.store)
        self.time = FakeTime()
        self.files = FakeBlobs(self.time)
        self.nzgd = FakeNzgd([], blobs=self.files)
        self.watched = Watched(FakeSite(self.nzgd, self.files), self.time)
        self.api = NzgdApi(
            self.watched,
            KEY,
            Limiter(self.store, clock=self.time.clock, sleep=self.time.sleep),
            sleep=self.time.sleep,
        )
        self.blobs: Blobs = make_blobs(self.watched, self.time)
        self.run_id = begin_run(self.store)
        self.entries: dict[int, list[dict[str, Any]]] = {}
        self.listed: dict[int, list[model.ListedFile]] = {}
        self.known: set[int] = set()
        self.plan: list[Action] = []

    def now(self) -> str:
        return utc_text(self.time.now)

    def _list(
        self,
        record_id: int,
        number: int,
        name: str,
        size: int,
        *,
        link: bool,
    ) -> str:
        fid = file_id(number)
        entries = self.entries.setdefault(record_id, [])
        if link:
            entries.append(file_entry(fid, name, FileSize=size))
        self.listed.setdefault(record_id, []).append(listed_file(fid, name, size=size))
        return fid

    def to_fetch(
        self,
        record_id: int,
        number: int,
        name: str,
        data: bytes | None = None,
        *,
        md5: bool = True,
        listed_size: int | None = None,
        link: bool = True,
        blob: bool = True,
    ) -> str:
        """List a file, put its blob, and plan its FETCH."""
        data = content(number) if data is None else data
        size = len(data) if listed_size is None else listed_size
        fid = self._list(record_id, number, name, size, link=link)
        if blob:
            self.files.put(record_id, fid, data, md5=md5)
        self.plan.append(
            Action(
                model.FETCH,
                record_id,
                fid,
                None,
                f"mirror/{record_id}/{name}",
                "new file",
            )
        )
        return fid

    def held(
        self,
        record_id: int,
        number: int,
        name: str,
        *,
        served: bytes | None = None,
        md5: bool = True,
        checked: bool = False,
        link: bool = True,
    ) -> str:
        """List a file and know it held, our copy in the mirror; its blob ``served``."""
        ours = content(number)
        fid = self._list(record_id, number, name, len(ours), link=link)
        self.files.put(record_id, fid, ours if served is None else served, md5=md5)
        if record_id not in self.known:
            add_known_record(self.store, record_id)
            self.known.add(record_id)
        add_known_file(
            self.store, fid, record_id, listed_name=name, listed_size=len(ours)
        )
        self.store.connection_for_tests.execute(
            "UPDATE file SET bytes = ?, checked_at = ? WHERE file_id = ?",
            (len(ours), "2026-01-01T00:00:00Z" if checked else None, fid),
        )
        path = self.layout.mirror / str(record_id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(ours)
        return fid

    def begin(self) -> Run:
        """Serve the records, store the listing and the plan, and go to FETCH."""
        self.nzgd.records[:] = [
            record(record_id, files=entries)
            for record_id, entries in sorted(self.entries.items())
        ]
        add_listing(
            self.store,
            self.run_id,
            *(
                listed_record(record_id, *files)
                for record_id, files in sorted(self.listed.items())
            ),
        )
        self.store.set_actions(self.run_id, sorted(self.plan, key=model.action_key))
        self.store.set_phase(self.run_id, model.FETCH)
        run = self.store.unfinished_run(model.KIND_RUN)
        assert run is not None and run.phase == model.FETCH
        return run

    def fetch(self, run: Run) -> int:
        return fetch_all(self.api, self.blobs, self.store, run, self.layout, self.now)

    def seq(self, fid: str) -> int:
        (seq,) = [
            seq
            for seq, action in self.store.pending_actions(self.run_id)
            if action.file_id == fid and action.kind == model.FETCH
        ]
        return seq

    def stage(self, record_id: int, name: str, fid: str, data: bytes) -> Path:
        """Put a file in staging by hand, noted as fetched."""
        path = self.layout.staging / str(record_id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.note(record_id, fid, len(data), sha256(data))
        return path

    def note(
        self, record_id: int, fid: str, length: int, digest: str = "0" * 64
    ) -> None:
        """Note a file as fetched, of a length."""
        self.store.note_fetched(
            self.run_id,
            record_id,
            fid,
            Fetched(length, digest, '"0xBYHAND"', True, self.now()),
        )

    def asked(self) -> list[str]:
        """The API's requests, by path."""
        return [request.path for request in self.nzgd.requests]

    def events(self) -> list[tuple[str, int | None, str | None, str]]:
        return [
            (kind, record_id, fid, words)
            for _, kind, record_id, fid, words in self.store.events(self.run_id)
        ]

    def staging(self) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        for folder, _, names in os.walk(self.layout.staging):
            for name in names:
                path = Path(folder) / name
                found[path.relative_to(self.layout.staging).as_posix()] = (
                    path.read_bytes()
                )
        return found

    def row(self, fid: str) -> KnownFile:
        (row,) = [row for row in self.store.known_files() if row.file_id == fid]
        return row


@pytest.fixture
def site(tmp_path: Path) -> Generator[Site]:
    made = Site(tmp_path / "nzgd")
    yield made
    made.store.close()


def fetched(
    site: Site, record_id: int, fid: str, data: bytes, *, md5: bool = True
) -> Fetched:
    """The note of a file fetched whole at the made-up clock's time now."""
    return Fetched(
        len(data),
        sha256(data),
        site.files.blobs[(record_id, fid)].etag,
        md5,
        site.now(),
    )


# Each file to fetch, whole into staging.


def test_each_file_to_fetch_is_put_whole_into_staging_and_noted(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.pdf", md5=False)
    c = site.to_fetch(5, 3, "c.xls")
    run = site.begin()
    plan = site.store.actions(run.run_id)

    assert site.fetch(run) == 3

    assert site.staging() == {
        "3/a.xls": content(1),
        "3/b.pdf": content(2),
        "5/c.xls": content(3),
    }
    assert site.store.fetched(run.run_id) == {
        (3, a): fetched(site, 3, a, content(1)),
        (3, b): fetched(site, 3, b, content(2), md5=False),
        (5, c): fetched(site, 5, c, content(3)),
    }
    assert site.events() == [
        (EVENT_FETCHED, 3, a, "3000 bytes"),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
        (EVENT_FETCHED, 5, c, "3000 bytes"),
    ]
    assert site.asked() == ["/Investigation/3/Files", "/Investigation/5/Files"]
    assert site.watched.answers == [("GET", a, 200), ("GET", b, 200), ("GET", c, 200)]
    assert list(site.layout.mirror.iterdir()) == []
    # It changes no phase and no plan; nothing is marked done.
    assert site.store.actions(run.run_id) == plan
    assert len(site.store.pending_actions(run.run_id)) == 3
    assert site.store.unfinished_run(model.KIND_RUN) == run


def test_a_second_call_asks_nothing_and_fetches_nothing(site: Site) -> None:
    site.to_fetch(3, 1, "a.xls")
    site.to_fetch(3, 2, "b.xls")
    site.to_fetch(5, 3, "c.xls")
    run = site.begin()
    assert site.fetch(run) == 3
    asked, answers = list(site.nzgd.requests), list(site.watched.answers)
    notes, events, files = (
        site.store.fetched(run.run_id),
        site.store.events(run.run_id),
        site.staging(),
    )
    site.time.now += 3600

    assert site.fetch(run) == 0

    assert site.nzgd.requests == asked
    assert site.watched.answers == answers
    assert site.store.fetched(run.run_id) == notes
    assert site.store.events(run.run_id) == events
    assert site.staging() == files


def test_a_record_half_staged_asks_once_and_fetches_the_rest(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    run = site.begin()
    site.stage(3, "a.xls", a, content(1))
    note = site.store.fetched(run.run_id)[(3, a)]

    assert site.fetch(run) == 1

    assert site.asked() == ["/Investigation/3/Files"]
    assert site.watched.answers == [("GET", b, 200)]
    assert site.store.fetched(run.run_id) == {
        (3, a): note,
        (3, b): fetched(site, 3, b, content(2)),
    }
    assert site.staging() == {"3/a.xls": content(1), "3/b.xls": content(2)}


def _spy_forget(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[int, int, str]]:
    forgotten: list[tuple[int, int, str]] = []
    real = site.store.forget_fetched

    def forget(run_id: int, record_id: int, fid: str) -> None:
        forgotten.append((run_id, record_id, fid))
        real(run_id, record_id, fid)

    monkeypatch.setattr(site.store, "forget_fetched", forget)
    return forgotten


@pytest.mark.parametrize("left", ["nothing", "another length, swept"])
def test_a_note_without_its_staged_copy_is_forgotten_and_fetched_again(
    site: Site, monkeypatch: pytest.MonkeyPatch, left: str
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    path = site.stage(3, "a.xls", a, content(1))
    if left == "nothing":
        path.unlink()
    else:
        path.write_bytes(content(1)[:-1])
        assert sweep(site.store, run, site.layout) == 1
    forgotten = _spy_forget(site, monkeypatch)
    site.time.now += 60

    assert site.fetch(run) == 1

    assert forgotten == [(run.run_id, 3, a)]
    assert site.store.fetched(run.run_id) == {(3, a): fetched(site, 3, a, content(1))}
    assert site.staging() == {"3/a.xls": content(1)}


def test_a_place_in_staging_taken_is_not_fetched_over(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    run = site.begin()
    path = site.stage(3, "a.xls", a, content(1))
    path.write_bytes(b"not the bytes noted")
    forgotten = _spy_forget(site, monkeypatch)

    assert site.fetch(run) == 1

    assert forgotten == [(run.run_id, 3, a)]
    assert site.store.fetched(run.run_id) == {(3, b): fetched(site, 3, b, content(2))}
    assert site.staging() == {"3/a.xls": b"not the bytes noted", "3/b.xls": content(2)}
    assert site.watched.answers == [("GET", b, 200)]
    assert site.events() == [
        (
            EVENT_NOT_FETCHED,
            3,
            a,
            "its place in staging is taken; the next call's sweep clears it",
        ),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
    ]


# Links that run out, and links not had.


def test_a_link_past_its_time_in_the_middle_of_a_record_is_asked_for_again(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    c = site.to_fetch(3, 3, "c.xls")
    run = site.begin()
    site.watched.slow[a] = 301.0

    assert site.fetch(run) == 3

    assert site.asked() == ["/Investigation/3/Files"] * 2
    # No blob is fetched twice; the renewed answer serves the record's other files.
    assert site.watched.answers == [
        ("GET", a, 200),
        ("GET", b, 403),
        ("GET", b, 200),
        ("GET", c, 200),
    ]
    assert site.events() == [
        (EVENT_FETCHED, 3, a, "3000 bytes"),
        (EVENT_RENEWED, 3, b, "asked again after a refused link"),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
        (EVENT_FETCHED, 3, c, "3000 bytes"),
    ]
    # The download of a took 301 s: each note is of the time it ended.
    notes = site.store.fetched(run.run_id)
    assert {note.at for note in notes.values()} == {utc_text(START + 301)}
    assert site.staging() == {
        "3/a.xls": content(1),
        "3/b.xls": content(2),
        "3/c.xls": content(3),
    }


@pytest.mark.parametrize("answer", ["404", "not a list"])
def test_links_not_had_when_asked_again_leave_the_file_not_fetched(
    site: Site, answer: str
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    run = site.begin()
    site.watched.slow[a] = 301.0
    if answer == "404":
        site.nzgd.answer(2, 404, {"content-type": "application/json"}, b"{}")
        why = f"GET {API}/Investigation/3/Files: 404"
    else:
        site.nzgd.answer(2, 200, {"content-type": "application/json"}, b"{}")
        why = (
            f"GET {API}/Investigation/3/Files: 200, but the files of record 3 are"
            " not a list"
        )

    assert site.fetch(run) == 1

    assert site.events() == [
        (EVENT_FETCHED, 3, a, "3000 bytes"),
        (EVENT_RENEWED, 3, b, f"asked again after a refused link, and not had: {why}"),
        (
            EVENT_NOT_FETCHED,
            3,
            b,
            f"GET {HOST}: 403 (and no new link), record 3, file {b}",
        ),
    ]
    assert set(site.store.fetched(run.run_id)) == {(3, a)}
    assert site.staging() == {"3/a.xls": content(1)}


def test_a_file_without_a_link_is_not_fetched_and_the_others_are(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls", link=False)
    b = site.to_fetch(3, 2, "b.xls")
    run = site.begin()

    assert site.fetch(run) == 1

    assert site.watched.answers == [("GET", b, 200)]
    assert site.events() == [
        (EVENT_NOT_FETCHED, 3, a, "no link"),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
    ]
    assert set(site.store.fetched(run.run_id)) == {(3, b)}


def test_a_file_that_fails_leaves_the_others_fetched(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls", blob=False)
    b = site.to_fetch(3, 2, "b.xls")
    c = site.to_fetch(5, 3, "c.xls")
    d = site.to_fetch(5, 4, "d.xls")
    run = site.begin()
    for n in range(3, 8):  # every answer for c broken off: five failures
        site.files.cut(n, 100)

    assert site.fetch(run) == 2

    assert site.events() == [
        (
            EVENT_NOT_FETCHED,
            3,
            a,
            f"GET {HOST}: 404 (no such blob), record 3, file {a}",
        ),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
        (
            EVENT_NOT_FETCHED,
            5,
            c,
            f"GET {HOST}: no good answer in five tries, record 5, file {c}",
        ),
        (EVENT_FETCHED, 5, d, "3000 bytes"),
    ]
    assert set(site.store.fetched(run.run_id)) == {(3, b), (5, d)}
    # What the failure left waits for the next call's sweep.
    assert set(site.staging()) == {"3/b.xls", "5/c.xls.part", "5/d.xls"}
    assert sweep(site.store, run, site.layout) == 1
    assert set(site.staging()) == {"3/b.xls", "5/d.xls"}


def test_a_record_whose_links_are_not_had_leaves_the_others_fetched(
    site: Site,
) -> None:
    site.to_fetch(3, 1, "a.xls")
    site.to_fetch(5, 2, "b.xls")
    c = site.to_fetch(8, 3, "c.xls")
    run = site.begin()
    site.nzgd.answer(1, 200, {"content-type": "application/json"}, b'{"files": []}')
    del site.nzgd.records[1]  # record 5 answers 404

    assert site.fetch(run) == 1

    assert site.events() == [
        (
            EVENT_NO_LINKS,
            3,
            None,
            (
                f"GET {API}/Investigation/3/Files: 200, but the files of record 3"
                " are not a list"
            ),
        ),
        (EVENT_NO_LINKS, 5, None, f"GET {API}/Investigation/5/Files: 404"),
        (EVENT_FETCHED, 8, c, "3000 bytes"),
    ]
    assert set(site.store.fetched(run.run_id)) == {(8, c)}
    assert len(site.store.pending_actions(run.run_id)) == 3
    assert site.staging() == {"8/c.xls": content(3)}


def test_an_empty_blob_is_an_empty_file_and_an_event_if_listed_above_zero(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls", b"", listed_size=1234)
    b = site.to_fetch(3, 2, "b.pdf", b"", md5=False)
    run = site.begin()

    assert site.fetch(run) == 2

    assert site.staging() == {"3/a.xls": b"", "3/b.pdf": b""}
    assert site.events() == [
        (EVENT_FETCHED, 3, a, "0 bytes"),
        (EVENT_EMPTY, 3, a, "listed as 1234 bytes; its blob is empty"),
        (EVENT_FETCHED, 3, b, "0 bytes"),
    ]
    assert site.store.fetched(run.run_id)[(3, b)].bytes == 0
    # Empty, and staged: a second call asks nothing.
    asked = list(site.nzgd.requests)
    assert site.fetch(run) == 0
    assert site.nzgd.requests == asked


def test_an_empty_blobs_listed_size_is_its_first_entrys_and_none_is_no_size(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls", b"")
    site.listed[3][-1] = listed_file(a, "a.xls", size=None)
    b = site.to_fetch(3, 2, "b.xls", b"")  # listed 0, then 99
    site.listed[3].append(listed_file(b, "b again.xls", size=99))
    c = site.to_fetch(3, 3, "c.xls", b"", listed_size=77)  # listed 77, then 0
    site.listed[3].append(listed_file(c, "c again.xls", size=0))
    run = site.begin()

    assert site.fetch(run) == 3

    assert site.events() == [
        (EVENT_FETCHED, 3, a, "0 bytes"),
        (EVENT_FETCHED, 3, b, "0 bytes"),
        (EVENT_FETCHED, 3, c, "0 bytes"),
        (EVENT_EMPTY, 3, c, "listed as 77 bytes; its blob is empty"),
    ]


def test_an_empty_blobs_listed_size_is_its_first_live_entrys(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls", b"", listed_size=55)
    site.listed[3].insert(0, listed_file(a, "gone.xls", size=0, is_deleted=True))
    run = site.begin()

    assert site.fetch(run) == 1

    assert site.events() == [
        (EVENT_FETCHED, 3, a, "0 bytes"),
        (EVENT_EMPTY, 3, a, "listed as 55 bytes; its blob is empty"),
    ]


# The held files of a record whose links were asked for.


def test_each_held_file_never_checked_is_checked_with_the_same_answer(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    same = site.held(3, 2, "same.xls")
    upload = site.held(3, 3, "upload.pdf", served=content(3) + b"stamp", md5=False)
    checked = site.held(3, 4, "checked.xls", served=b"differs", checked=True)
    renamed = site.held(3, 5, "old.xls", served=b"differs")
    site.plan.append(
        Action(
            model.RENAME, 3, renamed, "mirror/3/old.xls", "mirror/3/new.xls", "renamed"
        )
    )
    linkless = site.held(3, 6, "linkless.xls", link=False)
    # Files of the record not held, that no action names: not checked.
    others = [file_id(7), file_id(8)]
    for fid, status in zip(others, (model.NOT_HELD, model.ARCHIVED), strict=True):
        add_known_file(site.store, fid, 3, listed_name=f"{status}.xls", status=status)
        site.files.put(3, fid, b"served")
        site.entries[3].append(file_entry(fid, f"{status}.xls"))
    run = site.begin()
    rows = {fid: site.row(fid) for fid in (checked, renamed, linkless, *others)}

    assert site.fetch(run) == 1

    assert site.asked() == ["/Investigation/3/Files"]
    assert site.watched.answers == [
        ("GET", a, 200),
        ("HEAD", same, 200),
        ("HEAD", upload, 200),
    ]
    assert site.events() == [
        (EVENT_FETCHED, 3, a, "3000 bytes"),
        (check.EVENT_SAME, 3, same, "3000 bytes, and its MD5"),
        (
            check.EVENT_UPLOAD,
            3,
            upload,
            "ours 3000 bytes, the listed size; its blob 3005 bytes",
        ),
        (check.EVENT_NO_LINK, 3, linkless, "the API gave no link to its blob"),
    ]
    now = site.now()
    assert (site.row(same).checked_at, site.row(same).etag) == (
        now,
        site.files.blobs[(3, same)].etag,
    )
    assert (site.row(upload).checked_at, site.row(upload).etag) == (now, None)
    assert {fid: site.row(fid) for fid in rows} == rows


def test_a_held_file_that_differs_is_marked_the_plan_as_it_was_nothing_staged(
    site: Site,
) -> None:
    site.to_fetch(3, 1, "a.xls")
    differs = site.held(3, 2, "b.xls", served=b"what the file store serves now")
    run = site.begin()
    plan = site.store.actions(run.run_id)
    pending = site.store.pending_actions(run.run_id)

    assert site.fetch(run) == 1

    assert site.row(differs).status == model.TO_FETCH
    assert site.row(differs).place == "mirror/3/b.xls"
    assert (site.layout.mirror / "3" / "b.xls").read_bytes() == content(2)
    assert site.store.actions(run.run_id) == plan
    assert site.store.pending_actions(run.run_id) == pending
    assert site.staging() == {"3/a.xls": content(1)}
    assert site.events()[-1] == (
        check.EVENT_DIFFERS,
        3,
        differs,
        "ours 3000 bytes, its blob 30 bytes",
    )


def test_a_record_with_every_fetch_staged_is_not_asked_and_its_held_files_wait(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    waiting = site.held(3, 2, "b.xls")
    run = site.begin()
    site.stage(3, "a.xls", a, content(1))

    assert site.fetch(run) == 0

    assert site.nzgd.requests == []
    assert site.watched.answers == []
    assert site.row(waiting).checked_at is None
    assert site.events() == []


def test_held_files_of_records_without_a_fetch_are_not_checked(site: Site) -> None:
    site.to_fetch(3, 1, "a.xls")
    alone = site.held(5, 2, "b.xls")
    run = site.begin()

    assert site.fetch(run) == 1

    assert site.asked() == ["/Investigation/3/Files"]
    assert site.row(alone).checked_at is None


# A stop, and a call after it.


def test_a_stop_after_the_note_and_before_the_rename_costs_one_more_download(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    run = site.begin()

    def killed(source: Path, target: Path) -> None:
        raise _Kill

    with monkeypatch.context() as patched:
        patched.setattr(fetch, "move_new", killed)
        with pytest.raises(_Kill):
            site.fetch(run)

    assert site.store.fetched(run.run_id) == {(3, a): fetched(site, 3, a, content(1))}
    assert site.staging() == {"3/a.xls.part": content(1)}
    assert [kind for kind, *_ in site.events()] == []  # the event follows the rename

    assert sweep(site.store, run, site.layout) == 1
    assert not (site.layout.staging / "3").exists()
    forgotten = _spy_forget(site, monkeypatch)
    site.time.now += 60

    assert site.fetch(run) == 2

    assert forgotten == [(run.run_id, 3, a)]
    assert site.store.fetched(run.run_id) == {
        (3, a): fetched(site, 3, a, content(1)),
        (3, b): fetched(site, 3, b, content(2)),
    }
    assert site.watched.answers == [("GET", a, 200)] * 2 + [("GET", b, 200)]
    assert site.staging() == {"3/a.xls": content(1), "3/b.xls": content(2)}
    assert site.events() == [
        (EVENT_FETCHED, 3, a, "3000 bytes"),
        (EVENT_FETCHED, 3, b, "3000 bytes"),
    ]


def test_a_key_refused_stops_the_phase(site: Site) -> None:
    site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    site.nzgd.key = "another made-up key"

    with pytest.raises(Refused):
        site.fetch(run)

    assert site.store.fetched(run.run_id) == {}
    assert site.store.unfinished_run(model.KIND_RUN) == run


def test_ten_failures_in_a_row_of_the_file_store_stop_the_phase(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    b = site.to_fetch(3, 2, "b.xls")
    site.to_fetch(3, 3, "c.xls")
    run = site.begin()
    for n in range(1, 11):
        site.files.fail(n)

    with pytest.raises(SyncStop, match="10 failures in a row") as raised:
        site.fetch(run)

    assert site.events() == [
        (
            EVENT_NOT_FETCHED,
            3,
            a,
            f"GET {HOST}: no good answer in five tries, record 3, file {a}",
        ),
        # The stop is noted at its record, which stops the run once.
        (common.EVENT_STOPPED_AT, 3, None, str(raised.value)),
    ]
    assert site.store.fetched(run.run_id) == {}
    # Five tries of a, five of b, and c never asked for.
    assert [
        request.url.split("?")[0].rsplit("/", 1)[1] for request in site.files.requests
    ] == [a] * 5 + [b] * 5
    assert site.store.unfinished_run(model.KIND_RUN) == run


# The staged copies.


def test_staged_gives_each_pending_fetch_noted_whose_copy_is_there(
    site: Site, tmp_path: Path
) -> None:
    good = site.to_fetch(3, 1, "good.xls")
    short = site.to_fetch(3, 2, "short.xls")
    long = site.to_fetch(3, 9, "long.xls")
    linked = site.to_fetch(3, 3, "linked.xls")
    absent = site.to_fetch(3, 4, "absent.xls")
    site.to_fetch(3, 5, "unnoted.xls")
    folder = site.to_fetch(3, 6, "folder.xls")
    through = site.to_fetch(5, 7, "through.xls")
    done = site.to_fetch(8, 8, "done.xls")
    run = site.begin()
    path = site.stage(3, "good.xls", good, content(1))
    site.stage(3, "short.xls", short, content(2)).write_bytes(content(2)[:-1])
    site.stage(3, "long.xls", long, content(9)).write_bytes(content(9) + b"x")
    # A link and a folder, each noted of its own length: not regular files.
    target = site.stage(3, "linked.xls", linked, content(3))
    target.rename(tmp_path / "elsewhere.xls")
    target.symlink_to(tmp_path / "elsewhere.xls")
    site.note(3, linked, os.lstat(target).st_size)
    site.stage(3, "absent.xls", absent, content(4)).unlink()
    (site.layout.staging / "3" / "unnoted.xls").write_bytes(content(5))
    site.stage(3, "folder.xls", folder, content(6)).unlink()
    (site.layout.staging / "3" / "folder.xls").mkdir()
    site.note(3, folder, os.lstat(site.layout.staging / "3" / "folder.xls").st_size)
    outside = site.stage(5, "through.xls", through, content(7)).parent
    outside.rename(tmp_path / "outside")
    outside.symlink_to(tmp_path / "outside")
    site.stage(8, "done.xls", done, content(8))
    site.store.mark_actions_done(run.run_id, [site.seq(done)], site.now())

    assert staged(site.store, run, site.layout) == {site.seq(good): path}


def test_staged_without_a_staging_folder_gives_nothing(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    site.stage(3, "a.xls", a, content(1))
    (site.layout.staging / "3" / "a.xls").unlink()
    (site.layout.staging / "3").rmdir()
    site.layout.staging.rmdir()

    assert staged(site.store, run, site.layout) == {}
    assert sweep(site.store, run, site.layout) == 0
    # A fetch makes staging again.
    assert site.fetch(run) == 1
    assert site.staging() == {"3/a.xls": content(1)}


# The sweep of staging.


def test_a_sweep_of_a_run_that_noted_nothing_removes_everything(
    site: Site, tmp_path: Path
) -> None:
    site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    staging = site.layout.staging
    for relative in ("3/a.xls", "3/a.xls.part", "x/y/z.txt", "loose.txt"):
        (staging / relative).parent.mkdir(parents=True, exist_ok=True)
        (staging / relative).write_bytes(b"left")
    (staging / "x" / "empty").mkdir()
    (tmp_path / "target.txt").write_bytes(b"kept")
    (staging / "x" / "link.txt").symlink_to(tmp_path / "target.txt")
    (staging / "x" / "dangling").symlink_to(tmp_path / "nothing")

    assert sweep(site.store, run, site.layout) == 6

    assert staging.is_dir()
    assert list(staging.iterdir()) == []
    assert (tmp_path / "target.txt").read_bytes() == b"kept"


def test_a_sweep_keeps_the_staged_copies_and_their_folders(site: Site) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    site.to_fetch(5, 2, "b.xls")
    run = site.begin()
    path = site.stage(3, "a.xls", a, content(1))
    (path.parent / "a.xls.part").write_bytes(b"part")
    (site.layout.staging / "5").mkdir()
    (site.layout.staging / "5" / "b.xls.part").write_bytes(b"part")

    assert sweep(site.store, run, site.layout) == 2

    assert site.staging() == {"3/a.xls": content(1)}
    assert not (site.layout.staging / "5").exists()
    assert staged(site.store, run, site.layout) == {site.seq(a): path}


def test_a_link_named_x_part_is_removed_and_its_target_left(
    site: Site, tmp_path: Path
) -> None:
    site.to_fetch(3, 1, "x")
    run = site.begin()
    (tmp_path / "target").write_bytes(b"kept")
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder" / "inside.txt").write_bytes(b"kept too")
    (site.layout.staging / "3").mkdir()
    (site.layout.staging / "3" / "x.part").symlink_to(tmp_path / "target")
    (site.layout.staging / "4").symlink_to(tmp_path / "folder")

    assert sweep(site.store, run, site.layout) == 2

    assert list(site.layout.staging.iterdir()) == []
    assert (tmp_path / "target").read_bytes() == b"kept"
    assert (tmp_path / "folder" / "inside.txt").read_bytes() == b"kept too"


def test_what_is_neither_file_link_nor_folder_stops_the_sweep(site: Site) -> None:
    site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    (site.layout.staging / "3").mkdir()
    (site.layout.staging / "3" / "a.xls.part").write_bytes(b"part")
    os.mkfifo(site.layout.staging / "3" / "pipe")

    with pytest.raises(SyncStop, match="staging/3/pipe"):
        sweep(site.store, run, site.layout)

    assert (site.layout.staging / "3" / "a.xls.part").read_bytes() == b"part"


def test_a_staging_that_is_not_a_folder_stops_the_sweep(
    site: Site, tmp_path: Path
) -> None:
    site.to_fetch(3, 1, "a.xls")
    run = site.begin()
    site.layout.staging.rmdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "kept.txt").write_bytes(b"kept")
    site.layout.staging.symlink_to(tmp_path / "elsewhere")

    words = (
        "staging is not a folder but a symbolic link or a file: nothing is fetched"
        " into it, nor swept from it, until a person mends it"
    )
    with pytest.raises(SyncStop) as stopped:
        sweep(site.store, run, site.layout)
    assert str(stopped.value) == words
    with pytest.raises(SyncStop) as stopped:
        site.fetch(run)
    assert str(stopped.value) == words

    assert (tmp_path / "elsewhere" / "kept.txt").read_bytes() == b"kept"
    assert site.nzgd.requests == []
    assert site.watched.answers == []


def mirror_files(layout: SourceLayout) -> dict[str, bytes]:
    return {
        path.relative_to(layout.mirror).as_posix(): path.read_bytes()
        for path in sorted(layout.mirror.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize("kind", ["link to the mirror's folder", "file"])
def test_a_record_folder_of_staging_that_is_not_a_folder_stops_the_fetch(
    site: Site, kind: str
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    site.held(3, 2, "b.xls")
    run = site.begin()
    record_folder = site.layout.staging / "3"
    if kind == "file":
        record_folder.write_bytes(b"left by hand")
    else:
        record_folder.symlink_to(site.layout.mirror / "3")
    before = mirror_files(site.layout)

    # No sweep before the call.
    with pytest.raises(SyncStop) as stopped:
        site.fetch(run)

    assert str(stopped.value) == (
        "staging/3 is not a folder but a symbolic link or a file: nothing is"
        " fetched into it; the sweep at the start of the next call removes it"
    )
    assert mirror_files(site.layout) == before
    assert [answer for answer in site.watched.answers if answer[1] == a] == []
    assert site.store.fetched(run.run_id) == {}
    # As the words say: the sweep removes it (a link not followed), and the
    # next call fetches.
    assert sweep(site.store, run, site.layout) == 1
    assert mirror_files(site.layout) == before
    assert site.fetch(run) == 1
    assert site.staging() == {"3/a.xls": content(1)}
    assert mirror_files(site.layout) == before


# [link] Nothing written or logged holds a link.


def test_nothing_written_or_logged_holds_a_link(  # [link]
    site: Site,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    a = site.to_fetch(3, 1, "a.xls")
    site.to_fetch(3, 2, "b.xls")
    site.to_fetch(3, 3, "c.pdf", md5=False)
    site.to_fetch(3, 4, "gone.xls", blob=False)
    site.held(3, 5, "same.xls")
    site.held(3, 6, "differs.xls", served=b"another")
    site.held(3, 7, "upload.pdf", served=content(7) + b"stamp", md5=False)
    site.to_fetch(5, 8, "d.xls")
    site.to_fetch(8, 9, "e.xls")
    site.to_fetch(9, 10, "f.xls")
    gone = site.held(9, 11, "gone.pdf")
    run = site.begin()
    site.files.remove(9, gone)
    site.watched.slow[a] = 301.0
    site.nzgd.answer(3, 200, {"content-type": "application/json"}, b"{}")  # record 5
    del site.nzgd.records[2]  # record 8 answers 404
    site.files.fail(2)  # the transport's words hold the whole link
    killed: list[Path] = []

    def kill_at_f(source: Path, target: Path) -> None:
        if target.name == "f.xls" and not killed:
            killed.append(target)
            raise _Kill
        os.link(source, target)
        os.unlink(source)

    with monkeypatch.context() as patched:
        patched.setattr(fetch, "move_new", kill_at_f)
        with pytest.raises(_Kill):
            site.fetch(run)
    sweep(site.store, run, site.layout)
    site.fetch(run)
    site.fetch(run)

    kinds = {kind for kind, *_ in site.events()}
    assert kinds >= {
        EVENT_FETCHED,
        EVENT_NOT_FETCHED,
        EVENT_NO_LINKS,
        EVENT_RENEWED,
        check.EVENT_SAME,
        check.EVENT_DIFFERS,
        check.EVENT_UPLOAD,
        check.EVENT_NO_BLOB,
    }
    assert any(SIGNATURE in request.url for request in site.files.requests)
    assert caplog.records
    for text in [*(rec.getMessage() for rec in caplog.records), caplog.text]:
        assert "sig=" not in text
        assert SIGNATURE not in text
    for path in tmp_path.rglob("*"):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            assert b"sig=" not in data, path
            assert SIGNATURE.encode() not in data, path
    site.store.close()
    for path in tmp_path.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert b"sig=" not in path.read_bytes(), path
    site.store = Store(site.layout.store)


# A link on the API's own host (the security review's M1).


class _OnTheApiHost:
    """Links of the made-up file store, but those of one record on the API's host."""

    def __init__(self, files: FakeBlobs, record_id: int) -> None:
        self.files = files
        self.record_id = record_id

    def link(self, record_id: int, file_id: str) -> str:
        if record_id == self.record_id:
            return f"https://api.nzgd.org.nz/v1/Investigation/{record_id}?sig=x"
        return self.files.link(record_id, file_id)


def test_a_link_on_the_api_s_host_is_not_asked_and_the_file_not_fetched(
    site: Site,
) -> None:
    a = site.to_fetch(3, 1, "a.xls")
    site.to_fetch(5, 2, "b.xls")
    run = site.begin()
    site.nzgd.blobs = _OnTheApiHost(site.files, 3)

    assert site.fetch(run) == 1

    (event,) = [e for e in site.events() if e[0] == EVENT_NOT_FETCHED]
    assert event[:3] == (EVENT_NOT_FETCHED, 3, a)
    assert "the link names the API's own host" in event[3]
    assert "sig=" not in event[3]
    # Every request to the API's host was the API's client's, and counted.
    api = [r for r in site.nzgd.requests if r.url.startswith("https://api.")]
    assert len(api) == len(site.store.request_times(0.0))
    assert all("/Investigation/3?" not in r.url for r in site.nzgd.requests)
    assert site.staging() == {"5/b.xls": content(2)}


# A record's folder in staging is not left empty (the branch review's M-7).


@pytest.mark.parametrize("passed_by", [False, True])
def test_a_record_whose_fetches_failed_before_a_byte_leaves_no_folder_in_staging(
    site: Site, passed_by: bool
) -> None:
    site.to_fetch(3, 1, "a.xls", blob=False)
    site.to_fetch(3, 2, "b.xls", blob=False)
    site.to_fetch(5, 3, "c.xls")
    run = site.begin()
    if passed_by:
        # Record 3's blobs fail ten times in a row: the first call stops at
        # it, the next passes it by.
        for n in range(1, 11):
            site.files.answer(n, 503)
        with pytest.raises(SyncStop):
            site.fetch(run)
        assert not (site.layout.staging / "3").exists()
        site.files.answer(11, 503)  # the eleventh in a row: passed by

    assert site.fetch(run) == 1

    assert site.staging() == {"5/c.xls": content(3)}
    assert not (site.layout.staging / "3").exists()


def test_a_record_with_a_staged_copy_keeps_its_folder(site: Site) -> None:
    site.to_fetch(3, 1, "a.xls")
    site.to_fetch(3, 2, "b.xls", blob=False)
    run = site.begin()

    assert site.fetch(run) == 1

    assert site.staging() == {"3/a.xls": content(1)}
