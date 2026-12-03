import hashlib
import os
from pathlib import Path

import pytest

from geotech_extract.sync.part import Part
from geotech_extract.sync.transport import READ_BYTES
from tests.sync.fake_api import FakeResponse
from tests.sync.fake_blobs import md5_text


class Noting(FakeResponse):
    """An answer that notes the size of every read of its body."""

    def __init__(self, body: bytes) -> None:
        super().__init__(200, {}, body)
        self.sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.sizes.append(size)
        return super().read(size)


def test_nothing_is_made_before_the_part_begins(tmp_path: Path) -> None:
    path = tmp_path / "made-up.pdf.part"
    part = Part(path)

    part.close()

    assert not path.exists()
    assert part.rest() == {}


@pytest.mark.parametrize("kind", ["symbolic", "hard"])
def test_a_part_is_made_new_and_a_link_at_its_name_is_never_written_through(
    tmp_path: Path, kind: str
) -> None:
    held = tmp_path / "held.pdf"
    held.write_bytes(b"held, not to be touched")
    path = tmp_path / "made-up.pdf.part"
    if kind == "symbolic":
        path.symlink_to(held)
    else:
        path.hardlink_to(held)
    part = Part(path)

    part.begin(4, '"0x1"', None)
    assert part.take(FakeResponse(200, {}, b"blob"))
    part.finish()

    assert held.read_bytes() == b"held, not to be touched"
    assert not path.is_symlink()
    assert path.read_bytes() == b"blob"


def test_beginning_again_cuts_the_part_to_nothing(tmp_path: Path) -> None:
    path = tmp_path / "made-up.pdf.part"
    part = Part(path)

    part.begin(6, '"0x1"', None)
    assert not part.take(FakeResponse(200, {}, b"abc"))
    assert part.rest() == {"Range": "bytes=3-", "If-Match": '"0x1"'}
    assert part.content_range() == "bytes 3-5/6"
    part.begin(2, '"0x2"', md5_text(b"xy"))
    assert part.take(FakeResponse(200, {}, b"xy"))
    assert not part.md5_differs()
    part.finish()

    assert path.read_bytes() == b"xy"
    assert part.sha256() == hashlib.sha256(b"xy").hexdigest()
    assert part.have == 2


def test_a_body_is_taken_a_megabyte_at_a_time_up_to_the_blobs_length(
    tmp_path: Path,
) -> None:
    content = os.urandom(2 * READ_BYTES + 5)
    answer = Noting(content + b"more than the blob")
    part = Part(tmp_path / "made-up.pdf.part")

    part.begin(len(content), '"0x1"', md5_text(content))
    assert part.take(answer)
    part.finish()

    assert answer.sizes == [READ_BYTES, READ_BYTES, 5]
    assert (tmp_path / "made-up.pdf.part").read_bytes() == content
    assert not part.md5_differs()


def test_an_md5_that_differs_is_told_and_none_given_is_not(tmp_path: Path) -> None:
    part = Part(tmp_path / "made-up.pdf.part")

    part.begin(3, '"0x1"', md5_text(b"xyz"))
    part.take(FakeResponse(200, {}, b"abc"))
    assert part.md5_differs()
    part.begin(3, '"0x1"', None)
    part.take(FakeResponse(200, {}, b"abc"))
    assert not part.md5_differs()
    part.close()


def test_a_whole_part_is_flushed_before_it_is_synced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "made-up.pdf.part"
    synced: list[int] = []
    real = os.fsync

    def fsync(descriptor: int) -> None:
        synced.append(os.fstat(descriptor).st_size)
        real(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    part = Part(path)

    part.begin(5, '"0x1"', None)
    part.take(FakeResponse(200, {}, b"small"))
    part.finish()
    part.close()

    assert synced == [5]
    assert path.read_bytes() == b"small"
