"""Tie a sheet of values to the sounding of its file that its name names.

A workbook can hold several soundings (sheets with a trace) and sheets of
values (sheets with no trace that state a level, a predrill depth, a reason,
an area ratio or a collapse depth). Where a file gives each sounding a sheet
of values of its own (``General (CPT02)`` beside ``Test(CPT02)``, ``402 B
Header`` beside ``402 B Data``), the name says which sounding the sheet is
of. A sheet of values is weighed with the sounding its name ties it to,
where it ties to exactly one sounding of its file, whether that sounding
stands or the quality filter rejected it; else with the first sounding of
its file that stands, and where none stands, with the first. A sheet tied
to a sounding that does not stand is so weighed with no sounding that
stands, as are the sheets of a file none of whose soundings stands.

Where it sits in a run: pass 2 (``values.predrill_by_the_trace``) and pass 3
(``soundings.consolidate``) of ``gex curate`` each call :func:`weighed_with`,
after the quality filter and before any sounding is folded. It reads only
the sheets of the picture and the state; it calls nothing else of the
package.

When you would change it: when the name of a sheet of values names its
sounding in a way that :func:`residual` does not read, or names it with a
word that names no sounding: add such a word to ``GENERIC_WORDS``. Why a
sheet of values goes by its name: docs/methods/curation.md, rule 7.

Be careful: the README lists the generic words one by one (in "What
curation decides"), and
``test_the_generic_words_of_the_readme_are_those_of_the_code`` fails
when that list is not equal to ``GENERIC_WORDS``: change both.
"""

import re
from collections.abc import Iterable

from geotech_extract.curate.picture import Sheet, SheetKey
from geotech_extract.curate.state import CPT, State

GENERIC_WORDS = frozenset(
    {
        "page", "cover", "presentation", "cone", "zero", "zeroes", "zeros",
        "log", "bore", "general", "header", "headers", "cpt", "cptu", "scpt",
        "scptu", "details", "detail", "description", "point", "data", "raw",
        "dileneated", "delineated", "test", "tests", "with", "averages",
        "info", "information", "summary", "sheet", "the", "of", "and", "for",
    }
)  # fmt: skip
"""Words that name no sounding. They are the words that stand in the sheet
names of 5 or more of the 1,322 files of NZGD (December 2026) that hold two or
more sheets with a trace and a sheet of values (the misspelt ``dileneated`` in
589 of them), with their plain variants (``headers``, ``detail``, ``tests``,
``delineated``, ``scpt``, ``scptu``, and ``sheet`` of Excel's ``Sheet2``) and
words that name nothing (``info``,
``information``, ``summary``, ``the``, ``of``, ``and``, ``for``). A generic
word that is missing leaves a sheet untied, which weighs it with the first
sounding of its file that stands, as before: the safe side."""

_TOKEN_BREAK = re.compile(r"[^A-Za-z0-9]+")
# A label: up to 6 letters, 1 to 4 digits, at most one letter (``02``,
# ``3A``, ``CPTU001B``, ``HN22``).
_LABEL = re.compile(r"([A-Za-z]{0,6})([0-9]{1,4})([A-Za-z]?)")
# The letters of Excel's own name of a sheet (``Sheet2``): a token they lead
# is no label, and says nothing.
_EXCEL = "sheet"


def residual(name: str | None) -> frozenset[str]:
    """Give the labels of the name of a sheet and its words that are not generic.

    Parameters
    ----------
    name : str or None
        The name of a sheet; None for a file without sheets.

    Returns
    -------
    frozenset[str]
        The labels and words of the name, cut at every character that is
        not a letter or a digit of ASCII. A label (up to 6 letters, 1 to 4
        digits, at most one letter) counts as its letters in lower case
        (none where they are a generic word), its number without leading
        zeros and its last letter in lower case: ``CPTU001B`` gives ``1b``,
        ``HN22`` gives ``hn22``; one led by ``sheet`` (``Sheet2``) is
        dropped. Any other token is a word, in lower case, dropped where it
        is generic (``GENERIC_WORDS``); a single letter is kept.
    """
    found = set()
    for token in _TOKEN_BREAK.split(name or ""):
        if not token:
            continue
        label = _LABEL.fullmatch(token)
        if label is None:
            if token.lower() not in GENERIC_WORDS:
                found.add(token.lower())
            continue
        letters, number, last = label.groups()
        letters = letters.lower()
        if letters == _EXCEL:
            continue
        if letters in GENERIC_WORDS:
            letters = ""
        found.add(f"{letters}{int(number)}{last.lower()}")
    return frozenset(found)


def tied_to(name: str | None, traced: Iterable[Sheet]) -> Sheet | None:
    """Give the one sheet with a trace that a sheet of values ties to by its name.

    Parameters
    ----------
    name : str or None
        The name of the sheet of values.
    traced : Iterable[Sheet]
        The sheets with a trace of its file.

    Returns
    -------
    Sheet or None
        The sheet whose residual (:func:`residual`) equals the name's; where
        none does, the sheet whose residual holds the name's and more. None
        where the name's residual is empty, or where that gives no sheet or
        several.
    """
    own = residual(name)
    if not own:
        return None
    of = [(sheet, residual(sheet.source_sheet)) for sheet in traced]
    found = [sheet for sheet, other in of if other == own] or [
        sheet for sheet, other in of if own < other
    ]
    return found[0] if len(found) == 1 else None


def weighed_with(state: State) -> dict[SheetKey, Sheet]:
    """Give the sounding each sheet of values is weighed with.

    Both places that weigh a sheet of values with a sounding (the pass
    within a record, :func:`geotech_extract.curate.soundings.clusters`, and
    the choice of a predrill depth by a trace,
    :func:`geotech_extract.curate.values.predrill_by_the_trace`) take it
    from here, after the quality filter and before any sounding is folded.

    Parameters
    ----------
    state : State
        What stands: its picture's sheets, in the order of the source, and
        the soundings the quality filter rejected, which do not stand.

    Returns
    -------
    dict[SheetKey, Sheet]
        For each sheet of values whose file (of its record) holds a sheet
        with a trace: the sheet with a trace of its file it ties to
        (:func:`tied_to`) among all of them, whether it stands or not; where
        it ties to none, the first of them that stands, else the first of
        them. A sheet of values tied to a sounding that does not stand, or
        of a file none of whose soundings stands, is so weighed with no
        sounding that stands. A sheet of values of a file with no sheet with
        a trace is not given.
    """
    sheets = state.picture.sheets
    traced: dict[tuple[int, str], list[Sheet]] = {}
    stands: set[SheetKey] = set()
    for sheet in sheets:
        if sheet.cpt_id is not None:
            traced.setdefault((sheet.record_id, sheet.source_file), []).append(sheet)
            if state.standing((CPT, sheet.cpt_id)):
                stands.add(sheet.key)
    found = {}
    for sheet in sheets:
        of_file = traced.get((sheet.record_id, sheet.source_file))
        if sheet.cpt_id is not None or of_file is None:
            continue
        tied = tied_to(sheet.source_sheet, of_file)
        if tied is None:
            tied = next((one for one in of_file if one.key in stands), of_file[0])
        found[sheet.key] = tied
    return found
