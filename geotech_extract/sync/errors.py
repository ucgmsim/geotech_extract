"""What stops a run of the sync: the classes of stop that its parts share.

Many modules of ``sync/`` raise these. A stop is an exception: the run, or
the verify, stops, and the stop's words say why, for a person. What each
class does to a run:

- :class:`SyncStop`: the run stops for a person to look. It is left
  unfinished at its phase, and the next call takes it up. A ``SyncStop``
  raised before a run is begun or taken up is a refusal. A refused call asks
  nothing, reads no key, and begins, takes up or ends no run. It may make
  the source's missing folders, and bring an older store to this version's
  schema.
- :class:`UnexpectedAnswer`, a ``SyncStop``: NZGD answered with a status, or
  a body of a shape, that the sync was not built for. Where it stops the
  run, the run is left unfinished, as for any ``SyncStop``. About one
  record's links, in phase ``FETCH`` or in a verify, it stops nothing: the
  record is noted as one whose links could not be got.
- :class:`FailuresInARow`, a ``SyncStop``: the tenth failure in a row of a
  client. The run is left unfinished. In phase ``FETCH`` and in a verify, the
  record it was met at stops the run once only (``sync/stops.py``); it is the
  only stop with that rule. In ``LIST`` or ``COMPARE`` no record is noted,
  and it stops every call that meets it.
- :class:`ListingInDoubt`, a ``SyncStop``: the listing cannot be trusted. The
  run is ended, not left unfinished, and the next call begins a new run that
  lists NZGD again.
- :class:`UnstorableName`, a ``SyncStop``: a listed file cannot be given a
  name in its record's folder. The run is left unfinished, and every next
  call stops at it until the code changes.

Other classes are kept with the code that raises them: the client's own
refusal of the key (``client.Refused``, a ``SyncStop``); the failures that
are not a ``SyncStop``, of the client (``client.NotFound``,
``client.RecordRefused``), of the transport (``transport.TransportError``)
and of the store (``store.StoreError`` and its ``store.RowRefused``); and
the engine's refusal of a plan (``apply.ApplyStop``, a ``SyncStop``).

**Never rename a class of stop**, here or elsewhere in ``sync/``. Its name is
stored: ``common.stop_words`` writes it at the start of the stop's words, in
``report.txt`` and in the stop's event in the store. ``sync/status.py`` reads
it back by name (``GOT_PAST_BY_ITSELF``, ``WAITS_FOR_A_PERSON`` and
``_PHRASES``) to say whether the next run gets past the stop by itself. A new
class of stop must be put in one of those two tuples.
``tests/sync/test_status.py::test_every_stop_the_sync_defines_is_classified_once``
fails until it is, for a new class of this file or a new subclass of
``SyncStop``. It does not catch a new class elsewhere in ``sync/`` that is
not a ``SyncStop``, such as ``store.StoreError``.
"""


class SyncStop(RuntimeError):  # noqa: N818 - the run stops; not a fault of the code
    """Raised when the run must stop; its words say why."""


class UnexpectedAnswer(SyncStop):
    """Raised for an answer of a status, or a body of a shape, not expected."""


class FailuresInARow(SyncStop):
    """Raised at the tenth failure in a row of a client of the API or of the file store.

    A failure is an error of the server (a 5xx; a 429 of the file store) or
    no answer at all. It is the only stop for which a record stops a run (in
    phase ``FETCH``), or a verify, once only (``sync/stops.py``). Every other
    stop, and this one in ``LIST`` or ``COMPARE``, stops each call that
    meets it.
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
