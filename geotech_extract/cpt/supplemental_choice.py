"""Choose the values of a record among the findings of its files.

The reader of the values beside a CPT trace
(:mod:`geotech_extract.cpt.supplemental`) makes a :class:`Finding` of every
value it finds; :func:`choose` gives one value of each kind for a record
by a stated rule, and curation applies it as the stage does. The rule ranks
the findings (a measured level before a stated one, for example). Among
those of the best rank it takes a file of the trace, then the value that
most files agree on, then the first.

Where it sits in a run: in the ``cpt`` stage,
``supplemental_record.read_record`` calls :func:`choose` for each sheet and
for the record as a whole. In ``gex curate``, ``curate/values.py`` (``among``
and ``predrill_by_the_trace``) and ``curate/picture.py`` call it again, with
the predrill depth ranked by the trace where there is one
(``curate.predrill.rank_by``).

When you would change it: to change how one value is chosen among the
findings of a record. The rule is also written in the README and in
docs/methods/curation.md: change them with it.

Be careful: a change here changes the values of the sheets that
``gex build-db`` stores and the values that curation chooses. It uses
``_DECIMALS`` of ``supplemental.py`` and ``_number`` of
``supplemental_words.py``. Curation imports this file, so it must not load
the readers of files (``tests/db/test_layers.py`` lists what curation may
import of the stage).
"""

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import partial

from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.cpt.supplemental import _DECIMALS, VALUES, Finding
from geotech_extract.cpt.supplemental_labels import (
    ASSUMED_GROUNDWATER_LEVEL,
    COLLAPSE_DEPTH,
    CONE_AREA_RATIO,
    GROUNDWATER_LEVEL,
    PREDRILL_DEPTH,
    TERMINATION_REASON,
)
from geotech_extract.cpt.supplemental_words import _number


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
    files_ranked_best : tuple[str, ...]
        The files with a finding of the best rank, each once, in the order
        of the files: those the choice was made among, before the files of
        the trace were taken. Curation says from them why a value was kept
        (:func:`geotech_extract.curate.values.among`); the stage writes
        nothing of them. Empty only for a groundwater level of which the
        files only say why there is none (a reason, whose value is None
        too, has its files).
    """

    value: float | None
    kind: str
    written: str
    file: str
    distinct: int
    files_ranked_best: tuple[str, ...] = ()


def choose(
    findings: Mapping[str, Sequence[Finding]],
    trace_files: Collection[str] = (),
    rank_of_a_predrill: Callable[[Finding], int | None] | None = None,
) -> dict[str, Choice | None]:
    """Choose the values of a record from the findings of its files.

    Parameters
    ----------
    findings : Mapping[str, Sequence[Finding]]
        For each file of the record, in the order of the files, the
        findings of its sheets.
    trace_files : Collection[str], optional
        The files a trace of the record was read from.
    rank_of_a_predrill : Callable[[Finding], int or None] or None, optional
        What ranks the findings of the predrill depth, the best 0, in place
        of the reader's rule: curation's, which judges a depth by the trace
        (:func:`geotech_extract.curate.predrill.rank_by`). The reader's
        (a depth before a 0) where None, as the reader itself chooses.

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
        not 0 before a 0 (or as ``rank_of_a_predrill`` ranks it). Among
        findings that rank alike, those of the files of the trace are
        taken; then the value most files agree on; then the first. Where
        the files only say why there is no groundwater level, the choice has
        no value and the kind says why.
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
        of_quantity.get(PREDRILL_DEPTH, []),
        trace_files,
        rank_of_a_predrill or _rank_of_a_predrill,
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
        0 for a depth, 1 for a 0: the reader has no trace to judge a depth
        by. Curation chooses again by the trace of the sounding
        (:mod:`geotech_extract.curate.predrill`). None for a finding without
        a value.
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
    # Each file once, in the order of the files (a dict keeps the order in
    # which its keys were first given).
    files_ranked_best = tuple(dict.fromkeys(file for file, _ in among))
    of_the_trace = [entry for entry in among if entry[0] in trace_files]
    among = of_the_trace or among
    files: Counter[float | str] = Counter()
    for value, _ in {(_same(finding), file) for file, finding in among}:
        files[value] += 1
    most = max(files.values())
    file, finding = next(entry for entry in among if files[_same(entry[1])] == most)
    return Choice(
        finding.value, finding.kind, finding.written, file, distinct, files_ranked_best
    )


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
