"""The bot's settings file: what it reads and what it refuses."""

from pathlib import Path

import pytest

from geotech_extract.bot import settings
from geotech_extract.config import ConfigError

MINIMAL = """
sync_workspace = "/data/sync"
builds = "/data/builds"
last_build_by_hand = "/data/builds/by_hand"
registry_copies = "/data/registry"
"""


def write(folder: Path, text: str) -> Path:
    """Write a ``bot.toml`` into a folder and give its path."""
    path = folder / "bot.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_defaults_hold(tmp_path: Path) -> None:
    """A file with the four paths alone gives the default limits, no storage."""
    got = settings.load(write(tmp_path, MINIMAL))
    assert got.folder == tmp_path
    assert got.sync_workspace == Path("/data/sync")
    assert got.builds == Path("/data/builds")
    assert got.last_build_by_hand == Path("/data/builds/by_hand")
    assert got.registry_copies == Path("/data/registry")
    assert got.limits == settings.Limits()
    assert got.limits.free_gb_before_a_run == 20
    assert got.limits.firings_held == 3
    assert got.storage is None


def test_limits_can_be_given(tmp_path: Path) -> None:
    """A limit that the file gives replaces the default."""
    got = settings.load(write(tmp_path, MINIMAL + "[limits]\nruns_not_done = 5\n"))
    assert got.limits.runs_not_done == 5
    assert got.limits.tries_for_a_holder == 6


def test_storage_defaults(tmp_path: Path) -> None:
    """A storage table with only ``versions`` gets the default program and files."""
    text = MINIMAL + '[storage]\nversions = "remote:team/versions"\n'
    storage = settings.load(write(tmp_path, text)).storage
    assert storage is not None
    assert storage.rclone == "rclone"
    assert storage.rclone_config is None
    assert storage.versions == "remote:team/versions"
    assert storage.files == ("curated.db", "site_context.db", "vs30_estimates.db")


def test_storage_given(tmp_path: Path) -> None:
    """Every key of storage can be given."""
    text = (
        MINIMAL
        + '[storage]\nrclone = "/usr/bin/rclone"\nrclone_config = "/etc/r.conf"\n'
        + 'versions = "remote:team/versions"\nfiles = ["curated.db"]\n'
    )
    storage = settings.load(write(tmp_path, text)).storage
    assert storage is not None
    assert storage.rclone == "/usr/bin/rclone"
    assert storage.rclone_config == Path("/etc/r.conf")
    assert storage.files == ("curated.db",)


@pytest.mark.parametrize("key", list(settings.PATH_KEYS))
def test_a_relative_path_is_refused(tmp_path: Path, key: str) -> None:
    """Each top-level path must be a full path, and the message names the key."""
    lines = [
        f'{name} = "relative/dir"' if name == key else line
        for name, line in zip(
            settings.PATH_KEYS, MINIMAL.strip().splitlines(), strict=True
        )
    ]
    with pytest.raises(ConfigError, match=key):
        settings.load(write(tmp_path, "\n".join(lines)))


def test_a_relative_rclone_config_is_refused(tmp_path: Path) -> None:
    """The path of the rclone configuration must be a full path too."""
    text = MINIMAL + '[storage]\nversions = "r:t"\nrclone_config = "r.conf"\n'
    with pytest.raises(ConfigError, match="storage.rclone_config"):
        settings.load(write(tmp_path, text))


def test_a_missing_path_is_refused(tmp_path: Path) -> None:
    """A path that the file leaves out is named."""
    with pytest.raises(ConfigError, match="registry_copies"):
        settings.load(write(tmp_path, MINIMAL.replace("registry_copies", "x_copies")))


def test_an_unknown_key_is_refused(tmp_path: Path) -> None:
    """A typo at the top, in limits or in storage does not pass."""
    with pytest.raises(ConfigError, match="bilds"):
        settings.load(write(tmp_path, MINIMAL + 'bilds = "/x"\n'))
    with pytest.raises(ConfigError, match="limits.runs_not_dun"):
        settings.load(write(tmp_path, MINIMAL + "[limits]\nruns_not_dun = 1\n"))
    with pytest.raises(ConfigError, match="storage.rclon"):
        settings.load(
            write(tmp_path, MINIMAL + '[storage]\nversions = "r:t"\nrclon = "x"\n')
        )
    with pytest.raises(ConfigError, match="extras"):
        settings.load(write(tmp_path, MINIMAL + "[extras]\na = 1\n"))


@pytest.mark.parametrize("value", ["0", "-1", '"3"', "true", "2.5"])
def test_a_limit_below_one_or_not_a_whole_number_is_refused(
    tmp_path: Path, value: str
) -> None:
    """A limit is a whole number of 1 or more."""
    with pytest.raises(ConfigError, match="limits.days_between_builds"):
        settings.load(
            write(tmp_path, MINIMAL + f"[limits]\ndays_between_builds = {value}\n")
        )


def test_a_name_of_a_file_outside_the_list_is_refused(tmp_path: Path) -> None:
    """``as_extracted.db`` can never be named."""
    text = MINIMAL + '[storage]\nversions = "r:t"\nfiles = ["as_extracted.db"]\n'
    with pytest.raises(ConfigError, match="storage.files"):
        settings.load(write(tmp_path, text))


def test_files_must_be_a_list_of_distinct_names_that_is_not_empty(
    tmp_path: Path,
) -> None:
    """An empty list, a repeat or a non-text name is refused."""
    for files in ("[]", '["curated.db", "curated.db"]', "[1]", '"curated.db"'):
        text = MINIMAL + f'[storage]\nversions = "r:t"\nfiles = {files}\n'
        with pytest.raises(ConfigError, match="storage.files"):
            settings.load(write(tmp_path, text))


@pytest.mark.parametrize(
    "versions", ["no_colon", "remote:", "remote:team/latest", "remote:latest", ""]
)
def test_versions_is_refused_when_wrong(tmp_path: Path, versions: str) -> None:
    """``versions`` needs a ``:``, a folder after it, and must not end in latest."""
    text = MINIMAL + f'[storage]\nversions = "{versions}"\n'
    with pytest.raises(ConfigError, match="storage.versions"):
        settings.load(write(tmp_path, text))


def test_storage_needs_versions(tmp_path: Path) -> None:
    """A storage table without ``versions`` is refused."""
    with pytest.raises(ConfigError, match="storage.versions"):
        settings.load(write(tmp_path, MINIMAL + "[storage]\n"))


def test_a_missing_file_and_bad_toml_are_refused(tmp_path: Path) -> None:
    """A file that is not there, or is not TOML, gives a ConfigError."""
    with pytest.raises(ConfigError, match="not found"):
        settings.load(tmp_path / "bot.toml")
    with pytest.raises(ConfigError, match="not valid TOML"):
        settings.load(write(tmp_path, "this is = = not toml"))


COPY = (
    '[storage]\nversions = "remote:team/versions"\n'
    'mirror_copy = "remote:team/nzgd"\n'
    'mirror_copy_through = "20261201T000000Z-3"\n'
)


def test_the_storage_copy_keys_are_read_together(tmp_path: Path) -> None:
    """Both keys left out: no copy. Both given: they are read as they are."""
    plain = settings.load(
        write(tmp_path, MINIMAL + '[storage]\nversions = "r:t"\n')
    ).storage
    assert plain is not None
    assert plain.mirror_copy is None and plain.mirror_copy_through is None
    both = settings.load(write(tmp_path, MINIMAL + COPY)).storage
    assert both is not None
    assert both.mirror_copy == "remote:team/nzgd"
    assert both.mirror_copy_through == "20261201T000000Z-3"


@pytest.mark.parametrize(
    "lines, key",
    [
        ('mirror_copy = "remote:team/nzgd"\n', "storage.mirror_copy_through"),
        ('mirror_copy_through = "20261201T000000Z-3"\n', "storage.mirror_copy"),
        (
            'mirror_copy = "no_colon"\nmirror_copy_through = "20261201T000000Z-3"\n',
            "storage.mirror_copy",
        ),
        (
            'mirror_copy = "remote:"\nmirror_copy_through = "20261201T000000Z-3"\n',
            "storage.mirror_copy",
        ),
        (
            (
                'mirror_copy = "remote:team/versions"\n'
                'mirror_copy_through = "20261201T000000Z-3"\n'
            ),
            "storage.mirror_copy",
        ),
        (
            (
                'mirror_copy = "remote:team/versions/inside"\n'
                'mirror_copy_through = "20261201T000000Z-3"\n'
            ),
            "storage.mirror_copy",
        ),
        (
            (
                'mirror_copy = "remote:Team/Versions/copy"\n'
                'mirror_copy_through = "20261201T000000Z-3"\n'
            ),
            "storage.mirror_copy",
        ),
        (
            (
                'mirror_copy = "remote:team//versions/x"\n'
                'mirror_copy_through = "20261201T000000Z-3"\n'
            ),
            "storage.mirror_copy",
        ),
        (
            (
                'mirror_copy = "remote:team/versions/"\n'
                'mirror_copy_through = "20261201T000000Z-3"\n'
            ),
            "storage.mirror_copy",
        ),
        (
            'mirror_copy = "remote:team"\nmirror_copy_through = "20261201T000000Z-3"\n',
            "storage.mirror_copy",
        ),
        (
            'mirror_copy = "remote:team/nzgd"\nmirror_copy_through = "last week"\n',
            "storage.mirror_copy_through",
        ),
    ],
)
def test_a_wrong_storage_copy_is_refused(tmp_path: Path, lines: str, key: str) -> None:
    """One key alone, a bad folder, or a folder of the versions: a sentence with the key."""
    text = MINIMAL + '[storage]\nversions = "remote:team/versions"\n' + lines
    with pytest.raises(ConfigError, match=key):
        settings.load(write(tmp_path, text))


@pytest.mark.parametrize("path", ["team/./versions/raw", "team/side/../versions/raw"])
def test_storage_names_with_dot_parts_are_refused(tmp_path: Path, path: str) -> None:
    text = (
        MINIMAL
        + f"""[storage]
versions = "remote:team/versions"
mirror_copy = "remote:{path}"
mirror_copy_through = "20261201T000000Z-3"
"""
    )
    with pytest.raises(ConfigError, match="storage.mirror_copy"):
        settings.load(write(tmp_path, text))


@pytest.mark.parametrize(
    "versions", ["remote:team/Latest", "remote:team/.", "remote:team/../v"]
)
def test_versions_requires_an_unambiguous_folder(tmp_path: Path, versions: str) -> None:
    text = MINIMAL + f'[storage]\nversions = "{versions}"\n'
    with pytest.raises(ConfigError, match="storage.versions"):
        settings.load(write(tmp_path, text))


def test_settings_reports_io_errors_as_configuration_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot be read"):
        settings.load(tmp_path)
