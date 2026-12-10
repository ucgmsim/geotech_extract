"""Make small as-extracted databases, and pictures of them, for the tests of curation."""

import sqlite3
from pathlib import Path

import numpy as np

from geotech_extract.curate.picture import (
    VALUE_COLUMNS,
    Dilatometer,
    Hole,
    Picture,
    Profile,
    Readings,
    Record,
    Sheet,
    read,
)
from geotech_extract.curate.state import State
from geotech_extract.curate.values import _row
from geotech_extract.db import schema, shape

BUILD = schema.BuildInfo(
    "b1", "0.9.0", "abc1234", "2026-11-26T01:02:03Z", "index.csv sha256:0", "{}"
)


class Extracted:
    """An as-extracted database that a test fills row by row.

    Records are numbered from 10,000,001, soundings from 20,000,001,
    boreholes from 30,000,001, profiles from 40,000,001 and dilatometer
    tests from 50,000,001 in the order they are added, unless an id is
    given.
    """

    def __init__(self, folder: Path) -> None:
        self.path = folder / "as_extracted.db"
        schema.create(self.path, shape.AS_EXTRACTED, BUILD)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("pragma foreign_keys = on")
        self._next = {"record": 10_000_001, "cpt": 20_000_001, "borehole": 30_000_001,
                      "velocity_profile": 40_000_001, "dilatometer": 50_000_001,
                      "finding": 1}  # fmt: skip

    def _id(self, kind: str, given: int | None) -> int:
        number = self._next[kind] if given is None else given
        self._next[kind] = max(self._next[kind], number + 1)
        return number

    def record(
        self,
        number: int,
        name: str | None = "CPT-01",
        latitude: float = -43.5,
        longitude: float = 172.6,
        day: str | None = "2017-04-28",
        source_type: str = "SCP",
        record_id: int | None = None,
    ) -> int:
        record_id = self._id("record", record_id)
        self.connection.execute(
            "insert into record (record_id, source, source_record_id, source_type,"
            " investigation_name, latitude, longitude, position_origin,"
            " investigation_date, source_created_at, source_status) values"
            " (?, 'nzgd', ?, ?, ?, ?, ?, 'listed latitude and longitude', ?,"
            " '2019-03-01T10:00:00Z', 'listed')",
            (record_id, str(number), source_type, name, latitude, longitude, day),
        )
        return record_id

    def sounding(
        self,
        record_id: int,
        file: str,
        sheet: str | None,
        readings: list[tuple],
        origin: str = "file of the investigation",
        cpt_id: int | None = None,
        **values: object,
    ) -> int:
        """Add a sounding; a reading is (depth, qc, fs, u2), in the order given."""
        cpt_id = self._id("cpt", cpt_id)
        depths = [reading[0] for reading in readings]
        columns = ", ".join(values)
        self.connection.execute(
            "insert into cpt (cpt_id, record_id, source_file, source_sheet,"
            " trace_origin, min_depth_m, max_depth_m, reading_count"
            + (f", {columns}" if values else "")
            + ") values (?, ?, ?, ?, ?, ?, ?, ?"
            + ", ?" * len(values)
            + ")",
            (cpt_id, record_id, file, sheet, origin, min(depths), max(depths),
             len(readings), *values.values()),
        )  # fmt: skip
        self.connection.executemany(
            "insert into cpt_reading (cpt_id, reading_number, depth_m, qc_mpa, fs_mpa,"
            " u2_mpa) values (?, ?, ?, ?, ?, ?)",
            [(cpt_id, at, *reading) for at, reading in enumerate(readings, start=1)],
        )
        self.connection.execute(
            "insert into cpt_trace_source (cpt_id, qc_header_as_written) values (?, 'qc')",
            (cpt_id,),
        )
        return cpt_id

    def finding(
        self,
        record_id: int,
        file: str,
        sheet: str | None,
        quantity: str,
        value: float | None,
        kind: str,
        written: str | None = None,
        test_kind: str = "cpt",
        label: str = "label",
    ) -> int:
        finding_id = self._id("finding", None)
        self.connection.execute(
            "insert into finding (finding_id, record_id, test_kind, source_file,"
            " source_sheet, label_row, label_column, quantity, value, kind,"
            " label_as_written, value_as_written) values (?, ?, ?, ?, ?, ?, 0, ?, ?, ?,"
            " ?, ?)",
            (finding_id, record_id, test_kind, file, sheet, finding_id, quantity,
             value, kind, label, written if written is not None else
             (None if value is None else str(value))),
        )  # fmt: skip
        return finding_id

    def borehole(
        self,
        record_id: int,
        kind: str,
        tests: list[tuple] = (),  # ty: ignore[invalid-parameter-default]
        layers: list[tuple] = (),  # ty: ignore[invalid-parameter-default]
        density: list[tuple] = (),  # ty: ignore[invalid-parameter-default]
        efficiency: float | None = None,
        level: float | None = None,
        file: str | None = None,
        borehole_id: int | None = None,
    ) -> int:
        """Add a reading of a borehole.

        A test is (depth, main as written[, nval as written[, reported as
        written[, refusal]]]); a layer (top, bottom, soil types); a density
        stretch (top, bottom, term). A refused test has no N value.
        """
        borehole_id = self._id("borehole", borehole_id)
        file = file or f"Borehole_{record_id}.{kind.lower()}"
        self.connection.execute(
            "insert into borehole (borehole_id, record_id, source_file,"
            " source_file_kind, spt_source_file, soil_source_file,"
            " hammer_efficiency_percent, measured_gwl_m) values (?, ?, ?, ?, ?, ?, ?, ?)",
            (borehole_id, record_id, file, kind, file if tests else None,
             file if layers else None, efficiency, level),
        )  # fmt: skip
        for at, test in enumerate(tests, start=1):
            depth, main, nval, reported, refusal = (*test, None, None, None)[:5]
            count = (
                int(main)
                if main is not None and str(main).isdigit() and refusal is None
                else None
            )
            self.connection.execute(
                "insert into spt_test (borehole_id, test_number, depth_m, n_value,"
                " main_as_written, nval_as_written, reported_as_written, refusal)"
                " values (?, ?, ?, ?, ?, ?, ?, ?)",
                (borehole_id, at, depth, count, None if main is None else str(main),
                 nval, reported, refusal),
            )  # fmt: skip
        for at, (top, bottom, soils) in enumerate(layers, start=1):
            self.connection.execute(
                "insert into soil_layer (borehole_id, layer_number, top_depth_m,"
                " bottom_depth_m) values (?, ?, ?, ?)",
                (borehole_id, at, top, bottom),
            )
            self.connection.executemany(
                "insert into soil_layer_type (borehole_id, layer_number, soil_type)"
                " values (?, ?, ?)",
                [(borehole_id, at, soil) for soil in soils],
            )
        self.connection.executemany(
            "insert into density_layer (borehole_id, layer_number, top_depth_m,"
            " bottom_depth_m, density_term) values (?, ?, ?, ?, ?)",
            [
                (borehole_id, at, *stretch)
                for at, stretch in enumerate(density, start=1)
            ],
        )
        return borehole_id

    def profile(
        self,
        record_id: int,
        file: str,
        readings: list[tuple],
        sheet: str | None = "S",
        wave: str = "S",
        profile_id: int | None = None,
        source_kind: str = "file of the investigation",
        location: str | None = None,
    ) -> int:
        """Add a velocity profile; a reading is (depth, velocity)."""
        profile_id = self._id("velocity_profile", profile_id)
        self.connection.execute(
            "insert into velocity_profile (velocity_profile_id, record_id, wave_type,"
            " depth_kind, sounding_match, source_file, source_sheet, source_column,"
            " source_location, source_kind) values (?, ?, ?, 'point', 'only', ?, ?,"
            " 'Vs', ?, ?)",
            (profile_id, record_id, wave, file, sheet, location, source_kind),
        )
        self.connection.executemany(
            "insert into velocity_reading (velocity_profile_id, reading_number,"
            " depth_m, velocity_m_per_s) values (?, ?, ?, ?)",
            [
                (profile_id, at, *reading)
                for at, reading in enumerate(readings, start=1)
            ],
        )
        return profile_id

    def dilatometer(
        self,
        record_id: int,
        file: str,
        readings: list[tuple],
        sheet: str | None = "DMT Data",
        name: str | None = None,
        push: str | None = None,
        source_kind: str = "file of the investigation",
        dilatometer_id: int | None = None,
        **values: object,
    ) -> int:
        """Add a dilatometer test; a reading is (depth, A, B, C, p0, p1, p2)."""
        dilatometer_id = self._id("dilatometer", dilatometer_id)
        columns = "".join(f", {column}" for column in values)
        self.connection.execute(
            "insert into dilatometer (dilatometer_id, record_id, sounding_match,"
            f" source_file, source_sheet, test_name, push, source_kind{columns})"
            " values (?, ?, 'only', ?, ?, ?, ?, ?" + ", ?" * len(values) + ")",
            (dilatometer_id, record_id, file, sheet, name, push, source_kind,
             *values.values()),
        )  # fmt: skip
        self.connection.executemany(
            "insert into dilatometer_reading (dilatometer_id, reading_number,"
            " depth_m, a_kpa, b_kpa, c_kpa, p0_kpa, p1_kpa, p2_kpa)"
            " values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (dilatometer_id, at, *reading)
                for at, reading in enumerate(readings, start=1)
            ],
        )
        return dilatometer_id

    def link(self, test_kind: str, test_id: int, finding_id: int) -> None:
        """Say that a finding gave a value of a test."""
        self.connection.execute(
            "insert into value_source (test_kind, test_id, finding_id, quantity)"
            " select ?, ?, finding_id, quantity from finding where finding_id = ?",
            (test_kind, test_id, finding_id),
        )

    def picture(self) -> Picture:
        self.connection.commit()
        return read(self.connection)

    def readings(self, emptied: dict | None = None) -> Readings:
        self.connection.commit()
        return Readings(self.connection, emptied or {})


def trace(
    depths: list[float], factor: float = 1.0, u: float | None = 0.1
) -> list[tuple]:
    """Readings of a sounding at the depths: (depth, qc, fs, u2)."""
    return [
        (depth, factor * (1.0 + depth), 0.01 * (1.0 + depth), None if u is None else u * depth)
        for depth in depths
    ]  # fmt: skip


DEPTHS = [round(0.1 * step, 2) for step in range(1, 41)]
"""Forty depths, from 0.1 m to 4.0 m."""


def written_finer(resolution: float) -> list[float]:
    """Values of a channel at the forty ``DEPTHS``, finer than an export that rounds
    them to ``resolution`` writes them.

    Each lies 0.48 of a ``resolution`` below or above one of ten whole multiples
    of it (1 to 10), by turns: ten distinct values on a grid of 0.04 of a
    ``resolution``, which round to ten, so that both copies have a resolution
    (``traces.resolution``) and differ by less than half the coarser.
    """
    return [
        round(resolution * (1 + step % 10 + 0.48 * (-1) ** (step + 1)), 6)
        for step in range(len(DEPTHS))
    ]


def a_record(
    record_id: int,
    number: int | None = None,
    name: str | None = "CPT-01",
    latitude: float | None = -43.5,
    longitude: float | None = 172.6,
    day: str | None = "2017-04-28",
    filled: int = 9,
) -> Record:
    """A record made by hand; its number in the source is its id less 10,000,000."""
    number = record_id - 10_000_000 if number is None else number
    return Record(
        record_id, "nzgd", str(number), name, latitude, longitude, day, filled
    )


def a_sheet(
    record_id: int,
    file: str,
    sheet: str | None = "Data",
    cpt_id: int | None = None,
    origin: str = "file of the investigation",
    **values: object,
) -> Sheet:
    """A sheet made by hand: with a trace if it has a ``cpt_id``."""
    held = dict.fromkeys(VALUE_COLUMNS) | values
    return Sheet(
        record_id, file, sheet, cpt_id, None if cpt_id is None else origin, held
    )


def a_hole(
    borehole_id: int,
    record_id: int,
    kind: str = "AGS",
    tests: int = 2,
    layers: int = 1,
    density: int = 0,
    efficiency: float | None = None,
    level: float | None = None,
    diameter: float | None = None,
    casing: float | None = None,
) -> Hole:
    file = f"Borehole_{record_id - 10_000_000}.{kind.lower()}"
    return Hole(
        borehole_id, record_id, kind, file, tests, layers, density, efficiency,
        level, diameter, casing,
    )  # fmt: skip


def a_profile(
    profile_id: int,
    record_id: int,
    file: str = "s.xlsx",
    readings: tuple[tuple, ...] = ((1.5, 180.0),),
    sheet: str | None = "S",
    column: str | None = "Vs",
    source_kind: str = "file of the investigation",
) -> Profile:
    return Profile(
        profile_id, record_id, "S", "point", file, sheet, readings, column, source_kind
    )


def a_dilatometer(
    dilatometer_id: int,
    record_id: int,
    file: str = "d.xlsx",
    readings: tuple[tuple, ...] = ((0.2, 120.0, 310.0, None, 125.0, 270.0, None),),
    sheet: str | None = "DMT Data",
    source_kind: str = "file of the investigation",
    name: str | None = None,
    push: str | None = None,
) -> Dilatometer:
    """A dilatometer test made by hand; a reading is (depth, A, B, C, p0, p1, p2)."""
    return Dilatometer(
        dilatometer_id, record_id, file, sheet, readings, source_kind, name, push
    )


def a_picture(
    records: list[Record],
    sheets: list[Sheet] = (),  # ty: ignore[invalid-parameter-default]
    holes: list[Hole] = (),  # ty: ignore[invalid-parameter-default]
    profiles: list[Profile] = (),  # ty: ignore[invalid-parameter-default]
    dilatometers: list[Dilatometer] = (),  # ty: ignore[invalid-parameter-default]
) -> Picture:
    """A picture made by hand, in the order given."""
    return Picture(
        {record.record_id: record for record in records},
        tuple(sheets),
        tuple(holes),
        tuple(profiles),
        tuple(dilatometers),
    )


class Traces(Readings):
    """Readings made by hand: the trace of each sounding, and the tests of each hole."""

    def __init__(
        self,
        traces: dict[int, list[tuple]] | None = None,
        tests: dict[int, list[tuple]] | None = None,
    ) -> None:
        self._hand = {
            cpt_id: np.array(sorted(rows, key=lambda row: row[0]), dtype=float)
            for cpt_id, rows in (traces or {}).items()
        }
        self._hand_tests = tests or {}

    def trace(self, cpt_id: int) -> np.ndarray:
        return self._hand[cpt_id]

    def tests(self, borehole_id: int) -> list[tuple]:
        """The tests given, each with no refusal where it names none."""
        return sorted(
            ((*test, None)[:5] for test in self._hand_tests[borehole_id]),
            key=lambda test: test[0],
        )


def rows_as_decided(state: State) -> list[dict]:
    """The row of the report of each value that sheets state differently, as it
    was decided (before ``values.standing_rows`` names what stands at the end)."""
    return [_row(state, decided) for decided in state.conflicts]
