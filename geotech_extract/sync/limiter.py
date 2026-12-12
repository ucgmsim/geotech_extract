"""The rate limit of the requests to NZGD's API, counted in the sync's store.

Every request the API's client (``client.NzgdApi``) makes, a request asked
again included, first waits on a :class:`Limiter`: at most 250 requests in
any 300 s and a margin of 2 s, each recorded in the store before it is made,
so that the limit holds across a restart; and a wait the API asks for (a
429) is a hold-off kept in the store too.

Where it sits in a run: ``common.make_client`` makes the :class:`Limiter`
of each client of the API. ``client.NzgdApi`` calls :meth:`Limiter.wait`
before each request, and :meth:`Limiter.hold_off` when NZGD asks it to
slow down. The requests to the file store (``sync/blobs.py``) do not pass
here, and are not counted. This file keeps its times in the store
(``store.Store``).

When you would change it: only if the group agrees another pace with NZGD.
The pace is the default of :class:`Limiter` (``limit`` and ``window``); no
setting changes it.

Be careful: the limiter counts only the requests of this sync, under its
``root``. Another client of NZGD at the same time is not counted, so never
run two (rule 1 of ``AGENTS.md``). Why the pace is as it is: rule 1 of
``docs/methods/the-syncs-safeguards.md``.
"""

import logging
import time
from collections.abc import Callable

from geotech_extract.sync.store import Store

# The limiter's lines of the log keep the logger they had when the limiter was
# the client's: a run's log names it.
_log = logging.getLogger("geotech_extract.sync.client")

_LONGEST_HOLD_OFF = 3600.0
"""The longest a limiter holds off, in seconds, whatever end it recorded."""
_MARGIN = 2.0
"""Seconds past its window that a request still counts. Our clock times a request
when it is sent, the API when it arrives: while their times of travel differ by
less than this, the API sees no more than the limit in any window."""
_LONGEST_WINDOW = 600.0
"""The longest window of a limiter, in seconds: as long as the store
remembers a request (``Store.add_request``)."""


class Limiter:
    """The rate limit of the requests to the API, counted in the store.

    At most ``limit`` requests are made in any ``window`` seconds and the
    margin of 2 s more (:data:`_MARGIN`: the API counts a request when it
    arrives, we when it is sent). The time of each request is recorded in
    the store before the request is made, so that a process that starts
    after a crash, or another limiter on the same store, counts it. A recorded time later than the clock (the clock
    stepped back) counts as made when the limiter first saw it so, so that
    it never holds a request back longer than one window.

    A wait the API asks for is a hold-off (:meth:`hold_off`): no request is
    made before its end, which is kept in the store, so that a process that
    starts after a stop waits too. An end more than 3600 s after the clock
    (the clock stepped back) is taken as 3600 s from it.

    Parameters
    ----------
    store : Store
        The store, whose table ``request`` is the limiter's memory.
    limit : int
        The most requests in a window.
    window : float
        The window, in seconds; with the margin at most 600, as long as the
        store remembers a request.
    clock : Callable[[], float]
        The time, in seconds since the epoch.
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    """

    def __init__(
        self,
        store: Store,
        *,
        limit: int = 250,
        window: float = 300.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Make a limiter.

        Parameters
        ----------
        store : Store
            The store, whose table ``request`` is the limiter's memory.
        limit : int
            The most requests in a window.
        window : float
            The window, in seconds; with the margin at most 600.
        clock : Callable[[], float]
            The time, in seconds since the epoch.
        sleep : Callable[[float], None]
            Sleeps a number of seconds.

        Raises
        ------
        ValueError
            If the limit is below 1, or the window not above 0 or longer than
            the store remembers.
        """
        if limit < 1 or not 0 < window <= _LONGEST_WINDOW - _MARGIN:
            raise ValueError(
                f"a limit of {limit} requests in {window} s: there must be room"
                " for one, in a window of at most"
                f" {_LONGEST_WINDOW - _MARGIN:.0f} s (with the margin, {_MARGIN:.0f} s)"
            )
        self._store = store
        self._limit = limit
        self._window = window
        self._clock = clock
        self._sleep = sleep
        self._first_seen_late: dict[float, float] = {}

    def now(self) -> float:
        """Read the same clock that records the wait after a 429.

        Returns
        -------
        float
            Seconds since the Unix epoch.
        """
        return self._clock()

    def hold_off(self, seconds: float) -> None:
        """Make no request for a time, in this process and in those after it.

        Parameters
        ----------
        seconds : float
            How long, from now.

        Raises
        ------
        StoreError
            If the store cannot be written.
        """
        self._store.set_not_before(self._clock() + seconds)

    def _held_until(self, now: float) -> float | None:
        """Read the end of the hold-off, at most an hour from now.

        Parameters
        ----------
        now : float
            The time.

        Returns
        -------
        float or None
            When the hold-off ends; None if none was recorded. An end more
            than an hour away is recorded again as an hour from now.
        """
        held = self._store.not_before()
        if held is not None and held - now > _LONGEST_HOLD_OFF:
            held = now + _LONGEST_HOLD_OFF
            self._store.set_not_before(held)
        return held

    def wait(self) -> None:
        """Sleep until a request may be made, then record it as made now.

        A request may be made once the hold-off has ended, and while fewer
        than ``limit`` requests are in the window and the margin: a request
        counts until it is more than ``window`` and 2 s old.

        Raises
        ------
        StoreError
            If the store cannot be read or written.
        """
        while True:
            now = self._clock()
            held = self._held_until(now)
            if held is not None and held > now:
                _log.info(
                    "waiting %.0f s before the next request to the API, as it asked",
                    held - now,
                )
                self._sleep(held - now)
                continue
            edge = self._window + _MARGIN
            ends = sorted(
                end
                for end in (
                    self._counted_at(at, now) + edge
                    for at in self._store.request_times(now - edge)
                )
                if end > now
            )
            if len(ends) < self._limit:
                break
            # Once all but limit - 1 of them have left the window and the margin.
            delay = ends[len(ends) - self._limit] - now
            _log.debug("waiting %.1f s for the rate limit", delay)
            self._sleep(delay)
        self._store.add_request(now)

    def _counted_at(self, at: float, now: float) -> float:
        """Tell when a recorded request counts as made.

        Parameters
        ----------
        at : float
            When it was recorded as made.
        now : float
            The time.

        Returns
        -------
        float
            ``at``; or, for a time that was later than the clock when the
            limiter first saw it, the clock's time then.
        """
        if at > now:
            return self._first_seen_late.setdefault(at, now)
        return self._first_seen_late.get(at, at)
