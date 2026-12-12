"""Azure's blob storage, asked for one blob by its signed link: a HEAD, a download.

NZGD keeps each file as a blob in a file store, Azure's blob storage. This
file asks the file store for one blob at a time: what it is
(:meth:`Blobs.head`) or its bytes (:meth:`Blobs.download`). The fetch of a
run downloads (``sync/fetch.py``). A HEAD checks a held file
(``sync/check.py``), in the fetch of a run or in ``gex sync verify``. A run
makes its :class:`Blobs` in ``sync/run.py``, and a verify in
``sync/verify.py``. Change this file when the file store answers in another
way: other headers, or other statuses. A blob that cannot be had now is a
:class:`BlobError`: a file to download is not fetched, a held file stays
unchecked, and the run or the verify goes on. Its words in the report
begin ``GET <host>:`` or ``HEAD <host>:`` (the host only, no path), and
come from here.

The details follow. The API gives a signed link to each blob
(``NzgdApi.files``), good for a few minutes. :class:`Blobs` asks for one
blob by such a link, through a
:class:`~geotech_extract.sync.transport.Transport`: what it is
(:meth:`Blobs.head`: its length, its ETag and, for most data files but not
for PDFs, its MD5), or its bytes (:meth:`Blobs.download`, into a file the
caller names). These requests go to the file store's host, not the API's:
the API's limiter does not count them, and they carry no key.

A link is checked before it is asked for, the one given and each one
``renew`` gives (``SignedLink.askable``): visible ASCII only, ``https``, and
a plain host (a host name or an address, with a port from 1 to 65535 if it
names one; no user, no ``%``, nothing else). A link that fails, or a request
the transport cannot send (its ``Unsendable``), is :class:`BlobError` (``the
link cannot be asked for``), and does not count as a failure in a row (see
below): it is that file's failure, not the server's. A link that names
the API's own host (``api.nzgd.org.nz``, whatever its case and port) is a
:class:`BlobError` too, and does not count either: a request there would
not be counted by the API's limiter, so it is not made.
Last, the host must have the form of Azure Blob Storage's standard
address, ``<account>.blob.core.windows.net``, on port 443 or none
(``_FILE_STORE``). A link to any other host is a plain
:class:`~geotech_extract.sync.errors.SyncStop`, raised before any request
to that host: the run stops for a person, and every next call stops at the
same link until the cause is mended. It is a stop and not a file's failure
because, if NZGD moved its file store, every link would fail, and giving up
thousands of files one by one would hide it.

What an answer means, to either:

- 200 (or, to a download asked to go on, 206) is the blob. It must name its
  ``Content-Length``, a whole number of at most 20 digits, and its ``ETag``;
  else :class:`BlobError`. A download's 200 whose length is more than the
  disk of staging has free, less a reserve of 1 GiB, is :class:`BlobError`
  before a byte is written; and no more than that length is ever written.
- 403: the link is refused, most often because its time has run out.
  ``renew`` is called for a new link and the request is asked again with
  it, at once; a download keeps what it has. ``renew`` giving None, or the
  third 403 of one call, is :class:`BlobError`.
- 404: there is no such blob: :class:`BlobError`.
- A 5xx, a 429, or no answer at all, waits 2, 4, 8, ... seconds (by the
  failures in a row of the :class:`Blobs`, at most 300) and asks again. The
  fifth such failure in a row of one call gives that file up
  (:class:`BlobError`, ``no good answer in five tries``): one blob that
  always fails is given up: not fetched, or left unchecked. The tenth
  failure in a row of a :class:`Blobs`, over all its calls, is
  :class:`~geotech_extract.sync.errors.FailuresInARow`: the file store is
  down. This file raises two stops: this one, and the stop at a link to a
  host that is not the file store's (above). One call gives its file up at
  the fifth failure, so, when every request fails, this stop comes at the
  latest in the second file. The failures in a row end at an answer had
  whole: a HEAD's 200, a download's 200 or 206 read to its end, a 404.
- Any other status is :class:`BlobError`.

A download writes the body into ``part``, a megabyte at a time, and takes
its SHA-256 and MD5 as it writes. A body that ends short of its length, or
breaks off, is a failure, counted in the failures in a row: it waits as a
5xx does, then asks for the rest (``Range: bytes=<have>-``, ``If-Match:
<etag>``). A 206 of that range and of the first answer's ETag is added on;
a 200 (the range not honoured), a 412 or a 206 of another ETag (the blob
has changed) begins again from nothing, without conditions. The blob may
change once in a download; seen to change again, it is :class:`BlobError`
(``the blob changes while it is read``). A 206 of another range is
:class:`BlobError`. When all of it is there and the 200 gave an MD5 that
ours is not, the download begins again from nothing, once; the second time
it is :class:`BlobError`.

A request carries no header but ``Range`` and ``If-Match``, on a request
for the rest. The words of every error and log line are
``<METHOD> <host>: <status or kind>, <about>``, ``about`` being the
caller's words for the file (``record 12, file <id>``); a log line may add
what is done next. They hold no path and no query, for the link's query is
a secret (``links.SignedLink``) and its path names the file; so the words
of a ``TransportError``, which hold the path, are never passed on. An error
is raised outside the handling of any other, so that a traceback shows no
other.
"""

import base64
import hashlib
import logging
import re
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from geotech_extract.sync.backoff import FailureRow
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.links import SignedLink
from geotech_extract.sync.part import Part
from geotech_extract.sync.transport import (
    BASE_URL,
    MOST_DIGITS,
    READ_BYTES,
    Transport,
    TransportError,
    Unsendable,
    header_number,
)

_log = logging.getLogger(__name__)

_MOST_REFUSALS = 3
"""The third 403 in one call gives its file up. Why: set by hand when the
sync was built (December 2026); no study is recorded."""
_MOST_MD5_DIFFERENCES = 2
"""In one download, the second MD5 that differs gives its file up. Why: set
by hand when the sync was built (December 2026); no study is recorded."""
_MOST_TRIES = 5
"""The fifth failure in a row in one call gives its file up. Why: set by
hand when the sync was built (December 2026); no study is recorded."""
_MOST_CHANGES = 2
"""In one download, the second change of the blob gives its file up. Why:
set by hand when the sync was built (December 2026); no study is
recorded."""
_FILE_STORE = re.compile(r"[a-z0-9]{3,24}\.blob\.core\.windows\.net(?::443)?")
"""The host of a link to a blob, in lower case, must match this whole: the
standard address of Azure Blob Storage, ``<account>.blob.core.windows.net``,
with port 443 or none. Why: the link comes from NZGD's API, and the sync
asks the host it names; a wrong or hostile answer could send this computer
to any host, also one inside the group's network. On 12 December 2026 the
files of 109 records, of all 35 record types, from the oldest to the newest
of each, were asked of NZGD: their 159 links named one host, of this form,
with no port. It does not prove that a file is NZGD's: any storage account
of Azure fits the form. It limits where this computer sends a request."""
_API_HOST = urlsplit(BASE_URL).hostname or ""
"""The host of NZGD's API. A link to a blob must not name it: only the API's
client asks that host, and its limiter counts every request there."""
_RESERVE = 2**30
"""How many bytes the disk of staging must keep free, at least, after a
blob: 1 GiB. Why: set by hand when the sync was built (December 2026);
no study is recorded."""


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
        while chunk := file.read(READ_BYTES):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode("ascii")


class _Call:
    """One call of a :class:`Blobs`: its link as renewed, its 403s, failures, changes.

    Parameters
    ----------
    failures : FailureRow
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
        self,
        failures: FailureRow,
        method: str,
        link: SignedLink,
        about: str,
        renew: Renew,
    ) -> None:
        """Begin a call.

        Parameters
        ----------
        failures : FailureRow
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
        self._failures = failures
        self.method = method
        self.link = link
        self._about = about
        self._renew = renew
        self._refusals = 0
        self._tries = 0
        self._changes = 0
        self._check()

    def _check(self) -> None:
        """Refuse a link that cannot be asked for, before any request.

        Such a link would fail as no answer every time, and the tenth would
        stop the run at the same file each time: it is this file's failure,
        not the server's, and is not counted in the failures in a row. A link
        to a host that is not of the file store's form is not a file's
        failure: it stops the run.

        Raises
        ------
        BlobError
            If the link is not visible ASCII only, not ``https``, or does not
            name a plain host (a host name or an address, with a port from 1
            to 65535 if any; no user, no ``%``); or if it names the API's own
            host, whose requests the limiter counts. Its words name the host,
            or ``no host``, and nothing else of the link.
        SyncStop
            If the link's host is not of the form of ``_FILE_STORE``. Its
            words name the host only. It is a plain ``SyncStop``: the run
            is left unfinished, and every next call stops at the same link.
        """
        if not self.link.askable():
            raise BlobError(self.say("the link cannot be asked for"))
        if self.link.on_host(_API_HOST):
            raise BlobError(
                self.say(
                    "the link names the API's own host, whose requests only the"
                    " API's client makes, counted by its limiter: not asked"
                )
            )
        if not _FILE_STORE.fullmatch(self.link.host().lower()):
            raise SyncStop(
                self.say(
                    "the link's host is not a standard address of Azure Blob"
                    " Storage on port 443, which is where NZGD keeps its files:"
                    " no request was sent to it; if NZGD has moved its file"
                    " store, read docs/tasks/adapt-to-an-api-change.md"
                )
            )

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
        return f"{self.method} {self.link.host()}: {kind}, {self._about}"

    def failed(self, kind: str) -> None:
        """Wait after a failure, or give the file up, or stop.

        Parameters
        ----------
        kind : str
            The status, or the kind of failure.

        Raises
        ------
        FailuresInARow
            At the tenth failure in a row of the :class:`Blobs`.
        BlobError
            At the fifth failure in a row of this call.
        """
        self._tries += 1
        self._failures.failed(
            lambda failures: self.say(f"{kind} ({failures} failures in a row)")
        )
        if self._tries >= _MOST_TRIES:
            raise BlobError(self.say("no good answer in five tries"))
        self._failures.wait(self.say(kind))

    def ended(self) -> None:
        """End the failures in a row, the call's and the :class:`Blobs`'.

        An answer was had whole.
        """
        self._failures.end()
        self._tries = 0

    def changed(self) -> None:
        """Take a change of the blob while it is read, or give up at the second.

        Raises
        ------
        BlobError
            At the second change seen in this call.
        """
        self._changes += 1
        if self._changes >= _MOST_CHANGES:
            raise BlobError(self.say("the blob changes while it is read"))

    def length_and_etag(
        self, status: int, headers: Mapping[str, str]
    ) -> tuple[int, str]:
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
            If it has no ``Content-Length`` that is a whole number of at most
            20 digits (one of more is not an answer expected), or no
            ``ETag``.
        """
        length, too_long = header_number(headers.get("content-length"))
        if too_long:
            raise BlobError(
                self.say(
                    f"{status} with a content-length of more than {MOST_DIGITS}"
                    " digits (not an answer expected)"
                )
            )
        if length is None:
            raise BlobError(self.say(f"{status} without content-length"))
        etag = headers.get("etag")
        if not etag:
            raise BlobError(self.say(f"{status} without etag"))
        return length, etag

    def take_another_status(self, status: int) -> None:
        """Take an answer that is not the blob: renew the link, wait, or give up.

        Parameters
        ----------
        status : int
            The answer's status: neither a 200 nor a 206.

        Raises
        ------
        BlobError
            For a 404, the third 403 of the call, a 403 without a new link
            or with one that cannot be asked for, a status not expected; or
            at the fifth failure in a row (a 5xx, a 429) of the call: the
            file is given up.
        FailuresInARow
            At the tenth failure in a row (a 5xx, a 429) of the
            :class:`Blobs`.
        SyncStop
            If the link's host is not of the form of ``_FILE_STORE``: a plain
            stop, before any request (see :meth:`_Call._check`).
        """
        if status == 403:
            self._refused()
        elif status == 429 or 500 <= status <= 599:
            self.failed(str(status))
        elif status == 404:
            self.ended()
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
        SyncStop
            If the link's host is not of the form of ``_FILE_STORE``: a plain
            stop, before any request (see :meth:`_Call._check`).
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
        # 300 s. Why: set by hand when the sync was built (December 2026);
        # no study is recorded.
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
        self._failures = FailureRow(sleep, _log)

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
        FailuresInARow
            At the tenth failure in a row of this :class:`Blobs`.
        SyncStop
            If the link's host is not of the form of ``_FILE_STORE``: a plain
            stop, before any request (see :meth:`_Call._check`).
        """
        call = _Call(self._failures, "HEAD", link, about, renew)
        while True:
            status = 0
            headers: Mapping[str, str] = {}
            answered = unsent = False
            try:
                with self._transport.open(
                    "HEAD", call.link.reveal(), {}, self._timeout
                ) as answer:
                    answered = True
                    status = answer.status
                    headers = dict(answer.headers)
            except TransportError:
                pass
            except Unsendable:
                unsent = True
            if unsent:
                raise BlobError(call.say("the link cannot be asked for"))
            if not answered:
                call.failed("no answer")
                continue
            _log.debug("%s", call.say(str(status)))
            if status == 200:
                call.ended()
                length, etag = call.length_and_etag(status, headers)
                return BlobHead(length, etag, headers.get("content-md5") or None)
            call.take_another_status(status)

    def download(
        self, link: SignedLink, part: Path, about: str, renew: Renew
    ) -> Downloaded:
        """Download a blob into a file, whole (``GET``).

        ``part`` is made when the first 200 arrives (whatever was at its
        name is removed first; a symbolic link there is removed, not
        followed), and is cut to nothing when a later 200 begins again.
        Once all of the blob is there, it is flushed to disk (``os.fsync``)
        and closed. A blob of length 0 leaves it empty. If the download
        fails, ``part`` is left with what it has. Nothing but ``part`` is
        written.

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
        FailuresInARow
            At the tenth failure in a row of this :class:`Blobs`.
        SyncStop
            If the link's host is not of the form of ``_FILE_STORE``: a plain
            stop, before any request (see :meth:`_Call._check`).
        OSError
            If ``part`` cannot be written.
        """
        call = _Call(self._failures, "GET", link, about, renew)
        body = Part(part)
        try:
            return self._download(call, body)
        finally:
            body.close()

    def _begin(
        self, call: _Call, body: Part, status: int, headers: Mapping[str, str]
    ) -> bool:
        """Take a 200 or a 206: begin the body with it, go on with it, or neither.

        Parameters
        ----------
        call : _Call
            The call.
        body : Part
            The blob as it is written.
        status : int
            The answer's status, 200 or 206.
        headers : Mapping[str, str]
            The answer's headers, their names in small letters.

        Returns
        -------
        bool
            True if the answer's body is to be read into ``body``; False for
            a 206 of another ETag than the first answer's: the blob has
            changed, and all of it is asked for next.

        Raises
        ------
        BlobError
            For an answer without its length or ETag, a 200 of a length the
            disk of staging has no room for (less a reserve of 1 GiB), a 206
            of another range than asked for, or a second change of the blob.
        """
        length, etag = call.length_and_etag(status, headers)
        if status == 200:
            # What is written so far is cut when the 200 begins the body again.
            room = shutil.disk_usage(body.folder).free + body.have - _RESERVE
            if length > room:
                raise BlobError(
                    call.say(
                        f"200 of {length} bytes, more than the disk of staging has"
                        " free, less a reserve of 1 GiB"
                        f" ({max(room, 0)} bytes): not fetched"
                    )
                )
            if body.etag is not None:
                if etag != body.etag:
                    call.changed()
                _log.info("%s; beginning again from nothing", call.say("200"))
            body.begin(length, etag, headers.get("content-md5") or None)
            return True
        if body.etag is None or headers.get("content-range") != body.content_range():
            raise BlobError(call.say("206 of another range than asked for"))
        if etag == body.etag:
            return True
        call.changed()
        _log.info("%s; beginning again from nothing", call.say("206 of another etag"))
        body.etag = None
        return False

    def _download(self, call: _Call, body: Part) -> Downloaded:
        """Ask for a blob until all of it is written, or it cannot be had.

        Parameters
        ----------
        call : _Call
            The call.
        body : Part
            The blob as it is written.

        Returns
        -------
        Downloaded
            What was downloaded.

        Raises
        ------
        BlobError
            If the blob cannot be had now.
        FailuresInARow
            At the tenth failure in a row of this :class:`Blobs`.
        """
        differences = 0
        while True:
            status = 0
            reading = whole = broke = unsent = False
            try:
                with self._transport.open(
                    "GET", call.link.reveal(), body.rest(), self._timeout
                ) as answer:
                    status = answer.status
                    _log.debug("%s", call.say(str(status)))
                    if status in (200, 206):
                        reading = self._begin(call, body, status, answer.headers)
                        if reading:
                            whole = body.take(answer)
            except TransportError:
                broke = True
            except Unsendable:
                unsent = True
            if unsent:
                raise BlobError(call.say("the link cannot be asked for"))
            # Six cases, tested in this order: a case is tested only when
            # none above it holds, so the order matters.
            if broke and not whole:
                # 1. No answer, or the body broke off before all of it was
                # read: a failure. (A body read whole goes on below.)
                call.failed("broken off" if reading else "no answer")
            elif status == 412 and body.etag is not None:
                # 2. A 412 to a request for the rest: the blob has changed.
                # Ask for all of it next.
                call.changed()
                _log.info("%s; beginning again from nothing", call.say("412"))
                body.etag = None
            elif status not in (200, 206):
                # 3. Any other answer that is not the blob: a 403, a 404, a
                # 429, a 5xx, or a status not expected.
                call.take_another_status(status)
            elif not reading:
                # 4. A 206 of another ETag (see _begin): nothing was read, and
                # all of the blob is asked for next.
                pass
            elif not whole:
                # 5. The body ended short of its length: a failure. Ask for
                # the rest next.
                call.failed("ended short of its length")
            else:
                # 6. All of the blob is written: check its MD5, then give it,
                # or begin again from nothing.
                call.ended()
                if not body.md5_differs():
                    body.finish()
                    assert body.etag is not None, "a 200 began the body"
                    return Downloaded(
                        body.have, body.sha256(), body.etag, body.md5 is not None
                    )
                differences += 1
                if differences >= _MOST_MD5_DIFFERENCES:
                    raise BlobError(call.say("the MD5 differs again"))
                _log.warning(
                    "%s; beginning again from nothing", call.say("the MD5 differs")
                )
                body.etag = None
