"""Soundings go from the results of the CPT stage into the new shape."""

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.cpt import grids
from geotech_extract.db import schema, shape, soundings
from geotech_extract.db.records import RecordRef
from geotech_extract.db.registry import Registry
from geotech_extract.inputs import InputError

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "c sha256:0", "{}"
)
RECORD = 7
RECORDS = {RECORD: RecordRef(10_000_001, ("nzgd", "7", "2019-03-01T00:00:00Z"))}
SHEET_COLUMNS = [
    "nzgd_id", "file_name", "sheet_name", "outcome",
    "depth_header", "depth_unit_stated", "depth_factor",
    "qc_header", "qc_unit_stated", "qc_factor",
    "fs_header", "fs_unit_stated", "fs_factor",
    "u_header", "u_unit_stated", "u_factor",
    "stated_conversions", "judged_conversions", "notes",
]  # fmt: skip
VALUE_COLUMNS = [
    "nzgd_id", "file_name", "sheet_name", "termination_reason",
    "ground_water_level", "gwl_method", "tip_net_area_ratio", "predrill_depth",
    "assumed_ground_water_level", "assumed_gwl_method", "collapse_depth",
    "termination_reason_as_written",
]  # fmt: skip


def _trace(
    file: str,
    sheet: str,
    depths: list[float],
    note: str = "",
    u: list[float | None] | None = None,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Depth": depths,
            "qc": [1.0 + depth for depth in depths],
            "fs": [0.01 * (1 + depth) for depth in depths],
            "u": [0.1 * depth for depth in depths] if u is None else u,
            "file_name": file,
            "sheet_name": sheet,
            "explicit_unit_conversions": "",
            "inferred_unit_conversions": "",
            "source_note": note,
            "investigation_number": 0,
        }
    )


class Workspace:
    """The result files of the CPT stage, in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.traces = folder / "any name" / "traces"
        self.traces.mkdir(parents=True)
        self.sheets = folder / "sheets report.csv"
        self.values = folder / "values of sheets.csv"
        self.database = folder / "new.db"
        self.registry = folder / "ids.db"
        self.write_sheets([])
        self.write_values([])

    def write_traces(self, record: int, *traces: pd.DataFrame) -> None:
        pd.concat(traces, ignore_index=True).to_parquet(
            self.traces / f"{record}.parquet"
        )

    def write_sheets(self, rows: list[dict]) -> None:
        pd.DataFrame(rows, columns=pd.Index(SHEET_COLUMNS)).to_csv(
            self.sheets, index=False
        )

    def write_values(self, rows: list[dict]) -> None:
        pd.DataFrame(rows, columns=pd.Index(VALUE_COLUMNS)).to_csv(
            self.values, index=False
        )

    def load(self, build_id: str = "b1") -> tuple[sqlite3.Connection, dict]:
        self.database.unlink(missing_ok=True)
        schema.create(self.database, shape.AS_EXTRACTED, BUILD)
        connection = sqlite3.connect(self.database)
        connection.execute("pragma foreign_keys = on")
        for record_id, (source, number, _) in RECORDS.values():
            connection.execute(
                "insert into record (record_id, source, source_record_id,"
                " source_type, source_status) values (?, ?, ?, 'CPT', 'listed')",
                (record_id, source, number),
            )
        registry = Registry(self.registry)
        ids = soundings.load(
            connection,
            self.traces,
            self.sheets,
            self.values,
            RECORDS,
            registry,
            build_id,
        )
        registry.commit()
        connection.commit()
        return connection, ids


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def test_each_sheet_with_a_trace_is_one_sounding_with_its_readings(
    workspace: Workspace,
) -> None:
    workspace.write_traces(
        RECORD,
        _trace("a.xlsx", "CPT01", [0.02, 0.04, 0.06]),
        _trace("a.xlsx", "CPT02", [0.5, 1.0]),
    )

    connection, ids = workspace.load()

    assert ids == {
        (RECORD, "a.xlsx", "CPT01"): 20_000_001,
        (RECORD, "a.xlsx", "CPT02"): 20_000_002,
    }
    assert connection.execute(
        "select cpt_id, record_id, source_file, source_sheet, source_location,"
        " trace_origin, min_depth_m, max_depth_m, reading_count from cpt order by cpt_id"
    ).fetchall() == [
        (
            20_000_001,
            10_000_001,
            "a.xlsx",
            "CPT01",
            None,
            "file of the investigation",
            0.02,
            0.06,
            3,
        ),
        (
            20_000_002,
            10_000_001,
            "a.xlsx",
            "CPT02",
            None,
            "file of the investigation",
            0.5,
            1.0,
            2,
        ),
    ]
    assert connection.execute(
        "select reading_number, depth_m, qc_mpa, fs_mpa, u2_mpa from cpt_reading"
        " where cpt_id = 20000001 order by reading_number"
    ).fetchall() == [
        (1, 0.02, 1.02, pytest.approx(0.0102), pytest.approx(0.002)),
        (2, 0.04, 1.04, pytest.approx(0.0104), pytest.approx(0.004)),
        (3, 0.06, 1.06, pytest.approx(0.0106), pytest.approx(0.006)),
    ]
    assert schema.type_faults(connection) == []


def test_a_sheet_with_values_and_no_trace_is_no_sounding(workspace: Workspace) -> None:
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    workspace.write_values(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "Setup",
                "predrill_depth": 1.2,
            }
        ]
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select source_sheet, predrill_depth_m from cpt"
    ).fetchall() == [("Data", None)]


def test_a_sounding_has_the_values_of_its_own_sheet(workspace: Workspace) -> None:
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    workspace.write_values(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "Data",
                "termination_reason": "tip resistance",
                "ground_water_level": 1.7,
                "gwl_method": "measured",
                "tip_net_area_ratio": 0.58,
                "predrill_depth": 0.0,
                "assumed_ground_water_level": 2.0,
                "assumed_gwl_method": "assumed",
                "collapse_depth": 3.5,
                "termination_reason_as_written": "Tip refusal",
            }
        ]
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select measured_gwl_m, measured_gwl_kind, assumed_gwl_m, assumed_gwl_kind,"
        " collapse_depth_m, predrill_depth_m, cone_area_ratio, termination_class,"
        " termination_as_written from cpt"
    ).fetchall() == [
        (
            1.7,
            "measured",
            2.0,
            "assumed",
            3.5,
            0.0,
            0.58,
            "tip resistance",
            "Tip refusal",
        )
    ]


def test_a_values_file_of_an_earlier_version_is_refused(workspace: Workspace) -> None:
    """The file had no column for the assumed level before it was read by label."""
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    earlier = [
        "nzgd_id",
        "file_name",
        "sheet_name",
        "termination_reason",
        "ground_water_level",
        "gwl_method",
        "tip_net_area_ratio",
        "predrill_depth",
    ]
    pd.DataFrame(
        [[RECORD, "a.xlsx", "Data", "tip resistance", 1.7, "measured", 0.58, 0.0]],
        columns=pd.Index(earlier),
    ).to_csv(workspace.values, index=False)

    with pytest.raises(ValueError) as raised:
        workspace.load()

    assert str(raised.value) == (
        "values of sheets.csv lacks the columns assumed_ground_water_level, "
        "assumed_gwl_method, collapse_depth, termination_reason_as_written: it was "
        "written by an earlier version of gex. Run `gex extract --only cpt` "
        "again."
    )


@pytest.mark.parametrize("which", ["sheets", "values"])
@pytest.mark.parametrize("column", ["nzgd_id", "file_name", "sheet_name"])
def test_a_file_of_sheets_that_lacks_a_column_of_its_key_is_refused(
    workspace: Workspace, which: str, column: str
) -> None:
    """The record, file and sheet of each row are read too. Before, a file
    without one of them stopped the build with a bare KeyError."""
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    row = {"nzgd_id": RECORD, "file_name": "a.xlsx", "sheet_name": "Data"}
    workspace.write_sheets([{**row, "outcome": "trace"}])
    workspace.write_values([{**row, "predrill_depth": 1.0}])
    path = getattr(workspace, which)
    pd.read_csv(path).drop(columns=[column]).to_csv(path, index=False)

    with pytest.raises(InputError) as raised:
        workspace.load()

    assert str(raised.value) == (
        f"{path.name} lacks the columns {column}: it was written by an earlier "
        "version of gex. Run `gex extract --only cpt` again."
    )


@pytest.mark.parametrize(
    "column", ["Depth", "qc", "fs", "u", "file_name", "sheet_name", "source_note"]
)
def test_a_file_of_traces_that_lacks_a_column_is_refused(
    workspace: Workspace, column: str
) -> None:
    """The stage writes each of these columns in every file of traces (an
    absent pore pressure as an empty column). Before, a file without one
    stopped the build with a bare KeyError."""
    workspace.write_traces(
        RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]).drop(columns=[column])
    )

    with pytest.raises(InputError) as raised:
        workspace.load()

    assert str(raised.value) == (
        f"traces/{RECORD}.parquet lacks the columns {column}: it was written by an "
        "earlier version of gex. Run `gex extract --only cpt` again."
    )


def test_a_sheet_named_with_a_hyphen_meets_its_values_and_its_report(
    workspace: Workspace,
) -> None:
    # The trace is stored under "CPT_01"; the values and the report of the
    # sheets keep the name the workbook has.
    workspace.write_traces(RECORD, _trace("a.xlsx", "CPT_01", [0.1, 0.2]))
    workspace.write_values(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "CPT-01",
                "ground_water_level": 1.7,
                "gwl_method": "stated",
            }
        ]
    )
    workspace.write_sheets(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "CPT-01",
                "outcome": "trace",
                "qc_header": "qc (MPa)",
            }
        ]
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select measured_gwl_m, measured_gwl_kind from cpt"
    ).fetchall() == [(1.7, "stated")]
    assert connection.execute(
        "select qc_header_as_written from cpt_trace_source"
    ).fetchall() == [("qc (MPa)",)]


def test_an_assumed_level_is_never_the_measured_one(workspace: Workspace) -> None:
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    workspace.write_values(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "Data",
                "assumed_ground_water_level": 1.0,
                "assumed_gwl_method": "estimated",
            }
        ]
    )

    connection, _ = workspace.load()

    assert connection.execute(
        "select measured_gwl_m, measured_gwl_kind, assumed_gwl_m, assumed_gwl_kind from cpt"
    ).fetchall() == [(None, None, 1.0, "estimated")]


@pytest.mark.parametrize(
    ("note", "origin"),
    [
        ("", "file of the investigation"),
        (grids.FROM_AGS, "AGS file"),
        (f"from {grids.FROM_AGS}", "AGS file"),
        (grids.DIGITISED, "AGS file digitised by the source"),
        (f"from {grids.DIGITISED}", "AGS file digitised by the source"),
    ],
)
def test_the_origin_of_a_trace(workspace: Workspace, note: str, origin: str) -> None:
    workspace.write_traces(RECORD, _trace("a.ags", "", [0.1, 0.2], note=note))

    connection, _ = workspace.load()

    assert connection.execute(
        "select source_sheet, trace_origin from cpt"
    ).fetchall() == [(None, origin)]


def test_a_note_that_is_not_known_stops_the_load(workspace: Workspace) -> None:
    workspace.write_traces(
        RECORD, _trace("a.csv", "", [0.1, 0.2], note="from a friend")
    )

    with pytest.raises(ValueError, match="from a friend"):
        workspace.load()


def test_how_the_trace_was_read_is_kept(workspace: Workspace) -> None:
    workspace.write_traces(RECORD, _trace("a.xlsx", "Data", [0.1, 0.2]))
    workspace.write_sheets(
        [
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "Data",
                "outcome": "trace",
                "depth_header": "Depth (m)",
                "depth_unit_stated": "m",
                "depth_factor": 1.0,
                "qc_header": "qc (kPa)",
                "qc_unit_stated": "kpa",
                "qc_factor": 0.001,
                "fs_header": "fs",
                "fs_factor": 0.001,
                "u_header": "u2 (kPa)",
                "u_unit_stated": "kpa",
                "u_factor": 0.001,
                "stated_conversions": "qc was converted from kPa to MPa",
                "judged_conversions": "fs was converted from kPa to MPa",
                "notes": "unit in doubt: u",
            },
            # A sheet of the file that gave no trace has no row.
            {
                "nzgd_id": RECORD,
                "file_name": "a.xlsx",
                "sheet_name": "Notes",
                "outcome": "no trace",
            },
        ]
    )

    connection, _ = workspace.load()

    assert connection.execute("select * from cpt_trace_source").fetchall() == [
        (
            20_000_001,
            "Depth (m)", "m", 1.0,
            "qc (kPa)", "kpa", 0.001,
            "fs", None, 0.001,
            "u2 (kPa)", "kpa", 0.001,
            "qc was converted from kPa to MPa",
            "fs was converted from kPa to MPa",
            "unit in doubt: u",
        )
    ]  # fmt: skip


def test_a_pore_pressure_that_is_absent_is_empty_in_every_reading(
    workspace: Workspace,
) -> None:
    workspace.write_traces(RECORD, _trace("a.csv", "", [0.1, 0.2], u=[None, None]))

    connection, _ = workspace.load()

    assert connection.execute("select u2_mpa from cpt_reading").fetchall() == [
        (None,),
        (None,),
    ]


def test_two_builds_give_a_sounding_the_same_id(workspace: Workspace) -> None:
    workspace.write_traces(RECORD, _trace("b.xlsx", "Data", [0.1, 0.2]))
    _, first = workspace.load("b1")
    # A second file of the record sorts before the first.
    workspace.write_traces(
        RECORD,
        _trace("a.xlsx", "Data", [0.3, 0.4]),
        _trace("b.xlsx", "Data", [0.1, 0.2]),
    )
    _, second = workspace.load("b2")

    assert second[(RECORD, "b.xlsx", "Data")] == first[(RECORD, "b.xlsx", "Data")]
    assert second[(RECORD, "a.xlsx", "Data")] == 20_000_002


def test_a_trace_of_a_record_that_is_not_known_stops_the_load(
    workspace: Workspace,
) -> None:
    workspace.write_traces(8, _trace("a.csv", "", [0.1, 0.2]))

    with pytest.raises(InputError, match="8"):
        workspace.load()


def test_the_fingerprint_of_a_trace_is_of_its_readings_alone() -> None:
    one = _trace("a.csv", "", [0.1, 0.2])
    same = _trace("renamed.csv", "Sheet", [0.1, 0.2])
    other = _trace("a.csv", "", [0.1, 0.25])

    assert soundings.fingerprint(one) == soundings.fingerprint(same)
    assert soundings.fingerprint(one) != soundings.fingerprint(other)


@pytest.mark.parametrize("column", ["Depth", "qc", "fs", "u"])
def test_the_fingerprint_of_a_trace_is_of_every_column_of_its_readings(
    column: str,
) -> None:
    """Two soundings on one grid of depths are not one sounding."""
    one = _trace("a.csv", "", [0.1, 0.2])
    other = one.copy()
    other.loc[1, column] = other.loc[1, column] + 0.001

    assert soundings.fingerprint(one) != soundings.fingerprint(other)


@pytest.mark.parametrize("sheets", [("01", "02"), ("NA", "None"), ("1.0", "1e3")])
def test_a_sheet_whose_name_reads_as_a_number_or_as_nothing_meets_its_values(
    workspace: Workspace, sheets: tuple[str, str]
) -> None:
    """The names of sheets are text, whatever pandas would make of them."""
    workspace.write_traces(
        RECORD,
        *(_trace("a.xlsx", sheet, [0.1, 0.2 + at]) for at, sheet in enumerate(sheets)),
    )
    workspace.write_values(
        [
            {"nzgd_id": RECORD, "file_name": "a.xlsx", "sheet_name": sheet, "predrill_depth": 1.0 + at}
            for at, sheet in enumerate(sheets)
        ]
    )  # fmt: skip
    workspace.write_sheets(
        [
            {"nzgd_id": RECORD, "file_name": "a.xlsx", "sheet_name": sheet, "outcome": "trace", "qc_header": f"qc {sheet}"}
            for sheet in sheets
        ]
    )  # fmt: skip

    connection, _ = workspace.load()

    assert connection.execute(
        "select c.source_sheet, c.predrill_depth_m, s.qc_header_as_written from cpt c"
        " join cpt_trace_source s using (cpt_id) order by c.cpt_id"
    ).fetchall() == [
        (sheets[0], 1.0, f"qc {sheets[0]}"),
        (sheets[1], 2.0, f"qc {sheets[1]}"),
    ]


def test_two_sheets_that_come_to_one_name_stop_the_load(workspace: Workspace) -> None:
    """A row of values must not be given to the sounding of another sheet."""
    workspace.write_traces(RECORD, _trace("a.xlsx", "CPT_01", [0.1, 0.2]))
    workspace.write_values(
        [
            {"nzgd_id": RECORD, "file_name": "a.xlsx", "sheet_name": "CPT-01", "predrill_depth": 1.0},
            {"nzgd_id": RECORD, "file_name": "a.xlsx", "sheet_name": "CPT_01", "predrill_depth": 2.0},
        ]
    )  # fmt: skip

    with pytest.raises(ValueError, match="CPT_01"):
        workspace.load()


def test_a_record_number_that_is_not_whole_stops_the_load(tmp_path: Path) -> None:
    """A row of a sheet is not given to record 7 for a number written 7.5."""
    path = tmp_path / "cpt_sheets.csv"
    path.write_text("nzgd_id,file_name,sheet_name\n7.5,a.xlsx,CPT-01\n")

    with pytest.raises(ValueError, match="not a whole number: '7.5'"):
        soundings._by_sheet(path, [], "cpt")
