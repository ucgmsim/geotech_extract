"""What stops a run of the sync, shared by its parts.

A :class:`SyncStop` stops a run for a person to look: its words say why.
The client's own refusal (``client.Refused``) and its failures that are not
stops (``client.TransportError``, ``client.NotFound``) are the client's.
"""


class SyncStop(RuntimeError):  # noqa: N818 - the run stops; not a fault of the code
    """Raised when the run must stop; its words say why."""


class UnexpectedAnswer(SyncStop):
    """Raised for an answer of a status, or a body of a shape, not expected."""


class UnstorableName(SyncStop, ValueError):  # noqa: N818 - the name the plan gives it
    """Raised when a listed file cannot be given a name in its record's folder."""
