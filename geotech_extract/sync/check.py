"""A held file checked against its blob: the same, an upload as it was, or one that differs.

Our copy of a file is checked against the blob the file store serves for it
by the blob's ``HEAD`` alone: its length and, for most data files but not
for PDFs, its MD5. :func:`judge` gives the verdict, :func:`check_held` asks
and notes it. Both phase ``FETCH`` of a run (``sync/fetch.py``: each held
file never checked of a record whose links it asked for) and ``gex sync
verify`` check a file so.

Where it sits in a run: phase ``FETCH`` (``sync/fetch.py``) and
``gex sync verify`` (``sync/verify.py``) call :func:`check_held`; the
reports count its events. It asks the file store with ``Blobs.head``
(``sync/blobs.py``), and marks a file that differs with
``Store.mark_to_fetch``.

When you would change it: when the verdict must change, such as the rule
of an upload as it was (section 5 of ``docs/how-the-sync-works.md`` says
why such a copy is kept).

Be careful: a file that differs is only marked to fetch, and nothing is
fetched here: the next run plans its archive and its fetch. The kinds of
its events are stored, and the reports count them by kind: never rename one
(section 8 of ``docs/how-the-sync-works.md``). The tests are in
``tests/sync/test_check.py``.

The details follow.

**The verdict** (:func:`judge`): :data:`SAME` if the blob's length is our
copy's and it gives no MD5, or gives ours; else :data:`UPLOAD` if our copy
is a PDF (its stored name ends ``.pdf``, in any case) of exactly the size
NZGD lists and the blob is of another length: NZGD wrote its PDFs anew in
November 2024, and such a copy is the report as it was uploaded; else
:data:`DIFFERS`. Our copy's length is the ``bytes`` of its
row; where the row has none, its length at its place when it is checked.

**What is noted** (:func:`check_held`), by event of the run, with the file's
record and id: no link (:data:`EVENT_NO_LINK`), our copy not a regular file
at its place or not readable (:data:`EVENT_COPY_MISSING`), or the blob not
had (:data:`EVENT_NO_BLOB`, with the words of the
:class:`~geotech_extract.sync.blobs.BlobError`): no verdict, and the row
stays as it is, never checked. A copy whose length at its place is not the
``bytes`` its row has is not the copy the store knows: it is marked to fetch,
with :data:`EVENT_DIFFERS`, and its blob is not asked for (no verdict could
make the row true again: its ``bytes`` and ``sha256`` are another copy's).
:data:`SAME`: the row's ``checked_at`` and
``etag`` (the blob's), and :data:`EVENT_SAME`. :data:`UPLOAD`: its
``checked_at`` alone (its ``etag`` stays: no blob is the same), and
:data:`EVENT_UPLOAD`; or, told to replace uploads, as one that differs.
:data:`DIFFERS`: the row marked to fetch (``Store.mark_to_fetch``; its copy
stays at its place, and the next run plans its archive and its fetch), and
:data:`EVENT_DIFFERS`. Nothing is fetched here. The words of an event hold
lengths and words, never a link, nor a place in the source's folder.
"""

import dataclasses
import logging
import os
import stat
from collections.abc import Callable
from pathlib import Path

from geotech_extract.sync import events, folder
from geotech_extract.sync.blobs import BlobError, BlobHead, Blobs, Renew, md5_of
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.links import SignedLink
from geotech_extract.sync.model import KnownFile
from geotech_extract.sync.store import Store

_log = logging.getLogger(__name__)

SAME = "the same"
"""The verdict on a copy of its blob's length and, where the blob gives one, MD5."""
UPLOAD = "upload as it was"
"""The verdict on a PDF of the listed size and another length than its blob.

Section 5 of ``docs/how-the-sync-works.md`` says why such a copy is kept."""
DIFFERS = "differs"
"""The verdict on any other copy: it is not the file the source serves."""

EVENT_SAME = "the same as its blob"
"""The kind of the event of a copy found the same as its blob: counted, not listed."""
EVENT_UPLOAD = "upload as it was"
"""The kind of the event of an upload as it was, passed by."""
EVENT_DIFFERS = "differs from its blob"
"""The kind of the event of a copy marked to fetch."""
EVENT_NO_BLOB = "blob not had"
"""The kind of the event of a blob the file store did not give."""
EVENT_NO_LINK = "no link"
"""The kind of the event of a held file the API gave no link for."""
EVENT_COPY_MISSING = "held file missing"
"""The kind of the event of a held file whose copy is not a regular file at its place."""

_PDF = ".pdf"
"""The end of the name of a PDF, in small letters."""


def judge(known: KnownFile, head: BlobHead, md5: Callable[[], str]) -> str:
    """Judge our copy of a file against its blob.

    Parameters
    ----------
    known : KnownFile
        The file, ``bytes`` the length of our copy.
    head : BlobHead
        What the file store says of its blob.
    md5 : Callable[[], str]
        Gives the MD5 of our copy, as ``Content-MD5`` writes it; called only
        when the lengths are the same and the blob gives an MD5.

    Returns
    -------
    str
        :data:`SAME` if the blob's length is our copy's and the blob gives
        no MD5, or the one ``md5`` gives; else :data:`UPLOAD` if the stored
        name ends ``.pdf`` (in any case), our copy is of the listed size,
        and the blob of another length; else :data:`DIFFERS`.
    """
    if head.length == known.bytes and (head.md5 is None or md5() == head.md5):
        return SAME
    if (
        (known.stored_name or "").casefold().endswith(_PDF)
        and known.bytes is not None
        and known.bytes == known.listed_size
        and head.length != known.bytes
    ):
        return UPLOAD
    return DIFFERS


def _copy(layout: SourceLayout, known: KnownFile) -> tuple[Path, int] | None:
    """Find our copy of a held file: a regular file at its place.

    Parameters
    ----------
    layout : SourceLayout
        The source's folders.
    known : KnownFile
        The file.

    Returns
    -------
    tuple[Path, int] or None
        Its path and length; None if it has no place, its place is not one
        of the source's folder, or what is there (a symbolic link not
        followed) is not a regular file, or cannot be read.
    """
    if known.place is None:
        return None
    try:
        path = folder.resolve(layout.root, known.place)
        state = os.lstat(path)
    except (SyncStop, OSError):
        return None
    if not stat.S_ISREG(state.st_mode):
        return None
    return path, state.st_size


def check_held(
    store: Store,
    run_id: int,
    blobs: Blobs,
    layout: SourceLayout,
    known: KnownFile,
    link: SignedLink | None,
    renew: Renew,
    now: Callable[[], str],
    *,
    replace_uploads: bool = False,
) -> str | None:
    """Check a held file against its blob, and note what was found.

    The blob is asked for once at most (``Blobs.head``), with ``renew`` for
    a new link if the file store refuses it; not for a copy whose length is
    not the one its row has. What is noted is the module's.

    Parameters
    ----------
    store : Store
        The sync's store.
    run_id : int
        The run whose events note the check.
    blobs : Blobs
        The file store.
    layout : SourceLayout
        The source's folders.
    known : KnownFile
        The file, ``HELD``.
    link : SignedLink or None
        The link to its blob; None if the API gave none.
    renew : Renew
        Gives a new link to its blob.
    now : Callable[[], str]
        Gives the time, in UTC.
    replace_uploads : bool
        Whether an upload as it was is marked to fetch, as a file that
        differs is.

    Returns
    -------
    str or None
        The verdict (:data:`SAME`, :data:`UPLOAD` or :data:`DIFFERS`; a copy
        not of its row's length :data:`DIFFERS`); None if there is none: no
        link, no copy, or no blob.

    Raises
    ------
    SyncStop
        If the file store stops the run (``Blobs.head``).
    StoreError
        If the store cannot be written, or does not know the file.
    """
    record_id, file_id = known.record_id, known.file_id

    def note(kind: str, words: str) -> None:
        """Note an event about the file.

        Parameters
        ----------
        kind : str
            Its kind.
        words : str
            What was found.
        """
        events.note_event(
            _log,
            store,
            run_id,
            kind,
            words,
            now,
            record_id=record_id,
            file_id=file_id,
            quiet=kind == EVENT_SAME,
        )

    if link is None:
        note(EVENT_NO_LINK, "the API gave no link to its blob")
        return None
    copy = _copy(layout, known)
    if copy is None:
        note(EVENT_COPY_MISSING, "our copy is not a regular file at its place")
        return None
    path, ours = copy
    if known.bytes is not None and known.bytes != ours:
        store.mark_to_fetch(record_id, file_id)
        note(
            EVENT_DIFFERS,
            "our copy is not of the length the store has: ours"
            f" {ours} bytes, the store's {known.bytes} bytes",
        )
        return DIFFERS
    try:
        head = blobs.head(link, events.about(record_id, file_id), renew)
    except BlobError as error:
        note(EVENT_NO_BLOB, str(error))
        return None
    try:
        verdict = judge(
            dataclasses.replace(known, bytes=ours), head, lambda: md5_of(path)
        )
    except OSError as error:
        note(EVENT_COPY_MISSING, f"our copy cannot be read: {error.strerror}")
        return None
    theirs = head.length
    if verdict == SAME:
        store.note_check(record_id, file_id, at=now(), etag=head.etag)
        note(EVENT_SAME, f"{ours} bytes" + (", and its MD5" if head.md5 else ""))
    elif verdict == UPLOAD and not replace_uploads:
        store.note_check(record_id, file_id, at=now(), etag=None)
        note(
            EVENT_UPLOAD,
            f"ours {ours} bytes, the listed size; its blob {theirs} bytes",
        )
    else:
        store.mark_to_fetch(record_id, file_id)
        lengths = f"ours {ours} bytes, its blob {theirs} bytes"
        if verdict == UPLOAD:
            note(EVENT_DIFFERS, f"an upload as it was, to be replaced: {lengths}")
        elif ours == theirs:
            note(EVENT_DIFFERS, "the MD5 differs")
        else:
            note(EVENT_DIFFERS, lengths)
    return verdict
