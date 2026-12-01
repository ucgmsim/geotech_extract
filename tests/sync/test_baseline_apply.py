"""``gex sync baseline --apply``: the plan of a dry run carried out, on real folders.

Every test makes a held folder and a source's folder in ``tmp_path``, makes
the dry run against the made-up API, and applies its plan. A stop is made by
one primitive (``os.rename``, ``move_new``, ``os.rmdir``, a writer of the
store, ``write_catalog``) patched to raise :class:`_Crash` at its n-th call,
which nothing in the apply catches, as a killed process would leave things;
the next ``--apply`` must finish, and end as an apply that never stopped.
"""

import errno
import hashlib
import os
import shutil
import stat
from collections import Counter
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

import pytest

from geotech_extract import fileio
from geotech_extract.sync import adopt, apply, model
from geotech_extract.sync import baseline as b
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.store import Store
from geotech_extract.sync.times import utc_text
from tests.sync.fake_api import KEY, START, file_entry, record
from tests.sync.test_baseline_run import (
    NEW,
    OLD,
    A,
    B,
    C,
    D,
    E,
    F,
    G,
    Site,
    _a_row_the_store_refuses,
    _earlier,
    _every_outcome,
    _flat,
    _put,
    _site,
    _snapshot,
)

RUN = model.run_name(utc_text(START), 1)
"""The name of the baseline every test applies: the first run, begun at START."""
MOVES = 10
"""The moves of the plan of :func:`_planned`: 2 renames and 8 archives."""
HEADER = ["place_in_archive", "was_at", "reason", "file_id", "bytes"]
MADE_UP = b"made up"


class _Crash(Exception):  # noqa: N818 - it stands for a process killed
    """A stop that nothing in the apply catches, as a killed process."""


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The key, for the dry runs: the apply reads none."""
    monkeypatch.setenv("NZGD_API_KEY", KEY)


def _planned(tmp_path: Path) -> Site:
    """A site whose folder gives every line of the table, with an empty folder
    too, and its dry run made."""
    site = _every_outcome(tmp_path)
    (site.held / "88").mkdir()
    site.baseline()
    return site


def _apply(site: Site, *, mirror: Path | None = None) -> None:
    site.baseline(apply=True, mirror=mirror)


def _tree(*folders: Path, root: Path) -> dict[str, bytes]:
    """Every file under the folders, by its path relative to ``root``."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in folders
        if folder.exists()
        for path in sorted(folder.rglob("*"))
        if not path.is_dir()
    }


def _by_inode(*folders: Path, leave_out: Collection[Path] = ()) -> dict[int, str]:
    """The SHA-256 of every regular file under the folders, by its inode."""
    found = {}
    for folder in folders:
        for here, _, names in os.walk(folder):
            for name in names:
                path = Path(here) / name
                if path in leave_out:
                    continue
                state = path.lstat()
                assert stat.S_ISREG(state.st_mode), path
                assert state.st_ino not in found, path
                found[state.st_ino] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def _one_name_each(*folders: Path) -> None:
    """Every regular file has one name, and no temporary name is left."""
    for folder in folders:
        for here, _, names in os.walk(folder):
            for name in names:
                path = Path(here) / name
                assert not name.endswith((".moving", ".part")), path
                assert path.lstat().st_nlink == 1, path


def _manifest(site: Site) -> list[list[str]]:
    text = (site.layout.archive_dir(RUN) / "manifest.tsv").read_text(encoding="utf-8")
    assert text.endswith("\n")
    return [line.split("\t") for line in text.splitlines()]


def _end_state(site: Site) -> dict[str, Any]:
    """What an apply leaves: every file's name and bytes (the manifest's
    among them), the mirror's folders, the old folder's place, the rows of
    ``record`` and ``file`` whole, the actions' marks, the runs and the
    catalog's bytes."""
    layout = site.layout
    with Store(layout.store) as store:
        sql = store.connection_for_tests
        rows = {
            "records": sql.execute(
                "SELECT * FROM record ORDER BY record_id"
            ).fetchall(),
            "files": sql.execute(
                "SELECT * FROM file ORDER BY record_id, file_id"
            ).fetchall(),
            "actions": sql.execute(
                "SELECT seq, kind, done_at IS NOT NULL FROM action ORDER BY seq"
            ).fetchall(),
            "runs": sql.execute(
                "SELECT run_id, kind, phase, ended_at IS NOT NULL FROM run"
            ).fetchall(),
        }
    return {
        "tree": _tree(layout.mirror, layout.archive, root=layout.root),
        "folders": sorted(
            path.relative_to(layout.root).as_posix()
            for path in layout.mirror.rglob("*")
            if path.is_dir()
        ),
        "held there": site.held.exists(),
        "catalog": layout.catalog.read_bytes(),
        **rows,
    }


def _kinds_of_events(site: Site) -> list[str]:
    return site.kinds_of_events()


KEPT = {
    "mirror/1/a.pdf": MADE_UP,
    "mirror/1/b.pdf": MADE_UP,
    "mirror/1/c.pdf": b"the API's copy",
}
"""The mirror once the plan of :func:`_planned` is carried out."""
ARCHIVED = {
    f"archive/{RUN}/_loose/loose.txt": MADE_UP,
    f"archive/{RUN}/1/c.pdf": b"crawler's",
    f"archive/{RUN}/1/d.pdf": b"",
    f"archive/{RUN}/1/e.pdf": MADE_UP,
    f"archive/{RUN}/1/report v1.pdf": MADE_UP,
    f"archive/{RUN}/4/x.pdf": MADE_UP,
    f"archive/{RUN}/5/y.pdf": MADE_UP,
    f"archive/{RUN}/77/z.pdf": MADE_UP,
}
"""The archive once the plan of :func:`_planned` is carried out, but its manifest."""
MANIFEST = [
    HEADER,
    [
        f"archive/{RUN}/_loose/loose.txt",
        "mirror/loose.txt",
        b.RECORD_IN_NO_CATALOG,
        "",
        "7",
    ],
    [f"archive/{RUN}/1/c.pdf", "mirror/1/c.pdf", b.SECOND_COPY, C, "9"],
    [f"archive/{RUN}/1/d.pdf", "mirror/1/d.pdf", b.EMPTY_COPY, D, "0"],
    [f"archive/{RUN}/1/e.pdf", "mirror/1/e.pdf", b.ONE_FILE_TWO_IDS, "", "7"],
    [
        f"archive/{RUN}/1/report v1.pdf",
        "mirror/1/report v1.pdf",
        b.NOT_LISTED_FOR_RECORD,
        "",
        "7",
    ],
    [f"archive/{RUN}/4/x.pdf", "mirror/4/x.pdf", b.RECORD_NOT_LISTED, "", "7"],
    [f"archive/{RUN}/5/y.pdf", "mirror/5/y.pdf", b.RECORD_NOT_LISTED, "", "7"],
    [f"archive/{RUN}/77/z.pdf", "mirror/77/z.pdf", b.RECORD_IN_NO_CATALOG, "", "7"],
]


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


# The apply.


def test_the_apply_carries_out_the_plan_and_records_what_is_held(
    tmp_path: Path,
) -> None:
    site = _planned(tmp_path)

    _apply(site)

    layout = site.layout
    assert not site.held.exists()
    assert _tree(layout.mirror, root=layout.root) == KEPT
    archived = _tree(layout.archive, root=layout.root)
    assert archived.pop(f"archive/{RUN}/manifest.tsv")
    assert archived == ARCHIVED
    assert _manifest(site) == MANIFEST
    assert sorted(
        path.relative_to(layout.root).as_posix()
        for path in layout.mirror.rglob("*")
        if path.is_dir()
    ) == ["mirror/1"]
    with Store(layout.store) as store:
        assert [
            (known.record_id, known.type, known.status, known.first_seen_run)
            for known in store.known_records()
        ] == [
            (1, "CPT", model.LISTED, 1),
            (2, "CPT", model.LISTED, 1),
            (3, "BH", model.LISTED, 1),
            (4, "CPT", model.NOT_LISTED, None),
            (5, "CPT", model.NOT_LISTED, None),
        ]
        assert [
            (
                known.record_id,
                known.file_id,
                known.status,
                known.stored_name,
                known.place,
                known.bytes,
                known.sha256,
                known.held_modified_at,
            )
            for known in store.known_files()
        ] == [
            (1, A, model.HELD, "a.pdf", "mirror/1/a.pdf", 7, _sha(MADE_UP), _at(OLD)),
            (1, B, model.HELD, "b.pdf", "mirror/1/b.pdf", 7, _sha(MADE_UP), _at(OLD)),
            (
                1,
                C,
                model.HELD,
                "c.pdf",
                "mirror/1/c.pdf",
                14,
                _sha(b"the API's copy"),
                _at(NEW),
            ),
            (1, D, model.TO_FETCH, None, None, None, None, None),
            (1, E, model.TO_FETCH, None, None, None, None, None),
            (1, F, model.TO_FETCH, None, None, None, None, None),
            (2, G, model.TO_FETCH, None, None, None, None, None),
        ]
        assert list(store.files_without_hash()) == []
        pending = store.pending_actions(1)
        assert {action.kind for _, action in pending} == {model.FETCH}
        assert len(pending) == 4
    catalog = b.read_earlier_catalog(layout.catalog)
    assert sorted(catalog) == [1, 2, 3, 4, 5]
    assert catalog[4]["State"] == catalog[5]["State"] == "no_longer_in_nzgd"
    assert catalog[1]["State"] == catalog[2]["State"] == "Published"
    assert site.runs() == [(1, model.KIND_BASELINE, model.DONE, "", utc_text(START))]


def _at(modified_ns: int) -> str:
    return utc_text(modified_ns // 1_000_000_000)


def test_the_apply_changes_no_files_bytes_and_deletes_nothing(tmp_path: Path) -> None:
    site = _planned(tmp_path)
    layout = site.layout
    before = _by_inode(site.held)
    contents = Counter(_tree(site.held, root=site.held).values())
    assert len(before) == 11

    _apply(site)

    manifest = layout.archive_dir(RUN) / "manifest.tsv"
    assert _by_inode(layout.mirror, layout.archive, leave_out=[manifest]) == before
    after = _tree(layout.mirror, layout.archive, root=layout.root)
    del after[f"archive/{RUN}/manifest.tsv"]
    assert Counter(after.values()) == contents
    _one_name_each(layout.mirror, layout.archive)


def test_the_report_says_what_was_done(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _planned(tmp_path)
    capsys.readouterr()

    _apply(site)

    report = site.report()
    flat = _flat(report)
    assert report.startswith(f"gex sync baseline, applied: run {RUN} of nzgd")
    assert "What adopting the folder did, a line for each outcome:" in report
    assert "15 in all: 11 entries of the folder and 4 files to fetch" in flat
    (done,) = [
        n for n, line in enumerate(report.splitlines()) if line == "What was done:"
    ]
    part = _flat("\n".join(report.splitlines()[done:]))
    assert (
        f"The apply began at {utc_text(START)} and ended at {utc_text(START)}" in part
    )
    assert f"{site.held} became the mirror {site.layout.mirror}" in part
    assert "10 files moved: 2 renamed in the mirror, 8 to the archive" in part
    assert f"{site.layout.archive_dir(RUN)}" in part
    assert f"{site.layout.archive_dir(RUN) / 'manifest.tsv'}" in part
    assert "3 held files hashed, 28 bytes in all" in part
    assert f"{site.layout.catalog}: 5 records" in part
    assert (
        "4 files to fetch: the baseline's fetches stay pending in it, and the"
        " files are left to fetch; this version's gex sync run plans their fetch"
        in part
    )
    assert "fetches them" not in flat
    assert "Nothing was changed" not in report
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"baseline {RUN} applied: 10 files moved")
    assert "(2 renamed, 8 to the archive)" in lines[0]
    assert "3 files hashed (28 bytes)" in lines[0]
    assert f"the catalog of 5 records written to {site.layout.catalog}" in lines[0]
    assert str(site.run_dir() / "report.txt") in lines[0]


def test_the_apply_logs_its_steps_and_how_far_the_hashes_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    monkeypatch.setattr(adopt, "_HASH_PROGRESS_EVERY", 2)

    _apply(site)

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert f"baseline {RUN} of nzgd, at phase plan, applied by gex" in log
    assert f"{site.held} became the mirror" in log
    assert "carrying out 10 actions" in log
    assert "removed 1 empty folder of the mirror" in log
    assert "2 files hashed so far" in log
    assert "hashed 3 files" in log
    assert "wrote the catalog of 5 records" in log
    assert f"baseline {RUN} applied" in log


def test_the_apply_makes_no_request_and_reads_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    asked = len(site.fake.requests)
    monkeypatch.delenv("NZGD_API_KEY")

    _apply(site)

    assert site.fake.requests[asked:] == []
    assert site.runs()[0][2] == model.DONE


@pytest.mark.parametrize("given", ["the folder adopted", "another folder"])
def test_after_the_apply_another_apply_or_dry_run_is_refused(
    tmp_path: Path, given: str
) -> None:
    site = _planned(tmp_path)
    _apply(site)
    end = _end_state(site)
    asked = len(site.fake.requests)
    mirror = site.held
    if given == "another folder":
        mirror = tmp_path / "another folder"
        mirror.mkdir()

    for applying in (True, False):
        with pytest.raises(SyncStop, match="already applied") as raised:
            site.baseline(apply=applying, mirror=mirror)

        assert f"baseline {RUN}" in str(raised.value)

    assert site.fake.requests[asked:] == []
    assert _end_state(site) == end


def test_a_record_created_in_the_year_1_is_adopted_to_the_end(tmp_path: Path) -> None:
    # 0001-01-01T00:00:00 is what a .NET service gives for a date never set.
    rows = [
        record(1, "CPT", files=[file_entry(A, "a.pdf"), file_entry(B, "b.pdf")]),
        record(2, "BH", CreatedOn="0001-01-01T00:00:00Z"),
    ]
    site = _site(tmp_path, rows)
    _put(site.held, "1/a.pdf")
    _put(site.held, "1/old b.pdf")
    _put(site.held, "1/junk.pdf")
    site.baseline()

    _apply(site)

    assert site.runs()[0][2] == model.DONE
    with Store(site.layout.store) as store:
        created = {known.record_id: known.created_at for known in store.known_records()}
    assert created[2] == "0001-01-01T00:00:00Z"


# What the apply refuses before it moves anything.


def test_apply_without_a_dry_run_is_refused_and_makes_nothing(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="no baseline waits to be applied"):
        _apply(site)

    assert site.fake.requests == []
    assert list((tmp_path / "data").iterdir()) == []
    assert _snapshot(site.held) == before


def test_apply_after_a_baseline_ended_without_a_plan_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.fake.answer(1, 200, body=b"10")
    site.fake.answer(4, 200, body=b"10")
    with pytest.raises(SyncStop, match="the listing is short"):
        site.baseline()
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="no baseline waits to be applied"):
        _apply(site)

    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []


def test_apply_of_a_baseline_whose_dry_run_has_not_made_its_plan_is_refused(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(n, "CPT") for n in range(1, 121)])
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()

    with pytest.raises(SyncStop, match="at phase list") as raised:
        _apply(site)

    assert "dry run" in str(raised.value)
    assert site.runs() == [(1, model.KIND_BASELINE, model.LIST, "", None)]


def _nothing_moved(site: Site, before: list[Any]) -> None:
    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    assert not (site.run_dir() / adopt.ROWS_FILE).exists()
    with Store(site.layout.store) as store:
        assert list(store.known_records()) == []
        assert list(store.known_files()) == []
        assert store.pending_actions(1) == [
            (seq, action) for seq, action in enumerate(store.actions(1), start=1)
        ]
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]


@pytest.mark.parametrize("change", ["added", "removed", "renamed"])
def test_a_folder_changed_after_the_dry_run_is_refused_before_any_move(
    tmp_path: Path, change: str
) -> None:
    site = _planned(tmp_path)
    if change == "added":
        _put(site.held, "1/a later file.pdf")
    elif change == "removed":
        (site.held / "1" / "a.pdf").unlink()
    else:
        (site.held / "1" / "report v1.pdf").rename(site.held / "1" / "report v2.pdf")
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="is not the plan of baseline") as raised:
        _apply(site)

    assert "nothing was moved" in str(raised.value)
    _nothing_moved(site, before)
    assert _kinds_of_events(site)[-2:] == ["taken up", "stopped"]


@pytest.mark.parametrize("which", ["other names", "earlier catalog", "folder"])
def test_apply_given_other_inputs_than_the_plans_is_refused(
    tmp_path: Path, which: str
) -> None:
    site = _planned(tmp_path)
    mirror = None
    if which == "other names":
        site.other_names = None
    elif which == "earlier catalog":
        assert site.earlier is not None
        copy = tmp_path / "the same catalog.csv.gz"
        shutil.copyfile(site.earlier, copy)
        site.earlier = copy
    else:
        mirror = tmp_path / "a copy of held"
        shutil.copytree(site.held, mirror)
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="the plan of baseline .* was made from"):
        _apply(site, mirror=mirror)

    _nothing_moved(site, before)


def test_apply_while_a_noted_miss_answered_is_refused(tmp_path: Path) -> None:
    site = _planned(tmp_path)
    with Store(site.layout.store) as store:
        store.note_miss(1, 99, True)
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="record 99") as raised:
        _apply(site)

    assert "answered" in str(raised.value)
    _nothing_moved(site, before)


@pytest.mark.parametrize("change", ["another filesystem", "a symbolic link"])
def test_the_folder_is_checked_again_right_before_it_is_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    site = _planned(tmp_path)
    before = _snapshot(site.held)
    matched: list[int] = []
    real_keep, real_device = adopt._write_rows, adopt._device
    aside = tmp_path / "held, aside"

    def keep(*args: Any, **kwargs: Any) -> None:
        # The plan is made again and the engine has looked at it: the folder
        # changes after both, before it is moved.
        real_keep(*args, **kwargs)
        matched.append(1)
        if change == "a symbolic link":
            site.held.rename(aside)
            site.held.symlink_to(aside, target_is_directory=True)

    def device(path: Path) -> int:
        if matched and change == "another filesystem" and path == site.held.resolve():
            return real_device(path) + 1
        return real_device(path)

    monkeypatch.setattr(adopt, "_write_rows", keep)
    monkeypatch.setattr(adopt, "_device", device)

    with pytest.raises(SyncStop, match=change.split()[-1]):
        _apply(site)

    assert matched == [1]
    if change == "a symbolic link":
        assert _snapshot(aside) == before
        site.held.unlink()
        aside.rename(site.held)
    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert site.runs()[0][2] == model.APPLY
    monkeypatch.undo()

    _apply(site)

    assert _tree(site.layout.mirror, root=site.layout.root) == KEPT


@pytest.mark.parametrize("case", ["both hold entries", "neither holds it"])
def test_a_folder_and_a_mirror_no_stop_could_have_left_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    site = _planned(tmp_path)
    _crash_at_call(os, "rename", 1)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    if case == "both hold entries":
        _put(site.layout.mirror, "9/a stranger.pdf")
    else:
        site.held.rename(tmp_path / "held elsewhere")

    with pytest.raises(SyncStop, match=case.split()[0]):
        _apply(site)

    assert site.runs()[0][2] == model.APPLY
    assert list(site.layout.archive.iterdir()) == []


def test_a_held_file_changed_before_the_rows_are_written_stops_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _crash_at_call(Store, "put_records", 1)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    with (site.layout.mirror / "1" / "b.pdf").open("ab") as appended:
        appended.write(b" and more")

    with pytest.raises(SyncStop, match="mirror/1/b.pdf") as raised:
        _apply(site)

    assert "the rows are not written" in str(raised.value)
    with Store(site.layout.store) as store:
        assert list(store.known_files()) == []


def test_a_held_file_changed_before_it_is_hashed_stops_the_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _crash_at_call(Store, "set_file_hash", 1)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    with (site.layout.mirror / "1" / "a.pdf").open("ab") as appended:
        appended.write(b" and more")

    with pytest.raises(SyncStop, match="mirror/1/a.pdf") as raised:
        _apply(site)

    assert "16 bytes, not the 7" in str(raised.value)
    with Store(site.layout.store) as store:
        assert len(list(store.files_without_hash())) == 3
    assert site.runs()[0][2] == model.APPLY


def test_rows_that_cannot_be_read_stop_the_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    # After the move: before it, the rows are kept anew from a new matching.
    _crash_at_call(Store, "put_records", 1)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    (site.run_dir() / adopt.ROWS_FILE).write_text("{not json", encoding="utf-8")

    with pytest.raises(SyncStop, match="cannot be read"):
        _apply(site)

    with Store(site.layout.store) as store:
        assert list(store.known_records()) == []


@pytest.mark.parametrize("given", ["the folder adopted", "another folder"])
@pytest.mark.parametrize(
    ("stop", "phase"),
    [(("set_file_hash", 2), model.APPLY), (("write_catalog", 1), model.CATALOG)],
)
def test_a_dry_run_of_a_baseline_being_applied_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: tuple[str, int],
    phase: str,
    given: str,
) -> None:
    site = _planned(tmp_path)
    name, n = stop
    _crash_at_call(Store if name == "set_file_hash" else adopt, name, n)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    monkeypatch.setenv("NZGD_API_KEY", KEY)
    asked = len(site.fake.requests)
    assert not site.held.exists()
    mirror = site.held
    if given == "another folder":
        mirror = tmp_path / "another folder"
        mirror.mkdir()

    with pytest.raises(SyncStop, match=f"phase {phase}") as raised:
        site.baseline(mirror=mirror)

    assert "--apply takes it up" in str(raised.value)
    assert site.fake.requests[asked:] == []


def test_an_earlier_catalog_changed_in_place_after_the_dry_run_is_refused(
    tmp_path: Path,
) -> None:
    site = _planned(tmp_path)
    assert site.earlier is not None
    edited = _earlier(
        tmp_path / "edited.csv.gz", published=(1, 2, 5, 6), not_listed=(4,)
    )
    shutil.copyfile(edited, site.earlier)
    before = _snapshot(site.held)

    with pytest.raises(SyncStop, match="record 6 .* was not asked for"):
        _apply(site)

    _nothing_moved(site, before)


def test_a_move_made_and_not_recorded_is_found_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _crash_at_call(os, "rename", 1, after=True)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    assert not site.held.exists()
    assert adopt.EVENT_FOLDER_MOVED not in _kinds_of_events(site)

    _apply(site)

    (words,) = [
        words for kind, words in site.events() if kind == adopt.EVENT_FOLDER_MOVED
    ]
    assert f"{site.held} became the mirror" in words
    assert "found moved" in words
    assert _tree(site.layout.mirror, root=site.layout.root) == KEPT


def test_a_folder_moved_and_there_again_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _crash_at_move(1, linked=False)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    site.held.mkdir()

    with pytest.raises(SyncStop, match="is there again"):
        _apply(site)

    assert site.runs()[0][2] == model.APPLY


def test_a_stop_after_everything_went_to_the_archive_is_taken_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, [record(1, "CPT", files=[file_entry(A, "a.pdf")])])
    _put(site.held, "1/a stray.pdf")
    _put(site.held, "loose.txt")
    site.baseline()
    _crash_at_call(Store, "put_records", 1)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    assert list(site.layout.mirror.iterdir()) == []

    _apply(site)

    assert site.runs()[0][2] == model.DONE
    assert _tree(site.layout.archive, root=site.layout.root).keys() == {
        f"archive/{RUN}/1/a stray.pdf",
        f"archive/{RUN}/_loose/loose.txt",
        f"archive/{RUN}/manifest.tsv",
    }
    with Store(site.layout.store) as store:
        assert [known.status for known in store.known_files()] == [model.TO_FETCH]


def test_a_take_up_in_the_middle_of_the_hashes_hashes_only_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _crash_at_call(Store, "set_file_hash", 3)(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    hashed: list[Path] = []
    real = fileio.sha256_file

    def counting(path: Path) -> str:
        hashed.append(path)
        return real(path)

    monkeypatch.setattr(adopt, "sha256_file", counting)

    _apply(site)

    assert hashed == [site.layout.mirror / "1" / "c.pdf"]
    assert _kinds_of_events(site).count(adopt.EVENT_ROWS_WRITTEN) == 1


# The folder changed while an apply waits before its move.

NEWER = NEW + 10**18
"""A modification time later than NEW."""


def _refused_rename(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop a first --apply at the folder's rename, which the system refuses:
    the baseline is left at APPLY with its folder where it was."""
    real = os.rename
    held = site.held.resolve()

    def refusing(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
        if Path(source) == held:
            raise PermissionError(errno.EACCES, "Permission denied (made up)")
        real(source, target, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "rename", refusing)
        with pytest.raises(PermissionError):
            _apply(site)
    assert site.held.is_dir()
    assert site.runs()[0][2] == model.APPLY


def _not_moved_at_apply(site: Site) -> None:
    """The folder is where it was, the baseline at APPLY, nothing moved and no
    row written."""
    assert site.held.is_dir()
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    assert site.runs()[0][2] == model.APPLY
    with Store(site.layout.store) as store:
        assert list(store.known_records()) == []
        assert list(store.known_files()) == []
        assert len(store.pending_actions(1)) == len(store.actions(1))


@pytest.mark.parametrize(
    "change",
    [
        "a file added",
        "a kept file removed",
        "the newest copy flipped",
        "a file put at a rename's target",
    ],
)
def test_a_folder_changed_while_the_apply_waits_before_its_move_stops_it_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    if change == "a file added":
        _put(site.held, "2/added later.pdf", b"added after the plan", modified=NEWER)
    elif change == "a kept file removed":
        (site.held / "1" / "a.pdf").unlink()
    elif change == "the newest copy flipped":
        os.utime(site.held / "1" / "c.pdf", ns=(NEWER, NEWER))
    else:
        _put(site.held, "1/b.pdf", b"put there later", modified=NEWER)
    files = _tree(site.held, root=site.held)

    with pytest.raises(SyncStop, match="is not the plan of baseline") as raised:
        _apply(site)

    words = str(raised.value)
    assert "nothing was moved" in words
    assert "put the folder back as the plan has it" in words
    assert _tree(site.held, root=site.held) == files
    _not_moved_at_apply(site)

    with pytest.raises(SyncStop, match="is not the plan of baseline"):
        _apply(site)

    _not_moved_at_apply(site)


def test_a_kept_file_grown_while_the_apply_waits_before_its_move_is_known_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    grown = b"made up, and grown since the plan"
    _put(site.held, "1/a.pdf", grown)

    _apply(site)

    assert site.runs()[0][2] == model.DONE
    assert (site.layout.mirror / "1" / "a.pdf").read_bytes() == grown
    with Store(site.layout.store) as store:
        (known,) = [f for f in store.known_files() if f.place == "mirror/1/a.pdf"]
    assert (known.bytes, known.sha256) == (len(grown), _sha(grown))


def test_an_apply_whose_rename_was_refused_ends_as_one_that_never_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uninterrupted: dict[str, Any]
) -> None:
    site = _planned(tmp_path)
    _refused_rename(site, monkeypatch)
    site.time.now += 600

    _apply(site)

    assert _end_state(site) == uninterrupted
    assert _kinds_of_events(site).count(adopt.EVENT_APPLYING) == 2
    assert (
        f"The apply began at {utc_text(START)} and ended at {utc_text(START + 600)}"
        in _flat(site.report())
    )


@pytest.mark.parametrize("when", ["after the dry run", "while the apply waits"])
def test_a_row_the_store_refuses_after_the_dry_run_stops_the_apply_before_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    site = _planned(tmp_path)
    if when == "while the apply waits":
        _refused_rename(site, monkeypatch)
    files = _tree(site.held, root=site.held)
    _a_row_the_store_refuses(monkeypatch)

    with pytest.raises(SyncStop) as raised:
        _apply(site)

    words = str(raised.value)
    assert words.startswith(
        f"the folder {site.held} cannot be adopted as it is (the store refuses"
        " record 2: CHECK constraint failed: created_at"
    )
    assert "nothing was moved" in words
    assert len(words.splitlines()) == 1
    assert _tree(site.held, root=site.held) == files
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    if when == "after the dry run":
        assert "mend the folder, and make the dry run again" in words
        assert not (site.run_dir() / adopt.ROWS_FILE).exists()
        assert site.runs()[0][2] == model.PLAN
    else:
        assert "--abandon" in words
        _not_moved_at_apply(site)
    assert _kinds_of_events(site)[-1] == "stopped"
    assert adopt.EVENT_FOLDER_MOVED not in _kinds_of_events(site)
    monkeypatch.undo()

    _apply(site)

    assert site.runs()[0][2] == model.DONE


@pytest.mark.parametrize("when", ["after the dry run", "while the apply waits"])
def test_a_fifo_put_in_after_the_dry_run_stops_the_apply_before_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    site = _planned(tmp_path)
    if when == "while the apply waits":
        _refused_rename(site, monkeypatch)
    unlisted = site.held / "1" / "report v1.pdf"
    unlisted.rename(tmp_path / "report v1.pdf")
    os.mkfifo(unlisted)

    with pytest.raises(
        SyncStop, match="mirror/1/report v1.pdf is not a file"
    ) as raised:
        _apply(site)

    words = str(raised.value)
    assert words.startswith(f"the folder {site.held} cannot be adopted as it is")
    assert "nothing was moved" in words
    assert stat.S_ISFIFO(unlisted.lstat().st_mode)
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    phase = model.PLAN if when == "after the dry run" else model.APPLY
    assert site.runs()[0][2] == phase
    unlisted.unlink()
    (tmp_path / "report v1.pdf").rename(unlisted)

    _apply(site)

    assert site.runs()[0][2] == model.DONE


# A stop anywhere, and the apply taken up.


def _crash_at_call(
    owner: object, name: str, n: int, *, after: bool = False
) -> Callable[[pytest.MonkeyPatch], None]:
    """A stop at the n-th call (from 1) of ``owner.name``: before it, or after
    it is made."""

    def make(monkeypatch: pytest.MonkeyPatch) -> None:
        calls = [0]
        real = getattr(owner, name)

        def stopping(*args: Any, **kwargs: Any) -> Any:
            calls[0] += 1
            if calls[0] != n:
                return real(*args, **kwargs)
            if after:
                real(*args, **kwargs)
            raise _Crash

        monkeypatch.setattr(owner, name, stopping)

    return make


def _crash_at_event(kind: str) -> Callable[[pytest.MonkeyPatch], None]:
    """A stop before the store keeps the first event of a kind."""

    def make(monkeypatch: pytest.MonkeyPatch) -> None:
        real = Store.add_event

        def stopping(
            store: Store, run_id: int, of_kind: str, *args: Any, **kwargs: Any
        ) -> None:
            if of_kind == kind:
                raise _Crash
            real(store, run_id, of_kind, *args, **kwargs)

        monkeypatch.setattr(Store, "add_event", stopping)

    return make


def _crash_at_move(n: int, *, linked: bool) -> Callable[[pytest.MonkeyPatch], None]:
    """A stop at the n-th move of the engine: before it, or between its link and
    its unlink."""

    def make(monkeypatch: pytest.MonkeyPatch) -> None:
        calls = [0]
        real = fileio.move_new

        def move_new(source: Path, target: Path) -> None:
            calls[0] += 1
            if calls[0] != n:
                real(source, target)
                return
            if linked:
                os.link(source, target, follow_symlinks=False)
                fileio.flush_folder(target.parent)
            raise _Crash

        monkeypatch.setattr(apply, "move_new", move_new)

    return make


STOPS = [
    pytest.param(_crash_at_event(adopt.EVENT_APPLYING), id="before applying is noted"),
    pytest.param(_crash_at_call(Store, "set_phase", 1), id="before the phase apply"),
    pytest.param(_crash_at_call(os, "rename", 1), id="before the folder's move"),
    pytest.param(
        _crash_at_call(os, "rename", 1, after=True), id="after the folder's move"
    ),
    pytest.param(
        _crash_at_event(adopt.EVENT_FOLDER_MOVED), id="before the move is noted"
    ),
    *(
        pytest.param(
            _crash_at_move(n, linked=linked),
            id=f"move {n}{', between link and unlink' if linked else ''}",
        )
        for n in range(1, MOVES + 1)
        for linked in (False, True)
    ),
    pytest.param(_crash_at_call(Store, "mark_actions_done", 2), id="before a mark"),
    pytest.param(_crash_at_call(os, "rmdir", 1), id="before the engine's rmdir"),
    pytest.param(_crash_at_call(os, "rmdir", 4), id="before the empty folder's rmdir"),
    pytest.param(_crash_at_call(Store, "put_records", 1), id="before the records"),
    pytest.param(_crash_at_call(Store, "put_files", 1), id="before the files"),
    pytest.param(
        _crash_at_event(adopt.EVENT_ROWS_WRITTEN), id="before the rows are noted"
    ),
    *(
        pytest.param(_crash_at_call(Store, "set_file_hash", n), id=f"before hash {n}")
        for n in (1, 2, 3)
    ),
    pytest.param(_crash_at_call(Store, "set_phase", 2), id="before the phase catalog"),
    pytest.param(_crash_at_call(adopt, "write_catalog", 1), id="before the catalog"),
    pytest.param(_crash_at_call(Store, "end_run", 1), id="before the end"),
]


@pytest.fixture(scope="module")
def uninterrupted(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The end state of an apply that never stopped."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("NZGD_API_KEY", KEY)
        site = _planned(tmp_path_factory.mktemp("uninterrupted"))
        moves = []
        real = fileio.move_new

        def counting(source: Path, target: Path) -> None:
            moves.append(source)
            real(source, target)

        monkeypatch.setattr(apply, "move_new", counting)
        _apply(site)
        assert len(moves) == MOVES
    return _end_state(site)


@pytest.mark.parametrize("stop", STOPS)
def test_a_stop_anywhere_is_taken_up_and_ends_as_an_apply_that_never_stopped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uninterrupted: dict[str, Any],
    stop: Callable[[pytest.MonkeyPatch], None],
) -> None:
    site = _planned(tmp_path)
    contents = Counter(_tree(site.held, root=site.held).values())
    stop(monkeypatch)
    with pytest.raises(_Crash):
        _apply(site)
    monkeypatch.undo()
    with Store(site.layout.store) as store:
        assert store.unfinished_run(model.KIND_BASELINE) is not None
    assert "stopped" in _kinds_of_events(site)

    _apply(site)

    assert _end_state(site) == uninterrupted
    layout = site.layout
    _one_name_each(layout.mirror, layout.archive)
    after = _tree(layout.mirror, layout.archive, root=layout.root)
    del after[f"archive/{RUN}/manifest.tsv"]
    assert Counter(after.values()) == contents


def test_the_end_state_of_an_apply_that_never_stopped(
    uninterrupted: dict[str, Any],
) -> None:
    tree = dict(uninterrupted["tree"])
    assert tree.pop(f"archive/{RUN}/manifest.tsv")
    assert tree == KEPT | ARCHIVED
    assert uninterrupted["folders"] == ["mirror/1"]
    assert uninterrupted["held there"] is False
    assert uninterrupted["runs"] == [(1, model.KIND_BASELINE, model.DONE, 1)]
    assert len(uninterrupted["records"]) == 5
    assert len(uninterrupted["files"]) == 7
    assert [
        done for _, kind, done in uninterrupted["actions"] if kind == model.FETCH
    ] == [
        0,
        0,
        0,
        0,
    ]
    assert all(
        done for _, kind, done in uninterrupted["actions"] if kind != model.FETCH
    )
