"""Pools of worker processes for the stages that read many files.

``gex`` gives its own process a handler of the termination signal, so that
an interrupted run still removes its temporary files. A worker made by fork
inherits that handler, and a pool that is left while its workers are alive
ends them with that very signal: the worker then begins to leave the
interpreter beside the threads of the libraries it has loaded, and can wait
for ever on a lock one of them holds. A stage was seen to hang so, at its
very end, until the worker was killed.

The pool made here avoids both halves of that: its workers answer the
termination signal, and a hangup, by ending at once, and when the work is
done they are left to come to their own end before the pool is given up.

Each stage of ``gex extract`` reads its records with
:func:`imap_with_progress`, and ``gex vs30`` takes a :func:`worker_pool`.
Be careful: every pool of the package is made here.
``tests/test_pools.py`` fails where another module writes
``multiprocessing.Pool(`` or ``mp.Pool(``; it does not see a pool made in
another way.
"""

import contextlib
import multiprocessing
import multiprocessing.pool
import os
import signal
from collections.abc import Callable, Generator, Iterator, Sequence

from tqdm import tqdm


def _end_at_once_when_terminated() -> None:
    """Give a worker the default answer to the termination signal and to a hangup.

    ``gex`` answers a hangup (a terminal closed) as it answers the
    termination signal, and a worker would inherit that handler too. A
    hangup ignored when the worker was made (``nohup``) stays ignored, as
    ``gex`` leaves it ignored itself. The worker also drops the API key
    from its environment: it does not hide the key from code that runs in
    the worker, so start a build in a terminal that does not hold the key.
    """
    # A worker reads source files, and only the sync needs the API key.
    # This keeps the key out of what a library may print or log. It does
    # not hide the key from code that runs in the worker: start a build
    # in a terminal that does not hold the key.
    os.environ.pop("NZGD_API_KEY", None)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    if signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, signal.SIG_DFL)


@contextlib.contextmanager
def worker_pool(
    processes: int | None = None,
) -> Generator[multiprocessing.pool.Pool]:
    """Give a pool of worker processes that ends by itself.

    Parameters
    ----------
    processes : int, optional
        How many workers; one for each processor if not given.

    Yields
    ------
    multiprocessing.pool.Pool
        The pool. When the block ends without an error the workers are
        waited for; when it fails they are terminated.
    """
    pool = multiprocessing.Pool(
        processes=processes, initializer=_end_at_once_when_terminated
    )
    try:
        yield pool
    except BaseException:
        pool.terminate()
        raise
    else:
        pool.close()
    finally:
        pool.join()


def _taken[T, R](
    pool: multiprocessing.pool.Pool,
    function: Callable[[T], R],
    items: Sequence[T],
    chunksize: int,
    stage: str | None,
) -> Generator[R]:
    """Hand the items to the workers, and give their results under a bar.

    Parameters
    ----------
    pool : multiprocessing.pool.Pool
        The pool.
    function : Callable[[T], R]
        What a worker runs on each item.
    items : Sequence[T]
        The items, in order.
    chunksize : int
        How many items a worker is handed at a time.
    stage : str or None
        The name the bar begins with; None for a bar without a name.

    Yields
    ------
    R
        The result of each item, in order. Nothing is handed out, and no bar
        is shown, before the first result is asked for.
    """
    yield from tqdm(pool.imap(function, items, chunksize), total=len(items), desc=stage)


@contextlib.contextmanager
def imap_with_progress[T, R](
    function: Callable[[T], R],
    items: Sequence[T],
    *,
    processes: int | None = None,
    chunksize: int = 1,
    stage: str | None = None,
) -> Generator[Iterator[R]]:
    """Run a function over items in a pool of workers, in order, under a progress bar.

    Parameters
    ----------
    function : Callable[[T], R]
        What a worker runs on each item.
    items : Sequence[T]
        The items, in order; the bar counts them.
    processes : int, optional
        How many workers, as :func:`worker_pool` takes it: one for each
        processor if not given.
    chunksize : int, default 1
        How many items a worker is handed at a time.
    stage : str, optional
        The name the bar begins with, such as ``cpt``: the stage, and the
        part of it where a stage has several bars. A bar shows on the
        terminal or in the log only; nothing reads it. Without it the bar
        has no name.

    Yields
    ------
    Iterator[R]
        The results, in the order of the items, under a ``tqdm`` bar. The
        workers are started when the block begins, but no item is handed to
        them, and no bar is shown, before the first result is asked for:
        what the block opens before then (the files a stage writes) is open
        before any worker runs. The pool is that of
        :func:`worker_pool`: when the block ends without an error its
        workers are waited for, also if not every result was taken; when it
        fails, by the error of a worker or of the block, they are terminated
        and the error goes on.
    """
    with worker_pool(processes) as pool:
        taken = _taken(pool, function, items, chunksize, stage)
        try:
            yield taken
        finally:
            # The bar is closed when the block ends, before an error of the
            # block reaches the caller, as a bar in the loop itself was.
            taken.close()
