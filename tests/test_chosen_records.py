"""Extracting chosen records into a folder of their own: ``gex extract --record ... --to ...``.

Every test works on a copy of the practice workspace, built once for the
session (``practice_built``), and never writes in the built one.
"""

import hashlib
import json
import shlex
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from typer.testing import CliRunner, Result

import geotech_extract
from geotech_extract import pipeline
from geotech_extract.cli import app
from geotech_extract.config import RunConfig, load_config
from geotech_extract.errors import PipelineError
from geotech_extract.pipeline import Layout
from geotech_extract.result_files import CHOSEN_RECORDS
from geotech_extract.workspace import Workspace
from tests import synthetic_workspace

# The practice build runs the context step, whose libraries warn of threads.
pytestmark = pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded:DeprecationWarning"
)

runner = CliRunner()

WITH_FILES = sorted(
    set(synthetic_workspace.PRACTICE_RECORDS) - {synthetic_workspace.NO_FILES}
)
"""The practice records that have a folder of source files: all but record 5."""

ALL_KINDS = ", ".join(pipeline.EXTRACT_KINDS)


@pytest.fixture(scope="module")
def practice(
    practice_built: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> Workspace:
    """A copy of the practice workspace, indexed and extracted, for this module."""
    copy = tmp_path_factory.mktemp("chosen") / "workspace"
    shutil.copytree(practice_built.workspace.root, copy, symlinks=True)
    return Workspace(copy)


def _extract(workspace: Workspace, to: Path, *records: int, more: tuple = ()) -> Result:
    """Run ``gex extract`` with a ``--record`` for each record and ``--to``."""
    arguments = ["extract", str(workspace.root)]
    for record in records:
        arguments += ["--record", str(record)]
    return runner.invoke(app, [*arguments, "--to", str(to), *more])


def _words(result: Result) -> str:
    """Give what a command printed, its lines and the frame of an error joined."""
    return " ".join(result.output.replace("│", " ").split())


def _files(folder: Path) -> dict[str, tuple[bytes, int]]:
    """Give every file in a folder, but the lock, with its bytes and its mtime."""
    found = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.name != ".lock":
            found[path.relative_to(folder).as_posix()] = (
                path.read_bytes(),
                path.stat().st_mtime_ns,
            )
    return found


def _everything(folder: Path) -> dict[str, tuple[bytes, int] | str]:
    """Give every file, folder and link under a folder, without following a link.

    A file is given with its bytes and its mtime, a link with what it
    points to, a folder with the word ``folder``; the lock of a workspace is
    left out. Nothing if the folder is not a folder, or is a link.
    """
    if not folder.is_dir() or folder.is_symlink():
        return {}
    found: dict[str, tuple[bytes, int] | str] = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.name == ".lock":
            continue
        if path.is_symlink():
            found[name] = str(path.readlink())
        elif path.is_dir():
            found[name] = "folder"
        else:
            found[name] = (path.read_bytes(), path.stat().st_mtime_ns)
    return found


def _chosen(to: Path) -> dict:
    """Read the file of chosen records of a chosen folder."""
    return json.loads((to / "results" / CHOSEN_RECORDS).read_text(encoding="utf-8"))


def _index_rows(path: Path) -> pd.DataFrame:
    """Read a record index, each cell as the text written."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def test_chosen_records_go_into_their_own_folder_and_the_workspace_is_untouched(
    practice: Workspace, tmp_path: Path
) -> None:
    before = _files(practice.root)
    to = tmp_path / "try"

    result = _extract(practice, to, 3)

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        (
            f"extracted the chosen records 3 ({ALL_KINDS}) into {to / 'results'};"
            f" gex compare {practice.root} {to} compares them with the workspace's"
            " results"
        )
    ]
    assert _files(practice.root) == before
    assert sorted(path.name for path in to.iterdir()) == ["results"]
    chosen = _chosen(to)
    assert list(chosen) == [
        "records",
        "kinds",
        "workspace",
        "record_index_sha256",
        "package_version",
        "git_commit",
        "started_at",
        "ended_at",
    ]
    whole_index = Layout(practice).record_index
    assert chosen["records"] == [3]
    assert chosen["kinds"] == list(pipeline.EXTRACT_KINDS)
    assert chosen["workspace"] == str(practice.root)
    assert chosen["record_index_sha256"] == (
        hashlib.sha256(whole_index.read_bytes()).hexdigest()
    )
    assert chosen["package_version"] == geotech_extract.__version__
    assert chosen["started_at"] <= chosen["ended_at"]
    # The index of the folder holds the record's row of the workspace's
    # index, each cell as it is written there.
    index = _index_rows(to / "results" / "record_index.csv.gz")
    whole = _index_rows(whole_index)
    pd.testing.assert_frame_equal(
        index, whole[whole["nzgd_id"] == "3"].reset_index(drop=True)
    )
    assert (to / "results" / "spt" / "records" / "ags" / "3.json").is_file()


@pytest.mark.parametrize("record", WITH_FILES)
def test_each_record_alone_gives_its_results_of_the_whole_extraction(
    practice: Workspace, tmp_path: Path, record: int
) -> None:
    """Every practice record with files, every kind: ``gex compare`` finds them equal."""
    to = tmp_path / "alone"

    extracted = _extract(practice, to, record)
    compared = runner.invoke(app, ["compare", str(practice.root), str(to)])

    assert extracted.exit_code == 0, extracted.output
    assert compared.exit_code == 0, compared.output
    lines = compared.stdout.splitlines()
    assert lines[2].startswith(f"B holds the chosen records {record}: ")
    assert lines[-1] == "Equal."


def test_the_file_of_chosen_records_names_the_workspace_by_its_whole_path(
    practice: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(practice.root.parent)
    to = tmp_path / "try"

    result = _extract(Workspace(Path(practice.root.name)), to, 3)

    assert result.exit_code == 0, result.output
    assert _chosen(to)["workspace"] == str(practice.root)


def test_the_printed_command_of_gex_compare_can_be_copied_with_a_space_in_a_path(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "my records"

    result = _extract(practice, to, 3)

    assert result.exit_code == 0, result.output
    command = result.stdout.split("; ", 1)[1].removesuffix(
        " compares them with the workspace's results\n"
    )
    assert command == f"gex compare {practice.root} '{to}'"
    words = shlex.split(command)
    compared = runner.invoke(app, words[1:])
    assert compared.exit_code == 0, compared.output
    assert compared.stdout.splitlines()[-1] == "Equal."


def test_an_unknown_kind_of_extraction_is_refused_by_the_step_of_a_kind(
    practice: Workspace, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="'cpt-traces'"):
        pipeline._extract_kind(
            Layout(Workspace(tmp_path / "try")),
            practice.files_dir,
            "cpt-traces",
            {},
            None,
        )

    assert not (tmp_path / "try").exists()


def test_only_the_kinds_asked_are_extracted_in_their_order(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "try"

    result = _extract(
        practice, to, 8, 3, more=("--only", "dilatometer", "--only", "spt")
    )

    assert result.exit_code == 0, result.output
    assert "the chosen records 3, 8 (spt, dilatometer) into" in result.stdout
    assert _chosen(to)["records"] == [3, 8]
    assert _chosen(to)["kinds"] == ["spt", "dilatometer"]
    assert sorted(path.name for path in (to / "results").iterdir()) == [
        CHOSEN_RECORDS,
        "dilatometer",
        "record_index.csv.gz",
        "spt",
    ]
    compared = runner.invoke(app, ["compare", str(practice.root), str(to)])
    assert compared.exit_code == 0, compared.output


@pytest.mark.parametrize("given", [["--record", "3"], ["--to", "elsewhere"]])
def test_record_and_to_go_together(
    practice: Workspace, monkeypatch: pytest.MonkeyPatch, given: list[str]
) -> None:
    called: list[str] = []

    def reading(*arguments: object, **options: object) -> None:
        called.append("a step was run")

    monkeypatch.setattr(pipeline, "extract", reading)
    monkeypatch.setattr(pipeline, "extract_chosen_records", reading, raising=False)
    monkeypatch.setattr("geotech_extract.cli.load_config", reading)

    result = runner.invoke(app, ["extract", str(practice.root), *given])

    assert result.exit_code == 2
    assert (
        "--record and --to go together: --record names the records to extract,"
        " and --to the folder their results go into"
    ) in _words(result)
    assert called == []


@pytest.mark.parametrize("record", ["0", "-3"])
def test_a_record_id_below_1_is_refused(
    practice: Workspace, tmp_path: Path, record: str
) -> None:
    to = tmp_path / "try"

    result = runner.invoke(
        app, ["extract", str(practice.root), "--record", record, "--to", str(to)]
    )

    assert result.exit_code == 2
    assert "--record" in result.output
    assert not to.exists()


def _refused(practice: Workspace, to: Path, *records: int) -> str:
    """Extract records into a folder that must be refused; give the error's line.

    Nothing of the workspace may change, the folder is not made, and
    nothing in it is removed or changed.
    """
    before = _files(practice.root)
    made = to.exists() or to.is_symlink()
    held = _everything(to)

    result = _extract(practice, to, *records)

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert _files(practice.root) == before
    assert (to.exists() or to.is_symlink()) == made
    assert _everything(to) == held
    (line,) = result.stderr.splitlines()
    assert line.startswith("Error: ")
    return line.removeprefix("Error: ")


@pytest.mark.parametrize(
    "place", ["results", "results/try", ".", "x/../results/try", "a link to results"]
)
def test_a_destination_that_reaches_the_results_is_refused(
    practice: Workspace, tmp_path: Path, place: str
) -> None:
    if place == "a link to results":
        to = tmp_path / "try"
        to.symlink_to(practice.results_dir)
    else:
        to = practice.root / place

    line = _refused(practice, to, 3)

    assert line == (
        f"--to {to} is the workspace or is inside its results/"
        f" ({practice.results_dir}): the results of chosen records never go there,"
        " where a build would take them with the results of every record; give a"
        " folder elsewhere, outside the workspace's results/"
    )


def test_a_destination_among_the_source_files_is_refused(
    practice: Workspace,
) -> None:
    to = practice.files_dir / "try"

    line = _refused(practice, to, 3)

    assert line == (
        f"--to {to} is the folder of the source files or is inside it"
        f" ({practice.files_dir}): the results of chosen records never go there,"
        " among the files that the stages read; give a folder elsewhere"
    )


@pytest.mark.parametrize("place", [".", "nzgd/archive/try", "nzgd/try"])
def test_a_destination_under_the_source_root_is_refused(
    tmp_path: Path, place: str
) -> None:
    """Where only gex sync writes: the mirror, the archive and the store of a sync."""
    workspace = Workspace(tmp_path / "workspace")
    root = tmp_path / "shared"
    config = RunConfig("nzgd", {"root": "../shared"}, {}, {})
    to = root / place

    with pytest.raises(PipelineError) as refused:
        pipeline._refuse_a_place_of_the_source(
            workspace, config, root / "nzgd" / "mirror", to
        )

    assert str(refused.value) == (
        f"--to {to} is the folder of source.root or is inside it ({root}): the"
        " results of chosen records never go there, where only gex sync writes;"
        " give a folder elsewhere"
    )


@pytest.mark.parametrize("deeper", ["", "try"])
def test_a_destination_that_is_a_loop_of_links_is_refused(
    practice: Workspace, tmp_path: Path, deeper: str
) -> None:
    """A link to a link back to it leads to no folder: one line, nothing removed."""
    (tmp_path / "one").symlink_to(tmp_path / "other")
    (tmp_path / "other").symlink_to(tmp_path / "one")
    to = tmp_path / "one" / deeper if deeper else tmp_path / "one"

    line = _refused(practice, to, 3)

    assert line == (
        f"--to {to} cannot be followed to a folder: a link in it leads back to"
        " itself; give a new or empty folder"
    )
    assert (tmp_path / "one").readlink() == tmp_path / "other"


def test_a_destination_beside_the_source_root_is_taken(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path / "workspace")
    config = RunConfig("nzgd", {"root": "../shared"}, {}, {})

    pipeline._refuse_a_place_of_the_source(
        workspace, config, tmp_path / "shared" / "nzgd" / "mirror", tmp_path / "try"
    )


def test_a_destination_that_holds_the_workspace_is_refused_and_nothing_is_removed(
    practice: Workspace, tmp_path: Path
) -> None:
    """The workspace in the ``results/`` of an earlier chosen folder: kept whole."""
    earlier = tmp_path / "earlier"
    assert _extract(practice, earlier, 3).exit_code == 0
    to = tmp_path / "x"
    (to / "results").mkdir(parents=True)
    shutil.copy(earlier / "results" / CHOSEN_RECORDS, to / "results")
    inside = Workspace(to / "results" / "ws")
    shutil.copytree(practice.root, inside.root, symlinks=True)

    line = _refused(inside, to, 3)

    assert line == (
        f"--to {to} is or holds the workspace ({inside.root}): gex extract --record"
        f" first removes everything in {to / 'results'}, so it never takes such a"
        " folder; give a folder elsewhere"
    )
    assert Layout(inside).record_index.is_file()


@pytest.mark.parametrize(
    "place",
    [
        "the workspace",
        "the folder of the source files",
        "the folder of source.root",
        "the registry of ids",
    ],
)
def test_a_destination_that_holds_a_place_of_the_workspace_or_source_is_refused(
    tmp_path: Path, place: str
) -> None:
    """Each place lies inside ``--to``, which holds nothing else of them."""
    to = tmp_path / "outer"
    workspace = Workspace(tmp_path / "workspace")
    source_dir = tmp_path / "files"
    options: dict[str, str] = {}
    if place == "the workspace":
        workspace = Workspace(to / "workspace")
        held = workspace.root
    elif place == "the folder of the source files":
        source_dir = to / "files"
        held = source_dir
    elif place == "the folder of source.root":
        options = {"root": "../outer/shared"}
        held = to / "shared"
    else:
        options = {"id_registry": "../outer/ids/id_registry.db"}
        held = to / "ids" / "id_registry.db"
    config = RunConfig("nzgd", options, {}, {})

    with pytest.raises(PipelineError) as refused:
        pipeline._refuse_a_place_of_the_source(workspace, config, source_dir, to)

    assert str(refused.value) == (
        f"--to {to} is or holds {place} ({held}): gex extract --record first"
        f" removes everything in {to / 'results'}, so it never takes such a folder;"
        " give a folder elsewhere"
    )


def test_a_destination_beside_the_registry_of_ids_is_taken(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path / "workspace")
    config = RunConfig("nzgd", {"id_registry": "../ids/id_registry.db"}, {}, {})

    pipeline._refuse_a_place_of_the_source(
        workspace, config, workspace.root / "files", tmp_path / "try"
    )


def test_no_record_chosen_is_refused(practice: Workspace, tmp_path: Path) -> None:
    to = tmp_path / "try"

    with pytest.raises(ValueError, match="no record was chosen to extract"):
        pipeline.extract_chosen_records(
            practice, load_config(practice.config_path), [], to
        )

    assert not to.exists()


def test_a_folder_not_made_by_this_command_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "notes"
    to.mkdir()
    (to / "notes.txt").write_text("my notes\n")
    # A folder of results without the file of chosen records is no chosen
    # folder: it may be the results of a workspace.
    of_a_workspace = tmp_path / "copy"
    (of_a_workspace / "results").mkdir(parents=True)
    (of_a_workspace / "results" / "cpt_sheets.csv").write_text("nzgd_id\n")
    a_file = tmp_path / "a_file"
    a_file.write_text("text\n")

    assert _refused(practice, to, 3) == (
        f"--to {to} holds notes.txt, which gex extract --record did not write: move"
        " it out, or give a new or empty folder"
    )
    assert _refused(practice, of_a_workspace, 3) == (
        f"--to {of_a_workspace} holds a results/ without {CHOSEN_RECORDS}, which gex"
        " extract --record did not write: move it out, or give a new or empty folder"
    )
    assert (to / "notes.txt").read_text() == "my notes\n"
    assert (of_a_workspace / "results" / "cpt_sheets.csv").is_file()
    assert _refused(practice, a_file, 3) == (
        f"--to {a_file} is not a folder: give a new or empty folder"
    )


def test_an_earlier_chosen_folder_with_another_file_beside_results_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    """The words name what was found beside ``results/``, which is kept."""
    to = tmp_path / "try"
    assert _extract(practice, to, 3).exit_code == 0
    (to / "notes.txt").write_text("my notes\n")

    line = _refused(practice, to, 1)

    assert line == (
        f"--to {to} holds notes.txt, which gex extract --record did not write: move"
        " it out, or give a new or empty folder"
    )


@pytest.mark.parametrize(
    ("added", "named"),
    [
        ("notes.txt", "notes.txt"),
        ("my_analysis/plot.csv", "my_analysis"),
        ("statements/cpt.json", "statements"),
        ("cpt_sheets.csv.old", "cpt_sheets.csv.old"),
    ],
)
def test_an_earlier_chosen_folder_with_files_of_the_person_in_results_is_kept(
    practice: Workspace, tmp_path: Path, added: str, named: str
) -> None:
    """A name in ``results/`` that this command never writes: nothing is removed."""
    to = tmp_path / "try"
    assert _extract(practice, to, 3).exit_code == 0
    path = to / "results" / added
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("the person's own\n")

    line = _refused(practice, to, 1)

    assert line == (
        f"--to {to} holds in results/ something that gex extract --record did not"
        f" write ({named}): move it out, or give a new or empty folder"
    )
    assert path.read_text() == "the person's own\n"
    assert (to / "results" / "spt" / "records" / "ags" / "3.json").is_file()


def test_a_results_folder_that_is_a_link_is_refused_and_not_removed_through(
    practice: Workspace, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    assert _extract(practice, elsewhere, 3).exit_code == 0
    kept = _files(elsewhere)
    to = tmp_path / "try"
    to.mkdir()
    (to / "results").symlink_to(elsewhere / "results")

    line = _refused(practice, to, 1)

    assert line == (
        f"--to {to} holds results/ as a link to another folder, which gex extract"
        " --record never removes: give a new or empty folder"
    )
    assert _files(elsewhere) == kept


def test_an_earlier_chosen_folder_is_made_anew(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "try"
    assert _extract(practice, to, 3).exit_code == 0
    assert (to / "results" / "spt" / "records" / "ags" / "3.json").is_file()

    result = _extract(practice, to, 1, more=("--only", "cpt"))

    assert result.exit_code == 0, result.output
    assert _chosen(to)["records"] == [1]
    assert _chosen(to)["kinds"] == ["cpt"]
    records = set(_index_rows(to / "results" / "record_index.csv.gz")["nzgd_id"])
    assert records == {"1"}
    # Nothing of the earlier kinds stays: what the second run does not
    # clear is gone too.
    assert sorted(path.name for path in (to / "results").iterdir()) == [
        CHOSEN_RECORDS,
        "cpt_sheets.csv",
        "cpt_trace",
        "failed_cpt_trace",
        "record_index.csv.gz",
        "supplemental_values",
    ]
    named = {path.name.split(".")[0] for path in to.rglob("*") if path.is_file()}
    assert "3" not in named
    assert "1" in named


@pytest.mark.parametrize("left", [(), (f"{CHOSEN_RECORDS}.0123456789abcdef.part",)])
def test_a_folder_left_by_a_run_killed_before_its_file_of_chosen_records_is_taken(
    practice: Workspace, tmp_path: Path, left: tuple[str, ...]
) -> None:
    """Killed after it made results/, before chosen_records.json took its name."""
    to = tmp_path / "try"
    (to / "results").mkdir(parents=True)
    for name in left:
        (to / "results" / name).write_text("half written\n")

    result = _extract(practice, to, 3)

    assert result.exit_code == 0, result.output
    assert _chosen(to)["records"] == [3]
    assert not any((to / "results" / name).exists() for name in left)


def test_a_folder_of_a_killed_run_that_holds_anything_else_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "try"
    (to / "results").mkdir(parents=True)
    (to / "results" / f"{CHOSEN_RECORDS}.0123456789abcdef.part").write_text("half\n")
    (to / "results" / "notes.txt").write_text("my notes\n")

    line = _refused(practice, to, 3)

    assert line == (
        f"--to {to} holds a results/ without {CHOSEN_RECORDS}, which gex extract"
        " --record did not write: move it out, or give a new or empty folder"
    )


def test_what_a_killed_run_left_of_its_own_files_is_taken(
    practice: Workspace, tmp_path: Path
) -> None:
    """A file under its temporary name, beside a file of the folder's top."""
    to = tmp_path / "try"
    assert _extract(practice, to, 3).exit_code == 0
    left = [
        to / "results" / f"{name}.0123456789abcdef.part"
        for name in ("cpt_sheets.csv", CHOSEN_RECORDS)
    ]
    for path in left:
        path.write_text("half written\n")

    result = _extract(practice, to, 1)

    assert result.exit_code == 0, result.output
    assert not any(path.exists() for path in left)


def test_a_folder_that_holds_every_name_of_a_whole_extraction_is_taken(
    practice: Workspace, tmp_path: Path
) -> None:
    """Every name at the top of a whole extraction's results/ but the statements.

    So a stage that gains a file or a folder at the top of ``results/``
    and is not named among the places of the stages (``_STAGES``) fails here.
    """
    to = tmp_path / "try"
    shutil.copytree(
        practice.results_dir,
        to / "results",
        symlinks=True,
        ignore=lambda folder, names: (
            ["statements"] if folder == str(practice.results_dir) else []
        ),
    )
    assert _extract(practice, tmp_path / "earlier", 3).exit_code == 0
    shutil.copy(tmp_path / "earlier" / "results" / CHOSEN_RECORDS, to / "results")

    result = _extract(practice, to, 1)

    assert result.exit_code == 0, result.output
    assert _chosen(to)["records"] == [1]


@pytest.mark.parametrize("stopped_at", ["the stamp of the code", "the record index"])
def test_a_chosen_extraction_stopped_before_its_index_leaves_a_folder_that_is_taken(
    practice: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stopped_at: str,
) -> None:
    """The file of chosen records is written before anything else in the folder."""
    to = tmp_path / "try"

    def stopping(*arguments: object, **options: object) -> None:
        raise PipelineError("stopped")

    if stopped_at == "the stamp of the code":
        monkeypatch.setattr(pipeline.provenance, "stamp", stopping)
    else:
        writing = pd.DataFrame.to_csv

        def stopping_at_the_index(
            frame: pd.DataFrame, path: Any = None, *rest: Any, **options: Any
        ) -> Any:
            if path == Layout(Workspace(to)).record_index:
                stopping()
            return writing(frame, path, *rest, **options)

        monkeypatch.setattr(pd.DataFrame, "to_csv", stopping_at_the_index)
    assert _extract(practice, to, 3).exit_code == 1
    monkeypatch.undo()

    result = _extract(practice, to, 3)

    assert result.exit_code == 0, result.output
    assert _chosen(to)["ended_at"] is not None


def test_an_empty_folder_is_taken(practice: Workspace, tmp_path: Path) -> None:
    to = tmp_path / "empty"
    to.mkdir()

    assert _extract(practice, to, 1).exit_code == 0
    assert _chosen(to)["records"] == [1]


def test_a_record_not_in_the_index_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    line = _refused(practice, tmp_path / "try", 3, 99)

    assert line == (
        f"record 99 is not in the record index {Layout(practice).record_index}:"
        " a chosen record is a record of the index"
    )


def test_a_record_without_source_files_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    line = _refused(practice, tmp_path / "try", synthetic_workspace.NO_FILES)

    assert line == (
        f"record {synthetic_workspace.NO_FILES} has no folder of source files in"
        f" {practice.files_dir}: there is nothing of it to extract"
    )


def test_a_workspace_without_a_record_index_is_refused(
    practice: Workspace, tmp_path: Path
) -> None:
    bare = Workspace(tmp_path / "bare")
    shutil.copytree(practice.root, bare.root, symlinks=True)
    Layout(bare).record_index.unlink()

    line = _refused(bare, tmp_path / "try", 3)

    assert line == (
        f"the record index not found at {Layout(bare).record_index};"
        " run `gex index` first"
    )


def test_an_index_without_its_statement_is_refused_as_extract_refuses_it(
    practice: Workspace, tmp_path: Path
) -> None:
    bare = Workspace(tmp_path / "bare")
    shutil.copytree(practice.root, bare.root, symlinks=True)
    Layout(bare).statement("index").unlink()

    line = _refused(bare, tmp_path / "try", 3)
    whole = runner.invoke(app, ["extract", str(bare.root), "--only", "spt"])

    assert line.startswith("there is no statement of what the record index at ")
    assert whole.exit_code == 1
    assert whole.stderr.splitlines() == [f"Error: {line}"]


def test_the_chosen_folder_has_no_statement(
    practice: Workspace, tmp_path: Path
) -> None:
    to = tmp_path / "try"

    assert _extract(practice, to, 3).exit_code == 0

    assert not (to / "results" / "statements").exists()
    assert not (to / "databases").exists()
    assert not (to / "config.toml").exists()
    built = runner.invoke(app, ["build-db", str(to)])
    assert built.exit_code == 1


def test_a_chosen_extraction_that_stops_leaves_ended_at_null(
    practice: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stopping(*arguments: object, **options: object) -> None:
        raise PipelineError("the stage stopped")

    monkeypatch.setattr(
        "geotech_extract.dilatometer.run.extract_dilatometer_tests", stopping
    )
    to = tmp_path / "try"

    result = _extract(practice, to, 7)

    assert result.exit_code == 1
    # The kinds before it ran, and showed their progress.
    assert result.stderr.splitlines()[-1] == "Error: the stage stopped"
    chosen = _chosen(to)
    assert chosen["records"] == [7]
    assert chosen["ended_at"] is None
    compared = runner.invoke(app, ["compare", str(practice.root), str(to)])
    assert compared.exit_code == 2
    assert f"{to / 'results'} holds chosen records whose extraction did not end" in (
        _words(compared)
    )
