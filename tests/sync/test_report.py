"""The reports of ``gex sync run``: each part of a run's report only if the run got that far.

Each test writes a store by hand (a run, its listing, its plan, its notes and
events) in ``tmp_path`` and reads the report :func:`report.run_report` makes
of it; the reports of whole runs are read in ``test_run_whole.py``.
"""

import dataclasses
from collections.abc import Generator
from pathlib import Path

import pytest

from geotech_extract.sync import apply_run, check, common, compare, fetch, model, report
from geotech_extract.sync import plan as sync_plan
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.model import Action, Fetched, Run
from geotech_extract.sync.store import Store
from tests.sync import prepared
from tests.sync.fake_api import file_id

NOW = prepared.NOW
SHA = "0" * 64


@pytest.fixture
def layout(tmp_path: Path) -> SourceLayout:
    made = SourceLayout(tmp_path / "nzgd")
    made.create()
    return made


@pytest.fixture
def store(layout: SourceLayout) -> Generator[Store]:
    with Store(layout.store) as opened:
        yield opened


def _run(
    store: Store,
    layout: SourceLayout,
    phase: str = model.LIST,
    actions: list[Action] | None = None,
) -> Run:
    """A run of kind ``run`` taken to a phase, with a listing of record 1, and
    its plan stored and written at ``PLAN`` if ``actions`` are given."""
    begun = store.begin_run(model.KIND_RUN, "1.2.3", NOW, types=("CPT",))
    store.add_listed_page(
        begun.run_id,
        [prepared.listed_record(1, prepared.listed_file(file_id(1), "a.pdf"))],
    )
    store.set_counts(begun.run_id, before=1, after=1)
    for each in model.WORKING_PHASES[1 : model.WORKING_PHASES.index(phase) + 1]:
        store.set_phase(begun.run_id, each)
        if each == model.PLAN and actions is not None:
            store.set_actions(begun.run_id, actions)
            folder = layout.run_dir(begun.name)
            folder.mkdir(parents=True, exist_ok=True)
            sync_plan.write_plan(folder / common.PLAN_FILE, actions)
    return dataclasses.replace(begun, phase=phase)


def _fetch(record_id: int, number: int, name: str = "a.pdf") -> Action:
    return Action(
        model.FETCH,
        record_id,
        file_id(number),
        None,
        f"mirror/{record_id}/{name}",
        compare.NEW_FILE,
    )


def _flat(text: str) -> str:
    return " ".join(text.split())


def _parts(text: str) -> dict[str, bool]:
    return {
        part: part in text
        for part in (
            "NZGD counted",
            "The plan (plan.tsv beside this report):",
            "Safeguards:",
            "What left NZGD:",
            "Fetched:",
            "Not fetched",
            "Checked against the file store:",
            "The catalog:",
            "Events",
            "The run's log is run.log beside this report.",
        )
    }


# The parts a run got to.


@pytest.mark.parametrize(
    ("phase", "planned", "got"),
    [
        (model.LIST, False, 0),
        (model.COMPARE, False, 1),
        (model.PLAN, False, 1),
        (model.PLAN, True, 2),
        (model.FETCH, True, 7),
        (model.APPLY, True, 7),
        (model.CATALOG, True, 7),
    ],
)
def test_a_stopped_run_has_the_parts_of_the_phases_it_got_to(
    store: Store, layout: SourceLayout, phase: str, planned: bool, got: int
) -> None:
    run = _run(store, layout, phase, [_fetch(1, 1)] if planned else None)

    text = report.run_report(store, run, layout, stopped="SyncStop: made up")

    parts = _parts(text)
    order = [
        "NZGD counted",
        "The plan (plan.tsv beside this report):",
        "What left NZGD:",
        "Safeguards:",
        "Fetched:",
        "Not fetched",
        "Checked against the file store:",
    ]
    if phase == model.PLAN and planned:
        expected = {
            "NZGD counted",
            "The plan (plan.tsv beside this report):",
            "What left NZGD:",
        }
    else:
        expected = set(order[:got])
    assert {part for part in order if parts[part]} == expected
    assert not parts["The catalog:"]
    assert parts["Events"]
    assert parts["The run's log is run.log beside this report."]
    assert f"stopped in phase {phase}: SyncStop: made up" in _flat(text)


def test_the_parts_come_in_their_order(store: Store, layout: SourceLayout) -> None:
    run = _run(store, layout, model.CATALOG, [_fetch(1, 1)])

    text = _flat(
        report.run_report(
            store, dataclasses.replace(run, phase=model.DONE), layout, stopped=None
        )
    )

    places = [
        text.index(part)
        for part in (
            "ended as done",
            "NZGD counted",
            "The plan (",
            "Safeguards:",
            "What left NZGD:",
            "Fetched:",
            "Not fetched",
            "Checked against the file store:",
            "The catalog:",
            "Events",
            "The run's log",
        )
    ]
    assert places == sorted(places)


# The head.


@pytest.mark.parametrize(
    ("phase", "words"),
    [
        (
            model.PLAN,
            (
                "takes it up there if it began less than 24 hours before and the"
                " configured types are its own; else it ends it, and begins a new"
                " run (gex sync run --abandon ends it instead)."
            ),
        ),
        (model.FETCH, "takes it up there, whatever its age (gex sync run --abandon"),
        (model.APPLY, "takes it up there, whatever its age."),
        (model.CATALOG, "takes it up there, whatever its age."),
    ],
)
def test_the_head_of_a_stopped_run_says_what_the_next_run_does(
    store: Store, layout: SourceLayout, phase: str, words: str
) -> None:
    run = _run(store, layout, phase)

    text = _flat(report.run_report(store, run, layout, stopped="KeyboardInterrupt"))

    assert text.startswith(
        f"gex sync run: run {run.name} of nzgd, begun {NOW}, stopped in phase"
        f" {phase}: KeyboardInterrupt The run is left unfinished at phase {phase}:"
        " The next gex sync run"
    )
    assert words in text


def test_the_head_of_a_run_ended_by_its_stop_says_the_next_lists_again(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.COMPARE)
    store.end_run(run.run_id, model.STOPPED, NOW, note="the listing is in doubt")

    text = _flat(report.run_report(store, run, layout, stopped="ListingInDoubt: x"))

    assert (
        "The run is ended: The next gex sync run begins a new run, which lists"
        " the source again." in text
    )


def test_the_head_of_a_run_done_says_what_it_did_not_do(
    store: Store, layout: SourceLayout
) -> None:
    actions = [
        _fetch(1, 1),
        _fetch(1, 2, "b.pdf"),
        _fetch(2, 3),
        Action(
            model.ARCHIVE, 3, None, "mirror/3/x.pdf", None, compare.UNKNOWN_TO_STORE
        ),
    ]
    run = _run(store, layout, model.CATALOG, actions)
    store.mark_actions_done(run.run_id, [1], NOW)
    store.note_fetched(run.run_id, 1, file_id(1), Fetched(7, SHA, '"e"', True, NOW))
    store.add_event(
        run.run_id, apply_run.EVENT_RECORD_LEFT, "made up", record_id=2, now=NOW
    )
    done = dataclasses.replace(run, phase=model.DONE)

    text = _flat(report.run_report(store, done, layout, stopped=None))

    assert text.startswith(
        f"gex sync run: run {run.name} of nzgd, begun {NOW}, ended as done. Not"
        " done: 2 files not fetched, 1 record held back whole, 1 other action"
        " held back. The next gex sync run lists the source again and plans them"
        " again."
    )
    assert "1 carried out; 3 held back, left for the next run." in text


def test_the_head_of_a_run_that_did_all_says_the_next_lists_again(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.CATALOG, [])
    done = dataclasses.replace(run, phase=model.DONE)

    text = _flat(report.run_report(store, done, layout, stopped=None))

    assert "ended as done. The next gex sync run lists the source again." in text
    assert "0 carried out; 0 held back" in text


@pytest.mark.parametrize(
    ("phase", "stopped", "words"),
    [
        (model.DONE, None, "ended as done."),
        (model.FETCH, None, "is under way at phase fetch."),
    ],
)
def test_the_head_keeps_the_words_a_recipe_searches_for_on_one_line(
    store: Store, layout: SourceLayout, phase: str, stopped: str | None, words: str
) -> None:
    """Section 1, step 3 of docs/tasks/recover-a-stopped-sync.md looks for them.

    The run's name has one digit after its time, so that the head is as long
    as it is for the first runs, where a line broke between the words.
    """
    taken_to = model.CATALOG if phase == model.DONE else phase
    run = _run(store, layout, taken_to, [_fetch(1, 1)])
    run = dataclasses.replace(run, phase=phase)
    assert run.name.endswith("-1")

    lines = report.run_report(store, run, layout, stopped=stopped).splitlines()

    assert any(words in line for line in lines[:2]), lines[:2]
    assert all(len(line) <= 79 for line in lines[:2]), lines[:2]


def test_no_words_of_a_stop_hold_what_a_recipe_searches_a_report_for() -> None:
    """A stop's words stand in the head of its report, after ``stopped in phase``.

    Section 1, step 3 of docs/tasks/recover-a-stopped-sync.md has a person
    search the head for ``ended as done`` and the rest: words of a stop that
    held one would be found in a run with something to recover. Every text
    of the modules of the sync is looked at, but for those that write the
    heads and the status, and the docstrings.
    """
    import ast

    package = Path(report.__file__).parent
    found = []
    for module in sorted(package.glob("*.py")):
        if module.name in {"report.py", "verify_report.py", "status.py"}:
            continue
        tree = ast.parse(module.read_text(encoding="utf-8"))
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(
                node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            )
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
            ):
                found += [
                    (module.name, node.lineno, searched)
                    for searched in report.SEARCHED
                    if searched in " ".join(node.value.split())
                ]
    assert found == []


# Tally.


@pytest.mark.parametrize(
    ("tally", "words"),
    [
        (report.Tally(3, 1, 1, 0, 0, 0), ""),
        (report.Tally(0, 0, 0, 1, 0, 0), "1 file not fetched"),
        (report.Tally(0, 0, 0, 0, 2, 0), "2 records held back whole"),
        (report.Tally(0, 0, 0, 0, 0, 1), "1 other action held back"),
        (
            report.Tally(0, 0, 0, 2, 1, 3),
            "2 files not fetched, 1 record held back whole, 3 other actions held back",
        ),
    ],
)
def test_what_was_not_done_is_said_in_parts(tally: report.Tally, words: str) -> None:
    assert tally.not_done() == words


def test_the_tally_counts_a_fetch_done_with_its_note(
    store: Store, layout: SourceLayout
) -> None:
    actions = [
        Action(
            model.ARCHIVE,
            1,
            file_id(1),
            "mirror/1/a.pdf",
            None,
            compare.CHANGED_AT_SOURCE,
        ),
        Action(
            model.RENAME,
            1,
            file_id(2),
            "mirror/1/b.pdf",
            "mirror/1/c.pdf",
            compare.RENAMED_AT_SOURCE,
        ),
        _fetch(1, 1),
        _fetch(1, 3, "d.pdf"),
        Action(model.MARK, 1, None, None, None, compare.RECORD_FIELDS_CHANGED),
    ]
    run = _run(store, layout, model.APPLY, actions)
    store.note_fetched(run.run_id, 1, file_id(1), Fetched(7, SHA, '"e"', True, NOW))
    store.note_fetched(run.run_id, 1, file_id(3), Fetched(9, SHA, '"f"', True, NOW))
    store.mark_actions_done(run.run_id, [1, 2, 3], NOW)

    assert report.tally(store, run) == report.Tally(
        fetched=1, archived=1, renamed=1, not_fetched=1, held_back=0, others=1
    )


# Fetched, not fetched, checked.


def test_not_fetched_says_why_each_file_was_not(
    store: Store, layout: SourceLayout
) -> None:
    actions = [_fetch(1, n, f"{n}.pdf") for n in range(1, 6)] + [
        _fetch(2, 6),
        _fetch(3, 7),
    ]
    run = _run(store, layout, model.CATALOG, actions)
    for kind, record_id, number, words in [
        (fetch.EVENT_NOT_FETCHED, 1, 1, "made up: a 404"),
        (apply_run.EVENT_FETCH_LOST, 1, 2, "made up: staging cleared"),
        (fetch.EVENT_NO_LINKS, 2, None, "made up: links not had"),
        (apply_run.EVENT_RECORD_LEFT, 3, None, "made up: a row refused"),
    ]:
        store.add_event(
            run.run_id,
            kind,
            words,
            record_id=record_id,
            file_id=None if number is None else file_id(number),
            now=NOW,
        )
    store.note_fetched(run.run_id, 1, file_id(3), Fetched(7, SHA, '"e"', True, NOW))
    done = dataclasses.replace(run, phase=model.DONE)

    text = report.run_report(store, done, layout, stopped=None)

    part = _flat(text[text.index("Not fetched") : text.index("Checked against")])
    assert part.startswith("Not fetched (7):")
    for number, record_id, why in [
        (1, 1, "made up: a 404"),
        (2, 1, "made up: staging cleared"),
        (3, 1, "fetched, and held back with a move it waits on"),
        (4, 1, "held back with a move it waits on"),
        (6, 2, "made up: links not had"),
        (7, 3, "made up: a row refused"),
    ]:
        assert f"record {record_id}, file {file_id(number)} (" in part
        assert f"): {why}" in part
    assert (
        "Fetched: 1 file, 7 bytes (as the store notes them); 0 moved into the mirror."
        in _flat(text)
    )


def test_a_stopped_run_says_its_files_not_fetched_are_not_yet(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.FETCH, [_fetch(1, 1)])

    text = _flat(report.run_report(store, run, layout, stopped="SyncStop: x"))

    assert (
        f"record 1, file {file_id(1)} (mirror/1/a.pdf): not yet: the run stopped before"
        in text
    )


def test_the_same_as_its_blob_is_counted_and_not_listed(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.CATALOG, [])
    for number in range(3):
        store.add_event(
            run.run_id,
            check.EVENT_SAME,
            "7 bytes",
            record_id=1,
            file_id=file_id(number),
            now=NOW,
        )
    store.add_event(
        run.run_id,
        check.EVENT_UPLOAD,
        "made up: ours 7",
        record_id=1,
        file_id=file_id(8),
        now=NOW,
    )
    store.add_event(
        run.run_id,
        check.EVENT_DIFFERS,
        "made up: the MD5",
        record_id=1,
        file_id=file_id(9),
        now=NOW,
    )
    done = dataclasses.replace(run, phase=model.DONE)

    text = report.run_report(store, done, layout, stopped=None)

    flat = _flat(text)
    assert (
        "Checked against the file store: 3 held files the same as their blobs"
        " (counted, not listed); 1 upload as it was, passed by; 1 differing,"
        " marked to fetch by the next run." in flat
    )
    assert (
        f"Uploads as they were, passed by (1): record 1, file {file_id(8)}: made up: ours 7"
        in flat
    )
    assert (
        f"Differing, marked to fetch by the next run (1): record 1, file {file_id(9)}:"
        " made up: the MD5" in flat
    )
    events = text[text.index("Events") :]
    assert events.startswith("Events (2):\n")
    assert (
        "and 3 events of kind 'the same as its blob', counted and not listed"
        in _flat(events)
    )
    assert check.EVENT_SAME + ":" not in events


# The safeguards, what left NZGD, the catalog.


def test_the_safeguards_let_through_are_named_once(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.FETCH, [])
    for words in (
        "made up: files to archive",
        "made up: bytes free",
        "made up: files to archive",
    ):
        store.add_event(run.run_id, common.EVENT_LET_THROUGH, words, now=NOW)

    text = _flat(report.run_report(store, run, layout, stopped="SyncStop: x"))

    assert (
        "Safeguards: 2 tripped, let through by --allow-large-plan: made up: files"
        " to archive made up: bytes free What left NZGD:" in text
    )


def test_what_left_nzgd_names_records_and_files_archived_or_not_yet(
    store: Store, layout: SourceLayout
) -> None:
    actions = [
        Action(
            model.ARCHIVE,
            2,
            file_id(2),
            "mirror/2/b.pdf",
            None,
            compare.NO_LONGER_LISTED,
        ),
        Action(
            model.ARCHIVE,
            3,
            file_id(3),
            "mirror/3/c.pdf",
            None,
            compare.FLAGGED_DELETED,
        ),
        Action(
            model.ARCHIVE,
            4,
            None,
            "mirror/4/x.pdf",
            None,
            compare.RECORD_NO_LONGER_LISTED,
        ),
        Action(
            model.ARCHIVE,
            5,
            file_id(5),
            "mirror/5/e.pdf",
            None,
            compare.RECORD_LEFT_TYPES,
        ),
        Action(
            model.ARCHIVE,
            6,
            file_id(6),
            "mirror/6/f.pdf",
            None,
            compare.CHANGED_AT_SOURCE,
        ),
        Action(model.MARK, 4, None, None, None, compare.RECORD_NO_LONGER_LISTED),
        Action(model.MARK, 7, None, None, None, compare.RECORD_FIRST_MISSED),
        Action(model.MARK, 9, None, None, None, compare.RECORD_LISTED_AGAIN),
    ]
    run = _run(store, layout, model.CATALOG, actions)
    store.mark_actions_done(run.run_id, [1, 3], NOW)
    store.note_miss(run.run_id, 8, True)
    store.note_miss(run.run_id, 7, False)
    done = dataclasses.replace(run, phase=model.DONE)

    text = report.run_report(store, done, layout, stopped=None)

    left = text[text.index("What left NZGD:") : text.index("Fetched:")]
    assert "Records no longer listed (1):\n  4\n" in left
    assert "Records first missed (1):\n  7\n" in left
    assert "Records that answer but are not listed (1):\n  8\n" in left
    assert "Records that left the configured types (1):\n  5\n" in left
    assert "Records listed again (1):\n  9\n" in left
    flat = _flat(left)
    assert (
        f"Files archived as no longer listed or flagged deleted (3): record 2,"
        f" file {file_id(2)}, no longer listed: archive/{run.name}/2/b.pdf record 3,"
        f" file {file_id(3)}, flagged deleted: not archived, still at mirror/3/c.pdf"
        " record 4, an entry the store does not know, record no longer listed:"
        f" archive/{run.name}/4/x.pdf" in flat
    )
    assert "f.pdf" not in flat
    assert "The archive: nothing was archived by this run." in flat
    manifest = layout.archive_dir(run.name) / "manifest.tsv"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("made up\n", encoding="utf-8")

    again = _flat(report.run_report(store, done, layout, stopped=None))

    assert f"The archive's manifest: {manifest}" in again


def test_the_catalog_of_a_run_done_counts_the_known_records(
    store: Store, layout: SourceLayout
) -> None:
    run = _run(store, layout, model.CATALOG, [])
    for record_id in (1, 2, 3):
        prepared.add_known_record(store, record_id)
    done = dataclasses.replace(run, phase=model.DONE)

    text = _flat(report.run_report(store, done, layout, stopped=None))

    assert f"The catalog: 3 records, in {layout.catalog}." in text


# The report of a plan.


def test_the_report_of_a_plan_keeps_is_under_way_at_phase_plan_on_one_line(
    store: Store, layout: SourceLayout
) -> None:
    """As the head of a run's report does, for a name with one digit at its end."""
    run = _run(store, layout, model.PLAN)
    assert run.name.endswith("-1")

    lines = report.plan_report(
        store,
        run,
        [_fetch(1, 1)],
        sync_plan.Limits(),
        [],
        listed_of_type={"CPT": 1},
        allow_large_plan=False,
        plan_only=False,
    ).splitlines()

    assert any("is under way at phase plan:" in line for line in lines[:2]), lines[:2]


def test_the_report_of_a_plan_is_as_it_was(store: Store, layout: SourceLayout) -> None:
    run = _run(store, layout, model.PLAN)
    actions = [
        _fetch(1, 1),
        Action(model.MARK, 1, None, None, None, compare.NEW_RECORD),
    ]
    store.add_event(run.run_id, "listed", "made up", now=NOW)

    text = report.plan_report(
        store,
        run,
        actions,
        sync_plan.Limits(),
        ["made up: a finding"],
        listed_of_type={"CPT": 1},
        allow_large_plan=True,
        plan_only=True,
    )

    # The text of plan 3's run._report, moved, but the sentence on the flag.
    assert text == (
        f"gex sync run, plan only: run {run.name} of nzgd, begun\n"
        f"{NOW}. Nothing in the mirror was changed.\n"
        "\n"
        "NZGD counted 1 records before the listing and 1 after it; the listing gave 1.\n"
        "Listed records of each configured type: CPT 1.\n"
        "\n"
        "The plan (plan.tsv beside this report):\n"
        "  1 fetch: new file\n"
        "  1 mark: new record\n"
        "  2 actions in all\n"
        "\n"
        "Safeguards: 1 tripped. A run that carries out its plan stops at such a plan,\n"
        "and gex sync run --allow-large-plan, given to the next call within 24 hours of\n"
        "the run's start, carries the plan it wrote out; a plan-only run is not stopped,\n"
        "and its plan is not carried out: a run without --plan-only makes its own.\n"
        "  this plan would be stopped: made up: a finding\n"
        "  Limits (source.sync): max_archived_files 100, max_records_gone 20,\n"
        "    max_fetched_files 1000.\n"
        "--allow-large-plan was given; with --plan-only it changes nothing.\n"
        "\n"
        "Known records that the listing lacked and that NZGD did not give when asked\n"
        "for: those lacked by a run before too are no longer listed (a run that carries\n"
        "out its plan takes their folders to the archive); the others are first missed.\n"
        "Records no longer listed: none.\n"
        "Records first missed: none.\n"
        "Known records that the listing lacked and that NZGD refused when asked for,\n"
        "while it answers the count (the key accepted): they are kept as known, their\n"
        "files as they are, and trip no safeguard.\n"
        "Records refused but not listed, the key accepted: none.\n"
        "\n"
        "Events (1):\n"
        f"  {NOW} listed: made up\n"
        "\n"
        "The run's log is run.log beside this report.\n"
    )


# A run under way.


@pytest.mark.parametrize(
    ("phase", "abandon"),
    [(model.FETCH, True), (model.APPLY, False), (model.CATALOG, False)],
)
def test_the_head_of_a_run_under_way_says_what_a_run_cut_off_becomes(
    store: Store, layout: SourceLayout, phase: str, abandon: bool
) -> None:
    run = _run(store, layout, phase, [_fetch(1, 1)])

    text = _flat(report.run_report(store, run, layout, stopped=None))

    assert text.startswith(
        f"gex sync run: run {run.name} of nzgd, begun {NOW}, is under way at phase"
        f" {phase}. If no gex sync run is running now, the run was cut off (a"
        " crash, a kill, a closed terminal): The next gex sync run takes it up"
        " there, whatever its age"
    )
    assert ("(gex sync run --abandon ends it instead)" in text) is abandon
    assert "1 fetch: new file" in text
    assert "0 carried out so far; 1 not yet." in text
    assert "(mirror/1/a.pdf): not yet" in text
    assert "The catalog:" not in text
    assert "ended as done" not in text
