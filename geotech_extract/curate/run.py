"""Curate an as-extracted database: the passes in their order, then the database.

The passes are those of the old deduplication, in its order, with one that
is new (the readings of a borehole within a record):

1. the quality filter (a flat trace is rejected, a flat pore pressure is
   held empty);
2. the copies of a sounding within a record are folded into one;
3. records with identical soundings are merged, then records with
   near-identical ones;
4. the same two for borehole records;
5. the readings of a borehole that a record holds (its own and those of
   the records merged into it) become one borehole;
6. a sounding that lacks a value takes the one its record agrees on;
7. each velocity profile is kept once under the record that stands;
8. each dilatometer test is kept once under the record that stands.

No record is merged or left out for its velocity profiles or its
dilatometer tests: they follow their record.

Nothing is written until every pass has ended.
"""

import csv
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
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
from geotech_extract.fileio import atomic_path

CONFLICT_COLUMNS = ("record_id", "source_record_id", "column", "values")
"""The columns of the report of values that the sheets of a record state
differently."""

_LIKENESS = (
    "spatial_m",
    "date_days",
    "name_sim",
    "max_depth_diff_m",
    "trace_score",
    "overlap_containment",
)
"""What two records are compared by in the pass of near-identical readings."""


def _now() -> str:
    """Give the time now, in UTC, in the form of the database.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ``.
    """
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _report(path: Path, columns: Sequence[str], rows: Sequence[Mapping]) -> None:
    """Write a report beside the database.

    Parameters
    ----------
    path : Path
        The CSV file.
    columns : Sequence[str]
        Its columns.
    rows : Sequence[Mapping]
        Its rows, by column.
    """
    with atomic_path(path) as temporary, temporary.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)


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
        (``borehole_readings_apart.csv``), the values that the sheets of
        a record state differently (``value_conflicts.csv``), and what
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
        filter name a column that the readings do not have, or the
        database that was written does not pass its checks. A run that fails, in a pass or
        in the checks, leaves the database that was there and writes no
        report.
    """
    try:
        found = schema.identity(as_extracted)
    except schema.IdentityError as error:
        raise CurationError(str(error)) from error
    if found.role != shape.AS_EXTRACTED:
        raise CurationError(
            f"{as_extracted} is the {found.role} database of a build; curation "
            f"is made of the {shape.AS_EXTRACTED} database"
        )
    if found.schema_version != schema.SCHEMA_VERSION:
        raise CurationError(
            schema.of_another_version(as_extracted, found.schema_version)
        )
    try:
        quality.check(settings.get("quality_filter", {}))
    except ValueError as error:
        raise CurationError(str(error)) from error
    started = _now()
    near_settings = {
        **settings["near_identical"],
        "random_pair_sample_size": settings.get("calibration", {}).get(
            "random_pair_sample_size", 5000
        ),
    }
    not_merged: list[dict] = []
    apart: list[dict] = []
    conflicts: list[dict] = []
    compared: dict[str, dict[str, list]] = {CPT: {}, BOREHOLE: {}}
    connection = sqlite3.connect(f"{as_extracted.resolve().as_uri()}?mode=ro", uri=True)
    try:
        state = State(picture.read(connection))
        quality.apply(state, connection, settings.get("quality_filter", {}))
        print(
            f"quality filter: {len(state.rejected)} soundings rejected,"
            f" {len(state.rejected_records)} records left with nothing,"
            f" {len(state.emptied)} pore pressures held empty",
            flush=True,
        )
        readings = picture.Readings(connection, state.emptied)
        soundings.consolidate(state, readings, settings)
        print(f"within records: {len(state.folded)} soundings folded", flush=True)
        for kind, rules in (
            (CPT, None),
            (BOREHOLE, settings["identical"]["same_borehole"]),
        ):
            before = len(state.merged)
            identical.merge(state, readings, kind, rules, not_merged)
            identical_merges = len(state.merged) - before
            near.merge(state, readings, kind, near_settings, compared[kind])
            print(
                f"{kind} records merged: {identical_merges} for identical readings,"
                f" {len(state.merged) - before - identical_merges} for near-identical",
                flush=True,
            )
        before = len(state.folded)
        boreholes.consolidate(state, readings, apart)
        print(
            f"boreholes: {len(state.folded) - before} readings folded into the one"
            f" borehole of their record; {len(apart)} with tests that lie apart",
            flush=True,
        )
        values.record_wide(state, conflicts)
        profiles.consolidate(state)
        dilatometers.consolidate(state)
        # Records are not merged for these two kinds of test: what two
        # records hold alike stands twice, and the report says so.
        not_merged.extend(profiles.same_in_two_records(state))
        not_merged.extend(dilatometers.same_in_two_records(state))
    finally:
        connection.close()
    counts = write.write(
        database,
        as_extracted,
        state,
        {
            "started_at": started,
            "finished_at": _now(),
            "package_version": package_version,
            "git_commit": git_commit,
            "settings": canonical_json(settings),
        },
    )
    report_dir.mkdir(parents=True, exist_ok=True)
    _report(report_dir / "not_merged.csv", identical.NOT_MERGED_COLUMNS, not_merged)
    _report(report_dir / "borehole_readings_apart.csv", boreholes.APART_COLUMNS, apart)
    _report(report_dir / "value_conflicts.csv", CONFLICT_COLUMNS, conflicts)
    for kind, found in compared.items():
        _report(
            report_dir / f"near_identical_calibration_{kind}.csv",
            ("matched", *_LIKENESS),
            [
                {"matched": matched, **likeness}
                for matched, group in ((1, "positive"), (0, "negative"))
                for likeness in found.get(group, [])
            ],
        )
    print(
        f"{database.name}: {counts['record']} records, {counts['cpt']} soundings,"
        f" {counts['borehole']} boreholes, {counts['velocity_profile']} profiles,"
        f" {counts['dilatometer']} dilatometer tests",
        flush=True,
    )
    return counts
