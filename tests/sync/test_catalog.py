import csv
import gzip
from pathlib import Path

import pytest

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.sync import model
from geotech_extract.sync.catalog import write_catalog
from geotech_extract.sync.store import Store
from tests.sync.prepared import add_known_record, listed_record


def _fields(record_id: int, **changes: object) -> dict[str, object]:
    return {**listed_record(record_id).fields, **changes}


def _read(path: Path) -> list[dict[str, str]]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


@pytest.fixture
def store(tmp_path: Path):
    with Store(tmp_path / "sync.sqlite") as opened:
        yield opened


def test_the_header_is_the_26_fields_and_the_rows_are_in_id_order(
    store: Store, tmp_path: Path
) -> None:
    for record_id in (30, 10, 20):
        add_known_record(store, record_id)
    path = tmp_path / "catalog.csv.gz"
    assert write_catalog(store, path) == 3
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        assert next(csv.reader(file)) == list(CATALOG_FIELDS)
    assert CATALOG_FIELDS[0] == "Id"
    assert [row["Id"] for row in _read(path)] == ["10", "20", "30"]


def test_a_record_not_listed_has_the_state_no_longer_in_nzgd(
    store: Store, tmp_path: Path
) -> None:
    add_known_record(store, 1, fields=_fields(1, State="Published"))
    add_known_record(
        store, 2, fields=_fields(2, State="Published"), status=model.NOT_LISTED
    )
    add_known_record(store, 3, fields=_fields(3, State="Withdrawn"))
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    assert [row["State"] for row in _read(path)] == [
        "Published",
        "no_longer_in_nzgd",
        "Withdrawn",
    ]


def test_values_are_written_as_listed(store: Store, tmp_path: Path) -> None:
    add_known_record(
        store,
        1,
        fields=_fields(
            1,
            Remarks=None,
            HasReportedIssues=True,
            HasGroundImprovementConducted=False,
            FinalDepth=12.5,
            GroundLevel=3.0,
            Latitude=0.1,
            EpsgCode=2193,
            LocationDescription='a, "b"\nc',
        ),
    )
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    (row,) = _read(path)
    assert row["Remarks"] == ""
    assert row["HasReportedIssues"] == "True"
    assert row["HasGroundImprovementConducted"] == "False"
    assert row["FinalDepth"] == "12.5"
    assert row["GroundLevel"] == "3.0"
    assert row["Latitude"] == "0.1"
    assert row["EpsgCode"] == "2193"
    assert row["LocationDescription"] == 'a, "b"\nc'
    content = gzip.decompress(path.read_bytes())
    assert content.endswith(b"\n")
    assert b"\r" not in content


@pytest.mark.parametrize("value", [["a"], {"a": 1}])
def test_a_value_that_cannot_be_written_names_the_record_and_field(
    store: Store, tmp_path: Path, value: object
) -> None:
    add_known_record(store, 1)
    add_known_record(store, 7, fields=_fields(7, Remarks=value))
    with pytest.raises(ValueError, match=r"record 7.*Remarks"):
        write_catalog(store, tmp_path / "catalog.csv.gz")


def test_two_writes_of_the_same_content_give_the_same_bytes(
    store: Store, tmp_path: Path
) -> None:
    add_known_record(store, 1)
    add_known_record(store, 2, status=model.NOT_LISTED)
    first = tmp_path / "a" / "catalog.csv.gz"
    second = tmp_path / "b" / "other.csv.gz"
    first.parent.mkdir()
    second.parent.mkdir()
    write_catalog(store, first)
    write_catalog(store, second)
    assert first.read_bytes() == second.read_bytes()


def test_an_existing_catalog_is_replaced_only_by_a_complete_one(
    store: Store, tmp_path: Path
) -> None:
    add_known_record(store, 1)
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    old = path.read_bytes()
    add_known_record(store, 2, fields=_fields(2, Remarks=["x"]))
    with pytest.raises(ValueError, match="record 2"):
        write_catalog(store, path)
    assert path.read_bytes() == old
    assert not list(tmp_path.glob("*.part"))
    add_known_record(store, 3)
    store.connection_for_tests.execute("DELETE FROM record WHERE record_id = 2")
    assert write_catalog(store, path) == 2
    assert path.read_bytes() != old


def test_gex_index_reads_the_catalog_as_it_was_listed(
    store: Store, tmp_path: Path
) -> None:
    pytest.importorskip("pandas")
    load_catalog = pytest.importorskip("geotech_extract.context.build").load_catalog
    add_known_record(
        store,
        5,
        fields=_fields(
            5,
            Remarks=None,
            HasReportedIssues=True,
            HasGroundImprovementConducted=False,
            FinalDepth=12.5,
            EpsgCode=2193,
            LocationDescription='a, "b"\nc',
        ),
    )
    add_known_record(store, 6, status=model.NOT_LISTED)
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    frame = load_catalog(path)
    assert list(frame.columns)[:3] == ["nzgd_id", "State", "InvestigationId"]
    row = frame.set_index("nzgd_id").loc[5]
    assert row["Remarks"] != row["Remarks"]
    assert row["HasReportedIssues"] == True
    assert row["FinalDepth"] == 12.5
    assert row["EpsgCode"] == 2193
    assert row["LocationDescription"] == 'a, "b"\nc'
    assert frame.set_index("nzgd_id").loc[6, "State"] == "no_longer_in_nzgd"


def test_a_nul_in_a_listed_text_comes_back_whole_from_the_record_index_reader(
    store: Store, tmp_path: Path
) -> None:
    pytest.importorskip("pandas")
    load_catalog = pytest.importorskip("geotech_extract.context.build").load_catalog
    # The text as the listing stores it: parse_record has replaced the NUL.
    stored = listed_record(5, Remarks="one\x00two").fields
    add_known_record(store, 5, fields=stored)
    path = tmp_path / "catalog.csv.gz"
    write_catalog(store, path)
    frame = load_catalog(path)
    assert frame.set_index("nzgd_id").loc[5, "Remarks"] == "one\ufffdtwo"


def test_a_record_without_one_of_the_26_fields_names_the_record_and_field(
    store: Store, tmp_path: Path
) -> None:
    add_known_record(store, 1)
    fields = _fields(7)
    del fields["Remarks"]
    add_known_record(store, 7, fields=fields)

    with pytest.raises(ValueError, match="record 7: its fields have no Remarks"):
        write_catalog(store, tmp_path / "catalog.csv.gz")

    assert not (tmp_path / "catalog.csv.gz").exists()
