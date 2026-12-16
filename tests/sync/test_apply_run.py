"""Phase APPLY of a run, and the look before it, on real folders and a real store.

Every test builds a source's folder and its store in ``tmp_path``: the rows
known before the run, a mirror, the run's listing, the plan the comparison
makes of them, and files staged with their notes as phase FETCH leaves them.
A stop is made by ``move_new`` or a method of the store patched to raise
:class:`_Kill`, which nothing catches, as a killed process would leave
things; or by a folder changed by hand.
"""

import dataclasses
import hashlib
import os
import shutil
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from geotech_extract import fileio
from geotech_extract.sync import apply, folder, model
from geotech_extract.sync import compare as c
from geotech_extract.sync.apply import ApplyStop, archive_place
from geotech_extract.sync.apply_run import (
    EVENT_ARCHIVED_DIFFERS,
    EVENT_FETCH_LOST,
    EVENT_RECORD_LEFT,
    Applied,
    Look,
    apply_run,
    look,
)
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import (
    Action,
    Fetched,
    KnownFile,
    KnownRecord,
    ListedFile,
    ListedRecord,
)
from geotech_extract.sync.rows import PRODUCTION
from geotech_extract.sync.store import RowRefused, Store
from geotech_extract.times import utc_of_listed
from tests.sync.fake_api import file_id
from tests.sync.prepared import (
    add_known_record,
    listed_file,
    listed_record,
    put_files,
)

EARLIER_AT = "2026-11-01T09:00:00Z"
"""When the run before began and ended."""
STARTED = "2026-12-02T10:00:00Z"
"""When the run applied began."""
AT = "2026-12-02T10:30:00Z"
"""When its files were fetched."""
LATER = "2026-12-02T11:00:00Z"
"""The time of the apply."""
HELD_AT = "2026-11-01T09:30:00Z"
"""When the copies held before the run were made and checked."""
TYPES = ("CPT",)
CHANGED = {"size": 777, "last_modified_on": "2026-11-30T01:02:03.4"}
"""A listed file's size and time, changed at the source."""
NO_COPY: dict[str, Any] = {
    "stored_name": None,
    "place": None,
    "bytes": None,
    "sha256": None,
    "etag": None,
    "fetched_at": None,
    "origin": None,
    "held_modified_at": None,
    "checked_at": None,
}

(A, B, C, D, E, F, G, H, J, K, M, N, P, Q, R, S, T, U, V, W, X, Y, Z) = (
    file_id(0xA0 + number) for number in range(23)
)


class _Kill(BaseException):
    """A stop that nothing catches, as a killed process."""


def _later() -> str:
    return LATER


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def data(tag: str, length: int = 600) -> bytes:
    """Made-up bytes, told apart by their tag."""
    return (f"{tag}\n".encode() * length)[:length]


def new(an_id: str) -> bytes:
    """The bytes the run fetched for a file."""
    return data(f"fetched {an_id}", 500)


def fetched(content: bytes) -> Fetched:
    digest = sha(content)
    return Fetched(len(content), digest, f'"0x{digest[:8].upper()}"', True, AT)


def held(
    record_id: int, entry: ListedFile, content: bytes, *, name: str | None = None
) -> KnownFile:
    """A file held before the run under its listed name, every column set."""
    stored = entry.name if name is None else name
    return KnownFile(
        file_id=entry.file_id,
        record_id=record_id,
        listed_name=entry.name,
        listed_size=entry.size,
        last_modified_on=entry.last_modified_on,
        listed=True,
        stored_name=stored,
        status=model.HELD,
        bytes=len(content),
        sha256=sha(content),
        etag='"0xEARLIER"',
        origin="crawler 2024",
        held_modified_at=HELD_AT,
        checked_at=HELD_AT,
        place=f"mirror/{record_id}/{stored}",
        original_name=entry.original_name,
        created_on=entry.created_on,
        is_deleted=entry.is_deleted,
        fetched_at=None,
    )


def to_fetch(record_id: int, entry: ListedFile) -> KnownFile:
    """A file known as to fetch, without a copy."""
    row = held(record_id, entry, b"")
    return dataclasses.replace(row, status=model.TO_FETCH, **NO_COPY)


def fetched_row(record_id: int, entry: ListedFile, content: bytes) -> KnownFile:
    """A file the run fetched, held at its listed name."""
    got = fetched(content)
    return dataclasses.replace(
        held(record_id, entry, content),
        etag=got.etag,
        origin=PRODUCTION,
        held_modified_at=AT,
        checked_at=AT,
        fetched_at=AT,
    )


class Source:
    """A source's folder and its store: a run ended before, and the run applied."""

    def __init__(self, root: Path) -> None:
        self.layout = SourceLayout(root)
        self.layout.create()
        self.store = Store(self.layout.store)
        before = self.store.begin_run(model.KIND_RUN, "1.2.3", EARLIER_AT, types=TYPES)
        self.store.end_run(before.run_id, model.DONE, EARLIER_AT)
        self.earlier = before.run_id
        self.run = self.store.begin_run(model.KIND_RUN, "1.2.3", STARTED, types=TYPES)

    def know(self, listed: ListedRecord, **changes: Any) -> None:
        """Know a record as listed before, seen by the run before."""
        add_known_record(
            self.store,
            listed.record_id,
            record_type=listed.type,
            fields=dict(listed.fields),
            seen_run=self.earlier,
            **changes,
        )

    def hold(
        self,
        record_id: int,
        entry: ListedFile,
        content: bytes,
        *,
        in_mirror: bool = True,
    ) -> KnownFile:
        """Know a file as held, its copy in its record's folder."""
        row = held(record_id, entry, content)
        put_files(self.store, [row])
        if in_mirror:
            self.put(row.place or "", content)
        return row

    def put(self, relative: str, content: bytes) -> Path:
        path = self.layout.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def plan(
        self, *listed: ListedRecord, missed: Mapping[int, bool] | None = None
    ) -> list[Action]:
        """List the records, compare, store the plan, and bring the run to FETCH."""
        run_id = self.run.run_id
        self.store.add_listed_page(run_id, listed)
        for record_id, answered in (missed or {}).items():
            self.store.note_miss(run_id, record_id, answered)
        actions = c.compare(self.store, run_id, TYPES, self.layout.mirror)
        self.store.set_actions(run_id, actions)
        self.store.set_phase(run_id, model.FETCH)
        return actions

    def seq(self, kind: str, record_id: int, an_id: str | None) -> int:
        (found,) = [
            seq
            for seq, action in enumerate(self.store.actions(self.run.run_id), start=1)
            if (action.kind, action.record_id, action.file_id)
            == (kind, record_id, an_id)
        ]
        return found

    def staged_path(self, record_id: int, an_id: str) -> Path:
        action = self.store.actions(self.run.run_id)[
            self.seq(model.FETCH, record_id, an_id) - 1
        ]
        return self.layout.root / folder.staged_place(action.target or "")

    def stage(
        self, record_id: int, an_id: str, content: bytes, *, noted: bytes | None = None
    ) -> int:
        """Put a file fetched into staging and note it, as phase FETCH does."""
        path = self.staged_path(record_id, an_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        got = fetched(content if noted is None else noted)
        self.store.note_fetched(self.run.run_id, record_id, an_id, got)
        return self.seq(model.FETCH, record_id, an_id)

    def look(self) -> Look:
        return look(self.store, self.run, self.layout, _later)

    def at_apply(self) -> None:
        unfinished = self.store.unfinished_run(model.KIND_RUN)
        if unfinished is not None and unfinished.phase != model.APPLY:
            self.store.set_phase(self.run.run_id, model.APPLY)

    def apply(self) -> Applied:
        self.at_apply()
        return apply_run(self.store, self.run, self.layout, _later)

    # What there is.

    def records(self) -> dict[int, KnownRecord]:
        return {record.record_id: record for record in self.store.known_records()}

    def files(self) -> dict[tuple[int, str], KnownFile]:
        return {(row.record_id, row.file_id): row for row in self.store.known_files()}

    def tree(self) -> dict[str, bytes]:
        """Every file under mirror/, archive/ and staging/, by its path."""
        found: dict[str, bytes] = {}
        for top in (self.layout.mirror, self.layout.archive, self.layout.staging):
            for place, _, names in os.walk(top):
                for name in names:
                    path = Path(place) / name
                    found[path.relative_to(self.layout.root).as_posix()] = (
                        path.read_bytes()
                    )
        return found

    def folders(self) -> set[str]:
        """Every folder under mirror/ and staging/."""
        return {
            Path(place).relative_to(self.layout.root).as_posix()
            for top in (self.layout.mirror, self.layout.staging)
            for place, _, _ in os.walk(top)
        }

    def manifest(self) -> list[list[str]]:
        path = self.layout.archive_dir(self.run.name) / apply.MANIFEST
        return [line.split("\t") for line in path.read_text().splitlines()]

    def pending(self) -> list[int]:
        return [seq for seq, _ in self.store.pending_actions(self.run.run_id)]

    def events(self, kind: str) -> list[tuple[int | None, str | None, str]]:
        return [
            (record_id, an_id, words)
            for _, of_kind, record_id, an_id, words in self.store.events(
                self.run.run_id
            )
            if of_kind == kind
        ]

    def notes(self) -> set[tuple[int, str]]:
        return set(self.store.fetched(self.run.run_id))

    def state(self) -> tuple[object, ...]:
        """All a call leaves: files, folders, rows, marks, notes, and events."""
        events = [row[1:] for row in self.store.events(self.run.run_id)]
        return (
            self.tree(),
            self.folders(),
            self.records(),
            self.files(),
            self.pending(),
            self.notes(),
            events,
        )


@pytest.fixture
def source(tmp_path: Path) -> Iterator[Source]:
    made = Source(tmp_path / "nzgd")
    yield made
    made.store.close()


def count_calls(
    monkeypatch: pytest.MonkeyPatch, store: Store, method: str
) -> list[object]:
    calls: list[object] = []
    real = getattr(store, method)

    def counted(*args: object, **kwargs: object) -> object:
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(store, method, counted)
    return calls


def kill_at_call(
    monkeypatch: pytest.MonkeyPatch, store: Store, method: str, n: int, *, after: bool
) -> list[int]:
    """Make the n-th call (from 1) of a store's method stop, before it or after it."""
    calls = [0]
    real = getattr(store, method)

    def stopping(*args: object, **kwargs: object) -> object:
        calls[0] += 1
        if calls[0] != n:
            return real(*args, **kwargs)
        if after:
            real(*args, **kwargs)
        raise _Kill

    monkeypatch.setattr(store, method, stopping)
    return calls


def kill_at_move(monkeypatch: pytest.MonkeyPatch, n: int, *, linked: bool) -> list[int]:
    """Make the n-th move (from 1) stop: before it, or between its link and unlink."""
    calls = [0]
    real = fileio.move_new

    def move_new(source_path: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] != n:
            real(source_path, target)
            return
        if linked:
            os.link(source_path, target, follow_symlinks=False)
        raise _Kill

    monkeypatch.setattr(apply, "move_new", move_new)
    return calls


def refuse_rows_of(
    monkeypatch: pytest.MonkeyPatch, store: Store, record_id: int
) -> list[set[int]]:
    """Make the store's check refuse the rows of one record."""
    checked: list[set[int]] = []
    real = store.check_rows

    def check_rows(
        run_id: int, records: list[KnownRecord], files: list[KnownFile]
    ) -> None:
        records, files = list(records), list(files)
        ids = {each.record_id for each in [*records, *files]}
        checked.append(ids)
        if record_id in ids:
            raise RowRefused(f"the store refuses record {record_id}: made up")
        real(run_id, records, files)

    monkeypatch.setattr(store, "check_rows", check_rows)
    return checked


# A plan of every kind of action.


class EveryKind:
    """Records whose plan has every kind of action, and the end it must reach.

    11, listed, its fields changed: a.pdf kept, b.pdf changed at the source
    (archived and fetched), c.pdf renamed c2.pdf, d.pdf no longer listed, e.pdf
    flagged deleted, f.pdf new, stray.txt unknown to the store. 12, a new
    record with g.pdf. 13, first missed. 14, missed a second time: j.pdf
    archived with it, k.pdf lost. 15, a new record of a type not configured.
    16, a file to fetch no longer listed. 17, two files that swap names. And
    a file directly in the mirror, and an empty folder.
    """

    def __init__(self) -> None:
        self.a = listed_file(A, "a.pdf")
        self.b = listed_file(B, "b.pdf")
        self.c = listed_file(C, "c.pdf")
        self.d = listed_file(D, "d.pdf")
        self.e = listed_file(E, "e.pdf")
        self.f = listed_file(F, "f.pdf")
        self.g = listed_file(G, "g.pdf")
        self.h = listed_file(H, "h.pdf")
        self.j = listed_file(J, "j.pdf")
        self.k = listed_file(K, "k.pdf")
        self.m = listed_file(M, "m.pdf")
        self.n = listed_file(N, "n.pdf")
        self.p = listed_file(P, "p.pdf")
        self.x = listed_file(X, "x.pdf")
        self.y = listed_file(Y, "y.pdf")
        self.now_11 = listed_record(
            11,
            self.a,
            dataclasses.replace(self.b, **CHANGED),
            dataclasses.replace(self.c, name="c2.pdf"),
            dataclasses.replace(self.e, is_deleted=True),
            self.f,
            Remarks="changed",
        )
        self.now_12 = listed_record(12, self.g)
        self.now_15 = listed_record(15, self.m, record_type="BH")
        self.now_16 = listed_record(16, self.n)
        self.now_17 = listed_record(
            17,
            dataclasses.replace(self.x, name="y.pdf"),
            dataclasses.replace(self.y, name="x.pdf"),
        )

    def prepare(self, source: Source) -> list[Action]:
        """Know the rows, fill the mirror, plan, and stage the files fetched."""
        source.know(listed_record(11))
        for entry in (self.a, self.b, self.c, self.d, self.e):
            source.hold(11, entry, data(entry.file_id))
        source.put("mirror/11/stray.txt", b"stray")
        source.know(listed_record(13))
        source.hold(13, self.h, data(H))
        source.know(listed_record(14), first_missed_run=source.earlier)
        source.hold(14, self.j, data(J))
        source.hold(14, self.k, data(K), in_mirror=False)
        source.know(listed_record(16))
        source.hold(16, self.n, data(N))
        put_files(source.store, [to_fetch(16, self.p)])
        source.know(listed_record(17))
        source.hold(17, self.x, data(X))
        source.hold(17, self.y, data(Y))
        source.put("mirror/loose.txt", b"loose")
        (source.layout.mirror / "18").mkdir()
        plan = source.plan(
            self.now_11,
            self.now_12,
            self.now_15,
            self.now_16,
            self.now_17,
            missed={13: False, 14: False},
        )
        source.stage(11, B, new(B))
        source.stage(11, F, new(F))
        source.stage(12, G, new(G))
        return plan

    def tree(self, source: Source) -> dict[str, bytes]:
        archive = f"archive/{source.run.name}"
        return {
            "mirror/11/a.pdf": data(A),
            "mirror/11/b.pdf": new(B),
            "mirror/11/c2.pdf": data(C),
            "mirror/11/f.pdf": new(F),
            "mirror/12/g.pdf": new(G),
            "mirror/13/h.pdf": data(H),
            "mirror/16/n.pdf": data(N),
            "mirror/17/x.pdf": data(Y),
            "mirror/17/y.pdf": data(X),
            f"{archive}/_loose/loose.txt": b"loose",
            f"{archive}/11/b.pdf": data(B),
            f"{archive}/11/d.pdf": data(D),
            f"{archive}/11/e.pdf": data(E),
            f"{archive}/11/stray.txt": b"stray",
            f"{archive}/14/j.pdf": data(J),
            f"{archive}/{apply.MANIFEST}": "".join(
                "\t".join(line) + "\n" for line in self.manifest(source)
            ).encode(),
        }

    def manifest(self, source: Source) -> list[list[str]]:
        archive = f"archive/{source.run.name}"
        return [
            list(apply.MANIFEST_HEADER),
            [
                f"{archive}/_loose/loose.txt",
                "mirror/loose.txt",
                c.UNKNOWN_TO_STORE,
                "",
                "5",
            ],
            [f"{archive}/11/b.pdf", "mirror/11/b.pdf", c.CHANGED_AT_SOURCE, B, "600"],
            [f"{archive}/11/d.pdf", "mirror/11/d.pdf", c.NO_LONGER_LISTED, D, "600"],
            [f"{archive}/11/e.pdf", "mirror/11/e.pdf", c.FLAGGED_DELETED, E, "600"],
            [
                f"{archive}/11/stray.txt",
                "mirror/11/stray.txt",
                c.UNKNOWN_TO_STORE,
                "",
                "5",
            ],
            [
                f"{archive}/14/j.pdf",
                "mirror/14/j.pdf",
                c.RECORD_NO_LONGER_LISTED,
                J,
                "600",
            ],
        ]

    def records(self, source: Source) -> dict[int, KnownRecord]:
        run, earlier = source.run.run_id, source.earlier

        def row(listed: ListedRecord, **changes: Any) -> KnownRecord:
            known = KnownRecord(
                listed.record_id,
                listed.type,
                dict(listed.fields),
                model.LISTED,
                None,
                utc_of_listed(str(listed.fields["CreatedOn"])),
                earlier,
                run,
            )
            return dataclasses.replace(known, **changes)

        return {
            11: row(self.now_11),
            12: row(self.now_12, first_seen_run=run),
            13: row(
                listed_record(13),
                first_missed_run=run,
                last_seen_run=earlier,
                created_at=None,
            ),
            14: row(
                listed_record(14),
                created_at=None,
                status=model.NOT_LISTED,
                first_missed_run=earlier,
                last_seen_run=earlier,
            ),
            15: row(self.now_15, first_seen_run=run),
            16: row(self.now_16),
            17: row(self.now_17),
        }

    def files(self, source: Source) -> dict[tuple[int, str], KnownFile]:
        run = source.run

        def archived(row: KnownFile, **changes: Any) -> KnownFile:
            place = archive_place(run, row.place or "")
            return dataclasses.replace(
                row, status=model.ARCHIVED, place=place, stored_name=None, **changes
            )

        def renamed(row: KnownFile, name: str) -> KnownFile:
            return dataclasses.replace(
                row,
                listed_name=name,
                stored_name=name,
                place=f"mirror/{row.record_id}/{name}",
            )

        return {
            (11, A): held(11, self.a, data(A)),
            (11, B): fetched_row(11, dataclasses.replace(self.b, **CHANGED), new(B)),
            (11, C): renamed(held(11, self.c, data(C)), "c2.pdf"),
            (11, D): archived(held(11, self.d, data(D)), listed=False),
            (11, E): archived(held(11, self.e, data(E)), is_deleted=True),
            (11, F): fetched_row(11, self.f, new(F)),
            (12, G): fetched_row(12, self.g, new(G)),
            (13, H): held(13, self.h, data(H)),
            (14, J): archived(held(14, self.j, data(J)), listed=False),
            (14, K): dataclasses.replace(
                held(14, self.k, data(K)),
                listed=False,
                status=model.NOT_HELD,
                **NO_COPY,
            ),
            (16, N): held(16, self.n, data(N)),
            (16, P): dataclasses.replace(
                to_fetch(16, self.p), listed=False, status=model.NOT_HELD
            ),
            (17, X): renamed(held(17, self.x, data(X)), "y.pdf"),
            (17, Y): renamed(held(17, self.y, data(Y)), "x.pdf"),
        }


def test_a_plan_of_every_kind_ends_with_its_folders_its_manifest_and_its_rows(
    source: Source,
) -> None:
    every = EveryKind()
    plan = every.prepare(source)
    assert {action.kind for action in plan} == set(model.ACTION_KINDS)
    assert {action.reason for action in plan} >= {
        c.NEW_RECORD,
        c.RECORD_FIELDS_CHANGED,
        c.RECORD_FIRST_MISSED,
        c.RECORD_NO_LONGER_LISTED,
        c.NEW_FILE,
        c.CHANGED_AT_SOURCE,
        c.RENAMED_AT_SOURCE,
        c.NO_LONGER_LISTED,
        c.FLAGGED_DELETED,
        c.HELD_FILE_LOST,
        c.UNKNOWN_TO_STORE,
    }
    fetches = {
        seq for seq, action in enumerate(plan, start=1) if action.kind == model.FETCH
    }
    moves = sum(action.kind != model.MARK for action in plan)

    assert source.look() == Look(frozenset(fetches), frozenset(), moves)
    applied = source.apply()

    assert applied == Applied(carried_out=len(plan), held_back=0, records_written=7)
    assert source.tree() == every.tree(source)
    assert source.manifest() == every.manifest(source)
    assert source.folders() == {
        "mirror",
        "mirror/11",
        "mirror/12",
        "mirror/13",
        "mirror/16",
        "mirror/17",
        "staging",
    }
    assert source.records() == every.records(source)
    assert source.files() == every.files(source)
    assert source.pending() == []
    assert source.notes() == {(11, B), (11, F), (12, G)}


def test_a_second_call_on_a_finished_apply_writes_nothing(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    EveryKind().prepare(source)
    source.apply()
    before = source.state()
    settled = count_calls(monkeypatch, source.store, "settle")
    checked = count_calls(monkeypatch, source.store, "check_rows")

    assert source.apply() == Applied(carried_out=0, held_back=0, records_written=0)

    assert settled == []
    assert checked == []
    assert source.state() == before


def test_the_look_moves_nothing_and_writes_nothing(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    EveryKind().prepare(source)
    before = source.state()
    settled = count_calls(monkeypatch, source.store, "settle")

    source.look()
    source.look()

    assert settled == []
    assert source.state() == before


def test_a_run_not_at_apply_is_not_applied(source: Source) -> None:
    EveryKind().prepare(source)
    before = source.state()

    with pytest.raises(ApplyStop, match=f"phase {model.APPLY}"):
        apply_run(source.store, source.run, source.layout, _later)

    assert source.state() == before


# A stop anywhere, and a second call.


def _uninterrupted(root: Path) -> tuple[object, ...]:
    other = Source(root)
    try:
        EveryKind().prepare(other)
        other.apply()
        return other.state()
    finally:
        other.store.close()


CALLS = {
    "before a move": 13,
    "between a move's link and unlink": 13,
    "before a settle": 8,
    "after a settle": 8,
    "before the runs seen": 1,
}
"""The calls of each kind an uninterrupted call of the plan of every kind makes:
13 moves (a ring's three among them), 8 settles (5 of the engine, 3 after)."""
STOPS: dict[str, Callable[[pytest.MonkeyPatch, Store, int], list[int]]] = {
    "before a move": lambda patch, _, n: kill_at_move(patch, n, linked=False),
    "between a move's link and unlink": lambda patch, _, n: kill_at_move(
        patch, n, linked=True
    ),
    "before a settle": lambda patch, store, n: kill_at_call(
        patch, store, "settle", n, after=False
    ),
    "after a settle": lambda patch, store, n: kill_at_call(
        patch, store, "settle", n, after=True
    ),
    "before the runs seen": lambda patch, store, n: kill_at_call(
        patch, store, "seen_by", n, after=False
    ),
}


@pytest.mark.parametrize("where", sorted(STOPS))
def test_a_stop_anywhere_then_a_second_call_ends_as_an_uninterrupted_call(
    tmp_path: Path, where: str
) -> None:
    expected = _uninterrupted(tmp_path / "whole")
    n = 0
    while True:
        n += 1
        stopped = Source(tmp_path / f"stopped {n}")
        try:
            EveryKind().prepare(stopped)
            with pytest.MonkeyPatch.context() as patch:
                calls = STOPS[where](patch, stopped.store, n)
                try:
                    stopped.apply()
                except _Kill:
                    pass
            if calls[0] < n:  # the n-th call never came: every stop was made
                break
            stopped.apply()
            assert stopped.state() == expected, (where, n)
        finally:
            stopped.store.close()
    assert n - 1 == CALLS[where]  # every one of its calls was stopped at


def test_rows_and_marks_of_a_record_come_together_after_a_kill_in_the_settle(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    every = EveryKind()
    every.prepare(source)
    marks_of_11 = [
        seq
        for seq, action in enumerate(source.store.actions(source.run.run_id), start=1)
        if action.record_id == 11
    ]
    rows_before = source.files()
    # Settles go by record: 0 (the file directly in the mirror), then 11.
    with pytest.MonkeyPatch.context() as patch:
        kill_at_call(patch, source.store, "settle", 2, after=False)
        with pytest.raises(_Kill):
            source.apply()

    assert set(marks_of_11) <= set(source.pending())
    assert {k: v for k, v in source.files().items() if k[0] == 11} == {
        k: v for k, v in rows_before.items() if k[0] == 11
    }
    # Its moves are made: the next call finds them made and settles them.
    assert (source.layout.mirror / "11" / "c2.pdf").read_bytes() == data(C)
    source.apply()
    assert source.files() == every.files(source)


# The held-back actions are given to the rows as not carried out.


def test_a_held_file_changed_at_the_source_whose_fetch_was_not_had_is_planned_again(
    source: Source,
) -> None:
    q, r, s = listed_file(Q, "q.pdf"), listed_file(R, "r.pdf"), listed_file(S, "s.pdf")
    source.know(listed_record(21))
    q_row = source.hold(21, q, data(Q))
    source.know(listed_record(22))
    s_row = source.hold(22, s, data(S))
    listing = (
        listed_record(21, dataclasses.replace(q, **CHANGED), r),
        listed_record(22, dataclasses.replace(s, **CHANGED)),
    )
    plan = source.plan(*listing)
    assert [(a.kind, a.record_id, a.file_id) for a in plan] == [
        (model.ARCHIVE, 21, Q),
        (model.FETCH, 21, Q),
        (model.FETCH, 21, R),
        (model.ARCHIVE, 22, S),
        (model.FETCH, 22, S),
    ]
    source.stage(21, R, new(R))  # the fetches of q.pdf and s.pdf were not had

    applied = source.apply()

    # Both records are written: the listing gives each a CreatedOn with an
    # offset, which the rows known without one lack.
    assert applied == Applied(carried_out=1, held_back=4, records_written=2)
    rows = source.files()
    # Its copy, its old size and its old time: the change is found again.
    assert rows[21, Q] == q_row
    assert rows[22, S] == s_row
    assert rows[21, R] == fetched_row(21, r, new(R))
    assert (source.layout.mirror / "21" / "q.pdf").read_bytes() == data(Q)
    assert (source.layout.mirror / "22" / "s.pdf").read_bytes() == data(S)
    again = c.compare(source.store, source.run.run_id, TYPES, source.layout.mirror)
    assert again == [action for action in plan if action.file_id != R]


def test_a_held_file_marked_to_fetch_after_the_plan_keeps_its_row_and_is_planned_again(
    source: Source,
) -> None:
    s, t = listed_file(S, "s.pdf"), listed_file(T, "t.pdf")
    source.know(listed_record(31))
    source.hold(31, s, data(S))
    plan = source.plan(listed_record(31, s, t))
    assert [(a.kind, a.file_id) for a in plan] == [(model.FETCH, T)]
    source.store.mark_to_fetch(31, S)  # as phase FETCH's check of a held file does
    marked = source.files()[31, S]
    source.stage(31, T, new(T))

    source.apply()

    assert source.files()[31, S] == marked
    assert (source.layout.mirror / "31" / "s.pdf").read_bytes() == data(S)
    assert source.files()[31, T] == fetched_row(31, t, new(T))
    again = c.compare(source.store, source.run.run_id, TYPES, source.layout.mirror)
    assert again == [
        Action(model.ARCHIVE, 31, S, "mirror/31/s.pdf", None, c.DIFFERS_FROM_SOURCE),
        Action(model.FETCH, 31, S, None, "mirror/31/s.pdf", c.DIFFERS_FROM_SOURCE),
    ]


def test_one_file_id_under_two_records_has_each_records_own_copy(
    source: Source,
) -> None:
    u = listed_file(U, "u.pdf")
    source.plan(listed_record(41, u), listed_record(42, u))
    source.stage(41, U, new("41"))
    source.stage(42, U, new("42"))

    source.apply()

    rows = source.files()
    assert rows[41, U] == fetched_row(41, u, new("41"))
    assert rows[42, U] == fetched_row(42, u, new("42"))
    assert (source.layout.mirror / "41" / "u.pdf").read_bytes() == new("41")
    assert (source.layout.mirror / "42" / "u.pdf").read_bytes() == new("42")


def test_a_fetch_not_had_keeps_its_old_copy_and_its_row_and_the_others_go_through(
    source: Source,
) -> None:
    v, w = listed_file(V, "v.pdf"), listed_file(W, "w.pdf")
    source.know(listed_record(51))
    v_row = source.hold(51, v, data(V))
    source.plan(listed_record(51, dataclasses.replace(v, **CHANGED), w))
    source.stage(51, W, new(W))

    applied = source.apply()

    assert applied.held_back == 2
    assert source.files()[51, V] == v_row
    assert (source.layout.mirror / "51" / "v.pdf").read_bytes() == data(V)
    assert source.files()[51, W] == fetched_row(51, w, new(W))
    assert source.pending() == [
        source.seq(model.ARCHIVE, 51, V),
        source.seq(model.FETCH, 51, V),
    ]


# A note must be backed by a file.


def _changed_and_staged(
    source: Source, record_id: int, *, old: bytes, got: bytes
) -> tuple[ListedFile, KnownFile]:
    """A held file changed at the source, its new copy staged and noted."""
    z = listed_file(Z, "z.pdf")
    source.know(listed_record(record_id))
    row = source.hold(record_id, z, old)
    changed = dataclasses.replace(z, **CHANGED)
    source.plan(listed_record(record_id, changed))
    source.stage(record_id, Z, got)
    return changed, row


def _ends_and_holds(source: Source) -> tuple[object, ...]:
    """Apply; a second call changes nothing. Give the state the first left."""
    source.apply()
    first = source.state()
    source.apply()
    assert source.state() == first
    return first


def test_a_note_whose_staged_copy_was_cleared_is_forgotten_and_nothing_moves(
    source: Source,
) -> None:
    _, row = _changed_and_staged(source, 61, old=data(Z), got=new(Z))
    shutil.rmtree(source.layout.staging / "61")

    _ends_and_holds(source)

    assert source.notes() == set()
    ((record_id, an_id, words),) = source.events(EVENT_FETCH_LOST)
    assert (record_id, an_id) == (61, Z)
    assert "no staged copy" in words
    assert source.files()[61, Z] == row
    assert (source.layout.mirror / "61" / "z.pdf").read_bytes() == data(Z)
    assert source.pending() == [
        source.seq(model.ARCHIVE, 61, Z),
        source.seq(model.FETCH, 61, Z),
    ]


def test_a_staged_copy_of_the_noted_length_and_other_bytes_is_forgotten_not_moved(
    source: Source,
) -> None:
    w = listed_file(W, "w.pdf")
    source.know(listed_record(62))
    source.plan(listed_record(62, w))
    source.stage(62, W, data("other", 500), noted=new(W))

    _ends_and_holds(source)

    assert source.notes() == set()
    ((record_id, an_id, words),) = source.events(EVENT_FETCH_LOST)
    assert (record_id, an_id) == (62, W)
    assert sha(new(W)) in words
    assert sha(data("other", 500)) in words
    assert not (source.layout.mirror / "62").exists()
    assert source.files()[62, W] == to_fetch(62, w)
    # The next run fetches it.
    again = c.compare(source.store, source.run.run_id, TYPES, source.layout.mirror)
    assert again == [
        Action(model.FETCH, 62, W, None, "mirror/62/w.pdf", c.STILL_TO_FETCH)
    ]


def test_an_archive_made_then_a_stop_then_staging_cleared_leaves_the_file_to_fetch(
    source: Source,
) -> None:
    changed, row = _changed_and_staged(source, 63, old=data(Z), got=new(Z))
    with pytest.MonkeyPatch.context() as patch:
        kill_at_move(patch, 2, linked=False)  # the archive is made, the fetch not
        with pytest.raises(_Kill):
            source.apply()
    shutil.rmtree(source.layout.staging / "63")

    _ends_and_holds(source)

    archived_at = f"archive/{source.run.name}/63/z.pdf"
    assert source.manifest()[1:] == [
        [archived_at, "mirror/63/z.pdf", c.CHANGED_AT_SOURCE, Z, "600"]
    ]
    assert (source.layout.root / archived_at).read_bytes() == data(Z)
    assert source.files()[63, Z] == dataclasses.replace(
        row,
        listed_size=changed.size,
        last_modified_on=changed.last_modified_on,
        status=model.TO_FETCH,
        **NO_COPY,
    )
    assert source.pending() == [source.seq(model.FETCH, 63, Z)]
    assert [(r, f) for r, f, _ in source.events(EVENT_FETCH_LOST)] == [(63, Z)]


def test_a_file_moved_in_before_a_stop_is_not_forgotten_and_is_settled_held(
    source: Source,
) -> None:
    changed, _ = _changed_and_staged(source, 64, old=data(Z), got=new(Z))
    with pytest.MonkeyPatch.context() as patch:
        kill_at_call(patch, source.store, "settle", 1, after=False)
        with pytest.raises(_Kill):
            source.apply()
    assert not (source.layout.staging / "64").exists()  # the file is moved in

    _ends_and_holds(source)

    assert source.notes() == {(64, Z)}
    assert source.events(EVENT_FETCH_LOST) == []
    assert source.files()[64, Z] == fetched_row(64, changed, new(Z))
    assert source.pending() == []


def test_staging_cleared_and_an_old_copy_of_the_noted_length_at_the_target_is_forgotten(
    source: Source,
) -> None:
    old = data("old", 500)  # of the length noted for the new copy
    _, row = _changed_and_staged(source, 65, old=old, got=new(Z))
    shutil.rmtree(source.layout.staging / "65")

    _ends_and_holds(source)

    assert source.notes() == set()
    assert [(r, f) for r, f, _ in source.events(EVENT_FETCH_LOST)] == [(65, Z)]
    assert source.files()[65, Z] == row
    assert (source.layout.mirror / "65" / "z.pdf").read_bytes() == old
    assert len(source.pending()) == 2


def test_staging_cleared_and_an_old_copy_of_the_same_bytes_at_the_target_is_forgotten(
    source: Source,
) -> None:
    # The source changed the file's time and not its bytes: the old copy has
    # the noted bytes, but the archive that would take it away is not made.
    _, row = _changed_and_staged(source, 66, old=new(Z), got=new(Z))
    shutil.rmtree(source.layout.staging / "66")

    _ends_and_holds(source)

    assert source.notes() == set()
    ((_, _, words),) = source.events(EVENT_FETCH_LOST)
    assert f"action {source.seq(model.ARCHIVE, 66, Z)}" in words
    assert source.files()[66, Z] == row
    assert len(source.pending()) == 2


def test_an_old_copy_of_the_same_bytes_whose_archive_was_cut_does_not_back_a_note(
    source: Source,
) -> None:
    # A stop between the archive's link and its unlink: the old copy has two
    # names, the mirror's and the archive's, and the fetch was never moved in.
    changed, row = _changed_and_staged(source, 68, old=new(Z), got=new(Z))
    archived_at = archive_place(source.run, "mirror/68/z.pdf")
    (source.layout.root / archived_at).parent.mkdir(parents=True)
    os.link(source.layout.mirror / "68" / "z.pdf", source.layout.root / archived_at)
    shutil.rmtree(source.layout.staging / "68")

    _ends_and_holds(source)

    assert source.notes() == set()
    assert [(r, f) for r, f, _ in source.events(EVENT_FETCH_LOST)] == [(68, Z)]
    # The archive is finished, and the file is to fetch: no copy has two names.
    assert not (source.layout.mirror / "68").exists()
    assert (source.layout.root / archived_at).stat().st_nlink == 1
    assert source.files()[68, Z] == dataclasses.replace(
        row,
        listed_size=changed.size,
        last_modified_on=changed.last_modified_on,
        status=model.TO_FETCH,
        **NO_COPY,
    )
    assert source.pending() == [source.seq(model.FETCH, 68, Z)]


def test_a_note_lost_is_noted_once_though_a_stop_falls_before_it_is_forgotten(
    source: Source,
) -> None:
    _changed_and_staged(source, 67, old=data(Z), got=new(Z))
    shutil.rmtree(source.layout.staging / "67")
    with pytest.MonkeyPatch.context() as patch:
        kill_at_call(patch, source.store, "forget_fetched", 1, after=False)
        with pytest.raises(_Kill):
            source.apply()
    assert source.notes() == {(67, Z)}

    _ends_and_holds(source)

    assert source.notes() == set()
    assert len(source.events(EVENT_FETCH_LOST)) == 1


# What is refused before anything moves.


def _two_new_files(source: Source) -> None:
    t, u = listed_file(T, "t.pdf"), listed_file(U, "u.pdf")
    source.plan(listed_record(71, t), listed_record(72, u))
    source.stage(71, T, new(T))
    source.stage(72, U, new(U))


def test_a_record_whose_rows_the_store_refuses_is_held_back_with_one_event(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_new_files(source)
    checked = refuse_rows_of(monkeypatch, source.store, 71)

    seen = source.look()
    applied = source.apply()

    assert seen.leave == frozenset({71}) == source.look().leave
    assert ({71} in checked) and checked.count({71}) == 1
    assert source.events(EVENT_RECORD_LEFT) == [
        (71, None, "the store refuses record 71: made up")
    ]
    assert 71 not in source.records()
    assert not (source.layout.mirror / "71").exists()
    assert (source.layout.staging / "71" / "t.pdf").read_bytes() == new(T)
    assert source.files()[72, U] == fetched_row(72, listed_file(U, "u.pdf"), new(U))
    assert source.pending() == [
        seq
        for seq, action in enumerate(source.store.actions(source.run.run_id), start=1)
        if action.record_id == 71
    ]
    assert applied.held_back == 2


def test_a_record_refused_whose_moves_have_begun_stops_the_call_with_its_words(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    _changed_and_staged(source, 73, old=data(Z), got=new(Z))
    with pytest.MonkeyPatch.context() as patch:
        kill_at_move(patch, 2, linked=False)  # its archive is made, its fetch not
        with pytest.raises(_Kill):
            source.apply()
    refuse_rows_of(monkeypatch, source.store, 73)
    before = source.state()

    with pytest.raises(ApplyStop) as stopped:
        source.apply()

    words = str(stopped.value)
    assert "\n" not in words
    assert "record 73" in words
    assert "the store refuses record 73: made up" in words
    assert "a person must fix its folder" in words
    assert stopped.value.record_id == 73
    assert source.state() == before


def _held_changed_and_a_new_file(source: Source) -> None:
    """Record 81: a held file changed at the source; 82: a new file."""
    v, u = listed_file(V, "v.pdf"), listed_file(U, "u.pdf")
    source.know(listed_record(81))
    source.hold(81, v, data(V))
    source.plan(
        listed_record(81, dataclasses.replace(v, **CHANGED)), listed_record(82, u)
    )
    source.stage(81, V, new(V))
    source.stage(82, U, new(U))


def test_a_move_the_engine_refuses_before_apply_holds_its_record_back(
    source: Source,
) -> None:
    _held_changed_and_a_new_file(source)
    (source.layout.mirror / "81" / "v.pdf").unlink()  # taken away by hand

    seen = source.look()
    applied = source.apply()

    assert seen.leave == frozenset({81})
    ((record_id, _, words),) = source.events(EVENT_RECORD_LEFT)
    assert record_id == 81
    assert "mirror/81/v.pdf" in words
    assert applied.held_back == 2
    assert source.files()[82, U] == fetched_row(82, listed_file(U, "u.pdf"), new(U))
    assert (source.layout.staging / "81" / "v.pdf").read_bytes() == new(V)
    assert len(source.events(EVENT_RECORD_LEFT)) == 1


def test_a_move_the_engine_refuses_at_apply_stops_the_call(source: Source) -> None:
    _held_changed_and_a_new_file(source)
    source.look()
    (source.layout.mirror / "81" / "v.pdf").unlink()  # taken away at APPLY
    source.at_apply()
    before = source.state()

    with pytest.raises(ApplyStop) as stopped:
        source.apply()

    assert stopped.value.record_id == 81
    assert "a person must fix" in str(stopped.value)
    assert source.state() == before


def test_a_stop_of_no_record_before_apply_goes_up_as_it_is(source: Source) -> None:
    _two_new_files(source)
    manifest = source.layout.archive_dir(source.run.name) / apply.MANIFEST
    manifest.parent.mkdir(parents=True)
    manifest.write_text("not a manifest\n")

    with pytest.raises(ApplyStop, match="damaged") as stopped:
        source.look()

    assert stopped.value.record_id is None
    assert "a person must fix" not in str(stopped.value)
    assert source.events(EVENT_RECORD_LEFT) == []
    source.at_apply()
    with pytest.raises(ApplyStop, match="a person must fix"):
        source.apply()


# The folders every move needs, looked at before APPLY (found by a review).

needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes whatever the permissions say"
)


def _on_another_device(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make os.stat give a folder the device of another filesystem, as a mount."""
    real = os.stat

    def stat(name: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        got = real(name, *args, **kwargs)
        if Path(name) != path:
            return got
        fields = list(got[:10])
        fields[2] = got.st_dev + 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "stat", stat)


@pytest.mark.parametrize("name", ["staging", "archive", "mirror"])
def test_a_folder_on_another_filesystem_is_refused_at_the_look_before_apply(
    source: Source, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _two_new_files(source)
    before = source.state()
    device = os.stat(source.layout.root).st_dev
    _on_another_device(monkeypatch, source.layout.root / name)

    with pytest.raises(ApplyStop, match="not on one filesystem") as stopped:
        source.look()

    monkeypatch.undo()
    assert stopped.value.record_id is None
    words = str(stopped.value)
    assert f"{name} on device {device + 1}" in words
    assert "record" not in words
    assert "Nothing was moved" in words
    assert (
        "the run is left at phase fetch: fix the folders and give gex sync run"
        " again, or end the run with gex sync run --abandon"
    ) in words
    assert source.state() == before
    assert source.store.current_phase(source.run) == model.FETCH


@needs_permissions
@pytest.mark.parametrize("name", ["staging", "archive", "mirror"])
def test_a_folder_the_caller_cannot_write_in_is_refused_at_the_look_before_apply(
    source: Source, name: str
) -> None:
    _two_new_files(source)
    before = source.state()
    path = source.layout.root / name
    path.chmod(0o550)
    try:
        with pytest.raises(ApplyStop) as stopped:
            source.look()
    finally:
        path.chmod(0o750)

    assert stopped.value.record_id is None
    assert f"{name} cannot be written in by the caller" in str(stopped.value)
    assert source.state() == before


@needs_permissions
def test_the_runs_folder_in_the_archive_is_looked_at_if_it_is_there(
    source: Source,
) -> None:
    _two_new_files(source)
    own = source.layout.archive_dir(source.run.name)
    own.mkdir()
    own.chmod(0o550)
    try:
        with pytest.raises(ApplyStop) as stopped:
            source.look()
    finally:
        own.chmod(0o750)

    words = str(stopped.value)
    assert f"archive/{source.run.name} cannot be written in by the caller" in words
    own.rmdir()
    fetches = {source.seq(model.FETCH, 71, T), source.seq(model.FETCH, 72, U)}
    assert source.look() == Look(frozenset(fetches), frozenset(), 2)


def test_folders_of_one_filesystem_the_caller_can_write_in_pass_the_look(
    source: Source,
) -> None:
    _two_new_files(source)
    assert not source.layout.archive_dir(source.run.name).exists()
    fetches = {source.seq(model.FETCH, 71, T), source.seq(model.FETCH, 72, U)}
    assert source.look() == Look(frozenset(fetches), frozenset(), 2)


def test_a_record_held_back_earlier_whose_moves_have_begun_since_stops_the_call(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    _held_changed_and_a_new_file(source)
    refuse_rows_of(monkeypatch, source.store, 81)
    assert source.look().leave == frozenset({81})
    archived = source.layout.root / archive_place(source.run, "mirror/81/v.pdf")
    archived.parent.mkdir(parents=True)
    os.rename(source.layout.mirror / "81" / "v.pdf", archived)  # as a move made

    with pytest.raises(ApplyStop, match="record 81") as stopped:
        source.apply()

    assert "a person must fix its folder" in str(stopped.value)
    assert "the store refuses record 81" in str(stopped.value)


# What the settle of a record checks.


def test_an_archived_copy_not_of_the_stores_hash_is_noted_and_kept(
    source: Source,
) -> None:
    v = listed_file(V, "v.pdf")
    source.know(listed_record(91))
    row = source.hold(91, v, data(V))
    (source.layout.mirror / "91" / "v.pdf").write_bytes(b"changed by hand")
    source.plan(listed_record(91))

    _ends_and_holds(source)

    words = (
        f"the copy archived has SHA-256 {sha(b'changed by hand')}, where the"
        f" store had {sha(data(V))} for it; the copy is kept in the archive"
    )
    assert source.events(EVENT_ARCHIVED_DIFFERS) == [(91, V, words)]
    archived_at = archive_place(source.run, "mirror/91/v.pdf")
    assert (source.layout.root / archived_at).read_bytes() == b"changed by hand"
    assert source.files()[91, V] == dataclasses.replace(
        row, status=model.ARCHIVED, place=archived_at, stored_name=None, listed=False
    )


def test_a_fetched_file_not_of_its_noted_length_at_its_place_stops_the_settle(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    u = listed_file(U, "u.pdf")
    source.plan(listed_record(92, u))
    source.stage(92, U, new(U))
    real = fileio.move_new

    def move_new(source_path: Path, target: Path) -> None:
        real(source_path, target)
        target.write_bytes(b"cut short")  # as a disk might leave it

    monkeypatch.setattr(apply, "move_new", move_new)

    with pytest.raises(ApplyStop, match="record 92") as stopped:
        source.apply()

    assert stopped.value.record_id == 92
    assert source.pending() == sorted(
        [source.seq(model.MARK, 92, None), source.seq(model.FETCH, 92, U)]
    )
    assert 92 not in source.records()
    monkeypatch.undo()
    source.apply()  # the next call forgets the note
    assert source.notes() == set()
    assert [(r, f) for r, f, _ in source.events(EVENT_FETCH_LOST)] == [(92, U)]


# The records without a move.


def test_records_without_a_move_are_written_where_their_rows_change(
    source: Source,
) -> None:
    every = EveryKind()
    every.prepare(source)

    source.apply()

    rows, records = source.files(), source.records()
    expected_rows, expected_records = every.files(source), every.records(source)
    # A file to fetch no longer listed is not held.
    assert rows[16, P] == expected_rows[16, P]
    # A new record of a type not configured is written, without its files.
    assert records[15] == expected_records[15]
    assert not [key for key in rows if key[0] == 15]
    # A held file lost is not held.
    assert rows[14, K] == expected_rows[14, K]
    # A record first missed is marked, its files as they were.
    assert records[13] == expected_records[13]


def test_a_record_that_answers_though_not_listed_is_kept_as_it_was(
    source: Source,
) -> None:
    s, t = listed_file(S, "s.pdf"), listed_file(T, "t.pdf")
    source.know(listed_record(93))
    row = source.hold(93, s, data(S))
    plan = source.plan(listed_record(94, t), missed={93: True})
    assert [action.record_id for action in plan] == [94, 94]
    source.stage(94, T, new(T))
    record_before = source.records()[93]

    _ends_and_holds(source)

    assert source.records()[93] == record_before
    assert source.files()[93, S] == row
    assert (source.layout.mirror / "93" / "s.pdf").read_bytes() == data(S)
    assert source.files()[94, T] == fetched_row(94, t, new(T))


def test_a_listed_record_is_not_said_to_have_answered_whatever_the_misses_hold(
    source: Source,
) -> None:
    t = listed_file(T, "t.pdf")
    source.store.note_miss(source.run.run_id, 95, True)
    source.plan(listed_record(95, t))
    source.stage(95, T, new(T))

    source.apply()

    assert source.files()[95, T] == fetched_row(95, t, new(T))
    assert source.pending() == []


def test_a_file_directly_in_the_mirror_is_archived_and_settled_without_a_row(
    source: Source,
) -> None:
    source.put("mirror/loose.txt", b"loose")
    source.put("mirror/abc/x.txt", b"x")
    plan = source.plan()

    applied = source.apply()

    assert [action.record_id for action in plan] == [folder.NO_RECORD] * 2
    assert applied == Applied(carried_out=2, held_back=0, records_written=0)
    assert source.records() == {}
    assert source.files() == {}
    assert source.tree() == {
        f"archive/{source.run.name}/_loose/loose.txt": b"loose",
        f"archive/{source.run.name}/abc/x.txt": b"x",
        f"archive/{source.run.name}/{apply.MANIFEST}": (
            source.layout.archive_dir(source.run.name) / apply.MANIFEST
        ).read_bytes(),
    }
    assert source.folders() == {"mirror", "staging"}


def test_every_empty_folder_directly_in_the_mirror_is_removed(source: Source) -> None:
    (source.layout.mirror / "5").mkdir()
    (source.layout.mirror / "abc").mkdir()
    a = listed_file(A, "a.pdf")
    source.know(listed_record(6))
    source.hold(6, a, data(A))
    source.plan(listed_record(6, a))

    source.apply()

    assert source.folders() == {"mirror", "mirror/6", "staging"}


def test_an_empty_folder_that_cannot_be_removed_is_passed_over(
    source: Source, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    a = listed_file(A, "a.pdf")
    source.know(listed_record(6))
    source.hold(6, a, data(A))
    (source.layout.mirror / "5").mkdir()
    source.plan(listed_record(6, a), listed_record(7, record_type="BH"))
    busy = source.layout.mirror / "5"
    real = os.rmdir

    def rmdir(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        if Path(path) == busy:
            raise OSError(16, "made up: busy", str(path))
        real(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", rmdir)

    source.apply()

    assert busy.is_dir()
    assert "mirror/5" in caplog.text
    assert source.records()[7].status == model.LISTED  # the rest is settled
    assert source.records()[6].last_seen_run == source.run.run_id  # seen_by made
    assert source.pending() == []


def test_a_link_directly_in_the_mirror_is_not_followed_when_folders_are_removed(
    source: Source, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source.plan()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (source.layout.mirror / "link").symlink_to(elsewhere)  # put there after the plan

    source.apply()

    assert (source.layout.mirror / "link").is_symlink()
    assert elsewhere.is_dir()
    assert "WARNING" not in caplog.text


# A fetched file told from an old copy through the whole chain of moves.


def _chain(source: Source, *, renames_only: bool = False) -> list[Action]:
    """Record 5: cp.pdf renamed cq.pdf; the old cq.pdf no longer listed (or
    renamed cz.pdf); a new id fetched into cp.pdf, its bytes the old cp.pdf's
    (one document uploaded under a second id). Staged and noted."""
    p, q, n = (
        listed_file(P, "cp.pdf"),
        listed_file(Q, "cq.pdf"),
        listed_file(N, "cp.pdf"),
    )
    source.know(listed_record(5))
    source.hold(5, p, new(N))
    source.hold(5, q, data(Q))
    entries = [dataclasses.replace(p, name="cq.pdf"), n]
    if renames_only:
        entries.append(dataclasses.replace(q, name="cz.pdf"))
    plan = source.plan(listed_record(5, *entries))
    source.stage(5, N, new(N))
    return plan


def _chain_went_through(source: Source, *, renames_only: bool = False) -> None:
    """The note forgotten, the archive (or the rename) of cq.pdf and the rename
    of cp.pdf made, the fetch pending, no file under two names."""
    assert source.notes() == set()
    assert [(r, f) for r, f, _ in source.events(EVENT_FETCH_LOST)] == [(5, N)]
    assert source.pending() == [source.seq(model.FETCH, 5, N)]
    old_q = (
        "mirror/5/cz.pdf"
        if renames_only
        else archive_place(source.run, "mirror/5/cq.pdf")
    )
    assert {
        k: v for k, v in source.tree().items() if not k.endswith(apply.MANIFEST)
    } == {
        "mirror/5/cq.pdf": new(N),
        old_q: data(Q),
    }
    for place in ("mirror/5/cq.pdf", old_q):
        assert (source.layout.root / place).stat().st_nlink == 1
    rows = source.files()
    assert (rows[5, P].status, rows[5, P].place, rows[5, P].sha256) == (
        model.HELD,
        "mirror/5/cq.pdf",
        sha(new(N)),
    )
    assert (rows[5, Q].status, rows[5, Q].place) == (
        (model.HELD, old_q) if renames_only else (model.ARCHIVED, old_q)
    )
    assert rows[5, N] == to_fetch(5, listed_file(N, "cp.pdf"))


def test_the_chain_plan_is_an_archive_a_rename_and_a_fetch(source: Source) -> None:
    plan = _chain(source)
    assert [(a.kind, a.source, a.target) for a in plan] == [
        (model.ARCHIVE, "mirror/5/cq.pdf", None),
        (model.RENAME, "mirror/5/cp.pdf", "mirror/5/cq.pdf"),
        (model.FETCH, None, "mirror/5/cp.pdf"),
    ]


def test_an_old_copy_in_a_chain_whose_archive_was_cut_does_not_back_a_note(
    source: Source,
) -> None:
    _chain(source)
    with pytest.MonkeyPatch.context() as patch:
        kill_at_move(patch, 1, linked=True)  # the archive of cq.pdf cut
        with pytest.raises(_Kill):
            source.apply()
    shutil.rmtree(source.layout.staging / "5")

    _ends_and_holds(source)

    _chain_went_through(source)


def test_an_old_copy_in_a_chain_not_moved_at_apply_does_not_back_a_note(
    source: Source,
) -> None:
    _chain(source)
    assert source.look().leave == frozenset()
    source.at_apply()
    shutil.rmtree(source.layout.staging / "5")

    _ends_and_holds(source)

    _chain_went_through(source)


def test_an_old_copy_in_a_chain_before_apply_does_not_back_a_note(
    source: Source,
) -> None:
    _chain(source)
    shutil.rmtree(source.layout.staging / "5")

    assert source.look().leave == frozenset()
    _ends_and_holds(source)

    _chain_went_through(source)
    assert source.events(EVENT_RECORD_LEFT) == []


def test_an_old_copy_in_a_chain_of_renames_does_not_back_a_note(source: Source) -> None:
    plan = _chain(source, renames_only=True)
    assert [(a.kind, a.source, a.target) for a in plan] == [
        (model.RENAME, "mirror/5/cp.pdf", "mirror/5/cq.pdf"),
        (model.RENAME, "mirror/5/cq.pdf", "mirror/5/cz.pdf"),
        (model.FETCH, None, "mirror/5/cp.pdf"),
    ]
    source.look()
    source.at_apply()
    shutil.rmtree(source.layout.staging / "5")

    _ends_and_holds(source)

    _chain_went_through(source, renames_only=True)


def test_a_file_moved_in_at_the_end_of_a_chain_made_stays_backed(
    source: Source,
) -> None:
    _chain(source)
    with pytest.MonkeyPatch.context() as patch:
        kill_at_call(patch, source.store, "settle", 1, after=False)
        with pytest.raises(_Kill):
            source.apply()
    assert not (source.layout.staging / "5").exists()  # every move made

    _ends_and_holds(source)

    assert source.events(EVENT_FETCH_LOST) == []
    assert source.pending() == []
    rows = source.files()
    assert rows[5, N] == fetched_row(5, listed_file(N, "cp.pdf"), new(N))
    assert (rows[5, P].place, rows[5, Q].status) == ("mirror/5/cq.pdf", model.ARCHIVED)


# The checks of the settle, and what a stop says.


def _cut_short_after(monkeypatch: pytest.MonkeyPatch, n: int, cut: bytes) -> None:
    """Make the n-th move leave other bytes at its target, as a disk might."""
    calls, real = [0], fileio.move_new

    def move_new(source_path: Path, target: Path) -> None:
        real(source_path, target)
        calls[0] += 1
        if calls[0] == n:
            target.write_bytes(cut)

    monkeypatch.setattr(apply, "move_new", move_new)


def test_a_fetched_file_cut_short_after_its_move_says_what_a_person_must_do(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    _changed_and_staged(source, 6, old=data(Z), got=new(Z))
    _cut_short_after(monkeypatch, 2, b"cut short")  # the archive, then the fetch

    with pytest.raises(ApplyStop) as stopped:
        source.apply()

    words = str(stopped.value)
    assert "mirror/6/z.pdf" in words
    assert "9 bytes" in words and "500 bytes" in words
    assert "must be taken out of the mirror by hand" in words
    assert "the next run fetches the file again" in words
    monkeypatch.undo()
    (source.layout.mirror / "6" / "z.pdf").unlink()  # as the words say
    source.apply()
    assert source.manifest()[1][1:3] == ["mirror/6/z.pdf", c.CHANGED_AT_SOURCE]
    assert source.pending() == [source.seq(model.FETCH, 6, Z)]


def test_a_fetched_file_replaced_by_a_link_at_its_place_stops_the_settle(
    source: Source, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    u = listed_file(U, "u.pdf")
    source.plan(listed_record(92, u))
    source.stage(92, U, new(U))
    elsewhere = tmp_path / "elsewhere.pdf"
    elsewhere.write_bytes(new(U))  # of the noted length
    real = fileio.move_new

    def move_new(source_path: Path, target: Path) -> None:
        real(source_path, target)
        target.unlink()
        target.symlink_to(elsewhere)

    monkeypatch.setattr(apply, "move_new", move_new)
    with pytest.raises(ApplyStop, match="record 92"):
        source.apply()


def test_a_move_that_fails_settles_the_rows_of_what_was_carried_out_then(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed, row = _changed_and_staged(source, 6, old=data(Z), got=new(Z))
    calls, real = [0], fileio.move_new

    def move_new(source_path: Path, target: Path) -> None:
        calls[0] += 1
        if calls[0] == 2:  # the fetch, after the archive
            raise OSError(28, "made up: no space left")
        real(source_path, target)

    monkeypatch.setattr(apply, "move_new", move_new)
    with pytest.raises(ApplyStop, match="cannot move"):
        source.apply()

    listed = {"listed_size": changed.size, "last_modified_on": changed.last_modified_on}
    to_be_fetched = dataclasses.replace(row, **listed, status=model.TO_FETCH, **NO_COPY)
    assert source.files()[6, Z] == to_be_fetched
    assert source.pending() == [source.seq(model.FETCH, 6, Z)]
    monkeypatch.undo()
    source.apply()
    assert source.files()[6, Z] == fetched_row(6, changed, new(Z))


def test_a_record_refused_whose_only_move_made_is_a_fetch_stops_with_its_words(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    u = listed_file(U, "u.pdf")
    source.plan(listed_record(74, u))
    source.stage(74, U, new(U))
    with pytest.MonkeyPatch.context() as patch:
        kill_at_call(patch, source.store, "settle", 1, after=False)
        with pytest.raises(_Kill):
            source.apply()  # the file moved in, nothing marked
    refuse_rows_of(monkeypatch, source.store, 74)
    before = source.state()

    with pytest.raises(ApplyStop) as stopped:
        source.apply()

    assert "the store refuses record 74: made up" in str(stopped.value)
    assert "a person must fix its folder" in str(stopped.value)
    assert source.state() == before


def test_an_archived_copy_that_is_not_a_regular_file_is_noted(
    source: Source, tmp_path: Path
) -> None:
    v = listed_file(V, "v.pdf")
    source.know(listed_record(91))
    source.hold(91, v, data(V))
    source.plan(listed_record(91))
    copy = source.layout.mirror / "91" / "v.pdf"
    copy.unlink()
    copy.symlink_to(tmp_path / "anywhere")  # by hand, after the plan

    source.apply()

    ((_, an_id, words),) = source.events(EVENT_ARCHIVED_DIFFERS)
    assert an_id == V
    assert "is not a regular file" in words
