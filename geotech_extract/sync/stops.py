"""A record stops a run once: the rule of both loops over records that ask the site.

Phase ``FETCH`` of a run (``sync/fetch.py``) and ``gex sync verify``
(``sync/verify.py``) go through records one at a time, asking the API for
each record's links and the file store for its blobs. The client of the API
and that of the file store stop a call (``SyncStop``) at the tenth failure
in a row (an error of the server, or no answer). Such a stop
leaves the run to be taken up where it stood, and the next call asks for the
same record first: a record whose requests always fail would stop every
call, for ever. So a stop of the site is noted with the record it was met at,
and stops the run at that record once (:func:`once`):

1. Met while a call works on a record that has no event
   ``common.EVENT_STOPPED_AT`` in the run: that event is noted, about the
   record, its words what stopped it, and the stop goes up as before.
2. Met while a later call of the same run works on a record that has that
   event (read by kind and record, never by words): the record is passed by
   instead. An event of the kind the caller names says so (its words end
   :data:`PASSED_BY`), and :class:`PassedBy` is raised in place of the stop,
   for the caller's loop to go on with the next record; each file of the
   record it had still to work on is noted too (:func:`rest`).

The clients' own counts of failures in a row are kept as they are: if the
next record fails too, the site is down, and the stop comes at once, noted
at that record. A run with k records broken for good ends after at most k + 1
calls. A new run can be stopped by the same record once again: the event is
the run's. An answer not expected (``UnexpectedAnswer``) is the caller's (a
record whose links are not had, or refused while the key is accepted:
``NzgdApi.files``), not a stop here. Nor is a refusal of the key
(``client.Refused``: the request and the count refused) a record's: it goes
up untouched, no record noted or passed by, and stops every call at its
first request until a person mends the key.
"""

import logging
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager

from geotech_extract.sync import common
from geotech_extract.sync.client import Refused
from geotech_extract.sync.errors import SyncStop, UnexpectedAnswer
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

PASSED_BY = "it stopped an earlier call too: passed by"
"""How the words of the event of a record passed by end."""
WITH_RECORD = "not asked: its record stopped an earlier call too, and was passed by"
"""The words of the event of each file of a record passed by after the one it
stopped at."""


class PassedBy(Exception):  # noqa: N818 - the record is passed by; not a fault
    """Raised in place of a stop of the site at a record that stopped an earlier call."""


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
    """Let a stop of the site met at a record stop the run once.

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
        The kind of the event of the record passed by: one of a record whose
        links were not had, or of a file not had.
    file_id : str or None
        The file the block works on, if any; the event of the record passed
        by is about it.

    Yields
    ------
    None
        Control, for the requests about the record.

    Raises
    ------
    SyncStop
        The stop met in the block, if the record has not stopped the run
        before: ``common.EVENT_STOPPED_AT`` is noted about it first. An
        answer not expected, or the key refused, goes up untouched.
    PassedBy
        In place of the stop met in the block, if the record stopped an
        earlier call of the run: the event of its passing by is noted first.
    StoreError
        If the store cannot be read or written.
    """
    try:
        yield
    except (UnexpectedAnswer, Refused):
        raise
    except SyncStop as stop:
        if not store.has_event(run_id, common.EVENT_STOPPED_AT, record_id=record_id):
            _log.info("record %d: %s: %s", record_id, common.EVENT_STOPPED_AT, stop)
            store.add_event(
                run_id,
                common.EVENT_STOPPED_AT,
                str(stop),
                record_id=record_id,
                now=now(),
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
    """Note each file of a record passed by after the one it was passed by at.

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
        The kind of the event of a file not had.
    file_ids : Iterable[str]
        The files of the record the call had still to work on, in order.

    Raises
    ------
    StoreError
        If the store cannot be written.
    """
    for file_id in file_ids:
        _log.info("record %d, file %s: %s: %s", record_id, file_id, kind, WITH_RECORD)
        store.add_event(
            run_id, kind, WITH_RECORD, record_id=record_id, file_id=file_id, now=now()
        )
