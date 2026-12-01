import hashlib
import os
import stat
from pathlib import Path

import pytest

from geotech_extract import fileio
from geotech_extract.fileio import atomic_path, flush_folder, move_new, sha256_file


def record_flushes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, set[str]]]:
    """Record each folder flushed, with the names it held at that moment."""
    flushed: list[tuple[Path, set[str]]] = []
    real_flush_folder = fileio.flush_folder

    def flush_and_record(folder: Path) -> None:
        flushed.append((folder, {path.name for path in folder.iterdir()}))
        real_flush_folder(folder)

    monkeypatch.setattr(fileio, "flush_folder", flush_and_record)
    return flushed


def test_atomic_path_replaces_destination_on_success(tmp_path: Path) -> None:
    dest = tmp_path / "out.bin"
    dest.write_bytes(b"old")
    with atomic_path(dest) as tmp:
        assert tmp.parent == dest.parent
        assert tmp.name.endswith(".part")
        tmp.write_bytes(b"new")
        assert dest.read_bytes() == b"old"
    assert dest.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [dest]


def test_atomic_path_keeps_destination_and_cleans_up_on_error(tmp_path: Path) -> None:
    dest = tmp_path / "out.bin"
    dest.write_bytes(b"old")
    with pytest.raises(RuntimeError, match="boom"), atomic_path(dest) as tmp:
        tmp.write_bytes(b"partial")
        raise RuntimeError("boom")
    assert dest.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [dest]


def test_atomic_path_requires_the_temporary_file_to_be_written(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError), atomic_path(tmp_path / "out.bin"):
        pass
    assert list(tmp_path.iterdir()) == []


def test_atomic_path_flushes_the_folder_after_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flushed = record_flushes(monkeypatch)
    dest = tmp_path / "out.bin"
    dest.write_bytes(b"old")
    with atomic_path(dest) as tmp:
        tmp.write_bytes(b"new")
    assert flushed == [(tmp_path, {"out.bin"})]
    assert dest.read_bytes() == b"new"


def test_atomic_path_writes_a_new_file_when_told_not_to_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flushed = record_flushes(monkeypatch)
    dest = tmp_path / "out.bin"
    with atomic_path(dest, overwrite=False) as tmp:
        assert tmp.parent == dest.parent
        assert tmp.name.endswith(".part")
        tmp.write_bytes(b"new")
        assert not dest.exists()
    assert dest.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [dest]
    assert flushed == [(tmp_path, {"out.bin"})]


def test_atomic_path_refuses_to_replace_when_told(tmp_path: Path) -> None:
    dest = tmp_path / "out.bin"
    dest.write_bytes(b"old")
    with pytest.raises(FileExistsError), atomic_path(dest, overwrite=False) as tmp:
        tmp.write_bytes(b"new")
    assert dest.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [dest]


def test_atomic_path_refuses_a_file_that_appeared_meanwhile(tmp_path: Path) -> None:
    dest = tmp_path / "out.bin"
    with pytest.raises(FileExistsError), atomic_path(dest, overwrite=False) as tmp:
        tmp.write_bytes(b"new")
        dest.write_bytes(b"theirs")
    assert dest.read_bytes() == b"theirs"
    assert list(tmp_path.iterdir()) == [dest]


def test_move_new_moves(tmp_path: Path) -> None:
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    target = tmp_path / "b.bin"
    move_new(source, target)
    assert not source.exists()
    assert target.read_bytes() == b"data"
    assert list(tmp_path.iterdir()) == [target]


def test_move_new_refuses_an_existing_target(tmp_path: Path) -> None:
    source = tmp_path / "a.bin"
    source.write_bytes(b"new")
    target = tmp_path / "b.bin"
    target.write_bytes(b"old")
    with pytest.raises(FileExistsError):
        move_new(source, target)
    assert source.read_bytes() == b"new"
    assert target.read_bytes() == b"old"
    assert sorted(tmp_path.iterdir()) == [source, target]


def test_move_new_across_folders(tmp_path: Path) -> None:
    source = tmp_path / "mirror" / "a.bin"
    source.parent.mkdir()
    source.write_bytes(b"data")
    target = tmp_path / "archive" / "a.bin"
    target.parent.mkdir()
    move_new(source, target)
    assert list(source.parent.iterdir()) == []
    assert target.read_bytes() == b"data"


def test_move_new_flushes_the_target_folder_then_the_source_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flushed = record_flushes(monkeypatch)
    source = tmp_path / "mirror" / "a.bin"
    source.parent.mkdir()
    source.write_bytes(b"data")
    target = tmp_path / "archive" / "b.bin"
    target.parent.mkdir()
    move_new(source, target)
    # The new name is on disk before the old one is removed, so a crash at
    # any moment leaves the file under at least one name.
    assert flushed == [(target.parent, {"b.bin"}), (source.parent, set())]


def test_move_new_makes_no_folder(tmp_path: Path) -> None:
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    target = tmp_path / "missing" / "a.bin"
    with pytest.raises(FileNotFoundError):
        move_new(source, target)
    assert source.read_bytes() == b"data"
    assert list(tmp_path.iterdir()) == [source]


def test_flush_folder_syncs_the_folder_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[os.stat_result] = []
    real_fsync = os.fsync

    def fsync_and_record(descriptor: int) -> None:
        synced.append(os.fstat(descriptor))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fsync_and_record)
    flush_folder(tmp_path)
    assert len(synced) == 1
    assert stat.S_ISDIR(synced[0].st_mode)
    assert synced[0].st_ino == tmp_path.stat().st_ino


def test_sha256_file_known_value(tmp_path: Path) -> None:
    path = tmp_path / "abc.txt"
    path.write_bytes(b"abc")
    assert sha256_file(path) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_sha256_file_larger_than_one_chunk(tmp_path: Path) -> None:
    data = bytes(range(256)) * 12_000  # about 3 MB
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()
