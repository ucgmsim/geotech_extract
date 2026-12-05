"""What curation reads of the as-extracted database."""

import math
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from geotech_extract.curate import picture
from tests.curate.making import DEPTHS, Extracted, trace


@pytest.fixture
def extracted(tmp_path: Path) -> Extracted:
    return Extracted(tmp_path)


def test_a_sounding_is_a_sheet_with_the_values_of_its_row(extracted: Extracted) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(
        record, "CPT_7_Raw01.xlsx", "Data", trace(DEPTHS),
        measured_gwl_m=1.7, measured_gwl_kind="measured", predrill_depth_m=0.0,
    )  # fmt: skip

    [sheet] = extracted.picture().sheets

    assert (sheet.record_id, sheet.cpt_id, sheet.trace_origin) == (
        record,
        cpt,
        "file of the investigation",
    )
    assert sheet.key == (record, "CPT_7_Raw01.xlsx", "Data")
    assert set(sheet.values) == set(picture.VALUE_COLUMNS)
    assert sheet.values["measured_gwl_m"] == 1.7
    assert sheet.values["measured_gwl_kind"] == "measured"
    assert sheet.values["predrill_depth_m"] == 0.0
    assert sheet.values["collapse_depth_m"] is None


def test_a_sheet_that_only_gives_values_is_made_from_its_findings(
    extracted: Extracted,
) -> None:
    """As the extraction makes the values of a sheet: the better kind first."""
    record = extracted.record(7)
    extracted.finding(record, "a.xlsx", "Header", "groundwater level", 1.9, "derived")
    extracted.finding(record, "a.xlsx", "Header", "groundwater level", 1.7, "measured")
    extracted.finding(record, "a.xlsx", "Header", "groundwater level", 2.5, "assumed")
    extracted.finding(
        record, "a.xlsx", "Header", "termination reason", None, "target depth", "Target"
    )
    extracted.finding(record, "a.xlsx", "Header", "cone area ratio", 0.8, "stated")

    [sheet] = extracted.picture().sheets

    assert sheet.cpt_id is None
    assert sheet.key == (record, "a.xlsx", "Header")
    assert sheet.values == {
        "measured_gwl_m": 1.7,
        "measured_gwl_kind": "measured",
        "assumed_gwl_m": 2.5,
        "assumed_gwl_kind": "assumed",
        "collapse_depth_m": None,
        "predrill_depth_m": None,
        "cone_area_ratio": 0.8,
        "termination_class": "target depth",
        "termination_as_written": "Target",
    }


def test_a_sheet_whose_findings_give_no_value_is_no_sheet(extracted: Extracted) -> None:
    record = extracted.record(7)
    extracted.finding(
        record, "a.xlsx", "Header", "groundwater level", None, "not given"
    )
    # A value that was read and refused is kept as written, not as a value.
    extracted.finding(
        record, "a.xlsx", "Header", "predrill depth", None, "refused", "30"
    )

    assert list(extracted.picture().sheets) == []


def test_the_findings_of_a_soundings_own_sheet_make_no_second_sheet(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "a.xlsx", "Data", trace(DEPTHS), predrill_depth_m=1.2)
    extracted.finding(record, "a.xlsx", "Data", "predrill depth", 1.2, "stated")
    extracted.finding(record, "a.xlsx", "Header", "predrill depth", 1.2, "stated")
    # A finding of a borehole is no sheet of a sounding.
    extracted.finding(
        record,
        "b.ags",
        None,
        "groundwater level",
        2.0,
        "measured",
        test_kind="borehole",
    )

    sheets = extracted.picture().sheets

    assert [(sheet.source_sheet, sheet.cpt_id is None) for sheet in sheets] == [
        ("Data", False),
        ("Header", True),
    ]


def test_the_sheets_are_in_the_order_of_the_source(extracted: Extracted) -> None:
    """The natural order of record, file and sheet, whatever the ids."""
    later = extracted.record(12)
    earlier = extracted.record(9)
    extracted.sounding(later, "CPT_12_Raw01.xlsx", "B", trace(DEPTHS))
    extracted.sounding(earlier, "CPT_9_Raw10.xlsx", "A", trace(DEPTHS))
    extracted.sounding(earlier, "CPT_9_Raw9.xlsx", "Z10", trace(DEPTHS))
    extracted.sounding(earlier, "CPT_9_Raw9.xlsx", "Z9", trace(DEPTHS))

    made = extracted.picture()

    assert [(sheet.source_file, sheet.source_sheet) for sheet in made.sheets] == [
        ("CPT_9_Raw9.xlsx", "Z9"),
        ("CPT_9_Raw9.xlsx", "Z10"),
        ("CPT_9_Raw10.xlsx", "A"),
        ("CPT_12_Raw01.xlsx", "B"),
    ]
    assert [record.number for record in made.records.values()] == ["9", "12"]


def test_a_record_counts_its_filled_columns(extracted: Extracted) -> None:
    full = extracted.record(7)
    bare = extracted.record(8, name=None, day=None)

    records = extracted.picture().records

    assert records[full].filled - records[bare].filled == 2
    assert (records[full].name, records[full].day) == ("CPT-01", "2017-04-28")
    assert (records[full].latitude, records[full].longitude) == (-43.5, 172.6)


def test_a_reading_of_a_borehole_says_what_it_has(extracted: Extracted) -> None:
    record = extracted.record(8, source_type="RC")
    ags = extracted.borehole(
        record, "AGS", tests=[(1.5, "12"), (3.0, "50")],
        layers=[(0.0, 1.5, ["sand"])], density=[(0.0, 1.5, "dense")], efficiency=72.0,
    )  # fmt: skip
    pdf = extracted.borehole(record, "PDF", layers=[(0.0, 2.0, ["sand", "silt"])])

    holes = {hole.borehole_id: hole for hole in extracted.picture().holes}

    assert (holes[ags].kind, holes[ags].tests, holes[ags].layers) == ("AGS", 2, 1)
    assert (holes[ags].density_layers, holes[ags].hammer_efficiency_percent) == (
        1,
        72.0,
    )
    assert (holes[pdf].kind, holes[pdf].tests, holes[pdf].layers) == ("PDF", 0, 1)


def test_a_profile_comes_with_its_readings(extracted: Extracted) -> None:
    record = extracted.record(7)
    profile = extracted.profile(record, "s.xlsx", [(1.5, 180.0), (2.5, 210.0)])

    [made] = extracted.picture().profiles

    assert (made.velocity_profile_id, made.record_id, made.wave_type) == (
        profile,
        record,
        "S",
    )
    assert len(made.readings) == 2
    assert made.readings[0] != made.readings[1]


def test_a_trace_is_in_order_of_depth_with_an_emptied_channel_empty(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(
        record, "a.csv", None, [(0.3, 3.0, 0.03, 0.0), (0.1, 1.0, 0.01, 0.0), (0.2, 2.0, None, 0.0)]
    )  # fmt: skip

    as_read = extracted.readings().trace(cpt)
    emptied = extracted.readings({cpt: ["u2_mpa"]}).trace(cpt)

    assert as_read[:, 0].tolist() == [0.1, 0.2, 0.3]
    assert as_read[:, 1].tolist() == [1.0, 2.0, 3.0]
    assert np.isnan(as_read[1, 2])
    assert as_read[:, 3].tolist() == [0.0, 0.0, 0.0]
    assert np.isnan(emptied[:, 3]).all()
    assert emptied[:, :2].tolist() == as_read[:, :2].tolist()


def test_the_fingerprint_of_a_trace_is_of_its_readings_in_order_of_depth(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    one = extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    same = extracted.sounding(record, "b.csv", None, list(reversed(trace(DEPTHS))))
    other = extracted.sounding(record, "c.csv", None, trace(DEPTHS, 1.001))
    without_u = extracted.sounding(record, "d.csv", None, trace(DEPTHS, u=None))
    readings = extracted.readings()

    assert readings.fingerprint(one) == readings.fingerprint(same)
    assert readings.fingerprint(one) != readings.fingerprint(other)
    assert readings.fingerprint(one) != readings.fingerprint(without_u)
    # With the pore pressure of both emptied they are one.
    emptied = extracted.readings({one: ["u2_mpa"], without_u: ["u2_mpa"]})
    assert emptied.fingerprint(one) == emptied.fingerprint(without_u)


def test_the_tests_of_a_reading_are_compared_by_the_blows_the_reader_made_of_them(
    extracted: Extracted,
) -> None:
    """Not by a total as written: in some files that counts increments, not blows."""
    record = extracted.record(8, source_type="RC")
    hole = extracted.borehole(
        record, "AGS", tests=[(3.0, "50", "50", "N=50+"), (1.5, "12.0", None, None)]
    )
    connection = extracted.connection
    # A file whose totals are 4 for every test: the N values are of its increments.
    counts = extracted.borehole(
        record, "AGS", tests=[(1.5, "4"), (3.0, "4"), (4.5, "4")]
    )
    connection.execute(
        "update spt_test set n_value = 24 where borehole_id = ? and depth_m = 1.5",
        (counts,),
    )
    # A main drive that stopped short has no N value: its blows are what is known.
    connection.execute(
        "update spt_test set n_value = null, refusal = 'in the main drive',"
        " main_drive_blows = 46 where borehole_id = ? and depth_m = 3.0",
        (counts,),
    )
    # Where the reader made nothing of the test, the total as written is all there is.
    connection.execute(
        "update spt_test set n_value = null where borehole_id = ? and depth_m = 4.5",
        (counts,),
    )
    readings = extracted.readings()

    # A cell that is a number is the number, however it is written.
    assert readings.tests(hole) == [
        (1.5, 12.0, None, None, None),
        (3.0, 50.0, 50.0, "N=50+", None),
    ]
    assert readings.tests(counts) == [
        (1.5, 24.0, None, None, None),
        (3.0, 46.0, None, None, "in the main drive"),
        (4.5, 4.0, None, None, None),
    ]
    array = readings.test_array(hole)
    assert array[:, :2].tolist() == [[1.5, 12.0], [3.0, 50.0]]
    assert np.isnan(array[0, 2]) and np.isnan(array[1, 3])


def test_the_tests_of_a_reading_are_read_once_and_each_caller_has_a_list_of_its_own(
    extracted: Extracted,
) -> None:
    record = extracted.record(8, source_type="RC")
    hole = extracted.borehole(record, "AGS", tests=[(1.5, "12"), (3.0, "20")])
    readings = extracted.readings()

    first = readings.tests(hole)
    first.append((9.0, 1.0, None, None, None))
    # What the database holds now is not read again: the tests are kept.
    extracted.connection.execute("delete from spt_test where borehole_id = ?", (hole,))

    assert readings.tests(hole) == [
        (1.5, 12.0, None, None, None),
        (3.0, 20.0, None, None, None),
    ]
    assert readings.tests(hole) is not readings.tests(hole)
    assert readings.test_array(hole)[:, :2].tolist() == [[1.5, 12.0], [3.0, 20.0]]


def test_a_trace_is_kept_once_read(extracted: Extracted) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    readings = extracted.readings()

    first = readings.trace(cpt)
    extracted.connection.execute("delete from cpt_reading where cpt_id = ?", (cpt,))

    assert readings.trace(cpt) is first


def test_the_extent_and_the_count_of_a_test_are_of_its_trace_or_its_tests(
    extracted: Extracted,
) -> None:
    record = extracted.record(7)
    cpt = extracted.sounding(record, "a.csv", None, trace([0.4, 0.2, 1.6]))
    hole = extracted.borehole(record, "AGS", tests=[(3.0, "12"), (1.5, "N=R")])
    empty = extracted.borehole(record, "PDF")
    readings = extracted.readings()

    assert readings.extent("cpt", cpt) == (0.2, 1.6)
    assert readings.count("cpt", cpt) == 3
    assert readings.extent("borehole", hole) == (1.5, 3.0)
    assert readings.count("borehole", hole) == 2
    assert all(math.isnan(depth) for depth in readings.extent("borehole", empty))
    assert readings.count("borehole", empty) == 0


def test_the_sheets_alone_are_those_of_the_whole_picture(extracted: Extracted) -> None:
    record = extracted.record(7)
    extracted.sounding(record, "CPT_7_Raw10.csv", None, trace(DEPTHS))
    extracted.sounding(record, "CPT_7_Raw9.xlsx", "Data", trace(DEPTHS))
    extracted.finding(
        record, "CPT_7_Raw9.xlsx", "Header", "predrill depth", 1.2, "stated"
    )

    whole = extracted.picture()

    assert tuple(picture.read_sheets(extracted.connection)) == whole.sheets
    assert (
        tuple(picture.read_sheets(extracted.connection, whole.records)) == whole.sheets
    )
    assert len(whole.sheets) == 3


def test_a_profile_says_what_kind_of_file_it_is_from(extracted: Extracted) -> None:
    record = extracted.record(7, source_type="DMT")
    extracted.profile(record, "s.xlsx", [(1.5, 180.0), (2.5, 210.0)])
    extracted.profile(
        record,
        "t.ags",
        [(1.0, 150.0), (2.0, 160.0)],
        "DMTT",
        source_kind="AGS file",
        location="SDMT-01, test 1",
    )

    made = extracted.picture().profiles

    assert [(profile.source_file, profile.source_kind) for profile in made] == [
        ("s.xlsx", "file of the investigation"),
        ("t.ags", "AGS file"),
    ]


def test_a_dilatometer_test_comes_with_its_readings(extracted: Extracted) -> None:
    record = extracted.record(7, source_type="DMT")
    readings = [
        (0.2, 120.0, 310.0, None, 125.0, 270.0, None),
        (0.4, 150.0, 420.0, 30.0, 152.0, 380.0, 45.0),
    ]
    test = extracted.dilatometer(
        record, "D.ags", readings, "DMTT", "SDMT-01", "2", "AGS file"
    )

    [made] = extracted.picture().dilatometers

    assert (made.dilatometer_id, made.record_id) == (test, record)
    assert (made.source_file, made.source_sheet) == ("D.ags", "DMTT")
    assert (made.source_kind, made.test_name, made.push) == (
        "AGS file",
        "SDMT-01",
        "2",
    )
    assert made.readings == tuple(readings)


def test_each_kind_is_ordered_by_its_own_key(extracted: Extracted) -> None:
    record = extracted.record(7, source_type="DMT")
    extracted.sounding(record, "CPT_7_Raw10.csv", None, trace(DEPTHS))
    extracted.sounding(record, "CPT_7_Raw9.xlsx", "Data", trace(DEPTHS))
    extracted.borehole(record, "PDF", file="BH_7_Raw10.pdf")
    extracted.borehole(record, "AGS", file="BH_7_Raw9.ags")
    extracted.profile(record, "s.xlsx", [(1.5, 180.0)], sheet="Vs")
    extracted.profile(record, "s.xlsx", [(1.5, 190.0)], sheet="Vp", wave="P")
    reading = [(0.2, 120.0, 310.0, None, 125.0, 270.0, None)]
    extracted.dilatometer(record, "d.xlsx", reading, name="S1", push="10")
    extracted.dilatometer(record, "d.xlsx", reading, name="S1", push="9")

    made = extracted.picture()
    records = made.records
    [of_the_record] = records.values()

    for found, order in (
        (made.sheets, picture.sheet_order),
        (made.holes, picture.hole_order),
        (made.profiles, picture.profile_order),
        (made.dilatometers, picture.dilatometer_order),
    ):
        keys = [order(records, item) for item in found]  # ty: ignore[invalid-argument-type]
        assert keys == sorted(keys)
        assert len(set(keys)) == len(keys) == 2
    assert [sheet.source_file for sheet in made.sheets] == [
        "CPT_7_Raw9.xlsx",
        "CPT_7_Raw10.csv",
    ]
    assert [hole.source_file for hole in made.holes] == [
        "BH_7_Raw9.ags",
        "BH_7_Raw10.pdf",
    ]
    assert [test.push for test in made.dilatometers] == ["9", "10"]
    assert picture.hole_order(records, made.holes[0]) == picture.source_order(
        of_the_record, "BH_7_Raw9.ags"
    )
    assert picture.sheet_order(records, made.sheets[0]) == picture.source_order(
        of_the_record, "CPT_7_Raw9.xlsx", "Data"
    )


def test_the_dilatometer_tests_are_in_the_order_of_the_source(
    extracted: Extracted,
) -> None:
    reading = [(0.2, 120.0, 310.0, None, 125.0, 270.0, None)]
    later = extracted.record(8, source_type="DMT")
    earlier = extracted.record(7, source_type="DMT")
    extracted.dilatometer(later, "DMT_8_Raw01.xlsx", reading)
    extracted.dilatometer(earlier, "DMT_7_Raw10.xlsx", reading)
    extracted.dilatometer(earlier, "DMT_7_Raw9.xlsx", reading)

    made = extracted.picture().dilatometers

    assert [test.source_file for test in made] == [
        "DMT_7_Raw9.xlsx",
        "DMT_7_Raw10.xlsx",
        "DMT_8_Raw01.xlsx",
    ]


def test_a_cache_keeps_what_was_used_last_up_to_its_bound() -> None:
    cache: OrderedDict[int, tuple] = OrderedDict()
    made: list[int] = []

    def make(key: int) -> Callable[[], tuple]:
        return lambda: (made.append(key), (key,))[1]

    assert picture._kept(cache, 1, 2, make(1)) == (1,)
    picture._kept(cache, 2, 2, make(2))
    # A key that is used again is the last to go.
    assert picture._kept(cache, 1, 2, make(1)) == (1,)
    picture._kept(cache, 3, 2, make(3))

    assert list(cache) == [1, 3]
    assert made == [1, 2, 3]
    picture._kept(cache, 2, 2, make(2))
    assert made == [1, 2, 3, 2]
    # Something kept that is empty is kept: only what is missing is made.
    picture._kept(cache, 9, 2, lambda: ())
    assert picture._kept(cache, 9, 2, lambda: pytest.fail("made again")) == ()


def test_the_readings_keep_no_more_traces_and_tests_than_their_bounds(
    extracted: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(picture, "_TRACES_KEPT", 1)
    monkeypatch.setattr(picture, "_TESTS_KEPT", 1)
    record = extracted.record(7)
    first = extracted.sounding(record, "a.csv", None, trace(DEPTHS))
    second = extracted.sounding(record, "b.csv", None, trace(DEPTHS))
    hole = extracted.borehole(record, "AGS", tests=[(1.5, "12")])
    other = extracted.borehole(record, "PDF", tests=[(1.5, "12")])
    readings = extracted.readings()
    for cpt in (first, second):
        readings.trace(cpt)
    for borehole in (hole, other):
        readings.tests(borehole)
    extracted.connection.execute("delete from cpt_reading")
    extracted.connection.execute("delete from spt_test")

    # The last of each is kept; the one before was let go and is read anew.
    assert len(readings.trace(second)) == len(DEPTHS)
    assert len(readings.trace(first)) == 0
    assert readings.tests(other) == [(1.5, 12.0, None, None, None)]
    assert readings.tests(hole) == []
