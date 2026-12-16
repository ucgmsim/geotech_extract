"""The upload of a version, and the folder ``latest``, on a made-up rclone."""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.bot import commands, upload
from geotech_extract.bot.settings import ALLOWED_FILES, BotSettings, Limits, Storage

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
NO_WRITING_WORDS = {"sync", "delete", "deletefile", "purge", "move", "rmdir", "rmdirs"}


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
    assert copyto[0][1].endswith(f"{N1}/README.txt")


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
    assert lsf_calls(world) == ["lsf", "copy", "check"]
    assert listing(world / "versions" / NAME) == listing(folder)


def test_resume_still_needs_the_listing_to_work(
    tmp_path: Path, world: Path, storage: Storage
) -> None:
    shutil.rmtree(world / "versions")
    with pytest.raises(upload.UploadError):
        upload.put_up(
            staged_folder(tmp_path), NAME, storage, THE_COMMANDS[0], resume=True
        )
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
