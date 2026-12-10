"""The failures in a row of a client of the sync: wait 2, 4, 8, ... seconds, stop at ten.

The client of the API (``client.NzgdApi``) and the client of the file
store (``blobs.Blobs``) each keep a :class:`FailureRow`. After each failure
(an error of the server, or no answer) the client waits ``2 ** n`` seconds,
where ``n`` is the number of failures in a row so far, but never more than
:data:`LONGEST_BACKOFF`. The :data:`MOST_FAILURES`-th failure in a row is
:class:`~geotech_extract.sync.errors.FailuresInARow`, and an answer had
ends the row. The client decides what a failure is, and gives the words of
the stop and of the log.

Be careful: ``sync/status.py`` puts :data:`MOST_FAILURES` into its words
for this stop, and the guides say "10 failures in a row" and "ten
failures": change them with it.
"""

import logging
from collections.abc import Callable

from geotech_extract.sync.errors import FailuresInARow

MOST_FAILURES = 10
"""The failure in a row that stops a client."""
LONGEST_BACKOFF = 300.0
"""The longest wait after a failure, in seconds."""


class FailureRow:
    """The failures in a row of a client, over all its calls.

    Parameters
    ----------
    sleep : Callable[[float], None]
        Sleeps a number of seconds.
    log : logging.Logger
        The client's logger, which says each wait.
    """

    def __init__(self, sleep: Callable[[float], None], log: logging.Logger) -> None:
        """Begin with none.

        Parameters
        ----------
        sleep : Callable[[float], None]
            Sleeps a number of seconds.
        log : logging.Logger
            The client's logger, which says each wait.
        """
        self._sleep = sleep
        self._log = log
        self.failures = 0

    def end(self) -> None:
        """End the row: an answer was had."""
        self.failures = 0

    def failed(self, stop: Callable[[int], str]) -> None:
        """Count a failure, and stop at the tenth in a row.

        Parameters
        ----------
        stop : Callable[[int], str]
            Words the stop, given the failures in a row.

        Raises
        ------
        FailuresInARow
            At the tenth failure in a row, in the words ``stop`` gives.
        """
        self.failures += 1
        if self.failures >= MOST_FAILURES:
            raise FailuresInARow(stop(self.failures))

    def wait(self, words: str) -> None:
        """Wait after the failure counted last, saying so in the log.

        Parameters
        ----------
        words : str
            What failed, for the log: the request and what became of it.
        """
        delay = min(2.0**self.failures, LONGEST_BACKOFF)
        self._log.warning(
            "%s; asking again in %.0f s (failure %d in a row)",
            words,
            delay,
            self.failures,
        )
        self._sleep(delay)
