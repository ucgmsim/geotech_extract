"""Times as the sync writes them: in UTC, ``YYYY-MM-DDTHH:MM:SSZ``."""

from datetime import UTC, datetime

UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
"""The format of a time in UTC, for ``strftime`` and ``strptime``."""


def utc_text(seconds: float) -> str:
    """Write a time in UTC.

    Parameters
    ----------
    seconds : float
        Seconds since the epoch.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped.
    """
    return datetime.fromtimestamp(seconds, UTC).strftime(UTC_FORMAT)


def utc_seconds(text: str) -> float:
    """Read a time written in UTC.

    Parameters
    ----------
    text : str
        ``YYYY-MM-DDTHH:MM:SSZ``.

    Returns
    -------
    float
        Seconds since the epoch.

    Raises
    ------
    ValueError
        If the text is not a time so written.
    """
    return datetime.strptime(text, UTC_FORMAT).replace(tzinfo=UTC).timestamp()
