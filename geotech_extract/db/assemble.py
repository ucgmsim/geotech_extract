"""Build the as-extracted database from the results of the stages.

The database holds every reading of every file, before curation: each
record that has data, each trace, each reading of a borehole, each velocity
profile, each dilatometer test, and every value found beside a test. It is
built whole under a temporary name and takes its place only when it is
complete and has passed its own checks, so a build that fails leaves the
database and the registry of ids as they were. The registry is written just
before the database takes its place: should the build die between the two,
the registry is ahead of the database (it knows ids of a database that
never came), never behind it, and no id is given twice.

Where it sits in a run: ``gex build-db`` calls :func:`build` through
:func:`geotech_extract.pipeline.build_databases`, which first calls
:func:`refuse_to_number`, unless the registry is a file of 0 bytes: another
command may be beginning it, so it is judged only when :func:`build` reads
it, under the registry's lock. :func:`build` reads the registry of ids
(:mod:`geotech_extract.db.registry`), checks it against the database that
is there, and calls one loader for each part of the database, in the order
below.

When you would change it: to add a kind of test or a new result file to
the build. ``docs/methods/the-ids.md`` says why the refusals about the
registry are as they are.

Be careful: the order of the loaders sets the numbers of the findings
(``finding_id``), so keep it. Keep ``registry.commit()`` before the
database takes its place. The words of the refusals here are safeguards:
read them before you change them. ``pipeline.build_databases`` adds to some
of them the command that cures them, and ``docs/tasks/run-a-sync-and-a-build.md``
quotes their first words in its headings.

The details follow. To find where a table of ``as_extracted.db`` is
written, look here:

- ``build_info``, ``data_dictionary``, ``vocabulary``: made with the empty
  tables (:func:`geotech_extract.db.schema.create`);
- ``record``: :func:`geotech_extract.db.records.load`;
- ``cpt``, ``cpt_reading``, ``cpt_trace_source``:
  :func:`geotech_extract.db.soundings.load`;
- ``borehole``, ``spt_test``, ``soil_layer``, ``soil_layer_type``,
  ``density_layer``: :func:`geotech_extract.db.boreholes.load`;
- ``velocity_profile``, ``velocity_reading``:
  :func:`geotech_extract.db.velocities.load`;
- ``dilatometer``, ``dilatometer_reading``:
  :func:`geotech_extract.db.dilatometers.load`;
- ``finding``, ``value_source``: :func:`geotech_extract.db.findings.load_cpt`,
  then ``load_borehole``, then ``load_dilatometer``;
- ``retired_id``: here, from the registry (``Registry.retired``);
- ``id_registry``: a copy of the registry of ids (``Registry.copy_into``);
- ``curation_run``, ``merged_record``, ``merged_test``, ``rejected_test``,
  ``rejected_record``, ``emptied_channel``: empty here; curation fills these
  six in ``curated.db`` (:func:`geotech_extract.curate.write.write`).
"""

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from pyarrow import parquet

from geotech_extract.borehole import results
from geotech_extract.cells import whole_number_text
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
from geotech_extract.db.records import RecordRefs
from geotech_extract.db.registry import Registry, RegistryError, Standing
from geotech_extract.fileio import atomic_path
from geotech_extract.files.records import read_index
from geotech_extract.inputs import columns_of, refusing_a_damaged_file, run_again
from geotech_extract.result_files import ACCEPTED, FINDING_COLUMNS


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


class RegistryDisagreesError(RegistryError):
    """Raised when the registry and a database disagree, and no remedy is safe."""


class RestorableRegistryError(RegistryError):
    """Raised where making the registry again from a database may mend it.

    The registry is missing, or behind the database: the registry made again
    from the as-extracted database of the last build made with it is one
    remedy.
    """


class NoRegistryYetError(RestorableRegistryError):
    """Raised when there is no registry and no database, and no first build was asked for.

    Of the refusals of the registry, it alone may mean the first build that
    gives ids with this registry.
    """


def _numbers(path: Path, kind: str) -> set[int]:
    """Read the numbers of the records a result file has rows of.

    Parameters
    ----------
    path : Path
        A CSV file of a stage with the column ``nzgd_id``.
    kind : str
        The stage that writes it, as ``gex extract --only`` names it.

    Returns
    -------
    set[int]
        The numbers.

    Raises
    ------
    InputError
        If the file is damaged (:func:`refusing_a_damaged_file`).
    """
    with refusing_a_damaged_file(path, run_again(kind)):
        column = pd.read_csv(  # ty: ignore[no-matching-overload]
            path, usecols=["nzgd_id"], dtype=str, keep_default_na=False
        )
    return {int(whole_number_text(number)) for number in column["nzgd_id"] if number}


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

    Raises
    ------
    InputError
        If a CSV file that it reads is damaged
        (:func:`refusing_a_damaged_file`).
    """
    found = {int(path.stem) for path in inputs.trace_dir.glob("*.parquet")}
    found |= {
        int(path.stem)
        for kind in results.KINDS
        for path in (inputs.borehole_results / kind.lower()).glob("*.json")
    }
    found |= _numbers(inputs.findings, "cpt")
    found |= _numbers(inputs.groundwater_readings, "spt")
    found |= _numbers(inputs.dilatometer_tests, dilatometers.KIND)
    found |= _numbers(inputs.dilatometer_findings, dilatometers.KIND)
    with refusing_a_damaged_file(inputs.velocity_columns, run_again("velocity")):
        columns = pd.read_csv(inputs.velocity_columns, dtype=str, keep_default_na=False)
    accepted = columns[columns["decision"] == ACCEPTED]["nzgd_id"]
    return found | {int(whole_number_text(number)) for number in accepted if number}


# One in twenty. The limit was set by hand in commit 6aa8ccc (26 November
# 2026): when so many readings go at once, the results are likely
# incomplete, or the key of the readings changed. No study of the share is
# recorded. The README and the glossary (*mass retirement*) state it.
MOST_RETIRED_SHARE = 0.05
"""The share of the ids of a kind that one build may retire unasked."""


def refuse_results_of_an_earlier_version(inputs: Inputs) -> None:
    """Refuse a CSV file of a stage that is too old to build from.

    :func:`build` calls this first, before a database is begun, so that a
    workspace whose results are of before is refused at once, with the
    command that makes them again. Each file is asked for the columns that
    its loader asks for when it comes to the file, and no others:

    - the CPT stage's report of the sheets and its file of the values of
      each sheet, which :func:`geotech_extract.db.soundings.load` reads only
      after every file of traces;
    - the CPT stage's findings and the borehole stage's water readings,
      whose ``nzgd_id`` :func:`records_with_data` reads before their loaders
      do;
    - the files of the velocity and the dilatometer stage: the velocity
      stage did not always say what kind of file gave a profile, and there
      was not always a dilatometer stage.

    Parameters
    ----------
    inputs : Inputs
        The result files.

    Raises
    ------
    InputError
        If one of these files lacks a column that the build reads.
    """
    for path, needed, kind in (
        (inputs.cpt_sheets, soundings.OF_THE_REPORT_OF_SHEETS, "cpt"),
        (inputs.sheet_values, soundings.OF_THE_VALUES_OF_SHEETS, "cpt"),
        (inputs.findings, FINDING_COLUMNS, "cpt"),
        (inputs.groundwater_readings, findings.OF_A_WATER_READING, "spt"),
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


def refuse_first_results_of_an_earlier_version(inputs: Inputs) -> None:
    """Refuse a borehole result or a file of traces that is too old to build from.

    :func:`build` calls this before a database is begun, after
    :func:`refuse_results_of_an_earlier_version`. The loaders refuse such a
    file too, but only when they come to it: a borehole result only after
    every file of traces has been read, minutes into a build of the real
    data. Here the first result of each kind of borehole file is read, and
    the names of the columns of the first file of traces, so a stage that
    was not run again since it changed is refused at once. A later file
    that lacks what the first has is still refused by its loader. A folder
    that holds no result, or is not there, is not refused.

    Parameters
    ----------
    inputs : Inputs
        The result files.

    Raises
    ------
    InputError
        If the first borehole result of a kind lacks a field, or a row of it
        lacks a column, or it is not a whole result
        (:func:`geotech_extract.borehole.results.read`); or if the first
        file of traces lacks a column that is read
        (:func:`geotech_extract.db.soundings.refuse_a_file_of_traces_that_lacks_a_column`),
        or is not a whole parquet file.
    """
    for kind in results.KINDS:
        # Reading the first result refuses it as the loader would.
        next(results.read(inputs.borehole_results, kind), None)
    first = min(
        inputs.trace_dir.glob("*.parquet"),
        key=lambda found: int(found.stem),
        default=None,
    )
    if first is not None:
        # The names of the columns, without the rows.
        with refusing_a_damaged_file(first, run_again("cpt")):
            names = parquet.read_schema(first).names
        soundings.refuse_a_file_of_traces_that_lacks_a_column(first, names)


_LOST = (
    "the registry is lost, or the configuration names the wrong place (read "
    "The registry of ids is missing, in docs/tasks/run-a-sync-and-a-build.md)"
)
_REMEDY = (
    "The registry is made again from the as-extracted database of the last "
    "build made with it, which is this one unless a build in another workspace "
    "came after it"
)
_NOTHING_SAFE = (
    "Nothing safe can be advised: a build with this registry could give ids of "
    "the database to other readings, and a registry made again from this "
    "database would lack the ids given since. The registry and the databases "
    "built with it have to be looked at by hand."
)


def refuse_to_number(database: Path, registry_path: Path, first_build: bool) -> None:
    """Refuse a build that cannot give ids safely, by a check of which files exist.

    This check looks only at whether the registry and the database are
    there: it does not open the registry. The build makes the same check
    again when it reads the registry.

    Parameters
    ----------
    database : Path
        Where the database goes.
    registry_path : Path
        The file of the registry of ids.
    first_build : bool
        Whether the caller says that this is the first build that gives ids
        with this registry: no build has given an id with it yet.

    Raises
    ------
    NoRegistryYetError
        If there is neither a registry nor a database, and this is not said
        to be the first build.
    RestorableRegistryError
        If a database is there without a registry (the words say to make the
        registry again from the database of the last build made with it).
    RegistryError
        If there is a registry and this is said to be the first build.
    """
    if not registry_path.exists():
        if database.exists():
            raise RestorableRegistryError(
                f"a database is at {database} and no registry of ids at "
                f"{registry_path}: a build would number every reading afresh. "
                f"Stop, and tell the person who looks after the data: {_LOST}. "
                f"{_REMEDY}"
            )
        if not first_build:
            raise NoRegistryYetError(
                f"no registry of ids is at {registry_path}: a build would number "
                "every record and reading afresh, and the ids of every earlier "
                "database would mean something else. If a registry was ever "
                "made for these data, stop and tell the person who looks after "
                f"the data: {_LOST}"
            )
    elif first_build:
        raise RegistryError(
            f"a registry of ids is at {registry_path}: this is not the first build"
        )


def _disagreement(registry_path: Path, database: Path, standing: Standing) -> str:
    """Word the refusal of a registry that disagrees with a database.

    The remedy of a workspace whose results are older than a rename since
    is given only where every id the two disagree in has the signature of
    that case (``Standing.renamed_and_name_given_again``) and the registry
    lacks no id of the database: an id it lacks shows that it does not hold
    the database's build. Elsewhere, following it could give a reading of
    the database a second id, or an id to two readings. Where it is given,
    it is given on the one condition the code cannot check: that the
    registry was never lost, put back, copied or made again from a database
    since the database was built.

    Parameters
    ----------
    registry_path : Path
        The file of the registry of ids.
    database : Path
        The database it disagrees with.
    standing : Standing
        How the registry stands to the database; some ids disagree.

    Returns
    -------
    str
        The words: the ids, by kind and number, and either the remedy of
        that case alone, or that the two have to be looked at by hand and
        no command is named.
    """
    count = len(standing.disagreeing)
    known = (
        f"the registry of ids at {registry_path} disagrees with the database at "
        f"{database} in {count} {'id' if count == 1 else 'ids'} (the first: "
        f"{standing.disagreeing[:5]}): "
    )
    if not standing.behind and set(standing.disagreeing) == set(
        standing.renamed_and_name_given_again
    ):
        return (
            f"{known}for each, a later build made with the registry, here or in "
            "another workspace that shares it, renamed the database's reading and "
            "gave its old name to a new reading: this workspace's results are "
            "older than the source files of that build. Only if this registry is "
            "the one every build of this data has used, never lost, put back, "
            "copied or made again from a database since this database was "
            "built: extract again from the source files as they are now, and set "
            f"the database at {database} aside before building, as it is older "
            "than the registry. Whoever cannot say so takes no step and looks at "
            "the ids above by hand."
        )
    return (
        f"{known}the registry gives each to another reading than the database "
        "does, or knows the database's reading by another id: an id may already "
        "mean two things, or a build would make it so. No command is named, as "
        "none is safe: the registry and the databases built with it have to be "
        "looked at by hand."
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
        Whether the caller says that this is the first build that gives ids
        with this registry: no build has given an id with it yet.

    Returns
    -------
    Registry
        The registry.

    Raises
    ------
    RegistryError
        If there is no registry and this is not said to be the first
        build; if there is one and it is said to be; if a database is
        there without a registry; if the registry is behind the database
        that is there (:meth:`Registry.standing`), and ahead of it in
        nothing. A registry ahead of the database is the one to number
        with: a later build, here or in another workspace, numbered with
        it.
    RegistryDisagreesError
        If the registry disagrees with the database, or is behind it and
        ahead of it at once: no remedy is safe.
    """
    refuse_to_number(database, registry_path, first_build)
    registry = Registry(registry_path)
    if database.exists():
        standing = registry.standing(database)
        if standing.disagreeing:
            raise RegistryDisagreesError(
                _disagreement(registry_path, database, standing)
            )
        if standing.behind and standing.ahead:
            raise RegistryDisagreesError(
                f"the registry of ids at {registry_path} is behind the database at "
                f"{database} in {len(standing.behind)} ids (the first: "
                f"{standing.behind[:5]}) and ahead of it in {len(standing.ahead)} "
                f"(the first: {standing.ahead[:5]}): it was put back from before "
                "the database's build and numbered with since, or the two are of "
                f"builds that the other does not know. {_NOTHING_SAFE}"
            )
        if standing.behind:
            raise RestorableRegistryError(
                f"the registry of ids at {registry_path} is behind the database at "
                f"{database}: it does not hold {len(standing.behind)} of the "
                f"database's ids as the database does (the first: "
                f"{standing.behind[:5]}), so a build would give them to other "
                f"readings: an earlier file of the registry was put back. {_REMEDY}"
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
        Whether this is the first build that gives ids with this registry,
        which begins it. Every later build needs that registry.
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
        earlier version of its stage, cut short, or of a record that the
        index does not hold. A CSV file of a stage, the first borehole
        result of each kind and the first file of traces are looked at
        before a database is begun; a later borehole result or file of
        traces when its loader comes to it.
    """
    refuse_results_of_an_earlier_version(inputs)
    refuse_first_results_of_an_earlier_version(inputs)
    registry = _registry(database, registry_path, first_build)
    index = read_index(inputs.record_index, empty_only=True)
    database.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(database) as temporary:
        schema.create(temporary, shape.AS_EXTRACTED, build)
        connection = schema.open_new(temporary)
        try:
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
                    holes.results,
                    refs,
                    holes.ids,
                    holes.efficiency_held,
                )
                # Last, so that a finding of a sounding or of a borehole has
                # the number it had before there were dilatometer tests.
                found += findings.load_dilatometer(
                    connection, inputs.dilatometer_findings, refs, tests
                )
                _refuse_a_mass_retirement(registry, build.build_id, most_retired_share)
                retired = registry.retired(build.build_id)
                connection.executemany(
                    schema.insert_sql("retired_id"),
                    retired,
                )
                registry.copy_into(connection)
            faults, orphans = schema.shape_faults(connection)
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
