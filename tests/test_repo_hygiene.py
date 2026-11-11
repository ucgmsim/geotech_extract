"""Checks that nothing unfit for a public repository is tracked or committed."""

import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

MAX_TRACKED_FILE_BYTES = 1_000_000
FORBIDDEN_SUFFIXES = frozenset(
    {
        ".db",
        ".sqlite",
        ".sqlite3",
        ".parquet",
        ".gz",
        ".zip",
        ".xls",
        ".xlsx",
        ".pdf",
        ".ags",
        ".tif",
        ".tiff",
        ".shp",
        ".dbf",
        ".shx",
        ".pkl",
        ".csv",
    }
)
ALLOWED_DATA_FILES: frozenset[str] = frozenset()
ALLOWED_EMAILS: frozenset[str] = frozenset()
CONTENT_SCAN_EXCLUDED = frozenset({"tests/test_repo_hygiene.py", "uv.lock"})

HOME_PATH = re.compile(r"/home/[A-Za-z0-9_.-]+/")
SIGNED_URL_SIGNATURE = re.compile(r"[?&]sig=[A-Za-z0-9%+/=_-]{16,}")
SESSION_LINK = re.compile(r"claude\.ai/code/")
# The top-level domain must be alphabetic, so that action references such as
# "some-action@v1.13.0" are not mistaken for addresses.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def path_violations(path: str, size: int) -> list[str]:
    """List the reasons a tracked path of the given size must not be tracked."""
    problems = []
    name = PurePosixPath(path).name
    if path.startswith("docs/superpowers/"):
        problems.append("design documents are not committed")
    if name == ".env" or name.startswith(".env."):
        problems.append("environment files are not committed")
    if (
        PurePosixPath(path).suffix.lower() in FORBIDDEN_SUFFIXES
        and path not in ALLOWED_DATA_FILES
    ):
        problems.append("data files are not committed")
    if size > MAX_TRACKED_FILE_BYTES:
        problems.append(f"larger than {MAX_TRACKED_FILE_BYTES} bytes")
    return problems


def content_violations(text: str) -> list[str]:
    """List the kinds of forbidden content found in a tracked file's text."""
    problems = []
    if HOME_PATH.search(text):
        problems.append("home-directory path")
    if SIGNED_URL_SIGNATURE.search(text):
        problems.append("signed-URL signature")
    if SESSION_LINK.search(text):
        problems.append("Claude Code session link")
    if any(address not in ALLOWED_EMAILS for address in EMAIL.findall(text)):
        problems.append("e-mail address")
    return problems


def message_violations(message: str) -> list[str]:
    """List the kinds of forbidden content found in a commit message."""
    if SESSION_LINK.search(message):
        return ["Claude Code session link in a commit message"]
    return []


def scan_file(root: Path, rel_path: str) -> list[str]:
    """Check one tracked file's path, size and, where it is text, its content."""
    full_path = root / rel_path
    problems = path_violations(rel_path, full_path.stat().st_size)
    if rel_path in CONTENT_SCAN_EXCLUDED:
        return problems
    try:
        text = full_path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return problems
    return problems + content_violations(text)


@pytest.mark.parametrize(
    ("path", "size"),
    [
        ("docs/superpowers/specs/design.md", 10),
        (".env", 10),
        ("deploy/.env.production", 10),
        ("data/catalog.csv.gz", 10),
        ("results/trace.parquet", 10),
        ("geotech_extract/big.py", MAX_TRACKED_FILE_BYTES + 1),
    ],
)
def test_path_violations_flags(path: str, size: int) -> None:
    assert path_violations(path, size)


@pytest.mark.parametrize(
    "path",
    ["geotech_extract/cli.py", "README.md", ".github/workflows/ci.yml", "uv.lock"],
)
def test_path_violations_accepts(path: str) -> None:
    assert path_violations(path, 100) == []


@pytest.mark.parametrize(
    "text",
    [
        "output_dir = '/home/someone/data/out'",
        "https://host.example/c/f?sv=2023-11-03&sig=AbCdEfGhIjKlMnOpQrStUv%3D&se=2026",
        "Claude-Session: https://claude.ai/code/session_abc",
        "contact: someone@example.org",
    ],
)
def test_content_violations_flags(text: str) -> None:
    assert content_violations(text)


@pytest.mark.parametrize(
    "text",
    [
        "uses: actions/checkout@v4",
        "uses: pypa/gh-action-pypi-publish@v1.13.0",
        "uses: ucgmsim/meta-ci-action/.github/workflows/ci.yml@v2",
        "@app.callback()",
        "the /home partition",
    ],
)
def test_content_violations_accepts(text: str) -> None:
    assert content_violations(text) == []


def test_message_violations() -> None:
    assert message_violations("fix: x\n\nhttps://claude.ai/code/session_abc")
    assert message_violations("fix: x\n\nCo-Authored-By: Someone") == []


def test_scan_file_tolerates_non_utf8_bytes(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")
    assert scan_file(tmp_path, "blob.bin") == []


def _git(*args: str) -> str:
    try:
        done = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git work tree")
    return done.stdout


def test_tracked_files_are_clean() -> None:
    violations = [
        f"{rel}: {problem}"
        for rel in _git("ls-files", "-z").split("\0")
        if rel
        for problem in scan_file(REPO_ROOT, rel)
    ]
    assert violations == []


def test_commit_messages_have_no_session_links() -> None:
    violations = [
        problem
        for message in _git("log", "--format=%B%x00").split("\0")
        for problem in message_violations(message)
    ]
    assert violations == []
