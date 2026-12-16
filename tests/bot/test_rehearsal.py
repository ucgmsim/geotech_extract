"""The rehearsal of the bot: ``python -m tests.bot.rehearsal make`` and ``run``.

A made-up bot is made once for the module (it takes some seconds). Each test
gets a copy of it, with the full paths of its ``bot.toml`` and of the made-up
``rclone`` put right. A firing runs in this process through ``main``; the
steps of a build and ``gex sync status`` run as real child processes.
"""

import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from geotech_extract.bot import memory
from geotech_extract.cli import app
from tests.bot import rehearsal

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

runner = CliRunner()


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Make the made-up bot once, by the command itself."""
    folder = tmp_path_factory.mktemp("rehearsal") / "practice"
    assert rehearsal.main(["make", str(folder)]) == 0
    return folder


@pytest.fixture
def folder(made: Path, tmp_path: Path) -> Path:
    """Give a test a copy of the made-up bot, with its paths put right."""
    copy = tmp_path / "practice"
    shutil.copytree(made, copy, symlinks=True)
    for name in ("bot.toml", "fake-rclone"):
        path = copy / "bot" / name
        path.write_text(
            path.read_text(encoding="utf-8").replace(str(made), str(copy)),
            encoding="utf-8",
        )
    return copy


def toml_of(folder: Path) -> str:
    return str(folder / "bot" / "bot.toml")


def firings(folder: Path) -> int:
    """Count the runs of the sync that the logs of the firings show."""
    return sum(
        log.read_text(encoding="utf-8").count("in this process")
        for log in (folder / "bot" / "log").glob("*.log")
    )


def stored(folder: Path) -> list[str]:
    return sorted(p.name for p in (folder / "storage" / "versions").iterdir())


def test_make_then_a_quiet_firing(folder: Path) -> None:
    assert rehearsal.main(["run", toml_of(folder)]) == 0
    kept = memory.read(folder / "bot")
    assert kept.last_firing is not None and kept.last_firing.exit_status == 0
    assert stored(folder) == []
    assert not (folder / "bot" / "NEEDS_A_PERSON").exists()


def test_a_changed_nzgd_gives_a_version_and_latest(folder: Path) -> None:
    assert rehearsal.main(["run", toml_of(folder), "--nzgd-changed"]) == 0
    names = stored(folder)
    assert "latest" in names and len(names) == 2
    (dated,) = [name for name in names if name != "latest"]
    versions = folder / "storage" / "versions"
    for path in sorted((versions / dated).iterdir()):
        assert (versions / "latest" / path.name).read_bytes() == path.read_bytes()
    result = runner.invoke(app, ["bot", "status", toml_of(folder)])
    assert result.exit_code == 0
    assert dated in result.output


def test_a_broken_nzgd_needs_a_person_and_resume_lets_it_go_on(folder: Path) -> None:
    assert rehearsal.main(["run", toml_of(folder), "--nzgd-broken"]) == 1
    assert (folder / "bot" / "NEEDS_A_PERSON").is_file()
    note = memory.needs_a_person(folder / "bot")
    assert note is not None
    assert note.read is not None
    assert note.read.endswith("the-sync-needs-a-person")
    assert note.state == "waits_for_a_person"
    shown = runner.invoke(app, ["bot", "status", toml_of(folder)]).output
    assert "The package said: Error:" in shown and "safeguard" in shown
    runs = firings(folder)
    assert runs == 1
    assert rehearsal.main(["run", toml_of(folder)]) == 1
    assert firings(folder) == runs
    result = runner.invoke(app, ["bot", "resume", toml_of(folder)])
    assert result.exit_code == 0
    assert not (folder / "bot" / "NEEDS_A_PERSON").exists()
    # The cause is the made-up NZGD, which no person can mend: the person ends
    # the stopped run by hand (it asks NZGD nothing), as the recovery page says.
    ended = runner.invoke(app, ["sync", "run", str(folder / "workspace"), "--abandon"])
    assert ended.exit_code == 0, ended.output
    assert rehearsal.main(["run", toml_of(folder)]) == 0
    assert firings(folder) == runs + 1


def test_the_rehearsal_refuses_a_folder_that_make_did_not_make(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    shutil.copy(folder / "bot" / "bot.toml", other / "bot.toml")
    before = sorted(p.name for p in other.rglob("*"))
    assert rehearsal.main(["run", str(other / "bot.toml")]) == 2
    captured = capsys.readouterr()
    assert len(captured.err.strip().splitlines()) == 1
    assert "never runs on real data" in captured.err
    assert sorted(p.name for p in other.rglob("*")) == before
    # A marker with other words is not the marker that make wrote.
    (other / "practice-folder.txt").write_text("a real folder\n", encoding="utf-8")
    assert rehearsal.main(["run", str(other / "bot.toml")]) == 2


def test_make_refuses_a_folder_that_is_not_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "a file").write_text("x", encoding="utf-8")
    assert rehearsal.main(["make", str(tmp_path / "taken")]) == 1
    assert "Error:" in capsys.readouterr().err
    assert [p.name for p in (tmp_path / "taken").iterdir()] == ["a file"]


def test_the_made_toml_names_only_the_folder_of_the_rehearsal(made: Path) -> None:
    text = (made / "bot" / "bot.toml").read_text(encoding="utf-8")
    assert "days_between_builds = 1" in text
    paths = re.findall(r'"(/[^"]*)"', text)
    assert paths and all(path.startswith(str(made)) for path in paths)
    assert json.loads(json.dumps(paths)) == paths


def _loaded(folder: Path):
    from geotech_extract.bot import settings as bot_settings

    return bot_settings.load(folder / "bot" / "bot.toml")


def test_a_clone_that_passes_the_real_check_gets_the_real_commands(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rehearsal.build, "check_the_code", lambda *_: None)
    loaded = _loaded(folder)
    the_site = rehearsal.site.Site(folder, *rehearsal.site.made_up_nzgd(folder))
    real, disguised = rehearsal.commands_for(loaded, the_site, folder / "x.log")
    assert not disguised
    assert "-c" not in real._gex
    assert "answers the check" not in capsys.readouterr().out


def test_a_clone_that_fails_the_real_check_is_answered_by_the_rehearsal(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rehearsal.build, "check_the_code", lambda *_: "not clean")
    loaded = _loaded(folder)
    the_site = rehearsal.site.Site(folder, *rehearsal.site.made_up_nzgd(folder))
    made_up, disguised = rehearsal.commands_for(loaded, the_site, folder / "x.log")
    assert disguised
    assert "-c" in made_up._gex
    printed = capsys.readouterr().out.strip().splitlines()
    assert len(printed) == 1 and "answers the check of the code itself" in printed[0]


def test_the_rehearsal_has_one_clock_the_real_one(folder: Path) -> None:
    import time

    the_site = rehearsal.site.Site(folder, *rehearsal.site.made_up_nzgd(folder))
    commands, _ = rehearsal.commands_for(_loaded(folder), the_site, folder / "x.log")
    assert abs(commands.now() - time.time()) < 5


def test_the_rehearsal_refuses_a_bot_toml_that_names_another_rclone(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = folder / "bot" / "bot.toml"
    text = path.read_text(encoding="utf-8")
    program = str(folder / "bot" / "fake-rclone")
    assert program in text
    path.write_text(text.replace(program, "/usr/bin/rclone"), encoding="utf-8")
    assert rehearsal.main(["run", str(path)]) == 2
    assert "never runs on real data" in capsys.readouterr().err


def test_the_rehearsal_refuses_a_bot_toml_whose_versions_are_not_the_made_up_ones(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = folder / "bot" / "bot.toml"
    text = path.read_text(encoding="utf-8")
    assert '"made-up:versions"' in text
    path.write_text(
        text.replace('"made-up:versions"', '"some:place"'), encoding="utf-8"
    )
    assert rehearsal.main(["run", str(path)]) == 2
    assert "never runs on real data" in capsys.readouterr().err


@pytest.mark.parametrize(
    "field", ["builds", "last_build_by_hand", "registry_copies", "mirror_copy"]
)
def test_rehearsal_stays_in_its_own_folders(folder: Path, field: str) -> None:
    path = folder / "bot" / "bot.toml"
    if field == "mirror_copy":
        extra = 'mirror_copy = "made-up:backup"\nmirror_copy_through = "20260101T000000Z-3"\n'
        path.write_text(path.read_text() + extra)
    else:
        changed = [
            f'{field} = "{folder.parent / "other"}"'
            if line.startswith(field + " =")
            else line
            for line in path.read_text().splitlines()
        ]
        path.write_text("\n".join(changed))
    assert rehearsal.made_here(path) is None
