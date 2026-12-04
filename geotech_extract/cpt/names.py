"""Say what the header cell of a CPT table names.

A column is taken for what its header says it is. A header cell names a
quantity only if, with its unit taken off, it is exactly one of the names
known for that quantity: a name is never looked for inside other words, so
``Friction ratio`` is not a sleeve friction and ``Resource`` not a cone
resistance. The names are those of the combinations of names that stand
together in the headers of source files.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache

from geotech_extract.cells import compared

LENGTH = "length"
PRESSURE = "pressure"

# The units that are read, with the factor that brings a value to metres or
# to megapascals. They are written here without spaces, "^" or "²".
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
# How a unit is written in the notes of a trace, where it is not as read.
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

KIND_OF = {"depth": LENGTH, "qc": PRESSURE, "fs": PRESSURE, "u": PRESSURE}
"""Whether a quantity is a length or a pressure."""
_BRACKETS = re.compile(r"[\[(]([^\[\]()]*)[\])]")
_IN_A_UNIT = re.compile(r"\bin\s+(\S+)\s*$")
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
    """Write a name as it is compared.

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
    """Make the table of names from the combinations of the parameters.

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
        If a name is listed for two quantities.
    """
    table: dict[str, str] = {}
    for combination in combinations:
        for quantity, listed in zip(QUANTITIES, combination, strict=True):
            name = as_listed(listed)
            if not name:
                continue
            if table.setdefault(name, quantity) != quantity:
                message = f"{name!r} is listed for {table[name]} and for {quantity}"
                raise ValueError(message)
    return table


@lru_cache(maxsize=4096)
def _unit(text: str) -> tuple[str, str, float] | None:
    """Read a unit.

    Parameters
    ----------
    text : str
        What may be a unit, in lower case.

    Returns
    -------
    tuple[str, str, float] or None
        The unit without spaces, its kind and its factor; None if the text
        is not a unit that is read.
    """
    # "²" written in UTF-8 and read a byte a character is "Â²" ("â²" in
    # lower case).
    unit = text.replace(" ", "").replace("â²", "2").replace("²", "2").replace("^", "")
    unit = unit.strip(_EDGES + "()[]")
    known = _UNITS.get(unit)
    return None if known is None else (unit, *known)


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
    """Say what a cell above a table names.

    Parameters
    ----------
    cell : object
        The cell. Only text can name anything.
    names : Lexicon
        The names of the quantities, from :func:`lexicon`.

    Returns
    -------
    HeaderCell
        The quantity and the unit of the cell. The cell names a quantity
        only if what is left of it, once its unit, a column number in
        brackets and a symbol in brackets are taken off, is exactly a name;
        a symbol in brackets must be of the same quantity as the words, and
        the unit of the quantity's kind. Anything else in brackets makes the
        cell name nothing: it is not known what it says of the column.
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
    # A bracket left over is a slip of the hand ("(m)    (", "MPa)").
    rest = " ".join(rest.split()).strip(_EDGES + "()[]")
    *before, last = rest.split(" ")
    if unit is None and (found := _unit(last)) is not None:
        # The unit as a last word ("Cone resistance kg/cm2"), or alone.
        unit, rest = found, " ".join(before)

    if not rest and symbol is None:
        if unit is None or not understood:
            return nothing
        return HeaderCell(None, None, unit[0], unit[2], text)
    name = rest or symbol
    quantity = None if name is None else names.get(name)
    if quantity is None or not understood:
        return nothing
    if symbol is not None and names[symbol] != quantity:
        return nothing
    if unit is not None and unit[1] != KIND_OF[quantity]:
        return nothing
    return HeaderCell(
        quantity,
        name,
        None if unit is None else unit[0],
        None if unit is None else unit[2],
        text,
    )
