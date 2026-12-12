"""Tests for the pure index-build logic."""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Polygon

from geotech_extract.catalog_columns import RAW_CATALOG_COLUMNS
from geotech_extract.context import build
from geotech_extract.errors import PipelineError


def _square(lon0: float, lat0: float, size: float = 1.0) -> Polygon:
    return Polygon(
        [
            (lon0, lat0),
            (lon0 + size, lat0),
            (lon0 + size, lat0 + size),
            (lon0, lat0 + size),
        ]
    )


def _toy_gdfs() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    district_gdf = gpd.GeoDataFrame(
        {"name": ["Canterbury Land District"]},
        geometry=[_square(172.0, -44.0)],
        crs="EPSG:4326",
    )
    suburbs_gdf = gpd.GeoDataFrame(
        {
            "territoria": ["Christchurch City"],
            "major_na_2": ["Christchurch"],
            "name_ascii": ["Aranui"],
        },
        geometry=[_square(172.0, -44.0)],
        crs="EPSG:4326",
    )
    return district_gdf, suburbs_gdf


def _catalog(ids: list) -> pd.DataFrame:
    df = pd.DataFrame({"nzgd_id": ids})
    for col in RAW_CATALOG_COLUMNS:
        if col != "nzgd_id":
            df[col] = None
    df["Latitude"] = -43.5
    df["Longitude"] = 172.5
    return df


def test_load_catalog_rejects_duplicate_ids(tmp_path):
    """Duplicate Id values in the catalog abort the build."""
    path = tmp_path / "cat.csv.gz"
    pd.DataFrame({"Id": [1, 1], "Type": ["SCP", "SCP"]}).to_csv(path, index=False)
    with pytest.raises(PipelineError) as refused:
        build.load_catalog(path)
    assert str(refused.value) == (
        f"the catalog {path} lists 1 record more than once (NZGD's ids: [1]): a"
        " record index cannot be made from it, and none was written. Tell the"
        " person who looks after the data."
    )


@pytest.mark.parametrize("word", ["N/A", "NA", "None", "NULL", "n/a", ""])
def test_load_catalog_reads_a_word_for_missing_as_no_investigation_name(tmp_path, word):
    """pandas' words for "missing" are no name, also in a column read as text."""
    path = tmp_path / "cat.csv.gz"
    pd.DataFrame(
        {
            "Id": [1, 2, 3],
            "Type": ["SCP", "SCP", "SCP"],
            "InvestigationId": [word, "01", "Site A"],
        }
    ).to_csv(path, index=False)
    names = build.load_catalog(path).set_index("nzgd_id")["InvestigationId"]
    assert pd.isna(names[1])
    assert names[2] == "01"
    assert names[3] == "Site A"


def _places(rows: list[tuple]) -> pd.DataFrame:
    """A catalog of ``(Latitude, Longitude, Northings, Eastings)`` rows, ids from 1."""
    catalog = _catalog(list(range(1, len(rows) + 1)))
    for place, column in enumerate(["Latitude", "Longitude", "Northings", "Eastings"]):
        catalog[column] = [row[place] for row in rows]
    return catalog


def _placed_how(placed: pd.DataFrame) -> tuple[list, list]:
    """Give the records placed by their northing and easting, and those with no place."""
    origin = placed["position_origin"]
    return (
        placed.loc[origin == build.LISTED_NORTHING_AND_EASTING, "nzgd_id"].tolist(),
        placed.loc[origin == "", "nzgd_id"].tolist(),
    )


# Record 229490 as NZGD lists it: the same place both ways.
PHILLIPSTOWN = (-43.533669, 172.659212, 5179862.52, 1572465.09)


def test_a_record_listed_at_zero_is_placed_by_its_northing_and_easting():
    """NZGD lists records made since November 2024 at latitude and longitude 0."""
    catalog = _places([PHILLIPSTOWN, (0.0, 0.0, 5179862.52, 1572465.09)])
    # The system the listing names is the uploader's, not that of the two numbers.
    catalog["EpsgCode"] = [2193.0, 2124.0]

    placed = build.place_by_northing_and_easting(catalog)
    from_grid, nowhere = _placed_how(placed)

    assert from_grid == [2]
    assert nowhere == []
    assert placed.loc[1, "Latitude"] == pytest.approx(-43.533669, abs=1e-5)
    assert placed.loc[1, "Longitude"] == pytest.approx(172.659212, abs=1e-5)
    assert placed.loc[0, ["Latitude", "Longitude"]].tolist() == [-43.533669, 172.659212]
    # Nothing else of the catalog is touched, and the catalog given is left as it was.
    assert placed.drop(columns=["Latitude", "Longitude", "position_origin"]).equals(
        catalog.drop(columns=["Latitude", "Longitude"])
    )
    assert catalog.loc[1, ["Latitude", "Longitude"]].tolist() == [0.0, 0.0]


def test_a_latitude_and_longitude_that_are_given_are_kept():
    """Record 139781: its northing and easting stand 1.3 km from its latitude and longitude."""
    catalog = _places([(-43.548561, 172.730495, 5178241.8, 1579526.1)])

    placed = build.place_by_northing_and_easting(catalog)
    from_grid, nowhere = _placed_how(placed)

    assert (from_grid, nowhere) == ([], [])
    assert placed.loc[0, ["Latitude", "Longitude"]].tolist() == [-43.548561, 172.730495]


def test_a_missing_latitude_and_longitude_are_filled_as_zeros_are():
    catalog = _places([(None, None, 5179862.52, 1572465.09)])

    placed = build.place_by_northing_and_easting(catalog)
    from_grid, nowhere = _placed_how(placed)

    assert (from_grid, nowhere) == ([1], [])
    assert placed.loc[0, "Latitude"] == pytest.approx(-43.533669, abs=1e-5)
    assert placed.loc[0, "Longitude"] == pytest.approx(172.659212, abs=1e-5)


@pytest.mark.parametrize(
    "northing_easting",
    [
        (0.0, 0.0),
        (None, None),
        (5179862.52, None),
        # In a local circuit, not in New Zealand Transverse Mercator 2000.
        (803_211.0, 398_740.0),
        (1e12, 1e12),
    ],
)
def test_a_record_with_no_place_either_way_is_named_and_left(northing_easting):
    catalog = _places([PHILLIPSTOWN, (0.0, 0.0, *northing_easting)])

    placed = build.place_by_northing_and_easting(catalog)
    from_grid, nowhere = _placed_how(placed)

    assert (from_grid, nowhere) == ([], [2])
    assert placed.loc[1, ["Latitude", "Longitude"]].tolist() == [0.0, 0.0]


def test_check_id_superset():
    """A disappearing ID raises; pure additions pass."""
    build.check_id_superset(pd.Series([1, 2]), pd.Series([1, 2, 3]))
    with pytest.raises(PipelineError) as refused:
        build.check_id_superset(pd.Series([1, 2]), pd.Series([1, 3]))
    assert str(refused.value) == (
        "the catalog lacks 1 record of the record index that is there now (NZGD's"
        " ids: [2]): a record never leaves the record index, so the new one was"
        " not written. Check root, or investigation_catalog, in config.toml: the"
        " catalog of another data folder lacks records. Then tell the person who"
        " looks after the data."
    )


def test_a_sidecar_row_that_would_change_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The classifier is made to give a located record another place."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    sidecar = pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["ManualRegion"],
            "district": ["ManualDistrict"],
            "city": ["ManualCity"],
            "suburb": ["ManualSuburb"],
        }
    )
    classify = build.classify_locations

    def also_the_located(
        to_classify: pd.DataFrame, *boundaries: gpd.GeoDataFrame
    ) -> pd.DataFrame:
        located = _catalog([1])[["nzgd_id", "Latitude", "Longitude"]]
        return classify(pd.concat([located, to_classify]), *boundaries)

    monkeypatch.setattr(build, "classify_locations", also_the_located)

    with pytest.raises(PipelineError) as refused:
        build.update_sidecar(sidecar, _catalog([1, 2]), district_gdf, suburbs_gdf)
    assert str(refused.value) == (
        "the place names of a record in the location assignments would change: a"
        " record keeps its place names from one build to the next, so neither file"
        " was written. This is a fault of the code"
        " (geotech_extract/context/build.py::update_sidecar): tell the person who"
        " looks after the code."
    )


def test_update_sidecar_appends_only_missing_ids():
    """Existing rows are untouched; only missing IDs get classified."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    sidecar = pd.DataFrame(
        {
            "nzgd_id": [1],
            "region": ["ManualRegion"],
            "district": ["ManualDistrict"],
            "city": ["ManualCity"],
            "suburb": ["ManualSuburb"],
        }
    )
    combined, new_rows = build.update_sidecar(
        sidecar, _catalog([1, 2]), district_gdf, suburbs_gdf
    )
    assert new_rows["nzgd_id"].tolist() == [2]
    assert combined["nzgd_id"].tolist() == [1, 2]
    # ID 1's manual values survive even though classification would differ.
    assert combined.loc[combined["nzgd_id"] == 1, "region"].item() == "ManualRegion"
    assert (
        combined.loc[combined["nzgd_id"] == 2, "region"].item()
        == "Canterbury Land District"
    )


NAMES = ["region", "district", "city", "suburb"]
ARANUI = ["Canterbury Land District", "Christchurch City", "Christchurch", "Aranui"]


def _assignments(rows: dict[int, list[str]]) -> pd.DataFrame:
    """Location assignments of ``{nzgd_id: [region, district, city, suburb]}``."""
    return pd.DataFrame(
        {
            "nzgd_id": list(rows),
            **{
                name: [names[place] for names in rows.values()]
                for place, name in enumerate(NAMES)
            },
        }
    )


def test_a_record_that_had_no_location_is_classified_again():
    """A number NZGD gave to a real investigation after a test entry had held it."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    manual = ["ManualRegion", "ManualDistrict", "ManualCity", "ManualSuburb"]
    sidecar = _assignments(
        {1: manual, 2: ["unclassified"] * 4, 3: ["unclassified"] * 4}
    )
    catalog = _catalog([1, 2, 3])
    # Record 2 now lies in the square of land; record 3 lies outside it, as before.
    catalog.loc[catalog["nzgd_id"] == 3, ["Latitude", "Longitude"]] = [-41.0, 174.8]

    combined, new_rows = build.update_sidecar(
        sidecar, catalog, district_gdf, suburbs_gdf
    )

    assert combined["nzgd_id"].tolist() == [1, 2, 3]
    assert combined.loc[0, NAMES].tolist() == manual
    assert combined.loc[1, NAMES].tolist() == ARANUI
    assert combined.loc[2, NAMES].tolist() == ["unclassified"] * 4
    # Only what changed is told: record 3 has no location, as it had none.
    assert new_rows["nzgd_id"].tolist() == [2]
    assert new_rows[NAMES].values.tolist() == [ARANUI]


def test_a_record_with_part_of_a_location_keeps_it():
    """Names are never changed once given: only the want of any name is."""
    district_gdf, suburbs_gdf = _toy_gdfs()
    sidecar = _assignments({2: ["ManualRegion", "unclassified", "unclassified", "x"]})

    combined, new_rows = build.update_sidecar(
        sidecar, _catalog([2]), district_gdf, suburbs_gdf
    )

    assert combined.equals(sidecar)
    assert new_rows.empty


def test_records_that_stay_without_a_location_leave_the_assignments_as_they_were():
    district_gdf, suburbs_gdf = _toy_gdfs()
    sidecar = _assignments({3: ["unclassified"] * 4})
    catalog = _catalog([3])
    catalog[["Latitude", "Longitude"]] = [-41.0, 174.8]

    combined, new_rows = build.update_sidecar(
        sidecar, catalog, district_gdf, suburbs_gdf
    )

    assert combined.equals(sidecar)
    assert new_rows.empty


def test_assemble_index_columns_and_rows():
    """The assembled index has exactly INDEX_COLUMNS, one row per catalog row."""
    catalog = _catalog([1, 2])
    sidecar = pd.DataFrame(
        {
            "nzgd_id": [1, 2],
            "region": ["a", "a"],
            "district": ["b", "b"],
            "city": ["c", "c"],
            "suburb": ["d", "d"],
        }
    )
    nztm = pd.DataFrame(
        {"nztm_y": [5.0, 6.0], "nztm_x": [1.0, 2.0]}, index=catalog.index
    )
    models = pd.DataFrame(
        {col: [0.1, 0.2] for col in build.MODEL_COLUMNS}, index=catalog.index
    )
    out = build.assemble_index(catalog, sidecar, nztm, models)
    assert list(out.columns) == build.INDEX_COLUMNS
    assert len(out) == 2


def test_nan_aware_neq():
    """NaN == NaN; NaN vs value differs; equal values match."""
    a = pd.Series([1.0, None, 3.0])
    b = pd.Series([1.0, None, 4.0])
    assert build.nan_aware_neq(a, b).tolist() == [False, False, True]


def test_the_index_says_where_each_place_came_from():
    """Listed, worked out from the northing and easting, or not given at all."""
    catalog = _places(
        [PHILLIPSTOWN, (0.0, 0.0, 5179862.52, 1572465.09), (0.0, 0.0, 0.0, 0.0)]
    )
    placed = build.place_by_northing_and_easting(catalog)

    origins = placed["position_origin"]

    assert origins.tolist() == [
        "listed latitude and longitude",
        "listed northing and easting",
        "",
    ]
    assert origins.index.equals(placed.index)


def test_the_assembled_index_carries_where_each_place_came_from():
    assert build.INDEX_COLUMNS[-1] == "position_origin"
    catalog = _catalog([1, 2])
    catalog["position_origin"] = ["listed latitude and longitude", ""]
    sidecar = pd.DataFrame({"nzgd_id": [1, 2]})
    for column in build.LOCATION_COLUMNS:
        sidecar[column] = "x"
    nztm = pd.DataFrame(0.0, index=catalog.index, columns=pd.Index(build.NZTM_COLUMNS))
    models = pd.DataFrame(
        0.0, index=catalog.index, columns=pd.Index(build.MODEL_COLUMNS)
    )

    out = build.assemble_index(catalog, sidecar, nztm, models)

    assert out["position_origin"].tolist() == ["listed latitude and longitude", ""]
