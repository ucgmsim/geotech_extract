import logging
from collections.abc import Generator
from pathlib import Path

import pytest

from geotech_extract.sync import common, model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.store import Store, StoreError

NOW = "2026-12-04T10:00:00Z"
_log = logging.getLogger("geotech_extract.sync.made_up")


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


def test_a_file_is_named_by_its_record_and_id() -> None:
    assert common.about(12, "abc") == "record 12, file abc"


@pytest.mark.parametrize(
    ("file_id", "quiet", "named", "level"),
    [
        (None, False, "record 7", logging.INFO),
        ("f-1", False, "record 7, file f-1", logging.INFO),
        ("f-1", True, "record 7, file f-1", logging.DEBUG),
    ],
)
def test_an_event_is_logged_by_the_callers_logger_then_added(
    store: Store,
    caplog: pytest.LogCaptureFixture,
    file_id: str | None,
    quiet: bool,
    named: str,
    level: int,
) -> None:
    caplog.set_level(logging.DEBUG, logger="geotech_extract.sync")
    run = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=("CPT",))
    asked: list[int] = []

    def now() -> str:
        asked.append(len(caplog.records))
        return NOW

    common.note_event(
        _log,
        store,
        run.run_id,
        "made up",
        "what happened",
        now,
        record_id=7,
        file_id=file_id,
        quiet=quiet,
    )

    assert [(r.name, r.levelno, r.getMessage()) for r in caplog.records] == [
        ("geotech_extract.sync.made_up", level, f"{named}: made up: what happened")
    ]
    assert asked == [1]  # the time is asked once the line is logged
    assert store.events(run.run_id) == [(NOW, "made up", 7, file_id, "what happened")]


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (RuntimeError("made up"), "RuntimeError: made up"),
        (KeyboardInterrupt(), "KeyboardInterrupt"),
        (SyncStop(""), "SyncStop"),
    ],
)
def test_a_stop_is_named_by_its_class_and_its_words(
    error: BaseException, words: str
) -> None:
    assert common.stop_words(error) == words


def test_a_run_has_ended_once_it_is_not_the_unfinished_run_of_its_kind(
    store: Store,
) -> None:
    run = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=("CPT",))
    assert not common.run_ended(store, run)
    store.end_run(run.run_id, model.DONE, NOW)
    assert common.run_ended(store, run)


def test_a_run_has_not_ended_as_far_as_a_store_that_cannot_be_read_says(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=("CPT",))

    def unreadable(*_: object) -> None:
        raise StoreError("made up: cannot read")

    monkeypatch.setattr(store, "unfinished_run", unreadable)

    assert not common.run_ended(store, run)


def test_a_report_that_cannot_be_written_is_said_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="geotech_extract.sync")

    def failing() -> str:
        raise RuntimeError("made up")

    common.try_write_report(_log, tmp_path, failing, "run 20261204T100000Z-1")
    common.try_write_report(_log, tmp_path / "gone", lambda: "a report", "run x")
    common.try_write_report(_log, tmp_path, lambda: "a report\n", "run y")

    said = [(r.name, r.levelno, r.getMessage()) for r in caplog.records]
    assert said[0] == (
        "geotech_extract.sync.made_up",
        logging.WARNING,
        "the report of run 20261204T100000Z-1 cannot be written: made up",
    )
    assert said[1][:2] == ("geotech_extract.sync.made_up", logging.WARNING)
    assert said[1][2].startswith("the report of run x cannot be written: ")
    assert len(said) == 2
    assert (tmp_path / common.REPORT_FILE).read_text(encoding="utf-8") == "a report\n"


def test_a_clock_of_words_tells_the_clocks_time_each_time_it_is_asked() -> None:
    seconds = [1_764_000_000.0]
    now = common.clock_text(lambda: seconds[0])

    assert now() == "2025-11-24T16:00:00Z"
    seconds[0] += 61.9
    assert now() == "2025-11-24T16:01:01Z"
