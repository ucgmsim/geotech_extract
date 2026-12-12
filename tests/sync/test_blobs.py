import contextlib
import dataclasses
import hashlib
import logging
import os
import shutil
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from geotech_extract.sync.blobs import (
    BlobError,
    BlobHead,
    Blobs,
    Downloaded,
    Renew,
    md5_of,
)
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import FailuresInARow, SyncStop
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.links import LinkedFile, SignedLink
from geotech_extract.sync.model import Fetched
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import KEY_HEADER, Response, Transport, Unsendable
from tests.sync.fake_api import (
    KEY,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    make_api,
    record,
)
from tests.sync.fake_blobs import (
    HOST,
    SIGNATURE,
    UNASKABLE_NETLOCS,
    FakeBlobs,
    FakeSite,
    make_blobs,
    md5_text,
)

RECORD = 12
FILE = file_id(7)
ABOUT = f"record {RECORD}, file {FILE}"
CONTENT = bytes(range(256)) * 41
"""A made-up blob of 10,496 bytes."""
CUT = 100
"""Where a test breaks a body off."""
ROW = [2, 4, 8, 16, 32, 64, 128, 256, 300]
"""The waits of nine failures in a row."""


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


@pytest.fixture
def part(tmp_path: Path) -> Path:
    return tmp_path / "made-up.pdf.part"


def never() -> SignedLink | None:
    raise AssertionError("renew was called")


class Renewals:
    """A renew that gives a fresh link from the made-up file store, and counts."""

    def __init__(self, files: FakeBlobs) -> None:
        self.files = files
        self.calls = 0

    def __call__(self) -> SignedLink | None:
        self.calls += 1
        return SignedLink(self.files.link(RECORD, FILE))


def _made(content: bytes = CONTENT, *, md5: bool = True) -> tuple[FakeTime, FakeBlobs]:
    time = FakeTime()
    files = FakeBlobs(time)
    files.put(RECORD, FILE, content, md5=md5)
    return time, files


def _link(files: FakeBlobs) -> SignedLink:
    return SignedLink(files.link(RECORD, FILE))


def _etag(files: FakeBlobs) -> str:
    return files.blobs[(RECORD, FILE)].etag


def _ask(
    method: str, blobs: Blobs, link: SignedLink, part: Path, renew: Renew = never
) -> BlobHead | Downloaded:
    if method == "HEAD":
        return blobs.head(link, ABOUT, renew)
    return blobs.download(link, part, ABOUT, renew)


def _asked(files: FakeBlobs) -> list[tuple[str, dict[str, str]]]:
    return [(request.method, request.headers) for request in files.requests]


def _resumed(have: int, etag: str) -> tuple[str, dict[str, str]]:
    return ("GET", {"Range": f"bytes={have}-", "If-Match": etag})


def _whole(files: FakeBlobs) -> dict[str, str]:
    """The headers of a 200 to a GET of the whole blob."""
    return {
        "Content-Length": str(len(CONTENT)),
        "ETag": _etag(files),
        "Content-MD5": md5_text(CONTENT),
    }


METHODS = ["HEAD", "GET"]


# A signed link.


def test_a_signed_link_shows_nothing_of_itself() -> None:  # [link]
    url = FakeBlobs(FakeTime()).link(RECORD, FILE)
    link = SignedLink(url)
    linked = LinkedFile(FILE, "made-up.pdf", link)

    shown = [
        str(link),
        repr(link),
        f"{link}",
        f"{link!r}",
        f"{link!s:>40}",
        "%s %r" % (link, link),  # noqa: UP031 - the old way of formatting too
        format(link),
        str(linked),
        repr(linked),
        f"{linked}",
        f"{linked!r}",
        str([linked]),
    ]

    assert SIGNATURE in url
    for text in shown:
        assert SIGNATURE not in text
        assert "sig=" not in text
    assert str(link) == repr(link) == "<signed link>"
    assert link.reveal() == url


def test_signed_links_are_equal_when_their_links_are() -> None:
    files = FakeBlobs(FakeTime())

    assert SignedLink(files.link(1, FILE)) == SignedLink(files.link(1, FILE))
    assert SignedLink(files.link(1, FILE)) != SignedLink(files.link(2, FILE))
    assert SignedLink(files.link(1, FILE)) != files.link(1, FILE)
    assert len({SignedLink(files.link(1, FILE)), SignedLink(files.link(1, FILE))}) == 1


# HEAD.


def test_head_gives_the_length_the_etag_and_the_md5(part: Path) -> None:
    time, files = _made()
    link = _link(files)

    head = make_blobs(files, time).head(link, ABOUT, never)

    assert head == BlobHead(len(CONTENT), _etag(files), md5_text(CONTENT))
    assert [
        (request.method, request.url, request.headers, request.timeout)
        for request in files.requests
    ] == [("HEAD", link.reveal(), {}, 300.0)]
    assert not part.exists()


def test_head_of_a_blob_without_an_md5_gives_none() -> None:
    time, files = _made(md5=False)

    head = make_blobs(files, time).head(_link(files), ABOUT, never)

    assert head == BlobHead(len(CONTENT), _etag(files), None)


@pytest.mark.parametrize("method", METHODS)
def test_every_request_is_given_the_time_out(method: str, part: Path) -> None:
    time, files = _made()

    _ask(method, Blobs(files, sleep=time.sleep, timeout=7.5), _link(files), part)

    assert [request.timeout for request in files.requests] == [7.5]


# A download.


def test_a_download_writes_the_blob_into_part_with_its_hashes(part: Path) -> None:
    time, files = _made()
    part.write_bytes(b"an old part, longer than the blob " * 1000)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got == Downloaded(
        bytes=len(CONTENT),
        sha256=hashlib.sha256(CONTENT).hexdigest(),
        etag=_etag(files),
        md5_checked=True,
    )
    assert part.read_bytes() == CONTENT
    assert _asked(files) == [("GET", {})]
    assert time.sleeps == []


def test_a_blob_without_an_md5_is_downloaded_unchecked(part: Path) -> None:
    time, files = _made(md5=False)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got.md5_checked is False
    assert got.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert part.read_bytes() == CONTENT


def test_a_blob_of_length_0_leaves_an_empty_part(part: Path) -> None:
    time, files = _made(b"")

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got == Downloaded(0, hashlib.sha256(b"").hexdigest(), _etag(files), True)
    assert part.read_bytes() == b""


class Noting:
    """An answer that notes the size of every read of its body."""

    def __init__(self, answer: Response, sizes: list[int]) -> None:
        self.status = answer.status
        self.headers = answer.headers
        self._answer = answer
        self._sizes = sizes

    def read(self, size: int = -1) -> bytes:
        self._sizes.append(size)
        return self._answer.read(size)


class Reading:
    """A transport that notes the size of every read of a body."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.sizes: list[int] = []

    @contextlib.contextmanager
    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> Generator[Response]:
        with self.transport.open(method, url, headers, timeout) as answer:
            yield Noting(answer, self.sizes)


def test_a_body_is_read_a_megabyte_at_a_time(part: Path) -> None:
    content = os.urandom(2 * 2**20 + 12345)
    time, files = _made(content)
    reading = Reading(files)

    got = make_blobs(reading, time).download(_link(files), part, ABOUT, never)

    assert got.bytes == len(content)
    assert part.read_bytes() == content
    assert reading.sizes == [2**20, 2**20, 12345]


def test_a_whole_part_is_flushed_to_disk(
    part: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Small enough to wait in the file's buffer: synced before it is flushed,
    # the file would be empty.
    small = b"a made-up blob of a hundred bytes ".ljust(100, b".")
    time, files = _made(small)
    synced: list[tuple[int, int]] = []
    real = os.fsync

    def fsync(descriptor: int) -> None:
        status = os.fstat(descriptor)
        synced.append((status.st_ino, status.st_size))
        real(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)

    make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert synced == [(part.stat().st_ino, len(small))]
    assert not _held_open(part)


def _held_open(path: Path) -> bool:
    """Tell whether this process has a file open on a path (Linux)."""
    folder = Path("/proc/self/fd")
    if not folder.is_dir():
        pytest.skip("no /proc/self/fd")
    found = False
    for entry in folder.iterdir():
        with contextlib.suppress(OSError):
            found = found or os.readlink(entry) == str(path)
    return found


@pytest.mark.parametrize("kind", ["symbolic", "hard"])
def test_a_part_that_is_a_link_is_replaced_and_its_target_left(
    tmp_path: Path, part: Path, kind: str
) -> None:
    time, files = _made()
    other = tmp_path / "a held copy.pdf"
    other.write_bytes(b"held, not to be touched")
    if kind == "symbolic":
        part.symlink_to(other)
    else:
        part.hardlink_to(other)

    make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert other.read_bytes() == b"held, not to be touched"
    assert not part.is_symlink()
    assert part.read_bytes() == CONTENT


def test_no_part_is_made_before_a_200(part: Path) -> None:
    time, files = _made()
    files.remove(RECORD, FILE)

    with pytest.raises(BlobError):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert not part.exists()


def test_a_body_broken_off_is_asked_for_again_from_where_it_stopped(
    part: Path,
) -> None:
    time, files = _made()
    files.cut(1, CUT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got.bytes == len(CONTENT)
    assert got.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert got.md5_checked is True
    assert _asked(files) == [("GET", {}), _resumed(CUT, _etag(files))]
    assert time.sleeps == [2]
    assert not _held_open(part)


def test_a_body_that_ends_short_of_its_length_is_asked_for_again(
    part: Path,
) -> None:
    time, files = _made()
    files.answer(1, 200, _whole(files), CONTENT[:CUT])

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got.md5_checked is True
    assert _asked(files) == [("GET", {}), _resumed(CUT, _etag(files))]
    assert time.sleeps == [2]


def test_a_cut_at_the_first_byte_is_asked_for_again_from_0(part: Path) -> None:
    time, files = _made()
    files.cut(1, 0)

    make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert _asked(files) == [("GET", {}), _resumed(0, _etag(files))]


def test_a_resumed_download_goes_on_through_failures_with_its_range(
    part: Path,
) -> None:
    time, files = _made()
    files.cut(1, CUT)
    files.answer(2, 503)
    files.answer(3, 429)
    files.cut(4, 2 * CUT)

    make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    resumed = _resumed(CUT, _etag(files))
    assert _asked(files) == [
        ("GET", {}),
        resumed,
        resumed,
        resumed,
        _resumed(3 * CUT, _etag(files)),
    ]
    assert time.sleeps == [2, 4, 8, 16]


def test_a_resumed_try_answered_200_begins_again_from_nothing(part: Path) -> None:
    time, files = _made()
    files.cut(1, CUT)
    files.answer(2, 200, _whole(files), CONTENT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert _asked(files) == [("GET", {}), _resumed(CUT, _etag(files))]


def test_a_blob_changed_meanwhile_begins_again_from_nothing_without_conditions(
    part: Path,
) -> None:
    time, files = _made()
    files.cut(1, CUT)
    first = _etag(files)
    changed = b"changed while the download waited" * 50

    def sleep(seconds: float) -> None:
        time.sleep(seconds)
        files.put(RECORD, FILE, changed)

    got = Blobs(files, sleep=sleep).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == changed
    assert got == Downloaded(
        len(changed), hashlib.sha256(changed).hexdigest(), _etag(files), True
    )
    assert _asked(files) == [
        ("GET", {}),
        _resumed(CUT, first),
        ("GET", {}),
    ]
    assert time.sleeps == [2]


def test_a_206_of_another_range_is_a_blob_error(part: Path) -> None:
    time, files = _made()
    files.cut(1, CUT)
    length = len(CONTENT)
    files.answer(
        2,
        206,
        {
            "Content-Length": str(length - 50),
            "ETag": _etag(files),
            "Content-Range": f"bytes 50-{length - 1}/{length}",
        },
        CONTENT[50:],
    )

    with pytest.raises(BlobError, match="206 of another range"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT[:CUT]
    assert not _held_open(part)


@pytest.mark.parametrize(
    "content_range",
    [
        f"bytes {CUT}-{len(CONTENT) - 1}/{len(CONTENT) + 1}",
        f"bytes {CUT}-{len(CONTENT) - 2}/{len(CONTENT)}",
        f"bytes {CUT + 1}-{len(CONTENT) - 1}/{len(CONTENT)}",
        None,
    ],
)
def test_a_206_must_give_the_range_asked_for(
    part: Path, content_range: str | None
) -> None:
    time, files = _made()
    files.cut(1, CUT)
    headers = {"Content-Length": str(len(CONTENT) - CUT), "ETag": _etag(files)}
    if content_range is not None:
        headers["Content-Range"] = content_range
    files.answer(2, 206, headers, CONTENT[CUT:])

    with pytest.raises(BlobError, match="206 of another range"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)


def test_a_206_to_a_request_without_a_range_is_a_blob_error(part: Path) -> None:
    time, files = _made()
    length = len(CONTENT)
    files.answer(
        1,
        206,
        {
            "Content-Length": str(length),
            "ETag": _etag(files),
            "Content-Range": f"bytes 0-{length - 1}/{length}",
        },
        CONTENT,
    )

    with pytest.raises(BlobError, match="206 of another range"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert not part.exists()


def test_a_206_to_a_request_for_all_of_a_begun_blob_is_a_blob_error(
    part: Path,
) -> None:
    # After the 412 the request asks for all of the blob: a 206 is not that,
    # even one that names the rest of what was had before.
    time, files = _made()
    files.cut(1, CUT)
    files.answer(2, 412)
    length = len(CONTENT)
    files.answer(
        3,
        206,
        {
            "Content-Length": str(length - CUT),
            "ETag": _etag(files),
            "Content-Range": f"bytes {CUT}-{length - 1}/{length}",
        },
        CONTENT[CUT:],
    )

    with pytest.raises(BlobError, match="206 of another range"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert _asked(files) == [
        ("GET", {}),
        _resumed(CUT, _etag(files)),
        ("GET", {}),
    ]


def _another(etag: str, start: int, body: bytes) -> dict[str, str]:
    """The headers of a 206 of the asked range, but of another version."""
    length = len(CONTENT)
    return {
        "Content-Length": str(len(body)),
        "ETag": etag,
        "Content-Range": f"bytes {start}-{length - 1}/{length}",
    }


def test_a_206_of_another_etag_begins_again_from_nothing(part: Path) -> None:
    # A case found by a review: a server that does not honour If-Match, a
    # blob of the same length and no MD5 (a PDF).
    time, files = _made(md5=False)
    files.cut(1, CUT)
    other = bytes(255 - byte for byte in CONTENT)
    files.answer(2, 206, _another('"0x8DDANOTHER"', CUT, other[CUT:]), other[CUT:])

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got == Downloaded(
        len(CONTENT), hashlib.sha256(CONTENT).hexdigest(), _etag(files), False
    )
    assert _asked(files) == [
        ("GET", {}),
        _resumed(CUT, _etag(files)),
        ("GET", {}),
    ]
    assert time.sleeps == [2]


def test_a_206_of_another_etag_is_not_read(part: Path) -> None:
    # Its body breaks off at once. Read, it would be a failure and a wait;
    # not read, all of the blob is asked for again at once.
    time, files = _made()
    files.cut(1, CUT)
    files.answer(2, 206, _another('"0x8DDOTHER1"', CUT, b"x"), b"x")
    files.cut(2, 0)

    make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert time.sleeps == [2]
    assert _asked(files)[2] == ("GET", {})


def _changing_412(files: FakeBlobs, time: FakeTime) -> Blobs:
    """Each body broken off; the blob put again during each wait."""
    for n in range(1, 10):
        files.cut(n, CUT)

    def sleep(seconds: float) -> None:
        time.sleep(seconds)
        files.put(RECORD, FILE, CONTENT)

    return Blobs(files, sleep=sleep)


def _changing_206(files: FakeBlobs, time: FakeTime) -> Blobs:
    """Each body broken off; each request for the rest answered by another version."""
    files.cut(1, CUT)
    files.answer(2, 206, _another('"0x8DDOTHER1"', CUT, b"x"), b"x")
    files.cut(3, CUT)
    files.answer(4, 206, _another('"0x8DDOTHER2"', CUT, b"x"), b"x")
    return make_blobs(files, time)


def _changing_200(files: FakeBlobs, time: FakeTime) -> Blobs:
    """Each request for the rest answered by the start of another version."""
    files.cut(1, CUT)
    for n, etag in ((2, '"0x8DDOTHER1"'), (3, '"0x8DDOTHER2"')):
        files.answer(n, 200, {**_whole(files), "ETag": etag}, CONTENT[:CUT])
    return make_blobs(files, time)


@pytest.mark.parametrize(
    ("changing", "requests"),
    [(_changing_412, 4), (_changing_206, 4), (_changing_200, 3)],
    ids=["412", "206 of another etag", "200 of another etag"],
)
def test_a_blob_that_changes_again_while_it_is_read_is_a_blob_error(
    part: Path,
    changing: Callable[[FakeBlobs, FakeTime], Blobs],
    requests: int,
) -> None:
    time, files = _made(md5=False)

    with pytest.raises(BlobError) as raised:
        changing(files, time).download(_link(files), part, ABOUT, never)

    assert str(raised.value) == (
        f"GET {HOST}: the blob changes while it is read, {ABOUT}"
    )
    assert len(files.requests) == requests


def test_an_md5_that_differs_begins_again_from_nothing_once(part: Path) -> None:
    time, files = _made()
    files.answer(1, 200, {**_whole(files), "Content-MD5": md5_text(b"x")}, CONTENT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got.md5_checked is True
    assert _asked(files) == [("GET", {}), ("GET", {})]
    assert time.sleeps == []


def test_an_md5_that_differs_twice_is_a_blob_error(part: Path) -> None:
    time, files = _made()
    for n in (1, 2):
        files.answer(
            n,
            200,
            {**_whole(files), "Content-MD5": md5_text(b"x")},
            CONTENT,
        )

    with pytest.raises(BlobError, match="MD5"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert len(files.requests) == 2


def test_the_md5_of_a_resumed_download_is_of_the_whole_blob(part: Path) -> None:
    time, files = _made()
    files.cut(1, CUT)
    files.cut(2, CUT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got.md5_checked is True
    assert part.read_bytes() == CONTENT
    assert len(files.requests) == 3


def test_a_blob_error_leaves_what_the_part_has(part: Path) -> None:
    time, files = _made()
    files.cut(1, CUT)
    files.answer(2, 404)

    with pytest.raises(BlobError, match="404"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT[:CUT]


# A link that is refused.


@pytest.mark.parametrize("method", METHODS)
def test_a_403_asks_for_a_new_link_and_goes_on_with_it(method: str, part: Path) -> None:
    time, files = _made()
    old = _link(files)
    time.now += 301.0
    renew = Renewals(files)

    _ask(method, make_blobs(files, time), old, part, renew)

    assert renew.calls == 1
    assert [request.url for request in files.requests] == [
        old.reveal(),
        files.link(RECORD, FILE),
    ]
    assert [request.headers for request in files.requests] == [{}, {}]
    assert time.sleeps == []


def test_a_link_past_its_time_calls_renew_once_and_no_byte_is_asked_twice(
    part: Path,
) -> None:
    time, files = _made()
    link = _link(files)
    time.now += 299.0
    files.cut(1, CUT)
    renew = Renewals(files)

    got = make_blobs(files, time).download(link, part, ABOUT, renew)

    assert renew.calls == 1
    assert part.read_bytes() == CONTENT
    assert got.md5_checked is True
    assert [request.headers.get("Range") for request in files.requests] == [
        None,
        f"bytes={CUT}-",
        f"bytes={CUT}-",
    ]
    assert files.requests[2].url != link.reveal()
    assert time.sleeps == [2]


@pytest.mark.parametrize("method", METHODS)
def test_no_new_link_is_a_blob_error(method: str, part: Path) -> None:
    time, files = _made()
    files.answer(1, 403)
    calls = []

    def renew() -> SignedLink | None:
        calls.append(1)
        return None

    with pytest.raises(BlobError, match="403"):
        _ask(method, make_blobs(files, time), _link(files), part, renew)

    assert calls == [1]
    assert len(files.requests) == 1


@pytest.mark.parametrize("method", METHODS)
def test_the_third_403_of_one_call_is_a_blob_error(method: str, part: Path) -> None:
    time, files = _made()
    for n in (1, 2, 3, 4):
        files.answer(n, 403)
    renew = Renewals(files)
    blobs = make_blobs(files, time)

    with pytest.raises(BlobError, match="403"):
        _ask(method, blobs, _link(files), part, renew)
    assert renew.calls == 2
    assert len(files.requests) == 3

    # The next call counts its own.
    _ask(method, blobs, _link(files), part, renew)
    assert renew.calls == 3
    assert len(files.requests) == 5


# A link that cannot be asked for.


def _unaskable(scheme: str, netloc: str, path: str) -> str:
    """Make a link the transport cannot send, its query signed."""
    return f"{scheme}://{netloc}/madeup-container/{path}?sv=2025-01-05&sig={SIGNATURE}"


UNASKABLE = [
    pytest.param(_unaskable("http", HOST, "MadeUpBlob.pdf"), HOST, id="not https"),
    pytest.param(_unaskable("https", "", "MadeUpBlob.pdf"), "no host", id="no host"),
    pytest.param(
        _unaskable("https", "[madeup", "MadeUpBlob.pdf"), "no host", id="a host unread"
    ),
    pytest.param(
        _unaskable("https", "made up.test", "MadeUpBlob.pdf"),
        "no host",
        id="white space in the host",
    ),
    pytest.param(
        _unaskable("https", f"{HOST}:port", "MadeUpBlob.pdf"),
        "no host",
        id="a port not a number",
    ),
    pytest.param(_unaskable("https", HOST, "MadeUp Blob.pdf"), HOST, id="a space"),
    pytest.param(_unaskable("https", HOST, "MadeUp\tBlob.pdf"), HOST, id="a tab"),
    pytest.param(_unaskable("https", HOST, "MadeUp\nBlob.pdf"), HOST, id="a new line"),
    pytest.param(_unaskable("https", HOST, "MadeUp\x00Blob.pdf"), HOST, id="a NUL"),
    pytest.param(_unaskable("https", HOST, "MadeUp\x7fBlob.pdf"), HOST, id="a DEL"),
    pytest.param(
        _unaskable("https", HOST, "MadeUp Blob.pdf"), HOST, id="a no-break space"
    ),
    pytest.param(_unaskable("https", HOST, "MadeUpBlobé.pdf"), HOST, id="not ASCII"),
    pytest.param(
        " " + _unaskable("https", HOST, "MadeUpBlob.pdf"), HOST, id="a space first"
    ),
    pytest.param("", "no host", id="empty"),
    *(
        pytest.param(
            _unaskable("https", netloc, "MadeUpBlob.pdf"),
            "no host",
            id=f"netloc {netloc[:24]!r}",
        )
        for netloc in UNASKABLE_NETLOCS
        if netloc
    ),
]
LINK_PIECES = ("madeup-container", "MadeUp", ".pdf", "sv=", "sig=", SIGNATURE, "?")
"""Pieces of the path and the query of every link in UNASKABLE."""


def _shows_nothing_of_the_link(error: BaseException, *texts: str) -> None:
    """Check that an error and texts hold no piece of a link of UNASKABLE."""
    assert error.__cause__ is None
    assert error.__context__ is None
    for text in (str(error), repr(error), *texts):
        for piece in LINK_PIECES:
            assert piece not in text


@pytest.mark.parametrize(("link", "host"), UNASKABLE)
@pytest.mark.parametrize("method", METHODS)
def test_a_link_that_cannot_be_asked_for_is_its_files_failure(
    method: str,
    link: str,
    host: str,
    part: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    time, files = _made()

    with pytest.raises(BlobError) as raised:
        _ask(method, make_blobs(files, time), SignedLink(link), part)

    assert str(raised.value) == (
        f"{method} {host}: the link cannot be asked for, {ABOUT}"
    )
    assert files.requests == []
    assert time.sleeps == []
    assert not part.exists()
    _shows_nothing_of_the_link(raised.value, caplog.text)
    if host == "no host":
        netloc = link.partition("://")[2].partition("/madeup-container")[0]
        assert not netloc or netloc not in str(raised.value)


def test_nine_links_that_cannot_be_asked_for_then_a_good_one_answers(
    part: Path,
) -> None:
    time, files = _made()
    blobs = make_blobs(files, time)

    for link, _ in [param.values for param in UNASKABLE[:9]]:
        with pytest.raises(BlobError, match="the link cannot be asked for"):
            blobs.head(SignedLink(str(link)), ABOUT, never)
    head = blobs.head(_link(files), ABOUT, never)

    assert head.length == len(CONTENT)
    assert len(files.requests) == 1
    assert time.sleeps == []


def _nine_in_a_row(files: FakeBlobs, blobs: Blobs) -> None:
    """Bring a Blobs to nine failures in a row (4, 4 and 1, each call ended by a 400)."""
    first = len(files.requests) + 1
    n = first
    for failures in (4, 4, 1):
        for _ in range(failures):
            files.answer(n, 503)
            n += 1
        files.answer(n, 400)
        n += 1
    for _ in range(3):
        with pytest.raises(BlobError, match="400"):
            blobs.head(_link(files), ABOUT, never)


def test_a_link_that_cannot_be_asked_for_leaves_the_row_as_it_was(
    part: Path,
) -> None:
    time, files = _made()
    blobs = make_blobs(files, time)
    _nine_in_a_row(files, blobs)
    files.answer(13, 503)

    # Not counted: else the first of them would be the tenth, a stop.
    for link, _ in [param.values for param in UNASKABLE]:
        with pytest.raises(BlobError, match="the link cannot be asked for"):
            blobs.download(SignedLink(str(link)), part, ABOUT, never)
    # Nor ended: the next failure is the tenth.
    with pytest.raises(SyncStop, match="10 failures in a row"):
        blobs.head(_link(files), ABOUT, never)

    assert time.sleeps == ROW
    assert len(files.requests) == 13


@pytest.mark.parametrize("method", METHODS)
def test_a_new_link_that_cannot_be_asked_for_is_a_blob_error(
    method: str, part: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    time, files = _made()
    files.answer(1, 403)
    renewed = []

    def renew() -> SignedLink | None:
        renewed.append(1)
        return SignedLink(_unaskable("https", HOST, "MadeUp Blob.pdf"))

    with pytest.raises(BlobError) as raised:
        _ask(method, make_blobs(files, time), _link(files), part, renew)

    assert str(raised.value) == (
        f"{method} {HOST}: the link cannot be asked for, {ABOUT}"
    )
    assert renewed == [1]
    assert len(files.requests) == 1
    assert time.sleeps == []
    _shows_nothing_of_the_link(raised.value, caplog.text)


@pytest.mark.parametrize("method", METHODS)
def test_a_request_the_transport_cannot_send_is_its_files_failure(
    method: str, part: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    time, files = _made()
    blobs = make_blobs(files, time)
    for n in range(1, 5):
        files.answer(n, 503)
    files.answer(5, 400)
    with pytest.raises(BlobError, match="400"):
        blobs.head(_link(files), ABOUT, never)  # four failures in a row
    words = f"{method} {HOST}/madeup-container/MadeUpBlob.pdf: cannot be sent"
    files.fail(6, Unsendable(f"{words} (made up)"))
    files.answer(7, 503)

    with pytest.raises(BlobError) as raised:
        _ask(method, blobs, _link(files), part)
    # Neither counted nor ended: the next failure is the fifth, and waits 32 s.
    blobs.head(_link(files), ABOUT, never)

    assert str(raised.value) == (
        f"{method} {HOST}: the link cannot be asked for, {ABOUT}"
    )
    _shows_nothing_of_the_link(raised.value, caplog.text)
    assert time.sleeps == [2, 4, 8, 16, 32]
    assert len(files.requests) == 8
    assert not part.exists()


class Raising(Mapping[str, str]):
    """Headers that raise ValueError when read: a transport's fault, not the link's."""

    def __getitem__(self, name: str) -> str:
        raise ValueError("made up, once the answer is had")

    def __iter__(self) -> Iterator[str]:
        raise ValueError("made up, once the answer is had")

    def __len__(self) -> int:
        raise ValueError("made up, once the answer is had")


class Odd:
    """An answer whose headers raise ValueError when they are read."""

    def __init__(self) -> None:
        self.status = 200
        self.headers: Mapping[str, str] = Raising()

    def read(self, size: int = -1) -> bytes:
        raise AssertionError("not read")


class Answering:
    """A transport whose every answer is an Odd one."""

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> contextlib.AbstractContextManager[Response]:
        return contextlib.nullcontext(Odd())


@pytest.mark.parametrize("method", METHODS)
def test_a_value_error_once_the_answer_is_had_is_not_the_links(
    method: str, part: Path
) -> None:
    time, files = _made()

    with pytest.raises(ValueError, match="once the answer is had"):
        _ask(method, make_blobs(Answering(), time), _link(files), part)


# Failures, and the row of them.


@pytest.mark.parametrize("method", METHODS)
def test_a_5xx_a_429_or_no_answer_waits_and_asks_again(method: str, part: Path) -> None:
    time, files = _made()
    files.answer(1, 500)
    files.answer(2, 429)
    files.fail(3)
    files.answer(4, 503)

    _ask(method, make_blobs(files, time), _link(files), part)

    assert time.sleeps == [2, 4, 8, 16]
    assert len(files.requests) == 5
    assert all(request.headers == {} for request in files.requests)


@pytest.mark.parametrize("method", METHODS)
def test_the_fifth_failure_of_one_call_gives_its_file_up(
    method: str, part: Path
) -> None:
    # Four waits: the fifth failure asks nothing more of this file, so it
    # waits for nothing; the next call's first failure waits 2**6 s.
    time, files = _made()
    files.put(RECORD, file_id(8), b"another made-up blob")
    for n in range(1, 6):
        files.answer(n, 500)
    files.answer(7, 503)
    blobs = make_blobs(files, time)

    with pytest.raises(BlobError) as raised:
        _ask(method, blobs, _link(files), part)
    assert len(files.requests) == 5
    assert time.sleeps == [2, 4, 8, 16]
    # The next file is had, and the row ends: the next failure waits 2 s.
    other = SignedLink(files.link(RECORD, file_id(8)))
    assert (
        _ask(method, blobs, other, part).etag == files.blobs[(RECORD, file_id(8))].etag
    )
    blobs.head(_link(files), ABOUT, never)

    assert (
        str(raised.value) == f"{method} {HOST}: no good answer in five tries, {ABOUT}"
    )
    assert time.sleeps == [2, 4, 8, 16, 2]
    assert not issubclass(BlobError, SyncStop)


@pytest.mark.parametrize("method", METHODS)
def test_two_files_that_fail_one_after_the_other_stop_at_the_tenth(
    method: str, part: Path
) -> None:
    time, files = _made()
    for n in range(1, 11):
        if n % 2:
            files.answer(n, 499 + n)
        else:
            files.fail(n)
    blobs = make_blobs(files, time)

    with pytest.raises(BlobError, match="no good answer in five tries"):
        _ask(method, blobs, _link(files), part)
    with pytest.raises(SyncStop) as raised:
        _ask(method, blobs, _link(files), part)

    assert str(raised.value) == (
        f"{method} {HOST}: no answer (10 failures in a row), {ABOUT}"
    )
    assert time.sleeps == [2, 4, 8, 16, 64, 128, 256, 300]
    assert len(files.requests) == 10


def test_a_body_cut_four_times_then_whole_is_downloaded(part: Path) -> None:
    time, files = _made()
    for n in range(1, 5):
        files.cut(n, CUT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert part.read_bytes() == CONTENT
    assert got.md5_checked is True
    assert [request.headers.get("Range") for request in files.requests] == [
        None,
        *(f"bytes={n * CUT}-" for n in range(1, 5)),
    ]
    assert time.sleeps == [2, 4, 8, 16]


def test_the_tries_of_a_call_count_again_after_an_answer_had_whole(
    part: Path,
) -> None:
    # Three failures, a whole body whose MD5 differs (the row ends), then two
    # failures more: the second and not the fifth in a row of the call.
    time, files = _made()
    for n in (1, 2, 3, 5, 6):
        files.fail(n)
    files.answer(4, 200, {**_whole(files), "Content-MD5": md5_text(b"x")}, CONTENT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got.md5_checked is True
    assert part.read_bytes() == CONTENT
    assert time.sleeps == [2, 4, 8, 2, 4]
    assert len(files.requests) == 7


@pytest.mark.parametrize("failure", ["broken off", "ended short"])
def test_a_body_cut_short_is_a_failure_of_the_row(part: Path, failure: str) -> None:
    time, files = _made()
    if failure == "broken off":
        files.cut(1, CUT)
    else:
        files.answer(1, 200, _whole(files), CONTENT[:CUT])
    for n in range(2, 6):
        files.fail(n)

    with pytest.raises(BlobError, match="no good answer in five tries"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert time.sleeps == [2, 4, 8, 16]
    assert part.read_bytes() == CONTENT[:CUT]


def test_the_row_is_the_objects_not_one_calls(part: Path) -> None:
    time, files = _made()
    blobs = make_blobs(files, time)
    _nine_in_a_row(files, blobs)
    files.answer(13, 502)

    with pytest.raises(SyncStop, match="10 failures in a row"):
        blobs.download(_link(files), part, ABOUT, never)

    assert time.sleeps == ROW
    assert len(files.requests) == 13


def test_the_tenth_failure_in_a_row_is_a_stop_of_its_own_class(part: Path) -> None:
    time, files = _made()
    blobs = make_blobs(files, time)
    _nine_in_a_row(files, blobs)
    files.answer(13, 429)

    with pytest.raises(FailuresInARow, match="10 failures in a row"):
        blobs.download(_link(files), part, ABOUT, never)


@pytest.mark.parametrize(
    "end",
    [
        "a 200 to a HEAD",
        "a 404",
        "a download read to its end",
        "a resumed download read to its end",
    ],
)
def test_an_answer_had_whole_ends_the_row(part: Path, end: str) -> None:
    # Four failures, then the answer; then one more failure, whose wait
    # tells the row: 2 s if it was ended, 32 s or more if not.
    time, files = _made()
    for n in range(1, 5):
        files.answer(n, 503)
    files.answer(5, 400)
    blobs = make_blobs(files, time)
    with pytest.raises(BlobError, match="400"):
        blobs.head(_link(files), ABOUT, never)
    if end == "a 404":
        files.remove(RECORD, FILE)
    elif end == "a resumed download read to its end":
        files.cut(6, CUT)

    with contextlib.suppress(BlobError):
        _ask("HEAD" if end.startswith("a 200") else "GET", blobs, _link(files), part)
    if end == "a 404":
        files.put(RECORD, FILE, CONTENT)
    files.answer(len(files.requests) + 1, 503)
    blobs.head(_link(files), ABOUT, never)

    assert time.sleeps[-1] == 2


def test_a_200_cut_short_does_not_end_the_row(part: Path) -> None:
    # Else a server that ignores the range and breaks off at once never stops.
    time, files = _made()
    for n in range(1, 11):
        files.answer(n, 200, _whole(files), CONTENT[:CUT])

    with pytest.raises(BlobError, match="no good answer in five tries"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert time.sleeps == [2, 4, 8, 16]
    assert len(files.requests) == 5


# Answers of another kind.


@pytest.mark.parametrize(
    "status", [201, 204, 301, 304, 400, 401, 409, 410, 412, 416, 418]
)
@pytest.mark.parametrize("method", METHODS)
def test_a_status_not_expected_is_a_blob_error(
    method: str, status: int, part: Path
) -> None:
    time, files = _made()
    files.answer(
        1, status, {**_whole(files), "Location": "https://elsewhere.test/"}, CONTENT
    )

    with pytest.raises(BlobError, match=f"{status}"):
        _ask(method, make_blobs(files, time), _link(files), part)

    assert len(files.requests) == 1
    assert time.sleeps == []
    assert not part.exists()


@pytest.mark.parametrize("method", METHODS)
def test_a_404_is_a_blob_error(method: str, part: Path) -> None:
    time, files = _made()
    files.remove(RECORD, FILE)

    with pytest.raises(BlobError) as raised:
        _ask(method, make_blobs(files, time), _link(files), part)

    assert str(raised.value) == f"{method} {HOST}: 404 (no such blob), {ABOUT}"
    assert len(files.requests) == 1


@pytest.mark.parametrize(
    ("missing", "words"),
    [
        ("Content-Length", "without content-length"),
        ("ETag", "without etag"),
    ],
)
@pytest.mark.parametrize("method", METHODS)
def test_a_200_without_its_length_or_etag_is_a_blob_error(
    method: str, part: Path, missing: str, words: str
) -> None:
    time, files = _made()
    headers = _whole(files)
    del headers[missing]
    files.answer(1, 200, headers, CONTENT)

    with pytest.raises(BlobError, match=f"200 {words}"):
        _ask(method, make_blobs(files, time), _link(files), part)

    assert not part.exists()


@pytest.mark.parametrize("length", ["", "ten", "-1", "1e3", "12.0", "٣"])
@pytest.mark.parametrize("method", METHODS)
def test_a_length_that_is_not_a_whole_number_is_no_length(
    method: str, part: Path, length: str
) -> None:
    time, files = _made()
    files.answer(1, 200, {**_whole(files), "Content-Length": length}, CONTENT)

    with pytest.raises(BlobError, match="200 without content-length"):
        _ask(method, make_blobs(files, time), _link(files), part)


@pytest.mark.parametrize(
    ("missing", "words"),
    [
        ("Content-Length", "without content-length"),
        ("ETag", "without etag"),
    ],
)
def test_a_206_without_its_length_or_etag_is_a_blob_error(
    part: Path, missing: str, words: str
) -> None:
    time, files = _made()
    files.cut(1, CUT)
    length = len(CONTENT)
    headers = {
        "Content-Length": str(length - CUT),
        "ETag": _etag(files),
        "Content-Range": f"bytes {CUT}-{length - 1}/{length}",
    }
    del headers[missing]
    files.answer(2, 206, headers, CONTENT[CUT:])

    with pytest.raises(BlobError, match=f"206 {words}"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)


# The MD5 of a file.


def test_md5_of_gives_a_files_md5_as_content_md5_writes_it(tmp_path: Path) -> None:
    content = os.urandom(3 * 2**20 + 7)
    path = tmp_path / "made-up.xls"
    path.write_bytes(content)
    (tmp_path / "empty").write_bytes(b"")

    assert md5_of(path) == md5_text(content)
    assert md5_of(tmp_path / "empty") == "1B2M2Y8AsgTpgAmY7PhCfg=="


# The key and the link stay where they belong.


def _api_errors(store: Store) -> list[BaseException]:
    """Make every error the route of a record's links raises.

    A 401 with the count answering is the record's (``UnexpectedAnswer``); a
    401 with the count refused too is the key's (``Refused``).
    """
    errors: list[BaseException] = []
    bodies: list[bytes | int | tuple[int, int] | None] = [
        404,
        401,
        (401, 401),
        b"{",
        b'{"value": []}',
        b"[1]",
        b'[{"fileId": "", "fileName": "a", "sasUri": "https://h/files/1/a?sig=x"}]',
        b'[{"fileId": "a", "fileName": 3, "sasUri": "https://h/files/1/a?sig=x"}]',
        b'[{"fileId": "a", "fileName": "a", "sasUri": "http://h/files/1/a?sig=x"}]',
        None,
    ]
    for body in bodies:
        fake = FakeNzgd([record(RECORD)])
        if body is None:
            for n in range(1, 11):
                fake.answer(n, 503)
        elif isinstance(body, int):
            fake.answer(1, body)
        elif isinstance(body, tuple):
            for n, status in enumerate(body, 1):
                fake.answer(n, status)
        else:
            fake.answer(1, 200, body=body)
        with pytest.raises(RuntimeError) as raised:
            make_api(fake, store, FakeTime()).files(RECORD)
        errors.append(raised.value)
    return errors


def _blob_errors(part: Path) -> list[BaseException]:
    """Make every error of the blobs' client, each from a fresh one."""

    def gone(files: FakeBlobs) -> None:
        files.remove(RECORD, FILE)

    def refused(files: FakeBlobs) -> None:
        for n in (1, 2, 3):
            files.answer(n, 403)

    def outage(files: FakeBlobs) -> None:
        for n in range(1, 11):
            files.fail(n)

    def failing(files: FakeBlobs) -> None:
        for n in range(1, 11):
            files.answer(n, 503)

    def odd(files: FakeBlobs) -> None:
        files.answer(1, 418)

    def lengthless(files: FakeBlobs) -> None:
        files.answer(1, 200, {"ETag": _etag(files)}, CONTENT)

    def untagged(files: FakeBlobs) -> None:
        files.answer(1, 200, {"Content-Length": "3"}, CONTENT)

    def broken(files: FakeBlobs) -> None:
        for n in range(1, 12):
            files.cut(n, 1)

    def short(files: FakeBlobs) -> None:
        for n in range(1, 11):
            files.answer(n, 200, _whole(files), CONTENT[:1])

    def ranged(files: FakeBlobs) -> None:
        files.cut(1, CUT)
        files.answer(2, 206, {"Content-Length": "1", "ETag": _etag(files)}, b"x")

    def unranged(files: FakeBlobs) -> None:
        files.answer(1, 206, {"Content-Length": "1", "ETag": _etag(files)}, b"x")

    def differs(files: FakeBlobs) -> None:
        for n in (1, 2):
            files.answer(
                n, 200, {**_whole(files), "Content-MD5": md5_text(b"x")}, CONTENT
            )

    def no_link() -> SignedLink | None:
        return None

    cases: list[tuple[str, Callable[[FakeBlobs], None], bool | None]] = [
        (method, script, renewing)
        for method in METHODS
        for script, renewing in [
            (gone, False),
            (refused, True),
            (refused, None),
            (outage, False),
            (failing, False),
            (odd, False),
            (lengthless, False),
            (untagged, False),
        ]
    ] + [("GET", script, True) for script in (broken, short, ranged, unranged, differs)]
    errors: list[BaseException] = []
    for method, script, renewing in cases:
        time, files = _made()
        script(files)
        renew: Renew = (
            no_link if renewing is None else Renewals(files) if renewing else never
        )
        with pytest.raises(RuntimeError) as raised:
            _ask(method, make_blobs(files, time), _link(files), part, renew)
        errors.append(raised.value)
    for method in METHODS:
        # A file given up at its fifth failure, then a stop at the tenth.
        time, files = _made()
        for n in range(1, 11):
            files.fail(n)
        blobs = make_blobs(files, time)
        for _ in range(2):
            with pytest.raises(RuntimeError) as raised:
                _ask(method, blobs, _link(files), part)
            errors.append(raised.value)
        # A request the transport cannot send, its words the whole link.
        time, files = _made()
        files.fail(1, Unsendable(f"{method} {files.link(RECORD, FILE)}: not sent"))
        with pytest.raises(RuntimeError) as raised:
            _ask(method, make_blobs(files, time), _link(files), part)
        errors.append(raised.value)
    for changing in (_changing_412, _changing_206, _changing_200):
        time, files = _made(md5=False)
        with pytest.raises(RuntimeError) as raised:
            changing(files, time).download(_link(files), part, ABOUT, never)
        errors.append(raised.value)
    return errors


def test_no_error_or_log_of_a_blob_carries_its_link(  # [link]
    store: Store, part: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    blob_errors = _blob_errors(part)
    api_errors = _api_errors(store)

    assert {type(error) for error in blob_errors} == {BlobError, FailuresInARow}
    assert {type(error).__name__ for error in api_errors} >= {
        "NotFound",
        "Refused",
        "UnexpectedAnswer",
        "FailuresInARow",
    }
    for error in blob_errors:
        assert str(error).startswith(("HEAD " + HOST + ": ", "GET " + HOST + ": "))
        assert str(error).endswith(f", {ABOUT}")
    for error in [*blob_errors, *api_errors]:
        for text in (str(error), repr(error)):
            for secret in (SIGNATURE, "sig=", "?", "/files/"):
                assert secret not in text
        assert error.__cause__ is None
        assert error.__context__ is None or error.__suppress_context__
    assert caplog.records
    logged = [record.getMessage() for record in caplog.records]
    assert any(line.startswith(f"GET {HOST}: ") for line in logged)
    for text in [*logged, caplog.text]:
        for secret in (SIGNATURE, "sig=", "?", "/files/"):
            assert secret not in text


def test_the_key_is_never_sent_to_the_file_store(store: Store, part: Path) -> None:
    # [link]
    time = FakeTime()
    files = FakeBlobs(time)
    files.put(RECORD, FILE, CONTENT)
    files.put(RECORD, file_id(8), b"another made-up blob")
    nzgd = FakeNzgd(
        [
            record(
                RECORD,
                files=[
                    file_entry(FILE, "made-up.pdf"),
                    file_entry(file_id(8), "made-up.xls"),
                ],
            )
        ],
        blobs=files,
    )
    site = FakeSite(nzgd, files)
    api = NzgdApi(
        site, KEY, Limiter(store, clock=time.clock, sleep=time.sleep), sleep=time.sleep
    )
    blobs = make_blobs(site, time)
    files.cut(2, CUT)  # the first download: resumed, with its two headers

    for linked in api.files(RECORD):
        blobs.head(linked.link, ABOUT, never)
        blobs.download(linked.link, part, ABOUT, never)

    assert len(files.requests) == 5
    for request in files.requests:
        assert KEY_HEADER.lower() not in {name.lower() for name in request.headers}
        assert KEY not in str(request)
    assert [request.headers[KEY_HEADER] for request in nzgd.requests] == [KEY]
    with pytest.raises(AssertionError, match="key"):
        files.open("GET", files.link(RECORD, FILE), {KEY_HEADER: KEY}, 1.0)


# The made-up file store itself.


def test_the_made_up_file_store_answers_as_azure(part: Path) -> None:
    time, files = _made()
    link = files.link(RECORD, FILE)
    length = len(CONTENT)

    with files.open("GET", link, {"Range": "bytes=10-", "If-Match": '"0x0"'}, 1.0) as a:
        assert a.status == 412
    with files.open(
        "GET", link, {"Range": f"bytes={length}-", "If-Match": _etag(files)}, 1.0
    ) as a:
        assert a.status == 416
    with files.open(
        "GET", link, {"Range": "bytes=10-", "If-Match": _etag(files)}, 1.0
    ) as a:
        assert a.status == 206
        assert a.headers["content-range"] == f"bytes 10-{length - 1}/{length}"
        assert "content-md5" not in a.headers
        assert a.read() == CONTENT[10:]
    with files.open("HEAD", link, {}, 1.0) as a:
        assert (a.status, a.read()) == (200, b"")
    with files.open("GET", link.replace(SIGNATURE, "Another"), {}, 1.0) as a:
        assert a.status == 403
    time.now += 300.0
    with files.open("GET", link, {}, 1.0) as a:
        assert a.status == 200
    time.now += 0.5
    with files.open("GET", link, {}, 1.0) as a:
        assert a.status == 403
    with pytest.raises(AssertionError):
        files.open("HEAD", link, {"Range": "bytes=10-", "If-Match": "x"}, 1.0)
    with pytest.raises(AssertionError):
        files.open("GET", link, {"Range": "bytes=10-"}, 1.0)


def test_the_made_up_files_route_gives_each_files_link(store: Store) -> None:
    time = FakeTime()
    files = FakeBlobs(time)
    nzgd = FakeNzgd([record(RECORD, files=[file_entry(FILE, "made-up.pdf")])])

    with pytest.raises(AssertionError, match="file store"):
        make_api(nzgd, store, time).files(RECORD)

    nzgd.blobs = files
    got = make_api(nzgd, store, time).files(RECORD)
    assert got == [
        LinkedFile(FILE, "made-up.pdf", SignedLink(files.link(RECORD, FILE)))
    ]
    with pytest.raises(NotFound):
        make_api(nzgd, store, time).files(RECORD + 1)


# A link on the API's own host (found by a security review).


@pytest.mark.parametrize(
    "netloc", ["api.nzgd.org.nz", "API.NZGD.org.nz", "api.nzgd.org.nz:443"]
)
@pytest.mark.parametrize("method", METHODS)
def test_a_link_on_the_api_s_own_host_is_that_file_s_failure_and_not_asked(
    method: str, netloc: str, part: Path
) -> None:
    time, files = _made()
    blobs = make_blobs(files, time)
    link = SignedLink(f"https://{netloc}/v1/Investigation/{RECORD}?sig={SIGNATURE}")

    with pytest.raises(BlobError) as raised:
        _ask(method, blobs, link, part)

    words = str(raised.value)
    assert "the link names the API's own host" in words
    assert words.endswith(ABOUT)
    for secret in (SIGNATURE, "sig=", "?", "/v1/"):
        assert secret not in words
    assert files.requests == []
    assert time.sleeps == []
    assert not part.exists()


@pytest.mark.parametrize("method", METHODS)
def test_a_renewed_link_on_the_api_s_own_host_is_not_asked(
    method: str, part: Path
) -> None:
    time, files = _made()
    files.answer(1, 403)
    blobs = make_blobs(files, time)

    def renew() -> SignedLink:
        return SignedLink(f"https://api.nzgd.org.nz/v1/x?sig={SIGNATURE}")

    with pytest.raises(BlobError, match="the link names the API's own host"):
        _ask(method, blobs, _link(files), part, renew)

    assert len(files.requests) == 1


# The disk of staging (found by a security review).

BIG = 10**18
"""An announced length no disk has free."""


def test_a_blob_longer_than_the_disk_has_free_is_not_fetched(part: Path) -> None:
    time, files = _made()
    files.answer(1, 200, {"Content-Length": str(BIG), "ETag": _etag(files)}, b"abc")

    with pytest.raises(BlobError) as raised:
        make_blobs(files, time).download(_link(files), part, ABOUT, never)

    words = str(raised.value)
    assert f"200 of {BIG} bytes" in words
    assert "more than the disk of staging has free, less a reserve of 1 GiB" in words
    assert words.endswith(ABOUT)
    assert not part.exists()
    assert len(files.requests) == 1


@pytest.mark.parametrize(("spare", "fetched"), [(0, True), (-1, False)])
def test_the_reserve_of_the_disk_is_one_gib(
    part: Path, monkeypatch: pytest.MonkeyPatch, spare: int, fetched: bool
) -> None:
    time, files = _made()
    real = shutil.disk_usage

    def usage(path: Any) -> Any:
        assert Path(path) == part.parent
        found = real(path)
        return type(found)(found.total, found.used, len(CONTENT) + 2**30 + spare)

    monkeypatch.setattr(shutil, "disk_usage", usage)
    blobs = make_blobs(files, time)

    if fetched:
        assert blobs.download(_link(files), part, ABOUT, never).bytes == len(CONTENT)
    else:
        with pytest.raises(BlobError, match="less a reserve of 1 GiB"):
            blobs.download(_link(files), part, ABOUT, never)


def test_a_body_is_never_written_past_its_announced_length(part: Path) -> None:
    time, files = _made()
    headers = {"Content-Length": "10", "ETag": _etag(files)}
    files.answer(1, 200, headers, CONTENT)

    got = make_blobs(files, time).download(_link(files), part, ABOUT, never)

    assert got.bytes == 10
    assert part.read_bytes() == CONTENT[:10]


# Numbers of more than 20 digits in a header (found by a security review).


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("digits", [21, 5000])
def test_a_content_length_of_more_than_20_digits_is_an_answer_not_expected(
    method: str, digits: int, part: Path
) -> None:
    time, files = _made()
    files.answer(1, 200, {"Content-Length": "9" * digits, "ETag": _etag(files)}, b"x")

    with pytest.raises(BlobError) as raised:
        _ask(method, make_blobs(files, time), _link(files), part)

    words = str(raised.value)
    assert "200 with a content-length of more than 20 digits" in words
    assert "not an answer expected" in words
    assert len(words) < 300


def test_a_content_length_of_20_digits_is_read(part: Path) -> None:
    time, files = _made()
    files.answer(1, 200, {"Content-Length": "9" * 20, "ETag": _etag(files)}, b"x")

    with pytest.raises(BlobError, match="more than the disk of staging has free"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)


def test_a_206_of_a_content_range_of_5000_digits_is_another_range(part: Path) -> None:
    time, files = _made()
    files.cut(1, CUT)
    files.answer(
        2,
        206,
        {
            "Content-Length": "1",
            "Content-Range": f"bytes {CUT}-{'9' * 5000}/{'9' * 5000}",
            "ETag": _etag(files),
        },
        b"x",
    )

    with pytest.raises(BlobError, match="206 of another range than asked for"):
        make_blobs(files, time).download(_link(files), part, ABOUT, never)


def test_a_download_is_noted_as_fetched_by_its_own_fields_and_a_time() -> None:
    # Phase FETCH notes a download as Fetched(**asdict(downloaded), at=...).
    got = Downloaded(7, "ab" * 32, '"etag"', True)

    assert Fetched(**dataclasses.asdict(got), at="2026-12-04T00:00:00Z") == Fetched(
        7, "ab" * 32, '"etag"', True, "2026-12-04T00:00:00Z"
    )
    assert [field.name for field in dataclasses.fields(Downloaded)] == [
        field.name for field in dataclasses.fields(Fetched)
    ][:-1]


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("host", ["other.invalid", f"{HOST}:8443", f"{HOST}.invalid"])
@pytest.mark.parametrize("renewed", [False, True])
def test_only_the_file_store_is_contacted(
    method: str, host: str, renewed: bool, part: Path
) -> None:
    time, files = _made()
    other = SignedLink(f"https://{host}/document?sig={SIGNATURE}")
    if renewed:
        files.answer(1, 403)
    first = _link(files) if renewed else other
    with pytest.raises(SyncStop, match="not a standard address of Azure") as refusal:
        _ask(method, make_blobs(files, time), first, part, lambda: other)
    assert len(files.requests) == int(renewed)
    assert str(refusal.value).startswith(f"{method} {host}: ")
    assert "port 443" in str(refusal.value)
    assert "no request was sent to it" in str(refusal.value)
    assert "docs/tasks/adapt-to-an-api-change.md" in str(refusal.value)
    assert SIGNATURE not in str(refusal.value)
    assert "/document" not in str(refusal.value)
    assert not part.exists()


class _Spelled:
    """Pass each request to the made-up file store, with its host as it is there."""

    def __init__(self, files: FakeBlobs) -> None:
        self.files = files
        self.urls: list[str] = []

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        self.urls.append(url)
        parts = urlsplit(url)
        same = parts._replace(netloc=HOST).geturl()
        return self.files.open(method, same, headers, timeout)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("host", [f"{HOST}:443", HOST.upper()])
def test_the_file_store_with_port_443_or_in_upper_case_is_asked(
    method: str, host: str, part: Path
) -> None:
    time, files = _made()
    link = SignedLink(_link(files).reveal().replace(HOST, host, 1))
    assert urlsplit(link.reveal()).netloc == host
    spelled = _Spelled(files)
    _ask(method, Blobs(spelled, sleep=time.sleep), link, part)
    assert [urlsplit(url).netloc for url in spelled.urls] == [host]
    assert [request.method for request in files.requests] == [method]
