"""Build the as-extracted database of the new shape from the results of the stages.

The database holds every reading of every file, before curation: each
record that has data, each trace, each reading of a borehole, each velocity
profile, each dilatometer test, and every value found beside a test. It is
built whole under a temporary name and takes its place only when it is
complete and has passed its own checks, so a build that fails leaves the
database and the registry of ids as they were. The registry is written just
before the database takes its place: should the build die between the two,
the registry is ahead of the database (it knows ids of a database that
never came), never behind it, and no id is given twice.
"""

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from geotech_extract.borehole import results
from geotech_extract.db import (
    boreholes,
    dilatometers,
    findings,
    records,
    schema,
    shape,
    soundings,
    velocities,
)
from geotech_extract.db.registry import Registry, RegistryError
from geotech_extract.db.soundings import RecordRefs
from geotech_extract.fileio import atomic_path
from geotech_extract.inputs import columns_of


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
    dilatometer_tests : Path
        The dilatometer stage's file of tests.
    dilatometer_readings : Path
        The readings of those tests.
    dilatometer_findings : Path
        The values the dilatometer stage found beside its tests.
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
    dilatometer_tests: Path
    dilatometer_readings: Path
    dilatometer_findings: Path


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
    dilatometers : int
        The dilatometer tests.
    findings : int
        The findings.
    retired : int
        The ids of earlier builds that this build does not hold.
    tests_without_a_depth : int
        The SPT tests left out because their file gives them no depth.
    layers_without_a_top : int
        The soil layers left out because their log gives them no top.
    refs : RecordRefs
        The records that have a row, by their number in the source: the
        ``record_id`` of each and what the registry knows it by. For the
        other database of the build (the site context).
    """

    records: int
    soundings: int
    boreholes: int
    profiles: int
    dilatometers: int
    findings: int
    retired: int
    tests_without_a_depth: int
    layers_without_a_top: int
    refs: RecordRefs = field(default_factory=dict, repr=False, compare=False)


class BuildError(RuntimeError):
    """Raised when a database that was built does not pass its own checks."""


class MassRetirementError(BuildError):
    """Raised when a build would retire a large share of the ids of a kind."""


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
    column = pd.read_csv(  # ty: ignore[no-matching-overload]
        path, usecols=["nzgd_id"], dtype=str, keep_default_na=False
    )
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
        traces, a borehole result, an accepted velocity profile, a
        dilatometer test, or a finding.
    """
    found = {int(path.stem) for path in inputs.trace_dir.glob("*.parquet")}
    found |= {
        int(path.stem)
        for kind in results.KINDS
        for path in (inputs.borehole_results / kind.lower()).glob("*.json")
    }
    found |= _numbers(inputs.findings) | _numbers(inputs.groundwater_readings)
    found |= _numbers(inputs.dilatometer_tests) | _numbers(inputs.dilatometer_findings)
    columns = pd.read_csv(inputs.velocity_columns, dtype=str, keep_default_na=False)
    accepted = columns[columns["decision"] == "accepted"]["nzgd_id"]
    return found | {int(float(number)) for number in accepted if number}


MOST_RETIRED_SHARE = 0.05
"""The share of the ids of a kind that one build may retire unasked."""


def refuse_results_of_an_earlier_version(inputs: Inputs) -> None:
    """Refuse the results that a stage wrote before it wrote what a build reads.

    The velocity stage did not always say what kind of file gave a profile,
    and there was not always a dilatometer stage. A workspace whose results
    are of before is refused here, before a database is begun, with the
    command that makes them again.

    Parameters
    ----------
    inputs : Inputs
        The result files.

    Raises
    ------
    InputError
        If a file of the velocity or the dilatometer stage lacks a column
        that the build reads.
    """
    for path, needed, kind in (
        (inputs.velocity_columns, velocities.OF_A_PROFILE, "velocity"),
        (inputs.velocity_readings, velocities.OF_A_READING, "velocity"),
        (inputs.dilatometer_tests, dilatometers.OF_A_TEST, dilatometers.KIND),
        (inputs.dilatometer_readings, dilatometers.OF_A_READING, dilatometers.KIND),
        (
            inputs.dilatometer_findings,
            findings.OF_A_DILATOMETER_FINDING,
            dilatometers.KIND,
        ),
    ):
        columns_of(path, needed, kind)


def read_index(path: Path) -> pd.DataFrame:
    """Read the record index as a build reads it.

    Parameters
    ----------
    path : Path
        The record index.

    Returns
    -------
    pd.DataFrame
        Its rows. Only an empty cell is nothing: an investigation may be
        named "NA".
    """
    return pd.read_csv(path, low_memory=False, keep_default_na=False, na_values=[""])


_REMEDY = (
    "Make the registry again from the database "
    "(geotech_extract.db.registry.Registry.restore)"
)


def refuse_to_number(database: Path, registry_path: Path, first_build: bool) -> None:
    """Refuse a build that cannot number, as it can be told without the registry.

    Only whether the two files are there is looked at: the registry is not
    opened. A build is checked so again when it reads the registry.

    Parameters
    ----------
    database : Path
        Where the database goes.
    registry_path : Path
        The file of the registry of ids.
    first_build : bool
        Whether the caller says that no build has given an id yet.

    Raises
    ------
    RegistryError
        If there is no registry and this is not said to be the first
        build; if there is one and it is said to be; if a database is
        there without a registry.
    """
    if not registry_path.exists():
        if database.exists():
            raise RegistryError(
                f"a database is at {database} and no registry of ids at "
                f"{registry_path}: a build would number every reading afresh. "
                f"{_REMEDY}"
            )
        if not first_build:
            raise RegistryError(
                f"no registry of ids is at {registry_path}: a build would number "
                "every record and reading afresh, and the ids of every earlier "
                "database would mean something else. Put the registry of the "
                "last build there (its file id_registry.db, in the state/ "
                "folder of its workspace or of the source under source.root, "
                "or one made again from its as_extracted.db), or say that this "
                "is the first build"
            )
    elif first_build:
        raise RegistryError(
            f"a registry of ids is at {registry_path}: this is not the first build"
        )


def _registry(database: Path, registry_path: Path, first_build: bool) -> Registry:
    """Read the registry a build numbers with, or refuse to number.

    Parameters
    ----------
    database : Path
        Where the database goes.
    registry_path : Path
        The file of the registry of ids.
    first_build : bool
        Whether the caller says that no build has given an id yet.

    Returns
    -------
    Registry
        The registry.

    Raises
    ------
    RegistryError
        If there is no registry and this is not said to be the first
        build; if there is one and it is said to be; if a database is
        there without a registry; if the registry does not hold what the
        database that is there holds.
    """
    refuse_to_number(database, registry_path, first_build)
    registry = Registry(registry_path)
    if database.exists():
        lacking = registry.lacking(database)
        if lacking:
            raise RegistryError(
                f"the registry of ids at {registry_path} is behind the database at "
                f"{database}: it does not hold {len(lacking)} of the database's ids "
                f"as the database does (the first: {lacking[:5]}), so a build would "
                f"give them to other readings. {_REMEDY}"
            )
    return registry


def _refuse_a_mass_retirement(
    registry: Registry, build_id: str, most_retired_share: float | None
) -> None:
    """Stop a build that lets go of a large share of the ids of a kind.

    Parameters
    ----------
    registry : Registry
        The registry, when every reading of the build is numbered.
    build_id : str
        The id of the build.
    most_retired_share : float or None
        The largest share of the ids of a kind, among those the last build
        held, that this build may fail to hold. None allows any.

    Raises
    ------
    BuildError
        If a kind loses a larger share.
    """
    if most_retired_share is None:
        return
    for kind, (gone, held) in sorted(registry.newly_retired(build_id).items()):
        if gone > most_retired_share * held:
            raise MassRetirementError(
                f"this build would retire {gone} of the {held} ids of kind {kind} "
                f"that the last build held, more than {most_retired_share:.0%}: the "
                "results of a stage are not whole, or what a reading is known by "
                "has changed. If the readings are truly gone, build again and "
                "allow it"
            )


def build(
    database: Path,
    registry_path: Path,
    inputs: Inputs,
    build: schema.BuildInfo,
    source: str,
    first_build: bool = False,
    most_retired_share: float | None = MOST_RETIRED_SHARE,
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
    first_build : bool, optional
        Whether this is the first build ever, which begins the registry.
        Every later build needs the registry of the build before it.
    most_retired_share : float or None, optional
        The largest share of the ids of a kind, among those the last build
        held, that this build may retire. None allows any.

    Returns
    -------
    Summary
        What the build put into the database.

    Raises
    ------
    RegistryError
        If the build cannot number without giving a reading another id
        than it had, or an id to another reading: there is no registry
        and this is not the first build; a registry is there and this is
        said to be the first; the registry does not hold what the
        database that is there holds.
    BuildError
        If the database that was built holds a value of another type than
        its column declares, or a row that names a row that does not
        exist; or if the build would retire more than
        ``most_retired_share`` of the ids of a kind. The database that
        was there stays, and the registry.
    InputError
        If a result is one that the build cannot use: written by an
        earlier version of its stage (for the velocity and the dilatometer
        stage this is found before a database is begun), cut short, or of
        a record that the index does not hold.
    """
    refuse_results_of_an_earlier_version(inputs)
    registry = _registry(database, registry_path, first_build)
    index = read_index(inputs.record_index)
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
                tests = dilatometers.load(
                    connection,
                    inputs.dilatometer_tests,
                    inputs.dilatometer_readings,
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
                # Last, so that a finding of a sounding or of a borehole has
                # the number it had before there were dilatometer tests.
                found += findings.load_dilatometer(
                    connection, inputs.dilatometer_findings, refs, tests
                )
                _refuse_a_mass_retirement(registry, build.build_id, most_retired_share)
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
        # Before the database takes its place, so that the registry is
        # never behind a database.
        registry.commit()
    return Summary(
        records=len(refs),
        soundings=len(cpt_ids),
        boreholes=len(holes.ids),
        profiles=profiles,
        dilatometers=len(tests),
        findings=found,
        retired=len(retired),
        tests_without_a_depth=holes.tests_without_a_depth,
        layers_without_a_top=holes.layers_without_a_top,
        refs=refs,
    )
