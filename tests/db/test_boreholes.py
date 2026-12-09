"""Boreholes go from the result files of the borehole stage into the new shape."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.borehole import ags_miner, increments, miner, results
from geotech_extract.borehole.report import SPTReport, result_of
from geotech_extract.config import load_defaults
from geotech_extract.db import boreholes, schema, shape
from geotech_extract.db.records import RecordRef
from geotech_extract.db.registry import Registry
from geotech_extract.inputs import InputError
from geotech_extract.parameters import borehole_parameters
from tests.borehole import synthetic

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "c sha256:0", "{}"
)
RECORD = 7
RECORDS = {RECORD: RecordRef(10_000_001, ("nzgd", "7", "2019-03-01T00:00:00Z"))}
NO_DENSITY = pd.DataFrame(
    columns=pd.Index(["top_depth_m", "bottom_depth_m", "density_description"])
)


def _report(
    tests: pd.DataFrame,
    soil: pd.DataFrame | None = None,
    density: pd.DataFrame | None = None,
    name: str = "Borehole_7_AGS01.ags",
    efficiency: float | None = None,
) -> SPTReport:
    return SPTReport(
        borehole_id=RECORD,
        nzgd_id=RECORD,
        efficiency=efficiency,
        extracted_gwl=2.3,
        extracted_diameter=100.0,
        extracted_casing_diameter=150.0,
        source_file=Path(name),
        spt_measurements=tests,
        soil_measurements=pd.DataFrame({"top_depth": [], "soil_types": []})
        if soil is None
        else soil,
        density_measurements=NO_DENSITY if density is None else density,
    )


def _ags_tests(**columns: list) -> pd.DataFrame:
    """The table of tests of an AGS report, with what is not given left empty."""
    length = len(columns["Depth"])
    names = (
        "Depth", "ISPT_MAIN", "ISPT_NVAL", "ISPT_REP", "main_as_written",
        "nval_as_written", "reported_as_written", "increment_blows",
        "increment_penetrations_mm", "main_drive_blows", "main_drive_penetration_mm",
        "outcome", "energy_ratio_percent",
    )  # fmt: skip
    return pd.DataFrame({name: columns.get(name, [None] * length) for name in names})


def _write(report: SPTReport, kind: str, folder: Path) -> Path:
    """Write the result of a report of the given kind, as the miners do."""
    return results.write(result_of(report, kind), folder)


class Workspace:
    """The result files of the borehole stage, in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.results = folder / "any" / "results of boreholes"
        self.database = folder / "new.db"
        self.registry = folder / "ids.db"

    def load(self, build_id: str = "b1") -> tuple[sqlite3.Connection, boreholes.Loaded]:
        self.database.unlink(missing_ok=True)
        schema.create(self.database, shape.AS_EXTRACTED, BUILD)
        connection = sqlite3.connect(self.database)
        connection.execute("pragma foreign_keys = on")
        connection.execute(
            "insert into record (record_id, source, source_record_id, source_type,"
            " source_status) values (10000001, 'nzgd', '7', 'RC', 'listed')"
        )
        registry = Registry(self.registry)
        loaded = boreholes.load(connection, self.results, RECORDS, registry, build_id)
        registry.commit()
        connection.commit()
        return connection, loaded


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def test_each_result_is_one_borehole_reading(workspace: Workspace) -> None:
    _write(
        _report(
            _ags_tests(Depth=["1.5"], ISPT_MAIN=["12"], ISPT_NVAL=["12"]),
            efficiency=72.0,
        ),
        "AGS",
        workspace.results,
    )
    _write(
        _report(
            pd.DataFrame({"Depth": [1.5], "N": [12.0]}),
            name="Borehole_7_Rep01.pdf; Borehole_7_Rep02.pdf",
        ),
        "PDF",
        workspace.results,
    )

    connection, loaded = workspace.load()

    assert loaded.ids == {(RECORD, "AGS"): 30_000_001, (RECORD, "PDF"): 30_000_002}
    assert connection.execute(
        "select borehole_id, record_id, source_file, source_file_kind, spt_source_file,"
        " soil_source_file, hammer_efficiency_percent, measured_gwl_m,"
        " borehole_diameter_mm, casing_diameter_mm from borehole order by borehole_id"
    ).fetchall() == [
        (30_000_001, 10_000_001, "Borehole_7_AGS01.ags", "AGS", "Borehole_7_AGS01.ags", None, 72.0, 2.3, 100.0, 150.0),
        (30_000_002, 10_000_001, "Borehole_7_Rep01.pdf; Borehole_7_Rep02.pdf", "PDF", "Borehole_7_Rep01.pdf; Borehole_7_Rep02.pdf", None, None, 2.3, 100.0, 150.0),
    ]  # fmt: skip
    assert schema.type_faults(connection) == []
    # What the findings of the boreholes are written from: the results as
    # read, and the figure each row holds.
    assert [(result.record, result.kind) for result in loaded.results] == [
        (RECORD, "AGS"),
        (RECORD, "PDF"),
    ]
    assert loaded.efficiency_held == {(RECORD, "AGS"): 72.0, (RECORD, "PDF"): None}


def test_the_tests_carry_the_reconciled_count_and_the_files_own_words(
    workspace: Workspace,
) -> None:
    _write(
        _report(
            _ags_tests(
                Depth=["3.00", "1.50", "4.50"],
                ISPT_MAIN=["28", "7", ""],
                ISPT_NVAL=["28", "", "50"],
                ISPT_REP=["", "", "N=50+"],
                main_as_written=["4", "4", "0"],
                nval_as_written=["28", None, "50"],
                reported_as_written=[None, None, "N=50+"],
                main_drive_blows=[28, 7, None],
                main_drive_penetration_mm=[300.0, 300.0, None],
                outcome=[
                    increments.COMPLETE,
                    increments.COMPLETE,
                    increments.NO_MAIN_DRIVE,
                ],
            )
        ),
        "AGS",
        workspace.results,
    )

    connection, _ = workspace.load()

    # In order of depth, whatever the order of the file.
    assert connection.execute(
        "select test_number, depth_m, n_value, refusal, main_drive_blows,"
        " main_drive_penetration_mm, main_as_written, nval_as_written,"
        " reported_as_written from spt_test order by test_number"
    ).fetchall() == [
        (1, 1.5, 7, None, 7, 300.0, "4", None, None),
        (2, 3.0, 28, None, 28, 300.0, "4", "28", None),
        (3, 4.5, None, "in the seating drive", None, None, "0", "50", "N=50+"),
    ]


def test_text_in_a_total_is_kept_as_written_and_is_no_number(
    workspace: Workspace,
) -> None:
    _write(
        _report(
            _ags_tests(
                Depth=["1.5"],
                ISPT_NVAL=["50+"],
                nval_as_written=["50+"],
                reported_as_written=["50+"],
            )
        ),
        "AGS",
        workspace.results,
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select n_value, refusal, nval_as_written from spt_test"
    ).fetchall() == [(None, "reported", "50+")]
    assert schema.type_faults(connection) == []


def test_the_count_of_a_pdf_is_its_n_value_and_what_it_writes(
    workspace: Workspace,
) -> None:
    _write(
        _report(pd.DataFrame({"Depth": [1.5], "N": [23.0]}), name="log.pdf"),
        "PDF",
        workspace.results,
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select n_value, refusal, main_as_written, nval_as_written from spt_test"
    ).fetchall() == [(23, None, "23", None)]


def test_a_refusal_that_a_pdf_log_prints_is_no_n_value(
    workspace: Workspace, tmp_path: Path
) -> None:
    # A made-up log drawn at 100 points to the metre: a complete count, then
    # counts that the log marks as refused, each in a form logs print.
    labels = tuple((72, 700 - 100 * depth, f"{depth}.0") for depth in range(1, 7))
    counts = tuple(
        (300, 694 - 100 * depth, text)
        for depth, text in enumerate(
            ("N = 14", "N>50", "N = 50+", "N=50/75mm", "N = 25+", "N=60/40"), start=1
        )
    )
    log = synthetic.write_pdf_log(tmp_path / "log.pdf", only=(*labels, *counts))
    miner.mine_borehole_log(
        [(RECORD, log)],
        workspace.results,
        borehole_parameters(load_defaults()["parameters"]),
        workers=1,
    )

    connection, _ = workspace.load()

    # The test the log marks as refused has no N value, is refused where
    # the log does not say, and keeps its count as the log writes it.
    assert connection.execute(
        "select depth_m, n_value, refusal, main_as_written from spt_test"
        " order by test_number"
    ).fetchall() == [
        (1.0, 14, None, "14"),
        (2.0, None, "reported", ">50"),
        (3.0, None, "reported", "50+"),
        (4.0, None, "reported", "50/75mm"),
        (5.0, None, "reported", "25+"),
        (6.0, None, "reported", "60/40"),
    ]


@pytest.mark.parametrize(
    "totals",
    [("ISPT_MAIN", "ISPT_NVAL"), ()],
    ids=["empty columns of totals", "no columns of totals"],
)
def test_the_tests_of_a_file_without_totals_are_stored_one_by_one(
    workspace: Workspace, tmp_path: Path, totals: tuple[str, ...]
) -> None:
    # A file that gives no total for any test of the borehole, whether its
    # columns of totals are there and empty or not there at all. Each test
    # that reports its result, or gives the blows of its increments, is a
    # test; one that gives nothing is not.
    columns = (
        "ISPT_TOP", *totals, "ISPT_REP",
        *(f"ISPT_INC{place}" for place in range(1, 7)),
        *(f"ISPT_PEN{place}" for place in range(1, 7)),
    )  # fmt: skip
    blank = [""] * len(totals)
    tests = (
        ("1.50", *blank, "2/3//4/5/6/7,N=22", *[""] * 12),
        ("3.00", *blank, "1,2,3,4,5,6,N=18", *[""] * 12),
        ("4.50", *blank, "0//1/1/2/2 N=6 (rod weight)", *[""] * 12),
        ("6.00", *blank, "", *[""] * 12),
        ("7.50", *blank, "12//25 for 40mm N=50+", *[""] * 12),
        ("9.00", *blank, "", "20", "30", *[""] * 4, "75", "75", *[""] * 4),
        ("10.50", *blank, "see the remarks", *[""] * 12),
        ("12.00", *blank, "2/3//4/5/6/7,N=21", *[""] * 12),
    )
    lines = (
        '"GROUP","ISPT"',
        ",".join(f'"{cell}"' for cell in ("HEADING", "LOCA_ID", *columns)),
        ",".join(f'"{cell}"' for cell in ("UNIT", "", "m", *[""] * (len(columns) - 1))),
        ",".join(
            f'"{cell}"' for cell in ("TYPE", "ID", "2DP", *["X"] * (len(columns) - 1))
        ),
        *(",".join(f'"{cell}"' for cell in ("DATA", "BH01", *test)) for test in tests),
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, "Site A [BH01]")],
        workspace.results,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        borehole_parameters(load_defaults()["parameters"]),
    )

    connection, _ = workspace.load()

    # The N value of a reported result that gives the test by its six
    # increments (or a seating drive in one figure and four), and agrees
    # with the N value it states; none where it disagrees or is not read.
    assert connection.execute(
        "select depth_m, n_value, refusal, reported_as_written from spt_test"
        " order by test_number"
    ).fetchall() == [
        (1.5, 22, None, "2/3//4/5/6/7,N=22"),
        (3.0, 18, None, "1,2,3,4,5,6,N=18"),
        (4.5, 6, None, "0//1/1/2/2 N=6 (rod weight)"),
        (7.5, None, "reported", "12//25 for 40mm N=50+"),
        (9.0, None, "in the seating drive", None),
        (10.5, None, None, "see the remarks"),
        (12.0, None, None, "2/3//4/5/6/7,N=21"),
    ]


def test_a_zero_that_the_miner_takes_for_a_refusal_leaves_no_n_value(
    workspace: Workspace, tmp_path: Path
) -> None:
    # ISPT_MAIN 0 beside an ISPT_NVAL of 50, with blows in the seating
    # drive whose penetrations the file does not give: the miner takes the 0
    # for the main drive of a refused test. A bare N value of 50 with
    # nothing else, and a 0 beside a lower N value, are left as they were.
    ags_file = synthetic.write_spt_ags(
        tmp_path / "Borehole_7.ags",
        [
            ("10.50", "", "0", "50", "", "8", "42", *[""] * 10),
            ("12.00", "", "", "50", "", *[""] * 12),
            ("13.50", "", "0", "10", "", *[""] * 12),
        ],
    )
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, "Site A [BH01]")],
        workspace.results,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        borehole_parameters(load_defaults()["parameters"]),
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select depth_m, n_value, refusal, main_as_written, nval_as_written"
        " from spt_test order by test_number"
    ).fetchall() == [
        (10.5, None, "reported", "0", "50"),
        (12.0, 50, None, None, "50"),
        (13.5, 10, None, "0", "10"),
    ]


_SPT_COLUMNS = (
    "ISPT_TOP", "ISPT_SEAT", "ISPT_MAIN", "ISPT_NVAL", "ISPT_NPEN", "ISPT_REP",
    *(f"ISPT_INC{place}" for place in range(1, 7)),
    *(f"ISPT_PEN{place}" for place in range(1, 7)),
)  # fmt: skip


def _stored_spt_tests(
    workspace: Workspace,
    tmp_path: Path,
    tests: tuple[tuple[str, ...], ...],
    columns: tuple[str, ...] = _SPT_COLUMNS,
) -> list[tuple]:
    """Mine an AGS file of one borehole with these rows of ISPT, each with its
    cells under ``columns``, load it, and give each test's depth, N value,
    refusal and main drive."""
    lines = (
        '"GROUP","ISPT"',
        ",".join(f'"{cell}"' for cell in ("HEADING", "LOCA_ID", *columns)),
        ",".join(f'"{cell}"' for cell in ("UNIT", "", "m", *[""] * (len(columns) - 1))),
        ",".join(
            f'"{cell}"' for cell in ("TYPE", "ID", "2DP", *["X"] * (len(columns) - 1))
        ),
        *(",".join(f'"{cell}"' for cell in ("DATA", "BH01", *test)) for test in tests),
        "",
    )
    ags_file = tmp_path / "Borehole_7.ags"
    ags_file.write_bytes("\r\n".join(lines).encode("ascii"))
    ags_miner.mine_borehole_log(
        [(RECORD, ags_file, "Site A [BH01]")],
        workspace.results,
        tmp_path / "logs" / "ags_log.csv",
        tmp_path / "ags_warnings",
        tmp_path / "logs" / "ags_groundwater_readings.csv",
        borehole_parameters(load_defaults()["parameters"]),
    )
    connection, _ = workspace.load()
    return connection.execute(
        "select depth_m, n_value, refusal, main_drive_blows, main_drive_penetration_mm"
        " from spt_test order by test_number"
    ).fetchall()


def test_a_main_drive_that_the_file_gives_as_complete_is_its_n_value(
    workspace: Workspace, tmp_path: Path
) -> None:
    # Files that write the lengths of the increments in the columns of the
    # blows (ISPT_INC) and the blows in those of the lengths (ISPT_PEN), in
    # two forms. Blows in four increments under 75 mm in all six columns:
    # read as a main drive stopped at 150 mm, the third and fourth being its
    # two figures of 150 mm. A first increment of 0 blows given 0 mm, then
    # five of 75 mm: read with the seating as the first 150 mm, a main drive
    # of 225 mm, where the file's own split puts increments 3 to 6, 300 mm,
    # in the main drive. The file gives the seating as the first two
    # increments' blows, a main drive of 300 mm, two totals that agree, below
    # 50, the blows of its main drive, and reports that count or nothing: the
    # main drive is complete. Each other test lacks one of these and stays.
    lengths = ("75",) * 6
    tests = (
        ("1.50", "5", "16", "16", "300", "16", *lengths, "2", "3", "7", "9", "", ""),
        ("2.00", "5", "16", "16", "300", "", *lengths, "2", "3", "7", "9", "", ""),
        # Totals of 50: a refusal whose penetration is a template value.
        ("3.00", "9", "50", "50", "300", "50", *lengths, "4", "5", "25", "25", "", ""),
        # Totals that do not agree.
        ("4.50", "5", "16", "18", "300", "16", *lengths, "2", "3", "7", "9", "", ""),
        # The first increment 0 blows given 0 mm.
        ("6.00", "1", "12", "12", "300", "12", "0", "75", "75", "75", "75", "75",
         "0", "1", "3", "3", "3", "3"),
        # A main drive the file says stopped at 150 mm.
        ("7.50", "5", "16", "16", "150", "16", *lengths, "2", "3", "7", "9", "", ""),
        # Words of refusal.
        ("9.00", "5", "16", "16", "300", "16 for 150mm", *lengths, "2", "3", "7", "9",
         "", ""),
    )  # fmt: skip

    assert _stored_spt_tests(workspace, tmp_path, tests) == [
        (1.5, 16, None, 16, 300.0),
        (2.0, 16, None, 16, 300.0),
        (3.0, None, "in the main drive", 50, 150.0),
        (4.5, None, None, 16, 150.0),
        (6.0, 12, None, 12, 300.0),
        (7.5, None, None, 16, 150.0),
        (9.0, None, "in the main drive", 16, 150.0),
    ]


_NOT_THE_FORMS_OF_A_COMPLETE_MAIN_DRIVE = (
    # One figure of main drive.
    (("2.0", "5", "7", "7", "300", ""), ("2", "3", "7", "", "", ""),
     (2.0, None, None, 7, 75.0)),
    # Three figures of main drive.
    (("3.0", "5", "20", "20", "300", ""), ("2", "3", "7", "9", "4", ""),
     (3.0, None, None, 20, 225.0)),
    # A reported result of other words than the count.
    (("5.0", "5", "16", "16", "300", "stopped on a cobble"),
     ("2", "3", "7", "9", "", ""), (5.0, None, None, 16, 150.0)),
)  # fmt: skip
"""Rows of ISPT (depth, totals and the reported result; the blows of the six
increments) that are not the forms of :func:`test_a_main_drive_that_the_file_gives_as_complete_is_its_n_value`,
and what each stores: a main drive stopped short."""


@pytest.mark.parametrize(
    "blows_in_the_columns_of_the_blows",
    [True, False],
    ids=["blows in ISPT_INC", "blows in ISPT_PEN"],
)
def test_a_main_drive_of_another_form_stays_short(
    workspace: Workspace, tmp_path: Path, blows_in_the_columns_of_the_blows: bool
) -> None:
    # Under 75 mm in all six columns, written where the lengths stand in
    # either set of columns. Blows of 49 in 150 mm and 0 after 25 blows of
    # seating are read so only where the file writes the lengths in the
    # columns of the blows, as the files of the two forms do.
    lengths = ("75",) * 6
    forms = list(_NOT_THE_FORMS_OF_A_COMPLETE_MAIN_DRIVE)
    if blows_in_the_columns_of_the_blows:
        forms += [
            (("4.0", "25", "49", "49", "300", ""), ("10", "15", "24", "25", "", ""),
             (4.0, None, None, 49, 150.0)),
            (("7.0", "25", "0", "0", "300", ""), ("10", "15", "0", "0", "", ""),
             (7.0, None, None, 0, 150.0)),
        ]  # fmt: skip
    tests = tuple(
        (*row, *blows, *lengths)
        if blows_in_the_columns_of_the_blows
        else (*row, *lengths, *blows)
        for row, blows, _stored in forms
    )

    assert _stored_spt_tests(workspace, tmp_path, tests) == sorted(
        stored for _row, _blows, stored in forms
    )


_LENGTHS_IN_THE_COLUMNS_OF_THE_BLOWS = (
    # Read in their places already: 75 in every increment where the blows
    # should stand.
    ("1.00", "4", "14", "14", "300", "14", *("75",) * 6, "2", "2", "3", "3", "4", "4"),
    # Another first length: the file's totals are the blows of the columns
    # of the lengths, and the lengths make no more than a whole test.
    ("3.00", "1", "2", "2", "300", "2", "60", *("75",) * 5, "1", "0", "0", "0", "1", "1"),
    ("4.00", "1", "4", "4", "300", "4", "0", "25", *("75",) * 4, "0", "1", "0", "2", "1", "1"),
    ("5.00", "2", "3", "3", "282", "3", *("75",) * 4, "57", "75", "1", "1", "1", "1", "0", "1"),
    ("6.00", "10", "67", "60", "150", "60", *("75",) * 4, "0", "0", "5", "5", "7", "60", "", ""),
    # Lengths of more than a whole test.
    ("7.00", "2", "1", "1", "600", "1", "75", "75", "600", "0", "0", "0", "1", "1", "1", "0", "0", "0"),
    # Totals that are the blows of neither set.
    ("8.00", "1", "3", "3", "300", "3", "60", *("75",) * 5, "1", "0", "0", "0", "1", "1"),
)  # fmt: skip
"""Tests of a file that writes the lengths of the increments in the columns
of the blows (ISPT_INC) and the blows in those of the lengths (ISPT_PEN)."""


@pytest.mark.parametrize(
    ("tests_read_in_their_places", "stored"),
    [
        (
            8,
            [
                (1.0, 14, None, 14, 300.0),
                (3.0, 2, None, None, None),
                (4.0, 4, None, None, None),
                (5.0, None, None, 3, 282.0),
                (6.0, None, "in the main drive", 67, 150.0),
                (7.0, None, None, None, None),
                (8.0, None, None, None, None),
            ],
        ),
        (
            1,
            [
                (1.0, 14, None, 14, 300.0),
                (3.0, None, None, None, None),
                (4.0, None, None, None, None),
                (5.0, None, None, None, None),
                (6.0, 67, None, None, None),
                (7.0, None, None, None, None),
                (8.0, None, None, None, None),
            ],
        ),
    ],
    ids=["most tests of the borehole so", "few tests of the borehole so"],
)
def test_lengths_in_the_columns_of_the_blows_are_read_as_lengths_where_the_totals_say_so(
    workspace: Workspace,
    tmp_path: Path,
    tests_read_in_their_places: int,
    stored: list[tuple],
) -> None:
    # A test whose first length is not 75 is not told by its lengths alone.
    # Where the file's totals are the blows of the columns of the lengths and
    # not of those of the blows, and most of the borehole's other tests are
    # written so, its two sets of columns are in each other's place too.
    first, *others = _LENGTHS_IN_THE_COLUMNS_OF_THE_BLOWS
    more_of_the_first = tuple(
        (f"{10 + more:.2f}", *first[1:])
        for more in range(tests_read_in_their_places - 1)
    )

    assert _stored_spt_tests(
        workspace, tmp_path, (first, *others, *more_of_the_first)
    ) == stored + [
        (10.0 + more, 14, None, 14, 300.0)
        for more in range(tests_read_in_their_places - 1)
    ]


_LAST_CELL_TOLD_BY_THE_REPORTED_RESULT = (
    # The reported result, the cells of the blows, and what is stored of the
    # main drive (blows, length), each refused in the main drive.
    ("8,12,15,15 for 15mm", "5,6,8,12,15,15", (50, 240.0)),
    ("N=36 (5,6/ 10,12,14 for 40mm)", "5,6,10,12,14,40", (36, 190.0)),
    ("(4,5/ 8,9,10 for 30mm)", "4,5,8,9,10,30", (27, 180.0)),
    ("for 30mm", "4,5,8,9,10,30", (None, None)),
    ("N=115  (6,9/ 12,17,21 for 65mm)", "6,9,12,17,21,65", (50, 215.0)),
    ("50/65mm", "6,9,12,17,21,65", (None, None)),
    ("21 for 65mm", "6,9,12,17,21,65", (None, None)),
    ("6/9//12/17/21 for 65mm", "6,9,12,17,21,65", (50, 215.0)),
    ("6,9,12,17,21 for 65mm", "6,9,12,17,21,65", (50, 215.0)),
    ("5,6/8,12,15 for 15mm", "5,6,8,12,15,15", (35, 165.0)),
    ("5,6/8,12,15,15,15 for 15mm", "5,6,8,12,15,15", (50, 240.0)),
    ("5,6 for 15mm", "5,6,8,12,15,15", (None, None)),
    ("15,15,15,15 for 15mm", "15,15,15,15,15,15", (60, 240.0)),
    ("(6,9/ 12,17,21 for 340mm)", "6,9,12,17,21,340", (50, 190.0)),
    ("(6,9/ 10,12,14 for 340mm)", "6,9,10,12,14,340", (36, 190.0)),
    ("N=50+ (12,17,21 for 65 mm)", "6,9,12,17,21,65", (50, 215.0)),
    ("N=50 (5,6/8,12,15,15 for 15mm)", "5,6,8,12,15,15", (50, 240.0)),
    ("5,6/15,12,15 for 15mm", "5,6,15,12,15,15", (42, 165.0)),
    ("N=44 (9,12/ 13,14,11,6 for 20mm)", "9,12,13,14,11,6", (44, 245.0)),
    ("12,17,21 for 65mm; 2nd attempt 3,4", "6,9,12,17,21,65", (50, 215.0)),
    # A count after the main drive's cells that no cell holds: neither
    # reading fits.
    ("6,9/12,17,21,8 for 65mm", "6,9,12,17,21,65", (None, None)),
)  # fmt: skip
"""Forms of a reported result beside six cells under 75 mm in every column,
the last cell of the blows equal to the length the result states."""


def test_the_reported_result_tells_a_last_cell_of_blows_from_a_length(
    workspace: Workspace, tmp_path: Path
) -> None:
    # The cells are as the result tells them where they are the last figures
    # it lists before the length (the count given for the length may repeat
    # the last cell): blows where it lists the last cell, a length where it
    # stops before it, and no main drive where it tells neither.
    lengths = ("75",) * 6
    tests = tuple(
        (
            f"{1.5 * (place + 1):.2f}",
            "",
            "",
            "",
            "",
            reported,
            *cells.split(","),
            *lengths,
        )
        for place, (reported, cells, _stored) in enumerate(
            _LAST_CELL_TOLD_BY_THE_REPORTED_RESULT
        )
    )

    assert _stored_spt_tests(workspace, tmp_path, tests) == [
        (1.5 * (place + 1), None, "in the main drive", *stored)
        for place, (_reported, _cells, stored) in enumerate(
            _LAST_CELL_TOLD_BY_THE_REPORTED_RESULT
        )
    ]


def test_blows_under_totals_written_as_lengths_are_not_taken_for_lengths(
    workspace: Workspace, tmp_path: Path
) -> None:
    # A borehole whose other tests write the lengths where the blows should
    # stand. Its test at 5.00 m has the blows of a dense gravel where they
    # belong, 75 mm in every column of the lengths, and totals written as
    # lengths (150 and 300), which are the sums of those 75s: 75 or 150 in
    # every increment where the blows would stand are lengths, and the
    # columns are not taken for each other's.
    lengths = ("75",) * 6
    tests = (
        ("1.00", "5", "16", "16", "300", "", *lengths, "2", "3", "7", "9", "", ""),
        ("2.00", "5", "16", "16", "300", "", *lengths, "2", "3", "4", "5", "3", "4"),
        ("3.00", "5", "16", "16", "300", "", *lengths, "2", "3", "4", "5", "3", "4"),
        ("5.00", "150", "300", "", "300", "", "60", "70", "70", "75", "75", "74",
         *lengths),
    )  # fmt: skip

    stored = _stored_spt_tests(workspace, tmp_path, tests)

    assert [row[3:] for row in stored if row[0] == 5.0] == [(294, 300.0)]


def test_a_main_drive_whose_reported_result_gives_a_length_short_of_it_stopped_short(
    workspace: Workspace, tmp_path: Path
) -> None:
    # Six increments under 75 mm in every column or none, read as a complete
    # main drive, beside a reported result that gives a length: short of an
    # increment, the last went that far; in the last cell of the blows, that
    # cell is the length of the increment before it; short of a whole test,
    # the main drive went that less the seating. Each stopped short.
    lengths = ("75",) * 6
    tests = (
        ("1.50", "", "", "", "", "9,12//13,14,11,6 for 20mm",
         "9", "12", "13", "14", "11", "6", *lengths),
        ("3.00", "15", "115", "115", "", "12,17,21 for 65mm",
         "6", "9", "12", "17", "21", "65", *lengths),
        ("4.50", "22", "50", "", "", "N=50+ (10 for 50mm)",
         "6", "16", "13", "13", "14", "10", *lengths),
        ("6.00", "25", "100", "100", "", "100 for 380 mm",
         "6", "19", "25", "25", "35", "15", *("",) * 6),
        # A length of a whole increment, and one of 0 mm: no length short.
        ("7.50", "15", "50", "50", "", "N=50+ (14 for 75mm)",
         "6", "9", "11", "11", "14", "14", *lengths),
        ("9.00", "0", "1", "1", "", "N=1 /0 mm",
         "0", "0", "1", "0", "0", "0", *lengths),
        # A length short of an increment that is also the blows of the last
        # increment, which the reported result lists among the main drive's
        # figures: the last increment went that length.
        ("10.50", "", "", "", "", "8,12,15,15 for 15mm",
         "5", "6", "8", "12", "15", "15", *("",) * 6),
        # 10328's form stopped short of 50 blows: the reported result lists the
        # main drive's figures before the last cell and not the last, which is
        # a length.
        ("12.00", "", "", "", "", "N=36 (5,6/ 10,12,14 for 40mm)",
         "5", "6", "10", "12", "14", "40", *("",) * 6),
        ("13.50", "", "", "", "", "(4,5/ 8,9,10 for 30mm)",
         "4", "5", "8", "9", "10", "30", *("",) * 6),
        # A reported result that lists no figure: the last cell may be the last
        # increment's blows or a length, and no main drive is stored.
        ("15.00", "", "", "", "", "for 30mm",
         "4", "5", "8", "9", "10", "30", *("",) * 6),
    )  # fmt: skip

    assert _stored_spt_tests(workspace, tmp_path, tests) == [
        (1.5, None, "in the main drive", 44, 245.0),
        (3.0, None, "in the main drive", 50, 215.0),
        (4.5, None, "in the main drive", 50, 275.0),
        (6.0, None, "in the main drive", 100, 230.0),
        (7.5, 50, None, 50, 300.0),
        (9.0, 1, None, 1, 300.0),
        (10.5, None, "in the main drive", 50, 240.0),
        (12.0, None, "in the main drive", 36, 190.0),
        (13.5, None, "in the main drive", 27, 180.0),
        (15.0, None, "in the main drive", None, None),
    ]


def test_a_main_drive_of_50_blows_whose_reported_result_says_above_50_was_refused(
    workspace: Workspace, tmp_path: Path
) -> None:
    # Six increments under 75 mm in every column, read as a complete main
    # drive of exactly 50 blows, beside a reported result that puts the count
    # above 50 with a ">": stopped at 50 blows, short of 300 mm. Refused, and
    # not where. A "+" or other words, or 51 blows, say nothing of the kind.
    lengths = ("75",) * 6
    tests = (
        ("1.50", "", "", "50", "", "N > 50", "9", "14", "12", "13", "11", "14",
         *lengths),
        ("3.00", "", "", "", "", "N>50", "6", "11", "12", "11", "13", "14", *lengths),
        ("4.50", "15", "50", "50", "", "N=50+ (14 for 75mm)",
         "6", "9", "11", "11", "14", "14", *lengths),
        ("6.00", "11", "50", "50", "", "N=50 (15 for 75mm)",
         "5", "6", "8", "12", "15", "15", *lengths),
        ("7.50", "10", "51", "50", "", "N > 50", "4", "6", "11", "13", "13", "14",
         *lengths),
    )  # fmt: skip

    assert _stored_spt_tests(workspace, tmp_path, tests) == [
        (1.5, None, "reported", None, None),
        (3.0, None, "reported", None, None),
        (4.5, 50, None, 50, 300.0),
        (6.0, 50, None, 50, 300.0),
        (7.5, 51, None, 51, 300.0),
    ]


def test_a_main_drive_of_fewer_than_50_blows_whose_words_say_50_or_more_gives_no_count(
    workspace: Workspace, tmp_path: Path
) -> None:
    # Six increments under 75 mm in every column, read as a complete main
    # drive of fewer than 50 blows, beside a reported result that says 50 or
    # more or names bouncing: the file does not let the count be known. No N
    # value and no refusal. Words that tell nothing of the kind, or deny the
    # bouncing, leave the count.
    lengths = ("75",) * 6
    tests = (
        ("1.50", "", "", "40", "", "4,4,9,9,11,11 for 75mm N>50",
         "4", "4", "9", "9", "11", "11", *lengths),
        ("3.00", "4", "46", "46", "", "bouncing N=50+", "1", "3", "7", "8", "12", "19",
         *lengths),
        ("4.50", "", "", "", "", "N>50", "1", "0", "1", "0", "0", "1", *lengths),
        ("6.00", "9", "13", "27", "", "4,7,6,7/0 mm N=27",
         "4", "5", "7", "7", "6", "7", *lengths),
        ("7.50", "5", "22", "22", "", "not bouncing", "2", "3", "4", "5", "6", "7",
         *lengths),
    )  # fmt: skip

    assert _stored_spt_tests(workspace, tmp_path, tests) == [
        (1.5, None, None, None, None),
        (3.0, None, None, None, None),
        (4.5, None, None, None, None),
        (6.0, 27, None, 27, 300.0),
        (7.5, 22, None, 22, 300.0),
    ]


def test_the_tests_are_numbered_without_a_gap_where_a_file_writes_a_test_twice(
    workspace: Workspace, tmp_path: Path
) -> None:
    # The tests at 1.5 m and 4.5 m are each written as a whole row and its
    # remnant (the depth 1.5 against 1.50, the N value and the reported
    # result cut short): each is one test, and the three are numbered 1 to 3.
    whole = ("450", "2/1//2/3/3/4, N = 12", "2", "1", "2", "3", "3", "4", *("75",) * 6)
    remnant = ("0", "2/1//2/3/3/4,", *("",) * 12)
    tests = _stored_spt_tests(
        workspace,
        tmp_path,
        (
            ("1.50", "", "12", "12", *whole),
            ("1.5", "", "", "12", *remnant),
            ("3.00", "", "12", "12", *whole),
            ("4.5", "", "", "12", *remnant),
            ("4.50", "", "12", "12", *whole),
        ),
    )
    with closing(
        sqlite3.connect(f"file:{workspace.database}?mode=ro", uri=True)
    ) as connection:
        numbers = connection.execute(
            "select test_number, depth_m from spt_test order by test_number"
        ).fetchall()

    assert numbers == [(1, 1.5), (2, 3.0), (3, 4.5)]
    assert tests == [(depth, 12, None, 12, 300.0) for depth in (1.5, 3.0, 4.5)]


def test_a_test_written_twice_with_two_energy_ratios_is_stored_twice(
    workspace: Workspace, tmp_path: Path
) -> None:
    # At 6 m a whole row with an energy ratio of 60 and its remnant with 82,
    # and at 9 m a test with 60. The two rows at 6 m state the ratio
    # differently: each is stored with its own, and the borehole's tests
    # give two figures, so the borehole holds none, as it did when every
    # row of a file was stored.
    whole = ("450", "2/1//2/3/3/4, N = 12", "2", "1", "2", "3", "3", "4", *("75",) * 6)
    remnant = ("0", "2/1//2/3/3/4,", *("",) * 12)
    tests = _stored_spt_tests(
        workspace,
        tmp_path,
        (
            ("6.00", "", "12", "12", *whole, "60"),
            ("6", "", "", "12", *remnant, "82"),
            ("9.00", "", "12", "12", *whole, "60"),
        ),
        columns=(*_SPT_COLUMNS, "ISPT_ERAT"),
    )
    with closing(
        sqlite3.connect(f"file:{workspace.database}?mode=ro", uri=True)
    ) as connection:
        ratios = connection.execute(
            "select hammer_efficiency_percent from spt_test order by test_number"
        ).fetchall()
        of_the_borehole = connection.execute(
            "select hammer_efficiency_percent from borehole"
        ).fetchall()

    assert of_the_borehole == [(None,)]
    assert ratios == [(60.0,), (82.0,), (60.0,)]
    assert tests == [
        (6.0, 12, None, 12, 300.0),
        (6.0, 12, None, None, None),
        (9.0, 12, None, 12, 300.0),
    ]


def test_a_test_without_a_depth_is_left_out_and_counted(workspace: Workspace) -> None:
    _write(
        _report(_ags_tests(Depth=["1.5", ""], ISPT_MAIN=["12", "9"])),
        "AGS",
        workspace.results,
    )

    connection, loaded = workspace.load()

    assert connection.execute("select depth_m, n_value from spt_test").fetchall() == [
        (1.5, 12)
    ]
    assert loaded.tests_without_a_depth == 1


@pytest.mark.parametrize(
    ("tops", "bottoms"),
    [
        # Two rising runs, the later starting part way down (depths sorted as
        # text by the file's writer).
        (["0.35", "0.72", "10.0", "11.52", "2.3", "3.73", "8.75"],
         ["0.72", "2.3", "11.52", "12.0", "3.73", "8.75", "10.0"]),
        # A restart at the top: two logs written into one file.
        (["0.0", "1.5", "3.0", "0.0", "2.0"], ["1.5", "3.0", "4.0", "2.0", "4.0"]),
        # Written from the bottom up.
        (["4.0", "2.5", "1.0", "0.0"], ["5.0", "4.0", "2.5", "1.0"]),
        # Two layers of one top and bottom with other words, and a layer of
        # one top with no bottom, which comes after one with a bottom.
        (["2.0", "0.0", "2.0", "2.0", "1.0"], ["", "1.0", "3.0", "3.0", "2.0"]),
        # Two layers of one top with different bottoms, the deeper first.
        (["0.0", "1.0", "1.0", "3.0"], ["1.0", "3.0", "2.0", "4.0"]),
    ],
    ids=["two rising runs", "restart at the top", "bottom up", "one top",
         "one top, the deeper first"],
)  # fmt: skip
def test_the_layers_of_a_borehole_are_numbered_from_1_downward_by_depth(
    workspace: Workspace, tops: list[str], bottoms: list[str]
) -> None:
    # Each layer has its own soil type, so that its types show which layer
    # each number is; each layer its own term, and the third layer two.
    soil_types = ["SAND", "SILT", "CLAY", "GRAVEL", "PEAT", "ASH", "TOPSOIL"]
    terms = ["loose", "soft", "firm", "stiff", "dense", "hard", "open"]
    soil = pd.DataFrame(
        {
            "top_depth": tops,
            "bottom_depth": bottoms,
            "soil_types": [[name] for name in soil_types[: len(tops)]],
        }
    )
    density_rows = [
        (float(top), float(bottom) if bottom else None, term)
        for top, bottom, term in zip(tops, bottoms, terms, strict=False)
    ]
    density_rows.insert(3, (*density_rows[2][:2], "very stiff"))
    density = pd.DataFrame(
        density_rows,
        columns=pd.Index(["top_depth_m", "bottom_depth_m", "density_description"]),
    )
    _write(
        _report(_ags_tests(Depth=[]), soil=soil, density=density),
        "AGS",
        workspace.results,
    )

    connection, _ = workspace.load()

    def by_depth(rows: list[tuple]) -> list[tuple]:
        """The rows in order of top, then bottom (none last), then as given."""
        return sorted(
            rows, key=lambda row: (row[0], row[1] is None, row[1] or 0.0)
        )  # Python's sort keeps the order of rows that are equal.

    layers = [
        (float(top), float(bottom) if bottom else None, name.lower())
        for top, bottom, name in zip(tops, bottoms, soil_types, strict=False)
    ]
    assert connection.execute(
        "select l.layer_number, l.top_depth_m, l.bottom_depth_m, t.soil_type"
        " from soil_layer l join soil_layer_type t using (borehole_id, layer_number)"
        " order by 1"
    ).fetchall() == [
        (number, *layer) for number, layer in enumerate(by_depth(layers), start=1)
    ]
    assert connection.execute(
        "select layer_number, top_depth_m, bottom_depth_m, density_term"
        " from density_layer order by 1"
    ).fetchall() == [
        (number, *row) for number, row in enumerate(by_depth(density_rows), start=1)
    ]


def test_a_layer_with_two_soil_types_has_two_rows_of_types(
    workspace: Workspace,
) -> None:
    soil = pd.DataFrame(
        {
            "top_depth": ["0.0", "1.2", "2.0"],
            "bottom_depth": ["1.2", "2.0", ""],
            "soil_types": [["SAND"], ["SILT", "CLAY", "SILT"], ["GRAVEL"]],
        }
    )
    density = pd.DataFrame(
        {
            "top_depth_m": [0.0],
            "bottom_depth_m": [1.2],
            "density_description": ["loose"],
        }
    )
    _write(
        _report(_ags_tests(Depth=[]), soil=soil, density=density),
        "AGS",
        workspace.results,
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select layer_number, top_depth_m, bottom_depth_m from soil_layer order by 1"
    ).fetchall() == [(1, 0.0, 1.2), (2, 1.2, 2.0), (3, 2.0, None)]
    # The types are the words of the vocabulary: lower case.
    assert connection.execute(
        "select layer_number, soil_type from soil_layer_type order by 1, 2"
    ).fetchall() == [(1, "sand"), (2, "clay"), (2, "silt"), (3, "gravel")]
    assert connection.execute(
        "select layer_number, top_depth_m, bottom_depth_m, density_term from density_layer"
    ).fetchall() == [(1, 0.0, 1.2, "loose")]
    # The reading has layers and no tests.
    assert connection.execute(
        "select spt_source_file, soil_source_file from borehole"
    ).fetchall() == [(None, "Borehole_7_AGS01.ags")]


def test_the_holes_efficiency_is_empty_where_its_tests_give_two(
    workspace: Workspace,
) -> None:
    _write(
        _report(
            _ags_tests(
                Depth=["1.5", "3.0"],
                ISPT_MAIN=["12", "14"],
                energy_ratio_percent=[72.0, 81.0],
            ),
            efficiency=72.0,
        ),
        "AGS",
        workspace.results,
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select hammer_efficiency_percent from borehole"
    ).fetchall() == [(None,)]
    assert connection.execute(
        "select hammer_efficiency_percent from spt_test order by test_number"
    ).fetchall() == [(72.0,), (81.0,)]


def test_two_builds_give_a_reading_the_same_id(workspace: Workspace) -> None:
    tests = pd.DataFrame({"Depth": [1.5], "N": [12.0]})
    _write(_report(tests, name="Borehole_7_Rep01.pdf"), "PDF", workspace.results)
    _, first = workspace.load("b1")
    # The source renames the PDF, and an AGS file arrives.
    _write(_report(tests, name="BH_7_396417.pdf"), "PDF", workspace.results)
    _write(
        _report(_ags_tests(Depth=["1.5"], ISPT_MAIN=["12"])), "AGS", workspace.results
    )
    _, second = workspace.load("b2")

    assert second.ids[(RECORD, "PDF")] == first.ids[(RECORD, "PDF")] == 30_000_001
    assert second.ids[(RECORD, "AGS")] == 30_000_002


def test_a_result_of_a_record_that_is_not_known_stops_the_load(
    workspace: Workspace,
) -> None:
    report = _report(pd.DataFrame({"Depth": [1.5], "N": [12.0]}))
    report.nzgd_id = 8
    _write(report, "PDF", workspace.results)

    with pytest.raises(InputError, match="8"):
        workspace.load()
