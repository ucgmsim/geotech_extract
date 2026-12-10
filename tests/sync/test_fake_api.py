# Tests of the fake API itself (tests/sync/fake_api.py): every test of the
# sync stands on it.

from tests.sync.fake_api import file_entry, file_id, record


def test_record_gives_an_entry_its_id_as_entity_key_only_where_it_has_none() -> None:
    first = file_entry(file_id(1), "a.pdf")
    second = {**file_entry(file_id(2), "b.pdf"), "EntityKey": 3}

    row = record(7, files=[first, second])

    assert [entry["EntityKey"] for entry in row["Files"]] == [7, 3]
    # The caller's entries are copied, not changed.
    assert first["EntityKey"] is None
    assert row["Files"][0] is not first
