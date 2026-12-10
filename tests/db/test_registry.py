"""Every reading gets an id once, and keeps it."""

import itertools
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from geotech_extract.db import assemble, schema, shape
from geotech_extract.db import registry as registry_module
from geotech_extract.db.registry import Reading, Registry, RegistryError

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "index.csv sha256:0", "{}"
)
RECORD = ("nzgd", "7", "2019-03-01T00:00:00Z")
OTHER_RECORD = ("nzgd", "8", "2019-03-02T00:00:00Z")


def _record(record: tuple[str, str, str] = RECORD) -> Reading:
    return Reading("record", record, ())


def _trace(
    file: str,
    sheet: str = "Sheet1",
    fingerprint: str = "f1",
    record: tuple[str, str, str] = RECORD,
) -> Reading:
    return Reading("cpt", record, (file, sheet, ""), fingerprint)


def _built(path: Path, build_id: str, *readings: Reading) -> list[int]:
    """Number readings of one kind in a build of their own, and keep it."""
    registry = Registry(path)
    ids = registry.number(list(readings), build_id)
    registry.commit()
    return ids


def test_the_first_ids_of_each_kind(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "ids.db")
    assert registry.number([_record()], "b1") == [10_000_001]
    assert registry.number([_trace("a.csv")], "b1") == [20_000_001]
    assert registry.number([Reading("borehole", RECORD, ("AGS",))], "b1") == [
        30_000_001
    ]
    assert registry.number(
        [Reading("velocity_profile", RECORD, ("a.xlsx", "S1", "4", "1"), "v")], "b1"
    ) == [40_000_001]


def test_ids_are_given_in_the_order_of_the_readings(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "ids.db")
    assert registry.number(
        [_trace("a.csv"), _trace("b.csv", fingerprint="f2")], "b1"
    ) == [
        20_000_001,
        20_000_002,
    ]


def test_a_reading_keeps_its_id_in_a_later_build(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    first = _built(path, "b1", _trace("a.csv"), _trace("b.csv", fingerprint="f2"))
    # The later build meets the readings in another order.
    later = _built(path, "b2", _trace("b.csv", fingerprint="f2"), _trace("a.csv"))
    assert later == first[::-1]


def test_a_reading_keeps_its_id_when_its_content_changes(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("a.csv", fingerprint="f1"))
    (later,) = _built(path, "b2", _trace("a.csv", fingerprint="f9"))
    assert later == first


def test_a_new_reading_takes_the_next_id_and_no_other_changes(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("a.csv"))
    later = _built(path, "b2", _trace("0.csv", fingerprint="f0"), _trace("a.csv"))
    assert later == [first + 1, first]


def test_a_reading_that_is_gone_is_retired_and_its_id_never_given_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    a, b = _built(path, "b1", _trace("a.csv"), _trace("b.csv", fingerprint="f2"))

    registry = Registry(path)
    registry.number([_record()], "b2")
    assert registry.number([_trace("a.csv")], "b2") == [a]
    retired = registry.retired("b2")
    registry.commit()
    assert [
        (kind, number, was, last, reason)
        for kind, number, _, was, last, reason in retired
    ] == [("cpt", b, "nzgd 7: b.csv | Sheet1", "b1", "reading not in this build")]

    (c,) = _built(path, "b3", _trace("c.csv", fingerprint="f3"))
    assert c not in (a, b)
    assert c == b + 1


def test_a_retired_reading_names_its_record_where_the_record_is_known(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    registry = Registry(path)
    (record_id,) = registry.number([_record()], "b1")
    registry.number([_trace("a.csv")], "b1")
    registry.commit()

    registry = Registry(path)
    registry.number([_record()], "b2")
    registry.number([], "b2")
    ((kind, _, of_record, _, _, _),) = registry.retired("b2")
    assert (kind, of_record) == ("cpt", record_id)


def test_a_reading_that_comes_back_takes_its_old_id(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("a.csv"))
    _built(path, "b2")
    (back,) = _built(path, "b3", _trace("a.csv"))
    assert back == first
    assert Registry(path).retired("b3") == []


def test_a_trace_under_a_new_file_name_with_the_same_content_keeps_its_id(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("CPT_7_Raw01.xlsx", fingerprint="same"))
    registry = Registry(path)
    (later,) = registry.number([_trace("SCP_7_396439.xlsx", fingerprint="same")], "b2")
    assert later == first
    assert registry.retired("b2") == []


def test_a_trace_under_a_new_name_with_other_content_is_a_new_reading(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("old.xlsx", fingerprint="one"))
    (later,) = _built(path, "b2", _trace("new.xlsx", fingerprint="two"))
    assert later == first + 1


def test_a_reading_still_there_does_not_give_its_id_to_a_copy_under_another_name(
    tmp_path: Path,
) -> None:
    # Two files of one record hold the same trace: two readings, two ids.
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("a.xlsx", fingerprint="same"))
    later = _built(
        path,
        "b2",
        _trace("a.xlsx", fingerprint="same"),
        _trace("b.xlsx", fingerprint="same"),
    )
    assert later == [first, first + 1]


def test_the_same_content_in_another_record_is_another_reading(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _trace("a.xlsx", fingerprint="same"))
    (later,) = _built(
        path, "b2", _trace("b.xlsx", fingerprint="same", record=OTHER_RECORD)
    )
    assert later == first + 1


def test_of_several_ids_of_one_content_a_renamed_reading_takes_the_lowest(
    tmp_path: Path,
) -> None:
    """Two copies of one sheet had two ids; both are gone, and a third copy comes.

    Rule 5 of docs/methods/the-ids.md: the id of a reading that is not in
    this build, of several the lowest.
    """
    path = tmp_path / "ids.db"
    copies = _built(
        path, "b1", _trace("a.csv", fingerprint="F"), _trace("b.csv", fingerprint="F")
    )
    assert copies == [20_000_001, 20_000_002]

    assert _built(path, "b2", _trace("c.csv", fingerprint="F")) == [20_000_001]


def test_a_pdf_reading_keeps_its_id_when_its_file_is_renamed_or_joined(
    tmp_path: Path,
) -> None:
    # A borehole reading is known by its record and the kind of its file: the
    # name of the file, which the source has changed before, is no part of it.
    path = tmp_path / "ids.db"
    pdf = Reading("borehole", RECORD, ("PDF",))
    ags = Reading("borehole", RECORD, ("AGS",))
    first = _built(path, "b1", ags, pdf)
    assert _built(path, "b2", pdf, ags) == first[::-1]


def test_a_reading_known_by_its_key_alone_never_takes_the_id_of_one_that_is_gone(
    tmp_path: Path,
) -> None:
    """A PDF reading that comes where an AGS reading was is another reading."""
    path = tmp_path / "ids.db"
    [ags] = _built(path, "b1", Reading("borehole", RECORD, ("AGS",)))

    [pdf] = _built(path, "b2", Reading("borehole", RECORD, ("PDF",)))

    assert pdf == ags + 1


def test_a_renamed_trace_is_under_its_new_name_in_the_file_of_the_registry(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    [first] = _built(path, "b1", _trace("old.csv"))
    assert _built(path, "b2", _trace("new.csv")) == [first]

    kept = [(row[1], row[5], row[8]) for row in Registry(path).rows()]

    assert kept == [(first, '["new.csv", "Sheet1", ""]', "b2")]
    assert _built(path, "b3", _trace("new.csv")) == [first]


def test_the_registry_says_which_ids_of_a_database_it_does_not_hold(
    tmp_path: Path,
) -> None:
    """A registry put back from before a build is behind the database."""
    path, database = tmp_path / "ids.db", tmp_path / "new.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    registry.number([_trace("a.csv"), _trace("b.csv", fingerprint="f2")], "b1")
    schema.create(database, shape.AS_EXTRACTED, BUILD)
    connection = sqlite3.connect(database)
    registry.copy_into(connection)
    connection.commit()
    connection.close()
    behind = Registry(tmp_path / "older.db")
    behind.number([_record()], "b0")
    behind.number([_trace("a.csv")], "b0")
    other = Registry(tmp_path / "other.db")
    other.number([_record()], "b0")
    other.number([_trace("b.csv", fingerprint="f2"), _trace("a.csv")], "b0")

    assert registry.standing(database) == registry_module.Standing(
        behind=[], ahead=[], disagreeing=[]
    )
    assert behind.standing(database) == registry_module.Standing(
        behind=[("cpt", 20_000_002)], ahead=[], disagreeing=[]
    )
    # The same ids given to other readings: neither is the database's.
    assert other.standing(database) == registry_module.Standing(
        behind=[], ahead=[], disagreeing=[("cpt", 20_000_001), ("cpt", 20_000_002)]
    )


def test_what_the_last_build_held_and_this_one_does_not_is_counted_by_kind(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", _trace("gone long ago.csv", fingerprint="f0"))
    registry = Registry(path)
    registry.number([_record()], "b2")
    registry.number(
        [
            _trace("a.csv"),
            _trace("b.csv", fingerprint="f2"),
            _trace("c.csv", fingerprint="f3"),
        ],
        "b2",
    )
    registry.commit()

    registry = Registry(path)
    registry.number([_record()], "b3")
    registry.number([_trace("a.csv"), _trace("new.csv", fingerprint="f9")], "b3")

    # Of the three traces of b2 two are gone; the one that went before b2
    # is not counted again, and the new one is not counted at all.
    assert registry.newly_retired("b3") == {"record": (0, 1), "cpt": (2, 3)}


def test_a_source_number_given_to_another_investigation_is_a_new_record(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _record(("nzgd", "230000", "2024-10-17T00:00:00Z")))
    registry = Registry(path)
    (second,) = registry.number(
        [_record(("nzgd", "230000", "2026-03-01T00:00:00Z"))], "b2"
    )
    assert second == first + 1
    assert registry.retired("b2") == [
        ("record", first, first, "nzgd 230000", "b1", "record superseded at the source")
    ]


def test_a_record_that_is_gone_and_not_replaced_is_a_reading_not_in_the_build(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    (first,) = _built(path, "b1", _record())
    registry = Registry(path)
    registry.number([_record(OTHER_RECORD)], "b2")
    assert registry.retired("b2") == [
        ("record", first, first, "nzgd 7", "b1", "reading not in this build")
    ]


def test_two_readings_with_one_key_stop_the_build(tmp_path: Path) -> None:
    from geotech_extract.db import assemble

    registry = Registry(tmp_path / "ids.db")
    with pytest.raises(RegistryError, match=r"a\.csv") as raised:
        registry.number([_trace("a.csv"), _trace("a.csv", fingerprint="f2")], "b1")
    # No registry made again mends it.
    assert not isinstance(
        raised.value, getattr(assemble, "RestorableRegistryError", ())
    )


def test_a_kind_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "ids.db")
    with pytest.raises(RegistryError, match="kind"):
        registry.number([Reading("spt", RECORD, ("a",))], "b1")


def test_a_kind_that_outgrows_its_range_stops_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shape, "ID_SPAN", 2)
    registry = Registry(tmp_path / "ids.db")
    registry.number([_trace("a.csv"), _trace("b.csv", fingerprint="f2")], "b1")
    with pytest.raises(RegistryError, match="cpt"):
        registry.number(
            [
                _trace("a.csv"),
                _trace("b.csv", fingerprint="f2"),
                _trace("c.csv", fingerprint="f3"),
            ],
            "b2",
        )


def test_nothing_is_kept_of_a_build_that_is_not_committed(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", _trace("a.csv"))
    before = Registry(path).rows()

    registry = Registry(path)
    registry.number([_trace("b.csv", fingerprint="f2")], "b2")
    registry.retired("b2")

    assert Registry(path).rows() == before


def test_the_rows_say_what_each_id_was_given_to(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", _trace("a.csv"))
    registry = Registry(path)
    registry.number([_record()], "b2")
    registry.number([_trace("a.csv", fingerprint="f9")], "b2")
    registry.commit()
    assert Registry(path).rows() == [
        (
            "cpt",
            20_000_001,
            "nzgd",
            "7",
            "2019-03-01T00:00:00Z",
            '["a.csv", "Sheet1", ""]',
            "f9",
            "b1",
            "b2",
        ),
        (
            "record",
            10_000_001,
            "nzgd",
            "7",
            "2019-03-01T00:00:00Z",
            "[]",
            None,
            "b2",
            "b2",
        ),
    ]


def test_a_registry_restored_from_a_database_equals_the_one_copied_into_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", _trace("a.csv"), _trace("b.csv", fingerprint="f2"))
    registry = Registry(path)
    registry.number([_record()], "b2")
    registry.number([_trace("a.csv")], "b2")
    registry.commit()

    database = tmp_path / "as_extracted.db"
    schema.create(
        database,
        shape.AS_EXTRACTED,
        schema.BuildInfo(
            "b2", "0.9.0", "abc", "2026-11-26T00:00:00Z", "c sha256:0", "{}"
        ),
    )
    connection = sqlite3.connect(database)
    with connection:
        registry.copy_into(connection)
    connection.close()

    restored = Registry.restore(tmp_path / "restored.db", database)
    assert restored.rows() == registry.rows()
    # The retired reading's id is not given again by the restored registry.
    (new,) = restored.number([_trace("c.csv", fingerprint="f3")], "b3")
    assert new == 20_000_003


def test_a_registry_is_not_restored_over_one_that_is_there(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", _trace("a.csv"))
    with pytest.raises(FileExistsError):
        Registry.restore(path, tmp_path / "as_extracted.db")


def test_numbering_many_readings_does_not_search_the_registry_for_each(
    tmp_path: Path,
) -> None:
    # A mirror holds some hundred thousand readings: the work of numbering
    # them must grow with their number, not with its square.
    readings = [
        _trace(
            f"{number}.csv", fingerprint=f"f{number}", record=("nzgd", str(number), "")
        )
        for number in range(20_000)
    ]
    registry = Registry(tmp_path / "ids.db")
    # The time this process itself worked, not the time on the clock: on a
    # busy machine the clock also counts the waiting for other programs, and
    # the test then failed with nothing wrong. Measured in December 2026:
    # the two calls take about 0.1 s of work, and about 14 s where the
    # registry is searched for each reading. With 5,000 readings, as the
    # test first had, such a search took 0.7 s and passed.
    started = time.process_time()
    first = registry.number(readings, "b1")
    again = registry.number(readings, "b2")
    assert time.process_time() - started < 1.0
    assert again == first == list(range(20_000_001, 20_020_001))


def test_the_entries_are_read_from_the_registry_and_from_a_copy_in_a_database(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    no_time = ("nzgd", "9", "")
    _built(path, "b1", _record(), _record(no_time), _trace("a.xlsx", fingerprint=""))
    database = tmp_path / "as_extracted.db"
    schema.create(database, shape.AS_EXTRACTED, BUILD)
    connection = sqlite3.connect(database)
    Registry(path).copy_into(connection)
    connection.commit()
    connection.close()

    entries = registry_module._entries_in(path, read_only=False)

    # In the order of the table, which the registry writes by kind and id.
    assert [(entry.kind, entry.id) for entry in entries] == [
        ("cpt", 20_000_001),
        ("record", 10_000_001),
        ("record", 10_000_002),
    ]
    # Nothing in the table is empty text in the entry; the key is a tuple.
    assert entries[2].record == no_time
    assert (entries[0].key, entries[0].fingerprint) == (("a.xlsx", "Sheet1", ""), "")
    assert entries[0].identity == ("cpt", RECORD, ("a.xlsx", "Sheet1", ""))
    assert registry_module._entries_in(database, read_only=True) == entries


def test_a_database_is_read_only_and_never_made_where_it_is_not(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "not_there.db"

    with pytest.raises(sqlite3.OperationalError):
        registry_module._entries_in(missing, read_only=True)

    assert not missing.exists()


def _a_database_of(registry: Registry, path: Path) -> Path:
    """Write a database that holds a copy of a registry as it stands."""
    schema.create(path, shape.AS_EXTRACTED, BUILD)
    connection = sqlite3.connect(path)
    registry.copy_into(connection)
    connection.commit()
    connection.close()
    return path


def test_a_registry_that_a_later_build_renamed_a_reading_in_is_ahead_not_behind(
    tmp_path: Path,
) -> None:
    """A build elsewhere with the shared registry, after this database's."""
    path = tmp_path / "ids.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    [first] = registry.number([_trace("a.csv")], "b1")
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    registry.commit()
    registry = Registry(path)
    registry.number([_record()], "b2")
    assert registry.number([_trace("renamed.csv")], "b2") == [first]
    registry.commit()

    standing = Registry(path).standing(database)

    assert standing == registry_module.Standing(
        behind=[], ahead=[("cpt", first)], disagreeing=[]
    )


def test_a_registry_that_holds_ids_the_database_does_not_is_ahead(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    registry.number([_trace("a.csv")], "b1")
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    registry.commit()
    registry = Registry(path)
    registry.number([_record()], "b2")
    [_, new] = registry.number(
        [_trace("a.csv"), _trace("b.csv", fingerprint="f2")], "b2"
    )
    registry.commit()

    assert Registry(path).standing(database) == registry_module.Standing(
        behind=[], ahead=[("cpt", new)], disagreeing=[]
    )


def test_a_registry_put_back_from_before_a_build_is_behind_the_database(
    tmp_path: Path,
) -> None:
    """It lacks the id the build gave, and knows a renamed reading by its old name."""
    path, older = tmp_path / "ids.db", tmp_path / "older.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    [first] = registry.number([_trace("a.csv")], "b1")
    registry.commit()
    shutil.copy(path, older)
    registry = Registry(path)
    registry.number([_record()], "b2")
    [_, new] = registry.number(
        [_trace("renamed.csv"), _trace("b.csv", fingerprint="f2")], "b2"
    )
    database = _a_database_of(registry, tmp_path / "as_extracted.db")

    assert Registry(older).standing(database) == registry_module.Standing(
        behind=[("cpt", first), ("cpt", new)], ahead=[], disagreeing=[]
    )


def test_a_registry_that_gives_the_ids_of_a_database_to_other_readings_disagrees(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    registry.number([_trace("a.csv"), _trace("b.csv", fingerprint="f2")], "b1")
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    other = Registry(tmp_path / "other.db")
    other.number([_record(OTHER_RECORD), _record()], "b0")
    other.number([_trace("b.csv", fingerprint="f2"), _trace("a.csv")], "b0")

    standing = other.standing(database)

    assert standing.behind == []
    assert standing.disagreeing == [
        ("cpt", 20_000_001),
        ("cpt", 20_000_002),
        ("record", 10_000_001),
    ]


def _records(numbers: range) -> list[Reading]:
    return [
        Reading("record", ("nzgd", str(number), "2019-01-01T00:00:00Z"), ())
        for number in numbers
    ]


def test_the_last_build_is_the_latest_also_after_it_retired_more_than_it_holds(
    tmp_path: Path,
) -> None:
    """b2 let nine of ten records go, as a build may when told; b3 holds what b2 did."""
    path = tmp_path / "ids.db"
    _built(path, "b1", *_records(range(10)))
    registry = Registry(path)
    registry.number(_records(range(9, 12)), "b2")
    assert registry.newly_retired("b2") == {"record": (9, 10)}
    registry.commit()

    registry = Registry(path)
    registry.number(_records(range(9, 12)), "b3")

    assert registry.newly_retired("b3") == {"record": (0, 3)}


def test_the_last_build_is_the_latest_where_two_builds_last_held_as_many_ids(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    _built(path, "2026-12-01T00:00:00Z-aaaaaaa", *_records(range(3)))
    _built(path, "2026-12-02T00:00:00Z-bbbbbbb", *_records(range(3, 6)))

    registry = Registry(path)
    registry.number(_records(range(3, 6)), "2026-12-03T00:00:00Z-ccccccc")

    assert registry.newly_retired("2026-12-03T00:00:00Z-ccccccc") == {"record": (0, 3)}


@pytest.mark.parametrize(
    ("of_the_database", "of_the_other"),
    [
        ("2026-12-02T00:00:00Z-aaaaaaa", "2026-12-03T00:00:00Z-aaaaaaa"),
        ("2026-12-03T00:00:00Z-aaaaaaa", "2026-12-02T00:00:00Z-aaaaaaa"),
    ],
)
def test_an_id_given_twice_to_two_keys_of_one_record_disagrees_whenever_given(
    tmp_path: Path, of_the_database: str, of_the_other: str
) -> None:
    """Two lineages of one registry each gave the next id to a new file.

    The database's build gave it to b.csv; the registry's, later or
    earlier, to c.csv, a key it holds and the database does not. A
    renamed reading keeps the build that gave its id; this one does not.
    """
    path = tmp_path / "ids.db"
    _built(path, "2026-12-01T00:00:00Z-aaaaaaa", _record(), _trace("a.csv"))
    shutil.copy(path, tmp_path / "the other.db")
    registry = Registry(path)
    [_, _, given] = registry.number(
        [_record(), _trace("a.csv"), _trace("b.csv", fingerprint="f2")],
        of_the_database,
    )
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    other = tmp_path / "the other.db"
    [_, again] = _built(
        other,
        of_the_other,
        _record(),
        _trace("a.csv"),
        _trace("c.csv", fingerprint="f3"),
    )[1:]
    assert again == given

    assert Registry(other).standing(database) == registry_module.Standing(
        behind=[], ahead=[], disagreeing=[("cpt", given)]
    )


def test_a_reading_renamed_twice_and_back_is_ahead_of_the_database(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    registry = Registry(path)
    registry.number([_record()], "2026-12-01T00:00:00Z-aaaaaaa")
    [first] = registry.number([_trace("a.csv")], "2026-12-01T00:00:00Z-aaaaaaa")
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    registry.commit()
    for day, name in ((2, "b.csv"), (3, "c.csv")):
        assert _built(
            path, f"2026-12-0{day}T00:00:00Z-aaaaaaa", _record(), _trace(name)
        )[1:] == [first]
        assert Registry(path).standing(database) == registry_module.Standing(
            behind=[], ahead=[("cpt", first)], disagreeing=[]
        )
    _built(path, "2026-12-04T00:00:00Z-aaaaaaa", _record(), _trace("a.csv"))
    assert Registry(path).standing(database) == registry_module.Standing(
        behind=[], ahead=[], disagreeing=[]
    )


def test_a_reading_renamed_since_and_its_name_given_again_is_told_apart(
    tmp_path: Path,
) -> None:
    """The registry used rightly: a.csv renamed b.csv by b2, a new a.csv in b3."""
    path = tmp_path / "ids.db"
    registry = Registry(path)
    registry.number([_record()], "b1")
    [first] = registry.number([_trace("a.csv")], "b1")
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    registry.commit()
    _built(path, "b2", _record(), _trace("b.csv"))
    _built(path, "b3", _record(), _trace("b.csv"), _trace("a.csv", fingerprint="f9"))

    standing = Registry(path).standing(database)

    assert standing.disagreeing == [("cpt", first)]
    assert standing.renamed_and_name_given_again == [("cpt", first)]


def test_an_id_given_twice_has_not_the_signature_of_a_rename(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    _built(path, "2026-12-01T00:00:00Z-aaaaaaa", _record(), _trace("a.csv"))
    shutil.copy(path, tmp_path / "the other.db")
    registry = Registry(path)
    registry.number(
        [_record(), _trace("a.csv"), _trace("b.csv", fingerprint="f2")],
        "2026-12-02T00:00:00Z-aaaaaaa",
    )
    database = _a_database_of(registry, tmp_path / "as_extracted.db")
    _built(
        tmp_path / "the other.db",
        "2026-12-03T00:00:00Z-aaaaaaa",
        _record(),
        _trace("a.csv"),
        _trace("c.csv", fingerprint="f3"),
    )

    standing = Registry(tmp_path / "the other.db").standing(database)

    assert standing.disagreeing == [("cpt", 20_000_002)]
    assert standing.renamed_and_name_given_again == []


# How the registry stands to one id of a database, for every combination of
# what the registry holds. The database's build, b2, gave the id 20_000_001
# to the trace a.csv of a record, and b5 last held it. The registry may know
# that reading ("known": under no id, under this id, or under another id,
# 20_000_002) and may hold the id 20_000_001 for a reading ("given"): of the
# same record or another, under the same key or another, given by the same
# build or another, and last held by a build before b5, by b5, or by a later
# one. A "-" is where the registry does not hold the id. In the last row it
# holds the number 20_000_001 under another kind, as only a registry made by
# hand could ("another kind": a record's id, which is ahead). The last column
# says where the id is counted. The id 20_000_002, under which the registry
# knows the reading, is ahead as well: the database does not hold it.
_EVERY_STANDING = [
    # known,       record,  key,     first,   last,      counted
    ("none",       "-",     "-",     "-",     "-",       "behind"),
    ("none",       "same",  "other", "same",  "earlier", "behind"),
    ("none",       "same",  "other", "same",  "same",    "disagreeing"),
    ("none",       "same",  "other", "same",  "later",   "ahead"),
    ("none",       "same",  "other", "other", "earlier", "disagreeing"),
    ("none",       "same",  "other", "other", "same",    "disagreeing"),
    ("none",       "same",  "other", "other", "later",   "disagreeing"),
    ("none",       "other", "same",  "same",  "earlier", "disagreeing"),
    ("none",       "other", "same",  "same",  "same",    "disagreeing"),
    ("none",       "other", "same",  "same",  "later",   "disagreeing"),
    ("none",       "other", "same",  "other", "earlier", "disagreeing"),
    ("none",       "other", "same",  "other", "same",    "disagreeing"),
    ("none",       "other", "same",  "other", "later",   "disagreeing"),
    ("none",       "other", "other", "same",  "earlier", "disagreeing"),
    ("none",       "other", "other", "same",  "same",    "disagreeing"),
    ("none",       "other", "other", "same",  "later",   "disagreeing"),
    ("none",       "other", "other", "other", "earlier", "disagreeing"),
    ("none",       "other", "other", "other", "same",    "disagreeing"),
    ("none",       "other", "other", "other", "later",   "disagreeing"),
    ("this id",    "same",  "same",  "same",  "earlier", "nowhere"),
    ("this id",    "same",  "same",  "same",  "same",    "nowhere"),
    ("this id",    "same",  "same",  "same",  "later",   "nowhere"),
    ("this id",    "same",  "same",  "other", "earlier", "nowhere"),
    ("this id",    "same",  "same",  "other", "same",    "nowhere"),
    ("this id",    "same",  "same",  "other", "later",   "nowhere"),
    ("another id", "-",     "-",     "-",     "-",       "disagreeing"),
    ("another id", "same",  "other", "same",  "earlier", "disagreeing"),
    ("another id", "same",  "other", "same",  "same",    "disagreeing"),
    ("another id", "same",  "other", "same",  "later",   "disagreeing, renamed"),
    ("another id", "same",  "other", "other", "earlier", "disagreeing"),
    ("another id", "same",  "other", "other", "same",    "disagreeing"),
    ("another id", "same",  "other", "other", "later",   "disagreeing"),
    ("another id", "other", "same",  "same",  "earlier", "disagreeing"),
    ("another id", "other", "same",  "same",  "same",    "disagreeing"),
    ("another id", "other", "same",  "same",  "later",   "disagreeing"),
    ("another id", "other", "same",  "other", "earlier", "disagreeing"),
    ("another id", "other", "same",  "other", "same",    "disagreeing"),
    ("another id", "other", "same",  "other", "later",   "disagreeing"),
    ("another id", "other", "other", "same",  "earlier", "disagreeing"),
    ("another id", "other", "other", "same",  "same",    "disagreeing"),
    ("another id", "other", "other", "same",  "later",   "disagreeing"),
    ("another id", "other", "other", "other", "earlier", "disagreeing"),
    ("another id", "other", "other", "other", "same",    "disagreeing"),
    ("another id", "other", "other", "other", "later",   "disagreeing"),
    ("none",       "another kind", "-", "same", "same",   "behind"),
]  # fmt: skip


def test_the_table_of_standings_holds_every_combination_once() -> None:
    """Every combination is in the table, once, but those that cannot be.

    The registry knows each reading under one id at most: where it holds
    the id for the same record and key, it knows the reading under this id.
    """
    every = []
    for first in ("same", "other"):
        for last in ("earlier", "same", "later"):
            every.append(("this id", "same", "same", first, last))
    for known in ("none", "another id"):
        every.append((known, "-", "-", "-", "-"))
        for record, key, first, last in itertools.product(
            ("same", "other"),
            ("same", "other"),
            ("same", "other"),
            ("earlier", "same", "later"),
        ):
            if (record, key) != ("same", "same"):
                every.append((known, record, key, first, last))
    # And the number of the id held under another kind: a record's id.
    every.append(("none", "another kind", "-", "same", "same"))

    assert sorted(case[:5] for case in _EVERY_STANDING) == sorted(every)


@pytest.mark.parametrize(
    ("known", "record", "key", "first", "last", "counted"), _EVERY_STANDING
)
def test_how_the_registry_stands_to_an_id_of_a_database_in_every_case(
    tmp_path: Path,
    known: str,
    record: str,
    key: str,
    first: str,
    last: str,
    counted: str,
) -> None:
    the_id, other_id = ("cpt", 20_000_001), ("cpt", 20_000_002)
    a_csv, b_csv = ("a.csv", "Sheet1", ""), ("b.csv", "Sheet1", "")
    in_the_database = [
        registry_module._Entry("cpt", 20_000_001, RECORD, a_csv, "f1", "b2", "b5")
    ]
    in_the_registry = []
    if known == "another id":
        in_the_registry.append(
            registry_module._Entry("cpt", 20_000_002, RECORD, a_csv, "f1", "b2", "b5")
        )
    if record == "another kind":
        in_the_registry.append(
            registry_module._Entry("record", 20_000_001, RECORD, (), "", "b2", "b5")
        )
    elif record != "-":
        in_the_registry.append(
            registry_module._Entry(
                "cpt",
                20_000_001,
                RECORD if record == "same" else OTHER_RECORD,
                a_csv if key == "same" else b_csv,
                "f1",
                "b2" if first == "same" else "b1",
                {"earlier": "b4", "same": "b5", "later": "b6"}[last],
            )
        )
    # The registry's file, and the database: the registry reads only its
    # table id_registry, so the database is that table alone.
    path, database = tmp_path / "ids.db", tmp_path / "as_extracted.db"
    for file, entries in ((path, in_the_registry), (database, in_the_database)):
        connection = sqlite3.connect(file)
        connection.execute(registry_module._CREATE)
        connection.executemany(
            registry_module._INSERT, [entry.row() for entry in entries]
        )
        connection.commit()
        connection.close()

    ahead = [the_id] if counted == "ahead" else []
    if known == "another id":
        ahead.append(other_id)
    if record == "another kind":
        ahead.append(("record", 20_000_001))
    assert Registry(path).standing(database) == registry_module.Standing(
        behind=[the_id] if counted == "behind" else [],
        ahead=ahead,
        disagreeing=[the_id] if counted.startswith("disagreeing") else [],
        renamed_and_name_given_again=(
            [the_id] if counted == "disagreeing, renamed" else []
        ),
    )


def test_the_last_build_is_the_one_known_to_be_after_the_others_whatever_the_clock(
    tmp_path: Path,
) -> None:
    """G1: A gave 100 ids at 10:00; B, its clock set back to 05:00, held 96 of them.

    B last held ids that A gave, so B came after A. C holds the 4 that B
    let go and 4 of B's 96: it would retire 92 of the 96 that B held.
    """
    path = tmp_path / "ids.db"
    _built(path, "2026-12-01T10:00:00Z-aaaaaaa", *_records(range(100)))
    _built(path, "2026-12-01T05:00:00Z-aaaaaaa", *_records(range(4, 100)))

    registry = Registry(path)
    registry.number(_records(range(8)), "2026-12-01T11:00:00Z-aaaaaaa")

    assert registry.newly_retired("2026-12-01T11:00:00Z-aaaaaaa") == {
        "record": (92, 96)
    }


def test_a_build_whose_clock_was_set_back_counts_what_the_last_build_held_as_gone(
    tmp_path: Path,
) -> None:
    """Ten traces were last held by a build of 5 December; a build named for 1 December holds none.

    Its clock was set back, so its id is the earlier. All ten are gone all
    the same, and the mass retirement is refused.
    """
    path = tmp_path / "ids.db"
    _built(
        path,
        "2026-12-05T00:00:00Z-aaaaaaa",
        *[_trace(f"{n}.csv", fingerprint=f"f{n}") for n in range(10)],
    )

    registry = Registry(path)
    registry.number([_record()], "2026-12-01T00:00:00Z-bbbbbbb")

    assert registry.newly_retired("2026-12-01T00:00:00Z-bbbbbbb") == {"cpt": (10, 10)}
    with pytest.raises(
        assemble.MassRetirementError, match="retire 10 of the 10 ids of kind cpt"
    ):
        assemble._refuse_a_mass_retirement(
            registry, "2026-12-01T00:00:00Z-bbbbbbb", assemble.MOST_RETIRED_SHARE
        )


def test_the_last_build_of_a_registry_of_one_build_is_that_build(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ids.db"
    _built(path, "b1", *_records(range(10)))

    registry = Registry(path)
    registry.number(_records(range(5)), "b2")

    assert registry.newly_retired("b2") == {"record": (5, 10)}


def test_an_order_of_builds_that_goes_round_falls_back_to_the_clock(
    tmp_path: Path,
) -> None:
    """A gave an id that B last held, and B one that A last held: no order.

    Only a registry edited by hand, or two copies made one, can hold it.
    The latest build by its id, as the clock gives it, is taken; nothing
    loops, and what the clock refuses is refused.
    """
    path = tmp_path / "ids.db"
    early, late = "2026-12-01T00:00:00Z-aaaaaaa", "2026-12-02T00:00:00Z-aaaaaaa"
    rows = [
        ("record", 10_000_001 + n, "nzgd", str(n), "2019-01-01T00:00:00Z", "[]", None,
         early if n % 2 else late, late if n % 2 else early)
        for n in range(20)
    ]  # fmt: skip
    connection = sqlite3.connect(path)
    connection.execute(registry_module._CREATE)
    connection.executemany(registry_module._INSERT, rows)
    connection.commit()
    connection.close()

    registry = Registry(path)
    registry.number([], "2026-12-03T00:00:00Z-aaaaaaa")

    # The ten ids last held by the latest build by the clock are all let go.
    assert registry.newly_retired("2026-12-03T00:00:00Z-aaaaaaa") == {
        "record": (10, 10)
    }


def test_an_order_that_goes_round_anywhere_is_not_used_at_all(tmp_path: Path) -> None:
    """A and B each known before the other; C, apart, has the earliest clock.

    Taking the builds that no other is known to follow would leave C alone
    and pass a build that holds C's 2 ids and lets go of A's and B's 100. With
    any cycle the clock decides over all builds, as before: the last is B.
    """
    a, b, c = (
        "2026-12-05T00:00:00Z-aaaaaaa",
        "2026-12-06T00:00:00Z-aaaaaaa",
        "2026-12-01T00:00:00Z-aaaaaaa",
    )
    rows = [
        *((n, a, a) for n in range(1, 50)),
        *((n, b, b) for n in range(50, 100)),
        (100, a, b),
        (101, b, a),
        (200, c, c),
        (201, c, c),
    ]
    path = tmp_path / "ids.db"
    connection = sqlite3.connect(path)
    connection.execute(registry_module._CREATE)
    connection.executemany(
        registry_module._INSERT,
        [
            ("record", 10_000_000 + n, "nzgd", str(n), None, "[]", None, first, last)
            for n, first, last in rows
        ],
    )
    connection.commit()
    connection.close()

    registry = Registry(path)
    registry.number(
        [Reading("record", ("nzgd", str(n), ""), ()) for n in (200, 201)],
        "2026-12-09T00:00:00Z-aaaaaaa",
    )

    assert registry.newly_retired("2026-12-09T00:00:00Z-aaaaaaa") == {
        "record": (51, 51)
    }
