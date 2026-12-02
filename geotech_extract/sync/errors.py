"""What stops a run of the sync, shared by its parts.

A :class:`SyncStop` stops a run for a person to look: its words say why.
The client's own refusal (``client.Refused``) and the failures that are not
stops are the client's (``client.NotFound``) and the transport's
(``transport.TransportError``). :class:`FailuresInARow`, the tenth failure
in a row of a client, is the only stop a record stops a run once for.
"""


class SyncStop(RuntimeError):  # noqa: N818 - the run stops; not a fault of the code
    """Raised when the run must stop; its words say why."""


class UnexpectedAnswer(SyncStop):
    """Raised for an answer of a status, or a body of a shape, not expected."""


class FailuresInARow(SyncStop):
    """Raised at the tenth failure in a row of a client of the API or of the file store.

    A failure is an error of the server (a 5xx; a 429 of the file store) or
    no answer at all. It is the one stop a record stops a run, or a verify,
    once for (``sync/stops.py``): every other stops each call that meets it.
    """


class ListingInDoubt(SyncStop):
    """Raised when a run's listing cannot be trusted: the run is ended, not taken up.

    Parameters
    ----------
    words : str
        Why the run stops, for the person who runs it.
    note : str
        Why the run is ended, for its row of the store.
    """

    def __init__(self, words: str, *, note: str) -> None:
        """Make the stop.

        Parameters
        ----------
        words : str
            Why the run stops, for the person who runs it.
        note : str
            Why the run is ended, for its row of the store.
        """
        super().__init__(words)
        self.note = note


class UnstorableName(SyncStop, ValueError):  # noqa: N818 - the name the plan gives it
    """Raised when a listed file cannot be given a name in its record's folder."""
