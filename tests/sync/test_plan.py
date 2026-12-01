import dataclasses
from pathlib import Path

import pytest

from geotech_extract.config import RunConfig
from geotech_extract.sync import compare as c
from geotech_extract.sync import model
from geotech_extract.sync.folder import NO_RECORD
from geotech_extract.sync.model import Action
from geotech_extract.sync.plan import (
    Limits,
    findings,
    limits_of,
    read_plan,
    summary,
    write_plan,
)
from tests.sync.fake_api import file_id

LIMITS = Limits(max_archived_files=3, max_records_gone=2, max_fetched_files=4)
HEADER = "seq\tkind\trecord\tfile_id\tfrom\tto\treason\n"


def _config(**source_options: object) -> RunConfig:
    return RunConfig(
        source="nzgd", source_options=source_options, parameters={}, context={}
    )


def _archives(count: int, reason: str = c.NO_LONGER_LISTED) -> list[Action]:
    return [
        Action(model.ARCHIVE, n, None, f"mirror/{n}/a.pdf", None, reason)
        for n in range(1, count + 1)
    ]


def _marks(count: int, reason: str) -> list[Action]:
    return [
        Action(model.MARK, n, None, None, None, reason) for n in range(1, count + 1)
    ]


def _lost(count: int) -> list[Action]:
    return [
        Action(model.MARK, 1, file_id(n), None, None, c.HELD_FILE_LOST)
        for n in range(1, count + 1)
    ]


def _fetches(count: int) -> list[Action]:
    return [
        Action(model.FETCH, n, file_id(n), None, f"mirror/{n}/a.pdf", c.NEW_FILE)
        for n in range(1, count + 1)
    ]


def _findings(
    actions: list[Action],
    *,
    limits: Limits = LIMITS,
    bytes_to_fetch: int = 0,
    free_bytes: int = 0,
    listed_of_type: dict[str, int] | None = None,
) -> list[str]:
    return findings(
        actions,
        limits,
        bytes_to_fetch=bytes_to_fetch,
        free_bytes=free_bytes,
        listed_of_type=listed_of_type or {},
    )


def test_the_default_limits() -> None:
    assert Limits() == Limits(
        max_archived_files=100, max_records_gone=20, max_fetched_files=1000
    )


def test_limits_are_read_from_source_sync() -> None:
    config = _config(
        root="data", sync={"max_archived_files": 5, "max_fetched_files": 0}
    )
    assert limits_of(config) == Limits(
        max_archived_files=5, max_records_gone=20, max_fetched_files=0
    )


def test_limits_are_the_defaults_without_source_sync() -> None:
    assert limits_of(_config(root="data")) == Limits()
    assert limits_of(_config(root="data", sync={})) == Limits()


def test_a_plan_at_every_limit_trips_no_safeguard() -> None:
    actions = _archives(3) + _marks(2, c.RECORD_NO_LONGER_LISTED) + _fetches(4)
    assert _findings(actions, bytes_to_fetch=10, free_bytes=20) == []
    assert _findings([]) == []


@pytest.mark.parametrize(
    ("actions", "room", "line"),
    [
        (
            _archives(4),
            {},
            (
                "files to archive: 4, more than the limit of 3"
                " (source.sync.max_archived_files)"
            ),
        ),
        (
            _marks(3, c.RECORD_NO_LONGER_LISTED),
            {},
            (
                "records no longer listed: 3, more than the limit of 2"
                " (source.sync.max_records_gone)"
            ),
        ),
        (
            _archives(1, c.RECORD_LEFT_TYPES),
            {},
            (
                "records with files in the mirror that left the configured types: 1,"
                " more than the limit of 0"
            ),
        ),
        (
            _lost(1),
            {},
            (
                "held files lost without a copy (not in the mirror and no longer"
                " wanted): 1, more than the limit of 0"
            ),
        ),
        (
            _fetches(5),
            {},
            (
                "files to fetch: 5, more than the limit of 4"
                " (source.sync.max_fetched_files)"
            ),
        ),
        (
            [],
            {"bytes_to_fetch": 10, "free_bytes": 19},
            (
                "bytes free: 19, fewer than the 20 the plan needs (twice the 10 bytes"
                " it fetches)"
            ),
        ),
    ],
    ids=["archive", "records gone", "types", "held files lost", "fetch", "disk"],
)
def test_each_safeguard_trips_one_above_its_limit(
    actions: list[Action], room: dict[str, int], line: str
) -> None:
    assert _findings(
        actions,
        bytes_to_fetch=room.get("bytes_to_fetch", 0),
        free_bytes=room.get("free_bytes", 0),
    ) == [line]


def test_a_configured_type_of_which_no_record_is_listed_is_a_finding() -> None:
    assert _findings([], listed_of_type={"CPT": 3, "SCP": 0, "DMT": 0}) == [
        "no record of type SCP is listed",
        "no record of type DMT is listed",
    ]
    assert _findings([], listed_of_type={"CPT": 1}) == []


def test_a_limit_of_zero_allows_none() -> None:
    none = Limits(max_archived_files=0, max_records_gone=0, max_fetched_files=0)
    assert _findings([], limits=none) == []
    actions = _archives(1) + _marks(1, c.RECORD_NO_LONGER_LISTED) + _fetches(1)
    assert len(_findings(actions, limits=none)) == 3


def test_records_that_left_the_types_are_counted_once_each() -> None:
    actions = _archives(2, c.RECORD_LEFT_TYPES) + [
        Action(model.ARCHIVE, 2, None, "mirror/2/b.pdf", None, c.RECORD_LEFT_TYPES)
    ]
    assert _findings(actions) == [
        (
            "records with files in the mirror that left the configured types: 2,"
            " more than the limit of 0"
        )
    ]


def test_the_findings_come_in_a_fixed_order() -> None:
    actions = (
        _fetches(5)
        + _lost(1)
        + _archives(1, c.RECORD_LEFT_TYPES)
        + _marks(3, c.RECORD_NO_LONGER_LISTED)
        + _archives(4)
    )
    lines = _findings(
        actions, bytes_to_fetch=1, free_bytes=0, listed_of_type={"SCP": 0}
    )
    assert [line.split(":")[0] for line in lines] == [
        "files to archive",
        "records no longer listed",
        "records with files in the mirror that left the configured types",
        "no record of type SCP is listed",
        "held files lost without a copy (not in the mirror and no longer wanted)",
        "files to fetch",
        "bytes free",
    ]
    assert lines[0].startswith("files to archive: 5,")


def _every_kind() -> list[Action]:
    return [
        Action(model.FETCH, 1, file_id(1), None, "mirror/1/a b.pdf", c.NEW_FILE),
        Action(
            model.RENAME,
            2,
            file_id(2),
            "mirror/2/old.pdf",
            "mirror/2/Ōtautahi.pdf",
            c.RENAMED_AT_SOURCE,
        ),
        Action(
            model.ARCHIVE, NO_RECORD, None, "mirror/loose", None, c.UNKNOWN_TO_STORE
        ),
        Action(model.MARK, 3, None, None, None, c.NEW_RECORD),
        Action(model.MARK, 3, file_id(3), None, None, c.HELD_FILE_LOST),
    ]


def test_a_plan_written_is_read_back_equal(tmp_path: Path) -> None:
    path = tmp_path / "plan.tsv"
    actions = _every_kind()
    write_plan(path, actions)
    text = path.read_text(encoding="utf-8")
    assert text.startswith(HEADER)
    assert (
        text.splitlines()[1]
        == f"1\tfetch\t1\t{file_id(1)}\t\tmirror/1/a b.pdf\tnew file"
    )
    assert read_plan(path) == actions
    assert [p.name for p in tmp_path.iterdir()] == ["plan.tsv"]


def test_an_empty_plan_is_its_header(tmp_path: Path) -> None:
    path = tmp_path / "plan.tsv"
    write_plan(path, [])
    assert path.read_text(encoding="utf-8") == HEADER
    assert read_plan(path) == []


@pytest.mark.parametrize("field", ["file_id", "source", "target", "reason"])
@pytest.mark.parametrize("bad", ["a\tb", "a\nb", "a\rb", "a b", "a\x85b", ""])
def test_a_field_a_plan_cannot_hold_is_refused_and_the_old_plan_kept(
    tmp_path: Path, field: str, bad: str
) -> None:
    path = tmp_path / "plan.tsv"
    write_plan(path, _every_kind())
    before = path.read_bytes()
    good = Action(model.RENAME, 1, file_id(1), "mirror/1/a", "mirror/1/b", c.NEW_FILE)
    with pytest.raises(ValueError, match=f"action 6: its {field}"):
        write_plan(path, [*_every_kind(), dataclasses.replace(good, **{field: bad})])
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["plan.tsv"]


def test_an_action_of_an_unknown_kind_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "plan.tsv"
    fling = Action("fling", 1, None, None, None, c.NEW_RECORD)
    with pytest.raises(ValueError, match="action 1: its kind 'fling'"):
        write_plan(path, [fling])
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("seq\tkind\n", "header"),
        (HEADER + "1\tfetch\t1\ta\t\tb\n", "7 fields"),
        (HEADER + "2\tfetch\t1\ta\t\tb\tnew file\n", "seq"),
        (HEADER + "1\tfling\t1\ta\t\tb\tnew file\n", "kind"),
        (HEADER + "1\tfetch\tone\ta\t\tb\tnew file\n", "record"),
        (HEADER + "1\tfetch\t1\ta\t\tb\t\n", "reason"),
        (HEADER + "1\tfetch\t1\ta\t\tb\tnew file", "line break"),
        ("", "header"),
    ],
    ids=[
        "header",
        "fields",
        "seq",
        "kind",
        "record",
        "no reason",
        "no last line break",
        "empty",
    ],
)
def test_a_file_that_is_not_a_plan_is_refused(
    tmp_path: Path, text: str, words: str
) -> None:
    path = tmp_path / "plan.tsv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=words):
        read_plan(path)


def test_the_summary_counts_by_kind_and_reason() -> None:
    actions = [
        *_fetches(2),
        Action(model.FETCH, 9, file_id(9), None, "mirror/9/a", c.STILL_TO_FETCH),
        *_archives(3, c.UNKNOWN_TO_STORE),
        Action(
            model.RENAME, 1, file_id(1), "mirror/1/a", "mirror/1/b", c.RENAMED_AT_SOURCE
        ),
        Action(model.ARCHIVE, 4, None, "mirror/4/a", None, c.RECORD_NO_LONGER_LISTED),
        *_marks(1, c.NEW_RECORD),
    ]
    assert summary(actions) == [
        "2 fetch: new file",
        "1 fetch: still to fetch",
        "1 rename: renamed at the source",
        "1 archive: record no longer listed",
        "3 archive: unknown to the store",
        "1 mark: new record",
        "9 actions in all",
    ]


def test_the_summary_of_an_empty_plan() -> None:
    assert summary([]) == ["no actions"]


def test_the_summary_counts_a_reason_it_does_not_know_last() -> None:
    actions = [
        Action(model.MARK, 1, None, None, None, "zz made up"),
        Action(model.MARK, 1, None, None, None, "aa made up"),
        *_marks(1, c.NEW_RECORD),
    ]
    assert summary(actions) == [
        "1 mark: new record",
        "1 mark: aa made up",
        "1 mark: zz made up",
        "3 actions in all",
    ]
