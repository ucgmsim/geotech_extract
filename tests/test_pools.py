"""Tests for the pools of worker processes that the stages use."""

import multiprocessing
import re
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest

import geotech_extract
from geotech_extract.pools import worker_pool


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
