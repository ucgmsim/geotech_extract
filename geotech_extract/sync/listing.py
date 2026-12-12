"""The listing of every record of NZGD, with its files, into a run's store.

The first phase of a run (``sync/run.py``) calls :func:`list_all`. It asks
NZGD's API for the records, a page at a time (``client.NzgdApi``), reads
each record with :func:`parse_record` and each of its files with
:func:`_parse_file`, and adds each page to the store (``store.Store``).
Change this file when NZGD renames a field of a record or of a file, or
gives it as another kind of value: the recipe
``docs/tasks/adapt-to-an-api-change.md`` says how. Be careful: the names of
the 26 fields of a record (``CATALOG_FIELDS``) are also the columns of the
catalog, so keep them.

:func:`list_all` asks the API for its records 50 at a time, by id, from the
first, with their files, and adds each page to the run's listing in the
store whole or not at all. It is checked against the API's count of records,
asked before and after: a listing short of both stops the run. A listing
that stopped goes on, when asked again for the same run, after the last
record it added; the count before is the one it asked first.

:func:`parse_record` reads a row of a page. A row, or a file entry of a
record whose files are kept, that lacks what the sync needs stops the run
with :class:`~geotech_extract.sync.errors.UnexpectedAnswer`: the words say
what was expected and where (the record, the entry, the field), and hold
nothing else of the answer. Six fields of a file entry may be missing
without a stop: :func:`_parse_file` says what each does then.

Last, lone surrogates and the NUL. JSON may carry half of a character, a lone surrogate
(an escape such as ``\\ud83d``: for example, a text cut in the middle of an
emoji), which ``json.loads`` keeps and the store cannot hold. Every text
:func:`parse_record` keeps but a file's id has each lone surrogate replaced
by U+FFFD, the character that stands for one that cannot be read, and each
NUL replaced in the same way, since the reader of the record index cuts a
cell at one, with a
warning in the log that names the record, the entry and the field (and
nothing of the text); a file id that holds one is refused, as an id the
store cannot hold.
"""

import logging
import math
import re
import unicodedata
from collections.abc import Callable, Collection, Mapping
from typing import Any

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.sync.client import NzgdApi, is_whole
from geotech_extract.sync.errors import ListingInDoubt, UnexpectedAnswer
from geotech_extract.sync.model import ListedFile, ListedRecord
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

PROGRESS_PAGES = 100
"""How many pages the listing asks between two lines of progress in the log."""

EVENT_RESUMED = "listing resumed"
"""The kind of the event of a listing that goes on after a stop."""
EVENT_LISTED = "listed"
"""The kind of the event of a listing that reached its end."""
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
"""Half of a character: a str holds a surrogate only alone."""
_NUL = "\x00"
"""The character U+0000, at which the reader of the record index cuts a cell."""
_REPLACEMENT = "\ufffd"
"""The character that stands for one that cannot be read: U+FFFD."""


def _storable(place: str, name: str, value: str) -> str:
    """Give a listed text the store and the record index can hold.

    Two kinds of character are replaced by U+FFFD: a lone surrogate, which
    the store cannot hold, and a NUL (U+0000), at which the reader of the
    record index cuts a cell without a word. Each kind that the text holds
    has its own warning.

    Parameters
    ----------
    place : str
        Where the text is, in the words of the warning.
    name : str
        Its field.
    value : str
        The text, as JSON gives it.

    Returns
    -------
    str
        The text; if it holds a lone surrogate or a NUL, with each replaced
        by U+FFFD, and a warning logged for each kind that names the place
        and the field.
    """
    if _LONE_SURROGATE.search(value) is not None:
        _log.warning(
            "%s: its %s holds a lone surrogate, half of a character, which cannot"
            " be stored: it is kept as U+FFFD, the character that stands for one"
            " that cannot be read",
            place,
            name,
        )
        value = _LONE_SURROGATE.sub(_REPLACEMENT, value)
    if _NUL in value:
        _log.warning(
            "%s: its %s holds a NUL character, which the reader of the record"
            " index cannot read past: it is kept as U+FFFD, the character that"
            " stands for one that cannot be read",
            place,
            name,
        )
        value = value.replace(_NUL, _REPLACEMENT)
    return value


def _is_scalar(value: object) -> bool:
    """Tell whether a value is one a catalog field may hold.

    Parameters
    ----------
    value : object
        Any value.

    Returns
    -------
    bool
        Whether it is null, a boolean, a whole number, a finite number or a
        text: not an object or a list.
    """
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, (str, int))


def parse_record(row: Mapping[str, Any], types: Collection[str]) -> ListedRecord:
    """Read a row of the listing.

    Parameters
    ----------
    row : Mapping[str, Any]
        The row, as the API gives it.
    types : Collection[str]
        The types of record whose files are kept.

    Returns
    -------
    ListedRecord
        The record: its id, its type, its 26 catalog fields as listed (in
        the order of :data:`CATALOG_FIELDS`), and, for a record of one of
        ``types``, its files in the order listed. The files of a record of
        another type are neither kept nor checked, but they must be a list.
        A text with a lone surrogate or a NUL is kept with U+FFFD in its
        place (see the module).

    Raises
    ------
    UnexpectedAnswer
        If the row is not an object, or has no ``Id`` that is a whole number
        above 0, no ``Type`` that is a text of at least one character, any
        of the 26 fields missing or holding an object, a list or a number
        that is not finite, or ``Files`` that are not a list; or, for a
        record whose files are kept, an entry of them is not as
        :func:`_parse_file` needs it.
    """
    if not isinstance(row, Mapping):
        raise UnexpectedAnswer("a row of the listing is not an object")
    # Id and Type are read here by name, above the loop over CATALOG_FIELDS,
    # and Files below it. Id and Type are catalog fields, so the loop reads
    # them too; Files is not. Id and Files are also named in the request for
    # a page (client.NzgdApi.page: $orderby, $filter and $expand), in
    # client.NzgdApi.record_exists, and in the fake API of the tests
    # (tests/sync/fake_api.py: record, FakeNzgd._answer, FakeNzgd._page). If
    # NZGD renames Id or Files, change each of these places.
    record_id = row.get("Id")
    if not is_whole(record_id) or record_id < 1:
        raise UnexpectedAnswer(
            "a row of the listing has no Id that is a whole number above 0"
        )
    place = f"record {record_id} of the listing"
    record_type = row.get("Type")
    if not isinstance(record_type, str) or not record_type:
        raise UnexpectedAnswer(
            f"{place}: its Type is missing or is not a text of at least one character"
        )
    record_type = _storable(place, "Type", record_type)
    fields: dict[str, object] = {}
    for name in CATALOG_FIELDS:
        if name not in row:
            raise UnexpectedAnswer(f"{place}: it has no field {name}")
        if not _is_scalar(row[name]):
            raise UnexpectedAnswer(
                f"{place}: its field {name} is not a text, a finite number, a"
                " boolean or null"
            )
        value = row[name]
        fields[name] = (
            _storable(place, name, value) if isinstance(value, str) else value
        )
    entries = row.get("Files")
    if not isinstance(entries, list):
        raise UnexpectedAnswer(f"{place}: its Files is missing or is not a list")
    files = ()
    if record_type in types:
        files = tuple(
            _parse_file(f"{place}: entry {position} of its Files", entry)
            for position, entry in enumerate(entries)
        )
    return ListedRecord(record_id, record_type, fields, files)


def _parse_file(place: str, entry: object) -> ListedFile:
    """Read an entry of a record's files.

    Parameters
    ----------
    place : str
        Where the entry is, in the words of an error.
    entry : object
        The entry, as the API gives it.

    Returns
    -------
    ListedFile
        The file as listed. An entry ``Id`` that is missing, null or empty
        gives no entry id; another is kept as text. ``IsDeleted`` missing or
        null is false; ``OriginalFileName``, ``FileSize``, ``CreatedOn`` and
        ``LastModifiedOn`` missing are null. A text with a lone surrogate
        or a NUL is kept with U+FFFD in its place (see the module).

    Raises
    ------
    UnexpectedAnswer
        If the entry is not an object, has no ``FileId`` that is a text of
        at least one character or no ``FileName`` that is a text, or one of
        its other fields is of another kind than said above (a size must
        be a whole number of 0 or more); or if its ``FileId`` holds white
        space or a control character, which a plan's line cannot hold, or a
        lone surrogate, which the store cannot hold.
    """
    # The fields of a file entry that the sync reads. Two are required: a
    # run stops if FileId or FileName is missing. The other six may be
    # missing, so a run does NOT stop when NZGD renames one of them; the
    # field is then read as missing, for every file:
    # - LastModifiedOn or FileSize: each held file looks changed at the
    #   source, unless the store already has null for that field of it. The
    #   plan archives and fetches each file that looks changed; if they are
    #   more than max_archived_files (100 by default), that safeguard stops
    #   the run at its plan;
    # - IsDeleted: read as false, so a file that NZGD flags deleted looks
    #   kept;
    # - Id, OriginalFileName or CreatedOn: kept as null, with no warning.
    # The recipe docs/tasks/adapt-to-an-api-change.md says the same (step 3).
    if not isinstance(entry, Mapping):
        raise UnexpectedAnswer(f"{place} is not an object")
    file_id = entry.get("FileId")
    if not isinstance(file_id, str) or not file_id:
        raise UnexpectedAnswer(
            f"{place} has no FileId that is a text of at least one character"
        )
    if any(
        character.isspace() or unicodedata.category(character) == "Cc"
        for character in file_id
    ):
        raise UnexpectedAnswer(
            f"{place} has a FileId that holds white space or a control character"
        )
    if _LONE_SURROGATE.search(file_id) is not None:
        raise UnexpectedAnswer(
            f"{place} has a FileId that holds a lone surrogate, half of a"
            " character, which the store cannot hold"
        )
    name = entry.get("FileName")
    if not isinstance(name, str):
        raise UnexpectedAnswer(f"{place} has no FileName that is a text")
    name = _storable(place, "FileName", name)
    size = entry.get("FileSize")
    if size is not None and (not is_whole(size) or size < 0):
        raise UnexpectedAnswer(
            f"{place}: its FileSize is neither a whole number of 0 or more nor null"
        )
    is_deleted = entry.get("IsDeleted")
    if is_deleted is not None and not isinstance(is_deleted, bool):
        raise UnexpectedAnswer(f"{place}: its IsDeleted is neither a boolean nor null")
    entry_id = entry.get("Id")
    if entry_id is None or entry_id == "":
        entry_id = None
    else:
        entry_id = _storable(place, "Id", str(entry_id))
    return ListedFile(
        file_id=file_id,
        entry_id=entry_id,
        name=name,
        original_name=_text_or_null(place, entry, "OriginalFileName"),
        size=size,
        created_on=_text_or_null(place, entry, "CreatedOn"),
        last_modified_on=_text_or_null(place, entry, "LastModifiedOn"),
        is_deleted=bool(is_deleted),
    )


def _text_or_null(place: str, entry: Mapping[str, Any], name: str) -> str | None:
    """Read a field of a file entry that is a text, if it is there.

    Parameters
    ----------
    place : str
        Where the entry is, in the words of an error.
    entry : Mapping[str, Any]
        The entry.
    name : str
        The field.

    Returns
    -------
    str or None
        The text, a lone surrogate or a NUL replaced (see the module); None if the
        field is missing or null.

    Raises
    ------
    UnexpectedAnswer
        If the field holds something else.
    """
    value = entry.get(name)
    if value is not None and not isinstance(value, str):
        raise UnexpectedAnswer(f"{place}: its {name} is neither a text nor null")
    return None if value is None else _storable(place, name, value)


def _check_order(after_id: int, records: list[ListedRecord]) -> int:
    """Check that the ids of a page ascend, and give the last id of the page.

    Each id must be above the one before it, and the first above
    ``after_id``.

    Parameters
    ----------
    after_id : int
        The id the page was asked after.
    records : list[ListedRecord]
        The records of the page, in the order of the answer.

    Returns
    -------
    int
        The last id of the page; ``after_id`` if the page has no record.

    Raises
    ------
    UnexpectedAnswer
        If an id is not above the one before it (the first id: not above
        ``after_id``): the page is not in order.
    """
    last = after_id
    for listed in records:
        if listed.record_id <= last:
            raise UnexpectedAnswer(
                f"the page after record {after_id} is not in order: record"
                f" {listed.record_id} stands where an id above {last} must"
            )
        last = listed.record_id
    return last


def list_all(
    api: NzgdApi,
    store: Store,
    run_id: int,
    types: Collection[str],
    now: Callable[[], str],
) -> None:
    """List every record of the API, with its files, into a run's listing.

    The count before the listing is asked unless the run has one. The pages
    are asked from the last record the run's listing holds (from the first,
    for a run that has none), each added to the store whole or not at all,
    until a page is empty; then the count after is asked. An event records
    the end of the listing, and another a listing that goes on after a stop.
    Every :data:`PROGRESS_PAGES` pages a line of the log says how many
    records the run's listing holds, of how many counted.

    Parameters
    ----------
    api : NzgdApi
        The API.
    store : Store
        The sync's store.
    run_id : int
        The run whose listing it is.
    types : Collection[str]
        The types of record whose files are kept.
    now : Callable[[], str]
        The time, in UTC (``YYYY-MM-DDTHH:MM:SSZ``), for the events.

    Raises
    ------
    UnexpectedAnswer
        If a page is not as expected: a row as :func:`parse_record` refuses,
        or ids that do not ascend above the one the page was asked after.
        Nothing of that page is stored.
    SyncStop
        If the API stops the run (:class:`~geotech_extract.sync.client.Refused`,
        rate limits, failures).
    ListingInDoubt
        If the listing holds fewer records than both counts ("the listing is
        short"); the run is ended, and the next lists again.
    StoreError
        If the store refuses a write.
    """
    before, _ = store.counts(run_id)
    if before is None:
        before = api.count()
        store.set_counts(run_id, before=before)
    after_id = store.last_listed_id(run_id)
    if after_id:
        store.add_event(
            run_id,
            EVENT_RESUMED,
            f"the listing goes on after record {after_id}",
            now=now(),
        )
    _log.info("listing the records of NZGD after record %d", after_id)
    listed_so_far = store.listed_count(run_id)
    pages = 0
    while rows := api.page(after_id):
        records = [parse_record(row, types) for row in rows]
        last = _check_order(after_id, records)
        store.add_listed_page(run_id, records)
        after_id = last
        _log.debug("listed the records to %d", after_id)
        listed_so_far += len(records)
        pages += 1
        if pages % PROGRESS_PAGES == 0:
            _log.info(
                "listed so far: %d records of the %d counted", listed_so_far, before
            )
    after = api.count()
    store.set_counts(run_id, after=after)
    listed_count = store.listed_count(run_id)
    words = (
        f"{listed_count} records listed; the API counted {before} before the"
        f" listing and {after} after"
    )
    store.add_event(run_id, EVENT_LISTED, words, now=now())
    _log.info("%s", words)
    if listed_count < min(before, after):
        raise ListingInDoubt(
            f"the listing is short: {words}; this run is ended, and the next"
            " gex sync run lists the source again",
            note=f"the listing is short: {words}",
        )
