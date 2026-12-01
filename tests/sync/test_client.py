import email.message
import http.client
import io
import socket
import urllib.error
import urllib.request
import urllib.response
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.sync.client import (
    BASE_URL,
    KEY_HEADER,
    MOST_BODY_BYTES,
    Limiter,
    NotFound,
    NzgdApi,
    Refused,
    Response,
    TransportError,
    UrllibTransport,
    sendable_key,
)
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.store import Store
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    make_api,
    record,
)

PAGE_QUERY = "$top=50&$orderby=Id%20asc&$filter=Id%20gt%20{}&$expand=Files"


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


def _records(count: int) -> list[dict[str, Any]]:
    return [
        record(
            number,
            files=[file_entry(file_id(number), f"made-up {number}.pdf")],
        )
        for number in range(1, count + 1)
    ]


# The limiter.


def test_the_251st_request_within_300_s_waits_until_the_first_is_300_s_old(
    store: Store,
) -> None:
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
    for _ in range(250):
        limiter.wait()
        time.now += 1.0

    assert time.sleeps == []
    limiter.wait()

    # The window is closed, so it waits a moment past the 300 s.
    assert time.sleeps == [pytest.approx(50.001)]
    assert time.now == pytest.approx(START + 300.001)
    assert store.request_times(START + 300.0) == [time.now]


def test_a_request_exactly_one_window_after_the_others_still_counts_them(
    store: Store,
) -> None:
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
    for _ in range(250):
        limiter.wait()
    time.now += 300.0

    limiter.wait()

    assert len(time.sleeps) == 1
    assert time.sleeps[0] > 0
    assert time.now > START + 300.0


def test_a_new_limiter_on_the_same_store_counts_the_requests_of_the_one_before(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    time = FakeTime()
    with Store(path) as store:
        limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
        for _ in range(250):
            limiter.wait()
    time.now += 10.0

    with Store(path) as store:
        Limiter(store, clock=time.clock, sleep=time.sleep).wait()

    assert time.sleeps == [pytest.approx(290.001)]


def test_a_request_is_recorded_before_wait_returns(store: Store) -> None:
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)

    limiter.wait()
    time.now += 2.5
    limiter.wait()

    assert store.request_times(0.0) == [START, START + 2.5]


def test_no_window_of_the_limiter_holds_more_than_the_limit(store: Store) -> None:
    time = FakeTime()
    limiter = Limiter(store, limit=5, window=10.0, clock=time.clock, sleep=time.sleep)
    steps = [0.0, 0.0, 0.5, 3.0, 0.25, 0.0, 0.0, 7.0, 0.1, 0.0, 11.0, 0.0, 2.0] * 5
    made = []
    for step in steps:
        time.now += step
        limiter.wait()
        made.append(time.now)

    assert made == store.request_times(0.0)
    for first in made:
        assert sum(first <= at < first + 10.0 for at in made) <= 5
    assert time.sleeps, "the steps were meant to reach the limit"


def test_a_request_recorded_later_than_now_counts_as_made_now(store: Store) -> None:
    # The clock stepped back an hour after 250 requests were made.
    for _ in range(250):
        store.add_request(START + 3600.0)
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)

    limiter.wait()
    for _ in range(249):
        time.now += 0.5
        limiter.wait()

    assert time.sleeps == [pytest.approx(300.001)]


def test_a_hold_off_delays_the_next_request_of_a_new_limiter_too(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sync.sqlite"
    time = FakeTime()
    with Store(path) as store:
        Limiter(store, clock=time.clock, sleep=time.sleep).hold_off(300.0)
        assert store.not_before() == START + 300.0
    time.now += 10.0

    with Store(path) as store:
        Limiter(store, clock=time.clock, sleep=time.sleep).wait()

        assert time.sleeps == [290.0]
        assert store.request_times(0.0) == [START + 300.0]


def test_a_hold_off_in_the_past_delays_nothing(store: Store) -> None:
    time = FakeTime()
    store.set_not_before(START - 5.0)

    Limiter(store, clock=time.clock, sleep=time.sleep).wait()

    assert time.sleeps == []


def test_a_hold_off_more_than_an_hour_ahead_is_an_hour(store: Store) -> None:
    # The clock stepped back a day after a hold-off was recorded.
    time = FakeTime()
    store.set_not_before(START + 86_400.0)

    Limiter(store, clock=time.clock, sleep=time.sleep).wait()

    assert time.sleeps == [3600.0]
    assert store.not_before() == START + 3600.0
    assert store.request_times(0.0) == [START + 3600.0]


@pytest.mark.parametrize(
    ("limit", "window"), [(0, 300.0), (250, 0.0), (250, -1.0), (250, 600.5)]
)
def test_a_limiter_without_room_for_a_request_or_memory_of_it_is_refused(
    store: Store, limit: int, window: float
) -> None:
    with pytest.raises(ValueError, match="limit"):
        Limiter(store, limit=limit, window=window)


# What the client asks.


def test_the_key_is_sent_in_its_header_and_nowhere_else(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    api = make_api(fake, store, FakeTime())

    api.count()
    api.page(0)
    api.record_exists(2)
    api.record_exists(9)

    assert len(fake.requests) == 4
    for request in fake.requests:
        assert request.method == "GET"
        assert request.headers == {
            KEY_HEADER: KEY,
            "Cache-Control": "no-cache",
            "Accept": "application/json",
        }
        assert KEY not in request.url


def test_count_asks_for_the_count(store: Store) -> None:
    fake = FakeNzgd(_records(3))

    assert make_api(fake, store, FakeTime()).count() == 3
    assert [request.url for request in fake.requests] == [
        f"{BASE_URL}/Investigation/$count"
    ]


def test_page_asks_after_an_id_with_its_parameters_percent_encoded(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(120))
    api = make_api(fake, store, FakeTime())

    first = api.page(0)
    third = api.page(100)

    assert [row["Id"] for row in first] == list(range(1, 51))
    assert [row["Id"] for row in third] == list(range(101, 121))
    assert first[0] == fake.records[0]
    assert [request.url for request in fake.requests] == [
        f"{BASE_URL}/Investigation?{PAGE_QUERY.format(0)}",
        f"{BASE_URL}/Investigation?{PAGE_QUERY.format(100)}",
    ]


def test_record_exists_is_true_for_a_record_and_false_for_a_404(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(3))
    api = make_api(fake, store, FakeTime())

    assert api.record_exists(2) is True
    assert api.record_exists(4) is False
    assert [request.url for request in fake.requests] == [
        f"{BASE_URL}/Investigation/2",
        f"{BASE_URL}/Investigation/4",
    ]


def test_every_request_is_given_the_time_out(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    time = FakeTime()
    api = NzgdApi(
        fake,
        KEY,
        Limiter(store, clock=time.clock, sleep=time.sleep),
        sleep=time.sleep,
        timeout=7.5,
    )

    api.count()
    make_api(fake, store, time).count()

    assert [request.timeout for request in fake.requests] == [7.5, 120.0]


def test_every_attempt_is_recorded_before_it_is_sent(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 503)
    fake.fail(2)
    fake.answer(3, 429)
    recorded = []

    class Watching:
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            recorded.append(len(store.request_times(0.0)))
            return fake.open(method, url, headers, timeout)

    time = FakeTime()
    api = NzgdApi(
        Watching(),
        KEY,
        Limiter(store, clock=time.clock, sleep=time.sleep),
        sleep=time.sleep,
    )

    assert api.count() == 3
    assert recorded == [1, 2, 3, 4]


# Refusals.


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_stops_and_nothing_more_is_asked(
    store: Store, status: int
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, status)
    api = make_api(fake, store, FakeTime())

    with pytest.raises(Refused, match=f"{status}"):
        api.count()
    with pytest.raises(Refused, match=f"{status}"):
        api.page(0)

    assert len(fake.requests) == 1
    assert issubclass(Refused, SyncStop)


def test_a_request_without_the_right_key_is_refused(store: Store) -> None:
    fake = FakeNzgd(_records(3))

    with pytest.raises(Refused):
        make_api(fake, store, FakeTime(), key="another-made-up-key").count()


@pytest.mark.parametrize("key", ["", "made up", "made-up\nkey", "made-up-kéy"])
def test_a_key_that_a_header_cannot_carry_is_refused_unsaid(
    store: Store, key: str
) -> None:
    with pytest.raises(ValueError, match="key") as raised:
        NzgdApi(FakeNzgd([]), key, Limiter(store))

    if key:
        assert key not in str(raised.value)
    assert not sendable_key(key)


def test_a_key_of_visible_ascii_can_be_sent() -> None:
    assert sendable_key(KEY)
    assert sendable_key("!~")


def test_an_address_that_is_not_https_is_refused(store: Store) -> None:
    with pytest.raises(ValueError, match="https"):
        NzgdApi(FakeNzgd([]), KEY, Limiter(store), base_url="http://made-up.test/v1")


# Rate limits.


@pytest.mark.parametrize("seconds", [400, 3600])
def test_a_429_waits_what_retry_after_says_when_that_is_longer(
    store: Store, seconds: int
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429, {"Retry-After": str(seconds)})
    time = FakeTime()

    assert make_api(fake, store, time).count() == 3
    assert time.sleeps == [seconds]
    assert len(fake.requests) == 2


@pytest.mark.parametrize("seconds", ["3601", "86400", "99999999999999999999999"])
def test_a_429_that_asks_for_more_than_an_hour_stops(
    store: Store, seconds: str
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429, {"Retry-After": seconds})
    time = FakeTime()

    with pytest.raises(SyncStop, match=f"to wait {seconds} s") as raised:
        make_api(fake, store, time).count()

    assert "3600" in str(raised.value)
    assert time.sleeps == []
    assert len(fake.requests) == 1
    # The next client waits the longest it would, an hour.
    assert store.not_before() == START + 3600.0


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Retry-After": "10"},
        {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
        {"Retry-After": "-500"},
        {"Retry-After": "4e5"},
        {"Retry-After": "12.5"},
        {"Retry-After": "7200.0"},
        {"Retry-After": "made-up rubbish"},
        {"Retry-After": ""},
    ],
)
def test_a_429_waits_300_s_otherwise(store: Store, headers: dict[str, str]) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429, headers)
    time = FakeTime()

    assert make_api(fake, store, time).count() == 3
    assert time.sleeps == [300]


def test_the_third_429_of_a_client_stops(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    for n in (1, 3, 4):
        fake.answer(n, 429)
    time = FakeTime()
    api = make_api(fake, store, time)

    assert api.count() == 3
    with pytest.raises(SyncStop, match="429"):
        api.page(0)

    assert time.sleeps == [300, 300]
    assert len(fake.requests) == 4


def test_the_wait_of_a_429_is_kept_for_a_client_that_starts_after_a_stop(
    store: Store,
) -> None:
    # The reviewer's probe: a run begun by hand right after a stop asked at once.
    fake = FakeNzgd(_records(3))
    for n in (1, 2, 3):
        fake.answer(n, 429, {"Retry-After": "400"})
    time = FakeTime()
    with pytest.raises(SyncStop, match="429"):
        make_api(fake, store, time).count()
    stopped_at = time.now
    assert time.sleeps == [400, 400]
    assert store.not_before() == stopped_at + 400.0

    assert make_api(fake, store, time).count() == 3

    assert time.sleeps == [400, 400, 400]
    assert store.request_times(0.0)[-1] == stopped_at + 400.0


def test_a_429_holds_off_through_the_limiter(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429)
    time = FakeTime()
    api_sleeps: list[float] = []
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
    api = NzgdApi(fake, KEY, limiter, sleep=api_sleeps.append)

    assert api.count() == 3

    assert api_sleeps == []
    assert time.sleeps == [300]
    assert store.not_before() == START + 300.0


# Failures.


def test_five_503_then_an_answer_is_answered_the_waits_doubling(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(3))
    for n in range(1, 6):
        fake.answer(n, 503)
    time = FakeTime()

    assert make_api(fake, store, time).count() == 3
    assert time.sleeps == [2, 4, 8, 16, 32]
    assert len(fake.requests) == 6


def test_ten_failures_in_a_row_stop(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    for n in range(1, 11):
        if n % 2:
            fake.answer(n, 500 + n)
        else:
            fake.fail(n)
    time = FakeTime()

    with pytest.raises(SyncStop, match="10 failures in a row"):
        make_api(fake, store, time).count()

    assert time.sleeps == [2, 4, 8, 16, 32, 64, 128, 256, 300]
    assert len(fake.requests) == 10


def test_an_answer_ends_the_row_of_failures(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    for n in [*range(1, 10), *range(11, 20)]:
        fake.answer(n, 502)
    time = FakeTime()
    api = make_api(fake, store, time)

    assert api.count() == 3
    assert api.record_exists(2)

    assert time.sleeps == [2, 4, 8, 16, 32, 64, 128, 256, 300] * 2


def test_a_404_ends_the_row_of_failures(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    for n in [*range(1, 10), *range(11, 20)]:
        fake.fail(n)
    api = make_api(fake, store, FakeTime())

    assert api.record_exists(4) is False
    assert api.record_exists(5) is False


# Answers of another shape.


@pytest.mark.parametrize("status", [201, 204, 301, 302, 400, 405, 418])
def test_a_status_the_client_does_not_expect_stops(store: Store, status: int) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, status, {"Location": "https://elsewhere.test/"}, b"3")

    with pytest.raises(UnexpectedAnswer, match=f"{status}"):
        make_api(fake, store, FakeTime()).count()

    assert len(fake.requests) == 1


@pytest.mark.parametrize("ask", ["count", "page"])
def test_a_404_where_an_answer_must_be_is_unexpected(store: Store, ask: str) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 404)
    api = make_api(fake, store, FakeTime())

    with pytest.raises(UnexpectedAnswer, match="404"):
        api.count() if ask == "count" else api.page(0)


@pytest.mark.parametrize(
    "body", [b"", b"twelve", b"{", b"NaN", b"Infinity", b"\xff\xfe\x00", b"[" * 100_000]
)
def test_a_body_that_is_not_json_is_unexpected(store: Store, body: bytes) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=body)

    with pytest.raises(UnexpectedAnswer, match="not JSON"):
        make_api(fake, store, FakeTime()).count()


@pytest.mark.parametrize(
    "body", [b'"3"', b"-1", b"true", b"3.0", b"{}", b"[3]", b"null"]
)
def test_a_count_that_is_not_a_count_is_unexpected(store: Store, body: bytes) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=body)

    with pytest.raises(UnexpectedAnswer, match="whole number"):
        make_api(fake, store, FakeTime()).count()


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b"{}",
        b'{"value": {}}',
        b'{"value": null}',
        b'{"values": []}',
        b'{"value": [1]}',
        b'{"value": [{"Id": 1}, []]}',
        b'{"value": [' + b",".join(b'{"Id": %d}' % n for n in range(1, 52)) + b"]}",
    ],
)
def test_a_page_of_another_shape_is_unexpected(store: Store, body: bytes) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=body)

    with pytest.raises(UnexpectedAnswer, match="not a page"):
        make_api(fake, store, FakeTime()).page(0)


@pytest.mark.parametrize(
    "body", [b"[]", b"{}", b'{"Id": 3}', b'{"Id": "2"}', b'{"Id": true}', b"2"]
)
def test_a_record_of_another_shape_is_unexpected(store: Store, body: bytes) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=body)

    with pytest.raises(UnexpectedAnswer, match="record's Id"):
        make_api(fake, store, FakeTime()).record_exists(2)


@pytest.mark.parametrize("after", [-1, True, 1.5])
def test_a_page_after_no_id_is_not_asked(store: Store, after: Any) -> None:
    fake = FakeNzgd(_records(3))

    with pytest.raises(ValueError, match="after"):
        make_api(fake, store, FakeTime()).page(after)

    assert fake.requests == []


# What an error says.


NO_ANSWER = None
LONG_WAIT = "a 429 that asks for two hours"


def _errors(store: Store) -> list[BaseException]:
    """Make every error the client raises, each from a fresh client."""
    errors: list[BaseException] = []

    def scripted(
        *scripts: tuple[int, int | str | None], ask: Callable[[NzgdApi], object]
    ) -> None:
        fake = FakeNzgd(_records(60))
        for n, status in scripts:
            if status is NO_ANSWER:
                fake.fail(n)
            elif status == LONG_WAIT:
                fake.answer(n, 429, {"Retry-After": "7200"})
            else:
                assert isinstance(status, int)
                fake.answer(n, status, body=b"not json")
        api = make_api(fake, store, FakeTime())
        with pytest.raises(RuntimeError) as raised:
            ask(api)
        errors.append(raised.value)

    def page(api: NzgdApi) -> object:
        return api.page(50)

    def exists(api: NzgdApi) -> object:
        return api.record_exists(5)

    for ask in (page, exists):
        scripted((1, 401), ask=ask)
        scripted((1, 403), ask=ask)
        scripted((1, 429), (2, 429), (3, 429), ask=ask)
        scripted((1, LONG_WAIT), ask=ask)
        scripted(*((n, 503) for n in range(1, 11)), ask=ask)
        scripted(*((n, NO_ANSWER) for n in range(1, 11)), ask=ask)
        scripted((1, 200), ask=ask)
        scripted((1, 302), ask=ask)
        scripted((1, 400), ask=ask)
    scripted((1, 404), ask=page)
    return errors


def test_no_error_carries_the_key_or_the_query(store: Store) -> None:
    errors = _errors(store)

    assert {type(error) for error in errors} == {Refused, SyncStop, UnexpectedAnswer}
    for error in errors:
        assert str(error).startswith("GET api.nzgd.org.nz/v1/Investigation")
        assert repr(error) == f"{type(error).__name__}({str(error)!r})"
        for secret in (KEY, "?", "$top", "$filter", "Id gt", "Id%20gt", "$select"):
            assert secret not in str(error)
        assert error.__cause__ is None
        assert error.__context__ is None or error.__suppress_context__


def test_an_error_names_the_method_the_host_and_the_path(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 401)

    with pytest.raises(Refused) as raised:
        make_api(fake, store, FakeTime()).record_exists(2)

    assert str(raised.value).startswith("GET api.nzgd.org.nz/v1/Investigation/2: 401")


def test_not_found_is_not_a_stop() -> None:
    assert not issubclass(NotFound, SyncStop)
    assert not issubclass(TransportError, SyncStop)
    assert issubclass(UnexpectedAnswer, SyncStop)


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


def test_only_https_is_sent() -> None:
    handler = Answering(lambda req: pytest.fail("nothing is to be sent"))

    transport = UrllibTransport(handlers=[handler])
    plain = "http://api.nzgd.org.nz/v1/Investigation?$top=1"

    with (
        pytest.raises(ValueError, match="https"),
        transport.open("GET", plain, {}, 1.0),
    ):
        pass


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


# The length of an answer.


def test_a_body_of_64_mb_is_read_whole(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=b" " * (MOST_BODY_BYTES - 1) + b"3")

    assert make_api(fake, store, FakeTime()).count() == 3


def test_a_body_longer_than_64_mb_stops_and_nothing_of_it_is_kept(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 200, body=b"3" + b" " * MOST_BODY_BYTES)

    with pytest.raises(UnexpectedAnswer) as raised:
        make_api(fake, store, FakeTime()).count()

    assert str(raised.value) == (
        "GET api.nzgd.org.nz/v1/Investigation/$count: 200, but the body is longer"
        " than 64 MB (67108864 bytes)"
    )
    assert MOST_BODY_BYTES == 64 * 2**20
    assert len(fake.requests) == 1
