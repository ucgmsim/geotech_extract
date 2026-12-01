from pathlib import Path

import pytest

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.sync.layout import (
    SourceLayout,
    configured_types,
    has_root,
    source_layout,
)
from geotech_extract.workspace import Workspace


def _config(**options: object) -> RunConfig:
    return RunConfig(source="nzgd", source_options=options, parameters={}, context={})


def test_the_paths_lie_under_the_root(tmp_path: Path) -> None:
    layout = SourceLayout(tmp_path / "nzgd")
    root = tmp_path / "nzgd"

    assert layout.root == root
    assert layout.mirror == root / "mirror"
    assert layout.archive == root / "archive"
    assert layout.staging == root / "staging"
    assert layout.state == root / "state"
    assert layout.store == root / "state" / "sync.sqlite"
    assert layout.catalog == root / "state" / "investigation_catalog.csv.gz"
    assert layout.id_registry == root / "state" / "id_registry.db"
    assert layout.lock == root / "state" / "lock"
    assert layout.id_registry_lock == root / "state" / "id_registry.lock"
    assert layout.runs == root / "state" / "runs"
    assert layout.run_dir("r1") == root / "state" / "runs" / "r1"
    assert layout.archive_dir("r1") == root / "archive" / "r1"


def test_create_makes_five_folders_and_leaves_existing_ones(tmp_path: Path) -> None:
    layout = SourceLayout(tmp_path)
    layout.mirror.mkdir()
    (layout.mirror / "keep.txt").write_text("x")

    layout.create()
    layout.create()

    for folder in (
        layout.mirror,
        layout.archive,
        layout.staging,
        layout.state,
        layout.runs,
    ):
        assert folder.is_dir()
    assert (layout.mirror / "keep.txt").read_text() == "x"


def test_the_layout_is_in_a_folder_named_for_the_source(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    layout = source_layout(Workspace(tmp_path), _config(root="data"))

    assert layout.root == tmp_path / "data" / "nzgd"


def test_an_absolute_root_is_taken_as_it_is(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    layout = source_layout(Workspace(tmp_path / "ws"), _config(root=str(elsewhere)))

    assert layout.root == elsewhere / "nzgd"


def test_source_layout_is_refused_without_a_root(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="gex sync needs source.root"):
        source_layout(Workspace(tmp_path), _config())


def test_source_layout_is_refused_for_a_root_that_is_no_folder(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not a folder"):
        source_layout(Workspace(tmp_path), _config(root="nowhere"))


def test_has_root() -> None:
    assert has_root(_config(root="data"))
    assert not has_root(_config())
    assert not has_root(_config(root=""))


def test_configured_types() -> None:
    assert configured_types(_config(types=["cpt", "scpt"])) == ("cpt", "scpt")


def test_configured_types_is_refused_when_not_set() -> None:
    with pytest.raises(ConfigError, match="source.types"):
        configured_types(_config())
