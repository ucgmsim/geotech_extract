"""What the bot remembers between two firings."""

import json
import os
from pathlib import Path

import pytest

from geotech_extract.bot import memory

FULL = memory.Memory(
    wait_until="2026-12-20T00:00:00Z",
    firings_held=2,
    firings_waiting=1,
    last_version=memory.Version("v1", Path("/b/1"), "2026-12-01T00:00:00Z"),
    not_yet_up=memory.Pending(Path("/b/2"), "v2", 3),
    latest_behind=memory.Pending(Path("/b/1"), "v1", 0),
    unfinished_build="/b/3",
    last_firing=memory.Firing(
        "2026-12-02T00:00:00Z", "2026-12-02T00:10:00Z", "gave a sync", 0
    ),
    resumed=memory.Resumed("a person", "2026-12-03T00:00:00Z"),
)
NOTE = memory.Note(
    at="2026-12-04T00:00:00Z",
    reason="The sync stopped.",
    state="held",
    words="gex said no",
    read="docs/tasks/recover-a-stopped-sync.md",
)


def test_no_file_gives_an_empty_memory(tmp_path: Path) -> None:
    """With no file the bot starts from nothing."""
    assert memory.read(tmp_path) == memory.Memory()


def test_memory_written_and_read_is_equal(tmp_path: Path) -> None:
    """What is written is read back equal, and a person can read the file."""
    memory.write(tmp_path, FULL)
    assert memory.read(tmp_path) == FULL
    memory.write(tmp_path, memory.Memory())
    assert memory.read(tmp_path) == memory.Memory()
    assert "\n " in (tmp_path / "state.json").read_text(encoding="utf-8")


def test_a_newer_format_is_refused(tmp_path: Path) -> None:
    """A bot of an older release does not guess at a newer file."""
    (tmp_path / "state.json").write_text('{"format": 2}', encoding="utf-8")
    with pytest.raises(memory.BotMemoryError, match="state.json"):
        memory.read(tmp_path)


@pytest.mark.parametrize(
    "text", ["not json", "[1]", '{"format": 1, "colour": 3}', '{"firings_held": 1}']
)
def test_a_file_that_cannot_be_read_is_refused(tmp_path: Path, text: str) -> None:
    """Not JSON, not an object, an unknown key or no format: refused, file named."""
    (tmp_path / "state.json").write_text(text, encoding="utf-8")
    with pytest.raises(memory.BotMemoryError, match="state.json"):
        memory.read(tmp_path)


def test_a_file_cut_off_leaves_the_old_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the rename fails, the old file stands and the error is raised."""
    memory.write(tmp_path, memory.Memory(firings_held=1))
    before = (tmp_path / "state.json").read_text(encoding="utf-8")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("cut off")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="cut off"):
        memory.write(tmp_path, memory.Memory(firings_held=2))
    monkeypatch.undo()
    assert (tmp_path / "state.json").read_text(encoding="utf-8") == before
    assert memory.read(tmp_path).firings_held == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == ["state.json"]


def test_no_note_means_no_one_is_needed(tmp_path: Path) -> None:
    """Without the file, ``needs_a_person`` gives None and ``resume`` False."""
    assert memory.needs_a_person(tmp_path) is None
    assert memory.resume(tmp_path) is False


def test_a_note_written_is_read_and_resume_removes_it(tmp_path: Path) -> None:
    """The note is read back equal; resume removes it once."""
    memory.ask_for_a_person(tmp_path, NOTE)
    assert (tmp_path / "NEEDS_A_PERSON").is_file()
    assert memory.needs_a_person(tmp_path) == NOTE
    assert memory.resume(tmp_path) is True
    assert memory.needs_a_person(tmp_path) is None
    assert memory.resume(tmp_path) is False


def test_a_note_with_no_state_or_read_is_kept(tmp_path: Path) -> None:
    """``state`` and ``read`` may be None."""
    note = memory.Note("2026-12-04T00:00:00Z", "Why.", None, "words", None)
    memory.ask_for_a_person(tmp_path, note)
    assert memory.needs_a_person(tmp_path) == note


def test_ask_never_writes_over_a_note(tmp_path: Path) -> None:
    """A second ask is refused and the first note stands."""
    memory.ask_for_a_person(tmp_path, NOTE)
    other = memory.Note("2026-12-09T00:00:00Z", "Another.", None, "x", None)
    with pytest.raises(memory.BotMemoryError, match="NEEDS_A_PERSON"):
        memory.ask_for_a_person(tmp_path, other)
    assert memory.needs_a_person(tmp_path) == NOTE


def test_a_note_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    """A person must look: the bot does not go on as if there were no note."""
    (tmp_path / "NEEDS_A_PERSON").write_text("garbage", encoding="utf-8")
    with pytest.raises(memory.BotMemoryError, match="NEEDS_A_PERSON"):
        memory.needs_a_person(tmp_path)
    (tmp_path / "NEEDS_A_PERSON").write_text(
        json.dumps({"at": "x", "reason": "y", "extra": 1}), encoding="utf-8"
    )
    with pytest.raises(memory.BotMemoryError, match="NEEDS_A_PERSON"):
        memory.needs_a_person(tmp_path)


def test_the_storage_copy_is_written_and_read(tmp_path: Path) -> None:
    """The run that the copy has reached and the failed tries are kept."""
    kept = memory.Memory(
        storage_copy_through="20261201T000000Z-3", storage_copy_tries=1
    )
    memory.write(tmp_path, kept)
    assert memory.read(tmp_path) == kept
    assert memory.Memory().storage_copy_through is None
    assert memory.Memory().storage_copy_tries == 0


def test_an_older_file_without_the_storage_copy_reads_with_the_defaults(
    tmp_path: Path,
) -> None:
    """The format stays 1: a file that lacks the two fields is still read."""
    (tmp_path / "state.json").write_text(
        json.dumps({"format": 1, "firings_held": 2}), encoding="utf-8"
    )
    got = memory.read(tmp_path)
    assert got.firings_held == 2
    assert got.storage_copy_through is None and got.storage_copy_tries == 0


def test_a_pending_record_keeps_began_and_reads_without_it_as_false(
    tmp_path: Path,
) -> None:
    """``began`` says that the bot may have written into the dated folder."""
    assert memory.Pending(Path("/b/2"), "v2", 0).began is False
    kept = memory.Memory(not_yet_up=memory.Pending(Path("/b/2"), "v2", 1, began=True))
    memory.write(tmp_path, kept)
    assert memory.read(tmp_path) == kept
    old = {
        "format": 1,
        "not_yet_up": {"workspace": "/b/2", "name": "v2", "tries": 1},
        "latest_behind": {"workspace": "/b/2", "name": "v2", "tries": 0},
    }
    (tmp_path / "state.json").write_text(json.dumps(old), encoding="utf-8")
    got = memory.read(tmp_path)
    assert got.not_yet_up == memory.Pending(Path("/b/2"), "v2", 1, began=False)
    assert got.latest_behind is not None and got.latest_behind.began is False


def test_a_pending_record_with_a_key_that_is_not_known_or_a_missing_name_is_refused(
    tmp_path: Path,
) -> None:
    """Only the key with a default may be left out."""
    for record in (
        {"workspace": "/b/2", "name": "v2", "tries": 1, "colour": 3},
        {"workspace": "/b/2", "name": "v2"},
    ):
        text = json.dumps({"format": 1, "not_yet_up": record})
        (tmp_path / "state.json").write_text(text, encoding="utf-8")
        with pytest.raises(memory.BotMemoryError, match="state.json"):
            memory.read(tmp_path)


def test_one_run_allowed_is_written_read_and_false_by_default(tmp_path: Path) -> None:
    """The mark that ``gex bot resume`` sets for one run."""
    assert memory.Memory().one_run_allowed is False
    kept = memory.Memory(one_run_allowed=True)
    memory.write(tmp_path, kept)
    assert memory.read(tmp_path) == kept
    assert json.loads((tmp_path / "state.json").read_text())["one_run_allowed"] is True


@pytest.mark.parametrize("field", ["one_run_allowed", "began", "format"])
def test_memory_refuses_ambiguous_switches(tmp_path: Path, field: str) -> None:
    data: dict[str, object] = {"format": 1}
    if field == "began":
        data["not_yet_up"] = {
            "workspace": "/w",
            "name": "v",
            "tries": 1,
            "began": "false",
        }
    elif field == "format":
        data[field] = True
    else:
        data[field] = "false"
    (tmp_path / "state.json").write_text(json.dumps(data))
    with pytest.raises(memory.BotMemoryError):
        memory.read(tmp_path)


def test_plain_gives_the_same_records_for_status_and_saved_memory(
    tmp_path: Path,
) -> None:
    memory.write(tmp_path, FULL)
    shown = memory.plain(FULL)
    assert shown == json.loads((tmp_path / "state.json").read_text())
    assert shown["not_yet_up"]["workspace"] == "/b/2"
    assert memory.plain(None) is None
