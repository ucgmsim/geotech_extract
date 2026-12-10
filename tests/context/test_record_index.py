"""Smoke tests for building the record index from files given explicitly."""

from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.catalog_columns import RAW_CATALOG_COLUMNS
from geotech_extract.context import build
from geotech_extract.context.rasters import ModelRasters
from geotech_extract.context.record_index import build_record_index, write_csv_gz
from geotech_extract.errors import PipelineError
from tests.context.synthetic import INSIDE, OUTSIDE, write_boundaries, write_raster


def _write_catalog(
    path: Path, rows: dict[int, tuple[float | None, float | None]]
) -> None:
    """Write an investigation catalog of ``{Id: (Latitude, Longitude)}``."""
    catalog = pd.DataFrame({"Id": list(rows)})
    for column in RAW_CATALOG_COLUMNS:
        if column != "nzgd_id":
            catalog[column] = None
    catalog["Type"] = "SCP"
    catalog["Remarks"] = "as first catalogued"
    catalog["Latitude"] = [latitude for latitude, _ in rows.values()]
    catalog["Longitude"] = [longitude for _, longitude in rows.values()]
    catalog.to_csv(path, index=False)


class Inputs:
    """The files of one synthetic index build, under one folder."""

    def __init__(self, root: Path) -> None:
        self.catalog = root / "catalog.csv.gz"
        self.assignments = root / "assignments.csv.gz"
        self.index = root / "results" / "index.csv.gz"
        self.districts = root / "districts.shp"
        self.suburbs = root / "suburbs.shp"
        self.rasters = ModelRasters(
            westerhoff_2018_gwl=root / "gwl.tif",
            nlm_2025_gwd=root / "gwd.tif",
            nlm_2025_gw_std=root / "gw_std.tif",
            foster_2019_vs30=root / "vs30.tif",
        )
        self.index.parent.mkdir()
        write_boundaries(self.districts, self.suburbs)
        write_raster(self.rasters.westerhoff_2018_gwl, (1.0,))
        write_raster(self.rasters.nlm_2025_gwd, (2.0,))
        write_raster(self.rasters.nlm_2025_gw_std, (3.0,))
        write_raster(self.rasters.foster_2019_vs30, (400.0, 0.5))
        # Record 1 already has a location, assigned by hand.
        pd.DataFrame(
            {
                "nzgd_id": [1],
                "region": ["ManualRegion"],
                "district": ["ManualDistrict"],
                "city": ["ManualCity"],
                "suburb": ["ManualSuburb"],
            }
        ).to_csv(self.assignments, index=False)

    def build(self) -> None:
        build_record_index(
            self.catalog,
            self.assignments,
            self.index,
            self.districts,
            self.suburbs,
            self.rasters,
        )


@pytest.fixture
def inputs(tmp_path: Path) -> Inputs:
    return Inputs(tmp_path)


def test_builds_the_index_and_extends_the_assignments(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(inputs.catalog, {1: INSIDE, 2: INSIDE, 3: (None, None), 4: OUTSIDE})

    inputs.build()

    index = pd.read_csv(inputs.index).set_index("nzgd_id")
    assert ["nzgd_id", *index.columns] == build.INDEX_COLUMNS
    assert index.index.tolist() == [1, 2, 3, 4]
    locations = index[["region", "district", "city", "suburb"]]
    assert locations.loc[1].tolist() == [
        "ManualRegion",
        "ManualDistrict",
        "ManualCity",
        "ManualSuburb",
    ]
    assert locations.loc[2].tolist() == [
        "Toy Land District",
        "Toy City",
        "Toytown",
        "Toy Suburb",
    ]
    assert (locations.loc[[3, 4]] == "unclassified").all().all()
    # Every record with coordinates gets its model values from the named rasters.
    for nzgd_id in (1, 2, 4):
        assert index.loc[nzgd_id, build.MODEL_COLUMNS].tolist() == [
            1.0,
            2.0,
            3.0,
            400.0,
            0.5,
        ]
        assert 1_000_000 < index.loc[nzgd_id, "nztm_x"] < 2_100_000
        assert 4_700_000 < index.loc[nzgd_id, "nztm_y"] < 6_300_000
    assert index.loc[3, [*build.MODEL_COLUMNS, "nztm_x", "nztm_y"]].isna().all()

    assignments = pd.read_csv(inputs.assignments)
    assert assignments["nzgd_id"].tolist() == [1, 2, 3, 4]
    assert assignments["region"].tolist() == [
        "ManualRegion",
        "Toy Land District",
        "unclassified",
        "unclassified",
    ]

    assert capsys.readouterr().out.splitlines() == [
        "Records with no place at all (1): [3]",
        "Sampling model rasters...",
        f"Wrote {inputs.index} (4 rows).",
        (
            "Records given place names in the location assignments"
            f" ({inputs.assignments.name}): 3"
        ),
        "  NZGD's ids: [2, 3, 4]",
        (
            "  of which have the place names unclassified (no place, or outside the"
            " boundary files): [3, 4]"
        ),
        (
            "Records with no value of each model (no place, or a place outside the"
            " model's map):"
        ),
        "model_gwl_westerhoff_2018_m         1",
        "model_gwl_nlm_2025_m                1",
        "model_gwl_nlm_2025_stddev_m         1",
        "model_vs30_foster_2019_m_per_s      1",
        "model_vs30_stddev_foster_2019_ln    1",
    ]


def test_a_record_listed_at_zero_is_indexed_at_its_northing_and_easting(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    """NZGD lists records made since November 2024 at latitude and longitude 0."""
    _write_catalog(inputs.catalog, {2: INSIDE, 3: (0.0, 0.0), 4: (0.0, 0.0)})
    catalog = pd.read_csv(inputs.catalog)
    # Record 3 has its place in New Zealand Transverse Mercator 2000, inside the
    # square of land; record 4 has no place at all.
    catalog["Northings"] = [None, 5_180_000.0, 0.0]
    catalog["Eastings"] = [None, 1_560_000.0, 0.0]
    catalog.to_csv(inputs.catalog, index=False)

    inputs.build()

    index = pd.read_csv(inputs.index).set_index("nzgd_id")
    assert index.loc[3, ["region", "district", "city", "suburb"]].tolist() == [
        "Toy Land District",
        "Toy City",
        "Toytown",
        "Toy Suburb",
    ]
    assert -44.0 < index.loc[3, "Latitude"] < -43.0
    assert 172.0 < index.loc[3, "Longitude"] < 173.0
    assert index.loc[3, "nztm_y"] == pytest.approx(5_180_000.0, abs=0.01)
    assert index.loc[3, "nztm_x"] == pytest.approx(1_560_000.0, abs=0.01)
    assert index.loc[3, build.MODEL_COLUMNS].tolist() == [1.0, 2.0, 3.0, 400.0, 0.5]
    # What the catalog gave stays in the index beside it.
    assert index.loc[3, ["Northings", "Eastings"]].tolist() == [
        5_180_000.0,
        1_560_000.0,
    ]
    # A record with no place is left as listed, and gets no grid coordinates and
    # no model values: those of latitude and longitude 0 would be off Africa.
    assert index.loc[4, ["Latitude", "Longitude"]].tolist() == [0.0, 0.0]
    assert index.loc[4, ["region", "suburb"]].tolist() == ["unclassified"] * 2
    assert index.loc[4, [*build.MODEL_COLUMNS, "nztm_x", "nztm_y"]].isna().all()

    said = capsys.readouterr().out.splitlines()
    assert said[:2] == [
        (
            "Records placed by their Northings/Eastings, for want of a Latitude and"
            " Longitude: 1"
        ),
        "Records with no place at all (1): [4]",
    ]


def test_a_record_that_gains_a_place_gains_its_location(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    """A number NZGD gave to a real investigation after a test entry had held it."""
    _write_catalog(inputs.catalog, {2: INSIDE, 3: (0.0, 0.0), 4: OUTSIDE})
    inputs.build()
    assignments = pd.read_csv(inputs.assignments).set_index("nzgd_id")
    assert assignments.loc[3].tolist() == ["unclassified"] * 4
    capsys.readouterr()

    _write_catalog(inputs.catalog, {2: INSIDE, 3: INSIDE, 4: OUTSIDE})
    inputs.build()

    toy = ["Toy Land District", "Toy City", "Toytown", "Toy Suburb"]
    index = pd.read_csv(inputs.index).set_index("nzgd_id")
    assert index.loc[3, ["region", "district", "city", "suburb"]].tolist() == toy
    assignments = pd.read_csv(inputs.assignments).set_index("nzgd_id")
    assert assignments.index.tolist() == [1, 2, 3, 4]
    assert assignments.loc[3].tolist() == toy
    assert assignments.loc[4].tolist() == ["unclassified"] * 4
    said = capsys.readouterr().out.splitlines()
    assert said[2:5] == [
        (
            "Records given place names in the location assignments"
            f" ({inputs.assignments.name}): 1"
        ),
        "  NZGD's ids: [3]",
        "  of which had the place names unclassified before: [3]",
    ]


def test_a_rebuild_reports_what_changed_since_the_previous_index(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(inputs.catalog, {1: INSIDE, 2: INSIDE})
    inputs.build()
    capsys.readouterr()

    # Record 5 is new but already has a location; record 2's remarks changed.
    _write_catalog(inputs.catalog, {1: INSIDE, 2: INSIDE, 5: OUTSIDE})
    catalog = pd.read_csv(inputs.catalog)
    catalog.loc[catalog["Id"] == 2, "Remarks"] = "revised"
    catalog.to_csv(inputs.catalog, index=False)
    assignments = pd.read_csv(inputs.assignments)
    assignments.loc[len(assignments)] = [5, "r", "d", "c", "s"]
    assignments.to_csv(inputs.assignments, index=False)
    assignments_before = inputs.assignments.read_bytes()

    inputs.build()

    assert pd.read_csv(inputs.index)["nzgd_id"].tolist() == [1, 2, 5]
    # Nothing was newly classified, so the assignments file was left alone.
    assert inputs.assignments.read_bytes() == assignments_before
    printed = capsys.readouterr().out.splitlines()
    assert printed[:6] == [
        "Sampling model rasters...",
        f"Wrote {inputs.index} (3 rows).",
        (
            "Records given place names in the location assignments"
            f" ({inputs.assignments.name}): 0"
        ),
        "Records not in the record index before (1): [5]",
        (
            "Columns of the catalog whose values changed since the record index"
            " before (column: NZGD's ids):"
        ),
        "  Remarks: [2]",
    ]


def test_names_that_are_all_numbers_are_kept_as_written_and_not_said_to_change(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    """The names of the catalog are read as text, as the stages read them."""
    _write_catalog(inputs.catalog, {1: INSIDE, 2: INSIDE})
    catalog = pd.read_csv(inputs.catalog, dtype=object)
    catalog["InvestigationId"] = ["01", "1.50"]
    catalog.to_csv(inputs.catalog, index=False)

    inputs.build()
    capsys.readouterr()
    inputs.build()

    index = pd.read_csv(inputs.index, dtype=str, keep_default_na=False)
    assert index["InvestigationId"].tolist() == ["01", "1.50"]
    printed = capsys.readouterr().out
    assert "Columns of the catalog whose values changed" not in printed


def test_a_missing_assignments_file_is_refused_and_nothing_is_written(
    inputs: Inputs, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_catalog(inputs.catalog, {1: INSIDE})
    inputs.assignments.unlink()

    with pytest.raises(FileNotFoundError, match=f"{inputs.assignments} not found"):
        inputs.build()

    assert capsys.readouterr().out == ""
    assert not inputs.index.exists()
    assert not inputs.assignments.exists()


def test_a_record_may_not_disappear_from_an_existing_index(inputs: Inputs) -> None:
    _write_catalog(inputs.catalog, {1: INSIDE, 2: INSIDE})
    inputs.build()
    index_before = inputs.index.read_bytes()

    _write_catalog(inputs.catalog, {1: INSIDE})
    with pytest.raises(PipelineError, match="a record never leaves the record index"):
        inputs.build()

    assert inputs.index.read_bytes() == index_before


def test_a_gzipped_csv_reads_back_equal_to_the_frame(tmp_path: Path) -> None:
    frame = pd.DataFrame({"nzgd_id": [1, 2], "region": ["Canterbury", "unclassified"]})
    out = tmp_path / "x.csv.gz"
    write_csv_gz(frame, out)
    assert pd.read_csv(out).equals(frame)
    # Compressed, though the temporary file's name did not say so.
    assert out.read_bytes()[:2] == b"\x1f\x8b"


def test_one_content_is_one_file_whenever_and_wherever_it_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gzip header holds no time and no name: the hash of an index is its content's.

    A statement names the index it was made from by its SHA-256.
    """
    frame = pd.DataFrame({"nzgd_id": [1, 2], "region": ["Canterbury", "unclassified"]})
    write_csv_gz(frame, tmp_path / "a.csv.gz")
    monkeypatch.setattr("time.time", lambda: 2_000_000_000.0)
    write_csv_gz(frame, tmp_path / "b.csv.gz")

    written = (tmp_path / "a.csv.gz").read_bytes()
    assert (tmp_path / "b.csv.gz").read_bytes() == written
    # No flag (no name), and a time of 0.
    assert written[3] == 0
    assert written[4:8] == bytes(4)
    assert pd.read_csv(tmp_path / "a.csv.gz").equals(frame)


def test_a_gzipped_csv_written_over_replaces_it_and_leaves_nothing_else(
    tmp_path: Path,
) -> None:
    out = tmp_path / "x.csv.gz"
    write_csv_gz(pd.DataFrame({"a": [1]}), out)
    write_csv_gz(pd.DataFrame({"a": [2]}), out)
    assert pd.read_csv(out)["a"].tolist() == [2]
    assert list(tmp_path.iterdir()) == [out]


def test_a_gzipped_csv_that_fails_leaves_the_old_file_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "x.csv.gz"
    write_csv_gz(pd.DataFrame({"a": [1]}), out)

    def fail(self: pd.DataFrame, *args: object, **kwargs: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(pd.DataFrame, "to_csv", fail)
    with pytest.raises(OSError, match="the disk is full"):
        write_csv_gz(pd.DataFrame({"a": [2]}), out)
    monkeypatch.undo()
    assert pd.read_csv(out)["a"].tolist() == [1]
    assert list(tmp_path.iterdir()) == [out]
