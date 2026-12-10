import logging
import os
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from geotech_extract.credentials import MissingSecretError
from geotech_extract.sync import common, model
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Run
from geotech_extract.sync.store import Store, StoreError
from tests.sync.fake_api import KEY, FakeNzgd

NOW = "2026-12-04T10:00:00Z"
_log = logging.getLogger("geotech_extract.sync.made_up")

needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="a file's permissions do not bind root"
)


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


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


def _abandon(
    store: Store, layout: SourceLayout
) -> tuple[Run, list[tuple[object, ...]]]:
    """Begin a run at ``NOW`` and abandon it an hour later; give the run and
    each call of its ``write_stopped``."""
    run = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=("CPT",))
    calls: list[tuple[object, ...]] = []

    def write_stopped(*args: object, **kwargs: object) -> None:
        calls.append((*args, kwargs))

    common.abandon_run(
        store,
        layout,
        run,
        "made-up words of what was done",
        lambda: 1_796_378_400.0 + 3600,
        log=_log,
        write_stopped=write_stopped,
    )
    return run, calls


def test_a_run_abandoned_is_ended_noted_and_said_in_its_log_and_report(
    store: Store, tmp_path: Path
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.create()
    run_dir = layout.run_dir(model.run_name(NOW, 1))
    run_dir.mkdir()

    run, calls = _abandon(store, layout)

    assert store.unfinished_run(model.KIND_RUN) is None
    assert store.connection_for_tests.execute(
        "SELECT ended_at, phase, note FROM run WHERE run_id = ?", (run.run_id,)
    ).fetchall() == [("2026-12-04T11:00:00Z", model.STOPPED, common.ABANDONED_BY_HAND)]
    assert [(kind, words) for _, kind, _, _, words in store.events(run.run_id)] == [
        (common.ABANDONED_BY_HAND, "made-up words of what was done")
    ]
    assert calls == [
        (store, run, layout, {"stopped": "made-up words of what was done"})
    ]
    log = (run_dir / common.LOG_FILE).read_text(encoding="utf-8").splitlines()
    assert [line.split(" ", 1)[1] for line in log] == [
        (
            "INFO geotech_extract.sync.made_up: run 20261204T100000Z-1: made-up"
            " words of what was done"
        )
    ]


def test_a_run_abandoned_without_a_folder_is_ended_and_noted_only(
    store: Store, tmp_path: Path
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.create()

    run, calls = _abandon(store, layout)

    assert store.unfinished_run(model.KIND_RUN) is None
    assert [kind for _, kind, _, _, _ in store.events(run.run_id)] == [
        common.ABANDONED_BY_HAND
    ]
    assert calls == []
    assert list(layout.runs.iterdir()) == []


def test_a_run_whose_folder_is_a_link_is_not_abandoned(
    store: Store, tmp_path: Path
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.create()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    layout.run_dir(model.run_name(NOW, 1)).symlink_to(elsewhere)

    with pytest.raises(SyncStop, match="symbolic link"):
        _abandon(store, layout)

    unfinished = store.unfinished_run(model.KIND_RUN)
    assert unfinished is not None
    assert unfinished.phase == model.LIST
    assert store.events(unfinished.run_id) == []
    assert list(elsewhere.iterdir()) == []


# The key, and a practice data folder.


def _a_file(marker: Path) -> None:
    marker.write_text("made up\n", encoding="utf-8")


def _a_folder(marker: Path) -> None:
    marker.mkdir()


def _a_link_to_nothing(marker: Path) -> None:
    marker.symlink_to(marker.parent / "nothing-here")


def _unreadable(marker: Path) -> None:
    marker.write_text("made up\n", encoding="utf-8")
    marker.chmod(0)


MARKERS = [
    pytest.param(_a_file, id="a file"),
    pytest.param(_a_folder, id="a folder"),
    pytest.param(_a_link_to_nothing, id="a link to nothing"),
    pytest.param(_unreadable, id="unreadable", marks=needs_permissions),
]
"""The marker of a practice data folder, in each form it may take."""


@pytest.mark.parametrize("make_marker", MARKERS)
def test_read_key_refuses_a_practice_folder_before_it_reads_the_variable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_marker: Callable[[Path], None],
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.root.mkdir()
    make_marker(layout.root / common.PRACTICE_MARKER)
    # Not set: were it read first, the stop would be MissingSecretError.
    monkeypatch.delenv(common.KEY_VARIABLE, raising=False)

    with pytest.raises(SyncStop) as stop:
        common.read_key(layout, None)

    assert common.PRACTICE_MARKER == "practice-folder.txt"
    assert str(stop.value) == (
        f"{layout.root} is a practice data folder (it holds practice-folder.txt):"
        " gex sync never reads NZGD_API_KEY for it, so nothing is asked of NZGD."
        " Practise this step with the practice command, from the repository:"
        " python -m tests.sync.practice run <the practice folder>. Nothing was"
        " asked, and no run was changed"
    )
    monkeypatch.setenv(common.KEY_VARIABLE, KEY)
    with pytest.raises(SyncStop, match="is a practice data folder"):
        common.read_key(layout, None)


def test_read_key_reads_the_key_of_a_practice_folder_for_a_transport_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.root.mkdir()
    _a_file(layout.root / common.PRACTICE_MARKER)
    monkeypatch.setenv(common.KEY_VARIABLE, KEY)

    assert common.read_key(layout, FakeNzgd([])) == KEY


def test_read_key_without_the_marker_is_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    layout.create()
    # The marker counts only beside state/, never inside a folder of the sync.
    for folder in (layout.state, layout.mirror, layout.staging):
        _a_file(folder / common.PRACTICE_MARKER)
    monkeypatch.setenv(common.KEY_VARIABLE, KEY)

    assert common.read_key(layout, None) == KEY
    assert common.read_key(layout, FakeNzgd([])) == KEY
    monkeypatch.setenv(common.KEY_VARIABLE, "made up\nkey")
    with pytest.raises(SyncStop, match="cannot be sent in a request header"):
        common.read_key(layout, None)
    monkeypatch.delenv(common.KEY_VARIABLE)
    with pytest.raises(MissingSecretError):
        common.read_key(layout, None)
    with pytest.raises(MissingSecretError):
        common.read_key(SourceLayout(tmp_path / "no folder here"), None)


def test_a_clock_of_words_tells_the_clocks_time_each_time_it_is_asked() -> None:
    seconds = [1_764_000_000.0]
    now = common.clock_text(lambda: seconds[0])

    assert now() == "2025-11-24T16:00:00Z"
    seconds[0] += 61.9
    assert now() == "2025-11-24T16:01:01Z"


def test_wrapped_keeps_whole_words_on_one_line() -> None:
    """Words given as whole are never broken over two lines, and read as given."""
    text = "x" * 66 + " stopped in phase fetch: KeyboardInterrupt"

    split = common.wrapped(text)
    whole = common.wrapped(text, whole=["stopped in phase fetch"])

    assert not any("stopped in phase fetch" in line for line in split)
    assert whole == ["x" * 66, "stopped in phase fetch: KeyboardInterrupt"]
    assert all(len(line) <= 79 for line in whole)
