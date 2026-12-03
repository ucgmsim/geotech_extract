import logging
from collections.abc import Generator
from pathlib import Path

import pytest

from geotech_extract.sync import common, model
from geotech_extract.sync.store import Store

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
