"""The messages of the bot in Slack: which message, the count, the address, the sending.

Every row of the table in ``geotech_extract/bot/tell.py`` has a test. All the
data are made up, and no test reaches a real server: the opener is a fake,
and the two tests that use the standard library's own opener talk to a server
of this computer (127.0.0.1).
"""

import http.server
import json
import sqlite3
import threading
import traceback
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any, Self

import pytest

from geotech_extract.bot import tell, words
from geotech_extract.bot.decide import Act, Decision
from geotech_extract.bot.memory import Firing, Memory, Note, Pending, Version
from geotech_extract.credentials import redact
from geotech_extract.sync import model, schema
from geotech_extract.times import utc_seconds

ADDRESS = "https://hooks.slack.com/services/T0MADEUP1/B0MADEUP2/AbCdEf0123MadeUpToken"
BEGAN = "2026-12-19T22:00:00Z"
ENDED = "2026-12-19T22:10:00Z"
NOW = utc_seconds("2026-12-19T22:12:00Z")
PAGE = "docs/the-bot.md#the-upload-failed-twice"
LINK = f"<https://github.com/ucgmsim/geotech_extract/blob/main/{PAGE}|What to do>"

ROW_1 = (
    "The bot could not read its settings or its memory. "
    "Look at it on its machine: gex bot status."
)
ROW_3 = (
    "The bot ended with an error it did not expect. "
    "Look at the journal of its service on its machine."
)
ROW_4 = (
    "The bot was told to stop, so this run ended early. It goes on at its next start."
)


def firing(did: str, status: int = 0, ended: str = ENDED) -> Firing:
    return Firing(BEGAN, ended, did, status)


def note(**changes: Any) -> Note:
    values: dict[str, Any] = {
        "at": "2026-12-12T22:03:00Z",
        "reason": "The upload of a version failed 2 times: made-up words.",
        "state": "done",
        "words": "Error: a made-up line that must never be posted",
        "read": PAGE,
    }
    values.update(changes)
    return Note(**values)


def choose(
    kept: Memory | None,
    the_note: Note | None = None,
    result: str | None = "success",
    new_files: int | None = None,
    now: float = NOW,
    mention: str = "",
) -> str | None:
    return tell.choose(kept, the_note, result, now, new_files, mention)


def well(did: str = "no build is due: the mirror has not changed since the last build"):
    return Memory(last_firing=firing(did))


# ---- row 1 -----------------------------------------------------------------


def test_row_1_the_memory_cannot_be_read() -> None:
    assert choose(None) == ROW_1
    assert choose(None, result=None) == ROW_1
    assert choose(None, result="exit-code") == ROW_1


# ---- rows 2 and 3: the firing is not fresh -----------------------------------


STALE = [
    Memory(),
    Memory(last_firing=firing("x", ended="2026-12-19T21:56:59Z")),
    Memory(last_firing=firing("x", ended="2026-12-19T22:27:01Z")),
    Memory(last_firing=firing("x", ended="yesterday")),
    Memory(last_firing=firing("x", ended="")),
    Memory(last_firing=Firing(BEGAN, None, "x", 0)),  # ty: ignore[invalid-argument-type]
    Memory(last_firing=Firing(BEGAN, 12, "x", 0)),  # ty: ignore[invalid-argument-type]
]


@pytest.mark.parametrize("kept", STALE)
@pytest.mark.parametrize("result", [None, "success", ""])
def test_row_2_nothing_ran_so_nothing_is_said(kept: Memory, result: str | None) -> None:
    assert choose(kept, result=result) is None
    assert choose(kept, note(), result=result) is None


@pytest.mark.parametrize("kept", STALE)
@pytest.mark.parametrize("result", ["exit-code", "signal", "timeout", "core-dump"])
def test_row_3_the_service_failed_and_no_firing_wrote_its_end(
    kept: Memory, result: str
) -> None:
    assert choose(kept, result=result) == ROW_3


def test_a_firing_is_fresh_for_fifteen_minutes_either_way() -> None:
    ended = utc_seconds(ENDED)
    for offset in (-900, 0, 900):
        assert choose(well(), now=ended + offset) is not None
    for offset in (-901, 901):
        assert choose(well(), now=ended + offset) is None


def test_a_wrong_clock_never_crashes() -> None:
    for now in (0.0, -5.0, 1e18, float("nan")):
        assert choose(well(), now=now) is None
        assert choose(well(), result="exit-code", now=now) == ROW_3


# ---- row 4 -----------------------------------------------------------------


def test_row_4_the_bot_was_told_to_stop() -> None:
    assert choose(Memory(last_firing=firing("x", 143))) == ROW_4
    assert choose(Memory(last_firing=firing("x", 143)), result="signal") == ROW_4


# ---- rows 5 and 6: a note ----------------------------------------------------


def test_row_5_a_person_is_needed() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    assert choose(kept, note()) == (
        "The bot needs a person: "
        "The upload of a version failed 2 times: made-up words. " + LINK
    )


def test_row_5_never_posts_the_words_of_the_package() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    text = choose(kept, note())
    assert text is not None
    assert "made-up line" not in text and "Error:" not in text


def test_row_6_a_person_is_still_needed() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1), firings_waiting=2)
    assert choose(kept, note()) == (
        "The bot still needs a person, since 2026-12-12. "
        "Firings that gave no command since then: 2. "
        "The upload of a version failed 2 times: made-up words. " + LINK
    )


@pytest.mark.parametrize(
    "read", [None, 5, "", "http://elsewhere.example/", "docs/a b.md", "docs/x.md#a|b>"]
)
def test_a_note_that_names_no_good_page_gets_no_link(read: Any) -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    text = choose(kept, note(read=read))
    assert text is not None and "<" not in text and "|" not in text


def test_a_note_is_told_even_if_the_service_result_is_a_failure() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    text = choose(kept, note(), result="exit-code")
    assert text is not None and text.startswith("The bot needs a person")


# ---- row 7 -----------------------------------------------------------------


@pytest.mark.parametrize("status", [1, 2, 137, -1])
def test_row_7_a_bad_status_with_no_note(status: int) -> None:
    assert choose(Memory(last_firing=firing("x", status))) == ROW_3


# ---- row 8: a new version is up ----------------------------------------------


def up(uploaded_at: str, **more: Any) -> Memory:
    version = Version("2026-12-19_gex-1.0.1", Path("/made/up/b"), uploaded_at)
    return Memory(
        last_firing=firing(
            "the version 2026-12-19_gex-1.0.1 was built, checked and put up, and latest is equal"
        ),
        last_version=version,
        **more,
    )


def test_row_8_a_new_version_is_up() -> None:
    assert choose(up("2026-12-19T22:09:00Z")) == (
        "A new version is up: 2026-12-19_gex-1.0.1. The folder latest now holds it."
    )
    assert choose(up(BEGAN)) is not None  # at the same second: it counts


def test_row_8_with_the_count_of_files() -> None:
    assert choose(up(BEGAN), new_files=3) == (
        "A new version is up: 2026-12-19_gex-1.0.1. "
        "The folder latest now holds it. 3 new files from NZGD."
    )


def test_row_8_when_latest_is_behind() -> None:
    behind = Pending(Path("/made/up/b"), "2026-12-19_gex-1.0.1", 1)
    assert choose(up(BEGAN, latest_behind=behind), new_files=0) == (
        "A new version is up: 2026-12-19_gex-1.0.1. "
        "The folder latest is not up to date yet; the bot tries again. "
        "No new files from NZGD."
    )


def test_an_older_version_is_not_a_new_one() -> None:
    text = choose(up("2026-12-19T21:59:59Z"))
    assert text is not None and text.startswith("The bot left something")


def test_a_version_time_that_is_no_time_is_not_a_new_version() -> None:
    for uploaded in ("soon", "", None):
        text = choose(up(uploaded))  # ty: ignore[invalid-argument-type]
        assert text is not None and text.startswith("The bot left something")


def test_a_build_that_went_up_nowhere_is_not_a_new_version() -> None:
    kept = Memory(
        last_firing=firing(
            "the version 2026-12-19_gex-1.0.1 was built and checked; "
            "no storage is set, so nothing went up"
        ),
        last_version=Version("2026-12-19_gex-1.0.1", Path("/made/up/b"), BEGAN),
    )
    text = choose(kept)
    assert text is not None and text.startswith("The bot left something")
    assert "A new version is up" not in text


# ---- row 9: all is well ------------------------------------------------------


def test_row_9_all_is_well() -> None:
    assert choose(well(), new_files=0) == (
        "All is well. No new files from NZGD. "
        "No build is due: the mirror has not changed since the last build."
    )
    assert choose(well(), new_files=1) is not None
    text = choose(
        well("no build is due yet: x, but the last upload was 3 days ago"), new_files=1
    )
    assert text == (
        "All is well. 1 new file from NZGD. "
        "No build is due yet: x, but the last upload was 3 days ago."
    )


def test_row_9_without_a_count() -> None:
    assert choose(well()) == (
        "All is well. No build is due: the mirror has not changed since the last build."
    )


WORK = Pending(Path("/made/up/b"), "2026-12-01_gex-1.0.1", 1)


@pytest.mark.parametrize(
    "more",
    [
        {"not_yet_up": WORK},
        {"latest_behind": WORK},
        {"storage_copy_tries": 1},
    ],
)
def test_all_is_not_well_while_work_is_waiting(more: dict[str, Any]) -> None:
    kept = Memory(
        last_firing=firing("no build is due: the mirror has not changed"), **more
    )
    text = choose(kept)
    assert text is not None and text.startswith("The bot left something")
    assert "All is well" not in text


# ---- row 10: the rest --------------------------------------------------------

# Each way that ``firing.py`` ends with status 0 without a version, written as
# the firing writes it (``_EndedError`` and the lines of ``_end``).
ENDED_WELL_BUT_NOT_WELL = [
    *[words.line_for(Decision(act, "a made-up reason", None)) for act in Act],
    (
        "another command still holds the lock after 6 tries; "
        "the firing ends and the next one tries again"
    ),
    "the upload of a version failed: The copy stopped. The next firing tries again.",
    "latest failed: The copy stopped. The next firing tries again.",
    "a build is due: the catalog changed",
    (
        "The storage copy of the mirror failed: made up. "
        "The next firing in which a run of the sync ends as done tries again."
    ),
    "something that nobody has written yet",
    "",
]


@pytest.mark.parametrize("did", ENDED_WELL_BUT_NOT_WELL)
def test_row_10_anything_else_is_left_for_the_next_start(did: str) -> None:
    text = choose(Memory(last_firing=firing(did)), new_files=2)
    assert text is not None
    assert text.startswith("The bot left something for its next start: ")
    assert "All is well" not in text and "A new version" not in text


def test_row_10_says_the_act_in_plain_words() -> None:
    did = words.line_for(Decision(Act.WAIT_FOR_NZGD, "NZGD asked for a wait", None))
    text = choose(Memory(last_firing=firing(did)))
    assert text == (
        "The bot left something for its next start: "
        "waits for NZGD: NZGD asked for a wait"
    )


def test_all_is_well_only_for_a_build_that_is_not_due() -> None:
    said = {
        did: choose(Memory(last_firing=firing(did)))
        for did in [*ENDED_WELL_BUT_NOT_WELL, "no build is due: x"]
    }
    assert [did for did, text in said.items() if "All is well" in (text or "")] == [
        "no build is due: x"
    ]


# ---- what is put in a message --------------------------------------------------


def the_text(did: str) -> str:
    text = choose(Memory(last_firing=firing(did)))
    assert text is not None
    return text


def test_a_full_path_is_replaced() -> None:
    text = the_text(
        "the upload failed at /srv/someone/data/x.db and (/mnt/disk/y) "
        "and path=/srv/z, but docs/the-bot.md and a/b stay and https://example.org/p too"
    )
    for part in ("/home", "/mnt", "/srv", "someone"):
        assert part not in text
    assert text.count("(a path)") >= 3
    assert "docs/the-bot.md" in text and "a/b" in text
    assert "https://example.org/p" in text


def test_a_file_of_the_mirror_is_kept_back() -> None:
    text = the_text("the upload failed: Error: cannot read mirror/12/Private Name.pdf")
    assert "Private Name" not in text and "kept back" in text


def test_the_text_is_on_one_line_and_escaped() -> None:
    text = the_text("first line\nsecond & <b>third</b>\r\n\tfourth")
    assert "\n" not in text and "\r" not in text and "\t" not in text
    assert "second &amp; &lt;b&gt;third&lt;/b&gt; fourth" in text
    assert "<b>" not in text


def test_the_link_is_not_escaped() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    text = choose(kept, note(reason="a < b & c"))
    assert text is not None
    assert "a &lt; b &amp; c" in text and text.endswith(LINK)


def test_the_message_is_at_most_1500_characters_and_keeps_its_link() -> None:
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    for reason in ("word " * 1000, "&" * 5000, "x" * 20_000):
        text = choose(kept, note(reason=reason))
        assert text is not None and len(text) <= tell.MAX_CHARS
        assert text.endswith(LINK)
    text = the_text("&" * 5000)
    assert len(text) <= tell.MAX_CHARS
    assert not text.rstrip(".").endswith(("&", "&a", "&am", "&amp")) or text.endswith(
        "&amp;"
    )


def test_a_secret_is_never_in_a_message() -> None:
    tell.register(ADDRESS)
    text = the_text(f"failed at {ADDRESS} and AbCdEf0123MadeUpToken")
    assert (
        "AbCdEf0123MadeUpToken" not in text and "hooks.slack.com/services" not in text
    )


# ---- the count of files --------------------------------------------------------


def make_store(
    folder: Path, runs: list[tuple[str, str, list[tuple[str, str | None]]]]
) -> None:
    """Write a store: each run is (kind, started_at, [(action kind, done_at)])."""
    (folder / "state").mkdir(parents=True)
    with sqlite3.connect(folder / "state" / "sync.sqlite") as store:
        for statement in schema.SCHEMA:
            store.execute(statement)
        store.execute("INSERT INTO store_info VALUES (?)", (schema.SCHEMA_VERSION,))
        for number, (kind, started, actions) in enumerate(runs, 1):
            ended = None if kind == "unfinished" else "2026-12-19T23:59:59Z"
            store.execute(
                "INSERT INTO run (run_id, kind, package_version, started_at, ended_at, phase, note, types)"
                " VALUES (?, ?, '1', ?, ?, ?, '', '[]')",
                (
                    number,
                    "run" if kind == "unfinished" else kind,
                    started,
                    ended,
                    model.LIST if ended is None else model.DONE,
                ),
            )
            for seq, (action, done_at) in enumerate(actions, 1):
                store.execute(
                    "INSERT INTO action (run_id, seq, kind, record_id, file_id, source, target, reason, done_at)"
                    " VALUES (?, ?, ?, 1, 'f', 'a', 'b', 'why', ?)",
                    (number, seq, action, done_at),
                )
    store.close()


DONE = "2026-12-19T22:30:00Z"


def test_the_count_is_the_fetches_done_since_the_firing_began(tmp_path: Path) -> None:
    make_store(
        tmp_path,
        [
            ("run", "2026-12-12T22:00:00Z", [("fetch", DONE)] * 4),  # an earlier week
            (
                "run",
                BEGAN,
                [
                    ("fetch", DONE),
                    ("fetch", DONE),
                    ("fetch", None),
                    ("archive", DONE),
                    ("rename", DONE),
                    ("mark", DONE),
                ],
            ),
            ("verify", "2026-12-19T22:05:00Z", [("fetch", DONE)] * 5),
            ("baseline", "2026-12-19T22:06:00Z", [("fetch", DONE)] * 6),
            ("run", "2026-12-19T22:20:00Z", [("fetch", DONE)]),
        ],
    )
    assert tell.count_new_files(tmp_path, BEGAN) == 3


def test_the_count_can_be_nought(tmp_path: Path) -> None:
    make_store(tmp_path, [("run", BEGAN, [("archive", DONE)])])
    assert tell.count_new_files(tmp_path, BEGAN) == 0


def test_the_count_writes_nothing(tmp_path: Path) -> None:
    make_store(tmp_path, [("run", BEGAN, [("fetch", DONE)])])
    before = {
        p: (p.stat().st_mtime_ns, p.read_bytes())
        for p in tmp_path.rglob("*")
        if p.is_file()
    }
    assert tell.count_new_files(tmp_path, BEGAN) == 1
    after = {
        p: (p.stat().st_mtime_ns, p.read_bytes())
        for p in tmp_path.rglob("*")
        if p.is_file()
    }
    assert after == before
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == ["sync.sqlite"]


def test_a_store_that_cannot_be_read_gives_no_count(tmp_path: Path) -> None:
    assert tell.count_new_files(tmp_path, BEGAN) is None
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "sync.sqlite").write_text("this is not a database")
    assert tell.count_new_files(tmp_path, BEGAN) is None
    assert tell.count_new_files(tmp_path / "nowhere", BEGAN) is None
    make_store(tmp_path / "other", [])
    assert tell.count_new_files(tmp_path / "other", "not a time") is None


def test_the_count_in_words() -> None:
    assert tell.files_text(None) == ""
    assert tell.files_text(0) == "No new files from NZGD."
    assert tell.files_text(1) == "1 new file from NZGD."
    assert tell.files_text(7) == "7 new files from NZGD."


# ---- the address ---------------------------------------------------------------


def folder_with(tmp_path: Path, text: str | bytes | None) -> Path:
    if text is not None:
        path = tmp_path / "secret" / "slack_webhook"
        path.parent.mkdir()
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return tmp_path


def test_no_file_is_no_address(tmp_path: Path) -> None:
    assert tell.read_address(tmp_path) is None


@pytest.mark.parametrize("ending", ["", "\n", "\r\n", "  \n\n"])
def test_the_address_is_read_alone_on_one_line(tmp_path: Path, ending: str) -> None:
    assert tell.read_address(folder_with(tmp_path, ADDRESS + ending)) == ADDRESS


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "http://hooks.slack.com/services/T0/B0/x",
        "https://hooks.slack.com.evil.example/services/T0/B0/x",
        "https://hooks.slack.com/services/",
        "https://hooks.slack.com/services/T0/B0/x?y=1",
        "https://hooks.slack.com/services/T0/B0/x#frag",
        "https://hooks.slack.com/services/T0/B0/x-y",
        "https://hooks.slack.com/services/T0/B0/x y",
        "https://user" + "@" + "hooks.slack.com/services/T0/B0/x",
        "https://other.example/services/T0/B0/x",
        f"{ADDRESS}\nhttps://hooks.slack.com/services/T0/B0/y\n",
        f"URL={ADDRESS}",
        "https://hooks.slack.com/services/T0/B0/\u00e9",
        b"\xff\xfe\x00",
    ],
)
def test_a_file_that_is_no_slack_address_is_refused_without_its_content(
    tmp_path: Path, text: str | bytes
) -> None:
    with pytest.raises(tell.AddressError) as caught:
        tell.read_address(folder_with(tmp_path, text))
    said = str(caught.value)
    assert "does not hold a Slack address" in said
    assert "slack_webhook" in said
    shown = text if isinstance(text, str) else ""
    for part in shown.split():
        assert part not in said
    assert str(tmp_path) not in said
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_the_address_is_registered_as_a_secret(tmp_path: Path) -> None:
    tell.read_address(folder_with(tmp_path, ADDRESS))
    assert "AbCdEf0123MadeUpToken" not in redact(
        f"failed: {ADDRESS} and the tail AbCdEf0123MadeUpToken"
    )
    assert ADDRESS not in redact(ADDRESS)


# ---- the sending ---------------------------------------------------------------


class Answer:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *details: object) -> None:
        pass

    def getcode(self) -> int:
        return self.status

    def read(self, size: int = -1) -> bytes:
        return b"ok"


class Opener:
    """An opener that answers from a script, and notes each request."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float | None] = []

    def open(
        self,
        request: urllib.request.Request,
        data: Any = None,
        timeout: float | None = None,
    ) -> Answer:
        self.requests.append(request)
        self.timeouts.append(timeout)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, BaseException):
            raise step
        if step >= 300:
            raise urllib.error.HTTPError(
                request.full_url, step, "made up", Message(), None
            )
        return Answer(step)


class Sleeps:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


def test_a_message_is_posted_as_json() -> None:
    opener, sleeps = Opener(200), Sleeps()
    tell.send(ADDRESS, "Hello & <you>", opener=opener, sleep=sleeps)
    (request,) = opener.requests
    assert request.full_url == ADDRESS
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {"text": "Hello & <you>"}  # ty: ignore[invalid-argument-type]
    assert opener.timeouts == [10]
    assert sleeps.seconds == []


@pytest.mark.parametrize(
    "first",
    [
        urllib.error.URLError("made up"),
        TimeoutError("made up"),
        ConnectionResetError("made up"),
        429,
        500,
        502,
        503,
        599,
    ],
)
def test_a_failure_that_may_pass_is_tried_again_after_5_and_30_seconds(
    first: Any,
) -> None:
    opener, sleeps = Opener(first, first, 200), Sleeps()
    tell.send(ADDRESS, "x", opener=opener, sleep=sleeps)
    assert len(opener.requests) == 3
    assert sleeps.seconds == [5, 30]


def test_three_tries_at_most() -> None:
    opener, sleeps = Opener(503), Sleeps()
    with pytest.raises(tell.TellError) as caught:
        tell.send(ADDRESS, "x", opener=opener, sleep=sleeps)
    assert len(opener.requests) == 3
    assert sleeps.seconds == [5, 30]
    assert "503" in str(caught.value)


def test_the_error_of_a_network_is_told_by_its_class() -> None:
    opener = Opener(urllib.error.URLError(f"made up {ADDRESS}"))
    with pytest.raises(tell.TellError) as caught:
        tell.send(ADDRESS, "x", opener=opener, sleep=Sleeps())
    assert "URLError" in str(caught.value)


@pytest.mark.parametrize("status", [301, 302, 308, 400, 401, 403, 404, 410, 418])
def test_any_other_status_is_not_tried_again(status: int) -> None:
    opener, sleeps = Opener(status), Sleeps()
    with pytest.raises(tell.TellError) as caught:
        tell.send(ADDRESS, "x", opener=opener, sleep=sleeps)
    assert len(opener.requests) == 1 and sleeps.seconds == []
    assert str(status) in str(caught.value)


def test_a_surprise_of_the_opener_is_told_by_its_class_only() -> None:
    opener = Opener(ValueError(f"unknown url type {ADDRESS}"))
    with pytest.raises(tell.TellError) as caught:
        tell.send(ADDRESS, "x", opener=opener, sleep=Sleeps())
    assert len(opener.requests) == 1
    assert "ValueError" in str(caught.value)


@pytest.mark.parametrize(
    "step",
    [
        urllib.error.URLError(f"made up {ADDRESS}"),
        ValueError(ADDRESS),
        OSError(ADDRESS),
        404,
        503,
    ],
)
def test_the_address_is_nowhere_in_the_error_nor_its_traceback(step: Any) -> None:
    tell.register(ADDRESS)
    with pytest.raises(tell.TellError) as caught:
        tell.send(ADDRESS, "x", opener=Opener(step), sleep=Sleeps())
    error = caught.value
    shown = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), shown):
        assert ADDRESS not in text and "AbCdEf0123MadeUpToken" not in text
    assert error.__cause__ is None and error.__suppress_context__


# One test with the standard library's own opener, against this computer.


class Server:
    """A server on 127.0.0.1 that answers each POST with a status, and keeps what it got."""

    def __init__(self, *statuses: int) -> None:
        self.got: list[tuple[str, dict[str, str], bytes]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length", 0))
                outer.got.append(
                    (
                        self.path,
                        {k.lower(): v for k, v in self.headers.items()},
                        self.rfile.read(size),
                    )
                )
                status = statuses[min(len(outer.got), len(statuses)) - 1]
                self.send_response(status)
                if status in (301, 302, 307, 308):
                    self.send_header(
                        "Location", f"http://127.0.0.1:{outer.port}/elsewhere"
                    )
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/services/T0/B0/x"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *details: object) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "http_proxy",
        "https_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "all_proxy",
        "ALL_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def test_the_real_opener_posts_the_json() -> None:
    with Server(200) as server:
        tell.send(server.url, "A made-up message", sleep=Sleeps())
    ((path, headers, body),) = server.got
    assert path == "/services/T0/B0/x"
    assert headers["content-type"] == "application/json"
    assert json.loads(body) == {"text": "A made-up message"}


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_the_real_opener_follows_no_redirect(status: int) -> None:
    sleeps = Sleeps()
    with Server(status) as server, pytest.raises(tell.TellError) as caught:
        tell.send(server.url, "x", sleep=sleeps)
    assert len(server.got) == 1 and sleeps.seconds == []
    assert str(status) in str(caught.value)


def test_the_real_opener_tries_again_after_a_429() -> None:
    sleeps = Sleeps()
    with Server(429, 500, 200) as server:
        tell.send(server.url, "x", sleep=sleeps)
    assert len(server.got) == 3 and sleeps.seconds == [5, 30]


# ---- the whole run, in a folder -------------------------------------------------

TOML = """\
sync_workspace = "{where}/workspace"
builds = "/made/up/builds"
last_build_by_hand = "/made/up/last"
registry_copies = "/made/up/copies"
"""


def bot_folder(
    tmp_path: Path, kept: Memory | None = None, address: str | None = ADDRESS
) -> Path:
    from geotech_extract.bot import memory

    folder = tmp_path / "bot"
    folder.mkdir()
    (folder / "bot.toml").write_text(TOML.format(where=tmp_path))
    if kept is not None:
        memory.write(folder, kept)
    if address is not None:
        folder_with(folder, address)
    return folder / "bot.toml"


def run(
    toml: Path,
    opener: Opener,
    *,
    test: bool = False,
    environ: dict[str, str] | None = None,
    now: float = NOW,
) -> tuple[int, str]:
    return tell.run(
        toml, test=test, environ=environ or {}, now=now, opener=opener, sleep=Sleeps()
    )


def sent(opener: Opener) -> str:
    (request,) = opener.requests
    return json.loads(request.data)["text"]  # ty: ignore[invalid-argument-type]


def test_run_posts_the_message_the_memory_calls_for(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well())
    opener = Opener(200)
    status, line = run(toml, opener, environ={"SERVICE_RESULT": "success"})
    assert status == 0
    assert sent(opener).startswith("All is well. ")
    assert "AbCdEf" not in line and ADDRESS not in line


def test_run_says_nothing_when_nothing_ran(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, Memory())
    opener = Opener(200)
    status, line = run(toml, opener)
    assert status == 0 and opener.requests == []
    assert "nothing to tell" in line.lower() and "\n" not in line


def test_run_with_no_address_posts_nothing(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well(), address=None)
    opener = Opener(200)
    status, line = run(toml, opener)
    assert status == 0 and opener.requests == [] and "slack_webhook" in line


def test_run_says_row_1_when_the_settings_or_the_memory_cannot_be_read(
    tmp_path: Path,
) -> None:
    toml = bot_folder(tmp_path, None)
    (toml.parent / "state.json").write_text("not json")
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener) == ROW_1
    toml.write_text("not = [valid")
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener) == ROW_1


def test_run_counts_the_files_of_the_store(tmp_path: Path) -> None:
    from geotech_extract.bot import settings

    toml = bot_folder(tmp_path, well())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "config.toml").write_text(
        '[source]\nname = "nzgd"\nroot = "../data"\ntypes = ["BH"]\n'
    )
    make_store(tmp_path / "data" / "nzgd", [("run", BEGAN, [("fetch", DONE)] * 2)])
    assert (
        tell.sync_folder_of(settings.load(toml).sync_workspace)
        == tmp_path / "data" / "nzgd"
    )
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener).startswith(
        "All is well. 2 new files from NZGD. No build is due"
    )


def test_run_leaves_the_count_out_where_the_store_is_not_there(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well())
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener) == (
        "All is well. No build is due: the mirror has not changed since the last build."
    )


def test_run_test_posts_the_test_text(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, None)
    opener = Opener(200)
    status, _ = run(toml, opener, test=True)
    assert status == 0
    assert sent(opener) == (
        "A test message from the bot of geotech_extract: the messages work."
    )


def test_run_test_fails_with_status_1(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, None)
    status, line = run(toml, Opener(404), test=True)
    assert status == 1 and line.startswith("Error: ") and "404" in line
    status, line = run(
        bot_folder(tmp_path / "x", None, address=None)
        if (tmp_path / "x").mkdir() is None
        else toml,
        Opener(200),
        test=True,
    )
    assert status == 1 and line.startswith("Error: ")


def test_run_without_test_ends_with_0_when_slack_refuses(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well())
    status, line = run(toml, Opener(404))
    assert status == 0 and "404" in line and ADDRESS not in line


def test_run_ends_with_0_for_a_bad_address(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well(), address="http://wrong.example/x")
    opener = Opener(200)
    status, line = run(toml, opener)
    assert status == 0 and opener.requests == []
    assert "wrong.example" not in line and "does not hold a Slack address" in line
    assert run(toml, opener, test=True)[0] == 1


def test_run_writes_no_file_and_takes_no_lock(tmp_path: Path) -> None:
    from geotech_extract import locks

    toml = bot_folder(tmp_path, well())
    before = sorted(
        (p.name, p.stat().st_mtime_ns, p.read_bytes())
        for p in toml.parent.rglob("*")
        if p.is_file()
    )
    with locks.hold(toml.parent / "lock", shared=False, holder="a firing"):
        before = sorted(
            (p.name, p.stat().st_mtime_ns, p.read_bytes())
            for p in toml.parent.rglob("*")
            if p.is_file()
        )
        assert run(toml, Opener(200))[0] == 0
        after = sorted(
            (p.name, p.stat().st_mtime_ns, p.read_bytes())
            for p in toml.parent.rglob("*")
            if p.is_file()
        )
    assert after == before


# ---- the people that a message names --------------------------------------------

MENTION = "<@U0123ABCD> <@W0456EFGH>"


def test_rows_that_need_a_person_begin_with_the_mention() -> None:
    needs = Memory(last_firing=firing("needs_a_person: x", 1))
    still = Memory(last_firing=firing("needs_a_person: x", 1), firings_waiting=2)
    cases = [
        (choose(None), choose(None, mention=MENTION)),
        (
            choose(Memory(), result="exit-code"),
            choose(Memory(), result="exit-code", mention=MENTION),
        ),
        (choose(needs, note()), choose(needs, note(), mention=MENTION)),
        (choose(still, note()), choose(still, note(), mention=MENTION)),
        (
            choose(Memory(last_firing=firing("x", 1))),
            choose(Memory(last_firing=firing("x", 1)), mention=MENTION),
        ),
    ]
    for plain, named in cases:
        assert plain is not None and named == f"{MENTION} {plain}"


def test_rows_that_need_no_person_are_not_changed_by_a_mention() -> None:
    went_up = up("2026-12-19T22:05:00Z")
    kept_list = [
        (Memory(last_firing=firing("x", 143)), None),
        (went_up, None),
        (well(), None),
        (Memory(last_firing=firing("something else")), None),
    ]
    for kept, the_note in kept_list:
        plain = choose(kept, the_note, new_files=3)
        named = choose(kept, the_note, new_files=3, mention=MENTION)
        assert plain is not None and named == plain and "<@" not in named
    assert choose(Memory(), mention=MENTION) is None


def test_a_long_message_keeps_the_whole_mention_and_the_whole_link() -> None:
    ids = [f"U0123ABC{letter}" for letter in "ABCDEFGHIJ"]
    mention = tell.mention_text(ids)
    kept = Memory(last_firing=firing("needs_a_person: x", 1), firings_waiting=3)
    text = choose(kept, note(reason="word " * 800), mention=mention)
    assert text is not None
    assert len(text) <= tell.MAX_CHARS
    assert text.startswith(mention + " ") and text.endswith(LINK)


def test_a_text_of_the_memory_can_never_name_anybody() -> None:
    reason = "see <@U0123ABCD> and <!channel> and <!here>"
    kept = Memory(last_firing=firing("needs_a_person: x", 1))
    text = choose(kept, note(reason=reason, read=None))
    assert text is not None and "<@" not in text and "<!" not in text
    text = choose(kept, note(reason=reason, read=None), mention="<@W0456EFGH>")
    assert text is not None
    assert text.startswith("<@W0456EFGH> ")
    assert "<@" not in text[1:] and "<!" not in text
    assert "&lt;@U0123ABCD&gt;" in text


# ---- the file slack_mention ----------------------------------------------------------


def mention_file(tmp_path: Path, content: str | bytes | None) -> Path:
    if content is not None:
        data = content if isinstance(content, bytes) else content.encode()
        (tmp_path / tell.MENTION_FILE).write_bytes(data)
    return tmp_path


def test_no_file_names_no_one(tmp_path: Path) -> None:
    assert tell.read_mention(tmp_path) == ()
    assert tell.mention_text(()) == ""


def test_one_id_is_read(tmp_path: Path) -> None:
    assert tell.read_mention(mention_file(tmp_path, "U0123ABCD\n")) == ("U0123ABCD",)
    assert tell.mention_text(("U0123ABCD",)) == "<@U0123ABCD>"


def test_two_ids_with_a_comment_an_empty_line_and_windows_line_ends(
    tmp_path: Path,
) -> None:
    text = "# the people\r\n\r\n  U0123ABCD  \r\nW0456EFGH\r\n"
    ids = tell.read_mention(mention_file(tmp_path, text))
    assert ids == ("U0123ABCD", "W0456EFGH")
    assert tell.mention_text(ids) == "<@U0123ABCD> <@W0456EFGH>"


def test_the_same_id_twice_counts_once(tmp_path: Path) -> None:
    text = "W0456EFGH\nU0123ABCD\nW0456EFGH\n"
    assert tell.read_mention(mention_file(tmp_path, text)) == (
        "W0456EFGH",
        "U0123ABCD",
    )


def test_a_folder_that_is_a_file_names_no_one(tmp_path: Path) -> None:
    (tmp_path / "x").write_text("a")
    assert tell.read_mention(tmp_path / "x") == ()


WRONG_MENTIONS = [
    "u0123abcd\n",
    "<@U0123ABCD>\n",
    "U0123ABCD and the words SECRETWORD\n",
    "SECRETWORD\n",
    "".join(f"U0123ABC{letter}\n" for letter in "ABCDEFGHIJK"),
    "# SECRETWORD only\n# comments\n",
    "",
    b"U0123ABCD\n\xff\xfe SECRETWORD\n",
    "A0123ABCD\n",
    "U123\n",
]


@pytest.mark.parametrize("content", WRONG_MENTIONS)
def test_a_file_of_a_wrong_form_is_refused_without_its_content(
    tmp_path: Path, content: str | bytes
) -> None:
    folder = mention_file(tmp_path, content)
    with pytest.raises(tell.MentionError) as caught:
        tell.read_mention(folder)
    words_of_error = str(caught.value)
    assert words_of_error == (
        "The file slack_mention does not hold Slack member ids, one on each line."
    )
    for part in ("SECRETWORD", "U0123ABC", "0123", "<@"):
        assert part not in words_of_error


def test_a_file_that_cannot_be_read_is_told_by_its_class(tmp_path: Path) -> None:
    (tmp_path / tell.MENTION_FILE).mkdir()
    with pytest.raises(tell.MentionError) as caught:
        tell.read_mention(tmp_path)
    assert str(caught.value) == (
        "The file slack_mention cannot be read (IsADirectoryError)."
    )


def test_ten_ids_are_allowed(tmp_path: Path) -> None:
    text = "".join(f"U0123ABC{letter}\n" for letter in "ABCDEFGHIJ")
    assert len(tell.read_mention(mention_file(tmp_path, text))) == 10


def test_a_file_that_is_too_long_is_refused_and_never_read_in_part(
    tmp_path: Path,
) -> None:
    # The file is read up to a limit. A line that the limit cuts could look like
    # another member id, so a longer file is refused as a whole.
    text = "#" * 1990 + "\nU0123ABCDEFGH\n"
    assert len(text) > 2000 and len(text[:2000].splitlines()[-1]) >= 6
    with pytest.raises(tell.MentionError):
        tell.read_mention(mention_file(tmp_path, text))


# ---- run, with the people --------------------------------------------------------------


def needs_a_person_toml(tmp_path: Path) -> Path:
    toml = bot_folder(tmp_path, Memory(last_firing=firing("needs_a_person: x", 1)))
    from geotech_extract.bot import memory

    memory.ask_for_a_person(toml.parent, note())
    return toml


def test_run_names_the_people_when_a_person_is_needed(tmp_path: Path) -> None:
    toml = needs_a_person_toml(tmp_path)
    mention_file(toml.parent, "U0123ABCD\nW0456EFGH\n")
    opener = Opener(200)
    status, line = run(toml, opener)
    assert status == 0 and line == "The message was posted to Slack."
    assert sent(opener).startswith(f"{MENTION} The bot needs a person: ")


def test_run_with_a_wrong_file_says_that_it_names_no_one(tmp_path: Path) -> None:
    toml = needs_a_person_toml(tmp_path)
    mention_file(toml.parent, "SECRETWORD\n")
    opener = Opener(200)
    status, line = run(toml, opener)
    assert status == 0 and line == "The message was posted to Slack."
    assert sent(opener).startswith(f"{tell.NO_ONE_NAMED} The bot needs a person: ")
    assert "SECRETWORD" not in sent(opener)


def test_run_names_the_people_also_when_the_settings_cannot_be_read(
    tmp_path: Path,
) -> None:
    toml = bot_folder(tmp_path, None)
    toml.write_text("not = [valid")
    mention_file(toml.parent, "U0123ABCD\n")
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener) == f"<@U0123ABCD> {ROW_1}"


def test_run_leaves_all_is_well_as_it_is_with_a_mention_file(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, well())
    mention_file(toml.parent, "U0123ABCD\n")
    opener = Opener(200)
    assert run(toml, opener)[0] == 0
    assert sent(opener) == (
        "All is well. No build is due: the mirror has not changed since the last build."
    )


def test_run_without_an_address_does_not_read_the_mention_file(
    tmp_path: Path,
) -> None:
    toml = bot_folder(tmp_path, well(), address=None)
    (toml.parent / tell.MENTION_FILE).mkdir()
    status, line = run(toml, Opener(200))
    assert status == 0 and "slack_webhook" in line


def test_run_test_names_the_people(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, None)
    mention_file(toml.parent, "U0123ABCD\nW0456EFGH\n")
    opener = Opener(200)
    assert run(toml, opener, test=True)[0] == 0
    assert sent(opener) == (
        f"{tell.TEST_TEXT} When the bot needs a person, its message names {MENTION}."
    )


def test_run_test_with_a_wrong_file_fails_and_posts_nothing(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, None)
    mention_file(toml.parent, "SECRETWORD\n")
    opener = Opener(200)
    status, line = run(toml, opener, test=True)
    assert status == 1 and line.startswith("Error: ") and "SECRETWORD" not in line
    assert opener.requests == []


def test_run_test_with_no_file_posts_the_test_text_alone(tmp_path: Path) -> None:
    toml = bot_folder(tmp_path, None)
    opener = Opener(200)
    assert run(toml, opener, test=True)[0] == 0
    assert sent(opener) == tell.TEST_TEXT
