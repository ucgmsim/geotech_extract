"""Tests for the pools of worker processes that the stages use."""

import multiprocessing
import re
import signal
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

import geotech_extract
from geotech_extract import parameters
from geotech_extract.borehole import ags_miner, miner
from geotech_extract.config import load_defaults
from geotech_extract.cpt import run as cpt_run
from geotech_extract.dilatometer import run as dilatometer_run
from geotech_extract.pools import imap_with_progress, worker_pool
from geotech_extract.velocity import run as velocity_run


def _sigterm_is_the_default(_task: int) -> bool:
    return signal.getsignal(signal.SIGTERM) is signal.SIG_DFL


def _same(task: int) -> int:
    return task


@pytest.fixture
def a_handler_of_sigterm() -> Iterator[None]:
    """Give the test's process a handler of SIGTERM, as `gex` gives itself one."""

    def leave(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    before = signal.signal(signal.SIGTERM, leave)
    yield
    signal.signal(signal.SIGTERM, before)


@pytest.mark.usefixtures("a_handler_of_sigterm")
def test_a_worker_does_not_inherit_the_handler_of_sigterm() -> None:
    # A worker that is told to end must end at once: with the handler of its
    # parent it would begin to leave the interpreter beside the threads of
    # the libraries it has loaded, and can wait for ever on one of their locks.
    with worker_pool(2) as pool:
        assert all(pool.map(_sigterm_is_the_default, range(8)))


@pytest.mark.usefixtures("a_handler_of_sigterm")
def test_the_workers_end_by_themselves_when_the_work_is_done() -> None:
    with worker_pool(2) as pool:
        assert pool.map(_same, range(8)) == list(range(8))
        # The children of this process are the workers of the pool.
        workers = multiprocessing.active_children()
    # 0 is a worker that came to its end; -15 one that had to be terminated.
    assert [worker.exitcode for worker in workers] == [0, 0]


def test_a_failure_while_the_pool_works_ends_its_workers() -> None:
    with pytest.raises(RuntimeError, match="stop"), worker_pool(2) as pool:
        pool.map(_same, range(8))
        workers = multiprocessing.active_children()
        raise RuntimeError("stop")
    assert len(workers) == 2
    assert not any(worker.is_alive() for worker in workers)


def test_every_pool_of_the_package_is_a_worker_pool() -> None:
    package = Path(geotech_extract.__file__).parent
    makes_a_pool = re.compile(r"\b(?:multiprocessing|mp)\.Pool\(")
    others = [
        str(path.relative_to(package))
        for path in package.rglob("*.py")
        if path.name != "pools.py" and makes_a_pool.search(path.read_text())
    ]
    assert others == []


def _sighup_is(_task: int) -> str:
    handler = signal.getsignal(signal.SIGHUP)
    if handler is signal.SIG_DFL:
        return "default"
    if handler is signal.SIG_IGN:
        return "ignored"
    return "a handler"


@pytest.fixture
def a_handler_of_sighup() -> Iterator[None]:
    """Give the test's process a handler of SIGHUP, as `gex` gives itself one."""

    def leave(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    before = signal.signal(signal.SIGHUP, leave)
    yield
    signal.signal(signal.SIGHUP, before)


@pytest.mark.usefixtures("a_handler_of_sighup")
def test_a_worker_does_not_inherit_the_handler_of_sighup() -> None:
    # A closed terminal must end a worker at once too, not through the
    # parent's handler (the hazard of SIGTERM above).
    with worker_pool(2) as pool:
        assert set(pool.map(_sighup_is, range(8))) == {"default"}


def test_a_sighup_ignored_stays_ignored_in_the_workers() -> None:
    # Under nohup the workers outlive the terminal, as gex itself does.
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with worker_pool(2) as pool:
            assert set(pool.map(_sighup_is, range(8))) == {"ignored"}
    finally:
        signal.signal(signal.SIGHUP, before)


def _fails_on_three(task: int) -> int:
    if task == 3:
        raise ValueError(f"task {task} failed")
    return task


def test_a_pool_with_a_bar_gives_the_results_in_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with imap_with_progress(_same, range(20), processes=2, chunksize=3) as results:
        workers = multiprocessing.active_children()
        assert list(results) == list(range(20))
    assert [worker.exitcode for worker in workers] == [0, 0]
    # The bar counts the items, and has no label.
    assert "| 20/20 [" in capsys.readouterr().err


def test_the_error_of_a_worker_reaches_the_caller_and_ends_the_pool() -> None:
    with (
        pytest.raises(ValueError, match="task 3 failed"),
        imap_with_progress(_fails_on_three, range(8), processes=2) as results,
    ):
        workers = multiprocessing.active_children()
        for _ in results:
            pass
    assert len(workers) == 2
    assert not any(worker.is_alive() for worker in workers)


def test_a_consumer_that_stops_early_leaves_the_workers_to_end() -> None:
    taken = []
    with imap_with_progress(_same, range(50), processes=2) as results:
        workers = multiprocessing.active_children()
        for result in results:
            taken.append(result)
            if len(taken) == 3:
                break
    assert taken == [0, 1, 2]
    # Waited for, not terminated: they came to their own end.
    assert [worker.exitcode for worker in workers] == [0, 0]


def test_an_error_of_the_consumer_terminates_the_workers() -> None:
    with (
        pytest.raises(RuntimeError, match="stop"),
        imap_with_progress(_same, range(50), processes=2) as results,
    ):
        workers = multiprocessing.active_children()
        next(iter(results))
        raise RuntimeError("stop")
    assert len(workers) == 2
    assert not any(worker.is_alive() for worker in workers)


def _mark(task: tuple[str, int]) -> int:
    folder, number = task
    (Path(folder) / f"{number}.done").write_text("")
    return number


def marks_within(folder: Path, seconds: float) -> list[str]:
    """Wait as long as a worker would need to leave a mark; give the marks."""
    deadline = time.monotonic() + seconds
    while True:
        found = (
            sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []
        )
        if found or time.monotonic() > deadline:
            return found
        time.sleep(0.02)


def test_no_task_is_handed_out_before_the_results_are_taken(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tasks = [(str(tmp_path), number) for number in range(4)]
    with imap_with_progress(_mark, tasks, processes=2) as results:
        # Where a stage opens its reports: no worker has run, no bar is shown.
        assert marks_within(tmp_path, 1.0) == []
        assert capsys.readouterr().err == ""
        assert list(results) == [0, 1, 2, 3]
    assert marks_within(tmp_path, 0) == ["0.done", "1.done", "2.done", "3.done"]


def _a_stage_whose_loop_fails(error: BaseException) -> None:
    taken = []
    with imap_with_progress(_same, range(10), processes=2) as results:
        for result in results:
            taken.append(result)
            if len(taken) == 2:
                raise error


@pytest.mark.parametrize(
    "error", [OSError(28, "No space left on device"), KeyboardInterrupt()]
)
def test_the_bar_is_closed_before_an_error_of_the_loop_reaches_the_caller(
    capsys: pytest.CaptureFixture[str], error: BaseException
) -> None:
    # A command prints one line for the error it is handed: the bar's last
    # state stands before it, on a line of its own, and not after it.
    with pytest.raises(type(error)):
        try:
            _a_stage_whose_loop_fails(error)
        except type(error):
            shown = capsys.readouterr().err
            raise

    assert shown.endswith("\n")
    assert "| 1/10 [" in shown.rsplit("\r", 1)[-1]


def test_the_bar_begins_with_the_name_of_its_stage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The last lines of a log of gex extract say which stage is running.
    with imap_with_progress(_same, range(3), processes=2, stage="cpt") as results:
        assert list(results) == [0, 1, 2]

    assert capsys.readouterr().err.lstrip("\r").startswith("cpt: ")


class _BarOpenedError(Exception):
    """Stops a stage where it opens its bar, with the name it gave the bar."""


def _no_bar(*_arguments: object, stage: str | None = None, **_options: object) -> None:
    raise _BarOpenedError(stage)


def _no_records(folder: Path) -> Path:
    """Write a record index of no records: a stage opens its bar all the same."""
    index = folder / "index.csv"
    index.write_text("nzgd_id,Type,InvestigationId\n")
    return index


def _defaults() -> dict:
    return load_defaults()["parameters"]


def _cpt(folder: Path) -> None:
    cpt_run.extract_cpt_soundings(
        _no_records(folder),
        folder,
        folder / "traces",
        folder / "failed",
        folder / "sheets.csv",
        folder / "values.csv",
        folder / "findings.csv",
        folder / "record_values.csv",
        folder / "unread.csv",
        parameters.cpt_parameters(_defaults()),
    )


def _velocity(folder: Path) -> None:
    velocity_run.extract_velocity_profiles(
        _no_records(folder),
        folder,
        folder / "columns.csv",
        folder / "readings.csv",
        parameters.velocity_parameters(_defaults()),
    )


def _dilatometer(folder: Path) -> None:
    dilatometer_run.extract_dilatometer_tests(
        _no_records(folder),
        folder,
        folder / "tests.csv",
        folder / "readings.csv",
        folder / "findings.csv",
        folder / "as_reported.csv",
        folder / "sheets.csv",
    )


def _ags_files(folder: Path) -> None:
    ags_miner.mine_borehole_log(
        [],
        folder / "results",
        folder / "log.csv",
        folder / "warnings",
        folder / "groundwater.csv",
        parameters.borehole_parameters(_defaults()),
    )


def _pdf_logs(folder: Path) -> None:
    miner._mine_files([(1, folder / "1.pdf")], (0.0, 100.0), {}, {})


@pytest.mark.parametrize(
    ("module", "run", "name"),
    [
        (cpt_run, _cpt, "cpt"),
        (velocity_run, _velocity, "velocity"),
        (dilatometer_run, _dilatometer, "dilatometer"),
        (ags_miner, _ags_files, "spt (AGS files)"),
        (miner, _pdf_logs, "spt (PDF logs)"),
    ],
    ids=["cpt", "velocity", "dilatometer", "ags", "pdf"],
)
def test_the_bar_of_each_stage_is_named_for_its_stage(
    module: ModuleType,
    run: Callable[[Path], None],
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The bar is stopped where the stage opens it: nothing is read or run.
    monkeypatch.setattr(module, "imap_with_progress", _no_bar)

    with pytest.raises(_BarOpenedError) as opened:
        run(tmp_path)

    assert opened.value.args == (name,)


def _has_api_key() -> bool:
    import os

    return "NZGD_API_KEY" in os.environ


def test_workers_do_not_need_the_sync_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", "synthetic")
    with worker_pool(1) as pool:
        assert not pool.apply(_has_api_key)
    assert _has_api_key()
