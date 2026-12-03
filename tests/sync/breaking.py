"""A made-up site some of whose records fail for good, one way or another.

:class:`Breaking` wraps a transport (the made-up site of a test) and answers
for itself the requests about the records it is told are broken:

- ``links``: the API's route of a record's links (``GET
  <base>/Investigation/<id>/Files``) answers ``500``, gets ``no answer`` (a
  ``TransportError``), answers ``401`` or ``403`` (refused, for that
  record alone), answers ``429 <seconds>`` (slow down, with that
  ``Retry-After``), or cannot be sent (``unsendable``: the transport's
  ``Unsendable``), every time;
- ``blobs``: every request to the file store for a record's blobs (a HEAD,
  a GET) answers ``500``.

``down`` breaks every request for a record's links, of every record: the
whole site down. ``key_refused`` answers every request to the API 403, the
count too: the key refused. Every other request goes to the site it wraps.
Each request is recorded, by method and path.
"""

import contextlib
import re
from collections.abc import Mapping
from contextlib import AbstractContextManager
from urllib.parse import urlsplit

from geotech_extract.sync.client import BASE_URL
from geotech_extract.sync.transport import (
    Response,
    Transport,
    TransportError,
    Unsendable,
)
from tests.sync.fake_api import FakeResponse
from tests.sync.fake_blobs import HOST

_LINKS = re.compile(r".*/Investigation/([0-9]+)/Files")
_BLOB = re.compile(r"/files/([0-9]+)/[^/]+")


class Breaking:
    """The made-up site, with records broken for good.

    Parameters
    ----------
    inner : Transport
        The made-up site.
    """

    def __init__(self, inner: Transport) -> None:
        self.inner = inner
        self.links: dict[int, str] = {}
        self.blobs: set[int] = set()
        self.down = ""
        self.key_refused = False
        self.requests: list[tuple[str, str]] = []

    def links_asked(self, start: int = 0) -> list[int]:
        """The records whose links were asked for, from a request on, in order."""
        found = []
        for _, path in self.requests[start:]:
            match = _LINKS.fullmatch(path)
            if match is not None:
                found.append(int(match[1]))
        return found

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        """Answer a request, for a broken record itself."""
        parts = urlsplit(url)
        self.requests.append((method, parts.path))
        if self.key_refused and parts.netloc == urlsplit(BASE_URL).netloc:
            return contextlib.nullcontext(FakeResponse(403, {}))
        links = _LINKS.fullmatch(parts.path)
        if links is not None:
            how = self.down or self.links.get(int(links[1]))
            if how == "500":
                return contextlib.nullcontext(FakeResponse(500, {}))
            if how == "no answer":
                raise TransportError("made up: no answer for a broken record")
            if how in ("401", "403"):
                return contextlib.nullcontext(FakeResponse(int(how), {}))
            if how is not None and how.startswith("429 "):
                after = how.removeprefix("429 ")
                return contextlib.nullcontext(FakeResponse(429, {"retry-after": after}))
            if how == "unsendable":
                raise Unsendable("made up: a request the transport cannot send")
            assert how is None, how
        blob = _BLOB.fullmatch(parts.path)
        if parts.netloc == HOST and blob is not None and int(blob[1]) in self.blobs:
            return contextlib.nullcontext(FakeResponse(500, {}))
        return self.inner.open(method, url, headers, timeout)
