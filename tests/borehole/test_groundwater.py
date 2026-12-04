"""Choosing a borehole's groundwater depth from the water readings of an AGS file."""

from datetime import datetime

import pandas as pd
import pytest

from geotech_extract.borehole import groundwater
from geotech_extract.borehole.groundwater import GroundwaterLevel, Reading


def table(columns: list[str], *rows: tuple[str, ...]) -> pd.DataFrame:
    """Build a group as the AGS parser returns one: units, types, then data."""
    blank = [""] * len(columns)
    body = [["UNIT", *blank], ["TYPE", *blank], *(["DATA", *row] for row in rows)]
    return pd.DataFrame(body, columns=pd.Index(["HEADING", *columns]))


def strike(depth: str, time: str = "") -> Reading:
    return Reading("WSTG_DPTH", depth, time, "")


def choose(*readings: Reading, hole_depth_m: float | None = 20.0) -> GroundwaterLevel:
    return groundwater.choose_level(readings, hole_depth_m, 0, 1000)


def decisions(level: GroundwaterLevel) -> list[tuple[object, ...]]:
    return [
        (row["depth_m"], row["usable"], row["rejection_reason"], row["adopted"])
        for row in level.rows
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2012-08-28T18:30", datetime(2012, 8, 28, 18, 30)),
        ("2012-08-28T18:30:15", datetime(2012, 8, 28, 18, 30, 15)),
        ("2012-08-28T18:30:00+12:00", datetime(2012, 8, 28, 18, 30)),
        ("2012-08-28 18:30", datetime(2012, 8, 28, 18, 30)),
        (" 2012-08-28 ", datetime(2012, 8, 28)),
        ("14/10/2012 8:00:00 a.m.", datetime(2012, 10, 14, 8)),
        ("14/10/2012 5:00:00 PM", datetime(2012, 10, 14, 17)),
        ("7/09/2012 12:15:00 am", datetime(2012, 9, 7, 0, 15)),
        ("7/09/2012 12:15:00 pm", datetime(2012, 9, 7, 12, 15)),
        ("28/09/2012", datetime(2012, 9, 28)),
        ("28/09/2012 17:45", datetime(2012, 9, 28, 17, 45)),
        ("18/07/2024 1600", datetime(2024, 7, 18, 16)),
        ("22/07/2024 0938", datetime(2024, 7, 22, 9, 38)),
        ("13/12/2021 0000", datetime(2021, 12, 13)),
        ("13/12/2021 093815", datetime(2021, 12, 13, 9, 38, 15)),
    ],
)
def test_times_are_read_in_the_forms_the_files_use(
    text: str, expected: datetime
) -> None:
    assert groundwater.parse_time(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        "<blank>",
        "yesterday",
        "31/02/2012",
        "2012-13-01",
        "1/1/2012 25:00",
        "1/1/2012 13:00 pm",
        "1/1/2012 2460",
        "1900-01-01T00:00",
        "01/01/1900",
        "0201-08-07",
    ],
)
def test_text_that_is_not_a_time_is_undated(text: str) -> None:
    assert groundwater.parse_time(text) is None


STRIKES = table(
    ["LOCA_ID", "WSTG_DPTH"], ("BH01", "1.10"), ("BH02", "2.20"), ("BH01", "3.30")
)


def depths(rows: pd.DataFrame) -> list[str]:
    return list(rows["WSTG_DPTH"])


def test_a_group_without_a_location_column_is_all_the_boreholes_own() -> None:
    group = table(["WSTG_DPTH"], ("1.10",), ("2.20",))

    assert depths(groundwater.own_rows(group, ["BH01", "BH02"], "BH01")) == [
        "1.10",
        "2.20",
    ]


def test_the_matched_borehole_is_picked_from_a_file_that_names_several() -> None:
    own = groundwater.own_rows(STRIKES, ["BH01", "BH02"], " bh01")

    assert depths(own) == ["1.10", "3.30"]


def test_no_row_is_taken_when_a_file_names_several_and_none_matched() -> None:
    assert groundwater.own_rows(STRIKES, ["BH01", "BH02"], None).empty


def test_a_group_that_holds_only_another_borehole_gives_no_rows() -> None:
    others = table(["LOCA_ID", "WSTG_DPTH"], ("BH02", "2.20"))

    assert groundwater.own_rows(others, ["BH01"], None).empty
    assert groundwater.own_rows(others, ["BH01", "BH02"], "BH01").empty


def test_the_only_borehole_named_is_the_files_own() -> None:
    assert depths(groundwater.own_rows(STRIKES, ["BH02"], None)) == ["2.20"]


def test_a_file_that_names_no_borehole_keeps_a_group_of_one_location() -> None:
    one = table(["LOCA_ID", "WSTG_DPTH"], ("BH05", "1.10"), ("BH05 ", "3.30"))

    assert depths(groundwater.own_rows(one, [], None)) == ["1.10", "3.30"]
    assert groundwater.own_rows(STRIKES, [], None).empty


def test_an_older_file_names_its_borehole_in_hole_id() -> None:
    group = table(["HOLE_ID", "WSTG_DPTH"], ("BH01", "1.10"), ("BH02", "2.20"))

    assert depths(groundwater.own_rows(group, ["BH01", "BH02"], "BH02")) == ["2.20"]


TABLES = {
    "ISPT": table(
        ["LOCA_ID", "ISPT_TOP", "ISPT_WAT"],
        ("BH01", "1.50", ""),
        ("BH01", "3.00", "2.75"),
        ("BH02", "14.50", "9.00"),
    ),
    "WSTG": table(
        ["LOCA_ID", "WSTG_DPTH", "WSTG_DTIM", "WSTG_REM"],
        ("BH01", "3.20", "2020-03-02T09:00", "Waterlevel"),
        ("BH02", "0.80", "", ""),
        ("BH01", "  ", "", ""),
        ("BH01", "0.00", "", "seepage"),
    ),
    "PTIM": table(
        ["LOCA_ID", "PTIM_DTIM", "PTIM_DPTH", "PTIM_WAT", "PTIM_REM"],
        ("BH01", "2020-03-01T17:00", "6.00", "dry", "end of shift"),
        ("BH01", "2020-03-02T08:00", "-999.00", "4.10", ""),
    ),
    "LOCA": table(["LOCA_ID", "LOCA_FDEP"], ("BH01", "10.00"), ("BH02", "25.00")),
    "HDPH": table(["LOCA_ID", "HDPH_BASE"], ("BH01", "4.00"), ("BH01", "unknown")),
    "GEOL": table(["LOCA_ID", "GEOL_BASE"], ("BH01", "10.45"), ("BH01", "")),
}


def test_readings_come_from_strikes_then_progress_then_spt_rows() -> None:
    readings = groundwater.read_readings(TABLES, ["BH01", "BH02"], "BH01")

    assert readings == [
        Reading("WSTG_DPTH", "3.20", "2020-03-02T09:00", "Waterlevel"),
        Reading("WSTG_DPTH", "0.00", "", "seepage"),
        Reading("PTIM_WAT", "dry", "2020-03-01T17:00", "end of shift"),
        Reading("PTIM_WAT", "4.10", "2020-03-02T08:00", ""),
        Reading("ISPT_WAT", "2.75", "", ""),
    ]


def test_an_older_file_gives_the_time_as_a_date_and_a_time_of_day() -> None:
    tables = {
        "PTIM": table(
            ["HOLE_ID", "PTIM_DATE", "PTIM_TIME", "PTIM_DEP", "PTIM_WAT", "PTIM_REM"],
            ("BH301", "18/07/2024", "1600", "", "2.1", ""),
            ("BH301", "22/07/2024", "", "", "0.9", "morning"),
            ("BH301", "", "", "", "1.4", ""),
            ("BH302", "17/07/2024", "0800", "", "0.3", ""),
        ),
        "HOLE": table(["HOLE_ID", "HOLE_FDEP"], ("BH301", "30.5"), ("BH302", "40")),
    }

    assert groundwater.read_readings(tables, ["BH301", "BH302"], "BH301") == [
        Reading("PTIM_WAT", "2.1", "18/07/2024 1600", ""),
        Reading("PTIM_WAT", "0.9", "22/07/2024", "morning"),
        Reading("PTIM_WAT", "1.4", "", ""),
    ]
    assert groundwater.borehole_depth(tables, ["BH301", "BH302"], "BH301") == 30.5
    level = groundwater.groundwater_level(tables, ["BH301", "BH302"], "BH301", 0, 1000)
    assert level.adopted_m == 2.1
    assert level.rows[0]["adoption_basis"] == "earliest dated"
    assert level.rows[0]["time"] == "2024-07-18T16:00:00"


def test_a_newer_files_own_time_column_is_used_when_it_has_both_kinds() -> None:
    tables = {
        "PTIM": table(
            ["LOCA_ID", "PTIM_DTIM", "PTIM_DATE", "PTIM_TIME", "PTIM_DPTH", "PTIM_DEP"]
            + ["PTIM_WAT"],
            ("BH01", "2020-03-01T17:00", "02/03/2020", "0800", "", "12.5", "4.10"),
            ("BH01", "", "02/03/2020", "0800", "", "", "3.00"),
        )
    }

    assert groundwater.read_readings(tables, ["BH01"], None) == [
        Reading("PTIM_WAT", "4.10", "2020-03-01T17:00", ""),
        Reading("PTIM_WAT", "3.00", "02/03/2020 0800", ""),
    ]
    assert groundwater.borehole_depth(tables, ["BH01"], None) == 12.5


def test_groups_and_columns_a_file_lacks_give_no_readings() -> None:
    tables = {
        "WSTG": table(["LOCA_ID", "WSTG_REM"], ("BH01", "none seen")),
        "PTIM": table(["LOCA_ID", "PTIM_WAT"], ("BH01", "1.25")),
    }

    assert groundwater.read_readings({}, ["BH01"], None) == []
    assert groundwater.read_readings(tables, ["BH01"], None) == [
        Reading("PTIM_WAT", "1.25", "", "")
    ]


def test_the_boreholes_depth_is_the_deepest_its_own_rows_show() -> None:
    assert groundwater.borehole_depth(TABLES, ["BH01", "BH02"], "BH01") == 10.45
    assert groundwater.borehole_depth(TABLES, ["BH01", "BH02"], "BH02") == 25.0


def test_a_file_without_a_usable_depth_has_no_borehole_depth() -> None:
    tables = {
        "PTIM": table(["LOCA_ID", "PTIM_DPTH"], ("BH01", "-999.00"), ("BH01", "0.00")),
        "LOCA": table(["LOCA_ID", "LOCA_FDEP"], ("BH01", ""), ("BH01", "deep")),
    }

    assert groundwater.borehole_depth(tables, ["BH01"], None) is None
    assert groundwater.borehole_depth({}, ["BH01"], None) is None


def test_the_only_usable_reading_is_adopted() -> None:
    level = choose(strike("3.20", "2020-03-02T09:00"))

    assert level.adopted_m == 3.2
    assert level.rows == [
        {
            "source": "WSTG_DPTH",
            "raw_value": "3.20",
            "raw_time": "2020-03-02T09:00",
            "remark": "",
            "depth_m": 3.2,
            "time": "2020-03-02T09:00:00",
            "hole_depth_m": 20.0,
            "usable": True,
            "rejection_reason": None,
            "adopted": True,
            "adoption_basis": "only usable reading",
            "usable_readings": 1,
            "usable_spread_m": 0.0,
        }
    ]


def test_the_earliest_dated_reading_is_adopted_over_a_shallower_later_one() -> None:
    level = choose(
        strike("0.70", "2020-03-03T08:00"),
        strike("2.90", "2/03/2020 8:00:00 a.m."),
        strike("1.80", "2020-03-04"),
    )

    assert level.adopted_m == 2.9
    assert [row["adopted"] for row in level.rows] == [False, True, False]
    assert [row["adoption_basis"] for row in level.rows] == [
        None,
        "earliest dated",
        None,
    ]
    assert {row["usable_readings"] for row in level.rows} == {3}
    assert {row["usable_spread_m"] for row in level.rows} == {2.2}


def test_readings_at_the_same_earliest_time_give_the_shallower() -> None:
    level = choose(
        strike("2.90", "2020-03-02"),
        strike("1.40", "2020-03-02"),
        strike("0.50", "2020-03-05"),
    )

    assert level.adopted_m == 1.4


def test_a_dated_reading_is_adopted_over_a_shallower_undated_one() -> None:
    level = choose(strike("0.70"), strike("2.90", "2020-03-02T09:00"))

    assert level.adopted_m == 2.9
    assert level.rows[1]["adoption_basis"] == "earliest dated"


def test_a_placeholder_date_does_not_count_as_the_earliest_time() -> None:
    level = choose(
        strike("2.90", "1900-01-01T00:00"),
        strike("1.80", "2020-03-02T09:00"),
        strike("0.70", "2020-03-05T09:00"),
    )

    assert level.adopted_m == 1.8
    assert [row["time"] for row in level.rows] == [
        None,
        "2020-03-02T09:00:00",
        "2020-03-05T09:00:00",
    ]


def test_the_shallowest_reading_is_adopted_when_none_is_dated() -> None:
    level = choose(strike("2.90"), strike("0.70", "sometime"), strike("0.70"))

    assert level.adopted_m == 0.7
    assert [row["adopted"] for row in level.rows] == [False, True, False]
    assert level.rows[1]["adoption_basis"] == "shallowest, none dated"
    assert level.rows[1]["time"] is None


@pytest.mark.parametrize(
    ("raw_value", "depth_m", "reason"),
    [
        ("dry", None, "not a number"),
        ("nan", None, "not a number"),
        ("inf", None, "not a number"),
        ("-1.2", -1.2, "negative"),
        ("0.00", 0.0, "zero"),
        ("1500", 1500.0, "outside the allowed bounds"),
        ("75.00", 75.0, "deeper than the borehole"),
    ],
)
def test_a_reading_that_cannot_be_a_water_depth_is_rejected(
    raw_value: str, depth_m: float | None, reason: str
) -> None:
    level = choose(strike(raw_value, "2020-03-01"), strike("3.20", "2020-03-02"))

    assert level.adopted_m == 3.2
    assert decisions(level) == [
        (depth_m, False, reason, False),
        (3.2, True, None, True),
    ]
    assert level.rows[0]["usable_readings"] == 1
    assert level.rows[1]["adoption_basis"] == "only usable reading"


def test_the_allowed_bounds_are_the_ones_given() -> None:
    level = groundwater.choose_level([strike("2.50"), strike("1.50")], 20.0, 2, 1000)

    assert decisions(level) == [
        (2.5, True, None, True),
        (1.5, False, "outside the allowed bounds", False),
    ]


def test_a_reading_at_the_bottom_of_the_borehole_is_usable() -> None:
    assert choose(strike("15.45"), hole_depth_m=15.45).adopted_m == 15.45
    assert choose(strike("15.46"), hole_depth_m=15.45).adopted_m is None


def test_the_depth_check_is_skipped_when_the_boreholes_depth_is_unknown() -> None:
    level = choose(strike("75.00"), hole_depth_m=None)

    assert level.adopted_m == 75.0
    assert level.rows[0]["hole_depth_m"] is None


def test_nothing_is_adopted_when_no_reading_is_usable() -> None:
    level = choose(strike("dry"), strike("0.00"))

    assert level.adopted_m is None
    assert decisions(level) == [
        (None, False, "not a number", False),
        (0.0, False, "zero", False),
    ]
    assert [row["usable_readings"] for row in level.rows] == [0, 0]
    assert [row["usable_spread_m"] for row in level.rows] == [None, None]


def test_a_borehole_without_readings_has_no_level() -> None:
    assert choose() == GroundwaterLevel(None, [])


def test_a_files_tables_give_its_level() -> None:
    level = groundwater.groundwater_level(TABLES, ["BH01", "BH02"], "BH01", 0, 1000)

    assert level.adopted_m == 4.1
    assert decisions(level) == [
        (3.2, True, None, False),
        (0.0, False, "zero", False),
        (None, False, "not a number", False),
        (4.1, True, None, True),
        (2.75, True, None, False),
    ]
    assert {row["hole_depth_m"] for row in level.rows} == {10.45}
    assert list(level.rows[0]) == list(groundwater.REPORT_COLUMNS[2:])


def test_other_progress_columns_and_monitoring_readings_are_read() -> None:
    tables = {
        "PTIM": table(
            ["LOCA_ID", "PTIM_DTIM", "PTIM_WAT1", "PTIM_WAT2", "PTIM_WAT", "PTIM_REM"],
            ("BH01", "2018-05-30T07:30", "GNE", "", "", "morning"),
            ("BH01", "2018-05-30T16:45", "", "4.9", "", ""),
        ),
        "ISPT": table(["LOCA_ID", "ISPT_TOP", "ISPT_WAT"], ("BH01", "6.00", "5.20")),
        "MOND": table(
            ["LOCA_ID", "MOND_DTIM", "MOND_TYPE", "MOND_RDNG", "MOND_UNIT", "MOND_REM"],
            ("BH01", "2018-06-19T09:57", "WDEP", "1.980", "m", "standpipe"),
            ("BH01", "2018-06-19T09:57", "Piezometer", "2.1", "", ""),
            ("BH01", "2018-06-19T10:00", "GPRS", "101.3", "kPa", ""),
            ("BH02", "2018-06-19T10:05", "wdep ", "0.500", "m", ""),
        ),
    }

    readings = groundwater.read_readings(tables, ["BH01", "BH02"], "BH01")

    assert readings == [
        Reading("PTIM_WAT1", "GNE", "2018-05-30T07:30", "morning"),
        Reading("PTIM_WAT2", "4.9", "2018-05-30T16:45", ""),
        Reading("ISPT_WAT", "5.20", "", ""),
        Reading("MOND_RDNG", "1.980", "2018-06-19T09:57", "standpipe"),
    ]
    level = groundwater.groundwater_level(tables, ["BH01", "BH02"], "BH01", 0, 1000)
    # The depth noted while drilling is earlier than the standpipe reading.
    assert level.adopted_m == 4.9
    assert decisions(level)[0] == (None, False, "not a number", False)
    assert groundwater.read_readings(tables, ["BH01", "BH02"], "BH02") == [
        Reading("MOND_RDNG", "0.500", "2018-06-19T10:05", "")
    ]


def test_a_monitoring_group_without_a_type_column_gives_no_readings() -> None:
    tables = {"MOND": table(["LOCA_ID", "MOND_DTIM", "MOND_RDNG"], ("BH01", "", "2.1"))}

    assert groundwater.read_readings(tables, ["BH01"], None) == []


@pytest.mark.parametrize("raw_value", ["1_5", "1e2", "0x10", "1,5", "½"])
def test_only_plain_decimal_text_is_a_number(raw_value: str) -> None:
    level = choose(strike(raw_value), strike("3.20"))

    assert decisions(level)[0] == (None, False, "not a number", False)
    assert choose(strike(" +2.50 "), strike(".5")).adopted_m == 0.5


def standpipe(depth: str, time: str = "") -> Reading:
    return Reading("MOND_RDNG", depth, time, "")


def test_a_standpipe_reading_is_adopted_only_when_drilling_gave_none() -> None:
    # A standpipe reading dated before the hole was drilled is a slip in the
    # source; it must not displace what was seen during drilling.
    level = choose(
        strike("1.77", "2014-08-27T08:30"), standpipe("1.010", "2014-08-19T09:45")
    )

    assert level.adopted_m == 1.77
    assert [(row["adopted"], row["adoption_basis"]) for row in level.rows] == [
        (True, "only reading made during drilling"),
        (False, None),
    ]
    assert {row["usable_readings"] for row in level.rows} == {2}

    several = choose(
        strike("3.42", "2014-08-26T07:30"),
        strike("2.57", "2014-08-27T08:10"),
        standpipe("0.520", "2014-08-19T11:35"),
    )
    assert several.adopted_m == 3.42
    assert several.rows[0]["adoption_basis"] == "earliest dated"


def test_standpipe_readings_alone_follow_the_same_rule() -> None:
    level = choose(standpipe("3.99", "2019-05-09"), standpipe("4.2", "2019-04-11"))

    assert level.adopted_m == 4.2
    assert level.rows[1]["adoption_basis"] == "earliest dated"
    assert choose(standpipe("0.65")).rows[0]["adoption_basis"] == "only usable reading"
    # A reading from drilling that cannot be used does not stand in the way.
    assert choose(strike("dry"), standpipe("0.65")).adopted_m == 0.65


def test_a_standpipe_reading_in_another_unit_is_not_a_depth_in_metres() -> None:
    tables = {
        "MOND": table(
            ["LOCA_ID", "MOND_DTIM", "MOND_TYPE", "MOND_RDNG", "MOND_UNIT"],
            ("BH01", "2018-06-19", "WDEP", "1.980", "m"),
            ("BH01", "2018-06-20", "WDEP", "2.050", " M "),
            ("BH01", "2018-06-21", "WDEP", "2.100", ""),
            ("BH01", "2018-06-22", "WDEP", "6.50", "ft"),
            ("BH01", "2018-06-23", "WDEP", "12.3", "mAOD"),
        )
    }

    readings = groundwater.read_readings(tables, ["BH01"], None)

    assert [reading.raw_value for reading in readings] == ["1.980", "2.050", "2.100"]


@pytest.mark.parametrize(
    ("cell", "number"),
    [(None, None), (float("nan"), None), (pd.NA, None), (2.5, 2.5), (" 2.50 ", 2.5)],
)
def test_a_cell_that_is_not_text_is_read_as_its_text_is(
    cell: object, number: float | None
) -> None:
    # A cell that is not there is no number, as _cell makes it empty text.
    assert groundwater._number(cell) == number
