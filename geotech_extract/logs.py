"""Logging set-up and output to the screen that keep secrets out.

The steps tell the person what they did with :func:`say`; ``cli.run`` calls
:func:`configure_logging`; the sync's ``run.log`` takes
:class:`RedactingFormatter` (``sync.common.run_log``). All three pass the
text through ``credentials.redact``. Be careful: the package never calls
``print``, which does not redact; ``tests/test_repo_hygiene.py`` fails on
one.
"""

import logging
import sys
from pathlib import Path

from geotech_extract.credentials import redact

_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_installed_handlers: list[logging.Handler] = []


class RedactingFormatter(logging.Formatter):
    """A log formatter that removes secrets from everything it emits."""

    def format(self, record: logging.LogRecord) -> str:
        """Format a record, traceback included, and redact the result.

        Parameters
        ----------
        record : logging.LogRecord
            The record to format.

        Returns
        -------
        str
            The formatted text with secrets replaced.
        """
        return redact(super().format(record))


def say(text: str) -> None:
    """Write a line of text to standard output, redacted, and flush it.

    This is how the package tells a user what a command has done: no
    ``print``, so that nothing reaches the screen unredacted.

    Parameters
    ----------
    text : str
        The line, without its newline.
    """
    sys.stdout.write(redact(text) + "\n")
    sys.stdout.flush()


def configure_logging(level: int = logging.INFO, log_file: Path | None = None) -> None:
    """Send all log output to stderr and, optionally, a file, redacted.

    The handlers go on the root logger, so records from this package, from
    other libraries and from the ``warnings`` module all pass through the
    redacting formatter. Calling this again replaces the handlers installed by
    the previous call and leaves any other handler alone.

    Parameters
    ----------
    level : int
        The lowest level to emit.
    log_file : Path or None
        A file to append log output to, in addition to stderr.
    """
    root = logging.getLogger()
    for handler in _installed_handlers:
        root.removeHandler(handler)
        handler.close()
    _installed_handlers.clear()

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file is not None:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    formatter = RedactingFormatter(_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)
        _installed_handlers.append(handler)

    root.setLevel(level)
    logging.captureWarnings(True)
