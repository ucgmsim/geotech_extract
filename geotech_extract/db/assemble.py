"""Build the as-extracted database of the new shape from the results of the stages.

The database holds every reading of every file, before curation: each
record that has data, each trace, each reading of a borehole, each velocity
profile, and every value found beside a test. It is built whole under a
temporary name and takes its place only when it is complete and has passed
its own checks; the registry of ids is written after that, so a build that
fails leaves both as they were.
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from geotech_extract.borehole import results
from geotech_extract.db import (
    boreholes,
    findings,
    records,
    schema,
    shape,
    soundings,
    velocities,
)
from geotech_extract.db.registry import Registry, RegistryError
from geotech_extract.fileio import atomic_path


@dataclass(frozen=True)
class Inputs:
    """The result files a database is built from.

    Attributes
    ----------
    record_index : Path
        The record index.
    trace_dir : Path
        The folder of the CPT stage's files of traces, one for each record.
    cpt_sheets : Path
        The CPT stage's report of the sheets.
    sheet_values : Path
        The file of the values each sheet gives beside its trace.
    findings : Path
        The report of every finding of the reader of those values.
    borehole_results : Path
        The folder of the borehole stage's results, one file for each
        report.
    groundwater_readings : Path
        The borehole stage's report of the water readings of AGS files.
    velocity_columns : Path
        The velocity stage's report of velocity columns.
    velocity_readings : Path
        The readings of the accepted velocity profiles.
    """

    record_index: Path
    trace_dir: Path
    cpt_sheets: Path
    sheet_values: Path
    findings: Path
    borehole_results: Path
    groundwater_readings: Path
    velocity_columns: Path
    velocity_readings: Path


@dataclass(frozen=True)
class Summary:
    """What a build put into the database.

    Attributes
    ----------
    records : int
        The records that have a row.
    soundings : int
        The traces.
    boreholes : int
        The readings of boreholes.
    profiles : int
        The velocity profiles.
    findings : int
        The findings.
    retired : int
        The ids of earlier builds that this build does not hold.
    tests_without_a_depth : int
        The SPT tests left out because their file gives them no depth.
    layers_without_a_top : int
        The soil layers left out because their log gives them no top.
    """

    records: int
    soundings: int
    boreholes: int
    profiles: int
    findings: int
    retired: int
    tests_without_a_depth: int
    layers_without_a_top: int


class BuildError(RuntimeError):
    """Raised when a database that was built does not pass its own checks."""


def _numbers(path: Path) -> set[int]:
    """Read the numbers of the records a result file has rows of.

    Parameters
    ----------
    path : Path
        A CSV file of a stage with the column ``nzgd_id``.

    Returns
    -------
    set[int]
        The numbers.
    """
    column = pd.read_csv(path, usecols=["nzgd_id"], dtype=str, keep_default_na=False)
    return {int(float(number)) for number in column["nzgd_id"] if number}


def records_with_data(inputs: Inputs) -> set[int]:
    """Find the records of which a file gave data.

    Parameters
    ----------
    inputs : Inputs
        The result files.

    Returns
    -------
    set[int]
        The numbers, in their source, of the records that have a file of
        traces, a borehole result, an accepted velocity profile, or a
        finding.
    """
    found = {int(path.stem) for path in inputs.trace_dir.glob("*.parquet")}
    found |= {
        int(path.stem)
        for kind in results.KINDS
        for path in (inputs.borehole_results / kind.lower()).glob("*.json")
    }
    found |= _numbers(inputs.findings) | _numbers(inputs.groundwater_readings)
    columns = pd.read_csv(inputs.velocity_columns, dtype=str, keep_default_na=False)
    accepted = columns[columns["decision"] == "accepted"]["nzgd_id"]
    return found | {int(float(number)) for number in accepted if number}


def build(
    database: Path,
    registry_path: Path,
    inputs: Inputs,
    build: schema.BuildInfo,
    source: str,
) -> Summary:
    """Build the as-extracted database.

    Parameters
    ----------
    database : Path
        Where the database goes. One that is there is replaced, whole,
        when the new one is complete.
    registry_path : Path
        The file of the registry of ids.
    inputs : Inputs
        The result files of the stages.
    build : BuildInfo
        What the database says about how it was built.
    source : str
        The name of the source of the record index.

    Returns
    -------
    Summary
        What the build put into the database.

    Raises
    ------
    RegistryError
        If a database is there and the registry is not: numbering afresh
        would give every reading another id.
    BuildError
        If the database that was built holds a value of another type than
        its column declares, or a row that names a row that does not
        exist. The database that was there stays.
    KeyError
        If a result is of a record that the index does not hold.
    """
    if database.exists() and not registry_path.exists():
        raise RegistryError(
            f"a database is at {database} and no registry of ids at "
            f"{registry_path}: a build would number every reading afresh. "
            "Make the registry again from the database first "
            "(geotech_extract.db.registry.Registry.restore)"
        )
    registry = Registry(registry_path)
    index = pd.read_csv(inputs.record_index, low_memory=False)
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        schema.create(temporary, shape.AS_EXTRACTED, build)
        connection = sqlite3.connect(temporary)
        try:
            # The file is new and takes its place only when complete, so
            # nothing is lost by writing it without a journal.
            connection.execute("PRAGMA journal_mode = OFF")
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                refs = records.load(
                    connection,
                    index,
                    records_with_data(inputs),
                    registry,
                    build.build_id,
                    source,
                )
                cpt_ids = soundings.load(
                    connection,
                    inputs.trace_dir,
                    inputs.cpt_sheets,
                    inputs.sheet_values,
                    refs,
                    registry,
                    build.build_id,
                )
                holes = boreholes.load(
                    connection, inputs.borehole_results, refs, registry, build.build_id
                )
                profiles = velocities.load(
                    connection,
                    inputs.velocity_columns,
                    inputs.velocity_readings,
                    refs,
                    registry,
                    build.build_id,
                )
                found = findings.load_cpt(connection, inputs.findings, refs, cpt_ids)
                found += findings.load_borehole(
                    connection,
                    inputs.groundwater_readings,
                    (
                        result
                        for kind in results.KINDS
                        for result in results.read(inputs.borehole_results, kind)
                    ),
                    refs,
                    holes.ids,
                )
                retired = registry.retired(build.build_id)
                connection.executemany(
                    "INSERT INTO retired_id (kind, id, record_id, was,"
                    " last_build_id, reason) VALUES (?, ?, ?, ?, ?, ?)",
                    retired,
                )
                registry.copy_into(connection)
            faults = schema.type_faults(connection)
            orphans = connection.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            connection.close()
        if faults or orphans:
            raise BuildError(
                "the database that was built does not hold to its shape: "
                f"columns of another type {faults[:10]}; rows that name a row "
                f"that does not exist {orphans[:10]}"
            )
    registry.commit()
    return Summary(
        records=len(refs),
        soundings=len(cpt_ids),
        boreholes=len(holes.ids),
        profiles=profiles,
        findings=found,
        retired=len(retired),
        tests_without_a_depth=holes.tests_without_a_depth,
        layers_without_a_top=holes.layers_without_a_top,
    )
