import contextlib
import json
import logging
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.sync import transport
from geotech_extract.sync.client import (
    MOST_BODY_BYTES,
    NotFound,
    NzgdApi,
    RecordRefused,
    Refused,
    sendable_key,
)
from geotech_extract.sync.errors import FailuresInARow, SyncStop, UnexpectedAnswer
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.links import LinkedFile, SignedLink
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import (
    BASE_URL,
    KEY_HEADER,
    Response,
    TransportError,
)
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
from tests.sync.fake_blobs import FakeBlobs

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

    # It waits past the 300 s by the margin of 2 s.
    assert time.sleeps == [52.0]
    assert time.now == START + 302.0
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

    assert time.sleeps == [292.0]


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


def test_no_302_s_hold_more_than_250_requests_burst_or_not(store: Store) -> None:
    # The margin holds for every request after a burst too, not only the
    # first: the API counts a request when it arrives, our clock when it is
    # sent (found by a security review).
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
    made = []
    for step in [0.0] * 250 + [0.5, 1.0, 0.0, 1.9, 0.25] * 60:
        time.now += step
        limiter.wait()
        made.append(time.now)

    for first in made:
        assert sum(first <= at < first + 302.0 for at in made) <= 250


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

    assert time.sleeps == [302.0]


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


def test_the_limiters_wait_is_logged_by_the_clients_logger_as_it_was(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    # A run's log names the logger of each line: the limiter's lines keep the
    # client's, whose module it was in.
    caplog.set_level(logging.DEBUG, logger="geotech_extract.sync")
    time = FakeTime()
    store.set_not_before(START + 5.0)

    Limiter(store, clock=time.clock, sleep=time.sleep).wait()

    assert [(record.name, record.getMessage()) for record in caplog.records] == [
        (
            "geotech_extract.sync.client",
            "waiting 5 s before the next request to the API, as it asked",
        )
    ]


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


def test_an_address_sends_the_characters_of_safe_as_they_are(store: Store) -> None:
    # No value that the client sends today holds a character of _SAFE, so
    # made-up values are given here: the first holds each of them, the
    # second others, which are percent-encoded. The names are sent as they
    # are.
    api = make_api(FakeNzgd([]), store, FakeTime())
    query = [("$select", "made$up=1,(2)'3"), ("$filter", "a b&c#d/e%f?g")]

    assert api._address("/Investigation", query) == (
        f"{BASE_URL}/Investigation"
        "?$select=made$up=1,(2)'3&$filter=a%20b%26c%23d%2Fe%25f%3Fg"
    )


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


def test_the_made_up_record_route_gives_the_row_without_its_files(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(3))

    with fake.open(
        "GET", f"{BASE_URL}/Investigation/2", {KEY_HEADER: KEY}, 1.0
    ) as answer:
        given = json.loads(answer.read())

    assert answer.status == 200
    assert "Files" not in given
    assert fake.records[1]["Files"]
    assert given.pop("@odata.context")
    assert given == {
        name: value for name, value in fake.records[1].items() if name != "Files"
    }
    assert make_api(fake, store, FakeTime()).record_exists(2) is True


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


def test_a_request_the_transport_cannot_send_stops_in_one_line_once(
    store: Store,
) -> None:
    # The transport's Unsendable ("cannot be sent": an unreadable proxy
    # address, say) would be the same at every try: a stop, asked once. Its
    # words here hold the whole URL and the key: the worst a transport does.
    sent = []

    class Unsendable:
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            sent.append(url)
            raise transport.Unsendable(
                f"{method} {url} {dict(headers)}: cannot be sent"
            )

    time = FakeTime()
    api = NzgdApi(Unsendable(), KEY, Limiter(store, clock=time.clock, sleep=time.sleep))

    with pytest.raises(SyncStop) as raised:
        api.page(0)

    words = str(raised.value)
    assert words.startswith("GET api.nzgd.org.nz/v1/Investigation: ")
    assert "cannot be sent" in words
    assert "\n" not in words
    for secret in (KEY, "?", "$top", "$filter", "Id gt", "Id%20gt"):
        assert secret not in words
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None or raised.value.__suppress_context__
    assert not isinstance(raised.value, FailuresInARow)
    assert len(sent) == 1
    assert time.sleeps == []


def test_a_value_error_once_answered_is_not_taken_for_a_request_not_sent(
    store: Store,
) -> None:
    class Breaking:
        status = 200
        headers: Mapping[str, str] = {}

        def read(self, size: int = -1) -> bytes:
            raise ValueError("made up: a fault while the body is read")

    class Answering:
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            return contextlib.nullcontext(Breaking())

    time = FakeTime()
    api = NzgdApi(Answering(), KEY, Limiter(store, clock=time.clock, sleep=time.sleep))

    with pytest.raises(ValueError, match="made up: a fault while the body is read"):
        api.count()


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


@pytest.mark.parametrize("seconds", ["3601", "86400", "99999999999999999999"])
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
        {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"},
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


@pytest.mark.parametrize("digits", [21, 23, 5000])
def test_a_retry_after_of_more_than_20_digits_is_an_answer_not_expected(
    store: Store, digits: int
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429, {"Retry-After": "9" * digits})
    time = FakeTime()

    with pytest.raises(UnexpectedAnswer) as raised:
        make_api(fake, store, time).count()

    words = str(raised.value)
    assert words == (
        "GET api.nzgd.org.nz/v1/Investigation/$count: 429 with a Retry-After of"
        " more than 20 digits, an answer this client does not expect"
    )
    assert time.sleeps == []
    assert len(fake.requests) == 1
    # The wait a 429 asks for at least is kept, as for any 429.
    assert store.not_before() == START + 300.0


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


@pytest.mark.parametrize("as_date", [False, True], ids=["seconds", "http-date"])
def test_the_third_429_gives_the_seconds_when_it_asks_for_more_than_an_hour(
    store: Store, as_date: bool
) -> None:
    # The guides tell the person to read the seconds in the stop's words, so
    # the words of the long wait come before those of the third 429.
    from email.utils import formatdate

    fake = FakeNzgd(_records(3))
    fake.answer(1, 429)
    fake.answer(2, 429)
    # The first two waits take 600 s. The third 429 asks for two hours more.
    asked = formatdate(START + 600 + 7200, usegmt=True) if as_date else "7200"
    fake.answer(3, 429, {"Retry-After": asked})
    time = FakeTime()

    with pytest.raises(SyncStop) as raised:
        make_api(fake, store, time).count()

    assert str(raised.value) == (
        "GET api.nzgd.org.nz/v1/Investigation/$count: 429; the API asks this"
        " client to wait 7200 s, more than the 3600 s it waits"
    )
    assert time.sleeps == [300, 300]
    assert len(fake.requests) == 3
    # The store holds back for an hour, as after any stop for a long wait.
    assert store.not_before() == START + 600 + 3600.0


def test_the_third_429_that_asks_for_an_hour_or_less_keeps_its_words(
    store: Store,
) -> None:
    fake = FakeNzgd(_records(3))
    fake.answer(1, 429)
    fake.answer(2, 429)
    fake.answer(3, 429, {"Retry-After": "3600"})
    time = FakeTime()

    with pytest.raises(SyncStop) as raised:
        make_api(fake, store, time).count()

    assert str(raised.value) == (
        "GET api.nzgd.org.nz/v1/Investigation/$count: 429; the API has asked"
        " this client to slow down 3 times"
    )
    assert store.not_before() == START + 600 + 3600.0


def test_the_wait_of_a_429_is_kept_for_a_client_that_starts_after_a_stop(
    store: Store,
) -> None:
    # A reviewer's probe: a run begun by hand right after a stop asked at once.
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


def test_the_tenth_failure_in_a_row_is_a_stop_of_its_own_class(store: Store) -> None:
    fake = FakeNzgd(_records(3))
    for n in range(1, 11):
        fake.answer(n, 500)

    with pytest.raises(FailuresInARow, match="10 failures in a row"):
        make_api(fake, store, FakeTime()).count()


@pytest.mark.parametrize("retry_after", [None, "7200"])
def test_a_stop_for_a_429_is_not_one_of_failures_in_a_row(
    store: Store, retry_after: str | None
) -> None:
    fake = FakeNzgd(_records(3))
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    for n in (1, 2, 3):
        fake.answer(n, 429, headers)

    with pytest.raises(SyncStop, match="429") as raised:
        make_api(fake, store, FakeTime()).count()

    assert not isinstance(raised.value, FailuresInARow)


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


def test_a_429_neither_counts_in_the_row_of_failures_nor_ends_it(
    store: Store,
) -> None:
    # A case found by a review: five 503s, a 429, then 503s: the tenth 503
    # stops, the 429 between them not counted and the row not ended by it.
    fake = FakeNzgd(_records(3))
    for n in range(1, 21):
        fake.answer(n, 429 if n == 6 else 503)

    with pytest.raises(FailuresInARow, match="10 failures in a row"):
        make_api(fake, store, FakeTime()).count()

    assert len(fake.requests) == 11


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


def test_files_gives_each_file_of_a_record_with_its_signed_link(
    store: Store,
) -> None:
    time = FakeTime()
    files = FakeBlobs(time)
    fake = FakeNzgd(
        [
            record(11, files=[file_entry(file_id(9), "other.pdf")]),
            record(
                12,
                files=[
                    file_entry(file_id(1), "made-up 1.pdf"),
                    file_entry(file_id(2), "made-up 2.xls", FileSize=None),
                ],
            ),
        ],
        blobs=files,
    )

    got = make_api(fake, store, time).files(12)

    assert got == [
        LinkedFile(file_id(1), "made-up 1.pdf", SignedLink(files.link(12, file_id(1)))),
        LinkedFile(file_id(2), "made-up 2.xls", SignedLink(files.link(12, file_id(2)))),
    ]
    assert [request.url for request in fake.requests] == [
        f"{BASE_URL}/Investigation/12/Files"
    ]


def test_files_of_a_record_without_files_is_an_empty_list(store: Store) -> None:
    fake = FakeNzgd([record(12)], blobs=FakeBlobs(FakeTime()))

    assert make_api(fake, store, FakeTime()).files(12) == []


def _two_records() -> tuple[FakeNzgd, FakeBlobs, FakeTime]:
    time = FakeTime()
    files = FakeBlobs(time)
    fake = FakeNzgd(
        [
            record(12, files=[file_entry(file_id(1), "made-up 1.pdf")]),
            record(13, files=[file_entry(file_id(2), "made-up 2.pdf")]),
        ],
        blobs=files,
    )
    return fake, files, time


@pytest.mark.parametrize("status", [401, 403])
def test_a_record_refused_while_the_key_is_accepted_is_an_unexpected_answer(
    store: Store, status: int
) -> None:
    fake, files, time = _two_records()
    fake.answer(1, status)
    api = make_api(fake, store, time)

    with pytest.raises(UnexpectedAnswer) as raised:
        api.files(12)

    assert str(raised.value) == (
        f"GET api.nzgd.org.nz/v1/Investigation/12/Files: {status}, the links of"
        " record 12 are refused while the key is accepted (the count answers)"
    )
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    for secret in (KEY, "?", "sig="):
        assert secret not in str(raised.value)
    # The count was asked, through the limiter: two requests counted.
    assert [request.path for request in fake.requests] == [
        "/Investigation/12/Files",
        "/Investigation/$count",
    ]
    assert len(store.request_times(0.0)) == 2
    # Nothing is remembered: the next record is asked, and answers.
    assert api.files(13) == [
        LinkedFile(file_id(2), "made-up 2.pdf", SignedLink(files.link(13, file_id(2))))
    ]
    assert len(fake.requests) == 3
    assert api.count() == 2


@pytest.mark.parametrize("status", [401, 403])
def test_a_record_refused_with_the_count_refused_too_is_the_key_refused(
    store: Store, status: int
) -> None:
    fake, _, time = _two_records()
    fake.answer(1, status)
    fake.answer(2, 403)
    api = make_api(fake, store, time)

    with pytest.raises(Refused) as raised:
        api.files(12)

    words = f"GET api.nzgd.org.nz/v1/Investigation/12/Files: {status}, the API refuses the key"
    assert str(raised.value) == words
    assert raised.value.__context__ is None
    # Remembered, as for any request: nothing more is asked.
    for ask in (lambda: api.files(13), api.count, lambda: api.page(0)):
        with pytest.raises(Refused, match="Investigation/12/Files"):
            ask()
    assert len(fake.requests) == 2


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_of_any_other_request_is_the_key_refused_at_once(
    store: Store, status: int
) -> None:
    for ask in (
        lambda api: api.count(),
        lambda api: api.page(0),
    ):
        fake, _, time = _two_records()
        fake.answer(1, status)
        api = make_api(fake, store, time)
        with pytest.raises(Refused):
            ask(api)
        assert len(fake.requests) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_a_record_asked_for_and_refused_while_the_count_answers_is_refused_alone(
    store: Store, status: int
) -> None:
    fake, _, time = _two_records()
    fake.answer(1, status)
    api = make_api(fake, store, time)

    with pytest.raises(RecordRefused) as raised:
        api.record_exists(12)

    assert str(raised.value) == (
        f"GET api.nzgd.org.nz/v1/Investigation/12: {status}, record 12 is refused"
        " while the key is accepted (the count answers)"
    )
    assert raised.value.status == status
    assert raised.value.__context__ is None
    assert [request.path for request in fake.requests] == [
        "/Investigation/12",
        "/Investigation/$count",
    ]
    assert len(store.request_times(0.0)) == 2
    # Nothing is remembered: the next record is asked, and answers.
    assert api.record_exists(13) is True
    assert api.count() == 2


@pytest.mark.parametrize("status", [401, 403])
def test_a_record_asked_for_and_refused_with_the_count_refused_too_is_the_key_refused(
    store: Store, status: int
) -> None:
    fake, _, time = _two_records()
    fake.answer(1, status)
    fake.answer(2, 401)
    api = make_api(fake, store, time)

    with pytest.raises(Refused) as raised:
        api.record_exists(12)

    words = (
        f"GET api.nzgd.org.nz/v1/Investigation/12: {status}, the API refuses the key"
    )
    assert str(raised.value) == words
    assert raised.value.__context__ is None
    # Remembered, as for any request: nothing more is asked.
    for ask in (lambda: api.record_exists(13), api.count, lambda: api.page(0)):
        with pytest.raises(Refused, match="Investigation/12:"):
            ask()
    assert len(fake.requests) == 2


def test_files_of_a_record_that_is_not_there_is_not_found(store: Store) -> None:
    fake = FakeNzgd([record(12)], blobs=FakeBlobs(FakeTime()))

    with pytest.raises(NotFound) as raised:
        make_api(fake, store, FakeTime()).files(13)

    assert str(raised.value) == "GET api.nzgd.org.nz/v1/Investigation/13/Files: 404"


def test_a_file_id_named_twice_gives_one_linked_file_its_first_entrys(
    store: Store,
) -> None:
    time = FakeTime()
    files = FakeBlobs(time)
    fake = FakeNzgd(
        [
            record(
                12,
                files=[
                    file_entry(file_id(2), "second.pdf"),
                    file_entry(file_id(1), "first.pdf"),
                    file_entry(file_id(2), "second again.pdf"),
                ],
            )
        ],
        blobs=files,
    )

    got = make_api(fake, store, time).files(12)

    assert [(linked.file_id, linked.name) for linked in got] == [
        (file_id(2), "second.pdf"),
        (file_id(1), "first.pdf"),
    ]


def test_files_reads_only_the_three_fields_it_needs(store: Store) -> None:
    body = json.dumps(
        [
            {
                "fileId": "a",
                "fileName": "",
                "sasUri": "https://made-up.test/a",
                "fileSize": "not a size",
                "FileId": None,
            }
        ]
    ).encode()
    fake = FakeNzgd([record(12)])
    fake.answer(1, 200, body=body)

    got = make_api(fake, store, FakeTime()).files(12)

    assert got == [LinkedFile("a", "", SignedLink("https://made-up.test/a"))]


GOOD_ENTRY = {
    "fileId": "MadeUpMarkerId",
    "fileName": "MadeUpMarker.pdf",
    "sasUri": "https://MadeUpMarker.test/c?MadeUpMarker=1",
}


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({}, "are not a list"),
        (None, "are not a list"),
        ("MadeUpMarker", "are not a list"),
        ({"value": [GOOD_ENTRY]}, "are not a list"),
        ([1], "entry 0 of record 12's files is not an object"),
        ([GOOD_ENTRY, "MadeUpMarker"], "entry 1 of record 12's files is not an object"),
        ([GOOD_ENTRY, []], "entry 1 of record 12's files is not an object"),
        (
            [{**GOOD_ENTRY, "fileId": ""}],
            "entry 0 of record 12's files has no fileId",
        ),
        (
            [{**GOOD_ENTRY, "fileId": 7}],
            "entry 0 of record 12's files has no fileId",
        ),
        (
            [GOOD_ENTRY, {**GOOD_ENTRY, "fileId": None}],
            "entry 1 of record 12's files has no fileId",
        ),
        (
            [{name: GOOD_ENTRY[name] for name in ("fileName", "sasUri")}],
            "entry 0 of record 12's files has no fileId",
        ),
        (
            [{**GOOD_ENTRY, "fileName": 3}],
            "entry 0 of record 12's files has no fileName",
        ),
        (
            [{name: GOOD_ENTRY[name] for name in ("fileId", "sasUri")}],
            "entry 0 of record 12's files has no fileName",
        ),
        (
            [{name: GOOD_ENTRY[name] for name in ("fileId", "fileName")}],
            "entry 0 of record 12's files has no sasUri",
        ),
        (
            [{**GOOD_ENTRY, "sasUri": "http://MadeUpMarker.test/c"}],
            "entry 0 of record 12's files has no sasUri",
        ),
        (
            [{**GOOD_ENTRY, "sasUri": "HTTPS://MadeUpMarker.test/c"}],
            "entry 0 of record 12's files has no sasUri",
        ),
        (
            [{**GOOD_ENTRY, "sasUri": " https://MadeUpMarker.test/c"}],
            "entry 0 of record 12's files has no sasUri",
        ),
        (
            [{**GOOD_ENTRY, "sasUri": ["https://MadeUpMarker.test/c"]}],
            "entry 0 of record 12's files has no sasUri",
        ),
        (
            [{"FileId": "a", "FileName": "b", "SasUri": "https://MadeUpMarker.test/c"}],
            "entry 0 of record 12's files has no fileId",
        ),
    ],
)
def test_files_of_another_shape_are_unexpected(
    store: Store, body: Any, words: str
) -> None:
    fake = FakeNzgd([record(12)])
    fake.answer(1, 200, body=json.dumps(body).encode())

    with pytest.raises(UnexpectedAnswer) as raised:
        make_api(fake, store, FakeTime()).files(12)

    said = str(raised.value)
    assert said.startswith("GET api.nzgd.org.nz/v1/Investigation/12/Files: 200, but ")
    assert words in said
    assert "record 12" in said
    assert "MadeUpMarker" not in said


def test_the_request_for_the_links_waits_on_the_limiter(store: Store) -> None:
    for _ in range(250):
        store.add_request(START)
    time = FakeTime()
    time.now += 10.0
    fake = FakeNzgd([record(12)], blobs=FakeBlobs(time))

    assert make_api(fake, store, time).files(12) == []

    assert time.sleeps == [292.0]
    assert store.request_times(START + 1.0) == [time.now]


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

    def files(api: NzgdApi) -> object:
        return api.files(5)

    for ask in (page, exists, files):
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

    assert {type(error) for error in errors} == {
        Refused,
        RecordRefused,
        SyncStop,
        FailuresInARow,
        UnexpectedAnswer,
    }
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
    fake.answer(2, 401)

    with pytest.raises(Refused) as raised:
        make_api(fake, store, FakeTime()).record_exists(2)

    assert str(raised.value).startswith("GET api.nzgd.org.nz/v1/Investigation/2: 401")


def test_not_found_is_not_a_stop() -> None:
    assert not issubclass(NotFound, SyncStop)
    assert not issubclass(TransportError, SyncStop)
    assert issubclass(UnexpectedAnswer, SyncStop)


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


def test_a_429_honours_a_future_http_date(store: Store) -> None:
    from email.utils import formatdate

    clock = FakeTime()
    fake = FakeNzgd([record(1)])
    fake.answer(1, 429, {"Retry-After": formatdate(clock.now + 900, usegmt=True)})
    assert make_api(fake, store, clock).count() == 1
    assert clock.sleeps == [900.0]


def test_a_429_reads_a_date_without_a_zone_as_utc(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The older form of an HTTP date (asctime) has no zone: it is in UTC.
    # The computer's own time zone must not shift the wait.
    import time

    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        clock = FakeTime()
        fake = FakeNzgd([record(1)])
        date = time.asctime(time.gmtime(clock.now + 900))
        assert "GMT" not in date
        fake.answer(1, 429, {"Retry-After": date})
        assert make_api(fake, store, clock).count() == 1
        assert clock.sleeps == [900.0]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_long_wait_by_date_survives_a_restart(store: Store) -> None:
    from email.utils import formatdate

    clock = FakeTime()
    fake = FakeNzgd([record(1)])
    fake.answer(1, 429, {"Retry-After": formatdate(clock.now + 4000, usegmt=True)})
    with pytest.raises(SyncStop, match="4000 s"):
        make_api(fake, store, clock).count()
    assert len(fake.requests) == 1
    assert make_api(fake, store, clock).count() == 1
    assert clock.sleeps == [3600.0]
