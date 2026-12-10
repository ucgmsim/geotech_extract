import email.message
import http.client
import io
import socket
import urllib.error
import urllib.request
import urllib.response
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from geotech_extract.sync.transport import (
    BASE_URL,
    KEY_HEADER,
    MOST_DIGITS,
    TransportError,
    Unsendable,
    UrllibTransport,
    header_number,
    where,
)
from tests.sync.fake_api import KEY
from tests.sync.fake_blobs import HOST
from tests.sync.test_client import PAGE_QUERY

# The transport of the standard library, answered by a handler in place of
# the network.

URL = f"{BASE_URL}/Investigation?{PAGE_QUERY.format(0)}"


class Answer(urllib.response.addinfourl):
    """An answer as the standard library's handlers give one."""

    msg = "made up"


def _answer(status: int, headers: Mapping[str, str], body: bytes, url: str) -> Answer:
    message = email.message.Message()
    for name, value in headers.items():
        message[name] = value
    return Answer(io.BytesIO(body), message, url, status)


class Answering(urllib.request.HTTPSHandler):
    """Answers HTTPS requests in place of the network, and notes them."""

    def __init__(self, answer: Callable[[urllib.request.Request], Any]) -> None:
        super().__init__()
        self.answer = answer
        self.asked: list[urllib.request.Request] = []

    def https_open(self, req: urllib.request.Request) -> Any:
        self.asked.append(req)
        return self.answer(req)


def test_the_transport_sends_the_request_as_given() -> None:
    handler = Answering(
        lambda req: _answer(200, {"Content-Type": "text/plain"}, b"made up", URL)
    )
    transport = UrllibTransport(handlers=[handler])

    with transport.open("GET", URL, {KEY_HEADER: KEY, "Accept": "x/y"}, 9.5) as answer:
        assert answer.status == 200
        assert answer.headers == {"content-type": "text/plain"}
        assert answer.read() == b"made up"

    (asked,) = handler.asked
    assert asked.full_url == URL
    assert asked.get_method() == "GET"
    assert asked.timeout == 9.5
    assert asked.get_header(KEY_HEADER.capitalize()) == KEY
    assert asked.get_header("Accept") == "x/y"


@pytest.mark.parametrize("status", [404, 429, 503])
def test_an_http_error_status_is_an_answer(status: int) -> None:
    handler = Answering(
        lambda req: _answer(status, {"Retry-After": "12"}, b"made-up words", URL)
    )

    with UrllibTransport(handlers=[handler]).open("GET", URL, {}, 1.0) as answer:
        assert answer.status == status
        assert answer.headers == {"retry-after": "12"}
        assert answer.read(4) == b"made"


def test_a_redirect_is_not_followed() -> None:
    handler = Answering(
        lambda req: _answer(302, {"Location": "https://elsewhere.test/x"}, b"", URL)
    )

    with UrllibTransport(handlers=[handler]).open(
        "GET", URL, {KEY_HEADER: KEY}, 1.0
    ) as answer:
        assert answer.status == 302

    assert len(handler.asked) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    "location",
    [
        "https://[bad",
        "javascript:alert(1)",
        "https://elsewhere.test/x?sig=made-up",
        "https://\u00e9lsewhere.test/x",
        "",
    ],
)
def test_a_redirect_is_an_answer_whatever_its_location(
    status: int, location: str
) -> None:
    # The Location is never parsed: a 3xx is given back as it came.
    handler = Answering(lambda req: _answer(status, {"Location": location}, b"", URL))

    with UrllibTransport(handlers=[handler]).open(
        "GET", URL, {KEY_HEADER: KEY}, 1.0
    ) as answer:
        assert answer.status == status

    assert len(handler.asked) == 1


def test_only_https_is_sent() -> None:
    handler = Answering(lambda req: pytest.fail("nothing is to be sent"))

    transport = UrllibTransport(handlers=[handler])
    plain = "http://api.nzgd.org.nz/v1/Investigation?$top=1"

    with (
        pytest.raises(ValueError, match="https"),
        transport.open("GET", plain, {}, 1.0),
    ):
        pass


@pytest.mark.parametrize(
    ("url", "refused"),
    [
        ("http://api.nzgd.org.nz/v1/Investigation", None),
        (URL, ValueError("made up: refused before anything is sent")),
        (URL, http.client.InvalidURL("made up: refused before anything is sent")),
    ],
)
def test_a_request_that_can_never_be_sent_is_unsendable_a_value_error(
    url: str, refused: BaseException | None
) -> None:
    handler = Answering(
        (lambda req: pytest.fail("nothing is to be sent"))
        if refused is None
        else _raise(refused)
    )

    transport = UrllibTransport(handlers=[handler])

    with pytest.raises(Unsendable) as raised, transport.open("GET", url, {}, 1.0):
        pass

    assert isinstance(raised.value, ValueError)


def _raise(error: BaseException) -> Callable[[urllib.request.Request], Any]:
    def answer(req: urllib.request.Request) -> Any:
        raise error

    return answer


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(socket.gaierror(-2, f"no such name {URL}")),
        urllib.error.URLError(f"made up words about {URL}"),
        urllib.error.URLError(TimeoutError(f"timed out asking {URL}")),
        TimeoutError(f"timed out asking {URL}"),
        ConnectionResetError(f"reset asking {URL}"),
        OSError(f"made up words about {URL}"),
        http.client.RemoteDisconnected(f"made up words about {URL}"),
        http.client.BadStatusLine(f"made up words about {URL}"),
    ],
)
def test_no_answer_is_a_transport_error_that_holds_no_url(
    error: BaseException,
) -> None:
    transport = UrllibTransport(handlers=[Answering(_raise(error))])

    with (
        pytest.raises(TransportError) as raised,
        transport.open("GET", URL, {KEY_HEADER: KEY}, 1.0),
    ):
        pass

    text = str(raised.value)
    assert text.startswith("GET api.nzgd.org.nz/v1/Investigation: no answer")
    assert repr(raised.value) == f"TransportError({text!r})"
    assert "?" not in text
    assert "made up words" not in text
    assert KEY not in text
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None or raised.value.__suppress_context__


@pytest.mark.parametrize(
    "error",
    [http.client.IncompleteRead(b"made up", 10), TimeoutError(f"timed out on {URL}")],
)
def test_an_answer_that_breaks_off_is_a_transport_error(error: BaseException) -> None:
    class Breaking(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise error

    def answer(req: urllib.request.Request) -> Any:
        return Answer(Breaking(b"made up"), email.message.Message(), URL, 200)

    transport = UrllibTransport(handlers=[Answering(answer)])

    with (
        transport.open("GET", URL, {}, 1.0) as response,
        pytest.raises(TransportError) as raised,
    ):
        response.read()

    assert "?" not in str(raised.value)
    assert raised.value.__context__ is None or raised.value.__suppress_context__


def test_a_request_urllib_cannot_send_is_refused_in_words_of_its_own() -> None:
    handler = Answering(_raise(ValueError(f"Invalid header value {KEY!r} for {URL}")))

    transport = UrllibTransport(handlers=[handler])

    with (
        pytest.raises(ValueError, match="cannot be sent") as raised,
        transport.open("GET", URL, {KEY_HEADER: KEY}, 1.0),
    ):
        pass

    assert KEY not in str(raised.value)
    assert "?" not in str(raised.value)
    assert raised.value.__context__ is None or raised.value.__suppress_context__


class Unconnected(urllib.request.HTTPSHandler):
    """Makes a request as in a run, up to the connection, which it never makes."""

    def https_open(self, req: urllib.request.Request) -> Any:
        class Connection(http.client.HTTPSConnection):
            def connect(self) -> None:
                raise AssertionError("a test makes no connection")

        return self.do_open(Connection, req)


@pytest.mark.parametrize(
    "netloc", [f"u:p@{HOST}", "made%0Aup.test", "made%20up.test", "made%00up.test"]
)
def test_a_url_the_standard_library_refuses_is_not_sent(netloc: str) -> None:
    # http.client's InvalidURL is no answer of the server: it would be the
    # same at every try. It is refused as a request that cannot be sent.
    url = f"https://{netloc}/c/MadeUpPath.pdf?sv=1&sig=MadeUpSig"
    transport = UrllibTransport(handlers=[Unconnected()])

    with (
        pytest.raises(ValueError, match=r"cannot be sent \(InvalidURL\)") as raised,
        transport.open("GET", url, {}, 1.0),
    ):
        pass

    assert "sig" not in str(raised.value)
    assert "?" not in str(raised.value)
    assert raised.value.__context__ is None or raised.value.__suppress_context__


# The name of a request in the words of an error.


def test_where_names_neither_a_user_nor_a_password() -> None:
    # Only a user and a password written into BASE_URL could reach where():
    # the words of an error would then show the password. The host keeps its
    # port and its letters as written. (The URL is put together from its
    # parts, so that the check of the repository for e-mail addresses does
    # not take the password and the host for one.)
    user, password, host = "MadeUpUser", "MadeUpPassword", "MadeUp.test:8443"
    url = f"https://{user}:{password}@{host}/v1/Investigation?sig=MadeUpSig#part"

    assert where("GET", url) == "GET MadeUp.test:8443/v1/Investigation"


# A header that gives a whole number.


@pytest.mark.parametrize(
    ("value", "read"),
    [
        ("0", (0, False)),
        (" 12 ", (12, False)),
        ("\t30\n", (30, False)),
        ("9" * MOST_DIGITS, (int("9" * MOST_DIGITS), False)),
        ("9" * (MOST_DIGITS + 1), (None, True)),
        ("0" * 5000, (None, True)),
        (None, (None, False)),
        ("", (None, False)),
        ("-1", (None, False)),
        ("+1", (None, False)),
        ("1.5", (None, False)),
        ("1e3", (None, False)),
        ("3 0", (None, False)),
        ("\u0661\u0662", (None, False)),
        ("Wed, 21 Oct 2026 07:28:00 GMT", (None, False)),
    ],
)
def test_a_header_of_a_whole_number_is_read_with_at_most_20_digits(
    value: str | None, read: tuple[int | None, bool]
) -> None:
    assert header_number(value) == read
