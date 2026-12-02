"""The check of a held file against its blob: the verdict, and what it leaves.

``judge`` is pure. ``check_held`` is tried on a real store and source folder
in ``tmp_path``, asking a made-up file store (``fake_blobs.FakeBlobs``) on a
made-up clock.
"""

import base64
import dataclasses
import hashlib
import os
from collections.abc import Generator
from pathlib import Path

import pytest

from geotech_extract.sync import check, model
from geotech_extract.sync.blobs import BlobHead, Blobs
from geotech_extract.sync.check import (
    DIFFERS,
    EVENT_COPY_MISSING,
    EVENT_DIFFERS,
    EVENT_NO_BLOB,
    EVENT_NO_LINK,
    EVENT_SAME,
    EVENT_UPLOAD,
    SAME,
    UPLOAD,
    check_held,
    judge,
)
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.links import SignedLink
from geotech_extract.sync.model import KnownFile
from geotech_extract.sync.store import Store
from tests.sync.fake_api import FakeTime, file_id
from tests.sync.fake_blobs import HOST, FakeBlobs, make_blobs
from tests.sync.prepared import add_known_file, add_known_record, begin_run

NOW = "2026-12-02T01:02:03Z"
RECORD = 3
FILE = file_id(1)
CONTENT = b"made-up bytes of a held file\n" * 10
"""Our copy: 290 bytes."""
SERVED = CONTENT + b"%%made-up stamp of the file store\n"
"""The blob of a PDF the file store wrote anew: another length."""


def md5_text(content: bytes) -> str:
    return base64.b64encode(
        hashlib.md5(content, usedforsecurity=False).digest()
    ).decode()


def held(
    name: str = "x.xls", *, size: int | None = len(CONTENT), listed_size: int | None = 0
) -> KnownFile:
    return KnownFile(
        file_id=FILE,
        record_id=RECORD,
        listed_name=name,
        listed_size=listed_size,
        last_modified_on=None,
        listed=True,
        stored_name=name,
        status=model.HELD,
        bytes=size,
        sha256=None,
        etag=None,
        origin=None,
        held_modified_at=None,
        checked_at=None,
        place=f"mirror/{RECORD}/{name}",
    )


def never_called() -> str:
    raise AssertionError("md5 was called")


# The verdict.


def test_a_data_file_of_the_blobs_length_and_md5_is_the_same() -> None:
    head = BlobHead(len(CONTENT), '"e"', md5_text(CONTENT))
    assert judge(held(), head, lambda: md5_text(CONTENT)) == SAME


def test_a_file_of_the_blobs_length_whose_blob_gives_no_md5_is_the_same() -> None:
    head = BlobHead(len(CONTENT), '"e"', None)
    assert judge(held("x.pdf"), head, never_called) == SAME
    assert judge(held("x.xls"), head, never_called) == SAME


def test_a_data_file_of_the_blobs_length_and_another_md5_differs() -> None:
    head = BlobHead(len(CONTENT), '"e"', md5_text(b"another"))
    assert judge(held(), head, lambda: md5_text(CONTENT)) == DIFFERS


def test_md5_is_not_called_when_the_lengths_differ() -> None:
    head = BlobHead(len(CONTENT) + 1, '"e"', md5_text(CONTENT))
    assert judge(held(), head, never_called) == DIFFERS
    head = BlobHead(len(SERVED), '"e"', None)
    pdf = held("x.pdf", listed_size=len(CONTENT))
    assert judge(pdf, head, never_called) == UPLOAD


def test_a_pdf_of_the_listed_size_and_another_length_than_its_blob_is_an_upload() -> (
    None
):
    head = BlobHead(len(SERVED), '"e"', None)
    assert judge(held("x.pdf", listed_size=len(CONTENT)), head, never_called) == UPLOAD


def test_a_name_ending_pdf_in_any_case_is_a_pdf() -> None:
    head = BlobHead(len(SERVED), '"e"', None)
    for name in ("x.PDF", "x.Pdf", "report.pDf"):
        pdf = held(name, listed_size=len(CONTENT))
        assert judge(pdf, head, never_called) == UPLOAD, name
    for name in ("x.pdf.xls", "xpdf", "x.pdfx", "x.pd"):
        other = held(name, listed_size=len(CONTENT))
        assert judge(other, head, never_called) == DIFFERS, name


def test_a_pdf_not_of_the_listed_size_differs() -> None:
    head = BlobHead(len(SERVED), '"e"', None)
    for listed_size in (len(SERVED), len(CONTENT) - 1, None):
        pdf = held("x.pdf", listed_size=listed_size)
        assert judge(pdf, head, never_called) == DIFFERS, listed_size


def test_a_pdf_whose_length_is_not_known_is_no_upload() -> None:
    head = BlobHead(len(SERVED), '"e"', None)
    assert judge(held("x.pdf", size=None, listed_size=None), head, never_called) == (
        DIFFERS
    )


def test_a_data_file_of_the_listed_size_and_another_length_differs() -> None:
    head = BlobHead(len(SERVED), '"e"', md5_text(SERVED))
    assert judge(held("x.xls", listed_size=len(CONTENT)), head, never_called) == (
        DIFFERS
    )


def test_a_pdf_whose_blob_gives_another_md5_at_its_length_differs() -> None:
    head = BlobHead(len(CONTENT), '"e"', md5_text(b"another"))
    pdf = held("x.pdf", listed_size=len(CONTENT))
    assert judge(pdf, head, lambda: md5_text(CONTENT)) == DIFFERS


def test_a_pdf_of_the_listed_size_and_of_its_blobs_length_is_the_same() -> None:
    head = BlobHead(len(CONTENT), '"e"', None)
    pdf = held("x.pdf", listed_size=len(CONTENT))
    assert judge(pdf, head, never_called) == SAME


# The check, against a made-up file store.


class Source:
    """A source's folder with a store, a run, a held file and a made-up file store."""

    def __init__(self, root: Path) -> None:
        self.layout = SourceLayout(root)
        self.layout.create()
        self.store = Store(self.layout.store)
        self.run_id = begin_run(self.store)
        self.time = FakeTime()
        self.files = FakeBlobs(self.time)
        self.blobs: Blobs = make_blobs(self.files, self.time)
        self.renewals = 0
        add_known_record(self.store, RECORD)

    def hold(
        self,
        name: str,
        content: bytes = CONTENT,
        *,
        listed_size: int | None = None,
        etag: str | None = None,
    ) -> KnownFile:
        """Know the file as held, never checked, with our copy in the mirror."""
        add_known_file(
            self.store,
            FILE,
            RECORD,
            listed_name=name,
            listed_size=len(content) if listed_size is None else listed_size,
        )
        self.store.connection_for_tests.execute(
            "UPDATE file SET bytes = ?, etag = ?", (len(content), etag)
        )
        path = self.layout.mirror / str(RECORD) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return self.row()

    def row(self) -> KnownFile:
        (row,) = list(self.store.known_files(RECORD))
        return row

    def link(self) -> SignedLink:
        return SignedLink(self.files.link(RECORD, FILE))

    def renew(self) -> SignedLink | None:
        self.renewals += 1
        return self.link()

    def check(
        self,
        known: KnownFile,
        link: SignedLink | None = None,
        *,
        replace_uploads: bool = False,
    ) -> str | None:
        return check_held(
            self.store,
            self.run_id,
            self.blobs,
            self.layout,
            known,
            link if link is not None else self.link(),
            self.renew,
            lambda: NOW,
            replace_uploads=replace_uploads,
        )

    def events(self) -> list[tuple[str, int | None, str | None, str]]:
        return [
            (kind, record_id, file_id, words)
            for _, kind, record_id, file_id, words in self.store.events(self.run_id)
        ]

    def heads(self) -> int:
        assert all(request.method == "HEAD" for request in self.files.requests)
        return len(self.files.requests)


@pytest.fixture
def source(tmp_path: Path) -> Generator[Source]:
    made = Source(tmp_path / "nzgd")
    yield made
    made.store.close()


def test_without_a_link_nothing_is_asked_and_the_row_stays(source: Source) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)

    verdict = check_held(
        source.store,
        source.run_id,
        source.blobs,
        source.layout,
        known,
        None,
        source.renew,
        lambda: NOW,
    )

    assert verdict is None
    assert source.heads() == 0
    assert source.row() == known
    assert source.events() == [
        (EVENT_NO_LINK, RECORD, FILE, "the API gave no link to its blob")
    ]


@pytest.mark.parametrize("kind", ["absent", "link", "folder"])
def test_a_copy_that_is_not_a_regular_file_at_its_place_is_missing(
    source: Source, kind: str
) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)
    path = source.layout.mirror / str(RECORD) / "x.xls"
    path.unlink()
    if kind == "link":
        target = source.layout.root / "elsewhere.xls"
        target.write_bytes(CONTENT)
        path.symlink_to(target)
    elif kind == "folder":
        path.mkdir()

    assert source.check(known) is None

    assert source.heads() == 0
    assert source.row() == known
    assert source.events() == [
        (
            EVENT_COPY_MISSING,
            RECORD,
            FILE,
            "our copy is not a regular file at its place",
        )
    ]


def test_a_copy_without_a_place_is_missing(source: Source) -> None:
    source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)
    for place in (None, "mirror/../x.xls"):
        source.store.connection_for_tests.execute("UPDATE file SET place = ?", (place,))

        assert source.check(source.row()) is None

    assert source.heads() == 0
    assert [kind for kind, *_ in source.events()] == [EVENT_COPY_MISSING] * 2
    assert source.row().checked_at is None


def test_a_copy_that_cannot_be_read_is_missing_and_marked_nothing(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)

    def unreadable(path: Path) -> str:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(check, "md5_of", unreadable)

    assert source.check(known) is None

    assert source.heads() == 1
    assert source.row() == known
    assert source.events() == [
        (EVENT_COPY_MISSING, RECORD, FILE, "our copy cannot be read: Permission denied")
    ]


def test_a_blob_not_had_is_an_event_and_the_row_stays(source: Source) -> None:
    known = source.hold("x.xls")

    assert source.check(known) is None

    assert source.heads() == 1
    assert source.row() == known
    assert source.events() == [
        (
            EVENT_NO_BLOB,
            RECORD,
            FILE,
            f"HEAD {HOST}: 404 (no such blob), record {RECORD}, file {FILE}",
        )
    ]


def test_a_copy_the_same_as_its_blob_is_noted_checked_with_its_etag(
    source: Source,
) -> None:
    known = source.hold("x.xls")
    blob = source.files.put(RECORD, FILE, CONTENT)

    assert source.check(known) == SAME

    assert source.heads() == 1
    row = source.row()
    assert (row.checked_at, row.etag, row.status) == (NOW, blob.etag, model.HELD)
    assert row == dataclasses.replace(known, checked_at=NOW, etag=blob.etag)
    assert source.events() == [
        (EVENT_SAME, RECORD, FILE, f"{len(CONTENT)} bytes, and its MD5")
    ]


def test_a_pdf_the_same_as_its_blob_is_noted_without_an_md5(source: Source) -> None:
    known = source.hold("x.pdf")
    blob = source.files.put(RECORD, FILE, CONTENT, md5=False)

    assert source.check(known) == SAME

    assert (source.row().checked_at, source.row().etag) == (NOW, blob.etag)
    assert source.events() == [(EVENT_SAME, RECORD, FILE, f"{len(CONTENT)} bytes")]


@pytest.mark.parametrize("md5", [True, False])
@pytest.mark.parametrize("name", ["x.xls", "x.pdf"])
def test_a_row_without_a_length_is_judged_by_the_length_of_our_copy(
    source: Source, name: str, md5: bool
) -> None:
    source.hold(name)
    blob = source.files.put(RECORD, FILE, CONTENT, md5=md5)
    source.store.connection_for_tests.execute("UPDATE file SET bytes = NULL")

    assert source.check(source.row()) == SAME

    assert (source.row().checked_at, source.row().etag) == (NOW, blob.etag)
    assert source.heads() == 1


@pytest.mark.parametrize("md5", [True, False])
@pytest.mark.parametrize("name", ["x.xls", "x.pdf"])
def test_a_copy_not_of_the_length_the_store_has_is_marked_without_a_request(
    source: Source, name: str, md5: bool
) -> None:
    # The row says 3000 bytes; the copy, changed in place, is 4000 bytes
    # equal to the blob.
    served = bytes(range(250)) * 16
    source.hold(name, served)
    source.store.connection_for_tests.execute(
        "UPDATE file SET bytes = 3000, sha256 = ?", ("5" * 64,)
    )
    known = source.row()
    source.files.put(RECORD, FILE, served, md5=md5)

    assert source.check(known) == DIFFERS

    assert source.files.requests == []
    assert source.row() == dataclasses.replace(known, status=model.TO_FETCH)
    assert source.row().checked_at is None
    assert source.events() == [
        (
            EVENT_DIFFERS,
            RECORD,
            FILE,
            (
                "our copy is not of the length the store has: ours 4000 bytes,"
                " the store's 3000 bytes"
            ),
        )
    ]


def test_an_upload_as_it_was_is_noted_checked_and_left(source: Source) -> None:
    known = source.hold("x.pdf", etag='"an earlier etag"')
    source.files.put(RECORD, FILE, SERVED, md5=False)

    assert source.check(known) == UPLOAD

    row = source.row()
    assert (row.checked_at, row.etag, row.status) == (
        NOW,
        '"an earlier etag"',
        model.HELD,
    )
    assert source.events() == [
        (
            EVENT_UPLOAD,
            RECORD,
            FILE,
            f"ours {len(CONTENT)} bytes, the listed size; its blob {len(SERVED)} bytes",
        )
    ]


def test_an_upload_as_it_was_told_to_be_replaced_is_marked_to_fetch(
    source: Source,
) -> None:
    known = source.hold("x.PDF")
    source.files.put(RECORD, FILE, SERVED, md5=False)

    assert source.check(known, replace_uploads=True) == UPLOAD

    row = source.row()
    assert row == dataclasses.replace(known, status=model.TO_FETCH)
    assert os.path.isfile(source.layout.mirror / str(RECORD) / "x.PDF")
    assert source.events() == [
        (
            EVENT_DIFFERS,
            RECORD,
            FILE,
            (
                f"an upload as it was, to be replaced: ours {len(CONTENT)} bytes,"
                f" its blob {len(SERVED)} bytes"
            ),
        )
    ]


def test_a_copy_of_another_length_is_marked_to_fetch_its_copy_kept(
    source: Source,
) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, SERVED)

    assert source.check(known) == DIFFERS

    row = source.row()
    assert row == dataclasses.replace(known, status=model.TO_FETCH)
    assert (source.layout.mirror / str(RECORD) / "x.xls").read_bytes() == CONTENT
    assert source.events() == [
        (
            EVENT_DIFFERS,
            RECORD,
            FILE,
            f"ours {len(CONTENT)} bytes, its blob {len(SERVED)} bytes",
        )
    ]


def test_a_copy_whose_md5_differs_is_marked_to_fetch(source: Source) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, bytes(reversed(CONTENT)))

    assert source.check(known) == DIFFERS

    assert source.row().status == model.TO_FETCH
    assert source.row().checked_at is None
    assert source.events() == [(EVENT_DIFFERS, RECORD, FILE, "the MD5 differs")]


def test_a_link_past_its_time_is_renewed_and_the_blob_asked_once_more(
    source: Source,
) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)
    link = source.link()
    source.time.now += 301

    assert source.check(known, link) == SAME

    assert source.renewals == 1
    assert [request.method for request in source.files.requests] == ["HEAD", "HEAD"]
    assert [kind for kind, *_ in source.events()] == [EVENT_SAME]


def test_what_stops_the_file_store_stops_the_check(source: Source) -> None:
    known = source.hold("x.xls")
    source.files.put(RECORD, FILE, CONTENT)
    for n in range(1, 11):
        source.files.fail(n)

    assert source.check(known) is None  # given up at its fifth failure
    with pytest.raises(SyncStop):  # the tenth in a row of the Blobs
        source.check(known)

    assert [kind for kind, *_ in source.events()] == [EVENT_NO_BLOB]
    assert source.row() == known
