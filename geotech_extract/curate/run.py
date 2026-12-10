"""Curate an as-extracted database: the passes in their order, then the database.

Curation makes the database with one row for each physical test. It reads
``as_extracted.db``, runs the passes listed below in this order, and writes
``curated.db`` and the reports of ``reports/curation/``. Each pass decides
on what the passes before it left, so the order of the passes is part of
the result.

Where it sits in a run: ``gex curate`` calls :func:`curate` (through
:func:`geotech_extract.pipeline.curate`). :func:`_run_the_passes` reads the
picture of the database (``picture.read``) into one ``State`` and calls
each pass in turn, from ``quality.apply`` to ``dilatometers.consolidate``;
each records its decisions in the state. :func:`curate` then has
``write.write`` write the database, and writes the reports itself.

When you would change it: to add a pass, or to move one; a rule within a
pass is changed in the file of that pass. Read docs/methods/curation.md
first: it says why each rule is the way it is. docs/changing-the-code.md
("A rule of curation") says what to run after.

Be careful: nothing is written until every pass has ended. Then the
database and the reports are written under temporary names, and put in
place together: all of them, or none (:func:`_written_together`). The
functions that do this (``_written_together``, ``_put_in_place``,
``_keep_aside``) make sure that a run that fails leaves what was there
before; ``tests/curate/test_run.py`` pins it. The columns of
``value_conflicts.csv`` (``CONFLICT_COLUMNS``) are named in the README and
in section 9 of docs/tasks/trace-a-value.md: change them together.

The details follow. The passes, in their order:

1. the quality filter (a flat trace is rejected, a flat pore pressure is
   held empty);
2. each sheet's predrill depth is chosen again by the trace, where the
   sheet states more than one
   (:func:`geotech_extract.curate.values.predrill_by_the_trace`);
3. the copies of a sounding within a record are folded into one; the
   sounding that stands takes the values chosen among its copies
   (:func:`geotech_extract.curate.values.of_the_cluster`);
4. records with identical soundings are merged, then records with
   near-identical ones; a sounding that stands takes a value from its copy
   in the merged record only where it has none
   (:func:`geotech_extract.curate.values.fill_from`);
5. the same two merges for borehole records;
6. the readings of a borehole that a record holds (its own and those of
   the records merged into it) become one borehole;
7. a sounding that lacks a value takes the one that copies of it standing
   beside it agree on, or, in a record of one sounding, the record's sheets
   of values; never one of another sounding
   (:func:`geotech_extract.curate.values.record_wide`);
8. each velocity profile is kept once under the record that stands;
9. each dilatometer test is kept once under the record that stands.

No record is merged or left out for its velocity profiles or its
dilatometer tests: they follow their record.
"""

import csv
import os
import secrets
import shutil
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from geotech_extract.config import canonical_json
from geotech_extract.curate import (
    boreholes,
    dilatometers,
    identical,
    near,
    picture,
    profiles,
    quality,
    soundings,
    values,
    write,
)
from geotech_extract.curate.state import BOREHOLE, CPT, State
from geotech_extract.curate.write import CurationError
from geotech_extract.db import schema, shape
from geotech_extract.fileio import atomic_path, flush_folder, leftovers_of
from geotech_extract.logs import say
from geotech_extract.provenance import utc_now
from geotech_extract.sql import connect_read_only

CONFLICT_COLUMNS = (
    "record_id",
    "source_record_id",
    "column",
    "values",
    "cpt_id",
    "sheets",
    "kept",
    "why",
)
"""The columns of the report of values that copies of a sounding, or the
sheets of a record, state differently: the record, the column of ``cpt``,
the distinct values, the sounding (empty for the sheets of a record), each
value with the sheet that states it, the value kept (empty where none is
given) and why."""

_LIKENESS = (
    "spatial_m",
    "date_days",
    "name_sim",
    "max_depth_diff_m",
    "trace_score",
    "overlap_containment",
)
"""What two records are compared by in the pass of near-identical readings."""


def _report(path: Path, columns: Sequence[str], rows: Sequence[Mapping]) -> None:
    """Write a report beside the database, in UTF-8.

    Parameters
    ----------
    path : Path
        The CSV file.
    columns : Sequence[str]
        Its columns.
    rows : Sequence[Mapping]
        Its rows, by column.
    """
    with (
        atomic_path(path) as temporary,
        temporary.open("w", encoding="utf-8", newline="") as file,
    ):
        writer = csv.DictWriter(file, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)


def _keep_aside(final: Path, aside: Path) -> None:
    """Give a file a second name, and keep its first name too.

    Parameters
    ----------
    final : Path
        The file.
    aside : Path
        The second name.

    Notes
    -----
    The second name is a second link to the same file where the folder's
    file system allows one, else a copy. The first name keeps the whole
    file until a new file takes its place.
    """
    try:
        os.link(final, aside)
    except OSError:
        shutil.copy2(final, aside)


def _put_in_place(written: Mapping[Path, Path], token: str) -> None:
    """Give each file that was written its name, all of them or none.

    Parameters
    ----------
    written : Mapping[Path, Path]
        For each file to put in place, the file written under a temporary
        name in its folder.
    token : str
        The word in the names of this run's temporary files: 16 random
        hexadecimal characters, made by :func:`_written_together`. While
        the new files are put in place, each old file that a new one
        replaces is kept under the name ``<its name>.<token>.old``.

    Raises
    ------
    CurationError
        If something other than a file has the name of one of them: nothing
        is replaced.
    OSError
        If one cannot be put in place: those put in place before it are
        taken back, and the files they replaced have their names again.

    Notes
    -----
    Each file a new one replaces is kept aside under a second name
    (:func:`_keep_aside`) before the new one takes its name in one step, so
    that the name never stands empty: a reader finds the old file or the
    new one, whole.
    """
    for final in written:
        if final.exists() and not final.is_file():
            raise CurationError(
                f"{final} is not a file, and the {final.name} of this run cannot "
                "take its place: nothing of the run replaced what was there"
            )
    aside: dict[Path, Path] = {}
    placed: list[Path] = []
    try:
        for final, temporary in written.items():
            if final.exists():
                aside[final] = final.with_name(f"{final.name}.{token}.old")
                _keep_aside(final, aside[final])
            os.replace(temporary, final)
            placed.append(final)
    except OSError:
        for final in reversed(placed):
            if final in aside:
                os.replace(aside[final], final)
            else:
                final.unlink(missing_ok=True)
        for kept in aside.values():
            kept.unlink(missing_ok=True)
        raise
    for kept in aside.values():
        kept.unlink()
    for folder in {final.parent for final in written}:
        flush_folder(folder)


@contextmanager
def _written_together(
    finals: Sequence[Path],
) -> Generator[dict[Path, Path], None, None]:
    """Write files under temporary names, and put them in place together.

    Parameters
    ----------
    finals : Sequence[Path]
        The files.

    Yields
    ------
    dict[Path, Path]
        For each file, the temporary path in its folder to write it to.
        When the block ends without an error, every file takes its name
        (:func:`_put_in_place`); if the block raises, none does, and what
        was there stays.
    """
    token = secrets.token_hex(8)
    temporary = {
        final: final.with_name(f"{final.name}.{token}.part") for final in finals
    }
    try:
        yield temporary
        _put_in_place(temporary, token)
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)


def _report_paths(report_dir: Path) -> dict[str, Path]:
    """Name the reports that a run of curation writes beside the database.

    Each report is named once, here: the removal of what a killed run left
    and the writing at the end both take the names from this list.

    Parameters
    ----------
    report_dir : Path
        The folder of the reports.

    Returns
    -------
    dict[str, Path]
        The path of each report: ``not merged``, ``apart`` and
        ``conflicts``; and, under the kind of test it is of (``cpt``,
        ``borehole``), the report of what the pass of near-identical
        readings compared.
    """
    return {
        "not merged": report_dir / "not_merged.csv",
        "apart": report_dir / "borehole_readings_apart.csv",
        "conflicts": report_dir / "value_conflicts.csv",
        CPT: report_dir / f"near_identical_calibration_{CPT}.csv",
        BOREHOLE: report_dir / f"near_identical_calibration_{BOREHOLE}.csv",
    }


def _remove_leftovers(finals: Sequence[Path]) -> None:
    """Remove what a run that was killed left beside the files a run writes.

    Parameters
    ----------
    finals : Sequence[Path]
        The files a run writes: the database and the reports. What a killed
        run left beside each is named by
        :func:`geotech_extract.fileio.leftovers_of`.
    """
    for final in finals:
        for path in leftovers_of(final):
            path.unlink(missing_ok=True)


def _run_the_passes(
    as_extracted: Path, settings: Mapping[str, Any]
) -> tuple[State, list[dict], list[dict], dict[str, dict[str, list]]]:
    """Run the passes of curation, in their order, on an as-extracted database.

    The passes are listed at the top of this module. Nothing is written
    here: the database is only read.

    Parameters
    ----------
    as_extracted : Path
        The as-extracted database.
    settings : Mapping[str, Any]
        The settings of curation (``parameters.curation`` of a
        configuration).

    Returns
    -------
    state : State
        What the passes left: which tests stand, and every decision.
    not_merged : list[dict]
        The rows of ``not_merged.csv``: readings that are the same, not merged.
    apart : list[dict]
        The rows of ``borehole_readings_apart.csv``.
    compared : dict[str, dict[str, list]]
        By kind of test: the pairs that the near-identical pass matched, and not.
    """
    # 5000 is the default of random_pair_sample_size in
    # resources/defaults.toml ([parameters.curation.calibration]), repeated
    # here for settings without that section (near.merge repeats it too).
    # It came with the code taken from nzgd (901eba4); no study of it is
    # recorded.
    near_settings = {
        **settings["near_identical"],
        "random_pair_sample_size": settings.get("calibration", {}).get(
            "random_pair_sample_size", 5000
        ),
    }
    not_merged: list[dict] = []
    apart: list[dict] = []
    compared: dict[str, dict[str, list]] = {CPT: {}, BOREHOLE: {}}
    connection = connect_read_only(as_extracted)
    try:
        state = State(picture.read(connection))
        # Pass 1: the quality filter.
        quality.apply(state, connection, settings.get("quality_filter", {}))
        say(
            f"quality filter: {len(state.rejected)} soundings rejected,"
            f" {len(state.rejected_records)} records left with nothing,"
            f" {len(state.emptied)} pore pressures held empty"
        )
        readings = picture.Readings(connection, state.emptied)
        # Pass 2: the predrill depth of each sheet, chosen again by the trace.
        values.predrill_by_the_trace(
            state,
            picture.findings_of_sheets(connection, shape.PREDRILL_DEPTH),
            readings.trace,
        )
        # Pass 3: the copies of a sounding within a record are folded into
        # one. It calls values.of_the_cluster for the values of the sounding
        # that stands.
        soundings.consolidate(state, readings, settings)
        say(f"within records: {len(state.folded)} soundings folded")
        # Passes 4 and 5: records merged for identical, then near-identical
        # readings; soundings first, then boreholes. For soundings, both
        # merges call values.fill_from (through identical.apply).
        for kind, rules in (
            (CPT, None),
            (BOREHOLE, settings["identical"]["same_borehole"]),
        ):
            before = len(state.merged)
            identical.merge(state, readings, kind, rules, not_merged)
            identical_merges = len(state.merged) - before
            near.merge(state, readings, kind, near_settings, compared[kind])
            say(
                f"{kind} records merged: {identical_merges} for identical readings,"
                f" {len(state.merged) - before - identical_merges} for near-identical"
            )
        # Pass 6: the readings of a borehole within a record become one.
        before = len(state.folded)
        boreholes.consolidate(state, readings, apart)
        say(
            f"boreholes: {len(state.folded) - before} readings folded into the one"
            f" borehole of their record; {len(apart)} with tests that lie apart"
        )
        # Pass 7: a sounding that lacks a value takes the one its copies agree
        # on, or, in a record of one sounding, the record's sheets of values.
        score_max = settings["near_identical"]["trace_score_max"]
        step = settings["near_identical"]["trace_resample_step_m"]

        def copies_of(traced: Sequence[picture.Sheet]) -> list[list[picture.Sheet]]:
            """Put the soundings of a record into clusters of copies of one sounding.

            Soundings alone: no sheet of values is weighed with one here.

            Parameters
            ----------
            traced : Sequence[picture.Sheet]
                The sheets of a record that gave a trace.

            Returns
            -------
            list[list[picture.Sheet]]
                The clusters (:func:`geotech_extract.curate.soundings.clusters`).
            """
            return soundings.clusters(traced, readings, score_max, step, {})

        values.record_wide(state, copies_of)
        # Passes 8 and 9: each velocity profile and each dilatometer test is
        # kept once.
        profiles.consolidate(state)
        dilatometers.consolidate(state)
        # Records are not merged for these two kinds of test: what two
        # records hold alike stands twice, and the report says so.
        not_merged.extend(profiles.same_in_two_records(state))
        not_merged.extend(dilatometers.same_in_two_records(state))
    finally:
        connection.close()
    return state, not_merged, apart, compared


def _calibration_rows(found: Mapping[str, list]) -> list[dict]:
    """Make the rows of the report of what the pass of near-identical readings compared.

    Parameters
    ----------
    found : Mapping[str, list]
        What the pass compared for one kind of test: under ``positive``,
        the likeness of each pair of records that matched; under
        ``negative``, that of pairs that did not.

    Returns
    -------
    list[dict]
        A row for each pair, those that matched first: ``matched`` (1 or
        0), then the columns of ``_LIKENESS``.
    """
    rows = []
    for matched, group in ((1, "positive"), (0, "negative")):
        for likeness in found.get(group, []):
            rows.append({"matched": matched, **likeness})
    return rows


def curate(
    as_extracted: Path,
    database: Path,
    report_dir: Path,
    settings: Mapping[str, Any],
    package_version: str,
    git_commit: str,
) -> dict[str, int]:
    """Make the curated database of an as-extracted database.

    Parameters
    ----------
    as_extracted : Path
        The as-extracted database. It is read, never changed.
    database : Path
        Where the curated database goes. One that is there is replaced
        when the new one is complete and has passed its checks.
    report_dir : Path
        The folder of the reports of what no table holds: the readings
        that are the same and not merged (``not_merged.csv``: boreholes
        that a rule keeps apart, and the velocity profiles and dilatometer
        tests that two records hold alike, for which no record is merged), the
        readings of one borehole whose tests lie apart
        (``borehole_readings_apart.csv``), the values that copies of a
        sounding, or the sheets of a record, state differently, with the
        one kept and why (``value_conflicts.csv``), and what
        the pass of near-identical readings compared
        (``near_identical_calibration_<kind>.csv``).
    settings : Mapping[str, Any]
        The settings of curation (``parameters.curation`` of a
        configuration). They are recorded whole with the run.
    package_version : str
        The version of the package that runs.
    git_commit : str
        Its commit.

    Returns
    -------
    dict[str, int]
        The number of rows written to each table.

    Raises
    ------
    CurationError
        If ``as_extracted`` is not the as-extracted database of a build
        made with this version of the shape, the settings of the quality
        filter name a column that the readings do not have, the
        database that was written does not pass its checks, or something
        other than a file has the name of the database or of a report.
        A run that fails with an error, in a pass, in the checks or while
        it writes the database or a report (a full disk), leaves the
        database and the reports that were there, and nothing of its own:
        the database and the reports are written under temporary names
        first and put in place together. A run that is killed while they
        are put in place can leave the new database beside reports of the
        run before; what a killed run leaves under its temporary names goes
        with the next run, which removes it at its start.
    """
    schema.require(
        as_extracted,
        shape.AS_EXTRACTED,
        needed_for=f"curation is made of the {shape.AS_EXTRACTED} database",
        error=CurationError,
    )
    try:
        quality.check(settings.get("quality_filter", {}))
    except ValueError as error:
        raise CurationError(str(error)) from error
    report_path = _report_paths(report_dir)
    _remove_leftovers((database, *report_path.values()))
    started = utc_now()
    state, not_merged, apart, compared = _run_the_passes(as_extracted, settings)
    reports: dict[Path, tuple[Sequence[str], Sequence[Mapping]]] = {
        report_path["not merged"]: (identical.NOT_MERGED_COLUMNS, not_merged),
        report_path["apart"]: (boreholes.APART_COLUMNS, apart),
        report_path["conflicts"]: (
            CONFLICT_COLUMNS,
            values.standing_rows(state, state.conflicts),
        ),
    }
    for kind, found in compared.items():
        reports[report_path[kind]] = (("matched", *_LIKENESS), _calibration_rows(found))
    with _written_together([database, *reports]) as temporary:
        counts = write.write(
            temporary[database],
            as_extracted,
            state,
            {
                "started_at": started,
                "finished_at": utc_now(),
                "package_version": package_version,
                "git_commit": git_commit,
                "settings": canonical_json(settings),
            },
        )
        report_dir.mkdir(parents=True, exist_ok=True)
        for path, (columns, rows) in reports.items():
            _report(temporary[path], columns, rows)
    say(
        f"{database.name}: {counts['record']} records, {counts['cpt']} soundings,"
        f" {counts['borehole']} boreholes, {counts['velocity_profile']} profiles,"
        f" {counts['dilatometer']} dilatometer tests"
    )
    return counts
