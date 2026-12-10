"""The labels and the words under which the values beside a CPT trace stand.

The groundwater level, the predrill depth, the area ratio of the cone and
the reason a sounding ended are written by a handful of logging programs and
report templates, each under its own labels and with its value in a fixed
place. The tables here list those labels exactly, as the names of the
columns of a trace are listed: a label that is not listed is not read, so
that nothing is stored whose meaning the sheet does not give. What the
tables lack is reported (:class:`geotech_extract.cpt.supplemental.Unread`),
so that they can grow from what the files hold.

Where it sits in a run: this file holds tables and words, and reads no
file. In ``gex extract``, the ``cpt`` stage reads a sheet by them
(``supplemental.read_sheet``, with ``supplemental_words.py``) and chooses a
record's values by them (``supplemental_choice.choose``); the
``dilatometer`` stage takes its quantities and kinds
(``dilatometer/setup.py``, ``dilatometer/ags.py``). ``gex build-db`` takes
the kinds and the classes of a reason for the databases (``db/shape.py``,
``db/findings.py``), ``gex curate`` chooses values with them
(``curate/values.py``), and ``gex vs30`` the kinds of a groundwater level
(``vs30/run.py``). Of the package, this file imports only
``cells.compared``.

When you would change it: when ``supplemental_unread.csv`` of
``results/supplemental_values/`` shows a label or a wording that should be
read. Add the label to ``LABELS`` as the recipe
docs/tasks/add-a-column-name-or-layout.md shows (section "A new label of a
supplemental value"). docs/methods/supplemental-cpt-values.md says why the
labels are exact.

Be careful: the names of the quantities, the kinds of a finding and the
classes of ``REASONS`` are stored words. They stand in the files of
``results/supplemental_values/``, and the kinds and classes in the
databases too, where ``db/shape.py`` gives each its meaning
(``tests/db/test_shape.py`` fails for a word without one). A new label
changes what is read from the files: compare the results before and after,
as the recipe does. ``gex build-db`` and ``gex curate`` import this file
(``tests/db/test_layers.py`` allows it), so it must not import a reader of
files.
"""

import re
from dataclasses import dataclass

from geotech_extract.cells import compared

# The quantities.
GROUNDWATER_LEVEL = "groundwater_level"
ASSUMED_GROUNDWATER_LEVEL = "assumed_groundwater_level"
COLLAPSE_DEPTH = "collapse_depth"
PREDRILL_DEPTH = "predrill_depth"
CONE_AREA_RATIO = "cone_area_ratio"
TERMINATION_REASON = "termination_reason"
# What a label may also head: free text, and the origin of a level.
REMARK = "remark"
ORIGIN = "origin"

# Where the value of a label stands: the next filled cell to its right, at
# most three columns on (``Label.reach``); the cell under it; every cell
# under it (the column of entries of a log).
RIGHT = "right"
BELOW = "below"
DOWN = "down"

# The unit of the number under a label. A label of one program states none.
# Where the depths of its sheet are in centimetres, so is the number (8673:
# a prehole of 100 over depths from 101). Where they are in metres the
# program wrote either (8685: 120 over depths from 1.21; 157335: 1.5 over
# depths from 151 without a unit), so that only a 0 is read there.
METRES = "m"
CENTIMETRES = "cm"
AS_THE_DEPTHS = "centimetres, where the depths of the sheet are"

# The kinds of a finding. Of a groundwater level: measured (dipped), derived
# (from the pore pressures), stated (under a plain label, with no word on
# where it is from), estimated or assumed (the investigator's own figure).
MEASURED = "measured"
DERIVED = "derived"
STATED = "stated"
ESTIMATED = "estimated"
ASSUMED = "assumed"
# A finding without a value: the sheet gives none, says that no water was
# met, or holds a value that cannot be what its label says.
NOT_GIVEN = "not given"
NOT_ENCOUNTERED = "not encountered"
REFUSED = "refused"

MAY_HOLD_THE_DEPTH_OF_THE_TEST = frozenset({"waterlevel"})
"""The labels of levels under which the depth of the test is often written.

Of the 1,153 levels of 1 m or more under ``Waterlevel:`` (the field of the
logger text files) in a file with a trace, 141 lie within 0.1 m of the end
of a trace of their file, and 35 of the other 1,012 between that and 5%
above the end (a run of 25 November 2026); under every other label fewer
than 1 in 100 do, which is chance. A level
under these labels that is not less than 95% of the end of a trace of its
file is refused.
"""

LEVEL_KINDS = (MEASURED, DERIVED, STATED)
"""The kinds a record's groundwater level is chosen from, the best first."""

ASSUMED_KINDS = (ESTIMATED, ASSUMED)
"""The kinds a record's assumed groundwater level is chosen from."""

# The classes of the reason a sounding ended.
TARGET_DEPTH = "target depth"
TIP_RESISTANCE = "tip resistance"
TOTAL_LOAD = "total load or thrust"
SLEEVE_FRICTION = "sleeve friction"
INCLINATION = "inclination"
ANCHOR_OR_REACTION = "anchor or reaction"
RODS = "rods"
# A refusal of which the limit that was met is not named.
REFUSAL = "refusal"
OTHER = "other"
# A no beside the target depth: the sheet says that it was not reached, and
# not why. It is not a refusal.
TARGET_NOT_REACHED = "target depth not reached"

REASONS = (
    TARGET_DEPTH,
    TIP_RESISTANCE,
    TOTAL_LOAD,
    SLEEVE_FRICTION,
    INCLINATION,
    ANCHOR_OR_REACTION,
    RODS,
    REFUSAL,
    OTHER,
    TARGET_NOT_REACHED,
)
"""The classes of the reason a sounding ended."""

REFUSALS = (
    TIP_RESISTANCE,
    TOTAL_LOAD,
    SLEEVE_FRICTION,
    INCLINATION,
    ANCHOR_OR_REACTION,
    RODS,
    REFUSAL,
)
"""The classes that say the sounding could not go on."""


@dataclass(frozen=True)
class Label:
    """What a label says of the value that stands with it.

    Attributes
    ----------
    quantity : str
        The quantity the label names, ``REMARK`` for a label of free text or
        ``ORIGIN`` for one of the origin of a groundwater level.
    places : tuple[str, ...]
        Where its value may stand, in the order in which the places are
        looked at: ``RIGHT``, ``BELOW``, ``DOWN``.
    unit : str
        The unit of a number under it.
    kind : str
        The kind of level the label itself states.
    level : bool
        Whether a negative number under the label is a depth written as a
        level: -1.5 is 1.5 m below the ground.
    program : bool
        Whether the label is a field of a logging program. Its field of the
        groundwater level holds 0, or 30, 60 or 100 m, until something is
        entered; its factor of the cone is taken after an area ratio that a
        sheet states by name.
    answer : str
        For a label of the yes and no layout, the class of reason that a
        yes beside it gives; empty for any other label.
    origin : str
        The label, as listed, of the cell that says where a level under
        this label is from; empty if there is none.
    reach : int
        How many columns to the right of the label its value may stand.
    depth_of_the_end : bool
        Whether the label is one of a pair that stand together, the depth
        of the target and the depth of the refusal: a depth beside the one
        and none beside the other says which of the two ended the sounding
        (``answer``).
    """

    quantity: str
    places: tuple[str, ...] = (RIGHT,)
    unit: str = METRES
    kind: str = STATED
    level: bool = False
    program: bool = False
    answer: str = ""
    origin: str = ""
    reach: int = 3
    depth_of_the_end: bool = False


def as_listed(text: str) -> str:
    """Write a label as it is compared.

    It is not :func:`geotech_extract.cpt.names.as_listed`, which writes a
    name of a column of a CPT table: that one makes each underscore a space,
    and keeps a closing colon.

    Parameters
    ----------
    text : str
        The text of a cell.

    Returns
    -------
    str
        The text in lower case, its white space as single spaces and
        without a closing colon.
    """
    listed = compared(text)
    return listed[:-1].rstrip() if listed.endswith(":") else listed


_EITHER = (RIGHT, BELOW)


def _groundwater(
    places: tuple[str, ...] = (RIGHT,),
    kind: str = STATED,
    unit: str = METRES,
    level: bool = False,
    program: bool = False,
    origin: str = "",
) -> Label:
    """Make the entry of a label of the groundwater level.

    Parameters
    ----------
    places : tuple[str, ...], optional
        Where its value may stand.
    kind : str, optional
        The kind of level the label states.
    unit : str, optional
        The unit of a number under it.
    level : bool, optional
        Whether a depth is written under it as a level.
    program : bool, optional
        Whether it is a field of a logging program.
    origin : str, optional
        The label of the cell that says where a level under it is from.

    Returns
    -------
    Label
        The entry.
    """
    return Label(
        GROUNDWATER_LEVEL,
        places,
        unit=unit,
        kind=kind,
        level=level,
        program=program,
        origin=origin,
    )


def _predrill(
    places: tuple[str, ...] = (RIGHT,),
    unit: str = METRES,
    level: bool = False,
    program: bool = False,
) -> Label:
    """Make the entry of a label of the predrill depth.

    Parameters
    ----------
    places : tuple[str, ...], optional
        Where its value may stand.
    unit : str, optional
        The unit of a number under it.
    level : bool, optional
        Whether a depth is written under it as a level.
    program : bool, optional
        Whether it is a field of a logging program.

    Returns
    -------
    Label
        The entry.
    """
    return Label(PREDRILL_DEPTH, places, unit=unit, level=level, program=program)


def _answer(reason: str, places: tuple[str, ...] = (RIGHT,)) -> Label:
    """Make the entry of a label of the yes and no layout.

    Parameters
    ----------
    reason : str
        The class of reason a yes beside the label gives.
    places : tuple[str, ...], optional
        Where the answer may stand.

    Returns
    -------
    Label
        The entry.
    """
    return Label(TERMINATION_REASON, places, answer=reason)


# The fields of the commonest logging programs ("Header" sheets and the
# text files of the same loggers) hold a level against the ground
# (``level``), and 0 until something is entered (``program``).
LABELS: dict[str, Label] = {
    # Groundwater level.
    "water level": _groundwater(level=True, program=True, origin="water level origin"),
    "waterlevel": _groundwater(
        _EITHER, level=True, program=True, origin="waterlevelorigin"
    ),
    "water level (m)": _groundwater(
        _EITHER, level=True, program=True, origin="water level origin"
    ),
    # The level a logging program is given for the line of hydrostatic
    # pressure it draws: an assumed level, not a reading.
    "hydrostatic line [cm]": _groundwater(kind=ASSUMED, unit=CENTIMETRES, program=True),
    "hydrostatic line [m]": _groundwater(kind=ASSUMED, program=True),
    "hydrostatic line": _groundwater(
        _EITHER, kind=ASSUMED, unit=AS_THE_DEPTHS, program=True
    ),
    # An assumed level above the ground is not a possible reading of a
    # negative number here: it is a depth written as a level.
    "assumed gwl": _groundwater(kind=ASSUMED, level=True),
    "assumed water table": _groundwater(kind=ASSUMED),
    "derived gwl (m)": _groundwater(kind=DERIVED),
    "derived gwl(m)": _groundwater(kind=DERIVED),
    "dipped gwl (m)": _groundwater(kind=MEASURED),
    "dipped gwl(m)": _groundwater(kind=MEASURED),
    "measured gwl": _groundwater(kind=MEASURED),
    "ground water measured": _groundwater(kind=MEASURED),
    "water depth (m): measured using dipmeter": _groundwater(kind=MEASURED),
    "swl": _groundwater(_EITHER),
    "gwl": _groundwater(_EITHER),
    "ground water level": _groundwater(),
    "groundwater level": _groundwater(_EITHER),
    "water depth (m)": _groundwater(),
    "water table (m)": _groundwater(),
    "water table": _groundwater((BELOW,)),
    "groundwater_depth": _groundwater((BELOW,), origin="origin_of_groundwater_depth"),
    # Where a level is from.
    "water level origin": Label(ORIGIN, _EITHER),
    "waterlevelorigin": Label(ORIGIN, (BELOW,)),
    "origin_of_groundwater_depth": Label(ORIGIN, (BELOW,)),
    # Predrill depth.
    # The loggers that write the water level as a level write the predrill
    # so too ("PreDrill: -1.43").
    "predrill": _predrill(_EITHER, level=True, program=True),
    "pre drill": _predrill(),
    "pre-drill": _predrill(),
    "predrilled": _predrill(_EITHER),
    "predrill (m)": _predrill(_EITHER),
    "pre-drill (m)": _predrill(),
    "pre drill (m)": _predrill(),
    "predrilled (m)": _predrill(),
    "predrill depth": _predrill(),
    "predrill depth (m)": _predrill(),
    "pre drill depth": _predrill(),
    # The only sheets with this label and nothing nearer (30903: 13 files of
    # one firm) hold its value four columns on.
    "pre-drill depth": Label(PREDRILL_DEPTH, reach=4),
    "predrilled depth": _predrill(),
    "pre_drilled_depth": _predrill((BELOW,)),
    "pre-drilled depth (m)": _predrill((BELOW,)),
    "pre drilled / inspection pit": _predrill((BELOW,)),
    "pre_drilled_/_inspection_pit": _predrill(_EITHER),
    "prehole depth [cm]": _predrill(unit=CENTIMETRES, program=True),
    "prehole depth [m]": _predrill(program=True),
    "prehole depth": _predrill(_EITHER, unit=AS_THE_DEPTHS, program=True),
    "prehole quota": _predrill(unit=AS_THE_DEPTHS, program=True),
    # The depth at which the hole collapsed.
    "hole collapsed (m)": Label(COLLAPSE_DEPTH),
    # Area ratio of the cone.
    "cone area ratio": Label(CONE_AREA_RATIO, _EITHER),
    "conearearatio": Label(CONE_AREA_RATIO, (BELOW,)),
    "alpha factor": Label(CONE_AREA_RATIO, program=True),
    "a factor": Label(CONE_AREA_RATIO, (BELOW,), program=True),
    "areafactora": Label(CONE_AREA_RATIO, (BELOW,), program=True),
    "net area ratio": Label(CONE_AREA_RATIO, _EITHER),
    "net cone area ratio": Label(CONE_AREA_RATIO),
    "tip net area ratio": Label(CONE_AREA_RATIO),
    "cone tip net area ratio": Label(CONE_AREA_RATIO),
    "cone tip net area ratio (a)": Label(CONE_AREA_RATIO),
    "net surface area quotient of cone tip": Label(CONE_AREA_RATIO, _EITHER),
    "area ratio": Label(CONE_AREA_RATIO),
    "conea area ratio": Label(CONE_AREA_RATIO),
    "cone area ration": Label(CONE_AREA_RATIO),
    # Why the sounding ended: stated under a label of its own.
    "termination reason": Label(TERMINATION_REASON, _EITHER),
    "reason for ending test": Label(TERMINATION_REASON),
    "reasons for termination": Label(TERMINATION_REASON),
    "reason for temination": Label(TERMINATION_REASON),
    "termination": Label(TERMINATION_REASON, _EITHER),
    "termination critera": Label(TERMINATION_REASON),
    "refusal type": Label(TERMINATION_REASON),
    "refusal factor": Label(TERMINATION_REASON, _EITHER),
    "refusal_factor": Label(TERMINATION_REASON, _EITHER),
    "resusal factor": Label(TERMINATION_REASON),
    # Why the sounding ended: the depth of the target or of the refusal,
    # whichever of the two is filled in (the sheets "ASTM Control").
    "target depth m bgl": Label(
        TERMINATION_REASON, answer=TARGET_DEPTH, depth_of_the_end=True
    ),
    "refusal m bgl": Label(TERMINATION_REASON, answer=REFUSAL, depth_of_the_end=True),
    # Why the sounding ended: a yes beside the reason that applies.
    "target depth": _answer(TARGET_DEPTH, _EITHER),
    "effective refusal - tip": _answer(TIP_RESISTANCE),
    "effective refusal -tip": _answer(TIP_RESISTANCE),
    "effective refusal-tip": _answer(TIP_RESISTANCE),
    "effective refusal - gauge": _answer(TOTAL_LOAD),
    "effective refusal - guage": _answer(TOTAL_LOAD),
    "effective refusal-gauge": _answer(TOTAL_LOAD),
    "effective - inclinometer": _answer(INCLINATION),
    "effective refusal - inclinometer": _answer(INCLINATION),
    "effective refusal-inclinometer": _answer(INCLINATION),
    "effective refusal - other": _answer(REFUSAL),
    "effective refusal-other": _answer(REFUSAL),
    # Free text, in which a level, a collapse depth or a reason may stand.
    "remarks": Label(REMARK),
    "remark": Label(REMARK),
    "comments": Label(REMARK),
    "comment": Label(REMARK),
    "remarks office": Label(REMARK, _EITHER),
    "remarks field": Label(REMARK, _EITHER),
    "remarks/observations": Label(REMARK),
    "remarks1": Label(REMARK),
    "remark 1": Label(REMARK),
    "remark 2": Label(REMARK),
    "notes": Label(REMARK),
    "observations during testing": Label(REMARK),
    "observations made during test": Label(REMARK, _EITHER),
    # Beside the other tests of the hole one form tells of its collapse
    # ("Hole collapsed (Dry) at 2.25 m") and of its predrill.
    "other testing": Label(REMARK),
    "soil description": Label(REMARK, (DOWN,)),
    # The lines of prose under this head (the sheets "ASTM Control").
    "test description": Label(REMARK, (DOWN,)),
    # Beside the depth of the sounding some sheets say why it ended
    # ("6.289m (refusal into gravel)").
    "total depth": Label(REMARK),
}
"""For each label, as :func:`as_listed` writes it, what it says."""

WITHOUT_SPACES: dict[str, Label] = {
    name.replace(" ", ""): label for name, label in LABELS.items()
}
"""The labels without their spaces, for a label that was cut into cells."""

# What the cell of an origin says of its level, by its words: where a level
# is from is said in many ways ("Estimated below", "Measured with dipmeter").
ORIGIN_UNKNOWN = re.compile(r"^unknown$")
"""An origin that says the level is not known.

The program that writes it fills the field of the level with the depth of
the hole: so in all 9 sheets of the source data that hold a level beside
this origin (242686: 4.54 m in a hole of 4.54 m, "No water at EOH").
"""

METHOD_NOTES: dict[str, str] = {
    "water level determined with electric dip meter": MEASURED,
    "water level determined with electronic dip meter.": MEASURED,
}
"""Notes that stand in the row of a level and say how it was got."""

CAUSE_BESIDE = frozenset({"effective refusal - other", "effective refusal-other"})
"""Labels of the yes and no layout beside which the cause itself may stand."""

NAMES_OF_THE_TEST = frozenset(
    {
        "test no",
        "test no.",
        "test name",
        "test id",
        "test number",
        "pointid",
        "point id",
        "hole id",
        "cpt no",
        "cpt id",
    }
)
"""Heads of the column that names the test of each row of a table."""

YES = frozenset({"yes", "y", "yes."})
NO = frozenset({"no", "n", "no."})

NO_VALUE_WORDS = frozenset(
    {
        "-",
        "--",
        "---",
        "n/a",
        "na",
        "n.a",
        "n.a.",
        "nil",
        "none",
        "unknown",
        "not known",
        "not recorded",
        "not measured",
        "not available",
        "not applicable",
        "tbc",
        "?",
        "x",
    }
)
"""Words in the place of a value that say there is none to give."""

NONE_WORDS = frozenset({"nil", "none", "no"})
"""Words in the place of a predrill depth that say nothing was predrilled."""

# The words that say no level was got, searched for in what stands in the
# place of a groundwater level.
NOT_GIVEN_WORDS = re.compile(
    r"\bnot (?:recorded|measured|taken|known|available|checked)\b|\bunknown\b"
    r"|\bno (?:water level|measure|reading)\b|\bdid not check\b"
)
NOT_ENCOUNTERED_WORDS = re.compile(
    r"\bdry\b|\bno (?:ground ?)?water\b|\bno gwl?\b|\bnot (?:encountered|seen)\b"
    r"|\bnone encountered\b"
)
# In a remark, "dry" may be said of anything: only words about the water or
# the hole say that none was met.
NOT_ENCOUNTERED_IN_A_REMARK = re.compile(
    r"\bno (?:ground ?)?water\b|\bno gwl?\b"
    r"|\b(?:ground ?water|gwl?|water) not encountered\b|\bw/l dry\b|\bdry hole\b"
    r"|\b(?:dipped|measured) dry\b|\bhole (?:was |is )?dry\b"
    r"|\bhole collapsed \(dry\)"
)
# Water that stands at the surface was seen there: said of the water at the
# start of the words or of a part of them ("0.0 - water at surface"), not
# of water that was poured.
AT_THE_SURFACE = re.compile(
    r"^surface(?: 0(?:\.0+)?)?$|^(?:at )?(?:ground )?surface$"
    r"|(?:^|[.;,:-] ?)(?:ground ?)?water (?:level |table )?"
    r"(?:pres\w*nt |is |was |standing )?(?:at|on) (?:the )?(?:ground )?surface\b"
    r"|\b(?:gwl?|swl|water level|water table) (?:is |was )?at (?:the )?"
    r"(?:ground )?surface\b"
)
# The words that say how a level in a sentence was got.
SAYS_MEASURED = re.compile(r"\bdipped\b|\bdip ?meter\b|\bmeasured\b")
SAYS_ASSUMED = re.compile(r"\bassum(?:e|ed|ing)\b")
SAYS_ESTIMATED = re.compile(r"\bestimated\b|\bestiamted\b")
# The words that say a level was not got: a number in their sentence is not
# a level.
NEGATED = re.compile(
    r"\bnot (?:be |been )?(?:measured|dipped|taken|recorded)\b|\bunable\b"
    r"|\bno (?:ground ?)?water\b"
)
# Where a sentence ends: a number in the next one belongs to other words.
SENTENCE_END = re.compile(r"\.(?!\d)|[;!?]")

# A number. Its digits begin where no digit stands before them, nor a digit
# and a point, and end where no digit follows, and the digits before the
# point are not optional beside those after it: a run of digits is tried
# once, so that the time of a search grows with the length of the text and
# no faster.
_NUMBER = r"(?<!\d)(?<!\d\.)(-?\s?(?:\d+(?:\.\d+)?|\.\d+))(?!\d)"
_UNIT = r"(mm|cm|m|metres?|meters?|mbgl)"
# "collapsed", as it is spelt in the files.
_COLLAPSED = r"c[op]l[lapse]{3,7}d?"
COLLAPSE = re.compile(rf"\b{_COLLAPSED}\b")
# The depth of a collapse: after the word; or before it, where the words
# end with the collapse ("17.45m Collapse/SWL 3.3m" is no collapse at 17.45).
COLLAPSE_DEPTH_AFTER = re.compile(
    rf"\b{_COLLAPSED}\b(?:\s+\(?(?:and|wet|dry|in|hole|when|measured|dipped)\)?)*"
    r"[\s(:@-]*(?:(?:at|to)[\s@-]*)?"
    rf"(?:approx\.?\s*|about\s*|~\s*)?{_NUMBER}\s*{_UNIT}?\b"
)
COLLAPSE_DEPTH_BEFORE = re.compile(
    rf"{_NUMBER}(?:\s*{_UNIT})?\s+(?:hole\s+)?{_COLLAPSED}\b(?=\s*(?:$|[.,;)]))"
)
COLLAPSE_AT_THE_SURFACE = re.compile(
    rf"\b{_COLLAPSED}\s+(?:at|to)\s+(?:the\s+)?(?:surface|gl|ground level)\b"
)

_WATER = (
    r"(?:gwl?|g\.w\.l\.?|swl|w/l|water level|ground ?water level|ground ?water"
    r"|water table)"
)
# The words that may stand between a word and its number.
_JOINED = (
    r"(?:\s*[@=:-]|\s+(?:at|is|was|of|to|be|on site|on completion"
    r"|with (?:a )?dip ?meter)\b)*"
)
# A level in a sentence: the number follows a word for the water, with at
# most a word that says how it was got and the joining words between.
LEVEL_AFTER_THE_WATER = re.compile(
    rf"\b{_WATER}"
    r"(?:\s+(?:dipped|measured|located|observed|encountered|estimated|assumed)\b)?"
    rf"{_JOINED}\s*{_NUMBER}\s*{_UNIT}\b"
)
# Without a unit: a number with a decimal point right after the word.
LEVEL_WITHOUT_A_UNIT = re.compile(
    r"\b(?:swl|gwl?)\s*(?:is |was )?(?:at |@ ?|= ?|: ?)?(?<![\d.])(\d*\.\d+)()"
    r"(?!\d|\s*(?:mpa|kpa|ton|t\b))"
)
WET_AT = re.compile(rf"\bwet (?:at|@)\s*{_NUMBER}\s*{_UNIT}\b")
LEVEL_IN_WORDS = (LEVEL_AFTER_THE_WATER, WET_AT, LEVEL_WITHOUT_A_UNIT)
"""The forms of a level in a sentence of a remark."""

# In the place of a level the words need not name the water: the number
# follows the word that says it was measured.
LEVEL_AFTER_MEASURED = re.compile(
    rf"\b(?:dipped|measured){_JOINED}\s*{_NUMBER}\s*{_UNIT}\b"
)
# In the place of a level a depth may stand before the word for the water
# ("1.5mbgl ground water").
LEVEL_BEFORE_THE_WATER = re.compile(
    rf"^{_NUMBER}\s*{_UNIT}\s+(?:water level|gwl|ground ?water)\b"
)
# In the place of a level one form says whether the depth is of water or of
# a dry hole ("3.90m (Water encountered)", "7.45m (Dry)").
LEVEL_WHERE_WATER_WAS_MET = re.compile(
    rf"^{_NUMBER}\s*{_UNIT}\s*\(water encountered\)$"
)
# The sentence a logging program writes into the remark of the office: how
# the water was looked for in the field, the depth that was got, and what
# the operator added.
FIELD_MEASUREMENT = re.compile(
    r"\bfield water measurement:\s*([^,:]+?)\s*,\s*depth:\s*"
    rf"{_NUMBER}\s*m\b(?:\s*,\s*comments:)?"
)
FIELD_METHODS: dict[str, str] = {
    "measured after testing": MEASURED,
    "assumed from near by source": ASSUMED,
    "hole collapse": COLLAPSE_DEPTH,
    "unknown": NOT_GIVEN,
}
"""What the depth of a field measurement is, by the method the sentence names.

The kind of level; the depth of the collapse, where the hole had collapsed
(the depth is that of the comment in the two sheets that give both:
240686, 249292); no depth at all for a method that is unknown. A depth of 0
is what the sentence holds where nothing was got (69 of the 78 sentences of
a collapse).
"""

# A sentence that stands alone, under no label, and gives the level the
# investigator estimated or assumed.
SENTENCE_OF_A_LEVEL = re.compile(
    r"^(?:the )?(?:ground ?water level|water level|gwl|water table) (?:is |was )?"
    r"(estimated|assumed) (?:to be )?(?:at |@ ?)?"
    rf"{_NUMBER}\s*{_UNIT}\.?$"
)

# A predrill depth in a remark: the word, and the depth with its unit.
PREDRILL_IN_WORDS = re.compile(
    r"\bpre[- ]?drill(?:ed)?(?:\s+(?:depth|to|at|of))?\s*[:=]?\s*"
    rf"{_NUMBER}\s*{_UNIT}\b"
)

# Why a sounding ended. A remark states a reason only if it has a word that
# says the sounding ended; under a label of the reason no such word is
# needed. The class is that of the cause named first.
ENDED = re.compile(
    r"\brefus\w*|\btarget\b|\bterminat\w*|\bstopped\b|\beoh\b|\bend of (?:hole|test)\b"
    r"|\bmax(?:imum)?\b|\bhigh\b|\blimit of\b|\bdanger of\b|\bfailure\b"
    r"|\bpull(?:ed|ing)\b|\blifting\b|\bexceeded\b"
)
CAUSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (TARGET_DEPTH, re.compile(r"\btarget\b|\btraget\b|\brequired depth\b")),
    (
        TIP_RESISTANCE,
        re.compile(r"\btip\b|\bqc\b|\bcone (?:end )?resistance\b|\bcone value\b|mpa\b"),
    ),
    (
        TOTAL_LOAD,
        re.compile(
            r"\btonn?(?:e|es|age|s)?\b|\d\s*\(?t(?:on)?\)?(?![a-z])|\btotal load\b"
            r"|\bthrust\b|\bpenetration force\b|\bpush refusal\b|\bg(?:au|ua)ge\b"
        ),
    ),
    # Friction along the rods is not the friction of the sleeve.
    (SLEEVE_FRICTION, re.compile(r"(?<!rod )\bfriction\b|\bfs\b")),
    (INCLINATION, re.compile(r"\binclin\w*|\btilt\b|\binc\b")),
    (
        ANCHOR_OR_REACTION,
        re.compile(
            r"\ba[nm]ch[oe]r\w*|\baf\b|\breaction\b|\blifting\b|\blifitng\b"
            r"|\bbolts? pulling\b"
        ),
    ),
    # The inclination of the rods is an inclination.
    (
        RODS,
        re.compile(
            r"\brods?\b(?! (?:inclination|tilt|friction|extracted|pulled"
            r"|(?:were|was) (?:extracted|pulled|removed|withdrawn)))"
            r"|\brod ?flex\w*|\bbuckling\b|\bspring\b"
        ),
    ),
    (
        OTHER,
        re.compile(
            r"\bpore (?:water )?pressure\b|\bartesian\b|\bobstruction\b"
            r"|\bsee notes\b|\btemperature\b|\bsignal loss\b|\bdam\w*aged\b"
            r"|\bcreating a spring\b"
        ),
    ),
    (REFUSAL, re.compile(r"\brefus\w*|\bdanger of (?:damaging|breaking)\b")),
)
"""The words that name each cause of the end of a sounding."""

# Ground that stops a cone. Under a label of the reason, and with no other
# cause named, it is a refusal.
HARD_GROUND = re.compile(r"\bgravels?\b|\bboulders?\b|\brock\b")

# A target that the words say was not reached.
NOT_REACHED = re.compile(
    r"\b(?:not|unable to|fail(?:ed)? to|before|prior to|short of|above|could ?not"
    r"|couldn'?t)\s+(?:\w+\s+){0,5}?target\b"
    r"|\btarget\b[^.;,]{0,25}\b(?:not (?:reached|achieved|met)\b|unachiev|unreach)"
)
# A target with its depth, and after it the depth at which the sounding
# stopped: where the second is the shallower, the target was not reached,
# though no word says so.
TARGET_AND_WHERE_IT_STOPPED = re.compile(
    r"\btarget(?: depth)?(?: was| of| is|:)?\s*(\d+(?:\.\d+)?)\s*m\b.*?"
    r"\b(?:stopped|terminated|ended|achieved|reached|refus\w*)\b[^.;\d]*"
    r"(\d+(?:\.\d+)?)"
)
# The lines of a description in prose say why the sounding ended only where
# they say how far it was tested ("Tested to target of 10m bgl without
# incident"): what else they tell of a refusal, of a maximum or of the rods
# describes the trace.
TESTED_TO_ITS_END = re.compile(
    r"\b(?:tested|completed|proceeded|conducted|continued)\b[^.]*"
    r"\bto (?:the )?(?:target|refusal)\b|^to (?:the )?target\b"
)
NARRATIVES = frozenset({"test description", "other testing"})
"""The labels of remarks that do not say why the sounding ended.

Under them stands a description in prose, or what else was done in the hole
("Anchors refused at 0.7 mbgl due to shallow gravels" beside the other
tests of 243123, whose comments give the reason): a reason is read there
only from words that say how far the sounding was tested.
"""

# Words that say the sounding paused, or was taken up again down the same
# hole: what stopped it then did not end it.
WENT_ON = re.compile(
    r"\bat various depths\b|\b(?:retest(?:ed)?|next test|go) down (?:the )?same hole\b"
)
# An end at the depth that was asked for is the target, though the word is
# refusal.
ENDED_AS_ASKED = re.compile(
    r"\brefusal\b[^.;]*\b(?:as per client'?s? request|requested depth)\b"
)
# The words that say outright that the sounding ended: the cause is looked
# for in their sentence first.
ENDED_OUTRIGHT = re.compile(
    r"\brefus\w*|\bterminat\w*|\bstopped\b|\beoh\b|\bend of (?:hole|test)\b"
    r"|\btarget\b|\btraget\b|\brequired depth\b"
)
# Words of another kind of test: its refusal is not the sounding's.
ANOTHER_TEST = re.compile(
    r"\bdpsh\b|\bhammer\b|\bscala\b|\bspt\b|\bdcp\b|\bdummy (?:cone|probe)\b"
)
# Words that say why a sounding was made again: said of the one before.
ANOTHER_ATTEMPT = re.compile(r"\bre-?attempt")
# Words that tell of the pushes of a sounding one by one: each has its
# cause, and which of them ended the sounding is not said.
SEVERAL_PUSHES = re.compile(r"\b(?:initial|first|second|1st|2nd) (?:cpt )?push\b")
A_SOUNDING = re.compile(r"\bs?cptu?\d*[a-z]?\b")
# The names of the sheets of another kind of test.
SHEET_OF_ANOTHER_TEST = re.compile(r"dpsh|dpr[_ ]|scala|\bdcp")
# The names of the sheets of a dilatometer test. Its workbook is laid out as
# that of a sounding, with sheets of the same names for the test and its
# place: no sheet of the workbook tells of the sounding.
SHEET_OF_A_DILATOMETER = re.compile(r"^s?dmt")
# The names of the sheets that hold what an analysis was given: its
# groundwater level is an input, not a reading.
SHEET_OF_AN_ANALYSIS = re.compile(r"analysis|parameter|\binput\b|\bcalcs?\b")

# The sentence some sheets print beside their remarks.
DISCLAIMER = re.compile(
    r"where possible gwl is measured after testing,? or estimated in the office\.?"
    r"(?: this may not represent the true gwl\.?)?"
)

# The head of the column of depths that states their unit.
DEPTH_HEAD = re.compile(r"^depth\s*\[(cm|m)\]$")

NOT_VALUES: dict[str, str] = {
    "sleeve area ratio": "the area ratio of the sleeve, not of the cone",
    "sleevearearatio": "the area ratio of the sleeve, not of the cone",
    "sleeve_area_ratio": "the area ratio of the sleeve, not of the cone",
    "net surface area quotient of friction casing": (
        "the area ratio of the sleeve, not of the cone"
    ),
    "sleeve friction net area ratio (b)": (
        "the area ratio of the sleeve, not of the cone"
    ),
    "beta factor": "a factor of the sleeve",
    "b factor": "a factor of the sleeve",
    "water_depth": "the depth of the sea over an offshore sounding",
    "offshore water depth": "the depth of the sea over an offshore sounding",
    "offshore water depth (m)": "the depth of the sea over an offshore sounding",
    "water depth (for offshore activities works)": (
        "the depth of the sea over an offshore sounding"
    ),
    "assumed hydrostatic pore pressure line": "the head of a column of the table",
    "porewater pressure measurement location": "where the filter of the cone is",
    "groundwater depths are indicative only and cannot be used for "
    "hydrogeological interpretation.": "a disclaimer",
    "prehole mode": "how the prehole was made, not its depth",
    "waterunitweight": "the unit weight of water",
    "predrillunitweight": "the unit weight of the predrilled ground",
}
"""Labels with a word of the values that are known and are not read."""

NOT_VALUE_WORDS = re.compile(
    r"pore ?water[ _]?pressure|\bwaterdruk|filter|saturat"
    r"|where possible gwl is measured after testing"
)
"""Words that say a cell with a word of the values is about something else."""

WORDS_OF_THE_VALUES = re.compile(
    r"water|gwl|g\.w\.l|\bswl\b|w/l|\bgw\b|pre.?drill|pre.?hole|pre.?bor"
    r"|area ?ratio|net area|area ?factor|alpha|\ba factor\b|quotient"
    r"|refus|target|terminat|collaps|hydrostatic|reason for"
)
"""The words that make an unread cell worth reporting."""
