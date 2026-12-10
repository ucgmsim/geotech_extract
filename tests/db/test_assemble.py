"""The whole as-extracted database is built from the results of the stages."""

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.borehole import results
from geotech_extract.db import assemble, boreholes, schema, shape
from geotech_extract.db.registry import Reading, Registry, RegistryError
from geotech_extract.dilatometer import run as dilatometer_stage
from geotech_extract.inputs import InputError
from geotech_extract.velocity import run as velocity_stage
from tests.db.test_soundings import SHEET_COLUMNS, VALUE_COLUMNS

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "index.csv sha256:0", "{}"
)
CPT, BOREHOLE, VALUES_ONLY, SEISMIC, NOTHING = 7, 8, 9, 10, 11
# Two records of flat dilatometer tests, which have data only in the tests
# that give them some: one with a workbook, one with an AGS file.
DILATOMETER, DILATOMETER_AGS = 12, 13


def _trace(file: str, sheet: str, depths: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Depth": depths,
            "qc": [1.0 + depth for depth in depths],
            "fs": [0.01] * len(depths),
            "u": [0.0] * len(depths),
            "file_name": file,
            "sheet_name": sheet,
            "explicit_unit_conversions": "",
            "inferred_unit_conversions": "",
            "source_note": "",
            "investigation_number": 0,
        }
    )


def _report(
    record: int, kind: str, name: str, tests: list[results.SptTest]
) -> results.Report:
    return results.Report(
        record=record,
        kind=kind,
        source_file=name,
        hammer_efficiency_percent=72.0,
        measured_gwl_m=2.3,
        borehole_diameter_mm=None,
        casing_diameter_mm=None,
        tests=tuple(tests),
        soil_layers=(results.SoilLayer(0.0, 1.5, ("SAND",)),),
    )


class Workspace:
    """The result files of every stage for five records, in a temporary folder.

    Record 7 is a CPT with a workbook of two sheets, 8 a borehole read from
    an AGS file and a PDF, 9 a CPT whose only file gave values and no trace,
    10 a record with a velocity profile, 11 a record without data. Records
    12 and 13 are of dilatometer tests; the stage found none until
    :meth:`add_dilatometer_tests` says it did.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        results_dir = folder / "results"
        self.inputs = assemble.Inputs(
            record_index=results_dir / "index.csv",
            trace_dir=results_dir / "traces",
            cpt_sheets=results_dir / "sheets.csv",
            sheet_values=results_dir / "sheet values.csv",
            findings=results_dir / "findings.csv",
            borehole_results=results_dir / "boreholes",
            groundwater_readings=results_dir / "water.csv",
            velocity_columns=results_dir / "velocity columns.csv",
            velocity_readings=results_dir / "velocity readings.csv",
            dilatometer_tests=results_dir / "dilatometer tests.csv",
            dilatometer_readings=results_dir / "dilatometer readings.csv",
            dilatometer_findings=results_dir / "dilatometer findings.csv",
        )
        self.database = folder / "databases" / "as_extracted.db"
        self.registry = folder / "state" / "ids.db"
        self.inputs.trace_dir.mkdir(parents=True)
        pd.DataFrame(
            {
                "nzgd_id": [
                    CPT,
                    BOREHOLE,
                    VALUES_ONLY,
                    SEISMIC,
                    NOTHING,
                    DILATOMETER,
                    DILATOMETER_AGS,
                ],
                "State": "Published",
                "InvestigationId": [
                    "CPT-01",
                    "BH-01",
                    "CPT-02",
                    "SCPT-01",
                    "CPT-03",
                    "SDMT-01",
                    "SDMT-02",
                ],
                "Type": ["SCP", "RC", "SCP", "SCP", "SCP", "DMT", "DMT"],
                "Latitude": -43.5,
                "Longitude": 172.6,
                "Remarks": "see Bob at /home/bob",
                "EndDate": "2017-04-28T00:00:00+12:00",
                "CreatedOn": "2019-03-01T10:00:00.0000000Z",
                "LastModifiedOn": "2019-03-01T10:00:00.0000000Z",
                "position_origin": "listed latitude and longitude",
            }
        ).to_csv(self.inputs.record_index, index=False)
        pd.concat(
            [
                _trace("a.xlsx", "CPT_01", [0.1, 0.2, 0.3]),
                _trace("a.xlsx", "CPT_02", [0.5, 1.0]),
            ]
        ).to_parquet(self.inputs.trace_dir / f"{CPT}.parquet")
        # Every column that the stages write, as their files always have them.
        pd.DataFrame(
            {"nzgd_id": [CPT], "file_name": ["a.xlsx"], "sheet_name": ["CPT-01"], "outcome": ["trace"], "qc_header": ["qc (MPa)"]},
            columns=pd.Index(SHEET_COLUMNS),
        ).to_csv(self.inputs.cpt_sheets, index=False)  # fmt: skip
        pd.DataFrame(
            {"nzgd_id": [CPT], "file_name": ["a.xlsx"], "sheet_name": ["CPT-01"], "ground_water_level": [1.7], "gwl_method": ["measured"]},
            columns=pd.Index(VALUE_COLUMNS),
        ).to_csv(self.inputs.sheet_values, index=False)  # fmt: skip
        pd.DataFrame(
            [
                (CPT, "a.xlsx", "CPT-01", "groundwater_level", 1.7, "measured", "Dipped GWL (m):", "1.7", 15, 0, ""),
                (VALUES_ONLY, "b.xls", "Setup", "predrill_depth", 1.2, "stated", "Predrill:", "1.2", 3, 1, ""),
            ],
            columns=pd.Index(
                ["nzgd_id", "file_name", "sheet_name", "quantity", "value", "kind", "label", "written", "row", "column", "note"]
            ),
        ).to_csv(self.inputs.findings, index=False)  # fmt: skip
        tests = [results.SptTest(1.5, "12"), results.SptTest(3.0, "50")]
        results.write(
            _report(BOREHOLE, "PDF", "Borehole_8.pdf", tests),
            self.inputs.borehole_results,
        )
        ags = [results.SptTest(1.5, "12", nval="12")]
        results.write(
            _report(BOREHOLE, "AGS", "Borehole_8.ags", ags),
            self.inputs.borehole_results,
        )
        pd.DataFrame(
            {"nzgd_id": [BOREHOLE], "AGS_file_name": ["Borehole_8.ags"], "source": ["WSTG_DPTH"], "raw_value": ["2.30"], "depth_m": [2.3], "usable": [True], "rejection_reason": [""], "adopted": [True], "adoption_basis": ["only usable reading"]}
        ).to_csv(self.inputs.groundwater_readings, index=False)  # fmt: skip
        pd.DataFrame(
            [(SEISMIC, "s.xlsx", "SCPT-01", 4, 1, "Vs (m/s)", "S", "point", 1, "accepted", "matched", "file of the investigation", "", "", "")],
            columns=pd.Index(
                ["nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "header", "wave_type", "depth_kind", "readings", "decision", "sounding_match", "source_kind", "location", "test", "source_note"]
            ),
        ).to_csv(self.inputs.velocity_columns, index=False)  # fmt: skip
        pd.DataFrame(
            [(SEISMIC, "s.xlsx", "SCPT-01", 4, 1, "", "", "S", "", "", "1.5", "180", "", "")],
            columns=pd.Index(
                ["nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "location", "test", "wave_type", "top_depth_m", "bottom_depth_m", "depth_m", "velocity_m_per_s", "lower_bound_m_per_s", "upper_bound_m_per_s"]
            ),
        ).to_csv(self.inputs.velocity_readings, index=False)  # fmt: skip
        # The dilatometer stage ran and found no test: its files have only
        # their headers, as the stage writes them.
        for path, columns in (
            (self.inputs.dilatometer_tests, dilatometer_stage.TESTS_COLUMNS),
            (self.inputs.dilatometer_readings, dilatometer_stage.READINGS_COLUMNS),
            (self.inputs.dilatometer_findings, dilatometer_stage.FINDINGS_COLUMNS),
        ):
            pd.DataFrame(columns=pd.Index(columns)).to_csv(path, index=False)

    def add_dilatometer_tests(self) -> None:
        """Say that the stage found a test in a workbook and one in an AGS file.

        The workbook's test has a predrill depth and an assumed level; its
        workbook also gives a level that it says is of no test. The test
        of the AGS file has a level of no stated origin, and the velocity
        stage found its shear wave velocities in the same file.
        """
        workbook = {"nzgd_id": DILATOMETER, "file_name": "d.xlsx", "sheet_name": "DMT Data", "test_name": "SDMT-01", "push": "1"}  # fmt: skip
        ags = {"nzgd_id": DILATOMETER_AGS, "file_name": "d.ags", "sheet_name": "DMTT", "test_name": "SDMT-02", "push": "1"}  # fmt: skip
        pd.DataFrame(
            [
                workbook | {"layout": "newer template", "source_kind": "file of the investigation", "sounding_match": "matched", "membrane_calibration_a_kpa": 15.0, "membrane_calibration_b_kpa": 40.0, "readings": 2},
                ags | {"layout": "AGS", "source_kind": "AGS file", "sounding_match": "matched", "readings": 2},
            ],
            columns=pd.Index(dilatometer_stage.TESTS_COLUMNS),
        ).to_csv(self.inputs.dilatometer_tests, index=False)  # fmt: skip
        pd.DataFrame(
            [
                workbook | {"reading_number": 1, "depth_m": 0.2, "a_kpa": 135, "b_kpa": 405, "p0_kpa": 143, "p1_kpa": 365},
                workbook | {"reading_number": 2, "depth_m": 0.4, "a_kpa": 125, "b_kpa": 382, "p0_kpa": 133, "p1_kpa": 342},
                ags | {"reading_number": 1, "depth_m": 1.0, "p0_kpa": 140, "p1_kpa": 266},
                ags | {"reading_number": 2, "depth_m": 1.5, "p0_kpa": 112, "p1_kpa": 151},
            ],
            columns=pd.Index(dilatometer_stage.READINGS_COLUMNS),
        ).to_csv(self.inputs.dilatometer_readings, index=False)  # fmt: skip
        of_the_workbook = {"test_sheet_name": "DMT Data", "test_name": "SDMT-01", "push": "1"}  # fmt: skip
        pd.DataFrame(
            [
                {"nzgd_id": DILATOMETER, "file_name": "d.xlsx", "sheet_name": "DMT Setup", "quantity": "predrill_depth", "value": 1.5, "kind": "stated", "label": "Predrill (m)", "written": "1.5", "row": 0, "column": 0} | of_the_workbook,
                {"nzgd_id": DILATOMETER, "file_name": "d.xlsx", "sheet_name": "DMT Setup", "quantity": "groundwater_level", "value": 3.0, "kind": "assumed", "label": "Water Level (m)", "written": "3", "row": 0, "column": 1} | of_the_workbook,
                {"nzgd_id": DILATOMETER, "file_name": "d.xlsx", "sheet_name": "Test Information", "quantity": "groundwater_level", "value": 0.2, "kind": "assumed", "label": "Assumed GWL:", "written": "0.2", "row": 15, "column": 0},
                {"nzgd_id": DILATOMETER_AGS, "file_name": "d.ags", "sheet_name": "DMTG", "quantity": "groundwater_level", "value": 6.0, "kind": "stated", "label": "DMTG_WAT", "written": "6.00", "test_sheet_name": "DMTT", "test_name": "SDMT-02", "push": "1"},
            ],
            columns=pd.Index(dilatometer_stage.FINDINGS_COLUMNS),
        ).astype({"row": "Int64", "column": "Int64"}).to_csv(
            self.inputs.dilatometer_findings, index=False
        )  # fmt: skip
        of_the_ags_file = {"nzgd_id": DILATOMETER_AGS, "file_name": "d.ags", "sheet_name": "DMTT", "location": "SDMT-02", "test": "1", "wave_type": "S"}  # fmt: skip
        report = pd.read_csv(
            self.inputs.velocity_columns, dtype=str, keep_default_na=False
        )
        pd.concat(
            [
                report,
                pd.DataFrame(
                    [of_the_ags_file | {"header": "DMTT_SWV", "depth_kind": "point", "readings": 2, "decision": "accepted", "sounding_match": "matched", "source_kind": "AGS file"}],
                    dtype=object,
                ),
            ]
        ).reindex(columns=report.columns).to_csv(self.inputs.velocity_columns, index=False)  # fmt: skip
        readings = pd.read_csv(
            self.inputs.velocity_readings, dtype=str, keep_default_na=False
        )
        pd.concat(
            [
                readings,
                pd.DataFrame(
                    [
                        of_the_ags_file | {"depth_m": "1.0", "velocity_m_per_s": "412"},
                        of_the_ags_file | {"depth_m": "1.5", "velocity_m_per_s": "221"},
                    ],
                    dtype=object,
                ),
            ]
        ).reindex(columns=readings.columns).to_csv(self.inputs.velocity_readings, index=False)  # fmt: skip

    def build(
        self,
        build_id: str = "b1",
        first: bool | None = None,
        most_retired_share: float | None = None,
    ) -> assemble.Summary:
        """Build; the first build of a workspace says that it is the first."""
        build = schema.BuildInfo(
            build_id,
            "0.9.0",
            "abc1234",
            "2026-11-26T01:02:03Z",
            "index.csv sha256:0",
            "{}",
        )
        if first is None:
            first = not self.registry.exists() and not self.database.exists()
        return assemble.build(
            self.database,
            self.registry,
            self.inputs,
            build,
            "nzgd",
            first_build=first,
            most_retired_share=most_retired_share,
        )

    def add_sounding(self, sheet: str) -> None:
        """Give the CPT record one more sheet with a trace of its own."""
        path = self.inputs.trace_dir / f"{CPT}.parquet"
        depth = 2.0 + len(sheet) + sum(map(ord, sheet)) / 1000
        pd.concat(
            [pd.read_parquet(path), _trace("a.xlsx", sheet, [depth, depth + 0.5])]
        ).to_parquet(path)

    def query(self, sql: str) -> list[tuple]:
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()

    def ids(self) -> dict[str, list[int]]:
        return {
            "record": [row[0] for row in self.query("select record_id from record order by 1")],
            "cpt": [row[0] for row in self.query("select cpt_id from cpt order by 1")],
            "borehole": [row[0] for row in self.query("select borehole_id from borehole order by 1")],
            "profile": [row[0] for row in self.query("select velocity_profile_id from velocity_profile order by 1")],
            "dilatometer": [row[0] for row in self.query("select dilatometer_id from dilatometer order by 1")],
        }  # fmt: skip


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


@pytest.mark.parametrize("file", ["findings", "velocity_columns"])
def test_a_record_number_that_is_not_whole_is_refused_where_data_is_looked_for(
    workspace: Workspace, file: str
) -> None:
    """A row is not taken as record 10's for a number written 10.5."""
    path = getattr(workspace.inputs, file)
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[0, "nzgd_id"] = "10.5"
    rows.to_csv(path, index=False)

    with pytest.raises(ValueError, match="not a whole number: '10.5'"):
        assemble.records_with_data(workspace.inputs)


def test_a_profile_without_all_its_readings_is_refused_with_what_to_run(
    workspace: Workspace,
) -> None:
    """The report of velocity columns and the readings are then not of one run.

    The words name the two files as the workspace names them: in a workspace
    of ``gex``, velocity_columns.csv and velocity_measurements.csv.
    """
    path = workspace.inputs.velocity_columns
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[0, "readings"] = "2"
    rows.to_csv(path, index=False)

    with pytest.raises(InputError) as refused:
        workspace.build()

    assert str(refused.value) == (
        f"s.xlsx of record {SEISMIC}: 1 readings were found for a profile that"
        " the report of velocity columns gives 2. velocity columns.csv and"
        " velocity readings.csv are not of one run: run `gex extract --only"
        " velocity` again."
    )


def test_a_workspace_of_results_becomes_a_database(workspace: Workspace) -> None:
    summary = workspace.build()

    assert summary == assemble.Summary(
        records=4,
        soundings=2,
        boreholes=2,
        profiles=1,
        dilatometers=0,
        findings=5,
        retired=0,
        tests_without_a_depth=0,
        layers_without_a_top=0,
    )
    # The build says which id it gave each record, for the site context.
    assert {number: ref[0] for number, ref in summary.refs.items()} == {
        CPT: 10_000_001,
        BOREHOLE: 10_000_002,
        VALUES_ONLY: 10_000_003,
        SEISMIC: 10_000_004,
    }
    assert "refs" not in repr(summary)
    assert workspace.query("select role, build_id from build_info") == [
        ("as extracted", "b1")
    ]
    # The record without data has no row.
    assert workspace.query("select source_record_id from record order by record_id") == [
        ("7",), ("8",), ("9",), ("10",),
    ]  # fmt: skip
    assert workspace.ids() == {
        "record": [10_000_001, 10_000_002, 10_000_003, 10_000_004],
        "cpt": [20_000_001, 20_000_002],
        "borehole": [30_000_001, 30_000_002],
        "profile": [40_000_001],
        "dilatometer": [],
    }
    # The registry of the build is in the database, whole.
    assert workspace.query("select kind, count(*) from id_registry group by 1 order by 1") == [
        ("borehole", 2), ("cpt", 2), ("record", 4), ("velocity_profile", 1),
    ]  # fmt: skip
    assert workspace.query("select count(*) from retired_id") == [(0,)]
    assert workspace.query("pragma foreign_key_check") == []
    assert workspace.query("pragma quick_check") == [("ok",)]


def test_a_record_with_values_and_no_trace_has_a_row_and_findings(
    workspace: Workspace,
) -> None:
    workspace.build()

    assert workspace.query(
        "select r.source_record_id, f.quantity, f.value from finding f"
        " join record r using (record_id) where r.source_record_id = '9'"
    ) == [("9", "predrill depth", 1.2)]
    assert workspace.query(
        "select count(*) from cpt c join record r using (record_id)"
        " where r.source_record_id = '9'"
    ) == [(0,)]


def test_the_values_and_findings_of_a_sounding_meet_across_the_spelling_of_its_sheet(
    workspace: Workspace,
) -> None:
    workspace.build()

    assert workspace.query(
        "select c.source_sheet, c.measured_gwl_m, f.source_sheet, f.value from cpt c"
        " join value_source v on v.test_kind = 'cpt' and v.test_id = c.cpt_id"
        " join finding f using (finding_id)"
    ) == [("CPT_01", 1.7, "CPT-01", 1.7)]


def test_an_investigation_named_na_keeps_its_name(workspace: Workspace) -> None:
    """Pandas reads the text NA as a missing value unless told otherwise."""
    index = pd.read_csv(workspace.inputs.record_index)
    index["InvestigationId"] = ["NA", "None", "CPT-02", "nan", "CPT-03", "A", "B"]
    index.to_csv(workspace.inputs.record_index, index=False)

    workspace.build()

    assert workspace.query(
        "select investigation_name from record order by record_id"
    ) == [("NA",), ("None",), ("CPT-02",), ("nan",)]


def test_a_second_build_changes_no_id(workspace: Workspace) -> None:
    workspace.build("b1")
    first = workspace.ids()
    workspace.build("b2")

    assert workspace.ids() == first
    assert workspace.query("select build_id from build_info") == [("b2",)]
    assert workspace.query("select distinct last_build_id from id_registry") == [
        ("b2",)
    ]


def test_removing_a_records_results_retires_its_ids_and_changes_no_other(
    workspace: Workspace,
) -> None:
    workspace.build("b1")
    first = workspace.ids()
    (workspace.inputs.trace_dir / f"{CPT}.parquet").unlink()
    for csv in (
        workspace.inputs.findings,
        workspace.inputs.sheet_values,
        workspace.inputs.cpt_sheets,
    ):
        rows = pd.read_csv(csv)
        rows[rows["nzgd_id"] != CPT].to_csv(csv, index=False)

    summary = workspace.build("b2")

    assert summary.retired == 3
    assert workspace.query(
        "select kind, id, record_id, was, last_build_id, reason from retired_id order by kind, id"
    ) == [
        ("cpt", 20_000_001, 10_000_001, "nzgd 7: a.xlsx | CPT_01", "b1", "reading not in this build"),
        ("cpt", 20_000_002, 10_000_001, "nzgd 7: a.xlsx | CPT_02", "b1", "reading not in this build"),
        ("record", 10_000_001, 10_000_001, "nzgd 7", "b1", "reading not in this build"),
    ]  # fmt: skip
    now = workspace.ids()
    assert now["record"] == first["record"][1:]
    assert now["cpt"] == []
    assert (now["borehole"], now["profile"]) == (first["borehole"], first["profile"])


def test_a_build_that_fails_leaves_the_old_database_and_the_registry_as_they_were(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace.build("b1")
    before = (workspace.database.read_bytes(), Registry(workspace.registry).rows())

    def fail(*arguments: object, **options: object) -> None:
        raise RuntimeError("the boreholes cannot be loaded")

    monkeypatch.setattr(boreholes, "load", fail)
    with pytest.raises(RuntimeError, match="the boreholes cannot be loaded"):
        workspace.build("b2")

    assert (
        workspace.database.read_bytes(),
        Registry(workspace.registry).rows(),
    ) == before
    assert [path.name for path in workspace.database.parent.iterdir()] == [
        "as_extracted.db"
    ]


def test_a_database_that_does_not_hold_to_its_shape_is_refused_and_the_old_one_stays(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace.build("b1")
    before = (workspace.database.read_bytes(), Registry(workspace.registry).rows())
    monkeypatch.setattr(
        schema,
        "type_faults",
        lambda connection, tables=None: [("cpt", "min_depth_m", "text", 1)],
    )

    with pytest.raises(assemble.BuildError, match="min_depth_m"):
        workspace.build("b2")

    assert (
        workspace.database.read_bytes(),
        Registry(workspace.registry).rows(),
    ) == before


def test_a_build_without_a_registry_must_be_told_that_it_is_the_first(
    workspace: Workspace,
) -> None:
    """A new folder without the registry of the last build would renumber all."""
    with pytest.raises(
        RegistryError, match="If a registry was ever made for these data"
    ):
        workspace.build("b1", first=False)

    assert not workspace.database.exists()
    assert not workspace.registry.exists()


def test_a_first_build_is_refused_where_a_registry_is(workspace: Workspace) -> None:
    workspace.build("b1")

    with pytest.raises(RegistryError, match="not the first"):
        workspace.build("b2", first=True)


def test_a_registry_that_is_behind_its_database_stops_the_build(
    workspace: Workspace, tmp_path: Path
) -> None:
    """Else the id of a sounding would be given to another."""
    workspace.build("b1")
    earlier = tmp_path / "the registry of b1.db"
    shutil.copy(workspace.registry, earlier)
    workspace.add_sounding("CPT_03")
    workspace.build("b2")
    [third] = workspace.query("select cpt_id from cpt where source_sheet = 'CPT_03'")
    shutil.copy(earlier, workspace.registry)
    workspace.add_sounding("CPT_04")

    with pytest.raises(RegistryError, match="behind") as raised:
        workspace.build("b3")
    assert not isinstance(raised.value, assemble.RegistryDisagreesError)
    # Making the registry again is a remedy of it.
    assert isinstance(raised.value, assemble.RestorableRegistryError)
    assert "of the last build made with it" in str(raised.value)

    workspace.registry.unlink()
    Registry.restore(workspace.registry, workspace.database)
    workspace.build("b3")
    assert workspace.query(
        "select source_sheet, cpt_id from cpt where source_sheet in ('CPT_03', 'CPT_04')"
        " order by 1"
    ) == [("CPT_03", third[0]), ("CPT_04", third[0] + 1)]


def _renamed_sheet(workspace: Workspace, old: str, new: str) -> None:
    """Give a sheet of the CPT record's workbook another name, its trace the same."""
    path = workspace.inputs.trace_dir / f"{CPT}.parquet"
    traces = pd.read_parquet(path)
    traces.loc[traces["sheet_name"] == old, "sheet_name"] = new
    traces.to_parquet(path)


def test_a_registry_ahead_of_the_database_by_a_reading_renamed_since_builds(
    workspace: Workspace, tmp_path: Path
) -> None:
    """A later build with the shared registry renamed a sheet; this one has not."""
    workspace.build("b1")
    ids = workspace.ids()
    older = tmp_path / "the database of b1.db"
    shutil.copy(workspace.database, older)
    _renamed_sheet(workspace, "CPT_02", "CPT_09")
    workspace.build("b2")
    shutil.copy(older, workspace.database)
    _renamed_sheet(workspace, "CPT_09", "CPT_02")

    workspace.build("b3")

    assert workspace.ids() == ids
    assert workspace.query("select count(*) from retired_id") == [(0,)]


def test_a_registry_that_disagrees_with_the_database_is_refused_with_no_remedy(
    workspace: Workspace,
) -> None:
    """Another registry has given the database's ids to other readings."""
    workspace.build("b1")
    before = workspace.database.read_bytes()
    workspace.registry.unlink()
    other = Registry(workspace.registry)
    other.number([Reading("record", ("nzgd", "99", ""), ())], "b0")
    other.commit()

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        workspace.build("b2")

    words = str(raised.value)
    assert words.startswith(
        f"the registry of ids at {workspace.registry} disagrees with the database "
        f"at {workspace.database} in 1 id (the first: [('record', 10000001)]): "
        "the registry gives each to another reading than the database does, or "
        "knows the database's reading by another id: an id may already mean two "
        "things, or a build would make it so."
    )
    assert "No command is named, as none is safe" in words
    # Nothing that reads as a step to take: set aside, the database would
    # let a build give its ids to other readings.
    for step in ("xtract again", "aside", "restore"):
        assert step not in words
    assert workspace.database.read_bytes() == before


def test_the_words_of_a_disagreement_name_the_workspace_left_behind_by_a_rename(
    workspace: Workspace, tmp_path: Path
) -> None:
    """A registry used rightly: a sheet renamed in b2, a new sheet of its old name in b3.

    This workspace's results and database are of b1. A build here would give
    the new sheet's id to the old one: refused, and the words say how this
    case is mended, besides the others; they name ids, never a file's name.
    """
    workspace.build("b1")
    shutil.copy(workspace.database, tmp_path / "database of b1.db")
    shutil.copy(
        workspace.inputs.trace_dir / f"{CPT}.parquet", tmp_path / "traces.parquet"
    )
    _renamed_sheet(workspace, "CPT_02", "CPT_09")
    workspace.build("b2")
    workspace.add_sounding("CPT_02")
    workspace.build("b3")
    [new] = workspace.query("select cpt_id from cpt where source_sheet = 'CPT_02'")
    shutil.copy(
        tmp_path / "traces.parquet", workspace.inputs.trace_dir / f"{CPT}.parquet"
    )
    shutil.copy(tmp_path / "database of b1.db", workspace.database)
    [old] = workspace.query("select cpt_id from cpt where source_sheet = 'CPT_02'")

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        workspace.build("b4")

    words = str(raised.value)
    assert f"in 1 id (the first: [('cpt', {old[0]})])" in words
    assert new != old
    assert (
        "for each, a later build made with the registry, here or in another "
        "workspace that shares it, renamed the database's reading and gave its "
        "old name to a new reading: this workspace's results are older than the "
        "source files of that build. Only if this registry is the one every "
        "build of this data has used, never lost, put back, copied or made "
        "again from a database since this database was built: extract again "
        "from the source files as they are now, and set the database at "
        f"{workspace.database} aside before building, as it is older than the "
        "registry. Whoever cannot say so takes no step and looks at the ids "
        "above by hand."
    ) in words
    for name in ("CPT_02", "CPT_09", "a.xlsx"):
        assert name not in words


@pytest.mark.parametrize(
    ("of_this_workspace", "of_the_other"), [("b2", "b3"), ("b3", "b2")]
)
def test_an_id_the_registry_gave_again_to_another_new_sheet_is_refused_with_no_remedy(
    workspace: Workspace, tmp_path: Path, of_this_workspace: str, of_the_other: str
) -> None:
    """Two lineages of the registry of b1 each gave the next id to a new sheet.

    This workspace's build gave it to CPT_03; a build elsewhere, from a copy
    of b1's registry (one lost, made again from an older database as the
    advice said), gave it to CPT_04, later or earlier. A build here with
    that registry would give CPT_03 another id, and a registry made again
    from this database would give CPT_04's id to CPT_03.
    """
    workspace.build("b1")
    shutil.copy(workspace.registry, tmp_path / "registry of b1.db")
    shutil.copy(workspace.database, tmp_path / "database of b1.db")
    workspace.add_sounding("CPT_03")
    workspace.build(of_this_workspace)
    [given] = workspace.query("select cpt_id from cpt where source_sheet = 'CPT_03'")
    shutil.copy(workspace.database, tmp_path / "database here.db")
    # Elsewhere: the registry and the database of b1, and a new sheet.
    shutil.copy(tmp_path / "registry of b1.db", workspace.registry)
    shutil.copy(tmp_path / "database of b1.db", workspace.database)
    _renamed_sheet(workspace, "CPT_03", "CPT_04")
    workspace.build(of_the_other)
    assert workspace.query("select cpt_id from cpt where source_sheet = 'CPT_04'") == [
        given
    ]
    _renamed_sheet(workspace, "CPT_04", "CPT_03")
    shutil.copy(tmp_path / "database here.db", workspace.database)
    before = (workspace.database.read_bytes(), workspace.registry.read_bytes())

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        workspace.build("b4")

    words = str(raised.value)
    assert f"[('cpt', {given[0]})]" in words
    # Set aside, this database would let the build give CPT_03 a second id.
    for step in ("xtract again", "aside", "restore"):
        assert step not in words
    assert (workspace.database.read_bytes(), workspace.registry.read_bytes()) == before


_ID_REGISTRY = (
    "CREATE TABLE id_registry (kind TEXT NOT NULL, id INTEGER NOT NULL, source "
    "TEXT NOT NULL, source_record_id TEXT NOT NULL, source_created_at TEXT, "
    "reading_key TEXT NOT NULL, fingerprint TEXT, first_build_id TEXT NOT NULL, "
    "last_build_id TEXT NOT NULL, PRIMARY KEY (kind, id))"
)


def _table_of_ids(path: Path, rows: list[tuple]) -> Path:
    """Write a file whose only table is id_registry, holding these entries."""
    connection = sqlite3.connect(path)
    connection.execute(_ID_REGISTRY)
    connection.executemany(
        "INSERT INTO id_registry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows
    )
    connection.commit()
    connection.close()
    return path


def _sheet(number: int, name: str, given: str, last: str) -> tuple:
    """An entry of a trace of record 7, by the builds that gave it and last held it."""
    return (
        "cpt", number, "nzgd", "7", "2019-03-01T10:00:00Z", f'["a.xlsx", "{name}", ""]',
        "f", given, last,
    )  # fmt: skip


def test_the_remedy_of_a_rename_is_not_given_where_the_registry_lacks_ids_too(
    tmp_path: Path,
) -> None:
    """The re-review's I3: a registry made again from an older database, then built.

    Lineage Y (the registry) renamed n1 to n2 and gave n1 a new id; lineage
    X (the database) gave records 200 and 300 ids that Y lacks. Every
    disagreeing id has the signature of a rename, but the ids the registry
    lacks show that it does not hold the database's build: set aside, the
    database's 10000002 would go to record 300.
    """
    first = (("nzgd", "100", "2020-01-01T00:00:00Z"), "2026-12-01T00:00:00Z-a")
    records = [("nzgd", n, "2020-01-01T00:00:00Z") for n in ("100", "200", "300")]

    def readings(*names: tuple[str, str], of: int = 1) -> list[Reading]:
        return [Reading("record", record, ()) for record in records[:of]] + [
            Reading("cpt", first[0], (name, "0", ""), content)
            for name, content in names
        ]

    copied = tmp_path / "copied.db"
    registry = Registry(copied)
    registry.number(readings(("n1", "c1")), first[1])
    registry.commit()
    x, y = tmp_path / "x.db", tmp_path / "y.db"
    shutil.copy(copied, x)
    shutil.copy(copied, y)
    registry = Registry(x)
    registry.number(readings(("n1", "c1"), of=3), "2026-12-02T00:00:00Z-a")
    registry.commit()
    database = _table_of_ids(tmp_path / "as_extracted.db", registry.rows())
    for build_id, names in (
        ("2026-12-03T00:00:00Z-a", (("n2", "c1"),)),
        ("2026-12-04T00:00:00Z-a", (("n2", "c1"), ("n1", "c2"))),
    ):
        registry = Registry(y)
        registry.number(readings(*names), build_id)
        registry.commit()
    standing = Registry(y).standing(database)
    assert standing.behind == [("record", 10_000_002), ("record", 10_000_003)]
    assert standing.disagreeing == standing.renamed_and_name_given_again

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        assemble._registry(database, y, first_build=False)

    words = str(raised.value)
    for step in ("xtract again", "aside", "restore"):
        assert step not in words


def test_the_remedy_of_a_rename_is_not_given_where_another_id_disagrees_otherwise(
    tmp_path: Path,
) -> None:
    """One id of the database has the signature of a rename and a new sheet since, one not.

    20000001: CPT_01 renamed CPT_09 by b2, a new CPT_01 given 20000003 by
    b3. 20000002: CPT_02 given by b1 here, and by b0 to CPT_05 in the
    registry (an id given twice).
    """
    database = _table_of_ids(
        tmp_path / "as_extracted.db",
        [
            _sheet(20000001, "CPT_01", "b1", "b1"),
            _sheet(20000002, "CPT_02", "b1", "b1"),
        ],
    )
    registry = _table_of_ids(
        tmp_path / "ids.db",
        [
            _sheet(20000001, "CPT_09", "b1", "b3"),
            _sheet(20000003, "CPT_01", "b3", "b3"),
            _sheet(20000002, "CPT_05", "b0", "b3"),
        ],
    )

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        assemble._registry(database, registry, first_build=False)

    words = str(raised.value)
    assert "in 2 ids (the first: [('cpt', 20000001), ('cpt', 20000002)])" in words
    for step in ("xtract again", "aside", "restore"):
        assert step not in words


def test_the_ids_a_registry_is_behind_in_are_named_in_order_whatever_the_rows(
    tmp_path: Path,
) -> None:
    """The refusal names the first five by kind and id, not in the order of the rows.

    The registry was put back from before a build that gave seven new ids;
    the database's table holds its rows in reverse.
    """
    of_the_build = [_sheet(20_000_001, "CPT_00", "b1", "b2")] + [
        _sheet(20_000_001 + n, f"CPT_0{n}", "b2", "b2") for n in range(1, 8)
    ]
    database = _table_of_ids(tmp_path / "as_extracted.db", of_the_build[::-1])
    registry = _table_of_ids(
        tmp_path / "ids.db", [_sheet(20_000_001, "CPT_00", "b1", "b1")]
    )

    with pytest.raises(assemble.RestorableRegistryError) as raised:
        assemble._registry(database, registry, first_build=False)

    first = [("cpt", 20_000_002 + n) for n in range(5)]
    words = " ".join(str(raised.value).split())
    assert "it does not hold 7 of the database's ids as the database does " in words
    assert f"(the first: {first})" in words


def test_a_registry_both_behind_and_ahead_of_the_database_is_refused_with_no_remedy(
    workspace: Workspace, tmp_path: Path
) -> None:
    """A registry put back from before b2 and numbered with since, elsewhere."""
    workspace.build("b1")
    earlier = tmp_path / "the registry of b1.db"
    shutil.copy(workspace.registry, earlier)
    workspace.add_sounding("CPT_03")
    workspace.build("b2")
    registry = Registry(earlier)
    registry.number([Reading("record", ("nzgd", "99", ""), ())], "b3")
    registry.commit()
    shutil.copy(earlier, workspace.registry)

    with pytest.raises(assemble.RegistryDisagreesError) as raised:
        workspace.build("b4")

    words = str(raised.value)
    assert "is behind the database" in words
    assert "and ahead of it in 1" in words
    assert "Nothing safe can be advised" in words
    assert "restore" not in words


def test_the_registry_is_never_behind_a_database_that_took_its_place(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registry is written first: a build that dies between leaves it ahead."""
    workspace.build("b1")
    before = workspace.database.read_bytes()
    workspace.add_sounding("CPT_03")

    def fail(*arguments: object) -> None:
        raise OSError("the disk is full")

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", fail)
        with pytest.raises(OSError, match="the disk is full"):
            workspace.build("b2")

    assert workspace.database.read_bytes() == before
    given = [row[1] for row in Registry(workspace.registry).rows() if row[0] == "cpt"]
    assert given == [20_000_001, 20_000_002, 20_000_003]
    workspace.build("b3")
    assert workspace.query("select cpt_id from cpt where source_sheet = 'CPT_03'") == [
        (20_000_003,)
    ]


def test_a_build_that_would_retire_a_large_share_of_a_kind_is_refused(
    workspace: Workspace,
) -> None:
    """Results that are not whole, or a changed key, must not retire ids unseen."""
    workspace.build("b1")
    before = (workspace.database.read_bytes(), Registry(workspace.registry).rows())
    shutil.rmtree(workspace.inputs.borehole_results / "pdf")

    with pytest.raises(assemble.BuildError, match="1 of the 2 ids of kind borehole"):
        workspace.build("b2", most_retired_share=0.05)

    assert (
        workspace.database.read_bytes(),
        Registry(workspace.registry).rows(),
    ) == before
    # Where it is meant, the build is told so.
    assert workspace.build("b2", most_retired_share=None).retired == 1


def test_after_an_allowed_mass_retirement_the_same_build_again_is_not_refused(
    workspace: Workspace,
) -> None:
    """b2 let go of more ids than it holds, as told; b3 retires nothing of b2's."""
    workspace.build("b1")
    shutil.rmtree(workspace.inputs.borehole_results)
    workspace.inputs.borehole_results.mkdir()
    (workspace.inputs.trace_dir / f"{CPT}.parquet").unlink()
    for path in (
        workspace.inputs.groundwater_readings,
        workspace.inputs.velocity_columns,
        workspace.inputs.velocity_readings,
    ):
        pd.read_csv(path).head(0).to_csv(path, index=False)
    held = workspace.build("b2", most_retired_share=None)
    assert held.retired > held.records + held.soundings + held.boreholes + held.profiles

    summary = workspace.build("b3", most_retired_share=assemble.MOST_RETIRED_SHARE)

    assert summary.retired == held.retired


def test_a_build_refuses_to_number_afresh_beside_an_existing_database(
    workspace: Workspace,
) -> None:
    workspace.build("b1")
    workspace.registry.unlink()

    with pytest.raises(RegistryError, match="made again") as raised:
        workspace.build("b2")
    # It says first to stop and ask, as the registry may be lost or the
    # configuration name the wrong place. Followed in a workspace whose
    # database is not the last build's, the advice would give the ids given
    # since a second time. It names no name of Python.
    assert str(raised.value) == (
        f"a database is at {workspace.database} and no registry of ids at "
        f"{workspace.registry}: a build would number every reading afresh. "
        "Stop, and tell the person who looks after the data: the registry is "
        "lost, or the configuration names the wrong place (read The registry "
        "of ids is missing, in docs/tasks/run-a-sync-and-a-build.md). The "
        "registry is made again from the as-extracted database of the last "
        "build made with it, which is this one unless a build in another "
        "workspace came after it"
    )
    assert not isinstance(raised.value, assemble.NoRegistryYetError)
    assert isinstance(raised.value, assemble.RestorableRegistryError)


def test_only_a_build_without_registry_or_database_may_be_the_first(
    workspace: Workspace,
) -> None:
    with pytest.raises(
        assemble.NoRegistryYetError,
        match="If a registry was ever made for these data",
    ) as raised:
        workspace.build("b1", first=False)
    # The registry of the last build, made again from its database, is one
    # remedy of it.
    assert isinstance(raised.value, assemble.RestorableRegistryError)
    workspace.build("b1")
    with pytest.raises(RegistryError, match="not the first build") as raised:
        workspace.build("b2", first=True)
    assert not isinstance(raised.value, assemble.NoRegistryYetError)
    # Nor is making the registry again a remedy of it.
    assert not isinstance(raised.value, assemble.RestorableRegistryError)


def test_the_registry_restored_from_the_database_is_the_registry(
    workspace: Workspace,
) -> None:
    workspace.build("b1")
    kept = Registry(workspace.registry).rows()
    workspace.registry.unlink()

    restored = Registry.restore(workspace.registry, workspace.database)

    assert restored.rows() == kept
    workspace.build("b2")


def test_no_absolute_path_and_no_free_text_of_the_catalog_is_in_the_database(
    workspace: Workspace,
) -> None:
    workspace.build()

    connection = sqlite3.connect(workspace.database)
    cells = [
        cell
        for table in shape.tables_of(shape.AS_EXTRACTED)
        for row in connection.execute(f"select * from {table.name}")
        for cell in row
        if isinstance(cell, str)
    ]
    assert cells
    assert not [cell for cell in cells if cell.startswith("/") or "Bob" in cell]
    assert not [cell for cell in cells if str(workspace.folder) in cell]


def test_results_of_a_record_that_the_index_does_not_hold_stop_the_build(
    workspace: Workspace,
) -> None:
    index = pd.read_csv(workspace.inputs.record_index)
    index[index["nzgd_id"] != BOREHOLE].to_csv(
        workspace.inputs.record_index, index=False
    )

    with pytest.raises(InputError, match="8"):
        workspace.build()
    assert not workspace.database.exists()


@pytest.mark.parametrize(
    ("file", "column", "kind"),
    [
        ("cpt_sheets", "outcome", "cpt"),
        ("cpt_sheets", "qc_factor", "cpt"),
        ("sheet_values", "collapse_depth", "cpt"),
        ("findings", "note", "cpt"),
        ("groundwater_readings", "adoption_basis", "spt"),
        ("velocity_columns", "sounding_match", "velocity"),
        ("velocity_readings", "lower_bound_m_per_s", "velocity"),
        # What the velocity stage wrote before it read AGS files.
        ("velocity_columns", "source_kind", "velocity"),
        ("velocity_columns", "location", "velocity"),
        ("velocity_readings", "test", "velocity"),
        ("dilatometer_tests", "push", "dilatometer"),
        ("dilatometer_tests", "source_kind", "dilatometer"),
        ("dilatometer_readings", "p2_kpa", "dilatometer"),
        ("dilatometer_findings", "test_sheet_name", "dilatometer"),
    ],
)
def test_a_result_file_without_a_column_that_is_read_is_refused(
    workspace: Workspace, file: str, column: str, kind: str
) -> None:
    """A file of an earlier version is refused, whichever stage wrote it."""
    path = getattr(workspace.inputs, file)
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert column in table.columns
    table.drop(columns=[column]).to_csv(path, index=False)

    with pytest.raises(InputError) as raised:
        workspace.build()

    assert str(raised.value) == (
        f"{path.name} lacks the columns {column}: it was written by an earlier "
        f"version of gex. Run `gex extract --only {kind}` again."
    )
    assert not workspace.database.exists()
    assert not workspace.registry.exists()


def test_a_borehole_result_that_is_cut_short_is_refused_by_its_name(
    workspace: Workspace,
) -> None:
    (cut,) = sorted(workspace.inputs.borehole_results.rglob("*.json"))[:1]
    cut.write_text(cut.read_text()[:40])

    with pytest.raises(InputError) as raised:
        workspace.build()

    assert str(cut) in str(raised.value)
    assert "gex extract --only spt" in str(raised.value)
    assert not workspace.database.exists()


def test_the_velocity_files_of_these_tests_have_the_columns_the_stage_writes(
    workspace: Workspace,
) -> None:
    """So that a column the stage gains or loses is noticed here too."""
    report = list(pd.read_csv(workspace.inputs.velocity_columns, nrows=0).columns)
    readings = list(pd.read_csv(workspace.inputs.velocity_readings, nrows=0).columns)

    assert set(report) <= set(velocity_stage.COLUMN_REPORT_COLUMNS)
    assert readings == list(velocity_stage.MEASUREMENT_COLUMNS)


@pytest.mark.parametrize(
    ("file", "column"),
    [
        ("velocity_columns", "source_kind"),
        ("velocity_readings", "test"),
        ("dilatometer_tests", "push"),
        ("dilatometer_readings", "depth_m"),
        ("dilatometer_findings", "test_name"),
        # Read when the records that have data are looked for: before, a
        # file without it stopped the build with an error of pandas.
        ("findings", "nzgd_id"),
        ("groundwater_readings", "nzgd_id"),
        # Read by the loader of the soundings only after every file of
        # traces: before, refused only then.
        ("cpt_sheets", "outcome"),
        ("cpt_sheets", "file_name"),
        ("sheet_values", "collapse_depth"),
        ("sheet_values", "nzgd_id"),
    ],
)
def test_results_of_an_earlier_version_are_refused_before_a_database_is_begun(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, file: str, column: str
) -> None:
    """Not even the temporary file of the new database is made."""
    workspace.build("b1")
    before = (workspace.database.read_bytes(), Registry(workspace.registry).rows())
    path = getattr(workspace.inputs, file)
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    table.drop(columns=[column]).to_csv(path, index=False)

    def never(*arguments: object, **options: object) -> None:
        raise AssertionError("a database was begun")

    monkeypatch.setattr(schema, "create", never)
    with pytest.raises(InputError, match="gex extract --only"):
        workspace.build("b2")

    assert (
        workspace.database.read_bytes(),
        Registry(workspace.registry).rows(),
    ) == before


@pytest.mark.parametrize("which", ["AGS", "PDF", "traces"])
def test_a_first_result_of_an_earlier_version_is_refused_before_a_database_is_begun(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """The first borehole result of each kind, and the first file of traces.

    Before, the loader refused it only when it came to it: a borehole
    result only after every file of traces has been read, minutes into a
    build of the real data.
    """
    workspace.build("b1")
    before = (workspace.database.read_bytes(), Registry(workspace.registry).rows())
    if which == "traces":
        path = workspace.inputs.trace_dir / f"{CPT}.parquet"
        # A whole file after it in the order of the records, before it as text.
        shutil.copy(path, workspace.inputs.trace_dir / f"{SEISMIC}.parquet")
        pd.read_parquet(path).drop(columns=["u"]).to_parquet(path)
        words, kind = f"traces/{CPT}.parquet lacks the columns u", "cpt"
    else:
        path = workspace.inputs.borehole_results / which.lower() / f"{BOREHOLE}.json"
        result = json.loads(path.read_text(encoding="utf-8"))
        del result["casing_diameter_mm"]
        path.write_text(json.dumps(result), encoding="utf-8")
        words, kind = f"{path} lacks the fields casing_diameter_mm", "spt"

    def never(*arguments: object, **options: object) -> None:
        raise AssertionError("a database was begun")

    monkeypatch.setattr(schema, "create", never)
    with pytest.raises(InputError) as raised:
        workspace.build("b2")

    assert str(raised.value) == (
        f"{words}: it was written by an earlier version of gex. "
        f"Run `gex extract --only {kind}` again."
    )
    assert (
        workspace.database.read_bytes(),
        Registry(workspace.registry).rows(),
    ) == before


def test_no_borehole_result_and_no_file_of_traces_is_not_refused(
    tmp_path: Path,
) -> None:
    """The early look finds nothing to look at: no folder, or an empty one."""
    inputs = Workspace(tmp_path).inputs
    for folder in (inputs.trace_dir, inputs.borehole_results):
        shutil.rmtree(folder)
    assemble.refuse_first_results_of_an_earlier_version(inputs)
    for folder in (inputs.trace_dir, inputs.borehole_results / "ags"):
        folder.mkdir(parents=True)
    assemble.refuse_first_results_of_an_earlier_version(inputs)


def test_the_dilatometer_tests_of_the_stage_are_in_the_database(
    workspace: Workspace,
) -> None:
    workspace.add_dilatometer_tests()

    summary = workspace.build()

    assert (summary.records, summary.dilatometers, summary.profiles) == (6, 2, 2)
    # The five findings of the other stages, and the four of this one.
    assert summary.findings == 9
    assert workspace.query(
        "select d.dilatometer_id, r.source_record_id, r.source_type, d.source_kind,"
        " d.source_sheet, d.test_name, d.push, d.membrane_calibration_a_kpa,"
        " d.assumed_gwl_m, d.assumed_gwl_kind, d.measured_gwl_m, d.measured_gwl_kind,"
        " d.predrill_depth_m from dilatometer d join record r using (record_id)"
        " order by 1"
    ) == [
        (50_000_001, "12", "DMT", "file of the investigation", "DMT Data", "SDMT-01", "1", 15.0, 3.0, "assumed", None, None, 1.5),
        (50_000_002, "13", "DMT", "AGS file", "DMTT", "SDMT-02", "1", None, None, None, 6.0, "stated", None),
    ]  # fmt: skip
    assert workspace.query(
        "select dilatometer_id, reading_number, depth_m, a_kpa, p0_kpa, p1_kpa"
        " from dilatometer_reading order by 1, 2"
    ) == [
        (50_000_001, 1, 0.2, 135.0, 143.0, 365.0),
        (50_000_001, 2, 0.4, 125.0, 133.0, 342.0),
        (50_000_002, 1, 1.0, None, 140.0, 266.0),
        (50_000_002, 2, 1.5, None, 112.0, 151.0),
    ]
    # The level that the workbook gives to none of its tests is a finding
    # of the record, linked to nothing.
    assert workspace.query(
        "select f.finding_id, f.source_sheet, f.value, v.test_id from finding f"
        " left join value_source v using (finding_id)"
        " where f.test_kind = 'dilatometer' order by 1"
    ) == [
        (6, "DMT Setup", 1.5, 50_000_001),
        (7, "DMT Setup", 3.0, 50_000_001),
        (8, "Test Information", 0.2, None),
        (9, "DMTG", 6.0, 50_000_002),
    ]
    assert workspace.query(
        "select velocity_profile_id, source_kind, source_location from"
        " velocity_profile order by 1"
    ) == [
        (40_000_001, "file of the investigation", None),
        (40_000_002, "AGS file", "SDMT-02, test 1"),
    ]
    assert workspace.query(
        "select kind, count(*) from id_registry group by 1 order by 1"
    ) == [
        ("borehole", 2), ("cpt", 2), ("dilatometer", 2), ("record", 6), ("velocity_profile", 2),
    ]  # fmt: skip
    assert workspace.query("pragma foreign_key_check") == []


def test_the_first_build_with_dilatometer_tests_changes_nothing_of_the_build_before(
    workspace: Workspace,
) -> None:
    """As when the stage is new: every id and every finding of before stands."""
    workspace.build("b1")
    ids = workspace.ids()
    tables = (
        "record",
        "cpt",
        "borehole",
        "velocity_reading",
        "finding",
        "value_source",
    )
    before = {
        name: workspace.query(f"select * from {name} order by 1, 2") for name in tables
    }
    workspace.add_dilatometer_tests()

    summary = workspace.build("b2")

    assert summary.retired == 0
    now = workspace.ids()
    assert now["record"][:4] == ids["record"] and len(now["record"]) == 6
    assert (now["cpt"], now["borehole"]) == (ids["cpt"], ids["borehole"])
    assert now["profile"] == [*ids["profile"], 40_000_002]
    assert now["dilatometer"] == [50_000_001, 50_000_002]
    for name in tables:
        rows = workspace.query(f"select * from {name} order by 1, 2")
        assert rows[: len(before[name])] == before[name], name


def test_a_later_build_gives_every_dilatometer_test_the_id_it_had(
    workspace: Workspace,
) -> None:
    workspace.add_dilatometer_tests()
    workspace.build("b1")
    first = workspace.ids()

    workspace.build("b2")

    assert workspace.ids() == first
    assert first["dilatometer"] == [50_000_001, 50_000_002]


def test_dilatometer_tests_that_are_gone_are_retired(workspace: Workspace) -> None:
    workspace.add_dilatometer_tests()
    workspace.build("b1")
    tests = pd.read_csv(
        workspace.inputs.dilatometer_tests, dtype=str, keep_default_na=False
    )
    tests[tests["nzgd_id"] != str(DILATOMETER_AGS)].to_csv(
        workspace.inputs.dilatometer_tests, index=False
    )
    for path in (
        workspace.inputs.dilatometer_readings,
        workspace.inputs.dilatometer_findings,
    ):
        rows = pd.read_csv(path, dtype=str, keep_default_na=False)
        rows[rows["nzgd_id"] != str(DILATOMETER_AGS)].to_csv(path, index=False)

    workspace.build("b2")

    assert workspace.query(
        "select kind, id, was, reason from retired_id where kind = 'dilatometer'"
    ) == [
        ("dilatometer", 50_000_002, "nzgd 13: d.ags | DMTT | SDMT-02 | 1", "reading not in this build")
    ]  # fmt: skip
    assert workspace.ids()["dilatometer"] == [50_000_001]


def test_a_record_with_nothing_but_a_dilatometer_test_has_a_row(
    workspace: Workspace,
) -> None:
    workspace.add_dilatometer_tests()

    workspace.build()

    assert workspace.query(
        "select source_record_id from record where source_type = 'DMT' order by 1"
    ) == [("12",), ("13",)]
