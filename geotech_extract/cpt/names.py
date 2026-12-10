"""Say what a cell of the header of a CPT table names: a quantity, a unit, or nothing.

A column is taken for what its header says it is. A header cell names a
quantity only if, with its unit taken off, it is exactly one of the names
known for that quantity: a name is never looked for inside other words, so
``Friction ratio`` is not a sleeve friction and ``Resource`` not a cone
resistance. The names are those of the combinations of names that stand
together in the headers of source files (``column_name_combinations`` of
the settings).

Where it sits in a run: ``tables.Rules.of`` makes the table of names with
:func:`lexicon`, and ``tables.find_table`` reads each cell of a row that may
be a header with :func:`read_cell`. ``grids.py`` reads the names above a
logger's pairs with :func:`read_cell` too. ``parameters.py`` checks the
combinations of the settings with :func:`lexicon` when it reads them, so
that a name listed for two quantities is refused before any record is read.
``trace.py``, ``depth_scale.py`` and the reader of the supplemental values
use the units of this file, and write the note of a conversion with
:func:`conversion_note`.

When you would change it: to teach the package a unit, in ``_UNITS``. A new
name of a column does not go here: it goes into a combination of the
settings (docs/tasks/add-a-column-name-or-layout.md).

Be careful: a change here changes which columns the sheets are read from,
and so the traces that are stored. The notes of a conversion are stored
words too, in the unit conversions of a trace and in the notes of findings.
``parameters.py``, which both the stages and the database side load,
imports this file: so this file imports only the standard library and
``cells.py`` (``tests/db/test_layers.py`` says why).
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple

from geotech_extract.cells import compared

# The two kinds of unit: a depth is a length, and the other quantities are
# pressures.
LENGTH = "length"
PRESSURE = "pressure"

# The units that are read, each with its kind and the factor that brings a
# value in it to metres or to megapascals. Each factor is the definition of
# the unit (1 kgf/cm2 is 98.0665 kPa; 1 tsf, a short ton-force per square
# foot, is 95.76 kPa).
#
# To add a unit: write it as _unit reads it, in lower case and without
# spaces, "^" or "²" ("kN/m²" is "kn/m2"); give its kind, LENGTH or
# PRESSURE, and its factor. If the notes of a trace should write it with
# capitals, add it to _WRITTEN too. Then run the tests of tests/cpt. A header
# that states the new unit is then read, so the traces of such sheets change.
_UNITS: dict[str, tuple[str, float]] = {
    "m": (LENGTH, 1.0),
    "meter": (LENGTH, 1.0),
    "meters": (LENGTH, 1.0),
    "metre": (LENGTH, 1.0),
    "metres": (LENGTH, 1.0),
    "cm": (LENGTH, 0.01),
    "mm": (LENGTH, 0.001),
    "ft": (LENGTH, 0.3048),
    "feet": (LENGTH, 0.3048),
    "mpa": (PRESSURE, 1.0),
    "mn/m2": (PRESSURE, 1.0),
    "n/mm2": (PRESSURE, 1.0),
    "kpa": (PRESSURE, 1e-3),
    "kn/m2": (PRESSURE, 1e-3),
    "pa": (PRESSURE, 1e-6),
    "bar": (PRESSURE, 0.1),
    "atm": (PRESSURE, 0.101325),
    "kg/cm2": (PRESSURE, 0.0980665),
    "kgf/cm2": (PRESSURE, 0.0980665),
    "t/m2": (PRESSURE, 0.00980665),
    "tsf": (PRESSURE, 0.095760518),
    "psi": (PRESSURE, 0.006894757),
}
# How a unit is written in the notes of a trace, where it is not as read. The
# notes are stored, so a change here changes stored words.
_WRITTEN = {
    "mpa": "MPa",
    "kpa": "kPa",
    "pa": "Pa",
    "mn/m2": "MN/m2",
    "kn/m2": "kN/m2",
    "n/mm2": "N/mm2",
}


def length_factor(unit: str) -> float:
    """Give the factor that brings a length to metres.

    Parameters
    ----------
    unit : str
        A unit of length as it is read (``m``, ``cm``, ``mm``, ...).

    Returns
    -------
    float
        What multiplies a length in that unit to give metres.
    """
    return _UNITS[unit][1]


def conversion_note(unit: str, to: str) -> str:
    """Say that a value was converted from its unit.

    Parameters
    ----------
    unit : str
        The unit the value was written in, as it is read.
    to : str
        The unit it was brought to, as written in the note.

    Returns
    -------
    str
        ``was converted from <unit> to <to>``, the unit as a trace's
        notes write it.
    """
    return f"was converted from {_WRITTEN.get(unit, unit)} to {to}"


QUANTITIES = ("depth", "qc", "fs", "u")
"""The quantities of a trace, in the order of a combination of names."""
# The quantities as the refusal of a name listed for two of them says them.
_IN_WORDS = {
    "depth": "depth",
    "qc": "cone resistance",
    "fs": "sleeve friction",
    "u": "pore pressure",
}

KIND_OF = {"depth": LENGTH, "qc": PRESSURE, "fs": PRESSURE, "u": PRESSURE}
"""Whether a quantity is a length or a pressure."""
# What stands in one pair of round or square brackets: "(MPa)", "[m]".
_BRACKETS = re.compile(r"[\[(]([^\[\]()]*)[\])]")
# A unit written after "in" at the end of a cell: "Cone resistance in MPa".
_IN_A_UNIT = re.compile(r"\bin\s+(\S+)\s*$")
# The marks that may stand before or after a name or a unit, and are taken off.
_EDGES = " :;,."

Lexicon = Mapping[str, str]
"""For each name, in lower case, its quantity."""


@dataclass(frozen=True)
class HeaderCell:
    """What a cell above a table says.

    Attributes
    ----------
    quantity : str or None
        ``depth``, ``qc``, ``fs`` or ``u`` if the cell is a name of one of
        them, else None.
    name : str or None
        The name the cell holds, as it is listed, if it names a quantity.
    unit : str or None
        The unit the cell states, in lower case without spaces; None if it
        states none that is known. A cell that names no quantity has a unit
        only if the unit is all it holds.
    factor : float or None
        What brings a value in that unit to metres or megapascals.
    text : str
        The cell as written, with its white space made single spaces.
    """

    quantity: str | None
    name: str | None
    unit: str | None
    factor: float | None
    text: str


def as_listed(name: str) -> str:
    """Write a name of a column as it is compared.

    It is not :func:`geotech_extract.cpt.supplemental_labels.as_listed`,
    which writes a label of a supplemental value: that one keeps the
    underscores and takes off a closing colon.

    Parameters
    ----------
    name : str
        A name of a column.

    Returns
    -------
    str
        The name in lower case, its underscores and white space as single
        spaces.
    """
    return compared(name.replace("_", " "))


def lexicon(combinations: Sequence[Sequence[str]]) -> Lexicon:
    """Make the table of names from the combinations of the settings.

    Each name of each combination is written as :func:`as_listed` writes
    it, and given the quantity of its place: depth, cone resistance, sleeve
    friction, pore pressure. An empty name, the fourth of a combination
    without a pore pressure, is passed over.

    To add a name: do not change this function. Add a combination that
    holds the name to ``column_name_combinations``, in
    ``resources/defaults.toml`` or in a workspace's ``config.toml``, as
    docs/tasks/add-a-column-name-or-layout.md shows. This function then
    reads it.

    Parameters
    ----------
    combinations : Sequence[Sequence[str]]
        The names that stand together in one header: for the depth, the
        cone resistance, the sleeve friction and the pore pressure, the
        last of which may be empty.

    Returns
    -------
    Lexicon
        Each name with its quantity.

    Raises
    ------
    ValueError
        If a name is listed for two quantities. The message gives the two
        names as the combinations write them, in double quotes, so that a
        search of the settings for each, with its quotes, finds it; and the
        name as compared, in single quotes.
        ``parameters.cpt_parameters`` calls this function when the settings
        are read, so that ``gex extract`` refuses such settings before it
        reads any record.
    """
    table: dict[str, str] = {}
    written: dict[str, str] = {}
    for combination in combinations:
        for quantity, listed in zip(QUANTITIES, combination, strict=True):
            name = as_listed(listed)
            if not name:
                continue
            written.setdefault(name, listed)
            if table.setdefault(name, quantity) != quantity:
                message = (
                    f'"{written[name]}" is listed for the {_IN_WORDS[table[name]]} '
                    f'and "{listed}" for the {_IN_WORDS[quantity]}, and the package '
                    f"compares both as '{name}'"
                )
                raise ValueError(message)
    return table


class _Unit(NamedTuple):
    """A unit read in a header cell.

    Attributes
    ----------
    text : str
        The unit as written, in lower case and without spaces.
    kind : str
        ``LENGTH`` or ``PRESSURE``.
    factor : float
        What brings a value in this unit to metres or to megapascals.
    """

    text: str
    kind: str
    factor: float


@lru_cache(maxsize=4096)
def _unit(text: str) -> _Unit | None:
    """Read a unit.

    Parameters
    ----------
    text : str
        What may be a unit, in lower case.

    Returns
    -------
    _Unit or None
        The unit without spaces, its kind and its factor; None if the text
        is not a unit that is read.
    """
    # A file written in UTF-8 but read one byte at a time shows "²" as "Â²",
    # which is "â²" in lower case.
    unit = text.replace(" ", "").replace("â²", "2").replace("²", "2").replace("^", "")
    unit = unit.strip(_EDGES + "()[]")
    known = _UNITS.get(unit)
    if known is None:
        return None
    kind, factor = known
    return _Unit(unit, kind, factor)


def kind_of(unit: str | None) -> str | None:
    """Say whether a unit is of a length or of a pressure.

    Parameters
    ----------
    unit : str or None
        A unit as :func:`read_cell` gives it.

    Returns
    -------
    str or None
        ``LENGTH`` or ``PRESSURE``; None for no unit.
    """
    return None if unit is None else _UNITS[unit][0]


def read_cell(cell: object, names: Lexicon) -> HeaderCell:
    """Say what a cell above a table names: a quantity, a unit, or nothing.

    The unit, a column number in brackets and a symbol in brackets are
    taken off the cell. What is left must be exactly a name. A symbol in
    brackets must be a name of the same quantity as the words. The unit must
    be of the quantity's kind: a length for the depth, a pressure for the
    others. Anything else in brackets makes the cell name nothing, because
    it is not known what it says of the column.

    Parameters
    ----------
    cell : object
        The cell. Only text can name anything.
    names : Lexicon
        The names of the quantities, from :func:`lexicon`.

    Returns
    -------
    HeaderCell
        The quantity and the unit of the cell.
    """
    if not isinstance(cell, str):
        return HeaderCell(None, None, None, None, "")
    text = " ".join(cell.split())
    words = as_listed(text)
    nothing = HeaderCell(None, None, None, None, text)

    unit, symbol, understood = None, None, True
    for inside in _BRACKETS.findall(words):
        content = inside.strip()
        if not content or content.isdigit():
            continue
        if (found := _unit(content)) is not None:
            unit = found
        elif content in names:
            symbol = content
        else:
            understood = False
    rest = _BRACKETS.sub(" ", words)
    stated = _IN_A_UNIT.search(rest)
    if stated is not None and (found := _unit(stated.group(1))) is not None:
        unit, rest = found, rest[: stated.start()]
    # A bracket left over is a typing slip ("(m)    (", "MPa)").
    rest = " ".join(rest.split()).strip(_EDGES + "()[]")
    *before, last = rest.split(" ")
    if unit is None and (found := _unit(last)) is not None:
        # The unit as a last word ("Cone resistance kg/cm2"), or alone.
        unit, rest = found, " ".join(before)

    if not rest and symbol is None:
        if unit is None or not understood:
            return nothing
        return HeaderCell(None, None, unit.text, unit.factor, text)
    name = rest or symbol
    quantity = None if name is None else names.get(name)
    if quantity is None or not understood:
        return nothing
    if symbol is not None and names[symbol] != quantity:
        return nothing
    if unit is not None and unit.kind != KIND_OF[quantity]:
        return nothing
    if unit is None:
        return HeaderCell(quantity, name, None, None, text)
    return HeaderCell(quantity, name, unit.text, unit.factor, text)
