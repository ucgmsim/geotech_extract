"""The whole as-extracted database is built from the results of the stages."""

import os
import shutil
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from geotech_extract.borehole import results
from geotech_extract.borehole.utils import SPTReport
from geotech_extract.db import assemble, boreholes, schema, shape
from geotech_extract.db.registry import Registry, RegistryError
from geotech_extract.inputs import InputError
from tests.db.test_soundings import SHEET_COLUMNS, VALUE_COLUMNS

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "index.csv sha256:0", "{}"
)
CPT, BOREHOLE, VALUES_ONLY, SEISMIC, NOTHING = 7, 8, 9, 10, 11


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


def _report(record: int, name: str, tests: pd.DataFrame) -> SPTReport:
    return SPTReport(
        borehole_id=record,
        nzgd_id=record,
        efficiency=72.0,
        extracted_gwl=2.3,
        extracted_diameter=None,
        extracted_casing_diameter=None,
        source_file=Path(name),
        spt_measurements=tests,
        soil_measurements=pd.DataFrame(
            {"top_depth": [0.0], "bottom_depth": [1.5], "soil_types": [["SAND"]]}
        ),
        density_measurements=pd.DataFrame(
            columns=pd.Index(["top_depth_m", "bottom_depth_m", "density_description"])
        ),
    )


class Workspace:
    """The result files of every stage for five records, in a temporary folder.

    Record 7 is a CPT with a workbook of two sheets, 8 a borehole read from
    an AGS file and a PDF, 9 a CPT whose only file gave values and no trace,
    10 a record with a velocity profile, 11 a record without data.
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
        )
        self.database = folder / "databases" / "as_extracted.db"
        self.registry = folder / "state" / "ids.db"
        self.inputs.trace_dir.mkdir(parents=True)
        pd.DataFrame(
            {
                "nzgd_id": [CPT, BOREHOLE, VALUES_ONLY, SEISMIC, NOTHING],
                "State": "Published",
                "InvestigationId": ["CPT-01", "BH-01", "CPT-02", "SCPT-01", "CPT-03"],
                "Type": ["SCP", "RC", "SCP", "SCP", "SCP"],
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
        tests = pd.DataFrame({"Depth": [1.5, 3.0], "N": [12.0, 50.0]})
        results.write(
            _report(BOREHOLE, "Borehole_8.pdf", tests),
            "PDF",
            self.inputs.borehole_results,
        )
        ags = pd.DataFrame(
            {
                "Depth": ["1.5"],
                "ISPT_MAIN": ["12"],
                "ISPT_NVAL": ["12"],
                "ISPT_REP": [""],
            }
        )
        results.write(
            _report(BOREHOLE, "Borehole_8.ags", ags),
            "AGS",
            self.inputs.borehole_results,
        )
        pd.DataFrame(
            {"nzgd_id": [BOREHOLE], "AGS_file_name": ["Borehole_8.ags"], "source": ["WSTG_DPTH"], "raw_value": ["2.30"], "depth_m": [2.3], "usable": [True], "rejection_reason": [""], "adopted": [True], "adoption_basis": ["only usable reading"]}
        ).to_csv(self.inputs.groundwater_readings, index=False)  # fmt: skip
        pd.DataFrame(
            [(SEISMIC, "s.xlsx", "SCPT-01", 4, 1, "Vs (m/s)", "S", "point", 1, "accepted", "matched", "")],
            columns=pd.Index(
                ["nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "header", "wave_type", "depth_kind", "readings", "decision", "sounding_match", "source_note"]
            ),
        ).to_csv(self.inputs.velocity_columns, index=False)  # fmt: skip
        pd.DataFrame(
            [(SEISMIC, "s.xlsx", "SCPT-01", 4, 1, "S", "", "", "1.5", "180", "", "")],
            columns=pd.Index(
                ["nzgd_id", "file_name", "sheet_name", "column_number", "header_row", "wave_type", "top_depth_m", "bottom_depth_m", "depth_m", "velocity_m_per_s", "lower_bound_m_per_s", "upper_bound_m_per_s"]
            ),
        ).to_csv(self.inputs.velocity_readings, index=False)  # fmt: skip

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
            "profile": [row[0] for row in self.query("select velocity_profile_id from velocity_profile")],
        }  # fmt: skip


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def test_a_workspace_of_results_becomes_a_database(workspace: Workspace) -> None:
    summary = workspace.build()

    assert summary == assemble.Summary(
        records=4,
        soundings=2,
        boreholes=2,
        profiles=1,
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
    index["InvestigationId"] = ["NA", "None", "CPT-02", "nan", "CPT-03"]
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
        schema, "type_faults", lambda connection: [("cpt", "min_depth_m", "text", 1)]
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
    with pytest.raises(RegistryError, match="first build"):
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

    with pytest.raises(RegistryError, match="behind"):
        workspace.build("b3")

    workspace.registry.unlink()
    Registry.restore(workspace.registry, workspace.database)
    workspace.build("b3")
    assert workspace.query(
        "select source_sheet, cpt_id from cpt where source_sheet in ('CPT_03', 'CPT_04')"
        " order by 1"
    ) == [("CPT_03", third[0]), ("CPT_04", third[0] + 1)]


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


def test_a_build_refuses_to_number_afresh_beside_an_existing_database(
    workspace: Workspace,
) -> None:
    workspace.build("b1")
    workspace.registry.unlink()

    with pytest.raises(RegistryError, match="restore"):
        workspace.build("b2")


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
        ("cpt_sheets", "outcome", "cpt-traces"),
        ("cpt_sheets", "qc_factor", "cpt-traces"),
        ("sheet_values", "collapse_depth", "cpt-supplemental"),
        ("findings", "note", "cpt-supplemental"),
        ("groundwater_readings", "adoption_basis", "spt"),
        ("velocity_columns", "sounding_match", "velocity"),
        ("velocity_readings", "lower_bound_m_per_s", "velocity"),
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
