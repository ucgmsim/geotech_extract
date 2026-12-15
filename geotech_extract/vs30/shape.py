"""The shape of the file of Vs30 estimates, declared apart from the released shape.

The estimates are not part of the published databases: they go to a file of
their own (``vs30_estimates.db``), of a version and roles of its own, made
from the tables declared here by ``schema.create_shaped`` as a released
database is made from those of :mod:`geotech_extract.db.shape`. Nothing of
the released shape is changed: its tables and words are read here, never
written.

The file has four tables of its own (``OWN_TABLES``): the run that made it
(``vs30_run``), the methods (``vs30_method``), what each sounding's or
borehole's estimates took (``vs30_input``) and the estimates
(``vs30_estimate``); and the three tables by which every database of the
package describes itself, its ``build_info`` holding the roles of this shape.
The words of its closed sets are the constants of the code that writes them.

Where it sits in a run: ``store.write`` (``gex vs30``) makes the file from
:func:`tables_of`. ``curate.combine`` (``gex combine --with-vs30``) puts the
four tables beside those of the curated database, in a file of the role
``combined with vs30 estimates``. ``read.py`` knows both roles.

When you would change it: when the file of estimates gains a column, or a
column gains a word (docs/changing-the-code.md, section 6, "A table or a
column of the databases").

Be careful: this is what is stored. Version 2 of the shape added a column
(``VERSION``; CHANGELOG.md), and ``gex combine --with-vs30`` refuses a file
of estimates of another version. ``tests/vs30/test_shape.py`` pins the
tables, their columns, and that the words are the constants of the code.
"""

from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import MappingProxyType

from geotech_extract.db import shape
from geotech_extract.db.shape import Column, Table
from geotech_extract.vs30 import estimate, inputs, methods, spt
from geotech_extract.vs30.cone_correlations import CONE_CORRELATIONS
from geotech_extract.vs30.profile import VS30_METHODS
from geotech_extract.vs30.spt_correlations import SPT_CORRELATIONS

VERSION = 2
"""The version of the shape of the file of estimates. Version 2 is version 1 and
the column ``readings_above_predrill`` of ``vs30_input``."""

VS30_ESTIMATES = "vs30 estimates"
COMBINED_WITH_VS30 = "combined with vs30 estimates"
ROLES = (VS30_ESTIMATES, COMBINED_WITH_VS30)
"""The file of estimates, and the combined database with the estimates in it."""

_TEST_KINDS = (estimate.CPT, estimate.BOREHOLE)
_WATER_DEPTH_ORIGINS = (
    inputs.MEASURED,
    inputs.ASSUMED,
    inputs.NOT_ENCOUNTERED,
    inputs.MODEL,
    inputs.DEFAULT,
)
_FILE_OR_DEFAULT = (inputs.FROM_THE_FILE, inputs.DEFAULT)
_ENERGY_RATIO_ORIGINS = (inputs.FROM_THE_FILE, inputs.FROM_THE_TESTS, inputs.DEFAULT)
_OUTCOMES = (estimate.ESTIMATED, estimate.NOT_ELIGIBLE, estimate.FAILED)

_VS30_RUN = Table(
    "vs30_run",
    "The run of the Vs30 step that made the estimates: one row.",
    (
        Column("run_id", "INTEGER", "The number of the run: 1.", nullable=False),
        Column(
            "made_at",
            "TEXT",
            "When the estimates were made (UTC).",
            nullable=False,
            form="time",
        ),
        Column(
            "package_version",
            "TEXT",
            "The version of the package that made them.",
            nullable=False,
        ),
        Column(
            "git_commit",
            "TEXT",
            "The commit of the package that made them. (uncommitted changes) after "
            "it: the checkout they were made from had changes not committed, so the "
            "code that ran is not that commit's. The package writes the mark "
            "since its commit of 2026-12-04T21:31Z: a bare commit older than "
            "that, as in any run before then, says nothing of its checkout; "
            "package_version does not tell which." + shape.RELEASE_COMMIT_NOTE,
            nullable=False,
        ),
        Column(
            "shape_version",
            "INTEGER",
            "The version of the shape of the file of estimates.",
            nullable=False,
        ),
        Column(
            "curated_build_id",
            "TEXT",
            "The build of the curated database whose soundings and boreholes "
            "were estimated.",
            nullable=False,
        ),
        Column(
            "curation_started_at",
            "TEXT",
            "When the curation that made that curated database began (UTC): the "
            "started_at of its curation_run. A curated database made again of one "
            "build keeps the build id, and not this.",
            nullable=False,
            form="time",
        ),
        Column(
            "site_context_build_id",
            "TEXT",
            "The build of the site context from which the run read the model's "
            "depth of the groundwater at each record (nlm_2025_gwl): the curated "
            "database's build. Empty where the run had no site context: then no "
            "estimate could take the model's depth (water_depth_origin model).",
        ),
        Column(
            "settings",
            "TEXT",
            "The settings of the step ([parameters.vs30]), as JSON; a limit on a "
            "profile set to inf (no limit) as null.",
            nullable=False,
        ),
        Column(
            "max_profile_start_m",
            "REAL",
            "The limit on where a profile starts that the run used, the setting "
            "[parameters.vs30] max_profile_start_m: an estimate whose profile's "
            "first reading or test lies deeper (vs30_estimate.profile_top_m) is "
            "not eligible, since the first reading's Vs would be held from the "
            "surface down to it. Empty where the run set no limit (inf): such "
            "estimates were made, and are less reliable.",
            "m",
        ),
        Column(
            "max_profile_gap_m",
            "REAL",
            "The limit on a profile's gaps that the run used, the setting "
            "[parameters.vs30] max_profile_gap_m: an estimate whose profile has a "
            "wider gap between two successive readings or tests within the depth "
            "the estimate averages to (vs30_estimate.largest_gap_m) is not "
            "eligible, since each one's Vs would be held halfway across it. Empty "
            "where the run set no limit (inf): such estimates were made, and are "
            "less reliable.",
            "m",
        ),
    ),
    key=("run_id",),
    conditions=(
        "run_id = 1",
        "site_context_build_id IS NULL OR site_context_build_id = curated_build_id",
        "max_profile_start_m IS NULL OR max_profile_start_m > 0",
        "max_profile_gap_m IS NULL OR max_profile_gap_m > 0",
    ),
)

_VS30_METHOD = Table(
    "vs30_method",
    "A correlation that gives Vs, or a method that gives Vs30 of a profile of Vs.",
    (
        Column(
            "method",
            "TEXT",
            "The name of the method, as the estimates name it.",
            nullable=False,
        ),
        Column(
            "kind",
            "TEXT",
            "What the method makes of what.",
            nullable=False,
            words=methods.KINDS,
        ),
        Column("citation", "TEXT", "Where the method is published.", nullable=False),
        Column(
            "checked_against",
            "TEXT",
            "What the form of the method in the package was checked against.",
            nullable=False,
            words=methods.CHECKED_AGAINST,
        ),
        Column(
            "valid_range",
            "TEXT",
            "The data the method was fitted to, and the range its source states; "
            "the step applies it outside that range too.",
            nullable=False,
        ),
        Column(
            "note",
            "TEXT",
            "What the package does with the method that a reader of an estimate "
            "should know.",
            nullable=False,
        ),
    ),
    key=("method",),
)

# The columns of vs30_input that one kind of test has and the other leaves
# empty.
_OF_A_SOUNDING = (
    "net_area_ratio",
    "net_area_ratio_origin",
    "readings_above_predrill",
    "readings_with_default_unit_weight",
    "readings_without_pore_pressure",
)
_OF_A_BOREHOLE = (
    "hammer_energy_ratio_percent",
    "hammer_energy_ratio_origin",
    "borehole_diameter_mm",
    "borehole_diameter_origin",
    "tests_refused",
    "tests_with_n_50_or_more",
    "tests_with_n_zero",
    "tests_with_n_zero_not_used",
    "tests_unusable",
    "tests_in_gravel",
    "tests_in_other_soil",
    "tests_in_layer_of_several_soils",
    "tests_in_a_gap_of_the_log",
    "tests_outside_the_log",
    "has_soil_log",
)

# How a profile of Vs is averaged (Boore 2004, eq. 1 and 2, as a staircase),
# which an estimate whose profile starts deep or has a wide gap rests on.
_STAIRCASE = (
    "The profile holds the first reading's Vs from the surface down to it, and "
    "each reading's between the midpoints with its neighbours"
)
# What the limits on a profile's start and gaps are for (the user's decision
# of 4 December 2026), said wherever they act.
_THE_LIMITS = (
    f"{_STAIRCASE}, so an estimate whose profile starts deeper than the setting "
    "max_profile_start_m, or has a gap wider than max_profile_gap_m within the "
    "depth it averages to, would rest on that assumption over several metres: "
    "it is not eligible. The limits the "
    "run used are in vs30_run; a run that raises them makes such estimates, and "
    "they are less reliable."
)
# Where a layer states no bottom, a gap below it or the log's end is not known.
_WITHOUT_A_BOTTOM = (
    "Where {which} states no bottom, {what} is not known and nothing is counted "
    "{where}: most logs read from PDF give no bottoms. Of a borehole without a "
    "log: 0."
)


def _of_its_kind(kind: str, given: tuple[str, ...], empty: tuple[str, ...]) -> str:
    """Write the condition that a row of inputs has the columns of its kind of test.

    Parameters
    ----------
    kind : str
        The kind of test.
    given : tuple[str, ...]
        The columns a row of that kind gives.
    empty : tuple[str, ...]
        The columns of the other kind, which it leaves empty.

    Returns
    -------
    str
        The condition in SQL, which holds for a row of another kind too.
    """
    holds = [f"{name} IS NOT NULL" for name in given]
    holds.extend(f"{name} IS NULL" for name in empty)
    return f"test_kind != '{kind}' OR ({' AND '.join(holds)})"


def _listed(names: Iterable[str]) -> str:
    """Write names of the code as the list of an ``IN`` of SQL.

    Parameters
    ----------
    names : Iterable[str]
        The names: words of lower case and ``_``, which need no quoting
        within the quotes.

    Returns
    -------
    str
        Each name in single quotes, separated by a comma and a space.
    """
    return ", ".join(f"'{name}'" for name in names)


_VS30_INPUT = Table(
    "vs30_input",
    "What the estimates of one sounding or one borehole took: the value that "
    "stood for each input and where it came from, and the counts of the "
    "readings or tests used and left out. A column of the other kind of test "
    "is empty.",
    (
        Column(
            "test_kind",
            "TEXT",
            "The kind of test.",
            nullable=False,
            words=_TEST_KINDS,
        ),
        Column(
            "test_id",
            "INTEGER",
            "The sounding (cpt_id) or the borehole (borehole_id) of the curated "
            "database.",
            nullable=False,
        ),
        Column("record_id", "INTEGER", "The record it is of.", nullable=False),
        Column(
            "water_depth_m",
            "REAL",
            "The depth of the groundwater taken.",
            "m",
            nullable=False,
        ),
        Column(
            "water_depth_origin",
            "TEXT",
            "Where the depth of the groundwater came from.",
            nullable=False,
            words=_WATER_DEPTH_ORIGINS,
        ),
        Column(
            "net_area_ratio",
            "REAL",
            "Of a sounding: the net area ratio of the cone taken.",
        ),
        Column(
            "net_area_ratio_origin",
            "TEXT",
            "Of a sounding: where the net area ratio came from.",
            words=_FILE_OR_DEFAULT,
        ),
        Column(
            "hammer_energy_ratio_percent",
            "REAL",
            "Of a borehole: the energy ratio of the hammer taken.",
            "%",
        ),
        Column(
            "hammer_energy_ratio_origin",
            "TEXT",
            "Of a borehole: where the energy ratio came from.",
            words=_ENERGY_RATIO_ORIGINS,
        ),
        Column(
            "borehole_diameter_mm",
            "REAL",
            "Of a borehole: the diameter of the borehole taken.",
            "mm",
        ),
        Column(
            "borehole_diameter_origin",
            "TEXT",
            "Of a borehole: where the diameter came from.",
            words=_FILE_OR_DEFAULT,
        ),
        Column(
            "readings_used",
            "INTEGER",
            "Of a sounding: the readings kept (a depth above 0 and a qc that are "
            "numbers; none above the sounding's predrill depth, see "
            "readings_above_predrill; the first of a depth that repeats). A reading "
            "kept may lack an fs, as the last centimetres of a trace usually do: it "
            "is given the default unit weight (readings_with_default_unit_weight), "
            "and of the correlations only the Cooper Marl equation of Andrus et al. "
            "(2007), which takes no fs, gives it a Vs. Of a borehole: the tests "
            "used, those of tests_with_n_zero among them but for those of "
            "tests_with_n_zero_not_used, which are left out.",
            nullable=False,
        ),
        Column(
            "readings_left_out",
            "INTEGER",
            "Of a sounding: the readings not kept, those of readings_above_predrill "
            "among them. Of a borehole: the tests left out (tests_unusable and "
            "tests_with_n_zero_not_used).",
            nullable=False,
        ),
        Column(
            "readings_above_predrill",
            "INTEGER",
            "Of a sounding: the readings that would be kept (a depth above 0 and a "
            "qc that are numbers; the first of a depth that repeats) but lie above "
            "the sounding's predrill depth, at a depth less than it: the depth to "
            "which the ground was drilled out before the sounding "
            "(cpt.predrill_depth_m of the curated database), where it is a number "
            "above 0. They are left out, and counted in readings_left_out too; a "
            "reading at the predrill depth is kept. The two depths are compared to "
            "the nearest millimetre, so that a reading stored a hair above the "
            "predrill depth (1.599999 m for 1.6 m) counts as at it; the reading "
            "keeps the depth stored. The predrill depth is taken as "
            "the curated database holds it, and not judged against the trace, even "
            "where the trace reads firm ground above it. A profile can then begin no "
            "higher than the first reading at or below the predrill depth (a "
            "correlation that has no velocity at that reading begins below it); "
            "where that reading lies below the limit on where a profile starts "
            "(max_profile_start_m of vs30_run, 3 m by default), the estimates are "
            "withheld. Where the predrill depth lies below the whole trace no "
            "reading is left, and the sounding has no estimate. 0 where the "
            "sounding has no predrill depth above 0, or no reading above it.",
        ),
        Column(
            "readings_with_default_unit_weight",
            "INTEGER",
            "Of a sounding: the readings kept that were given the default unit "
            "weight. The unit weight of a reading follows Robertson and Cabal "
            "(2010), from the friction ratio and qt (qc where the reading has no "
            "u2), as the old code (vs_calc) computed it and as secondary sources "
            "give it (the paper itself was not seen). Where it cannot be computed "
            "(no fs, or qc, fs or the resistance not above 0) the default of 1.9 x "
            "9.81 kN/m3 stands, counted here; it is never taken below 14 kN/m3, "
            "which is not counted. The total stress sums the unit weights, the "
            "first reading's from the surface down to it, and the pore pressure "
            "is hydrostatic below the water.",
        ),
        Column(
            "readings_without_pore_pressure",
            "INTEGER",
            "Of a sounding: the readings kept that have no u2. There McGann "
            "(2018) and the three of Andrus et al. (2007) take qc for qt, and "
            "Robertson (2009) gives no Vs; McGann (2015) and Hegazy and Mayne "
            "(2006) take qc at every reading.",
        ),
        Column(
            "deepest_reading_m",
            "REAL",
            "The depth of the deepest reading kept or test used; empty if none.",
            "m",
        ),
        Column(
            "tests_refused",
            "INTEGER",
            "Of a borehole: the tests used that were refused, counted at the N "
            "of a refused test of the settings (refused_test_n_value). A test with "
            "no N and no word of refusal whose main drive's blows were counted "
            "over less than 300 mm (the drive stopped short) counts as refused.",
        ),
        Column(
            "tests_with_n_50_or_more",
            "INTEGER",
            "Of a borehole: the tests used whose own N was 50 or more.",
        ),
        Column(
            "tests_with_n_zero",
            "INTEGER",
            "Of a borehole: the tests whose N is 0, those of "
            "tests_with_n_zero_not_used among them. The others are used: their "
            "sampler sank with no blow, and Kwak et al. (2015) take their model "
            "for that case (Table 4); Brandenberg et al. (2010) have no value "
            "there, and leave these tests out of their profile.",
        ),
        Column(
            "tests_with_n_zero_not_used",
            "INTEGER",
            "Of a borehole: the tests whose N is 0 that stand in ground through "
            "which no sampler can sink under its own weight: the soil type that "
            "stands for the test, as for every other rule of the step (the "
            "layer above for a test in a gap of the log, the nearest layer for a "
            "test outside it), is "
            f"{methods.either(spt.SAMPLER_CANNOT_SINK)}. Such a zero is not a "
            "sampler that sank: it is taken as no count, and the test is left "
            "out, of both correlations and of the tests used (readings_left_out), "
            "as a test with no N is. The model of Kwak et al. (2015) for a "
            "sampler that sank with no blow (Table 4) is taken only where the "
            f"soil type is {methods.either(spt.SAMPLER_CAN_SINK)}, or where the "
            "borehole has no log (its tests are then taken as clay).",
        ),
        Column(
            "tests_unusable",
            "INTEGER",
            "Of a borehole: the tests left out for no N and no refusal, an N "
            "below 0, or no depth above 0.",
        ),
        Column(
            "tests_in_gravel",
            "INTEGER",
            "Of a borehole: the tests used whose soil type is gravel. Brandenberg "
            "et al. (2010) did not fit gravel and give these tests the clay "
            "coefficients; Kwak et al. (2015) have a gravel group of their own.",
        ),
        Column(
            "tests_in_other_soil",
            "INTEGER",
            "Of a borehole: the tests used whose soil type is none of sand, silt, "
            "clay and gravel. Brandenberg et al. (2010) give these tests the clay "
            "coefficients, as they do those of tests_in_gravel: the two together "
            "are the tests they take as clay whose soil is not clay. Kwak et al. "
            "(2015) put each soil type in one of their seven groups.",
        ),
        Column(
            "tests_in_layer_of_several_soils",
            "INTEGER",
            "Of a borehole: the tests used in a layer whose log names more than "
            "one soil type. The finest of clay, silt, sand and gravel that the "
            "layer names stands for it; where it names none of the four, the "
            "first of its names in alphabetical order. Layers of a log that "
            "share a top are one layer, naming the soils of all of them.",
        ),
        Column(
            "tests_in_a_gap_of_the_log",
            "INTEGER",
            "Of a borehole: the tests used that lie below the stated bottom of "
            "the layer above them and above the next layer's top. The layer above "
            "is taken, for their soil and for the weight of the ground. "
            + _WITHOUT_A_BOTTOM.format(
                which="a layer", what="a gap below it", where="for it"
            ),
        ),
        Column(
            "tests_outside_the_log",
            "INTEGER",
            "Of a borehole: the tests used above the first layer's top, which "
            "take the first layer, or below the stated bottom of the last layer, "
            "which take the layer above them, the last. "
            + _WITHOUT_A_BOTTOM.format(
                which="the last layer", what="the log's end", where="below it"
            ),
        ),
        Column(
            "has_soil_log",
            "INTEGER",
            "Of a borehole: 1 if it has a log of soil layers, 0 if not (its tests "
            "are then taken as clay).",
        ),
    ),
    key=("test_kind", "test_id"),
    without_rowid=True,
    indexes=(("record_id",),),
    conditions=(
        _of_its_kind(estimate.CPT, _OF_A_SOUNDING, _OF_A_BOREHOLE),
        _of_its_kind(estimate.BOREHOLE, _OF_A_BOREHOLE, _OF_A_SOUNDING),
        "has_soil_log IS NULL OR has_soil_log IN (0, 1)",
    ),
)

_VS30_ESTIMATE = Table(
    "vs30_estimate",
    "The Vs30 of a sounding or a borehole by one correlation and one Vs30 "
    "method, or why there is none: a row for every combination.",
    (
        Column(
            "test_kind",
            "TEXT",
            "The kind of test.",
            nullable=False,
            words=_TEST_KINDS,
        ),
        Column(
            "test_id",
            "INTEGER",
            "The sounding or the borehole of vs30_input.",
            nullable=False,
        ),
        Column(
            "vs_method",
            "TEXT",
            "The correlation that gave the profile of Vs (a method of vs30_method).",
            nullable=False,
        ),
        Column(
            "vs30_method",
            "TEXT",
            "The method that made Vs30 of the profile (a method of vs30_method).",
            nullable=False,
        ),
        Column(
            "outcome",
            "TEXT",
            "Whether there is an estimate.",
            nullable=False,
            words=_OUTCOMES,
        ),
        Column(
            "reason",
            "TEXT",
            "Why there is no estimate; empty where there is one. Two reasons come "
            'from the limits on a profile: "the profile starts below <limit> m" '
            'and "the profile has a gap of more than <limit> m", with the '
            "limit's value as the run set it. They are checked last, the start "
            f"first, and only where there would be an estimate. {_THE_LIMITS}",
        ),
        Column(
            "vs30_m_per_s",
            "REAL",
            "The estimate of Vs30; empty where there is none.",
            "m/s",
        ),
        Column(
            "ln_stddev",
            "REAL",
            "The standard deviation of the natural logarithm of the estimate; "
            "empty where there is none.",
        ),
        Column(
            "profile_depth_m",
            "REAL",
            "The depth of the deepest reading or test with a Vs within the "
            "step's bounds by the correlation; empty if none.",
            "m",
        ),
        Column(
            "profile_top_m",
            "REAL",
            "The depth of the shallowest reading or test with a Vs within the "
            f"step's bounds by the correlation; empty if none. {_STAIRCASE}: an "
            "estimate whose profile starts deep rests on that assumption. Deeper "
            "than the run's max_profile_start_m (vs30_run), the estimate is not "
            "eligible; where the run raised that limit, it is made and is less "
            "reliable.",
            "m",
        ),
        Column(
            "largest_gap_m",
            "REAL",
            "The largest distance between two successive readings or tests with a "
            "Vs within the step's bounds by the correlation, within the depth the "
            "Vs30 method averages to: 30 m for direct, and for boore_2004 and "
            "boore_2011 d, the whole metres of the deepest such reading. Two "
            "successive readings whose upper one lies above that depth count from "
            "the upper one down to the lower one, or down to that depth where the "
            "lower one lies below it; empty where none lies within it. "
            f"{_STAIRCASE}: an estimate whose profile has a wide gap rests on "
            "that assumption. Wider than the run's max_profile_gap_m (vs30_run), "
            "the estimate is not eligible; where the run raised that limit, it is "
            "made and is less reliable.",
            "m",
        ),
        Column(
            "readings_used",
            "INTEGER",
            "The readings or tests with a Vs within the step's bounds by the "
            "correlation: the readings of its profile.",
            nullable=False,
        ),
    ),
    key=("test_kind", "test_id", "vs_method", "vs30_method"),
    without_rowid=True,
    references=(
        ("test_kind, test_id", "vs30_input", "test_kind, test_id"),
        ("vs_method", "vs30_method", "method"),
        ("vs30_method", "vs30_method", "method"),
    ),
    conditions=(
        # An estimate has a value and no reason; the other outcomes a reason
        # and no value.
        (
            f"(outcome = '{estimate.ESTIMATED}' AND reason IS NULL"
            " AND vs30_m_per_s IS NOT NULL AND ln_stddev IS NOT NULL)"
            f" OR (outcome != '{estimate.ESTIMATED}' AND reason IS NOT NULL"
            " AND vs30_m_per_s IS NULL AND ln_stddev IS NULL)"
        ),
        # A sounding's profile is of a CPT correlation, a borehole's of an SPT
        # one; the Vs30 is by a Vs30 method.
        (
            f"(test_kind = '{estimate.CPT}' AND vs_method IN"
            f" ({_listed(CONE_CORRELATIONS)}))"
            f" OR (test_kind = '{estimate.BOREHOLE}' AND vs_method IN"
            f" ({_listed(SPT_CORRELATIONS)}))"
        ),
        f"vs30_method IN ({_listed(VS30_METHODS)})",
    ),
)

OWN_TABLES: tuple[Table, ...] = (_VS30_RUN, _VS30_METHOD, _VS30_INPUT, _VS30_ESTIMATE)
"""The tables of the estimates, in an order in which each comes after those it
names."""

_BUILD_INFO = replace(
    shape.table("build_info"),
    columns=tuple(
        replace(column, words=ROLES) if column.name == "role" else column
        for column in shape.table("build_info").columns
    ),
)
"""The released ``build_info``, whose role is one of this shape's."""

_BUILD_INFO_OF_THE_ESTIMATES = replace(
    _BUILD_INFO,
    columns=tuple(
        replace(
            column,
            description=(
                "The commit of the package that made the estimates: the Vs30 run's "
                "own stamp, as vs30_run.git_commit; it says nothing of the code that "
                "made the curated database. (uncommitted changes) after it: the "
                "checkout they were made from had changes not committed, so the code "
                "that ran is not that commit's. The package writes the mark "
                "since its commit of 2026-12-04T21:31Z: a bare commit older than "
                "that, as in any run before then, says nothing of its checkout; "
                "package_version does not tell which." + shape.RELEASE_COMMIT_NOTE
            ),
        )
        if column.name == "git_commit"
        else column
        for column in _BUILD_INFO.columns
    ),
)
"""The ``build_info`` of the file of estimates, which the Vs30 run stamps."""


def tables_of(role: str) -> tuple[Table, ...]:
    """Give the tables a file of a role of this shape has.

    Parameters
    ----------
    role : str
        ``vs30 estimates`` or ``combined with vs30 estimates``.

    Returns
    -------
    tuple[Table, ...]
        For the file of estimates: the four tables of the estimates, then
        ``build_info``, ``data_dictionary`` and ``vocabulary``. For a
        combined database with the estimates: every table of a combined
        database, in its order, then the four. The ``build_info`` of both
        holds the roles of this shape.

    Raises
    ------
    ValueError
        If the role is not one of ``ROLES``.
    """
    if role == VS30_ESTIMATES:
        return (
            *OWN_TABLES,
            _BUILD_INFO_OF_THE_ESTIMATES,
            shape.table("data_dictionary"),
            shape.table("vocabulary"),
        )
    if role == COMBINED_WITH_VS30:
        combined = shape.tables_of(shape.COMBINED)
        return (
            *(
                _BUILD_INFO if table.name == "build_info" else table
                for table in combined
            ),
            *OWN_TABLES,
        )
    raise ValueError(
        f"unknown role {role!r} of a file of Vs30 estimates; expected one of "
        f"{', '.join(ROLES)}"
    )


def _meanings() -> dict[tuple[str, str, str], str]:
    """Give the meaning of every word of the closed sets of this shape.

    Returns
    -------
    dict[tuple[str, str, str], str]
        For each table, column and word: what the word means.
    """
    test_kinds = {
        estimate.CPT: "A sounding (cpt of the curated database).",
        estimate.BOREHOLE: "A borehole (borehole of the curated database).",
    }
    by_column: dict[tuple[str, str], dict[str, str]] = {
        ("build_info", "role"): {
            VS30_ESTIMATES: "The Vs30 estimates of the soundings and boreholes of "
            "a curated database, made by the optional step gex vs30.",
            COMBINED_WITH_VS30: "The curated database, the site context and the "
            "Vs30 estimates in one file.",
        },
        ("vs30_method", "kind"): {
            methods.CPT_TO_VS: "A correlation that gives Vs at each reading of a "
            "CPT sounding.",
            methods.SPT_TO_VS: "A correlation that gives Vs at each SPT test of a "
            "borehole.",
            methods.VS_TO_VS30: "A method that gives Vs30 of a profile of Vs "
            "against depth.",
        },
        ("vs30_method", "checked_against"): {
            methods.THE_PAPER: "The form in the package was checked against the "
            "paper that publishes the method.",
            methods.THE_AUTHORS_REPORT: "The form in the package was checked "
            "against the authors' own report of the work, not the journal paper.",
            methods.SECONDARY_SOURCES: "The form in the package was checked "
            "against other publications that give it; its paper was not seen.",
            methods.NOT_CHECKED: "The form in the package was not checked against "
            "a source.",
        },
        ("vs30_input", "test_kind"): test_kinds,
        ("vs30_input", "water_depth_origin"): {
            inputs.MEASURED: "The file gives the depth of the groundwater, "
            "measured or stated.",
            inputs.ASSUMED: "The file gives a depth of the groundwater that its "
            "author assumed.",
            inputs.NOT_ENCOUNTERED: "The file says no groundwater was met: it is "
            "taken just below the deepest reading kept.",
            inputs.MODEL: "The file gives no depth of the groundwater (for a "
            "sounding, nor says that none was met): the depth of the groundwater "
            "at the record by the NLM 2025 model (nlm_2025_gwl of the site "
            "context), not by the other groundwater model the site context holds "
            "(westerhoff_2018_gwl).",
            inputs.DEFAULT: "Neither the file nor a model gives one: the default "
            "depth of the settings.",
        },
        ("vs30_input", "net_area_ratio_origin"): {
            inputs.FROM_THE_FILE: "The file gives the net area ratio of the cone.",
            inputs.DEFAULT: "The file gives none, or one outside (0, 1]: the "
            "default of the settings.",
        },
        ("vs30_input", "hammer_energy_ratio_origin"): {
            inputs.FROM_THE_FILE: "The file gives the energy ratio for the borehole.",
            inputs.FROM_THE_TESTS: "The file gives none for the borehole, and "
            "every test that gives one gives the same.",
            inputs.DEFAULT: "The file gives none, or one outside (0, 150], or its "
            "tests give several: the default of the settings.",
        },
        ("vs30_input", "borehole_diameter_origin"): {
            inputs.FROM_THE_FILE: "The file gives the diameter of the borehole.",
            inputs.DEFAULT: "The file gives none, or one not above 0: the "
            "default of the settings.",
        },
        ("vs30_estimate", "test_kind"): test_kinds,
        ("vs30_estimate", "outcome"): {
            estimate.ESTIMATED: "The combination gives an estimate: vs30_m_per_s "
            "and ln_stddev hold it.",
            estimate.NOT_ELIGIBLE: "The profile is not one the method takes (too "
            "few readings, too shallow, deep enough to need no extrapolation, or "
            "no pore pressure for a correlation that needs it), or the run's limits "
            "on where a profile starts and on its gaps withhold the estimate; "
            f"reason says why. {_THE_LIMITS}",
            estimate.FAILED: "An error arose while the correlation's profile or "
            "its Vs30 was made; reason gives it.",
        },
    }
    return {
        (table_name, column_name, word): meaning
        for (table_name, column_name), words in by_column.items()
        for word, meaning in words.items()
    }


WORDS: Mapping[tuple[str, str, str], str] = MappingProxyType(_meanings())
"""The meaning of each word of the closed sets of the four tables and of the
roles of this shape, by table, column and word."""


def words_of(role: str) -> Mapping[tuple[str, str, str], str]:
    """Give the meaning of every word of the closed sets of a file of a role.

    Parameters
    ----------
    role : str
        ``vs30 estimates`` or ``combined with vs30 estimates``.

    Returns
    -------
    Mapping[tuple[str, str, str], str]
        ``WORDS`` for the file of estimates. For a combined database with the
        estimates: the released words of the combined database, but those of
        the released roles, and ``WORDS``.

    Raises
    ------
    ValueError
        If the role is not one of ``ROLES``.
    """
    if role == VS30_ESTIMATES:
        return WORDS
    if role == COMBINED_WITH_VS30:
        return MappingProxyType(
            {
                **{
                    key: meaning
                    for key, meaning in shape.WORDS.items()
                    if key[:2] != ("build_info", "role")
                },
                **WORDS,
            }
        )
    raise ValueError(
        f"unknown role {role!r} of a file of Vs30 estimates; expected one of "
        f"{', '.join(ROLES)}"
    )
