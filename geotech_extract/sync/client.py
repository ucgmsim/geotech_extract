"""The one client of NZGD's API that a sync uses: sequential, rate limited, careful.

:class:`NzgdApi` asks the API what a run needs: how many records it has
(:meth:`NzgdApi.count`), a page of records with their files
(:meth:`NzgdApi.page`), whether a record still answers
(:meth:`NzgdApi.record_exists`), and a record's files with the signed links
to their blobs (:meth:`NzgdApi.files`). It asks one request at a time, through a
:class:`~geotech_extract.sync.transport.Transport` (the standard library's in
a run, :class:`~geotech_extract.sync.transport.UrllibTransport`; a made-up
one in tests), and every request it makes, a request asked again
included, first waits on a :class:`Limiter`: at most 250 requests in any
300 s, and a margin of 2 s, counted in the sync's store, so that the limit
holds across a restart.

What an answer means:

- 200 is the answer; a body that is not JSON, or not of the shape asked for,
  or longer than :data:`MOST_BODY_BYTES` (64 MB; nothing of it is kept), is
  :class:`UnexpectedAnswer`.
- 404 is :class:`NotFound`: a record that has left NZGD, or never was. Where
  an answer must be found (the count, a page) it is :class:`UnexpectedAnswer`.
- 401 and 403 are :class:`Refused`: the key is refused. Nothing more is
  asked by that client. But for a record's links (:meth:`NzgdApi.files`):
  there the client first asks for the count, which any accepted key may
  read; if it answers, the key is accepted and it is that record that is
  refused: :class:`UnexpectedAnswer`, nothing remembered.
- 429 waits 300 s, or what ``Retry-After`` says in whole seconds if that is
  longer, and asks again; the third 429 of one client is :class:`SyncStop`,
  and so is a 429 that asks for more than an hour (the run holds the
  source's lock: a person should look). The wait is the limiter's
  (:meth:`Limiter.hold_off`), kept in the store, so that a client that
  starts after a stop waits too (at most an hour). A ``Retry-After`` of
  more than 20 digits is :class:`UnexpectedAnswer` (the 300 s kept first).
- A 5xx, or no answer at all
  (:class:`~geotech_extract.sync.transport.TransportError`), waits 2, 4, 8, ...
  seconds (at most 300) and asks again; the tenth such failure in a row is
  :class:`~geotech_extract.sync.errors.FailuresInARow`, the one stop a record
  stops a run once for (``sync/stops.py``). Any answer ends the row.
- Any other status (a redirect among them) is :class:`UnexpectedAnswer`.
- A request the transport cannot send at all (its ``ValueError``: an
  address of a proxy in the environment that cannot be read, say) is
  :class:`SyncStop` at once: it would be the same at every try.

The key goes into one request header, :data:`KEY_HEADER`, and nowhere else.
The words of every error are ``<METHOD> <host><path>: <status or kind>`` and
what that means: never the query, a header or the body. An error raised
while handling another is raised without it, so that a traceback does not
show the other's words either.

A signed link is a secret: it lives in a
:class:`~geotech_extract.sync.links.SignedLink`, which shows nothing of it
(``sync/links.py``; ``SignedLink`` and ``LinkedFile`` are named here too).
"""

import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any, NoReturn
from urllib.parse import quote, urlsplit

from geotech_extract.sync.errors import FailuresInARow, SyncStop, UnexpectedAnswer
from geotech_extract.sync.links import LinkedFile, SignedLink
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import (
    MOST_DIGITS,
    Response,
    Transport,
    TransportError,
    where,
)

_log = logging.getLogger(__name__)

BASE_URL = "https://api.nzgd.org.nz/v1"
"""Where NZGD's API is."""
KEY_HEADER = "NZGD-Subscription-Key"
"""The request header that carries the API key."""

PAGE_SIZE = 50
"""How many records a page asks for: the most the API gives."""
MOST_BODY_BYTES = 64 * 2**20
"""The longest body of an answer that the client reads: 64 MB."""
_READ_BYTES = 2**20
"""How much of a body is read at a time, at most."""

_RATE_LIMIT_WAIT = 300.0
"""How long to wait after a 429, in seconds, unless ``Retry-After`` says longer."""
_MOST_RATE_LIMITS = 3
"""The 429 of a client that stops it."""
_LONGEST_RETRY_AFTER = 3600.0
"""The longest wait a 429 may ask for, in seconds; a longer one stops."""
_LONGEST_HOLD_OFF = 3600.0
"""The longest a limiter holds off, in seconds, whatever end it recorded."""
_LONGEST_BACKOFF = 300.0
"""The longest wait after a failure, in seconds."""
_MARGIN = 2.0
"""Seconds past its window that a request still counts. Our clock times a request
when it is sent, the API when it arrives: while their times of travel differ by
less than this, the API sees no more than the limit in any window."""
_MOST_FAILURES = 10
"""The failure in a row that stops a client."""
_LONGEST_WINDOW = 600.0
"""The longest window of a limiter, in seconds: as long as the store
remembers a request (``Store.add_request``)."""
_SAFE = "$=,()'"
"""The characters of a parameter's value that are sent as they are."""


class Refused(SyncStop):
    """Raised when the API refuses the key (401, 403)."""


class NotFound(RuntimeError):  # noqa: N818 - an answer of the API, not a fault
    """Raised when the API answers 404: what was asked for is not there."""


class _Refusal(Exception):  # noqa: N818 - an answer, told apart before it is a stop
    """Raised in place of :class:`Refused` for a refusal not yet taken as the key's.

    Parameters
    ----------
    request : str
        The request, as :func:`~geotech_extract.sync.transport.where` names it.
    status : int
        Its status, 401 or 403.
    """

    def __init__(self, request: str, status: int) -> None:
        """Note the request refused, and its status.

        Parameters
        ----------
        request : str
            The request, as :func:`~geotech_extract.sync.transport.where`
            names it.
        status : int
            Its status, 401 or 403.
        """
        super().__init__(request, status)
        self.request = request
        self.status = status


class Limiter:
    """The rate limit of the requests to the API, counted in the store.

    At most ``limit`` requests are made in any ``window`` seconds and the
    margin of 2 s more (:data:`_MARGIN`: the API counts a request when it
    arrives, we when it is sent). The time of each request is recorded in
    the store before the request is made, so that a process that starts
    after a crash, or another limiter on the same store, counts it. A recorded time later than the clock (the clock
    stepped back) counts as made when the limiter first saw it so, so that
    it never holds a request back longer than one window.

    A wait the API asks for is a hold-off (:meth:`hold_off`): no request is
    made before its end, which is kept in the store, so that a process that
    starts after a stop waits too. An end more than 3600 s after the clock
    (the clock stepped back) is taken as 3600 s from it.

    Parameters
    ----------
    store : Store
        The store, whose table ``request`` is the limiter's memory.
    limit : int
        The most requests in a window.
    window : float
        The window, in seconds; with the margin at most 600, as long as the
        store remembers a request.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    """

    def __init__(
        self,
        store: Store,
        *,
        limit: int = 250,
        window: float = 300.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Make a limiter.

        Parameters
        ----------
        store : Store
            The store, whose table ``request`` is the limiter's memory.
        limit : int
            The most requests in a window.
        window : float
            The window, in seconds; with the margin at most 600.
        clock : Callable[[], float]
            The time, in seconds since the epoch.
        sleep : Callable[[float], None]
            Sleeps a number of seconds.

        Raises
        ------
        ValueError
            If the limit is below 1, or the window not above 0 or longer than
            the store remembers.
        """
        if limit < 1 or not 0 < window <= _LONGEST_WINDOW - _MARGIN:
            raise ValueError(
                f"a limit of {limit} requests in {window} s: there must be room"
                " for one, in a window of at most"
                f" {_LONGEST_WINDOW - _MARGIN:.0f} s (with the margin, {_MARGIN:.0f} s)"
            )
        self._store = store
        self._limit = limit
        self._window = window
        self._clock = clock
        self._sleep = sleep
        self._first_seen_late: dict[float, float] = {}

    def hold_off(self, seconds: float) -> None:
        """Make no request for a time, in this process and in those after it.

        Parameters
        ----------
        seconds : float
            How long, from now.

        Raises
        ------
        StoreError
            If the store cannot be written.
        """
        self._store.set_not_before(self._clock() + seconds)

    def _held_until(self, now: float) -> float | None:
        """Read the end of the hold-off, at most an hour from now.

        Parameters
        ----------
        now : float
            The time.

        Returns
        -------
        float or None
            When the hold-off ends; None if none was recorded. An end more
            than an hour away is recorded again as an hour from now.
        """
        held = self._store.not_before()
        if held is not None and held - now > _LONGEST_HOLD_OFF:
            held = now + _LONGEST_HOLD_OFF
            self._store.set_not_before(held)
        return held

    def wait(self) -> None:
        """Sleep until a request may be made, then record it as made now.

        A request may be made once the hold-off has ended, and while fewer
        than ``limit`` requests are in the window and the margin: a request
        counts until it is more than ``window`` and 2 s old.

        Raises
        ------
        StoreError
            If the store cannot be read or written.
        """
        while True:
            now = self._clock()
            held = self._held_until(now)
            if held is not None and held > now:
                _log.info(
                    "waiting %.0f s before the next request to the API, as it asked",
                    held - now,
                )
                self._sleep(held - now)
                continue
            edge = self._window + _MARGIN
            ends = sorted(
                end
                for end in (
                    self._counted_at(at, now) + edge
                    for at in self._store.request_times(now - edge)
                )
                if end > now
            )
            if len(ends) < self._limit:
                break
            # Once all but limit - 1 of them have left the window and the margin.
            delay = ends[len(ends) - self._limit] - now
            _log.debug("waiting %.1f s for the rate limit", delay)
            self._sleep(delay)
        self._store.add_request(now)

    def _counted_at(self, at: float, now: float) -> float:
        """Tell when a recorded request counts as made.

        Parameters
        ----------
        at : float
            When it was recorded as made.
        now : float
            The time.

        Returns
        -------
        float
            ``at``; or, for a time that was later than the clock when the
            limiter first saw it, the clock's time then.
        """
        if at > now:
            return self._first_seen_late.setdefault(at, now)
        return self._first_seen_late.get(at, at)


def sendable_key(key: str) -> bool:
    """Tell whether a key can be sent in a request header.

    Parameters
    ----------
    key : str
        The API key.

    Returns
    -------
    bool
        True if it is not empty and holds visible ASCII characters only
        (``!`` to ``~``): no white space, no control character, nothing
        else.
    """
    return bool(key) and all("!" <= character <= "~" for character in key)


def _is_whole(value: object) -> bool:
    """Tell whether a value is a whole number, and not a boolean.

    Parameters
    ----------
    value : object
        Any value.

    Returns
    -------
    bool
        Whether it is an ``int`` that is not a ``bool``.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _refuse_constant(name: str) -> NoReturn:
    """Refuse ``NaN`` and the infinities, which JSON does not have.

    Parameters
    ----------
    name : str
        The constant.

    Raises
    ------
    ValueError
        Always.
    """
    raise ValueError(f"{name} is not JSON")


def _retry_after(value: str | None) -> int | None:
    """Read how long a 429 says to wait.

    Parameters
    ----------
    value : str or None
        The ``Retry-After`` header, if any.

    Returns
    -------
    int or None
        Its seconds, if it is a whole number of them of at most
        :data:`~geotech_extract.sync.transport.MOST_DIGITS` digits; None if
        it has more (an answer not expected: ``int`` is not called); 0 if it
        is anything else (absent, a date, a fraction, a sign, rubbish).
    """
    text = (value or "").strip()
    if text.isascii() and text.isdigit():
        return int(text) if len(text) <= MOST_DIGITS else None
    return 0


class NzgdApi:
    """NZGD's API, asked one request at a time within the rate limit.

    Parameters
    ----------
    transport : Transport
        What sends the requests.
    key : str
        The API key: visible ASCII characters only.
    limiter : Limiter
        The rate limit every request waits on.
    base_url : str
        Where the API is, an HTTPS URL.
    sleep : Callable[[float], None]
        Sleeps a number of seconds, after a failure (a 429 waits on the limiter).
    timeout : float
        How long to wait for the server at each step of a request, in
        seconds.
    """

    def __init__(
        self,
        transport: Transport,
        key: str,
        limiter: Limiter,
        *,
        base_url: str = BASE_URL,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 120.0,
    ) -> None:
        """Make a client.

        Parameters
        ----------
        transport : Transport
            What sends the requests.
        key : str
            The API key.
        limiter : Limiter
            The rate limit every request waits on.
        base_url : str
            Where the API is, an HTTPS URL.
        sleep : Callable[[float], None]
            Sleeps a number of seconds.
        timeout : float
            How long to wait for the server at each step, in seconds.

        Raises
        ------
        ValueError
            If the key is empty or holds a character other than visible
            ASCII (the message does not hold it), or the URL is not HTTPS.
        """
        if not sendable_key(key):
            raise ValueError(
                "the API key is empty or holds a character other than visible"
                " ASCII, which a request header cannot carry"
            )
        if urlsplit(base_url).scheme != "https":
            raise ValueError(f"the API's address must be https: {base_url}")
        self._transport = transport
        self._headers = {
            KEY_HEADER: key,
            "Cache-Control": "no-cache",
            "Accept": "application/json",
        }
        self._limiter = limiter
        self._base_url = base_url.rstrip("/")
        self._sleep = sleep
        self._timeout = timeout
        self._failures = 0
        self._rate_limits = 0
        self._refusal: str | None = None

    def count(self) -> int:
        """Ask how many records the API has (``Investigation/$count``).

        Returns
        -------
        int
            The count.

        Raises
        ------
        SyncStop
            If the run must stop (:class:`Refused` or :class:`UnexpectedAnswer`
            among them).
        StoreError
            If the limiter's store cannot be read or written.
        """
        request, body = self._ask_found("/Investigation/$count")
        value = _json(request, body)
        if not _is_whole(value) or value < 0:
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is not a whole number of 0 or more"
            )
        return value

    def page(self, after_id: int) -> list[dict[str, Any]]:
        """Ask for a page of records with their files, by id, after an id.

        The request is ``Investigation?$top=50&$orderby=Id asc&$filter=Id gt
        <after_id>&$expand=Files``. The rows are not checked here, but that
        each is an object (see ``listing.parse_record``).

        Parameters
        ----------
        after_id : int
            The id the page starts after: 0 for the first page, then the
            last id of the page before.

        Returns
        -------
        list[dict[str, Any]]
            The page's rows, the list ``value`` of the answer; at most 50,
            and empty after the last record.

        Raises
        ------
        ValueError
            If ``after_id`` is not a whole number of 0 or more. Nothing is
            asked.
        SyncStop
            If the run must stop (:class:`Refused` or :class:`UnexpectedAnswer`
            among them).
        StoreError
            If the limiter's store cannot be read or written.
        """
        if not _is_whole(after_id) or after_id < 0:
            raise ValueError(
                f"a page is asked after a whole number of 0 or more, not {after_id!r}"
            )
        request, body = self._ask_found(
            "/Investigation",
            (
                ("$top", str(PAGE_SIZE)),
                ("$orderby", "Id asc"),
                ("$filter", f"Id gt {after_id}"),
                ("$expand", "Files"),
            ),
        )
        answer = _json(request, body)
        rows = answer.get("value") if isinstance(answer, dict) else None
        if (
            not isinstance(rows, list)
            or len(rows) > PAGE_SIZE
            or not all(isinstance(row, dict) for row in rows)
        ):
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is not a page: an object whose"
                f" value is a list of at most {PAGE_SIZE} objects"
            )
        return rows

    def record_exists(self, record_id: int) -> bool:
        """Ask whether a record is there (``Investigation/<id>``).

        Parameters
        ----------
        record_id : int
            The record's id.

        Returns
        -------
        bool
            True if the API gives the record, False if it answers 404.

        Raises
        ------
        SyncStop
            If the run must stop (:class:`Refused` or :class:`UnexpectedAnswer`
            among them).
        StoreError
            If the limiter's store cannot be read or written.
        """
        try:
            request, body = self._ask(f"/Investigation/{record_id}")
        except NotFound:
            return False
        answer = _json(request, body)
        found = answer.get("Id") if isinstance(answer, dict) else None
        if not _is_whole(found) or found != record_id:
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is not an object with the record's Id"
            )
        return True

    def files(self, record_id: int) -> list[LinkedFile]:
        """Ask for a record's files with their signed links (``Investigation/<id>/Files``).

        The answer is a list of objects whose fields are in lower camel case:
        each must have ``fileId``, a text of at least one character,
        ``fileName``, a text, and ``sasUri``, a text that begins
        ``https://``; their other fields are not read. A file id named twice
        gives one file, its first entry's.

        Parameters
        ----------
        record_id : int
            The record's id.

        Returns
        -------
        list[LinkedFile]
            The record's files, in the order of the answer; empty for a
            record without files.

        Raises
        ------
        NotFound
            If the API answers 404: the record is not there.
        UnexpectedAnswer
            If the API refuses the request (401, 403) while the key is
            accepted: the count, asked for then (:meth:`count`), answers. It
            is that record's answer, and nothing is remembered.
        SyncStop
            If the run must stop (:class:`Refused`: the request and the count
            refused, the refusal remembered as for any request; or an answer
            of another shape: :class:`UnexpectedAnswer` naming the record, the
            entry (from 0) and the field, and nothing of the answer).
        StoreError
            If the limiter's store cannot be read or written.
        """
        refusal = None
        try:
            request, body = self._ask(
                f"/Investigation/{record_id}/Files", keep_refusal=False
            )
        except _Refusal as refused:
            refusal = refused
        if refusal is not None:
            self._is_the_key_refused(refusal)
            raise UnexpectedAnswer(
                f"{refusal.request}: {refusal.status}, the links of record"
                f" {record_id} are refused while the key is accepted (the count"
                " answers)"
            )
        entries = _json(request, body)
        if not isinstance(entries, list):
            raise UnexpectedAnswer(
                f"{request}: 200, but the files of record {record_id} are not a list"
            )
        linked: dict[str, LinkedFile] = {}
        for position, entry in enumerate(entries):
            place = (
                f"{request}: 200, but entry {position} of record {record_id}'s files"
            )
            if not isinstance(entry, dict):
                raise UnexpectedAnswer(f"{place} is not an object")
            file_id = entry.get("fileId")
            name = entry.get("fileName")
            url = entry.get("sasUri")
            if not isinstance(file_id, str) or not file_id:
                raise UnexpectedAnswer(
                    f"{place} has no fileId that is a text of at least one character"
                )
            if not isinstance(name, str):
                raise UnexpectedAnswer(f"{place} has no fileName that is a text")
            if not isinstance(url, str) or not url.startswith("https://"):
                raise UnexpectedAnswer(
                    f"{place} has no sasUri that is a text beginning https://"
                )
            linked.setdefault(file_id, LinkedFile(file_id, name, SignedLink(url)))
        return list(linked.values())

    def _is_the_key_refused(self, refusal: _Refusal) -> None:
        """Ask for the count, to tell a request refused from a key refused.

        Parameters
        ----------
        refusal : _Refusal
            The request refused.

        Raises
        ------
        Refused
            If the count is refused too: the key is refused, and the first
            refusal is remembered, as for any request.
        SyncStop
            If the count cannot be had otherwise (as :meth:`count`).
        StoreError
            If the limiter's store cannot be read or written.
        """
        words = f"{refusal.request}: {refusal.status}, the API refuses the key"
        refused = False
        try:
            self.count()
        except Refused:
            refused = True
        if refused:
            self._refusal = words
            raise Refused(words)

    def _ask_found(
        self, path: str, query: Sequence[tuple[str, str]] = ()
    ) -> tuple[str, bytes]:
        """Ask the API for what must be there.

        Parameters
        ----------
        path : str
            The path after the API's address.
        query : Sequence[tuple[str, str]]
            The parameters, by name, in order.

        Returns
        -------
        tuple[str, bytes]
            The request, as :func:`~geotech_extract.sync.transport.where` names it, and the body of the 200.

        Raises
        ------
        SyncStop
            As :meth:`_ask`; and :class:`UnexpectedAnswer` for a 404.
        """
        try:
            return self._ask(path, query)
        except NotFound as error:
            words = str(error)
        raise UnexpectedAnswer(f"{words}, where an answer must be found")

    def _ask(
        self,
        path: str,
        query: Sequence[tuple[str, str]] = (),
        *,
        keep_refusal: bool = True,
    ) -> tuple[str, bytes]:
        """Ask the API until it answers, within the rate limit.

        Parameters
        ----------
        path : str
            The path after the API's address.
        query : Sequence[tuple[str, str]]
            The parameters, by name, in order. Each value is percent-encoded;
            a name is sent as it is.
        keep_refusal : bool
            Whether a refusal of this request (401, 403) is the key's,
            remembered and :class:`Refused`; else it is :class:`_Refusal`,
            for the caller to tell (:meth:`files`).

        Returns
        -------
        tuple[str, bytes]
            The request, as :func:`~geotech_extract.sync.transport.where` names it, and the body of the 200.

        Raises
        ------
        NotFound
            If the API answers 404.
        _Refusal
            If the API refuses this request and ``keep_refusal`` is False.
        Refused
            If the API refuses the key, now or before.
        UnexpectedAnswer
            If the API answers with a status that is not expected, or a body
            longer than :data:`MOST_BODY_BYTES`.
        FailuresInARow
            At the tenth failure in a row.
        SyncStop
            At the third 429 of this client, or one that asks for more than
            an hour; or at once if the transport cannot send the request (its
            ``ValueError``), in words of its own.
        StoreError
            If the limiter's store cannot be read or written.
        """
        url = self._base_url + path
        if query:
            url += "?" + "&".join(
                f"{name}={quote(value, safe=_SAFE)}" for name, value in query
            )
        request = where("GET", url)
        if self._refusal is not None:
            raise Refused(self._refusal)
        while True:
            self._limiter.wait()
            failure = None
            answered = unsent = False
            try:
                with self._transport.open(
                    "GET", url, self._headers, self._timeout
                ) as answer:
                    answered = True
                    status = answer.status
                    retry_after = answer.headers.get("retry-after")
                    body = _body(answer, request) if status == 200 else b""
            except TransportError as error:
                failure = error
            except ValueError:
                if answered:
                    raise
                unsent = True
            if unsent:
                # Its words may hold the URL: they are neither passed on nor
                # chained.
                raise SyncStop(
                    f"{request}: the request cannot be sent: the transport refuses"
                    " it before anything is sent, as it would at every try (a"
                    " proxy named in the environment that cannot be read, say)"
                )
            if failure is not None:
                self._failed(request, "no answer", str(failure))
                continue
            _log.debug("%s: %d", request, status)
            if status in (200, 404):
                self._failures = 0
                if status == 404:
                    raise NotFound(f"{request}: 404")
                return request, body
            if status in (401, 403):
                if not keep_refusal:
                    raise _Refusal(request, status)
                self._refusal = f"{request}: {status}, the API refuses the key"
                raise Refused(self._refusal)
            if status == 429:
                self._rate_limited(request, retry_after)
            elif 500 <= status <= 599:
                self._failed(request, str(status), f"{request}: {status}")
            else:
                raise UnexpectedAnswer(
                    f"{request}: {status}, an answer this client does not expect"
                )

    def _rate_limited(self, request: str, retry_after: str | None) -> None:
        """Hold off after a 429, or stop at the third or at one that asks too much.

        The wait (300 s, or ``Retry-After`` if that is longer, but at most
        3600 s) is given to the limiter as a hold-off, which the next
        request waits on, in this process or in one that starts after a
        stop; so it is given also before a stop.

        Parameters
        ----------
        request : str
            The request, as :func:`~geotech_extract.sync.transport.where` names it.
        retry_after : str or None
            The answer's ``Retry-After`` header, if any.

        Raises
        ------
        UnexpectedAnswer
            If its ``Retry-After`` is a number of more than 20 digits; the
            wait of 300 s is kept first, as for any 429.
        SyncStop
            At the third 429 of this client, or at one whose ``Retry-After``
            asks for more than 3600 s.
        StoreError
            If the limiter's store cannot be written.
        """
        self._rate_limits += 1
        asked = _retry_after(retry_after)
        if asked is None:
            self._limiter.hold_off(_RATE_LIMIT_WAIT)
            raise UnexpectedAnswer(
                f"{request}: 429 with a Retry-After of more than {MOST_DIGITS}"
                " digits, an answer this client does not expect"
            )
        delay = min(max(_RATE_LIMIT_WAIT, asked), _LONGEST_RETRY_AFTER)
        self._limiter.hold_off(delay)
        if self._rate_limits >= _MOST_RATE_LIMITS:
            raise SyncStop(
                f"{request}: 429; the API has asked this client to slow down"
                f" {self._rate_limits} times"
            )
        if asked > _LONGEST_RETRY_AFTER:
            raise SyncStop(
                f"{request}: 429; the API asks this client to wait {asked} s,"
                f" more than the {_LONGEST_RETRY_AFTER:.0f} s it waits"
            )
        _log.warning("%s: 429; asking again in %.0f s", request, delay)

    def _failed(self, request: str, kind: str, detail: str) -> None:
        """Wait after a failure, or stop at the tenth in a row.

        Parameters
        ----------
        request : str
            The request, as :func:`~geotech_extract.sync.transport.where` names it.
        kind : str
            What failed, in the words of the stop: the status, or ``no
            answer``.
        detail : str
            What failed, in the words of the log: the request and what
            became of it.

        Raises
        ------
        FailuresInARow
            At the tenth failure in a row.
        """
        self._failures += 1
        if self._failures >= _MOST_FAILURES:
            raise FailuresInARow(
                f"{request}: {kind}; {self._failures} failures in a row"
            )
        delay = min(2.0**self._failures, _LONGEST_BACKOFF)
        _log.warning(
            "%s; asking again in %.0f s (failure %d in a row)",
            detail,
            delay,
            self._failures,
        )
        self._sleep(delay)


def _body(answer: Response, request: str) -> bytes:
    """Read the body of an answer, up to :data:`MOST_BODY_BYTES`.

    Parameters
    ----------
    answer : Response
        The answer.
    request : str
        The request, as :func:`~geotech_extract.sync.transport.where` names it.

    Returns
    -------
    bytes
        The body.

    Raises
    ------
    UnexpectedAnswer
        If the body is longer than :data:`MOST_BODY_BYTES`; what was read of
        it is let go.
    TransportError
        If the answer broke off while it was read.
    """
    chunks: list[bytes] = []
    length = 0
    while chunk := answer.read(min(_READ_BYTES, MOST_BODY_BYTES + 1 - length)):
        length += len(chunk)
        if length > MOST_BODY_BYTES:
            chunks.clear()
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is longer than 64 MB"
                f" ({MOST_BODY_BYTES} bytes)"
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _json(request: str, body: bytes) -> Any:
    """Read a body as JSON.

    Parameters
    ----------
    request : str
        The request, as :func:`~geotech_extract.sync.transport.where` names it.
    body : bytes
        The body of a 200.

    Returns
    -------
    Any
        What it holds.

    Raises
    ------
    UnexpectedAnswer
        If it is not JSON (``NaN`` and the infinities are not), or nested
        too deep to be read.
    """
    try:
        return json.loads(body, parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        pass
    raise UnexpectedAnswer(f"{request}: 200, but the body is not JSON")
