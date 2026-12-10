"""Estimate the Vs30 of every sounding and every borehole of a curated database.

The run reads the curated database in pieces of some hundreds of tests, each
piece in a worker process of its own with its own connections that cannot
write, estimates each test of the piece (``estimate``), and gives the rows to
``store.write`` as they come, in order of id whatever order the workers finish
in: the soundings first, then every borehole that has at least one SPT test.
The readings of a piece are read in a few queries, never one a test and
never the whole table at once.

Where it sits in a run: ``gex vs30`` calls :func:`run` through
``pipeline.vs30``. It checks the databases with ``read.open_database``.
Each worker of ``pools.worker_pool`` reads its piece with
:func:`soundings_of` or :func:`boreholes_of`, and gives each test to
``estimate.estimates_of_a_sounding`` or ``estimate.estimates_of_a_borehole``.
``store.write`` writes the rows. Then the run prints how many tests were
estimated, the outcomes, and the count of each reason.

When you would change it: when an estimate needs another value of the
curated database (:func:`soundings_of`, :func:`boreholes_of`), or the lines
it prints should say more. The rules of an estimate are in ``estimate.py``
and the modules it calls.

Be careful: the rows reach the file in order of id, whatever order the
workers finish in, and ``tests/vs30/test_run.py`` holds that. The curated
database and the site context are only read. Where the limits on a
profile's start and gaps withhold estimates, the run says how many and how
to compute them all the same: the author asked that every run say so
(docs/methods/vs30.md, rule 5).

The details follow. Where a sounding's water was not met is tied to the
sounding by rule: the database records it by file, not by sounding. A
sounding takes it when it has no measured and no assumed level, its file
(the same record and ``source_file``) has a groundwater finding of kind
``not encountered`` and no groundwater finding that gives a level, and
either that finding is on the sounding's own sheet or the sounding is the
only one of the database read from that file.
"""

import collections
import contextlib
import functools
import itertools
import math
import multiprocessing.pool
import os
import sqlite3
import textwrap
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from tqdm import tqdm

from geotech_extract import read
from geotech_extract.config import load_defaults
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.db import schema, shape
from geotech_extract.db.soundings import as_stored
from geotech_extract.logs import say
from geotech_extract.parameters import Vs30Parameters, vs30_parameters
from geotech_extract.pools import worker_pool
from geotech_extract.sql import connect_read_only, placeholders
from geotech_extract.vs30 import store
from geotech_extract.vs30.estimate import (
    BOREHOLE,
    CPT,
    ESTIMATED,
    FAILED,
    NOT_ELIGIBLE,
    Borehole,
    Estimate,
    InputRow,
    Sounding,
    estimates_of_a_borehole,
    estimates_of_a_sounding,
    limit_as_set,
    reason_of_a_deep_start,
    reason_of_a_wide_gap,
    withheld_by_the_limits,
)
from geotech_extract.vs30.inputs import SptTest
from geotech_extract.vs30.spt import Layer

_TESTS_A_PIECE = 200
"""How many soundings or boreholes a worker estimates at a time."""

_IDS_A_QUERY = 500
"""How many ids one query of ``soundings_of`` or ``boreholes_of`` names."""

_WATER_MODEL = "nlm_2025_gwl"
"""The model of ``shape.MODELS`` whose depth of the water is the model's rung."""

# A groundwater finding of these kinds gives a level; of the others
# (``not encountered``, ``not given``, ``refused``) it gives none.
_KINDS_THAT_GIVE_A_LEVEL = frozenset(labels.LEVEL_KINDS + labels.ASSUMED_KINDS)

# A main drive whose blows are counted over less than this did not end.
_WHOLE_MAIN_DRIVE_MM = 300.0
STOPPED_SHORT = "main drive stopped short"
"""The refusal a test whose main drive stopped short is given (see ``boreholes_of``)."""

# The readings of a sounding that has none.
_NO_READINGS = (np.empty(0),) * 4

_NOUN = {CPT: "sounding", BOREHOLE: "borehole"}
_NOUNS = {CPT: "soundings", BOREHOLE: "boreholes"}

_Estimated = tuple[InputRow, tuple[Estimate, ...]]
"""A test's row of inputs and its estimates."""


@dataclass(frozen=True)
class _Piece:
    """Some tests of one kind, which one worker estimates.

    Attributes
    ----------
    kind : str
        ``cpt`` or ``borehole``.
    ids : tuple[int, ...]
        The ids of the tests, in order.
    """

    kind: str
    ids: tuple[int, ...]


class _InStep:
    """One stream of tests made into the two streams ``store.write`` takes.

    ``store.write`` takes the row of inputs of a test when it meets the
    test's first estimate; each stream takes a test from the source when it
    has nothing waiting, and leaves the other's part of it to wait, so that
    no more than a test or two is held.

    Parameters
    ----------
    tests : Iterator[_Estimated]
        The row of inputs and the estimates of each test.
    """

    def __init__(self, tests: Iterator[_Estimated]) -> None:
        self._tests = tests
        self._inputs: collections.deque[InputRow] = collections.deque()
        self._estimates: collections.deque[tuple[str, int, Estimate]] = (
            collections.deque()
        )

    def _take(self) -> bool:
        """Take the next test from the source.

        Returns
        -------
        bool
            Whether there was one.
        """
        test = next(self._tests, None)
        if test is None:
            return False
        row, estimates = test
        self._inputs.append(row)
        self._estimates.extend(
            (row.test_kind, row.test_id, estimate) for estimate in estimates
        )
        return True

    def inputs(self) -> Iterator[InputRow]:
        """Give the row of inputs of each test.

        Yields
        ------
        InputRow
            Each row, in the order of the source.
        """
        while self._inputs or self._take():
            if self._inputs:
                yield self._inputs.popleft()

    def estimates(self) -> Iterator[tuple[str, int, Estimate]]:
        """Give each estimate with the kind and the id of its test.

        Yields
        ------
        tuple[str, int, Estimate]
            Each estimate, in the order of the source.
        """
        while self._estimates or self._take():
            if self._estimates:
                yield self._estimates.popleft()


class _Counts:
    """The outcomes of the estimates of a run, and the reasons of those without a value.

    Parameters
    ----------
    parameters : Vs30Parameters
        The step's parameters the run estimates with.
    defaults : Vs30Parameters
        The package's defaults of them, whose limits on a profile the run's
        are compared with.
    """

    def __init__(self, parameters: Vs30Parameters, defaults: Vs30Parameters) -> None:
        self._parameters = parameters
        self._defaults = defaults
        self._tests: collections.Counter[str] = collections.Counter()
        self._outcomes: collections.Counter[tuple[str, str]] = collections.Counter()
        self._reasons: collections.Counter[tuple[str, str]] = collections.Counter()
        # The reasons of the run's limits, the start's first, as each row of
        # the run gives them; a limit of inf gives none.
        self._of_the_limits = [
            (NOT_ELIGIBLE, reason(limit_m))
            for reason, limit_m in (
                (reason_of_a_deep_start, parameters.max_profile_start_m),
                (reason_of_a_wide_gap, parameters.max_profile_gap_m),
            )
            if math.isfinite(limit_m)
        ]
        # The estimates made that the package's default limits would withhold.
        self._outside_the_defaults = 0
        # The soundings of which readings above the predrill depth were left out.
        self._predrilled = 0

    def add(self, test: _Estimated) -> None:
        """Count one test and its estimates.

        Parameters
        ----------
        test : _Estimated
            The test's row of inputs and its estimates.
        """
        row, estimates = test
        self._tests[row.test_kind] += 1
        if row.readings_above_predrill:
            self._predrilled += 1
        for estimate in estimates:
            self._outcomes[(row.test_kind, estimate.outcome)] += 1
            if estimate.reason is not None:
                self._reasons[(estimate.outcome, estimate.reason)] += 1
            # An estimate made, beyond the default limits: the run's are raised.
            elif (
                withheld_by_the_limits(
                    estimate.profile_top_m, estimate.largest_gap_m, self._defaults
                )
                is not None
            ):
                self._outside_the_defaults += 1

    def lines(self) -> list[str]:
        """Say the counts, and what the limits on a profile did.

        Returns
        -------
        list[str]
            One line a kind of test, with the outcomes of its estimates,
            the line of the soundings followed, where readings above a
            sounding's predrill depth were left out, by a line of how many
            soundings that was; then one line a reason, the most frequent
            first, but for the reasons of the limits, which close the list,
            the start's first.
            Where the limits withheld an estimate, a blank line and a
            paragraph that says why and how to compute them all the same.
            Where a limit of the run is above the package's default, a blank
            line and a paragraph that says how many of the estimates lie
            outside the default limits, that they are less reliable, and how
            to tell them apart. A paragraph is cut into lines of at most 79
            characters.
        """
        lines = [
            f"{_NOUNS[kind]}: {self._tests[kind]}; outcomes: "
            + ", ".join(
                f"{self._outcomes[(kind, outcome)]} {outcome}"
                for outcome in (ESTIMATED, NOT_ELIGIBLE, FAILED)
            )
            for kind in (CPT, BOREHOLE)
        ]
        if self._predrilled:
            lines.insert(
                1,
                "soundings with readings above their predrill depth left out: "
                f"{self._predrilled}",
            )
        lines.extend(
            f"{outcome}, {reason}: {count}"
            for (outcome, reason), count in sorted(
                self._reasons.items(), key=lambda item: (-item[1], item[0])
            )
            if (outcome, reason) not in self._of_the_limits
        )
        given = [key for key in self._of_the_limits if self._reasons[key]]
        lines.extend(
            f"{outcome}, {reason}: {self._reasons[(outcome, reason)]}"
            for outcome, reason in given
        )
        if given:
            withheld = sum(self._reasons[key] for key in given)
            lines.extend(["", *_cut(_withheld(withheld, len(given)))])
        raised = _raised(self._parameters, self._defaults)
        if raised:
            lines.extend(
                [
                    "",
                    *_cut(
                        _less_reliable(
                            raised, self._outside_the_defaults, self._defaults
                        )
                    ),
                ]
            )
        return lines


_LIMITS = {"max_profile_start_m": "start", "max_profile_gap_m": "gaps"}
"""The settings of the limits on a profile, and what each limits: its start,
then its gaps."""


def _withheld(count: int, reasons: int) -> str:
    """Say that the limits withheld some estimates, why, and how to compute them.

    Parameters
    ----------
    count : int
        How many estimates the limits withheld: 1 or more.
    reasons : int
        How many of the limits' reasons close the list of reasons: 1 or 2.

    Returns
    -------
    str
        The notice that the author asked every run to give
        (docs/methods/vs30.md, rule 5): fixed words, but for its first
        sentence, which names the reasons it is of: the last one or two of
        the list.
    """
    estimates = "1 estimate" if count == 1 else f"{count:,} estimates"
    of_them = "reason" if reasons == 1 else "two reasons"
    return (
        f"{estimates} {'was' if count == 1 else 'were'} withheld for the last "
        f"{of_them}. The first reading's velocity is held from the surface down to "
        "it, and each reading's halfway to its neighbours, so they would rest on "
        "an assumption over several metres. To compute them all the same, raise "
        "max_profile_start_m and max_profile_gap_m under [parameters.vs30] in "
        "config.toml (inf for no limit). They will be less reliable; each carries "
        "profile_top_m and largest_gap_m so that it can be told apart."
    )


def _raised(
    parameters: Vs30Parameters, defaults: Vs30Parameters
) -> list[tuple[str, float, float]]:
    """Give the limits of a run that are above the package's defaults.

    Parameters
    ----------
    parameters : Vs30Parameters
        The run's parameters.
    defaults : Vs30Parameters
        The package's defaults.

    Returns
    -------
    list[tuple[str, float, float]]
        The name, the run's value and the default of each limit above its
        default (``inf`` among them), in the order of ``_LIMITS``.
    """
    return [
        (name, getattr(parameters, name), getattr(defaults, name))
        for name in _LIMITS
        if getattr(parameters, name) > getattr(defaults, name)
    ]


def _less_reliable(
    raised: list[tuple[str, float, float]], count: int, defaults: Vs30Parameters
) -> str:
    """Say that a run's limits are raised, and how many estimates are less reliable.

    Parameters
    ----------
    raised : list[tuple[str, float, float]]
        The limits above their defaults, as ``_raised`` gives them: one or
        more.
    count : int
        How many of the run's estimates lie outside the default limits.
    defaults : Vs30Parameters
        The package's defaults.

    Returns
    -------
    str
        The paragraph.
    """
    values = " and ".join(
        f"{name} is {limit_as_set(value)} (default {limit_as_set(default)})"
        for name, value, default in raised
    )
    limits = (
        f"The limit on a profile's {_LIMITS[raised[0][0]]} is raised above the "
        "package's default"
        if len(raised) == 1
        else "The limits on a profile's start and gaps are raised above the "
        "package's defaults"
    )
    lie = "lies" if count == 1 else "lie"
    are = "is" if count == 1 else "are"
    return (
        f"{limits} in this run: {values}. {count:,} of its estimates {lie} outside "
        f"the default limits and {are} less reliable; to tell them apart, filter on "
        f"profile_top_m above {limit_as_set(defaults.max_profile_start_m)} or "
        f"largest_gap_m above {limit_as_set(defaults.max_profile_gap_m)}."
    )


def _cut(paragraph: str) -> list[str]:
    """Cut a paragraph into lines of at most 79 characters, between words.

    Parameters
    ----------
    paragraph : str
        The paragraph.

    Returns
    -------
    list[str]
        Its lines.
    """
    return textwrap.wrap(
        paragraph, width=79, break_long_words=False, break_on_hyphens=False
    )


def soundings_of(
    curated: sqlite3.Connection,
    site_context: sqlite3.Connection | None,
    cpt_ids: Sequence[int],
) -> Iterator[Sounding]:
    """Read the soundings the Vs30 step estimates.

    Of each sounding: its readings in order of ``reading_number`` (an empty
    value as not-a-number); the cone's area ratio, the measured and the
    assumed depth of the water and the predrill depth of ``cpt``, as the
    database holds them; the NLM 2025 depth of the water at its record,
    from the site context; and whether its water was not met, by the rule
    that the opening of this module gives. A finding's sheet is the
    sounding's when it is the sheet's name as the database stores a
    sounding's (``db.soundings.as_stored``: each hyphen an underscore), a
    file without sheets matching a file without sheets. The ids are read
    some hundreds at a time, each kind of row in one query.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database. It is only read.
    site_context : sqlite3.Connection | None
        The site context of the same build; None if there is none, and then
        no sounding has a modelled depth of the water.
    cpt_ids : Sequence[int]
        The soundings to read.

    Yields
    ------
    Sounding
        Each sounding, in the order of ``cpt_ids``.

    Raises
    ------
    ValueError
        If an id is of no sounding of the database.
    """
    for batch in itertools.batched(cpt_ids, _IDS_A_QUERY):
        marks = placeholders(batch)
        rows = {
            row[0]: row
            for row in curated.execute(
                "SELECT cpt_id, record_id, source_file, source_sheet,"
                " cone_area_ratio, measured_gwl_m, assumed_gwl_m, predrill_depth_m"
                f" FROM cpt WHERE cpt_id IN ({marks})",
                batch,
            )
        }
        _refuse_the_missing(batch, rows, "sounding")
        records = sorted({row[1] for row in rows.values()})
        modelled = _modelled_water_depths(site_context, records)
        not_encountered = _water_not_encountered(curated, rows.values(), records)
        readings = _readings(curated, batch)
        for cpt_id in batch:
            _, record_id, _, _, area_ratio, measured_m, assumed_m, predrill_m = rows[
                cpt_id
            ]
            depth_m, qc_mpa, fs_mpa, u2_mpa = readings.get(cpt_id, _NO_READINGS)
            yield Sounding(
                cpt_id=cpt_id,
                record_id=record_id,
                depth_m=depth_m,
                qc_mpa=qc_mpa,
                fs_mpa=fs_mpa,
                u2_mpa=u2_mpa,
                net_area_ratio=area_ratio,
                measured_water_depth_m=measured_m,
                assumed_water_depth_m=assumed_m,
                water_not_encountered=cpt_id in not_encountered,
                modelled_water_depth_m=modelled.get(record_id),
                predrill_depth_m=predrill_m,
            )


def boreholes_of(
    curated: sqlite3.Connection,
    site_context: sqlite3.Connection | None,
    borehole_ids: Sequence[int],
) -> Iterator[Borehole]:
    """Read the boreholes the Vs30 step estimates.

    Of each borehole: its SPT tests in order of ``test_number``, each with
    its own hammer efficiency; the layers of its log that name a soil type
    (a layer with none cannot stand for a soil, and is left out, so that the
    stretch it held is a gap of the log), each with the soil types it names
    and its bottom where the log states one (a bottom above the layer's top
    is no bottom); the hammer efficiency, the diameter and the measured
    depth of the water of ``borehole``; and the NLM 2025 depth of the water
    at its record, from the site context.

    A test with no N and no refusal whose blows were counted over a main
    drive of less than 300 mm stopped short: it is given the refusal
    ``main drive stopped short`` (``STOPPED_SHORT``), so that it counts as a
    refused test. Every other test goes as the database has it.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database. It is only read.
    site_context : sqlite3.Connection | None
        The site context of the same build; None if there is none, and then
        no borehole has a modelled depth of the water.
    borehole_ids : Sequence[int]
        The boreholes to read.

    Yields
    ------
    Borehole
        Each borehole, in the order of ``borehole_ids``.

    Raises
    ------
    ValueError
        If an id is of no borehole of the database, or a layer's top is not
        a finite number of 0 or more.
    """
    for batch in itertools.batched(borehole_ids, _IDS_A_QUERY):
        marks = placeholders(batch)
        rows = {
            row[0]: row
            for row in curated.execute(
                "SELECT borehole_id, record_id, hammer_efficiency_percent,"
                " borehole_diameter_mm, measured_gwl_m"
                f" FROM borehole WHERE borehole_id IN ({marks})",
                batch,
            )
        }
        _refuse_the_missing(batch, rows, "borehole")
        modelled = _modelled_water_depths(
            site_context, sorted({row[1] for row in rows.values()})
        )
        tests = _tests(curated, batch)
        layers = _layers(curated, batch)
        for borehole_id in batch:
            _, record_id, efficiency, diameter_mm, measured_m = rows[borehole_id]
            own_tests = tests.get(borehole_id, [])
            own_layers = layers.get(borehole_id, [])
            yield Borehole(
                borehole_id=borehole_id,
                record_id=record_id,
                tests=tuple(test for test, _ in own_tests),
                layers=tuple(
                    Layer(top_m, soils, _stated_bottom_m(top_m, bottom_m))
                    for top_m, soils, bottom_m in own_layers
                ),
                energy_ratio_percent=efficiency,
                energy_ratio_of_tests=tuple(ratio for _, ratio in own_tests),
                diameter_mm=diameter_mm,
                measured_water_depth_m=measured_m,
                modelled_water_depth_m=modelled.get(record_id),
            )


def run(
    curated: Path,
    site_context: Path | None,
    database: Path,
    parameters: Vs30Parameters,
    *,
    run_info: store.RunInfo,
    workers: int | None = None,
) -> dict[str, int]:
    """Estimate the Vs30 of a curated database's tests and write the file of them.

    Every sounding of ``cpt`` and every borehole with at least one row of
    ``spt_test`` is estimated, in pieces of some hundreds, by a pool of
    worker processes; the rows go to ``store.write`` in order of id, the
    soundings first, whatever order the workers finish in. One line a kind
    of test says how many were estimated and the outcomes of their
    estimates; below that of the soundings, where readings above a
    sounding's predrill depth were left out, one line says of how many
    soundings; and one line a reason the count of estimates without a value
    for it, those of the limits on a profile's start and gaps last. Where
    the limits withheld an estimate, a paragraph says why and how to
    compute them all the same; where a limit of the run is above the
    package's default (``resources/defaults.toml``), a paragraph says how
    many estimates lie outside the default limits, that they are less
    reliable, and the two columns that tell them apart.

    Parameters
    ----------
    curated : Path
        The curated database. It is only read.
    site_context : Path | None
        The site context of the same build, for the model's depth of the
        water at each record; None if there is none. It is only read.
    database : Path
        Where the file of estimates goes (``store.write``).
    parameters : Vs30Parameters
        The step's parameters.
    run_info : store.RunInfo
        What the file says about the run.
    workers : int | None, optional
        How many worker processes; one a processor if None.

    Returns
    -------
    dict[str, int]
        The number of rows written to each table of the file.

    Raises
    ------
    store.Vs30Error
        If a database is not one of this package of this version, the site
        context is not of the curated database's build, the file cannot be
        written, or a test cannot be estimated: an error that the
        estimates of one test do not take as an outcome stops the run, and
        the error names the test. The file that was there stays, and no
        other is left.
    """
    try:
        connection = read.open_database(curated, site_context)
    except read.ReadError as error:
        raise store.Vs30Error(str(error)) from error
    # The site context is of the curated database's build (open_database).
    site_context_build_id = (
        None if site_context is None else schema.identity(site_context).build_id
    )
    try:
        cpt_ids = [
            row[0]
            for row in connection.execute("SELECT cpt_id FROM cpt ORDER BY cpt_id")
        ]
        borehole_ids = [
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT borehole_id FROM spt_test ORDER BY borehole_id"
            )
        ]
    finally:
        connection.close()
    pieces = [
        _Piece(kind, piece)
        for kind, ids in ((CPT, cpt_ids), (BOREHOLE, borehole_ids))
        for piece in itertools.batched(ids, _TESTS_A_PIECE)
    ]
    estimate = functools.partial(
        _estimates_of_a_piece,
        curated=curated,
        site_context=site_context,
        parameters=parameters,
    )
    counts = _Counts(parameters, vs30_parameters(load_defaults()["parameters"]))
    # The workers are made before the file of estimates is opened, so that no
    # connection to a database is carried across the fork.
    with worker_pool(max(1, min(workers or os.cpu_count() or 1, len(pieces)))) as pool:
        tests = _estimated(pool, pieces, estimate, counts)
        in_step = _InStep(tests)
        with contextlib.closing(tests):
            written = store.write(
                database,
                curated=curated,
                site_context_build_id=site_context_build_id,
                run=run_info,
                parameters=parameters,
                inputs=in_step.inputs(),
                estimates=in_step.estimates(),
            )
    for line in counts.lines():
        say(line)
    return written


def _refuse_the_missing(
    ids: Iterable[int], found: Mapping[int, object], noun: str
) -> None:
    """Refuse ids of tests that the database does not hold.

    Parameters
    ----------
    ids : Iterable[int]
        The ids asked for.
    found : Mapping[int, object]
        The rows found, by id.
    noun : str
        What a test is called.

    Raises
    ------
    ValueError
        If an id is not among those found.
    """
    missing = [test_id for test_id in ids if test_id not in found]
    if missing:
        raise ValueError(
            f"the curated database has no {noun} of id {', '.join(map(str, missing[:10]))}"
        )


def _modelled_water_depths(
    site_context: sqlite3.Connection | None, record_ids: Sequence[int]
) -> dict[int, float]:
    """Read the model's depth of the water at some records.

    Parameters
    ----------
    site_context : sqlite3.Connection | None
        The site context; None if there is none.
    record_ids : Sequence[int]
        The records.

    Returns
    -------
    dict[int, float]
        The depth by record, for the records that have one.
    """
    if site_context is None:
        return {}
    return dict(
        site_context.execute(
            "SELECT record_id, value FROM record_model_value"
            f" WHERE model = ? AND record_id IN ({placeholders(record_ids)})",
            (_WATER_MODEL, *record_ids),
        )
    )


def _water_not_encountered(
    curated: sqlite3.Connection, soundings: Iterable[tuple], record_ids: Sequence[int]
) -> set[int]:
    """Give the soundings whose water was not met, by the rule of the module's opening.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database.
    soundings : Iterable[tuple]
        Rows of ``cpt``: the id, the record, the file, the sheet, the area
        ratio, the measured and the assumed depth of the water, and the
        predrill depth.
    record_ids : Sequence[int]
        The records of the soundings.

    Returns
    -------
    set[int]
        The ids of those soundings whose water was not met.
    """
    marks = placeholders(record_ids)
    soundings_of_a_file = {
        (record_id, file): count
        for record_id, file, count in curated.execute(
            "SELECT record_id, source_file, count(*) FROM cpt"
            f" WHERE record_id IN ({marks}) GROUP BY record_id, source_file",
            record_ids,
        )
    }
    # The sheets of each file that say no water was met, as a sounding's
    # sheet is stored; and the files that give a level.
    sheets_without_water: dict[tuple[int, str], set[str]] = collections.defaultdict(set)
    with_a_level: set[tuple[int, str]] = set()
    for record_id, file, sheet, kind in curated.execute(
        "SELECT record_id, source_file, source_sheet, kind FROM finding"
        f" WHERE test_kind = ? AND quantity = ? AND record_id IN ({marks})",
        (CPT, shape.GROUNDWATER_LEVEL, *record_ids),
    ):
        if kind == labels.NOT_ENCOUNTERED:
            sheets_without_water[(record_id, file)].add(as_stored(sheet))
        elif kind in _KINDS_THAT_GIVE_A_LEVEL:
            with_a_level.add((record_id, file))
    not_encountered = set()
    for cpt_id, record_id, file, sheet, _, measured_m, assumed_m, _ in soundings:
        of_the_file = (record_id, file)
        if (
            measured_m is None
            and assumed_m is None
            and of_the_file in sheets_without_water
            and of_the_file not in with_a_level
            and (
                as_stored(sheet) in sheets_without_water[of_the_file]
                or soundings_of_a_file[of_the_file] == 1
            )
        ):
            not_encountered.add(cpt_id)
    return not_encountered


def _readings(
    curated: sqlite3.Connection, cpt_ids: Sequence[int]
) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Read the readings of some soundings, in order of ``reading_number``.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database.
    cpt_ids : Sequence[int]
        The soundings.

    Returns
    -------
    dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]
        The depth, qc, fs and u2 of each sounding that has readings, an
        empty value as not-a-number.
    """
    rows = curated.execute(
        "SELECT cpt_id, depth_m, qc_mpa, fs_mpa, u2_mpa FROM cpt_reading"
        f" WHERE cpt_id IN ({placeholders(cpt_ids)}) ORDER BY cpt_id, reading_number",
        cpt_ids,
    )
    readings = {}
    for cpt_id, of_one in itertools.groupby(rows, key=lambda row: row[0]):
        columns = np.array([row[1:] for row in of_one], dtype=float).T
        depth_m, qc_mpa, fs_mpa, u2_mpa = (column.copy() for column in columns)
        readings[cpt_id] = (depth_m, qc_mpa, fs_mpa, u2_mpa)
    return readings


def _tests(
    curated: sqlite3.Connection, borehole_ids: Sequence[int]
) -> dict[int, list[tuple[SptTest, float | None]]]:
    """Read the SPT tests of some boreholes, in order of ``test_number``.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database.
    borehole_ids : Sequence[int]
        The boreholes.

    Returns
    -------
    dict[int, list[tuple[SptTest, float | None]]]
        Each test of each borehole that has tests, with the test's own
        hammer efficiency.
    """
    tests: dict[int, list[tuple[SptTest, float | None]]] = collections.defaultdict(list)
    for (
        borehole_id,
        depth_m,
        n_value,
        refusal,
        blows,
        penetration_mm,
        efficiency,
    ) in curated.execute(
        "SELECT borehole_id, depth_m, n_value, refusal, main_drive_blows,"
        " main_drive_penetration_mm, hammer_efficiency_percent FROM spt_test"
        f" WHERE borehole_id IN ({placeholders(borehole_ids)})"
        " ORDER BY borehole_id, test_number",
        borehole_ids,
    ):
        stopped_short = (
            n_value is None
            and not refusal
            and blows is not None
            and penetration_mm is not None
            and penetration_mm < _WHOLE_MAIN_DRIVE_MM
        )
        test = (
            SptTest(depth_m, None, STOPPED_SHORT)
            if stopped_short
            else SptTest(depth_m, None if n_value is None else float(n_value), refusal)
        )
        tests[borehole_id].append((test, efficiency))
    return tests


def _layers(
    curated: sqlite3.Connection, borehole_ids: Sequence[int]
) -> dict[int, list[tuple[float, tuple[str, ...], float | None]]]:
    """Read the layers of the logs of some boreholes that name a soil type.

    Parameters
    ----------
    curated : sqlite3.Connection
        The curated database.
    borehole_ids : Sequence[int]
        The boreholes.

    Returns
    -------
    dict[int, list[tuple[float, tuple[str, ...], float | None]]]
        The top, the soil types in alphabetical order and the bottom of
        each layer, in order of ``layer_number``, of each borehole that has
        one.
    """
    rows = curated.execute(
        "SELECT l.borehole_id, l.layer_number, l.top_depth_m, l.bottom_depth_m,"
        " t.soil_type FROM soil_layer AS l JOIN soil_layer_type AS t"
        " ON t.borehole_id = l.borehole_id AND t.layer_number = l.layer_number"
        f" WHERE l.borehole_id IN ({placeholders(borehole_ids)})"
        " ORDER BY l.borehole_id, l.layer_number, t.soil_type",
        borehole_ids,
    )
    layers: dict[int, list[tuple[float, tuple[str, ...], float | None]]] = (
        collections.defaultdict(list)
    )
    for (borehole_id, _, top_m, bottom_m), of_one in itertools.groupby(
        rows, key=lambda row: row[:4]
    ):
        soils = tuple(row[4] for row in of_one)
        layers[borehole_id].append((top_m, soils, bottom_m))
    return layers


def _stated_bottom_m(top_m: float, bottom_m: float | None) -> float | None:
    """Give the bottom a log states for a layer, if it can be one.

    Parameters
    ----------
    top_m : float
        The layer's top.
    bottom_m : float | None
        The bottom the database holds for it; None if it holds none.

    Returns
    -------
    float | None
        The bottom, where it is a finite number at or below the top; None
        otherwise (the database does not require a layer's bottom to lie
        below its top).
    """
    if bottom_m is None or not (math.isfinite(bottom_m) and bottom_m >= top_m):
        return None
    return bottom_m


def _estimates_of_a_piece(
    piece: _Piece,
    *,
    curated: Path,
    site_context: Path | None,
    parameters: Vs30Parameters,
) -> list[_Estimated]:
    """Estimate each test of a piece, in a worker process.

    The worker opens its own connections, which cannot write, and closes
    them before it returns.

    Parameters
    ----------
    piece : _Piece
        The tests.
    curated : Path
        The curated database.
    site_context : Path | None
        The site context; None if there is none.
    parameters : Vs30Parameters
        The step's parameters.

    Returns
    -------
    list[_Estimated]
        The row of inputs and the estimates of each test, in the order of
        the piece.

    Raises
    ------
    store.Vs30Error
        If a test cannot be read or estimated, naming the test and the
        error.
    """
    with contextlib.ExitStack() as stack:
        of_the_curated = stack.enter_context(
            contextlib.closing(connect_read_only(curated))
        )
        of_the_context = (
            None
            if site_context is None
            else stack.enter_context(
                contextlib.closing(connect_read_only(site_context))
            )
        )
        tests: Iterator[Sounding | Borehole] = (
            soundings_of(of_the_curated, of_the_context, piece.ids)
            if piece.kind == CPT
            else boreholes_of(of_the_curated, of_the_context, piece.ids)
        )
        estimated = []
        for test_id in piece.ids:
            try:
                test = next(tests)
                estimated.append(
                    estimates_of_a_sounding(test, parameters)
                    if isinstance(test, Sounding)
                    else estimates_of_a_borehole(test, parameters)
                )
            except Exception as error:
                raise store.Vs30Error(
                    f"the Vs30 of {_NOUN[piece.kind]} {test_id} could not be "
                    f"estimated: {type(error).__name__}: {error}"
                ) from error
        return estimated


def _estimated(
    pool: multiprocessing.pool.Pool,
    pieces: Sequence[_Piece],
    estimate: Callable[[_Piece], list[_Estimated]],
    counts: _Counts,
) -> Generator[_Estimated]:
    """Estimate the pieces in a pool of workers, and give their tests in order.

    Nothing is given to the workers until the first test is asked for.

    Parameters
    ----------
    pool : multiprocessing.pool.Pool
        The workers.
    pieces : Sequence[_Piece]
        The pieces, in order.
    estimate : Callable[[_Piece], list[_Estimated]]
        Estimates one piece in a worker.
    counts : _Counts
        Counts the outcomes of each test given.

    Yields
    ------
    _Estimated
        The row of inputs and the estimates of each test, in the order of
        the pieces whatever order the workers finish them in.
    """
    total = sum(len(piece.ids) for piece in pieces)
    with tqdm(total=total, desc="vs30", unit="test") as bar:
        for piece, of_the_piece in zip(
            pieces, pool.imap(estimate, pieces), strict=True
        ):
            for test in of_the_piece:
                counts.add(test)
                yield test
            bar.update(len(piece.ids))
