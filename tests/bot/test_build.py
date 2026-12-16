"""The bot's build: when one is due, the steps, and the checks of the result.

Every record is made up (``tests/bot/site.py``). A real build is made once for
the module (the fixture ``built``); the tests of the checks work on copies of
its ``databases/`` folder. ``InProcess`` gives the real steps through typer's
``CliRunner``; a test scripts what ``git``, ``uv`` and ``gex --version`` say,
and can make a named step fail.
"""

import json
import shutil
import sqlite3
import stat
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from geotech_extract import provenance
from geotech_extract.bot import build, words
from geotech_extract.bot.commands import REFUSED_OPTIONS, STEPS, errors_in
from geotech_extract.bot.settings import BotSettings, Limits
from geotech_extract.cli import app
from geotech_extract.db import schema
from geotech_extract.times import utc_text
from tests.bot import site

pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

FILES = (
    "curated.db",
    "site_context.db",
    "vs30_estimates.db",
    "combined.db",
    "combined_with_vs30.db",
)
TODAY = "2026-12-17"
CLONE = Path("/made/up/clone")
STATUS = ("git", "-C", str(CLONE), "status", "--porcelain")
DESCRIBE = ("git", "-C", str(CLONE), "describe", "--tags", "--exact-match")
SYNC_CHECK = (
    "uv",
    "--directory",
    str(CLONE),
    "sync",
    "--check",
    "--frozen",
    "--all-extras",
    "--dev",
)
LAST_UPLOAD = utc_text(site.FIRST_RUN)
LIMITS = Limits()
COMMIT = "5" * 40
"""The commit that the builds of this module say they were made by."""


@dataclass
class InProcess:
    """The commands of the bot: the real steps, in this process, on a made-up site.

    Attributes
    ----------
    dry : bool
        Record a step and give 0, and run nothing.
    fail : dict[str, str]
        Steps that fail, each with the text it printed. They run nothing.
    outside_answers : dict[tuple[str, ...], tuple[int, str]]
        What ``outside`` answers to a line. Every line of a good clone is there.
    version : tuple[int, str]
        What ``gex --version`` answers.
    scripted : Callable or None
        Called first by ``output`` with the name and arguments; an answer
        (not None) is used instead of running the command.
    sync_workspace : Path or None
        The workspace of the made-up sync, for ``status``.
    """

    dry: bool = False
    fail: dict[str, str] = field(default_factory=dict)
    outside_answers: dict[tuple[str, ...], tuple[int, str]] = field(
        default_factory=lambda: {
            STATUS: (0, ""),
            DESCRIBE: (0, "v1.0.0\n"),
            SYNC_CHECK: (0, ""),
        }
    )
    version: tuple[int, str] = (0, "1.0.0\n")
    scripted: Callable[..., tuple[int, str] | None] | None = None
    sync_workspace: Path | None = None
    steps: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    outside_calls: list[tuple[str, ...]] = field(default_factory=list)
    _text: str = ""
    told_to_stop: bool = False

    def status(self) -> dict[str, Any]:
        assert self.sync_workspace is not None
        result = CliRunner().invoke(
            app, ["sync", "status", str(self.sync_workspace), "--json"]
        )
        import json

        return json.loads(result.stdout)

    def sync_run(self) -> int:
        raise AssertionError("no test starts a real sync through the commands")

    def step(self, name: str, workspace: Path, *options: str) -> int:
        assert name in STEPS
        assert not set(REFUSED_OPTIONS) & set(options)
        self.steps.append((name, options))
        if name in self.fail:
            self._text = self.fail[name]
            return 3
        if self.dry:
            self._text = ""
            return 0
        result = CliRunner().invoke(app, [name, str(workspace), *options])
        self._text = result.output
        return result.exit_code

    def output(self, name: str, *arguments: str) -> tuple[int, str]:
        if name == "--version":
            return self.version
        if self.scripted is not None:
            answer = self.scripted(name, *arguments)
            if answer is not None:
                return answer
        result = CliRunner().invoke(app, [name, *arguments])
        return result.exit_code, result.stdout

    def outside(self, program: str, *arguments: str) -> tuple[int, str]:
        line = (program, *arguments)
        self.outside_calls.append(line)
        return self.outside_answers.get(line, (127, ""))

    def errors_of_last_child(self) -> tuple[str, ...]:
        return errors_in(self._text)

    def free_bytes(self, folder: Path) -> int:
        return 10**12

    def now(self) -> float:
        return site.DAY_AFTER

    def sleep(self, seconds: float) -> None:
        pass


def settings_in(folder: Path, last: Path, sync: Path | None = None) -> BotSettings:
    return BotSettings(
        folder=folder / "bot",
        sync_workspace=sync or folder / "workspace",
        builds=folder / "builds",
        last_build_by_hand=last,
        registry_copies=folder / "copies",
        limits=LIMITS,
        storage=None,
    )


@dataclass
class Built:
    """A whole build on the made-up site, and what it was made from."""

    site: site.Site
    last: Path
    workspace: Path
    commands: InProcess
    commit: str

    @property
    def databases(self) -> Path:
        return self.workspace / "databases"


@pytest.fixture(scope="module", autouse=True)
def _a_clean_commit() -> Iterator[None]:
    """Let every build of the module be made by one clean commit.

    The tree of a test run may hold changes that are not committed, and then
    the databases would not all name the same commit. In the bot's own clone
    the check of the code has made sure that the tree is clean.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(provenance, "code_commit", lambda root=None: COMMIT)
        yield


@pytest.fixture(scope="module")
def built(made_site: site.Site, tmp_path_factory: pytest.TempPathFactory) -> Built:
    """Sync once more on a copy of the site, and build all five databases."""
    copied = made_site.copy(tmp_path_factory.mktemp("built") / "site")
    copied.change(site.DAY_AFTER)
    assert copied.run_once(site.DAY_AFTER) == 0
    commands = InProcess(sync_workspace=copied.sync.root)
    last = copied.last_build.root
    workspace = build.new_workspace(
        settings_in(copied.folder, last, copied.sync.root), last, commands, today=TODAY
    )
    assert build.build(workspace, commands, FILES) is None
    return Built(copied, last, workspace, commands, COMMIT)


@pytest.fixture(scope="module")
def trial(built: Built) -> Path:
    """Build again with a registry of ids begun anew: no id of the last build is kept.

    The made-up root's data never had this registry, so ``--first-build`` is
    right here, and only here. It is given through ``CliRunner``, never
    through the commands of the bot, which refuse it.
    """
    commands = InProcess()
    settings = settings_in(built.site.folder, built.last, built.site.sync.root)
    workspace = build.new_workspace(settings, built.last, commands, today="trial")
    config = workspace / "config.toml"
    config.write_text(
        config.read_text().replace(
            'name = "nzgd"', 'name = "nzgd"\nid_registry = "../../trial_registry.db"'
        )
    )
    for name, options in (
        ("index", ()),
        ("extract", ()),
        ("build-db", ("--first-build",)),
        ("curate", ()),
    ):
        result = CliRunner().invoke(app, [name, str(workspace), *options])
        assert result.exit_code == 0, result.output
    return workspace


def checked(
    workspace: Path,
    last: Path,
    commands: InProcess,
    *,
    commit: str,
    files: Sequence[str] = FILES,
) -> build.Checked:
    return build.check_the_build(
        workspace, last, commands, clone_commit=commit, files=files
    )


@pytest.fixture
def copy_of_built(built: Built, tmp_path: Path) -> Path:
    """A workspace of its own that holds a copy of the built databases."""
    workspace = tmp_path / "copy"
    shutil.copytree(built.databases, workspace / "databases")
    return workspace


# ---- is_due ----------------------------------------------------------------


def _status(of: site.Site) -> dict[str, Any]:
    return InProcess(sync_workspace=of.sync.root).status()


def test_no_build_is_due_while_the_mirror_stands(made_site: site.Site) -> None:
    due, why = build.is_due(
        _status(made_site),
        made_site.last_build.root,
        last_uploaded_at=None,
        limits=LIMITS,
        now=site.DAY_AFTER,
    )
    assert not due
    assert "mirror has not changed" in why


def test_a_build_is_due_once_a_run_moved_a_file(built: Built) -> None:
    due, why = build.is_due(
        _status(built.site),
        built.last,
        last_uploaded_at=None,
        limits=LIMITS,
        now=site.DAY_AFTER,
    )
    assert due
    assert "run 2" in why
    assert "run 1" in why
    assert str(built.site.folder) not in why


def test_a_build_is_due_when_only_the_catalog_changed(made_site: site.Site) -> None:
    status = _status(made_site)
    status["mirror"]["catalog_sha256"] = "0" * 64
    due, why = build.is_due(
        status,
        made_site.last_build.root,
        last_uploaded_at=None,
        limits=LIMITS,
        now=site.DAY_AFTER,
    )
    assert due
    assert "catalog" in why


def test_a_build_is_due_when_only_the_last_run_that_moved_changed(
    built: Built,
) -> None:
    # The catalog is the statement's own; only the run differs.
    status = _status(built.site)
    statement = json.loads(
        (built.last / "results" / "statements" / "index.json").read_text()
    )
    status["mirror"]["catalog_sha256"] = statement["catalog"]["sha256"]
    due, why = build.is_due(
        status, built.last, last_uploaded_at=None, limits=LIMITS, now=site.DAY_AFTER
    )
    assert due
    assert "run 2" in why
    assert "catalog" not in why


@pytest.mark.parametrize("missing", ["mirror", "last_run_that_moved", "catalog_sha256"])
def test_a_mirror_that_status_did_not_read_is_not_judged(
    made_site: site.Site, missing: str
) -> None:
    status = _status(made_site)
    if missing == "mirror":
        status["mirror"] = None
    else:
        status["mirror"][missing] = None
    with pytest.raises(build.BuildError, match="mirror"):
        build.is_due(
            status,
            made_site.last_build.root,
            last_uploaded_at=None,
            limits=LIMITS,
            now=site.DAY_AFTER,
        )


def test_no_build_is_due_before_28_days(made_site: site.Site) -> None:
    status = _status(made_site)
    status["mirror"]["catalog_sha256"] = "0" * 64
    last = made_site.last_build.root
    days = 24 * 3600.0
    for age, expected in ((27.5, False), (28, True), (40, True)):
        due, why = build.is_due(
            status,
            last,
            last_uploaded_at=LAST_UPLOAD,
            limits=LIMITS,
            now=site.FIRST_RUN + age * days,
        )
        assert due is expected, (age, why)
    due, why = build.is_due(
        status,
        last,
        last_uploaded_at=LAST_UPLOAD,
        limits=LIMITS,
        now=site.FIRST_RUN + 27.5 * days,
    )
    assert "27 days" in why
    assert "28 days" in why


def test_the_two_sides_must_both_hold(made_site: site.Site) -> None:
    # The mirror stands, and the last upload is old: still no build.
    due, _ = build.is_due(
        _status(made_site),
        made_site.last_build.root,
        last_uploaded_at=LAST_UPLOAD,
        limits=LIMITS,
        now=site.FIRST_RUN + 400 * 24 * 3600.0,
    )
    assert not due


@pytest.mark.parametrize("damage", ["missing", "not json", "no source"])
def test_a_statement_that_cannot_be_read_raises(
    tmp_path: Path, damage: str, made_site: site.Site
) -> None:
    statements = tmp_path / "results" / "statements"
    statements.mkdir(parents=True)
    if damage == "not json":
        (statements / "index.json").write_text("{")
    if damage == "no source":
        (statements / "index.json").write_text('{"catalog": {"sha256": "x"}}')
    with pytest.raises(build.BuildError, match="index.json"):
        build.is_due(
            _status(made_site),
            tmp_path,
            last_uploaded_at=None,
            limits=LIMITS,
            now=1.0,
        )


def test_a_status_with_no_mirror_or_a_bad_upload_time_raises(
    made_site: site.Site,
) -> None:
    last = made_site.last_build.root
    with pytest.raises(build.BuildError, match="mirror"):
        build.is_due({"error": {}}, last, last_uploaded_at=None, limits=LIMITS, now=1.0)
    status = _status(made_site)
    status["mirror"]["catalog_sha256"] = "0" * 64
    with pytest.raises(build.BuildError, match="upload"):
        build.is_due(status, last, last_uploaded_at="soon", limits=LIMITS, now=1.0)


# ---- check_the_code --------------------------------------------------------


def test_a_good_clone_passes_the_code_check_with_the_four_lines() -> None:
    commands = InProcess()
    assert build.check_the_code(commands, CLONE) is None
    assert commands.outside_calls == [STATUS, DESCRIBE, SYNC_CHECK]


def test_the_code_check_refuses_a_clone_with_a_change() -> None:
    commands = InProcess()
    commands.outside_answers[STATUS] = (0, " M geotech_extract/cli.py\n")
    assert "not a clean checkout" in str(build.check_the_code(commands, CLONE))
    commands.outside_answers[STATUS] = (128, "")
    assert "not a clean checkout" in str(build.check_the_code(commands, CLONE))


@pytest.mark.parametrize("answer", [(128, ""), (0, "v1.0.0-3-gabc\n"), (0, "1.0.0\n")])
def test_the_code_check_refuses_a_clone_not_at_a_tag(answer: tuple[int, str]) -> None:
    commands = InProcess()
    commands.outside_answers[DESCRIBE] = answer
    assert "not at a release tag" in str(build.check_the_code(commands, CLONE))


@pytest.mark.parametrize(
    "answer", [(0, "1.0.1\n"), (0, "1.0.0\nextra\n"), (1, "1.0.0\n"), (0, "")]
)
def test_the_code_check_refuses_a_version_that_is_not_the_tags(
    answer: tuple[int, str],
) -> None:
    commands = InProcess(version=answer)
    assert "does not print the version 1.0.0" in str(
        build.check_the_code(commands, CLONE)
    )


def test_the_code_check_refuses_an_environment_that_is_not_the_locks() -> None:
    commands = InProcess()
    commands.outside_answers[SYNC_CHECK] = (1, "")
    assert "lock file" in str(build.check_the_code(commands, CLONE))


def test_the_first_check_that_fails_gives_its_sentence() -> None:
    commands = InProcess(version=(0, "9.9.9\n"))
    commands.outside_answers[SYNC_CHECK] = (1, "")
    commands.outside_answers[DESCRIBE] = (1, "")
    assert "not at a release tag" in str(build.check_the_code(commands, CLONE))
    assert SYNC_CHECK not in commands.outside_calls


# ---- new_workspace ---------------------------------------------------------


def _snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(path): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _settings_of(copied: site.Site) -> BotSettings:
    return settings_in(copied.folder, copied.last_build.root, copied.sync.root)


def test_the_new_workspace_copies_the_two_files_and_never_writes_in_the_last(
    copied_site: site.Site,
) -> None:
    last = copied_site.last_build.root
    before = _snapshot(last)
    commands = InProcess()
    workspace = build.new_workspace(
        _settings_of(copied_site), last, commands, today=TODAY
    )
    assert workspace == copied_site.folder / "builds" / TODAY
    for name in ("config.toml", "location_assignments.csv.gz"):
        assert (workspace / name).read_bytes() == (last / name).read_bytes()
    assert commands.steps == [("init", ())]
    assert (workspace / "logs").is_dir()  # gex init ran
    assert _snapshot(last) == before


def test_a_second_build_of_a_day_gets_a_letter(copied_site: site.Site) -> None:
    last = copied_site.last_build.root
    commands = InProcess(dry=True)
    settings = _settings_of(copied_site)
    names = [
        build.new_workspace(settings, last, commands, today=TODAY).name
        for _ in range(3)
    ]
    assert names == [TODAY, f"{TODAY}b", f"{TODAY}c"]


def test_a_missing_file_of_the_last_build_raises_and_makes_nothing(
    copied_site: site.Site, tmp_path: Path
) -> None:
    last = tmp_path / "last"
    last.mkdir()
    shutil.copy(copied_site.last_build.root / "config.toml", last)
    with pytest.raises(build.BuildError, match="location_assignments"):
        build.new_workspace(
            _settings_of(copied_site), last, InProcess(dry=True), today=TODAY
        )
    assert not (copied_site.folder / "builds" / TODAY).exists()


def test_an_init_that_fails_raises(copied_site: site.Site) -> None:
    last = copied_site.last_build.root
    commands = InProcess(fail={"init": "Error: no\n"})
    with pytest.raises(build.BuildError, match="init.*status 3"):
        build.new_workspace(_settings_of(copied_site), last, commands, today=TODAY)


def _last_with(copied: site.Site, tmp_path: Path, old: str, new: str) -> Path:
    """Make a ``last`` whose configuration says ``new`` where the real one says ``old``."""
    last = tmp_path / "other_last"
    last.mkdir()
    real = copied.last_build.root
    text = (real / "config.toml").read_text()
    assert old in text
    (last / "config.toml").write_text(text.replace(old, new))
    shutil.copy(real / "location_assignments.csv.gz", last)
    return last


@pytest.mark.parametrize(
    ("old", "new", "setting"),
    [
        ('name = "nzgd"', 'name = "another"', "source.name"),
        ('root = "../../data"', 'root = "../../other_root"', "source.root"),
        (
            'name = "nzgd"',
            'name = "nzgd"\nid_registry = "../../copy_of_registry.db"',
            "source.id_registry",
        ),
        (
            'name = "nzgd"',
            'name = "nzgd"\nfiles_dir = "../../data/nzgd/mirror"',
            "source.files_dir",
        ),
        (
            'name = "nzgd"',
            'name = "nzgd"\ninvestigation_catalog = "../../catalog.csv.gz"',
            "source.investigation_catalog",
        ),
        ('name = "nzgd"', "name = ", "configuration of the new workspace"),
    ],
)
def test_a_last_build_whose_configuration_leads_elsewhere_is_refused(
    copied_site: site.Site, tmp_path: Path, old: str, new: str, setting: str
) -> None:
    # A relative root is read from the new workspace, which may sit at a
    # depth that the last build did not: it can lead to another folder.
    (copied_site.folder / "other_root").mkdir()
    last = _last_with(copied_site, tmp_path, old, new)
    with pytest.raises(
        build.BuildError, match="mend the configuration of the last"
    ) as found:
        build.new_workspace(
            _settings_of(copied_site), last, InProcess(dry=True), today=TODAY
        )
    assert setting in str(found.value)
    # The bot deletes nothing: the new folder stays as it is.
    assert (copied_site.folder / "builds" / TODAY).is_dir()


def test_a_sync_that_sets_its_own_registry_is_refused(
    copied_site: site.Site,
) -> None:
    config = copied_site.sync.config_path
    config.write_text(
        config.read_text().replace(
            'name = "nzgd"', 'name = "nzgd"\nid_registry = "../elsewhere.db"'
        )
    )
    with pytest.raises(build.BuildError, match="source.id_registry") as found:
        build.new_workspace(
            _settings_of(copied_site),
            copied_site.last_build.root,
            InProcess(dry=True),
            today=TODAY,
        )
    assert "sync" in str(found.value)
    assert "mend the configuration of the last build" not in str(found.value)
    # The registry of the sync's folder is found by its layout, never by a setting.
    assert (
        build.registry_of(_settings_of(copied_site)).resolve()
        == (copied_site.root / "nzgd" / "state" / "id_registry.db").resolve()
    )


def test_a_configuration_of_the_sync_that_cannot_be_read_does_not_blame_the_last(
    copied_site: site.Site,
) -> None:
    copied_site.sync.config_path.write_text("not [valid")
    with pytest.raises(build.BuildError) as found:
        build.new_workspace(
            _settings_of(copied_site),
            copied_site.last_build.root,
            InProcess(dry=True),
            today=TODAY,
        )
    assert "configuration of the sync's workspace" in str(found.value)
    assert "mend the configuration of the last build" not in str(found.value)


def test_a_root_that_names_no_folder_is_refused(
    copied_site: site.Site, tmp_path: Path
) -> None:
    last = _last_with(
        copied_site, tmp_path, 'root = "../../data"', 'root = "../../../nothing"'
    )
    with pytest.raises(build.BuildError, match="source.root"):
        build.new_workspace(
            _settings_of(copied_site), last, InProcess(dry=True), today=TODAY
        )


def test_the_registry_of_the_sync_is_found_by_the_packages_own_rule(
    copied_site: site.Site,
) -> None:
    found = build.registry_of(_settings_of(copied_site))
    assert (
        found.resolve()
        == (copied_site.root / "nzgd" / "state" / "id_registry.db").resolve()
    )


# ---- build -----------------------------------------------------------------


def test_the_steps_are_given_in_the_recipes_order_with_no_other_option() -> None:
    commands = InProcess(dry=True)
    assert build.build(CLONE, commands, FILES) is None
    assert commands.steps == [
        ("index", ()),
        ("extract", ()),
        ("build-db", ()),
        ("curate", ()),
        ("summary", ()),
        ("vs30", ()),
        ("combine", ()),
        ("combine", ("--with-vs30",)),
    ]


def test_combine_is_given_only_for_a_combined_file() -> None:
    commands = InProcess(dry=True)
    build.build(CLONE, commands, ("curated.db", "site_context.db"))
    assert [name for name, _ in commands.steps] == [
        "index",
        "extract",
        "build-db",
        "curate",
        "summary",
        "vs30",
    ]
    commands = InProcess(dry=True)
    build.build(CLONE, commands, ("curated.db", "combined_with_vs30.db"))
    assert commands.steps[-2:] == [("vs30", ()), ("combine", ("--with-vs30",))]


def test_a_step_that_fails_ends_the_build(tmp_path: Path) -> None:
    refusal = (
        "WARNING pdfminer cannot read mirror/12/Smith family.pdf\n"
        "Error: the plan is too large\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1\n'
        "geotech_extract.config.ConfigError: names mirror/12/Smith family.pdf\n"
    )
    commands = InProcess(dry=True, fail={"extract": refusal})
    said = build.build(CLONE, commands, FILES)
    assert said is not None
    assert said.splitlines()[0] == "the step extract ended with status 3"
    assert "Error: the plan is too large" in said
    assert "a Traceback: see the log (geotech_extract.config.ConfigError)" in said
    assert "Smith" not in said
    assert "pdfminer" not in said
    assert [name for name, _ in commands.steps] == ["index", "extract"]


def test_the_note_of_a_failed_step_goes_through_words_safe() -> None:
    commands = InProcess(dry=True, fail={"curate": "Error: see mirror/1/Jones.xlsx\n"})
    said = build.build(CLONE, commands, FILES)
    assert said is not None
    assert words.KEPT_BACK in said
    assert "Jones" not in said


# ---- check_the_build -------------------------------------------------------


def test_a_whole_build_passes_its_checks(built: Built) -> None:
    assert [name for name, _ in built.commands.steps] == [
        "init",
        "index",
        "extract",
        "build-db",
        "curate",
        "summary",
        "vs30",
        "combine",
        "combine",
    ]
    for name in (*FILES, "as_extracted.db"):
        assert (built.databases / name).is_file()
    result = checked(built.workspace, built.last, built.commands, commit=built.commit)
    assert result.good, result.why
    assert result.why is None
    counts = result.facts["counts"]
    assert set(counts) == set(build.TABLES)
    assert counts["cpt"] >= 1
    lines = result.facts["compare_lines"]
    assert isinstance(lines, list)
    assert 0 < len(lines) <= build.MAX_COMPARE_LINES


def test_the_compare_lines_are_cut_and_made_safe(built: Built) -> None:
    def script(name: str, *arguments: str) -> tuple[int, str] | None:
        if name == "compare" and "--ids-only" not in arguments:
            lines = [f"line {number}" for number in range(100)]
            lines[3] = "changed mirror/12/Smith family.pdf"
            return 1, "\n".join(lines)
        return None

    commands = InProcess(scripted=script)
    result = checked(built.workspace, built.last, commands, commit=built.commit)
    assert result.good, result.why
    lines = result.facts["compare_lines"]
    assert len(lines) == build.MAX_COMPARE_LINES
    assert words.KEPT_BACK in lines
    assert "Smith" not in "".join(lines)


def test_a_file_that_is_not_there_fails_the_check(
    built: Built, copy_of_built: Path
) -> None:
    (copy_of_built / "databases" / "combined.db").unlink()
    result = checked(copy_of_built, built.last, built.commands, commit=built.commit)
    assert not result.good
    assert result.why is not None
    assert "combined.db is not there" in result.why
    (copy_of_built / "databases" / "as_extracted.db").unlink()
    result = checked(
        copy_of_built,
        built.last,
        built.commands,
        commit=built.commit,
        files=("curated.db",),
    )
    assert not result.good
    assert result.why is not None
    assert "as_extracted.db is not there" in result.why


def test_a_build_of_another_commit_fails_the_check(
    built: Built, copy_of_built: Path
) -> None:
    result = checked(copy_of_built, built.last, built.commands, commit="0" * 40)
    assert not result.good
    assert result.why is not None
    assert "not built by the bot's commit" in result.why
    # One database of another commit is enough, also as_extracted.db.
    connection = sqlite3.connect(copy_of_built / "databases" / "as_extracted.db")
    connection.execute("UPDATE build_info SET git_commit = 'other'")
    connection.commit()
    connection.close()
    result = checked(copy_of_built, built.last, built.commands, commit=built.commit)
    assert not result.good
    assert result.why is not None
    assert "as_extracted.db" in result.why
    # The commit is compared whole: a mark after it is another commit.
    connection = sqlite3.connect(copy_of_built / "databases" / "as_extracted.db")
    connection.execute("UPDATE build_info SET git_commit = ?", (built.commit,))
    connection.commit()
    connection.close()
    connection = sqlite3.connect(copy_of_built / "databases" / "curated.db")
    connection.execute(
        "UPDATE build_info SET git_commit = ?", (f"{COMMIT} (uncommitted changes)",)
    )
    connection.commit()
    connection.close()
    result = checked(copy_of_built, built.last, built.commands, commit=built.commit)
    assert not result.good
    assert result.why is not None
    assert "curated.db" in result.why


def test_a_clone_commit_that_is_not_a_full_hash_is_refused(
    built: Built,
) -> None:
    for commit in ("unknown", "v1.0.0", "a" * 39, "A" * 40, COMMIT + " (x)", ""):
        with pytest.raises(ValueError, match="clone_commit"):
            checked(built.workspace, built.last, built.commands, commit=commit)


def test_an_id_not_kept_fails_the_check(built: Built, trial: Path) -> None:
    result = checked(
        trial,
        built.last,
        built.commands,
        commit=built.commit,
        files=("curated.db", "site_context.db"),
    )
    assert not result.good
    assert result.why is not None
    assert "does not keep" in result.why
    assert "ids of the last build" in result.why
    assert result.facts == {}


def test_a_compare_of_the_ids_that_cannot_run_fails_the_check(
    built: Built, copy_of_built: Path
) -> None:
    def script(name: str, *arguments: str) -> tuple[int, str] | None:
        if "--ids-only" in arguments:
            return 2, ""
        return None

    result = checked(
        copy_of_built,
        built.last,
        InProcess(scripted=script),
        commit=built.commit,
    )
    assert not result.good
    assert result.why is not None
    assert "status 2" in result.why


def test_a_compare_of_the_ids_with_status_1_fails_even_with_no_id_lost(
    built: Built, copy_of_built: Path
) -> None:
    def script(name: str, *arguments: str) -> tuple[int, str] | None:
        if "--ids-only" in arguments:
            return 1, "ids of A that B does not keep: 0 of 18\n"
        return None

    result = checked(
        copy_of_built, built.last, InProcess(scripted=script), commit=built.commit
    )
    assert not result.good
    assert result.why is not None
    assert "status 1" in result.why


def test_a_line_of_the_ids_that_cannot_be_read_fails_the_check(
    built: Built, copy_of_built: Path
) -> None:
    def script(name: str, *arguments: str) -> tuple[int, str] | None:
        if "--ids-only" in arguments:
            return 0, "ids of A that B keeps: many\n"
        return None

    result = checked(
        copy_of_built, built.last, InProcess(scripted=script), commit=built.commit
    )
    assert not result.good
    assert result.why is not None
    assert "was not found" in result.why


def _damage(path: Path) -> None:
    """Break one page of a database so that it still opens but is not sound.

    Tries the pages from the last to the first, and keeps the first damage
    after which ``build_info`` can be read and ``quick_check`` is not ``ok``.
    """
    original = path.read_bytes()
    connection = sqlite3.connect(path)
    (size,) = connection.execute("PRAGMA page_size").fetchone()
    connection.close()
    for page in range(len(original) // size - 1, 0, -1):
        broken = bytearray(original)
        start = page * size
        broken[start : start + 24] = b"\xff" * 24
        path.write_bytes(bytes(broken))
        try:
            schema.read_build_info(path)
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            answer = connection.execute("PRAGMA quick_check").fetchall()
            connection.close()
        except sqlite3.Error:
            continue
        if answer != [("ok",)]:
            return
    raise AssertionError("no page could be damaged so that only quick_check sees it")


def test_a_damaged_database_fails_the_check(built: Built, copy_of_built: Path) -> None:
    _damage(copy_of_built / "databases" / "curated.db")
    result = checked(
        copy_of_built,
        built.last,
        built.commands,
        commit=built.commit,
        files=("curated.db", "site_context.db"),
    )
    assert not result.good
    assert result.why is not None
    assert "curated.db" in result.why
    assert "quick_check" in result.why or "damaged" in result.why


def test_the_quick_check_is_given_a_connection_opened_read_only(
    built: Built, copy_of_built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[str] = []
    real = sqlite3.connect

    def connect(database: str | Path, *arguments: Any, **keywords: Any):
        given.append(str(database))
        return real(database, *arguments, **keywords)

    monkeypatch.setattr(build.sqlite3, "connect", connect)
    result = checked(
        copy_of_built,
        built.last,
        built.commands,
        commit=built.commit,
        files=("curated.db",),
    )
    assert result.good, result.why
    uris = [name for name in given if "curated.db" in name]
    assert uris
    assert all(name.startswith("file:") and "mode=ro" in name for name in uris)


def test_the_quick_check_runs_on_a_connection_that_cannot_write(
    built: Built, tmp_path: Path
) -> None:
    folder = tmp_path / "ro"
    shutil.copytree(built.databases, folder)
    before = (folder / "curated.db").read_bytes()
    assert build._quick_check(folder / "curated.db") == [("ok",)]
    assert (folder / "curated.db").read_bytes() == before
    with pytest.raises(sqlite3.OperationalError):
        connection = sqlite3.connect(f"file:{folder / 'curated.db'}?mode=ro", uri=True)
        connection.execute("DELETE FROM record")


def test_a_fall_of_rows_fails_the_check(built: Built, copy_of_built: Path) -> None:
    connection = sqlite3.connect(copy_of_built / "databases" / "curated.db")
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("DELETE FROM borehole")
    connection.commit()
    connection.close()
    result = checked(
        copy_of_built,
        built.last,
        built.commands,
        commit=built.commit,
        files=("curated.db", "site_context.db"),
    )
    assert not result.good
    assert result.why is not None
    assert "borehole" in result.why
    assert "1 in 100" in result.why


@pytest.mark.parametrize(
    ("before", "after", "good"),
    [(0, 0, True), (100, 99, True), (100, 98, False), (100, 500, True), (1, 0, False)],
)
def test_the_fall_that_is_allowed_is_1_in_100(
    built: Built,
    monkeypatch: pytest.MonkeyPatch,
    before: int,
    after: int,
    good: bool,
) -> None:
    def counted(databases: Path) -> dict[str, int]:
        return dict.fromkeys(
            build.TABLES, before if databases.parent == built.last else after
        )

    monkeypatch.setattr(build, "_count_rows", counted)
    result = checked(built.workspace, built.last, built.commands, commit=built.commit)
    assert result.good is good, result.why


def test_a_compare_of_the_curated_databases_that_cannot_run_fails_the_check(
    built: Built,
) -> None:
    def script(name: str, *arguments: str) -> tuple[int, str] | None:
        if name == "compare" and "--ids-only" not in arguments:
            return 2, ""
        return None

    result = checked(
        built.workspace,
        built.last,
        InProcess(scripted=script),
        commit=built.commit,
    )
    assert not result.good
    assert result.why is not None
    assert "curated.db" in result.why
    assert "status 2" in result.why


# ---- keep_a_copy_of_the_registry ---------------------------------------------


def _registry(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE id_registry (id INTEGER PRIMARY KEY, kind TEXT)")
    connection.executemany(
        "INSERT INTO id_registry VALUES (?, ?)", [(1, "cpt"), (2, "borehole")]
    )
    connection.commit()
    connection.close()
    return path


def test_the_registry_copy_is_read_only_and_never_written_over(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path / "id_registry.db")
    settings = settings_in(tmp_path, tmp_path)
    kept = build.keep_a_copy_of_the_registry(settings, registry, today=TODAY)
    assert kept == tmp_path / "copies" / f"id_registry_{TODAY}.db"
    assert not kept.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    connection = sqlite3.connect(f"file:{kept}?mode=ro", uri=True)
    assert connection.execute("SELECT id, kind FROM id_registry").fetchall() == [
        (1, "cpt"),
        (2, "borehole"),
    ]
    connection.close()
    # The registry has grown; the copy of the day stays as it was.
    connection = sqlite3.connect(registry)
    connection.execute("INSERT INTO id_registry VALUES (3, 'cpt')")
    connection.commit()
    connection.close()
    before = kept.read_bytes()
    with pytest.raises(build.BuildError, match="there already"):
        build.keep_a_copy_of_the_registry(settings, registry, today=TODAY)
    assert kept.read_bytes() == before
    assert sorted(path.name for path in kept.parent.iterdir()) == [kept.name]
    other = build.keep_a_copy_of_the_registry(settings, registry, today="2026-12-18")
    assert other.name == "id_registry_2026-12-18.db"


def test_a_registry_that_is_not_there_leaves_no_copy(tmp_path: Path) -> None:
    settings = settings_in(tmp_path, tmp_path)
    with pytest.raises(build.BuildError, match="cannot be copied"):
        build.keep_a_copy_of_the_registry(
            settings, tmp_path / "nothing.db", today=TODAY
        )
    assert list((tmp_path / "copies").iterdir()) == []


def test_a_link_that_fails_for_another_reason_is_a_plain_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registry(tmp_path / "id_registry.db")
    settings = settings_in(tmp_path, tmp_path)

    def refuse(source: Any, target: Any) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(build.os, "link", refuse)
    with pytest.raises(build.BuildError, match="cannot be kept"):
        build.keep_a_copy_of_the_registry(settings, registry, today=TODAY)
    assert list((tmp_path / "copies").iterdir()) == []


def test_a_registry_whose_path_holds_odd_characters_is_copied(tmp_path: Path) -> None:
    folder = tmp_path / "a?b#c%20d"
    folder.mkdir()
    registry = _registry(folder / "id_registry.db")
    kept = build.keep_a_copy_of_the_registry(
        settings_in(tmp_path, tmp_path), registry, today=TODAY
    )
    connection = sqlite3.connect(f"file:{kept}?mode=ro", uri=True)
    assert connection.execute("SELECT count(*) FROM id_registry").fetchone() == (2,)
    connection.close()
