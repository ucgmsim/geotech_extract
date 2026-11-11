"""Logging set-up that keeps secrets out of log output."""

import logging
import sys
from pathlib import Path

from geotech_extract.credentials import redact

_LOGGER_NAME = "geotech_extract"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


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


def configure_logging(level: int = logging.INFO, log_file: Path | None = None) -> None:
    """Send the package's log output to stderr and, optionally, a file.

    Every handler redacts secrets. The package logger stops propagating to
    the root logger, so no other handler can emit an unredacted record.
    Calling this again replaces the handlers installed by the previous call.

    Parameters
    ----------
    level : int
        The lowest level to emit.
    log_file : Path or None
        A file to append log output to, in addition to stderr.
    """
    logger = logging.getLogger(_LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file is not None:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    formatter = RedactingFormatter(_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    logger.setLevel(level)
    logger.propagate = False
