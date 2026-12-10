"""A made-up Azure file store, so that no test of the sync touches the network.

:class:`FakeBlobs` is a transport (``geotech_extract.sync.transport.Transport``)
for the host :data:`HOST` that answers as Azure's blob storage does, from
blobs a test puts with :meth:`FakeBlobs.put`:

- A blob is asked for by a signed link that :meth:`FakeBlobs.link` makes,
  ``https://<HOST>/files/<record>/<file id>?sv=..&se=<end>&sr=b&sp=r
  &sig=<SIGNATURE>``, good for :data:`LIFE` seconds of the made-up clock.
  A link past its time, or with another signature: 403.
- ``HEAD``: 200 with ``content-length``, ``etag`` and, for a blob put with
  ``md5=True``, ``content-md5`` (base64); no body. 404 for a blob it does
  not have.
- ``GET``: the same 200, with the blob as its body. With ``Range:
  bytes=<start>-`` and ``If-Match: <etag>``: 412 if the blob's ETag is no
  longer that; else 206 with ``content-range: bytes <start>-<last>/<length>``
  and the rest of the blob from ``start`` (no ``content-md5``, as Azure); 416
  if ``start`` is not inside the blob.

It records every request, and can be told to answer the n-th request (from
1, counting every request it was given) with a status, headers and body of
the test's choosing (:meth:`FakeBlobs.answer`), to raise
(:meth:`FakeBlobs.fail`), or to break the n-th answer's body off after a
number of bytes (:meth:`FakeBlobs.cut`). The words of what it raises hold
the whole link, signature and all: the worst a transport could do, so that
a test sees whether they are passed on. A request it does not understand
(another method, host or path, a header but ``Range`` and ``If-Match`` on a
``GET``, any header on a ``HEAD``) raises ``AssertionError``: that is a
mistake of the client, not an answer. So does a request that carries the
API's key header: the key is never sent to the file store. When the
client of the file store (``geotech_extract/sync/blobs.py``) learns a new
header, teach the fake the same, in :meth:`FakeBlobs.open`.

:class:`FakeSite` is the one transport a command is given: the made-up API
and the made-up file store, by host.
"""

import base64
import contextlib
import hashlib
import io
import re
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from geotech_extract.sync.blobs import Blobs
from geotech_extract.sync.transport import (
    BASE_URL,
    KEY_HEADER,
    Response,
    Transport,
    TransportError,
)
from tests.sync.fake_api import FakeNzgd, FakeResponse, FakeTime, Request

HOST = "madeup.blob.core.windows.net"
"""The host of the made-up file store."""

SIGNATURE = "MadeUpSignature0123"
"""The signature of every link the made-up file store makes."""

LIFE = 300.0
"""How long a link is good for, in seconds of the made-up clock."""

UNASKABLE_NETLOCS = [
    # Netlocs of kinds that the standard library refuses to send, found when
    # the sync was reviewed.
    "madeup.t%20es7t",
    "Jma%de$up.Mtest",
    "m;adeup&%c00.test",
    "m%c00adeup.t%eFst",
    "ma(deup%B0A\\.test",
    "Hm%2%Fadeup.te/st",
    "ma%deup%I20.teRst",
    "A(ma%deup.test7",
    "m%ad^eup.tEesat",
    "ma%deup.te+st,",
    "ma%deup.test",
    "ma%deuJp_.tesNt",
    "ma%deu+p.te+st",
    "\\ma%deup.te_st",
    "madeup.t.es%b20t",
    "madeu%d40p).test",
    "ma%de/up.te&st",
    "ma%deu!p.test%40",
    # And other forms that are not a plain host with a port from 1 to 65535.
    f"u:p@{HOST}",
    f"u@{HOST}",
    f"sig={SIGNATURE}@{HOST}",
    f"a@b@{HOST}",
    "made%0Aup.test",
    "made%20up.test",
    "made%00up.test",
    "made%2Fup.test",
    "madeup.test\\c\\MadeUpBlob.pdf",
    "madeup.test;x",
    "madeup.test:0",
    "madeup.test:",
    "madeup.test:65536",
    "madeup.test:123456",
    f"madeup.test:sig={SIGNATURE}",
    "[v1.x]",
    "[madeup",
    "[::1%eth0]",
    "[abc]",
    "[1:2:3:4:5:6:7:8:9]",
    "-madeup.test",
    "madeup-.test",
    "madeup..test",
    "madeup.test.",
    "a" * 64 + ".test",
    ".".join(["a" * 63] * 4),
    "",
]
"""Netlocs of links that cannot be asked for: each a kind that the standard
library refuses to send (found when the sync was reviewed), or another form
than a host name or an address with a port from 1 to 65535."""

_BLOB_PATH = re.compile(r"/files/([0-9]+)/([^/]+)")
_RANGE = re.compile(r"bytes=([0-9]+)-")
_RESUMED = {"range", "if-match"}


def md5_text(content: bytes) -> str:
    """Write the MD5 of some bytes as ``Content-MD5`` does: base64."""
    return base64.b64encode(
        hashlib.md5(content, usedforsecurity=False).digest()
    ).decode()


@dataclass(frozen=True)
class Blob:
    """A blob the made-up file store holds.

    Parameters
    ----------
    content : bytes
        Its bytes.
    etag : str
        Its ETag, quoted as Azure gives it; another at each put.
    md5 : str or None
        Its ``Content-MD5``; None if it has none (a PDF's).
    """

    content: bytes
    etag: str
    md5: str | None


class CutResponse:
    """An answer whose body breaks off after a number of bytes.

    Parameters
    ----------
    answer : FakeResponse
        The answer as it would have been.
    after : int
        How many bytes of its body are read before it breaks off.
    words : str
        The words of the ``TransportError`` it raises then.
    """

    def __init__(self, answer: FakeResponse, after: int, words: str) -> None:
        self.status = answer.status
        self.headers = answer.headers
        self._stream = io.BytesIO(answer.body[:after])
        self._words = words

    def read(self, size: int = -1) -> bytes:
        """Read the body, up to the cut; past it, raise ``TransportError``."""
        chunk = self._stream.read(size)
        if not chunk:
            raise TransportError(self._words)
        return chunk


class FakeBlobs:
    """A transport that answers as Azure's blob storage does, from made-up blobs.

    Parameters
    ----------
    time : FakeTime
        The made-up clock, against which a link's time runs out.
    """

    def __init__(self, time: FakeTime) -> None:
        self.time = time
        self.blobs: dict[tuple[int, str], Blob] = {}
        self.requests: list[Request] = []
        self._scripted: dict[int, FakeResponse | BaseException | None] = {}
        self._cuts: dict[int, int] = {}
        self._puts = 0

    def put(
        self, record_id: int, file_id: str, content: bytes, *, md5: bool = True
    ) -> Blob:
        """Hold a blob for a record's file, in place of any before it."""
        self._puts += 1
        blob = Blob(
            content, f'"0x8DD{self._puts:013X}"', md5_text(content) if md5 else None
        )
        self.blobs[(record_id, file_id)] = blob
        return blob

    def remove(self, record_id: int, file_id: str) -> None:
        """Hold the blob of a record's file no more."""
        del self.blobs[(record_id, file_id)]

    def link(self, record_id: int, file_id: str) -> str:
        """Make a signed link to the blob of a record's file, good for LIFE s."""
        end = self.time.now + LIFE
        return (
            f"https://{HOST}/files/{record_id}/{file_id}"
            f"?sv=2025-01-05&se={end!r}&sr=b&sp=r&sig={SIGNATURE}"
        )

    def answer(
        self,
        n: int,
        status: int,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
    ) -> None:
        """Answer the n-th request (from 1) with this, whatever it asks."""
        lowered = {name.lower(): value for name, value in (headers or {}).items()}
        self._scripted[n] = FakeResponse(status, lowered, body)

    def fail(self, n: int, error: BaseException | None = None) -> None:
        """Raise at the n-th request (from 1); by default a TransportError."""
        self._scripted[n] = error

    def cut(self, n: int, after: int) -> None:
        """Break the body of the n-th answer (from 1) off after ``after`` bytes."""
        self._cuts[n] = after

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        """Answer a request (``Transport.open``)."""
        self.requests.append(Request(method, url, dict(headers), timeout))
        n = len(self.requests)
        given = {name.lower(): value for name, value in headers.items()}
        assert KEY_HEADER.lower() not in given, "the key was sent to the file store"
        assert not given or (method == "GET" and set(given) == _RESUMED), (
            f"a {method} the file store is not sent: headers {sorted(given)}"
        )
        # The words of a made-up failure hold the whole link: the worst case.
        words = f"{method} {url}: no answer (made up)"
        if n in self._scripted:
            scripted = self._scripted.pop(n)
            if scripted is None or isinstance(scripted, BaseException):
                raise scripted or TransportError(words)
            answer = scripted
        else:
            answer = self._answer(method, url, given)
        after = self._cuts.pop(n, None)
        if after is not None:
            return contextlib.nullcontext(
                CutResponse(answer, after, f"{words}, while reading")
            )
        return contextlib.nullcontext(answer)

    def _answer(self, method: str, url: str, given: Mapping[str, str]) -> FakeResponse:
        assert method in ("HEAD", "GET"), (
            f"the made-up file store is only read: {method}"
        )
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc) == ("https", HOST), url
        match = _BLOB_PATH.fullmatch(parts.path)
        assert match is not None, f"the made-up file store has no {parts.path}"
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        if query.get("sig") != SIGNATURE or float(query["se"]) < self.time.now:
            return FakeResponse(
                403,
                {"content-type": "application/xml"},
                b"<Error><Code>AuthenticationFailed</Code></Error>",
            )
        blob = self.blobs.get((int(match[1]), match[2]))
        if blob is None:
            return FakeResponse(
                404,
                {"content-type": "application/xml"},
                b"<Error><Code>BlobNotFound</Code></Error>",
            )
        length = len(blob.content)
        headers = {
            "content-type": "application/octet-stream",
            "content-length": str(length),
            "etag": blob.etag,
            "last-modified": "Fri, 22 Nov 2024 01:02:03 GMT",
        }
        if method == "HEAD":
            return FakeResponse(
                200, headers | ({"content-md5": blob.md5} if blob.md5 else {})
            )
        if not given:
            return FakeResponse(
                200,
                headers | ({"content-md5": blob.md5} if blob.md5 else {}),
                blob.content,
            )
        if given["if-match"] != blob.etag:
            return FakeResponse(412, {"content-type": "application/xml"})
        asked = _RANGE.fullmatch(given["range"])
        assert asked is not None, f"a range the file store is not asked: {given}"
        start = int(asked[1])
        if start >= length:
            return FakeResponse(416, {"content-range": f"bytes */{length}"})
        return FakeResponse(
            206,
            headers
            | {
                "content-length": str(length - start),
                "content-range": f"bytes {start}-{length - 1}/{length}",
            },
            blob.content[start:],
        )


class FakeSite:
    """The made-up API and the made-up file store, as one transport, by host.

    Parameters
    ----------
    nzgd : FakeNzgd
        The made-up API, for its host.
    blobs : FakeBlobs
        The made-up file store, for :data:`HOST`.
    """

    def __init__(self, nzgd: FakeNzgd, blobs: FakeBlobs) -> None:
        self.nzgd = nzgd
        self.blobs = blobs

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        """Send a request to the one of the two whose host it names."""
        host = urlsplit(url).netloc
        if host == urlsplit(BASE_URL).netloc:
            return self.nzgd.open(method, url, headers, timeout)
        assert host == HOST, f"the made-up site has no host {host}"
        return self.blobs.open(method, url, headers, timeout)


def make_blobs(transport: Transport, time: FakeTime) -> Blobs:
    """Make the blobs' client of a made-up transport, sleeping on the made-up clock."""
    return Blobs(transport, sleep=time.sleep)
