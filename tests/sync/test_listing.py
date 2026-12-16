import json
import logging
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.sync.errors import ListingInDoubt, SyncStop, UnexpectedAnswer
from geotech_extract.sync.listing import (
    EVENT_LISTED,
    EVENT_RESUMED,
    list_all,
    parse_record,
)
from geotech_extract.sync.model import ListedFile, ListedRecord
from geotech_extract.sync.store import Store
from tests.sync.fake_api import (
    FakeNzgd,
    FakeTime,
    file_entry,
    file_id,
    make_api,
    record,
)

NOW = "2026-12-01T10:20:30Z"
TYPES = frozenset({"CPT", "SCP"})


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    with Store(tmp_path / "sync.sqlite") as store:
        yield store


def _now() -> str:
    return NOW


def _rows(count: int) -> list[dict[str, Any]]:
    """Records 1 to ``count``: of two configured types and one other, with files."""
    kinds = ("CPT", "BH", "SCP")
    return [
        record(
            number,
            kinds[number % 3],
            files=[
                file_entry(file_id(2 * number), f"made-up {number}.pdf"),
                file_entry(file_id(2 * number + 1), f"made-up {number}.xls"),
            ],
        )
        for number in range(1, count + 1)
    ]


def _run(store: Store) -> int:
    return store.begin_run("run", "1.2.3", NOW, types=TYPES).run_id


def _list(fake: FakeNzgd, store: Store, run_id: int) -> None:
    list_all(make_api(fake, store, FakeTime()), store, run_id, TYPES, _now)


def _listed_ids(store: Store, run_id: int) -> list[int]:
    return [listed.record_id for listed in store.listed_records(run_id)]


# The listing.


def test_120_records_are_listed_in_three_pages_and_an_empty_one(store: Store) -> None:
    rows = _rows(120)
    fake = FakeNzgd(rows)
    run_id = _run(store)

    _list(fake, store, run_id)

    assert [request.path for request in fake.requests] == [
        "/Investigation/$count",
        *["/Investigation"] * 4,
        "/Investigation/$count",
    ]
    assert fake.pages_asked() == [0, 50, 100, 120]
    assert list(store.listed_records(run_id)) == [
        parse_record(row, TYPES) for row in rows
    ]
    assert store.listed_count(run_id) == 120
    assert store.counts(run_id) == (120, 120)
    [(_, kind, _, _, words)] = store.events(run_id)
    assert kind == EVENT_LISTED
    assert "120" in words


def test_a_listing_stopped_after_page_2_goes_on_from_the_last_id(
    store: Store,
) -> None:
    fake = FakeNzgd(_rows(120))
    for n in range(4, 14):
        fake.fail(n)
    run_id = _run(store)

    with pytest.raises(SyncStop, match="10 failures in a row"):
        _list(fake, store, run_id)

    assert _listed_ids(store, run_id) == list(range(1, 101))
    assert store.counts(run_id) == (120, None)
    asked_before = len(fake.requests)

    _list(fake, store, run_id)

    again = fake.requests[asked_before:]
    assert [request.path for request in again] == [
        "/Investigation",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert fake.pages_asked() == [0, 50, *[100] * 10, 100, 120]
    assert _listed_ids(store, run_id) == list(range(1, 121))
    assert store.counts(run_id) == (120, 120)
    kinds = [kind for _, kind, _, _, _ in store.events(run_id)]
    assert kinds == [EVENT_RESUMED, EVENT_LISTED]


def test_a_count_before_that_the_run_has_is_kept(store: Store) -> None:
    fake = FakeNzgd(_rows(3))
    run_id = _run(store)
    store.set_counts(run_id, before=2)

    _list(fake, store, run_id)

    assert fake.pages_asked() == [0, 3]
    assert [request.path for request in fake.requests].count(
        "/Investigation/$count"
    ) == 1
    assert store.counts(run_id) == (2, 3)


@pytest.mark.parametrize(("before", "after"), [(b"120", b"121"), (b"121", b"120")])
def test_a_record_added_or_gone_between_the_counts_is_no_error(
    store: Store, before: bytes, after: bytes
) -> None:
    fake = FakeNzgd(_rows(120))
    fake.answer(1, 200, body=before)
    fake.answer(6, 200, body=after)
    run_id = _run(store)

    _list(fake, store, run_id)

    assert store.counts(run_id) == (int(before), int(after))
    assert store.listed_count(run_id) == 120


def test_a_listing_short_of_both_counts_stops(store: Store) -> None:
    fake = FakeNzgd(_rows(120))
    fake.answer(1, 200, body=b"122")
    fake.answer(6, 200, body=b"121")
    run_id = _run(store)

    with pytest.raises(ListingInDoubt, match="the listing is short") as raised:
        _list(fake, store, run_id)

    assert store.counts(run_id) == (122, 121)
    assert raised.value.note == (
        "the listing is short: 120 records listed; the API counted 122 before"
        " the listing and 121 after"
    )


def _replace(index: int, **changes: Any) -> Callable[[list[Any]], None]:
    def change(rows: list[Any]) -> None:
        rows[index] = {**rows[index], **changes}

    return change


def _remove(index: int, name: str) -> Callable[[list[Any]], None]:
    def change(rows: list[Any]) -> None:
        del rows[index][name]

    return change


def _change_entry(index: int, **changes: Any) -> Callable[[list[Any]], None]:
    def change(rows: list[Any]) -> None:
        files = list(rows[index]["Files"])
        files[1] = {**files[1], **changes}
        rows[index]["Files"] = files

    return change


def _remove_from_entry(index: int, name: str) -> Callable[[list[Any]], None]:
    def change(rows: list[Any]) -> None:
        del rows[index]["Files"][1][name]

    return change


def _set_entry(index: int, entry: object) -> Callable[[list[Any]], None]:
    def change(rows: list[Any]) -> None:
        rows[index]["Files"][1] = entry

    return change


def _swap(rows: list[Any]) -> None:
    rows[5], rows[6] = rows[6], rows[5]


def _twice(rows: list[Any]) -> None:
    rows[6] = rows[5]


def _start_at_the_one_asked_after(rows: list[Any]) -> None:
    rows.insert(0, record(50, "CPT"))
    rows.pop()


def _not_an_object(rows: list[Any]) -> None:
    rows[3] = [rows[3]]


# Record 60, of type CPT (60 % 3 == 0), stands at index 9 of page 2.
CPT_ROW = 9
SHAPES = {
    "a row that is not an object": _not_an_object,
    "a row without Id": _remove(4, "Id"),
    "an Id that is a text": _replace(4, Id="55"),
    "an Id that is a fraction": _replace(4, Id=55.5),
    "an Id that is a boolean": _replace(4, Id=True),
    "an Id of 0": _replace(0, Id=0),
    "a row without Type": _remove(4, "Type"),
    "a Type that is null": _replace(4, Type=None),
    "a Type that is empty": _replace(4, Type=""),
    "a Type that is a number": _replace(4, Type=5),
    "a row without Files": _remove(4, "Files"),
    "Files that are null": _replace(4, Files=None),
    "Files that are an object": _replace(4, Files={}),
    "a row without a catalog field": _remove(4, "Remarks"),
    "a catalog field that is an object": _replace(4, Remarks={"a": 1}),
    "a catalog field that is a list": _replace(4, ProjectId=[7]),
    "a catalog field that is not finite": _replace(4, FinalDepth=float("nan")),
    "ids not ascending": _swap,
    "an id twice": _twice,
    "an id not above the one asked after": _start_at_the_one_asked_after,
    "an entry that is not an object": _set_entry(CPT_ROW, "a.pdf"),
    "an entry without FileId": _remove_from_entry(CPT_ROW, "FileId"),
    "a FileId that is null": _change_entry(CPT_ROW, FileId=None),
    "a FileId that is empty": _change_entry(CPT_ROW, FileId=""),
    "a FileId that is a number": _change_entry(CPT_ROW, FileId=5),
    "an entry without FileName": _remove_from_entry(CPT_ROW, "FileName"),
    "a FileName that is null": _change_entry(CPT_ROW, FileName=None),
    "a FileName that is a number": _change_entry(CPT_ROW, FileName=5),
    "an OriginalFileName that is a number": _change_entry(CPT_ROW, OriginalFileName=5),
    "a FileSize that is a text": _change_entry(CPT_ROW, FileSize="12"),
    "a FileSize that is a fraction": _change_entry(CPT_ROW, FileSize=1.5),
    "a FileSize that is a boolean": _change_entry(CPT_ROW, FileSize=True),
    "a CreatedOn that is a number": _change_entry(CPT_ROW, CreatedOn=5),
    "a LastModifiedOn that is a list": _change_entry(CPT_ROW, LastModifiedOn=[]),
    "an IsDeleted that is a text": _change_entry(CPT_ROW, IsDeleted="no"),
}


@pytest.mark.parametrize("change", SHAPES.values(), ids=SHAPES.keys())
def test_a_page_of_another_shape_stops_with_nothing_of_it_stored(
    store: Store, change: Callable[[list[Any]], None]
) -> None:
    rows = _rows(120)
    page = json.loads(json.dumps(rows[50:100]))
    assert page[CPT_ROW]["Type"] == "CPT"
    change(page)
    fake = FakeNzgd(rows)
    fake.answer(3, 200, body=json.dumps({"value": page}).encode())
    run_id = _run(store)

    with pytest.raises(UnexpectedAnswer):
        _list(fake, store, run_id)

    assert _listed_ids(store, run_id) == list(range(1, 51))
    assert len(fake.requests) == 3


def test_a_message_of_another_shape_names_what_and_where(store: Store) -> None:
    rows = _rows(3)
    del rows[1]["Files"][0]["FileId"]

    with pytest.raises(UnexpectedAnswer) as raised:
        parse_record(rows[1], {"SCP"})

    assert str(raised.value) == (
        "record 2 of the listing: entry 0 of its Files has no FileId that is a"
        " text of at least one character"
    )


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (_remove(0, "Id"), "a row of the listing has no Id that is a whole number"),
        (_replace(0, Type=None), "record 1 of the listing: its Type"),
        (_remove(0, "EndDate"), "record 1 of the listing: it has no field EndDate"),
        (_replace(0, Files=None), "record 1 of the listing: its Files"),
    ],
)
def test_a_row_of_another_shape_is_named(
    change: Callable[[list[Any]], None], words: str
) -> None:
    rows = _rows(1)
    change(rows)

    with pytest.raises(UnexpectedAnswer, match=words):
        parse_record(rows[0], TYPES)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_a_field_that_is_not_a_finite_number_is_refused(value: float) -> None:
    with pytest.raises(UnexpectedAnswer, match="its field FinalDepth is not"):
        parse_record(record(1, FinalDepth=value), TYPES)


def test_a_row_that_is_not_an_object_is_refused() -> None:
    with pytest.raises(UnexpectedAnswer, match="a row of the listing is not an object"):
        parse_record([1], TYPES)  # ty: ignore[invalid-argument-type]


def test_a_page_whose_ids_do_not_ascend_is_named(store: Store) -> None:
    rows = _rows(60)
    fake = FakeNzgd(rows)
    fake.answer(3, 200, body=json.dumps({"value": [rows[51], rows[50]]}).encode())

    with pytest.raises(UnexpectedAnswer, match="the page after record 50"):
        _list(fake, store, _run(store))


# A record as listed.


def test_files_are_kept_only_for_the_configured_types() -> None:
    rows = _rows(3)

    listed = [parse_record(row, TYPES) for row in rows]

    assert [(found.type, len(found.files)) for found in listed] == [
        ("BH", 0),
        ("SCP", 2),
        ("CPT", 2),
    ]
    assert parse_record(rows[0], {"BH"}).files != ()


def test_the_26_fields_are_kept_as_listed() -> None:
    row = record(
        7,
        "SCP",
        GroundLevel=None,
        FinalDepth=12.25,
        EpsgCode=2193,
        HasReportedIssues=True,
        HasGroundImprovementConducted=False,
        Remarks='a text, with a comma and a "quote"',
    )

    listed = parse_record(row, TYPES)

    assert listed.record_id == 7
    assert listed.type == "SCP"
    assert list(listed.fields) == list(CATALOG_FIELDS)
    assert listed.fields == {name: row[name] for name in CATALOG_FIELDS}
    assert listed.fields["GroundLevel"] is None
    assert listed.fields["HasReportedIssues"] is True
    assert listed.fields["Remarks"] == 'a text, with a comma and a "quote"'
    assert "MadeUpExtra" not in listed.fields


def test_a_file_is_kept_as_listed() -> None:
    entry = file_entry(file_id(1), "a b.pdf", Id=4321, FileSize=0, IsDeleted=True)

    [listed] = parse_record(record(1, files=[entry]), TYPES).files

    assert listed == ListedFile(
        file_id=file_id(1),
        entry_id="4321",
        name="a b.pdf",
        original_name="original a b.pdf",
        size=0,
        created_on="2024-11-22T01:02:03.45+13:00",
        last_modified_on="2025-01-02T03:04:05.6+13:00",
        is_deleted=True,
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"Id": None}, {"entry_id": None}),
        ({"Id": ""}, {"entry_id": None}),
        ({"Id": "ab-12"}, {"entry_id": "ab-12"}),
        ({"Id": 0}, {"entry_id": "0"}),
        ({"IsDeleted": None}, {"is_deleted": False}),
        ({"FileSize": None}, {"size": None}),
        ({"OriginalFileName": None}, {"original_name": None}),
        ({"CreatedOn": None, "LastModifiedOn": None}, {"created_on": None}),
        ({"FileName": ""}, {"name": ""}),
    ],
)
def test_what_an_entry_may_lack(
    changes: dict[str, Any], expected: dict[str, Any]
) -> None:
    entry = file_entry(file_id(1), "a.pdf", **changes)

    [listed] = parse_record(record(1, files=[entry]), TYPES).files

    for name, value in expected.items():
        assert getattr(listed, name) == value


@pytest.mark.parametrize(
    "name", ["Id", "IsDeleted", "FileSize", "OriginalFileName", "CreatedOn"]
)
def test_an_entry_may_lack_a_field_other_than_its_id_and_name(name: str) -> None:
    entry = file_entry(file_id(1), "a.pdf")
    del entry[name]

    [listed] = parse_record(record(1, files=[entry]), TYPES).files

    assert listed.file_id == file_id(1)


def test_a_record_without_files_and_a_file_listed_twice() -> None:
    twice = [file_entry(file_id(1), "a.pdf"), file_entry(file_id(1), "b.pdf")]

    assert parse_record(record(1, files=[]), TYPES).files == ()
    assert [
        (listed.file_id, listed.name)
        for listed in parse_record(record(2, files=twice), TYPES).files
    ] == [(file_id(1), "a.pdf"), (file_id(1), "b.pdf")]


def test_a_record_is_listed_whatever_its_state(store: Store) -> None:
    fake = FakeNzgd([record(1, State="Draft", files=[]), record(2, "XYZ")])
    run_id = _run(store)

    _list(fake, store, run_id)

    assert list(store.listed_records(run_id)) == [
        ListedRecord(1, "CPT", parse_record(fake.records[0], TYPES).fields, ()),
        ListedRecord(2, "XYZ", parse_record(fake.records[1], TYPES).fields, ()),
    ]


def test_the_listing_says_how_far_it_has_come_every_100_pages(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="geotech_extract.sync")
    # 5,050 records: 101 full pages, then an empty one.
    fake = FakeNzgd([record(n, "BH") for n in range(1, 5051)])

    _list(fake, store, _run(store))

    assert fake.pages_asked()[-1] == 5050
    progress = [
        message for message in caplog.messages if message.startswith("listed so far")
    ]
    assert progress == ["listed so far: 5000 records of the 5050 counted"]


@pytest.mark.parametrize(
    "file_id_text",
    [" ab", "ab ", "a b", "a\tb", "a\nb", "a\rb", "a\x00b", "a\x7fb", "a\x85b", "a b"],
    ids=[
        "space before",
        "space after",
        "space within",
        "tab",
        "line feed",
        "carriage return",
        "NUL",
        "DEL",
        "next line",
        "line separator",
    ],
)
def test_a_file_id_a_plan_cannot_hold_is_refused(file_id_text: str) -> None:
    row = record(4, "CPT", files=[file_entry(file_id_text, "a.pdf")])

    with pytest.raises(UnexpectedAnswer) as raised:
        parse_record(row, TYPES)

    assert str(raised.value) == (
        "record 4 of the listing: entry 0 of its Files has a FileId that holds"
        " white space or a control character"
    )


# A lone surrogate (found by a review): JSON may carry half of a
# character as an escape (a text cut in the middle of an emoji, say), which
# json.loads keeps and the store cannot hold. The made-up API writes its answers
# with json.dumps, which escapes it so.

LONE = "\ud83d"
"""The first half of a character, alone."""


def test_a_lone_surrogate_in_a_listed_text_is_kept_as_the_replacement_character(
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = file_entry(
        file_id(1),
        f"log {LONE}.pdf",
        Id=f"ab{LONE}",
        OriginalFileName="\udc00 log.pdf",
        CreatedOn=f"2024-11-22T01:02:03.45{LONE}",
        LastModifiedOn=LONE,
    )
    row = record(1, Remarks=f"cut {LONE}", files=[entry])

    with caplog.at_level(logging.WARNING, logger="geotech_extract.sync.listing"):
        listed = parse_record(json.loads(json.dumps(row)), TYPES)

    assert listed.fields["Remarks"] == "cut �"
    assert listed.files == (
        ListedFile(
            file_id=file_id(1),
            entry_id="ab�",
            name="log �.pdf",
            original_name="� log.pdf",
            size=1234,
            created_on="2024-11-22T01:02:03.45�",
            last_modified_on="�",
            is_deleted=False,
        ),
    )
    place = "record 1 of the listing"
    entry_place = f"{place}: entry 0 of its Files"
    assert [record.getMessage() for record in caplog.records] == [
        f"{where}: its {name} holds a lone surrogate, half of a character, which"
        " cannot be stored: it is kept as U+FFFD, the character that stands for"
        " one that cannot be read"
        for where, name in [
            (place, "Remarks"),
            (entry_place, "FileName"),
            (entry_place, "Id"),
            (entry_place, "OriginalFileName"),
            (entry_place, "CreatedOn"),
            (entry_place, "LastModifiedOn"),
        ]
    ]


def test_a_nul_in_a_listed_text_is_kept_as_the_replacement_character(
    caplog: pytest.LogCaptureFixture,
) -> None:
    row = record(1, Remarks="one\x00two", files=[file_entry(file_id(1), "a.pdf")])

    with caplog.at_level(logging.WARNING, logger="geotech_extract.sync.listing"):
        listed = parse_record(json.loads(json.dumps(row)), TYPES)

    assert listed.fields["Remarks"] == "one\ufffdtwo"
    assert [entry.getMessage() for entry in caplog.records] == [
        (
            "record 1 of the listing: its Remarks holds a NUL character, which the"
            " reader of the record index cannot read past: it is kept as U+FFFD, the"
            " character that stands for one that cannot be read"
        )
    ]


def test_a_type_with_a_lone_surrogate_is_kept_so_and_is_no_configured_type() -> None:
    row = record(1, f"CPT{LONE}", files=[file_entry(file_id(1), "a.pdf")])

    listed = parse_record(json.loads(json.dumps(row)), TYPES)

    assert (listed.type, listed.files) == ("CPT�", ())


def test_a_page_with_lone_surrogates_in_its_texts_is_stored(store: Store) -> None:
    rows = [
        record(1, Remarks=f"cut {LONE}", files=[file_entry(file_id(1), f"{LONE}.pdf")]),
        record(2, files=[file_entry(file_id(2), "b.pdf")]),
    ]
    run_id = _run(store)

    _list(FakeNzgd(rows), store, run_id)

    first, second = store.listed_records(run_id)
    assert first.fields["Remarks"] == "cut �"
    assert [listed.name for listed in first.files] == ["�.pdf"]
    assert second.record_id == 2


def test_a_file_id_with_a_lone_surrogate_is_refused() -> None:
    row = record(4, "CPT", files=[file_entry(f"{file_id(1)}{LONE}", "a.pdf")])

    with pytest.raises(UnexpectedAnswer) as raised:
        parse_record(json.loads(json.dumps(row)), TYPES)

    assert str(raised.value) == (
        "record 4 of the listing: entry 0 of its Files has a FileId that holds a"
        " lone surrogate, half of a character, which the store cannot hold"
    )


# The listing at its ends.


def test_an_api_with_no_records_is_listed_in_one_empty_page(store: Store) -> None:
    fake = FakeNzgd([])
    run_id = _run(store)

    _list(fake, store, run_id)

    assert [request.path for request in fake.requests] == [
        "/Investigation/$count",
        "/Investigation",
        "/Investigation/$count",
    ]
    assert fake.pages_asked() == [0]
    assert store.listed_count(run_id) == 0
    assert store.counts(run_id) == (0, 0)
    [(_, kind, _, _, words)] = store.events(run_id)
    assert kind == EVENT_LISTED
    assert words.startswith("0 records listed")


def test_a_page_of_exactly_50_is_followed_by_an_empty_one(store: Store) -> None:
    rows = _rows(50)
    fake = FakeNzgd(rows)
    run_id = _run(store)

    _list(fake, store, run_id)

    assert fake.pages_asked() == [0, 50]
    assert _listed_ids(store, run_id) == list(range(1, 51))
    assert store.counts(run_id) == (50, 50)
