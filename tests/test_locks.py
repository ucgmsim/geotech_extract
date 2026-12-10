import fcntl
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from geotech_extract.locks import LockHeldError, held_alone, hold

TIME = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"


def refusal(lock: Path, *, shared: bool) -> str:
    """Try the lock and return the words of its refusal."""
    with (
        pytest.raises(LockHeldError) as refused,
        hold(lock, shared=shared, holder="the refused one"),
    ):
        pytest.fail("the lock was taken")
    return str(refused.value)


def ended_process_id() -> int:
    """The process id of a process that has run and ended."""
    done = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        text=True,
        check=True,
    )
    return int(done.stdout)


def notes(lock: Path) -> list[Path]:
    """The holders' notes beside a lock."""
    folder = lock.with_name(f"{lock.name}.holders")
    return sorted(folder.glob("*.json")) if folder.exists() else []


def test_a_second_exclusive_hold_is_refused(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="gex sync run /made/up/workspace"):
        message = refusal(lock, shared=False)
    assert str(lock) in message
    assert "gex sync run /made/up/workspace" in message
    assert f"process {os.getpid()}" in message
    assert re.search(TIME, message)
    assert "the refused one" not in message


def test_shared_holds_are_held_together(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with (
        hold(lock, shared=True, holder="first reader"),
        hold(lock, shared=True, holder="second reader"),
    ):
        assert len(notes(lock)) == 2


def test_an_exclusive_hold_is_refused_while_shared_ones_are_held(
    tmp_path: Path,
) -> None:
    lock = tmp_path / "lock"
    with (
        hold(lock, shared=True, holder="first reader"),
        hold(lock, shared=True, holder="second reader"),
    ):
        message = refusal(lock, shared=False)
    assert str(lock) in message
    assert "first reader" in message
    assert "second reader" in message


def test_a_shared_hold_is_refused_while_an_exclusive_one_is_held(
    tmp_path: Path,
) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="the writer"):
        message = refusal(lock, shared=True)
    assert str(lock) in message
    assert "the writer" in message


def test_the_lock_can_be_taken_after_the_block(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="first"):
        assert len(notes(lock)) == 1
    assert notes(lock) == []
    with hold(lock, shared=False, holder="second"):
        pass


def test_the_lock_can_be_taken_after_a_block_that_raised(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with (
        pytest.raises(RuntimeError, match="boom"),
        hold(lock, shared=False, holder="first"),
    ):
        raise RuntimeError("boom")
    assert notes(lock) == []
    with hold(lock, shared=False, holder="second"):
        pass


def test_a_note_left_by_a_dead_process_is_not_named(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    folder.mkdir()
    gone = ended_process_id()
    ghost = folder / f"{gone}-0badc0de.json"
    ghost.write_text(
        json.dumps(
            {"holder": "ghost words", "pid": gone, "since": "2026-01-01T00:00:00Z"}
        )
    )
    with hold(lock, shared=True, holder="a living reader"):
        message = refusal(lock, shared=False)
    assert "a living reader" in message
    assert "ghost words" not in message
    assert str(gone) not in message
    assert not ghost.exists()


def test_a_note_that_cannot_be_read_is_passed_over(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    folder.mkdir()
    (folder / "1-0badc0de.json").write_text("{not json")
    (folder / "2-0badc0de.json").write_text(json.dumps(["a list"]))
    for number, pid in enumerate((0, -1, True, 2**40, "7")):
        (folder / f"{number + 3}-0badc0de.json").write_text(
            json.dumps({"holder": f"odd words {pid}", "pid": pid, "since": "x"})
        )
    with hold(lock, shared=False, holder="the writer"):
        message = refusal(lock, shared=False)
    assert "the writer" in message
    assert "odd words" not in message
    # What cannot be read is not taken for a note of an ended process.
    assert len(notes(lock)) == 7


def test_a_note_of_another_users_process_is_named(tmp_path: Path) -> None:
    # Process 1 is always alive and, unless the tests run as root, belongs to
    # another user: asking after it is refused, which still says it is alive.
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    folder.mkdir()
    (folder / "1-0badc0de.json").write_text(
        json.dumps(
            {"holder": "another user", "pid": 1, "since": "2026-01-01T00:00:00Z"}
        )
    )
    with hold(lock, shared=True, holder="a reader"):
        message = refusal(lock, shared=False)
    assert "another user (process 1, since 2026-01-01T00:00:00Z)" in message
    assert "a reader" in message
    # Holders are named in the order they took the lock.
    assert message.index("another user") < message.index("a reader")


needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="a folder's permissions do not bind root"
)


@needs_permissions
def test_a_refusal_is_not_stopped_by_a_note_it_cannot_remove(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    gone = ended_process_id()
    ghost = folder / f"{gone}-0badc0de.json"
    with hold(lock, shared=True, holder="a living reader"):
        ghost.write_text(
            json.dumps({"holder": "ghost words", "pid": gone, "since": "x"})
        )
        folder.chmod(0o555)
        try:
            message = refusal(lock, shared=False)
        finally:
            folder.chmod(0o755)
    assert "a living reader" in message
    assert "ghost words" not in message
    assert ghost.exists()


@needs_permissions
def test_a_note_that_cannot_be_removed_hides_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    try:
        with (
            pytest.raises(RuntimeError, match="boom"),
            hold(lock, shared=False, holder="first"),
        ):
            folder.chmod(0o555)
            raise RuntimeError("boom")
    finally:
        folder.chmod(0o755)
    assert "could not remove the note" in caplog.text
    with hold(lock, shared=False, holder="second"):
        pass


def test_a_holder_that_left_no_note_is_still_reported(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        message = refusal(lock, shared=True)
    finally:
        os.close(descriptor)
    assert str(lock) in message
    assert "no note" in message


def test_the_folder_of_the_lock_must_exist(tmp_path: Path) -> None:
    lock = tmp_path / "missing" / "lock"
    with pytest.raises(FileNotFoundError), hold(lock, shared=True, holder="reader"):
        pytest.fail("the lock was taken")
    assert not lock.parent.exists()


CHILD = """
import sys
from pathlib import Path

from geotech_extract.locks import LockHeldError, held_alone, hold

try:
    with hold(Path(sys.argv[1]), shared=True, holder="the child"):
        pass
except LockHeldError as error:
    sys.stderr.write(str(error))
    sys.exit(3)
"""


def test_a_child_process_is_refused(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="the test itself"):
        done = subprocess.run(
            [sys.executable, "-c", CHILD, str(lock)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    assert done.returncode == 3, done.stderr
    assert str(lock) in done.stderr
    assert "the test itself" in done.stderr
    assert f"process {os.getpid()}" in done.stderr


ENDING_CHILD = """
import os
import sys
from pathlib import Path

from geotech_extract.locks import hold

with hold(Path(sys.argv[1]), shared=False, holder="the child that ended"):
    os._exit(0)
"""


def test_the_lock_is_released_when_its_process_ends(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    subprocess.run(
        [sys.executable, "-c", ENDING_CHILD, str(lock)], check=True, timeout=60
    )
    # The child ended inside its block, so its note was left behind.
    assert len(notes(lock)) == 1
    with hold(lock, shared=False, holder="after the child"):
        message = refusal(lock, shared=True)
    assert "after the child" in message
    assert "the child that ended" not in message
    assert notes(lock) == []


# The read-only probe of gex sync status: held_alone.


def tree(folder: Path) -> dict[str, bytes | None]:
    """Every name under a folder, with the bytes of each file (None for a folder)."""
    found: dict[str, bytes | None] = {}
    for each in sorted(folder.rglob("*")):
        name = each.relative_to(folder).as_posix()
        found[name] = None if each.is_dir() else each.read_bytes()
    return found


def test_held_alone_is_none_without_a_lock_file_and_makes_none(tmp_path: Path) -> None:
    assert held_alone(tmp_path / "lock") is None
    assert tree(tmp_path) == {}


def test_held_alone_is_none_while_the_lock_is_free_or_held_shared(
    tmp_path: Path,
) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="before"):
        pass
    before = tree(tmp_path)

    assert held_alone(lock) is None
    with hold(lock, shared=True, holder="gex extract /made/up/workspace"):
        during = tree(tmp_path)
        assert held_alone(lock) is None
        assert tree(tmp_path) == during

    assert tree(tmp_path) == before
    # The probe released the lock: it can be held alone at once.
    with hold(lock, shared=False, holder="after"):
        pass


def test_held_alone_names_the_holder_of_a_lock_held_alone(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with hold(lock, shared=False, holder="gex sync run /made/up/workspace"):
        before = tree(tmp_path)
        found = held_alone(lock)
        assert tree(tmp_path) == before

    assert found is not None
    (words,) = found
    assert words.startswith(
        f"gex sync run /made/up/workspace (process {os.getpid()}, since "
    )
    assert re.search(TIME, words)


def test_held_alone_by_a_holder_that_left_no_note_is_an_empty_list(
    tmp_path: Path,
) -> None:
    lock = tmp_path / "lock"
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert held_alone(lock) == []
    finally:
        os.close(descriptor)


def test_held_alone_passes_over_the_note_of_an_ended_process_and_keeps_it(
    tmp_path: Path,
) -> None:
    lock = tmp_path / "lock"
    folder = tmp_path / "lock.holders"
    folder.mkdir()
    gone = ended_process_id()
    ghost = folder / f"{gone}-0badc0de.json"
    ghost.write_text(json.dumps({"holder": "ghost words", "pid": gone, "since": "x"}))
    (folder / "1-0badc0de.json").write_text("{not json")

    with hold(lock, shared=False, holder="the writer"):
        found = held_alone(lock)

    assert found is not None
    assert [words.split(" (")[0] for words in found] == ["the writer"]
    # A probe writes nothing: it does not tidy the notes as a refusal does.
    assert ghost.exists()
    assert len(notes(lock)) == 2


def test_held_alone_does_not_follow_a_symbolic_link(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").write_text("")
    (tmp_path / "lock").symlink_to(tmp_path / "elsewhere")

    with pytest.raises(OSError, match="symbolic links"):
        held_alone(tmp_path / "lock")


@needs_permissions
def test_held_alone_reads_a_lock_its_caller_cannot_write(tmp_path: Path) -> None:
    folder = tmp_path / "state"
    folder.mkdir()
    lock = folder / "lock"
    with hold(lock, shared=False, holder="gex sync run /made/up/workspace"):
        for each in [lock, *notes(lock)]:
            each.chmod(0o444)
        for each in (lock.with_name("lock.holders"), folder):
            each.chmod(0o555)
        try:
            before = tree(folder)
            held = held_alone(lock)
            assert tree(folder) == before
        finally:
            for each in (folder, lock.with_name("lock.holders")):
                each.chmod(0o755)
            lock.chmod(0o644)
    assert held is not None
    assert held[0].startswith("gex sync run /made/up/workspace (process ")
    with hold(lock, shared=False, holder="after"):
        assert held_alone(lock) is not None
