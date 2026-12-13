"""The client of NZGD's API: it asks for the records, their files and their links.

The sync asks NZGD's API four things, all through :class:`NzgdApi`: how many
records there are (:meth:`NzgdApi.count`), a page of 50 records with their
files (:meth:`NzgdApi.page`), whether one record is still there
(:meth:`NzgdApi.record_exists`), and the signed links to the blobs of a
record's files (:meth:`NzgdApi.files`). It sends one request at a time,
keeps to the rate limit, and checks the shape of each answer. An answer of
another shape is :class:`UnexpectedAnswer`, with words that say what was
expected, and it stops the run. The one exception is the answer with the
links of a record: the fetch and ``gex sync verify`` note the event
``links not had``, and go on.

Where it sits in a run: ``common.make_client`` makes the client. The listing
(``listing.list_all``) asks for the count and the pages; ``run.py`` asks
whether a record that the listing lacks is still there; and
``record_links.Links`` asks for a record's links, in the fetch of a run and
in ``gex sync verify``.

When you would change it: when NZGD wants another request, such as a new
parameter, a new path or a new header. Read the recipe
``docs/tasks/adapt-to-an-api-change.md`` first, and teach the fake API of
the tests (``tests/sync/fake_api.py``) a new parameter or path too. Be
careful: the words of every stop are stored, in a run's ``report.txt`` and
``run.log``. Keep them as they are.

The details follow. The client sends one request at a time, through a
:class:`~geotech_extract.sync.transport.Transport` (the standard library's in
a run, :class:`~geotech_extract.sync.transport.UrllibTransport`; a made-up
one in tests). Every request it makes, a request asked again included,
first waits on a :class:`~geotech_extract.sync.limiter.Limiter`
(``sync/limiter.py``): at most 250 requests in any 300 s, and a margin of
2 s, counted in the sync's store, so that the limit holds across a restart.
Why 250 in 300 s: it is the rule that the group keeps towards NZGD, with one
client at a time, and it worked for about 104,600 requests to NZGD in
November 2026.

What an answer means:

- 200 is the answer. A body that is not JSON, or not of the shape asked
  for, or longer than :data:`MOST_BODY_BYTES` (64 MB; nothing of it is
  kept), is :class:`UnexpectedAnswer`.
- 404 is :class:`NotFound`: a record that has left NZGD, or never was. Where
  an answer must be found (the count, a page) it is :class:`UnexpectedAnswer`.
- 401 and 403 are :class:`Refused`: NZGD refuses the key, and that client
  asks nothing more. There are two exceptions: one record asked for
  directly (:meth:`NzgdApi.record_exists`), and a record's links
  (:meth:`NzgdApi.files`). For these, the client first asks for the count,
  which NZGD gives to any key that it accepts. If the count answers, the key
  is good, and only that record is refused: ``record_exists`` raises
  :class:`RecordRefused`, and ``files`` raises :class:`UnexpectedAnswer`.
  The client remembers nothing of it.
- 429 waits 300 s, or the wait given by ``Retry-After`` (seconds or a date) if
  longer, and asks again. A 429 that asks for more than an hour is
  :class:`SyncStop`, in words that give the seconds it asked for (the run
  holds the source's lock, so it does not wait that long); else the third
  429 of one client is. The wait is the limiter's (``Limiter.hold_off``),
  kept in the store, so that a client that starts after a stop waits too
  (at most an hour), then asks again. So no person need look after the
  third 429. After a 429 that asked for more than an hour, the rest of
  that wait must pass before the next run: the store does not keep it, and
  ``gex sync status`` names the time. A ``Retry-After`` of more than 20
  digits is :class:`UnexpectedAnswer` (the 300 s kept first).
- A 5xx, or no answer at all
  (:class:`~geotech_extract.sync.transport.TransportError`), waits 2, 4, 8,
  ... seconds (at most 300) and asks again. The tenth such failure in a row
  is :class:`~geotech_extract.sync.errors.FailuresInARow`. It is the only
  stop that a record stops a run for just once: if a later call of the same
  run meets it again at that record, the record is passed by
  (``sync/stops.py``). A 200 or a 404 ends the failures in a row. A 429
  neither counts as a failure nor ends them, so the failures before and
  after a 429 are counted together. Every other answer stops the client.
- Any other status (a redirect among them) is :class:`UnexpectedAnswer`.
- A request that the transport cannot send at all (its
  :class:`~geotech_extract.sync.transport.Unsendable`; for example, the
  address of a proxy in the environment that cannot be read) is
  :class:`SyncStop` at once: it would be the same at every try.

The key goes into one request header,
:data:`~geotech_extract.sync.transport.KEY_HEADER`, and nowhere else.
The words of every error are ``<METHOD> <host><path>: <status or kind>`` and
what that means: never the query, a header or the body. An error raised
while handling another is raised without it, so that a traceback does not
show the other's words either.

A signed link is a secret: it lives in a
:class:`~geotech_extract.sync.links.SignedLink`, which shows nothing of it
(``sync/links.py``, which also reads the answer that gives a record's files
and their links).
"""

import json
import logging
import math
import time
from collections.abc import Callable, Sequence
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any, NoReturn, TypeGuard
from urllib.parse import quote, urlsplit

from geotech_extract.sync.backoff import FailureRow
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.links import LinkedFile, parse_linked_files, visible_ascii
from geotech_extract.sync.transport import (
    BASE_URL,
    KEY_HEADER,
    MOST_DIGITS,
    READ_BYTES,
    Response,
    Transport,
    TransportError,
    Unsendable,
    header_number,
    where,
)

_log = logging.getLogger(__name__)

PAGE_SIZE = 50
"""How many records a page asks for: 50. Why: the group's earlier downloader
asked for 50, and called it the most that the API gives."""
MOST_BODY_BYTES = 64 * 2**20
"""The longest body of an answer that the client reads: 64 MB; a longer one
is an answer not expected. Why: set by hand when the sync was built
(December 2026); no study is recorded."""

_RATE_LIMIT_WAIT = 300.0
"""How long to wait after a 429, in seconds, unless ``Retry-After`` says
longer: 300. Why: the group's earlier downloader waited as long."""
_MOST_RATE_LIMITS = 3
"""The third 429 of one client stops it. Why: set by hand when the sync was
built (December 2026); no study is recorded."""
_LONGEST_RETRY_AFTER = 3600.0
"""The longest wait that a 429 may ask for, in seconds: 3600, an hour; a
longer one stops the run. Why: set by hand when the sync was built
(December 2026); no study is recorded."""
_SAFE = "$=,()'"
"""The characters of a parameter's value that are sent as they are."""


class Refused(SyncStop):
    """Raised when the API refuses the key (401, 403)."""


class NotFound(RuntimeError):  # noqa: N818 - an answer of the API, not a fault
    """Raised when the API answers 404: what was asked for is not there."""


class RecordRefused(RuntimeError):  # noqa: N818 - an answer of the API, not a fault
    """Raised when the API refuses one record asked for directly, the key accepted.

    Parameters
    ----------
    words : str
        The request, its status, and that the count answers.
    status : int
        The status, 401 or 403.

    Attributes
    ----------
    status : int
        As given.
    """

    def __init__(self, words: str, status: int) -> None:
        """Note the words and the status.

        Parameters
        ----------
        words : str
            The request, its status, and that the count answers.
        status : int
            The status, 401 or 403.
        """
        super().__init__(words)
        self.status = status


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
    return bool(key) and visible_ascii(key)


def is_whole(value: object) -> TypeGuard[int]:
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


def _retry_after(value: str | None, now: float) -> int | None:
    """Read how long a 429 says to wait.

    Parameters
    ----------
    value : str or None
        The ``Retry-After`` header, if any.
    now : float
        Time on the limiter's clock, in seconds since the Unix epoch.

    Returns
    -------
    int or None
        Its seconds, if it is a whole number of them of at most
        :data:`~geotech_extract.sync.transport.MOST_DIGITS` digits; None if
        it has more. For an HTTP date, the wait rounded up to whole
        seconds. For a past date or an unreadable header, zero.
    """
    number, too_long = header_number(value)
    if too_long:
        return None
    if number is not None:
        return number
    if not value:
        return 0
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is None:
            # The older asctime form of an HTTP date is also UTC.
            until = until.replace(tzinfo=UTC)
        return max(0, math.ceil(until.timestamp() - now))
    except (ValueError, OverflowError, OSError):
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
        # 120 s: the timeout of a request of the group's earlier downloader.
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
        self._timeout = timeout
        self._failures = FailureRow(sleep, _log)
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
        if not is_whole(value) or value < 0:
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
        if not is_whole(after_id) or after_id < 0:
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
        # A page is an object whose field "value" holds the list of records.
        # The words of the stop below name that field too. They are stored in
        # a run's report.txt, so keep them as they are.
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
        RecordRefused
            If the API refuses the request (401, 403) while the key is
            accepted: the count, asked for then (:meth:`count`), answers. It
            is that record's answer, and nothing is remembered.
        SyncStop
            If the run must stop (:class:`Refused`: the request and the count
            refused, the refusal remembered as for any request; or
            :class:`UnexpectedAnswer` among others).
        StoreError
            If the limiter's store cannot be read or written.
        """
        refusal = None
        try:
            request, body = self._ask(f"/Investigation/{record_id}", keep_refusal=False)
        except NotFound:
            return False
        except _Refusal as refused:
            refusal = refused
        if refusal is not None:
            self._stop_if_the_key_is_refused(refusal)
            raise RecordRefused(
                f"{refusal.request}: {refusal.status}, record {record_id} is refused"
                " while the key is accepted (the count answers)",
                refusal.status,
            )
        answer = _json(request, body)
        found = answer.get("Id") if isinstance(answer, dict) else None
        if not is_whole(found) or found != record_id:
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is not an object with the record's Id"
            )
        return True

    def files(self, record_id: int) -> list[LinkedFile]:
        """Ask for a record's files with their signed links (``Investigation/<id>/Files``).

        The answer is read by
        :func:`~geotech_extract.sync.links.parse_linked_files`.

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
            self._stop_if_the_key_is_refused(refusal)
            raise UnexpectedAnswer(
                f"{refusal.request}: {refusal.status}, the links of record"
                f" {record_id} are refused while the key is accepted (the count"
                " answers)"
            )
        return parse_linked_files(request, record_id, _json(request, body))

    def _stop_if_the_key_is_refused(self, refusal: _Refusal) -> None:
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
            The request, as :func:`~geotech_extract.sync.transport.where`
            names it, and the body of the 200.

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

    def _address(self, path: str, query: Sequence[tuple[str, str]]) -> str:
        """Make the URL of a request: the API's address, the path and the query.

        Parameters
        ----------
        path : str
            The path after the API's address.
        query : Sequence[tuple[str, str]]
            The parameters, by name, in order. Each value is percent-encoded,
            but for the characters of :data:`_SAFE`; a name is sent as it
            is.

        Returns
        -------
        str
            The URL; with ``?`` and the parameters, joined by ``&``, if there
            are any.
        """
        url = self._base_url + path
        if query:
            url += "?" + "&".join(
                f"{name}={quote(value, safe=_SAFE)}" for name, value in query
            )
        return url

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
            The parameters, by name, in order. Each value is percent-encoded,
            but for the characters of :data:`_SAFE`; a name is sent as it
            is.
        keep_refusal : bool
            Whether a refusal of this request (401, 403) is the key's,
            remembered and :class:`Refused`; else it is :class:`_Refusal`,
            for the caller to tell (:meth:`record_exists`, :meth:`files`).

        Returns
        -------
        tuple[str, bytes]
            The request, as :func:`~geotech_extract.sync.transport.where`
            names it, and the body of the 200.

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
            ``Unsendable``), in words of its own.
        StoreError
            If the limiter's store cannot be read or written.
        """
        url = self._address(path, query)
        request = where("GET", url)
        if self._refusal is not None:
            raise Refused(self._refusal)
        while True:
            self._limiter.wait()
            failure = None
            unsent = False
            try:
                with self._transport.open(
                    "GET", url, self._headers, self._timeout
                ) as answer:
                    status = answer.status
                    retry_after = answer.headers.get("retry-after")
                    body = _body(answer, request) if status == 200 else b""
            except TransportError as error:
                failure = error
            except Unsendable:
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
                self._failures.end()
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
            At a 429 whose ``Retry-After`` asks for more than 3600 s, in
            words that give the seconds it asked for; else at the third 429
            of this client.
        StoreError
            If the limiter's store cannot be written.
        """
        self._rate_limits += 1
        asked = _retry_after(retry_after, self._limiter.now())
        if asked is None:
            self._limiter.hold_off(_RATE_LIMIT_WAIT)
            raise UnexpectedAnswer(
                f"{request}: 429 with a Retry-After of more than {MOST_DIGITS}"
                " digits, an answer this client does not expect"
            )
        delay = min(max(_RATE_LIMIT_WAIT, asked), _LONGEST_RETRY_AFTER)
        self._limiter.hold_off(delay)
        # The long wait is tested first: at the third 429 too, the person
        # must read how long NZGD asked for. The store holds back for an
        # hour only, and ``gex sync status`` reads the seconds in these words.
        if asked > _LONGEST_RETRY_AFTER:
            raise SyncStop(
                f"{request}: 429; the API asks this client to wait {asked} s,"
                f" more than the {_LONGEST_RETRY_AFTER:.0f} s it waits"
            )
        if self._rate_limits >= _MOST_RATE_LIMITS:
            raise SyncStop(
                f"{request}: 429; the API has asked this client to slow down"
                f" {self._rate_limits} times"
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
        self._failures.failed(
            lambda failures: f"{request}: {kind}; {failures} failures in a row"
        )
        self._failures.wait(detail)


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
    while chunk := answer.read(min(READ_BYTES, MOST_BODY_BYTES + 1 - length)):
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
