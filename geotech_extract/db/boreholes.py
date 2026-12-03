"""Load the boreholes of the borehole stage into a database of the new shape.

Each result of the stage (what the AGS file of a record gives, what its PDF
gives) is one reading of a borehole: a row of ``borehole`` with its tests
and the layers of its log. Each test gets the one count a reader can use
and where it was refused (:func:`geotech_extract.borehole.counts.reconcile`),
beside what its file writes.
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.borehole import counts, results
from geotech_extract.borehole.results import BoreholeResult
from geotech_extract.db import shape
from geotech_extract.db.records import RecordRefs, record_of
from geotech_extract.db.registry import Reading, Registry


@dataclass(frozen=True)
class Loaded:
    """What the load of the boreholes gave.

    Attributes
    ----------
    ids : dict[tuple[int, str], int]
        The ``borehole_id`` of each reading, by the record's number and
        the kind of its file.
    tests_without_a_depth : int
        The tests that were left out because their file gives them no
        depth.
    layers_without_a_top : int
        The soil layers that were left out because their log gives them
        no top.
    results : tuple[BoreholeResult, ...]
        The results of the stage, of both kinds of file, in the order they
        were read: for the findings of the boreholes.
    efficiency_held : dict[tuple[int, str], float or None]
        The hammer efficiency each reading's row holds (the one figure of
        :func:`_one_figure`), by the record's number and the kind of file.
    """

    ids: dict[tuple[int, str], int]
    tests_without_a_depth: int
    layers_without_a_top: int
    results: tuple[BoreholeResult, ...]
    efficiency_held: dict[tuple[int, str], float | None]


def _one_figure(result: results.BoreholeResult) -> float | None:
    """Give the hammer efficiency that holds for a whole borehole.

    Parameters
    ----------
    result : BoreholeResult
        A reading of a borehole.

    Returns
    -------
    float or None
        The one figure its tests give, where they give figures and all
        the same; None where they give more than one (a borehole driven
        with two hammers); the figure of the file where no test has its
        own.
    """
    figures = {
        float(figure)
        for figure in result.tests["energy_ratio_percent"]
        if figure is not None and not pd.isna(figure)
    }
    if not figures:
        return result.hammer_efficiency_percent
    return figures.pop() if len(figures) == 1 else None


def _tests(result: results.BoreholeResult) -> tuple[list[tuple[Any, ...]], int]:
    """Make the rows of the tests of a reading.

    Parameters
    ----------
    result : BoreholeResult
        A reading of a borehole.

    Returns
    -------
    tuple[list[tuple[Any, ...]], int]
        The tests that have a depth, in order of depth, each without the
        borehole and its number: depth, N value, refusal, blows and
        penetration of the main drive, the three cells as written, and the
        hammer efficiency of the test. Then the number of tests left out
        for want of a depth.
    """
    rows = []
    without_a_depth = 0
    for test in result.tests.to_dict("records"):
        if test["depth_m"] is None or pd.isna(test["depth_m"]):
            without_a_depth += 1
            continue
        count = counts.reconcile(
            test["main"],
            test["nval"],
            test["reported_as_written"] or test["reported"],
            test["outcome"],
            test["main_drive_blows"],
        )
        blows = test["main_drive_blows"]
        rows.append(
            (
                float(test["depth_m"]),
                count.n_value,
                count.refusal,
                None if blows is None or pd.isna(blows) else int(blows),
                _number(test["main_drive_penetration_mm"]),
                # A PDF gives one count, which is what it writes.
                test["main_as_written"] if result.kind == "AGS" else test["main"],
                test["nval_as_written"],
                test["reported_as_written"],
                _number(test["energy_ratio_percent"]),
            )
        )
    rows.sort(key=lambda row: row[0])
    return rows, without_a_depth


def _number(value: object) -> float | None:
    """Give a cell as a number.

    Parameters
    ----------
    value : object
        A cell of a result file.

    Returns
    -------
    float or None
        The number; None for an empty cell.
    """
    return None if value is None or pd.isna(value) else float(value)  # ty: ignore[invalid-argument-type]


def load(
    connection: sqlite3.Connection,
    results_dir: Path,
    records: RecordRefs,
    registry: Registry,
    build_id: str,
) -> Loaded:
    """Write the boreholes of the borehole stage into a database.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection to a database of the new shape that holds the records.
        The caller commits.
    results_dir : Path
        The folder of the results of the stage, one file for each report.
    records : RecordRefs
        The ``record_id`` of each record and what the registry knows it by.
    registry : Registry
        The registry that numbers the readings. A reading is known by its
        record and the kind of its file, not by the file's name.
    build_id : str
        The id of the build.

    Returns
    -------
    Loaded
        The ``borehole_id`` of each reading, and what was left out.

    Raises
    ------
    KeyError
        If a result is of a record that ``records`` does not hold.
    """
    found = [
        result for kind in results.KINDS for result in results.read(results_dir, kind)
    ]
    for result in found:
        record_of(records, result.record, "a borehole result")
    ids = registry.number(
        [
            Reading(shape.BOREHOLE, records[result.record].known_by, (result.kind,))
            for result in found
        ],
        build_id,
    )
    without_a_depth = without_a_top = 0
    efficiency_held: dict[tuple[int, str], float | None] = {}
    for borehole_id, result in zip(ids, found, strict=True):
        efficiency = _one_figure(result)
        efficiency_held[result.record, result.kind] = efficiency
        tests, left_out = _tests(result)
        without_a_depth += left_out
        layers = [
            layer
            for layer in result.soil_layers.to_dict("records")
            if layer["top_depth_m"] is not None
        ]
        without_a_top += len(result.soil_layers) - len(layers)
        connection.execute(
            "INSERT INTO borehole (borehole_id, record_id, source_file,"
            " source_file_kind, spt_source_file, soil_source_file,"
            " hammer_efficiency_percent, measured_gwl_m, borehole_diameter_mm,"
            " casing_diameter_mm) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                borehole_id,
                records[result.record].record_id,
                result.source_file,
                result.kind,
                result.source_file if tests else None,
                result.source_file if layers else None,
                efficiency,
                result.measured_gwl_m,
                result.borehole_diameter_mm,
                result.casing_diameter_mm,
            ),
        )
        connection.executemany(
            "INSERT INTO spt_test (borehole_id, test_number, depth_m, n_value,"
            " refusal, main_drive_blows, main_drive_penetration_mm,"
            " main_as_written, nval_as_written, reported_as_written,"
            " hammer_efficiency_percent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(borehole_id, place, *test) for place, test in enumerate(tests, start=1)],
        )
        for place, layer in enumerate(layers, start=1):
            connection.execute(
                "INSERT INTO soil_layer (borehole_id, layer_number, top_depth_m,"
                " bottom_depth_m) VALUES (?, ?, ?, ?)",
                (
                    borehole_id,
                    place,
                    float(layer["top_depth_m"]),
                    _number(layer["bottom_depth_m"]),
                ),
            )
            connection.executemany(
                "INSERT INTO soil_layer_type (borehole_id, layer_number, soil_type)"
                " VALUES (?, ?, ?)",
                [
                    (borehole_id, place, soil_type)
                    for soil_type in sorted(
                        {name.lower() for name in layer["soil_types"]}
                    )
                ],
            )
        connection.executemany(
            "INSERT INTO density_layer (borehole_id, layer_number, top_depth_m,"
            " bottom_depth_m, density_term) VALUES (?, ?, ?, ?, ?)",
            [
                (
                    borehole_id,
                    place,
                    float(stretch["top_depth_m"]),
                    _number(stretch["bottom_depth_m"]),
                    stretch["density_term"],
                )
                for place, stretch in enumerate(
                    result.density_layers.to_dict("records"), start=1
                )
            ],
        )
    return Loaded(
        {
            (result.record, result.kind): borehole_id
            for borehole_id, result in zip(ids, found, strict=True)
        },
        without_a_depth,
        without_a_top,
        tuple(found),
        efficiency_held,
    )
