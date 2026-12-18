"""A database says which commit of the package built it."""

import re
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

import geotech_extract
from geotech_extract import provenance
from geotech_extract.db import shape
from geotech_extract.times import utc_seconds
from geotech_extract.vs30 import shape as vs30_shape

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


def test_a_checkout_with_a_change_not_committed_says_so(tmp_path: Path) -> None:
    """What ran is not that commit's code: a database must not claim it is."""
    commit = _repository(tmp_path)
    (tmp_path / "a file").write_text("y")

    assert provenance.code_commit(tmp_path) == f"{commit} (uncommitted changes)"


def test_a_change_staged_and_not_committed_is_a_change_too(tmp_path: Path) -> None:
    commit = _repository(tmp_path)
    (tmp_path / "a file").write_text("y")
    _git("add", "a file", cwd=tmp_path)

    assert provenance.code_commit(tmp_path) == f"{commit} (uncommitted changes)"


def test_a_file_that_git_does_not_track_is_no_change(tmp_path: Path) -> None:
    """No code of the package is run from a file that is not committed beside it."""
    commit = _repository(tmp_path)
    (tmp_path / "notes").write_text("x")

    assert provenance.code_commit(tmp_path) == commit


def test_a_checkout_whose_changes_cannot_be_asked_for_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its commit is found, but not whether the code that ran is that commit's."""
    commit = _repository(tmp_path)
    runs = provenance.subprocess.run

    def no_status(command: list[str], **options: object) -> object:
        if "status" in command:
            return subprocess.CompletedProcess(command, 128, stdout="", stderr="no")
        return runs(command, **options)  # ty: ignore[no-matching-overload]

    monkeypatch.setattr(provenance.subprocess, "run", no_status)

    assert provenance.code_commit(tmp_path) == "unknown"
    assert commit != "unknown"


def test_this_checkout_gives_its_own_commit() -> None:
    commit = _git("rev-parse", "HEAD", cwd=ROOT)
    changed = _git("status", "--porcelain", "--untracked-files=no", cwd=ROOT)

    assert provenance.code_commit() == (
        f"{commit} (uncommitted changes)" if changed else commit
    )


def test_the_data_dictionary_says_what_the_mark_of_a_checkout_with_changes_means() -> (
    None
):
    descriptions = [
        column.description
        for table in (
            shape.table("build_info"),
            shape.table("curation_run"),
            *(table for table in vs30_shape.OWN_TABLES if table.name == "vs30_run"),
        )
        for column in table.columns
        if column.name == "git_commit"
    ]

    assert len(descriptions) == 3
    for description in descriptions:
        assert "(uncommitted changes)" in description
        # Since when, by the time of the commit (an id of a commit does not
        # outlive a history that is rewritten), which a database carries;
        # not by package_version, which the environment fixes when installed.
        assert "since its commit of 2026-12-04T21:31Z" in description
        assert "from commit" not in description
        assert "a bare commit older than" in description
        assert "package_version does not tell which" in description
        assert "0.0.1.dev" not in description


def test_the_vs30_file_says_its_own_stamp_is_the_vs30_run_s() -> None:
    """Its build_info is stamped by the Vs30 run, which never carries the build's mark."""
    (estimates,) = [
        table
        for table in vs30_shape.tables_of(vs30_shape.VS30_ESTIMATES)
        if table.name == "build_info"
    ]
    (combined,) = [
        table
        for table in vs30_shape.tables_of(vs30_shape.COMBINED_WITH_VS30)
        if table.name == "build_info"
    ]

    def of_the_commit(table: object) -> str:
        (column,) = [c for c in table.columns if c.name == "git_commit"]  # ty: ignore[missing-attribute]
        return column.description

    assert "the Vs30 run's own stamp" in of_the_commit(estimates)
    assert "(uncommitted changes)" in of_the_commit(estimates)
    assert "(results not made by this commit)" not in of_the_commit(estimates)
    assert "since its commit of 2026-12-04T21:31Z" in of_the_commit(estimates)
    assert "from commit" not in of_the_commit(estimates)
    assert "package_version does not tell which" in of_the_commit(estimates)
    # The combined file's is the build's, as in every database of a build.
    assert of_the_commit(combined) == of_the_commit(shape.table("build_info"))


def test_a_folder_inside_a_repository_of_something_else_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed package may lie in an environment inside a user's own repository."""
    _version(monkeypatch, NO_RELEASE)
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
    _version(monkeypatch, NO_RELEASE)

    assert provenance.code_commit(tmp_path) == "unknown"


def test_a_machine_without_git_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(command: list[str], **options: object) -> subprocess.CompletedProcess:
        raise FileNotFoundError("git")

    monkeypatch.setattr(provenance.subprocess, "run", missing)
    _version(monkeypatch, NO_RELEASE)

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


def test_the_clock_is_read_in_utc_with_its_fraction_of_a_second() -> None:
    before = datetime.now(UTC)
    now = provenance.now()
    after = datetime.now(UTC)
    assert now.utcoffset() == UTC.utcoffset(None)
    assert before <= now <= after


def test_the_time_now_to_the_second_is_one_reading_of_the_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at = datetime(2026, 12, 13, 1, 2, 3, 999999, tzinfo=UTC)
    monkeypatch.setattr(provenance, "now", lambda: at)
    assert provenance.utc_now() == "2026-12-13T01:02:03Z"


def test_a_step_stamped_with_a_reading_of_the_clock_reads_no_clock_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_clock() -> str:
        raise AssertionError("the clock was read again")

    monkeypatch.setattr(provenance, "utc_now", no_clock)
    monkeypatch.setattr(provenance, "now", no_clock)
    monkeypatch.setattr(provenance, "code_commit", lambda: COMMIT)

    made = provenance.stamp(datetime(2026, 12, 13, 1, 2, 3, 999999, tzinfo=UTC))

    assert made == provenance.Stamp(
        "2026-12-13T01:02:03Z", geotech_extract.__version__, COMMIT
    )


def test_a_build_id_is_the_time_its_microseconds_a_random_part_and_the_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[int] = []
    monkeypatch.setattr(
        provenance.secrets, "token_hex", lambda size: asked.append(size) or "a1b2c3d4"
    )

    made = provenance.build_id(datetime(2026, 12, 13, 1, 2, 3, 45, tzinfo=UTC), COMMIT)

    assert made == "2026-12-13T01:02:03Z-000045a1b2c3d4-0123456"
    assert asked == [4]  # four random bytes: eight hexadecimal digits


def test_a_build_id_made_by_the_package_has_the_form_the_guides_give() -> None:
    made = provenance.build_id(provenance.now(), COMMIT)
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z-\d{6}[0-9a-f]{8}-0123456", made
    )
    assert len(made) == 43


def test_two_builds_at_one_instant_and_one_commit_have_two_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two workspaces can begin a build in the same microsecond with the same code."""
    random = iter(["00000001", "00000002"])
    monkeypatch.setattr(provenance.secrets, "token_hex", lambda size: next(random))
    at = datetime(2026, 12, 13, 1, 2, 3, 45, tzinfo=UTC)

    assert provenance.build_id(at, COMMIT) != provenance.build_id(at, COMMIT)


def test_build_ids_sort_as_text_in_the_order_of_their_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registry of ids reads the later of two builds from their ids as text."""
    # The random part of an earlier build is the greater each time: it must
    # not decide.
    random = iter(["ffffffff", "eeeeeeee", "dddddddd", "cccccccc"])
    monkeypatch.setattr(provenance.secrets, "token_hex", lambda size: next(random))
    times = [
        datetime(2026, 12, 13, 1, 2, 3, 5, tzinfo=UTC),
        datetime(2026, 12, 13, 1, 2, 3, 40, tzinfo=UTC),
        datetime(2026, 12, 13, 1, 2, 3, 999999, tzinfo=UTC),
        datetime(2026, 12, 13, 1, 2, 4, 0, tzinfo=UTC),
    ]

    made = [provenance.build_id(at, "f" * 40) for at in times]

    assert made == sorted(made)
    assert len(set(made)) == 4
    # An id of the older form, the time and the commit alone, sorts by its second.
    assert "2026-12-13T01:02:02Z-fffffff" < made[0]
    assert made[-1] < "2026-12-13T01:02:05Z-0000000"


def _no_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make git answer that no repository holds the folder."""

    def refuse(command: list[str], **options: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 128, stdout="", stderr="fatal")

    monkeypatch.setattr(provenance.subprocess, "run", refuse)


NO_RELEASE = "1.2.4.dev3+gabc1234"
"""A version that is no release. A test that expects ``unknown`` sets it: the
version of the environment is a release's where the checkout is at a release's
tag, and the test must give the same answer there."""


def _version(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    """Make the package say a version, whatever the environment holds."""
    monkeypatch.setattr(geotech_extract, "__version__", version)


def test_an_installed_release_is_given_v_and_its_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name of the release's tag: a tag names a commit."""
    _no_repository(monkeypatch)
    _version(monkeypatch, "1.2.3")

    assert provenance.code_commit(tmp_path) == "v1.2.3"


def test_a_pre_release_is_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_repository(monkeypatch)
    _version(monkeypatch, "1.0.0rc1")

    assert provenance.code_commit(tmp_path) == "v1.0.0rc1"


@pytest.mark.parametrize("version", ["1.2.4.dev3+gabc1234", "1.2.3+d20261216", "0.0.0"])
def test_a_version_that_is_no_release_leaves_an_installed_copy_unknown(
    version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A development version, a local part and the fallback of no tag name no tag."""
    _no_repository(monkeypatch)
    _version(monkeypatch, version)

    assert provenance.code_commit(tmp_path) == "unknown"


def test_a_folder_with_a_pyproject_and_no_repository_is_unknown_whatever_the_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unpacked source has the file; its version may be out of date."""
    _no_repository(monkeypatch)
    _version(monkeypatch, "1.2.3")
    (tmp_path / "pyproject.toml").write_text("[project]\n")

    assert provenance.code_commit(tmp_path) == "unknown"


def test_an_installed_release_inside_a_repository_of_something_else_is_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is never given the commit of that repository."""
    commit = _repository(tmp_path)
    inside = tmp_path / "environment" / "site-packages"
    inside.mkdir(parents=True)
    _version(monkeypatch, "1.2.3")

    assert provenance.code_commit(inside) == "v1.2.3"
    assert commit not in provenance.code_commit(inside)


def test_a_checkout_gives_its_commit_even_where_the_version_is_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a checkout the version is fixed when the environment is installed."""
    commit = _repository(tmp_path)
    _version(monkeypatch, "1.2.3")
    assert provenance.code_commit(tmp_path) == commit

    (tmp_path / "a file").write_text("y")
    assert provenance.code_commit(tmp_path) == f"{commit} (uncommitted changes)"


def test_a_checkout_whose_changes_cannot_be_asked_for_is_not_given_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repository(tmp_path)
    _version(monkeypatch, "1.2.3")
    runs = provenance.subprocess.run

    def no_status(command: list[str], **options: object) -> object:
        if "status" in command:
            return subprocess.CompletedProcess(command, 128, stdout="", stderr="no")
        return runs(command, **options)  # ty: ignore[no-matching-overload]

    monkeypatch.setattr(provenance.subprocess, "run", no_status)

    assert provenance.code_commit(tmp_path) == "unknown"


def test_a_copy_made_by_git_archive_gives_its_commit_even_where_the_version_is_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _version(monkeypatch, "1.2.3")
    (tmp_path / ".git_archival.txt").write_text(f"node: {COMMIT}\n")

    assert provenance.code_commit(tmp_path) == COMMIT


def test_a_build_id_of_a_release_ends_with_the_whole_of_v_and_the_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(provenance.secrets, "token_hex", lambda size: "a1b2c3d4")

    made = provenance.build_id(
        datetime(2026, 12, 22, 3, 15, 0, 123456, tzinfo=UTC), "v1.10.12"
    )

    assert made == "2026-12-22T03:15:00Z-123456a1b2c3d4-v1.10.12"


def test_build_ids_of_releases_still_sort_as_text_by_their_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    random = iter(["ffffffff", "eeeeeeee", "dddddddd"])
    monkeypatch.setattr(provenance.secrets, "token_hex", lambda size: next(random))
    times = [
        datetime(2026, 12, 22, 3, 15, 0, 5, tzinfo=UTC),
        datetime(2026, 12, 22, 3, 15, 0, 40, tzinfo=UTC),
        datetime(2026, 12, 22, 3, 15, 1, 0, tzinfo=UTC),
    ]

    made = [provenance.build_id(at, "v1.10.12") for at in times]

    assert made == sorted(made)


def test_a_build_id_made_of_unknown_or_a_hash_ends_as_before() -> None:
    at = datetime(2026, 12, 13, 1, 2, 3, 45, tzinfo=UTC)

    assert provenance.build_id(at, "unknown").endswith("-unknown")
    assert provenance.build_id(at, COMMIT).endswith("-0123456")
    assert provenance.build_id(at, f"{COMMIT} (uncommitted changes)").endswith(
        "-0123456"
    )


def test_two_releases_are_other_code_one_release_twice_is_not() -> None:
    assert provenance.of_other_code("v1.0.0", "v1.1.0")
    assert not provenance.of_other_code("v1.0.0", "v1.0.0")


def test_a_release_and_a_hash_are_other_code() -> None:
    assert provenance.of_other_code("v1.0.0", COMMIT)
    assert provenance.of_other_code(COMMIT, "v1.0.0")


def test_a_release_takes_the_mark_of_other_results_as_a_hash_does() -> None:
    assert (
        provenance.with_mark("v1.0.0", provenance.OTHER_RESULTS)
        == "v1.0.0 (results not made by this commit)"
    )


def test_the_data_dictionary_says_what_v_and_a_version_in_git_commit_means() -> None:
    descriptions = [
        column.description
        for table in (
            shape.table("build_info"),
            shape.table("curation_run"),
            *(table for table in vs30_shape.OWN_TABLES if table.name == "vs30_run"),
            *(
                table
                for built in (vs30_shape.VS30_ESTIMATES, vs30_shape.COMBINED_WITH_VS30)
                for table in vs30_shape.tables_of(built)
                if table.name == "build_info"
            ),
        )
        for column in table.columns
        if column.name == "git_commit"
    ]

    assert len(descriptions) == 5
    for description in descriptions:
        assert "installed release" in description
        assert "v and its version" in description
        assert "tag" in description


def test_uv_installs_the_package_again_when_the_commit_or_the_tags_change() -> None:
    """Else uv sync leaves the version, which each database stores, at an older commit.

    The version is worked out from git when the package is installed. uv
    installs the package again only when one of its cache keys changed, and
    by itself it looks at ``pyproject.toml`` alone.
    """
    project = Path(provenance.__file__).parents[1] / "pyproject.toml"

    keys = tomllib.loads(project.read_text())["tool"]["uv"]["cache-keys"]

    assert {"git": {"commit": True, "tags": True}} in keys
    assert {"file": "pyproject.toml"} in keys
