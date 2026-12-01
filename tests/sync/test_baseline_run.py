"""``gex sync baseline``, the dry run: from the made-up API and a folder in a test's folder."""

import dataclasses
import json
import logging
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.config import ConfigError, RunConfig
from geotech_extract.credentials import MissingSecretError
from geotech_extract.locks import LockHeldError, hold
from geotech_extract.sync import adopt, model
from geotech_extract.sync import baseline as b
from geotech_extract.sync import plan as sync_plan
from geotech_extract.sync import run as sync_run
from geotech_extract.sync.catalog import write_catalog
from geotech_extract.sync.errors import SyncStop
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action
from geotech_extract.sync.store import Store
from geotech_extract.sync.times import utc_text
from geotech_extract.sync.transport import Response
from geotech_extract.workspace import Workspace
from tests.sync import prepared
from tests.sync.fake_api import (
    KEY,
    START,
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    record,
)

TYPES = ("CPT",)
DAY = 24 * 3600
A, B, C, D, E, F, G, H = (file_id(0xA0 + n) for n in range(8))
OLD = 1_600_000_000_000_000_000
"""A modification time, in nanoseconds since the epoch."""
NEW = 1_700_000_000_000_000_000
"""A later one."""


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NZGD_API_KEY", KEY)


@dataclass
class Site:
    """A workspace whose source's root is in a test's folder, a held folder,
    the two optional inputs, and a made-up API."""

    workspace: Workspace
    config: RunConfig
    layout: SourceLayout
    fake: FakeNzgd
    time: FakeTime
    held: Path
    other_names: Path | None = None
    earlier: Path | None = None

    def baseline(self, *, apply: bool = False, mirror: Path | None = None) -> None:
        adopt.baseline(
            self.workspace,
            self.config,
            mirror=self.held if mirror is None else mirror,
            other_names=self.other_names,
            earlier_catalog=self.earlier,
            apply=apply,
            transport=self.fake,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def abandon(self) -> None:
        adopt.abandon(self.workspace, self.config, clock=self.time.clock)

    def run(self) -> None:
        sync_run.run(
            self.workspace,
            self.config,
            plan_only=True,
            allow_large_plan=False,
            transport=self.fake,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    def runs(self) -> list[tuple[int, str, str, str, str | None]]:
        with Store(self.layout.store) as store:
            return store.connection_for_tests.execute(
                "SELECT run_id, kind, phase, note, ended_at FROM run ORDER BY run_id"
            ).fetchall()

    def events(self, run_id: int = 1) -> list[tuple[str, str]]:
        with Store(self.layout.store) as store:
            return [(kind, words) for _, kind, _, _, words in store.events(run_id)]

    def kinds_of_events(self, run_id: int = 1) -> list[str]:
        return [kind for kind, _ in self.events(run_id)]

    def run_dir(self, run_id: int = 1) -> Path:
        with Store(self.layout.store) as store:
            (started_at,) = store.connection_for_tests.execute(
                "SELECT started_at FROM run WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self.layout.run_dir(model.run_name(started_at, run_id))

    def report(self, run_id: int = 1) -> str:
        return (self.run_dir(run_id) / "report.txt").read_text(encoding="utf-8")

    def plan(self, run_id: int = 1) -> list[Action]:
        return sync_plan.read_plan(self.run_dir(run_id) / "plan.tsv")


def _site(
    tmp_path: Path,
    rows: list[dict[str, Any]],
    *,
    source: str = "nzgd",
    options: dict[str, Any] | None = None,
    key: str = KEY,
) -> Site:
    root = tmp_path / "data"
    root.mkdir()
    held = tmp_path / "held"
    held.mkdir()
    workspace = Workspace(tmp_path / "ws")
    workspace.create()
    config = RunConfig(
        source=source,
        source_options={"root": str(root), "types": list(TYPES)}
        if options is None
        else options,
        parameters={},
        context={},
    )
    return Site(
        workspace,
        config,
        SourceLayout(root / "nzgd"),
        FakeNzgd(rows, key=key),
        FakeTime(),
        held,
    )


def _put(
    folder: Path, relative: str, content: bytes = b"made up", *, modified: int = OLD
) -> Path:
    path = folder / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, ns=(modified, modified))
    return path


def _other_names(path: Path, names: Sequence[tuple[int, str, str]]) -> Path:
    lines = ["record\tfile_id\tname"]
    lines += [f"{record_id}\t{an_id}\t{name}" for record_id, an_id, name in names]
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _earlier(
    path: Path, *, published: Sequence[int] = (), not_listed: Sequence[int] = ()
) -> Path:
    """An earlier catalog, as ``write_catalog`` writes one: ``published``
    records with the State ``Published``, the others ``no_longer_in_nzgd``."""
    with Store(path.parent / f"{path.name}.sqlite") as store:
        for record_id in published:
            prepared.add_known_record(store, record_id)
        for record_id in not_listed:
            prepared.add_known_record(store, record_id, status=model.NOT_LISTED)
        write_catalog(store, path)
    return path


def _every_outcome(tmp_path: Path, **site: Any) -> Site:
    """A site whose folder gives every line of the table.

    The API lists records 1 and 2 (CPT) and 3 (BH, not configured). The
    earlier catalog has 1, 2 and 5 Published and 4 no longer in NZGD; the API
    does not give 5 when asked for it.
    """
    rows = [
        record(
            1,
            "CPT",
            files=[
                file_entry(A, "a.pdf"),
                file_entry(B, "b.pdf"),
                file_entry(C, "c.pdf"),
                file_entry(D, "d.pdf"),
                file_entry(E, "e.pdf"),
                file_entry(F, "f.pdf"),
            ],
        ),
        record(2, "CPT", files=[file_entry(G, "g.pdf")]),
        record(3, "BH", files=[file_entry(H, "h.pdf")]),
    ]
    made = _site(tmp_path, rows, **site)
    held = made.held
    _put(held, "1/a.pdf")  # stays
    _put(held, "1/old b.pdf")  # renamed
    _put(held, "1/c.pdf", b"crawler's", modified=OLD)  # second copy
    _put(held, "1/new c.pdf", b"the API's copy", modified=NEW)  # renamed in place
    _put(held, "1/d.pdf", b"")  # empty copy
    _put(held, "1/e.pdf")  # one file for two file ids (E and F)
    _put(held, "1/report v1.pdf")  # not listed for its record
    _put(held, "4/x.pdf")  # record no longer listed: not Published before
    _put(held, "5/y.pdf")  # record no longer listed: Published, and gone
    _put(held, "77/z.pdf")  # record in no catalog
    _put(held, "loose.txt")  # directly in the folder
    made.other_names = _other_names(
        tmp_path / "other_names.tsv",
        [(1, B, "old b.pdf"), (1, C, "new c.pdf"), (1, F, "e.pdf")],
    )
    made.earlier = _earlier(
        tmp_path / "earlier.csv.gz", published=(1, 2, 5), not_listed=(4,)
    )
    return made


def _snapshot(folder: Path) -> list[tuple[str, bool, bytes | None, int]]:
    """Every entry under a folder: its path, whether a folder, its bytes, its
    modification time."""
    return sorted(
        (
            str(path.relative_to(folder)),
            path.is_dir(),
            None if path.is_dir() else path.read_bytes(),
            path.stat().st_mtime_ns,
        )
        for path in folder.rglob("*")
    )


def _flat(text: str) -> str:
    """The text with each run of white space, line breaks included, one space."""
    return " ".join(text.split())


def _kinds(actions: Sequence[Action]) -> Counter[tuple[str, str]]:
    return Counter((action.kind, action.reason) for action in actions)


EVERY_OUTCOME_TABLE = [
    ("stays under the listed name", 1),
    ("renamed to the listed name", 1),
    ("renamed in place of an archived copy", 1),
    ("second copy of a file id", 1),
    ("one file for two file ids", 1),
    ("empty copy of a file that is not empty", 1),
    ("not listed for its record", 1),
    ("record no longer listed", 2),
    ("record in no catalog", 2),
    ("to fetch", 4),
]


# The dry run.


def test_a_dry_run_lists_matches_and_writes_the_plan_and_the_report(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    before = _snapshot(site.held)

    site.baseline()

    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    actions = site.plan()
    assert _kinds(actions) == {
        (model.ARCHIVE, b.SECOND_COPY): 1,
        (model.ARCHIVE, b.ONE_FILE_TWO_IDS): 1,
        (model.ARCHIVE, b.EMPTY_COPY): 1,
        (model.ARCHIVE, b.NOT_LISTED_FOR_RECORD): 1,
        (model.ARCHIVE, b.RECORD_NOT_LISTED): 2,
        (model.ARCHIVE, b.RECORD_IN_NO_CATALOG): 2,
        (model.RENAME, b.ADOPTED): 2,
        (model.FETCH, b.NEVER_HELD): 4,
    }
    with Store(site.layout.store) as store:
        assert store.actions(1) == actions
        assert store.misses(1) == {5: False}
        assert list(store.known_records()) == []
        assert list(store.known_files()) == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]
    assert [request.path for request in site.fake.requests] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation",
        "/Investigation/$count",
        "/Investigation/5",
    ]
    report = site.report()
    for label, count in EVERY_OUTCOME_TABLE:
        assert any(
            line.split(None, 1) == [str(count), label] for line in report.splitlines()
        ), label
    assert any(
        _flat(line) == "15 in all: 11 entries of the folder and 4 files to fetch"
        for line in report.splitlines()
    ), report


def test_an_earlier_record_published_unlisted_and_gone_is_known_not_listed(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)

    site.baseline()

    assert (
        Action(model.ARCHIVE, 5, None, "mirror/5/y.pdf", None, b.RECORD_NOT_LISTED)
        in site.plan()
    )
    report = _flat(site.report())
    assert "Records no longer listed whose folder holds files (2): 4, 5" in report


def test_a_second_dry_run_asks_nothing_and_gives_the_same_plan(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    asked = len(site.fake.requests)
    first = site.plan()
    site.time.now += 3 * DAY

    site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.plan() == first
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]
    assert site.kinds_of_events() == ["inputs", "listed", "taken up"]


def test_a_second_dry_run_needs_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    first = site.plan()
    asked = len(site.fake.requests)
    monkeypatch.delenv("NZGD_API_KEY")

    site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.plan() == first


def test_no_key_and_no_baseline_yet_is_refused_before_a_baseline_is_begun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)
    monkeypatch.delenv("NZGD_API_KEY")

    with pytest.raises(MissingSecretError, match="NZGD_API_KEY"):
        site.baseline()

    assert site.fake.requests == []
    assert site.runs() == []


def test_no_key_and_a_baseline_at_its_listing_leaves_it_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, [record(n, "CPT") for n in range(1, 121)])
    # Request 1 is the count, 2 and 3 the first two pages; the third fails.
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()
    asked = len(site.fake.requests)
    events = site.events()
    monkeypatch.delenv("NZGD_API_KEY")
    site.time.now += 600

    with pytest.raises(MissingSecretError, match="NZGD_API_KEY"):
        site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.LIST, "", None)]
    assert site.events() == events


@pytest.mark.parametrize("key", ["Qx7vJw2z k9Rd", "Qx7vJw2z\tk9Rd", "Qx7vJw2zük9Rd"])
def test_a_key_a_header_cannot_carry_stops_before_anything_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv("NZGD_API_KEY", key)
    site = _every_outcome(tmp_path, key=key)

    with pytest.raises(SyncStop, match="NZGD_API_KEY") as raised:
        site.baseline()

    assert "cannot be sent in a request header" in str(raised.value)
    assert site.fake.requests == []
    assert site.runs() == []
    for text in (str(raised.value), repr(raised.value)):
        pieces = {key[start : start + 3] for start in range(len(key) - 2)}
        assert not [piece for piece in pieces if piece in text], text


def test_a_baseline_is_begun_with_its_types_and_notes_its_inputs(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)

    site.baseline()

    with Store(site.layout.store) as store:
        assert store.unfinished_run(model.KIND_BASELINE) == model.Run(
            1,
            model.KIND_BASELINE,
            model.run_name(utc_text(START), 1),
            model.PLAN,
            utc_text(START),
            TYPES,
        )
    (inputs,) = [words for kind, words in site.events() if kind == "inputs"]
    assert str(site.held) in inputs
    assert str(site.other_names) in inputs
    assert str(site.earlier) in inputs
    assert "11 entries in the folder" in inputs
    report = _flat(site.report())
    assert f"The folder: {site.held}, 11 entries." in report
    assert f"Other names: {site.other_names}" in report
    assert f"The earlier catalog: {site.earlier}" in report


def test_a_later_dry_run_with_another_folder_is_allowed_and_noted(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    asked = len(site.fake.requests)
    other = tmp_path / "held again"
    _put(other, "1/a.pdf")
    site.other_names = None

    site.baseline(mirror=other)

    assert site.fake.requests[asked:] == []
    changed = [words for kind, words in site.events() if kind == "inputs changed"]
    assert len(changed) == 1
    assert str(other) in changed[0]
    assert "other names: none" in changed[0]
    report = _flat(site.report())
    assert f"The folder: {other}, 1 entry." in report

    site.baseline(mirror=other)

    assert [kind for kind, _ in site.events()].count("inputs changed") == 1


def test_the_report_shows_the_first_twenty_lines_of_each_kind_and_reason(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    for n in range(25):
        _put(site.held, f"2/stray {n:02d}.pdf")

    site.baseline()

    report = site.report()
    lines = report.splitlines()
    (header,) = [line for line in lines if line.startswith("archive: not listed")]
    assert "26" in header
    assert "the first 20" in header
    start = lines.index(header) + 1
    shown = []
    for line in lines[start:]:
        if not line.startswith("  "):
            break
        shown.append(line)
    assert len(shown) == 20
    assert shown[0] == (
        f"  mirror/1/report v1.pdf → archive/{site.run_dir().name}/1/report v1.pdf"
    )
    flat = _flat(report)
    assert "mirror/1/old b.pdf → mirror/1/b.pdf" in flat
    assert "mirror/1/new c.pdf → mirror/1/c.pdf" in flat
    assert f"mirror/loose.txt → archive/{site.run_dir().name}/_loose/loose.txt" in flat
    assert "NZGD → mirror/2/g.pdf" in flat
    assert "rename: adopted under the listed name (2):" in report


def test_the_report_says_what_a_person_decides_on(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    site.time.now += 2 * DAY + 3 * 3600

    site.baseline()

    report = site.report()
    flat = _flat(report)
    name = site.run_dir().name
    assert f"run {name} of nzgd" in flat
    assert f"Its listing was made at {utc_text(START)}" in flat
    assert "2 days 3 hours before this dry run" in flat
    assert "NZGD counted 3 records before the listing and 3 after it" in flat
    assert "the listing gave 3" in flat
    assert "Listed records of each configured type: CPT 2." in flat
    assert "Records as they will be known: 3 listed, 2 no longer listed" in flat
    assert "10 files would be moved (2 renamed, 8 to the archive)" in flat
    assert "on one filesystem" in flat
    assert "To fetch afterwards: 4 files, 4936 bytes as listed" in flat
    assert (
        "they are left to fetch after the baseline, and this version's gex sync"
        " run plans their fetch" in flat
    )
    assert "fetches them" not in flat
    assert "taken up" in flat
    assert report.splitlines()[-1].startswith("Nothing was changed")
    assert "--apply" in report.splitlines()[-1]
    assert KEY not in report
    assert "sig=" not in report


def test_one_line_on_standard_output_names_the_plan_and_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _every_outcome(tmp_path)

    site.baseline()

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert site.run_dir().name in lines[0]
    assert "10 moves" in lines[0]
    assert str(site.run_dir() / "plan.tsv") in lines[0]
    assert str(site.run_dir() / "report.txt") in lines[0]


def test_the_baselines_log_has_its_info_lines(tmp_path: Path) -> None:
    logger = logging.getLogger("geotech_extract.sync")
    handlers = list(logger.handlers)
    site = _every_outcome(tmp_path)

    site.baseline()

    log = (site.run_dir() / "run.log").read_text(encoding="utf-8")
    assert "listing the records of NZGD" in log
    assert "record 5 of the earlier catalog is not in the listing" in log
    assert "matched 11 entries" in log
    assert "wrote a plan of 14 actions" in log
    assert logger.handlers == handlers


# Taking a baseline up.


def test_a_baseline_stopped_in_the_listing_is_taken_up_whatever_its_age(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(n, "CPT") for n in range(1, 121)])
    # Request 1 is the count, 2 and 3 the first two pages; the third fails.
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()
    assert site.runs() == [(1, model.KIND_BASELINE, model.LIST, "", None)]
    asked = len(site.fake.requests)
    site.time.now += 10 * DAY

    site.baseline()

    assert site.fake.pages_asked() == [0, 50, *[100] * 10, 100, 120]
    assert [request.path for request in site.fake.requests[asked:]] == [
        "/Investigation",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]
    assert site.kinds_of_events() == [
        "inputs",
        "stopped",
        "taken up",
        "listing resumed",
        "listed",
    ]
    with Store(site.layout.store) as store:
        assert store.listed_count(1) == 120


def test_a_baseline_taken_up_under_other_types_stops_and_asks_nothing(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(n, "CPT") for n in range(1, 121)])
    site.config = RunConfig(
        source="nzgd",
        source_options={**site.config.source_options, "types": ["BH", "SCP"]},
        parameters={},
        context={},
    )
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()
    asked = len(site.fake.requests)
    site.config = RunConfig(
        source="nzgd",
        source_options={**site.config.source_options, "types": list(TYPES)},
        parameters={},
        context={},
    )

    with pytest.raises(SyncStop) as raised:
        site.baseline()

    words = str(raised.value)
    assert "BH, SCP" in words
    assert "CPT" in words
    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.LIST, "", None)]


def test_a_baseline_at_a_phase_a_dry_run_does_not_carry_out_stops(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.layout.create()
    with Store(site.layout.store) as store:
        run_id = store.begin_run(
            model.KIND_BASELINE, "1.2.3", utc_text(START - 60), types=TYPES
        ).run_id
        store.set_phase(run_id, model.APPLY)

    with pytest.raises(SyncStop, match="phase apply"):
        site.baseline()

    assert site.fake.requests == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.APPLY, "", None)]


def test_a_listing_short_of_both_counts_ends_the_baseline_and_the_next_lists_again(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.fake.answer(1, 200, body=b"10")
    site.fake.answer(4, 200, body=b"10")

    with pytest.raises(SyncStop, match="the listing is short"):
        site.baseline()

    assert [(n, phase) for n, _, phase, _, _ in site.runs()] == [(1, model.STOPPED)]

    site.baseline()

    assert [(n, phase) for n, _, phase, _, _ in site.runs()] == [
        (1, model.STOPPED),
        (2, model.PLAN),
    ]
    assert site.kinds_of_events(2)[:2] == ["new listing", "inputs"]


# What the earlier catalog makes the baseline ask.


def test_an_earlier_record_published_and_unlisted_that_answers_stops(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    # Requests 1 to 4 are the listing; 5 asks for record 5, which answers.
    site.fake.answer(
        5,
        200,
        {"Content-Type": "application/json"},
        json.dumps({"Id": 5}).encode(),
    )

    with pytest.raises(SyncStop, match="record 5") as raised:
        site.baseline()

    assert "answers" in str(raised.value)
    assert site.runs() == [(1, model.KIND_BASELINE, model.COMPARE, "", None)]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {5: True}
    asked = len(site.fake.requests)

    with pytest.raises(SyncStop, match="record 5"):
        site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.COMPARE, "", None)]


def test_a_baseline_stopped_while_asking_asks_only_what_it_has_not(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.earlier = _earlier(
        tmp_path / "earlier two.csv.gz", published=(1, 2, 5, 6), not_listed=(4,)
    )
    # Requests 1 to 4 are the listing, 5 asks for record 5; record 6 fails.
    for n in range(6, 16):
        site.fake.fail(n)
    with pytest.raises(SyncStop, match="10 failures in a row"):
        site.baseline()
    asked = len(site.fake.requests)

    site.baseline()

    assert [request.path for request in site.fake.requests[asked:]] == [
        "/Investigation/6"
    ]
    with Store(site.layout.store) as store:
        assert store.misses(1) == {5: False, 6: False}


def test_more_published_records_missing_than_the_limit_stop_before_any_is_asked(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.earlier = _earlier(
        tmp_path / "earlier many.csv.gz",
        published=(1, 2, *range(101, 122)),
        not_listed=(4,),
    )

    with pytest.raises(SyncStop) as raised:
        site.baseline()

    words = str(raised.value)
    assert "21 records" in words
    assert "more than the limit of 20 (source.sync.max_records_gone)" in words
    assert "none was asked for" in words
    assert "--allow-large-plan" in words
    assert [request.path for request in site.fake.requests] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert site.runs() == [(1, model.KIND_BASELINE, model.COMPARE, "", None)]


# What the baseline refuses before it asks anything.


def test_a_store_that_knows_a_record_is_refused_before_anything_is_asked(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    site.layout.create()
    with Store(site.layout.store) as store:
        prepared.add_known_record(store, 9)

    with pytest.raises(SyncStop, match="a baseline is for a store that knows nothing"):
        site.baseline()

    assert site.fake.requests == []
    with Store(site.layout.store) as store:
        assert store.unfinished_run(model.KIND_BASELINE) is None


def test_an_unfinished_run_refuses_the_baseline(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.layout.create()
    with Store(site.layout.store) as store:
        running = store.begin_run(
            model.KIND_RUN, "1.2.3", utc_text(START - 60), types=TYPES
        )

    with pytest.raises(SyncStop, match=f"run {running.name} has not ended"):
        site.baseline()

    assert site.fake.requests == []
    assert [kind for _, kind, _, _, _ in site.runs()] == [model.KIND_RUN]


def test_a_run_is_refused_while_the_baseline_waits_at_its_plan(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.baseline()
    asked = len(site.fake.requests)

    with pytest.raises(SyncStop, match="has not ended"):
        site.run()

    assert site.fake.requests[asked:] == []


@pytest.mark.parametrize("where", ["", "mirror", "old", "mirror/1"])
def test_a_folder_in_the_sources_folder_is_refused_before_anything_is_asked(
    tmp_path: Path, where: str
) -> None:
    site = _every_outcome(tmp_path)
    inside = site.layout.root / where
    inside.mkdir(parents=True, exist_ok=True)

    with pytest.raises(SyncStop, match="source's folder"):
        site.baseline(mirror=inside)

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_a_folder_that_holds_the_sources_folder_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)

    with pytest.raises(SyncStop, match="source's folder"):
        site.baseline(mirror=tmp_path)

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_a_folder_on_another_filesystem_is_refused_before_anything_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)
    devices = {site.held: 7}
    seen: list[Path] = []

    def device(path: Path) -> int:
        seen.append(path)
        return devices.get(path, 8)

    monkeypatch.setattr(adopt, "_device", device)

    with pytest.raises(SyncStop, match="filesystem"):
        site.baseline()

    assert site.held in seen
    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_a_folder_given_by_a_symbolic_link_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    link = tmp_path / "link to held"
    link.symlink_to(site.held, target_is_directory=True)

    with pytest.raises(SyncStop, match="symbolic link") as raised:
        site.baseline(mirror=link)

    assert "the folder itself" in str(raised.value)
    assert site.fake.requests == []
    assert not site.layout.store.exists()


@pytest.mark.parametrize("what", ["missing", "a file"])
def test_a_folder_that_is_not_one_is_refused(tmp_path: Path, what: str) -> None:
    site = _every_outcome(tmp_path)
    given = tmp_path / "not a folder"
    if what == "a file":
        given.write_text("made up")

    with pytest.raises(SyncStop, match="not a folder"):
        site.baseline(mirror=given)

    assert site.fake.requests == []
    assert not site.layout.store.exists()


@pytest.mark.parametrize("which", ["other_names", "earlier"])
def test_an_input_file_that_is_not_there_is_refused(tmp_path: Path, which: str) -> None:
    site = _every_outcome(tmp_path)
    setattr(site, which, tmp_path / "nowhere.txt")

    with pytest.raises(SyncStop, match="nowhere.txt"):
        site.baseline()

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_an_input_file_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    assert site.other_names is not None
    site.other_names.write_bytes(b"record\tfile_id\tname\n1\tx\t\xff.pdf\n")

    with pytest.raises(SyncStop, match="cannot be read"):
        site.baseline()

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_an_earlier_catalog_that_is_not_gzip_is_refused_with_its_name(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    assert site.earlier is not None
    site.earlier.write_bytes(b"Id,Type\n1,CPT\n")

    with pytest.raises(SyncStop, match="cannot be read") as raised:
        site.baseline()

    assert str(site.earlier) in str(raised.value)
    assert site.fake.requests == []
    assert not site.layout.store.exists()


def _regular_files(folder: Path) -> dict[str, bytes]:
    """The bytes of every regular file under a folder, by its relative path (a
    FIFO is not opened)."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and not path.is_symlink()
    }


@pytest.mark.parametrize(
    "what",
    [
        "a folder _loose beside a loose file",
        "a folder named as the manifest",
        "a FIFO",
    ],
)
def test_a_folder_the_engine_cannot_take_stops_the_dry_run(
    tmp_path: Path, what: str
) -> None:
    site = _every_outcome(tmp_path)
    if what == "a FIFO":
        odd = site.held / "1" / "a pipe"
        os.mkfifo(odd)
        words = "action .* mirror/1/a pipe is not a file or a symbolic link"
    else:
        name = "_loose" if what.startswith("a folder _loose") else "manifest.tsv"
        odd = _put(site.held, f"{name}/loose.txt", b"in a folder named so")
        words = (
            rf"action \d+ \(archive mirror/{name}/loose.txt\): mirror/{name} is"
            " named as the archive's .*, a name the archive keeps for its own: the"
            " folder must be renamed before the mirror can hold it"
        )
    files = _regular_files(site.held)

    with pytest.raises(SyncStop, match=words) as raised:
        site.baseline()

    assert str(raised.value).startswith(
        f"the folder {site.held} cannot be adopted as it is"
    )
    assert len(str(raised.value).splitlines()) == 1
    assert _regular_files(site.held) == files
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.COMPARE, "", None)]
    assert site.kinds_of_events()[-1] == "stopped"
    with pytest.raises(SyncStop, match="at phase compare"):
        site.baseline(apply=True)
    asked = len(site.fake.requests)
    if what == "a FIFO":
        odd.unlink()
    else:
        odd.parent.rename(site.held / "loose notes")

    site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]


def test_a_folder_named_as_the_archives_manifest_stops_the_dry_run(
    tmp_path: Path,
) -> None:
    site = _site(tmp_path, [record(1, "CPT", files=[file_entry(A, "a.pdf")])])
    _put(site.held, "1/a.pdf")
    _put(site.held, "1/junk.pdf")
    _put(site.held, "manifest.tsv/notes.txt")
    before = _snapshot(site.held)

    with pytest.raises(SyncStop) as raised:
        site.baseline()

    assert str(raised.value) == (
        f"the folder {site.held} cannot be adopted as it is (action 1 (archive"
        " mirror/manifest.tsv/notes.txt): mirror/manifest.tsv is named as the"
        " archive's manifest, a name the archive keeps for its own: the folder"
        " must be renamed before the mirror can hold it); the plan, in"
        f" {site.run_dir() / 'plan.tsv'}, is not applied: mend the folder, and"
        " make the dry run again"
    )
    assert _snapshot(site.held) == before
    with pytest.raises(SyncStop, match="at phase compare"):
        site.baseline(apply=True)
    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []


def _a_row_the_store_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the matching give record 2 a time the store's check refuses (the
    year written without its zeros, as before the store's checks were met
    first)."""
    real = b.match

    def refused(*args: Any, **kwargs: Any) -> b.Matched:
        matched = real(*args, **kwargs)
        records = [
            dataclasses.replace(known, created_at="1-01-01T00:00:00Z")
            if known.record_id == 2
            else known
            for known in matched.records
        ]
        return dataclasses.replace(matched, records=records)

    monkeypatch.setattr(b, "match", refused)


def test_a_row_the_store_refuses_stops_the_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)
    before = _snapshot(site.held)
    _a_row_the_store_refuses(monkeypatch)

    with pytest.raises(SyncStop) as raised:
        site.baseline()

    words = str(raised.value)
    assert words.startswith(
        f"the folder {site.held} cannot be adopted as it is (the store refuses"
        " record 2: CHECK constraint failed: created_at"
    )
    assert words.endswith("mend the folder, and make the dry run again")
    assert len(words.splitlines()) == 1
    assert _snapshot(site.held) == before
    assert list(site.layout.mirror.iterdir()) == []
    assert list(site.layout.archive.iterdir()) == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.COMPARE, "", None)]
    assert site.kinds_of_events()[-1] == "stopped"
    with Store(site.layout.store) as store:
        assert list(store.known_records()) == []
        assert list(store.known_files()) == []
    with pytest.raises(SyncStop, match="at phase compare"):
        site.baseline(apply=True)
    assert _snapshot(site.held) == before
    asked = len(site.fake.requests)
    monkeypatch.undo()
    monkeypatch.setenv("NZGD_API_KEY", KEY)

    site.baseline()

    assert site.fake.requests[asked:] == []
    assert site.runs() == [(1, model.KIND_BASELINE, model.PLAN, "", None)]


def test_the_key_is_kept_out_of_the_repr_of_the_dry_runs_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _every_outcome(tmp_path)
    seen: list[tuple[str | None, str]] = []
    real = adopt._Baselining.carry_out

    def looking(self: adopt._Baselining) -> b.Matched:
        seen.append((self.key, repr(self)))
        matched = real(self)
        seen.append((self.key, repr(self)))
        return matched

    monkeypatch.setattr(adopt._Baselining, "carry_out", looking)

    site.baseline()

    assert [key for key, _ in seen] == [KEY, KEY]
    for _, text in seen:
        assert "_Baselining(" in text
        assert KEY not in text


def test_a_folder_inside_a_folder_is_refused_before_anything_is_asked(
    tmp_path: Path,
) -> None:
    site = _every_outcome(tmp_path)
    (site.held / "1" / "inner").mkdir()

    with pytest.raises(SyncStop, match="folder inside a folder"):
        site.baseline()

    assert site.fake.requests == []
    assert not site.layout.store.exists()


@pytest.mark.parametrize(
    ("source", "options", "words"),
    [
        ("local", None, "nzgd"),
        ("nzgd", {"types": list(TYPES)}, "source.root"),
        ("nzgd", {"root": "data"}, "source.types"),
    ],
)
def test_a_configuration_gex_sync_cannot_use_is_refused_before_anything_is_made(
    tmp_path: Path, source: str, options: dict[str, Any] | None, words: str
) -> None:
    site = _site(tmp_path, [], source=source, options=options)
    site.workspace = Workspace(tmp_path)

    with pytest.raises(ConfigError, match=words):
        site.baseline()

    assert site.fake.requests == []
    assert list((tmp_path / "data").iterdir()) == []


@pytest.mark.parametrize(
    ("options", "words"),
    [({"types": list(TYPES)}, "source.root"), ({"root": "data"}, "source.types")],
)
def test_apply_is_looked_at_after_the_configuration(
    tmp_path: Path, options: dict[str, Any], words: str
) -> None:
    site = _site(tmp_path, [], options=options)
    site.workspace = Workspace(tmp_path)

    with pytest.raises(ConfigError, match=words):
        site.baseline(apply=True)

    assert site.fake.requests == []
    assert list((tmp_path / "data").iterdir()) == []


def test_a_baseline_while_the_lock_is_held_is_refused(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    site.layout.create()

    with (
        hold(site.layout.lock, shared=False, holder="another gex sync run"),
        pytest.raises(LockHeldError, match="another gex sync run"),
    ):
        site.baseline()

    assert site.fake.requests == []
    assert not site.layout.store.exists()


def test_the_baseline_holds_the_source_exclusively(tmp_path: Path) -> None:
    site = _every_outcome(tmp_path)
    refused = []

    class Watching(FakeNzgd):
        def open(
            self, method: str, url: str, headers: Mapping[str, str], timeout: float
        ) -> AbstractContextManager[Response]:
            try:
                with hold(site.layout.lock, shared=True, holder="a reader"):
                    pass
            except LockHeldError as error:
                refused.append(str(error))
            return super().open(method, url, headers, timeout)

    site.fake = Watching(site.fake.records)

    site.baseline()

    assert len(refused) == len(site.fake.requests) > 0
    assert f"gex sync baseline {site.workspace.root}" in refused[0]


# The key.


def test_nothing_written_holds_the_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    key = "made-up-key-for-the-test-of-what-is-written-0123456789"
    monkeypatch.setenv("NZGD_API_KEY", key)
    caplog.set_level(logging.DEBUG)
    site = _every_outcome(tmp_path, key=key)
    site.fake.answer(2, 503)
    for n in range(4, 14):
        site.fake.fail(n)
    with pytest.raises(SyncStop):
        site.baseline()
    site.baseline()

    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert site.layout.store in written
    assert (site.run_dir() / "run.log").stat().st_size > 0
    for path in written:
        assert key.encode() not in path.read_bytes(), path
