"""What sends a request of the sync and gives its answer: the transport.

Every request of the sync, to NZGD's API and to its file store, goes
through a transport: it sends the request over the network and gives back
the answer. In a run the transport is :class:`UrllibTransport`, built on
Python's standard library. A test gives a made-up NZGD in its place, so
that no request leaves the computer (``tests/sync/fake_api.py``).

Where it sits in a run: the client of the API (``sync/client.py``) and the
client of the file store (``sync/blobs.py``) send every request through a
transport; ``common.default_transport`` makes the one of a run. This file
calls only the standard library.

When you would change it: :data:`BASE_URL` if NZGD moves its API, and
:data:`KEY_HEADER` if NZGD wants the key in another header. The recipe
``docs/tasks/adapt-to-an-api-change.md`` says how.

Be careful: the words of an error must never hold the query, a header or
the body of a request, for these may hold the key or a signed link. The
tests in ``tests/sync/test_transport.py`` hold this; they also hold that no
redirect is followed.

The details follow. A :class:`Transport` sends one request and gives its
answer, a :class:`Response`, for the length of a block, whatever its status: an
HTTP error status is an answer, not an exception. In a run it is
:class:`UrllibTransport`, the standard library's HTTPS client, which follows no
redirect; a test gives a made-up one. When no answer comes, or one breaks off
while it is read, it raises :class:`TransportError`; a request it cannot send
at all (not HTTPS, a URL the standard library refuses) is :class:`Unsendable`,
a ``ValueError``, raised before anything is sent.

The words of every error name the request as :func:`where` does,
``<METHOD> <host><path>``, and what became of it: never the query, a header
or the body. What the standard library raised is neither passed on nor
chained, since its words may hold the URL.
"""

import http.client
import urllib.error
import urllib.request
from collections.abc import Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import IO, Any, Protocol
from urllib.parse import urlsplit

BASE_URL = "https://api.nzgd.org.nz/v1"
"""Where NZGD's API is. Change it if NZGD moves its API. Until you change
it, a run stops: at a 301, 302, 307 or 308 if the old address redirects, as
the sync follows no redirect; else at ``404, where an answer must be found``,
or, if the old host no longer answers, at the tenth failure in a row. The
client of the API (``client.NzgdApi``) asks here. The host that a link to a
blob must not name (``blobs._API_HOST``) and the two fakes of the tests
(``tests/sync/fake_api.py``, ``tests/sync/fake_blobs.py``) are made from it,
so they change with it."""
KEY_HEADER = "NZGD-Subscription-Key"
"""The request header that carries the API key. Change it if NZGD wants the
key in another header. Only the client of the API (``client.NzgdApi``) sends
it. In the tests, the fake API (``tests/sync/fake_api.py``) reads it, and the
fake file store (``tests/sync/fake_blobs.py``) refuses a request that
carries it."""

READ_BYTES = 2**20
"""How much of a body is read at a time, at most."""
MOST_DIGITS = 20
"""The most digits of a number in a header that a client reads (``Content-Length``,
``Retry-After``): one of more is an answer not expected, refused before ``int``
is called (which is slow on thousands of digits, and refuses more than 4300)."""


def header_number(value: str | None) -> tuple[int | None, bool]:
    """Read a header that gives a whole number, as a client reads one.

    Parameters
    ----------
    value : str or None
        The header, if any; white space about it is passed by.

    Returns
    -------
    tuple[int or None, bool]
        Its number, if it is ASCII digits, at most :data:`MOST_DIGITS` of
        them, and False; None and True if it is ASCII digits, more of them
        (``int`` is not called: an answer not expected); None and False if
        it is anything else (absent, a date, a fraction, a sign, rubbish).
    """
    text = (value or "").strip()
    if not (text.isascii() and text.isdigit()):
        return None, False
    if len(text) > MOST_DIGITS:
        return None, True
    return int(text), False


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
        Unsendable
            If the request can never be sent: nothing is sent.
        TransportError
            If no answer came, or it broke off while it was read.
        """
        ...


class Unsendable(ValueError):  # noqa: N818 - the request, not a fault of the code
    """Raised before anything is sent, for a request the transport can never send.

    Its words name the request as :func:`where` does, and why.
    """


class TransportError(RuntimeError):
    """Raised when no answer came: the network failed, or the time ran out.

    Its words name the method, the host and the path, and the kind of
    failure: never the URL's query.
    """


def where(method: str, url: str) -> str:
    """Name a request for the words of an error: its method, host and path.

    The query is left out, as it may hold a secret (the signature of a
    signed link), and so are a user and a password written before the host,
    and a fragment.

    Parameters
    ----------
    method : str
        The request's method.
    url : str
        Its URL.

    Returns
    -------
    str
        ``<METHOD> <host><path>``, such as
        ``GET api.nzgd.org.nz/v1/Investigation``: no user, query or fragment.
    """
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]  # drop user:password@
    return f"{method} {host}{parts.path}"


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
        The request, as :func:`where` names it.
    """

    def __init__(self, answer: Any, request: str) -> None:
        """Wrap an answer.

        Parameters
        ----------
        answer : Any
            The ``http.client.HTTPResponse``, or the ``urllib.error.HTTPError``
            of an error status.
        request : str
            The request, as :func:`where` names it.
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
    """Follow no redirect, nor read where it points: a 3xx is given back as an answer."""

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
    ) -> None:
        """Refuse to follow a redirect, so that the key goes nowhere else.

        Its ``Location`` is not read: a value the standard library cannot
        parse would otherwise be raised as a request that cannot be sent.
        Giving nothing, it leaves the 3xx to the standard library's handler
        of errors, which raises it as an ``HTTPError``: the transport's
        answer.

        Parameters
        ----------
        req : urllib.request.Request
            The request that was redirected.
        fp : IO[bytes]
            The answer's body.
        code : int
            The answer's status.
        msg : str
            The answer's reason.
        headers : http.client.HTTPMessage
            The answer's headers.
        """

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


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
        Unsendable
            If the URL is not HTTPS, or the standard library cannot send the
            request (``http.client.InvalidURL`` among the reasons). Nothing
            is sent.
        TransportError
            If no answer came.
        """
        request = where(method, url)
        if urlsplit(url).scheme != "https":
            raise Unsendable(f"{request}: only https is sent")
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
        except (ValueError, http.client.InvalidURL) as error:
            # http.client refuses the URL before anything is sent, and would
            # at every try: not a failure to get an answer.
            failure = Unsendable(
                f"{request}: the request cannot be sent ({type(error).__name__})"
            )
        except (OSError, http.client.HTTPException) as error:
            failure = TransportError(f"{request}: no answer ({_kind(error)})")
        if failure is not None:
            raise failure
        with answer:
            yield _UrllibResponse(answer, request)
