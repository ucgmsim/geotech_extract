"""The engine that carries out a plan's archives and renames, on real folders.

Every test builds a source's folder in ``tmp_path``, stores a plan, and
checks the names and bytes of every file at the end. A stop is made by a
``move_new`` (or a store method) patched to raise :class:`_Crash` at its
n-th call, which nothing in the engine catches, as a killed process would
leave things; or by a state of the folder prepared by hand.
"""

import logging
import os
import random
import re
import shutil
import stat
from collections.abc import Callable, Collection, Iterator, Sequence
from pathlib import Path

import pytest

from geotech_extract import fileio
from geotech_extract.sync import apply, model
from geotech_extract.sync.apply import ApplyStop, archive_place
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.folder import NO_RECORD
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Run
from geotech_extract.sync.names import MOST_NAME_BYTES
from geotech_extract.sync.store import Store

NOW = "2026-12-02T01:02:03Z"
RUN = "20261202T010203Z-1"
"""The name of the run every test carries out: the first run, begun at NOW."""
FILE_A = "aaaaaaaa-1111-1111-1111-111111111111"
FILE_B = "bbbbbbbb-2222-2222-2222-222222222222"
HEADER = ["place_in_archive", "was_at", "reason", "file_id", "bytes"]
MOVING = re.compile(r".*\.[0-9a-f]{8}\.moving")


class _Crash(Exception):  # noqa: N818 - it stands for a process killed
    """A stop that nothing in the engine catches, as a killed process."""


def _now() -> str:
    return NOW


def carry_out(
    store: Store,
    run: Run,
    layout: SourceLayout,
    now: Callable[[], str],
    *,
    fetched: Collection[int] | None = None,
    leave: Collection[int] = (),
    settle: apply.Settle | None = None,
) -> int:
    """The engine, called as the baseline's apply calls it: its run at APPLY.

    The run is brought to APPLY first if it is the unfinished run of its kind
    and is not there yet (the engine refuses a run at any other phase); a run
    that has ended is left as it is, for the engine to refuse.
    """
    unfinished = store.unfinished_run(run.kind)
    if (
        unfinished is not None
        and unfinished.run_id == run.run_id
        and unfinished.phase != model.APPLY
    ):
        store.set_phase(run.run_id, model.APPLY)
    return apply.carry_out(
        store, run, layout, now, fetched=fetched, leave=leave, settle=settle
    )


def _begin(root: Path) -> tuple[SourceLayout, Store, Run]:
    layout = SourceLayout(root)
    layout.create()
    store = Store(layout.store)
    run = store.begin_run(model.KIND_BASELINE, "1.2.3", NOW, types=("CPT",))
    assert run.name == RUN
    return layout, store, run


@pytest.fixture
def source(tmp_path: Path) -> Iterator[tuple[SourceLayout, Store, Run]]:
    layout, store, run = _begin(tmp_path / "nzgd")
    yield layout, store, run
    store.close()


def archive(
    record: int, name: str, reason: str = "gone", file_id: str | None = None
) -> Action:
    return Action(
        model.ARCHIVE, record, file_id, f"mirror/{record}/{name}", None, reason
    )


def rename(record: int, old: str, new: str, file_id: str | None = None) -> Action:
    return Action(
        model.RENAME,
        record,
        file_id,
        f"mirror/{record}/{old}",
        f"mirror/{record}/{new}",
        "adopted",
    )


def write(layout: SourceLayout, relative: str, content: bytes) -> Path:
    path = layout.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def files(layout: SourceLayout) -> dict[str, bytes | str]:
    """Every entry under mirror/ and archive/ but the manifest, by its path
    relative to the source's folder: a file's bytes, a link's ``-> target``."""
    found: dict[str, bytes | str] = {}
    for top in (layout.mirror, layout.archive):
        for folder, _, names in os.walk(top):
            for name in names:
                path = Path(folder) / name
                relative = path.relative_to(layout.root).as_posix()
                if relative == f"archive/{RUN}/manifest.tsv":
                    continue
                if path.is_symlink():
                    found[relative] = f"-> {os.readlink(path)}"
                else:
                    found[relative] = path.read_bytes()
    return found


def folders(layout: SourceLayout) -> set[str]:
    return {
        Path(folder).relative_to(layout.root).as_posix()
        for folder, _, _ in os.walk(layout.mirror)
    }


def manifest(layout: SourceLayout) -> list[list[str]]:
    path = layout.archive_dir(RUN) / "manifest.tsv"
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    return [line.split("\t") for line in text.splitlines()]


def one_name_each(layout: SourceLayout) -> None:
    """No regular file has two names, and no temporary name is left."""
    for top in (layout.mirror, layout.archive):
        for folder, _, names in os.walk(top):
            for name in names:
                path = Path(folder) / name
                assert not MOVING.fullmatch(name), path
                if not path.is_symlink():
                    assert path.stat().st_nlink == 1, path


def pending(store: Store, run: Run) -> list[int]:
    return [seq for seq, _ in store.pending_actions(run.run_id)]


def ring_events(store: Store, run: Run) -> list[tuple[int | None, str]]:
    return [
        (record_id, words)
        for _, kind, record_id, _, words in store.events(run.run_id)
        if kind == "ring broken"
    ]


def count_moves(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, Path]]:
    made: list[tuple[Path, Path]] = []
    real = fileio.move_new

    def move_new(source: Path, target: Path) -> None:
        made.append((source, target))
        real(source, target)

    monkeypatch.setattr(apply, "move_new", move_new)
    return made


def crash_at_move(monkeypatch: pytest.MonkeyPatch, n: int, *, linked: bool) -> None:
    """Make the n-th move (from 1) stop: before it, or between its link and unlink."""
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


def crash_at_call(
    monkeypatch: pytest.MonkeyPatch, store: Store, method: str, n: int
) -> None:
    """Make the n-th call (from 1) of a store's method stop before it writes."""
    calls = [0]
    real = getattr(store, method)

    def stopping(*args: object, **kwargs: object) -> object:
        calls[0] += 1
        if calls[0] == n:
            raise _Crash
        return real(*args, **kwargs)

    monkeypatch.setattr(store, method, stopping)


# Where a file goes in the archive.


def test_an_archived_file_keeps_its_record_folder_and_name_in_the_run_archive(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    _, _, run = source

    assert archive_place(run, "mirror/12/a.pdf") == f"archive/{RUN}/12/a.pdf"
    assert archive_place(run, "mirror/a.pdf") == f"archive/{RUN}/_loose/a.pdf"
    assert archive_place(run, "mirror/abc/a.pdf") == f"archive/{RUN}/abc/a.pdf"


@pytest.mark.parametrize(
    "where",
    [
        "staging/12/a.pdf",
        "archive/x/12/a.pdf",
        "mirror",
        "mirror/12/x/a.pdf",
        "mirror/../a.pdf",
        "mirror//a.pdf",
    ],
)
def test_a_place_outside_the_mirror_has_no_place_in_the_archive(
    source: tuple[SourceLayout, Store, Run], where: str
) -> None:
    _, _, run = source

    with pytest.raises(ApplyStop, match="not a place of the mirror"):
        archive_place(run, where)


def test_a_stop_of_the_engine_is_a_stop_of_the_run() -> None:
    assert issubclass(ApplyStop, SyncStop)


# One action at a time.


def test_an_archived_file_leaves_with_a_line_and_its_emptied_folder_goes(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"xxx")
    store.set_actions(run.run_id, [archive(3, "x.pdf", "no longer listed", FILE_A)])

    assert carry_out(store, run, layout, _now) == 1

    assert files(layout) == {f"archive/{RUN}/3/x.pdf": b"xxx"}
    assert folders(layout) == {"mirror"}
    assert manifest(layout) == [
        HEADER,
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "no longer listed", FILE_A, "3"],
    ]
    assert pending(store, run) == []
    assert store.connection_for_tests.execute(
        "SELECT done_at FROM action"
    ).fetchall() == [(NOW,)]


def test_a_folder_that_keeps_a_file_stays(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, "mirror/3/kept.pdf", b"k")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    carry_out(store, run, layout, _now)

    assert files(layout) == {"mirror/3/kept.pdf": b"k", f"archive/{RUN}/3/x.pdf": b"x"}


def test_files_of_no_record_go_to_the_archive_and_the_mirror_stays(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/loose.txt", b"l")
    write(layout, "mirror/abc/y.pdf", b"y")
    store.set_actions(
        run.run_id,
        [
            Action(
                model.ARCHIVE,
                NO_RECORD,
                None,
                "mirror/loose.txt",
                None,
                "in no catalog",
            ),
            Action(
                model.ARCHIVE,
                NO_RECORD,
                None,
                "mirror/abc/y.pdf",
                None,
                "in no catalog",
            ),
        ],
    )

    assert carry_out(store, run, layout, _now) == 2

    assert files(layout) == {
        f"archive/{RUN}/_loose/loose.txt": b"l",
        f"archive/{RUN}/abc/y.pdf": b"y",
    }
    assert folders(layout) == {"mirror"}
    assert manifest(layout)[1:] == [
        [
            f"archive/{RUN}/_loose/loose.txt",
            "mirror/loose.txt",
            "in no catalog",
            "",
            "1",
        ],
        [f"archive/{RUN}/abc/y.pdf", "mirror/abc/y.pdf", "in no catalog", "", "1"],
    ]


def test_a_file_is_renamed(source: tuple[SourceLayout, Store, Run]) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"a")
    store.set_actions(run.run_id, [rename(3, "a.pdf", "b.pdf", FILE_A)])

    assert carry_out(store, run, layout, _now) == 1

    assert files(layout) == {"mirror/3/b.pdf": b"a"}
    assert not (layout.archive_dir(RUN) / "manifest.tsv").exists()
    assert pending(store, run) == []


def test_symbolic_links_are_moved_as_the_links_they_are(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    real = write(layout, "mirror/5/real.pdf", b"real")
    (layout.mirror / "3").mkdir()
    (layout.mirror / "3" / "link.pdf").symlink_to("../5/real.pdf")
    (layout.mirror / "3" / "dangling.pdf").symlink_to("nowhere.pdf")
    store.set_actions(
        run.run_id,
        [archive(3, "link.pdf"), rename(3, "dangling.pdf", "renamed.pdf")],
    )

    carry_out(store, run, layout, _now)

    assert files(layout) == {
        "mirror/5/real.pdf": b"real",
        "mirror/3/renamed.pdf": "-> nowhere.pdf",
        f"archive/{RUN}/3/link.pdf": "-> ../5/real.pdf",
    }
    assert real.stat().st_nlink == 1
    assert manifest(layout)[1][4] == str(len("../5/real.pdf"))


def test_fetches_and_marks_are_left_pending(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(
        run.run_id,
        [
            Action(model.MARK, 3, None, None, None, "new record"),
            archive(3, "x.pdf"),
            Action(model.FETCH, 3, FILE_A, None, "mirror/3/x.pdf", "new file"),
        ],
    )

    assert carry_out(store, run, layout, _now) == 1

    assert pending(store, run) == [1, 3]
    assert files(layout) == {f"archive/{RUN}/3/x.pdf": b"x"}


def test_a_second_call_finds_nothing_to_do(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, "mirror/3/y.pdf", b"y")
    store.set_actions(run.run_id, [archive(3, "x.pdf"), rename(3, "y.pdf", "x.pdf")])
    carry_out(store, run, layout, _now)
    before = (files(layout), manifest(layout))
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 0

    assert made == []
    assert (files(layout), manifest(layout)) == before


# Actions that depend on one another within a record (review focus 2).


def test_a_file_is_renamed_onto_the_name_of_a_file_archived_first(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"crawler's copy")
    write(layout, "mirror/3/y.pdf", b"api download")
    # The plan lists the rename first; the archive is carried out first.
    store.set_actions(
        run.run_id,
        [
            rename(3, "y.pdf", "x.pdf", FILE_A),
            archive(3, "x.pdf", "second copy", FILE_A),
        ],
    )

    assert carry_out(store, run, layout, _now) == 2

    assert files(layout) == {
        "mirror/3/x.pdf": b"api download",
        f"archive/{RUN}/3/x.pdf": b"crawler's copy",
    }
    one_name_each(layout)


def test_a_file_is_renamed_onto_the_name_of_a_file_renamed_away(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id, [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "c.pdf")]
    )

    assert carry_out(store, run, layout, _now) == 2

    assert files(layout) == {"mirror/3/b.pdf": b"A", "mirror/3/c.pdf": b"B"}
    one_name_each(layout)


def test_two_files_swap_names(source: tuple[SourceLayout, Store, Run]) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id, [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "a.pdf")]
    )

    assert carry_out(store, run, layout, _now) == 2

    assert files(layout) == {"mirror/3/a.pdf": b"B", "mirror/3/b.pdf": b"A"}
    one_name_each(layout)
    assert [record for record, _ in ring_events(store, run)] == [3]


def test_two_files_named_as_long_as_a_stored_name_may_be_swap_names(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The one set aside is named <its target>.<8 hex>.moving: 16 bytes more,
    # within the 255 bytes of a name on the filesystem of the tests.
    layout, store, run = source
    long_a = "a" * (MOST_NAME_BYTES - 4) + ".pdf"
    long_b = "b" * (MOST_NAME_BYTES - 4) + ".pdf"
    write(layout, f"mirror/3/{long_a}", b"A")
    write(layout, f"mirror/3/{long_b}", b"B")
    store.set_actions(
        run.run_id, [rename(3, long_a, long_b), rename(3, long_b, long_a)]
    )
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert files(layout) == {f"mirror/3/{long_a}": b"B", f"mirror/3/{long_b}": b"A"}
    assert len(made[0][1].name.encode("utf-8")) == 255


def test_three_files_go_round_a_ring(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    write(layout, "mirror/3/c.pdf", b"C")
    store.set_actions(
        run.run_id,
        [
            rename(3, "a.pdf", "b.pdf"),
            rename(3, "b.pdf", "c.pdf"),
            rename(3, "c.pdf", "a.pdf"),
        ],
    )
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 3

    assert files(layout) == {
        "mirror/3/a.pdf": b"C",
        "mirror/3/b.pdf": b"A",
        "mirror/3/c.pdf": b"B",
    }
    one_name_each(layout)
    # The first is set aside under a temporary name beside its target.
    parked = made[0][1].name
    assert re.fullmatch(r"b\.pdf\.[0-9a-f]{8}\.moving", parked)
    assert [(source.name, target.name) for source, target in made] == [
        ("a.pdf", parked),
        ("c.pdf", "a.pdf"),
        ("b.pdf", "c.pdf"),
        (parked, "b.pdf"),
    ]
    ((record, words),) = ring_events(store, run)
    assert record == 3
    assert (
        "1 (mirror/3/a.pdf -> mirror/3/b.pdf), 2 (mirror/3/b.pdf -> mirror/3/c.pdf),"
        " 3 (mirror/3/c.pdf -> mirror/3/a.pdf)" in words
    )


def test_records_go_in_order_and_a_record_archives_before_it_renames(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/7/w.pdf", b"w")
    write(layout, "mirror/3/a.pdf", b"a")
    write(layout, "mirror/3/z.pdf", b"z")
    write(layout, "mirror/loose.txt", b"l")
    store.set_actions(
        run.run_id,
        [
            archive(7, "w.pdf"),
            rename(3, "a.pdf", "b.pdf"),
            archive(3, "z.pdf"),
            Action(
                model.ARCHIVE,
                NO_RECORD,
                None,
                "mirror/loose.txt",
                None,
                "in no catalog",
            ),
        ],
    )
    made = count_moves(monkeypatch)

    carry_out(store, run, layout, _now)

    assert [source.relative_to(layout.root).as_posix() for source, _ in made] == [
        "mirror/loose.txt",
        "mirror/3/z.pdf",
        "mirror/3/a.pdf",
        "mirror/7/w.pdf",
    ]


# Taking up after a stop (review focus 1).


def _every_kind(layout: SourceLayout, store: Store, run: Run) -> None:
    """A plan of every kind of dependency, in four records, and its folder."""
    write(layout, "mirror/loose.txt", b"loose")
    write(layout, "mirror/3/x.pdf", b"X3")
    write(layout, "mirror/3/y.pdf", b"Y3")
    write(layout, "mirror/3/a.pdf", b"A3")
    write(layout, "mirror/3/b.pdf", b"B3")
    write(layout, "mirror/3/z.pdf", b"Z3")
    write(layout, "mirror/5/p.pdf", b"P5")
    write(layout, "mirror/5/q.pdf", b"Q5")
    write(layout, "mirror/5/r.pdf", b"R5")
    write(layout, "mirror/5/s.pdf", b"S5")
    write(layout, "mirror/5/t.pdf", b"T5")
    write(layout, "mirror/7/w.pdf", b"W7")
    store.set_actions(
        run.run_id,
        [
            Action(
                model.ARCHIVE,
                NO_RECORD,
                None,
                "mirror/loose.txt",
                None,
                "in no catalog",
            ),
            rename(3, "y.pdf", "x.pdf", FILE_A),
            archive(3, "x.pdf", "second copy", FILE_A),
            rename(3, "a.pdf", "b.pdf"),
            rename(3, "b.pdf", "c.pdf"),
            archive(3, "z.pdf", "not listed", FILE_B),
            rename(5, "p.pdf", "q.pdf"),
            rename(5, "q.pdf", "p.pdf"),
            rename(5, "r.pdf", "s.pdf"),
            rename(5, "s.pdf", "t.pdf"),
            rename(5, "t.pdf", "r.pdf"),
            archive(7, "w.pdf"),
        ],
    )


MOVES = 14
"""The moves of an uninterrupted carrying out of the plan of :func:`_every_kind`."""
ACTIONS = 12


@pytest.fixture(scope="module")
def uninterrupted(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[dict[str, bytes | str], list[list[str]]]:
    layout, store, run = _begin(tmp_path_factory.mktemp("uninterrupted") / "nzgd")
    with store:
        _every_kind(layout, store, run)
        assert carry_out(store, run, layout, _now) == ACTIONS
        assert len(ring_events(store, run)) == 2
    return files(layout), manifest(layout)


def _finish_and_compare(
    layout: SourceLayout,
    store: Store,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    uninterrupted: tuple[dict[str, bytes | str], list[list[str]]],
) -> None:
    left = len(pending(store, run))
    monkeypatch.undo()

    assert carry_out(store, run, layout, _now) == left

    end_files, end_manifest = uninterrupted
    assert files(layout) == end_files
    assert manifest(layout) == end_manifest
    assert pending(store, run) == []
    one_name_each(layout)
    assert [record for record, _ in ring_events(store, run)] == [5, 5]
    assert folders(layout) == {"mirror", "mirror/3", "mirror/5"}


def test_the_plan_of_every_kind_ends_as_expected(
    uninterrupted: tuple[dict[str, bytes | str], list[list[str]]],
) -> None:
    end_files, end_manifest = uninterrupted
    assert end_files == {
        "mirror/3/x.pdf": b"Y3",
        "mirror/3/b.pdf": b"A3",
        "mirror/3/c.pdf": b"B3",
        "mirror/5/p.pdf": b"Q5",
        "mirror/5/q.pdf": b"P5",
        "mirror/5/r.pdf": b"T5",
        "mirror/5/s.pdf": b"R5",
        "mirror/5/t.pdf": b"S5",
        f"archive/{RUN}/_loose/loose.txt": b"loose",
        f"archive/{RUN}/3/x.pdf": b"X3",
        f"archive/{RUN}/3/z.pdf": b"Z3",
        f"archive/{RUN}/7/w.pdf": b"W7",
    }
    assert end_manifest == [
        HEADER,
        [
            f"archive/{RUN}/_loose/loose.txt",
            "mirror/loose.txt",
            "in no catalog",
            "",
            "5",
        ],
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "second copy", FILE_A, "2"],
        [f"archive/{RUN}/3/z.pdf", "mirror/3/z.pdf", "not listed", FILE_B, "2"],
        [f"archive/{RUN}/7/w.pdf", "mirror/7/w.pdf", "gone", "", "2"],
    ]


@pytest.mark.parametrize(
    "linked", [False, True], ids=["before the move", "between link and unlink"]
)
@pytest.mark.parametrize("n", range(1, MOVES + 1))
def test_a_stop_at_any_move_is_taken_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uninterrupted: tuple[dict[str, bytes | str], list[list[str]]],
    n: int,
    linked: bool,
) -> None:
    layout, store, run = _begin(tmp_path / "nzgd")
    with store:
        _every_kind(layout, store, run)
        crash_at_move(monkeypatch, n, linked=linked)
        with pytest.raises(_Crash):
            carry_out(store, run, layout, _now)

        _finish_and_compare(layout, store, run, monkeypatch, uninterrupted)


@pytest.mark.parametrize(
    ("method", "n"),
    [("mark_actions_done", n) for n in range(1, 5)]
    + [("add_event", n) for n in (1, 2)],
)
def test_a_stop_before_a_record_is_marked_or_a_ring_noted_is_taken_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uninterrupted: tuple[dict[str, bytes | str], list[list[str]]],
    method: str,
    n: int,
) -> None:
    layout, store, run = _begin(tmp_path / "nzgd")
    with store:
        _every_kind(layout, store, run)
        crash_at_call(monkeypatch, store, method, n)
        with pytest.raises(_Crash):
            carry_out(store, run, layout, _now)

        _finish_and_compare(layout, store, run, monkeypatch, uninterrupted)


# Taking up from states prepared by hand: a chain is judged from its last
# move back.


def _archive_then_rename(layout: SourceLayout, store: Store, run: Run) -> Path:
    write(layout, "mirror/3/x.pdf", b"crawler")
    write(layout, "mirror/3/y.pdf", b"api")
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf", "second copy", FILE_A),
            rename(3, "y.pdf", "x.pdf", FILE_A),
        ],
    )
    archived = layout.archive_dir(RUN) / "3" / "x.pdf"
    archived.parent.mkdir(parents=True)
    return archived


ARCHIVED_THEN_RENAMED = {
    "mirror/3/x.pdf": b"api",
    f"archive/{RUN}/3/x.pdf": b"crawler",
}
LINE = [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "second copy", FILE_A, "7"]


def test_an_archive_made_and_its_rename_not_is_taken_up(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    archived = _archive_then_rename(layout, store, run)
    os.rename(layout.mirror / "3" / "x.pdf", archived)
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert [(s.name, t.name) for s, t in made] == [("y.pdf", "x.pdf")]
    assert files(layout) == ARCHIVED_THEN_RENAMED
    assert manifest(layout) == [HEADER, LINE]
    assert pending(store, run) == []


def test_an_archive_and_its_rename_made_and_not_marked_are_taken_up(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    archived = _archive_then_rename(layout, store, run)
    os.rename(layout.mirror / "3" / "x.pdf", archived)
    os.rename(layout.mirror / "3" / "y.pdf", layout.mirror / "3" / "x.pdf")
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert made == []
    assert files(layout) == ARCHIVED_THEN_RENAMED
    assert manifest(layout) == [HEADER, LINE]
    assert pending(store, run) == []


def test_an_archive_with_two_names_for_one_file_is_finished(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    archived = _archive_then_rename(layout, store, run)
    os.link(layout.mirror / "3" / "x.pdf", archived)
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert [(s.name, t.name) for s, t in made] == [("y.pdf", "x.pdf")]
    assert files(layout) == ARCHIVED_THEN_RENAMED
    assert manifest(layout) == [HEADER, LINE]
    one_name_each(layout)


def test_a_rename_with_two_names_for_one_file_is_finished(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    archived = _archive_then_rename(layout, store, run)
    os.rename(layout.mirror / "3" / "x.pdf", archived)
    os.link(layout.mirror / "3" / "y.pdf", layout.mirror / "3" / "x.pdf")
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert made == []
    assert files(layout) == ARCHIVED_THEN_RENAMED
    one_name_each(layout)


def test_a_line_already_in_the_manifest_is_not_written_again(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    archived = _archive_then_rename(layout, store, run)
    os.rename(layout.mirror / "3" / "x.pdf", archived)
    (layout.archive_dir(RUN) / "manifest.tsv").write_text(
        "\t".join(HEADER) + "\n" + "\t".join(LINE) + "\n", encoding="utf-8"
    )

    carry_out(store, run, layout, _now)

    assert manifest(layout) == [HEADER, LINE]


def _two_renames(layout: SourceLayout, store: Store, run: Run) -> None:
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id, [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "c.pdf")]
    )


@pytest.mark.parametrize(
    ("prepare", "moves_left"),
    [
        ([], [("b.pdf", "c.pdf"), ("a.pdf", "b.pdf")]),
        ([("b.pdf", "c.pdf")], [("a.pdf", "b.pdf")]),
        ([("b.pdf", "c.pdf"), ("a.pdf", "b.pdf")], []),
    ],
    ids=["nothing made", "the first made", "both made, not marked"],
)
def test_a_chain_of_two_renames_is_taken_up_at_each_of_its_states(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    prepare: list[tuple[str, str]],
    moves_left: list[tuple[str, str]],
) -> None:
    layout, store, run = source
    _two_renames(layout, store, run)
    for old, new in prepare:
        os.rename(layout.mirror / "3" / old, layout.mirror / "3" / new)
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert [(s.name, t.name) for s, t in made] == moves_left
    assert files(layout) == {"mirror/3/b.pdf": b"A", "mirror/3/c.pdf": b"B"}
    assert pending(store, run) == []


# Taking up a ring of renames: the folder, and the event of its breaking.


def _swap(layout: SourceLayout, store: Store, run: Run) -> None:
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id, [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "a.pdf")]
    )


SWAPPED = {"mirror/3/a.pdf": b"B", "mirror/3/b.pdf": b"A"}


def test_a_ring_never_begun_is_carried_out(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    made = count_moves(monkeypatch)

    carry_out(store, run, layout, _now)

    assert len(made) == 3
    assert files(layout) == SWAPPED
    assert len(ring_events(store, run)) == 1


def test_a_ring_closed_and_not_marked_is_marked_and_not_moved_again(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    assert files(layout) == SWAPPED
    assert pending(store, run) == [1, 2]
    monkeypatch.undo()
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert made == []
    assert files(layout) == SWAPPED
    assert len(ring_events(store, run)) == 1


@pytest.mark.parametrize("noted", [False, True], ids=["not yet noted", "noted"])
def test_a_ring_in_progress_is_finished(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    noted: bool,
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    if noted:
        crash_at_move(monkeypatch, 2, linked=False)
    else:
        crash_at_call(monkeypatch, store, "add_event", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    (parked,) = [
        name for name in os.listdir(layout.mirror / "3") if MOVING.fullmatch(name)
    ]
    assert parked.startswith("b.pdf.")
    assert len(ring_events(store, run)) == int(noted)
    monkeypatch.undo()
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert [(s.name, t.name) for s, t in made] == [
        ("b.pdf", "a.pdf"),
        (parked, "b.pdf"),
    ]
    assert files(layout) == SWAPPED
    one_name_each(layout)
    assert len(ring_events(store, run)) == 1


def test_an_event_of_a_ring_the_plan_no_longer_has_stops_before_any_move(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    write(layout, "mirror/3/c.pdf", b"C")
    write(layout, "mirror/3/d.pdf", b"D")
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    monkeypatch.undo()
    # Replaced while nothing is marked: another swap, of the same seqs. The
    # store refuses a plan to a run at APPLY and takes no run back from it,
    # so the run is put back at PLAN by hand: the engine's own check of the
    # events of rings stands behind those refusals.
    store.connection_for_tests.execute(
        "UPDATE run SET phase = ? WHERE run_id = ?", (model.PLAN, run.run_id)
    )
    store.set_actions(
        run.run_id, [rename(3, "c.pdf", "d.pdf"), rename(3, "d.pdf", "c.pdf")]
    )
    before = files(layout)

    with pytest.raises(ApplyStop, match="matches no ring of renames of the plan"):
        carry_out(store, run, layout, _now)

    assert files(layout) == before
    assert pending(store, run) == [1, 2]


def test_a_ring_whose_names_the_store_redacts_is_still_told_closed(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a&sig=1.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id,
        [rename(3, "a&sig=1.pdf", "b.pdf"), rename(3, "b.pdf", "a&sig=1.pdf")],
    )
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    monkeypatch.undo()
    ((_, words),) = ring_events(store, run)
    assert "sig=1" not in words
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now) == 2

    assert made == []
    assert files(layout) == {"mirror/3/a&sig=1.pdf": b"B", "mirror/3/b.pdf": b"A"}


def test_a_ring_stopped_by_a_failure_is_not_marked_in_part(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    write(layout, "mirror/3/c.pdf", b"C")
    store.set_actions(
        run.run_id,
        [
            rename(3, "a.pdf", "b.pdf"),
            rename(3, "b.pdf", "c.pdf"),
            rename(3, "c.pdf", "a.pdf"),
        ],
    )
    calls = [0]
    real = fileio.move_new

    def failing(source: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 3:
            raise PermissionError(13, "made-up refusal")
        real(source, target)

    monkeypatch.setattr(apply, "move_new", failing)

    with pytest.raises(ApplyStop, match="action 2 .*made-up refusal"):
        carry_out(store, run, layout, _now)

    # The second move (c.pdf -> a.pdf) was made, but its ring is not closed.
    assert pending(store, run) == [1, 2, 3]
    monkeypatch.undo()
    assert carry_out(store, run, layout, _now) == 3
    assert files(layout) == {
        "mirror/3/a.pdf": b"C",
        "mirror/3/b.pdf": b"A",
        "mirror/3/c.pdf": b"B",
    }
    one_name_each(layout)


# A failure while moving: what was carried out is marked, nothing after it moves.


def test_a_move_that_fails_stops_after_marking_what_was_carried_out(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    for relative in (
        "mirror/3/x.pdf",
        "mirror/5/p.pdf",
        "mirror/5/q.pdf",
        "mirror/7/w.pdf",
    ):
        write(layout, relative, b"data")
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf"),
            archive(5, "p.pdf"),
            archive(5, "q.pdf"),
            archive(7, "w.pdf"),
        ],
    )
    calls = [0]
    real = fileio.move_new

    def failing(source: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 3:
            raise FileExistsError(17, "made-up: it appeared")
        real(source, target)

    monkeypatch.setattr(apply, "move_new", failing)

    with pytest.raises(
        ApplyStop, match=r"action 3 \(archive mirror/5/q.pdf\).*it appeared"
    ):
        carry_out(store, run, layout, _now)

    assert pending(store, run) == [3, 4]
    assert sorted(files(layout)) == [
        f"archive/{RUN}/3/x.pdf",
        f"archive/{RUN}/5/p.pdf",
        "mirror/5/q.pdf",
        "mirror/7/w.pdf",
    ]
    assert [line[1] for line in manifest(layout)[1:]] == [
        "mirror/3/x.pdf",
        "mirror/5/p.pdf",
    ]


# Refused before any move.


def _first_record(layout: SourceLayout) -> Action:
    """An action of record 1, before the faulty one, that must not be carried out."""
    write(layout, "mirror/1/first.pdf", b"first")
    return archive(1, "first.pdf")


def _nothing_moved(
    layout: SourceLayout, store: Store, run: Run, before: dict[str, bytes | str]
) -> None:
    assert files(layout) == before
    assert len(pending(store, run)) == len(store.actions(run.run_id))
    assert not (layout.archive_dir(RUN) / "manifest.tsv").exists()


@pytest.mark.parametrize(
    ("faulty", "words"),
    [
        (
            Action(model.ARCHIVE, 3, None, "staging/3/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (
            Action(model.ARCHIVE, 3, None, "archive/x/3/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (
            Action(model.ARCHIVE, 3, None, "mirror/../3/x.pdf", None, "r"),
            "not one of the source's folder",
        ),
        (
            Action(model.ARCHIVE, 3, None, "mirror/3/sub/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (Action(model.ARCHIVE, 3, None, None, None, "r"), "has no source"),
        (
            Action(model.ARCHIVE, 3, None, "mirror/3/x.pdf", "mirror/3/y.pdf", "r"),
            "has a target",
        ),
        (
            Action(model.ARCHIVE, 3, None, "mirror/4/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/3/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (
            Action(model.ARCHIVE, 3, None, "mirror/x.pdf", None, "r"),
            "not in its record's folder",
        ),
        (
            Action(model.ARCHIVE, 3, None, "mirror/3/x.pdf", None, "a\treason"),
            "tab or a line break",
        ),
        (
            Action(model.RENAME, 3, None, "mirror/3/x.pdf", "mirror/4/y.pdf", "r"),
            "not in its record's folder",
        ),
        (
            Action(model.RENAME, 3, None, "mirror/3/x.pdf", "archive/r/3/y.pdf", "r"),
            "not in its record's folder",
        ),
        (
            Action(model.RENAME, NO_RECORD, None, "mirror/x.pdf", "mirror/y.pdf", "r"),
            "not in its record's folder",
        ),
        (Action(model.RENAME, 3, None, "mirror/3/x.pdf", None, "r"), "has no target"),
        (Action(model.RENAME, 3, None, None, "mirror/3/y.pdf", "r"), "has no source"),
        (
            Action(model.RENAME, 3, None, "mirror/3/x.pdf", "mirror/3/x.pdf", "r"),
            "its own name",
        ),
    ],
)
def test_an_action_whose_paths_are_out_of_place_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run], faulty: Action, words: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(run.run_id, [_first_record(layout), faulty])
    before = files(layout)

    with pytest.raises(ApplyStop, match=f"action 2 .*({words})"):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


@pytest.mark.parametrize(
    ("second", "words"),
    [
        (archive(3, "x.pdf"), "the same source as action 2"),
        (rename(3, "x.pdf", "z.pdf"), "the same source as action 2"),
        (rename(3, "z.pdf", "y.pdf"), "the same target as action 2"),
    ],
)
def test_two_actions_on_one_place_are_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run], second: Action, words: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, "mirror/3/z.pdf", b"z")
    store.set_actions(
        run.run_id, [_first_record(layout), rename(3, "x.pdf", "y.pdf"), second]
    )
    before = files(layout)

    with pytest.raises(ApplyStop, match=f"action 3 .*{words}"):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


def test_a_target_held_by_a_file_no_action_moves_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"another file")
    store.set_actions(run.run_id, [_first_record(layout), rename(3, "a.pdf", "b.pdf")])
    before = files(layout)

    with pytest.raises(
        ApplyStop,
        match=r"action 2 \(rename mirror/3/a.pdf -> mirror/3/b.pdf\).*another file",
    ):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


def test_two_links_to_one_file_are_two_files(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/real.pdf", b"real")
    (layout.mirror / "3" / "a.pdf").symlink_to("real.pdf")
    (layout.mirror / "3" / "b.pdf").symlink_to("real.pdf")
    store.set_actions(run.run_id, [rename(3, "a.pdf", "b.pdf")])
    before = files(layout)

    # Followed, the two links would be one file, and a.pdf taken for the
    # leftover name of a move cut between link and unlink.
    with pytest.raises(ApplyStop, match="action 1 .*another file"):
        carry_out(store, run, layout, _now)

    assert files(layout) == before


def test_an_archive_whose_place_holds_another_file_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, f"archive/{RUN}/3/x.pdf", b"another file")
    store.set_actions(run.run_id, [_first_record(layout), archive(3, "x.pdf")])
    before = files(layout)

    with pytest.raises(ApplyStop, match="action 2 .*another file"):
        carry_out(store, run, layout, _now)

    assert files(layout) == before
    assert pending(store, run) == [1, 2]


@pytest.mark.parametrize(
    ("plan", "present", "words"),
    [
        (
            [rename(3, "a.pdf", "b.pdf")],
            [],
            "neither its source .* nor its target .* is there",
        ),
        ([archive(3, "a.pdf")], [], "neither its source .* nor its target .* is there"),
        # y.pdf is gone and x.pdf there, but the archive was never made.
        (
            [archive(3, "x.pdf"), rename(3, "y.pdf", "x.pdf")],
            ["x.pdf"],
            "action 2 .*not there",
        ),
        # The archive made, then y.pdf and x.pdf both gone: the rename is
        # judged first, from the chain's end, so nothing at all is moved.
        (
            [archive(3, "x.pdf"), rename(3, "y.pdf", "x.pdf")],
            [f"archive/{RUN}/3/x.pdf"],
            "action 3 .*neither its source .* nor its target .* is there",
        ),
        # A ring never begun with one of its files missing.
        (
            [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "a.pdf")],
            ["a.pdf"],
            "never begun",
        ),
    ],
    ids=[
        "rename lost",
        "archive lost",
        "chain in no state",
        "chain lost at its end",
        "ring missing a file",
    ],
)
def test_a_folder_no_stop_could_have_left_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
    plan: list[Action],
    present: list[str],
    words: str,
) -> None:
    layout, store, run = source
    for name in present:
        write(layout, name if "/" in name else f"mirror/3/{name}", name.encode())
    store.set_actions(run.run_id, [_first_record(layout), *plan])
    before = files(layout)

    with pytest.raises(ApplyStop, match=words):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


@pytest.mark.parametrize("kind", [model.ARCHIVE, model.RENAME])
def test_a_source_that_is_a_folder_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run], kind: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/d/inner.pdf", b"inner")
    faulty = archive(3, "d") if kind == model.ARCHIVE else rename(3, "d", "e")
    store.set_actions(run.run_id, [_first_record(layout), faulty])
    before = files(layout)

    with pytest.raises(ApplyStop, match="action 2 .*not a file or a symbolic link"):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


@pytest.mark.parametrize(
    "place", ["mirror", "mirror/3", "archive", f"archive/{RUN}", f"archive/{RUN}/3"]
)
@pytest.mark.parametrize("instead", ["a link to a folder", "a file"])
def test_a_folder_on_the_way_that_is_not_a_folder_is_refused_before_any_move(
    tmp_path: Path, source: tuple[SourceLayout, Store, Run], place: str, instead: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"a")
    write(layout, "mirror/3/x.pdf", b"x")
    first = _first_record(layout)
    store.set_actions(
        run.run_id, [first, rename(3, "a.pdf", "b.pdf"), archive(3, "x.pdf")]
    )
    path = layout.root / place
    outside = tmp_path / "outside"
    if path.exists():
        path.rename(outside)
    else:
        outside.mkdir()
    if instead == "a link to a folder":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(outside, target_is_directory=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a folder")
    before = sorted((folder, names) for folder, _, names in os.walk(tmp_path))

    with pytest.raises(ApplyStop, match=f"{place} is not a folder"):
        carry_out(store, run, layout, _now)

    assert sorted((folder, names) for folder, _, names in os.walk(tmp_path)) == before
    assert len(pending(store, run)) == 3


def test_a_name_too_long_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"a")
    store.set_actions(
        run.run_id, [_first_record(layout), rename(3, "a.pdf", "b" * 300)]
    )
    before = files(layout)

    with pytest.raises(ApplyStop, match="action 2 .*cannot be read.*too long"):
        carry_out(store, run, layout, _now)

    _nothing_moved(layout, store, run, before)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads whatever the permissions say")
def test_a_folder_that_cannot_be_searched_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"a")
    store.set_actions(run.run_id, [_first_record(layout), rename(3, "a.pdf", "b.pdf")])
    before = files(layout)
    (layout.mirror / "3").chmod(0o600)
    try:
        with pytest.raises(ApplyStop, match="action 2 .*cannot be read.*ermission"):
            carry_out(store, run, layout, _now)
    finally:
        (layout.mirror / "3").chmod(0o755)

    _nothing_moved(layout, store, run, before)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads whatever the permissions say")
def test_a_ring_folder_that_cannot_be_listed_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    before = files(layout)
    (layout.mirror / "3").chmod(0o300)
    try:
        with pytest.raises(ApplyStop, match="action 1 .*cannot be read.*ermission"):
            carry_out(store, run, layout, _now)
    finally:
        (layout.mirror / "3").chmod(0o755)

    assert files(layout) == before


def test_a_ring_closed_with_a_file_missing_is_refused(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    monkeypatch.undo()
    os.unlink(layout.mirror / "3" / "a.pdf")

    with pytest.raises(ApplyStop, match="was closed"):
        carry_out(store, run, layout, _now)

    assert pending(store, run) == [1, 2]


def test_a_temporary_name_held_by_another_file_is_refused(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    write(layout, "mirror/3/b.pdf.0123abcd.moving", b"another file")
    before = files(layout)

    with pytest.raises(ApplyStop, match="action 1 .*another file"):
        carry_out(store, run, layout, _now)

    assert files(layout) == before


@pytest.mark.parametrize(
    "text",
    [
        "place\tof\tsomething\telse\tx\n",
        "\t".join(HEADER) + "\nonly\ttwo\n",
        "\t".join(HEADER) + "\nonly\ttwo\nand a torn",
        "not the header, torn",
    ],
    ids=["header", "fields", "fields, and a torn end", "a torn end that is no header"],
)
def test_a_damaged_manifest_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run], text: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    manifest_path = write(layout, f"archive/{RUN}/manifest.tsv", text.encode())
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    with pytest.raises(ApplyStop, match="manifest .* is damaged"):
        carry_out(store, run, layout, _now)

    assert pending(store, run) == [1]
    assert (layout.mirror / "3" / "x.pdf").exists()
    assert manifest_path.read_bytes() == text.encode()
    assert mended(store, run) == []


def mended(store: Store, run: Run) -> list[str]:
    return [
        words
        for _, kind, _, _, words in store.events(run.run_id)
        if kind == "manifest mended"
    ]


def _three_archived(
    layout: SourceLayout, store: Store, run: Run, monkeypatch: pytest.MonkeyPatch
) -> bytes:
    """Archive three files of record 3, stopped before their mark; the manifest's bytes."""
    for name in ("x.pdf", "y.pdf", "z.pdf"):
        write(layout, f"mirror/3/{name}", name.encode())
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf", "second copy", FILE_A),
            archive(3, "y.pdf"),
            archive(3, "z.pdf"),
        ],
    )
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now)
    monkeypatch.undo()
    return (layout.archive_dir(RUN) / "manifest.tsv").read_bytes()


def _cut(whole: bytes, where: str) -> int:
    """Where a write of the manifest is torn, in its bytes."""
    header, first, second, _ = whole.split(b"\n", 3)
    start = len(header) + 1 + len(first) + 1
    return {
        "inside the header": 10,
        "inside the first field of a line": start + 5,
        "inside a later field": start + len(b"\t".join(second.split(b"\t")[:3])) + 2,
        "at a line's end with no break": start + len(second),
    }[where]


@pytest.mark.parametrize(
    "where",
    [
        "inside the header",
        "inside the first field of a line",
        "inside a later field",
        "at a line's end with no break",
    ],
)
def test_a_manifest_torn_at_its_end_is_mended_and_its_lost_lines_written_again(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    layout, store, run = source
    whole = _three_archived(layout, store, run, monkeypatch)
    cut = _cut(whole, where)
    kept = whole[:cut].rfind(b"\n") + 1
    os.truncate(layout.archive_dir(RUN) / "manifest.tsv", cut)

    assert carry_out(store, run, layout, _now) == 3

    assert (layout.archive_dir(RUN) / "manifest.tsv").read_bytes() == whole
    assert pending(store, run) == []
    (words,) = mended(store, run)
    assert f"{cut - kept} bytes" in words
    assert carry_out(store, run, layout, _now) == 0
    assert len(mended(store, run)) == 1


def test_a_torn_manifest_that_cannot_be_cut_stops_before_any_move(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    whole = _three_archived(layout, store, run, monkeypatch)
    os.truncate(layout.archive_dir(RUN) / "manifest.tsv", len(whole) - 3)
    write(layout, "mirror/5/w.pdf", b"w")
    store.connection_for_tests.execute(
        "INSERT INTO action (run_id, seq, kind, record_id, source, reason)"
        " VALUES (?, 4, 'archive', 5, 'mirror/5/w.pdf', 'gone')",
        (run.run_id,),
    )

    def refused(descriptor: int, length: int) -> None:
        raise OSError(30, "made-up: read-only")

    monkeypatch.setattr(os, "ftruncate", refused)

    with pytest.raises(ApplyStop, match="cannot cut .*read-only"):
        carry_out(store, run, layout, _now)

    assert (layout.mirror / "5" / "w.pdf").exists()
    assert mended(store, run) == []


def test_the_lines_of_a_record_go_to_the_manifest_in_one_write(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    names = [f"a file of a long name, number {n:03}.pdf" for n in range(200)]
    for name in names:
        write(layout, f"mirror/3/{name}", b"x")
    store.set_actions(run.run_id, [archive(3, name, "a reason") for name in names])
    opened: list[int] = []
    written: list[int] = []
    real_open, real_write = os.open, os.write

    def open_(path: str | Path, flags: int, *args: int, **kwargs: object) -> int:
        if Path(path).name == "manifest.tsv":
            opened.append(flags)
        return real_open(path, flags, *args, **kwargs)  # ty: ignore[invalid-argument-type]

    def write_(descriptor: int, data: bytes) -> int:
        written.append(len(data))
        return real_write(descriptor, data)

    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "write", write_)

    carry_out(store, run, layout, _now)

    whole = (layout.archive_dir(RUN) / "manifest.tsv").read_bytes()
    assert len(whole) > 16_000
    assert len(opened) == 1
    assert opened[0] & os.O_APPEND
    assert written == [len(whole)]


def test_a_short_write_of_the_manifest_is_carried_on(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    for name in ("x.pdf", "y.pdf"):
        write(layout, f"mirror/3/{name}", b"x")
    store.set_actions(run.run_id, [archive(3, "x.pdf"), archive(3, "y.pdf")])
    real_write = os.write
    written: list[int] = []

    def short(descriptor: int, data: bytes) -> int:
        count = real_write(descriptor, bytes(data[:40]))
        written.append(count)
        return count

    monkeypatch.setattr(os, "write", short)

    carry_out(store, run, layout, _now)

    assert len(written) > 1
    assert [line[1] for line in manifest(layout)] == [
        "was_at",
        "mirror/3/x.pdf",
        "mirror/3/y.pdf",
    ]


@pytest.mark.parametrize("what", ["not text", "a folder"])
def test_a_manifest_that_cannot_be_read_is_refused_before_any_move(
    source: tuple[SourceLayout, Store, Run], what: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    if what == "a folder":
        (layout.archive_dir(RUN) / "manifest.tsv").mkdir(parents=True)
    else:
        write(layout, f"archive/{RUN}/manifest.tsv", b"\xff\xfe not text\n")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    with pytest.raises(ApplyStop, match="cannot read the archive's manifest"):
        carry_out(store, run, layout, _now)

    assert pending(store, run) == [1]


def test_an_empty_manifest_is_begun_with_its_header(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, f"archive/{RUN}/manifest.tsv", b"")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    carry_out(store, run, layout, _now)

    assert manifest(layout) == [
        HEADER,
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "gone", "", "1"],
    ]


def test_a_record_whose_lines_cannot_be_written_is_not_marked(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    def refused(manifest: Path, lines: list[str]) -> None:
        raise OSError(28, "made-up: no room")

    monkeypatch.setattr(apply, "_append", refused)

    with pytest.raises(ApplyStop, match="cannot finish record 3: .*no room"):
        carry_out(store, run, layout, _now)

    assert pending(store, run) == [1]
    monkeypatch.undo()
    assert carry_out(store, run, layout, _now) == 1
    assert manifest(layout)[1][:2] == [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf"]


def test_two_files_set_aside_for_one_ring_are_refused(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    write(layout, "mirror/3/b.pdf.0123abcd.moving", b"one")
    write(layout, "mirror/3/b.pdf.4567cdef.moving", b"two")
    before = files(layout)

    with pytest.raises(ApplyStop, match="action 1 .*two files are set aside"):
        carry_out(store, run, layout, _now)

    assert files(layout) == before


def test_a_ring_whose_folder_is_gone_is_refused(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    store.set_actions(
        run.run_id, [rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "a.pdf")]
    )

    with pytest.raises(ApplyStop, match="never begun"):
        carry_out(store, run, layout, _now)


def test_the_plan_of_a_run_that_has_ended_is_not_carried_out(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])
    store.end_run(run.run_id, model.STOPPED, NOW)

    with pytest.raises(ApplyStop, match="run 1 has ended"):
        carry_out(store, run, layout, _now)

    assert files(layout) == {"mirror/3/x.pdf": b"x"}


@pytest.mark.parametrize("phase", [model.LIST, model.PLAN, model.CATALOG])
def test_the_plan_of_a_run_not_at_apply_is_not_carried_out(
    source: tuple[SourceLayout, Store, Run], phase: str
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])
    if phase == model.CATALOG:
        store.set_phase(run.run_id, model.APPLY)
    if phase != model.LIST:
        store.set_phase(run.run_id, phase)

    with pytest.raises(ApplyStop, match=f"at phase {phase}"):
        apply.carry_out(store, run, layout, _now)

    assert files(layout) == {"mirror/3/x.pdf": b"x"}
    assert pending(store, run) == [1]


@pytest.mark.parametrize("torn", [False, True], ids=["whole", "torn"])
def test_a_manifest_that_is_a_link_is_refused_before_anything_is_cut_or_written(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path, torn: bool
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    elsewhere = tmp_path / "elsewhere.tsv"
    content = ("\t".join(HEADER) + "\n" + ("a torn" if torn else "")).encode()
    elsewhere.write_bytes(content)
    linked = layout.archive_dir(RUN) / "manifest.tsv"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(elsewhere)
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    with pytest.raises(ApplyStop, match="manifest .* not a regular file"):
        carry_out(store, run, layout, _now)

    assert elsewhere.read_bytes() == content
    assert linked.is_symlink()
    assert (layout.mirror / "3" / "x.pdf").read_bytes() == b"x"
    assert pending(store, run) == [1]
    assert mended(store, run) == []


# The engine's look at a plan, before anything is moved.


def _stand_in(tmp_path: Path) -> Path:
    """A folder that stands in for mirror/, outside the source's folder."""
    held = tmp_path / "held"
    held.mkdir()
    return held


def _unchanged(layout: SourceLayout, store: Store, run: Run) -> None:
    """Nothing of the source's folder or the run's progress was changed."""
    assert list(layout.mirror.iterdir()) == []
    assert list(layout.archive.iterdir()) == []
    assert pending(store, run) == list(range(1, len(store.actions(run.run_id)) + 1))
    assert store.events(run.run_id) == []


def test_the_look_at_a_plan_takes_a_folder_for_the_mirror_and_changes_nothing(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path
) -> None:
    layout, store, run = source
    held = _stand_in(tmp_path)
    for relative in ("3/x.pdf", "3/y.pdf", "3/a.pdf", "3/b.pdf", "loose.txt"):
        (held / relative).parent.mkdir(exist_ok=True)
        (held / relative).write_bytes(relative.encode())
    store.set_actions(
        run.run_id,
        [
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/loose.txt", None, "x"),
            archive(3, "x.pdf", "second copy", FILE_A),
            rename(3, "y.pdf", "x.pdf", FILE_A),
            rename(3, "a.pdf", "b.pdf"),
            rename(3, "b.pdf", "a.pdf"),
        ],
    )
    before = {path: path.read_bytes() for path in held.rglob("*") if path.is_file()}

    assert apply.check_plan(store, run, layout, mirror=held) == 5

    assert {path: path.read_bytes() for path in held.rglob("*") if path.is_file()} == (
        before
    )
    _unchanged(layout, store, run)


def test_the_look_at_a_plan_refuses_two_actions_with_one_target(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path
) -> None:
    layout, store, run = source
    held = _stand_in(tmp_path)
    (held / "3").mkdir()
    (held / "3" / "x.pdf").write_bytes(b"x")
    (held / "3" / "y.pdf").write_bytes(b"y")
    store.set_actions(
        run.run_id, [rename(3, "x.pdf", "z.pdf"), rename(3, "y.pdf", "z.pdf")]
    )

    with pytest.raises(ApplyStop, match="action 2 .* has the same target as action 1"):
        apply.check_plan(store, run, layout, mirror=held)

    _unchanged(layout, store, run)


# The archive's own names.

_RESERVED_WORDS = {
    apply.MANIFEST: "the archive's manifest",
    apply.LOOSE: "the archive's folder of the files directly in the mirror",
}


@pytest.mark.parametrize("how", ["the look", "carry_out"])
@pytest.mark.parametrize("name", [apply.MANIFEST, apply.LOOSE])
def test_an_archive_from_a_folder_named_as_the_archives_own_names_is_refused(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path, name: str, how: str
) -> None:
    layout, store, run = source
    stand_in = _stand_in(tmp_path) if how == "the look" else layout.mirror
    for relative in ("3/x.pdf", "loose.txt", f"{name}/notes.txt"):
        (stand_in / relative).parent.mkdir(exist_ok=True)
        (stand_in / relative).write_bytes(relative.encode())
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf"),
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/loose.txt", None, "x"),
            Action(
                model.ARCHIVE, NO_RECORD, None, f"mirror/{name}/notes.txt", None, "x"
            ),
        ],
    )
    before = {p: p.read_bytes() for p in stand_in.rglob("*") if p.is_file()}

    with pytest.raises(ApplyStop) as raised:
        if how == "the look":
            apply.check_plan(store, run, layout, mirror=stand_in)
        else:
            carry_out(store, run, layout, _now)

    assert str(raised.value) == (
        f"action 3 (archive mirror/{name}/notes.txt): mirror/{name} is named as"
        f" {_RESERVED_WORDS[name]}, a name the archive keeps for its own: the"
        " folder must be renamed before the mirror can hold it"
    )
    assert {p: p.read_bytes() for p in stand_in.rglob("*") if p.is_file()} == before
    assert list(layout.archive.iterdir()) == []
    assert pending(store, run) == [1, 2, 3]


@pytest.mark.parametrize("how", ["the look", "carry_out"])
@pytest.mark.parametrize(
    ("name", "reserved"),
    [
        ("Manifest.tsv", apply.MANIFEST),
        ("MANIFEST.TSV", apply.MANIFEST),
        ("_LOOSE", apply.LOOSE),
        ("_Loose", apply.LOOSE),
    ],
)
def test_an_archive_from_a_folder_named_so_in_another_case_is_refused(
    source: tuple[SourceLayout, Store, Run],
    tmp_path: Path,
    name: str,
    reserved: str,
    how: str,
) -> None:
    layout, store, run = source
    stand_in = _stand_in(tmp_path) if how == "the look" else layout.mirror
    for relative in ("3/x.pdf", "loose.txt", f"{name}/notes.txt"):
        (stand_in / relative).parent.mkdir(exist_ok=True)
        (stand_in / relative).write_bytes(relative.encode())
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf"),
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/loose.txt", None, "x"),
            Action(
                model.ARCHIVE, NO_RECORD, None, f"mirror/{name}/notes.txt", None, "x"
            ),
        ],
    )
    before = {p: p.read_bytes() for p in stand_in.rglob("*") if p.is_file()}

    with pytest.raises(ApplyStop) as raised:
        if how == "the look":
            apply.check_plan(store, run, layout, mirror=stand_in)
        else:
            carry_out(store, run, layout, _now)

    assert str(raised.value) == (
        f"action 3 (archive mirror/{name}/notes.txt): mirror/{name} is named as"
        f" {_RESERVED_WORDS[reserved]}, a name the archive keeps for its own: the"
        " folder must be renamed before the mirror can hold it"
    )
    assert {p: p.read_bytes() for p in stand_in.rglob("*") if p.is_file()} == before
    assert list(layout.archive.iterdir()) == []
    assert pending(store, run) == [1, 2, 3]


def test_files_named_so_in_another_case_are_archived_beside_them(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/Manifest.tsv", b"a record's file named Manifest.tsv")
    write(layout, "mirror/3/_LOOSE", b"a record's file named _LOOSE")
    write(layout, "mirror/MANIFEST.TSV", b"a loose file named MANIFEST.TSV")
    write(layout, "mirror/_Loose", b"a loose file named _Loose")
    store.set_actions(
        run.run_id,
        [
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/MANIFEST.TSV", None, "x"),
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/_Loose", None, "x"),
            archive(3, "Manifest.tsv"),
            archive(3, "_LOOSE"),
        ],
    )

    assert carry_out(store, run, layout, _now) == 4

    assert files(layout) == {
        f"archive/{RUN}/_loose/MANIFEST.TSV": b"a loose file named MANIFEST.TSV",
        f"archive/{RUN}/_loose/_Loose": b"a loose file named _Loose",
        f"archive/{RUN}/3/Manifest.tsv": b"a record's file named Manifest.tsv",
        f"archive/{RUN}/3/_LOOSE": b"a record's file named _LOOSE",
    }
    assert stat.S_ISREG((layout.archive_dir(RUN) / "manifest.tsv").lstat().st_mode)
    assert pending(store, run) == []


def test_files_named_as_the_archives_own_names_are_archived_beside_them(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/manifest.tsv", b"a record's file named manifest.tsv")
    write(layout, "mirror/3/_loose", b"a record's file named _loose")
    write(layout, "mirror/manifest.tsv", b"a loose file named manifest.tsv")
    write(layout, "mirror/_loose", b"a loose file named _loose")
    store.set_actions(
        run.run_id,
        [
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/_loose", None, "x"),
            Action(model.ARCHIVE, NO_RECORD, None, "mirror/manifest.tsv", None, "x"),
            archive(3, "_loose"),
            archive(3, "manifest.tsv", "second copy", FILE_A),
        ],
    )

    assert carry_out(store, run, layout, _now) == 4

    assert files(layout) == {
        f"archive/{RUN}/_loose/_loose": b"a loose file named _loose",
        f"archive/{RUN}/_loose/manifest.tsv": b"a loose file named manifest.tsv",
        f"archive/{RUN}/3/_loose": b"a record's file named _loose",
        f"archive/{RUN}/3/manifest.tsv": b"a record's file named manifest.tsv",
    }
    assert stat.S_ISREG((layout.archive_dir(RUN) / "manifest.tsv").lstat().st_mode)
    assert [line[:2] for line in manifest(layout)[1:]] == [
        [f"archive/{RUN}/_loose/_loose", "mirror/_loose"],
        [f"archive/{RUN}/_loose/manifest.tsv", "mirror/manifest.tsv"],
        [f"archive/{RUN}/3/_loose", "mirror/3/_loose"],
        [f"archive/{RUN}/3/manifest.tsv", "mirror/3/manifest.tsv"],
    ]
    assert pending(store, run) == []


def test_the_look_at_a_plan_refuses_a_source_that_is_not_a_file(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path
) -> None:
    layout, store, run = source
    held = _stand_in(tmp_path)
    (held / "3").mkdir()
    os.mkfifo(held / "3" / "a pipe")
    store.set_actions(run.run_id, [archive(3, "a pipe")])

    with pytest.raises(ApplyStop, match="mirror/3/a pipe is not a file") as raised:
        apply.check_plan(store, run, layout, mirror=held)

    assert "nothing was moved" in str(raised.value)
    assert stat.S_ISFIFO((held / "3" / "a pipe").lstat().st_mode)
    _unchanged(layout, store, run)


def test_the_look_at_a_plan_reads_the_archive_where_it_is(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path
) -> None:
    layout, store, run = source
    held = _stand_in(tmp_path)
    (held / "3").mkdir()
    (held / "3" / "x.pdf").write_bytes(b"x")
    linked = layout.archive_dir(RUN) / "manifest.tsv"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(tmp_path / "elsewhere.tsv")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    with pytest.raises(ApplyStop, match="manifest .* not a regular file"):
        apply.check_plan(store, run, layout, mirror=held)

    assert (held / "3" / "x.pdf").read_bytes() == b"x"
    assert pending(store, run) == [1]


# What it says.


def test_it_logs_its_start_its_progress_and_its_end(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    layout, store, run = source
    monkeypatch.setattr(apply, "_PROGRESS_EVERY", 2)
    for record in range(1, 6):
        write(layout, f"mirror/{record}/x.pdf", b"x")
    store.set_actions(run.run_id, [archive(record, "x.pdf") for record in range(1, 6)])

    with caplog.at_level(logging.INFO, logger="geotech_extract.sync.apply"):
        carry_out(store, run, layout, _now)

    messages = [record.getMessage() for record in caplog.records]
    assert messages[0].startswith("carrying out 5 actions")
    assert [message for message in messages if "moves made so far" in message] == [
        "2 moves made so far",
        "4 moves made so far",
    ]
    assert messages[-1].startswith("5 actions carried out or found done")


# Staged files moved in, and what is held back (plan 4).

FILE_C = "cccccccc-3333-3333-3333-333333333333"
FILE_D = "dddddddd-4444-4444-4444-444444444444"


def fetch(record: int, name: str, file_id: str | None = None) -> Action:
    return Action(model.FETCH, record, file_id, None, f"mirror/{record}/{name}", "new")


def mark(record: int) -> Action:
    return Action(model.MARK, record, None, None, None, "listed")


def everything(layout: SourceLayout) -> dict[str, bytes | str]:
    """As :func:`files`, with every file under staging/ too."""
    found = files(layout)
    for folder, _, names in os.walk(layout.staging):
        for name in names:
            path = Path(folder) / name
            relative = path.relative_to(layout.root).as_posix()
            if path.is_symlink():
                found[relative] = f"-> {os.readlink(path)}"
            elif not stat.S_ISREG(path.lstat().st_mode):
                found[relative] = f"mode {stat.S_IFMT(path.lstat().st_mode):o}"
            else:
                found[relative] = path.read_bytes()
    return found


def staging_folders(layout: SourceLayout) -> set[str]:
    return {
        Path(folder).relative_to(layout.root).as_posix()
        for folder, _, _ in os.walk(layout.staging)
    }


class Settling:
    """A caller's settle: keeps each call, and marks the seqs done (if asked to)."""

    def __init__(self, store: Store, run: Run, *, marks: bool = True) -> None:
        self.store, self.run, self.marks = store, run, marks
        self.calls: list[tuple[int, list[int]]] = []

    def __call__(self, record_id: int, seqs: Sequence[int]) -> None:
        self.calls.append((record_id, list(seqs)))
        if self.marks:
            self.store.settle(self.run.run_id, seqs, NOW)


def settled(calls: list[tuple[int, list[int]]]) -> dict[int, list[int]]:
    """The seqs settled, by record, from the calls of a settle that marks."""
    by_record: dict[int, list[int]] = {}
    for record_id, seqs in calls:
        by_record.setdefault(record_id, []).extend(seqs)
    return {record_id: sorted(seqs) for record_id, seqs in by_record.items()}


@pytest.mark.parametrize("settling", [False, True], ids=["marked", "settled"])
def test_a_staged_file_is_moved_in_and_its_staging_folder_goes(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    settling: bool,
) -> None:
    layout, store, run = source
    write(layout, "staging/3/x.pdf", b"fetched")
    store.set_actions(run.run_id, [mark(3), fetch(3, "x.pdf", FILE_A)])
    settle = Settling(store, run, marks=False) if settling else None
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched={2}, settle=settle) == 1

    assert everything(layout) == {"mirror/3/x.pdf": b"fetched"}
    assert [(s.name, t.name) for s, t in made] == [("x.pdf", "x.pdf")]
    assert staging_folders(layout) == {"staging"}
    one_name_each(layout)
    if settle is None:
        assert pending(store, run) == [1]
    else:
        assert settle.calls == [(3, [2])]
        assert pending(store, run) == [1, 2]


def test_a_staged_file_is_moved_onto_the_name_of_the_copy_it_replaces(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"old")
    write(layout, "staging/3/x.pdf", b"new")
    store.set_actions(
        run.run_id,
        [fetch(3, "x.pdf", FILE_A), archive(3, "x.pdf", "replaced", FILE_A)],
    )
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched={1}) == 2

    assert everything(layout) == {
        "mirror/3/x.pdf": b"new",
        f"archive/{RUN}/3/x.pdf": b"old",
    }
    assert [
        (s.relative_to(layout.root).as_posix(), t.relative_to(layout.root).as_posix())
        for s, t in made
    ] == [
        ("mirror/3/x.pdf", f"archive/{RUN}/3/x.pdf"),
        ("staging/3/x.pdf", "mirror/3/x.pdf"),
    ]
    assert manifest(layout) == [
        HEADER,
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "replaced", FILE_A, "3"],
    ]
    assert staging_folders(layout) == {"staging"}
    assert pending(store, run) == []


def test_a_file_is_renamed_and_a_staged_file_takes_its_old_name(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "staging/3/a.pdf", b"new")
    store.set_actions(
        run.run_id, [fetch(3, "a.pdf", FILE_B), rename(3, "a.pdf", "b.pdf", FILE_A)]
    )
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched={1}) == 2

    assert everything(layout) == {"mirror/3/a.pdf": b"new", "mirror/3/b.pdf": b"A"}
    assert [(s.parent.parent.name, s.name, t.name) for s, t in made] == [
        ("mirror", "a.pdf", "b.pdf"),
        ("staging", "a.pdf", "a.pdf"),
    ]
    one_name_each(layout)


def test_two_files_swap_names_and_a_staged_third_comes_in(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    write(layout, "staging/3/c.pdf", b"C")
    store.set_actions(
        run.run_id,
        [rename(3, "a.pdf", "b.pdf"), fetch(3, "c.pdf"), rename(3, "b.pdf", "a.pdf")],
    )

    assert carry_out(store, run, layout, _now, fetched={2}) == 3

    assert everything(layout) == {
        "mirror/3/a.pdf": b"B",
        "mirror/3/b.pdf": b"A",
        "mirror/3/c.pdf": b"C",
    }
    one_name_each(layout)
    assert [record for record, _ in ring_events(store, run)] == [3]


def test_a_staging_folder_that_keeps_a_file_stays(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "staging/3/x.pdf", b"fetched")
    write(layout, "staging/3/y.pdf.0123abcd.part", b"half")
    store.set_actions(run.run_id, [fetch(3, "x.pdf"), fetch(3, "y.pdf")])

    assert carry_out(store, run, layout, _now, fetched={1}) == 1

    assert everything(layout) == {
        "mirror/3/x.pdf": b"fetched",
        "staging/3/y.pdf.0123abcd.part": b"half",
    }
    assert pending(store, run) == [2]


def _not_fetched(layout: SourceLayout, store: Store, run: Run) -> None:
    """A fetch that failed; the copy it replaces; a rename onto that copy's name."""
    write(layout, "mirror/3/x.pdf", b"old A")
    write(layout, "mirror/3/y.pdf", b"B")
    write(layout, "mirror/3/z.pdf", b"Z")
    store.set_actions(
        run.run_id,
        [
            fetch(3, "x v2.pdf", FILE_A),
            archive(3, "x.pdf", "replaced", FILE_A),
            rename(3, "y.pdf", "x.pdf", FILE_B),
            archive(3, "z.pdf", "not listed", FILE_C),
        ],
    )


def test_a_fetch_not_fetched_holds_back_its_old_copy_and_what_waits_on_its_name(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _not_fetched(layout, store, run)

    assert apply.held_back(store.pending_actions(run.run_id), set()) == {1, 2, 3}
    assert carry_out(store, run, layout, _now, fetched=set()) == 1

    assert everything(layout) == {
        "mirror/3/x.pdf": b"old A",
        "mirror/3/y.pdf": b"B",
        f"archive/{RUN}/3/z.pdf": b"Z",
    }
    assert pending(store, run) == [1, 2, 3]
    assert [line[1] for line in manifest(layout)[1:]] == ["mirror/3/z.pdf"]
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched=set()) == 0

    assert made == []
    assert pending(store, run) == [1, 2, 3]


AFTER_THE_OLD_COPY = {
    "mirror/3/x.pdf": b"B",
    f"archive/{RUN}/3/x.pdf": b"old A",
    f"archive/{RUN}/3/z.pdf": b"Z",
}
"""The old copy archived by an earlier call, its fetch since lost: what then follows."""


def test_an_old_copy_held_back_and_found_archived_is_marked_with_its_line(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stop after the archive of the old copy, and the staged file lost
    # since: the archive is marked, as any move found made; it is not held
    # back, so the rename that waited on its name is carried out; the fetch
    # waits for the next run.
    layout, store, run = source
    _not_fetched(layout, store, run)
    write(layout, f"archive/{RUN}/3/x.pdf", b"old A")
    os.unlink(layout.mirror / "3" / "x.pdf")
    settle = Settling(store, run)
    made = count_moves(monkeypatch)

    assert apply.check_plan(store, run, layout, fetched=set()) == 3
    assert carry_out(store, run, layout, _now, fetched=set(), settle=settle) == 3

    assert [(s.name, t.name) for s, t in made] == [
        ("z.pdf", "z.pdf"),
        ("y.pdf", "x.pdf"),
    ]
    assert everything(layout) == AFTER_THE_OLD_COPY
    assert manifest(layout)[1:] == [
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "replaced", FILE_A, "5"],
        [f"archive/{RUN}/3/z.pdf", "mirror/3/z.pdf", "not listed", FILE_C, "1"],
    ]
    assert settle.calls == [(3, [2, 3, 4])]
    assert pending(store, run) == [1]

    assert carry_out(store, run, layout, _now, fetched=set(), settle=settle) == 0

    assert len(made) == 2
    assert len(settle.calls) == 1


def test_moves_held_back_and_found_made_are_marked(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The old copy archived and a file renamed onto its name by an earlier
    # call, the fetch's staged file lost since: the folder is a chain made
    # in part, which is taken up as such; the fetch waits.
    layout, store, run = source
    _not_fetched(layout, store, run)
    write(layout, f"archive/{RUN}/3/x.pdf", b"old A")
    os.rename(layout.mirror / "3" / "y.pdf", layout.mirror / "3" / "x.pdf")
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched=set()) == 3

    assert [s.name for s, _ in made] == ["z.pdf"]
    assert everything(layout) == AFTER_THE_OLD_COPY
    assert pending(store, run) == [1]


def test_an_old_copy_held_back_and_found_cut_is_finished_by_an_unlink(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _not_fetched(layout, store, run)
    archived = layout.archive_dir(RUN) / "3" / "x.pdf"
    archived.parent.mkdir(parents=True)
    os.link(layout.mirror / "3" / "x.pdf", archived)
    made = count_moves(monkeypatch)

    assert carry_out(store, run, layout, _now, fetched=set()) == 3

    assert [s.name for s, _ in made] == ["z.pdf", "y.pdf"]
    assert everything(layout) == AFTER_THE_OLD_COPY
    one_name_each(layout)
    assert pending(store, run) == [1]


def test_what_is_held_back_is_read_from_the_plan_alone() -> None:
    plan = list(
        enumerate(
            [
                mark(3),
                fetch(3, "x v2.pdf", FILE_A),
                archive(3, "x.pdf", "replaced", FILE_A),
                rename(3, "y.pdf", "x.pdf", FILE_B),
                fetch(3, "y.pdf", FILE_C),  # fetched, onto a name held
                archive(3, "w.pdf", "replaced", FILE_C),  # so its old copy stays
                rename(3, "v.pdf", "w.pdf"),
                archive(3, "z.pdf", "not listed", FILE_D),
                fetch(5, "a.pdf", FILE_D),
                mark(5),
                fetch(3, "n.pdf", FILE_B),
                archive(3, "m.pdf"),  # an archive of no file id
            ],
            start=1,
        )
    )

    assert apply.held_back(plan, {5, 9, 11}, leave={5}) == {2, 3, 4, 5, 6, 7, 9, 10}
    assert apply.held_back(plan, {2, 5, 9, 11}) == set()
    assert apply.held_back(plan, {2, 5, 11}) == {9}


def test_a_record_left_whole_is_neither_looked_at_nor_moved_nor_marked(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"old")
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"another file")
    write(layout, "staging/3/x.pdf", b"new")
    write(layout, "staging/3/c.pdf", b"C")
    write(layout, "mirror/5/p.pdf", b"P")
    write(layout, "staging/5/q.pdf", b"Q")
    store.set_actions(
        run.run_id,
        [
            mark(3),
            archive(3, "x.pdf", "replaced", FILE_A),
            fetch(3, "x.pdf", FILE_A),
            rename(3, "a.pdf", "b.pdf"),  # refused, were it looked at
            fetch(3, "c.pdf"),
            Action(model.FETCH, 3, None, "staging/3/d.pdf", "mirror/3/d.pdf", "r"),
            archive(5, "p.pdf"),
            fetch(5, "q.pdf"),
        ],
    )
    before = everything(layout)
    settle = Settling(store, run)

    assert apply.check_plan(store, run, layout, fetched={3, 5, 8}, leave={3}) == 2
    assert (
        carry_out(store, run, layout, _now, fetched={3, 5, 8}, leave={3}, settle=settle)
        == 2
    )

    assert settle.calls == [(5, [7, 8])]
    assert everything(layout) == {
        **{key: value for key, value in before.items() if "/5/" not in key},
        f"archive/{RUN}/5/p.pdf": b"P",
        "mirror/5/q.pdf": b"Q",
    }
    assert pending(store, run) == [1, 2, 3, 4, 5, 6]


def test_leave_is_read_only_with_fetched(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    store.set_actions(run.run_id, [fetch(3, "x.pdf")])

    with pytest.raises(ValueError, match="leave"):
        apply.check_plan(store, run, layout, leave={3})
    with pytest.raises(ValueError, match="leave"):
        carry_out(store, run, layout, _now, leave={3})


# Refused before any move, naming the record.


@pytest.mark.parametrize("how", ["the look", "carry_out"])
@pytest.mark.parametrize(
    ("plan", "fetched", "words", "record_id"),
    [
        (
            [Action(model.FETCH, 3, None, "staging/3/x.pdf", "mirror/3/x.pdf", "r")],
            {2},
            "action 2 .*has a source",
            3,
        ),
        ([Action(model.FETCH, 3, None, None, None, "r")], {2}, "has no target", 3),
        (
            [Action(model.FETCH, 3, None, None, "mirror/4/x.pdf", "r")],
            {2},
            r"action 2 \(fetch mirror/4/x.pdf\).*not in its record's folder",
            3,
        ),
        (
            [Action(model.FETCH, 3, None, None, "mirror/x.pdf", "r")],
            set(),
            "not in its record's folder",
            3,
        ),
        (
            [Action(model.FETCH, 3, None, None, "mirror/3/sub/x.pdf", "r")],
            {2},
            "not in its record's folder",
            3,
        ),
        (
            [Action(model.FETCH, 3, None, None, "staging/3/x.pdf", "r")],
            {2},
            "not in its record's folder",
            3,
        ),
        (
            [Action(model.FETCH, 3, None, None, "mirror/../3/x.pdf", "r")],
            {2},
            "not one of the source's folder",
            3,
        ),
        (
            [Action(model.FETCH, NO_RECORD, None, None, "mirror/x.pdf", "r")],
            {2},
            "not in its record's folder",
            NO_RECORD,
        ),
        (
            [fetch(3, "y.pdf"), fetch(3, "y.pdf")],
            {2},
            "action 3 .*the same target as action 2",
            3,
        ),
        (
            [rename(3, "x.pdf", "y.pdf"), fetch(3, "y.pdf")],
            set(),
            "action 3 .*the same target as action 2",
            3,
        ),
        ([fetch(3, "lost.pdf")], {2}, "neither its source .* nor its target", 3),
        ([fetch(3, "x.pdf")], {2}, "action 2 .*another file", 3),
        ([fetch(3, "d")], {2}, "action 2 .*not a file or a symbolic link", 3),
    ],
    ids=[
        "a source",
        "no target",
        "another record's folder",
        "directly in the mirror, not fetched",
        "a folder in a folder",
        "a target in staging",
        "a path that leaves",
        "no record's",
        "two fetches onto one name",
        "a rename and a fetch not fetched onto one name",
        "neither staged nor moved in",
        "a target held by a file no action moves",
        "a staged folder",
    ],
)
def test_a_fetch_out_of_place_is_refused_before_any_move_naming_its_record(
    source: tuple[SourceLayout, Store, Run],
    plan: list[Action],
    fetched: set[int],
    words: str,
    record_id: int,
    how: str,
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, "staging/3/x.pdf", b"staged x")
    write(layout, "staging/3/y.pdf", b"staged y")
    write(layout, "staging/3/d/inner.pdf", b"inner")
    store.set_actions(run.run_id, [_first_record(layout), *plan])
    before = everything(layout)

    with pytest.raises(ApplyStop, match=words) as raised:
        if how == "the look":
            apply.check_plan(store, run, layout, fetched=fetched)
        else:
            carry_out(store, run, layout, _now, fetched=fetched)

    assert raised.value.record_id == record_id
    assert everything(layout) == before
    _nothing_moved(layout, store, run, files(layout))


@pytest.mark.parametrize("how", ["the look", "carry_out"])
@pytest.mark.parametrize(
    ("place", "record_id"),
    [("staging", None), ("staging/3", 3), ("mirror", None), ("mirror/3", 3)],
)
def test_a_folder_on_the_way_of_a_fetch_that_is_not_one_is_refused(
    tmp_path: Path,
    source: tuple[SourceLayout, Store, Run],
    place: str,
    record_id: int | None,
    how: str,
) -> None:
    layout, store, run = source
    write(layout, "staging/3/x.pdf", b"x")
    store.set_actions(run.run_id, [fetch(3, "x.pdf")])
    path = layout.root / place
    outside = tmp_path / "outside"
    if path.exists():
        path.rename(outside)
    else:
        outside.mkdir()
    path.symlink_to(outside, target_is_directory=True)
    before = sorted((folder, names) for folder, _, names in os.walk(tmp_path))

    with pytest.raises(ApplyStop, match=f"{place} is not a folder") as raised:
        if how == "the look":
            apply.check_plan(store, run, layout, fetched={1})
        else:
            carry_out(store, run, layout, _now, fetched={1})

    assert raised.value.record_id == record_id
    assert sorted((folder, names) for folder, _, names in os.walk(tmp_path)) == before
    assert pending(store, run) == [1]


def test_a_refusal_of_no_one_records_action_names_no_record(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    write(layout, f"archive/{RUN}/manifest.tsv", b"not the header\n")
    store.set_actions(run.run_id, [archive(3, "x.pdf")])

    with pytest.raises(ApplyStop, match="manifest .* is damaged") as raised:
        carry_out(store, run, layout, _now, fetched=set())

    assert raised.value.record_id is None


def test_a_refusal_of_an_archive_or_a_rename_names_its_record(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    write(layout, "mirror/5/a.pdf", b"a")
    write(layout, "mirror/5/b.pdf", b"another file")
    store.set_actions(run.run_id, [rename(5, "a.pdf", "b.pdf")])

    with pytest.raises(ApplyStop, match="another file") as raised:
        apply.check_plan(store, run, layout)

    assert raised.value.record_id == 5


def test_a_move_that_fails_settles_what_was_carried_out_and_names_its_record(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"old")
    write(layout, "staging/3/x.pdf", b"new")
    store.set_actions(
        run.run_id, [archive(3, "x.pdf", "replaced", FILE_A), fetch(3, "x.pdf", FILE_A)]
    )
    settle = Settling(store, run)
    calls = [0]
    real = fileio.move_new

    def failing(source: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 2:
            raise PermissionError(13, "made-up refusal")
        real(source, target)

    monkeypatch.setattr(apply, "move_new", failing)

    with pytest.raises(ApplyStop, match=r"action 2 \(fetch .*made-up") as raised:
        carry_out(store, run, layout, _now, fetched={2}, settle=settle)

    assert raised.value.record_id == 3
    assert settle.calls == [(3, [1])]
    assert everything(layout) == {
        "staging/3/x.pdf": b"new",
        f"archive/{RUN}/3/x.pdf": b"old",
    }


# Taking up a staged file's move after a stop.


def _old_copy_and_staged(layout: SourceLayout, store: Store, run: Run) -> Path:
    write(layout, "mirror/3/x.pdf", b"old")
    write(layout, "staging/3/x.pdf", b"new")
    store.set_actions(
        run.run_id, [archive(3, "x.pdf", "replaced", FILE_A), fetch(3, "x.pdf", FILE_A)]
    )
    archived = layout.archive_dir(RUN) / "3" / "x.pdf"
    archived.parent.mkdir(parents=True)
    return archived


@pytest.mark.parametrize(
    ("state", "moves_left"),
    [
        ("nothing made", [("mirror", "archive"), ("staging", "mirror")]),
        ("the archive cut", [("staging", "mirror")]),
        ("the archive made", [("staging", "mirror")]),
        ("the fetch cut", []),
        ("both made, not marked", []),
    ],
)
def test_an_archive_and_a_staged_file_onto_its_name_are_taken_up_at_each_state(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    moves_left: list[tuple[str, str]],
) -> None:
    layout, store, run = source
    archived = _old_copy_and_staged(layout, store, run)
    at, staged = layout.mirror / "3" / "x.pdf", layout.staging / "3" / "x.pdf"
    if state == "the archive cut":
        os.link(at, archived)
    elif state != "nothing made":
        os.rename(at, archived)
    if state == "the fetch cut":
        os.link(staged, at)
    elif state == "both made, not marked":
        os.rename(staged, at)
    made = count_moves(monkeypatch)
    settle = Settling(store, run)

    assert carry_out(store, run, layout, _now, fetched={2}, settle=settle) == 2

    assert [
        (s.relative_to(layout.root).parts[0], t.relative_to(layout.root).parts[0])
        for s, t in made
    ] == moves_left
    assert everything(layout) == {
        "mirror/3/x.pdf": b"new",
        f"archive/{RUN}/3/x.pdf": b"old",
    }
    assert manifest(layout)[1:] == [
        [f"archive/{RUN}/3/x.pdf", "mirror/3/x.pdf", "replaced", FILE_A, "3"]
    ]
    assert staging_folders(layout) == {"staging"}
    one_name_each(layout)
    assert settle.calls == [(3, [1, 2])]
    assert pending(store, run) == []


def test_a_settle_that_raises_leaves_the_moves_made_and_is_asked_again(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _old_copy_and_staged(layout, store, run)

    def refusing(record_id: int, seqs: Sequence[int]) -> None:
        raise _Crash

    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, fetched={2}, settle=refusing)

    after = {"mirror/3/x.pdf": b"new", f"archive/{RUN}/3/x.pdf": b"old"}
    assert everything(layout) == after
    assert pending(store, run) == [1, 2]
    made = count_moves(monkeypatch)
    settle = Settling(store, run)

    assert carry_out(store, run, layout, _now, fetched={2}, settle=settle) == 2

    assert made == []
    assert settle.calls == [(3, [1, 2])]
    assert everything(layout) == after
    assert len(manifest(layout)) == 2


def _staged_kinds(layout: SourceLayout, store: Store, run: Run) -> None:
    """A plan of every kind of staged move, with what is held back, and its folder."""
    for relative, content in [
        ("mirror/3/x.pdf", b"old A"),
        ("staging/3/x.pdf", b"new A"),
        ("mirror/3/a.pdf", b"B"),
        ("staging/3/a.pdf", b"C"),
        ("mirror/5/p.pdf", b"P"),
        ("mirror/5/q.pdf", b"Q"),
        ("staging/5/r.pdf", b"R"),
        ("staging/7/n.pdf", b"N"),
        ("mirror/9/m.pdf", b"old D"),
        ("mirror/11/k.pdf", b"K"),
        ("staging/11/j.pdf", b"J"),
    ]:
        write(layout, relative, content)
    store.set_actions(
        run.run_id,
        [
            mark(3),
            fetch(3, "x.pdf", FILE_A),
            archive(3, "x.pdf", "replaced", FILE_A),
            rename(3, "a.pdf", "b.pdf", FILE_B),
            fetch(3, "a.pdf", FILE_C),
            rename(5, "p.pdf", "q.pdf"),
            rename(5, "q.pdf", "p.pdf"),
            fetch(5, "r.pdf"),
            fetch(7, "n.pdf"),
            fetch(9, "m.pdf", FILE_D),
            archive(9, "m.pdf", "replaced", FILE_D),
            archive(11, "k.pdf"),
            fetch(11, "j.pdf"),
        ],
    )


FETCHED = {2, 5, 8, 9, 13}
LEAVE = {11}
STAGED_MOVES = 9
STAGED_END = {
    "mirror/3/x.pdf": b"new A",
    "mirror/3/a.pdf": b"C",
    "mirror/3/b.pdf": b"B",
    "mirror/5/p.pdf": b"Q",
    "mirror/5/q.pdf": b"P",
    "mirror/5/r.pdf": b"R",
    "mirror/7/n.pdf": b"N",
    "mirror/9/m.pdf": b"old D",
    "mirror/11/k.pdf": b"K",
    "staging/11/j.pdf": b"J",
    f"archive/{RUN}/3/x.pdf": b"old A",
}


def test_the_plan_of_every_staged_kind_ends_as_expected(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    settle = Settling(store, run)
    made = count_moves(monkeypatch)

    assert apply.check_plan(store, run, layout, fetched=FETCHED, leave=LEAVE) == 8
    assert (
        carry_out(store, run, layout, _now, settle=settle, fetched=FETCHED, leave=LEAVE)
        == 8
    )

    assert len(made) == STAGED_MOVES
    assert everything(layout) == STAGED_END
    assert staging_folders(layout) == {"staging", "staging/11"}
    assert [line[1] for line in manifest(layout)[1:]] == ["mirror/3/x.pdf"]
    assert settle.calls == [(3, [2, 3, 4, 5]), (5, [6, 7, 8]), (7, [9])]
    assert pending(store, run) == [1, 10, 11, 12, 13]


def _finish_staged(
    layout: SourceLayout, store: Store, run: Run, settle: Settling
) -> None:
    """Call again until done; check the end against the uninterrupted call's."""
    assert (
        carry_out(store, run, layout, _now, settle=settle, fetched=FETCHED, leave=LEAVE)
        >= 0
    )
    assert everything(layout) == STAGED_END
    assert staging_folders(layout) == {"staging", "staging/11"}
    assert [line[1] for line in manifest(layout)[1:]] == ["mirror/3/x.pdf"]
    assert settled(settle.calls) == {3: [2, 3, 4, 5], 5: [6, 7, 8], 7: [9]}
    assert pending(store, run) == [1, 10, 11, 12, 13]
    one_name_each(layout)
    assert [record for record, _ in ring_events(store, run)] == [5]


@pytest.mark.parametrize(
    "linked", [False, True], ids=["before the move", "between link and unlink"]
)
@pytest.mark.parametrize("n", range(1, STAGED_MOVES + 1))
def test_a_stop_at_any_move_of_a_staged_plan_is_taken_up(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    n: int,
    linked: bool,
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    settle = Settling(store, run)
    crash_at_move(monkeypatch, n, linked=linked)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, settle=settle, fetched=FETCHED, leave=LEAVE)
    monkeypatch.undo()

    _finish_staged(layout, store, run, settle)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_a_stop_at_a_settle_of_a_staged_plan_is_taken_up(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    n: int,
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    settle = Settling(store, run)
    crash_at_call(monkeypatch, store, "settle", n)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, settle=settle, fetched=FETCHED, leave=LEAVE)
    monkeypatch.undo()
    asked = settle.calls.pop()

    _finish_staged(layout, store, run, settle)
    assert asked in settle.calls


def test_a_staging_folder_emptied_before_a_failure_goes_when_the_record_ends(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    write(layout, "staging/3/x.pdf", b"new")
    write(layout, "mirror/3/a.pdf", b"A")
    store.set_actions(run.run_id, [fetch(3, "x.pdf"), rename(3, "a.pdf", "b.pdf")])
    calls = [0]
    real = fileio.move_new

    def failing(source: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 2:
            raise PermissionError(13, "made-up refusal")
        real(source, target)

    monkeypatch.setattr(apply, "move_new", failing)
    with pytest.raises(ApplyStop, match="action 2 .*made-up"):
        carry_out(store, run, layout, _now, fetched={1})
    assert pending(store, run) == [2]
    monkeypatch.undo()

    assert carry_out(store, run, layout, _now, fetched={1}) == 1

    assert everything(layout) == {"mirror/3/x.pdf": b"new", "mirror/3/b.pdf": b"A"}
    assert staging_folders(layout) == {"staging"}


def test_the_event_of_a_ring_of_a_record_left_whole_is_passed_by(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A swap closed and marked, then a later move of the record failed: the
    # record has not begun (nothing made and unmarked) and may be left; its
    # ring's event, which no ring of the plan looked at matches, is passed by.
    layout, store, run = source
    _swap(layout, store, run)
    write(layout, "mirror/3/c.pdf", b"C")
    store.connection_for_tests.execute(
        "INSERT INTO action (run_id, seq, kind, record_id, source, target, reason)"
        " VALUES (?, 3, 'rename', 3, 'mirror/3/c.pdf', 'mirror/3/d.pdf', 'r')",
        (run.run_id,),
    )
    calls = [0]
    real = fileio.move_new

    def failing(source: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 4:
            raise PermissionError(13, "made-up refusal")
        real(source, target)

    monkeypatch.setattr(apply, "move_new", failing)
    with pytest.raises(ApplyStop, match="action 3 .*made-up"):
        carry_out(store, run, layout, _now, fetched=set())
    monkeypatch.undo()
    assert len(ring_events(store, run)) == 1
    assert pending(store, run) == [3]
    made = count_moves(monkeypatch)

    assert apply.begun_now(store, run, layout, fetched=set()) == set()
    assert apply.check_plan(store, run, layout, fetched=set(), leave={3}) == 0
    assert carry_out(store, run, layout, _now, fetched=set(), leave={3}) == 0

    assert made == []
    assert files(layout) == {**SWAPPED, "mirror/3/c.pdf": b"C"}
    assert pending(store, run) == [3]


# What the engine would hold back, said before it moves (fix round 0).


def _state(layout: SourceLayout, store: Store, run: Run) -> object:
    """Everything a look could change: every file and folder, the manifest's bytes,
    every action's mark, every event."""
    manifest_path = layout.archive_dir(RUN) / "manifest.tsv"
    sql = store.connection_for_tests
    return (
        everything(layout),
        folders(layout),
        staging_folders(layout),
        manifest_path.read_bytes() if manifest_path.exists() else None,
        sql.execute("SELECT seq, done_at FROM action ORDER BY seq").fetchall(),
        store.events(run.run_id),
    )


def held_now(
    store: Store,
    run: Run,
    layout: SourceLayout,
    *,
    fetched: Collection[int],
    leave: Collection[int] = (),
) -> set[int]:
    """The engine's word, checked to change nothing, and to be look_plan's."""
    before = _state(layout, store, run)
    held = apply.held_back_now(store, run, layout, fetched=fetched, leave=leave)
    moves = apply.check_plan(store, run, layout, fetched=fetched, leave=leave)
    looked = apply.look_plan(store, run, layout, fetched=fetched, leave=leave)
    assert looked == (moves, held)
    assert _state(layout, store, run) == before
    return held


def left_pending(store: Store, run: Run, leave: Collection[int] = ()) -> set[int]:
    """The actions pending, but the MARKs of records not left (never the engine's)."""
    return {
        seq
        for seq, action in store.pending_actions(run.run_id)
        if action.kind != model.MARK or action.record_id in leave
    }


def test_the_engine_says_what_it_would_hold_back_and_holds_back_that(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    store.set_phase(run.run_id, model.APPLY)

    held = held_now(store, run, layout, fetched=FETCHED, leave=LEAVE)
    carry_out(store, run, layout, _now, fetched=FETCHED, leave=LEAVE)

    assert held == {10, 11, 12, 13}
    assert left_pending(store, run, LEAVE) == held
    assert held_now(store, run, layout, fetched=FETCHED, leave=LEAVE) == held


@pytest.mark.parametrize("state", ["archived", "archived and renamed onto", "cut"])
def test_what_the_folder_shows_made_is_not_said_held_back(
    source: tuple[SourceLayout, Store, Run], state: str
) -> None:
    # The plan alone holds back the fetch, the old copy's archive and the
    # rename onto its name; the old copy found archived, only the fetch waits.
    layout, store, run = source
    _not_fetched(layout, store, run)
    archived = layout.archive_dir(RUN) / "3" / "x.pdf"
    archived.parent.mkdir(parents=True)
    if state == "cut":
        os.link(layout.mirror / "3" / "x.pdf", archived)
    else:
        os.rename(layout.mirror / "3" / "x.pdf", archived)
    if state == "archived and renamed onto":
        os.rename(layout.mirror / "3" / "y.pdf", layout.mirror / "3" / "x.pdf")
    plan = store.pending_actions(run.run_id)

    held = held_now(store, run, layout, fetched=set())
    carry_out(store, run, layout, _now, fetched=set())

    assert apply.held_back(plan, set()) == {1, 2, 3}
    assert held == {1}
    assert left_pending(store, run) == held


def test_every_pending_action_of_a_record_left_is_said_held_back(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    store.set_phase(run.run_id, model.APPLY)

    held = held_now(store, run, layout, fetched=FETCHED, leave={3, 11})

    assert held >= {1, 2, 3, 4, 5, 12, 13}
    assert held == {1, 2, 3, 4, 5, 10, 11, 12, 13}


@pytest.mark.parametrize(
    "linked", [False, True], ids=["before the move", "between link and unlink"]
)
@pytest.mark.parametrize("n", range(1, STAGED_MOVES + 1))
def test_what_is_said_held_back_holds_after_a_stop_and_its_take_up(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    n: int,
    linked: bool,
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    store.set_phase(run.run_id, model.APPLY)
    before = held_now(store, run, layout, fetched=FETCHED, leave=LEAVE)
    crash_at_move(monkeypatch, n, linked=linked)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, fetched=FETCHED, leave=LEAVE)
    monkeypatch.undo()

    after_the_stop = held_now(store, run, layout, fetched=FETCHED, leave=LEAVE)
    carry_out(store, run, layout, _now, fetched=FETCHED, leave=LEAVE)

    assert before == after_the_stop == left_pending(store, run, LEAVE)
    assert everything(layout) == STAGED_END


@pytest.mark.parametrize(
    ("plan", "fetched", "leave"),
    [
        (
            [Action(model.FETCH, 3, None, "staging/3/x.pdf", "mirror/3/x.pdf", "r")],
            {1},
            set(),
        ),
        ([fetch(3, "lost.pdf")], {1}, set()),
        ([rename(3, "x.pdf", "y.pdf"), fetch(3, "y.pdf")], set(), set()),
    ],
    ids=["a source", "neither staged nor moved in", "one target"],
)
def test_the_engine_refuses_to_say_what_it_would_refuse_to_carry_out(
    source: tuple[SourceLayout, Store, Run],
    plan: list[Action],
    fetched: set[int],
    leave: set[int],
) -> None:
    layout, store, run = source
    write(layout, "mirror/3/x.pdf", b"x")
    store.set_actions(run.run_id, plan)
    with pytest.raises(ApplyStop) as looked:
        apply.check_plan(store, run, layout, fetched=fetched, leave=leave)
    before = _state(layout, store, run)

    with pytest.raises(ApplyStop) as said:
        apply.held_back_now(store, run, layout, fetched=fetched, leave=leave)

    assert str(said.value) == str(looked.value)
    assert said.value.record_id == looked.value.record_id == 3
    assert _state(layout, store, run) == before
    assert held_now(store, run, layout, fetched=fetched, leave={3}) == set(
        range(1, len(plan) + 1)
    )


# Fix round 1: every stop for one record's sake names it; a staged file is a
# regular file; which records have begun.


def _looks(
    store: Store,
    run: Run,
    layout: SourceLayout,
    *,
    fetched: Collection[int],
    leave: Collection[int] = (),
) -> list[Callable[[], object]]:
    """The three calls that make the engine's look: check_plan, held_back_now, carry_out."""
    return [
        lambda: apply.check_plan(store, run, layout, fetched=fetched, leave=leave),
        lambda: apply.held_back_now(store, run, layout, fetched=fetched, leave=leave),
        lambda: carry_out(store, run, layout, _now, fetched=fetched, leave=leave),
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads whatever the permissions say")
def test_a_record_that_cannot_be_finished_is_named(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    # The reviewer's probe P5: staging/3 can be passed through, not listed.
    layout, store, run = source
    write(layout, "staging/3/x.pdf", b"new")
    store.set_actions(run.run_id, [fetch(3, "x.pdf", FILE_A)])
    (layout.staging / "3").chmod(0o300)
    try:
        with pytest.raises(ApplyStop, match="cannot move") as first:
            carry_out(store, run, layout, _now, fetched={1})
        with pytest.raises(ApplyStop, match="cannot finish record 3") as again:
            carry_out(store, run, layout, _now, fetched={1})
    finally:
        (layout.staging / "3").chmod(0o755)

    assert first.value.record_id == 3
    assert again.value.record_id == 3
    assert pending(store, run) == [1]


@pytest.mark.parametrize(
    "kind", ["a symbolic link", "a dangling link", "a folder", "a pipe"]
)
@pytest.mark.parametrize(
    "call", [0, 1, 2], ids=["check_plan", "held_back_now", "carry_out"]
)
def test_a_staged_place_that_is_not_a_regular_file_is_refused(
    source: tuple[SourceLayout, Store, Run], tmp_path: Path, kind: str, call: int
) -> None:
    layout, store, run = source
    write(layout, "mirror/5/y.pdf", b"y")
    staged = layout.staging / "3" / "x.pdf"
    staged.parent.mkdir(parents=True)
    elsewhere = write(layout, "mirror/5/elsewhere.pdf", b"elsewhere")
    if kind == "a symbolic link":
        staged.symlink_to(elsewhere)
    elif kind == "a dangling link":
        staged.symlink_to(tmp_path / "nowhere")
    elif kind == "a folder":
        staged.mkdir()
    else:
        os.mkfifo(staged)
    store.set_actions(run.run_id, [archive(5, "y.pdf"), fetch(3, "x.pdf", FILE_A)])
    before = _state(layout, store, run)

    with pytest.raises(ApplyStop, match=r"action 2 \(fetch mirror/3/x.pdf\)") as raised:
        _looks(store, run, layout, fetched={2})[call]()

    assert raised.value.record_id == 3
    assert "nothing was moved" in str(raised.value)
    assert _state(layout, store, run) == before


def test_an_archive_or_a_rename_of_a_link_stays_as_it_was(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    (layout.mirror / "3").mkdir()
    (layout.mirror / "3" / "link.pdf").symlink_to("nowhere.pdf")
    (layout.mirror / "3" / "other.pdf").symlink_to("nowhere.pdf")
    store.set_actions(
        run.run_id, [archive(3, "link.pdf"), rename(3, "other.pdf", "renamed.pdf")]
    )

    assert carry_out(store, run, layout, _now, fetched=set()) == 2

    assert files(layout) == {
        "mirror/3/renamed.pdf": "-> nowhere.pdf",
        f"archive/{RUN}/3/link.pdf": "-> nowhere.pdf",
    }


def _begun(
    store: Store, run: Run, layout: SourceLayout, fetched: Collection[int]
) -> set[int]:
    """The engine's word on the records begun, checked to change nothing."""
    before = _state(layout, store, run)
    begun = apply.begun_now(store, run, layout, fetched=fetched)
    assert _state(layout, store, run) == before
    return begun


def _probe_p3(
    layout: SourceLayout, store: Store, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe P3: record 3's old copy archived, its fetch moved in, a
    ring member set aside with two names, a stop; nothing marked."""
    write(layout, "mirror/3/x.pdf", b"old X")
    write(layout, "staging/3/x.pdf", b"new X")
    write(layout, "mirror/3/p.pdf", b"P")
    write(layout, "mirror/3/q.pdf", b"Q")
    write(layout, "mirror/5/z.pdf", b"Z")
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf", "replaced", FILE_A),
            fetch(3, "x.pdf", FILE_A),
            rename(3, "p.pdf", "q.pdf"),
            rename(3, "q.pdf", "p.pdf"),
            archive(5, "z.pdf"),
        ],
    )
    crash_at_move(monkeypatch, 3, linked=True)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, fetched={2})
    monkeypatch.undo()


@pytest.mark.parametrize(
    "call", [0, 1, 2], ids=["check_plan", "held_back_now", "carry_out"]
)
def test_a_record_begun_is_not_left(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch, call: int
) -> None:
    layout, store, run = source
    _probe_p3(layout, store, run, monkeypatch)
    before = _state(layout, store, run)

    assert _begun(store, run, layout, {2}) == {3}
    with pytest.raises(ApplyStop, match="record 3 .*begun") as raised:
        _looks(store, run, layout, fetched={2}, leave={3})[call]()

    assert raised.value.record_id == 3
    assert "nothing was moved" in str(raised.value)
    assert _state(layout, store, run) == before


def test_a_record_begun_is_finished_and_then_none_is_begun(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _probe_p3(layout, store, run, monkeypatch)

    assert carry_out(store, run, layout, _now, fetched={2}, leave={5}) == 4

    assert _begun(store, run, layout, {2}) == set()
    assert pending(store, run) == [5]
    assert files(layout) == {
        "mirror/3/x.pdf": b"new X",
        "mirror/3/p.pdf": b"Q",
        "mirror/3/q.pdf": b"P",
        "mirror/5/z.pdf": b"Z",
        f"archive/{RUN}/3/x.pdf": b"old X",
    }
    one_name_each(layout)


def test_none_is_begun_before_any_move_and_a_record_is_left_as_before(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    store.set_phase(run.run_id, model.APPLY)
    write(layout, "mirror/3/b.pdf", b"another file")  # record 3's folder refused

    assert _begun(store, run, layout, FETCHED) == set()
    assert apply.check_plan(store, run, layout, fetched=FETCHED, leave={3, 11}) == 4
    assert carry_out(store, run, layout, _now, fetched=FETCHED, leave={3, 11}) == 4
    assert _begun(store, run, layout, FETCHED) == set()


def test_a_ring_closed_and_not_marked_is_begun(
    source: tuple[SourceLayout, Store, Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    layout, store, run = source
    _swap(layout, store, run)
    crash_at_call(monkeypatch, store, "mark_actions_done", 1)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, fetched=set())
    monkeypatch.undo()

    assert _begun(store, run, layout, set()) == {3}
    with pytest.raises(ApplyStop, match="record 3 .*begun"):
        apply.check_plan(store, run, layout, fetched=set(), leave={3})


STAGED_RECORD_OF_MOVE = [3, 3, 3, 3, 5, 5, 5, 5, 7]
"""The record of each move of the plan of :func:`_staged_kinds`, in the order made."""


@pytest.mark.parametrize(
    "linked", [False, True], ids=["before the move", "between link and unlink"]
)
@pytest.mark.parametrize("n", range(1, STAGED_MOVES + 1))
def test_after_a_stop_the_record_begun_is_named_and_none_once_taken_up(
    source: tuple[SourceLayout, Store, Run],
    monkeypatch: pytest.MonkeyPatch,
    n: int,
    linked: bool,
) -> None:
    layout, store, run = source
    _staged_kinds(layout, store, run)
    store.set_phase(run.run_id, model.APPLY)
    crash_at_move(monkeypatch, n, linked=linked)
    with pytest.raises(_Crash):
        carry_out(store, run, layout, _now, fetched=FETCHED, leave=LEAVE)
    monkeypatch.undo()
    record = STAGED_RECORD_OF_MOVE[n - 1]
    first_of_its_record = STAGED_RECORD_OF_MOVE.index(record) == n - 1

    begun = _begun(store, run, layout, FETCHED)
    carry_out(store, run, layout, _now, fetched=FETCHED, leave=LEAVE)

    assert begun == (set() if first_of_its_record and not linked else {record})
    assert _begun(store, run, layout, FETCHED) == set()
    assert everything(layout) == STAGED_END


# Fix round 2: a record has begun only where the folder proves a move.


def _p6(layout: SourceLayout, store: Store, run: Run, case: str) -> None:
    """The reviewer's probe P6: nothing moved; record 3's staged file lost."""
    same = case == "the new bytes as the old"
    write(layout, "mirror/3/x.pdf", b"same" if same else b"old X")
    write(layout, "staging/3/x.pdf", b"same" if same else b"new X")
    write(layout, "mirror/5/k.pdf", b"K")
    store.set_actions(
        run.run_id,
        [
            archive(3, "x.pdf", "replaced", FILE_A),
            fetch(3, "x.pdf", FILE_A),
            archive(5, "k.pdf"),
        ],
    )
    if case == "staging a file":
        for path in sorted(layout.staging.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        layout.staging.rmdir()
        layout.staging.write_bytes(b"x")
    else:
        (layout.staging / "3" / "x.pdf").unlink()


@pytest.mark.parametrize(
    "case", ["the staged file lost", "staging a file", "the new bytes as the old"]
)
def test_a_fetch_whose_staged_file_is_lost_has_not_begun_and_its_record_is_left(
    source: tuple[SourceLayout, Store, Run], case: str
) -> None:
    layout, store, run = source
    _p6(layout, store, run, case)
    words = (
        "staging is not a folder"
        if case == "staging a file"
        else "x.pdf is not there, though a move after it was made"
    )

    assert _begun(store, run, layout, {2}) == set()
    with pytest.raises(ApplyStop, match=words) as refused:
        carry_out(store, run, layout, _now, fetched={2})
    assert "has begun" not in str(refused.value)
    assert carry_out(store, run, layout, _now, fetched={2}, leave={3}) == 1

    assert pending(store, run) == [1, 2]
    assert files(layout) == {
        "mirror/3/x.pdf": b"same" if case == "the new bytes as the old" else b"old X",
        f"archive/{RUN}/5/k.pdf": b"K",
    }


def test_actions_on_one_place_make_no_chain_that_reads_as_begun(
    source: tuple[SourceLayout, Store, Run],
) -> None:
    # A plan the look refuses (a fetch onto a name a ring holds) and a stale
    # fetched: kept, the first two would read as a rename then a fetch, made.
    layout, store, run = source
    write(layout, "mirror/3/a.pdf", b"A")
    write(layout, "mirror/3/b.pdf", b"B")
    store.set_actions(
        run.run_id,
        [fetch(3, "a.pdf"), rename(3, "a.pdf", "b.pdf"), rename(3, "b.pdf", "a.pdf")],
    )

    assert _begun(store, run, layout, {1}) == set()
    with pytest.raises(ApplyStop, match="the same target as action 1") as refused:
        apply.check_plan(store, run, layout, fetched={1})
    assert refused.value.record_id == 3
    assert apply.check_plan(store, run, layout, fetched={1}, leave={3}) == 0


def _untouched_site(
    layout: SourceLayout, store: Store, run: Run, rng: random.Random
) -> set[int]:
    """A random plan on a folder where no move was ever made, then changed by
    hand (staged files removed; files of the mirror removed or files put on
    free targets; record folders swapped; staging made a file); the fetched a
    caller would give: the fetches whose staged file is there, or whose target
    holds its bytes."""
    files: dict[str, bytes] = {}
    actions: list[Action] = []
    counter = iter(range(10**6))

    def content() -> bytes:
        return f"content {next(counter)}".encode()

    for record in sorted(rng.sample(range(1, 30), rng.randint(2, 5))):
        names = iter(f"r{record}-n{k}.pdf" for k in range(100))
        for _ in range(rng.randint(1, 4)):
            kind = rng.choice(
                ["archive", "rename", "chain", "ring", "replace", "new", "away"]
            )
            if kind == "archive":
                x = next(names)
                files[f"mirror/{record}/{x}"] = content()
                actions.append(archive(record, x))
            elif kind == "rename":
                x, y = next(names), next(names)
                files[f"mirror/{record}/{x}"] = content()
                actions.append(rename(record, x, y))
            elif kind == "chain":
                x, y, z = next(names), next(names), next(names)
                files[f"mirror/{record}/{x}"] = content()
                files[f"mirror/{record}/{y}"] = content()
                actions += [rename(record, x, y), rename(record, y, z)]
            elif kind == "ring":
                x, y = next(names), next(names)
                files[f"mirror/{record}/{x}"] = content()
                files[f"mirror/{record}/{y}"] = content()
                actions += [rename(record, x, y), rename(record, y, x)]
            elif kind == "replace":
                x, file_id = (
                    next(names),
                    f"{next(counter):08x}-0000-0000-0000-000000000000",
                )
                files[f"mirror/{record}/{x}"] = old = content()
                files[f"staging/{record}/{x}"] = (
                    old if rng.random() < 0.3 else content()
                )
                actions += [
                    archive(record, x, "replaced", file_id),
                    fetch(record, x, file_id),
                ]
            elif kind == "new":
                x = next(names)
                files[f"staging/{record}/{x}"] = content()
                actions.append(fetch(record, x))
            else:
                x, y = next(names), next(names)
                files[f"mirror/{record}/{x}"] = content()
                files[f"staging/{record}/{x}"] = content()
                actions += [rename(record, x, y), fetch(record, x)]
    rng.shuffle(actions)
    for relative, data in files.items():
        write(layout, relative, data)
    store.set_actions(run.run_id, actions)
    staged = {
        a.target.replace("mirror/", "staging/", 1)
        for a in actions
        if a.kind == model.FETCH and a.target is not None
    }
    for relative in sorted(staged & set(files)):
        if rng.random() < 0.4:
            (layout.root / relative).unlink()
    # Files of the mirror removed, or files put on free targets, not both: a
    # source removed with files on every target up to it is, by names, a chain
    # made (a limit of names, not of the engine).
    by_hand = rng.choice(["removed", "put on targets", "neither"])
    for relative in sorted(files):
        if (
            by_hand == "removed"
            and relative.startswith("mirror/")
            and rng.random() < 0.2
        ):
            (layout.root / relative).unlink()
    for action in actions:
        target = action.target
        if (
            by_hand == "put on targets"
            and target is not None
            and action.kind != model.ARCHIVE
            and rng.random() < 0.3
            and not (layout.root / target).exists()
        ):
            write(layout, target, content())
    records = sorted({a.record_id for a in actions})
    if len(records) > 1 and rng.random() < 0.2:
        one, other = (layout.mirror / str(r) for r in rng.sample(records, 2))
        for path in (one, other):
            path.mkdir(exist_ok=True)
        one.rename(layout.mirror / "swapping")
        other.rename(one)
        (layout.mirror / "swapping").rename(other)
    if rng.random() < 0.1:
        shutil.rmtree(layout.staging)
        layout.staging.write_bytes(b"not a folder")
    fetched = set()
    for seq, action in enumerate(actions, start=1):
        if action.kind != model.FETCH or action.target is None:
            continue
        place = action.target.replace("mirror/", "staging/", 1)
        at_target = layout.root / action.target
        if (layout.root / place).is_file() or (
            at_target.is_file() and at_target.read_bytes() == files[place]
        ):
            fetched.add(seq)
    return fetched


@pytest.mark.parametrize("seed", range(150))
def test_where_no_move_was_ever_made_no_record_has_begun_and_each_can_be_left(
    tmp_path: Path, seed: int
) -> None:
    layout, store, run = _begin(tmp_path / "nzgd")
    with store:
        fetched = _untouched_site(layout, store, run, random.Random(seed))

        assert _begun(store, run, layout, fetched) == set()
        leave: set[int] = set()
        for _ in range(40):
            try:
                apply.check_plan(store, run, layout, fetched=fetched, leave=leave)
                break
            except ApplyStop as refused:
                assert "has begun" not in str(refused)
                if refused.record_id is None:
                    break
                assert refused.record_id not in leave
                leave.add(refused.record_id)
