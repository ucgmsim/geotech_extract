"""Azure's blob storage, asked for one blob by its signed link: a HEAD, a download.

NZGD keeps each file as a blob in Azure's storage, and the API gives a
signed link to each (``NzgdApi.files``), good for a few minutes.
:class:`Blobs` asks for one blob by such a link, through a
:class:`~geotech_extract.sync.transport.Transport`: what it is
(:meth:`Blobs.head`: its length, its ETag and, for most data files but not
for PDFs, its MD5), or its bytes (:meth:`Blobs.download`, into a file the
caller names). These requests go to the file store's host, not the API's:
the API's limiter does not count them, and they carry no key.

A link is checked before it is asked for, the one given and each one
``renew`` gives: visible ASCII only (no white space, control character or
other character, which a request line cannot carry), ``https``, and a host
(with a port that is a number, if it names one). A link that fails is
:class:`BlobError`, at once, without a request and without counting in the
row of failures below: it is that file's failure, not the server's.

What an answer means, to either:

- 200 (or, to a download asked to go on, 206) is the blob. It must name its
  ``Content-Length``, a whole number, and its ``ETag``; else
  :class:`BlobError`.
- 403: the link is refused, most often because its time has run out.
  ``renew`` is called for a new link and the request is asked again with
  it, at once; a download keeps what it has. ``renew`` giving None, or the
  third 403 of one call, is :class:`BlobError`.
- 404: there is no such blob: :class:`BlobError`.
- A 5xx, a 429, or no answer at all, waits 2, 4, 8, ... seconds (at most
  300) and asks again. The tenth such failure in a row of a :class:`Blobs`,
  over all its calls, is :class:`~geotech_extract.sync.errors.SyncStop`: an
  outage, the one stop here. The row ends at an answer had whole: a HEAD's
  200, a download's 200 or 206 read to its end, a 404.
- Any other status is :class:`BlobError`.

A download writes the body into ``part``, a megabyte at a time, and takes
its SHA-256 and MD5 as it writes. A body that ends short of its length, or
breaks off, is a failure of the row: it waits as a 5xx does, then asks for
the rest (``Range: bytes=<have>-``, ``If-Match: <etag>``). A 206 of that
range is added on; a 200 (the range not honoured) or a 412 (the blob has
changed) begins again from nothing, without conditions; a 206 of another
range is :class:`BlobError`. When all of it is there and the 200 gave an
MD5 that ours is not, the download begins again from nothing, once; the
second time it is :class:`BlobError`.

A request carries no header but ``Range`` and ``If-Match``, on a request
for the rest. The words of every error and log line are
``<METHOD> <host>: <status or kind>, <about>``, ``about`` being the
caller's words for the file (``record 12, file <id>``); a log line may add
what is done next. They hold no path and no query, for the link's query is
a secret (``client.SignedLink``) and its path names the file; so the words
of a ``TransportError``, which hold the path, are never passed on. An error
is raised outside the handling of any other, so that a traceback shows no
other.
"""

import base64
import hashlib
import logging
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit

from geotech_extract.sync.client import SignedLink
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.transport import Response, Transport, TransportError

_log = logging.getLogger(__name__)

_READ_BYTES = 2**20
"""How much of a body is read at a time, at most."""
_MOST_FAILURES = 10
"""The failure in a row that stops a :class:`Blobs`."""
_LONGEST_BACKOFF = 300.0
"""The longest wait after a failure, in seconds."""
_MOST_REFUSALS = 3
"""The 403 of one call that ends it."""
_MOST_MD5_DIFFERENCES = 2
"""The MD5 that differs, in one download, that ends it."""


class BlobError(RuntimeError):
    """Raised when this one blob cannot be had now; its words say why. Not a stop."""


@dataclass(frozen=True)
class BlobHead:
    """What a HEAD tells of a blob.

    Attributes
    ----------
    length : int
        Its length, in bytes.
    etag : str
        Its ETag, as given.
    md5 : str or None
        Its MD5, as ``Content-MD5`` gives it (base64); None if not given.
    """

    length: int
    etag: str
    md5: str | None


@dataclass(frozen=True)
class Downloaded:
    """A blob downloaded whole.

    Attributes
    ----------
    bytes : int
        Its length, in bytes.
    sha256 : str
        The SHA-256 of what was written, 64 small hexadecimal digits.
    etag : str
        Its ETag, as given.
    md5_checked : bool
        Whether the blob gave an MD5, which what was written has.
    """

    bytes: int
    sha256: str
    etag: str
    md5_checked: bool


Renew = Callable[[], SignedLink | None]
"""Gives a new link for the same file; None if none is left."""


def md5_of(path: Path) -> str:
    """Take a file's MD5 as ``Content-MD5`` writes it.

    Parameters
    ----------
    path : Path
        The file.

    Returns
    -------
    str
        The MD5 of its bytes, in base64.
    """
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as file:
        while chunk := file.read(_READ_BYTES):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode("ascii")


def _visible_ascii(text: str) -> bool:
    """Tell whether a text holds visible ASCII characters only (``!`` to ``~``).

    Parameters
    ----------
    text : str
        Any text.

    Returns
    -------
    bool
        False if it holds white space, a control character or a character
        that is not ASCII.
    """
    return all("!" <= character <= "~" for character in text)


def _askable(url: str) -> bool:
    """Tell whether a link can be asked for at all.

    Parameters
    ----------
    url : str
        The link.

    Returns
    -------
    bool
        True if it is visible ASCII only (a request line cannot carry white
        space, a control character or other characters), is ``https``, and
        names a host, with a port that is a number if it names one.
    """
    if not _visible_ascii(url):
        return False
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a port not a number
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname)


def _host_of(url: str) -> str:
    """Name a link's host, for the words of an error or a log line.

    Parameters
    ----------
    url : str
        The link.

    Returns
    -------
    str
        Its host (with its port, without a user), or ``no host`` if it names
        none that can be read and written as it is.
    """
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        return "no host"
    host = netloc.rpartition("@")[2]
    return host if host and _visible_ascii(host) else "no host"


def _whole_number(text: str | None) -> int | None:
    """Read a header that gives a number of bytes.

    Parameters
    ----------
    text : str or None
        The header, if any.

    Returns
    -------
    int or None
        Its number, if it is ASCII digits; None if it is anything else.
    """
    text = (text or "").strip()
    if text.isascii() and text.isdigit():
        return int(text)
    return None


class _Row:
    """The failures in a row of a :class:`Blobs`, over all its calls.

    Parameters
    ----------
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    """

    def __init__(self, sleep: Callable[[float], None]) -> None:
        """Begin with none.

        Parameters
        ----------
        sleep : Callable[[float], None]
            Sleeps a number of seconds.
        """
        self._sleep = sleep
        self._failures = 0

    def end(self) -> None:
        """End the row: an answer was had whole."""
        self._failures = 0

    def failed(self, say: Callable[[str], str], kind: str) -> None:
        """Wait after a failure, or stop at the tenth in a row.

        Parameters
        ----------
        say : Callable[[str], str]
            Words a status or a kind of failure as the request's error.
        kind : str
            What became of the request: its status, or the kind of failure.

        Raises
        ------
        SyncStop
            At the tenth failure in a row.
        """
        self._failures += 1
        if self._failures >= _MOST_FAILURES:
            raise SyncStop(say(f"{kind} ({self._failures} failures in a row)"))
        delay = min(2.0**self._failures, _LONGEST_BACKOFF)
        _log.warning(
            "%s; asking again in %.0f s (failure %d in a row)",
            say(kind),
            delay,
            self._failures,
        )
        self._sleep(delay)


class _Call:
    """One call of a :class:`Blobs`: its request, its link as renewed, its 403s.

    Parameters
    ----------
    row : _Row
        The failures in a row of the :class:`Blobs`.
    method : str
        The request's method.
    link : SignedLink
        The link to the blob.
    about : str
        The caller's words for the file.
    renew : Renew
        Gives a new link for the same file.
    """

    def __init__(
        self, row: _Row, method: str, link: SignedLink, about: str, renew: Renew
    ) -> None:
        """Begin a call.

        Parameters
        ----------
        row : _Row
            The failures in a row of the :class:`Blobs`.
        method : str
            The request's method.
        link : SignedLink
            The link to the blob.
        about : str
            The caller's words for the file.
        renew : Renew
            Gives a new link for the same file.

        Raises
        ------
        BlobError
            If the link cannot be asked for (see :meth:`_check`).
        """
        self._row = row
        self.method = method
        self.link = link
        self._about = about
        self._renew = renew
        self._refusals = 0
        self._check()

    def _check(self) -> None:
        """Refuse a link that cannot be asked for, before any request.

        Such a link would fail as no answer every time, and the tenth would
        stop the run at the same file each time: it is this file's failure,
        not the server's, and is not counted in the row.

        Raises
        ------
        BlobError
            If the link is not visible ASCII only, not ``https``, or names
            no host (or a port that is not a number). Its words name the
            host, or ``no host``, and nothing else of the link.
        """
        if not _askable(self.link.reveal()):
            raise BlobError(self.say("the link cannot be asked for"))

    def say(self, kind: str) -> str:
        """Word what became of the request.

        Parameters
        ----------
        kind : str
            Its status, or the kind of failure, and what that means.

        Returns
        -------
        str
            ``<METHOD> <host>: <kind>, <about>``: the link's host only, or
            ``no host``.
        """
        return f"{self.method} {_host_of(self.link.reveal())}: {kind}, {self._about}"

    def failed(self, kind: str) -> None:
        """Wait after a failure, or stop at the tenth in a row of the :class:`Blobs`.

        Parameters
        ----------
        kind : str
            The status, or the kind of failure.

        Raises
        ------
        SyncStop
            At the tenth failure in a row.
        """
        self._row.failed(self.say, kind)

    def whole(self, status: int, headers: Mapping[str, str]) -> tuple[int, str]:
        """Read the length and the ETag of a 200 or 206.

        Parameters
        ----------
        status : int
            The answer's status.
        headers : Mapping[str, str]
            Its headers, their names in small letters.

        Returns
        -------
        tuple[int, str]
            Its ``Content-Length`` and its ``ETag``.

        Raises
        ------
        BlobError
            If it has no ``Content-Length`` that is a whole number, or no
            ``ETag``.
        """
        length = _whole_number(headers.get("content-length"))
        if length is None:
            raise BlobError(self.say(f"{status} without content-length"))
        etag = headers.get("etag")
        if not etag:
            raise BlobError(self.say(f"{status} without etag"))
        return length, etag

    def answered(self, status: int) -> None:
        """Take an answer that is not the blob: renew the link, wait, or give up.

        Parameters
        ----------
        status : int
            The answer's status: neither a 200 nor a 206.

        Raises
        ------
        BlobError
            For a 404, the third 403 of the call, a 403 without a new link,
            or a status not expected.
        SyncStop
            At the tenth failure in a row (a 5xx, a 429) of the
            :class:`Blobs`.
        """
        if status == 403:
            self._refused()
        elif status == 429 or 500 <= status <= 599:
            self.failed(str(status))
        elif status == 404:
            self._row.end()
            raise BlobError(self.say("404 (no such blob)"))
        else:
            raise BlobError(self.say(f"{status} (not an answer expected)"))

    def _refused(self) -> None:
        """Ask for a new link after a 403, or give up at the third.

        Raises
        ------
        BlobError
            At the third 403 of the call, if no new link is had, or if the
            new link cannot be asked for.
        """
        self._refusals += 1
        if self._refusals >= _MOST_REFUSALS:
            raise BlobError(self.say(f"403 (refused {self._refusals} times)"))
        _log.info("%s; asking for a new link", self.say("403"))
        link = self._renew()
        if link is None:
            raise BlobError(self.say("403 (and no new link)"))
        self.link = link
        self._check()


class _Body:
    """A blob as a download writes it into ``part``.

    What the 200 that began it said (the blob's length, ETag and MD5) and
    what of it is written, with the hashes of that. While it has an ETag, the
    next request asks for the rest of it; without one, for all of it.

    Parameters
    ----------
    path : Path
        The file it is written into.
    """

    def __init__(self, path: Path) -> None:
        """Name the file; nothing is made yet.

        Parameters
        ----------
        path : Path
            The file it is written into.
        """
        self._path = path
        self._file: BinaryIO | None = None
        self.length = 0
        self.etag: str | None = None
        self.md5: str | None = None
        self.have = 0
        self._sha256 = hashlib.sha256()
        self._md5 = hashlib.md5(usedforsecurity=False)

    def rest(self) -> dict[str, str]:
        """Give the headers of the next request.

        Returns
        -------
        dict[str, str]
            ``Range`` from what is had and ``If-Match`` the ETag, while there
            is a body to go on with; else none.
        """
        if self.etag is None:
            return {}
        return {"Range": f"bytes={self.have}-", "If-Match": self.etag}

    def content_range(self) -> str:
        """Give the ``Content-Range`` of the rest, as a 206 must name it.

        Returns
        -------
        str
            ``bytes <have>-<length - 1>/<length>``.
        """
        return f"bytes {self.have}-{self.length - 1}/{self.length}"

    def begin(self, length: int, etag: str, md5: str | None) -> None:
        """Begin from nothing: the file made new at the first call, cut after.

        Whatever was at the file's name before (a file, a link) is removed,
        a link never followed, so that nothing else is written through it.

        Parameters
        ----------
        length : int
            The blob's length, as the 200 gives it.
        etag : str
            Its ETag.
        md5 : str or None
            Its MD5, if the 200 gives one.
        """
        if self._file is None:
            self._path.unlink(missing_ok=True)
            self._file = self._path.open("xb")
        else:
            self._file.seek(0)
            self._file.truncate()
        self.length, self.etag, self.md5 = length, etag, md5
        self.have = 0
        self._sha256 = hashlib.sha256()
        self._md5 = hashlib.md5(usedforsecurity=False)

    def take(self, answer: Response) -> bool:
        """Write the body of an answer until the blob's length is had.

        Parameters
        ----------
        answer : Response
            The answer: a 200 or 206 of this body.

        Returns
        -------
        bool
            True if all of the blob is written; False if the body ended
            short of it.

        Raises
        ------
        TransportError
            If the body broke off; what was read before is written.
        """
        assert self._file is not None, "begin() first"
        while self.have < self.length:
            chunk = answer.read(min(_READ_BYTES, self.length - self.have))
            if not chunk:
                return False
            self._file.write(chunk)
            self._sha256.update(chunk)
            self._md5.update(chunk)
            self.have += len(chunk)
        return True

    def md5_differs(self) -> bool:
        """Tell whether the blob gave an MD5 that what is written does not have.

        Returns
        -------
        bool
            True if it differs; False if it is the same, or none was given.
        """
        written = base64.b64encode(self._md5.digest()).decode("ascii")
        return self.md5 is not None and written != self.md5

    def finish(self) -> Downloaded:
        """Flush the file to disk and close it: all of the blob is written.

        Returns
        -------
        Downloaded
            What was written.
        """
        assert self._file is not None and self.etag is not None, "begin() first"
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()
        return Downloaded(
            self.have, self._sha256.hexdigest(), self.etag, self.md5 is not None
        )

    def close(self) -> None:
        """Close the file, if it was made."""
        if self._file is not None:
            self._file.close()


class Blobs:
    """Azure's blob storage, asked for one blob at a time by its signed link.

    Parameters
    ----------
    transport : Transport
        What sends the requests.
    sleep : Callable[[float], None]
        Sleeps a number of seconds, after a failure.
    timeout : float
        How long to wait for the server at each step of a request, in
        seconds.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 300.0,
    ) -> None:
        """Make the client of the file store.

        Parameters
        ----------
        transport : Transport
            What sends the requests.
        sleep : Callable[[float], None]
            Sleeps a number of seconds, after a failure.
        timeout : float
            How long to wait for the server at each step, in seconds.
        """
        self._transport = transport
        self._timeout = timeout
        self._row = _Row(sleep)

    def head(self, link: SignedLink, about: str, renew: Renew) -> BlobHead:
        """Ask what a blob is, without its bytes (``HEAD``).

        Parameters
        ----------
        link : SignedLink
            The link to the blob.
        about : str
            The file, in words for a person (``record 12, file <id>``).
        renew : Renew
            Gives a new link for the same file, after a 403.

        Returns
        -------
        BlobHead
            Its length, ETag and MD5.

        Raises
        ------
        BlobError
            If the blob cannot be had now (see the module).
        SyncStop
            At the tenth failure in a row of this :class:`Blobs`.
        """
        call = _Call(self._row, "HEAD", link, about, renew)
        while True:
            status = 0
            headers: Mapping[str, str] = {}
            answered = False
            try:
                with self._transport.open(
                    "HEAD", call.link.reveal(), {}, self._timeout
                ) as answer:
                    status = answer.status
                    headers = dict(answer.headers)
                    answered = True
            except TransportError:
                pass
            if not answered:
                call.failed("no answer")
                continue
            _log.debug("%s", call.say(str(status)))
            if status == 200:
                self._row.end()
                length, etag = call.whole(status, headers)
                return BlobHead(length, etag, headers.get("content-md5") or None)
            call.answered(status)

    def download(
        self, link: SignedLink, part: Path, about: str, renew: Renew
    ) -> Downloaded:
        """Download a blob into a file, whole (``GET``).

        ``part`` is made when the first 200 arrives (whatever was at its
        name is removed first, a link never followed), and is cut to nothing
        when a later 200 begins again. Once all of the blob is there, it is
        flushed to disk (``os.fsync``) and closed. A blob of length 0 leaves
        it empty. If the download fails, ``part`` is left with what it has.
        Nothing but ``part`` is written.

        Parameters
        ----------
        link : SignedLink
            The link to the blob.
        part : Path
            The file to write it into; its folder must be there.
        about : str
            The file, in words for a person (``record 12, file <id>``).
        renew : Renew
            Gives a new link for the same file, after a 403.

        Returns
        -------
        Downloaded
            Its length, SHA-256 and ETag, and whether its MD5 was checked.

        Raises
        ------
        BlobError
            If the blob cannot be had now (see the module).
        SyncStop
            At the tenth failure in a row of this :class:`Blobs`.
        OSError
            If ``part`` cannot be written.
        """
        call = _Call(self._row, "GET", link, about, renew)
        body = _Body(part)
        try:
            return self._download(call, body)
        finally:
            body.close()

    def _download(self, call: _Call, body: _Body) -> Downloaded:
        """Ask for a blob until all of it is written, or it cannot be had.

        Parameters
        ----------
        call : _Call
            The call.
        body : _Body
            The blob as it is written.

        Returns
        -------
        Downloaded
            What was downloaded.

        Raises
        ------
        BlobError
            If the blob cannot be had now.
        SyncStop
            At the tenth failure in a row of this :class:`Blobs`.
        """
        differences = 0
        while True:
            status = 0
            reading = whole = broke = False
            try:
                with self._transport.open(
                    "GET", call.link.reveal(), body.rest(), self._timeout
                ) as answer:
                    status = answer.status
                    _log.debug("%s", call.say(str(status)))
                    if status in (200, 206):
                        length, etag = call.whole(status, answer.headers)
                        if status == 200:
                            if body.etag is not None:
                                _log.info(
                                    "%s; the range was not honoured, beginning"
                                    " again from nothing",
                                    call.say("200"),
                                )
                            body.begin(
                                length, etag, answer.headers.get("content-md5") or None
                            )
                        elif (
                            body.etag is None
                            or answer.headers.get("content-range")
                            != body.content_range()
                        ):
                            raise BlobError(
                                call.say("206 of another range than asked for")
                            )
                        reading = True
                        whole = body.take(answer)
            except TransportError:
                broke = True
            if broke and not whole:
                call.failed("broken off" if reading else "no answer")
            elif status == 412 and body.etag is not None:
                _log.info("%s; beginning again from nothing", call.say("412"))
                body.etag = None
            elif status not in (200, 206):
                call.answered(status)
            elif not whole:
                call.failed("ended short of its length")
            else:
                self._row.end()
                if not body.md5_differs():
                    return body.finish()
                differences += 1
                if differences >= _MOST_MD5_DIFFERENCES:
                    raise BlobError(call.say("the MD5 differs again"))
                _log.warning(
                    "%s; beginning again from nothing", call.say("the MD5 differs")
                )
                body.etag = None
