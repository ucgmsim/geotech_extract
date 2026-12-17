"""Checks that nothing unfit for a public repository is tracked or committed."""

import ast
import codecs
import os
import re
import subprocess
from collections.abc import Collection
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
# A key variable or header followed by a real-looking value. A placeholder such
# as "<your key>" does not match.
API_KEY_VALUE = re.compile(
    r"(?i)(?:NZGD_API_KEY|Subscription-Key)[\"']?\s*[=:]\s*[\"']?[A-Za-z0-9]{16,}"
)
# A street address: a number, one to three words that begin with a capital
# letter, and the type of the street, on one line, as in "12 Kowhai Lane".
# Words in lower case make no address, so that prose such as "4 of the main
# drive" is not taken for one.
STREET_TYPE = (
    "Street|St|Road|Rd|Avenue|Ave|Lane|Drive|Dr|Terrace|Tce|Crescent|Cres|Place"
    "|Pl|Way|Highway|Hwy|Parade|Close|Court|Grove|Boulevard|Quay|Rise|Square"
    "|Esplanade|Mews|Glade|Heights|Promenade|Strand|Walk|Row|View|Track"
)
STREET_ADDRESS = re.compile(
    r"(?<![\w.])\d{1,5}[A-Za-z]?(?:/\d{1,5}[A-Za-z]?)?[ \t]+"
    r"(?:[A-Z][A-Za-z'-]*[ \t]+){1,3}"
    rf"(?:{STREET_TYPE}|{STREET_TYPE.upper()})\b"
)
# The made-up addresses that the tests need.
ALLOWED_ADDRESSES = frozenset({"12 Kowhai Lane", "8 Van Fernleaf Street"})

# The tables of the databases of the shape before this one, as a database
# names them, and the library they were made with. The package cannot make
# that shape any more, so nothing of it names one. The class that a miner's
# report once had (SPTReport) and the tables of the new shape (spt_test,
# soil_layer, velocity_profile) are other names.
OLD_SHAPE_NAMES = (
    "nzgdrecord",
    "cptreport",
    "cptmeasurements",
    "sptreport",
    "sptmeasurements",
    "soilmeasurements",
    "densitymeasurements",
    "velocityprofile",
    "velocitymeasurements",
    "peewee",
)
OLD_SHAPE_SCANNED = ("geotech_extract", "tests", "tools", "README.md")


def path_violations(path: str, size: int) -> list[str]:
    """List the reasons a tracked path of the given size must not be tracked."""
    problems = []
    name = PurePosixPath(path).name
    if path.startswith(("docs/superpowers/", ".superpowers/")):
        problems.append("design documents are not committed")
    if name in (".env", ".envrc") or name.startswith(".env.") or name.endswith(".env"):
        problems.append("environment files are not committed")
    if (
        PurePosixPath(path).suffix.lower() in FORBIDDEN_SUFFIXES
        and path not in ALLOWED_DATA_FILES
    ):
        problems.append("data files are not committed")
    if size > MAX_TRACKED_FILE_BYTES:
        problems.append(f"larger than {MAX_TRACKED_FILE_BYTES} bytes")
    return problems


def content_violations(text: str, secrets: Collection[str] = ()) -> list[str]:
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
    if any(
        " ".join(address.split()) not in ALLOWED_ADDRESSES
        for address in STREET_ADDRESS.findall(text)
    ):
        problems.append("street address")
    if API_KEY_VALUE.search(text):
        problems.append("API key value")
    if any(secret in text for secret in secrets):
        problems.append("known secret value")
    return problems


def message_violations(message: str) -> list[str]:
    """List the kinds of forbidden content found in a commit message."""
    if SESSION_LINK.search(message):
        return ["Claude Code session link in a commit message"]
    return []


def old_shape_names(text: str) -> list[str]:
    """List the names of the old shape that a text holds."""
    return [name for name in OLD_SHAPE_NAMES if name in text]


def scan_file(root: Path, rel_path: str, secrets: Collection[str] = ()) -> list[str]:
    """Check one tracked file's path, size and content.

    Content is read as UTF-16 when it starts with a byte-order mark and as
    UTF-8 otherwise, with undecodable bytes replaced, so that text in another
    encoding is still searched.
    """
    full_path = root / rel_path
    problems = path_violations(rel_path, full_path.stat().st_size)
    if rel_path in CONTENT_SCAN_EXCLUDED:
        return problems
    data = full_path.read_bytes()
    is_utf16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    text = data.decode("utf-16" if is_utf16 else "utf-8", errors="replace")
    return problems + content_violations(text, secrets)


@pytest.mark.parametrize(
    ("path", "size"),
    [
        ("docs/superpowers/specs/design.md", 10),
        (".env", 10),
        ("deploy/.env.production", 10),
        ("data/catalog.csv.gz", 10),
        ("results/trace.parquet", 10),
        ("deploy/gex.env", 10),
        ("some-host.env", 10),
        (".envrc", 10),
        (".superpowers/sdd/plan/progress.md", 10),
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
        "NZGD_API_KEY=0123456789abcdef0123456789abcdef",
        "export NZGD_API_KEY='0123456789abcdef0123456789abcdef'",
        "Ocp-Apim-Subscription-Key: 0123456789abcdef0123456789abcdef",
        "Site: 23 Example Road, after the bridge",
        '("CPT-01", "98-1234 5 Sample Made Up Street (CPT01)")',
        "LOCATION: 4/17 SAMPLE TERRACE",
        "12A Example Ave",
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
        "NZGD_API_KEY=<your key>",
        "reads its API key from the NZGD_API_KEY environment variable",
        'redact(f"Subscription-Key: {SECRET}")',
        # A made-up address that the tests need.
        '"12 Kowhai Lane",',
        # Prose and labels that only look like an address.
        "the blows 4 of the main drive",
        "10 failures in a row",
        '("Site 37 SCPT1 seismic", "Site 37 SCPT1", "agrees")',
        "Table 2 Lane widths",
        "Streets 2 Example Streets",
    ],
)
def test_content_violations_accepts(text: str) -> None:
    assert content_violations(text) == []


def test_message_violations() -> None:
    assert message_violations("fix: x\n\nhttps://claude.ai/code/session_abc")
    assert message_violations("fix: x\n\nCo-Authored-By: Someone") == []


def test_content_violations_flags_a_known_secret_value() -> None:
    assert content_violations("header: s3cr3t-value", secrets=["s3cr3t-value"])
    assert content_violations("header: other", secrets=["s3cr3t-value"]) == []


def test_scan_file_tolerates_non_utf8_bytes(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")
    assert scan_file(tmp_path, "blob.bin") == []


@pytest.mark.parametrize("encoding", ["latin-1", "utf-16"])
def test_scan_file_reads_text_that_is_not_utf8(tmp_path: Path, encoding: str) -> None:
    (tmp_path / "notes.txt").write_bytes("café: /home/someone/data/".encode(encoding))
    assert scan_file(tmp_path, "notes.txt") == ["home-directory path"]


def _git(*args: str) -> str:
    try:
        done = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git work tree")
    return done.stdout


def test_tracked_files_are_clean() -> None:
    # Where the real key is available, also prove it is in no tracked file.
    api_key = os.environ.get("NZGD_API_KEY", "").strip()
    secrets = [api_key] if api_key else []
    violations = [
        f"{rel}: {problem}"
        for rel in _git("ls-files", "-z").split("\0")
        if rel
        for problem in scan_file(REPO_ROOT, rel, secrets)
    ]
    assert violations == []


def test_no_variable_that_points_git_at_a_repository_reaches_a_test() -> None:
    """A test that starts git in its own folder must not write to this repository.

    A git hook sets such variables (a push runs the tests in one).
    """
    from tests.conftest import GIT_REPOSITORY_VARIABLES

    assert [name for name in GIT_REPOSITORY_VARIABLES if name in os.environ] == []


def test_the_list_of_git_variables_holds_every_one_that_git_names() -> None:
    from tests.conftest import GIT_REPOSITORY_VARIABLES

    named = set(_git("rev-parse", "--local-env-vars").split())
    assert named <= set(GIT_REPOSITORY_VARIABLES)


def test_commit_messages_have_no_session_links() -> None:
    violations = [
        problem
        for message in _git("log", "--format=%B%x00").split("\0")
        for problem in message_violations(message)
    ]
    assert violations == []


def print_calls(source: str) -> list[int]:
    """List the lines of a module's source that call the name ``print``."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    ]


def test_print_calls_are_told_from_other_prints() -> None:
    source = (
        "import rich\n"
        "# print('a comment')\n"
        "text = 'print(1)'\n"
        "rich.print('x')\n"
        "def f():\n"
        "    print('y', flush=True)\n"
    )
    assert print_calls(source) == [6]


def test_the_package_does_not_print() -> None:
    # Output goes through logs.say or logging, which redact secrets.
    found = [
        f"{path.relative_to(REPO_ROOT)}:{line}"
        for path in sorted((REPO_ROOT / "geotech_extract").rglob("*.py"))
        for line in print_calls(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_old_shape_names_are_told_from_the_names_that_stay() -> None:
    assert old_shape_names("SELECT * FROM sptreport JOIN nzgdrecord") == [
        "nzgdrecord",
        "sptreport",
    ]
    assert old_shape_names("import peewee") == ["peewee"]
    assert (
        old_shape_names(
            "SPTReport spt_measurements soil_measurements velocity_profile nzgd_id"
        )
        == []
    )


def test_nothing_names_a_table_of_the_old_shape() -> None:
    # This file lists the names in order to look for them.
    found = [
        f"{rel}: {name}"
        for rel in _git("ls-files", "-z", "--", *OLD_SHAPE_SCANNED).split("\0")
        if rel and rel != "tests/test_repo_hygiene.py"
        for name in old_shape_names(
            (REPO_ROOT / rel).read_bytes().decode("utf-8", errors="replace")
        )
    ]
    assert found == []
