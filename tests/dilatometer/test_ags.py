"""Reading the dilatometer groups of an AGS file."""

import csv
from pathlib import Path

import pytest

from geotech_extract.dilatometer import ags, layouts
from tests.dilatometer import synthetic


def written(tmp_path: Path, text: str) -> Path:
    """Write the text of an AGS file."""
    path = tmp_path / "SDMT_5_AGS01.ags"
    path.write_text(text)
    return path


def test_the_first_set_of_headings_is_read(tmp_path: Path) -> None:
    path = written(tmp_path, synthetic.ags4(synthetic.ags_groups("SDMT-01")))

    (test,) = ags.read_tests(path)

    assert (test.location, test.test, test.depth_heading) == (
        "SDMT-01",
        "1",
        "DMTT_DPTH",
    )
    assert [row["DMTT_DPTH"] for row in test.rows] == ["0.20", "0.40", "0.60"]
    assert test.rows[1] == {
        "DMTT_DPTH": "0.40",
        "DMTT_PTA": "150.00",
        "DMTT_PTB": "400.00",
        "DMTT_PTC": "20.00",
        "DMTT_APTA": "155.25",
        "DMTT_APTB": "360",
        "DMTT_APTC": "35",
        "DMTT_SWV": "",
        "DMTT_EGAM": "17.50",
        "DMTT_ISPP": "0",
        "DMTT_EEFS": "12",
    }
    assert {
        heading: test.units[heading]
        for heading in ("DMTT_DPTH", "DMTT_PTA", "DMTT_APTA", "DMTT_SWV", "DMTG_BCVB")
    } == {
        "DMTT_DPTH": "m",
        "DMTT_PTA": "bar",
        "DMTT_APTA": "kPa",
        "DMTT_SWV": "m/s",
        "DMTG_BCVB": "bar",
    }
    assert test.setup == {
        "DMTG_WAT": "6.00",
        "DMTG_BCVA": "0.15",
        "DMTG_BCVB": "0.40",
    }


def test_the_second_set_of_headings_is_read_with_what_was_worked_out(
    tmp_path: Path,
) -> None:
    path = written(tmp_path, synthetic.ags4(synthetic.point_groups("SDMT-01")))

    (test,) = ags.read_tests(path)

    assert (test.location, test.test, test.depth_heading) == ("SDMT-01", "1", "Depth")
    assert test.units["Depth"] == ""
    assert test.units["DMTT_PTA"] == "kPa"
    assert test.units["DMTG_BCVA"] == ""
    assert test.setup == {
        "DMTG_PDRL": "1.50",
        "DMTG_WAT": "0.80",
        "DMTG_WATA": "Measured",
        "DMTG_BCVA": "15.00",
        "DMTG_BCVB": "40.00",
    }
    row = test.rows[0]
    assert (row["Depth"], row["DMTT_PTA"], row["DMTT_SWV"]) == ("0.20", "100.00", "160")
    # What the group of worked-out values holds at the depth of the reading.
    assert (row["DMTP_DSD"], row["DMTP_DMID"], row["DMTP_DOCR"]) == (
        "SILT",
        "1.80",
        "<0.8",
    )
    assert test.units["DMTP_DED"] == "MPa"


def test_an_ags_3_file_is_read_with_each_unit_under_its_heading(
    tmp_path: Path,
) -> None:
    path = written(tmp_path, synthetic.ags3(synthetic.ags_groups("SDMT9001")))

    (test,) = ags.read_tests(path)

    assert (test.location, test.test) == ("SDMT9001", "1")
    assert [row["DMTT_DPTH"] for row in test.rows] == ["0.20", "0.40", "0.60"]
    assert {
        heading: test.units[heading]
        for heading in (
            "DMTT_DPTH",
            "DMTT_PTA",
            "DMTT_PTC",
            "DMTT_APTA",
            "DMTT_APTC",
            "DMTT_SWV",
            "DMTT_EGAM",
            "DMTG_WAT",
            "DMTG_BCVA",
        )
    } == {
        "DMTT_DPTH": "m",
        "DMTT_PTA": "bar",
        "DMTT_PTC": "bar",
        "DMTT_APTA": "kPa",
        "DMTT_APTC": "kPa",
        "DMTT_SWV": "m/s",
        "DMTT_EGAM": "kN/m3",
        "DMTG_WAT": "m",
        "DMTG_BCVA": "bar",
    }
    assert test.setup["DMTG_WAT"] == "6.00"


def test_two_tests_of_one_location_are_two_tests(tmp_path: Path) -> None:
    groups = synthetic.point_groups(
        "SDMT-211",
        {"1": synthetic.READINGS[:2], "2": synthetic.READINGS[2:]},
    )

    one, other = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    assert (one.location, one.test, len(one.rows)) == ("SDMT-211", "1", 2)
    assert (other.location, other.test, len(other.rows)) == ("SDMT-211", "2", 1)
    assert other.rows[0]["Depth"] == "0.60"
    assert other.setup["DMTG_WAT"] == "0.80"


def test_a_test_of_velocities_alone_is_a_test_of_the_file(tmp_path: Path) -> None:
    groups = dict(synthetic.ags_groups("SDMT9001"))
    velocities = [
        ("SDMT9001", "1 VS", depth, *(None,) * 7, velocity, *(None,) * 5)
        for depth, velocity in ((1.0, 508), (1.5, 198))
    ]
    pressures = [("SDMT9001", "2 DMT", *row[2:]) for row in groups["DMTT"][2]]
    groups["DMTT"] = (*groups["DMTT"][:2], [*velocities, *pressures])
    groups["DMTG"] = (
        *groups["DMTG"][:2],
        [("SDMT9001", name, *(None,) * 7) for name in ("1 VS", "2 DMT")],
    )

    seismic, blade = ags.read_tests(written(tmp_path, synthetic.ags3(groups)))

    assert (seismic.test, blade.test) == ("1 VS", "2 DMT")
    assert [(row["DMTT_DPTH"], row["DMTT_SWV"]) for row in seismic.rows] == [
        ("1.00", "508"),
        ("1.50", "198"),
    ]
    assert seismic.setup == {"DMTG_WAT": "", "DMTG_BCVA": "", "DMTG_BCVB": ""}
    assert len(blade.rows) == 3


def test_a_file_without_the_group_of_readings_has_no_test(tmp_path: Path) -> None:
    groups = {"PROJ": synthetic.ags_groups()["PROJ"]}

    assert ags.read_tests(written(tmp_path, synthetic.ags4(groups))) == []


@pytest.mark.parametrize("missing", ["DMTT_APTB", "DMTT_DPTH", "DMTG_TESN"])
def test_a_group_without_a_listed_heading_is_not_read(
    tmp_path: Path, missing: str
) -> None:
    groups = dict(synthetic.ags_groups())
    headings, units, rows = groups["DMTT"]
    at = headings.index(missing)
    groups["DMTT"] = (
        (*headings[:at], *headings[at + 1 :]),
        (*units[:at], *units[at + 1 :]),
        [(*row[:at], *row[at + 1 :]) for row in rows],
    )

    with pytest.raises(ags.AgsError, match="headings"):
        ags.read_tests(written(tmp_path, synthetic.ags4(groups)))


@pytest.mark.parametrize("make", [synthetic.ags4, synthetic.ags3])
def test_no_field_that_names_people_is_read(tmp_path: Path, make) -> None:  # noqa: ANN001
    for groups in (synthetic.ags_groups(), synthetic.point_groups()):
        if make is synthetic.ags3 and "DMTP" in groups:
            continue
        tests = ags.read_tests(written(tmp_path, make(groups)))

        assert tests
        assert not [person for person in synthetic.PEOPLE if person in repr(tests)]


def test_a_file_that_cannot_be_opened_is_an_error_of_its_own(tmp_path: Path) -> None:
    with pytest.raises(ags.AgsError):
        ags.read_tests(tmp_path / "SDMT_5_AGS01.ags")


def test_a_field_too_long_to_read_is_an_error_of_the_file(tmp_path: Path) -> None:
    # The reader of rows of a file of version 3 refuses a field of more than
    # 131,072 characters.
    text = synthetic.ags3(synthetic.ags_groups("SDMT-01"))
    text += '"**FILE"\r\n"*FILE_FSET"\r\n"' + "x" * 140_000 + '"\r\n'

    with pytest.raises(ags.AgsError, match="Error: field larger than field limit"):
        ags.read_tests(written(tmp_path, text))


def test_a_long_field_of_a_file_of_version_4_does_not_keep_its_tests_from_being_read(
    tmp_path: Path,
) -> None:
    # The reader of files of version 4 takes a field of any length.
    text = synthetic.ags4(synthetic.ags_groups("SDMT-01"))
    plain = ags.read_tests(written(tmp_path, text))
    text += (
        '"GROUP","FILE"\r\n"HEADING","FILE_FSET"\r\n"DATA","' + "x" * 140_000 + '"\r\n'
    )

    assert ags.read_tests(written(tmp_path, text)) == plain


@pytest.mark.parametrize("group", ["DMTG", "DMTP"])
def test_a_group_that_names_its_tests_otherwise_is_not_read(
    tmp_path: Path, group: str
) -> None:
    groups = dict(synthetic.point_groups())
    headings, units, rows = groups[group]
    groups[group] = (("LOCA_ID", *headings[1:]), units, rows)

    with pytest.raises(ags.HeadingsError, match=group):
        ags.read_tests(written(tmp_path, synthetic.ags4(groups)))


def test_a_continuation_line_of_version_3_is_joined_to_the_reading_it_continues(
    tmp_path: Path,
) -> None:
    text = synthetic.ags3(synthetic.ags_groups("SDMT9001"))
    lines = text.split("\r\n")
    first_reading = next(
        place
        for place, line in enumerate(lines)
        if line.startswith('"SDMT9001","1","0.20"')
    )
    # The B reading of the first reading (300.00) breaks inside its number,
    # and its remark, the last heading, goes on: each part under its own
    # heading of the continuation line, the mark in the place of the first.
    cells = next(csv.reader([lines[first_reading]]))
    b_reading = synthetic.AGS_READING_HEADINGS.index("DMTT_PTB")
    remark = synthetic.AGS_READING_HEADINGS.index("DMTT_REM")
    assert cells[b_reading] == "300.00"
    cells[b_reading] = "30"
    continuation = ["<CONT>", *[""] * (len(cells) - 1)]
    continuation[b_reading] = "0.00"
    continuation[remark] = "x"
    lines[first_reading] = ",".join(f'"{cell}"' for cell in cells)
    lines.insert(first_reading + 1, ",".join(f'"{cell}"' for cell in continuation))

    plain = ags.read_tests(written(tmp_path, text))
    continued = ags.read_tests(written(tmp_path, "\r\n".join(lines)))

    assert continued == plain
    assert [len(test.rows) for test in continued] == [3]
    assert continued[0].rows[0]["DMTT_PTB"] == "300.00"


def test_a_continuation_line_of_version_3_that_continues_no_reading_is_not_read(
    tmp_path: Path,
) -> None:
    text = synthetic.ags3(synthetic.ags_groups("SDMT9001"))
    lines = text.split("\r\n")
    units = lines.index('"**DMTT"') + 2
    lines.insert(units + 1, '"<CONT>","more"')

    with pytest.raises(ags.AgsError, match="rows that are not read: CONT"):
        ags.read_tests(written(tmp_path, "\r\n".join(lines)))


@pytest.mark.parametrize(
    ("old", "new"),
    [(',"m/s"', ""), ('"<UNITS>","","m"', '"<UNITS>","","m","m"')],
    ids=["a unit left out", "a unit too many"],
)
def test_a_row_of_units_of_version_3_that_is_not_as_long_as_its_headings_is_not_read(
    tmp_path: Path, old: str, new: str
) -> None:
    # A unit left out in the middle would put every later unit under the
    # heading on its left.
    text = synthetic.ags3(synthetic.ags_groups("SDMT9001"))
    lines = [
        line.replace(old, new, 1) if line.startswith('"<UNITS>","","m"') else line
        for line in text.split("\r\n")
    ]
    assert lines != text.split("\r\n")

    with pytest.raises(ags.AgsError, match="row of units of the group DMTT"):
        ags.read_tests(written(tmp_path, "\r\n".join(lines)))


def test_a_group_with_a_heading_written_twice_is_an_error_of_the_file(
    tmp_path: Path,
) -> None:
    # An AGS 3 file, which the tolerant reader reads, writes a heading of the
    # readings twice: the stage refuses the file with the reason.
    groups = dict(synthetic.ags_groups("SDMT9001"))
    headings, units, rows = groups["DMTT"]
    at = headings.index("DMTT_ETVS")
    groups["DMTT"] = ((*headings[:at], "DMTT_EGAM", *headings[at + 1 :]), units, rows)

    with pytest.raises(
        ags.AgsError, match="^the heading DMTT_EGAM is written twice in the group DMTT$"
    ):
        ags.read_tests(written(tmp_path, synthetic.ags3(groups)))


def test_two_rows_of_one_depth_of_what_was_worked_out_are_joined_to_no_reading(
    tmp_path: Path,
) -> None:
    groups = dict(synthetic.point_groups())
    headings, units, rows = groups["DMTP"]
    groups["DMTP"] = (headings, units, [*rows, rows[0]])

    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    assert "DMTP_DSD" not in test.rows[0]
    assert test.rows[1]["DMTP_DSD"] == "SILT"


def test_a_row_without_a_depth_is_left_out_and_counted(tmp_path: Path) -> None:
    groups = dict(synthetic.ags_groups())
    headings, units, rows = groups["DMTT"]
    groups["DMTT"] = (headings, units, [*rows, (*rows[0][:2], None, *rows[0][3:])])
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert len(table.readings) == 3
    assert "1 row without a depth left out" in table.notes


def test_readings_under_a_unit_that_is_not_known_are_left_empty(tmp_path: Path) -> None:
    groups = dict(synthetic.ags_groups())
    headings, units, rows = groups["DMTT"]
    at = headings.index("DMTT_PTA")
    groups["DMTT"] = (headings, (*units[:at], *("psi",) * 3, *units[at + 3 :]), rows)
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert [reading.measured for reading in table.readings] == [
        (None, None, None, 107.75, 260.0, None),
        (None, None, None, 155.25, 360.0, 35.0),
        (None, None, None, 201.75, 480.0, None),
    ]
    assert "the readings are headed psi: A, B and C not stored" in table.notes


def test_a_test_of_readings_alone_whose_unit_nothing_shows_is_refused(
    tmp_path: Path,
) -> None:
    readings = [(*reading[:4], None, None, None) for reading in synthetic.READINGS]
    groups = synthetic.ags_groups(readings=readings)
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    of_the_test = ags.judged(test)

    assert of_the_test.table.refusal == "units not known"
    assert of_the_test.table.readings == ()
    assert ags.CANNOT_BE_CHECKED in of_the_test.table.notes
    assert of_the_test.findings == ()


def test_a_reading_left_with_nothing_is_left_out_and_counted(tmp_path: Path) -> None:
    # The first reading has A and B alone, and p1 is B less the calibration
    # in neither unit, so that A, B and C are not stored.
    readings = [
        (0.2, 100, 300, None, None, None, None),
        (0.4, 150, 400, None, 155.25, 222, None),
        (0.6, 200, 520, None, 201.75, 222, None),
    ]
    groups = synthetic.ags_groups(readings=readings)
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert [reading.depth_m for reading in table.readings] == [0.4, 0.6]
    assert "1 reading with A, B or C alone left out" in table.notes


def _with_unit(
    groups: synthetic.AgsGroups, heading: str, unit: str
) -> synthetic.AgsGroups:
    """Give a heading of the group of readings another stated unit."""
    groups = dict(groups)
    headings, units, rows = groups["DMTT"]
    at = headings.index(heading)
    groups["DMTT"] = (headings, (*units[:at], unit, *units[at + 1 :]), rows)
    return groups


def test_readings_under_each_other_s_headings_of_bar_are_refused(
    tmp_path: Path,
) -> None:
    # The corrected pressures stand under the headings of the readings,
    # which are of bar, and the readings under those of the pressures: the
    # exchange is found before the readings' unit decides anything, and the
    # corrected pressures, under headings of bar, are refused as anywhere.
    exchanged = synthetic.under_each_other_s_headings(synthetic.READINGS)
    groups = synthetic.ags_groups(readings=exchanged)
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert table.refusal == "units not known"
    assert table.readings == ()
    told = (
        "units: the corrected pressures, under the headings of the readings, "
        "are headed bar"
    )
    assert table.notes == (told,)


def test_readings_under_each_other_s_headings_of_kpa_are_stored_under_what_they_are(
    tmp_path: Path,
) -> None:
    # The source's own export, its readings headed kPa, under each other's
    # headings, its C and p2 never filled and the heading of C with no unit:
    # the exchange is found before the unit of the empty column is judged.
    readings = [
        (*reading[:3], None, *reading[4:6], None) for reading in synthetic.READINGS
    ]
    exchanged = synthetic.under_each_other_s_headings(readings)
    groups = _with_unit(synthetic.point_groups(tests={"1": exchanged}), "DMTT_PTC", "")
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert table.refusal == ""
    assert [reading.measured for reading in table.readings] == [
        (100.0, 300.0, None, 107.75, 260.0, None),
        (150.0, 400.0, None, 155.25, 360.0, None),
        (200.0, 520.0, None, 201.75, 480.0, None),
    ]


def test_readings_whose_unused_column_states_no_unit_are_kept(tmp_path: Path) -> None:
    # The source's own export with its C column never filled and no unit
    # stated for it: the unit of a column that holds no value says nothing
    # of the readings, which are headed kPa.
    readings = [
        (*reading[:3], None, *reading[4:6], None) for reading in synthetic.READINGS
    ]
    groups = _with_unit(synthetic.point_groups(tests={"1": readings}), "DMTT_PTC", "")
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert [reading.measured for reading in table.readings] == [
        (100.0, 300.0, None, 107.75, 260.0, None),
        (150.0, 400.0, None, 155.25, 360.0, None),
        (200.0, 520.0, None, 201.75, 480.0, None),
    ]
    assert not [note for note in table.notes if "not stored" in note]


def test_a_reading_that_the_exchange_leaves_with_no_value_is_counted_once(
    tmp_path: Path,
) -> None:
    # Under each other's headings, C and p2 not told apart (p2 − C is not
    # the lift of A): they are left empty, and the last reading, which had
    # nothing else, is left out and counted once, for that reason.
    readings = [
        synthetic.READINGS[0],
        (*synthetic.READINGS[1][:6], 99),
        synthetic.READINGS[2],
        (0.8, None, None, 30, None, None, 40),
    ]
    exchanged = synthetic.under_each_other_s_headings(readings)
    groups = synthetic.point_groups(tests={"1": exchanged})
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert [reading.depth_m for reading in table.readings] == [0.2, 0.4, 0.6]
    assert [note for note in table.notes if "left out" in note] == [
        "1 reading left with no value left out"
    ]


@pytest.mark.parametrize("readings", [3, 2, 1])
def test_a_test_whose_p1_stands_above_b_in_every_reading_is_not_stored(
    tmp_path: Path, readings: int
) -> None:
    # Under each other's headings with each set in its own unit: the
    # corrected pressures in bar under the headings of the readings, of bar,
    # and the readings in kPa under those of the pressures, of kPa. The
    # values as held are a hundred times apart, so no exchange is borne out,
    # and the unit of the readings is not either. Read in the unit of its
    # heading, B stands below p1 in every reading: p1 is B less the
    # corrections of the membrane, and the test is not stored.
    in_bar = [
        (depth, *(None if p is None else p / 100 for p in (p0, p1, p2)), a, b, c)
        for depth, a, b, c, p0, p1, p2 in synthetic.READINGS
    ]
    # One reading that holds both B and p1 is enough to tell an impossibility.
    in_bar = in_bar[:readings]
    velocities = synthetic.AGS_VELOCITIES[:readings]
    groups = synthetic.ags_groups(readings=in_bar, velocities=velocities)
    (test,) = ags.read_tests(written(tmp_path, synthetic.ags4(groups)))

    table = ags.judged(test).table

    assert table.refusal == layouts.HEADINGS_CONTRADICTED
    assert table.readings == ()
    assert ags.P1_ABOVE_B in table.notes


def _without(
    groups: synthetic.AgsGroups, group: str, heading: str
) -> synthetic.AgsGroups:
    """Take a heading, with its unit and its cells, out of a group."""
    headings, units, rows = groups[group]
    keep = [place for place, name in enumerate(headings) if name != heading]
    return {
        **groups,
        group: (
            tuple(headings[place] for place in keep),
            tuple(units[place] for place in keep),
            [tuple(row[place] for place in keep) for row in rows],
        ),
    }


@pytest.mark.parametrize(
    ("group", "heading", "listed"),
    [
        ("DMTT", "DMTT_PTA", synthetic.AGS_READING_HEADINGS),
        ("DMTG", "DMTG_TESN", synthetic.AGS_TEST_HEADINGS),
    ],
)
def test_a_group_without_its_listed_headings_is_refused_with_its_headings(
    tmp_path: Path, group: str, heading: str, listed: tuple[str, ...]
) -> None:
    groups = _without(synthetic.ags_groups("SDMT-01"), group, heading)
    path = tmp_path / "SDMT_5_AGS01.ags"
    path.write_text(synthetic.ags4(groups))
    headings = ", ".join(name for name in listed if name != heading)

    with pytest.raises(ags.HeadingsError) as refused:
        ags.read_tests(path)

    assert str(refused.value) == (
        f"the headings of the group {group} are not the listed ones: {headings}"
    )
