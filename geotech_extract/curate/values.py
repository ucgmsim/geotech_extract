"""Choose the values beside a sounding among the sheets of its record.

Each sheet holds what it states itself. Where sheets are brought together
(those of one sounding, those of one record), the value that stands for
them is chosen as the reader of the values chooses among the findings of a
record (:func:`geotech_extract.cpt.supplemental_choice.choose`): the better kind
first (a measured level before a stated one), then the sheet that has the
trace, then the value most sheets hold, then the first sheet. An assumed
or estimated level has columns of its own and is never chosen as the
groundwater level. A predrill depth is ranked by the trace of the sounding
where there is one (:mod:`geotech_extract.curate.predrill`).

Where it sits in a run: the passes of ``gex curate`` call these functions,
each from its own pass:

- :func:`predrill_by_the_trace` from
  :func:`geotech_extract.curate.run._run_the_passes`, just after the quality
  filter;
- :func:`of_the_cluster` from :func:`geotech_extract.curate.soundings.consolidate`,
  when the copies of a sounding within a record are folded into one;
- :func:`fill_from` from :func:`geotech_extract.curate.identical.apply`, when
  records with identical or near-identical soundings are merged;
- :func:`record_wide` from :func:`geotech_extract.curate.run._run_the_passes`,
  after the passes of the boreholes;
- :func:`standing_rows` from :func:`geotech_extract.curate.run.curate`, for the
  report ``value_conflicts.csv``.

:mod:`geotech_extract.summary` calls :func:`among` too: it chooses the values
of each record again for the summary. The choice is made by the rule of the
reader of the values (``supplemental_choice.choose``); a predrill depth is
ranked by ``predrill.rank_by``, and a sheet of values is weighed with the
sounding that ``ties.weighed_with`` gives.

When you would change it: when a value beside a sounding should be taken
from other sheets, or in another order. Read docs/methods/curation.md
(rules 6 to 8) first, and section 9 of docs/tasks/trace-a-value.md, which
follows a value back through these functions.

Be careful: the words that say why a value was kept are stored. They are
the constants ``BY_THE_TRACE``, ``OF_THE_TRACE``, ``OF_MOST_SHEETS``,
``THE_FIRST``, ``KEPT_BY_THE_SOUNDING`` and ``NOT_GIVEN``, and the words of
``_BY_RANK``. Curation writes them to the column ``why`` of
``reports/curation/value_conflicts.csv``. The order of ``_GROUPS`` sets the
order of the rows that one cluster adds to ``value_conflicts.csv``. The last
kind of each group is the kind of a value whose sheet names none of the
group's kinds: it decides how that value ranks. ``tests/curate/test_values.py``
pins ``_GROUPS`` field by field; a change of it needs a CHANGELOG entry and
the proof that AGENTS.md (rule 8) asks for.

The details follow. The words of this module:

- A *sheet* (:class:`geotech_extract.curate.picture.Sheet`) is one sheet of a
  file of a record. A sheet that gave a trace has a ``cpt_id``. A *sheet of
  values* states values, such as a groundwater level, but gave no trace: its
  ``cpt_id`` is None.
- A *SheetKey* tells one sheet from every other: the record it was read
  under, its file, and its name.
- The *state* (:class:`geotech_extract.curate.state.State`) holds what the
  passes left: which tests stand, under which record, and what each sheet
  holds now.
- A test is named by a pair, its kind and its id. ``(CPT, cpt_id)`` is the
  sounding ``cpt_id``, as in ``state.holder((CPT, cpt_id))``, which gives the
  record that holds it now.
- A *cluster* is the sheets of one record that hold one sounding: the
  soundings whose traces match, directly or through others, and the sheets of
  values weighed with one of them
  (:func:`geotech_extract.curate.ties.weighed_with`). The sheets of values of
  one file that are weighed with no sounding are a cluster of their own.
  Curation folds into the sounding that stands the copies that match it and
  lie within its depths; a copy that reaches above or below it stays a
  sounding.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np

from geotech_extract.cpt import supplemental, supplemental_choice
from geotech_extract.cpt import supplemental_labels as labels
from geotech_extract.curate import predrill, ties
from geotech_extract.curate.picture import Sheet, SheetKey, sheet_order
from geotech_extract.curate.state import CPT, Conflict, State


@dataclass(frozen=True)
class _Group:
    """The columns of a sheet that hold one value.

    Attributes
    ----------
    chosen_as : str
        The value of ``supplemental.VALUES`` that the columns are chosen as.
    quantity : str
        The quantity of its findings.
    value : str
        The column of the value; of a reason, of its class.
    kind : str or None
        The column of the kind of the value, if it has one.
    written : str or None
        The column of the value as written, if it has one.
    kinds : tuple[str, ...]
        The kinds the value may be of; the last is taken for a value
        without a kind.
    never : tuple[str, ...]
        The kinds that a value of these columns never has. A sheet's value
        whose kind is one of them does not belong to these columns, and is
        passed over. (An assumed level is never the groundwater level.)
    """

    chosen_as: str
    quantity: str
    value: str
    kind: str | None = None
    written: str | None = None
    kinds: tuple[str, ...] = (labels.STATED,)
    never: tuple[str, ...] = ()

    @property
    def columns(self) -> tuple[str, ...]:
        """The columns of the group.

        Returns
        -------
        tuple[str, ...]
            The column of the value, and those of its kind and its words.
        """
        return tuple(c for c in (self.value, self.kind, self.written) if c)


_GROUPS = (
    _Group(
        chosen_as=supplemental.GROUNDWATER_LEVEL,
        quantity=supplemental.GROUNDWATER_LEVEL,
        value="measured_gwl_m",
        kind="measured_gwl_kind",
        kinds=labels.LEVEL_KINDS,
        never=labels.ASSUMED_KINDS,
    ),
    _Group(
        chosen_as=supplemental.ASSUMED_GROUNDWATER_LEVEL,
        quantity=supplemental.GROUNDWATER_LEVEL,
        value="assumed_gwl_m",
        kind="assumed_gwl_kind",
        kinds=labels.ASSUMED_KINDS,
    ),
    _Group(
        chosen_as=supplemental.COLLAPSE_DEPTH,
        quantity=supplemental.COLLAPSE_DEPTH,
        value="collapse_depth_m",
    ),
    _Group(
        chosen_as=supplemental.CONE_AREA_RATIO,
        quantity=supplemental.CONE_AREA_RATIO,
        value="cone_area_ratio",
    ),
    _Group(
        chosen_as=supplemental.PREDRILL_DEPTH,
        quantity=supplemental.PREDRILL_DEPTH,
        value="predrill_depth_m",
    ),
    _Group(
        chosen_as=supplemental.TERMINATION_REASON,
        quantity=supplemental.TERMINATION_REASON,
        value="termination_class",
        written="termination_as_written",
    ),
)
"""The values beside a sounding, each with the columns that go with it."""

_BY_RANK = {
    "measured_gwl_m": "a measured level before a derived one, and either before a "
    "stated one",
    "assumed_gwl_m": "an estimated level before an assumed one",
    "predrill_depth_m": "a predrill depth that is not 0 before a 0",
    "cone_area_ratio": "an area ratio stated by name before the factor of a logging "
    "program",
    "termination_class": "a reason under a label of its own before one in a remark, "
    "and either before a target depth that was not reached",
}
"""Why a value was kept where its finding ranks before the others, by its column."""

BY_THE_TRACE = (
    "a 0, or a predrill depth that the trace does not contradict, before a depth "
    "that it contradicts"
)
"""Why a predrill depth was kept where it ranks before a depth that the
sounding's trace contradicts (:func:`geotech_extract.curate.predrill.contradiction`);
:func:`by_the_trace` adds how the trace contradicts it."""

# The next five constants are the other words of ``why``, the reason that a
# row of ``value_conflicts.csv`` gives. The first three name the step of the
# choice that kept the value (after its rank: ``_BY_RANK`` gives the words for
# the rank).
# KEPT_BY_THE_SOUNDING is the reason where a sounding keeps its own value
# over a copy's (fill_from, standing_rows). NOT_GIVEN is the reason where
# sheets disagree in record_wide, so that no sheet is given the value. These
# words are stored: do not change them without a CHANGELOG entry.
OF_THE_TRACE = "the sheet of the trace"
OF_MOST_SHEETS = "the value most sheets state"
THE_FIRST = "the first sheet in the order of the source"
KEPT_BY_THE_SOUNDING = (
    "a sounding keeps what it states; a copy of another record gives it only what "
    "it states none of"
)
NOT_GIVEN = "the sheets of the sounding differ: none of them is given the value"
"""Why a value was kept, or none given, where sheets state different values."""


@dataclass(frozen=True)
class Chosen:
    """The value chosen among several sheets.

    Attributes
    ----------
    values : dict[str, object]
        The value with its kind or its words, by their columns, as the
        sheet that was chosen holds them.
    source : SheetKey
        The sheet that was chosen.
    distinct : int
        How many distinct values the sheets that could have been chosen
        hold.
    candidates : list[tuple[object, SheetKey]]
        Every value that a sheet holds, with its sheet, in the order of
        the sheets.
    why : str
        Where the sheets hold more than one value: what the value chosen
        was taken by (its rank, the sheet of the trace, the most sheets,
        the order of the sheets); else empty.
    """

    values: dict[str, object]
    source: SheetKey
    distinct: int
    candidates: list[tuple[object, SheetKey]]
    why: str = ""


def _finding(
    group: _Group, values_of_sheet: Mapping[str, object], label: str = ""
) -> supplemental.Finding:
    """Make the finding that a sheet's value of a group is.

    Parameters
    ----------
    group : _Group
        The group of columns.
    values_of_sheet : Mapping[str, object]
        What the sheet holds, by column.
    label : str, optional
        The label, as written, of a finding of the sheet that holds the
        value: what the reader ranks an area ratio and a reason by.

    Returns
    -------
    supplemental.Finding
        The value as a finding of the reader, of the kind the sheet names
        (the last of the group's kinds if it names none of them), under the
        label.
    """
    # The row and the column of the finding are given as 0: they are
    # placeholders. The choice reads the label of a finding, never its row
    # or its column.
    value = values_of_sheet[group.value]
    if group.quantity == supplemental.TERMINATION_REASON:
        written = values_of_sheet.get(group.written or "") or value
        return supplemental.Finding(
            quantity=group.quantity,
            value=None,
            kind=str(value),
            label=label,
            written=str(written),
            row=0,
            column=0,
        )
    kind = values_of_sheet.get(group.kind or "")
    if kind not in group.kinds:
        kind = group.kinds[-1]
    number = float(value)  # ty: ignore[invalid-argument-type]
    return supplemental.Finding(
        quantity=group.quantity,
        value=number,
        kind=str(kind),
        label=label,
        written=str(value),
        row=0,
        column=0,
    )


def among(
    sheets: Sequence[Sheet],
    held: Callable[[Sheet], Mapping[str, object]],
    labels: Callable[[Sheet], Mapping[str, Sequence[str]]] | None = None,
    trace: np.ndarray | None = None,
) -> dict[str, Chosen]:
    """Choose each value beside a sounding among sheets.

    Parameters
    ----------
    sheets : Sequence[Sheet]
        The sheets, in the order of the source: of two that rank alike the
        first is taken.
    held : Callable[[Sheet], Mapping[str, object]]
        What gives the values a sheet holds now.
    labels : Callable[[Sheet], Mapping[str, Sequence[str]]] or None, optional
        What gives the labels of the findings that hold those values
        (``State.labels_of``); None where the sheets have none. This
        parameter is not the module ``labels`` (``supplemental_labels``)
        that this module imports: inside this function the name means the
        parameter.
    trace : np.ndarray or None, optional
        The readings of the sounding the values are chosen for: a predrill
        depth is then ranked by them
        (:func:`geotech_extract.curate.predrill.rank_by`): a depth they do
        not contradict, then a 0, then a depth they contradict. None for
        the reader's rank, a depth before a 0.

    Returns
    -------
    dict[str, Chosen]
        For the column of each value that a sheet holds: what
        :func:`geotech_extract.cpt.supplemental_choice.choose` chooses among the
        sheets, each sheet standing as a file of a record and each of its
        values as a finding under each label of the findings that hold it,
        so that the value ranks as the reader ranks the best of them (an
        area ratio stated by name before a program's factor, a reason under
        a label of its own before one in a remark), and a predrill depth by
        the trace. A level of an assumed kind among the measured ones is no
        value and is not counted.
    """
    rank = None if trace is None else predrill.rank_by(trace)
    # The choice of the extraction chooses among the FILES of a record, each
    # named by text. Here each sheet goes in as such a "file", named by its
    # place in ``sheets`` as text ("0", "1", ...), so that the same rule
    # chooses among sheets. ``choice.file`` is then that place.
    values_by_place = {str(place): held(sheet) for place, sheet in enumerate(sheets)}
    key_of = {str(place): sheet.key for place, sheet in enumerate(sheets)}
    findings: dict[str, list[supplemental.Finding]] = {
        place: [] for place in values_by_place
    }
    # For the column of each group, the value each sheet holds, by the place
    # of the sheet.
    values_by_column: dict[str, dict[str, object]] = {}
    candidates: dict[str, list[tuple[object, SheetKey]]] = {}
    for (place, values), sheet in zip(values_by_place.items(), sheets, strict=True):
        named = {} if labels is None else labels(sheet)
        for group in _GROUPS:
            if values.get(group.value) is None:
                continue
            if values.get(group.kind or "") in group.never:
                continue
            findings[place].extend(
                _finding(group, values, label)
                for label in named.get(group.value) or ("",)
            )
            values_by_column.setdefault(group.value, {})[place] = values[group.value]
            candidates.setdefault(group.value, []).append(
                (values[group.value], key_of[place])
            )
    with_a_trace = [
        str(place) for place, sheet in enumerate(sheets) if sheet.cpt_id is not None
    ]
    choices = supplemental_choice.choose(findings, with_a_trace, rank)
    chosen = {}
    for group in _GROUPS:
        choice = choices[group.chosen_as]
        if choice is None or group.value not in candidates:
            continue
        source = values_by_place[choice.file]
        why = ""
        value_by_place = values_by_column[group.value]
        if len(set(value_by_place.values())) > 1:
            why = _why(group, value_by_place, choice, with_a_trace, trace)
        chosen[group.value] = Chosen(
            {column: source.get(column) for column in group.columns},
            key_of[choice.file],
            choice.distinct,
            candidates[group.value],
            why,
        )
    return chosen


def _why(
    group: _Group,
    value_by_place: Mapping[str, object],
    choice: supplemental_choice.Choice,
    with_a_trace: Sequence[str],
    trace: np.ndarray | None = None,
) -> str:
    """Say what the value of a sheet was chosen by among sheets that differ.

    Parameters
    ----------
    group : _Group
        The group of columns.
    value_by_place : Mapping[str, object]
        The value of the group that each sheet holds, by the place of the
        sheet.
    choice : supplemental_choice.Choice
        What :func:`geotech_extract.cpt.supplemental_choice.choose` chose:
        the place of the sheet whose value was kept (``file``), and the
        places of the sheets whose findings rank best
        (``files_ranked_best``).
    with_a_trace : Sequence[str]
        The places of the sheets with a trace.
    trace : np.ndarray or None, optional
        The readings a predrill depth is ranked by (:func:`among`).

    Returns
    -------
    str
        The first step of the rule of the choice that sets the value apart
        from every other value: its rank (in the words of its column; of a
        predrill depth where the trace contradicts one of the depths,
        :func:`by_the_trace`), the sheet of the trace, the most sheets, else
        the order of the sheets. The values are compared as the sheets hold
        them, not rounded as the choice compares them.
    """
    kept = choice.file
    value = value_by_place[kept]
    # The other sheets whose findings rank as well as those of the sheet kept.
    alike = [place for place in choice.files_ranked_best if place != kept]
    if all(value_by_place[place] == value for place in alike):
        if group.value == "predrill_depth_m" and any(
            predrill.contradiction(float(depth), trace)  # ty: ignore[invalid-argument-type]
            for depth in value_by_place.values()
        ):
            return by_the_trace(value_by_place.values(), trace)
        return _BY_RANK[group.value]
    if kept in with_a_trace:
        alike = [place for place in alike if place in with_a_trace]
        if all(value_by_place[place] == value for place in alike):
            return OF_THE_TRACE
    sheets_of = Counter(value_by_place[place] for place in [kept, *alike])
    if all(
        sheets_of[other] < sheets_of[value] for other in sheets_of if other != value
    ):
        return OF_MOST_SHEETS
    return THE_FIRST


def by_the_trace(depths: Iterable[object], trace: np.ndarray | None) -> str:
    """Say why the rank of the trace chose among predrill depths.

    Parameters
    ----------
    depths : Iterable[object]
        The values stated, in metres.
    trace : np.ndarray or None
        The readings they were judged by.

    Returns
    -------
    str
        ``BY_THE_TRACE``, then how the trace contradicts the depths it
        contradicts: ``predrill.FIRM_GROUND_ABOVE``, ``predrill.ENDS_ABOVE``,
        or both, in that order.
    """
    found = {
        predrill.contradiction(float(depth), trace)  # ty: ignore[invalid-argument-type]
        for depth in depths
    }
    how = [
        reason
        for reason in (predrill.FIRM_GROUND_ABOVE, predrill.ENDS_ABOVE)
        if reason in found
    ]
    return f"{BY_THE_TRACE}: {', or '.join(how)}"


def _in_source_order(state: State, sheets: Sequence[Sheet]) -> list[Sheet]:
    """Put sheets in the order of the source.

    Parameters
    ----------
    state : State
        The state, for the records of the sheets.
    sheets : Sequence[Sheet]
        The sheets.

    Returns
    -------
    list[Sheet]
        The sheets by record, file and sheet in natural order.
    """
    return sorted(sheets, key=lambda sheet: sheet_order(state.picture.records, sheet))


def _stated_by(state: State, key: SheetKey, column: str) -> SheetKey:
    """Give the sheet that states the value a sheet holds now.

    Parameters
    ----------
    state : State
        What each sheet was given.
    key : SheetKey
        The sheet that holds the value.
    column : str
        The column of the value.

    Returns
    -------
    SheetKey
        The sheet's own key, or that of the sheet it was given the value by.
    """
    given = state.given.get(key, {})
    return given[column][1] if column in given else key


def _named(state: State, stated_by: SheetKey, record_id: int) -> str:
    """Name a sheet for a row of a record.

    Parameters
    ----------
    state : State
        What each record holds.
    stated_by : SheetKey
        The sheet.
    record_id : int
        The record of the row that names it.

    Returns
    -------
    str
        The file and the sheet (``file / sheet``; the file alone for a file
        without sheets), with the source's number of its record where that
        is another record.
    """
    of_record, file, sheet = stated_by
    named = f"{file} / {sheet}" if sheet else file
    if of_record != record_id:
        named += f" of record {state.picture.records[of_record].number}"
    return named


def _row(state: State, decided: Conflict) -> dict[str, object]:
    """Make the row of the report of a value that sheets state differently.

    Parameters
    ----------
    state : State
        What each record holds.
    decided : Conflict
        The decision.

    Returns
    -------
    dict[str, object]
        The row, by ``CONFLICT_COLUMNS`` of :mod:`geotech_extract.curate.run`:
        the record, the column, the distinct values, the sounding, each
        value with the sheet that states it, the value kept and why.
    """
    record_id = decided.record_id
    return {
        "record_id": record_id,
        "source_record_id": state.picture.records[record_id].number,
        "column": decided.column,
        "values": "; ".join(
            str(value)
            for value in sorted({value for value, _ in decided.stated}, key=str)
        ),
        "cpt_id": decided.cpt_id,
        "sheets": "; ".join(
            f"{value} in {_named(state, key, record_id)}"
            for value, key in decided.stated
        ),
        "kept": decided.kept,
        "why": decided.why,
    }


def conflict(
    state: State,
    record_id: int,
    cpt_id: int | None,
    column: str,
    candidates: Sequence[tuple[object, SheetKey]],
    kept: object,
    why: str,
    of_sheet: SheetKey | None = None,
) -> Conflict:
    """Record a value that sheets state differently, and the one kept.

    Parameters
    ----------
    state : State
        What each record and sheet holds.
    record_id : int
        The record that holds the sounding, or the sheets.
    cpt_id : int or None
        The sounding whose copies state the values; None for the sheets of
        a record, and for a sheet of values.
    column : str
        The column of ``cpt`` the values are of.
    candidates : Sequence[tuple[object, SheetKey]]
        Each value with the sheet that holds it, in the order of the sheets.
    kept : object
        The value the sounding keeps; None where none is given.
    why : str
        Why that value is kept, or none given.
    of_sheet : SheetKey or None, optional
        The sheet of values whose own values were chosen among again
        (:func:`predrill_by_the_trace`); None for every other decision.

    Returns
    -------
    Conflict
        The decision, each value with the sheet that states it now: the
        sheet's own, or the one it was given the value by.
    """
    stated = tuple((value, _stated_by(state, key, column)) for value, key in candidates)
    return Conflict(record_id, cpt_id, column, stated, kept, why, of_sheet)


def standing_rows(state: State, conflicts: Sequence[Conflict]) -> list[dict]:
    """Make the rows of the report of value conflicts, as things stand at the end.

    A pass records a decision about a sounding as things stood at that
    pass. A later pass can fold that sounding into another one. So each row
    names the sounding that stands at the end, not the one of the decision.

    Parameters
    ----------
    state : State
        What stands, once every pass has ended.
    conflicts : Sequence[Conflict]
        The decisions (:func:`conflict`), in the order they were made.

    Returns
    -------
    list[dict]
        A row for each decision (:func:`_row`), but none for a decision
        whose sounding the quality filter rejected. A rejected sounding is
        not stored as a sounding (no row of ``cpt``, no readings, no
        values): ``rejected_test`` names it, and the findings of its sheet
        stay as extracted where its record stands.

        A decision whose sounding was folded later: a later merge can fold
        a copy within one record into the sounding of another record. The
        row then names the sounding that stands for the copy, and the
        record that holds that sounding. The value kept is the value that
        this sounding holds. The reason is the decision's own reason where
        the decision chose that value. Otherwise the reason is
        ``KEPT_BY_THE_SOUNDING``: the sounding that stands keeps what it
        states.

        A decision whose sounding still stands, but under another record,
        or with another value kept: its row is made in the same way.

        A decision about a sheet of values chosen again
        (``Conflict.of_sheet``): the row names the sounding that the sheet
        gave the value to. That is a sounding of the sheet's own record if
        there is one. The row names no sounding where no sounding holds the
        value from that sheet.
    """
    given_by: dict[tuple[SheetKey, str], int] | None = None
    made = []
    for decided in conflicts:
        cpt_id = decided.cpt_id
        if cpt_id is not None and (CPT, cpt_id) in state.rejected:
            # The quality filter rejects before every pass, and the predrill
            # depth of every sheet is chosen again after it, a rejected
            # sounding's too (predrill_by_the_trace): such a decision is
            # passed over here, so that the passes stay as they are.
            continue
        if cpt_id is None and decided.of_sheet is not None:
            if given_by is None:
                given_by = _given_by(state)
            cpt_id = given_by.get((decided.of_sheet, decided.column))
        if cpt_id is not None:
            standing_cpt_id = (
                cpt_id
                if state.standing((CPT, cpt_id))
                else state.folded[CPT, cpt_id].into
            )
            record_id = state.holder((CPT, standing_cpt_id))
            kept = state.values_of(state.sounding(standing_cpt_id))[decided.column]
            if (standing_cpt_id, record_id, kept) != (
                decided.cpt_id,
                decided.record_id,
                decided.kept,
            ):
                if kept == decided.kept:
                    why = decided.why
                else:
                    why = KEPT_BY_THE_SOUNDING
                decided = replace(
                    decided,
                    record_id=record_id,
                    cpt_id=standing_cpt_id,
                    kept=kept,
                    why=why,
                )
        made.append(_row(state, decided))
    return made


def _given_by(state: State) -> dict[tuple[SheetKey, str], int]:
    """Find the sounding that holds a value from each sheet that gave it.

    Parameters
    ----------
    state : State
        What stands, once every pass has ended.

    Returns
    -------
    dict[tuple[SheetKey, str], int]
        For each sheet and column, a standing sounding whose value of that
        column the sheet states: one of the sheet's own record where there
        is one, else the first in the order of the source.
    """
    found: dict[tuple[SheetKey, str], tuple[bool, int]] = {}
    for sheet in state.picture.sheets:
        if sheet.cpt_id is None or not state.standing((CPT, sheet.cpt_id)):
            continue
        of_its_record = state.holder((CPT, sheet.cpt_id)) == sheet.record_id
        for column, (_, source) in state.given.get(sheet.key, {}).items():
            own = of_its_record and source[0] == sheet.record_id
            if (source, column) not in found or own > found[source, column][0]:
                found[source, column] = (own, sheet.cpt_id)
    return {key: cpt_id for key, (_, cpt_id) in found.items()}


def of_the_cluster(
    state: State,
    stands: Sheet,
    cluster: Sequence[Sheet],
    trace: np.ndarray | None = None,
) -> None:
    """Give the sheet that stands for a cluster the values chosen among it.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sheet is given, and each value the
        sheets of the cluster state differently, is recorded in it.
    stands : Sheet
        The sheet that stands.
    cluster : Sequence[Sheet]
        It and the sheets that are folded into it.
    trace : np.ndarray or None, optional
        The readings of the sounding that stands, which a predrill depth is
        ranked by (:func:`among`); None for none.

    Notes
    -----
    The choice of the cluster stands for the sounding also where its own
    sheet states another value: a measured level of the header sheet takes
    the place of a stated one of the data sheet, and a predrill depth that
    the trace does not contradict the place of a 0, a 0 the place of a
    depth that it contradicts (:mod:`geotech_extract.curate.predrill`).
    Where the sheets state different values, the choice is recorded with
    why it was made (``state.conflicts``).

    Where to read the rule. This function only passes the sheets, in the
    order of the source, to :func:`among`. :func:`among` hands them to
    :func:`geotech_extract.cpt.supplemental_choice.choose`, which holds the
    order of the choice: the rank of the value, then the sheet of the trace,
    then the value most sheets state, then the first sheet. :func:`_why`
    makes the words of ``why`` that are recorded: the first step of that
    order that sets the kept value apart.
    """
    own = state.values_of(stands)
    for column, chosen in among(
        _in_source_order(state, cluster), state.values_of, state.labels_of, trace
    ).items():
        if chosen.why:
            # The record that holds the sounding now. A sheet of values has
            # no sounding: its own record holds it.
            if stands.cpt_id is None:
                record_id = stands.record_id
            else:
                record_id = state.holder((CPT, stands.cpt_id))
            state.conflicts.append(
                conflict(
                    state,
                    record_id,
                    stands.cpt_id,
                    column,
                    chosen.candidates,
                    chosen.values[column],
                    chosen.why,
                )
            )
        if chosen.source == stands.key:
            continue
        if any(own[column] != value for column, value in chosen.values.items()):
            # The value with its kind or its words, also where only one of
            # them differs: the whole of it is the other sheet's from now on.
            state.give(stands, chosen.values, chosen.source)


def predrill_by_the_trace(
    state: State,
    found: Mapping[SheetKey, Sequence[supplemental.Finding]],
    trace_of: Callable[[int], np.ndarray],
) -> None:
    """Choose again, by a trace, the predrill depth of a sheet among its findings.

    Parameters
    ----------
    state : State
        What each sheet holds; what a sheet is given, and each choice that
        differs from what the sheet holds as extracted, is recorded in it.
    found : Mapping[SheetKey, Sequence[supplemental.Finding]]
        The findings of the predrill depth of each sheet
        (:func:`geotech_extract.curate.picture.findings_of_sheets`).
    trace_of : Callable[[int], np.ndarray]
        What gives the readings of a sounding.

    Notes
    -----
    The reader chose a sheet's value among its own findings with no trace:
    a depth before a 0. Where a sheet states more than one value, curation
    ranks them by a trace (:func:`geotech_extract.curate.predrill.rank_by`):
    the sheet's own; for a sheet of values, that of the sounding of its file
    it is weighed with (:func:`geotech_extract.curate.ties.weighed_with`: the
    one its name ties it to, whether it stands or not, else the first of its
    file that stands, else the first of its file), else that of its
    record's only sounding. A sheet with no trace to judge by keeps the
    reader's choice. Where the choice differs, the sheet holds it from now
    on, as stated by itself, and the change is recorded with the values the
    sheet states (``state.conflicts``).
    """
    weighed_with = ties.weighed_with(state)
    traced: dict[int, list[int]] = {}
    for sheet in state.picture.sheets:
        if sheet.cpt_id is not None:
            traced.setdefault(sheet.record_id, []).append(sheet.cpt_id)
    for sheet in state.picture.sheets:
        findings = found.get(sheet.key, ())
        stated = list(dict.fromkeys(f.value for f in findings if f.value is not None))
        if len(stated) < 2:
            continue
        judged_by = sheet.cpt_id
        if judged_by is None and sheet.key in weighed_with:
            judged_by = weighed_with[sheet.key].cpt_id
        if judged_by is None and len(traced.get(sheet.record_id, ())) == 1:
            judged_by = traced[sheet.record_id][0]
        if judged_by is None:
            continue
        trace = trace_of(judged_by)
        choice = supplemental_choice.choose(
            {sheet.source_file: findings}, (), predrill.rank_by(trace)
        )[supplemental.PREDRILL_DEPTH]
        value = None if choice is None else choice.value
        if value == state.values_of(sheet)["predrill_depth_m"]:
            continue
        state.give(sheet, {"predrill_depth_m": value}, sheet.key)
        # A sheet of values has no sounding of its own: its row names the
        # sounding it gives the value to (standing_rows).
        of_sheet = None
        if sheet.cpt_id is None:
            of_sheet = sheet.key
        state.conflicts.append(
            conflict(
                state,
                sheet.record_id,
                sheet.cpt_id,
                "predrill_depth_m",
                [(depth, sheet.key) for depth in stated],
                value,
                by_the_trace(stated, trace),
                of_sheet,
            )
        )


def fill_from(state: State, stands: Sheet, copy: Sheet) -> None:
    """Give a sounding what a copy of it states and it does not.

    Parameters
    ----------
    state : State
        What each sheet holds; what the sounding is given, and each value
        the two state differently, is recorded in it.
    stands : Sheet
        The sounding that stands.
    copy : Sheet
        A copy of it under another record, which is folded into it.

    Notes
    -----
    Two uploads of one sounding can state different values. Which of
    them is right is not for a merge to decide: the sounding that stands
    keeps what it holds, a predrill depth of 0 too, and only takes a value
    of a kind it holds none of, with its kind or its words. Where the two
    state different values, that is recorded (``state.conflicts``).
    """
    own = state.values_of(stands)
    for column, chosen in among([copy], state.values_of, state.labels_of).items():
        if own[column] is None:
            state.give(stands, chosen.values, chosen.source)
        elif own[column] != chosen.values[column]:
            state.conflicts.append(
                conflict(
                    state,
                    state.holder((CPT, stands.cpt_id)),  # ty: ignore[invalid-argument-type]
                    stands.cpt_id,
                    column,
                    [(own[column], stands.key), (chosen.values[column], copy.key)],
                    own[column],
                    KEPT_BY_THE_SOUNDING,
                )
            )


def record_wide(
    state: State,
    copies: Callable[[Sequence[Sheet]], list[list[Sheet]]],
) -> None:
    """Give a sounding that lacks a value the one that copies of it agree on.

    Parameters
    ----------
    state : State
        What each record and sheet holds; what a sheet is given is
        recorded in it, and so is each value that such sheets state
        differently, so that nothing is filled (``state.conflicts``): the
        record, the column, the values and the sheets that state them.
    copies : Callable[[Sequence[Sheet]], list[list[Sheet]]]
        What puts the soundings of a record into clusters of copies of one
        sounding (:func:`geotech_extract.curate.soundings.clusters`).

    Notes
    -----
    After the passes a record can hold a sounding beside a copy of it that
    reaches deeper (neither is folded into the other), and sheets of values
    that were left: those of a file without a sounding, its own or of a
    record merged into it; those of a file whose soundings were all
    rejected; and those tied to a sounding that does not stand
    (:func:`geotech_extract.curate.ties.weighed_with`). A value that one of
    them states never reached the others. Here a sounding takes a value it
    holds none of, with its kind or its words as :func:`among` chooses
    them, where the sheets that hold one agree on it: in a record with one
    sounding, from the record's sheets of values; in a record with several,
    from the copies of it that stand beside it, never from another sounding
    of the record, nor from a sheet of values, which could be of any of
    them. What a sheet states is never replaced.
    """
    for record_id in state.picture.records:
        sheets = state.sheets_of(record_id)
        if len(sheets) < 2:
            continue
        traced = [sheet for sheet in sheets if sheet.cpt_id is not None]
        groups = (
            [sheets]
            if len(traced) < 2
            else [cluster for cluster in copies(traced) if len(cluster) > 1]
        )
        for group in groups:
            for column, chosen in among(
                group, state.values_of, state.labels_of
            ).items():
                if len({value for value, _ in chosen.candidates}) > 1:
                    state.conflicts.append(
                        conflict(
                            state,
                            record_id,
                            None,
                            column,
                            chosen.candidates,
                            None,
                            NOT_GIVEN,
                        )
                    )
                    continue
                for sheet in group:
                    if state.values_of(sheet)[column] is None:
                        state.give(sheet, chosen.values, chosen.source)
