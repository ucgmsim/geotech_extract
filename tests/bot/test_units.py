"""The unit files, the settings template and the page of the bot.

The templates are in ``geotech_extract/resources/bot/``. Each name of the
real world in them is a placeholder in angle brackets, so these tests fill
the placeholders with made-up names. The page ``docs/the-bot.md`` is held by
the last three tests: a heading for each reason to stop, no dangerous option
typed, and the three commands named.
"""

import dataclasses
import importlib.resources
import re
from pathlib import Path

from geotech_extract.bot import commands, decide, firing, settings
from tests import test_docs

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "the-bot.md"
TEMPLATES = importlib.resources.files("geotech_extract").joinpath("resources", "bot")
PLACEHOLDER = re.compile(r"<[^<>\n]+>")


def _text(name: str) -> str:
    return TEMPLATES.joinpath(name).read_text(encoding="utf-8")


def _settings_of(name: str) -> dict[str, str]:
    """Give the ``Key=value`` lines of a unit file, the last value of each key."""
    found = {}
    for line in _text(name).splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            found[key.strip()] = value.strip()
    return found


def test_the_units_hold_what_the_design_asks() -> None:
    service = _settings_of("gex-bot.service")
    assert service == {
        "Description": service["Description"],
        "RequiresMountsFor": "<drive>",
        "Type": "oneshot",
        "User": "<bot>",
        "Group": "<readers>",
        "UMask": "0027",
        "WorkingDirectory": "<bot folder>",
        "Environment": service["Environment"],
        "EnvironmentFile": "<bot folder>/secret/nzgd.env",
        "ExecStart": "<clone>/.venv/bin/gex bot run <bot folder>/bot.toml",
        "ExecStopPost": "-<clone>/.venv/bin/gex bot tell <bot folder>/bot.toml",
        "KillMode": "mixed",
        "TimeoutStopSec": "30min",
        "TimeoutStartSec": "infinity",
    }
    assert service["Description"].strip()
    environment = [
        line.partition("=")[2]
        for line in _text("gex-bot.service").splitlines()
        if line.startswith("Environment=")
    ]
    assert environment == [
        "PATH=<bot folder>/tools:/usr/bin:/bin",
        "UV_CACHE_DIR=<bot folder>/tools/uv-cache",
    ]
    timer = _settings_of("gex-bot.timer")
    assert timer["OnCalendar"] == "Sat *-*-* 22:00:00"
    assert timer["Persistent"] == "true"
    assert timer["WantedBy"] == "timers.target"
    for name in ("gex-bot.service", "gex-bot.timer"):
        lines = _text(name).splitlines()
        assert not any(line.startswith("Restart") for line in lines)
        for number, line in enumerate(lines):
            if "=" in line and not line.startswith("#"):
                assert lines[number - 1].startswith("#"), f"{name}: {line}"
        for place in ("/home/", "/mnt/", "/srv/", "/data/"):
            assert not any(place in line for line in lines), f"{name}: {place}"


def _filled(text: str, folder: Path) -> str:
    """Replace each placeholder by a made-up full path or name."""
    names = {
        "<bot folder>": str(folder / "bot"),
        "<data folder>": str(folder / "data"),
        "<remote>:<folder of the versions>": "made-up:versions",
    }
    for placeholder, value in names.items():
        text = text.replace(placeholder, value)
    return PLACEHOLDER.sub(lambda found: str(folder / "other"), text)


def test_the_bot_toml_template_loads_once_its_placeholders_are_filled(
    tmp_path: Path,
) -> None:
    template = _text("bot.toml")
    assert PLACEHOLDER.search(template)
    path = tmp_path / "bot.toml"
    path.write_text(_filled(template, tmp_path), encoding="utf-8")
    loaded = settings.load(path)
    assert loaded.limits == settings.Limits()
    assert loaded.storage is not None
    assert loaded.storage.rclone == "rclone"
    assert loaded.storage.files == settings.DEFAULT_FILES
    assert loaded.storage.versions == "made-up:versions"
    assert loaded.storage.rclone_config == tmp_path / "bot" / "secret" / "rclone.conf"
    assert loaded.storage.mirror_copy is None
    assert loaded.storage.mirror_copy_through is None
    # Every key that ``load`` knows is named, each with a comment above it.
    keys = {
        *settings.PATH_KEYS,
        *(field.name for field in dataclasses.fields(settings.Limits)),
        *settings._STORAGE_KEYS,
    }
    lines = template.splitlines()
    optional = {"mirror_copy", "mirror_copy_through"}
    for key in keys:
        start = "# " if key in optional else ""
        found = [
            n for n, line in enumerate(lines) if line.startswith(f"{start}{key} =")
        ]
        assert len(found) == 1, key
        assert lines[found[0] - 1].startswith("#"), key
    for table in ("limits", "storage"):
        assert f"[{table}]" in lines


def test_the_templates_are_part_of_the_package() -> None:
    root = importlib.resources.files("geotech_extract")
    for name in ("gex-bot.service", "gex-bot.timer", "bot.toml"):
        assert root.joinpath("resources", "bot", name).is_file()
    package_data = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "resources/bot/*" in package_data


def _slugs(reads: tuple[str, ...]) -> set[str]:
    return {read.partition("#")[2] for read in reads}


def _headings_under_it_stopped() -> list[str]:
    """Give the text of each heading in the part "It stopped" below its own."""
    inside = False
    found = []
    for line in PAGE.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(#+)\s+(.*?)\s*$", line)
        if match is None:
            continue
        if match.group(2) == "It stopped":
            inside, level = True, len(match.group(1))
        elif inside and len(match.group(1)) <= level:
            break
        elif inside and len(match.group(1)) == level + 1:
            found.append(match.group(2))
    return found


def _anchor(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def test_each_reason_to_stop_has_a_heading_on_the_page() -> None:
    wanted = _slugs(decide.READS) | _slugs(firing.READS)
    assert len(wanted) == len(decide.READS) + len(firing.READS) - 2
    assert wanted <= test_docs._anchors(PAGE)
    under = {_anchor(heading) for heading in _headings_under_it_stopped()}
    assert under == wanted


def test_the_page_types_no_dangerous_option() -> None:
    text = PAGE.read_text(encoding="utf-8")
    for option in commands.REFUSED_OPTIONS:
        assert option not in text


def test_the_page_names_every_bot_command() -> None:
    text = PAGE.read_text(encoding="utf-8")
    for command in ("gex bot run", "gex bot status", "gex bot resume", "gex bot tell"):
        assert command in text


def test_the_tell_line_comes_after_the_start_line_with_a_comment_above_it() -> None:
    lines = _text("gex-bot.service").splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith("ExecStart="))
    stop = next(n for n, line in enumerate(lines) if line.startswith("ExecStopPost="))
    assert stop > start and lines[stop - 1].startswith("#")
    # The dash: a fault of the message never makes the service fail.
    assert lines[stop].startswith("ExecStopPost=-")


def test_the_page_has_a_section_on_the_messages_in_slack() -> None:
    text = PAGE.read_text(encoding="utf-8")
    assert "## Messages in Slack" in text
    for word in ("secret/slack_webhook", "--test", "incoming webhook"):
        assert word in text
