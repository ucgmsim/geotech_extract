"""The tables of the database, declared once.

The SQL that makes a database, its data dictionary and its vocabulary are
all written from what is declared here (:mod:`geotech_extract.db.schema`),
so that none of them can say something the others do not.

Each kind of test has a table: a sounding (``cpt``), a borehole, a velocity
profile, a dilatometer test. Two databases have these tables: the one that
is used, in which each physical test stands once (``curated``), and its
companion, which holds every reading of every file (``as extracted``).

Where it sits in a run: nothing here runs by itself; other modules read
it. :mod:`geotech_extract.db.schema` makes the tables from it. The other
modules of ``db/`` (``gex build-db``), curation, ``gex combine``, the Vs30
step, :mod:`geotech_extract.read` and :mod:`geotech_extract.summary` take
the names of tables, columns and words from it. Some stages use its words in
their results too: the velocity and dilatometer stages write
``FILE_OF_THE_INVESTIGATION`` and ``AGS_FILE``, and the borehole stage
reads the soil types of ``SOIL_TYPES``. ``borehole/counts.py`` gives the
words of a refusal, which ``gex build-db`` stores (``db/boreholes.py``).
``gex build-db`` and ``gex index`` take the rasters of the models from
``MODELS``. ``parameters.py`` checks the soil unit weights of
``[parameters.vs30]`` against ``SOIL_TYPES``.

When you would change it: to add or change a table, a column, or a word of
a closed set. Read docs/changing-the-code.md ("A table or a column of the
databases") first.

Be careful: the descriptions and meanings in this file look like comments,
but they are data. The description of each column is stored in the table
``data_dictionary`` of each database that has the column, and the meaning
of each word in the table ``vocabulary``. The description of a table is not
stored in a database, but stands above its table in
``resources/schema.sql``. So a change of a column's description or of a
word's meaning changes what the new databases hold: it needs a CHANGELOG
entry and the proof that AGENTS.md (rule 8) asks for. A change of a table
or a column (a name, a type, one added or taken away) is also a new version
of the shape: raise ``SCHEMA_VERSION`` in :mod:`geotech_extract.db.schema`.
The order of ``TABLES`` is the order in which the tables are made, and the
first ids of the kinds (``TESTS``, ``ID_RANGES``) are fixed: never change
them. ``tests/db/test_shape.py`` holds the rules of the names, the units
and the descriptions.

A new soil type in ``SOIL_TYPES`` needs its row under
``[parameters.vs30.soil_unit_weights_kn_per_m3]`` in
``resources/defaults.toml``, or no ``gex`` command starts: ``cli.py``
checks the defaults when it is loaded (``parameters.vs30_parameters``).
"""

from dataclasses import dataclass, replace

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.sounding_names import SOUNDING_MATCHES

RECORD = "record"
CPT = "cpt"
BOREHOLE = "borehole"
VELOCITY_PROFILE = "velocity_profile"
DILATOMETER = "dilatometer"


@dataclass(frozen=True)
class KindOfTest:
    """A kind of test: the word for it, its table and the range of its ids.

    Attributes
    ----------
    kind : str
        The word for the kind, as ``test_kind`` columns hold it; the name
        of its table.
    id_start : int
        The first id of the kind.
    meaning : str
        What a test of the kind is, for the vocabulary of ``test_kind``.
    meaning_of_id : str
        What an id of the kind is given to, for the vocabulary of the
        kinds of id.
    has_findings : bool
        Whether its readers find values beside it (``finding``).
    """

    kind: str
    id_start: int
    meaning: str
    meaning_of_id: str
    has_findings: bool

    @property
    def table(self) -> str:
        """The table of the tests of the kind.

        Returns
        -------
        str
            Its name, which is the kind.
        """
        return self.kind

    @property
    def id_column(self) -> str:
        """The column that gives a test of the kind its id.

        Returns
        -------
        str
            ``<kind>_id``.
        """
        return f"{self.kind}_id"


TESTS = (
    KindOfTest(
        kind=CPT,
        id_start=20_000_001,
        meaning="A sounding.",
        meaning_of_id="A reading of a sounding.",
        has_findings=True,
    ),
    KindOfTest(
        kind=BOREHOLE,
        id_start=30_000_001,
        meaning="A borehole.",
        meaning_of_id="A reading of a borehole.",
        has_findings=True,
    ),
    KindOfTest(
        kind=VELOCITY_PROFILE,
        id_start=40_000_001,
        meaning="A velocity profile.",
        meaning_of_id="A velocity profile.",
        has_findings=False,
    ),
    KindOfTest(
        kind=DILATOMETER,
        id_start=50_000_001,
        meaning="A dilatometer test.",
        meaning_of_id="A dilatometer test.",
        has_findings=True,
    ),
)
"""Each kind of test, in the order in which every list of them is given."""

ID_RANGES = {RECORD: 10_000_001, **{test.kind: test.id_start for test in TESTS}}
"""The first id of each kind. Each kind has a range of its own, far above
the numbers of a source and the ids of the databases of the old shape, so
that an id looked up as one of those finds nothing."""

ID_SPAN = 10_000_000
"""How many ids a kind has before it would reach the next kind's."""

KINDS_OF_ID = tuple(ID_RANGES)
KINDS_OF_TEST = tuple(test.kind for test in TESTS)
KINDS_OF_TEST_WITH_FINDINGS = tuple(test.kind for test in TESTS if test.has_findings)

_TEST_OF = {test.kind: test for test in TESTS}


def kind_of_test(kind: str) -> KindOfTest:
    """Give a kind of test by its word.

    Parameters
    ----------
    kind : str
        One of ``KINDS_OF_TEST``.

    Returns
    -------
    KindOfTest
        The kind.

    Raises
    ------
    KeyError
        If no kind of test has the word.
    """
    return _TEST_OF[kind]


FILE_OF_THE_INVESTIGATION = "file of the investigation"
AGS_FILE = "AGS file"
AGS_FILE_DIGITISED = "AGS file digitised by the source"

LISTED_LATITUDE_AND_LONGITUDE = "listed latitude and longitude"
LISTED_NORTHING_AND_EASTING = "listed northing and easting"

LISTED = "listed"
NO_LONGER_LISTED = "no longer listed"

IN_THE_SEATING_DRIVE = "in the seating drive"
IN_THE_MAIN_DRIVE = "in the main drive"
REPORTED = "reported"

GROUNDWATER_LEVEL = "groundwater level"
COLLAPSE_DEPTH = "collapse depth"
PREDRILL_DEPTH = "predrill depth"
CONE_AREA_RATIO = "cone area ratio"
TERMINATION_REASON = "termination reason"
HAMMER_EFFICIENCY = "hammer efficiency"
QUANTITIES = (
    GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    PREDRILL_DEPTH,
    CONE_AREA_RATIO,
    TERMINATION_REASON,
    HAMMER_EFFICIENCY,
)

KINDS_OF_FINDING = (
    labels.MEASURED,
    labels.DERIVED,
    labels.STATED,
    labels.ESTIMATED,
    labels.ASSUMED,
    labels.NOT_ENCOUNTERED,
    labels.NOT_GIVEN,
    labels.REFUSED,
    *labels.REASONS,
)

IDENTICAL_READINGS = "identical readings"
NEAR_IDENTICAL_READINGS = "near-identical readings"

SAME_SOUNDING_IN_ONE_RECORD = "same sounding in one record"
AGS_AND_PDF_OF_ONE_BOREHOLE = "AGS and PDF of one borehole"
SAME_TEST_IN_A_MERGED_RECORD = "same test in a merged record"
SAME_PROFILE_IN_ONE_RECORD = "same profile in one record"
SAME_DILATOMETER_TEST_IN_ONE_RECORD = "same dilatometer test in one record"

CONSTANT_COLUMN = "constant column"
EVERY_TEST_REJECTED = "every test rejected"
PORE_PRESSURE = "pore pressure"

READING_NOT_IN_THIS_BUILD = "reading not in this build"
RECORD_SUPERSEDED = "record superseded at the source"

AS_EXTRACTED = "as extracted"
CURATED = "curated"
SITE_CONTEXT = "site context"
COMBINED = "combined"

GROUNDWATER_DEPTH = "groundwater depth"
GROUNDWATER_DEPTH_STDDEV = "standard deviation of the groundwater depth"
VS30 = "Vs30"
LN_VS30_STDDEV = "standard deviation of ln Vs30"

SOIL_TYPES = (
    "ash",
    "asphalt",
    "basalt",
    "boulders",
    "clay",
    "cobbles",
    "concrete",
    "gravel",
    "peat",
    "sand",
    "sandstone",
    "silt",
    "siltstone",
    "topsoil",
)
"""The soil types that the borehole miners read from a log's descriptions:
the words of ``soil_layer_type.soil_type``."""


@dataclass(frozen=True)
class Column:
    """A column of a table.

    Attributes
    ----------
    name : str
        The name: lower case, words joined by ``_``, the unit last.
    type : str
        ``INTEGER``, ``REAL`` or ``TEXT``. The database refuses any other
        type in the column.
    description : str
        What the column holds, in a sentence.
    unit : str
        The unit of the value; empty where it has none.
    nullable : bool
        Whether the column may be empty, which says "not given".
    words : tuple[str, ...]
        The closed set of words a text column may hold; empty for a column
        that is not limited to a set.
    form : str
        ``time`` for a text column that holds a time in UTC
        (``YYYY-MM-DDTHH:MM:SSZ``), ``day`` for one that holds a day
        (``YYYY-MM-DD``); empty otherwise. The database refuses another
        form.
    id_of : str
        For the column that gives a record or a test its id: the kind
        (a key of ``ID_RANGES``), in whose range the database holds it.
    """

    name: str
    type: str
    description: str
    unit: str = ""
    nullable: bool = True
    words: tuple[str, ...] = ()
    form: str = ""
    id_of: str = ""


@dataclass(frozen=True)
class Table:
    """A table of the database.

    Attributes
    ----------
    name : str
        The name: singular, lower case, words joined by ``_``.
    description : str
        What a row of the table is.
    columns : tuple[Column, ...]
        The columns, in order.
    key : tuple[str, ...]
        The columns that tell one row from another.
    without_rowid : bool
        Whether the rows are stored in the order of the key, with no row
        number of their own: the rows of one test then lie together.
    references : tuple[tuple[str, str, str], ...]
        For each column that names a row of another table: the column, that
        table and its column. Where two columns together name a row, each
        side lists both, separated by a comma.
    indexes : tuple[tuple[str, ...], ...]
        The columns of each index beside the key.
    unique : tuple[tuple[str, ...], ...]
        Each set of columns, beside the key, that no two rows may share.
    conditions : tuple[str, ...]
        What must hold between the columns of a row, each as a condition
        in SQL.
    """

    name: str
    description: str
    columns: tuple[Column, ...]
    key: tuple[str, ...]
    without_rowid: bool = False
    references: tuple[tuple[str, str, str], ...] = ()
    indexes: tuple[tuple[str, ...], ...] = ()
    unique: tuple[tuple[str, ...], ...] = ()
    conditions: tuple[str, ...] = ()


def _integer(
    name: str, description: str, unit: str = "", nullable: bool = True
) -> Column:
    """Declare a column of whole numbers.

    Parameters
    ----------
    name : str
        Its name.
    description : str
        One sentence on what it holds.
    unit : str, optional
        Its unit.
    nullable : bool, optional
        Whether it may be empty.

    Returns
    -------
    Column
        The column.
    """
    return Column(name, "INTEGER", description, unit, nullable)


def _real(name: str, description: str, unit: str = "", nullable: bool = True) -> Column:
    """Declare a column of numbers.

    Parameters
    ----------
    name : str
        Its name.
    description : str
        One sentence on what it holds.
    unit : str, optional
        Its unit.
    nullable : bool, optional
        Whether it may be empty.

    Returns
    -------
    Column
        The column.
    """
    return Column(name, "REAL", description, unit, nullable)


def _text(
    name: str,
    description: str,
    nullable: bool = True,
    words: tuple[str, ...] = (),
) -> Column:
    """Declare a column of text.

    Parameters
    ----------
    name : str
        Its name.
    description : str
        One sentence on what it holds.
    nullable : bool, optional
        Whether it may be empty.
    words : tuple[str, ...], optional
        The words it may hold, if it holds one of a closed set.

    Returns
    -------
    Column
        The column.
    """
    return Column(name, "TEXT", description, "", nullable, words)


def _channel(prefix: str, of_what: str) -> tuple[Column, ...]:
    """Declare the columns that say where a channel of a trace came from.

    Parameters
    ----------
    prefix : str
        The name of the channel, with which the names of the columns begin.
    of_what : str
        What the channel is, for the descriptions.

    Returns
    -------
    tuple[Column, ...]
        The header as written, the unit it states, and the factor by which
        the readings were brought to the unit of the database.
    """
    return (
        _text(
            f"{prefix}_header_as_written",
            f"The header of the column that was read as {of_what}, as the file "
            "writes it.",
        ),
        _text(
            f"{prefix}_unit_stated",
            f"The unit the file states for {of_what}; empty if it states none.",
        ),
        _real(
            f"{prefix}_factor",
            f"The factor by which {of_what} was multiplied to bring it to the "
            "unit of the database; 1 if it was left as written.",
        ),
    )


def _stated_values(test: str) -> tuple[Column, ...]:
    """Declare the columns of the values a file states beside a test.

    Parameters
    ----------
    test : str
        What the test is called in the description of the predrill depth:
        ``sounding`` or ``test``.

    Returns
    -------
    tuple[Column, ...]
        The groundwater level that was measured and the one that was
        assumed, each with how the file gives it, the depth at which the
        hole collapsed and the predrill depth.
    """
    return (
        _real(
            "measured_gwl_m",
            "The depth of the groundwater that was measured, derived or "
            "stated; never one that was assumed or estimated.",
            "m",
        ),
        _text(
            "measured_gwl_kind",
            "How the file gives measured_gwl_m.",
            words=labels.LEVEL_KINDS,
        ),
        _real(
            "assumed_gwl_m",
            "The depth of the groundwater that the investigators assumed or estimated.",
            "m",
        ),
        _text(
            "assumed_gwl_kind",
            "How the file gives assumed_gwl_m.",
            words=labels.ASSUMED_KINDS,
        ),
        _real(
            "collapse_depth_m",
            "The depth at which the hole was found collapsed.",
            "m",
        ),
        _real(
            "predrill_depth_m",
            f"The depth to which the ground was drilled out before the {test}.",
            "m",
        ),
    )


_RECORD = Table(
    "record",
    "An investigation record of a source: one upload to it, which may hold "
    "several tests.",
    (
        _integer(
            "record_id",
            "The number of the record in this database: given once, never "
            "given again, and not the number of the source.",
            nullable=False,
        ),
        _text("source", "The source the record is from.", nullable=False),
        _text(
            "source_record_id",
            "The id of the record in its source, as text.",
            nullable=False,
        ),
        _text(
            "source_type",
            "The type of investigation as the source lists it.",
            nullable=False,
        ),
        _text("investigation_name", "The source's name for the investigation."),
        _real(
            "latitude",
            "The latitude of the investigation (WGS 84); empty if the source "
            "gives no place.",
            "degrees",
        ),
        _real(
            "longitude",
            "The longitude of the investigation (WGS 84); empty if the source "
            "gives no place.",
            "degrees",
        ),
        _text(
            "position_origin",
            "Which of the places the source lists the latitude and longitude "
            "were taken from.",
            words=(LISTED_LATITUDE_AND_LONGITUDE, LISTED_NORTHING_AND_EASTING),
        ),
        _real(
            "position_discrepancy_m",
            "Where the source lists a latitude and longitude and a northing "
            "and easting: how far apart the two places are.",
            "m",
        ),
        _text(
            "investigation_date",
            "The day the investigation ended (YYYY-MM-DD); empty where the "
            "source gives none or a placeholder.",
        ),
        _text(
            "source_created_at",
            "When the source says the record was created (UTC).",
        ),
        _text(
            "source_modified_at",
            "When the source says the record was last changed (UTC).",
        ),
        _text(
            "source_status",
            "Whether the source still lists the record.",
            nullable=False,
            words=(LISTED, NO_LONGER_LISTED),
        ),
        _integer(
            "merged_into_record_id",
            "In the curated database: the record that now holds this record's "
            "tests, where it was merged into another.",
        ),
    ),
    key=("record_id",),
    references=(("merged_into_record_id", "record", "record_id"),),
    indexes=(("merged_into_record_id",),),
    unique=(("source", "source_record_id"),),
)

_CPT = Table(
    "cpt",
    "A sounding: one cone penetration test, with the values its files give "
    "beside the trace.",
    (
        _integer(
            "cpt_id",
            "The number of the sounding: that of the reading that stands for "
            "it, given once and never given again.",
            nullable=False,
        ),
        _integer("record_id", "The record the sounding is of.", nullable=False),
        _text("source_file", "The file the trace was read from.", nullable=False),
        _text(
            "source_sheet",
            "The sheet the trace was read from. A hyphen in the name of a sheet "
            'is written as an underscore. "0" for a file read as text, whatever '
            "its name, and for an AGS file: each is read as one sheet of that "
            "name.",
        ),
        _text(
            "source_location",
            "The location within the file, for a file that holds the traces of "
            "several locations.",
        ),
        _text(
            "trace_origin",
            "What kind of file the trace was read from.",
            nullable=False,
            words=(FILE_OF_THE_INVESTIGATION, AGS_FILE, AGS_FILE_DIGITISED),
        ),
        _real("min_depth_m", "The depth of the shallowest reading.", "m"),
        _real("max_depth_m", "The depth of the deepest reading.", "m"),
        _integer(
            "reading_count", "The number of readings of the trace.", nullable=False
        ),
        *_stated_values("sounding"),
        _real("cone_area_ratio", "The net area ratio of the cone, between 0 and 1."),
        _text(
            "termination_class",
            "The class of the reason the sounding ended.",
            words=labels.REASONS,
        ),
        _text(
            "termination_as_written",
            "The reason the sounding ended, as the file words it.",
        ),
    ),
    key=("cpt_id",),
    references=(("record_id", "record", "record_id"),),
    indexes=(("record_id",),),
)

_CPT_READING = Table(
    "cpt_reading",
    "One reading of a sounding's trace.",
    (
        _integer("cpt_id", "The sounding.", nullable=False),
        _integer(
            "reading_number",
            "The place of the reading in the trace, from 1 in order of depth; "
            "not kept from one build to the next.",
            nullable=False,
        ),
        _real("depth_m", "The depth of the reading.", "m", nullable=False),
        _real("qc_mpa", "The cone resistance.", "MPa"),
        _real("fs_mpa", "The sleeve friction.", "MPa"),
        _real("u2_mpa", "The pore pressure behind the cone.", "MPa"),
    ),
    key=("cpt_id", "reading_number"),
    without_rowid=True,
    references=(("cpt_id", "cpt", "cpt_id"),),
)

_CPT_TRACE_SOURCE = Table(
    "cpt_trace_source",
    "How the trace of a sounding was read from its file.",
    (
        _integer("cpt_id", "The sounding.", nullable=False),
        *_channel("depth", "the depth"),
        *_channel("qc", "the cone resistance"),
        *_channel("fs", "the sleeve friction"),
        *_channel("u2", "the pore pressure"),
        _text(
            "stated_conversions",
            "The conversions of unit that the file's own words called for.",
        ),
        _text(
            "judged_conversions",
            "The conversions of unit that the reader judged from the values, "
            "or from the unit of the sleeve friction of the same table, the file "
            "not stating the unit.",
        ),
        _text(
            "reader_marks",
            "What the reader remarked of the sheet, such as a unit in doubt.",
        ),
    ),
    key=("cpt_id",),
    references=(("cpt_id", "cpt", "cpt_id"),),
)

_BOREHOLE = Table(
    "borehole",
    "A borehole: its standard penetration tests and the layers of its log.",
    (
        _integer(
            "borehole_id",
            "The number of the borehole: that of the reading that stands for "
            "it, given once and never given again.",
            nullable=False,
        ),
        _integer("record_id", "The record the borehole is of.", nullable=False),
        _text(
            "source_file",
            "The file of the reading whose number the borehole carries.",
            nullable=False,
        ),
        _text(
            "source_file_kind",
            "The kind of that file.",
            nullable=False,
            words=("AGS", "PDF"),
        ),
        _text(
            "spt_source_file",
            "The file the tests were taken from; empty if the borehole has none.",
        ),
        _text(
            "soil_source_file",
            "The file the soil layers were taken from; empty if the borehole has none.",
        ),
        _real(
            "hammer_efficiency_percent",
            "The energy ratio of the hammer, where one figure holds for the "
            "whole borehole.",
            "%",
        ),
        _real(
            "measured_gwl_m",
            "The depth of the groundwater adopted from the water readings of "
            "the borehole.",
            "m",
        ),
        _real("borehole_diameter_mm", "The diameter of the borehole.", "mm"),
        _real("casing_diameter_mm", "The diameter of the casing.", "mm"),
    ),
    key=("borehole_id",),
    references=(("record_id", "record", "record_id"),),
    indexes=(("record_id",),),
)

_SPT_TEST = Table(
    "spt_test",
    "One standard penetration test of a borehole.",
    (
        _integer("borehole_id", "The borehole.", nullable=False),
        _integer(
            "test_number",
            "The place of the test in the borehole, from 1 in order of depth; "
            "not kept from one build to the next.",
            nullable=False,
        ),
        _real("depth_m", "The depth of the test.", "m", nullable=False),
        _integer(
            "n_value",
            "The N value: the blows of a complete main drive of 300 mm where the "
            "file gives its blows by increment; else the total the file gives "
            "(ISPT_MAIN, else ISPT_NVAL, of an AGS file; the one count of a PDF); "
            "where an AGS file gives no total, the blows of the main drive of a "
            "reported result (ISPT_REP) that is wholly the blows of the test's "
            "increments (2/3//4/5/6/7, N=22). "
            "A total of 50 or more that comes with no word of refusal is kept as "
            "it is written: it may be the count of a drive that was stopped at 50 "
            "blows. Empty where the file says or shows that the test was refused, "
            "where the main drive stopped short, and where the file does not let "
            "the count be known.",
        ),
        _text(
            "refusal",
            "Where the ground stopped the test, where the file says or shows it; "
            "empty otherwise, and where the file says it in words that its "
            "increments contradict (50 or more, or a bouncing, beside a whole "
            "main drive of fewer blows). Empty does not say that the main drive "
            "was completed: see n_value.",
            words=(IN_THE_SEATING_DRIVE, IN_THE_MAIN_DRIVE, REPORTED),
        ),
        _integer(
            "main_drive_blows",
            "The blows counted over the main drive, where the file gives its "
            "blows by increment; empty where the increments are not read or the "
            "row does not tell them apart.",
        ),
        _real(
            "main_drive_penetration_mm",
            "How far the main drive went, where the file gives its blows by "
            "increment; empty where the increments are not read or the row does "
            "not tell them apart.",
            "mm",
        ),
        _text(
            "main_as_written",
            "The blows of the main drive as the file writes them (ISPT_MAIN of "
            "an AGS file; the count read from a PDF, and where the PDF says that "
            "the test was refused, the count as it writes it: >50, 50+, 50/75mm).",
        ),
        _text(
            "nval_as_written",
            "The N value as the file writes it (ISPT_NVAL of an AGS file).",
        ),
        _text(
            "reported_as_written",
            "The result as the file reports it in words (ISPT_REP of an AGS file).",
        ),
        _real(
            "hammer_efficiency_percent",
            "The energy ratio of the hammer for this test, where the file "
            "gives it by test.",
            "%",
        ),
    ),
    key=("borehole_id", "test_number"),
    without_rowid=True,
    references=(("borehole_id", "borehole", "borehole_id"),),
    conditions=("n_value IS NULL OR refusal IS NULL",),
)

_SOIL_LAYER = Table(
    "soil_layer",
    "One layer of a borehole's log.",
    (
        _integer("borehole_id", "The borehole.", nullable=False),
        _integer(
            "layer_number",
            "The place of the layer in the log, from 1 downward by depth: by "
            "top, then by bottom (a layer without one after those of its top "
            "that have one), then in the order of the log; not kept from one "
            "build to the next. It does not correspond to "
            "density_layer.layer_number.",
            nullable=False,
        ),
        _real("top_depth_m", "The depth of the top of the layer.", "m", nullable=False),
        _real(
            "bottom_depth_m",
            "The depth of the bottom of the layer; empty where the log does "
            "not give it.",
            "m",
        ),
    ),
    key=("borehole_id", "layer_number"),
    without_rowid=True,
    references=(("borehole_id", "borehole", "borehole_id"),),
)

_SOIL_LAYER_TYPE = Table(
    "soil_layer_type",
    "A soil type that the log names for a layer; a layer can have several.",
    (
        _integer("borehole_id", "The borehole.", nullable=False),
        _integer("layer_number", "The layer of soil_layer.", nullable=False),
        _text("soil_type", "The soil type.", nullable=False, words=SOIL_TYPES),
    ),
    key=("borehole_id", "layer_number", "soil_type"),
    without_rowid=True,
    references=(
        ("borehole_id, layer_number", "soil_layer", "borehole_id, layer_number"),
    ),
)

_DENSITY_LAYER = Table(
    "density_layer",
    "A term of density or consistency that a borehole's log gives for a "
    "stretch; a stretch with several terms has a row for each. A term pairs "
    "with the soil layer of the same borehole_id, top_depth_m and "
    "bottom_depth_m (bottom_depth_m IS bottom_depth_m, as both may be "
    "empty), with both where the log describes the stretch twice; a "
    "stretch for which no soil type was read has none.",
    (
        _integer("borehole_id", "The borehole.", nullable=False),
        _integer(
            "layer_number",
            "The place of the row in the log, from 1 downward by depth as "
            "soil_layer's are, the terms of one stretch in the order of the "
            "log; not kept from one build to the next. Its own numbers: they "
            "do not correspond to soil_layer.layer_number.",
            nullable=False,
        ),
        _real(
            "top_depth_m", "The depth of the top of the stretch.", "m", nullable=False
        ),
        _real(
            "bottom_depth_m",
            "The depth of the bottom of the stretch; empty where the log does "
            "not give it.",
            "m",
        ),
        _text("density_term", "The term, as the log words it."),
    ),
    key=("borehole_id", "layer_number"),
    without_rowid=True,
    references=(("borehole_id", "borehole", "borehole_id"),),
)

_VELOCITY_PROFILE = Table(
    "velocity_profile",
    "A measured profile of wave velocity: the velocity of one wave from one "
    "column of one sheet, or from one test of an AGS file.",
    (
        _integer(
            "velocity_profile_id",
            "The number of the profile, given once and never given again.",
            nullable=False,
        ),
        _integer("record_id", "The record the profile is of.", nullable=False),
        _text("wave_type", "The wave.", nullable=False, words=("S", "P")),
        _text(
            "depth_kind",
            "Whether each reading is of an interval or of one depth.",
            nullable=False,
            words=("interval", "point"),
        ),
        _text(
            "sounding_match",
            "Whether the sheet of the profile is known to be of the record's "
            "own investigation.",
            nullable=False,
            words=SOUNDING_MATCHES,
        ),
        _text("source_file", "The file the profile was read from.", nullable=False),
        _text(
            "source_sheet",
            "The sheet the profile was read from; empty for a file without "
            "sheets; the group of readings of an AGS file.",
        ),
        _text(
            "source_column",
            "The header of the column of velocities, as the file writes it.",
            nullable=False,
        ),
        _text(
            "source_location",
            "The location and the test within an AGS file, as the file names "
            "them; empty for a profile of a sheet.",
        ),
        _text(
            "source_kind",
            "What kind of file the profile was read from.",
            nullable=False,
            words=(FILE_OF_THE_INVESTIGATION, AGS_FILE),
        ),
        _text(
            "test_comment",
            "The comment the file gives about its test, word for word.",
        ),
    ),
    key=("velocity_profile_id",),
    references=(("record_id", "record", "record_id"),),
    indexes=(("record_id",),),
)

_VELOCITY_READING = Table(
    "velocity_reading",
    "One reading of a velocity profile.",
    (
        _integer("velocity_profile_id", "The profile.", nullable=False),
        _integer(
            "reading_number",
            "The place of the reading in the profile, from 1; not kept from "
            "one build to the next.",
            nullable=False,
        ),
        _real("top_depth_m", "The top of the interval, in an interval profile.", "m"),
        _real(
            "bottom_depth_m", "The bottom of the interval, in an interval profile.", "m"
        ),
        _real("depth_m", "The depth the file gives, in a point profile.", "m"),
        _real("velocity_m_per_s", "The wave velocity.", "m/s", nullable=False),
        _real(
            "lower_bound_m_per_s",
            "The lower bound the file gives for the velocity, if any.",
            "m/s",
        ),
        _real(
            "upper_bound_m_per_s",
            "The upper bound the file gives for the velocity, if any.",
            "m/s",
        ),
    ),
    key=("velocity_profile_id", "reading_number"),
    without_rowid=True,
    references=(("velocity_profile_id", "velocity_profile", "velocity_profile_id"),),
)

_DILATOMETER = Table(
    "dilatometer",
    "A flat dilatometer test: the readings of one push of the blade, with the "
    "values its file gives beside them.",
    (
        _integer(
            "dilatometer_id",
            "The number of the test, given once and never given again.",
            nullable=False,
        ),
        _integer("record_id", "The record the test is of.", nullable=False),
        _text(
            "sounding_match",
            "Whether the test is known to be of the record's own investigation.",
            nullable=False,
            words=SOUNDING_MATCHES,
        ),
        _text("source_file", "The file the test was read from.", nullable=False),
        _text(
            "source_sheet",
            "The sheet the readings were read from, as the file names it; the "
            "group of readings of an AGS file.",
        ),
        _text(
            "test_name",
            "The name the file gives the test, as written; the location of an "
            "AGS file.",
        ),
        _text(
            "push",
            "Which push of the test the readings are of, as the file writes "
            "it, where the file numbers them; the test of an AGS file.",
        ),
        _text(
            "source_kind",
            "What kind of file the test was read from.",
            nullable=False,
            words=(FILE_OF_THE_INVESTIGATION, AGS_FILE),
        ),
        _real(
            "membrane_calibration_a_kpa",
            "The calibration of the membrane for the reading A (delta A).",
            "kPa",
        ),
        _real(
            "membrane_calibration_b_kpa",
            "The calibration of the membrane for the reading B (delta B).",
            "kPa",
        ),
        _text(
            "test_comment",
            "The comment the file gives about its test, word for word.",
        ),
        _text(
            "reader_marks",
            "What the reader remarked of the test or did to its values, such "
            "as readings stored in another unit than headed, or under other "
            "headings than the file's.",
        ),
        *_stated_values("test"),
    ),
    key=("dilatometer_id",),
    references=(("record_id", "record", "record_id"),),
    indexes=(("record_id",),),
)

_DILATOMETER_READING = Table(
    "dilatometer_reading",
    "One reading of a dilatometer test: what was read at one depth, and the "
    "pressures the file corrects it to.",
    (
        _integer("dilatometer_id", "The test.", nullable=False),
        _integer(
            "reading_number",
            "The place of the reading in the test, from 1 in the order of the "
            "file; not kept from one build to the next.",
            nullable=False,
        ),
        _real("depth_m", "The depth of the reading.", "m", nullable=False),
        _real(
            "a_kpa",
            "The reading A: the pressure at which the membrane lifts off.",
            "kPa",
        ),
        _real(
            "b_kpa",
            "The reading B: the pressure at which the centre of the membrane "
            "has moved 1.1 mm.",
            "kPa",
        ),
        _real(
            "c_kpa",
            "The reading C: the pressure at which the membrane closes again.",
            "kPa",
        ),
        _real("p0_kpa", "The corrected first reading, as the file gives it.", "kPa"),
        _real("p1_kpa", "The corrected second reading, as the file gives it.", "kPa"),
        _real("p2_kpa", "The corrected third reading, as the file gives it.", "kPa"),
    ),
    key=("dilatometer_id", "reading_number"),
    without_rowid=True,
    references=(("dilatometer_id", "dilatometer", "dilatometer_id"),),
)

_FINDING = Table(
    "finding",
    "A value that a reader found beside a test, whether or not it became the "
    "value of the test.",
    (
        _integer(
            "finding_id",
            "The number of the finding within this build; not kept from one "
            "build to the next.",
            nullable=False,
        ),
        _integer("record_id", "The record in whose file it was found.", nullable=False),
        _text(
            "test_kind",
            "The kind of test the finding is of.",
            nullable=False,
            words=KINDS_OF_TEST_WITH_FINDINGS,
        ),
        _text("source_file", "The file it was read from.", nullable=False),
        _text(
            "source_sheet",
            "The sheet it was read from. For a finding of a sounding, a hyphen "
            'in the name of a sheet is written as an underscore, and "0" for a '
            "file read as text, whatever its name, which is read as one sheet "
            "of that name; the group of an AGS file of a dilatometer test; "
            "empty for a finding of a borehole.",
        ),
        _integer(
            "label_row",
            "The row of the value's label in the sheet, from 0 (of a file read "
            "as text, its line); empty for a finding of a borehole, and of an "
            "AGS file.",
        ),
        _integer(
            "label_column",
            "The column of the value's label in the sheet, from 0 (of a file "
            "read as text, its cell in the line); empty for a finding of a "
            "borehole, and of an AGS file.",
        ),
        _text("quantity", "What the value is of.", nullable=False, words=QUANTITIES),
        _real(
            "value",
            "The value: a depth in metres, a ratio, or a percentage; empty "
            "for a reason, and for a finding that there is no value.",
        ),
        _text(
            "kind",
            "What kind of figure it is; for a reason, its class.",
            nullable=False,
            words=KINDS_OF_FINDING,
        ),
        _text("label_as_written", "The label of the value, as the file writes it."),
        _text("value_as_written", "The value, as the file writes it."),
        _text(
            "note",
            "What was done to the value as written, or why there is none.",
        ),
    ),
    key=("finding_id",),
    references=(("record_id", "record", "record_id"),),
    indexes=(("record_id",),),
)

_VALUE_SOURCE = Table(
    "value_source",
    "The finding that gave a value of a test: one finding can give its value "
    "to several tests of a record.",
    (
        _text(
            "test_kind",
            "The kind of test.",
            nullable=False,
            words=KINDS_OF_TEST_WITH_FINDINGS,
        ),
        _integer(
            "test_id",
            "The cpt_id, borehole_id or dilatometer_id of the test.",
            nullable=False,
        ),
        _integer("finding_id", "The finding.", nullable=False),
        _text("quantity", "What the value is of.", nullable=False, words=QUANTITIES),
    ),
    key=("test_kind", "test_id", "finding_id"),
    without_rowid=True,
    references=(("finding_id", "finding", "finding_id"),),
    indexes=(("finding_id",),),
)

RELEASE_COMMIT_NOTE = (
    " Where the package ran as an installed release, this holds v and its "
    "version, such as v1.0.0: the name of the release's tag, which names a "
    "commit; package_version is exact there. Where it ran from a checkout, "
    "this column is the exact one: package_version is fixed when the "
    "environment is installed, and can be out of date."
)
"""What a ``git_commit`` description adds about an installed release."""

_CURATION_RUN = Table(
    "curation_run",
    "The run that made the curated database from its companion.",
    (
        _integer("run_id", "The number of the run.", nullable=False),
        _text("started_at", "When the run began (UTC).", nullable=False),
        _text("finished_at", "When the run ended (UTC)."),
        _text(
            "package_version", "The version of the package that ran.", nullable=False
        ),
        _text(
            "git_commit",
            "The commit of the package that ran. (uncommitted changes) after it: "
            "the checkout it ran from had changes not committed, so the code that "
            "ran is not that commit's. The package writes the mark since its "
            "commit of 2026-12-04T21:31Z: a bare commit older than that, as in "
            "any run before then, says nothing of its checkout; package_version "
            "does not tell which." + RELEASE_COMMIT_NOTE,
            nullable=False,
        ),
        _text("settings", "The settings of the run, as JSON.", nullable=False),
    ),
    key=("run_id",),
)

_MERGED_RECORD = Table(
    "merged_record",
    "A record whose tests another record now holds, because the two hold the "
    "same test.",
    (
        _integer("merged_record_id", "The record that was merged.", nullable=False),
        _integer("into_record_id", "The record that holds its tests.", nullable=False),
        _text(
            "rule",
            "The rule by which the two were found to hold the same test.",
            nullable=False,
            words=(IDENTICAL_READINGS, NEAR_IDENTICAL_READINGS),
        ),
        _real("distance_m", "How far apart the two records are listed.", "m"),
        _text("evidence", "What the rule compared, as JSON."),
    ),
    key=("merged_record_id",),
    references=(
        ("merged_record_id", "record", "record_id"),
        ("into_record_id", "record", "record_id"),
    ),
    indexes=(("into_record_id",),),
)

_MERGED_TEST = Table(
    "merged_test",
    "A reading that is not a row of its own, because another reading stands "
    "for the same test.",
    (
        _text("test_kind", "The kind of test.", nullable=False, words=KINDS_OF_TEST),
        _integer(
            "merged_test_id",
            "The number of the reading that was merged.",
            nullable=False,
        ),
        _integer(
            "into_test_id", "The number of the test that stands for it.", nullable=False
        ),
        _text(
            "rule",
            "Why the two are one test.",
            nullable=False,
            words=(
                SAME_SOUNDING_IN_ONE_RECORD,
                AGS_AND_PDF_OF_ONE_BOREHOLE,
                SAME_TEST_IN_A_MERGED_RECORD,
                SAME_PROFILE_IN_ONE_RECORD,
                SAME_DILATOMETER_TEST_IN_ONE_RECORD,
            ),
        ),
        _text("evidence", "What the rule compared, as JSON."),
    ),
    key=("test_kind", "merged_test_id"),
    without_rowid=True,
    indexes=(("test_kind", "into_test_id"),),
)

_REJECTED_TEST = Table(
    "rejected_test",
    "A reading that was left out of the curated database for a fault of its data.",
    (
        _text("test_kind", "The kind of test.", nullable=False, words=KINDS_OF_TEST),
        _integer("test_id", "The number of the reading.", nullable=False),
        _integer("record_id", "The record it is of.", nullable=False),
        _text(
            "reason", "Why it was left out.", nullable=False, words=(CONSTANT_COLUMN,)
        ),
        _text("detail", "What was found, as JSON."),
    ),
    key=("test_kind", "test_id"),
    without_rowid=True,
    indexes=(("record_id",),),
)

_REJECTED_RECORD = Table(
    "rejected_record",
    "A record that has no row in the curated database, because every one of "
    "its readings was left out.",
    (
        _integer("record_id", "The record.", nullable=False),
        _text(
            "reason",
            "Why it has no row.",
            nullable=False,
            words=(EVERY_TEST_REJECTED,),
        ),
        _integer(
            "tests_rejected", "How many of its readings were left out.", nullable=False
        ),
    ),
    key=("record_id",),
)

_EMPTIED_CHANNEL = Table(
    "emptied_channel",
    "A channel of a sounding that the curated database holds empty, because "
    "every reading of it had one value: it was not measured.",
    (
        _integer("cpt_id", "The sounding.", nullable=False),
        _text(
            "channel",
            "The channel that is empty.",
            nullable=False,
            words=(PORE_PRESSURE,),
        ),
        _real(
            "constant_value_mpa",
            "The one value every reading of the channel had.",
            "MPa",
            nullable=False,
        ),
        _integer("reading_count", "How many readings had that value.", nullable=False),
    ),
    key=("cpt_id", "channel"),
    without_rowid=True,
    references=(("cpt_id", "cpt", "cpt_id"),),
)


@dataclass(frozen=True)
class Model:
    """A model of which the site context gives a value at each record.

    Attributes
    ----------
    name : str
        The name of the model's value in the database.
    quantity : str
        What the value is (a word of ``model.quantity``).
    unit : str
        Its unit; empty where it has none.
    citation : str
        Where the model is published.
    index_column : str
        The column of the record index that holds the value.
    raster : str
        The name by which the configuration gives the raster the value
        is sampled from.
    """

    name: str
    quantity: str
    unit: str
    citation: str
    index_column: str
    raster: str


MODELS = (
    Model(
        name="westerhoff_2018_gwl",
        quantity=GROUNDWATER_DEPTH,
        unit="m",
        citation="Westerhoff et al. (2018)",
        index_column="model_gwl_westerhoff_2018_m",
        raster="westerhoff_2018_gwl",
    ),
    Model(
        name="nlm_2025_gwl",
        quantity=GROUNDWATER_DEPTH,
        unit="m",
        citation="National Liquefaction Model (2025)",
        index_column="model_gwl_nlm_2025_m",
        raster="nlm_2025_gwd",
    ),
    Model(
        name="nlm_2025_gwl_stddev",
        quantity=GROUNDWATER_DEPTH_STDDEV,
        unit="m",
        citation="National Liquefaction Model (2025)",
        index_column="model_gwl_nlm_2025_stddev_m",
        raster="nlm_2025_gw_std",
    ),
    Model(
        name="foster_2019_vs30",
        quantity=VS30,
        unit="m/s",
        citation="Foster et al. (2019)",
        index_column="model_vs30_foster_2019_m_per_s",
        raster="foster_2019_vs30",
    ),
    Model(
        name="foster_2019_vs30_stddev",
        quantity=LN_VS30_STDDEV,
        unit="",
        citation="Foster et al. (2019)",
        index_column="model_vs30_stddev_foster_2019_ln",
        raster="foster_2019_vs30",
    ),
)
"""The models whose value at each record the site context holds: those the
record index samples."""

_RECORD_PLACE_NAME = Table(
    "record_place_name",
    "The names of the place of a record, as the boundary files that the "
    "build was given write them (those of Land Information New Zealand for "
    "the records of New Zealand).",
    (
        _integer("record_id", "The record.", nullable=False),
        _text(
            "region",
            "The land district the record lies in (North Auckland, Canterbury): "
            "a district of the land register, not the region of a regional "
            "council.",
        ),
        _text(
            "district",
            "The territorial authority of the locality the record lies in "
            "(Christchurch City), with its macrons; where the locality lies in "
            "several, all of them, joined by a comma and a space.",
        ),
        _text(
            "city",
            "The major locality that the locality of the record belongs to "
            "(Christchurch), in the spelling without macrons.",
        ),
        _text(
            "suburb",
            "The suburb or locality the record lies in (Aranui), in the "
            "spelling without macrons.",
        ),
    ),
    key=("record_id",),
)

PLACE_COLUMNS = tuple(
    column.name for column in _RECORD_PLACE_NAME.columns if column.name != "record_id"
)
"""The names of the place of a record, from the widest to the narrowest: the
columns of ``record_place_name`` beside the record. The record index has a
column of each."""

_MODEL = Table(
    "model",
    "A model of which this database holds the value at each record.",
    (
        _text("model", "The name of the model's value.", nullable=False),
        _text(
            "quantity",
            "What the value is.",
            nullable=False,
            words=(GROUNDWATER_DEPTH, GROUNDWATER_DEPTH_STDDEV, VS30, LN_VS30_STDDEV),
        ),
        _text("unit", "The unit of the value; empty where it has none."),
        _text("citation", "Where the model is published."),
        _text(
            "raster_file",
            "The name of the raster file the values were sampled from.",
            nullable=False,
        ),
        _text("raster_sha256", "The SHA-256 of that file.", nullable=False),
    ),
    key=("model",),
)

_RECORD_MODEL_VALUE = Table(
    "record_model_value",
    "The value of a model at the place of a record.",
    (
        _integer("record_id", "The record.", nullable=False),
        _text("model", "The model.", nullable=False),
        _real("value", "The value, in the unit of the model.", nullable=False),
    ),
    key=("record_id", "model"),
    without_rowid=True,
    references=(("model", "model", "model"),),
)

_RETIRED_ID = Table(
    "retired_id",
    "An id that an earlier build gave to a record or a reading that is not in "
    "this build.",
    (
        _text("kind", "What the id was of.", nullable=False, words=KINDS_OF_ID),
        _integer("id", "The id.", nullable=False),
        _integer(
            "record_id",
            "The record it belonged to.",
        ),
        _text(
            "was",
            "What it was: the source and its record id, and for a reading the "
            "file and sheet.",
            nullable=False,
        ),
        _text("last_build_id", "The last build that held it.", nullable=False),
        _text(
            "reason",
            "Why it is not in this build.",
            nullable=False,
            words=(READING_NOT_IN_THIS_BUILD, RECORD_SUPERSEDED),
        ),
    ),
    key=("kind", "id"),
    without_rowid=True,
)

_ID_REGISTRY = Table(
    "id_registry",
    "Every id ever given, with what it was given to: a copy of the registry "
    "from which the next build numbers.",
    (
        _text("kind", "What the id is of.", nullable=False, words=KINDS_OF_ID),
        _integer("id", "The id.", nullable=False),
        _text("source", "The source of the record.", nullable=False),
        _text(
            "source_record_id", "The id of the record in its source.", nullable=False
        ),
        _text(
            "source_created_at",
            "When the source says the record was created; with the two "
            "before it, what a record is known by.",
        ),
        _text(
            "reading_key",
            "What a reading is known by within its record, as a JSON list; "
            "an empty list for a record.",
            nullable=False,
        ),
        _text(
            "fingerprint",
            "A fingerprint of the content of a reading, by which it is known "
            "under another file name.",
        ),
        _text("first_build_id", "The build that gave the id.", nullable=False),
        _text("last_build_id", "The last build that held it.", nullable=False),
    ),
    key=("kind", "id"),
    without_rowid=True,
)

_BUILD_INFO = Table(
    "build_info",
    "What this database is and how it was built: one row.",
    (
        _text(
            "build_id",
            "The id of the build, shared by the databases of one build.",
            nullable=False,
        ),
        _text(
            "role",
            "Which of the databases of a build this is.",
            nullable=False,
            words=(AS_EXTRACTED, CURATED, SITE_CONTEXT, COMBINED),
        ),
        _integer(
            "schema_version",
            "The version of the shape of the database.",
            nullable=False,
        ),
        _text(
            "package_version",
            "The version of the package that built it.",
            nullable=False,
        ),
        _text(
            "git_commit",
            "The commit of the package that built it. (uncommitted changes) after "
            "it: the checkout it was built from had changes not committed, so the "
            "code that ran is not that commit's. (results not made by this commit) "
            "after it: the record index or a result of the extraction that it was "
            "built from was made by another commit, or from a checkout with "
            "changes. Both: (uncommitted changes; results not made by this "
            "commit). The package writes the first mark since its commit of "
            "2026-12-04T21:31Z, the second since its commit of "
            "2026-12-04T21:50Z: a bare commit older than these, as in any "
            "database built before then (built_at), says nothing of its checkout "
            "or of the code its results were made by; package_version does not "
            "tell which." + RELEASE_COMMIT_NOTE,
            nullable=False,
        ),
        _text("built_at", "When it was built (UTC).", nullable=False),
        _text(
            "catalog",
            "The catalog of records the build is based on: its file name and SHA-256.",
            nullable=False,
        ),
        _text("settings", "The settings of the build, as JSON.", nullable=False),
    ),
    key=("build_id",),
)

_DATA_DICTIONARY = Table(
    "data_dictionary",
    "Every column of the database, with its unit and what it holds.",
    (
        _text("table_name", "The table.", nullable=False),
        _text("column_name", "The column.", nullable=False),
        _text("declared_type", "The type of the column.", nullable=False),
        _text("unit", "The unit of the column; empty where it has none."),
        _text("description", "What the column holds.", nullable=False),
    ),
    key=("table_name", "column_name"),
    without_rowid=True,
)

_VOCABULARY = Table(
    "vocabulary",
    "Every word of every closed set of words, with its meaning.",
    (
        _text("table_name", "The table.", nullable=False),
        _text("column_name", "The column that holds the word.", nullable=False),
        _text("word", "The word.", nullable=False),
        _text("meaning", "What the word means.", nullable=False),
    ),
    key=("table_name", "column_name", "word"),
    without_rowid=True,
)

_TIMES = (
    ("record", "source_created_at"),
    ("record", "source_modified_at"),
    ("curation_run", "started_at"),
    ("curation_run", "finished_at"),
    ("id_registry", "source_created_at"),
    ("build_info", "built_at"),
)
"""The columns that hold a time in UTC."""

_DAYS = (("record", "investigation_date"),)
"""The columns that hold a day."""

_IDS = {
    (RECORD, "record_id"): RECORD,
    **{(test.table, test.id_column): test.kind for test in TESTS},
}
"""The columns that give a record or a test its id, and the kind of each."""


def _marked(declared: Table) -> Table:
    """Mark the columns of a table that hold a time, a day or an id.

    Parameters
    ----------
    declared : Table
        A table as it is declared above.

    Returns
    -------
    Table
        The table with ``form`` and ``id_of`` set on those of its columns
        that ``_TIMES``, ``_DAYS`` and ``_IDS`` name.
    """
    columns = []
    for column in declared.columns:
        place = (declared.name, column.name)
        form = "time" if place in _TIMES else "day" if place in _DAYS else ""
        columns.append(replace(column, form=form, id_of=_IDS.get(place, "")))
    return replace(declared, columns=tuple(columns))


TABLES: tuple[Table, ...] = tuple(
    _marked(declared)
    for declared in (
        _RECORD,
        _CPT,
        _CPT_READING,
        _CPT_TRACE_SOURCE,
        _BOREHOLE,
        _SPT_TEST,
        _SOIL_LAYER,
        _SOIL_LAYER_TYPE,
        _DENSITY_LAYER,
        _VELOCITY_PROFILE,
        _VELOCITY_READING,
        _DILATOMETER,
        _DILATOMETER_READING,
        _FINDING,
        _VALUE_SOURCE,
        _CURATION_RUN,
        _MERGED_RECORD,
        _MERGED_TEST,
        _REJECTED_TEST,
        _REJECTED_RECORD,
        _EMPTIED_CHANNEL,
        _RECORD_PLACE_NAME,
        _MODEL,
        _RECORD_MODEL_VALUE,
        _RETIRED_ID,
        _ID_REGISTRY,
        _BUILD_INFO,
        _DATA_DICTIONARY,
        _VOCABULARY,
    )
)
"""Every table, in an order in which each can be made after those it names."""

_TABLE_OF = {declared.name: declared for declared in TABLES}

_OF_THE_SITE_CONTEXT = ("record_place_name", "model", "record_model_value")
_SELF_DESCRIPTION = ("build_info", "data_dictionary", "vocabulary")

MODEL_VALUES_VIEW = "record_model_values"
"""The view of a database with the site context that gives one row for each
record and one column for each model."""


def tables_of(role: str) -> tuple[Table, ...]:
    """Give the tables that a database of one role holds (as extracted, curated, ...).

    Parameters
    ----------
    role : str
        ``as extracted``, ``curated``, ``site context`` or ``combined``.

    Returns
    -------
    tuple[Table, ...]
        For a database of the tests (as extracted, curated): every table
        but those of the site context. For the site context: its three
        tables and those by which a database describes itself. For a
        combined database: every table.

    Raises
    ------
    ValueError
        If the role is not one of the four.
    """
    if role == COMBINED:
        return TABLES
    if role == SITE_CONTEXT:
        names = (*_OF_THE_SITE_CONTEXT, *_SELF_DESCRIPTION)
        return tuple(declared for declared in TABLES if declared.name in names)
    if role in (AS_EXTRACTED, CURATED):
        return tuple(
            declared for declared in TABLES if declared.name not in _OF_THE_SITE_CONTEXT
        )
    raise ValueError(
        f"unknown role {role!r} of a database; expected one of "
        f"{AS_EXTRACTED}, {CURATED}, {SITE_CONTEXT}, {COMBINED}"
    )


def table(name: str) -> Table:
    """Give the table of a name.

    Parameters
    ----------
    name : str
        The name of a table of ``TABLES``.

    Returns
    -------
    Table
        The table.

    Raises
    ------
    KeyError
        If no table has the name.
    """
    return _TABLE_OF[name]


_KIND_OF_ID = {
    RECORD: "A record.",
    **{test.kind: test.meaning_of_id for test in TESTS},
}
_KIND_OF_TEST = {test.kind: test.meaning for test in TESTS}
_KIND_OF_LEVEL = {
    labels.MEASURED: "The file says the level was measured (dipped).",
    labels.DERIVED: "The file says the level was derived, as from the pore "
    "pressure of the sounding.",
    labels.STATED: "The file gives the level and does not say how it was got.",
    labels.ESTIMATED: "The file says the level was estimated.",
    labels.ASSUMED: "The file says the level was assumed.",
}
_CLASS_OF_REASON = {
    labels.TARGET_DEPTH: "The sounding reached the depth it was meant to.",
    labels.TIP_RESISTANCE: "The cone resistance reached the limit.",
    labels.TOTAL_LOAD: "The total load or thrust reached the limit.",
    labels.SLEEVE_FRICTION: "The sleeve friction reached the limit.",
    labels.INCLINATION: "The cone leaned too far.",
    labels.ANCHOR_OR_REACTION: "The anchors or the reaction of the rig gave way.",
    labels.RODS: "The rods bent or were at risk.",
    labels.REFUSAL: "The file says the sounding was refused and not by what.",
    labels.OTHER: "Another reason, which termination_as_written gives.",
    labels.TARGET_NOT_REACHED: "The file says the target depth was not reached "
    "and not why.",
}
_QUANTITY = {
    GROUNDWATER_LEVEL: "The depth of the groundwater.",
    COLLAPSE_DEPTH: "The depth at which the hole was found collapsed.",
    PREDRILL_DEPTH: "The depth to which the ground was drilled out before the "
    "sounding or the dilatometer test.",
    CONE_AREA_RATIO: "The net area ratio of the cone.",
    TERMINATION_REASON: "The reason the sounding ended.",
    HAMMER_EFFICIENCY: "The energy ratio of the hammer, in percent.",
}
_KIND_OF_FINDING = {
    **_KIND_OF_LEVEL,
    labels.NOT_ENCOUNTERED: "The file says no groundwater was met.",
    labels.NOT_GIVEN: "The file has the label and no value under it.",
    labels.REFUSED: "A value was read and not accepted; the note says why.",
    **_CLASS_OF_REASON,
}
_SOIL_TYPE = {
    soil_type: f"The log names {soil_type} in the layer." for soil_type in SOIL_TYPES
}


def _meanings() -> dict[tuple[str, str, str], str]:
    """Give the meaning of every word of every closed set.

    Returns
    -------
    dict[tuple[str, str, str], str]
        For each table, column and word: what the word means.
    """
    by_column: dict[tuple[str, str], dict[str, str]] = {
        ("record", "position_origin"): {
            LISTED_LATITUDE_AND_LONGITUDE: "The source lists a latitude and "
            "longitude for the record.",
            LISTED_NORTHING_AND_EASTING: "The source lists no latitude and "
            "longitude; they were worked out from its northing and easting.",
        },
        ("record", "source_status"): {
            LISTED: "The source lists the record.",
            NO_LONGER_LISTED: "The source listed the record once and no longer "
            "does; its files were got while it did.",
        },
        ("cpt", "trace_origin"): {
            FILE_OF_THE_INVESTIGATION: "A file the investigators made: a "
            "workbook, a text file, a logger's file.",
            AGS_FILE: "An AGS file, read because no other file of the record "
            "gave the trace.",
            AGS_FILE_DIGITISED: "An AGS file that the source made itself by "
            "digitising the other files of the record.",
        },
        ("cpt", "measured_gwl_kind"): {
            word: _KIND_OF_LEVEL[word] for word in labels.LEVEL_KINDS
        },
        ("cpt", "assumed_gwl_kind"): {
            word: _KIND_OF_LEVEL[word] for word in labels.ASSUMED_KINDS
        },
        ("cpt", "termination_class"): _CLASS_OF_REASON,
        ("borehole", "source_file_kind"): {
            "AGS": "An AGS file: the data as the investigators exchanged them.",
            "PDF": "A PDF of the borehole's log, read from its text.",
        },
        ("spt_test", "refusal"): {
            IN_THE_SEATING_DRIVE: "The ground stopped the sampler in the first "
            "150 mm, so no main drive was driven.",
            IN_THE_MAIN_DRIVE: "The ground stopped the sampler in the main "
            "drive, short of 300 mm.",
            REPORTED: "The file says the test was refused, in words or by its "
            "totals (ISPT_MAIN 0 beside an ISPT_NVAL of 50 or more), or a PDF "
            "log's lines show its main drive stopped short or never begun, and "
            "not where.",
        },
        ("soil_layer_type", "soil_type"): _SOIL_TYPE,
        ("velocity_profile", "wave_type"): {
            "S": "A shear wave.",
            "P": "A pressure wave.",
        },
        ("velocity_profile", "depth_kind"): {
            "interval": "Each reading has a top and a bottom depth.",
            "point": "Each reading has the one depth the file gives.",
        },
        ("velocity_profile", "sounding_match"): {
            "matched": "The name of the sheet, or of the location of an AGS "
            "file, agrees with the record's investigation name.",
            "only": "The name says nothing and no other sheet of the file "
            "has a profile (in an AGS file: no other location).",
            "unmatched": "The name says nothing and other sheets of the file "
            "have profiles too (in an AGS file: other locations).",
        },
        ("velocity_profile", "source_kind"): {
            FILE_OF_THE_INVESTIGATION: "A spreadsheet or text file of the "
            "investigation.",
            AGS_FILE: "An AGS file, read because no spreadsheet of the record "
            "gave a shear wave profile.",
        },
        ("dilatometer", "sounding_match"): {
            "matched": "The name of the sheet, or the name the file gives the "
            "test, agrees with the record's investigation name.",
            "only": "The names say nothing and the file gives no other test "
            "(an AGS file: the tests of no other location).",
            "unmatched": "The names say nothing and the file gives other tests "
            "too (an AGS file: those of other locations).",
        },
        ("dilatometer", "source_kind"): {
            FILE_OF_THE_INVESTIGATION: "A workbook of the investigation.",
            AGS_FILE: "An AGS file, read because no workbook of the record "
            "gave a test.",
        },
        ("dilatometer", "measured_gwl_kind"): {
            word: _KIND_OF_LEVEL[word] for word in labels.LEVEL_KINDS
        },
        ("dilatometer", "assumed_gwl_kind"): {
            word: _KIND_OF_LEVEL[word] for word in labels.ASSUMED_KINDS
        },
        ("finding", "test_kind"): {
            word: _KIND_OF_TEST[word] for word in KINDS_OF_TEST_WITH_FINDINGS
        },
        ("finding", "quantity"): _QUANTITY,
        ("finding", "kind"): _KIND_OF_FINDING,
        ("value_source", "test_kind"): {
            word: _KIND_OF_TEST[word] for word in KINDS_OF_TEST_WITH_FINDINGS
        },
        ("value_source", "quantity"): _QUANTITY,
        ("merged_record", "rule"): {
            IDENTICAL_READINGS: "A test of each record has exactly the same readings.",
            NEAR_IDENTICAL_READINGS: "A test of each record has readings that "
            "agree within the tolerances of the run, and the records agree in "
            "place and date. Two logs of SPT tests agree test against test, "
            "paired by depth within 0.25 m with every test in the depths both "
            "reach paired, a refused test by the figure its file writes.",
        },
        ("merged_test", "test_kind"): _KIND_OF_TEST,
        ("merged_test", "rule"): {
            SAME_SOUNDING_IN_ONE_RECORD: "Two files or sheets of one record "
            "hold the same sounding. The sounding that stands holds each value "
            "beside the trace that is chosen among its copies and the sheets "
            "of values weighed with it as the values of a record are chosen: "
            "a level measured, then derived, then stated; a predrill depth that the "
            "sounding's trace does not contradict, then a 0, then a depth that "
            "it contradicts (at least half of the readings more than 0.1 m "
            "above the depth read a cone resistance above 1 MPa, or the trace "
            "ends more than 0.1 m above it; a contradicted depth is kept where "
            "no 0 and no depth the trace does not contradict is stated beside "
            "it, and a sheet that states a 0 and a depth itself is judged so "
            "too); an area ratio stated by name "
            "before the factor of a logging program; a reason under a label of "
            "its own before one in "
            "a remark, and either before a target depth that was not reached; "
            "then the value of the sheet of the trace, then the value most "
            "sheets state, then the first sheet's. Where they state "
            "different values, reports/curation/value_conflicts.csv gives each "
            "with its sheet, the one kept and why. Then a sounding takes a "
            "value it states none of only from copies of itself, and in a "
            "record of one sounding from the record's sheets of values; never "
            "from another sounding of its record. A sheet of values of a file "
            "is weighed with the sounding of that file that its name ties it "
            "to (the one whose sheet's name, less its generic words and with "
            "its labels read as their numbers and letters, leaves the same, "
            "else the only one whose name leaves that and more), else with the "
            "first sounding of the file that stands; one tied to a sounding the "
            "quality filter rejects is weighed with none that stands, as the "
            "sheets of values of a file whose only sounding is rejected are; the "
            "README gives the rule.",
            AGS_AND_PDF_OF_ONE_BOREHOLE: "The AGS file and the PDF of one "
            "record are readings of the same borehole.",
            SAME_TEST_IN_A_MERGED_RECORD: "The reading is of a record that "
            "was merged into another, which holds the same test. A sounding "
            "that stands keeps each value it states, a predrill depth of 0 "
            "too, and takes from its copy only a value it states none of; "
            "reports/curation/value_conflicts.csv gives each value the two "
            "state differently.",
            SAME_PROFILE_IN_ONE_RECORD: "Two files or sheets of one record "
            "hold the same velocity profile.",
            SAME_DILATOMETER_TEST_IN_ONE_RECORD: "Two files or sheets of one "
            "record hold the same dilatometer test.",
        },
        ("rejected_test", "test_kind"): _KIND_OF_TEST,
        ("rejected_test", "reason"): {
            CONSTANT_COLUMN: "The depth, the cone resistance or the sleeve "
            "friction has one value in every reading: the trace was not read "
            "rightly, or is no measurement.",
        },
        ("rejected_record", "reason"): {
            EVERY_TEST_REJECTED: "Every reading of the record was left out, "
            "and its files give nothing else.",
        },
        ("emptied_channel", "channel"): {
            PORE_PRESSURE: "The pore pressure (u2_mpa of cpt_reading).",
        },
        ("retired_id", "kind"): _KIND_OF_ID,
        ("retired_id", "reason"): {
            READING_NOT_IN_THIS_BUILD: "The files of this build did not give "
            "the reading: its file is gone or changed, or is no longer read.",
            RECORD_SUPERSEDED: "The source gave the record's number to another "
            "investigation.",
        },
        ("id_registry", "kind"): _KIND_OF_ID,
        ("build_info", "role"): {
            AS_EXTRACTED: "Every reading of every file, before curation.",
            CURATED: "One row for each physical test: the database to use.",
            SITE_CONTEXT: "Place names and model values of each record.",
            COMBINED: "The curated database and the site context in one file.",
        },
        ("model", "quantity"): {
            GROUNDWATER_DEPTH: "The depth of the groundwater below the ground, "
            "from a model.",
            GROUNDWATER_DEPTH_STDDEV: "The standard deviation that the model "
            "gives for its groundwater depth.",
            VS30: "The time-averaged shear-wave velocity of the top 30 m, from "
            "a model.",
            LN_VS30_STDDEV: "The standard deviation that the model gives for "
            "the natural logarithm of its Vs30.",
        },
    }
    return {
        (table_name, column_name, word): meaning
        for (table_name, column_name), words in by_column.items()
        for word, meaning in words.items()
    }


WORDS: dict[tuple[str, str, str], str] = _meanings()
"""The meaning of each word of each closed set, by table, column and word."""
