import logging
import os
from collections.abc import Generator
from types import SimpleNamespace

import pytest

from geotech_extract import credentials, logs

# typer styles its help and its usage errors as for a terminal where the
# environment holds GITHUB_ACTIONS (GitHub's machines set it), FORCE_COLOR or
# PY_COLORS. The tests read both as plain text. A terminal named "dumb"
# understands no styles, so the help is plain on every machine.
os.environ["TERM"] = "dumb"

# A git hook gives its commands variables that point git at the repository
# the hook runs in: GIT_DIR among them, where the checkout is a linked
# worktree. A test that starts git in a folder of its own would then write to
# THIS repository, not to its folder: a push from a linked worktree once put a
# made-up commit on the branch that was being pushed. These are the names
# that `git rev-parse --local-env-vars` gives.
GIT_REPOSITORY_VARIABLES = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
)
for _name in GIT_REPOSITORY_VARIABLES:
    os.environ.pop(_name, None)


@pytest.fixture(autouse=True, scope="session")
def umask_of_a_private_account() -> Generator[None, None, None]:
    """Run the session under a umask of 022, whatever the developer's own.

    Every ``gex sync`` command refuses a source's folder that its group or
    others can write (``sync.layout.refuse_others``), and the tests make
    such folders by hand: under a umask of 002, common for an account with
    a group of its own, they would be group-writable. The check is not
    weakened for the tests; the folders they make are the caller's alone.
    """
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.fixture(autouse=True)
def isolated_secrets_and_logging(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None, None, None]:
    """Give each test an empty secret registry and undo any logging set-up."""
    monkeypatch.setattr(credentials, "_registered_secrets", set())
    root = logging.getLogger()
    level = root.level
    yield
    for handler in list(logs._installed_handlers):
        root.removeHandler(handler)
        handler.close()
    logs._installed_handlers.clear()
    logging.captureWarnings(False)
    root.setLevel(level)


@pytest.fixture(scope="session")
def built(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """Build the databases of the synthetic workspace, once for the session.

    The commands and the pipeline make them from source files, as a user
    would. Records 1 and 2 hold the same sounding and the same velocity
    profile, so 2 is merged into 1; 3 and 4 are boreholes; 5 has no file;
    6 has a velocity profile only. Nothing may write to these files.

    Returns
    -------
    SimpleNamespace
        ``workspace`` and the paths ``record_index``, ``as_extracted``,
        ``curated``, ``site_context`` and ``combined``.
    """
    from typer.testing import CliRunner

    from geotech_extract import pipeline
    from geotech_extract.cli import app
    from geotech_extract.config import load_config
    from geotech_extract.curate import combine
    from geotech_extract.pipeline import Layout
    from tests import synthetic_workspace

    workspace = synthetic_workspace.make(tmp_path_factory.mktemp("built"))
    synthetic_workspace.write_seismic_files(workspace)
    runner = CliRunner()
    for arguments in (["index", "--new-location-assignments"], ["extract"]):
        result = runner.invoke(app, [arguments[0], str(workspace.root), *arguments[1:]])
        assert result.exit_code == 0, result.output
    config = load_config(workspace.config_path)
    pipeline.build_databases(workspace, config, first_build=True)
    pipeline.curate(workspace, config)
    layout = Layout(workspace)
    combined = layout.curated_db.parent / "combined.db"
    combine.combine(layout.curated_db, [layout.site_context_db], combined)
    return SimpleNamespace(
        workspace=workspace,
        record_index=layout.record_index,
        as_extracted=layout.as_extracted_db,
        curated=layout.curated_db,
        site_context=layout.site_context_db,
        combined=combined,
    )


@pytest.fixture(scope="session")
def practice_built(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """Build the practice workspace of the guides, once for the session.

    ``make_practice`` makes it, as ``python -m tests.synthetic_workspace``
    does for a reader, and the ``gex`` commands of a first build run on it,
    from ``gex index`` to ``gex curate``. Nothing may write to its files:
    copy the workspace first.

    Returns
    -------
    SimpleNamespace
        ``workspace``: the practice workspace, built. ``printed``: what each
        command printed, by the name of the command (``build-db``).
    """
    from typer.testing import CliRunner

    from geotech_extract.cli import app
    from tests import synthetic_workspace

    workspace = synthetic_workspace.make_practice(tmp_path_factory.mktemp("practice"))
    printed = {}
    for arguments in synthetic_workspace.PRACTICE_BUILD:
        command = [arguments[0], str(workspace.root), *arguments[1:]]
        result = CliRunner().invoke(app, command)
        assert result.exit_code == 0, result.output
        printed[arguments[0]] = result.output
    return SimpleNamespace(workspace=workspace, printed=printed)
