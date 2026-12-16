"""The upload of a version, and the folder ``latest``, on a made-up rclone."""

import dataclasses
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.bot import commands, upload
from geotech_extract.bot.settings import ALLOWED_FILES, BotSettings, Limits, Storage
from geotech_extract.sync import model
from geotech_extract.sync.apply import MANIFEST
from geotech_extract.sync.layout import source_layout
from geotech_extract.sync.store import Store
from tests.bot import site

ROOT = Path(__file__).resolve().parents[2]
NAME = N1 = "2027-01-09_gex-1.0.0"
N2 = "2027-02-09_gex-1.0.0"
N3 = "2027-03-09_gex-1.0.0"
FILES = ("curated.db", "site_context.db")
FACTS: dict[str, Any] = {
    "built_on": "2027-01-09",
    "version": "1.0.0",
    "commit": "abc1234",
    "sync_run": "run-2027-01-08",
    "counts": {"records": 12, "tests": 30},
    "compared_with": "2026-12-09_gex-1.0.0",
    "compare_lines": ["3 tests are new", "0 tests are gone"],
}
NO_WRITING_WORDS = {
    "sync",
    "delete",
    "deletefile",
    "purge",
    "move",
    "moveto",
    "rmdir",
    "rmdirs",
}


THE_COMMANDS: list[commands.RealCommands] = []


@pytest.fixture(autouse=True)
def _the_commands(tmp_path: Path) -> None:
    """A real ``Commands`` on made-up settings; the upload uses ``outside``."""
    settings = BotSettings(
        folder=tmp_path / "bot",
        sync_workspace=tmp_path / "sync",
        builds=tmp_path / "builds",
        last_build_by_hand=tmp_path / "hand",
        registry_copies=tmp_path / "copies",
        limits=Limits(),
        storage=None,
    )
    log = tmp_path / "bot_log" / "firing.log"
    log.parent.mkdir(exist_ok=True)
    THE_COMMANDS[:] = [commands.RealCommands(settings, key=None, log=log, gex=["gex"])]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder that stands for the storage of the made-up remote."""
    root = tmp_path / "world"
    (root / "versions").mkdir(parents=True)
    monkeypatch.setenv("FAKE_RCLONE_ROOT", str(root))
    return root


@pytest.fixture
def storage(tmp_path: Path, world: Path) -> Storage:
    program = tmp_path / "rclone"
    program.write_text(
        f"#!{sys.executable}\n"
        f"import sys\nsys.path.insert(0, {str(ROOT)!r})\n"
        "from tests.bot import fake_rclone\nfake_rclone.main()\n"
    )
    program.chmod(0o755)
    return Storage(
        rclone=str(program),
        rclone_config=None,
        versions="made-up:versions",
        files=FILES,
    )


def staged_folder(
    tmp_path: Path, name: str = "2027-01-09_gex-1.0.0", text: str = "a"
) -> Path:
    folder = tmp_path / "upload" / name
    folder.mkdir(parents=True, exist_ok=True)
    for file in FILES:
        (folder / file).write_text(f"{file} {text}")
    upload.write_the_note(folder, name=name, facts=FACTS)
    return folder


def calls(world: Path) -> list[list[str]]:
    path = world / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def listing(folder: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def put(storage: Storage, folder: Path, name: str) -> None:
    upload.put_up(folder, name, storage, THE_COMMANDS[0])


def test_name_of_joins_date_and_release() -> None:
    assert upload.name_of("2027-01-09", "1.0.0") == "2027-01-09_gex-1.0.0"
    for date, version in [
        ("2027-1-9", "1.0.0"),
        ("2027-01-09 ", "1.0.0"),
        ("2027-01-09", "v1.0.0"),
        ("2027-01-09", "1.0.0/x"),
        ("2027-01-09", ""),
    ]:
        with pytest.raises(ValueError):
            upload.name_of(date, version)


def test_stage_makes_hard_links_of_the_files_only(tmp_path: Path) -> None:
    databases = tmp_path / "databases"
    databases.mkdir()
    for file in (*FILES, "as_extracted.db"):
        (databases / file).write_text(file)
    folder = upload.stage(tmp_path, NAME, FILES)
    assert folder == tmp_path / "upload" / NAME
    assert sorted(p.name for p in folder.iterdir()) == sorted(FILES)
    assert (folder / "curated.db").samefile(databases / "curated.db")


def test_stage_refuses_what_is_wrong(tmp_path: Path) -> None:
    databases = tmp_path / "databases"
    databases.mkdir()
    for file in (*FILES, "as_extracted.db"):
        (databases / file).write_text(file)
    with pytest.raises(upload.UploadError):
        upload.stage(tmp_path, NAME, ("as_extracted.db",))
    with pytest.raises(upload.UploadError):
        upload.stage(tmp_path, NAME, ("combined.db",))
    assert not (tmp_path / "upload" / NAME).exists()
    upload.stage(tmp_path, NAME, FILES)
    with pytest.raises(upload.UploadError):
        upload.stage(tmp_path, NAME, FILES)


def test_the_note_names_the_version_and_tells_how_to_cite(tmp_path: Path) -> None:
    folder = tmp_path / "f"
    folder.mkdir()
    for file in FILES:
        (folder / file).write_text(file)
    paths = upload.write_the_note(folder, name="2027-01-09_gex-1.0.0", facts=FACTS)
    assert [p.name for p in paths] == ["README.txt", "SHA256SUMS.txt"]
    text = (folder / "README.txt").read_text()
    for needed in (
        "2027-01-09_gex-1.0.0",
        "abc1234",
        "run-2027-01-08",
        "records: 12",
        "2026-12-09_gex-1.0.0",
        "3 tests are new",
        'pip install "git+https://github.com/ucgmsim/geotech_extract@v1.0.0"',
        "When you write up work, name this version, never `latest`.",
    ):
        assert needed in text
    sums = (folder / "SHA256SUMS.txt").read_text().splitlines()
    expected = sorted([*FILES, "README.txt"])
    assert [line.split("  ")[1] for line in sums] == expected
    for line in sums:
        digest, file = line.split("  ")
        assert digest == hashlib.sha256((folder / file).read_bytes()).hexdigest()


def test_the_note_of_a_first_version_and_bad_facts(tmp_path: Path) -> None:
    folder = tmp_path / "f"
    folder.mkdir()
    first = {**FACTS, "compared_with": None, "compare_lines": []}
    upload.write_the_note(folder, name=NAME, facts=first)
    assert "no earlier version" in (folder / "README.txt").read_text()
    for bad in ({k: v for k, v in FACTS.items() if k != "commit"}, {**FACTS, "x": 1}):
        with pytest.raises(ValueError):
            upload.write_the_note(folder, name=NAME, facts=bad)


def test_a_version_goes_into_a_new_dated_folder(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    put(storage, folder, "2027-01-09_gex-1.0.0")
    assert listing(world / "versions" / "2027-01-09_gex-1.0.0") == listing(folder)
    assert set(listing(folder)) == {*FILES, "README.txt", "SHA256SUMS.txt"}


def test_a_dated_folder_that_exists_is_refused_and_not_touched(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    name = "2027-01-09_gex-1.0.0"
    put(storage, staged_folder(tmp_path), name)
    before = listing(world / "versions" / name)
    second = staged_folder(tmp_path / "again", name, text="changed")
    before_calls = len(calls(world))
    with pytest.raises(upload.UploadError):
        put(storage, second, name)
    assert listing(world / "versions" / name) == before
    assert [c[0] for c in calls(world)[before_calls:]] == ["lsf"]


def test_the_folder_of_the_versions_that_cannot_be_listed_is_an_error(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    shutil.rmtree(world / "versions")
    with pytest.raises(upload.UploadError) as caught:
        put(storage, staged_folder(tmp_path), NAME)
    assert "status 3" in str(caught.value)
    assert [c[0] for c in calls(world)] == ["lsf"]


def test_a_failed_copy_stops_before_the_check(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    (world / "fail").write_text("2")
    with pytest.raises(upload.UploadError) as caught:
        put(storage, staged_folder(tmp_path), NAME)
    assert "status 1" in str(caught.value)
    assert [c[0] for c in calls(world)] == ["lsf", "copy"]


def test_a_file_damaged_on_the_way_fails_the_check(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    (world / "damage").write_text("curated.db")
    with pytest.raises(upload.UploadError) as caught:
        put(storage, staged_folder(tmp_path), NAME)
    assert "check" in str(caught.value)
    assert [c[0] for c in calls(world)] == ["lsf", "copy", "check"]


def test_only_the_staged_files_go_up(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    (tmp_path / "upload" / "as_extracted.db").write_text("secret")
    put(storage, folder, NAME)
    assert "as_extracted.db" not in listing(world / "versions" / NAME)
    assert not (world / "versions" / "as_extracted.db").exists()


def bring(storage: Storage, name: str) -> None:
    upload.bring_latest(name, storage, THE_COMMANDS[0])


def test_latest_becomes_equal_to_the_version(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    bring(storage, N1)
    assert listing(world / "versions" / "latest") == listing(world / "versions" / N1)
    names = [c[0] for c in calls(world)]
    copyto = [c for c in calls(world) if c[0] == "copyto"]
    assert names[-3:] == ["copy", "copyto", "check"]
    assert copyto[0][-2].endswith(f"{N1}/README.txt")


def test_latest_is_written_over_by_the_next_version(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    bring(storage, N1)
    put(storage, staged_folder(tmp_path / "two", N2, text="newer"), N2)
    bring(storage, N2)
    latest = world / "versions" / "latest"
    assert listing(latest) == listing(world / "versions" / N2)
    assert b"newer" in (latest / "curated.db").read_bytes()
    assert N2 in (latest / "README.txt").read_text()
    assert listing(world / "versions" / N1) != listing(latest)


def test_latest_is_not_touched_when_the_dated_upload_failed(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    bring(storage, N1)
    before = listing(world / "versions" / "latest")
    (world / "damage").write_text("curated.db")
    with pytest.raises(upload.UploadError):
        put(storage, staged_folder(tmp_path / "two", N2, text="newer"), N2)
    assert listing(world / "versions" / "latest") == before


def test_latest_is_not_touched_when_the_check_failed(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    bring(storage, N1)
    before = listing(world / "versions" / "latest")
    (world / "fail").write_text(str(len(calls(world)) + 3))
    with pytest.raises(upload.UploadError):
        put(storage, staged_folder(tmp_path / "two", N3, text="newer"), N3)
    assert listing(world / "versions" / "latest") == before


def test_a_failed_step_of_latest_stops_the_next_steps(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    (world / "fail").write_text(str(len(calls(world)) + 1))
    with pytest.raises(upload.UploadError):
        bring(storage, N1)
    assert [c[0] for c in calls(world)][-1] == "copy"


def test_an_extra_file_in_latest_fails_its_check_and_is_not_removed(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    (world / "versions" / "latest").mkdir()
    (world / "versions" / "latest" / "stray.db").write_text("x")
    with pytest.raises(upload.UploadError) as caught:
        bring(storage, N1)
    assert "check" in str(caught.value)
    assert (world / "versions" / "latest" / "stray.db").read_text() == "x"


BAD_NAMES = [
    ".",
    "..",
    "...",
    "latest",
    "Latest",
    "LATEST",
    "",
    "2027-01-09_gex-1.0.0 ",
    "2027-01-09 _gex-1.0.0",
    "2027-01-09_gex-1.0.0/x",
    "2027-01-09_gex-1.0.0\\x",
    "2027-01-09",
    "2027-01-09_gex-",
    "2027-01-09_gex-1.0.0\n",
]


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_a_name_of_another_form_is_refused_before_any_call(
    bad: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    with pytest.raises(ValueError):
        upload._target(storage, bad)
    with pytest.raises(ValueError):
        put(storage, staged_folder(tmp_path), bad)
    with pytest.raises(ValueError):
        bring(storage, bad)
    (tmp_path / "databases").mkdir()
    for file in FILES:
        (tmp_path / "databases" / file).write_text(file)
    with pytest.raises(ValueError):
        upload.stage(tmp_path, bad, FILES)
    assert calls(world) == []
    assert not (tmp_path / "upload" / bad).exists() or bad in ("", ".", "..")
    assert sorted(p.name for p in (world / "versions").iterdir()) == []


def test_a_right_name_gives_the_target(storage: Storage) -> None:
    slash = Storage(storage.rclone, None, "made-up:versions/", FILES)
    assert upload._target(slash, NAME) == f"made-up:versions/{NAME}"
    assert upload._target(storage, NAME) == f"made-up:versions/{NAME}"
    assert upload._latest_target(storage) == "made-up:versions/latest"
    assert upload._latest_target(slash) == "made-up:versions/latest"


def test_the_config_is_given_right_after_the_name_when_it_is_set(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    assert all("--config" not in c for c in calls(world))
    config = tmp_path / "rclone.conf"
    config.write_text("")
    with_config = Storage(storage.rclone, config, storage.versions, FILES)
    put(with_config, staged_folder(tmp_path / "two", N2), N2)
    bring(with_config, N2)
    fresh = calls(world)[-6:]
    assert all(c[:2] == ["--config", str(config)] for c in fresh)


def test_no_writing_call_names_another_folder(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    bring(storage, N1)
    put(storage, staged_folder(tmp_path / "two", N2), N2)
    bring(storage, N2)
    for call in calls(world):
        assert call[0] in {"lsf", "copy", "copyto", "check"}
        assert not NO_WRITING_WORDS & set(call)
        assert "--one-way" not in call
        if call[0] in ("copy", "copyto"):
            target = call[-1]
            assert target.startswith("made-up:versions/")
            assert target.split("/")[1] in {N1, N2, "latest"}
            if target.split("/")[1] != "latest":
                assert not call[-2].startswith("made-up:")


@pytest.mark.skipif(shutil.which("rclone") is None, reason="rclone is not installed")
def test_the_same_on_the_real_rclone(tmp_path: Path) -> None:
    config = tmp_path / "empty.conf"
    config.write_text("")
    versions = tmp_path / "real_versions"
    versions.mkdir()
    storage = Storage("rclone", config, ":local:" + str(versions), FILES)
    first = staged_folder(tmp_path / "a", N1)
    put(storage, first, N1)
    bring(storage, N1)
    assert listing(versions / N1) == listing(first)
    assert listing(versions / "latest") == listing(first)
    second = staged_folder(tmp_path / "b", N2, text="newer")
    put(storage, second, N2)
    bring(storage, N2)
    assert listing(versions / "latest") == listing(second)
    with pytest.raises(upload.UploadError):
        put(storage, second, N2)
    (versions / N2 / "curated.db").write_text("x")
    upload.put_up(second, N2, storage, THE_COMMANDS[0], resume=True)
    assert listing(versions / N2) == listing(second)


def test_every_allowed_file_has_its_line_in_the_note() -> None:
    assert set(upload.FILE_WORDS) == set(ALLOWED_FILES)


def make_folder(tmp_path: Path, files: tuple[str, ...]) -> str:
    folder = tmp_path / "g"
    folder.mkdir()
    for file in files:
        (folder / file).write_text(file)
    upload.write_the_note(folder, name=NAME, facts=FACTS)
    return (folder / "README.txt").read_text()


def test_the_note_says_what_each_file_is_and_only_for_files_there(
    tmp_path: Path,
) -> None:
    text = make_folder(tmp_path, ("site_context.db", "curated.db"))
    assert "The files here:" in text
    assert text.index("- curated.db: ") < text.index("- site_context.db: ")
    assert "one row for each physical test" in text
    assert "combined.db" not in text
    assert "vs30_estimates.db" not in text


def test_the_note_has_the_word_vs30_only_where_such_a_file_is(tmp_path: Path) -> None:
    assert "Vs30" not in make_folder(tmp_path, ("curated.db", "site_context.db"))
    other = tmp_path / "other"
    other.mkdir()
    text = make_folder(other, ("curated.db", "vs30_estimates.db"))
    assert "They are NOT part of the published database." in text


def test_the_note_sends_the_reader_on(tmp_path: Path) -> None:
    text = make_folder(tmp_path, ("curated.db",))
    assert (
        "Then read the part 'Reading the databases' of the package's README: "
        "it shows how to open the databases and what each function gives." in text
    )
    assert (
        "Each database describes itself in its tables data_dictionary, "
        "vocabulary and build_info." in text
    )


def lsf_calls(world: Path) -> list[str]:
    return [c[0] for c in calls(world)]


def test_the_note_says_that_a_dated_folder_is_whole_and_latest_changes(
    tmp_path: Path,
) -> None:
    text = make_folder(tmp_path, ("curated.db",))
    assert "It is never changed after it is put here." not in text
    for sentence in (
        f"This is version {NAME} of the databases of the geotechnical tests of NZGD.",
        "A folder named by a date is never changed once it is whole.",
        (
            "The folder `latest` holds a copy of the newest version, and it changes "
            "when a newer version comes: if you read this in `latest`, this note "
            "still names the version that the files are."
        ),
    ):
        assert sentence in text.splitlines()


def test_a_dated_folder_that_is_there_is_refused_with_the_new_words(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    (world / "versions" / NAME).mkdir()
    with pytest.raises(upload.UploadError) as caught:
        put(storage, staged_folder(tmp_path), NAME)
    assert str(caught.value) == (
        f"The version {NAME} is there already on the storage, maybe half copied "
        "by an earlier run that failed; nothing was written. "
        "A person must look at that folder."
    )
    assert lsf_calls(world) == ["lsf"]
    assert listing(world / "versions" / NAME) == {}


def test_a_failed_copy_says_the_folder_stays_and_a_new_try_can_go_on(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    (world / "fail").write_text("2")
    folder = staged_folder(tmp_path)
    with pytest.raises(upload.UploadError) as caught:
        put(storage, folder, NAME)
    assert "the dated folder stays on the storage as it is" in str(caught.value)
    assert "the next try can go on with it" in str(caught.value)
    (world / "fail").unlink()
    upload.put_up(folder, NAME, storage, THE_COMMANDS[0], resume=True)
    assert listing(world / "versions" / NAME) == listing(folder)


def test_resume_writes_again_a_damaged_file_and_skips_an_equal_one(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    (world / "damage").write_text("curated.db")
    with pytest.raises(upload.UploadError):
        put(storage, folder, NAME)
    (world / "damage").unlink()
    there = world / "versions" / NAME
    os.utime(there / "site_context.db", ns=(1, 1))
    upload.put_up(folder, NAME, storage, THE_COMMANDS[0], resume=True)
    assert listing(there) == listing(folder)
    assert (there / "site_context.db").stat().st_mtime_ns == 1


def test_resume_on_a_folder_that_is_not_there_is_a_first_upload(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    upload.put_up(folder, NAME, storage, THE_COMMANDS[0], resume=True)
    assert lsf_calls(world) == ["copy", "check"]
    assert listing(world / "versions" / NAME) == listing(folder)


def test_resume_does_not_list_the_versions(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    """The look is the caller's (``refuse_if_there``); ``resume`` makes none."""
    (world / "versions" / NAME).mkdir()
    upload.put_up(staged_folder(tmp_path), NAME, storage, THE_COMMANDS[0], resume=True)
    assert "lsf" not in lsf_calls(world)


def test_refuse_if_there_is_silent_where_the_folder_is_not_there(
    world: Path, storage: Storage
) -> None:
    (world / "versions" / N2).mkdir()
    upload.refuse_if_there(NAME, storage, THE_COMMANDS[0])
    assert lsf_calls(world) == ["lsf"]


def test_refuse_if_there_refuses_a_folder_that_is_there_with_its_own_error(
    world: Path, storage: Storage
) -> None:
    (world / "versions" / NAME).mkdir()
    with pytest.raises(upload.VersionIsThereError) as caught:
        upload.refuse_if_there(NAME, storage, THE_COMMANDS[0])
    assert isinstance(caught.value, upload.UploadError)
    assert lsf_calls(world) == ["lsf"]


def test_a_dated_folder_with_different_capitals_stops_the_first_upload(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    """On some storage the two names can point to the same folder."""
    (world / "versions" / NAME.upper()).mkdir()
    with pytest.raises(upload.VersionIsThereError):
        put(storage, staged_folder(tmp_path), NAME)
    assert lsf_calls(world) == ["lsf"]


def test_refuse_if_there_with_a_listing_that_fails_is_a_plain_upload_error(
    world: Path, storage: Storage
) -> None:
    shutil.rmtree(world / "versions")
    with pytest.raises(upload.UploadError) as caught:
        upload.refuse_if_there(NAME, storage, THE_COMMANDS[0])
    assert not isinstance(caught.value, upload.VersionIsThereError)
    with pytest.raises(ValueError):
        upload.refuse_if_there("latest", storage, THE_COMMANDS[0])


def test_put_up_without_resume_uses_the_same_refusal(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    (world / "versions" / NAME).mkdir()
    with pytest.raises(upload.VersionIsThereError):
        put(storage, staged_folder(tmp_path), NAME)
    assert lsf_calls(world) == ["lsf"]


def test_stage_removes_its_folder_when_a_link_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    databases = tmp_path / "databases"
    databases.mkdir()
    for file in FILES:
        (databases / file).write_text(file)
    real = os.link
    done: list[int] = []

    def link(source: Any, target: Any) -> None:
        if done:
            raise OSError("no link")
        done.append(1)
        real(source, target)

    monkeypatch.setattr(upload.os, "link", link)
    with pytest.raises(upload.UploadError):
        upload.stage(tmp_path, NAME, FILES)
    assert not (tmp_path / "upload" / NAME).exists()


@pytest.mark.parametrize("what", ["extra", "folder", "no_note", "no_sums"])
def test_a_staged_folder_with_other_things_is_refused_before_any_call(
    what: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    if what == "extra":
        (folder / "as_extracted.db").write_text("x")
    elif what == "folder":
        (folder / "sub").mkdir()
    elif what == "no_note":
        (folder / "README.txt").unlink()
    else:
        (folder / "SHA256SUMS.txt").unlink()
    with pytest.raises(upload.UploadError):
        put(storage, folder, NAME)
    assert calls(world) == []


def test_a_comparison_with_no_lines_says_that_nothing_differs(tmp_path: Path) -> None:
    folder = tmp_path / "f"
    folder.mkdir()
    upload.write_the_note(folder, name=NAME, facts={**FACTS, "compare_lines": []})
    lines = (folder / "README.txt").read_text().splitlines()
    index = lines.index(
        "Compared with the version before, 2026-12-09_gex-1.0.0: "
        "nothing differs in the comparison's counts."
    )
    assert lines[index + 1] == ""


def test_the_note_says_where_the_package_is(tmp_path: Path) -> None:
    lines = make_folder(tmp_path, ("curated.db",)).splitlines()
    line = "The package and its README: https://github.com/ucgmsim/geotech_extract"
    assert lines.index(line) > lines.index(
        'pip install "git+https://github.com/ucgmsim/geotech_extract@v1.0.0"'
    )
    assert lines.index(line) < next(
        i for i, x in enumerate(lines) if x.startswith("Then read the part")
    )


def test_a_failed_copyto_of_latest_stops_before_the_check(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    put(storage, staged_folder(tmp_path), N1)
    (world / "fail").write_text(str(len(calls(world)) + 2))
    with pytest.raises(upload.UploadError):
        bring(storage, N1)
    assert lsf_calls(world)[-2:] == ["copy", "copyto"]


# ---- the storage copy of the mirror and the archive ------------------------


@pytest.fixture(scope="module")
def two_runs(
    made_site: site.Site, tmp_path_factory: pytest.TempPathFactory
) -> tuple[Path, list[str]]:
    """The sync folder of a made-up site after a first and a second run, and the runs' names."""
    copied = made_site.copy(tmp_path_factory.mktemp("moved") / "site")
    copied.change(site.DAY_AFTER)
    assert copied.run_once(site.DAY_AFTER) == 0
    folder = source_layout(copied.sync, copied.config).root
    return folder, sorted(p.name for p in (folder / "state" / "runs").iterdir())


@pytest.fixture
def copying(storage: Storage) -> Storage:
    """The made-up storage, with a folder of the copy beside the versions."""
    return dataclasses.replace(
        storage, mirror_copy="made-up:copy", mirror_copy_through="20200101T000000Z-1"
    )


def record_run(
    folder: Path,
    day: int,
    actions: list[model.Action],
    *,
    done: bool = True,
    made: int | None = None,
    phase: str = model.DONE,
) -> str:
    """Make a run with the actions the copy should read, using the real store.

    ``done`` marks every action as made, or none. ``made`` marks only the
    first ``made`` actions. ``phase`` is the phase the run ends in.
    """
    (folder / "state").mkdir(exist_ok=True)
    at = f"2026-12-{day:02d}T01:00:00Z"
    count = len(actions) if done else 0
    if made is not None:
        count = made
    with Store(folder / "state" / "sync.sqlite") as store:
        run = store.begin_run(model.KIND_RUN, "1.0.0", at, types=("BH",))
        store.set_actions(run.run_id, actions)
        if count:
            store.mark_actions_done(run.run_id, list(range(1, count + 1)), at)
        store.end_run(run.run_id, phase, at)
    return run.name


def test_runs_to_copy_uses_run_ids_even_in_one_second(tmp_path: Path) -> None:
    runs = [record_run(tmp_path, 1, []) for _ in range(10)]
    (tmp_path / "state" / "runs" / "zzz-not-a-run").mkdir(parents=True)
    assert upload.runs_to_copy(tmp_path, after=runs[8], through=runs[9]) == [runs[9]]
    # Another sync finished after the bot read status. Get a fresh status next time.
    record_run(tmp_path, 1, [])
    with pytest.raises(upload.UploadError):
        upload.runs_to_copy(tmp_path, after=runs[8], through=runs[9])


def test_a_run_that_ended_as_stopped_still_has_its_made_moves_copied(
    tmp_path: Path,
) -> None:
    first = record_run(tmp_path, 1, [])
    made = model.Action(model.FETCH, 1, "f1", None, "mirror/1/made", "new")
    held = model.Action(model.FETCH, 1, "f2", None, "mirror/1/held", "new")
    stopped = record_run(tmp_path, 2, [made, held], made=1, phase=model.STOPPED)
    last = record_run(tmp_path, 3, [])
    (tmp_path / "mirror" / "1").mkdir(parents=True)
    (tmp_path / "mirror" / "1" / "made").write_text("a")
    runs = upload.runs_to_copy(tmp_path, after=first, through=last)
    assert runs == [stopped, last]
    assert upload.what_runs_moved(tmp_path, runs) == ["mirror/1/made"]
    # A run that ended as stopped is no mark: it is not a run that ended as done.
    with pytest.raises(upload.UploadError):
        upload.runs_to_copy(tmp_path, after=stopped, through=last)
    with pytest.raises(upload.UploadError):
        upload.runs_to_copy(tmp_path, after=first, through=stopped)


def test_copy_refuses_a_mark_missing_from_the_store(tmp_path: Path) -> None:
    last = record_run(tmp_path, 3, [])
    with pytest.raises(upload.UploadError):
        upload.runs_to_copy(tmp_path, after="20261201T010000Z-1", through=last)


def test_copy_requires_the_store(tmp_path: Path) -> None:
    with pytest.raises(upload.UploadError):
        upload.runs_to_copy(
            tmp_path, after="20261201T010000Z-1", through="20261201T010000Z-2"
        )


def test_what_runs_moved_finds_the_fetched_and_the_archived_file_once_each(
    two_runs: tuple[Path, list[str]],
) -> None:
    folder, runs = two_runs
    second = runs[-1]
    places = upload.what_runs_moved(folder, [second])
    assert places == sorted(set(places))
    fetched = [p for p in places if p.startswith(f"mirror/{site.NEW_RECORD}/")]
    archived = [p for p in places if p.startswith(f"archive/{second}/")]
    changed = [p for p in places if p.startswith(f"mirror/{site.CHANGED_RECORD}/")]
    assert len(fetched) == 1 and len(changed) == 1 and len(archived) == 2
    manifest = f"archive/{second}/{MANIFEST}"
    assert manifest in archived
    (file,) = [p for p in archived if p != manifest]
    assert file.split("/")[2] == str(site.CHANGED_RECORD)
    assert len(places) == 4
    for place in places:
        assert (folder / place).is_file()
    # The first run fetched every other file; each of them is a place once.
    both = upload.what_runs_moved(folder, runs)
    assert len(both) == len(set(both)) > 3
    assert set(places) <= set(both)


def test_the_manifest_of_a_run_that_archived_is_listed_and_one_that_did_not_adds_none(
    two_runs: tuple[Path, list[str]],
) -> None:
    folder, runs = two_runs
    first, second = runs[0], runs[-1]
    assert f"archive/{second}/{MANIFEST}" in upload.what_runs_moved(folder, [second])
    assert not (folder / "archive" / first / MANIFEST).exists()
    assert not [
        p for p in upload.what_runs_moved(folder, [first]) if p.endswith(f"/{MANIFEST}")
    ]


def test_a_missing_file_with_no_later_move_stops_the_copy(
    two_runs: tuple[Path, list[str]], tmp_path: Path
) -> None:
    folder, runs = two_runs
    copied = tmp_path / "sync"
    shutil.copytree(folder, copied)
    place = next(
        p
        for p in upload.what_runs_moved(copied, [runs[-1]])
        if not p.endswith(f"/{MANIFEST}")
    )
    (copied / place).unlink()
    with pytest.raises(upload.UploadError):
        upload.what_runs_moved(copied, [runs[-1]])


def test_a_move_held_back_was_never_made(tmp_path: Path) -> None:
    move = model.Action(model.FETCH, 1, "f1", None, "mirror/1/x", "new")
    run = record_run(tmp_path, 1, [move], done=False)
    assert upload.what_runs_moved(tmp_path, [run]) == []


def _make_files(folder: Path, *places: str) -> None:
    for place in places:
        (folder / place).parent.mkdir(parents=True, exist_ok=True)
        (folder / place).write_text("made up")


def test_a_swap_in_one_run_keeps_both_places(tmp_path: Path) -> None:
    run = record_run(
        tmp_path,
        1,
        [
            model.Action(model.RENAME, 1, "f1", "mirror/1/a", "mirror/1/b", "swap"),
            model.Action(model.RENAME, 1, "f2", "mirror/1/b", "mirror/1/a", "swap"),
        ],
    )
    _make_files(tmp_path, "mirror/1/a", "mirror/1/b")
    assert upload.what_runs_moved(tmp_path, [run]) == ["mirror/1/a", "mirror/1/b"]


@pytest.mark.parametrize("fetch_first", [True, False])
def test_an_archive_and_a_fetch_of_one_place_in_one_run_keep_the_new_file(
    tmp_path: Path, fetch_first: bool
) -> None:
    fetch = model.Action(model.FETCH, 1, "f1", None, "mirror/1/x", "changed")
    archive = model.Action(model.ARCHIVE, 1, "f1", "mirror/1/x", None, "changed")
    run = record_run(tmp_path, 1, [fetch, archive] if fetch_first else [archive, fetch])
    kept = f"archive/{run}/1/x"
    _make_files(tmp_path, "mirror/1/x", kept, f"archive/{run}/{MANIFEST}")
    assert upload.what_runs_moved(tmp_path, [run]) == sorted(
        ["mirror/1/x", kept, f"archive/{run}/{MANIFEST}"]
    )


def test_a_file_that_a_later_run_renamed_is_listed_at_its_new_place_only(
    tmp_path: Path,
) -> None:
    one, two = "20261201T010000Z-1", "20261202T010000Z-2"
    assert one == record_run(
        tmp_path,
        1,
        [model.Action(model.FETCH, 1, "f1", None, "mirror/1/x", "new")],
    )
    assert two == record_run(
        tmp_path,
        2,
        [model.Action(model.RENAME, 1, "f1", "mirror/1/x", "mirror/1/y", "renamed")],
    )
    (tmp_path / "mirror" / "1").mkdir(parents=True)
    (tmp_path / "mirror" / "1" / "y").write_text("y")
    assert upload.what_runs_moved(tmp_path, [one, two]) == ["mirror/1/y"]
    assert upload.what_runs_moved(tmp_path, [two]) == ["mirror/1/y"]


def test_a_place_with_a_line_break_is_an_error_and_names_no_file(
    tmp_path: Path,
) -> None:
    run = "20261201T010000Z-1"
    assert run == record_run(
        tmp_path,
        1,
        [model.Action(model.FETCH, 1, "f1", None, "mirror/1/secret\rname", "new")],
    )
    with pytest.raises(upload.UploadError) as caught:
        upload.what_runs_moved(tmp_path, [run])
    words = str(caught.value)
    assert run in words and "line break" in words and "secret" not in words


def test_a_place_that_cannot_be_looked_at_is_an_error_with_no_file_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = "20261201T010000Z-1"
    assert run == record_run(
        tmp_path, 1, [model.Action(model.FETCH, 1, "f1", None, "mirror/1/x", "new")]
    )

    def refuse(self: Path, **kwargs: Any) -> bool:
        raise PermissionError(13, "made up", str(self))

    monkeypatch.setattr(Path, "is_file", refuse)
    with pytest.raises(upload.UploadError) as caught:
        upload.what_runs_moved(tmp_path, [run])
    assert "PermissionError" in str(caught.value)
    assert "mirror" not in str(caught.value) and str(tmp_path) not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_what_runs_moved_passes_over_a_run_with_no_plan_and_reads_no_file(
    two_runs: tuple[Path, list[str]], tmp_path: Path
) -> None:
    folder, runs = two_runs
    empty = record_run(tmp_path, 1, [])
    assert upload.what_runs_moved(tmp_path, [empty]) == []
    seen: list[Path] = []
    real = Path.read_bytes

    def spy(self: Path) -> bytes:
        seen.append(self)
        return real(self)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_bytes", spy)
        patch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("read_text"))
        upload.what_runs_moved(folder, runs)
    assert not seen


def sync_folder(tmp_path: Path, files: dict[str, str]) -> Path:
    folder = tmp_path / "sync"
    for place, text in files.items():
        (folder / place).parent.mkdir(parents=True, exist_ok=True)
        (folder / place).write_text(text, encoding="utf-8")
    return folder


def copy(
    folder: Path,
    places: list[str],
    storage: Storage,
    where: Path,
    commands_: Any = None,
) -> None:
    where.mkdir(parents=True, exist_ok=True)
    upload.copy_what_runs_moved(
        folder, places, storage, commands_ or THE_COMMANDS[0], list_folder=where
    )


def test_what_a_run_fetched_and_archived_reaches_the_copy(
    tmp_path: Path, world: Path, copying: Storage, two_runs: tuple[Path, list[str]]
) -> None:
    folder, runs = two_runs
    places = upload.what_runs_moved(folder, runs)
    copy(folder, places, copying, tmp_path / "bot")
    assert listing(world / "copy") == {p: (folder / p).read_bytes() for p in places}
    assert any(p.startswith("archive/") for p in listing(world / "copy"))
    assert f"archive/{runs[-1]}/{MANIFEST}" in listing(world / "copy")
    assert list((tmp_path / "bot").iterdir()) == []


def test_with_no_place_nothing_is_called(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    copy(tmp_path, [], copying, tmp_path / "bot")
    assert calls(world) == []


def test_nothing_is_removed_on_the_copy(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/new.xlsx": "new", "mirror/1/same": "s"})
    (world / "copy" / "mirror" / "1").mkdir(parents=True)
    (world / "copy" / "mirror" / "1" / "withdrawn.xlsx").write_text("old")
    (world / "copy" / "mirror" / "1" / "new.xlsx").write_text("older")
    copy(folder, ["mirror/1/new.xlsx"], copying, tmp_path / "bot")
    kept = listing(world / "copy")
    assert kept["mirror/1/withdrawn.xlsx"] == b"old"
    assert kept["mirror/1/new.xlsx"] == b"new"
    assert "mirror/1/same" not in kept


def test_a_stale_list_of_an_earlier_firing_is_removed_by_the_next_copy(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    bot = tmp_path / "bot"
    bot.mkdir()
    stale = bot / "copy-list-20261201T010000Z-0123456789abcdef.txt"
    stale.write_text("mirror/1/a\n")
    other = bot / "state.json"
    other.write_text("{}")
    outside = tmp_path / "not-ours.txt"
    outside.write_text("keep")
    link = bot / "copy-list-link.txt"
    link.symlink_to(outside)
    (bot / "copy-list-folder.txt").mkdir()
    copy(folder, ["mirror/1/a"], copying, bot)
    assert not stale.exists()
    assert other.read_text() == "{}"
    # A link of that name is left alone, and is never followed.
    assert link.is_symlink() and outside.read_text() == "keep"
    assert (bot / "copy-list-folder.txt").is_dir()
    # With no place to copy the stale list is removed too.
    stale.write_text("again")
    copy(folder, [], copying, bot)
    assert not stale.exists()


def test_a_file_that_moved_while_the_copy_ran_is_an_error_and_names_no_file(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/secret name.xlsx": "a"})

    class MovesAfterCheck:
        def outside(self, program: str, *arguments: str) -> tuple[int, str]:
            answer = THE_COMMANDS[0].outside(program, *arguments)
            if "check" in arguments:
                (folder / "mirror/1/secret name.xlsx").unlink()
            return answer

    with pytest.raises(upload.UploadError) as caught:
        copy(
            folder,
            ["mirror/1/secret name.xlsx"],
            copying,
            tmp_path / "bot",
            MovesAfterCheck(),
        )
    words = str(caught.value)
    assert "changed place while the copy ran" in words
    assert "tried again" in words and "secret" not in words
    assert list((tmp_path / "bot").iterdir()) == []


def test_a_list_that_cannot_be_written_in_full_is_removed_and_names_no_file(
    tmp_path: Path, world: Path, copying: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})

    def full_disk(descriptor: int, *args: Any, **kwargs: Any) -> Any:
        os.close(descriptor)
        raise OSError(28, "made up: no room", "mirror/1/secret")

    monkeypatch.setattr(upload.os, "fdopen", full_disk)
    with pytest.raises(upload.UploadError) as caught:
        copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
    assert "OSError" in str(caught.value) and "secret" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert list((tmp_path / "bot").iterdir()) == []
    assert calls(world) == []


def test_the_list_of_names_is_removed_also_after_a_failure(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    for number in ("1", "2"):
        (world / "fail").write_text(number)
        (world / "calls.jsonl").unlink(missing_ok=True)
        with pytest.raises(upload.UploadError):
            copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
        assert list((tmp_path / "bot").iterdir()) == []


def test_the_list_of_names_is_removed_also_after_an_exception(
    tmp_path: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    seen: list[str] = []

    class Breaks:
        def outside(self, program: str, *arguments: str) -> tuple[int, str]:
            seen.append(arguments[arguments.index("--files-from-raw") + 1])
            assert Path(seen[0]).is_file()
            raise RuntimeError("made up")

    with pytest.raises(RuntimeError):
        copy(folder, ["mirror/1/a"], copying, tmp_path / "bot", Breaks())
    assert len(seen) == 1
    assert not Path(seen[0]).exists()
    assert list((tmp_path / "bot").iterdir()) == []


def test_the_list_is_readable_by_its_owner_only(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    old = os.umask(0)
    try:
        copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
    finally:
        os.umask(old)
    lists = [json.loads(x) for x in (world / "lists.jsonl").read_text().splitlines()]
    assert len(lists) == 2
    assert {item["mode"] for item in lists} == {0o600}
    assert lists[0]["list"] == lists[1]["list"]


def test_a_list_is_new_and_never_written_over_another(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
    copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
    lists = [
        json.loads(x)["list"] for x in (world / "lists.jsonl").read_text().splitlines()
    ]
    assert len(set(lists)) == 2


def test_no_file_name_is_in_the_error(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/secret name.xlsx": "a"})
    place = "mirror/1/secret name.xlsx"
    for fail_at, step in (("1", "copy"), ("2", "check")):
        (world / "calls.jsonl").unlink(missing_ok=True)
        (world / "fail").write_text(fail_at)
        with pytest.raises(upload.UploadError) as caught:
            copy(folder, [place], copying, tmp_path / "bot")
        words = str(caught.value)
        assert step in words and "status 1" in words
        assert "secret" not in words and "xlsx" not in words
        assert str(tmp_path) not in words
    # A listed file that is not there: rclone's own report stays out of the error.
    (world / "fail").unlink()
    with pytest.raises(upload.UploadError) as caught:
        copy(folder, ["mirror/1/gone.xlsx"], copying, tmp_path / "bot")
    assert "gone" not in str(caught.value)


def test_the_copy_never_targets_the_versions(
    tmp_path: Path, world: Path, copying: Storage
) -> None:
    folder = sync_folder(tmp_path, {"mirror/1/a": "a"})
    copy(folder, ["mirror/1/a"], copying, tmp_path / "bot")
    made = calls(world)
    assert [c[0] for c in made] == ["copy", "check"]
    for call in made:
        assert call[-1] == "made-up:copy" and call[-2] == str(folder)
        assert "--files-from-raw" in call
        assert not any("versions" in word for word in call)
        assert not NO_WRITING_WORDS & set(call)
    assert made[1][0] == "check"
    assert "--no-traverse" in made[0]
    assert list((world / "versions").iterdir()) == []


def test_the_module_never_calls_a_deleting_command() -> None:
    text = Path(upload.__file__).read_text(encoding="utf-8")
    for word in NO_WRITING_WORDS:
        assert not re.search(rf'"{word}"', text), word


@pytest.mark.skipif(shutil.which("rclone") is None, reason="rclone is not installed")
def test_the_copy_of_the_moves_on_the_real_rclone(tmp_path: Path) -> None:
    config = tmp_path / "empty.conf"
    config.write_text("")
    copied = tmp_path / "real copy"
    copied.mkdir()
    (copied / "mirror" / "1").mkdir(parents=True)
    (copied / "mirror" / "1" / "withdrawn.xlsx").write_text("old")
    storage = Storage(
        "rclone",
        config,
        ":local:" + str(tmp_path / "versions"),
        FILES,
        mirror_copy=":local:" + str(copied),
        mirror_copy_through="20200101T000000Z-1",
    )
    names = {
        "mirror/1/a file with spaces.xlsx": "one",
        "mirror/1/résumé über 東京.pdf": "two",
        "archive/20261201T010000Z-1/1/plain.xlsx": "three",
        "mirror/2/not listed.xlsx": "four",
    }
    folder = sync_folder(tmp_path, names)
    listed = [place for place in names if "not listed" not in place]
    copy(folder, listed, storage, tmp_path / "bot")
    got = listing(copied)
    for place in listed:
        assert got[place] == names[place].encode()
    assert "mirror/2/not listed.xlsx" not in got
    assert got["mirror/1/withdrawn.xlsx"] == b"old"
    # A second copy writes over a file that differs, and leaves the list gone.
    (copied / "mirror" / "1" / "a file with spaces.xlsx").write_text("damaged")
    copy(folder, listed, storage, tmp_path / "bot")
    assert listing(copied)["mirror/1/a file with spaces.xlsx"] == b"one"
    assert list((tmp_path / "bot").iterdir()) == []


@pytest.mark.parametrize("which", ["made-up", "real"])
def test_a_listed_file_that_is_not_there_is_passed_over_by_both_rclones(
    which: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    """The made-up rclone and the real one (1.60) do the same with a listed file."""
    if which == "real":
        if shutil.which("rclone") is None:
            pytest.skip("rclone is not installed")
        config = tmp_path / "empty.conf"
        config.write_text("")
        program = ["rclone", "--config", str(config)]
        target = tmp_path / "real_target"
        place = ":local:" + str(target)
    else:
        program = [storage.rclone]
        target = world / "target"
        place = "made-up:target"
    source = tmp_path / "source"
    source.mkdir()
    (source / "here.txt").write_text("here")
    target.mkdir(parents=True, exist_ok=True)
    (target / "only_there.txt").write_text("there")
    both = tmp_path / "both.list"
    both.write_text("here.txt\nnot_in_source.txt\n")
    only = tmp_path / "only.list"
    only.write_text("only_there.txt\n")
    neither = tmp_path / "neither.list"
    neither.write_text("not_in_source.txt\n")

    def rclone(*words: str) -> int:
        return THE_COMMANDS[0].outside(*program, *words)[0]

    listed = ("--files-from-raw", str(both), "--no-traverse")
    assert rclone("copy", *listed, str(source), place) == 0
    assert sorted(p.name for p in target.iterdir()) == ["here.txt", "only_there.txt"]
    assert rclone("check", "--files-from-raw", str(neither), str(source), place) == 0
    assert rclone("check", "--files-from-raw", str(only), str(source), place) != 0


# ---- every copy compares by hash (F5) ---------------------------------------


def _same_size_same_time_other_bytes(target: Path, source: Path) -> None:
    """Damage a file of the target so that only its bytes differ from the source."""
    damaged = bytes([source.read_bytes()[0] ^ 1]) + source.read_bytes()[1:]
    target.write_bytes(damaged)
    seen = source.stat()
    os.utime(target, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    assert target.stat().st_size == seen.st_size
    assert target.stat().st_mtime_ns == seen.st_mtime_ns


def _a_storage_for(
    which: str, tmp_path: Path, storage: Storage, world: Path
) -> tuple[Storage, Path, Path]:
    """Give the storage, the folder of its versions and the folder of its copy."""
    if which == "real":
        if shutil.which("rclone") is None:
            pytest.skip("rclone is not installed")
        config = tmp_path / "empty.conf"
        config.write_text("")
        versions, copied = tmp_path / "real_versions", tmp_path / "real_copy"
        versions.mkdir()
        copied.mkdir()
        return (
            Storage(
                "rclone",
                config,
                ":local:" + str(versions),
                FILES,
                mirror_copy=":local:" + str(copied),
                mirror_copy_through="20200101T000000Z-1",
            ),
            versions,
            copied,
        )
    (world / "copy").mkdir(exist_ok=True)
    return (
        dataclasses.replace(
            storage,
            mirror_copy="made-up:copy",
            mirror_copy_through="20200101T000000Z-1",
        ),
        world / "versions",
        world / "copy",
    )


@pytest.mark.parametrize("which", ["made-up", "real"])
def test_a_damaged_file_of_the_same_size_and_time_is_mended_by_the_version_copy(
    which: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    chosen, versions, _ = _a_storage_for(which, tmp_path, storage, world)
    folder = staged_folder(tmp_path)
    put(chosen, folder, NAME)
    _same_size_same_time_other_bytes(
        versions / NAME / "curated.db", folder / "curated.db"
    )
    upload.put_up(folder, NAME, chosen, THE_COMMANDS[0], resume=True)
    assert listing(versions / NAME) == listing(folder)


@pytest.mark.parametrize("which", ["made-up", "real"])
def test_a_damaged_file_of_the_same_size_and_time_is_mended_by_latest(
    which: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    chosen, versions, _ = _a_storage_for(which, tmp_path, storage, world)
    put(chosen, staged_folder(tmp_path), NAME)
    bring(chosen, NAME)
    _same_size_same_time_other_bytes(
        versions / "latest" / "curated.db", versions / NAME / "curated.db"
    )
    bring(chosen, NAME)
    assert listing(versions / "latest") == listing(versions / NAME)


@pytest.mark.parametrize("which", ["made-up", "real"])
def test_a_damaged_file_of_the_same_size_and_time_is_mended_by_the_storage_copy(
    which: str, tmp_path: Path, world: Path, storage: Storage
) -> None:
    chosen, _, copied = _a_storage_for(which, tmp_path, storage, world)
    folder = sync_folder(tmp_path, {"mirror/1/a.xlsx": "one", "mirror/1/b.xlsx": "two"})
    copy(folder, ["mirror/1/a.xlsx"], chosen, tmp_path / "bot")
    _same_size_same_time_other_bytes(
        copied / "mirror" / "1" / "a.xlsx", folder / "mirror" / "1" / "a.xlsx"
    )
    copy(folder, ["mirror/1/a.xlsx"], chosen, tmp_path / "bot")
    assert (copied / "mirror" / "1" / "a.xlsx").read_bytes() == b"one"


def test_every_copy_of_the_module_asks_for_the_hash(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    folder = staged_folder(tmp_path)
    put(storage, folder, NAME)
    bring(storage, NAME)
    synced = sync_folder(tmp_path, {"mirror/1/a.xlsx": "one"})
    copying = dataclasses.replace(
        storage, mirror_copy="made-up:copy", mirror_copy_through="20200101T000000Z-1"
    )
    copy(synced, ["mirror/1/a.xlsx"], copying, tmp_path / "bot")
    copies = [c for c in calls(world) if c[0] == "copy"]
    assert len(copies) == 3
    assert all("--checksum" in c for c in copies)


# ---- the removal of stale lists (F6) ---------------------------------------


def test_the_name_of_a_new_list_has_the_form_that_the_removal_matches() -> None:
    for _ in range(5):
        assert upload._LIST_NAME.fullmatch(upload._a_list_name())


def test_a_stale_list_is_removed_only_by_its_exact_form(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    bot = tmp_path / "bot"
    bot.mkdir()
    stay = [
        "copy-list-notes.txt",
        "copy-list-.txt",
        "copy-list-20261201T010000Z-0123456789abcdef.txt.bak",
        "copy-list-20261201T010000Z-0123456789ABCDEF.txt",
        "copy-list-20261201T010000Z-0123456789abcde.txt",
        "xcopy-list-20261201T010000Z-0123456789abcdef.txt",
    ]
    for name in stay:
        (bot / name).write_text("a person's file")
    gone = bot / "copy-list-20261201T010000Z-0123456789abcdef.txt"
    gone.write_text("stale")
    upload.copy_what_runs_moved(
        tmp_path,
        [],
        dataclasses.replace(storage, mirror_copy="made-up:copy"),
        THE_COMMANDS[0],
        list_folder=bot,
    )
    assert not gone.exists()
    assert all((bot / name).read_text() == "a person's file" for name in stay)


# ---- the runs folder (ledger line 257) --------------------------------------


def test_a_store_that_cannot_be_read_is_an_upload_error_with_the_class_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "state" / "runs").mkdir(parents=True)

    def refuse(self: Path, **kwargs: Any) -> Any:
        raise PermissionError(13, "made up", str(self))

    monkeypatch.setattr(upload, "connect_writing_nothing", refuse)
    with pytest.raises(upload.UploadError) as caught:
        upload.runs_to_copy(
            tmp_path, after="20261101T010000Z-1", through="20261201T010000Z-1"
        )
    assert "PermissionError" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_latest_repairs_the_note_with_equal_size_and_time(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    chosen, versions, _ = _a_storage_for("real", tmp_path, storage, world)
    put(chosen, staged_folder(tmp_path), NAME)
    bring(chosen, NAME)
    source = versions / NAME / upload.NOTE
    latest = versions / "latest" / upload.NOTE
    _same_size_same_time_other_bytes(latest, source)
    bring(chosen, NAME)
    assert latest.read_bytes() == source.read_bytes()


def _two_made_places(tmp_path: Path) -> tuple[Path, str, list[str]]:
    """A store with two made fetches and an archive; the three places are not yet files."""
    fetched = model.Action(model.FETCH, 1, "f1", None, "mirror/1/a", "new")
    other = model.Action(model.FETCH, 1, "f2", None, "mirror/1/b", "new")
    run = record_run(tmp_path, 1, [fetched, other])
    return tmp_path, run, ["mirror/1/a", "mirror/1/b"]


def test_places_not_there_gives_the_fetch_target_and_the_manifest_that_are_missing(
    two_runs: tuple[Path, list[str]], tmp_path: Path
) -> None:
    folder, runs = two_runs
    copied = tmp_path / "sync"
    shutil.copytree(folder, copied)
    second = runs[-1]
    manifest = f"archive/{second}/{MANIFEST}"
    target = next(
        p
        for p in upload.what_runs_moved(copied, [second])
        if p.startswith(f"mirror/{site.NEW_RECORD}/")
    )
    (copied / manifest).unlink()
    (copied / target).unlink()
    assert upload.places_not_there(copied, [second]) == sorted([manifest, target])


def test_places_not_there_is_empty_when_every_file_is_there(
    two_runs: tuple[Path, list[str]],
) -> None:
    folder, runs = two_runs
    assert upload.places_not_there(folder, runs) == []


def test_places_not_there_lists_a_link_in_place_of_a_file(tmp_path: Path) -> None:
    folder, run, places = _two_made_places(tmp_path)
    for place in places:
        (folder / place).parent.mkdir(parents=True, exist_ok=True)
    (folder / places[0]).write_text("x", encoding="utf-8")
    (folder / places[1]).symlink_to(folder / places[0])
    assert upload.places_not_there(folder, [run]) == [places[1]]


def test_the_reads_of_the_store_write_nothing_beside_it(tmp_path: Path) -> None:
    folder, run, _ = _two_made_places(tmp_path)
    state = folder / "state"
    store = state / "sync.sqlite"
    before = (sorted(p.name for p in state.iterdir()), store.read_bytes())
    assert upload.runs_to_copy(folder, after=run, through=run) == []
    assert upload.what_runs_moved(folder, []) == []
    assert upload.places_not_there(folder, [run])
    # No -shm and no -wal: the store is read as a file that does not change.
    assert (sorted(p.name for p in state.iterdir()), store.read_bytes()) == before


def test_places_not_there_on_a_store_that_cannot_be_read_names_no_path(
    tmp_path: Path,
) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "sync.sqlite").write_bytes(b"this is not a database")
    with pytest.raises(upload.UploadError) as caught:
        upload.places_not_there(tmp_path, ["20261201T010000Z-1"])
    assert str(tmp_path) not in str(caught.value) and "sync.sqlite" not in str(
        caught.value
    )
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_places_not_there_raises_for_a_move_that_cannot_be_read(
    tmp_path: Path,
) -> None:
    run = record_run(
        tmp_path,
        1,
        [model.Action(model.FETCH, 1, "f1", None, "mirror/1/secret\rname", "new")],
    )
    with pytest.raises(upload.UploadError) as caught:
        upload.places_not_there(tmp_path, [run])
    assert "secret" not in str(caught.value)


def test_the_bot_never_calls_places_not_there() -> None:
    """Its result holds names of files, which nothing of the bot may hold."""
    folder = Path(upload.__file__).parent
    naming = {
        file.name
        for file in folder.glob("*.py")
        if "places_not_there" in file.read_text(encoding="utf-8")
    }
    assert naming == {"upload.py"}
    assert "places_not_there" not in (folder / "firing.py").read_text(encoding="utf-8")
