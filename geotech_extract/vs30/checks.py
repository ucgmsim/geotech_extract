"""The check of a number that the Vs30 estimators are handed: finite, and not below 0.

``profile.py``, ``spt.py`` and ``spt_correlations.py`` call
:func:`require_finite` on what they are given. Be careful: its message can
be stored. Where the error stops one correlation of a test, ``estimate.py``
writes its class and message as the reason of that correlation's estimates,
whose outcome is then ``failed``.
"""

import math


def require_finite(value: float, what: str, *, above_zero: bool) -> None:
    """Refuse a value that is not a finite number above 0, or of 0 or more.

    Parameters
    ----------
    value : float
        The value.
    what : str
        What the value is, to begin the message.
    above_zero : bool
        Whether the value must be above 0; if not, 0 will do.

    Raises
    ------
    ValueError
        If the value is not a finite number above 0 (``{what} must be a
        finite number above 0, not {value}.``), or, where 0 will do, of 0 or
        more (``{what} must be a finite number of 0 or more, not {value}.``).
    """
    if above_zero:
        if not (math.isfinite(value) and value > 0):
            raise ValueError(f"{what} must be a finite number above 0, not {value}.")
    elif not (math.isfinite(value) and value >= 0):
        raise ValueError(f"{what} must be a finite number of 0 or more, not {value}.")
