"""A database says which commit of the package built it."""

import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

import geotech_extract
from geotech_extract import provenance
from geotech_extract.times import utc_seconds

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _git(*arguments: str, cwd: Path) -> str:
    done = subprocess.run(
        ["git", *arguments], cwd=cwd, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        pytest.skip("git is not to be had here")
    return done.stdout.strip()


def _repository(folder: Path) -> str:
    """Make a repository with one commit in a folder; give the commit."""
    _git("init", "-q", cwd=folder)
    (folder / "a file").write_text("x")
    _git("add", "a file", cwd=folder)
    _git(
        "-c", "user.name=t", "-c", "user.email=nobody",
        "commit", "-q", "--no-verify", "-m", "one",
        cwd=folder,
    )  # fmt: skip
    return _git("rev-parse", "HEAD", cwd=folder)


def test_a_copy_made_by_git_archive_knows_its_commit(tmp_path: Path) -> None:
    """A build is run from such a copy, which has no history to ask."""
    (tmp_path / ".git_archival.txt").write_text(
        f"node: {COMMIT}\nnode-date: 2026-11-26T16:00:00+13:00\n"
    )

    assert provenance.code_commit(tmp_path) == COMMIT


def test_a_copy_made_by_git_archive_does_not_ask_the_folder_around_it(
    tmp_path: Path,
) -> None:
    """The copy may lie inside a repository that is not the package's."""
    _repository(tmp_path)
    copy = tmp_path / "code"
    copy.mkdir()
    (copy / ".git_archival.txt").write_text(f"node: {COMMIT}\n")

    assert provenance.code_commit(copy) == COMMIT


def test_a_checkout_gives_the_commit_it_is_at(tmp_path: Path) -> None:
    """In a checkout the file of the archive holds what git has yet to fill in."""
    commit = _repository(tmp_path)
    (tmp_path / ".git_archival.txt").write_text("node: $Format:%H$\n")

    assert provenance.code_commit(tmp_path) == commit


def test_this_checkout_gives_its_own_commit() -> None:
    assert provenance.code_commit() == _git("rev-parse", "HEAD", cwd=ROOT)


def test_a_folder_inside_a_repository_of_something_else_is_unknown(
    tmp_path: Path,
) -> None:
    """An installed package may lie in an environment inside a user's own repository."""
    _repository(tmp_path)
    inside = tmp_path / "environment" / "site-packages"
    inside.mkdir(parents=True)

    assert provenance.code_commit(inside) == "unknown"


def test_a_folder_that_no_repository_holds_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(command: list[str], **options: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 128, stdout="", stderr="fatal")

    monkeypatch.setattr(provenance.subprocess, "run", refuse)

    assert provenance.code_commit(tmp_path) == "unknown"


def test_a_machine_without_git_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(command: list[str], **options: object) -> subprocess.CompletedProcess:
        raise FileNotFoundError("git")

    monkeypatch.setattr(provenance.subprocess, "run", missing)

    assert provenance.code_commit(tmp_path) == "unknown"


def test_git_archive_is_told_to_write_the_commit_into_the_copy() -> None:
    """The file is in the repository and marked for git to fill in."""
    # Git is asked first: a copy made by git archive has the file filled in
    # already and no repository to ask, so there the test has no subject.
    marked = _git("check-attr", "export-subst", "--", ".git_archival.txt", cwd=ROOT)
    assert marked.endswith("export-subst: set")
    assert "node: $Format:%H$" in (ROOT / ".git_archival.txt").read_text().splitlines()


def test_a_step_is_stamped_with_the_time_then_the_version_then_the_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(
        provenance, "utc_now", lambda: asked.append("time") or "2026-12-04T01:02:03Z"
    )
    monkeypatch.setattr(
        provenance, "code_commit", lambda: asked.append("commit") or COMMIT
    )

    made = provenance.stamp()

    assert made == provenance.Stamp(
        "2026-12-04T01:02:03Z", geotech_extract.__version__, COMMIT
    )
    assert (made.made_at, made.package_version, made.git_commit) == made
    assert asked == ["time", "commit"]


def test_the_time_now_is_written_in_utc_to_the_second() -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    now = provenance.utc_now()
    after = datetime.now(UTC)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", now)
    assert before.timestamp() <= utc_seconds(now) <= after.timestamp()
