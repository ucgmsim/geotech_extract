"""Times as the package writes them: in UTC, ``YYYY-MM-DDTHH:MM:SSZ``.

Nothing here reads the clock (the sync's rows are worked out from what they
are given, and import this module): the time of a step is read by
:func:`geotech_extract.provenance.utc_now`.

The sync, the locks, ``gex build-db`` (``db.records``) and every stamp of a
step (``provenance``) write their times with it. Be careful: these times are
stored. ``tests/test_times.py`` pins their form (a year before 1000 has four
digits too), and that the module reads no clock.
"""

from datetime import UTC, datetime

UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
"""The format of a time in UTC, for ``strftime`` and ``strptime``."""


def utc_of(when: datetime) -> str:
    """Write a moment in UTC.

    Parameters
    ----------
    when : datetime
        The moment, with its offset from UTC.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped, the year in
        four digits whatever it is (``0001-01-01T00:00:00Z``).
    """
    # Not strftime: its %Y gives a year below 1000 without its zeros.
    written = when.astimezone(UTC).replace(tzinfo=None, microsecond=0)
    return f"{written.isoformat()}Z"


def utc_text(seconds: float) -> str:
    """Write a time in UTC.

    Parameters
    ----------
    seconds : float
        Seconds since the epoch.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped, the year in
        four digits whatever it is (``0001-01-01T00:00:00Z``).
    """
    return utc_of(datetime.fromtimestamp(seconds, UTC))


def utc_of_listed(text: str | None) -> str | None:
    """Write a time a listing gave in UTC, to the whole second.

    Parameters
    ----------
    text : str or None
        The time as listed: an ISO time with an offset or ``Z``, its seconds
        with a fraction of any number of digits or none
        (``2011-06-01T12:00:00.123+12:00``, ``2024-10-19T17:56:31.1234567Z``).

    Returns
    -------
    str or None
        ``YYYY-MM-DDTHH:MM:SSZ``, the seconds' fraction dropped, the year in
        four digits whatever it is (``0001-01-01T00:00:00Z``, what a .NET
        service gives for a date never set); None if the text is None or
        empty, has no offset, or is not such a time.
    """
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text)
        if when.utcoffset() is None:
            return None
        return utc_of(when)
    except (ValueError, OverflowError):
        return None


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
