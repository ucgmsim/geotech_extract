"""The one client of NZGD's API that a sync uses: sequential, rate limited, careful.

:class:`NzgdApi` asks the API what a run needs: how many records it has
(:meth:`NzgdApi.count`), a page of records with their files
(:meth:`NzgdApi.page`), and whether a record still answers
(:meth:`NzgdApi.record_exists`). It asks one request at a time, through a
:class:`Transport` (the standard library's in a run, :class:`UrllibTransport`;
a made-up one in tests), and every request it makes, a request asked again
included, first waits on a :class:`Limiter`: at most 250 requests in any
300 s, counted in the sync's store, so that the limit holds across a
restart.

What an answer means:

- 200 is the answer; a body that is not JSON, or not of the shape asked for,
  or longer than :data:`MOST_BODY_BYTES` (64 MB; nothing of it is kept), is
  :class:`UnexpectedAnswer`.
- 404 is :class:`NotFound`: a record that has left NZGD, or never was. Where
  an answer must be found (the count, a page) it is :class:`UnexpectedAnswer`.
- 401 and 403 are :class:`Refused`: the key is refused. Nothing more is
  asked by that client.
- 429 waits 300 s, or what ``Retry-After`` says in whole seconds if that is
  longer, and asks again; the third 429 of one client is :class:`SyncStop`,
  and so is a 429 that asks for more than an hour (the run holds the
  source's lock: a person should look). The wait is the limiter's
  (:meth:`Limiter.hold_off`), kept in the store, so that a client that
  starts after a stop waits too (at most an hour).
- A 5xx, or no answer at all (:class:`TransportError`), waits 2, 4, 8, ...
  seconds (at most 300) and asks again; the tenth such failure in a row is
  :class:`SyncStop`. Any answer ends the row.
- Any other status (a redirect among them) is :class:`UnexpectedAnswer`.

The key goes into one request header, :data:`KEY_HEADER`, and nowhere else.
The words of every error are ``<METHOD> <host><path>: <status or kind>`` and
what that means: never the query, a header or the body. An error raised
while handling another is raised without it, so that a traceback does not
show the other's words either.
"""

import http.client
import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Any, NoReturn, Protocol
from urllib.parse import quote, urlsplit

from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.store import Store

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
_PAST_THE_WINDOW = 0.001
"""Seconds to wait past a request that is exactly one window old."""
_MOST_FAILURES = 10
"""The failure in a row that stops a client."""
_LONGEST_WINDOW = 600.0
"""The longest window of a limiter, in seconds: as long as the store
remembers a request (``Store.add_request``)."""
_SAFE = "$=,()'"
"""The characters of a parameter's value that are sent as they are."""


class Response(Protocol):
    """An answer to a request: what a :class:`Transport` gives.

    Attributes
    ----------
    status : int
        The HTTP status; an error status is an answer too.
    headers : Mapping[str, str]
        The answer's headers, their names in small letters.
    """

    status: int
    headers: Mapping[str, str]

    def read(self, size: int = -1) -> bytes:
        """Read the body.

        Parameters
        ----------
        size : int
            The most bytes to read; all that is left if negative.

        Returns
        -------
        bytes
            What was read; empty at the end.
        """
        ...


class Transport(Protocol):
    """What sends a request and gives its answer."""

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        """Send a request, and give its answer for the length of a block.

        Parameters
        ----------
        method : str
            The request's method (``GET``).
        url : str
            Where to send it, with its query.
        headers : Mapping[str, str]
            Its headers.
        timeout : float
            How long to wait for the server, in seconds, at each step.

        Returns
        -------
        AbstractContextManager[Response]
            The answer, whatever its status, closed at the end of the block.

        Raises
        ------
        TransportError
            If no answer came, or it broke off while it was read.
        """
        ...


class Refused(SyncStop):
    """Raised when the API refuses the key (401, 403)."""


class TransportError(RuntimeError):
    """Raised when no answer came: the network failed, or the time ran out.

    Its words name the method, the host and the path, and the kind of
    failure: never the URL's query.
    """


class NotFound(RuntimeError):  # noqa: N818 - an answer of the API, not a fault
    """Raised when the API answers 404: what was asked for is not there."""


def _where(method: str, url: str) -> str:
    """Name a request in the words an error may hold.

    Parameters
    ----------
    method : str
        The request's method.
    url : str
        Its URL.

    Returns
    -------
    str
        ``<METHOD> <host><path>``: no user, query or fragment.
    """
    parts = urlsplit(url)
    return f"{method} {parts.netloc.rpartition('@')[2]}{parts.path}"


def _kind(error: BaseException) -> str:
    """Name a failure to get an answer, in words that hold no URL.

    Parameters
    ----------
    error : BaseException
        What the standard library raised.

    Returns
    -------
    str
        The name of its class, or of the class of its reason.
    """
    if isinstance(error, urllib.error.URLError) and isinstance(
        error.reason, BaseException
    ):
        return type(error.reason).__name__
    return type(error).__name__


class _UrllibResponse:
    """An answer of the standard library's HTTP client, as a :class:`Response`.

    Parameters
    ----------
    answer : Any
        The ``http.client.HTTPResponse``, or the ``urllib.error.HTTPError``
        of an error status.
    request : str
        The request, as :func:`_where` names it.
    """

    def __init__(self, answer: Any, request: str) -> None:
        """Wrap an answer.

        Parameters
        ----------
        answer : Any
            The ``http.client.HTTPResponse``, or the ``urllib.error.HTTPError``
            of an error status.
        request : str
            The request, as :func:`_where` names it.
        """
        self._answer = answer
        self._request = request
        self.status: int = answer.status
        self.headers: Mapping[str, str] = {
            name.lower(): value for name, value in answer.headers.items()
        }

    def read(self, size: int = -1) -> bytes:
        """Read the body.

        Parameters
        ----------
        size : int
            The most bytes to read; all that is left if negative.

        Returns
        -------
        bytes
            What was read; empty at the end.

        Raises
        ------
        TransportError
            If the answer broke off or the time ran out.
        """
        try:
            return self._answer.read() if size < 0 else self._answer.read(size)
        except (OSError, http.client.HTTPException) as error:
            kind = _kind(error)
        raise TransportError(f"{self._request}: no answer ({kind}, while reading)")


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Follow no redirect: a 3xx is given back as an answer."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        """Refuse to follow a redirect, so that the key goes nowhere else.

        Giving no request, it leaves the 3xx to the standard library's
        handler of errors, which raises it as an ``HTTPError``: the
        transport's answer.

        Parameters
        ----------
        req : urllib.request.Request
            The request that was redirected.
        fp : Any
            The answer's body.
        code : int
            The answer's status.
        msg : str
            The answer's reason.
        headers : Any
            The answer's headers.
        newurl : str
            Where the answer redirects to.
        """


class UrllibTransport:
    """The transport of a run: the standard library's HTTPS client.

    An HTTP error status is an answer, not an exception. A redirect is not
    followed: the request carries the key, and the redirect's own status is
    the answer. Proxies named in the environment are used, and the server's
    certificate is checked.

    Parameters
    ----------
    handlers : Sequence[urllib.request.BaseHandler]
        Handlers to add to the standard library's own, or to take the place
        of the one of their kind: tests give one that answers in place of
        the network. None in a run.
    """

    def __init__(self, *, handlers: Sequence[urllib.request.BaseHandler] = ()) -> None:
        """Make the transport.

        Parameters
        ----------
        handlers : Sequence[urllib.request.BaseHandler]
            Handlers to add to the standard library's own, or to take the
            place of the one of their kind.
        """
        self._opener = urllib.request.build_opener(_RefuseRedirects, *handlers)

    @contextmanager
    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> Generator[Response]:
        """Send a request, and give its answer for the length of a block.

        Parameters
        ----------
        method : str
            The request's method.
        url : str
            Where to send it, an HTTPS URL with its query.
        headers : Mapping[str, str]
            Its headers.
        timeout : float
            How long to wait for the server, in seconds, at each step.

        Yields
        ------
        Response
            The answer, whatever its status; closed at the end of the block.

        Raises
        ------
        ValueError
            If the URL is not HTTPS, or the standard library cannot send the
            request. Nothing is sent.
        TransportError
            If no answer came.
        """
        request = _where(method, url)
        if urlsplit(url).scheme != "https":
            raise ValueError(f"{request}: only https is sent")
        # What the standard library raises may hold the URL, its query
        # included: its words are not passed on, and it is not chained.
        answer: Any = None
        failure: Exception | None = None
        try:
            answer = self._opener.open(
                urllib.request.Request(url, headers=dict(headers), method=method),
                timeout=timeout,
            )
        except urllib.error.HTTPError as error:
            answer = error
        except (OSError, http.client.HTTPException) as error:
            failure = TransportError(f"{request}: no answer ({_kind(error)})")
        except ValueError as error:
            failure = ValueError(
                f"{request}: the request cannot be sent ({type(error).__name__})"
            )
        if failure is not None:
            raise failure
        with answer:
            yield _UrllibResponse(answer, request)


class Limiter:
    """The rate limit of the requests to the API, counted in the store.

    At most ``limit`` requests are made in any ``window`` seconds. The time
    of each request is recorded in the store before the request is made, so
    that a process that starts after a crash, or another limiter on the same
    store, counts it. A recorded time later than the clock (the clock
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
        The window, in seconds; at most 600, as long as the store remembers
        a request.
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
            The window, in seconds; at most 600.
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
        if limit < 1 or not 0 < window <= _LONGEST_WINDOW:
            raise ValueError(
                f"a limit of {limit} requests in {window} s: there must be room"
                f" for one, in a window of at most {_LONGEST_WINDOW:.0f} s"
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
        than ``limit`` requests are in the window.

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
            ends = sorted(
                end
                for end in (
                    self._counted_at(at, now) + self._window
                    for at in self._store.request_times(now - self._window)
                )
                if end >= now
            )
            if len(ends) < self._limit:
                break
            # Once all but limit - 1 of them have left the window.
            # The window is closed: a request made exactly one window ago still
            # counts, so wait a moment past it.
            delay = ends[len(ends) - self._limit] - now + _PAST_THE_WINDOW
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


def _retry_after(value: str | None) -> int:
    """Read how long a 429 says to wait.

    Parameters
    ----------
    value : str or None
        The ``Retry-After`` header, if any.

    Returns
    -------
    int
        Its seconds, if it is a whole number of them; 0 if it is anything
        else (absent, a date, a fraction, a sign, rubbish).
    """
    text = (value or "").strip()
    if text.isascii() and text.isdigit():
        return int(text)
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
            The request, as :func:`_where` names it, and the body of the 200.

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
        self, path: str, query: Sequence[tuple[str, str]] = ()
    ) -> tuple[str, bytes]:
        """Ask the API until it answers, within the rate limit.

        Parameters
        ----------
        path : str
            The path after the API's address.
        query : Sequence[tuple[str, str]]
            The parameters, by name, in order. Each value is percent-encoded;
            a name is sent as it is.

        Returns
        -------
        tuple[str, bytes]
            The request, as :func:`_where` names it, and the body of the 200.

        Raises
        ------
        NotFound
            If the API answers 404.
        Refused
            If the API refuses the key, now or before.
        UnexpectedAnswer
            If the API answers with a status that is not expected, or a body
            longer than :data:`MOST_BODY_BYTES`.
        SyncStop
            At the third 429 of this client, or the tenth failure in a row.
        StoreError
            If the limiter's store cannot be read or written.
        """
        url = self._base_url + path
        if query:
            url += "?" + "&".join(
                f"{name}={quote(value, safe=_SAFE)}" for name, value in query
            )
        request = _where("GET", url)
        if self._refusal is not None:
            raise Refused(self._refusal)
        while True:
            self._limiter.wait()
            failure = None
            try:
                with self._transport.open(
                    "GET", url, self._headers, self._timeout
                ) as answer:
                    status = answer.status
                    retry_after = answer.headers.get("retry-after")
                    body = _body(answer, request) if status == 200 else b""
            except TransportError as error:
                failure = error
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
            The request, as :func:`_where` names it.
        retry_after : str or None
            The answer's ``Retry-After`` header, if any.

        Raises
        ------
        SyncStop
            At the third 429 of this client, or at one whose ``Retry-After``
            asks for more than 3600 s.
        StoreError
            If the limiter's store cannot be written.
        """
        self._rate_limits += 1
        asked = _retry_after(retry_after)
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
            The request, as :func:`_where` names it.
        kind : str
            What failed, in the words of the stop: the status, or ``no
            answer``.
        detail : str
            What failed, in the words of the log: the request and what
            became of it.

        Raises
        ------
        SyncStop
            At the tenth failure in a row.
        """
        self._failures += 1
        if self._failures >= _MOST_FAILURES:
            raise SyncStop(f"{request}: {kind}; {self._failures} failures in a row")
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
        The request, as :func:`_where` names it.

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
        The request, as :func:`_where` names it.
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
