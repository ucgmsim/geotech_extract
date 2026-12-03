import errno
import hashlib
import locale
import os
import stat
from pathlib import Path

import pytest

from geotech_extract import fileio
from geotech_extract.fileio import (
    atomic_path,
    flush_folder,
    lstat_or_none,
    move_new,
    remove_if_empty,
    sha256_file,
    writing_text,
)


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


@pytest.mark.parametrize("pointing_at", ["real.bin", "nowhere.bin"])
def test_move_new_moves_a_symbolic_link_as_the_link_it_is(
    tmp_path: Path, pointing_at: str
) -> None:
    real = tmp_path / "real.bin"
    real.write_bytes(b"data")
    source = tmp_path / "link"
    source.symlink_to(pointing_at)
    target = tmp_path / "moved"

    move_new(source, target)

    assert not os.path.lexists(source)
    assert target.is_symlink()
    assert os.readlink(target) == pointing_at
    # The file the link points at is untouched: no second name was given it.
    assert real.read_bytes() == b"data"
    assert real.stat().st_nlink == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == ["moved", "real.bin"]


def test_move_new_asks_not_to_follow_a_link_where_the_platform_can(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bool] = []
    real_link = os.link

    def link(source: Path, target: Path, *, follow_symlinks: bool = True) -> None:
        asked.append(follow_symlinks)
        real_link(source, target, follow_symlinks=follow_symlinks)

    supported = os.link in os.supports_follow_symlinks
    monkeypatch.setattr(fileio.os, "link", link)
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")

    move_new(source, tmp_path / "b.bin")

    assert asked == [not supported]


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


def folders_fail_to_flush(monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """Make the fsync of a folder fail with an error number; files still sync.

    Returns a list that records ``"file"`` or ``"folder"`` for each fsync.
    """
    synced: list[str] = []
    real_fsync = os.fsync

    def fsync_files_only(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            synced.append("folder")
            raise OSError(number, os.strerror(number))
        synced.append("file")
        real_fsync(descriptor)

    monkeypatch.setattr(fileio.os, "fsync", fsync_files_only)
    return synced


@pytest.mark.parametrize("number", [errno.EINVAL, errno.ENOTSUP])
def test_a_filesystem_that_cannot_flush_a_folder_stops_no_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    synced = folders_fail_to_flush(monkeypatch, number)
    replaced = tmp_path / "replaced.bin"
    replaced.write_bytes(b"old")
    with atomic_path(replaced) as tmp:
        tmp.write_bytes(b"new")
    assert replaced.read_bytes() == b"new"
    created = tmp_path / "created.bin"
    with atomic_path(created, overwrite=False) as tmp:
        tmp.write_bytes(b"made")
    assert created.read_bytes() == b"made"
    (tmp_path / "archive").mkdir()
    moved = tmp_path / "archive" / "moved.bin"
    move_new(created, moved)
    assert moved.read_bytes() == b"made"
    assert not created.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "archive",
        "replaced.bin",
    ]
    # Each write synced its file, and every folder flush was tried.
    assert synced == ["file", "folder", "file", "folder", "folder", "folder"]


def test_another_error_of_a_folder_flush_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders_fail_to_flush(monkeypatch, errno.EIO)
    with pytest.raises(OSError) as raised, atomic_path(tmp_path / "out.bin") as tmp:
        tmp.write_bytes(b"new")
    assert raised.value.errno == errno.EIO
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    with pytest.raises(OSError) as raised:
        move_new(source, tmp_path / "b.bin")
    assert raised.value.errno == errno.EIO
    with pytest.raises(OSError) as raised:
        flush_folder(tmp_path)
    assert raised.value.errno == errno.EIO


def test_a_folder_that_cannot_be_opened_is_not_passed_over(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        flush_folder(tmp_path / "missing")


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


def test_a_text_file_is_written_whole_with_its_line_ends_as_written(
    tmp_path: Path,
) -> None:
    path = tmp_path / "report.csv"
    path.write_text("old")
    with writing_text(path) as stream:
        stream.write("a,b\r\nü,2\n")
        # The name keeps what was there until the block ends.
        assert path.read_text() == "old"
    assert path.read_bytes() == "a,b\r\nü,2\n".encode()
    assert list(tmp_path.iterdir()) == [path]


def test_a_text_file_whose_block_fails_leaves_what_was_there(tmp_path: Path) -> None:
    path = tmp_path / "report.csv"
    path.write_text("old")
    with pytest.raises(RuntimeError, match="stop"), writing_text(path) as stream:
        stream.write("new")
        raise RuntimeError("stop")
    assert path.read_text() == "old"
    assert list(tmp_path.iterdir()) == [path]


def test_a_text_file_is_written_in_utf_8_whatever_the_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(locale, "getpreferredencoding", lambda *_: "latin-1")
    monkeypatch.setattr(locale, "getencoding", lambda: "latin-1")
    path = tmp_path / "report.csv"
    with writing_text(path) as stream:
        stream.write("ü")
    assert path.read_bytes() == b"\xc3\xbc"


def test_the_own_state_of_a_name_does_not_follow_a_link(tmp_path: Path) -> None:
    target = tmp_path / "file"
    target.write_text("x")
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "nowhere")

    state = lstat_or_none(link)
    assert state is not None
    assert stat.S_ISLNK(state.st_mode)
    file_state = lstat_or_none(target)
    assert file_state is not None
    assert stat.S_ISREG(file_state.st_mode)


def test_a_name_that_is_not_there_has_no_state(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    assert lstat_or_none(tmp_path / "nowhere") is None
    # A name under a file.
    assert lstat_or_none(tmp_path / "file" / "inside") is None


def test_a_name_whose_state_cannot_be_read_is_not_taken_for_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_path: object) -> os.stat_result:
        raise PermissionError(errno.EACCES, "refused")

    monkeypatch.setattr(fileio.os, "lstat", refuse)
    with pytest.raises(PermissionError):
        lstat_or_none(tmp_path)


def test_an_empty_folder_is_removed(tmp_path: Path) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()
    assert remove_if_empty(folder) is True
    assert not folder.exists()


def test_a_folder_that_holds_anything_is_left(tmp_path: Path) -> None:
    folder = tmp_path / "full"
    folder.mkdir()
    (folder / "inner").mkdir()
    assert remove_if_empty(folder) is False
    assert (folder / "inner").is_dir()


def test_a_folder_that_is_not_there_or_no_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    with pytest.raises(FileNotFoundError):
        remove_if_empty(tmp_path / "nowhere")
    with pytest.raises(NotADirectoryError):
        remove_if_empty(tmp_path / "file")


def test_a_folder_that_gains_an_entry_after_the_look_is_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "racing"
    folder.mkdir()
    real_rmdir = os.rmdir

    def an_entry_comes_first(path: Path) -> None:
        (Path(path) / "late").write_text("x")
        real_rmdir(path)

    monkeypatch.setattr(fileio.os, "rmdir", an_entry_comes_first)
    with pytest.raises(OSError, match="not empty"):
        remove_if_empty(folder)
    assert (folder / "late").exists()
