"""Judge a stated predrill depth by the trace of its sounding.

A predrill depth says that the cone was pushed from the bottom of a hole
bored to it: above it a sounding reads no ground, or soft ground. Where its
trace reads firm ground above a stated depth, or ends above it, the trace
contradicts the depth. Curation then takes a 0 stated for the sounding
before it (:func:`rank_by`); the reader of the values, which chooses with no
trace, takes a depth before a 0. A contradicted depth is kept where no 0
and no depth that the trace does not contradict is stated beside it.
"""

from collections.abc import Callable
from typing import Protocol

import numpy as np

ABOVE_M = 0.1
"""How far in metres a reading lies above a predrill depth to be above it,
and how far above the depth a trace's last reading lies where the trace
ends above it: a hole is not bored to the centimetre, and a depth is
written to 0.1 m."""

FIRM_MPA = 1.0
"""A cone resistance above this, in MPa, is firm ground. A cone lowered down
an open hole reads 0.2 MPa or less; one pushed from the surface reads more
than this in nine readings of ten."""

FIRM_SHARE = 0.5
"""The share of the readings above a depth, of those with a cone resistance,
that read firm ground where the trace contradicts the depth: at least half.
Fewer are loose fill or soft ground, which a hole may hold."""


class Stated(Protocol):
    """A finding of the predrill depth, as the reader of the values makes it
    (:class:`geotech_extract.cpt.supplemental.Finding`): only its value is
    read here, so that curation's judgment loads nothing of the stage."""

    @property
    def value(self) -> float | None:
        """The depth stated, in metres; None for a finding without one."""
        ...


ENDS_ABOVE = "the trace ends above this depth"
FIRM_GROUND_ABOVE = "the trace reads firm ground above this depth"


def contradiction(depth: float, trace: np.ndarray | None) -> str | None:
    """Say whether a sounding's trace contradicts a stated predrill depth.

    Parameters
    ----------
    depth : float
        The depth stated, in metres.
    trace : np.ndarray or None
        The readings of the sounding: depth in column 0, the cone
        resistance in MPa in column 1 (``picture.TRACE_COLUMNS``); None
        for no trace.

    Returns
    -------
    str or None
        ``ENDS_ABOVE`` where the trace's last reading lies more than
        ``ABOVE_M`` above the depth; else ``FIRM_GROUND_ABOVE`` where at
        least ``FIRM_SHARE`` of the readings more than ``ABOVE_M`` above
        it that have a cone resistance read more than ``FIRM_MPA``; else
        None: no reading above it, little or weak resistance above it, no
        cone resistance above it, no trace, or a depth that is no depth
        (0).
    """
    if trace is None or depth <= 0:
        return None
    depths = trace[:, 0]
    if not np.isfinite(depths).any():
        return None
    if np.nanmax(depths) < depth + ABOVE_M:
        return ENDS_ABOVE
    resistance = trace[depths < depth - ABOVE_M, 1]
    resistance = resistance[np.isfinite(resistance)]
    if resistance.size and (resistance > FIRM_MPA).mean() >= FIRM_SHARE:
        return FIRM_GROUND_ABOVE
    return None


def rank_by(trace: np.ndarray | None) -> Callable[[Stated], int | None]:
    """Rank the predrill depths stated for a sounding by its trace.

    Parameters
    ----------
    trace : np.ndarray or None
        The sounding's readings (:func:`contradiction`); None for none.

    Returns
    -------
    Callable[[Stated], int or None]
        What ranks a finding of the predrill depth, for
        :func:`geotech_extract.cpt.supplemental_choice.choose`: 0 for a
        depth the trace does not contradict, 1 for a 0, 2 for a depth it
        contradicts; None for a finding without a value.
    """

    def rank(finding: Stated) -> int | None:
        """Rank a finding of the predrill depth by the trace.

        Parameters
        ----------
        finding : Stated
            The finding.

        Returns
        -------
        int or None
            0 for a depth the trace does not contradict, 1 for a 0, 2 for a
            depth it contradicts; None for a finding without a value.
        """
        if finding.value is None:
            return None
        if finding.value <= 0:
            return 1
        return 2 if contradiction(finding.value, trace) else 0

    return rank
