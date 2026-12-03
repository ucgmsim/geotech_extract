"""Read the values beside a CPT trace by label and layout.

A sheet states the groundwater level, the predrill depth, the area ratio of
the cone and the reason the sounding ended under labels, each with its value
in a fixed place. The labels that are read, and the words that are
understood in free text, are the tables of
:mod:`geotech_extract.cpt.supplemental_labels`. Every value found is a
:class:`Finding` that says what kind of figure it is: a level that was
measured is not a level that was assumed, a 0 that a program left in its
field is not a level, and the depth at which a hole collapsed is a fact of
its own. A cell that holds a word of the values and is not understood is
reported, never guessed at. One value for a record is then chosen from the
findings of its files by a stated rule (:func:`choose`).
"""

import math
import re
from collections import Counter
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from geotech_extract.cells import cell_at, compared, holds_something
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.names import conversion_note, length_factor
from geotech_extract.cpt.supplemental_labels import (
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    TERMINATION_REASON,
    Label,
)
from geotech_extract.result_files import FINDING_COLUMNS

if TYPE_CHECKING:
    # The choice among findings is also made where no file is read (the
    # deduplication), which must not load the readers of files.
    from geotech_extract.cpt.grids import Sheet

__all__ = [
    "ASSUMED_GROUNDWATER_LEVEL",
    "COLLAPSE_DEPTH",
    "CONE_AREA_RATIO",
    "GROUNDWATER_LEVEL",
    "PREDRILL_DEPTH",
    "TERMINATION_REASON",
    "VALUES",
    "Choice",
    "Finding",
    "Reading",
    "Unread",
    "choose",
    "finding_row",
    "read_sheet",
    "reason_of",
]

VALUES = (
    GROUNDWATER_LEVEL,
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    PREDRILL_DEPTH,
    CONE_AREA_RATIO,
    TERMINATION_REASON,
)
"""The values of a record, in the order of its row."""

# What the notes of a finding say.
ZERO_OF_A_PROGRAM = "0 is what the field holds before anything is entered"
ZERO_NOT_MEASURED = "a level of 0 is kept only where the sheet says it was measured"
DEFAULT_OF_A_PROGRAM = (
    "30, 60 and 100 m are what the field holds before anything is entered"
)
EQUALS_THE_END = (
    "is not less than 95% of the end of a trace of its file: the depth of the "
    "test, not a level"
)
NEAR_THE_END = "is not less than 95% of the end of the deepest trace of its file"
BEYOND_THE_END = f"{NEAR_THE_END}: a sounding starts at its predrill"
SEVERAL_COLUMNS = (
    "the cells beside the label give different values: which is this sounding's "
    "is not said"
)
ORIGIN_NOT_UNDERSTOOD = "what its cell of origin says is not understood"
ORIGIN_UNKNOWN = "its origin is said to be unknown"
NOT_WHOLE_CENTIMETRES = (
    "is not a whole number of centimetres under a label in centimetres, over "
    "depths in metres"
)
WRITTEN_AS_A_LEVEL = "was written as a level: negative is below the ground"
WRITTEN_POSITIVE = (
    "was written positive under a label of levels: taken as a depth below the ground"
)
NEGATIVE_DEPTH = "a depth is not negative under this label"
COLLAPSED = "the hole had collapsed"
AT_THE_SURFACE = "water was seen at the surface"
NOT_AN_AREA_RATIO = "an area ratio lies between 0.3 and 1"
NO_PREDRILL = "the words say that nothing was predrilled"
AMONG_WORDS = "the one depth among the words"
SEVERAL_ROWS = (
    "the rows under the label give different values: which is this sounding's "
    "is not said"
)
NO_UNIT = (
    "the label states no unit and the depths of the sheet are not in centimetres: "
    "its program wrote centimetres in some sheets and metres in others"
)
TOO_DEEP = "deeper than any sounding"

# What a field of a logging program holds, in metres, until something is
# entered.
_DEFAULTS_M = (30.0, 60.0, 100.0)
# A level under the field of a logger, or a predrill, that is not less than
# this part of the end of a trace is at that end, or beyond it. Of the levels
# of 1 m or more under ``Waterlevel:`` that lie between 0.1 m and 5% above
# the end of a trace of their file there are 35 of 1,012 (3.5%), all of two
# jobs whose field holds the depth of the hole (105780 to 105831: 9.8, 19.6
# and 24.7 m in soundings of 10, 20 and 25 m; 117158 to 117223); under the
# other labels there are 3 in 1,000 or fewer, which is chance.
_NEAR_THE_END = 0.95
# A predrill of no more than this is read whatever the trace. Of the 33
# predrills that lie at or beyond the end of the trace of their file, 22 are
# of 0.8 to 3.0 m in soundings that end at about that depth or above it
# (828: 1.2 m against a trace from 0.0 to 1.16 m; 18871: 1.5 against 1.17;
# 87937: 1.2 against 0.23; 224: 1.0 against 0.46): the sounding refused at
# the base of the predrilled hole, or its depths are counted from there, and
# the trace cannot tell such a predrill from a slip. The others are of 6 m
# or more (177713 to 177718, 55519, 55592, 23703, 179810); none lies
# between 3 and 6 m.
_SHALLOW_PREDRILL_M = 5.0
# No level, no predrill and no collapse is deeper than this.
_DEEPEST_M = 100.0
# No label is longer than this: a colon further into a cell closes none.
_LONGEST_LABEL = 80
_AREA_RATIO_FROM, _AREA_RATIO_TO = 0.3, 1.0
# A label that the columns of a text file cut up lies in at most this many
# cells, with its value.
_MOST_PARTS = 4
# A row of a table fills this many of the columns that have a label.
_COLUMNS_OF_A_ROW = 2
# How many entries of a log are read under its head.
_MOST_ENTRIES = 400
# A cell longer than this is not reported as unread: it is prose.
_LONGEST_REPORTED = 300
# Of a cell of text no more than this many characters are read.
_LONGEST_READ = 2000
# Values that differ by less than this are one value.
_DECIMALS = 3

_HAS_WORDS = re.compile(r"[A-Za-z]{2}")
# A number alone in a cell, with or without its unit.
_NUMBER_ALONE = re.compile(
    r"^[:=@]?\s*([-+]?\s?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*"
    r"(mm|cm|m|metres?|meters?|mbgl|m\s?bgl|m ?[.,]?b[.,]g[.,]l\.?)?\.?"
    r"(?:\s*(?:bgl|below ground(?: level)?))?$",
    re.IGNORECASE,
)
_UNIT_FACTORS = {unit: length_factor(unit) for unit in ("mm", "cm", "m")}
_CONVERTED = {unit: conversion_note(unit, "m") for unit in ("mm", "cm")}
# A note of the unit, in the place of a value that was not filled in.
_UNIT_NOTES = frozenset(
    {
        "m",
        "(m)",
        "m bgl",
        "mbgl",
        "m below ground level",
        "meters below ground level",
        "metres below ground level",
    }
)
_SEPARATORS = ":="
_A_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_A_DEPTH = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*(mm|cm|m)?\b")
# A number that follows a label after a space ("GWL 1.93m").
_NUMBER_AFTER_A_SPACE = re.compile(r"\s[-+]?\d")
# The quantities whose label may hold its number after a space.
_NUMBERS = (GROUNDWATER_LEVEL, PREDRILL_DEPTH, CONE_AREA_RATIO, COLLAPSE_DEPTH)


@dataclass(frozen=True)
class Finding:
    """A value found in a sheet, or the word of a sheet that there is none.

    Attributes
    ----------
    quantity : str
        ``GROUNDWATER_LEVEL``, ``COLLAPSE_DEPTH``, ``PREDRILL_DEPTH``,
        ``CONE_AREA_RATIO`` or ``TERMINATION_REASON``.
    value : float or None
        The value: a depth below the ground in metres, or a ratio. None for
        a reason, and for a finding that gives no value.
    kind : str
        What kind of figure it is. Of a groundwater level ``MEASURED``,
        ``DERIVED``, ``STATED``, ``ESTIMATED`` or ``ASSUMED``; of the other
        numbers ``STATED``. ``NOT_GIVEN``, ``NOT_ENCOUNTERED`` or
        ``REFUSED`` where there is no value. Of a reason its class
        (``TARGET_DEPTH``, ``TIP_RESISTANCE``, ...).
    label : str
        The label as written.
    written : str
        The value as written; the reason as written.
    row : int
        The row of the label, from 0.
    column : int
        The column of the label, from 0.
    note : str
        What was done to the value as written, or why there is none.
    """

    quantity: str
    value: float | None
    kind: str
    label: str
    written: str
    row: int
    column: int
    note: str = ""


def finding_row(
    record_id: object, file_name: str, sheet_name: str | None, finding: Finding
) -> dict[str, Any]:
    """Give the row of a finding in a file of findings.

    Parameters
    ----------
    record_id : object
        The number of the record, as the stage writes it.
    file_name : str
        The name of the file the finding was read from.
    sheet_name : str or None
        The sheet, or the group of an AGS file, it was read from.
    finding : Finding
        The finding.

    Returns
    -------
    dict[str, Any]
        The row, with the columns of
        :data:`geotech_extract.result_files.FINDING_COLUMNS`: the record,
        the file, the sheet, then each field of the finding under its own
        name. A missing value is None, which a file of findings writes as
        an empty cell.
    """
    where = dict(
        zip(FINDING_COLUMNS[:3], (record_id, file_name, sheet_name), strict=True)
    )
    return where | {name: getattr(finding, name) for name in FINDING_COLUMNS[3:]}


@dataclass(frozen=True)
class Unread:
    """A cell that may hold one of the values and was not understood.

    Attributes
    ----------
    text : str
        The cell as written.
    label : str
        The known label in whose place of a value the cell stands; empty
        for a cell that holds a word of the values under no known label.
    row : int
        The row of the cell, from 0.
    column : int
        The column of the cell, from 0.
    """

    text: str
    label: str
    row: int
    column: int


@dataclass(frozen=True)
class Reading:
    """What a sheet gave.

    Attributes
    ----------
    findings : tuple[Finding, ...]
        The findings, in the order of their labels in the sheet.
    unread : tuple[Unread, ...]
        The cells that were not understood, in the order of the sheet.
    """

    findings: tuple[Finding, ...]
    unread: tuple[Unread, ...]


@dataclass(frozen=True)
class Choice:
    """The value of a record, chosen from the findings of its files.

    Attributes
    ----------
    value : float or None
        The value; None for a reason, and for a groundwater level of which
        the files only say why there is none.
    kind : str
        The kind of the finding that was chosen.
    written : str
        The value as written in that finding.
    file : str
        The file of that finding.
    distinct : int
        How many distinct values the findings that could have been chosen
        hold (classes, for a reason).
    """

    value: float | None
    kind: str
    written: str
    file: str
    distinct: int


def read_sheet(sheet: "Sheet", trace_ends: Collection[float] = ()) -> Reading:
    """Read the values beside the trace of a sheet.

    Parameters
    ----------
    sheet : Sheet
        A sheet of a file of a CPT record.
    trace_ends : Collection[float], optional
        The depths, in metres, at which the traces read from the file of
        the sheet end.

    Returns
    -------
    Reading
        The findings of the sheet and its cells that were not understood.
        Nothing for a sheet whose name says it is of another kind of test
        (a dynamic probe has a termination and a predrill of its own). In
        a sheet whose name says it holds what an analysis was given, the
        groundwater level is not read: it is what the analysis was given,
        not a reading.
    """
    name = sheet.name.lower()
    if labels.SHEET_OF_ANOTHER_TEST.search(name):
        return Reading((), ())
    analysis = labels.SHEET_OF_AN_ANALYSIS.search(name) is not None
    return _Reader(sheet.grid, trace_ends, analysis).read()


def of_another_test(sheet_names: Iterable[str]) -> bool:
    """Say whether a workbook is that of another kind of test.

    Parameters
    ----------
    sheet_names : Iterable[str]
        The names of the sheets of a workbook of a CPT record.

    Returns
    -------
    bool
        True if a sheet is named as one of a dilatometer test: the other
        sheets of such a workbook have the names of those of a sounding, and
        what they tell (a hole that collapsed, a level) is of the dilatometer.
    """
    return any(
        labels.SHEET_OF_A_DILATOMETER.search(name.strip().lower())
        for name in sheet_names
    )


def read_grid(
    grid: Sequence[Sequence[Any]], trace_ends: Collection[float] = ()
) -> Reading:
    """Read the values beside the trace in a grid of cells, as a sheet of no analysis.

    The tests read grids by it; the stage reads sheets (:func:`read_sheet`).

    Parameters
    ----------
    grid : Sequence[Sequence[Any]]
        The cells of a sheet, row by row.
    trace_ends : Collection[float], optional
        The depths, in metres, at which the traces read from the file of
        the sheet end. A level of a logger that reaches 95% of one of them,
        and a predrill of more than 5 m that reaches 95% of the deepest, is
        the depth of the test.

    Returns
    -------
    Reading
        The findings of the grid and its cells that were not understood.
    """
    return _Reader(grid, trace_ends).read()


def _comparable(cell: object) -> float | str:
    """Give what makes two cells hold the same.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    float or str
        Its number, as a number or as text; else its text as it is
        compared (:func:`geotech_extract.cells.compared`).
    """
    number = _number(cell)
    if number is not None and not number[1]:
        return round(number[0], _DECIMALS)
    return compared(str(cell))


def _as_written(cell: object) -> str:
    """Write a cell as it stands in its sheet.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    str
        Its text with the white space as single spaces; a whole number
        without a decimal point.
    """
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return " ".join(str(cell).split())


def _number(cell: object) -> tuple[float, str] | None:
    """Read a cell as a number alone, with or without its unit.

    Parameters
    ----------
    cell : object
        A cell of a grid.

    Returns
    -------
    tuple[float, str] or None
        The number, and the unit written with it (``mm``, ``cm``, ``m`` or
        empty); None if the cell holds anything else.
    """
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int | float):
        return (float(cell), "") if math.isfinite(cell) else None
    if not isinstance(cell, str):
        return None
    text = cell.strip()
    try:
        value = float(text)
    except ValueError:
        found = _NUMBER_ALONE.match(text)
        if found is None:
            return None
        value = float(found.group(1).replace(" ", "").replace(",", "."))
        return value, _unit_of(found.group(2))
    return (value, "") if math.isfinite(value) else None


def _unit_of(written: str | None) -> str:
    """Name the unit written with a number.

    Parameters
    ----------
    written : str or None
        The unit as a pattern found it.

    Returns
    -------
    str
        ``mm``, ``cm`` or ``m``; empty for none.
    """
    if not written:
        return ""
    unit = written.lower()
    return unit if unit in ("mm", "cm") else "m"


def reason_of(text: str, under_its_label: bool) -> tuple[str, str] | None:
    """Say why a sounding ended, from words that state it.

    Parameters
    ----------
    text : str
        The words: what stands under a label of the reason, or a remark.
    under_its_label : bool
        Whether the words stand under a label of the reason. A remark
        states a reason only if it has a word that says the sounding ended.

    Returns
    -------
    tuple[str, str] or None
        The class of the cause named first, and a note of the other causes
        named. Words that say the target was not reached give the cause
        they name, or else the class of a target that was not reached.
        None if the words name no cause, or name both the target depth and
        a refusal (the choices of a form, not a reason), or give the depth
        of the target and a shallower one at which the sounding stopped,
        or tell of the pushes of a sounding one by one, of a pause or of
        a sounding taken up again down the same hole. The cause is taken
        from the sentence that says the sounding ended, where one does. The
        words that follow the name of another kind of test (a dynamic
        probe, a dummy cone) or of another attempt are not read: they are
        said of that one.
    """
    words = labels.DISCLAIMER.sub(" ", " ".join(text.lower().split()))
    if labels.SEVERAL_PUSHES.search(words) or labels.WENT_ON.search(words):
        return None
    if labels.ENDED_AS_ASKED.search(words):
        return labels.TARGET_DEPTH, ""
    # What follows the name of another kind of test, or of another attempt,
    # is said of that one.
    for pattern in (labels.ANOTHER_TEST, labels.ANOTHER_ATTEMPT):
        another = pattern.search(words)
        if another is not None:
            words = words[: another.start()]
    if not under_its_label and not labels.ENDED.search(words):
        return None
    # The cause stands in the sentence that says the sounding ended, if
    # one does and names a cause; else anywhere in the words.
    ended = " ; ".join(
        sentence
        for sentence in labels.SENTENCE_END.split(words)
        if labels.ENDED_OUTRIGHT.search(sentence)
    )
    reasons: list[str] = []
    for scope in (ended, words):
        named = []
        for reason, pattern in labels.CAUSES:
            found = pattern.search(scope)
            if found is not None:
                named.append((found.start(), reason))
        reasons = [reason for _, reason in sorted(named)]
        if [reason for reason in reasons if reason != labels.REFUSAL]:
            break
    not_reached = False
    if labels.TARGET_DEPTH in reasons:
        if labels.NOT_REACHED.search(words):
            not_reached = True
            reasons.remove(labels.TARGET_DEPTH)
        elif set(reasons) & set(labels.REFUSALS):
            return None
        else:
            stopped = labels.TARGET_AND_WHERE_IT_STOPPED.search(words)
            if stopped is not None and float(stopped[2]) < float(stopped[1]):
                return None
    # A refusal with its cause named is of the class of the cause.
    causes = [reason for reason in reasons if reason != labels.REFUSAL] or reasons
    if not causes:
        if not_reached:
            return labels.TARGET_NOT_REACHED, ""
        if under_its_label and labels.HARD_GROUND.search(words):
            return labels.REFUSAL, ""
        return None
    first, *others = causes
    return first, f"also: {', '.join(others)}" if others else ""


class _Reader:
    """The reading of one grid.

    Parameters
    ----------
    grid : Sequence[Sequence[Any]]
        The cells of a sheet, row by row.
    trace_ends : Collection[float], optional
        The depths at which the traces of the file of the sheet end.
    analysis : bool, optional
        Whether the sheet holds what an analysis was given.
    """

    def __init__(
        self,
        grid: Sequence[Sequence[Any]],
        trace_ends: Collection[float] = (),
        analysis: bool = False,
    ) -> None:
        """Keep the grid and start with nothing found.

        Parameters
        ----------
        grid : Sequence[Sequence[Any]]
            The cells of a sheet, row by row. Of a cell of text longer
            than ``_LONGEST_READ`` characters only that many are read.
        trace_ends : Collection[float], optional
            The depths at which the traces of the file of the sheet end.
        analysis : bool, optional
            Whether the sheet holds what an analysis was given.
        """
        self.grid = [
            [
                cell[:_LONGEST_READ]
                if isinstance(cell, str) and len(cell) > _LONGEST_READ
                else cell
                for cell in cells
            ]
            for cells in grid
        ]
        self.trace_ends = tuple(trace_ends)
        self.analysis = analysis
        self.findings: list[Finding] = []
        self.unread: list[Unread] = []
        # The cells that are a label, hold one with its value, or were read
        # as the value of one.
        self.labelled: dict[tuple[int, int], tuple[Label, str, str | None]] = {}
        self.used: set[tuple[int, int]] = set()
        self.reported: set[tuple[int, int]] = set()
        # Where each label of an origin stands.
        self.origins: dict[str, tuple[int, int]] = {}
        # Under these labels stand rows of several soundings that differ.
        self.disagreeing: dict[tuple[int, int], object] = {}
        # The labels of the depth of the target and of the refusal, and the
        # depth that stands with each.
        self.depths_of_the_end: dict[str, tuple[tuple[int, int], str, str | None]] = {}
        self._depth_unit: str | None = None
        self._depth_unit_sought = False

    def read(self) -> Reading:
        """Read the grid.

        Returns
        -------
        Reading
            The findings and the cells that were not understood.
        """
        candidates = self._find_labels()
        for place, (label, _, _) in self.labelled.items():
            if label.quantity == labels.ORIGIN:
                self._read_origin(place, label)
        for place, (label, written, carried) in self.labelled.items():
            if label.quantity != labels.ORIGIN:
                self._read_label(place, label, written, carried)
        self._read_the_depths_of_the_end()
        for row, column, text in candidates:
            if (row, column) in self.used or (row, column) in self.labelled:
                continue
            if not self._read_a_sentence(row, column, text):
                self.unread.append(Unread(text, "", row, column))
        self.unread.sort(key=lambda cell: (cell.row, cell.column))
        return Reading(tuple(self.findings), tuple(self.unread))

    def _find_labels(self) -> list[tuple[int, int, str]]:
        """Find the cells that are labels, and those with a word of the values.

        Returns
        -------
        list[tuple[int, int, str]]
            The row, the column and the text of each cell that holds a word
            of the values, is no label, and is not known to be about
            something else.
        """
        candidates = []
        for row, cells in enumerate(self.grid):
            for column, cell in enumerate(cells):
                if not isinstance(cell, str) or _HAS_WORDS.search(cell) is None:
                    continue
                text = " ".join(cell.split())
                listed = labels.as_listed(text)
                label = labels.LABELS.get(listed)
                if label is not None:
                    self.labelled[(row, column)] = (label, text, None)
                    continue
                carried = _label_with_its_value(text)
                if carried is not None:
                    # A label closed by its colon alone is the label.
                    self.labelled[(row, column)] = (*carried[:2], carried[2] or None)
                    continue
                if (
                    len(text) <= _LONGEST_REPORTED
                    and labels.WORDS_OF_THE_VALUES.search(listed)
                    and listed not in labels.NOT_VALUES
                    and listed not in labels.METHOD_NOTES
                    and labels.NOT_VALUE_WORDS.search(listed) is None
                ):
                    candidates.append((row, column, text))
            # Labels are found row by row, so a label of this row would be
            # the last one found.
            last = next(reversed(self.labelled), None)
            if last is None or last[0] != row:
                self._find_a_cut_label(row, cells)
        return candidates

    def _find_a_cut_label(self, row: int, cells: Sequence[Any]) -> None:
        """Find a label that the columns of a text file cut into cells.

        The words of a line of a text file stand in the columns of its
        table of readings, so that a label of the lines above the table may
        be cut anywhere (``Waterl | evel: -0.60``, ``Water | level | :0.00``).

        Parameters
        ----------
        row : int
            A row that holds no label.
        cells : Sequence[Any]
            Its cells. If they are a few cells of text that, written
            together without spaces, are a label of a number, its colon and
            its value, the first of them is kept as that label with its
            value.
        """
        filled = [
            (column, cell) for column, cell in enumerate(cells) if holds_something(cell)
        ]
        if not 1 < len(filled) <= _MOST_PARTS or not all(
            isinstance(cell, str) for _, cell in filled
        ):
            return
        together = "".join("".join(cell.split()) for _, cell in filled)
        for at, character in enumerate(together):
            if character not in _SEPARATORS:
                continue
            label = labels.WITHOUT_SPACES.get(together[:at].lower())
            if label is not None and label.quantity in _NUMBERS:
                value = together[at + 1 :] or None
                self.labelled[(row, filled[0][0])] = (label, together[:at], value)
                self.used.update((row, column) for column, _ in filled)
            return

    def _cell(self, row: int, column: int) -> object:
        """Give a cell of the grid.

        Parameters
        ----------
        row : int
            Its row.
        column : int
            Its column.

        Returns
        -------
        object
            The cell; None beyond the edge of the grid.
        """
        if row >= len(self.grid):
            return None
        return cell_at(self.grid[row], column)

    def _at(
        self, place: tuple[int, int], label: Label
    ) -> Iterator[tuple[int, int, object]]:
        """Give the cells in the places of the value of a label.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.

        Yields
        ------
        tuple[int, int, object]
            The row, the column and the content of each filled cell: the
            next to the right within the reach of the label, the one below, or all
            those below, as the label has its places. Of the cells below
            the one that is this sounding's (:meth:`_under`).
        """
        row, column = place
        for where in label.places:
            if where == labels.RIGHT:
                for right in range(column + 1, column + 1 + label.reach):
                    if holds_something(cell := self._cell(row, right)):
                        yield row, right, cell
                        break
            elif where == labels.BELOW:
                under = self._under(place, label)
                if under is not None:
                    yield under[0], column, under[1]
            else:
                last = min(len(self.grid), row + 1 + _MOST_ENTRIES)
                for below in range(row + 1, last):
                    if holds_something(cell := self._cell(below, column)):
                        yield below, column, cell

    def _under(self, place: tuple[int, int], label: Label) -> tuple[int, object] | None:
        """Give the cell under a label that is this sounding's.

        Where the labels of a sheet run across, a row of values stands
        under them for each sounding, or for each push of one. The first
        row is this sounding's only if the others say the same.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.

        Returns
        -------
        tuple[int, object] or None
            The row and the content of the cell. That is the cell below
            the label, unless a row of the same table that follows holds
            another value of the same sort: then none is given, and the
            cell is kept as what was refused. Where the cell below is empty
            and the rows are pushes of one sounding (they name the same
            test), the one value the other rows hold is given, but not for
            a predrill depth: each push has its own.
        """
        row, column = place
        first = self._cell(row + 1, column)
        rows = self._rows_that_follow(place)
        if holds_something(first):
            value = _comparable(first)
            for below in rows:
                cell = self._cell(below, column)
                other = _comparable(cell)
                if not holds_something(cell) or isinstance(other, str) != isinstance(
                    value, str
                ):
                    break
                if other != value:
                    self.disagreeing[place] = first
                    return None
            return row + 1, first
        if label.quantity == PREDRILL_DEPTH or not self._one_sounding(row, rows):
            return None
        held = [
            (below, cell)
            for below in rows
            if holds_something(cell := self._cell(below, column))
        ]
        if len({_comparable(cell) for _, cell in held}) > 1:
            self.disagreeing[place] = held[0][1]
            return None
        return held[0] if held else None

    def _rows_that_follow(self, place: tuple[int, int]) -> list[int]:
        """Find the rows of a table that follow the first under a label.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.

        Returns
        -------
        list[int]
            The rows after the one under the label that fill two or more of
            the columns which have a label of their own and which that row
            fills. Empty unless the label stands in a row of labels (a
            label is beside it).
        """
        row, column = place
        beside = (
            self._cell(row, column - 1) if column else None,
            self._cell(row, column + 1),
        )
        if row + 2 >= len(self.grid) or not any(
            isinstance(cell, str) and _number(cell) is None and cell.strip()
            for cell in beside
        ):
            return []
        heads = [
            at
            for at, cell in enumerate(self.grid[row])
            if at != column and isinstance(cell, str) and cell.strip()
        ]
        filled = [at for at in heads if holds_something(self._cell(row + 1, at))]
        rows: list[int] = []
        if len(filled) < _COLUMNS_OF_A_ROW:
            return rows
        for below in range(row + 2, min(len(self.grid), row + 2 + _MOST_ENTRIES)):
            shared = sum(1 for at in filled if holds_something(self._cell(below, at)))
            if shared < _COLUMNS_OF_A_ROW:
                break
            rows.append(below)
        return rows

    def _one_sounding(self, row: int, rows: Sequence[int]) -> bool:
        """Say whether the rows under a row of labels are of one sounding.

        Parameters
        ----------
        row : int
            The row of the labels.
        rows : Sequence[int]
            The rows of the table that follow the first under the labels.

        Returns
        -------
        bool
            True if the table has a column that names the test and all its
            rows hold the same name there.
        """
        names = [
            at
            for at, cell in enumerate(self.grid[row])
            if isinstance(cell, str)
            and labels.as_listed(cell) in labels.NAMES_OF_THE_TEST
        ]
        if not names or not rows:
            return False
        return all(
            holds_something(self._cell(row + 1, at))
            and len({_comparable(self._cell(below, at)) for below in (row + 1, *rows)})
            == 1
            for at in names
        )

    def _read_origin(self, place: tuple[int, int], label: Label) -> None:
        """Keep where the label of the origin of the levels of a sheet stands.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says. Its cells are read with the level they
            belong to (:meth:`_origin_of`).
        """
        self.used.add(place)
        self.origins.setdefault(labels.as_listed(self.labelled[place][1]), place)
        self.used.update((row, column) for row, column, _ in self._at(place, label))

    def _origin_of(
        self, label: Label, offset: tuple[int, int]
    ) -> tuple[str | None, str] | None:
        """Find what the cell of origin says of a level.

        Parameters
        ----------
        label : Label
            The label of the level.
        offset : tuple[int, int]
            Where the level stands from its label: rows down, columns
            right.

        Returns
        -------
        tuple[str or None, str] or None
            The kind and the words of the cell of origin: the cell that
            stands in the same place from the label of the origin as the
            level from its own (beside the levels of two soundings stand
            two origins); a kind of None, for words that are not
            understood, is reported. Where no words stand there, the one
            cell in the places of the label of the origin that is
            understood. None if the level has no origin.
        """
        place = self.origins.get(label.origin)
        if place is None:
            return None
        at = (place[0] + offset[0], place[1] + offset[1])
        cell = self._cell(*at)
        if (
            offset != (0, 0)
            and isinstance(cell, str)
            and cell.strip()
            and at not in self.labelled
        ):
            text = " ".join(cell.split())
            kind = _kind_of_an_origin(text)
            self.used.add(at)
            if kind is None:
                self._report(text, self.labelled[place][1], *at)
            return kind, text
        understood = []
        for row, column, other in self._at(place, self.labelled[place][0]):
            if isinstance(other, str) and (row, column) not in self.labelled:
                text = " ".join(other.split())
                kind = _kind_of_an_origin(text)
                if kind is not None:
                    understood.append((kind, text))
        return understood[0] if len(understood) == 1 else None

    def _read_label(
        self, place: tuple[int, int], label: Label, written: str, carried: str | None
    ) -> None:
        """Read the value of a label.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        carried : str or None
            The value the cell of the label holds with it; None if the
            cell is the label alone.
        """
        self.used.add(place)
        if self.analysis and label.quantity == GROUNDWATER_LEVEL:
            # What an analysis was given is not a reading.
            self.unread.append(Unread(written, "", place[0], place[1]))
            return
        if label.depth_of_the_end:
            depth = None
            for row, column, cell in self._at(place, label):
                if (row, column) not in self.labelled and _number(cell) is not None:
                    depth = _as_written(cell)
                    self.used.add((row, column))
                    break
            self.depths_of_the_end[label.answer] = (place, written, depth)
            return
        if carried is not None:
            cells: list[tuple[int, int, object]] = [(place[0], place[1], carried)]
        else:
            cells = list(self._at(place, label))
        before = len(self.findings)
        self._read_cells(place, label, written, cells)
        under = (place[0] + 1, place[1])
        if (
            place in self.disagreeing
            and len(self.findings) == before
            and label.quantity != labels.REMARK
            and under not in self.labelled
        ):
            # What the first row holds is refused, if it would have been read.
            refused = self.disagreeing[place]
            self._read_cells(place, label, written, [(*under, refused)])
            if len(self.findings) > before:
                del self.findings[before:]
                self._add(
                    label.quantity,
                    None,
                    labels.REFUSED,
                    place,
                    written,
                    _as_written(refused),
                    SEVERAL_ROWS,
                )

    def _read_cells(
        self,
        place: tuple[int, int],
        label: Label,
        written: str,
        cells: Sequence[tuple[int, int, object]],
    ) -> None:
        """Read the cells in the places of the value of a label.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        cells : Sequence[tuple[int, int, object]]
            The cells in the places of its value.
        """
        if label.quantity == labels.REMARK:
            self._read_remarks(place, written, cells, labels.DOWN in label.places)
        elif label.answer:
            self._read_answer(place, label, written, cells)
        elif label.quantity == TERMINATION_REASON:
            self._read_reason(place, written, cells)
        else:
            self._read_number(place, label, written, cells)

    def _add(
        self,
        quantity: str,
        value: float | None,
        kind: str,
        place: tuple[int, int],
        label: str,
        written: str,
        note: str = "",
    ) -> None:
        """Keep a finding.

        Parameters
        ----------
        quantity : str
            Its quantity.
        value : float or None
            Its value.
        kind : str
            Its kind.
        place : tuple[int, int]
            The row and the column of its label.
        label : str
            Its label as written.
        written : str
            Its value as written.
        note : str, optional
            What was done to the value, or why there is none.
        """
        if value is not None:
            value = round(value, 6)
        self.findings.append(
            Finding(quantity, value, kind, label, written, place[0], place[1], note)
        )

    def _report(self, text: str, label: str, row: int, column: int) -> None:
        """Report a cell in the place of a value that was not understood.

        Parameters
        ----------
        text : str
            The cell as written.
        label : str
            The label as written.
        row : int
            The row of the cell.
        column : int
            The column of the cell.
        """
        if (row, column) not in self.reported:
            self.reported.add((row, column))
            self.used.add((row, column))
            self.unread.append(Unread(text, label, row, column))

    @staticmethod
    def _worth_reporting(text: str, origin: bool = False) -> bool:
        """Say whether text in the place of a number may be a value.

        Parameters
        ----------
        text : str
            A cell in the place of the value of a label, that was not
            understood.
        origin : bool, optional
            Whether the label is of the origin of a level.

        Returns
        -------
        bool
            True if the text holds a digit or a word of the values (or, for
            an origin, a word that says how a level was got): the head of
            the next column of a sheet whose labels run across holds none.
        """
        words = text.lower()
        if (
            len(text) > _LONGEST_REPORTED
            or words in _UNIT_NOTES
            or labels.as_listed(text) in labels.NOT_VALUES
        ):
            return False
        if origin and (
            labels.SAYS_MEASURED.search(words)
            or labels.SAYS_ASSUMED.search(words)
            or labels.SAYS_ESTIMATED.search(words)
        ):
            return True
        return (
            any(character.isdigit() for character in words)
            or labels.WORDS_OF_THE_VALUES.search(words) is not None
        )

    # Numbers: the groundwater level, the predrill depth, the area ratio.

    def _read_number(
        self,
        place: tuple[int, int],
        label: Label,
        written: str,
        cells: Sequence[tuple[int, int, object]],
    ) -> None:
        """Read the number under a label, or the words in its place.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        cells : Sequence[tuple[int, int, object]]
            The cells in the places of its value. A number to the right of
            the label that is followed by another number that differs is
            refused: the two are of two soundings, side by side.
        """
        own = (place[0], place[1])
        not_understood = []
        for row, column, cell in cells:
            # The head of the next column, where the labels run across.
            if (row, column) != own and (row, column) in self.labelled:
                continue
            beside = self._another_beside(place, row, column, cell)
            if beside is not None:
                self._add(
                    label.quantity,
                    None,
                    labels.REFUSED,
                    place,
                    written,
                    f"{_as_written(cell)} | {_as_written(beside)}",
                    SEVERAL_COLUMNS,
                )
                self.used.update({(row, column), (row, column + 1)})
                return
            offset = (row - place[0], column - place[1])
            if self._read_value(place, label, written, cell, offset):
                self.used.add((row, column))
                return
            if isinstance(cell, str):
                not_understood.append((row, column, " ".join(cell.split())))
        for row, column, text in not_understood:
            if self._worth_reporting(text):
                self._report(text, written, row, column)

    def _another_beside(
        self, place: tuple[int, int], row: int, column: int, cell: object
    ) -> object:
        """Find the value of another sounding beside a value.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        row : int
            The row of a cell in the place of the value of the label.
        column : int
            Its column.
        cell : object
            The cell.

        Returns
        -------
        object
            The next cell of the row, if the cell stands to the right of
            its label and holds a number, and the next cell is no label
            and holds another number; else None.
        """
        if row != place[0] or column <= place[1] or (row, column + 1) in self.labelled:
            return None
        number, beside = _number(cell), self._cell(row, column + 1)
        other = _number(beside)
        if number is None or other is None or number[0] == other[0]:
            return None
        return beside

    def _read_value(
        self,
        place: tuple[int, int],
        label: Label,
        written: str,
        cell: object,
        offset: tuple[int, int] = (0, 0),
    ) -> bool:
        """Read a cell as the value of a label of a number.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        cell : object
            The cell in the place of the value.
        offset : tuple[int, int], optional
            Where the cell stands from the label: rows down, columns right.

        Returns
        -------
        bool
            Whether the cell was understood. A finding is kept if it was.
        """
        value_written = _as_written(cell)
        number = _number(cell)
        among_words = ""
        if number is None:
            words = value_written.lower()
            if label.quantity == GROUNDWATER_LEVEL:
                return self._read_water_words(
                    place, written, value_written, label.kind, alone=True
                )
            if label.quantity == PREDRILL_DEPTH and words in labels.NONE_WORDS:
                self._add(
                    PREDRILL_DEPTH,
                    0.0,
                    labels.STATED,
                    place,
                    written,
                    value_written,
                    NO_PREDRILL,
                )
                return True
            if words in labels.NO_VALUE_WORDS:
                self._add(
                    label.quantity,
                    None,
                    labels.NOT_GIVEN,
                    place,
                    written,
                    value_written,
                )
                return True
            # The label says what the depth is; the words, how it was made.
            if label.quantity == PREDRILL_DEPTH:
                number = _one_depth_among(words)
            if number is None:
                return False
            among_words = AMONG_WORDS
        if label.quantity == CONE_AREA_RATIO:
            ratio = number[0]
            if number[1] or not _AREA_RATIO_FROM <= ratio <= _AREA_RATIO_TO:
                self._add(
                    CONE_AREA_RATIO,
                    None,
                    labels.REFUSED,
                    place,
                    written,
                    value_written,
                    NOT_AN_AREA_RATIO,
                )
            else:
                self._add(
                    CONE_AREA_RATIO, ratio, labels.STATED, place, written, value_written
                )
            return True
        metres, note = self._in_metres(number, label)
        refused = note if metres is None else self._why_refused(label, metres)
        if metres is None or refused:
            self._add(
                label.quantity,
                None,
                labels.REFUSED,
                place,
                written,
                value_written,
                refused,
            )
        elif label.quantity == GROUNDWATER_LEVEL:
            self._add_level(place, label, written, value_written, metres, note, offset)
        elif label.program and abs(metres) in _DEFAULTS_M:
            self._add(
                label.quantity,
                None,
                labels.NOT_GIVEN,
                place,
                written,
                value_written,
                DEFAULT_OF_A_PROGRAM,
            )
        else:
            notes = [text for text in (note, among_words) if text]
            if metres < 0 and label.level:
                notes.append(WRITTEN_AS_A_LEVEL)
            if (
                label.quantity == PREDRILL_DEPTH
                and metres != 0
                and self._near_the_end_of_the_deepest_trace(abs(metres))
            ):
                # A shallow predrill is read whatever the trace: the
                # sounding may have refused at the base of the hole.
                notes.append(NEAR_THE_END)
            self._add(
                label.quantity,
                abs(metres),
                labels.STATED,
                place,
                written,
                value_written,
                "; ".join(notes),
            )
        return True

    def _why_refused(self, label: Label, metres: float) -> str:
        """Say why a depth cannot be what its label says.

        Parameters
        ----------
        label : Label
            What the label says.
        metres : float
            The number under it, in metres.

        Returns
        -------
        str
            Why the number is refused: it is deeper than any sounding; it
            is negative under a label of depths; or it is a predrill depth
            of more than 5 m that is not less than 95% of the end of the
            deepest trace of its file. Empty for a number that may be what
            the label says.
        """
        if abs(metres) > _DEEPEST_M:
            return TOO_DEEP
        if label.quantity == GROUNDWATER_LEVEL:
            return ""
        if metres < 0 and not label.level and label.quantity != COLLAPSE_DEPTH:
            return NEGATIVE_DEPTH
        if (
            label.quantity == PREDRILL_DEPTH
            and abs(metres) > _SHALLOW_PREDRILL_M
            and self._near_the_end_of_the_deepest_trace(abs(metres))
            and not (label.program and abs(metres) in _DEFAULTS_M)
        ):
            return BEYOND_THE_END
        return ""

    def _near_the_end_of_the_deepest_trace(self, metres: float) -> bool:
        """Say whether a depth reaches the end of the deepest trace of the file.

        Parameters
        ----------
        metres : float
            A depth, in metres.

        Returns
        -------
        bool
            True if the file of the sheet gave a trace and the depth is not
            less than 95% of the end of its deepest one.
        """
        deepest = max(self.trace_ends, default=0.0)
        return deepest > 0 and metres >= _NEAR_THE_END * deepest

    def _in_metres(
        self, number: tuple[float, str], label: Label
    ) -> tuple[float | None, str]:
        """Bring a number under a label to metres.

        Parameters
        ----------
        number : tuple[float, str]
            The number and the unit written with it.
        label : Label
            What the label says.

        Returns
        -------
        tuple[float or None, str]
            The number in metres and a note of its conversion; None, and
            why, where the unit is not known or the unit written with the
            number is not the label's.
        """
        value, written_unit = number
        unit: str | None = label.unit
        if unit == labels.AS_THE_DEPTHS:
            in_centimetres = self._unit_of_the_depths() == labels.CENTIMETRES
            unit = labels.CENTIMETRES if in_centimetres else None
        if written_unit:
            if unit not in (None, labels.METRES, written_unit):
                return None, f"is written in {written_unit} under a label in {unit}"
            unit = written_unit
        elif (
            label.unit == labels.CENTIMETRES
            and value != int(value)
            and self._unit_of_the_depths() == labels.METRES
        ):
            # Metres typed into a field of centimetres, or a slip: which is
            # not said.
            return None, NOT_WHOLE_CENTIMETRES
        elif unit is None:
            # A zero is a zero in any unit.
            return (0.0, "") if value == 0 else (None, NO_UNIT)
        return value * _UNIT_FACTORS[unit], _CONVERTED.get(unit, "")

    def _unit_of_the_depths(self) -> str | None:
        """Find the unit the sheet states for its depths.

        Returns
        -------
        str or None
            ``cm`` or ``m``, from the head of the column of depths; None if
            no head states it.
        """
        if not self._depth_unit_sought:
            self._depth_unit_sought = True
            for cells in self.grid:
                for cell in cells:
                    if isinstance(cell, str) and cell[:1] in "Dd":
                        found = labels.DEPTH_HEAD.match(labels.as_listed(cell))
                        if found is not None:
                            self._depth_unit = found.group(1)
                            return self._depth_unit
        return self._depth_unit

    def _method_of(self, place: tuple[int, int]) -> str:
        """Find a note in the row of a level that says how it was got.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label of the level.

        Returns
        -------
        str
            The kind of level the note states; empty if the row has none.
        """
        row, column = place
        cells = self.grid[row] if row < len(self.grid) else ()
        for cell in cells[column + 1 :]:
            if isinstance(cell, str):
                kind = labels.METHOD_NOTES.get(labels.as_listed(cell))
                if kind:
                    return kind
        return ""

    def _add_level(
        self,
        place: tuple[int, int],
        label: Label,
        written: str,
        value_written: str,
        metres: float,
        note: str,
        offset: tuple[int, int] = (0, 0),
    ) -> None:
        """Keep the groundwater level a number under a label gives.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        value_written : str
            The number as written.
        metres : float
            The number in metres.
        note : str
            The note of its conversion.
        offset : tuple[int, int], optional
            Where the number stands from the label: rows down, columns
            right. Its cell of origin stands in the same place from the
            label of the origin.
        """
        notes = [note] if note else []
        kind = label.kind
        origin = self._origin_of(label, offset)
        says_measured = False
        why_none, why_refused = "", ""
        if origin is not None:
            if origin[0] is None:
                why_refused = ORIGIN_NOT_UNDERSTOOD
            elif origin[0] == labels.NOT_GIVEN:
                # The field then holds the depth of the hole, not a level.
                why_none = ORIGIN_UNKNOWN
            elif origin[0]:
                kind = origin[0]
                says_measured = kind == labels.MEASURED
                notes.append(f"origin: {origin[1]}")
        if metres < 0:
            if not label.level:
                why_refused = why_refused or NEGATIVE_DEPTH
            metres = -metres
            notes.append(WRITTEN_AS_A_LEVEL)
        elif metres > 0 and label.level and label.program and origin is None:
            notes.append(WRITTEN_POSITIVE)
        if metres == 0:
            # A 0 is a level only where the cell of origin says it was
            # measured: a label that says so heads a field that holds 0.
            if not says_measured:
                why_none = ZERO_OF_A_PROGRAM if label.program else ZERO_NOT_MEASURED
        elif label.program and metres in _DEFAULTS_M and not says_measured:
            why_none = DEFAULT_OF_A_PROGRAM
        elif labels.as_listed(written) in labels.MAY_HOLD_THE_DEPTH_OF_THE_TEST and any(
            end > 0 and metres >= _NEAR_THE_END * end for end in self.trace_ends
        ):
            why_refused = why_refused or EQUALS_THE_END
        if why_refused or why_none:
            self._add(
                GROUNDWATER_LEVEL,
                None,
                labels.REFUSED if why_refused else labels.NOT_GIVEN,
                place,
                written,
                value_written,
                why_refused or why_none,
            )
            return
        if kind == labels.STATED and (method := self._method_of(place)):
            kind = method
        self._add(
            GROUNDWATER_LEVEL,
            metres,
            kind,
            place,
            written,
            value_written,
            "; ".join(notes),
        )

    # Words: in the place of a level, and in remarks.

    def _read_water_words(
        self,
        place: tuple[int, int],
        label: str,
        text: str,
        kind: str,
        alone: bool,
    ) -> bool:
        """Read what words say of the groundwater and of a collapse.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : str
            The label as written.
        text : str
            The words as written.
        kind : str
            The kind of level the label states.
        alone : bool
            Whether the words stand in the place of a groundwater level.
            There, words that give no level say why there is none; in a
            remark only a level or a collapse depth stated outright is
            read.

        Returns
        -------
        bool
            Whether the words were understood. Findings are kept if so. A
            level of 0 in words is not given: a 0 is a level only where
            the words say the water stands at the surface. In a remark, the
            sentence a logging program writes of the field measurement
            (``Field water measurement: Measured after testing, depth: 1.85
            m``) gives its depth as what its method says it is, unless the
            depth is 0; what else the remark says is read as any remark.
        """
        words = " ".join(labels.DISCLAIMER.sub(" ", text.lower()).split())
        field = None if alone else labels.FIELD_MEASUREMENT.search(words)
        what = (
            ""
            if field is None
            else labels.FIELD_METHODS.get(" ".join(field[1].split()), "")
        )
        depth = 0.0 if field is None else abs(float(field[2].replace(" ", "")))
        if field is None or not what or depth >= _DEEPEST_M:
            return self._read_the_water_words(place, label, text, words, kind, alone)
        if depth and what in (labels.MEASURED, labels.ASSUMED):
            self._add(GROUNDWATER_LEVEL, depth, what, place, label, text)
        before = len(self.findings)
        rest = f"{words[: field.start()]} {words[field.end() :]}".strip()
        self._read_the_water_words(place, label, text, rest, kind, alone)
        told_again = any(
            finding.quantity == COLLAPSE_DEPTH for finding in self.findings[before:]
        )
        if depth and what == COLLAPSE_DEPTH and not told_again:
            self._add(COLLAPSE_DEPTH, depth, labels.STATED, place, label, text)
        return True

    def _read_the_water_words(
        self,
        place: tuple[int, int],
        label: str,
        text: str,
        words: str,
        kind: str,
        alone: bool,
    ) -> bool:
        """Read what words say of the groundwater and of a collapse.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : str
            The label as written.
        text : str
            The cell as written.
        words : str
            The words of the cell that are read, in lower case.
        kind : str
            The kind of level the label states.
        alone : bool
            Whether the words stand in the place of a groundwater level.

        Returns
        -------
        bool
            Whether the words were understood. Findings are kept if so.
        """
        if alone and words in labels.NO_VALUE_WORDS:
            self._add(GROUNDWATER_LEVEL, None, labels.NOT_GIVEN, place, label, text)
            return True
        collapsed = labels.COLLAPSE.search(words) is not None
        collapse = _collapse_depth(words, alone) if collapsed else None
        if collapse is not None:
            self._add(
                COLLAPSE_DEPTH,
                collapse[0],
                labels.STATED,
                place,
                label,
                text,
                collapse[1],
            )
        dry = (
            labels.NOT_ENCOUNTERED_WORDS
            if alone
            else labels.NOT_ENCOUNTERED_IN_A_REMARK
        ).search(words) is not None
        level = None if dry else _level_in_words(words, alone)
        if level is not None and level[0][0] == 0:
            self._add(
                GROUNDWATER_LEVEL,
                None,
                labels.NOT_GIVEN,
                place,
                label,
                text,
                ZERO_NOT_MEASURED,
            )
        elif level is not None:
            said = level[1]
            stated = (
                labels.ESTIMATED
                if labels.SAYS_ESTIMATED.search(said)
                else labels.ASSUMED
                if labels.SAYS_ASSUMED.search(said)
                else labels.MEASURED
                if labels.SAYS_MEASURED.search(said)
                else kind
            )
            self._add(
                GROUNDWATER_LEVEL, level[0][0], stated, place, label, text, level[0][1]
            )
        elif dry:
            self._add(
                GROUNDWATER_LEVEL,
                None,
                labels.NOT_ENCOUNTERED,
                place,
                label,
                text,
                COLLAPSED if collapsed else "",
            )
        elif not collapsed and labels.AT_THE_SURFACE.search(words):
            self._add(
                GROUNDWATER_LEVEL,
                0.0,
                labels.MEASURED,
                place,
                label,
                text,
                AT_THE_SURFACE,
            )
        elif alone and collapsed:
            self._add(
                GROUNDWATER_LEVEL, None, labels.NOT_GIVEN, place, label, text, COLLAPSED
            )
        elif alone and (
            labels.NOT_GIVEN_WORDS.search(words) or labels.NEGATED.search(words)
        ):
            self._add(GROUNDWATER_LEVEL, None, labels.NOT_GIVEN, place, label, text)
        else:
            return collapse is not None
        return True

    def _read_remarks(
        self,
        place: tuple[int, int],
        written: str,
        cells: Sequence[tuple[int, int, object]],
        entries: bool,
    ) -> None:
        """Read what the free text under a label states.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        written : str
            The label as written.
        cells : Sequence[tuple[int, int, object]]
            The cells in the places of its text.
        entries : bool
            Whether the cells are the entries of a log, each read for
            itself; else the first cell that states anything is the text
            of the label.
        """
        own = (place[0], place[1])
        seen, of_another_test = place[0], False
        narrative = labels.as_listed(written) in labels.NARRATIVES
        reason_of_the_log: Finding | None = None
        for row, column, cell in cells:
            if entries:
                # A log holds the entries of every test made in the hole.
                for between in range(seen + 1, row + 1):
                    of_another_test = self._of_another_test(between, of_another_test)
                seen = row
                if of_another_test:
                    continue
            if not isinstance(cell, str):
                continue
            # A cell that is a label, or holds one with its value, is read
            # as that label.
            if (row, column) != own and (row, column) in self.labelled:
                is_reason = reason_of(cell, under_its_label=True) is not None
                if not is_reason or labels.as_listed(cell) not in labels.LABELS:
                    continue
            text = " ".join(cell.split())
            # The findings of an entry of a log stand at the entry.
            at = (row, column) if entries else place
            before = len(self.findings)
            reason = reason_of(text, under_its_label=False)
            if narrative and not labels.TESTED_TO_ITS_END.search(text.lower()):
                reason = None
            if reason is not None:
                if reason_of_the_log is not None:
                    # A log tells of the pushes one by one: the last one
                    # ended the sounding.
                    self.findings.remove(reason_of_the_log)
                    before -= 1
                self._add(
                    TERMINATION_REASON, None, reason[0], at, written, text, reason[1]
                )
                reason_of_the_log = self.findings[-1] if entries else None
            understood = self._read_water_words(
                at, written, text, labels.STATED, alone=False
            )
            predrill = labels.PREDRILL_IN_WORDS.search(text.lower())
            depth = None if predrill is None else _depth_in_words(predrill, alone=False)
            if depth is not None:
                self._add(
                    PREDRILL_DEPTH, depth[0], labels.STATED, at, written, text, depth[1]
                )
            if len(self.findings) > before or understood:
                self.used.add((row, column))
                if not entries:
                    return

    def _of_another_test(self, row: int, before: bool) -> bool:
        """Say whether the entries of a log are of another test from a row on.

        Parameters
        ----------
        row : int
            A row of a log.
        before : bool
            Whether the entries above the row are of another kind of test.

        Returns
        -------
        bool
            True if a cell of the row names another kind of test (a dynamic
            probe); False if one names a sounding; else as before.
        """
        words = [
            cell.lower() for cell in self.grid[row] if isinstance(cell, str) and cell
        ]
        if any(labels.ANOTHER_TEST.search(cell) for cell in words):
            return True
        if any(labels.A_SOUNDING.search(cell) for cell in words):
            return False
        return before

    def _read_reason(
        self,
        place: tuple[int, int],
        written: str,
        cells: Sequence[tuple[int, int, object]],
    ) -> None:
        """Read the reason under a label of the reason.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        written : str
            The label as written.
        cells : Sequence[tuple[int, int, object]]
            The cells in the places of the reason.
        """
        own = (place[0], place[1])
        texts = [
            (row, column, " ".join(cell.split()))
            for row, column, cell in cells
            if isinstance(cell, str)
        ]
        read = [
            (row, column, text, reason_of(text, under_its_label=True))
            for row, column, text in texts
        ]
        stated = [
            (row, column, text, reason)
            for row, column, text, reason in read
            if reason is not None
        ]
        # Where the labels run across, the cell to the right is the next
        # label, which may be worded like a reason ("Target Depth"): a
        # reason in a cell that is no label is taken before it.
        no_labels = [
            entry
            for entry in stated
            if (entry[0], entry[1]) == own or (entry[0], entry[1]) not in self.labelled
        ]
        for row, column, text, reason in (no_labels or stated)[:1]:
            self._add(
                TERMINATION_REASON, None, reason[0], place, written, text, reason[1]
            )
            self.used.add((row, column))
            return
        # Where the labels run across (a label stands left of this one), the
        # cell to the right is the next label, not a reason that is unknown.
        left = self._cell(place[0], place[1] - 1) if place[1] else None
        in_a_row_of_labels = (
            isinstance(left, str) and _HAS_WORDS.search(left) is not None
        )
        for row, column, text in texts:
            if in_a_row_of_labels and row == place[0] and (row, column) != own:
                continue
            if (row, column) == own or (row, column) not in self.labelled:
                self._report(text, written, row, column)
                return

    def _read_the_depths_of_the_end(self) -> None:
        """Read which of the target and the refusal has its depth filled in.

        A sheet that has a label for the depth of the target and one for
        the depth of the refusal says why its sounding ended by which of
        the two holds a depth. Both filled in, or one label alone, say
        nothing.
        """
        if len(self.depths_of_the_end) != 2:
            return
        filled = [
            (reason, *entry)
            for reason, entry in self.depths_of_the_end.items()
            if entry[2] is not None
        ]
        if len(filled) == 1:
            reason, place, written, depth = filled[0]
            self._add(
                TERMINATION_REASON, None, reason, place, written, f"{written}: {depth}"
            )

    def _read_a_sentence(self, row: int, column: int, text: str) -> bool:
        """Read a cell under no label that gives a level in a whole sentence.

        Parameters
        ----------
        row : int
            The row of the cell.
        column : int
            Its column.
        text : str
            Its words.

        Returns
        -------
        bool
            Whether the cell is one sentence that gives the groundwater
            level the investigator estimated or assumed (``Groundwater
            level estimated to be at 1.8m``). A finding is kept if so.
        """
        found = labels.SENTENCE_OF_A_LEVEL.match(text.lower())
        depth = None if found is None else _depth_in_words(found, alone=True, at=2)
        if found is None or depth is None or depth[0] == 0:
            return False
        kind = labels.ESTIMATED if found[1] == "estimated" else labels.ASSUMED
        self._add(GROUNDWATER_LEVEL, depth[0], kind, (row, column), "", text, depth[1])
        self.used.add((row, column))
        return True

    def _read_answer(
        self,
        place: tuple[int, int],
        label: Label,
        written: str,
        cells: Sequence[tuple[int, int, object]],
    ) -> None:
        """Read the answer beside a reason of the yes and no layout.

        Parameters
        ----------
        place : tuple[int, int]
            The row and the column of the label.
        label : Label
            What the label says.
        written : str
            The label as written.
        cells : Sequence[tuple[int, int, object]]
            The cells in the places of the answer.
        """
        for row, column, cell in cells:
            if not isinstance(cell, str):
                continue
            text = " ".join(cell.split())
            answer = text.lower()
            if answer in labels.YES:
                self._add(
                    TERMINATION_REASON, None, label.answer, place, written, written
                )
                self.used.add((row, column))
                return
            if answer in labels.NO:
                # A no beside the target depth says that it was not reached.
                if label.answer == labels.TARGET_DEPTH:
                    self._add(
                        TERMINATION_REASON,
                        None,
                        labels.TARGET_NOT_REACHED,
                        place,
                        written,
                        f"{written.rstrip(': ')}: {text}",
                    )
                self.used.add((row, column))
                return
            if (
                labels.as_listed(written) in labels.CAUSE_BESIDE
                and row == place[0]
                and (row, column) not in self.labelled
            ):
                # Beside "other" stands the cause itself.
                reason = reason_of(text, under_its_label=True)
                self._add(
                    TERMINATION_REASON,
                    None,
                    label.answer if reason is None else reason[0],
                    place,
                    written,
                    f"{written}: {text}",
                    "" if reason is None else reason[1],
                )
                self.used.add((row, column))
                return


def _kind_of_an_origin(text: str) -> str | None:
    """Say what the cell of an origin says of its level.

    Parameters
    ----------
    text : str
        The words of the cell, their white space as single spaces.

    Returns
    -------
    str or None
        The kind of level the words name, wherever in the cell they stand:
        estimated, assumed, or measured (also for water that stands at the
        surface). ``not given`` for an origin that is unknown: its level is
        none. Empty for an origin that is not given, which leaves the level
        a stated one. None for words that are not understood, or that say
        the level was not measured.
    """
    words = text.lower()
    if labels.SAYS_ESTIMATED.search(words):
        return labels.ESTIMATED
    if labels.SAYS_ASSUMED.search(words):
        return labels.ASSUMED
    if labels.NEGATED.search(words):
        return None
    if labels.ORIGIN_UNKNOWN.search(words):
        return labels.NOT_GIVEN
    if words in labels.NO_VALUE_WORDS:
        return ""
    if labels.SAYS_MEASURED.search(words) or labels.AT_THE_SURFACE.search(words):
        return labels.MEASURED
    return None


def _one_depth_among(words: str) -> tuple[float, str] | None:
    """Read the one depth that stands among words.

    Parameters
    ----------
    words : str
        Words in the place of a depth, in lower case (``0.2 concrete cut``,
        ``vacuum cleared top 1.5m``).

    Returns
    -------
    tuple[float, str] or None
        The number and the unit written with it, if the words hold one
        number and no other digits; else None.
    """
    if len(_A_NUMBER.findall(words)) != 1:
        return None
    found = _A_DEPTH.search(words)
    if found is None:
        return None
    return float(found.group(1)), _unit_of(found.group(2))


def _label_with_its_value(text: str) -> tuple[Label, str, str] | None:
    """Split a cell that holds a label and its value.

    Parameters
    ----------
    text : str
        The text of a cell, its white space as single spaces.

    Returns
    -------
    tuple[Label, str, str] or None
        What the label says, the label as written and the value as written
        (``GWL: 1.5m``, ``Pre drill depth: 0.70``, ``GWL 1.93m``); None if
        the cell does not begin with a known label that is followed by a
        colon or an equals sign, or by a space and a number.
    """
    head = text[: _LONGEST_LABEL + 1]
    for at, character in enumerate(head):
        if character not in _SEPARATORS:
            continue
        label = labels.LABELS.get(labels.as_listed(text[:at]))
        if label is not None:
            return label, text[:at].strip(), text[at + 1 :].strip(" ;")
    for found in _NUMBER_AFTER_A_SPACE.finditer(head):
        label = labels.LABELS.get(labels.as_listed(text[: found.start()]))
        rest = text[found.start() :].strip()
        if label is not None and label.quantity in _NUMBERS and _number(rest):
            return label, text[: found.start()].strip(), rest
    return None


def _depth_in_words(
    found: re.Match[str], alone: bool, at: int = 1
) -> tuple[float, str] | None:
    """Read the depth a pattern found in words.

    Parameters
    ----------
    found : re.Match[str]
        A match with a group for the number and, after it, one for its
        unit, if it has one.
    alone : bool
        Whether the words stand in the place of a groundwater level, where
        a number without a unit is in metres. Elsewhere such a number is
        read only if it is written with a decimal point (``Collapsed
        1.03``): a whole number may count anything.
    at : int, optional
        Which group of the match is the number.

    Returns
    -------
    tuple[float, str] or None
        The depth in metres, its sign dropped, and a note of its
        conversion; None for a whole number without a unit in a remark,
        and for a depth deeper than any sounding.
    """
    unit = _unit_of(found.group(at + 1))
    if not unit and not alone and "." not in found.group(at):
        return None
    depth = abs(float(found.group(at).replace(" ", ""))) * _UNIT_FACTORS[unit or "m"]
    if depth >= _DEEPEST_M:
        return None
    return depth, _CONVERTED.get(unit, "")


def _collapse_depth(words: str, alone: bool) -> tuple[float, str] | None:
    """Read the depth at which words say a hole collapsed.

    Parameters
    ----------
    words : str
        The words, in lower case.
    alone : bool
        Whether the words stand in the place of a groundwater level.

    Returns
    -------
    tuple[float, str] or None
        The depth in metres and a note of its conversion; None if the
        words give no depth.
    """
    if labels.COLLAPSE_AT_THE_SURFACE.search(words):
        return 0.0, ""
    for pattern in (labels.COLLAPSE_DEPTH_AFTER, labels.COLLAPSE_DEPTH_BEFORE):
        found = pattern.search(words)
        if found is not None:
            return _depth_in_words(found, alone)
    return None


def _level_in_words(words: str, alone: bool) -> tuple[tuple[float, str], str] | None:
    """Read the groundwater level that words state.

    Parameters
    ----------
    words : str
        The words, in lower case.
    alone : bool
        Whether the words stand in the place of a groundwater level: there
        a number may follow the word that says it was measured, with no
        word for the water.

    Returns
    -------
    tuple[tuple[float, str], str] or None
        The level in metres below the ground with a note of its
        conversion, and the sentences that may say how it was got; None if
        the words state none. A number is a level only where it follows
        its word, in the same sentence, and the sentence does not say that
        no level was got.
    """
    # The depth of a collapse is no level, though the hole was dipped.
    for pattern in (
        labels.COLLAPSE_DEPTH_AFTER,
        labels.COLLAPSE_DEPTH_BEFORE,
        labels.COLLAPSE_AT_THE_SURFACE,
    ):
        words = pattern.sub(" ", words)
    sentences = [
        sentence
        for sentence in labels.SENTENCE_END.split(words)
        if labels.NEGATED.search(sentence) is None
    ]
    patterns = labels.LEVEL_IN_WORDS
    if alone:
        patterns = (
            *patterns,
            labels.LEVEL_AFTER_MEASURED,
            labels.LEVEL_BEFORE_THE_WATER,
            labels.LEVEL_WHERE_WATER_WAS_MET,
        )
    for sentence in sentences:
        for pattern in patterns:
            found = pattern.search(sentence)
            if found is None:
                continue
            depth = _depth_in_words(found, alone=False)
            if depth is not None:
                return depth, " ".join(sentences)
    return None


# One value for a record.


def choose(
    findings: Mapping[str, Sequence[Finding]], trace_files: Collection[str] = ()
) -> dict[str, Choice | None]:
    """Choose the values of a record from the findings of its files.

    Parameters
    ----------
    findings : Mapping[str, Sequence[Finding]]
        For each file of the record, in the order of the files, the
        findings of its sheets.
    trace_files : Collection[str], optional
        The files a trace of the record was read from.

    Returns
    -------
    dict[str, Choice or None]
        For each of ``VALUES`` the value chosen, or None where no file
        gives one. The groundwater level is chosen only from levels that
        were measured, then derived, then stated; the assumed groundwater
        level only from levels that were estimated, then assumed: the two
        are never mixed. A reason under a label of its own is taken before
        one in a remark, and either before a target depth that was not
        reached; an area ratio that a sheet states by name
        before the factor of a logging program; a predrill depth that is
        not 0 before a 0. Among findings that rank
        alike, those of the files of the trace are taken; then the value
        most files agree on; then the first. Where the files only say why
        there is no groundwater level, the choice has no value and the kind
        says why.
    """
    of_quantity: dict[str, list[tuple[str, Finding]]] = {}
    for file, found in findings.items():
        for finding in found:
            of_quantity.setdefault(finding.quantity, []).append((file, finding))
    levels = of_quantity.get(GROUNDWATER_LEVEL, [])
    chosen: dict[str, Choice | None] = {
        GROUNDWATER_LEVEL: _choose(
            levels, trace_files, partial(_rank_by_kind, labels.LEVEL_KINDS)
        )
        or _why_no_level(levels),
        ASSUMED_GROUNDWATER_LEVEL: _choose(
            levels, trace_files, partial(_rank_by_kind, labels.ASSUMED_KINDS)
        ),
        TERMINATION_REASON: _choose(
            of_quantity.get(TERMINATION_REASON, []), trace_files, _rank_of_a_reason
        ),
    }
    chosen[COLLAPSE_DEPTH] = _choose(
        of_quantity.get(COLLAPSE_DEPTH, []),
        trace_files,
        partial(_rank_by_kind, (labels.STATED,)),
    )
    chosen[PREDRILL_DEPTH] = _choose(
        of_quantity.get(PREDRILL_DEPTH, []), trace_files, _rank_of_a_predrill
    )
    chosen[CONE_AREA_RATIO] = _choose(
        of_quantity.get(CONE_AREA_RATIO, []), trace_files, _rank_of_a_ratio
    )
    return {quantity: chosen[quantity] for quantity in VALUES}


def _rank_by_kind(kinds: Sequence[str], finding: Finding) -> int | None:
    """Rank a finding by its kind.

    Parameters
    ----------
    kinds : Sequence[str]
        The kinds that can be chosen, the best first.
    finding : Finding
        A finding.

    Returns
    -------
    int or None
        The place of its kind among the kinds, the best 0; None for a
        finding that cannot be chosen: one without a value, or of another
        kind.
    """
    if finding.value is None or finding.kind not in kinds:
        return None
    return kinds.index(finding.kind)


def _rank_of_a_reason(finding: Finding) -> int | None:
    """Rank a reason by where it stands.

    Parameters
    ----------
    finding : Finding
        A finding of the reason a sounding ended.

    Returns
    -------
    int or None
        0 for a reason under a label of its own, 1 for one in a remark, 2
        for a target depth that was not reached (it says that the sounding
        stopped short, not why); None for a reason that was refused.
    """
    if finding.kind == labels.REFUSED:
        return None
    if finding.kind == labels.TARGET_NOT_REACHED:
        return 2
    label = labels.LABELS.get(labels.as_listed(finding.label))
    return 1 if label is not None and label.quantity == labels.REMARK else 0


def _rank_of_a_predrill(finding: Finding) -> int | None:
    """Rank a predrill depth by whether it is a depth.

    Parameters
    ----------
    finding : Finding
        A finding of the predrill depth.

    Returns
    -------
    int or None
        0 for a depth, 1 for a 0: a field holds 0 before anything is
        entered, so that where another finding of the record states a
        depth, the 0 was not entered. None for a finding without a value.
    """
    if finding.value is None:
        return None
    return 0 if finding.value > 0 else 1


def _rank_of_a_ratio(finding: Finding) -> int | None:
    """Rank an area ratio by the label it stands under.

    Parameters
    ----------
    finding : Finding
        A finding of the area ratio of the cone.

    Returns
    -------
    int or None
        0 for a ratio that a sheet states by name, 1 for the factor of a
        logging program; None for a finding without a value.
    """
    if finding.value is None:
        return None
    label = labels.LABELS.get(labels.as_listed(finding.label))
    return 1 if label is not None and label.program else 0


def _same(finding: Finding) -> float | str:
    """Give what makes two findings the same value.

    Parameters
    ----------
    finding : Finding
        A finding.

    Returns
    -------
    float or str
        Its value, rounded; its class for a reason.
    """
    return finding.kind if finding.value is None else round(finding.value, _DECIMALS)


def _choose(
    found: Sequence[tuple[str, Finding]],
    trace_files: Collection[str],
    rank: Callable[[Finding], int | None],
) -> Choice | None:
    """Choose one of the findings of a quantity.

    Parameters
    ----------
    found : Sequence[tuple[str, Finding]]
        The findings of the quantity, each with its file, in the order of
        the files.
    trace_files : Collection[str]
        The files a trace of the record was read from.
    rank : Callable[[Finding], int or None]
        What ranks a finding, the best 0, and gives None for one that
        cannot be chosen.

    Returns
    -------
    Choice or None
        The finding of the best rank; of several, one of a file of the
        trace; then one whose value most files hold; then the first. None
        if no finding can be chosen.
    """
    ranked = [(rank(finding), file, finding) for file, finding in found]
    # A number that was refused and is not 0 says that a 0 found elsewhere
    # is not the whole story: neither is stored.
    doubt_on_zero = any(
        finding.kind == labels.REFUSED and _is_a_number_but_zero(finding.written)
        for _, finding in found
    )
    able = [
        (place, file, finding)
        for place, file, finding in ranked
        if place is not None and not (doubt_on_zero and finding.value == 0)
    ]
    if not able:
        return None
    distinct = len({_same(finding) for _, _, finding in able})
    best = min(place for place, _, _ in able)
    among = [(file, finding) for place, file, finding in able if place == best]
    of_the_trace = [entry for entry in among if entry[0] in trace_files]
    among = of_the_trace or among
    files: Counter[float | str] = Counter()
    for value, _ in {(_same(finding), file) for file, finding in among}:
        files[value] += 1
    most = max(files.values())
    file, finding = next(entry for entry in among if files[_same(entry[1])] == most)
    return Choice(finding.value, finding.kind, finding.written, file, distinct)


def _is_a_number_but_zero(written: str) -> bool:
    """Say whether a value as written is a number other than 0.

    Parameters
    ----------
    written : str
        What stood in the place of a value: one cell, or the cells of two
        soundings side by side (``1.6 | 4.1``).

    Returns
    -------
    bool
        True if any of the cells is a number that is not 0.
    """
    numbers = [_number(part.strip()) for part in written.split("|")]
    return any(number is not None and number[0] != 0 for number in numbers)


def _why_no_level(found: Sequence[tuple[str, Finding]]) -> Choice | None:
    """Say why a record has no groundwater level, if its files do.

    Parameters
    ----------
    found : Sequence[tuple[str, Finding]]
        The findings of the groundwater level, each with its file.

    Returns
    -------
    Choice or None
        A choice without a value: of the first finding that says no water
        was met, else of the first that says no level is given. None if
        the files say neither.
    """
    for kind in (labels.NOT_ENCOUNTERED, labels.NOT_GIVEN):
        for file, finding in found:
            if finding.kind == kind:
                return Choice(None, kind, finding.written, file, 0)
    return None
