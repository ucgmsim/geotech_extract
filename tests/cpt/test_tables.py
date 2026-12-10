"""Finding the table of a sounding in the cells of a sheet."""

import dataclasses
from typing import Any

import pytest

from geotech_extract.config import load_defaults
from geotech_extract.cpt import names as cpt_names
from geotech_extract.cpt import tables
from geotech_extract.parameters import cpt_parameters

RULES = tables.Rules.of(cpt_parameters(load_defaults()["parameters"]))
# The same, but a table whose names are not a listed combination is taken.
TAKING = dataclasses.replace(RULES, take_unlisted=True)
ROWS = 12


def _data(columns: int, rows: int = ROWS) -> list[list[Any]]:
    """Rows of numbers: a depth that goes up, then a different value a column."""
    return [
        [
            round(0.02 * row, 2),
            *(round(row + 0.1 * column, 1) for column in range(1, columns)),
        ]
        for row in range(1, rows + 1)
    ]


def _table(grid: tables.Grid, rules: tables.Rules = RULES) -> tables.Table:
    found = tables.find_table(grid, rules)
    assert isinstance(found, tables.Table), found
    return found


def _no_table(grid: tables.Grid, rules: tables.Rules = RULES) -> tables.NoTable:
    found = tables.find_table(grid, rules)
    assert isinstance(found, tables.NoTable), found
    return found


def _places(table: tables.Table) -> dict[str, int]:
    return {quantity: column.index for quantity, column in table.columns.items()}


def test_the_names_stand_directly_above_the_data() -> None:
    grid = [
        ["Project:", "A road", None, None],
        [None, None, None, None],
        ["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (kPa)"],
        *_data(4),
    ]

    table = _table(grid)

    assert table.names_row == 2
    assert table.data_rows == tuple(range(3, 3 + ROWS))
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert [table.columns[q].factor for q in ("depth", "qc", "fs", "u")] == [
        1.0,
        1.0,
        0.001,
        0.001,
    ]
    assert table.listed
    assert table.columns["fs"].header == "fs (kPa)"


def test_units_may_stand_in_a_row_under_the_names() -> None:
    grid = [
        ["Depth", "Cone", "Friction", "Pore 2", "SlopeOmni"],
        ["m", "MPa", "kPa", "MPa", "Deg"],
        *_data(5),
    ]

    table = _table(grid)

    assert table.data_rows[0] == 2
    assert [table.columns[q].unit for q in ("depth", "qc", "fs", "u")] == [
        "m",
        "mpa",
        "kpa",
        "mpa",
    ]


def test_a_blank_row_may_stand_between_the_header_and_the_data() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2", "I"],
        ["[m]", "[MPa]", "[MPa]", "[MPa]", "[°]"],
        ["", "", "", "", ""],
        *_data(5),
    ]

    table = _table(grid)

    assert table.data_rows[0] == 3
    assert table.columns["u"].unit == "mpa"


def test_a_logger_sheet_with_its_units_one_cell_to_the_right() -> None:
    # The names stand in two rows; the row of units also names the quantities
    # and is one cell to the right of the columns. Notes above hold the names.
    grid = [
        ["Zero", "qc", "fs", "u2", "after", "the", "test", None, None, None],
        ["Depth", "of", "the", "water", None, None, None, None, None, None],
        [None] * 10,
        ["Operator", "GDSNZ", None, None, None, None, None, None, None, None],
        [
            "Depth",
            "Channel 1",
            "Channel 2",
            "Channel 3",
            "Channel 4",
            "Channel 5",
            "Channel 6",
            None,
            None,
            "Speed",
        ],
        [None, "qc", "fs", "u2", "Incl.X", "Incl.Y", "T", None, None, None],
        [
            "m",
            "(Meter)",
            "qc (MN/m²)",
            "fs (kN/m²)",
            "u2 (kN/m²)",
            "° (Ix)",
            "° (Iy)",
            "° (°C)",
            "()",
            "Cm/s",
        ],
        *[[*row, "Disabled", 0] for row in _data(8)],
    ]

    table = _table(grid)

    assert table.names_row == 5
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert [table.columns[q].unit for q in ("depth", "qc", "fs", "u")] == [
        "m",
        "mn/m2",
        "kn/m2",
        "kn/m2",
    ]
    assert table.header_rows == (4, 5, 6)


def test_names_beyond_a_blank_row_are_not_part_of_the_header() -> None:
    grid = [
        ["fs", "qc", "Depth", None],
        [None, None, None, None],
        ["Depth", "qc", "fs", "u2"],
        *_data(4),
    ]

    table = _table(grid)

    assert table.names_row == 2
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}


def test_of_two_depths_the_listed_combination_says_which() -> None:
    grid = [
        ["Site", "Example Resource Recovery Park", None, None, None, None, None],
        [None] * 7,
        [
            "Penetration Length (m)",
            "Penetration Depth (m)",
            "qc (MPa)",
            "fs (MPa)",
            "u (MPa)",
            "fs (kPa)",
            "Rf (%)",
        ],
        *_data(7),
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 1, "qc": 2, "fs": 3, "u": 4}
    assert table.listed


def test_a_column_is_taken_by_its_whole_name() -> None:
    grid = [
        [
            "PointID",
            "Depth",
            "Cone_Resistance",
            "Filtered_Cone_Resistance",
            "Friction_Ratio",
            "Friction_Angle_1",
            "Sleeve_Friction_Resistance",
            "Porewater_Pressure_1",
            "Porewater_Pressure_2",
        ],
        *[["BH1", *row[:6], None, row[6]] for row in _data(7)],
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 1, "qc": 2, "fs": 6, "u": 8}


def test_a_table_without_a_pore_pressure_is_a_table() -> None:
    grid = [["Depth (m)", "qc (MPa)", "fs (MPa)", "Incl. X", "Incl. Y"], *_data(5)]

    table = _table(grid)

    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2}
    assert table.listed


def test_a_pore_pressure_column_without_numbers_is_left_out_with_a_note() -> None:
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *[[*row[:3], None] for row in _data(4)],
    ]

    table = _table(grid)

    assert "u" not in table.columns
    assert table.notes == ("the column 'u2 (MPa)' holds too few numbers",)


def test_readings_set_at_the_depth_of_the_sleeve_are_taken_first() -> None:
    # One make of logger writes each reading twice: as logged, and "clean",
    # with the sleeve friction moved to the depth at which the sleeve was.
    grid = [
        [
            "Depth (m)",
            "qc Clean (MPa)",
            "fs Clean (MPa)",
            "u2 Clean (MPa)",
            "Remarks",
            "qc (MPa)",
            "fs (MPa)",
            "u2 (MPa)",
        ],
        *[[*row[:4], None, *row[4:]] for row in _data(7)],
    ]

    assert _places(_table(grid)) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}


def test_a_normalised_pore_pressure_named_u2_is_not_the_measurement() -> None:
    # An interpretation program writes the measured pore pressure as "u" and,
    # among its results, a normalised one as "U2".
    grid = [
        ["No", "Depth (m)", "qc (MPa)", "fs (kPa)", "u (kPa)", "qt (MPa)", "Bq", "U2"],
        *[[place, *row] for place, row in enumerate(_data(7))],
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 1, "qc": 2, "fs": 3, "u": 4}
    assert table.listed


def test_a_depth_named_top() -> None:
    grid = [
        ["POINT_ID", "ITEM", "TOP", "qc", "qcClean", "fs", "fsClean", "u2", "u2Clean"],
        *[["CPT01", 1, *row] for row in _data(7)],
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 2, "qc": 4, "fs": 6, "u": 8}
    assert table.listed


def test_cleaned_readings_are_taken_where_they_are_all_there_is() -> None:
    grid = [
        ["Depth (m)", "qc Clean (MPa)", "fs Clean (MPa)", "u2 Clean (MPa)"],
        *_data(4),
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert table.listed


def test_names_not_seen_together_are_refused() -> None:
    grid = [["H [m]", "Cone (MPa)", "fs [MPa]", "pwp"], *_data(4)]

    refused = _no_table(grid)

    assert refused.reason == (
        "the names 'h', 'cone', 'fs', 'pwp' have not been seen together in a header"
    )
    assert refused.header == tuple(grid[0])


def test_names_not_seen_together_can_be_taken_and_are_then_flagged() -> None:
    grid = [["H [m]", "Cone (MPa)", "fs [MPa]", "pwp"], *_data(4)]

    table = _table(grid, TAKING)

    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert not table.listed
    assert "this combination of names has not been seen before" in table.notes


def test_a_pore_pressure_new_to_the_other_names_makes_the_combination_new() -> None:
    # "depth, qc, sleeve" is listed without a pore pressure, but this header
    # has one: the table is not read as the one that is listed.
    grid = [["Depth", "qc", "Sleeve", "Pore pressure"], *_data(4)]

    assert _no_table(grid).reason == (
        "the names 'depth', 'qc', 'sleeve', 'pore pressure' have not been seen "
        "together in a header"
    )
    assert _places(_table(grid, TAKING)) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}


@pytest.mark.parametrize(
    ("header", "places"),
    [
        # Clean readings whose pore pressure has no clean column of its own.
        (
            [
                "Depth (m)",
                "qc Clean",
                "fs Clean",
                "Rf",
                "qc (MPa)",
                "fs (MPa)",
                "u2 (MPa)",
            ],
            {"depth": 0, "qc": 1, "fs": 2, "u": 6},
        ),
        (
            ["Depth", "qcClean", "fsClean", "uClean"],
            {"depth": 0, "qc": 1, "fs": 2, "u": 3},
        ),
        (
            ["Rec", "Depth", "Time", "Cone", "Friction", "SlopeOmni", "Pore"],
            {"depth": 1, "qc": 3, "fs": 4, "u": 6},
        ),
        (
            [
                "Depth",
                "Cone resistance (qc)",
                "Friction resistance (fs)",
                "Shoulder porewater pressure (u2)",
                "Face porewater pressure (u1)",
            ],
            {"depth": 0, "qc": 1, "fs": 2, "u": 3},
        ),
        (
            ["Depth", "Tip resistance", "Local friction", "Pore shoulder", "Speed"],
            {"depth": 0, "qc": 1, "fs": 2, "u": 3},
        ),
        (
            [
                "Penetration Length (m)",
                "Corrected Depth (m)",
                "qc (MPa)",
                "fs (kPa)",
                "u (kPa)",
            ],
            {"depth": 1, "qc": 2, "fs": 3, "u": 4},
        ),
        (["D", "QC", "FS", "U", "TA", "O"], {"depth": 0, "qc": 1, "fs": 2, "u": 3}),
        (["depth", "Qc", "Sleeve", "ratio"], {"depth": 0, "qc": 1, "fs": 2}),
        (["Depth", "Resist", "Frict"], {"depth": 0, "qc": 1, "fs": 2}),
    ],
)
def test_combinations_found_in_the_source_are_listed(
    header: list[object], places: dict[str, int]
) -> None:
    table = _table([header, *_data(len(header))])

    assert _places(table) == places
    assert table.listed


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        (
            ["Test no", "Depth(m)", "Blows", "Torque(Nm)"],
            "no row names two of the depth, the cone resistance and the sleeve friction",
        ),
        (
            ["Depth [cm]", "Time [s]", "U2 [kPa]", "qc [MPa]"],
            "the header names no sleeve friction",
        ),
        (
            ["Tip qcn (atm)", "qc", "fs", "Ic"],
            "the header names no depth",
        ),
    ],
)
def test_a_sheet_that_is_not_a_sounding(header: list[object], reason: str) -> None:
    refused = _no_table([header, *_data(4)])

    assert refused.reason == reason
    assert refused.header == tuple(header)


def test_a_sheet_of_numbers_without_names() -> None:
    refused = _no_table(_data(4))

    assert refused.reason == (
        "no row names two of the depth, the cone resistance and the sleeve friction"
    )
    assert refused.header == ()


def test_a_header_without_numbers_under_it() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        ["m", "MPa", "MPa", "MPa"],
        ["no data", None, None, None],
    ]

    assert _no_table(grid).reason == "no rows of numbers under the header"


def test_a_named_column_must_hold_numbers() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *[
            [row[0], row[1] if place < 3 else None, row[2], row[3]]
            for place, row in enumerate(_data(4))
        ],
    ]

    assert (
        _no_table(grid).reason
        == "the column of the cone resistance holds too few numbers"
    )


def test_the_data_end_at_a_blank_row_and_what_follows_is_counted() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *_data(4),
        [None, None, None, None],
        [1.0, 2.0, 3.0, 4.0],
        [2.0, 2.0, 3.0, 4.0],
    ]

    table = _table(grid)

    assert table.data_rows == tuple(range(1, 1 + ROWS))
    assert table.notes == (
        "2 rows of numbers below the end of the table were not taken",
    )


def test_the_data_end_where_the_depth_holds_words() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *_data(4),
        ["Dissipation test", None, None, None],
        [1.0, 2.0, 3.0, 4.0],
    ]

    assert _table(grid).data_rows == tuple(range(1, 1 + ROWS))


def test_a_row_without_a_depth_is_passed_over() -> None:
    data = _data(4)
    grid = [
        ["Depth", "qc", "fs", "u2", "Remarks"],
        *data[:5],
        [None, None, None, None, "rod change"],
        *data[5:],
    ]

    assert _table(grid).data_rows == (1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13)


def test_numbers_written_as_text_are_numbers() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *[[str(cell) for cell in row] for row in _data(4)],
    ]

    assert len(_table(grid).data_rows) == ROWS


def test_the_second_header_of_a_sheet_is_tried_if_the_first_has_no_data() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        ["Summary of the columns", None, None, None],
        [None, None, None, None],
        ["Remarks", "Depth (m)", "qc (MPa)", "fs (MPa)"],
        *[[None, *row[:3]] for row in _data(4)],
    ]

    table = _table(grid)

    assert table.names_row == 3
    assert _places(table) == {"depth": 1, "qc": 2, "fs": 3}


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        (1, 1.0),
        (0.25, 0.25),
        (" 1.5 ", 1.5),
        ("-0.002", -0.002),
        ("1e-3", 0.001),
        ("", None),
        ("nan", None),
        ("inf", None),
        (float("nan"), None),
        (None, None),
        (True, None),
        ("1,5", None),
        ("Disabled", None),
    ],
)
def test_what_is_a_number(cell: object, value: float | None) -> None:
    assert tables.number(cell) == value


def test_the_table_goes_on_after_a_row_of_words_inside_it() -> None:
    # A row of averages written into the data: the depths go on after it.
    data = _data(4, rows=30)
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *data[:25],
        ["AVERAGE", 16.8, None, None],
        *data[25:],
    ]

    table = _table(grid)

    assert table.data_rows == (*range(1, 26), *range(27, 32))
    assert table.notes == ("the table goes on after 1 break",)


def test_the_table_goes_on_after_its_header_is_written_again() -> None:
    # A sheet laid out for printing: every page starts with the header.
    data = _data(4, rows=30)
    header = [["Depth", "qc", "fs", "u2"], ["m", "MPa", "MPa", "MPa"]]
    grid = [*header, *data[:15], [None] * 4, *header, *data[15:]]

    table = _table(grid)

    assert table.data_rows == (*range(2, 17), *range(20, 35))
    assert table.columns["qc"].unit == "mpa"


def test_a_table_does_not_go_on_into_one_whose_depths_start_again() -> None:
    data = _data(4, rows=30)
    grid = [["Depth", "qc", "fs", "u2"], *data, ["Test 2", None, None, None], *data]

    table = _table(grid)

    assert table.data_rows == tuple(range(1, 31))
    assert table.notes == (
        "30 rows of numbers below the end of the table were not taken",
    )


def test_a_table_does_not_go_on_after_a_long_break() -> None:
    data = _data(4, rows=30)
    grid = [["Depth", "qc", "fs", "u2"], *data[:15], *([[None] * 4] * 8), *data[15:]]

    assert _table(grid).data_rows == tuple(range(1, 16))


def test_blank_rows_that_stand_for_depths_do_not_end_the_table() -> None:
    # Rows emptied in place: the depths go on as if the rows were there.
    data = _data(4, rows=60)
    grid = [["Depth", "qc", "fs", "u2"], *data[:20], *([[None] * 4] * 15), *data[35:]]

    table = _table(grid)

    assert table.data_rows == (*range(1, 21), *range(36, 61))
    assert table.notes == ("the table goes on after 1 break",)


def test_the_names_of_two_tables_side_by_side_are_not_mixed() -> None:
    left, right = _data(4), [[10 * cell for cell in row] for row in _data(4)]
    grid = [
        [
            "Depth",
            "Cone",
            "Friction",
            "Pore 2",
            None,
            "H [m]",
            "qc [MPa]",
            "fs [MPa]",
            "u2 [MPa]",
        ],
        *[[*a, None, *b] for a, b in zip(left, right, strict=True)],
    ]

    # Not the depth of the left table with the readings of the right one.
    assert _places(_table(grid)) == {"depth": 5, "qc": 6, "fs": 7, "u": 8}


def test_a_second_row_of_longer_names_does_not_take_the_names_away() -> None:
    # A row of short names over a row that says them again at length.
    grid = [
        ["CPT", "Depth", "qc", "fs", "pwp"],
        [
            "TEST ID",
            "DEPTH",
            "CONE RESISTANCE VALUE",
            "SLEEVE RESISTANCE",
            "U2 PORE PRESSURE",
        ],
        *[["BUR-01", *row] for row in _data(4)],
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 1, "qc": 2, "fs": 3, "u": 4}
    assert table.data_rows[0] == 2


def test_units_with_nothing_or_a_stray_bracket_in_them_take_no_name_away() -> None:
    grid = [
        ["depth", "qc", "fs", "u", "Rf"],
        ["(m)    (", "MPa)", "(MPa)", "[]", None],
        *_data(5),
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert [table.columns[q].unit for q in ("depth", "qc", "fs", "u")] == [
        "m",
        "mpa",
        "mpa",
        None,
    ]


def test_rows_of_pairs_beside_a_header_do_not_hide_the_table_under_it() -> None:
    # The rows of a logger pasted to the right of a sheet's own preamble: each
    # holds names (D, QC, FS, U) and looks like a header.
    pairs = ["D", 0.4, "QC", 2.9, "FS", 3.4, "U", 0.8]
    grid = [
        *[[f"Line {row}:", "text", None, None, *pairs] for row in range(6)],
        ["Depth (m)", "qc (MPa)", "fs (MPa)", "u (MPa)"],
        *_data(4),
    ]

    table = _table(grid)

    assert table.names_row == 6
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}


def test_a_table_may_stand_a_few_rows_under_its_header() -> None:
    grid = [
        ["Depth", "qc", "fs", "u2"],
        ["m", "MPa", "MPa", "MPa"],
        *([["zero", None, None, None]] * 4),
        *_data(4),
    ]

    assert _table(grid).data_rows[0] == 6


def test_of_two_headers_that_stand_together_the_one_with_the_longer_table_is_taken() -> (
    None
):
    # A sheet that holds a sounding in full on the left, under a header in two
    # rows, and its first page again on the right, under a header one row up.
    full, page = _data(4, rows=40), _data(4, rows=15)
    blank = [None] * 4
    grid = [
        [
            *blank,
            None,
            "Depth (m)",
            "Cone (MPa)",
            "Cone + Sleeve",
            "Local Friction (kPa)",
        ],
        ["Depth", "Cone", "Cone +Sleeve", "Local friction", None, *page[0]],
        ["(m)", "(MPa)", "(MPa)", "(kPa)", None, *page[1]],
        *[
            [*row, None, *(page[place + 2] if place + 2 < len(page) else blank)]
            for place, row in enumerate(full)
        ],
    ]

    table = _table(grid)

    assert table.names_row == 1
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 3}
    assert len(table.data_rows) == 40


def test_two_headers_over_one_table_that_name_other_columns_give_no_table() -> None:
    # A header that stands over the cells as a file has them, and under it
    # the header built for the same rows with their values moved together:
    # both name the four quantities over a table as long.
    grid = [
        ["#", "H [m]", None, "qc [MPa]", None, "fs [MPa]", None, "u2 [MPa]"],
        ["D (m)", "QC (MPa)", "FS (kPa)", "U (kPa)", "TA", "O", "B", "A"],
        *_data(8),
    ]

    no_table = _no_table(grid)

    assert no_table.reason == (
        "two rows of names over the table give the depth different columns"
    )
    assert no_table.names_row == 0


def test_two_headers_over_one_table_that_name_its_columns_alike_give_the_upper() -> (
    None
):
    grid = [
        ["Depth", "Cone resistance", "Sleeve friction", "Pore pressure"],
        ["z (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *_data(4),
    ]

    table = _table(grid)

    assert table.names_row == 0
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}


def test_a_column_that_does_not_change_is_not_the_depth() -> None:
    # A column named like a depth between the depth and the readings.
    grid = [
        ["Depth (m)", "D", "qc", "fs", "u"],
        *[[row[0], 20.0, *row[1:]] for row in _data(4)],
    ]

    assert _places(_table(grid)) == {"depth": 0, "qc": 2, "fs": 3, "u": 4}


def test_a_table_does_not_go_on_into_numbers_that_only_nearly_follow() -> None:
    # After 40 rows of notes the next numbers begin a little further than
    # 41 steps on: they are another table.
    data = _data(4, rows=30)
    after = [
        [round(0.60 + 0.02 * 43 + 0.02 * row, 2), 1.0, 2.0, 3.0] for row in range(10)
    ]
    grid = [
        ["Depth", "qc", "fs", "u2"],
        *data,
        *([["note", None, None, None]] * 40),
        *after,
    ]

    assert _table(grid).data_rows == tuple(range(1, 31))


# The rows of a table under its header, row by row: where the table ends, where
# it goes on after a break and what is left below it. The depths are every half
# metre, so that a step, ten steps and a step for each row of a break are exact.
HEADER = ["Depth", "qc", "fs", "u2"]
BLANK = [None, None, None, None]
FIVE = (0.5, 1.0, 1.5, 2.0, 2.5)


def _at(*depths: float) -> list[list[Any]]:
    """A row of readings at each depth."""
    return [[depth, 1.5, 0.05, 0.1] for depth in depths]


def _units(table: tables.Table) -> dict[str, tuple[str | None, float | None]]:
    return {
        quantity: (column.unit, column.factor)
        for quantity, column in table.columns.items()
    }


def test_a_table_ends_at_a_blank_row_and_words_below_it_are_not_counted() -> None:
    grid = [
        HEADER,
        *_at(*FIVE),
        BLANK,
        ["Notes", None, None, None],
        [None, None, "end of the test", None],
    ]

    table = _table(grid)

    assert table.names_row == 0
    assert table.header_rows == (0,)
    assert table.data_rows == (1, 2, 3, 4, 5)
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert table.listed
    assert table.notes == ()


def test_one_row_of_numbers_below_the_end_of_a_table_is_counted() -> None:
    # The table ends where its depth holds words, and the depths below start
    # again.
    grid = [HEADER, *_at(*FIVE), ["Dissipation test", None, None, None], *_at(0.0)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5)
    assert table.notes == (
        "1 rows of numbers below the end of the table were not taken",
    )


def test_a_row_without_a_depth_that_is_not_blank_is_passed_over_without_a_break() -> (
    None
):
    grid = [
        [*HEADER, "Remarks"],
        *[[*row, None] for row in _at(0.5, 1.0, 1.5)],
        [None, None, None, None, "rod change"],
        [None, 2.0, 0.05, 0.1, None],
        *[[*row, None] for row in _at(2.0, 2.5, 3.0)],
    ]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 6, 7, 8)
    assert table.notes == ()


def test_a_table_goes_on_after_two_breaks_and_says_so() -> None:
    grid = [
        HEADER,
        *_at(0.5, 1.0, 1.5, 2.0),
        BLANK,
        *_at(2.5, 3.0),
        ["AVERAGE", 1.5, None, None],
        *_at(3.5, 4.0),
    ]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 6, 7, 9, 10)
    assert table.notes == ("the table goes on after 2 breaks",)


def test_a_table_goes_on_after_its_names_and_units_are_written_again() -> None:
    header = [HEADER, ["m", "MPa", "MPa", "MPa"]]
    grid = [*header, *_at(*FIVE), BLANK, *header, *_at(3.0, 3.5, 4.0)]

    table = _table(grid)

    assert table.names_row == 0
    assert table.header_rows == (0, 1)
    assert table.data_rows == (2, 3, 4, 5, 6, 10, 11, 12)
    assert table.notes == ("the table goes on after 1 break",)
    assert _units(table) == {
        "depth": ("m", 1.0),
        "qc": ("mpa", 1.0),
        "fs": ("mpa", 1.0),
        "u": ("mpa", 1.0),
    }


def test_a_table_whose_depth_stops_rising_takes_every_row_until_it_ends() -> None:
    grid = [HEADER, *_at(0.5, 1.0, 1.5, 1.0, 1.5, 2.0), BLANK]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5, 6)
    assert table.notes == ()


def test_the_steps_of_a_table_are_where_its_depth_rises() -> None:
    # One rise of half a metre: a break may end a metre on. Were the falls
    # steps too, the usual step would be a fall.
    grid = [HEADER, *_at(2.0, 1.5, 1.0, 0.5, 1.0), BLANK, *_at(2.0)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5, 7)
    assert table.notes == ("the table goes on after 1 break",)


def test_rows_below_a_table_that_is_over_are_never_taken() -> None:
    # Once a row of numbers does not go on from the table, no row below does,
    # not even one whose depth would go on from it.
    grid = [HEADER, *_at(*FIVE), BLANK, *_at(0.0), BLANK, *_at(3.0, 3.5)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5)
    assert table.notes == (
        "3 rows of numbers below the end of the table were not taken",
    )


@pytest.mark.parametrize(
    ("depth", "goes_on"),
    [
        (7.5, True),  # ten steps on
        (7.75, False),
        (2.5, True),  # the last depth again
        (2.25, False),
    ],
)
def test_after_a_short_break_the_depths_must_go_on_within_ten_steps(
    depth: float, goes_on: bool
) -> None:
    grid = [HEADER, *_at(*FIVE), BLANK, *_at(depth)]

    table = _table(grid)

    if goes_on:
        assert table.data_rows == (1, 2, 3, 4, 5, 7)
        assert table.notes == ("the table goes on after 1 break",)
    else:
        assert table.data_rows == (1, 2, 3, 4, 5)
        assert table.notes == (
            "1 rows of numbers below the end of the table were not taken",
        )


@pytest.mark.parametrize(("depth", "goes_on"), [(0.47, True), (0.52, False)])
def test_a_short_break_reaches_a_quarter_of_a_metre_where_ten_steps_are_less(
    depth: float, goes_on: bool
) -> None:
    # Steps of 0.02 m: ten of them are 0.2 m.
    grid = [HEADER, *_data(4), BLANK, [depth, 1.0, 2.0, 3.0]]

    table = _table(grid)

    assert table.data_rows == (
        (*range(1, 1 + ROWS), ROWS + 2) if goes_on else tuple(range(1, 1 + ROWS))
    )


@pytest.mark.parametrize(("blank_rows", "goes_on"), [(6, True), (7, False)])
def test_a_break_of_six_rows_is_short_and_one_of_seven_is_not(
    blank_rows: int, goes_on: bool
) -> None:
    grid = [HEADER, *_at(*FIVE), *([BLANK] * blank_rows), *_at(3.0)]

    table = _table(grid)

    if goes_on:
        assert table.data_rows == (1, 2, 3, 4, 5, 6 + blank_rows)
        assert table.notes == ("the table goes on after 1 break",)
    else:
        assert table.data_rows == (1, 2, 3, 4, 5)
        assert table.notes == (
            "1 rows of numbers below the end of the table were not taken",
        )


@pytest.mark.parametrize(
    ("depth", "goes_on"),
    [
        (8.0, True),  # a step for each of the ten rows of the break, and one
        (8.5, True),  # a step further
        (7.5, True),  # a step short
        (8.75, False),
        (7.25, False),
    ],
)
def test_after_a_long_break_the_depths_go_on_by_a_step_a_row_to_within_a_step(
    depth: float, goes_on: bool
) -> None:
    grid = [HEADER, *_at(*FIVE), *([BLANK] * 10), *_at(depth)]

    table = _table(grid)

    if goes_on:
        assert table.data_rows == (1, 2, 3, 4, 5, 16)
        assert table.notes == ("the table goes on after 1 break",)
    else:
        assert table.data_rows == (1, 2, 3, 4, 5)
        assert table.notes == (
            "1 rows of numbers below the end of the table were not taken",
        )


def test_a_table_of_one_row_goes_on_after_a_break_only_at_its_depth() -> None:
    # One row gives no step: only the same depth goes on from it.
    over = [HEADER, *_at(0.5), BLANK, *_at(1.0, 1.5, 2.0, 2.5)]
    again = [HEADER, *_at(0.5), BLANK, *_at(0.5, 1.0, 1.5, 2.0)]

    refused = _no_table(over)
    table = _table(again)

    assert refused.reason == "the column of the depth holds too few numbers"
    assert refused.names_row == 0
    assert refused.header == tuple(HEADER)
    assert table.data_rows == (1, 3, 4, 5, 6)
    assert table.notes == ("the table goes on after 1 break",)


def test_a_row_holds_a_depth_where_any_column_named_for_the_depth_holds_one() -> None:
    # The depth of a row is that of the first such column that holds one: the
    # left one after the break goes on, the right one would not.
    grid = [
        [
            "Penetration Depth (m)",
            "Corrected Depth (m)",
            "qc (MPa)",
            "fs (MPa)",
            "u (MPa)",
        ],
        *[
            [left, right, 1.5, 0.05, 0.1]
            for left, right in [
                (None, 0.5),
                (1.0, 1.0),
                (1.5, 1.5),
                (2.0, 2.0),
                (2.5, None),
                (3.0, 3.0),
            ]
        ],
        [None] * 5,
        [3.5, 9.0, 1.5, 0.05, 0.1],
    ]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5, 6, 8)
    assert _places(table) == {"depth": 1, "qc": 2, "fs": 3, "u": 4}
    assert table.notes == ("the table goes on after 1 break",)


@pytest.mark.parametrize(("rows_between", "found"), [(6, True), (7, False)])
def test_the_data_may_begin_seven_rows_under_the_names_and_no_further(
    rows_between: int, found: bool
) -> None:
    grid = [HEADER, *([["zero", None, None, None]] * rows_between), *_at(*FIVE)]

    outcome = tables.find_table(grid, RULES)

    if found:
        assert isinstance(outcome, tables.Table)
        assert outcome.data_rows == tuple(range(7, 12))
        assert outcome.header_rows == (0,)
    else:
        assert outcome == tables.NoTable(
            "no rows of numbers under the header", 0, tuple(HEADER)
        )


def test_a_header_under_the_names_before_the_data_is_the_one_taken() -> None:
    grid = [
        HEADER,
        ["cm", "kPa", "kPa", "kPa"],
        ["Depth (m)", "qc (MPa)", "fs (kPa)", "u2 (kPa)"],
        *_at(*FIVE),
    ]

    table = _table(grid)

    assert table.names_row == 2
    assert table.header_rows == (2,)
    assert table.data_rows == (3, 4, 5, 6, 7)
    assert _units(table) == {
        "depth": ("m", 1.0),
        "qc": ("mpa", 1.0),
        "fs": ("kpa", 0.001),
        "u": ("kpa", 0.001),
    }


def test_units_are_read_from_a_row_of_names_that_stands_under_the_names() -> None:
    grid = [
        ["Depth", "Cone resistance", "Sleeve friction", "Pore pressure"],
        ["z (m)", "qc (MPa)", "fs (MPa)", "u2 (MPa)"],
        *_at(*FIVE),
    ]

    table = _table(grid)

    assert table.names_row == 0
    assert table.header_rows == (0, 1)
    assert table.data_rows == (2, 3, 4, 5, 6)
    assert _units(table) == {
        "depth": (None, None),
        "qc": ("mpa", 1.0),
        "fs": ("mpa", 1.0),
        "u": ("mpa", 1.0),
    }


def test_of_units_under_the_names_the_first_is_taken_if_it_is_of_the_right_kind() -> (
    None
):
    grid = [
        HEADER,
        ["m", "MPa", "kPa", "m"],
        ["cm", "kPa", "MPa", "kPa"],
        *_at(*FIVE),
    ]

    table = _table(grid)

    assert table.header_rows == (0, 1, 2)
    assert table.data_rows == (3, 4, 5, 6, 7)
    assert _units(table) == {
        "depth": ("m", 1.0),
        "qc": ("mpa", 1.0),
        "fs": ("kpa", 0.001),
        "u": (None, None),
    }


def test_a_unit_under_the_names_with_a_name_goes_to_the_column_of_that_name() -> None:
    # The unit in the cell of the names comes first, then the first unit
    # named with the quantity, then a unit alone under the column. A unit
    # named with a quantity is no unit of the column it stands in.
    grid = [
        ["Depth (m)", "qc (MPa)", "fs", "u2"],
        ["cm", "kPa", "kPa", "fs (MPa)"],
        [None, None, None, "fs (kPa)"],
        ["qc (kPa)", None, None, None],
        *_at(*FIVE),
    ]

    table = _table(grid)

    assert table.header_rows == (0, 1, 2, 3)
    assert table.data_rows == (4, 5, 6, 7, 8)
    assert _units(table) == {
        "depth": ("m", 1.0),
        "qc": ("mpa", 1.0),
        "fs": ("mpa", 1.0),
        "u": (None, None),
    }


def test_of_two_names_above_the_names_for_one_quantity_the_left_is_taken() -> None:
    grid = [
        ["Depth", "Depth", None, None, None],
        [None, None, "qc", "fs", "u2"],
        *[[depth, 10 + depth, 1.5, 0.05, 0.1] for depth in FIVE],
    ]

    table = _table(grid)

    assert table.names_row == 1
    assert table.header_rows == (0, 1)
    assert _places(table) == {"depth": 0, "qc": 2, "fs": 3, "u": 4}
    assert table.listed


def test_names_are_read_from_two_rows_above_the_names_and_not_from_three() -> None:
    note = ["Sounding 1", None, None, None]
    names = [None, "qc", "fs", "u2"]
    two = [["Depth", None, None, None], note, names, *_at(*FIVE)]
    three = [["Depth", None, None, None], note, note, names, *_at(*FIVE)]

    table = _table(two)

    assert table.names_row == 2
    assert table.header_rows == (0, 2)
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2, "u": 3}
    assert tables.find_table(three, RULES) == tables.NoTable(
        "the header names no depth", 3, ("qc", "fs", "u2")
    )


@pytest.mark.parametrize(
    ("between", "names"),
    [
        # Not over a cell of the names that holds words.
        ([], ["Test", "qc", "fs", "u2"]),
        # Not beyond a row that holds no words.
        ([[0.0, 0.0, 0.0, 0.0]], [None, "qc", "fs", "u2"]),
    ],
)
def test_a_name_above_the_names_that_is_not_read(
    between: list[list[Any]], names: list[Any]
) -> None:
    grid = [["Depth", None, None, None], *between, names, *_at(*FIVE)]

    assert tables.find_table(grid, RULES) == tables.NoTable(
        "the header names no depth",
        1 + len(between),
        tables.written(names),
    )


def test_a_column_named_by_a_row_above_is_not_named_again_by_a_farther_row() -> None:
    # The nearer row above says the depth for the first column; the cell of
    # the farther row, u2, does not name it again.
    grid = [
        ["u2", None, None],
        ["Depth", None, None],
        [None, "qc", "fs"],
        *[[depth, 1.5, 0.05] for depth in FIVE],
    ]

    table = _table(grid)

    assert table.data_rows == (3, 4, 5, 6, 7)
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2}


def test_a_row_under_the_names_that_holds_a_depth_is_the_first_of_the_data() -> None:
    # Its words could be names too, but a depth stands in it: the depth is
    # looked for before the row is taken for names.
    grid = [
        HEADER,
        ["m", "MPa", "MPa", "MPa"],
        [0.5, "qc", "fs", None],
        *_at(1.0, 1.5, 2.0, 2.5),
    ]

    table = _table(grid)

    assert table.data_rows == (2, 3, 4, 5, 6)


def test_a_step_is_the_median_of_the_rises_and_not_their_mean() -> None:
    # Rises of 0.5, 0.5, 0.5 and 5.0: the median is 0.5 (the mean 1.625), so
    # a row 5.5 on after a break is not near enough to go on.
    grid = [HEADER, *_at(0.5, 1.0, 1.5, 2.0, 7.0), BLANK, *_at(12.5)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5)
    assert table.notes == (
        "1 rows of numbers below the end of the table were not taken",
    )


def test_a_table_without_a_step_does_not_go_on_after_a_long_break() -> None:
    # Its one row gives no rise, so no step: a row at the same depth seven
    # rows on is not taken as a step a row.
    grid = [HEADER, *_at(0.5), *[BLANK] * 7, *_at(0.5, 1.0, 1.5, 2.0)]

    assert tables.find_table(grid, RULES) == tables.NoTable(
        "the column of the depth holds too few numbers", 0, tuple(HEADER)
    )


def test_a_row_a_step_and_a_hundredth_on_goes_on_after_a_break() -> None:
    # Steps of 100, a break of seven rows, then a row 901 on: the far edge of
    # what goes on, a step a row and a hundredth of a step (1.01 * 100.0 is
    # exactly 101.0), so the comparison must allow equality.
    grid = [HEADER, *_at(100.0, 200.0, 300.0, 400.0), *[BLANK] * 7, *_at(1301.0)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 12)
    assert table.notes == ("the table goes on after 1 break",)


def test_after_a_fall_a_break_goes_on_from_the_last_depth_and_not_the_deepest() -> None:
    # The depth falls from 2.5 to 0.5 and rises to 1.0; the row after the
    # break goes on from 1.0 (a row 0.5 on), not from the deepest depth 2.5.
    grid = [HEADER, *_at(0.5, 1.0, 1.5, 2.0, 2.5, 0.5, 1.0), BLANK, *_at(1.5)]

    table = _table(grid)

    assert table.data_rows == (1, 2, 3, 4, 5, 6, 7, 9)
    assert table.notes == ("the table goes on after 1 break",)


def test_a_header_that_names_no_sleeve_friction_is_refused_before_its_data() -> None:
    assert tables.find_table([["Depth", "qc", "u2"]], RULES) == tables.NoTable(
        "the header names no sleeve friction", 0, ("Depth", "qc", "u2")
    )


@pytest.mark.parametrize(
    ("depths", "reason"),
    [
        ((5.0,) * 6, "the depths do not change from row to row"),
        ((1.0, 1.0, 2.0, 2.0, 3.0, 3.0), "the depths do not change from row to row"),
        ((0.5, 1.0, 1.5), "the column of the depth holds too few numbers"),
    ],
)
def test_a_depth_needs_more_numbers_that_differ_than_the_least(
    depths: tuple[float, ...], reason: str
) -> None:
    assert tables.find_table([HEADER, *_at(*depths)], RULES) == tables.NoTable(
        reason, 0, tuple(HEADER)
    )


@pytest.mark.parametrize(("held", "taken"), [(4, True), (3, False)])
def test_a_column_needs_more_numbers_than_the_least(held: int, taken: bool) -> None:
    grid = [
        HEADER,
        *[
            [depth, 1.5, 0.05, 0.1 if place < held else None]
            for place, depth in enumerate((0.5, 1.0, 1.5, 2.0, 2.5, 3.0))
        ],
    ]

    table = _table(grid)

    assert ("u" in table.columns) is taken
    assert table.listed
    assert table.notes == (() if taken else ("the column 'u2' holds too few numbers",))


def test_a_column_of_a_quantity_that_another_column_gives_has_no_note() -> None:
    grid = [
        ["Depth (m)", "D", "qc", "fs", "u"],
        *[[row[0], 20.0, *row[1:]] for row in _data(4)],
    ]

    table = _table(grid)

    assert _places(table) == {"depth": 0, "qc": 2, "fs": 3, "u": 4}
    assert table.notes == ()


def test_the_notes_of_a_table_come_in_their_order() -> None:
    # A column with too few numbers, names not seen together, a break and rows
    # left below.
    header = ["Depth", "Cone", "fs", "u2"]
    rows = [[depth, 1.5, 0.05, None] for depth in (*FIVE, 3.0, 3.5, 4.0, 0.5, 1.0)]
    grid = [
        header,
        *rows[:5],
        ["AVERAGE", 1.5, None, None],
        *rows[5:8],
        BLANK,
        *rows[8:],
    ]

    table = _table(grid, TAKING)

    assert table.data_rows == (1, 2, 3, 4, 5, 7, 8, 9)
    assert _places(table) == {"depth": 0, "qc": 1, "fs": 2}
    assert not table.listed
    assert table.notes == (
        "the column 'u2' holds too few numbers",
        "this combination of names has not been seen before",
        "the table goes on after 1 break",
        "2 rows of numbers below the end of the table were not taken",
    )
    assert tables.find_table(grid, RULES) == tables.NoTable(
        "the names 'depth', 'cone', 'fs' have not been seen together in a header",
        0,
        tuple(header),
    )


# The parts of the reading of a table under a row of names, each alone.


def _cell(text: str) -> cpt_names.HeaderCell:
    return cpt_names.read_cell(text, RULES.names)


def _parsed(grid: tables.Grid) -> dict[int, list[cpt_names.HeaderCell]]:
    """What the cells of each row that holds text say, as find_table reads them."""
    return {
        index: [_cell(cell if isinstance(cell, str) else "") for cell in row]
        for index, row in enumerate(grid)
        if any(isinstance(cell, str) and cell.strip() for cell in row)
    }


def test_the_names_of_the_columns_are_those_of_the_names_row_then_those_above() -> None:
    grid = [
        [None, None, None, "u2"],
        ["Depth", None, None, None],
        [None, "qc", "fs", None],
    ]

    named, header_rows = tables._named_columns(_parsed(grid), 2)

    assert [(index, cell.quantity) for index, cell in named.items()] == [
        (1, "qc"),
        (2, "fs"),
        (0, "depth"),
        (3, "u"),
    ]
    assert header_rows == [2, 1, 0]


def test_a_names_row_at_the_top_has_no_names_above_it() -> None:
    named, header_rows = tables._named_columns(_parsed([HEADER]), 0)

    assert list(named) == [0, 1, 2, 3]
    assert header_rows == [0]


def test_the_units_below_the_names_and_the_first_row_of_data() -> None:
    # Of two units for a column or a quantity, the first.
    grid = [
        HEADER,
        ["m", "MPa", "kPa", "kPa"],
        ["cm", "kPa", "MPa", "MPa"],
        [None, None, None, "qc (kPa)"],
        [None, None, None, "qc (MPa)"],
        BLANK,
        *_at(0.5, 1.0),
    ]

    below = tables._units_below(grid, _parsed(grid), 0, 0, {0}, [0])

    assert below.first_data_row == 6
    assert {index: cell.unit for index, cell in below.unit_of_column.items()} == {
        0: "m",
        1: "mpa",
        2: "kpa",
        3: "kpa",
    }
    assert {
        quantity: cell.unit for quantity, cell in below.unit_of_quantity.items()
    } == {"qc": "kpa"}
    assert below.unit_rows == [1, 2, 3, 4]


@pytest.mark.parametrize(
    ("depth_columns", "first_data_row"), [([0, 1], 1), ([0], None)]
)
def test_the_first_row_of_data_holds_a_depth_in_any_column_named_for_it(
    depth_columns: list[int], first_data_row: int | None
) -> None:
    grid = [HEADER, [None, 0.5, 0.05, 0.1]]

    below = tables._units_below(grid, _parsed(grid), 0, 0, {0}, depth_columns)

    assert below.first_data_row == first_data_row


@pytest.mark.parametrize(
    ("last_header_row", "first_data_row", "unit_rows"),
    [
        # A row of names below those that stand together ends the search.
        (0, None, [1]),
        # One that stands together with the names is read for its units.
        (2, 3, [1, 2]),
    ],
)
def test_a_row_of_names_under_the_names(
    last_header_row: int, first_data_row: int | None, unit_rows: list[int]
) -> None:
    grid = [HEADER, ["m", "MPa", "kPa", "kPa"], ["z (m)", "qc (MPa)", "fs", "u2"]]
    grid += _at(0.5, 1.0)

    below = tables._units_below(grid, _parsed(grid), 0, last_header_row, {0, 2}, [0])

    assert below.first_data_row == first_data_row
    assert below.unit_rows == unit_rows


@pytest.mark.parametrize(
    ("grid", "first_data_row", "unit_rows"),
    [
        ([["Notes"], HEADER, *_at(0.5)], 2, []),  # right under the names
        ([HEADER, *([["zero"]] * 6), *_at(0.5)], 7, []),
        ([HEADER, *([["zero"]] * 7), *_at(0.5)], None, []),  # too far under them
        ([HEADER, ["m", "MPa", "MPa", "MPa"]], None, [1]),  # the sheet ends
    ],
)
def test_the_first_row_of_data_is_looked_for_down_to_seven_rows_under_the_names(
    grid: list[list[Any]], first_data_row: int | None, unit_rows: list[int]
) -> None:
    names_row = grid.index(HEADER)

    below = tables._units_below(grid, _parsed(grid), names_row, names_row, set(), [0])

    assert below.first_data_row == first_data_row
    assert below.unit_rows == unit_rows


@pytest.mark.parametrize(
    ("row", "depth_columns", "depth"),
    [
        ([None, "x", 2.0], [0, 1, 2], 2.0),
        ([None, "x", 2.0], [0, 1], None),
        ([1.0, None, 2.0], [2, 0], 2.0),
        ([" 1.5 ", None], [0], 1.5),
        ([1.0], [3], None),
        ([], [0], None),
    ],
)
def test_the_depth_of_a_row_is_in_the_first_depth_column_that_holds_one(
    row: list[Any], depth_columns: list[int], depth: float | None
) -> None:
    assert tables._depth_in(row, depth_columns) == depth


@pytest.mark.parametrize(
    ("grid", "rows", "breaks", "left_below"),
    [
        # To the end of the sheet.
        ([[0.5], [1.0], [1.5]], [0, 1, 2], 0, 0),
        # A blank row, short or empty, ends it.
        ([[0.5, 1], [1.0, 2], [], [None, None], [1.5, 3]], [0, 1, 4], 1, 0),
        # A row of words beside an empty depth is passed over; words in the
        # depth end the table.
        (
            [[0.5, "a"], [None, "rod change"], [1.0, "b"], ["end", None], [1.5]],
            [0, 2, 4],
            1,
            0,
        ),
        # A row of numbers without a depth is passed over too.
        ([[0.5, 1], [None, 2], [1.0, 3]], [0, 2], 0, 0),
        # The steps are where the depth rises.
        ([[2.0], [1.5], [1.0], [0.5], [1.0], [None], [2.0]], [0, 1, 2, 3, 4, 6], 1, 0),
        # The rise over a break is a step: after a step of 0.5 and one of 5.0
        # a break may end 27.5 m on.
        ([[0.5], [1.0], [None], [6.0], [None], [26.0]], [0, 1, 3, 5], 2, 0),
        # Once over, for good.
        ([[0.5], [1.0], [None], [0.0], [1.5]], [0, 1], 0, 2),
        # Without a step, only the last depth goes on.
        ([[0.5], [None], [0.5], [None], [0.75]], [0, 2], 1, 1),
        # Ten steps of 0.02 m are less than a quarter of a metre, which a
        # short break may span.
        ([[0.02], [0.04], [0.06], [0.08], [None], [0.31]], [0, 1, 2, 3, 5], 1, 0),
        ([[0.02], [0.04], [0.06], [0.08], [None], [0.36]], [0, 1, 2, 3], 0, 1),
        # After ten rows, eleven steps on, to within a step.
        ([[0.5], [1.0], [1.5], *[[None]] * 10, [7.5]], [0, 1, 2, 13], 1, 0),
        ([[0.5], [1.0], [1.5], *[[None]] * 10, [7.75]], [0, 1, 2], 0, 1),
    ],
)
def test_the_rows_a_table_takes(
    grid: list[list[Any]], rows: list[int], breaks: int, left_below: int
) -> None:
    assert tables._scan_data_rows(grid, 0, [0]) == (rows, breaks, left_below)


@pytest.mark.parametrize(("words", "goes_on"), [(5, True), (6, False)])
def test_rows_of_words_after_the_end_of_a_table_lengthen_its_break(
    words: int, goes_on: bool
) -> None:
    # The blank row is the first of the break.
    grid = [[0.5], [1.0], [1.5], [None], *([["note"]] * words), [2.0]]

    scanned = tables._scan_data_rows(grid, 0, [0])

    assert scanned == (([0, 1, 2, 4 + words], 1, 0) if goes_on else ([0, 1, 2], 0, 1))


def test_the_rows_a_table_takes_begin_at_its_first_row_of_data() -> None:
    grid = [["Depth"], ["m"], [0.5], [1.0]]

    assert tables._scan_data_rows(grid, 2, [0]) == ([2, 3], 0, 0)


@pytest.mark.parametrize(
    ("depth_columns", "scanned"),
    [([0, 1], ([0, 1, 3], 1, 0)), ([1, 0], ([0, 1], 0, 1))],
)
def test_the_rows_a_table_takes_go_by_the_first_depth_column_that_holds_one(
    depth_columns: list[int], scanned: tuple[list[int], int, int]
) -> None:
    grid = [[0.5, 10.0], [1.0, 10.5], [None, None], [1.5, 20.0]]

    assert tables._scan_data_rows(grid, 0, depth_columns) == scanned


def _below(
    of_column: dict[int, str] | None = None, of_quantity: dict[str, str] | None = None
) -> tables._UnitsBelow:
    return tables._UnitsBelow(
        0,
        {index: _cell(text) for index, text in (of_column or {}).items()},
        {
            _cell(text).quantity or "": _cell(text)
            for text in (of_quantity or {}).values()
        },
        [],
    )


@pytest.mark.parametrize(
    ("header", "below", "unit"),
    [
        ("qc (MPa)", _below({1: "kPa"}, {"qc": "qc (kPa)"}), ("mpa", 1.0)),
        ("qc", _below({1: "MPa"}, {"qc": "qc (kPa)"}), ("kpa", 0.001)),
        ("qc", _below({1: "kPa"}), ("kpa", 0.001)),
        ("qc", _below({1: "m"}), (None, None)),
        ("qc", _below({2: "MPa"}), (None, None)),
        ("qc", _below(), (None, None)),
    ],
)
def test_the_unit_of_a_column(
    header: str, below: tables._UnitsBelow, unit: tuple[str | None, float | None]
) -> None:
    column = tables._column(1, _cell(header), below)

    assert column == tables.Column("qc", 1, "qc", header, *unit)


def test_the_columns_that_hold_enough_numbers() -> None:
    grid = [
        HEADER,
        [1.0, 1.5, 0.05, None],
        [1.0, 1.6, 0.06, None],
        [1.0, 1.7, 0.07, 0.1],
        [1.0, 1.8, None, None],
    ]
    cells = _parsed(grid)[0]
    named = {3: cells[3], 2: cells[2], 0: cells[0], 1: cells[1]}

    usable, empty, unchanging = tables._usable_columns(
        grid, named, [1, 2, 3, 4], _below(), 3
    )

    assert usable == [tables.Column("qc", 1, "qc", "qc", None, None)]
    assert [cell.text for cell in empty] == ["Depth", "fs", "u2"]
    assert unchanging


@pytest.mark.parametrize(("min_numbers", "taken"), [(2, True), (3, False)])
def test_a_depth_with_too_few_numbers_is_not_said_to_be_unchanging(
    min_numbers: int, taken: bool
) -> None:
    grid = [HEADER, *_at(0.5, 1.0, 1.5)]
    cells = _parsed(grid)[0]

    usable, empty, unchanging = tables._usable_columns(
        grid, dict(enumerate(cells)), [1, 2, 3], _below(), min_numbers
    )

    assert [column.quantity for column in usable] == (
        ["depth", "qc", "fs", "u"] if taken else []
    )
    assert [cell.quantity for cell in empty] == (
        [] if taken else ["depth", "qc", "fs", "u"]
    )
    assert not unchanging


def _columns(*texts: str) -> list[tables.Column]:
    return [
        tables._column(index, _cell(text), _below()) for index, text in enumerate(texts)
    ]


@pytest.mark.parametrize(
    ("columns", "unchanging", "rules", "chosen"),
    [
        (_columns("Depth", "qc", "fs", "u2"), False, RULES, ("listed", 0, 1, 2, 3)),
        (_columns("Depth", "Cone", "fs"), False, TAKING, ("unlisted", 0, 1, 2)),
        (
            _columns("Depth", "Cone", "fs"),
            False,
            RULES,
            "the names 'depth', 'cone', 'fs' have not been seen together in a header",
        ),
        (
            _columns("qc", "fs"),
            True,
            RULES,
            "the depths do not change from row to row",
        ),
        (
            _columns("qc", "fs"),
            False,
            RULES,
            "the column of the depth holds too few numbers",
        ),
        (
            _columns("Depth", "Cone"),
            True,
            TAKING,
            "the column of the sleeve friction holds too few numbers",
        ),
    ],
)
def test_the_column_of_each_quantity(
    columns: list[tables.Column],
    unchanging: bool,
    rules: tables.Rules,
    chosen: tuple[Any, ...] | str,
) -> None:
    found = tables._chosen_columns(columns, unchanging, rules)

    if isinstance(chosen, str):
        assert found == chosen
    else:
        assert not isinstance(found, str)
        by_quantity, listed = found
        assert (
            "listed" if listed else "unlisted",
            *(c.index for c in by_quantity.values()),
        ) == chosen


def test_of_two_headers_that_give_no_table_the_reason_of_the_upper_is_kept() -> None:
    # The upper header has no rows of numbers under it. The lower one, far
    # below, names no sleeve friction. Each is tried, from the top: the reason
    # stored is that of the first tried.
    grid = [
        ["Depth (m)", "qc (MPa)", "fs (MPa)"],
        *[["a note"] for _ in range(10)],
        ["Depth (m)", "qc (MPa)"],
        *_data(2),
    ]

    found = _no_table(grid)

    assert (found.reason, found.names_row) == (tables.NO_DATA, 0)


def test_of_two_rows_that_name_as_many_quantities_the_upper_is_shown() -> None:
    # No row names two of the depth, the cone resistance and the sleeve
    # friction, so no row is a header. Two rows name one quantity each: the
    # reason shows the upper one.
    grid = [["Project", "A road"], ["Depth (m)", "x"], ["qc (MPa)", "y"], *_data(2)]

    found = _no_table(grid)

    assert (found.reason, found.names_row, found.header) == (
        tables.NO_NAMES,
        1,
        ("Depth (m)", "x"),
    )
