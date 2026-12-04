"""The site context: the place names and the model values of each record."""

import hashlib
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.db import schema, shape, site_context
from geotech_extract.db.records import RecordRef

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "index.csv sha256:0", "{}"
)
NAMED, HALF_NAMED, NO_DATA, UNNAMED = 7, 8, 9, 10
NAN = float("nan")

# Records 7, 8 and 10 have data; 9 is in the index and in no database.
REFS = {
    NAMED: RecordRef(10_000_001, ("local", "7", "")),
    HALF_NAMED: RecordRef(10_000_002, ("local", "8", "")),
    UNNAMED: RecordRef(10_000_003, ("local", "10", "")),
}


def _index() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "nzgd_id": [NAMED, HALF_NAMED, NO_DATA, UNNAMED],
            "Remarks": "see Bob at /home/bob",
            "region": ["Canterbury", "Otago", "Canterbury", "unclassified"],
            "district": ["Christchurch City", "unclassified", "Selwyn", None],
            "city": ["Christchurch", None, "Rolleston", "unclassified"],
            "suburb": ["Ilam", "  ", "Rolleston", "unclassified"],
            "model_gwl_westerhoff_2018_m": [1.5, NAN, 9.0, 3.0],
            "model_gwl_nlm_2025_m": [2.5, 2.0, 9.0, NAN],
            "model_gwl_nlm_2025_stddev_m": [0.3, 0.2, 9.0, NAN],
            "model_vs30_foster_2019_m_per_s": [250.0, 300.0, 9.0, NAN],
            "model_vs30_stddev_foster_2019_ln": [0.5, 0.4, 9.0, NAN],
        }
    )


@pytest.fixture
def rasters(tmp_path: Path) -> dict[str, Path]:
    """Give a raster file for each model; the two of Foster share one."""
    folder = tmp_path / "somewhere" / "rasters"
    folder.mkdir(parents=True)
    files = {}
    for model in shape.MODELS:
        files[model.name] = folder / f"{model.raster}.tif"
        files[model.name].write_bytes(model.raster.encode())
    return files


def _built(tmp_path: Path, rasters: dict[str, Path], index: pd.DataFrame | None = None):
    database = tmp_path / "databases" / "site_context.db"
    counts = site_context.build(
        database, _index() if index is None else index, REFS, rasters, BUILD
    )
    return sqlite3.connect(database), counts


def test_the_place_names_and_model_values_of_each_record_with_data(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, counts = _built(tmp_path, rasters)

    assert connection.execute(
        "select record_id, region, district, city, suburb from record_place_name"
        " order by record_id"
    ).fetchall() == [
        (10_000_001, "Canterbury", "Christchurch City", "Christchurch", "Ilam"),
        # A name the boundaries did not give, an empty cell and a cell of
        # spaces are all nothing.
        (10_000_002, "Otago", None, None, None),
    ]
    assert connection.execute(
        "select model, value from record_model_value where record_id = 10000001"
        " order by model"
    ).fetchall() == [
        ("foster_2019_vs30", 250.0),
        ("foster_2019_vs30_stddev", 0.5),
        ("nlm_2025_gwl", 2.5),
        ("nlm_2025_gwl_stddev", 0.3),
        ("westerhoff_2018_gwl", 1.5),
    ]
    assert counts == {"record_place_name": 2, "model": 5, "record_model_value": 10}
    assert connection.execute("select role, build_id from build_info").fetchall() == [
        ("site context", "b1")
    ]
    assert schema.type_faults(connection) == []
    assert connection.execute("pragma foreign_key_check").fetchall() == []


def test_a_record_without_data_has_no_row(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)

    held = {
        record_id
        for table in ("record_place_name", "record_model_value")
        for (record_id,) in connection.execute(f"select record_id from {table}")
    }

    # Record 9 has names and values in the index, and no row in a database.
    assert held == {10_000_001, 10_000_002, 10_000_003}
    assert connection.execute(
        "select count(*) from record_model_value where value = 9.0"
    ).fetchall() == [(0,)]


def test_a_record_without_a_place_name_has_none(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)

    # No word stands for a name that is not known.
    assert connection.execute(
        "select count(*) from record_place_name where record_id = 10000003"
    ).fetchall() == [(0,)]
    dump = "\n".join(connection.iterdump())
    assert "unclassified" not in dump


def test_a_value_the_model_does_not_give_has_no_row(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)

    assert connection.execute(
        "select record_id, model, value from record_model_value"
        " where record_id in (10000002, 10000003) order by record_id, model"
    ).fetchall() == [
        (10_000_002, "foster_2019_vs30", 300.0),
        (10_000_002, "foster_2019_vs30_stddev", 0.4),
        (10_000_002, "nlm_2025_gwl", 2.0),
        (10_000_002, "nlm_2025_gwl_stddev", 0.2),
        (10_000_003, "westerhoff_2018_gwl", 3.0),
    ]


def test_a_value_that_is_not_finite_has_no_row(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    index = _index()
    index.loc[index["nzgd_id"] == NAMED, "model_gwl_westerhoff_2018_m"] = float("inf")

    connection, _ = _built(tmp_path, rasters, index)

    assert connection.execute(
        "select count(*) from record_model_value"
        " where record_id = 10000001 and model = 'westerhoff_2018_gwl'"
    ).fetchall() == [(0,)]


def test_a_model_says_which_raster_it_was_read_from(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)

    rows = connection.execute(
        "select model, quantity, unit, citation, raster_file, raster_sha256"
        " from model order by model"
    ).fetchall()

    assert [row[0] for row in rows] == sorted(model.name for model in shape.MODELS)
    vs30 = hashlib.sha256(b"foster_2019_vs30").hexdigest()
    assert rows[0] == (
        "foster_2019_vs30",
        "Vs30",
        "m/s",
        "Foster et al. (2019)",
        "foster_2019_vs30.tif",
        vs30,
    )
    # The deviation of ln Vs30 has no unit, and is read from the same file.
    assert rows[1][2:] == (None, "Foster et al. (2019)", "foster_2019_vs30.tif", vs30)
    # The name of the file, and nothing of where it is on this machine.
    dump = "\n".join(connection.iterdump())
    assert "somewhere" not in dump
    assert str(tmp_path) not in dump
    assert "Bob" not in dump


def test_a_model_without_its_raster_is_not_in_the_database(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    del rasters["westerhoff_2018_gwl"]

    connection, counts = _built(tmp_path, rasters)

    assert "westerhoff_2018_gwl" not in {
        model for (model,) in connection.execute("select model from model")
    }
    assert "westerhoff_2018_gwl" not in {
        model for (model,) in connection.execute("select model from record_model_value")
    }
    assert counts == {"record_place_name": 2, "model": 4, "record_model_value": 8}


def test_the_view_puts_the_models_side_by_side(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)

    assert connection.execute(
        "select record_id, westerhoff_2018_gwl, nlm_2025_gwl, nlm_2025_gwl_stddev,"
        " foster_2019_vs30, foster_2019_vs30_stddev from record_model_values"
        " order by record_id"
    ).fetchall() == [
        (10_000_001, 1.5, 2.5, 0.3, 250.0, 0.5),
        (10_000_002, None, 2.0, 0.2, 300.0, 0.4),
        (10_000_003, 3.0, None, None, None, None),
    ]


def test_a_build_that_fails_leaves_the_database_that_was_there(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    connection, _ = _built(tmp_path, rasters)
    connection.close()
    database = tmp_path / "databases" / "site_context.db"
    before = database.read_bytes()
    rasters["nlm_2025_gwl"].unlink()

    with pytest.raises(FileNotFoundError):
        site_context.build(database, _index(), REFS, rasters, BUILD)

    assert database.read_bytes() == before
    assert sorted(path.name for path in database.parent.iterdir()) == [
        "site_context.db"
    ]


def test_a_model_that_is_not_known_is_refused(
    tmp_path: Path, rasters: dict[str, Path]
) -> None:
    rasters["somebody_2030_gwl"] = rasters["nlm_2025_gwl"]

    with pytest.raises(ValueError, match="somebody_2030_gwl"):
        site_context.build(tmp_path / "s.db", _index(), REFS, rasters, BUILD)

    assert not (tmp_path / "s.db").exists()


def test_the_word_for_no_name_is_the_one_the_index_writes() -> None:
    from geotech_extract.context import location

    assert site_context.NOT_NAMED == location.UNCLASSIFIED
    assert list(shape.PLACE_COLUMNS) == location.LOCATION_COLUMNS


@pytest.mark.parametrize("cell", ["", "  "])
def test_a_blank_model_value_is_no_value_as_a_blank_name_is_no_name(cell: str) -> None:
    assert site_context._value(cell) is None
    assert site_context._name(cell) is None
