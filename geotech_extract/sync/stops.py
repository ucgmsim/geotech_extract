"""A record stops a run once: the rule of the two loops over records that ask NZGD.

Phase ``FETCH`` of a run (``sync/fetch.py``) and ``gex sync verify``
(``sync/verify.py``) go through records one at a time. For each record they
ask NZGD: its API for the record's links, and its file store for the
record's blobs. A *call* is one ``gex sync run`` or ``gex sync verify``
command; one run, or one verify, can take several calls.

**The problem.** The client of the API and the client of the file store stop
a call at the tenth failure in a row (an error of the server, or no answer):
``errors.FailuresInARow``. Such a stop leaves the run to be taken up where it
stood, and the next call asks for the same record first. So a record whose
requests always fail would stop every call, for ever.

**The rule.** So that stop is noted with the record it was met at, and it
stops the run at that record once only (:func:`once`):

1. The stop is met while a call works on a record that has no event
   ``common.EVENT_STOPPED_AT`` in the run. That event is noted, about the
   record, with the words of the stop, and the stop goes up as before: the
   call stops.
2. The stop is met while a later call of the same run works on a record
   that has that event (read by its kind and its record, never by its
   words). Then the record is *passed by*: the call skips it. An event of
   the kind that the caller names says so (its words end with
   :data:`PASSED_BY`), and :class:`PassedBy` is raised in place of the
   stop, so that the caller's loop goes on with the next record. Each
   file of the record that the call had still to work on is noted too
   (:func:`rest`). A later run asks for the record again.

The clients' own counts of failures in a row are kept as they are. So if the
next record fails too, NZGD is down, and the stop comes at once, noted at
that record. A run with k records broken for good ends after at most k + 1
calls. A new run can be stopped by the same record once again, because the
event belongs to the run.

**Every other stop goes up untouched**, at every call that meets it, and no
record is noted or passed by: such a stop is not a record's, and passing
records by would only hide it. These stops are:

- the client's stops for a request to slow down: the third 429, or one that
  asks for more than an hour (the next call waits out what NZGD asked, an
  hour at most, by itself);
- a request that cannot be sent (it would be the same for every record);
- a link to a host that is not of the file store's form
  (``blobs._FILE_STORE``): it would be the same for every record, and if NZGD
  moved its file store, passing records by would hide it;
- the key refused (``client.Refused``: the request and the count are
  refused, and a person mends the key);
- an answer not expected (``UnexpectedAnswer``). The caller takes it as a
  record whose links could not be got, or as a record refused while the key
  is accepted (``NzgdApi.files``).

When you would change it: to let another kind of stop pass a
record by.

Be careful: the rule reads the events by kind and record,
never by their words; and ``gex sync status`` says that the next run gets
past ``FailuresInARow`` by itself because of this rule
(``sync/status.py::GOT_PAST_BY_ITSELF``). The tests:
``test_a_record_broken_for_good_stops_a_run_once``,
``test_two_records_broken_for_good_end_a_run_in_three_calls`` and
``test_a_stop_not_of_failures_in_a_row_stops_every_run_call_and_passes_none_by``
in ``tests/sync/test_run_whole.py``, and in ``tests/sync/test_verify.py``
the tests of the same names with ``verify`` in place of ``run``. The last
of the three covers the stops for a request to slow down and for a request
that cannot be sent; it does not cover the key refused or
``UnexpectedAnswer``.
"""

import logging
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager

from geotech_extract.sync import common, events
from geotech_extract.sync.errors import FailuresInARow
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

PASSED_BY = "it stopped an earlier call too: passed by"
"""How the words of the event of a record passed by end."""
WITH_RECORD = "not asked: its record stopped an earlier call too, and was passed by"
"""The words of the event of each file of a record passed by after the one it
stopped at."""


class PassedBy(Exception):  # noqa: N818 - the record is passed by; not a fault
    """Raised in place of the tenth failure in a row at a record that stopped a call.

    The record is passed by: the caller skips it, and goes on with the next.
    """


@contextmanager
def once(
    store: Store,
    run_id: int,
    record_id: int,
    now: Callable[[], str],
    *,
    kind: str,
    file_id: str | None = None,
) -> Generator[None]:
    """Let the tenth failure in a row met at a record stop the run once.

    Use it as ``with stops.once(store, run_id, record_id, now, kind=...):``
    around the requests about one record (or one file of it), as
    ``fetch.py::_Phase.record``, ``fetch.py::_Phase.one`` and
    ``verify.py::_Verifying._check`` do. ``@contextmanager`` lets a
    ``with`` statement use this function. The block of the ``with`` runs
    where this function says ``yield``, so the ``except`` below catches a
    stop raised in it ("Context managers and with" in
    ``docs/changing-the-code.md``). The module's docstring gives the rule.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    record_id : int
        The record the block works on.
    now : Callable[[], str]
        Gives the time, in UTC.
    kind : str
        The kind of the event of the record passed by: that of a record
        whose links could not be got, or that of a file that could not be
        got.
    file_id : str or None
        The file the block works on, if any; the event of the record passed
        by is about it.

    Yields
    ------
    None
        Control, for the requests about the record.

    Raises
    ------
    FailuresInARow
        The stop met in the block, if the record has not stopped the run
        before: ``common.EVENT_STOPPED_AT`` is noted about it first.
    PassedBy
        In place of that stop, if the record stopped an earlier call of the
        run: the event of its passing by is noted first.
    SyncStop
        Any other stop met in the block, untouched: nothing is noted.
    StoreError
        If the store cannot be read or written.
    """
    try:
        yield
    except FailuresInARow as stop:
        if not store.has_event(run_id, common.EVENT_STOPPED_AT, record_id=record_id):
            events.note_event(
                _log,
                store,
                run_id,
                common.EVENT_STOPPED_AT,
                str(stop),
                now,
                record_id=record_id,
            )
            raise
        words = f"{stop}; {PASSED_BY}"
        _log.warning("record %d: %s: %s", record_id, kind, words)
        store.add_event(
            run_id, kind, words, record_id=record_id, file_id=file_id, now=now()
        )
        raise PassedBy(words) from None


def rest(
    store: Store,
    run_id: int,
    record_id: int,
    now: Callable[[], str],
    *,
    kind: str,
    file_ids: Iterable[str],
) -> None:
    """Note each file of a record passed by that the call had still to work on.

    These are the files after the one the record was passed by at; that file
    gets its event from :func:`once`. Each file gets an event of the kind
    given, with the words :data:`WITH_RECORD`: it was not asked for.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run.
    record_id : int
        The record passed by.
    now : Callable[[], str]
        Gives the time, in UTC.
    kind : str
        The kind of the event of a file that could not be got.
    file_ids : Iterable[str]
        The files of the record the call had still to work on, in order.

    Raises
    ------
    StoreError
        If the store cannot be written.
    """
    for file_id in file_ids:
        events.note_event(
            _log,
            store,
            run_id,
            kind,
            WITH_RECORD,
            now,
            record_id=record_id,
            file_id=file_id,
        )
