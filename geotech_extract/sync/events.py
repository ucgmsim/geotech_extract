"""How an event of a run is noted: said in the log, then added to the store.

The check of a held file (``sync/check.py``), phase ``FETCH``
(``sync/fetch.py``), the look before the apply (``sync/apply_run.py``), the
rule of a record that stops a run once (``sync/stops.py``) and
``gex sync verify`` note what happens to a record or a file with
:func:`note_event`. The log line is the caller's, by its own logger, since a
run's log names the logger of each line.
"""

import logging
from collections.abc import Callable

from geotech_extract.sync.store import Store


def about(record_id: int, file_id: str) -> str:
    """Name a file in the words of a request about its blob, or of an event.

    Parameters
    ----------
    record_id : int
        Its record.
    file_id : str
        Its id.

    Returns
    -------
    str
        ``record <record>, file <id>``.
    """
    return f"record {record_id}, file {file_id}"


def note_event(
    log: logging.Logger,
    store: Store,
    run_id: int,
    kind: str,
    words: str,
    now: Callable[[], str],
    *,
    record_id: int,
    file_id: str | None = None,
    quiet: bool = False,
) -> None:
    """Say an event of a run in the log, then add it to the store.

    Parameters
    ----------
    log : logging.Logger
        The caller's logger: a run's log names it.
    store : Store
        The sync's store.
    run_id : int
        The run.
    kind : str
        The event's kind.
    words : str
        What happened.
    now : Callable[[], str]
        Gives the time, in UTC; asked once the line is logged.
    record_id : int
        The record it is about.
    file_id : str or None
        The file of the record it is about, if any.
    quiet : bool
        Whether the line is logged at DEBUG (an event of which there is one
        for each file, as a file fetched or found the same); else at INFO.

    Raises
    ------
    StoreError
        If the store cannot be written.
    """
    named = f"record {record_id}" if file_id is None else about(record_id, file_id)
    log.log(logging.DEBUG if quiet else logging.INFO, "%s: %s: %s", named, kind, words)
    store.add_event(
        run_id, kind, words, record_id=record_id, file_id=file_id, now=now()
    )
